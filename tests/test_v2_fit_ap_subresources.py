"""Isolated in-memory split Static subresource route contracts."""
import sqlite3
from pathlib import Path
from threading import Event
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_persistent_fit_ap_catalog import install_persistent_fit_ap_catalog_routes
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_DEVICES_DDL


def test_exact_subresource_pages_and_fail_closed():
    view = _ReadOnlySite(Path('unused'), 1, Event(), site_schema=4)
    db = sqlite3.connect(':memory:')
    db.executescript('''CREATE TABLE site_meta(site_id,domain,version);
        INSERT INTO site_meta VALUES(1,'static',4);
        CREATE TABLE devices(device_id INTEGER PRIMARY KEY,kind TEXT,retired INTEGER);
        INSERT INTO devices VALUES(1,'ac',0),(2,'ac',0),(3,'switch',0);
    ''' + FIT_AP_DEVICES_DDL + '''
        INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES(1,1,'same'),(2,2,'same'),(3,1,'empty');
        INSERT INTO fit_ap_radios VALUES(1,1),(1,9007199254740993),(2,99);
        INSERT INTO fit_ap_wlans VALUES(1,3),(2,99);
    ''')
    image = db.serialize(); db.close()
    def opened(site, domain):
        assert site is view and domain == 'static'
        conn = sqlite3.connect(':memory:'); conn.deserialize(image); return conn
    app = FastAPI(); app.add_middleware(DesktopSessionMiddleware, token='a'*32)
    install_persistent_fit_ap_catalog_routes(app, view, 'b'*32)
    params = {'site_id': '1', 'requested_launch_id': 'b'*32}
    headers = {'x-netconsole-session': 'a'*32}
    path = '/api/v2/integer/catalog/acs/1/fit-aps/1/subresources/'
    with patch.object(_ReadOnlySite, '_open', opened), TestClient(app) as client:
        assert client.get(path+'radios', params=params).status_code == 401
        first = client.get(path+'radios', params=params|{'limit':1}, headers=headers)
        assert first.headers['cache-control'] == 'no-store'
        assert first.json() == dict(site_id=1, launch_id='b'*32, entity_kind='FIT_AP', ac_id=1,
                                   fit_ap_id=1, resource_kind='radios', items=[1], next_after_id=1)
        second = client.get(path+'radios', params=params|{'after_id':'1'}, headers=headers).json()
        assert second['items'] == ['9007199254740993'] and second['next_after_id'] is None
        assert client.get(path+'wlans', params=params, headers=headers).json()['items'] == [3]
        assert client.get(path.replace('/fit-aps/1/', '/fit-aps/3/')+'radios', params=params, headers=headers).json()['items'] == []
        for invalid in [path.replace('/fit-aps/1/', '/fit-aps/2/')+'radios', path.replace('/acs/1/', '/acs/3/')+'radios']:
            assert client.get(invalid, params=params, headers=headers).status_code == 404
        for change in [{'device_id':'1'}, {'after_id':'01'}]:
            assert client.get(path+'radios', params=params|change, headers=headers).status_code == 400
        assert client.get(path+'radios', params=[*params.items(),('site_id','1')], headers=headers).status_code == 400
        assert client.get(path+'radios', params=params|{'site_id':'2'}, headers=headers).status_code == 409
        assert client.get(path+'radios', params=params|{'requested_launch_id':'c'*32}, headers=headers).status_code == 409
        assert client.get(path+'other', params=params, headers=headers).status_code == 400
        assert client.post(path+'radios', params=params, headers=headers).status_code == 405
        # Missing capability is unavailable, never a successful empty collection.
        def missing(site, domain):
            conn = opened(site, domain); conn.execute('DROP TABLE fit_ap_radios'); return conn
        with patch.object(_ReadOnlySite, '_open', missing):
            assert client.get(path+'radios', params=params, headers=headers).status_code == 503
        view.closed.set()
        assert client.get(path+'radios', params=params, headers=headers).status_code == 409
