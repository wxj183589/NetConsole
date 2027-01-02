"""Isolated tests of the real Syslog sealed-segment writer; no listener or device."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
import json
import os
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_raw_pair as pair
from netconsole.application.rail_transit import v2_persistent_syslog_segment as segment
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogEnvelope,
    IntegerSyslogRawAdmission,
    IntegerSyslogTransport,
    UDP_MAX_PAYLOAD,
)
from netconsole.storage.v2_windows_capture_probe import _Win32

_VOLUME = 9


class SegDriver:
    def __init__(self, ids):
        self.ids = ids
        self.opened = {}
        self.events = []
        self.failure = None

    def open_checked(self, path, stack, *, directory, read_control, raw_writer, snapshot_reader):
        assert read_control and snapshot_reader == (not directory and not raw_writer)
        assert path.is_dir() if directory else path.is_file()
        assert path not in self.opened
        self.opened[path] = raw_writer
        stack.callback(self.opened.pop, path)
        self.events.append(("pin", path))
        return path, SimpleNamespace(volume=_VOLUME, file_id=self.ids[path])

    def snapshot_length(self, handle, limit):
        assert handle in self.opened
        size = handle.stat().st_size
        if size > limit:
            raise ValueError("fixture exceeds bound")
        return size

    def read_snapshot(self, handle, size):
        assert self.opened[handle] is False
        self.events.append(("read", handle))
        if self.failure == "raw-readback" and handle.suffix == ".raw":
            return b"mismatch"
        return handle.read_bytes()[:size]

    def flush(self, handle, data):
        assert self.opened[handle] is True
        if handle.suffix == ".receipt":
            assert self.opened[handle.with_suffix(".raw")] is False
            if self.failure == "receipt-flush":
                raise OSError("fixture receipt flush")
        with handle.open("r+b") as file:
            assert not file.read()
            file.write(data)
        self.events.append(("flush", handle))


def _setup(monkeypatch, tmp_path, *, native=False):
    root = tmp_path / "segment-fixture"
    site = root / "12"
    raw = site / "raw"
    syslog = raw / "syslog"
    run = syslog / "run-21-session-31-stream-41"
    run.mkdir(parents=True)
    data = run / "5.raw"
    receipt = run / "5.receipt"
    data.touch()
    receipt.touch()
    paths = (raw, syslog, run, data, receipt)
    if native:
        api = _Win32()
        ids = {}
        with ExitStack() as held:
            for path in paths:
                _, identity = api.open_checked(path, held, directory=path.is_dir())
                ids[path] = bytes(identity.file_id)
        volume = f"{int(identity.volume):016x}"
    else:
        ids = {path: bytes([100 + i]) * 16 for i, path in enumerate(paths)}
        api = SegDriver(ids)
        volume = f"{_VOLUME:016x}"
    enrollment = TrustedV2CatalogEnrollment(root, 12, "1" * 64, volume, "2" * 32, "3" * 64)
    reservation = ApprovedV2CollectorReservation(enrollment, "4" * 32)
    scope = IntegerSyslogRawAdmission(12, 21, 31, 41)
    slot = segment.TrustedPersistentSyslogSegment(
        reservation, scope, "5" * 64, 5, 10, *(ids[path].hex() for path in (raw, run, data, receipt)),
    )
    root_pin = SimpleNamespace(
        volume_id=volume, file_id=enrollment.approved_root_file_id, api=api,
        acl=SimpleNamespace(check=lambda _path, protected: None),
    )

    @contextmanager
    def reserve(approval):
        assert approval == reservation
        yield SimpleNamespace(directory=site)

    @contextmanager
    def pin(path):
        assert path == root
        yield root_pin

    monkeypatch.setattr(segment, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(segment, "pin_persistent_windows_root", pin)
    if not native:
        publish = pair._publish_approved_empty_pair
        monkeypatch.setattr(
            segment, "_publish_approved_empty_pair",
            lambda *args, **kwargs: publish(*args, **kwargs, write_and_flush=api.flush),
        )
    return slot, api, data, receipt


def _row(sequence=10, *, payload=b"<9>bad bytes \xff\r\n", transport=IntegerSyslogTransport.UDP):
    return IntegerSyslogEnvelope(12, 21, 31, 41, sequence, payload, "2001:db8::1", 514, transport, 12345 + sequence)


def test_sealed_run_preserves_empty_udp_and_exact_payload_after_cold_reopen(tmp_path, monkeypatch):
    slot, driver, data, receipt = _setup(monkeypatch, tmp_path)
    records = (_row(payload=b""), _row(11, transport=IntegerSyslogTransport.TCP))
    witness = segment.seal_persistent_syslog_segment(slot, records)
    writes = [(method, path) for method, path in driver.events if method in {"flush", "read"}]
    assert writes == [("flush", data), ("read", data), ("flush", receipt), ("read", receipt)]
    assert not driver.opened and witness.count == 2
    verified = segment.read_closed_persistent_syslog_segment(slot, witness)
    assert tuple(env for env, _ in verified) == records
    assert [(proof.sequence, proof.raw_byte_length, proof.raw_sha256) for _, proof in verified] == [
        (env.sequence, len(env.payload), sha256(env.payload).hexdigest()) for env in records
    ]
    before = (data.read_bytes(), receipt.read_bytes())
    with pytest.raises(ValueError):
        segment.seal_persistent_syslog_segment(slot, records)
    assert (data.read_bytes(), receipt.read_bytes()) == before and not driver.opened


@pytest.mark.parametrize("failure", ["scope", "sequence", "count", "bytes", "clock"])
def test_out_of_scope_or_oversized_records_never_open_files(tmp_path, monkeypatch, failure):
    slot, driver, data, receipt = _setup(monkeypatch, tmp_path)
    records = (_row(),)
    if failure == "scope":
        records = (replace(_row(), site_id=99),)
    elif failure == "sequence":
        records = (_row(), _row(12))
    elif failure == "count":
        records = tuple(_row(10 + i) for i in range(65))
    elif failure == "bytes":
        records = tuple(_row(10 + i, payload=b"x" * UDP_MAX_PAYLOAD) for i in range(18))
    else:
        records = (replace(_row(), received_ns=1 << 63),)
    with pytest.raises(ValueError):
        segment.seal_persistent_syslog_segment(slot, records)
    assert not driver.events and not data.read_bytes() and not receipt.read_bytes()


@pytest.mark.parametrize("failure", ["raw-readback", "receipt-flush"])
def test_interruption_retains_unconfirmed_raw_and_refuses_to_publish_again(tmp_path, monkeypatch, failure):
    slot, driver, data, receipt = _setup(monkeypatch, tmp_path)
    driver.failure = failure
    records = (_row(),)
    with pytest.raises(OSError if failure == "receipt-flush" else ValueError):
        segment.seal_persistent_syslog_segment(slot, records)
    assert data.read_bytes().endswith(records[0].payload) and receipt.read_bytes() == b""
    assert not driver.opened
    driver.failure = None
    with pytest.raises(ValueError):
        segment.seal_persistent_syslog_segment(slot, records)
    assert not driver.opened


@pytest.mark.parametrize("fault", ["raw-tail", "receipt-content", "file-id", "scope", "count"])
def test_closed_recovery_rejects_drift_and_exposes_no_records(tmp_path, monkeypatch, fault):
    slot, driver, data, receipt = _setup(monkeypatch, tmp_path)
    witness = segment.seal_persistent_syslog_segment(slot, (_row(),))
    if fault == "raw-tail":
        raw = data.read_bytes() + b"unconfirmed tail"
        data.write_bytes(raw)
        # A coherent digest pair still cannot authorize bytes beyond the last record.
        raw_hash = sha256(raw).hexdigest()
        canonical = segment._canonical({**json.loads(receipt.read_bytes()), "raw_sha256": raw_hash})
        receipt.write_bytes(canonical)
        witness = replace(witness, raw_sha256=raw_hash, receipt_sha256=sha256(canonical).hexdigest())
    elif fault == "receipt-content":
        noncanonical = receipt.read_bytes() + b"\n"
        receipt.write_bytes(noncanonical)
        witness = replace(witness, receipt_sha256=sha256(noncanonical).hexdigest())
    elif fault == "file-id":
        driver.ids[receipt] = b"x" * 16
    elif fault == "scope":
        slot = replace(slot, settings_revision="f" * 64)
    else:
        witness = replace(witness, count=2)
    with pytest.raises(ValueError):
        segment.read_closed_persistent_syslog_segment(slot, witness)
    assert not driver.opened


@pytest.mark.skipif(os.name != "nt", reason="Windows WriteFile, FlushFileBuffers and native identity")
def test_native_seal_and_closed_readback_on_isolated_files(tmp_path, monkeypatch):
    slot, _api, _data, _receipt = _setup(monkeypatch, tmp_path, native=True)
    records = (_row(), _row(11, payload=b""))
    witness = segment.seal_persistent_syslog_segment(slot, records)
    assert tuple(env for env, _ in segment.read_closed_persistent_syslog_segment(slot, witness)) == records
