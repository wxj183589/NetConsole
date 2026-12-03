from __future__ import annotations

from pathlib import Path

import pytest

from netconsole.core.paths import PathResolver
from netconsole.models.task_state import TaskState
from netconsole.models.task_snapshot import TaskSnapshot, utc_now_iso
from netconsole.repositories.task_repository import TaskRepository, TaskRetiredError
from netconsole.services.background_job import BackgroundJob
from netconsole.services.job_center.job_events import finished_event, progress_event
from netconsole.services.job_center.query_service import JobCenterQueryService
from netconsole.services.job_center.task_application_service import TaskApplicationService
from netconsole.services.job_center.worker_protocol import encode_event


SITE_A = "hz10"
SITE_B = "nb12"


def _service(tmp_path: Path, *, site_name: str = SITE_A) -> TaskApplicationService:
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path)
    return TaskApplicationService(
        paths=paths,
        site_name=site_name,
        reconcile_on_start=False,
    )


def _prepare_local(service: TaskApplicationService, task_id: str) -> None:
    service.prepare(
        BackgroundJob(
            job_id=task_id,
            task_type="multisite_test",
            params={"site_name": SITE_A, "task_name": task_id},
        )
    )
    service.mark_running(task_id)


def _stored(service: TaskApplicationService, site_name: str, task_id: str):
    return TaskRepository(service.paths.site_tasks_db_path(site_name)).get(task_id)


