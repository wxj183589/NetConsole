"""Management address transitions through the enrolled Native Static writer fixture."""

from contextlib import closing
from functools import partial
from hashlib import sha256
import json

import pytest

from netconsole.application.rail_transit.v2_integer_trackside_switch import (
    IntegerTracksideSwitchRequest, _read_current_switch_address,
)
from netconsole.application.rail_transit.v2_static_catalog_upgrade import compare_static_upgrade
from netconsole.backend import v2_persistent_catalog_writer as writer
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.core.v2_static_snapshot_validation import (
    MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA, preflight_static_snapshot,
)
from netconsole.repositories import v2_persistent_management_address as addresses
from netconsole.repositories.v2_integer_catalog import IntegerCatalog, ManagementAddressCatalogEntry
from netconsole.repositories.v2_integer_foundation import (
    _SYSLOG_ADDRESS_LOOKUP_DDL, DeviceEditConflict, PersistentIntegerSite, StaticSnapshotCapacityError,
    initialize_integer_site_from_snapshot,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    admit_collection_task, finish_collection_task, read_collection_history, read_exact_persisted_task_raw_evidence,
    transition_collection_task,
)
from netconsole.repositories.v2_persistent_collector_source import (
    ensure_local_collector_binding, initialize_local_collector_binding, review_peer_device,
)
from netconsole.repositories.v2_persistent_device_import import create_device_import, preview_device_import
from netconsole.repositories.v2_persistent_device_replacement import register_device_replacement
from netconsole.repositories.v2_persistent_quick_ping_admission import QuickPingAdmission, _admit_under_held_pins
from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp, read_switch_lldp_current
from netconsole.repositories.v2_persistent_switch_ports import (
    publish_switch_port_snapshot, read_switch_port_current, read_switch_port_facts,
)
from netconsole.repositories.v2_persistent_syslog_facts import _map_approved_static
from netconsole.repositories.v2_persistent_trackside_ap import _approved_addresses
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target, resolve_runtime_target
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


def test_closed_address_rejects_new_targets_but_exact_task_history_and_raw_remain(admitted):
    owner = admitted.owner
    device = admitted.device

    def bind_source(site):
        source_id = site.register_source("simulated collector")
        generation_id = site.enroll_source_generation(source_id)
        site.bind_source_device(SourceDeviceKey(source_id, generation_id, 41), device)
        return source_id, generation_id

    with owner.metadata_writer().open(runtime=owner) as writer_session:
        source, generation = writer_session.mutate(bind_source)
        backup_id = writer_session.mutate(
            lambda site: site.register_management_address(device, "BACKUP", "192.0.2.10"),
        )
    source_scope = {"source_id": source, "generation_id": generation}
    payload = b"synthetic LLDP observation"
    receipt = json.dumps({"kind": "switch-lldp", "raw_sha256": sha256(payload).hexdigest()}).encode()
    digest = sha256(receipt).hexdigest()
    with owner.hold_site() as (site, _, __):
        assert preview_runtime_target(site, device, 1).address == "192.0.2.1"
        assert resolve_runtime_target(site, device, 1, **source_scope).local_device_id == 41
        task = admit_collection_task(
            site, operation="SWITCH_LLDP", session_id=9001, device_id=device, address_id=1,
            role="PRIMARY", admitted_at_ns=10, **source_scope,
        )
        transition_collection_task(site, task, expected="ADMITTED", state="RUNNING")
        locator = "switch_lldp/session-9001/1.raw"
        raw_path = site.directory / "raw" / locator
        raw_path.parent.mkdir(parents=True)
        raw_path.write_bytes(payload)
        raw_path.with_suffix(".receipt").write_bytes(receipt)
        finish_collection_task(
            site, task, outcome="OBSERVED", fact_count=1, raw_receipt_sha256=digest, raw_file_id="b" * 32,
            receipt_file_id="c" * 32, raw_locator=locator, observed_at_ns=11,
        )
        original = read_exact_persisted_task_raw_evidence(site, task.task_id, task.session_id, digest)

    new_id = _change(admitted)
    reopened = admitted.admission()
    with reopened.hold_site() as (site, _, __):
        with pytest.raises(PermissionError, match="selected management address is not current"):
            preview_runtime_target(site, device, 1)
        with pytest.raises(PermissionError, match="management address is closed"):
            resolve_runtime_target(site, device, 1, **source_scope)
        quick_ping = QuickPingAdmission(site.site_id, 1, source, generation, device, 1, "PRIMARY")
        with pytest.raises(ValueError, match="approved Quick Ping target or address is not current"):
            _admit_under_held_pins(site, quick_ping, approved_address="192.0.2.1")
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT task_id FROM tasks").fetchall() == [(task.task_id,)]
        assert preview_runtime_target(site, device, new_id).address == "192.0.2.2"
        assert resolve_runtime_target(site, device, new_id, **source_scope).address == "192.0.2.2"
        assert resolve_runtime_target(site, device, backup_id, **source_scope).role == "BACKUP"
        assert read_collection_history(site, operation="SWITCH_LLDP", device_id=device, address_id=new_id) == ()
        assert read_collection_history(site, operation="SWITCH_LLDP", device_id=device, address_id=1) == (original[0],)
        assert read_exact_persisted_task_raw_evidence(site, task.task_id, task.session_id, digest) == original
        with pytest.raises(PermissionError, match="task/receipt scope changed"):
            read_exact_persisted_task_raw_evidence(site, task.task_id, task.session_id + 1, digest)


