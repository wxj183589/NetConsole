from __future__ import annotations

import base64
import errno
import gzip
import hashlib
import json
import logging
import os
import queue
import re
import shutil
import socket
import sqlite3
import stat
import threading
import time
import uuid
from collections import deque
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from netconsole.services.ground_unattended.byte_digest import file_sha256 as _sha256
from netconsole.repositories.ground_probe_facts import GroundProbeFactsRepository
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)
from netconsole.core.storage_io import StorageIOProfile
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.core.test_storage import safe_path
from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.services.ap_identity import ApIdentityMapService
from netconsole.services.ground_unattended.ap_resolver import (
    GroundApDisplayResolver,
)
from netconsole.services.ground_unattended.radio_control import (
    GroundRadioControlCorrelationService,
    control_event_dedup_key,
)
from netconsole.services.ground_unattended.position_engine import PositionApplyResult, PositionEngine
from netconsole.services.ground_unattended.syslog_ingress_policy import ingress_evidence_paths, ingress_spool_budget
from netconsole.services.ground_unattended.syslog_udp_transport import run_udp_receive_loop
from netconsole.services.ground_unattended.syslog_v2 import (
    BoundSyslogCapture, LoopbackSyslogRegistration, SYSLOG_V2_MAX_PAYLOAD, SyslogCaptureScope,
    SyslogV2Capture, SyslogWitnessUnavailable,
)
from netconsole.services.local_network_services.protocols import (
    SYSLOG_TCP_IDLE_TIMEOUT_SECONDS,
    SyslogTcpHandler,
    TcpServer,
)

RAW_SEGMENT_BYTES = 20 * 1024 * 1024
RAW_GZIP_LEVEL = 3
_GZIP_RECOVERY_MAX_BYTES = 2 * RAW_SEGMENT_BYTES

_WMESH_EVENT_RE = re.compile(
    r"WMESH/\d+/(?P<event>MESH_LINKUP|MESH_LINKDOWN|MESH_ACTIVELINK_SWITCH)\s*:",
    re.IGNORECASE,
)
_IFNET_EVENT_RE = re.compile(r"IFNET/\d+/PHY_UPDOWN\s*:", re.IGNORECASE)
_CFGMAN_EVENT_RE = re.compile(
    r"CFGMAN/\d+/CFGMAN_CFGCHANGED\s*:", re.IGNORECASE
)
_CFGMAN_FIELD_RE = re.compile(
    r"-(?P<key>[A-Za-z][A-Za-z0-9_]*)=(?P<value>.*?)(?=-[A-Za-z][A-Za-z0-9_]*=|;|$)",
    re.DOTALL,
)
_PRI_RE = re.compile(r"^<(?P<priority>\d{1,3})>")
_FACILITY_SEVERITY_RE = re.compile(
    r"\b(?P<facility>(?:local\d|kern|user|mail|daemon|auth|syslog|lpr|news|uucp|cron))\.(?P<severity>"
    r"emerg|alert|crit|err|warning|notice|info|debug)\b",
    re.IGNORECASE,
)
_LINKUP_RE = re.compile(
    r"mesh\s+link\s+on\s+(?:the\s+)?interface\s+(?P<interface>\S+)\s+is\s+up\s*:\s*"
    r".*?peer\s+MAC\s*=\s*(?P<peer_mac>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})"
    r".*?peer\s+radio\s+mode\s*=\s*(?P<radio_mode>\d+)"
    r".*?RSSI\s*=\s*(?P<rssi>-?\d+)",
    re.IGNORECASE | re.DOTALL,
)
_LINKDOWN_RE = re.compile(
    r"mesh\s+link\s+on\s+(?:the\s+)?interface\s+(?P<interface>\S+)\s+is\s+down\s*:\s*"
    r".*?peer\s+MAC\s*=\s*(?P<peer_mac>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})"
    r".*?RSSI\s*=\s*(?P<rssi>-?\d+)\s*,?\s*reason\s*:\s*(?P<reason>.+?)\.?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_ACTIVE_LINK_SWITCH_RE = re.compile(
    r"switch\s+an\s+active\s+link\s+from\s+(?P<old>\S+)\s+to\s+(?P<new>\S+)\s*:\s*"
    r"peer\s+quantity\s*=\s*(?P<peer_quantity>\d+)\s*,\s*"
    r"link\s+quantity\s*=\s*(?P<link_quantity>\d+)\s*,\s*"
    r"switch\s+reason\s*=\s*(?P<reason>\d+)\s*\.",
    re.IGNORECASE | re.DOTALL,
)
_ACTIVE_LINK_ENDPOINT_RE = re.compile(
    r"^(?P<radio>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})_"
    r"(?P<peer>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})"
    r"\((?P<rssi>-?\d+)\)$"
)
_ACTIVE_LINK_SINGLE_MAC_ENDPOINT_RE = re.compile(
    r"^(?:.*?)_?(?P<peer>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})"
    r"\((?P<rssi>-?\d+)\)$"
)
_IFNET_PHY_RE = re.compile(
    r"physical\s+state\s+on\s+the\s+interface\s+(?P<interface>\S+)\s+changed\s+to\s+(?P<state>up|down)\b",
    re.IGNORECASE,
)
_LEGACY_PEER_RE = re.compile(
    r"(?P<name>[A-Za-z0-9_.-]+)_?(?P<mac>[0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4}[-:.][0-9A-Fa-f]{4})",
    re.IGNORECASE,
)
_DEVICE_TIME_RE = re.compile(
    r"(?:<\d+>)?[*%#]?(?P<month>[A-Za-z]{3})\s+(?P<day>\d{1,2})\s+"
    r"(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})(?::(?P<millisecond>\d{1,3}))?"
    r"(?:\s+(?P<year>\d{4}))?",
)
_MONTHS = {
    name: index
    for index, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        start=1,
    )
}


@dataclass(frozen=True)
class UdpEnvelope:
    source_ip: str
    source_port: int
    receive_time: str
    global_receive_sequence: int
    source_receive_sequence: int
    payload: bytes
    transport: str = "UDP"


@dataclass(frozen=True)
class _PersistedEnvelope:
    envelope: UdpEnvelope
    record: dict[str, Any]
    raw_file_id: str
    raw_line_number: int
    raw_persist_time: str = ""


@dataclass
class _OpenRawFile:
    file_id: str
    path: Path
    relative_path: str
    handle: Any
    start_time: str
    record_count: int = 0
    size_bytes: int = 0
    flushed_record_count: int = 0
    last_flush_at: float = field(default_factory=time.monotonic)


class RawCompressionWorker:
    """后台压缩已关闭的 raw 文件，不占用 UDP 接收线程。"""

    _DISCOVERY_INTERVAL_SECONDS = 0.25
    _DISCOVERY_LIMIT = 128
    _FILE_TRACK_LIMIT = 4096

    def __init__(
        self,
        *,
        repository: GroundUnattendedRepository,
        queue_capacity: int = 64,
        run_id: str = "",
        data_type: str = "syslog",
    ) -> None:
        self.repository = repository
        self.run_id = str(run_id)
        self.data_type = str(data_type)
        self._label = "Heartbeat" if self.data_type == "ping" else "Syslog"
        self._queue: queue.Queue[tuple[dict[str, Any], Path]] = queue.Queue(
            maxsize=max(1, int(queue_capacity))
        )
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name=f"ground-{self.data_type}-compressor",
            daemon=True,
        )
        self._lock = threading.Lock()
        self._pending_files: set[str] = set()
        self._submitted_count = 0
        self._completed_count = 0
        self._failed_count = 0
        self._skipped_count = 0
        self._queue_full_count = 0
        self._recovery_count = 0
        self._raw_purged_count = 0
        self._raw_delete_pending_count = 0
        self._skipped_files: set[str] = set()
        self._failed_files: dict[str, str] = {}
        self._last_queue_full_notice_at = 0.0
        self._last_error = ""
        self._thread.start()

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def submit(self, values: dict[str, Any], path: Path) -> bool:
        if self._stop.is_set():
            # The CLOSED registry row remains available to a subsequent worker.
            return False
        return self._submit(values, path, recovered=False)

    def _submit(
        self, values: dict[str, Any], path: Path, *, recovered: bool
    ) -> bool:
        file_id = str(values.get("file_id") or "")
        with self._lock:
            if file_id in self._pending_files:
                return True
            if not recovered:
                self._failed_files.pop(file_id, None)
            self._pending_files.add(file_id)
        try:
            self._queue.put_nowait((dict(values), Path(path)))
        except queue.Full:
            should_record_health = False
            now = time.monotonic()
            with self._lock:
                self._pending_files.discard(file_id)
                self._skipped_count += 1
                self._queue_full_count += 1
                if file_id:
                    self._skipped_files.add(file_id)
                    if len(self._skipped_files) > self._FILE_TRACK_LIMIT:
                        self._skipped_files.pop()
                self._last_error = "compression queue is full"
                if (
                    self._queue_full_count == 1
                    or now - self._last_queue_full_notice_at >= 1.0
                ):
                    self._last_queue_full_notice_at = now
                    should_record_health = True
            if should_record_health:
                self._record_health(
                    severity="warning",
                    code=f"{self.data_type.upper()}_COMPRESSION_QUEUE_FULL",
                    message=f"{self._label} raw 压缩队列已满，保留未压缩原始文件，稍后按登记索引重试",
                    details={
                        "queue_capacity": self._queue.maxsize,
                        "queue_size": self._queue.qsize(),
                        "recovery": "REGISTRY_REDISCOVERY",
                    },
                )
            return False
        with self._lock:
            self._submitted_count += 1
            if recovered and file_id in self._skipped_files:
                self._recovery_count += 1
                self._skipped_files.discard(file_id)
        return True

    def snapshot(self) -> dict[str, Any]:
        try:
            pending_count: int | None = self.repository.count_pending_raw_compression(
                run_id=self.run_id, data_type=self.data_type
            )
            pending_cleanup_count = self.repository.count_pending_raw_cleanup(
                run_id=self.run_id, data_type=self.data_type
            )
            pending_count += pending_cleanup_count
        except Exception:
            pending_count = None
            pending_cleanup_count = None
        with self._lock:
            return {
                "compression_queue_size": self._queue.qsize(),
                "compression_queue_capacity": self._queue.maxsize,
                "compression_submitted_count": self._submitted_count,
                "compression_completed_count": self._completed_count,
                "compression_failed_count": self._failed_count,
                "compression_skipped_count": self._skipped_count,
                "compression_queue_full_count": self._queue_full_count,
                "compression_recovery_count": self._recovery_count,
                "raw_purged_count": self._raw_purged_count,
                "raw_delete_pending_count": self._raw_delete_pending_count,
                "compression_pending_count": pending_count,
                "raw_delete_pending_registry_count": pending_cleanup_count,
                "compression_last_error": self._last_error,
                "compression_worker_alive": self.alive,
            }

    def stop(self, timeout: float = 5.0) -> bool:
        self._stop.set()
        self._thread.join(timeout=max(0.0, float(timeout)))
        return not self._thread.is_alive()

    def _run(self) -> None:
        next_discovery_at = 0.0
        while True:
            now = time.monotonic()
            if self._stop.is_set():
                # Drain already accepted work before refilling from CLOSED
                # rows. A full queue never requires a sentinel.
                if self._queue.empty() and not self._discover_pending():
                    return
            elif now >= next_discovery_at and not self._queue.full():
                self._discover_pending()
                next_discovery_at = time.monotonic() + self._DISCOVERY_INTERVAL_SECONDS
            try:
                values, path = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                for attempt in range(3):
                    try:
                        self._compress(values, path)
                        break
                    except Exception as exc:
                        sqlite_code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
                        if attempt == 2 or (
                            self._stop.is_set() and sqlite_code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}
                        ):
                            raise
                        self._stop.wait(0.05 * (attempt + 1))
            except Exception as exc:  # pragma: no cover - defensive worker boundary
                error = f"{exc.__class__.__name__}: {exc}"
                with self._lock:
                    self._failed_count += 1
                    file_id = str(values.get("file_id") or "")
                    if file_id:
                        self._failed_files[file_id] = error
                        if len(self._failed_files) > self._FILE_TRACK_LIMIT:
                            self._failed_files.pop(next(iter(self._failed_files)))
                    self._last_error = error
                self._record_health(
                    severity="error",
                    code=f"{self.data_type.upper()}_COMPRESSION_FAILED",
                    message=f"{self._label} raw 文件压缩失败，保留原始文件",
                    details={"file_id": str(values.get("file_id") or ""), "error": error},
                )
            finally:
                with self._lock:
                    self._pending_files.discard(str(values.get("file_id") or ""))
                self._queue.task_done()

    def _discover_pending(self) -> int:
        with self._lock:
            excluded = tuple(self._failed_files)
        try:
            rows = self.repository.list_pending_raw_compression(
                run_id=self.run_id,
                data_type=self.data_type,
                limit=self._DISCOVERY_LIMIT,
                exclude_file_ids=excluded,
            )
            rows += self.repository.list_pending_raw_cleanup(
                run_id=self.run_id,
                data_type=self.data_type,
                limit=max(0, self._DISCOVERY_LIMIT - len(rows)),
                exclude_file_ids=excluded,
            )
        except Exception as exc:
            with self._lock:
                self._last_error = f"{exc.__class__.__name__}: {exc}"
            return 0
        accepted = 0
        for values in rows:
            if self._queue.full():
                break
            file_id = str(values.get("file_id") or "")
            with self._lock:
                if not file_id or file_id in self._pending_files:
                    continue
                recovered = file_id in self._skipped_files
            path = self.repository.db_path.parent / str(
                values.get("relative_path") or ""
            )
            if not self._submit(values, path, recovered=recovered):
                break
            accepted += 1
        return accepted

    def _compress(self, values: dict[str, Any], path: Path) -> None:
        file_id = str(values.get("file_id") or "raw")
        lock_path = (
            self.repository.db_path.parent
            / "raw_lifecycle_locks"
            / f"{hashlib.sha256(file_id.encode('utf-8')).hexdigest()}.lock"
        )
        with interprocess_file_lock(
            lock_path, timeout_seconds=5.0
        ):
            self._compress_locked(values, path)

    def _compress_locked(self, values: dict[str, Any], path: Path) -> None:
        existing = self.repository.get_raw_file(str(values["file_id"]))
        if existing and existing.get("gzip_path"):
            registered_path = _managed_raw_path(
                self.repository.db_path.parent, str(existing["gzip_path"])
            )
            if not registered_path.is_file():
                raise FileNotFoundError(str(registered_path))
            expected_size = int(existing.get("size_bytes") or 0)
            expected_sha = str(existing.get("sha256") or "")
            if expected_size <= 0 or not expected_sha:
                expected_size, expected_sha = _compressed_raw_identity(registered_path)
                if not self.repository.update_raw_gzip_identity(
                    str(values["file_id"]),
                    size_bytes=expected_size,
                    sha256=expected_sha,
                ):
                    current = self.repository.get_raw_file(str(values["file_id"]))
                    if current is None or (
                        str(current.get("archive_status") or "") == "ARCHIVED"
                        or str(current.get("gzip_path") or "") != str(existing.get("gzip_path") or "")
                    ):
                        registered_path.unlink(missing_ok=True)
                    raise RuntimeError("raw gzip registration is no longer eligible")
                existing = self.repository.get_raw_file(str(values["file_id"])) or existing
            _verify_compressed_raw(
                registered_path,
                expected_size,
                expected_sha,
            )
            self._finalize_raw_purge(
                existing,
                path,
                registered_path.relative_to(self.repository.db_path.parent).as_posix(),
            )
            return
        if not path.is_file():
            raise FileNotFoundError(str(path))
        # A shutdown/retention race can remove the parent between registry
        # discovery and temporary-file creation. Recreate only this managed
        # raw directory; a missing source still fails below and remains raw.
        path.parent.mkdir(parents=True, exist_ok=True)
        for stale in path.parent.glob(f".{path.name}.gz.*.tmp"):
            try:
                stale.unlink()
            except OSError:
                pass
        target = path.with_name(path.name + ".gz")
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        published = False
        registered = False
        try:
            source_hash = hashlib.sha256()
            source_size = 0
            with temporary.open("wb") as raw_output:
                with gzip.GzipFile(
                    filename=target.name,
                    mode="wb",
                    fileobj=raw_output,
                    compresslevel=RAW_GZIP_LEVEL,
                    mtime=0,
                ) as compressed:
                    with path.open("rb") as raw_input:
                        for chunk in iter(lambda: raw_input.read(1024 * 1024), b""):
                            source_hash.update(chunk)
                            source_size += len(chunk)
                            compressed.write(chunk)
                raw_output.flush()
                os.fsync(raw_output.fileno())
            _verify_compressed_raw(temporary, source_size, source_hash.hexdigest())
            if self.data_type == "ping":
                GroundProbeFactsRepository.alongside(
                    self.repository.db_path, self.repository.site_id,
                ).ingest_current_file(
                    path, source="heartbeat", segment_id=str(values["file_id"]),
                    sha256=source_hash.hexdigest(), expected_records=values.get("record_count"),
                )
            os.replace(temporary, target)
            published = True
            relative = target.relative_to(self.repository.db_path.parent).as_posix()
            registered = self.repository.register_raw_gzip(str(values["file_id"]), relative)
            if not registered:
                raise RuntimeError("raw file is no longer eligible for gzip registration")
            if int(values.get("size_bytes") or 0) <= 0 or not str(values.get("sha256") or ""):
                if not self.repository.update_raw_gzip_identity(
                    str(values["file_id"]),
                    size_bytes=source_size,
                    sha256=source_hash.hexdigest(),
                ):
                    current = self.repository.get_raw_file(str(values["file_id"]))
                    if current is None or (
                        str(current.get("archive_status") or "") == "ARCHIVED"
                        or str(current.get("gzip_path") or "") != relative
                    ):
                        target.unlink(missing_ok=True)
                    raise RuntimeError("raw gzip identity update is no longer eligible")
            current = self.repository.get_raw_file(str(values["file_id"]))
            if current is None or (
                str(current.get("archive_status") or "") == "ARCHIVED"
                or str(current.get("gzip_path") or "") != relative
            ):
                target.unlink(missing_ok=True)
            else:
                self._finalize_raw_purge(current, path, relative)
            with self._lock:
                self._completed_count += 1
        finally:
            try:
                if temporary.exists():
                    temporary.unlink()
            except OSError:
                pass
            if published and not registered:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass

    def _finalize_raw_purge(
        self, registered: dict[str, Any], raw_path: Path, gzip_relative: str
    ) -> None:
        file_id = str(registered.get("file_id") or "")
        current = self.repository.get_raw_file(file_id)
        if (
            current is None
            or str(current.get("gzip_path") or "") != gzip_relative
            or str(current.get("archive_status") or "") == "ARCHIVED"
        ):
            return
        if not self.repository.mark_raw_file_delete_pending(file_id, gzip_relative):
            return
        try:
            if raw_path.is_symlink():
                raise OSError("registered raw path is a symbolic link")
            if not raw_path.is_file():
                if raw_path.exists():
                    raise OSError("registered raw path is not a regular file")
            else:
                _verify_raw_file(
                    raw_path,
                    int(current.get("size_bytes") or 0),
                    str(current.get("sha256") or ""),
                )
                raw_path.unlink()
        except OSError as exc:
            with self._lock:
                self._raw_delete_pending_count += 1
                self._failed_files[file_id] = f"raw delete pending: {exc}"
                self._last_error = f"{exc.__class__.__name__}: {exc}"
            self._record_health(
                severity="warning",
                code=f"{self.data_type.upper()}_RAW_DELETE_PENDING",
                message=f"{self._label} GZIP 已登记，原始文件暂未删除，将在下次恢复时重试",
                details={"file_id": file_id, "error": str(exc)},
            )
            return
        if self.repository.mark_raw_file_purged(file_id, gzip_relative):
            with self._lock:
                self._raw_purged_count += 1

    def _record_health(
        self,
        *,
        severity: str,
        code: str,
        message: str,
        details: dict[str, Any],
    ) -> None:
        try:
            self.repository.add_health_event(
                run_id=self.run_id,
                component=f"{self.data_type}_compression",
                severity=severity,
                code=code,
                message=message,
                details=details,
                busy_timeout_ms=500,
            )
        except Exception:
            pass


def _verify_compressed_raw(path: Path, expected_size: int, expected_sha256: str) -> None:
    size, digest = _compressed_raw_identity(path)
    if size != expected_size or digest != expected_sha256:
        raise ValueError("compressed content does not match raw file")


