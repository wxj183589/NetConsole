from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator

from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.core.log_policy import LOG_POLICY
from netconsole.core.paths import PathResolver
from netconsole.core.log_pagination import (
    LogPage,
    get_logs_from_paths,
    iter_logs_from_paths,
)
from netconsole.core.log_event import log_context


_paths: PathResolver | None = None
_scoped_log_path: Callable[[], Path] | None = None
_PATH_GUARD = threading.Lock()
APP_LOG_MAX_BYTES = LOG_POLICY.backend.max_file_bytes
APPLICATION_LOG_MAX_BYTES = LOG_POLICY.application_log.max_event_bytes
_ROTATED_LOG_PATTERN = "app-*.log"
_LOG_FAILURE_GUARD = threading.Lock()
_LOG_FAILURE_COUNT = 0
_ROTATION_GUARD = threading.Lock()


@dataclass
class _LogWriteFailureIncident:
    fingerprint: str = ""
    started_at: float = 0.0
    last_at: float = 0.0
    last_summary_at: float = 0.0
    repeated_since_summary: int = 0
    total_failures: int = 0


_LOG_FAILURE_INCIDENT = _LogWriteFailureIncident()


@dataclass
class _RotationFailureState:
    consecutive_failures: int = 0
    first_failure_at: float = 0.0
    last_failure_at: float = 0.0
    next_retry_at: float = 0.0
    last_reported_failure: int = 0


_ROTATION_FAILURES: dict[Path, _RotationFailureState] = {}
_SENSITIVE_KEYS = (
    "password",
    "ssh_password",
    "telnet_password",
    "snmpv3_auth_password",
    "snmpv3_priv_password",
    "密码",
    "认证密码",
    "加密密码",
    "密码",
    "认证密码",
    "加密密码",
)


def configure_path_resolver(paths: PathResolver) -> None:
    global _paths
    with _PATH_GUARD:
        _paths = paths
    _reset_log_failure_incident()
    with _ROTATION_GUARD:
        _ROTATION_FAILURES.clear()


@contextmanager
def use_log_path(resolve: Callable[[], Path]) -> Iterator[None]:
    """Bind the managed child and its worker threads to an approved log path."""
    global _scoped_log_path
    with _PATH_GUARD:
        previous = _scoped_log_path
        _scoped_log_path = resolve
    try:
        yield
    finally:
        with _PATH_GUARD:
            _scoped_log_path = previous


def log_info(event: str, detail: str = "", *, log_path: Path | None = None) -> None:
    _write_log("INFO", event, detail, log_path=log_path)


def log_warning(event: str, detail: str = "", *, log_path: Path | None = None) -> None:
    _write_log("WARNING", event, detail, log_path=log_path)


def log_error(event: str, detail: str = "", *, log_path: Path | None = None) -> None:
    _write_log("ERROR", event, detail, log_path=log_path)


def log_debug(event: str, detail: str = "", *, log_path: Path | None = None) -> None:
    _write_log("DEBUG", event, detail, log_path=log_path)


def read_logs(keyword: str | None = None, level: str | None = None) -> list[dict[str, str]]:
    return get_logs(1, 1000, keyword, level).rows


def get_logs(
    page: int = 1,
    page_size: int = 200,
    keyword: str | None = None,
    level: str | None = None,
    *,
    log_path: Path | None = None,
    predicate: Callable[[dict[str, str]], bool] | None = None,
) -> LogPage:
    path = log_path or _log_path()
    return get_logs_from_paths(
        log_files(path),
        page=page,
        page_size=page_size,
        keyword=keyword,
        level=level,
        predicate=predicate,
    )


def iter_logs(keyword: str | None = None, level: str | None = None) -> Iterator[dict[str, str]]:
    path = _log_path()
    return iter_logs_from_paths(log_files(path), keyword=keyword, level=level)


def clear_logs(log_path: Path | None = None) -> None:
    path = (log_path or _log_path()).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with interprocess_file_lock(log_lock_path(path)):
        for rotated in log_files(path):
            if rotated == path:
                continue
            rotated.unlink(missing_ok=True)
        path.write_text("", encoding="utf-8")


def export_logs(target_path: str | Path) -> None:
    source = _log_path()
    source.parent.mkdir(parents=True, exist_ok=True)
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with interprocess_file_lock(log_lock_path(source)):
        if not source.exists():
            source.write_text("", encoding="utf-8")
        with target.open("wb") as output:
            for item in reversed(log_files(source)):
                with item.open("rb") as current:
                    shutil.copyfileobj(current, output)


def sanitize_detail(detail: object) -> str:
    return _sanitize_detail(detail)