def test_snapshot_validation_rejects_rebinding_a_successor(admitted):
    _change(admitted)
    body = json.loads(_static_state(admitted))
    body["records"]["management_address_periods"][1]["opened_at_ns"] = "1800000000000000001"
    tampered = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="exact successor"):
        preflight_static_snapshot(tampered, expected_site_id=8)


def test_closed_switch_target_keeps_facts_but_drops_current_and_neighbor_mapping(admitted):
    owner = admitted.owner
    target = admitted.device

    def enroll_reporter(site):
        source_id = site.register_source("simulated collector")
        generation_id = site.enroll_source_generation(source_id)
        reporter = site.save_device("reporter", kind="switch", org_id=admitted.line, primary_address="192.0.2.3")
        with closing(site._open("static")) as db:
            reporter_address = db.execute(
                "SELECT address_id FROM management_addresses WHERE device_id=?", (reporter,),
            ).fetchone()[0]
        site.bind_source_device(SourceDeviceKey(source_id, generation_id, 41), target)
        site.bind_source_device(SourceDeviceKey(source_id, generation_id, 42), reporter)
        return source_id, generation_id, reporter, reporter_address

    with owner.metadata_writer().open(runtime=owner) as session:
        source, generation, reporter, reporter_address = session.mutate(enroll_reporter)

    old_target = {"device_id": target, "address_id": 1}
    old_request = IntegerTracksideSwitchRequest(8, source, generation, 41, target, 1)
    reporter_query = {"device_id": reporter, "address_id": reporter_address, "limit": 10, "cursor": None}
    neighbors = [{"local_interface": "GigabitEthernet1/0/1", "neighbor_ip": "192.0.2.1"}]
    target_row = (target, 1, source, generation, 100, "a" * 64, "[]")
    report_row = (reporter, reporter_address, source, generation, 101, "b" * 64, json.dumps(neighbors))
    port_scope = {**old_target, "source_id": source, "generation_id": generation, "evidence": "c" * 64,
                  "ports": ({"interface_name": "GigabitEthernet1/0/1", "link_status": "UP"},)}
    with owner.hold_site() as (site, _, __):
        with closing(site._open("static")) as db:
            assert _read_current_switch_address(db, old_request) == ("192.0.2.1",)
        _publish_verified_switch_lldp(site, target_row)
        _publish_verified_switch_lldp(site, report_row)
        observed = read_switch_lldp_current(site, **reporter_query)
        assert observed["neighbor_associations"] == [
            {"state": "MAPPED", "device_id": target, "address_id": 1, "role": "PRIMARY"},
        ]
        publish_switch_port_snapshot(site, task_id=1, session_id=1, observed_at_ns=102, **port_scope)
        original = read_switch_port_facts(site, task_id=1)

    new_id = _change(admitted)
    with admitted.admission().hold_site() as (site, _, __):
        with closing(site._open("static")) as db:
            assert _read_current_switch_address(db, old_request) is None
            assert _read_current_switch_address(
                db, IntegerTracksideSwitchRequest(8, source, generation, 41, target, new_id),
            ) == ("192.0.2.2",)
        with pytest.raises(LookupError, match="target is not enrolled"):
            read_switch_lldp_current(site, **old_target, limit=10, cursor=None)
        with pytest.raises(LookupError, match="target is not enrolled"):
            read_switch_port_current(site, **old_target)
        with pytest.raises(LookupError, match="target is not enrolled"):
            _publish_verified_switch_lldp(site, target_row)
        with pytest.raises(LookupError, match="target is not enrolled"):
            publish_switch_port_snapshot(site, task_id=2, session_id=2, observed_at_ns=103, **port_scope)
        new_target = {"device_id": target, "address_id": new_id}
        assert read_switch_lldp_current(site, **new_target, limit=10, cursor=None)["status"] == "absent"
        assert read_switch_port_current(site, **new_target)["status"] == "absent"
        assert read_switch_port_facts(site, task_id=1) == original
        observed_after = read_switch_lldp_current(site, **reporter_query)
        assert observed_after["items"] == neighbors
        assert observed_after["evidence"] == observed["evidence"]
        assert observed_after["neighbor_associations"] == [
            {"state": "UNMAPPED", "device_id": None, "address_id": None, "role": None},
        ]
        with closing(site._open("dynamic")) as db:
            assert db.execute("SELECT address_id FROM switch_port_current").fetchall() == [(1,)]
            assert db.execute("SELECT address_id FROM switch_lldp_current ORDER BY address_id").fetchall() == [
                (1,), (reporter_address,),
            ]


