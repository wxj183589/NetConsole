import json
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from scripts.storage.verify_v1_ping_history import (
    ReplaySelection,
    SegmentSelection,
    UnboundReplaySelection,
    read_replay_page,
    read_unbound_replay_page,
    verify_segment,
)


@pytest.fixture
def scope():
    records = {"organizations": [], "devices": [{"device_id":5,"org_id":None,"name":"MR","kind":"mr","retired":False}],
                   "management_addresses": [{"address_id":10,"device_id":5,"role":"PRIMARY","address":"192.0.2.1"},
                                         {"address_id":11,"device_id":5,"role":"BACKUP","address":"192.0.2.2"}],
                   "ports": [], "fit_ap_ac": []}
    snapshot = json.dumps({"kind": "netconsole-v2-static-snapshot","schema": 1,"site_id": 8,"records": records},
                          sort_keys=True,separators=(",",":")).encode()

    def lookup(*, source_site, device_uuid):
        assert source_site == "old-site"
        if device_uuid != "known":
            raise ValueError("unknown device")
        return 5

    return SimpleNamespace(source_site="old-site",target_site=8,target_static_sha256=sha256(snapshot).hexdigest(),
                           source_sha256="a"*64,device_id_for_uuid=lookup), snapshot


def _quick(*, seq=6183, ip="192.0.2.1", role="PRIMARY", uid="known", stamp="2026-12-17T18:59:59.894+08:00",
           ok=False, rtt_ms=None):
    return {"site_id": "old-site","report_schema": 2,"quick_ping_run_id": "old-run","mr_id": uid,"address_role": role,
                "target_ip": ip,"received_at": stamp,"sample": {"seq": seq,"target": ip,"ts": stamp,"ok": ok,"rtt_ms": rtt_ms}}


def _selected(profile, *rows):
    raw = b"".join(json.dumps(row).encode() + b"\r\n" for row in rows)
    return raw, SegmentSelection(profile,"old-site","old-run",sha256(raw).hexdigest(),len(raw),len(rows))


def test_quick_ping_preserves_exact_binding_raw_sequence_and_clock(scope):
    raw, approved = _selected("QUICK_PING", _quick(seq=0), _quick())
    segment = verify_segment(raw, approved, *scope)
    assert [row.sequence for row in segment.rows] == [0,6183]
    assert [(r.device_id,r.address_id,r.declared_role) for r in segment.rows] == [(5,10,"PRIMARY")] * 2
    assert segment.rows[1].recorded_at == "2026-12-17T18:59:59.894+08:00"
    assert segment.rows[1].utc == "2026-12-17T10:59:59.894Z"
    assert segment.rows[1].offset == len(segment.rows[0].original_line)
    assert b"".join(row.original_line for row in segment.rows) == raw
    assert segment.report()["address_bound"] == 2
    assert segment.report()["source_inventory_sha256"] == "a"*64
    assert not segment.report()["native_history_written"]


@pytest.mark.parametrize("payload,reason", [
    (_quick(uid="unknown"), "DEVICE_UUID_UNRESOLVED"),
    (_quick(role=None), "HISTORICAL_ADDRESS_ROLE_MISSING"),
    (_quick(role="BACKUP"), "HISTORICAL_ADDRESS_NOT_EXACT"),
    (_quick(ip="192.0.2.2"), "HISTORICAL_ADDRESS_NOT_EXACT"),
])
def test_quick_ping_never_falls_back_to_current_static_or_ip_only(scope,payload,reason):
    raw, approved = _selected("QUICK_PING", payload)
    row, = verify_segment(raw, approved, *scope).rows
    assert row.mismatch == reason
    assert row.device_id is row.address_id is None
    assert row.original_line == raw


