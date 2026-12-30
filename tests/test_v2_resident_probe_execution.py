from contextlib import closing
import sqlite3
from time import time_ns

import pytest

from netconsole.backend import v2_product_runtime_resident_plan as resident
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.repositories.v2_persistent_collection_tasks import (
    _insert_collection_admission,
    _tasks_transaction,
    _validate_scope,
    finish_collection_task,
)
from netconsole.repositories.v2_persistent_collector_source import _validate
from netconsole.repositories.v2_resident_probe_execution import (
    ResidentProbeExecution,
    record_resident_probe_admission,
)
from test_v2_ground_switch_launch import enable_resident_journal
from test_v2_persistent_collector_lease import enrolled  # noqa: F401
from test_v2_product_runtime_heartbeat import runtime_site_fixture


@pytest.fixture
def resident_probe_plan(monkeypatch, tmp_path, enrolled):  # noqa: F811
    owner, _, _, _, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    monkeypatch.setattr(resident, "_protected_profile", protected)
    enable_resident_journal(monkeypatch)
    owner.register_local_source(11, 22)
    target = {"device_id": 11, "address_id": 22}
    plan = {"site_id": owner.enrollment.site_id, "period_seconds": 20, "syslog_enabled": False,
            "quick_ping": [target], "heartbeat": [target], "mr_mesh_link": []}
    with owner.hold_site() as (site, _, __), owner.hold_local_source(site) as source:
        identity = {"source_id": source.source_id, "generation_id": source.generation_id}
    pending = owner.append_resident_plan_event("START_PENDING", plan=plan, syslog_revision=None, **identity)
    active = owner.append_resident_plan_event("ACTIVE", plan=plan, syslog_revision=None, prior=pending, **identity)
    return owner, ResidentProbeExecution(active, 7), identity


def admit_resident_probes(owner, execution, identity):
    def admit(site, operation, run_id):
        values = _validate_scope(site, operation, None, *identity.values(), 11, 22, "BACKUP")
        with _tasks_transaction(site) as db:
            item = _insert_collection_admission(db, values, operation, "BACKUP", time_ns())
            record_resident_probe_admission(db, execution, item, run_id=run_id)
        return item

    with owner.hold_site() as (site, _, __), site.transaction_guard():
        execution.require_current(owner)
        ping = admit(site, "QUICK_PING", None)
        heartbeat = admit(site, "HEARTBEAT", 42)
        with pytest.raises(sqlite3.IntegrityError):
            admit(site, "HEARTBEAT", 43)
        for item in (ping, heartbeat):
            finish_collection_task(site, item, outcome="CANCELLED", error_code="STOPPED_BEFORE_DISPATCH")
    return ping, heartbeat


def test_resident_probe_bindings_rollback_duplicate_admission(resident_probe_plan):
    owner, execution, identity = resident_probe_plan
    ping, heartbeat = admit_resident_probes(owner, execution, identity)
    with owner.hold_site() as (site, _, __), closing(site._open("tasks")) as db:
        assert db.execute("SELECT task_id FROM tasks ORDER BY task_id").fetchall() == [(ping.task_id,), (heartbeat.task_id,)]
        assert db.execute("SELECT session_id FROM sessions ORDER BY session_id").fetchall() == [
            (ping.session_id,), (heartbeat.session_id,),
        ]
        assert db.execute("SELECT task_id,session_id,run_id FROM resident_probe_executions ORDER BY task_id").fetchall() == [
            (ping.task_id, ping.session_id, None), (heartbeat.task_id, heartbeat.session_id, 42),
        ]


def test_resident_probe_bindings_pass_closed_tasks_validation_after_restart(resident_probe_plan):
    owner, execution, identity = resident_probe_plan
    ping, heartbeat = admit_resident_probes(owner, execution, identity)
    reopened = ProductRuntimeAdmission(owner._selection, owner.static_receipt, "e" * 32)
    with pytest.raises(PermissionError, match="activation changed"):
        execution.require_current(reopened)
    with reopened.hold_site() as (site, _, __), closing(site._open("tasks")) as db:
        _validate(db, site.site_id, "tasks")
        assert db.execute("SELECT task_id FROM resident_probe_executions ORDER BY task_id").fetchall() == [
            (ping.task_id,), (heartbeat.task_id,),
        ]
