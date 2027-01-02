"""Bounded contract tests for the V2 cross-source vehicle quality report."""

from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from netconsole.backend import v2_cross_source_vehicle_quality as composite
from netconsole.backend.v2_vehicle_quality_workbook import render_vehicle_quality_report
from netconsole.repositories.v2_product_export_tasks import VehicleQualityExportRequest


def _event(source, timestamp_ns, event_id, *, outcome=None, rtt_ms=None, state="OBSERVED"):
    return composite._event(
        source=source, timestamp_ns=timestamp_ns, event_id=event_id,
        event_type=source.lower(), state=state, outcome=outcome, rtt_ms=rtt_ms,
        details={"device_id": "11", "address_id": "22"},
        raw_reference={"kind": source, "receipt_sha256": "a" * 64},
    )


def test_global_cursor_round_trip_and_scope_binding():
    scope = composite._scope_digest(
        site_id=1, launch_id="a" * 32, vehicle_id=11, assignment_id=22,
        start="2026-01-01T00:00:00.000Z", before="2026-01-02T00:00:00.000Z",
        sources=("QUICK_PING", "HEARTBEAT"),
    )
    key = (1_000, composite._SOURCE_ORDER["HEARTBEAT"], "heartbeat:2")
    cursor = composite.encode_global_cursor(scope, key)
    assert composite.decode_global_cursor(cursor, scope) == key
    with pytest.raises(ValueError, match="scope"):
        composite.decode_global_cursor(cursor, "b" * 32)


def test_native_mr_history_keeps_nanoseconds_in_composite_events(monkeypatch):
    stamps = ("2026-12-30T01:02:03.123456789Z", "2026-12-30T01:02:03.123456790Z")
    items = [
        {
            "received_utc": stamp, "device_id": "11", "address_id": "22", "role": "BACKUP",
            "vehicle_location": {"status": "MATCHED", "vehicle_id": "71"},
            "fact": {"outcome": "OBSERVED", "observations": []},
            "raw_ref": {"task_id": str(task), "collection_id": str(task + 10)},
        }
        for task, stamp in enumerate(stamps, start=1)
    ]
    first_ns = composite.history_epoch_nanos(stamps[0])

    def read_page(*args, cursor, **kwargs):
        if cursor is None:
            return {"items": items[:1], "has_more": True,
                    "next_cursor": {"received_ns": str(first_ns), "task_id": "1"}}
        assert cursor == (first_ns, 1)
        return {"items": items[1:], "has_more": False, "next_cursor": None}

    monkeypatch.setattr(composite, "_read_vehicle_mr_history_page", read_page)
    rows = composite._mr_events(None, None, site_id=1, launch_id="a" * 32, vehicle_id=71, assignment_id=72,
                                 kind="MR_MESH_LINK", start="2026-12-30T01:00:00.000Z",
                                 before="2026-12-30T02:00:00.000Z", identity=SimpleNamespace(source_id=3, generation_id=4))
    assert [row["timestamp_ns"] for row in rows] == [str(first_ns), str(first_ns + 1)]
    assert [row["event_id"] for row in rows] == [f"mr_mesh_link:1:11:{first_ns}", f"mr_mesh_link:2:12:{first_ns + 1}"]


def test_global_cursor_carries_independent_native_stream_positions():
    scope = "c" * 32
    positions = {
        "QUICK_PING": {"kind": "probe", "received_utc": "2026-01-01T00:00:00.000Z",
                       "collection_id": "11", "sequence": "2"},
        "MR:MR_CHANNEL_BUSY": {"kind": "mr", "received_ns": "1000", "task_id": "12"},
    }
    cursor = composite.encode_global_cursor(scope, (1_000, composite._SOURCE_ORDER["MR"], "mr:1"), positions)
    key, decoded = composite._decode_global_cursor_state(cursor, scope)
    assert key == (1_000, composite._SOURCE_ORDER["MR"], "mr:1")
    assert decoded == positions


