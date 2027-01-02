"""Exact typed subject reads against isolated synthetic in-memory stores."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_persistent_fit_ap_catalog import install_persistent_fit_ap_catalog_routes
from netconsole.repositories.v2_integer_foundation import _STORES, _create_fit_ap_subjects_schema
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_fit_ap_static_schema import FIT_AP_DEVICES_DDL

PARAMS = dict(site_id='1', requested_launch_id='b'*32, task_id='1', session_id='11', observation_kind='inventory')
HEADERS = {'x-netconsole-session': 'a'*32}
BASE = '/api/v2/integer/catalog/acs/7/fit-aps/7/collection-subjects/'

@contextmanager
def client_for(domain, mutate=None):
    view = _ReadOnlySite(Path('unused'), 1, Event(), site_schema=4)
    images = {}
    for store in ('static', domain):
        db = sqlite3.connect(':memory:')
        db.executescript('CREATE TABLE site_meta(site_id,domain,version);')
        db.execute('INSERT INTO site_meta VALUES(?,?,4)', (1, store))
        if store == 'static':
            db.executescript("CREATE TABLE devices(device_id INTEGER PRIMARY KEY,kind,retired); INSERT INTO devices VALUES(7,'ac',0),(9,'ac',0);" + FIT_AP_DEVICES_DDL +
                "INSERT INTO fit_ap_devices(fit_ap_id,ac_id,name) VALUES(7,9,'moved');")
        else:
            db.executescript(_STORES[domain])
            _create_fit_ap_subjects_schema(db, domain)
            db.execute('PRAGMA foreign_keys=ON')
            if domain == 'tasks':
                db.execute("INSERT INTO tasks(task_id,state) VALUES(1,'ADMITTED')")
                db.execute('INSERT INTO sessions(session_id,task_id) VALUES(11,1)')
                db.execute("""INSERT INTO collection_admissions(task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,admitted_at_ns)
                    VALUES(1,11,'AC_FIT_AP_RESOURCES',1,1,7,1,'PRIMARY',1)""")
            else:
                db.execute("""INSERT INTO collection_history_index(task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,observed_at_ns,outcome,raw_receipt_sha256)
                    VALUES(1,11,1,'AC_FIT_AP_RESOURCES',1,1,7,1,'PRIMARY',1,'OBSERVED',?)""", ('a'*64,))
            suffix = ",?" if domain == 'history' else ''
            for ap, ac, ordinal in [(7,7,1),(7,7,9007199254740993),(7,9,3),(8,7,4)]:
                db.execute("INSERT INTO collection_fit_ap_subjects VALUES(1,11,?,?,'FIT_AP',?,?" + suffix + ")",
                           ('inventory', ordinal, ap, ac) + (('a'*64,) if domain == 'history' else ()))
            db.commit()
            if mutate:
                mutate(db)
                db.commit()
        images[store] = db.serialize()
        db.close()
    statements = []
    def opened(site, store):
        assert site is view
        db = sqlite3.connect(':memory:'); db.deserialize(images[store]); db.set_trace_callback(statements.append)
        return db
    app = FastAPI(); app.add_middleware(DesktopSessionMiddleware, token='a'*32)
    install_persistent_fit_ap_catalog_routes(app, view, 'b'*32)
    with patch.object(_ReadOnlySite, '_open', opened), TestClient(app) as client:
        yield client, view
    assert all(sql.split()[0].upper() in ('SELECT', 'PRAGMA', 'BEGIN') for sql in statements)

@pytest.mark.parametrize('domain', ['tasks', 'history'])
def test_subject_pages_retain_observed_ac_after_move(domain):
    with client_for(domain) as (client, _):
        path = BASE + domain
        first = client.get(path, params=PARAMS | {'limit':1}, headers=HEADERS)
        assert first.status_code == 200
        assert first.headers['cache-control'] == 'no-store'
        assert first.json()['items'][0]['observation_ordinal'] == 1
        assert first.json()['next_after_ordinal'] == 1
        second = client.get(path, params=PARAMS | {'after_ordinal':'1'}, headers=HEADERS).json()
        assert second['items'][0]['observation_ordinal'] == '9007199254740993'
        assert second['next_after_ordinal'] is None
        assert ('raw_receipt_sha256' in second['items'][0]) == (domain == 'history')
        assert client.get(path, params=PARAMS | {'session_id':'22'}, headers=HEADERS).json()['items'] == []
        moved = client.get(path.replace('/acs/7/', '/acs/9/'), params=PARAMS, headers=HEADERS).json()
        assert moved['items'] == [dict(observation_ordinal=3, **({'raw_receipt_sha256':'a'*64} if domain == 'history' else {}))]
        assert client.get(path.replace('/acs/7/', '/acs/8/'), params=PARAMS, headers=HEADERS).status_code == 404
        assert client.get(path, params=PARAMS | {'observation_kind':'missing'}, headers=HEADERS).json()['items'] == []
        assert client.post(path, params=PARAMS, headers=HEADERS).status_code == 405

@pytest.mark.parametrize('domain', ['tasks', 'history'])
def test_subject_scope_validation_and_lease(domain):
    with client_for(domain) as (client, view):
        path = BASE + domain
        assert client.get(path, params=PARAMS).status_code == 401
        for key, val, status in [('site_id','2',409),('requested_launch_id','c'*32,409),('task_id','01',400),('device_id','7',400)]:
            assert client.get(path, params=PARAMS | {key:val}, headers=HEADERS).status_code == status
        assert client.get(path, params=[*PARAMS.items(),('site_id','1')], headers=HEADERS).status_code == 400
        view.closed.set()
        assert client.get(path, params=PARAMS, headers=HEADERS).status_code == 409

@pytest.mark.parametrize('domain', ['tasks', 'history'])
@pytest.mark.parametrize('corrupt', ['schema', 'parent', 'binding'])
def test_subject_missing_capability_or_orphan_fail_closed(domain, corrupt):
    def mutate(db):
        if corrupt == 'schema':
            db.execute('DROP INDEX collection_fit_ap_subjects_by_ap')
        else:
            db.execute('PRAGMA foreign_keys=OFF')
            if corrupt == 'parent':
                db.execute('DELETE FROM ' + ('sessions' if domain == 'tasks' else 'collection_history_index'))
            elif domain == 'history':
                db.execute("UPDATE collection_history_index SET raw_receipt_sha256=?", ('b'*64,))
            else:
                db.execute('UPDATE sessions SET task_id=2')
    with client_for(domain, mutate) as (client, _):
        response = client.get(BASE + domain, params=PARAMS, headers=HEADERS)
        assert response.status_code == 503
        assert 'sqlite' not in response.text and 'raw_receipt' not in response.text
