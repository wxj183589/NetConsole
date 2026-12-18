"""Private POSIX TEST store for actual product V2 collection ports."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import asdict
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


def _wire(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _directory(path: Path) -> None:
    path = safe_path(path)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError("requires an owner-private TEST directory")


def _fsync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read(path: Path, limit: int) -> bytes:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
        info = os.fstat(handle.fileno())
        if (
            not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
            or info.st_size > limit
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

    def __init__(self, root: Path, stream: StreamKey) -> None:
        if type(stream) is not StreamKey:
            raise ValueError("explicit adopted stream required")
        self.root = root
        self.stream = stream
        scope = sha256(_wire(asdict(stream))).hexdigest()
        self.stream_root = root / scope
        self._guard()
        _directory(self.root.parent)
        for dir_path in (self.root, self.stream_root):
            dir_path.mkdir(mode=0o700, exist_ok=True)
            _directory(dir_path)
            _fsync(dir_path.parent)

    def _guard(self) -> None:
        active = os.environ.get("NETCONSOLE_DATA_ROOT", "")
        if (
            os.name != "posix" or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or not active or not Path(active).is_absolute()
        ):
            raise ValueError("explicit isolated POSIX TEST configuration required")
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
        limit = 128 * 1024
        payload = _wire({"stream": asdict(self.stream), "metadata": fields})
        if len(payload) > limit:
            raise ValueError("source descriptor exceeds TEST limit")
        with self._validated():
            _one(self.stream_root / "source.json", payload, limit)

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
            _one(data_file, item.capture.payload, _MAX_RESPONSE)
            _one(receipt_file, receipt, _MAX_RECEIPT)
        return DurableReceipt(item.key, raw)

    def replay(self, key: ObservationKey) -> VerifiedReplay:
        """Revalidate a known durable key; no scan of arbitrary files."""
        data_path, receipt_path = self._locations(key)
        with self._validated():
            data = _read(data_path, _MAX_RESPONSE)
            raw = RawObject.from_bytes(self.stream.site_id, data)
            meta_bytes = _read(receipt_path, _MAX_RECEIPT)
            meta = json.loads(meta_bytes)
            item = Received(key, meta["selector"], meta["attempt"],
                            Capture(data, CaptureFormat(meta["format"]), TargetRole(meta["role"])), meta["host_received_ns"])
            if _wire(self._metadata(item, raw)) != meta_bytes:
                raise ValueError("durable evidence mismatch")
            _fsync(self.stream_root)
            return VerifiedReplay(item, DurableReceipt(key, raw, replayed=True))

    def recovery_scan(self):
        """Recover lost in-memory notifications by walking this authority, not a client path."""
        from netconsole.storage.v2_receipt_recovery import ReceiptRecoveryScan

        return ReceiptRecoveryScan(self)
