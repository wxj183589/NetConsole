from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.services.ground_unattended.history_v2_archive import (
    ARCHIVE_ROOT_ENV,
    GroundArchiveHistoryV2Service,
)


def _archive_fixture(tmp_path: Path, *, seed=None) -> Path:
    root = tmp_path / "ground_unattended"
    root.mkdir(parents=True)
    connection = sqlite3.connect(root / "index.sqlite")
    connection.executescript(
        """
        CREATE TABLE ground_unattended_train_endpoints (
            site_id TEXT, device_uuid TEXT, train_id TEXT, mr_role TEXT,
            device_name TEXT, management_ip TEXT
        );
        CREATE TABLE ground_unattended_ping_summaries (
            id INTEGER PRIMARY KEY, site_id TEXT, bucket_kind TEXT,
            bucket_start TEXT, bucket_end TEXT, target_ip TEXT, train_id TEXT,
            mr_id TEXT, raw_sample_count INTEGER, success_count INTEGER,
            loss_count INTEGER, loss_rate_percent REAL, min_rtt_ms REAL,
            avg_rtt_ms REAL, max_rtt_ms REAL
        );
        CREATE TABLE ground_unattended_ac_snapshots (
            id INTEGER PRIMARY KEY, site_id TEXT, received_at TEXT,
            mr_id TEXT, mr_online_status TEXT, raw_source_reference TEXT
        );
        CREATE TABLE ground_unattended_wmesh_events (
            id INTEGER PRIMARY KEY, site_id TEXT, event_time TEXT,
            event_type TEXT, device_uuid TEXT, raw_file_id TEXT,
            raw_line_number INTEGER
        );
        CREATE TABLE ground_unattended_events (
            id INTEGER PRIMARY KEY, site_id TEXT, ts TEXT, event_type TEXT,
            severity TEXT, mr_id TEXT, title TEXT, message TEXT,
            details_json TEXT
        );
        INSERT INTO ground_unattended_train_endpoints VALUES
            ('hzl10', 'mr-1', 'T01', 'primary', 'MR-1', '10.0.0.1');
        INSERT INTO ground_unattended_ping_summaries VALUES
            (1, 'hzl10', 'ap_segment', '2026-11-20T17:00:00+08:00', '2026-11-20T17:01:00+08:00',
             '10.0.0.1', 'T01', 'mr-1', 3, 2, 1, 33.33, 10.0, 20.0, 30.0);
        INSERT INTO ground_unattended_ping_summaries VALUES
            (2, 'hzl10', '1m', '2026-11-20T17:01:00+08:00', '2026-11-20T17:02:00+08:00',
             '10.0.0.1', 'T01', 'mr-1', 3, 3, 0, 0.0, 11.0, 21.0, 31.0);
        INSERT INTO ground_unattended_ac_snapshots VALUES
            (1, 'hzl10', '2026-11-20 17:00:30', 'mr-1', 'online', 'ac://snapshot/1');
        INSERT INTO ground_unattended_wmesh_events VALUES
            (1, 'hzl10', '2026-11-20T17:00:45+08:00', 'MESH_LINKUP', 'mr-1', 'raw-1', 42);
        INSERT INTO ground_unattended_events VALUES
            (1, 'hzl10', '2026-11-20T17:00:50+08:00', 'mr_online', 'warning', 'mr-1',
             'MR online', 'state changed', '{"state":"online"}');
        """
    )
    connection.commit()
    try:
        if seed is not None:
            # This fixture owns the isolated legacy archive schema and connection.
            with connection:
                seed(connection)
    finally:
        connection.close()
    return root