def test_heartbeat_position_cannot_supply_management_role_and_naive_clock_remains_original(scope):
    stamp = "2026-12-17T18:30:26.237"
    raw, approved = _selected("HEARTBEAT", {"site_id": "old-site","report_schema": 2,"automation_run_id": "old-run",
        "mr_role": "CT","target_ip": "192.0.2.1","device_uuid": "known","device_id": 5,"ts": stamp,"seq": 0,
        "ok": False,"rtt_ms": None,"warmup_ignored": False,"_heartbeat_projection": {},"sample_id": "old-run:192.0.2.1:0"})
    segment = verify_segment(raw, approved, *scope)
    row, = segment.rows
    assert row.mismatch == "HISTORICAL_ADDRESS_ROLE_MISSING"
    assert row.declared_role is row.address_id is row.device_id is row.utc is None
    assert row.original_line == raw and row.recorded_at == stamp and row.sequence == 0
    assert segment.report()["unresolved_clocks"] == 1


def test_verification_rejects_drift_duplicate_coordinates_and_wrong_site(scope):
    raw, approved = _selected("QUICK_PING", _quick())
    with pytest.raises(ValueError, match="complete bytes"):
        verify_segment(raw.replace(b"6183",b"6184"), approved, *scope)
    with pytest.raises(ValueError, match="identity reconciliation"):
        verify_segment(raw, approved, scope[0], scope[1]+b" ")
    with pytest.raises(ValueError, match="ordinal 1"):
        verify_segment(raw, replace(approved, legacy_run="another"), *scope)
    other, selected = _selected("QUICK_PING", _quick() | {"site_id":"elsewhere"})
    with pytest.raises(ValueError, match="ordinal 1"):
        verify_segment(other, selected, *scope)
    duplicate, selected = _selected("QUICK_PING", _quick(), _quick())
    with pytest.raises(ValueError, match="ordinal 2"):
        verify_segment(duplicate, selected, *scope)


def test_replay_pages_exact_bound_probes_with_a_half_open_utc_window_and_original_coordinates(scope):
    end = "2026-12-17T11:00:00.000Z"
    start = "2026-12-17T10:59:59.894Z"
    raw, approved = _selected("QUICK_PING",
        _quick(seq=9, stamp=end),
        _quick(seq=42, stamp="2026-12-17T10:59:59.900Z"),
        _quick(seq=0, ok=True, rtt_ms=0),
        _quick(seq=7, ok=None),
        _quick(seq=2, uid="unresolved"),
        _quick(seq=3, role="BACKUP"),
        _quick(seq=4, stamp="2026-12-17T10:59:59.893Z"),
        _quick(seq=5, stamp="2026-12-17T18:59:59.895"),
        _quick(seq=6, ip="192.0.2.2", role="BACKUP"),
    )
    segment = verify_segment(raw, approved, *scope)
    selection = ReplaySelection(approved, 8, 5, 10, "PRIMARY", start, end)
    first = read_replay_page(segment, selection, limit=1)
    assert first.next_cursor is not None
    second = read_replay_page(segment, selection, after=first.next_cursor, limit=2)
    assert second.next_cursor is None
    probes = first.items + second.items
    assert [(row.sequence, row.outcome, row.rtt_ms) for row in probes] == [
        (0, "SUCCESS", 0), (7, "UNKNOWN", None), (42, "FAILURE", None),
    ]
    assert [row.ordinal for row in probes] == [3, 4, 2]
    for row in probes:
        assert raw[row.offset:row.offset + len(row.original_line)] == row.original_line
    adjacent = replace(selection, received_from=end, received_before="2026-12-17T11:00:00.001Z")
    assert [row.sequence for row in read_replay_page(segment, adjacent).items] == [9]
    assert not read_replay_page(segment, replace(selection, device_id=6)).items
    assert not read_replay_page(segment, replace(selection, address_id=11)).items
    assert not read_replay_page(segment, replace(selection, role="BACKUP")).items
    backup = replace(selection, address_id=11, role="BACKUP")
    assert [row.sequence for row in read_replay_page(segment, backup).items] == [6]


