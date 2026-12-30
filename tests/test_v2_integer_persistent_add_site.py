from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.application.rail_transit import v2_static_catalog_import as static_import
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.storage.v2_windows_capture_probe import _Win32
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401


def _snapshot(site_id: int) -> bytes:
    return json.dumps({
        "kind": "netconsole-v2-static-snapshot", "schema": 3, "site_id": site_id,
        "records": {
            "organizations": [{"org_id": 1, "parent_org_id": None, "kind": "line", "name": f"TEST line {site_id}"}],
            "devices": [{"device_id": 1, "name": f"TEST switch {site_id}", "kind": "switch", "org_id": 1, "retired": False}],
            "management_addresses": [], "ports": [], "fit_ap_ac": [], "rail_segments": [],
            "fit_ap_segments": [], "vehicles": [],
            "site_profile": [{"site_id": site_id, "display_name": f"TEST line {site_id}", "line_org_id": 1}],
        },
    }, sort_keys=True, separators=(",", ":")).encode()


def _pin(site_id: int, snapshot: bytes) -> bootstrap.IntegerPersistentBootstrapPin:
    return bootstrap.IntegerPersistentBootstrapPin(
        "0123456789abcdef", "00112233445566778899aabbccddeeff", site_id,
        hashlib.sha256(snapshot).hexdigest(),
    )


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _read_static(root: Path, site_id: int) -> tuple:
    with closing(sqlite3.connect((root / str(site_id) / "static.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        return (
            db.execute("SELECT site_id, domain, version FROM site_meta").fetchone(),
            db.execute("SELECT device_id, name, org_id FROM devices").fetchone(),
        )


def _saved_syslog(root: Path, site_id: int) -> list[tuple]:
    path = root / str(site_id) / "static.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("SELECT site_id,bind_address,port,tcp_enabled,udp_enabled FROM syslog_settings").fetchall()


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    root = tmp_path / "persistent-root"
    root.mkdir()
    primary = _pin(1, _snapshot(1))
    primary_bytes = bootstrap._marker_bytes(primary, state="READY")
    (root / bootstrap.PERSISTENT_MARKER_NAME).write_bytes(primary_bytes)
    original_site = root / "1"
    original_site.mkdir()
    bootstrap.foundation._build_integer_site(
        original_site, 1,
        snapshot=bootstrap.preflight_static_snapshot(_snapshot(1), expected_site_id=1),
    )
    original = _tree_bytes(root)
    candidate = _pin(2, _snapshot(2))
    pin = bootstrap.IntegerPersistentAddSitePin(primary, candidate, hashlib.sha256(primary_bytes).hexdigest())

    class FileEvidence:
        """Synthetic filesystem identity seam; production still requires held local NTFS."""

        @staticmethod
        def open_checked(path, _held, *, directory, read_control, snapshot_reader=False):
            assert read_control and snapshot_reader is not directory
            assert path.is_dir() if directory else path.is_file()
            return path, SimpleNamespace(
                volume=int(primary.root_volume_id, 16), file_id=path.stat().st_ino.to_bytes(16, "big"),
            )

        @staticmethod
        def create_empty_raw_slot(path, _held):
            path.touch(exist_ok=False)
            return path, SimpleNamespace(
                volume=int(primary.root_volume_id, 16), file_id=path.stat().st_ino.to_bytes(16, "big"),
            )

        @staticmethod
        def snapshot_length(path, limit):
            n = path.stat().st_size
            assert n <= limit
            return n

        @staticmethod
        def read_snapshot(path, length):
            data = path.read_bytes()
            assert len(data) == length
            return data

    @contextmanager
    def local_admission(path, expected):
        assert path == root
        assert expected == candidate
        with ExitStack() as held:
            yield SimpleNamespace(
                canonical_root=root, volume_id=primary.root_volume_id, file_id=primary.root_file_id,
                held=held, api=FileEvidence(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
            )

    def local_no_replace(stage, target):
        bootstrap._require_absent(target)
        stage.rename(target)

    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.SERVER)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    monkeypatch.setattr(bootstrap, "_open_persistent_root", local_admission)
    monkeypatch.setattr(bootstrap, "_rename_no_replace", local_no_replace)
    monkeypatch.setattr(bootstrap, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    return root, pin, original


def test_additive_site_reuses_four_stores_without_touching_primary(prepared):
    root, pin, before = prepared
    operator = bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2))
    receipt = operator.construct()
    assert receipt.site_id == 2 and receipt.site_directory == root / "2"
    assert receipt.marker == root / "2" / bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME
    assert {p.name for p in (root / "2").iterdir()} == {
        "static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3",
        "raw", "facts", "derived", "archive", "ready", bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME,
        bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME,
    }
    guard = root / "2" / bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME
    assert guard.read_bytes() == b"" and receipt.collector_guard_file_id == guard.stat().st_ino.to_bytes(16, "big").hex()
    assert {key: (root / key).read_bytes() for key in before} == before
    assert _read_static(root, 1) == ((1, "static", bootstrap.foundation._SCHEMA_VERSION), (1, "TEST switch 1", 1))
    assert _read_static(root, 2) == ((2, "static", bootstrap.foundation._SCHEMA_VERSION), (1, "TEST switch 2", 1))
    assert _saved_syslog(root, 1) == []  # existing site stays byte-identical
    assert _saved_syslog(root, 2) == [(2, "0.0.0.0", 514, 1, 1)]
    for domain, table in (("tasks", "quick_ping_admissions"), ("history", "quick_ping_facts")):
        path = root / "2" / f"{domain}.sqlite3"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            bootstrap.foundation._verify_formal_quick_ping_schema(db, domain)
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
    with closing(sqlite3.connect((root / "2" / "history.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        bootstrap.foundation._verify_formal_syslog_schema(db, "history")
        bootstrap.foundation._verify_formal_heartbeat_schema(db)
        assert db.execute("SELECT COUNT(*) FROM syslog_facts").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM heartbeat_facts").fetchone() == (0,)
        assert db.execute(
            "SELECT sql FROM sqlite_schema WHERE name IN ('ac_mesh_link_observations','ac_mesh_link_history_range') ORDER BY name",
        ).fetchall() == [(bootstrap.foundation._AC_MESH_HISTORY_RANGE_DDL,), (bootstrap.foundation._AC_MESH_LINK_DDL,)]
    ready_bytes = receipt.marker.read_bytes()
    assert hashlib.sha256(ready_bytes).hexdigest() == receipt.ready_marker_sha256
    assert json.loads(ready_bytes) == {
        "kind": "netconsole-v2-site-ready", "profile": "integer-v2", "schema": 1, "state": "READY",
        "root_file_id": pin.candidate.root_file_id, "root_volume_id": pin.candidate.root_volume_id,
        "site_id": 2, "site_schema": bootstrap.foundation._SCHEMA_VERSION,
        "static_snapshot_sha256": pin.candidate.static_snapshot_sha256,
        "primary_ready_marker_sha256": pin.primary_ready_marker_sha256,
    }
    assert not list(root.glob(".2.netconsole-v2-persistent-*"))
    with pytest.raises(RuntimeError, match="one-use"):
        operator.construct()
    complete = _tree_bytes(root)
    with pytest.raises(FileExistsError, match="already exists"):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2)).construct()
    assert _tree_bytes(root) == complete


def test_staging_failure_leaves_no_published_site_or_new_ready_receipt(prepared, monkeypatch):
    root, pin, before = prepared

    def failure(stage, *_args, **_kwargs):
        (stage / "partial").write_bytes(b"preserve synthetic evidence")
        raise OSError("synthetic stage failure")

    monkeypatch.setattr(bootstrap.foundation, "_build_integer_site", failure)
    with pytest.raises(OSError, match="synthetic stage failure"):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2)).construct()
    assert not (root / "2").exists()
    [stage] = list(root.glob(".2.netconsole-v2-persistent-*"))
    assert (stage / "partial").is_file()
    assert not (stage / bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME).exists()
    with pytest.raises(FileExistsError, match="staging evidence"):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2)).construct()
    assert {key: (root / key).read_bytes() for key in before} == before


