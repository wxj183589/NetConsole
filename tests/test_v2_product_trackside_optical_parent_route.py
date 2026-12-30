from __future__ import annotations

from contextlib import closing, contextmanager
from hashlib import sha256
import json
from types import SimpleNamespace
from threading import Event
from time import monotonic, sleep

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from netconsole.backend.v2_product_trackside_optical_parent_route import (
    _children,
    install_persistent_trackside_optical_parent_route,
)
from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_selection
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401

_SWITCH_ID = 9_007_199_254_740_993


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
    line_id = site.register_organization("Route test line", "line")
    site.register_site_profile("Route test site", line_id)
    site.set_syslog_settings()
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("INSERT INTO devices(device_id,name,kind,org_id,retired) VALUES (?,?,?,?,?)",
                   (_SWITCH_ID, "SW-1", "switch", line_id, 0))
    site.register_management_address(_SWITCH_ID, "PRIMARY", "192.0.2.33")
    site.register_management_address(_SWITCH_ID, "BACKUP", "192.0.2.34")
    write_device_metadata(site, _SWITCH_ID, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)

    class Runtime:
        enrollment = type("Enrollment", (), {"site_id": site.site_id})()

        @contextmanager
        def hold_site(self):
            closed = Event()
            try:
                yield _ReadOnlySite(site.directory, site.site_id, closed), None, None
            finally:
                closed.set()

    return site, Runtime()


def _client(site, runtime, monkeypatch, *, adapters=None, catalog=None, launch_id="a" * 32):
    app = FastAPI()

    @app.middleware("http")
    async def desktop_auth(request, call_next):
        request.state.desktop_session_authenticated = True
        return await call_next(request)

    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    def no_dispatch(self, native_site, parent, scope, *, request_id_factory, stopping):
        return parent, ()

    monkeypatch.setattr(route.TracksideOpticalParentService, "start_pending", no_dispatch)
    if catalog is None:
        catalog = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    install_persistent_trackside_optical_parent_route(
        app, catalog, launch_id, runtime=runtime, launch_stopping=lambda: False, adapters=adapters or {},
    )
    return TestClient(app)


@pytest.fixture
def catalog_parent(ordinary, monkeypatch):  # noqa: F811
    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
    from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
    from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
    from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

    site = ordinary.site
    line = site.register_organization("Parent lifecycle line", "line")
    site.register_site_profile("Parent lifecycle site", line)
    switch = site.register_device("Parent lifecycle switch", kind="switch")
    switch_address = site.register_management_address(switch, "PRIMARY", "192.0.2.193")

    @contextmanager
    def live_scope(_enrollment, **_options):
        closed = Event()
        try:
            yield _ReadOnlySite(site.directory, site.site_id, closed, domains=("static",))
        finally:
            closed.set()

    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live_scope)
    token = "f" * 32
    def sample():
        return ResourceSample(0)

    @contextmanager
    def open_product(runtime, optical):
        budget = ResourceBudget()
        owners = {"FIT_AP_OPTICAL": optical}
        for operation, coordinator in (
            ("AC_FIT_AP_RESOURCES", ProductRuntimeAcResourceCoordinator),
            ("SWITCH_LLDP", ProductRuntimeSwitchLldpCoordinator),
            ("SWITCH_PORT_INVENTORY", ProductRuntimeSwitchPortCoordinator),
        ):
            owners[operation] = coordinator(runtime, operation, budget=budget, sample=sample)
        with catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token=token, launch_id=runtime.launch_id,
            live_static_enrollment=runtime.live_static_enrollment,
            runtime_admission=runtime, runtime_finite_owners=owners,
        ) as app:
            yield SimpleNamespace(
                app=app, site=site, ac_owner=owners["AC_FIT_AP_RESOURCES"], headers={DESKTOP_SESSION_HEADER: token},
                switch=switch, switch_address=switch_address, owners=owners,
                stop_scope={"site_id": str(site.site_id), "launch_id": runtime.launch_id},
                parent_scope={"site_id": str(site.site_id), "requested_launch_id": runtime.launch_id},
                open_product=open_product,
            )

    with open_product(ordinary.runtime, ordinary.coordinator) as product:
        yield product


