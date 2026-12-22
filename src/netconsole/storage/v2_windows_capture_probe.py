"""Native Windows handle operations and a read-only isolated capture probe.

The probe is not a Raw sink, ACL authorization, or a durability receipt.
Product owners separately authorize their root and storage operations.
"""
from __future__ import annotations

import ctypes
import os
import re
import sqlite3
from contextlib import ExitStack, closing, contextmanager
from ctypes import wintypes
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO, Callable, Iterator

from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl

_RUN_ID = re.compile(r"(?!CON$|PRN$|AUX$|NUL$|COM[0-9]$|LPT[0-9]$)[A-Za-z0-9][A-Za-z0-9_-]{0,95}", re.I)
_STREAM = re.compile(r"[0-9a-f]{64}")
_LEAF = re.compile(r"(?:[1-9][0-9]{0,18}\.(?:raw|json)|source\.json|generation\.seal|receipts\.sqlite3)")
_DRIVE = re.compile(r"[A-Za-z]:")
_FILE_LIST_DIRECTORY = 0x0001
_FILE_READ_ATTRIBUTES = 0x0080
_SHARE_READ_WRITE = 0x0003
_CREATE_NEW = 1
_OPEN_EXISTING = 3
_BACKUP_SEMANTICS = 0x02000000
_OPEN_REPARSE_POINT = 0x00200000
_REPARSE_ATTRIBUTE = 0x0400
_DRIVE_FIXED = 3
_CRASH_REQUIRED = {
    "1.raw": 8 * 1024 * 1024,
    "receipts.sqlite3": 4 * 1024 * 1024,
    "receipts.sqlite3-wal": 16 * 1024 * 1024,
}
_CRASH_OPTIONAL = {"receipts.sqlite3-shm": 1024 * 1024}


class _Attributes(ctypes.Structure):
    _fields_ = [("attributes", wintypes.DWORD), ("reparse_tag", wintypes.DWORD)]


class _Standard(ctypes.Structure):
    _fields_ = [
        ("allocation_size", ctypes.c_longlong),
        ("end_of_file", ctypes.c_longlong),
        ("link_count", wintypes.DWORD),
        ("delete_pending", ctypes.c_ubyte),
        ("directory", ctypes.c_ubyte),
    ]


class _FileId(ctypes.Structure):
    _fields_ = [("volume", ctypes.c_uint64), ("file_id", ctypes.c_ubyte * 16)]


@dataclass(frozen=True, slots=True)
class WindowsCaptureProbe:
    volume: int
    stream_id: bytes
    leaf_id: bytes | None


def _test_paths(root: Path, scope: str, leaf: str | None) -> tuple[Path, Path]:
    if (
        os.name != "nt"
        or runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
        or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
    ):
        raise ValueError("isolated Windows TEST capture configuration required")
    if not _STREAM.fullmatch(scope) or (leaf is not None and not _LEAF.fullmatch(leaf)):
        raise ValueError("invalid capture stream or file name")
    active = Path(os.environ.get("NETCONSOLE_DATA_ROOT") or ".")
    if (
        not active.is_absolute() or not root.is_absolute()
        or not _DRIVE.fullmatch(root.drive) or active.drive != root.drive
        or any(":" in part or part.endswith((".", " ")) for part in (*root.parts[1:], *active.parts[1:]))
    ):
        raise ValueError("capture must use an unaliased local drive path")
    base = repository_workspace_root() / "test-data" / "NetConsole"
    runs = base / "_runs"
    if not root.is_relative_to(runs):
        raise ValueError("capture must belong to the TEST run root")
    parts = root.relative_to(runs).parts
    if len(parts) != 3 or parts[-1] != "v2-capture" or not all(_RUN_ID.fullmatch(part) for part in parts[:2]):
        raise ValueError("capture must belong to one TEST run")
    if active != root.parent / "active":
        raise ValueError("capture must be a sibling of the active TEST root")
    # Do not resolve or stat a descendant prior to opening its ancestors.
    # An intermediate junction is rejected by its own opened handle first.
    return active, root / scope


def require_windows_test_capture_scope(root: Path, scope: str) -> None:
    """Validate TEST configuration and root shape without opening files."""
    _test_paths(root, scope, None)


@dataclass(frozen=True, slots=True)
class WindowsTestCrashSnapshot:
    """Byte evidence only. These files have not been interpreted as SQLite receipts."""

    volume: int
    stream_id: bytes
    file_ids: tuple[tuple[str, bytes], ...]
    files: tuple[tuple[str, bytes], ...] = field(repr=False)