def test_replay_rejects_noncanonical_bounds_wrong_source_and_stale_cursors(scope):
    raw, approved = _selected("QUICK_PING", _quick(seq=1), _quick(seq=2))
    segment = verify_segment(raw, approved, *scope)
    selection = ReplaySelection(approved, 8, 5, 10, "PRIMARY", "2026-12-17T10:59:59.894Z", "2026-12-17T11:00:00.000Z")
    cursor = read_replay_page(segment, selection, limit=1).next_cursor
    assert cursor is not None
    for other in (replace(selection, source=replace(approved, legacy_run="different")), replace(selection, target_site=9)):
        with pytest.raises(ValueError, match="verified segment or target site"):
            read_replay_page(segment, other)
    with pytest.raises(ValueError, match="canonical UTC"):
        replace(selection, received_before="2026-12-17T19:00:00.000+08:00")
    with pytest.raises(ValueError, match="canonical UTC"):
        replace(selection, received_before=selection.received_from)
    for other in (replace(selection, received_before="2026-12-17T11:30:00.000Z"), replace(selection, role="BACKUP")):
        with pytest.raises(ValueError, match="verified selection"):
            read_replay_page(segment, other, after=cursor)
    for other in (replace(segment, static_sha256="b" * 64), replace(segment, inventory_sha256="c" * 64)):
        with pytest.raises(ValueError, match="verified selection"):
            read_replay_page(other, selection, after=cursor)
    with pytest.raises(ValueError, match="does not identify a row"):
        read_replay_page(segment, selection, after=replace(cursor, ordinal=3))
    with pytest.raises(ValueError, match="page limit"):
        read_replay_page(segment, selection, limit=True)


def test_replay_preserves_heartbeat_warmup_and_null_outcomes(scope):
    stamp = "2026-12-17T18:30:26.237+08:00"
    row = {"site_id": "old-site", "report_schema": 2, "automation_run_id": "old-run", "target_ip": "192.0.2.1",
               "address_role": "PRIMARY", "device_uuid": "known", "device_id": 5, "ts": stamp, "rtt_ms": None, "_heartbeat_projection": {}}
    raw, approved = _selected("HEARTBEAT",
        row | {"seq": 0, "ok": False, "warmup_ignored": True, "sample_id": "old-run:192.0.2.1:0"},
        row | {"seq": 3, "ok": None, "warmup_ignored": False, "sample_id": "old-run:192.0.2.1:3"},
        row | {"seq": 4, "ok": True, "warmup_ignored": False, "rtt_ms": 1.25, "sample_id": "old-run:192.0.2.1:4"},
    )
    segment = verify_segment(raw, approved, *scope)
    selection = ReplaySelection(approved, 8, 5, 10, "PRIMARY", "2026-12-17T10:30:26.237Z", "2026-12-17T10:30:26.238Z")
    assert [(row.sequence, row.ok, row.warmup_ignored, row.outcome, row.rtt_ms)
            for row in read_replay_page(segment, selection).items] == [
        (0, False, True, "IGNORED_WARMUP", None),
        (3, None, False, "UNKNOWN", None),
        (4, True, False, "SUCCESS", 1.25),
    ]


@pytest.fixture
def unbound_heartbeat(scope):
    base = {"site_id": "old-site", "report_schema": 2, "automation_run_id": "old-run", "target_ip": "192.0.2.1",
            "device_uuid": "known", "device_id": 5, "ok": None, "rtt_ms": None,
            "warmup_ignored": False, "_heartbeat_projection": {}}
    rows = [
        base | {"mr_role": "CT", "ts": "2026-12-17T18:30:26.290+08:00"},
        base | {"mr_role": "CW", "ts": "2026-12-17T18:30:26.240"},
        base | {"address_role": "PRIMARY", "ts": "2026-12-17T18:30:26.240+08:00"},
        base | {"address_role": "PRIMARY", "ts": "2026-12-17T18:30:26.241"},
        base | {"device_uuid": None, "ts": "2026-12-17T10:30:26.240Z"},
        base | {"mr_role": "CT", "ts": "2026-12-17T10:30:26.300Z"},
    ]
    for index, row in enumerate(rows, 10):
        row.update(seq=index, sample_id=f"old-run:192.0.2.1:{index}")
    raw, approved = _selected("HEARTBEAT", *rows)
    return raw, approved, verify_segment(raw, approved, *scope)


