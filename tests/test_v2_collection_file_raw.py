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
    task = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "c01-raw"
    task.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task) as work:
        root = Path(work).resolve()
        active = root.parent / f"{root.name}-active"
        active.mkdir()
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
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


def test_reparse_receipt_is_rejected_before_windows_follow(sink):
    first = item()
    sink.commit(first)
    raw, _ = sink._locations(first.key)
    target = sink.root.parent / "unrelated.raw"
    target.write_bytes(first.capture.payload)
    raw.unlink()
    raw.symlink_to(target)
    try:
        with pytest.raises(ValueError, match="unsafe"):
            sink.replay(first.key)
    finally:
        raw.unlink()
        target.unlink()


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


def test_recovery_scan_is_budgeted_and_resumes_pending_locator_without_payload(sink):
    from netconsole.core.v2_collection_engine import DispatchAdmission

    accepted = []
    for n in (13, 4, 22):
        sink.commit(item(n))
    calls = 0

    def submit(response, verified):
        nonlocal calls
        calls += 1
        if calls == 1:
            return DispatchAdmission.SATURATED
        assert verified.replayed and response.key == verified.key and response == item(response.key.sequence)
        accepted.append(response.key.sequence)
        return DispatchAdmission.ACCEPTED

    with sink.recovery_scan() as scan:
        pause = None
        for _ in range(18):
            page = scan.page(submit, limit=1)
            assert page.entries_examined <= 1 and not page.issues
            if page.disposition == "SATURATED":
                pause = page.pending_sequence
                assert pause in (4, 13, 22) and page.notifications == 0
                retry = scan.page(submit, limit=1)
                assert retry.entries_examined == 0 and retry.notifications == 1
                assert accepted == [pause]
            if page.disposition == "END_OF_DIRECTORY":
                break
        else:
            pytest.fail("bounded scan did not reach end of finite directory")
        assert pause is not None and sorted(accepted) == [4, 13, 22]
        assert scan.page(submit).disposition == "END_OF_DIRECTORY"
    with pytest.raises(RuntimeError):
        scan.page(submit)


def test_cold_scan_does_not_trust_or_delete_unconfirmed_or_corrupt_files(sink):
    from netconsole.core.v2_collection_engine import DispatchAdmission

    a, b = item(), item(2)
    sink.commit(a)
    sink.commit(b)
    raw1, _ = sink._locations(a.key)
    raw2, receipt2 = sink._locations(b.key)
    raw1.write_bytes(b"changed")
    receipt2.unlink()
    (sink.stream_root / "01.json").write_bytes(b"bad filename")
    with sink.recovery_scan() as scan:
        page = scan.page(lambda *_: pytest.fail("unverified evidence was dispatched"), limit=32)
    assert page.disposition == "END_OF_DIRECTORY" and page.notifications == 0
    assert {(issue.sequence, issue.reason) for issue in page.issues} == {
        (1, "UNVERIFIED_RECEIPT"), (2, "RAW_WITHOUT_RECEIPT"), (None, "UNKNOWN_ENTRY")}
    assert raw1.read_bytes() == b"changed" and raw2.read_bytes() == b.capture.payload

    # Crash/restart starts from disk again, not an in-memory sequence high-water.
    sink.commit(item(3))
    accepted = set()
    with FileReceiptSink(sink.root, a.key.stream).recovery_scan() as scan:
        def fresh(received, receipt):
            assert receipt.replayed
            accepted.add(received.key.sequence)
            return DispatchAdmission.ACCEPTED
        assert scan.page(fresh, limit=32).disposition == "END_OF_DIRECTORY"
    assert accepted == {3}


def test_scan_never_visits_another_stream_and_rechecks_guard_between_pages(sink, monkeypatch):
    from netconsole.core.v2_collection_engine import DispatchAdmission

    other_key = ObservationKey(replace(item().key.stream, session_id=uid(99)), 1)
    other = FileReceiptSink(sink.root, other_key.stream)
    other.commit(replace(item(), key=other_key))
    with sink.recovery_scan() as scan:
        page = scan.page(lambda *_: pytest.fail("another authority was dispatched"))
        assert page.disposition == "END_OF_DIRECTORY" and page.notifications == 0
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
        with pytest.raises(ValueError, match="TEST"):
            scan.page(lambda *_: DispatchAdmission.ACCEPTED)