def test_closed_switch_ip_is_removed_from_active_candidates_and_cannot_rebind_late_syslog(admitted):
    device = admitted.device
    old_ip = "192.0.2.1"
    new_ip = "192.0.2.2"
    old_syslog = (1, 1, 1, 1, 1, 1, old_ip, None, None, None, None, "a" * 64)
    new_syslog = (*old_syslog[:2], 2, *old_syslog[3:6], new_ip, *old_syslog[7:])
    with closing(admitted.site._open("static", writable=True)) as db, db:
        db.execute(_SYSLOG_ADDRESS_LOOKUP_DDL)
    with admitted.owner.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert _approved_addresses(db, {device}) == {(device, 1): old_ip}
        mapped, roles = _map_approved_static((old_syslog,), db, reporter_sequences={1})
        assert mapped == ((*old_syslog, device, 1, "MAPPED"),)
        assert roles == [(1, 1, 1, device, 1, "a" * 64, "PRIMARY")]

    new_id = _change(admitted)
    with admitted.admission().hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert _approved_addresses(db, {device}) == {(device, new_id): new_ip}
        mapped, roles = _map_approved_static((old_syslog, new_syslog), db, reporter_sequences={1, 2})
        assert mapped == ((*old_syslog, None, None, "UNMAPPED"), (*new_syslog, device, new_id, "MAPPED"))
        assert roles == [(1, 1, 2, device, new_id, "a" * 64, "PRIMARY")]

    with admitted.owner.metadata_writer().open(runtime=admitted.owner) as session:
        session.mutate(lambda site: site.save_device("different switch", kind="switch", org_id=admitted.line,
                                                     primary_address=old_ip))
    with admitted.admission().hold_site() as (site, _, __), closing(site._open("static")) as db:
        mapped, roles = _map_approved_static((old_syslog,), db, reporter_sequences={1})
        assert mapped == ((*old_syslog, None, None, "AMBIGUOUS"),)
        assert roles == []


