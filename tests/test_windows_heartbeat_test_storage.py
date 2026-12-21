"""Synthetic receipt ordering; native handle composition is in test_v2_windows_capture_probe."""

from contextlib import closing
from io import BytesIO
import json
import os
import sqlite3
from threading import Event
from uuid import UUID

import pytest

from netconsole.core.database import Database
from netconsole.core.v2_collection_engine import Capture, Received
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.core.v2_heartbeat_shard_contract import heartbeat_shard_source
from netconsole.storage.v2_windows_heartbeat_test_storage import _HeartbeatReceiptReadModel, _HeartbeatReceiptSegment
from netconsole.storage.v2_heartbeat_timing_witness import TIMED_HEARTBEAT_SELECTOR

_ROSTER = (("127.0.0.1", "synthetic-mr", "PRIMARY"),)
_READ = "2026-12-20T01:02:03.400+08:00"


def test_loopback_producer_does_not_accept_desktop_mode(tmp_path, monkeypatch):
    from netconsole.services.ground_unattended import heartbeat_v2

    def never_open(*args, **kwargs):
        pytest.fail("non-TEST producer must reject before opening any Windows capture handle")

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    monkeypatch.setattr(heartbeat_v2, "open_private_windows_test_heartbeat", never_open)
    stream = StreamKey(str(UUID(int=1)), str(UUID(int=2)), str(UUID(int=3)), str(UUID(int=4)))
    with pytest.raises(PermissionError, match="source TEST"):
        heartbeat_v2.capture_windows_test_heartbeat_loopback(tmp_path, stream, site_alias="fixture", roster=_ROSTER)


def test_finite_native_runner_cancelled_before_any_pin_or_spawn(monkeypatch):
    from netconsole.services.ground_unattended import heartbeat_v2

    def forbidden(*_args, **_kwargs):
        pytest.fail("pre-cancelled owner must not examine the executable, spawn or publish")

    monkeypatch.setattr(heartbeat_v2, "_pinned_windows_loopback_exe", forbidden)
    stop = Event()
    stop.set()
    with pytest.raises(heartbeat_v2.HeartbeatLoopbackCancelled):
        heartbeat_v2.run_windows_test_heartbeat_loopback(
            forbidden, stop_event=stop, process_observer=forbidden,
        )


def test_finite_native_runner_watchdog_is_not_owner_cancellation():
    from netconsole.services.ground_unattended import heartbeat_v2

    stop = Event()
    deadline = Event()
    signals = heartbeat_v2._HeartbeatStopSignals(stop, deadline)
    assert not signals.is_set()
    deadline.set()
    assert signals.is_set() and not stop.is_set()
    with pytest.raises(heartbeat_v2.HeartbeatRawDrainIncomplete) as error:
        signals.check()
    assert not isinstance(error.value, heartbeat_v2.HeartbeatLoopbackCancelled)


@pytest.mark.skipif(os.name != "nt", reason="requires Windows native file sharing")
def test_loopback_pins_its_source_executable_and_runtime_against_write_open():
    from netconsole.services.ground_unattended import heartbeat_v2

    with heartbeat_v2._pinned_windows_loopback_exe() as executable:
        for artifact in (executable, executable.with_name("cygwin1.dll")):
            with pytest.raises(PermissionError), artifact.open("r+b"):
                pytest.fail("matched fping image must remain protected while capturing")


@pytest.fixture
def fixture_parts(tmp_path, monkeypatch):
    for name, value in {
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_STORAGE_MODE": "isolated_test",
        "NETCONSOLE_COLLECTION_MODE": "disabled", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }.items():
        monkeypatch.setenv(name, value)
    site = str(UUID(int=1))
    stream = StreamKey(site, heartbeat_shard_source(site, _ROSTER, timed=True), str(UUID(int=2)), str(UUID(int=3)))
    raw_path = tmp_path / "1.raw"
    raw_path.touch()
    with raw_path.open("r+b", buffering=0) as raw, closing(Database(tmp_path / "receipts.sqlite3").connect()) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        db.execute("PRAGMA synchronous=FULL")
        yield raw, raw_path, db, stream


def _record(stream, sequence, payload):
    return Received(ObservationKey(stream, sequence), TIMED_HEARTBEAT_SELECTOR, 1,
                    Capture(payload, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.UNKNOWN), sequence)


