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
            open_checked=lambda path, *_a, **_k: (path, SimpleNamespace(volume=int(export_volume_id, 16))),
            snapshot_length=lambda path, limit: min(path.stat().st_size, limit),
            read_snapshot=lambda path, _length: path.read_bytes(),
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


def _add_schema9_vehicle_assignment(site, organization, vehicle):
    from netconsole.repositories.v2_integer_foundation import _create_vehicle_assignment_schema
    from netconsole.repositories.v2_persistent_rail_base_data import add_vehicle_device_address_assignment

    device = site.register_device("Synthetic MR", kind="mr", org_id=organization)
    address = site.register_management_address(device, "PRIMARY", "192.0.2.90")
    with closing(site._open("static", writable=True)) as db, db:
        _create_vehicle_assignment_schema(db)
    return add_vehicle_device_address_assignment(
        site, vehicle_id=vehicle, device_id=device, address_id=address, role="PRIMARY",
        expected_address="192.0.2.90", effective_from="2026-12-24T00:00:00.000Z",
    )


def _complete_static_http_export(tmp_path, monkeypatch, schema):
    """Use normal authenticated export route over an isolated source fixture."""
    from fastapi.testclient import TestClient
    from netconsole.backend import v2_persistent_catalog as service
    from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
    from netconsole.repositories import v2_persistent_rail_placement as placement

    source_root = tmp_path / "complete-source"
    source_root.mkdir()
    site_id = 9007199254740993
    source = initialize_integer_site(source_root, site_id)
    line = source.register_organization("Line", "line")
    station = source.register_organization("Station", "station", parent_id=line)
    station2 = source.register_organization("Station 2", "station", parent_id=line)
    depot = source.register_organization("Depot", "depot", parent_id=line)
    yard = source.register_organization("Yard", "parking_yard", parent_id=line)
    ac = source.register_device("AC", kind="ac", org_id=station)
    ap = source.register_device("AP", kind="fit_ap", org_id=depot)
    source.register_site_profile("Independent site", line)
    source.enroll_fit_ap(ap, ac)
    source.register_management_address(ac, "PRIMARY", "192.0.2.10")
    source.register_management_address(ac, "BACKUP", "192.0.2.11")
    source.register_port(ac, "synthetic-uplink")
    segment = source.register_rail_segment(station, station2, "UP")
    if schema == 16:
        with monkeypatch.context() as clock:
            clock.setattr(placement, "_assignment_timestamp", lambda: "2026-12-29T05:00:00.000Z")
            assert placement.add_rail_placement(source, ap, segment, allow_period_schema=True)
            clock.setattr(placement, "_assignment_timestamp", lambda: "2026-12-29T05:00:00.001Z")
            assert placement.remove_rail_placement(source, ap, segment)
            assert placement.add_rail_placement(source, ap, segment)
    else:
        source.assign_fit_ap_segment(ap, segment)
    vehicle = source.register_vehicle("V-001", home_org_id=yard)
    source.set_syslog_settings(bind_address="127.0.0.1", port=6514, udp_enabled=False)
    if schema == 9:
        _add_schema9_vehicle_assignment(source, yard, vehicle)
    before = _tree_bytes(source.directory)

    @contextmanager
    def fixture_scope(_enrollment, *, hold_files: bool = True):
        # This source is an authenticated closed read-only Catalog. Only a
        # separately approved writer may request an unheld reader probe.
        assert hold_files is True
        yield SimpleNamespace(site_id=site_id, active=lambda: True, _open=source._open)

    with monkeypatch.context() as fixture:
        fixture.setattr(service, "open_pinned_catalog_scope", fixture_scope)
        enrollment = TrustedV2CatalogEnrollment(source_root, site_id, "a"*64)
        with service.open_v2_persistent_catalog(enrollment, session_token="q"*32, launch_id="b"*32) as app, TestClient(app) as client:
            response = client.get("/api/v2/integer/static-snapshot", params={"site_id": str(site_id)},
                                  headers={"x-netconsole-session": "q"*32})
            assert response.status_code == 200
            exported = response.json()
            assert exported["schema"] == schema
            assert exported["records"]["fit_ap_segments"] == [{"fit_ap_id": ap, "segment_id": segment}]
            if schema == 16:
                periods = exported["records"]["fit_ap_segment_assignment_periods"]
                assert [row["effective_until"] for row in periods] == ["2026-12-29T05:00:00.001Z", None]
    assert _tree_bytes(source.directory) == before
    return source, before, response.content, ac, ap


