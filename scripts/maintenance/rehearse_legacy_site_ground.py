"""Rebuild Ground Quick Ping history from a sealed Ground v16 index in TEST."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from netconsole.core.paths import PathResolver
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)
from scripts.maintenance.rehearse_legacy_site_tasks import (
    MigrationBlocked,
    _check_integrity,
    _check_target_columns,
    _copy_batch,
    _isolated_paths,
    _open_owned_candidate,
    _open_snapshot,
    _quoted,
    _verify_rows,
)


RUNS = "ground_unattended_quick_ping_runs"
STATS = "ground_unattended_quick_ping_stats"
RUNTIME = "ground_unattended_quick_ping_target_runtime"
EVENTS = "ground_unattended_quick_ping_events"
SCHEMA = "ground_unattended_schema"
TABLES = (
    (RUNS, ("site_id", "run_id"), "started_at"),
    (STATS, ("site_id", "run_id", "target_ip"), "updated_at"),
    (RUNTIME, ("site_id", "run_id", "target_ip"), None),
    (EVENTS, "id", "ts"),
)
REQUIRED_FIELDS = {
    RUNS: {
        "site_id",
        "run_id",
        "run_date",
        "state",
        "targets_json",
        "segment_paths_json",
        "started_at",
        "updated_at",
    },
    STATS: {
        "site_id",
        "run_id",
        "target_ip",
        "sent",
        "received",
        "lost",
        "rtt_sum_ms",
        "updated_at",
    },
    RUNTIME: {"site_id", "run_id", "target_ip", "runtime_json"},
    EVENTS: {"id", "site_id", "run_id", "event_type", "ts"},
}


def _ground_version(connection: sqlite3.Connection) -> str:
    version = connection.execute(
        f"SELECT value FROM {SCHEMA} WHERE key = 'schema_version'"
    ).fetchone()
    return str(version[0]) if version else ""


def _check_relationships(connection: sqlite3.Connection, site_id: str) -> None:
    for table in (RUNS, STATS, RUNTIME, EVENTS):
        if connection.execute(
            f"SELECT 1 FROM {table} WHERE site_id IS NOT ? OR run_id IS NULL OR run_id = '' LIMIT 1",
            (site_id,),
        ).fetchone():
            raise MigrationBlocked(f"Ground 快速 Ping 站点或运行归属不一致：{table}")
    for table in (STATS, RUNTIME, EVENTS):
        if connection.execute(f"""
            SELECT 1 FROM {table} AS child
            LEFT JOIN {RUNS} AS parent USING (site_id, run_id)
            WHERE parent.run_id IS NULL LIMIT 1
        """).fetchone():
            raise MigrationBlocked(f"Ground 快速 Ping 子记录引用不存在的运行：{table}")
    for table in (STATS, RUNTIME):
        if connection.execute(f"""
            SELECT 1 FROM {table} AS child JOIN {RUNS} AS parent USING (site_id, run_id)
            WHERE child.target_ip <> '' AND NOT EXISTS (
                SELECT 1 FROM json_each(parent.targets_json) AS target
                WHERE json_extract(target.value, '$.target_ip') = child.target_ip
            ) LIMIT 1
        """).fetchone():
            raise MigrationBlocked(f"Ground 快速 Ping 子记录引用不存在的目标：{table}")


def _inspect_ground(
    connection: sqlite3.Connection, site_id: str
) -> tuple[dict[str, tuple[str, ...]], list[str]]:
    _check_integrity(connection)
    objects = connection.execute("PRAGMA table_list").fetchall()
    names = {
        name
        for schema, name, kind, *_ in objects
        if schema == "main" and kind == "table"
    }
    if SCHEMA not in names or _ground_version(connection) != "16":
        raise MigrationBlocked("尚未支持该 Ground Schema 版本")
    selected = {}
    for table, key, _ in TABLES:
        keys = (key,) if isinstance(key, str) else key
        columns = connection.execute(f"PRAGMA table_xinfo({table})").fetchall()
        selected[table] = tuple(row[1] for row in columns if row[6] == 0)
        primary_key = tuple(
            row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]
        )
        if (
            table not in names
            or primary_key != keys
            or not REQUIRED_FIELDS[table].issubset(selected[table])
        ):
            raise MigrationBlocked(f"未识别的 Ground 快速 Ping 表结构：{table}")
        nullable_keys = " OR ".join(f"{_quoted(field)} IS NULL" for field in keys)
        if connection.execute(
            f"SELECT 1 FROM {table} WHERE {nullable_keys} LIMIT 1"
        ).fetchone():
            raise MigrationBlocked(f"Ground 快速 Ping 表存在空主键：{table}")
    for state, segments, targets in connection.execute(
        f"SELECT state, segment_paths_json, targets_json FROM {RUNS}"
    ):
        if state not in {"COMPLETED", "CANCELLED", "FAILED"}:
            raise MigrationBlocked("Ground 快速 Ping 运行未结束或状态未知")
        if segments is None or json.loads(segments) != []:
            raise MigrationBlocked("Ground 快速 Ping 引用了尚未映射的 Raw 文件")
        parsed_targets = json.loads(targets)
        if not isinstance(parsed_targets, list) or any(
            not isinstance(target, dict) or not isinstance(target.get("target_ip"), str)
            for target in parsed_targets
        ):
            raise MigrationBlocked("Ground 快速 Ping 目标清单无效")
    _check_relationships(connection, site_id)
    excluded = [
        name
        for name in sorted(
            names - set(selected) - {SCHEMA, "sqlite_schema", "sqlite_sequence"}
        )
        if connection.execute(f"SELECT 1 FROM {_quoted(name)} LIMIT 1").fetchone()
    ]
    return selected, excluded


def _ground_relative_path(root: Path, site_id: str) -> Path:
    resolver = PathResolver(data_root=root)
    return resolver.ground_unattended_db_path(site_id).relative_to(
        resolver.site_dir(site_id)
    )


def rehearse_ground_site(
    run_root: Path,
    site_id: str,
    expected_sha256: str,
    *,
    batch_size: int = 500,
    batch_limit: int | None = None,
) -> dict:
    source, target = _isolated_paths(
        run_root,
        site_id,
        _ground_relative_path,
        expected_sha256,
        batch_size,
        batch_limit,
    )
    report = {
        "status": "IN_PROGRESS",
        "scope": "ground-quick-ping",
        "site_id": site_id,
        "source": str(source),
        "source_sha256": expected_sha256,
        "candidate": str(target),
    }
    with _open_snapshot(source, expected_sha256) as old:
        selected, excluded = _inspect_ground(old, site_id)
        report["source_schema_version"] = _ground_version(old)
        report["mapped_columns"] = selected
        report["unmigrated_nonempty_tables"] = excluded
        with _open_owned_candidate(
            target,
            source,
            expected_sha256,
            lambda path: GroundUnattendedRepository(path, site_id=site_id),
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
                _check_relationships(new, site_id)
                report["tables"] = _verify_rows(old, new, selected, batch_size, TABLES)
                report["target_schema_version"] = _ground_version(new)
    report["status"] = "PARTIAL" if excluded else "PASS"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="在测试运行根内重建和对账一个局点的 Ground 快速 Ping 索引"
    )
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--batch-limit", type=int)
    args = parser.parse_args()
    try:
        report = rehearse_ground_site(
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
