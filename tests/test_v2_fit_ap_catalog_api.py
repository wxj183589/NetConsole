"""Real fresh split Static through the authenticated independent AP read API."""

from contextlib import closing
import sqlite3
from threading import Event

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_persistent_fit_ap_catalog import install_persistent_fit_ap_catalog_routes
from netconsole.backend.v2_persistent_catalog import _install_catalog_ordinary_device_reads
from netconsole.repositories.v2_integer_foundation import initialize_fit_ap_split_test_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_fit_ap_catalog import read_fit_ap_catalog_detail


@pytest.fixture
def catalog(tmp_path):
    folder = initialize_fit_ap_split_test_site(tmp_path, 1)
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executemany("INSERT INTO devices(device_id,name,kind) VALUES (?,?,?)",
                       [(1, "AC one", "ac"), (2, "AC two", "ac"), (3, "switch", "switch")])
        db.executemany("INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name,retired) VALUES (?,?,?,?)",
                       [(1, 1, "same name", 0), (2, 2, "same name", 0), (3, 1, "retired AP", 1),
                        (9007199254740993, 1, "large ID", 0)])
    view = _ReadOnlySite(folder, 1, Event(), domains=("static",), site_schema=4)
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token="a" * 32)
    install_persistent_fit_ap_catalog_routes(app, view, "b" * 32)
    with TestClient(app) as client:
        yield client, view, folder


_QUERY = {"site_id": "1", "requested_launch_id": "b" * 32}
_HEADERS = {"x-netconsole-session": "a" * 32}
_BASE = "/api/v2/integer/catalog/acs/1/fit-aps"


def test_split_fit_ap_list_detail_paging_and_same_number_identity(catalog):
    client, _, folder = catalog
    before = {path: path.read_bytes() for path in folder.glob("*.sqlite3")}
    page = client.get(_BASE, params=_QUERY | {"limit": "1"}, headers=_HEADERS)
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store", page.text
    row = {"entity_kind": "FIT_AP", "fit_ap_id": 1, "ac_id": 1, "name": "same name", "retired": False}
    assert page.json() == {"site_id": 1, "launch_id": "b" * 32, "items": [row], "next_after_fit_ap_id": 1}
    detail = client.get(_BASE + "/1", params=_QUERY, headers=_HEADERS)
    assert detail.status_code == 200 and detail.json() == {"site_id": 1, "launch_id": "b" * 32, **row}
    second = client.get(_BASE, params=_QUERY | {"after_fit_ap_id": "1", "limit": "1"}, headers=_HEADERS).json()
    assert second["items"][0]["fit_ap_id"] == 3 and second["items"][0]["retired"]
    assert second["next_after_fit_ap_id"] == 3
    third = client.get(_BASE, params=_QUERY | {"after_fit_ap_id": "3"}, headers=_HEADERS).json()
    assert third["items"][0]["fit_ap_id"] == "9007199254740993" and third["next_after_fit_ap_id"] is None
    assert all(not {"device_id", "address_id", "ip"} & item.keys()
               for item in [*page.json()["items"], *second["items"], *third["items"]])
    empty = client.get(_BASE, params=_QUERY | {"after_fit_ap_id": "9007199254740993"}, headers=_HEADERS).json()
    assert empty["items"] == [] and empty["next_after_fit_ap_id"] is None
    assert all(path.read_bytes() == body for path, body in before.items())
    cold = _ReadOnlySite(folder, 1, Event(), domains=("static",), site_schema=4)
    assert read_fit_ap_catalog_detail(cold, ac_id=1, fit_ap_id=1) == row


def test_split_fit_ap_rejects_wrong_ac_kind_and_exact_scope(catalog):
    client, view, _ = catalog
    for path in (_BASE + "/2", "/api/v2/integer/catalog/acs/2/fit-aps/1",
                 "/api/v2/integer/catalog/acs/3/fit-aps", _BASE + "/99"):
        assert client.get(path, params=_QUERY, headers=_HEADERS).status_code == 404
    assert client.get(_BASE, params=_QUERY).status_code == 401
    for change in ({"site_id": "2"}, {"requested_launch_id": "c" * 32}):
        assert client.get(_BASE, params=_QUERY | change, headers=_HEADERS).status_code == 409
    for change in ({"address_id": "1"}, {"device_id": "1"}, {"after_fit_ap_id": "01"}):
        assert client.get(_BASE, params=_QUERY | change, headers=_HEADERS).status_code == 400
    duplicate = [*_QUERY.items(), ("site_id", "1")]
    assert client.get(_BASE, params=duplicate, headers=_HEADERS).status_code == 400
    view.closed.set()
    assert client.get(_BASE, params=_QUERY, headers=_HEADERS).status_code == 409


def test_split_fit_ap_reader_never_falls_back_to_ordinary_same_number(catalog):
    client, _, folder = catalog
    with closing(sqlite3.connect(folder / "static.sqlite3")) as db, db:
        db.execute("UPDATE site_meta SET version=3 WHERE domain='static'")
    result = client.get(_BASE + "/1", params=_QUERY, headers=_HEADERS)
    assert result.status_code == 503
    assert result.json() == {"detail": "independent FIT-AP catalog unavailable"}


def test_ac_read_slice_has_no_registration_authority_or_ap_address(catalog):
    client, _, folder = catalog
    before = {path: path.read_bytes() for path in folder.glob("*.sqlite3")}
    with closing(sqlite3.connect((folder / "static.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        assert "fit_ap_registration_identities" not in tables
        assert "fit_ap_registration_observations" not in tables
        columns = {row[1] for row in db.execute("PRAGMA table_info(fit_ap_devices)")}
        assert not {"address_id", "ip", "successor_address_id", "lease_id"} & columns
    for path in (_BASE, _BASE + "/1", "/api/v2/integer/catalog/ac-fit-ap-resources/register",
                 "/api/v2/integer/catalog/ac-fit-ap-resources/change-address"):
        response = client.post(path, params=_QUERY, headers=_HEADERS, json={"entity_id": 1, "ip": "192.0.2.1"})
        assert response.status_code in (404, 405), response.text
    assert all(path.read_bytes() == body for path, body in before.items())


def test_split_ordinary_installer_mounts_only_list_and_archive():
    app = FastAPI()
    _install_catalog_ordinary_device_reads(app, lambda *_: None, {"site_id": 1, "launch_id": "b" * 32})
    assert {route.path for route in app.routes if route.path.startswith("/api/")} == {
        "/api/v2/integer/catalog/devices", "/api/v2/integer/catalog/device-archive/export",
    }
