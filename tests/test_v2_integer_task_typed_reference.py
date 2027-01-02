"""File-backed split identity regression; synthetic TEST stores, no native lease claims."""
from contextlib import closing
import sqlite3
from threading import Event

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _verify_built_site
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_persistent_fit_ap_catalog import install_persistent_fit_ap_catalog_routes
from netconsole.repositories.v2_integer_foundation import (
    initialize_fit_ap_split_test_site, verify_fit_ap_split_test_site,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite


def _stores(folder):
    return {domain: (folder / f"{domain}.sqlite3").read_bytes()
            for domain in ("static", "dynamic", "tasks", "history")}


def _site(root, site_id):
    root.mkdir()
    folder = initialize_fit_ap_split_test_site(root, site_id)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
            INSERT INTO devices(device_id,name,kind) VALUES
                (1,'AC one','ac'),(2,'AC two','ac'),(3,'ordinary switch','switch');
            INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES
                (1,1,'AP one'),(2,2,'AP two');
        """)
    return folder


@pytest.mark.parametrize("domain", ["static", "dynamic", "tasks", "history"])
def test_same_number_foreign_site_store_is_rejected_without_repair(tmp_path, domain):
    root = tmp_path / "selected"
    folder = _site(root, 1)
    foreign = _site(tmp_path / "foreign", 2)
    verify_fit_ap_split_test_site(root, 1)
    _verify_built_site(folder, 1, site_schema=4)
    # Replace one complete, internally valid store, not merely a malformed row.
    (folder / f"{domain}.sqlite3").write_bytes((foreign / f"{domain}.sqlite3").read_bytes())
    before = _stores(folder)
    with closing(sqlite3.connect(folder / f"{domain}.sqlite3")) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("SELECT site_id,domain,version FROM site_meta").fetchall() == [(2, domain, 4)]
    for verify in (lambda: verify_fit_ap_split_test_site(root, 1),
                   lambda: _verify_built_site(folder, 1, site_schema=4)):
        with pytest.raises(ValueError):
            verify()
        assert _stores(folder) == before


def test_real_file_backed_fit_ap_route_never_resolves_ordinary_or_other_ac_identity(tmp_path):
    folder = _site(tmp_path / "selected", 1)
    view = _ReadOnlySite(folder, 1, Event(), site_schema=4)
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token="a" * 32)
    install_persistent_fit_ap_catalog_routes(app, view, "b" * 32)
    before = _stores(folder)
    params = {"site_id": "1", "requested_launch_id": "b" * 32}
    path = "/api/v2/integer/catalog/acs/1/fit-aps"
    with TestClient(app, headers={"x-netconsole-session": "a" * 32}) as client:
        response = client.get(path + "/1", params=params)
        assert response.status_code == 200
        assert response.json() == {"site_id": 1, "launch_id": "b" * 32,
                                   "entity_kind": "FIT_AP", "fit_ap_id": 1, "ac_id": 1,
                                   "name": "AP one", "retired": False}
        assert [row["fit_ap_id"] for row in client.get(path, params=params).json()["items"]] == [1]
        for target in (path + "/2", path + "/3", path.replace("/acs/1", "/acs/3")):
            result = client.get(target, params=params)
            assert result.status_code == 404
            assert result.headers["cache-control"] == "no-store"
        assert client.get(path + "/1", params=params | {"site_id": "2"}).status_code == 409
        assert client.get(path + "/1", params=params | {"device_id": "1"}).status_code == 400
        view.closed.set()
        assert client.get(path + "/1", params=params).status_code == 409
    assert _stores(folder) == before