def _compressed_raw_identity(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with gzip.open(path, "rb") as compressed:
        for chunk in iter(lambda: compressed.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


@contextmanager
def _verified_gzip_recovery(path: Path, expected_size: int, expected_sha256: str):
    """Authenticate and replay the same managed regular-file descriptor."""
    if not 0 < expected_size <= _GZIP_RECOVERY_MAX_BYTES or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("invalid registered compressed recovery size or SHA-256")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        before = os.fstat(source.fileno())
        named = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or not stat.S_ISREG(named.st_mode) or not os.path.samestat(before, named):
            raise ValueError("compressed recovery source is not the managed regular file")

        def version(info):
            return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

        def assert_unchanged() -> None:
            if version(os.fstat(source.fileno())) != version(before):
                raise ValueError("compressed recovery source changed while reading")

        with gzip.GzipFile(fileobj=source, mode="rb") as decoded:
            digest = hashlib.sha256()
            size = 0
            while block := decoded.read(min(1024 * 1024, expected_size - size + 1)):
                size += len(block)
                if size > expected_size:
                    raise ValueError("compressed content does not match raw file")
                digest.update(block)
            assert_unchanged()
            if size != expected_size or digest.hexdigest() != expected_sha256:
                raise ValueError("compressed content does not match raw file")
            decoded.seek(0)
            assert_unchanged()
            yield decoded, assert_unchanged


@contextmanager
def _open_recovery_source(path: Path, compressed: bool, expected_size: int, expected_sha256: str):
    if compressed:
        with _verified_gzip_recovery(path, expected_size, expected_sha256) as verified:
            yield verified
    else:
        with path.open("rb") as handle:
            yield handle, lambda: None


class RawStreamWriter:
    """单线程顺序追加原始 NDJSON，并在轮转边界登记不可变文件。"""

    def __init__(
        self,
        *,
        root: Path,
        repository: GroundUnattendedRepository,
        site_id: str,
        run_id: str,
        run_date: str,
        data_type: str,
        directory_name: str | None = None,
        flush_records: int = 100,
        flush_interval_seconds: float = 1.0,
        storage_profile: StorageIOProfile | None = None,
        defer_registry: bool = False,
        max_file_size_bytes: int | None = None,
        compression_worker: RawCompressionWorker | None = None,
    ) -> None:
        self.root = Path(root)
        self.repository = repository
        self.site_id = site_id
        self.run_id = run_id
        self.run_date = run_date
        self.data_type = data_type
        self.directory_name = directory_name or data_type
        self.flush_records = max(1, int(flush_records))
        self.flush_interval_seconds = max(0.1, float(flush_interval_seconds))
        self._storage_profile_managed = storage_profile is not None
        self.storage_profile = storage_profile or StorageIOProfile.conservative()
        if storage_profile is not None:
            self.flush_interval_seconds = max(
                0.1, storage_profile.raw_flush_interval_ms / 1000
            )
        self.raw_batch_bytes = max(1, int(self.storage_profile.raw_batch_bytes))
        self.durable_sync_interval_seconds = max(
            0.1, self.storage_profile.durable_sync_interval_ms / 1000
        )
        self.defer_registry = bool(defer_registry)
        self.max_file_size_bytes = (
            max(1, int(max_file_size_bytes))
            if max_file_size_bytes is not None and int(max_file_size_bytes) > 0
            else None
        )
        self.compression_worker = compression_worker
        self._metadata_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        self._metadata_thread: threading.Thread | None = None
        self._metadata_errors: dict[str, str] = {}
        self._metadata_error_overflow = False
        self._metadata_lock = threading.Lock()
        self._metadata_ready = threading.Condition(self._metadata_lock)
        self._metadata_pending: dict[str, int] = {}
        self.metadata_registered_count = 0
        self.metadata_failed_count = 0
        self.metadata_wait_count = 0
        self.metadata_wait_ms = 0.0
        self.metadata_retry_count = 0
        self._metadata_latency_samples: deque[float] = deque(maxlen=5000)
        self._generation = uuid.uuid4().hex[:8]
        self._file_sequence = 0
        self._files: dict[tuple[str, str, str, str], _OpenRawFile] = {}
        self._files_lock = threading.RLock()
        self.records_written = 0
        self.bytes_written = 0
        self.last_write_duration_ms = 0.0
        self.last_raw_persist_time = ""
        self.flush_count = 0
        self.durable_sync_count = 0
        self.flush_bytes_total = 0
        self.durable_sync_latency_ms = 0.0
        self._pending_bytes: dict[str, int] = {}
        self._last_durable_sync_at = time.monotonic()

    @property
    def open_file_count(self) -> int:
        with self._files_lock:
            return len(self._files)

    @property
    def current_file(self) -> str:
        with self._files_lock:
            current = next(reversed(self._files.values()), None)
            return current.relative_path if current is not None else ""

    def write(self, record: dict[str, Any], received_at: datetime) -> tuple[str, int]:
        with self._files_lock:
            return self._write_locked(record, received_at)

    def _write_locked(self, record: dict[str, Any], received_at: datetime) -> tuple[str, int]:
        started = time.perf_counter()
        train_id = _safe_component(str(record.get("train_id") or "_unidentified"))
        role = _safe_component(str(record.get("mr_role") or record.get("source_ip") or "unknown"))
        identity = _raw_source_component(record)
        hour = received_at.strftime("%Y-%m-%d_%H")
        key = (train_id, role, identity, hour)
        for current_key in tuple(self._files):
            # Retired/replaced MRs may never write again. Close their older
            # hour too, while late spool records cannot close a newer hour.
            if current_key[3] < hour:
                self._close_one(current_key, received_at.isoformat(timespec="milliseconds"))
        current = self._files.get(key)
        if current is None:
            current = self._open(key, received_at, record)
        encoded = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        if (
            self.max_file_size_bytes is not None
            and current.size_bytes > 0
            and current.size_bytes + len(encoded) > self.max_file_size_bytes
        ):
            self._close_one(key, received_at.isoformat(timespec="milliseconds"))
            current = self._open(key, received_at, record)
        current.handle.write(encoded.decode("utf-8"))
        current.record_count += 1
        self.records_written += 1
        self.bytes_written += len(encoded)
        current.size_bytes += len(encoded)
        self._pending_bytes[current.file_id] = self._pending_bytes.get(current.file_id, 0) + len(encoded)
        if (
            current.record_count % self.flush_records == 0
            or time.monotonic() - current.last_flush_at
            >= self.flush_interval_seconds
            or (
                self._storage_profile_managed
                and self._pending_bytes[current.file_id] >= self.raw_batch_bytes
            )
        ):
            self._flush_one(current)
            current.flushed_record_count = current.record_count
            current.last_flush_at = time.monotonic()
        if self._storage_profile_managed:
            self.durable_sync()
        if (
            self.max_file_size_bytes is not None
            and current.size_bytes >= self.max_file_size_bytes
        ):
            self._close_one(key, received_at.isoformat(timespec="milliseconds"))
        self.last_raw_persist_time = datetime.now().astimezone().isoformat(
            timespec="milliseconds"
        )
        self.last_write_duration_ms = (time.perf_counter() - started) * 1000
        return current.file_id, current.record_count

    def flush_through(self, checkpoints: Mapping[str, int], *, durable: bool = False) -> None:
        """Make checkpointed raw lines visible before derived SQLite commits."""

        with self._files_lock:
            self._flush_through_locked(checkpoints, durable=durable)

    def _flush_through_locked(self, checkpoints: Mapping[str, int], *, durable: bool = False) -> None:
        required = {
            str(file_id): max(0, int(line_number))
            for file_id, line_number in checkpoints.items()
            if str(file_id)
        }
        if not required:
            return
        for current in self._files.values():
            line_number = required.get(current.file_id)
            if line_number is None:
                continue
            if line_number > current.record_count:
                raise ValueError("raw checkpoint exceeds written record count")
            if line_number > current.flushed_record_count:
                self._flush_one(current)
                current.flushed_record_count = current.record_count
                current.last_flush_at = time.monotonic()
            if durable:
                os.fsync(current.handle.fileno())

    def sync_ingress_raw(self) -> None:
        """Durably flush this writer's open Raw files before retiring an ingress batch."""
        with self._files_lock:
            self._flush_through_locked(
                {current.file_id: current.record_count for current in self._files.values()},
                durable=True,
            )

    def close(self) -> int:
        with self._files_lock:
            return self._close_locked()

    def _close_locked(self) -> int:
        closed = len(self._files)
        ended_at = datetime.now().astimezone().isoformat(timespec="milliseconds")
        for key in tuple(self._files):
            self._close_one(key, ended_at)
        return closed

    def durable_sync(self) -> None:
        now = time.monotonic()
        if now - self._last_durable_sync_at < self.durable_sync_interval_seconds:
            return
        started = time.perf_counter()
        for current in self._files.values():
            self._flush_one(current)
            try:
                os.fsync(current.handle.fileno())
            except (OSError, ValueError):
                continue
        self.durable_sync_count += 1
        self.durable_sync_latency_ms = (time.perf_counter() - started) * 1000
        self._last_durable_sync_at = now

    def _flush_one(self, current: _OpenRawFile) -> None:
        current.handle.flush()
        pending = self._pending_bytes.pop(current.file_id, 0)
        self.flush_count += 1
        self.flush_bytes_total += pending

    def _open(
        self,
        key: tuple[str, str, str, str],
        received_at: datetime,
        record: dict[str, Any],
    ) -> _OpenRawFile:
        train_id, role, identity, hour = key
        date_text, hour_text = hour.rsplit("_", 1)
        self._file_sequence += 1
        suffix = (
            self._generation
            if self._file_sequence == 1
            else f"{self._generation}_{self._file_sequence:06d}"
        )
        path = self.root / self.directory_name / train_id / role / identity / date_text / f"{hour_text}_{suffix}.ndjson"
        path.parent.mkdir(parents=True, exist_ok=True)
        relative = path.relative_to(self.repository.db_path.parent).as_posix()
        file_id = f"raw_{hashlib.sha256(relative.encode('utf-8')).hexdigest()[:32]}"
        started_at = received_at.isoformat(timespec="milliseconds")
        current = _OpenRawFile(
            file_id=file_id,
            path=path,
            relative_path=relative,
            handle=path.open("a", encoding="utf-8", newline="\n"),
            start_time=started_at,
            size_bytes=path.stat().st_size if path.exists() else 0,
            last_flush_at=time.monotonic(),
        )
        self._files[key] = current
        values = {
                "file_id": file_id,
                "run_id": self.run_id,
                "train_id": "" if train_id == "_unidentified" else train_id,
                "device_id": record.get("device_id"),
                "device_uuid": str(
                    record.get("device_uuid") or record.get("mr_id") or ""
                ),
                "mr_role": "" if train_id == "_unidentified" else role,
                "data_type": self.data_type,
                "relative_path": relative,
                "start_time": started_at,
                "status": "OPEN",
                "archive_status": "PENDING",
                "parse_status": "STREAMING",
            }
        self._submit_registry(values)
        return current

    def _close_one(self, key: tuple[str, str, str, str], ended_at: str) -> None:
        current = self._files.get(key)
        if current is None:
            return
        self._flush_one(current)
        os.fsync(current.handle.fileno())
        self.durable_sync_count += 1
        size = current.path.stat().st_size
        current.handle.close()
        self._files.pop(key, None)
        values = {
                "file_id": current.file_id,
                "run_id": self.run_id,
                "train_id": "" if key[0] == "_unidentified" else key[0],
                "mr_role": "" if key[0] == "_unidentified" else key[1],
                "data_type": self.data_type,
                "relative_path": current.relative_path,
                "start_time": current.start_time,
                "end_time": ended_at,
                "record_count": current.record_count,
                "size_bytes": size,
                "sha256": _sha256(current.path),
                "status": "CLOSED",
                "archive_status": "PENDING",
                "parse_status": (
                    "PENDING_RECOVERY"
                    if self.data_type == "syslog"
                    else "SUMMARIZED"
                ),
            }
        self._submit_registry(values)

    def _submit_registry(self, values: dict[str, Any]) -> None:
        if not self.defer_registry:
            self.repository.upsert_raw_file(values)
            self._notify_file_closed(values)
            return
        # Backpressure stays on the raw writer; the UDP receiver has its own
        # bounded queue and durable spool. One ordered worker preserves OPEN/CLOSED.
        file_id = str(values.get("file_id") or "")
        with self._metadata_ready:
            self._metadata_pending[file_id] = self._metadata_pending.get(file_id, 0) + 1
        try:
            self._metadata_queue.put(dict(values))
        except BaseException:
            with self._metadata_ready:
                self._metadata_pending[file_id] -= 1
                if not self._metadata_pending[file_id]:
                    self._metadata_pending.pop(file_id)
                self._metadata_ready.notify_all()
            raise
        with self._metadata_lock:
            if self._metadata_thread is None:
                self._metadata_thread = threading.Thread(
                    target=self._metadata_loop, name="ground-metadata-registry", daemon=True,
                )
                self._metadata_thread.start()

    def _metadata_loop(self) -> None:
        while True:
            with self._metadata_lock:
                try:
                    values = self._metadata_queue.get_nowait()
                except queue.Empty:
                    self._metadata_thread = None
                    return
            try:
                self._upsert_registry_safely(values)
            finally:
                file_id = str(values.get("file_id") or "")
                with self._metadata_ready:
                    self._metadata_pending[file_id] -= 1
                    if not self._metadata_pending[file_id]:
                        self._metadata_pending.pop(file_id)
                    self._metadata_ready.notify_all()
                self._metadata_queue.task_done()

    def _upsert_registry_safely(
        self, values: dict[str, Any],
    ) -> None:
        file_id = str(values.get("file_id") or "")
        started = time.perf_counter()
        try:
            for attempt in range(3):
                try:
                    self.repository.upsert_raw_file(values)
                    break
                except Exception as exc:
                    if attempt == 2 or not any(word in str(exc).lower() for word in ("locked", "busy")):
                        raise
                    with self._metadata_lock:
                        self.metadata_retry_count += 1
                    time.sleep(0.05 * (attempt + 1))
        except Exception as exc:
            with self._metadata_lock:
                self.metadata_failed_count += 1
                if len(self._metadata_errors) >= 256:
                    self._metadata_errors.pop(next(iter(self._metadata_errors)))
                    self._metadata_error_overflow = True
                self._metadata_errors[file_id] = f"{exc.__class__.__name__}: {exc}"
        else:
            with self._metadata_lock:
                self.metadata_registered_count += 1
                self._metadata_latency_samples.append((time.perf_counter() - started) * 1000)
                self._metadata_errors.pop(file_id, None)
            self._notify_file_closed(values)

    def wait_registered(self, file_ids: Iterable[str], timeout: float = 1.0) -> bool:
        """Wait for committed metadata for this projection's raw files only."""
        required = set(file_ids)
        if not required:
            return True
        started = time.perf_counter()
        deadline = time.monotonic() + max(0.0, timeout)
        with self._metadata_ready:
            self.metadata_wait_count += 1
            while any(self._metadata_pending.get(file_id, 0) for file_id in required):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.metadata_wait_ms += (time.perf_counter() - started) * 1000
                    return False
                self._metadata_ready.wait(remaining)
            self.metadata_wait_ms += (time.perf_counter() - started) * 1000
            if any(file_id in self._metadata_errors for file_id in required):
                return False
            overflow = self._metadata_error_overflow
        return not overflow or self._reconcile_metadata_overflow()

    def _reconcile_metadata_overflow(self) -> bool:
        """Read-only, exceptional check before lifting a bounded error-map overflow."""
        with self._files_lock:
            with self._metadata_lock:
                if self._metadata_pending or self._metadata_errors:
                    return False
                if not self._metadata_error_overflow:
                    return True
            raw_root = self.root / self.directory_name
            checked = 0
            open_file_ids = {current.file_id for current in self._files.values()}
            try:
                registrations = self.repository.raw_registration_states_for_run(self.run_id)
            except (OSError, sqlite3.Error):
                return False
            if raw_root.exists():
                try:
                    root_attrs = getattr(raw_root.lstat(), "st_file_attributes", 0)
                    if raw_root.is_symlink() or root_attrs & 0x400:
                        return False
                    for base, dirs, files in os.walk(raw_root, followlinks=False):
                        for name in tuple(dirs):
                            child = Path(base) / name
                            attrs = getattr(child.lstat(), "st_file_attributes", 0)
                            if child.is_symlink() or attrs & 0x400:
                                return False
                            if name == "_spool":
                                dirs.remove(name)
                        for name in files:
                            if not name.endswith(".ndjson"):
                                continue
                            path = Path(base) / name
                            parts = path.stem.split("_", 2)
                            if len(parts) < 2 or parts[1] != self._generation:
                                continue
                            attrs = getattr(path.lstat(), "st_file_attributes", 0)
                            if path.is_symlink() or attrs & 0x400:
                                return False
                            relative = path.relative_to(self.repository.db_path.parent).as_posix()
                            file_id = f"raw_{hashlib.sha256(relative.encode('utf-8')).hexdigest()[:32]}"
                            row = registrations.get(file_id)
                            if (
                                row is None
                                or row[0] != relative
                                or row[1] != self.data_type
                                or (
                                    file_id not in open_file_ids
                                    and row[2].upper() == "OPEN"
                                )
                            ):
                                return False
                            checked += 1
                except (OSError, ValueError):
                    return False
            if checked < self._file_sequence:
                return False
            with self._metadata_lock:
                if self._metadata_pending or self._metadata_errors:
                    return False
                self._metadata_error_overflow = False
            return True

    @property
    def metadata_pending_count(self) -> int:
        with self._metadata_lock:
            return sum(self._metadata_pending.values())

    def metadata_error_for(self, file_ids: Iterable[str]) -> str:
        with self._metadata_lock:
            if self._metadata_error_overflow:
                return "raw file registry has unresolved failed entries"
            return next(
                (self._metadata_errors[file_id] for file_id in file_ids if file_id in self._metadata_errors),
                "",
            )

    @property
    def metadata_latency_p95_ms(self) -> float | None:
        with self._metadata_lock:
            return _percentile(tuple(self._metadata_latency_samples), 95)

    def _notify_file_closed(self, values: dict[str, Any]) -> None:
        if str(values.get("status") or "") != "CLOSED":
            return
        path = self.repository.db_path.parent / str(values.get("relative_path") or "")
        if self.compression_worker is not None:
            self.compression_worker.submit(values, path)

    def flush_metadata(self, timeout: float = 1.0) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._metadata_lock:
            thread = self._metadata_thread
        if thread is not None:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if (thread is not None and thread.is_alive()) or self._metadata_queue.unfinished_tasks:
            return False
        with self._metadata_lock:
            if self._metadata_errors:
                return False
            overflow = self._metadata_error_overflow
        return not overflow or self._reconcile_metadata_overflow()

    @property
    def metadata_error(self) -> str:
        with self._metadata_lock:
            return next(iter(self._metadata_errors.values()), "")


class WmeshRealtimeParser:
    def parse(self, raw_text: str, *, receive_time: datetime) -> dict[str, Any] | None:
        event_match = _WMESH_EVENT_RE.search(raw_text)
        if event_match:
            event_family = "WMESH"
            event_type = event_match.group("event").upper()
            payload = self._parse_wmesh_event(event_type, raw_text)
        elif _IFNET_EVENT_RE.search(raw_text):
            event_family = "IFNET"
            event_type = "IFNET_PHY_UPDOWN"
            payload = self._parse_ifnet_event(raw_text)
        elif _CFGMAN_EVENT_RE.search(raw_text):
            event_family = "CFGMAN"
            event_type = "CFGMAN_CFGCHANGED"
            payload = self._parse_cfgman_event(raw_text)
        else:
            return None
        if payload is None:
            return None
        return {
            "event_type": event_type,
            "event_family": event_family,
            "device_time": _parse_device_time(raw_text, receive_time),
            **payload,
        }

    @staticmethod
    def _parse_wmesh_event(event_type: str, raw_text: str) -> dict[str, Any] | None:
        if event_type == "MESH_LINKUP":
            match = _LINKUP_RE.search(raw_text)
            if not match:
                return _legacy_link_event(raw_text)
            peer_mac = match.group("peer_mac")
            return {
                "peer_name": "",
                "peer_mac": peer_mac,
                "previous_peer_name": "",
                "previous_peer_mac": "",
                "details": {
                    "mesh_interface": match.group("interface"),
                    "peer_mac": peer_mac,
                    "peer_radio_mode": int(match.group("radio_mode")),
                    "rssi": int(match.group("rssi")),
                },
            }
        if event_type == "MESH_LINKDOWN":
            match = _LINKDOWN_RE.search(raw_text)
            if not match:
                return _legacy_link_event(raw_text)
            peer_mac = match.group("peer_mac")
            reason = match.group("reason").strip().rstrip(".")
            reason_code = _linkdown_reason_code(reason)
            return {
                "peer_name": "",
                "peer_mac": peer_mac,
                "previous_peer_name": "",
                "previous_peer_mac": "",
                "details": {
                    "mesh_interface": match.group("interface"),
                    "peer_mac": peer_mac,
                    "rssi": int(match.group("rssi")),
                    "reason_raw": reason,
                    "reason_code": reason_code,
                    "reason_label": _linkdown_reason_label(reason_code),
                },
            }
        match = _ACTIVE_LINK_SWITCH_RE.search(raw_text)
        if not match:
            return None
        old = _parse_active_endpoint(match.group("old"))
        new = _parse_active_endpoint(match.group("new"))
        return {
            "peer_name": "",
            "peer_mac": str(new["peer_mac"] or ""),
            "previous_peer_name": "",
            "previous_peer_mac": str(old["peer_mac"] or ""),
            "details": {
                "old_peer_radio_mac": old["radio_mac"],
                "old_peer_mac": old["peer_mac"],
                "old_rssi": old["rssi"],
                "old_active_link_missing": old["missing"],
                "new_peer_radio_mac": new["radio_mac"],
                "new_peer_mac": new["peer_mac"],
                "new_rssi": new["rssi"],
                "peer_quantity": int(match.group("peer_quantity")),
                "link_quantity": int(match.group("link_quantity")),
                "switch_reason_code": int(match.group("reason")),
            },
        }

    @staticmethod
    def _parse_ifnet_event(raw_text: str) -> dict[str, Any] | None:
        match = _IFNET_PHY_RE.search(raw_text)
        if not match:
            return None
        return {
            "peer_name": "",
            "peer_mac": "",
            "previous_peer_name": "",
            "previous_peer_mac": "",
            "interface_name": match.group("interface"),
            "interface_type": (
                "RADIO"
                if match.group("interface").casefold().startswith("wlan-radio")
                else "OTHER"
            ),
            "physical_state": match.group("state").upper(),
            "details": {
                "interface": match.group("interface"),
                "interface_name": match.group("interface"),
                "interface_type": (
                    "RADIO"
                    if match.group("interface")
                    .casefold()
                    .startswith("wlan-radio")
                    else "OTHER"
                ),
                "physical_state": match.group("state").upper(),
            },
        }

    @staticmethod
    def _parse_cfgman_event(raw_text: str) -> dict[str, Any] | None:
        marker = _CFGMAN_EVENT_RE.search(raw_text)
        if marker is None:
            return None
        tail = raw_text[marker.end() :]
        fields = {
            match.group("key").casefold(): match.group("value").strip()
            for match in _CFGMAN_FIELD_RE.finditer(tail)
        }
        message = tail.split(";", 1)[1].strip() if ";" in tail else ""
        return {
            "peer_name": "",
            "peer_mac": "",
            "previous_peer_name": "",
            "previous_peer_mac": "",
            "cfg_event_index": fields.get("eventindex", ""),
            "cfg_command_source": fields.get("commandsource", "").casefold(),
            "cfg_source": fields.get("configsource", "").casefold(),
            "cfg_destination": fields.get(
                "configdestination", ""
            ).casefold(),
            "details": {
                "cfg_fields": fields,
                "cfg_event_index": fields.get("eventindex", ""),
                "cfg_command_source": fields.get(
                    "commandsource", ""
                ).casefold(),
                "cfg_source": fields.get("configsource", "").casefold(),
                "cfg_destination": fields.get(
                    "configdestination", ""
                ).casefold(),
                "message": message.rstrip("."),
            },
        }


class _GroundTcpHandler(SyslogTcpHandler):
    sequence = 0

    @property
    def exact_application_boundary(self) -> bool:
        return getattr(self.server, "v2_capture_rejected", None) is not None

    def reject_frame(self, peer: str, reason: str) -> None:
        report = getattr(self.server, "v2_capture_rejected", None)
        if report is None:
            super().reject_frame(peer, reason)
        else:
            report(reason)

    def deliver_frame(self, frame: bytes) -> None:
        self.sequence += 1
        self.server.enqueue(frame, self.client_address, self.sequence)


class SyslogUdpReceiver:
    """局点 UDP 与可选 TCP 接入共用 Raw Writer 和 Parser。"""

    _SPOOL_FLUSH_BATCH_SIZE = 64
    _PARSER_SPOOL_MAX_BYTES = 64 * 1024 * 1024
    _PARSER_SPOOL_RECORD_MAX_CHARS = 2 * 1024 * 1024
    _PROJECTION_INPUT_BYTES = 2 * 1024 * 1024
    _PROJECTION_RETRY_SECONDS = 0.1
    _SPOOL_GUARD_REFRESH_INTERVAL_SECONDS = 1.0

    def __init__(
        self,
        *,
        repository: GroundUnattendedRepository,
        site_id: str,
        parser: WmeshRealtimeParser | None = None,
        ap_identity_query_service: ApIdentityMapService | None = None,
        v2_capture: SyslogV2Capture | None = None,
    ) -> None:
        if v2_capture is not None and type(v2_capture) is not SyslogV2Capture:
            raise ValueError("explicit Syslog capture capability required")
        self._v2_capture = v2_capture
        self._v2_bound: BoundSyslogCapture | None = None
        self._v2_udp_only = False
        self._v2_persisted = 0
        self._v2_persisted_bytes = 0
        self._v2_capture_failed = 0
        self._v2_capture_witness_failed = 0
        self._v2_tcp_frame_rejected = 0
        self.repository = repository
        self.site_id = site_id
        self.parser = parser or WmeshRealtimeParser()
        self.radio_control = GroundRadioControlCorrelationService(repository)
        self._queue: queue.Queue[UdpEnvelope] = queue.Queue(maxsize=20_000)
        self._parser_queue: queue.Queue[_PersistedEnvelope] = queue.Queue(maxsize=20_000)
        self._stop = threading.Event()
        self._socket: socket.socket | None = None
        self._tcp_server: TcpServer | None = None
        self._tcp_thread: threading.Thread | None = None
        self._ingress_lock = threading.Lock()
        self._recv_thread: threading.Thread | None = None
        self._writer_thread: threading.Thread | None = None
        self._process_thread: threading.Thread | None = None
        self._writer: RawStreamWriter | None = None
        self._compression_worker: RawCompressionWorker | None = None
        self._run_id = ""
        self._listen_address = ""
        self._listen_host = ""
        self._listen_port = 0
        self._inventory_identity_indexes: tuple[
            dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]
        ] = ({}, {})
        self._inventory_revision = ""
        self._inventory_loaded_at = 0.0
        self._inventory_refresh_lock = threading.Lock()
        self._received_count = 0
        self._udp_received_count = 0
        self._tcp_received_count = 0
        self._unidentified_count = 0
        self._identity_conflict_count = 0
        self._dropped_count = 0
        self._raw_write_failed_count = 0
        self._reported_raw_write_failed_count = 0
        self._raw_write_error = ""
        self._last_received_at = ""
        self._udp_last_received_at = ""
        self._tcp_last_received_at = ""
        self._started_monotonic = 0.0
        self._last_error = ""
        self._event_batch: list[dict[str, Any]] = []
        self._projection_error = ""
        self._projection_backpressured = False
        self._projection_index_state = "UNKNOWN"
        self._projection_input_bytes = 0
        self._projection_input_count = 0
        self._projection_deferred = 0
        self._projection_defer_reason = ""
        self._timeline_batch: list[dict[str, Any]] = []
        self._raw_checkpoints: dict[str, int] = {}
        self._parsed_through: dict[str, int] = {}
        self._event_batch_size = 100
        self._event_batch_interval = 1.0
        self._last_batch_at = time.monotonic()
        self._last_clock_offset_ms: dict[str, float] = {}
        self._last_line_hash: dict[str, str] = {}
        self._global_receive_sequence = 0
        self._source_receive_sequences: dict[tuple[str, int], int] = {}
        self._batch_duration_ms = 0.0
        self._queue_wait_samples: deque[float] = deque(maxlen=5000)
        self._queue_max_depth = 0
        self._projection_wait_raw_count = 0
        self._projection_started_count = 0
        self._projection_checkpoint_blocked_count = 0
        self._projection_checkpoint_advanced_count = 0
        self._projection_failed_count = 0
        self._raw_file_missing_count = 0
        self._projection_failure_types: dict[str, int] = {}
        self._projection_completed_count = 0
        self._projection_duration_samples: deque[float] = deque(maxlen=5000)
        self._reported_dropped_count = 0
        self._reported_pressure = False
        self._reported_parser_pressure = False
        self._reported_backlog_warning = False
        self._disk_spool_path: Path | None = None
        self._parser_spool_path: Path | None = None
        self._spool_dir: Path | None = None
        self._disk_spool_lock = threading.RLock()
        self._disk_spool_handle: Any | None = None
        self._parser_spool_handle: Any | None = None
        self._disk_spool_read_handle: Any | None = None
        self._parser_spool_read_handle: Any | None = None
        self._disk_spool_read_offset = 0
        self._parser_spool_read_offset = 0
        self._parser_spool_read_failed = False
        self._disk_spool_since_flush = 0
        self._parser_spool_count = 0
        self._parser_spool_bytes = 0
        self._parser_spool_since_flush = 0
        self._disk_queue_count = 0
        self._ingress_spool_limit = self._ingress_spool_bytes = self._ingress_spool_reserve = 0
        self._ingress_spool_rejected = 0
        self._ingress_rejections_by_reason: dict[str, int] = {}
        self._ingress_spool_reason = ""
        self._ingress_spool_state = "LEGACY"
        self._ingress_gap_path: Path | None = None
        self._ingress_gap_recorded = self._ingress_gap_witness_failed = False
        self._ingress_spool_blocked = False
        self._written_count = 0
        self._parsed_count = 0
        self._parse_success_count = 0
        self._parse_error_count = 0
        self._parse_ignored_count = 0
        self._db_saved_count = 0
        self._udp_receive_error_count = 0
        self._parser_spool_failed_count = 0
        self._last_write_time = ""
        self._raw_file_size = 0
        self._position_engine = PositionEngine()
        # One receiver owns one site's live/recovery position engine. These
        # revisions are local publication order, not a cross-process lease.
        self._position_publication_lock = threading.Lock()
        self._position_revision = 0
        self._position_latest_revisions: dict[str, int] = {}
        self._position_committed_revisions: dict[str, int] = {}
        self._position_batch: dict[str, dict[str, Any]] = {}
        self._position_update_count = 0
        self._position_duplicate_count = 0
        self._position_out_of_order_count = 0
        self._position_latency_samples: deque[float] = deque(maxlen=5000)
        self._stage_receive_to_raw_samples: deque[float] = deque(maxlen=5000)
        self._stage_raw_to_parse_samples: deque[float] = deque(maxlen=5000)
        self._stage_parse_to_commit_samples: deque[float] = deque(maxlen=5000)
        self._pending_receive_times: dict[int, str] = {}
        self._pending_lock = threading.Lock()
        self._spool_warning_percent = 70.0
        self._spool_critical_percent = 85.0
        self._spool_emergency_percent = 95.0
        self._spool_guard_state = "NORMAL"
        self._last_spool_guard_refresh_monotonic = 0.0
        self._storage_profile = StorageIOProfile.conservative()
        self._ap_resolver = GroundApDisplayResolver(
            ap_identity_query_service
        )

    def start(
        self,
        *,
        run_id: str,
        run_date: str,
        active_dir: Path,
        listen_host: str,
        listen_port: int,
        queue_capacity: int,
        flush_records: int,
        flush_interval_seconds: float,
        event_batch_size: int,
        event_batch_interval_seconds: float,
        storage_profile: StorageIOProfile | None = None,
        tcp_enabled: bool = False,
        spool_warning_percent: float = 70.0,
        spool_critical_percent: float = 85.0,
        spool_emergency_percent: float = 95.0,
        ingress_spool_budget_kib: str | None = None,
        ingress_spool_reserve_bytes: int = 0,
    ) -> LoopbackSyslogRegistration | None:
        if self._v2_udp_only and self._stop.is_set():
            raise RuntimeError("previous Syslog receiver drain is unconfirmed")
        capture = self._v2_capture
        ingress_spool_limit_bytes = ingress_spool_budget(ingress_spool_budget_kib) if capture is None else 0
        if capture is not None:
            if capture.windows_test and (tcp_enabled or listen_port != 0):
                raise PermissionError("Windows TEST capture only uses an ephemeral UDP loopback port")
            bound = capture.bind(self.site_id, run_id, active_dir, listen_host)
            if not self._v2_collect_only:
                db_path = self.repository.db_path
                if not isinstance(db_path, Path) or not safe_path(db_path).is_relative_to(active_dir):
                    raise PermissionError("guarded STANDARD requires its legacy TEST database inside the capture workspace")
                spool_dir = safe_path(active_dir / "realtime" / "syslog" / "_spool")
                if not self.running or self._run_id != run_id:
                    for name in (f"{run_id}.ndjson", f"{run_id}.parser.ndjson"):
                        if safe_path(spool_dir / name).exists():
                            raise PermissionError("guarded STANDARD cannot replay an unverified legacy spool")
        else:
            bound = None
        if self.running and self._run_id == run_id:
            return self._loopback_registration()
        stop_result = self.stop()
        if not stop_result["success"]:
            raise RuntimeError(
                "previous Syslog receiver did not stop: "
                + ", ".join(stop_result["alive_thread_names"])
            )
        self._v2_persisted = self._v2_persisted_bytes = self._v2_capture_failed = self._v2_tcp_frame_rejected = 0
        self._v2_capture_witness_failed = 0
        self._queue = queue.Queue(maxsize=max(100, int(queue_capacity)))
        self._parser_queue = queue.Queue(maxsize=max(100, int(queue_capacity)))
        self._run_id = run_id
        self._compression_worker = None
        self._stop.clear()
        self._received_count = self._unidentified_count = self._dropped_count = 0
        self._udp_received_count = self._tcp_received_count = 0
        self._raw_write_failed_count = self._reported_raw_write_failed_count = 0
        self._raw_write_error = ""
        self._identity_conflict_count = 0
        self._last_received_at = ""
        self._udp_last_received_at = self._tcp_last_received_at = ""
        self._global_receive_sequence = 0
        self._source_receive_sequences = {}
        self._last_clock_offset_ms = {}
        self._last_line_hash = {}
        self._last_error = ""
        self._reported_dropped_count = 0
        self._projection_error = ""
        self._projection_backpressured = False
        self._projection_index_state = "UNKNOWN"
        self._projection_input_bytes = 0
        self._projection_input_count = 0
        self._projection_deferred = 0
        self._projection_defer_reason = ""
        self._reported_pressure = False
        self._reported_parser_pressure = False
        self._reported_backlog_warning = False
        self._disk_queue_count = 0
        self._ingress_spool_limit = ingress_spool_limit_bytes
        self._ingress_spool_reserve = max(0, int(ingress_spool_reserve_bytes))
        self._ingress_spool_bytes = self._ingress_spool_rejected = 0
        self._ingress_rejections_by_reason = {}
        self._ingress_spool_reason = ""
        self._ingress_spool_state = "READY" if self._ingress_spool_limit else "LEGACY"
        self._ingress_gap_path = None
        self._ingress_gap_recorded = self._ingress_gap_witness_failed = self._ingress_spool_blocked = False
        self._written_count = 0
        self._parsed_count = 0
        self._parse_success_count = 0
        self._parse_error_count = 0
        self._parse_ignored_count = 0
        self._db_saved_count = 0
        self._udp_receive_error_count = 0
        self._parser_spool_failed_count = 0
        self._last_write_time = ""
        self._raw_file_size = 0
        self._position_engine = PositionEngine()
        if not self._v2_collect_only:
            self._position_engine.restore(self.repository.list_syslog_position_states())
        self._position_latest_revisions.clear()
        self._position_committed_revisions.clear()
        self._position_batch = {}
        self._parsed_through.clear()
        self._raw_checkpoints.clear()
        self._position_update_count = 0
        self._position_duplicate_count = 0
        self._position_out_of_order_count = 0
        self._position_latency_samples.clear()
        self._stage_receive_to_raw_samples.clear()
        self._stage_raw_to_parse_samples.clear()
        self._stage_parse_to_commit_samples.clear()
        with self._pending_lock:
            self._pending_receive_times.clear()
        thresholds = (
            float(spool_warning_percent),
            float(spool_critical_percent),
            float(spool_emergency_percent),
        )
        if any(value < 0.0 or value > 100.0 for value in thresholds):
            raise ValueError("spool disk thresholds must be between 0 and 100")
        if not thresholds[0] <= thresholds[1] <= thresholds[2]:
            raise ValueError("spool disk thresholds must be ordered")
        (
            self._spool_warning_percent,
            self._spool_critical_percent,
            self._spool_emergency_percent,
        ) = thresholds
        self._spool_guard_state = "NORMAL"
        self._last_spool_guard_refresh_monotonic = 0.0
        self._disk_spool_read_offset = self._parser_spool_read_offset = 0
        self._parser_spool_read_failed = False
        self._disk_spool_since_flush = 0
        self._parser_spool_count = 0
        self._parser_spool_bytes = 0
        self._parser_spool_since_flush = 0
        self._event_batch_size = max(1, int(event_batch_size))
        self._event_batch_interval = max(0.1, float(event_batch_interval_seconds))
        self._storage_profile = storage_profile or StorageIOProfile.conservative()
        if storage_profile is not None:
            self._event_batch_size = max(1, int(storage_profile.db_batch_size))
            self._event_batch_interval = max(0.1, storage_profile.db_batch_interval_ms / 1000)
        sock: socket.socket | None = None
        try:
            if not self._v2_collect_only:
                self._compression_worker = RawCompressionWorker(
                    repository=self.repository,
                    run_id=run_id,
                )
                self._writer = RawStreamWriter(
                    root=Path(active_dir) / "realtime",
                    repository=self.repository,
                    site_id=self.site_id,
                    run_id=run_id,
                    run_date=run_date,
                    data_type="syslog",
                    flush_records=flush_records,
                    flush_interval_seconds=flush_interval_seconds,
                    storage_profile=storage_profile,
                    defer_registry=True,
                    max_file_size_bytes=RAW_SEGMENT_BYTES,
                    compression_worker=self._compression_worker,
                )
                spool_dir = Path(active_dir) / "realtime" / "syslog" / "_spool"
                spool_dir.mkdir(parents=True, exist_ok=True)
                self._spool_dir = spool_dir
                legacy_ingress = spool_dir / f"{run_id}.ndjson"
                bounded_ingress, ingress_gap = ingress_evidence_paths(Path(active_dir), run_id)
                self._disk_spool_path = legacy_ingress
                if bound is None:
                    # After an unclean exit a copy may overlap already written Raw. Never blindly
                    # replay it, even if the operator disables the budget at the next start.
                    if not bounded_ingress.is_symlink() and bounded_ingress.is_file():
                        self._ingress_spool_bytes = bounded_ingress.stat().st_size
                    if self._ingress_spool_bytes or (bounded_ingress.exists() and not bounded_ingress.is_file()) or bounded_ingress.is_symlink():
                        self._ingress_spool_state = "RECOVERY_REQUIRED"
                        self._ingress_spool_reason = "SYSLOG_INGRESS_UNCONFIRMED_COPY"
                        raise OSError(self._ingress_spool_reason)
                    self._ingress_gap_recorded = ingress_gap.exists() or ingress_gap.is_symlink()
                    if self._ingress_gap_recorded:
                        self._ingress_spool_reason = "SYSLOG_PRIOR_INGRESS_GAP"
                if self._ingress_spool_limit:
                    if legacy_ingress.is_symlink() or (legacy_ingress.exists() and legacy_ingress.stat().st_size):
                        raise OSError("SYSLOG_INGRESS_LEGACY_COPY_PENDING")
                    self._disk_spool_path = bounded_ingress
                    self._ingress_gap_path = ingress_gap
                    self._disk_spool_handle = bounded_ingress.open(
                        "r+b" if bounded_ingress.exists() else "x+b", buffering=0,
                    )
                    self._disk_spool_read_handle = bounded_ingress.open("rb")
                    opened = os.fstat(self._disk_spool_handle.fileno())
                    named = bounded_ingress.stat(follow_symlinks=False)
                    if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or opened.st_size
                        or not os.path.samestat(opened, named)
                        or not os.path.samestat(opened, os.fstat(self._disk_spool_read_handle.fileno()))):
                        raise OSError("SYSLOG_INGRESS_UNMANAGED_COPY")
                else:
                    self._disk_spool_handle = legacy_ingress.open("a", encoding="utf-8", newline="\n")
                    self._disk_spool_read_handle = legacy_ingress.open("r", encoding="utf-8")
                self._parser_spool_path = spool_dir / f"{run_id}.parser.ndjson"
                self._parser_spool_handle = self._parser_spool_path.open("a", encoding="utf-8", newline="\n")
                self._parser_spool_read_handle = self._parser_spool_path.open("r", encoding="utf-8")
                # Recount records left by an unclean exit so workers replay the spool.
                self._disk_queue_count = _line_count(self._disk_spool_path)
                self._parser_spool_count = _line_count(self._parser_spool_path)
                self._parser_spool_bytes = self._parser_spool_path.stat().st_size
                if bound is None:
                    recover_raw_files(
                        active_dir=Path(active_dir),
                        repository=self.repository,
                        run_id=run_id,
                    )
                self.refresh_inventory()
            port = int(listen_port)
            for attempt in range(8):
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
                sock.settimeout(0.5)
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                sock.bind((listen_host, port))
                if not tcp_enabled:
                    if bound is not None and bound.capability.windows_test:
                        bound.arm_windows(sock.getsockname())
                    break
                try:
                    self._tcp_server = TcpServer(sock.getsockname(), _GroundTcpHandler)
                    break
                except OSError as exc:
                    if port or attempt == 7 or exc.errno not in {errno.EADDRINUSE, 10048}:
                        raise
                    sock.close()
            if tcp_enabled:
                tcp = self._tcp_server
                tcp.stopping = self._stop
                tcp.log = logging.getLogger(__name__)
                tcp.request_timeout = SYSLOG_TCP_IDLE_TIMEOUT_SECONDS
                tcp.slots = threading.BoundedSemaphore(32)
                tcp.max_packet_size = SYSLOG_V2_MAX_PAYLOAD
                tcp.enqueue = self._enqueue_tcp_frame
                tcp.v2_capture_rejected = self._report_v2_tcp_rejection if bound is not None else None
        except Exception:
            if self._tcp_server is not None:
                self._tcp_server.server_close()
                self._tcp_server = None
            if sock is not None:
                sock.close()
            if self._compression_worker is not None:
                self._compression_worker.stop(timeout=1.0)
                self._compression_worker = None
            self._close_spool_handles()
            self._writer = None
            self._disk_spool_path = None
            self._parser_spool_path = None
            self._spool_dir = None
            self._run_id = ""
            self._v2_bound = None
            self._stop.set()
            raise
        self._v2_bound = bound
        self._v2_udp_only = self._v2_collect_only and not tcp_enabled
        self._socket = sock
        actual = sock.getsockname()
        self._listen_host = str(actual[0])
        self._listen_port = int(actual[1])
        self._listen_address = f"{actual[0]}:{actual[1]}"
        self._started_monotonic = time.monotonic()
        self._recv_thread = threading.Thread(
            target=self._recv_loop,
            name=f"ground-syslog-recv-{self.site_id}",
            daemon=True,
        )
        if not self._v2_collect_only:
            self._writer_thread = threading.Thread(
                target=self._writer_loop,
                name=f"ground-syslog-writer-{self.site_id}",
                daemon=True,
            )
            self._process_thread = threading.Thread(
                target=self._process_loop,
                name=f"ground-syslog-process-{self.site_id}",
                daemon=True,
            )
            self._writer_thread.start()
            self._process_thread.start()
        self._recv_thread.start()
        if self._tcp_server is not None:
            self._tcp_thread = threading.Thread(
                target=self._tcp_server.serve_forever,
                kwargs={"poll_interval": 0.1},
                name=f"ground-syslog-tcp-{self.site_id}",
                daemon=True,
            )
            self._tcp_thread.start()
        return self._loopback_registration()

    def _loopback_registration(self) -> LoopbackSyslogRegistration | None:
        bound = self._v2_bound
        if (not self._v2_collect_only or bound is None or self._tcp_server is not None
                or self._stop.is_set() or self._socket is None):
            return None
        return LoopbackSyslogRegistration(
            (self._listen_host, self._listen_port), bound.capability.site_uuid, bound.session, bound.generation,
        )

    @property
    def _v2_collect_only(self) -> bool:
        return self._v2_capture is not None and self._v2_capture.mode is CollectionMode.COLLECT_ONLY

    @property
    def running(self) -> bool:
        return bool(self._recv_thread and self._recv_thread.is_alive())

    def stop(self, *, timeout_seconds: float = 5.0) -> dict[str, Any]:
        """Stop receiver, writer and parser in bounded dependency order."""
        bounded_capture = self._v2_udp_only
        if bounded_capture:
            deadline = time.monotonic() + max(0.1, float(timeout_seconds))
            # The UDP receive thread checks this event before admitting a frame.
            # Do not wait on its ingress lock while an admitted Raw write is blocked.
            self._stop.set()
        else:
            with self._ingress_lock:
                self._stop.set()
            deadline = time.monotonic() + max(0.1, float(timeout_seconds))
        if self._tcp_server is not None:
            self._tcp_server.shutdown()
            self._tcp_server.server_close()
            if self._tcp_thread is not None:
                self._tcp_thread.join()
            self._tcp_server = self._tcp_thread = None
        sock = self._socket
        self._socket = None
        if sock is not None:
            sock.close()
        if self._recv_thread is not None:
            self._recv_thread.join(timeout=max(0.0, deadline - time.monotonic()))
        writer_thread = self._writer_thread
        if writer_thread is not None:
            writer_thread.join(timeout=max(0.0, deadline - time.monotonic()))
        writer_finished = writer_thread is None or not writer_thread.is_alive()
        closed_file_count = 0
        if writer_finished and self._writer is not None:
            if self._ingress_spool_limit and not self._disk_queue_count:
                self._retire_bounded_ingress()
            try:
                closed_file_count = self._writer.close()
            except (OSError, ValueError):
                if not self._ingress_spool_limit:
                    raise
                with self._disk_spool_lock:
                    self._block_bounded_ingress("SYSLOG_INGRESS_RAW_SEAL_FAILED")
                metadata_flushed = False
            else:
                metadata_flushed = self._writer.flush_metadata(
                    timeout=max(0.0, deadline - time.monotonic())
                )
            if not metadata_flushed:
                self._last_error = self._writer.metadata_error or "syslog raw metadata did not flush"
        else:
            metadata_flushed = writer_finished
        compression_worker = self._compression_worker
        if compression_worker is not None and writer_finished and metadata_flushed:
            compression_flushed = compression_worker.stop(
                timeout=max(0.0, deadline - time.monotonic())
            )
            if not compression_flushed:
                self._last_error = "syslog compression worker did not stop"
        else:
            compression_flushed = compression_worker is None
        parser_thread = self._process_thread
        if parser_thread is not None:
            parser_thread.join(timeout=max(0.0, deadline - time.monotonic()))
        udp_port_released = _udp_port_is_available(
            self._listen_host, self._listen_port
        )
        threads = [
            thread
            for thread in (self._recv_thread, self._writer_thread, self._process_thread)
            if thread is not None
        ]
        alive = [thread.name for thread in threads if thread.is_alive()]
        drain_timed_out = bool(
            bounded_capture and self._recv_thread is not None
            and (self._recv_thread.is_alive() or time.monotonic() >= deadline)
        )
        if drain_timed_out or alive or not writer_finished or not metadata_flushed or not compression_flushed:
            capture_drain = {
                "data_complete": False,
                "drain_timed_out": drain_timed_out,
                **self._v2_capture_metrics(),
            } if bounded_capture else {}
            return {
                "success": False,
                **capture_drain,
                "udp_port_released": udp_port_released,
                "alive_thread_names": alive,
                "queue_empty": self._queue.empty(),
                "queue_length": self._queue.qsize(),
                "parser_queue_length": self._parser_queue.qsize(),
                "parser_spool_count": self._parser_spool_count,
                "database_pending_count": len(self._event_batch),
                "projection_deferred_count": self._projection_deferred,
                "projection_defer_reason": self._projection_defer_reason,
                "projection_index_state": self._projection_index_state,
                "closed_file_count": closed_file_count,
                "received_count": self._received_count,
                "dropped_count": self._dropped_count,
                **self._ingress_spool_metrics(),
                "metadata_flushed": metadata_flushed,
                "compression_flushed": compression_flushed,
            }
        self._recv_thread = self._writer_thread = self._process_thread = None
        if not self._projection_deferred:
            self._drain_remaining()
        with self._disk_spool_lock:
            if not self._ingress_spool_limit and self._disk_queue_count == 0 and self._disk_spool_handle is not None:
                self._disk_spool_handle.seek(0)
                self._disk_spool_handle.truncate()
                self._disk_spool_handle.flush()
            if self._parser_spool_count == 0 and self._parser_spool_handle is not None:
                self._parser_spool_handle.seek(0)
                self._parser_spool_handle.truncate()
                self._parser_spool_handle.flush()
        self._close_spool_handles()
        settled_batch = self._flush_events()
        if settled_batch:
            self._projection_backpressured = False
        projection_flushed = settled_batch and not self._projection_deferred
        if self._ingress_gap_witness_failed:
            self._ingress_gap_witness_failed = False
            self._record_ingress_gap(self._ingress_spool_reason or "SYSLOG_PRIOR_INGRESS_GAP")
        ingress_result = self._ingress_spool_metrics()
        self._disk_queue_count = 0
        self._parser_spool_count = 0
        self._writer = None
        self._compression_worker = None
        self._disk_spool_path = None
        self._parser_spool_path = None
        self._spool_dir = None
        self._run_id = ""
        self._v2_bound = None
        self._v2_udp_only = False
        self._listen_address = ""
        self._listen_host = ""
        self._listen_port = 0
        return {
            "success": (
                self._queue.empty()
                and udp_port_released
                and projection_flushed
                and metadata_flushed
                and compression_flushed
                and not ingress_result["ingress_spool_bytes"]
                and not self._ingress_spool_blocked
            ),
            "udp_port_released": udp_port_released,
            "alive_thread_names": [],
            "queue_empty": self._queue.empty(),
            "queue_length": self._queue.qsize(),
            "closed_file_count": closed_file_count,
            "projection_flushed": projection_flushed,
            "projection_deferred_count": self._projection_deferred,
            "projection_defer_reason": self._projection_defer_reason,
            "projection_index_state": self._projection_index_state,
            "metadata_flushed": metadata_flushed,
            "compression_flushed": compression_flushed,
            "received_count": self._received_count,
            "dropped_count": self._dropped_count,
            "raw_write_failed_count": self._raw_write_failed_count,
            **ingress_result,
            "data_complete": (
                self._dropped_count == 0 and self._written_count == self._received_count
                and not ingress_result["ingress_spool_bytes"]
                and not ingress_result["ingress_gap_recorded"]
                and not self._ingress_spool_blocked
                and (self._v2_capture is None or not self._v2_tcp_frame_rejected and not self._udp_receive_error_count
                     and not self._v2_capture_witness_failed)
            ),
            **self._v2_capture_metrics(),
        }

    def _close_spool_handles(self) -> None:
        with self._disk_spool_lock:
            for handle in (
                self._disk_spool_handle,
                self._parser_spool_handle,
                self._disk_spool_read_handle,
                self._parser_spool_read_handle,
            ):
                if handle is None:
                    continue
                try:
                    handle.flush()
                except (OSError, ValueError):
                    pass
                try:
                    handle.close()
                except OSError:
                    pass
        self._disk_spool_handle = self._parser_spool_handle = None
        self._disk_spool_read_handle = self._parser_spool_read_handle = None

    @property
    def _endpoint_by_ip(self):
        return self._inventory_identity_indexes[0]

    @_endpoint_by_ip.setter
    def _endpoint_by_ip(self, value):
        self._inventory_identity_indexes = (value, self._inventory_identity_indexes[1])

    @property
    def _endpoint_by_hostname(self):
        return self._inventory_identity_indexes[1]

    @_endpoint_by_hostname.setter
    def _endpoint_by_hostname(self, value):
        self._inventory_identity_indexes = (self._inventory_identity_indexes[0], value)

    def refresh_inventory(self, *, snapshot=None) -> None:
        with self._inventory_refresh_lock:
            self._refresh_inventory(snapshot or self.repository.inventory_snapshot())

    def _refresh_inventory(self, snapshot) -> None:
        if snapshot.site_id != self.site_id:
            raise ValueError("SYSLOG_INVENTORY_SITE_MISMATCH")
        if snapshot.loaded_at < self._inventory_loaded_at:
            return
        self._inventory_loaded_at = snapshot.loaded_at
        if snapshot.revision == self._inventory_revision:
            return
        active = snapshot.inventory()
        by_ip: dict[str, list[dict[str, Any]]] = {}
        by_host: dict[str, list[dict[str, Any]]] = {}
        for train in active:
            if not bool(train.get("enabled", True)):
                continue
            for endpoint in train.get("endpoints", []):
                if endpoint.get("binding_status") != "ACTIVE":
                    continue
                value = {**endpoint, "train_id": train["train_id"], "train_no": train.get("train_no", "")}
                addresses = {
                    str(endpoint.get("management_ip") or "").strip(),
                    str(endpoint.get("backup_management_ip") or "").strip(),
                    str(endpoint.get("last_syslog_source_ip") or "").strip(),
                }
                hostnames = {
                    str(endpoint.get("source_hostname") or "").strip().casefold(),
                    str(endpoint.get("syslog_hostname") or "").strip().casefold(),
                    str(endpoint.get("device_name") or "").strip().casefold(),
                }
                for address in addresses - {""}:
                    by_ip.setdefault(address, []).append(value)
                for hostname in hostnames - {""}:
                    by_host.setdefault(hostname, []).append(value)
        # Parser takes one reference, never an IP index from one revision and
        # a hostname index from another publication.
        self._inventory_identity_indexes = (by_ip, by_host)
        self._inventory_revision = snapshot.revision

    def refresh_ap_identity(self) -> int:
        return self._ap_resolver.refresh_revision()

    def health_snapshot(self) -> dict[str, Any]:
        elapsed = max(0.001, time.monotonic() - self._started_monotonic) if self._started_monotonic else 1.0
        writer = self._writer
        compression_worker = self._compression_worker
        self._refresh_spool_guard(force=True)
        spool_metrics = self._spool_metrics()
        parser_queue_length = self._parser_queue.qsize() + max(0, int(self._parser_spool_count))
        position_latency = tuple(self._position_latency_samples)
        receive_to_raw = tuple(self._stage_receive_to_raw_samples)
        raw_to_parse = tuple(self._stage_raw_to_parse_samples)
        parse_to_commit = tuple(self._stage_parse_to_commit_samples)
        queue_wait = tuple(self._queue_wait_samples)
        projection_duration = tuple(self._projection_duration_samples)
        return {
            "udp_running": self.running,
            "udp_listen_address": self._listen_address,
            "tcp_listen_address": self._listen_address if self._tcp_server is not None else "",
            "udp_receive_rate_per_second": round(self._udp_received_count / elapsed, 3),
            "udp_received_count": self._udp_received_count,
            "udp_last_received_at": self._udp_last_received_at,
            "tcp_receive_rate_per_second": round(self._tcp_received_count / elapsed, 3),
            "tcp_received_count": self._tcp_received_count,
            "tcp_last_received_at": self._tcp_last_received_at,
            "udp_unidentified_count": self._unidentified_count,
            "udp_identity_conflict_count": self._identity_conflict_count,
            "received_count": self._received_count,
            "last_received_at": self._last_received_at,
            "udp_queue_length": self._queue.qsize(),
            "udp_queue_capacity": self._queue.maxsize,
            "udp_queue_pressure": round(self._queue.qsize() / self._queue.maxsize, 4),
            "udp_dropped_count": self._dropped_count,
            "udp_socket_error_count": self._udp_receive_error_count,
            "raw_records_written": writer.records_written if writer else self._v2_persisted,
            "raw_bytes_written": writer.bytes_written if writer else self._v2_persisted_bytes,
            **self._v2_capture_metrics(),
            "raw_write_rate_bytes_per_second": round(writer.bytes_written / elapsed, 3) if writer else 0.0,
            "raw_last_write_duration_ms": writer.last_write_duration_ms if writer else 0.0,
            "database_pending_count": len(self._event_batch),
            "projection_backpressured": self._projection_backpressured,
            "projection_index_state": self._projection_index_state,
            "projection_input_bytes": self._projection_input_bytes,
            "projection_deferred_count": self._projection_deferred,
            "projection_defer_reason": self._projection_defer_reason,
            "database_last_batch_duration_ms": self._batch_duration_ms,
            "projection_wait_raw_count": self._projection_wait_raw_count,
            "projection_started_count": self._projection_started_count,
            "projection_checkpoint_blocked_count": self._projection_checkpoint_blocked_count,
            "projection_checkpoint_advanced_count": self._projection_checkpoint_advanced_count,
            "projection_failed_count": self._projection_failed_count,
            "projection_failure_types": dict(self._projection_failure_types),
            "projection_completed_count": self._projection_completed_count,
            "projection_p95_ms": _percentile(projection_duration, 95),
            "raw_file_missing_count": self._raw_file_missing_count,
            "raw_file_registered_count": writer.metadata_registered_count if writer else 0,
            "raw_file_register_failed_count": writer.metadata_failed_count if writer else 0,
            "raw_file_pending_count": writer.metadata_pending_count if writer else 0,
            "raw_file_register_wait_ms": writer.metadata_wait_ms if writer else 0.0,
            "raw_file_register_retry_count": writer.metadata_retry_count if writer else 0,
            "raw_file_register_p95_ms": writer.metadata_latency_p95_ms if writer else None,
            "queue_max_depth": self._queue_max_depth,
            "queue_wait_p50_ms": _percentile(queue_wait, 50),
            "queue_wait_p95_ms": _percentile(queue_wait, 95),
            "open_file_count": writer.open_file_count if writer else 0,
            "last_error": self._projection_error or self._last_error,
            "raw_file": writer.current_file if writer else "",
            "received": self._received_count,
            "queue_accepted_count": 0 if self._v2_collect_only else self._received_count - self._dropped_count,
            "written": self._written_count,
            "parsed": self._parsed_count,
            "parse_success_count": self._parse_success_count,
            "parse_error_count": self._parse_error_count,
            "parse_ignored_count": self._parse_ignored_count,
            "parser_rate_per_second": round(self._parse_success_count / elapsed, 3),
            "db_saved": self._db_saved_count,
            "dropped": self._dropped_count,
            "raw_write_failed_count": self._raw_write_failed_count,
            "disk_queue_count": self._disk_queue_count,
            "parser_queue_size": parser_queue_length,
            "parser_queue_capacity": self._parser_queue.maxsize,
            "raw_writer_queue_length": self._queue.qsize() + max(0, int(self._disk_queue_count)),
            "oldest_unprocessed_log_wait_partial": bool(self._disk_queue_count or self._parser_spool_count),
            "oldest_unprocessed_log_wait_seconds": round(
                self._oldest_pending_wait_seconds(), 3
            ),
            "parser_spool_failed_count": self._parser_spool_failed_count,
            "position_update_count": self._position_update_count,
            "position_updates_per_second": round(self._position_update_count / elapsed, 3),
            "position_duplicate_count": self._position_duplicate_count,
            "position_out_of_order_count": self._position_out_of_order_count,
            "position_latency_p50_ms": _percentile(position_latency, 50),
            "position_latency_p95_ms": _percentile(position_latency, 95),
            "position_latency_p99_ms": _percentile(position_latency, 99),
            "stage_receive_to_raw_p50_ms": _percentile(receive_to_raw, 50),
            "stage_receive_to_raw_p95_ms": _percentile(receive_to_raw, 95),
            "stage_receive_to_raw_p99_ms": _percentile(receive_to_raw, 99),
            "stage_raw_to_parse_p50_ms": _percentile(raw_to_parse, 50),
            "stage_raw_to_parse_p95_ms": _percentile(raw_to_parse, 95),
            "stage_raw_to_parse_p99_ms": _percentile(raw_to_parse, 99),
            "stage_parse_to_position_p50_ms": _percentile(parse_to_commit, 50),
            "stage_parse_to_position_p95_ms": _percentile(parse_to_commit, 95),
            "stage_parse_to_position_p99_ms": _percentile(parse_to_commit, 99),
            "memory_queue_size": self._queue.qsize(),
            "memory_queue_capacity": self._queue.maxsize,
            "writer_alive": bool(self._writer_thread and self._writer_thread.is_alive()),
            "parser_alive": bool(self._process_thread and self._process_thread.is_alive()),
            "receiver_alive": bool(self._recv_thread and self._recv_thread.is_alive()),
            "raw_file_size": self._raw_file_size,
            "last_write_time": self._last_write_time,
            **spool_metrics,
            **self._ingress_spool_metrics(),
            "spool_guard_state": self._spool_guard_state,
            "spool_warning_percent": self._spool_warning_percent,
            "spool_critical_percent": self._spool_critical_percent,
            "spool_emergency_percent": self._spool_emergency_percent,
            "storage_profile": self._storage_profile.name,
            "profile_source": self._storage_profile.profile_source,
            "raw_flush_count": writer.flush_count if writer else 0,
            "raw_batch_bytes_avg": (
                writer.flush_bytes_total / writer.flush_count
                if writer and writer.flush_count else 0.0
            ),
            "durable_sync_count": writer.durable_sync_count if writer else 0,
            "durable_sync_latency_ms": writer.durable_sync_latency_ms if writer else 0.0,
            "db_batch_size": self._event_batch_size,
            "db_batch_interval_ms": round(self._event_batch_interval * 1000),
            **(
                compression_worker.snapshot()
                if compression_worker is not None
                else {
                    "compression_queue_size": 0,
                    "compression_queue_capacity": 0,
                    "compression_submitted_count": 0,
                    "compression_completed_count": 0,
                    "compression_failed_count": 0,
                    "compression_skipped_count": 0,
                    "compression_queue_full_count": 0,
                    "compression_recovery_count": 0,
                    "compression_pending_count": None,
                    "compression_last_error": "",
                    "compression_worker_alive": False,
                }
            ),
        }

    def _spool_metrics(self) -> dict[str, int | float]:
        spool_dir = self._spool_dir
        if spool_dir is None:
            return {
                "spool_bytes": 0,
                "spool_files": 0,
                "disk_free_bytes": 0,
                "disk_usage_percent": 0.0,
            }
        spool_bytes = 0
        spool_files = 0
        try:
            for path in spool_dir.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    spool_files += 1
                    spool_bytes += path.stat().st_size
            usage = shutil.disk_usage(spool_dir)
            disk_usage_percent = (
                ((usage.total - usage.free) / usage.total * 100.0)
                if usage.total
                else 0.0
            )
            return {
                "spool_bytes": spool_bytes,
                "spool_files": spool_files,
                "disk_free_bytes": int(usage.free),
                "disk_usage_percent": round(disk_usage_percent, 3),
            }
        except OSError as exc:
            self._last_error = f"spool disk metrics failed: {exc}"
            return {
                "spool_bytes": spool_bytes,
                "spool_files": spool_files,
                "disk_free_bytes": 0,
                "disk_usage_percent": 0.0,
            }

    def _refresh_spool_guard(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if (
            not force
            and now - self._last_spool_guard_refresh_monotonic
            < self._SPOOL_GUARD_REFRESH_INTERVAL_SECONDS
        ):
            return
        self._last_spool_guard_refresh_monotonic = now
        metrics = self._spool_metrics()
        usage = float(metrics["disk_usage_percent"])
        if usage >= self._spool_emergency_percent:
            state = "EMERGENCY"
        elif usage >= self._spool_critical_percent:
            state = "CRITICAL"
        elif usage >= self._spool_warning_percent:
            state = "WARNING"
        else:
            state = "NORMAL"
        previous = self._spool_guard_state
        self._spool_guard_state = state
        if state == previous:
            return
        if state == "NORMAL" and previous != "NORMAL":
            code = "SYSLOG_SPOOL_DISK_RECOVERED"
            severity = "info"
            message = "Syslog spool 磁盘占用已恢复正常"
        else:
            code = f"SYSLOG_SPOOL_DISK_{state}"
            severity = "error" if state in {"CRITICAL", "EMERGENCY"} else "warning"
            message = f"Syslog spool 磁盘占用达到 {state} 阈值"
        try:
            self.repository.add_health_event(
                run_id=self._run_id,
                component="syslog_spool",
                severity=severity,
                code=code,
                message=message,
                details={
                    **metrics,
                    "spool_guard_state": state,
                    "warning_percent": self._spool_warning_percent,
                    "critical_percent": self._spool_critical_percent,
                    "emergency_percent": self._spool_emergency_percent,
                },
            )
        except Exception as exc:
            self._last_error = f"{exc.__class__.__name__}: {exc}"

    def _next_global_receive_sequence(self) -> int:
        self._global_receive_sequence += 1
        return self._global_receive_sequence

    def _next_source_receive_sequence(self, source_ip: str, source_port: int) -> int:
        key = (source_ip, source_port)
        value = self._source_receive_sequences.get(key, 0) + 1
        self._source_receive_sequences[key] = value
        return value

    def _track_pending(self, envelope: UdpEnvelope) -> None:
        with self._pending_lock:
            sequence = int(envelope.global_receive_sequence)
            self._pending_receive_times.setdefault(sequence, str(envelope.receive_time))

    def _forget_pending(self, envelope: UdpEnvelope) -> None:
        with self._pending_lock:
            self._pending_receive_times.pop(int(envelope.global_receive_sequence), None)

    def _oldest_pending_wait_seconds(self) -> float:
        with self._pending_lock:
            value = next(iter(self._pending_receive_times.values()), "")
        parsed = _datetime_or_none(value)
        if parsed is None:
            return 0.0
        return max(0.0, (datetime.now().astimezone() - parsed).total_seconds())

    def _v2_capture_metrics(self) -> dict[str, int | str]:
        if self._v2_capture is None:
            return {}
        return {
            "v2_capture_mode": self._v2_capture.mode.value,
            "v2_raw_persisted": self._v2_persisted,
            "v2_raw_persisted_bytes": self._v2_persisted_bytes,
            "v2_raw_failed": self._v2_capture_failed,
            "v2_capture_witness_failed": self._v2_capture_witness_failed,
            "v2_tcp_frame_rejected": self._v2_tcp_frame_rejected,
        }

    def _report_v2_tcp_rejection(self, reason: str) -> None:
        with self._ingress_lock:
            if not self._stop.is_set():
                self._v2_tcp_frame_rejected += 1
                self._last_error = reason

    def _recv_loop(self) -> None:
        sock = self._socket
        if sock is None:
            return
        run_udp_receive_loop(
            sock,
            self._stop,
            lambda payload, address: self._enqueue_frame(payload, address, transport="UDP"),
            self._handle_udp_receive_error,
        )

    def _handle_udp_receive_error(self, exc: OSError) -> None:
        if not self._stop.is_set():
            self._udp_receive_error_count += 1
            self._last_error = f"{exc.__class__.__name__}: {exc}"

    def _enqueue_tcp_frame(
        self,
        payload: bytes,
        address: tuple[str, int],
        source_sequence: int | None = None,
    ) -> None:
        self._enqueue_frame(
            payload, address, source_sequence=source_sequence, transport="TCP",
        )

    def _enqueue_frame(
        self,
        payload: bytes,
        address: tuple[str, int],
        source_sequence: int | None = None,
        *,
        transport: str = "UDP",
    ) -> None:
        host_received_ns = time.time_ns() if self._v2_capture is not None else 0
        with self._ingress_lock:
            if self._stop.is_set():
                return
            envelope = UdpEnvelope(
                source_ip=str(address[0]),
                source_port=int(address[1]),
                receive_time=datetime.now().astimezone().isoformat(timespec="milliseconds"),
                global_receive_sequence=self._next_global_receive_sequence(),
                source_receive_sequence=source_sequence or self._next_source_receive_sequence(
                    str(address[0]), int(address[1])
                ),
                payload=payload,
                transport=transport,
            )
            self._received_count += 1
            self._last_received_at = envelope.receive_time
            if transport == "TCP":
                self._tcp_received_count += 1
                self._tcp_last_received_at = envelope.receive_time
            else:
                self._udp_received_count += 1
                self._udp_last_received_at = envelope.receive_time
            if self._v2_capture is not None:
                scope = SyslogCaptureScope(
                    self.site_id, self._run_id, envelope.transport, envelope.source_ip, envelope.source_port,
                    envelope.source_receive_sequence, envelope.receive_time,
                )
                try:
                    if self._v2_bound is None:
                        raise RuntimeError("Syslog capture is not bound to this run")
                    self._v2_bound.commit(
                        scope, envelope.global_receive_sequence, envelope.payload, host_received_ns,
                    )
                except SyslogWitnessUnavailable:
                    # BoundSyslogCapture has already matched the carried durable
                    # receipt. Do not count this as lost or authorize projection.
                    self._v2_capture_witness_failed += 1
                    self._v2_persisted += 1
                    self._v2_persisted_bytes += len(envelope.payload)
                    if self._v2_collect_only:
                        self._written_count += 1
                        self._last_write_time = envelope.receive_time
                    self._last_error = "SYSLOG_V2_CAPTURE_WITNESS_UNCONFIRMED"
                    return
                except Exception:
                    self._v2_capture_failed += 1
                    self._raw_write_failed_count += 1
                    self._dropped_count += 1
                    self._raw_write_error = self._last_error = "SYSLOG_V2_DURABILITY_UNCONFIRMED"
                    return
                self._v2_persisted += 1
                self._v2_persisted_bytes += len(envelope.payload)
                if self._v2_collect_only:
                    self._written_count += 1
                    self._last_write_time = envelope.receive_time
                    return
            if self._ingress_spool_limit:
                with self._disk_spool_lock:
                    if self._ingress_spool_blocked:
                        self._reject_bounded_ingress("SYSLOG_INGRESS_RECOVERY_REQUIRED", "RECOVERY_REQUIRED")
                        return
                    # All queued memory is older than the first spill. New ingress
                    # must follow the disk tail until that older backlog is written.
                    if self._disk_queue_count:
                        self._spool_envelope(envelope)
                        return
            self._track_pending(envelope)
            try:
                self._queue.put_nowait(envelope)
                self._queue_max_depth = max(self._queue_max_depth, self._queue.qsize())
            except queue.Full:
                # Do not mirror unbounded disk backlog in heap telemetry.
                self._forget_pending(envelope)
                self._spool_envelope(envelope)

    def _spool_envelope(self, envelope: UdpEnvelope) -> None:
        """Stage overflow for the Raw writer; a failed admission is not a Raw receipt."""

        path = self._disk_spool_path
        if path is None:
            self._dropped_count += 1
            return
        payload = {
            "source_ip": envelope.source_ip,
            "source_port": envelope.source_port,
            "receive_time": envelope.receive_time,
            "transport": envelope.transport,
            "global_receive_sequence": envelope.global_receive_sequence,
            "source_receive_sequence": envelope.source_receive_sequence,
            "payload": base64.b64encode(envelope.payload).decode("ascii"),
        }
        serialized = json.dumps(payload, separators=(",", ":")) + "\n"
        if self._ingress_spool_limit:
            self._append_bounded_ingress(serialized.encode("ascii"))
            return
        try:
            with self._disk_spool_lock:
                handle = self._disk_spool_handle
                if handle is None:
                    raise OSError("UDP spool handle is closed")
                handle.write(serialized)
                self._disk_spool_since_flush += 1
                if self._disk_spool_since_flush >= self._SPOOL_FLUSH_BATCH_SIZE:
                    handle.flush()
                    self._disk_spool_since_flush = 0
            self._disk_queue_count += 1
        except OSError as exc:
            self._last_error = f"{exc.__class__.__name__}: {exc}"
            self._dropped_count += 1

    def _ingress_spool_metrics(self) -> dict[str, Any]:
        return {
            "ingress_spool_limit_bytes": self._ingress_spool_limit,
            "ingress_spool_bytes": self._ingress_spool_bytes,
            "ingress_spool_pending_count": self._disk_queue_count if self._ingress_spool_limit else 0,
            "ingress_spool_rejected_count": self._ingress_spool_rejected,
            "ingress_spool_rejected_by_reason": dict(self._ingress_rejections_by_reason),
            "ingress_spool_state": self._ingress_spool_state,
            "ingress_spool_reason": self._ingress_spool_reason,
            "ingress_gap_recorded": self._ingress_gap_recorded,
            "ingress_gap_witness_failed": self._ingress_gap_witness_failed,
        }

    def _record_ingress_gap(self, reason: str) -> None:
        path = self._ingress_gap_path
        if path is None or self._ingress_gap_recorded or self._ingress_gap_witness_failed:
            return
        try:
            # One small, sticky witness per run. Counters remain session metrics;
            # a recovered marker alone never pretends to know a total loss count.
            with path.open("xb") as witness:
                witness.write((reason + "\n").encode("ascii"))
                witness.flush()
                os.fsync(witness.fileno())
        except FileExistsError:
            pass
        except OSError:
            # A nearly full/failed volume may not accept even a witness. Keep
            # the in-memory verdict + reject this session's archive regardless.
            self._last_error = "SYSLOG_INGRESS_GAP_WITNESS_WRITE_FAILED"
            self._ingress_gap_witness_failed = True
            return
        self._ingress_gap_recorded = True

    def _reject_bounded_ingress(self, reason: str, state: str) -> None:
        self._ingress_spool_rejected += 1
        self._ingress_rejections_by_reason[reason] = self._ingress_rejections_by_reason.get(reason, 0) + 1
        self._dropped_count += 1
        self._ingress_spool_state = state
        self._last_error = self._ingress_spool_reason = reason
        self._record_ingress_gap(reason)

    def _append_bounded_ingress(self, row: bytes) -> None:
        with self._disk_spool_lock:
            handle, path = self._disk_spool_handle, self._disk_spool_path
            maximum = self._ingress_spool_limit
            if self._ingress_spool_bytes + len(row) > maximum:
                self._reject_bounded_ingress("SYSLOG_INGRESS_SPOOL_LIMIT", "SATURATED")
                return
            if handle is None or path is None:
                self._reject_bounded_ingress("SYSLOG_INGRESS_SPOOL_WRITE_FAILED", "IO_BLOCKED")
                return
            try:
                free = shutil.disk_usage(path.parent).free
            except OSError:
                self._reject_bounded_ingress("SYSLOG_INGRESS_DISK_UNKNOWN", "IO_BLOCKED")
                return
            if free - len(row) < self._ingress_spool_reserve:
                self._reject_bounded_ingress("SYSLOG_INGRESS_DISK_RESERVE", "DISK_RESERVE")
                return
            offset = self._ingress_spool_bytes
            try:
                handle.seek(offset)
                if handle.write(row) != len(row):
                    raise OSError("short Syslog ingress spool write")
            except OSError:
                # Count only this unadmitted record as dropped. Earlier complete
                # rows remain queued and are never touched by the rollback.
                try:
                    handle.truncate(offset)
                except OSError:
                    self._ingress_spool_blocked = True
                    try:
                        self._ingress_spool_bytes = os.fstat(handle.fileno()).st_size
                    except OSError:
                        pass
                self._reject_bounded_ingress(
                    "SYSLOG_INGRESS_SPOOL_WRITE_FAILED",
                    "RECOVERY_REQUIRED" if self._ingress_spool_blocked else "IO_BLOCKED",
                )
                return
            self._ingress_spool_bytes += len(row)
            self._disk_queue_count += 1
            self._ingress_spool_state = "BUFFERING"

    def _peek_bounded_ingress(self) -> tuple[UdpEnvelope | None, int]:
        with self._disk_spool_lock:
            if not self._disk_queue_count:
                return None, 0
            handle = self._disk_spool_read_handle
            try:
                if handle is None:
                    raise OSError("missing Syslog ingress reader")
                handle.seek(self._disk_spool_read_offset)
                # Max legacy UDP frame is 65535 bytes; check absolute row bound
                # and require the full generated NDJSON record before proceeding.
                line = handle.readline(min(self._ingress_spool_limit + 1, 128 * 1024))
                if not line.endswith(b"\n"):
                    raise ValueError("incomplete Syslog ingress record")
                value = json.loads(line)
                if not isinstance(value, dict) or value.get("transport") not in {"UDP", "TCP"}:
                    raise ValueError("invalid Syslog ingress record")
                envelope = UdpEnvelope(
                    source_ip=str(value["source_ip"]),
                    source_port=int(value["source_port"]),
                    receive_time=str(value["receive_time"]),
                    transport=value["transport"],
                    global_receive_sequence=int(value["global_receive_sequence"]),
                    source_receive_sequence=int(value["source_receive_sequence"]),
                    payload=base64.b64decode(value["payload"], validate=True),
                )
                return envelope, handle.tell()
            except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
                self._block_bounded_ingress("SYSLOG_INGRESS_SPOOL_READ_FAILED")
                return None, 0

    def _block_bounded_ingress(self, reason: str) -> None:
        self._ingress_spool_blocked = True
        self._ingress_spool_state = "RECOVERY_REQUIRED"
        self._last_error = self._ingress_spool_reason = reason

    def _retire_bounded_ingress(self) -> None:
        if self._disk_queue_count or not self._ingress_spool_bytes or self._ingress_spool_blocked:
            return
        writer = self._writer
        if writer is None:
            return
        try:
            # No replay is in flight: only this writer may acknowledge a row.
            # Enqueue can continue during the barrier, but a new disk row then
            # vetoes truncation. This is not a cross-file atomic commit.
            writer.sync_ingress_raw()
            if not writer.flush_metadata(timeout=0.1):
                return
            with self._disk_spool_lock:
                if self._disk_queue_count or self._ingress_spool_blocked:
                    return
                handle = self._disk_spool_handle
                if handle is None:
                    raise OSError("missing Syslog ingress writer")
                handle.truncate(0)
                handle.seek(0)
                reader = self._disk_spool_read_handle
                if reader is not None:
                    # An end-relative seek discards the buffered read-ahead before
                    # this inode starts serving the next epoch.
                    reader.seek(0, os.SEEK_END)
                self._disk_spool_read_offset = self._ingress_spool_bytes = 0
                self._ingress_spool_state = "READY"
        except OSError:
            with self._disk_spool_lock:
                self._block_bounded_ingress("SYSLOG_INGRESS_RETIRE_FAILED")

    def _next_spooled(self) -> UdpEnvelope | None:
        path = self._disk_spool_path
        if path is None or not path.exists():
            return None
        with self._disk_spool_lock:
            handle = self._disk_spool_read_handle
            if handle is None:
                return None
            if self._disk_spool_since_flush and self._queue.empty():
                writer = self._disk_spool_handle
                if writer is not None:
                    writer.flush()
                self._disk_spool_since_flush = 0
            handle.seek(self._disk_spool_read_offset)
            line = handle.readline()
            if not line:
                return None
            self._disk_spool_read_offset = handle.tell()
        try:
            value = json.loads(line)
            envelope = UdpEnvelope(
                source_ip=str(value["source_ip"]),
                source_port=int(value["source_port"]),
                receive_time=str(value["receive_time"]),
                global_receive_sequence=int(value["global_receive_sequence"]),
                source_receive_sequence=int(value["source_receive_sequence"]),
                payload=base64.b64decode(str(value["payload"])),
                transport=str(value.get("transport") or "UDP"),
            )
            self._track_pending(envelope)
            return envelope
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None

    def _writer_loop(self) -> None:
        while not self._stop.is_set() or not self._queue.empty() or self._disk_queue_count:
            # Preserve the legacy priority when not opted in. The bounded
            # policy instead drains older memory, then the newer disk tail.
            from_memory = False
            ingress_offset = 0
            if self._ingress_spool_limit:
                with self._disk_spool_lock:
                    if self._ingress_spool_blocked:
                        return
                    try:
                        envelope = self._queue.get_nowait()
                        from_memory = True
                    except queue.Empty:
                        envelope, ingress_offset = self._peek_bounded_ingress()
                        if self._ingress_spool_blocked:
                            return
            else:
                envelope = self._next_spooled()
                if envelope is not None:
                    self._disk_queue_count = max(0, self._disk_queue_count - 1)
            if envelope is None:
                if self._ingress_spool_limit:
                    self._retire_bounded_ingress()
                from_memory = True
                try:
                    envelope = self._queue.get(timeout=0.05)
                except queue.Empty:
                    continue
            elif not from_memory:
                self._track_pending(envelope)
            if envelope is None:
                continue
            try:
                queue_wait_ms = _stage_duration_ms(
                    envelope.receive_time,
                    datetime.now().astimezone().isoformat(timespec="milliseconds"),
                )
                if queue_wait_ms is not None:
                    self._queue_wait_samples.append(queue_wait_ms)
                record, receive_time = self._build_raw_record(envelope)
                if self._writer is None:
                    self._forget_pending(envelope)
                    continue
                try:
                    file_id, line_number = self._writer.write(record, receive_time)
                except Exception as exc:
                    self._raw_write_error = f"{exc.__class__.__name__}: {exc}"
                    self._last_error = self._raw_write_error
                    self._raw_write_failed_count += 1
                    self._forget_pending(envelope)
                    if ingress_offset:
                        # Write may have succeeded partially. Do not acknowledge,
                        # delete or replay the ambiguous row past this point.
                        with self._disk_spool_lock:
                            self._block_bounded_ingress("SYSLOG_INGRESS_RAW_RECEIPT_UNCONFIRMED")
                        return
                    self._dropped_count += 1
                    if self._ingress_spool_limit:
                        self._record_ingress_gap("SYSLOG_RAW_WRITE_FAILED")
                    continue
                if ingress_offset:
                    with self._disk_spool_lock:
                        self._disk_spool_read_offset = ingress_offset
                        self._disk_queue_count -= 1
                    self._retire_bounded_ingress()
                raw_persist_time = str(
                    getattr(self._writer, "last_raw_persist_time", "")
                    or datetime.now().astimezone().isoformat(timespec="milliseconds")
                )
                self._written_count += 1
                self._last_write_time = envelope.receive_time
                self._raw_file_size = self._raw_file_size_for(file_id)
                persisted = _PersistedEnvelope(
                    envelope,
                    record,
                    file_id,
                    line_number,
                    raw_persist_time,
                )
                with self._disk_spool_lock:
                    if self._projection_defer_reason:
                        self._defer_projection(persisted, self._projection_defer_reason)
                        continue
                    if not self._parser_spool_count:
                        try:
                            self._parser_queue.put_nowait(persisted)
                            continue
                        except queue.Full:
                            pass
                    self._spool_persisted(persisted)
            except Exception as exc:
                self._last_error = f"{exc.__class__.__name__}: {exc}"
                self._forget_pending(envelope)
                if ingress_offset:
                    with self._disk_spool_lock:
                        self._block_bounded_ingress("SYSLOG_INGRESS_RAW_RECEIPT_UNCONFIRMED")
                    return
            finally:
                if from_memory:
                    try:
                        self._queue.task_done()
                    except ValueError:
                        pass

    def _raw_file_size_for(self, file_id: str) -> int:
        writer = self._writer
        if writer is None:
            return 0
        for current in writer._files.values():
            if current.file_id == file_id:
                try:
                    return current.path.stat().st_size
                except OSError:
                    return 0
        return 0

    def _defer_projection(self, persisted: _PersistedEnvelope, reason: str) -> None:
        # Raw was already written. The contiguous parser checkpoint must not
        # jump across this receipt; later records in this run also stay Raw-only.
        self._projection_defer_reason = reason
        self._projection_deferred += 1
        self._forget_pending(persisted.envelope)

    def _spool_persisted(self, persisted: _PersistedEnvelope) -> None:
        path = self._parser_spool_path
        if path is None:
            self._last_error = "parser spool is unavailable after raw write"
            self._parser_spool_failed_count += 1
            self._defer_projection(persisted, "SYSLOG_PARSER_SPOOL_WRITE_FAILED")
            return
        value = {
            "envelope": {
                "source_ip": persisted.envelope.source_ip,
                "source_port": persisted.envelope.source_port,
                "receive_time": persisted.envelope.receive_time,
                "global_receive_sequence": persisted.envelope.global_receive_sequence,
                "source_receive_sequence": persisted.envelope.source_receive_sequence,
                "transport": persisted.envelope.transport,
                "payload": base64.b64encode(persisted.envelope.payload).decode("ascii"),
            },
            "record": persisted.record,
            "raw_file_id": persisted.raw_file_id,
            "raw_line_number": persisted.raw_line_number,
            "raw_persist_time": persisted.raw_persist_time,
        }
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n"
        size = len(encoded.encode("utf-8"))
        try:
            with self._disk_spool_lock:
                handle = self._parser_spool_handle
                if handle is None:
                    raise OSError("parser spool handle is closed")
                if self._parser_spool_count == 0 and self._parser_spool_read_offset:
                    # Only reuse the file when the reader has consumed the
                    # entire prefix. Raw is the recovery authority.
                    handle.flush()
                    handle.seek(0)
                    handle.truncate()
                    self._parser_spool_read_offset = self._parser_spool_bytes = 0
                    self._parser_spool_since_flush = 0
                if self._parser_spool_bytes + size > self._PARSER_SPOOL_MAX_BYTES:
                    self._defer_projection(persisted, "SYSLOG_PARSER_SPOOL_LIMIT")
                    return
                handle.write(encoded)
                self._parser_spool_bytes += size
                self._parser_spool_since_flush += 1
                if self._parser_spool_since_flush >= self._SPOOL_FLUSH_BATCH_SIZE:
                    handle.flush()
                    self._parser_spool_since_flush = 0
                self._parser_spool_count += 1
                self._forget_pending(persisted.envelope)
        except OSError as exc:
            self._parser_spool_failed_count += 1
            self._last_error = f"{exc.__class__.__name__}: {exc}"
            self._defer_projection(persisted, "SYSLOG_PARSER_SPOOL_WRITE_FAILED")

    def _next_parser_spooled(self) -> _PersistedEnvelope | None:
        with self._disk_spool_lock:
            if self._parser_spool_read_failed or not self._parser_spool_count:
                return None
            try:
                path, handle = self._parser_spool_path, self._parser_spool_read_handle
                if path is None or not path.exists() or handle is None:
                    raise OSError("parser spool is unavailable")
                if self._parser_spool_since_flush:
                    writer = self._parser_spool_handle
                    if writer is None:
                        raise OSError("parser spool writer is unavailable")
                    writer.flush()
                    self._parser_spool_since_flush = 0
                handle.seek(self._parser_spool_read_offset)
                line = handle.readline(self._PARSER_SPOOL_RECORD_MAX_CHARS + 1)
                if not line.endswith("\n") or len(line) > self._PARSER_SPOOL_RECORD_MAX_CHARS:
                    raise ValueError("invalid or truncated parser spool record")
                value = json.loads(line)
                env = value["envelope"]
                record = value["record"]
                file_id = value["raw_file_id"]
                line_number = value["raw_line_number"]
                if (not isinstance(env, dict) or not isinstance(record, dict)
                        or not isinstance(file_id, str) or not file_id
                        or type(line_number) is not int or line_number < 1):
                    raise ValueError("invalid parser spool record shape")
                envelope = UdpEnvelope(
                    source_ip=str(env["source_ip"]),
                    source_port=int(env["source_port"]),
                    receive_time=str(env["receive_time"]),
                    global_receive_sequence=int(env["global_receive_sequence"]),
                    source_receive_sequence=int(env["source_receive_sequence"]),
                    payload=base64.b64decode(str(env["payload"]), validate=True),
                    transport=str(env.get("transport") or "UDP"),
                )
                datetime.fromisoformat(envelope.receive_time)
                if envelope.transport not in {"UDP", "TCP"} or (
                    record.get("raw_bytes_base64") != env["payload"]
                    or record.get("receive_time") != envelope.receive_time
                    or record.get("global_receive_sequence") != envelope.global_receive_sequence
                    or record.get("source_receive_sequence") != envelope.source_receive_sequence
                ):
                    raise ValueError("parser spool envelope disagrees with its raw metadata")
                result = _PersistedEnvelope(
                    envelope, record, file_id, line_number, str(value.get("raw_persist_time") or ""),
                )
                next_offset = handle.tell()
            except (KeyError, TypeError, ValueError, OSError, OverflowError, RecursionError) as exc:
                # Do not move the cursor or expose later rows. They are already
                # in Raw; the parser spool is only a disposable scheduling copy.
                self._parser_spool_read_failed = True
                self._parser_spool_failed_count += 1
                self._projection_defer_reason = (
                    "SYSLOG_PARSER_SPOOL_READ_FAILED" if isinstance(exc, OSError)
                    else "SYSLOG_PARSER_SPOOL_CORRUPT"
                )
                self._projection_deferred += self._parser_spool_count
                self._last_error = self._projection_defer_reason
                return None
            self._parser_spool_read_offset = next_offset
            self._parser_spool_count -= 1
            self._track_pending(envelope)
            return result

    def _process_loop(self) -> None:
        while (
            not self._stop.is_set()
            or (self._writer_thread is not None and self._writer_thread.is_alive())
            or not self._parser_queue.empty()
            or self._parser_spool_count
        ):
            if self._projection_backpressured:
                if not self._flush_events():
                    # Do not dequeue any further projection work. The writer
                    # can continue until its existing bounded memory queue and
                    # limited disk copy hand off to Raw-only recovery.
                    time.sleep(self._PROJECTION_RETRY_SECONDS)
                    continue
                self._projection_backpressured = False
            from_memory = True
            try:
                persisted = self._parser_queue.get_nowait()
            except queue.Empty:
                from_memory = False
                persisted = self._next_parser_spooled()
                if self._parser_spool_read_failed:
                    break
            if persisted is None:
                from_memory = True
                try:
                    persisted = self._parser_queue.get(timeout=0.05)
                except queue.Empty:
                    self._flush_if_due()
                    continue
            try:
                self._projection_input_count += 1
                self._projection_input_bytes += len(persisted.envelope.payload)
                self._process(persisted.envelope, persisted)
                self._checkpoint_parsed_record(persisted)
                self._parsed_count += 1
            except Exception as exc:
                self._last_error = f"{exc.__class__.__name__}: {exc}"
                self._report_pipeline_health(
                    run_id=self._run_id,
                    component="syslog_writer",
                    severity="error",
                    code="SYSLOG_PROCESS_FAILED",
                    message=self._last_error,
                )
                self._parse_error_count += 1
            finally:
                self._forget_pending(persisted.envelope)
                if from_memory:
                    self._parser_queue.task_done()
            self._flush_if_due()

    def _drain_remaining(self) -> None:
        while True:
            try:
                persisted = self._parser_queue.get_nowait()
            except queue.Empty:
                break
            try:
                self._process(persisted.envelope, persisted)
                self._checkpoint_parsed_record(persisted)
                self._parsed_count += 1
            finally:
                self._forget_pending(persisted.envelope)
                self._parser_queue.task_done()

    def _checkpoint_parsed_record(self, persisted: _PersistedEnvelope) -> None:
        file_id = persisted.raw_file_id
        line_number = persisted.raw_line_number
        if line_number == self._parsed_through.get(file_id, 0) + 1:
            self._parsed_through[file_id] = line_number
            self._raw_checkpoints[file_id] = line_number

    def _build_raw_record(
        self, envelope: UdpEnvelope
    ) -> tuple[dict[str, Any], datetime]:
        """Build the append-only raw envelope without parser or database work."""

        receive_time = datetime.fromisoformat(envelope.receive_time)
        # Only consult the already loaded source-IP inventory for stream routing.
        # Full parsing and AP enrichment happen in the parser worker.
        raw_text = envelope.payload.decode("utf-8", errors="replace").strip("\x00\r\n")
        hostname = _extract_hostname(raw_text)
        # Inventory lookup is in-memory only and keeps the receiver free of
        # parser/AP/database work while preserving the legacy raw identity
        # contract for uniquely verified source/hostname pairs.
        endpoint, identity_status = self._resolve_identity(
            envelope.source_ip, hostname
        )
        facility, severity = _extract_facility_severity(raw_text)
        record = {
            "source_ip": envelope.source_ip,
            "source_port": envelope.source_port,
            "hostname": hostname,
            "system_name": hostname,
            "facility": facility,
            "severity": severity,
            "raw_bytes_base64": base64.b64encode(envelope.payload).decode("ascii"),
            "raw_text": raw_text,
            "receive_time": envelope.receive_time,
            "transport": envelope.transport,
            "global_receive_sequence": envelope.global_receive_sequence,
            "source_receive_sequence": envelope.source_receive_sequence,
            "device_time": "",
            "device_id": (endpoint or {}).get("device_id"),
            "device_uuid": str((endpoint or {}).get("device_uuid") or ""),
            "mr_name": str((endpoint or {}).get("device_name") or ""),
            "train_id": str((endpoint or {}).get("train_id") or ""),
            "train_no": str((endpoint or {}).get("train_no") or ""),
            "mr_role": str((endpoint or {}).get("mr_role") or ""),
            "site_id": self.site_id,
            "parse_status": "PENDING",
            "identity_status": identity_status,
            "event_type": "",
            "event_family": "",
        }
        return record, receive_time

    def _process(
        self,
        envelope: UdpEnvelope,
        persisted: _PersistedEnvelope | None = None,
    ) -> None:
        receive_time = datetime.fromisoformat(envelope.receive_time)
        raw_text = envelope.payload.decode("utf-8", errors="replace").strip("\x00\r\n")
        hostname = _extract_hostname(raw_text)
        facility, severity = _extract_facility_severity(raw_text)
        endpoint, identity_status = self._resolve_identity(envelope.source_ip, hostname)
        if persisted is None:
            if identity_status == "UNIDENTIFIED":
                self._unidentified_count += 1
            if identity_status == "IDENTITY_CONFLICT":
                self._identity_conflict_count += 1
        parsed = self.parser.parse(raw_text, receive_time=receive_time)
        if parsed is not None:
            parsed = self._ap_resolver.enrich_parsed(parsed)
            if (
                str(parsed.get("event_family") or "") == "CFGMAN"
                and endpoint
                and str(parsed.get("cfg_command_source") or "").casefold()
                != "snmp"
            ):
                expected = self.repository.expected_config_change_at(
                    device_uuid=str(endpoint.get("device_uuid") or ""),
                    event_time=envelope.receive_time,
                )
                parsed["expected_internal_change"] = expected
                details = dict(parsed.get("details") or {})
                details["expected_internal_change"] = expected
                parsed["details"] = details
        parse_complete_time = datetime.now().astimezone().isoformat(timespec="milliseconds")
        quality, clock_offset_ms = self._quality(
            endpoint,
            identity_status,
            raw_text,
            parsed,
            receive_time,
        )
        parsed_details = dict((parsed or {}).get("details") or {})
        reason_code = str(
            parsed_details.get("reason_code")
            or parsed_details.get("switch_reason_code")
            or ""
        )
        record = {
            "source_ip": envelope.source_ip,
            "source_port": envelope.source_port,
            "hostname": hostname,
            "system_name": hostname,
            "facility": facility,
            "severity": severity,
            "raw_bytes_base64": base64.b64encode(envelope.payload).decode("ascii"),
            "raw_text": raw_text,
            "receive_time": envelope.receive_time,
            "global_receive_sequence": envelope.global_receive_sequence,
            "source_receive_sequence": envelope.source_receive_sequence,
            "device_time": str((parsed or {}).get("device_time") or ""),
            "device_id": (endpoint or {}).get("device_id"),
            "device_uuid": str((endpoint or {}).get("device_uuid") or ""),
            "mr_name": str((endpoint or {}).get("device_name") or ""),
            "train_id": str((endpoint or {}).get("train_id") or ""),
            "train_no": str((endpoint or {}).get("train_no") or ""),
            "mr_role": str((endpoint or {}).get("mr_role") or ""),
            "site_id": self.site_id,
            "parse_status": "PARSED" if parsed else "IGNORED",
            "data_quality": quality,
            "identity_status": identity_status,
            "clock_offset_ms": clock_offset_ms,
            "event_type": str((parsed or {}).get("event_type") or ""),
            "event_family": str((parsed or {}).get("event_family") or ""),
            "interface_name": str(
                (parsed or {}).get("interface_name") or ""
            ),
            "interface_type": str(
                (parsed or {}).get("interface_type") or ""
            ),
            "physical_state": str(
                (parsed or {}).get("physical_state") or ""
            ),
            "cfg_event_index": str(
                (parsed or {}).get("cfg_event_index") or ""
            ),
            "cfg_command_source": str(
                (parsed or {}).get("cfg_command_source") or ""
            ),
            "cfg_source": str((parsed or {}).get("cfg_source") or ""),
            "cfg_destination": str(
                (parsed or {}).get("cfg_destination") or ""
            ),
            "expected_internal_change": bool(
                (parsed or {}).get("expected_internal_change")
            ),
            "peer_name": str((parsed or {}).get("peer_name") or ""),
            "peer_mac": str((parsed or {}).get("peer_mac") or ""),
            "previous_peer_name": str(
                (parsed or {}).get("previous_peer_name") or ""
            ),
            "previous_peer_mac": str(
                (parsed or {}).get("previous_peer_mac") or ""
            ),
            "peer_radio_mac": str(
                parsed_details.get("peer_radio_mac")
                or parsed_details.get("new_peer_radio_mac")
                or ""
            ),
            "previous_peer_radio_mac": str(
                parsed_details.get("previous_peer_radio_mac")
                or parsed_details.get("old_peer_radio_mac")
                or ""
            ),
            "resolved_ap_id": str(parsed_details.get("peer_ap_id") or ""),
            "resolved_ap_name": str(parsed_details.get("peer_ap_name") or ""),
            "previous_resolved_ap_id": str(
                parsed_details.get("previous_peer_ap_id") or ""
            ),
            "previous_resolved_ap_name": str(
                parsed_details.get("previous_peer_ap_name") or ""
            ),
            "station": str((parsed or {}).get("station") or ""),
            "section": str((parsed or {}).get("section") or ""),
            "previous_station": str(
                parsed_details.get("previous_station") or ""
            ),
            "previous_section": str(
                parsed_details.get("previous_section") or ""
            ),
            "rssi": parsed_details.get("rssi")
            if parsed_details.get("rssi") is not None
            else parsed_details.get("new_rssi"),
            "previous_rssi": parsed_details.get("old_rssi"),
            "reason_code": reason_code,
            "reason_text": str(parsed_details.get("reason_raw") or ""),
            "resolution_status": str(
                parsed_details.get("resolution_status") or ""
            ),
            "parsed_details": parsed_details,
        }
        raw_persist_time = persisted.raw_persist_time if persisted is not None else ""
        if persisted is None:
            if self._writer is None:
                return
            file_id, line_number = self._writer.write(record, receive_time)
            raw_persist_time = str(
                getattr(self._writer, "last_raw_persist_time", "")
                or datetime.now().astimezone().isoformat(timespec="milliseconds")
            )
            self._written_count += 1
            self._last_write_time = envelope.receive_time
            self._raw_file_size = self._raw_file_size_for(file_id)
        else:
            record = persisted.record
            file_id = persisted.raw_file_id
            line_number = persisted.raw_line_number
        if parsed is None:
            self._parse_ignored_count += 1
            return
        self._parse_success_count += 1
        use_device_time = quality not in {"CLOCK_OFFSET", "CLOCK_JUMP"} and bool(
            parsed.get("device_time")
        )
        event = {
            **parsed,
            "run_id": self._run_id,
            "device_uuid": record["device_uuid"],
            "device_id": record["device_id"],
            "train_id": record["train_id"],
            "mr_role": record["mr_role"],
            "receive_time": envelope.receive_time,
            "source_ip": envelope.source_ip,
            "hostname": hostname,
            "data_quality": quality,
            "receive_delay_ms": clock_offset_ms,
            "clock_offset_ms": clock_offset_ms,
            "raw_file_id": file_id,
            "raw_line_number": line_number,
            "event_time": str(
                parsed.get("device_time") if use_device_time else envelope.receive_time
            ),
            "event_time_source": (
                "DEVICE_TIME" if use_device_time else "RECEIVE_TIME"
            ),
            "event_time_precision": (
                "DEVICE_TIMESTAMP" if use_device_time else "RECEIVE_TIME_ONLY"
            ),
            "details": {
                **dict(parsed.get("details") or {}),
                "facility": facility,
                "severity": severity,
                "identity_status": identity_status,
                "source_identity_status": identity_status,
                "global_receive_sequence": envelope.global_receive_sequence,
                "source_receive_sequence": envelope.source_receive_sequence,
                "event_time": str(
                    parsed.get("device_time") if use_device_time else envelope.receive_time
                ),
                "receive_time": envelope.receive_time,
                "raw_persist_time": raw_persist_time,
                "parse_complete_time": parse_complete_time,
                "position_commit_time": "",
                "event_time_precision": (
                    "DEVICE_TIMESTAMP" if use_device_time else "RECEIVE_TIME_ONLY"
                ),
                "time_precision_limited": not use_device_time,
            },
        }
        event.update(
            {
                "station": str(parsed.get("station") or ""),
                "section": str(parsed.get("section") or ""),
            }
        )
        event["position_dedup_key"] = self._position_dedup_key(
            event, raw_text=raw_text
        )
        event_family = str(parsed.get("event_family") or "")
        position_result = None
        if event_family == "WMESH" and record["device_uuid"]:
            position_result = self._apply_position_snapshot(
                event, raw_persist_time, parse_complete_time, self._position_batch,
            )
            event["dedup_key"] = f"position:{event['position_dedup_key']}"
            event["details"].update(
                {
                    "position_dedup_key": event["position_dedup_key"],
                    "position_result": position_result.reason,
                    "position_state_changed": position_result.position_changed,
                    "position_duplicate": position_result.duplicate,
                    "position_out_of_order": position_result.out_of_order,
                }
            )
            if position_result.position_changed:
                self._position_update_count += 1
            if position_result.duplicate:
                self._position_duplicate_count += 1
            if position_result.out_of_order:
                self._position_out_of_order_count += 1
        if (
            event_family in {"IFNET", "CFGMAN"}
            and record["device_uuid"]
        ):
            event["dedup_key"] = control_event_dedup_key(
                device_uuid=record["device_uuid"],
                event_type=str(parsed.get("event_type") or ""),
                device_time=str(parsed.get("device_time") or ""),
                raw_text=raw_text,
                interface_name=str(parsed.get("interface_name") or ""),
                physical_state=str(parsed.get("physical_state") or ""),
                cfg_event_index=str(parsed.get("cfg_event_index") or ""),
                cfg_command_source=str(
                    parsed.get("cfg_command_source") or ""
                ),
            )
            self.radio_control.process(event)
        else:
            self._event_batch.append(event)
            self._timeline_batch.append(
                {
                    "run_id": self._run_id,
                    "ts": event["event_time"],
                    "event_type": str(parsed["event_type"]).casefold(),
                    "severity": "warning" if quality != "COMPLETE" else "info",
                    "train_id": record["train_id"],
                    "mr_id": record["device_uuid"],
                    "title": _event_title(str(parsed["event_type"])),
                    "message": _event_message(parsed),
                    "dedup_key": f"raw-syslog:{file_id}:{line_number}",
                    "details": {
                        "data_quality": quality,
                        "identity_status": identity_status,
                        "train_no": record["train_no"],
                        "mr_name": record["mr_name"],
                        "mr_position_code": record["mr_role"],
                        "raw_file_id": file_id,
                        "global_receive_sequence": envelope.global_receive_sequence,
                        "source_receive_sequence": envelope.source_receive_sequence,
                        "clock_offset_ms": clock_offset_ms,
                        **dict(parsed.get("details") or {}),
                        "device_time": str(parsed.get("device_time") or ""),
                        "received_at": envelope.receive_time,
                        "event_time_source": event["event_time_source"],
                        "event_time_precision": event["event_time_precision"],
                        "raw_persist_time": raw_persist_time,
                        "parse_complete_time": parse_complete_time,
                        "position_commit_time": "",
                        "position_result": (
                            position_result.reason if position_result is not None else ""
                        ),
                        "position_state_changed": (
                            position_result.position_changed if position_result is not None else False
                        ),
                        "position_duplicate": (
                            position_result.duplicate if position_result is not None else False
                        ),
                        "position_out_of_order": (
                            position_result.out_of_order if position_result is not None else False
                        ),
                    },
                }
            )
        if record["device_uuid"] and identity_status == "VERIFIED":
            self.repository.touch_boot_syslog(
                record["device_uuid"],
                envelope.receive_time,
                source_ip=envelope.source_ip,
                hostname=hostname,
                identity_verified=True,
            )
        self._db_saved_count += 1 if parsed is not None else 0

    @staticmethod
    def _position_dedup_key(event: Mapping[str, Any], *, raw_text: str) -> str:
        details = event.get("details")
        details = details if isinstance(details, Mapping) else {}
        source = str(event.get("event_time_source") or "")
        payload = {
            "device_uuid": str(event.get("device_uuid") or ""),
            "event_type": str(event.get("event_type") or "").upper(),
            "event_time": str(event.get("event_time") or "") if source == "DEVICE_TIME" else "",
            "peer_ap_id": str(details.get("peer_ap_id") or ""),
            "peer_ap_mac": str(details.get("peer_ap_mac") or ""),
            "previous_peer_ap_id": str(details.get("previous_peer_ap_id") or ""),
            "previous_peer_ap_mac": str(details.get("previous_peer_ap_mac") or ""),
            "raw_text": raw_text if source != "DEVICE_TIME" else "",
        }
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

    def _resolve_identity(
        self, source_ip: str, hostname: str
    ) -> tuple[dict[str, Any] | None, str]:
        ip_index, host_index = self._inventory_identity_indexes
        by_ip = ip_index.get(source_ip, [])
        by_host = host_index.get(hostname.casefold(), []) if hostname else []
        ip_by_uuid = {str(item.get("device_uuid") or ""): item for item in by_ip}
        host_by_uuid = {str(item.get("device_uuid") or ""): item for item in by_host}
        if ip_by_uuid and host_by_uuid:
            overlap = set(ip_by_uuid) & set(host_by_uuid)
            if len(overlap) == 1:
                return ip_by_uuid[overlap.pop()], "VERIFIED"
            return None, "IDENTITY_CONFLICT"
        if len(host_by_uuid) == 1:
            return next(iter(host_by_uuid.values())), "UNCONFIRMED_HOSTNAME"
        if len(ip_by_uuid) == 1:
            return next(iter(ip_by_uuid.values())), "UNCONFIRMED_SOURCE_IP"
        return None, "UNIDENTIFIED"

    def _quality(
        self,
        endpoint: dict[str, Any] | None,
        identity_status: str,
        raw_text: str,
        parsed: dict[str, Any] | None,
        receive_time: datetime,
    ) -> tuple[str, float | None]:
        if identity_status == "IDENTITY_CONFLICT":
            return "IDENTITY_CONFLICT", None
        if endpoint is None:
            return "UNIDENTIFIED_SOURCE", None
        device_uuid = str(endpoint.get("device_uuid") or f"{identity_status}:{endpoint.get('management_ip') or ''}")
        line_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        if self._last_line_hash.get(device_uuid) == line_hash:
            return "DUPLICATE", None
        self._last_line_hash[device_uuid] = line_hash
        current = _datetime_or_none(str((parsed or {}).get("device_time") or ""))
        if current is not None:
            offset_ms = (receive_time - current).total_seconds() * 1000
            previous_offset = self._last_clock_offset_ms.get(device_uuid)
            self._last_clock_offset_ms[device_uuid] = offset_ms
            if previous_offset is not None and abs(offset_ms - previous_offset) >= 60_000:
                return "CLOCK_JUMP", offset_ms
            if abs(offset_ms) >= 5_000:
                return "CLOCK_OFFSET", offset_ms
            return "COMPLETE", offset_ms
        return "COMPLETE", None

    def _report_pipeline_health(self, **values: Any) -> None:
        try:
            self.repository.add_health_event(**values)
        except Exception as exc:
            # A secondary health write must not kill the parser during a
            # temporarily unavailable projection database.
            self._last_error = f"{exc.__class__.__name__}: {exc}"

    def _flush_if_due(self) -> None:
        self._refresh_spool_guard()
        if self._raw_write_failed_count > self._reported_raw_write_failed_count:
            self._report_pipeline_health(
                run_id=self._run_id,
                component="syslog_raw_writer",
                severity="error",
                code="SYSLOG_RAW_WRITE_FAILED",
                message="Syslog 原始日志写入失败，接收数据不完整",
                details={
                    "failed_total": self._raw_write_failed_count,
                    "error": self._raw_write_error,
                },
            )
            self._reported_raw_write_failed_count = self._raw_write_failed_count
        queue_length = self._queue.qsize()
        queue_capacity = self._queue.maxsize
        pressure = queue_length / queue_capacity if queue_capacity else 0.0
        if pressure >= 0.8 and not self._reported_pressure:
            self._reported_pressure = True
            self._report_pipeline_health(
                run_id=self._run_id,
                component="udp_receiver",
                severity="warning",
                code="SYSLOG_QUEUE_PRESSURE",
                message="Syslog 接收队列接近容量上限",
                details={"queue_length": queue_length, "queue_capacity": queue_capacity},
            )
        elif pressure < 0.5:
            self._reported_pressure = False
        parser_length = self._parser_queue.qsize() + max(0, int(self._parser_spool_count))
        parser_capacity = self._parser_queue.maxsize
        parser_pressure = parser_length / parser_capacity if parser_capacity else 0.0
        oldest_wait = self._oldest_pending_wait_seconds()
        if parser_pressure >= 0.8 and not self._reported_parser_pressure:
            self._reported_parser_pressure = True
            self._report_pipeline_health(
                run_id=self._run_id,
                component="syslog_parser",
                severity="warning",
                code="SYSLOG_PARSER_QUEUE_PRESSURE",
                message="Syslog Parser 队列接近容量上限",
                details={
                    "queue_length": parser_length,
                    "queue_capacity": parser_capacity,
                    "oldest_wait_seconds": round(oldest_wait, 3),
                },
            )
        elif parser_pressure < 0.5:
            self._reported_parser_pressure = False
        if oldest_wait >= 30.0 and not self._reported_backlog_warning:
            self._reported_backlog_warning = True
            self._report_pipeline_health(
                run_id=self._run_id,
                component="syslog_pipeline",
                severity="warning",
                code="SYSLOG_BACKLOG_WAITING",
                message="Syslog 最老未处理日志等待时间已超过 30 秒",
                details={
                    "oldest_wait_seconds": round(oldest_wait, 3),
                    "raw_writer_queue_length": queue_length,
                    "parser_queue_length": parser_length,
                },
            )
        elif oldest_wait < 15.0:
            self._reported_backlog_warning = False
        if self._dropped_count > self._reported_dropped_count:
            added = self._dropped_count - self._reported_dropped_count
            self._reported_dropped_count = self._dropped_count
            if self._ingress_spool_limit:
                # The opted-in transport-neutral reason totals stay in Health and
                # the stop receipt. Persist the first-loss witness, not per-frame rows.
                if self._reported_dropped_count == added:
                    self._report_pipeline_health(
                        run_id=self._run_id,
                        component="syslog_spool",
                        severity="error",
                        code="SYSLOG_INGRESS_GAP",
                        message="Syslog 入口出现接收缺口，本轮不能完整归档",
                        details=self._ingress_spool_metrics(),
                    )
            else:
                self._report_legacy_dropped(added)
        self._flush_projection_if_due()

    def _report_legacy_dropped(self, added: int) -> None:
        self._report_pipeline_health(
            run_id=self._run_id,
            component="udp_receiver",
            severity="warning",
            code="UDP_QUEUE_OVERFLOW",
            message=f"UDP 有界队列已丢弃 {added} 条报文",
            details={
                "dropped_total": self._dropped_count,
                "queue_capacity": self._queue.maxsize,
            },
        )
        self._report_pipeline_health(
            run_id=self._run_id,
            component="udp_receiver",
            severity="warning",
            code="SYSLOG_DROPPED",
            message=f"Syslog 队列已丢弃 {added} 条报文",
            details={
                "dropped_total": self._dropped_count,
                "queue_capacity": self._queue.maxsize,
            },
        )
        self._timeline_batch.append(
            {
                "run_id": self._run_id,
                "event_type": "udp_queue_overflow",
                "severity": "warning",
                "title": "UDP 接收队列溢出",
                "message": f"新增丢弃 {added} 条，累计 {self._dropped_count} 条",
            }
        )
    def _flush_projection_if_due(self) -> None:
        projection_pending = bool(
            self._event_batch
            or self._timeline_batch
            or self._raw_checkpoints
            or self._position_batch
        )
        full = (
            max(len(self._event_batch), len(self._timeline_batch), self._projection_input_count) >= self._event_batch_size
            or self._projection_input_bytes >= self._PROJECTION_INPUT_BYTES
        )
        if full or (projection_pending and time.monotonic() - self._last_batch_at >= self._event_batch_interval):
            if not self._flush_events() and full:
                self._projection_backpressured = True

    def _flush_events(self) -> bool:
        if (
            not self._event_batch
            and not self._timeline_batch
            and not self._position_batch
            and not self._raw_checkpoints
        ):
            self._projection_input_count = self._projection_input_bytes = 0
            return True
        started = time.perf_counter()
        events = list(self._event_batch)
        timeline = list(self._timeline_batch)
        position_states = {
            device_uuid: dict(state)
            for device_uuid, state in self._position_batch.items()
        }
        checkpoints = dict(self._raw_checkpoints)
        self._projection_started_count += 1
        position_commit_time = datetime.now().astimezone().isoformat(timespec="milliseconds")
        pending_position_latencies: list[float] = []
        pending_receive_to_raw: list[float] = []
        pending_raw_to_parse: list[float] = []
        pending_parse_to_commit: list[float] = []
        for event in events:
            details = dict(event.get("details") or {})
            receive_to_raw = _stage_duration_ms(
                details.get("receive_time"), details.get("raw_persist_time")
            )
            raw_to_parse = _stage_duration_ms(
                details.get("raw_persist_time"), details.get("parse_complete_time")
            )
            if receive_to_raw is not None:
                pending_receive_to_raw.append(receive_to_raw)
            if raw_to_parse is not None:
                pending_raw_to_parse.append(raw_to_parse)
            if details.get("position_result"):
                details["position_commit_time"] = position_commit_time
                event_time = event.get("event_time")
                event_source = str(event.get("event_time_source") or "")
                latency = _position_latency_ms(
                    event_time=event_time,
                    event_source=event_source,
                    receive_time=event.get("receive_time"),
                    committed_at=position_commit_time,
                )
                if latency is not None:
                    details["position_latency_ms"] = latency
                if details.get("position_state_changed") and not (
                    details.get("position_duplicate") or details.get("position_out_of_order")
                ):
                    if latency is not None:
                        pending_position_latencies.append(latency)
                    parse_to_commit = _stage_duration_ms(
                        details.get("parse_complete_time"), position_commit_time
                    )
                    if parse_to_commit is not None:
                        pending_parse_to_commit.append(parse_to_commit)
            event["details"] = details
        event_details_by_record = {}
        for event in events:
            key = (str(event.get("raw_file_id") or ""), event.get("raw_line_number"))
            event_details_by_record.setdefault(key, event["details"])
        for item in timeline:
            details = dict(item.get("details") or {})
            raw_file_id = str(details.get("raw_file_id") or "")
            if not raw_file_id:
                continue
            event_details = event_details_by_record.get((raw_file_id, details.get("raw_line_number")))
            if event_details is not None:
                details.update(
                    {
                        key: event_details[key]
                        for key in ("raw_persist_time", "parse_complete_time", "position_commit_time", "position_latency_ms")
                        if key in event_details
                    }
                )
                item["details"] = details
        for device_uuid, state in position_states.items():
            event_source = str(state.get("last_event_time_source") or "")
            latency = _position_latency_ms(
                event_time=state.get("last_event_time"),
                event_source=event_source,
                receive_time=state.get("last_receive_time"),
                committed_at=position_commit_time,
            )
            state["last_position_commit_time"] = position_commit_time
            state["last_position_latency_ms"] = latency
        try:
            if self._writer is not None and self._writer.open_file_count:
                self._writer.flush_through(checkpoints)
            if self._writer is not None and checkpoints:
                self._projection_wait_raw_count += 1
                if not self._writer.wait_registered(checkpoints, timeout=1.0):
                    self._projection_checkpoint_blocked_count += 1
                    self._projection_index_state = "RAW_REGISTRATION_PENDING"
                    self._projection_error = (
                        self._writer.metadata_error_for(checkpoints)
                        or "raw file registration pending"
                    )
                    return False
            self._publish_projection_batch(
                events,
                timeline,
                position_states,
                raw_checkpoints=checkpoints,
                complete_closed_files=True,
            )
        except Exception as exc:
            self._projection_failed_count += 1
            error_code = getattr(exc, "sqlite_errorcode", None)
            self._projection_index_state = (
                "CORRUPT" if isinstance(error_code, int)
                and error_code & 0xFF in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}
                else "WRITE_BLOCKED"
            )
            name = exc.__class__.__name__
            self._projection_failure_types[name] = self._projection_failure_types.get(name, 0) + 1
            if isinstance(exc, ValueError) and str(exc) == "ground unattended raw file not found":
                self._raw_file_missing_count += 1
            self._projection_error = f"{exc.__class__.__name__}: {exc}"
            return False
        self._projection_completed_count += 1
        self._projection_index_state = "READY"
        self._projection_input_count = self._projection_input_bytes = 0
        self._projection_checkpoint_advanced_count += len(checkpoints)
        self._projection_error = ""
        del self._event_batch[: len(events)]
        del self._timeline_batch[: len(timeline)]
        self._position_batch.clear()
        for file_id, line_number in checkpoints.items():
            if self._raw_checkpoints.get(file_id, 0) <= line_number:
                self._raw_checkpoints.pop(file_id, None)
        self._batch_duration_ms = (time.perf_counter() - started) * 1000
        self._projection_duration_samples.append(self._batch_duration_ms)
        self._last_batch_at = time.monotonic()
        self._position_latency_samples.extend(pending_position_latencies)
        self._stage_receive_to_raw_samples.extend(pending_receive_to_raw)
        self._stage_raw_to_parse_samples.extend(pending_raw_to_parse)
        self._stage_parse_to_commit_samples.extend(pending_parse_to_commit)
        return True

    def _apply_position_snapshot(
        self,
        event: Mapping[str, Any],
        raw_persist_time: str,
        parse_complete_time: str,
        snapshots: dict[str, dict[str, Any]] | None,
    ) -> PositionApplyResult:
        # Capture the revision under the same lock as the state transition;
        # apply order, not device time or SQLite arrival order, orders snapshots.
        with self._position_publication_lock:
            result = self._position_engine.apply(
                event, raw_persist_time=raw_persist_time, parse_complete_time=parse_complete_time,
            )
            if not result.ignored:
                device_uuid = str(event["device_uuid"])
                self._position_revision += 1
                self._position_latest_revisions[device_uuid] = self._position_revision
                if snapshots is not None:
                    snapshots[device_uuid] = {
                        **result.state, "_position_revision": self._position_revision,
                    }
        return result

    def _publish_projection_batch(
        self,
        events: list[dict[str, Any]],
        timeline: list[dict[str, Any]],
        snapshots: dict[str, dict[str, Any]],
        *,
        raw_checkpoints: Mapping[str, int],
        completed_raw_file_ids: Iterable[str] = (),
        complete_closed_files: bool = False,
    ) -> int:
        # The live writer flushes Raw before entering this lock. Recovery
        # likewise reads and verifies Raw outside it. Keep the short SQLite
        # publication and in-memory acknowledgement ordered together.
        with self._position_publication_lock:
            published = {
                device_uuid: state for device_uuid, state in snapshots.items()
                if state["_position_revision"] > self._position_committed_revisions.get(device_uuid, 0)
            }
            inserted = self.repository.commit_wmesh_projection_batch(
                events,
                timeline,
                position_states=(
                    {key: value for key, value in state.items() if key != "_position_revision"}
                    for state in published.values()
                ),
                raw_checkpoints=raw_checkpoints,
                completed_raw_file_ids=completed_raw_file_ids,
                complete_closed_files=complete_closed_files,
            )
            # An obsolete position snapshot must not suppress its history or
            # checkpoints. A failed transaction advances no publication state.
            for device_uuid, state in published.items():
                revision = state["_position_revision"]
                self._position_committed_revisions[device_uuid] = revision
                if revision == self._position_latest_revisions.get(device_uuid):
                    self._position_engine.mark_committed(
                        device_uuid,
                        committed_at=str(state["last_position_commit_time"]),
                        latency_ms=state.get("last_position_latency_ms"),
                    )
            return inserted

    def _commit_recovery_projection_batch(
        self,
        events: list[dict[str, Any]],
        timeline: list[dict[str, Any]],
        position_states: dict[str, dict[str, Any]],
        *,
        raw_checkpoints: Mapping[str, int],
        completed_raw_file_ids: Iterable[str] = (),
    ) -> int:
        commit_time = datetime.now().astimezone().isoformat(timespec="milliseconds")
        for event in events:
            details = dict(event.get("details") or {})
            if details.get("position_result"):
                details["position_commit_time"] = commit_time
                latency = _position_latency_ms(
                    event_time=event.get("event_time"),
                    event_source=str(event.get("event_time_source") or ""),
                    receive_time=event.get("receive_time"),
                    committed_at=commit_time,
                )
                if latency is not None:
                    details["position_latency_ms"] = latency
                event["details"] = details
        for state in position_states.values():
            latency = _position_latency_ms(
                event_time=state.get("last_event_time"),
                event_source=str(state.get("last_event_time_source") or ""),
                receive_time=state.get("last_receive_time"),
                committed_at=commit_time,
            )
            state["last_position_commit_time"] = commit_time
            state["last_position_latency_ms"] = latency
        return self._publish_projection_batch(
            events,
            timeline,
            position_states,
            raw_checkpoints=raw_checkpoints,
            completed_raw_file_ids=completed_raw_file_ids,
        )

    def replay_pending_events(self, *, max_records: int = 5_000) -> dict[str, int]:
        """Boundedly rebuild structured WMESH projections from crash-safe raw files."""

        root = self.repository.db_path.parent.resolve()
        remaining = max(1, int(max_records))
        files_completed = 0
        records_processed = 0
        events_projected = 0
        candidates = [
            row
            for row in self.repository.list_raw_files_for_run(self._run_id)
            if str(row.get("data_type") or "") == "syslog"
            and str(row.get("parse_status") or "").startswith("PENDING_RECOVERY")
        ]
        for row in candidates:
            if remaining <= 0:
                break
            relative_path = str(row.get("relative_path") or "")
            path = _managed_regular_file(root, relative_path)
            compressed = False
            if path is None and row.get("gzip_path"):
                path = _managed_regular_file(root, str(row["gzip_path"]))
                compressed = path is not None
            if path is None:
                self.repository.upsert_raw_file(
                    {**row, "status": "MISSING", "parse_status": "MISSING"}
                )
                continue
            parse_status = str(row.get("parse_status") or "")
            persisted_cursor, persisted_offset = _parse_recovery_cursor(parse_status)
            file_id = str(row.get("file_id") or "")
            event_batch: list[dict[str, Any]] = []
            timeline_batch: list[dict[str, Any]] = []
            position_batch: dict[str, dict[str, Any]] = {}
            file_size = int(row["size_bytes"]) if compressed else path.stat().st_size
            with _open_recovery_source(path, compressed, file_size, str(row.get("sha256") or "")) as (handle, assert_unchanged):
                cursor, last_processed_offset = _seek_recovery_cursor(
                    handle,
                    line_cursor=persisted_cursor,
                    byte_offset=persisted_offset,
                    file_size=file_size,
                )
                last_processed_line = cursor
                while remaining > 0:
                    raw_line = handle.readline()
                    assert_unchanged()
                    if not raw_line:
                        break
                    line_number = last_processed_line + 1
                    remaining -= 1
                    records_processed += 1
                    last_processed_line = line_number
                    last_processed_offset = handle.tell()
                    line = raw_line.decode("utf-8", errors="replace")
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(record, dict):
                        continue
                    projection = self._recovered_projection(
                        record,
                        raw_file_id=str(row.get("file_id") or ""),
                        raw_line_number=line_number,
                        position_snapshots=position_batch,
                    )
                    if projection is None:
                        continue
                    event, timeline = projection
                    event_batch.append(event)
                    timeline_batch.append(timeline)
                    if len(event_batch) >= 100:
                        assert_unchanged()
                        events_projected += (
                            self._commit_recovery_projection_batch(
                                event_batch,
                                timeline_batch,
                                position_batch,
                                raw_checkpoints={file_id: last_processed_line},
                            )
                        )
                        self._persist_recovery_offset(
                            file_id=file_id,
                            line_number=last_processed_line,
                            byte_offset=last_processed_offset,
                        )
                        event_batch, timeline_batch = [], []
                        position_batch = {}
                assert_unchanged()
                completed = last_processed_offset >= file_size
                events_projected += self._commit_recovery_projection_batch(
                    event_batch,
                    timeline_batch,
                    position_batch,
                    raw_checkpoints={file_id: last_processed_line},
                    completed_raw_file_ids=(file_id,) if completed else (),
                )
            if completed:
                files_completed += 1
            else:
                self._persist_recovery_offset(
                    file_id=file_id,
                    line_number=last_processed_line,
                    byte_offset=last_processed_offset,
                )
        return {
            "files_completed": files_completed,
            "records_processed": records_processed,
            "events_projected": events_projected,
            "files_pending": max(0, len(candidates) - files_completed),
        }

    def _persist_recovery_offset(
        self,
        *,
        file_id: str,
        line_number: int,
        byte_offset: int,
    ) -> None:
        row = self.repository.get_raw_file(file_id)
        if row is None:
            raise ValueError("ground unattended raw file not found")
        if not str(row.get("parse_status") or "").startswith("PENDING_RECOVERY"):
            return
        self.repository.upsert_raw_file(
            {
                **row,
                "parse_status": _format_recovery_cursor(
                    line_number=line_number,
                    byte_offset=byte_offset,
                ),
            }
        )

    def _recovered_projection(
        self,
        record: dict[str, Any],
        *,
        raw_file_id: str,
        raw_line_number: int,
        position_snapshots: dict[str, dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        raw_text = str(record.get("raw_text") or "")
        try:
            receive_time = datetime.fromisoformat(str(record.get("receive_time") or ""))
        except (TypeError, ValueError):
            return None
        parsed = self.parser.parse(raw_text, receive_time=receive_time)
        if parsed is None or str(parsed.get("event_family") or "") != "WMESH":
            return None
        parsed = self._ap_resolver.enrich_parsed(parsed)
        details = {
            **dict(parsed.get("details") or {}),
            "facility": str(record.get("facility") or ""),
            "severity": str(record.get("severity") or ""),
            "identity_status": str(record.get("identity_status") or ""),
            "global_receive_sequence": int(
                record.get("global_receive_sequence") or 0
            ),
            "source_receive_sequence": int(
                record.get("source_receive_sequence") or 0
            ),
            "recovered_from_raw": True,
        }
        quality = str(record.get("data_quality") or "COMPLETE")
        use_device_time = quality not in {"CLOCK_OFFSET", "CLOCK_JUMP"} and bool(
            parsed.get("device_time")
        )
        event_time = (
            str(parsed.get("device_time"))
            if use_device_time
            else receive_time.isoformat(timespec="milliseconds")
        )
        event = {
            **parsed,
            "run_id": self._run_id,
            "device_uuid": str(record.get("device_uuid") or ""),
            "device_id": record.get("device_id"),
            "train_id": str(record.get("train_id") or ""),
            "mr_role": str(record.get("mr_role") or ""),
            "receive_time": receive_time.isoformat(timespec="milliseconds"),
            "source_ip": str(record.get("source_ip") or ""),
            "hostname": str(record.get("hostname") or ""),
            "data_quality": quality,
            "receive_delay_ms": record.get("clock_offset_ms"),
            "clock_offset_ms": record.get("clock_offset_ms"),
            "raw_file_id": raw_file_id,
            "raw_line_number": raw_line_number,
            "event_time": event_time,
            "event_time_source": (
                "DEVICE_TIME" if use_device_time else "RECEIVE_TIME"
            ),
            "event_time_precision": (
                "DEVICE_TIMESTAMP" if use_device_time else "RECEIVE_TIME_ONLY"
            ),
            "dedup_key": f"raw-syslog:{raw_file_id}:{raw_line_number}",
            "station": str(parsed.get("station") or ""),
            "section": str(parsed.get("section") or ""),
            "details": details,
        }
        raw_persist_time = str(record.get("raw_persist_time") or "")
        parse_complete_time = datetime.now().astimezone().isoformat(timespec="milliseconds")
        event["position_dedup_key"] = self._position_dedup_key(
            event, raw_text=raw_text
        )
        position_result = None
        if event["device_uuid"]:
            position_result = self._apply_position_snapshot(
                event, raw_persist_time, parse_complete_time, position_snapshots,
            )
            event["dedup_key"] = f"position:{event['position_dedup_key']}"
        event["details"].update(
            {
                "event_time": event_time,
                "receive_time": event["receive_time"],
                "raw_persist_time": raw_persist_time,
                "parse_complete_time": parse_complete_time,
                "position_commit_time": "",
                "event_time_precision": event["event_time_precision"],
                "time_precision_limited": not use_device_time,
            }
        )
        if position_result is not None:
            event["details"].update({
                "position_dedup_key": event["position_dedup_key"],
                "position_result": position_result.reason,
                "position_state_changed": position_result.position_changed,
                "position_duplicate": position_result.duplicate,
                "position_out_of_order": position_result.out_of_order,
            })
        timeline = {
            "run_id": self._run_id,
            "ts": event_time,
            "event_type": str(parsed["event_type"]).casefold(),
            "severity": "warning" if quality != "COMPLETE" else "info",
            "train_id": str(record.get("train_id") or ""),
            "mr_id": str(record.get("device_uuid") or ""),
            "title": _event_title(str(parsed["event_type"])),
            "message": _event_message(parsed),
            "dedup_key": f"raw-syslog:{raw_file_id}:{raw_line_number}",
            "details": {
                "data_quality": quality,
                "identity_status": str(record.get("identity_status") or ""),
                "train_no": str(record.get("train_no") or ""),
                "mr_name": str(record.get("mr_name") or ""),
                "mr_position_code": str(record.get("mr_role") or ""),
                "raw_file_id": raw_file_id,
                "raw_line_number": raw_line_number,
                "recovered_from_raw": True,
                **details,
                "device_time": str(parsed.get("device_time") or ""),
                "received_at": receive_time.isoformat(timespec="milliseconds"),
                "event_time_source": event["event_time_source"],
                "event_time_precision": event["event_time_precision"],
                "raw_persist_time": raw_persist_time,
                "parse_complete_time": parse_complete_time,
                "position_commit_time": "",
                **{
                    key: event["details"][key] for key in (
                        "position_result", "position_state_changed", "position_duplicate", "position_out_of_order",
                    )
                    if key in event["details"]
                },
            },
        }
        return event, timeline


def _parse_device_time(raw_text: str, receive_time: datetime) -> str:
    match = _DEVICE_TIME_RE.search(raw_text)
    if not match:
        return ""
    month = _MONTHS.get(match.group("month").casefold())
    if month is None:
        return ""
    value = datetime(
        int(match.group("year") or receive_time.year),
        month,
        int(match.group("day")),
        int(match.group("hour")),
        int(match.group("minute")),
        int(match.group("second")),
        int((match.group("millisecond") or "0").ljust(3, "0")[:3]) * 1000,
        tzinfo=receive_time.tzinfo,
    )
    return value.isoformat(timespec="milliseconds")


def _extract_hostname(raw_text: str) -> str:
    event_match = (
        _WMESH_EVENT_RE.search(raw_text)
        or _IFNET_EVENT_RE.search(raw_text)
        or _CFGMAN_EVENT_RE.search(raw_text)
    )
    if not event_match:
        return ""
    prefix = raw_text[: event_match.start()]
    time_match = _DEVICE_TIME_RE.search(prefix)
    if time_match:
        prefix = prefix[time_match.end() :]
    prefix = _PRI_RE.sub("", prefix).strip()
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9_.-]*", prefix)
    return tokens[0] if tokens else ""


def _extract_facility_severity(raw_text: str) -> tuple[str, str]:
    explicit = _FACILITY_SEVERITY_RE.search(raw_text)
    if explicit:
        return explicit.group("facility").casefold(), explicit.group("severity").casefold()
    priority = _PRI_RE.search(raw_text)
    if not priority:
        return "", ""
    value = int(priority.group("priority"))
    facilities = (
        "kern", "user", "mail", "daemon", "auth", "syslog", "lpr", "news",
        "uucp", "cron", "authpriv", "ftp", "ntp", "audit", "alert", "clock",
        "local0", "local1", "local2", "local3", "local4", "local5", "local6", "local7",
    )
    severities = ("emerg", "alert", "crit", "err", "warning", "notice", "info", "debug")
    facility_code, severity_code = divmod(value, 8)
    return (
        facilities[facility_code] if 0 <= facility_code < len(facilities) else "",
        severities[severity_code] if 0 <= severity_code < len(severities) else "",
    )


def _parse_active_endpoint(value: str) -> dict[str, Any]:
    candidate = str(value or "").strip()
    if candidate.casefold() == "na_0000-0000-0000(0)":
        return {"radio_mac": "", "peer_mac": "", "rssi": None, "missing": True}
    match = _ACTIVE_LINK_ENDPOINT_RE.fullmatch(candidate)
    if match:
        return {
            "radio_mac": match.group("radio"),
            "peer_mac": match.group("peer"),
            "rssi": int(match.group("rssi")),
            "missing": False,
        }
    single = _ACTIVE_LINK_SINGLE_MAC_ENDPOINT_RE.fullmatch(candidate)
    if single:
        return {
            "radio_mac": "",
            "peer_mac": single.group("peer"),
            "rssi": int(single.group("rssi")),
            "missing": False,
        }
    return {"radio_mac": "", "peer_mac": "", "rssi": None, "missing": False}


def _linkdown_reason_code(reason: str) -> str:
    normalized = " ".join(str(reason or "").casefold().split())
    if "weak rssi" in normalized:
        return "WEAK_RSSI_LOCAL" if "local" in normalized else "WEAK_RSSI"
    if "radio status change" in normalized:
        return "RADIO_STATUS_CHANGE_LOCAL" if "local" in normalized else "RADIO_STATUS_CHANGE"
    return "UNKNOWN"


def _linkdown_reason_label(reason_code: str) -> str:
    return {
        "WEAK_RSSI_LOCAL": "弱信号（本端）",
        "WEAK_RSSI": "弱信号",
        "RADIO_STATUS_CHANGE_LOCAL": "射频状态变化（本端）",
        "RADIO_STATUS_CHANGE": "射频状态变化",
    }.get(reason_code, "未知原因")


def _legacy_link_event(raw_text: str) -> dict[str, Any] | None:
    """Keep historical compact WMESH records parseable when detail fields are absent."""

    match = _LEGACY_PEER_RE.search(raw_text)
    if not match:
        return None
    return {
        "peer_name": match.group("name"),
        "peer_mac": match.group("mac"),
        "previous_peer_name": "",
        "previous_peer_mac": "",
        "details": {"legacy_compact_format": True},
    }


def _datetime_or_none(value: str) -> datetime | None:
    try:
        result = datetime.fromisoformat(value)
        return result if result.tzinfo else result.astimezone()
    except (TypeError, ValueError):
        return None


def _stage_duration_ms(start: object, end: object) -> float | None:
    started = _datetime_or_none(str(start or ""))
    ended = _datetime_or_none(str(end or ""))
    if started is None or ended is None:
        return None
    value = (ended - started).total_seconds() * 1000
    return round(value, 3) if value >= 0 else None


def _position_latency_ms(
    *,
    event_time: object,
    event_source: str,
    receive_time: object,
    committed_at: object,
) -> float | None:
    """Measure position latency without losing samples to device-clock lead.

    A device timestamp can legitimately be ahead of the host clock.  Position
    ordering still uses the device timestamp, but a negative latency is not a
    useful metric; use the host receive time as the measurement fallback.
    """

    if str(event_source or "") == "DEVICE_TIME":
        latency = _stage_duration_ms(event_time, committed_at)
        if latency is not None:
            return latency
    return _stage_duration_ms(receive_time, committed_at)


def _percentile(values: tuple[float, ...], percentile: int) -> float | None:
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    rank = max(0, min(len(ordered) - 1, int((percentile / 100) * len(ordered) + 0.999999) - 1))
    return round(ordered[rank], 3)


def _safe_component(value: str) -> str:
    # Leading underscores are valid internal stream buckets (for example,
    # ``_unidentified``); stripping dots is sufficient to reject traversal.
    result = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip()).strip(".")
    return result[:100] or "unknown"


