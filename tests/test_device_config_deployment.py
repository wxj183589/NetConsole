from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from netconsole.models.device import Device
from netconsole.core.paths import PathResolver
from netconsole.services import device_config_deployment as deployment
from netconsole.services import device_task_service as tasks
from netconsole.services.job_center.job_context import JobContext


PORTS = ("Ten-GigabitEthernet1/0/51", "Ten-GigabitEthernet1/0/52")
COMMANDS = tuple(command for name in PORTS for command in (f"interface {name}", "description Stage42", "quit"))


@pytest.mark.parametrize("commands", [
    ("save force",), ("reload",), ("interface Vlan-interface1", "description test", "quit"),
    ("interface GigabitEthernet1/0/1", "shutdown", "quit"),
    ("interface GigabitEthernet1/0/1", "description test", "quit", "local-user user"),
])
def test_config_plan_refuses_unsupported_operations(commands):
    with pytest.raises(ValueError):
        deployment.ComwareConfigAdapter.plan(commands)


@pytest.mark.parametrize("failure", ["backup-error", "wrong-device", "configuration-drift", "missing-file"])
def test_deployment_requires_matching_running_backup(tmp_path, monkeypatch, failure):
    device = Device(primary_address="192.0.2.25")
    expires = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    preview = {"baseline": {"sha256": "confirmed"}}
    context = JobContext("deploy", "config_deploy", {"template": {
        "deployment_plans": {str(device.device_uuid): preview}, "deployment_expires_at": expires,
    }}, None, None, PathResolver(data_root=tmp_path))

    def backup(_context):
        if failure == "backup-error":
            raise RuntimeError("backup unavailable")
        return {
            "device_uuid": "other" if failure == "wrong-device" else device.device_uuid,
            "snapshot_ids": [1],
            "snapshot_versions": [{
                "id": 1, "type": "running",
                "content_sha256": "drift" if failure == "configuration-drift" else "confirmed",
                "file_sha256": None if failure == "missing-file" else "file-hash",
            }],
        }

    def apply(*_args, **_kwargs):
        pytest.fail("unsafe plan reached configuration execution")

    monkeypatch.setattr(tasks, "deployment_changes", lambda *_args: None)
    monkeypatch.setattr(tasks, "config_web_snapshot_fetch", backup)
    monkeypatch.setattr(tasks, "run_lab_deployment", apply)
    with pytest.raises((ValueError, RuntimeError), match="运行态备份|backup unavailable"):
        tasks._collect_device(context, "demo", "config_deploy", device, None, COMMANDS)


@dataclass
class Lab:
    failure: str
    values: dict

    def read(self, _connection, _changes):
        return {"identity": {"model": "S6850", "host_key_sha256": "lab"},
                "values": dict(self.values), "sha256": repr(self.values)}

    def write(self, _connection, change):
        if change.value is None and self.failure == "rollback-fails":
            raise TimeoutError("rollback connection dropped")
        if change.value is None:
            self.values[change.interface] = None
            return
        if change.interface == PORTS[1] and self.failure == "before-second":
            raise TimeoutError("second write unavailable")
        self.values[change.interface] = change.value
        if change.interface == PORTS[1] and self.failure in {"lost-ack", "rollback-fails"}:
            raise TimeoutError("response dropped after write")
        if change.interface == PORTS[1] and self.failure == "different-state":
            self.values[change.interface] = "operator change"


