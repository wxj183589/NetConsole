from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_stopped_site_copy as copy_product
from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as collector
from netconsole.application.rail_transit import v2_stopped_site_copy_adapter as copy_adapter
from netconsole.backend import v2_product_stopped_site_copy as product_copy
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories import v2_integer_site_copy_read as copy_read
from netconsole.repositories import v2_integer_site_copy_source as copy_source
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory

_SITE_ID = (1 << 53) + 100
_DESTINATION_VOLUME = "00000000000000ab"
_DESTINATION_FILE = "ab" * 16


class _SyntheticNative:
    """Checks calls and supplies read paths; not Windows sharing/ACL proof."""

    def __init__(self):
        self.opened = []

    def open_checked(self, path, held, *, directory, read_control, snapshot_reader):
        assert read_control and snapshot_reader is not directory
        assert path.is_dir() if directory else path.is_file()
        if path.is_symlink():
            raise ValueError("synthetic reparse point rejected")
        self.opened.append(path)
        handle = path if directory else held.enter_context(path.open("rb"))
        return handle, SimpleNamespace(volume=int(_DESTINATION_VOLUME, 16), file_id=b"\x11" * 16)

    @staticmethod
    def snapshot_length(handle, limit):
        length = handle.seek(0, 2)
        handle.seek(0)
        if length > limit:
            raise ValueError("synthetic file size excess")
        return length

    @staticmethod
    def snapshot_chunks(handle, length):
        while length:
            chunk = handle.read(min(length, 37))
            assert chunk
            yield chunk
            length -= len(chunk)


def _wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _directory_rows(directory):
    rows = []
    for path in sorted(directory.rglob("*")):
        item = {"path": path.relative_to(directory).as_posix()}
        if not path.is_dir():
            raw = path.read_bytes()
            item.update({"bytes": len(raw), "sha256": sha256(raw).hexdigest()})
        rows.append(item)
    return rows


def _manifest(directory):
    return {
        "kind": "netconsole-v2-stopped-site-copy",
        "schema": 1,
        "site_schema": foundation._SCHEMA_VERSION,
        "site_id": str(_SITE_ID),
        "source_volume_id": "00000000000000cd",
        "source_file_id": "cd" * 16,
        "entries": _directory_rows(directory),
    }


@pytest.fixture
def copied_site(tmp_path, monkeypatch):
    original = tmp_path / "_runs" / "copy" / "source"
    original.mkdir(parents=True)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    site = foundation.initialize_integer_site(original, _SITE_ID)
    device_id = site.register_device("Copied switch", kind="switch")
    with closing(site._open("history", writable=True)) as db, db:
        db.execute(
            "INSERT INTO device_events (device_id,session_id,observed_at_ns,event_kind) VALUES (?,?,?,?)",
            (device_id, 8, 12, "link-event"),
        )
    (site.directory / "raw" / "capture.sealed").write_bytes(b"test evidence")
    (site.directory / "archive" / "empty").mkdir()
    destination = tmp_path / "copied-site"
    shutil.copytree(site.directory, destination)
    body = _manifest(site.directory)
    raw = _wire(body)
    enrolled = copy_read.TrustedStoppedSiteCopyEnrollment(
        destination, _SITE_ID, _DESTINATION_VOLUME, _DESTINATION_FILE, sha256(raw).hexdigest(),
    )
    native = _SyntheticNative()

    @contextmanager
    def pin(directory: Path):
        assert directory == destination
        with ExitStack() as held:
            yield SimpleNamespace(
                canonical_root=directory, volume_id=_DESTINATION_VOLUME, file_id=_DESTINATION_FILE,
                api=native, acl=SimpleNamespace(check=lambda handle, protected: None), held=held,
            )

    monkeypatch.setattr(copy_read, "pin_persistent_windows_root", pin)
    return enrolled, body, raw, device_id, native


def test_copy_reads_original_integer_catalog_history_and_raw_without_writes(copied_site):
    enrolled, body, raw, device_id, native = copied_site

    with copy_read.open_verified_stopped_site_copy(enrolled, raw) as scope:
        assert scope.site_id == _SITE_ID and scope.directory == enrolled.directory
        devices = IntegerCatalog(scope).list_devices()
        assert [(device.device_id, device.name) for device in devices.items] == [(device_id, "Copied switch")]
        with closing(scope._open("history")) as db:
            assert db.execute(
                "SELECT device_id,session_id,observed_at_ns,event_kind FROM device_events"
            ).fetchall() == [(device_id, 8, 12, "link-event")]
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                db.execute("DELETE FROM device_events")
        assert enrolled.directory / "raw" / "capture.sealed" in native.opened
    assert not scope.active()
    with pytest.raises(ValueError, match="no longer|not active"):
        scope._open("static")
    assert _directory_rows(enrolled.directory) == body["entries"]


