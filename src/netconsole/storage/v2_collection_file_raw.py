"""Private isolated TEST store for actual product V2 collection ports."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import asdict
from typing import TYPE_CHECKING
from hashlib import sha256
from pathlib import Path

from netconsole.core.atomic_file import atomic_write_bytes
from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_collection_engine import Capture, DurableReceipt, Received, VerifiedReplay
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, StreamKey, TargetRole

_MAX_RESPONSE = 4 * 1024 * 1024
_MAX_RECEIPT = 4096
_SOURCE_DESCRIPTOR = "source.json"
_GENERATION_SEAL = "generation.seal"
_SOURCE_DESCRIPTOR_LIMIT = 128 * 1024

if TYPE_CHECKING:
    from netconsole.storage.v2_generation_seal import GenerationSeal


def _wire(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _directory(path: Path) -> None:
    path = safe_path(path)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or _is_reparse(info):
        raise ValueError("requires an owner-private TEST directory")
    if os.name != "nt" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("requires an owner-private TEST directory")


def _is_reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _owned(info: os.stat_result) -> bool:
    return os.name == "nt" or info.st_uid == os.geteuid()


def _fsync(path: Path) -> None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        create.restype = wintypes.HANDLE
        flush = kernel.FlushFileBuffers
        flush.argtypes = [wintypes.HANDLE]
        flush.restype = wintypes.BOOL
        close = kernel.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        handle = create(str(path), 0xC0000000, 0x00000007, None, 3, 0x02000000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not flush(handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            close(handle)
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read(path: Path, limit: int) -> bytes:
    # Windows has no O_NOFOLLOW. Check the directory entry before and after
    # opening so a reparse-point swap cannot redirect a receipt read.
    path_info = path.lstat()
    if (
        not stat.S_ISREG(path_info.st_mode) or _is_reparse(path_info)
        or path_info.st_nlink != 1 or not _owned(path_info)
    ):
        raise ValueError("unsafe or oversized durable file")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        info = os.fstat(handle.fileno())
        if (
            not stat.S_ISREG(info.st_mode) or _is_reparse(info) or info.st_nlink != 1
            or not _owned(info) or info.st_size > limit
            or (info.st_dev, info.st_ino) != (path_info.st_dev, path_info.st_ino)
        ):
            raise ValueError("unsafe or oversized durable file")
        data = handle.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError("durable file changed during read")
        return data


def _publish(path: Path, payload: bytes) -> None:
    atomic_write_bytes(path, payload, replace=lambda tmp, dst: os.link(tmp, dst, follow_symlinks=False))
    _fsync(path.parent)


def _one(path: Path, payload: bytes, limit: int) -> bool:
    try:
        prior = _read(path, limit)
    except FileNotFoundError:
        _publish(path, payload)
        return True
    if prior != payload:
        raise ValueError("durable observation conflict")
    _fsync(path.parent)
    return False


class FileReceiptSink:
    """TEST-only, one authority+stream and immutable receipts. No live/default wiring."""

    def __init__(self, root: Path, stream: StreamKey, *, create: bool = True) -> None:
        if type(stream) is not StreamKey or type(create) is not bool:
            raise ValueError("explicit adopted stream required")
        self.root = root
        self.stream = stream
        scope = sha256(_wire(asdict(stream))).hexdigest()
        self.stream_root = root / scope
        self._guard()
        _directory(self.root.parent)
        for dir_path in (self.root, self.stream_root):
            if create:
                dir_path.mkdir(mode=0o700, exist_ok=True)
            _directory(dir_path)
            if create:
                _fsync(dir_path.parent)

    def _guard(self) -> None:
        active = os.environ.get("NETCONSOLE_DATA_ROOT", "")
        if (
            os.name not in {"posix", "nt"} or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or not active or not Path(active).is_absolute()
        ):
            raise ValueError("explicit isolated TEST configuration required")
        base = safe_path(repository_workspace_root() / "test-data" / "NetConsole" / "_runs")
        root = safe_path(self.root)
        active_root = safe_path(Path(active))
        if (
            not self.root.is_absolute() or root != self.root or not root.is_relative_to(base)
            or len(root.relative_to(base).parts) != 3 or root.name != "v2-capture"
            or not active_root.is_relative_to(base)
            or root.is_relative_to(active_root) or active_root.is_relative_to(root)
        ):
            raise ValueError("capture scope must be independent of the active TEST DataRoot")

    def _validated(self):
        self._guard()
        _directory(self.root)
        _directory(self.stream_root)
        lock = self.stream_root / ".capture.lock"
        if lock.is_symlink() or (lock.exists() and not lock.is_file()):
            raise ValueError("invalid stream lock")
        return interprocess_file_lock(lock, timeout_seconds=4)

    def _locations(self, key: ObservationKey) -> tuple[Path, Path]:
        if type(key) is not ObservationKey or key.stream != self.stream:
            raise ValueError("observation does not belong to this stream")
        return self.stream_root / f"{key.sequence}.raw", self.stream_root / f"{key.sequence}.json"

    @staticmethod
    def _metadata(item: Received, raw: RawObject):
        return {
            "version": 1, "sequence": item.key.sequence, "stream": asdict(item.key.stream),
            "selector": item.selector, "attempt": item.attempt, "host_received_ns": item.host_received_ns,
            "format": item.capture.format.value, "role": item.capture.role.value, "raw": asdict(raw),
        }

    def register_source_descriptor(self, fields: dict) -> None:
        """Publish an immutable pre-parse descriptor before any process output."""
        limit = _SOURCE_DESCRIPTOR_LIMIT
        payload = _wire({"stream": asdict(self.stream), "metadata": fields})
        if len(payload) > limit:
            raise ValueError("source descriptor exceeds TEST limit")
        with self._validated():
            self._require_no_seal()
            _one(self.stream_root / _SOURCE_DESCRIPTOR, payload, limit)

    def require_open_for_capture(self) -> None:
        """Admission snapshot only. No mutation, verification, or lease on the store.

        The lock-protected commit still decides durability if a different
        writer closes the generation after this check.
        """
        self._guard()
        _directory(self.root)
        _directory(self.stream_root)
        self._require_no_seal()

    def _require_no_seal(self) -> None:
        # A corrupt or unexpected marker must not silently reopen this generation.
        try:
            (self.stream_root / _GENERATION_SEAL).lstat()
        except FileNotFoundError:
            return
        raise ValueError("sealed generation cannot accept new observations or descriptors")

    def commit(self, item: Received) -> DurableReceipt:
        if type(item) is not Received or len(item.capture.payload) > _MAX_RESPONSE:
            raise ValueError("invalid response or bytes exceed TEST limit")
        data_file, receipt_file = self._locations(item.key)
        raw = RawObject.from_bytes(self.stream.site_id, item.capture.payload)
        receipt = _wire(self._metadata(item, raw))
        with self._validated():
            # A prior receipt must not authorize replacing a missing object.
            try:
                receipt_exists = _read(receipt_file, _MAX_RECEIPT)
            except FileNotFoundError:
                receipt_exists = None
            if receipt_exists is not None:
                if receipt_exists != receipt or _read(data_file, _MAX_RESPONSE) != item.capture.payload:
                    raise ValueError("confirmed response conflict")
                _fsync(self.stream_root)
                return DurableReceipt(item.key, raw, replayed=True)
            self._require_no_seal()
            _one(data_file, item.capture.payload, _MAX_RESPONSE)
            _one(receipt_file, receipt, _MAX_RECEIPT)
        return DurableReceipt(item.key, raw)

    def replay(self, key: ObservationKey) -> VerifiedReplay:
        """Revalidate a known durable key; no scan of arbitrary files."""
        with self._validated():
            verified, _ = self._replay_locked(key)
            _fsync(self.stream_root)
            return verified

    def inspect_receipt(self, key: ObservationKey, *, max_bytes: int) -> VerifiedReplay:
        """Inspect an immutable published pair without opening a write-capable lock."""
        if type(max_bytes) is not int or not 0 <= max_bytes <= _MAX_RESPONSE:
            raise ValueError("explicit read bound required")
        self._guard()
        _directory(self.root)
        _directory(self.stream_root)
        # Atomic publication writes the raw object first and then its receipt.
        # An incomplete pair is unavailable, not something a read can repair.
        return self._read_published_pair(key, max_bytes)[0]

    def _replay_locked(
        self, key: ObservationKey, max_bytes: int = _MAX_RESPONSE,
    ) -> tuple[VerifiedReplay, bytes]:
        return self._read_published_pair(key, max_bytes)

    def _read_published_pair(self, key: ObservationKey, max_bytes: int) -> tuple[VerifiedReplay, bytes]:
        data_path, receipt_path = self._locations(key)
        data = _read(data_path, max_bytes)
        raw = RawObject.from_bytes(self.stream.site_id, data)
        meta_bytes = _read(receipt_path, _MAX_RECEIPT)
        meta = json.loads(meta_bytes)
        item = Received(key, meta["selector"], meta["attempt"],
                        Capture(data, CaptureFormat(meta["format"]), TargetRole(meta["role"])), meta["host_received_ns"])
        if _wire(self._metadata(item, raw)) != meta_bytes:
            raise ValueError("durable evidence mismatch")
        return VerifiedReplay(item, DurableReceipt(key, raw, replayed=True)), meta_bytes

    def seal(self, *, first_sequence: int, confirmed_count: int) -> GenerationSeal:
        """Freeze an explicitly expected complete range after the source has stopped."""
        from netconsole.storage.v2_generation_seal import seal_generation

        return seal_generation(self, first_sequence, confirmed_count)

    def verify_seal(self) -> GenerationSeal:
        """Independently re-read and verify one sealed TEST generation."""
        from netconsole.storage.v2_generation_seal import verify_generation

        return verify_generation(self)

    def recovery_scan(self):
        """Recover lost in-memory notifications by walking this authority, not a client path."""
        from netconsole.storage.v2_receipt_recovery import ReceiptRecoveryScan

        return ReceiptRecoveryScan(self)
