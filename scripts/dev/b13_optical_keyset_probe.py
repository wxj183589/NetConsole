"""B13 opt-in TEST probe: generated FIT-AP optical history only, never product DBs."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from netconsole.core.database import Database, OPTICAL_BOUNDED_SCHEMA
from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path

if TYPE_CHECKING:
    from netconsole.repositories.ac_repository import AcRepository

SITE = "b13-sim-site"
IDENTITY = "b13-sim-ap"
STAMP = "julianday(COALESCE(NULLIF(collected_at, ''), changed_at))"
SCOPE = "site_id=? AND ap_identity=?"
BOUNDS = f"{STAMP} >= julianday(?) AND {STAMP} <= julianday(?)"
ORDER = f"ORDER BY {STAMP} DESC, id DESC"
BASE = f"SELECT * FROM optical_history WHERE {SCOPE} AND {BOUNDS}"
FIRST = f"{BASE} {ORDER} LIMIT ?"
TIES = f"{BASE} AND {STAMP} = ? AND id < ? ORDER BY id DESC LIMIT ?"
OLDER = f"{BASE} AND {STAMP} < ? {ORDER} LIMIT ?"
COUNT = f"SELECT COUNT(*) FROM optical_history WHERE {SCOPE} AND {BOUNDS}"
INDEX = "idx_b13_sim_scope_obs_jd"
LOWER = "2026-12-11T00:00:00Z"
UPPER = "2026-12-13T00:00:00Z"
PAGE = 50


def _require_directory(directory: Path) -> Path:
    if runtime_mode() != RuntimeMode.TEST or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0":
        raise ValueError("explicit TEST and production-write denial required")
    base = safe_path(repository_workspace_root(Path(__file__).resolve().parents[2])
                     / "test-data" / "NetConsole" / "_runs" / "v2-b13-optical-synthetic")
    scoped = safe_path(directory)
    if (not directory.is_absolute() or scoped != directory or scoped.parent != base
            or not scoped.name.startswith("optical-") or not scoped.is_dir()
            or os.environ.get("NETCONSOLE_DATA_ROOT") != str(scoped)):
        raise ValueError("requires the probe's exclusive generated TEST directory")
    return scoped


def fixture(path: Path, count: int) -> int:
    """Write only to the new, test-owned fixture. Return independent scoped valid count."""
    directory = _require_directory(path.parents[3])
    if path != directory / "legacy" / SITE / "db" / "TEST-optical.sqlite":
        raise ValueError("optical fixture path mismatch")
    path.parent.mkdir(parents=True, exist_ok=False)
    ddl = OPTICAL_BOUNDED_SCHEMA.split("CREATE TABLE IF NOT EXISTS optical_history (", 1)[1]
    ddl = "CREATE TABLE IF NOT EXISTS optical_history (" + ddl.split(
        "CREATE TABLE IF NOT EXISTS ap_optical_treatment", 1
    )[0]
    start = datetime(2026, 12, 11, tzinfo=UTC)
    plus_eight = timezone(timedelta(hours=8))
    expected = 0
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(ddl)

        def generated():
            nonlocal expected
            for number in range(count):
                site_id = "b13-other-site" if number % 11 == 0 else SITE
                identity = "b13-other-ap" if number % 13 == 0 else IDENTITY
                tick = start + timedelta(seconds=number // 9)
                collected = tick.astimezone(plus_eight if number % 2 else UTC).isoformat()
                changed = (tick + timedelta(days=9)).isoformat()
                if number % 17 == 0:
                    collected = "invalid-but-not-empty"  # SQL must not fall back.
                elif number % 19 == 0:
                    collected, changed = "", tick.isoformat()
                if collected != "invalid-but-not-empty" and (site_id, identity) == (SITE, IDENTITY):
                    expected += 1
                side = "AP" if number % 2 else "SWITCH"
                source = "ap_optical_diag" if number % 7 == 0 else "b13-synthetic"
                payload = '{"switch_tx_power":"0"}' if number % 5 == 0 else "broken"
                yield (site_id, identity, IDENTITY, side, "-12.0", "0", collected, changed, source, payload)

        conn.executemany(
            "INSERT INTO optical_history"
            "(site_id,ap_identity,ap_uuid,side,rx_dbm,tx_dbm,collected_at,changed_at,source,payload_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            generated(),
        )
        conn.commit()
    return expected


def page(
    repository: AcRepository, window: tuple[str, str], *,
    cursor: tuple[float, int] | None = None, limit: int = PAGE,
) -> tuple[list[dict], tuple[float, int] | None]:
    """Fixed-lifetime benchmark cursor; do not expose it through a product API."""
    if not 1 <= limit <= PAGE:
        raise ValueError("B13 probe page size out of range")
    params = (repository.site_id, IDENTITY, *window)
    with closing(repository.database.connect_readonly()) as conn:
        conn.execute("BEGIN")
        if cursor is None:
            rows = conn.execute(FIRST, (*params, limit)).fetchall()
        else:
            moment, row_id = cursor
            rows = conn.execute(TIES, (*params, moment, row_id, limit)).fetchall()
            remaining = limit - len(rows)
            if remaining:
                rows.extend(conn.execute(OLDER, (*params, moment, remaining)).fetchall())
        next_cursor = None
        if rows:
            (stamp,) = conn.execute(
                f"SELECT {STAMP} FROM optical_history WHERE id=?", (rows[-1]["id"],)
            ).fetchone()
            next_cursor = (stamp, rows[-1]["id"])
    return [repository._bounded_optical_history_row(row) for row in rows], next_cursor


def reference(repository: AcRepository, window: tuple[str, str], *, offset: int, limit: int = PAGE):
    return repository.list_fit_ap_history_page(
        "optical", IDENTITY, start_time=window[0], end_time=window[1], offset=offset, limit=limit,
    )


def ref_count(repository: AcRepository, window: tuple[str, str]) -> int:
    return repository.count_fit_ap_history("optical", IDENTITY, start_time=window[0], end_time=window[1])


def fast_count(repository: AcRepository, window: tuple[str, str]) -> int:
    with closing(repository.database.connect_readonly()) as conn:
        return conn.execute(COUNT, (repository.site_id, IDENTITY, *window)).fetchone()[0]


def digest(path: Path) -> str:
    with path.open("rb") as binary:
        return hashlib.file_digest(binary, "sha256").hexdigest()


def cursor_for(repository: AcRepository, window: tuple[str, str], offset: int) -> tuple[float, int]:
    # Excluded from timings: model a next-page client that already has its cursor.
    row = reference(repository, window, offset=offset - 1, limit=1)[0]
    with closing(repository.database.connect_readonly()) as conn:
        row_id = row["id"]
        (stamp,) = conn.execute(f"SELECT {STAMP} FROM optical_history WHERE id=?", (row_id,)).fetchone()
    return stamp, row_id


def plan(repository: AcRepository, window: tuple[str, str], cursor: tuple[float, int], offset: int):
    params = (repository.site_id, IDENTITY, *window)
    with closing(repository.database.connect_readonly()) as conn:
        def explain(query, arguments):
            return [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + query, arguments)]

        return {
            "legacy_page": explain(
                f"WITH recent AS (SELECT * FROM optical_history WHERE {SCOPE} ORDER BY changed_at DESC, id DESC) "
                f"SELECT * FROM recent WHERE {BOUNDS} {ORDER} LIMIT ? OFFSET ?", (*params, PAGE, offset),
            ),
            "legacy_count": explain(
                f"WITH recent AS (SELECT * FROM optical_history WHERE {SCOPE} ORDER BY changed_at DESC, id DESC) "
                f"SELECT COUNT(*) AS total FROM recent WHERE {BOUNDS}", params,
            ),
            "candidate_first": explain(FIRST, (*params, PAGE)),
            "candidate_ties": explain(TIES, (*params, *cursor, PAGE)),
            "candidate_older": explain(OLDER, (*params, cursor[0], PAGE)),
            "candidate_count": explain(COUNT, params),
        }


def summary(walls: list[float], cpus: list[float]) -> dict:
    sorted_walls = sorted(walls)
    return {
        "samples": len(walls),
        "wall_ms_p50": statistics.median(walls),
        "wall_ms_p95": sorted_walls[math.ceil(len(walls) * .95) - 1],
        "wall_ms_p99": sorted_walls[math.ceil(len(walls) * .99) - 1],
        "cpu_ms_total": sum(cpus),
    }


def bench(directory: Path, rows: int, samples: int) -> dict:
    directory = _require_directory(directory)
    from netconsole.repositories.ac_repository import AcRepository

    original = directory / "legacy" / SITE / "db" / "TEST-optical.sqlite"
    candidate = directory / "indexed" / SITE / "db" / "TEST-optical.sqlite"
    expected = fixture(original, rows)
    original_hash = digest(original)
    candidate.parent.mkdir(parents=True, exist_ok=False)
    with closing(sqlite3.connect(f"{original.as_uri()}?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(candidate)) as target:
            source.backup(target)
            begun = time.perf_counter()
            cpu_index_begun = time.process_time()
            target.execute(f"CREATE INDEX {INDEX} ON optical_history(site_id, ap_identity, {STAMP} DESC, id DESC)")
            target.commit()
            index_cpu_ms = (time.process_time() - cpu_index_begun) * 1000
            index_ms = (time.perf_counter() - begun) * 1000
            for connection in (source, target):
                if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise RuntimeError("B13 fixture integrity check failed")
    candidate_hash = digest(candidate)
    legacy = AcRepository(Database(original))
    fast = AcRepository(Database(candidate))
    full_window = (LOWER, UPPER)
    exact = "2026-12-11T00:00:46+00:00"
    windows = (
        (exact, exact), ("2026-12-11T08:00:46+08:00", exact), (UPPER, LOWER),
        ("invalid", UPPER), ("2026-12-10T00:00:00Z", LOWER), full_window,
    )
    totals = []
    for window in windows:
        actual = ref_count(legacy, window)
        assert actual == fast_count(fast, window)
        totals.append(actual)
        for limit in (1, 2, 7):
            prior = None
            for offset in range(0, min(actual + limit, 175), limit):
                observed, prior = page(fast, window, cursor=prior, limit=limit)
                assert observed == reference(legacy, window, offset=offset, limit=limit)
                if not observed:
                    break
    assert totals == [7, 7, 0, 0, 8, expected]

    times = {
        (phase, arm): ([], [])
        for phase in ("first", "deep", "count") for arm in ("baseline", "indexed_legacy", "candidate")
    }
    deep = offset_base = expected * 3 // 4
    seek = cursor_for(legacy, full_window, deep)
    signature = hashlib.sha256()
    checked = 0
    # Warm both file caches. Rotate execution order and sample each arm 100 times by default.
    reference(legacy, full_window, offset=0)
    reference(fast, full_window, offset=0)
    page(fast, full_window)
    for number in range(samples):
        deep = offset_base + number % max(1, min(samples, expected - offset_base - PAGE))
        seek = cursor_for(legacy, full_window, deep)
        comparisons = {
            "first": (lambda: reference(legacy, full_window, offset=0),
                      lambda: reference(fast, full_window, offset=0), lambda: page(fast, full_window)[0]),
            "deep": (lambda: reference(legacy, full_window, offset=deep),
                     lambda: reference(fast, full_window, offset=deep),
                     lambda: page(fast, full_window, cursor=seek)[0]),
            "count": (lambda: ref_count(legacy, full_window), lambda: ref_count(fast, full_window),
                      lambda: fast_count(fast, full_window)),
        }
        for phase, calls in comparisons.items():
            results = [None, None, None]
            for index in ((number + step) % 3 for step in range(3)):
                label = ("baseline", "indexed_legacy", "candidate")[index]
                wall, cpu = time.perf_counter(), time.process_time()
                results[index] = calls[index]()
                walls, cpus = times[phase, label]
                walls.append((time.perf_counter() - wall) * 1000)
                cpus.append((time.process_time() - cpu) * 1000)
            assert results[0] == results[1] == results[2]
            checked += len(results[0]) if isinstance(results[0], list) else 0
            signature.update(json.dumps(results[0], sort_keys=True, separators=(",", ":")).encode("ascii"))
    plans_baseline = plan(legacy, full_window, seek, deep)
    plans_indexed = plan(fast, full_window, seek, deep)
    assert digest(original) == original_hash and digest(candidate) == candidate_hash
    peak_rss_kib = None
    if platform.system() == "Linux":
        import resource
        peak_rss_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "test_only": True, "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(), "fixture_rows": rows,
        "window_totals": totals, "equal_returned_rows": checked, "equal_sample_sha256": signature.hexdigest(),
        "scope_fixture_sha256_before_after": original_hash,
        "candidate_sha256_before_after_read": candidate_hash,
        "original_bytes": original.stat().st_size, "indexed_bytes": candidate.stat().st_size,
        "index_build_wall_ms": index_ms, "index_build_cpu_ms": index_cpu_ms,
        "paired_process_peak_rss_kib": peak_rss_kib, "deep_offset_base": offset_base,
        "sample_timings": {f"{phase}_{arm}": summary(*value) for (phase, arm), value in times.items()},
        "scoped_query_plans_baseline": plans_baseline, "scoped_query_plans_indexed": plans_indexed,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, choices=(1000, 10000, 100000), default=100000)
    parser.add_argument("--samples", type=int, choices=(2, 100), default=100)
    args = parser.parse_args()
    if (runtime_mode() != RuntimeMode.TEST or sys.flags.optimize
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"):
        parser.error("requires explicit TEST mode, production-write denial and Python assertions")
    root = repository_workspace_root(Path(__file__).resolve().parents[2])
    base = safe_path(root / "test-data" / "NetConsole" / "_runs" / "v2-b13-optical-synthetic")
    if os.environ.get("NETCONSOLE_DATA_ROOT"):
        parser.error("unset NETCONSOLE_DATA_ROOT; this probe creates its own fixture")
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="optical-", dir=base) as directory:
        os.environ["NETCONSOLE_DATA_ROOT"] = directory
        try:
            result = bench(Path(directory), args.rows, args.samples)
        finally:
            del os.environ["NETCONSOLE_DATA_ROOT"]
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
