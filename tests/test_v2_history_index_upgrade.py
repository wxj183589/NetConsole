"""Stopped index-only maintenance with actual SQLite and verified synthetic backup."""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from hashlib import sha256
import json
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_history_index_upgrade as maintenance
from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as collector
from netconsole.repositories import v2_integer_site_copy_read as copy_read
from netconsole.repositories import v2_integer_site_copy_source as copy_source
from netconsole.repositories import v2_persistent_history_index_upgrade as repository
from netconsole.repositories.v2_integer_foundation import _build_integer_site
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, _ReadOnlySite
from netconsole.repositories.v2_persistent_history_index import read_history_index
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory
from test_v2_persistent_history_index import _seed, _selection

_KINDS = ("HEARTBEAT", "QUICK_PING")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _fingerprints(root, *, exclude_history=False):
    return {
        path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*") if path.is_file() and (not exclude_history or path.name != "history.sqlite3")
    }


class NativeFixture:
    """Actual bytes/identities with portable emulated native handles (not NTFS proof)."""
    volume = "000000000000000b"

    def __init__(self):
        self.ids = {}
        self.opened = []

    def file_id(self, path):
        return self.ids.setdefault(path, (len(self.ids) + 100).to_bytes(16, "little")).hex()

    def open_checked(self, path, held, *, directory, read_control, snapshot_reader=False,
                     raw_writer=False, pinned_index=False):
        assert read_control and path.exists() and not path.is_symlink()
        assert directory is path.is_dir()
        assert snapshot_reader == (not directory and not raw_writer and not pinned_index)
        self.opened.append((path, raw_writer, pinned_index))
        return path, SimpleNamespace(volume=int(self.volume, 16), file_id=bytes.fromhex(self.file_id(path)))

    @staticmethod
    def snapshot_length(path, limit):
        size = path.stat().st_size
        if size > limit:
            raise ValueError("synthetic size exceeds approved bound")
        return size

    @staticmethod
    def snapshot_chunks(path, length):
        with path.open("rb") as file:
            while length:
                chunk = file.read(min(length, 65536))
                assert chunk
                length -= len(chunk)
                yield chunk

    @staticmethod
    def read_snapshot(path, length):
        return path.read_bytes()[:length]

    @staticmethod
    def rewind(_path):
        pass


class Owner:
    def __init__(self):
        self.events = []
        self.stopped = False

    @contextmanager
    def writer(self, _kind):
        if self.stopped:
            raise RuntimeError("owner is stopped")
        yield

    def stop(self):
        self.events.append("stop")
        self.stopped = True
        return True

    def drain(self):
        self.events.append("drain")
        return True

    def close(self):
        self.events.append("close")
        return True

    def release(self):
        self.events.append("release")
        self.stopped = False
        return True