class _Win32:
    def __init__(self) -> None:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.create = kernel.CreateFileW
        self.create.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        self.create.restype = wintypes.HANDLE
        self.close = kernel.CloseHandle
        self.close.argtypes = [wintypes.HANDLE]
        self.close.restype = wintypes.BOOL
        self.info = kernel.GetFileInformationByHandleEx
        self.info.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        self.info.restype = wintypes.BOOL
        self.read_file = kernel.ReadFile
        self.read_file.argtypes = [
            wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
        ]
        self.read_file.restype = wintypes.BOOL
        self.set_pointer = kernel.SetFilePointerEx
        self.set_pointer.argtypes = [
            wintypes.HANDLE, ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong), wintypes.DWORD,
        ]
        self.set_pointer.restype = wintypes.BOOL
        self.drive_type = kernel.GetDriveTypeW
        self.drive_type.argtypes = [wintypes.LPCWSTR]
        self.drive_type.restype = wintypes.UINT
        self.volume_info = kernel.GetVolumeInformationByHandleW
        self.volume_info.argtypes = [
            wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.LPVOID,
            wintypes.LPVOID, wintypes.LPVOID, wintypes.LPWSTR, wintypes.DWORD,
        ]
        self.volume_info.restype = wintypes.BOOL

    def _query(self, handle: int, kind: int, result: ctypes.Structure) -> None:
        if not self.info(handle, kind, ctypes.byref(result), ctypes.sizeof(result)):
            raise ctypes.WinError(ctypes.get_last_error())

    def open_checked(
        self, path: Path, stack: ExitStack, *, directory: bool, read_control: bool = False,
        raw_writer: bool = False, pinned_index: bool = False, snapshot_reader: bool = False,
    ) -> tuple[int, _FileId]:
        file_modes = sum((raw_writer, pinned_index, snapshot_reader))
        if file_modes > 1 or directory and file_modes:
            raise ValueError("a capture writer, index pin or snapshot requires an existing regular file")
        access = _FILE_READ_ATTRIBUTES | (_FILE_LIST_DIRECTORY if directory else 0)
        if raw_writer:
            access = 0xC0000000  # GENERIC_READ | GENERIC_WRITE
        if snapshot_reader:
            access = 0x80000000  # GENERIC_READ, with FILE_SHARE_READ only.
        if pinned_index:
            access |= 0x0001  # FILE_READ_DATA participates in the no-delete share.
        if read_control:
            access |= 0x20000  # READ_CONTROL: inspect owner and DACL on the same handle.
        # FILE_READ_ATTRIBUTES alone does not participate in Windows rename
        # share checking. Pin directories using the native listing access.
        handle = self.create(
            str(path), access, _SHARE_READ_WRITE if directory or pinned_index else 1, None, _OPEN_EXISTING,
            _OPEN_REPARSE_POINT | (_BACKUP_SEMANTICS if directory else 0), None,
        )
        return self._checked_identity(handle, stack, directory=directory)

    def create_empty_raw_slot(self, path: Path, stack: ExitStack) -> tuple[int, _FileId]:
        """Exclusive file creation under directory pins already held by the caller."""
        handle = self.create(
            str(path), 0xC0020000, 1, None, _CREATE_NEW, _OPEN_REPARSE_POINT, None,
        )  # GENERIC_READ | GENERIC_WRITE | READ_CONTROL; FILE_SHARE_READ.
        return self._checked_identity(handle, stack, directory=False)

    def _checked_identity(self, handle: int, stack: ExitStack, *, directory: bool) -> tuple[int, _FileId]:
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        stack.callback(self.close, handle)
        attrs, standard, file_id = _Attributes(), _Standard(), _FileId()
        self._query(handle, 9, attrs)
        self._query(handle, 1, standard)
        if (
            attrs.attributes & _REPARSE_ATTRIBUTE or attrs.reparse_tag
            or bool(standard.directory) != directory or standard.delete_pending
            or (not directory and standard.link_count != 1)
        ):
            raise ValueError("invalid capture object type, alias, or link count")
        self._query(handle, 18, file_id)
        if not file_id.volume or not any(file_id.file_id):
            raise ValueError("capture object has no stable native identity")
        return handle, file_id

    def snapshot_length(self, handle: int, limit: int) -> int:
        opened = _Standard()
        self._query(handle, 1, opened)
        if not 0 <= opened.end_of_file <= limit or opened.link_count != 1 or opened.delete_pending:
            raise ValueError("Windows TEST crash evidence exceeds its read limit or lost its identity")
        return opened.end_of_file

    def rewind(self, handle: int) -> None:
        """Seek to byte zero on the same checked handle before a readback."""
        if not self.set_pointer(handle, 0, None, 0):  # FILE_BEGIN
            raise ctypes.WinError(ctypes.get_last_error())

    def read_snapshot(self, handle: int, length: int) -> bytes:
        data = bytearray()
        for chunk in self.snapshot_chunks(handle, length):
            data.extend(chunk)
        return bytes(data)

    def snapshot_chunks(self, handle: int, length: int) -> Iterator[bytes]:
        remaining = length
        buffer = ctypes.create_string_buffer(min(max(1, remaining), 64 * 1024))
        while remaining:
            received = wintypes.DWORD()
            if not self.read_file(handle, buffer, min(remaining, len(buffer)), ctypes.byref(received), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if not 0 < received.value <= remaining:
                raise ValueError("Windows TEST crash evidence ended before its fixed length")
            remaining -= received.value
            yield buffer.raw[:received.value]
        if self.snapshot_length(handle, length) != length:
            raise ValueError("Windows TEST crash evidence changed while reading")

    def _require_local_ntfs(self, drive: str, handle: int) -> None:
        filesystem = ctypes.create_unicode_buffer(32)
        if self.drive_type(drive) != _DRIVE_FIXED:
            raise ValueError("capture requires a fixed local NTFS volume")
        if not self.volume_info(handle, None, 0, None, None, None, filesystem, len(filesystem)):
            raise ctypes.WinError(ctypes.get_last_error())
        if filesystem.value.upper() != "NTFS":
            raise ValueError("capture requires a fixed local NTFS volume")


def probe_existing_windows_capture(root: Path, scope: str, *, leaf: str | None = None):
    """Inspect NTFS identities without imposing an ACL on the diagnostic probe."""
    return _probe_windows_capture(root, scope, leaf, private=False)


def probe_private_windows_capture(root: Path, scope: str, *, leaf: str | None = None):
    """Pin and require a caller-owned, protected TEST run and private descendants."""
    return _probe_windows_capture(root, scope, leaf, private=True)


@contextmanager
def _probe_windows_capture(
    root: Path, scope: str, leaf: str | None, *, private: bool, pinned_index: bool = False,
) -> Iterator[WindowsCaptureProbe]:
    active, stream = _test_paths(root, scope, leaf)
    api = _Win32()
    acl = _PrivateCaptureAcl() if private else None
    run = root.parent
    with ExitStack() as stack:
        chain = (*reversed(stream.parents), stream)
        root_handle, identity = api.open_checked(chain[0], stack, directory=True)
        api._require_local_ntfs(chain[0].anchor, root_handle)
        volume = int(identity.volume)
        stream_id = b""
        for path in (*chain[1:], active):
            check_acl = acl is not None and path.is_relative_to(run)
            handle, current = api.open_checked(path, stack, directory=True, read_control=check_acl)
            if int(current.volume) != volume:
                raise ValueError("capture path crossed a volume boundary")
            if acl is not None and check_acl:
                acl.check(handle, protected=path == run)
            if path == stream:
                stream_id = bytes(current.file_id)
        if not stream_id:
            raise ValueError("capture stream was not pinned")
        leaf_id = None
        if leaf is not None:
            handle, current = api.open_checked(
                stream / leaf, stack, directory=False, read_control=private, pinned_index=pinned_index,
            )
            if acl is not None:
                acl.check(handle, protected=False)
            if int(current.volume) != volume:
                raise ValueError("capture file crossed a volume boundary")
            leaf_id = bytes(current.file_id)
        yield WindowsCaptureProbe(volume, stream_id, leaf_id)

def read_windows_test_active_app_config(root: Path, scope: str) -> bytes:
    """Read only the current TEST application pointer; do not discover or create files."""
    active, _ = _test_paths(root, scope, None)
    api = _Win32()
    acl = _PrivateCaptureAcl()
    with probe_private_windows_capture(root, scope) as owner, ExitStack() as held:
        config, config_id = api.open_checked(active / "config", held, directory=True, read_control=True)
        acl.check(config, protected=False)
        fd, file_id = api.open_checked(
            active / "config" / "application.json", held, directory=False, read_control=True, snapshot_reader=True,
        )
        acl.check(fd, protected=False)
        if int(config_id.volume) != owner.volume or int(file_id.volume) != owner.volume:
            raise ValueError("local TEST application pointer crossed a volume boundary")
        return api.read_snapshot(fd, api.snapshot_length(fd, 256 * 1024))


@contextmanager
def open_private_windows_test_raw(
    root: Path, scope: str, *, enroll: Callable[[WindowsCaptureProbe], None] | None = None,
) -> Iterator[BinaryIO]:
    """Open the actual pinned TEST Raw object once, without creation or truncation."""
    leaf = "1.raw"
    _, stream = _test_paths(root, scope, leaf)
    import msvcrt

    with probe_private_windows_capture(root, scope, leaf=leaf) as expected, ExitStack() as owned:
        api = _Win32()
        native, identity = api.open_checked(
            stream / leaf, owned, directory=False, read_control=True, raw_writer=True,
        )
        if expected.volume != identity.volume or expected.leaf_id != bytes(identity.file_id):
            raise ValueError("opened Raw object does not match the pinned TEST file")
        _PrivateCaptureAcl().check(native, protected=False)
        if enroll is not None:
            enroll(expected)
        descriptor = msvcrt.open_osfhandle(native, os.O_BINARY | os.O_RDWR)
        owned.pop_all()  # CRT owns the handle after successful adaptation.
        try:
            handle = os.fdopen(descriptor, "r+b", buffering=0)
        except BaseException:
            os.close(descriptor)
            raise
        with handle:
            yield handle



@contextmanager
def open_private_windows_test_receipt_index(
    root: Path, scope: str, *, enroll: Callable[[WindowsCaptureProbe], None] | None = None,
) -> Iterator[sqlite3.Connection]:
    """Use a dedicated, pre-existing WAL index while pinning its actual TEST file identity."""
    leaf = "receipts.sqlite3"
    _, stream = _test_paths(root, scope, leaf)
    path = stream / leaf
    with _probe_windows_capture(root, scope, leaf, private=True, pinned_index=True) as expected, ExitStack() as owned:
        api = _Win32()
        native, identity = api.open_checked(
            path, owned, directory=False, read_control=True, pinned_index=True,
        )
        if expected.volume != identity.volume or expected.leaf_id != bytes(identity.file_id):
            raise ValueError("opened receipt index does not match the pinned TEST file")
        _PrivateCaptureAcl().check(native, protected=False)
        if enroll is not None:
            enroll(expected)
        # Do not offer crash recovery of an unvalidated WAL/SHM pair on this entry point.
        if any(os.path.lexists(path.with_name(leaf + suffix)) for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError("receipt index has pre-existing unverified sidecars")
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=1.0, check_same_thread=False)) as db:
            if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                raise ValueError("pre-existing WAL receipt index required")
            db.execute("PRAGMA synchronous=FULL")
            yield db


