from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import sys
from types import ModuleType

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.core.v2_integer_identity import JSON_MAX_SAFE_ID
from netconsole.repositories import v2_integer_foundation as foundation


@dataclass(frozen=True)
class ParentChildIdentity:
    child_kind: str
    scope_target_id: int
    target_id: int
    resource_id: int | None
    address_id: int
    address_role: str


@dataclass
class Parent:
    parent_task_id: int
    site_id: int
    operation: str
    idempotency_key: str
    scope: object
    static_revision: str
    address_role: str
    revision: int = 0
    cancel_intent: bool = False
    aggregate_state: str = "PENDING"

    def restore_scope(self):
        return self.scope


@dataclass
class Child:
    identity: ParentChildIdentity
    state: str = "PENDING"
    latest_attempt: object | None = None
    child_ref: str = "child-1"


@dataclass(frozen=True)
class Address:
    address_id: str
    role: str
    address: str


@dataclass(frozen=True)
class Target:
    device_id: str
    kind: str
    name: str
    organization_id: str | None
    addresses: tuple[Address, ...]
    ac_id: str | None = None
    ac_name: str | None = None
    ac_organization_id: str | None = None
    ac_state: str = "not_applicable"


@dataclass(frozen=True)
class Scope:
    site_id: int
    address_role: str
    static_revision: str
    scope_snapshot_id: str
    targets: tuple[Target, ...]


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
    address_id = site.register_management_address(device_id, "PRIMARY", "192.0.2.33")

    class Runtime:
        enrollment = type("Enrollment", (), {"site_id": site.site_id})()

        @contextmanager
        def hold_site(self):
            yield site, None, None

    runtime = Runtime()
    runtime.device_id = device_id
    runtime.address_id = address_id
    return site, runtime, device_id, address_id


def _install_fake_scope(monkeypatch, site, device_id, address_id):
    module = ModuleType("netconsole.application.rail_transit.v2_frozen_static_scope")
    module.FrozenStaticScopeSnapshot = Scope

    def capture_frozen_static_scope(selected_site, *, address_role="PRIMARY"):
        raw = selected_site.export_static_snapshot()
        target = Target(
            str(device_id), "switch", "SW-1", None,
            (Address(str(address_id), address_role, "192.0.2.33"),),
        )
        return Scope(selected_site.site_id, address_role, sha256(raw).hexdigest(), "b" * 64, (target,))

    module.capture_frozen_static_scope = capture_frozen_static_scope
    monkeypatch.setitem(sys.modules, module.__name__, module)


def _install_fake_journal(monkeypatch, *, parent_id=101):
    module = ModuleType("netconsole.repositories.v2_parent_child_journal")
    module.ParentChildIdentity = ParentChildIdentity
    parents: dict[int, Parent] = {}
    children_by_parent: dict[int, list[Child]] = {}
    idempotency: dict[tuple[int, str], int] = {}
    request_bindings: dict[tuple[int, str], tuple[object, tuple[object, ...]]] = {}

    def create_parent_journal(site, *, operation, idempotency_key, scope, children):
        from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
        assert isinstance(site, _ReadOnlySite) and site.active()
        key = (site.site_id, idempotency_key)
        if key in idempotency:
            if request_bindings[key] != (scope, tuple(children)):
                raise ValueError("idempotency key is already bound to a different parent request")
            return parents[idempotency[key]]
        parent = Parent(parent_id, site.site_id, operation, idempotency_key, scope, scope.static_revision, scope.address_role)
        parents[parent.parent_task_id] = parent
        children_by_parent[parent.parent_task_id] = [Child(identity, child_ref=f"child-{index}") for index, identity in enumerate(children)]
        idempotency[key] = parent.parent_task_id
        request_bindings[key] = (scope, tuple(children))
        return parent

    def read_parent_journal(site, task_id):
        from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
        assert isinstance(site, _ReadOnlySite) and site.active()
        parent = parents[task_id]
        if parent.site_id != site.site_id:
            raise KeyError(task_id)
        return parent

    def read_parent_children(site, task_id):
        read_parent_journal(site, task_id)
        return tuple(children_by_parent[task_id])

    def read_unfinished_parent_journals_page(site, *, after_parent_task_id=0, limit):
        assert limit == 64
        return tuple(parent for parent in parents.values() if parent.parent_task_id > after_parent_task_id and parent.site_id == site.site_id and parent.aggregate_state not in {"SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED"})

    def request_parent_cancel(site, task_id, *, expected_revision):
        parent = read_parent_journal(site, task_id)
        assert parent.revision == expected_revision
        parent.cancel_intent = True
        parent.aggregate_state = "CANCEL_REQUESTED"
        parent.revision += 1
        return parent

    def finish_pending_child(site, task_id, child_ref, *, expected_revision, outcome):
        parent = read_parent_journal(site, task_id)
        assert parent.revision == expected_revision
        child = next(item for item in children_by_parent[task_id] if item.child_ref == child_ref)
        child.state = outcome
        parent.revision += 1
        if all(item.state in {"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED", "DRAIN_UNCONFIRMED"} for item in children_by_parent[task_id]):
            parent.aggregate_state = "CANCELLED" if outcome == "CANCELLED" else "FAILED"
        return parent

    def unexpected(*args, **kwargs):
        raise AssertionError("unexpected owner attempt in route-only contract test")

    module.create_parent_journal = create_parent_journal
    module.read_parent_journal = read_parent_journal
    module.read_parent_children = read_parent_children
    module.read_unfinished_parent_journals_page = read_unfinished_parent_journals_page
    module.request_parent_cancel = request_parent_cancel
    module.finish_pending_child = finish_pending_child
    module.finish_child_attempt = unexpected
    module.resolve_child_drain = unexpected
    module.admit_parent_child_attempt = unexpected
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module, parents, children_by_parent


