"""Ground archive chart: count full point DTO objects on the actual HTTP path."""

from __future__ import annotations

import json
from collections import Counter, OrderedDict
from contextlib import closing, contextmanager
from datetime import timedelta
from hashlib import file_digest
from time import perf_counter_ns, process_time_ns

from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.ground_unattended import history_v2_archive as archive
from netconsole.services.rail_transit.trackside_ap_business_snapshot import (
    content_sha256,
)
from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService
from tests.test_v2e_ground_archive_http_profile import (
    API,
    START,
    _archive,
    _clear_response_cache,
)

PRIMARY, BACKUP = "192.0.2.1", "192.0.2.2"
METRICS = ("ping_rtt", "ping_loss", "mr_online", "mesh_state")


def _stamp(hours=0, minutes=0, seconds=0):
    return (
        START + timedelta(hours=hours, minutes=minutes, seconds=seconds)
    ).isoformat()


def _pin(db):
    with db.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def _extend_fixture(db):
    with closing(Database(db).connect()) as conn, conn:
        conn.execute(
            "DELETE FROM ground_unattended_ping_summaries WHERE id=1451 AND site_id='demo'"
        )
        # Same instant stored with two different originating offsets; both
        # source bucket labels, targeted IPs and sample identities must survive.
        conn.execute(
            "INSERT INTO ground_unattended_ping_summaries SELECT id+10000, site_id,"
            "bucket_kind,bucket_start,bucket_end,?,train_id,mr_id,2,2,0,0,0,NULL,12 "
            "FROM ground_unattended_ping_summaries WHERE site_id='demo' AND id%5=0",
            (BACKUP,),
        )
        conn.executemany(
            "INSERT INTO ground_unattended_ping_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    20001,
                    "demo",
                    "1m",
                    "2026-01-02T08:00:00+08:00",
                    "2026-01-02T08:00:00+08:00",
                    PRIMARY,
                    "T",
                    "A",
                    1,
                    1,
                    0,
                    0,
                    0,
                    0,
                    20,
                ),
                (
                    20002,
                    "demo",
                    "1m",
                    _stamp(24, 1),
                    _stamp(24, 2),
                    PRIMARY,
                    "T",
                    "A",
                    0,
                    0,
                    0,
                    None,
                    None,
                    None,
                    None,
                ),
                (
                    20003,
                    "demo",
                    "1m",
                    _stamp(24),
                    _stamp(24, 1),
                    PRIMARY,
                    "T",
                    "B",
                    1,
                    1,
                    0,
                    0,
                    99,
                    99,
                    99,
                ),
                (
                    20004,
                    "other",
                    "1m",
                    _stamp(24),
                    _stamp(24, 1),
                    PRIMARY,
                    "T",
                    "A",
                    1,
                    1,
                    0,
                    0,
                    99,
                    99,
                    99,
                ),
                (
                    20005,
                    "demo",
                    "5m",
                    _stamp(24),
                    _stamp(24, 2),
                    PRIMARY,
                    "T",
                    "A",
                    2,
                    2,
                    0,
                    0,
                    0,
                    1,
                    2,
                ),
                (
                    20006,
                    "demo",
                    "ap_segment",
                    _stamp(24),
                    _stamp(24, 3),
                    PRIMARY,
                    "T",
                    "A",
                    1,
                    1,
                    0,
                    0,
                    0,
                    0,
                    0,
                ),
            ],
        )