def _raw_source_component(record: Mapping[str, Any]) -> str:
    """Keep replacement MRs and unresolved sources in separate raw streams."""
    device_uuid = str(record.get("device_uuid") or record.get("mr_id") or "")
    if device_uuid:
        namespace, identity = "mr", device_uuid
    else:
        namespace = "unidentified"
        identity = str(record.get("source_ip") or record.get("target_ip") or "unknown")
    # The hash prevents sanitization, truncation and Windows case-fold collisions.
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    return f"{namespace}_{_safe_component(identity)[:36]}_{digest}"


def _event_title(event_type: str) -> str:
    return {
        "MESH_LINKUP": "WMESH 链路建立",
        "MESH_LINKDOWN": "WMESH 链路断开",
        "MESH_ACTIVELINK_SWITCH": "WMESH 主链路切换",
        "IFNET_PHY_UPDOWN": "接口物理状态变化",
        "CFGMAN_CFGCHANGED": "设备配置发生变化",
    }.get(event_type, event_type)


def _event_message(parsed: dict[str, Any]) -> str:
    event_type = str(parsed.get("event_type") or "")
    details = dict(parsed.get("details") or {})
    current = str(parsed.get("peer_name") or parsed.get("peer_mac") or "")
    previous = str(
        parsed.get("previous_peer_name")
        or parsed.get("previous_peer_mac")
        or ""
    )
    if event_type == "MESH_ACTIVELINK_SWITCH":
        if details.get("old_active_link_missing"):
            previous = "无主链路"
        return f"{previous or '未知 AP'} → {current or '未知 AP'}"
    if event_type == "MESH_LINKDOWN" and details.get("reason_raw"):
        reason = details.get("reason_label") or details["reason_raw"]
        return f"{current or '未知 AP'}；原因：{reason}"
    if event_type == "IFNET_PHY_UPDOWN":
        return (
            f"{details.get('interface_name') or details.get('interface') or '未知接口'} "
            f"changed to {str(details.get('physical_state') or '').casefold()}"
        ).strip()
    if event_type == "CFGMAN_CFGCHANGED":
        return _cfgman_message(details)
    return current


