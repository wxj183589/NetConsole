import os
import tempfile
from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest

from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_collection_engine import Capture, Received
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.storage.v2_collection_file_raw import FileReceiptSink


def uid(i):
    return str(UUID(int=i))


def item(seq=1):
    stream = StreamKey(*(uid(n) for n in (1, 2, 3, 4)))
    return Received(ObservationKey(stream, seq), "ssh_response", 1,
                    Capture(b"exact\r\n", CaptureFormat.CLI_RESPONSE_TEXT, TargetRole.BACKUP), 171)


@pytest.fixture
def sink(monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    if os.name != "posix":
        pytest.skip("POSIX TEST raw store")
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c01-raw"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as work:
        root = Path(work).resolve()
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root / "active"))
        yield FileReceiptSink(root / "v2-capture", item().key.stream)


def test_exact_readback_repeat_and_independent_identical_content(sink):
    a = item()
    b = item(2)
    assert not sink.commit(a).replayed and not sink.commit(b).replayed
    reopened = FileReceiptSink(sink.root, a.key.stream)
    assert reopened.replay(a.key).received == a and reopened.replay(b.key).received == b
    assert reopened.commit(a).replayed
    assert reopened.replay(a.key).receipt.raw == reopened.replay(b.key).receipt.raw
    assert a.key != b.key


def test_conflict_missing_body_and_production_guard(sink, monkeypatch):
    a = item()
    sink.commit(a)
    with pytest.raises(ValueError, match="conflict"):
        sink.commit(replace(a, host_received_ns=172))
    raw, _ = sink._locations(a.key)
    raw.unlink()
    with pytest.raises(FileNotFoundError):
        sink.commit(a)
    assert not raw.exists()
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    with pytest.raises(ValueError, match="TEST"):
        sink.commit(item(2))


def test_body_without_receipt_cannot_be_replayed_but_identical_may_resume(sink, monkeypatch):
    import netconsole.storage.v2_collection_file_raw as m

    real = m._publish

    def fail_only_receipt(path, data):
        if path.suffix == ".json":
            raise OSError("fixture receipt write failed")
        real(path, data)

    a = item()
    with monkeypatch.context() as scoped:
        scoped.setattr(m, "_publish", fail_only_receipt)
        with pytest.raises(OSError):
            sink.commit(a)
    with pytest.raises(FileNotFoundError):
        sink.replay(a.key)
    assert not sink.commit(a).replayed
    assert sink.replay(a.key).received == a