@pytest.fixture
def trial(monkeypatch, tmp_path):
    data_root = tmp_path / "native-data"
    site = data_root / "12"
    site.mkdir(parents=True)
    _build_integer_site(site, 12, include_formal_quick_ping=True, include_formal_heartbeat=True,
                        include_formal_syslog=True)
    history = site / "history.sqlite3"
    _seed(history)
    with closing(sqlite3.connect(history)) as db, db:
        db.execute("DROP INDEX heartbeat_history_range")
        db.execute("DROP INDEX quick_ping_history_range")
        db.execute("DROP INDEX syslog_facts_mapped_history_range")
        db.execute("DROP INDEX syslog_facts_site_history_range")
        db.execute("DROP INDEX syslog_facts_unassociated_history_range")
        db.execute("DROP INDEX collection_history_raw_locator")
        db.execute("DROP TABLE quick_ping_completion_evidence")
        db.executemany("INSERT INTO collection_history_index VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            (i, i, 12, "HEARTBEAT", 3, 4, device, 2, "PRIMARY", 100, "OBSERVED", 1,
             "a"*64, "b"*32, "c"*32, locator)
            for i, device, locator in ((1,1,"heartbeat/run-21/1.raw"), (2,2,"heartbeat/run-21/1.raw"), (3,1,None))
        ))
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES(1,99,123,'earlier')")
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES(1,99,124,'retired')")
        db.execute("DELETE FROM device_events WHERE event_id=2")
        # Integer receive timestamps include ties, late arrival, a second
        # address, and an UNMAPPED observation.  The immutable backup contains
        # the same data; only the source may gain the opt-in index.
        db.executemany("INSERT INTO syslog_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            (1, 2, seq, 3, 1, "TCP", "192.0.2.1", 514, stamp, 3,
             "a"*64, "b"*64, "test", "PARSED", "RFC5424", 5, "test",
             None, None, device, address, state)
            for seq, stamp, device, address, state in (
                (1, 101, 4, 5, "MAPPED"), (2, 101, 4, 5, "MAPPED"),
                (3, 100, 4, 5, "MAPPED"), (4, 102, 4, 6, "MAPPED"),
                (5, 103, None, None, "UNMAPPED"),
            )
        ))

    (site / "raw" / "capture.raw").write_bytes(b"preserved original evidence")
    guard = site / ".netconsole-v2-collector.guard"
    guard.touch()
    native = NativeFixture()
    root_id = native.file_id(data_root)
    site_id = native.file_id(site)
    marker = _canonical({
        "kind": "netconsole-v2-persistent", "schema": 1, "profile": "integer-v2", "state": "READY",
        "root_volume_id": native.volume, "root_file_id": root_id, "site_id": 12,
        "site_schema": 3, "static_snapshot_sha256": "a"*64,
    })
    (data_root / ".netconsole-v2-persistent").write_bytes(marker)
    enrollment = TrustedV2CatalogEnrollment(data_root, 12, sha256(marker).hexdigest(), native.volume, root_id, "a"*64)
    reservation = collector.ApprovedV2CollectorReservation(enrollment, native.file_id(guard))
    source = copy_source.TrustedStoppedSiteCopySource(site, 12, native.volume, site_id,
        reservation.guard_file_id, approved_data_root_file_id=root_id)
    backup = tmp_path / "verified-backup"
    shutil.copytree(site, backup, ignore=shutil.ignore_patterns(".netconsole-v2-collector.guard"))
    # Synthetic independent stopped-source manifest, not a runtime-issued grant.
    rows = []
    for path in sorted(backup.rglob("*")):
        value = {"path": path.relative_to(backup).as_posix()}
        if path.is_file():
            data = path.read_bytes()
            value.update(bytes=len(data), sha256=sha256(data).hexdigest())
        rows.append(value)
    manifest = _canonical({"kind": "netconsole-v2-stopped-site-copy", "schema": 1, "site_id": 12,
                           "site_schema": 3, "source_volume_id": native.volume, "source_file_id": site_id,
                           "entries": rows})
    copied = copy_read.TrustedStoppedSiteCopyEnrollment(backup, 12, native.volume, native.file_id(backup),
                                                        sha256(manifest).hexdigest())
    approval = maintenance.TrustedHistoryIndexMaintenanceApproval(
        reservation, source, copied, native.file_id(site / "static.sqlite3"), native.file_id(history), _KINDS,
    )
    owner = Owner()

    @contextmanager
    def pin(path):
        assert path in {data_root, backup}
        with ExitStack() as held:
            yield HeldPrivateWindowsDirectory(path, native, SimpleNamespace(check=lambda *_a, **_k: None),
                                               held, native.volume, native.file_id(path))

    monkeypatch.setattr(collector, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(copy_source, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(copy_read, "pin_persistent_windows_root", pin)
    return SimpleNamespace(approval=approval, manifest=manifest, owner=owner, site=site, history=history,
                           backup=backup, native=native)


def _apply(trial):
    return maintenance.upgrade_approved_history_indexes(trial.approval, trial.manifest, trial.owner)


def _indexes(path):
    with closing(sqlite3.connect(path)) as db:
        return {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE name IN "
                                       "('heartbeat_history_range','quick_ping_history_range')")}


def test_stopped_verified_backup_create_only_both_indexes_and_repeat(trial):
    before = _fingerprints(trial.site, exclude_history=True)
    backup_before = _fingerprints(trial.backup)
    assert _indexes(trial.history) == set()
    result = _apply(trial)
    assert result.created == ("heartbeat_history_range", "quick_ping_history_range")
    assert result.schema_version_after - result.schema_version_before == 2
    assert result.logical.row_counts and dict(result.logical.row_counts)["device_events"] == 1
    assert _indexes(trial.history) == set(result.created)
    assert trial.owner.events == ["stop", "drain", "close", "release"]
    assert _fingerprints(trial.site, exclude_history=True) == before
    assert _fingerprints(trial.backup) == backup_before
    from threading import Event
    site = _ReadOnlySite(trial.site, 12, Event())
    for kind in _KINDS:
        rows, more = read_history_index(site, _selection(kind))
        assert len(rows) == 4 and not more
    with closing(sqlite3.connect(trial.history)) as db:
        assert db.execute("SELECT seq FROM sqlite_sequence WHERE name='device_events'").fetchone() == (2,)
        assert db.execute("SELECT version FROM site_meta").fetchone() == (3,)
    physical_after = trial.history.read_bytes()
    repeated = _apply(trial)
    assert repeated.created == () and repeated.logical == result.logical
    assert repeated.schema_version_before == repeated.schema_version_after
    assert trial.history.read_bytes() == physical_after
    assert trial.owner.events == ["stop", "drain", "close", "release"] * 2
    assert _fingerprints(trial.site, exclude_history=True) == before


def test_stale_backup_blocks_index_without_releasing_stopped_owner(trial):
    with closing(sqlite3.connect(trial.history)) as db, db:
        db.execute("UPDATE heartbeat_facts SET rtt_ms=5 WHERE run_id=10 AND sequence=1")
    before = _fingerprints(trial.site)
    with pytest.raises(ValueError, match="differ from independently verified backup"):
        _apply(trial)
    assert trial.owner.events == ["stop", "drain", "close"] and trial.owner.stopped
    assert _indexes(trial.history) == set() and _fingerprints(trial.site) == before


def test_wrong_index_never_replaced(trial):
    with closing(sqlite3.connect(trial.history)) as db, db:
        db.execute("CREATE INDEX heartbeat_history_range ON heartbeat_facts(sequence)")
    before = trial.history.read_bytes()
    with pytest.raises(ValueError, match="never replace"):
        _apply(trial)
    assert trial.owner.stopped and "release" not in trial.owner.events
    assert trial.history.read_bytes() == before


def test_damaged_backup_refused_before_stopping_source(trial):
    (trial.backup / "raw" / "capture.raw").write_bytes(b"bad")
    before = _fingerprints(trial.site)
    with pytest.raises(ValueError, match="copied site file"):
        _apply(trial)
    assert not trial.owner.events and _fingerprints(trial.site) == before


def test_second_ddl_failure_rolls_back_both_and_keeps_owner_stopped(trial, monkeypatch):
    before = _fingerprints(trial.site)
    connect = sqlite3.connect

    class Fault(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql.startswith("CREATE INDEX quick_ping_history_range"):
                raise sqlite3.OperationalError("synthetic second DDL failure")
            return super().execute(sql, *args, **kwargs)

    def injected(path, *args, **kwargs):
        if str(path).endswith("history.sqlite3?mode=rw"):
            kwargs["factory"] = Fault
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(repository.sqlite3, "connect", injected)
    with pytest.raises(sqlite3.OperationalError, match="second DDL failure"):
        _apply(trial)
    assert _indexes(trial.history) == set()
    assert _fingerprints(trial.site) == before
    assert trial.owner.stopped and "release" not in trial.owner.events


def test_postcommit_verification_failure_does_not_restore_or_resume(trial, monkeypatch):
    before = _fingerprints(trial.site, exclude_history=True)
    backup = _fingerprints(trial.backup)
    original = _ReadOnlySite._open

    def fail_cold(self, store):
        if self.directory == trial.site and store == "history":
            raise RuntimeError("synthetic postcommit read failure")
        return original(self, store)

    monkeypatch.setattr(_ReadOnlySite, "_open", fail_cold)
    with pytest.raises(RuntimeError, match="postcommit"):
        _apply(trial)
    assert _indexes(trial.history) == {"quick_ping_history_range", "heartbeat_history_range"}
    assert _fingerprints(trial.site, exclude_history=True) == before
    assert _fingerprints(trial.backup) == backup
    assert trial.owner.stopped and "release" not in trial.owner.events


def test_backup_overlap_or_noncanonical_kind_is_refused(trial):
    with pytest.raises(ValueError):
        replace(trial.approval, backup=replace(trial.approval.backup, directory=trial.site))
    with pytest.raises(ValueError):
        replace(trial.approval, kinds=("QUICK_PING", "HEARTBEAT"))


def test_logical_match_but_different_history_physical_bytes_requires_fresh_backup(trial):
    with closing(sqlite3.connect(trial.history)) as db, db:
        cookie = db.execute("PRAGMA schema_version").fetchone()[0]
        db.execute(f"PRAGMA schema_version={cookie + 1}")
    before = trial.history.read_bytes()
    assert before != (trial.backup / "history.sqlite3").read_bytes()
    with pytest.raises(ValueError, match="History bytes differ"):
        _apply(trial)
    assert trial.owner.stopped and "release" not in trial.owner.events
    assert _indexes(trial.history) == set() and trial.history.read_bytes() == before


def test_unindexable_timestamp_rejected_by_maintenance_snapshot(trial):
    with closing(sqlite3.connect(trial.history)) as db, db:
        db.execute("UPDATE heartbeat_facts SET received_at='2026-12-22T08:05:00.000+08:00:30' WHERE run_id=10 AND sequence=1")
    from threading import Event
    with pytest.raises(ValueError, match="exact supported"):
        repository.read_history_logical_snapshot(_ReadOnlySite(trial.site, 12, Event()), _KINDS)
    assert _indexes(trial.history) == set()


def test_syslog_stopped_source_opt_in_preserves_copy_and_page_order(trial):
    from threading import Event
    from netconsole.repositories.v2_persistent_syslog_facts import read_stopped_copy_syslog_facts

    trial.approval = replace(trial.approval, kinds=("SYSLOG",))
    scope = _ReadOnlySite(trial.site, 12, Event())
    backup_scope = _ReadOnlySite(trial.backup, 12, Event())
    scope_args = dict(device_id=4, address_id=5, received_from_ns=100,
                      received_before_ns=104, limit=1)

    def pages(site):
        found = []
        after = None
        while True:
            part, more = read_stopped_copy_syslog_facts(site, after=after, **scope_args)
            found.extend(part)
            if not more:
                return tuple(found)
            after = (part[-1][8], *part[-1][:3])

    baseline = pages(backup_scope)
    assert [row[2] for row in baseline] == [3, 1, 2]
    backup_bytes = _fingerprints(trial.backup)
    source_other = _fingerprints(trial.site, exclude_history=True)
    result = _apply(trial)
    assert result.created == ("syslog_facts_mapped_history_range",)
    assert result.schema_version_after - result.schema_version_before == 1
    assert dict(result.logical.row_counts)["syslog_facts"] == 5
    assert pages(scope) == pages(backup_scope) == baseline
    assert _indexes(trial.history) == set()
    assert _fingerprints(trial.backup) == backup_bytes
    assert _fingerprints(trial.site, exclude_history=True) == source_other
    assert trial.owner.events == ["stop", "drain", "close", "release"]
    with closing(sqlite3.connect(trial.history)) as db:
        assert db.execute("SELECT sql FROM sqlite_schema WHERE name='syslog_facts_mapped_history_range'").fetchone() == (
            repository._SYSLOG_HISTORY_RANGE_DDL,
        )
    source_after = trial.history.read_bytes()
    repeated = _apply(trial)
    assert repeated.created == () and repeated.logical == result.logical
    assert trial.history.read_bytes() == source_after
    assert _fingerprints(trial.backup) == backup_bytes


def test_syslog_stale_source_refuses_before_index_creation(trial):
    trial.approval = replace(trial.approval, kinds=("SYSLOG",))
    with closing(sqlite3.connect(trial.history)) as db, db:
        db.execute("UPDATE syslog_facts SET received_ns=999 WHERE sequence=1")
    before = _fingerprints(trial.site)
    with pytest.raises(ValueError, match="differ from independently verified backup"):
        _apply(trial)
    assert trial.owner.stopped and "release" not in trial.owner.events
    assert _fingerprints(trial.site) == before


def test_syslog_existing_different_index_is_never_replaced(trial):
    trial.approval = replace(trial.approval, kinds=("SYSLOG",))
    with closing(sqlite3.connect(trial.history)) as db, db:
        db.execute("CREATE INDEX syslog_facts_mapped_history_range ON syslog_facts(received_ns)")
    before = _fingerprints(trial.site)
    with pytest.raises(ValueError, match="never replace"):
        _apply(trial)
    assert trial.owner.stopped and "release" not in trial.owner.events
    assert _fingerprints(trial.site) == before


def test_syslog_index_failure_rolls_back_prior_index_and_stays_stopped(trial, monkeypatch):
    trial.approval = replace(trial.approval, kinds=("HEARTBEAT", "SYSLOG"))
    before = _fingerprints(trial.site)
    backup = _fingerprints(trial.backup)
    connect = sqlite3.connect

    class Fault(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql.startswith("CREATE INDEX syslog_facts_mapped_history_range"):
                raise sqlite3.OperationalError("synthetic Syslog DDL failure")
            return super().execute(sql, *args, **kwargs)

    def injected(path, *args, **kwargs):
        if str(path).endswith("history.sqlite3?mode=rw"):
            kwargs["factory"] = Fault
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(repository.sqlite3, "connect", injected)
    with pytest.raises(sqlite3.OperationalError, match="Syslog DDL failure"):
        _apply(trial)
    assert _fingerprints(trial.site) == before
    assert _fingerprints(trial.backup) == backup
    assert trial.owner.stopped and "release" not in trial.owner.events


def _mr_approval(trial):
    a = trial.approval
    return maintenance.TrustedMrMeshHistoryMaintenanceApproval(
        a.reservation, a.source, a.backup, a.static_file_id, a.history_file_id, "MR_MESH_LINK_HISTORY_V1",
    )


def _apply_mr(trial):
    return maintenance.upgrade_approved_mr_mesh_history(_mr_approval(trial), trial.manifest, trial.owner)


def test_mr_only_stopped_table_upgrade_keeps_existing_history_raw_and_backup(trial):
    before = _fingerprints(trial.site, exclude_history=True)
    backup = _fingerprints(trial.backup)
    result = _apply_mr(trial)
    assert result.created and result.schema_version_after - result.schema_version_before == 1
    assert dict(result.logical.row_counts)["device_events"] == 1
    with closing(sqlite3.connect(trial.history)) as db:
        from netconsole.repositories.v2_integer_foundation import _MR_MESH_LINK_DDL
        assert db.execute("SELECT sql FROM sqlite_schema WHERE name='mr_mesh_link_observations'").fetchone() == (_MR_MESH_LINK_DDL,)
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (0,)
        assert db.execute("SELECT seq FROM sqlite_sequence WHERE name='device_events'").fetchone() == (2,)
    assert _indexes(trial.history) == set()  # no unrelated index changes
    assert _fingerprints(trial.site, exclude_history=True) == before and _fingerprints(trial.backup) == backup
    committed = trial.history.read_bytes()
    again = _apply_mr(trial)
    assert not again.created and again.logical == result.logical
    assert again.schema_version_after == again.schema_version_before and trial.history.read_bytes() == committed
    assert trial.owner.events == ["stop", "drain", "close", "release"] * 2


def test_mr_only_grant_rejects_index_permission_and_wrong_root_before_stopping(trial):
    before = _fingerprints(trial.site)
    with pytest.raises(PermissionError, match="MR-only"):
        maintenance.upgrade_approved_mr_mesh_history(trial.approval, trial.manifest, trial.owner)
    with pytest.raises(PermissionError, match="explicit approval"):
        maintenance.upgrade_approved_history_indexes(_mr_approval(trial), trial.manifest, trial.owner)
    with pytest.raises(ValueError, match="MR-only"):
        replace(_mr_approval(trial), capability="QUICK_PING")
    with pytest.raises(ValueError, match="distinct"):
        replace(_mr_approval(trial), backup=replace(trial.approval.backup, directory=trial.site))
    assert _fingerprints(trial.site) == before and not trial.owner.events


def test_mr_upgrade_refuses_corrupt_backup_or_source_raw_change(trial):
    original = (trial.backup / "raw" / "capture.raw").read_bytes()
    (trial.backup / "raw" / "capture.raw").write_bytes(b"bad")
    before = _fingerprints(trial.site)
    with pytest.raises(ValueError, match="copied site file"):
        _apply_mr(trial)
    assert not trial.owner.events and _fingerprints(trial.site) == before
    (trial.backup / "raw" / "capture.raw").write_bytes(original)
    (trial.site / "raw" / "capture.raw").write_bytes(b"x" * len(original))
    current = _fingerprints(trial.site)
    with pytest.raises(ValueError, match="source Raw evidence differs"):
        _apply_mr(trial)
    assert trial.owner.stopped and "release" not in trial.owner.events
    assert _fingerprints(trial.site) == current


def test_mr_upgrade_refuses_unconfirmed_drain_before_ddl(trial):
    before = _fingerprints(trial.site)
    trial.owner.drain = lambda: False
    with pytest.raises(RuntimeError, match="drain is unconfirmed"):
        _apply_mr(trial)
    assert _fingerprints(trial.site) == before and "release" not in trial.owner.events


def test_mr_upgrade_failure_after_ddl_before_commit_rolls_back(trial, monkeypatch):
    before = _fingerprints(trial.site)
    connect = sqlite3.connect

    class Fault(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            result = super().execute(sql, *args, **kwargs)
            if sql.startswith("CREATE TABLE mr_mesh_link_observations"):
                raise sqlite3.OperationalError("injected after MR table DDL")
            return result

    def injected(path, *args, **kwargs):
        if str(path).endswith("history.sqlite3?mode=rw"):
            kwargs["factory"] = Fault
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(repository.sqlite3, "connect", injected)
    with pytest.raises(sqlite3.OperationalError, match="injected after"):
        _apply_mr(trial)
    assert _fingerprints(trial.site) == before
    assert trial.owner.stopped and "release" not in trial.owner.events


def test_mr_upgrade_postcommit_failure_retains_backup_and_stopped_owner(trial, monkeypatch):
    before = _fingerprints(trial.site, exclude_history=True)
    backup = _fingerprints(trial.backup)
    original = _ReadOnlySite._open

    def fail_cold(self, store):
        if self.directory == trial.site and store == "history":
            raise RuntimeError("injected MR cold verification failure")
        return original(self, store)

    monkeypatch.setattr(_ReadOnlySite, "_open", fail_cold)
    with pytest.raises(RuntimeError, match="cold verification"):
        _apply_mr(trial)
    with closing(sqlite3.connect(trial.history)) as db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone() == (0,)
    assert _fingerprints(trial.site, exclude_history=True) == before
    assert _fingerprints(trial.backup) == backup
    assert trial.owner.stopped and "release" not in trial.owner.events


def test_mr_upgrade_never_treats_stale_backup_as_authority_over_existing_mr_rows(trial):
    assert _apply_mr(trial).created
    with closing(sqlite3.connect(trial.history)) as db, db:
        db.execute("""
            INSERT INTO mr_mesh_link_observations VALUES
            (12,1,1,2,3,4,5,6,'MR peer','0200-0000-0001','0200-0000-0002','WLAN-MeshLink1',
             'Active(a)',52,'a','00h 01m 00s',?)
        """, ("a"*64,))
    before = _fingerprints(trial.site)
    with pytest.raises(ValueError, match="differ from independently verified backup"):
        _apply_mr(trial)
    assert _fingerprints(trial.site) == before and trial.owner.stopped


def test_mr_upgrade_rejects_wrong_native_history_pin_before_ddl(trial):
    before = _fingerprints(trial.site)
    wrong = replace(_mr_approval(trial), history_file_id="f"*32)
    with pytest.raises(PermissionError, match="store identity changed"):
        maintenance.upgrade_approved_mr_mesh_history(wrong, trial.manifest, trial.owner)
    assert _fingerprints(trial.site) == before and trial.owner.stopped


def test_raw_locator_explicit_stopped_upgrade_preserves_rows_and_other_files(trial):
    from netconsole.repositories.v2_integer_foundation import _COLLECTION_HISTORY_RAW_LOCATOR_DDL
    trial.approval = replace(trial.approval, kinds=("COLLECTION_RAW_LOCATOR",))
    before = _fingerprints(trial.site, exclude_history=True)
    backup_before = _fingerprints(trial.backup)
    result = _apply(trial)
    assert result.created == ("collection_history_raw_locator",)
    assert result.schema_version_after - result.schema_version_before == 1
    assert dict(result.logical.row_counts)["collection_history_index"] == 3
    with closing(sqlite3.connect(trial.history)) as db:
        assert db.execute("SELECT sql FROM sqlite_schema WHERE name='collection_history_raw_locator'").fetchone() == (
            _COLLECTION_HISTORY_RAW_LOCATOR_DDL,
        )
        query = ("SELECT task_id FROM collection_history_index INDEXED BY collection_history_raw_locator "
                 "WHERE raw_locator=? ORDER BY task_id LIMIT 2")
        assert db.execute(query, ("heartbeat/run-21/1.raw",)).fetchall() == [(1,), (2,)]
        assert "SEARCH" in str(db.execute("EXPLAIN QUERY PLAN " + query, ("heartbeat/run-21/1.raw",)).fetchall())
    physical = trial.history.read_bytes()
    repeated = _apply(trial)
    assert repeated.created == () and repeated.logical == result.logical
    assert trial.history.read_bytes() == physical
    assert _fingerprints(trial.site, exclude_history=True) == before
    assert _fingerprints(trial.backup) == backup_before
    assert trial.owner.events == ["stop", "drain", "close", "release"] * 2


def test_raw_locator_index_seeks_deep_equal_time_collection_without_prefix_scan():
    from netconsole.repositories.v2_integer_foundation import (
        _COLLECTION_HISTORY_INDEX_DDL, _COLLECTION_HISTORY_LOOKUP_DDL, _COLLECTION_HISTORY_RAW_LOCATOR_DDL,
    )
    count = 20_000
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(_COLLECTION_HISTORY_INDEX_DDL)
        db.execute(_COLLECTION_HISTORY_LOOKUP_DDL)
        db.executemany("INSERT INTO collection_history_index VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            (i,i,12,"HEARTBEAT",3,4,1,2,"PRIMARY",100,"OBSERVED",1,"a"*64,"b"*32,"c"*32,
             f"heartbeat/run-{i}/1.raw") for i in range(1,count+1)
        ))
        locator = f"heartbeat/run-{count}/1.raw"
        old = ("SELECT * FROM collection_history_index INDEXED BY collection_history_target_time "
               "WHERE operation='HEARTBEAT' AND device_id=1 AND address_id=2 AND raw_locator=? LIMIT 2")
        new = ("SELECT * FROM collection_history_index INDEXED BY collection_history_raw_locator "
               "WHERE raw_locator=? LIMIT 2")

        def measured(query):
            steps = 0
            def tick():
                nonlocal steps
                steps += 1
                return 0
            db.set_progress_handler(tick, 100)
            try:
                result = db.execute(query, (locator,)).fetchall()
            finally:
                db.set_progress_handler(None, 0)
            return result, steps

        baseline, old_steps = measured(old)
        db.execute(_COLLECTION_HISTORY_RAW_LOCATOR_DDL)
        candidate, new_steps = measured(new)
        assert candidate == baseline and len(candidate) == 1 and candidate[0][0] == count
        plan = str(db.execute("EXPLAIN QUERY PLAN " + new, (locator,)).fetchall())
        assert "SEARCH" in plan and "collection_history_raw_locator" in plan and "TEMP B-TREE" not in plan
        assert old_steps >= 500 and new_steps <= 2


def test_quick_ping_stopped_proof_table_upgrade_does_not_backfill_old_runs(trial):
    from netconsole.repositories.v2_integer_foundation import _QUICK_PING_COMPLETION_EVIDENCE_DDL
    q = trial.approval
    approval = maintenance.TrustedQuickPingProofMaintenanceApproval(
        q.reservation, q.source, q.backup, q.static_file_id, q.history_file_id, "QUICK_PING_COMPLETION_PROOF_V1",
    )
    before = _fingerprints(trial.site, exclude_history=True)
    backup = _fingerprints(trial.backup)
    result = maintenance.upgrade_approved_quick_ping_proof_history(approval, trial.manifest, trial.owner)
    assert result.created and result.schema_version_after - result.schema_version_before == 1
    with closing(sqlite3.connect(trial.history)) as db:
        assert db.execute("SELECT sql FROM sqlite_schema WHERE name='quick_ping_completion_evidence'").fetchone() == (_QUICK_PING_COMPLETION_EVIDENCE_DDL,)
        assert db.execute("SELECT count(*) FROM quick_ping_completion_evidence").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM quick_ping_facts").fetchone()[0] > 0
    after = trial.history.read_bytes()
    repeated = maintenance.upgrade_approved_quick_ping_proof_history(approval, trial.manifest, trial.owner)
    assert not repeated.created and trial.history.read_bytes() == after
    assert _fingerprints(trial.site, exclude_history=True) == before and _fingerprints(trial.backup) == backup


def test_stopped_site_global_syslog_receive_index_upgrade_preserves_all_mapping_states(trial):
    from threading import Event
    from netconsole.repositories.v2_persistent_syslog_facts import read_site_syslog_export_keys
    trial.approval = replace(trial.approval, kinds=("SYSLOG_SITE_RANGE",))
    before = _fingerprints(trial.site, exclude_history=True)
    backup = _fingerprints(trial.backup)
    site = _ReadOnlySite(trial.site,12,Event())
    def read_all():
        cursor = None
        result = []
        while True:
            rows, more = read_site_syslog_export_keys(site,received_from_ns=100,received_before_ns=104,after=cursor,limit=2)
            result.extend(rows)
            if not more:
                return result
            cursor=rows[-1][:4]
    old = read_all()
    actual_before = trial.history.read_bytes()
    assert len(old) == 5 and trial.history.read_bytes() == actual_before
    result = _apply(trial)
    assert result.created == ("syslog_facts_site_history_range",)
    assert result.schema_version_after-result.schema_version_before == 1
    assert read_all() == old
    with closing(sqlite3.connect(trial.history)) as db:
        plan = str(db.execute("EXPLAIN QUERY PLAN SELECT received_ns,session_id,raw_stream_id,sequence,run_id,segment_id "
            "FROM syslog_facts INDEXED BY syslog_facts_site_history_range WHERE received_ns>=? AND received_ns<? "
            "ORDER BY received_ns,session_id,raw_stream_id,sequence LIMIT 65",(100,104)).fetchall())
        assert "SEARCH" in plan and "syslog_facts_site_history_range" in plan and "TEMP B-TREE" not in plan
    physical = trial.history.read_bytes()
    assert _apply(trial).created == () and trial.history.read_bytes() == physical
    assert _fingerprints(trial.site, exclude_history=True) == before and _fingerprints(trial.backup) == backup


def test_syslog_site_receive_keyset_seeks_dense_equal_time_suffix(tmp_path):
    from threading import Event
    from netconsole.repositories.v2_persistent_syslog_facts import read_site_syslog_export_keys, read_stopped_copy_unassociated_syslog_facts
    folder = tmp_path/"site"
    folder.mkdir()
    _build_integer_site(folder,12,include_formal_syslog=True)
    path = folder/"history.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany("INSERT INTO syslog_facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(
            (1,2,i,3,1,"TCP","192.0.2.1",514,100 if i<=20_000 else 101,3,
             "a"*64,"b"*64,"test","PARSED","RFC5424",5,"test",None,None,None,None,"UNMAPPED")
            for i in range(1,20_004)
        ))
        query = ("SELECT sequence FROM syslog_facts INDEXED BY syslog_facts_site_history_range "
                 "WHERE received_ns=? AND (session_id,raw_stream_id,sequence)>(?,?,?) "
                 "ORDER BY session_id,raw_stream_id,sequence LIMIT 5")
        callbacks=0
        def progress():
            nonlocal callbacks
            callbacks+=1
            return 0
        db.set_progress_handler(progress,100)
        assert db.execute(query,(100,1,2,19998)).fetchall() == [(19999,),(20000,)]
        db.set_progress_handler(None,0)
        plan = str(db.execute("EXPLAIN QUERY PLAN "+query,(100,1,2,19998)).fetchall())
        assert "SEARCH" in plan and "TEMP B-TREE" not in plan
        assert callbacks <= 2
    site = _ReadOnlySite(folder,12,Event())
    before = path.read_bytes()
    rows, more = read_site_syslog_export_keys(site,received_from_ns=100,received_before_ns=102,
                                              after=(100,1,2,19998),limit=4)
    assert [row[3] for row in rows] == [19999,20000,20001,20002] and more
    tail, more = read_site_syslog_export_keys(site,received_from_ns=100,received_before_ns=102,
                                              after=rows[-1][:4],limit=4)
    assert [row[3] for row in tail] == [20003] and not more
    assert path.read_bytes() == before

    def unassociated_tail():
        rows,more=read_stopped_copy_unassociated_syslog_facts(site,source_ip="192.0.2.1",mapping_state="UNMAPPED",
            received_from_ns=100,received_before_ns=102,after=(100,1,2,19998),limit=4,max_work=10)
        assert [row[2] for row in rows]==[19999,20000,20001,20002] and more
        return rows
    indexed=unassociated_tail()
    # Existing V2 copies without the new source index keep their old
    # canonical site index; the new equal-time continuation still seeks.
    with closing(sqlite3.connect(path)) as db,db:
        db.execute("DROP INDEX syslog_facts_unassociated_history_range")
    older=path.read_bytes()
    assert unassociated_tail()==indexed and path.read_bytes()==older


def test_mapped_syslog_dense_equal_ns_seek_respects_native_work_budget_and_exact_cursor(tmp_path):
    from threading import Event
    from netconsole.repositories.v2_persistent_syslog_facts import read_stopped_copy_syslog_facts

    folder = tmp_path/"site"
    folder.mkdir()
    _build_integer_site(folder,12,include_formal_syslog=True)
    path = folder/"history.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany("INSERT INTO syslog_facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(
            (1,2,i,3,1,"TCP","192.0.2.1",514,100 if i<=20_000 else 101,3,
             "a"*64,"b"*64,"test","PARSED","RFC5424",5,"test",None,None,4,5 if i!=20_002 else 6,"MAPPED")
            for i in range(1,20_005)
        ))
        raw = db.execute("SELECT sequence FROM syslog_facts WHERE device_id=4 AND address_id=5 AND mapping_state='MAPPED'"
                         " AND received_ns>=100 AND received_ns<102 AND (received_ns,session_id,raw_stream_id,sequence)>(100,1,2,19998)"
                         " ORDER BY received_ns,session_id,raw_stream_id,sequence").fetchall()
        assert raw == [(19999,),(20000,),(20001,),(20003,),(20004,)]
    site=_ReadOnlySite(folder,12,Event())
    before=path.read_bytes()
    args=dict(device_id=4,address_id=5,received_from_ns=100,received_before_ns=102,limit=4,max_work=10)
    rows,more=read_stopped_copy_syslog_facts(site,after=(100,1,2,19998),**args)
    assert [row[2] for row in rows]==[19999,20000,20001,20003] and more
    assert [row[8] for row in rows]==[100,100,101,101]
    tail,more=read_stopped_copy_syslog_facts(site,after=(rows[-1][8],*rows[-1][:3]),**args)
    assert [row[2] for row in tail]==[20004] and not more
    with pytest.raises(PermissionError,match="not a committed selected observation"):
        read_stopped_copy_syslog_facts(site,after=(101,1,2,20002),**args)
    # Filtering still uses the precise indexed equal-time continuation.
    filtered,more=read_stopped_copy_syslog_facts(site,after=(100,1,2,19998),transport="TCP",keyword="test",**args)
    assert filtered==rows and more
    # A sparse/no-match scan must fail within the existing VM budget,
    # not report an unproven empty result or advertise a partial page.
    with pytest.raises(sqlite3.OperationalError,match="interrupted"):
        read_stopped_copy_syslog_facts(site,keyword="never matches",**args)
    assert path.read_bytes()==before


