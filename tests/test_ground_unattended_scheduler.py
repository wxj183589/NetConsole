from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import Future
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from netconsole.models.api.ground_unattended import (
    GroundUnattendedProfileDTO,
    GroundUnattendedTrainDTO,
)
from netconsole.models.online_mr_application import OnlineMrPhase
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)
from netconsole.services.ground_unattended.deep_scheduler import (
    DeepMrCollectionScheduler,
)
from netconsole.services.online_mr.errors import OnlineMrApplicationError
from netconsole.services.ground_unattended.supervisor import (
    GroundUnattendedSupervisor,
)


def test_daily_coverage_prioritizes_pinned_then_unseen_then_partial() -> None:
    trains = [
        _train("covered", priority=True, status="COVERED", attempts=1, rounds=1),
        _train("partial", status="PARTIAL", attempts=1),
        _train("unseen", attempts=0),
        _train("pinned", priority=True, attempts=0),
    ]
    ordered = DeepMrCollectionScheduler.ordered_candidates(
        trains,
        queue_order=["partial", "unseen", "pinned", "covered"],
        ping_loss_by_train={"covered": 99.0, "partial": 20.0},
    )
    assert [item.train_id for item in ordered] == ["pinned", "unseen", "partial"]
    assert "covered" not in {item.train_id for item in ordered}


def test_deep_scheduler_recovery_logs_mapping_sync_failure_and_returns() -> None:
    events: list[dict] = []
    scheduler = object.__new__(DeepMrCollectionScheduler)
    scheduler.site_id = "site-a"
    scheduler.application_service = SimpleNamespace(
        recover_mappings=lambda **_kwargs: [],
        list_operations=lambda **_kwargs: (_ for _ in ()).throw(
            OnlineMrApplicationError("OPERATION_QUERY_FAILED", "mapping store unavailable")
        ),
    )
    scheduler.repository = SimpleNamespace(
        get_profile=lambda: object(),
        add_event=lambda **values: events.append(values),
    )

    scheduler.recover("run-a")

    assert events == [{
        "run_id": "run-a",
        "event_type": "deep_recovery_failed",
        "severity": "warning",
        "title": "Online MR 深采任务同步恢复失败",
        "message": "mapping store unavailable",
    }]


def test_deep_sync_resolves_active_mapping_outside_recent_list_window() -> None:
    recovered = SimpleNamespace(
        controller_task_id="older-active-op",
        phase=OnlineMrPhase.COLLECTING,
        session_id="session-a",
        updated_at="2026-07-25T09:00:00+00:00",
    )
    saved: list[dict] = []
    rows = [{
        "operation_id": "older-active-op",
        "train_id": "train-a",
        "state": "RUNNING",
        "session_id": "session-a",
    }]
    scheduler = object.__new__(DeepMrCollectionScheduler)
    scheduler.site_id = "site-a"
    scheduler.application_service = SimpleNamespace(
        list_operations=lambda **_kwargs: [],
        get_operation=lambda operation_id, **_kwargs: (
            recovered if operation_id == "older-active-op" else None
        ),
    )
    scheduler.repository = SimpleNamespace(
        list_deep_operations=lambda *_args, **_kwargs: rows,
        save_deep_operation=lambda values: saved.append(values),
        get_train_run=lambda *_args: None,
    )
    scheduler._update_train_coverage = lambda *_args: None

    scheduler._synchronize_operations("run-a", object())

    assert len(saved) == 1
    assert saved[0]["operation_id"] == "older-active-op"
    assert saved[0]["state"] == "RUNNING"


def test_deep_sync_marks_exactly_missing_active_mapping_partial() -> None:
    saved: list[dict] = []
    rows = [{
        "operation_id": "missing-op",
        "train_id": "train-a",
        "state": "RUNNING",
        "session_id": "session-a",
    }]
    scheduler = object.__new__(DeepMrCollectionScheduler)
    scheduler.site_id = "site-a"
    scheduler.application_service = SimpleNamespace(
        list_operations=lambda **_kwargs: [],
        get_operation=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            OnlineMrApplicationError(
                "ONLINE_MR_OPERATION_NOT_FOUND", "missing mapping"
            )
        ),
    )
    scheduler.repository = SimpleNamespace(
        list_deep_operations=lambda *_args, **_kwargs: rows,
        save_deep_operation=lambda values: saved.append(values),
        get_train_run=lambda *_args: None,
    )
    scheduler._update_train_coverage = lambda *_args: None

    scheduler._synchronize_operations("run-a", object())

    assert len(saved) == 1
    assert saved[0]["state"] == "PARTIAL"
    assert "无法恢复对应 Online MR 任务映射" in saved[0]["error_summary"]


