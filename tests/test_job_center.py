from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from netconsole.core.paths import PathResolver
from netconsole.models.task_snapshot import TaskSnapshot
from netconsole.models.task_state import TERMINAL_TASK_STATES, TaskState
from netconsole.services.background_job import BackgroundJob
from tests.support.legacy_background_tasks import (
    BackgroundTaskCancelled,
    run_background_task,
)
from netconsole.services.export.export_job import ExportJob
from netconsole.services.export.export_progress import error_event as export_error_event
from netconsole.services.job_center.job_context import JobContext
from netconsole.services.job_center.job_events import (
    cancelled_event,
    error_event,
    finished_event,
    log_event,
    progress_event,
)
from netconsole.services.job_center.job_registry import (
    register_handler,
    registered_task_types,
)
from netconsole.services.job_center.job_runner import run_job
from netconsole.services.job_center.task_application_service import TaskApplicationService
from netconsole.services.job_center.worker_protocol import (
    bind_worker_protocol_stream,
    encode_event,
    encode_event_bytes,
    feed_jsonl,
    parse_event_line,
    parse_worker_event_line,
    write_event,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _jsonl_events(result: subprocess.CompletedProcess[str]) -> list[dict[str, object]]:
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert lines
    return [json.loads(line) for line in lines]


def test_registry_contains_all_existing_task_types() -> None:
    tasks = set(registered_task_types())

    assert {
        "ac_command_action_execute",
        "device_csv_import",
        "device_connection_test",
        "site_retention_apply",
        "site_retention_scan",
        "file_management_download",
        "file_management_mesh_import",
        "mesh_mr_profiles_refresh",
        "traffic_local_iperf_server",
        "traffic_local_iperf_client",
        "traffic_local_fping",
    } <= tasks


def test_all_native_background_job_entrypoints_are_registered() -> None:
    """Guard every direct BackgroundJob call against an unregistered task type."""

    native_entrypoints = {
        "ac_command_action_execute",
        "ac_fit_ap_delete_many",
        "file_management_download",
        "file_management_mesh_import",
        "fit_ap_metadata_import",
        "fit_ap_metadata_save",
        "ground_syslog_delete",
        "omnipeek_name_table_preview",
        "online_mr_collection_start",
        "open_source_notice_scan",
        "system_maintenance_cleanup",
    }

    assert native_entrypoints <= set(registered_task_types())


def test_omnipeek_preview_handler_uses_v2_service(monkeypatch: pytest.MonkeyPatch) -> None:
    from netconsole.services.job_center.handlers import ac_jobs

    monkeypatch.setattr(
        ac_jobs,
        "build_omnipeek_name_table_preview",
        lambda *_args: {
            "items": [],
            "source_counts": {},
            "stats": {"total": 0},
            "config": {},
        },
    )

    result = run_job(BackgroundJob(job_id="omnipeek-native", task_type="omnipeek_name_table_preview"))

    assert result.ok is True
    assert result.result["stats"]["total"] == 0


def test_task_state_transition_model_covers_every_state_and_rejects_late_overwrites() -> None:
    active = frozenset({TaskState.PENDING, TaskState.STARTING, TaskState.RUNNING, TaskState.STOPPING})
    def snapshot(state: TaskState) -> TaskSnapshot:
        return TaskSnapshot(
            task_id="model-task", task_type="model", task_name="模型任务", status=state,
            created_time="2026-01-01T00:00:00Z", updated_time="2026-01-01T00:00:00Z",
        )

    for current in TaskState:
        for target in TaskState:
            allowed = TaskApplicationService._allowed_from(
                snapshot(current), "state", {"state": target.value},
            )
            if current in TERMINAL_TASK_STATES:
                expected = {current} if target is current else set()
            elif target is TaskState.PENDING:
                expected = {TaskState.PENDING}
            elif target is TaskState.STARTING:
                expected = {TaskState.PENDING, TaskState.STARTING}
            elif target is TaskState.RUNNING:
                expected = {TaskState.PENDING, TaskState.STARTING, TaskState.RUNNING}
            else:
                expected = active
            assert allowed == expected, (current, target, allowed, expected)

    for terminal in TERMINAL_TASK_STATES:
        assert TaskApplicationService._allowed_from(snapshot(terminal), "finished", {}) == set()


def test_device_csv_import_uses_native_handler_not_legacy_dispatch() -> None:
    from netconsole.services.job_center.handlers import device_jobs, legacy_tasks

    assert device_jobs.HANDLERS["device_csv_import"].__name__ == "run_device_csv_import"
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="device_csv_import", params={})
        )


