from contextlib import closing
import json
import sqlite3

import pytest

from netconsole.application.rail_transit import (
    v2_persistent_quick_ping_facts as facts,
    v2_persistent_quick_ping_native as native,
    v2_persistent_quick_ping_raw as raw,
    v2_persistent_quick_ping_raw_provision as provision,
    v2_persistent_quick_ping_runner as runner,
)
from netconsole.backend import electron_integer_quick_ping as desktop
from netconsole.backend import v2_product_runtime_resident_plan as resident
from netconsole.backend.v2_product_quick_ping_batch import ProductQuickPingBatch
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.repositories import v2_resident_probe_execution as executions
from test_v2_persistent_collector_lease import _RAW_TIME, enrolled  # noqa: F401
from test_v2_product_runtime_heartbeat import runtime_site_fixture
from test_v2_product_runtime_syslog import _use_synthetic_resident_plan_files


@pytest.fixture
def active_probe(monkeypatch, tmp_path, enrolled):  # noqa: F811
    runtime, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    _use_synthetic_resident_plan_files(monkeypatch)
    monkeypatch.setattr(resident, "_protected_profile", protected)
    for module in (facts, raw, provision, runner):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (resident, raw, provision):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(desktop, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(native, "runtime_mode", lambda: desktop.RuntimeMode.DESKTOP)
    runtime.register_local_source(11, 22)
    with runtime.hold_site() as (site, _, _), runtime.hold_local_source(site) as source:
        provenance = {"source_id": source.source_id, "generation_id": source.generation_id}
    scope = dict(plan={
        "site_id": runtime.enrollment.site_id, "syslog_enabled": False, "period_seconds": 60,
        "quick_ping": [{"device_id": 11, "address_id": 22}], "heartbeat": [], "mr_mesh_link": [],
    }, syslog_revision=None, **provenance)
    pending = runtime.append_resident_plan_event("START_PENDING", **scope)
    active = runtime.append_resident_plan_event("ACTIVE", **scope, prior=pending)
    return runtime, leaf, control, scope, active


def test_resident_quick_ping_batch_links_exact_task_and_standalone_batch_stays_independent(monkeypatch, active_probe):
    runtime, leaf, _, _, active = active_probe
    launched = []

    class Child:
        def __init__(self, target):
            self.target = target

        def records(self):
            for sequence in range(3):
                response = {"resp": {"host": self.target, "seq": sequence, "size": 72, "rtt": 0.1}}
                yield json.dumps(response).encode(), _RAW_TIME, 100
            summary = {"summary": {"host": self.target, "xmt": 3, "rcv": 3, "loss": 0}}
            yield json.dumps(summary).encode(), "2026-12-21T00:01:01.123+08:00", 100

        def request_stop(self):
            pytest.fail("completed synthetic Quick Ping must not be cancelled")

        def finish(self):
            return 0

    def spawn(target, *_):
        launched.append(target)
        return Child(target)

    monkeypatch.setattr(native, "_spawn_desktop", spawn)
    scheduler = CollectionScheduler(max_active=1)
    batch = ProductQuickPingBatch(runtime, scheduler, lease_active=lambda: True)
    payload = {"targets": [{"device_id": "11", "address_id": "22"}]}
    try:
        resident_result = batch.start(payload, resident_execution=executions.ResidentProbeExecution(active, 3))
        ordinary_result = batch.start(payload)
    finally:
        scheduler.shutdown()

    target = runtime.preview_target(11, 22)
    assert launched == [target.address, target.address]
    assert resident_result["status"] == ordinary_result["status"] == "completed"
    resident_item, = resident_result["items"]
    ordinary_item, = ordinary_result["items"]
    task, session = int(resident_item["task_id"]), int(resident_item["session_id"])
    ordinary_task, ordinary_session = int(ordinary_item["task_id"]), int(ordinary_item["session_id"])
    assert (task, session) != (ordinary_task, ordinary_session)
    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        assert db.execute("SELECT * FROM resident_probe_executions").fetchall() == [(
            task, session, runtime.launch_id, active.sequence, active.record_sha256, 3, "QUICK_PING", None, 1,
            active.source_id, active.generation_id, 11, 22, target.role,
        )]
        assert db.execute("SELECT task_id,session_id,launch_id FROM quick_ping_runtime_origins ORDER BY task_id").fetchall() == [
            (task, session, runtime.launch_id), (ordinary_task, ordinary_session, runtime.launch_id),
        ]
    with closing(sqlite3.connect(leaf / "history.sqlite3")) as db:
        assert db.execute("SELECT task_id,session_id,outcome FROM collection_history_index ORDER BY task_id").fetchall() == [
            (task, session, "OBSERVED"), (ordinary_task, ordinary_session, "OBSERVED"),
        ]


@pytest.mark.parametrize("failure", ["stopped-activation", "write-rollback"])
def test_resident_quick_ping_links_or_rolls_back_all_durable_admission(monkeypatch, active_probe, failure):
    runtime, leaf, control, scope, active = active_probe
    execution = executions.ResidentProbeExecution(active, 1)
    if failure == "stopped-activation":
        runtime.append_resident_plan_event("STOP_REQUESTED", **scope, prior=active)
        expected, message = PermissionError, "activation changed"
    else:
        record = executions.record_resident_probe_admission

        def fail_after_insert(db, execution, admission):
            record(db, execution, admission)
            assert db.execute(
                "SELECT session_id FROM resident_probe_executions WHERE task_id=?", (admission.task_id,),
            ).fetchone() == (admission.session_id,)
            raise sqlite3.IntegrityError("injected resident binding failure")

        monkeypatch.setattr(executions, "record_resident_probe_admission", fail_after_insert)
        expected, message = sqlite3.IntegrityError, "injected resident binding failure"
    with pytest.raises(expected, match=message):
        runtime.prepare_quick_ping(11, 22, resident_execution=execution)

    with closing(sqlite3.connect(leaf / "tasks.sqlite3")) as db:
        for table in ("tasks", "sessions", "collection_admissions", "quick_ping_admissions"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
        optional_tables = db.execute("""SELECT name FROM sqlite_schema WHERE name IN
            ('quick_ping_runtime_origins', 'resident_probe_executions')""").fetchall()
        for table, in optional_tables:
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
    assert not tuple((leaf / "raw" / "quick_ping").glob("task-*"))
    assert not tuple(control.glob("quick-ping-runtime-*.proof"))