def test_supervisor_keeps_scheduler_alive_when_startup_recovery_fails() -> None:
    events: list[dict] = []
    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor.site_id = "site-a"
    supervisor.repository = SimpleNamespace(
        get_active_run=lambda: {"run_id": "run-a"},
        add_event=lambda **values: events.append(values),
    )
    supervisor._stop_event = threading.Event()
    supervisor._wake_event = threading.Event()
    supervisor.tick_seconds = 0
    supervisor._tick_error_fingerprint = ""
    supervisor._tick_error_started_at = 0.0
    supervisor._tick_error_last_at = 0.0
    supervisor._tick_error_summary_at = 0.0
    supervisor._tick_error_count = 0
    supervisor._tick_consecutive_failure_count = 0
    supervisor._recover_on_start = lambda: (_ for _ in ()).throw(
        RuntimeError("corrupt archive")
    )

    def tick_once() -> None:
        supervisor._stop_event.set()

    supervisor._tick = tick_once
    supervisor._run()

    assert events == [{
        "run_id": "run-a",
        "event_type": "supervisor_recovery_failed",
        "severity": "error",
        "title": "无人值守启动恢复失败",
        "message": "RuntimeError: corrupt archive",
    }]


def test_tick_retries_failed_startup_recovery_before_regular_work() -> None:
    recovery_attempts = 0
    regular_work: list[str] = []

    def recover() -> None:
        nonlocal recovery_attempts
        recovery_attempts += 1
        if recovery_attempts == 1:
            raise OSError("temporary recovery store failure")

    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor._startup_recovery_pending = True
    supervisor._recover_on_start = recover
    supervisor._collect_config_checks = lambda: regular_work.append("tick")
    supervisor._handle_archive_deletes = lambda: None
    supervisor.task_scheduler = SimpleNamespace(run_once=lambda _queue: None)
    supervisor._handle_commands = lambda: None
    supervisor.repository = SimpleNamespace(
        get_profile=lambda: GroundUnattendedProfileDTO(site_id="site-a"),
        get_active_run=lambda: None,
        list_ac_basic_controls=lambda: [],
    )
    supervisor._now = lambda: datetime.fromisoformat("2026-07-25T06:00:00+08:00")
    supervisor._schedule_arp_poll = lambda *_args: None
    supervisor._retry_syslog_batch_recovery_if_due = lambda: None
    supervisor._retry_pending_archives_if_due = lambda: None
    supervisor._retry_incomplete_operation_recovery_if_due = lambda: None
    supervisor._manual_start = False

    with pytest.raises(OSError, match="temporary recovery store failure"):
        supervisor._tick()
    assert supervisor._startup_recovery_pending is True
    assert regular_work == []

    supervisor._tick()

    assert recovery_attempts == 2
    assert supervisor._startup_recovery_pending is False
    assert regular_work == ["tick"]


def test_supervisor_recovers_starting_run_before_regular_tick_work() -> None:
    calls: list[str] = []
    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor._collect_config_checks = lambda: calls.append("config")
    supervisor._handle_archive_deletes = lambda: calls.append("archive_deletes")
    supervisor.task_scheduler = SimpleNamespace(
        run_once=lambda _queue: None,
    )
    supervisor._handle_commands = lambda: calls.append("commands")
    supervisor.repository = SimpleNamespace(
        get_profile=lambda: object(),
        get_active_run=lambda: {"run_id": "run-a", "state": "STARTING"},
    )
    supervisor._now = lambda: object()
    supervisor._schedule_arp_poll = lambda *_args: calls.append("arp_poll")
    supervisor._retry_syslog_batch_recovery_if_due = lambda: calls.append("syslog_recovery")
    supervisor._recover_on_start = lambda: calls.append("startup_recovery")

    supervisor._tick()

    assert calls == [
        "config",
        "archive_deletes",
        "commands",
        "arp_poll",
        "syslog_recovery",
        "startup_recovery",
    ]


def test_startup_recovery_preserves_persisted_pause_state() -> None:
    now = datetime.fromisoformat("2026-07-25T08:00:00+08:00")
    run = {
        "run_id": "run-paused",
        "run_date": "2026-07-25",
        "state": "PAUSED",
        "paused": True,
        "scheduled_start_at": "2026-07-25T07:00:00+08:00",
        "scheduled_end_at": "2026-07-25T23:00:00+08:00",
        "summary": {},
    }
    profile = SimpleNamespace(
        enabled=True,
        schedule_start_time="07:00",
        schedule_end_time="23:00",
        timezone="Asia/Shanghai",
        ac_stale_grace_seconds=120,
    )
    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor.site_id = "site-a"
    supervisor._now = lambda: now
    supervisor._recover_syslog_batch_tasks = lambda: None
    supervisor._network_profile_error = lambda _profile: None
    supervisor._restore_processed_snapshot_ids = lambda _run: None
    supervisor.inventory_sync = SimpleNamespace(synchronize=lambda: None)
    supervisor._restore_fleet_ping_targets = lambda *_args: 0
    supervisor._start_syslog = lambda *_args: None
    supervisor._ensure_ac_resident_pollers = lambda *_args: None
    supervisor.deep_scheduler = None
    supervisor.repository = SimpleNamespace(
        get_active_run=lambda: run,
        get_run=lambda _run_id: run,
        get_profile=lambda: profile,
        latest_operation=lambda **_kwargs: None,
        latest_open_run_session=lambda _run_id: {"session_id": "session-a"},
        list_wmesh_events=lambda **_kwargs: [],
        list_train_runs=lambda _run_id: [],
        list_raw_files_for_run=lambda _run_id: [],
        update_run=lambda _run_id, **changes: run.update(changes),
        add_event=lambda **_values: None,
    )

    supervisor._recover_on_start()

    assert run["state"] == "PAUSED"
    assert run["paused"] is True


