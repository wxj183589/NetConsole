from contextlib import contextmanager

import pytest

from netconsole.backend.v2_product_runtime_resident_plan import (
    ResidentPlanIntent,
    _canonical,
    _parse_event,
    _verify_transitions,
)
from netconsole.core.v2_unattended_plan_contract import plan_digest

pytest_plugins = ("test_v2_product_runtime_heartbeat",)

_METADATA = {
    "kind": "netconsole-v2-resident-unattended-plan",
    "schema": 1,
    "site_id": "7",
    "root_volume_id": "a" * 16,
    "root_file_id": "b" * 32,
    "static_file_id": "c" * 32,
    "site_schema": 1,
    "source_schema": 1,
}
_PLAN = {
    "site_id": 7,
    "syslog_enabled": False,
    "period_seconds": 60,
    "quick_ping": [{"device_id": 10, "address_id": 11}],
    "heartbeat": [],
    "mr_mesh_link": [],
}
_SOURCE_ID = 21
_GENERATION_ID = 22
_LAUNCH_ID = "d" * 32


def _event(action, sequence, previous_sha256, *, launch_id=_LAUNCH_ID, plan=_PLAN):
    return {
        **_METADATA,
        "source_id": _SOURCE_ID,
        "generation_id": _GENERATION_ID,
        "plan": plan,
        "plan_digest": plan_digest(plan),
        "syslog_revision": "8" * 64 if plan["syslog_enabled"] else None,
        "sequence": sequence,
        "previous_sha256": previous_sha256,
        "action": action,
        "launch_id": launch_id,
        "created_at_ns": sequence,
    }


def test_resident_plan_event_requires_exact_json_types_and_scope():
    event = _event("START_PENDING", 1, "0" * 64)
    parsed = _parse_event(_canonical(event), _METADATA, sequence=1, previous_sha256="0" * 64)
    assert parsed == event

    for mutation in (
        {"schema": True},
        {"sequence": True},
        {"site_schema": True},
        {"source_id": True},
        {"plan_digest": 4},
        {"plan_generation": True},
        {"plan_generation": 0},
        {"plan_generation": "2"},
        {"stop_reason": "PAUSE"},
    ):
        with pytest.raises((ValueError, TypeError)):
            _parse_event(_canonical(event | mutation), _METADATA, sequence=1, previous_sha256="0" * 64)


def test_largest_ac_resident_selection_fits_the_journal_limit():
    from netconsole.backend.v2_product_runtime_resident_plan import _LIMIT

    limit = (1 << 63) - 1
    targets = [{"device_id": limit - index, "address_id": limit - index - 64} for index in range(64)]
    plan = _PLAN | {
        "quick_ping": targets,
        "heartbeat": targets,
        "mr_mesh_link": targets[:2],
        "syslog_enabled": True,
        "ac_fit_ap_resources": [row | {"role": "PRIMARY", "address": "2001:1234:5678:90ab:cdef:ffff:ffff:ffff"}
                                for row in targets],
    }
    event = _event("START_PENDING", 1, "0" * 64, plan=plan)
    encoded = _canonical(event)
    assert 16 * 1024 < len(encoded) <= _LIMIT
    assert _parse_event(encoded, _METADATA, sequence=1, previous_sha256="0" * 64) == event


def test_resident_mr_radio_journal_requires_original_cycle_and_new_recovery_identity():
    plan = _PLAN | {"quick_ping": [], "mr_radio_statistics": [{
        "device_id": 10, "address_id": 11, "role": "BACKUP", "address": "192.0.2.2", "radio": 2,
    }]}
    pending = _event("START_PENDING", 1, "0" * 64, plan=plan)
    fields = {"mr_radio_cycle_id": "b" * 32}
    for wrong in (pending, pending | {"mr_radio_cycle_id": True}, _event("START_PENDING", 1, "0" * 64) | fields):
        with pytest.raises(ValueError, match="dedicated-source cycle"):
            _parse_event(_canonical(wrong), _METADATA, sequence=1, previous_sha256="0" * 64)
    pending |= fields
    assert _parse_event(_canonical(pending), _METADATA, sequence=1, previous_sha256="0" * 64) == pending
    active = _event("ACTIVE", 2, "1" * 64, plan=plan) | fields
    recovery = _event("RECOVERY_CLAIM", 3, "2" * 64, launch_id="f" * 32, plan=plan)
    with pytest.raises(PermissionError, match="requires a new cycle"):
        _verify_transitions([pending, active, recovery | fields])
    with pytest.raises(PermissionError, match="changed during its lifecycle"):
        _verify_transitions([pending, active | {"mr_radio_cycle_id": "c" * 32}])
    _verify_transitions([pending, active, recovery | {"mr_radio_cycle_id": "c" * 32}])


@pytest.mark.parametrize("with_syslog", [False, True])
def test_resident_switch_intent_requires_exact_recovery_cycle(with_syslog):
    plan = _PLAN | {"syslog_enabled": with_syslog, "switch_targets": [{
        "operation": "SWITCH_LLDP", "device_id": 12, "address_id": 13, "role": "BACKUP", "address": "192.0.2.2",
    }]}
    cycle = "b" * 32
    pending = _event("START_PENDING", 1, "0" * 64, plan=plan)
    for malformed in (pending, pending | {"switch_cycle_id": True}, pending | {"switch_cycle_id": "other"},
                      _event("START_PENDING", 1, "0" * 64) | {"switch_cycle_id": cycle}):
        with pytest.raises(ValueError, match="exact native switch cycle"):
            _parse_event(_canonical(malformed), _METADATA, sequence=1, previous_sha256="0" * 64)
    pending["switch_cycle_id"] = cycle
    assert _parse_event(_canonical(pending), _METADATA, sequence=1, previous_sha256="0" * 64) == pending
    active = _event("ACTIVE", 2, "1" * 64, plan=plan) | {"switch_cycle_id": cycle}
    request = _event("STOP_REQUESTED", 3, "2" * 64, plan=plan) | {"switch_cycle_id": cycle}
    revoked = _event("REVOKED", 4, "3" * 64, plan=plan) | {"switch_cycle_id": cycle}
    _verify_transitions([pending, active, request, revoked])
    with pytest.raises(PermissionError, match="native|switch cycle changed"):
        _verify_transitions([pending, active, request, revoked | {"switch_cycle_id": "f" * 32}])
    claim = _event("RECOVERY_CLAIM", 3, "2" * 64, launch_id="f" * 32, plan=plan) | {"switch_cycle_id": "e" * 32}
    intent = ResidentPlanIntent("ACTIVE", 2, plan, plan_digest(plan), active["syslog_revision"],
                                _SOURCE_ID, _GENERATION_ID, _LAUNCH_ID, "2" * 64, switch_cycle_id=cycle)
    assert not intent.can_recover_in(_LAUNCH_ID)
    if with_syslog:
        with pytest.raises(PermissionError, match="recoverable prior owner"):
            _verify_transitions([pending, active, claim])
        assert not intent.can_recover_in("f" * 32)
    else:
        resumed = _event("ACTIVE", 4, "3" * 64, launch_id=claim["launch_id"], plan=plan) | {
            "switch_cycle_id": claim["switch_cycle_id"],
        }
        _verify_transitions([pending, active, claim, resumed])
        assert intent.can_recover_in("f" * 32)
        with pytest.raises(PermissionError, match="new switch cycle"):
            _verify_transitions([pending, active, claim | {"switch_cycle_id": cycle}])
        with pytest.raises(PermissionError, match="recoverable prior owner"):
            _verify_transitions([pending, claim | {"sequence": 2, "previous_sha256": "1" * 64}])
        retry = _event("RECOVERY_CLAIM", 4, "3" * 64, launch_id="7" * 32, plan=plan) | {
            "switch_cycle_id": "6" * 32,
        }
        _verify_transitions([pending, active, claim, retry])
        with pytest.raises(PermissionError, match="new switch cycle"):
            _verify_transitions([pending, active, claim, retry | {"switch_cycle_id": claim["switch_cycle_id"]}])


def test_resident_plan_transition_requires_drain_gated_revocation():
    pending = _event("START_PENDING", 1, "0" * 64)
    active = _event("ACTIVE", 2, "1" * 64)
    claim = _event("RECOVERY_CLAIM", 3, "2" * 64, launch_id="e" * 32)
    resumed = _event("ACTIVE", 4, "3" * 64, launch_id="e" * 32)
    stop = _event("STOP_REQUESTED", 5, "4" * 64, launch_id="e" * 32)
    revoked = _event("REVOKED", 6, "5" * 64, launch_id="e" * 32)
    _verify_transitions([pending, active, claim, resumed, stop, revoked])

    with pytest.raises(PermissionError, match="overlaps"):
        _verify_transitions([pending, _event("START_PENDING", 2, "1" * 64)])
    with pytest.raises(PermissionError, match="revocation"):
        _verify_transitions([pending, active, _event("REVOKED", 3, "2" * 64)])
    with pytest.raises(PermissionError, match="recovery claim"):
        _verify_transitions([pending, _event("RECOVERY_CLAIM", 2, "1" * 64, launch_id="f" * 32)
                             | {"source_id": _SOURCE_ID + 1}])
    with pytest.raises(PermissionError, match="revocation"):
        _verify_transitions([pending, active, _event("REVOKED", 3, "2" * 64)])
    with pytest.raises(PermissionError, match="overlaps"):
        _verify_transitions([pending, active, claim, resumed, stop, _event("START_PENDING", 6, "5" * 64)])


def test_resident_pause_preserves_reason_and_plan_generation():
    pending = _event("START_PENDING", 1, "0" * 64)
    active = _event("ACTIVE", 2, "1" * 64)
    pause = _event("STOP_REQUESTED", 3, "2" * 64) | {"stop_reason": "PAUSE"}
    paused = _event("REVOKED", 4, "3" * 64) | {"stop_reason": "PAUSE"}
    recreated = _event("START_PENDING", 5, "4" * 64) | {"plan_generation": 2}
    activated = _event("ACTIVE", 6, "5" * 64) | {"plan_generation": 2}
    _verify_transitions([pending, active, pause, paused, recreated, activated])
    with pytest.raises(PermissionError, match="revocation"):
        _verify_transitions([pending, active, pause, _event("REVOKED", 4, "3" * 64)])
    with pytest.raises(PermissionError, match="activation"):
        _verify_transitions([pending, active, pause, paused, recreated, _event("ACTIVE", 6, "5" * 64)])