def test_unbound_replay_retains_exact_original_lines_in_segment_order(unbound_heartbeat):
    raw, approved, segment = unbound_heartbeat
    selection = UnboundReplaySelection(approved, 8, from_ordinal=1, before_ordinal=6)
    first = read_unbound_replay_page(segment, selection, limit=2)
    assert first.next_cursor is not None
    second = read_unbound_replay_page(segment, selection, after=first.next_cursor, limit=2)
    assert second.next_cursor is None
    rows = first.items + second.items
    assert [(r.ordinal, r.sequence, r.binding_mismatch, r.utc) for r in rows] == [
        (1, 10, "HISTORICAL_ADDRESS_ROLE_MISSING", "2026-12-17T10:30:26.290Z"),
        (2, 11, "HISTORICAL_ADDRESS_ROLE_MISSING", None),
        (5, 14, "DEVICE_UUID_UNRESOLVED", "2026-12-17T10:30:26.240Z"),
    ]
    assert rows[1].recorded_at == "2026-12-17T18:30:26.240"
    assert [r.original_line for r in rows] == [raw.splitlines(keepends=True)[i] for i in (0, 1, 4)]
    for row in rows:
        assert raw[row.offset:row.offset + len(row.original_line)] == row.original_line
        assert not any(hasattr(row, key) for key in ("device_id", "address_id", "task_id", "declared_role", "outcome"))


def test_unbound_replay_filters_explicit_clock_separately_from_binding(unbound_heartbeat):
    _, approved, segment = unbound_heartbeat
    selection = UnboundReplaySelection(approved, 8)
    timed = replace(selection, received_from="2026-12-17T10:30:26.240Z", received_before="2026-12-17T10:30:26.300Z")
    assert [r.ordinal for r in read_unbound_replay_page(segment, timed).items] == [1, 5]
    assert [r.ordinal for r in read_unbound_replay_page(segment, replace(selection, clock="KNOWN")).items] == [1, 5, 6]
    assert [r.ordinal for r in read_unbound_replay_page(segment, replace(selection, clock="UNKNOWN")).items] == [2]
    for changes in ({"received_from": None}, {"received_from": "2026-12-17T18:30:26.240+08:00"}, {"clock": "UNKNOWN"}):
        with pytest.raises(ValueError, match="canonical UTC"):
            replace(timed, **changes)
    for changes in ({"from_ordinal": True}, {"before_ordinal": 8}, {"from_ordinal": 6, "before_ordinal": 6}):
        with pytest.raises(ValueError, match="ordinal range"):
            replace(selection, **changes)


def test_unbound_replay_rejects_changed_scope_and_filtered_cursor(unbound_heartbeat):
    _, approved, segment = unbound_heartbeat
    selection = UnboundReplaySelection(approved, 8)
    cursor = read_unbound_replay_page(segment, selection, limit=1).next_cursor
    assert cursor is not None
    for other in (replace(selection, source=replace(approved, legacy_run="different")), replace(selection, target_site=9)):
        with pytest.raises(ValueError, match="verified segment or target site"):
            read_unbound_replay_page(segment, other)
    for other in (replace(selection, clock="KNOWN"), replace(selection, before_ordinal=6)):
        with pytest.raises(ValueError, match="verified selection"):
            read_unbound_replay_page(segment, other, after=cursor)
    for other in (replace(segment, static_sha256="b" * 64), replace(segment, inventory_sha256="c" * 64)):
        with pytest.raises(ValueError, match="verified selection"):
            read_unbound_replay_page(other, selection, after=cursor)
    for ordinal in (0, 3, 4, 7):
        with pytest.raises(ValueError, match="does not identify a row"):
            read_unbound_replay_page(segment, selection, after=replace(cursor, ordinal=ordinal))
    with pytest.raises(ValueError, match="page limit"):
        read_unbound_replay_page(segment, selection, limit=101)


def _legacy_heartbeat(seq=3, stamp="2026-12-17T18:30:26.240+08:00"):
    return {
        "sample_id": f"old-run:192.0.2.1:e842bbac:{seq}:{stamp}", "ts": stamp,
        "site_id": "old-site", "automation_run_id": "old-run", "target_ip": "192.0.2.1",
        "train_id": "train", "train_no": "01", "mr_id": "known", "mr_name": "MR",
        "mr_position_code": "CT", "mr_role": "CT", "device_id": 5, "device_uuid": "known",
        "seq": seq, "ok": False, "rtt_ms": None, "timeout_ms": 3000, "packet_size": 56,
        "backend": "fping_v5_json", "error": "", "shard_id": "shard",
        "current_ap_identity": "", "current_ap_name": "", "current_ap_mac": "", "station": "",
        "section": "", "mileage": "", "rssi": None, "ac_snapshot_id": None, "ac_received_at": "",
        "position_quality": "UNKNOWN", "ap_transition_context": "", "warmup_ignored": False,
        "target_activation_started_at": "",
    }


