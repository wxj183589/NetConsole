"""E02: isolated in-process HTTP benchmark for the product History V2 archive read path."""

import asyncio
import json
import math
import os
import platform
import socket
import sqlite3
import time
from collections import Counter, OrderedDict
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import file_digest, sha256
from importlib.metadata import version

import httpx
import pytest

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.ground_unattended import history_v2_archive as archive
from tests.test_history_v2_archive import _archive_fixture

API = "/api/rail-transit/ground-unattended/history-v2/archive"
START = datetime(2026, 1, 1, tzinfo=UTC)


def _archive(root):
    def seed(db):
        for i in range(72 * 60 + 1):
            dt = START + timedelta(minutes=i)
            t, end = dt.isoformat(), (dt + timedelta(minutes=1)).isoformat()
            fail = i % 13 == 0
            db.execute(
                "INSERT INTO ground_unattended_ping_summaries VALUES "
                "(?, 'demo','1m',?,?,'192.0.2.1','T','A',1,?,?,?, ?,?,?)",
                (
                    10 + i,
                    t,
                    end,
                    int(not fail),
                    int(fail),
                    100.0 if fail else 0.0,
                    *([None if fail else float(3 + i % 17)] * 3),
                ),
            )
            if i % 5 == 0:
                naive = (dt + timedelta(hours=8)).replace(tzinfo=None).isoformat()
                db.execute(
                    "INSERT INTO ground_unattended_ac_snapshots VALUES "
                    "(?, 'demo', ?, 'A', ?, 'synthetic')",
                    (
                        10 + i,
                        naive,
                        ("online", "unknown", None, "GAP", "offline")[(i // 5) % 5],
                    ),
                )
            if i % 7 == 0:
                db.execute(
                    "INSERT INTO ground_unattended_wmesh_events VALUES "
                    "(?, 'demo', ?, ?, 'A', 'synthetic', ?)",
                    (
                        10 + i,
                        t,
                        ("MESH_LINKUP", "MESH_LINKDOWN", "MESH_OTHER", "GAP")[
                            (i // 7) % 4
                        ],
                        i,
                    ),
                )
            if i % 15 == 0:
                db.execute(
                    "INSERT INTO ground_unattended_events VALUES "
                    "(?, 'demo', ?, 'mr_online','warning','A','事件','样例',?)",
                    (10 + i, t, json.dumps({"nested": {"值": [i, None, "警报"]}})),
                )

    return _archive_fixture(root, seed=seed) / "index.sqlite"


def _percentiles(samples):
    ordered = sorted(samples)
    return {
        key: round(ordered[math.ceil(len(ordered) * pct) - 1], 3)
        for key, pct in (("p50", 0.50), ("p95", 0.95), ("p99", 0.99))
    }


def _pin(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def _clear_response_cache():
    with archive._QUERY_CACHE_LOCK:
        archive._QUERY_CACHE.clear()
        archive._QUERY_CACHE_POINTS = 0


def _params(hours):
    return [
        ("metric", k) for k in ("ping_rtt", "ping_loss", "mr_online", "mesh_state")
    ] + [
        ("start_time", START.isoformat()),
        ("end_time", (START + timedelta(hours=hours)).isoformat()),
        ("mr_id", "A"),
        ("resolution", "1m"),
        ("limit", 400),
    ]


async def _measure(client, hours, repeats, expected):
    values = {
        k: {"wall_ms": [], "cpu_ms": [], "output_bytes": 0} for k in ("miss", "hit")
    }
    semantic = {}
    params = _params(hours)
    for _ in range(repeats):
        _clear_response_cache()  # deliberate miss; OS/SQLite and range caches not flushed
        for state in ("miss", "hit"):
            start = time.perf_counter_ns(), time.process_time_ns()
            r = await client.get(API, params=params)
            wall = (time.perf_counter_ns() - start[0]) / 1e6
            cpu = (time.process_time_ns() - start[1]) / 1e6
            assert r.status_code == 200, r.text[:300]
            body = r.json()
            assert body.pop("cache") == state and body["query"]["site_id"] == "demo"
            assert body["query"]["start_time"] == "2026-01-01T00:00:00.000Z"
            assert body["query"]["end_time"] == (
                START + timedelta(hours=hours)
            ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            h = sha256(
                json.dumps(
                    body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode()
            ).hexdigest()
            assert expected[hours] == h
            states = Counter(p["state"] for p in body["points"] if "state" in p)
            assert set(states) == {"UNKNOWN", "GAP", "ONLINE", "OFFLINE"}
            assert all(
                p["value"] is None
                for p in body["points"]
                if p.get("state") in ("UNKNOWN", "GAP")
            )
            assert all("raw_ref" in v for v in body["events"] + body["points"])
            semantic = {
                "sha256_excluding_only_cache_marker": h,
                "points": len(body["points"]),
                "events": len(body["events"]),
                "states": dict(states),
                "nulls": sum(p["value"] is None for p in body["points"]),
            }
            values[state]["wall_ms"].append(wall)
            values[state]["cpu_ms"].append(cpu)
            raw_hash = sha256(r.content).hexdigest()
            assert values[state].setdefault("raw_sha256", raw_hash) == raw_hash
            values[state]["output_bytes"] = len(r.content)
    return {
        k: {
            **{m: _percentiles(v[m]) for m in ("wall_ms", "cpu_ms")},
            "output_bytes": v["output_bytes"],
            "raw_sha256": v["raw_sha256"],
            "requests_per_s": round(1000 * repeats / sum(v["wall_ms"]), 2),
        }
        for k, v in values.items()
    } | {"semantics": semantic}


async def _diagnose(client, hours, monkeypatch):
    # Separate untimed diagnostic; wrappers report exclusive SQL statement *counts*
    # and inclusive wall time for distinct sequential phases, not CPU attribution.
    cls = archive.GroundArchiveHistoryV2Service
    phases = Counter()
    sql = Counter()
    with monkeypatch.context() as patch:
        original_connection = cls._connection

        @contextmanager
        def conn(self, *args, **kwargs):
            with original_connection(self, *args, **kwargs) as db:
                db.set_trace_callback(
                    lambda stmt: sql.update([stmt.split()[0].upper()])
                )
                yield db

        patch.setattr(cls, "_connection", conn)
        for name in (
            "query",
            "_ping_points_for_metrics",
            "_state_points",
            "_mesh_points",
            "_events",
            "_query_cache_set",
            "_query_cache_get",
        ):
            old = getattr(cls, name)

            def wrapped(*a, _old=old, _name=name, **kw):
                start = time.perf_counter_ns()
                try:
                    return _old(*a, **kw)
                finally:
                    phases[_name] += (time.perf_counter_ns() - start) / 1e6

            patch.setattr(
                cls,
                name,
                staticmethod(wrapped) if name.startswith("_query_cache_") else wrapped,
            )
        result = {}
        _clear_response_cache()
        for state in ("miss", "hit"):
            phases.clear()
            sql.clear()
            started = time.perf_counter_ns()
            r = await client.get(API, params=_params(hours))
            http_ms = (time.perf_counter_ns() - started) / 1e6
            assert r.status_code == 200 and r.json()["cache"] == state
            result[state] = {
                "sql_statements": dict(sql),
                "inclusive_ms": {k: round(v, 4) for k, v in phases.items()},
                "http_ms": round(http_ms, 4),
                "outside_service_ms": round(http_ms - phases["query"], 4),
            }
    return result


@pytest.mark.skipif(
    platform.system() != "Linux", reason="Linux cloud benchmark uses getrusage"
)
def test_actual_archive_http_profile(monkeypatch, tmp_path):
    import resource

    def deny(*args, **kwargs):
        raise AssertionError("archive HTTP test may not use real network")

    for key in ("bind", "connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, key, deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    for name, value in (
        ("_QUERY_CACHE", OrderedDict()),
        ("_QUERY_CACHE_POINTS", 0),
        ("_RANGE_CACHE", {}),
        ("_TABLE_RANGE_CACHE", {}),
    ):
        monkeypatch.setattr(archive, name, value)  # no effect on other tests or callers
    db = _archive(tmp_path / "fixture")
    active = tmp_path / "app"
    for k, v in {
        "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_COLLECTION_MODE": "disabled",
        "NETCONSOLE_DATA_ROOT": str(active),
        archive.ARCHIVE_ROOT_ENV: str(db.parent),
    }.items():
        monkeypatch.setenv(k, v)
    for k in (
        "NETCONSOLE_DEV_REAL_DATA",
        "NETCONSOLE_ACTIVE_SITE_ID",
        "NETCONSOLE_V2_REPOSITORY_PROFILE",
    ):
        monkeypatch.delenv(k, raising=False)
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=active))
    before = _pin(db)
    # Frozen pre-E02 complete HTTP response semantics (including list order).
    expected = {
        24: "d62297f8a04fb36805ae5b76df2d54a107705b50d3eacb4bc701f7ef082e850f",
        72: "0f5d6d324dc2e93f878b5a91b4feb3b5faf2d0a50fe8ddab9b6575f0e55c4061",
    }
    repeats = 100 if os.environ.get("NETCONSOLE_E02_BENCHMARK") == "1" else 1

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            results = {}
            for hours in (24, 72):
                await _measure(
                    client, hours, 1, expected
                )  # warm route/worker and table range caches
                results[str(hours)] = await _measure(client, hours, repeats, expected)
                results[str(hours)]["diagnostic"] = await _diagnose(
                    client, hours, monkeypatch
                )
        return results

    rss_start = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    results = asyncio.run(run())
    assert before == _pin(db)
    report = {
        "schema": 1,
        "runtime": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "fastapi": version("fastapi"),
            "httpx": version("httpx"),
            "system": platform.system(),
            "machine": platform.machine(),
        },
        "request_samples_per_window_and_cache_state": repeats,
        "input_sha256": before,
        "input_bytes": db.stat().st_size,
        "db_unchanged": True,
        "rss_pre_requests_highwater_kib_linux": rss_start,
        "rss_peak_process_kib_linux": resource.getrusage(
            resource.RUSAGE_SELF
        ).ru_maxrss,
        "windows_hours": results,
    }
    if repeats > 1:
        print("E02_JSON " + json.dumps(report, sort_keys=True, ensure_ascii=False))


def test_same_timestamp_identity_and_bucket_boundary_oracle(tmp_path):
    """Synthetic second MR in the same bucket; compare complete eager payload vs sampled."""
    start = START
    end = START + timedelta(minutes=129)

    def seed(conn):
        for i in range(130):
            begin = START + timedelta(minutes=i)
            # Same instant/end as start exercises invalid-duration fallback; exact boundary included.
            for role, value in (("A", 2.0), ("B", 6.0)):
                val = None if i % 9 == 2 else value
                conn.execute(
                    "INSERT INTO ground_unattended_ping_summaries VALUES "
                    "(?, 'hzl10','1m',?,?,'192.0.2.2','test',?,1,?,?,?, ?,?,?)",
                    (
                        100 + 2 * i + (role == "B"),
                        begin.isoformat(),
                        begin.isoformat(),
                        role,
                        int(val is not None),
                        int(val is None),
                        100 if val is None else 0,
                        val,
                        val,
                        val,
                    ),
                )

    root = _archive_fixture(tmp_path, seed=seed)
    service = archive.GroundArchiveHistoryV2Service(root)
    metrics = {"ping_loss", "ping_rtt"}
    with service._connection() as conn:
        for mr, expected in (("A", [2, 2, 2]), ("B", [6, 6, 6]), ("all", [2, 4, 6])):
            whole = service._ping_points_for_metrics(
                conn, metrics, start, end, "1m", mr, 10000
            )
            assert [p["value"] for p in whole["ping_rtt"][:3]] == expected
            assert [p["timestamp"] for p in whole["ping_rtt"][:3]] == [
                "2026-01-01T00:00:00.000Z",
                "2026-01-01T00:00:30.000Z",
                "2026-01-01T00:01:00.000Z",
            ]
            assert whole["ping_rtt"][-1]["timestamp"] == "2026-01-01T02:10:00.000Z"
            assert whole["ping_loss"][2]["value"] == 100
            assert whole["ping_rtt"][6]["value"] is None
            for budget in (3, 7, 23, 100):
                selected = service._ping_points_for_metrics(
                    conn, metrics, start, end, "1m", mr, budget
                )
                assert selected == {k: service._thin(whole[k], budget) for k in metrics}
