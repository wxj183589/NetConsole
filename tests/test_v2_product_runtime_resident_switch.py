from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import json
from threading import Event

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_ground_switch_cycle as ground
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_switch_cycle as switch_cycle
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.v2_unattended_plan_contract import plan_digest
from netconsole.repositories.v2_ground_switch_dispatch_origins import read_ground_switch_cycle_origin
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_unattended_plan import save_unattended_plan
from netconsole.storage import v2_catalog_operator_receipt as controls
from test_v2_config_snapshot_cold_recovery import _write_closed_launch_fixture
from test_v2_ground_switch_launch import (  # noqa: F401
    _GROUND, _LLDP_OPERATION, _TOKEN, _wait, enable_resident_journal, enrolled_fit_ap, ordinary, switch_runtime,
)


@pytest.fixture
def saved_switch_runtime(switch_runtime, monkeypatch):  # noqa: F811
    f, guard, owners, payload, *_ = switch_runtime
    offered = [row | {"role": "BACKUP", "address": "192.0.2.69"} for row in payload["switch_targets"]]
    plan = {
        "site_id": f.site.site_id, "syslog_enabled": False, "period_seconds": payload["period_seconds"],
        "quick_ping": [], "heartbeat": [], "mr_mesh_link": [],
        "switch_targets": [row | {"device_id": int(row["device_id"]), "address_id": int(row["address_id"])}
                           for row in offered],
    }
    save_unattended_plan(f.site, plan, None)
    enable_resident_journal(monkeypatch)
    return f, guard, owners, payload | {"switch_targets": offered}, plan


def _events(runtime):
    directory = runtime._selection.location.directory
    return [json.loads(path.read_bytes()) for path in sorted(directory.glob("unattended-resident-plan-*.json"))]


@contextmanager
def _ground_requests(runtime, guard, *, owners=None):
    with catalog.open_v2_persistent_catalog(
        runtime.enrollment, session_token=_TOKEN, launch_id=runtime.launch_id,
        live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime, runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def request(method, path, **kwargs):
            return client.request(method, _GROUND + path, params=guard.scope | {"launch_id": runtime.launch_id},
                                  headers=guard.headers, **kwargs)

        yield app, request


@pytest.mark.parametrize("stop_route", ["/cycle/stop", "/stop"])
def test_saved_switch_plan_activates_before_dispatch_and_revokes_on_exact_stop(saved_switch_runtime, monkeypatch, stop_route):
    f, guard, owners, payload, _ = saved_switch_runtime
    dispatch = switch_cycle.SwitchCollectionCycle._dispatch
    dispatch_intents = []

    def record_intent(cycle, attempt):
        dispatch_intents.append(f.runtime.read_resident_plan_intent())
        return dispatch(cycle, attempt)

    monkeypatch.setattr(switch_cycle.SwitchCollectionCycle, "_dispatch", record_intent)
    with _ground_requests(f.runtime, guard, owners=owners) as (_, request):
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        generation = started.json()["cycle"]["generation"]
        status = _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["rounds_completed"] == 1)
        active = f.runtime.read_resident_plan_intent()
        assert active.action == "ACTIVE" and dispatch_intents == [active, active]
        assert len(guard.connections) == 2
        bad_stop = request("POST", "/cycle/stop", json={"generation": generation + 1})
        assert bad_stop.status_code == 409 and f.runtime.read_resident_plan_intent() == active
        body = {"json": {"generation": generation}} if stop_route == "/cycle/stop" else {}
        stopped = _wait(lambda: request("POST", stop_route, **body), lambda response: response.status_code == 200)
        assert stopped.json()["cycle"]["last_results"] == status["cycle"]["last_results"]
        assert stopped.json()["aggregate_reserved_owners"] == []
        assert stopped.json()["state"] == ("OPEN" if stop_route == "/cycle/stop" else "DRAINED")

    assert f.runtime.read_resident_plan_intent() is None
    events = _events(f.runtime)
    assert [event["action"] for event in events] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED", "REVOKED"]
    assert {event["switch_cycle_id"] for event in events} == {active.switch_cycle_id}
    with f.runtime.hold_site() as (site, _, __):
        origin = read_ground_switch_cycle_origin(site, launch_id=f.launch, cycle_id=active.switch_cycle_id)
    assert origin.closed_at_ns is not None and (origin.rounds_started, origin.rounds_completed) == (1, 1)