def test_continuation_can_skip_full_stats_and_use_bounded_reader(monkeypatch):
    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=1), launch_id="a" * 32)
    first_event = _event("QUICK_PING", 60_000_000_000, "quick-ping:1", outcome="REPLY", rtt_ms=0)
    second_event = _event("QUICK_PING", 60_100_000_000, "quick-ping:2", outcome="REPLY", rtt_ms=1)

    monkeypatch.setattr(composite, "_read_all", lambda *args, **kwargs: ([
        composite._with_stream_cursor(first_event), composite._with_stream_cursor(second_event),
    ], {
        source: {"state": "AVAILABLE", "count": 1} for source in composite._SOURCES
    }))
    first = composite.query_cross_source_vehicle_quality(
        runtime, vehicle_id=11, assignment_id=22,
        received_from="2026-01-01T00:00:00.000Z", received_before="2026-01-01T01:00:00.000Z",
        limit=1, sources=("QUICK_PING",),
    )
    assert first["stats_complete"] is True and first["stats"] is not None
    assert first["next_cursor"]

    calls = []
    monkeypatch.setattr(composite, "_read_bounded_page", lambda *args, **kwargs: (
        calls.append(kwargs) or ([second_event], {"QUICK_PING": {"state": "AVAILABLE", "count": 1}}, False)
    ))
    second = composite.query_cross_source_vehicle_quality(
        runtime, vehicle_id=11, assignment_id=22,
        received_from="2026-01-01T00:00:00.000Z", received_before="2026-01-01T01:00:00.000Z",
        limit=1, after=first["next_cursor"], sources=("QUICK_PING",), include_stats=False,
    )
    assert calls and second["stats_complete"] is False and second["stats"] is None
    assert second["events"][0]["event_id"] == "quick-ping:2"



@pytest.mark.parametrize("source,kind", [("MESH", "MR_MESH_LINK"), ("MR", "MR_RADIO_STATISTICS")])
@pytest.mark.parametrize("second_fraction", ("123456789", "123456790"))
def test_mr_continuation_reads_with_the_held_local_source(monkeypatch, second_fraction, source, kind):
    start = "2026-01-01T00:00:00.000Z"
    before = "2026-01-01T01:00:00.000Z"
    timestamps = ("2026-01-01T00:00:01.123456789Z", f"2026-01-01T00:00:01.{second_fraction}Z")
    keys = [(composite.history_epoch_nanos(timestamp), task_id)
            for timestamp, task_id in zip(timestamps, (9, 10), strict=True)]
    lease = []

    @contextmanager
    def hold_local_source(site):
        lease.append(True)
        try:
            yield SimpleNamespace(source_id=3, generation_id=4)
        finally:
            lease.pop()

    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=1), launch_id="a" * 32,
                              hold_site=lambda: nullcontext((None, None, None)),
                              hold_local_source=hold_local_source)
    monkeypatch.setattr(composite, "_read_assignment", lambda *args, **kwargs: {
        "device_id": 11, "address_id": 22, "role": "PRIMARY", "effective_from": start, "effective_until": None,
    })

    def read_mr_page(*args, source_id, generation_id, cursor, **kwargs):
        assert lease and (source_id, generation_id) == (3, 4)
        if kwargs["kind"] != kind:
            return {"items": [], "has_more": False}
        assert cursor is None or cursor == keys[0]
        items = [
            {"received_utc": timestamp, "device_id": "11", "address_id": "22", "role": "PRIMARY",
             "vehicle_location": {}, "fact": {"outcome": "OBSERVED", "radio": 2},
             "raw_ref": {"kind": kind, "task_id": str(key[1]), "collection_id": "3"}}
            for timestamp, key in zip(timestamps, keys, strict=True) if cursor is None or key > cursor
        ]
        return {"items": items, "has_more": False}

    monkeypatch.setattr(composite, "_read_vehicle_mr_history_page", read_mr_page)
    query = dict(vehicle_id=11, assignment_id=22, received_from=start, received_before=before, sources=(source,))
    first = composite.query_cross_source_vehicle_quality(runtime, **query, limit=1)
    assert first["next_cursor"] and not lease
    assert first["stats"][source]["valid_observations"] == 2
    second = composite.query_cross_source_vehicle_quality(
        runtime, **query, limit=1, after=first["next_cursor"], include_stats=False,
    )
    assert not second["next_cursor"] and not lease
    events = first["events"] + second["events"]
    assert [event["event_id"] for event in events] == [f"{kind.lower()}:{task_id}:3:{ns}" for ns, task_id in keys]
    assert [event["timestamp_ns"] for event in events] == [str(ns) for ns, _ in keys]


