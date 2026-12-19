"""Cross-platform confirmation ordering, not the Windows product collector."""
from contextlib import closing, contextmanager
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
def _open(paths, *, synchronous="FULL"):
    raw, index = paths
    assert raw.is_file() and index.is_file()
    with raw.open("r+b", buffering=0) as handle, closing(Database(index).connect()) as db:
        db.row_factory = None
        db.execute(f"PRAGMA synchronous={synchronous}")
        yield TestSyslogReceiptSegment(handle, db, STREAM), db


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
