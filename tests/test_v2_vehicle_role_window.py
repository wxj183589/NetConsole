"""Concurrent address-role views remain exact and bounded across pages."""
from contextlib import closing, nullcontext
from copy import deepcopy
from sqlite3 import connect
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest

from netconsole.backend import v2_cross_source_vehicle_quality as quality
from netconsole.repositories import v2_persistent_rail_base_data as rail
from test_v2_vehicle_quality_report import runtime as report_runtime  # noqa: F401

START, BEFORE = "2026-12-01T00:00:00.000Z", "2026-12-02T00:00:00.000Z"


@pytest.fixture
def runtime(report_runtime):  # noqa: F811
    return report_runtime


def assignment(identity, device=21, start=START, end=None):
    return dict(assignment_id=identity, vehicle_id=11, fleet_code="T11", device_id=device,
                address_id=device + 2, role="PRIMARY", effective_from=start, effective_until=end)


@pytest.fixture
def merge(monkeypatch):
    manifest = [assignment(1), assignment(2, 31)]
    runtime = SimpleNamespace(enrollment=SimpleNamespace(site_id=41), launch_id="a" * 32,
                              hold_site=lambda: nullcontext((None, None, None)))
    monkeypatch.setattr(rail, "read_vehicle_role_window_assignments", lambda *args, **kwargs: tuple(deepcopy(manifest)))
    calls = []
    data = {}
    for identity in (1, 2):
        rows = []
        for n in range(1, 71):
            row = quality._event(source="QUICK_PING", timestamp_ns=1000000000 + n * 1000000,
                                 event_id=f"quick-ping:{identity}:{n}", event_type="probe", state="OBSERVED",
                                 outcome="REPLY", rtt_ms=n,
                                 details={"device_id": str(identity), "address_id": str(identity + 2)},
                                 raw_reference={"task_id": str(identity), "collection_id": str(identity * 100 + n),
                                                "sequence": n})
            rows.append(quality._with_stream_cursor(row))
        data[identity] = rows

    def bounded(*args, assignment_id, source_cursors, limit, **kwargs):
        calls.append((assignment_id, deepcopy(source_cursors), limit))
        cursor = source_cursors.get("QUICK_PING")
        offset = int(cursor["sequence"]) if cursor else 0
        rows = deepcopy(data[assignment_id][offset:offset + limit])
        return rows, {"QUICK_PING": {"state": "AVAILABLE"}}, offset + len(rows) < len(data[assignment_id])

    monkeypatch.setattr(quality, "_read_bounded_page", bounded)
    monkeypatch.setattr(quality, "_read_all", lambda *args, assignment_id, **kwargs: (
        deepcopy(data[assignment_id]), {"QUICK_PING": {"state": "AVAILABLE"}}))
    return runtime, manifest, data, calls


def query(runtime, **kwargs):
    return quality.query_vehicle_role_window(runtime, vehicle_id=11, role="PRIMARY", received_from=START,
                                             received_before=BEFORE, sources=("QUICK_PING",), **kwargs)


def test_overlapping_devices_merge_equal_times_without_loss_or_duplicate(merge):
    runtime, _, data, calls = merge
    rows, cursor = [], None
    for _ in range(30):
        page = query(runtime, limit=7, after=cursor, include_stats=cursor is None)
        rows.extend(page["events"])
        if cursor is None:
            assert page["stats_complete"] and page["stats"]["QUICK_PING"]["count"] == 140
        else:
            assert page["stats"] is None and not page["stats_complete"]
        cursor = page["next_cursor"]
        if not page["has_more"]:
            break
    assert cursor is None and len(rows) == 140
    assert len({row["event_id"] for row in rows}) == 140
    assert {row["assignment_id"] for row in rows} == {"1", "2"}
    assert [quality._sort_key(row) for row in rows] == sorted(quality._sort_key(row) for row in rows)
    assert all(row["details"]["position_evidence"]["status"] == "UNKNOWN" for row in rows)
    assert max(size for _, _, size in calls) == 64
    assert len(rows) == sum(map(len, data.values()))


def test_manifest_change_and_query_change_reject_continuation(merge):
    runtime, manifest, _, _ = merge
    cursor = query(runtime, limit=1)["next_cursor"]
    manifest[0]["effective_until"] = BEFORE
    with pytest.raises(ValueError, match="scope"):
        query(runtime, after=cursor)