@pytest.mark.parametrize("selection", ["heartbeat", "quick_ping", "mixed", "mixed_syslog", "syslog_only"])
def test_only_exact_recovery_claim_can_be_reclaimed(selection):
    plan = _PLAN | {
        "quick_ping": [] if selection in {"heartbeat", "syslog_only"} else _PLAN["quick_ping"],
        "heartbeat": [] if selection in {"quick_ping", "syslog_only"} else [{"device_id": 30, "address_id": 31}],
        "syslog_enabled": selection in {"mixed_syslog", "syslog_only"},
        "period_seconds": None if selection == "syslog_only" else _PLAN["period_seconds"],
    }
    pending = _event("START_PENDING", 1, "0" * 64, plan=plan)
    active = _event("ACTIVE", 2, "1" * 64, plan=plan)
    first_claim = _event("RECOVERY_CLAIM", 3, "2" * 64, launch_id="e" * 32, plan=plan)
    second_claim = _event("RECOVERY_CLAIM", 4, "3" * 64, launch_id="f" * 32, plan=plan)
    resumed = _event("ACTIVE", 5, "4" * 64, launch_id="f" * 32, plan=plan)
    _verify_transitions([pending, active, first_claim, second_claim, resumed])
    for mutation in ({"launch_id": first_claim["launch_id"]}, {"source_id": _SOURCE_ID + 1},
                     {"generation_id": _GENERATION_ID + 1}, {"plan": plan | {"period_seconds": 120}}):
        with pytest.raises(PermissionError, match="recoverable prior owner"):
            _verify_transitions([pending, active, first_claim, second_claim | mutation])
    with pytest.raises(PermissionError, match="exact pending admission"):
        _verify_transitions([pending, active, first_claim, second_claim, resumed | {"launch_id": first_claim["launch_id"]}])


@pytest.mark.parametrize("selection", [
    {"syslog_enabled": True, "ac_fit_ap_resources": [
        {"device_id": 30, "address_id": 31, "address": "192.0.2.1", "role": "PRIMARY"},
    ]},
    {"syslog_enabled": True, "mr_mesh_link": [{"device_id": 30, "address_id": 31}]},
    {"mr_mesh_link": [{"device_id": 30, "address_id": 31}]},
], ids=["syslog-ac", "syslog-mr", "unbound-mr"])
def test_recovery_claim_cannot_be_reclaimed_for_unsupported_owner_selection(selection):
    plan = _PLAN | selection
    pending = _event("START_PENDING", 1, "0" * 64, plan=plan)
    active = _event("ACTIVE", 2, "1" * 64, plan=plan)
    claim = _event("RECOVERY_CLAIM", 3, "2" * 64, launch_id="e" * 32, plan=plan)
    retry = _event("RECOVERY_CLAIM", 4, "3" * 64, launch_id="f" * 32, plan=plan)
    with pytest.raises(PermissionError, match="recoverable prior owner"):
        _verify_transitions([pending, active, claim, retry])


def test_mr_journal_preserves_ordered_endpoints_and_gives_each_launch_its_own_cycle():
    targets = [{"device_id": 30, "address_id": 31}, {"device_id": 20, "address_id": 21}]
    plan = _PLAN | {"mr_mesh_link": targets}
    endpoints = [targets[0] | {"role": "BACKUP", "address": "192.0.2.30"},
                 targets[1] | {"role": "PRIMARY", "address": "192.0.2.20"}]
    binding = {"cycle_id": "a" * 32, "targets": endpoints}
    pending = _event("START_PENDING", 1, "0" * 64, plan=plan) | {"mr_cycle": binding}
    original = _event("ACTIVE", 2, "1" * 64, plan=plan)
    active = original | {"mr_cycle": binding}
    claim = _event("RECOVERY_CLAIM", 3, "2" * 64, launch_id="e" * 32, plan=plan)
    next_binding = binding | {"cycle_id": "b" * 32}
    _verify_transitions([pending, active, claim | {"mr_cycle": next_binding}])
    assert _parse_event(_canonical(pending), _METADATA, sequence=1, previous_sha256="0" * 64) == pending
    assert _parse_event(_canonical(original), _METADATA, sequence=2, previous_sha256="1" * 64) == original
    old_intent = ResidentPlanIntent("ACTIVE", 2, plan, plan_digest(plan), None, _SOURCE_ID, _GENERATION_ID, _LAUNCH_ID, "2" * 64)
    assert not old_intent.can_recover_in("e" * 32)
    assert ResidentPlanIntent("ACTIVE", 2, plan, plan_digest(plan), None, _SOURCE_ID, _GENERATION_ID,
                              _LAUNCH_ID, "2" * 64, binding).can_recover_in("e" * 32)
    with pytest.raises(ValueError, match="endpoint differs"):
        wrong = pending | {"mr_cycle": binding | {"targets": list(reversed(endpoints))}}
        _parse_event(_canonical(wrong), _METADATA, sequence=1, previous_sha256="0" * 64)
    for wrong in (binding, next_binding | {"targets": [endpoints[0] | {"address": "192.0.2.100"}, endpoints[1]]}):
        with pytest.raises(PermissionError, match="recovery must retain endpoints"):
            _verify_transitions([pending, active, claim | {"mr_cycle": wrong}])
    with pytest.raises(PermissionError, match="cycle changed"):
        _verify_transitions([pending, active | {"mr_cycle": next_binding}])


