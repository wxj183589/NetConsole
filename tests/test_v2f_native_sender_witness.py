"""Capture-side issuance, independent from C14 receiver bytes (synthetic only)."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from netconsole.application.rail_transit import v2_native_sender_handoff as handoff
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.services.ground_unattended.syslog_v2 import SyslogCaptureScope, SyslogWitnessUnavailable
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_sealed_transfer import export_sealed_transfer, verify_sealed_transfer
from test_v2_quick_ping_product import SITE
from test_v2_sealed_transfer import sink as sender_workspace  # noqa: F401

_TIME = "2026-12-18T08:00:00.123+08:00"
_CLOCK = 1780000000000000042
_BYTES = b"<34>1 - - - - - - test only\r\n\x00"


@pytest.fixture
def source(sender_workspace, monkeypatch):  # noqa: F811
    root = sender_workspace.root
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    out = root.parent / "v2-transfer"
    out.mkdir(mode=0o700)
    with TemporaryDirectory(dir="/tmp") as work:
        output = handoff.witnessed_syslog_capture(site_alias=DEFAULT_SITE, site_uuid=SITE, capture_root=root)
        capture = output.bind(DEFAULT_SITE, "demo-source", Path(work), "127.0.0.1")
        yield root, out, capture


@pytest.mark.parametrize("transport", ["TCP", "UDP"])
def test_sender_material_keeps_exact_scope_and_does_not_rewrite(source, monkeypatch, transport):
    root, out, capture = source
    scope = SyslogCaptureScope(DEFAULT_SITE, "demo-source", transport, "192.0.2.5", 12345, 19, _TIME)
    receipt = capture.commit(scope, 7, _BYTES, _CLOCK)
    same = capture.commit(scope, 7, _BYTES, _CLOCK)
    assert same.replayed
    with pytest.raises(SyslogWitnessUnavailable, match="Raw retained"):
        capture.commit(replace(scope, peer_receive_sequence=20), 7, _BYTES, _CLOCK)
    sink = FileReceiptSink(root, receipt.key.stream)
    seal = sink.seal(first_sequence=7, confirmed_count=1)
    folder = root.parent / "v2-syslog-witness"
    first = {p.name: sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
    result = handoff.export_witnessed_syslog(sink, receipt.key, out / "trusted.zip")
    assert result.origin.scope == scope and result.origin.host_received_ns == _CLOCK
    assert result.origin.expected_sha256 == sha256(_BYTES).hexdigest()
    assert result.origin.expected_length == len(_BYTES)
    assert result.origin.observation.sequence == 7 and result.origin.observation.stream.source_id != sink.stream.site_id
    assert len(result.witness_sha256) == 64
    assert verify_sealed_transfer(out / "trusted.zip", expected=result.archive_pin).seal == seal
    assert first == {p.name: sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
    with pytest.raises(FileExistsError):
        handoff.export_witnessed_syslog(sink, receipt.key, out / "trusted.zip")
    with monkeypatch.context() as env:
        env.setenv("NETCONSOLE_DATA_ROOT", str(root.parent.parent / "another-run" / "active"))
        with pytest.raises(ValueError, match="active isolated run"):
            handoff.export_witnessed_syslog(sink, receipt.key, out / "wrong-run.zip")
    assert not (out / "wrong-run.zip").exists()


def test_raw_after_witness_write_failure_never_gains_invented_context(source, monkeypatch):
    root, out, capture = source
    scope = SyslogCaptureScope(DEFAULT_SITE, "demo-source", "TCP", "192.0.2.5", 12345, 19, _TIME)
    with monkeypatch.context() as fault:
        tracked = []
        def fail(*args):
            tracked.append(args[0])
            raise OSError("simulated context outage")
        fault.setattr(handoff, "_one", fail)
        with pytest.raises(SyslogWitnessUnavailable, match="Raw retained"):
            capture.commit(scope, 7, _BYTES, _CLOCK)
    (absent,) = tracked
    assert not absent.exists()
    # The original C06 callback cannot attach a later clock/ordinal to a prior Raw.
    for old_or_new in (scope, replace(scope, receive_time="2026-12-18T08:00:01.123+08:00"),):
        with pytest.raises(SyslogWitnessUnavailable, match="Raw retained"):
            capture.commit(old_or_new, 7, _BYTES, _CLOCK)
    assert not absent.exists()
    # Recover the raw identity from its committed receipt only, for forensic reading.
    (canonical_receipt,) = tuple(root.glob("*/7.json"))
    stream_dir = canonical_receipt.parent
    plain = (stream_dir / "7.raw").read_bytes()
    assert plain == _BYTES
    from netconsole.core.v2_identity_contract import ObservationKey, StreamKey
    import json
    key = ObservationKey(StreamKey(**json.loads((stream_dir / "7.json").read_bytes())["stream"]), 7)
    sink = FileReceiptSink(root, key.stream)
    assert sink.inspect_receipt(key, max_bytes=len(plain)).received.host_received_ns == _CLOCK
    sink.seal(first_sequence=7, confirmed_count=1)
    # A structurally valid native archive cannot stand in for the missing witness.
    export_sealed_transfer(sink, out / "raw-only.zip")
    with pytest.raises(FileNotFoundError):
        handoff.export_witnessed_syslog(sink, key, out / "witnessed.zip")
    assert (out / "raw-only.zip").exists() and not (out / "witnessed.zip").exists()


def test_tampered_witness_and_changed_expected_seal_are_rejected_before_publication(source):
    root, out, capture = source
    scope = SyslogCaptureScope(DEFAULT_SITE, "demo-source", "TCP", "192.0.2.5", 12345, 19, _TIME)
    receipt = capture.commit(scope, 7, _BYTES, _CLOCK)
    sink = FileReceiptSink(root, receipt.key.stream)
    seal = sink.seal(first_sequence=7, confirmed_count=1)
    with pytest.raises(ValueError, match="inspected sender seal"):
        export_sealed_transfer(sink, out / "wrong-seal.zip", expected_seal=replace(seal, first_sequence=8))
    assert not (out / "wrong-seal.zip").exists()
    marker = next((root.parent / "v2-syslog-witness").iterdir())
    marker.write_bytes(marker.read_bytes().replace(b'"peer_receive_sequence":19', b'"peer_receive_sequence":20'))
    with pytest.raises(ValueError, match="unverified sender"):
        handoff.export_witnessed_syslog(sink, receipt.key, out / "tampered.zip")
    assert not (out / "tampered.zip").exists()


def test_quick_ping_raw_only_last_record_blocks_witnessed_batch_export(source, monkeypatch):
    from netconsole.application.rail_transit import v2_quick_ping_context as ping
    from netconsole.core.v2_collection_engine import CollectionMode
    from netconsole.services.ground_unattended import quick_ping as qp
    from test_v2_quick_ping_product import install_child, run_targets

    root, out, _ = source
    capture = ping.timed_quick_ping_output(site_alias="lab", site_uuid=SITE, capture_root=root,
                                          mode=CollectionMode.COLLECT_ONLY)
    calls = []
    def save(*observed):
        calls.append(observed)
        return capture.persist_timed(*observed)
    original = ping._one

    def drop_last(path, *args):
        if path.name.endswith("-2.witness"):
            raise OSError("injected late witness outage")
        return original(path, *args)

    with TemporaryDirectory(dir="/tmp") as work, monkeypatch.context() as fault:
        fault.setattr(ping, "_one", drop_last)
        workdir = Path(work)
        install_child(fault, workdir, {"192.0.2.4": b"line1\nline2\n"})
        service = qp.QuickPingService(site_id="lab", output_root=workdir, v2_output=replace(capture, persist_timed=save))
        run = run_targets(service, [qp.QuickPingTarget("192.0.2.4", mr_id="sample")])
        assert run.state == "FAILED" and not run.recent_samples
    assert len(calls) == 2
    scope, second, stamp, timeout = calls[-1]
    sender = FileReceiptSink(root, second.key.stream)
    assert sender.inspect_receipt(second.key, max_bytes=64).received == second
    with pytest.raises(FileNotFoundError):
        capture.persist_timed(scope, second, stamp, timeout + 1)
    sender.seal(first_sequence=1, confirmed_count=2)
    with pytest.raises(FileNotFoundError):
        handoff.export_witnessed_quick_ping_batch(sender, scope, out / "incomplete.zip")
    assert not (out / "incomplete.zip").exists()


def test_runtime_retains_raw_without_calling_missing_witness_a_raw_failure(source, monkeypatch):
    import test_v2_syslog_product as c06

    root, out, _ = source
    def fail(*_):
        raise OSError("injected original scope failure")
    monkeypatch.setattr(handoff, "_one", fail)
    c06.install_fake_transports(monkeypatch, [_BYTES])
    native = handoff.witnessed_syslog_capture(site_alias=DEFAULT_SITE, site_uuid=SITE, capture_root=root)
    receiver = c06.runtime.SyslogUdpReceiver(repository=object(), site_id=DEFAULT_SITE, v2_capture=native)
    with TemporaryDirectory(dir="/tmp") as work:
        c06.start_receiver(receiver, Path(work))
        try:
            c06.wait_for(lambda: receiver.health_snapshot()["v2_capture_witness_failed"] == 1)
            status = receiver.health_snapshot()
        finally:
            stop = receiver.stop()
    assert status["v2_raw_failed"] == status["udp_dropped_count"] == 0
    assert status["v2_raw_persisted"] == status["raw_records_written"] == 1
    assert status["v2_raw_persisted_bytes"] == len(_BYTES)
    assert stop["success"] and not stop["data_complete"] and stop["v2_capture_witness_failed"] == 1
    (raw,) = tuple(root.glob("*/1.raw"))
    assert raw.read_bytes() == _BYTES and not tuple(out.iterdir())


def test_receipt_identity_not_content_distinguishes_independent_capture(source):
    root, out, capture = source
    scope = SyslogCaptureScope(DEFAULT_SITE, "demo-source", "TCP", "192.0.2.5", 12345, 19, _TIME)
    first = capture.commit(scope, 7, _BYTES, _CLOCK)
    duplicate = capture.commit(scope, 7, _BYTES, _CLOCK)
    second = capture.commit(replace(scope, peer_receive_sequence=20), 8, _BYTES, _CLOCK)
    assert duplicate.replayed and duplicate.key == first.key
    assert not second.replayed and second.key != first.key and second.raw == first.raw
    assert second.key.stream == first.key.stream
    sink = FileReceiptSink(root, first.key.stream)
    witness_root = root.parent / "v2-syslog-witness"
    before = {p.name: p.read_bytes() for p in witness_root.iterdir()}
    assert len(before) == 2 and len(set(before.values())) == 2
    with pytest.raises(ValueError, match="confirmed response conflict"):
        capture.commit(scope, 7, b"different", _CLOCK)
    assert before == {p.name: p.read_bytes() for p in witness_root.iterdir()}
    sink.seal(first_sequence=7, confirmed_count=2)
    with pytest.raises(ValueError, match="exactly one"):
        handoff.export_witnessed_syslog(sink, first.key, out / "cannot-ignore-tail.zip")
    assert not (out / "cannot-ignore-tail.zip").exists()
