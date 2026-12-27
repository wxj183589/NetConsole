from contextlib import contextmanager
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_config_snapshot_capture as capture
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend import v2_persistent_device_diagnostic as routes
from netconsole.backend import v2_product_runtime_config_snapshot as owner_module
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from threading import Event
import json
import pytest


def test_device_diagnostic_keeps_registered_profile_output_as_raw_only(monkeypatch):
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(owner_module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    target = capture.IntegerConfigSnapshotTarget(1, 2, 3, 4, 5, 6, "BACKUP", "192.0.2.1")
    budget = ResourceBudget()
    commands = []
    raw = []

    class Session:
        host = target.address

        def send_command_timing(self, command, **kwargs):
            commands.append((command, kwargs))
            return f"<fixture>{command}\r\nsynthetic diagnostic output\r\n<fixture>"

    stamp, payload, version_facts = owner_module.capture_device_diagnostic(
        target, device_kind="switch", session=Session(), budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), stop=Event(),
        persist_raw=lambda body, observed_at_ns: raw.append((body, observed_at_ns)),
    )

    assert raw == [(payload, stamp)]
    document = json.loads(payload)
    assert document["kind"] == "device-diagnostic"
    assert document["scope"]["device_id"] == 5
    assert [entry["command"] for entry in document["commands"]] == [
        "display version", "screen-length disable", "display diagnostic-information", "n",
    ]
    assert version_facts is None
    assert len(commands) == 4
    assert all(call[1]["strip_prompt"] is False and call[1]["strip_command"] is False for call in commands)

    with pytest.raises(PermissionError):
        owner_module.capture_device_diagnostic(
            target, device_kind="fit_ap", session=Session(), budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), stop=Event(),
            persist_raw=lambda body, observed_at_ns: None,
        )


def test_device_diagnostic_accepts_registered_h3c_mobile_router_profile(monkeypatch):
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(owner_module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    target = capture.IntegerConfigSnapshotTarget(1, 2, 3, 4, 5, 6, "PRIMARY", "192.0.2.1")
    budget = ResourceBudget()
    commands = []
    raw = []

    class Session:
        host = target.address

        def send_command_timing(self, command, **_kwargs):
            commands.append(command)
            if command == "display version":
                return "H3C Comware Software, Version 7.1.070, Release 6607P20\r\nMR01 uptime is 1 day"
            return f"{command} completed"

    stamp, payload, version_facts = owner_module.capture_device_diagnostic(
        target, device_kind="mr", session=Session(), budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), stop=Event(),
        persist_raw=lambda body, observed_at_ns: raw.append((body, observed_at_ns)),
    )

    assert commands == ["display version", "screen-length disable", "display diagnostic-information", "n"]
    assert raw == [(payload, stamp)]
    assert version_facts == {
        "software_version": "Version 7.1.070 Release 6607P20",
        "software_major": "7",
        "software_release": "6607P20",
    }


