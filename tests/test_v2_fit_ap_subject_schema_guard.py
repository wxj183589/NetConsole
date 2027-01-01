"""File-backed isolated regression for the fresh-v4 subject schema guard.

This exercises real bootstrap and test-site readback, not the Windows pin,
publication or collector write path. Only synthetic temporary stores mutate.
"""
import builtins
from contextlib import closing
import sqlite3

import pytest

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _verify_built_site
from netconsole.repositories.v2_integer_foundation import (
    initialize_fit_ap_split_test_site,
    _build_integer_site,
    verify_fit_ap_split_test_site,
)
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment


def _bytes(folder):
    return {path.name: path.read_bytes() for path in folder.glob("*.sqlite3")}


def test_fresh_v3_bootstrap_and_enrollment_do_not_import_split_module(tmp_path, monkeypatch):
    original_import = builtins.__import__

    def deny_split(name, *args, **kwargs):
        if name == "netconsole.repositories.v2_fit_ap_static_schema":
            raise AssertionError("legacy v3 must not import the split schema")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", deny_split)
    folder = tmp_path / "legacy-stage"
    folder.mkdir()
    # Match the existing bootstrap contract-only stage fixture; plain
    # initialize_integer_site lacks the required Product Export Tasks schema.
    _build_integer_site(folder, 1, include_formal_quick_ping=True)
    before = _bytes(folder)
    _verify_built_site(folder, 1, require_formal_quick_ping=True)
    enrollment = TrustedV2CatalogEnrollment(
        root=tmp_path, site_id=1, approved_ready_marker_sha256="a" * 64,
    )
    assert enrollment.site_schema == 3
    assert _bytes(folder) == before


def test_fresh_v4_bootstrap_and_cold_readback_are_read_only(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    before = _bytes(folder)
    _verify_built_site(folder, 1, site_schema=4)
    verify_fit_ap_split_test_site(tmp_path, 1)
    assert set(before) == {"static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3"}
    assert _bytes(folder) == before


@pytest.mark.parametrize(
    ("domain", "changes"),
    [
        ("tasks", ["DROP INDEX sessions_task_session"]),
        ("tasks", ["DROP INDEX sessions_task_session",
                   "CREATE INDEX sessions_task_session ON sessions(task_id, session_id)"]),
        ("history", ["DROP TABLE collection_fit_ap_subjects",
                     "CREATE VIEW collection_fit_ap_subjects AS SELECT 1 AS task_id"]),
        ("history", ["DROP INDEX collection_fit_ap_subjects_by_ap",
                     "CREATE INDEX collection_fit_ap_subjects_by_ap ON collection_fit_ap_subjects (ac_id, fit_ap_id, task_id)"]),
    ],
    ids=["missing-session-index", "nonunique-session-index", "history-view", "noncanonical-index"],
)
def test_tampered_v4_schema_rejected_at_bootstrap_and_cold_readback(tmp_path, domain, changes):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / f"{domain}.sqlite3")) as db, db:
        for sql in changes:
            db.execute(sql)
        # Metadata and database-level integrity alone do not detect this case.
        assert db.execute("SELECT site_id, domain, version FROM site_meta").fetchall() == [(1, domain, 4)]
        assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    before = _bytes(folder)
    for verify in (
        lambda: _verify_built_site(folder, 1, site_schema=4),
        lambda: verify_fit_ap_split_test_site(tmp_path, 1),
    ):
        with pytest.raises(ValueError, match=f"split FIT-AP {domain} subject schema mismatch"):
            verify()
        assert _bytes(folder) == before


def test_mixed_version_is_rejected_without_modifying_store(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "tasks.sqlite3")) as db, db:
        db.execute("UPDATE site_meta SET version=3")
    before = _bytes(folder)
    with pytest.raises(ValueError, match="foundation verification"):
        _verify_built_site(folder, 1, site_schema=4)
    with pytest.raises(ValueError, match="foundation verification"):
        verify_fit_ap_split_test_site(tmp_path, 1)
    assert _bytes(folder) == before


def test_unknown_enrollment_version_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="unrecognized Catalog site schema"):
        TrustedV2CatalogEnrollment(
            root=tmp_path, site_id=1, approved_ready_marker_sha256="a" * 64, site_schema=5,
        )