def _assert_first_import_readback(root, result, snapshot, ac, ap):
    from fastapi.testclient import TestClient
    from netconsole.backend.v2_persistent_catalog import open_v2_persistent_catalog
    from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment

    pin = TrustedV2CatalogEnrollment(
        root, result.site_id, result.ready_marker_sha256, result.root_volume_id,
        result.root_file_id, result.static_snapshot_sha256,
    )
    headers = {"x-netconsole-session": "q"*32}
    query = {"site_id": str(result.site_id)}
    before = _tree_bytes(root)
    # Check that new DATA returns the original canonical bytes under fresh launches.
    for launch in ("b"*32, "c"*32):
        with open_v2_persistent_catalog(pin, session_token="q"*32, launch_id=launch) as app, TestClient(app) as client:
            response = client.get("/api/v2/integer/static-snapshot", params=query, headers=headers)
            assert response.status_code == 200 and response.content == snapshot
            profile = client.get("/api/v2/integer/catalog/site-profile", params=query, headers=headers).json()["site_profile"]
            assert profile["display_name"] == "Independent site"
            assert len(client.get("/api/v2/integer/catalog/organizations", params=query, headers=headers).json()["items"]) == 5
            detail = client.get(f"/api/v2/integer/catalog/devices/{ap}", params=query, headers=headers).json()
            assert detail["controller_id"] == ac
            addresses = client.get(f"/api/v2/integer/catalog/devices/{ac}", params=query, headers=headers).json()
            assert {row["role"] for row in addresses["addresses"]["items"]} == {"PRIMARY", "BACKUP"}
            assert addresses["ports"]["items"][0]["name"] == "synthetic-uplink"
    assert _tree_bytes(root) == before
    return before



def _first_import_receipt(root, pin, kw):
    return {"kind": "netconsole-v2-static-import-approval", "schema": 3,
            "root": str(root), "root_volume_id": pin.root_volume_id, "root_file_id": pin.root_file_id,
            "candidate_site_id": pin.site_id, "static_snapshot_sha256": pin.static_snapshot_sha256,
            **kw, "inbox": str(kw["inbox"])}

