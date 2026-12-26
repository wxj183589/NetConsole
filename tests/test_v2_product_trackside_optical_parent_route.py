from __future__ import annotations

from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.backend.v2_product_trackside_optical_parent_route import (
    install_persistent_trackside_optical_parent_route,
)


@pytest.fixture
def route_runtime(tmp_path, monkeypatch):
    for key, value in (
        ("NETCONSOLE_RUNTIME_MODE", "test"),
        ("NETCONSOLE_STORAGE_MODE", "isolated_test"),
        ("NETCONSOLE_COLLECTION_MODE", "disabled"),
        ("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv(key, value)
    test_root = tmp_path / "container"
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: test_root)
    run_root = test_root / "_runs" / "a-parent-route" / "fixture"
    run_root.mkdir(parents=True)
    site = foundation.initialize_integer_site(run_root, 733)
    device_id = site.register_device("SW-1", kind="switch")
    site.register_management_address(device_id, "PRIMARY", "192.0.2.33")
    site.register_management_address(device_id, "BACKUP", "192.0.2.34")

    class Runtime:
        enrollment = type("Enrollment", (), {"site_id": site.site_id})()

        @contextmanager
        def hold_site(self):
            yield site, None, None

    return site, Runtime()


def _client(site, runtime, monkeypatch):
    app = FastAPI()

    @app.middleware("http")
    async def desktop_auth(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    def no_dispatch(self, native_site, parent, scope, *, request_id_factory):
        return parent, ()

    monkeypatch.setattr(route.TracksideOpticalParentService, "start_pending", no_dispatch)
    install_persistent_trackside_optical_parent_route(app, site, "a" * 32, runtime=runtime, adapters={})
    return TestClient(app)


def test_real_http_start_current_status_stop_and_idempotent_replay(route_runtime, monkeypatch):
    site, runtime = route_runtime
    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"

    idle = client.get(f"{base}/current?{scope}").json()
    assert idle["status"] == "idle" and idle["parent_task_id"] is None
    assert idle["summary"]["total"] == 0 and idle["items"] == []
    assert set(idle["summary"]["by_kind"]) == {"FIT_AP_OPTICAL", "AC_RESOURCES", "SWITCH_PORT_INVENTORY", "SWITCH_LLDP"}

    headers = {"Idempotency-Key": "123456789abc123456789abc12345678"}
    body = {"organization_id": None, "include_descendants": True, "ap_name": None, "role": "PRIMARY"}
    started = client.post(f"{base}/start?{scope}", headers=headers, json=body)
    assert started.status_code == 202
    payload = started.json()
    assert payload["status"] == "preparing"
    assert payload["items"][0]["address"] == "192.0.2.33"
    assert {item["kind"] for item in payload["items"]} == {"SWITCH_PORT_INVENTORY", "SWITCH_LLDP"}
    assert payload["summary"]["by_kind"]["SWITCH_PORT_INVENTORY"]["total"] == 1
    assert payload["summary"]["by_kind"]["SWITCH_LLDP"]["total"] == 1
    parent_id = payload["parent_task_id"]

    replay = client.post(f"{base}/start?{scope}", headers=headers, json=body)
    assert replay.status_code == 202 and replay.json()["parent_task_id"] == parent_id
    assert client.get(f"{base}/current?{scope}").json()["parent_task_id"] == parent_id
    status_response = client.get(f"{base}/status?{scope}&parent_task_id={parent_id}")
    assert status_response.status_code == 200 and status_response.json()["parent_task_id"] == parent_id

    stopped = client.post(f"{base}/stop?{scope}&parent_task_id={parent_id}")
    assert stopped.status_code == 200 and stopped.json()["status"] == "cancelled"
    assert stopped.json()["items"][0]["state"] == "cancelled"
    assert client.get(f"{base}/current?{scope}").json()["status"] == "idle"


def test_start_returns_before_slow_child_dispatch(route_runtime, monkeypatch):
    from threading import Event

    site, runtime = route_runtime
    client = _client(site, runtime, monkeypatch)
    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    entered = Event()
    release = Event()

    def slow_dispatch(self, journal_site, parent, scope, *, request_id_factory):
        entered.set()
        assert release.wait(timeout=5)
        return parent, ()

    monkeypatch.setattr(route.TracksideOpticalParentService, "start_pending", slow_dispatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent/start"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"
    try:
        with client:
            response = client.post(
                f"{base}?{scope}",
                headers={"Idempotency-Key": "123456789abc123456789abc12345678"},
                json={"organization_id": None, "include_descendants": True, "ap_name": None, "role": "PRIMARY"},
            )
            assert response.status_code == 202
            assert entered.wait(timeout=2)
    finally:
        release.set()
        client.close()


def test_route_rejects_changed_idempotency_scope_and_invalid_role(route_runtime, monkeypatch):
    site, runtime = route_runtime
    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent/start"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"
    headers = {"Idempotency-Key": "123456789abc123456789abc12345678"}
    primary = {"organization_id": None, "include_descendants": True, "ap_name": None, "role": "PRIMARY"}
    backup = {**primary, "role": "BACKUP"}
    assert client.post(f"{base}?{scope}", headers=headers, json=primary).status_code == 202
    assert client.post(f"{base}?{scope}", headers=headers, json=backup).status_code == 409
    assert client.post(f"{base}?{scope}", headers={"Idempotency-Key": "bad"}, json=primary).status_code == 422
    assert client.post(f"{base}?{scope}", headers={"Idempotency-Key": "223456789abc123456789abc12345678"}, json={**primary, "role": "BOTH"}).status_code == 422