@pytest.mark.parametrize("unexpected", ["history.sqlite3-wal", "raw/other.capture", "archive/empty/extra"])
def test_copy_refuses_unmanifested_child(copied_site, unexpected):
    enrolled, _, raw, _, _ = copied_site
    (enrolled.directory / unexpected).write_bytes(b"unverified")
    with pytest.raises(ValueError, match="unexpected child"):
        with copy_read.open_verified_stopped_site_copy(enrolled, raw):
            pytest.fail("unverified copy opened")


def test_copy_refuses_even_equal_length_raw_tampering(copied_site):
    enrolled, _, raw, _, _ = copied_site
    (enrolled.directory / "raw" / "capture.sealed").write_bytes(b"test replaced")
    with pytest.raises(ValueError, match="file digest"):
        with copy_read.open_verified_stopped_site_copy(enrolled, raw):
            pytest.fail("changed copy opened")


@pytest.mark.parametrize("alias", ["raw/../outside", "raw/C:alias", "raw/CON.txt", "raw/capture.sealed."])
def test_copy_refuses_unsafe_windows_paths_before_open(copied_site, alias):
    enrolled, body, _, _, native = copied_site
    body["entries"].append({"path": alias})
    raw = _wire(body)
    enrolled = replace(enrolled, approved_manifest_sha256=sha256(raw).hexdigest())
    with pytest.raises(ValueError, match="unsafe Windows path"):
        with copy_read.open_verified_stopped_site_copy(enrolled, raw):
            pytest.fail("unsafe copy opened")
    assert native.opened == []


def test_copy_refuses_recomputed_manifest_without_external_pin(copied_site):
    enrolled, body, _, _, native = copied_site
    body["source_file_id"] = "de" * 16
    with pytest.raises(ValueError, match="manifest pin mismatch"):
        with copy_read.open_verified_stopped_site_copy(enrolled, _wire(body)):
            pytest.fail("self-asserted manifest authorized the copied site")
    assert native.opened == []


def test_copy_refuses_wrong_destination_native_identity(copied_site):
    enrolled, _, raw, _, native = copied_site
    enrolled = replace(enrolled, destination_file_id="ef" * 16)
    with pytest.raises(ValueError, match="approved native directory"):
        with copy_read.open_verified_stopped_site_copy(enrolled, raw):
            pytest.fail("wrong destination opened")
    assert native.opened == []


def test_copy_refuses_case_insensitive_duplicate_paths(copied_site):
    enrolled, body, _, _, native = copied_site
    body["entries"].append({"path": "raw/CAPTURE.SEALED"})
    raw = _wire(body)
    enrolled = replace(enrolled, approved_manifest_sha256=sha256(raw).hexdigest())
    with pytest.raises(ValueError, match="duplicate, alias"):
        with copy_read.open_verified_stopped_site_copy(enrolled, raw):
            pytest.fail("aliased copy opened")
    assert native.opened == []