def test_source_failure_and_global_statistics_limit_fail_closed(merge, monkeypatch):
    runtime, _, _, _ = merge
    monkeypatch.setattr(quality, "_read_bounded_page", lambda *args, **kwargs: (
        [], {"QUICK_PING": {"state": "UNAVAILABLE"}}, False))
    with pytest.raises(ValueError, match="incomplete"):
        query(runtime)
    monkeypatch.setattr(quality, "_MAX_TOTAL_EVENTS", 10)
    with pytest.raises(ValueError, match="global event bound"):
        query(runtime, include_stats=True)


def test_role_window_http_guards_and_assignment_rejection(merge):
    runtime, _, _, _ = merge
    app = FastAPI()

    @app.middleware("http")
    async def session(request: Request, call_next):
        request.state.desktop_session_authenticated = request.headers.get("test-session") == "yes"
        return await call_next(request)

    quality.install_cross_source_vehicle_quality(app, runtime, lease_active=lambda: True)
    params = dict(site_id="41", requested_launch_id=runtime.launch_id, vehicle_id="11", role="PRIMARY",
                  received_from=START, received_before=BEFORE, sources="QUICK_PING", limit=1)
    with TestClient(app) as client:
        path = quality._PATH + "/role-window"
        assert client.get(path, params=params).status_code == 401
        headers = {"test-session": "yes"}
        for changes in ({"site_id": "42"}, {"requested_launch_id": "b" * 32}, {"assignment_id": "1"},
                        {"role": "BOTH"}, {"vehicle_id": "011"}):
            assert client.get(path, params=params | changes, headers=headers).status_code == 409
        result = client.get(path, params=params, headers=headers)
        assert result.status_code == 200, result.text
        assert result.headers["cache-control"] == "no-store"
        assert result.json()["model"] == "netconsole-v2-vehicle-role-window-quality"