@pytest.mark.parametrize(("generation", "sequence", "coordinate", "source_clock"), [
    (None, 3, 3, "2026-12-17T18:30:26.240+08:00"),
    (None, 0, 812, "2026-12-17T18:30:26.240"),
    (None, None, 1, "2026-12-17T18:30:26.240"),
    ("12345678", 0, 0, "2026-12-17T18:30:26.240+08:00"),
    ("", 3, 3, "2026-12-17T18:30:26.240"),
])
def test_unversioned_heartbeat_accepts_both_original_coordinate_formats(
        scope, generation, sequence, coordinate, source_clock):
    suffix = "" if generation is None else generation + ":"
    row = _legacy_heartbeat() | {"seq": sequence, "sample_id": f"old-run:192.0.2.1:{suffix}{coordinate}:{source_clock}"}
    raw, approved = _selected("HEARTBEAT_LEGACY_UNVERSIONED", row)
    segment = verify_segment(raw, approved, *scope)
    item, = read_unbound_replay_page(segment, UnboundReplaySelection(approved, 8)).items
    assert (item.sequence, item.utc, item.original_line) == (sequence, "2026-12-17T10:30:26.240Z", raw)
    assert item.binding_mismatch == "HISTORICAL_ADDRESS_ROLE_MISSING"


@pytest.mark.parametrize(("sequence", "coordinate"), [
    (3, "3:2026-12-17T18:30:26.241"),
    (3, "3:2026-12-17T18:30:26.240+07:00"),
    (3, "3:2026-12-17T10:30:26.240Z"),
    (3, "4:2026-12-17T18:30:26.240"),
    (3, "03:2026-12-17T18:30:26.240"),
    (0, "0:2026-12-17T18:30:26.240"),
    (None, "0:2026-12-17T18:30:26.240"),
    (0, "abcdef12:812:2026-12-17T18:30:26.240"),
])
def test_unversioned_heartbeat_rejects_mismatched_legacy_coordinates(scope, sequence, coordinate):
    row = _legacy_heartbeat() | {"seq": sequence, "sample_id": f"old-run:192.0.2.1:{coordinate}"}
    raw, approved = _selected("HEARTBEAT_LEGACY_UNVERSIONED", row)
    with pytest.raises(ValueError, match="ordinal 1"):
        verify_segment(raw, approved, *scope)


@pytest.mark.parametrize("profile", ["QUICK_PING", "HEARTBEAT_LEGACY_UNVERSIONED"])
@pytest.mark.parametrize("byte_change", ["same", "format", "result"])
def test_duplicate_probe_reports_both_source_ordinals_without_payload(scope, profile, byte_change):
    if profile == "QUICK_PING":
        first, second, third = (_quick(seq=i) for i in (1, 2, 3))
        different_result = second | {"sample": second["sample"] | {"ok": True, "rtt_ms": 0.5}}
    else:
        first, second, third = (_legacy_heartbeat(seq=i) for i in (1, 2, 3))
        different_result = second | {"ok": True, "rtt_ms": 0.5}
    raw, approved = _selected(profile, first, second, third, different_result if byte_change == "result" else second)
    if byte_change == "format":
        # Same decoded record and coordinate, different original line bytes.
        raw = raw[:-2] + bytes([10])
        approved = replace(approved, sha256=sha256(raw).hexdigest(), byte_length=len(raw))
    with pytest.raises(ValueError) as error:
        verify_segment(raw, approved, *scope)
    reason = "identical bytes" if byte_change == "same" else "different bytes"
    assert str(error.value) == f"invalid historical probe at ordinal 4: duplicate coordinate with ordinal 2 ({reason})"
    assert error.value.__context__ is None