def read_private_windows_test_crash_snapshot(root: Path, scope: str) -> WindowsTestCrashSnapshot:
    """Read only known crash artifacts, and only while every source handle excludes writers/deletes."""
    _, stream = _test_paths(root, scope, None)
    limits = _CRASH_REQUIRED | _CRASH_OPTIONAL
    with probe_private_windows_capture(root, scope) as owner, ExitStack() as held:
        api = _Win32()
        acl = _PrivateCaptureAcl()

        def hold(name: str):
            handle, identity = api.open_checked(
                stream / name, held, directory=False, read_control=True, snapshot_reader=True,
            )
            if identity.volume != owner.volume:
                raise ValueError("Windows TEST crash evidence crossed a volume boundary")
            acl.check(handle, protected=False)
            return handle, bytes(identity.file_id)

        # The receiver takes a Raw writer first. Pin it before even enumerating
        # files, so an active receiver cannot be mistaken for an interrupted one.
        raw = hold("1.raw")
        names = {entry.name for entry in stream.iterdir()}
        if names - limits.keys() or _CRASH_REQUIRED.keys() - names:
            raise ValueError("Windows TEST crash evidence requires the exact files and a WAL")
        handles = {"1.raw": raw}
        for name in limits:
            if name != "1.raw" and name in names:
                handles[name] = hold(name)
        ids = tuple((name, identity) for name, (_handle, identity) in handles.items())
        if len({identity for _, identity in ids}) != len(ids):
            raise ValueError("Windows TEST crash evidence file identities are not distinct")
        lengths = {name: api.snapshot_length(handle, limits[name]) for name, (handle, _) in handles.items()}
        files = tuple((name, api.read_snapshot(handle, lengths[name])) for name, (handle, _) in handles.items())
        if {entry.name for entry in stream.iterdir()} != names:
            raise ValueError("Windows TEST crash evidence inventory changed while reading")
        return WindowsTestCrashSnapshot(owner.volume, owner.stream_id, ids, files)