def _seed_copy_reader_http_fixture(source, *, quick_ping_fault=None):
    """Prepare management address and indexed History in the stopped-source fixture."""
    from test_v2_persistent_history_index import _hb

    with closing(sqlite3.connect(source.directory / "static.sqlite3")) as db, db:
        device = db.execute("SELECT device_id FROM devices").fetchone()[0]
        db.execute("INSERT INTO management_addresses(address_id,device_id,role,address) VALUES (?,?,?,?)",
                   (2, device, "PRIMARY", "192.0.2.9"))
    with closing(sqlite3.connect(source.directory / "history.sqlite3")) as db, db:
        db.execute(foundation._HEARTBEAT_FACTS_DDL)
        db.execute(foundation._HEARTBEAT_HISTORY_RANGE_DDL)
        db.executemany("INSERT INTO heartbeat_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            _hb(10, 1, "2026-12-22T08:00:00.000+08:00", site=source.site_id),
            _hb(10, 2, "2026-12-22T00:10:00.000+00:00", site=source.site_id),
        ])
    with closing(sqlite3.connect(source.directory / "history.sqlite3")) as db, db:
        db.execute(foundation._SYSLOG_FACTS_DDL)
        db.execute(foundation._SYSLOG_BY_SEGMENT_DDL)
        timestamp = 1797897600000000000
        db.executemany("INSERT INTO syslog_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (11, 12, seq, 13, 1, transport, "192.0.2.10" if seq == 8 else "192.0.2.9", 514, timestamp + offset,
             24, "a"*64, "c"*64, "fixture", "PARSED", "RFC5424", 14, message,
             "2026-12-22T08:00:00+08:00", "2026-12-22T08:00:00+08:00", mapped_device, address, state)
            for seq, offset, transport, message, mapped_device, address, state in [
                (1, 0, "TCP", "ordinary log", device, 2, "MAPPED"),
                (2, 0, "UDP", "unclassified radio text", device, 2, "MAPPED"),
                (3, 1, "UDP", "other address", device, 3, "MAPPED"),
                (4, 2, "UDP", "unmapped", None, None, "UNMAPPED"),
                (5, 100, "TCP", "outside window", device, 2, "MAPPED"),
                (6, 2, "TCP", "second unmapped", None, None, "UNMAPPED"),
                (7, 3, "UDP", "ambiguous", None, None, "AMBIGUOUS"),
                (8, 3, "TCP", "different source", None, None, "UNMAPPED"),
                (9, 100, "TCP", "unmapped outside window", None, None, "UNMAPPED"),
            ]
        ])
    # The manifest independently binds this synthetic completed Tasks/History pair.
    with closing(sqlite3.connect(source.directory / "tasks.sqlite3")) as db, db:
        db.execute(foundation._QUICK_PING_ADMISSION_DDL)
        db.execute("INSERT INTO tasks(task_id,state) VALUES (?,?)",
                   (110, "DISPATCH_CLAIMED" if quick_ping_fault == "pending" else "COMPLETED"))
        db.execute("INSERT INTO sessions(session_id,task_id,source_id,generation_id) VALUES (?,?,?,?)",
                   (10, 110, 3, 4))
        db.execute("INSERT INTO quick_ping_admissions VALUES (?,?,?,?,?)", (9, 10, device, 2, "PRIMARY"))
    with closing(sqlite3.connect(source.directory / "history.sqlite3")) as db, db:
        db.execute(foundation._QUICK_PING_FACTS_DDL)
        db.execute(foundation._QUICK_PING_HISTORY_RANGE_DDL)
        rows = [(10, seq, source.site_id, 110, 3, 4, device, 2, "PRIMARY",
                 f"2026-12-22T00:10:00.00{seq}+00:00", "REPLY" if seq != 1 else "NO_REPLY",
                 0.0 if seq != 1 else None, sha256(f"copy-qp:{seq}".encode()).hexdigest(), "c"*64, "a"*32)
                for seq in range(3)]
        if quick_ping_fault == "missing-probe":
            rows.pop()
        elif quick_ping_fault in {"site", "address", "role", "device", "launch", "task", "receipt"}:
            pos, value = {
                "site": (2, source.site_id + 1), "address": (7, 3), "role": (8, "BACKUP"),
                "device": (6, device + 1), "launch": (14, "b"*32), "task": (3, 111),
                "receipt": (12, rows[0][12]),
            }[quick_ping_fault]
            rows[1] = (*rows[1][:pos], value, *rows[1][pos + 1:])
        db.executemany("INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return device

def test_copy_refuses_wrong_sqlite_site_even_with_verified_bytes(copied_site):
    enrolled, body, _, _, _ = copied_site
    with closing(sqlite3.connect(enrolled.directory / "history.sqlite3")) as db, db:
        db.execute("UPDATE site_meta SET site_id = ?", (_SITE_ID + 1,))
    body["entries"] = _directory_rows(enrolled.directory)
    raw = _wire(body)
    enrolled = replace(enrolled, approved_manifest_sha256=sha256(raw).hexdigest())
    with pytest.raises(ValueError, match="database identity mismatch"):
        with copy_read.open_verified_stopped_site_copy(enrolled, raw):
            pytest.fail("mixed-site copy opened")


def test_copy_no_wal_header_even_without_sidecars(copied_site):
    enrolled, body, _, _, _ = copied_site
    database = enrolled.directory / "history.sqlite3"
    original = database.read_bytes()
    database.write_bytes(original[:18] + b"\x02\x02" + original[20:])
    body["entries"] = _directory_rows(enrolled.directory)
    raw = _wire(body)
    enrolled = replace(enrolled, approved_manifest_sha256=sha256(raw).hexdigest())
    with pytest.raises(ValueError, match="rollback-format SQLite"):
        with copy_read.open_verified_stopped_site_copy(enrolled, raw):
            pytest.fail("uncheckpointed copy opened")
    assert not list(enrolled.directory.glob("history.sqlite3-*"))


@pytest.fixture
def stopped_source(copied_site, monkeypatch):
    enrolled, _, _, _, _ = copied_site
    directory = enrolled.directory
    (directory / copy_source._GUARD).touch()
    source = copy_source.TrustedStoppedSiteCopySource(
        directory, _SITE_ID, _DESTINATION_VOLUME, "cd" * 16, "11" * 16,
    )
    events = []
    native = _SyntheticNative()

    @contextmanager
    def pin(path):
        assert path == directory
        assert events == ["stop-held"]
        with ExitStack() as held:
            events.append("native-held")
            yield SimpleNamespace(
                canonical_root=path, volume_id=_DESTINATION_VOLUME, file_id=source.source_file_id,
                api=native, acl=SimpleNamespace(check=lambda handle, protected: None), held=held,
            )
        events.append("native-released")

    lifecycle = copy_source.StoppedSiteCopyLifecycle(
        source,
        stop=lambda: events.append("stop-held") or True,
        drain=lambda: True,
        close=lambda: True,
        release=lambda: events.append("stop-released") or True,
    )

    monkeypatch.setattr(copy_source, "pin_persistent_windows_root", pin)
    return source, lifecycle, events, native


def test_stopped_lifecycle_blocks_new_task_and_collector_writers(stopped_source):
    source, _, _, _ = stopped_source
    calls = []
    lifecycle = copy_source.StoppedSiteCopyLifecycle(
        source,
        stop=lambda: calls.append("stop") or True,
        drain=lambda: calls.append("drain") or True,
        close=lambda: calls.append("close") or True,
        release=lambda: calls.append("release") or True,
    )

    with lifecycle.writer("task"), lifecycle.writer("collector"):
        pass
    with lifecycle.hold_stopped_owner() as evidence:
        assert evidence == copy_source.HeldStoppedOwnerEvidence(
            source.site_id, source.source_volume_id, source.source_file_id,
        )
        for kind in ("task", "collector"):
            with pytest.raises(RuntimeError, match="not accepting writers"):
                with lifecycle.writer(kind):
                    pytest.fail("new writer entered a stopped site")
    assert calls == ["stop", "drain", "close", "release"]
    with lifecycle.writer("task"):
        pass


def test_stopped_lifecycle_never_issues_evidence_before_close(stopped_source):
    source, _, _, native = stopped_source
    calls = []
    lifecycle = copy_source.StoppedSiteCopyLifecycle(
        source,
        stop=lambda: calls.append("stop") or True,
        drain=lambda: True,
        close=lambda: False,
        release=lambda: calls.append("release") or True,
    )

    with pytest.raises(RuntimeError, match="close is unconfirmed"):
        with copy_source.prepare_stopped_site_copy(source, lifecycle):
            pytest.fail("unclosed owner received copy evidence")
    assert native.opened == [] and calls == ["stop"]


def test_held_source_plan_round_trips_to_the_formal_read_only_copy_reader(stopped_source, monkeypatch):
    source, lifecycle, events, native = stopped_source
    before = _directory_rows(source.directory)
    destination = source.directory.with_name("roundtrip-copy")
    with copy_source.prepare_stopped_site_copy(source, lifecycle) as plan:
        assert events == ["stop-held", "native-held"]
        assert native.opened[0] == source.directory / copy_source._GUARD
        assert plan.manifest_sha256 == sha256(plan.manifest).hexdigest()
        assert plan.total_payload_bytes == sum(row.get("bytes", 0) for row in before)
        shutil.copytree(plan.directory, destination, ignore=shutil.ignore_patterns(copy_source._GUARD))
    assert events == ["stop-held", "native-held", "native-released", "stop-released"]
    assert _directory_rows(source.directory) == before

    @contextmanager
    def pin(path):
        assert path == destination
        with ExitStack() as held:
            yield SimpleNamespace(
                canonical_root=path, volume_id=_DESTINATION_VOLUME, file_id=_DESTINATION_FILE,
                api=_SyntheticNative(), acl=SimpleNamespace(check=lambda handle, protected: None), held=held,
            )

    monkeypatch.setattr(copy_read, "pin_persistent_windows_root", pin)
    approved_destination = copy_read.TrustedStoppedSiteCopyEnrollment(
        destination, _SITE_ID, _DESTINATION_VOLUME, _DESTINATION_FILE, plan.manifest_sha256,
    )
    with copy_read.open_verified_stopped_site_copy(approved_destination, plan.manifest) as scope:
        assert IntegerCatalog(scope).list_devices().items[0].name == "Copied switch"
        with closing(scope._open("history")) as db:
            assert db.execute("SELECT event_kind FROM device_events").fetchone() == ("link-event",)
    assert _directory_rows(destination) == [row for row in before if row["path"] != copy_source._GUARD]


@pytest.mark.parametrize("bad_proof", [False, None, copy_source.HeldStoppedOwnerEvidence(2, "ab" * 8, "cd" * 16)])
def test_source_without_positive_bound_stop_does_not_open_native_root(stopped_source, bad_proof):
    source, _, events, native = stopped_source
    lifecycle = copy_source.StoppedSiteCopyLifecycle(
        source,
        stop=lambda: bad_proof,
        drain=lambda: True,
        close=lambda: True,
        release=lambda: True,
    )

    with pytest.raises(RuntimeError, match="stop is unconfirmed"):
        with copy_source.prepare_stopped_site_copy(source, lifecycle):
            pytest.fail("copy plan produced without source stop")
    assert events == [] and native.opened == []


def test_wrong_source_guard_denies_the_plan(stopped_source):
    source, lifecycle, _, native = stopped_source
    source = replace(source, approved_guard_file_id="ef" * 16)
    with pytest.raises(ValueError, match="guard differs"):
        with copy_source.prepare_stopped_site_copy(source, lifecycle):
            pytest.fail("copy plan produced without approved guard")
    assert native.opened == [source.directory / copy_source._GUARD]


def test_stopped_source_with_foreign_key_violation_is_not_certified(stopped_source):
    source, lifecycle, _, _ = stopped_source
    with closing(sqlite3.connect(source.directory / "tasks.sqlite3")) as db, db:
        db.execute(
            "INSERT INTO sessions (session_id,task_id,source_id,generation_id) VALUES (1,123,1,1)"
        )
    with pytest.raises(ValueError, match="foreign-key violation"):
        with copy_source.prepare_stopped_site_copy(source, lifecycle):
            pytest.fail("copy plan produced for inconsistent source")


def test_source_refuses_unexpected_wal_sidecar_before_yield(stopped_source):
    source, lifecycle, _, _ = stopped_source
    (source.directory / "tasks.sqlite3-wal").write_bytes(b"test WAL marker")
    with pytest.raises(ValueError, match="unexpected child"):
        with copy_source.prepare_stopped_site_copy(source, lifecycle):
            pytest.fail("copy plan produced with unresolved WAL")


@pytest.fixture
def copy_destination(stopped_source, monkeypatch):
    source, lifecycle, events, _ = stopped_source
    parent = source.directory.with_name("independent-copy-parent")
    parent.mkdir()
    approval = copy_product.TrustedNewSiteCopyDestination(parent, "copied", _DESTINATION_VOLUME, "ef" * 16)

    class NativeCopyFake(_SyntheticNative):
        @staticmethod
        def identity(path):
            return SimpleNamespace(
                volume=int(_DESTINATION_VOLUME, 16), file_id=path.stat().st_ino.to_bytes(16, "little"),
            )

        def open_checked(self, path, held, **kwargs):
            handle, _ = super().open_checked(path, held, **kwargs)
            return handle, self.identity(path)

        def create_empty_raw_slot(self, path, held):
            handle = held.enter_context(path.open("xb+"))
            return handle, self.identity(path)

    native = NativeCopyFake()
    acl = SimpleNamespace(check=lambda handle, protected: None)

    @contextmanager
    def pin(path):
        assert path == parent
        with ExitStack() as held:
            yield HeldPrivateWindowsDirectory(path, native, acl, held, _DESTINATION_VOLUME, "ef" * 16)

    def rename_no_replace(original, target):
        copy_product._require_absent(target)
        original.rename(target)

    def write(handle, chunks):
        for chunk in chunks:
            handle.write(chunk)
        handle.flush()

    monkeypatch.setattr(copy_product, "pin_operator_private_windows_profile", pin)
    monkeypatch.setattr(copy_product, "_rename_no_replace", rename_no_replace)
    monkeypatch.setattr(copy_product, "_write_and_flush_new_file", write)
    return source, lifecycle, events, approval, native, acl, rename_no_replace


def test_actual_site_copy_reopens_complete_integer_business_data(copy_destination, monkeypatch):
    source, lifecycle, events, approval, native, acl, _ = copy_destination
    for layer in ("facts", "derived", "archive"):
        (source.directory / layer / f"{layer}.sample").write_bytes(layer.encode())
    old_marker = _wire({
        "kind": "netconsole-v2-site-ready", "schema": 1, "site_schema": foundation._SCHEMA_VERSION,
        "profile": "integer-v2", "state": "READY", "site_id": str(_SITE_ID), "root_volume_id": _DESTINATION_VOLUME,
        "root_file_id": "f0" * 16, "static_snapshot_sha256": "a1" * 32, "primary_ready_marker_sha256": "b2" * 32,
    })
    (source.directory / copy_source._ADDITIVE_READY).write_bytes(old_marker)
    source = replace(source, approved_additive_marker_sha256=sha256(old_marker).hexdigest())
    before = _directory_rows(source.directory)
    result = copy_product.copy_stopped_site(source, approval, lifecycle)

    assert events == ["stop-held", "native-held", "native-released", "stop-released"]
    assert result.directory == approval.parent / approval.name and result.site_id == _SITE_ID
    assert result.excluded_source_controls == (copy_source._GUARD, copy_source._ADDITIVE_READY)
    assert _directory_rows(source.directory) == before
    assert _directory_rows(result.directory) == [
        row for row in before if row["path"] not in result.excluded_source_controls
    ]
    assert [path.name for path in approval.parent.iterdir()] == [approval.name]

    @contextmanager
    def pin(path):
        assert path == approval.parent
        with ExitStack() as held:
            yield HeldPrivateWindowsDirectory(
                path, native, acl, held, result.destination_volume_id, approval.approved_parent_file_id,
            )

    monkeypatch.setattr(copy_read, "pin_persistent_windows_root", pin)
    enrollment = copy_read.TrustedStoppedSiteCopyEnrollment(
        result.directory, result.site_id, result.destination_volume_id, result.destination_file_id, result.manifest_sha256,
        approved_destination_parent_file_id=approval.approved_parent_file_id,
    )
    for changed in (
        replace(enrollment, approved_destination_parent_file_id="ff"*16),
        replace(enrollment, destination_file_id="ff"*16),
    ):
        with pytest.raises(ValueError, match="differs from the .*approved native directory"):
            with copy_read.open_verified_stopped_site_copy(changed, result.manifest):
                pytest.fail("mismatched copied site identity accepted")
    with copy_read.open_verified_stopped_site_copy(enrollment, result.manifest) as scope:
        assert IntegerCatalog(scope).list_devices().items[0].name == "Copied switch"
        with closing(scope._open("history")) as db:
            assert db.execute("SELECT event_kind FROM device_events").fetchone() == ("link-event",)
    (result.directory / copy_source._ADDITIVE_READY).write_bytes(old_marker)
    with pytest.raises(ValueError, match="unexpected child"):
        with copy_read.open_verified_stopped_site_copy(enrollment, result.manifest):
            pytest.fail("original READY authority was accepted in copied site")


def test_actual_copy_preserves_preexisting_target_before_touching_source(copy_destination):
    source, lifecycle, events, approval, _, _, _ = copy_destination
    existing = approval.parent / approval.name
    existing.mkdir()
    (existing / "keep.txt").write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        copy_product.copy_stopped_site(source, approval, lifecycle)
    assert events == []
    assert _directory_rows(existing) == [
        {"path": "keep.txt", "bytes": 4, "sha256": sha256(b"keep").hexdigest()}
    ]
    assert list(approval.parent.iterdir()) == [existing]


def test_copy_directory_no_replace_rejects_racing_destination(copy_destination, monkeypatch):
    source, lifecycle, _, approval, _, _, rename_no_replace = copy_destination
    target = approval.parent / approval.name

    def race(original, destination):
        assert destination == target
        target.mkdir()
        (target / "keep").write_bytes(b"existing")
        rename_no_replace(original, destination)

    monkeypatch.setattr(copy_product, "_rename_no_replace", race)
    with pytest.raises(FileExistsError):
        copy_product.copy_stopped_site(source, approval, lifecycle)
    assert (target / "keep").read_bytes() == b"existing"
    [stage] = [path for path in approval.parent.iterdir() if path != target]
    assert not (stage / "ready").exists()


def test_copy_never_publishes_ready_if_native_target_content_changed(copy_destination, monkeypatch):
    source, lifecycle, _, approval, _, _, rename_no_replace = copy_destination
    target = approval.parent / approval.name

    def corrupt(original, destination):
        rename_no_replace(original, destination)
        assert destination == target
        (target / "raw" / "capture.sealed").write_bytes(b"test replaced")

    monkeypatch.setattr(copy_product, "_rename_no_replace", corrupt)
    with pytest.raises(ValueError, match="file digest"):
        copy_product.copy_stopped_site(source, approval, lifecycle)
    assert target.is_dir() and not (target / "ready").exists()


def test_copy_ready_failure_keeps_target_and_evidence_unready(copy_destination, monkeypatch):
    source, lifecycle, _, approval, _, _, rename_no_replace = copy_destination
    target = approval.parent / approval.name

    def fail_ready(original, destination):
        if destination == target / "ready":
            raise PermissionError("synthetic publication interruption")
        rename_no_replace(original, destination)

    monkeypatch.setattr(copy_product, "_rename_no_replace", fail_ready)
    with pytest.raises(PermissionError, match="publication interruption"):
        copy_product.copy_stopped_site(source, approval, lifecycle)
    assert (target / "history.sqlite3").is_file() and not (target / "ready").exists()
    assert len(list(approval.parent.glob(".*.ready"))) == 1


def test_copy_refuses_unapproved_original_additive_marker(copy_destination):
    source, lifecycle, _, approval, _, _, _ = copy_destination
    (source.directory / copy_source._ADDITIVE_READY).write_bytes(b"unexpected source marker")
    with pytest.raises(ValueError, match="not independently approved"):
        copy_product.copy_stopped_site(source, approval, lifecycle)
    assert list(approval.parent.iterdir()) == []


def test_copy_rejects_a_substituted_ready_identity_even_if_empty(copy_destination, monkeypatch):
    source, lifecycle, _, approval, _, _, rename_no_replace = copy_destination
    target = approval.parent / approval.name

    def substitute_ready(original, destination):
        if destination == target / "ready":
            original.rename(approval.parent / "stale-ready-evidence")
            original.touch()
        rename_no_replace(original, destination)

    monkeypatch.setattr(copy_product, "_rename_no_replace", substitute_ready)
    with pytest.raises(ValueError, match="READY identity is unconfirmed"):
        copy_product.copy_stopped_site(source, approval, lifecycle)
    assert (approval.parent / "stale-ready-evidence").is_file() and target.is_dir()


_WINDOWS_NATIVE_COPY = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("NETCONSOLE_TEST_WINDOWS_STOPPED_SITE_COPY") != "1",
    reason="requires opt-in Windows NTFS stopped-site copy TEST",
)


