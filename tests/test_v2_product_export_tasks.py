from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from shutil import copyfile
import sqlite3
from threading import Barrier, Event, RLock

from openpyxl import Workbook
import pytest

from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories import v2_product_export_tasks as exports
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task, read_collection_task
from netconsole.repositories.v2_persistent_rail_base_data import (
    add_vehicle_device_address_assignment,
    close_vehicle_device_address_assignment,
)
from netconsole.repositories.v2_persistent_site_health import require_quiescent_task_rows

_LAUNCH = "a" * 32
_NEXT_LAUNCH = "b" * 32
_KEY = "1" * 32
_START = "2026-12-01T00:00:00.000Z"
_END = "2026-12-02T00:00:00.000Z"


@pytest.fixture
def legacy_site_request(tmp_path, monkeypatch):
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    root = tmp_path / "_runs" / "a103" / "fixture"
    root.mkdir(parents=True)
    site = foundation.initialize_integer_site(root, 103)
    vehicle_id = site.register_vehicle("TEST-1")
    device_id = site.register_device("TEST-MR", kind="mr")
    address_id = site.register_management_address(device_id, "PRIMARY", "192.0.2.10")
    with closing(site._open("static", writable=True)) as connection, connection:
        foundation._create_vehicle_assignment_schema(connection)
    assignment_id = add_vehicle_device_address_assignment(
        site, vehicle_id=vehicle_id, device_id=device_id, address_id=address_id,
        role="PRIMARY", expected_address="192.0.2.10", effective_from=_START,
    )
    requested = exports.VehicleQualityExportRequest(
        vehicle_id, assignment_id, device_id, address_id, "PRIMARY", _START, None, "QUICK_PING", _START, _END,
    )
    view = _ReadOnlySite(site.directory, site.site_id, Event(), _transaction_gate=RLock())
    return site, view, requested


def copy_tasks_for_upgrade(site, backup_root):
    backup_root.mkdir()
    copyfile(site.directory / "tasks.sqlite3", backup_root / "tasks.sqlite3")
    return _ReadOnlySite(site.directory, site.site_id, Event(), domains=("tasks",))


@pytest.fixture
def site_request(legacy_site_request, tmp_path):
    site, _, _ = legacy_site_request
    backup_root = tmp_path / "backup"
    stopped = copy_tasks_for_upgrade(site, backup_root)
    exports.upgrade_stopped_vehicle_quality_export_schema(stopped, backup_root=backup_root, recheck_stopped=lambda: True)
    return legacy_site_request


@pytest.fixture
def report_bytes():
    with BytesIO() as content:
        workbook = Workbook()
        workbook.active.append(["车辆通信质量", "TEST-1"])
        workbook.save(content)
        workbook.close()
        return content.getvalue()


def admit(view, request, *, request_key=_KEY, launch_id=_LAUNCH):
    return exports.create_vehicle_quality_export_task(view, launch_id=launch_id, request_key=request_key, request=request)


def state(view, task, expected, target):
    exports.transition_vehicle_quality_export_task(view, task.task_id, launch_id=_LAUNCH, expected=expected, state=target)


def publish(view, task, report, **overrides):
    params = dict(launch_id=_LAUNCH, worker_exit_code=0, relative_path=exports.vehicle_quality_artifact_locator(task.task_id),
                  artifact_bytes=report, size_bytes=len(report), sha256_hex=sha256(report).hexdigest(), row_count=1)
    return exports.publish_vehicle_quality_export_artifact(view, task.task_id, **(params | overrides))