def test_unassociated_syslog_sparse_source_long_history_respects_native_work_budget(tmp_path):
    """Actual SQLite scope: unrelated sources must not consume a selected source's history budget."""
    from tempfile import TemporaryDirectory
    from threading import Event
    from pathlib import Path
    from hashlib import file_digest
    from netconsole.repositories.v2_persistent_syslog_facts import read_stopped_copy_unassociated_syslog_facts
    with TemporaryDirectory(dir=tmp_path) as temporary:
        folder=Path(temporary)
        _build_integer_site(folder,12,include_formal_syslog=True)
        path=folder/"history.sqlite3"
        target="192.0.2.1"
        count=300_000
        def fact(seq,stamp,ip,state="UNMAPPED",device=None,address=None):
            return (1,2,seq,3,1,"UDP",ip,514,stamp,3,"a"*64,"b"*64,"test","PARSED","RFC5424",5,
                    "test",None,None,device,address,state)
        with closing(sqlite3.connect(path)) as db,db:
            db.execute("INSERT INTO syslog_facts VALUES("+",".join("?"*22)+")",fact(1,100,target))
            db.executemany("INSERT INTO syslog_facts VALUES("+",".join("?"*22)+")",(
                fact(seq,100,target if seq%2==0 else "192.0.2.9","AMBIGUOUS" if seq%2==0 else "UNMAPPED")
                for seq in range(2,count+1)
            ))
            db.executemany("INSERT INTO syslog_facts VALUES("+",".join("?"*22)+")",(
                fact(count+1,100,target),fact(count+2,100,target),fact(count+3,101,target),
                fact(count+4,101,target,"AMBIGUOUS"),fact(count+5,101,target,"MAPPED",4,5),
            ))
        with path.open("rb") as stream: before=file_digest(stream,"sha256").hexdigest()
        site=_ReadOnlySite(folder,12,Event())
        args=dict(source_ip=target,mapping_state="UNMAPPED",received_from_ns=100,received_before_ns=102,limit=2,max_work=2000)
        rows,more=read_stopped_copy_unassociated_syslog_facts(site,**args)
        assert [row[2] for row in rows]==[1,count+1] and more
        tail,more=read_stopped_copy_unassociated_syslog_facts(site,after=(rows[-1][8],*rows[-1][:3]),**args)
        assert [row[2] for row in tail]==[count+2,count+3] and not more
        assert [row[8] for row in tail]==[100,101]
        with pytest.raises(PermissionError,match="not a committed selected observation"):
            read_stopped_copy_unassociated_syslog_facts(site,after=(100,1,2,2),**args)
        with pytest.raises(PermissionError,match="not a committed selected observation"):
            read_stopped_copy_unassociated_syslog_facts(site,after=(100,1,2,3),**args)
        with path.open("rb") as stream: assert file_digest(stream,"sha256").hexdigest()==before


