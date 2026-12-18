"""F04: one actual Quick Ping product output -> private receiver Raw. No replay, devices or database."""

from dataclasses import replace
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest

from netconsole.application.rail_transit.v2_quick_ping_transfer import QuickPingOriginPin, adopt_quick_ping_output
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.core.v2_identity_contract import CaptureFormat, RawObject, TargetRole
from netconsole.services.ground_unattended import quick_ping as qp
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingV2Output
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_sealed_transfer import export_sealed_transfer, verify_sealed_transfer
from test_v2_quick_ping_product import SITE, install_child, run_targets
from test_v2_sealed_transfer import sink as sender_workspace  # noqa: F401


@pytest.mark.parametrize(("role", "data"), [
    ("PRIMARY", b'{"resp":{"host":"192.0.2.4","seq":0,"rtt":0.0,"size":64}}\r\n'),
    ("BACKUP", b"diagnostic:\xff"),
])
def test_private_adoption_after_actual_product_capture(sender_workspace, monkeypatch, role, data):  # noqa: F811
    sender_root = sender_workspace.root
    out = sender_root.parent / "v2-transfer" / "one.zip"
    out.parent.mkdir(mode=0o700)
    captured = []

    def durable(scope, observed):
        receipt = FileReceiptSink(sender_root, observed.key.stream).commit(observed)
        captured.append((scope, observed, receipt))
        return receipt

    with TemporaryDirectory(dir="/tmp") as private:
        output = Path(private)
        procs = install_child(monkeypatch, output, {"192.0.2.4": data})
        service = qp.QuickPingService(site_id="lab", output_root=output,
                                      v2_output=QuickPingV2Output("lab", SITE, durable, CollectionMode.COLLECT_ONLY))
        run = run_targets(service, [qp.QuickPingTarget("192.0.2.4", mr_id="test-mr", address_role=role)])
        assert len(procs) == 1 and run.state == "FAILED"  # simulated unexpected child EOF, not successful completion
        assert len(captured) == 1 and run.stats.sent == 0 and not run.segment_paths
    [(scope, item, receipt)] = captured
    origin = QuickPingOriginPin(receipt.key, receipt.raw, scope, item.host_received_ns)
    assert item.key.stream.source_id == {
        "PRIMARY": "2fa4146c-3ed4-5886-ae99-56d6f9d66f41",
        "BACKUP": "33b54f82-52d4-558e-8c31-f62203cedbd8",
    }[role]  # v1 producer ABI for the two exact synthetic source descriptors
    sender = FileReceiptSink(sender_root, item.key.stream)
    seal = sender.seal(first_sequence=1, confirmed_count=1)
    pin = export_sealed_transfer(sender, out).pin
    original = (sender.stream_root / "1.json").read_bytes()

    # A caller may independently pin even this alternate archive, but historical JSON,
    # frame or wrong selector/role may never be imported as native process output.
    alternates = []
    for fmt, altrole, selector in (
        (CaptureFormat.HISTORICAL_JSON, item.capture.role, item.selector),
        (CaptureFormat.CAPTURED_FRAME, item.capture.role, item.selector),
        (item.capture.format, TargetRole.UNKNOWN, item.selector),
        (item.capture.format, item.capture.role, "other_selector"),
    ):
        stream = replace(item.key.stream, generation_id=str(uuid4()))
        other = FileReceiptSink(sender_root, stream)
        changed = replace(item, key=replace(item.key, stream=stream), selector=selector,
                          capture=replace(item.capture, format=fmt, role=altrole))
        other.commit(changed)
        other.seal(first_sequence=1, confirmed_count=1)
        archive = out.with_name(str(len(alternates)) + ".zip")
        alternates.append((archive, export_sealed_transfer(other, archive).pin, replace(origin, observation=changed.key)))

    with TemporaryDirectory(dir=sender_root.parent.parent) as private:
        receiver = Path(private)
        staged = receiver / "v2-transfer" / "one.zip"
        staged.parent.mkdir(mode=0o700)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "active"))
        config = dict(site_alias="lab", site_uuid=SITE, archive_pin=pin, origin=origin)

        def stage(path):
            copyfile(path, staged)
            staged.chmod(0o600)

        for path, altreport, altpin in alternates:
            stage(path)
            with pytest.raises(ValueError, match="typed receipt"):
                adopt_quick_ping_output(staged, **(config | dict(archive_pin=altreport, origin=altpin)))
        stage(out)
        with monkeypatch.context() as switched:
            switched.setenv("NETCONSOLE_DATA_ROOT", str(sender_root.parent / "active"))
            with pytest.raises(ValueError, match="active TEST run"):
                adopt_quick_ping_output(staged, **config)
        for patch in (dict(mr_id=""), dict(mr_id="other"), dict(address_role="BACKUP" if role == "PRIMARY" else "PRIMARY"),
                      dict(target_ip="192.0.2.5"), dict(run_id="quick-ping-" + uuid4().hex)):
            with pytest.raises(ValueError, match="pin mismatch"):
                replace(origin, scope=replace(scope, **patch))
        for patch in (dict(site_alias="other"), dict(site_uuid=str(uuid4())),
                      dict(archive_pin=replace(pin, archive_sha256="0" * 64)),
                      dict(origin=replace(origin, raw=replace(origin.raw, sha256="0" * 64))),
                      dict(origin=replace(origin, host_received_ns=origin.host_received_ns + 1))):
            with pytest.raises(ValueError):
                adopt_quick_ping_output(staged, **(config | patch))
        assert not (receiver / "v2-capture").exists()
        for _ in range(2):
            got = adopt_quick_ping_output(staged, **config)
            assert got.key == origin.observation and got.raw == RawObject.from_bytes(SITE, data)
        disk = FileReceiptSink(receiver / "v2-capture", origin.observation.stream)
        assert disk.verify_seal() == seal and disk.replay(receipt.key).received == item
        assert (disk.stream_root / "1.raw").read_bytes() == data
        assert (disk.stream_root / "1.json").read_bytes() == original
        assert verify_sealed_transfer(staged, expected=pin).seal == seal
        assert not (receiver / "v2-shadow").exists()
