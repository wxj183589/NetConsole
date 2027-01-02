"""Expired orchestration commands must not stop a recovered active run."""
from datetime import datetime
from types import SimpleNamespace
import threading

import pytest

from netconsole.services.ground_unattended.schedule import schedule_window
from netconsole.services.ground_unattended.supervisor import GroundUnattendedSupervisor
from netconsole.services.ground_unattended.task_scheduler import GroundTaskScheduler


@pytest.mark.parametrize("operation", [
    None,
    {"run_id": "previous-run", "operation_state": "PENDING"},
    {"run_id": "active-run", "operation_state": "COMPLETED"},
    {"run_id": "active-run", "operation_state": "FAILED"},
])
def test_expired_stop_queue_does_not_replace_recovered_active_run(operation):
    persisted = {"run_id": "active-run", "operation_state": "PENDING"}
    supervisor, run, writes = _supervisor(persisted)
    supervisor.request("stop", operation_id="old-stop")
    # Recovery resolves the durable operation before the old queue drains.
    persisted.clear()
    persisted.update(operation or {})
    # Resume processing at a synthetic time inside the unattended window.
    supervisor._now = lambda: datetime.fromisoformat("2027-01-02T09:00:00+08:00")
    assert schedule_window(supervisor._now(), "07:00", "23:00", "Asia/Shanghai").active
    assert supervisor.task_scheduler.run_once("GROUND_ORCHESTRATION") is not None
    supervisor._handle_commands()
    assert run["state"] == "RUNNING"
    assert writes == []
    assert supervisor._manual_start is True
    assert supervisor.task_scheduler.run_once("GROUND_ORCHESTRATION") is None


@pytest.mark.parametrize("state", ["PENDING", "RUNNING"])
def test_current_stop_queue_remains_actionable(state):
    supervisor, run, writes = _supervisor({"run_id": "active-run", "operation_state": state})
    supervisor.request("stop", archive=True, operation_id="current-stop")
    supervisor.task_scheduler.run_once("GROUND_ORCHESTRATION")
    supervisor._handle_commands()
    assert run["state"] == "STOPPING"
    assert run["requested_action"] == "stop_and_archive"
    assert [kind for kind, _ in writes] == ["operation", "run"]


def test_unbound_internal_stop_remains_actionable():
    supervisor, run, writes = _supervisor(None)
    supervisor.request("stop")
    supervisor.task_scheduler.run_once("GROUND_ORCHESTRATION")
    supervisor._handle_commands()
    assert run["state"] == "STOPPING"
    assert [kind for kind, _ in writes] == ["run"]


def _supervisor(operation):
    run = {"run_id": "active-run", "state": "RUNNING"}
    writes = []
    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor.site_id = "synthetic-site"
    supervisor._lock = threading.RLock()
    supervisor._wake_event = threading.Event()
    supervisor._commands = []
    supervisor._manual_start = True
    supervisor.task_scheduler = GroundTaskScheduler()

    def update_run(run_id, **values):
        assert run_id == "active-run"
        run.update(values)
        writes.append(("run", values))

    supervisor.repository = SimpleNamespace(
        get_active_run=lambda: run,
        get_operation=lambda _operation_id: operation,
        update_operation=lambda _operation_id, **values: writes.append(("operation", values)),
        update_run=update_run,
    )
    return supervisor, run, writes