def test_local_complete_and_event_queries_follow_job_site_after_current_site_change(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    task_id = "local-complete-site-a"
    _prepare_local(service, task_id)
    service.feed_stdout(
        task_id,
        encode_event(progress_event(task_id, "collect", 1, 2, "采集中")).encode("utf-8"),
    )

    service.site_name = SITE_B
    active = service.get_task(task_id)
    active_events = service.list_events(task_id)
    assert active is not None
    assert active.status is TaskState.RUNNING
    assert any(event["type"] == "progress" for event in active_events)
    service.feed_stdout(
        task_id,
        encode_event(finished_event(task_id, {"count": 1})).encode("utf-8"),
    )
    service.complete(task_id, 0)

    snapshot = _stored(service, SITE_A, task_id)
    assert snapshot is not None
    assert snapshot.status is TaskState.COMPLETED
    assert _stored(service, SITE_B, task_id) is None
    assert service.get_task(task_id, site_name=SITE_A).status is TaskState.COMPLETED
    assert {event["type"] for event in service.list_events(task_id, site_name=SITE_A)} >= {
        "progress",
        "finished",
    }


def test_local_cancel_uses_active_job_site_after_current_site_change(tmp_path: Path) -> None:
    service = _service(tmp_path)
    task_id = "local-cancel-site-a"
    _prepare_local(service, task_id)
    service.site_name = SITE_B

    assert service.cancel_task(task_id) is True
    snapshot = _stored(service, SITE_A, task_id)
    assert snapshot is not None
    assert snapshot.status is TaskState.STOPPING
    assert _stored(service, SITE_B, task_id) is None


@pytest.mark.parametrize(
    ("finalizer", "expected"),
    [
        ("fail_start", TaskState.FAILED),
        ("abandon", TaskState.CANCELLED),
    ],
)
def test_local_terminal_callbacks_keep_original_site(
    tmp_path: Path,
    finalizer: str,
    expected: TaskState,
) -> None:
    service = _service(tmp_path)
    task_id = f"local-{finalizer}-site-a"
    service.prepare(
        BackgroundJob(
            job_id=task_id,
            task_type="multisite_test",
            params={"site_name": SITE_A},
        )
    )
    service.site_name = SITE_B

    if finalizer == "fail_start":
        service.fail_start(task_id, "启动失败")
    else:
        service.abandon(task_id)

    snapshot = _stored(service, SITE_A, task_id)
    assert snapshot is not None
    assert snapshot.status is expected
    assert _stored(service, SITE_B, task_id) is None


def test_protocol_failure_keeps_job_site_until_complete_persists_terminal_event(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    task_id = "local-protocol-failure-site-a"
    _prepare_local(service, task_id)
    service.site_name = SITE_B

    assert service.feed_stdout(task_id, b"{not-valid-utf8\xff") is True
    service.complete(task_id, 1)

    snapshot = _stored(service, SITE_A, task_id)
    assert snapshot is not None
    assert snapshot.status is TaskState.FAILED
    assert snapshot.result["error_code"] == "WORKER_PROTOCOL_CORRUPTED"
    assert _stored(service, SITE_B, task_id) is None


@pytest.mark.parametrize(
    ("terminal_type", "payload", "expected"),
    [
        ("finished", {"result": {"ok": True}}, TaskState.COMPLETED),
        ("error", {"error": "agent failed"}, TaskState.FAILED),
        ("cancelled", {"message": "agent cancelled"}, TaskState.CANCELLED),
    ],
)
def test_external_events_follow_active_site_after_current_site_change(
    tmp_path: Path,
    terminal_type: str,
    payload: dict[str, object],
    expected: TaskState,
) -> None:
    service = _service(tmp_path)
    task_id = f"external-{terminal_type}-site-a"
    service.create_external_task(
        task_id=task_id,
        task_type="multisite_external_test",
        task_name=task_id,
        source="agent",
        site_name=SITE_A,
    )
    service.site_name = SITE_B

    service.record_external_event(
        task_id,
        "progress",
        {"stage": "collect", "current": 1, "total": 2},
        source="agent",
    )
    service.record_external_event(
        task_id,
        "log",
        {"message": "Agent 日志"},
        source="agent",
    )
    service.record_external_event(
        task_id,
        terminal_type,
        payload,
        source="agent",
    )

    snapshot = _stored(service, SITE_A, task_id)
    assert snapshot is not None
    assert snapshot.status is expected
    assert {event["type"] for event in service.list_events(task_id, site_name=SITE_A)} >= {
        "progress",
        "log",
        terminal_type,
    }
    assert _stored(service, SITE_B, task_id) is None


def test_task_authority_index_resolves_site_task_after_restart_and_site_switch(
    tmp_path: Path,
) -> None:
    first = _service(tmp_path)
    task_id = "history-site-a"
    first.create_external_task(
        task_id=task_id,
        task_type="multisite_history_test",
        task_name=task_id,
        source="agent",
        site_name=SITE_A,
    )
    first.record_external_event(
        task_id,
        "finished",
        {"result": {"site": SITE_A}},
        source="agent",
    )

    restarted = _service(tmp_path, site_name=SITE_B)
    assert restarted._job_sites == {}
    assert restarted.get_task(task_id).status is TaskState.COMPLETED
    assert restarted.get_task(task_id, site_name=SITE_A).status is TaskState.COMPLETED
    assert restarted.list_events(task_id, site_name=SITE_A)

    query = JobCenterQueryService(restarted.paths)
    assert [item.site_name for item in query.list_tasks(SITE_A)] == [SITE_A]
    assert query.list_tasks(SITE_B) == []
    assert query.get_task(SITE_A, task_id) is not None
    assert query.get_task(SITE_B, task_id) is None
    assert query.get_summary(SITE_B).total == 0


def test_site_import_recent_task_survives_active_site_switch_and_keeps_logs(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path, site_name=SITE_A)
    task_id = "site-import-after-switch"
    service.prepare(
        BackgroundJob(
            job_id=task_id,
            task_type="site_import",
            params={"site_name": SITE_A, "task_name": "导入局点"},
        )
    )
    service.mark_running(task_id)
    service.feed_stdout(
        task_id,
        encode_event(progress_event(task_id, "import", 1, 1, "正在导入")).encode(
            "utf-8"
        ),
    )
    service.feed_stdout(
        task_id,
        encode_event(finished_event(task_id, {"site_id": SITE_B})).encode("utf-8"),
    )
    service.complete(task_id, 0)
    service.rebind_site(SITE_B)

    query = JobCenterQueryService(service.paths)
    assert query.get_task(SITE_B, task_id) is None
    assert query.get_logs(SITE_B, task_id) is None
    task = query.get_task(SITE_A, task_id)
    logs = query.get_logs(SITE_A, task_id)
    assert task is not None
    assert task.status == TaskState.COMPLETED.value
    assert logs is not None
    assert any(line.type == "finished" for line in logs.lines)
    assert [item.id for item in query.list_tasks(SITE_A)] == [task_id]


def test_rebind_site_reconciles_target_site_orphaned_tasks(tmp_path: Path) -> None:
    service = _service(tmp_path, site_name=SITE_A)
    now = utc_now_iso()
    task_id = "orphaned-after-site-switch"
    TaskRepository(service.paths.site_tasks_db_path(SITE_B)).save(
        TaskSnapshot(
            task_id=task_id,
            task_type="site_switch_recovery_test",
            task_name="切换局点恢复",
            status=TaskState.RUNNING,
            created_time=now,
            updated_time=now,
            source="local",
            site_name=SITE_B,
            owner_pid=999999,
        )
    )
    # A cross-site read may open the repository before the runtime switch;
    # opening it must not count as having completed recovery.
    service.repository(SITE_B)

    service.rebind_site(SITE_B)

    restored = _stored(service, SITE_B, task_id)
    assert restored is not None
    assert restored.status is TaskState.FAILED


def test_global_task_cleanup_reuses_operational_gc_for_indexed_sites(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path, site_name=SITE_A)
    for site_name, task_id in ((SITE_A, "cleanup-site-a"), (SITE_B, "cleanup-site-b")):
        service.create_external_task(
            task_id=task_id,
            task_type="multisite_cleanup_test",
            task_name=task_id,
            source="agent",
            site_name=site_name,
        )
        service.record_external_event(
            task_id,
            "finished",
            {"result": {"site": site_name}},
            source="agent",
            site_name=site_name,
        )

    result = service.cleanup_history_tasks(
        "completed",
        site_name=SITE_A,
        all_sites=True,
    )

    assert set(result["deleted_task_ids"]) == {"cleanup-site-a", "cleanup-site-b"}
    assert _stored(service, SITE_A, "cleanup-site-a") is None
    assert _stored(service, SITE_B, "cleanup-site-b") is None


def test_global_acknowledge_covers_indexed_sites_without_changing_single_site_scope(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path, site_name=SITE_A)
    for site_name, task_id in ((SITE_A, "alert-site-a"), (SITE_B, "alert-site-b")):
        service.create_external_task(
            task_id=task_id,
            task_type="multisite_alert_test",
            task_name=task_id,
            source="agent",
            site_name=site_name,
        )
        service.record_external_event(
            task_id,
            "error",
            {"error": "agent failed"},
            source="agent",
            site_name=site_name,
        )

    current_only = service.acknowledge_history_tasks(
        site_name=SITE_A, all_alerts=True
    )
    assert current_only["task_ids"] == ["alert-site-a"]
    assert not _stored(service, SITE_B, "alert-site-b").acknowledged_at

    global_result = service.acknowledge_history_tasks(
        site_name=SITE_A, all_alerts=True, all_sites=True
    )
    assert global_result["task_ids"] == ["alert-site-b"]
    assert _stored(service, SITE_A, "alert-site-a").acknowledged_at
    assert _stored(service, SITE_B, "alert-site-b").acknowledged_at


def test_same_task_id_is_distinguished_by_site_scoped_repository_and_query(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    task_id = "same-task-id"
    for site_name in (SITE_A, SITE_B):
        service.create_external_task(
            task_id=task_id,
            task_type="multisite_same_id_test",
            task_name=f"{site_name} task",
            source="agent",
            site_name=site_name,
        )
        service.record_external_event(
            task_id,
            "finished",
            {"result": {"site": site_name}},
            source="agent",
            site_name=site_name,
        )

    assert service.get_task(task_id, site_name=SITE_A).task_name == "hz10 task"
    assert service.get_task(task_id, site_name=SITE_B).task_name == "nb12 task"
    query = JobCenterQueryService(service.paths)
    assert query.get_task(SITE_A, task_id).site_name == SITE_A
    assert query.get_task(SITE_B, task_id).site_name == SITE_B


def test_device_task_scope_filters_owner_and_type_before_pagination(tmp_path: Path) -> None:
    service = _service(tmp_path)
    for task_id, site, owner, task_type in (
        ("device-old", SITE_A, "web_device_task_center", "device_maintenance_collection"),
        ("device-files", SITE_A, "web_file_management", "file_management_download"),
        ("mesh-import", SITE_A, "web_file_management", "file_management_mesh_import"),
        ("invalid-owner", SITE_A, "controller", "device_maintenance_collection"),
        ("other-site", SITE_B, "web_device_task_center", "device_maintenance_collection"),
    ):
        service.create_external_task(
            task_id=task_id, task_name="Identical display title", task_type=task_type,
            source="local", owner=owner, site_name=site,
        )
    query = JobCenterQueryService(service.paths)
    assert {task.id for task in query.list_tasks(SITE_A, limit=2, device_only=True)} == {
        "device-old", "device-files",
    }
    assert len(query.list_tasks(SITE_A, limit=1, offset=1, device_only=True)) == 1
    assert query.get_summary(SITE_A, device_only=True).total == 2
    assert query.get_summary(SITE_B, device_only=True).total == 1
    assert len(query.list_tasks(SITE_A)) == 4
    assert query.get_task(SITE_A, "device-old", device_only=True).id == "device-old"
    assert query.get_task(SITE_A, "mesh-import", device_only=True) is None
    assert query.get_task(SITE_A, "invalid-owner", device_only=True) is None
    assert query.get_task(SITE_A, "other-site", device_only=True) is None
    assert query.get_task(SITE_A, "mesh-import").id == "mesh-import"


def test_detail_routes_reject_previous_site_before_access(tmp_path: Path, monkeypatch) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from netconsole.backend.api.job_center_router import router

    service = _service(tmp_path)
    app = FastAPI()
    query = JobCenterQueryService(service.paths)
    monkeypatch.setattr(query, "current_site_id", lambda: SITE_B)
    app.state.job_center_query_service = query
    app.include_router(router)
    with TestClient(app) as client:
        for method, path in (
            ("GET", "tasks/same-id"),
            ("GET", "tasks/same-id/logs"),
            ("POST", "tasks/same-id/cancel"),
            ("POST", "tasks/same-id/acknowledge"),
            ("POST", "tasks/same-id/dismiss"),
            ("GET", "artifacts/same-id"),
        ):
            result = client.request(method, f"/job-center/{path}", params={"expected_site": SITE_A})
            assert result.status_code == 409, result.text


def test_device_summary_counts_history_beyond_list_limit(tmp_path: Path) -> None:
    from dataclasses import replace

    service = _service(tmp_path)
    first = service.create_external_task(
        task_id="first", task_name="Device job", task_type="device_maintenance_collection",
        source="local", owner="web_device_task_center", site_name=SITE_A,
    )
    repo = service.repository(SITE_A)
    for index in range(1000):
        repo.save(replace(first, task_id=f"history-{index}"))
    query = JobCenterQueryService(service.paths)
    assert len(query.list_tasks(SITE_A, limit=1000, device_only=True)) == 1000
    assert query.get_summary(SITE_A, device_only=True).total == 1001


def test_cleanup_with_explicit_site_does_not_delete_same_id_from_other_site(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    task_id = "cleanup-same-task-id"
    for site_name in (SITE_A, SITE_B):
        service.create_external_task(
            task_id=task_id,
            task_type="multisite_cleanup_test",
            task_name=task_id,
            source="agent",
            site_name=site_name,
        )
        service.record_external_event(
            task_id,
            "finished",
            {"result": {}},
            source="agent",
            site_name=site_name,
        )

    snapshot_a = _stored(service, SITE_A, task_id)
    snapshot_b = _stored(service, SITE_B, task_id)
    assert snapshot_a is not None
    assert snapshot_b is not None
    result = service.cleanup_tasks([task_id], site_name=SITE_A)

    assert result["deleted_task_ids"] == [task_id]
    assert _stored(service, SITE_A, task_id) is None
    assert _stored(service, SITE_B, task_id) is not None
    with pytest.raises(TaskRetiredError):
        TaskRepository(service.paths.site_tasks_db_path(SITE_A)).save(snapshot_a)
    TaskRepository(service.paths.site_tasks_db_path(SITE_B)).save(snapshot_b)


def test_workbench_filters_apply_before_pagination(tmp_path: Path) -> None:
    from dataclasses import replace

    service = _service(tmp_path)
    first = service.create_external_task(
        task_id="template", task_name="Older matching task",
        task_type="device_maintenance_collection", source="local",
        owner="web_device_task_center", site_name=SITE_B,
    )
    repo = service.repository(SITE_A)
    for task_id, updated, created in (
        ("older-device", "2026-11-30", "2026-11-30"),
        ("middle-device", "2026-12-01", "2026-11-30"),
        ("newer-device", "2026-12-02", "2026-12-02"),
    ):
        repo.save(replace(first, task_id=task_id, site_name=SITE_A, updated_time=updated, created_time=created))
    query = JobCenterQueryService(service.paths)
    matching = query.list_tasks(
        SITE_A, limit=1, offset=1, device_only=True, search="matching",
        result_filters={"queued"}, modules={"devices"}, created_through="2026-11-30",
    )
    assert [task.id for task in matching] == ["older-device"]
    assert query.get_summary(SITE_A, device_only=True).queued == 3

    service.create_external_task(
        task_id="legacy-configuration", task_name="配置收集",
        task_type="device_maintenance_collection", source="local",
        owner="web_device_task_center", site_name=SITE_A,
    )
    service.create_external_task(
        task_id="native-backup", task_name="配置备份",
        task_type="device_maintenance_collection", source="local",
        owner="web_device_task_center", site_name=SITE_A,
    )
    backups = query.list_tasks(SITE_A, device_only=True, kind="backup")
    assert {item.id: item.task_kind for item in backups} == {
        "native-backup": "backup",
        "legacy-configuration": "configuration",
    }


def test_workbench_history_cursor_is_exclusive_and_task_scoped(tmp_path: Path) -> None:
    service = _service(tmp_path)
    for task_id in ("first", "second"):
        service.create_external_task(
            task_id=task_id, task_name=task_id, task_type="cursor_test",
            source="local", site_name=SITE_A,
        )
    for index in range(8):
        for task_id in ("first", "second"):
            service.record_external_event(
                task_id, "log", {"message": f"{task_id} log {index}"},
                source="local", site_name=SITE_A,
            )

    query = JobCenterQueryService(service.paths)
    latest = query.get_logs(SITE_A, "first", tail=3)
    older = query.get_logs(SITE_A, "first", tail=3, before_sequence=latest.lines[0].sequence)
    assert [line.message for line in latest.lines] == [f"first log {i}" for i in range(5, 8)]
    assert [line.message for line in older.lines] == [f"first log {i}" for i in range(2, 5)]
    assert older.lines[-1].sequence < latest.lines[0].sequence


def test_workbench_device_history_matches_batch_items_before_sorted_pagination(tmp_path: Path) -> None:
    service = _service(tmp_path)
    query = JobCenterQueryService(service.paths)
    for task_id, device_uuid in (("newer-match", "wanted"), ("middle-other", "other"), ("older-match", "wanted")):
        service.create_external_task(
            task_id=task_id, task_type="device_maintenance_collection", task_name="诊断收集",
            owner="web_device_task_center", source="local", site_name=SITE_A,
        )
        service.record_external_event(
            task_id, "finished", {"result": {"items": [{"device_uuid": device_uuid, "serial_number": device_uuid}]}},
            source="local", site_name=SITE_A,
        )
    matching = query.list_tasks(SITE_A, device_only=True, device_id="wanted", sort="created_asc", limit=1, offset=1)
    assert [task.id for task in matching] == ["older-match"]
    assert query.list_tasks(SITE_B, device_id="wanted") == []