def test_incomplete_operation_recovery_retries_after_transient_storage_errors(
    monkeypatch,
) -> None:
    from netconsole.services.ground_unattended import supervisor as supervisor_module

    clock = [0.0]
    attempts = 0

    def reconcile_once() -> None:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise OSError("operation store temporarily unavailable")

    monkeypatch.setattr(supervisor_module.time, "monotonic", lambda: clock[0])
    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor._operation_recovery_pending = False
    supervisor._next_operation_recovery_monotonic = 0.0
    supervisor.tick_seconds = 1.0
    supervisor._reconcile_incomplete_operations_without_active_run_once = reconcile_once

    with pytest.raises(OSError, match="operation store temporarily unavailable"):
        supervisor._reconcile_incomplete_operations_without_active_run()
    assert supervisor._operation_recovery_pending is True

    with pytest.raises(OSError, match="operation store temporarily unavailable"):
        supervisor._retry_incomplete_operation_recovery_if_due()
    assert attempts == 2
    assert supervisor._operation_recovery_pending is True

    clock[0] = 10.0
    supervisor._retry_incomplete_operation_recovery_if_due()
    assert attempts == 2

    clock[0] = 30.0
    supervisor._retry_incomplete_operation_recovery_if_due()
    assert attempts == 3
    assert supervisor._operation_recovery_pending is False


def test_syslog_batch_recovery_retries_event_read_without_duplicate_queueing(
    monkeypatch,
) -> None:
    from netconsole.services.ground_unattended import supervisor as supervisor_module

    clock = [0.0]
    event_reads = 0
    task = SimpleNamespace(
        task_id="syslog-task-a",
        task_type="ground_unattended_syslog_control",
        total=1,
        created_time="2026-12-27T08:00:00",
    )

    class _TaskService:
        @staticmethod
        def list_tasks(**_values):
            return [task]

        @staticmethod
        def list_events(_task_id, **_values):
            nonlocal event_reads
            event_reads += 1
            if event_reads == 1:
                raise OSError("task event store temporarily unavailable")
            return [{
                "payload": {
                    "event": "BATCH_DEVICES",
                    "operation": "JOIN",
                    "device_uuids": ["device-a"],
                },
            }]

    monkeypatch.setattr(supervisor_module.time, "monotonic", lambda: clock[0])
    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor.task_service = _TaskService()
    supervisor.repository = SimpleNamespace(
        get_active_run=lambda: {"state": "RUNNING"},
    )
    supervisor.site_id = "site-a"
    supervisor._syslog_task_progress = {}
    supervisor._syslog_task_devices = {}
    supervisor._manual_syslog_queue = []
    supervisor._syslog_batch_recovery_pending = False
    supervisor._next_syslog_batch_recovery_monotonic = 0.0
    supervisor.tick_seconds = 1.0

    supervisor._recover_syslog_batch_tasks()
    assert supervisor._syslog_batch_recovery_pending is True
    assert not supervisor._manual_syslog_queue

    supervisor._retry_syslog_batch_recovery_if_due()
    assert event_reads == 2
    assert supervisor._syslog_batch_recovery_pending is False
    assert len(supervisor._manual_syslog_queue) == 1
    assert supervisor._manual_syslog_queue[0]["device_uuid"] == "device-a"

    clock[0] = 30.0
    supervisor._retry_syslog_batch_recovery_if_due()
    assert event_reads == 2
    assert len(supervisor._manual_syslog_queue) == 1


