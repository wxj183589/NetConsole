"""Read-only resource measurements for an explicitly isolated product TEST run."""

from __future__ import annotations

import os
import shutil
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from netconsole.core.runtime_environment import (
    RUNTIME_MODE_FILE_NAME,
    data_environment,
    repository_workspace_root,
    runtime_mode,
)
from netconsole.core.runtime_mode import DataEnvironmentMode, RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_collection_resources import ResourceSample


class ResourceProbeUnavailable(RuntimeError):
    """The disk authority or pipeline evidence could not be sampled reliably."""


@dataclass(frozen=True, slots=True)
class PipelineSignals:
    """Real pipeline observations, supplied by the collection runtime in one snapshot.

    None means no measurement; zero means the operator actually measured zero.
    A passive snapshot does not start a connection, database transaction or write probe.
    """

    open_connections: int | None = None
    pending_locators: int | None = None
    persistence_latency_ms: float | None = None
    sqlite_wait_ms: float | None = None
    durable_bytes_per_second: float | None = None
    write_failed: bool = False


def _cpu_ticks() -> tuple[int, int] | None:
    """Host CPU counters; Windows kernel time includes idle time."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            call = kernel.GetSystemTimes
            call.argtypes = [ctypes.POINTER(wintypes.FILETIME)] * 3
            call.restype = wintypes.BOOL
            idle, system, user = (wintypes.FILETIME() for _ in range(3))
            if not call(ctypes.byref(idle), ctypes.byref(system), ctypes.byref(user)):
                return None
            def ticks(value):
                return (int(value.dwHighDateTime) << 32) | int(value.dwLowDateTime)
            return ticks(system) + ticks(user), ticks(idle)
        except (OSError, AttributeError, ValueError):
            return None
    if sys.platform != "linux":
        return None
    try:
        with Path("/proc/stat").open("rb") as proc:
            row = proc.readline(512).split()
        if len(row) < 9 or row[0] != b"cpu":
            return None
        columns = tuple(int(x) for x in row[1:9])
        if any(x < 0 for x in columns):
            return None
        return sum(columns), columns[3] + columns[4]
    except (OSError, ValueError):
        return None


def _rss_bytes() -> int | None:
    """Current backend resident working set; never label a peak as current."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ]
            memory = ProcessMemoryCounters()
            memory.cb = ctypes.sizeof(memory)
            current = ctypes.WinDLL("kernel32", use_last_error=True).GetCurrentProcess
            current.argtypes = []
            current.restype = wintypes.HANDLE
            sample = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
            sample.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCounters), wintypes.DWORD]
            sample.restype = wintypes.BOOL
            if not sample(current(), ctypes.byref(memory), memory.cb):
                return None
            return int(memory.WorkingSetSize) or None
        except (OSError, AttributeError, ValueError):
            return None
    if sys.platform != "linux":
        return None
    try:
        with Path("/proc/self/statm").open("rb") as proc:
            row = proc.readline(128).split()
        page = os.sysconf("SC_PAGE_SIZE")
        resident = int(row[1])
        return resident * page if page > 0 and resident > 0 else None
    except (IndexError, OSError, ValueError):
        return None


def _cpu_percent(
    now: tuple[int, int] | None, old: tuple[int, int] | None
) -> float | None:
    if now is None or old is None:
        return None
    total, idle = now[0] - old[0], now[1] - old[1]
    if total <= 0 or not 0 <= idle <= total:
        return None
    return 100 * (total - idle) / total


def _test_only(path: Path) -> None:
    safe_path(path / RUNTIME_MODE_FILE_NAME)
    if data_environment(path).mode is not DataEnvironmentMode.TEST:
        raise ValueError("resource root is not TEST authority")


def _canonical_active_test_root() -> tuple[Path, Path]:
    if (
        runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
    ):
        raise ValueError("explicit TEST mode and production write denial required")
    configured = Path(os.environ.get("NETCONSOLE_DATA_ROOT") or ".")
    if not configured.is_absolute():
        raise ValueError("an absolute active TEST DataRoot is required")
    runs = safe_path(repository_workspace_root() / "test-data" / "NetConsole" / "_runs")
    active = safe_path(configured)
    if not active.is_relative_to(runs) or len(active.relative_to(runs).parts) < 3:
        raise ValueError("DataRoot is outside isolated TEST run data")
    run = runs.joinpath(*active.relative_to(runs).parts[:2])
    _test_only(run)
    _test_only(active)
    return active, run


def _directory_id(root: Path) -> tuple[int, int]:
    s = root.stat()
    if not stat.S_ISDIR(s.st_mode):
        raise ValueError("measurement target must be a directory")
    return s.st_dev, s.st_ino


class IsolatedResourceProbe:
    """Monitor the actual capture filesystem and this process without probing with writes.

    Instantiate after the destination directory exists. No target is taken from
    API input; the caller owns the product configuration and optional provider.
    """

    def __init__(
        self,
        root: Path,
        *,
        signals: Callable[[], PipelineSignals] | None = None,
    ) -> None:
        if not root.is_absolute():
            raise ValueError("an absolute TEST storage target is required")
        self._active, self._run = _canonical_active_test_root()
        self._root = safe_path(root)
        if self._root == self._run or not self._root.is_relative_to(self._run):
            raise ValueError("storage target is outside the active isolated TEST run")
        self._validate_target()
        self._identity = _directory_id(self._root)
        self._signals = signals
        self._cpu: tuple[int, int] | None = None
        self._lock = Lock()

    def _validate_target(self) -> None:
        if safe_path(self._root) != self._root:
            raise ValueError("storage target changed")
        # Refuse a nested authority with a persistent data type.
        for path in (self._root, *self._root.parents):
            if path == self._run:
                break
            _test_only(path)

    def sample(self) -> ResourceSample:
        """Missing optional readings remain None; missing disk authority raises."""
        with self._lock:
            try:
                self._validate_target()
                if (
                    _canonical_active_test_root() != (self._active, self._run)
                    or _directory_id(self._root) != self._identity
                ):
                    raise ValueError("resource authority changed")
                free = shutil.disk_usage(self._root).free
                if _directory_id(self._root) != self._identity:
                    raise ValueError("resource authority changed during sampling")
                readings = (
                    self._signals() if self._signals is not None else PipelineSignals()
                )
                if type(readings) is not PipelineSignals:
                    raise ValueError("typed pipeline sample required")
                cpu = _cpu_ticks()
                cpu_percent = _cpu_percent(cpu, self._cpu)
                self._cpu = cpu
                return ResourceSample(
                    disk_free_bytes=free,
                    cpu_percent=cpu_percent,
                    rss_bytes=_rss_bytes(),
                    open_connections=readings.open_connections,
                    pending_locators=readings.pending_locators,
                    persistence_latency_ms=readings.persistence_latency_ms,
                    sqlite_wait_ms=readings.sqlite_wait_ms,
                    durable_bytes_per_second=readings.durable_bytes_per_second,
                    write_failed=readings.write_failed,
                )
            except (OSError, ValueError, RuntimeError) as exc:
                raise ResourceProbeUnavailable(
                    "isolated resource sample unavailable"
                ) from exc