def test_unversioned_heartbeat_no_generation_duplicate_remains_ambiguous(scope):
    row = _legacy_heartbeat() | {"sample_id": "old-run:192.0.2.1:3:2026-12-17T18:30:26.240"}
    for second in (row, row | {"ok": True, "rtt_ms": 0.5}):
        raw, approved = _selected("HEARTBEAT_LEGACY_UNVERSIONED", row, second)
        with pytest.raises(ValueError, match="ordinal 2"):
            verify_segment(raw, approved, *scope)


def test_unversioned_heartbeat_is_explicitly_raw_unbound_with_pinned_coordinates(scope):
    unknown = _legacy_heartbeat(stamp="2026-12-17T18:30:26.241") | {"seq": None}
    raw, approved = _selected("HEARTBEAT_LEGACY_UNVERSIONED", _legacy_heartbeat(), unknown)
    assert len(_legacy_heartbeat()) == 34

    def no_lookup(**_kwargs):
        pytest.fail("unversioned Heartbeat must not consult current device mapping")

    static = SimpleNamespace(**(vars(scope[0]) | {"device_id_for_uuid": no_lookup}))
    segment = verify_segment(raw, approved, static, scope[1])
    assert segment.report()["address_bound"] == 0
    assert segment.report()["unresolved_clocks"] == 1
    assert not segment.report()["native_history_written"]
    assert all(row.device_id is row.address_id is row.declared_role is row.ok is row.rtt_ms is row.warmup_ignored is None
               for row in segment.rows)
    selection = UnboundReplaySelection(approved, 8)
    first = read_unbound_replay_page(segment, selection, limit=1)
    assert first.next_cursor is not None
    second = read_unbound_replay_page(segment, selection, after=first.next_cursor, limit=1)
    assert second.next_cursor is None
    items = first.items + second.items
    assert [(row.ordinal, row.sequence, row.utc) for row in items] == [(1, 3, "2026-12-17T10:30:26.240Z"), (2, None, None)]
    assert {row.binding_mismatch for row in items} == {"HISTORICAL_ADDRESS_ROLE_MISSING"}
    assert [row.offset for row in items] == [0, len(items[0].original_line)]
    assert b"".join(row.original_line for row in items) == raw
    assert [row.ordinal for row in read_unbound_replay_page(segment, replace(selection, clock="KNOWN")).items] == [1]
    assert [row.ordinal for row in read_unbound_replay_page(segment, replace(selection, clock="UNKNOWN")).items] == [2]
    bound = ReplaySelection(approved, 8, 5, 10, "PRIMARY", "2026-12-17T10:30:26.000Z", "2026-12-17T10:30:27.000Z")
    assert not read_replay_page(segment, bound).items
    with pytest.raises(ValueError, match="verified selection"):
        read_unbound_replay_page(segment, replace(selection, clock="KNOWN"), after=first.next_cursor)


@pytest.mark.parametrize("change", [
    {"site_id": "another-site"}, {"automation_run_id": "other-run"}, {"sample_id": "old-run:192.0.2.2:gen:3:time"},
    {"sample_id": "old-run:192.0.2.1:gen:12:time"}, {"ok": None}, {"seq": True}, {"rtt_ms": 1e309},
    {"position_quality": "invalid"}, {"device_uuid": "different"}, {"report_schema": 2},
    {"_heartbeat_projection": {}}, {"address_role": "PRIMARY"}, {"quick_ping_run_id": "other-run"},
])
def test_unversioned_heartbeat_rejects_drift_and_versioned_envelopes(scope, change):
    raw, approved = _selected("HEARTBEAT_LEGACY_UNVERSIONED", _legacy_heartbeat() | change)
    with pytest.raises(ValueError, match="ordinal 1"):
        verify_segment(raw, approved, *scope)


def test_unversioned_heartbeat_cannot_downgrade_and_rejects_missing_fields_and_duplicates(scope):
    original = _legacy_heartbeat()
    raw, approved = _selected("HEARTBEAT", original)
    with pytest.raises(ValueError, match="ordinal 1"):
        verify_segment(raw, approved, *scope)
    for change in ({}, {"ok": True, "rtt_ms": 2.0}):
        raw, approved = _selected("HEARTBEAT_LEGACY_UNVERSIONED", original, original | change)
        with pytest.raises(ValueError, match="ordinal 2"):
            verify_segment(raw, approved, *scope)
    del original["position_quality"]
    raw, approved = _selected("HEARTBEAT_LEGACY_UNVERSIONED", original)
    with pytest.raises(ValueError, match="ordinal 1"):
        verify_segment(raw, approved, *scope)


