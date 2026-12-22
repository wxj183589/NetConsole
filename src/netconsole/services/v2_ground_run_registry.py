"""Isolated finite Ground jobs: bounded admission and durable, scoped control.

Only job receipts live here. No transport factory, raw input, thread replay, or
product Task Center migration is part of this TEST-only registry.
"""
from __future__ import annotations

import json
import errno
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Condition, Event, Thread
from time import monotonic
from uuid import uuid4

from netconsole.core.runtime_environment import data_environment, production_write_allowed, runtime_mode, test_data_root_base
from netconsole.core.runtime_mode import DataEnvironmentMode, RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_collection_engine import (
    CollectionIssue, CollectionMode, CollectionProgress, SegmentState, TransferState,
)
from netconsole.core.v2_identity_contract import _hash, _uuid
from netconsole.storage.v2_collection_file_raw import _fsync
from netconsole.models.api.ground_unattended import (
    GROUND_V2_RUN_ID_PATTERN,
    GroundActionResponseDTO,
    GroundModeProgressDTO,
    GroundModeRunStatusDTO,
)
from netconsole.services.ground_unattended.application_service import GroundUnattendedError

_TERMINAL = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_LEDGER = "runs.json"
_STAGE = ".runs.next"
_LOCK = ".runs.lock"
_MAX_ROWS = 128
_MAX_BYTES = 256 * 1024
_SITE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")


def _test_only() -> bool:
    return os.name in {"posix", "nt"} and runtime_mode() is RuntimeMode.TEST and not production_write_allowed()


def _private(info: os.stat_result, *, directory: bool = False) -> bool:
    if os.name != "nt" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        return False
    if getattr(info, "st_file_attributes", 0) & 0x400:
        return False
    return stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _is_reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _valid_scope(site: str, mode: CollectionMode) -> bool:
    return (
        type(site) is str and _SITE.fullmatch(site) is not None
        and type(mode) is CollectionMode and mode is not CollectionMode.STANDARD
    )