def test_catalog_parent_rejects_start_after_unified_stop(catalog_parent):
    product = catalog_parent
    path = "/api/v2/integer/catalog/fit-ap-optical/parent"
    with TestClient(product.app) as client:
        def stop_launch():
            return client.post("/api/v2/integer/unattended/stop", params=product.stop_scope, headers=product.headers)

        deadline = monotonic() + 5
        stopped = stop_launch()
        while stopped.status_code == 202 and monotonic() < deadline:
            sleep(0.01)
            stopped = stop_launch()
        assert stopped.status_code == 200, stopped.text
        rejected = client.post(
            f"{path}/start", params=product.parent_scope,
            headers=product.headers | {"Idempotency-Key": "e" * 32}, json={"role": "PRIMARY"},
        )
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["detail"] == "persistent V2 launch is stopping"
        current = client.get(f"{path}/current", params=product.parent_scope, headers=product.headers)
        assert current.status_code == 200 and current.json()["status"] == "idle"
    with closing(product.site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM parent_task_journals").fetchone() == (0,)


def test_unified_stop_drains_independent_recovered_parents(catalog_parent, ordinary, monkeypatch):  # noqa: F811
    from netconsole.backend import v2_product_runtime_admission as admission
    from netconsole.backend import v2_product_trackside_optical_parent_route as route
    from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
    from netconsole.repositories.v2_parent_child_journal import read_parent_journal

    product = catalog_parent
    service = route.TracksideOpticalParentService
    dispatches = []

    def leave_pending(self, site, parent, scope, *, request_id_factory):
        dispatches.append(parent.parent_task_id)
        return parent, ()

    monkeypatch.setattr(service, "start_pending", leave_pending)
    parent_ids = []
    # Leave the journals as an interrupted launch would, skipping graceful shutdown.
    with closing(TestClient(product.app)) as original:
        for key in ("a" * 32, "b" * 32):
            response = original.post(
                f"{route._PATH}/start", params=product.parent_scope,
                headers=product.headers | {"Idempotency-Key": key}, json={"role": "PRIMARY"},
            )
            assert response.status_code == 202, response.text
            parent_ids.append(int(response.json()["parent_task_id"]))

    first, second = parent_ids
    original_dispatches = list(dispatches)
    blocked = True
    attempts = []
    cancel = service.cancel

    def cancel_with_failure(self, site, parent_id, **kwargs):
        attempts.append(parent_id)
        if blocked and parent_id == first:
            raise RuntimeError("synthetic first parent drain failure")
        return cancel(self, site, parent_id, **kwargs)

    # Model startup reconciliation with no terminal evidence for either parent.
    monkeypatch.setattr(service, "recover", lambda self, site, parent_id: read_parent_journal(site, parent_id))
    monkeypatch.setattr(service, "cancel", cancel_with_failure)
    runtime = admission.ProductRuntimeAdmission(ordinary.runtime._selection, ordinary.runtime._receipt, "b" * 32)
    optical = ProductRuntimeOpticalCoordinator(
        runtime, "FIT_AP_OPTICAL", budget=ordinary.coordinator._budget, sample=ordinary.coordinator._sample,
    )
    with product.open_product(runtime, optical) as cold, TestClient(cold.app) as client:
        def stop():
            return client.post("/api/v2/integer/unattended/stop", params=cold.stop_scope, headers=cold.headers)

        try:
            deadline = monotonic() + 5
            stopped = stop()
            while not attempts and monotonic() < deadline:
                sleep(0.01)
                stopped = stop()
            assert (stopped.status_code, stopped.json()["state"]) == (202, "DRAIN_PENDING"), stopped.text
            assert attempts == [first, second]
            with runtime.hold_site() as (site, _, __):
                assert read_parent_journal(site, first).aggregate_state == "PENDING"
                assert read_parent_journal(site, second).aggregate_state == "CANCELLED"

            retry = stop()
            assert (retry.status_code, retry.json()["state"]) == (202, "DRAIN_PENDING"), retry.text
            assert attempts == [first, second, first]
        finally:
            blocked = False
            finished = stop()
        assert (finished.status_code, finished.json()["state"]) == (200, "DRAINED"), finished.text
        assert stop().json() == finished.json()
        with runtime.hold_site() as (site, _, __):
            assert read_parent_journal(site, first).aggregate_state == "CANCELLED"
    assert dispatches == original_dispatches


def test_early_trackside_startup_recovery_is_reused(catalog_parent, monkeypatch):
    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    scans = []
    monkeypatch.setattr(route, "recover_retired_trackside_owners", lambda runtime, _parents: scans.append(runtime))
    app = catalog_parent.app
    app.state.recover_trackside_parents()
    with TestClient(app):
        app.state.recover_trackside_parents()
    assert len(scans) == 1


@pytest.mark.parametrize("paused_worker", ["dispatch_parent", "recover_unfinished_parents"])
def test_catalog_shutdown_waits_for_optical_parent_work(catalog_parent, monkeypatch, paused_worker):
    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    product = catalog_parent
    path = "/api/v2/integer/catalog/fit-ap-optical/parent"
    entered = Event()
    release = Event()
    calls = []
    to_thread = route.asyncio.to_thread

    async def pause_before_native_work(function, *args):
        if function.__name__ == paused_worker:
            calls.append(args)
            entered.set()
            assert await to_thread(release.wait, 5)
        return await to_thread(function, *args)

    monkeypatch.setattr(route.asyncio, "to_thread", pause_before_native_work)
    with TestClient(product.app) as client:
        try:
            parent = None
            if paused_worker == "dispatch_parent":
                started = client.post(
                    f"{path}/start", params=product.parent_scope,
                    headers=product.headers | {"Idempotency-Key": "d" * 32}, json={"role": "PRIMARY"},
                )
                assert started.status_code == 202, started.text
                parent = started.json()["parent_task_id"]

            assert entered.wait(timeout=2)
            if parent is not None:
                replay = client.post(
                    f"{path}/start", params=product.parent_scope,
                    headers=product.headers | {"Idempotency-Key": "d" * 32}, json={"role": "PRIMARY"},
                )
                assert replay.status_code == 202 and replay.json()["parent_task_id"] == parent
            stopped = client.post("/api/v2/integer/unattended/stop", params=product.stop_scope, headers=product.headers)
            assert stopped.status_code == 202, stopped.text
            assert stopped.json()["state"] == "DRAIN_PENDING"
            assert product.app.state.probe_owned_shutdown() == "pending"
            rejected = client.post(
                f"{path}/start", params=product.parent_scope,
                headers=product.headers | {"Idempotency-Key": "a" * 32}, json={"role": "PRIMARY"},
            )
            assert rejected.status_code == 409, rejected.text
            if parent is not None:
                scope = product.parent_scope | {"parent_task_id": parent}
                with closing(product.site._open("tasks")) as db:
                    assert db.execute(
                        "SELECT cancel_intent FROM parent_task_journals WHERE parent_task_id=?", (int(parent),),
                    ).fetchone() == (1,)
                readback = client.get(f"{path}/status", params=scope, headers=product.headers)
                assert readback.status_code == 200 and readback.json()["status"] == "cancel_requested"
        finally:
            release.set()

        deadline = monotonic() + 2
        result = product.app.state.probe_owned_shutdown()
        while result == "pending" and monotonic() < deadline:
            sleep(0.01)
            result = product.app.state.probe_owned_shutdown()
        assert result == "closed"
        assert len(calls) == 1
        if parent is not None:
            readback = client.get(f"{path}/status", params=scope, headers=product.headers)
            assert readback.status_code == 200, readback.text
            assert readback.json()["parent_task_id"] == parent
            assert readback.json()["status"] == "cancelled"
            assert {row["state"] for row in readback.json()["items"]} == {"cancelled"}
    with closing(product.site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM parent_task_journals").fetchone() == (int(parent is not None),)
        assert db.execute("SELECT COUNT(*) FROM parent_child_attempts").fetchone() == (0,)


def test_optical_parent_scope_over_journal_bound_returns_client_error():
    targets = tuple(
        SimpleNamespace(
            kind="switch", device_id=device_id, organization_id=None,
            addresses=(SimpleNamespace(address_id=device_id, role="PRIMARY", address=f"10.0.{device_id // 250}.{device_id % 250 + 1}"),),
            address_state="ready", name=f"SW-{device_id}",
        )
        for device_id in range(1, 5002)
    )
    scope = SimpleNamespace(targets=targets)

    with pytest.raises(HTTPException) as failure:
        _children(
            scope, ap_name=None, allowed=None, ac_addresses={}, preview_fingerprint=None,
        )

    assert failure.value.status_code == 422
    assert failure.value.detail["code"] == "FIT_AP_OPTICAL_SCOPE_TOO_LARGE"


@pytest.mark.parametrize(
    ("address_state", "addresses", "expected_state"),
    [("missing", (), "missing_address"), ("ambiguous", ("a", "b"), "ambiguous_address")],
)
def test_whole_site_scope_rejects_switches_without_one_selected_address(
    address_state, addresses, expected_state,
):
    target = SimpleNamespace(
        kind="switch", device_id="42", name="SW-42", organization_id=None,
        addresses=tuple(
            SimpleNamespace(address_id=str(index + 1), role="PRIMARY", address=f"192.0.2.{index + 10}")
            for index, _address in enumerate(addresses)
        ),
        address_state=address_state,
    )

    with pytest.raises(HTTPException) as failure:
        _children(
            SimpleNamespace(targets=(target,)), ap_name=None, allowed=None,
            ac_addresses={}, preview_fingerprint=None,
        )

    assert failure.value.status_code == 422
    assert failure.value.detail["code"] == "SWITCH_OPTICAL_SCOPE_INCOMPLETE"
    assert failure.value.detail["details"]["switches"] == [
        {"device_id": 42, "name": "SW-42", "address_state": expected_state}
    ]


def test_start_rejects_missing_switch_address_without_creating_parent(route_runtime, monkeypatch):
    site, runtime = route_runtime
    switch_id = site.register_device("SW-2", kind="switch")
    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"
    response = client.post(
        f"{base}/start?{scope}",
        headers={"Idempotency-Key": "523456789abc123456789abc12345678"},
        json={"organization_id": None, "include_descendants": True, "ap_name": None, "role": "PRIMARY"},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "SWITCH_OPTICAL_SCOPE_INCOMPLETE"
    assert response.json()["detail"]["details"]["switches"] == [
        {"device_id": switch_id, "name": "SW-2", "address_state": "missing_address"}
    ]
    current = client.get(f"{base}/current?{scope}").json()
    assert current["status"] == "idle" and current["items"] == []


def test_start_rejects_closed_catalog_scope_before_creating_parent(route_runtime, monkeypatch):
    site, runtime = route_runtime
    closed = Event()
    closed.set()
    catalog = _ReadOnlySite(site.directory, site.site_id, closed, domains=("static",))
    client = _client(site, runtime, monkeypatch, catalog=catalog)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    scope = {"site_id": str(site.site_id), "requested_launch_id": "a" * 32}
    raw_before = set((site.directory / "raw").rglob("*"))

    rejected = client.post(f"{base}/start", params=scope,
                           headers={"Idempotency-Key": "523456789abc123456789abc12345678"}, json={"role": "PRIMARY"})

    assert rejected.status_code == 409
    assert rejected.json()["detail"] == "persistent V2 scope changed"
    current = client.get(f"{base}/current", params=scope)
    assert current.status_code == 409
    assert current.json()["detail"] == "persistent V2 scope changed"
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM parent_task_journals").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)
    assert set((site.directory / "raw").rglob("*")) == raw_before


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
    assert {row["target_id"] for row in payload["items"]} == {str(_SWITCH_ID)}
    assert {item["kind"] for item in payload["items"]} == {"SWITCH_PORT_INVENTORY", "SWITCH_LLDP"}
    assert payload["summary"]["by_kind"]["SWITCH_PORT_INVENTORY"]["total"] == 1
    assert payload["summary"]["by_kind"]["SWITCH_LLDP"]["total"] == 1
    parent_id = payload["parent_task_id"]

    replay = client.post(f"{base}/start?{scope}", headers=headers, json=body)
    assert replay.status_code == 202 and replay.json()["parent_task_id"] == parent_id
    assert client.get(f"{base}/current?{scope}").json()["parent_task_id"] == parent_id
    status_response = client.get(f"{base}/status?{scope}&parent_task_id={parent_id}")
    assert status_response.status_code == 200 and status_response.json()["parent_task_id"] == parent_id
    for invalid in (f"0{parent_id}", f"%2B{parent_id}", "0", "-1", "9223372036854775808"):
        assert client.get(f"{base}/status?{scope}&parent_task_id={invalid}").status_code == 400
        assert client.post(f"{base}/stop?{scope}&parent_task_id={invalid}").status_code == 400

    stopped = client.post(f"{base}/stop?{scope}&parent_task_id={parent_id}")
    assert stopped.status_code == 200 and stopped.json()["status"] == "cancelled"
    assert stopped.json()["items"][0]["state"] == "cancelled"
    assert client.get(f"{base}/current?{scope}").json()["status"] == "idle"


@pytest.mark.parametrize("race", ("before_cancel_intent", "before_pending_close"))
def test_parent_stop_reconciles_concurrent_ownerless_result(route_runtime, monkeypatch, race):
    from netconsole.repositories import v2_parent_child_journal as journal

    site, runtime = route_runtime
    request_cancel = journal.request_parent_cancel
    finish_pending = journal.finish_pending_child
    winning_result = None

    def finish_before_cancel(view, task_id, *, expected_revision):
        nonlocal winning_result
        if winning_result is None:
            child = journal.read_parent_children(view, task_id)[0]
            finish_pending(view, task_id, child.child_ref, expected_revision=expected_revision, outcome="FAILED")
            winning_result = child.child_ref
        return request_cancel(view, task_id, expected_revision=expected_revision)

    def finish_before_close(view, task_id, child_ref, *, expected_revision, outcome):
        nonlocal winning_result
        if winning_result is None:
            finish_pending(view, task_id, child_ref, expected_revision=expected_revision, outcome="CANCELLED")
            winning_result = child_ref
        return finish_pending(view, task_id, child_ref, expected_revision=expected_revision, outcome=outcome)

    if race == "before_cancel_intent":
        monkeypatch.setattr(journal, "request_parent_cancel", finish_before_cancel)
    else:
        monkeypatch.setattr(journal, "finish_pending_child", finish_before_close)
    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    query = {"site_id": str(site.site_id), "requested_launch_id": "a" * 32}
    start = client.post(base + "/start", params=query, headers={"Idempotency-Key": "c" * 32}, json={"role": "PRIMARY"})
    assert start.status_code == 202, start.text
    parent_id = int(start.json()["parent_task_id"])
    query["parent_task_id"] = str(parent_id)
    stopped = client.post(base + "/stop", params=query)
    assert stopped.status_code == 200, stopped.text
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    children = journal.read_parent_children(view, parent_id)
    winning_outcome = "FAILED" if race == "before_cancel_intent" else "CANCELLED"
    assert [child.state for child in children] == [
        winning_outcome if child.child_ref == winning_result else "CANCELLED" for child in children
    ]
    assert winning_result is not None and all(child.latest_attempt is None for child in children)
    assert client.post(base + "/stop", params=query).json() == stopped.json()


def test_archive_pages_terminal_parents_in_the_same_site_and_operation_across_launches(route_runtime, monkeypatch):
    from netconsole.backend import v2_product_trackside_optical_parent_route as route
    from netconsole.repositories.v2_parent_child_journal import (
        create_parent_journal, finish_pending_child, read_parent_children, read_parent_journal,
    )

    site, runtime = route_runtime
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    monkeypatch.setattr(route, "_ARCHIVE_PAGE_SIZE", 2)
    first = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    scope = {"site_id": str(site.site_id), "requested_launch_id": "a" * 32}
    with closing(site._open("tasks")) as db:
        schema = db.execute("SELECT name FROM sqlite_schema ORDER BY name").fetchall()
    empty = first.get(base + "/archive", params=scope)
    assert empty.status_code == 200
    assert empty.json() == {"site_id": scope["site_id"], "launch_id": "a" * 32, "items": [], "next_cursor": None}
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT name FROM sqlite_schema ORDER BY name").fetchall() == schema

    def start(client, selector, key, *, request_scope=scope):
        response = client.post(base + "/start", params=request_scope, json={"role": selector},
                               headers={"Idempotency-Key": key * 32})
        assert response.status_code == 202, response.text
        return str(response.json()["parent_task_id"])

    older = start(first, "PRIMARY", "1")
    assert first.post(base + "/stop", params=scope | {"parent_task_id": older}).json()["status"] == "cancelled"
    partial_id = start(first, "BACKUP", "2")
    partial = read_parent_journal(view, int(partial_id))
    children = read_parent_children(view, int(partial_id))
    partial = finish_pending_child(view, partial.parent_task_id, children[0].child_ref,
                                   expected_revision=partial.revision, outcome="FAILED")
    assert first.post(base + "/stop", params=scope | {"parent_task_id": partial_id}).json()["status"] == "partial"
    latest = start(first, "PRIMARY", "3")
    assert first.post(base + "/stop", params=scope | {"parent_task_id": latest}).json()["status"] == "cancelled"
    other = create_parent_journal(
        view, operation="OTHER_PARENT", idempotency_key="4" * 32, scope=partial.restore_scope(),
        children=tuple(child.identity for child in children),
    )
    for child in read_parent_children(view, other.parent_task_id):
        other = finish_pending_child(view, other.parent_task_id, child.child_ref,
                                     expected_revision=other.revision, outcome="FAILED")

    cold_scope = scope | {"requested_launch_id": "b" * 32}
    with _client(site, runtime, monkeypatch, launch_id="b" * 32) as cold:
        active = start(cold, "BACKUP", "5", request_scope=cold_scope)
        page = cold.get(base + "/archive", params=cold_scope)
        assert page.status_code == 200 and page.headers["Cache-Control"] == "no-store"
        assert page.json()["site_id"] == cold_scope["site_id"] and page.json()["launch_id"] == "b" * 32
        assert [(row["parent_task_id"], row["status"], row["role"]) for row in page.json()["items"]] == [
            (latest, "cancelled", "PRIMARY"), (partial_id, "partial", "BACKUP"),
        ]
        assert all(int(row["created_at_ns"]) > 0 for row in page.json()["items"])
        assert page.json()["next_cursor"] == partial_id
        tail = cold.get(base + "/archive", params=cold_scope | {"before_parent_task_id": partial_id})
        assert [row["parent_task_id"] for row in tail.json()["items"]] == [older]
        assert tail.json()["next_cursor"] is None
        assert str(cold.get(base + "/current", params=cold_scope).json()["parent_task_id"]) == active
        detail = cold.get(base + "/status", params=cold_scope | {"parent_task_id": partial_id}).json()
        assert detail["status"] == "partial"
        assert {(item["state"], item["address"], item["role"]) for item in detail["items"]} == {
            ("failed", "192.0.2.34", "BACKUP"), ("cancelled", "192.0.2.34", "BACKUP"),
        }
        assert cold.get(base + "/status", params=cold_scope | {"parent_task_id": str(other.parent_task_id)}).status_code == 404
        assert cold.get(base + "/archive", params=cold_scope | {"site_id": "734"}).status_code == 409
        assert cold.get(base + "/archive", params=scope).status_code == 409
        assert cold.get(base + "/archive", params=cold_scope | {"before_parent_task_id": "01"}).status_code == 400
        duplicate_cursor = [*cold_scope.items(), ("before_parent_task_id", "1"), ("before_parent_task_id", "2")]
        assert cold.get(base + "/archive", params=duplicate_cursor).status_code == 400


@pytest.mark.parametrize(("result", "task_state", "observed_count", "failed_count", "cancelled_count"), [
    ("SUCCESS", "COMPLETED", 2, 0, 0),
    ("PARTIAL_SUCCESS", "FAILED", 1, 1, 0),
    ("FAILED", "FAILED", 0, 2, 0),
    ("FAILED", "FAILED", 0, 1, 1),
    ("CANCELLED", "CANCELLED", 0, 0, 2),
])
def test_exact_native_task_reports_persisted_parent_progress(
    route_runtime, monkeypatch, result, task_state, observed_count, failed_count, cancelled_count,
):
    from netconsole.backend.v2_product_tasks_history import install_closed_task_summaries, install_persisted_task_history
    from netconsole.repositories.v2_parent_child_journal import (
        admit_parent_child_attempt, finish_pending_child, finish_child_attempt, read_parent_children, read_parent_journal,
    )
    from netconsole.repositories.v2_persistent_collection_tasks import (
        finish_collection_task, transition_collection_task,
    )

    site, runtime = route_runtime
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    scope = {"site_id": str(site.site_id), "requested_launch_id": "a" * 32}
    path = "/api/v2/integer/catalog/fit-ap-optical/parent"
    client = _client(site, runtime, monkeypatch)
    install_persisted_task_history(client.app, view, scope["requested_launch_id"], runtime)
    with closing(site._open("tasks", writable=True)) as db, db:
        unrelated_task = db.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid
    assert client.get(f"/api/v2/integer/tasks/{unrelated_task}", params=scope).status_code == 404
    started = client.post(path + "/start", params=scope, json={"role": "PRIMARY"},
                          headers={"Idempotency-Key": "1" * 32})
    assert started.status_code == 202, started.text
    parent_id = int(started.json()["parent_task_id"])
    task_path = f"/api/v2/integer/tasks/{parent_id}"
    preparing = client.get(task_path, params=scope)
    assert preparing.status_code == 200 and preparing.headers["Cache-Control"] == "no-store"
    assert preparing.json()["task"]["state"] == "ADMITTED"
    assert preparing.json()["task"]["business_status"] is None
    assert preparing.json()["task"]["batch"]["counts"]["pending"] == 2
    assert client.get(task_path, params=scope | {"site_id": "734"}).status_code == 409
    assert client.get(task_path, params=scope | {"requested_launch_id": "b" * 32}).status_code == 409

    parent = read_parent_journal(view, parent_id)
    for index, child in enumerate(read_parent_children(view, parent_id)):
        if index >= observed_count + failed_count:
            assert client.post(path + "/stop", params=scope | {"parent_task_id": str(parent_id)}).status_code == 200
            break
        if index >= observed_count:
            parent = finish_pending_child(view, parent_id, child.child_ref, expected_revision=parent.revision,
                                          outcome="FAILED")
            continue
        attempt = admit_parent_child_attempt(view, parent_id, child.child_ref, expected_revision=parent.revision,
                                            source_id=2, generation_id=3)
        owner = attempt.admission
        running = client.get(task_path, params=scope).json()["task"]
        assert running["state"] == "RUNNING" and running["business_status"] is None
        assert running["batch"]["counts"]["running"] == 1
        exact_child = client.get(f"/api/v2/integer/tasks/{owner.task_id}", params=scope).json()["task"]
        assert exact_child["session_id"] == owner.session_id and "batch" not in exact_child
        transition_collection_task(view, owner, expected="ADMITTED", state="DISPATCH_CLAIMED")
        transition_collection_task(view, owner, expected="DISPATCH_CLAIMED", state="RUNNING")
        finish_collection_task(view, owner, outcome="OBSERVED", fact_count=1, raw_receipt_sha256="a" * 64,
                               raw_file_id="b" * 32, receipt_file_id="c" * 32,
                               raw_locator=f"{owner.operation.lower()}/session-{owner.session_id}/1.raw")
        parent = finish_child_attempt(
            view, parent_id, child.child_ref, attempt.attempt_number, expected_revision=parent.revision + 1,
            outcome="OBSERVED", fact_count=1, raw_receipt_sha256="a" * 64,
            receipt_refs=[{"kind": "raw_receipt", "id": "c" * 32, "sha256": "a" * 64}],
        )

    cold_launch = "b" * 32
    with _client(site, runtime, monkeypatch, launch_id=cold_launch) as cold:
        install_closed_task_summaries(cold.app, view, cold_launch)
        response = cold.get(task_path, params=scope | {"requested_launch_id": cold_launch})
    assert response.status_code == 200, response.text
    task = response.json()["task"]
    assert (task["state"], task["business_status"]) == (task_state, result)
    assert task["task_id"] == parent_id and task["session_id"] is None
    assert task["completed_at_ns"] is None and task["created_at_ns"].isdecimal()
    assert task["batch"]["cancel_requested"] is bool(cancelled_count)
    assert task["batch"]["counts"] == {
        "total": 2, "finished": 2, "pending": 0, "running": 0, "observed": observed_count,
        "raw_only": 0, "failed": failed_count, "cancelled": cancelled_count, "drain_unconfirmed": 0,
    }
    assert {name: counts["total"] for name, counts in task["batch"]["by_operation"].items()} == {
        "SWITCH_LLDP": 1, "SWITCH_PORT_INVENTORY": 1,
    }


@pytest.mark.parametrize(
    ("with_raw", "first_read", "reconcile"),
    [(False, "stop", "stop"), (False, "stop", "startup"),
     (True, "stop", "stop"), (True, "stop", "startup"), (True, "startup", "startup")],
)
def test_parent_reconciles_exact_child_after_drain_is_confirmed(route_runtime, monkeypatch, with_raw, first_read, reconcile):
    from netconsole.backend.v2_catalog_switch_parent_child_adapter import CatalogSwitchParentChildAdapter
    from netconsole.backend.v2_product_trackside_optical_parent import TracksideOpticalChildKind
    from netconsole.backend.v2_product_tasks_history import install_persisted_task_history
    from netconsole.repositories.v2_parent_child_journal import (
        admit_parent_child_attempt, read_parent_children, read_parent_journal,
    )
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, confirm_collection_drain, finish_collection_task,
        read_collection_history_task, read_collection_raw_evidence, read_collection_task, transition_collection_task,
    )

    site, runtime = route_runtime
    view = _ReadOnlySite(site.directory, site.site_id, Event())

    @contextmanager
    def hold_native_site():
        yield view, None, None

    switch_runtime = SimpleNamespace(hold_site=hold_native_site)
    switch_adapter = CatalogSwitchParentChildAdapter(SimpleNamespace(_owner=lambda _: SimpleNamespace(_admission=switch_runtime)))
    adapters = {TracksideOpticalChildKind.SWITCH_LLDP: switch_adapter}
    client = _client(site, runtime, monkeypatch, adapters=adapters)
    install_persisted_task_history(client.app, view, "a" * 32, runtime)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    scope = {"site_id": str(site.site_id), "requested_launch_id": "a" * 32}
    headers = {"Idempotency-Key": "123456789abc123456789abc12345678"}
    started = client.post(f"{base}/start", params=scope, headers=headers, json={"role": "PRIMARY"})
    assert started.status_code == 202, started.text
    parent_id = int(started.json()["parent_task_id"])
    child = next(row for row in read_parent_children(view, parent_id) if row.identity.child_kind == "SWITCH_LLDP")
    bound = admit_parent_child_attempt(view, parent_id, child.child_ref, expected_revision=0, source_id=2, generation_id=3)
    owner = bound.admission
    transition_collection_task(view, owner, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, owner, expected="DISPATCH_CLAIMED", state="RUNNING")
    raw_binding = {}
    if with_raw:
        payload = b"simulated switch LLDP output"
        receipt = json.dumps({"kind": "switch-lldp", "raw_sha256": sha256(payload).hexdigest()}).encode("ascii")
        locator = f"switch_lldp/session-{owner.session_id}/1.raw"
        path = site.directory / "raw" / locator
        path.parent.mkdir(parents=True)
        path.write_bytes(payload)
        path.with_suffix(".receipt").write_bytes(receipt)
        raw_binding = dict(raw_receipt_sha256=sha256(receipt).hexdigest(), raw_file_id="b" * 32,
                           receipt_file_id="c" * 32, raw_locator=locator)
    finish_collection_task(
        view, owner, outcome="DRAIN_UNCONFIRMED", error_code="HOST_CLOSE_UNCONFIRMED", observed_at_ns=20,
        **raw_binding,
    )

    stop_scope = {**scope, "parent_task_id": str(parent_id)}
    if first_read == "startup":
        with _client(site, runtime, monkeypatch, adapters=adapters):
            pass
        readback = client.get(f"{base}/status", params=stop_scope)
        assert readback.status_code == 200, readback.text
        assert next(row for row in readback.json()["items"] if row["kind"] == "SWITCH_LLDP")["state"] == "drain_unconfirmed"
    first = client.post(f"{base}/stop", params=stop_scope)
    assert first.status_code == 200, first.text
    assert {row["kind"]: row["state"] for row in first.json()["items"]} == {
        "SWITCH_LLDP": "drain_unconfirmed", "SWITCH_PORT_INVENTORY": "cancelled" if first_read == "stop" else "failed",
    }
    exact = client.get(f"/api/v2/integer/tasks/{parent_id}", params=scope)
    assert exact.status_code == 200, exact.text
    task = exact.json()["task"]
    assert task["state"] == "RUNNING" and task["business_status"] == "DRAIN_UNCONFIRMED"
    assert task["batch"]["cancel_requested"] is True
    assert task["batch"]["counts"]["finished"] == 1
    assert task["batch"]["counts"]["drain_unconfirmed"] == 1
    assert task["batch"]["by_operation"]["SWITCH_LLDP"]["finished"] == 0
    uncertain = next(row for row in first.json()["items"] if row["kind"] == "SWITCH_LLDP")
    assert (uncertain["fact_count"], uncertain["raw_receipt_sha256"]) == (None, raw_binding.get("raw_receipt_sha256"))
    assert client.post(f"{base}/stop", params=stop_scope).json() == first.json()
    before = read_parent_journal(view, parent_id)
    confirm_collection_drain(view, owner, confirmed_at_ns=25)
    owner_history = read_collection_history_task(view, owner.task_id)
    assert owner_history.outcome == "FAILED" and owner_history.observed_at_ns == 20
    parallel_owner = admit_collection_task(
        view, operation=owner.operation, session_id=None, source_id=owner.source_id,
        generation_id=owner.generation_id, device_id=owner.device_id,
        address_id=owner.address_id, role=owner.role, admitted_at_ns=26,
    )
    transition_collection_task(view, parallel_owner, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, parallel_owner, expected="DISPATCH_CLAIMED", state="RUNNING")
    assert client.get(f"{base}/current", params=scope).json() == first.json()
    assert client.get(f"{base}/status", params=stop_scope).json() == first.json()

    if reconcile == "startup":
        with _client(site, runtime, monkeypatch, adapters=adapters):
            pass  # Shutdown waits for the mounted route's startup reconciliation.
        settled = client.get(f"{base}/status", params=stop_scope)
    else:
        settled = client.post(f"{base}/stop", params=stop_scope)
    assert settled.status_code == 200, settled.text
    final = settled.json()
    assert final["status"] == ("partial" if first_read == "stop" else "failed")
    failed = next(row for row in final["items"] if row["kind"] == "SWITCH_LLDP")
    assert (failed["task_id"], failed["session_id"], failed["state"], failed["raw_receipt_sha256"]) == (
        owner.task_id, owner.session_id, "failed", raw_binding.get("raw_receipt_sha256"),
    )
    assert failed["fact_count"] is None
    if with_raw:
        assert read_collection_raw_evidence(view, owner.task_id) == (owner_history, payload, receipt)
        attempt = next(row.latest_attempt for row in read_parent_children(view, parent_id) if row.child_ref == child.child_ref)
        assert attempt.receipt_refs == (
            {"kind": "raw_payload", "id": raw_binding["raw_file_id"], "sha256": sha256(payload).hexdigest()},
            {"kind": "raw_receipt", "id": raw_binding["receipt_file_id"], "sha256": raw_binding["raw_receipt_sha256"]},
        )
    persisted = read_parent_journal(view, parent_id)
    assert persisted.revision == before.revision + 1 and persisted.cancel_intent
    assert read_collection_history_task(view, owner.task_id) == owner_history
    assert client.post(f"{base}/stop", params=stop_scope).json() == final
    assert read_parent_journal(view, parent_id) == persisted
    assert read_collection_task(view, parallel_owner.task_id).state == "RUNNING"
    assert client.get(f"{base}/current", params=scope).json()["status"] == "idle"
    with _client(site, runtime, monkeypatch, adapters=adapters, launch_id="b" * 32) as cold:
        cold_scope = scope | {"requested_launch_id": "b" * 32}
        entry, = cold.get(base + "/archive", params=cold_scope).json()["items"]
        assert (entry["parent_task_id"], entry["status"]) == (str(parent_id), final["status"])
        cold_detail = cold.get(base + "/status", params=cold_scope | {"parent_task_id": entry["parent_task_id"]}).json()
        assert cold_detail["items"] == final["items"]


@pytest.mark.parametrize("startup_recovery", [False, True], ids=["stop", "startup"])
def test_parent_reads_ac_raw_while_close_remains_unconfirmed(ordinary, monkeypatch, startup_recovery):  # noqa: F811
    from netconsole.application.rail_transit.v2_persistent_ac_resources import _receipt
    from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import IntegerAcResourceCapture
    from netconsole.backend.v2_catalog_ac_fit_ap_parent_child_adapter import CatalogAcFitApParentChildAdapter
    from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
    from netconsole.backend.v2_product_trackside_optical_parent import TracksideOpticalChildKind
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.repositories.v2_parent_child_journal import admit_parent_child_attempt, read_parent_children
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, confirm_collection_drain, finish_collection_task, read_collection_history_task,
        read_collection_raw_evidence, read_collection_task, transition_collection_task,
    )

    site, runtime = ordinary.site, ordinary.runtime
    line = site.register_organization("AC drain test line", "line")
    site.register_site_profile("AC drain test site", line)
    ac = site.register_device("AC", kind="ac")
    site.register_management_address(ac, "PRIMARY", "192.0.2.80")
    ap = site.register_device("AP-1", kind="fit_ap")
    site.enroll_fit_ap(ap, ac)
    site.register_management_address(ap, "PRIMARY", "192.0.2.81")
    coordinator = ProductRuntimeAcResourceCoordinator(
        runtime, "AC_FIT_AP_RESOURCES", budget=ResourceBudget(), sample=lambda: ResourceSample(0),
    )
    adapters = {TracksideOpticalChildKind.AC_RESOURCES: CatalogAcFitApParentChildAdapter(coordinator, "AC_RESOURCES")}
    client = _client(site, runtime, monkeypatch, adapters=adapters)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    scope = {"site_id": str(site.site_id), "requested_launch_id": "a" * 32}
    started = client.post(f"{base}/start", params=scope, headers={"Idempotency-Key": "d" * 32},
                          json={"role": "PRIMARY", "ap_name": "AP-1"})
    assert started.status_code == 202, started.text
    parent_id = int(started.json()["parent_task_id"])
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    child = next(row for row in read_parent_children(view, parent_id) if row.identity.child_kind == "AC_RESOURCES")
    owner = admit_parent_child_attempt(
        view, parent_id, child.child_ref, expected_revision=0, source_id=2, generation_id=3,
    ).admission
    transition_collection_task(view, owner, expected="ADMITTED", state="DISPATCH_CLAIMED")
    transition_collection_task(view, owner, expected="DISPATCH_CLAIMED", state="RUNNING")
    capture = IntegerAcResourceCapture(
        owner.site_id, owner.source_id, owner.generation_id, owner.device_id, owner.address_id, owner.role, "192.0.2.80",
    )
    payload = b"simulated AC resource output"
    receipt = _receipt(capture, owner.session_id, payload, 20)
    digest = sha256(receipt).hexdigest()
    locator = f"ac_fit_ap_resources/session-{owner.session_id}/1.raw"
    path = site.directory / "raw" / locator
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)
    path.with_suffix(".receipt").write_bytes(receipt)
    finish_collection_task(
        view, owner, outcome="DRAIN_UNCONFIRMED", error_code="HOST_CLOSE_UNCONFIRMED", observed_at_ns=20,
        raw_receipt_sha256=digest, raw_file_id="b" * 32, receipt_file_id="c" * 32, raw_locator=locator,
    )
    newer = admit_collection_task(
        view, operation=owner.operation, session_id=None, source_id=owner.source_id,
        generation_id=owner.generation_id, device_id=owner.device_id, address_id=owner.address_id, role=owner.role,
    )
    stop_scope = scope | {"parent_task_id": str(parent_id)}
    if startup_recovery:
        with client:
            pass  # The route awaits its startup reconciliation on shutdown.
        status = client.get(f"{base}/status", params=stop_scope)
        assert status.status_code == 200, status.text
        startup_item = next(row for row in status.json()["items"] if row["kind"] == "AC_RESOURCES")
        assert (startup_item["state"], startup_item["raw_receipt_sha256"]) == ("drain_unconfirmed", digest)

    response = client.post(f"{base}/stop", params=stop_scope)
    assert response.status_code == 200, response.text
    uncertain = response.json()
    assert uncertain["status"] == "drain_unconfirmed"
    ac_item = next(row for row in uncertain["items"] if row["kind"] == "AC_RESOURCES")
    assert ac_item["state"] == "drain_unconfirmed"
    assert (ac_item["task_id"], ac_item["session_id"], ac_item["fact_count"], ac_item["raw_receipt_sha256"]) == (
        owner.task_id, owner.session_id, None, digest,
    )
    assert client.post(f"{base}/stop", params=stop_scope).json() == uncertain
    assert read_collection_task(view, owner.task_id).state == "DRAIN_UNCONFIRMED"
    assert read_collection_task(view, newer.task_id).state == "ADMITTED"

    confirm_collection_drain(view, owner, confirmed_at_ns=25)
    settled = client.post(f"{base}/stop", params=stop_scope)
    assert settled.status_code == 200, settled.text
    failed = next(row for row in settled.json()["items"] if row["kind"] == "AC_RESOURCES")
    assert failed == ac_item | {"state": "failed", "reason_code": None}
    history = read_collection_history_task(view, owner.task_id)
    assert history.outcome == "FAILED"
    assert read_collection_raw_evidence(view, owner.task_id) == (history, payload, receipt)
    assert read_collection_task(view, newer.task_id).state == "ADMITTED"