def test_supervisor_retries_fatal_tick_state_persistence_without_exiting() -> None:
    event_attempts = 0
    ticks = 0

    def add_event(**_values):
        nonlocal event_attempts
        event_attempts += 1
        if event_attempts == 1:
            raise OSError("database temporarily unavailable")

    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor.site_id = "site-a"
    supervisor.repository = SimpleNamespace(
        get_active_run=lambda: None,
        add_event=add_event,
    )
    supervisor._stop_event = threading.Event()
    supervisor._wake_event = threading.Event()
    supervisor.tick_seconds = 0
    supervisor._tick_error_fingerprint = ""
    supervisor._tick_error_started_at = 0.0
    supervisor._tick_error_last_at = 0.0
    supervisor._tick_error_summary_at = 0.0
    supervisor._tick_error_count = 0
    supervisor._tick_consecutive_failure_count = 0
    supervisor._recover_on_start = lambda: None

    def fail_until_retried() -> None:
        nonlocal ticks
        ticks += 1
        if ticks == 5:
            supervisor._stop_event.set()
            return
        raise RuntimeError("transient scheduler failure")

    supervisor._tick = fail_until_retried

    supervisor._run()

    assert ticks == 5
    assert event_attempts == 2


def test_idle_supervisor_retries_pending_archives_after_storage_recovers(
    monkeypatch,
) -> None:
    from netconsole.services.ground_unattended import supervisor as supervisor_module

    clock = [0.0]
    monkeypatch.setattr(supervisor_module.time, "monotonic", lambda: clock[0])
    attempts = 0

    def retry_archives() -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("archive index temporarily unavailable")

    profile = SimpleNamespace(
        enabled=False,
        schedule_start_time="07:00",
        schedule_end_time="23:00",
        timezone="Asia/Shanghai",
    )
    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor._collect_config_checks = lambda: None
    supervisor._handle_archive_deletes = lambda: None
    supervisor.task_scheduler = SimpleNamespace(run_once=lambda _group: None)
    supervisor._handle_commands = lambda: None
    supervisor.repository = SimpleNamespace(
        get_profile=lambda: profile,
        get_active_run=lambda: None,
        list_ac_basic_controls=lambda: [],
    )
    supervisor._now = lambda: datetime.fromisoformat(
        "2026-07-29T02:00:00+08:00"
    )
    supervisor._schedule_arp_poll = lambda *_args: None
    supervisor._manual_start = False
    supervisor.tick_seconds = 1.0
    supervisor._next_archive_retry_monotonic = 0.0
    supervisor._syslog_batch_recovery_pending = False
    supervisor._retry_pending_archives = retry_archives

    with pytest.raises(OSError, match="archive index temporarily unavailable"):
        supervisor._tick()
    assert attempts == 1

    clock[0] = 10.0
    supervisor._tick()
    assert attempts == 1

    clock[0] = 30.0
    supervisor._tick()
    assert attempts == 2


def test_supervisor_closes_scheduler_resources_when_syslog_stop_raises() -> None:
    closed: list[str] = []

    class _Receiver:
        def health_snapshot(self):
            return {"dropped": 0}

        def stop(self, *, timeout_seconds):
            raise OSError("synthetic Syslog owner stop failure")

    class _Scheduler:
        def close(self):
            closed.append("deep_scheduler")

    class _Executor:
        def __init__(self, name):
            self.name = name

        def shutdown(self, *, wait, cancel_futures):
            assert wait is True
            assert cancel_futures is True
            closed.append(self.name)

    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor._now = lambda: datetime(2026, 12, 26, tzinfo=timezone.utc)
    supervisor._stop_event = threading.Event()
    supervisor._wake_event = threading.Event()
    supervisor._thread = None
    supervisor.syslog_receiver = _Receiver()
    supervisor.deep_scheduler = _Scheduler()
    supervisor._config_executor = _Executor("config_executor")
    supervisor._ac_basic_executor = _Executor("ac_basic_executor")
    supervisor._arp_executor = _Executor("arp_executor")

    with pytest.raises(OSError, match="synthetic Syslog owner stop failure"):
        supervisor.close(record_run_checkpoint=False)

    assert closed == [
        "deep_scheduler", "config_executor", "ac_basic_executor", "arp_executor",
    ]