def test_device_diagnostic_route_requires_exact_private_native_dispatch(monkeypatch, tmp_path):
    calls = []

    class Scheduler:
        pass

    class Owner:
        operation = "DEVICE_DIAGNOSTIC"
        live_static_enrollment = SimpleNamespace(catalog=SimpleNamespace(root=tmp_path))

        def matches(self, catalog, launch_id):
            return catalog.root == tmp_path and launch_id == "a" * 32

        def has_request(self, request_id):
            return request_id == "b" * 32

        def run_scheduled(self, scheduler, device_id, address_id, request_id, active):
            calls.append((scheduler, device_id, address_id, request_id, active()))
            return {
                "task_id": "91", "session_id": "92", "outcome": "RAW_ONLY",
                "raw_receipt_sha256": "c" * 64,
            }

    monkeypatch.setattr(routes, "ProductRuntimeConfigSnapshotCoordinator", Owner)
    monkeypatch.setattr(routes, "CollectionScheduler", Scheduler)
    scheduler = Scheduler()
    def active():
        return True
    site = SimpleNamespace(site_id=7, directory=tmp_path / "7", active=active)
    app = FastAPI()

    @app.middleware("http")
    async def authenticate(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get(DESKTOP_SESSION_HEADER) == "d" * 32
        return await call_next(request)

    routes.install_persistent_device_diagnostic_routes(app, site, "a" * 32, owner=Owner(), scheduler=scheduler)
    endpoint = "/api/v2/integer/catalog/device-diagnostic/collect"
    params = {
        "site_id": "7", "requested_launch_id": "a" * 32,
        "device_id": "9007199254740993", "address_id": "9007199254740994",
    }
    headers = {DESKTOP_SESSION_HEADER: "d" * 32, "x-netconsole-device-diagnostic-request": "b" * 32}

    with TestClient(app) as client:
        denied = client.post(endpoint, params=params, headers={DESKTOP_SESSION_HEADER: "x" * 32})
        assert denied.status_code == 401
        assert denied.headers["cache-control"] == "no-store"

        wrong_request = client.post(endpoint, params=params, headers={
            DESKTOP_SESSION_HEADER: "d" * 32,
            "x-netconsole-device-diagnostic-request": "e" * 32,
        })
        assert wrong_request.status_code == 403

        response = client.post(endpoint, params=params, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json() == {
            "site_id": "7", "launch_id": "a" * 32,
            "device_id": "9007199254740993", "address_id": "9007199254740994",
            "task_id": "91", "session_id": "92", "status": "raw_only",
            "count": None, "raw_receipt_sha256": "c" * 64,
        }
        assert calls == [(scheduler, 9007199254740993, 9007199254740994, "b" * 32, True)]

        for changed in (
            params | {"device_id": "01"},
            params | {"address_id": "1", "extra": "unexpected"},
            params | {"site_id": "8"},
        ):
            result = client.post(endpoint, params=changed, headers=headers)
            assert result.status_code in {400, 409}
        assert len(calls) == 1


def test_software_version_current_route_returns_exact_integer_scope_as_strings(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "netconsole.repositories.v2_config_snapshot_schema.require_device_diagnostic_schema",
        lambda site: None,
    )
    monkeypatch.setattr(
        "netconsole.repositories.v2_persistent_device_software_version.read_device_software_version_current",
        lambda site, **scope: {
            "status": "observed", "device_id": scope["device_id"], "address_id": scope["address_id"],
            "source_id": 9007199254740995, "generation_id": 9007199254740997, "role": "BACKUP",
            "observed_at_ns": "123", "evidence": "a" * 64, "software_version": "Comware 7.1.070",
            "software_major": "7", "software_release": "7.1.070",
        },
    )
    site = SimpleNamespace(site_id=7, directory=tmp_path / "7", active=lambda: True)
    app = FastAPI()

    @app.middleware("http")
    async def authenticate(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get(DESKTOP_SESSION_HEADER) == "d" * 32
        return await call_next(request)

    routes.install_persistent_device_diagnostic_routes(app, site, "a" * 32, owner=None, scheduler=None)
    endpoint = "/api/v2/integer/catalog/device-diagnostic/software-version/current"
    params = {
        "site_id": "7", "requested_launch_id": "a" * 32,
        "device_id": "9007199254740993", "address_id": "9007199254740994",
    }
    with TestClient(app) as client:
        denied = client.get(endpoint, params=params)
        assert denied.status_code == 401
        result = client.get(endpoint, params=params, headers={DESKTOP_SESSION_HEADER: "d" * 32})
        assert result.status_code == 200, result.text
        assert result.json()["source_id"] == "9007199254740995"
        assert result.json()["generation_id"] == "9007199254740997"
        assert result.json()["device_id"] == params["device_id"]
        assert result.json()["address_id"] == params["address_id"]
        assert result.headers["cache-control"] == "no-store"
        assert client.get(endpoint, params={**params, "extra": "1"},
                          headers={DESKTOP_SESSION_HEADER: "d" * 32}).status_code == 400


def test_software_version_history_route_pages_exact_integer_target(monkeypatch, tmp_path):
    calls = []
    owned = object()

    def require_schema(site):
        assert site is owned

    @contextmanager
    def hold_site():
        yield owned, None, None

    monkeypatch.setattr("netconsole.repositories.v2_config_snapshot_schema.require_device_diagnostic_schema", require_schema)

    def read_history(site, **scope):
        assert site is owned
        calls.append(scope)
        return (({
            "task_id": 9007199254740997, "session_id": 9007199254740998, "site_id": 7,
            "device_id": scope["device_id"], "address_id": scope["address_id"],
            "source_id": 9007199254740999, "generation_id": 9007199254741001,
            "role": "BACKUP", "observed_at_ns": "1735689600000000000", "evidence": "a" * 64,
            "raw_receipt_sha256": "b" * 64,
            "software_version": "Comware 7.1.070", "software_major": "7", "software_release": "7.1.070",
        },), (1735689600000000000, 9007199254740997))

    monkeypatch.setattr(
        "netconsole.repositories.v2_persistent_device_software_version.read_device_software_version_history",
        read_history,
    )
    site = SimpleNamespace(site_id=7, directory=tmp_path / "7", active=lambda: True)
    runtime = SimpleNamespace(hold_site=hold_site)
    app = FastAPI()

    @app.middleware("http")
    async def authenticate(request, call_next):
        request.state.desktop_session_authenticated = request.headers.get(DESKTOP_SESSION_HEADER) == "d" * 32
        return await call_next(request)

    routes.install_persistent_device_diagnostic_routes(app, site, "a" * 32, owner=None, scheduler=None, runtime=runtime)
    endpoint = "/api/v2/integer/catalog/device-diagnostic/software-version/history"
    params = {
        "site_id": "7", "requested_launch_id": "a" * 32,
        "device_id": "9007199254740993", "address_id": "9007199254740994", "limit": "1",
    }
    headers = {DESKTOP_SESSION_HEADER: "d" * 32}
    with TestClient(app) as client:
        denied = client.get(endpoint, params=params)
        assert denied.status_code == 401
        result = client.get(endpoint, params=params, headers=headers)
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["items"][0]["task_id"] == "9007199254740997"
        assert body["items"][0]["generation_id"] == "9007199254741001"
        assert body["items"][0]["raw_receipt_sha256"] == "b" * 64
        assert body["next_cursor"] == {
            "observed_at_ns": "1735689600000000000", "task_id": "9007199254740997",
        }
        cursor = params | {"after_observed_at_ns": "1735689600000000000", "after_task_id": "9007199254740997"}
        assert client.get(endpoint, params=cursor, headers=headers).status_code == 200
        assert calls[-1]["after"] == (1735689600000000000, 9007199254740997)
        assert client.get(endpoint, params=params | {"after_task_id": "9"}, headers=headers).status_code == 400
        assert client.get(endpoint, params=params | {"extra": "1"}, headers=headers).status_code == 400
