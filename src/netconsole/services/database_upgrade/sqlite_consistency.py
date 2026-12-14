from __future__ import annotations

import hashlib
import gc
import os
import sqlite3
import ctypes
import json
import struct
from ctypes import wintypes
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable


SQLITE_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
SQLITE_WAL_MAGIC = {0x377F0682, 0x377F0683}
ERROR_MORE_DATA = 234
ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33


def _file_evidence(path: Path) -> dict[str, Any]:
    """Hash a file and verify that its metadata did not change while hashing."""

    if not path.exists():
        return {"path": str(path), "exists": False}
    before = path.stat()
    digest = sha256_file(path)
    after = path.stat()
    return {
        "path": str(path),
        "exists": True,
        "size_bytes": after.st_size,
        "mtime_ns": after.st_mtime_ns,
        "ctime_ns": after.st_ctime_ns,
        "nlink": after.st_nlink,
        "sha256": digest,
        "changed_while_hashing": (
            before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_ctime_ns != after.st_ctime_ns
        ),
    }


def _database_file_evidence(path: Path) -> dict[str, Any]:
    files = {"database": _file_evidence(path)}
    for suffix in SQLITE_SIDECAR_SUFFIXES:
        files[suffix[1:]] = _file_evidence(path.with_name(path.name + suffix))
    return files