def _cfgman_message(details: dict[str, Any]) -> str:
    index = str(details.get("cfg_event_index") or "")
    source = str(details.get("cfg_source") or "")
    destination = str(details.get("cfg_destination") or "")
    parts = [f"EventIndex {index}" if index else "配置发生变化"]
    if source or destination:
        parts.append(f"{source or '未知'} → {destination or '未知'}")
    return " · ".join(parts)


def _udp_port_is_available(host: str, port: int) -> bool:
    if not host or port <= 0:
        return True
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind((host, port))
    except OSError:
        return False
    finally:
        probe.close()
    return True


def recover_raw_files(
    *,
    active_dir: Path,
    repository: GroundUnattendedRepository,
    run_id: str,
) -> int:
    """重启时封闭旧 OPEN 文件，并为同一运行日未登记的 NDJSON 补索引。"""

    root = repository.db_path.parent.resolve()
    active = Path(active_dir).resolve()
    relative_active = active.relative_to(root).as_posix()
    known = {
        str(row.get("relative_path") or ""): row
        for row in repository.list_raw_files_for_run(run_id)
    }
    recovered = 0
    now = datetime.now().astimezone().isoformat(timespec="milliseconds")
    for relative, row in known.items():
        if row.get("run_id") != run_id or row.get("status") != "OPEN":
            continue
        path = _managed_regular_file(root, relative)
        valid = path is not None
        record_count = (
            _line_count(path) if path else int(row.get("record_count") or 0)
        )
        parse_status = (
            _pending_recovery_parse_status(
                row.get("parse_status"),
                record_count=record_count,
            )
            if valid
            else "MISSING"
        )
        repository.upsert_raw_file(
            {
                **row,
                "end_time": now,
                "record_count": record_count,
                "size_bytes": path.stat().st_size if path else 0,
                "sha256": _sha256(path) if path else "",
                "status": "RECOVERED" if valid else "MISSING",
                "parse_status": parse_status,
            }
        )
        recovered += 1
    other_runs = {
        path for _, path in repository.registered_run_raw_paths_under(run_id, relative_active, foreign=True)
    }
    for path in active.rglob("*.ndjson") if active.is_dir() else ():
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(root).as_posix()
        if "_spool" in path.parts:
            continue
        if relative in known or relative in other_runs:
            continue
        first = _first_json_line(path)
        active_relative = path.relative_to(active)
        data_type = "ping" if active_relative.parts[0] == "fleet_ping" else "syslog"
        inserted = repository.insert_unregistered_raw_file(
            {
                "file_id": f"raw_{hashlib.sha256(relative.encode('utf-8')).hexdigest()[:32]}",
                "run_id": run_id,
                "train_id": str(first.get("train_id") or ""),
                "device_id": first.get("device_id"),
                "device_uuid": str(first.get("device_uuid") or first.get("mr_id") or ""),
                "mr_role": str(first.get("mr_role") or first.get("mr_position_code") or ""),
                "data_type": data_type,
                "relative_path": relative,
                "start_time": str(first.get("receive_time") or first.get("ts") or ""),
                "end_time": now,
                "record_count": _line_count(path),
                "size_bytes": path.stat().st_size,
                "sha256": _sha256(path),
                "status": "RECOVERED",
                "archive_status": "PENDING",
                "parse_status": "PENDING_RECOVERY",
            }
        )
        if inserted:
            recovered += 1
    return recovered


