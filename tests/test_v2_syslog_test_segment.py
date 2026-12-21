"""Cross-platform confirmation ordering, not the Windows product collector."""
from contextlib import closing, contextmanager
from dataclasses import replace
import json
from pathlib import Path
import os
import socket
import subprocess
import sys

import pytest

from netconsole.core.database import Database
from netconsole.core.v2_collection_engine import Capture, Received
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.storage.v2_syslog_test_segment import TestSyslogReceiptSegment

STREAM = StreamKey(*(f"00000000-0000-4000-8000-00000000000{i}" for i in range(1, 5)))


def _received(sequence, payload=b"<31>synthetic TEST syslog"):
    return Received(
        ObservationKey(STREAM, sequence), "syslog_udp_application", 1,
        Capture(payload, CaptureFormat.SYSLOG_APPLICATION_BYTES, TargetRole.UNKNOWN), 123 + sequence,
    )


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    for key, value in {
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_STORAGE_MODE": "isolated_test",
        "NETCONSOLE_COLLECTION_MODE": "disabled", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_DATA_ROOT": str(tmp_path / "active"),
    }.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def paths(tmp_path):
    raw = tmp_path / "test-segment.raw"
    raw.touch()
    index = tmp_path / "index.db"
    with closing(Database(index).connect()) as connection:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    return raw, index


@contextmanager
def _open(paths, *, synchronous="FULL", stream=STREAM):
    raw, index = paths
    assert raw.is_file() and index.is_file()
    with raw.open("r+b", buffering=0) as handle, closing(Database(index).connect()) as db:
        db.row_factory = None
        db.execute(f"PRAGMA synchronous={synchronous}")
        yield TestSyslogReceiptSegment(handle, db, stream), db


def test_loopback_datagrams_read_back_after_seal_without_opening_the_product_gate(paths):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as observer, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        observer.bind(("127.0.0.1", 0))
        sender.bind(("127.0.0.1", 0))
        observer.settimeout(3)
        with _open(paths) as (segment, _):
            for i in range(1, 3):
                message = f"<31>isolated syslog {i}".encode()
                sender.sendto(message, observer.getsockname())
                body, peer = observer.recvfrom(65_535)
                assert peer == sender.getsockname()
                result = segment.persist(_received(i, body))
                assert result.raw.byte_length == len(message) and not result.replayed
            with pytest.raises(ValueError, match="count differs"):
                segment.seal(3)
            segment.seal(2)
            segment.seal(2)
    with _open(paths) as (segment, _):
        samples = segment.replay_sealed()
        assert [item.received.capture.payload for item in samples] == [b"<31>isolated syslog 1", b"<31>isolated syslog 2"]
        assert segment.persist(samples[0].received).replayed
        with pytest.raises(ValueError, match="immutable"):
            segment.persist(_received(1, b"changed"))
        with pytest.raises(ValueError, match="sealed"):
            segment.persist(_received(3))
    assert paths[0].read_bytes() == b"<31>isolated syslog 1<31>isolated syslog 2"