@pytest.mark.parametrize("retired_close", [False, True], ids=["unproven", "confirmed"])
def test_cold_launch_keeps_exact_switch_intent_without_starting_replacement(saved_switch_runtime, monkeypatch, retired_close):
    f, guard, owners, payload, _ = saved_switch_runtime
    with _ground_requests(f.runtime, guard, owners=owners) as (app, request):
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["rounds_completed"] == 1)
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
    active = f.runtime.read_resident_plan_intent()
    assert active.action == "ACTIVE"
    initial = _events(f.runtime)
    if retired_close:
        _write_closed_launch_fixture(f.runtime, f.launch)
    monkeypatch.setattr(controls, "_protected_profile", local_source._protected_profile)
    cold = ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
    with _ground_requests(cold, guard) as (_, request):
        status = request("GET", "/status").json()
        assert status["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
        assert not status["aggregate_start_available"] and not status["cycle"]["local_stop_available"]
        assert request("POST", "/start", json=payload).status_code == 409
        assert cold.read_resident_plan_intent() == active and _events(cold) == initial
        assert len(guard.connections) == 2
        if retired_close:
            stopped = _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
        else:
            stopped = request("POST", "/stop")
            assert stopped.status_code == 202
        assert stopped.json()["state"] == ("DRAINED" if retired_close else "DRAIN_PENDING")
    actions = [event["action"] for event in _events(cold)]
    assert actions[:3] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED"]
    assert actions[3:] == (["REVOKED"] if retired_close else [])
    assert (cold.read_resident_plan_intent() is None) == retired_close


@pytest.mark.parametrize("selection", ["id_only", "different_period"])
def test_only_the_exact_reviewed_saved_switch_plan_is_resident(saved_switch_runtime, selection):
    f, guard, owners, payload, _ = saved_switch_runtime
    if selection == "id_only":
        payload = payload | {"switch_targets": [
            {key: row[key] for key in ("operation", "device_id", "address_id")} for row in payload["switch_targets"]
        ]}
    else:
        payload = payload | {"period_seconds": payload["period_seconds"] - 1}
    with _ground_requests(f.runtime, guard, owners=owners) as (_, request):
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["rounds_completed"] == 1)
        _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
    assert len(guard.connections) == 2 and _events(f.runtime) == []


@pytest.mark.parametrize("action", ["START_PENDING", "ACTIVE"])
def test_switch_event_publication_readback_failure_stops_before_dispatch(saved_switch_runtime, monkeypatch, action):
    f, guard, owners, payload, _ = saved_switch_runtime
    append = ProductRuntimeAdmission.append_resident_plan_event

    def fail_readback(runtime, event_action, **kwargs):
        event = append(runtime, event_action, **kwargs)
        if event_action == action:
            raise OSError("synthetic readback failure after publication")
        return event

    monkeypatch.setattr(ProductRuntimeAdmission, "append_resident_plan_event", fail_readback)
    with _ground_requests(f.runtime, guard, owners=owners) as (_, request):
        started = request("POST", "/start", json=payload)
        expected_status = 409 if action == "START_PENDING" else 202
        assert started.status_code == expected_status, started.text
        status = _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["state"] == "FAILED")
        fault = "RESIDENT_SWITCH_ADMISSION_UNCONFIRMED" if action == "START_PENDING" else "RESIDENT_ADMISSION_UNCONFIRMED"
        assert status["cycle"]["fault"] == fault and not status["aggregate_start_available"]
        assert f.runtime.read_resident_plan_intent().action == action
        assert guard.connections == []
        assert request("POST", "/start", json=payload).status_code == 409
        _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
    assert [event["action"] for event in _events(f.runtime)][-2:] == ["STOP_REQUESTED", "REVOKED"]
    assert f.runtime.read_resident_plan_intent() is None and guard.connections == []
    with closing(f.site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)