@pytest.mark.parametrize("with_raw,unified", [(False, False), (True, False), (True, True)],
                         ids=["before-capture", "after-capture", "unified-stop"])
def test_parent_keeps_live_ac_scheduler_reservation_until_close(catalog_parent, monkeypatch, with_raw, unified):
    from netconsole.application.rail_transit import v2_persistent_ac_resources as raw
    from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
    from netconsole.backend import v2_product_ac_resources_approval as fixed
    from netconsole.backend import v2_product_local_source as profile
    from netconsole.backend import v2_product_runtime_admission as admission_module
    from netconsole.backend import v2_product_ssh_credentials as ssh
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.core.v2_collection_resources import ResourceSample
    from netconsole.repositories.v2_persistent_collection_tasks import (
        read_collection_history_task, read_collection_raw_evidence, read_collection_task,
    )
    from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current
    from test_v2_product_runtime_ac_resources import _OUTPUTS

    product = catalog_parent
    coordinator = product.ac_owner
    runtime = coordinator._admission
    site = product.site
    with closing(site._open("static")) as db:
        (ac, address), = db.execute("SELECT device_id,address_id FROM management_addresses WHERE address=?", ("192.0.2.44",))
    vault = {}

    def protect(payload, entropy):
        digest = sha256(payload + entropy).digest()
        vault[digest, entropy] = payload
        return digest

    monkeypatch.setattr(ssh, "protect_windows_data", protect)
    monkeypatch.setattr(ssh, "unprotect_windows_data", lambda data, entropy: vault[data, entropy])
    monkeypatch.setattr(ssh, "_protected_profile", profile._protected_profile)
    monkeypatch.setattr(ssh, "_write_marker_handle", lambda path, body: path.write_bytes(body))
    ssh.ProductSshCredentialStore(runtime).save(ac, address, ssh.SshConfiguration(22, "fixture", "synthetic"))
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission_module.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(coordinator, "_sample", lambda: ResourceSample(1 << 40))
    publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, body: path.write_bytes(body),
    ))
    close_confirmed = Event()
    calls = []

    def command_output(command, **_options):
        calls.append(command)
        return _OUTPUTS[command]

    @contextmanager
    def delayed_close(slot, *, credential_provider, **_options):
        assert credential_provider(slot).slot == slot
        if with_raw:
            yield SimpleNamespace(host="192.0.2.44", send_command_timing=command_output)
        raise HostFitApSshCloseUnconfirmed("synthetic close pending", close_confirmed.is_set)

    monkeypatch.setattr(fixed, "open_native_ac_resource_ssh_session", delayed_close)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent"
    scheduler = coordinator.batch.scheduler
    device_key = f"{site.site_id}:{ac}"
    with TestClient(product.app) as client:
        started = client.post(f"{base}/start", params=product.parent_scope,
                              headers=product.headers | {"Idempotency-Key": "e" * 32},
                              json={"role": "PRIMARY", "ap_name": "same name AP"})
        assert started.status_code == 202, started.text
        scope = product.parent_scope | {"parent_task_id": started.json()["parent_task_id"]}

        def ac_item(body):
            return next(item for item in body["items"] if item["kind"] == "AC_RESOURCES")

        parked = None
        try:
            deadline = monotonic() + 5
            while monotonic() < deadline:
                status = client.get(f"{base}/status", params=scope, headers=product.headers)
                assert status.status_code == 200, status.text
                if any(item["kind"] == "FIT_AP_OPTICAL" and item["state"] == "failed" for item in status.json()["items"]):
                    break
                sleep(0.01)
            else:
                pytest.fail("parent dispatch did not settle the dependent FIT-AP item")
            item = ac_item(status.json())
            task_id, session_id = int(item["task_id"]), int(item["session_id"])
            parked = coordinator._task_owner(task_id, session_id).owner
            with runtime.hold_site() as (native, _, __):
                history = read_collection_history_task(native, task_id)
                assert history is not None and (history.raw_receipt_sha256 is not None) == with_raw
                if with_raw:
                    _, payload, receipt = read_collection_raw_evidence(native, task_id)
                before_current = read_fit_ap_resource_current(native, ac_id=ac, address_id=address)
            assert history.outcome == "DRAIN_UNCONFIRMED" and history.fact_count is None
            stale = client.post(f"{base}/stop", params=scope | {"requested_launch_id": "0" * 32}, headers=product.headers)
            assert stale.status_code == 409
            if unified:
                def stop_launch():
                    return client.post("/api/v2/integer/unattended/stop", params=product.stop_scope, headers=product.headers)

                pending = stop_launch()
                assert pending.status_code == 202 and pending.json()["state"] == "DRAIN_PENDING", pending.text
                assert scheduler.owns_parked_device(device_key, parked)
                with closing(site._open("tasks")) as db:
                    assert db.execute(
                        "SELECT cancel_intent FROM parent_task_journals WHERE parent_task_id=?",
                        (int(scope["parent_task_id"]),),
                    ).fetchone() == (1,)
                close_confirmed.set()
                deadline = monotonic() + 5
                while pending.status_code == 202 and monotonic() < deadline:
                    pending = stop_launch()
                    if pending.status_code == 202:
                        sleep(0.01)
                assert pending.status_code == 200 and pending.json()["state"] == "DRAINED", pending.text
                settled = client.get(f"{base}/status", params=scope, headers=product.headers)
                assert settled.status_code == 200 and ac_item(settled.json())["state"] == "failed"
                assert not scheduler.owns_parked_device(device_key, parked)
                assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 0 and runtime.collector_guard_drained
                with runtime.hold_site() as (native, _, __):
                    final_history = read_collection_history_task(native, task_id)
                    assert (final_history.outcome, final_history.raw_receipt_sha256) == ("FAILED", history.raw_receipt_sha256)
                    assert read_collection_raw_evidence(native, task_id) == (final_history, payload, receipt)
                    assert read_fit_ap_resource_current(native, ac_id=ac, address_id=address) == before_current
                assert calls == list(capture.AC_RESOURCE_CAPTURE_COMMANDS)
                return
            pending = client.post(f"{base}/stop", params=scope, headers=product.headers)
            assert (pending.status_code, scheduler.owns_parked_device(device_key, parked),
                    scheduler.budget_snapshot()["reserved_raw_bytes"] > 0) == (200, True, True), pending.text
            assert not runtime.collector_guard_drained
            item = ac_item(pending.json())
            assert (item["state"], item["fact_count"], item["raw_receipt_sha256"]) == (
                "drain_unconfirmed", None, history.raw_receipt_sha256,
            )
            assert client.post(f"{base}/stop", params=scope, headers=product.headers).json() == pending.json()
            with pytest.raises(RuntimeError, match="prior command is not terminal"):
                coordinator.prepare(ac, address, "f" * 32)

            close_confirmed.set()
            if with_raw:
                path = site.directory / "raw" / history.raw_locator
                path.write_bytes(payload + b"unexpected bytes")
                try:
                    blocked = client.post(f"{base}/stop", params=scope, headers=product.headers)
                    assert blocked.status_code == 409
                    assert scheduler.owns_parked_device(device_key, parked) and not runtime.collector_guard_drained
                finally:
                    path.write_bytes(payload)
            settled = client.post(f"{base}/stop", params=scope, headers=product.headers)
            assert settled.status_code == 200, settled.text
            assert ac_item(settled.json()) == item | {"state": "failed", "reason_code": None}
            assert not scheduler.owns_parked_device(device_key, parked)
            assert scheduler.budget_snapshot()["reserved_raw_bytes"] == 0 and runtime.collector_guard_drained
            coordinator.prepare(ac, address, "f" * 32)
            successor = coordinator._prepared["f" * 32].owner._runtime_binding.admission
            assert successor.task_id != task_id and successor.session_id != session_id
            assert client.post(f"{base}/stop", params=scope, headers=product.headers).json() == settled.json()
            with runtime.hold_site() as (native, _, __):
                final_history = read_collection_history_task(native, task_id)
                assert (final_history.outcome, final_history.raw_receipt_sha256) == ("FAILED", history.raw_receipt_sha256)
                if with_raw:
                    assert read_collection_raw_evidence(native, task_id) == (final_history, payload, receipt)
                assert read_collection_task(native, successor.task_id).state == "ADMITTED"
                assert read_fit_ap_resource_current(native, ac_id=ac, address_id=address) == before_current
            assert calls == (list(capture.AC_RESOURCE_CAPTURE_COMMANDS) if with_raw else [])
        finally:
            close_confirmed.set()
            if parked is not None and scheduler.owns_parked_device(device_key, parked):
                parked.recover_drain()


