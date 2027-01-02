"""Exact AC/AP address API against isolated in-memory Static snapshots."""
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_persistent_fit_ap_catalog import install_persistent_fit_ap_catalog_routes
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_DEVICES_DDL
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_typed_fit_ap_target import create_fit_ap_target_schema


@contextmanager
def api_client(*, extension=True, mutate=None, close_on_read=False):
    view = _ReadOnlySite(Path("unused"), 1, Event(), site_schema=4)
    with closing(sqlite3.connect(":memory:")) as seed:
        seed.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE site_meta(site_id,domain,version);
            INSERT INTO site_meta VALUES(1,'static',4);
            CREATE TABLE devices(device_id INTEGER PRIMARY KEY,kind TEXT,retired INTEGER);
            INSERT INTO devices VALUES(1,'ac',0),(2,'ac',0),(3,'switch',0);
            CREATE TABLE management_addresses(address_id,device_id,address,role);
            INSERT INTO management_addresses VALUES(1,1,'198.51.100.99','PRIMARY');
        """ + FIT_AP_DEVICES_DDL + """
            INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name,retired) VALUES
            (1,1,'same',0),(2,2,'same',0),(3,1,'retired',1),(4,1,'empty',0);
            CREATE TABLE source_generations(source_id,generation_id,PRIMARY KEY(source_id,generation_id));
        """)
        if extension:
            create_fit_ap_target_schema(seed)
            seed.executescript("""
                INSERT INTO fit_ap_management_addresses VALUES
                (9007199254740993,1,'FIT_AP','BACKUP','2001:db8::1'),
                (2,1,'FIT_AP','PRIMARY','192.0.2.1'),
                (3,2,'FIT_AP','PRIMARY','192.0.2.2'),
                (4,3,'FIT_AP','PRIMARY','192.0.2.3');
            """)
        if mutate:
            mutate(seed)
        image = seed.serialize()

    statements = []

    def opened(site, domain):
        assert site is view and domain == 'static'
        db = sqlite3.connect(":memory:")
        db.deserialize(image)
        db.set_trace_callback(statements.append)
        if close_on_read:
            view.closed.set()
        return db

    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token='a' * 32)
    install_persistent_fit_ap_catalog_routes(app, view, 'b' * 32)
    with patch.object(_ReadOnlySite, '_open', opened), TestClient(app) as client:
        yield client, view
    assert all(sql.split()[0].upper() in {"SELECT", "PRAGMA", "BEGIN"} for sql in statements)


PATH = '/api/v2/integer/catalog/acs/1/fit-aps/1/management-addresses'
PARAMS = {'site_id': '1', 'requested_launch_id': 'b' * 32}
HEADERS = {'x-netconsole-session': 'a' * 32}


def test_addresses_are_typed_scoped_ordered_and_never_device_fallback():
    with api_client() as (client, _):
        result = client.get(PATH, params=PARAMS, headers=HEADERS)
        assert result.status_code == 200
        assert result.headers['cache-control'] == 'no-store'
        assert result.json() == {'site_id': 1, 'launch_id': 'b' * 32,
            'entity_kind': 'FIT_AP', 'ac_id': 1, 'fit_ap_id': 1, 'items': [
                {'entity_kind': 'FIT_AP', 'address_id': 2, 'role': 'PRIMARY', 'address': '192.0.2.1'},
                {'entity_kind': 'FIT_AP', 'address_id': '9007199254740993', 'role': 'BACKUP', 'address': '2001:db8::1'},
            ]}
        for ap, expected in [(3, ['192.0.2.3']), (4, [])]:
            response = client.get(PATH.replace('/fit-aps/1/', f'/fit-aps/{ap}/'), params=PARAMS, headers=HEADERS)
            assert response.status_code == 200
            assert [row['address'] for row in response.json()['items']] == expected
        detail = client.get(PATH.removesuffix('/management-addresses'), params=PARAMS, headers=HEADERS)
        assert 'items' not in detail.json() and 'address_id' not in detail.json()
        assert client.post(PATH, params=PARAMS, headers=HEADERS).status_code == 405


@pytest.mark.parametrize('path,status', [
    (PATH.replace('/fit-aps/1/', '/fit-aps/2/'), 404),
    (PATH.replace('/acs/1/', '/acs/3/'), 404),
    (PATH.replace('/fit-aps/1/', '/fit-aps/01/'), 400),
    (PATH.replace('/acs/1/', '/acs/0/'), 400),
])
def test_exact_integer_scope(path, status):
    with api_client() as (client, _):
        response = client.get(path, params=PARAMS, headers=HEADERS)
        assert response.status_code == status
        assert response.headers['cache-control'] == 'no-store'


@pytest.mark.parametrize('params,status', [
    (PARAMS | {'site_id': '2'}, 409),
    (PARAMS | {'requested_launch_id': 'c' * 32}, 409),
    (PARAMS | {'device_id': '1'}, 400),
    (PARAMS | {'role': 'PRIMARY'}, 400),
    ([*PARAMS.items(), ('site_id', '1')], 400),
])
def test_request_scope_rejected(params, status):
    with api_client() as (client, _):
        response = client.get(PATH, params=params, headers=HEADERS)
        assert response.status_code == status
        assert response.headers['cache-control'] == 'no-store'


def test_authentication_and_ended_lease():
    with api_client() as (client, view):
        assert client.get(PATH, params=PARAMS).status_code == 401
        view.closed.set()
        response = client.get(PATH, params=PARAMS, headers=HEADERS)
        assert response.status_code == 409
        assert response.headers['cache-control'] == 'no-store'


def test_lease_ending_during_read_does_not_return_data():
    with api_client(close_on_read=True) as (client, _):
        assert client.get(PATH, params=PARAMS, headers=HEADERS).status_code == 409


@pytest.mark.parametrize('extension,mutate', [
    (False, None),
    (True, lambda db: db.execute('DROP TABLE source_fit_ap_bindings')),
    (True, lambda db: db.execute("UPDATE fit_ap_management_addresses SET address='2001:0db8::1' WHERE role='BACKUP'")),
    (True, lambda db: db.execute("UPDATE site_meta SET site_id=2")),
])
def test_unavailable_capability_or_corruption_is_not_empty_success(extension, mutate):
    with api_client(extension=extension, mutate=mutate) as (client, _):
        response = client.get(PATH, params=PARAMS, headers=HEADERS)
        assert response.status_code == 503
        assert response.headers['cache-control'] == 'no-store'
        assert '192.0.2' not in response.text and 'sqlite' not in response.text