def test_existing_staged_guard_is_never_replaced(prepared, monkeypatch):
    root, pin, before = prepared
    real_build = bootstrap.foundation._build_integer_site

    def build_with_existing_guard(stage, *args, **kwargs):
        real_build(stage, *args, **kwargs)
        (stage / bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME).write_bytes(b"keep existing guard")

    monkeypatch.setattr(bootstrap.foundation, "_build_integer_site", build_with_existing_guard)
    with pytest.raises(FileExistsError):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2)).construct()
    assert not (root / "2").exists()
    [stage] = list(root.glob(".2.netconsole-v2-persistent-*"))
    assert (stage / bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME).read_bytes() == b"keep existing guard"
    assert not (stage / bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME).exists()
    assert {key: (root / key).read_bytes() for key in before} == before


@pytest.mark.parametrize("changed", ["stage", "guard"])
def test_additive_stage_identity_must_match_guard_provisioning(prepared, monkeypatch, changed):
    root, pin, before = prepared
    real_provision = bootstrap._provision_fresh_collector_guard

    def changed_proof(admission, stage):
        stage_id, guard_id = real_provision(admission, stage)
        if changed == "stage":
            return "f" * 32, guard_id
        guard = stage / bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME
        guard.rename(root / "preserve-original-guard")
        guard.touch(exist_ok=False)
        return stage_id, guard_id

    monkeypatch.setattr(bootstrap, "_provision_fresh_collector_guard", changed_proof)
    with pytest.raises(ValueError, match="stage (directory|collector guard) identity changed"):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2)).construct()
    assert not (root / "2").exists()
    [stage] = list(root.glob(".2.netconsole-v2-persistent-*"))
    assert not (stage / bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME).exists()
    assert {key: (root / key).read_bytes() for key in before} == before


