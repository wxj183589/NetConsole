"""Compare an MR-scoped Archive History V2 index on generated data only."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import ExitStack, closing
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from platform import machine, python_version
from statistics import median, quantiles
from time import perf_counter_ns
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from netconsole.services.ground_unattended.history_v2_archive import (
        GroundArchiveHistoryV2Service,
    )

_SITE = "benchmark-only"
_START = datetime(2026, 1, 1, tzinfo=UTC)
_OFFSET = timezone(timedelta(hours=8))


def synthetic_events(start: int, stop: int):
    for n in range(start, stop):
        stamp = _START + timedelta(seconds=n // 2)
        clock = stamp.astimezone(_OFFSET) if n % 2 else stamp
        yield (_SITE, clock.isoformat(timespec="milliseconds"), f"mr-{(n // 2) % 200:03d}",
               "mesh_switch", "info", "synthetic", "sample", json.dumps({"sample_id": n}))


_INSERT_EVENT = "INSERT INTO ground_unattended_events VALUES (NULL,?,?,?,?,?,?,?,?)"


def seed(path: Path, size: int) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE ground_unattended_events (
                id INTEGER PRIMARY KEY, site_id TEXT, ts TEXT, mr_id TEXT,
                event_type TEXT, severity TEXT, title TEXT, message TEXT, details_json TEXT
            );
            CREATE TABLE ground_unattended_wmesh_events (
                id INTEGER PRIMARY KEY, site_id TEXT, event_time TEXT,
                event_type TEXT, device_uuid TEXT, raw_file_id TEXT, raw_line_number INTEGER
            );
        """)
        db.executemany(_INSERT_EVENT, synthetic_events(0, size))
        db.execute("CREATE INDEX baseline_event_time ON ground_unattended_events"
                   "(site_id, julianday(ts) DESC, CAST(id AS TEXT) ASC)")
        db.execute("ANALYZE")


def latency(values: list[float]) -> dict[str, float]:
    return {
        "p50_ms": round(median(values), 3),
        "p95_ms": round(quantiles(values, n=20, method="inclusive")[-1], 3),
    }