def test_archive_query_is_read_only_and_keeps_metric_aliases_separate(tmp_path: Path) -> None:
    root = _archive_fixture(tmp_path)
    service = GroundArchiveHistoryV2Service(root)

    before = (root / "index.sqlite").read_bytes()
    metadata = service.metadata()
    result = service.query(
        metrics=["heartbeat_rtt", "ping_loss", "mr_online", "mesh_state", "quick_ping_rtt"],
        start_time="2026-11-20T17:00:00+08:00",
        end_time="2026-11-20T17:02:00+08:00",
        resolution="raw",
        mr_id="mr-1",
    )
    after = (root / "index.sqlite").read_bytes()

    assert metadata["source_mode"] == "archive-read-only"
    assert metadata["quick_ping"]["available"] is False
    assert metadata["mrs"][0]["mr_id"] == "mr-1"
    assert before == after
    assert {point["metric"] for point in result["points"]} == {"ping_rtt", "ping_loss", "mr_online", "mesh_state"}
    assert all(point["aggregation_type"] in {"min_max", "first", "latest"} for point in result["points"])
    assert any(point["raw_ref"].startswith("archive://") for point in result["points"])
    assert result["events"][0]["time_semantic"] == "event_time"


def test_archive_query_uses_naive_hzl10_ac_time_as_local_time(tmp_path: Path) -> None:
    service = GroundArchiveHistoryV2Service(_archive_fixture(tmp_path))
    result = service.query(
        metrics=["mr_online"],
        start_time="2026-11-20T17:00:00Z",
        end_time="2026-11-20T17:01:00Z",
        resolution="1m",
        mr_id="mr-1",
    )

    assert result["points"]
    assert result["points"][0]["value"] == 1.0


def test_archive_api_preserves_state_evidence_without_filling_unknowns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from netconsole.backend.api.ground_unattended_router import history_v2_archive

    root = _archive_fixture(tmp_path)
    with sqlite3.connect(root / "index.sqlite") as connection:
        connection.executescript(
            """
            INSERT INTO ground_unattended_ac_snapshots VALUES
                (2, 'hzl10', '2026-11-20 17:00:31', 'mr-1', 'OFFLINE', 'ac://snapshot/2'),
                (3, 'hzl10', '2026-11-20 17:00:32', 'mr-1', 'unknown', 'ac://snapshot/3'),
                (4, 'hzl10', '2026-11-20 17:00:33', 'mr-1', NULL, 'ac://snapshot/4'),
                (5, 'hzl10', '2026-11-20 17:00:34', 'mr-1', 'unexpected', 'ac://snapshot/5'),
                (6, 'hzl10', '2026-11-20 17:00:35', 'mr-1', 'GAP', 'ac://snapshot/6'),
                (7, 'other-line', '2026-11-20 17:00:36', 'mr-1', 'offline', 'ac://snapshot/7'),
                (8, 'hzl10', '2026-11-20 17:00:37', 'mr-1', '  ', 'ac://snapshot/8');
            INSERT INTO ground_unattended_wmesh_events VALUES
                (2, 'hzl10', '2026-11-20T17:00:46+08:00', 'MESH_ACTIVELINK_SWITCH', 'mr-1', 'raw-1', 43),
                (3, 'hzl10', '2026-11-20T17:00:47+08:00', 'MESH_LINKDOWN', 'mr-1', 'raw-1', 44),
                (4, 'hzl10', '2026-11-20T17:00:48+08:00', 'MESH_OTHER', 'mr-1', 'raw-1', 45),
                (5, 'hzl10', '2026-11-20T17:00:49+08:00', 'GAP', 'mr-1', '', NULL);
            """
        )
    before = (root / "index.sqlite").read_bytes()
    monkeypatch.setenv(ARCHIVE_ROOT_ENV, str(root))
    app = FastAPI()
    app.state.ground_unattended_application_service = SimpleNamespace(current_site_id=lambda: "hzl10")
    # Exercise the actual HTTP handler and JSON encoding without enabling live workers.
    app.add_api_route("/history-v2/archive", history_v2_archive)
    with TestClient(app) as client:
        response = client.get("/history-v2/archive", params=[
            ("metric", "mr_online"), ("metric", "mesh_state"), ("mr_id", "mr-1"),
            ("start_time", "2026-11-20T17:00:00+08:00"), ("end_time", "2026-11-20T17:02:00+08:00"),
        ])

    assert response.status_code == 200
    points = response.json()["points"]
    assert [(p["state"], p["value"], p["data_quality"]) for p in points if p["metric"] == "mr_online"] == [
        ("ONLINE", 1, "aggregated"), ("OFFLINE", 0, "aggregated"), ("UNKNOWN", None, "aggregated"),
        ("UNKNOWN", None, "aggregated"), ("UNKNOWN", None, "aggregated"), ("GAP", None, "gap"),
        ("UNKNOWN", None, "aggregated"),
    ]
    assert [(p["state"], p["value"], p["data_quality"]) for p in points if p["metric"] == "mesh_state"] == [
        ("ONLINE", 1, "aggregated"), ("ONLINE", 1, "aggregated"), ("OFFLINE", 0, "aggregated"),
        ("UNKNOWN", None, "aggregated"), ("GAP", None, "gap"),
    ]
    assert points[3]["timestamp"] == "2026-11-20T09:00:33.000Z"
    assert points[3]["raw_ref"].endswith("/id=4")
    assert points[-1]["raw_ref"] == "archive://index.sqlite#ground_unattended_wmesh_events/id=5"
    assert (root / "index.sqlite").read_bytes() == before


