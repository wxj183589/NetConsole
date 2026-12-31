"""W298 candidate tests for cross-source Online MR timeline semantics.

These tests intentionally exercise the existing query service through its
session/database boundary.  They do not change the production time policy:
they make the current merge order, dual-time preservation and page stability
observable for a Windows/CI run.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended.monitoring import indexed_evidence, monitoring_range
from test_online_mr_query_service import _metric_database, _service, _session


def test_three_timeline_sources_merge_by_display_time_and_keep_time_fields(tmp_path: Path) -> None:
    service = _service(tmp_path)
    session = _session(service, "w298-three-source")
    database = session / "parsed" / "online_diagnosis.sqlite"
    _metric_database(database)

    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM analysis_events")
        connection.execute("DELETE FROM switch_history_events")
        connection.execute("DELETE FROM switch_realtime_events")
        connection.execute(
            "INSERT INTO analysis_events VALUES (?, ?, 'diagnosis', 'info', ?, '{}')",
            (17, "2026-07-13 10:00:03", "analysis-after-switch"),
        )
        connection.execute(
            "INSERT INTO switch_history_events "
            "(id, event_time_local, event_time_device, radio, old_peer_name, old_peer_mac, old_rssi, "
            "new_peer_name, new_peer_mac, new_rssi, switch_reason_text, raw_file, raw_line_start, raw_line_end) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (23, "2026-07-13 10:00:01", "2026-07-13 18:00:01+08:00", 1, "old-h", "aa", -81,
             "new-h", "bb", -55, "history-first", "raw/history", 1, 2),
        )
        connection.execute(
            "INSERT INTO switch_realtime_events "
            "(id, device_time, old_peer_name, old_peer_mac, old_rssi, new_peer_name, new_peer_mac, "
            "new_rssi, switch_reason_text, raw_file, raw_line_start, raw_line_end) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (31, "2026-07-13 10:00:02", "old-r", "cc", -77, "new-r", "dd", -49,
             "realtime-middle", "raw/realtime", 3, 4),
        )

    pages = [
        service.query_timeline("site-a", "w298-three-source", limit=1, offset=offset)
        for offset in range(3)
    ]
    rows = [page[0] for page in pages]

    assert [(row.event_id, row.source) for row in rows] == [
        ("switch-23", "switch_history"),
        ("switch-realtime-31", "switch_realtime"),
        ("analysis-17", "analysis"),
    ]
    assert rows[0].local_time == "2026-07-13 10:00:01"
    assert rows[0].device_time == "2026-07-13 18:00:01+08:00"
    assert rows[1].local_time is None
    assert rows[1].device_time == "2026-07-13 10:00:02"
    assert rows[2].local_time == "2026-07-13 10:00:03"
    assert rows[2].device_time is None


def test_three_timeline_source_page_is_idempotent_for_repeated_offset(tmp_path: Path) -> None:
    service = _service(tmp_path)
    session = _session(service, "w298-repeat-page")
    database = session / "parsed" / "online_diagnosis.sqlite"
    _metric_database(database)

    first = service.query_timeline("site-a", "w298-repeat-page", limit=2, offset=1)
    repeated = service.query_timeline("site-a", "w298-repeat-page", limit=2, offset=1)

    assert [row.model_dump() for row in repeated] == [row.model_dump() for row in first]
    assert len({row.event_id for row in first}) == len(first)


def test_ground_wmesh_list_and_monitoring_keep_device_and_receive_times_separate(tmp_path: Path) -> None:
    database = tmp_path / "ground.sqlite"
    repository = GroundUnattendedRepository(database, site_id="site-a")
    repository.insert_wmesh_events([
        {
            "run_id": "run-time",
            "device_uuid": "mr-1",
            "event_type": "MESH_ACTIVELINK_SWITCH",
            "event_family": "WMESH",
            "device_time": "2026-11-07T11:10:00Z",
            "receive_time": "2026-11-07T11:10:30Z",
            "event_time": "2026-11-07T11:10:00Z",
            "event_time_source": "DEVICE_TIME",
            "data_quality": "COMPLETE",
            "peer_name": "device-first",
            "details": {"source": "w298"},
        },
        {
            "run_id": "run-time",
            "device_uuid": "mr-1",
            "event_type": "MESH_ACTIVELINK_SWITCH",
            "event_family": "WMESH",
            "device_time": "2026-11-07T11:10:20Z",
            "receive_time": "2026-11-07T11:10:21Z",
            "event_time": "2026-11-07T11:10:20Z",
            "event_time_source": "DEVICE_TIME",
            "data_quality": "COMPLETE",
            "peer_name": "receive-first",
            "details": {"source": "w298"},
        },
    ])

    listed = repository.list_wmesh_events(run_id="run-time", mr_id="mr-1", limit=2)
    start, end = monitoring_range("2026-11-07T11:09:00Z", "2026-11-07T11:11:00Z")
    monitored, truncated = indexed_evidence(
        database, site_id="site-a", run_id="run-time", mr_uuid="mr-1", start=start, end=end,
    )

    assert not truncated
    assert {row["peer_name"] for row in listed} == {"device-first", "receive-first"}
    assert {row["event_time_source"] for row in listed} == {"DEVICE_TIME"}
    assert all(row["device_time"] and row["receive_time"] for row in listed)
    assert {row["peer_name"] for row in monitored} == {"device-first", "receive-first"}
    assert all(row["device_time"] and row["receive_time"] for row in monitored)
    assert datetime.fromisoformat(monitored[0]["device_time"].replace("Z", "+00:00")).tzinfo == timezone.utc
