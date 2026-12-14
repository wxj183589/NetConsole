from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from netconsole.services.ground_unattended.history_v2_archive import (
    GroundArchiveHistoryV2Service,
)


def _archive_fixture(tmp_path: Path) -> Path:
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