def test_generation_seal_pins_numeric_order_and_keeps_replay_compatible(sink):
    from netconsole.core.v2_collection_engine import DispatchAdmission

    source = {"profile": "test_response", "role": "backup"}
    values = [item(n) for n in (12, 9, 11, 10)]
    sink.register_source_descriptor(source)
    for value in values:
        sink.commit(value)
    actual = sink.seal(first_sequence=9, confirmed_count=4)
    assert actual.stream == sink.stream and actual.first_sequence == 9 and actual.confirmed_count == 4
    assert actual.raw_byte_count == 4 * len(values[0].capture.payload)
    assert actual.source_descriptor_sha256 and len(actual.ordered_receipts_sha256) == 64
    reopened = FileReceiptSink(sink.root, sink.stream)
    assert reopened.verify_seal() == reopened.seal(first_sequence=9, confirmed_count=4) == actual
    assert reopened.commit(values[0]).replayed
    with pytest.raises(ValueError, match="sealed"):
        reopened.commit(item(13))
    with pytest.raises(ValueError, match="sealed"):
        reopened.register_source_descriptor(source)

    reached = set()
    def enqueue(received, receipt):
        assert receipt.replayed
        reached.add(received.key.sequence)
        return DispatchAdmission.ACCEPTED
    with reopened.recovery_scan() as scanner:
        page = scanner.page(enqueue, limit=32)
        assert not page.issues and page.disposition == "END_OF_DIRECTORY"
    assert reached == {9, 10, 11, 12}
    # Independent second store, same typed records arriving in another order.
    with tempfile.TemporaryDirectory(dir=sink.root.parent.parent) as other_run:
        second = FileReceiptSink(Path(other_run) / "v2-capture", sink.stream)
        second.register_source_descriptor(source)
        for value in reversed(values):
            second.commit(value)
        assert second.seal(first_sequence=9, confirmed_count=4) == actual


def test_generation_seal_rejects_unconfirmed_missing_and_unexpected_files(sink):
    first, second = item(), item(2)
    sink.commit(first)
    with pytest.raises(ValueError, match="missing"):
        sink.seal(first_sequence=1, confirmed_count=2)
    second_raw, _ = sink._locations(second.key)
    second_raw.write_bytes(second.capture.payload)
    with pytest.raises(ValueError, match="outside"):
        sink.seal(first_sequence=1, confirmed_count=1)
    with pytest.raises(ValueError, match="missing"):
        sink.seal(first_sequence=1, confirmed_count=2)
    assert second_raw.read_bytes() == second.capture.payload
    with pytest.raises(FileNotFoundError):
        sink.verify_seal()
    assert not sink.commit(second).replayed
    assert sink.seal(first_sequence=1, confirmed_count=2).confirmed_count == 2


def test_generation_seal_rejects_scope_and_evidence_tamper_even_when_receipt_self_consistent(sink):
    from netconsole.core.v2_identity_contract import RawObject
    from netconsole.storage.v2_collection_file_raw import _wire

    old = item()
    sink.commit(old)
    sink.seal(first_sequence=1, confirmed_count=1)
    new_key = replace(old.key, stream=replace(old.key.stream, generation_id=uid(99)))
    another_generation = FileReceiptSink(sink.root, new_key.stream)
    with pytest.raises(FileNotFoundError):
        another_generation.verify_seal()
    assert not another_generation.commit(replace(old, key=new_key)).replayed

    # Change both the record and receipt to a coherent representation. It is
    # individually re-readable, but no longer matches the trusted local seal.
    forged = replace(old, capture=replace(old.capture, payload=b"different"))
    raw, receipt = sink._locations(old.key)
    raw.write_bytes(forged.capture.payload)
    receipt.write_bytes(_wire(sink._metadata(forged, RawObject.from_bytes(sink.stream.site_id, raw.read_bytes()))))
    assert sink.replay(old.key).received == forged
    with pytest.raises(ValueError, match="evidence mismatch"):
        sink.verify_seal()
    with pytest.raises(ValueError, match="seal conflict"):
        sink.seal(first_sequence=1, confirmed_count=1)
    with pytest.raises(ValueError, match="sealed"):
        sink.commit(item(2))