def test_global_stop_reports_pending_while_unindexed_switch_raw_exists(saved_switch_runtime, monkeypatch):
    f, guard, owners, payload, _ = saved_switch_runtime
    provision = admission.provision_finite_raw
    retained_paths = []

    def fail_preparation(root, site, held, *, operation_directory, session_id):
        ids = provision(root, site, held, operation_directory=operation_directory, session_id=session_id)
        if operation_directory == "switch_port_inventory":
            raw_path = site.directory / "raw" / operation_directory / f"session-{session_id}" / "1.raw"
            raw_path.write_bytes(b"unindexed fixture evidence")
            retained_paths.append(raw_path)
            raise OSError("synthetic preparation failure after Raw allocation")
        return ids

    monkeypatch.setattr(admission, "provision_finite_raw", fail_preparation)
    with _ground_requests(f.runtime, guard, owners=owners) as (_, request):
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        status = _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["state"] == "FAILED")
        assert status["cycle"]["fault"] == "SWITCH_ROUND_INCOMPLETE"
        for _ in range(2):
            stopped = request("POST", "/stop")
            assert stopped.status_code == 202 and stopped.json()["state"] == "DRAIN_PENDING"
        assert f.runtime.read_resident_plan_intent().action == "STOP_REQUESTED"
        assert [event["action"] for event in _events(f.runtime)] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED"]
        path, = retained_paths
        assert path.read_bytes() == b"unindexed fixture evidence"
        assert len(guard.connections) == 1


def test_global_stop_rechecks_a_switch_plan_published_after_its_first_read(saved_switch_runtime, monkeypatch):
    f, guard, owners, payload, _ = saved_switch_runtime
    append, read = ProductRuntimeAdmission.append_resident_plan_event, ProductRuntimeAdmission.read_resident_plan_intent
    publishing, release_start, start_finished = Event(), Event(), Event()
    stop_failures = []

    def pause_publish(runtime, action, **kwargs):
        if action == "START_PENDING":
            publishing.set()
            assert release_start.wait(10)
        if action == "STOP_REQUESTED" and not stop_failures:
            stop_failures.append(action)
            raise OSError("synthetic first stop write failure")
        return append(runtime, action, **kwargs)

    def read_while_starting(runtime):
        current = read(runtime)
        if publishing.is_set() and not release_start.is_set():
            assert current is None
            release_start.set()
            assert start_finished.wait(10)
        return current

    monkeypatch.setattr(ProductRuntimeAdmission, "append_resident_plan_event", pause_publish)
    monkeypatch.setattr(ProductRuntimeAdmission, "read_resident_plan_intent", read_while_starting)
    with _ground_requests(f.runtime, guard, owners=owners) as (_, request), ThreadPoolExecutor(max_workers=1) as pool:
        def start():
            try:
                return request("POST", "/start", json=payload)
            finally:
                start_finished.set()

        future = pool.submit(start)
        try:
            assert publishing.wait(10)
            stopped = request("POST", "/stop")
            assert stopped.status_code == 202 and stopped.json()["state"] == "DRAIN_PENDING"
            assert future.result(timeout=10).status_code == 202
            if not stop_failures:
                stopped = _wait(lambda: request("POST", "/stop"), lambda _: bool(stop_failures))
                assert stopped.status_code == 202 and stopped.json()["state"] == "DRAIN_PENDING"
            assert f.runtime.read_resident_plan_intent().action == "ACTIVE"
            _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
        finally:
            release_start.set()
    assert [event["action"] for event in _events(f.runtime)] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED", "REVOKED"]


