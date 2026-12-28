from __future__ import annotations

import errno
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from netconsole.core import app_logger
from netconsole.core.paths import PathResolver
import pytest


def _write_from_process(root: str, process_index: int) -> None:
    paths = PathResolver(Path(root))
    app_logger.configure_path_resolver(paths)
    for index in range(100):
        app_logger.log_info(f"PROCESS_{process_index}_{index}", "parallel")


def configure(tmp_path):
    paths = PathResolver(tmp_path)
    app_logger.configure_path_resolver(paths)
    return paths


def test_log_path_is_resolved_only_for_default_log_operations(tmp_path, monkeypatch):
    resolver = PathResolver(data_root=tmp_path / "default")
    resolutions = []

    def resolve_default():
        resolutions.append(resolver)
        return resolver

    monkeypatch.setattr(app_logger, "_paths", None)
    monkeypatch.setattr(app_logger, "PathResolver", resolve_default)
    explicit = tmp_path / "explicit" / "logs" / "app.log"
    app_logger.log_info("EXPLICIT", log_path=explicit)
    assert app_logger.get_logs(log_path=explicit).rows[0]["event"] == "EXPLICIT"
    app_logger.clear_logs(log_path=explicit)
    assert resolutions == []

    app_logger.log_info("DEFAULT")
    assert app_logger.read_logs()[0]["event"] == "DEFAULT"
    assert resolutions == [resolver]

    configured = PathResolver(data_root=tmp_path / "configured")
    app_logger.configure_path_resolver(configured)
    app_logger.log_info("CONFIGURED")
    assert "CONFIGURED" in configured.app_log_path.read_text(encoding="utf-8")
    assert resolutions == [resolver]


def test_scoped_log_path_takes_precedence_for_worker_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(app_logger, "_paths", None)
    monkeypatch.setattr(app_logger, "PathResolver", lambda: pytest.fail("default root was resolved"))
    approved = tmp_path / "approved" / "runtime" / "logs" / "app.log"

    with app_logger.use_log_path(lambda: approved):
        app_logger.log_info("APPROVED_SCOPE")

    assert app_logger.get_logs(log_path=approved).rows[0]["event"] == "APPROVED_SCOPE"
    assert app_logger._paths is None


def test_app_logger_writes_and_reads_levels_keyword_and_export(tmp_path):
    paths = configure(tmp_path)

    app_logger.log_info("APP_START", "软件启动")
    app_logger.log_warning("WARN_EVENT", "check me")
    app_logger.log_error("ERROR_EVENT", "boom")

    assert paths.app_log_path.exists()
    assert [item["event"] for item in app_logger.read_logs()] == ["ERROR_EVENT", "WARN_EVENT", "APP_START"]
    assert [item["event"] for item in app_logger.read_logs(keyword="check")] == ["WARN_EVENT"]
    assert [item["event"] for item in app_logger.read_logs(level="ERROR")] == ["ERROR_EVENT"]
    assert '"format":"netconsole-event-v1"' in paths.app_log_path.read_text(encoding="utf-8")

    target = tmp_path / "exported.txt"
    app_logger.export_logs(target)
    assert target.read_text(encoding="utf-8") == paths.app_log_path.read_text(encoding="utf-8")


def test_app_logger_clear_logs(tmp_path):
    paths = configure(tmp_path)
    app_logger.log_info("APP_START", "software started")

    app_logger.clear_logs()

    assert paths.app_log_path.read_text(encoding="utf-8") == ""
    assert app_logger.read_logs() == []


def test_app_logger_rotates_and_reads_across_runtime_log_files(tmp_path, monkeypatch):
    paths = configure(tmp_path)
    monkeypatch.setattr(app_logger, "APP_LOG_MAX_BYTES", 120)

    for index in range(8):
        app_logger.log_info(f"EVENT_{index}", "x" * 30)

    files = app_logger.log_files(paths.app_log_path)
    page = app_logger.get_logs(page=1, page_size=200)
    target = tmp_path / "all-runtime-logs.txt"
    app_logger.export_logs(target)

    assert len(files) > 1
    assert page.state.total_items == 8
    assert page.rows[0]["event"] == "EVENT_7"
    assert "EVENT_0" in target.read_text(encoding="utf-8")

    app_logger.clear_logs()
    assert app_logger.read_logs() == []
    assert not list(paths.logs_dir.glob("app-*.log"))


