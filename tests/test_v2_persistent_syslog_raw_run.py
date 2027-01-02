"""Verify rolling Syslog Raw admission, synchronous receipts and explicit stop."""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_persistent_raw_pair as pair
from netconsole.application.rail_transit import v2_persistent_syslog_history as history
from netconsole.application.rail_transit import v2_persistent_syslog_raw_run as rolling
from netconsole.application.rail_transit import v2_persistent_syslog_segment as segment
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_static_catalog_upgrade import _static_snapshot
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, _SYSLOG_REPORTER_ROLE_DDL, _build_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite, TrustedV2CatalogEnrollment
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

    def open_checked(self, path, stack, *, directory, read_control, raw_writer=False, snapshot_reader=False,
                     pinned_index=False):
        assert read_control and snapshot_reader == (not directory and not raw_writer and not pinned_index)
        if not path.exists():
            raise FileNotFoundError(path)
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
        assert handle in self.handles
        self.operations.append(("open-read", handle.name))
        return handle.read_bytes()[:size]

    def rewind(self, handle):
        assert handle in self.handles

    def snapshot_chunks(self, handle, length):
        assert handle in self.handles
        with handle.open("rb") as file:
            yield file.read(min(1024, length))

    def flush(self, handle, payload):
        assert self.handles[handle] is True and handle.read_bytes() == b""
        if handle.name == self.fail_flush:
            raise OSError("synthetic native flush failure")
        with handle.open("r+b") as file:
            file.write(payload)
        self.operations.append(("flush", handle.name))


def _fixture(monkeypatch, tmp_path, *, native=False, with_history=False, formal_schema=True,
             replace_source=False, pre_collection_snapshot=False):
    root_path = tmp_path / "rolling"
    directory = root_path / "12"
    raw = directory / "raw"
    snapshot_sha256 = "3" * 64
    if with_history:
        directory.mkdir(parents=True)
        _build_integer_site(directory, 12, include_formal_syslog=formal_schema)
        with closing(sqlite3.connect(directory / "static.sqlite3")) as db, db:
            db.executemany(
                "INSERT INTO devices(device_id,name,kind,retired) VALUES(?,?,'switch',?)",
                ((1, "Known", 0), (2, "Ambiguous A", 0), (3, "Ambiguous B", 0), (4, "Retired", 1)),
            )
            db.executemany(
                "INSERT INTO management_addresses(address_id,device_id,role,address) VALUES(?,?,'PRIMARY',?)",
                ((1, 1, "192.0.2.9"), (2, 2, "192.0.2.10"), (3, 3, "192.0.2.10"), (4, 4, "192.0.2.11")),
            )
        catalog = PersistentIntegerSite(root_path, 12)
        line = catalog.register_organization("Synthetic line", "line")
        catalog.register_site_profile("Synthetic receiver", line)
        if replace_source:
            _replace_syslog_source(catalog)
        if formal_schema:
            snapshot = (catalog.export_static_snapshot(include_site_profile=True)
                        if pre_collection_snapshot else _static_snapshot(catalog))
            snapshot_sha256 = sha256(snapshot).hexdigest()
    else:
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
        root_path, 12, "1" * 64, f"{volume:016x}", "2" * 32, snapshot_sha256,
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
    def reserve(value, *, approved_static_file_id=None):
        assert value == reservation
        if approved_static_file_id is not None:
            assert approved_static_file_id == _native_id(api, directory / "static.sqlite3", native=native)
        if leased:
            raise PermissionError("occupied fixture collector guard")
        leased.add(1)
        try:
            closed = Event()
            yield _ReadOnlySite(directory, 12, closed)
        finally:
            closed.set()
            leased.remove(1)

    @contextmanager
    def pin(path):
        assert path == root_path and leased
        yield root

    monkeypatch.setattr(rolling, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(rolling, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(history, "_reserve_persistent_v2_collector", reserve)
    monkeypatch.setattr(history, "pin_persistent_windows_root", pin)
    if not native:
        monkeypatch.setattr(rolling, "_write_marker_handle", api.flush)
        monkeypatch.setattr(
            segment, "_publish_approved_empty_pair",
            lambda *args, **kwargs: pair._publish_approved_empty_pair(*args, **kwargs, write_and_flush=api.flush),
        )
    return approval, api, run, leased


def assert_runtime_syslog_counts(directory):
    """Independent cold commit assertions after two test dual-protocol runs."""
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM syslog_facts").fetchone() == (4,)
        assert db.execute("SELECT sum(fact_count) FROM collection_history_index WHERE operation='SYSLOG' AND outcome='OBSERVED'").fetchone() == (4,)


def runtime_syslog_test_receive_bounds(directory):
    """Exact persisted receive interval for synthetic enrolled replay."""
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
        return db.execute("SELECT MIN(received_ns),MAX(received_ns) FROM syslog_facts").fetchone()


def runtime_syslog_finalization_rows(directory):
    """Independent fixture cold read; no production SQL callers."""
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
        facts = db.execute("SELECT * FROM syslog_facts ORDER BY sequence").fetchall()
        tasks = db.execute("SELECT outcome,raw_locator FROM collection_history_index WHERE operation='SYSLOG' ORDER BY task_id").fetchall()
    return facts,tasks


def corrupt_runtime_syslog_test_raw_binding(directory):
    """Only isolated fault-injection fixture: break earliest segment's Tasks identity."""
    with closing(sqlite3.connect(directory / "tasks.sqlite3")) as db, db:
        db.execute("UPDATE collection_admissions SET raw_file_id=? WHERE task_id=(SELECT MIN(task_id) FROM collection_admissions WHERE operation='SYSLOG')", ("f"*32,))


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
        sealed = writer.storage_snapshot()
        assert sealed["sealed_records"] == 1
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
        assert writer.storage_snapshot() == sealed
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


def _native_id(api, path, *, native):
    if native:
        with ExitStack() as held:
            _, identity = api.open_checked(path, held, directory=False, snapshot_reader=True)
            return bytes(identity.file_id).hex()
    return api.ids.setdefault(path, (len(api.ids) + 123).to_bytes(16, "little")).hex()


def _closed_history(monkeypatch, tmp_path, *, native=False, formal_schema=True):
    approval, api, run, _leased = _fixture(
        monkeypatch, tmp_path, native=native, with_history=True, formal_schema=formal_schema,
    )
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12, run_id=21)
        batch = writer.persist_batch((
            _env(1, b"<34>1 2026-12-21T10:20:30+08:00 host netconsole 1 X - exact",
                 transport=IntegerSyslogTransport.TCP),
            _env(2, b"<34>Dec 21 10:20:30 router changed"),
            replace(_env(3), source_ip="192.0.2.10"),
            replace(_env(4), source_ip="192.0.2.11"),
            replace(_env(5, b""), source_ip="2001:db8::1"),
        ))
        closed = writer.close()
    site = run.parents[2]
    permit = history.TrustedPersistentSyslogHistory(
        batch.slot, batch.seal, closed,
        _native_id(api, site / "static.sqlite3", native=native),
        _native_id(api, site / "history.sqlite3", native=native),
    )
    return permit, site, run


def _replace_syslog_source(catalog):
    assert catalog.retire_managed_device(1)
    replacement = catalog.create_managed_device(
        "Replacement", kind="switch", org_id=None, primary_address="192.0.2.9",
    )
    assert replacement != 1
    return replacement


def test_delayed_first_syslog_projection_cannot_claim_reused_source_ip(monkeypatch, tmp_path):
    permit, site, run = _closed_history(monkeypatch, tmp_path)
    original = (run / "1.raw").read_bytes()
    _replace_syslog_source(PersistentIntegerSite(site.parent, 12))

    facts = history.publish_closed_syslog_history(permit)
    assert (facts[0].device_id, facts[0].address_id, facts[0].mapping_state) == (None, None, "AMBIGUOUS")
    assert history.read_closed_syslog_history(permit) == facts
    assert history.read_closed_syslog_history_raw(permit) == original


@pytest.mark.parametrize("changed_after_capture,pre_collection_snapshot", [(False, False), (True, False), (False, True)])
def test_grouped_first_projection_requires_capture_generation_for_reused_address(
    monkeypatch, tmp_path, changed_after_capture, pre_collection_snapshot,
):
    approval, api, run, _ = _fixture(
        monkeypatch, tmp_path, with_history=True, replace_source=not changed_after_capture,
        pre_collection_snapshot=pre_collection_snapshot,
    )
    directory = run.parents[2]
    catalog = PersistentIntegerSite(directory.parent, 12)
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12, run_id=21)
        batches = [writer.persist_batch((_env(sequence),)) for sequence in (1, 2)]
        closed = writer.close()
    permits = tuple(history.TrustedPersistentSyslogHistory(
        batch.slot, batch.seal, closed, _native_id(api, directory / "static.sqlite3", native=False),
        _native_id(api, directory / "history.sqlite3", native=False),
    ) for batch in batches)
    if changed_after_capture:
        _replace_syslog_source(catalog)
    expected_mapping = (None, None, "AMBIGUOUS") if changed_after_capture else (5, 5, "MAPPED")
    capture_checks = []
    verify = history._capture_static_matches

    def verify_pinned_static(site, expected_sha256):
        capture_checks.append(expected_sha256)
        with closing(sqlite3.connect(directory / "static.sqlite3", timeout=0)) as writer:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                writer.execute("BEGIN EXCLUSIVE")
        return verify(site, expected_sha256)

    monkeypatch.setattr(history, "_capture_static_matches", verify_pinned_static)
    facts = history.publish_closed_syslog_history_group(permits)
    assert [(fact.device_id, fact.address_id, fact.mapping_state) for (fact,) in facts] == [expected_mapping] * 2
    assert capture_checks == [approval.reservation.enrollment.approved_snapshot_sha256]