def mixed_load(
    paths: tuple[Path, Path],
    readers: tuple[GroundArchiveHistoryV2Service, GroundArchiveHistoryV2Service],
    *,
    rows: int,
    batch_rows: int,
    rounds: int,
) -> dict:
    workload = (("mr-017", 3600), ("mr-018", 3600), ("", 3600), ("mr-017", 36_000))
    samples = [{key: [] for key in ("write", "one_mr_1h", "one_mr_10h", "all_mr", "cycle")} for _ in paths]
    paired_responses = 0
    new_row_observations = 0
    with ExitStack() as stack:
        dbs = [stack.enter_context(closing(sqlite3.connect(path))) for path in paths]
        for db in dbs:
            assert db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA cache_size=-512")

        for turn in range(rounds + 1):
            start_id = rows + turn * batch_rows
            stop_id = start_id + batch_rows
            batch = tuple(synthetic_events(start_id, stop_id))
            end = _START + timedelta(seconds=stop_id // 2)
            responses = [[], []]
            for i in ((0, 1) if turn % 2 else (1, 0)):
                db, sample = dbs[i], samples[i]
                begin = perf_counter_ns()
                with db:
                    db.executemany(_INSERT_EVENT, batch)
                write_ms = (perf_counter_ns() - begin) / 1_000_000
                cycle_ms = write_ms
                if turn:
                    sample["write"].append(write_ms)
                for mr_id, width in workload:
                    begin = perf_counter_ns()
                    result = readers[i].query(
                        metrics=["mesh_state"], start_time=(end - timedelta(seconds=width)).isoformat(),
                        end_time=end.isoformat(), resolution="raw", mr_id=mr_id,
                        archive_clock_evidence=True,
                    )
                    elapsed = (perf_counter_ns() - begin) / 1_000_000
                    cycle_ms += elapsed
                    assert result["cache"] == "miss"
                    responses[i].append(sha256(json.dumps(result, sort_keys=True).encode()).hexdigest())
                    if turn:
                        key = ("one_mr_1h" if width == 3600 else "one_mr_10h") if mr_id else "all_mr"
                        sample[key].append(elapsed)
                if turn:
                    sample["cycle"].append(cycle_ms)
                # An all-MR hour reaches the product's 1,000-row cap in ascending
                # order. Probe only the appended time range to check fresh visibility.
                fresh = readers[i].query(
                    metrics=["mesh_state"], start_time=(_START + timedelta(seconds=start_id // 2)).isoformat(),
                    end_time=end.isoformat(), resolution="raw", mr_id="", archive_clock_evidence=True,
                )
                assert fresh["cache"] == "miss"
                expected_ids = set(range(start_id, stop_id))
                assert {event["details"]["sample_id"] for event in fresh["events"]} == expected_ids
                new_row_observations += 1
                responses[i].append(sha256(json.dumps(fresh, sort_keys=True).encode()).hexdigest())
            assert responses[0] == responses[1], f"response drift in round {turn}"
            paired_responses += len(responses[0])

        expected_rows = rows + (rounds + 1) * batch_rows
        for db in dbs:
            assert db.execute("SELECT COUNT(*) FROM ground_unattended_events").fetchone()[0] == expected_rows
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    return {
        "seed_rows": rows, "batch_rows": batch_rows, "final_rows": expected_rows,
        "measured_rounds_per_arm": rounds, "warmup_rounds": 1,
        "paired_full_responses": paired_responses, "fresh_batch_checks": new_row_observations,
        "writer_cache_kib": 512, "writer_journal": "DELETE", "writer_synchronous": "FULL",
        "workload_windows_seconds": [width for _, width in workload],
        "python": python_version(), "sqlite": sqlite3.sqlite_version, "machine": machine(),
        **{key: {"database_bytes": path.stat().st_size,
                 "latency": {name: latency(values) for name, values in sample.items()}}
           for key, path, sample in zip(("baseline", "candidate"), paths, samples, strict=True)},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=120_000, choices=(40_000, 120_000, 240_000))
    parser.add_argument("--mixed", action="store_true", help="interleave committed batches and service reads")
    parser.add_argument("--rounds", type=int, default=24, choices=(2, 24))
    parser.add_argument("--batch-rows", type=int, default=256, choices=(64, 256))
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="nc-e23-synthetic-") as directory:
        root = Path(directory)
        os.environ["NETCONSOLE_RUNTIME_MODE"] = "test"
        os.environ["NETCONSOLE_DATA_ROOT"] = str(root / "test-data")
        os.environ["NETCONSOLE_ALLOW_PRODUCTION_WRITE"] = "0"
        from netconsole.services.ground_unattended.history_v2_archive import (
            GroundArchiveHistoryV2Service,
        )

        left, right = root / "baseline", root / "candidate"
        left.mkdir()
        right.mkdir()
        seed(left / "index.sqlite", options.rows)
        shutil.copyfile(left / "index.sqlite", right / "index.sqlite")
        with closing(sqlite3.connect(right / "index.sqlite")) as db, db:
            started = perf_counter_ns()
            db.execute("CREATE INDEX candidate_mr_event_time ON ground_unattended_events"
                       "(site_id, mr_id, julianday(ts))")
            db.execute("ANALYZE")
            index_setup_ms = (perf_counter_ns() - started) / 1_000_000
        arms = (
            GroundArchiveHistoryV2Service(left, site_id=_SITE),
            GroundArchiveHistoryV2Service(right, site_id=_SITE),
        )
        if options.mixed:
            print(json.dumps(mixed_load((left / "index.sqlite", right / "index.sqlite"), arms,
                                        rows=options.rows, batch_rows=options.batch_rows,
                                        rounds=options.rounds), indent=2))
            return
        reads = {}
        for scenario, mr_id, width in (("narrow-one", "mr-017", 3600),
                                       ("wide-one", "mr-017", 36_000),
                                       ("narrow-all", "", 3600),
                                       ("wide-all", "", 36_000)):
            end = _START + timedelta(seconds=options.rows // 2)
            params = {"metrics": ["mesh_state"], "start_time": (end - timedelta(seconds=width)).isoformat(),
                          "end_time": end.isoformat(), "resolution": "raw", "mr_id": mr_id,
                          "archive_clock_evidence": True}
            samples: list[list[float]] = [[], []]
            digest = None
            count = 0
            for sample in range(13):
                for i in ((0, 1) if sample % 2 else (1, 0)):
                    start = perf_counter_ns()
                    result = arms[i].query(**params)
                    elapsed = (perf_counter_ns() - start) / 1_000_000
                    current = sha256(json.dumps(result, sort_keys=True).encode("utf-8")).hexdigest()
                    assert result["cache"] == "miss"
                    assert digest is None or current == digest, scenario
                    digest = current
                    count = len(result["events"])
                    if sample:
                        samples[i].append(elapsed)
            reads[scenario] = {"events": count, "response_sha256": digest, "baseline": None, "candidate": None}
            for key, values in zip(("baseline", "candidate"), samples, strict=True):
                reads[scenario][key] = latency(values)
        print(json.dumps({
            "rows": options.rows, "sqlite": sqlite3.sqlite_version, "rounds_per_arm": 12,
            "baseline_bytes": (left / "index.sqlite").stat().st_size,
            "candidate_bytes": (right / "index.sqlite").stat().st_size,
            "index_and_statistics_ms": round(index_setup_ms, 3), "query_service": reads,
        }, indent=2))


if __name__ == "__main__":
    main()