def test_supervisor_retries_failed_archive_without_backend_restart(tmp_path) -> None:
    events: list[dict] = []
    calls: list[str] = []
    active = tmp_path / "active"
    active.mkdir()
    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor.site_id = "site-a"
    supervisor.now_provider = lambda: datetime(2026, 7, 25, tzinfo=timezone.utc)
    supervisor.paths = SimpleNamespace(
        ground_unattended_active_dir=lambda _site, _date: active,
    )
    supervisor.repository = SimpleNamespace(
        list_archives=lambda: [{"archive_status": "FAILED", "run_id": "run-a"}],
        get_run=lambda _run_id: {"run_id": "run-a", "run_date": "2026-07-25"},
        get_profile=lambda: object(),
        latest_operation=lambda **_kwargs: {
            "operation_id": "op-a",
            "operation_type": "STOP_AND_ARCHIVE",
            "operation_state": "FAILED",
            "result_summary": {"run_id": "run-a"},
        },
        get_archive=lambda _archive_id: {
            "archive_status": "READY",
            "relative_path": "archives/site-a/2026-07-25.zip",
            "archive_size_bytes": 42,
            "sha256": "abc123",
        },
        update_run=lambda run_id, **values: updates.append(("run", run_id, values)),
        update_operation=lambda operation_id, **values: updates.append(
            ("operation", operation_id, values)
        ),
        add_event=lambda **values: events.append(values),
    )
    updates: list[tuple[str, str, dict]] = []
    supervisor.archive_service = SimpleNamespace(
        archive_run=lambda run_id, _profile: (
            calls.append(run_id)
            or SimpleNamespace(
                success=True,
                message="归档完成",
                archive_id="archive-a",
                active_cleanup_pending=False,
            )
        ),
    )

    supervisor._retry_pending_archives()

    assert calls == ["run-a"]
    assert updates[0] == (
        "run",
        "run-a",
        {
            "state": "COMPLETED",
            "error_code": "",
            "error_message": "",
            "summary_json": {
                "run_id": "run-a",
                "archive_id": "archive-a",
                "archive_status": "READY",
                "archive_relative_path": "archives/site-a/2026-07-25.zip",
                "archive_size_bytes": 42,
                "archive_sha256": "abc123",
                "active_cleanup_pending": False,
            },
        },
    )
    assert updates[1][0:2] == ("operation", "op-a")
    assert updates[1][2]["operation_state"] == "COMPLETED"
    assert events == [{
        "run_id": "run-a",
        "event_type": "archive_retry_succeeded",
        "severity": "info",
        "title": "无人值守归档重试成功",
        "message": "归档完成",
    }]


def test_archive_retry_resumes_after_newer_same_day_run_becomes_terminal(
    tmp_path,
) -> None:
    active = tmp_path / "active"
    active.mkdir()
    calls: list[str] = []
    runs = [
        {
            "run_id": "run-old",
            "run_date": "2026-07-25",
            "updated_at": "2026-07-25T08:00:00+08:00",
            "state": "COMPLETED",
        },
        {
            "run_id": "run-new",
            "run_date": "2026-07-25",
            "updated_at": "2026-07-25T09:00:00+08:00",
            "state": "RUNNING",
        },
    ]
    supervisor = object.__new__(GroundUnattendedSupervisor)
    supervisor.site_id = "site-a"
    supervisor.now_provider = lambda: datetime(2026, 7, 25, tzinfo=timezone.utc)
    supervisor.paths = SimpleNamespace(
        ground_unattended_active_dir=lambda _site, _date: active,
    )
    supervisor.repository = SimpleNamespace(
        list_archives=lambda: [
            {"archive_status": "FAILED", "run_id": run_id}
            for run_id in ("run-old", "run-new")
        ],
        get_run=lambda run_id: next(
            row for row in runs if row["run_id"] == run_id
        ),
        list_runs=lambda *, limit: runs[:limit],
        get_profile=lambda: object(),
        latest_operation=lambda **_kwargs: None,
        get_archive=lambda _archive_id: {
            "archive_status": "READY",
            "relative_path": "archives/site-a/2026-07-25.zip",
            "archive_size_bytes": 42,
            "sha256": "abc123",
        },
        update_run=lambda *_args, **_kwargs: None,
        update_operation=lambda *_args, **_kwargs: None,
        add_event=lambda **_kwargs: None,
    )
    supervisor.archive_service = SimpleNamespace(
        archive_run=lambda run_id, _profile: (
            calls.append(run_id)
            or SimpleNamespace(
                success=True,
                message="归档完成",
                archive_id="archive-old",
                active_cleanup_pending=False,
            )
        ),
    )

    supervisor._retry_pending_archives(exclude_run_id="run-new")
    assert calls == []

    runs[1] = {**runs[1], "state": "COMPLETED"}
    supervisor._retry_pending_archives(exclude_run_id="run-new")

    assert calls == ["run-old"]


def test_monitor_only_and_deep_disabled_do_not_cancel_depot_ping() -> None:
    for policy in (
        {"monitor_only": True},
        {"deep_collection_enabled": False},
    ):
        train = GroundUnattendedTrainDTO(
            train_id="train-depot",
            location_class="DEPOT",
            ping_eligible=True,
            deep_collection_eligible=False,
            ping_inclusion_reason="已启用车辆段长 Ping",
        )

        GroundUnattendedSupervisor._apply_train_policy(
            train, policy, priority=True
        )

        assert train.ping_eligible is True
        assert train.deep_collection_eligible is False
        assert train.priority is True


def test_disabled_train_cancels_all_unattended_eligibility() -> None:
    train = GroundUnattendedTrainDTO(
        train_id="train-depot",
        location_class="DEPOT",
        mainline_eligible=True,
        ping_eligible=True,
        deep_collection_eligible=True,
    )

    GroundUnattendedSupervisor._apply_train_policy(
        train, {"enabled": False}, priority=False
    )

    assert train.mainline_eligible is False
    assert train.ping_eligible is False
    assert train.deep_collection_eligible is False


