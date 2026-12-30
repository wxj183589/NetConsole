"""Verify the original pre-Raw Quick Ping task before resuming a saved switch plan."""

from contextlib import closing
import sqlite3

import pytest

from netconsole.backend import v2_product_runtime_quick_ping_recovery as quick_ping
from netconsole.backend import v2_product_runtime_resident_plan as resident
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.repositories.v2_ground_switch_dispatch_origins import (
    create_ground_switch_cycle_origin, read_ground_switch_cycle_origin,
)
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite
from netconsole.repositories.v2_persistent_unattended_plan import save_unattended_plan
from netconsole.repositories.v2_product_runtime_targets import admit_runtime_quick_ping
from test_v2_persistent_collector_lease import enrolled  # noqa: F401
from test_v2_product_runtime_heartbeat import runtime_site_fixture
from test_v2_product_runtime_syslog import _use_synthetic_resident_plan_files


@pytest.mark.parametrize(("case", "reason"), [
    ("exact", None),
    ("missing_origin", "differs from the original writer"),
    ("wrong_task_binding", "differs from its original Task binding"),
    ("unexpected_history", "existing or unconfirmed History evidence"),
    ("late_raw", "already has a Raw allocation"),
    ("late_control_evidence", "already has CONTROL evidence"),
    ("replacement_admission", "differs from the original writer"),
])
def test_switch_plan_recovery_requires_exact_abandoned_quick_ping(monkeypatch, tmp_path, enrolled, case, reason):  # noqa: F811
    owned, leaf, control, _, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, extra_devices=True)
    owned.register_local_source(11, 22)
    _use_synthetic_resident_plan_files(monkeypatch)
    monkeypatch.setattr(resident, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(resident, "_protected_profile", protected)
    switch_targets = [{"device_id": 44, "address_id": 24, "role": "PRIMARY", "address": "192.0.2.4",
                       "operation": "SWITCH_PORT_INVENTORY"}]
    plan = {"site_id": owned.enrollment.site_id, "syslog_enabled": False, "period_seconds": 3600,
            "quick_ping": [{"device_id": 11, "address_id": 22}], "heartbeat": [], "mr_mesh_link": [],
            "switch_targets": switch_targets}
    mutable = PersistentIntegerSite(leaf.parent, owned.enrollment.site_id)
    line = mutable.register_organization("fixture line", "line")
    mutable.register_site_profile("fixture site", line)
    save_unattended_plan(mutable, plan, None)
    target = owned.allocate_target(11, 22)
    identity = dict(source_id=target.source_id, generation_id=target.generation_id)
    scope = dict(plan=plan, syslog_revision=None, **identity)
    cycle_id = "d" * 32
    with owned.hold_site() as (site, _, __):
        create_ground_switch_cycle_origin(site, launch_id=owned.launch_id, cycle_id=cycle_id, targets=switch_targets,
                                          **identity)
    pending = owned.append_resident_plan_event("START_PENDING", **scope, switch_cycle_id=cycle_id)
    active = owned.append_resident_plan_event("ACTIVE", **scope, prior=pending)
    with owned.hold_site() as (site, _, __):
        _, admitted = admit_runtime_quick_ping(site, target, runtime_launch_id=owned.launch_id)

    cold = ProductRuntimeAdmission(owned._selection, owned._receipt, "b" * 32,
                                   recovered_writer_launch_id=owned.launch_id)
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db, db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (admitted.task_id,)).fetchone() == (
            "PREPARATION_ABANDONED",
        )
        if case == "missing_origin":
            db.execute("DELETE FROM quick_ping_runtime_origins WHERE task_id=?", (admitted.task_id,))
        if case == "wrong_task_binding":
            db.execute("UPDATE quick_ping_admissions SET address_id=24 WHERE session_id=?", (admitted.session_id,))
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db, db:
        assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)
        if case == "unexpected_history":
            db.execute(
                """INSERT INTO collection_history_index(task_id,session_id,site_id,operation,source_id,generation_id,
                       device_id,address_id,role,observed_at_ns,outcome) VALUES (?, ?, ?, 'QUICK_PING', ?, ?, ?, ?, ?, 1, 'CANCELLED')""",
                (admitted.task_id, admitted.session_id, admitted.site_id, target.source_id, target.generation_id,
                 target.device_id, target.address_id, target.role),
            )
    folder = leaf / "raw" / "quick_ping" / f"task-{admitted.task_id}-session-{admitted.session_id}"
    assert not folder.exists()
    assert not list(control.glob("quick-ping-runtime-*.proof"))
    proof = control / quick_ping._origin_name(admitted.site_id, owned.launch_id, admitted.task_id, admitted.session_id)
    if case in {"late_raw", "late_control_evidence"}:
        pin = quick_ping._pin_raw_object

        def publish_after_missing_capture(root, path, held, **kwargs):
            if path == folder.parent:
                if case == "late_raw":
                    folder.mkdir(parents=True)
                    (folder / "1.raw").write_bytes(b"partial allocation")
                else:
                    proof.write_bytes(b"unconfirmed origin evidence")
                raise FileNotFoundError(path)
            return pin(root, path, held, **kwargs)

        monkeypatch.setattr(quick_ping, "_pin_raw_object", publish_after_missing_capture)

    if case in {"exact", "replacement_admission"}:
        resident.verify_resident_switch_recovery(cold, active)
        successor_cycle = "e" * 32
        with cold.hold_site() as (site, _, __):
            create_ground_switch_cycle_origin(site, launch_id=cold.launch_id, cycle_id=successor_cycle,
                                              targets=switch_targets, **identity)
            if case == "replacement_admission":
                admit_runtime_quick_ping(site, target, runtime_launch_id=cold.launch_id)
    if reason is None:
        claim = cold.append_resident_plan_event("RECOVERY_CLAIM", **scope, prior=active, switch_cycle_id=successor_cycle)
        successor = cold.append_resident_plan_event("ACTIVE", **scope, prior=claim)
        assert (successor.launch_id, successor.switch_cycle_id) == (cold.launch_id, successor_cycle)
        assert cold.read_resident_plan_intent() == successor
        with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
            assert db.execute("SELECT count(*) FROM collection_history_index").fetchone() == (0,)
        assert not folder.exists() and not proof.exists()
    elif case == "replacement_admission":
        with pytest.raises(PermissionError, match=reason):
            cold.append_resident_plan_event("RECOVERY_CLAIM", **scope, prior=active, switch_cycle_id=successor_cycle)
        assert cold.read_resident_plan_intent() == active
    else:
        with pytest.raises(PermissionError, match=reason):
            resident.verify_resident_switch_recovery(cold, active)
        assert cold.read_resident_plan_intent() == active
    with cold.hold_site() as (site, _, __):
        origin = read_ground_switch_cycle_origin(site, launch_id=owned.launch_id, cycle_id=cycle_id)
    assert (origin.closed_at_ns is not None) is (case in {"exact", "replacement_admission"})