def test_app_logger_rotates_across_local_date_boundary(tmp_path):
    paths = configure(tmp_path)
    paths.app_log_path.parent.mkdir(parents=True, exist_ok=True)
    paths.app_log_path.write_text("previous day\n", encoding="utf-8")
    previous = (datetime.now() - timedelta(days=1)).timestamp()
    os.utime(paths.app_log_path, (previous, previous))

    app_logger.log_info("NEW_DAY", "ready")

    assert "NEW_DAY" in paths.app_log_path.read_text(encoding="utf-8")
    assert len(list(paths.logs_dir.glob("app-*.log"))) == 1


def test_app_logger_sanitizes_sensitive_detail(tmp_path):
    paths = configure(tmp_path)

    app_logger.log_info(
        "DEVICE_CREATED",
        "password=secret ssh_password=ssh123 telnet_password=tel123 snmpv3_auth_password=A1B2 snmpv3_priv_password=P9Q8 密码=中文密码",
    )

    content = paths.app_log_path.read_text(encoding="utf-8")
    assert "secret" not in content
    assert "ssh123" not in content
    assert "tel123" not in content
    assert "A1B2" not in content
    assert "P9Q8" not in content
    assert "中文密码" not in content
    assert "***" in content


def test_export_logs_creates_empty_file_when_log_missing(tmp_path):
    configure(tmp_path)
    target = Path(tmp_path) / "empty.txt"

    app_logger.export_logs(target)

    assert target.exists()
    assert target.read_text(encoding="utf-8") == ""


def test_get_logs_paginates_large_log_without_returning_all_rows(tmp_path):
    paths = configure(tmp_path)
    paths.app_log_path.parent.mkdir(parents=True, exist_ok=True)
    with paths.app_log_path.open("w", encoding="utf-8") as file:
        for index in range(100_000):
            level = "ERROR" if index % 1000 == 0 else "INFO"
            file.write(f"2026-06-18 10:00:00 | {level} | EVENT_{index:06d} | detail {index}\n")

    first_page = app_logger.get_logs(page=1, page_size=200)
    second_page = app_logger.get_logs(page=2, page_size=200)
    error_page = app_logger.get_logs(page=1, page_size=500, level="ERROR")

    assert len(first_page.rows) == 200
    assert first_page.state.total_items == 100_000
    assert first_page.state.total_pages == 500
    assert first_page.rows[0]["event"] == "EVENT_099999"
    assert second_page.rows[0]["event"] == "EVENT_099799"
    assert len(error_page.rows) == 100
    assert all(row["level"] == "ERROR" for row in error_page.rows)