def test_archive_state_thinning_keeps_unknown_and_gap_representatives() -> None:
    points = [
        {"value": None, "state": "UNKNOWN"} if index == 7 else
        {"value": None, "state": "GAP"} if index == 8 else
        {"value": index % 2, "state": "ONLINE" if index % 2 else "OFFLINE"}
        for index in range(20)
    ]
    sample = GroundArchiveHistoryV2Service._thin(points, 6, state_aware=True)
    assert {point["state"] for point in sample} == {"ONLINE", "OFFLINE", "UNKNOWN", "GAP"}
    assert len(sample) <= 6


def test_archive_service_requires_explicit_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NETCONSOLE_GROUND_ARCHIVE_ROOT", raising=False)

    with pytest.raises(Exception, match="NETCONSOLE_GROUND_ARCHIVE_ROOT"):
        GroundArchiveHistoryV2Service.from_environment()


def test_archive_query_cache_is_bounded_and_returns_isolated_copies(tmp_path: Path) -> None:
    root = _archive_fixture(tmp_path)
    service = GroundArchiveHistoryV2Service(root)
    query = {
        "metrics": ["mr_online", "mesh_state"],
        "start_time": "2026-11-20T17:00:00+08:00",
        "end_time": "2026-11-20T17:02:00+08:00",
        "resolution": "1m",
        "mr_id": "mr-1",
    }

    first = service.query(**query)
    assert first["cache"] == "miss"
    original_value = first["points"][0]["value"]
    first["points"][0]["value"] = "caller mutation"

    second = service.query(**query)
    assert second["cache"] == "hit"
    assert second["points"][0]["value"] == original_value

    for offset in range(9):
        service.query(
            **{
                **query,
                "start_time": f"2026-11-20T17:00:{offset:02d}+08:00",
                "end_time": f"2026-11-20T17:01:{offset:02d}+08:00",
            }
        )

    from netconsole.services.ground_unattended import history_v2_archive

    assert len(history_v2_archive._QUERY_CACHE) <= history_v2_archive._QUERY_CACHE_LIMIT


def test_archive_query_cache_key_isolated_by_site_and_root(tmp_path: Path) -> None:
    first = GroundArchiveHistoryV2Service(_archive_fixture(tmp_path / "first"), site_id="hzl10")
    second = GroundArchiveHistoryV2Service(_archive_fixture(tmp_path / "second"), site_id="hzl10")
    other_site = GroundArchiveHistoryV2Service(_archive_fixture(tmp_path / "other"), site_id="line-b")

    key_args = (["mr_online"], "2026-11-20T17:00:00+08:00", "2026-11-20T17:01:00+08:00", "1m", "", 6000)
    assert first._query_cache_key(*key_args) != second._query_cache_key(*key_args)
    assert first._query_cache_key(*key_args) != other_site._query_cache_key(*key_args)