@pytest.mark.parametrize("limit", (32, 33, 64))
def test_radio_continuation_fills_public_page_with_bounded_native_reads(monkeypatch, limit):
    start = "2026-01-01T00:00:00.000Z"
    before = "2026-01-01T01:00:00.000Z"
    stamp = "2026-01-01T00:00:01.123456789Z"
    received_ns = composite.history_epoch_nanos(stamp)
    runtime = SimpleNamespace(
        enrollment=SimpleNamespace(site_id=1), launch_id="a" * 32,
        hold_site=lambda: nullcontext((None, None, None)),
        hold_local_source=lambda _site: nullcontext(SimpleNamespace(source_id=3, generation_id=4)),
    )
    monkeypatch.setattr(composite, "_read_assignment", lambda *args, **kwargs: {
        "device_id": 11, "address_id": 22, "role": "PRIMARY",
        "effective_from": start, "effective_until": None,
    })
    reads = []
    total = 2 * limit + 1

    def read_mr_page(*args, kind, cursor, limit, **kwargs):
        if kind != "MR_RADIO_STATISTICS":
            return {"items": [], "has_more": False}
        after = 0 if cursor is None else cursor[1]
        reads.append((after, limit))
        last = min(after + limit, total)
        return {
            "items": [{
                "received_utc": stamp, "device_id": "11", "address_id": "22", "role": "PRIMARY",
                "vehicle_location": {}, "fact": {"outcome": "OBSERVED", "radio": 2},
                "raw_ref": {"kind": kind, "task_id": str(task), "collection_id": str(task)},
            } for task in range(after + 1, last + 1)],
            "has_more": last < total, "next_cursor": {"received_ns": str(received_ns), "task_id": str(last)},
        }

    monkeypatch.setattr(composite, "_read_vehicle_mr_history_page", read_mr_page)
    query = dict(vehicle_id=11, assignment_id=22, received_from=start, received_before=before, sources=("MR",), limit=limit)
    first = composite.query_cross_source_vehicle_quality(runtime, **query)
    reads.clear()
    second = composite.query_cross_source_vehicle_quality(runtime, **query, after=first["next_cursor"], include_stats=False)
    assert 1 <= len(reads) <= 2 and reads[0][0] == limit and all(0 < size <= 32 for _, size in reads)
    third = composite.query_cross_source_vehicle_quality(runtime, **query, after=second["next_cursor"], include_stats=False)
    assert [len(page["events"]) for page in (first, second, third)] == [limit, limit, 1]
    assert not third["has_more"]
    assert [int(event["raw_reference"]["task_id"]) for page in (first, second, third) for event in page["events"]] == list(range(1, total + 1))


