"""Preflight and rehearse an isolated Ground v16 Syslog candidate migration."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import stat
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from netconsole.core.test_storage import safe_path
from scripts.maintenance.rehearse_legacy_site_ground import (
    _ground_relative_path,
    _ground_version,
)
from scripts.maintenance.rehearse_legacy_site_tasks import (
    MigrationBlocked,
    _check_integrity,
    _isolated_paths,
    _open_owned_candidate,
    _open_snapshot,
    _quoted,
)
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)


IDENTITY_FIELDS = ("device_uuid", "device_id", "train_id", "mr_role")
EVENT_RAW_FIELDS = (*IDENTITY_FIELDS, "receive_time", "source_ip")
MIGRATION_TABLES = (
    ("ground_unattended_raw_files", ("file_id",), "data_type = 'syslog'"),
    ("ground_unattended_wmesh_events", ("id",), "1 = 1"),
    ("ground_unattended_syslog_position_states", ("site_id", "device_uuid"), "1 = 1"),
    ("ground_unattended_radio_interface_states", ("site_id", "device_uuid", "interface_name"), "1 = 1"),
    ("ground_unattended_mr_runtime_states", ("site_id", "device_uuid"), "1 = 1"),
    ("ground_unattended_radio_correlations", ("correlation_id",), "1 = 1"),
    ("ground_unattended_syslog_config_audits", ("audit_id",), "1 = 1"),
)


class _RawFileCorrupt(MigrationBlocked):
    """A registered raw file is damaged, while its SQLite index remains usable."""


def _copy_raw_file(source: Path, candidate: Path, entry: sqlite3.Row) -> None:
    destination = safe_path(candidate / entry["relative_path"])
    temporary = safe_path(destination.with_name(destination.name + ".migration-part"))
    expected = (entry["size_bytes"], entry["sha256"])
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if not destination.is_file() or destination.stat().st_nlink != 1:
            raise MigrationBlocked("候选 Raw 不是独立普通文件")
        if _file_digest(destination) != expected:
            raise MigrationBlocked("候选 Raw 已存在且摘要不匹配")
        return
    if temporary.exists() and (not temporary.is_file() or temporary.stat().st_nlink != 1):
        raise MigrationBlocked("候选 Raw 临时文件归属无效")
    digest = hashlib.sha256()
    size = 0
    with source.open("rb") as reader, temporary.open("wb") as writer:
        for block in iter(lambda: reader.read(1024 * 1024), b""):
            writer.write(block)
            digest.update(block)
            size += len(block)
        writer.flush()
        os.fsync(writer.fileno())
    if (size, digest.hexdigest()) != expected:
        temporary.unlink(missing_ok=True)
        raise MigrationBlocked("迁移时 Raw 来源与登记摘要不一致")
    os.replace(temporary, destination)
    if _file_digest(source) != expected:
        raise MigrationBlocked("迁移过程中 Raw 来源发生变化")


def _file_digest(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
    return size, digest.hexdigest()


def _copy_table_batch(
    source: sqlite3.Connection, target: sqlite3.Connection, table: str, keys: tuple[str, ...],
    fields: tuple[str, ...], site_id: str, batch_size: int,
) -> bool:
    checkpoint = target.execute(
        "SELECT last_key FROM isolated_migration_progress WHERE table_name = ?", (table,)
    ).fetchone()
    cursor = tuple(json.loads(checkpoint[0])) if checkpoint else None
    key_sql = ", ".join(map(_quoted, keys))
    field_sql = ", ".join(map(_quoted, fields))
    predicate = "site_id = ? AND " + next(item[2] for item in MIGRATION_TABLES if item[0] == table)
    query = f"SELECT {field_sql} FROM {_quoted(table)} WHERE {predicate}"
    params: list[object] = [site_id]
    if cursor is not None:
        query += f" AND ({key_sql}) > ({', '.join('?' for _ in keys)})"
        params.extend(cursor)
    query += f" ORDER BY {key_sql} LIMIT ?"
    rows = source.execute(query, (*params, batch_size)).fetchall()
    if not rows:
        return False
    with target:
        target.execute("BEGIN IMMEDIATE")
        placeholders = ", ".join("?" for _ in fields)
        target.executemany(
            f"INSERT INTO {_quoted(table)} ({field_sql}) VALUES ({placeholders})", rows
        )
        last_key = tuple(rows[-1][fields.index(key)] for key in keys)
        target.execute(
            "INSERT INTO isolated_migration_progress VALUES (?, ?) "
            "ON CONFLICT(table_name) DO UPDATE SET last_key=excluded.last_key",
            (table, json.dumps(last_key)),
        )
    return True


def _inspect_migration_tables(
    source: sqlite3.Connection, target: sqlite3.Connection
) -> dict[str, tuple[str, ...]]:
    selected = {}
    for table, keys, _ in MIGRATION_TABLES:
        source_columns = source.execute(f"PRAGMA table_xinfo({_quoted(table)})").fetchall()
        target_columns = target.execute(f"PRAGMA table_info({_quoted(table)})").fetchall()
        fields = tuple(row[1] for row in source_columns if row[6] == 0)
        primary_key = tuple(
            row[1] for row in sorted(source_columns, key=lambda row: row[5]) if row[5]
        )
        if primary_key != keys or set(fields) - {row[1] for row in target_columns}:
            raise MigrationBlocked(f"未识别的 Syslog 候选表结构：{table}")
        if any(field not in fields for field in keys) or "site_id" not in fields:
            raise MigrationBlocked(f"Syslog 候选表缺少稳定键或局点列：{table}")
        selected[table] = fields
    return selected


def _verify_migrated_rows(
    source: sqlite3.Connection,
    target: sqlite3.Connection,
    selected: dict[str, tuple[str, ...]],
    site_id: str,
) -> dict[str, int]:
    counts = {}
    for table, keys, filter_sql in MIGRATION_TABLES:
        fields = selected[table]
        field_sql = ", ".join(map(_quoted, fields))
        key_sql = ", ".join(map(_quoted, keys))
        where = "site_id = ? AND " + filter_sql
        query = f"SELECT {field_sql} FROM {_quoted(table)} WHERE {where} ORDER BY {key_sql}"
        left = source.execute(query, (site_id,))
        right = target.execute(query, (site_id,))
        count = 0
        while True:
            source_rows = left.fetchmany(500)
            target_rows = right.fetchmany(500)
            if source_rows != target_rows:
                raise MigrationBlocked(f"候选 Syslog 索引记录不一致：{table}")
            if not source_rows:
                break
            count += len(source_rows)
        counts[table] = count
    return counts


def _registered_file(root: Path, entry: sqlite3.Row) -> Path:
    relative = entry["relative_path"]
    if not isinstance(relative, str):
        raise MigrationBlocked("Syslog Raw 相对路径无效")
    posix = PurePosixPath(relative)
    windows = PureWindowsPath(relative)
    if (
        posix.as_posix() != relative
        or posix.suffix != ".ndjson"
        or posix.is_absolute()
        or windows.anchor
        or ".." in posix.parts
        or any(part.endswith((".", " ")) for part in posix.parts)
        or "\\" in relative
        or ":" in relative
        or windows.drive
    ):
        raise MigrationBlocked("Syslog Raw 相对路径无效")
    if (
        entry["status"] != "CLOSED"
        or entry["archive_status"] != "PENDING"
        or entry["compressed_path"] != ""
        or entry["gzip_path"] != ""
    ):
        raise MigrationBlocked("Syslog Raw 尚未封存或使用了未支持的归档格式")
    file_id = "raw_" + hashlib.sha256(relative.encode("utf-8")).hexdigest()[:32]
    if entry["file_id"] != file_id:
        raise MigrationBlocked("Syslog Raw 文件标识与相对路径不一致")
    path = safe_path(root / relative)
    info = path.stat()
    if not path.is_relative_to(root) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise MigrationBlocked("Syslog Raw 必须是隔离根内无额外硬链接的普通文件")
    return path


def _validate_record(data: bytes, entry: sqlite3.Row, number: int) -> dict:
    try:
        raw = json.loads(data.decode("utf-8"))
        if isinstance(raw, dict):
            timestamp = datetime.fromisoformat(raw["receive_time"])
            if (
                timestamp.utcoffset() is not None
                and raw.get("site_id") == entry["site_id"]
                and isinstance(raw.get("raw_text"), str)
                and all(
                    entry[key] in (None, "") or raw.get(key) == entry[key]
                    for key in IDENTITY_FIELDS
                )
            ):
                return raw
    except (ValueError, KeyError, TypeError):
        pass
    raise _RawFileCorrupt(f"Syslog Raw 第 {number} 行格式或业务归属不一致")


def _validate_file(connection: sqlite3.Connection, path: Path, entry: sqlite3.Row) -> int:
    events = connection.execute(
        """
        SELECT id, raw_line_number, run_id, device_uuid, device_id, train_id,
               mr_role, receive_time, source_ip
        FROM ground_unattended_wmesh_events
        WHERE site_id = ? AND raw_file_id = ?
        ORDER BY raw_line_number, id
        """,
        (entry["site_id"], entry["file_id"]),
    )
    event = next(events, None)
    count = matched = size = 0
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for count, line in enumerate(handle, 1):
            digest.update(line)
            size += len(line)
            raw = _validate_record(line, entry, count)
            if event is not None and event["raw_line_number"] == count:
                if event["run_id"] != entry["run_id"] or any(
                    raw.get(key) != event[key] for key in EVENT_RAW_FIELDS
                ):
                    raise MigrationBlocked(f"Syslog 事件 {event['id']} 与原文业务归属不一致")
                matched += 1
                event = next(events, None)
    if event is not None:
        raise MigrationBlocked(f"Syslog 事件 {event['id']} 原文行号越界或重复")
    if (count, size, digest.hexdigest()) != (
        entry["record_count"], entry["size_bytes"], entry["sha256"]
    ):
        raise _RawFileCorrupt("Syslog Raw 行数、字节数或 SHA-256 与登记不一致")
    return matched


def preflight_ground_syslog(run_root: Path, site_id: str, expected_sha256: str) -> dict:
    """Verify a sealed test snapshot and its directly registered Syslog raw evidence."""
    source, _ = _isolated_paths(
        run_root, site_id, _ground_relative_path, expected_sha256, 1, None
    )
    files = records = events = size = valid_files = 0
    run_ids: set[str] = set()
    paths: set[Path] = set()
    raw_diagnostics: list[dict[str, str]] = []
    with _open_snapshot(source, expected_sha256) as connection:
        _check_integrity(connection)
        if _ground_version(connection) != "16":
            raise MigrationBlocked("尚未支持该 Ground Schema 版本")
        connection.row_factory = sqlite3.Row
        orphan = connection.execute(
            """
            SELECT event.id FROM ground_unattended_wmesh_events AS event
            LEFT JOIN ground_unattended_raw_files AS raw ON raw.file_id = event.raw_file_id
            WHERE event.site_id IS NOT ? OR raw.file_id IS NULL
                OR raw.site_id IS NOT event.site_id OR raw.data_type IS NOT 'syslog'
                OR typeof(event.raw_line_number) <> 'integer' OR event.raw_line_number < 1
            LIMIT 1
            """,
            (site_id,),
        ).fetchone()
        if orphan is not None:
            raise MigrationBlocked(f"Syslog 事件 {orphan[0]} 的局点或原文引用无效")
        for entry in connection.execute(
            "SELECT * FROM ground_unattended_raw_files WHERE data_type = 'syslog' ORDER BY file_id"
        ):
            if entry["site_id"] != site_id:
                raise MigrationBlocked("Syslog Raw 局点不一致")
            try:
                path = _registered_file(source.parent, entry)
            except FileNotFoundError:
                raw_diagnostics.append({
                    "file_id": entry["file_id"],
                    "relative_path": entry["relative_path"],
                    "status": "MISSING",
                    "reason": "登记的 Syslog Raw 文件不存在",
                })
                files += 1
                records += entry["record_count"]
                size += entry["size_bytes"]
                if entry["run_id"]:
                    run_ids.add(entry["run_id"])
                continue
            if path in paths:
                raise MigrationBlocked("多个 Syslog Raw 登记指向同一文件")
            paths.add(path)
            try:
                events += _validate_file(connection, path, entry)
                valid_files += 1
            except FileNotFoundError:
                raw_diagnostics.append({
                    "file_id": entry["file_id"],
                    "relative_path": entry["relative_path"],
                    "status": "MISSING",
                    "reason": "校验期间 Syslog Raw 文件消失",
                })
            except (_RawFileCorrupt, OSError) as exc:
                raw_diagnostics.append({
                    "file_id": entry["file_id"],
                    "relative_path": entry["relative_path"],
                    "status": "CORRUPT",
                    "reason": str(exc),
                })
            files += 1
            records += entry["record_count"]
            size += entry["size_bytes"]
            if entry["run_id"]:
                run_ids.add(entry["run_id"])
    return {
        "status": "PARTIAL" if raw_diagnostics else "PASS",
        "preflight": "PASS",
        "scope": "ground-syslog-plain-ndjson",
        "site_id": site_id,
        "source_schema_version": "16",
        "source_sha256": expected_sha256,
        "raw_files": files,
        "validated_raw_files": valid_files,
        "raw_records": records,
        "raw_bytes": size,
        "linked_events": events,
        "referenced_run_ids": sorted(run_ids),
        "raw_diagnostics": raw_diagnostics,
        "candidate_status": "NOT RUN",
    }


def rehearse_ground_syslog(
    run_root: Path,
    site_id: str,
    expected_sha256: str,
    *,
    batch_size: int = 500,
    batch_limit: int | None = None,
) -> dict:
    """Build and verify an isolated, resumable Syslog candidate from TEST evidence."""
    preflight = preflight_ground_syslog(run_root, site_id, expected_sha256)
    source_path, target_path = _isolated_paths(
        run_root, site_id, _ground_relative_path, expected_sha256, batch_size, batch_limit
    )
    report = {
        **preflight,
        "status": "IN_PROGRESS",
        "candidate": str(target_path),
        "candidate_status": "IN_PROGRESS",
    }
    with _open_snapshot(source_path, expected_sha256) as source:
        source.row_factory = sqlite3.Row
        with _open_owned_candidate(
            target_path,
            source_path,
            expected_sha256,
            lambda path: GroundUnattendedRepository(path, site_id=site_id),
        ) as target:
            target.row_factory = sqlite3.Row
            with target:
                target.execute(
                    """CREATE TABLE IF NOT EXISTS isolated_syslog_raw_diagnostics (
                        file_id TEXT PRIMARY KEY, relative_path TEXT NOT NULL,
                        status TEXT NOT NULL, reason TEXT NOT NULL
                    )"""
                )
                target.execute("DELETE FROM isolated_syslog_raw_diagnostics")
                target.executemany(
                    "INSERT INTO isolated_syslog_raw_diagnostics VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(file_id) DO UPDATE SET relative_path=excluded.relative_path, "
                    "status=excluded.status, reason=excluded.reason",
                    (
                        (item["file_id"], item["relative_path"], item["status"], item["reason"])
                        for item in preflight["raw_diagnostics"]
                    ),
                )
            selected = _inspect_migration_tables(source, target)
            report["mapped_tables"] = list(selected)
            report["table_counts"] = {
                table: source.execute(
                    f"SELECT count(*) FROM {_quoted(table)} WHERE site_id = ? AND {filter_sql}",
                    (site_id,),
                ).fetchone()[0]
                for table, _, filter_sql in MIGRATION_TABLES
            }
            for entry in source.execute(
                "SELECT * FROM ground_unattended_raw_files "
                "WHERE site_id = ? AND data_type = 'syslog' ORDER BY file_id",
                (site_id,),
            ):
                if any(
                    item["file_id"] == entry["file_id"]
                    for item in preflight["raw_diagnostics"]
                ):
                    continue
                raw_source = _registered_file(source_path.parent, entry)
                _copy_raw_file(raw_source, target_path.parent, entry)

            completed_batches = 0
            for table, keys, _ in MIGRATION_TABLES:
                while _copy_table_batch(
                    source, target, table, keys, selected[table], site_id, batch_size
                ):
                    completed_batches += 1
                    if batch_limit == completed_batches:
                        report["completed_batches"] = completed_batches
                        report["candidate_status"] = "IN_PROGRESS"
                        return report

            target.row_factory = None
            _check_integrity(target)
            target.row_factory = sqlite3.Row
            counts = _verify_migrated_rows(source, target, selected, site_id)
            for entry in target.execute(
                "SELECT * FROM ground_unattended_raw_files "
                "WHERE site_id = ? AND data_type = 'syslog' ORDER BY file_id",
                (site_id,),
            ):
                candidate_raw = safe_path(target_path.parent / entry["relative_path"])
                diagnostic = target.execute(
                    "SELECT status FROM isolated_syslog_raw_diagnostics WHERE file_id = ?",
                    (entry["file_id"],),
                ).fetchone()
                if diagnostic is not None:
                    if candidate_raw.exists():
                        raise MigrationBlocked("来源异常的 Syslog Raw 已存在于候选目录")
                    continue
                if _file_digest(candidate_raw) != (entry["size_bytes"], entry["sha256"]):
                    raise MigrationBlocked("候选 Raw 文件摘要与登记不一致")
                _validate_file(target, candidate_raw, entry)
            report["migrated_tables"] = counts
            report["candidate_schema_version"] = _ground_version(target)
            report["candidate_status"] = "PARTIAL" if preflight["raw_diagnostics"] else "PASS"
    report["status"] = "PARTIAL" if preflight["raw_diagnostics"] else "PASS"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="在隔离 TEST 根迁移并核对 Ground Syslog")
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--batch-limit", type=int)
    args = parser.parse_args()
    try:
        report = rehearse_ground_syslog(
            args.run_root,
            args.site_id,
            args.source_sha256,
            batch_size=args.batch_size,
            batch_limit=args.batch_limit,
        )
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
        report = {"status": "BLOCKED", "site_id": args.site_id, "error": str(exc)}
    print(json.dumps(report, ensure_ascii=False))
    return int(report["status"] == "BLOCKED")


if __name__ == "__main__":
    raise SystemExit(main())
