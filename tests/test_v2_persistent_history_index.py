"""Exact committed metadata range, independent protected grant and native read scope."""

from contextlib import closing
from hashlib import sha256
import json
import os
import sqlite3
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_heartbeat as native
from netconsole.application.rail_transit import v2_persistent_history_index as app
from netconsole.backend import v2_persistent_history_index as backend
from netconsole.backend import v2_product_history_index_approval as host
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.core.v2_history_index_scope import HistoryIndexCursor, HistoryIndexSelection, history_epoch_millis
from netconsole.repositories.v2_integer_foundation import _HISTORY_RECEIVED_MS, _build_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_history_index import (
    HistoryIndexCursorInvalid, HistoryIndexUnavailable, MeshHistoryIndexSelection,
    read_history_index, read_mesh_history_index,
)
from test_v2_persistent_management_address import _role_swap_request, role_swap_native_writes  # noqa: F401
from test_v2_product_heartbeat_approval import _product_fixture
from test_v2_runtime_metadata_write import admitted  # noqa: F401

_START = "2026-12-22T00:00:00.000Z"
_END = "2026-12-22T01:00:00.000Z"
_LAUNCH = "a" * 32
_TOKEN = "s" * 32
_HEADERS = {"x-netconsole-session": _TOKEN}
_PATH = "/api/v2/integer/history-index"


def _selection(kind="HEARTBEAT"):
    return HistoryIndexSelection(kind, 1, 2, "PRIMARY", _START, _END)


def _hb(run, seq, stamp, *, address=2, role="PRIMARY", site=12, device=1, target="192.0.2.9"):
    return (run, seq, site, 3, 4, device, address, role, target, stamp,
            seq - 1, "REPLY", 0.0, 500, sha256(f"synthetic:{run}:{seq}".encode()).hexdigest())


def _qp(session, seq, stamp, *, address=2, role="PRIMARY", site=12, device=1):
    return (session, seq, site, session + 100, 3, 4, device, address, role, stamp,
            "REPLY", 0.0, "b" * 64, "c" * 64, "d" * 32)


def _seed(path, *, both=True):
    # Exact same instant with different offsets and stable integer tie-break,
    # clock regression within a run, range endpoint exclusions, wrong address.
    observations = (
        (10, 1, "2026-12-22T08:00:00.000+08:00"),
        (9, 1, "2026-12-21T19:00:00.000-05:00"),
        (10, 2, "2026-12-22T00:10:00.000+00:00"),
        (10, 3, "2026-12-22T00:05:00.000+00:00"),
        (11, 1, "2026-12-22T01:00:00.000+00:00"),
        (12, 1, "2026-12-21T23:59:59.999+00:00"),
    )
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (_hb(*row) for row in observations))
        db.execute("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   _hb(13, 1, "2026-12-22T00:00:00.001+00:00", address=3, role="BACKUP"))
        if both:
            db.executemany("INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (_qp(run, seq-1, stamp) for run, seq, stamp in observations))
            db.execute("INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       _qp(13, 0, "2026-12-22T00:00:00.001+00:00", address=3, role="BACKUP"))


def test_mesh_history_index_reconciles_facts_raw_and_tasks(tmp_path):
    folder = tmp_path / "12"
    folder.mkdir()
    _build_integer_site(folder, 12, include_formal_ac_mesh=True)
    path = folder / "history.sqlite3"
    receipt_sha, raw_file, receipt_file = "a" * 64, "b" * 32, "c" * 32
    with closing(sqlite3.connect(folder / "tasks.sqlite3")) as db, db:
        db.execute("INSERT INTO tasks(state) VALUES ('COMPLETED')")
        db.execute("INSERT INTO sessions(task_id,source_id,generation_id) VALUES (1,4,5)")
        db.execute(
            "INSERT INTO collection_admissions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (1, 1, "AC_MESH_LINK", 4, 5, 7, 8, "BACKUP", 100, 200, 300, "OBSERVED", 1,
             receipt_sha, raw_file, receipt_file, "ac_mesh_link/session-1/9.raw", None),
        )
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO collection_history_index VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (1, 1, 12, "AC_MESH_LINK", 4, 5, 7, 8, "BACKUP", 300, "OBSERVED", 1,
             receipt_sha, raw_file, receipt_file, "ac_mesh_link/session-1/9.raw"),
        )
        db.execute(
            "INSERT INTO ac_mesh_link_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (1, 9, 1, 7, 8, 4, 5, 123_456_789_000, "09:00:00", "AP-01", "MR-02",
             "00:11:22:33:44:55", "66:77:88:99:aa:bb", "Forwarding", -52, 1, 2, "d" * 64),
        )
    site = _ReadOnlySite(folder, 12, Event())
    selection = MeshHistoryIndexSelection(
        "AC_MESH_LINK", 7, 8, "BACKUP", 4, 5, 123_456_789_000, 123_456_790_000,
    )
    page, more = read_mesh_history_index(site, selection)
    assert not more and len(page) == 1
    item = page[0]
    assert (item.task_id, item.session_id, item.sequence, item.fact_count) == (1, 1, 9, 1)
    assert item.raw_locator == "ac_mesh_link/session-1/9.raw"
    assert read_mesh_history_index(site, selection, after=item.cursor()) == ((), False)


