"""A simulated native process in the real Quick Ping worker. No field or ICMP capture."""
from dataclasses import replace
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import pytest

from netconsole.application.rail_transit.v2_quick_ping_context import (
    replay_timed_quick_ping, sender_quick_ping_handoff, timed_quick_ping_output,
)
from netconsole.application.rail_transit.v2_quick_ping_transfer import QuickPingOriginPin
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.services.ground_unattended import quick_ping as qp
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_sealed_transfer import export_sealed_transfer
from test_v2_quick_ping_product import SITE, install_child
from test_v2_sealed_transfer import sink as sender_workspace  # noqa: F401

_RESPONSE = b'{"resp":{"host":"192.0.2.4","seq":0,"size":64,"rtt":0.0}}\r\n'
_TIMEOUT = b'{"timeout":{"host":"192.0.2.4","seq":21}}\n'


@pytest.mark.parametrize(("mode", "data", "expected"), [
    (CollectionMode.STANDARD, _RESPONSE, True), (CollectionMode.STANDARD, _TIMEOUT, True),
    (CollectionMode.COLLECT_ONLY, _RESPONSE, True),
    (CollectionMode.COLLECT_ONLY, b"diag:\xff\n", False),
    (CollectionMode.COLLECT_ONLY, b'{"report_schema":2,"sample":{"ok":false}}\n', False),
    (CollectionMode.COLLECT_ONLY, _RESPONSE.replace(b".4", b".5"), False),
    (CollectionMode.COLLECT_ONLY, _RESPONSE.replace(b'"seq":0', b'"seq":0,"seq":42'), False),
])
def test_original_capture_inputs_and_product_parser(sender_workspace, monkeypatch, mode, data, expected):  # noqa: F811
    root = sender_workspace.root
    sink = timed_quick_ping_output(site_alias="lab", site_uuid=SITE, capture_root=root, mode=mode)
    sent = []
    def commit(scope, observed, stamp, timeout):
        receipt = sink.persist_timed(scope, observed, stamp, timeout)
        sent.append((QuickPingOriginPin(receipt.key, receipt.raw, scope, observed.host_received_ns), stamp))
        return receipt

    with TemporaryDirectory(dir="/tmp") as private:
        processes = install_child(monkeypatch, Path(private), {"192.0.2.4": data})
        service = qp.QuickPingService(site_id="lab", output_root=Path(private),
                                      v2_output=replace(sink, persist_timed=commit))
        rid = service.start(targets=[qp.QuickPingTarget("192.0.2.4", mr_id="MR-X", address_role="BACKUP")],
                            config=qp.QuickPingConfig(timeout_ms=731))
        run = service.status(rid)
        run._thread.join(5)
        assert not run._thread.is_alive() and len(processes) == 1 and run.state == "FAILED"  # expected child EOF
        if mode is CollectionMode.COLLECT_ONLY:
            assert run.recent_samples == [] and not run.segment_paths
        else:
            assert len(run.recent_samples) == 1
    [(origin, stamp)] = sent
    sender = FileReceiptSink(root, origin.observation.stream)
    seal = sender.seal(first_sequence=1, confirmed_count=1)
    path = root.parent / "v2-transfer" / "one.zip"
    path.parent.mkdir(mode=0o700)
    pin = export_sealed_transfer(sender, path).pin
    handoff = sender_quick_ping_handoff(sender, origin.observation, origin.scope)
    assert handoff.origin == origin
    witness, witness_pin = handoff.witness, handoff.witness_sha256
    with TemporaryDirectory(dir=root.parent.parent) as private:
        runroot = Path(private)
        staged = runroot / "v2-transfer" / "one.zip"
        staged.parent.mkdir(mode=0o700)
        copyfile(path, staged)
        staged.chmod(0o600)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(runroot / "active"))
        opts = dict(site_alias="lab", site_uuid=SITE, archive_pin=pin, origin=origin, witness=witness,
                    expected_witness_sha256=witness_pin)
        for change in (dict(witness=b""), dict(witness=witness.replace(b'"timeout_ms":731', b'"timeout_ms":732')),
                       dict(site_alias="other"), dict(origin=replace(origin, host_received_ns=0))):
            with pytest.raises(ValueError):
                replay_timed_quick_ping(staged, **(opts | change))
        assert not (runroot / "v2-capture").exists()
        for _ in range(2):
            got = replay_timed_quick_ping(staged, **opts)
            assert got.origin == origin
            if expected:
                assert got.status == "PARSED_NATIVE_OUTPUT"
                assert got.sample.ts == stamp and got.sample.timeout_ms == 731
                assert got.sample.ok is (data == _RESPONSE)
                if mode is CollectionMode.STANDARD:
                    assert got.sample.as_dict() == run.recent_samples[0]["sample"]
            else:
                assert got.status == "RAW_ONLY_UNSUPPORTED" and got.sample is None
        receiver = FileReceiptSink(runroot / "v2-capture", origin.observation.stream)
        assert receiver.verify_seal() == seal
        assert receiver.inspect_receipt(origin.observation, max_bytes=len(data)).received.capture.payload == data
        assert not (runroot / "v2-shadow").exists()
    # Detect a still-valid JSON clock/timeout altered on the sender disk AFTER capture.
    marker = root.parent / "v2-quick-ping-witness" / (sender.stream_root.name + "-1.witness")
    marker.write_bytes(marker.read_bytes().replace(b'"timeout_ms":731', b'"timeout_ms":732'))
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root.parent / "active"))
    with pytest.raises(ValueError, match="damaged sender"):
        sender_quick_ping_handoff(sender, origin.observation, origin.scope)


