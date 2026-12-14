"""Add a compatible historical Online MR database to an isolated candidate.

Sessions are keyed by ``session_id``. Snapshot IDs are remapped before links
are inserted, so child rows never retain a historical snapshot foreign key.
Existing candidate rows win and a second run is a no-op for completed sessions.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable

from netconsole.services.database_upgrade.sqlite_consistency import diagnose_sqlite


HISTORICAL_ROOT_NAMES = {
    "netconsoledata-backup-1.5.23-20261208-2220",
    "netconsoledata-124",
    "netconsoledata.pre-1.5.24-20261209",
}
TABLES = (
    "vehicle_mr_online_sessions",
    "vehicle_mr_online_snapshots",
    "vehicle_mr_online_links",
    "vehicle_mr_train_current_state",
    "vehicle_mr_train_pass_events",
)
SOURCE_RELATIVE = Path("files/rail_transit/online_mr/parsed/vehicle_mr_online.sqlite")
TEST_ROOT = Path("D:/study/NetConsole-Workspace/test-data/NetConsole").resolve()


class OnlineMrRecoveryError(RuntimeError):
    pass


def _ro(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise OnlineMrRecoveryError(f"DATABASE_MISSING:{path}")
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True, timeout=3)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def _columns(connection: sqlite3.Connection, table: str) -> list[str]:
    return [str(row[1]) for row in connection.execute(f'PRAGMA table_info("{table}")')]


def _rows(connection: sqlite3.Connection, table: str) -> Iterable[sqlite3.Row]:
    return connection.execute(f'SELECT * FROM "{table}"')


def _signature(row: sqlite3.Row | dict[str, Any], columns: list[str]) -> tuple[Any, ...]:
    return tuple(row[column] for column in columns if column != "id")


def _insert_columns(source: list[str], target: list[str]) -> list[str]:
    return [column for column in source if column in set(target) and column != "id"]


def _insert(connection: sqlite3.Connection, table: str, columns: list[str], values: Iterable[Any]) -> int:
    quoted = ", ".join(f'"{column}"' for column in columns)
    placeholders = ", ".join("?" for _ in columns)
    cursor = connection.execute(
        f'INSERT INTO "{table}" ({quoted}) VALUES ({placeholders})',
        tuple(values),
    )
    return int(cursor.lastrowid)


def _guard(
    target_db: Path,
    historical_db: Path,
    historical_root: Path,
    output: Path,
    *,
    site_id: str,
) -> None:
    if TEST_ROOT not in target_db.resolve().parents or TEST_ROOT not in output.resolve().parents:
        raise OnlineMrRecoveryError("TARGET_OR_REPORT_OUTSIDE_WORKSPACE")
    if historical_root.name.casefold() not in HISTORICAL_ROOT_NAMES:
        raise OnlineMrRecoveryError(f"HISTORICAL_ROOT_OUT_OF_SCOPE:{historical_root}")
    expected_source = historical_root / "sites" / site_id / SOURCE_RELATIVE
    if historical_db.resolve() != expected_source.resolve():
        raise OnlineMrRecoveryError(f"HISTORICAL_DATABASE_OUT_OF_SCOPE:{historical_db}")
    if not target_db.is_file() or not historical_db.is_file():
        raise OnlineMrRecoveryError("DATABASE_MISSING")


def recover(target_db: Path, historical_db: Path, *, site_id: str) -> dict[str, Any]:
    consistency = diagnose_sqlite(historical_db)
    if consistency.get("migration_status") != "PASS":
        raise OnlineMrRecoveryError(
            f"HISTORICAL_SOURCE_NOT_PROVEN:{consistency.get('reason', consistency.get('consistency_status'))}"
        )
    with closing(_ro(historical_db)) as source, sqlite3.connect(target_db, timeout=30) as target:
        target.row_factory = sqlite3.Row
        source_tables = _tables(source)
        target_tables = _tables(target)
        missing = [table for table in TABLES if table in source_tables and table not in target_tables]
        if missing:
            raise OnlineMrRecoveryError(f"TARGET_SCHEMA_MISSING:{missing}")
        if "vehicle_mr_online_sessions" not in source_tables:
            raise OnlineMrRecoveryError("SOURCE_SCHEMA_MISSING:vehicle_mr_online_sessions")

        inserted: Counter[str] = Counter()
        kept: Counter[str] = Counter()
        conflict: Counter[str] = Counter()

        session_columns = _insert_columns(
            _columns(source, "vehicle_mr_online_sessions"),
            _columns(target, "vehicle_mr_online_sessions"),
        )
        existing_sessions = {
            str(row[0])
            for row in target.execute("SELECT session_id FROM vehicle_mr_online_sessions")
        }
        source_session_ids: list[str] = []
        for row in source.execute("SELECT * FROM vehicle_mr_online_sessions ORDER BY id"):
            session_id = str(row["session_id"] or "")
            if not session_id:
                conflict["sessions_missing_id"] += 1
                continue
            source_session_ids.append(session_id)
            if session_id in existing_sessions:
                kept["sessions"] += 1
                continue
            _insert(target, "vehicle_mr_online_sessions", session_columns, (row[column] for column in session_columns))
            existing_sessions.add(session_id)
            inserted["sessions"] += 1

        source_snapshot_columns = _columns(source, "vehicle_mr_online_snapshots") if "vehicle_mr_online_snapshots" in source_tables else []
        target_snapshot_columns = _columns(target, "vehicle_mr_online_snapshots") if "vehicle_mr_online_snapshots" in target_tables else []
        snapshot_map: dict[int, int] = {}
        if source_snapshot_columns and target_snapshot_columns:
            snapshot_insert_columns = _insert_columns(source_snapshot_columns, target_snapshot_columns)
            target_snapshot_keys = {
                (str(row["session_id"]), row["sample_index"]): int(row["id"])
                for row in target.execute("SELECT id, session_id, sample_index FROM vehicle_mr_online_snapshots")
            }
            for session_id in source_session_ids:
                for row in source.execute(
                    "SELECT * FROM vehicle_mr_online_snapshots WHERE session_id=? ORDER BY sample_index, id",
                    (session_id,),
                ):
                    key = (session_id, row["sample_index"])
                    target_id = target_snapshot_keys.get(key)
                    if target_id is None:
                        target_id = _insert(
                            target,
                            "vehicle_mr_online_snapshots",
                            snapshot_insert_columns,
                            (row[column] for column in snapshot_insert_columns),
                        )
                        target_snapshot_keys[key] = target_id
                        inserted["snapshots"] += 1
                    else:
                        kept["snapshots"] += 1
                    snapshot_map[int(row["id"])] = target_id

        source_link_columns = _columns(source, "vehicle_mr_online_links") if "vehicle_mr_online_links" in source_tables else []
        target_link_columns = _columns(target, "vehicle_mr_online_links") if "vehicle_mr_online_links" in target_tables else []
        if source_link_columns and target_link_columns:
            link_insert_columns = _insert_columns(source_link_columns, target_link_columns)
            for session_id in source_session_ids:
                source_count = int(source.execute(
                    "SELECT COUNT(*) FROM vehicle_mr_online_links WHERE session_id=?", (session_id,)
                ).fetchone()[0])
                target_count = int(target.execute(
                    "SELECT COUNT(*) FROM vehicle_mr_online_links WHERE session_id=?", (session_id,)
                ).fetchone()[0])
                if source_count == 0:
                    continue
                if target_count >= source_count:
                    kept["links"] += source_count
                    continue
                existing_keys = {
                    _signature(row, [column for column in link_insert_columns if column != "snapshot_id"])
                    + (int(row["snapshot_id"]),)
                    for row in target.execute(
                        "SELECT * FROM vehicle_mr_online_links WHERE session_id=?", (session_id,)
                    )
                }
                for row in source.execute(
                    "SELECT * FROM vehicle_mr_online_links WHERE session_id=? ORDER BY id",
                    (session_id,),
                ):
                    mapped_snapshot_id = snapshot_map.get(int(row["snapshot_id"]))
                    if mapped_snapshot_id is None:
                        conflict["links_missing_snapshot"] += 1
                        continue
                    values = [mapped_snapshot_id if column == "snapshot_id" else row[column] for column in link_insert_columns]
                    key = tuple(value for column, value in zip(link_insert_columns, values) if column != "snapshot_id") + (mapped_snapshot_id,)
                    if key in existing_keys:
                        kept["links"] += 1
                        continue
                    _insert(target, "vehicle_mr_online_links", link_insert_columns, values)
                    existing_keys.add(key)
                    inserted["links"] += 1

        source_state_columns = _columns(source, "vehicle_mr_train_current_state") if "vehicle_mr_train_current_state" in source_tables else []
        target_state_columns = _columns(target, "vehicle_mr_train_current_state") if "vehicle_mr_train_current_state" in target_tables else []
        if source_state_columns and target_state_columns:
            state_insert_columns = _insert_columns(source_state_columns, target_state_columns)
            existing_train_ids = {
                str(row[0]) for row in target.execute("SELECT train_id FROM vehicle_mr_train_current_state")
            }
            for row in source.execute("SELECT * FROM vehicle_mr_train_current_state ORDER BY id"):
                train_id = str(row["train_id"] or "")
                if not train_id or train_id in existing_train_ids:
                    kept["train_current_state"] += 1
                    continue
                _insert(target, "vehicle_mr_train_current_state", state_insert_columns, (row[column] for column in state_insert_columns))
                existing_train_ids.add(train_id)
                inserted["train_current_state"] += 1

        source_event_columns = _columns(source, "vehicle_mr_train_pass_events") if "vehicle_mr_train_pass_events" in source_tables else []
        target_event_columns = _columns(target, "vehicle_mr_train_pass_events") if "vehicle_mr_train_pass_events" in target_tables else []
        if source_event_columns and target_event_columns:
            event_insert_columns = _insert_columns(source_event_columns, target_event_columns)
            existing_events = {
                _signature(row, event_insert_columns)
                for row in target.execute("SELECT * FROM vehicle_mr_train_pass_events")
            }
            for row in source.execute("SELECT * FROM vehicle_mr_train_pass_events ORDER BY id"):
                signature = _signature(row, event_insert_columns)
                if signature in existing_events:
                    kept["train_pass_events"] += 1
                    continue
                _insert(target, "vehicle_mr_train_pass_events", event_insert_columns, (row[column] for column in event_insert_columns))
                existing_events.add(signature)
                inserted["train_pass_events"] += 1

        target.commit()

    return {
        "format": "netconsole-d230-incremental-online-mr-recovery-v1",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "site_id": site_id,
        "target_database": str(target_db),
        "historical_database": str(historical_db),
        "historical_source_consistency": {
            "status": "PASS",
            "journal_mode": consistency.get("journal_mode"),
            "consistency_fingerprint": consistency.get("consistency_fingerprint"),
        },
        "rows_inserted": dict(sorted(inserted.items())),
        "rows_kept": dict(sorted(kept.items())),
        "conflicts": dict(sorted(conflict.items())),
        "source_write_allowed": False,
        "source_wal_shm_modified": False,
        "secret_values_recorded": False,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-id", required=True, choices=("hzdt-09", "hzl10"))
    parser.add_argument("--target-db", type=Path, required=True)
    parser.add_argument("--historical-root", type=Path, required=True)
    parser.add_argument("--historical-db", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        _guard(
            args.target_db,
            args.historical_db,
            args.historical_root,
            args.output,
            site_id=args.site_id,
        )
        report = recover(args.target_db, args.historical_db, site_id=args.site_id)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, sqlite3.Error, OnlineMrRecoveryError) as exc:
        print(f"BLOCKED: {exc}")
        return 2
    print(json.dumps({"status": "PASS", "site_id": args.site_id, "rows_inserted": report["rows_inserted"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