def test_cycle_stop_retries_the_original_incomplete_round_without_dispatching_its_suffix(saved_switch_runtime):
    f, guard, owners, payload, plan = saved_switch_runtime
    save_unattended_plan(f.site, plan | {"switch_targets": plan["switch_targets"][::-1]}, plan_digest(plan))
    payload = payload | {"switch_targets": payload["switch_targets"][::-1]}
    guard.hold_exit = True
    guard.exit_confirmed = False
    with _ground_requests(f.runtime, guard, owners=owners) as (_, request):
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["fault"] == "SWITCH_ROUND_UNCONFIRMED")
        generation = started.json()["cycle"]["generation"]
        try:
            pending = request("POST", "/cycle/stop", json={"generation": generation})
            assert pending.status_code == 202 and f.runtime.read_resident_plan_intent().action == "STOP_REQUESTED"
        finally:
            guard.exit_confirmed = True
        stopped = _wait(lambda: request("POST", "/cycle/stop", json={"generation": generation}),
                        lambda response: response.status_code == 200)
        switch_result, = stopped.json()["cycle"]["last_results"]
        item, = switch_result["items"]
        assert switch_result["status"] == "PARTIAL"
        assert item["operation"] == _LLDP_OPERATION and item["outcome"] == "FAILED"
        assert item["raw_receipt_sha256"] and guard.connections == [(_LLDP_OPERATION, int(item["session_id"]))]
        assert f.runtime.read_resident_plan_intent() is None
    with closing(f.site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM ground_switch_dispatch_origins").fetchone() == (1,)


def test_resident_switch_stop_keeps_exact_pending_intent_until_original_cycle_seals(saved_switch_runtime):
    f, guard, owners, _, plan = saved_switch_runtime
    runtime = f.runtime
    selected = tuple((row["operation"], row["device_id"], row["address_id"]) for row in plan["switch_targets"])
    reviewed = {(row["device_id"], row["address_id"]): (row["role"], row["address"]) for row in plan["switch_targets"]}
    with runtime.hold_site() as (site, _, __), runtime.hold_local_source(site) as source:
        scope = {"source_id": source.source_id, "generation_id": source.generation_id}

    def append(action, **kwargs):
        return runtime.append_resident_plan_event(action, **({"plan": plan, "syslog_revision": None} | scope | kwargs))

    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        service = CatalogSwitchCollectionService(view, scheduler, lldp_owner=owners["SWITCH_LLDP"],
                                                 port_owner=owners["SWITCH_PORT_INVENTORY"])
        cycle = ground.reserve_ground_switch_cycle(service, runtime, selected, expected_endpoints=reviewed)
        try:
            with pytest.raises(PermissionError, match="source generation changed"):
                append("START_PENDING", switch_cycle_id=cycle.cycle_id, generation_id=scope["generation_id"] + 1)
            with pytest.raises(PermissionError, match="ordered endpoints"):
                append("START_PENDING", switch_cycle_id=cycle.cycle_id,
                       plan=plan | {"switch_targets": plan["switch_targets"][::-1]})
            with pytest.raises(PermissionError, match="ordered endpoints"):
                append("START_PENDING", switch_cycle_id="e" * 32)
            assert _events(runtime) == []
            pending = append("START_PENDING", switch_cycle_id=cycle.cycle_id)
            assert runtime.read_resident_plan_intent() == pending
            active = append("ACTIVE", prior=pending)
            assert active.switch_cycle_id == cycle.cycle_id
            stop = append("STOP_REQUESTED", prior=active)
            with pytest.raises(PermissionError, match="has not confirmed its drain"):
                append("REVOKED", prior=stop)
            assert runtime.read_resident_plan_intent() == stop
        finally:
            assert cycle.stop()
    revoked = append("REVOKED", prior=stop)
    assert runtime.read_resident_plan_intent() is None and revoked.switch_cycle_id == cycle.cycle_id
    assert [event["action"] for event in _events(runtime)] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED", "REVOKED"]
    with runtime.hold_site() as (site, _, __):
        sealed = read_ground_switch_cycle_origin(site, launch_id=runtime.launch_id, cycle_id=cycle.cycle_id)
    assert (sealed.rounds_started, sealed.rounds_completed) == (0, 0) and sealed.closed_at_ns is not None
    assert guard.connections == []
    with closing(f.site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)
