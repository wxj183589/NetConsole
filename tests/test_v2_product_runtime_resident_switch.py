import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
import json
import socket
import sqlite3
from pathlib import Path
from textwrap import dedent, indent
from threading import Event, Lock
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_ac_resources as ac_raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as ac_capture
from netconsole.application.rail_transit import v2_integer_syslog_desktop as syslog_desktop
from netconsole.application.rail_transit import v2_persistent_syslog_history as syslog_facts
from netconsole.application.rail_transit import v2_persistent_syslog_raw_run as syslog_raw
from netconsole.application.rail_transit import v2_persistent_syslog_segment as syslog_segment
from netconsole.backend import v2_ground_switch_cycle as ground
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_ac_resource_batch as ac_batch
from netconsole.backend import v2_product_ac_resources_approval as fixed_ac
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_runtime_heartbeat as runtime_heartbeat
from netconsole.backend import v2_product_runtime_heartbeat_recovery as heartbeat_recovery
from netconsole.backend import v2_product_runtime_syslog_history as syslog_history
from netconsole.backend import v2_product_switch_cycle as switch_cycle
from netconsole.backend import v2_product_syslog_evidence as syslog_evidence
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.backend.v2_product_runtime_resident_plan import (
    ResidentPlanIntent, _require_mixed_switch_probes_drained, _require_retired_switch_probe_plan,
)
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog, syslog_listener_revision
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_unattended_plan_contract import AC_PLAN_FIELD, plan_digest
from netconsole.repositories.v2_ground_switch_dispatch_origins import (
    create_ground_switch_cycle_origin, read_ground_switch_cycle_origin, start_ground_switch_round,
)
from netconsole.repositories.v2_integer_foundation import _FORMAL_QUICK_PING_SCHEMA, _FORMAL_SYSLOG_SCHEMA
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import admit_running_native_heartbeat_window
from netconsole.repositories.v2_persistent_quick_ping_admission import _abandon_preparation_under_held_pins
from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan, save_unattended_plan
from netconsole.repositories.v2_product_runtime_targets import admit_runtime_quick_ping
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage import v2_catalog_operator_receipt as controls
from test_v2_config_snapshot_cold_recovery import _write_closed_launch_fixture
from test_v2_ground_switch_launch import (  # noqa: F401
    _GROUND, _LLDP_OPERATION, _PORT_OPERATION, _TOKEN, _wait, enable_resident_journal, enrolled_fit_ap, ordinary, switch_runtime,
)
from test_v2_product_runtime_ac_resources import _OUTPUTS
from test_v2_product_runtime_syslog import _port
from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes, synthetic_syslog_task_rows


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
        def request(method, path, *, params=None, **kwargs):
            endpoint = path if path.startswith("/api/") else _GROUND + path
            scope = guard.scope | {"launch_id": runtime.launch_id}
            return client.request(method, endpoint, params=scope | (params or {}), headers=guard.headers, **kwargs)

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

    def launch(*, retired_close=True, predecessor=f.runtime, launch_id="c" * 32):
        if retired_close:
            _write_closed_launch_fixture(predecessor, predecessor.launch_id)
        monkeypatch.setattr(controls, "_protected_profile", local_source._protected_profile)
        cold = ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, launch_id)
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


@pytest.mark.parametrize("gap", [
    "close_proof", "cycle_scope", "last_round", "task_origin", "raw",
    "lldp_fact_count", "port_facts", "saved_static", "credential",
])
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
        elif gap == "lldp_fact_count":
            assert db.execute("UPDATE collection_admissions SET fact_count=fact_count+1 WHERE operation='SWITCH_LLDP'").rowcount == 1
    if gap in {"lldp_fact_count", "port_facts"}:
        with closing(f.site._open("history", writable=True)) as db, db:
            if gap == "lldp_fact_count":
                assert db.execute("UPDATE collection_history_index SET fact_count=fact_count+1 WHERE operation='SWITCH_LLDP'").rowcount == 1
            else:
                assert db.execute("UPDATE switch_port_facts SET ports_json='[]'").rowcount == 1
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
        revocable = gap in {"last_round", "lldp_fact_count", "port_facts", "saved_static", "credential"}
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


def test_mixed_switch_drain_distinguishes_pending_and_abandoned_quick_ping(saved_switch_runtime):
    f, _, _, _, plan = saved_switch_runtime
    endpoint, *_ = plan["switch_targets"]
    target = f.runtime.allocate_target(endpoint["device_id"], endpoint["address_id"])
    selected = {"device_id": target.device_id, "address_id": target.address_id}
    owner = {"source_id": target.source_id, "generation_id": target.generation_id,
             "plan": plan | {"quick_ping": [selected]}}
    with closing(sqlite3.connect(f.site.directory / "tasks.sqlite3")) as db, db:
        db.execute(_FORMAL_QUICK_PING_SCHEMA["tasks"][1])
    with f.runtime.hold_site() as (site, _, __):
        request, admitted = admit_runtime_quick_ping(site, target)
        with pytest.raises(PermissionError, match="unfinished Quick Ping admission"):
            _require_mixed_switch_probes_drained(site, owner, admitted_from_ns=1)
        assert _abandon_preparation_under_held_pins(site, request, admitted)
        _require_mixed_switch_probes_drained(site, owner, admitted_from_ns=1)


def test_switch_claim_shape_requires_supported_siblings(saved_switch_runtime):
    f, _, _, _, plan = saved_switch_runtime
    active = ResidentPlanIntent("ACTIVE", 2, plan, plan_digest(plan), None, 1, 1, f.launch, "a" * 64,
                                switch_cycle_id="b" * 32)
    other_launch = "c" * 32
    assert active.can_recover_in(other_launch)
    assert not active.can_recover_in(f.launch)
    for action in ("START_PENDING", "STOP_REQUESTED"):
        assert not replace(active, action=action).can_recover_in(other_launch)
    assert replace(active, action="RECOVERY_CLAIM").can_recover_in(other_launch)
    target = {"device_id": 2, "address_id": 3}
    ac_plan = plan | {AC_PLAN_FIELD: [target | {"role": "PRIMARY", "address": "192.0.2.1"}]}
    assert replace(active, plan=ac_plan).can_recover_in(other_launch)
    assert replace(active, plan=ac_plan, action="RECOVERY_CLAIM").can_recover_in(other_launch)
    for switch_plan in (plan, ac_plan):
        syslog_plan = switch_plan | {"syslog_enabled": True}
        assert not replace(active, plan=syslog_plan).can_recover_in(other_launch)
        with_listener = replace(active, plan=syslog_plan, switch_syslog_run_id=1)
        assert with_listener.can_recover_in(other_launch)
        assert replace(with_listener, action="RECOVERY_CLAIM").can_recover_in(other_launch)
        assert not replace(with_listener, action="RECOVERY_CLAIM", switch_syslog_run_id=None).can_recover_in(other_launch)
        for field in ("quick_ping", "heartbeat", "mr_mesh_link"):
            direct = replace(active, plan=switch_plan | {field: [target]})
            supported_without_syslog = field != "mr_mesh_link" and switch_plan is plan
            assert direct.can_recover_in(other_launch) == supported_without_syslog
            assert replace(direct, action="RECOVERY_CLAIM").can_recover_in(other_launch) == supported_without_syslog
            assert not replace(direct, action="START_PENDING").can_recover_in(other_launch)
            mixed_plan = syslog_plan | {field: [target]}
            supported = field != "mr_mesh_link" and switch_plan is plan
            assert replace(with_listener, plan=mixed_plan).can_recover_in(other_launch) == supported
            assert replace(with_listener, plan=mixed_plan, action="START_PENDING").can_recover_in(other_launch) == supported
            assert not replace(with_listener, plan=mixed_plan, switch_syslog_run_id=None).can_recover_in(other_launch)
    mr_cycle = {"cycle_id": "d" * 32, "targets": [target | {"role": "PRIMARY", "address": "192.0.2.1"}]}
    for operations in ((_LLDP_OPERATION,), (_PORT_OPERATION,), (_LLDP_OPERATION, _PORT_OPERATION)):
        selected_switches = [row for row in plan["switch_targets"] if row["operation"] in operations]
        mixed = replace(active, plan=plan | {"switch_targets": selected_switches, "mr_mesh_link": [target]}, mr_cycle=mr_cycle)
        assert mixed.can_recover_in(other_launch)
        with_listener = replace(mixed, plan=mixed.plan | {"syslog_enabled": True}, switch_syslog_run_id=1)
        assert with_listener.can_recover_in(other_launch)
        assert not replace(with_listener, mr_cycle=None).can_recover_in(other_launch)
        assert not replace(with_listener, switch_syslog_run_id=None).can_recover_in(other_launch)
        assert replace(mixed, action="RECOVERY_CLAIM").can_recover_in(other_launch)
        assert not replace(mixed, action="RECOVERY_CLAIM", mr_cycle=None).can_recover_in(other_launch)
        assert replace(with_listener, action="RECOVERY_CLAIM").can_recover_in(other_launch)
        assert not replace(with_listener, action="RECOVERY_CLAIM", switch_syslog_run_id=None).can_recover_in(other_launch)
        for action in ("START_PENDING", "STOP_REQUESTED"):
            assert not replace(mixed, action=action).can_recover_in(other_launch)
            assert not replace(with_listener, action=action).can_recover_in(other_launch)
        for sibling, selected in ((AC_PLAN_FIELD, ac_plan[AC_PLAN_FIELD]),
                                  ("quick_ping", [target]), ("heartbeat", [target])):
            for candidate in (mixed, with_listener):
                assert not replace(candidate, plan=candidate.plan | {sibling: selected}).can_recover_in(other_launch)