def _consistency_fingerprint(files: dict[str, Any]) -> str:
    """Fingerprint SQLite content and transactional sidecars, not SHM cache metadata."""

    stable_files = {name: value for name, value in files.items() if name != "shm"}
    return hashlib.sha256(
        json.dumps(stable_files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _wal_evidence(path: Path) -> dict[str, Any]:
    evidence = {"status": "ABSENT", "frame_count": 0}
    if not path.is_file():
        return evidence
    size = path.stat().st_size
    evidence["size_bytes"] = size
    if size == 0:
        evidence["status"] = "EMPTY"
        return evidence
    if size < 32:
        return {**evidence, "status": "INVALID_HEADER"}
    with path.open("rb") as handle:
        header = handle.read(32)
    magic, version, page_size = struct.unpack(">III", header[:12])
    if magic not in SQLITE_WAL_MAGIC or version != 3007000:
        return {
            **evidence,
            "status": "INVALID_HEADER",
            "magic": f"0x{magic:08x}",
            "version": version,
        }
    page_size = 65536 if page_size == 1 else page_size
    if page_size < 512 or page_size > 65536 or page_size & (page_size - 1):
        return {**evidence, "status": "INVALID_PAGE_SIZE", "page_size": page_size}
    frame_size = 24 + page_size
    payload = size - 32
    if payload % frame_size:
        return {
            **evidence,
            "status": "INVALID_FRAME_LENGTH",
            "page_size": page_size,
            "frame_size": frame_size,
        }
    return {
        **evidence,
        "status": "VALID",
        "page_size": page_size,
        "frame_size": frame_size,
        "frame_count": payload // frame_size,
    }


class _RmUniqueProcess(ctypes.Structure):
    _fields_ = [
        ("process_id", wintypes.DWORD),
        ("process_start_time", wintypes.FILETIME),
    ]


class _RmProcessInfo(ctypes.Structure):
    _fields_ = [
        ("process", _RmUniqueProcess),
        ("app_name", wintypes.WCHAR * 256),
        ("service_name", wintypes.WCHAR * 64),
        ("application_type", wintypes.DWORD),
        ("app_status", wintypes.DWORD),
        ("terminal_session_id", wintypes.DWORD),
        ("restartable", wintypes.BOOL),
        ("session_key", wintypes.WCHAR * 64),
    ]


def _restart_manager_handles(paths: list[Path]) -> dict[str, Any]:
    if os.name != "nt":
        return {"status": "UNSUPPORTED_PLATFORM", "processes": []}
    try:
        manager = ctypes.WinDLL("rstrtmgr", use_last_error=True)
        manager.RmStartSession.argtypes = [
            ctypes.POINTER(wintypes.DWORD),
            wintypes.DWORD,
            wintypes.LPWSTR,
        ]
        manager.RmRegisterResources.argtypes = [
            wintypes.DWORD,
            wintypes.UINT,
            ctypes.POINTER(wintypes.LPCWSTR),
            wintypes.UINT,
            ctypes.c_void_p,
            wintypes.UINT,
            ctypes.POINTER(wintypes.LPCWSTR),
        ]
        manager.RmGetList.argtypes = [
            wintypes.DWORD,
            ctypes.POINTER(wintypes.UINT),
            ctypes.POINTER(wintypes.UINT),
            ctypes.POINTER(_RmProcessInfo),
            ctypes.POINTER(wintypes.DWORD),
        ]
        manager.RmEndSession.argtypes = [wintypes.DWORD]
        session = wintypes.DWORD()
        session_key = ctypes.create_unicode_buffer(33)
        result = manager.RmStartSession(ctypes.byref(session), 0, session_key)
        if result:
            return {"status": "UNKNOWN", "error": f"RmStartSession:{result}", "processes": []}
        try:
            names = [str(path) for path in paths if path.exists()]
            resources = (wintypes.LPCWSTR * len(names))(*names)
            result = manager.RmRegisterResources(
                session,
                len(names),
                resources,
                0,
                None,
                0,
                None,
            )
            if result:
                return {"status": "UNKNOWN", "error": f"RmRegisterResources:{result}", "processes": []}
            needed = wintypes.UINT()
            count = wintypes.UINT()
            reasons = wintypes.DWORD()
            result = manager.RmGetList(
                session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons)
            )
            if result not in (0, ERROR_MORE_DATA):
                return {"status": "UNKNOWN", "error": f"RmGetList:{result}", "processes": []}
            if not needed.value:
                return {"status": "PASS", "processes": []}
            affected = (_RmProcessInfo * needed.value)()
            count = wintypes.UINT(needed.value)
            result = manager.RmGetList(
                session,
                ctypes.byref(needed),
                ctypes.byref(count),
                affected,
                ctypes.byref(reasons),
            )
            if result:
                return {"status": "UNKNOWN", "error": f"RmGetList:{result}", "processes": []}
            processes = [
                {
                    "pid": int(item.process.process_id),
                    "name": str(item.app_name),
                    "service": str(item.service_name),
                }
                for item in affected[: count.value]
            ]
            return {
                "status": "BLOCKED_ACTIVE_HANDLE" if processes else "PASS",
                "processes": processes,
            }
        finally:
            manager.RmEndSession(session)
    except (AttributeError, OSError, ctypes.ArgumentError) as exc:
        return {"status": "UNKNOWN", "error": f"{type(exc).__name__}: {exc}", "processes": []}


def _exclusive_file_probe(path: Path) -> dict[str, Any]:
    if os.name != "nt":
        return {"status": "UNSUPPORTED_PLATFORM", "path": str(path)}
    if not path.exists():
        return {"status": "ABSENT", "path": str(path)}
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
        invalid = wintypes.HANDLE(-1).value
        if handle == invalid:
            error = ctypes.get_last_error()
            status = (
                "BLOCKED_ACTIVE_HANDLE"
                if error in {ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION}
                else "UNKNOWN"
            )
            return {"status": status, "path": str(path), "error": error}
        kernel32.CloseHandle(handle)
        return {"status": "PASS", "path": str(path)}
    except (AttributeError, OSError, ctypes.ArgumentError) as exc:
        return {"status": "UNKNOWN", "path": str(path), "error": f"{type(exc).__name__}: {exc}"}


def probe_sqlite_handles(paths: Iterable[Path]) -> dict[str, Any]:
    """Read-only best-effort proof that no process currently holds SQLite files."""

    checked = [path for path in paths if path.exists()]
    exclusive = [_exclusive_file_probe(path) for path in checked]
    exclusive_blocked = any(
        item["status"] == "BLOCKED_ACTIVE_HANDLE" for item in exclusive
    )
    exclusive_unknown = any(item["status"] == "UNKNOWN" for item in exclusive)
    restart_manager = (
        _restart_manager_handles(checked)
        if exclusive_blocked or exclusive_unknown
        else {"status": "NOT_RUN", "reason": "exclusive file probes passed", "processes": []}
    )
    if exclusive_blocked or restart_manager.get("status") == "BLOCKED_ACTIVE_HANDLE":
        status = "BLOCKED_ACTIVE_HANDLE"
    elif exclusive_unknown or restart_manager.get("status") == "UNKNOWN":
        status = "UNKNOWN_HANDLE_PROBE"
    elif any(item["status"] == "UNSUPPORTED_PLATFORM" for item in exclusive):
        status = "UNKNOWN_HANDLE_PROBE"
    else:
        status = "PASS"
    return {
        "status": status,
        "checked_paths": [str(path) for path in checked],
        "exclusive_open": exclusive,
        "restart_manager": restart_manager,
    }


def _read_only_state(path: Path, *, immutable: bool) -> dict[str, Any]:
    query = "mode=ro" + ("&immutable=1" if immutable else "")
    uri = f"{path.resolve().as_uri()}?{query}"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as connection:
        connection.execute("PRAGMA query_only=ON")
        journal_mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0]).casefold()
        quick_check = str(connection.execute("PRAGMA quick_check").fetchone()[0])
        integrity_check = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
        foreign_key_violations = [
            list(row) for row in connection.execute("PRAGMA foreign_key_check")
        ]
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        table_counts = {}
        schema_sql = []
        for table in tables:
            if table == "sqlite_sequence":
                continue
            quoted = '"' + table.replace('"', '""') + '"'
            table_counts[table] = int(connection.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0])
        schema_sql = [
            str(row[0] or "")
            for row in connection.execute(
                "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name"
            )
        ]
        return {
            "journal_mode": journal_mode,
            "user_version": int(connection.execute("PRAGMA user_version").fetchone()[0]),
            "quick_check": quick_check,
            "integrity_check": integrity_check,
            "foreign_key_violations": foreign_key_violations,
            "tables": tables,
            "table_counts": table_counts,
            "schema_sha256": hashlib.sha256("\n".join(schema_sql).encode("utf-8")).hexdigest(),
            "immutable_read": immutable,
        }