@pytest.mark.parametrize("kind", ["HEARTBEAT", "QUICK_PING"])
def test_exact_offset_range_sorted_cursor_and_committed_scope(monkeypatch, tmp_path, kind):
    folder = tmp_path / "12"
    folder.mkdir()
    _build_integer_site(folder, 12, include_formal_quick_ping=True, include_formal_heartbeat=True)
    path = folder / "history.sqlite3"
    _seed(path)
    site = _ReadOnlySite(folder, 12, Event())
    selection = _selection(kind)
    before = path.read_bytes()
    first, more = read_history_index(site, selection, limit=2)
    assert more and [item.collection_id for item in first] == [9, 10]
    assert [item.received_utc for item in first] == [_START, _START]
    assert first[0].received_at.endswith("-05:00") and first[1].received_at.endswith("+08:00")
    tail, more = read_history_index(site, selection, after=first[-1].cursor(), limit=2)
    assert not more and [item.collection_id for item in tail] == [10, 10]
    assert [item.sequence for item in tail] == ([3, 2] if kind == "HEARTBEAT" else [2, 1])
    assert read_history_index(site, selection, after=tail[-1].cursor()) == ((), False)
    assert path.read_bytes() == before
    if kind == "QUICK_PING":
        assert first[0].task_id == 109 and first[0].capture_launch_id == "d" * 32
    else:
        assert first[0].task_id is None and first[0].capture_launch_id is None


def test_unindexable_timestamp_or_missing_index_does_not_silent_scan(tmp_path):
    folder = tmp_path / "12"
    folder.mkdir()
    _build_integer_site(folder, 12, include_formal_heartbeat=True)
    path = folder / "history.sqlite3"
    _seed(path, both=False)
    site = _ReadOnlySite(folder, 12, Event())
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   _hb(14, 1, "2026-12-22T08:05:00.000+08:00:30"))
    with pytest.raises(HistoryIndexUnavailable, match="unindexable"):
        read_history_index(site, _selection())
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM heartbeat_facts WHERE run_id=14")
        db.execute("DROP INDEX heartbeat_history_range")
    before = path.read_bytes()
    with pytest.raises(HistoryIndexUnavailable, match="not provisioned"):
        read_history_index(site, _selection())
    assert path.read_bytes() == before


@pytest.mark.parametrize("real_native", [False, pytest.param(True, marks=pytest.mark.skipif(
    os.name != "nt", reason="requires Windows native immutable History handles"))])
def test_metadata_operator_grant_and_native_read_route(monkeypatch, tmp_path, real_native):
    f = _product_fixture(monkeypatch, tmp_path, native=real_native)
    enrollment = f.slot.reservation.enrollment
    history = f.directory / "history.sqlite3"
    _seed(history, both=False)
    monkeypatch.setattr(app, "_reserve_persistent_v2_collector", native._reserve_persistent_v2_collector)
    monkeypatch.setattr(app, "pin_persistent_windows_root", native.pin_persistent_windows_root)
    grant = f.control / host._FILENAME
    record = {
        "kind": host._KIND, "schema": 1, "site_id": "12", "root_volume_id": enrollment.approved_root_volume_id,
        "root_file_id": enrollment.approved_root_file_id, "ready_marker_sha256": enrollment.approved_ready_marker_sha256,
        "static_snapshot_sha256": enrollment.approved_snapshot_sha256, "audience_launch_id": _LAUNCH,
        "guard_file_id": f.slot.reservation.guard_file_id, "static_file_id": f.slot.static_file_id,
        "history_file_id": f.slot.history_file_id, "history_kind": "HEARTBEAT",
        "device_id": 1, "address_id": 2, "role": "PRIMARY", "received_from": _START, "received_before": _END,
    }

    def stage(value):
        grant.write_bytes(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())

    def client_for(reader, active=lambda: True):
        server = FastAPI()
        server.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
        backend.install_persistent_history_index_route(server, enrollment, _LAUNCH, lease_active=active, reader=reader)
        return TestClient(server)

    params = dict(site_id="12", requested_launch_id=_LAUNCH, kind="HEARTBEAT", device_id="1",
                  address_id="2", role="PRIMARY", received_from="2026-12-22T08:00:00+08:00",
                  received_before=_END, limit=2)
    discovery = {"site_id": "12", "requested_launch_id": _LAUNCH}
    assert host.bind_product_history_index(f.selection, f.receipt, _LAUNCH) is None
    with client_for(None) as client:
        assert client.get(_PATH + "/scope", params=discovery, headers=_HEADERS).json() == {}
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 403
    for wrong in ({"history_file_id": f.selection.location.file_id}, {"audience_launch_id": "e"*32},
                  {"received_before": "2027-01-30T00:00:00.000Z"}, {"device_id": "1"}, {"raw_path": str(tmp_path)}):
        stage({**record, **wrong})
        assert host.bind_product_history_index(f.selection, f.receipt, _LAUNCH) is None
    stage(record)
    reader = host.bind_product_history_index(f.selection, f.receipt, _LAUNCH)
    assert reader is not None
    query = app.read_history_index

    def pinned(site, *args, **kwargs):
        if not real_native:
            assert f.driver.handles[grant] is False
            assert f.driver.handles[history] is False
            assert not any(path.suffix in {".raw", ".receipt"} for path in f.driver.handles)
        return query(site, *args, **kwargs)

    monkeypatch.setattr(app, "read_history_index", pinned)
    before = history.read_bytes()
    with client_for(reader, active=lambda: False) as client:
        assert client.get(_PATH + "/scope", params=discovery, headers=_HEADERS).status_code == 503
    with client_for(reader) as client:
        assert client.get(_PATH + "/scope", params=discovery).status_code == 401
        assert client.get(_PATH + "/scope", params=discovery | {"site_id": "13"}, headers=_HEADERS).status_code == 409
        assert client.get(_PATH + "/scope", params=discovery | {"device_id": "1"}, headers=_HEADERS).status_code == 400
        scope = client.get(_PATH + "/scope", params=discovery, headers=_HEADERS)
        assert scope.status_code == 200 and scope.headers["cache-control"] == "no-store"
        assert scope.json() == {"site_id": 12, "launch_id": _LAUNCH, "kind": "HEARTBEAT", "device_id": 1,
                                "address_id": 2, "role": "PRIMARY", "received_from": _START, "received_before": _END}
        assert client.get(_PATH, params=params).status_code == 401
        assert client.get(_PATH, params={**params, "site_id": "13"}, headers=_HEADERS).status_code == 409
        for override in ({"kind": "QUICK_PING"}, {"device_id": "2"}, {"address_id": "3"}, {"role": "BACKUP"},
                         {"received_before": "2026-12-22T01:00:00.001Z"}):
            assert client.get(_PATH, params={**params, **override}, headers=_HEADERS).status_code == 403
        assert client.get(_PATH, params=params | {"raw": "yes"}, headers=_HEADERS).status_code == 400
        assert client.get(_PATH, params=params | {"after_sequence": "1"}, headers=_HEADERS).status_code == 400
        response = client.get(_PATH, params=params, headers=_HEADERS)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        page = response.json()
        assert page["evidence"] == "COMMITTED_FACT_METADATA_ONLY"
        assert page["coverage"] == "RAW_ONLY_OR_MISSING_NOT_ENUMERATED"
        assert [item["run_id"] for item in page["items"]] == [9, 10]
        assert not {"rtt_ms", "outcome", "target", "receipt_sha256"} & page["items"][0].keys()
        cursor = page["next_cursor"]
        query_params = {f"after_{key}": str(value) for key, value in cursor.items()}
        tail = client.get(_PATH, params=params | query_params, headers=_HEADERS).json()
        assert [item["sequence"] for item in tail["items"]] == [3, 2] and not tail["has_more"]
        assert client.get(_PATH, params=params | query_params | {"after_collection_id": "99"}, headers=_HEADERS).status_code == 400
        stage({**record, "device_id": 2})
        assert client.get(_PATH + "/scope", params=discovery, headers=_HEADERS).json() == {}
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 403
        stage(record)
        grant.unlink()
        assert client.get(_PATH + "/scope", params=discovery, headers=_HEADERS).json() == {}
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 403
    assert history.read_bytes() == before
    assert not f.invoked