def test_archive_http_budget_and_projection_work(tmp_path, monkeypatch):
    db_path = _archive(tmp_path / "fixture")
    _extend_fixture(db_path)
    data_root = tmp_path / "data"
    for key, value in {
        "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_COLLECTION_MODE": "disabled",
        "NETCONSOLE_DATA_ROOT": str(data_root),
        archive.ARCHIVE_ROOT_ENV: str(db_path.parent),
    }.items():
        monkeypatch.setenv(key, value)
    for key, value in (
        ("_QUERY_CACHE", OrderedDict()),
        ("_QUERY_CACHE_POINTS", 0),
        ("_RANGE_CACHE", {}),
        ("_TABLE_RANGE_CACHE", {}),
    ):
        monkeypatch.setattr(archive, key, value)
    app = create_app(
        RuntimeMode.TEST,
        paths=PathResolver(app_root=tmp_path / "app", data_root=data_root),
        agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(),
        frontend_dist=tmp_path / "missing",
    )
    phase = ""
    counts = Counter()
    service = archive.GroundArchiveHistoryV2Service
    original_point = service._point
    original_connection = service._connection
    original_project = service._ping_points_for_metrics

    def point(stamp, metric, *args):
        counts[phase, f"full_{metric}_dicts"] += 1
        return original_point(stamp, metric, *args)

    @contextmanager
    def tracked_connection(self, *args, **kwargs):
        with original_connection(self, *args, **kwargs) as conn:
            tag = phase
            conn.set_trace_callback(
                lambda sql: (
                    counts.update([(tag, "sql_selects")])
                    if sql.lstrip().upper().startswith("SELECT")
                    else None
                ),
            )
            yield conn

    def project(self, *args, **kwargs):
        start_wall, start_cpu = perf_counter_ns(), process_time_ns()
        try:
            return original_project(self, *args, **kwargs)
        finally:
            counts[phase, "ping_projection_wall_ns"] += perf_counter_ns() - start_wall
            counts[phase, "ping_projection_cpu_ns"] += process_time_ns() - start_cpu

    monkeypatch.setattr(service, "_point", staticmethod(point))
    monkeypatch.setattr(service, "_connection", tracked_connection)
    monkeypatch.setattr(service, "_ping_points_for_metrics", project)
    before = _pin(db_path)
    results = {}
    receipts = {}
    with TestClient(app) as client:

        def request(
            label,
            *,
            begin=_stamp(),
            finish=_stamp(72),
            budget=400,
            selected=METRICS,
            mode="1m",
            expected_status=200,
            **overrides,
        ):
            nonlocal phase
            phase = label
            args = [("metric", name) for name in selected]
            args += list(
                (
                    {
                        "start_time": begin,
                        "end_time": finish,
                        "mr_id": "A",
                        "limit": budget,
                        "resolution": mode,
                    }
                    | overrides
                ).items()
            )
            wall, cpu = perf_counter_ns(), process_time_ns()
            reply = client.get(API, params=args)
            elapsed_wall, elapsed_cpu = (
                (perf_counter_ns() - wall) / 1e6,
                (process_time_ns() - cpu) / 1e6,
            )
            assert reply.status_code == expected_status, reply.text
            body = reply.json()
            receipts[label] = {
                "sha256": content_sha256({"status": reply.status_code, "body": body}),
                "body_bytes": len(reply.content),
                "http_wall_ms": round(elapsed_wall, 3),
                "http_cpu_ms": round(elapsed_cpu, 3),
                "counts": {k: v for (p, k), v in counts.items() if p == label},
                "returned_points": len(body.get("points", [])),
            }
            results[label] = body
            return body

        request("first24", finish=_stamp(24))
        request("same24_hit", finish=_stamp(24))
        assert (
            results["first24"]["cache"] == "miss"
            and results["same24_hit"]["cache"] == "hit"
        )
        assert results["first24"] | {"cache": "hit"} == results["same24_hit"]
        for i in range(3):
            request(
                f"large72_{i}",
                archive_clock_evidence=True,
                expected_site_id="demo",
                budget=401,
            )
            request(
                f"small_{i}",
                begin=_stamp(24),
                finish=_stamp(24, 1, 20),
                selected=("ping_rtt", "ping_loss"),
            )
            _clear_response_cache()  # repeat small cache misses, preserve product implementation
        assert results["large72_0"] == results["large72_1"] == results["large72_2"]
        for chart in ("first24", "large72_0"):
            assert {p["state"] for p in results[chart]["points"] if "state" in p} == {
                "ONLINE",
                "OFFLINE",
                "UNKNOWN",
                "GAP",
            }
        request("loss_only_min_budget", selected=("ping_loss",), budget=100)
        request(
            "rtt_only_full_budget",
            finish=_stamp(24),
            selected=("ping_rtt",),
            budget=10000,
        )
        request("day2", begin=_stamp(24), finish=_stamp(48))
        request("day3", begin=_stamp(48), finish=_stamp(72))
        request(
            "primary_clipped",
            begin=_stamp(24),
            finish=_stamp(24, seconds=22),
            target_ip=PRIMARY,
            selected=("ping_rtt", "ping_loss"),
        )
        request(
            "backup_clipped",
            begin=_stamp(24),
            finish=_stamp(24, seconds=22),
            target_ip=BACKUP,
            selected=("ping_rtt", "ping_loss"),
        )
        assert (
            results["primary_clipped"]["points"] != results["backup_clipped"]["points"]
        )
        request(
            "backup_unmeasured_avg",
            begin=_stamp(24),
            finish=_stamp(24, seconds=45),
            target_ip=BACKUP,
            selected=("ping_rtt", "ping_loss"),
        )
        assert [
            p["value"]
            for p in results["backup_unmeasured_avg"]["points"]
            if p["metric"] == "ping_rtt"
        ] == [0, None]
        for label in ("primary_clipped", "backup_clipped"):
            assert not results[label]["events"]
            assert all(
                p["timestamp"] <= "2026-01-02T00:00:22.000Z"
                for p in results[label]["points"]
            )
        request(
            "alternate_clock",
            begin=_stamp(24),
            finish=_stamp(24, 2),
            selected=("ping_rtt", "ping_loss"),
            archive_clock_evidence=True,
            expected_site_id="demo",
        )
        assert any(
            p.get("archive_timestamp", "").endswith("+08:00")
            for p in results["alternate_clock"]["points"]
        )
        assert any(p["value"] == 0 for p in results["alternate_clock"]["points"])
        assert any(p["value"] is None for p in results["alternate_clock"]["points"])
        request(
            "raw",
            begin=_stamp(24),
            finish=_stamp(24, 1),
            mode="raw",
            selected=("ping_loss", "ping_rtt"),
        )
        request(
            "five_min",
            begin=_stamp(24),
            finish=_stamp(24, 1),
            mode="5m",
            selected=("ping_loss", "ping_rtt"),
        )
        request(
            "one_hour",
            begin=_stamp(24),
            finish=_stamp(24, 1),
            mode="1h",
            selected=("ping_loss", "ping_rtt"),
        )
        request("no_data", selected=("ping_loss",), target_ip="192.0.2.99")
        assert not results["no_data"]["points"]
        request("wrong_site", expected_site_id="other", expected_status=409)
        request(
            "error", selected=("ping_loss",), target_ip="wrong-ip", expected_status=400
        )
        assert _pin(db_path) == before

        # A new explicit archive copy is tested by modifying the disposable
        # fixture only, between completed requests (not a live product update).
        with closing(Database(db_path).connect()) as conn, conn:
            conn.execute(
                "INSERT INTO ground_unattended_ping_summaries VALUES (21000,'demo','1m',?,?,'192.0.2.1','T','A',10,10,0,0,0,0,0)",
                (_stamp(73), _stamp(73, 1)),
            )
        after = _pin(db_path)
        request(
            "append",
            finish=_stamp(74),
            target_ip=PRIMARY,
            selected=("ping_rtt", "ping_loss"),
        )
        assert any(
            "2026-01-04T01%3A00" in p["raw_ref"] or "2026-01-04T01:00" in p["raw_ref"]
            for p in results["append"]["points"]
        )
        assert _pin(db_path) == after
    print(
        "E14",
        json.dumps(
            {"receipts": receipts, "input_sha256": [before, after]}, sort_keys=True
        ),
    )