@pytest.mark.parametrize("writer_starts_first", [True, False])
def test_generation_seal_serializes_with_late_writer(sink, monkeypatch, writer_starts_first):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from netconsole.storage import v2_collection_file_raw as raw_store
    from netconsole.storage import v2_generation_seal as sealing

    first, late = item(), item(2)
    sink.commit(first)
    entered, go = Event(), Event()
    if writer_starts_first:
        publish = raw_store._publish
        def blocked(path, data):
            if path.name == "2.raw":
                entered.set()
                assert go.wait(2), "late writer not released"
            publish(path, data)
        monkeypatch.setattr(raw_store, "_publish", blocked)
    else:
        publish = sealing.atomic_write_bytes
        def blocked(path, data):
            entered.set()
            assert go.wait(2), "sealer not released"
            publish(path, data)
        monkeypatch.setattr(sealing, "atomic_write_bytes", blocked)

    def close():
        return sink.seal(first_sequence=1, confirmed_count=1)
    def write():
        return sink.commit(late)

    with ThreadPoolExecutor(max_workers=2) as pool:
        fast = pool.submit(write if writer_starts_first else close)
        assert entered.wait(2), "first operation did not reach its write while holding lock"
        slow = pool.submit(close if writer_starts_first else write)
        go.set()
        fast.result(timeout=2)
        with pytest.raises(ValueError, match="outside" if writer_starts_first else "sealed"):
            slow.result(timeout=2)
    if writer_starts_first:
        assert sink.replay(late.key).received == late
        assert sink.seal(first_sequence=1, confirmed_count=2).confirmed_count == 2
    else:
        assert sink.verify_seal().confirmed_count == 1
        assert not any(path.exists() for path in sink._locations(late.key))


def test_generation_marker_fsync_failure_then_safe_reconfirmation(sink, monkeypatch):
    from netconsole.storage import v2_generation_seal as sealing

    sink.commit(item())
    def fail(_path):
        raise OSError("directory fsync fault after publishing marker")
    with monkeypatch.context() as fault:
        fault.setattr(sealing, "_fsync", fail)
        with pytest.raises(OSError, match="fsync"):
            sink.seal(first_sequence=1, confirmed_count=1)
    with pytest.raises(ValueError, match="sealed"):
        sink.commit(item(2))
    assert sink.verify_seal() == sink.seal(first_sequence=1, confirmed_count=1)


def test_seal_empty_and_fail_closed_limits(sink, monkeypatch):
    from netconsole.core.v2_identity_contract import MAX_SAFE_INTEGER
    from netconsole.storage import v2_generation_seal as sealing

    for first, count in [(1, -1), (True, 0), (0, 0), (MAX_SAFE_INTEGER, 2), (1, sealing.MAX_SEALED_RECEIPTS + 1)]:
        with pytest.raises(ValueError, match="seal|range"):
            sink.seal(first_sequence=first, confirmed_count=count)
    local = sink.seal(first_sequence=1, confirmed_count=0)
    assert local.raw_byte_count == 0 and local.confirmed_count == 0
    with pytest.raises(ValueError, match="sealed"):
        sink.commit(item())
    another_key = replace(item().key, stream=replace(sink.stream, generation_id=uid(99)))
    other = FileReceiptSink(sink.root, another_key.stream)
    other.commit(replace(item(), key=another_key))
    monkeypatch.setattr(sealing, "MAX_SEALED_RAW_BYTES", 1)
    with pytest.raises(ValueError, match="oversized"):
        other.seal(first_sequence=1, confirmed_count=1)
    with pytest.raises(FileNotFoundError):
        other.verify_seal()