@contextmanager
def _open_private_windows_test_closed_receipt_view(
    root: Path, scope: str, *, syslog_identity: tuple[WindowsCaptureProbe, WindowsCaptureProbe] | None = None,
    expected_sha256: tuple[str, str] | None = None,
) -> Iterator[tuple[bytes, sqlite3.Connection, tuple[str, str] | None]]:
    """Pin the ordinary closed TEST files without creating or recovering anything.

    This is a local read view, not seal verification or transfer authority.
    Consume it within the context and validate the entire sealed receipt inventory
    before publishing a projection. Crash WAL and unknown content fail closed.
    """
    _, stream = _test_paths(root, scope, None)
    raw_name, index_name = "1.raw", "receipts.sqlite3"
    expected_names = {raw_name, index_name}
    with probe_private_windows_capture(root, scope) as owner, ExitStack() as held:
        api, acl = _Win32(), _PrivateCaptureAcl()

        def hold(name: str):
            handle, identity = api.open_checked(
                stream / name, held, directory=False, read_control=True, snapshot_reader=True,
            )
            if identity.volume != owner.volume:
                raise ValueError("Windows closed TEST receipt evidence crossed a volume boundary")
            acl.check(handle, protected=False)
            return handle, bytes(identity.file_id)

        def verify_inventory():
            if {entry.name for entry in stream.iterdir()} != expected_names:
                raise ValueError("Windows closed TEST receipt requires exact Raw/index without sidecars")

        # The ordinary writer takes Raw exclusively first; a read view must
        # exclude that writer before even examining the SQLite file inventory.
        raw_handle, raw_id = hold(raw_name)
        verify_inventory()
        index_handle, index_id = hold(index_name)
        if raw_id == index_id or owner.stream_id in {raw_id, index_id}:
            raise ValueError("Windows closed TEST receipt file identities are not distinct")
        if syslog_identity is not None and syslog_identity != (
            WindowsCaptureProbe(owner.volume, owner.stream_id, raw_id),
            WindowsCaptureProbe(owner.volume, owner.stream_id, index_id),
        ):
            raise ValueError("Windows TEST Syslog enrolled file identity changed")
        raw_length = api.snapshot_length(raw_handle, 16 * 1024 * 1024)
        index_length = api.snapshot_length(index_handle, 32 * 1024 * 1024)
        if not raw_length or not index_length:
            raise ValueError("Windows closed TEST receipt Raw and index must already exist")
        verify_inventory()
        raw = api.read_snapshot(raw_handle, raw_length)
        digests = None
        if syslog_identity is not None:
            index_hash = sha256()
            for block in api.snapshot_chunks(index_handle, index_length):
                index_hash.update(block)
            digests = sha256(raw).hexdigest(), index_hash.hexdigest()
        if expected_sha256 is not None and digests != expected_sha256:
            raise ValueError("Windows closed TEST Syslog pair content pin mismatch")
        # Both source handles remain held without write/delete sharing across
        # SQLite access. Immutable mode is allowed only for this closed pair.
        with _connect_closed_receipt_index(stream / index_name, syslog=syslog_identity is not None) as db:
            yield raw, db, digests
        verify_inventory()
        if (
            api.snapshot_length(raw_handle, raw_length) != raw_length
            or api.snapshot_length(index_handle, index_length) != index_length
        ):
            raise ValueError("Windows closed TEST receipt evidence changed while reading")


@contextmanager
def _connect_closed_receipt_index(path: Path, *, syslog: bool) -> Iterator[sqlite3.Connection]:
    """SQLite half of the closed-pair reader; caller must already exclude writers and sidecars."""
    uri = path.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.0)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        _restrict_closed_receipt_index(db, syslog=syslog)
        yield db


def _restrict_closed_receipt_index(db: sqlite3.Connection, *, syslog: bool) -> None:
    read_actions = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
    if syslog:
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 256 * 1024)

    def authorize(action, first, second, database, _origin):
        if action in read_actions:
            return sqlite3.SQLITE_OK
        if syslog and action == sqlite3.SQLITE_PRAGMA and database == "main" and (
            (first, second) in {
                ("table_list", None), ("table_xinfo", "test_syslog_segment"),
                ("table_xinfo", "test_syslog_receipt"), ("quick_check", "1"),
            }
        ):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    db.set_authorizer(authorize)


@contextmanager
def open_private_windows_test_closed_heartbeat_view(root: Path, scope: str):
    with _open_private_windows_test_closed_receipt_view(root, scope) as (raw, db, _):
        yield raw, db
