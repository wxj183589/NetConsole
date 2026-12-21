from contextlib import contextmanager
import json
import os
from types import SimpleNamespace

import pytest

from netconsole.application.rail_transit import v2_static_catalog_publish as publisher
from netconsole.repositories import v2_integer_foundation as foundation


@pytest.fixture
def fixture_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    monkeypatch.setattr(foundation, "test_data_root_base", lambda: tmp_path)
    root = tmp_path / "_runs" / "snapshot-publish" / "fixture"
    root.mkdir(parents=True)
    site = foundation.initialize_integer_site(root, 12)
    line = site.register_organization("Synthetic", "line")
    site.register_site_profile("Synthetic site", line)
    site.register_device("Synthetic station switch")
    return site.export_static_snapshot(include_site_profile=True)


def _synthetic_held(root):
    return SimpleNamespace(
        canonical_root=root, volume_id="0" * 15 + "1",
        api=SimpleNamespace(open_checked=lambda *a, **k: (object(), SimpleNamespace(volume=1))),
        acl=SimpleNamespace(check=lambda *a, **k: None),
    )


def test_static_publish_exclusive_never_touches_existing_or_invalid_destination(tmp_path, monkeypatch, fixture_snapshot):
    held = _synthetic_held(tmp_path)

    def no_clobber(source, target):
        os.link(source, target)
        source.unlink()

    monkeypatch.setattr(publisher, "_rename_no_replace", no_clobber)
    name = "Static-12.json"
    publisher.publish_static_catalog_export(held, name, fixture_snapshot, site_id=12)
    final = tmp_path / name
    assert final.read_bytes() == fixture_snapshot
    with pytest.raises(FileExistsError):
        publisher.publish_static_catalog_export(held, name, fixture_snapshot, site_id=12)
    for invalid in ["../outside.json", "folder\\file.json", "NUL.json", "data.json:alt", "public.exe"]:
        with pytest.raises(ValueError, match="filename"):
            publisher.publish_static_catalog_export(held, invalid, fixture_snapshot, site_id=12)
    with pytest.raises(ValueError):
        publisher.publish_static_catalog_export(held, "Other.json", fixture_snapshot, site_id=13)
    assert final.read_bytes() == fixture_snapshot and not list(tmp_path.glob(".netconsole-export-*"))
    assert not (tmp_path / "Other.json").exists()


def test_static_publish_error_does_not_expose_partial_bytes(tmp_path, monkeypatch, fixture_snapshot):
    held = _synthetic_held(tmp_path)

    def reject_sync(_):
        raise OSError("synthetic write-through failure")

    monkeypatch.setattr(publisher.os, "fsync", reject_sync)
    with pytest.raises(OSError, match="write-through"):
        publisher.publish_static_catalog_export(held, "Static.json", fixture_snapshot, site_id=12)
    assert not (tmp_path / "Static.json").exists() and not list(tmp_path.glob(".netconsole-export-*"))


def test_static_destination_uses_only_explicit_protected_receipt_and_independent_native_pin(tmp_path, monkeypatch):
    control, data, target = (tmp_path / name for name in ("operator", "data", "exports"))
    receipt = {
        "schema": 1, "kind": "netconsole-v2-static-export-target", "directory": str(target),
        "volume_id": "0" * 15 + "1", "file_id": "2" * 32,
    }
    seen = []

    class Native:
        def open_checked(self, path, held, **flags):
            assert path == control / "catalog-export-target.json"
            assert flags == {"directory": False, "read_control": True, "snapshot_reader": True}
            return object(), SimpleNamespace(volume=1)

        def snapshot_length(self, _handle, cap):
            assert cap == 4096
            return 1

        def read_snapshot(self, _handle, _length):
            return json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()

    @contextmanager
    def pin(path):
        seen.append(path)
        yield SimpleNamespace(canonical_root=path, api=Native(), acl=SimpleNamespace(check=lambda *a, **k: None),
                              volume_id="0" * 15 + "1", file_id="2" * 32)

    monkeypatch.setattr(publisher, "pin_operator_private_windows_profile", pin)
    with publisher.open_static_export_destination(control, data) as approved:
        assert approved.canonical_root == target
    assert seen == [control, target]
    for invalid in (control, control / "child", data, data / "child", tmp_path):
        receipt["directory"] = str(invalid)
        seen.clear()
        with pytest.raises(ValueError, match="overlaps"):
            with publisher.open_static_export_destination(control, data):
                pytest.fail("overlap reached native destination")
        assert seen == [control]
    receipt.update(directory=str(target), file_id="3" * 32)
    with pytest.raises(ValueError, match="identity changed"):
        with publisher.open_static_export_destination(control, data):
            pytest.fail("wrong native identity was accepted")
