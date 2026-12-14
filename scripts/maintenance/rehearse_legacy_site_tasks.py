"""Rebuild Task Center rows from a sealed, staged SQLite snapshot in a TEST run."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing, contextmanager
from pathlib import Path

from netconsole.core.runtime_environment import (
    RuntimeMode,
    require_non_production_data_root,
    runtime_mode,
    test_data_root_base,
)
from netconsole.core.sqlite_utils import connect_sqlite
from netconsole.core.test_storage import safe_path
from netconsole.models.task_state import TaskState
from netconsole.repositories.task_repository import TaskRepository
from netconsole.services.site_storage import validate_site_id


TABLES = (
    ("task_snapshots", "task_id", "created_time"),
    ("task_events", "sequence", "event_time"),
)
REQUIRED_COLUMNS = {
    "task_snapshots": {
        "task_id",
        "task_type",
        "task_name",
        "status",
        "created_time",
        "updated_time",
        "site_name",
    },
    "task_events": {"sequence", "event_id", "task_id", "event_type", "event_time"},
}
INTERNAL_TABLES = {"task_schema_meta", "task_result_storage_rollout"}
SIDECARS = ("-wal", "-shm", "-journal")


class MigrationBlocked(RuntimeError):
    pass


def _quoted(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _snapshot_digest(source: Path) -> str:
    if not source.is_file():
        raise MigrationBlocked("未找到隔离的 SQLite 快照")
    for suffix in SIDECARS:
        sidecar = safe_path(source.with_name(source.name + suffix))
        if sidecar.exists():
            raise MigrationBlocked(f"快照仍有 SQLite sidecar：{sidecar.name}")
    if source.stat().st_nlink != 1:
        raise MigrationBlocked("来源快照有额外硬链接")
    with source.open("rb") as handle:
        header = handle.read(20)
        if header[:16] != b"SQLite format 3\x00" or header[18:20] != b"\x01\x01":
            raise MigrationBlocked("快照必须是已关闭的 rollback-journal SQLite 数据库")
        handle.seek(0)
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _check_integrity(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise MigrationBlocked("SQLite integrity_check 失败")
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise MigrationBlocked("SQLite foreign_key_check 失败")


def _inspect_source(
    connection: sqlite3.Connection, site_id: str
) -> dict[str, tuple[str, ...]]:
    _check_integrity(connection)
    objects = connection.execute("PRAGMA table_list").fetchall()
    tables = set()
    for schema, name, kind, *_ in objects:
        if schema != "main" or name in {"sqlite_schema", "sqlite_sequence"}:
            continue
        if kind != "table":
            raise MigrationBlocked(f"未识别的 SQLite 对象：{name}")
        tables.add(name)
    selected = {}
    for table, key, _ in TABLES:
        columns = connection.execute(f"PRAGMA table_info({_quoted(table)})").fetchall()
        selected[table] = tuple(row[1] for row in columns)
        if not REQUIRED_COLUMNS[table].issubset(selected[table]) or [
            row[1] for row in columns if row[5]
        ] != [key]:
            raise MigrationBlocked(f"未识别的旧 Task Center 表结构：{table}")
        if connection.execute(
            f"SELECT 1 FROM {_quoted(table)} WHERE {_quoted(key)} IS NULL LIMIT 1"
        ).fetchone():
            raise MigrationBlocked(f"旧 Task Center 表存在空主键：{table}")
    for table in sorted(tables - INTERNAL_TABLES - selected.keys()):
        if connection.execute(f"SELECT 1 FROM {_quoted(table)} LIMIT 1").fetchone():
            raise MigrationBlocked(f"来源包含尚未支持的业务表：{table}")
    status_values = tuple(state.value for state in TaskState)
    statuses = ",".join("?" for _ in status_values)
    if connection.execute(
        f"SELECT 1 FROM task_snapshots WHERE site_name IS NOT ? OR status IS NULL OR status NOT IN ({statuses}) LIMIT 1",
        (site_id, *status_values),
    ).fetchone():
        raise MigrationBlocked("旧任务存在站点归属冲突或无法识别的状态")
    for field in ("result_path", "result_id", "result_hash"):
        if (
            field in selected["task_snapshots"]
            and connection.execute(
                f"SELECT 1 FROM task_snapshots WHERE {_quoted(field)} <> '' LIMIT 1"
            ).fetchone()
        ):
            raise MigrationBlocked(f"旧任务引用了尚未迁移的结果或附件：{field}")
    if connection.execute("""
        SELECT 1 FROM task_snapshots WHERE typeof(task_id) <> 'text' OR task_id = ''
        UNION ALL
        SELECT 1 FROM task_events
        WHERE typeof(sequence) <> 'integer' OR sequence <= 0 OR event_id IS NULL OR event_id = ''
        LIMIT 1
    """).fetchone():
        raise MigrationBlocked("旧任务或事件存在无法由正式业务读取的标识")
    _check_task_links(connection, selected["task_snapshots"])
    return selected


def _check_task_links(connection: sqlite3.Connection, columns: tuple[str, ...]) -> None:
    if connection.execute("""
        SELECT 1 FROM task_events AS event
        LEFT JOIN task_snapshots AS task ON task.task_id = event.task_id
        WHERE task.task_id IS NULL LIMIT 1
    """).fetchone():
        raise MigrationBlocked("任务事件引用了不存在的任务")
    for field in ("parent_task_id", "retry_of_task_id"):
        if (
            field in columns
            and connection.execute(f"""
            SELECT 1 FROM task_snapshots AS task
            LEFT JOIN task_snapshots AS related ON related.task_id = task.{_quoted(field)}
            WHERE task.{_quoted(field)} <> '' AND related.task_id IS NULL LIMIT 1
        """).fetchone()
        ):
            raise MigrationBlocked(f"旧任务存在未解析的任务关联：{field}")


def _check_target_columns(
    target: sqlite3.Connection, selected: dict[str, tuple[str, ...]]
) -> None:
    for table, columns in selected.items():
        fields = target.execute(f"PRAGMA table_info({_quoted(table)})").fetchall()
        if set(columns) - {row[1] for row in fields}:
            raise MigrationBlocked(f"正式表不能保留旧字段：{table}")


def _next_rows(
    connection: sqlite3.Connection,
    table: str,
    keys: tuple[str, ...],
    columns: str,
    cursor: tuple | None,
    size: int,
) -> list[tuple]:
    order = ", ".join(map(_quoted, keys))
    markers = ", ".join("?" for _ in keys)
    where = f"WHERE ({order}) > ({markers})" if cursor is not None else ""
    return connection.execute(
        f"SELECT {columns} FROM {_quoted(table)} {where} ORDER BY {order} LIMIT ?",
        (*(cursor or ()), size),
    ).fetchall()


def _open_candidate(
    path: Path,
    source: Path,
    digest: str,
    initialize: Callable[[Path], object] = TaskRepository,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ownership = safe_path(path.with_name("isolated-migration-source.json"))
    provenance = {"source": str(source), "sha256": digest}
    if not ownership.exists():
        if path.exists():
            raise MigrationBlocked("候选库已经存在，且归属或快照指纹不匹配")
        with ownership.open("x", encoding="utf-8") as handle:
            json.dump(provenance, handle, ensure_ascii=False)
    elif json.loads(ownership.read_text(encoding="utf-8")) != provenance:
        raise MigrationBlocked("候选库已经存在，且归属或快照指纹不匹配")
    if path.exists():
        if not path.is_file() or path.stat().st_nlink != 1 or path.samefile(source):
            raise MigrationBlocked("候选库必须是独立的普通 SQLite 文件")
        return
    if any(path.with_name(path.name + suffix).exists() for suffix in SIDECARS):
        raise MigrationBlocked("候选库路径存在来源未知的 SQLite sidecar")
    with path.open("xb"):
        pass
    initialize(path)
    with closing(connect_sqlite(path)) as connection, connection:
        connection.execute(
            "CREATE TABLE isolated_migration_source (source_path TEXT PRIMARY KEY, sha256 TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO isolated_migration_source VALUES (?, ?)", (str(source), digest)
        )
        connection.execute(
            "CREATE TABLE isolated_migration_progress (table_name TEXT PRIMARY KEY, last_key)"
        )


def _copy_batch(
    source: sqlite3.Connection,
    target: sqlite3.Connection,
    table: str,
    key: str | tuple[str, ...],
    fields: tuple[str, ...],
    batch_size: int,
) -> bool:
    columns = ", ".join(map(_quoted, fields))
    keys = (key,) if isinstance(key, str) else key
    with target:
        target.execute("BEGIN IMMEDIATE")
        checkpoint = target.execute(
            "SELECT last_key FROM isolated_migration_progress WHERE table_name = ?",
            (table,),
        ).fetchone()
        cursor = None
        if checkpoint:
            cursor = (
                (checkpoint[0],)
                if isinstance(key, str)
                else tuple(json.loads(checkpoint[0]))
            )
        rows = _next_rows(source, table, keys, columns, cursor, batch_size)
        if not rows:
            return False
        placeholders = ", ".join("?" for _ in fields)
        target.executemany(
            f"INSERT INTO {_quoted(table)} ({columns}) VALUES ({placeholders})", rows
        )
        last_key = tuple(rows[-1][fields.index(field)] for field in keys)
        target.execute(
            "INSERT INTO isolated_migration_progress VALUES (?, ?) "
            "ON CONFLICT(table_name) DO UPDATE SET last_key = excluded.last_key",
            (table, last_key[0] if isinstance(key, str) else json.dumps(last_key)),
        )
    return True


def _verify_rows(
    source: sqlite3.Connection,
    target: sqlite3.Connection,
    selected: dict[str, tuple[str, ...]],
    batch_size: int,
    tables: tuple = TABLES,
) -> dict[str, dict]:
    result = {}
    for table, key, time_field in tables:
        fields = selected[table]
        columns = ", ".join(map(_quoted, fields))
        keys = (key,) if isinstance(key, str) else key
        order = ", ".join(map(_quoted, keys))
        query = f"SELECT {columns} FROM {_quoted(table)} ORDER BY {order}"
        left = source.execute(query)
        right = target.execute(query)
        while True:
            source_rows = left.fetchmany(batch_size)
            if source_rows != right.fetchmany(batch_size):
                raise MigrationBlocked(f"候选库与来源的主键或字段不一致：{table}")
            if not source_rows:
                break
        time_fields = (
            f"min({_quoted(time_field)}), max({_quoted(time_field)})"
            if time_field
            else "NULL, NULL"
        )
        count, start, end = target.execute(
            f"SELECT count(*), {time_fields} FROM {_quoted(table)}"
        ).fetchone()
        key_count = target.execute(
            f"SELECT count(*) FROM (SELECT DISTINCT {order} FROM {_quoted(table)})"
        ).fetchone()[0]
        if count != key_count:
            raise MigrationBlocked(f"候选库存在重复主键：{table}")
        result[table] = {
            "count": count,
            "key_count": key_count,
            "start": start,
            "end": end,
        }
    return result


def _isolated_paths(
    run_root: Path,
    site_id: str,
    snapshot_path: Path | Callable[[Path, str], Path],
    expected_sha256: str,
    batch_size: int,
    batch_limit: int | None,
) -> tuple[Path, Path]:
    if runtime_mode() is not RuntimeMode.TEST:
        raise MigrationBlocked("仅允许在 RuntimeMode.TEST 下演练")
    if validate_site_id(site_id) != site_id:
        raise MigrationBlocked("无效的隔离站点标识")
    if (
        not re.fullmatch(r"[a-f0-9]{64}", expected_sha256)
        or not 1 <= batch_size <= 10_000
    ):
        raise MigrationBlocked("无效的快照 SHA-256 或批大小")
    if batch_limit is not None and batch_limit <= 0:
        raise MigrationBlocked("批数必须为正整数")
    root = safe_path(run_root)
    runs = safe_path(test_data_root_base() / "_runs")
    if not root.is_relative_to(runs) or len(root.relative_to(runs).parts) < 2:
        raise MigrationBlocked("演练目录必须位于 Workspace 隔离运行根")
    require_non_production_data_root(root, "旧局点隔离迁移演练")
    require_non_production_data_root(safe_path(root / "candidate"), "旧局点候选库")
    relative = (
        snapshot_path(root, site_id) if callable(snapshot_path) else snapshot_path
    )
    source = safe_path(root / "source" / "sites" / site_id / relative)
    target = safe_path(root / "candidate" / "sites" / site_id / relative)
    for suffix in SIDECARS:
        safe_path(target.with_name(target.name + suffix))
    return source, target


@contextmanager
def _open_snapshot(source: Path, expected_sha256: str):
    if _snapshot_digest(source) != expected_sha256:
        raise MigrationBlocked("快照 SHA-256 与批准的来源不一致")
    source_uri = source.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(source_uri, uri=True)) as old:
        old.execute("PRAGMA trusted_schema = OFF")
        old.execute("PRAGMA query_only = ON")
        yield old
    if _snapshot_digest(source) != expected_sha256:
        raise MigrationBlocked("演练过程中快照已变化")


@contextmanager
def _open_owned_candidate(
    target: Path, source: Path, digest: str, initialize: Callable[[Path], object]
):
    _open_candidate(target, source, digest, initialize)
    with closing(connect_sqlite(target, row_factory=False, foreign_keys=True)) as new:
        owned = new.execute(
            "SELECT 1 FROM sqlite_schema WHERE name = 'isolated_migration_source' AND type = 'table'"
        ).fetchone()
        if not owned or new.execute(
            "SELECT * FROM isolated_migration_source"
        ).fetchall() != [(str(source), digest)]:
            raise MigrationBlocked("候选库已经存在，且归属或快照指纹不匹配")
        yield new


def rehearse_site(
    run_root: Path,
    site_id: str,
    expected_sha256: str,
    *,
    batch_size: int = 500,
    batch_limit: int | None = None,
) -> dict:
    source, target = _isolated_paths(
        run_root, site_id, Path("db/tasks.db"), expected_sha256, batch_size, batch_limit
    )
    report = {
        "status": "IN_PROGRESS",
        "site_id": site_id,
        "source": str(source),
        "source_sha256": expected_sha256,
        "candidate": str(target),
    }
    with _open_snapshot(source, expected_sha256) as old:
        selected = _inspect_source(old, site_id)
        report["source_user_version"] = old.execute("PRAGMA user_version").fetchone()[0]
        has_schema_version = old.execute(
            "SELECT 1 FROM sqlite_schema WHERE name = 'task_schema_meta' AND type = 'table'"
        ).fetchone()
        version = (
            old.execute(
                "SELECT value FROM task_schema_meta WHERE key = 'schema_version'"
            ).fetchone()
            if has_schema_version
            else None
        )
        report["source_schema_version"] = version[0] if version else None
        report["mapped_columns"] = selected
        with _open_owned_candidate(
            target, source, expected_sha256, TaskRepository
        ) as new:
            _check_target_columns(new, selected)
            completed_batches = 0
            for table, key, _ in TABLES:
                while _copy_batch(old, new, table, key, selected[table], batch_size):
                    completed_batches += 1
                    if batch_limit == completed_batches:
                        return report
            with new:
                new.execute("BEGIN")
                _check_integrity(new)
                _check_task_links(new, selected["task_snapshots"])
                report["tables"] = _verify_rows(old, new, selected, batch_size)
            report["target_schema_version"] = new.execute(
                "SELECT value FROM task_schema_meta WHERE key = 'schema_version'"
            ).fetchone()[0]
    report["status"] = "PASS"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="在测试运行根内重建和对账一个局点的旧 Task Center 数据"
    )
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--batch-limit", type=int)
    args = parser.parse_args()
    try:
        report = rehearse_site(
            args.run_root,
            args.site_id,
            args.source_sha256,
            batch_size=args.batch_size,
            batch_limit=args.batch_limit,
        )
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
        report = {
            "status": "BLOCKED",
            "site_id": args.site_id,
            "source_sha256": args.source_sha256,
            "error": str(exc),
        }
    print(json.dumps(report, ensure_ascii=False))
    return int(report["status"] == "BLOCKED")


if __name__ == "__main__":
    raise SystemExit(main())
