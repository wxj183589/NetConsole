"""Combination-only proof: one app retains catalog, Radio/WLAN and addresses."""
import pytest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from test_v2_fit_ap_address_catalog import api_client, HEADERS, PARAMS

BASE = '/api/v2/integer/catalog/acs/1/fit-aps/1'
PATHS = [BASE, BASE + '/subresources/radios', BASE + '/subresources/wlans',
         BASE + '/management-addresses']


def seed_subresources(db):
    db.executescript('INSERT INTO fit_ap_radios VALUES(1,7),(2,99);'
                     'INSERT INTO fit_ap_wlans VALUES(1,8),(2,99);')


def test_formal_split_entry_installs_combined_router():
    from netconsole.backend import v2_persistent_catalog_child as child
    receipt = SimpleNamespace(root=None, site_id=1, ready_marker_sha256='0'*64,
                              root_volume_id=1, root_file_id=1, static_snapshot_sha256='0'*64,
                              site_schema=4)
    with api_client(mutate=seed_subresources) as (_, view):
        def server(config):
            with TestClient(config.app) as client:
                for path in PATHS:
                    assert client.get(path, params=PARAMS, headers=HEADERS).status_code == 200
                assert client.get('/api/v2/integer/ready', headers=HEADERS).json()['write_enabled'] is False
            return SimpleNamespace(started=True, run=lambda **kwargs: None)
        with (patch('netconsole.backend.v2_product_first_run.verify_first_run_completion'),
              patch('netconsole.repositories.v2_persistent_catalog.TrustedV2CatalogEnrollment'),
              patch('netconsole.repositories.v2_persistent_catalog.open_pinned_catalog_scope', return_value=nullcontext(view)),
              patch.object(child, '_hold_split_publication_guard', return_value=nullcontext()),
              patch.object(child, 'socket', SimpleNamespace(AF_INET=2, SOCK_STREAM=1, socket=MagicMock(return_value=MagicMock()))),
              patch.object(child, 'Thread'), patch.object(child, '_event'),
              patch.object(child, '_mount_fixed_renderer'), patch.object(child.uvicorn, 'Server', side_effect=server)):
            assert child._serve_split_catalog(None, None, operator=None, selection=None, receipt=receipt,
                token='a'*32, launch_id='b'*32, bundled_renderer_root=None) == 0


def test_combined_routes_share_app_and_preserve_all_consumers():
    with api_client(mutate=seed_subresources) as (client, _):
        responses = [client.get(path, params=PARAMS, headers=HEADERS) for path in PATHS]
        assert [r.status_code for r in responses] == [200] * 4
        assert all(r.headers['cache-control'] == 'no-store' for r in responses)
        assert responses[0].json()['fit_ap_id'] == 1
        assert responses[1].json()['items'] == [7]
        assert responses[2].json()['items'] == [8]
        assert [x['role'] for x in responses[3].json()['items']] == ['PRIMARY', 'BACKUP']
        assert client.get(BASE.rsplit('/', 1)[0], params=PARAMS, headers=HEADERS).status_code == 200
        for path in PATHS:
            assert client.post(path, params=PARAMS, headers=HEADERS).status_code == 405


@pytest.mark.parametrize('path', PATHS)
def test_combined_routes_reject_cross_scope_and_ended_lease(path):
    with api_client(mutate=seed_subresources) as (client, view):
        assert client.get(path, params=PARAMS).status_code == 401
        for params in (PARAMS | {'site_id': '2'}, PARAMS | {'requested_launch_id': 'c' * 32}):
            assert client.get(path, params=params, headers=HEADERS).status_code == 409
        assert client.get(path.replace('/fit-aps/1', '/fit-aps/2'), params=PARAMS, headers=HEADERS).status_code == 404
        assert client.get(path, params=PARAMS | {'device_id': '1'}, headers=HEADERS).status_code == 400
        view.closed.set()
        assert client.get(path, params=PARAMS, headers=HEADERS).status_code == 409


@pytest.mark.parametrize('table,path', [('fit_ap_radios', PATHS[1]), ('fit_ap_wlans', PATHS[2]),
                                        ('source_fit_ap_bindings', PATHS[3])])
def test_combined_missing_capability_isolated_and_read_only(table, path):
    def mutate(db):
        seed_subresources(db)
        db.execute('DROP TABLE ' + table)
    with api_client(mutate=mutate) as (client, _):
        assert client.get(path, params=PARAMS, headers=HEADERS).status_code == 503
        assert client.get(BASE, params=PARAMS, headers=HEADERS).status_code == 200
        other = PATHS[1] if path == PATHS[3] else PATHS[3]
        assert client.get(other, params=PARAMS, headers=HEADERS).status_code == 200