@pytest.mark.parametrize("fault", ["replacement", "nonempty"])
def test_post_move_collector_guard_must_be_same_empty_object(prepared, monkeypatch, fault):
    root, pin, before = prepared
    local_rename = bootstrap._rename_no_replace

    def change_after_publish(stage, target):
        local_rename(stage, target)
        guard = target / bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME
        if fault == "replacement":
            guard.rename(root / "preserve-original-guard")
            guard.touch(exist_ok=False)
        else:
            guard.write_bytes(b"unexpected content")

    monkeypatch.setattr(bootstrap, "_rename_no_replace", change_after_publish)
    with pytest.raises(ValueError, match="published additive V2 collector guard identity changed|marker bytes differ"):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2)).construct()
    # Publication became unconfirmed: preserve evidence, never overwrite or
    # pretend a returned pin authorized this object.
    target = root / "2"
    assert target.is_dir()
    assert (target / bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME).is_file()
    assert (target / bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME).read_bytes() == (
        b"unexpected content" if fault == "nonempty" else b""
    )
    after = _tree_bytes(root)
    with pytest.raises(FileExistsError):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2)).construct()
    assert _tree_bytes(root) == after
    assert {key: (root / key).read_bytes() for key in before} == before


def test_target_created_during_publish_is_never_overwritten(prepared, monkeypatch):
    root, pin, before = prepared

    def another_owner(stage, target):
        assert (stage / bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME).is_file()
        target.mkdir()
        (target / "other-owner").write_bytes(b"keep")
        bootstrap._require_absent(target)

    monkeypatch.setattr(bootstrap, "_rename_no_replace", another_owner)
    with pytest.raises(FileExistsError):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2)).construct()
    assert (root / "2" / "other-owner").read_bytes() == b"keep"
    assert not (root / "2" / bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME).exists()
    assert {key: (root / key).read_bytes() for key in before} == before


def test_self_asserted_or_changed_approval_cannot_write_site(prepared):
    root, pin, before = prepared
    with pytest.raises(ValueError, match="candidate Static snapshot"):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(1)).construct()
    wrong_anchor = bootstrap.IntegerPersistentAddSitePin(pin.primary, pin.candidate, "a" * 64)
    with pytest.raises(ValueError, match="independently approved digest"):
        bootstrap.IntegerPersistentAddSiteOperator(root, wrong_anchor, _snapshot(2)).construct()
    assert _tree_bytes(root) == before
    anchor = root / bootstrap.PERSISTENT_MARKER_NAME
    anchor.write_bytes(bootstrap._marker_bytes(pin.primary, state="INCOMPLETE"))
    modified = _tree_bytes(root)
    with pytest.raises(ValueError, match="marker bytes differ"):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2)).construct()
    assert _tree_bytes(root) == modified


def test_candidate_needs_independent_root_and_different_site(prepared):
    _root, pin, _before = prepared
    with pytest.raises(ValueError, match="distinct"):
        bootstrap.IntegerPersistentAddSitePin(pin.primary, pin.primary, pin.primary_ready_marker_sha256)
    foreign = bootstrap.IntegerPersistentBootstrapPin(
        pin.candidate.root_volume_id, "f" * 32, 2, pin.candidate.static_snapshot_sha256,
    )
    with pytest.raises(ValueError, match="approved primary root"):
        bootstrap.IntegerPersistentAddSitePin(pin.primary, foreign, pin.primary_ready_marker_sha256)

@pytest.mark.parametrize(("corrupt_sql", "error"), [
    ("UPDATE site_meta SET site_id = site_id + 1", "failed its foundation verification"),
    ("DROP INDEX ac_mesh_link_history_range", "missing AC Mesh-Link History"),
])
def test_inconsistent_staged_database_cannot_get_receipt(prepared, monkeypatch, corrupt_sql, error):
    root, pin, before = prepared
    real_build = bootstrap.foundation._build_integer_site

    def build_then_corrupt(stage, site_id, *, snapshot, include_formal_quick_ping,
                           include_formal_syslog, include_formal_heartbeat, include_formal_ac_mesh):
        assert all((include_formal_quick_ping, include_formal_syslog, include_formal_heartbeat, include_formal_ac_mesh))
        real_build(stage, site_id, snapshot=snapshot, include_formal_quick_ping=include_formal_quick_ping,
                   include_formal_syslog=include_formal_syslog, include_formal_heartbeat=include_formal_heartbeat,
                   include_formal_ac_mesh=include_formal_ac_mesh)
        with closing(sqlite3.connect(stage / "history.sqlite3")) as db, db:
            db.execute(corrupt_sql)

    monkeypatch.setattr(bootstrap.foundation, "_build_integer_site", build_then_corrupt)
    with pytest.raises(ValueError, match=error):
        bootstrap.IntegerPersistentAddSiteOperator(root, pin, _snapshot(2)).construct()
    assert not (root / "2").exists()
    [stage] = list(root.glob(".2.netconsole-v2-persistent-*"))
    assert (stage / "ready").is_file()  # not proof the foundation passed validation
    assert not (stage / bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME).exists()
    assert {key: (root / key).read_bytes() for key in before} == before