def test_archive_http_target_ping_separates_same_bucket_without_inventing_identity(tmp_path, monkeypatch):
    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode

    def seed(db):
        for index, target, mr, site in (
            (3, "192.0.2.2", "mr-1", "hzl10"), (4, "192.0.2.2", "mr-2", "hzl10"),
            (5, "192.0.2.2", "mr-1", "other-line"),
        ):
            db.execute(
                "INSERT INTO ground_unattended_ping_summaries SELECT ?,?,bucket_kind,bucket_start,bucket_end,"
                "?,train_id,?,4,0,4,100,NULL,NULL,NULL FROM ground_unattended_ping_summaries WHERE id=2",
                (index, site, target, mr),
            )

        # Same address and bucket under another device/site must not affect the selected one.
        db.execute("UPDATE ground_unattended_ping_summaries SET success_count=4,loss_count=0 WHERE id IN (4,5)")

    root = _archive_fixture(tmp_path, seed=seed)
    before = (root / "index.sqlite").read_bytes()
    monkeypatch.setenv(ARCHIVE_ROOT_ENV, str(root))
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=tmp_path / "isolated-app"))
    url = "/api/rail-transit/ground-unattended/history-v2/archive"
    base = {"mr_id": "mr-1", "start_time": "2026-11-20T17:00:00+08:00", "end_time": "2026-11-20T17:02:00+08:00"}
    with TestClient(app) as client:
        app.state.ground_unattended_application_service = SimpleNamespace(current_site_id=lambda: "hzl10")
        def query(**params):
            response = client.get(url, params=base | params)
            assert response.status_code == 200, response.text
            return response.json()

        overview = query(metric="ping_loss")
        # A target variant must not call either response-cache operation, even
        # with the same request shape repeated and an existing overview entry.
        def deny_response_cache(*args, **kwargs):
            pytest.fail("target archive request attempted to use the response cache")

        with monkeypatch.context() as patch:
            patch.setattr(GroundArchiveHistoryV2Service, "_query_cache_get", deny_response_cache)
            patch.setattr(GroundArchiveHistoryV2Service, "_query_cache_set", deny_response_cache)
            first = query(target_ip="10.0.0.1")
            second = query(target_ip="192.0.2.2")
            assert query(target_ip="192.0.2.2") == second
        assert first["cache"] == second["cache"] == overview["cache"] == "miss"
        assert query(metric="ping_loss") == overview | {"cache": "hit"}
        for address, result, loss in [("10.0.0.1", first, 0), ("192.0.2.2", second, 100)]:
            assert result["query"]["target_ip"] == address
            assert result["query"]["metric"] == ["ping_rtt", "ping_loss"]
            assert result["events"] == []
            assert [p["value"] for p in result["points"] if p["metric"] == "ping_loss"] == [loss]
            assert all("target_ip=" + address in p["raw_ref"] for p in result["points"])
        assert all(p["value"] is None for p in second["points"] if p["metric"] == "ping_rtt")
        assert "target_ip" not in overview["query"] and overview["events"]
        assert overview["points"][0]["value"] == pytest.approx(400 / 7)
        short = query(target_ip="10.0.0.1", end_time="2026-11-20T17:01:20+08:00")
        assert all(p["timestamp"] <= "2026-11-20T09:01:20.000Z" for p in short["points"])
        assert query(target_ip="192.0.2.55")["points"] == []
        assert query(target_ip="192.0.2.2", mr_id="mr-missing")["points"] == []
        assert query(target_ip="192.0.2.2", start_time="2027-01-01T00:00:00Z", end_time="2027-01-01T01:00:00Z")["points"] == []
        assert client.get(url, params=base | {"target_ip": "192.0.2.2", "expected_site_id": "other-line"}).status_code == 409
        for params in ({"target_ip": "not-an-IP"}, {"target_ip": "192.0.2.2", "metric": "mr_online"}):
            assert client.get(url, params=base | params).status_code == 400
    assert (root / "index.sqlite").read_bytes() == before


def test_legacy_archive_missing_target_column_does_not_return_overview_as_address_evidence(tmp_path):
    from netconsole.services.ground_unattended.history_v2_archive import GroundArchiveHistoryV2Error

    root = _archive_fixture(tmp_path, seed=lambda db: db.execute("ALTER TABLE ground_unattended_ping_summaries DROP COLUMN target_ip"))
    service = GroundArchiveHistoryV2Service(root)
    opts = dict(metrics=["ping_rtt"], resolution="1m", start_time="2026-11-20T08:59:00Z", end_time="2026-11-20T09:03:00Z")
    assert service.query(**opts)["points"]
    with pytest.raises(GroundArchiveHistoryV2Error, match="未保存 Ping 目标地址"):
        service.query(**opts, target_ip="192.0.2.20")