@pytest.mark.parametrize(("target_count", "with_heartbeat", "abrupt", "connection_hold"), [
    (1, False, False, False), (2, False, False, False), (2, True, False, False),
    (1, False, True, False), (2, True, True, False), (1, False, False, "resume"),
    (1, False, False, "cancel"),
])
def test_saved_ground_mr_collects_only_after_activation_and_recovers_exact_original_cycle(
    monkeypatch, tmp_path, enrolled, target_count, with_heartbeat, abrupt, connection_hold,
):
    import json
    import sqlite3
    from collections import Counter
    from contextlib import closing
    from threading import Event, current_thread
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as heartbeat
    from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend import v2_product_mr_mesh_approval as approvals
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
    from netconsole.backend import v2_product_native_launch as native
    from netconsole.backend import v2_product_runtime_admission as admission_module
    from netconsole.backend import v2_product_runtime_heartbeat_recovery as heartbeat_recovery
    from netconsole.backend import v2_product_runtime_resident_plan as resident
    from netconsole.backend import v2_product_runtime_syslog_history as syslog_history
    from netconsole.backend import v2_product_ssh_credentials as local_ssh
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.core.v2_collection_resources import Pressure, ResourceAction, ResourceBudget, ResourceSample
    from netconsole.core.v2_collection_scheduler import CollectionScheduler
    from netconsole.repositories.v2_online_mr_sessions import read_online_mr_resident_cycle
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
    from netconsole.storage import v2_host_operator_approval as grants
    from test_v2_persistent_heartbeat import _STAMP
    from test_v2_persistent_mr_mesh_link import MR_MESH_COMMAND, _RESPONSE
    from test_v2_product_heartbeat_approval import _Child, _wait
    from test_v2_product_native_launch import launch_record, stage
    from test_v2_product_runtime_heartbeat import runtime_site_fixture

    runtime, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, writable_receipt=True)
    for module in (mesh, approvals, dispatch):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (resident, local_ssh, grants, syslog_history):
        monkeypatch.setattr(module, "_protected_profile", protected)
    for module in (native, resident, local_ssh, admission_module):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(mesh, "runtime_mode", lambda: mesh.RuntimeMode.DESKTOP)
    monkeypatch.setattr(local_ssh, "protect_windows_data", lambda data, entropy: data[::-1])
    monkeypatch.setattr(local_ssh, "unprotect_windows_data", lambda data, entropy: data[::-1])
    publish = dispatch._publish_approved_empty_pair
    monkeypatch.setattr(dispatch, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data),
    ))

    original_pin = resident._pin_raw_object

    def pin_event(control, path, held, **kwargs):
        handle, file_id = original_pin(control, path, held, **kwargs)
        return handle, "d" * 32 if path.name.startswith("unattended-resident-plan-") else file_id

    create_event = resident._create_file

    def fixture_create_event(control, path, held, forbidden):
        handle, _ = create_event(control, path, held, forbidden)
        return handle, "d" * 32

    monkeypatch.setattr(resident, "_pin_raw_object", pin_event)
    monkeypatch.setattr(resident, "_create_file", fixture_create_event)

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(leaf, runtime.enrollment.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", live_scope)
    calls = Counter()
    owner_runtime = None
    held, observed_hold, release_hold = Event(), Event(), Event()
    if connection_hold:
        submit = CollectionScheduler.submit
        pressure = CollectionScheduler.resource_pressure

        def submit_with_connection_hold(scheduler, job_id, *args, **kwargs):
            if job_id.startswith("MR_MESH_LINK:"):
                held.set()
            return submit(scheduler, job_id, *args, **kwargs)

        def connection_pressure(scheduler):
            if held.is_set() and not release_hold.is_set():
                if current_thread().name == "v2-mesh-observation-cycle":
                    observed_hold.set()
                return Pressure(ResourceAction.HOLD_NEW_CAPTURE, ("CONNECTION_LIMIT",))
            return pressure(scheduler)

        monkeypatch.setattr(CollectionScheduler, "submit", submit_with_connection_hold)
        monkeypatch.setattr(CollectionScheduler, "resource_pressure", connection_pressure)

    @contextmanager
    def open_session(slot, *, credential_provider, budget, sample, stop):
        assert credential_provider(slot).slot == slot
        active = owner_runtime.read_resident_plan_intent()
        assert active.action == "ACTIVE" and active.launch_id == owner_runtime.launch_id
        assert any(row["device_id"] == slot.target.device_id and row["address_id"] == slot.target.address_id
                   and row["address"] == slot.address for row in active.mr_cycle["targets"])

        def send_command(command, **kwargs):
            assert command == MR_MESH_COMMAND
            calls[slot.target.device_id] += 1
            return _RESPONSE.decode()

        yield SimpleNamespace(host=slot.address, send_command_timing=send_command)

    monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session", open_session)
    heartbeat_launches = []

    def fping(**kwargs):
        active = owner_runtime.read_resident_plan_intent()
        assert active.action == "ACTIVE" and active.launch_id == owner_runtime.launch_id
        heartbeat_launches.append(active.launch_id)
        kwargs["process_observer"](_Child())
        payload = {"resp": {"host": kwargs["target"], "seq": 1, "rtt": 4.25}}
        kwargs["persist_timed_output"](json.dumps(payload).encode(), _STAMP, kwargs["timeout_ms"])
        return iter(())

    monkeypatch.setattr(heartbeat, "run_fping_v5_json", fping)
    budget = ResourceBudget()

    def open_catalog(admission):
        nonlocal owner_runtime
        owner_runtime = admission
        owner = ProductRuntimeMeshCoordinator(admission, "MR_MESH_LINK", budget=budget,
                                              sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
        return catalog.open_v2_persistent_catalog(
            admission.enrollment, session_token="a" * 32, launch_id=admission.launch_id,
            live_static_enrollment=admission.live_static_enrollment, runtime_admission=admission,
            runtime_finite_owners={"MR_MESH_LINK": owner},
        )

    base = "/api/v2/integer"
    ground = base + "/unattended"
    headers = {"x-netconsole-session": "a" * 32}

    def scope(admission):
        return {"site_id": str(admission.enrollment.site_id), "launch_id": admission.launch_id}

    def cycle(client, admission):
        status = client.get(ground + "/status", params=scope(admission), headers=headers)
        assert status.status_code == 200, status.text
        return status.json()["cycle"]

    def sessions(admission, intent):
        with admission.hold_site() as (site, _, __):
            return read_online_mr_resident_cycle(
                site, launch_id=intent.launch_id, cycle_id=intent.mr_cycle["cycle_id"], period_seconds=3600,
                target_ids=tuple((row["device_id"], row["address_id"]) for row in intent.mr_cycle["targets"]),
            )

    def evidence():
        with (closing(sqlite3.connect(leaf / "tasks.sqlite3")) as tasks,
              closing(sqlite3.connect(leaf / "history.sqlite3")) as history):
            return (
                tasks.execute("SELECT * FROM mr_online_sessions ORDER BY online_session_id").fetchall(),
                tasks.execute("SELECT * FROM mr_online_session_rounds ORDER BY online_session_id, round_number").fetchall(),
                history.execute("SELECT * FROM collection_history_index WHERE operation='MR_MESH_LINK' ORDER BY task_id").fetchall(),
            )

    def observe_round(client, admission, total_mr_rounds):
        _wait(lambda: cycle(client, admission)["state"] == "FAILED" or (
            cycle(client, admission)["state"] == "WAITING" and sum(row[4] for row in evidence()[1]) == total_mr_rounds
        ))
        observed = cycle(client, admission)
        assert observed["rounds_completed"] == 1, observed
        return observed

    receipt = runtime.static_receipt
    ticket, _ = stage(control, launch_record(receipt) | {"launch_id": runtime.launch_id})
    assert native.consume_product_native_launch(runtime._selection, receipt) == runtime.launch_id
    with open_catalog(runtime) as app, TestClient(app) as client:
        params = scope(runtime)
        with closing(sqlite3.connect(leaf / "static.sqlite3")) as db:
            line, = db.execute("SELECT line_org_id FROM site_profile").fetchone()
        targets = []
        for index in range(target_count):
            created = client.post(base + "/catalog/devices", params={"site_id": params["site_id"]}, headers=headers, json={
                "name": f"Ground MR {index}", "kind": "mr", "org_id": str(line),
                "primary_address": f"192.0.2.{71 + index}", "backup_address": f"192.0.2.{81 + index}",
            })
            assert created.status_code == 200, created.text
            device_id = created.json()["device_id"]
            role = "BACKUP" if index == 0 else "PRIMARY"
            with closing(sqlite3.connect(leaf / "static.sqlite3")) as db:
                address_id, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=? AND role=?",
                                         (device_id, role)).fetchone()
            targets.insert(0, {"device_id": str(device_id), "address_id": str(address_id)})
        source_target = {"device_id": "11", "address_id": "22"}
        plan = {"quick_ping_targets": [], "heartbeat_targets": [source_target] if with_heartbeat else [], "mr_mesh_targets": targets,
                "syslog": False, "period_seconds": 3600}
        saved = client.put(ground + "/plan", params=params, headers=headers,
                           json={"plan": plan, "expected_revision": None, "syslog_revision": None})
        assert saved.status_code == 200, saved.text
        assert runtime.read_resident_plan_intent() is None and not calls
        assert cycle(client, runtime)["rounds_started"] == 0
        source = client.post(base + "/runtime/local-source", params=params, headers=headers,
                             json=source_target)
        assert source.status_code == 200, source.text
        assert client.post(ground + "/start", params=params, headers=headers,
                           json=plan | {"syslog_revision": None}).status_code == 403
        assert runtime.read_resident_plan_intent() is None and not calls
        for target in targets:
            local_ssh.ProductSshCredentialStore(runtime).save(int(target["device_id"]), int(target["address_id"]),
                                                               local_ssh.SshConfiguration(22, "fixture", "synthetic"))
        started = client.post(ground + "/start", params=params, headers=headers, json=plan | {"syslog_revision": None})
        assert started.status_code == 202, started.text
        held_round = None
        if connection_hold:
            try:
                assert observed_hold.wait(2)
                running = cycle(client, runtime)
                assert running["active"] and running["fault"] is None and not calls
                _, pending, history = evidence()
                assert len(pending) == 1 and not history and not pending[0][4]
                held_round = pending[0][:4]
                if connection_hold == "cancel":
                    task, session = held_round[2:4]
                    cancel = ground + f"/tasks/{task}/cancel"
                    exact = params | {"session_id": str(session), "operation": "MR_MESH_LINK"}
                    assert client.post(cancel, params=exact | {"session_id": str(session + 1)},
                                       headers=headers).status_code == 403
                    cancelled = client.post(cancel, params=exact, headers=headers)
                    assert cancelled.status_code in (200, 202), cancelled.text
                    _wait(lambda: not cycle(client, runtime)["active"])
                    cancelled = client.post(cancel, params=exact, headers=headers)
                    assert cancelled.status_code == 200, cancelled.text
                    reply = cancelled.json()
                    assert (int(reply["task_id"]), int(reply["session_id"]), reply["state"], reply["drain"]) == (
                        task, session, "CANCELLED", "DRAINED",
                    )
                    _, finished, history = evidence()
                    assert len(finished) == 1 and finished[0][:4] == held_round and finished[0][4]
                    assert len(history) == 1 and not calls
                    with runtime.hold_site() as (site, _, __):
                        item = read_collection_history_task(site, task)
                        assert item is not None and item.session_id == session and item.outcome == "CANCELLED"
                        assert item.raw_locator is None and item.raw_receipt_sha256 is None and item.fact_count is None
                    _wait(lambda: app.state.probe_owned_shutdown() == "closed")
                    return
            finally:
                release_hold.set()
        observe_round(client, runtime, target_count)
        if held_round is not None:
            assert len(evidence()[1]) == 1 and evidence()[1][0][:4] == held_round
        active = runtime.read_resident_plan_intent()
        originals = sessions(runtime, active)
        assert [(str(member.device_id), str(member.address_id)) for member in originals] == [
            (row["device_id"], row["address_id"]) for row in targets
        ]
        assert all(member.period_seconds == 3600 for member in originals)
        _wait(lambda: app.state.probe_owned_shutdown() == "closed")
        assert app.state.capture_catalog_successor() == runtime.static_receipt

    original_evidence = evidence()
    assert len(original_evidence[1]) == len(original_evidence[2]) == target_count
    verified_heartbeat = []

    def verify_heartbeat(admission, site, _root, _control, owner, *, admitted_from_ns):
        assert site.site_id == runtime.enrollment.site_id
        assert owner["launch_id"] == admission.recovered_writer_launch_id == runtime.launch_id
        assert owner["action"] == "ACTIVE" and owner["plan"] == active.plan
        assert (owner["source_id"], owner["generation_id"]) == (active.source_id, active.generation_id)
        assert admitted_from_ns < owner["created_at_ns"]
        verified_heartbeat.append(admission.launch_id)
        if admission.launch_id == "d" * 32:
            raise PermissionError("original Heartbeat slot could not be verified")

    if abrupt and with_heartbeat:
        monkeypatch.setattr(heartbeat_recovery, "require_retired_resident_heartbeat_terminal", verify_heartbeat)

    def reopen(launch_id, *, recovered_writer=None):
        return admission_module.ProductRuntimeAdmission(runtime._selection, runtime.static_receipt, launch_id,
                                                       recovered_writer_launch_id=recovered_writer)

    def confirm_blocked(launch_id, expected_evidence, *, recovered_writer=None):
        blocked = reopen(launch_id, recovered_writer=recovered_writer)
        with open_catalog(blocked) as app, TestClient(app) as client:
            status = cycle(client, blocked)
            assert status["rounds_started"] == 0 and status["state"] == "FAILED"
            assert status["fault"] == "RESIDENT_MR_RECOVERY_UNCONFIRMED"
            attempted = client.post(ground + "/start", params=scope(blocked), headers=headers,
                                    json=plan | {"syslog_revision": None, "period_seconds": 300})
            assert attempted.status_code == 409, attempted.text
            assert blocked.read_resident_plan_intent() == active
            assert set(calls.values()) == {1} and sum(calls.values()) == target_count
            assert evidence() == expected_evidence
            _wait(lambda: app.state.probe_owned_shutdown() == "closed")

    confirm_blocked("c" * 32, original_evidence)
    recovered_writer = runtime.launch_id if abrupt else None
    if not abrupt:
        native.persist_product_native_launch_closed(runtime._selection, receipt, runtime.launch_id,
                                                    catalog_successor=runtime.static_receipt, runtime_successor=True)
        ticket.rename(control / f"product-native-launch-{runtime.launch_id}-retired.json")
    task_id = original_evidence[1][0][2]
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db, db:
        db.execute("UPDATE collection_history_index SET observed_at_ns=observed_at_ns+1 WHERE task_id=?", (task_id,))
    confirm_blocked("e" * 32, evidence(), recovered_writer=recovered_writer)
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db, db:
        db.execute("UPDATE collection_history_index SET observed_at_ns=observed_at_ns-1 WHERE task_id=?", (task_id,))
    assert evidence() == original_evidence

    if abrupt and with_heartbeat:
        assert not verified_heartbeat
        confirm_blocked("d" * 32, original_evidence, recovered_writer=recovered_writer)

    second = reopen("f" * 32, recovered_writer=recovered_writer)
    with open_catalog(second) as app, TestClient(app) as client:
        current = observe_round(client, second, 2 * target_count)
        assert set(calls.values()) == {2}
        successor = second.read_resident_plan_intent()
        assert successor.plan_digest == active.plan_digest and successor.mr_cycle["targets"] == active.mr_cycle["targets"]
        assert successor.mr_cycle["cycle_id"] != active.mr_cycle["cycle_id"]
        assert {row.online_session_id for row in sessions(second, successor)}.isdisjoint(
            row.online_session_id for row in originals
        )

        def stop_cycle():
            stopped = client.post(ground + "/cycle/stop", params=scope(second), headers=headers,
                                  json={"generation": current["generation"]})
            assert stopped.status_code in (200, 202), stopped.text
            return stopped.status_code == 200

        _wait(stop_cycle)
        assert second.read_resident_plan_intent() is None

    completed = evidence()
    assert all(rows[:target_count] == previous for rows, previous in zip(completed, original_evidence, strict=True))
    assert verified_heartbeat == (["d" * 32, second.launch_id] if abrupt and with_heartbeat else [])
    third = reopen("9" * 32)
    with open_catalog(third) as app, TestClient(app) as client:
        assert cycle(client, third)["rounds_started"] == 0
        assert evidence() == completed and set(calls.values()) == {2}
        assert heartbeat_launches == ([runtime.launch_id, second.launch_id] if with_heartbeat else [])


def _preserve_fixture_journal_file_identity(monkeypatch):
    from netconsole.backend import v2_product_runtime_resident_plan as resident

    monkeypatch.setattr(resident, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    original_pin = resident._pin_raw_object

    def pin_event(control, path, held, **kwargs):
        handle, file_id = original_pin(control, path, held, **kwargs)
        if path.name.startswith("unattended-resident-plan-"):
            return handle, "d" * 32
        return handle, file_id

    def create_event(control, path, stack, forbidden):
        handle, _identity = control.api.create_empty_raw_slot(path, stack)
        control.acl.check(handle, protected=False)
        return handle, "d" * 32

    monkeypatch.setattr(resident, "_pin_raw_object", pin_event)
    monkeypatch.setattr(resident, "_create_file", create_event)


def test_resident_plan_history_survives_runtime_admission_reopen(monkeypatch, tmp_path, enrolled):
    from test_v2_product_runtime_heartbeat import runtime_site_fixture

    from netconsole.backend import v2_product_runtime_resident_plan as resident
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    owner, _, _, _, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    plan = _PLAN | {"site_id": owner.enrollment.site_id}
    monkeypatch.setattr(resident, "_protected_profile", protected)
    _preserve_fixture_journal_file_identity(monkeypatch)
    owner.register_local_source(11, 22)
    with owner.hold_site() as (site, _, __), owner.hold_local_source(site) as source:
        identity = (source.source_id, source.generation_id)

    pending = owner.append_resident_plan_event(
        "START_PENDING", plan=plan, syslog_revision=None,
        source_id=identity[0], generation_id=identity[1],
    )
    owner.append_resident_plan_event(
        "ACTIVE", plan=plan, syslog_revision=None,
        source_id=identity[0], generation_id=identity[1], prior=pending,
    )
    reopened = ProductRuntimeAdmission(owner._selection, owner.static_receipt, "e" * 32)
    latest = reopened.read_resident_plan_intent()
    assert latest.action == "ACTIVE" and latest.plan_digest == plan_digest(plan)

    with pytest.raises(ValueError, match="exact prior event"):
        reopened.append_resident_plan_event(
            "RECOVERY_CLAIM", plan=plan, syslog_revision=None,
            source_id=identity[0], generation_id=identity[1],
        )
    claim = reopened.append_resident_plan_event(
        "RECOVERY_CLAIM", plan=plan, syslog_revision=None,
        source_id=identity[0], generation_id=identity[1], prior=latest,
    )
    with pytest.raises(PermissionError, match="event changed"):
        reopened.append_resident_plan_event(
            "RECOVERY_CLAIM", plan=plan, syslog_revision=None,
            source_id=identity[0], generation_id=identity[1], prior=latest,
        )
    with pytest.raises(PermissionError, match="revocation"):
        reopened.append_resident_plan_event(
            "REVOKED", plan=plan, syslog_revision=None,
            source_id=identity[0], generation_id=identity[1], prior=claim,
        )


def test_resident_mr_radio_journal_verifies_zero_round_receipt_across_reopen(monkeypatch, tmp_path, enrolled):
    from contextlib import closing
    from functools import partial
    import sqlite3

    import test_v2_product_runtime_heartbeat as fixture

    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.repositories import v2_persistent_unattended_plan as saved

    monkeypatch.setattr(fixture, "_build_integer_site", partial(fixture._build_integer_site, include_formal_mr_radio_statistics=True))
    owner, leaf, _, _, _ = fixture.runtime_site_fixture(monkeypatch, tmp_path, enrolled, channel_busy=True)
    plan = _PLAN | {
        "site_id": owner.enrollment.site_id, "quick_ping": [], "mr_radio_statistics": [{
            "device_id": 55, "address_id": 25, "role": "BACKUP", "address": "192.0.2.55", "radio": 2,
        }],
    }
    # Static Radio plan persistence is a separate contract. The journal and
    # its Tasks receipt still use the isolated on-disk files in this fixture.
    monkeypatch.setattr(saved, "read_unattended_plan", lambda _site: plan)
    _preserve_fixture_journal_file_identity(monkeypatch)
    owner.register_local_source(11, 22)
    with owner.hold_site() as (site, _, __), owner.hold_local_source(site) as source:
        intent = dict(plan=plan, syslog_revision=None, source_id=source.source_id, generation_id=source.generation_id)

    pending = owner.append_resident_plan_event("START_PENDING", **intent)
    active = owner.append_resident_plan_event("ACTIVE", prior=pending, **intent)
    assert active.mr_radio_cycle_id == pending.mr_radio_cycle_id
    reopened = ProductRuntimeAdmission(owner._selection, owner.static_receipt, "e" * 32,
                                       recovered_writer_launch_id=owner.launch_id)
    assert reopened.read_resident_plan_intent() == active

    def receipts():
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
            assert db.execute("SELECT count(*) FROM collection_admissions").fetchone() == (0,)
            return db.execute(
                "SELECT launch_id,cycle_id,scope_sha256,round_count FROM mr_radio_statistics_resident_cycles ORDER BY launch_id",
            ).fetchall()

    original, = receipts()
    assert original[:2] == (owner.launch_id, pending.mr_radio_cycle_id) and original[3] == 0
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db, db:
        db.execute("DELETE FROM mr_radio_statistics_resident_cycles")
    with pytest.raises(PermissionError, match="original plan binding"):
        reopened.append_resident_plan_event("RECOVERY_CLAIM", prior=active, **intent)
    assert reopened.read_resident_plan_intent() == active and not receipts()

    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db, db:
        db.execute("INSERT INTO mr_radio_statistics_resident_cycles VALUES (?,?,?,?)", original)
    with closing(sqlite3.connect(leaf / "static.sqlite3")) as db, db:
        db.execute("UPDATE management_addresses SET address='192.0.2.56' WHERE address_id=25")
    with pytest.raises(PermissionError, match="endpoint changed before its claim"):
        reopened.append_resident_plan_event("RECOVERY_CLAIM", prior=active, **intent)
    assert reopened.read_resident_plan_intent() == active and receipts() == [original]
    with closing(sqlite3.connect(leaf / "static.sqlite3")) as db, db:
        db.execute("UPDATE management_addresses SET address='192.0.2.55' WHERE address_id=25")

    claim = reopened.append_resident_plan_event("RECOVERY_CLAIM", prior=active, **intent)
    assert claim.mr_radio_cycle_id != active.mr_radio_cycle_id
    assert {row[:2] for row in receipts()} == {original[:2], (reopened.launch_id, claim.mr_radio_cycle_id)}
    stop = reopened.append_resident_plan_event("STOP_REQUESTED", prior=claim, stop_reason="PAUSE", **intent)
    revoked = reopened.append_resident_plan_event("REVOKED", prior=stop, **intent)
    assert revoked.mr_radio_cycle_id == claim.mr_radio_cycle_id and revoked.stop_reason == "PAUSE"
    assert reopened.read_resident_plan_intent() is None
    assert reopened.read_resident_plan_intent(include_revoked=True) == revoked
    assert len(receipts()) == 2


@contextmanager
def _hold_running_channel_busy_round(monkeypatch, runtime, owner, pin, client, scope, headers):
    import json
    from io import StringIO
    from threading import Event
    from types import SimpleNamespace

    from test_v2_persistent_mr_mesh_link import _CHANNEL_BUSY_RESPONSE
    from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _publish_approved_empty_pair
    from netconsole.backend import v2_product_mesh_cycle as cycles
    from netconsole.backend import v2_product_mr_mesh_approval as approvals
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
    from netconsole.backend import v2_product_runtime_admission as admission_module

    target = {"device_id": "55", "address_id": "25", "role": "BACKUP", "address": "192.0.2.55", "radio": 2}
    cycle_id = "7" * 32
    cycle_path = "/api/v2/integer/catalog/mesh-cycle/mr-channel-busy"
    entered, release = Event(), Event()
    stops = []

    class CycleCredentials:
        def __init__(self, admission):
            assert admission is runtime

        def status(self, device, address):
            assert (device, address) == (55, 25)
            return {"configured": True, "unreadable": False, "role": "BACKUP", "address": target["address"],
                    "scope_key": "fixture"}

        def resolve(self, device, address, *, expected_scope):
            assert (device, address, expected_scope) == (55, 25, "fixture")
            return SimpleNamespace(port=22, username="fixture", password="fixture")

    class Host:
        host = target["address"]

        def send_command_timing(self, command, **_kwargs):
            assert command == "display ar5drv 2 channelbusy"
            if len(stops) == 2:
                entered.set()
                assert release.wait(12)
            return _CHANNEL_BUSY_RESPONSE.decode()

    @contextmanager
    def open_session(slot, *, credential_provider, budget, sample, stop):
        assert credential_provider(slot).slot == slot
        assert (slot.target.device_id, slot.target.address_id, slot.radio) == (55, 25, 2)
        stops.append(stop)
        yield Host()

    def start_cycle(selection, identity=cycle_id):
        command = {"command": "start-mesh-cycle", "operation": "mr-channel-busy", "request_id": identity,
                   "site_id": scope["site_id"], "launch_id": scope["requested_launch_id"],
                   "period_seconds": 5, "target": selection}
        output = StringIO()
        assert cycles.runtime_mesh_cycle_private_command(
            command, coordinators={"MR_CHANNEL_BUSY": owner}, site_id=runtime.enrollment.site_id,
            launch_id=runtime.launch_id, running=lambda: True, output=output,
        )
        assert not command
        return json.loads(output.getvalue())["status"]

    for module in (mesh, approvals, dispatch):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(admission_module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(dispatch, "_publish_approved_empty_pair", lambda *args, **kwargs:
                        _publish_approved_empty_pair(*args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data)))
    monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session", open_session)
    monkeypatch.setattr(cycles, "ProductSshCredentialStore", CycleCredentials)
    try:
        assert start_cycle(target | {"radio": True}) == "failed"
        assert start_cycle(target) == "accepted"
        assert entered.wait(9), repr(owner.cycle.snapshot())
        response = client.get(cycle_path, params=scope, headers=headers)
        assert response.status_code == 200, response.text
        cycle = response.json()
        assert cycle["cycle_id"] == cycle_id and cycle["target"] == target and cycle["state"] == "running"
        assert cycle["rounds_started"] == 2 and cycle["rounds_completed"] == 1
        wrong_stop = client.post(cycle_path + "/stop", params=scope | {"cycle_id": "8" * 32}, headers=headers)
        assert wrong_stop.status_code == 409, wrong_stop.text
        assert not stops[1].is_set()
        yield cycle_path, cycle, stops, _CHANNEL_BUSY_RESPONSE
    finally:
        release.set()


@pytest.mark.parametrize("recovery_case", [
    "active", "mixed-connection-hold", "heartbeat-claim-race", "quick-ping-claim-race", "mixed-interrupted", "active-revoke-failure", "active-revoke-uncertain",
    "active-channel-busy-revoke", "interrupted-stop", "interrupted-stop-saved-change",
    "local-revoke-failure", "local-revoke-uncertain",
    "closed-stop-quick-ping", "closed-stop-heartbeat", "closed-stop-mixed", "closed-stop-wrong-owner",
    "closed-stop-active-mixed", "closed-stop-saved-read-failure", "closed-stop-journal-read-failure",
])
def test_saved_periodic_plan_recovers_through_http_dispatcher_and_drains(monkeypatch, tmp_path, enrolled, caplog, recovery_case):
    import json
    import sqlite3
    from contextlib import ExitStack, closing, contextmanager
    from threading import Event, current_thread

    from fastapi.testclient import TestClient
    from test_v2_persistent_collector_lease import _RAW_TIME
    from test_v2_persistent_heartbeat import assert_synthetic_heartbeat_identity
    from test_v2_product_heartbeat_approval import _wait
    from test_v2_product_native_launch import launch_record, stage
    from test_v2_product_runtime_heartbeat import _STAMP, _Child, runtime_site_fixture

    from netconsole.application.rail_transit import (
        v2_persistent_heartbeat_desktop as heartbeat_desktop,
    )
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_facts as qp_facts,
    )
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_native as qp_native,
    )
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_raw as qp_raw,
    )
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_raw_provision as qp_provision,
    )
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_runner as qp_runner,
    )
    from netconsole.application.rail_transit import (
        v2_persistent_syslog_history as syslog_history,
    )
    from netconsole.application.rail_transit import (
        v2_persistent_syslog_raw_run as syslog_raw,
    )
    from netconsole.application.rail_transit import (
        v2_persistent_syslog_segment as syslog_segment,
    )
    from netconsole.backend import electron_integer_quick_ping as quick_ping_desktop
    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend import v2_product_launch_rotation as rotation
    from netconsole.backend import v2_product_native_launch as native
    from netconsole.backend import v2_product_runtime_resident_plan as resident
    from netconsole.backend import v2_product_syslog_evidence as syslog_evidence
    from netconsole.backend import v2_unattended_plan as plan_review
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.core.v2_collection_resources import Pressure, ResourceAction
    from netconsole.core.v2_collection_scheduler import CollectionScheduler
    from netconsole.storage import v2_host_operator_approval as grants

    connection_hold = recovery_case == "mixed-connection-hold"
    channel_busy = recovery_case == "active-channel-busy-revoke"
    closed_stop = recovery_case.startswith("closed-stop-")
    wrong_owner = recovery_case == "closed-stop-wrong-owner"
    saved_read_failure = recovery_case == "closed-stop-saved-read-failure"
    journal_read_failure = recovery_case == "closed-stop-journal-read-failure"
    active_stop = saved_read_failure or journal_read_failure or recovery_case == "closed-stop-active-mixed"
    runtime_successor = recovery_case == "closed-stop-mixed"
    owned, leaf, control, _pin, protected = runtime_site_fixture(
        monkeypatch, tmp_path, enrolled, writable_receipt=True, extra_devices=True, channel_busy=channel_busy,
    )
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (syslog_raw, syslog_history, syslog_segment, qp_facts, qp_raw, qp_runner, qp_provision):
        monkeypatch.setattr(module, "pin_persistent_windows_root", _pin)
    for module in (syslog_raw, syslog_evidence, qp_raw, qp_provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(resident, "_protected_profile", protected)
    monkeypatch.setattr(resident, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    original_pin = resident._pin_raw_object

    def pin_event(control, path, held, **kwargs):
        handle, file_id = original_pin(control, path, held, **kwargs)
        if path.name.startswith("unattended-resident-plan-"):
            return handle, "d" * 32
        return handle, file_id

    def create_event(control, path, stack, forbidden):
        handle, _identity = control.api.create_empty_raw_slot(path, stack)
        control.acl.check(handle, protected=False)
        return handle, "d" * 32

    monkeypatch.setattr(resident, "_pin_raw_object", pin_event)
    monkeypatch.setattr(resident, "_create_file", create_event)
    actual_runs = []

    class QuickChild:
        def __init__(self, target):
            self.target = target

        def records(self):
            actual_runs.append(("quick_ping", self.target))
            for sequence in range(3):
                yield (json.dumps({"resp": {"host": self.target, "seq": sequence,"size": 72,"rtt": 0.1}}) + "\n").encode(), _RAW_TIME, 100
            yield (json.dumps({"summary": {"host": self.target, "xmt": 3, "rcv": 3, "loss": 0}}) + "\n").encode(), "2026-12-21T00:01:01.123+08:00", 100

        def request_stop(self):
            pass

        def finish(self):
            return 0

    def fping(**kwargs):
        actual_runs.append(("heartbeat", kwargs["target"]))
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](
            json.dumps({"resp": {"host": kwargs["target"], "seq": 1, "rtt": 4.25}}).encode(),
            _STAMP, kwargs["timeout_ms"],
        )
        return iter(())

    monkeypatch.setattr(quick_ping_desktop, "runtime_mode", lambda: quick_ping_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native, "runtime_mode", lambda: quick_ping_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native, "_spawn_desktop", lambda target, *_: QuickChild(target))
    monkeypatch.setattr(heartbeat_desktop, "run_fping_v5_json", fping)

    headers = {"x-netconsole-session": "a" * 32}
    base_scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    chosen = {"device_id": "11", "address_id": "22"}
    selects_quick_ping = recovery_case not in {"heartbeat-claim-race", "closed-stop-heartbeat"}
    heartbeat_targets = [] if recovery_case in {"quick-ping-claim-race", "closed-stop-quick-ping"} else [
        {"device_id": "33", "address_id": "23"}, {"device_id": "44", "address_id": "24"},
    ]
    base = "/api/v2/integer/"
    plan_route = base + "unattended/plan"
    start_payload = {
        "quick_ping_targets": [chosen] if selects_quick_ping else [],
        "heartbeat_targets": heartbeat_targets,
        "syslog": False,
        "syslog_revision": None,
        "period_seconds": 3600,
    }
    plan = {
        "site_id": owned.enrollment.site_id,
        "syslog_enabled": False,
        "period_seconds": 3600,
        "quick_ping": [{"device_id": 11, "address_id": 22}] if selects_quick_ping else [],
        "heartbeat": [{key: int(value) for key, value in target.items()} for target in heartbeat_targets],
        "mr_mesh_link": [],
    }
    start_count = 0

    def probe_evidence():
        with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
            task_count, = db.execute("SELECT count(*) FROM tasks").fetchone()
        return task_count, frozenset(path for path in (leaf / "raw").rglob("*") if path.is_file())

    armed, held, release = Event(), Event(), Event()
    if connection_hold:
        resource_pressure = CollectionScheduler.resource_pressure

        def observe_connection_pressure(scheduler):
            if armed.is_set() and not release.is_set() and (
                held.is_set() or current_thread().name.startswith("v2-collection-")
            ):
                held.set()
                return Pressure(ResourceAction.HOLD_NEW_CAPTURE, ("CONNECTION_LIMIT",))
            return resource_pressure(scheduler)

        monkeypatch.setattr(CollectionScheduler, "resource_pressure", observe_connection_pressure)

    def consume_ticket(admission):
        receipt = admission.static_receipt
        ticket, _ = stage(control, dict(launch_record(receipt), launch_id=admission.launch_id))
        assert native.consume_product_native_launch(admission._selection, receipt) == admission.launch_id
        return ticket, receipt

    if closed_stop:
        monkeypatch.setattr(grants, "_protected_profile", protected)
        monkeypatch.setattr(native, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    if runtime_successor:
        ticket, original_receipt = consume_ticket(owned)

    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
    ) as first_app, TestClient(first_app) as first_client:
        saved = first_client.put(plan_route, params=base_scope, headers=headers, json={
            "plan": {key: value for key, value in start_payload.items() if key != "syslog_revision"},
            "expected_revision": None, "syslog_revision": None,
        })
        assert saved.status_code == 200, saved.text
        assert first_client.post(base + "runtime/local-source", params=base_scope, headers=headers, json=chosen).status_code == 200
        first_round_waiting = Event()
        start_cycle = catalog.UnattendedCycleOwner.start

        def observe_first_round(owner, *args, check_wait=None, **kwargs):
            def signal_waiting():
                fault = check_wait() if check_wait is not None else None
                first_round_waiting.set()
                return fault

            return start_cycle(owner, *args, check_wait=signal_waiting, **kwargs)

        if connection_hold:
            before_hold = probe_evidence()
            armed.set()
        with monkeypatch.context() as observe:
            observe.setattr(catalog.UnattendedCycleOwner, "start", observe_first_round)
            started = first_client.post(base + "unattended/start", params=base_scope, headers=headers, json=start_payload)
        assert started.status_code == 202, started.text
        if connection_hold:
            try:
                assert held.wait(3)
                held_intent = owned.read_resident_plan_intent()
                assert held_intent.action == "ACTIVE" and held_intent.plan == plan
                held_status = first_client.get(base + "unattended/status", params=base_scope, headers=headers)
                assert held_status.status_code == 200, held_status.text
                held_cycle = held_status.json()["cycle"]
                assert held_cycle["rounds_started"] == 1 and held_cycle["rounds_completed"] == 0
                assert held_cycle["fault"] is None
                assert not actual_runs and probe_evidence() == before_hold
            finally:
                release.set()
        # Read the HTTP status once the continuation enters its real inter-round wait.
        first_round_waiting.wait(3)
        first_status = first_client.get(base + "unattended/status", params=base_scope, headers=headers)
        assert first_status.status_code == 200, first_status.text
        first_cycle = first_status.json()["cycle"]
        assert first_round_waiting.is_set() and first_cycle["state"] == "WAITING", first_cycle
        assert first_cycle["fault"] is None, first_cycle
        assert first_cycle["rounds_started"] == first_cycle["rounds_completed"] == 1, first_cycle
        assert first_client.post(base + "unattended/start", params=base_scope, headers=headers, json=start_payload).status_code == 409
        first_intent = owned.read_resident_plan_intent()
        assert first_intent.action == "ACTIVE" and first_intent.plan == plan
        if connection_hold:
            assert first_intent == held_intent
            assert first_cycle["generation"] == held_cycle["generation"]
            assert probe_evidence()[0] > before_hold[0]
            expected_runs = [
                (operation, owned.preview_target(int(target["device_id"]), int(target["address_id"])).address)
                for operation, selections in (("quick_ping", [chosen]), ("heartbeat", heartbeat_targets))
                for target in selections
            ]
            assert sorted(actual_runs) == sorted(expected_runs)
        start_count = len(actual_runs)
        assert start_count == len(heartbeat_targets) + int(selects_quick_ping)
        if closed_stop and not (wrong_owner or active_stop):
            original_append = owned.append_resident_plan_event

            def fail_revoke(action, **kwargs):
                if action == "REVOKED":
                    raise OSError("injected resident plan revoke interruption")
                return original_append(action, **kwargs)

            with monkeypatch.context() as interrupted:
                interrupted.setattr(owned, "append_resident_plan_event", fail_revoke)
                stopped = first_client.post(base + "unattended/stop", params=base_scope, headers=headers)
                assert stopped.status_code == 202 and stopped.json()["state"] == "DRAIN_PENDING", stopped.text
        _wait(lambda: first_app.state.probe_owned_shutdown() == "closed")
        if active_stop:
            history = first_client.get(base + "tasks/history", params={
                "site_id": base_scope["site_id"], "requested_launch_id": owned.launch_id,
            }, headers=headers)
            assert history.status_code == 200, history.text
            original_history = history.json()["items"]
            assert any(row["state"] == "COMPLETED" for row in original_history)
            assert {row["state"] for row in original_history} <= {"COMPLETED", "CANCELLED", "FAILED"}
        if runtime_successor:
            assert first_app.state.capture_catalog_successor() == owned.static_receipt
            assert original_receipt != owned.static_receipt

    # Close native owners as a process restart would, leaving durable ACTIVE
    # intent available for the next backend launch to claim and resume.
    expected_action = "STOP_REQUESTED" if closed_stop and not (wrong_owner or active_stop) else "ACTIVE"
    assert owned.read_resident_plan_intent().action == expected_action

    refused = ProductRuntimeAdmission(owned._selection, owned.static_receipt, "c" * 32)
    refused_scope = base_scope | {"launch_id": refused.launch_id}

    if closed_stop or recovery_case in {"interrupted-stop", "interrupted-stop-saved-change"}:
        stop_owner = refused if wrong_owner else owned
        pending_stop = owned.read_resident_plan_intent()
        if not active_stop and pending_stop.action != "STOP_REQUESTED":
            pending_stop = stop_owner.append_resident_plan_event(
                "STOP_REQUESTED", plan=plan, syslog_revision=None, source_id=first_intent.source_id,
                generation_id=first_intent.generation_id, prior=first_intent,
            )
        if closed_stop:
            if not runtime_successor:
                ticket, original_receipt = consume_ticket(stop_owner)
            native.persist_product_native_launch_closed(
                stop_owner._selection, original_receipt, stop_owner.launch_id,
                catalog_successor=owned.static_receipt if runtime_successor else None,
                runtime_successor=runtime_successor,
            )
            retired = ticket.rename(control / f"product-native-launch-{stop_owner.launch_id}-retired.json")
            closed = control / f"product-native-launch-{stop_owner.launch_id}-closed.proof"
        if recovery_case == "interrupted-stop-saved-change":
            with catalog.open_v2_persistent_catalog(
                refused.enrollment, session_token="a" * 32, launch_id=refused.launch_id,
                runtime_admission=refused, live_static_enrollment=refused.live_static_enrollment,
            ) as config_app, TestClient(config_app) as config_client:
                configured = config_client.get(plan_route, params=refused_scope, headers=headers)
                assert configured.status_code == 200, configured.text
                changed = config_client.put(plan_route, params=refused_scope, headers=headers, json={
                    "plan": {"quick_ping_targets": [chosen], "heartbeat_targets": [], "syslog": False,
                             "period_seconds": None},
                    "expected_revision": configured.json()["revision"], "syslog_revision": None,
                })
                assert changed.status_code == 200, changed.text
                assert changed.json()["plan"]["period_seconds"] is None
                _wait(lambda: config_app.state.probe_owned_shutdown() == "closed")

        stopped = ProductRuntimeAdmission(refused._selection, refused.static_receipt, "b" * 32)
        original_evidence = probe_evidence()
        stopped_scope = base_scope | {"launch_id": stopped.launch_id}
        open_static = catalog.open_pinned_live_static_catalog_scope

        @contextmanager
        def reopen_static(candidate, *, hold_files=True):
            assert candidate == stopped.live_static_enrollment
            with open_static(owned.live_static_enrollment, hold_files=hold_files) as static:
                yield static

        monkeypatch.setattr(catalog, "open_pinned_live_static_catalog_scope", reopen_static)
        if saved_read_failure:
            plan_reviewed = plan_review.reviewed_unattended_plan
            startup_reads = []

            def reject_first_saved_read(*args, **kwargs):
                startup_reads.append(None)
                if len(startup_reads) == 1:
                    raise OSError("isolated saved unattended configuration read failure")
                return plan_reviewed(*args, **kwargs)

            monkeypatch.setattr(plan_review, "reviewed_unattended_plan", reject_first_saved_read)
        elif journal_read_failure:
            journal_read = stopped.read_resident_plan_intent
            journal_unavailable = True

            def reject_unavailable_journal():
                if journal_unavailable:
                    raise OSError("isolated resident plan journal read failure")
                return journal_read()

            monkeypatch.setattr(stopped, "read_resident_plan_intent", reject_unavailable_journal)
        elif active_stop:
            def reject_changed_probe(device_id, address_id):
                raise PermissionError("synthetic preflight refusal for the saved probe target")

            monkeypatch.setattr(stopped, "preview_target", reject_changed_probe)
        with catalog.open_v2_persistent_catalog(
            stopped.enrollment, session_token="a" * 32, launch_id=stopped.launch_id,
            runtime_admission=stopped, live_static_enrollment=stopped.live_static_enrollment,
        ) as stopped_app, TestClient(stopped_app) as stopped_client:
            observed = stopped_client.get(base + "unattended/status", params=stopped_scope, headers=headers)
            assert observed.status_code == 200, observed.text
            assert observed.json()["cycle"]["rounds_started"] == 0
            stop_path = base + "unattended/stop"
            if journal_read_failure:
                assert "RESIDENT_UNATTENDED_RECOVERY_BLOCKED" in caplog.text
                assert observed.json()["cycle"]["fault"] == "RESIDENT_JOURNAL_READ_UNCONFIRMED"
                assert observed.json()["aggregate_start_available"] is False
                for _ in range(2):
                    pending = stopped_client.post(stop_path, params=stopped_scope, headers=headers)
                    assert pending.status_code == 202 and pending.json()["state"] == "DRAIN_PENDING", pending.text
                assert journal_read() == first_intent
                status = stopped_client.get(base + "unattended/status", params=stopped_scope, headers=headers)
                assert status.status_code == 200 and status.json()["state"] == "DRAIN_PENDING", status.text
                assert status.json()["terminal_for_launch"] is True
                assert status.json()["aggregate_start_available"] is False
                journal_unavailable = False
                journal_files = sorted(control.glob(f"unattended-resident-plan-{stopped.enrollment.site_id}-*.json"))
                active_event = journal_files[-1]
                active_bytes = active_event.read_bytes()
                active_event.write_bytes(resident._canonical(dict(json.loads(active_bytes), launch_id=refused.launch_id)))
                try:
                    pending = stopped_client.post(stop_path, params=stopped_scope, headers=headers)
                    assert pending.status_code == 202 and pending.json()["state"] == "DRAIN_PENDING", pending.text
                    assert sorted(control.glob(f"unattended-resident-plan-{stopped.enrollment.site_id}-*.json")) == journal_files
                finally:
                    active_event.write_bytes(active_bytes)
            if saved_read_failure:
                assert len(startup_reads) == 1
                configured = stopped_client.get(plan_route, params=stopped_scope, headers=headers)
                assert configured.status_code == 200, configured.text
                assert configured.json()["revision"] == first_intent.plan_digest
            if runtime_successor:
                for scope, auth, status in [
                    (stopped_scope, {}, 401),
                    (stopped_scope | {"site_id": "9"}, headers, 409),
                    (stopped_scope | {"launch_id": owned.launch_id}, headers, 409),
                ]:
                    rejected = stopped_client.post(stop_path, params=scope, headers=auth)
                    assert rejected.status_code == status, rejected.text
                    assert stopped.read_resident_plan_intent() == pending_stop
                assert stopped_client.post(stop_path, params=stopped_scope, headers=headers, json={}).status_code == 400

                def check_pending():
                    result = stopped_client.post(stop_path, params=stopped_scope, headers=headers)
                    assert result.status_code == 202 and result.json()["state"] == "DRAIN_PENDING", result.text
                    assert stopped.read_resident_plan_intent() == pending_stop
                    assert probe_evidence() == original_evidence and len(actual_runs) == start_count

                moved = closed.rename(control / f"product-native-launch-{refused.launch_id}-closed.proof")
                check_pending()
                moved.rename(closed)
                proof = closed.read_bytes()
                for field, value in [("consumed_sha256", "0" * 64), ("successor_static_snapshot_sha256", "0" * 64)]:
                    closed.write_bytes(native._canonical(dict(json.loads(proof), **{field: value})))
                    check_pending()
                closed.write_bytes(proof)
                pin_evidence = rotation._pin_raw_object

                def alias_closed(profile, path, held):
                    handle, identity = pin_evidence(profile, path, held)
                    return handle, stopped.pins.static_file_id if path == closed else identity

                with monkeypatch.context() as aliased:
                    aliased.setattr(rotation, "_pin_raw_object", alias_closed)
                    check_pending()

                raw = retired.read_bytes()
                retired.write_bytes(native._canonical(dict(json.loads(raw), launch_id=refused.launch_id)))
                check_pending()
                retired.write_bytes(raw)
            if active_stop:
                assert stopped.read_resident_plan_intent() == first_intent
                assert "RESIDENT_UNATTENDED_RECOVERY_BLOCKED" in caplog.text
                # A stop on the new launch may publish the fence, but it cannot
                # revoke the original collector without the original close.
                parked = closed.rename(control / "original-probe-close-parked.proof")
                try:
                    if journal_read_failure:
                        save_event = stopped.append_resident_plan_event

                        def lose_stop_publication_readback(action, **kwargs):
                            save_event(action, **kwargs)
                            assert action == "STOP_REQUESTED"
                            raise OSError("isolated resident stop publication readback failure")

                        with monkeypatch.context() as ambiguous_stop:
                            ambiguous_stop.setattr(stopped, "append_resident_plan_event", lose_stop_publication_readback)
                            pending = stopped_client.post(stop_path, params=stopped_scope, headers=headers)
                        assert pending.status_code == 202 and pending.json()["state"] == "DRAIN_PENDING", pending.text
                        stop_event = sorted(control.glob(f"unattended-resident-plan-{stopped.enrollment.site_id}-*.json"))[-1]
                        stop_bytes = stop_event.read_bytes()
                        stop_event.write_bytes(resident._canonical(dict(json.loads(stop_bytes), launch_id=refused.launch_id)))
                        try:
                            assert journal_read().launch_id == refused.launch_id
                            pending = stopped_client.post(stop_path, params=stopped_scope, headers=headers)
                            assert pending.status_code == 202 and pending.json()["state"] == "DRAIN_PENDING", pending.text
                            assert journal_read().launch_id == refused.launch_id
                        finally:
                            stop_event.write_bytes(stop_bytes)
                    pending = stopped_client.post(stop_path, params=stopped_scope, headers=headers)
                    assert pending.status_code == 202 and pending.json()["state"] == "DRAIN_PENDING", pending.text
                    pending_stop = stopped.read_resident_plan_intent()
                    assert pending_stop.action == "STOP_REQUESTED" and pending_stop.launch_id == stopped.launch_id
                    assert len(actual_runs) == start_count and probe_evidence() == original_evidence
                    blocked = stopped_client.post(base + "unattended/start", params=stopped_scope,
                                                  headers=headers, json=start_payload)
                    assert blocked.status_code == 409, blocked.text
                    assert stopped.read_resident_plan_intent() == pending_stop
                finally:
                    parked.rename(closed)
                if journal_read_failure:
                    proof = closed.read_bytes()
                    closed.write_bytes(native._canonical(dict(json.loads(proof), consumed_sha256="0" * 64)))
                    try:
                        pending = stopped_client.post(stop_path, params=stopped_scope, headers=headers)
                        assert pending.status_code == 202 and pending.json()["state"] == "DRAIN_PENDING", pending.text
                        assert stopped.read_resident_plan_intent() == pending_stop
                    finally:
                        closed.write_bytes(proof)

            should_revoke = closed_stop and not wrong_owner
            expected_status, expected_state = (200, "DRAINED") if should_revoke else (202, "DRAIN_PENDING")
            result = stopped_client.post(stop_path, params=stopped_scope, headers=headers)
            assert result.status_code == expected_status and result.json()["state"] == expected_state, result.text
            repeated = stopped_client.post(base + "unattended/stop", params=stopped_scope, headers=headers)
            assert repeated.status_code == expected_status and repeated.json()["state"] == expected_state, repeated.text
            observed = stopped_client.get(base + "unattended/status", params=stopped_scope, headers=headers)
            assert observed.status_code == 200 and observed.json()["state"] == expected_state, observed.text
            assert stopped.read_resident_plan_intent() == (None if should_revoke else pending_stop)
            assert len(actual_runs) == start_count and probe_evidence() == original_evidence
            if active_stop:
                history = stopped_client.get(base + "tasks/history", params={
                    "site_id": stopped_scope["site_id"], "requested_launch_id": stopped.launch_id,
                }, headers=headers)
                assert history.status_code == 200, history.text
                assert history.json()["items"] == original_history
            if should_revoke:
                event_files = sorted(control.glob(f"unattended-resident-plan-{stopped.enrollment.site_id}-*.json"))
                events = [json.loads(path.read_bytes()) for path in event_files]
                assert [event["action"] for event in events] == ["START_PENDING", "ACTIVE", "STOP_REQUESTED", "REVOKED"]
                assert events[-1]["launch_id"] == stopped.launch_id
                assert events[-1]["previous_sha256"] == pending_stop.record_sha256
        if saved_read_failure or journal_read_failure:
            reopened = ProductRuntimeAdmission(stopped._selection, stopped.static_receipt, "d" * 32)
            reopened_scope = base_scope | {"launch_id": reopened.launch_id}
            if journal_read_failure:
                read_empty_journal = reopened.read_resident_plan_intent
                first_read = True

                def fail_until_empty_read():
                    nonlocal first_read
                    if first_read:
                        first_read = False
                        raise OSError("isolated revoked resident plan journal read failure")
                    return read_empty_journal()

                monkeypatch.setattr(reopened, "read_resident_plan_intent", fail_until_empty_read)
            with catalog.open_v2_persistent_catalog(
                reopened.enrollment, session_token="a" * 32, launch_id=reopened.launch_id,
                runtime_admission=reopened, live_static_enrollment=reopened.live_static_enrollment,
            ) as reopened_app, TestClient(reopened_app) as reopened_client:
                status = reopened_client.get(base + "unattended/status", params=reopened_scope, headers=headers)
                assert status.status_code == 200, status.text
                if journal_read_failure:
                    assert status.json()["cycle"]["fault"] == "RESIDENT_JOURNAL_READ_UNCONFIRMED"
                    no_intent_stop = reopened_client.post(stop_path, params=reopened_scope, headers=headers)
                    assert no_intent_stop.status_code == 200 and no_intent_stop.json()["state"] == "DRAINED", no_intent_stop.text
                    assert reopened_client.post(stop_path, params=reopened_scope, headers=headers).status_code == 200
                    status = reopened_client.get(base + "unattended/status", params=reopened_scope, headers=headers)
                    assert sorted(control.glob(f"unattended-resident-plan-{reopened.enrollment.site_id}-*.json")) == event_files
                assert status.json()["cycle"]["state"] == "IDLE"
                assert reopened.read_resident_plan_intent() is None
                assert len(actual_runs) == start_count and probe_evidence() == original_evidence
                _wait(lambda: reopened_app.state.probe_owned_shutdown() == "closed")
        return

    preview_target = refused.preview_target

    def reject_target(device_id, address_id):
        if (device_id, address_id) == ((44, 24) if heartbeat_targets else (11, 22)):
            raise PermissionError("synthetic preflight rejection")
        return preview_target(device_id, address_id)

    with monkeypatch.context() as rejected_preflight:
        rejected_preflight.setattr(refused, "preview_target", reject_target)
        with catalog.open_v2_persistent_catalog(
            refused.enrollment, session_token="a" * 32, launch_id=refused.launch_id,
            runtime_admission=refused, live_static_enrollment=refused.live_static_enrollment,
        ) as refused_app, TestClient(refused_app) as refused_client:
            cycle = refused_client.get(base + "unattended/status", params=refused_scope, headers=headers).json()["cycle"]
            assert cycle["rounds_started"] == 0
            assert "RESIDENT_UNATTENDED_RECOVERY_BLOCKED" in caplog.text
            assert len(actual_runs) == start_count
            assert refused.read_resident_plan_intent() == first_intent
            _wait(lambda: refused_app.state.probe_owned_shutdown() == "closed")

    reopened = ProductRuntimeAdmission(owned._selection, owned.static_receipt, "b" * 32)
    recovered_scope = base_scope | {"launch_id": reopened.launch_id}
    finite_owners = {}
    if channel_busy:
        from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
        from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

        budget = ResourceBudget()
        finite_owners["MR_CHANNEL_BUSY"] = ProductRuntimeMeshCoordinator(
            reopened, "MR_CHANNEL_BUSY", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
        )
    with ExitStack() as catalogs:
        def open_client(admission):
            app = catalogs.enter_context(catalog.open_v2_persistent_catalog(
                admission.enrollment, session_token="a" * 32, launch_id=admission.launch_id,
                runtime_admission=admission, live_static_enrollment=admission.live_static_enrollment,
                runtime_finite_owners=finite_owners if admission is reopened else None,
            ))
            return catalogs.enter_context(TestClient(app))

        def read_cycle(client, scope):
            response = client.get(base + "unattended/status", params=scope, headers=headers)
            assert response.status_code == 200, response.text
            return response.json()["cycle"]

        original_evidence = probe_evidence()
        claim_actions = ["RECOVERY_CLAIM"]
        if recovery_case == "mixed-interrupted":
            interrupted = ProductRuntimeAdmission(owned._selection, owned.static_receipt, "e" * 32)
            interrupted_scope = base_scope | {"launch_id": interrupted.launch_id}
            append_interrupted = interrupted.append_resident_plan_event

            def fail_activation(action, **kwargs):
                if action == "ACTIVE":
                    raise OSError("synthetic interruption before ACTIVE publication")
                return append_interrupted(action, **kwargs)

            monkeypatch.setattr(interrupted, "append_resident_plan_event", fail_activation)
            unconfirmed_client = open_client(interrupted)
            _wait(lambda: read_cycle(unconfirmed_client, interrupted_scope)["state"] == "FAILED")
            assert read_cycle(unconfirmed_client, interrupted_scope)["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED"
            claim = interrupted.read_resident_plan_intent()
            assert claim.action == "RECOVERY_CLAIM" and claim.launch_id == interrupted.launch_id
            assert claim.plan == first_intent.plan
            assert len(actual_runs) == start_count
            assert probe_evidence() == original_evidence
            _wait(lambda: unconfirmed_client.app.state.probe_owned_shutdown() == "closed")
            recovered_client = open_client(reopened)
            recovered_cycle = read_cycle(recovered_client, recovered_scope)
            assert recovered_cycle["state"] != "IDLE", recovered_cycle
            claim_actions.append("RECOVERY_CLAIM")
        elif recovery_case in {"heartbeat-claim-race", "quick-ping-claim-race"}:
            interrupted = ProductRuntimeAdmission(owned._selection, owned.static_receipt, "d" * 32)
            interrupted.append_resident_plan_event(
                "RECOVERY_CLAIM", plan=plan, syslog_revision=None, source_id=first_intent.source_id,
                generation_id=first_intent.generation_id, prior=first_intent,
            )
            superseded = ProductRuntimeAdmission(owned._selection, owned.static_receipt, "e" * 32)
            stale_scope = base_scope | {"launch_id": superseded.launch_id}
            original_append = superseded.append_resident_plan_event
            winner = []

            def activate_after_competing_recovery(action, **kwargs):
                if action == "ACTIVE":
                    # Keep the first worker at the activation gate while the next launch takes over.
                    assert superseded.read_resident_plan_intent() == kwargs["prior"]
                    assert len(actual_runs) == start_count
                    assert probe_evidence() == original_evidence
                    winner.append(open_client(reopened))
                    _wait(lambda: read_cycle(winner[0], recovered_scope)["rounds_completed"] == 1)
                return original_append(action, **kwargs)

            monkeypatch.setattr(superseded, "append_resident_plan_event", activate_after_competing_recovery)
            stale_client = open_client(superseded)
            recovered_client, = winner
            _wait(lambda: read_cycle(stale_client, stale_scope)["state"] == "FAILED")
            stale_cycle = read_cycle(stale_client, stale_scope)
            assert stale_cycle["fault"] == "RESIDENT_ADMISSION_UNCONFIRMED"
            winning_intent = reopened.read_resident_plan_intent()
            assert winning_intent.action == "ACTIVE" and winning_intent.launch_id == reopened.launch_id
            stopped = stale_client.post(base + "unattended/cycle/stop", params=stale_scope, headers=headers, json={
                "generation": stale_cycle["generation"],
            })
            assert stopped.status_code == 200, stopped.text
            _wait(lambda: stale_client.post(base + "unattended/stop", params=stale_scope, headers=headers).status_code == 200)
            assert reopened.read_resident_plan_intent() == winning_intent
            claim_actions.extend(["RECOVERY_CLAIM", "RECOVERY_CLAIM"])
        else:
            recovered_client = open_client(reopened)

        _wait(lambda: read_cycle(recovered_client, recovered_scope)["rounds_completed"] == 1)
        recovered = reopened.read_resident_plan_intent()
        assert recovered.action == "ACTIVE" and recovered.launch_id == reopened.launch_id
        assert recovered.plan == plan
        cycle = read_cycle(recovered_client, recovered_scope)
        assert cycle["rounds_started"] == cycle["rounds_completed"] == 1
        assert len(actual_runs) == 2 * start_count
        assert recovered_client.post(base + "unattended/start", params=recovered_scope, headers=headers, json=start_payload).status_code == 409

        tasks = recovered_client.get(base + "unattended/tasks", params=recovered_scope, headers=headers)
        assert tasks.status_code == 200, tasks.text
        quick_tasks = tasks.json()["quick_ping_batch_tasks"]
        assert len(quick_tasks) == int(selects_quick_ping)
        if selects_quick_ping:
            quick_task = quick_tasks[0]
            assert quick_task["state"] == "COMPLETED" and quick_task["native_outcome"] == "COMPLETED"
            quick_history = recovered_client.get(base + "quick-ping/batch/history", params=recovered_scope | {
                "task_id": str(quick_task["task_id"]), "session_id": str(quick_task["session_id"]),
            }, headers=headers)
            assert quick_history.status_code == 200, quick_history.text
            assert [fact["probe_sequence"] for fact in quick_history.json()["facts"]] == [0, 1, 2]

        heartbeat_items = recovered_client.get(
            base + "unattended/status", params=recovered_scope, headers=headers,
        ).json()["heartbeat_batch"]["items"]
        assert len(heartbeat_items) == len(heartbeat_targets)
        current_targets = []
        with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
            for item, target in zip(heartbeat_items, heartbeat_targets, strict=True):
                assert item["observed"] == 1 and item["state"] in {"COMPLETED", "PARTIAL"}
                fact = db.execute("SELECT * FROM heartbeat_facts WHERE run_id=?", (item["run_id"],)).fetchone()
                assert fact is not None and fact[2] == owned.enrollment.site_id
                assert (str(fact[5]), str(fact[6])) == (target["device_id"], target["address_id"])
                current_targets.append({**target, "role": fact[7], "source_id": str(fact[3]), "generation_id": str(fact[4])})
        if current_targets:
            current = recovered_client.post(
                base + "heartbeat/current", params=recovered_scope, headers=headers, json={"targets": current_targets},
            )
            assert current.status_code == 200, current.text
            assert [row["status"] for row in current.json()["current"]] == ["REPLY"] * len(current_targets)
        if recovery_case in {"local-revoke-failure", "local-revoke-uncertain"}:
            original_append = reopened.append_resident_plan_event
            stop_path = base + "unattended/cycle/stop"
            generation = cycle["generation"]
            evidence_before_stop = probe_evidence()

            def interrupt_revoke(action, **kwargs):
                if action != "REVOKED":
                    return original_append(action, **kwargs)
                if recovery_case == "local-revoke-uncertain":
                    original_append(action, **kwargs)
                raise OSError("injected local plan revoke interruption")

            def reach_revoke():
                result = recovered_client.post(stop_path, params=recovered_scope, headers=headers, json={"generation": generation})
                assert result.status_code in {202, 503}, result.text
                return result.status_code == 503

            with monkeypatch.context() as interrupted:
                interrupted.setattr(reopened, "append_resident_plan_event", interrupt_revoke)
                _wait(reach_revoke)

            pending = recovered_client.get(base + "unattended/status", params=recovered_scope, headers=headers).json()
            assert pending["state"] == "OPEN" and pending["terminal_for_launch"] is False
            assert pending["cycle"]["generation"] == generation and not pending["cycle"]["active"]
            assert pending["cycle"]["state"] == "STOPPING"
            assert pending["cycle"]["local_stop_pending"] and pending["cycle"]["local_stop_available"]
            assert pending["aggregate_start_available"] is False and "quick_ping" in pending["aggregate_reserved_owners"]
            if recovery_case == "local-revoke-failure":
                assert reopened.read_resident_plan_intent().action == "STOP_REQUESTED"
            else:
                assert reopened.read_resident_plan_intent() is None
            stale = recovered_client.post(stop_path, params=recovered_scope, headers=headers, json={"generation": generation + 1})
            assert stale.status_code == 409, stale.text
            assert recovered_client.post(base + "unattended/start", params=recovered_scope, headers=headers, json=start_payload).status_code == 409
            assert recovered_client.post(base + "quick-ping/start", params=recovered_scope, headers=headers, json=chosen).status_code == 409

            result = recovered_client.post(stop_path, params=recovered_scope, headers=headers, json={"generation": generation})
            assert result.status_code == 200, result.text
            stopped_cycle = result.json()["cycle"]
            assert stopped_cycle["state"] == "STOPPED" and stopped_cycle["generation"] == generation
            assert not stopped_cycle["local_stop_pending"] and not stopped_cycle["local_stop_available"]
            assert result.json()["aggregate_start_available"] is True
            assert len(actual_runs) == 2 * start_count and probe_evidence() == evidence_before_stop
        if channel_busy or recovery_case in {"active-revoke-failure", "active-revoke-uncertain"}:
            original_append = reopened.append_resident_plan_event
            attempted = []

            def fail_revoke(action, **kwargs):
                if action == "REVOKED":
                    status = recovered_client.get(base + "unattended/status", params=recovered_scope, headers=headers)
                    assert status.status_code == 200, status.text
                    assert status.json()["state"] == "DRAIN_PENDING", status.text
                    attempted.append(kwargs["prior"])
                    if recovery_case == "active-revoke-uncertain":
                        original_append(action, **kwargs)
                    raise OSError("injected resident plan revoke interruption")
                return original_append(action, **kwargs)

            def check_pending_stop():
                result = recovered_client.post(base + "unattended/stop", params=recovered_scope, headers=headers)
                assert result.status_code == 202, result.text
                if attempted:
                    assert result.json()["state"] == "DRAIN_PENDING", result.text
                    assert result.json()["terminal_for_launch"] is True
                return bool(attempted)

            with monkeypatch.context() as interrupted:
                interrupted.setattr(reopened, "append_resident_plan_event", fail_revoke)
                if channel_busy:
                    channel_scope = {"site_id": recovered_scope["site_id"], "requested_launch_id": reopened.launch_id}
                    owner = finite_owners["MR_CHANNEL_BUSY"]
                    with _hold_running_channel_busy_round(interrupted, reopened, owner, _pin, recovered_client,
                                                          channel_scope, headers) as (cycle_path, channel_cycle, stops, payload):
                        assert not reopened.collector_guard_drained
                        with pytest.raises(PermissionError, match="native guard busy"), reopened.hold_site(exclusive=True):
                            pytest.fail("a separate collector guard acquired while Channel Busy was running")
                        pending = recovered_client.post(base + "unattended/stop", params=recovered_scope, headers=headers)
                        assert pending.status_code == 202 and pending.json()["state"] == "DRAIN_PENDING", pending.text
                        assert pending.json()["terminal_for_launch"] and stops[1].is_set()
                        assert not attempted and owner.cycle.active
                        pending_intent = reopened.read_resident_plan_intent()
                        assert pending_intent.action == "STOP_REQUESTED" and pending_intent.plan == recovered.plan
                _wait(check_pending_stop)
                assert len(attempted) == 1 and attempted[0].action == "STOP_REQUESTED"
                if channel_busy:
                    assert attempted[0] == pending_intent
                expected_intent = None if recovery_case == "active-revoke-uncertain" else attempted[0]
                assert reopened.read_resident_plan_intent() == expected_intent
                status = recovered_client.get(base + "unattended/status", params=recovered_scope, headers=headers).json()
                assert status["state"] == "DRAIN_PENDING" and status["cycle"]["state"] == "STOPPED", status
                assert all(owner["drain"] == "DRAINED" for owner in status["owners"].values() if owner["configured"])

        _wait(lambda: recovered_client.post(base + "unattended/stop", params=recovered_scope, headers=headers).status_code == 200)
        assert recovered_client.get(base + "unattended/status", params=recovered_scope, headers=headers).json()["state"] == "DRAINED"
        assert reopened.read_resident_plan_intent() is None
        event_files = sorted(control.glob(f"unattended-resident-plan-{owned.enrollment.site_id}-*.json"))
        lifecycle = [json.loads(path.read_bytes())["action"] for path in event_files]
        assert lifecycle == ["START_PENDING", "ACTIVE", *claim_actions, "ACTIVE", "STOP_REQUESTED", "REVOKED"]
        assert recovered_client.get(base + "unattended/status", params=recovered_scope, headers=headers).json()["cycle"]["state"] == "STOPPED"
        assert reopened.collector_guard_drained
        if channel_busy:
            stopped = recovered_client.get(cycle_path, params=channel_scope, headers=headers)
            assert stopped.status_code == 200, stopped.text
            assert stopped.json()["state"] == "stopped" and stopped.json()["cycle_id"] == channel_cycle["cycle_id"]
            assert stopped.json()["target"] == channel_cycle["target"] and len(stops) == 2
            first = channel_cycle["last"]
            readback_scope = channel_scope | {
                key: channel_cycle["target"][key] for key in ("device_id", "address_id", "role")
            } | {"session_id": first["session_id"], "receipt_sha256": first["raw_receipt_sha256"]}
            result_uri = base + f"history-index/mr-channel-busy/{first['task_id']}/result"
            verified = recovered_client.get(result_uri, params=readback_scope, headers=headers)
            assert verified.status_code == 200, verified.text
            assert verified.json()["operation"] == "MR_CHANNEL_BUSY"
            assert [row["radio"] for row in verified.json()["command"]["observations"]] == [2, 2]
            raw = recovered_client.get(result_uri + "/raw", params=readback_scope, headers=headers)
            assert raw.status_code == 200 and raw.content == payload
            assert raw.headers["x-netconsole-raw-receipt-sha256"] == first["raw_receipt_sha256"]

    raw_files = [path for path in (leaf / "raw").rglob("*") if path.is_file()]
    assert raw_files
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (2 * len(heartbeat_targets),)
    for item, target in zip(heartbeat_items, heartbeat_targets, strict=True):
        assert_synthetic_heartbeat_identity(leaf, item["run_id"], [(int(target["device_id"]), int(target["address_id"]))])


@pytest.mark.parametrize("optical_failure", ["missing", "busy", "corrupt"])
def test_cold_resident_recovery_keeps_verified_stop_when_optical_is_unavailable(
    monkeypatch, optical_failure,
):
    import ast
    import inspect
    import sqlite3
    from threading import Lock
    from types import SimpleNamespace
    from unittest.mock import Mock

    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend import v2_product_runtime_resident_plan as journal

    # Execute the checked-in Catalog startup closure with replaced owner
    # boundaries; do not start Catalog, open a site or schedule recovery work.
    module = ast.parse(inspect.getsource(catalog))
    recover = next(node for node in ast.walk(module) if isinstance(node, ast.FunctionDef)
                   and node.name == "recover_resident_unattended_plan")
    wrapper = ast.parse('''
    def run(runtime_admission, app, site, shutdown_lock, confirm_resident_revoke_locked, start_unattended_plan):
        resident_cycle_launch_id = resident_stop_pending = resident_recovery_fault = None
        resident_dedicated_owners = ()
        resident_uncertain_prior = None
        recover_resident_unattended_plan()
        return resident_stop_pending, resident_cycle_launch_id, resident_recovery_fault
    '''.replace("\n    ", "\n"))
    wrapper.body[0].body.insert(-2, recover)
    namespace = vars(catalog).copy()
    exec(compile(ast.fix_missing_locations(wrapper), catalog.__file__, "exec"), namespace)  # noqa: S102

    launch = "a" * 32
    intent = ResidentPlanIntent(
        action="STOP_REQUESTED", sequence=3, plan={**_PLAN, catalog.OPTICAL_PLAN_FIELD: ({"device_id": 10},)},
        plan_digest="1" * 64, syslog_revision=None, source_id=_SOURCE_ID, generation_id=_GENERATION_ID,
        launch_id=launch, record_sha256="2" * 64, stop_reason="PAUSE",
    )
    runtime = SimpleNamespace(launch_id="b" * 32, read_resident_plan_intent=Mock(return_value=intent))
    monkeypatch.setattr(journal, "recover_staged_switch_syslog_revocation", Mock())
    state = SimpleNamespace()
    if optical_failure != "missing":
        if optical_failure == "busy":
            error = sqlite3.OperationalError("database is locked")
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        else:
            error = ValueError("corrupt optical parent")
        state.recover_resident_optical = Mock(side_effect=error)
    revoke, start = Mock(), Mock()
    pending, owner_launch, fault = namespace["run"](
        runtime, SimpleNamespace(state=state), SimpleNamespace(site_id=7), Lock(), revoke, start,
    )
    runtime.read_resident_plan_intent.assert_called_once_with()
    if optical_failure != "missing":
        state.recover_resident_optical.assert_called_once_with(intent)
    revoke.assert_not_called()
    start.assert_not_called()
    assert owner_launch == launch
    assert fault == "RESIDENT_OPTICAL_RECOVERY_BLOCKED"
    assert pending is intent, pending
