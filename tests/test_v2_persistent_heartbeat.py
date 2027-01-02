"""Native-slot control fixture; no real device or persistent business data."""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
import os
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_heartbeat as hb
from netconsole.application.rail_transit import v2_persistent_raw_pair as pair
from netconsole.backend.v2_persistent_heartbeat import _HeartbeatProductOwner
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, TrustedV2CatalogEnrollment
from netconsole.storage.v2_windows_capture_probe import _Win32
from test_v2_persistent_syslog_raw_run import RunDriver

_STAMP = "2026-01-01T12:00:00.123+08:00"
_REPLY = b'{"resp":{"host":"192.0.2.9","seq":1,"rtt":12.25}}'
_TIMEOUT = b'{"timeout":{"host":"192.0.2.9","seq":2}}'


def test_heartbeat_single_owner_releases_native_drained_slot_without_task_readback():
    released = []
    owner = _HeartbeatProductOwner.__new__(_HeartbeatProductOwner)
    owner._lock = __import__("threading").RLock()
    token = object()
    owner._scheduled = ("job", "device", token, None)
    owner._application = SimpleNamespace(state="STOPPED", drained=True, collection_tasks=lambda: [{"outcome": None}])
    owner._scheduler = SimpleNamespace(
        owns_job=lambda job, owned_token: False,
        owns_parked_device=lambda key, owned_token: True,
        release_parked_device=lambda key, owned_token: released.append((key, owned_token)) or True,
    )
    assert owner._schedule_release_after_native() is True
    assert released == [("device", token)]


def test_heartbeat_dispatch_does_not_park_native_drained_owner():
    from concurrent.futures import Future

    from netconsole.core.v2_collection_scheduler import ScheduleAdmission

    class Scheduler:
        def __init__(self):
            self.parked = []

        def submit(self, _job, _key, dispatch, **_kwargs):
            future = Future()
            dispatch(Event())
            future.set_result(None)
            return ScheduleAdmission.ACCEPTED, future

        def owns_parked_device(self, _key, _token):
            return False

        def park_device(self, key, token):
            self.parked.append((key, token))

    scheduler = Scheduler()
    owner = _HeartbeatProductOwner(
        None,
        SimpleNamespace(enrollment=SimpleNamespace(site_id=9)),
        scheduler,
    )
    application = SimpleNamespace(drained=True)

    def start_native(_selection, *, scheduled_stop):
        assert not scheduled_stop.is_set()
        owner._application = application
        return {"state": "STOPPED"}

    owner._start_native = start_native
    assert owner.start((4, 5)) == {"state": "STOPPED"}
    assert scheduler.parked == []
    assert owner._scheduled is None


def test_heartbeat_task_snapshot_reports_database_failure_as_unavailable():
    owner = _HeartbeatProductOwner.__new__(_HeartbeatProductOwner)

    def unavailable():
        raise sqlite3.DatabaseError("synthetic Tasks read failure")

    owner._application = SimpleNamespace(collection_tasks=unavailable)

    assert owner.task_snapshot() == {"status": "UNAVAILABLE", "tasks": []}