def test_scoped_archive_unknown_rtt_with_success_is_not_projected_as_zero(tmp_path):
    def seed(db):
        db.execute("UPDATE ground_unattended_ping_summaries SET avg_rtt_ms=NULL WHERE id=2")

    service = GroundArchiveHistoryV2Service(_archive_fixture(tmp_path, seed=seed))
    result = service.query(metrics=["ping_rtt"], resolution="1m", target_ip="10.0.0.1",
                           start_time="2026-11-20T08:59:00Z", end_time="2026-11-20T09:03:00Z")
    assert [p["value"] for p in result["points"]] == [11, None, 31]


def test_archive_http_loss_context_retains_reported_clocks_only_on_request(tmp_path, monkeypatch):
    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode

    def seed(db):
        for row in (
            (2, "hzl10", "2026-11-20T17:00:04+08:00", "mr-1"),
            (3, "other-line", "2026-11-20T17:00:04+08:00", "mr-1"),
            (4, "hzl10", "2026-11-20T17:00:04+08:00", "other-mr"),
            # A projected timestamp alone cannot establish the original offset.
            (5, "hzl10", "2026-11-20 09:00:04", "mr-1"),
        ):
            db.execute(
                "INSERT INTO ground_unattended_events (id,site_id,ts,mr_id,event_type,title) "
                "VALUES (?,?,?,?,'observation','archive event')", row,
            )

        db.executemany(
            "INSERT INTO ground_unattended_events (id,site_id,ts,mr_id,event_type,title) "
            "VALUES (?,?,?,'mr-busy','observation','archive event')",
            [
                (row_id, "hzl10", "2026-11-20T09:00:04Z")
                for row_id in range(21, 120)
            ] + [
                (20, "hzl10", "2026-11-20T17:00:04+08:00"),
                (120, "hzl10", "2026-11-20T17:00:03+08:00"),
                (121, "other-line", "2026-11-20T09:00:01Z"),
            ],
        )

    root = _archive_fixture(tmp_path, seed=seed)
    original = (root / "index.sqlite").read_bytes()
    monkeypatch.setenv(ARCHIVE_ROOT_ENV, str(root))
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=tmp_path / "isolated-app"))
    url = "/api/rail-transit/ground-unattended/history-v2/archive"
    params = {"expected_site_id": "hzl10", "mr_id": "mr-1", "metric": "ping_loss", "resolution": "raw",
              "start_time": "2026-11-20T09:00:00Z", "end_time": "2026-11-20T09:02:00Z"}
    with TestClient(app) as client:
        app.state.ground_unattended_application_service = SimpleNamespace(current_site_id=lambda: "hzl10")

        def query(**extra):
            response = client.get(url, params=params | extra)
            assert response.status_code == 200, response.text
            if extra.get("archive_clock_evidence"):
                assert response.headers["Cache-Control"] == "no-store"
            else:
                assert "Cache-Control" not in response.headers
            return response.json()

        legacy = query()
        assert "archive_clock_evidence" not in legacy["query"]
        assert all("archive_timestamp" not in row for row in legacy["points"] + legacy["events"])
        def deny_response_cache(*args, **kwargs):
            pytest.fail("evidence request attempted to use the response cache")

        with monkeypatch.context() as patch:
            patch.setattr(GroundArchiveHistoryV2Service, "_query_cache_get", deny_response_cache)
            patch.setattr(GroundArchiveHistoryV2Service, "_query_cache_set", deny_response_cache)
            proof = query(archive_clock_evidence=True)
            assert query(archive_clock_evidence=True) == proof
        assert proof["cache"] == "miss" and proof["query"]["archive_clock_evidence"]
        assert proof["points"][0]["archive_timestamp"] == "2026-11-20T17:00:00+08:00"
        events = {row["event_id"]: row for row in proof["events"]}
        assert set(events) == {"archive-event-1", "archive-event-2", "archive-event-5"}
        assert events["archive-event-2"]["archive_timestamp"] == "2026-11-20T17:00:04+08:00"
        assert events["archive-event-2"]["timestamp"] == "2026-11-20T09:00:04.000Z"
        assert events["archive-event-5"]["archive_timestamp"] == "2026-11-20 09:00:04"
        assert proof["events_truncated"] is False
        capped = query(archive_clock_evidence=True, limit=100, mr_id="mr-busy")
        assert capped["events_truncated"] is True and not capped["truncated"]
        assert len(capped["events"]) == 100
        assert [event["event_id"] for event in capped["events"]] == [
            f"archive-event-{event_id}" for event_id in [120, *range(20, 119)]
        ]
        assert capped["events"][0]["archive_timestamp"] == "2026-11-20T17:00:03+08:00"
        assert capped["events"][0]["timestamp"] == "2026-11-20T09:00:03.000Z"
        assert capped["events"][1]["timestamp"] == capped["events"][2]["timestamp"]
        exact = query(archive_clock_evidence=True, limit=101, mr_id="mr-busy")
        assert exact["events_truncated"] is False and len(exact["events"]) == 101
        assert "events_truncated" not in query(limit=100, mr_id="mr-busy")
        assert query() == legacy | {"cache": "hit"}
        for extra in ({"target_ip": "10.0.0.1"}, {"expected_site_id": ""}):
            assert client.get(url, params=params | extra | {"archive_clock_evidence": True}).status_code == 400
        assert client.get(url, params=params | {"expected_site_id": "other-line", "archive_clock_evidence": True}).status_code == 409
    assert (root / "index.sqlite").read_bytes() == original


