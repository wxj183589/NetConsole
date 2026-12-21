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
    }
    assert {key: (root / key).read_bytes() for key in before} == before
    assert _read_static(root, 1) == ((1, "static", bootstrap.foundation._SCHEMA_VERSION), (1, "TEST switch 1", 1))
    assert _read_static(root, 2) == ((2, "static", bootstrap.foundation._SCHEMA_VERSION), (1, "TEST switch 2", 1))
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

def test_inconsistent_staged_database_cannot_get_receipt(prepared, monkeypatch):
    root, pin, before = prepared
    real_build = bootstrap.foundation._build_integer_site

    def build_then_corrupt(stage, site_id, *, snapshot):
        real_build(stage, site_id, snapshot=snapshot)
        with closing(sqlite3.connect(stage / "history.sqlite3")) as db, db:
            db.execute("UPDATE site_meta SET site_id = ?", (site_id + 1,))

    monkeypatch.setattr(bootstrap.foundation, "_build_integer_site", build_then_corrupt)
    with pytest.raises(ValueError, match="failed its foundation verification"):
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
    result = run()
    assert result.site_id == 2 and result.static_snapshot_sha256 == approval.candidate.static_snapshot_sha256
    assert _read_static(root, 2)[1] == (1, "TEST switch 2", 1)
    assert snapshot_path.read_bytes() == _snapshot(2)
    after = _tree_bytes(root)
    assert {key: after[key] for key in original} == original
    with pytest.raises(FileExistsError):
        run()
    assert _tree_bytes(root) == after
    assert calls == ["open", "acl"] * 4
