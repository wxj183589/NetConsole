"""F03: sender C06 app bytes -> separate receiver Raw -> product OFFLINE_REPLAY and History."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import GroundV2Wiring
from netconsole.application.rail_transit.v2_syslog_transfer import adopt_syslog_transfer
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import DEFAULT_SITE
from netconsole.repositories.v2_shadow import Shadow
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_sealed_transfer import export_sealed_transfer
import test_v2c_syslog_history_replay as c06

capture = c06.capture


def test_one_syslog_transfer_replayed_by_receiver_product(capture, monkeypatch):
    payload = b"<34>1 - - - - - - f03 offline event\r\n\x00"
    sender, _, origin = capture(payload, site_alias=DEFAULT_SITE)
    source_root = sender.root.parent
    source_seal = sender.seal(first_sequence=1, confirmed_count=1)
    out = source_root / "v2-transfer" / "one.zip"
    out.parent.mkdir(mode=0o700)
    archive_pin = export_sealed_transfer(sender, out).pin
    original_receipt = (sender.stream_root / "1.json").read_bytes()
    with TemporaryDirectory(dir=source_root.parent) as work:
        run = Path(work)
        staged = run / "v2-transfer" / "one.zip"
        staged.parent.mkdir(mode=0o700)
        copyfile(out, staged)
        staged.chmod(0o600)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(run / "active"))
        monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
        monkeypatch.setenv("NETCONSOLE_V2_REPOSITORY_ROOT", str(run / "v2-shadow"))
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", sender.stream.site_id)
        for key in ("NETCONSOLE_ACTIVE_SITE_ID", "NETCONSOLE_SITE_DATA_MODE", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
            monkeypatch.delenv(key, raising=False)
        shadow = Shadow(run / "v2-shadow", sender.stream.site_id)
        shadow.create()
        config = dict(site_alias=DEFAULT_SITE, archive_pin=archive_pin, origin=origin, shadow=shadow)
        for bad in (
            dict(site_alias="other"),
            dict(shadow=Shadow(run / "v2-shadow", "00000000-0000-0000-0000-000000000001")),
            dict(archive_pin=replace(archive_pin, archive_sha256="0" * 64)),
            dict(archive_pin=replace(archive_pin, ordered_receipts_sha256="0" * 64)),
            dict(origin=replace(origin, expected_sha256="0" * 64)),
            dict(origin=replace(origin, host_received_ns=origin.host_received_ns + 1)),
        ):
            with pytest.raises(ValueError):
                adopt_syslog_transfer(staged, **(config | bad))
            assert not (run / "v2-capture").exists() and shadow.locate(origin.observation) is None
        # A receipt write outage may leave a known, identical raw half. Resume
        # without publishing anything to Catalog/History before the pair is complete.
        import netconsole.storage.v2_single_transfer_adoption as adoption
        publish = adoption._one

        def outage(path, *args):
            if path.suffix == ".json":
                raise OSError("receipt storage offline")
            return publish(path, *args)

        with monkeypatch.context() as patch:
            patch.setattr(adoption, "_one", outage)
            with pytest.raises(OSError, match="receipt storage offline"):
                adopt_syslog_transfer(staged, **config)
        receiver = FileReceiptSink(run / "v2-capture", origin.observation.stream)
        assert (receiver.stream_root / "1.raw").read_bytes() == payload
        assert not (receiver.stream_root / "1.json").exists() and shadow.locate(origin.observation) is None
        base = "/api/rail-transit/ground-unattended"
        for projected in (1, 0):
            wiring = GroundV2Wiring.for_received_syslog(staged=staged, **config)
            target = wiring.syslog_replay
            assert target is not None and wiring.ports(DEFAULT_SITE).collect_only is None
            with monkeypatch.context() as switched:
                switched.setenv("NETCONSOLE_DATA_ROOT", str(source_root / "active"))
                with pytest.raises(ValueError, match="another active receiver run"):
                    target.run()
            if projected:
                assert shadow.locate(origin.observation) is None
            app = create_app(RuntimeMode.TEST, paths=PathResolver(data_root=run / "active"), ground_v2_wiring=wiring)
            with TestClient(app) as client:
                action = client.post(base + "/start", json={"mode": "OFFLINE_REPLAY", "expected_site_id": DEFAULT_SITE})
                assert action.status_code == 202 and action.json()["state"] == "COMPLETED", action.text
                assert action.json()["progress"]["projected"] == projected
                history = client.get(base + "/history", params={
                    "projection": "v2_syslog", "data_type": "syslog_parsed", "expected_site_id": DEFAULT_SITE,
                })
                assert history.status_code == 200 and history.json()["total"] == 1, history.text
                [row] = history.json()["items"]
                assert row["summary"] == "f03 offline event"
                assert row["details"]["raw_sha256"] == origin.expected_sha256
                assert row["details"]["capture_receive_time"] == origin.scope.receive_time
        receiver = FileReceiptSink(run / "v2-capture", origin.observation.stream)
        assert receiver.verify_seal() == source_seal
        assert (receiver.stream_root / "1.json").read_bytes() == original_receipt
        assert receiver.replay(origin.observation).received.capture.payload == payload
        assert sha256(staged.read_bytes()).hexdigest() == sha256(out.read_bytes()).hexdigest() == archive_pin.archive_sha256
        # Once sealed, a missing or changed pair must never be silently repaired on re-adoption.
        (receiver.stream_root / "1.raw").write_bytes(b"altered")
        with pytest.raises(ValueError):
            adopt_syslog_transfer(staged, **config)
        assert (receiver.stream_root / "1.raw").read_bytes() == b"altered"


@pytest.mark.parametrize("unsupported", ["multiple", "descriptor", "limit"])
def test_full_archive_is_not_implicitly_adopted_as_one_payload(capture, monkeypatch, unsupported):
    sender, _, origin = capture(b"<13>fixture", site_alias=DEFAULT_SITE)
    if unsupported == "multiple":
        capture(b"<13>fixture", site_alias=DEFAULT_SITE, ordinal=2)
    if unsupported == "descriptor":
        sender.register_source_descriptor({"purpose": "not in singleton receiver profile"})
    sender.seal(first_sequence=1, confirmed_count=2 if unsupported == "multiple" else 1)
    outbound = sender.root.parent / "v2-transfer" / "capture.zip"
    outbound.parent.mkdir(mode=0o700)
    pin = export_sealed_transfer(sender, outbound).pin
    with TemporaryDirectory(dir=sender.root.parent.parent) as work:
        run = Path(work)
        staged = run / "v2-transfer" / "capture.zip"
        staged.parent.mkdir(mode=0o700)
        copyfile(outbound, staged)
        staged.chmod(0o600)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(run / "active"))
        shadow = Shadow(run / "v2-shadow", sender.stream.site_id)
        if unsupported == "limit":
            origin = replace(origin, expected_length=origin.expected_length - 1)
        with pytest.raises(ValueError, match="one descriptor-free observation"):
            adopt_syslog_transfer(staged, site_alias=DEFAULT_SITE, archive_pin=pin, origin=origin, shadow=shadow)
        assert list(run.iterdir()) == [staged.parent]