def test_closed_read_model_only_selects_and_validates_whole_inventory(fixture_parts):
    raw, raw_path, db, stream = fixture_parts
    writer = _HeartbeatReceiptSegment(raw, db, stream, site_alias="fixture", roster=_ROSTER)
    record = _record(stream, 1, b"synthetic local receipt\n")
    writer.confirm_timed(record, _READ, 1000)
    writer.seal(1)
    original = raw_path.read_bytes()
    db.execute("PRAGMA query_only=ON")
    statements = []
    db.set_trace_callback(statements.append)
    try:
        model = _HeartbeatReceiptReadModel(
            BytesIO(original), db, stream, site_alias="fixture", roster=_ROSTER, snapshot_size=len(original),
        )
        assert model._sealed_records()[0][0] == record
        tail = original + b"unconfirmed tail"
        with pytest.raises(ValueError, match="Raw tail"):
            _HeartbeatReceiptReadModel(
                BytesIO(tail), db, stream, site_alias="fixture", roster=_ROSTER, snapshot_size=len(tail),
            )._sealed_records()
    finally:
        db.set_trace_callback(None)
    assert statements and all(statement.lstrip().upper().startswith("SELECT") for statement in statements)
    assert not db.in_transaction and raw_path.read_bytes() == original


def test_exact_local_heartbeat_receipt_and_reopen(fixture_parts):
    raw, raw_path, db, stream = fixture_parts
    segment = _HeartbeatReceiptSegment(raw, db, stream, site_alias="fixture", roster=_ROSTER)
    segment.require_empty()
    record = _record(stream, 1, b"0.8 ms\r\n")
    assert not segment.confirm_timed(record, _READ, 1000).replayed
    with pytest.raises(ValueError, match="new generation"):
        segment.require_empty()
    assert segment.confirm_timed(record, _READ, 1000).replayed
    with pytest.raises(ValueError, match="time conflict"):
        segment.confirm_timed(record, "2026-12-20T01:02:03.401+08:00", 1000)
    segment.seal(1)
    reopened = _HeartbeatReceiptSegment(raw, db, stream, site_alias="fixture", roster=_ROSTER)
    received, receipt, evidence = reopened.read_sealed()[0]
    assert received == record and receipt.replayed
    assert json.loads(evidence)["host_read_time"] == _READ
    assert raw_path.read_bytes() == record.capture.payload
    with pytest.raises(ValueError, match="sealed"):
        reopened.confirm_timed(_record(stream, 2, b"1.6 ms\n"), _READ, 1000)
    with pytest.raises(ValueError, match="another shard"):
        _HeartbeatReceiptSegment(raw, db, stream, site_alias="other", roster=_ROSTER)


def test_raw_sync_precedes_receipt_and_failed_receipt_leaves_unconfirmed_tail(fixture_parts, monkeypatch):
    raw, raw_path, db, stream = fixture_parts
    segment = _HeartbeatReceiptSegment(raw, db, stream, site_alias="fixture", roster=_ROSTER)
    record = _record(stream, 1, b"confirmed\n")
    segment.confirm_timed(record, _READ, 1000)
    second = _record(stream, 2, b"not confirmed\n")
    from netconsole.storage import v2_windows_heartbeat_test_storage as module
    fsync = module.os.fsync
    synced = []

    def witness_sync(fd):
        synced.append(raw_path.read_bytes())
        assert db.execute("SELECT COUNT(*) FROM heartbeat_receipt").fetchone()[0] == 1
        fsync(fd)

    monkeypatch.setattr(module.os, "fsync", witness_sync)
    db.set_authorizer(lambda action, table, *_: sqlite3.SQLITE_DENY
                      if action == sqlite3.SQLITE_INSERT and table == "heartbeat_receipt" else sqlite3.SQLITE_OK)
    with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
        segment.confirm_timed(second, _READ, 1000)
    db.set_authorizer(None)
    assert synced == [b"confirmed\nnot confirmed\n"]
    assert [row[0] for row in db.execute("SELECT sequence FROM heartbeat_receipt")] == [1]
    for operation in (lambda: segment.confirm_timed(second, _READ, 1000), lambda: segment.seal(1)):
        with pytest.raises(ValueError, match="unconfirmed Heartbeat Raw tail"):
            operation()
    assert raw_path.read_bytes() == synced[0]


def test_wrong_witness_and_wrong_sequence_never_write_raw(fixture_parts):
    raw, raw_path, db, stream = fixture_parts
    segment = _HeartbeatReceiptSegment(raw, db, stream, site_alias="fixture", roster=_ROSTER)
    with pytest.raises(ValueError, match="clock and launch timeout"):
        segment.confirm_timed(_record(stream, 1, b"fixture\n"), _READ, 45)
    with pytest.raises(ValueError, match="non-contiguous"):
        segment.confirm_timed(_record(stream, 2, b"fixture\n"), _READ, 1000)
    assert raw_path.read_bytes() == b""
    assert db.execute("SELECT COUNT(*) FROM heartbeat_receipt").fetchone()[0] == 0
