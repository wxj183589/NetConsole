"""Repeatable isolated benchmark for the formal V2 collection History reader."""

from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import statistics
import time

from netconsole.repositories.v2_integer_foundation import (
    _COLLECTION_HISTORY_INDEX_DDL,
    _COLLECTION_HISTORY_LOOKUP_DDL,
    _SCHEMA_VERSION,
)
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history
from threading import Event


def _percentile(samples: list[float], percentile: float) -> float:
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, round((len(ordered) - 1) * percentile / 100))]


def run(root: Path, *, rows: int = 100_000, rounds: int = 40) -> dict[str, object]:
    if type(rows) is not int or rows < 1_000 or type(rounds) is not int or rounds < 10:
        raise ValueError("benchmark requires at least 1000 rows and 10 rounds")
    root = root.resolve()
    history_path = root / "history.sqlite3"
    if root.exists() and any(root.iterdir()):
        raise ValueError("benchmark root must be new or empty")
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(history_path)) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE site_meta(site_id INTEGER,domain TEXT,version INTEGER) STRICT")
        db.execute("INSERT INTO site_meta VALUES (1,'history',?)", (_SCHEMA_VERSION,))
        db.execute(_COLLECTION_HISTORY_INDEX_DDL)
        db.execute(_COLLECTION_HISTORY_LOOKUP_DDL)
        db.executemany(
            """INSERT INTO collection_history_index(
                task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                observed_at_ns,outcome,fact_count
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                (index, index, 1, "SYSLOG", None, None, None, None, None, index, "RAW_ONLY", 1)
                if index % 2 == 0 else
                (index, index, 1, "SWITCH_PORT_INVENTORY", 2, 3, 4, 5, "PRIMARY", index, "OBSERVED", 24)
                for index in range(1, rows + 1)
            ),
        )
        db.commit()
    site = _ReadOnlySite(root, 1, Event())
    samples: list[float] = []
    returned = 0
    expected = min(100, (rows + 1) // 2)
    for _ in range(rounds):
        started = time.perf_counter_ns()
        page = read_collection_history(site, operation="SYSLOG", device_id=None, address_id=None, limit=100)
        samples.append((time.perf_counter_ns() - started) / 1_000_000)
        returned += len(page)
        if len(page) != expected or any(item.operation != "SYSLOG" or item.device_id is not None for item in page):
            raise AssertionError("History result count or site-level identity changed")
    total_seconds = sum(samples) / 1000
    with closing(sqlite3.connect(history_path)) as db:
        integrity = db.execute("PRAGMA quick_check").fetchone()[0]
        syslog_count = db.execute(
            "SELECT count(*) FROM collection_history_index WHERE operation='SYSLOG'",
        ).fetchone()[0]
        plan = [row[3] for row in db.execute(
            "EXPLAIN QUERY PLAN SELECT task_id FROM collection_history_index "
            "WHERE operation=? AND device_id IS NULL AND address_id IS NULL AND observed_at_ns>=? "
            "ORDER BY observed_at_ns,task_id LIMIT ?",
            ("SYSLOG", 0, 100),
        )]
    lock_wait: list[float] = []
    lock_failures = 0
    with closing(sqlite3.connect(history_path, timeout=0, isolation_level=None)) as holder:
        with closing(sqlite3.connect(history_path, timeout=0, isolation_level=None)) as contender:
            for _ in range(10):
                holder.execute("BEGIN IMMEDIATE")
                started = time.perf_counter_ns()
                try:
                    contender.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    if "locked" not in str(exc).casefold() and "busy" not in str(exc).casefold():
                        raise
                    lock_failures += 1
                else:
                    contender.execute("ROLLBACK")
                    raise AssertionError("competing SQLite writer unexpectedly acquired the lock")
                finally:
                    lock_wait.append((time.perf_counter_ns() - started) / 1_000_000)
                    holder.execute("ROLLBACK")
    if integrity != "ok" or syslog_count != (rows + 1) // 2:
        raise AssertionError("isolated History database integrity or row count differs")
    return {
        "rows_total": rows,
        "syslog_rows": syslog_count,
        "rounds": rounds,
        "page_size": expected,
        "p50_ms": round(statistics.median(samples), 3),
        "p95_ms": round(_percentile(samples, 95), 3),
        "pages_per_second": round(rounds / total_seconds, 2),
        "rows_per_second": round(returned / total_seconds, 2),
        "database_bytes": history_path.stat().st_size,
        "sqlite_quick_check": integrity,
        "query_plan": plan,
        "lock_probe_count": len(lock_wait),
        "lock_failures": lock_failures,
        "lock_wait_p50_ms": round(statistics.median(lock_wait), 3),
        "lock_wait_p95_ms": round(_percentile(lock_wait, 95), 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--rounds", type=int, default=40)
    args = parser.parse_args()
    print(json.dumps(run(args.root, rows=args.rows, rounds=args.rounds), indent=2))


if __name__ == "__main__":
    main()
