from contextlib import closing
import json

import pytest

from netconsole.repositories.v2_integer_foundation import initialize_integer_site, initialize_integer_site_from_snapshot
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_persistent_device_engineering import (
    DeviceEngineeringConflict, read_device_engineering, write_device_engineering,
)


def _site(tmp_path):
    root = tmp_path / "site-root"
    root.mkdir()
    site = initialize_integer_site(root, 7001)
    device_id = site.register_device("Engineering fixture")
    return site, device_id


def test_engineering_attributes_defaults_cas_and_inventory_projection(tmp_path):
    site, device_id = _site(tmp_path)
    before = read_device_engineering(site, device_id)
    assert (before.project_phase, before.debugging_status, before.work_scope_status, before.updated_at_ns) == (
        "unspecified", "unspecified", "included", None,
    )
    page = IntegerCatalog(site).list_inventory_devices()
    assert (page.items[0].project_phase, page.items[0].debugging_status, page.items[0].work_scope_status) == (
        "unspecified", "unspecified", "included",
    )
    saved = write_device_engineering(site, device_id, fields={"project_phase": "phase_2", "work_scope_status": "excluded"},
                                     expected_updated_at_ns=None)
    assert saved.updated_at_ns and saved.project_phase == "phase_2" and saved.work_scope_status == "excluded"
    with pytest.raises(DeviceEngineeringConflict):
        write_device_engineering(site, device_id, fields={"debugging_status": "included"}, expected_updated_at_ns=None)
    current = IntegerCatalog(site).list_inventory_devices().items[0]
    assert (current.project_phase, current.work_scope_status, current.engineering_updated_at_ns) == (
        "phase_2", "excluded", saved.updated_at_ns,
    )
    refreshed = write_device_engineering(site, device_id, fields={"project_phase": None, "debugging_status": "included"},
                                         expected_updated_at_ns=saved.updated_at_ns)
    assert refreshed.project_phase == "phase_2" and refreshed.debugging_status == "included"


def test_engineering_attributes_invalid_enum_and_retired_device_do_not_write(tmp_path):
    site, device_id = _site(tmp_path)
    with pytest.raises(ValueError):
        write_device_engineering(site, device_id, fields={"project_phase": "PHASE_2"}, expected_updated_at_ns=None)
    assert read_device_engineering(site, device_id).updated_at_ns is None
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("UPDATE devices SET retired=1 WHERE device_id=?", (device_id,))
    with pytest.raises(PermissionError):
        write_device_engineering(site, device_id, fields={"project_phase": "phase_1"}, expected_updated_at_ns=None)
    assert read_device_engineering(site, device_id).updated_at_ns is None


def test_engineering_extension_round_trips_in_canonical_static_snapshot(tmp_path):
    site, device_id = _site(tmp_path)
    saved = write_device_engineering(site, device_id, fields={"debugging_status": "excluded"},
                                     expected_updated_at_ns=None)
    raw = site.export_static_snapshot()
    assert json.loads(raw)["schema"] == 8
    parsed = preflight_static_snapshot(raw, expected_site_id=7001)
    assert parsed.records["device_engineering_attributes"] == ({
        "device_id": device_id, "project_phase": "unspecified", "debugging_status": "excluded",
        "work_scope_status": "included", "updated_at_ns": saved.updated_at_ns,
    },)
    imported_root = tmp_path / "imported-root"
    imported_root.mkdir()
    imported = initialize_integer_site_from_snapshot(imported_root, 7001, raw)
    assert read_device_engineering(imported, device_id) == saved


def test_work_scope_reason_uses_engineering_cas_and_snapshot_round_trip(tmp_path):
    site, device_id = _site(tmp_path)
    saved = write_device_engineering(site, device_id, fields={"work_scope_reason": "现场联调阶段"},
                                     expected_updated_at_ns=None)
    assert saved.work_scope_reason == "现场联调阶段"
    page = IntegerCatalog(site).list_inventory_devices()
    assert page.items[0].work_scope_reason == "现场联调阶段"

    updated = write_device_engineering(site, device_id, fields={"debugging_status": "included"},
                                       expected_updated_at_ns=saved.updated_at_ns)
    assert updated.work_scope_reason == "现场联调阶段"
    assert updated.updated_at_ns != saved.updated_at_ns

    raw = site.export_static_snapshot()
    assert json.loads(raw)["schema"] == 11
    imported_root = tmp_path / "reason-imported-root"
    imported_root.mkdir()
    imported = initialize_integer_site_from_snapshot(imported_root, 7001, raw)
    assert read_device_engineering(imported, device_id) == updated

    cleared = write_device_engineering(imported, device_id, fields={"work_scope_reason": None},
                                       expected_updated_at_ns=updated.updated_at_ns)
    assert cleared.work_scope_reason is None
    assert cleared.updated_at_ns != updated.updated_at_ns