@pytest.mark.parametrize("schema", [4, 9, 16])
def test_first_site_import_complete_static_with_synthetic_native_seam(tmp_path, monkeypatch, capsys, schema):
    """Actual bootstrap/SQLite/HTTP; only NTFS primitives are synthetic."""
    from netconsole.repositories import v2_persistent_catalog as catalog

    source, before_source, snapshot, ac, ap = _complete_static_http_export(tmp_path, monkeypatch, schema)
    root, inbox, operator = tmp_path / "fresh-data", tmp_path / "inbox", tmp_path / "NetConsole-V2-Operator"
    root.mkdir()
    inbox.mkdir()
    operator.mkdir()
    filename = f"NetConsole-V2-Static-{source.site_id}.json"
    (inbox / filename).write_bytes(snapshot)
    volume = "12"*8

    class NativeFiles:
        def __init__(self):
            self.receipt_offset = {}

        @staticmethod
        def identity(path):
            return SimpleNamespace(volume=int(volume, 16), file_id=path.stat().st_ino.to_bytes(16, "big"))

        def open_checked(self, path, _held, **permissions):
            assert path.is_dir() if permissions["directory"] else path.is_file()
            assert not path.is_symlink()
            if path.name == "catalog-static-import.json":
                self.receipt_offset[path] = 0
            return path, self.identity(path)

        def rewind(self, path):
            self.receipt_offset[path] = 0

        def create_empty_raw_slot(self, path, _held):
            path.touch(exist_ok=False)
            return path, self.identity(path)

        @staticmethod
        def snapshot_length(path, limit):
            length = path.stat().st_size
            assert length <= limit
            return length

        def read_snapshot(self, path, length):
            raw = path.read_bytes()
            if path in self.receipt_offset:
                offset = self.receipt_offset[path]
                raw = raw[offset:offset + length]
                self.receipt_offset[path] = offset + len(raw)
            assert len(raw) == length
            return raw

        @staticmethod
        def snapshot_chunks(path, length):
            data = path.read_bytes()
            assert len(data) == length
            yield data[:100]

    from contextlib import ExitStack
    native = NativeFiles()
    acl = SimpleNamespace(check=lambda *_a, **_kw: None)

    @contextmanager
    def hold(path):
        assert path in (root, inbox, operator)
        with ExitStack() as held:
            yield SimpleNamespace(canonical_root=path, volume_id=volume, file_id=native.identity(path).file_id.hex(),
                                  api=native, acl=acl, held=held)

    monkeypatch.setattr(static_import, "pin_operator_private_windows_profile", hold)
    monkeypatch.setattr(import_approval, "pin_operator_private_windows_profile", hold)
    monkeypatch.setattr(import_prepare, "pin_operator_private_windows_profile", hold)
    monkeypatch.setattr(bootstrap, "pin_persistent_windows_root", hold)
    monkeypatch.setattr(storage_bootstrap, "pin_persistent_windows_root", hold)
    monkeypatch.setattr(catalog, "_Win32", lambda: native)
    monkeypatch.setattr(catalog, "_PrivateCaptureAcl", lambda: acl)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(bootstrap, "_write_marker_handle", lambda path, data: path.write_bytes(data))

    def rename(source_path, destination):
        assert not destination.exists()
        source_path.rename(destination)

    monkeypatch.setattr(bootstrap, "_rename_no_replace", rename)
    approval = bootstrap.IntegerPersistentBootstrapPin(
        volume, native.identity(root).file_id.hex(), str(source.site_id), hashlib.sha256(snapshot).hexdigest(),
    )
    kw = {"inbox": inbox, "inbox_volume_id": volume, "inbox_file_id": native.identity(inbox).file_id.hex(),
          "filename": filename}
    wrong = bootstrap.IntegerPersistentBootstrapPin(volume, approval.root_file_id, str(source.site_id), "d"*64)
    with pytest.raises(ValueError, match="approved digest"):
        static_import.import_approved_static_snapshot(root, wrong, **kw)
    assert list(root.iterdir()) == []
    with pytest.raises(ValueError, match="inbox identity"):
        static_import.import_approved_static_snapshot(root, approval, **(kw | {"inbox_file_id": "a"*32}))
    assert list(root.iterdir()) == []
    wrong_site = bootstrap.IntegerPersistentBootstrapPin(
        volume, approval.root_file_id, 1, approval.static_snapshot_sha256,
    )
    with pytest.raises(ValueError, match="site"):
        static_import.import_approved_static_snapshot(root, wrong_site, **kw)
    assert list(root.iterdir()) == []
    receipt = operator / "catalog-static-import.json"
    record = _first_import_receipt(root, approval, kw)
    def write_receipt(value):
        receipt.write_bytes(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
    for changes in ({"schema": 2}, {"root": str(inbox)}, {"filename": "../Static.json"},
                    {"inbox_file_id": "a"*32}, {"static_snapshot_sha256": "d"*64}):
        write_receipt(record | changes)
        with pytest.raises((ValueError, PermissionError)):
            import_prepare.import_first_approved_static_catalog(
                operator, review=lambda *_: pytest.fail("bad receipt reached review"), confirm=lambda: True,
            )
        assert list(root.iterdir()) == []
    write_receipt(record)
    preview = static_import.preview_approved_static_snapshot(root, approval, **kw)
    assert preview.snapshot_schema == schema
    assert preview.vehicle_device_address_assignments == (1 if schema == 9 else None)
    assert preview.fit_ap_segment_assignment_periods == (2 if schema == 16 else None)
    assert preview.snapshot_sha256 == approval.static_snapshot_sha256
    assert list(root.iterdir()) == []
    reviewed = []
    with pytest.raises(PermissionError, match="confirmation"):
        import_prepare.import_first_approved_static_catalog(
            operator, review=lambda *fields: reviewed.append(fields), confirm=lambda: False,
        )
    assert reviewed == [(filename, "Independent site")] and list(root.iterdir()) == []
    def change_receipt():
        write_receipt(record | {"filename": "Other.json"})
        return True
    with pytest.raises(PermissionError, match="changed"):
        import_prepare.import_first_approved_static_catalog(operator, review=lambda *_: None, confirm=change_receipt)
    assert list(root.iterdir()) == []
    write_receipt(record)
    control_before = _tree_bytes(operator)
    imported = []
    first_import = import_prepare.import_first_approved_static_catalog
    def observed_import(*args, **kwargs):
        result = first_import(*args, **kwargs)
        imported.append(result)
        return result
    prompts = []
    monkeypatch.setattr(import_prepare, "_local_console", lambda **_: True)
    monkeypatch.setattr(import_prepare, "_windows_operator_directory", lambda: operator)
    monkeypatch.setattr(import_prepare, "import_first_approved_static_catalog", observed_import)
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or "IMPORT")
    assert import_prepare.main(["--confirm-first-import"]) == 0
    result, = imported
    assert prompts == ["Import this approved package? Type IMPORT: "]
    output = capsys.readouterr().out
    assert filename in output and "Independent site" in output and "separate READY enrollment" in output
    assert _tree_bytes(operator) == control_before  # no enrollment or launch grant produced
    before = _assert_first_import_readback(root, result, snapshot, ac, ap)
    with pytest.raises(FileExistsError):
        static_import.import_approved_static_snapshot(root, approval, **kw)
    assert _tree_bytes(root) == before
    assert _tree_bytes(source.directory) == before_source and (inbox / filename).read_bytes() == snapshot

    # A true fault after marker reservation leaves the original bootstrap's
    # INCOMPLETE evidence, not a falsely READY/reinitialized site.
    failed = tmp_path / "failed-fresh"
    failed.mkdir()
    root = failed  # admit this new disposable root, with its own identity
    failure_pin = bootstrap.IntegerPersistentBootstrapPin(
        volume, native.identity(root).file_id.hex(), str(source.site_id), hashlib.sha256(snapshot).hexdigest(),
    )
    def fail_build(stage, *args, **kwargs):
        (stage / "interrupted").write_bytes(b"retain")
        raise OSError("synthetic interrupted first import")
    monkeypatch.setattr(bootstrap.foundation, "_build_integer_site", fail_build)
    with pytest.raises(OSError, match="interrupted"):
        static_import.import_approved_static_snapshot(root, failure_pin, **kw)
    evidence = _tree_bytes(root)
    assert json.loads((root / bootstrap.PERSISTENT_MARKER_NAME).read_bytes())["state"] == "INCOMPLETE"
    assert not (root / str(source.site_id)).exists()
    with pytest.raises(FileExistsError):
        static_import.import_approved_static_snapshot(root, failure_pin, **kw)
    assert _tree_bytes(root) == evidence