def test_second_round_starts_only_after_every_eligible_train_is_covered() -> None:
    first_round = [
        _train("a", status="COVERED", attempts=1, rounds=1),
        _train("b", status="PARTIAL", attempts=1, rounds=0),
    ]
    assert [
        item.train_id
        for item in DeepMrCollectionScheduler.ordered_candidates(
            first_round, queue_order=["a", "b"]
        )
    ] == ["b"]
    second_round = [
        _train("a", status="COVERED", attempts=1, rounds=1),
        _train("b", priority=True, status="COVERED", attempts=1, rounds=1),
    ]
    assert [
        item.train_id
        for item in DeepMrCollectionScheduler.ordered_candidates(
            second_round, queue_order=["a", "b"]
        )
    ] == ["b", "a"]


def test_same_rank_uses_persisted_random_queue_order() -> None:
    trains = [_train("a"), _train("b"), _train("c")]
    first = DeepMrCollectionScheduler.ordered_candidates(
        trains, queue_order=["c", "a", "b"]
    )
    second = DeepMrCollectionScheduler.ordered_candidates(
        trains, queue_order=["c", "a", "b"]
    )
    assert [item.train_id for item in first] == ["c", "a", "b"]
    assert first == second


def test_daily_queue_reproducibly_appends_trains_seen_later(tmp_path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="site-a")
    run = repository.create_or_get_run(
        run_id="run-queue",
        run_date="2026-07-25",
        scheduled_start_at="2026-07-25T07:00:00+08:00",
        scheduled_end_at="2026-07-25T23:00:00+08:00",
    )
    scheduler = object.__new__(DeepMrCollectionScheduler)
    scheduler.site_id = "site-a"
    scheduler.repository = repository

    initial = scheduler._ensure_queue(run["run_id"], [_train("a"), _train("b")])
    expanded = scheduler._ensure_queue(
        run["run_id"], [_train("a"), _train("b"), _train("c"), _train("d")]
    )
    repeated = scheduler._ensure_queue(
        run["run_id"], [_train("a"), _train("b"), _train("c"), _train("d")]
    )

    assert expanded[:2] == initial
    assert set(expanded) == {"a", "b", "c", "d"}
    assert repeated == expanded
    assert repository.get_daily_queue(run["run_id"])["queue_order"] == expanded


def test_collecting_train_starts_only_the_missing_endpoint() -> None:
    train = _train("train-a", status="COLLECTING")
    train.update(
        {
            "operations": {"CT": "operation-ct"},
            "endpoints": [
                {"endpoint": "CT", "device_id": 1, "management_ip": "10.0.0.1"},
                {"endpoint": "CW", "device_id": 2, "management_ip": "10.0.0.2"},
            ],
        }
    )

    selected = DeepMrCollectionScheduler._startable_endpoints(train, {"1"})

    assert [row["endpoint"] for row in selected] == ["CW"]


def test_failed_deep_operation_persistence_requests_collection_stop() -> None:
    started = SimpleNamespace(
        controller_task_id="operation-a", session_id="session-a", started_at=""
    )
    stopped: list[tuple[str, str]] = []
    events: list[dict] = []
    train_updates: list[dict] = []

    class _Repository:
        def list_deep_operations(self, _run_id, *, active_only=False):
            return []

        def list_ping_summaries(self, _run_id):
            return []

        def add_event(self, **values):
            events.append(values)

        def save_deep_operation(self, _values):
            raise sqlite3.OperationalError("journal unavailable")

        def update_train_run(self, *_args, **_kwargs):
            train_updates.append(_kwargs)

    train = _train("train-a")
    train["endpoints"] = [
        {
            "endpoint": "CT",
            "device_id": 1,
            "management_ip": "10.0.0.1",
            "mr_id": "mr-a",
        }
    ]
    scheduler = object.__new__(DeepMrCollectionScheduler)
    scheduler.site_id = "site-a"
    scheduler._last_batch_at = 0
    scheduler.repository = _Repository()
    scheduler.policy = SimpleNamespace(
        allocations=lambda *_args: [],
        can_start=lambda **_kwargs: SimpleNamespace(allowed=True, message=""),
    )
    scheduler.application_service = SimpleNamespace(
        start_local_collection=lambda _request: started,
        list_operations=lambda **_kwargs: [],
        stop_operation=lambda operation_id, **_kwargs: stopped.append(
            (operation_id, _kwargs["stop_reason"])
        ),
    )
    scheduler._ensure_queue = lambda _run_id, _trains: ["train-a"]
    scheduler._build_start_request = lambda *_args: SimpleNamespace(
        config=SimpleNamespace(fping=SimpleNamespace(target="10.0.0.1"))
    )
    scheduler._stop_executor = _ImmediateExecutor()
    scheduler._stop_futures = {}
    scheduler._force_stop_futures = {}
    profile = SimpleNamespace(
        start_jitter_seconds=0,
        max_active_trains=1,
        max_active_mrs=1,
        max_starting_mrs=1,
        max_finalizing_mrs=1,
        start_batch_size=1,
    )

    scheduler._fill_slots("run-a", profile, [train], [])

    assert stopped == [("operation-a", "ground_unattended:deep_operation_persistence_failed")]
    assert events[0]["event_type"] == "unattended_deep_fping_starting"
    assert events[1]["event_type"] == "deep_collection_stop_requested"
    assert len(train_updates) == 1
    assert "operations_json" not in train_updates[0]
    assert "journal unavailable" in train_updates[0]["failure_reason"]