def test_repository_allows_parallel_endpoints_but_rejects_endpoint_conflict(runtime):  # noqa: F811
    with closing(connect(runtime.site.directory / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO devices(device_id,name,kind) VALUES(31,'second','mr')")
        db.execute("INSERT INTO management_addresses VALUES(33,31,'PRIMARY','192.0.2.31')")
        db.execute("INSERT INTO vehicle_device_address_assignments VALUES(18,11,31,33,'PRIMARY',?,NULL)", (START,))
    scope = dict(vehicle_id=11, role="PRIMARY", start=START, before=BEFORE)
    rows = rail.read_vehicle_role_window_assignments(runtime.site, **scope)
    assert {row["assignment_id"] for row in rows} == {17, 18}
    assert rail.read_vehicle_role_window_assignments(runtime.site, **(scope | {"role": "BACKUP"})) == ()
    with closing(connect(runtime.site.directory / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO vehicle_device_address_assignments VALUES(19,12,31,33,'PRIMARY',?,NULL)", (START,))
    with pytest.raises(ValueError, match="conflicting endpoint"):
        rail.read_vehicle_role_window_assignments(runtime.site, **scope)


@pytest.mark.parametrize("gap", [False, True])
def test_native_probe_assignment_boundaries_and_gaps(runtime, monkeypatch, gap):  # noqa: F811
    from netconsole.backend import v2_persistent_vehicle_history as history
    from test_v2_vehicle_quality_report import _item, _seed_probe_rows

    cutover = "2026-12-01T01:00:00.000Z"
    successor = "2026-12-01T02:00:00.000Z" if gap else cutover
    with closing(connect(runtime.site.directory / "static.sqlite3")) as db, db:
        db.execute("UPDATE vehicle_device_address_assignments SET effective_from=?,effective_until=? WHERE assignment_id=17",
                   (START, cutover))
        db.execute("INSERT INTO vehicle_device_address_assignments VALUES(18,11,21,23,'PRIMARY',?,NULL)", (successor,))
    _seed_probe_rows(runtime, [_item(0, START), _item(1, cutover), _item(2, successor), _item(3, BEFORE)])
    monkeypatch.setattr(runtime, "hold_local_source", lambda _: nullcontext(SimpleNamespace(source_id=1, generation_id=2)),
                        raising=False)
    monkeypatch.setattr(history, "_read_fact", lambda site, root, held, item, **kwargs: {
        "outcome": "REPLY", "rtt_ms": 1, "task_id": str(item.task_id), "session_id": str(item.collection_id),
        "sequence": item.sequence, "receipt_sha256": "a" * 64, "capture_launch_id": "c" * 32,
    })
    first = query(runtime, limit=1, include_stats=True)
    rows = first["events"][:]
    page = first
    for _ in range(4):
        if not page["has_more"]:
            break
        page = query(runtime, limit=1, after=page["next_cursor"])
        rows.extend(page["events"])
    expected = 2 if gap else 3
    assert not page["has_more"] and len(rows) == expected
    assert first["stats"]["QUICK_PING"]["count"] == expected
    assert rows[0]["assignment_id"] == "17"
    assert {row["assignment_id"] for row in rows[1:]} == {"18"}
    assert all(row["timestamp"] < "2026-12-02T00:00:00.000000000Z" for row in rows)


def test_duplicate_projection_identity_dedup_keeps_syslog_ap_pair(merge, monkeypatch):
    runtime, _, data, _ = merge
    stamp = 1_000_000_000
    shared = []
    for source, prefix in (("SYSLOG", "syslog"), ("AC_FIT_AP", "ap")):
        shared.append(quality._with_stream_cursor(quality._event(
            source=source, timestamp_ns=stamp, event_id=f"{prefix}:1:2:3", event_type="switch", state="OBSERVED",
            details={}, raw_reference={"task_id": "7"},
        )))
    data[1] = deepcopy(shared)
    data[2] = deepcopy(shared)

    def read(*args, source_cursors, **kwargs):
        remaining = [deepcopy(row) for row in shared if row["source"] not in source_cursors]
        return remaining, {source: {"state": "AVAILABLE"} for source in ("SYSLOG", "AC_FIT_AP")}, False

    monkeypatch.setattr(quality, "_read_bounded_page", read)
    params = dict(vehicle_id=11, role="PRIMARY", received_from=START, received_before=BEFORE,
                  sources=("SYSLOG", "AC_FIT_AP"), limit=1)
    first = quality.query_vehicle_role_window(runtime, **params)
    second = quality.query_vehicle_role_window(runtime, **params, after=first["next_cursor"])
    assert not second["has_more"]
    assert {row["source"] for row in first["events"] + second["events"]} == {"SYSLOG", "AC_FIT_AP"}


def test_continuation_counts_enforce_global_limit_without_stats(merge, monkeypatch):
    runtime, _, _, _ = merge
    monkeypatch.setattr(quality, "_MAX_TOTAL_EVENTS", 2)
    first = query(runtime, limit=2)
    with pytest.raises(ValueError, match="global event bound"):
        query(runtime, after=first["next_cursor"], limit=1)


def test_manifest_change_during_read_aborts_page(merge, monkeypatch):
    runtime, manifest, _, _ = merge

    def drift(*args, **kwargs):
        manifest[0]["effective_until"] = BEFORE
        return [], {"QUICK_PING": {"state": "AVAILABLE"}}, False

    monkeypatch.setattr(quality, "_read_bounded_page", drift)
    with pytest.raises(ValueError, match="manifest changed"):
        query(runtime)


def test_empty_manifest_and_cursor_admission(merge):
    runtime, manifest, _, _ = merge
    manifest.clear()
    page = query(runtime, include_stats=True)
    assert page["events"] == [] and page["assignments"] == []
    assert not page["has_more"] and page["stats_complete"]
    for cursor in ("!", "x" * 32769):
        with pytest.raises(ValueError):
            query(runtime, after=cursor)


def test_repository_manifest_capacity_is_explicit(runtime):  # noqa: F811
    with closing(connect(runtime.site.directory / "static.sqlite3")) as db, db:
        for index in range(8):
            device = 100 + index
            db.execute("INSERT INTO devices(device_id,name,kind) VALUES(?,?,'mr')", (device, str(device)))
            db.execute("INSERT INTO management_addresses VALUES(?,?,'PRIMARY',?)",
                       (200 + index, device, f"192.0.2.{100 + index}"))
            db.execute("INSERT INTO vehicle_device_address_assignments VALUES(?,11,?,?,'PRIMARY',?,NULL)",
                       (100 + index, device, 200 + index, START))
    with pytest.raises(ValueError, match="exceeds 8"):
        rail.read_vehicle_role_window_assignments(runtime.site, vehicle_id=11, role="PRIMARY", start=START, before=BEFORE)


def test_same_native_identity_conflicting_evidence_is_not_deduplicated(merge):
    runtime, _, data, _ = merge
    data[2][0] = deepcopy(data[1][0])
    data[2][0]["details"]["device_id"] = "other"
    with pytest.raises(ValueError, match="conflicting native"):
        query(runtime, limit=2)
    with pytest.raises(ValueError, match="conflicting native"):
        query(runtime, include_stats=True)


@pytest.mark.parametrize("late_seconds,expected_in_continuation", [(5, False), (15, True)])
@pytest.mark.parametrize("prefix_count", [0, 130])
def test_exhausted_assignment_append_respects_global_forward_boundary(
    runtime, monkeypatch, late_seconds, expected_in_continuation, prefix_count,
):
    from netconsole.backend import v2_persistent_vehicle_history as history
    from test_v2_vehicle_quality_report import _item, _seed_probe_rows

    with closing(connect(runtime.site.directory / "static.sqlite3")) as db, db:
        db.execute("UPDATE vehicle_device_address_assignments SET effective_from=?,effective_until=NULL WHERE assignment_id=17",
                   (START,))
        db.execute("INSERT INTO devices(device_id,name,kind) VALUES(31,'parallel','mr')")
        db.execute("INSERT INTO management_addresses VALUES(33,31,'PRIMARY','192.0.2.31')")
        db.execute("INSERT INTO vehicle_device_address_assignments VALUES(18,11,31,33,'PRIMARY',?,NULL)", (START,))
    def stamp(seconds):
        return f"2026-12-01T00:00:{seconds:02d}.000Z"
    _seed_probe_rows(runtime, [_item(0, stamp(1)), _item(1, stamp(10), device_id=31, address_id=33),
                               _item(2, stamp(20), device_id=31, address_id=33)])
    monkeypatch.setattr(runtime, "hold_local_source", lambda _: nullcontext(SimpleNamespace(source_id=1, generation_id=2)),
                        raising=False)
    monkeypatch.setattr(history, "_read_fact", lambda site, root, held, item, **kwargs: {
        "outcome": "REPLY", "rtt_ms": 1, "task_id": str(item.task_id), "session_id": str(item.collection_id),
        "sequence": item.sequence, "receipt_sha256": "a" * 64, "capture_launch_id": "c" * 32,
    })
    # Exercise the real bounded merge and persistent History reader, not a replacement page reader.
    real_reader = quality._read_bounded_page
    calls = []

    def observed(*args, **kwargs):
        calls.append(deepcopy(kwargs))
        return real_reader(*args, **kwargs)

    monkeypatch.setattr(quality, "_read_bounded_page", observed)
    first = query(runtime, limit=2)
    assert [row["assignment_id"] for row in first["events"]] == ["17", "18"]
    assert first["has_more"]
    _seed_probe_rows(runtime, [_item(3, stamp(late_seconds))])
    _seed_probe_rows(runtime, [_item(100 + index, stamp(5)) for index in range(prefix_count)])
    calls.clear()
    second = query(runtime, limit=2, after=first["next_cursor"])
    late_id = str((1 << 53) + 3)
    assert any(row["raw_reference"]["collection_id"] == late_id for row in second["events"]) == expected_in_continuation
    assert all(quality._sort_key(row) > quality._sort_key(first["events"][-1]) for row in second["events"])
    assert {call["assignment_id"] for call in calls} == {17, 18}
    assert all(0 < call["limit"] <= 64 for call in calls)
    assert len(calls) <= 5
    restarted = query(runtime, limit=64)
    restarted_rows = restarted["events"][:]
    for _ in range(4):
        if not restarted["has_more"]:
            break
        restarted = query(runtime, limit=64, after=restarted["next_cursor"])
        restarted_rows.extend(restarted["events"])
    assert any(row["raw_reference"]["collection_id"] == late_id for row in restarted_rows)


def test_forward_prefix_read_budget_fails_explicitly(merge, monkeypatch):
    runtime, _, data, _ = merge
    first = query(runtime, limit=2)
    reads = []

    def endless_prefix(*args, source_cursors, **kwargs):
        row = deepcopy(data[1][0])
        row["timestamp_ns"] = "0"
        row["raw_reference"]["sequence"] = len(reads) + 100
        row["raw_reference"]["collection_id"] = str(len(reads) + 1000)
        reads.append(1)
        return [row], {"QUICK_PING": {"state": "AVAILABLE"}}, True

    monkeypatch.setattr(quality, "_read_bounded_page", endless_prefix)
    with pytest.raises(ValueError, match="64 bounded batches"):
        query(runtime, after=first["next_cursor"])
    assert len(reads) == 64