def test_device_catalog_archive_and_collector_binding_use_the_replacement_address(admitted):
    owner = admitted.owner
    device = admitted.device
    backup_ip = "192.0.2.30"
    with owner.metadata_writer().open(runtime=owner) as session:
        backup = session.mutate(lambda site: site.register_management_address(device, "BACKUP", backup_ip))
    new_id = _change(admitted)

    with admitted.admission().hold_site() as (site, _, __):
        catalog = IntegerCatalog(site)
        entry, = catalog.list_inventory_devices(search="192.0.2.2").items
        assert (entry.device_id, entry.primary_address, entry.backup_address) == (device, "192.0.2.2", backup_ip)
        assert catalog.list_inventory_devices(search="192.0.2.1").items == []
        detail = catalog.get_device(device, limit=1, inventory=True)
        assert detail.addresses.items == [ManagementAddressCatalogEntry(backup, "BACKUP", backup_ip)]
        assert detail.addresses.next_cursor == backup
        assert catalog.get_device(device, after_address_id=backup, limit=1).addresses.items == [
            ManagementAddressCatalogEntry(new_id, "PRIMARY", "192.0.2.2"),
        ]
        workbook_row, = catalog.export_archive_inventory(selected=(device,))
        assert workbook_row[5:7] == ("192.0.2.2", backup_ip)
        assert catalog.export_archive_inventory(search="192.0.2.1") == []
        assert review_peer_device(site, device)["addresses"] == {"PRIMARY": "192.0.2.2", "BACKUP": backup_ip}

    with closing(admitted.site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        fresh = {"trusted_source_name": "synthetic collector", "device_id": device}
        with pytest.raises(LookupError, match="not a current registered pair"):
            initialize_local_collector_binding(db, 8, address_id=1, **fresh)
        assert db.execute("SELECT source_id FROM sources").fetchall() == []
        binding = initialize_local_collector_binding(db, 8, address_id=new_id, **fresh)
        assert (binding.address_id, binding.role, binding.address) == (new_id, "PRIMARY", "192.0.2.2")
        scope = {"source_id": binding.source_id, "generation_id": binding.generation_id, "device_id": device}
        with pytest.raises(LookupError, match="not a current registered pair"):
            ensure_local_collector_binding(db, 8, address_id=1, **scope)
        assert ensure_local_collector_binding(db, 8, address_id=new_id, **scope) == binding


def test_legacy_correctors_preserve_both_addresses_and_replacement_uses_the_last_primary(admitted):
    owner = admitted.owner
    device = admitted.device
    new_id = _change(admitted)
    current_ip = "192.0.2.2"
    backup = "192.0.2.10"
    edit = {"kind": "switch", "org_id": admitted.line}
    with owner.metadata_writer().open(runtime=owner) as session:
        assert session.mutate(lambda site: site.add_managed_device_backup(
            device, "before", **edit, primary_address=current_ip, backup_address=backup,
        )) == device
        before = owner.static_receipt
        for stale_ip in ("192.0.2.1", "192.0.2.3"):
            with pytest.raises(DeviceEditConflict, match="closed management address|recorded lifecycle"):
                session.mutate(lambda site: site.register_management_address(device, "PRIMARY", stale_ip))
        with pytest.raises(ValueError, match="used addresses require a new identity"):
            session.mutate(lambda site: site.save_device(
                "before", **edit, device_id=device, primary_address="192.0.2.3", backup_address=backup,
            ))
        assert owner.static_receipt == before
        assert session.mutate(lambda site: site.save_device(
            "edited", **edit, device_id=device, primary_address=current_ip, backup_address=backup,
            expected_addresses=(current_ip, backup),
        )) == device

        destination = (admitted.line, "line", "line", None)
        header = "名称\t类型\t主地址\t备用地址\n"
        closed = preview_device_import(admitted.site, header + "edited\tswitch\t192.0.2.1\t\n", destination,
                                       "SITE_PRIMARY_IP", "UPDATE_ONLY")
        assert not closed["preview_digest"] and "已关闭的历史身份" in closed["errors"][0]["message"]
        changed = preview_device_import(admitted.site, header + "edited\tswitch\t192.0.2.3\t\n", destination,
                                        "DEVICE_NAME", "UPDATE_ONLY")
        assert not changed["preview_digest"] and "used addresses require a new identity" in changed["errors"][0]["message"]
        metadata = header + "updated\tswitch\t192.0.2.2\t\n"
        ready = preview_device_import(admitted.site, metadata, destination, "SITE_PRIMARY_IP", "UPDATE_ONLY")
        imported, = session.mutate(lambda site: create_device_import(
            site, metadata, destination, ready["preview_digest"], "SITE_PRIMARY_IP", "UPDATE_ONLY",
        ))
        assert imported["device_id"] == device

        assert session.mutate(lambda site: site.retire_managed_device(device))
        replacement = partial(register_device_replacement, old_device_id=device, name="updated", **edit,
                              primary_address=current_ip, backup_address=backup)
        with pytest.raises(DeviceEditConflict, match="exact management address binding"):
            session.mutate(partial(replacement, expected_primary_address_id=1), device_replacement=True)
        replacement_device = session.mutate(partial(replacement, expected_primary_address_id=new_id), device_replacement=True)
        assert replacement_device > device

    snapshot = preflight_static_snapshot(_static_state(admitted), expected_site_id=8)
    rows = {row["address_id"]: row for row in snapshot.records["management_addresses"]}
    assert rows[1]["device_id"] == rows[new_id]["device_id"] == device
    assert (rows[1]["address"], rows[new_id]["address"]) == ("192.0.2.1", current_ip)
    assert snapshot.records["device_replacements"] == ({"old_device_id": device, "new_device_id": replacement_device},)


def test_cutover_waits_for_exact_task_and_history_drain_on_the_device(admitted):
    owner = admitted.owner
    device = admitted.device
    with owner.metadata_writer().open(runtime=owner) as session:
        backup = session.mutate(lambda site: site.register_management_address(device, "BACKUP", "192.0.2.10"))
        unrelated = session.mutate(lambda site: site.save_device(
            "other switch", kind="switch", org_id=admitted.line, primary_address="192.0.2.99",
        ))
        with closing(admitted.site._open("static")) as db:
            other_address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (unrelated,)).fetchone()

    scope = {"operation": "SWITCH_LLDP", "source_id": 1, "generation_id": 1, "admitted_at_ns": 10}
    with owner.hold_site() as (site, _, __):
        admit_collection_task(site, session_id=9002, device_id=unrelated, address_id=other_address, role="PRIMARY", **scope)
        pending = admit_collection_task(site, session_id=9001, device_id=device, address_id=backup, role="BACKUP", **scope)

    before = owner.static_receipt
    with pytest.raises(DeviceEditConflict, match="requires confirmed collection drain"):
        _change(admitted)
    with owner.hold_site() as (site, _, __):
        transition_collection_task(site, pending, expected="ADMITTED", state="RUNNING")
    with pytest.raises(DeviceEditConflict, match="requires confirmed collection drain"):
        _change(admitted)
    assert owner.static_receipt == before
    assert not list(admitted.control.glob("management-address-periods-before-*"))

    completion = {"outcome": "CANCELLED", "observed_at_ns": 11}
    with owner.hold_site() as (site, _, __):
        finish_collection_task(site, pending, **completion)
    with closing(admitted.site._open("history", writable=True)) as db, db:
        db.execute("DELETE FROM collection_history_index WHERE task_id=?", (pending.task_id,))
    with pytest.raises(DeviceEditConflict, match="requires confirmed collection drain"):
        _change(admitted)
    with owner.hold_site() as (site, _, __):
        finish_collection_task(site, pending, **completion)
    new_id = _change(admitted)
    assert new_id not in {1, backup, other_address}