def test_failed_collection_start_is_counted_and_observes_start_jitter(monkeypatch) -> None:
    starts: list[str] = []
    updates: list[dict] = []
    train = _train("train-a")
    train["endpoints"] = [
        {
            "endpoint": "CT",
            "device_id": 1,
            "management_ip": "10.0.0.1",
            "mr_id": "mr-a",
        }
    ]
    scheduler = object.__new__(DeepMrCollectionScheduler)
    scheduler.site_id = "site-a"
    scheduler._last_batch_at = 0
    scheduler.repository = SimpleNamespace(
        list_deep_operations=lambda _run_id, active_only=False: [],
        list_ping_summaries=lambda _run_id: [],
        add_event=lambda **_values: None,
        update_train_run=lambda _run_id, _train_id, **values: updates.append(values),
    )
    scheduler.policy = SimpleNamespace(
        allocations=lambda *_args: [],
        can_start=lambda **_kwargs: SimpleNamespace(allowed=True, message=""),
    )

    def fail_start(_request):
        starts.append("attempt")
        raise OnlineMrApplicationError("DEVICE_BUSY", "device is busy")

    scheduler.application_service = SimpleNamespace(
        start_local_collection=fail_start, list_operations=lambda **_kwargs: []
    )
    scheduler._ensure_queue = lambda _run_id, _trains: ["train-a"]
    scheduler._build_start_request = lambda *_args: SimpleNamespace(
        config=SimpleNamespace(fping=SimpleNamespace(target="10.0.0.1"))
    )
    monotonic_values = iter((100.0, 101.0))
    monkeypatch.setattr("time.monotonic", lambda: next(monotonic_values))
    profile = SimpleNamespace(
        start_jitter_seconds=5,
        max_active_trains=1,
        max_active_mrs=1,
        max_starting_mrs=1,
        max_finalizing_mrs=1,
        start_batch_size=1,
    )

    scheduler._fill_slots("run-a", profile, [train], [])
    scheduler._fill_slots("run-a", profile, [train], [])

    assert starts == ["attempt"]
    assert updates[0]["attempt_count"] == 1
    assert updates[0]["failure_reason"] == "device is busy"
    candidates = DeepMrCollectionScheduler.ordered_candidates(
        [
            _train("train-a", attempts=updates[0]["attempt_count"]),
            _train("train-b"),
        ],
        queue_order=["train-a", "train-b"],
    )
    assert [item.train_id for item in candidates] == ["train-b", "train-a"]


def test_deep_fping_is_forced_and_ct_cw_keep_independent_targets() -> None:
    profile = GroundUnattendedProfileDTO(site_id="site-a")
    profile.deep_fping.enabled = False

    ct = DeepMrCollectionScheduler._required_fping_config(profile, "10.0.0.1")
    cw = DeepMrCollectionScheduler._required_fping_config(profile, "10.0.0.2")

    assert ct.enabled is True
    assert cw.enabled is True
    assert ct.target == "10.0.0.1"
    assert cw.target == "10.0.0.2"
    assert ct.interval_ms == cw.interval_ms == profile.deep_fping.interval_ms


def test_force_stop_supersedes_pending_normal_stop_and_collects_failures() -> None:
    operation_id = "operation-pending-stop"
    allocation_state = {"active": True}
    events: list[dict] = []
    force_calls: list[str] = []

    def force_stop(current_operation_id: str, **_kwargs):
        force_calls.append(current_operation_id)
        raise RuntimeError("force stop failed")

    allocation = SimpleNamespace(
        automated=True,
        operation=SimpleNamespace(controller_task_id=operation_id),
    )
    scheduler = object.__new__(DeepMrCollectionScheduler)
    scheduler.site_id = "site-a"
    scheduler.repository = SimpleNamespace(add_event=lambda **values: events.append(values))
    scheduler.application_service = SimpleNamespace(force_stop_operation=force_stop)
    scheduler.policy = SimpleNamespace(
        allocations=lambda *_args: [allocation] if allocation_state["active"] else []
    )
    scheduler._active_operations = lambda: []
    scheduler._lock = threading.RLock()
    scheduler._stop_executor = _ImmediateExecutor()
    normal_future = Future()
    scheduler._stop_futures = {operation_id: normal_future}
    scheduler._force_stop_futures = {}
    scheduler._superseded_stop_operation_ids = set()

    assert scheduler.force_stop_all("run-a", reason="deadline") == [operation_id]
    assert force_calls == [operation_id]
    assert operation_id in scheduler._superseded_stop_operation_ids

    assert scheduler.force_stop_all("run-a", reason="deadline") == []
    assert force_calls == [operation_id]

    allocation_state["active"] = False
    scheduler._collect_finished_stop_futures("run-a")
    assert scheduler.has_active_automated() is False
    assert scheduler.active_automated_operation_ids() == []
    assert any(
        event["event_type"] == "deep_collection_force_stop_failed"
        for event in events
    )

    normal_future.set_exception(RuntimeError("normal stop failed"))
    scheduler._collect_finished_stop_futures("run-a")
    assert any(
        event["event_type"] == "deep_collection_stop_failed" for event in events
    )
    assert operation_id not in scheduler._superseded_stop_operation_ids