def _pending_recovery_parse_status(value: object, *, record_count: int) -> str:
    parse_status = str(value or "")
    if not parse_status.startswith("STREAMING@"):
        return "PENDING_RECOVERY"
    cursor, _byte_offset = _parse_recovery_cursor(parse_status)
    if not parse_status.partition("@")[2].partition(":")[0].isdigit():
        return "PENDING_RECOVERY"
    return f"PENDING_RECOVERY@{min(cursor, max(0, int(record_count)))}"


def _parse_recovery_cursor(value: object) -> tuple[int, int | None]:
    payload = str(value or "").partition("@")[2]
    line_text, separator, offset_text = payload.partition(":")
    try:
        line_number = max(0, int(line_text or 0))
    except ValueError:
        return 0, None
    if not separator:
        return line_number, None
    try:
        return line_number, max(0, int(offset_text))
    except ValueError:
        return line_number, None


def _format_recovery_cursor(*, line_number: int, byte_offset: int) -> str:
    return (
        f"PENDING_RECOVERY@{max(0, int(line_number))}:"
        f"{max(0, int(byte_offset))}"
    )


def _seek_recovery_cursor(
    handle: Any,
    *,
    line_cursor: int,
    byte_offset: int | None,
    file_size: int,
) -> tuple[int, int]:
    if byte_offset is not None and 0 <= byte_offset <= file_size:
        boundary_valid = byte_offset == 0
        if byte_offset > 0:
            handle.seek(byte_offset - 1)
            boundary_valid = handle.read(1) == b"\n"
        if boundary_valid:
            handle.seek(byte_offset)
            return max(0, int(line_cursor)), byte_offset
    handle.seek(0)
    actual_line = 0
    while actual_line < max(0, int(line_cursor)):
        if not handle.readline():
            break
        actual_line += 1
    return actual_line, handle.tell()