def test_history_publishes_and_cold_reads_exact_receipt_with_original_clocks_and_mapping(monkeypatch, tmp_path):
    permit, site, run = _closed_history(monkeypatch, tmp_path)
    raw = (run / "1.raw").read_bytes()
    report = history.publish_closed_syslog_history(permit)
    assert report == history.read_closed_syslog_history(permit)
    assert [(row.sequence, row.transport, row.received_ns) for row in report] == [
        (n, "TCP" if n == 1 else "UDP", 10**9 + n) for n in range(1, 6)
    ]
    assert (report[0].reported_time_text, report[0].device_time_with_offset) == (
        "2026-12-21T10:20:30+08:00", "2026-12-21T10:20:30+08:00",
    )
    assert report[1].reported_time_text == "Dec 21 10:20:30"
    assert report[1].device_time_with_offset is None
    assert [(row.device_id, row.address_id, row.mapping_state) for row in report] == [
        (1, 1, "MAPPED"), (1, 1, "MAPPED"), (None, None, "AMBIGUOUS"), (None, None, "UNMAPPED"),
        (None, None, "UNMAPPED"),
    ]
    assert report[4].parse_state == "UNINTERPRETED" and report[4].message is None
    assert report[4].raw_sha256 == sha256(b"").hexdigest()
    # A retry cannot assign a previously received event to a newly matching address.
    with closing(sqlite3.connect(site / "static.sqlite3")) as db, db:
        db.execute("UPDATE devices SET retired=1 WHERE device_id=1")
    assert history.publish_closed_syslog_history(permit) == report
    assert (run / "1.raw").read_bytes() == raw
    with closing(sqlite3.connect(site / "history.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM syslog_facts").fetchone() == (5,)


@pytest.mark.parametrize("prior_schema", [False, True], ids=["capture-evidence", "prior-facts"])
def test_wmesh_reporter_role_preserves_first_publication_on_retry(monkeypatch, tmp_path, prior_schema):
    approval, api, run, _ = _fixture(monkeypatch, tmp_path, with_history=True)
    directory = run.parents[2]
    history_path = directory / "history.sqlite3"
    if prior_schema:
        with closing(sqlite3.connect(history_path)) as db, db:
            db.execute("DROP TABLE syslog_reporter_roles")
    payload = (Path(__file__).parent / "fixtures/ground_unattended/h3c_mr_syslog_3cd.txt").read_bytes().splitlines()[1]
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12, run_id=21)
        batch = writer.persist_batch((_env(1, payload),))
        closed = writer.close()
    permit = history.TrustedPersistentSyslogHistory(
        batch.slot, batch.seal, closed, _native_id(api, directory / "static.sqlite3", native=False),
        _native_id(api, history_path, native=False),
    )
    report = history.publish_closed_syslog_history(permit)
    assert report[0].radio_event.event_type == "MESH_LINKUP"
    with closing(sqlite3.connect(history_path)) as db, db:
        if prior_schema:
            db.execute(_SYSLOG_REPORTER_ROLE_DDL)
        roles = db.execute("SELECT device_id,address_id,receipt_sha256,role FROM syslog_reporter_roles").fetchall()
        assert roles == ([] if prior_schema else [(1, 1, report[0].receipt_sha256, "PRIMARY")])
    history_before = history_path.read_bytes()
    assert history.publish_closed_syslog_history(permit) == report
    assert history_path.read_bytes() == history_before
    with closing(sqlite3.connect(directory / "static.sqlite3")) as db, db:
        db.execute("UPDATE management_addresses SET role='BACKUP' WHERE device_id=1 AND address_id=1")
    assert history.publish_closed_syslog_history(permit) == report
    assert history.read_closed_syslog_history(permit) == report
    assert history_path.read_bytes() == history_before