class GroundRunRegistry:
    """Each thread owns one finite job; there is no pending-work queue."""

    def __init__(
        self, root: Path, *, active_data_root: Path, max_workers: int = 2, max_history: int = 128,
    ) -> None:
        if not _test_only() or not Path(root).is_absolute() or not Path(active_data_root).is_absolute():
            raise ValueError("explicit isolated TEST registry paths required")
        if (type(max_workers) is not int or not 1 <= max_workers <= 4
                or type(max_history) is not int or not max_workers <= max_history <= _MAX_ROWS):
            raise ValueError("invalid bounded job limits")
        self.root = safe_path(Path(root))
        active = safe_path(Path(active_data_root))
        approved = safe_path(test_data_root_base() / "_runs")
        if (
            not self.root.is_relative_to(approved) or self.root == approved
            or self.root.is_relative_to(active) or active.is_relative_to(self.root)
            or data_environment(active).mode is not DataEnvironmentMode.TEST
            or data_environment(self.root).mode is not DataEnvironmentMode.TEST
        ):
            raise ValueError("registry must be in isolated test storage outside the active data root")
        self.max_workers = max_workers
        self.max_history = max_history
        self._barrier = Condition()
        self._workers: dict[str, Event] = {}
        self._live: dict[str, GroundModeProgressDTO] = {}
        self._closing = self._broken = False
        self._dir_fd = self._lock_fd = None
        try:
            directory_info = self.root.lstat()
            if not _private(directory_info, directory=True):
                raise ValueError("private registry directory required")
            if os.name == "nt":
                self._check_root()
            else:
                self._dir_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            self._check_root()
            self._lock_fd = self._open_lock()
            self._rows = self._load()
            self._discard_stage()
            recovered = {
                key: self._evolve(row, state="FAILED", message="上次进程退出，任务中断，未自动重启")
                if row.state not in _TERMINAL else row
                for key, row in self._rows.items()
            }
            if recovered != self._rows:
                self._persist(recovered)
        except BaseException:
            self._release()
            raise

    def _check_root(self) -> None:
        info = self.root.lstat()
        descriptor = os.fstat(self._dir_fd) if self._dir_fd is not None else None
        if (safe_path(self.root) != self.root or not _private(info, directory=True)
                or descriptor is not None and (info.st_dev, info.st_ino) != (descriptor.st_dev, descriptor.st_ino)):
            raise ValueError("registry root identity is no longer valid")

    def _open_lock(self) -> int:
        if os.name == "nt":
            import msvcrt

            path = self.root / _LOCK
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_BINARY)
            try:
                existing = path.lstat()
                if _is_reparse(existing):
                    raise ValueError("invalid registry lock file")
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b"0")
                    os.fsync(fd)
                os.lseek(fd, 0, os.SEEK_SET)
                if not _private(os.fstat(fd)):
                    raise ValueError("invalid registry lock file")
                _bound_file_path(self.root, _LOCK, _identity(os.fstat(fd)))
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except BaseException as exc:
                os.close(fd)
                if os.name == "nt" and isinstance(exc, PermissionError):
                    raise BlockingIOError(errno.EAGAIN, "registry lock is already held") from exc
                raise
            return fd
        import fcntl

        fd = os.open(_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=self._dir_fd)
        try:
            if not _private(os.fstat(fd)):
                raise ValueError("invalid registry lock file")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(fd)
            raise
        return fd

    def _discard_stage(self) -> None:
        if os.name == "nt":
            path = self.root / _STAGE
            try:
                info = path.lstat()
            except FileNotFoundError:
                return
            if not _private(info) or info.st_size > _MAX_BYTES:
                raise ValueError("invalid staged registry")
            path.unlink()
            _fsync(self.root)
            return
        try:
            info = os.stat(_STAGE, dir_fd=self._dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return
        if not _private(info) or info.st_size > _MAX_BYTES:
            raise ValueError("invalid staged registry")
        os.unlink(_STAGE, dir_fd=self._dir_fd)
        os.fsync(self._dir_fd)

    def _load(self) -> dict[str, GroundModeRunStatusDTO]:
        try:
            content, _ = _ledger_bytes_path(self.root) if os.name == "nt" else _ledger_bytes(self._dir_fd)
        except FileNotFoundError:
            return {}
        return _decode(content)

    def _persist(self, rows: dict[str, GroundModeRunStatusDTO]) -> None:
        self._check_root()
        payload = _encode(rows)
        if len(rows) > _MAX_ROWS or len(payload) > _MAX_BYTES:
            raise ValueError("registry ledger exceeds storage limit")
        if os.name == "nt":
            stage = self.root / _STAGE
            fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_BINARY)
        else:
            fd = os.open(_STAGE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=self._dir_fd)
        stage_identity = _identity(os.fstat(fd)) if os.name == "nt" else None
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "nt":
            _bound_file_path(self.root, _STAGE, stage_identity)
            os.replace(stage, self.root / _LEDGER)
            _fsync(self.root)
        else:
            os.replace(_STAGE, _LEDGER, src_dir_fd=self._dir_fd, dst_dir_fd=self._dir_fd)
            os.fsync(self._dir_fd)
        self._rows = rows

    def _commit(self, rows: dict[str, GroundModeRunStatusDTO]) -> None:
        try:
            if not _test_only():
                raise ValueError("registry lost isolated TEST mode")
            self._persist(rows)
        except (OSError, ValueError, RuntimeError) as exc:
            self._broken = True
            for event in self._workers.values():
                event.set()
            raise GroundUnattendedError(
                "GROUND_V2_RUN_REGISTRY_UNAVAILABLE", "任务账本无法确认持久化，已停止新的接纳", status_code=503,
            ) from exc

    def _require_available(self) -> None:
        if not _test_only() or self._closing or self._broken:
            raise GroundUnattendedError("GROUND_V2_RUN_REGISTRY_UNAVAILABLE", "任务账本当前不可用", status_code=503)
        try:
            self._check_root()
        except (ValueError, OSError) as exc:
            raise GroundUnattendedError("GROUND_V2_RUN_REGISTRY_UNAVAILABLE", "任务账本目录不可用", status_code=503) from exc

    @staticmethod
    def _evolve(row: GroundModeRunStatusDTO, **changes) -> GroundModeRunStatusDTO:
        return GroundModeRunStatusDTO.model_validate({**row.model_dump(), **changes})

    def submit(
        self, site: str, mode: CollectionMode, work: Callable[[Event], CollectionProgress],
    ) -> GroundActionResponseDTO:
        if not callable(work):
            raise GroundUnattendedError("GROUND_V2_SCOPE", "无效的任务作用域", status_code=422)
        return self.submit_observed(site, mode, lambda stop, _observe: work(stop))

    def submit_observed(
        self, site: str, mode: CollectionMode,
        work: Callable[[Event, Callable[[CollectionProgress], None]], CollectionProgress],
    ) -> GroundActionResponseDTO:
        if not _valid_scope(site, mode) or not callable(work):
            raise GroundUnattendedError("GROUND_V2_SCOPE", "无效的任务作用域", status_code=422)
        with self._barrier:
            self._require_available()
            if len(self._workers) >= self.max_workers:
                raise GroundUnattendedError("GROUND_V2_RUN_BUSY", "隔离任务执行位已满，无排队任务", status_code=409)
            if any(self._rows[key].site_id == site and self._rows[key].mode is mode for key in self._workers):
                raise GroundUnattendedError("GROUND_V2_RUN_BUSY", "此局点已有同模式任务", status_code=409)
            rows = self._rows.copy()
            while len(rows) >= self.max_history:
                oldest = next((key for key, row in rows.items() if row.state in _TERMINAL and key not in self._workers), None)
                if oldest is None:
                    raise GroundUnattendedError("GROUND_V2_RUN_BUSY", "任务账本已达上限", status_code=409)
                del rows[oldest]
            run_id = f"v2run_{uuid4().hex}"
            if run_id in self._rows:
                raise GroundUnattendedError("GROUND_V2_RUN_REGISTRY_UNAVAILABLE", "任务标识冲突", status_code=503)
            rows[run_id] = GroundModeRunStatusDTO(
                site_id=site, mode=mode, run_id=run_id, state="QUEUED", message="已确认写入隔离任务账本",
            )
            self._commit(rows)
            event = Event()
            self._workers[run_id] = event
            try:
                Thread(target=self._execute, args=(run_id, event, work), name=run_id, daemon=True).start()
            except RuntimeError as exc:
                del self._workers[run_id]
                self._transition(run_id, state="FAILED", message="任务未能启动")
                raise GroundUnattendedError("GROUND_V2_RUN_START_FAILED", "任务未能启动", status_code=503) from exc
            return GroundActionResponseDTO(state="STARTING", run_id=run_id, message="任务已写入隔离账本")

    def _lookup(self, site: str, mode: CollectionMode, run_id: str) -> GroundModeRunStatusDTO:
        if not _valid_scope(site, mode) or type(run_id) is not str or not re.fullmatch(GROUND_V2_RUN_ID_PATTERN, run_id):
            raise GroundUnattendedError("GROUND_V2_SCOPE", "无效的任务作用域", status_code=422)
        row = self._rows.get(run_id)
        if row is None or row.site_id != site or row.mode is not mode:
            raise GroundUnattendedError("GROUND_V2_RUN_NOT_FOUND", "当前局点未找到此任务", status_code=404)
        return row

    def status(self, site: str, mode: CollectionMode, run_id: str) -> GroundModeRunStatusDTO:
        with self._barrier:
            self._require_available()
            return self._with_progress(self._lookup(site, mode, run_id))

    def pin_terminal(self, authority_site: str, site: str, mode: CollectionMode, run_id: str) -> GroundTerminalRunPin:
        """Hand off a writer-confirmed terminal row; reader may open after close."""
        _uuid(authority_site)
        with self._barrier:
            self._require_available()
            result = self._lookup(site, mode, run_id)
            if result.state not in _TERMINAL or run_id in self._workers:
                raise GroundUnattendedError("GROUND_V2_RUN_NOT_TERMINAL", "任务尚无可确认的终态回执", status_code=409)
            try:
                if os.name == "nt":
                    _no_staging_path(self.root)
                    data, file_pin = _ledger_bytes_path(self.root)
                    lock_pin = _identity(os.fstat(self._lock_fd))
                    _bound_file_path(self.root, _LOCK, lock_pin)
                    _fsync(self.root)
                    return GroundTerminalRunPin(
                        authority_site, site, mode, run_id, sha256(data).hexdigest(),
                        _identity(self.root.stat()), lock_pin, file_pin,
                    )
                _no_staging(self._dir_fd)
                data, file_pin = _ledger_bytes(self._dir_fd)
                if data != _encode(self._rows):
                    raise ValueError("ledger differs from writer's committed rows")
                lock_pin = _identity(os.fstat(self._lock_fd))
                _bound_file(self._dir_fd, _LOCK, lock_pin)
                # Only the writer may settle a recovered directory; GET never syncs it.
                os.fsync(self._dir_fd)
                return GroundTerminalRunPin(
                    authority_site, site, mode, run_id, sha256(data).hexdigest(),
                    _identity(os.fstat(self._dir_fd)), lock_pin, file_pin,
                )
            except (OSError, ValueError) as exc:
                raise _unavailable() from exc

    def stop(self, site: str, mode: CollectionMode, run_id: str) -> GroundModeRunStatusDTO:
        with self._barrier:
            self._require_available()
            row = self._lookup(site, mode, run_id)
            if row.state not in _TERMINAL and row.state != "STOP_REQUESTED":
                self._transition(run_id, state="STOP_REQUESTED", message="已请求停止；正在等待安全边界")
                self._workers[run_id].set()
            return self._with_progress(self._rows[run_id])

    def _with_progress(self, row: GroundModeRunStatusDTO) -> GroundModeRunStatusDTO:
        live = self._live.get(row.run_id)
        if live is not None and row.state in {"RUNNING", "STOP_REQUESTED"}:
            return self._evolve(row, progress=live).model_copy(deep=True)
        return row.model_copy(deep=True)

    def _observe(self, run_id: str, progress: CollectionProgress) -> None:
        # A live snapshot is optional and runs even between transport return
        # and Raw confirmation. It must never wait for admission, stop, or
        # terminal ledger fsync. The worker persists its real terminal counts
        # separately, so skipping a contended snapshot loses no receipt.
        if not self._barrier.acquire(blocking=False):
            return
        try:
            row = self._rows.get(run_id)
            if self._broken or row is None or row.state not in {"RUNNING", "STOP_REQUESTED"}:
                return
            counts = GroundModeProgressDTO.from_engine(progress)
            self._live[run_id] = self._evolve(row, progress=counts).progress
        finally:
            self._barrier.release()

    def _transition(self, run_id: str, **changes) -> None:
        self._commit({**self._rows, run_id: self._evolve(self._rows[run_id], **changes)})

    def _execute(
        self, run_id: str, event: Event,
        work: Callable[[Event, Callable[[CollectionProgress], None]], CollectionProgress],
    ) -> None:
        try:
            with self._barrier:
                if self._broken:
                    return
                if event.is_set() or not _test_only():
                    self._transition(run_id, state="CANCELLED", message="任务未开始执行")
                    self._worker_finished(run_id)
                    return
                self._transition(run_id, state="RUNNING", message="隔离任务执行中")
            try:
                report = work(event, lambda progress: self._observe(run_id, progress))
                if type(report) is not CollectionProgress:
                    raise ValueError("invalid bounded engine report")
                report_counts = GroundModeProgressDTO.from_engine(report)
                if report.last_issue is CollectionIssue.CANCELLED:
                    state, message = "CANCELLED", "任务已在检查边界停止"
                elif report.failed or report.last_issue is not None:
                    state, message = "FAILED", "任务结束，存在未完成阶段"
                else:
                    state, message = "COMPLETED", "任务完成"
            except BaseException:
                # The job must terminate even for provider exit, and never publish provider arguments/details.
                report_counts = None
                state, message = "FAILED", "隔离任务执行失败"
            with self._barrier:
                if not self._broken:
                    try:
                        self._transition(run_id, state=state, progress=report_counts, message=message)
                    except ValueError:
                        self._transition(run_id, state="FAILED", message="任务返回了无效计数")
                self._worker_finished(run_id)
        except GroundUnattendedError:
            # An unconfirmed durable state cannot be represented as completed.
            pass
        finally:
            with self._barrier:
                self._worker_finished(run_id)

    def _worker_finished(self, run_id: str) -> None:
        self._live.pop(run_id, None)
        if self._workers.pop(run_id, None) is not None:
            if self._closing and not self._workers:
                self._release()
            self._barrier.notify_all()

    def _release(self) -> None:
        for name in ("_lock_fd", "_dir_fd"):
            fd = getattr(self, name)
            if fd is not None:
                os.close(fd)
                setattr(self, name, None)

    def close(self, timeout_s: float = 3.0) -> bool:
        if type(timeout_s) not in (int, float) or not 0 <= timeout_s <= 10:
            raise ValueError("invalid shutdown wait")
        deadline = monotonic() + timeout_s
        with self._barrier:
            if not self._closing:
                self._closing = True
                if self._workers and not self._broken:
                    rows = {**self._rows}
                    for run_id in self._workers:
                        if rows[run_id].state not in _TERMINAL and rows[run_id].state != "STOP_REQUESTED":
                            rows[run_id] = self._evolve(rows[run_id], state="STOP_REQUESTED", message="服务关闭，等待安全停止")
                    try:
                        if rows != self._rows:
                            self._commit(rows)
                    except GroundUnattendedError:
                        pass
                for event in self._workers.values():
                    event.set()
            while self._workers:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return False
                self._barrier.wait(remaining)
            self._release()
            return True


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _bound_file(directory: int, name: str, identity: tuple[int, int]) -> None:
    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if not _private(info) or _identity(info) != identity:
        raise ValueError("registry file no longer matches its pin")