def test_start_returns_before_slow_child_dispatch(route_runtime, monkeypatch):
    site, runtime = route_runtime
    client = _client(site, runtime, monkeypatch)
    from netconsole.backend import v2_product_trackside_optical_parent_route as route

    entered = Event()
    release = Event()

    def slow_dispatch(self, journal_site, parent, scope, *, request_id_factory, stopping):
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


@pytest.mark.parametrize("damaged_binding", [None, "session", "target"])
def test_start_rejects_only_targets_with_an_admitted_prior_owner(route_runtime, monkeypatch, damaged_binding):
    from sqlite3 import connect

    from netconsole.repositories.v2_parent_child_journal import (
        admit_parent_child_attempt, read_parent_children, read_parent_journal,
    )
    from netconsole.repositories.v2_persistent_collection_tasks import (
        read_collection_history_task, read_collection_task,
    )

    site, runtime = route_runtime
    primary = "PRIMARY"
    for label, address in (("affected", 42), ("independent", 45)):
        ac = site.register_device(f"{label} AC", kind="ac")
        site.register_management_address(ac, primary, f"192.0.2.{address}")
        ap = site.register_device(f"{label} AP", kind="fit_ap")
        site.enroll_fit_ap(ap, ac)
        site.register_management_address(ap, primary, f"192.0.2.{address + 1}")
        if label == "affected":
            site.register_management_address(ac, "BACKUP", "192.0.2.61")
            site.register_management_address(ap, "BACKUP", "192.0.2.62")
    view = _ReadOnlySite(site.directory, site.site_id, Event())
    path = "/api/v2/integer/catalog/fit-ap-optical/parent/start"
    scope = {"site_id": str(site.site_id), "requested_launch_id": "a" * 32}

    def start(client, scope, label, key, role=primary):
        return client.post(path, params=scope, headers={"Idempotency-Key": key * 32},
                           json={"role": role, "ap_name": f"{label} AP"})

    with closing(_client(site, runtime, monkeypatch)) as original:
        initial = start(original, scope, "affected", "a")
        assert initial.status_code == 202, initial.text
        parent_id = int(initial.json()["parent_task_id"])
        child, = [row for row in read_parent_children(view, parent_id) if row.identity.child_kind == "AC_RESOURCES"]
        owner = admit_parent_child_attempt(
            view, parent_id, child.child_ref, expected_revision=0, source_id=1, generation_id=1,
        ).admission
        # This launch still owns the admitted parent, so its existing admission policy applies.
        assert start(original, scope, "affected", "b").status_code == 202

    tasks_path = site.directory / "tasks.sqlite3"
    if damaged_binding == "session":
        with closing(connect(tasks_path)) as db, db:
            assert db.execute("UPDATE parent_child_attempts SET owner_session_id=? WHERE owner_task_id=?",
                              (owner.session_id + 1000, owner.task_id)).rowcount == 1
    if damaged_binding == "target":
        with closing(connect(tasks_path)) as db, db:
            assert db.execute("UPDATE parent_child_journals SET target_id=? WHERE parent_task_id=? AND child_ref=?",
                              (owner.device_id + 1000, parent_id, child.child_ref)).rowcount == 1
    parent_before = read_parent_journal(view, parent_id)
    task_before = read_collection_task(view, owner.task_id)
    before = tasks_path.read_bytes()
    second_scope = scope | {"requested_launch_id": "b" * 32}
    with closing(_client(site, runtime, monkeypatch, launch_id="b" * 32)) as next_launch:
        replay = start(next_launch, second_scope, "affected", "a")
        assert replay.status_code == (409 if damaged_binding else 202), replay.text
        if not damaged_binding:
            assert int(replay.json()["parent_task_id"]) == parent_id
        refused = start(next_launch, second_scope, "affected", "c")
        assert refused.status_code == 409 and refused.headers["Cache-Control"] == "no-store", refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "TRACKSIDE_TARGET_DRAIN_UNCONFIRMED"
        assert {key: int(value) for key, value in detail["details"].items()} == {
            "parent_task_id": parent_id, "task_id": owner.task_id, "session_id": owner.session_id,
        }
        assert tasks_path.read_bytes() == before
        disjoint = start(next_launch, second_scope, "independent", "d")
        assert disjoint.status_code == 202 and int(disjoint.json()["parent_task_id"]) != parent_id, disjoint.text
        backup = start(next_launch, second_scope, "affected", "e", role="BACKUP")
        assert backup.status_code == 202 and int(backup.json()["parent_task_id"]) != parent_id, backup.text
        assert read_parent_journal(view, parent_id) == parent_before
        assert read_collection_task(view, owner.task_id) == task_before
        assert read_collection_history_task(view, owner.task_id) is None


