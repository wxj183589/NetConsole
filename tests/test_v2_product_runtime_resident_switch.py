from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
import json
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_ac_resources as ac_raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as ac_capture
from netconsole.backend import v2_ground_switch_cycle as ground
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_ac_resource_batch as ac_batch
from netconsole.backend import v2_product_ac_resources_approval as fixed_ac
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_switch_cycle as switch_cycle
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.backend.v2_product_runtime_resident_plan import ResidentPlanIntent
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_unattended_plan_contract import AC_PLAN_FIELD, plan_digest
from netconsole.repositories.v2_ground_switch_dispatch_origins import read_ground_switch_cycle_origin
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_unattended_plan import save_unattended_plan
from netconsole.storage import v2_catalog_operator_receipt as controls
from test_v2_config_snapshot_cold_recovery import _write_closed_launch_fixture
from test_v2_ground_switch_launch import (  # noqa: F401
    _GROUND, _LLDP_OPERATION, _PORT_OPERATION, _TOKEN, _wait, enable_resident_journal, enrolled_fit_ap, ordinary, switch_runtime,
)
from test_v2_product_runtime_ac_resources import _OUTPUTS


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


def _close_observed_switch_launch(f, guard, owners, payload):
    with _ground_requests(f.runtime, guard, owners=owners) as (app, request):
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        status = _wait(lambda: request("GET", "/status").json()["cycle"],
                       lambda cycle: cycle["rounds_completed"] == 1 or cycle["state"] == "FAILED")
        assert status["rounds_completed"] == 1, status
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
    active = f.runtime.read_resident_plan_intent()
    assert active.action == "ACTIVE"
    return active


@pytest.fixture
def cold_switch_launch(switch_runtime, monkeypatch):  # noqa: F811
    f, _, _, _, _, budget, sample = switch_runtime

    def launch(*, retired_close=True):
        if retired_close:
            _write_closed_launch_fixture(f.runtime, f.launch)
        monkeypatch.setattr(controls, "_protected_profile", local_source._protected_profile)
        cold = ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
        owners = {
            _LLDP_OPERATION: ProductRuntimeSwitchLldpCoordinator(cold, _LLDP_OPERATION, budget=budget, sample=sample),
            _PORT_OPERATION: ProductRuntimeSwitchPortCoordinator(cold, _PORT_OPERATION, budget=budget, sample=sample),
        }
        return cold, owners

    return launch


def _origin_progress(site):
    with closing(site._open("tasks")) as db:
        return db.execute("""SELECT launch_id, cycle_id, rounds_started, rounds_completed, closed_at_ns
                             FROM ground_switch_cycle_origins ORDER BY launch_id, cycle_id""").fetchall()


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