@pytest.fixture
def protected_windows_copy(tmp_path_factory, monkeypatch):
    """Bind an isolated TEST catalog and disposable CONTROL to real NTFS checks.

    Production role admission still rejects these paths. The test substitutes
    only the isolated root providers, never a native file/lock/rename operation.
    """
    from test_windows_bundled_fping_heartbeat import _set_owner_private_acl

    from netconsole.core.test_storage import safe_path
    from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
    from netconsole.storage.v2_windows_capture_probe import _Win32

    base = tmp_path_factory.mktemp("c").resolve()
    catalog_root = base / "_runs" / "s" / "r"
    destination_parent = base / "control"
    for role in (catalog_root, destination_parent):
        role.mkdir(parents=True)
        _set_owner_private_acl(role)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: base)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    site = foundation.initialize_integer_site(catalog_root, _SITE_ID)
    device_id = site.register_device("Native copied switch", kind="switch")
    with closing(site._open("history", writable=True)) as db, db:
        db.execute(
            "INSERT INTO device_events (device_id,session_id,observed_at_ns,event_kind) VALUES (?,?,?,?)",
            (device_id, 8, 12, "native-link-event"),
        )
    (site.directory / copy_source._GUARD).touch()
    (site.directory / "raw" / "session.raw").write_bytes(b"native copy chunk " * 12288)
    for layer in ("facts", "derived", "archive"):
        (site.directory / layer / f"{layer}.sample").write_bytes(layer.encode())
    (site.directory / "archive" / "empty").mkdir()
    api, acl = _Win32(), _PrivateCaptureAcl()
    target = destination_parent / "copy"

    @contextmanager
    def pin_fixture_directory(directory):
        assert directory in {catalog_root, site.directory, destination_parent, target}
        assert safe_path(directory) == directory
        protected = destination_parent if directory in {destination_parent, target} else catalog_root
        with ExitStack() as held:
            volume = None
            for path in (*reversed(directory.parents), directory):
                owned = path.is_relative_to(protected)
                handle, identity = api.open_checked(path, held, directory=True, read_control=owned)
                if volume is None:
                    api._require_local_ntfs(directory.anchor, handle)
                    volume = int(identity.volume)
                assert int(identity.volume) == volume
                if owned:
                    acl.check(handle, protected=path == protected)
            yield HeldPrivateWindowsDirectory(
                directory, api, acl, held, f"{volume:016x}", bytes(identity.file_id).hex(),
            )

    # Independently enroll the exact catalog root, original directory/guard and
    # absent disposable CONTROL parent before calling the candidate path.
    with pin_fixture_directory(catalog_root) as catalog, pin_fixture_directory(site.directory) as original, pin_fixture_directory(destination_parent) as parent:
        marker = {
            "kind": "netconsole-v2-persistent",
            "profile": "integer-v2",
            "root_file_id": catalog.file_id,
            "root_volume_id": catalog.volume_id,
            "schema": 1,
            "site_id": encode_id(_SITE_ID),
            "site_schema": foundation._SCHEMA_VERSION,
            "static_snapshot_sha256": "0" * 64,
            "state": "READY",
        }
        marker_bytes = json.dumps(marker, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        (catalog_root / collector._ROOT_MARKER).write_bytes(marker_bytes)
        guard, guard_id = api.open_checked(
            site.directory / copy_source._GUARD, original.held, directory=False,
            read_control=True, snapshot_reader=True,
        )
        acl.check(guard, protected=False)
        assert api.snapshot_length(guard, 0) == 0
        enrollment = TrustedV2CatalogEnrollment(
            catalog_root, _SITE_ID, sha256(marker_bytes).hexdigest(), catalog.volume_id, catalog.file_id,
            marker["static_snapshot_sha256"],
        )
        receipt = ApprovedCatalogReceipt(
            catalog_root, catalog.volume_id, catalog.file_id, _SITE_ID, foundation._SCHEMA_VERSION,
            marker["static_snapshot_sha256"], sha256(marker_bytes).hexdigest(),
        )
        reservation = collector.ApprovedV2CollectorReservation(enrollment, bytes(guard_id.file_id).hex())
        approval = copy_product.TrustedNewSiteCopyDestination(
            destination_parent, target.name, parent.volume_id, parent.file_id,
        )
    assert not target.exists()
    calls = []

    class RegisteredOwner:
        def writer(self, _kind):
            return nullcontext()

        def stop(self):
            calls.append("held")
            return True

        def drain(self):
            return True

        def close(self):
            return True

        def release(self):
            calls.append("released")
            return True

    owner = RegisteredOwner()

    @contextmanager
    def source_pin(path):
        assert path == catalog_root and calls and calls[-1] == "held"
        with pin_fixture_directory(path) as held:
            yield held

    @contextmanager
    def catalog_pin(path):
        assert path == catalog_root
        with pin_fixture_directory(path) as held:
            yield held

    @contextmanager
    def destination_pin(path):
        assert path == destination_parent
        with pin_fixture_directory(path) as held:
            yield held

    @contextmanager
    def copied_pin(path):
        # Actual production reader pins the independently protected parent,
        # not the copied child with an inherited DACL.
        assert path == destination_parent
        with pin_fixture_directory(path) as held:
            yield held

    monkeypatch.setattr(copy_source, "pin_persistent_windows_root", source_pin)
    monkeypatch.setattr(collector, "pin_persistent_windows_root", catalog_pin)
    monkeypatch.setattr(product_copy, "pin_persistent_windows_root", catalog_pin)
    monkeypatch.setattr(copy_product, "pin_operator_private_windows_profile", destination_pin)
    monkeypatch.setattr(copy_read, "pin_persistent_windows_root", copied_pin)
    source = product_copy.build_stopped_site_copy_source(receipt, reservation)
    lifecycle = copy_adapter.bind_stopped_site_copy_lifecycle(source, reservation, owner)
    return SimpleNamespace(
        source=source, original=site.directory, destination=approval, target=target, lifecycle=lifecycle,
        calls=calls, api=api, pin_copied=copied_pin, device_id=device_id,
    )


@_WINDOWS_NATIVE_COPY
def test_windows_native_copy_and_cold_read(protected_windows_copy):
    case = protected_windows_copy
    original_inventory = _directory_rows(case.original)
    with copy_source.prepare_stopped_site_copy(case.source, case.lifecycle) as plan:
        with pytest.raises(RuntimeError, match="not accepting writers"):
            with case.lifecycle.writer("task"):
                pytest.fail("STOPPING gate admitted a new writer")
        with ExitStack() as native_writer, pytest.raises(OSError) as error:
            case.api.open_checked(
                case.original / copy_source._GUARD, native_writer, directory=False, raw_writer=True,
            )
        assert error.value.winerror == 32  # ERROR_SHARING_VIOLATION, native read pin blocks writers.
        assert plan.site_id == case.source.site_id
    with ExitStack() as native_writer:
        case.api.open_checked(
            case.original / copy_source._GUARD, native_writer, directory=False, raw_writer=True,
        )
    result = copy_product.copy_stopped_site(case.source, case.destination, case.lifecycle)

    assert case.calls == ["held", "released", "held", "released"]
    assert result.site_id == _SITE_ID and result.directory == case.target
    assert result.excluded_source_controls == (copy_source._GUARD,)
    assert _directory_rows(case.original) == original_inventory
    expected = [row for row in original_inventory if row["path"] != copy_source._GUARD]
    assert _directory_rows(case.target) == expected
    assert list(case.target.parent.iterdir()) == [case.target]
    source_digest = sha256(result.manifest).hexdigest()
    with case.pin_copied(case.target.parent) as parent:
        _, child_id = copy_read._pin_entry(parent, (case.target.name,), directory=True)
        assert child_id.hex() == result.destination_file_id and parent.volume_id == result.destination_volume_id
        assert child_id.hex() != case.source.source_file_id
        enrollment = copy_read.TrustedStoppedSiteCopyEnrollment(
            case.target, _SITE_ID, parent.volume_id, child_id.hex(), source_digest,
            approved_destination_parent_file_id=parent.file_id,
        )
    with copy_read.open_verified_stopped_site_copy(enrollment, result.manifest) as scope:
        assert IntegerCatalog(scope).list_devices().items[0].device_id == case.device_id
        with closing(scope._open("history")) as db:
            assert db.execute("SELECT device_id,session_id,event_kind FROM device_events").fetchone() == (
                case.device_id, 8, "native-link-event",
            )
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                db.execute("DELETE FROM device_events")
    assert _directory_rows(case.target) == expected


@_WINDOWS_NATIVE_COPY
def test_windows_native_copy_denies_open_guard(protected_windows_copy):
    case = protected_windows_copy
    with ExitStack() as native_writer:
        case.api.open_checked(
            case.original / copy_source._GUARD, native_writer, directory=False, raw_writer=True,
        )
        with pytest.raises(OSError) as error:
            copy_product.copy_stopped_site(case.source, case.destination, case.lifecycle)
        assert error.value.winerror == 32  # ERROR_SHARING_VIOLATION, not an emulated denial.
    assert case.calls == ["held", "released"]
    assert list(case.target.parent.iterdir()) == []


@_WINDOWS_NATIVE_COPY
def test_windows_native_copy_no_replace_after_absence_check(protected_windows_copy, monkeypatch):
    from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as publisher

    case = protected_windows_copy
    require_absent = publisher._require_absent
    forbidden = b"foreign directory is never overwritten"

    def create_racing_target(path):
        require_absent(path)
        if path == case.target:
            # After the path check inside *real* MoveFileExW helper, not
            # before the public admission check. Do not emulate the move.
            path.mkdir()
            (path / "keep.txt").write_bytes(forbidden)

    monkeypatch.setattr(publisher, "_require_absent", create_racing_target)
    with pytest.raises(OSError):
        copy_product.copy_stopped_site(case.source, case.destination, case.lifecycle)
    assert (case.target / "keep.txt").read_bytes() == forbidden
    assert not (case.target / "ready").exists()
    [stage] = [candidate for candidate in case.target.parent.iterdir() if candidate != case.target]
    assert (stage / "history.sqlite3").is_file() and not (stage / "ready").exists()


def tamper_synthetic_copied_mesh_observation(directory, table):
    """Fault injection for a disposable copy fixture, never a product owner."""
    assert table in {"mr_mesh_link_observations", "ac_mesh_link_observations"}
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db, db:
        db.execute(f"UPDATE {table} SET peer_name='mismatch'")
