"""Native Windows TEST Raw sink for the integer trackside switch route."""

from __future__ import annotations

import ctypes
import json
import os
from contextlib import ExitStack
from ctypes import wintypes
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from netconsole.core.atomic_file import atomic_write_bytes
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_engine import Capture, DurableReceipt, Received, VerifiedReplay
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, StreamKey, TargetRole
from netconsole.storage.v2_collection_file_raw import FileReceiptSink, _wire
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
from netconsole.storage.v2_windows_capture_probe import (
    _Win32,
    _test_paths,
    open_private_windows_test_raw,
    probe_private_windows_capture,
    require_windows_test_capture_scope,
)

_MAX_RESPONSE = 4 * 1024 * 1024
_MAX_RECEIPT = 4096
_SOURCE_DESCRIPTOR_LIMIT = 128 * 1024


def _scope(stream: StreamKey) -> str:
    return sha256(_wire(asdict(stream))).hexdigest()


def _require_windows_test() -> None:
    if (
        os.name != "nt"
        or runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
        or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
    ):
        raise PermissionError("isolated Windows TEST capture configuration required")


def _flush_file_buffers(handle) -> None:
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    flush = kernel.FlushFileBuffers
    flush.argtypes = [ctypes.c_void_p]
    flush.restype = wintypes.BOOL
    native = msvcrt.get_osfhandle(handle.fileno())
    if native == -1 or not flush(native):
        raise ctypes.WinError(ctypes.get_last_error())


def _read_pinned_leaf(root: Path, scope: str, leaf: str, limit: int) -> bytes:
    _, stream = _test_paths(root, scope, leaf)
    with probe_private_windows_capture(root, scope, leaf=leaf) as expected, ExitStack() as held:
        api = _Win32()
        native, identity = api.open_checked(
            stream / leaf,
            held,
            directory=False,
            read_control=True,
            snapshot_reader=True,
        )
        _PrivateCaptureAcl().check(native, protected=False)
        if expected.volume != identity.volume or expected.leaf_id != bytes(identity.file_id):
            raise ValueError("Windows TEST capture file changed while opening")
        length = api.snapshot_length(native, limit)
        return api.read_snapshot(native, length)


def _write_once(root: Path, scope: str, leaf: str, payload: bytes, limit: int) -> None:
    try:
        existing = _read_pinned_leaf(root, scope, leaf, limit)
    except FileNotFoundError:
        existing = None
    if existing is not None:
        if existing != payload:
            raise ValueError("durable observation conflict")
        return
    stream = _test_paths(root, scope, leaf)[1]
    atomic_write_bytes(stream / leaf, payload)
    if _read_pinned_leaf(root, scope, leaf, limit) != payload:
        raise ValueError("Windows TEST receipt changed after publication")


class WindowsIntegerTracksideSwitchRaw:
    """One finite, private Windows Raw generation using the generic V2 receipt wire."""

    def __init__(self, root: Path, stream: StreamKey) -> None:
        _require_windows_test()
        if not isinstance(root, Path) or type(stream) is not StreamKey:
            raise ValueError("explicit Windows TEST capture root and stream required")
        scope = _scope(stream)
        require_windows_test_capture_scope(root, scope)
        self.root = root
        self.stream = stream
        self.scope = scope
        self.stream_root = root / self.scope
        root.mkdir(exist_ok=True)
        self.stream_root.mkdir(exist_ok=True)
        raw_path = self.stream_root / "1.raw"
        if not raw_path.exists():
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
            try:
                descriptor = os.open(raw_path, flags)
            except FileExistsError:
                pass
            else:
                os.close(descriptor)
        with probe_private_windows_capture(root, self.scope):
            pass

    def register_source_descriptor(self, fields: dict) -> None:
        if type(fields) is not dict:
            raise ValueError("source descriptor exceeds TEST limit")
        payload = _wire({"stream": asdict(self.stream), "metadata": fields})
        if len(payload) > _SOURCE_DESCRIPTOR_LIMIT:
            raise ValueError("source descriptor exceeds TEST limit")
        _write_once(self.root, self.scope, "source.json", payload, _SOURCE_DESCRIPTOR_LIMIT)

    def commit(self, item: Received) -> DurableReceipt:
        if (
            type(item) is not Received
            or item.key.stream != self.stream
            or item.key.sequence != 1
            or len(item.capture.payload) > _MAX_RESPONSE
        ):
            raise ValueError("invalid integer trackside switch response")
        raw = RawObject.from_bytes(self.stream.site_id, item.capture.payload)
        receipt = _wire(FileReceiptSink._metadata(item, raw))
        try:
            existing_receipt = _read_pinned_leaf(self.root, self.scope, "1.json", _MAX_RECEIPT)
        except FileNotFoundError:
            existing_receipt = None
        with open_private_windows_test_raw(self.root, self.scope) as handle:
            handle.seek(0)
            prior = handle.read(_MAX_RESPONSE + 1)
            if len(prior) > _MAX_RESPONSE:
                raise ValueError("Windows TEST Raw exceeds the capture limit")
            if existing_receipt is not None:
                if prior != item.capture.payload or existing_receipt != receipt:
                    raise ValueError("confirmed response conflict")
                return DurableReceipt(item.key, raw, replayed=True)
            if prior:
                raise ValueError("unconfirmed Windows TEST Raw must be preserved")
            handle.seek(0)
            if handle.write(item.capture.payload) != len(item.capture.payload):
                raise OSError("short Windows TEST Raw write")
            handle.flush()
            _flush_file_buffers(handle)
            handle.seek(0)
            if handle.read(_MAX_RESPONSE + 1) != item.capture.payload:
                raise ValueError("Windows TEST Raw readback mismatch")
        _write_once(self.root, self.scope, "1.json", receipt, _MAX_RECEIPT)
        return DurableReceipt(item.key, raw)

    def replay(self, key: ObservationKey) -> VerifiedReplay:
        if type(key) is not ObservationKey or key.stream != self.stream or key.sequence != 1:
            raise ValueError("observation does not belong to this Windows TEST stream")
        payload = _read_pinned_leaf(self.root, self.scope, "1.raw", _MAX_RESPONSE)
        encoded = _read_pinned_leaf(self.root, self.scope, "1.json", _MAX_RECEIPT)
        try:
            metadata = json.loads(encoded)
            item = Received(
                key,
                metadata["selector"],
                metadata["attempt"],
                Capture(payload, CaptureFormat(metadata["format"]), TargetRole(metadata["role"])),
                metadata["host_received_ns"],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("invalid Windows TEST Raw receipt") from exc
        raw = RawObject.from_bytes(self.stream.site_id, payload)
        if _wire(FileReceiptSink._metadata(item, raw)) != encoded:
            raise ValueError("Windows TEST Raw receipt mismatch")
        return VerifiedReplay(item, DurableReceipt(key, raw, replayed=True))


__all__ = ["WindowsIntegerTracksideSwitchRaw"]