def test_unbound_replay_returns_a_744_row_segment_without_gaps_or_binding(scope):
    rows = [{"site_id": "old-site", "report_schema": 2, "automation_run_id": "old-run", "target_ip": "192.0.2.1",
             "device_uuid": "known", "device_id": 5, "ok": None, "rtt_ms": None, "mr_role": "CT",
             "warmup_ignored": False, "_heartbeat_projection": {}, "ts": "2026-12-17T18:30:26.240+08:00",
             "seq": i, "sample_id": f"old-run:192.0.2.1:{i}"} for i in range(744)]
    raw, approved = _selected("HEARTBEAT", *rows)
    segment = verify_segment(raw, approved, *scope)
    selection = UnboundReplaySelection(approved, 8)
    cursor = None
    recovered, page_sizes = [], []
    for _ in range(8):
        page = read_unbound_replay_page(segment, selection, after=cursor)
        page_sizes.append(len(page.items))
        recovered.extend(page.items)
        cursor = page.next_cursor
        if cursor is None:
            break
    assert cursor is None and page_sizes == [100] * 7 + [44]
    assert [row.ordinal for row in recovered] == list(range(1, 745))
    assert b"".join(row.original_line for row in recovered) == raw
    assert {row.binding_mismatch for row in recovered} == {"HISTORICAL_ADDRESS_ROLE_MISSING"}
    assert segment.report()["address_bound"] == 0
    assert not segment.report()["native_history_written"]


def _large_quick_segment(byte_length, row_count):
    line_size, remainder = divmod(byte_length, row_count)
    raw = b"".join(
        json.dumps(_quick(seq=seq, role=None)).encode().ljust(line_size + (seq < remainder) - 2) + b"\r\n"
        for seq in range(row_count)
    )
    assert len(raw) == byte_length
    return raw, SegmentSelection("QUICK_PING", "old-site", "old-run", sha256(raw).hexdigest(), byte_length, row_count)


def test_verify_complete_segment_at_byte_and_row_limits(scope):
    raw, approved = _large_quick_segment(16 * 1024 * 1024, 20_000)
    segment = verify_segment(raw, approved, *scope)
    assert len(segment.rows) == 20_000
    reconstructed = sha256()
    offset = 0
    for ordinal, row in enumerate(segment.rows, 1):
        assert (row.ordinal, row.offset, row.sequence) == (ordinal, offset, ordinal - 1)
        assert row.mismatch == "HISTORICAL_ADDRESS_ROLE_MISSING"
        assert row.device_id is row.address_id is None
        reconstructed.update(row.original_line)
        offset += len(row.original_line)
    assert offset == len(raw) and reconstructed.hexdigest() == approved.sha256
    assert segment.report()["address_bound"] == 0
    assert not segment.report()["native_history_written"]

    # A fully pinned input with a duplicate in its last row must still fail.
    offset = segment.rows[-1].offset
    duplicate = raw[:offset] + raw[offset:].replace(b'"seq": 19999', b'"seq": 19998')
    with pytest.raises(ValueError, match="ordinal 20000"):
        verify_segment(duplicate, replace(approved, sha256=sha256(duplicate).hexdigest()), *scope)


@pytest.mark.parametrize(("byte_length", "row_count"), [
    (16 * 1024 * 1024 + 1, 20_000),
    (16 * 1024 * 1024, 20_001),
])
def test_verify_rejects_fully_pinned_segment_beyond_each_limit(scope, byte_length, row_count):
    raw, approved = _large_quick_segment(byte_length, row_count)
    with pytest.raises(ValueError, match="complete bytes"):
        verify_segment(raw, approved, *scope)


def test_verify_rejects_oversized_line_even_inside_new_segment_limits(scope):
    raw, approved = _large_quick_segment(128 * 1024 + 1, 1)
    with pytest.raises(ValueError, match="ordinal 1"):
        verify_segment(raw, approved, *scope)