def test_windows_syslog_scope_receipt_is_atomic_versioned_and_replayed_exactly(paths, tmp_path, monkeypatch):
    from uuid import UUID, uuid5
    from netconsole.storage.v2_syslog_crash_verifier import _verify_crash_copy
    from netconsole.storage.v2_syslog_receipt_witness import WindowsTestSyslogScopeWitness
    from netconsole.storage.v2_windows_capture_probe import WindowsTestCrashSnapshot

    # Synthetic source context on the known native format. No UDP or Windows APIs here.
    namespace = UUID(STREAM.site_id)
    scope = WindowsTestSyslogScopeWitness(
        "demo", "scope-test-run", "UDP", "127.0.0.1", 14001, 2, "2026-12-20T10:11:12.123+08:00",
    )
    session = uuid5(namespace, "netconsole.ground-syslog.session.v1:" + scope.run_id)
    source = uuid5(namespace, '["netconsole.syslog.peer.application.v1","UDP","127.0.0.1",14001]')
    stream = StreamKey(str(namespace), str(source), str(session), STREAM.generation_id)
    first, second = (
        replace(_received(i, f"<31>retained sample {i}".encode()), key=ObservationKey(stream, i)) for i in (1, 2)
    )
    with _open(paths, stream=stream) as (segment, db):
        segment.persist(first)  # v1 remains readable but gains no provenance.
        for invalid in (
            replace(scope, peer_port=14002), replace(scope, run_id="different-run"),
            replace(scope, peer_receive_sequence=1), replace(scope, receive_time="2026-12-20T10:11:12.123"),
            replace(scope, receive_time="2026-12-20T10:11:12.123-00:00"),
        ):
            with pytest.raises(ValueError):
                segment.persist(second, scope=invalid)
        assert paths[0].read_bytes() == first.capture.payload
        assert db.execute("SELECT COUNT(*) FROM test_syslog_receipt").fetchone() == (1,)

        calls = []
        sync = os.fsync

        def observe_sync(fd):
            sync(fd)
            calls.append("Raw fsync")

        def observe_sql(statement):
            if statement.startswith("INSERT INTO test_syslog_receipt"):
                calls.append("receipt insert")
            elif statement == "COMMIT":
                calls.append("WAL commit")

        db.set_trace_callback(observe_sql)
        with monkeypatch.context() as patch:
            patch.setattr(os, "fsync", observe_sync)
            receipt = segment.persist(second, scope=scope)
        assert calls == ["Raw fsync", "receipt insert", "WAL commit"]
        assert segment.persist(second, scope=scope).replayed
        for mismatch in (None, replace(scope, receive_time="2026-12-20T02:11:12.123+00:00"), replace(scope, site_alias="another")):
            with pytest.raises(ValueError, match="immutable"):
                segment.persist(second, scope=mismatch)
        rows = dict(db.execute("SELECT sequence, witness FROM test_syslog_receipt").fetchall())
        assert set(json.loads(rows[1])) == {"selector", "attempt", "received_at"}
        v2 = json.loads(rows[2])["scope"]
        assert v2["version"] == 2 and v2["receive_time"] == scope.receive_time
        assert v2["raw_sha256"] == receipt.raw.sha256 and v2["stream"]["generation_id"] == stream.generation_id
        assert v2["site_alias"] == scope.site_alias and v2["peer_receive_sequence"] == 2
        segment.seal(2)
        assert [replayed.received for replayed in segment.replay_sealed()] == [first, second]

        raw, index = paths
        def verify_analysis_copy():
            inventory = (
                ("1.raw", raw.read_bytes()), ("receipts.sqlite3", index.read_bytes()),
                ("receipts.sqlite3-wal", index.with_name(index.name + "-wal").read_bytes()),
            )
            snapshot = WindowsTestCrashSnapshot(1, b"S" * 16, tuple(
                (name, bytes([i]) * 16) for i, (name, _) in enumerate(inventory, 1)
            ), inventory)
            return _verify_crash_copy(snapshot, stream, tmp_path)

        verified = verify_analysis_copy()
        assert verified.confirmed_count == verified.sealed_count == 2
        assert verified.unconfirmed_raw_bytes == 0
        for field, value in (("version", 99), ("raw_sha256", "0" * 64)):
            edited = json.loads(rows[2])
            edited["scope"][field] = value
            with db:
                db.execute("UPDATE test_syslog_receipt SET witness=? WHERE sequence=2", (
                    json.dumps(edited, sort_keys=True, separators=(",", ":")),))
            with pytest.raises(ValueError):
                segment.replay_sealed()
            with pytest.raises(ValueError):
                verify_analysis_copy()
        assert raw.read_bytes() == first.capture.payload + second.capture.payload


def test_reject_non_full_index_without_receipt(paths):
    with pytest.raises(ValueError, match="synchronous=FULL"):
        with _open(paths, synchronous="NORMAL"):
            pytest.fail("accepted weaker synchronous mode")
    assert paths[0].read_bytes() == b""


def test_fsync_error_keeps_unconfirmed_tail_and_cannot_seal(paths, monkeypatch):
    with _open(paths) as (segment, db):
        with monkeypatch.context() as patch:
            def fail_sync(_fd):
                raise OSError("synthetic flush failure")
            patch.setattr(os, "fsync", fail_sync)
            with pytest.raises(OSError, match="flush failure"):
                segment.persist(_received(1))
        assert db.execute("SELECT count(*) FROM test_syslog_receipt").fetchone()[0] == 0
    assert paths[0].read_bytes() == _received(1).capture.payload
    with _open(paths) as (segment, _):
        with pytest.raises(ValueError, match="unconfirmed Raw tail"):
            segment.persist(_received(1))
        with pytest.raises(ValueError, match="unconfirmed Raw tail"):
            segment.seal(0)