def test_existing_tasks_db_adds_export_binding_only_during_stopped_upgrade(legacy_site_request, tmp_path, report_bytes):
    site, view, request = legacy_site_request
    collection = admit_collection_task(
        view, operation="SWITCH_LLDP", session_id=None, source_id=2, generation_id=3,
        device_id=request.device_id, address_id=request.address_id, role=request.role,
    )
    assert exports.read_vehicle_quality_export_task(view, collection.task_id) is None
    assert not exports.vehicle_quality_export_schema_ready(view)
    with pytest.raises(ValueError, match="explicit maintenance provisioning"):
        admit(view, request)
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (1,)
        assert db.execute("SELECT name FROM sqlite_schema WHERE name='product_export_tasks'").fetchone() is None

    backup_root = tmp_path / "backup"
    stopped = copy_tasks_for_upgrade(site, backup_root)
    exports.upgrade_stopped_vehicle_quality_export_schema(stopped, backup_root=backup_root, recheck_stopped=lambda: True)
    assert exports.vehicle_quality_export_schema_ready(view)
    task = admit(view, request)
    assert task.task_id > collection.task_id
    assert task.request == request
    assert admit(view, request) == task
    assert read_collection_task(view, task.task_id) is None
    assert read_collection_task(view, collection.task_id).task_id == collection.task_id
    assert exports.read_vehicle_quality_artifact(view, task_id=task.task_id, artifact_id=task.task_id) is None
    state(view, task, "ADMITTED", "RUNNING")
    artifact = publish(view, task, report_bytes)
    assert publish(view, task, report_bytes) == artifact
    assert artifact.artifact_id == task.task_id
    assert artifact.relative_path == f"artifacts/vehicle-quality/{task.task_id}.xlsx"
    assert artifact.display_name == "车辆通信质量报告.xlsx"
    assert artifact.sha256 == sha256(report_bytes).hexdigest()
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (task.task_id,)).fetchone() == ("COMPLETED",)

    view.closed.set()
    with pytest.raises(ValueError, match="lease"):
        exports.read_vehicle_quality_artifact(view, task_id=task.task_id, artifact_id=artifact.artifact_id)
    reopened = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("tasks",))
    restored = exports.read_vehicle_quality_export_task(reopened, task.task_id)
    assert (restored.origin_launch_id, restored.request, restored.state, restored.artifact) == (
        _LAUNCH, request, "COMPLETED", artifact,
    )
    assert exports.read_vehicle_quality_artifact(reopened, task_id=task.task_id, artifact_id=artifact.artifact_id) == artifact
    assert exports.read_vehicle_quality_artifact(reopened, task_id=task.task_id, artifact_id=collection.task_id) is None
    assert exports.read_vehicle_quality_artifact(reopened, task_id=collection.task_id, artifact_id=artifact.artifact_id) is None


@pytest.mark.parametrize("backup_kind", ["missing", "mismatched", "source"])
def test_stopped_upgrade_requires_an_independent_exact_backup(legacy_site_request, tmp_path, backup_kind):
    site, _, _ = legacy_site_request
    backup_root = tmp_path / "backup"
    stopped = copy_tasks_for_upgrade(site, backup_root)
    if backup_kind == "missing":
        (backup_root / "tasks.sqlite3").unlink()
    elif backup_kind == "mismatched":
        with closing(sqlite3.connect(backup_root / "tasks.sqlite3")) as db, db:
            db.execute("CREATE TABLE unrelated (test INTEGER)")
    else:
        backup_root = site.directory
    with pytest.raises(ValueError, match="independent exact stopped backup"):
        exports.upgrade_stopped_vehicle_quality_export_schema(
            stopped, backup_root=backup_root, recheck_stopped=lambda: True,
        )
    assert not exports.vehicle_quality_export_schema_ready(stopped)


def test_stopped_upgrade_rejects_runtime_lease_and_rolls_back_on_pin_loss(legacy_site_request, tmp_path):
    site, view, _ = legacy_site_request
    backup_root = tmp_path / "backup"
    stopped = copy_tasks_for_upgrade(site, backup_root)
    with pytest.raises(PermissionError, match="stopped Product Export Tasks schema maintenance"):
        exports.upgrade_stopped_vehicle_quality_export_schema(
            view, backup_root=backup_root, recheck_stopped=lambda: True,
        )

    stopped_evidence = iter((True, False))
    with pytest.raises(PermissionError, match="maintenance pin changed before commit"):
        exports.upgrade_stopped_vehicle_quality_export_schema(
            stopped, backup_root=backup_root, recheck_stopped=lambda: next(stopped_evidence),
        )
    assert not exports.vehicle_quality_export_schema_ready(stopped)
    assert (site.directory / "tasks.sqlite3").read_bytes() == (backup_root / "tasks.sqlite3").read_bytes()


def test_admission_rejects_forged_static_and_changed_retry_preserving_tasks(site_request):
    site, view, request = site_request
    with pytest.raises(ValueError, match="exact Static assignment"):
        admit(view, replace(request, address_id=request.address_id + 1))
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM product_export_tasks").fetchone() == (0,)

    task = admit(view, request)
    with pytest.raises(ValueError, match="different request"):
        admit(view, replace(request, kind="HEARTBEAT"))
    second = admit(view, request, launch_id=_NEXT_LAUNCH)
    assert second.task_id != task.task_id
    assert second.origin_launch_id == _NEXT_LAUNCH


@pytest.mark.parametrize("failure", [
    {"worker_exit_code": None}, {"worker_exit_code": 1}, {"worker_exit_code": False},
    {"relative_path": "../outside.xlsx"}, {"relative_path": "artifacts/vehicle-quality/2.xlsx"},
    {"size_bytes": 16 * 1024 * 1024 + 1}, {"row_count": 10_001},
    {"sha256_hex": "f" * 64}, {"artifact_bytes": b"forged bytes"},
])
def test_rejects_unconfirmed_or_forged_publication(site_request, report_bytes, failure):
    _, view, request = site_request
    task = admit(view, request)
    state(view, task, "ADMITTED", "RUNNING")
    with pytest.raises(ValueError, match="worker (exit|receipt)|exact Task locator"):
        publish(view, task, report_bytes, **failure)
    status = exports.read_vehicle_quality_export_task(view, task.task_id)
    assert (status.state, status.artifact) == ("RUNNING", None)


