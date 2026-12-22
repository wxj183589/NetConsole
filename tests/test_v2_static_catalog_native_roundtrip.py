from contextlib import closing, contextmanager
import hashlib
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest
from test_v2_product_quick_ping_native_control import _acl, control_temp  # noqa: F401

from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.application.rail_transit import v2_static_catalog_import as static_import
from netconsole.application.rail_transit import v2_static_catalog_import_approval as import_approval
from netconsole.backend import v2_static_catalog_import_prepare as import_prepare
from netconsole.application.rail_transit import v2_static_catalog_publish as publisher
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt
from netconsole.storage import v2_persistent_bootstrap as storage_bootstrap


def _snapshot(root, site_id):
    site = initialize_integer_site(root, site_id)
    line = site.register_organization(f"Synthetic line {site_id}", "line")
    site.register_site_profile(f"Synthetic site {site_id}", line)
    site.register_device(f"Synthetic switch {site_id}")
    return site.export_static_snapshot(include_site_profile=True)


def _tree_bytes(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*") if path.is_file()
    }


def test_static_export_to_independently_approved_import_round_trip_with_native_seam(tmp_path, monkeypatch):
    """A real Static export can enter the approved inbox without renaming or UUID data."""
    primary_site_id = 9007199254740993
    source_site_id = 9007199254740994
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)

    source_root = tmp_path / "source-site"
    source_root.mkdir()
    source = initialize_integer_site(source_root, source_site_id)
    line = source.register_organization(f"Synthetic line {source_site_id}", "line")
    source.register_site_profile(f"Synthetic site {source_site_id}", line)
    source.register_device(f"Synthetic switch {source_site_id}")
    scope = SimpleNamespace(site_id=source_site_id, active=lambda: True, _open=source._open)
    snapshot = export_static_catalog(scope, site_id=source_site_id)
    assert snapshot == source.export_static_snapshot(include_site_profile=True)

    export_dir = tmp_path / "approved-exports"
    export_dir.mkdir()
    export_volume_id, export_file_id = "90" * 8, "ab" * 16
    held = SimpleNamespace(
        canonical_root=export_dir,
        volume_id=export_volume_id,
        api=SimpleNamespace(
            open_checked=lambda *_a, **_k: (object(), SimpleNamespace(volume=int(export_volume_id, 16))),
        ),
        acl=SimpleNamespace(check=lambda *_a, **_k: None),
    )

    def no_clobber(source_path, target_path):
        if source_path.is_dir():
            source_path.rename(target_path)
        else:
            os.link(source_path, target_path)
            source_path.unlink()

    monkeypatch.setattr(publisher, "_rename_no_replace", no_clobber)
    filename = f"NetConsole-V2-Static-{source_site_id}.json"
    publisher.publish_static_catalog_export(held, filename, snapshot, site_id=source_site_id)
    exported = export_dir / filename
    assert exported.read_bytes() == snapshot

    target_root = tmp_path / "target-root"
    target_root.mkdir()
    primary_seed = tmp_path / "primary-seed"
    primary_seed.mkdir()
    primary_snapshot = _snapshot(primary_seed, primary_site_id)
    volume_id, root_file_id = "12" * 8, "34" * 16
    primary = bootstrap.IntegerPersistentBootstrapPin(
        volume_id, root_file_id, str(primary_site_id), hashlib.sha256(primary_snapshot).hexdigest(),
    )
    ready = bootstrap._marker_bytes(primary, state="READY")
    (target_root / bootstrap.PERSISTENT_MARKER_NAME).write_bytes(ready)
    (target_root / str(primary_site_id)).mkdir()
    bootstrap.foundation._build_integer_site(
        target_root / str(primary_site_id), primary_site_id,
        snapshot=bootstrap.preflight_static_snapshot(primary_snapshot, expected_site_id=primary_site_id),
    )
    before_primary = _tree_bytes(target_root / str(primary_site_id))

    operator = tmp_path / "NetConsole-V2-Operator"
    inbox = tmp_path / "approved-inbox"
    operator.mkdir()
    inbox.mkdir()
    inbox_volume_id, inbox_file_id = "56" * 8, "78" * 16
    export_record = {
        "directory": str(export_dir), "file_id": export_file_id, "kind": "netconsole-v2-static-export-target",
        "schema": 1, "volume_id": export_volume_id,
    }
    (operator / "catalog-export-target.json").write_bytes(
        json.dumps(export_record, sort_keys=True, separators=(",", ":")).encode(),
    )
    record = {
        "candidate_site_id": str(source_site_id),
        "filename": filename,
        "inbox": str(inbox),
        "inbox_file_id": inbox_file_id,
        "inbox_volume_id": inbox_volume_id,
        "kind": "netconsole-v2-static-import-approval",
        "primary_ready_marker_sha256": hashlib.sha256(ready).hexdigest(),
        "primary_site_id": str(primary_site_id),
        "schema": 2,
        "static_snapshot_sha256": hashlib.sha256(snapshot).hexdigest(),
    }
    (operator / "catalog-static-import.json").write_bytes(
        json.dumps(record, sort_keys=True, separators=(",", ":")).encode(),
    )

    class NativeFiles:
        @staticmethod
        def open_checked(path, _held, **permissions):
            if permissions.get("directory"):
                assert permissions == {"directory": True, "read_control": True}
                volume = export_volume_id if path == export_dir or path.is_relative_to(export_dir) else (
                    inbox_volume_id if path == inbox or path.is_relative_to(inbox) else volume_id
                )
                return path, SimpleNamespace(volume=int(volume, 16), file_id=b"d" * 16)
            assert permissions == {"directory": False, "read_control": True, "snapshot_reader": True}
            volume = export_volume_id if path == export_dir / filename else (
                inbox_volume_id if path == inbox / filename else volume_id
            )
            file_id = b"g" * 16 if path.name == bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME else b"f" * 16
            return path, SimpleNamespace(volume=int(volume, 16), file_id=file_id)

        @staticmethod
        def create_empty_raw_slot(path, _held):
            path.touch(exist_ok=False)
            return path, SimpleNamespace(volume=int(volume_id, 16), file_id=b"g" * 16)

        @staticmethod
        def snapshot_length(path, limit):
            size = path.stat().st_size
            assert size <= limit
            return size

        @staticmethod
        def read_snapshot(path, length):
            data = path.read_bytes()
            assert len(data) == length
            return data

    @contextmanager
    def hold_private(path):
        if path == operator:
            yield SimpleNamespace(
                canonical_root=operator, volume_id=volume_id, file_id="9a" * 16,
                api=NativeFiles(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
            )
        elif path == inbox:
            yield SimpleNamespace(
                canonical_root=inbox, volume_id=inbox_volume_id, file_id=inbox_file_id,
                api=NativeFiles(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
            )
        elif path == export_dir:
            yield SimpleNamespace(
                canonical_root=export_dir, volume_id=export_volume_id, file_id=export_file_id,
                api=NativeFiles(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
            )
        else:
            raise AssertionError(f"unexpected private profile: {path}")

    monkeypatch.setattr(import_approval, "pin_operator_private_windows_profile", hold_private)
    monkeypatch.setattr(static_import, "pin_operator_private_windows_profile", hold_private)
    monkeypatch.setattr(import_prepare, "pin_operator_private_windows_profile", hold_private)
    monkeypatch.setattr(publisher, "pin_operator_private_windows_profile", hold_private)
    monkeypatch.setattr(storage_bootstrap, "pin_operator_private_windows_profile", hold_private)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.SERVER)

    candidate = bootstrap.IntegerPersistentBootstrapPin(
        volume_id, root_file_id, str(source_site_id), hashlib.sha256(snapshot).hexdigest(),
    )

    @contextmanager
    def admit_root(path, expected):
        assert path == target_root and expected == candidate
        yield SimpleNamespace(
            canonical_root=target_root, volume_id=volume_id, file_id=root_file_id,
            api=NativeFiles(), acl=SimpleNamespace(check=lambda *_a, **_k: None),
        )

    monkeypatch.setattr(bootstrap, "_open_persistent_root", admit_root)
    monkeypatch.setattr(bootstrap, "_rename_no_replace", no_clobber)
    monkeypatch.setattr(bootstrap, "_write_marker_handle", lambda *_args: None)
    primary_receipt = ApprovedCatalogReceipt(
        target_root, volume_id, root_file_id, primary_site_id, 3,
        hashlib.sha256(primary_snapshot).hexdigest(), hashlib.sha256(ready).hexdigest(),
    )
    approved_static = import_approval.ApprovedStaticCatalogImport(
        bootstrap.IntegerPersistentAddSitePin(
            primary, candidate, hashlib.sha256(ready).hexdigest(),
        ), inbox, inbox_volume_id, inbox_file_id, filename,
    )
    selection = SimpleNamespace(additive=False, location=SimpleNamespace(directory=operator))
    monkeypatch.setattr(
        import_prepare, "_read_approved_import",
        lambda _operator: (selection, primary_receipt, approved_static),
    )

    with pytest.raises(PermissionError, match="confirmation"):
        import_prepare.prepare_static_catalog_import(
            operator, filename, review=lambda *_: None, confirm=lambda: False,
        )
    assert not (inbox / filename).exists()
    reviewed = []
    prepared = import_prepare.prepare_static_catalog_import(
        operator, filename, review=lambda approved, digest: reviewed.append((approved.target_site_id, digest)),
        confirm=lambda: True,
    )
    assert prepared == (source_site_id, filename, hashlib.sha256(snapshot).hexdigest())
    assert reviewed == [(source_site_id, prepared[2])]
    assert (inbox / filename).read_bytes() == snapshot
    with pytest.raises(FileExistsError):
        import_prepare.prepare_static_catalog_import(
            operator, filename, review=lambda *_: pytest.fail("occupied inbox must not reach confirmation"),
            confirm=lambda: pytest.fail("occupied inbox must not confirm"),
        )

    approved = import_approval.read_static_catalog_import_approval(operator, primary_receipt)
    assert approved.target_site_id == source_site_id and approved.filename == filename
    approved.apply(target_root)

    with closing(sqlite3.connect(target_root / str(source_site_id) / "static.sqlite3")) as db:
        assert db.execute("SELECT site_id, domain FROM site_meta").fetchone() == (source_site_id, "static")
        assert db.execute("SELECT name FROM devices").fetchone() == (f"Synthetic switch {source_site_id}",)
    assert _tree_bytes(target_root / str(primary_site_id)) == before_primary
    assert exported.read_bytes() == snapshot
    assert (inbox / filename).read_bytes() == snapshot


@pytest.mark.skipif(os.name != "nt", reason="requires actual local NTFS native handles")
def test_windows_native_static_export_and_additive_import(control_temp, tmp_path, monkeypatch):  # noqa: F811
    """Real native protected export, independent inbox receipt and additive DATA publication."""
    from netconsole.core import runtime_environment
    from netconsole.core.v2_integer_identity import encode_id
    from netconsole.storage.v2_persistent_bootstrap import (
        pin_operator_private_windows_profile, pin_persistent_windows_root,
    )

    primary_id, candidate_id = 9007199254740993, 9007199254740994
    primary_seed, candidate_seed = tmp_path / "seed-a", tmp_path / "seed-b"
    primary_seed.mkdir()
    candidate_seed.mkdir()
    a, b = _snapshot(primary_seed, primary_id), _snapshot(candidate_seed, candidate_id)

    root, operator, exports, inbox = [control_temp / name for name in ("synthetic-data", "NetConsole-V2-Operator", "exports", "inbox")]
    for item in (root, operator, exports, inbox):
        item.mkdir()
        _acl(item)
    monkeypatch.setattr(runtime_environment, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    with pin_persistent_windows_root(root) as pinned:
        primary = bootstrap.IntegerPersistentBootstrapPin(
            pinned.volume_id, pinned.file_id, encode_id(primary_id), hashlib.sha256(a).hexdigest(),
        )
    result = bootstrap.IntegerPersistentBootstrapOperator(root, primary, a).construct()
    before = _tree_bytes(root / str(primary_id))
    filename = f"NetConsole-V2-Static-{candidate_id}.json"
    with pin_operator_private_windows_profile(exports) as held:
        publisher.publish_static_catalog_export(held, filename, b, site_id=candidate_id)
        with pytest.raises((FileExistsError, ValueError, OSError)):
            publisher.publish_static_catalog_export(held, filename, b, site_id=candidate_id)
    assert (exports / filename).read_bytes() == b
    control = operator / "catalog-control"
    control.mkdir()
    _acl(control)

    def record_file(path, record):
        path.write_bytes(json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())

    with pin_operator_private_windows_profile(control) as selected:
        record_file(operator / "catalog-selection.json", {
            "kind": "netconsole-v2-catalog-selection", "schema": 1, "site_id": encode_id(primary_id),
            "volume_id": selected.volume_id, "file_id": selected.file_id,
        })
    record_file(control / "catalog-enrollment.json", {
        "kind": "netconsole-v2-catalog-enrollment", "schema": 1, "site_id": encode_id(primary_id),
        "state": "READY", "root": str(root), "site_schema": 3, "root_volume_id": primary.root_volume_id,
        "root_file_id": primary.root_file_id, "static_snapshot_sha256": primary.static_snapshot_sha256,
        "ready_marker_sha256": result.ready_marker_sha256,
    })
    with pin_operator_private_windows_profile(exports) as source:
        record_file(operator / "catalog-export-target.json", {
            "kind": "netconsole-v2-static-export-target", "schema": 1, "directory": str(exports),
            "volume_id": source.volume_id, "file_id": source.file_id,
        })
    with pin_operator_private_windows_profile(inbox) as source:
        record = {
            "candidate_site_id": encode_id(candidate_id), "filename": filename,
            "inbox": str(inbox), "inbox_file_id": source.file_id, "inbox_volume_id": source.volume_id,
            "kind": "netconsole-v2-static-import-approval", "primary_ready_marker_sha256": result.ready_marker_sha256,
            "primary_site_id": encode_id(primary_id), "schema": 2, "static_snapshot_sha256": hashlib.sha256(b).hexdigest(),
        }
    (operator / "catalog-static-import.json").write_bytes(
        json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(),
    )
    with pytest.raises(PermissionError):
        import_prepare.prepare_static_catalog_import(operator, filename, review=lambda *_: None, confirm=lambda: False)
    assert not (inbox / filename).exists()
    reviewed = []
    prepared = import_prepare.prepare_static_catalog_import(
        operator, filename, review=lambda approved, digest: reviewed.append((approved.target_site_id, digest)),
        confirm=lambda: True,
    )
    assert prepared == (candidate_id, filename, hashlib.sha256(b).hexdigest())
    assert reviewed == [(candidate_id, prepared[2])]
    with pytest.raises(FileExistsError):
        import_prepare.prepare_static_catalog_import(operator, filename, review=lambda *_: None, confirm=lambda: True)
    assert _tree_bytes(root / str(primary_id)) == before
    receipt = ApprovedCatalogReceipt(root, primary.root_volume_id, primary.root_file_id, primary_id, 3,
                                     primary.static_snapshot_sha256, result.ready_marker_sha256)
    approved = import_approval.read_static_catalog_import_approval(operator, receipt)
    assert approved.filename == filename and approved.target_site_id == candidate_id
    approved.apply(root)
    assert _tree_bytes(root / str(primary_id)) == before
    assert (inbox / filename).read_bytes() == b == (exports / filename).read_bytes()
    assert (root / str(candidate_id) / bootstrap.PERSISTENT_COLLECTOR_GUARD_NAME).read_bytes() == b""
    with pytest.raises((FileExistsError, ValueError, OSError)):
        approved.apply(root)
    assert _tree_bytes(root / str(primary_id)) == before