def test_short_write_does_not_confirm_or_overwrite_unconfirmed_tail(paths, monkeypatch):
    class ShortWriter:
        def __init__(self, handle):
            self.handle = handle

        def __getattr__(self, name):
            return getattr(self.handle, name)

        def write(self, payload):
            return self.handle.write(payload[:3])

    first, second = _received(1), _received(2, b"<31>other message")
    with _open(paths) as (segment, db):
        segment.persist(first)
        with monkeypatch.context() as patch:
            patch.setattr(segment, "_raw", ShortWriter(segment._raw))
            with pytest.raises(OSError, match="short Raw segment write"):
                segment.persist(second)
        assert db.execute("SELECT sequence FROM test_syslog_receipt").fetchall() == [(1,)]
    assert paths[0].read_bytes() == first.capture.payload + second.capture.payload[:3]
    with _open(paths) as (segment, _):
        assert segment.persist(first).replayed
        with pytest.raises(ValueError, match="unconfirmed Raw tail"):
            segment.persist(second)


@pytest.mark.parametrize("boundary", ["before_flush", "after_flush", "after_confirm", "before_seal", "after_seal"])
def test_cold_open_after_real_process_exit(paths, boundary):
    child = r"""
import os
import sys
from pathlib import Path
from tests.test_v2_syslog_test_segment import _open, _received
raw, index, boundary = sys.argv[1:]
with _open((Path(raw), Path(index))) as (segment, db):
    if boundary in {"before_flush", "after_flush"}:
        native_sync = os.fsync
        def stop(fd):
            if boundary == "after_flush":
                native_sync(fd)
            os._exit(17)
        os.fsync = stop
    segment.persist(_received(1))
    if boundary == "before_seal":
        def stop_at_commit(sql):
            if sql.strip().upper() == "COMMIT":
                os._exit(17)
        db.set_trace_callback(stop_at_commit)
    if boundary in {"before_seal", "after_seal"}:
        segment.seal(1)
    os._exit(17)
"""
    outcome = subprocess.run(
        [sys.executable, "-c", child, str(paths[0]), str(paths[1]), boundary],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=15,
    )
    assert outcome.returncode == 17, outcome.stderr.decode(errors="replace")
    with _open(paths) as (segment, db):
        count = db.execute("SELECT count(*) FROM test_syslog_receipt").fetchone()[0]
        if boundary in {"before_flush", "after_flush"}:
            assert count == 0
            with pytest.raises(ValueError, match="unconfirmed Raw tail"):
                segment.seal(0)
            assert paths[0].read_bytes() == _received(1).capture.payload
        else:
            assert count == 1
            if boundary != "after_seal":
                with pytest.raises(ValueError, match="no confirmed"):
                    segment.replay_sealed()
                segment.seal(1)
            assert segment.replay_sealed()[0].received == _received(1)
            assert segment.persist(_received(1)).replayed


def test_corrupt_committed_bytes_are_never_returned_as_a_receipt(paths):
    with _open(paths) as (segment, _):
        segment.persist(_received(1))
        segment.seal(1)
    corrupted = b"x" * len(_received(1).capture.payload)
    paths[0].write_bytes(corrupted)
    with _open(paths) as (segment, _):
        with pytest.raises(ValueError, match="do not match"):
            segment.replay_sealed()
        with pytest.raises(ValueError, match="do not match"):
            segment.persist(_received(1))
    assert paths[0].read_bytes() == corrupted


