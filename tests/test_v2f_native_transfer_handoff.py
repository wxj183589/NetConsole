"""F02: actual COLLECT_ONLY worker -> private second TEST run, verify only."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import copyfileobj
from struct import Struct
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import CapturePorts, GroundV2Wiring
from netconsole.core.v2_collection_engine import Capture, CollectionEngine
from netconsole.core.v2_identity_contract import CaptureFormat, StreamKey, TargetRole
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_sealed_transfer import SealedTransferPin, verify_sealed_transfer
from test_v2d_ground_restart_generation import start, terminal
from test_v2d_ground_terminal_receipt import SITE, V2, pytestmark, uid  # noqa: F401
import test_v2d_ground_terminal_receipt as terminal_evidence

setup = terminal_evidence.setup


def test_product_native_transfer_in_independent_receiver(setup, monkeypatch):
    app, _, _, active, ledger = setup
    source_root = active.parent
    stream = StreamKey(*(uid(i) for i in (1, 2, 3, 4)))
    sink = FileReceiptSink(source_root / "v2-capture", stream)
    outbound = source_root / "v2-transfer" / "capture.zip"
    outbound.parent.mkdir(mode=0o700)
    # Equal bytes are still two observations; include bytes which must not be
    # normalized to decoded text, and an explicit, non-default address role.
    payload = b"synthetic\x00\xff\r\n"
    captured = []

    def acquire(selector, _timeout, _cancel):
        captured.append(selector)
        return Capture(payload, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.BACKUP)

    writer = GroundRunRegistry(ledger, active_data_root=active)
    try:
        wiring = GroundV2Wiring(
            SITE, V2, CollectionEngine(), runs=writer,
            capture=lambda: CapturePorts(stream, ("first", "repeat"), acquire, sink.commit,
                                         segment=sink, transfer_destination=outbound),
        )
        with TestClient(app(ground_v2_wiring=wiring)) as client:
            result = terminal(client, start(client))
            assert result["state"] == "COMPLETED"
            p = result["progress"]
            assert (p["received"], p["persisted"], p["parsed"], p["projected"]) == (2, 2, 0, 0)
            assert (p["raw_segment_state"], p["raw_transfer_state"]) == ("SEALED", "EXPORTED")
    finally:
        assert writer.close()
    assert captured == ["first", "repeat"]
    # Pin originates on the trusted sender before staging, never from incoming bytes.
    seal = sink.verify_seal()
    pin = SealedTransferPin(stream, seal.ordered_receipts_sha256, sha256(outbound.read_bytes()).hexdigest())
    assert verify_sealed_transfer(outbound, expected=pin).seal == seal
    source_receipts = [(sink.stream_root / f"{seq}.json").read_bytes() for seq in (1, 2)]
    assert source_receipts[0] != source_receipts[1]
    with TemporaryDirectory(dir=source_root.parent) as second:
        receiver = Path(second)
        inbox = receiver / "v2-transfer"
        inbox.mkdir(mode=0o700)
        received = inbox / "staged.zip"
        with outbound.open("rb") as src, received.open("xb") as dst:
            received.chmod(0o600)
            copyfileobj(src, dst, length=65536)
        assert not outbound.samefile(received)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(receiver / "active"))
        receiver.chmod(0o755)
        try:
            with pytest.raises(ValueError, match="owner-private"):
                verify_sealed_transfer(received, expected=pin)
        finally:
            receiver.chmod(0o700)
        report = verify_sealed_transfer(received, expected=pin)
        assert report.pin == pin and report.seal == seal and report.archive_byte_count == received.stat().st_size
        with ZipFile(received) as archive, archive.open("observations.bin") as frames:
            frame = Struct(">II")
            for original in source_receipts:
                receipt_bytes, payload_bytes = frame.unpack(frames.read(frame.size))
                assert frames.read(receipt_bytes) == original
                assert frames.read(payload_bytes) == payload
            assert not frames.read(1)
        with pytest.raises(ValueError, match="scope"):
            verify_sealed_transfer(received, expected=replace(pin, stream=replace(stream, site_id=uid(99))))
        with pytest.raises(ValueError, match="active TEST run"):
            verify_sealed_transfer(outbound, expected=pin)
        with received.open("r+b") as damaged:
            damaged.seek(-1, 2)
            damaged.write(b"\xff")
        with pytest.raises(ValueError, match="SHA-256"):
            verify_sealed_transfer(received, expected=pin)
        assert sha256(outbound.read_bytes()).hexdigest() == pin.archive_sha256
        assert list(receiver.iterdir()) == [inbox] and list(inbox.iterdir()) == [received]