def test_mr_radio_merges_same_timestamp_streams_with_independent_cursors(monkeypatch):
    start, before = "2026-01-01T00:00:00.000Z", "2026-01-01T01:00:00.000Z"
    stamp = "2026-01-01T00:00:01.123456789Z"
    ns = composite.history_epoch_nanos(stamp)
    runtime = SimpleNamespace(
        enrollment=SimpleNamespace(site_id=1), launch_id="a" * 32,
        hold_site=lambda: nullcontext((None, None, None)),
        hold_local_source=lambda _site: nullcontext(SimpleNamespace(source_id=3, generation_id=4)),
    )
    monkeypatch.setattr(composite, "_read_assignment", lambda *args, **kwargs: {
        "device_id": 11, "address_id": 22, "role": "PRIMARY",
        "effective_from": start, "effective_until": None,
    })
    tasks = {"MR_MESH_SWITCH_HISTORY": 4, "MR_CHANNEL_BUSY": 7, "MR_RADIO_STATISTICS": 10}
    damaged = False

    def read_mr_page(*args, kind, cursor, **kwargs):
        task = tasks[kind]
        if cursor is not None:
            assert cursor == (ns, task)
            return {"items": [], "has_more": False}
        if damaged and kind == "MR_CHANNEL_BUSY":
            raise ValueError("Raw receipt differs")
        return {"has_more": False, "items": [{
            "received_utc": stamp, "device_id": "11", "address_id": "22", "role": "PRIMARY",
            "vehicle_location": {}, "fact": {"outcome": "OBSERVED", "radio": 2},
            "raw_ref": {"kind": kind, "task_id": str(task), "collection_id": str(task)},
        }]}

    monkeypatch.setattr(composite, "_read_vehicle_mr_history_page", read_mr_page)
    query = dict(vehicle_id=11, assignment_id=22, received_from=start, received_before=before, sources=("MR",), limit=1)
    first = composite.query_cross_source_vehicle_quality(runtime, **query)
    second = composite.query_cross_source_vehicle_quality(runtime, **query, after=first["next_cursor"], include_stats=False)
    third = composite.query_cross_source_vehicle_quality(runtime, **query, after=second["next_cursor"], include_stats=False)
    assert [page["events"][0]["raw_reference"]["kind"] for page in (first, second, third)] == sorted(tasks)
    assert first["source_status"]["MR"] == {"state": "AVAILABLE", "count": 3}
    assert not third["has_more"]

    damaged = True
    partial = composite.query_cross_source_vehicle_quality(runtime, **(query | {"limit": 3}))
    assert partial["source_status"]["MR"] == {"state": "UNAVAILABLE", "count": 2, "reason": "ValueError"}
    assert partial["stats"]["MR"]["valid_observations"] == 2
    assert [event["raw_reference"]["kind"] for event in partial["events"]] == ["MR_MESH_SWITCH_HISTORY", "MR_RADIO_STATISTICS"]


def test_stats_keep_unknown_out_of_probe_denominator():
    events = [
        _event("QUICK_PING", 60_000_000_000, "quick-ping:1", outcome="REPLY", rtt_ms=0),
        _event("QUICK_PING", 60_100_000_000, "quick-ping:2", outcome="NO_REPLY", state="NO_REPLY"),
        _event("QUICK_PING", 60_200_000_000, "quick-ping:3", outcome=None, state="UNKNOWN"),
    ]
    stats = composite._stats(events, 0, 120_000_000_000)["QUICK_PING"]
    assert (stats["count"], stats["valid_observations"], stats["replies"], stats["no_replies"]) == (3, 2, 1, 1)
    assert stats["rtt_min_ms"] == 0 and stats["rtt_avg_ms"] == 0 and stats["rtt_p95_ms"] == 0
    assert stats["unknown"] == 1
    assert stats["position_evidence"] == {"matched": 0, "ambiguous": 0, "unknown": 3}


@pytest.mark.parametrize("start_ns,before_ns,expected", [
    (0, 60_000_000_000, 1),
    (1_000_000, 60_001_000_000, 2),
    (59_999_000_000, 60_001_000_000, 2),
    (60_000_000_000, 120_000_000_000, 1),
    (59_999_000_000, 60_000_000_000, 1),
    (0, 1, 1),
    (60_000_000_000, 60_000_000_000, 0),
])
def test_stats_count_intersecting_utc_minute_buckets(start_ns, before_ns, expected):
    # The receive window is start-inclusive/before-exclusive, not elapsed minutes.
    stats = composite._stats([], start_ns, before_ns)
    assert all(row["window_minutes"] == expected for row in stats.values())


