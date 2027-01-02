"""Real MESH links ASGI contract and SQLite work, on synthetic parsed detail."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from time import perf_counter, process_time
from urllib.parse import quote
from uuid import UUID

from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.rail_transit import mesh_analysis_query_service as mesh
from netconsole.services.rail_transit.trackside_ap_business_snapshot import (
    content_sha256,
)
from tests.support.mesh_analysis_test_support import create_mesh_analysis_fixture
from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService

START = datetime(2026, 7, 14, 10)
LINK_COUNT = 32_000
UUID_FIXED = UUID("12345678-1234-1234-1234-abcd56781234")


def _stamp(i):
    return (START + timedelta(seconds=i)).isoformat(sep=" ", timespec="milliseconds")


def _synthetic_links(detail):
    with closing(Database(detail).connect()) as conn, conn:
        cols = [row["name"] for row in conn.execute("PRAGMA table_info(mesh_links)")]
        # Preserve untouched legacy fields, including optional missing ones.
        tpl = dict(conn.execute("SELECT * FROM mesh_links WHERE id=1").fetchone())
        conn.execute("DELETE FROM mesh_links")
        conn.execute("DELETE FROM samples")
        conn.execute("DELETE FROM switch_events")
        conn.execute(
            "INSERT INTO source_files VALUES (2, 'alternate-synthetic.log', '')"
        )
        conn.execute("CREATE INDEX idx_e13_sample_clock ON mesh_links(sample_time)")
        conn.execute(
            "CREATE INDEX idx_e13_switch_source_radio_time ON switch_events(source_file_id,radio,event_time)"
        )
        conn.executemany(
            "INSERT INTO samples (id, source_file_id, radio, sample_time, timestamp_tag) VALUES (?, 1, 1, ?, ?)",
            ((i, _stamp(i // 2), str(i % 3)) for i in range(1, LINK_COUNT // 2 + 2)),
        )

        def link(i):
            return {
                **tpl,
                "id": i,
                "sample_id": (i + 1) // 2 if i % 19 else None,
                "source_file_id": 2 if i % 23 == 0 else 1,
                "record_seq": i % 19,
                "sample_time": _stamp(i // 4) + ("+02:00" if i == 404 else ""),
                "radio": 1 + i % 2,
                "link_state": "GAP" if i == 7 else ("ACTIVE" if i % 2 else "STANDBY"),
                "local_rssi_db": None
                if i % 5 == 0
                else 0
                if i % 7 == 0
                else (i % 63) + 1,
                "peer_ap_name": "" if i % 41 == 0 else f"AP-{i % 17:02}",
                "link_count": 0 if i % 43 == 0 else (None if i % 17 == 0 else 1),
                "source_line_number": i,
                "duration_text": "synthetic-" + "v" * 42,
            }

        conn.executemany(
            f"INSERT INTO mesh_links ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
            (
                tuple(row[c] for c in cols)
                for row in map(link, range(1, LINK_COUNT + 1))
            ),
        )
        conn.executemany(
            "INSERT INTO switch_events (id,event_type,event_time,radio,source_file_id) VALUES (?,?,?,?,?)",
            [
                (1, "ACTIVE_SWITCH", _stamp(1), 1, 1),
                (2, "SAME_TIME_ALTERNATE", _stamp(1), 1, 1),
                (3, "SECOND_SOURCE", _stamp(5), 2, 2),
            ]
            + [(i + 10, "ACTIVE_SWITCH", _stamp(i * 90), 1, 1) for i in range(4, 80)],
        )


def test_mesh_links_pages_http_and_sqlite_work(tmp_path, monkeypatch):
    root = tmp_path / "fixture"
    paths, session, detail, _raw, _report = create_mesh_analysis_fixture(root)
    _synthetic_links(detail)
    for key, value in (
        ("RUNTIME_MODE", "test"),
        ("DATA_ROOT", str(paths.data_root)),
        ("COLLECTION_MODE", "disabled"),
        ("ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv(f"NETCONSOLE_{key}", value)
    app = create_app(
        RuntimeMode.TEST,
        paths=paths,
        agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(),
        frontend_dist=tmp_path / "missing",
    )
    before_input = hashlib.sha256(detail.read_bytes()).hexdigest()
    # Clock affects only returned diagnostics; benchmark timers below remain real.
    monkeypatch.setattr(mesh, "perf_counter", lambda: 100.0)
    monkeypatch.setattr(mesh, "uuid4", lambda: UUID_FIXED)
    trace = Counter()
    phase = ""
    original = mesh.MeshAnalysisQueryService._connect_readonly

    def connect(db):
        conn = original(db)
        if db == detail:
            counters = trace
            key = phase
            statement = ""

            def start_sql(sql):
                nonlocal statement
                normalized = sql.lstrip().upper()
                if "SELECT COUNT(*) FROM MESH_LINKS ML" in normalized:
                    statement = "count"
                elif "AS SAMPLE_GROUP_INDEX" in normalized:
                    statement = "page"
                    if "WITH SELECTED_PAGE" in normalized:
                        counters[key, "page", "narrow_statements"] += 1
                elif "FROM PRAGMA_TABLE_INFO(" in normalized:
                    statement = "key_preflight"
                elif normalized.startswith("PRAGMA"):
                    statement = "pragma"
                else:
                    statement = "other"
                counters[key, statement, "statements"] += 1

            def progress():
                counters[key, statement, "vm_ticks_1000"] += 1
                return 0

            factory = conn.row_factory

            def row_count(cursor, value):
                if any(col[0] == "sample_group_index" for col in cursor.description):
                    counters[key, "page", "rows"] += 1
                return factory(cursor, value)

            conn.set_trace_callback(start_sql)
            conn.set_progress_handler(progress, 1000)
            conn.row_factory = row_count
        return conn

    monkeypatch.setattr(
        mesh.MeshAnalysisQueryService, "_connect_readonly", staticmethod(connect)
    )
    url = (
        "/api/rail-transit/mesh-analysis/sessions/" + quote(session, safe="") + "/links"
    )
    receipts = {}
    results = {}
    with TestClient(app) as client:

        def http(case, params, *, expected=200):
            nonlocal phase
            phase = case
            start = perf_counter()
            cpu = process_time()
            response = client.get(
                url, params=params, headers={"X-Request-ID": "e13-fixture"}
            )
            wall_ms = (perf_counter() - start) * 1000
            cpu_ms = (process_time() - cpu) * 1000
            assert response.status_code == expected, response.text
            body = response.json()
            receipts[case] = {
                "digest": content_sha256(
                    {"status": response.status_code, "body": body}
                ),
                "wall_ms": round(wall_ms, 3),
                "cpu_ms": round(cpu_ms, 3),
                "trace": {f"{s}/{m}": v for (c, s, m), v in trace.items() if c == case},
            }
            results[case] = body
            return body

        for key, params in (
            ("default", {}),
            ("first", {"page_size": 17}),
            ("second", {"page_size": 17, "page": 2}),
            ("both_pages", {"page_size": 34}),
            ("last", {"page_size": 17, "page": 1825}),
            ("over_tail", {"page_size": 17, "page": 10000}),
            ("rssi_asc", {"page_size": 17, "sort_by": "rssi"}),
            ("rssi_desc", {"page_size": 17, "sort_by": "rssi", "sort_order": "desc"}),
            (
                "peer_desc",
                {"page_size": 31, "sort_by": "peer_ap_name", "sort_order": "desc"},
            ),
            (
                "duplicate_time",
                {
                    "time_from": _stamp(1),
                    "time_to": _stamp(1),
                    "mesh_trace": True,
                    "mesh_operation_id": "e13-comparison",
                },
            ),
            (
                "narrow",
                {
                    "time_from": _stamp(50),
                    "time_to": _stamp(55),
                    "page_size": 7,
                    "page": 2,
                },
            ),
            (
                "roles",
                {"link_roles": ["ACTIVE", "STANDBY"], "radio": 1, "has_warning": False},
            ),
            ("filtered_event", {"event_type": "ACTIVE_SWITCH", "page_size": 12}),
            (
                "mixed_timestamp_text",
                {"time_from": _stamp(101), "time_to": _stamp(102), "page_size": 7},
            ),
            ("mixed_page", {"page": 4, "page_size": 100}),
            ("page_covers_window", {"page_size": 1000, "time_to": _stamp(360)}),
            ("no_match", {"query": "synthetic-nothing"}),
            (
                "raw_context_unchanged",
                {
                    "raw_samples": True,
                    "include_context": True,
                    "raw_max_rows": 100,
                    "time_from": _stamp(10),
                    "time_to": _stamp(12),
                },
            ),
            (
                "metric_unchanged",
                {
                    "metric_group": "rssi",
                    "time_from": _stamp(10),
                    "time_to": _stamp(40),
                },
            ),
            (
                "nearest_unchanged",
                {
                    "nearest_time": _stamp(10),
                    "time_from": _stamp(8),
                    "time_to": _stamp(12),
                },
            ),
            ("repeat_1", {"page_size": 50, "page": 16}),
            ("repeat_2", {"page_size": 50, "page": 16}),
            ("repeat_3", {"page_size": 50, "page": 16}),
        ):
            http(key, params)
        assert hashlib.sha256(detail.read_bytes()).hexdigest() == before_input
        assert (
            results["first"]["items"] + results["second"]["items"]
            == results["both_pages"]["items"]
        )
        assert {row["link_role"] for row in results["default"]["items"]} >= {
            "ACTIVE",
            "STANDBY",
            "GAP",
        }
        assert any(row["rssi"] == 0 for row in results["default"]["items"])
        assert any(row["rssi"] is None for row in results["default"]["items"])
        assert len(results["duplicate_time"]["items"]) == 4
        assert any(
            row["event_type"] == "ACTIVE_SWITCH"
            for row in results["duplicate_time"]["items"]
        )
        assert (
            results["over_tail"]["items"] == []
            and results["over_tail"]["total"] > 30000
        )
        assert any(
            row["timestamp"].endswith("+02:00")
            for row in results["mixed_timestamp_text"]["items"]
        )
        assert any(
            row["timestamp"].endswith("+02:00")
            for row in results["mixed_page"]["items"]
        )
        for small_case in ("narrow", "page_covers_window", "no_match"):
            assert trace[small_case, "key_preflight", "statements"] == 0
            assert trace[small_case, "page", "narrow_statements"] == 0
        assert results["no_match"]["items"] == [] and results["no_match"]["total"] == 0
        assert (
            receipts["repeat_1"]["digest"]
            == receipts["repeat_2"]["digest"]
            == receipts["repeat_3"]["digest"]
        )

        # A new parsed row with late sample time appears on the next request.
        with closing(Database(detail).connect()) as conn, conn:
            conn.execute(
                "INSERT INTO mesh_links (id,sample_id,source_file_id,record_seq,sample_time,radio,link_count,link_state)"
                " VALUES (?,NULL,1,-1,?,1,1,'STANDBY')",
                (LINK_COUNT + 1, _stamp(0)),
            )
        after_input = hashlib.sha256(detail.read_bytes()).hexdigest()
        refreshed = http("after_late_append", {"page_size": 17})
        assert refreshed["total"] == results["first"]["total"] + 1
        assert refreshed["items"][0]["record_id"] == LINK_COUNT + 1
        assert hashlib.sha256(detail.read_bytes()).hexdigest() == after_input

        # A compatible older/recovered schema without source_files uniqueness
        # keeps the original multiplicity and rank rather than widening a page.
        with closing(Database(detail).connect()) as conn, conn:
            conn.execute("ALTER TABLE source_files RENAME TO source_files_old")
            conn.execute(
                "CREATE TABLE source_files (id INTEGER, archived_filename TEXT, analysis_params_json TEXT)"
            )
            conn.execute("INSERT INTO source_files SELECT * FROM source_files_old")
            conn.execute(
                "INSERT INTO source_files VALUES (1,'alternate-name-only.log','')"
            )
            conn.execute("DROP TABLE source_files_old")
        legacy_digest = hashlib.sha256(detail.read_bytes()).hexdigest()
        legacy = http(
            "legacy_nonunique_source",
            {"page_size": 4},
        )
        assert (
            len(legacy["items"]) == 4
            and len({r["record_id"] for r in legacy["items"]}) == 2
        )
        assert trace["legacy_nonunique_source", "page", "narrow_statements"] == 0
        assert hashlib.sha256(detail.read_bytes()).hexdigest() == legacy_digest
    print(
        "E13",
        json.dumps(
            {
                "cases": receipts,
                "input_sha256": [before_input, after_input, legacy_digest],
            },
            sort_keys=True,
        ),
    )