@pytest.mark.skipif(os.name != "nt", reason="requires actual private NTFS first-site admission")
@pytest.mark.parametrize("schema", [4, 9, 16])
def test_windows_native_first_site_import_complete_static(control_temp, tmp_path, monkeypatch, schema):  # noqa: F811
    from netconsole.core import runtime_environment
    from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile, pin_persistent_windows_root

    source, before_source, snapshot, ac, ap = _complete_static_http_export(tmp_path, monkeypatch, schema)
    root, inbox, operator = control_temp / "fresh-data", control_temp / "first-import-inbox", control_temp / "NetConsole-V2-Operator"
    for path in (root, inbox, operator):
        path.mkdir()
        _acl(path)
    filename = f"NetConsole-V2-Static-{source.site_id}.json"
    with pin_operator_private_windows_profile(inbox) as held:
        publisher.publish_static_catalog_export(held, filename, snapshot, site_id=source.site_id)
        kw = {"inbox": inbox, "inbox_volume_id": held.volume_id, "inbox_file_id": held.file_id, "filename": filename}
    monkeypatch.setattr(runtime_environment, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(bootstrap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    with pin_persistent_windows_root(root) as held:
        pin = bootstrap.IntegerPersistentBootstrapPin(
            held.volume_id, held.file_id, str(source.site_id), hashlib.sha256(snapshot).hexdigest(),
        )
    (operator / "catalog-static-import.json").write_bytes(json.dumps(
        _first_import_receipt(root, pin, kw), sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode())
    preview = static_import.preview_approved_static_snapshot(root, pin, **kw)
    assert preview.snapshot_schema == schema
    assert preview.vehicle_device_address_assignments == (1 if schema == 9 else None)
    assert preview.fit_ap_segment_assignment_periods == (2 if schema == 16 else None)
    control_before = _tree_bytes(operator)
    result = import_prepare.import_first_approved_static_catalog(
        operator, review=lambda name, site: (name == filename and site == "Independent site"), confirm=lambda: True,
    )
    assert _tree_bytes(operator) == control_before
    before = _assert_first_import_readback(root, result, snapshot, ac, ap)
    with pytest.raises(FileExistsError):
        static_import.import_approved_static_snapshot(root, pin, **kw)
    assert _tree_bytes(root) == before
    assert _tree_bytes(source.directory) == before_source and (inbox / filename).read_bytes() == snapshot