@pytest.mark.parametrize("stamp", [
    "1969-12-31T23:59:59.999+00:00", "1970-01-01T08:00:00.001+08:00",
    "2026-12-22T08:00:00.999+08:00", "2026-12-21T19:00:00.999-05:00",
    "0001-01-01T00:00:00.000+00:00", "9999-12-31T23:59:59.999+00:00",
    "2026-01-01T00:00:00.000+14:00", "2026-12-31T23:59:59.999-12:00",
])
def test_compact_sqlite_integer_time_key_matches_exact_python_absolute_millis(stamp):
    with closing(sqlite3.connect(":memory:")) as db:
        actual = db.execute(f"WITH sample(received_at) AS (VALUES (?)) SELECT {_HISTORY_RECEIVED_MS} FROM sample",
                            (stamp,)).fetchone()
    assert actual == (history_epoch_millis(stamp),)


@pytest.mark.parametrize(("value", "utc", "epoch"), [
    ("1970-01-01T08:00:00.001+08:00", "1970-01-01T00:00:00.001Z", 1),
    ("1969-12-31T18:59:59.999-05:00", "1969-12-31T23:59:59.999Z", -1),
    ("1970-01-01T00:00:00.1Z", "1970-01-01T00:00:00.100Z", 100),
    ("1970-01-01T00:00:00.01+00:00", "1970-01-01T00:00:00.010Z", 10),
    ("1970-01-01T00:00:00Z", "1970-01-01T00:00:00.000Z", 0),
])
def test_exact_history_timestamp_parts_preserve_offsets_and_signed_epoch(value, utc, epoch):
    from netconsole.core.v2_history_index_scope import _history_timestamp_parts, history_utc_millis

    assert _history_timestamp_parts(value) == (epoch, utc)
    assert history_epoch_millis(value) == epoch
    assert history_utc_millis(value) == utc


@pytest.mark.parametrize("value", [
    "1970-01-01T00:00:00-00:00", "1970-01-01T00:00:00", "1970-01-01T00:00:00.0001Z",
    "1970-01-01T00:00:60Z", "0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00",
])
def test_history_timestamp_parts_refuse_ambiguous_or_invalid_time(value):
    from netconsole.core.v2_history_index_scope import _history_timestamp_parts, history_utc_millis

    for derive in (_history_timestamp_parts, history_epoch_millis, history_utc_millis):
        with pytest.raises(ValueError):
            derive(value)


@pytest.mark.parametrize("kind", ["HEARTBEAT", "QUICK_PING"])
def test_history_index_cursor_cannot_skip_malformed_committed_metadata(tmp_path, kind):
    folder = tmp_path / "12"
    folder.mkdir()
    _build_integer_site(folder, 12, include_formal_quick_ping=True, include_formal_heartbeat=True)
    path = folder / "history.sqlite3"
    _seed(path)
    # For Heartbeat the SQL expression accepts an explicit-looking but invalid
    # -00:00 offset. For Quick Ping the schema length check accepts a non-hex
    # launch id. Ordinary readback refuses these rows, so a fabricated cursor
    # naming either one must not bypass that same validation.
    with closing(sqlite3.connect(path)) as db, db:
        if kind == "HEARTBEAT":
            db.execute("UPDATE heartbeat_facts SET received_at=? WHERE run_id=9 AND sequence=1",
                       ("2026-12-22T00:00:00.000-00:00",))
        else:
            db.execute("UPDATE quick_ping_facts SET launch_id=? WHERE session_id=9 AND probe_sequence=0", ("g" * 32,))
    before = path.read_bytes()
    site = _ReadOnlySite(folder, 12, Event())
    selection = _selection(kind)
    with pytest.raises(ValueError):
        read_history_index(site, selection, limit=2)
    cursor = HistoryIndexCursor(_START, 9, 1 if kind == "HEARTBEAT" else 0)
    with pytest.raises(HistoryIndexCursorInvalid, match="not a committed selected observation"):
        read_history_index(site, selection, after=cursor, limit=2)
    assert path.read_bytes() == before