@pytest.mark.parametrize("gap", ["close_proof", "cycle_scope", "last_round", "task_origin", "raw", "saved_static", "credential"])
def test_cold_launch_keeps_exact_intent_when_recovery_evidence_is_incomplete(
    saved_switch_runtime, cold_switch_launch, gap,
):
    f, guard, owners, payload, plan = saved_switch_runtime
    active = _close_observed_switch_launch(f, guard, owners, payload)
    initial = _events(f.runtime)
    with closing(f.site._open("tasks", writable=True)) as db, db:
        if gap == "cycle_scope":
            db.execute("UPDATE ground_switch_cycle_origins SET generation_id=generation_id+1")
        elif gap == "last_round":
            db.execute("UPDATE ground_switch_cycle_origins SET rounds_started=rounds_started+1")
        elif gap == "task_origin":
            db.execute("DELETE FROM ground_switch_dispatch_origins WHERE position=2")
    if gap == "saved_static":
        save_unattended_plan(f.site, plan | {"period_seconds": plan["period_seconds"] - 1}, plan_digest(plan))
    if gap == "raw":
        raw = next((f.site.directory / "raw" / "switch_port_inventory").rglob("*.raw"))
        raw.write_bytes(b"fixture original Raw changed after the round completed")
    if gap == "credential":
        guard.credential_ready = False
    old_origins = _origin_progress(f.site)
    cold, cold_owners = cold_switch_launch(retired_close=gap != "close_proof")
    with _ground_requests(cold, guard, owners=cold_owners) as (_, request):
        status = request("GET", "/status").json()
        assert status["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
        assert not status["aggregate_start_available"] and not status["cycle"]["local_stop_available"]
        assert request("POST", "/start", json=payload).status_code == 409
        assert cold.read_resident_plan_intent() == active and _events(cold) == initial
        assert _origin_progress(f.site) == old_origins
        assert len(guard.connections) == 2
        revocable = gap in {"last_round", "saved_static", "credential"}
        if revocable:
            stopped = _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
        else:
            stopped = request("POST", "/stop")
            assert stopped.status_code == 202
        assert stopped.json()["state"] == ("DRAINED" if revocable else "DRAIN_PENDING")
    actions = [event["action"] for event in _events(cold)]
    assert actions[:3] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED"]
    assert actions[3:] == (["REVOKED"] if revocable else [])
    assert (cold.read_resident_plan_intent() is None) == revocable


def test_cold_launch_keeps_zero_round_switch_intent_without_creating_a_successor(
    saved_switch_runtime, cold_switch_launch, monkeypatch,
):
    f, guard, owners, payload, _ = saved_switch_runtime
    monkeypatch.setattr(ground.GroundSwitchCycle, "run_round", lambda cycle: ([], ground.SWITCH_ROUND_UNCONFIRMED))
    with _ground_requests(f.runtime, guard, owners=owners) as (_, request):
        assert request("POST", "/start", json=payload).status_code == 202
        _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["state"] == "FAILED")
    old = f.runtime.read_resident_plan_intent()
    before = _origin_progress(f.site)
    assert old.action == "ACTIVE" and before[0][2:4] == (0, 0) and before[0][4] is not None
    cold, cold_owners = cold_switch_launch()
    with _ground_requests(cold, guard, owners=cold_owners) as (_, request):
        assert request("GET", "/status").json()["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
        assert cold.read_resident_plan_intent() == old and _origin_progress(f.site) == before
        assert guard.connections == []
        _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
    assert cold.read_resident_plan_intent() is None


def test_switch_claim_shape_accepts_only_ac_siblings_and_active_predecessors(saved_switch_runtime):
    f, _, _, _, plan = saved_switch_runtime
    active = ResidentPlanIntent("ACTIVE", 2, plan, plan_digest(plan), None, 1, 1, f.launch, "a" * 64,
                                switch_cycle_id="b" * 32)
    other_launch = "c" * 32
    assert active.can_recover_in(other_launch)
    assert not active.can_recover_in(f.launch)
    for action in ("START_PENDING", "RECOVERY_CLAIM", "STOP_REQUESTED"):
        assert not replace(active, action=action).can_recover_in(other_launch)
    target = {"device_id": 2, "address_id": 3}
    ac_plan = plan | {AC_PLAN_FIELD: [target | {"role": "PRIMARY", "address": "192.0.2.1"}]}
    assert replace(active, plan=ac_plan).can_recover_in(other_launch)
    mixed = {field: [target] for field in ("quick_ping", "heartbeat", "mr_mesh_link")}
    mixed["syslog_enabled"] = True
    for field, value in mixed.items():
        assert not replace(active, plan=plan | {field: value}).can_recover_in(other_launch)
        assert not replace(active, plan=ac_plan | {field: value}).can_recover_in(other_launch)


@pytest.fixture
def saved_switch_ac_runtime(saved_switch_runtime, switch_runtime, monkeypatch):  # noqa: F811
    f, guard, owners, payload, plan = saved_switch_runtime
    _, _, _, _, Credentials, budget, sample = switch_runtime
    targets = []
    for host in ("192.0.2.72", "192.0.2.73"):
        device_id = f.site.register_device(f"Ground AC {host}", kind="ac")
        address_id = f.site.register_management_address(device_id, "BACKUP", host)
        targets.append({"device_id": device_id, "address_id": address_id, "role": "BACKUP", "address": host})
    mixed = plan | {AC_PLAN_FIELD: targets}
    save_unattended_plan(f.site, mixed, plan_digest(plan))
    offered = [row | {key: str(row[key]) for key in ("device_id", "address_id")} for row in targets]
    monkeypatch.setattr(ac_batch, "ProductSshCredentialStore", Credentials)
    for module in (ac_raw, fixed_ac):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(ac_raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(ac_capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = ac_raw._publish_approved_empty_pair
    monkeypatch.setattr(ac_raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
    ))
    ac_connections = []

    @contextmanager
    def session(slot, *, credential_provider, **_kwargs):
        assert credential_provider(slot).slot == slot
        ac_connections.append(slot.capture.approved_address)
        yield SimpleNamespace(host=slot.capture.approved_address,
                              send_command_timing=lambda command, **_kwargs: _OUTPUTS[command])

    monkeypatch.setattr(fixed_ac, "open_native_ac_resource_ssh_session", session)

    def ac_owner(runtime):
        return {"AC_FIT_AP_RESOURCES": ProductRuntimeAcResourceCoordinator(
            runtime, "AC_FIT_AP_RESOURCES", budget=budget, sample=sample,
        )}

    return f, guard, owners | ac_owner(f.runtime), payload | {"ac_resource_targets": offered}, mixed, ac_owner, ac_connections


def _switch_ac_origins(site):
    with closing(site._open("tasks")) as db:
        links = db.execute("SELECT * FROM ground_switch_ac_round_batches ORDER BY launch_id,round_number").fetchall()
        members = db.execute("SELECT * FROM ac_resource_resident_origins ORDER BY task_id").fetchall()
        return links, members


@pytest.mark.parametrize("gap", [None, "legacy", "batch", "member", "raw", "source"])
def test_switch_ac_cold_recovery_requires_both_halves_of_the_bound_round(saved_switch_ac_runtime, cold_switch_launch, gap):
    f, guard, owners, payload, _, ac_owner, ac_connections = saved_switch_ac_runtime
    old = _close_observed_switch_launch(f, guard, owners, payload)
    original_progress = _origin_progress(f.site)
    (old_link,), old_members = _switch_ac_origins(f.site)
    assert old_link[:4] == (old.launch_id, old.switch_cycle_id, 1, old.record_sha256)
    assert len(old_members) == 2 and {row[6] for row in old_members} == {old_link[4]}
    assert len(ac_connections) == len(guard.connections) == 2
    with closing(f.site._open("tasks", writable=True)) as db, db:
        if gap == "legacy":
            db.execute("DROP TABLE ground_switch_ac_round_batches")
        elif gap == "batch":
            db.execute("UPDATE ground_switch_ac_round_batches SET batch_id=?", ("8" * 32,))
        elif gap == "member":
            db.execute("UPDATE ac_resource_resident_origins SET batch_id=? WHERE task_id=?", ("8" * 32, old_members[0][0]))
        elif gap == "source":
            db.execute("UPDATE collection_admissions SET source_id=source_id+1 WHERE task_id=?", (old_members[0][0],))
    if gap == "raw":
        raw = next((f.site.directory / "raw" / "ac_fit_ap_resources" / f"session-{old_members[0][1]}").glob("*.raw"))
        raw.unlink()

    cold, cold_owners = cold_switch_launch()
    with _ground_requests(cold, guard, owners=cold_owners | ac_owner(cold)) as (_, request):
        if gap is not None:
            status = request("GET", "/status").json()
            assert status["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
            assert cold.read_resident_plan_intent() == old
            assert _origin_progress(f.site) == original_progress
            assert len(ac_connections) == len(guard.connections) == 2
            return

        status = _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["rounds_completed"] == 1)
        current = cold.read_resident_plan_intent()
        assert (current.action, current.launch_id, current.plan, current.source_id, current.generation_id) == (
            "ACTIVE", cold.launch_id, old.plan, old.source_id, old.generation_id,
        )
        assert current.switch_cycle_id != old.switch_cycle_id and len(ac_connections) == len(guard.connections) == 4
        (old_again, new_link), members = _switch_ac_origins(f.site)
        assert old_again == old_link and members[:2] == old_members
        assert new_link[:4] == (current.launch_id, current.switch_cycle_id, 1, current.record_sha256)
        assert new_link[4] != old_link[4] and {row[6] for row in members[2:]} == {new_link[4]}
        assert {row[7:] for row in members[2:]} == {row[7:] for row in old_members}
        _wait(lambda: request("POST", "/cycle/stop", json={"generation": status["cycle"]["generation"]}),
              lambda response: response.status_code == 200)

    assert cold.read_resident_plan_intent() is None
    assert [event["action"] for event in _events(cold)] == ["START_PENDING", "ACTIVE", "RECOVERY_CLAIM", "ACTIVE",
                                                            "STOP_REQUESTED", "REVOKED"]
    assert _origin_progress(f.site)[:1] == original_progress


def test_switch_ac_cold_recovery_blocks_after_next_ac_round_failed_before_admission(
    saved_switch_ac_runtime, cold_switch_launch, monkeypatch,
):
    f, guard, owners, payload, plan, ac_owner, ac_connections = saved_switch_ac_runtime
    save_unattended_plan(f.site, plan | {"period_seconds": 1}, plan_digest(plan))
    started_batches = []
    start = ProductRuntimeAcResourceCoordinator.start_batch

    def fail_second_batch(coordinator, batch_id, *args, **kwargs):
        started_batches.append(batch_id)
        if len(started_batches) == 2:
            raise PermissionError("synthetic failure before the first new AC Task")
        return start(coordinator, batch_id, *args, **kwargs)

    monkeypatch.setattr(ProductRuntimeAcResourceCoordinator, "start_batch", fail_second_batch)
    with _ground_requests(f.runtime, guard, owners=owners) as (app, request):
        response = request("POST", "/start", json=payload | {"period_seconds": 1})
        assert response.status_code == 202, response.text
        status = _wait(lambda: request("GET", "/status").json()["cycle"], lambda cycle: cycle["state"] == "FAILED")
        assert status["fault"] == "AC_RESOURCE_ROUND_INCOMPLETE"
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    old = f.runtime.read_resident_plan_intent()
    (_, old_cycle_id, rounds_started, rounds_completed, closed_at), = _origin_progress(f.site)
    assert (old_cycle_id, rounds_started, rounds_completed) == (old.switch_cycle_id, 2, 1)
    assert closed_at is not None
    links, members = _switch_ac_origins(f.site)
    assert [row[4] for row in links] == started_batches and {row[6] for row in members} == {started_batches[0]}
    cold, cold_owners = cold_switch_launch()
    with _ground_requests(cold, guard, owners=cold_owners | ac_owner(cold)) as (_, request):
        assert request("GET", "/status").json()["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
        assert cold.read_resident_plan_intent() == old
        assert _switch_ac_origins(f.site) == (links, members)
        assert len(started_batches) == len(ac_connections) == len(guard.connections) == 2


def test_cold_launch_resumes_complete_switch_plan_under_a_new_cycle(saved_switch_runtime, cold_switch_launch, monkeypatch):
    f, guard, owners, payload, _ = saved_switch_runtime
    old = _close_observed_switch_launch(f, guard, owners, payload)
    closed_origin, = _origin_progress(f.site)
    cold, cold_owners = cold_switch_launch()
    old_evidence = switch_cycle.read_ground_switch_round_evidence(cold, launch_id=old.launch_id,
                                                                 cycle_id=old.switch_cycle_id, round_number=1)
    dispatch = switch_cycle.SwitchCollectionCycle._dispatch
    dispatch_intents = []

    def record_cold_intent(cycle, attempt):
        dispatch_intents.append(cold.read_resident_plan_intent())
        return dispatch(cycle, attempt)

    monkeypatch.setattr(switch_cycle.SwitchCollectionCycle, "_dispatch", record_cold_intent)
    with _ground_requests(cold, guard, owners=cold_owners) as (_, request):
        status = _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["rounds_completed"] == 1)
        current = cold.read_resident_plan_intent()
        assert current.action == "ACTIVE" and current.launch_id == cold.launch_id and current.plan == old.plan
        assert current.switch_cycle_id != old.switch_cycle_id and dispatch_intents == [current, current]
        assert status["cycle"]["local_stop_available"] and len(guard.connections) == 4
        new_evidence = switch_cycle.read_ground_switch_round_evidence(cold, launch_id=current.launch_id,
                                                                     cycle_id=current.switch_cycle_id, round_number=1)
        assert [(item.operation, item.outcome) for _, item in new_evidence] == [
            (item.operation, "OBSERVED") for _, item in old_evidence
        ]
        assert {item.task_id for _, item in new_evidence}.isdisjoint(item.task_id for _, item in old_evidence)
        assert {item.session_id for _, item in new_evidence}.isdisjoint(item.session_id for _, item in old_evidence)
        _wait(lambda: request("POST", "/cycle/stop", json={"generation": status["cycle"]["generation"]}),
              lambda response: response.status_code == 200)
    assert cold.read_resident_plan_intent() is None
    events = _events(cold)
    assert [event["action"] for event in events] == ["START_PENDING", "ACTIVE", "RECOVERY_CLAIM", "ACTIVE",
                                                       "STOP_REQUESTED", "REVOKED"]
    assert events[2]["previous_sha256"] == old.record_sha256
    assert {event["switch_cycle_id"] for event in events[2:]} == {current.switch_cycle_id}
    assert closed_origin in _origin_progress(f.site)
    assert switch_cycle.read_ground_switch_round_evidence(cold, launch_id=old.launch_id,
                                                          cycle_id=old.switch_cycle_id, round_number=1) == old_evidence


@pytest.mark.parametrize("failure", ["before_write", "after_write", "before_write_read_unavailable", "old_evidence_changes"])
def test_recovery_claim_write_failure_stops_the_exact_persisted_owner(
    saved_switch_runtime, cold_switch_launch, monkeypatch, failure,
):
    f, guard, owners, payload, _ = saved_switch_runtime
    old = _close_observed_switch_launch(f, guard, owners, payload)
    cold, cold_owners = cold_switch_launch()
    append, read = ProductRuntimeAdmission.append_resident_plan_event, ProductRuntimeAdmission.read_resident_plan_intent
    read_unavailable = False
    reserved_cycles = []

    def fail_claim(runtime, action, **kwargs):
        nonlocal read_unavailable
        if action != "RECOVERY_CLAIM":
            return append(runtime, action, **kwargs)
        reserved_cycles.append(kwargs["switch_cycle_id"])
        if failure == "old_evidence_changes":
            with closing(f.site._open("tasks", writable=True)) as db, db:
                db.execute("UPDATE ground_switch_cycle_origins SET rounds_started=rounds_started+1 WHERE launch_id=?", (old.launch_id,))
            return append(runtime, action, **kwargs)
        if failure == "after_write":
            append(runtime, action, **kwargs)
        read_unavailable = failure == "before_write_read_unavailable"
        raise OSError("synthetic claim publication failure")

    def read_claim(runtime):
        if read_unavailable:
            raise OSError("synthetic unavailable journal")
        return read(runtime)

    monkeypatch.setattr(ProductRuntimeAdmission, "append_resident_plan_event", fail_claim)
    monkeypatch.setattr(ProductRuntimeAdmission, "read_resident_plan_intent", read_claim)
    with _ground_requests(cold, guard, owners=cold_owners) as (_, request):
        status = request("GET", "/status").json()
        assert status["cycle"]["fault"] == "RESIDENT_SWITCH_ADMISSION_UNCONFIRMED"
        assert not status["aggregate_start_available"] and len(guard.connections) == 2
        successor, = reserved_cycles
        reserved, = (item for item in _origin_progress(f.site) if item[0] == cold.launch_id)
        assert reserved[:4] == (cold.launch_id, successor, 0, 0) and reserved[4] is not None
        if read_unavailable:
            assert request("POST", "/stop").status_code == 202
            read_unavailable = False
        persisted = cold.read_resident_plan_intent()
        if failure == "after_write":
            assert (persisted.action, persisted.launch_id, persisted.switch_cycle_id) == ("RECOVERY_CLAIM", cold.launch_id, successor)
        else:
            assert persisted == old
        _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
    assert cold.read_resident_plan_intent() is None and len(guard.connections) == 2
    assert {event["switch_cycle_id"] for event in _events(cold)[-2:]} == {persisted.switch_cycle_id}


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