@pytest.mark.parametrize("fault", ["raw", "marker", "conflict", "no-schema"])
def test_no_unproven_projection_or_history_overwrite(monkeypatch, tmp_path, fault):
    permit, site, run = _closed_history(monkeypatch, tmp_path, formal_schema=fault != "no-schema")
    if fault == "raw":
        (run / "1.raw").write_bytes((run / "1.raw").read_bytes() + b"tail")
    elif fault == "marker":
        (run / "run.closed").write_bytes(b"incorrect")
    elif fault == "conflict":
        history.publish_closed_syslog_history(permit)
        with closing(sqlite3.connect(site / "history.sqlite3")) as db, db:
            db.execute("UPDATE syslog_facts SET receipt_sha256=? WHERE sequence=2", ("f" * 64,))
    history_before = (site / "history.sqlite3").read_bytes()
    raw_before = (run / "1.raw").read_bytes()
    with pytest.raises(ValueError):
        history.publish_closed_syslog_history(permit)
    assert (site / "history.sqlite3").read_bytes() == history_before
    assert (run / "1.raw").read_bytes() == raw_before


@pytest.mark.skipif(os.name != "nt", reason="native file IDs, FlushFileBuffers and SQLite History file sharing")
def test_native_closed_raw_to_history_transaction_and_cold_read(monkeypatch, tmp_path):
    permit, _site, _run = _closed_history(monkeypatch, tmp_path, native=True)
    published = history.publish_closed_syslog_history(permit)
    assert len(published) == 5
    assert history.read_closed_syslog_history(permit) == published


@pytest.mark.parametrize("close_proof_fails", [False, True])
def test_native_desktop_stop_hands_exact_segment_to_history(monkeypatch, tmp_path, close_proof_fails):
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    raw, api, run, leased = _fixture(monkeypatch, tmp_path, with_history=True)
    config = SyslogListenerConfig(address="127.0.0.1", port=15140)
    revision = desktop.syslog_listener_revision(12, config)
    raw = replace(raw, settings_revision=revision)
    batches = []
    stopped = []

    def retain_close(witness, static_id, history_id):
        assert leased and (run / "run.closed").exists() and static_id != history_id
        if close_proof_fails:
            raise OSError("protected stop proof flush failed")
        stopped.append(witness)

    site = run.parents[2]
    native = desktop.NativeSyslogDesktopHandoff(
        raw, _native_id(api, site / "static.sqlite3", native=False),
        _native_id(api, site / "history.sqlite3", native=False), batches.append, retain_close,
    )
    runtime = desktop.IntegerSyslogDesktopRuntime(
        desktop.TrustedIntegerSyslogDesktopApproval(12, 21, config, revision, native),
    )

    # Exercise the real native owner paths under a synthetic driver, with
    # process listener behavior injected at the test boundary (no actual bind).
    def start(approved):
        assert approved == config and leased
        assert runtime._ingress._admit() == raw.scope
        receipt = runtime._native.persist(_env(1, b"broken-but-retained"))
        assert receipt == batches[0].receipts[0]
        return ("127.0.0.1", 15140)

    monkeypatch.setattr(runtime._ingress, "_start_listeners", start)
    assert runtime.reopen() == ("127.0.0.1", 15140)
    with pytest.raises(PermissionError, match="clean stop"):
        runtime.closed_history_segment(batches[0], publish=True)
    monkeypatch.setattr(runtime._ingress, "stop", lambda **_: False)
    assert not runtime.stop() and leased and not (run / "run.closed").exists()
    assert not runtime.shutdown_resources_released
    monkeypatch.setattr(runtime._ingress, "stop", lambda **_: True)
    if close_proof_fails:
        with pytest.raises(OSError, match="proof flush failed"):
            runtime.stop()
        assert not leased and runtime.closed_raw_witness() is None
        assert not runtime.stop() and runtime.state == "UNAVAILABLE"
        assert runtime.shutdown_resources_released
        return
    assert runtime.stop() and not leased and (run / "run.closed").exists()
    assert runtime.shutdown_resources_released
    assert stopped == [runtime.closed_raw_witness()]
    assert runtime.stop()
    facts = runtime.closed_history_segment(batches[0], publish=True)
    assert len(facts) == 1 and facts[0].device_id == 1
    assert runtime.closed_history_segment(batches[0]) == facts
    with pytest.raises(RuntimeError, match="already been consumed"):
        runtime.reopen()


def test_desktop_failed_host_retention_preserves_raw_without_stop_witness(monkeypatch, tmp_path):
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogIngressState
    from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    raw, api, run, leased = _fixture(monkeypatch, tmp_path, with_history=True)
    config = SyslogListenerConfig(address="127.0.0.1", port=15140)
    revision = desktop.syslog_listener_revision(12, config)
    raw = replace(raw, settings_revision=revision)

    def refuse(_batch):
        raise OSError("independent evidence sink unavailable")

    site = run.parents[2]
    durable = desktop.NativeSyslogDesktopHandoff(
        raw, _native_id(api, site / "static.sqlite3", native=False),
        _native_id(api, site / "history.sqlite3", native=False), refuse,
    )
    with pytest.raises(ValueError, match="listener scope"):
        desktop.TrustedIntegerSyslogDesktopApproval(12, 22, config, revision, durable)

    runtime = desktop.IntegerSyslogDesktopRuntime(
        desktop.TrustedIntegerSyslogDesktopApproval(12, 21, config, revision, durable),
    )

    def start(_config):
        runtime._ingress._admission = runtime._ingress._admit()
        runtime._ingress._state = IntegerSyslogIngressState.RUNNING
        return ("127.0.0.1", 15140)

    monkeypatch.setattr(runtime._ingress, "_start_listeners", start)
    runtime.start()
    assert runtime._ingress._submit_frame(b"raw survives", ("127.0.0.1", 32123), IntegerSyslogTransport.UDP) is False
    assert runtime.loss_snapshot["failure_code"] == "DURABILITY_UNCONFIRMED"
    assert not runtime.stop() and not leased
    assert (run / "1.raw").is_file() and (run / "1.receipt").is_file()
    assert not (run / "run.closed").exists() and runtime.closed_raw_witness() is None