def test_cross_source_query_and_export_share_utc_minute_window(monkeypatch, tmp_path):
    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=1), launch_id="a" * 32)
    start = "2026-01-01T00:00:59.999Z"
    before = "2026-01-01T00:01:00.001Z"
    events = [
        _event("MESH", composite.history_epoch_nanos(start), "mesh:1", outcome="OBSERVED"),
        _event("MESH", composite.history_epoch_nanos(before) - 1, "mesh:2", outcome="OBSERVED"),
    ]
    statuses = {source: {"state": "AVAILABLE", "count": int(source == "MESH") * 2}
                for source in composite._SOURCES}
    monkeypatch.setattr(composite, "_read_all", lambda *args, **kwargs: (events, statuses))
    page = composite.query_cross_source_vehicle_quality(
        runtime, vehicle_id=11, assignment_id=22, received_from=start, received_before=before,
        sources=("MESH",),
    )
    snapshot_path = tmp_path / "minute-window.json"
    digest = composite.prepare_cross_source_snapshot(
        runtime, snapshot_path, vehicle_id=11, assignment_id=22,
        received_from=start, received_before=before,
    )
    payload = snapshot_path.read_bytes()
    assert sha256(payload).hexdigest() == digest
    snapshot = json.loads(payload)
    assert page["stats"]["MESH"] == snapshot["stats"]["MESH"]
    stats = page["stats"]["MESH"]
    assert stats["coverage_minutes"] == stats["window_minutes"] == 2
    assert snapshot["rows"] == events


def test_position_evidence_keeps_vehicle_identity_but_refuses_current_ap_inference():
    event = _event("MESH", 60_000_000_000, "mesh:1")
    event["details"]["vehicle_location"] = {
        "status": "MATCHED", "vehicle_id": "71", "fleet_code": "车组71",
    }
    event["details"].pop("position_evidence")
    # The generic event constructor has already applied the same projection;
    # rebuilding it proves that a known vehicle/address assignment does not
    # become a physical AP location without event-time Radio/BSSID evidence.
    evidence = composite._position_evidence(event["details"])
    assert evidence == {
        "status": "UNKNOWN",
        "reason": "EVENT_TIME_RADIO_BSSID_BINDING_UNAVAILABLE",
        "vehicle_identity_status": "MATCHED",
        "vehicle_id": "71",
        "fleet_code": "车组71",
    }


def test_explicit_verified_position_evidence_is_preserved_and_counted():
    event = _event("SYSLOG", 60_000_000_000, "syslog:1")
    event["details"]["position_evidence"] = {
        "status": "MATCHED", "ap_device_id": "301", "site_id": "8", "section": "S1",
        "evidence": "EVENT_TIME_RADIO_BSSID_VALIDITY",
    }
    evidence = composite._position_evidence(event["details"])
    assert evidence["status"] == "MATCHED" and evidence["ap_device_id"] == "301"
    stats = composite._stats([event], 0, 120_000_000_000)["SYSLOG"]
    assert stats["position_evidence"] == {"matched": 1, "ambiguous": 0, "unknown": 0}