@pytest.mark.parametrize(
    "case", ["ok", "unconfirmed-tail", "other-stream", "raw-mismatch", "extent", "witness", "schema", "sealed"],
)
def test_crash_verification_uses_only_committed_wal_copy(paths, tmp_path, case):
    from dataclasses import replace
    from netconsole.storage.v2_syslog_crash_verifier import _verify_crash_copy
    from netconsole.storage.v2_windows_capture_probe import WindowsTestCrashSnapshot

    raw_path, index_path = paths
    with _open(paths) as (segment, db):
        db.execute("PRAGMA wal_autocheckpoint=0")
        assert db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        received = _received(1)
        segment.persist(received)
        if case == "extent":
            db.execute("UPDATE test_syslog_receipt SET offset=1")
        if case == "witness":
            db.execute(
                "UPDATE test_syslog_receipt SET witness=?",
                ('{"attempt":true,"received_at":124,"selector":"syslog_udp_application"}',),
            )
        if case == "schema":
            db.execute("CREATE VIEW unexpected AS SELECT 1")
        if case == "sealed":
            segment.seal(1)
        db.commit()
        original = (
            raw_path.read_bytes(), index_path.read_bytes(),
            index_path.with_name(index_path.name + "-wal").read_bytes(),
        )
        assert original[2]
        raw = original[0]
        if case == "raw-mismatch":
            raw = b"!" + raw[1:]
        if case == "unconfirmed-tail":
            raw += b"unconfirmed"
        files = tuple(zip(("1.raw", "receipts.sqlite3", "receipts.sqlite3-wal"), (raw, *original[1:])))
        evidence = WindowsTestCrashSnapshot(
            volume=1, stream_id=b"\x01" * 16,
            file_ids=tuple((name, bytes([marker]) * 16) for marker, (name, _) in enumerate(files, 2)),
            files=files,
        )
        expected_stream = replace(STREAM, generation_id="00000000-0000-4000-8000-000000000009") if case == "other-stream" else STREAM
        errors = {
            "other-stream": "enrolled stream", "raw-mismatch": "Raw differs", "extent": "invalid TEST crash receipt extent",
            "witness": "invalid TEST crash receipt witness", "schema": "receipt schema",
        }
        if case in errors:
            with pytest.raises(ValueError, match=errors[case]):
                _verify_crash_copy(evidence, expected_stream, tmp_path)
        else:
            verified = _verify_crash_copy(evidence, expected_stream, tmp_path)
            assert (verified.confirmed_count, verified.confirmed_bytes) == (1, len(received.capture.payload))
            assert verified.unconfirmed_raw_bytes == (len(b"unconfirmed") if case == "unconfirmed-tail" else 0)
            assert verified.sealed_count == (1 if case == "sealed" else None)
        # Schema was checkpointed before persist; the main DB alone has no receipt.
        without_wal = tmp_path / "main-only-negative-control.sqlite3"
        without_wal.write_bytes(original[1])
        with closing(Database(without_wal).connect_readonly()) as main:
            assert main.execute("SELECT count(*) FROM test_syslog_receipt").fetchone()[0] == 0
        assert raw_path.read_bytes() == original[0] and index_path.read_bytes() == original[1]
        assert index_path.with_name(index_path.name + "-wal").read_bytes() == original[2]
        assert not list(tmp_path.glob("v2-crash-verify-*"))


def test_quick_ping_timed_bytes_are_not_syslog_and_need_paired_confirmation(paths):
    from netconsole.storage import v2_syslog_test_segment as storage

    stamp = "2026-12-20T14:00:00.007+08:00"
    received = Received(
        ObservationKey(STREAM, 1), "fping_combined_output_timed_v1", 1,
        Capture(b'{"resp":{"host":"127.0.0.1","seq":1,"rtt":1.2,"size":64}}\n',
                CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY),
        123_456,
    )
    raw, index = paths
    with _open(paths) as (syslog, db):
        with pytest.raises(ValueError, match="does not belong"):
            syslog.persist(received)
        assert db.execute("SELECT count(*) FROM test_syslog_receipt").fetchone()[0] == 0
    assert raw.read_bytes() == b""

    qp_index = index.with_name("quick-ping.db")
    with closing(Database(qp_index).connect()) as db:
        db.execute("PRAGMA journal_mode=WAL")
    with raw.open("r+b", buffering=0) as handle, closing(Database(qp_index).connect()) as db:
        db.row_factory = None
        db.execute("PRAGMA synchronous=FULL")
        quick_ping = storage.TestQuickPingReceiptSegment(handle, db, STREAM, role=TargetRole.PRIMARY)
        with pytest.raises(ValueError, match="parser inputs"):
            quick_ping.persist(received, stamp, True)
        assert raw.read_bytes() == b""
        with pytest.raises(ValueError, match="canonical host receive time"):
            quick_ping.persist(received, "2026-12-20T14:00:00.007", 200)
        assert raw.read_bytes() == b""
        receipt = quick_ping.persist(received, stamp, 200)
        assert receipt.raw.byte_length == len(received.capture.payload) and not receipt.replayed
        with pytest.raises(ValueError, match="immutable"):
            quick_ping.persist(received, stamp, 201)
        quick_ping.seal(1)

    with raw.open("r+b", buffering=0) as handle, closing(Database(qp_index).connect()) as db:
        db.row_factory = None
        db.execute("PRAGMA synchronous=FULL")
        with pytest.raises(ValueError, match="another stream"):
            TestSyslogReceiptSegment(handle, db, STREAM)
        with pytest.raises(ValueError, match="another stream"):
            storage.TestQuickPingReceiptSegment(handle, db, STREAM, role=TargetRole.BACKUP)
        quick_ping = storage.TestQuickPingReceiptSegment(handle, db, STREAM, role=TargetRole.PRIMARY)
        (entry,) = quick_ping.replay_sealed()
        assert entry.capture.received == received
        assert (entry.received_ts, entry.timeout_ms) == (stamp, 200)
        db.execute("UPDATE test_syslog_receipt SET witness=json_remove(witness, '$.timeout_ms')")
        db.commit()
        with pytest.raises(ValueError, match="parser inputs"):
            quick_ping.replay_sealed()
    assert raw.read_bytes() == received.capture.payload