def test_archive_wmesh_reads_explicit_events_without_clock_or_peer_inference(tmp_path, monkeypatch):
    import hashlib

    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode

    table = "ground_unattended_wmesh_events"

    def seed(db):
        for field in ("run_id", "train_id", "mr_role", "receive_time", "device_time", "event_time_source",
                      "previous_peer_mac", "peer_mac", "section", "data_quality"):
            db.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT")
        base = {
            "site_id": "hzl10", "device_uuid": "mr-1", "event_type": "MESH_ACTIVELINK_SWITCH",
            "run_id": "run-alpha", "train_id": "vehicle-01", "mr_role": "BACKUP",
            "receive_time": "2026-11-20T17:01:00.125+08:00", "device_time": None,
            "event_time": "2026-11-20 16:00:00", "event_time_source": "RECEIVE_TIME",
            "previous_peer_mac": "02:00:00:00:00:01", "peer_mac": "02:00:00:00:00:02",
            "section": "S1/S2", "data_quality": "COMPLETE", "raw_file_id": "fabricated-fixture",
        }
        for row_id, changes in [
            (2, {}),  # Equal content, independently received raw lines.
            (3, {}),
            (4, {"receive_time": "2026-11-20T09:01:01Z", "device_time": "raw device clock", "mr_role": "PRIMARY"}),
            (5, {"receive_time": "2026-11-20T09:01:02Z", "previous_peer_mac": "0200-0000-0002"}),
            (6, {"receive_time": "2026-11-20T09:01:03Z", "raw_file_id": "", "previous_peer_mac": "",
                 "data_quality": "CLOCK_JUMP", "train_id": "", "section": ""}),
            (7, {"event_type": "MESH_LINKUP"}),
            (8, {"site_id": "external"}),
            (9, {"device_uuid": "other-mr"}),
            (10, {"receive_time": "2026-11-20 09:01:01"}),  # No timezone.
            (11, {"receive_time": "2026-11-20T09:01:01-00:00"}),  # Unknown offset.
            (12, {"receive_time": "2026-11-20T09:02:00.000001Z"}),  # Outside even at submillisecond edge.
            (13, {"receive_time": "2026-11-20T09:01:04Z", "previous_peer_mac": "02:00:00:00:00:01" + " " * 2000,
                  "raw_file_id": "X" * 2000, "section": "Y" * 4096}),
            (14, {"receive_time": "2026-11-20T09:01:04.5Z", "raw_line_number": 0}),
            *[(i, {"receive_time": "2026-11-20T09:01:05Z"}) for i in range(20, 137)],
        ]:
            row = {**base, "id": row_id, "raw_line_number": row_id, **changes}
            db.execute(
                f"INSERT INTO {table} ({', '.join(row)}) VALUES ({','.join('?' for _ in row)})",
                list(row.values()),
            )

    archive = _archive_fixture(tmp_path, seed=seed)
    blob = archive / "index.sqlite"
    before = hashlib.sha256(blob.read_bytes()).hexdigest()
    monkeypatch.setenv(ARCHIVE_ROOT_ENV, str(archive))
    app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=tmp_path / "application"))
    params = {"expected_site_id": "hzl10", "mr_id": "mr-1",
              "start_time": "2026-11-20T09:00:00Z", "end_time": "2026-11-20T09:02:00Z"}
    url = "/api/rail-transit/ground-unattended/history-v2/archive"

    with TestClient(app) as client:
        app.state.ground_unattended_application_service = SimpleNamespace(current_site_id=lambda: "hzl10")
        response = client.get(f"{url}/wmesh-switches", params=params)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        page = response.json()
        assert page["source_type"] == "WMESH_SYSLOG" and page["clock_basis"] == "RECEIVE_TIME"
        assert page["truncated"] and len(page["items"]) == 100
        rows = {item["id"]: item for item in page["items"]}
        assert not {1, 7, 8, 9, 10, 11, 12} & rows.keys()
        assert rows[2]["raw_line_number"] == 2 and rows[3]["raw_line_number"] == 3
        assert rows[2]["receive_time"] == "2026-11-20T17:01:00.125+08:00"
        assert rows[2]["device_time"] is None and rows[2]["event_time"] == "2026-11-20 16:00:00"
        assert rows[2]["mr_role"] == "BACKUP" and rows[2]["evidence_flags"] == ["RECEIVE_CLOCK_OVERLAP"]
        assert rows[2]["direction_status"] == rows[3]["direction_status"] == "undetermined"
        assert rows[4]["direction_status"] == "reported" and rows[4]["device_time"] == "raw device clock"
        assert rows[4]["mr_role"] == "PRIMARY"
        assert rows[5]["evidence_flags"] == ["PEER_CONFLICT"]
        assert rows[6]["evidence_flags"] == ["RAW_LOCATOR_MISSING", "SOURCE_QUALITY_NOT_COMPLETE", "PEER_MISSING_OR_INVALID"]
        assert rows[6]["train_id"] == rows[6]["section"] == "" and rows[6]["raw_line_number"] is None
        assert rows[13]["raw_file_id"] is rows[13]["previous_peer_mac"] is rows[13]["section"] is None
        assert rows[13]["direction_status"] == "undetermined"
        assert rows[14]["evidence_flags"] == ["RAW_LOCATOR_MISSING"]
        assert rows[14]["raw_file_id"] is None and rows[14]["raw_line_number"] is None
        for extra, status in [
            ({"expected_site_id": "external"}, 409), ({"mr_id": "all"}, 400),
            ({"start_time": "2026-11-20T09:00:00"}, 400),
            ({"start_time": "2026-11-20T09:00:00-0000"}, 400),
            ({"start_time": "2026-11-20T09:00:00+00:60"}, 400),
            ({"start_time": "0001-01-01T00:00:00+01:00"}, 400),
            ({"end_time": "2026-11-23T09:00:00Z"}, 400),
        ]:
            assert client.get(f"{url}/wmesh-switches", params=params | extra).status_code == status
        assert client.get(f"{url}/wmesh-switches", params=params | {"mr_id": "missing"}).json()["items"] == []
        legacy = client.get(url, params=params).json()
        assert "clock_basis" not in legacy and "source_type" not in legacy
    assert hashlib.sha256(blob.read_bytes()).hexdigest() == before


def test_wmesh_switch_insufficient_legacy_schema_is_explicit(tmp_path):
    from netconsole.services.ground_unattended.history_v2_archive import GroundArchiveHistoryV2Error

    archive = GroundArchiveHistoryV2Service(_archive_fixture(tmp_path))
    with pytest.raises(GroundArchiveHistoryV2Error, match="缺少用于核实切换的字段"):
        archive.wmesh_switch_evidence(
            mr_id="mr-1", start_time="2026-11-20T09:00:00Z", end_time="2026-11-20T09:01:00Z",
        )