def test_retired_car_network_point_table_load_preserves_neighboring_jobs() -> None:
    from netconsole.services.job_center.handlers import legacy_tasks

    registered = set(registered_task_types())
    assert "car_network_point_table_load" not in registered
    assert {"car_network_point_table_import", "car_network_generate_point_table", "car_network_save_point_table"} <= registered
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="car_network_point_table_load", params={})
        )


def test_retired_trackside_interface_history_preserves_trackside_jobs() -> None:
    from netconsole.services.job_center.handlers import legacy_tasks

    registered = set(registered_task_types())
    assert "trackside_interface_history_page" not in registered
    assert {"trackside_ap_plan_refresh", "trackside_ap_optical_update"} <= registered
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="trackside_interface_history_page", params={})
        )


@pytest.mark.parametrize("task_type", ("vehicle_mr_mapping_load", "vehicle_mr_event_page", "vehicle_mr_history_query"))
def test_retired_vehicle_mr_read_tasks_use_native_query_api(task_type: str) -> None:
    from netconsole.services.job_center.handlers import legacy_tasks

    assert task_type not in set(registered_task_types())
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(BackgroundJob(task_type=task_type, params={}))


def test_file_management_navigation_refresh_is_replaced_by_native_api() -> None:
    from netconsole.services.job_center.handlers import legacy_tasks

    assert "file_management_navigation_refresh" not in set(registered_task_types())
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="file_management_navigation_refresh", params={})
        )


def test_fit_ap_extension_commit_uses_native_handler_not_legacy_dispatch() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, legacy_tasks

    assert ac_jobs.HANDLERS["fit_ap_extension_commit"] is ac_jobs.fit_ap_extension_commit
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="fit_ap_extension_commit", params={})
        )


def test_ac_ap_extension_save_uses_native_handler_not_legacy_dispatch() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, legacy_tasks

    assert ac_jobs.HANDLERS["ac_ap_extension_save"] is ac_jobs.ac_ap_extension_save
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="ac_ap_extension_save", params={})
        )


def test_ac_ap_extension_delete_and_clear_use_native_handlers_not_legacy_dispatch() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, legacy_tasks

    assert ac_jobs.HANDLERS["ac_ap_extension_delete"] is ac_jobs.ac_ap_extension_delete
    assert ac_jobs.HANDLERS["ac_ap_extension_clear"] is ac_jobs.ac_ap_extension_clear
    for task_type in ("ac_ap_extension_delete", "ac_ap_extension_clear"):
        with pytest.raises(ValueError, match="不支持的后台任务类型"):
            legacy_tasks.run_background_task(BackgroundJob(task_type=task_type, params={}))


def test_ac_ap_extensions_refresh_uses_native_handler_not_legacy_dispatch() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, legacy_tasks

    assert ac_jobs.HANDLERS["ac_ap_extensions_refresh"] is ac_jobs.ac_ap_extensions_refresh
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="ac_ap_extensions_refresh", params={})
        )


def test_ac_station_overview_value_save_uses_native_handler_not_legacy_dispatch() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, legacy_tasks

    assert ac_jobs.HANDLERS["ac_station_overview_value_save"] is ac_jobs.ac_station_overview_value_save
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="ac_station_overview_value_save", params={})
        )


def test_ac_devices_refresh_is_replaced_by_native_ac_info_refresh() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, legacy_tasks

    assert "ac_devices_refresh" not in ac_jobs.HANDLERS
    assert "ac_info_refresh" in ac_jobs.HANDLERS
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="ac_devices_refresh", params={})
        )


def test_fit_ap_metadata_import_uses_native_handler_not_legacy_dispatch() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, legacy_tasks

    assert ac_jobs.HANDLERS["fit_ap_metadata_import"] is ac_jobs.fit_ap_metadata_import
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="fit_ap_metadata_import", params={})
        )


def test_fit_ap_metadata_save_uses_native_ac_handler_not_legacy_dispatch() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, device_jobs, legacy_tasks

    assert ac_jobs.HANDLERS["fit_ap_metadata_save"] is ac_jobs.fit_ap_metadata_save
    assert "fit_ap_metadata_save" not in device_jobs.HANDLERS
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="fit_ap_metadata_save", params={})
        )


