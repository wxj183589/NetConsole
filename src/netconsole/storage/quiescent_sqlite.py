"""Bounded read access to a single explicitly selected, quiescent SQLite database."""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Callable
from contextlib import ExitStack, closing
from pathlib import Path
from typing import TypeVar

_T = TypeVar("_T")
_SIDECARS = ("-wal", "-journal", "-shm")
_Stamp = tuple[int, int, int, int, int, int]


class QuiescentSqliteError(ValueError):
    """The path, file state, or sharing mode cannot support an immutable read."""


def _database_path(value: str | Path) -> Path:
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or path == path.parent:
        raise QuiescentSqliteError(f"an explicit absolute database path is required: {path}")
    if os.name == "nt" and (
        path.anchor.startswith("\\")
        or any(":" in part or part.endswith((" ", ".")) for part in path.parts[1:])
    ):
        raise QuiescentSqliteError(f"a local Windows database path without aliases is required: {path}")
    return path


def _metadata(path: Path, *, directory: bool) -> os.stat_result:
    metadata = path.lstat()
    if stat.S_ISLNK(metadata.st_mode) or (
        getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise QuiescentSqliteError(f"symlink or reparse point is not allowed: {path}")
    if directory and not stat.S_ISDIR(metadata.st_mode):
        raise QuiescentSqliteError(f"expected a real directory: {path}")
    if not directory and (not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1):
        raise QuiescentSqliteError(f"expected a regular database object without hard links: {path}")
    return metadata


def _snapshot(path: Path, *, windows: bool) -> dict[Path, _Stamp]:
    for parent in reversed(path.parents):
        _metadata(parent, directory=True)
    members = (path, *(path.with_name(path.name + suffix) for suffix in _SIDECARS))
    snapshot: dict[Path, _Stamp] = {}
    for member, suffix in zip(members, ("", *_SIDECARS), strict=True):
        try:
            metadata = _metadata(member, directory=False)
        except FileNotFoundError:
            if not suffix:
                raise
            continue
        if suffix and metadata.st_size and (suffix != "-shm" or not windows):
            raise QuiescentSqliteError(f"SQLite sidecar blocks immutable read: {member.name}")
        snapshot[member] = (
            metadata.st_dev, metadata.st_ino, metadata.st_nlink,
            metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns,
        )
    return snapshot


def _hold_windows_read_pins(path: Path, members: dict[Path, _Stamp], stack: ExitStack) -> None:
    from netconsole.storage.v2_windows_capture_probe import _Win32

    api = _Win32()
    try:
        for parent in reversed(path.parents):
            api.open_checked(parent, stack, directory=True)
        for member in members:
            api.open_checked(member, stack, directory=False, snapshot_reader=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) in {32, 33}:
            raise QuiescentSqliteError(f"active writer or sharing conflict: {path.name}") from exc
        raise QuiescentSqliteError(f"cannot hold Windows read pins: {path.name}: {exc}") from exc
    except ValueError as exc:
        raise QuiescentSqliteError(f"unsafe Windows database path: {path.name}: {exc}") from exc


def _authorizer(action: int, *_args: str | None) -> int:
    return sqlite3.SQLITE_DENY if action in {sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH} else sqlite3.SQLITE_OK


def read_quiescent_sqlite(path: str | Path, reader: Callable[[sqlite3.Connection], _T]) -> _T:
    """Return a trusted reader's materialized result after rechecking the database.

    The caller selects and authorizes the absolute path and must stop writers
    before inspection. Windows holds directory pins and denies write/delete
    sharing on the main file and every present sidecar. A non-empty WAL or
    rollback journal always blocks the read. Non-empty SHM is allowed only
    with the Windows pins. Elsewhere this requires externally stopped writers
    and verifies observed metadata stability. The connection closes before
    results are returned. This provides no cross-database transaction.
    """
    target = _database_path(path)
    windows = os.name == "nt"
    before = _snapshot(target, windows=windows)
    with ExitStack() as handles:
        try:
            if windows:
                _hold_windows_read_pins(target, before, handles)
                if _snapshot(target, windows=windows) != before:
                    raise QuiescentSqliteError(f"database or sidecar changed before read: {target.name}")
            uri = f"{target.as_uri()}?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
                connection.execute("PRAGMA query_only=ON")
                connection.execute("PRAGMA temp_store=MEMORY")
                connection.execute("PRAGMA trusted_schema=OFF")
                connection.set_authorizer(_authorizer)
                result = reader(connection)
            after = _snapshot(target, windows=windows)
        except FileNotFoundError as exc:
            raise QuiescentSqliteError(f"database disappeared during read: {target.name}") from exc
        if after != before:
            raise QuiescentSqliteError(f"database or sidecar changed during read: {target.name}")
    return result