def test_product_persists_and_recovers_one_independent_native_proof(monkeypatch, tmp_path):
    from netconsole.backend import v2_product_syslog_evidence as evidence
    from netconsole.storage import v2_catalog_operator_receipt as controls

    approval, api, run, _ = _fixture(monkeypatch, tmp_path, with_history=True)
    control = tmp_path / "operator-control"
    control.mkdir()
    identity = bytes.fromhex("42" * 16)
    api.ids[control] = identity
    volume = f"{_VOLUME:016x}"
    # Native boundary is deliberately stubbed only for this temporary fixture.
    monkeypatch.setattr(controls, "_BOUNDARY_NAMES", frozenset())
    location = evidence.TrustedCatalogReceiptLocation(control, volume, identity.hex())
    retainer = evidence.ProtectedSyslogSegmentEvidence(approval, location, "5" * 32)

    @contextmanager
    def pin(path):
        assert path == control
        with ExitStack() as held:
            api.open_checked(path, held, directory=True, read_control=True)
            yield SimpleNamespace(api=api, acl=SimpleNamespace(check=lambda *_a, **_k: None),
                                  volume_id=volume, file_id=identity.hex())

    monkeypatch.setattr(evidence, "_protected_profile", pin)
    monkeypatch.setattr(evidence, "_write_marker_handle", api.flush)

    site = run.parents[2]
    static_id = _native_id(api, site / "static.sqlite3", native=False)
    history_id = _native_id(api, site / "history.sqlite3", native=False)
    enroll = approval.reservation.enrollment
    receipt = evidence.ApprovedCatalogReceipt(
        enroll.root, enroll.approved_root_volume_id, enroll.approved_root_file_id, 12, 3,
        enroll.approved_snapshot_sha256, enroll.approved_ready_marker_sha256,
    )
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12, run_id=21)
        batch = writer.persist_batch((_env(1),))
        retainer.retain(batch)
        proof, = control.iterdir()
        before = proof.read_bytes()
        assert retainer.read(1) == rolling.RetainedSyslogSegment(batch.slot, batch.seal)
        with pytest.raises(FileExistsError):
            retainer.retain(batch)
        assert proof.read_bytes() == before
        with pytest.raises(FileNotFoundError):
            retainer.read_close(static_file_id=static_id, history_file_id=history_id)
        witness = writer.close()
        retainer.retain_close(witness, static_id, history_id)
        with pytest.raises(FileExistsError):
            retainer.retain_close(witness, static_id, history_id)

    cold = evidence.ProtectedSyslogSegmentEvidence(approval, location, "5" * 32)
    assert cold.read_close(static_file_id=static_id, history_file_id=history_id) == witness
    with pytest.raises(ValueError, match="approved binding"):
        cold.read_close(static_file_id=history_id, history_file_id=static_id)
    facts = cold.closed_history_segment(receipt, 1, static_file_id=static_id, history_file_id=history_id, publish=True)
    assert len(facts) == 1 and facts[0].device_id == 1
    assert cold.closed_history_segment(receipt, 1, static_file_id=static_id, history_file_id=history_id) == facts
    (run / "run.closed").write_bytes(b"tampered")
    with pytest.raises(ValueError):
        cold.closed_history_segment(receipt, 1, static_file_id=static_id, history_file_id=history_id)
    # Segment proof validation is independent of the Raw final marker.
    proof.write_bytes(before.replace(b'"segment":1', b'"segment":2'))
    with pytest.raises(ValueError, match="requested scope"):
        retainer.read(1)


def test_native_product_preflight_reads_saved_dual_protocol_config_under_lease(monkeypatch, tmp_path):
    from netconsole.application.rail_transit.v2_integer_syslog_desktop import syslog_listener_revision
    from netconsole.backend import v2_product_syslog_approval as product
    from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

    raw, api, run, leased = _fixture(monkeypatch, tmp_path, with_history=True)
    site = run.parents[2]
    with closing(sqlite3.connect(site / "static.sqlite3")) as db, db:
        db.execute("UPDATE syslog_settings SET bind_address='127.0.0.1',port=15140 WHERE site_id=12")
    expected = SyslogListenerConfig(address="127.0.0.1", port=15140)
    raw = replace(raw, settings_revision=syslog_listener_revision(12, expected))
    grant = product._NativeGrant(
        raw, _native_id(api, site / "static.sqlite3", native=False),
        _native_id(api, site / "history.sqlite3", native=False), None, "5" * 32,
    )
    monkeypatch.setattr(product, "_reserve_persistent_v2_collector", rolling._reserve_persistent_v2_collector)
    monkeypatch.setattr(product, "pin_persistent_windows_root", rolling.pin_persistent_windows_root)
    before = {path.name for path in site.iterdir()}
    assert product._saved_listener(grant) == expected and not leased
    assert {path.name for path in site.iterdir()} == before and not run.exists()
    with pytest.raises(PermissionError, match="store identities"):
        product._saved_listener(replace(grant, history="6" * 32))
    with closing(sqlite3.connect(site / "static.sqlite3")) as db, db:
        db.execute("UPDATE syslog_settings SET port=15141 WHERE site_id=12")
    with pytest.raises(PermissionError, match="listener settings changed"):
        product._saved_listener(grant)


@pytest.mark.parametrize("clean", [True, False])
def test_many_sealed_segments_preserve_order_and_cold_index(monkeypatch, tmp_path, clean):
    approval, _, run, leased = _fixture(monkeypatch, tmp_path, with_history=True)
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12, run_id=21)
        batches = [writer.persist_batch((_env(seq, f"event {seq}".encode()),)) for seq in range(1, 33)]
        before = writer.collection_tasks()
        assert [row["state"] for row in before] == ["RUNNING"] * 32
        before[0]["state"] = "synthetic snapshot mutation"
        if clean:
            assert writer.close().segments == 32
        else:
            writer.abort_collection_tasks()
            writer.abort_collection_tasks()  # terminal segments must not be written twice
        expected = "RAW_ONLY" if clean else "DRAIN_UNCONFIRMED"
        after = writer.collection_tasks()
        assert [row["task_id"] for row in after] == [row["task_id"] for row in before]
        assert all((row["state"], row["outcome"], row["fact_count"]) == (expected, expected, 1) for row in after)
    assert not leased
    assert (run / "run.closed").exists() == clean
    with closing(sqlite3.connect(run.parents[2] / "history.sqlite3")) as db:
        rows = db.execute("SELECT task_id,outcome,fact_count,raw_receipt_sha256 FROM collection_history_index ORDER BY task_id").fetchall()
    assert rows == [(row["task_id"], expected, 1, batch.seal.receipt_sha256) for row, batch in zip(after, batches)]
    for batch in batches:
        segment_id = batch.slot.segment_id
        assert sha256((run / f"{segment_id}.raw").read_bytes()).hexdigest() == batch.seal.raw_sha256
        assert sha256((run / f"{segment_id}.receipt").read_bytes()).hexdigest() == batch.seal.receipt_sha256


