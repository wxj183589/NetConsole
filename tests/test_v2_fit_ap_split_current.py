"""TEST-only projection storage and exact scope; fixture rows are not Raw evidence."""

from contextlib import closing
from dataclasses import replace
import sqlite3
from threading import Event

import pytest

from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_SPLIT_SITE_VERSION
from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site, initialize_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_fit_ap_catalog import read_fit_ap_catalog_detail
from netconsole.repositories.v2_persistent_fit_ap_split_current import (
    FitApCurrentUnavailable, FitApOpticalCurrent, read_fit_ap_split_optical_current,
)


def _fixture_connection(folder, domain):
    return closing(sqlite3.connect((folder / f"{domain}.sqlite3").as_uri() + "?mode=rw", uri=True))


@pytest.fixture
def split(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with _fixture_connection(folder, "static") as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executemany("INSERT INTO devices(device_id,name,kind) VALUES (?,?,?)", (
            (1, "controller", "ac"), (2, "other controller", "ac"), (3, "ordinary device", "other"),
        ))
        db.execute("INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES(1,1,'independent AP')")
    return _ReadOnlySite(folder, 1, Event(), site_schema=FIT_AP_SPLIT_SITE_VERSION)


def _read(site, **scope):
    return read_fit_ap_split_optical_current(site, **({
        "site_id": 1, "ac_id": 1, "fit_ap_id": 1, "interface": "GigabitEthernet1/0/1",
    } | scope))


def test_exact_projection_for_same_number_independent_ap(split):
    assert _read(split) is None
    optics = (5, 6, 200, 12, 24, 1, "a" * 64, None, None, "absent", None)
    sql = "INSERT INTO fit_ap_split_optical_current VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    with _fixture_connection(split.directory, "dynamic") as db, db:
        db.execute(sql, (1, 1, "GigabitEthernet1/0/1", *optics))
        db.execute(sql, (2, 1, "GigabitEthernet1/0/1", *optics))
        db.execute(sql, (1, 3, "GigabitEthernet1/0/1", *optics))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql, (1, 1, "GigabitEthernet1/0/1", *optics))
    assert _read(split) == FitApOpticalCurrent(*optics)
    assert _read(split, interface="GigabitEthernet1/0/2") is None
    with pytest.raises(LookupError, match="not registered"):
        _read(split, ac_id=2)
    with pytest.raises(LookupError, match="not registered"):
        _read(split, fit_ap_id=3)
    with _fixture_connection(split.directory, "static") as db, db:
        db.execute("UPDATE fit_ap_devices SET retired=1 WHERE fit_ap_id=1")
    with pytest.raises(LookupError, match="not registered"):
        _read(split)


def test_projection_rejects_wrong_site_domain_or_closed_view(split):
    with pytest.raises(PermissionError, match="lease unavailable"):
        _read(split, site_id=2)
    with pytest.raises(PermissionError, match="lease unavailable"):
        _read(replace(split, domains=("static",)))
    with pytest.raises(ValueError):
        _read(split, fit_ap_id=True)
    split.closed.set()
    with pytest.raises(PermissionError, match="lease unavailable"):
        _read(split)


def test_old_split_directory_survives_missing_projection_without_ddl(split):
    with _fixture_connection(split.directory, "dynamic") as db, db:
        db.execute("DROP TABLE fit_ap_split_optical_current")
    assert read_fit_ap_catalog_detail(split, ac_id=1, fit_ap_id=1)["entity_kind"] == "FIT_AP"
    with pytest.raises(FitApCurrentUnavailable, match="not provisioned"):
        _read(split)
    with _fixture_connection(split.directory, "dynamic") as db:
        assert db.execute("SELECT name FROM sqlite_schema WHERE name='fit_ap_split_optical_current'").fetchone() is None


def test_noncanonical_projection_is_not_empty(split):
    with _fixture_connection(split.directory, "dynamic") as db, db:
        db.execute("DROP TABLE fit_ap_split_optical_current")
        db.execute("CREATE TABLE fit_ap_split_optical_current (ac_id INTEGER)")
    with pytest.raises(ValueError, match="schema is missing or differs"):
        _read(split)


def test_v3_initialization_does_not_provision_split_projection(tmp_path):
    site = initialize_integer_site(tmp_path, 1)
    with _fixture_connection(tmp_path / "1", "dynamic") as db:
        assert db.execute("SELECT name FROM sqlite_schema WHERE name='fit_ap_optical_current'").fetchone()
        assert db.execute("SELECT name FROM sqlite_schema WHERE name='fit_ap_split_optical_current'").fetchone() is None
    site.verify_ready()