def test_ac_fit_ap_refreshes_use_native_handlers_not_legacy_dispatch() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, legacy_tasks

    for task_type, handler in (
        ("ac_fit_ap_resources_refresh", ac_jobs.ac_fit_ap_resources_refresh),
        ("ac_fit_ap_optical_refresh", ac_jobs.ac_fit_ap_optical_refresh),
    ):
        assert ac_jobs.HANDLERS[task_type] is handler
        with pytest.raises(ValueError, match="不支持的后台任务类型"):
            legacy_tasks.run_background_task(BackgroundJob(task_type=task_type, params={}))


def test_unused_ac_history_page_tasks_are_not_registered() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, legacy_tasks

    for task_type in ("ac_station_online_history_page", "ac_ap_history_page"):
        assert task_type not in ac_jobs.HANDLERS
        with pytest.raises(ValueError, match="不支持的后台任务类型"):
            legacy_tasks.run_background_task(BackgroundJob(task_type=task_type, params={}))


def test_ac_fit_ap_delete_many_uses_native_handler_not_legacy_dispatch() -> None:
    from netconsole.services.job_center.handlers import ac_jobs, legacy_tasks

    assert ac_jobs.HANDLERS["ac_fit_ap_delete_many"] is ac_jobs.ac_fit_ap_delete_many
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="ac_fit_ap_delete_many", params={})
        )


def test_unused_fit_ap_detail_load_is_not_registered() -> None:
    from netconsole.services.job_center.handlers import device_jobs, legacy_tasks

    assert "fit_ap_detail_load" not in device_jobs.HANDLERS
    with pytest.raises(ValueError, match="不支持的后台任务类型"):
        legacy_tasks.run_background_task(
            BackgroundJob(task_type="fit_ap_detail_load", params={})
        )


def test_job_events_use_complete_common_fields() -> None:
    events = [
        progress_event("job-1", "query", 1, 2, "查询中"),
        log_event("job-1", "日志"),
        finished_event("job-1", {"count": 2}),
        error_event("job-1", "失败", traceback_text="trace"),
        cancelled_event("job-1"),
    ]
    required = {
        "type",
        "job_id",
        "stage",
        "current",
        "total",
        "message",
        "result",
        "error",
        "traceback",
        "cancelled",
    }

    assert all(required <= event.keys() for event in events)
    assert events[-1]["type"] == "cancelled"
    assert events[-1]["cancelled"] is True


def test_worker_protocol_handles_partial_jsonl_and_diagnostics() -> None:
    first = encode_event(progress_event("job-1", "query", 1, 2, "查询中"))
    second = encode_event(finished_event("job-1", {"count": 2}))
    split_at = len(first) // 2

    events, diagnostics, remainder = feed_jsonl("", first[:split_at])
    assert not events
    assert not diagnostics
    events, diagnostics, remainder = feed_jsonl(
        remainder, first[split_at:] + "普通诊断\n" + second
    )

    assert [event["type"] for event in events] == ["progress", "finished"]
    assert diagnostics == ["普通诊断"]
    assert remainder == ""
    assert (
        parse_event_line('{"event":"cancelled","job_id":"job-1"}')["cancelled"] is True
    )


def test_worker_protocol_is_ascii_binary_and_bypasses_cp936_text_wrapper() -> None:
    event = progress_event("job-encoding", "auth", 1, 2, "正在验证设备凭据 · 宁波地铁12号线")
    direct = encode_event_bytes(event)
    raw = io.BytesIO()
    cp936_stdout = io.TextIOWrapper(raw, encoding="cp936", errors="strict", newline="")

    write_event(event, cp936_stdout)
    wrapped = raw.getvalue()

    assert direct == wrapped
    assert all(value < 128 for value in wrapped)
    assert json.loads(wrapped.decode("ascii"))["message"] == "正在验证设备凭据 · 宁波地铁12号线"


def test_worker_protocol_uses_current_stdout_instead_of_invalid_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = io.BytesIO()
    current_stdout = type("CurrentStdout", (), {"buffer": raw})()
    invalid_stdout = type("InvalidStdout", (), {"buffer": None})()
    monkeypatch.setattr(sys, "stdout", current_stdout)
    monkeypatch.setattr(sys, "__stdout__", invalid_stdout)

    write_event(progress_event("job-current", "query", 1, 1, "查询完成"))

    assert json.loads(raw.getvalue().decode("ascii"))["job_id"] == "job-current"