@pytest.mark.skipif(os.name != "nt", reason="Windows native non-replacing publish primitive")
def test_native_no_replace_publish_preserves_complete_site_and_receipt_identity(tmp_path):
    root = tmp_path / "synthetic-rename-only"
    root.mkdir()
    stage = bootstrap._new_stage(root, 2)
    snapshot = _snapshot(2)
    bootstrap.foundation._build_integer_site(
        stage, 2, snapshot=bootstrap.preflight_static_snapshot(snapshot, expected_site_id=2),
    )
    bootstrap._verify_built_site(stage, 2)
    receipt_name = bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME
    pin = bootstrap.IntegerPersistentAddSitePin(_pin(1, _snapshot(1)), _pin(2, snapshot), "1" * 64)
    ready_bytes = bootstrap._additive_ready_bytes(pin)
    bootstrap._write_exclusive(stage / receipt_name, ready_bytes)
    target = root / "2"
    api = _Win32()

    with ExitStack() as held:
        _, old_dir = api.open_checked(stage, held, directory=True)
        _, old_receipt = api.open_checked(stage / receipt_name, held, directory=False, snapshot_reader=True)
    bootstrap._rename_no_replace(stage, target)
    assert not stage.exists()
    with ExitStack() as held:
        _, new_dir = api.open_checked(target, held, directory=True)
        handle, new_receipt = api.open_checked(target / receipt_name, held, directory=False, snapshot_reader=True)
        assert old_dir.volume == new_dir.volume and bytes(old_dir.file_id) == bytes(new_dir.file_id)
        assert old_receipt.volume == new_receipt.volume and bytes(old_receipt.file_id) == bytes(new_receipt.file_id)
        assert api.read_snapshot(handle, api.snapshot_length(handle, 4096)) == ready_bytes
    assert _read_static(root, 2)[1] == (1, "TEST switch 2", 1)


@pytest.mark.parametrize("fault", [None, "parent", "site", "volume", "acl"])
def test_stopped_copy_pins_approved_data_parent_and_private_integer_child(tmp_path, monkeypatch, fault):
    from netconsole.repositories import v2_integer_site_copy_source as source_copy

    parent = tmp_path / "formal-data"
    parent.mkdir()
    site_path = parent / "2"
    site_path.mkdir()
    volume, parent_id, site_id, guard_id = "ab" * 8, "ba" * 16, "cd" * 16, "dc" * 16
    source = source_copy.TrustedStoppedSiteCopySource(
        site_path, 2, volume, site_id, guard_id, approved_data_root_file_id=parent_id,
    )
    calls = []

    def open_checked(path, held, *, directory, read_control):
        assert path == site_path and directory and read_control
        calls.append("child-held")
        held.callback(calls.append, "child-released")
        return 7, SimpleNamespace(
            volume=int("ff" * 8 if fault == "volume" else volume, 16),
            file_id=bytes.fromhex("ef" * 16 if fault == "site" else site_id),
        )

    def check(handle, *, protected):
        calls.append("child-private")
        assert handle == 7 and protected is False
        if fault == "acl":
            raise ValueError("private child ACL invalid")

    @contextmanager
    def pin(path):
        assert path == parent  # never fall back to treating an inherited child as a protected root
        calls.append("parent-held")
        with ExitStack() as held:
            held.callback(calls.append, "parent-released")
            yield SimpleNamespace(
                canonical_root=parent, volume_id=volume,
                file_id="ab" * 16 if fault == "parent" else parent_id,
                api=SimpleNamespace(open_checked=open_checked), acl=SimpleNamespace(check=check), held=held,
            )

    monkeypatch.setattr(source_copy, "pin_persistent_windows_root", pin)
    if fault:
        with pytest.raises(ValueError, match="independently approved|private child ACL"):
            with source_copy._pin_stopped_copy_source(source):
                pytest.fail("unapproved parent/child yielded copy authority")
    else:
        with source_copy._pin_stopped_copy_source(source) as held:
            assert (held.canonical_root, held.file_id, held.volume_id) == (site_path, site_id, volume)
            assert calls == ["parent-held", "child-held", "child-private"]
    assert calls == (
        ["parent-held", "parent-released"] if fault == "parent"
        else ["parent-held", "child-held", "child-private", "child-released", "parent-released"]
    )