def diagnose_sqlite(path: Path) -> dict[str, Any]:
    """Prove whether one SQLite source is safe for a logical read migration.

    This function never checkpoints, opens a writable SQLite connection, removes
    sidecars, or creates a migration copy.  A non-PASS result is a hard block.
    """

    path = path.expanduser().resolve()
    result: dict[str, Any] = {
        "path": str(path),
        "migration_status": "BLOCKED",
        "consistency_status": "BLOCKED",
        "sidecar_provenance": "ABSENT",
    }
    if not path.is_file() or path.stat().st_size <= 0:
        result["reason"] = "database is missing or empty"
        return result
    before = _database_file_evidence(path)
    paths = [path, *(path.with_name(path.name + suffix) for suffix in SQLITE_SIDECAR_SUFFIXES)]
    handle_before = probe_sqlite_handles(paths)
    result["files_before"] = before
    result["handle_probe_before"] = handle_before
    if handle_before["status"] != "PASS":
        result["reason"] = handle_before["status"]
        return result
    wal_path = path.with_name(path.name + "-wal")
    wal = _wal_evidence(wal_path)
    result["wal"] = wal
    if wal["status"] in {"INVALID_HEADER", "INVALID_PAGE_SIZE", "INVALID_FRAME_LENGTH"}:
        result["reason"] = "WAL structure is invalid"
        return result
    sidecars = {
        suffix[1:]: before[suffix[1:]]
        for suffix in SQLITE_SIDECAR_SUFFIXES
        if before[suffix[1:]]["exists"]
    }
    result["sidecars"] = sidecars
    result["sidecar_provenance"] = "UNKNOWN_PRESENT" if sidecars else "ABSENT"
    try:
        # An empty/stale WAL index is runtime cache, and a normal read-only
        # open may rebuild it.  Immutable mode prevents the diagnostic itself
        # from changing that cache; a WAL with frames still uses the WAL.
        with path.open("rb") as handle:
            header = handle.read(20)
        file_journal_mode = "wal" if len(header) >= 20 and header[18] == 2 and header[19] == 2 else ""
        state = _read_only_state(
            path,
            immutable=not wal["frame_count"],
        )
        if file_journal_mode == "wal":
            state["journal_mode"] = file_journal_mode
    except (OSError, sqlite3.Error) as exc:
        result["reason"] = f"database read failed: {type(exc).__name__}: {exc}"
        return result
    result.update(state)
    after = _database_file_evidence(path)
    handle_after = probe_sqlite_handles(paths)
    result["files_after"] = after
    result["handle_probe_after"] = handle_after
    if handle_after["status"] != "PASS":
        result["reason"] = handle_after["status"]
        return result
    if before != after or any(
        item.get("changed_while_hashing") for item in (*before.values(), *after.values())
    ):
        result["reason"] = "database or sidecar changed during diagnostic"
        result["consistency_status"] = "BLOCKED_SOURCE_CHANGED"
        return result
    if state["quick_check"] != "ok" or state["integrity_check"] != "ok":
        result["reason"] = "SQLite integrity check failed"
        result["consistency_status"] = "BLOCKED_INTEGRITY"
        return result
    if state["foreign_key_violations"]:
        result["reason"] = "SQLite foreign_key_check returned violations"
        result["consistency_status"] = "BLOCKED_FOREIGN_KEYS"
        return result
    journal = sidecars.get("journal")
    if journal:
        result["reason"] = "rollback journal is present; its transaction state is not proven"
        result["consistency_status"] = "BLOCKED_ROLLBACK_JOURNAL"
        return result
    if wal["status"] == "VALID" and state["journal_mode"] != "wal":
        result["reason"] = "WAL sidecar is present but journal_mode is not WAL"
        result["consistency_status"] = "BLOCKED_WAL_MODE_MISMATCH"
        return result
    if wal["status"] == "VALID":
        result["source_state"] = "VALID_WAL"
        result["migration_strategy"] = "LOGICAL_READ_INCLUDES_WAL"
    elif state["journal_mode"] == "wal":
        result["source_state"] = "WAL_NO_PENDING_FRAMES"
        result["migration_strategy"] = "LOGICAL_READ"
    elif sidecars:
        result["source_state"] = "STALE_EMPTY_SIDECAR"
        result["migration_strategy"] = "LOGICAL_READ"
    else:
        result["source_state"] = "NORMAL_CLOSED"
        result["migration_strategy"] = "LOGICAL_READ"
    result["consistency_status"] = "PASS"
    result["migration_status"] = "PASS"
    result["consistency_fingerprint"] = _consistency_fingerprint(before)
    result["runtime_cache_fingerprint"] = hashlib.sha256(
        json.dumps(before.get("shm"), sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return result


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checkpoint_wal(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.stat().st_size <= 0:
        return {"status": "NOT_PRESENT", "busy": 0, "log_frames": 0, "checkpointed_frames": 0}
    connection: sqlite3.Connection | None = None
    checkpoint_result: tuple[int, int, int] = (0, 0, 0)
    journal_mode = ""
    try:
        connection = sqlite3.connect(path, timeout=30)
        connection.execute("PRAGMA busy_timeout = 30000")
        row = connection.execute("PRAGMA wal_checkpoint(FULL)").fetchone() or (0, 0, 0)
        checkpoint_result = tuple(int(row[index] or 0) for index in range(3))
        busy, log_frames, checkpointed_frames = checkpoint_result
        if busy:
            raise RuntimeError(f"SQLite WAL checkpoint 未完成：busy={busy}")
        # TRUNCATE keeps the database's configured journal mode intact while
        # ensuring WAL frames are not left beside a file that will be copied.
        truncate_row = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() or (0, 0, 0)
        truncate_busy = int(truncate_row[0] or 0)
        if truncate_busy:
            raise RuntimeError(f"SQLite WAL truncate checkpoint 未完成：busy={truncate_busy}")
        mode_row = connection.execute("PRAGMA journal_mode").fetchone()
        journal_mode = str(mode_row[0] if mode_row else "").casefold()
    finally:
        if connection is not None:
            connection.close()
            gc.collect()
    wal_path = path.with_name(path.name + "-wal")
    shm_path = path.with_name(path.name + "-shm")
    wal_size = wal_path.stat().st_size if wal_path.exists() else 0
    if wal_size:
        raise RuntimeError(f"SQLite WAL checkpoint 后仍有未清理数据：{wal_path.name} ({wal_size} bytes)")
    # These are runtime sidecars, never part of a database backup. They may
    # remain as zero-length files on Windows after the last connection closes.
    wal_sidecar = _try_remove_runtime_sidecar(wal_path)
    # SQLite's shared-memory file can remain locked by the Windows VFS even
    # after the last Python connection is closed. It is runtime state, not
    # database content, so retaining it is safe when Windows refuses unlink.
    shm_sidecar = _try_remove_runtime_sidecar(shm_path, tolerate_in_use=True)
    return {
        "status": "OK",
        "busy": checkpoint_result[0],
        "log_frames": checkpoint_result[1],
        "checkpointed_frames": checkpoint_result[2],
        "journal_mode": journal_mode,
        "wal_sidecar": wal_sidecar,
        "shm_sidecar": shm_sidecar,
    }


def _try_remove_runtime_sidecar(path: Path, *, tolerate_in_use: bool = False) -> str:
    """清理已无数据的 SQLite 运行侧车；Windows 句柄暂未释放时保留空文件。"""

    if not path.exists():
        return "absent"
    try:
        path.unlink()
        return "cleared"
    except OSError:
        try:
            size = path.stat().st_size
        except OSError:
            if tolerate_in_use:
                return "retained_in_use"
            raise
        if size > 0 and not tolerate_in_use:
            raise
        return "retained_in_use" if tolerate_in_use else "retained_empty_in_use"


def sqlite_backup(source: Path, destination: Path) -> None:
    if not source.is_file() or source.stat().st_size <= 0:
        raise ValueError("源 SQLite 数据库不存在或为空")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{os.getpid()}.tmp")
    temporary.unlink(missing_ok=True)
    source_connection: sqlite3.Connection | None = None
    target_connection: sqlite3.Connection | None = None
    try:
        source_connection = sqlite3.connect(source, timeout=30)
        source_connection.execute("PRAGMA busy_timeout = 30000")
        target_connection = sqlite3.connect(temporary)
        source_connection.backup(target_connection)
        target_connection.commit()
        target_connection.close()
        target_connection = None
        with temporary.open("rb") as handle:
            handle.seek(0, 2)
            if handle.tell() <= 0:
                raise ValueError("SQLite Backup API 生成了空数据库")
        os.replace(temporary, destination)
    finally:
        if target_connection is not None:
            target_connection.close()
        if source_connection is not None:
            source_connection.close()
        temporary.unlink(missing_ok=True)


def validate_sqlite(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "path": str(path),
        "exists": path.is_file(),
        "size_bytes": path.stat().st_size if path.is_file() else 0,
        "sha256": sha256_file(path) if path.is_file() and path.stat().st_size > 0 else "",
        "quick_check": "missing",
        "integrity_check": "missing",
        "schema_version": "unknown",
        "parser_version": "unknown",
        "page_count": 0,
        "page_size": 0,
        "freelist_count": 0,
        "table_names": [],
        "index_names": [],
        "source_file_count": 0,
        "session_count": 0,
        "link_record_count": 0,
        "switch_event_count": 0,
        "rssi_record_count": 0,
        "valid": False,
        "error": "",
    }
    if not result["exists"] or not result["size_bytes"]:
        result["error"] = "数据库不存在或为空"
        return result
    connection: sqlite3.Connection | None = None
    try:
        uri = f"{path.resolve().as_uri()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=30)
        connection.execute("PRAGMA query_only = ON")
        result["quick_check"] = str(connection.execute("PRAGMA quick_check").fetchone()[0])
        result["integrity_check"] = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
        result["page_count"] = int(connection.execute("PRAGMA page_count").fetchone()[0] or 0)
        result["page_size"] = int(connection.execute("PRAGMA page_size").fetchone()[0] or 0)
        result["freelist_count"] = int(connection.execute("PRAGMA freelist_count").fetchone()[0] or 0)
        result["table_names"] = sorted(
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        )
        result["index_names"] = sorted(
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()
        )
        for table in ("schema_meta", "meta"):
            try:
                row = connection.execute(
                    f"SELECT value FROM {table} WHERE key IN ('schema_version', 'schema_' || 'version') LIMIT 1"
                ).fetchone()
            except sqlite3.Error:
                continue
            if row:
                result["schema_version"] = str(row[0] or "unknown")
                break
        if "meta" in result["table_names"]:
            parser_row = connection.execute("SELECT value FROM meta WHERE key = 'parser_version' LIMIT 1").fetchone()
            if parser_row:
                result["parser_version"] = str(parser_row[0] or "unknown")
        count_tables = {
            "source_file_count": "source_files",
            "session_count": "mesh_sessions",
            "link_record_count": "mesh_links",
            "switch_event_count": "switch_events",
            "rssi_record_count": "rssi_stats",
        }
        for field, table in count_tables.items():
            if table in result["table_names"]:
                result[field] = int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] or 0)
        result["valid"] = result["quick_check"] == "ok" and result["integrity_check"] == "ok"
    except sqlite3.Error as exc:
        result["error"] = str(exc)
    finally:
        if connection is not None:
            connection.close()
    return result


def fsync_file(path: Path) -> None:
    # Windows rejects FlushFileBuffers for a descriptor opened without write access.
    with path.open("r+b") as handle:
        handle.flush()
        os.fsync(handle.fileno())