def test_worker_protocol_binding_survives_application_stdout_redirect() -> None:
    protocol = io.BytesIO()
    diagnostics = io.StringIO()

    with bind_worker_protocol_stream(protocol), redirect_stdout(diagnostics):
        print("raw device echo")
        write_event(progress_event("job-bound", "query", 1, 1, "查询完成"))

    assert diagnostics.getvalue() == "raw device echo\n"
    assert json.loads(protocol.getvalue().decode("ascii"))["job_id"] == "job-bound"


def test_worker_protocol_binding_is_visible_to_child_threads() -> None:
    protocol = io.BytesIO()
    diagnostics = io.StringIO()

    def emit_from_thread() -> None:
        write_event(progress_event("job-thread", "query", 1, 1, "查询完成"))

    with bind_worker_protocol_stream(protocol), redirect_stdout(diagnostics):
        thread = threading.Thread(target=emit_from_thread)
        thread.start()
        thread.join(timeout=2)

    assert not thread.is_alive()
    assert diagnostics.getvalue() == ""
    assert json.loads(protocol.getvalue().decode("ascii"))["job_id"] == "job-thread"


def test_worker_protocol_concurrent_frames_remain_parseable() -> None:
    class YieldingBinaryStream:
        def __init__(self) -> None:
            self._buffer = bytearray()
            self._buffer_lock = threading.Lock()

        def write(self, payload: bytes) -> int:
            midpoint = max(1, len(payload) // 2)
            with self._buffer_lock:
                self._buffer.extend(payload[:midpoint])
            time.sleep(0.001)
            with self._buffer_lock:
                self._buffer.extend(payload[midpoint:])
            return len(payload)

        def flush(self) -> None:
            return

        def getvalue(self) -> bytes:
            with self._buffer_lock:
                return bytes(self._buffer)

    worker_count = 16
    frames_per_worker = 16
    protocol = YieldingBinaryStream()
    start = threading.Barrier(worker_count)
    failures: list[BaseException] = []
    failures_lock = threading.Lock()

    def emit_frames(worker: int) -> None:
        try:
            start.wait(timeout=5)
            for frame in range(frames_per_worker):
                write_event(
                    progress_event(
                        f"job-{worker}",
                        "concurrent-write",
                        frame,
                        frames_per_worker,
                        f"frame-{worker}-{frame}",
                    )
                )
        except BaseException as exc:  # pragma: no cover - asserted in parent thread
            with failures_lock:
                failures.append(exc)

    with bind_worker_protocol_stream(protocol):
        threads = [
            threading.Thread(target=emit_frames, args=(worker,))
            for worker in range(worker_count)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

    assert all(not thread.is_alive() for thread in threads)
    assert failures == []
    raw = protocol.getvalue().decode("ascii")
    assert raw.endswith("\n")
    lines = raw.splitlines()
    assert len(lines) == worker_count * frames_per_worker

    observed: set[tuple[str, int]] = set()
    for line in lines:
        event, reason = parse_worker_event_line(line)
        assert reason == ""
        assert event is not None
        observed.add((str(event["job_id"]), int(event["current"])))
    assert observed == {
        (f"job-{worker}", frame)
        for worker in range(worker_count)
        for frame in range(frames_per_worker)
    }


def test_job_runner_returns_structured_cancelled_result() -> None:
    task_type = "test_job_center_cancelled"

    def cancel_handler(_context: JobContext) -> dict[str, object]:
        raise BackgroundTaskCancelled("测试取消")

    register_handler(task_type, cancel_handler)
    result = run_job(BackgroundJob(job_id="job-cancel", task_type=task_type))

    assert result.ok is False
    assert result.cancelled is True
    assert result.to_event()["type"] == "cancelled"


def test_job_runner_promotes_terminal_state_from_result() -> None:
    task_type = "test_job_center_terminal_state"

    def handler(_context: JobContext) -> dict[str, object]:
        return {"count": 1, "terminal_state": "FAILED"}

    register_handler(task_type, handler)
    result = run_job(BackgroundJob(job_id="job-failed-result", task_type=task_type))
    event = result.to_event()

    assert result.ok is True
    assert result.terminal_state == "FAILED"
    assert result.result == {"count": 1}
    assert event["type"] == "finished"
    assert event["terminal_state"] == "FAILED"
    assert event["result"] == {"count": 1}


def test_export_events_reuse_common_protocol() -> None:
    event = export_error_event(
        "export-1", "已取消", output_path="report.xlsx", cancelled=True
    )

    assert event["type"] == "cancelled"
    assert event["event"] == "cancelled"
    assert event["output_path"] == "report.xlsx"
    assert event["cancelled"] is True


@pytest.mark.parametrize(
    "entry",
    [
        [sys.executable, "-m", "netconsole.background_worker"],
        [sys.executable, str(PROJECT_ROOT / "main.py"), "--background-worker"],
        [
            sys.executable,
            str(PROJECT_ROOT / "src" / "netconsole" / "entrypoint.py"),
            "--background-worker",
        ],
    ],
    ids=["module", "main-entry", "frozen-entry"],
)
def test_background_worker_stdout_is_jsonl_only(
    tmp_path: Path, entry: list[str]
) -> None:
    job_path = tmp_path / "job.json"
    job_path.write_text(
        json.dumps(
            {
                "job_id": "unsupported-job",
                "task_type": "unsupported_test_task",
                "params": {},
                "cancel_path": "",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [*entry, "--job", str(job_path)],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 1
    events = _jsonl_events(result)
    assert events[-1]["type"] == "error"
    assert events[-1]["job_id"] == "unsupported-job"


def test_background_worker_emits_cancelled_jsonl(tmp_path: Path) -> None:
    paths = PathResolver(tmp_path)
    cancel_path = tmp_path / "cancel.flag"
    cancel_path.write_text("cancelled", encoding="utf-8")
    job_path = tmp_path / "cancel-job.json"
    job_path.write_text(
        json.dumps(
            BackgroundJob(
                job_id="cancelled-job",
                task_type="online_mr_mark_stale_sessions",
                cancel_path=str(cancel_path),
                params={
                    "site_name": "demo",
                    "app_root": str(paths.app_root),
                    "data_root": str(paths.data_root),
                },
            ).to_dict(),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-m", "netconsole.background_worker", "--job", str(job_path)],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 2
    events = _jsonl_events(result)
    assert events[-1]["type"] == "cancelled"
    assert events[-1]["cancelled"] is True


@pytest.mark.parametrize(
    "entry",
    [
        [sys.executable, "-m", "netconsole.export_worker"],
        [sys.executable, str(PROJECT_ROOT / "main.py"), "--export-worker"],
        [
            sys.executable,
            str(PROJECT_ROOT / "src" / "netconsole" / "entrypoint.py"),
            "--export-worker",
        ],
    ],
    ids=["module", "main-entry", "frozen-entry"],
)
def test_export_worker_stdout_is_jsonl_only(tmp_path: Path, entry: list[str]) -> None:
    output_path = tmp_path / "worker-output.txt"
    tmp_output = tmp_path / "worker-output.txt.tmp"
    job_path = tmp_path / "export-job.json"
    job_path.write_text(
        json.dumps(
            ExportJob(
                job_id="export-worker-job",
                job_type="markdown_text",
                output_path=str(output_path),
                tmp_path=str(tmp_output),
                params={"payload": {"text": "中文导出内容"}},
            ).to_dict(),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [*entry, "--job", str(job_path)],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 0
    events = _jsonl_events(result)
    assert events[-1]["type"] == "finished"
    assert output_path.read_text(encoding="utf-8") == "中文导出内容"
    assert not tmp_output.exists()


def test_export_worker_error_event_cleans_tmp_file(tmp_path: Path) -> None:
    output_path = tmp_path / "failed.txt"
    tmp_output = tmp_path / "failed.txt.tmp"
    tmp_output.write_text("partial", encoding="utf-8")
    job_path = tmp_path / "failed-export-job.json"
    job_path.write_text(
        json.dumps(
            ExportJob(
                job_id="failed-export-job",
                job_type="unsupported_export_task",
                output_path=str(output_path),
                tmp_path=str(tmp_output),
            ).to_dict(),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-m", "netconsole.export_worker", "--job", str(job_path)],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 1
    events = _jsonl_events(result)
    assert events[-1]["type"] == "error"
    assert events[-1]["job_id"] == "failed-export-job"
    assert not tmp_output.exists()