def _write_log(level: str, event: str, detail: str = "", *, log_path: Path | None = None) -> None:
    if level == "DEBUG" and not _debug_logging_enabled():
        return
    path = log_path or _log_path()
    safe_event = ""
    safe_detail = ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        timestamp = now.strftime("%Y-%m-%d %H:%M:%S")
        safe_event = _clean_cell(event).upper()
        safe_detail = _truncate_detail(_sanitize_detail(detail))
        context = log_context({"event": safe_event, "detail": safe_detail})
        record = json.dumps({"format": "netconsole-event-v1", "details": safe_detail, **context},
                            ensure_ascii=False, separators=(",", ":"))
        if len(record.encode("utf-8")) > APPLICATION_LOG_MAX_BYTES:
            summary = f"payload_truncated=true original_bytes={len(safe_detail.encode('utf-8'))}"
            record = json.dumps({"format": "netconsole-event-v1", "details": summary,
                                 **{key: value[:160] for key, value in context.items()}},
                                ensure_ascii=False, separators=(",", ":"))
        line = f"{timestamp} | {level} | {safe_event} | {record}\n"
        with interprocess_file_lock(log_lock_path(path)):
            _rotate_if_needed(path, now, len(line.encode("utf-8")))
            with path.open("a", encoding="utf-8") as file:
                file.write(line)
        _report_log_write_recovery()
    except Exception as exc:
        _report_log_write_failure(level, safe_event or event, safe_detail or detail, path, exc)


def _log_path() -> Path:
    global _paths
    with _PATH_GUARD:
        resolve = _scoped_log_path
        if resolve is None:
            if _paths is None:
                _paths = PathResolver()
            return _paths.app_log_path
    return resolve()


def log_lock_path(path: Path) -> Path:
    return path.resolve().parent.parent / "locks" / "app-log.lock"


def log_files(path: Path | None = None) -> list[Path]:
    active = (path or _log_path()).resolve()
    rotated = [item.resolve() for item in active.parent.glob(_ROTATED_LOG_PATTERN) if item.is_file()]
    rotated.sort(key=lambda item: item.name, reverse=True)
    return ([active] if active.is_file() else []) + [item for item in rotated if item != active]


def _rotate_if_needed(path: Path, now: datetime, incoming_bytes: int) -> None:
    if not path.is_file():
        return
    try:
        stat = path.stat()
        changed_date = datetime.fromtimestamp(stat.st_mtime).date()
    except OSError:
        return
    if stat.st_size + incoming_bytes <= APP_LOG_MAX_BYTES and changed_date == now.date():
        return
    monotonic_now = time.monotonic()
    with _ROTATION_GUARD:
        failure = _ROTATION_FAILURES.get(path.resolve())
        if failure is not None and monotonic_now < failure.next_retry_at:
            return
    stamp = now.strftime("%Y%m%d-%H%M%S")
    for sequence in range(1, 10_000):
        rotated = path.with_name(f"app-{stamp}-{sequence:04d}.log")
        if rotated.exists():
            continue
        try:
            path.replace(rotated)
        except OSError as exc:
            _record_rotation_failure(path, exc, monotonic_now)
            return
        _record_rotation_success(path, monotonic_now)
        return


def _record_rotation_failure(path: Path, exc: OSError, now: float) -> None:
    report = False
    with _ROTATION_GUARD:
        key = path.resolve()
        state = _ROTATION_FAILURES.setdefault(key, _RotationFailureState())
        state.consecutive_failures += 1
        if state.first_failure_at == 0.0:
            state.first_failure_at = now
        state.last_failure_at = now
        delays = LOG_POLICY.rotation_retry_seconds
        delay = delays[min(state.consecutive_failures - 1, len(delays) - 1)]
        state.next_retry_at = now + delay
        if state.last_reported_failure != state.consecutive_failures:
            state.last_reported_failure = state.consecutive_failures
            report = state.consecutive_failures == 1 or state.consecutive_failures in {2, 3, 4} or state.consecutive_failures % 10 == 0
    if report:
        _write_bounded_stderr(
            "APP_LOG_ROTATION_FAILED "
            f"count={state.consecutive_failures} retry_seconds={delay} "
            f"error_type={type(exc).__name__} errno={_error_code(exc)}"
        )


def _record_rotation_success(path: Path, now: float) -> None:
    del now
    recovered = False
    with _ROTATION_GUARD:
        state = _ROTATION_FAILURES.pop(path.resolve(), None)
        recovered = state is not None and state.consecutive_failures > 0
    if recovered:
        _write_bounded_stderr("APP_LOG_ROTATION_RECOVERED")


