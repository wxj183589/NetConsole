"""Storage-only tests; native handle composition is in test_v2_windows_capture_probe."""

from contextlib import closing, contextmanager
from uuid import UUID

import pytest

from netconsole.core.database import Database
from netconsole.core.ping.fping_v5_models import TIMED_OUTPUT_SELECTOR
from netconsole.core.v2_collection_engine import Capture, Received
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.storage import v2_windows_quick_ping_test_storage as storage


_STREAM = StreamKey(*(str(UUID(int=num)) for num in range(1, 5)))
_SLOT = "a" * 64
_STAMP = "2026-12-21T02:10:00.000+08:00"
_PAYLOAD = b"synthetic output preserved as exact bytes\r\n"


@pytest.fixture
def slots(tmp_path, monkeypatch):
    for name, value in {
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_STORAGE_MODE": "isolated_test",
        "NETCONSOLE_COLLECTION_MODE": "disabled", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }.items():
        monkeypatch.setenv(name, value)
    raw_path, db_path = tmp_path / "1.raw", tmp_path / "receipts.sqlite3"
    raw_path.touch()
    stack = []

    def guard(root, slot):
        assert (root, slot) == (tmp_path, _SLOT)
        stack.append("guard")

    @contextmanager
    def raw(root, slot):
        assert (root, slot) == (tmp_path, _SLOT)
        stack.append("raw-open")
        with raw_path.open("r+b", buffering=0) as writer:
            yield writer
        stack.append("raw-closed")

    @contextmanager
    def receipt(root, slot):
        assert (root, slot) == (tmp_path, _SLOT)
        stack.append("index-open")
        with closing(Database(db_path).connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            yield db
        stack.append("index-closed")

    monkeypatch.setattr(storage, "require_windows_test_capture_scope", guard)
    monkeypatch.setattr(storage, "open_private_windows_test_raw", raw)
    monkeypatch.setattr(storage, "open_private_windows_test_receipt_index", receipt)
    return raw_path, db_path, stack


def _open(root):
    return storage.open_private_windows_test_quick_ping(root, _SLOT, _STREAM, role=TargetRole.BACKUP)


def _received():
    return Received(ObservationKey(_STREAM, 1), TIMED_OUTPUT_SELECTOR, 1,
                    Capture(_PAYLOAD, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.BACKUP), 1)


def test_fresh_slot_records_exact_timing_evidence_then_closes_both_handles(tmp_path, slots):
    raw, _, stack = slots
    item = _received()
    with _open(tmp_path) as receipts:
        proof = receipts.persist(item, _STAMP, 1200)
        assert proof.key == item.key and proof.raw.byte_length == len(_PAYLOAD)
        receipts.seal(1)
        (result,) = receipts.replay_sealed()
        assert result.capture.received == item
        assert (result.received_ts, result.timeout_ms) == (_STAMP, 1200)
    assert raw.read_bytes() == _PAYLOAD
    assert stack == ["guard", "raw-open", "index-open", "index-closed", "raw-closed"]


def test_unfinished_outcome_remains_unsealed_and_writer_cannot_adopt_index(tmp_path, slots):
    _, db_path, _ = slots
    with _open(tmp_path):
        pass
    with closing(Database(db_path).connect_readonly()) as db:
        assert tuple(db.execute("SELECT sealed_count FROM test_syslog_segment").fetchone()) == (None,)
    with pytest.raises(ValueError, match="receipt slot is not new"):
        with _open(tmp_path):
            pytest.fail("used slot was adopted")


def test_unconfirmed_raw_tail_rejects_before_touching_receipt_index(tmp_path, slots):
    raw_path, db_path, stack = slots
    raw_path.write_bytes(b"unconfirmed")
    with pytest.raises(ValueError, match="Raw slot is not new"):
        with _open(tmp_path):
            pytest.fail("unconfirmed Raw was adopted")
    assert raw_path.read_bytes() == b"unconfirmed"
    assert not db_path.exists()
    assert stack == ["guard", "raw-open"]


def test_desktop_gate_rejects_before_native_open(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop-development")
    def prohibited(*_args, **_kwargs):
        pytest.fail("desktop crossed native TEST admission")
    monkeypatch.setattr(storage, "open_private_windows_test_raw", prohibited)
    with pytest.raises(ValueError, match="isolated Windows TEST"):
        with _open(tmp_path):
            pytest.fail("unexpected native access")


def test_unknown_role_cannot_begin_native_admission(tmp_path, slots):
    _, _, stack = slots
    with pytest.raises(ValueError, match="explicit target role"):
        with storage.open_private_windows_test_quick_ping(
            tmp_path, _SLOT, _STREAM, role=TargetRole.UNKNOWN,
        ):
            pytest.fail("an unverified role was admitted")
    assert not stack