def test_native_stop_projects_many_segments_in_order(monkeypatch, tmp_path):
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop

    approval, api, run, leased = _fixture(monkeypatch, tmp_path, with_history=True)
    site = run.parents[2]
    batches = []
    handoff = desktop._NativeRunHandoff(desktop.NativeSyslogDesktopHandoff(
        approval, _native_id(api, site / "static.sqlite3", native=False),
        _native_id(api, site / "history.sqlite3", native=False),
        batches.append, project_after_close=True,
    ))
    handoff.begin()
    handoff.admit(site_id=12, run_id=21)
    for seq in range(1, 25):
        handoff.persist(_env(seq, f"event {seq}".encode()))
    before = handoff.collection_tasks()
    handoff.finish(clean=True)
    assert not leased
    tasks = handoff.collection_tasks()
    assert [row["task_id"] for row in tasks] == [row["task_id"] for row in before]
    assert all((row["state"], row["outcome"], row["fact_count"]) == ("COMPLETED", "OBSERVED", 1) for row in tasks)
    assert len(handoff.readback()) == len(batches) == 24
    # Fixed-grant current-owner index remains exact and available after close.
    tasks_file_id,entries=handoff.closed_collection_entries(limit=24)
    assert tasks_file_id and len(entries)==24
    assert {admission.task_id for _,admission,_ in entries}=={row["task_id"] for row in tasks}
    assert all(retained.seal==batch.seal for (_,_,retained),batch in zip(entries,batches))
    tasks[0]["state"] = "synthetic snapshot mutation"
    assert handoff.collection_tasks()[0]["state"] == "COMPLETED"
    with closing(sqlite3.connect(site / "history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM syslog_facts").fetchone() == (24,)
        rows = db.execute("SELECT task_id,outcome,fact_count,raw_receipt_sha256 FROM collection_history_index ORDER BY task_id").fetchall()
    assert rows == [(row["task_id"], "OBSERVED", 1, batch.seal.receipt_sha256) for row, batch in zip(tasks, batches)]


def test_native_group_failed_receipt_preserves_both_transports_without_confirmation(monkeypatch, tmp_path):
    import socket
    from time import monotonic, sleep
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.services.ground_unattended import integer_syslog_ingress
    from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    monkeypatch.setattr(integer_syslog_ingress, "_GROUP_WAIT_SECONDS", 0.075)
    approval, api, run, leased = _fixture(monkeypatch, tmp_path, with_history=True)
    with socket.socket() as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        tcp.bind(("127.0.0.1", 0))
        port = tcp.getsockname()[1]
        udp.bind(("127.0.0.1", port))
    config = SyslogListenerConfig("127.0.0.1", port)
    revision = desktop.syslog_listener_revision(12, config)
    approval = replace(approval, settings_revision=revision)
    site = run.parents[2]
    retained = []
    handoff = desktop.NativeSyslogDesktopHandoff(
        approval, _native_id(api, site / "static.sqlite3", native=False),
        _native_id(api, site / "history.sqlite3", native=False), retained.append,
        project_after_close=True,
    )
    runtime = desktop.IntegerSyslogDesktopRuntime(
        desktop.TrustedIntegerSyslogDesktopApproval(12, 21, config, revision, handoff),
    )
    api.fail_flush = "1.receipt"
    address = runtime.start()
    try:
        with socket.create_connection(address, timeout=2) as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.sendto(b"raw UDP\xff", address)
            payload = b"raw TCP\x00"
            tcp.sendall(str(len(payload)).encode() + b" " + payload)
        deadline = monotonic() + 3
        while runtime.loss_snapshot.get("failure_code") is None and monotonic() < deadline:
            sleep(.01)
        assert runtime.loss_snapshot["failure_code"] == "DURABILITY_UNCONFIRMED"
        assert runtime.loss_snapshot["unconfirmed_records"] == 2
        assert not runtime.stop()
        assert runtime.shutdown_resources_released and not leased
        assert runtime.storage_snapshot["sealed_records"] == 0
        assert runtime.closed_raw_witness() is None and not retained
        assert (run / "1.receipt").stat().st_size == 0
        raw = (run / "1.raw").read_bytes()
        assert b"raw UDP\xff" in raw and b"raw TCP\x00" in raw
        assert not (run / "run.closed").exists()
    finally:
        runtime.stop()


def test_native_udp_burst_groups_ready_datagrams_with_exact_bytes_and_bounded_stop(monkeypatch, tmp_path):
    import socket
    from time import monotonic, sleep
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    approval, api, run, leased = _fixture(monkeypatch, tmp_path, with_history=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = SyslogListenerConfig("127.0.0.1", port, False, True)
    revision = desktop.syslog_listener_revision(12, config)
    approval = replace(approval, settings_revision=revision)
    site = run.parents[2]
    retained = []
    handoff = desktop.NativeSyslogDesktopHandoff(
        approval, _native_id(api, site / "static.sqlite3", native=False),
        _native_id(api, site / "history.sqlite3", native=False), retained.append,
        project_after_close=True,
    )
    runtime = desktop.IntegerSyslogDesktopRuntime(
        desktop.TrustedIntegerSyslogDesktopApproval(12, 21, config, revision, handoff),
    )
    address = runtime.start()
    payloads = [b""] + [b"UDP burst " + str(i).encode() + b"\x00\xff" for i in range(1, 40)]
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            for payload in payloads:
                udp.sendto(payload, address)
        deadline = monotonic() + 5
        while runtime.storage_snapshot.get("sealed_records") != len(payloads) and monotonic() < deadline:
            sleep(.01)
        assert runtime.storage_snapshot["sealed_records"] == len(payloads)
        assert runtime.stop() and not leased
        counts = [batch.seal.count for batch in retained]
        assert sum(counts) == len(payloads) and max(counts) <= 12 and len(counts) < len(payloads)
        assert runtime.storage_snapshot["sealed_segments"] == len(counts)
        assert runtime.storage_snapshot["message_payload_bytes"] == sum(map(len,payloads))
        recovered = []
        for batch in retained:
            raw_data = (run/f"{batch.slot.segment_id}.raw").read_bytes()
            receipt = (run/f"{batch.slot.segment_id}.receipt").read_bytes()
            recovered.extend(item.payload for item, _ in segment._decode(batch.slot,batch.seal,raw_data,receipt))
        assert recovered == payloads
        assert [item["sequence"] for item in runtime.readback()] == list(range(1,41))
        assert {item["transport"] for item in runtime.readback()} == {"UDP"}
    finally:
        runtime.stop()


def test_native_tcp_coalesced_frames_hold_original_bytes_across_reconnect(monkeypatch, tmp_path):
    import socket
    from time import monotonic, sleep
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    approval, api, run, leased = _fixture(monkeypatch, tmp_path, with_history=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = SyslogListenerConfig("127.0.0.1", port, True, False)
    revision = desktop.syslog_listener_revision(12, config)
    approval = replace(approval, settings_revision=revision)
    site = run.parents[2]
    retained = []
    handoff = desktop.NativeSyslogDesktopHandoff(
        approval, _native_id(api, site / "static.sqlite3", native=False),
        _native_id(api, site / "history.sqlite3", native=False), retained.append,
        project_after_close=True,
    )
    runtime = desktop.IntegerSyslogDesktopRuntime(
        desktop.TrustedIntegerSyslogDesktopApproval(12, 21, config, revision, handoff),
    )
    address = runtime.start()
    payloads = [b"octet\x00\xff", b"line\xff", *[f"message {i}".encode() for i in range(14)]]
    try:
        with socket.create_connection(address, timeout=2) as tcp:
            wire = str(len(payloads[0])).encode()+b" "+payloads[0]+payloads[1]+b"\r\n\n"
            for payload in payloads[2:]:
                wire += str(len(payload)).encode()+b" "+payload
            tcp.sendall(wire + b"10 truncated")
            deadline = monotonic() + 3
            while runtime.storage_snapshot["sealed_records"] < len(payloads) and monotonic() < deadline:
                sleep(.01)
            assert runtime.storage_snapshot["sealed_records"] == len(payloads)
        with socket.create_connection(address, timeout=2) as reconnect:
            reconnect.sendall(b"reconnect\n")
            payloads.append(b"reconnect")
            deadline = monotonic() + 3
            while runtime.storage_snapshot["sealed_records"] < len(payloads) and monotonic() < deadline:
                sleep(.01)
            assert runtime.storage_snapshot["sealed_records"] == len(payloads)
        assert runtime.stop() and not leased
        counts = [batch.seal.count for batch in retained]
        assert len(counts) < len(payloads) and max(counts) <= 12 and sum(counts) == len(payloads)
        recovered = []
        for batch in retained:
            raw_data = (run/f"{batch.slot.segment_id}.raw").read_bytes()
            receipt = (run/f"{batch.slot.segment_id}.receipt").read_bytes()
            recovered.extend(item.payload for item, _ in segment._decode(batch.slot,batch.seal,raw_data,receipt))
        assert recovered == payloads
        assert [item["sequence"] for item in runtime.readback()] == list(range(1,len(payloads)+1))
        assert {item["transport"] for item in runtime.readback()} == {"TCP"}
    finally:
        runtime.stop()


def test_failed_native_facts_promotion_keeps_repeated_stop_unconfirmed(monkeypatch,tmp_path):
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    approval,api,run,leased=_fixture(monkeypatch,tmp_path,with_history=True)
    config=SyslogListenerConfig("127.0.0.1",15140)
    revision=desktop.syslog_listener_revision(12,config)
    approval=replace(approval,settings_revision=revision)
    site=run.parents[2]
    handoff=desktop.NativeSyslogDesktopHandoff(
        approval,_native_id(api,site/"static.sqlite3",native=False),
        _native_id(api,site/"history.sqlite3",native=False),lambda _:None,
        project_after_close=True,
    )
    runtime=desktop.IntegerSyslogDesktopRuntime(desktop.TrustedIntegerSyslogDesktopApproval(12,21,config,revision,handoff))
    runtime._native.begin()
    runtime._native.admit(site_id=12,run_id=21)
    runtime._native.persist(_env(1,b"original fact"))
    monkeypatch.setattr(runtime._ingress,"stop",lambda **_:True)
    def fail(*_args,**_kwargs):
        raise OSError("test Facts committed before terminal promotion interrupted")
    monkeypatch.setattr(runtime._native,"_promote_collection_task",fail)
    with pytest.raises(OSError,match="terminal promotion interrupted"):
        runtime.stop()
    assert runtime.shutdown_resources_released and not leased
    assert runtime.closed_raw_witness() is not None
    assert not runtime.stop()
    assert not runtime.stop()
    assert runtime.state=="UNAVAILABLE" and runtime.loss_snapshot["failure_code"]=="RAW_STOP_UNCONFIRMED"
    with closing(sqlite3.connect(site/"history.sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM syslog_facts").fetchone()==(1,)
        assert db.execute("SELECT outcome FROM collection_history_index").fetchone()==("RAW_ONLY",)


@pytest.mark.parametrize("real_failure",[False,True])
def test_slow_native_disk_stop_retry_distinguishes_timed_wait_from_actual_receipt_failure(monkeypatch,tmp_path,real_failure):
    import socket
    from threading import Event
    from time import monotonic,sleep
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig

    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    approval,api,run,leased=_fixture(monkeypatch,tmp_path,with_history=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1",0))
        port=probe.getsockname()[1]
    config=SyslogListenerConfig("127.0.0.1",port,True,False)
    revision=desktop.syslog_listener_revision(12,config)
    approval=replace(approval,settings_revision=revision)
    site=run.parents[2]
    handoff=desktop.NativeSyslogDesktopHandoff(
        approval,_native_id(api,site/"static.sqlite3",native=False),
        _native_id(api,site/"history.sqlite3",native=False),lambda _:None,project_after_close=True,
    )
    runtime=desktop.IntegerSyslogDesktopRuntime(desktop.TrustedIntegerSyslogDesktopApproval(12,21,config,revision,handoff))
    entered,release=Event(),Event()
    def delayed_flush(path,payload):
        if path.name=="1.receipt":
            entered.set()
            assert release.wait(3)
            if real_failure:
                raise OSError("synthetic disk receipt flush fails after pending stop")
        api.flush(path,payload)
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=delayed_flush))
    address=runtime.start()
    try:
        with socket.create_connection(address,timeout=2) as first,socket.create_connection(address,timeout=2) as second:
            first.sendall(b"3 one")
            assert entered.wait(2)
            second.sendall(b"3 two")
            deadline=monotonic()+2
            while runtime._ingress._sequence<2 and monotonic()<deadline:sleep(.01)
            assert runtime._ingress._sequence==2
            assert not runtime.stop(timeout=.02)
            assert not runtime.shutdown_resources_released and leased
            assert runtime.loss_snapshot["failure_code"]=="DRAIN_UNCONFIRMED"
            assert not (run/"run.closed").exists()
            release.set()
            stopped=runtime.stop(timeout=3)
        assert runtime.shutdown_resources_released and not leased
        assert runtime.loss_snapshot["drain_timeout_count"]==1
        if real_failure:
            assert not stopped and not runtime.stop()
            assert runtime.loss_snapshot["failure_code"]=="DURABILITY_UNCONFIRMED"
            assert runtime.loss_snapshot["unconfirmed_records"]==2
            assert not (run/"run.closed").exists()
        else:
            assert stopped and runtime.stop()
            assert "failure_code" not in runtime.loss_snapshot
            assert runtime.storage_snapshot["closed"]
            with closing(sqlite3.connect(site/"history.sqlite3")) as db:
                assert db.execute("SELECT count(*) FROM syslog_facts").fetchone()==(2,)
            assert [row["sequence"] for row in runtime.readback()]==[1,2]
    finally:
        release.set()
        runtime.stop(timeout=3)


def test_native_segment_atomic_task_admission_rolls_back_before_raw_allocation(monkeypatch,tmp_path):
    from netconsole.repositories import v2_persistent_collection_tasks as tasks_repo

    approval,api,run,leased=_fixture(monkeypatch,tmp_path,with_history=True)
    transition=tasks_repo._transition_collection_task_in_transaction
    create=rolling._create_file
    task_db=run.parents[2]/"tasks.sqlite3"
    def fail_transition(db,admission,expected,state):
        if state=="RUNNING":
            raise OSError("injected native admission interrupted before commit")
        return transition(db,admission,expected,state)
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12,run_id=21)
        with monkeypatch.context() as patch:
            patch.setattr(tasks_repo,"_transition_collection_task_in_transaction",fail_transition)
            with pytest.raises(OSError,match="interrupted before commit"):
                writer.persist(_env(1,b"no durable admission"))
        assert not list(run.glob("*.raw")) and not list(run.glob("*.receipt"))
        assert not writer.collection_tasks()
        with closing(sqlite3.connect(task_db)) as db:
            for name in ("tasks","sessions","collection_admissions"):
                assert db.execute(f"SELECT count(*) FROM {name}").fetchone()==(0,)
        def create_after_commit(root,path,stack,forbidden):
            if path.name=="1.raw":
                # Independent cold SQLite read: the real Task/session and
                # final RUNNING state must be committed before the first
                # native Raw slot is created.
                with closing(sqlite3.connect(task_db)) as db:
                    row=db.execute("SELECT t.state,a.operation,a.admitted_at_ns,a.started_at_ns,s.task_id,a.task_id "
                        "FROM collection_admissions a JOIN tasks t USING(task_id) JOIN sessions s USING(session_id)").fetchone()
                assert row[:2]==("RUNNING","SYSLOG") and 0<row[2]<=row[3] and row[4]==row[5]
            return create(root,path,stack,forbidden)
        monkeypatch.setattr(rolling,"_create_file",create_after_commit)
        receipt=writer.persist(_env(1,b"exact committed task"))
        assert receipt.sequence==1
        assert writer.close().records==1
    assert not leased and (run/"run.closed").exists()
    with closing(sqlite3.connect(run.parents[2]/"history.sqlite3")) as db:
        assert db.execute("SELECT outcome,fact_count FROM collection_history_index").fetchone()==("RAW_ONLY",1)


def test_closed_raw_task_publication_group_rolls_back_only_failed_group(monkeypatch,tmp_path):
    from netconsole.repositories import v2_persistent_collection_tasks as tasks_repo

    approval,api,run,leased=_fixture(monkeypatch,tmp_path,with_history=True)
    with rolling.open_persistent_syslog_raw_run(approval) as writer:
        writer.admit(site_id=12,run_id=21)
        batches=[writer.persist_batch((_env(i,f"raw {i}".encode()),)) for i in range(1,11)]
        before=writer.collection_tasks()
        fail_task=before[-1]["task_id"]
        commit=tasks_repo._commit_collection_finish
        def fail_second_group(db,site,admission,**kwargs):
            if admission.task_id==fail_task and kwargs["outcome"]=="RAW_ONLY":
                raise OSError("injected terminal group interruption")
            return commit(db,site,admission,**kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(tasks_repo,"_commit_collection_finish",fail_second_group)
            with pytest.raises(OSError,match="group interruption"):
                writer.close()
        assert (run/"run.closed").exists()  # source marker, never independent successful close proof
        assert [row["state"] for row in writer.collection_tasks()]==["RAW_ONLY"]*8+["RUNNING"]*2
        with closing(sqlite3.connect(run.parents[2]/"history.sqlite3")) as db:
            # First bounded group is durable; last group's first update must
            # rollback together with its failing second update.
            assert db.execute("SELECT task_id,outcome FROM collection_history_index ORDER BY task_id").fetchall()==[
                (row["task_id"],"RAW_ONLY") for row in before[:8]]
        with closing(sqlite3.connect(run.parents[2]/"tasks.sqlite3")) as db:
            assert db.execute("SELECT state FROM tasks ORDER BY task_id").fetchall()==[
                (state,) for state in ["RAW_ONLY"]*8+["RUNNING"]*2]
        writer.abort_collection_tasks()
        assert [row["state"] for row in writer.collection_tasks()]==["RAW_ONLY"]*8+["DRAIN_UNCONFIRMED"]*2
    assert not leased
    assert len(list(run.glob("*.raw")))==len(list(run.glob("*.receipt")))==10
    for batch in batches:
        segment_id=batch.slot.segment_id
        assert sha256((run/f"{segment_id}.raw").read_bytes()).hexdigest()==batch.seal.raw_sha256
        assert sha256((run/f"{segment_id}.receipt").read_bytes()).hexdigest()==batch.seal.receipt_sha256


@pytest.mark.parametrize("fault",["raw","mapping","promotion","missing-facts"])
def test_verified_native_facts_group_only_publishes_complete_verified_unit(monkeypatch,tmp_path,fault):
    from netconsole.application.rail_transit import v2_integer_syslog_desktop as desktop
    from netconsole.repositories import v2_persistent_syslog_facts as repo
    approval,api,run,leased=_fixture(monkeypatch,tmp_path,with_history=True)
    site=run.parents[2]
    batches=[]
    handoff=desktop._NativeRunHandoff(desktop.NativeSyslogDesktopHandoff(
        approval,_native_id(api,site/"static.sqlite3",native=False),
        _native_id(api,site/"history.sqlite3",native=False),batches.append,project_after_close=True))
    handoff.begin()
    handoff.admit(site_id=12,run_id=21)
    for seq in range(1,9):
        handoff.persist(_env(seq,f"<34>Dec 22 12:00:00 host event-{seq}".encode()))
    raw_before={path:path.read_bytes() for path in run.glob("*.raw")}
    receipt_before={path:path.read_bytes() for path in run.glob("*.receipt")}
    with monkeypatch.context() as patch:
        if fault=="raw":
            publish=desktop.publish_closed_syslog_history_group
            def corrupt_last(approvals):
                if approvals[-1].slot.segment_id==8:
                    path=run/"8.raw"
                    path.write_bytes(raw_before[path]+b"fixture corruption")
                    try: return publish(approvals)
                    finally: path.write_bytes(raw_before[path])
                return publish(approvals)
            patch.setattr(desktop,"publish_closed_syslog_history_group",corrupt_last)
        elif fault=="mapping":
            mapping=repo._map_approved_static
            def fail_last(base,db,**kwargs):
                if base[0][4]==8:
                    raise OSError("fixture second group mapping interruption")
                return mapping(base,db,**kwargs)
            patch.setattr(repo,"_map_approved_static",fail_last)
        elif fault=="missing-facts":
            promote=handoff._promote_collection_group
            def missing_last(entries):
                if entries[-1][1].slot.segment_id==8:
                    db_path=site/"history.sqlite3"
                    with closing(sqlite3.connect(db_path)) as db, db:
                        missing=db.execute("SELECT * FROM syslog_facts WHERE sequence=8").fetchone()
                        db.execute("DELETE FROM syslog_facts WHERE sequence=8")
                    try: return promote(entries)
                    finally:
                        with closing(sqlite3.connect(db_path)) as db, db:
                            db.execute("INSERT INTO syslog_facts VALUES ("+",".join("?" for _ in missing)+")",missing)
                return promote(entries)
            patch.setattr(handoff,"_promote_collection_group",missing_last)
        else:
            from netconsole.repositories import v2_persistent_collection_tasks as tasks_repo
            promote=tasks_repo._commit_collection_finish
            def fail_last_second_group(db,current,admission,**kwargs):
                if kwargs["outcome"]=="OBSERVED" and kwargs["raw_locator"].endswith("/8.raw"):
                    raise OSError("fixture after committed Facts, during second Tasks group")
                return promote(db,current,admission,**kwargs)
            patch.setattr(tasks_repo,"_commit_collection_finish",fail_last_second_group)
        with pytest.raises((ValueError,OSError)):
            handoff.finish(clean=True)
    assert handoff.stop_failed and not leased
    assert handoff.confirmed_fact_count==4
    assert [row["state"] for row in handoff.collection_tasks()]==["COMPLETED"]*4+["RAW_ONLY"]*4
    with closing(sqlite3.connect(site/"history.sqlite3")) as db:
        facts=db.execute("SELECT sequence FROM syslog_facts ORDER BY sequence").fetchall()
        assert facts==[(i,) for i in range(1,9 if fault in {"promotion","missing-facts"} else 5)]
        assert db.execute("SELECT outcome FROM collection_history_index ORDER BY task_id").fetchall()==[("OBSERVED",)]*4+[("RAW_ONLY",)]*4
    # The unknown second group is still independently recoverable under the
    # original closed run/segment evidence; not a guessed source mapping.
    approvals=tuple(handoff._history_approval(batch) for batch in batches[4:])
    with pytest.raises(ValueError,match="contiguous|identities"):
        history.publish_closed_syslog_history_group((approvals[0],approvals[0]))
    with pytest.raises(ValueError,match="contiguous"):
        history.publish_closed_syslog_history_group((approvals[0],approvals[2]))
    with pytest.raises(ValueError,match="bound"):
        history.publish_closed_syslog_history_group(approvals+(approvals[-1],))
    verified=history.publish_closed_syslog_history_group(approvals)
    assert tuple(row[0].sequence for row in verified)==(5,6,7,8)
    assert history.publish_closed_syslog_history_group(approvals)==verified
    for permit,rows in zip(approvals,verified,strict=True):
        assert history.read_closed_syslog_history(permit)==rows
    assert all(path.read_bytes()==contents for path,contents in raw_before.items())
    assert all(path.read_bytes()==contents for path,contents in receipt_before.items())


def assert_synthetic_syslog_raw_hashes(directory, payloads, *, expected_runs=None):
    """Check original SHA values in an isolated synthetic runtime fixture."""
    from collections import Counter
    from hashlib import sha256
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
        if expected_runs is not None:
            assert db.execute("SELECT count(DISTINCT run_id) FROM syslog_facts").fetchone() == (expected_runs,)
        assert Counter(row[0] for row in db.execute("SELECT raw_sha256 FROM syslog_facts")) == Counter(
            sha256(payload).hexdigest() for payload in payloads)


def set_synthetic_syslog_ambiguous_source(directory):
    """Fault fixture: two addresses claim one source, without changing local source."""
    with closing(sqlite3.connect(directory / "static.sqlite3")) as db, db:
        db.execute("UPDATE management_addresses SET address='127.0.0.3' WHERE address_id IN (21,23)")


def synthetic_syslog_task_rows(directory, *, failed=False):
    """Read exact persisted synthetic task history rows for cold-runtime tests."""
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db:
        if failed:
            return db.execute("SELECT task_id FROM collection_history_index WHERE operation='SYSLOG' AND outcome='FAILED'").fetchone()
        return db.execute("SELECT task_id,raw_locator FROM collection_history_index WHERE operation='SYSLOG' ORDER BY task_id").fetchall()


def synthetic_syslog_admission_state(directory):
    with closing(sqlite3.connect(directory / "tasks.sqlite3")) as db:
        return db.execute("SELECT ca.task_id,ca.session_id,t.state FROM collection_admissions ca JOIN tasks t USING(task_id) WHERE ca.operation='SYSLOG'").fetchone()


def synthetic_syslog_task_state(directory, task):
    with closing(sqlite3.connect(directory / "tasks.sqlite3")) as db:
        return db.execute("SELECT state FROM tasks WHERE task_id=?", (task,)).fetchone()[0]


def set_synthetic_syslog_history_stamp(directory, task, *, stamp=None):
    """Isolated corruption/restoration fixture for cross-domain prefix proof."""
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db, db:
        prior, = db.execute("SELECT observed_at_ns FROM collection_history_index WHERE task_id=?", (task,)).fetchone()
        db.execute("UPDATE collection_history_index SET observed_at_ns=? WHERE task_id=?", (prior+1 if stamp is None else stamp, task))
        return prior