_SWITCH_MR_RECOVERY_GAPS = (None, "switch_raw", "mr_raw", "mr_history", "mr_endpoint", "stop_requested", "claim_reread")
_PORT_MR_RECOVERY_GAPS = (*_SWITCH_MR_RECOVERY_GAPS, "port_facts", "switch_endpoint", "retired_close")


@pytest.fixture
def switch_mr_runtime(switch_runtime, monkeypatch):  # noqa: F811
    from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
    from netconsole.backend import v2_product_mr_mesh_approval as approval
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
    from netconsole.backend import v2_product_ssh_credentials as ssh
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.repositories.v2_integer_foundation import _MR_MESH_HISTORY_RANGE_DDL, _MR_MESH_LINK_DDL
    from test_v2_persistent_mr_mesh_link import MR_MESH_COMMAND, _RESPONSE

    f, guard, owners, payload, _, budget, sample = switch_runtime
    enable_resident_journal(monkeypatch)
    with closing(f.site._open("history", writable=True)) as db, db:
        db.execute(_MR_MESH_LINK_DDL)
        db.execute(_MR_MESH_HISTORY_RANGE_DDL)
    for module in (mesh, approval, dispatch):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(mesh, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(ssh, "_protected_profile", local_source._protected_profile)
    monkeypatch.setattr(ssh, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(ssh, "protect_windows_data", lambda data, entropy: data[::-1])
    monkeypatch.setattr(ssh, "unprotect_windows_data", lambda data, entropy: data[::-1])
    publish = dispatch._publish_approved_empty_pair
    monkeypatch.setattr(dispatch, "_publish_approved_empty_pair", lambda *a, **kw: publish(
        *a, **kw, write_and_flush=lambda path, data: path.write_bytes(data),
    ))

    mr = f.site.register_device("Ground MR", kind="mr")
    address = f.site.register_management_address(mr, "BACKUP", "192.0.2.81")
    ssh.ProductSshCredentialStore(f.runtime).save(mr, address, ssh.SshConfiguration(22, "fixture", "synthetic"))
    mr_commands = []

    @contextmanager
    def open_session(slot, *, credential_provider, **kwargs):
        assert (slot.target.device_id, slot.target.address_id, slot.target.role, slot.address) == (
            mr, address, "BACKUP", "192.0.2.81",
        )
        assert credential_provider(slot).slot == slot

        def respond(command, **kwargs):
            assert command == MR_MESH_COMMAND
            mr_commands.append(slot.session_id)
            return _RESPONSE.decode()

        yield SimpleNamespace(host=slot.address, send_command_timing=respond)

    monkeypatch.setattr(approval, "open_native_mr_mesh_ssh_session", open_session)

    def with_mr(runtime, finite_owners):
        return finite_owners | {"MR_MESH_LINK": ProductRuntimeMeshCoordinator(
            runtime, "MR_MESH_LINK", budget=budget, sample=sample,
        )}

    return f, guard, owners, payload, with_mr, mr, address, mr_commands


@pytest.mark.parametrize(("operations", "gap", "with_syslog"), [
    pytest.param(operations, gap, False, id=f"{'+'.join(operations)}-{gap}")
    for operations, gaps in (
        ((_LLDP_OPERATION,), _SWITCH_MR_RECOVERY_GAPS),
        ((_PORT_OPERATION,), _PORT_MR_RECOVERY_GAPS),
        ((_LLDP_OPERATION, _PORT_OPERATION), (*_PORT_MR_RECOVERY_GAPS, "port_raw", "lldp_fact_count")),
    )
    for gap in gaps
] + [
    pytest.param((operation,), gap, True, id=f"{operation}-syslog-{gap}")
    for operation in (_LLDP_OPERATION, _PORT_OPERATION)
    for gap in (None, "switch_raw", "mr_raw", "syslog_close")
] + [
    pytest.param((_LLDP_OPERATION, _PORT_OPERATION), gap, True, id=f"lldp+port-syslog-{gap}")
    for gap in (None, "port_facts", "mr_endpoint", "retired_close", "stop_requested", "syslog_claim_reread")
])
def test_saved_switch_and_mr_recover_only_with_exact_original_owners(
    switch_mr_runtime, cold_switch_launch, monkeypatch, operations, gap, with_syslog,
):
    from netconsole.backend.v2_unattended_plan import parse_saved_unattended_plan

    f, guard, owners, payload, with_mr, mr, address, mr_commands = switch_mr_runtime
    selections = [next(row for row in payload["switch_targets"] if row["operation"] == operation)
                  for operation in operations]
    plan = {key: value for key, value in payload.items() if key != "syslog_revision"} | {
        "switch_targets": [row | {"role": "BACKUP", "address": "192.0.2.69"} for row in selections],
        "mr_mesh_targets": [{"device_id": str(mr), "address_id": str(address)}],
        "syslog": with_syslog,
    }
    config = _configure_resident_syslog(f, monkeypatch) if with_syslog else None
    revision = syslog_listener_revision(f.site.site_id, config) if with_syslog else None
    start = plan | {"syslog_revision": revision}
    prior_syslog = b"<34>Dec 22 12:00:00 switch-mr-before-restart"
    next_syslog = b"<34>Dec 22 12:00:01 switch-mr-after-restart"
    save_unattended_plan(f.site, parse_saved_unattended_plan(plan).repository_payload(f.site.site_id), None)
    with _ground_requests(f.runtime, guard, owners=with_mr(f.runtime, owners)) as (app, request):
        saved = request("GET", "/plan")
        assert saved.status_code == 200 and saved.json()["plan"]["mr_mesh_targets"][0]["state"] == "READY"
        response = request("POST", "/start", json=start)
        assert response.status_code == 202, response.text
        cycle = _wait(lambda: request("GET", "/status").json()["cycle"],
                      lambda value: value["rounds_completed"] == 1 or value["state"] == "FAILED")
        assert cycle["rounds_completed"] == 1, request("GET", "/status").text
        if with_syslog:
            _receive_resident_syslog(request, config, prior_syslog)
            syslog_run, = [row for row in request("GET", "/tasks").json()["other_runs"] if row["owner"] == "syslog"]
            assert syslog_run["session_id"] == syslog_run["run_id"]
            if gap == "stop_requested":
                run_id = syslog_run["run_id"]
                stopped = request("POST", f"/syslog-runs/{run_id}/stop", params={"session_id": run_id})
                assert stopped.status_code == 200 and stopped.json()["archive_confirmed"], stopped.text
        _wait(app.state.probe_owned_shutdown, lambda value: value == "closed")
    active = f.runtime.read_resident_plan_intent()
    assert active.action == ("STOP_REQUESTED" if with_syslog and gap == "stop_requested" else "ACTIVE")
    assert len(mr_commands) == 1
    if with_syslog:
        run_id = int(syslog_run["run_id"])
        if active.action == "ACTIVE":
            assert active.switch_syslog_run_id == run_id
        else:
            assert _events(f.runtime)[-2]["switch_syslog_run_id"] == run_id
        control = f.runtime._selection.location.directory
        listener_close = control / f"syslog-runtime-site-{f.site.site_id}-run-{run_id}-{f.launch}-closed.proof"
    assert [op for op, _ in guard.connections] == list(operations)
    switch_domains = tuple(operation.lower() for operation in operations)
    raw_files = {op: next((f.site.directory / "raw" / op).rglob("*.raw"))
                 for op in (*switch_domains, "mr_mesh_link")}
    original_raw = {op: path.read_bytes() for op, path in raw_files.items()}
    syslog_runs = f.site.directory / "raw" / "syslog"
    original_syslog_runs = set(syslog_runs.glob("run-*"))

    def remove_port_facts():
        with closing(f.site._open("history", writable=True)) as db, db:
            assert db.execute("DELETE FROM switch_port_facts").rowcount == 1

    changed_raw = {"switch_raw": switch_domains[0], "port_raw": "switch_port_inventory", "mr_raw": "mr_mesh_link"}.get(gap)
    if changed_raw is not None:
        raw_files[changed_raw].write_bytes(b"changed fixture Raw")
    elif gap == "port_facts":
        with closing(f.site._open("history", writable=True)) as db, db:
            assert db.execute("UPDATE switch_port_facts SET ports_json='[]'").rowcount == 1
    elif gap == "mr_history":
        with closing(f.site._open("history", writable=True)) as db, db:
            db.execute("UPDATE collection_history_index SET observed_at_ns=observed_at_ns+1 WHERE operation='MR_MESH_LINK'")
    elif gap == "lldp_fact_count":
        with closing(f.site._open("tasks", writable=True)) as db, db:
            assert db.execute("UPDATE collection_admissions SET fact_count=fact_count+1 WHERE operation='SWITCH_LLDP'").rowcount == 1
        with closing(f.site._open("history", writable=True)) as db, db:
            assert db.execute("UPDATE collection_history_index SET fact_count=fact_count+1 WHERE operation='SWITCH_LLDP'").rowcount == 1
    elif gap in {"mr_endpoint", "switch_endpoint"}:
        changed_address = address if gap == "mr_endpoint" else int(selections[0]["address_id"])
        with closing(f.site._open("static", writable=True)) as db, db:
            db.execute("UPDATE management_addresses SET address='192.0.2.82' WHERE address_id=?", (changed_address,))
    elif gap == "stop_requested" and not with_syslog:
        f.runtime.append_resident_plan_event(
            "STOP_REQUESTED", plan=active.plan, syslog_revision=None,
            source_id=active.source_id, generation_id=active.generation_id, prior=active,
        )
    elif gap == "syslog_close":
        listener_close.unlink()

    prior = f.runtime.read_resident_plan_intent()
    before = _events(f.runtime)
    origins = _origin_progress(f.site)
    cold, cold_owners = cold_switch_launch(retired_close=gap != "retired_close")
    claim_reread = gap in {"claim_reread", "syslog_claim_reread"}
    if claim_reread:
        append = cold.append_resident_plan_event

        def append_with_evidence_loss(action, **kwargs):
            if action == "RECOVERY_CLAIM":
                if gap == "syslog_claim_reread":
                    listener_close.unlink()
                elif _PORT_OPERATION in operations:
                    remove_port_facts()
                else:
                    raw_files["mr_mesh_link"].write_bytes(b"changed after recovery preflight")
            return append(action, **kwargs)

        monkeypatch.setattr(cold, "append_resident_plan_event", append_with_evidence_loss)
    pending_stop = gap in {"switch_raw", "port_raw", "mr_history", "retired_close", "syslog_close", "syslog_claim_reread"}
    with _ground_requests(cold, guard, owners=with_mr(cold, cold_owners)) as (app, request):
        if gap is None:
            cycle = _wait(lambda: request("GET", "/status").json()["cycle"],
                          lambda value: value["rounds_completed"] == 1 or value["state"] == "FAILED")
            assert cycle["rounds_completed"] == 1, cycle
            successor = cold.read_resident_plan_intent()
            assert (successor.action, successor.plan, successor.launch_id) == ("ACTIVE", active.plan, cold.launch_id)
            assert (successor.source_id, successor.generation_id) == (active.source_id, active.generation_id)
            assert successor.switch_cycle_id != active.switch_cycle_id
            assert successor.mr_cycle["targets"] == active.mr_cycle["targets"]
            assert successor.mr_cycle["cycle_id"] != active.mr_cycle["cycle_id"]
            assert request("POST", "/start", json=start).status_code == 409
            assert len(mr_commands) == len(set(mr_commands)) == 2
            assert [op for op, _ in guard.connections] == list(operations) * 2
            assert len({session_id for _, session_id in guard.connections}) == len(guard.connections)
            assert {op: path.read_bytes() for op, path in raw_files.items()} == original_raw
            assert [event["action"] for event in _events(cold)] == ["START_PENDING", "ACTIVE", "RECOVERY_CLAIM", "ACTIVE"]
            if with_syslog:
                new_run, = [row for row in request("GET", "/tasks").json()["other_runs"] if row["owner"] == "syslog"]
                assert new_run["session_id"] == new_run["run_id"]
                assert successor.switch_syslog_run_id == int(new_run["run_id"]) > active.switch_syslog_run_id
                assert len(set(syslog_runs.glob("run-*")) - original_syslog_runs) == 1
                _receive_resident_syslog(request, config, next_syslog)
            wrong_stop = request("POST", "/cycle/stop", json={"generation": cycle["generation"] + 1})
            assert wrong_stop.status_code == 409 and cold.read_resident_plan_intent() == successor
            stopped = _wait(lambda: request("POST", "/cycle/stop", json={"generation": cycle["generation"]}),
                            lambda response: response.status_code == 200)
            assert stopped.json()["aggregate_reserved_owners"] == []
            if with_syslog:
                assert stopped.json()["ground_syslog_run"]["state"] == "ARCHIVED"
                _wait(app.state.probe_owned_shutdown, lambda value: value == "closed")
        else:
            status = request("GET", "/status").json()
            blocked = "RESIDENT_SWITCH_ADMISSION_UNCONFIRMED" if claim_reread else "RESIDENT_SWITCH_RECOVERY_BLOCKED"
            assert status["cycle"]["fault"] == blocked
            assert request("POST", "/start", json=start).status_code == 409
            assert cold.read_resident_plan_intent() == prior and _events(cold) == before
            observed_origins = _origin_progress(f.site)
            if claim_reread:
                assert observed_origins[:-1] == origins
                assert observed_origins[-1][0] == cold.launch_id and observed_origins[-1][2:4] == (0, 0)
                assert observed_origins[-1][4] is not None
            else:
                assert observed_origins == origins
            assert [op for op, _ in guard.connections] == list(operations)
            assert len(mr_commands) == 1
            assert set(syslog_runs.glob("run-*")) == original_syslog_runs
            stopped = _wait(lambda: request("POST", "/stop"),
                            lambda response: response.status_code == (202 if pending_stop else 200))
            if pending_stop:
                assert stopped.json()["state"] == "DRAIN_PENDING"
                intent = cold.read_resident_plan_intent()
                assert intent.action == "STOP_REQUESTED"
                assert (intent.switch_cycle_id, intent.mr_cycle) == (active.switch_cycle_id, active.mr_cycle)
    assert (cold.read_resident_plan_intent() is None) == (not pending_stop)
    if with_syslog and gap is None:
        assert_synthetic_syslog_raw_hashes(f.site.directory, (prior_syslog, next_syslog), expected_runs=2)
        old_task, new_task = synthetic_syslog_task_rows(f.site.directory)
        for (task_id, locator), run_id in ((old_task, active.switch_syslog_run_id), (new_task, successor.switch_syslog_run_id)):
            assert locator.startswith(f"syslog/run-{run_id}-session-{run_id}-stream-{run_id}/")
            task, raw = syslog_history.read_enrolled_syslog_task_raw(cold, task_id)
            assert (task.raw_locator, task.outcome, task.fact_count) == (locator, "OBSERVED", 1)
            assert raw == (f.site.directory / "raw" / locator).read_bytes()
        stopped_events = _events(cold)
        assert [event["action"] for event in stopped_events[-2:]] == ["STOP_REQUESTED", "REVOKED"]
        stopped_origins = _origin_progress(f.site)
        assert len(stopped_origins) == 2 and stopped_origins[:1] == origins
        stopped_runs = set(syslog_runs.glob("run-*"))
        fresh, fresh_owners = cold_switch_launch(predecessor=cold, launch_id="d" * 32)
        with _ground_requests(fresh, guard, owners=with_mr(fresh, fresh_owners)) as (_, request):
            assert request("GET", "/status").json()["owners"]["syslog"]["state"] == "NOT_STARTED"
            assert fresh.read_resident_plan_intent() is None and _events(fresh) == stopped_events
            assert _origin_progress(f.site) == stopped_origins and set(syslog_runs.glob("run-*")) == stopped_runs
            assert [op for op, _ in guard.connections] == list(operations) * 2 and len(mr_commands) == 2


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


@pytest.fixture
def saved_switch_syslog_runtime(request, saved_switch_runtime, monkeypatch):
    ac_owner, ac_connections = None, []
    if request.param:
        f, guard, owners, payload, plan, ac_owner, ac_connections = request.getfixturevalue("saved_switch_ac_runtime")
    else:
        f, guard, owners, payload, plan = saved_switch_runtime
    config = _configure_resident_syslog(f, monkeypatch)
    revision = syslog_listener_revision(f.site.site_id, config)
    save_unattended_plan(f.site, plan | {"syslog_enabled": True}, plan_digest(plan))
    return f, guard, owners, payload | {"syslog": True, "syslog_revision": revision}, config, ac_owner, ac_connections


def _configure_resident_syslog(f, monkeypatch):
    for domain, tables in _FORMAL_SYSLOG_SCHEMA.items():
        with closing(f.site._open(domain, writable=True)) as db, db:
            for _, _, _, ddl in tables:
                db.execute(ddl)
    config = SyslogListenerConfig("127.0.0.1", _port(), False, True)
    f.site.set_syslog_settings(bind_address=config.address, port=config.port, tcp_enabled=False, udp_enabled=True)
    monkeypatch.setattr(syslog_desktop, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    native_profile = local_source._protected_profile

    @contextmanager
    def profile(path):
        with native_profile(path) as control:
            control.canonical_root = path
            yield control

    for module in (local_source, syslog_evidence, syslog_history):
        monkeypatch.setattr(module, "_protected_profile", profile)
    for module in (runtime_heartbeat, syslog_evidence, syslog_raw):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    reserve = admission._reserve_persistent_v2_collector

    def reserve_syslog(reservation, *, approved_static_file_id=f.runtime.pins.static_file_id):
        return reserve(reservation, approved_static_file_id=approved_static_file_id)

    for module in (syslog_raw, syslog_facts, syslog_segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", reserve_syslog)
    publish = syslog_segment._publish_approved_empty_pair
    monkeypatch.setattr(syslog_segment, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
    ))
    return config


def _receive_resident_syslog(request, config, message):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.sendto(message, (config.address, config.port))
    _wait(lambda: request("GET", "/api/v2/integer/syslog/status").json(),
          lambda status: status["traffic"]["UDP"]["raw_confirmed_records"] == 1)


@pytest.mark.parametrize(
    ("saved_switch_syslog_runtime", "gap"),
    [pytest.param(False, gap, id=f"switch-syslog-{gap}") for gap in (
        None, "empty", "allocation", "close", "raw-marker", "listener-fault",
    )] + [pytest.param(True, gap, id=f"switch-ac-syslog-{gap}") for gap in (
        None, "allocation", "close", "wrong-run-close", "raw-marker", "listener-fault", "ac-link", "ac-raw",
        "legacy-listener",
    )],
    indirect=["saved_switch_syslog_runtime"],
)
def test_switch_syslog_cold_recovery_uses_the_original_closed_listener(
    saved_switch_syslog_runtime, cold_switch_launch, monkeypatch, gap,
):
    f, guard, owners, payload, config, ac_owner, ac_connections = saved_switch_syslog_runtime
    if gap == "legacy-listener":
        from netconsole.backend import v2_product_runtime_resident_plan as resident_plan

        monkeypatch.setattr(resident_plan, "bind_resident_pending_syslog", lambda *_: None)
        append = ProductRuntimeAdmission.append_resident_plan_event

        def publish_without_listener(runtime, action, **kwargs):
            if runtime is f.runtime and action == "ACTIVE":
                kwargs.pop("switch_syslog_run_id", None)
            return append(runtime, action, **kwargs)

        monkeypatch.setattr(ProductRuntimeAdmission, "append_resident_plan_event", publish_without_listener)
    if gap == "listener-fault":
        dispatch = switch_cycle.SwitchCollectionCycle._dispatch
        failed = Event()
        loss = ProductRuntimeSyslog.loss_snapshot.fget

        def dispatch_after_listener_fault(cycle, attempt):
            dispatch(cycle, attempt)
            if len(guard.connections) == 2:
                failed.set()

        monkeypatch.setattr(switch_cycle.SwitchCollectionCycle, "_dispatch", dispatch_after_listener_fault)
        monkeypatch.setattr(ProductRuntimeSyslog, "loss_snapshot", property(
            lambda application: {"failure_code": "fixture"} if failed.is_set() else loss(application),
        ))

    def run_id(request):
        owner, = [row for row in request("GET", "/tasks").json()["other_runs"] if row["owner"] == "syslog"]
        return int(owner["run_id"])

    first = b"<34>Dec 22 12:00:00 switch-syslog-before-restart"
    second = b"<34>Dec 22 12:00:01 switch-syslog-after-restart"
    with _ground_requests(f.runtime, guard, owners=owners) as (app, request):
        if gap == "wrong-run-close":
            assert request("POST", "/api/v2/integer/syslog/reopen").status_code == 200
            independent_run = run_id(request)
            stopped = request("POST", "/api/v2/integer/syslog/stop")
            assert stopped.status_code == 200, stopped.text
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        prior_run = run_id(request)
        status = _wait(lambda: request("GET", "/status").json()["cycle"],
                       lambda cycle: cycle["rounds_completed"] == 1 or cycle["state"] == "FAILED")
        assert status["rounds_completed"] == (0 if gap == "listener-fault" else 1), status
        if gap == "listener-fault":
            assert status["fault"] == "SYSLOG_RUNTIME_UNCONFIRMED"
            failed.clear()
        if gap != "empty":
            _receive_resident_syslog(request, config, first)
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    active = f.runtime.read_resident_plan_intent()
    assert (active.action, active.switch_syslog_run_id) == ("ACTIVE", None if gap == "legacy-listener" else prior_run)
    original_origin, = _origin_progress(f.site)
    assert original_origin[2:4] == (1, 0 if gap == "listener-fault" else 1)
    if ac_owner is not None:
        (old_link,), old_members = _switch_ac_origins(f.site)
        assert old_link[:4] == (active.launch_id, active.switch_cycle_id, 1, active.record_sha256)
        assert len(old_members) == 2 and {row[6] for row in old_members} == {old_link[4]}
        assert len(ac_connections) == 2
    control = f.runtime._selection.location.directory
    raw_run = f.site.directory / "raw" / "syslog" / f"run-{prior_run}-session-{prior_run}-stream-{prior_run}"
    if gap == "allocation":
        allocation = control / f"syslog-runtime-site-{f.site.site_id}-run-{prior_run}-allocated.proof"
        record = json.loads(allocation.read_bytes())
        allocation.write_text(json.dumps(record | {"source_id": str(active.source_id + 1)}, sort_keys=True,
                                         separators=(",", ":")), encoding="utf-8")
    elif gap == "close":
        (control / f"syslog-runtime-site-{f.site.site_id}-run-{prior_run}-{f.launch}-closed.proof").unlink()
    elif gap == "wrong-run-close":
        assert independent_run < prior_run
        independent_close = control / f"syslog-runtime-site-{f.site.site_id}-run-{independent_run}-{f.launch}-closed.proof"
        owned_close = control / f"syslog-runtime-site-{f.site.site_id}-run-{prior_run}-{f.launch}-closed.proof"
        owned_close.write_bytes(independent_close.read_bytes())
    elif gap == "raw-marker":
        (raw_run / "run.closed").write_bytes(b"fixture-different-close-marker")
    elif gap == "ac-link":
        with closing(f.site._open("tasks", writable=True)) as db, db:
            db.execute("DELETE FROM ground_switch_ac_round_batches WHERE batch_id=?", (old_link[4],))
    elif gap == "ac-raw":
        raw = next((f.site.directory / "raw" / "ac_fit_ap_resources" / f"session-{old_members[0][1]}").glob("*.raw"))
        raw.unlink()

    original_runs = set((f.site.directory / "raw" / "syslog").glob("run-*"))
    old_events = _events(f.runtime)
    cold, cold_owners = cold_switch_launch()
    if ac_owner is not None:
        cold_owners.update(ac_owner(cold))
        original_ac = _switch_ac_origins(f.site)
    with _ground_requests(cold, guard, owners=cold_owners) as (_, request):
        if gap not in {None, "empty"}:
            assert request("GET", "/status").json()["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
            assert cold.read_resident_plan_intent() == active and _events(cold) == old_events
            assert _origin_progress(f.site) == [original_origin] and len(guard.connections) == 2
            assert set((f.site.directory / "raw" / "syslog").glob("run-*")) == original_runs
            if ac_owner is not None:
                assert _switch_ac_origins(f.site) == original_ac and len(ac_connections) == 2
            return

        status = _wait(lambda: request("GET", "/status").json(), lambda body: body["cycle"]["rounds_completed"] == 1)
        current = cold.read_resident_plan_intent()
        assert (current.action, current.launch_id, current.plan) == ("ACTIVE", cold.launch_id, active.plan)
        assert (current.source_id, current.generation_id) == (active.source_id, active.generation_id)
        assert current.switch_cycle_id != active.switch_cycle_id
        assert current.switch_syslog_run_id == run_id(request) > prior_run
        assert len(guard.connections) == 4
        if ac_owner is not None:
            (old_again, new_link), members = _switch_ac_origins(f.site)
            assert old_again == old_link and members[:2] == old_members
            assert new_link[:4] == (current.launch_id, current.switch_cycle_id, 1, current.record_sha256)
            assert new_link[4] != old_link[4] and {row[6] for row in members[2:]} == {new_link[4]}
            assert {row[7:] for row in members[2:]} == {row[7:] for row in old_members}
            assert len(ac_connections) == 4
        if gap is None:
            (task_id, locator), = synthetic_syslog_task_rows(f.site.directory)
            task, original_raw = syslog_history.read_enrolled_syslog_task_raw(cold, task_id)
            assert task.raw_locator == locator and task.outcome == "OBSERVED"
            assert original_raw == (f.site.directory / "raw" / locator).read_bytes()
        _receive_resident_syslog(request, config, second)
        stopped = _wait(lambda: request("POST", "/cycle/stop", json={"generation": status["cycle"]["generation"]}),
                        lambda response: response.status_code == 200)
        assert stopped.json()["ground_syslog_run"]["state"] == "ARCHIVED"
    assert cold.read_resident_plan_intent() is None
    assert _origin_progress(f.site)[:1] == [original_origin]
    assert [event["action"] for event in _events(cold)] == [
        "START_PENDING", "ACTIVE", "RECOVERY_CLAIM", "ACTIVE", "STOP_REQUESTED", "REVOKED",
    ]
    assert_synthetic_syslog_raw_hashes(f.site.directory, (second,) if gap == "empty" else (first, second))


@pytest.mark.parametrize("saved_switch_syslog_runtime", [False, True], indirect=True, ids=["without-ac", "with-ac"])
def test_switch_syslog_plan_keeps_the_independent_listener_unbound(saved_switch_syslog_runtime):
    f, guard, owners, payload, _, _, _ = saved_switch_syslog_runtime
    with _ground_requests(f.runtime, guard, owners=owners) as (_, request):
        assert request("POST", "/api/v2/integer/syslog/reopen").status_code == 200
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        status = _wait(lambda: request("GET", "/status").json()["cycle"], lambda cycle: cycle["rounds_completed"] == 1)
        assert status["syslog_ownership"] == "RETAINED_INDEPENDENT"
        active = f.runtime.read_resident_plan_intent()
        assert active.action == "ACTIVE" and active.switch_syslog_run_id is None
        assert not active.can_recover_in("c" * 32)
        _wait(lambda: request("POST", "/cycle/stop", json={"generation": status["generation"]}),
              lambda response: response.status_code == 200)
        assert request("GET", "/api/v2/integer/syslog/status").json()["state"] == "RUNNING"
    assert f.runtime.read_resident_plan_intent() is None


@pytest.mark.parametrize("finish_plan_stop", [False, True])
@pytest.mark.parametrize("saved_switch_syslog_runtime", [False, True], indirect=True, ids=["without-ac", "with-ac"])
def test_stopping_the_exact_owned_syslog_run_fences_cold_switch_syslog_resume(
    saved_switch_syslog_runtime, cold_switch_launch, finish_plan_stop,
):
    f, guard, owners, payload, _, ac_owner, ac_connections = saved_switch_syslog_runtime
    with _ground_requests(f.runtime, guard, owners=owners) as (app, request):
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        status = _wait(lambda: request("GET", "/status").json()["cycle"], lambda cycle: cycle["rounds_completed"] == 1)
        active = f.runtime.read_resident_plan_intent()
        run_id = active.switch_syslog_run_id
        stopped = request("POST", f"/syslog-runs/{run_id}/stop", params={"session_id": str(run_id)})
        assert stopped.status_code == 200, stopped.text
        stop = f.runtime.read_resident_plan_intent()
        assert stop.action == "STOP_REQUESTED" and stop.switch_cycle_id == active.switch_cycle_id
        if finish_plan_stop:
            _wait(lambda: request("POST", "/cycle/stop", json={"generation": status["generation"]}),
                  lambda response: response.status_code == 200)
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    cold, cold_owners = cold_switch_launch()
    if ac_owner is not None:
        cold_owners.update(ac_owner(cold))
    with _ground_requests(cold, guard, owners=cold_owners) as (_, request):
        assert cold.read_resident_plan_intent() == (None if finish_plan_stop else stop)
        assert request("GET", "/status").json()["owners"]["syslog"]["state"] == "NOT_STARTED"
        assert len(_origin_progress(f.site)) == 1 and len(guard.connections) == 2
        if ac_owner is not None:
            assert len(ac_connections) == 2
        if not finish_plan_stop:
            _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
    assert cold.read_resident_plan_intent() is None


@pytest.mark.parametrize("saved_switch_syslog_runtime", [True], indirect=True, ids=["with-ac"])
@pytest.mark.parametrize("stop_during", ["ac", "switch"])
def test_stopping_owned_syslog_fences_new_switch_dispatch(
    saved_switch_syslog_runtime, cold_switch_launch, monkeypatch, stop_during,
):
    f, guard, owners, payload, config, ac_owner, _ = saved_switch_syslog_runtime
    in_flight, release = Event(), Event()
    open_ac = fixed_ac.open_native_ac_resource_ssh_session
    dispatch_switch = switch_cycle.SwitchCollectionCycle._dispatch

    @contextmanager
    def hold_first_ac(slot, **kwargs):
        with open_ac(slot, **kwargs) as session:
            if slot.capture.approved_address == "192.0.2.72":
                in_flight.set()
                assert release.wait(10)
            yield session

    def hold_first_switch(cycle, attempt):
        dispatch_switch(cycle, attempt)
        if attempt.dispatch.position == 1:
            in_flight.set()
            assert release.wait(10)

    admitted_switches = int(stop_during == "switch")
    if stop_during == "ac":
        monkeypatch.setattr(fixed_ac, "open_native_ac_resource_ssh_session", hold_first_ac)
    else:
        monkeypatch.setattr(switch_cycle.SwitchCollectionCycle, "_dispatch", hold_first_switch)
    raw_message = b"<34>Dec 22 12:00:00 switch-ac-syslog-stop-fence"
    with _ground_requests(f.runtime, guard, owners=owners) as (app, request):
        started = request("POST", "/start", json=payload)
        assert started.status_code == 202, started.text
        try:
            assert in_flight.wait(10)
            assert len(guard.connections) == admitted_switches
            active = f.runtime.read_resident_plan_intent()
            run_id = active.switch_syslog_run_id
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.sendto(raw_message, (config.address, config.port))
            _wait(lambda: request("GET", "/api/v2/integer/syslog/status").json(),
                  lambda body: body["traffic"]["UDP"]["raw_confirmed_records"] == 1)

            def stop_listener():
                return request("POST", f"/syslog-runs/{run_id}/stop", params={"session_id": str(run_id)})

            with monkeypatch.context() as fail_close:
                fail_close.setattr(ProductRuntimeSyslog, "stop", lambda self: False)
                pending = stop_listener()
                assert pending.status_code == 202 and not pending.json()["archive_confirmed"], pending.text
                fence = f.runtime.read_resident_plan_intent()
                assert (fence.action, fence.previous_sha256) == ("STOP_REQUESTED", active.record_sha256)
                release.set()
                batch = owners["AC_FIT_AP_RESOURCES"].batch
                completed = _wait(batch.snapshot, lambda body: body["status"] == "completed")
                assert all(item["state"] == "observed" and item["raw_receipt_sha256"] for item in completed["items"])
                cycle = _wait(lambda: request("GET", "/status").json()["cycle"],
                              lambda body: not body["active"] or body["rounds_completed"] > 0)
                assert cycle["rounds_completed"] == 0 and len(guard.connections) == admitted_switches, cycle

            with ThreadPoolExecutor(max_workers=2) as pool:
                archived = [future.result(timeout=10) for future in (pool.submit(stop_listener), pool.submit(stop_listener))]
            assert all(response.status_code == 200 and response.json()["archive_confirmed"] for response in archived)
            _wait(lambda: request("POST", "/cycle/stop", json={"generation": cycle["generation"]}),
                  lambda response: response.status_code == 200)
        finally:
            release.set()
            _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    assert f.runtime.read_resident_plan_intent() is None
    assert [event["action"] for event in _events(f.runtime)] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED", "REVOKED"]
    assert_synthetic_syslog_raw_hashes(f.site.directory, (raw_message,))
    assert len(list(f.runtime._selection.location.directory.glob("syslog-runtime-*-closed.proof"))) == 1
    for item in completed["items"]:
        raw_file = f.site.directory / "raw" / "ac_fit_ap_resources" / f"session-{item['session_id']}" / "1.raw"
        assert raw_file.read_bytes()
    evidence = switch_cycle.read_ground_switch_round_evidence(
        f.runtime, launch_id=active.launch_id, cycle_id=active.switch_cycle_id, round_number=1,
    )
    assert len(evidence) == admitted_switches
    assert all(item.outcome == "OBSERVED" and item.raw_receipt_sha256 for _, item in evidence)

    cold, cold_owners = cold_switch_launch()
    with _ground_requests(cold, guard, owners=cold_owners | ac_owner(cold)) as (_, request):
        assert request("GET", "/status").json()["cycle"]["rounds_started"] == 0
        assert cold.read_resident_plan_intent() is None
        assert len(guard.connections) == admitted_switches


@pytest.mark.parametrize("saved_switch_syslog_runtime", [True], indirect=True, ids=["with-ac"])
@pytest.mark.parametrize("second_operation", [_LLDP_OPERATION, _PORT_OPERATION])
@pytest.mark.parametrize("second_admitted", [False, True], ids=["stop-first", "admit-first"])
@pytest.mark.parametrize("pause", [False, True], ids=["listener-stop", "plan-pause"])
def test_owned_syslog_stop_orders_switch_task_admission(
    saved_switch_syslog_runtime, monkeypatch, second_operation, second_admitted, pause,
):
    f, guard, owners, payload, config, _, _ = saved_switch_syslog_runtime
    if payload["switch_targets"][-1]["operation"] != second_operation:
        plan = read_unattended_plan(f.site)
        save_unattended_plan(f.site, plan | {"switch_targets": plan["switch_targets"][::-1]}, plan_digest(plan))
        payload = payload | {"switch_targets": payload["switch_targets"][::-1]}
    first_operation = payload["switch_targets"][0]["operation"]
    reached, release = Event(), Event()
    prepare = switch_cycle.SwitchCollectionCycle._prepare
    dispatch_switch = switch_cycle.SwitchCollectionCycle._dispatch

    def wait_on_second(dispatch):
        if dispatch.position == 2:
            reached.set()
            assert release.wait(10)

    def hold_before_admission(cycle, operation, device_id, address_id, expected_target, dispatch):
        wait_on_second(dispatch)
        return prepare(cycle, operation, device_id, address_id, expected_target, dispatch)

    def hold_after_admission(cycle, attempt):
        wait_on_second(attempt.dispatch)
        return dispatch_switch(cycle, attempt)

    if second_admitted:
        monkeypatch.setattr(switch_cycle.SwitchCollectionCycle, "_dispatch", hold_after_admission)
    else:
        monkeypatch.setattr(switch_cycle.SwitchCollectionCycle, "_prepare", hold_before_admission)

    if pause:
        append_event = ProductRuntimeAdmission.append_resident_plan_event
        close_admission = switch_cycle.SwitchCollectionCycle.close_admission
        admission_closed = Event()

        def observe_close(cycle):
            close_admission(cycle)
            admission_closed.set()

        def verify_pause_fence(runtime, action, **kwargs):
            if kwargs.get("stop_reason") == "PAUSE":
                assert admission_closed.is_set()
            return append_event(runtime, action, **kwargs)

        monkeypatch.setattr(switch_cycle.SwitchCollectionCycle, "close_admission", observe_close)
        monkeypatch.setattr(ProductRuntimeAdmission, "append_resident_plan_event", verify_pause_fence)

    with _ground_requests(f.runtime, guard, owners=owners) as (app, request):
        try:
            started = request("POST", "/start", json=payload)
            assert started.status_code == 202, started.text
            assert reached.wait(10)
            assert [operation for operation, _ in guard.connections] == [first_operation]
            active = f.runtime.read_resident_plan_intent()

            def read_evidence():
                return switch_cycle.read_ground_switch_round_evidence(
                    f.runtime, launch_id=active.launch_id, cycle_id=active.switch_cycle_id, round_number=1,
                )

            before_stop = read_evidence()
            assert len(before_stop) == 1 + second_admitted
            assert before_stop[0][1].outcome == "OBSERVED" and before_stop[0][1].raw_receipt_sha256
            if second_admitted:
                assert before_stop[1][1].state == "ADMITTED"

            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.sendto(b"<34>Dec 22 12:00:00 switch-admission-boundary", (config.address, config.port))
            _wait(lambda: request("GET", "/api/v2/integer/syslog/status").json(),
                  lambda body: body["traffic"]["UDP"]["raw_confirmed_records"] == 1)

            def pause_plan():
                plan = request("GET", "/plan").json()
                return request("POST", "/plan/pause", json={
                    "expected_revision": plan["revision"], "action_token": plan["management"]["action_token"],
                })

            if pause:
                stopped = pause_plan()
                assert stopped.status_code == 202 and stopped.json()["management"]["state"] == "PAUSE_PENDING", stopped.text
            else:
                run_id = active.switch_syslog_run_id
                stopped = request("POST", f"/syslog-runs/{run_id}/stop", params={"session_id": str(run_id)})
                assert stopped.status_code == 200 and stopped.json()["archive_confirmed"], stopped.text
            assert [operation for operation, _ in guard.connections] == [first_operation]
            assert read_evidence() == before_stop

            release.set()
            cycle = _wait(lambda: request("GET", "/status").json()["cycle"], lambda body: not body["active"])
            assert cycle["rounds_completed"] == 0
            expected_operations = [first_operation, second_operation] if second_admitted else [first_operation]
            assert [operation for operation, _ in guard.connections] == expected_operations
            if pause:
                paused = _wait(pause_plan, lambda response: response.status_code == 200)
                assert paused.json()["management"]["state"] == "PAUSED"
            else:
                _wait(lambda: request("POST", "/cycle/stop", json={"generation": cycle["generation"]}),
                      lambda response: response.status_code == 200)
        finally:
            release.set()
            _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    after_stop = read_evidence()
    assert [origin for origin, _ in after_stop] == [origin for origin, _ in before_stop]
    assert all(item.outcome == "OBSERVED" and item.raw_receipt_sha256 for _, item in after_stop)
    assert guard.connections == [(origin.admission.operation, origin.admission.session_id) for origin, _ in before_stop]
    assert [(item.task_id, item.session_id) for _, item in after_stop] == [
        (origin.admission.task_id, origin.admission.session_id) for origin, _ in before_stop
    ]
    with closing(f.site._open("tasks")) as db:
        assert db.execute("SELECT COUNT(*) FROM collection_admissions WHERE operation=?", (second_operation,)).fetchone() == (
            int(second_admitted),
        )
    raw_directory = f.site.directory / "raw" / second_operation.lower()
    assert len(list(raw_directory.glob("session-*"))) == int(second_admitted)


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


@pytest.mark.parametrize(("fixture", "interrupted_count", "gap"), [
    ("saved_switch_runtime", 1, None),
    ("saved_switch_ac_runtime", 2, None),
    ("saved_switch_ac_runtime", 2, "close_proof"),
    ("saved_switch_runtime", 1, "unsealed"),
    ("saved_switch_ac_runtime", 1, "ac_batch"),
])
def test_cold_switch_recovers_unactivated_claims(request, cold_switch_launch, monkeypatch, fixture, interrupted_count, gap):
    f, guard, owners, payload, _, *ac = request.getfixturevalue(fixture)
    old = _close_observed_switch_launch(f, guard, owners, payload)
    old_origin, = _origin_progress(f.site)
    old_evidence = switch_cycle.read_ground_switch_round_evidence(
        f.runtime, launch_id=old.launch_id, cycle_id=old.switch_cycle_id, round_number=1,
    )
    old_ac = _switch_ac_origins(f.site) if ac else None
    append = ProductRuntimeAdmission.append_resident_plan_event

    def interrupt_activation(runtime, action, **kwargs):
        if action == "ACTIVE":
            raise OSError("synthetic exit after the recovery claim is durable")
        return append(runtime, action, **kwargs)

    predecessor = f.runtime
    claims = []
    with monkeypatch.context() as patches:
        patches.setattr(ProductRuntimeAdmission, "append_resident_plan_event", interrupt_activation)
        for launch_id in ("c" * 32, "d" * 32)[:interrupted_count]:
            cold, cold_owners = cold_switch_launch(predecessor=predecessor, launch_id=launch_id)
            if ac:
                cold_owners |= ac[0](cold)
            with _ground_requests(cold, guard, owners=cold_owners) as (app, call):
                assert call("GET", "/status").json()["cycle"]["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED"
                claim = cold.read_resident_plan_intent()
                assert claim.action == "RECOVERY_CLAIM" and claim.launch_id == launch_id
                assert claim.previous_sha256 == (claims[-1] if claims else old).record_sha256
                _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")
            assert len(guard.connections) == 2
            assert not ac or len(ac[1]) == 2
            claims.append(claim)
            predecessor = cold

    recovered, recovered_owners = cold_switch_launch(predecessor=predecessor, launch_id="e" * 32)
    if ac:
        recovered_owners |= ac[0](recovered)
    if gap == "close_proof":
        directory = recovered._selection.location.directory
        (directory / f"product-native-launch-{claims[0].launch_id}-consumed.proof").unlink()
    with closing(f.site._open("tasks", writable=True)) as db, db:
        if gap == "unsealed":
            db.execute("UPDATE ground_switch_cycle_origins SET closed_at_ns=NULL WHERE launch_id=?", (claims[-1].launch_id,))
        if gap == "ac_batch":
            db.execute("INSERT INTO ground_switch_ac_round_batches VALUES(?,?,?,?,?)",
                       (claims[-1].launch_id, claims[-1].switch_cycle_id, 1, claims[-1].record_sha256, "8" * 32))
    before = _origin_progress(f.site)
    before_ac = _switch_ac_origins(f.site) if ac else None
    with _ground_requests(recovered, guard, owners=recovered_owners) as (app, call):
        if gap:
            assert call("GET", "/status").json()["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
            assert call("POST", "/start", json=payload).status_code == 409
            assert recovered.read_resident_plan_intent() == claims[-1]
            assert _origin_progress(f.site) == before
            assert not ac or _switch_ac_origins(f.site) == before_ac
            assert len(guard.connections) == 2 and (not ac or len(ac[1]) == 2)
        else:
            status = _wait(lambda: call("GET", "/status").json(), lambda body: body["cycle"]["rounds_completed"] == 1)
            current = recovered.read_resident_plan_intent()
            assert (current.action, current.launch_id, current.plan, current.source_id, current.generation_id) == (
                "ACTIVE", recovered.launch_id, old.plan, old.source_id, old.generation_id,
            )
            assert current.switch_cycle_id not in {old.switch_cycle_id, *(claim.switch_cycle_id for claim in claims)}
            assert len(guard.connections) == 4 and (not ac or len(ac[1]) == 4)
            _wait(lambda: call("POST", "/cycle/stop", json={"generation": status["cycle"]["generation"]}),
                  lambda response: response.status_code == 200)
            assert recovered.read_resident_plan_intent() is None
        _wait(app.state.probe_owned_shutdown, lambda result: result == "closed")

    assert old_origin in _origin_progress(f.site)
    assert switch_cycle.read_ground_switch_round_evidence(
        recovered, launch_id=old.launch_id, cycle_id=old.switch_cycle_id, round_number=1,
    ) == old_evidence
    if ac:
        assert tuple(rows[:len(old_rows)] for rows, old_rows in zip(_switch_ac_origins(f.site), old_ac, strict=True)) == old_ac


@pytest.mark.parametrize(("gap", "reason"), [
    (None, None), ("writer", "exact retired recovery claims"), ("probe", "overlaps a probe admission"),
    ("switch", "already owns a round"),
])
def test_interrupted_switch_probe_claims_require_exact_empty_cycles(saved_switch_runtime, cold_switch_launch, monkeypatch,
                                                             gap, reason):
    f, guard, owners, payload, plan = saved_switch_runtime
    original = _close_observed_switch_launch(f, guard, owners, payload)
    old_progress = _origin_progress(f.site)
    old_tasks = switch_cycle.read_ground_switch_round_evidence(
        f.runtime, launch_id=original.launch_id, cycle_id=original.switch_cycle_id, round_number=1,
    )
    cold, _ = cold_switch_launch(retired_close=False, launch_id="e" * 32)
    launch_ids = ("c" * 32, "d" * 32)
    proved = {original.launch_id, *launch_ids}
    if gap == "writer":
        proved.remove(launch_ids[0])
    monkeypatch.setattr(cold, "is_recovered_writer", proved.__contains__)
    confirmed = []

    def verify_heartbeat(runtime, site, root, control, owner, *, admitted_from_ns):
        confirmed.append((runtime.launch_id, site.site_id, owner["launch_id"], admitted_from_ns))

    monkeypatch.setattr(heartbeat_recovery, "require_retired_resident_heartbeat_terminal", verify_heartbeat)
    endpoint = plan["switch_targets"][0]
    selected = {key: endpoint[key] for key in ("device_id", "address_id")}
    probe_plan = plan | {"heartbeat": [selected]}
    records = [row | {"plan": probe_plan, "plan_digest": plan_digest(probe_plan)} for row in _events(f.runtime)]

    with cold.hold_site() as (site, root, held):
        for launch_id, cycle_id in zip(launch_ids, ("3" * 32, "4" * 32), strict=True):
            origin = create_ground_switch_cycle_origin(
                site, launch_id=launch_id, cycle_id=cycle_id, targets=plan["switch_targets"],
                source_id=original.source_id, generation_id=original.generation_id,
            )
            records.append(records[-1] | {"action": "RECOVERY_CLAIM", "launch_id": launch_id, "switch_cycle_id": cycle_id,
                                         "created_at_ns": origin.created_at_ns})
        if gap == "probe":
            admit_running_native_heartbeat_window(
                site, slot_count=1, source_id=original.source_id, generation_id=original.generation_id,
                role=endpoint["role"], **selected,
            )
        elif gap == "switch":
            start_ground_switch_round(site, origin)

        def verify_claims():
            _require_retired_switch_probe_plan(cold, site, root, held, None, records, len(records) - 1)

        if reason is not None:
            with pytest.raises(PermissionError, match=reason):
                verify_claims()
        else:
            verify_claims()
            closed = _origin_progress(site)
            verify_claims()
            assert _origin_progress(site) == closed

    progress = _origin_progress(f.site)
    assert all(row in progress for row in old_progress)
    claims = [row for row in progress if row[0] in launch_ids]
    assert len(claims) == 2
    if reason is None:
        assert all(row[2:4] == (0, 0) and row[4] is not None for row in claims)
        assert confirmed == [(cold.launch_id, f.site.site_id, original.launch_id, records[0]["created_at_ns"])] * 2
    else:
        assert all(row[4] is None for row in claims)
        assert len(confirmed) == int(gap == "switch")
    assert switch_cycle.read_ground_switch_round_evidence(
        cold, launch_id=original.launch_id, cycle_id=original.switch_cycle_id, round_number=1,
    ) == old_tasks


@pytest.mark.parametrize("gap", [None, "mr_round", "earlier_close"])
def test_cold_switch_and_mr_recover_only_empty_interrupted_claims(
    switch_mr_runtime, cold_switch_launch, monkeypatch, gap,
):
    from netconsole.backend.v2_unattended_plan import parse_saved_unattended_plan
    from netconsole.repositories.v2_online_mr_sessions import (
        admit_online_mr_round, finish_online_mr_pre_dispatch_failure,
        read_online_mr_resident_cycle, read_online_mr_session,
    )

    f, guard, owners, payload, with_mr, mr, address, mr_commands = switch_mr_runtime
    saved = payload | {
        "switch_targets": [row | {"role": "BACKUP", "address": "192.0.2.69"} for row in payload["switch_targets"]],
        "mr_mesh_targets": [{"device_id": str(mr), "address_id": str(address)}],
    }
    stored = {key: value for key, value in saved.items() if key != "syslog_revision"}
    save_unattended_plan(f.site, parse_saved_unattended_plan(stored).repository_payload(f.site.site_id), None)
    active = _close_observed_switch_launch(f, guard, with_mr(f.runtime, owners), saved)
    initial_raw = {path: path.read_bytes() for path in (f.site.directory / "raw").rglob("*.raw")}
    assert len(initial_raw) == 3 and len(mr_commands) == 1 and len(guard.connections) == 2
    original_append = ProductRuntimeAdmission.append_resident_plan_event

    def read_member(site, claim):
        member, = read_online_mr_resident_cycle(
            site, launch_id=claim.launch_id, cycle_id=claim.mr_cycle["cycle_id"],
            target_ids=((mr, address),), period_seconds=saved["period_seconds"],
        )
        assert (member.device_id, member.address_id, member.role, member.address) == (mr, address, "BACKUP", "192.0.2.81")
        return member

    def fail_activation(runtime, action, **kwargs):
        if action != "ACTIVE":
            return original_append(runtime, action, **kwargs)
        claim = kwargs["prior"]
        with runtime.hold_site() as (site, _, __):
            member = read_member(site, claim)
            assert member.state == "RUNNING"
            if gap == "mr_round":
                task = admit_online_mr_round(
                    site, member, launch_id=claim.launch_id, source_id=claim.source_id, generation_id=claim.generation_id,
                )
                finish_online_mr_pre_dispatch_failure(site, member, task, launch_id=claim.launch_id, error_code="FIXTURE")
        raise OSError("synthetic interrupted activation after MR session admission")

    predecessor, claims = f.runtime, []
    with monkeypatch.context() as patches:
        patches.setattr(ProductRuntimeAdmission, "append_resident_plan_event", fail_activation)
        for launch_id in (("c" * 32,) if gap == "mr_round" else ("c" * 32, "d" * 32)):
            cold, cold_owners = cold_switch_launch(predecessor=predecessor, launch_id=launch_id)
            with _ground_requests(cold, guard, owners=with_mr(cold, cold_owners)) as (app, call):
                status = _wait(lambda: call("GET", "/status").json()["cycle"], lambda cycle: cycle["state"] == "FAILED")
                assert status["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED"
                claim = cold.read_resident_plan_intent()
                assert claim.action == "RECOVERY_CLAIM" and claim.launch_id == launch_id
                assert claim.previous_sha256 == (claims[-1] if claims else active).record_sha256
                _wait(app.state.probe_owned_shutdown, lambda value: value == "closed")
            with cold.hold_site() as (site, _, __):
                member = read_member(site, claim)
                assert member.state == "STOPPED" and member.closed_at_ns is not None
                _, rounds, _ = read_online_mr_session(site, member.online_session_id)
                assert len(rounds) == int(gap == "mr_round")
            assert len(mr_commands) == 1 and len(guard.connections) == 2
            claims.append(claim)
            predecessor = cold

    successor, successor_owners = cold_switch_launch(predecessor=predecessor, launch_id="e" * 32)
    if gap == "earlier_close":
        control = successor._selection.location.directory
        (control / f"product-native-launch-{claims[0].launch_id}-closed.proof").unlink()
    before = _events(successor)
    with _ground_requests(successor, guard, owners=with_mr(successor, successor_owners)) as (app, call):
        if gap:
            assert call("GET", "/status").json()["cycle"]["fault"] == "RESIDENT_SWITCH_RECOVERY_BLOCKED"
            assert call("POST", "/start", json=saved).status_code == 409
            assert successor.read_resident_plan_intent() == claims[-1] and _events(successor) == before
            assert len(mr_commands) == 1 and len(guard.connections) == 2
        else:
            cycle = _wait(lambda: call("GET", "/status").json()["cycle"],
                          lambda value: value["rounds_completed"] == 1 or value["state"] == "FAILED")
            assert cycle["rounds_completed"] == 1, cycle
            current = successor.read_resident_plan_intent()
            assert current.action == "ACTIVE" and current.launch_id == successor.launch_id
            assert current.mr_cycle["targets"] == active.mr_cycle["targets"]
            assert current.mr_cycle["cycle_id"] not in {row.mr_cycle["cycle_id"] for row in [active, *claims]}
            assert len(set(mr_commands)) == len(mr_commands) == 2 and len(guard.connections) == 4
            assert [event["action"] for event in _events(successor)[len(before):]] == ["RECOVERY_CLAIM", "ACTIVE"]
            _wait(lambda: call("POST", "/cycle/stop", json={"generation": cycle["generation"]}),
                  lambda result: result.status_code == 200)
        _wait(app.state.probe_owned_shutdown, lambda value: value == "closed")
    assert {path: path.read_bytes() for path in initial_raw} == initial_raw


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


@pytest.mark.parametrize("publication", ["already-active", "after-first-read"])
def test_global_stop_signals_original_site_owners_on_pending_journal(publication):
    """Use production closures with only in-memory journal and owner ports."""
    path = Path(catalog.__file__)
    _exercise_global_stop_closures(path.read_text(encoding="utf-8"), str(path), publication)


@pytest.mark.parametrize("publication", ["already-active", "after-first-read", "ordinary-quit"])
def test_product_quit_respects_explicit_stop_fence(publication):
    path = Path(catalog.__file__)
    _exercise_global_stop_closures(path.read_text(encoding="utf-8"), str(path), publication, quit_after=True)


def _exercise_global_stop_closures(source, filename, publication, *, quit_after=False):
    tree = ast.parse(source, filename)
    names = ("signal_shutdowns", "request_shutdown", "request_resident_stop_locked", "stop_unattended_and_revoke")
    if quit_after:
        names += ("product_probe_shutdown", "probe_shutdown", "stop_for_product_quit")
    names += ("_drain_unattended_and_revoke_locked",)
    functions = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in names:
            assert node.name not in functions
            functions[node.name] = dedent(ast.get_source_segment(source, node, padded=True))
    setup = """def fixture(runtime, notify):
    resident_cycle_launch_id = runtime.launch_id if runtime.active is not None else None
    resident_stop_pending = resident_uncertain_prior = resident_recovery_fault = None
    resident_stop_retry = False
    explicit_resident_stop = False
    runtime_admission = runtime
    shutdown_lock = Lock()
    quick_ping_scope_lock = Lock()
    quick_ping_stopping, syslog_stopping = Event(), Event()
    app = SimpleNamespace(state=SimpleNamespace(local_mesh_shutdown_drained=lambda: True))
    runtime_terminal = vehicle_quality_exports = None
    local_host_diagnostic = local_tcp_diagnostic = SimpleNamespace(shutdown_drained=True)
    quick_ping_application = SimpleNamespace(request_stop=lambda: notify('quick-ping'))
    heartbeat_owner = SimpleNamespace(request_shutdown=lambda: notify('heartbeat'))
    syslog_application = ProductRuntimeSyslog(lambda: notify('syslog'))
    collection_scheduler = SimpleNamespace(shutdown=lambda *, wait: notify(('scheduler', wait)))
    runtime_quick_ping_batch = runtime_heartbeat_batch = None
    fit_ap_optical_owner = switch_lldp_owner = switch_port_owner = None
    ac_resource_owner = mr_mesh_owner = ac_mesh_owner = None
    runtime_finite = {}

    def _probe_shutdown_locked():
        nonlocal resident_cycle_launch_id
        request_shutdown()
        if runtime.active is None:
            runtime.active = runtime.original
            resident_cycle_launch_id = runtime.launch_id
        return 'closed'

    def confirm_resident_revoke_locked():
        assert resident_stop_pending is runtime.active
        runtime.revoked = True
        return True

    def signal_local_product_shutdowns():
        return []

    def drain_confirmed(probe):
        return probe() is True
"""
    body = setup + "\n".join(indent(functions[name], "    ") for name in names if name in functions)
    body += "\n    return stop_unattended_and_revoke, quick_ping_stopping, syslog_stopping, "
    body += ("product_probe_shutdown" if quit_after else "None") + "\n"

    class ProductRuntimeSyslog:
        def __init__(self, stop):
            self.request_shutdown = stop

    class Journal:
        launch_id = "exact launch"

        def __init__(self):
            self.original = SimpleNamespace(
                launch_id=self.launch_id, action="ACTIVE", plan={}, syslog_revision="original",
                source_id=1, generation_id=2,
            )
            self.active = None if publication == "after-first-read" else self.original
            self.attempts = []
            self.fail_writes = True
            self.revoked = False

        def read_resident_plan_intent(self):
            return self.active

        def append_resident_plan_event(self, action, *, prior, **_):
            assert action == "STOP_REQUESTED" and prior is self.original
            self.attempts.append(prior)
            if self.fail_writes:
                raise OSError("fixture journal cannot write stop")
            self.active = replace_record(prior, action)
            return self.active

    def replace_record(prior, action):
        return SimpleNamespace(**(vars(prior) | {"action": action}))

    env = dict(Lock=Lock, Event=Event, sqlite3=sqlite3, SimpleNamespace=SimpleNamespace,
               IntegerSyslogDesktopRuntime=object, ProductRuntimeSyslog=ProductRuntimeSyslog,
               _RESIDENT_JOURNAL_READ_UNCONFIRMED="RESIDENT_JOURNAL_READ_UNCONFIRMED")
    exec(compile(body, filename, "exec"), env)  # real closures; no Catalog, sockets or databases opened
    primary, unrelated = Journal(), Journal()
    events, unrelated_events = [], []
    stop, ping_fence, syslog_fence, product_quit = env["fixture"](primary, events.append)
    _, other_ping_fence, other_syslog_fence, _ = env["fixture"](unrelated, unrelated_events.append)
    if publication == "ordinary-quit":
        assert product_quit() == "closed"
        assert primary.active is primary.original and not primary.attempts and not primary.revoked
        return
    assert stop() == "pending"
    assert ping_fence.is_set() and syslog_fence.is_set(), "first failed journal must signal live owners"
    assert set(events) == {"quick-ping", "heartbeat", "syslog", ("scheduler", False)}
    assert primary.active is primary.original and not primary.revoked
    assert not unrelated_events and not other_ping_fence.is_set() and not other_syslog_fence.is_set()
    if quit_after:
        assert product_quit() == "pending", "Product quit lost the explicit stop fence"
        assert primary.active is primary.original and not primary.revoked
    primary.fail_writes = False
    assert (product_quit if quit_after else stop)() == "closed"
    assert primary.attempts == [primary.original] * (3 if quit_after else 2) and primary.revoked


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

    def read_while_starting(runtime, **kwargs):
        current = read(runtime, **kwargs)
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
