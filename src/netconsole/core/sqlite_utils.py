from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, TypeVar

from netconsole.core.fit_ap_serial_identity import (
    fit_ap_serial_identity_key,
)
from netconsole.core.performance_profiling import ProfilingConnection


DEFAULT_SQLITE_TIMEOUT_SECONDS = 30.0
DEFAULT_SQLITE_BUSY_TIMEOUT_MS = 10_000

T = TypeVar("T")


class SqliteIntegrityError(RuntimeError):
    """Raised when a read-only SQLite integrity probe cannot complete."""


def check_sqlite_integrity(path: str | Path) -> bool:
    """Run a read-only quick check and close the connection before returning."""

    database_path = Path(path)
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(
            f"file:{database_path.as_posix()}?mode=ro", uri=True
        )
        result = connection.execute("PRAGMA quick_check").fetchone()
    except (OSError, sqlite3.DatabaseError) as exc:
        raise SqliteIntegrityError(str(exc)) from exc
    finally:
        if connection is not None:
            connection.close()
    return bool(result and str(result[0]).casefold() == "ok")


def connect_sqlite(
    path: str | Path,
    *,
    timeout: float = DEFAULT_SQLITE_TIMEOUT_SECONDS,
    busy_timeout_ms: int = DEFAULT_SQLITE_BUSY_TIMEOUT_MS,
    row_factory: bool = True,
    foreign_keys: bool = False,
    temp_store_memory: bool = False,
    synchronous_normal: bool = False,
) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=timeout, factory=ProfilingConnection)
    if row_factory:
        conn.row_factory = sqlite3.Row
    configure_sqlite_connection(
        conn,
        busy_timeout_ms=busy_timeout_ms,
        foreign_keys=foreign_keys,
        temp_store_memory=temp_store_memory,
        synchronous_normal=synchronous_normal,
    )
    return conn


def configure_sqlite_connection(
    conn: sqlite3.Connection,
    *,
    busy_timeout_ms: int = DEFAULT_SQLITE_BUSY_TIMEOUT_MS,
    foreign_keys: bool = False,
    temp_store_memory: bool = False,
    synchronous_normal: bool = False,
) -> None:
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    if synchronous_normal:
        # Opt-in per connection (WAL databases only): commits stop paying a
        # full fsync each, at the cost of the last transactions on OS crash.
        # The repository-wide default stays SQLite FULL.
        conn.execute("PRAGMA synchronous = NORMAL")
    if foreign_keys:
        conn.execute("PRAGMA foreign_keys = ON")
    if temp_store_memory:
        conn.execute("PRAGMA temp_store = MEMORY")
    conn.create_function(
        "netconsole_fit_ap_serial_identity",
        1,
        lambda value: fit_ap_serial_identity_key(value) or None,
        deterministic=True,
    )


def initialize_sqlite_wal(conn: sqlite3.Connection) -> None:
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    except sqlite3.OperationalError:
        pass


def run_sqlite_with_retry(fn: Callable[[], T], *, attempts: int = 5, delay: float = 0.15) -> T:
    last_exc: sqlite3.OperationalError | None = None
    for index in range(max(1, attempts)):
        try:
            return fn()
        except sqlite3.OperationalError as exc:
            if "database is locked" not in str(exc).lower():
                raise
            last_exc = exc
            time.sleep(delay * (index + 1))
    if last_exc is not None:
        raise last_exc
    return fn()


def is_sqlite_locked_error(exc: BaseException) -> bool:
    return isinstance(exc, sqlite3.OperationalError) and "database is locked" in str(exc).lower()


_SCHEMA_PROBE_CACHE: dict[tuple[str, int, str], Any] = {}
_SCHEMA_PROBE_CACHE_LOCK = threading.Lock()
_SCHEMA_PROBE_CACHE_LIMIT = 64


def schema_cache_key(conn: sqlite3.Connection) -> tuple[str, int]:
    """Cache key for schema-shape probes: database file + schema_version.

    ``PRAGMA schema_version`` increments on every DDL change, so a cached
    probe result can never outlive the schema it observed, in any connection.
    """

    version = conn.execute("PRAGMA schema_version").fetchone()[0]
    database_file = ""
    for row in conn.execute("PRAGMA database_list").fetchall():
        if str(row[1]) == "main":
            database_file = str(row[2] or "")
            break
    try:
        resolved = str(Path(database_file).resolve()) if database_file else ""
    except OSError:
        resolved = database_file
    return (resolved, int(version))


def cached_schema_probe(conn: sqlite3.Connection, probe_name: str, probe: Callable[[], T]) -> T:
    """Run ``probe`` once per (database file, schema_version, probe); reuse after."""

    key = (*schema_cache_key(conn), probe_name)
    with _SCHEMA_PROBE_CACHE_LOCK:
        if key in _SCHEMA_PROBE_CACHE:
            return _SCHEMA_PROBE_CACHE[key]
    value = probe()
    with _SCHEMA_PROBE_CACHE_LOCK:
        if len(_SCHEMA_PROBE_CACHE) >= _SCHEMA_PROBE_CACHE_LIMIT:
            _SCHEMA_PROBE_CACHE.clear()
        _SCHEMA_PROBE_CACHE[key] = value
    return value