@pytest.mark.parametrize("terminal", ["FAILED", "CANCELLED", "DRAIN_UNCONFIRMED"])
def test_failure_cancel_and_unconfirmed_drain_cannot_publish(site_request, report_bytes, terminal):
    _, view, request = site_request
    task = admit(view, request)
    with pytest.raises(PermissionError, match="active or unconfirmed"):
        require_quiescent_task_rows(view)
    state(view, task, "ADMITTED", "RUNNING")
    with pytest.raises(PermissionError, match="active or unconfirmed"):
        require_quiescent_task_rows(view)
    if terminal == "CANCELLED":
        state(view, task, "RUNNING", "CANCEL_REQUESTED")
        with pytest.raises(ValueError, match="current state"):
            publish(view, task, report_bytes)
        with pytest.raises(PermissionError, match="active or unconfirmed"):
            require_quiescent_task_rows(view)
        state(view, task, "CANCEL_REQUESTED", terminal)
    else:
        state(view, task, "RUNNING", terminal)
    with pytest.raises(ValueError, match="current state"):
        publish(view, task, report_bytes)
    status = exports.read_vehicle_quality_export_task(view, task.task_id)
    assert (status.state, status.artifact) == (terminal, None)
    if terminal == "DRAIN_UNCONFIRMED":
        with pytest.raises(PermissionError, match="active or unconfirmed"):
            require_quiescent_task_rows(view)
    else:
        require_quiescent_task_rows(view)


def test_wrong_launch_and_changed_assignment_cannot_publish(site_request, report_bytes):
    site, view, request = site_request
    task = admit(view, request)
    state(view, task, "ADMITTED", "RUNNING")
    with pytest.raises(LookupError, match="this launch"):
        publish(view, task, report_bytes, launch_id=_NEXT_LAUNCH)
    close_vehicle_device_address_assignment(
        site, assignment_id=request.assignment_id, expected_effective_until=None, effective_until=_END,
    )
    with pytest.raises(ValueError, match="exact Static assignment"):
        publish(view, task, report_bytes)
    assert exports.read_vehicle_quality_export_task(view, task.task_id).state == "RUNNING"


def test_concurrent_cancel_and_publish_have_one_terminal_authority(site_request, report_bytes):
    _, view, request = site_request
    task = admit(view, request)
    state(view, task, "ADMITTED", "RUNNING")
    barrier = Barrier(2)

    def attempt(action):
        barrier.wait(timeout=5)
        try:
            action()
        except ValueError as exc:
            return str(exc)
        return "won"

    with ThreadPoolExecutor(max_workers=2) as pool:
        cancel = pool.submit(attempt, lambda: state(view, task, "RUNNING", "CANCEL_REQUESTED"))
        success = pool.submit(attempt, lambda: publish(view, task, report_bytes))
        assert [cancel.result(), success.result()].count("won") == 1
    status = exports.read_vehicle_quality_export_task(view, task.task_id)
    assert (status.state, status.artifact is not None) in {("COMPLETED", True), ("CANCEL_REQUESTED", False)}


def test_lease_loss_rolls_back_both_task_and_artifact(site_request, report_bytes, monkeypatch):
    site, view, request = site_request
    task = admit(view, request)
    state(view, task, "ADMITTED", "RUNNING")
    update = exports._update_task_state

    def revoke_after_update(*args):
        update(*args)
        view.closed.set()

    monkeypatch.setattr(exports, "_update_task_state", revoke_after_update)
    with pytest.raises(ValueError, match="lease ended before commit"):
        publish(view, task, report_bytes)
    reopened = _ReadOnlySite(site.directory, site.site_id, Event())
    status = exports.read_vehicle_quality_export_task(reopened, task.task_id)
    assert (status.state, status.artifact) == ("RUNNING", None)


def test_unexpected_schema_or_false_base_task_completion_is_rejected(site_request):
    site, view, request = site_request
    task = admit(view, request)
    with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as db, db:
        db.execute("UPDATE tasks SET state='COMPLETED' WHERE task_id=?", (task.task_id,))
    with pytest.raises(ValueError, match="Task binding differs"):
        exports.read_vehicle_quality_artifact(view, task_id=task.task_id, artifact_id=task.task_id)
    with closing(sqlite3.connect(site.directory / "tasks.sqlite3")) as db, db:
        db.execute("CREATE TRIGGER unexpected AFTER UPDATE ON product_export_tasks BEGIN SELECT 1; END")
    with pytest.raises(ValueError, match="unsupported schema object"):
        admit(view, request, request_key="2" * 32)