def _client(site, runtime, monkeypatch):
    _install_fake_journal(monkeypatch)
    app = FastAPI()

    @app.middleware("http")
    async def desktop_auth(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    _install_fake_scope(monkeypatch, site, runtime.device_id, runtime.address_id)
    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    def no_dispatch(self, journal_site, parent, scope, *, request_id_factory):
        assert journal_site.site_id == site.site_id
        return parent, ()

    monkeypatch.setattr(route.TracksideOpticalParentService, "start_pending", no_dispatch)
    route.install_persistent_trackside_optical_parent_route(app, site, "a" * 32, runtime=runtime, adapters={})
    return TestClient(app)


def test_real_http_start_current_status_stop_and_idempotent_replay(route_runtime, monkeypatch):
    site, runtime, _device_id, _address_id = route_runtime
    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"

    idle = client.get(f"{base}/current?{scope}").json()
    assert idle["status"] == "idle" and idle["parent_task_id"] is None
    assert idle["summary"]["total"] == 0 and idle["items"] == []

    headers = {"Idempotency-Key": "123456789abc123456789abc12345678"}
    body = {"organization_id": None, "include_descendants": True, "ap_name": None, "role": "PRIMARY"}
    started = client.post(f"{base}/start?{scope}", headers=headers, json=body)
    assert started.status_code == 202
    payload = started.json()
    assert payload["status"] == "preparing"
    assert payload["items"][0]["address"] == "192.0.2.33"
    assert payload["parent_task_id"] == 101 and payload["site_id"] == site.site_id
    parent_id = payload["parent_task_id"]

    replay = client.post(f"{base}/start?{scope}", headers=headers, json=body)
    assert replay.status_code == 202 and replay.json()["parent_task_id"] == parent_id
    assert client.get(f"{base}/current?{scope}").json()["parent_task_id"] == parent_id
    status_response = client.get(f"{base}/status?{scope}&parent_task_id={parent_id}")
    assert status_response.status_code == 200 and status_response.json()["parent_task_id"] == parent_id
    assert client.get(f"{base}/status?{scope}&parent_task_id=01").status_code == 404

    stopped = client.post(f"{base}/stop?{scope}&parent_task_id={parent_id}")
    assert stopped.status_code == 200 and stopped.json()["status"] == "cancelled"
    assert stopped.json()["items"][0]["state"] == "cancelled"
    assert client.get(f"{base}/current?{scope}").json()["status"] == "idle"


def test_start_returns_before_slow_child_dispatch(route_runtime, monkeypatch):
    from threading import Event, Thread

    site, runtime, _device_id, _address_id = route_runtime
    module, _parents, _children = _install_fake_journal(monkeypatch)
    app = FastAPI()
    _install_fake_scope(monkeypatch, site, runtime.device_id, runtime.address_id)
    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    @app.middleware("http")
    async def desktop_auth(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    entered = Event()
    release = Event()

    def slow_dispatch(self, journal_site, parent, scope, *, request_id_factory):
        entered.set()
        assert release.wait(timeout=5)
        return parent, ()

    monkeypatch.setattr(route.TracksideOpticalParentService, "start_pending", slow_dispatch)
    route.install_persistent_trackside_optical_parent_route(app, site, "a" * 32, runtime=runtime, adapters={})
    context = TestClient(app)
    client = context.__enter__()
    shutdown_done = Event()
    shutdown_thread = None
    started = client.post(
        f"/api/v2/integer/catalog/fit-ap-optical/parent/start?site_id={site.site_id}&requested_launch_id={'a' * 32}",
        headers={"Idempotency-Key": "123456789abc123456789abc12345678"},
        json={"organization_id": None, "include_descendants": True, "ap_name": None, "role": "PRIMARY"},
    )
    try:
        assert started.status_code == 202
        assert started.json()["parent_task_id"] == 101
        assert entered.wait(timeout=2)
        shutdown_thread = Thread(
            target=lambda: (context.__exit__(None, None, None), shutdown_done.set()),
        )
        shutdown_thread.start()
        assert not shutdown_done.wait(timeout=0.05)
    finally:
        release.set()
        if shutdown_thread is not None:
            shutdown_thread.join(timeout=2)
        if not shutdown_done.is_set():
            context.__exit__(None, None, None)
        assert shutdown_done.is_set()


def test_startup_recovery_terminalizes_cancelled_parent_without_dispatch(route_runtime, monkeypatch):
    from threading import Event

    site, runtime, device_id, address_id = route_runtime
    module, parents, children_by_parent = _install_fake_journal(monkeypatch)
    _install_fake_scope(monkeypatch, site, device_id, address_id)
    from netconsole.application.rail_transit.v2_frozen_static_scope import capture_frozen_static_scope
    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    scope = capture_frozen_static_scope(site)
    parent = Parent(101, site.site_id, "FIT_AP_OPTICAL_PARENT", "1" * 32, scope, scope.static_revision, "PRIMARY", revision=1, cancel_intent=True, aggregate_state="CANCEL_REQUESTED")
    child = Child(ParentChildIdentity("SWITCH_PORT_INVENTORY", device_id, device_id, None, address_id, "PRIMARY"))
    parents[parent.parent_task_id] = parent
    children_by_parent[parent.parent_task_id] = [child]

    recovery_finished = Event()
    original_recover = route.TracksideOpticalParentService.recover

    def observe_recovery(self, journal_site, parent_task_id):
        result = original_recover(self, journal_site, parent_task_id)
        recovery_finished.set()
        return result

    def reject_dispatch(self, *args, **kwargs):
        raise AssertionError("startup recovery must not dispatch or replay a parent")

    monkeypatch.setattr(route.TracksideOpticalParentService, "recover", observe_recovery)
    monkeypatch.setattr(route.TracksideOpticalParentService, "start_pending", reject_dispatch)
    app = FastAPI()

    @app.middleware("http")
    async def desktop_auth(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    route.install_persistent_trackside_optical_parent_route(app, site, "a" * 32, runtime=runtime, adapters={})
    with TestClient(app) as client:
        assert recovery_finished.wait(timeout=2)
        assert parents[parent.parent_task_id].aggregate_state == "CANCELLED"
        assert children_by_parent[parent.parent_task_id][0].state == "CANCELLED"
        current = client.get(
            f"/api/v2/integer/catalog/fit-ap-optical/parent/current?site_id={site.site_id}&requested_launch_id={'a' * 32}"
        )
        assert current.status_code == 200 and current.json()["status"] == "idle"


def test_route_rejects_changed_idempotency_scope_and_invalid_role(route_runtime, monkeypatch):
    site, runtime, _device_id, _address_id = route_runtime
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


def test_parent_and_child_task_ids_use_safe_integer_wire_contract(route_runtime, monkeypatch):
    from netconsole.backend.v2_product_trackside_optical_parent_route import _wire

    site, _runtime, device_id, address_id = route_runtime
    _install_fake_scope(monkeypatch, site, device_id, address_id)
    from netconsole.application.rail_transit.v2_frozen_static_scope import capture_frozen_static_scope
    scope = capture_frozen_static_scope(site)
    parent = Parent(JSON_MAX_SAFE_ID + 9, site.site_id, "FIT_AP_OPTICAL_PARENT", "a" * 32, scope, scope.static_revision, "PRIMARY")
    child = Child(ParentChildIdentity("SWITCH_PORT_INVENTORY", JSON_MAX_SAFE_ID + 11, JSON_MAX_SAFE_ID + 11, None, JSON_MAX_SAFE_ID + 12, "PRIMARY"))
    child.state = "RUNNING"
    child.latest_attempt = type("Attempt", (), {"owner_task_id": JSON_MAX_SAFE_ID + 13, "owner_session_id": JSON_MAX_SAFE_ID + 14, "fact_count": None, "raw_receipt_sha256": None})()
    wire = _wire(parent, (child,), "a" * 32, site)
    assert wire["parent_task_id"] == str(JSON_MAX_SAFE_ID + 9)
    assert wire["items"][0]["target_id"] == str(JSON_MAX_SAFE_ID + 11)
    assert wire["items"][0]["address_id"] == str(JSON_MAX_SAFE_ID + 12)
    assert wire["items"][0]["task_id"] == str(JSON_MAX_SAFE_ID + 13)
    assert wire["items"][0]["session_id"] == str(JSON_MAX_SAFE_ID + 14)