def _line_count(path: Path) -> int:
    with path.open("rb") as handle:
        return sum(1 for _ in handle)


def _first_json_line(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.loads(handle.readline())
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _managed_regular_file(root: Path, relative_path: str) -> Path | None:
    relative = Path(relative_path)
    if relative.is_absolute() or any(part == ".." for part in relative.parts):
        return None
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink() or _is_junction(current):
            return None
    resolved = current.resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return None
    return resolved if resolved.is_file() else None


def _is_junction(path: Path) -> bool:
    checker = getattr(path, "is_junction", None)
    return bool(checker and checker())


__all__ = [
    "RAW_GZIP_LEVEL",
    "RAW_SEGMENT_BYTES",
    "RawCompressionWorker",
    "RawStreamWriter",
    "SyslogUdpReceiver",
    "UdpEnvelope",
    "WmeshRealtimeParser",
    "recover_raw_files",
]


def _managed_raw_path(root: Path, relative_path: str) -> Path:
    relative = Path(str(relative_path or ""))
    if (
        not relative.parts
        or relative.is_absolute()
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise ValueError("raw path is outside the managed data root")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink() or _is_junction(current):
            raise ValueError("raw path contains a link or junction")
    resolved = current.resolve()
    resolved.relative_to(root.resolve())
    return resolved


def _verify_raw_file(path: Path, expected_size: int, expected_sha256: str) -> None:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            size += len(chunk)
            digest.update(chunk)
    if size != expected_size or digest.hexdigest() != expected_sha256:
        raise ValueError("raw content changed after registration")
