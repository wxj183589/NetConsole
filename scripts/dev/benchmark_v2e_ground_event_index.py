"""Compare an MR-scoped Archive History V2 index on generated data only."""
from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter_ns
import argparse
import json
import os
import shutil
import sqlite3
import tempfile

_SITE = "benchmark-only"
_START = datetime(2026, 1, 1, tzinfo=UTC)
_OFFSET = timezone(timedelta(hours=8))


def seed(path: Path, size: int) -> None:
    def items():
        for n in range(size):
            stamp = _START + timedelta(seconds=n // 2)
            clock = stamp.astimezone(_OFFSET) if n % 2 else stamp
            yield (_SITE, clock.isoformat(timespec="milliseconds"), f"mr-{(n // 2) % 200:03d}",
                   "mesh_switch", "info", "synthetic", "sample", json.dumps({"sample_id": n}))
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
        db.executemany(
            "INSERT INTO ground_unattended_events VALUES (NULL,?,?,?,?,?,?,?,?)", items(),
        )
        db.execute("CREATE INDEX baseline_event_time ON ground_unattended_events"
                   "(site_id, julianday(ts) DESC, CAST(id AS TEXT) ASC)")
        db.execute("ANALYZE")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=120_000, choices=(40_000, 120_000, 240_000))
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="nc-e23-synthetic-") as directory:
        root = Path(directory)
        os.environ["NETCONSOLE_RUNTIME_MODE"] = "test"
        os.environ["NETCONSOLE_DATA_ROOT"] = str(root / "test-data")
        os.environ["NETCONSOLE_ALLOW_PRODUCTION_WRITE"] = "0"
        from netconsole.services.ground_unattended.history_v2_archive import GroundArchiveHistoryV2Service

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
        arms = [GroundArchiveHistoryV2Service(scope, site_id=_SITE) for scope in (left, right)]
        reads = {}
        for scenario, mr_id, width in (("narrow-one", "mr-017", 3600),
                                       ("wide-one", "mr-017", 36_000),
                                       ("narrow-all", "", 3600),
                                       ("wide-all", "", 36_000)):
            end = _START + timedelta(seconds=options.rows // 2)
            params = dict(metrics=["mesh_state"], start_time=(end - timedelta(seconds=width)).isoformat(),
                          end_time=end.isoformat(), resolution="raw", mr_id=mr_id,
                          archive_clock_evidence=True)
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
                reads[scenario][key] = {
                    "p50_ms": round(median(values), 3),
                    "p95_ms": round(quantiles(values, n=20, method="inclusive")[-1], 3),
                }
        print(json.dumps({
            "rows": options.rows, "sqlite": sqlite3.sqlite_version, "rounds_per_arm": 12,
            "baseline_bytes": (left / "index.sqlite").stat().st_size,
            "candidate_bytes": (right / "index.sqlite").stat().st_size,
            "index_and_statistics_ms": round(index_setup_ms, 3), "query_service": reads,
        }, indent=2))


if __name__ == "__main__":
    main()
