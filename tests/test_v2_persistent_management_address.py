"""Management address transitions through the enrolled Native Static writer fixture."""

from contextlib import closing
from functools import partial
from hashlib import sha256
import json

import pytest

from netconsole.application.rail_transit.v2_static_catalog_upgrade import compare_static_upgrade
from netconsole.backend import v2_persistent_catalog_writer as writer
from netconsole.core.v2_static_snapshot_validation import (
    MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA, preflight_static_snapshot,
)
from netconsole.repositories import v2_persistent_management_address as addresses
from netconsole.repositories.v2_integer_foundation import (
    DeviceEditConflict, PersistentIntegerSite, StaticSnapshotCapacityError, initialize_integer_site_from_snapshot,
)
from test_v2_runtime_metadata_write import admitted as runtime_fixture

admitted = runtime_fixture


def _change(admitted, *, old_id=1, old_ip="192.0.2.1", new_ip="192.0.2.2", approve=True):
    owner = admitted.owner
    operation = partial(
        addresses.change_switch_primary_address, device_id=admitted.device,
        expected_address_id=old_id, expected_address=old_ip, replacement_address=new_ip,
    )
    with owner.metadata_writer().open(runtime=owner) as session:
        return session.mutate(operation, management_address_periods=approve)


def _static_state(admitted):
    owner = admitted.owner
    with owner.hold_site():
        return writer._static_snapshot(PersistentIntegerSite(owner.enrollment.root, owner.enrollment.site_id))


def test_first_change_is_backed_up_before_publication_and_keeps_old_identity(admitted, monkeypatch):
    owner = admitted.owner
    old_snapshot = _static_state(admitted)
    original_receipt = owner.static_receipt
    with pytest.raises(addresses.ManagementAddressPeriodSchemaRequired):
        _change(admitted, approve=False)
    assert _static_state(admitted) == old_snapshot
    assert not list(admitted.control.glob("management-address-periods-before-*"))

    monkeypatch.setattr(addresses, "time_ns", lambda: 1_800_000_000_000_000_000)
    with owner.metadata_writer().open(runtime=owner) as session:
        backup_id = session.mutate(lambda site: site.register_management_address(admitted.device, "BACKUP", "192.0.2.10"))
    source_generation = owner.static_receipt
    new_id = _change(admitted)
    assert new_id not in {1, backup_id}
    assert source_generation != owner.static_receipt != original_receipt
    assert len(list(admitted.control.glob("management-address-periods-before-*.sqlite3"))) == 1
    restarted = admitted.admission()
    assert restarted.static_receipt == owner.static_receipt
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT address_id,device_id,role,address FROM management_addresses ORDER BY address_id").fetchall() == [
            (1, admitted.device, "PRIMARY", "192.0.2.1"),
            (backup_id, admitted.device, "BACKUP", "192.0.2.10"),
            (new_id, admitted.device, "PRIMARY", "192.0.2.2"),
        ]
        assert db.execute("SELECT * FROM management_address_periods ORDER BY address_id").fetchall() == [
            (1, None, 1_800_000_000_000_000_000, new_id),
            (new_id, 1_800_000_000_000_000_000, None, None),
        ]
        raw = writer._static_snapshot(PersistentIntegerSite(restarted.enrollment.root, site.site_id))
        assert sha256(raw).hexdigest() == restarted.static_receipt.static_snapshot_sha256
        parsed = preflight_static_snapshot(raw, expected_site_id=site.site_id)
        assert parsed.schema == MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA
        assert parsed.records["management_address_periods"][0]["address_id"] == 1
        assert parsed.records["management_address_periods"][0]["opened_at_ns"] is None

    with pytest.raises(DeviceEditConflict, match="sole active primary"):
        _change(admitted)
    with pytest.raises(DeviceEditConflict, match="historical Static"):
        _change(admitted, old_id=new_id, old_ip="192.0.2.2", new_ip="192.0.2.1")
    with pytest.raises(DeviceEditConflict, match="change time"):
        _change(admitted, old_id=new_id, old_ip="192.0.2.2", new_ip="192.0.2.3")
    assert _static_state(admitted) == raw
    monkeypatch.setattr(addresses, "time_ns", lambda: 1_800_000_000_000_000_001)
    next_id = _change(admitted, old_id=new_id, old_ip="192.0.2.2", new_ip="192.0.2.3")
    assert next_id > new_id
    assert len(list(admitted.control.glob("management-address-periods-before-*.sqlite3"))) == 1


def test_first_change_rolls_back_schema_and_address_when_candidate_is_rejected(admitted, monkeypatch):
    old_snapshot = _static_state(admitted)
    old_receipt = admitted.owner.static_receipt

    def reject_candidate(*args, **kwargs):
        raise StaticSnapshotCapacityError("synthetic snapshot capacity exceeded")

    monkeypatch.setattr(addresses, "preflight_static_snapshot", reject_candidate)
    with pytest.raises(StaticSnapshotCapacityError):
        _change(admitted)
    assert admitted.owner.static_receipt == old_receipt
    assert _static_state(admitted) == old_snapshot
    with admitted.admission().hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert not addresses.management_address_period_schema_present(db)
        assert db.execute("SELECT address FROM management_addresses").fetchall() == [("192.0.2.1",)]


def test_committed_change_with_failed_publication_stops_native_runtime(admitted, monkeypatch):
    prior = admitted.owner.static_receipt

    def fail_publish(*args, **kwargs):
        raise OSError("synthetic marker publication failure")

    monkeypatch.setattr(writer.PersistentCatalogWriteSession, "_publish_generation", fail_publish)
    with pytest.raises(writer.PersistentCatalogWriteBlocked, match="uncertain publication"):
        _change(admitted)
    assert admitted.owner.static_receipt == prior
    marker = prior.root / writer._MARKER
    assert json.loads(marker.read_bytes())["state"] == "INCOMPLETE"
    with pytest.raises((OSError, PermissionError, ValueError)):
        admitted.admission()


def test_snapshot_round_trip_preserves_periods_and_upgrade_does_not_replace_them(admitted, tmp_path):
    old_snapshot = _static_state(admitted)
    _change(admitted)
    snapshot = _static_state(admitted)
    root = tmp_path / "restored"
    root.mkdir()
    restored = initialize_integer_site_from_snapshot(root, 8, snapshot)
    assert writer._static_snapshot(restored) == snapshot
    with pytest.raises(ValueError, match="cannot change management address periods"):
        compare_static_upgrade(old_snapshot, snapshot, site_id=8, allow_existing=True)
    with pytest.raises(ValueError, match="cannot change management address periods"):
        compare_static_upgrade(snapshot, old_snapshot, site_id=8, allow_existing=True)


def test_snapshot_validation_rejects_rebinding_a_successor(admitted):
    _change(admitted)
    body = json.loads(_static_state(admitted))
    body["records"]["management_address_periods"][1]["opened_at_ns"] = "1800000000000000001"
    tampered = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="exact successor"):
        preflight_static_snapshot(tampered, expected_site_id=8)
