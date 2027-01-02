"""Isolated M21 worker tests using synthetic decoded text and no network."""
import hashlib
import json
from uuid import UUID
from types import SimpleNamespace

import pytest

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.repositories.config_snapshot_repository import ConfigSnapshotRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import config_lifecycle_service as service
from netconsole.services.config_collection_web_service import ConfigCollectionApplicationService
from netconsole.services.job_center.worker_protocol import encode_event_bytes
from netconsole.services.job_center.task_application_service import TaskApplicationService
from netconsole.services.job_center.job_runner import JobRunner


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("outcome", ["incomplete", "unrecognized", "empty", "cancel", "storage_error", "publish_saved_error", "repeat"])
def test_config_fetch_keeps_receipts_and_prior_versions(tmp_path, monkeypatch, outcome):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "isolated")
    site_id = "demo"
    db = Database(paths.site_db_path(site_id))
    db.initialize()
    device = DeviceRepository(db).create(Device(
        name="TEST-SW", device_uuid=Device.new_uuid(), primary_address="192.0.2.40",
        device_vendor="H3C", device_type="SW",
    ))
    repo = ConfigSnapshotRepository(db)
    site = paths.site_dir(site_id)
    raw_dir = paths.config_center_root(site_id)
    tasks = TaskApplicationService(paths=paths, site_name=site_id)
    class InProcessWorker:
        def start_job(self, job, **_kwargs):
            launch = tasks.prepare(job)
            tasks.mark_running(job.job_id)
            worker_result = JobRunner().run(launch.job, should_cancel=lambda: cancelled)
            tasks.feed_stdout(job.job_id, encode_event_bytes(worker_result.to_event()))
            tasks.complete(job.job_id, 2 if worker_result.cancelled else 0 if worker_result.ok else 1)
            return job.job_id
    application = ConfigCollectionApplicationService(paths, tasks, InProcessWorker())
    def fetch():
        ref, = application.submit_collection(site_id, "fetch", [device.id])
        return application.get_task(site_id, ref.id)
    monkeypatch.setattr(service.netmiko_connection, "run_netmiko_with_retry",
                        lambda _device, operation, **_kw: operation(None, SimpleNamespace(protocol="fixture")))
    first = True
    cancelled = False
    prior_logs = set()
    received = []

    def reply(_connection, command, **_kw):
        nonlocal cancelled
        if command != service.SCREEN_LENGTH_COMMAND:
            (log,) = set(raw_dir.rglob("*.log")) - prior_logs
            # The prior response is on disk *before* the next fake device call.
            meta = [json.loads(line) for line in log.with_suffix(".jsonl").read_text().splitlines()]
            assert [r["command"] for r in meta] == received
            assert all("output" not in row and row["success_scope"] == "command_transport" for row in meta)
            assert all(row["representation"] == "normalized_decoded_text" for row in meta)
        received.append(command)
        if command == service.SCREEN_LENGTH_COMMAND:
            return ""
        if command == service.RUNNING_COMMAND:
            if not first and outcome == "cancel":
                cancelled = True
            return "#\nreturn\n<TEST-SW>\n" if first or outcome == "repeat" else "#\nvlan 21\nreturn\n"
        assert command == service.SAVED_COMMAND
        if not first and outcome in {"incomplete", "unrecognized", "empty"}:
            return {"incomplete": "#\nvlan 22", "unrecognized": "% command unavailable", "empty": ""}[outcome]
        if not first and outcome == "publish_saved_error":
            return "sysname TEST-SW\nvlan 21\nRETURN\n<TEST-SW>"
        # Recognized legacy body beginning without the optional initial delimiter.
        return "sysname TEST-SW\nRETURN\n<TEST-SW>"

    monkeypatch.setattr(service, "safe_send_command", reply)
    baseline = fetch()
    assert baseline.status == "COMPLETED", baseline.error_message
    assert baseline.result["snapshot_types"] == ["running", "saved", "diff"]
    prior_logs = set(raw_dir.rglob("*.log"))
    (original_log,) = prior_logs
    original_log_hash = digest(original_log)
    assert str(UUID(baseline.result["command_audit_id"])) in original_log.name
    def versions():
        return [(s.id, s.type, s.hash, digest(site / s.file_path)) for s in repo.list_for_device(device.device_uuid)]
    original_versions = versions()
    received.clear()
    first = False
    if outcome == "storage_error":
        original_write = service.ConfigLifecycleService._write_raw_log
        def fail_on_saved(self, raw_log_file, device, timestamp, protocol, results, *args, **kwargs):
            if results and results[0]["command"] == service.SAVED_COMMAND:
                raise OSError("synthetic receipt write failure")
            return original_write(self, raw_log_file, device, timestamp, protocol, results, *args, **kwargs)
        monkeypatch.setattr(service.ConfigLifecycleService, "_write_raw_log", fail_on_saved)
    if outcome == "publish_saved_error":
        with db.connect() as conn:
            conn.execute(
                "CREATE TRIGGER fixture_fail_saved BEFORE INSERT ON config_snapshots "
                "WHEN NEW.type = 'saved' BEGIN SELECT RAISE(ABORT, 'synthetic publication stop'); END"
            )
    result = fetch()
    assert result.status == {"repeat": "COMPLETED", "cancel": "CANCELLED"}.get(outcome, "FAILED"), result.error_message
    if outcome in {"incomplete", "unrecognized", "empty"}:
        assert "未确认" in result.error_message
    (latest_log,) = set(raw_dir.rglob("*.log")) - prior_logs
    if outcome == "repeat":
        assert result.result["command_audit_id"] != baseline.result["command_audit_id"]
        assert str(UUID(result.result["command_audit_id"])) in latest_log.name
    records = [json.loads(line) for line in latest_log.with_suffix(".jsonl").read_text().splitlines()]
    assert [row["command"] for row in records] == (received[:-1] if outcome == "storage_error" else received)
    assert latest_log.read_text().count("===== COMMAND:") == len(records)
    if outcome == "cancel":
        assert received == [service.SCREEN_LENGTH_COMMAND, service.RUNNING_COMMAND]
        assert "vlan 21" in latest_log.read_text()
    assert digest(original_log) == original_log_hash
    assert versions() == original_versions