def test_missing_witness_never_promotes_old_raw(sender_workspace, monkeypatch):  # noqa: F811
    from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingV2Output
    from test_v2_quick_ping_product import run_targets
    root = sender_workspace.root
    accepted = []
    def untimed(scope, item):
        sender = FileReceiptSink(root, item.key.stream)
        receipt = sender.commit(item)
        accepted.append((sender, receipt.key, scope))
        return receipt
    with TemporaryDirectory(dir="/tmp") as private:
        install_child(monkeypatch, Path(private), {"192.0.2.4": _RESPONSE})
        service = qp.QuickPingService(site_id="lab", output_root=Path(private),
                                      v2_output=QuickPingV2Output("lab", SITE, untimed))
        run = run_targets(service, [qp.QuickPingTarget("192.0.2.4", mr_id="MR-X")])
        assert run.stats.sent == 1
    [(sender, key, scope)] = accepted
    before = sender.seal(first_sequence=1, confirmed_count=1)
    with pytest.raises(ValueError, match="no native timed"):
        sender_quick_ping_handoff(sender, key, scope)
    assert sender.verify_seal() == before
    assert not (root.parent / "v2-quick-ping-witness").exists()


def test_witness_io_failure_keeps_raw_but_cannot_be_reported_replay_ready(sender_workspace, monkeypatch):  # noqa: F811
    from netconsole.application.rail_transit import v2_quick_ping_context as module
    root = sender_workspace.root
    accepted = []
    def fail(*_):
        raise OSError("simulated detached witness write failure")
    monkeypatch.setattr(module, "_one", fail)
    sink = timed_quick_ping_output(site_alias="lab", site_uuid=SITE, capture_root=root, mode=CollectionMode.STANDARD)
    def timed(scope, observed, stamp, timeout):
        accepted.append((scope, observed))
        return sink.persist_timed(scope, observed, stamp, timeout)
    with TemporaryDirectory(dir="/tmp") as private:
        install_child(monkeypatch, Path(private), {"192.0.2.4": _RESPONSE})
        service = qp.QuickPingService(site_id="lab", output_root=Path(private),
                                      v2_output=replace(sink, persist_timed=timed))
        from test_v2_quick_ping_product import run_targets
        run = run_targets(service, [qp.QuickPingTarget("192.0.2.4", mr_id="MR-X")])
        assert run.state == "FAILED" and run.stats.sent == 0 and run.target_runtime["192.0.2.4"]["raw_failed"]
    [(scope, observed)] = accepted
    sender = FileReceiptSink(root, observed.key.stream)
    assert sender.inspect_receipt(observed.key, max_bytes=len(_RESPONSE)).received == observed
    with pytest.raises(FileNotFoundError):
        sender_quick_ping_handoff(sender, observed.key, scope)
