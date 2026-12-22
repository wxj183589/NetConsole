"""Verify rolling Syslog Raw admission, synchronous receipts and explicit stop."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from hashlib import sha256
import json
import os
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_raw_pair as pair
from netconsole.application.rail_transit import v2_persistent_syslog_raw_run as rolling
from netconsole.application.rail_transit import v2_persistent_syslog_segment as segment
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogEnvelope, IntegerSyslogRawAdmission, IntegerSyslogTransport,
)
from netconsole.storage.v2_windows_capture_probe import _Win32

_VOLUME = 11
_RAW_ID = bytes.fromhex("52" * 16)


class RunDriver:
    def __init__(self, raw):
        self.ids = {raw: _RAW_ID}
        self.handles = {}
        self.operations = []
        self.fail_flush = None

    def _handle(self, path, stack, write):
        assert path not in self.handles
        self.handles[path] = write
        stack.callback(self.handles.pop, path)
        return path, SimpleNamespace(
            volume=_VOLUME, file_id=self.ids.setdefault(path, (len(self.ids) + 123).to_bytes(16, "little")),
        )

    def open_checked(self, path, stack, *, directory, read_control, raw_writer=False, snapshot_reader=False):
        assert read_control and snapshot_reader == (not directory and not raw_writer)
        assert (path.is_dir() if directory else path.is_file()) and not path.is_symlink()
        return self._handle(path, stack, raw_writer)

    def create_empty_raw_slot(self, path, stack):
        assert self.handles[path.parent] is False
        with path.open("xb"):
            pass
        self.operations.append(("create", path.name))
        return self._handle(path, stack, True)

    def snapshot_length(self, handle, limit):
        assert handle in self.handles
        size = handle.stat().st_size
        if size > limit:
            raise ValueError("fixture read bound")
        return size

    def read_snapshot(self, handle, size):
        assert self.handles[handle] is False
        self.operations.append(("open-read", handle.name))
        return handle.read_bytes()[:size]

    def flush(self, handle, payload):
        assert self.handles[handle] is True and handle.read_bytes() == b""
        if handle.name == self.fail_flush:
            raise OSError("synthetic native flush failure")
        with handle.open("r+b") as file:
            file.write(payload)
        self.operations.append(("flush", handle.name))


def _fixture(monkeypatch, tmp_path, *, native=False):
    root_path = tmp_path / "rolling"
    directory = root_path / "12"
    raw = directory / "raw"
    raw.mkdir(parents=True)
    run = raw / "syslog" / "run-21-session-31-stream-41"
    if native:
        api = _Win32()
        with ExitStack() as held:
            _, identity = api.open_checked(raw, held, directory=True)
            raw_id = bytes(identity.file_id).hex()
            volume = int(identity.volume)
    else:
        api, raw_id, volume = RunDriver(raw), _RAW_ID.hex(), _VOLUME
    enrollment = TrustedV2CatalogEnrollment(
        root_path, 12, "1" * 64, f"{volume:016x}", "2" * 32, "3" * 64,
    )
    reservation = ApprovedV2CollectorReservation(enrollment, "4" * 32)
    approval = rolling.TrustedPersistentSyslogRawRun(
        reservation, IntegerSyslogRawAdmission(12, 21, 31, 41), "5" * 64, raw_id,
    )
    leased = set()
    root = SimpleNamespace(
        volume_id=enrollment.approved_root_volume_id, file_id=enrollment.approved_root_file_id,
        api=api, acl=SimpleNamespace(check=lambda _handle, protected: None),
    )

    @contextmanager
    def reserve(value):
        assert value == reservation
        if leased:
            raise PermissionError("occupied fixture collector guard")
        leased.add(1)
        try:
            yield SimpleNamespace(directory=directory)
        finally:
            leased.remove(1)

    @contextmanager
    def pin(path):
        assert path == root_path and leased
        yield root

    monkeypatch.setattr(rolling, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(rolling, "pin_persistent_windows_root", pin)
    if not native:
        monkeypatch.setattr(rolling, "_write_marker_handle", api.flush)
        monkeypatch.setattr(
            segment, "_publish_approved_empty_pair",
            lambda *args, **kwargs: pair._publish_approved_empty_pair(*args, **kwargs, write_and_flush=api.flush),
        )
    return approval, api, run, leased


def _env(seq, payload=b"\xff\r\n", transport=IntegerSyslogTransport.UDP):
    return IntegerSyslogEnvelope(12, 21, 31, 41, seq, payload, "192.0.2.9", 514, transport, 10**9 + seq)


def test_real_rolling_owner_exceeds_finite_slot_count_with_bounded_batch_and_stop(monkeypatch, tmp_path):
    approval, api, run, leased = _fixture(monkeypatch, tmp_path)
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        assert leased
        with pytest.raises(PermissionError), rolling.open_persistent_syslog_raw_run(approval):
            pytest.fail("competing writer entered")
        with pytest.raises(ValueError, match="exact"):
            writer.admit(site_id=12, run_id=22)
        assert writer.admit(site_id=12, run_id=21) == approval.scope
        batch = writer.persist_batch((_env(1, b""), _env(2, transport=IntegerSyslogTransport.TCP)))
        assert batch.slot.segment_id == 1 and batch.seal.count == 2
        assert [(r.sequence, r.raw_byte_length) for r in batch.receipts] == [(1, 0), (2, 3)]
        assert api.operations[-1] == ("open-read", "1.receipt")
        assert api.operations.index(("open-read", "1.raw")) < api.operations.index(("flush", "1.receipt"))
        for seq in range(3, 12):
            ack = writer.persist(_env(seq))
            assert ack.sequence == seq
        assert (run / "10.raw").is_file() and not (run / "run.closed").exists()
        final = writer.close()
        assert (final.segments, final.records) == (10, 11)
        close_file = (run / "run.closed").read_bytes()
        assert sha256(close_file).hexdigest() == final.marker_sha256
        assert json.loads(close_file)["chain_sha256"] == final.chain_sha256
        assert writer.close() == final
        with pytest.raises(ValueError, match="not active"):
            writer.persist(_env(12))
    assert not leased and not api.handles
    with pytest.raises(FileExistsError), rolling.open_persistent_syslog_raw_run(approval):
        pytest.fail("reused closed run")
    with pytest.raises(ValueError, match="not active"):
        writer.persist(_env(12))


@pytest.mark.parametrize("failure", ["receipt", "prior-id", "prior-content", "marker", "occupied"])
def test_uncertain_allocation_flush_or_drift_refuses_stop_receipt_and_preserves_evidence(
    monkeypatch, tmp_path, failure,
):
    approval, api, run, leased = _fixture(monkeypatch, tmp_path)
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12, run_id=21)
        writer.persist(_env(1))
        original = (run / "1.raw").read_bytes()
        if failure == "occupied":
            (run / "2.receipt").write_bytes(b"independent evidence")
            with pytest.raises(FileExistsError):
                writer.persist(_env(2))
            assert (run / "2.raw").read_bytes() == b""
            assert (run / "2.receipt").read_bytes() == b"independent evidence"
        elif failure == "receipt":
            api.fail_flush = "2.receipt"
            with pytest.raises(OSError):
                writer.persist(_env(2))
            assert (run / "2.raw").read_bytes() and (run / "2.receipt").read_bytes() == b""
        elif failure == "marker":
            api.fail_flush = "run.closed"
            with pytest.raises(OSError):
                writer.close()
            assert (run / "run.closed").read_bytes() == b""
        else:
            if failure == "prior-content":
                (run / "1.raw").write_bytes(original + b"tampered")
                original += b"tampered"
            else:
                api.ids[run / "1.raw"] = b"x" * 16
            with pytest.raises(ValueError):
                writer.persist(_env(2))
            assert not (run / "2.raw").exists()
        assert (run / "1.raw").read_bytes() == original
        with pytest.raises(ValueError, match="uncertain"):
            writer.close()
        if failure != "marker":
            assert not (run / "run.closed").exists()
    assert not leased and not api.handles
    assert (run / "1.raw").is_file()


def test_implicit_exit_never_closes_and_wrong_raw_layer_fails_before_creation(monkeypatch, tmp_path):
    approval, _api, run, _leased = _fixture(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="approved identity"), rolling.open_persistent_syslog_raw_run(
        replace(approval, raw_layer_id="a" * 32),
    ):
        pytest.fail("drifted Raw layer opened")
    assert not run.parent.exists()
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12, run_id=21)
        writer.persist(_env(1))
    assert not (run / "run.closed").exists() and (run / "1.receipt").is_file()


@pytest.mark.skipif(os.name != "nt", reason="native Windows exclusive creation, flush and file identity")
def test_native_two_segments_and_explicit_close(monkeypatch, tmp_path):
    approval, _api, run, _leased = _fixture(monkeypatch, tmp_path, native=True)
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12, run_id=21)
        writer.persist_batch((_env(1), _env(2, b"")))
        writer.persist(_env(3))
        witness = writer.close()
    assert (witness.segments, witness.records) == (2, 3)
    assert sha256((run / "run.closed").read_bytes()).hexdigest() == witness.marker_sha256