def _report_log_write_failure(
    level: str,
    event: object,
    detail: object,
    path: Path,
    exc: Exception,
) -> None:
    global _LOG_FAILURE_COUNT
    now = time.monotonic()
    fingerprint = _log_failure_fingerprint(path, exc)
    action = ""
    repeated = 0
    window_seconds = 0
    with _LOG_FAILURE_GUARD:
        _LOG_FAILURE_COUNT += 1
        count = _LOG_FAILURE_COUNT
        incident = _LOG_FAILURE_INCIDENT
        same_incident = (
            incident.fingerprint == fingerprint
            and now - incident.last_at
            <= LOG_POLICY.duplicate_suppression.window_seconds
        )
        if not same_incident:
            incident.fingerprint = fingerprint
            incident.started_at = now
            incident.last_at = now
            incident.last_summary_at = now
            incident.repeated_since_summary = 0
            incident.total_failures = 1
            action = "first"
        else:
            incident.last_at = now
            incident.repeated_since_summary += 1
            incident.total_failures += 1
            if (
                now - incident.last_summary_at
                >= LOG_POLICY.duplicate_suppression.summary_interval_seconds
            ):
                action = "summary"
                repeated = incident.repeated_since_summary
                window_seconds = int(max(0.0, now - incident.last_summary_at))
                incident.repeated_since_summary = 0
                incident.last_summary_at = now
    if not action:
        return
    if action == "summary":
        message = (
            "LOG_WRITE_FAILED "
            f"repeated={repeated} window_seconds={window_seconds} "
            f"error_type={type(exc).__name__} errno={_error_code(exc)}"
        )
    else:
        diagnostic = format_diagnostic_traceback(exc)
        message = (
            "LOG_WRITE_FAILED "
            f"count={count} level={level} event={event} path={path} "
            f"detail={detail} error_type={type(exc).__name__} "
            f"errno={_error_code(exc)} traceback={diagnostic}"
        )
    _write_bounded_stderr(message)


def _report_log_write_recovery() -> None:
    now = time.monotonic()
    with _LOG_FAILURE_GUARD:
        incident = _LOG_FAILURE_INCIDENT
        if not incident.fingerprint:
            return
        downtime = max(0.0, now - incident.started_at)
        repeated = max(0, incident.total_failures - 1)
        _clear_log_failure_incident(incident)
    _write_bounded_stderr(
        "LOG_WRITE_RECOVERED "
        f"downtime_seconds={downtime:.1f} repeated_failures={repeated}"
    )


def _write_bounded_stderr(value: object) -> None:
    try:
        message = truncate_application_context(_sanitize_detail(value))
        sys.stderr.write(message + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def _log_failure_fingerprint(path: Path, exc: Exception) -> str:
    message = re.sub(r"\b\d{2,}\b", "{n}", str(exc))
    message = " ".join(message.split())[:256]
    return f"{type(exc).__name__}|{_error_code(exc)}|{path.resolve()}|{message}"


def _error_code(exc: Exception) -> object:
    return getattr(exc, "errno", None) or getattr(exc, "winerror", None) or "unknown"


def _reset_log_failure_incident() -> None:
    with _LOG_FAILURE_GUARD:
        _clear_log_failure_incident(_LOG_FAILURE_INCIDENT)


def _clear_log_failure_incident(incident: _LogWriteFailureIncident) -> None:
    incident.fingerprint = ""
    incident.started_at = 0.0
    incident.last_at = 0.0
    incident.last_summary_at = 0.0
    incident.repeated_since_summary = 0
    incident.total_failures = 0


def _sanitize_detail(detail: object) -> str:
    text = _clean_cell(str(detail or ""))
    for key in sorted(_SENSITIVE_KEYS, key=len, reverse=True):
        text = re.sub(
            rf"({re.escape(key)}\s*[:=]\s*)[^,;|\s]+",
            r"\1***",
            text,
            flags=re.IGNORECASE,
        )
    return text


def _clean_cell(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").replace(" | ", " / ").strip()


def _truncate_detail(value: str) -> str:
    return _truncate_text(value, APPLICATION_LOG_MAX_BYTES)


def truncate_application_context(value: str) -> str:
    """Bound structured application context; raw artifacts never call this helper."""

    return _truncate_text(value, LOG_POLICY.application_log.max_context_bytes)


def format_diagnostic_traceback(exc: BaseException) -> str:
    """Format one explicitly requested diagnostic traceback under its dedicated cap."""

    try:
        value = "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        )
    except Exception:
        value = f"{type(exc).__name__}: {exc}"
    return _truncate_text(
        _sanitize_detail(value), LOG_POLICY.application_log.max_traceback_bytes
    )


def _truncate_text(value: str, max_bytes: int) -> str:
    original_bytes = len(value.encode("utf-8"))
    if original_bytes <= max_bytes:
        return value
    marker = f" payload_truncated=true original_bytes={original_bytes}"
    preview_bytes = max(0, max_bytes - len(marker.encode("utf-8")))
    preview = value.encode("utf-8")[:preview_bytes].decode("utf-8", errors="ignore")
    return f"{preview}{marker}"


def _debug_logging_enabled() -> bool:
    return str(os.environ.get("NETCONSOLE_LOG_LEVEL", "")).strip().upper() == "DEBUG"