def test_train_coverage_waits_for_both_endpoints_and_is_counted_once(tmp_path) -> None:
    repository = GroundUnattendedRepository(tmp_path / "index.sqlite", site_id="site-a")
    run = repository.create_or_get_run(
        run_id="run-a",
        run_date="2026-07-25",
        scheduled_start_at="2026-07-25T07:00:00+08:00",
        scheduled_end_at="2026-07-25T23:00:00+08:00",
    )
    repository.upsert_train_state(
        run["run_id"],
        run["run_date"],
        {
            "train_id": "train-a",
            "deep_collection_eligible": True,
            "endpoints": [
                {"endpoint": "CT", "device_id": 1, "management_ip": "10.0.0.1"},
                {"endpoint": "CW", "device_id": 2, "management_ip": "10.0.0.2"},
            ],
        },
        ap_identity="ap-a",
        same_ap_since="2026-07-25T08:00:00+08:00",
    )
    repository.update_train_run(
        run["run_id"],
        "train-a",
        coverage_status="COLLECTING",
        attempt_count=1,
        operations_json={"CT": "operation-ct"},
    )
    _save_completed_operation(repository, run["run_id"], "operation-ct", "CT")
    scheduler = object.__new__(DeepMrCollectionScheduler)
    scheduler.site_id = "site-a"
    scheduler.repository = repository
    scheduler.application_service = _CompletedApplicationService()
    profile = SimpleNamespace(minimum_valid_collection_minutes=10)

    scheduler._update_train_coverage(run["run_id"], profile)
    assert (
        repository.get_train_run(run["run_id"], "train-a")["coverage_status"]
        == "COLLECTING"
    )

    repository.update_train_run(
        run["run_id"],
        "train-a",
        operations_json={"CT": "operation-ct", "CW": "operation-cw"},
    )
    _save_completed_operation(repository, run["run_id"], "operation-cw", "CW")
    scheduler._update_train_coverage(run["run_id"], profile)
    covered = repository.get_train_run(run["run_id"], "train-a")
    assert covered["coverage_status"] == "COVERED"
    assert covered["covered_rounds"] == 1
    assert covered["operations"] == {}

    scheduler._update_train_coverage(run["run_id"], profile)
    assert repository.get_train_run(run["run_id"], "train-a")["covered_rounds"] == 1


def _train(train_id: str, *, priority=False, status="NOT_SEEN", attempts=0, rounds=0):
    return {
        "train_id": train_id,
        "priority": priority,
        "coverage_status": status,
        "attempt_count": attempts,
        "covered_rounds": rounds,
        "deep_collection_eligible": True,
    }


def _save_completed_operation(
    repository, run_id: str, operation_id: str, endpoint: str
):
    repository.save_deep_operation(
        {
            "operation_id": operation_id,
            "site_id": "site-a",
            "run_id": run_id,
            "train_id": "train-a",
            "mr_id": f"mr-{endpoint.casefold()}",
            "mr_position_code": endpoint,
            "session_id": f"session-{endpoint.casefold()}",
            "state": "COMPLETED",
            "started_at": "2026-07-25T08:00:00+08:00",
            "ended_at": "2026-07-25T08:12:00+08:00",
            "stop_reason": "preferred_duration_reached",
            "error_summary": "",
            "finalization_complete": 1,
            "package_verified": 1,
            "updated_at": "2026-07-25T08:12:00+08:00",
        }
    )


class _CompletedApplicationService:
    @staticmethod
    def get_operation(*_args, **_kwargs):
        return SimpleNamespace(duration_minutes=12)


class _ImmediateExecutor:
    @staticmethod
    def submit(callback, *args, **kwargs):
        future = Future()
        try:
            future.set_result(callback(*args, **kwargs))
        except BaseException as exc:
            future.set_exception(exc)
        return future