def test_start_matches_case_insensitive_ap_name_preview_and_exact_descendant_scope(route_runtime, monkeypatch):
    site, runtime = route_runtime
    organization_id = site.register_organization("Station", "station")
    subgroup_id = site.register_organization("Subgroup", "other", organization_id)
    ac_id = site.register_device("AC", kind="ac", org_id=organization_id)
    ac_address_id = site.register_management_address(ac_id, "PRIMARY", "192.0.2.80")
    ap_ids = []
    for name, org_id, address in (
        ("AP A", organization_id, "192.0.2.81"),
        ("AP B", subgroup_id, "192.0.2.82"),
        ("Not selected", subgroup_id, "192.0.2.83"),
    ):
        ap_id = site.register_device(name, kind="fit_ap", org_id=org_id)
        site.enroll_fit_ap(ap_id, ac_id)
        site.register_management_address(ap_id, "PRIMARY", address)
        ap_ids.append(ap_id)

    preview = read_trackside_ap_selection(
        _ReadOnlySite(site.directory, site.site_id, Event()), role="PRIMARY", organization_id=organization_id,
        include_descendants=True, ap_name="ap",
    )
    assert [int(row["device_id"]) for row in preview["items"]] == ap_ids[:2]
    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent/start"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"
    response = client.post(
        f"{base}?{scope}",
        headers={"Idempotency-Key": "323456789abc123456789abc12345678"},
        json={
            "organization_id": str(organization_id),
            "include_descendants": True,
            "ap_name": "ap",
            "role": "PRIMARY",
            "preview_fingerprint": preview["preview_fingerprint"],
        },
    )
    assert response.status_code == 202, response.text
    items = response.json()["items"]
    fit_ap_ids = {int(row["scope_target_id"]) for row in items if row["kind"] == "FIT_AP_OPTICAL"}
    assert fit_ap_ids == set(ap_ids[:2])
    ac = next(row for row in items if row["kind"] == "AC_RESOURCES")
    assert (ac["target_id"], ac["address_id"], ac["address"], ac["role"]) == (
        str(ac_id), str(ac_address_id), "192.0.2.80", "PRIMARY",
    )
    assert not any(row["kind"] == "SWITCH_LLDP" for row in items)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("UPDATE management_addresses SET address=? WHERE address_id=?", ("192.0.2.88", ac_address_id))
    parent_id = response.json()["parent_task_id"]
    refreshed = client.get(f"{base.removesuffix('/start')}/status?{scope}&parent_task_id={parent_id}")
    assert refreshed.status_code == 200
    frozen_ac = next(row for row in refreshed.json()["items"] if row["kind"] == "AC_RESOURCES")
    assert (frozen_ac["target_id"], frozen_ac["address_id"], frozen_ac["address"], frozen_ac["reason_code"]) == (
        str(ac_id), str(ac_address_id), "", "ADDRESS_UNAVAILABLE",
    )