@pytest.mark.parametrize(("failure", "expected"), [
    ("before-second", "ROLLBACK_SUCCEEDED"),
    ("lost-ack", "ROLLBACK_SUCCEEDED"),
    ("rollback-fails", "ROLLBACK_FAILED"),
    ("different-state", "ROLLBACK_BLOCKED"),
])
def test_reconnect_and_verify_before_restoring(tmp_path, monkeypatch, failure, expected):
    device = Device(primary_address="192.0.2.25")
    context = SimpleNamespace(paths=SimpleNamespace(data_root=tmp_path), check_cancelled=lambda: None)
    env = Lab(failure, dict.fromkeys(PORTS))
    sessions = []
    monkeypatch.setattr(deployment, "_validate_target", lambda *_args: None)
    monkeypatch.setattr(deployment.ComwareConfigAdapter, "read", lambda _, *args: env.read(*args))
    monkeypatch.setattr(deployment.ComwareConfigAdapter, "write", lambda _, *args: env.write(*args))

    def connect(_device, callback, **kwargs):
        sessions.append(kwargs["check_cancelled"])
        return callback(None, None)

    monkeypatch.setattr(deployment, "run_netmiko_with_retry", connect)
    preview = deployment.run_lab_deployment(context, "demo", device, COMMANDS)["deployment"]
    outcome = deployment.run_lab_deployment(context, "demo", device, COMMANDS, preview=preview)

    assert outcome["status"] == "failed"
    assert outcome["deployment"]["rollback_status"] == expected
    assert sessions[-1] is None
    if expected == "ROLLBACK_SUCCEEDED":
        assert env.values == dict.fromkeys(PORTS)


def test_interrupted_write_is_recovered_without_replaying_deployment(tmp_path, monkeypatch):
    device = Device(primary_address="192.0.2.25")
    context = SimpleNamespace(paths=SimpleNamespace(data_root=tmp_path), check_cancelled=lambda: None)
    fixture = Lab("", dict.fromkeys(PORTS))
    writes = []
    monkeypatch.setattr(deployment, "_validate_target", lambda *_args: None)
    monkeypatch.setattr(deployment.ComwareConfigAdapter, "read", lambda _, *args: fixture.read(*args))

    def write(_adapter, connection, change):
        writes.append(change)
        fixture.write(connection, change)

    monkeypatch.setattr(deployment.ComwareConfigAdapter, "write", write)
    monkeypatch.setattr(deployment, "run_netmiko_with_retry", lambda _device, operation, **_: operation(None, None))
    confirmed = deployment.run_lab_deployment(context, "demo", device, COMMANDS)["deployment"]
    fixture.values[PORTS[0]] = "Stage42"

    for _ in range(2):
        result = deployment.run_lab_deployment(
            context, "demo", device, COMMANDS, preview=confirmed, interrupted={PORTS[0]},
        )
        assert result["status"] == "failed"
        assert result["deployment"]["rollback_status"] == "ROLLBACK_SUCCEEDED"
    assert writes == [deployment.ConfigChange(PORTS[0], None)]


def test_scheduler_submits_one_recovery_after_worker_exit(tmp_path, monkeypatch):
    paths = PathResolver(data_root=tmp_path)
    journal = paths.config_center_root("demo") / "deployment" / "device.json"
    journal.parent.mkdir(parents=True)
    journal.write_text(json.dumps({
        "task_id": "original", "device_uuid": "fixture-device", "phase": "WRITE_PENDING",
    }), encoding="utf-8")
    snapshots = {"original": SimpleNamespace(
        task_id="original", task_type=tasks.DEVICE_TASK_TYPE, owner=tasks.DEVICE_TASK_OWNER, status="RUNNING",
    )}
    launched = []

    def launch(job):
        launched.append(job)
        snapshots[job.job_id] = SimpleNamespace(status="RUNNING")

    monkeypatch.setattr(tasks, "deployment_enabled", lambda: True)
    service = tasks.DeviceTaskApplicationService(
        SimpleNamespace(paths=paths, repository=lambda _site: snapshots),
        SimpleNamespace(start_job=launch),
    )
    service.dispatch_schedules("demo")
    assert launched == []
    snapshots["original"].status = "FAILED"
    service.dispatch_schedules("demo")
    service.dispatch_schedules("demo")
    assert len(launched) == 1
    assert launched[0].parent_task_id == "original"
    assert launched[0].params["device_uuids"] == ["fixture-device"]
    assert "commands" not in launched[0].params