def test_history_index_does_not_return_page_if_lease_ends_after_query(tmp_path, monkeypatch):
    from netconsole.repositories import v2_persistent_history_index as repository

    folder = tmp_path / "12"
    folder.mkdir()
    _build_integer_site(folder, 12, include_formal_heartbeat=True)
    path = folder / "history.sqlite3"
    _seed(path, both=False)
    site = _ReadOnlySite(folder, 12, Event())
    query = repository._read_page

    def end_lease(*args):
        result = query(*args)
        site.closed.set()
        return result

    monkeypatch.setattr(repository, "_read_page", end_lease)
    with pytest.raises(HistoryIndexUnavailable, match="lease ended"):
        read_history_index(site, _selection())


@pytest.mark.parametrize("kind", ["HEARTBEAT", "QUICK_PING"])
def test_dense_equal_time_history_continuation_seeks_integer_suffix(tmp_path, monkeypatch, kind):
    # Deep pages within one timestamp are a different workload from wide
    # time-window index benchmarks. Count SQLite VM instruction callbacks,
    # not wall time, to verify the query does not scan the old tie prefix.
    folder = tmp_path / "12"
    folder.mkdir()
    _build_integer_site(folder, 12, include_formal_heartbeat=True, include_formal_quick_ping=True)
    path = folder / "history.sqlite3"
    stamp = "2026-12-22T00:00:00.000+00:00"
    later = "2026-12-22T00:00:00.001+00:00"
    with closing(sqlite3.connect(path)) as db, db:
        if kind == "HEARTBEAT":
            db.executemany("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (_hb(i, 1, stamp if i <= 20_000 else later) for i in range(1, 20_003)))
        else:
            db.executemany("INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (_qp(i, 0, stamp if i <= 20_000 else later) for i in range(1, 20_003)))
        db.execute("ANALYZE")
    before = path.read_bytes()
    site = _ReadOnlySite(folder, 12, Event())
    callbacks = 0
    original_open = _ReadOnlySite._open

    def count_step():
        nonlocal callbacks
        callbacks += 1
        return 0

    def instrumented_open(self, store):
        db = original_open(self, store)
        db.set_progress_handler(count_step, 100)
        return db

    monkeypatch.setattr(_ReadOnlySite, "_open", instrumented_open)
    selection = _selection(kind)
    cursor = HistoryIndexCursor(_START, 19_990, 1 if kind == "HEARTBEAT" else 0)
    page, more = read_history_index(site, selection, after=cursor, limit=8)
    assert more and [item.collection_id for item in page] == list(range(19_991, 19_999))
    assert callbacks < 100  # generous 10k VM step cap; old range filter takes >300k
    callbacks = 0
    last, more = read_history_index(site, selection, after=page[-1].cursor(), limit=4)
    assert not more and [item.collection_id for item in last] == [19_999, 20_000, 20_001, 20_002]
    assert [item.received_utc for item in last] == [_START, _START, "2026-12-22T00:00:00.001Z", "2026-12-22T00:00:00.001Z"]
    assert callbacks < 100
    assert read_history_index(site, selection, after=last[-1].cursor()) == ((), False)
    assert path.read_bytes() == before


def test_enrolled_history_reads_only_exact_registered_device_address_role(monkeypatch, tmp_path):
    f = _product_fixture(monkeypatch, tmp_path)
    _seed(f.directory / "history.sqlite3", both=False)
    site = _ReadOnlySite(f.directory, f.slot.reservation.enrollment.site_id, Event(), ("static", "history"))
    selection = HistoryIndexSelection("HEARTBEAT", f.slot.device_id, f.slot.address_id, f.slot.role, _START, _END)
    # Bind the indexed fixtures to this independent Static fixture's exact target.
    with closing(sqlite3.connect(f.directory / "history.sqlite3")) as db, db:
        db.execute("UPDATE heartbeat_facts SET device_id=?,address_id=?,role=? WHERE run_id<>13",
                   (selection.device_id, selection.address_id, selection.role))
    before = (f.directory / "history.sqlite3").read_bytes()
    result, more = app.read_enrolled_history_index(site, selection, limit=2)
    assert [item.collection_id for item in result] == [9, 10] and more
    tail, more = app.read_enrolled_history_index(site, selection, after=result[-1].cursor(), limit=2)
    assert [item.sequence for item in tail] == [3, 2] and not more
    for change in ({"device_id":999999}, {"address_id":999999}, {"role":"BACKUP" if selection.role=="PRIMARY" else "PRIMARY"}):
        from dataclasses import replace
        with pytest.raises(PermissionError, match="not registered"):
            app.read_enrolled_history_index(site, replace(selection, **change))
    for domains in (("static",), ("history",)):
        with pytest.raises(PermissionError, match="pinned"):
            app.read_enrolled_history_index(_ReadOnlySite(f.directory, site.site_id, Event(), domains), selection)
    site.closed.set()
    with pytest.raises(PermissionError, match="pinned"):
        app.read_enrolled_history_index(site, selection)
    assert (f.directory / "history.sqlite3").read_bytes() == before


@pytest.mark.parametrize("kind", ["QUICK_PING", "HEARTBEAT"])
def test_enrolled_history_address_choices_preserve_role_swap_and_exact_window(
    admitted, monkeypatch, role_swap_native_writes, kind,  # noqa: F811
):
    from netconsole.backend import v2_persistent_catalog as catalog
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.repositories import v2_integer_foundation as foundation
    from netconsole.repositories import v2_persistent_management_address as addresses

    site_id, device_id = 8, admitted.device
    primary_ip, backup_ip, active_ip = "192.0.2.1", "192.0.2.2", "192.0.2.9"
    cutover, swap = "2026-12-22T00:10:00.000Z", "2026-12-22T00:30:00.000Z"
    owner = admitted.owner

    def prepare(site):
        primary = site.register_management_address(device_id, "PRIMARY", primary_ip)
        backup = site.register_management_address(device_id, "BACKUP", backup_ip)
        other = site.register_device("Other device", kind="switch")
        other_address = site.register_management_address(other, "PRIMARY", "192.0.2.3")
        return primary, backup, other, other_address

    with owner.metadata_writer().open(runtime=owner) as session:
        closed_id, backup_id, other_id, other_address = session.mutate(prepare)

    headers = {"x-netconsole-session": "a" * 32}
    binding = {"site_id": str(site_id), "requested_launch_id": owner.launch_id}
    device = f"/api/v2/integer/catalog/devices/{device_id}"
    role_path, swap_path = f"{device}/management-address-roles", f"{device}/swap-management-address-roles"
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as server, TestClient(server) as client:
        monkeypatch.setattr(addresses, "time_ns", lambda: history_epoch_millis(cutover) * 1_000_000)
        changed = client.post(f"{device}/change-primary-address", params=binding, headers=headers, json={
            "expected_primary_address_id": str(closed_id), "expected_primary_address": primary_ip,
            "replacement_primary_address": active_ip,
        })
        assert changed.status_code == 200, changed.text
        active_id = changed.json()["address_id"]
        original = client.get(role_path, params=binding, headers=headers)
        assert original.status_code == 200, original.text

        history_path = admitted.site.directory / "history.sqlite3"
        with closing(sqlite3.connect(history_path)) as db, db:
            db.execute(foundation._QUICK_PING_FACTS_DDL)
            db.execute(foundation._QUICK_PING_HISTORY_RANGE_DDL)
            db.execute(foundation._HEARTBEAT_FACTS_DDL)
            db.execute(foundation._HEARTBEAT_HISTORY_RANGE_DDL)

        def persist(collection, address, role, stamp, *, device=device_id, ip=active_ip):
            with closing(sqlite3.connect(history_path)) as db, db:
                if kind == "QUICK_PING":
                    db.execute("INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               _qp(collection, 0, stamp, device=device, address=address, role=role, site=site_id))
                else:
                    db.execute("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               _hb(collection, 1, stamp, device=device, address=address, role=role, site=site_id, target=ip))

        persist(11, closed_id, "PRIMARY", _START, ip=primary_ip)
        persist(12, active_id, "PRIMARY", cutover)
        persist(13, active_id, "PRIMARY", "2026-12-22T00:20:00.000Z")
        persist(14, other_address, "PRIMARY", _START, device=other_id, ip="192.0.2.3")
        monkeypatch.setattr(addresses, "time_ns", lambda: history_epoch_millis(swap) * 1_000_000)
        changed = client.post(swap_path, params=binding, headers=headers, json=_role_swap_request(original.json()))
        assert changed.status_code == 200, changed.text
        assert changed.json()["backup_address_id"] == active_id

        persist(15, active_id, "BACKUP", swap)
        persist(16, backup_id, "PRIMARY", _END, ip=backup_ip)

    # The persisted observation labels survive a fresh launch with a different lease.
    restarted = ProductRuntimeAdmission(admitted.selection, admitted.admission().static_receipt, "b" * 32)
    query = {"site_id": str(site_id), "requested_launch_id": restarted.launch_id, "kind": kind,
             "device_id": str(device_id), "received_from": _START, "received_before": _END}
    path = f"{_PATH}/device-addresses"
    before = {db: db.read_bytes() for db in admitted.site.directory.glob("*.sqlite3")}
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token="a" * 32, launch_id=restarted.launch_id,
        runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
    ) as server, TestClient(server) as client:
        assert client.get(path, params=query).status_code == 401

        def read(**params):
            return client.get(path, params=query | params, headers=headers)

        assert read(site_id="9").status_code == 409
        assert read(requested_launch_id=owner.launch_id).status_code == 409
        assert read(received_before=_START).status_code == 400
        assert read(kind="SYSLOG").status_code == 400
        assert read(after_address_id=str(active_id)).status_code == 400
        assert read(device_id="999").status_code == 403

        result = read(limit=2, received_from="2026-12-22T08:00:00+08:00")
        assert result.status_code == 200, result.text
        assert result.headers["cache-control"] == "no-store"
        first = result.json()
        assert first["received_from"] == _START and first["received_before"] == _END
        assert first["launch_id"] == restarted.launch_id
        assert first["items"] == [
            {"address_id": closed_id, "role": "PRIMARY", "address": primary_ip, "address_closed": True},
            {"address_id": active_id, "role": "PRIMARY", "address": active_ip, "address_closed": False},
        ]
        assert first["has_more"] is True and first["next_cursor"] == {"address_id": active_id, "role": "PRIMARY"}
        cursor = {f"after_{key}": str(value) for key, value in first["next_cursor"].items()}
        second = read(**cursor).json()
        new_role = {"address_id": active_id, "role": "BACKUP", "address": active_ip, "address_closed": False}
        assert second["items"] == [new_role] and not second["has_more"] and second["next_cursor"] is None
        assert read(received_from=swap).json()["items"] == [new_role]
        assert read(received_before=swap).json()["items"] == first["items"]
        assert read(received_from=swap, **cursor).status_code == 400
        assert read(device_id=str(other_id), **cursor).status_code == 400
        assert read(device_id=str(other_id)).json()["items"][0]["address_id"] == other_address
        no_facts = read(kind="HEARTBEAT" if kind == "QUICK_PING" else "QUICK_PING").json()
        assert no_facts["items"] == [] and not no_facts["has_more"] and no_facts["next_cursor"] is None

        for role, expected in (("PRIMARY", [cutover, "2026-12-22T00:20:00.000Z"]), ("BACKUP", [swap])):
            response = client.get(_PATH, params=query | {"address_id": str(active_id), "role": role}, headers=headers)
            assert response.status_code == 200, response.text
            assert [row["received_utc"] for row in response.json()["items"]] == expected
    assert all(db.read_bytes() == contents for db, contents in before.items())


def test_enrolled_history_route_requires_runtime_lease_not_per_query_grant(monkeypatch, tmp_path):
    from contextlib import contextmanager
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    f = _product_fixture(monkeypatch, tmp_path)
    _seed(f.directory / "history.sqlite3", both=False)
    enrollment = f.slot.reservation.enrollment
    # Route boundary test: native pin custody tested separately by runtime
    # admission. Only the admitted lease is substituted with isolated SQLite.
    admission = object.__new__(ProductRuntimeAdmission)
    admission.enrollment, admission.launch_id = enrollment, _LAUNCH
    opened = []
    active = True
    guard_available = True

    @contextmanager
    def held(current):
        assert current is admission
        if not guard_available:
            raise OSError("native guard busy")
        site = _ReadOnlySite(f.directory, enrollment.site_id, Event(), ("static", "history"))
        opened.append(site)
        try:
            yield site, None, None
        finally:
            site.closed.set()

    monkeypatch.setattr(ProductRuntimeAdmission, "hold_site", held)
    server = FastAPI()
    server.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    backend.install_persistent_history_index_route(
        server, enrollment, _LAUNCH, lease_active=lambda: active, runtime_admission=admission,
    )
    params = dict(site_id="12", requested_launch_id=_LAUNCH, kind="HEARTBEAT", device_id="1",
                  address_id="2", role="PRIMARY", received_from=_START, received_before=_END, limit=2)
    original = (f.directory / "history.sqlite3").read_bytes()
    with TestClient(server) as client:
        assert not (f.control / host._FILENAME).exists()
        assert client.get(_PATH, params=params).status_code == 401
        assert client.get(_PATH, params=params | {"site_id":"13"}, headers=_HEADERS).status_code == 409
        assert client.get(_PATH, params=params | {"requested_launch_id":"e"*32}, headers=_HEADERS).status_code == 409
        assert client.get(_PATH, params=params | {"received_before":"2027-02-01T00:00:00.000Z"}, headers=_HEADERS).status_code == 400
        assert not opened
        response = client.get(_PATH, params=params, headers=_HEADERS)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        first = response.json()
        assert [item["run_id"] for item in first["items"]] == [9, 10]
        cursor = {f"after_{key}":str(value) for key, value in first["next_cursor"].items()}
        assert [item["sequence"] for item in client.get(_PATH, params=params | cursor, headers=_HEADERS).json()["items"]] == [3, 2]
        for change in ({"device_id":"9999"}, {"address_id":"9999"}, {"role":"BACKUP"}):
            assert client.get(_PATH, params=params | change, headers=_HEADERS).status_code == 403
        assert opened and all(not site.active() for site in opened)
        guard_available = False
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 503
        active = False
        assert client.get(_PATH, params=params, headers=_HEADERS).status_code == 503
    assert (f.directory / "history.sqlite3").read_bytes() == original
    assert not f.invoked


@pytest.mark.parametrize("real_native", [False, pytest.param(True, marks=pytest.mark.skipif(
    os.name != "nt", reason="requires Windows native immutable Raw handles"))])
def test_enrolled_heartbeat_fact_reconciles_terminal_tasks_original_receipt_and_native_ids(monkeypatch, tmp_path, real_native):
    from contextlib import ExitStack, contextmanager
    from types import SimpleNamespace
    from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task, transition_collection_task, finish_collection_task
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    f = _product_fixture(monkeypatch, tmp_path, native=real_native)
    slot = f.slot
    enrollment = slot.reservation.enrollment
    body = b'{"resp":{"host":"192.0.2.9","seq":1,"rtt":12.25}}'
    stamp = "2026-12-22T08:00:00.000+08:00"
    seal, rows = native.persist_heartbeat_native_slot(slot, body, stamp, 500)
    assert len(rows) == 1
    site = _ReadOnlySite(f.directory, enrollment.site_id, Event())
    task = admit_collection_task(site, operation="HEARTBEAT", session_id=None, source_id=slot.source_id,
                                 generation_id=slot.generation_id, device_id=slot.device_id,
                                 address_id=slot.address_id, role=slot.role)
    transition_collection_task(site, task, expected="ADMITTED", state="RUNNING")
    finish_collection_task(site, task, outcome="OBSERVED", fact_count=1, raw_receipt_sha256=seal.receipt_sha256,
                           raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
                           raw_locator=f"heartbeat/run-{slot.run_id}/{slot.sequence}.raw")
    root = SimpleNamespace(volume_id=enrollment.approved_root_volume_id, file_id=enrollment.approved_root_file_id,
                           api=f.driver, acl=SimpleNamespace(check=lambda *_a, **_k: None))
    admission = object.__new__(ProductRuntimeAdmission)
    admission.enrollment, admission.launch_id = enrollment, _LAUNCH

    exclusive_requests=[]
    @contextmanager
    def held(current, *, exclusive=False):
        assert current is admission
        exclusive_requests.append(exclusive)
        lease = _ReadOnlySite(f.directory, enrollment.site_id, Event())
        with ExitStack() as pins:
            try:
                yield lease, root, pins
            finally:
                lease.closed.set()

    monkeypatch.setattr(ProductRuntimeAdmission, "hold_site", held)
    monkeypatch.setattr(ProductRuntimeAdmission, "collector_guard_drained", property(lambda current: current is admission))
    server = FastAPI()
    server.add_middleware(DesktopSessionMiddleware, token=_TOKEN)
    backend.install_persistent_history_index_route(server, enrollment, _LAUNCH, lease_active=lambda: True, runtime_admission=admission)
    params = dict(site_id=str(enrollment.site_id), requested_launch_id=_LAUNCH, run_id=str(slot.run_id),
                  sequence=str(slot.sequence), source_id=str(slot.source_id), generation_id=str(slot.generation_id),
                  device_id=str(slot.device_id), address_id=str(slot.address_id), role=slot.role, received_utc=_START)
    raw = f.folder / f"{slot.sequence}.raw"
    receipt = raw.with_suffix(".receipt")
    before = {p:p.read_bytes() for p in (raw, receipt, f.directory/"tasks.sqlite3", f.directory/"history.sqlite3")}
    endpoint = _PATH + "/heartbeat-fact"
    with TestClient(server) as client:
        assert client.get(endpoint, params=params).status_code == 401
        assert client.get(endpoint, params=params | {"site_id":"13"}, headers=_HEADERS).status_code == 409
        assert client.get(endpoint, params=params | {"source_id":"99"}, headers=_HEADERS).status_code == 403
        response = client.get(endpoint, params=params, headers=_HEADERS)
        assert response.status_code == 200, response.text
        assert response.json()["evidence"] == "ENROLLED_TASKS_RAW_FACTS_RECONCILED"
        assert response.json()["fact"]["rtt_ms"] == 12.25
        assert {"origin_run_id", "origin_slot_sequence"}.isdisjoint(response.json()["fact"])
        assert response.json()["raw_receipt_sha256"] == seal.receipt_sha256
        raw_path = endpoint + "/raw"
        proof = params | {"receipt_sha256": seal.receipt_sha256}
        assert client.get(raw_path, params=proof).status_code == 401
        assert client.get(raw_path, params=params, headers=_HEADERS).status_code == 400
        assert client.get(endpoint, params=proof, headers=_HEADERS).status_code == 400
        assert client.get(raw_path, params=[*proof.items(), ("sequence", str(slot.sequence))], headers=_HEADERS).status_code == 400
        for changes, status in (
            ({"site_id": "13"}, 409), ({"requested_launch_id": "b" * 32}, 409),
            ({"run_id": "99"}, 403), ({"sequence": "99"}, 403),
            ({"source_id": "99"}, 403), ({"generation_id": "99"}, 403),
            ({"device_id": "99"}, 403), ({"address_id": "99"}, 403), ({"role": "BACKUP"}, 403),
            ({"received_utc": _END}, 503), ({"received_utc": stamp}, 400),
            ({"receipt_sha256": "a" * 64}, 403), ({"receipt_sha256": "invalid"}, 400),
        ):
            rejected = client.get(raw_path, params=proof | changes, headers=_HEADERS)
            assert rejected.status_code == status, (changes, rejected.text)
            assert rejected.headers["cache-control"] == "no-store"
            assert body not in rejected.content
        raw_response = client.get(raw_path, params=proof, headers=_HEADERS)
        assert raw_response.status_code == 200
        assert raw_response.content == body
        assert raw_response.headers["content-type"] == "application/octet-stream"
        assert raw_response.headers["cache-control"] == "no-store"
        assert raw_response.headers["x-netconsole-raw-receipt-sha256"] == seal.receipt_sha256
        assert raw_response.headers["x-netconsole-raw-payload-sha256"] == sha256(body).hexdigest()
        assert all(p.read_bytes() == content for p, content in before.items())
        # The selected user time is receipt time, deliberately not the
        # terminal task wall-clock completion time from this fixture.
        import base64
        from netconsole.backend import v2_unattended_history_export as export
        selection = dict(operation="HEARTBEAT",from_at=_START,before_at=_END,
                         device_id=slot.device_id,address_id=slot.address_id,role=slot.role)
        spool = export.build_enrolled_unattended_history_export(admission,**selection)
        assert exclusive_requests[-1] is True
        document = json.loads(b"".join(export.iter_enrolled_export(spool)))
        assert spool.closed and document["interval"]["time_basis"] == "RECEIVED_AT"
        assert document["summary"] == {"items":1,"facts":1,"complete_committed_range":True}
        assert base64.b64decode(document["items"][0]["raw"]["payload_base64"]) == before[raw]
        assert base64.b64decode(document["items"][0]["raw"]["receipt_base64"]) == before[receipt]
        assert document["items"][0]["facts"][0]["rtt_ms"] == 12.25
        assert "RAW_ONLY_OR_MISSING_NOT_ENUMERATED" in document["coverage"]
        with pytest.raises(LookupError):
            export.build_enrolled_unattended_history_export(admission,**(selection | {"from_at":_END,"before_at":"2026-12-22T02:00:00.000Z"}))
        with monkeypatch.context() as patch:
            patch.setattr(export,"_ENROLLED_MAX_BYTES",16)
            with pytest.raises(ValueError,match="安全上限"):
                export.build_enrolled_unattended_history_export(admission,**selection)
        raw.write_bytes(body.replace(b"12.25", b"10.00"))
        assert client.get(endpoint, params=params, headers=_HEADERS).status_code == 503
        assert client.get(raw_path, params=proof, headers=_HEADERS).status_code == 503
        with pytest.raises(ValueError):
            export.build_enrolled_unattended_history_export(admission,**selection)
        raw.write_bytes(b"a" * (native.FPING_OUTPUT_LIMIT + 1))
        assert client.get(raw_path, params=proof, headers=_HEADERS).status_code == 503
        raw.write_bytes(before[raw])
        receipt.write_bytes(before[receipt] + b" ")
        assert client.get(raw_path, params=proof, headers=_HEADERS).status_code == 503
        receipt.write_bytes(before[receipt])
        with closing(sqlite3.connect(f.directory/"history.sqlite3")) as db, db:
            db.execute("UPDATE heartbeat_facts SET rtt_ms=13")
        assert client.get(endpoint, params=params, headers=_HEADERS).status_code == 503
        with closing(sqlite3.connect(f.directory/"history.sqlite3")) as db, db:
            db.execute("UPDATE heartbeat_facts SET rtt_ms=12.25")
        with closing(sqlite3.connect(f.directory/"tasks.sqlite3")) as db, db:
            db.execute("UPDATE collection_admissions SET raw_file_id=? WHERE task_id=?", ("f"*32, task.task_id))
        assert client.get(endpoint, params=params, headers=_HEADERS).status_code == 403
        with closing(sqlite3.connect(f.directory/"tasks.sqlite3")) as db, db:
            db.execute("UPDATE collection_admissions SET raw_file_id=? WHERE task_id=?", (slot.raw_file_id, task.task_id))
        # The History index and terminal admission still agree. The owning
        # Tasks session must also agree before the slot can be read or exported.
        tasks_path = f.directory / "tasks.sqlite3"
        for column, original in (("source_id", slot.source_id), ("generation_id", slot.generation_id),
                                 ("task_id", task.task_id), ("session_id", task.session_id)):
            changed = original + 100
            with closing(sqlite3.connect(tasks_path)) as db, db:
                assert db.execute(f"UPDATE sessions SET {column}=? WHERE session_id=?",
                                  (changed, task.session_id)).rowcount == 1
            try:
                assert client.get(endpoint, params=params, headers=_HEADERS).status_code == 403
                with pytest.raises(PermissionError, match="Tasks and History binding differs"):
                    export.build_enrolled_unattended_history_export(admission, **selection)
                assert all(p.read_bytes() == before[p] for p in (raw, receipt))
            finally:
                with closing(sqlite3.connect(tasks_path)) as db, db:
                    key = changed if column == "session_id" else task.session_id
                    assert db.execute(f"UPDATE sessions SET {column}=? WHERE session_id=?",
                                      (original, key)).rowcount == 1
        if not real_native:
            f.driver.ids[raw] = bytes.fromhex("f"*32)
            assert client.get(endpoint, params=params, headers=_HEADERS).status_code == 403
            f.driver.ids[raw] = bytes.fromhex(slot.raw_file_id)
        assert client.get(endpoint, params=params, headers=_HEADERS).status_code == 200
        duplicate = admit_collection_task(site, operation="HEARTBEAT", session_id=None, source_id=slot.source_id,
                                           generation_id=slot.generation_id, device_id=slot.device_id,
                                           address_id=slot.address_id, role=slot.role)
        transition_collection_task(site, duplicate, expected="ADMITTED", state="RUNNING")
        finish_collection_task(site, duplicate, outcome="OBSERVED", fact_count=1, raw_receipt_sha256=seal.receipt_sha256,
                               raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
                               raw_locator=f"heartbeat/run-{slot.run_id}/{slot.sequence}.raw")
        assert client.get(endpoint, params=params, headers=_HEADERS).status_code == 403
    assert not f.invoked


@pytest.mark.parametrize("kind",["HEARTBEAT","QUICK_PING"])
def test_shared_short_history_read_waits_for_committed_writer(tmp_path,kind):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError
    from threading import RLock
    folder=tmp_path/"12";folder.mkdir()
    _build_integer_site(folder,12,include_formal_quick_ping=True,include_formal_heartbeat=True)
    path=folder/"history.sqlite3";_seed(path)
    gate=RLock()
    site=_ReadOnlySite(folder,12,Event(),_transaction_gate=gate)
    journal=folder/"history.sqlite3-journal"
    entered=Event()
    def query():
        entered.set()
        return read_history_index(site,_selection(kind),limit=100)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with gate, closing(sqlite3.connect(path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            if kind=="HEARTBEAT":
                writer.execute("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",_hb(20,1,"2026-12-22T00:30:00.000+00:00"))
            else:
                writer.execute("INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",_qp(20,0,"2026-12-22T00:30:00.000+00:00"))
            assert journal.exists()
            pending=pool.submit(query)
            assert entered.wait(1)
            with pytest.raises(TimeoutError):
                pending.result(timeout=0.05)
            writer.commit()
        rows,more=pending.result(timeout=2)
    assert not journal.exists() and not more
    assert [row.collection_id for row in rows]==[9,10,10,10,20]
    assert rows[-1].received_utc=="2026-12-22T00:30:00.000Z"