@pytest.mark.skipif(os.name != "nt", reason="requires actual Windows native pins in disposable CONTROL fixture")
def test_native_additive_guard_and_stopped_copy_admission(control_temp, monkeypatch):  # noqa: F811
    from netconsole.core import runtime_environment
    from netconsole.repositories.v2_integer_site_copy_source import (
        StoppedSiteCopyLifecycle, TrustedStoppedSiteCopySource, prepare_stopped_site_copy,
    )
    from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

    root = control_temp / "synthetic-additive-data"
    root.mkdir()
    _acl(root)
    # Explicit isolated CONTROL fixture with actual NTFS identity. Nothing
    # uses the live DATA root or creates a collector/task authorization.
    monkeypatch.setattr(runtime_environment, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    primary_snapshot, additive_snapshot = _snapshot(1), _snapshot(2)
    with pin_persistent_windows_root(root) as pinned:
        primary = bootstrap.IntegerPersistentBootstrapPin(
            pinned.volume_id, pinned.file_id, 1, hashlib.sha256(primary_snapshot).hexdigest(),
        )
        candidate = bootstrap.IntegerPersistentBootstrapPin(
            pinned.volume_id, pinned.file_id, 2, hashlib.sha256(additive_snapshot).hexdigest(),
        )
    primary_result = bootstrap.IntegerPersistentBootstrapOperator(root, primary, primary_snapshot).construct()
    assert _saved_syslog(root, 1) == [(1, "0.0.0.0", 514, 1, 1)]
    before = _tree_bytes(root)
    pin = bootstrap.IntegerPersistentAddSitePin(primary, candidate, primary_result.ready_marker_sha256)
    result = bootstrap.IntegerPersistentAddSiteOperator(root, pin, additive_snapshot).construct()
    assert _saved_syslog(root, 2) == [(2, "0.0.0.0", 514, 1, 1)]
    guard = result.site_directory / bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME
    assert result.collector_guard_file_id and result.collector_guard_file_id != primary_result.collector_guard_file_id
    assert guard.read_bytes() == b""
    with pin_persistent_windows_root(root) as pinned, ExitStack() as held:
        _, site_identity = pinned.api.open_checked(result.site_directory, held, directory=True, read_control=True)
        handle, guard_identity = pinned.api.open_checked(guard, held, directory=False, read_control=True, snapshot_reader=True)
        pinned.acl.check(handle, protected=False)
        site_id = bytes(site_identity.file_id).hex()
        assert bytes(guard_identity.file_id).hex() == result.collector_guard_file_id
        assert f"{int(guard_identity.volume):016x}" == result.root_volume_id
        assert pinned.api.snapshot_length(handle, 0) == 0
    source = TrustedStoppedSiteCopySource(
        result.site_directory, result.site_id, result.root_volume_id, site_id,
        result.collector_guard_file_id, result.ready_marker_sha256,
        approved_data_root_file_id=pin.candidate.root_file_id,
    )
    # The fresh fixture has no runtime owner or active writer. These positive
    # hooks apply only to this isolated newly constructed site.
    lifecycle = StoppedSiteCopyLifecycle(source, stop=lambda: True, drain=lambda: True,
                                         close=lambda: True, release=lambda: True)
    with prepare_stopped_site_copy(source, lifecycle) as plan:
        assert set(plan.excluded_source_controls) == {
            bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME, bootstrap.PERSISTENT_ADD_SITE_MARKER_NAME,
        }
        manifest_paths = {row["path"] for row in json.loads(plan.manifest)["entries"]}
        assert not manifest_paths.intersection(plan.excluded_source_controls)
        # A stopped-copy snapshot handle enforces the actual guard exclusion.
        with ExitStack() as competing:
            with pytest.raises(OSError):
                _Win32().open_checked(guard, competing, directory=False, raw_writer=True)
    assert guard.read_bytes() == b""
    assert {key: (root / key).read_bytes() for key in before} == before


def test_operator_static_import_protects_input_and_primary(prepared, tmp_path, monkeypatch):
    root, approval, original = prepared
    inbox = tmp_path / "private-inbox"
    inbox.mkdir()
    snapshot_path = inbox / "Static.json"
    snapshot_path.write_bytes(_snapshot(2))
    volume, inode = "1234567890abcdef", "00112233445566778899aabbccddeeff"
    calls = []

    class ReadOnlyInbox:
        def open_checked(self, path, _held, **permissions):
            assert path == snapshot_path
            assert permissions == {"directory": False, "read_control": True, "snapshot_reader": True}
            calls.append("open")
            return path, SimpleNamespace(volume=int(volume, 16))

        @staticmethod
        def snapshot_length(path, limit):
            assert limit == static_import.MAX_SNAPSHOT_BYTES
            return path.stat().st_size

        @staticmethod
        def read_snapshot(path, length):
            data = path.read_bytes()
            assert len(data) == length
            return data

    @contextmanager
    def hold_inbox(path):
        assert path in (root, inbox)
        yield SimpleNamespace(
            canonical_root=path,
            volume_id=volume,
            file_id=inode,
            api=ReadOnlyInbox(),
            acl=SimpleNamespace(check=lambda *_a, **_k: calls.append("acl")),
        )

    monkeypatch.setattr(static_import, "pin_operator_private_windows_profile", hold_inbox)

    def run(**override):
        request = {
            "inbox": inbox, "inbox_volume_id": volume, "inbox_file_id": inode, "filename": "Static.json",
        } | override
        return static_import.import_approved_static_snapshot(root, approval, **request)

    with pytest.raises(ValueError, match="filename"):
        run(filename="../Static.json")
    with pytest.raises(ValueError, match="overlaps"):
        run(inbox=root)
    with pytest.raises(ValueError, match="identity changed"):
        run(inbox_file_id="0" * 32)
    assert calls == []
    snapshot_path.write_bytes(_snapshot(1))
    with pytest.raises(ValueError):
        run()
    tampered = _snapshot(2).replace(b"TEST switch", b"TEST tamper", 1)
    snapshot_path.write_bytes(tampered)
    with pytest.raises(ValueError, match="approved digest"):
        run()
    assert _tree_bytes(root) == original
    snapshot_path.write_bytes(_snapshot(2))
    preview = static_import.preview_approved_static_snapshot(
        root, approval, inbox=inbox, inbox_volume_id=volume, inbox_file_id=inode, filename="Static.json",
    )
    assert preview == static_import.StaticCatalogImportPreview(
        2, "TEST line 2", "Static.json", 3, 1, 1, 0, 0, 0, 0, 0, 0, False,
        approval.candidate.static_snapshot_sha256,
    )
    assert _tree_bytes(root) == original and snapshot_path.read_bytes() == _snapshot(2)
    snapshot_path.write_bytes(tampered)
    with pytest.raises(ValueError, match="approved digest"):
        run()  # Preview does not authorize altered bytes.
    assert _tree_bytes(root) == original
    snapshot_path.write_bytes(_snapshot(2))
    result = run()
    assert result.site_id == 2 and result.static_snapshot_sha256 == approval.candidate.static_snapshot_sha256
    assert _read_static(root, 2)[1] == (1, "TEST switch 2", 1)
    assert snapshot_path.read_bytes() == _snapshot(2)
    after = _tree_bytes(root)
    assert {key: after[key] for key in original} == original
    with pytest.raises(FileExistsError):
        run()
    assert _tree_bytes(root) == after
    assert calls == ["open", "acl"] * 6


def test_fresh_formal_site_preserves_explicit_imported_listener_settings(tmp_path):
    payload = json.loads(_snapshot(2))
    payload["schema"] = 4
    payload["records"]["syslog_settings"] = [{
        "site_id": 2, "bind_address": "127.0.0.1", "port": 6514,
        "tcp_enabled": False, "udp_enabled": True,
    }]
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    stage = tmp_path / "2"
    stage.mkdir()
    bootstrap.foundation._build_integer_site(
        stage, 2, snapshot=bootstrap.preflight_static_snapshot(data, expected_site_id=2),
        include_formal_syslog=True,
    )
    assert _saved_syslog(tmp_path, 2) == [(2, "127.0.0.1", 6514, 0, 1)]
    before = _tree_bytes(tmp_path)
    with pytest.raises(ValueError, match="fresh non-TEST stage"):
        bootstrap.foundation._build_integer_site(stage, 2, include_formal_syslog=True)
    assert _tree_bytes(tmp_path) == before


def test_operator_static_import_accepts_schema4_collection_config(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    snapshot = json.dumps({
        "kind": "netconsole-v2-static-snapshot", "schema": 4, "site_id": 2,
        "records": {
            "organizations": [{"org_id": 1, "parent_org_id": None, "kind": "line", "name": "TEST line"}],
            "devices": [], "management_addresses": [], "ports": [], "fit_ap_ac": [],
            "rail_segments": [], "fit_ap_segments": [], "vehicles": [],
            "site_profile": [{"site_id": 2, "display_name": "TEST site", "line_org_id": 1}],
            "syslog_settings": [{
                "site_id": 2, "bind_address": "127.0.0.1", "port": 6514,
                "tcp_enabled": True, "udp_enabled": False,
            }],
        },
    }, sort_keys=True, separators=(",", ":")).encode()
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "Static.json").write_bytes(snapshot)
    data_root = tmp_path / "data"
    data_root.mkdir()
    volume, file_id = "1234567890abcdef", "00112233445566778899aabbccddeeff"
    primary = bootstrap.IntegerPersistentBootstrapPin("0123456789abcdef", file_id, 1, "a" * 64)
    candidate = bootstrap.IntegerPersistentBootstrapPin(
        primary.root_volume_id, primary.root_file_id, 2, hashlib.sha256(snapshot).hexdigest(),
    )
    approval = bootstrap.IntegerPersistentAddSitePin(primary, candidate, "b" * 64)

    class InboxFile:
        @staticmethod
        def open_checked(path, _held, **permissions):
            assert permissions == {"directory": False, "read_control": True, "snapshot_reader": True}
            return path, SimpleNamespace(volume=int(volume, 16))

        @staticmethod
        def snapshot_length(path, limit):
            return min(path.stat().st_size, limit)

        @staticmethod
        def read_snapshot(path, length):
            data = path.read_bytes()
            assert len(data) == length
            return data

    @contextmanager
    def hold_inbox(path):
        yield SimpleNamespace(
            canonical_root=path, volume_id=volume, file_id=file_id, api=InboxFile(),
            acl=SimpleNamespace(check=lambda *_a, **_k: None),
        )

    captured = []

    class FakeAddSiteOperator:
        def __init__(self, root, pin, raw):
            captured.append((root, pin, raw))

        def construct(self):
            return "imported"

    monkeypatch.setattr(static_import, "pin_operator_private_windows_profile", hold_inbox)
    monkeypatch.setattr(static_import.IntegerPersistentBootstrapOperator, "_reject_test_promotion", staticmethod(lambda: None))
    monkeypatch.setattr(static_import, "IntegerPersistentAddSiteOperator", FakeAddSiteOperator)

    preview = static_import.preview_approved_static_snapshot(
        data_root, approval, inbox=inbox, inbox_volume_id=volume, inbox_file_id=file_id, filename="Static.json",
    )
    assert preview.snapshot_schema == 4 and preview.has_syslog_settings
    assert preview.display_name == "TEST site" and preview.organizations == 1 and preview.devices == 0
    assert captured == [] and not list(data_root.iterdir())
    with pytest.raises(ValueError, match="identity changed"):
        static_import.preview_approved_static_snapshot(
            data_root, approval, inbox=inbox, inbox_volume_id=volume, inbox_file_id="0"*32, filename="Static.json",
        )
    assert static_import.import_approved_static_snapshot(
        data_root, approval, inbox=inbox, inbox_volume_id=volume, inbox_file_id=file_id, filename="Static.json",
    ) == "imported"
    assert captured == [(data_root, approval, snapshot)]


@pytest.mark.parametrize("inbox_state", ["valid", "missing", "tampered", "changed_after_preview"])
def test_owner_pipe_imports_only_after_explicit_request(prepared, tmp_path, monkeypatch, inbox_state):
    from io import StringIO
    from threading import Event, Thread

    from fastapi import FastAPI
    import uvicorn

    from netconsole.application.rail_transit.v2_static_catalog_import_approval import ApprovedStaticCatalogImport
    from netconsole.backend import v2_persistent_catalog_child as child
    from netconsole.storage import v2_persistent_bootstrap as native
    from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt

    root, pin, before = prepared
    operator, inbox = tmp_path / "operator", tmp_path / "inbox"
    snapshot = _snapshot(2)
    inbox.mkdir()
    tampered = snapshot.replace(b"TEST switch", b"TEST tamper", 1)
    if inbox_state != "missing":
        (inbox / "Static.json").write_bytes(tampered if inbox_state == "tampered" else snapshot)
    primary = ApprovedCatalogReceipt(
        root, pin.primary.root_volume_id, pin.primary.root_file_id, 1, 3,
        pin.primary.static_snapshot_sha256, pin.primary_ready_marker_sha256,
    )
    volume, file_id = "01" * 8, "ab" * 16
    approval = ApprovedStaticCatalogImport(pin, inbox, volume, file_id)

    class InboxFile:
        def open_checked(self, path, _held, **permissions):
            assert permissions == {"directory": False, "read_control": True, "snapshot_reader": True}
            return path, SimpleNamespace(volume=int(volume, 16))

        @staticmethod
        def snapshot_length(path, limit):
            assert 0 < path.stat().st_size <= limit
            return path.stat().st_size

        @staticmethod
        def read_snapshot(path, length):
            assert len(snapshot) == length
            return path.read_bytes()

    @contextmanager
    def hold_inbox(path):
        assert path == inbox
        yield SimpleNamespace(
            canonical_root=path, volume_id=volume, file_id=file_id, api=InboxFile(),
            acl=SimpleNamespace(check=lambda *_a, **_k: None),
        )

    @contextmanager
    def runtime_only(path):
        assert path == operator / "catalog-runtime"
        yield

    @contextmanager
    def app_owner(enrolled, **_kwargs):
        assert enrolled.site_id == 1
        yield FastAPI()

    def no_export(*_args):
        raise FileNotFoundError("no synthetic export authority")

    monkeypatch.setattr(static_import, "pin_operator_private_windows_profile", hold_inbox)
    monkeypatch.setattr(native, "pin_operator_private_windows_profile", runtime_only)
    monkeypatch.setattr(child, "open_static_export_destination", no_export)
    monkeypatch.setattr(child, "read_fixed_catalog_selection", lambda _: SimpleNamespace(
        location=operator, site_id=1, additive=False,
    ))
    monkeypatch.setattr(child, "read_fixed_catalog_roster", lambda *_: {})
    monkeypatch.setattr(child, "read_approved_catalog_receipt", lambda *_args, **_kwargs: primary)
    monkeypatch.setattr(child, "read_static_catalog_import_approval", lambda *_: approval)
    monkeypatch.setattr(child, "_mount_fixed_renderer", lambda _app: None)
    ready, start = Event(), uvicorn.Server.startup

    async def observe(server, *args, **kwargs):
        await start(server, *args, **kwargs)
        if server.started:
            ready.set()

    monkeypatch.setattr(uvicorn.Server, "startup", observe)
    read_fd, write_fd = os.pipe()
    output, codes = StringIO(), []
    launch_id = "c" * 32
    with os.fdopen(read_fd) as incoming, os.fdopen(write_fd, "w") as sender:
        worker = Thread(target=lambda: codes.append(child.serve_from_parent(
            incoming, output, app_owner=app_owner,
        )), daemon=True)
        worker.start()
        try:
            sender.write(json.dumps({
                "operator_directory": str(operator), "profile": "persistent-readonly", "schema": 1,
                "session_token": "a-synthetic-private-session", "launch_id": launch_id,
            }) + "\n")
            sender.flush()
            assert ready.wait(5) and _tree_bytes(root) == before
            if inbox_state == "changed_after_preview":
                (inbox / "Static.json").write_bytes(tampered)
            message = {"command": "import-static", "request_id": "d" * 32, "site_id": 1, "launch_id": launch_id}
            for request in (message | {"site_id": 2}, message, message, {"command": "shutdown"}):
                sender.write(json.dumps(request) + "\n")
            sender.flush()
            worker.join(10)
        finally:
            sender.close()
            worker.join(10)
    assert not worker.is_alive() and codes == [0]
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert events[0]["site_choices"] == ["1"]
    if inbox_state in ("valid", "changed_after_preview"):
        assert events[0]["import_site_id"] == "2"
        assert events[0]["import_preview"] == {
            "site_id": "2", "display_name": "TEST line 2", "filename": "Static.json", "snapshot_schema": 3,
            "organizations": 1, "devices": 1, "management_addresses": 0, "ports": 0,
            "fit_ap_ac": 0, "rail_segments": 0, "fit_ap_segments": 0, "vehicles": 0,
            "has_syslog_settings": False, "snapshot_sha256": approval.plan.candidate.static_snapshot_sha256,
        }
    else:
        assert "import_preview" not in events[0] and "import_site_id" not in events[0]
    statuses = [event.get("status") for event in events[1:-1]]
    assert statuses == (["failed", "imported", "exists"] if inbox_state == "valid" else ["failed"] * 3)
    assert events[-1] == {"event": "closed"}
    assert {key: (root / key).read_bytes() for key in before} == before
    if inbox_state == "valid":
        assert _read_static(root, 2)[1] == (1, "TEST switch 2", 1)
        assert (inbox / "Static.json").read_bytes() == snapshot
    else:
        assert _tree_bytes(root) == before
        if inbox_state != "missing":
            assert (inbox / "Static.json").read_bytes() == tampered
    assert not operator.exists()


def test_additive_import_reads_actual_versioned_primary_marker(prepared):
    root,pin,_=prepared
    marker=root/bootstrap.PERSISTENT_MARKER_NAME
    current=json.loads(marker.read_bytes())
    current["catalog_generation"]=7
    actual=json.dumps(current,sort_keys=True,separators=(",",":")).encode()
    marker.write_bytes(actual)
    current_pin=bootstrap.IntegerPersistentAddSitePin(pin.primary,pin.candidate,hashlib.sha256(actual).hexdigest())
    before=_tree_bytes(root)
    result=bootstrap.IntegerPersistentAddSiteOperator(root,current_pin,_snapshot(2)).construct()
    assert json.loads(result.marker.read_bytes())["primary_ready_marker_sha256"]==current_pin.primary_ready_marker_sha256
    assert marker.read_bytes()==actual
    assert {key:(root/key).read_bytes() for key in before}==before


def test_additive_import_rejects_invalid_actual_generation_even_with_matching_digest(prepared):
    root,pin,_=prepared
    marker=root/bootstrap.PERSISTENT_MARKER_NAME
    current=json.loads(marker.read_bytes())
    current["catalog_generation"]=True
    actual=json.dumps(current,sort_keys=True,separators=(",",":")).encode()
    marker.write_bytes(actual)
    invalid=bootstrap.IntegerPersistentAddSitePin(pin.primary,pin.candidate,hashlib.sha256(actual).hexdigest())
    before=_tree_bytes(root)
    with pytest.raises(ValueError):
        bootstrap.IntegerPersistentAddSiteOperator(root,invalid,_snapshot(2)).construct()
    assert _tree_bytes(root)==before