def test_get_logs_supports_keyword_with_pagination(tmp_path):
    paths = configure(tmp_path)
    paths.app_log_path.parent.mkdir(parents=True, exist_ok=True)
    paths.app_log_path.write_text(
        "\n".join(
            [
                "2026-06-18 10:00:00 | INFO | APP_START | ready",
                "2026-06-18 10:00:01 | WARNING | DEVICE_WARN | check target",
                "2026-06-18 10:00:02 | ERROR | DEVICE_ERROR | target failed",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    page = app_logger.get_logs(page=1, page_size=200, keyword="target")

    assert [row["event"] for row in page.rows] == ["DEVICE_ERROR", "DEVICE_WARN"]
    assert page.state.total_items == 2


def test_app_logger_handles_concurrent_writes_without_line_corruption(tmp_path):
    paths = configure(tmp_path)
    total_threads = 100
    writes_per_thread = 50

    def write_logs(thread_index: int) -> None:
        for item_index in range(writes_per_thread):
            app_logger.log_info(f"THREAD_{thread_index}_{item_index}", "并发日志")

    with ThreadPoolExecutor(max_workers=total_threads) as executor:
        list(executor.map(write_logs, range(total_threads)))

    lines = paths.app_log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == total_threads * writes_per_thread
    assert all(len(line.split(" | ", 3)) == 4 for line in lines)
    assert all("并发日志" in line for line in lines)


def test_app_logger_write_failure_does_not_escape_to_caller(tmp_path, monkeypatch, capsys):
    paths = configure(tmp_path)

    @contextmanager
    def failing_lock(_path):
        raise OSError(errno.EDEADLK, "Resource deadlock avoided")
        yield

    monkeypatch.setattr(app_logger, "interprocess_file_lock", failing_lock)

    app_logger.log_info("LOCK_FAILED", "password=secret")

    captured = capsys.readouterr()
    assert "LOG_WRITE_FAILED" in captured.err
    assert "Resource deadlock avoided" in captured.err
    assert "secret" not in captured.err
    assert not paths.app_log_path.exists()


@pytest.mark.parametrize(
    "failure",
    [
        PermissionError(errno.EACCES, "permission denied"),
        OSError(errno.ENOSPC, "no space left on device"),
        OSError(errno.EBUSY, "resource busy"),
    ],
)
def test_app_logger_self_failure_is_suppressed_and_recovers_once(
    tmp_path, monkeypatch, capsys, failure
):
    paths = configure(tmp_path)
    original_lock = app_logger.interprocess_file_lock

    @contextmanager
    def failing_lock(_path):
        raise failure
        yield

    clock = [100.0]
    traceback_calls = 0
    original_format = app_logger.traceback.format_exception

    def counted_format(*args, **kwargs):
        nonlocal traceback_calls
        traceback_calls += 1
        return original_format(*args, **kwargs)

    monkeypatch.setattr(app_logger.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(app_logger.traceback, "format_exception", counted_format)
    monkeypatch.setattr(app_logger, "interprocess_file_lock", failing_lock)
    for _index in range(1_000):
        app_logger.log_info("WRITE_FAILURE", "password=must-not-leak")
        clock[0] += 0.061

    monkeypatch.setattr(app_logger, "interprocess_file_lock", original_lock)
    app_logger.log_info("WRITE_RECOVERY", "ready")

    lines = capsys.readouterr().err.splitlines()
    assert sum("LOG_WRITE_FAILED" in line for line in lines) == 2
    assert sum("LOG_WRITE_RECOVERED" in line for line in lines) == 1
    assert any("repeated=" in line for line in lines)
    assert "must-not-leak" not in "\n".join(lines)
    assert traceback_calls == 1
    assert paths.app_log_path.exists()


def test_application_log_summarizes_one_megabyte_payload(tmp_path):
    paths = configure(tmp_path)
    payload = "CLI-OUTPUT:" + "x" * (1024 * 1024)

    app_logger.log_info("DEVICE_COMMAND_COMPLETED", payload)

    content = paths.app_log_path.read_text(encoding="utf-8")
    assert len(content.encode("utf-8")) <= app_logger.APPLICATION_LOG_MAX_BYTES + 128
    assert "payload_truncated=true" in content
    assert "original_bytes=" in content
    assert payload not in content


def test_debug_log_is_disabled_by_default_and_explicitly_enabled(tmp_path, monkeypatch):
    paths = configure(tmp_path)
    monkeypatch.delenv("NETCONSOLE_LOG_LEVEL", raising=False)
    app_logger.log_debug("DEBUG_HIDDEN", "detail")
    assert not paths.app_log_path.exists()

    monkeypatch.setenv("NETCONSOLE_LOG_LEVEL", "DEBUG")
    app_logger.log_debug("DEBUG_VISIBLE", "detail")
    assert "DEBUG_VISIBLE" in paths.app_log_path.read_text(encoding="utf-8")


def test_app_logger_rotation_ebusy_uses_backoff_and_recovers(tmp_path, monkeypatch, capsys):
    paths = configure(tmp_path)
    monkeypatch.setattr(app_logger, "APP_LOG_MAX_BYTES", 120)
    original_replace = Path.replace
    attempts = 0

    def busy_replace(source: Path, target: Path):
        nonlocal attempts
        if source.resolve() == paths.app_log_path.resolve():
            attempts += 1
            if attempts <= 4:
                raise OSError(errno.EBUSY, "resource busy")
        return original_replace(source, target)

    clock = [100.0]
    monkeypatch.setattr(app_logger.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(Path, "replace", busy_replace)
    app_logger.log_info("SEED", "x" * 40)
    for _ in range(1_000):
        app_logger.log_info("BUSY", "x" * 40)
    assert attempts == 1
    for delay in (30, 60, 120):
        clock[0] += delay
        app_logger.log_info("BUSY_RETRY", "x" * 40)
    clock[0] += 300
    app_logger.log_info("RECOVER", "ready")
    assert attempts == 5
    assert len(list(paths.logs_dir.glob("app-*.log"))) >= 1
    assert "APP_LOG_ROTATION_RECOVERED" in capsys.readouterr().err


def test_app_logger_two_processes_keep_rolling_files_and_lines(tmp_path):
    configure(tmp_path)
    context = __import__("multiprocessing").get_context("spawn")
    processes = [context.Process(target=_write_from_process, args=(str(tmp_path), index)) for index in range(3)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=30)
        assert process.exitcode == 0
    files = app_logger.log_files(PathResolver(tmp_path).app_log_path)
    lines = sum(path.read_text(encoding="utf-8").count("\n") for path in files)
    assert lines == 300
    assert len(files) >= 1
    assert all(path.stat().st_size > 0 for path in files)