def test_composite_workbook_contains_source_summary_and_timeline(tmp_path: Path):
    reported_time = "2026-01-01T08:00:00.123456789+08:00"
    event_time_ns = "1767225600123456789"
    mac_evidence = {"period_id": "9007199254740995", "mac_kind": "MESH_PEER_RADIO_MAC", "mac": "0200000000b1"}
    position = {"status": "MATCHED", "reason": "EVENT_TIME_FIT_AP_AND_RAIL_SEGMENT_VERIFIED", "ap_device_id": "9007199254740993",
                "segment_id": 31, "from_station_id": 41, "to_station_id": 42, "event_time_ns": event_time_ns,
                "device_time_with_offset": reported_time, "mac_evidence": mac_evidence}
    matched = _event("SYSLOG", 1_767_225_600_987_654_321, "syslog:1")
    matched["details"]["position_evidence"] = position
    matched["raw_reference"] = {"task_id": "40", "sequence": "7"}
    ambiguous = _event("SYSLOG", 1_767_225_600_987_654_322, "syslog:2")
    ambiguous["details"]["position_evidence"] = position | {"status": "AMBIGUOUS", "reason": "FIT_AP_RADIO_AMBIGUOUS"}
    snapshot = {
        "selection": {"site_id": 1, "launch_id": "a" * 32, "vehicle_id": 11,
                      "assignment_id": 22, "kind": "CROSS_SOURCE",
                      "received_from": "2026-01-01T00:00:00.000Z", "received_before": "2026-01-01T01:00:00.000Z"},
        "window": {"received_from": "2026-01-01T00:00:00.000Z", "received_before": "2026-01-01T01:00:00.000Z",
                   "frozen_at": "2026-01-01T00:00:01.000Z"},
        "source_status": {"QUICK_PING": {"state": "AVAILABLE", "count": 1}},
        "stats": {"QUICK_PING": {"count": 1, "valid_observations": 1, "replies": 1, "no_replies": 0,
                                  "unknown": 0, "error": 0, "rtt_count": 1, "rtt_avg_ms": 0,
                                  "rtt_p95_ms": 0, "coverage_minutes": 1, "first_timestamp": "2026-01-01T00:00:00.000Z",
                                  "last_timestamp": "2026-01-01T00:00:00.000Z"}},
        "rows": [_event("QUICK_PING", 1_767_225_600_000_000_000, "quick-ping:1", outcome="REPLY", rtt_ms=0),
                 matched, ambiguous],
    }
    source = tmp_path / "input.json"
    output = tmp_path / "report.xlsx"
    payload = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode()
    source.write_bytes(payload)
    result = render_vehicle_quality_report(source, __import__("hashlib").sha256(payload).hexdigest(), output)
    assert result.row_count == 3 and output.exists() and output.stat().st_size == result.size_bytes
    from openpyxl import load_workbook
    workbook = load_workbook(output, read_only=True)
    assert workbook.sheetnames == ["报告范围", "质量汇总", "跨来源时间轴"]
    columns, unknown, matched_row, ambiguous_row = workbook["跨来源时间轴"].values
    assert [row[columns.index("实际位置状态")] for row in (unknown, matched_row, ambiguous_row)] == [
        "UNKNOWN", "MATCHED", "AMBIGUOUS",
    ]
    assert matched_row[columns.index("位置证据说明")] == "EVENT_TIME_FIT_AP_AND_RAIL_SEGMENT_VERIFIED"
    assert ambiguous_row[columns.index("位置证据说明")] == "FIT_AP_RADIO_AMBIGUOUS"
    assert matched_row[columns.index("事件时间 UTC")] == "2026-01-01T00:00:00.987654321Z"
    assert json.loads(matched_row[columns.index("任务/Raw 证据")]) == matched["raw_reference"]
    location = columns.index("位置 AP ID")
    assert matched_row[location:-1] == ("9007199254740993", "31", "41", "42", reported_time, event_time_ns)
    assert json.loads(matched_row[-1]) == mac_evidence
    assert unknown[location:] == ambiguous_row[location:] == (None,) * 7
    workbook.close()


def test_export_request_admits_composite_report_kind():
    request = VehicleQualityExportRequest(
        vehicle_id=11, assignment_id=22, device_id=33, address_id=44, role="PRIMARY",
        effective_from="2026-01-01T00:00:00.000Z", effective_until=None,
        kind="CROSS_SOURCE", received_from="2026-01-01T00:00:00.000Z",
        received_before="2026-01-01T01:00:00.000Z",
    )
    assert request.kind == "CROSS_SOURCE"