def _fixture(monkeypatch, tmp_path, *, enabled=True, native=False):
    root_path = tmp_path / "fixture"
    directory = root_path / "12"
    directory.mkdir(parents=True)
    _build_integer_site(directory, 12, include_formal_heartbeat=enabled)
    static = directory / "static.sqlite3"
    with closing(sqlite3.connect(static)) as db, db:
        db.execute("INSERT INTO devices(device_id,name,kind,retired) VALUES(1,'synthetic','switch',0)")
        db.execute("INSERT INTO management_addresses(address_id,device_id,role,address) VALUES(2,1,'PRIMARY','192.0.2.9')")
        db.execute("INSERT INTO sources(source_id,name) VALUES(3,'synthetic')")
        db.execute("INSERT INTO source_generations VALUES(3,4)")
        db.execute("INSERT INTO source_device_bindings VALUES(3,4,1,1)")
    layer = directory / "raw"
    folder = layer / "heartbeat" / "run-21"
    folder.mkdir(parents=True)
    raw = folder / "1.raw"
    receipt = folder / "1.receipt"
    raw.touch()
    receipt.touch()
    api = _Win32() if native else RunDriver(layer)
    if native:
        with ExitStack() as held:
            _, identity = api.open_checked(layer, held, directory=True)
            volume = int(identity.volume)
    else:
        volume = 11
    def native_id(path):
        if native:
            with ExitStack() as held:
                _, identity = api.open_checked(path, held, directory=path.is_dir(), snapshot_reader=not path.is_dir())
                return bytes(identity.file_id).hex()
        return api.ids.setdefault(path, (len(api.ids) + 123).to_bytes(16, "little")).hex()

    ids = tuple(native_id(path) for path in (
        static, directory / "history.sqlite3", layer, folder, raw, receipt,
    ))
    enrollment = TrustedV2CatalogEnrollment(root_path, 12, "1" * 64, f"{volume:016x}", "2" * 32, "3" * 64)
    reservation = ApprovedV2CollectorReservation(enrollment, "4" * 32)
    slot = hb.TrustedHeartbeatNativeSlot(reservation, 21, 1, 3, 4, 1, 2, "PRIMARY", "192.0.2.9", *ids)
    leased = set()
    root = SimpleNamespace(
        volume_id=enrollment.approved_root_volume_id, file_id=enrollment.approved_root_file_id,
        api=api, acl=SimpleNamespace(check=lambda _handle, protected: None),
    )

    @contextmanager
    def reserve(value, *, approved_static_file_id):
        assert value == reservation
        if approved_static_file_id != ids[0]:
            raise PermissionError("Static identity mismatch")
        assert not leased
        leased.add(1)
        closed = Event()
        try:
            yield _ReadOnlySite(directory, 12, closed)
        finally:
            closed.set()
            leased.remove(1)

    @contextmanager
    def pin(path):
        assert path == root_path and leased
        yield root

    monkeypatch.setattr(hb, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(hb, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(hb, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    if not native:
        monkeypatch.setattr(hb, "_publish_approved_empty_pair",
                            lambda *args, **kwargs: pair._publish_approved_empty_pair(
                                *args, **kwargs, write_and_flush=api.flush))
    return slot, api, folder, directory


def seed_runtime_heartbeat_catalog(directory, *, first_kind="switch", first_primary="192.0.2.1"):
    """Synthetic runtime fixture with exact primary and backup addresses."""
    with closing(sqlite3.connect(directory / "static.sqlite3")) as db, db:
        db.executemany("INSERT INTO devices(device_id,name,kind) VALUES (?,?,?)",
                       ((11,"synthetic switch",first_kind),(33,"second","switch")))
        db.executemany("INSERT INTO management_addresses VALUES (?,?,?,?)",
                       ((21,11,"PRIMARY",first_primary),(22,11,"BACKUP","127.0.0.1"),
                        (23,33,"PRIMARY","192.0.2.3")))


def assert_runtime_heartbeat_counts(directory):
    """Cold-read both Heartbeat windows and Quick Ping sessions in the mixed fixture."""
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM heartbeat_facts").fetchone() == (2,)
        assert db.execute(
            "SELECT operation,count(*) FROM collection_history_index "
            "WHERE outcome='OBSERVED' GROUP BY operation ORDER BY operation"
        ).fetchall() == [("HEARTBEAT", 2), ("QUICK_PING", 2)]


@pytest.mark.parametrize("payload,outcome", [(_REPLY, "REPLY"), (_TIMEOUT, "NO_REPLY")])
def test_immutable_raw_fact_and_independent_cold_read(monkeypatch, tmp_path, payload, outcome):
    slot, api, folder, _directory = _fixture(monkeypatch, tmp_path)
    seal, rows = hb.persist_heartbeat_native_slot(slot, payload, _STAMP, 500)
    assert len(rows) == 1 and rows[0][11] == outcome
    assert (folder / "1.raw").read_bytes() == payload
    assert api.operations.index(("open-read", "1.raw")) < api.operations.index(("flush", "1.receipt"))
    assert hb.read_heartbeat_native_slot(hb.TrustedHeartbeatNativeRead(slot, seal)) == rows
    with pytest.raises(ValueError):
        hb.persist_heartbeat_native_slot(slot, b"replacement", _STAMP, 500)
    assert hb.read_heartbeat_native_slot(hb.TrustedHeartbeatNativeRead(slot, seal)) == rows


@pytest.mark.parametrize("payload", [
    b'bad', b'{"timeout":{"host":"wrong","seq":0}}', b'{"resp":{"host":"192.0.2.9","seq":true,"rtt":1}}',
    b'{"resp":{"host":"192.0.2.9","seq":1,"rtt":NaN}}', b'{"timeout":{"host":"192.0.2.9","seq":1,"rtt":null}}',
    b'{"summary":{"host":"192.0.2.9"}}', b'{"timeout":{"host":"192.0.2.9","seq":1,"seq":2}}',
])
def test_uninterpreted_preserved_not_false_timeout(monkeypatch, tmp_path, payload):
    slot, _, folder, _ = _fixture(monkeypatch, tmp_path)
    seal, rows = hb.persist_heartbeat_native_slot(slot, payload, _STAMP, 500)
    assert rows == () and (folder / "1.raw").read_bytes() == payload
    assert hb.read_heartbeat_native_slot(hb.TrustedHeartbeatNativeRead(slot, seal)) == ()


def test_partial_failure_and_no_schema_never_overwrite(monkeypatch, tmp_path):
    slot, api, folder, _ = _fixture(monkeypatch, tmp_path)
    api.fail_flush = "1.receipt"
    with pytest.raises(OSError):
        hb.persist_heartbeat_native_slot(slot, _REPLY, _STAMP, 500)
    assert (folder / "1.raw").read_bytes() == _REPLY
    assert (folder / "1.receipt").read_bytes() == b""
    with pytest.raises(ValueError):
        hb.persist_heartbeat_native_slot(slot, _REPLY, _STAMP, 500)


def test_missing_schema_stale_static_or_changed_identity(monkeypatch, tmp_path):
    slot, _, folder, _ = _fixture(monkeypatch, tmp_path, enabled=False)
    with pytest.raises(ValueError, match="not independently provisioned"):
        hb.persist_heartbeat_native_slot(slot, _REPLY, _STAMP, 500)
    assert (folder / "1.raw").read_bytes() == b""


def test_exact_static_scope_and_seal_tampering(monkeypatch, tmp_path):
    slot, _, folder, directory = _fixture(monkeypatch, tmp_path)
    with pytest.raises(PermissionError, match="target"):
        hb.persist_heartbeat_native_slot(replace(slot, role="BACKUP"), _REPLY, _STAMP, 500)
    with pytest.raises(PermissionError, match="target"):
        hb.persist_heartbeat_native_slot(replace(slot, generation_id=5), _REPLY, _STAMP, 500)
    with pytest.raises(PermissionError, match="History"):
        hb.persist_heartbeat_native_slot(replace(slot, history_file_id="e" * 32), _REPLY, _STAMP, 500)
    assert (folder / "1.raw").read_bytes() == b""
    seal, rows = hb.persist_heartbeat_native_slot(slot, _REPLY, _STAMP, 500)
    approval = hb.TrustedHeartbeatNativeRead(slot, seal)
    with pytest.raises(ValueError, match="seal"):
        hb.read_heartbeat_native_slot(hb.TrustedHeartbeatNativeRead(slot, replace(seal, raw_sha256="a" * 64)))
    assert hb.read_heartbeat_native_slot(approval) == rows
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db, db:
        db.execute("UPDATE heartbeat_facts SET rtt_ms=42")
    with pytest.raises(ValueError, match="History differs"):
        hb.read_heartbeat_native_slot(approval)


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS native handles")
def test_native_windows_raw_and_history(monkeypatch, tmp_path):
    slot, _, _folder, _ = _fixture(monkeypatch, tmp_path, native=True)
    seal, records = hb.persist_heartbeat_native_slot(slot, _REPLY, _STAMP, 500)
    assert len(records) == 1
    assert hb.read_heartbeat_native_slot(hb.TrustedHeartbeatNativeRead(slot, seal)) == records


def test_heartbeat_current_is_exact_persistent_and_rejects_stale_generation(tmp_path):
    from netconsole.repositories.v2_persistent_heartbeat_facts import (
        publish_native_heartbeat_fact,
        read_native_heartbeat_current,
    )

    directory = tmp_path / "12"
    directory.mkdir()
    _build_integer_site(directory, 12, include_formal_heartbeat=True)
    with closing(sqlite3.connect(directory / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO devices(device_id,name,kind,retired) VALUES(1,'synthetic','switch',0)")
        db.execute("INSERT INTO management_addresses(address_id,device_id,role,address) VALUES(2,1,'PRIMARY','192.0.2.9')")
        db.execute("INSERT INTO sources(source_id,name) VALUES(3,'synthetic')")
        db.execute("INSERT INTO source_generations VALUES(3,4)")
        db.execute("INSERT INTO source_device_bindings VALUES(3,4,1,1)")
    site = _ReadOnlySite(directory, 12, Event())
    target = ((1, 2, "PRIMARY", 3, 4),)
    assert read_native_heartbeat_current(site, target) == ({
        "device_id": 1, "address_id": 2, "role": "PRIMARY", "source_id": 3,
        "generation_id": 4, "status": "UNKNOWN",
    },)

    reply = (21, 1, 12, 3, 4, 1, 2, "PRIMARY", "192.0.2.9", _STAMP,
             1, "REPLY", 12.25, 500, "1" * 64)
    no_reply = (22, 1, 12, 3, 4, 1, 2, "PRIMARY", "192.0.2.9", _STAMP,
                1, "NO_REPLY", None, 500, "2" * 64)
    history = directory / "history.sqlite3"
    assert publish_native_heartbeat_fact(site, history, (21, 1), reply) == (reply,)
    assert read_native_heartbeat_current(site, target)[0]["status"] == "REPLY"
    assert publish_native_heartbeat_fact(site, history, (22, 1), no_reply) == (no_reply,)
    assert read_native_heartbeat_current(site, target)[0]["status"] == "NO_REPLY"
    # A delayed older completion cannot roll Current back over a newer run.
    older = (reply[0], 2, *reply[2:10], 2, "REPLY", 8.0, *reply[13:])
    assert publish_native_heartbeat_fact(site, history, (21, 2), older) == (older,)
    current = read_native_heartbeat_current(site, target)[0]
    assert (current["run_id"], current["status"], current["rtt_ms"]) == (22, "NO_REPLY", None)

    with closing(sqlite3.connect(directory / "static.sqlite3")) as db, db:
        db.execute("INSERT INTO source_generations VALUES(3,5)")
        db.execute("INSERT INTO source_device_bindings VALUES(3,5,1,1)")
    assert read_native_heartbeat_current(site, ((1, 2, "PRIMARY", 3, 5),))[0]["status"] == "UNKNOWN"


@pytest.mark.parametrize("fault", [None, "missing", "changed", "raw-only"])
def test_closed_heartbeat_history_uses_one_exact_bounded_query(monkeypatch, tmp_path, fault):
    from netconsole.repositories.v2_persistent_heartbeat_facts import read_native_heartbeat_facts

    directory = tmp_path / "12"
    directory.mkdir()
    _build_integer_site(directory, 12, include_formal_heartbeat=True)
    history = directory / "history.sqlite3"

    def fact(run, sequence):
        return (run, sequence, 12, 3, 4, 1, 2, "PRIMARY", "192.0.2.9", _STAMP,
                sequence, "REPLY", 12.25, 500, "1" * 64)

    # Full bounded request with a deliberate nonconsecutive selection and a
    # RAW_ONLY entry; facts from unselected keys/runs must remain invisible.
    selection = tuple(((21, seq), None if seq == 5 else fact(21, seq)) for seq in range(1, 64, 2))
    rows = [expected for _, expected in selection if expected is not None]
    if fault == "missing":
        rows.remove(fact(21, 3))
    elif fault == "changed":
        row = fact(21, 3)
        rows[rows.index(row)] = (*row[:12], 13.0, *row[13:])
    elif fault == "raw-only":
        rows.append(fact(21, 5))
    rows.extend((fact(21, 2), fact(22, 5)))
    with closing(sqlite3.connect(history)) as db, db:
        db.executemany("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    before = history.read_bytes()
    selects = []

    def open_history(role):
        assert role == "history"
        db = sqlite3.connect(history.as_uri() + "?mode=ro", uri=True)
        db.set_trace_callback(lambda sql: selects.append(sql) if "FROM heartbeat_facts" in sql else None)
        return db

    site = SimpleNamespace(site_id=12, _open=open_history)
    if fault is None:
        expected_result = tuple(() if expected is None else (expected,) for _, expected in selection)
        assert read_native_heartbeat_facts(site, selection) == expected_result
    else:
        with pytest.raises(ValueError, match="History differs"):
            read_native_heartbeat_facts(site, selection)
    assert len(selects) == 1
    assert history.read_bytes() == before


def assert_synthetic_heartbeat_identity(directory, run_id, expected):
    """Read isolated persisted heartbeat facts for a native runtime regression."""
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
        assert db.execute("SELECT device_id,address_id FROM heartbeat_facts WHERE run_id=?", (int(run_id),)).fetchall() == expected