def test_unassociated_syslog_stopped_index_opt_in_preserves_backup_and_repeated_read(trial):
    from threading import Event
    from netconsole.repositories.v2_persistent_syslog_facts import read_stopped_copy_unassociated_syslog_facts
    trial.approval=replace(trial.approval,kinds=("SYSLOG_UNASSOCIATED_RANGE",))
    source=_ReadOnlySite(trial.site,12,Event())
    backup=_ReadOnlySite(trial.backup,12,Event())
    args=dict(source_ip="192.0.2.1",mapping_state="UNMAPPED",received_from_ns=100,received_before_ns=104,limit=2)
    original=read_stopped_copy_unassociated_syslog_facts(source,**args)
    assert [row[2] for row in original[0]]==[5] and not original[1]
    backup_bytes=_fingerprints(trial.backup)
    other_domains=_fingerprints(trial.site,exclude_history=True)
    result=_apply(trial)
    assert result.created==("syslog_facts_unassociated_history_range",)
    assert result.schema_version_after-result.schema_version_before==1
    assert dict(result.logical.row_counts)["syslog_facts"]==5
    assert trial.owner.events==["stop","drain","close","release"]
    assert read_stopped_copy_unassociated_syslog_facts(source,**args)==read_stopped_copy_unassociated_syslog_facts(backup,**args)==original
    with closing(sqlite3.connect(trial.history)) as db:
        assert db.execute("SELECT sql FROM sqlite_schema WHERE name='syslog_facts_unassociated_history_range'").fetchone()==(
            repository._SYSLOG_UNASSOCIATED_RANGE_DDL,)
    after=trial.history.read_bytes()
    repeated=_apply(trial)
    assert repeated.created==() and repeated.logical==result.logical and trial.history.read_bytes()==after
    assert _fingerprints(trial.backup)==backup_bytes
    assert _fingerprints(trial.site,exclude_history=True)==other_domains


def test_unassociated_syslog_rejects_different_named_index_without_replacing_it(trial):
    from threading import Event
    from netconsole.repositories.v2_persistent_syslog_facts import read_stopped_copy_unassociated_syslog_facts
    trial.approval=replace(trial.approval,kinds=("SYSLOG_UNASSOCIATED_RANGE",))
    with closing(sqlite3.connect(trial.history)) as db,db:
        db.execute("CREATE INDEX syslog_facts_unassociated_history_range ON syslog_facts(received_ns)")
    before=_fingerprints(trial.site)
    site=_ReadOnlySite(trial.site,12,Event())
    with pytest.raises(ValueError,match="canonical V2 contract"):
        read_stopped_copy_unassociated_syslog_facts(site,source_ip="192.0.2.1",mapping_state="UNMAPPED",
            received_from_ns=100,received_before_ns=104)
    with pytest.raises(ValueError,match="never replace"):
        _apply(trial)
    assert _fingerprints(trial.site)==before and trial.owner.stopped