@pytest.mark.parametrize("scenario", ("complete", "mixed", "bad-last", "unsealed", "wrong-alias", "wrong-generation"))
def test_closed_syslog_requires_entire_enrolled_receipt_batch(paths, scenario):
    from uuid import UUID, uuid5
    import sqlite3
    from netconsole.storage.v2_syslog_crash_verifier import _verify_index
    from netconsole.storage.v2_syslog_receipt_witness import WindowsTestSyslogScopeWitness
    from netconsole.storage.v2_windows_capture_probe import _connect_closed_receipt_index

    namespace = UUID(STREAM.site_id)
    run = "closed-test"
    session = uuid5(namespace, "netconsole.ground-syslog.session.v1:" + run)
    source = uuid5(namespace, '["netconsole.syslog.peer.application.v1","UDP","127.0.0.1",14001]')
    stream = StreamKey(str(namespace), str(source), str(session), STREAM.generation_id)
    payloads = (b"<30>first frame", b"<31>different last frame")
    with _open(paths, stream=stream) as (segment, db):
        for i, payload in enumerate(payloads, 1):
            scope = WindowsTestSyslogScopeWitness("demo", run, "UDP", "127.0.0.1", 14001, i, f"2026-12-20T05:06:0{i}.001+08:00")
            if i == 2 and scenario == "mixed":
                scope = None
            segment.persist(replace(_received(i, payload), key=ObservationKey(stream, i)), scope=scope)
        if scenario != "unsealed":
            segment.seal(2)
        if scenario == "bad-last":
            with db:
                db.execute("UPDATE test_syslog_receipt SET digest=? WHERE sequence=2", ("0" * 64,))

    raw, index = paths
    before = index.read_bytes(), raw.read_bytes()
    assert not index.with_name(index.name + "-wal").exists()
    with _connect_closed_receipt_index(index, syslog=True) as index_db:
        enrollment = ("other" if scenario == "wrong-alias" else "demo", run, ("127.0.0.1", 14001), 2)
        expected = stream if scenario != "wrong-generation" else replace(stream, generation_id=STREAM.session_id)
        if scenario in ("complete", "mixed"):
            report, witnesses = _verify_index(index_db, before[1], expected, enrollment=enrollment)
            assert report.confirmed_count == report.sealed_count == 2 and report.unconfirmed_raw_bytes == 0
            if scenario == "mixed":
                assert witnesses is None
            else:
                assert [entry.payload for entry in witnesses] == list(payloads)
                assert [entry.scope.receive_time for entry in witnesses] == [
                    "2026-12-20T05:06:01.001+08:00", "2026-12-20T05:06:02.001+08:00",
                ]
        else:
            with pytest.raises(ValueError):
                _verify_index(index_db, before[1], expected, enrollment=enrollment)
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            index_db.execute("PRAGMA query_only=OFF")
    assert (index.read_bytes(), raw.read_bytes()) == before
    assert not index.with_name(index.name + "-wal").exists()