def _bound_file_path(root: Path, name: str, identity: tuple[int, int]) -> None:
    info = (root / name).lstat()
    if not _private(info) or _identity(info) != identity:
        raise ValueError("registry file no longer matches its pin")


def _no_staging(directory: int) -> None:
    try:
        os.stat(_STAGE, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise ValueError("unconfirmed registry staging file exists")


def _no_staging_path(root: Path) -> None:
    path = root / _STAGE
    if path.exists() or path.is_symlink():
        raise ValueError("unconfirmed registry staging file exists")


def _ledger_bytes(directory: int) -> tuple[bytes, tuple[int, int]]:
    fd = os.open(_LEDGER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not _private(before) or before.st_size > _MAX_BYTES:
            raise ValueError("invalid registry ledger storage")
        content = stream.read(_MAX_BYTES + 1)
        after = os.fstat(stream.fileno())
        if (len(content) != before.st_size or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns):
            raise ValueError("registry ledger changed during read")
        pin = _identity(before)
        try:
            _bound_file(directory, _LEDGER, pin)
        except FileNotFoundError as exc:
            raise ValueError("registry ledger vanished after opening") from exc
        return content, pin


def _ledger_bytes_path(root: Path) -> tuple[bytes, tuple[int, int]]:
    path = root / _LEDGER
    path_info = path.lstat()
    if not _private(path_info) or _is_reparse(path_info):
        raise ValueError("invalid registry ledger storage")
    flags = os.O_RDONLY | os.O_BINARY
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not _private(before) or before.st_size > _MAX_BYTES:
            raise ValueError("invalid registry ledger storage")
        if _identity(before) != _identity(path_info):
            raise ValueError("registry ledger changed during open")
        content = stream.read(_MAX_BYTES + 1)
        after = os.fstat(stream.fileno())
        if (len(content) != before.st_size or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns):
            raise ValueError("registry ledger changed during read")
        pin = _identity(before)
        _bound_file_path(root, _LEDGER, pin)
        return content, pin


def _encode(rows: dict[str, GroundModeRunStatusDTO]) -> bytes:
    return json.dumps(
        {"schema": 1, "runs": [row.model_dump(mode="json") for row in rows.values()]},
        ensure_ascii=True, separators=(",", ":"),
    ).encode("ascii")


def _decode(content: bytes) -> dict[str, GroundModeRunStatusDTO]:
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate registry field")
            result[key] = value
        return result

    value = json.loads(content, object_pairs_hook=unique)
    if (type(value) is not dict or set(value) != {"schema", "runs"}
            or type(value["schema"]) is not int or value["schema"] != 1):
        raise ValueError("unsupported registry ledger")
    runs = value["runs"]
    if type(runs) is not list or len(runs) > _MAX_ROWS:
        raise ValueError("registry ledger exceeds run limit")
    rows = {}
    for item in runs:
        row = GroundModeRunStatusDTO.model_validate(item)
        if not _valid_scope(row.site_id, row.mode) or row.run_id in rows or len(row.message) > 128:
            raise ValueError("invalid registry ledger entry")
        rows[row.run_id] = row
    return rows


def verify_windows_test_ground_syslog_completion(
    ledger: bytes, expected_sha256: str, *, authority_site: str, site: str, run_id: str,
    owner: object,
) -> GroundModeRunStatusDTO:
    """Corroborate one independently pinned TEST ledger row with its live owner.

    The supplied ledger is evidence, not writable state. This cannot publish
    completion, reopen an owner after restart, or authorize a history reader.
    """
    from netconsole.services.ground_unattended.syslog_v2 import _WindowsTestSyslogSink

    _uuid(authority_site)
    _hash(expected_sha256)
    if (
        type(owner) is not _WindowsTestSyslogSink
        or type(ledger) is not bytes or not 0 < len(ledger) <= _MAX_BYTES
        or sha256(ledger).hexdigest() != expected_sha256
        or not _valid_scope(site, CollectionMode.COLLECT_ONLY)
        or type(run_id) is not str or re.fullmatch(GROUND_V2_RUN_ID_PATTERN, run_id) is None
    ):
        raise ValueError("explicit pinned Ground Syslog TEST completion required")
    rows = _decode(ledger)
    if _encode(rows) != ledger:
        raise ValueError("Ground Syslog TEST ledger must be canonical")
    row = rows.get(run_id)
    if (
        row is None or row.site_id != site or row.state != "COMPLETED"
        or row.mode is not CollectionMode.COLLECT_ONLY or row.progress is None
    ):
        raise ValueError("no matching completed Ground Syslog TEST row")
    progress = row.progress
    count = progress.persisted
    if (
        not 0 < count == progress.received
        or progress.failed or progress.duplicate_raw_receipts or progress.last_issue is not None
        or progress.raw_segment_state is not SegmentState.SEALED
        or progress.raw_transfer_state not in (None, TransferState.NOT_EXPORTED)
        or len(progress.source_counts) != 1
    ):
        raise ValueError("Ground completion requires a complete positive single Syslog seal")
    source = progress.source_counts[0]
    if (
        source.name != "syslog" or source.received != count or source.persisted != count
        or source.failed or source.last_issue is not None or source.raw_segment_state is not SegmentState.SEALED
    ):
        raise ValueError("Ground completion source does not match the single Syslog seal")
    verified = owner.read_closed_witness(ground_scope=(site, authority_site, run_id))
    summary = verified.summary
    if (
        summary.confirmed_count != count or summary.sealed_count != count
        or summary.unconfirmed_raw_bytes or verified.witnesses is None or len(verified.witnesses) != count
    ):
        raise ValueError("Ground completion is not corroborated by all sealed Syslog receipts")
    return row


def _unavailable() -> GroundUnattendedError:
    return GroundUnattendedError(
        "GROUND_V2_TERMINAL_RECEIPT_UNAVAILABLE", "已登记的终态回执无法核验", status_code=503,
    )


@dataclass(frozen=True, slots=True)
class GroundTerminalRunPin:
    authority_site: str
    site: str
    mode: CollectionMode
    run_id: str
    ledger_sha256: str
    directory_identity: tuple[int, int]
    lock_identity: tuple[int, int]
    ledger_identity: tuple[int, int]

    def __post_init__(self) -> None:
        _uuid(self.authority_site)
        _hash(self.ledger_sha256)
        if (not _valid_scope(self.site, self.mode) or type(self.run_id) is not str
                or not re.fullmatch(GROUND_V2_RUN_ID_PATTERN, self.run_id)):
            raise ValueError("invalid terminal pin scope")
        for ident in (self.directory_identity, self.lock_identity, self.ledger_identity):
            if (type(ident) is not tuple or len(ident) != 2 or any(type(n) is not int or n < 0 for n in ident)
                    or ident[1] == 0):
                raise ValueError("invalid terminal file identity")


@dataclass(frozen=True, slots=True)
class GroundTerminalRunReader:
    """No writer, live observer, recovery, or file mutation in the product GET."""

    root: Path
    active_data_root: Path
    pin: GroundTerminalRunPin

    def __post_init__(self) -> None:
        self.require_environment()

    def require_environment(self) -> None:
        configured = Path(os.environ.get("NETCONSOLE_DATA_ROOT", ""))
        approved = safe_path(test_data_root_base() / "_runs")
        if (
            type(self.pin) is not GroundTerminalRunPin or not _test_only()
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or os.environ.get("NETCONSOLE_COLLECTION_MODE", "").strip().casefold() != "disabled"
            or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
            or not configured.is_absolute() or safe_path(configured) != self.active_data_root
            or not self.root.is_absolute() or safe_path(self.root) != self.root
            or not self.root.is_relative_to(approved) or self.root == approved
            or self.root.is_relative_to(self.active_data_root) or self.active_data_root.is_relative_to(self.root)
            or data_environment(self.active_data_root).mode is not DataEnvironmentMode.TEST
            or data_environment(self.root).mode is not DataEnvironmentMode.TEST
        ):
            raise ValueError("explicit isolated TEST registry and active root required")

    def status(self, site: str, mode: CollectionMode, run_id: str) -> GroundModeRunStatusDTO:
        if site != self.pin.site:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "当前局点与终态回执绑定不符", status_code=409)
        if mode is not self.pin.mode or run_id != self.pin.run_id:
            raise GroundUnattendedError("GROUND_V2_RUN_NOT_FOUND", "当前局点未找到此任务", status_code=404)
        try:
            self.require_environment()
            row = self._read()
            self.require_environment()
            return row
        except (OSError, ValueError, RecursionError) as exc:
            raise _unavailable() from exc

    def _check_directory(self, directory: int) -> None:
        info = self.root.lstat()
        opened = os.fstat(directory) if directory is not None else None
        if (safe_path(self.root) != self.root or not _private(info, directory=True)
                or opened is not None and (not _private(opened, directory=True)
                                           or _identity(opened) != self.pin.directory_identity)
                or _identity(info) != self.pin.directory_identity):
            raise ValueError("registry directory differs from pinned identity")

    def _read(self) -> GroundModeRunStatusDTO:
        if os.name == "nt":
            import msvcrt

            self._check_directory(None)
            lock_path = self.root / _LOCK
            _bound_file_path(self.root, _LOCK, self.pin.lock_identity)
            with lock_path.open("r+b") as lock:
                handle = lock.fileno()
                info = os.fstat(handle)
                if not _private(info) or _identity(info) != self.pin.lock_identity:
                    raise ValueError("registry lock differs from terminal pin")
                lock.seek(0)
                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
                try:
                    _bound_file_path(self.root, _LOCK, self.pin.lock_identity)
                    _no_staging_path(self.root)
                    content, identity = _ledger_bytes_path(self.root)
                    if identity != self.pin.ledger_identity or sha256(content).hexdigest() != self.pin.ledger_sha256:
                        raise ValueError("registry ledger differs from terminal pin")
                    row = _decode(content).get(self.pin.run_id)
                    if (row is None or row.site_id != self.pin.site or row.mode is not self.pin.mode
                            or row.state not in _TERMINAL):
                        raise ValueError("no independently confirmed terminal row")
                    self._check_directory(None)
                    _bound_file_path(self.root, _LOCK, self.pin.lock_identity)
                    _bound_file_path(self.root, _LEDGER, self.pin.ledger_identity)
                    _no_staging_path(self.root)
                    return row
                finally:
                    lock.seek(0)
                    msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
        import fcntl
        directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            self._check_directory(directory)
            lock = os.open(_LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            try:
                info = os.fstat(lock)
                if not _private(info) or _identity(info) != self.pin.lock_identity:
                    raise ValueError("registry lock differs from pinned identity")
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                _bound_file(directory, _LOCK, self.pin.lock_identity)
                _no_staging(directory)
                content, identity = _ledger_bytes(directory)
                if identity != self.pin.ledger_identity or sha256(content).hexdigest() != self.pin.ledger_sha256:
                    raise ValueError("registry ledger differs from terminal pin")
                row = _decode(content).get(self.pin.run_id)
                if (row is None or row.site_id != self.pin.site or row.mode is not self.pin.mode
                        or row.state not in _TERMINAL):
                    raise ValueError("no independently confirmed terminal row")
                self._check_directory(directory)
                _bound_file(directory, _LOCK, self.pin.lock_identity)
                _bound_file(directory, _LEDGER, self.pin.ledger_identity)
                _no_staging(directory)
                return row
            finally:
                os.close(lock)
        finally:
            os.close(directory)