def test_start_rejects_optical_scope_changed_after_preview(route_runtime, monkeypatch):
    site, runtime = route_runtime
    organization_id = site.register_organization("Station", "station")
    ac_id = site.register_device("AC", kind="ac", org_id=organization_id)
    site.register_management_address(ac_id, "PRIMARY", "192.0.2.80")
    ap_id = site.register_device("AP A", kind="fit_ap", org_id=organization_id)
    site.enroll_fit_ap(ap_id, ac_id)
    site.register_management_address(ap_id, "PRIMARY", "192.0.2.81")
    preview = read_trackside_ap_selection(
        _ReadOnlySite(site.directory, site.site_id, Event()),
        role="PRIMARY", organization_id=organization_id, ap_name="AP",
    )
    changed_id = site.register_device("AP B", kind="fit_ap", org_id=organization_id)
    site.enroll_fit_ap(changed_id, ac_id)
    site.register_management_address(changed_id, "PRIMARY", "192.0.2.82")

    client = _client(site, runtime, monkeypatch)
    base = "/api/v2/integer/catalog/fit-ap-optical/parent/start"
    scope = f"site_id={site.site_id}&requested_launch_id={'a' * 32}"
    response = client.post(
        f"{base}?{scope}",
        headers={"Idempotency-Key": "423456789abc123456789abc12345678"},
        json={"organization_id": str(organization_id), "include_descendants": False,
              "ap_name": "AP", "role": "PRIMARY", "preview_fingerprint": preview["preview_fingerprint"]},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "OPTICAL_AP_SCOPE_CHANGED"
    current = "/api/v2/integer/catalog/fit-ap-optical/parent/current"
    assert client.get(f"{current}?{scope}").json()["status"] == "idle"
