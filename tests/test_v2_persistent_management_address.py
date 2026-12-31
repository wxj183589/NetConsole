"""Management address transitions through the enrolled Native Static writer fixture."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import partial
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import sqlite3
from threading import Barrier
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_integer_trackside_switch import (
    IntegerTracksideSwitchRequest, _read_current_switch_address,
)
from netconsole.application.rail_transit.v2_static_catalog_upgrade import compare_static_upgrade
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_persistent_catalog_writer as writer
from netconsole.backend import v2_product_static_publication as publication
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.core.v2_static_snapshot_validation import (
    MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA, MANAGEMENT_ADDRESS_ROLE_SWAP_SNAPSHOT_SCHEMA, preflight_static_snapshot,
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
from test_v2_product_quick_ping_native_control import control_temp  # noqa: F401
from test_v2_runtime_metadata_write import admitted as runtime_fixture

admitted = runtime_fixture


def _role_swap_request(state):
    return {f"expected_{field}": None if state[field] is None else str(state[field])
            for field in ("primary_address_id", "primary_address", "backup_address_id", "backup_address", "role_revision")}


@pytest.fixture
def role_swap_native_writes(monkeypatch):
    monkeypatch.setattr(publication, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(publication, "_rename_no_replace", Path.rename)


def test_role_swap_is_versioned_drained_atomic_and_survives_snapshot_reopen(admitted, monkeypatch, tmp_path, role_swap_native_writes):
    from netconsole.backend import v2_product_local_source
    from netconsole.repositories.v2_persistent_rail_base_data import (
        add_vehicle_device_address_assignment, read_vehicle_device_address_assignments,
    )

    owner = admitted.owner
    original_primary, original_backup = "192.0.2.70", "192.0.2.71"
    stamp = 1_800_000_000_000_000_001

    def prepare(site):
        from netconsole.repositories.v2_integer_foundation import _create_vehicle_assignment_schema

        vehicle = site.register_vehicle("Train role swap")
        device = site.register_device("Train MR", kind="mr")
        primary = site.register_management_address(device, "PRIMARY", original_primary)
        backup = site.register_management_address(device, "BACKUP", original_backup)
        with closing(site._open("static", writable=True)) as db, db:
            _create_vehicle_assignment_schema(db)
        for address_id, role, ip in ((primary, "PRIMARY", original_primary), (backup, "BACKUP", original_backup)):
            add_vehicle_device_address_assignment(
                site, vehicle_id=vehicle, device_id=device, address_id=address_id, role=role,
                expected_address=ip, effective_from="2026-12-01T00:00:00.000Z",
            )
        return vehicle, device, primary, backup

    with owner.metadata_writer().open(runtime=owner) as session:
        vehicle, device, primary, backup = session.mutate(prepare)
    monkeypatch.setattr(v2_product_local_source, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    owner.register_local_source(admitted.device, 1)
    target = owner.allocate_target(device, primary, "MR_MESH_LINK")
    with owner.hold_site() as (site, _, __):
        task = admit_collection_task(site, operation="MR_MESH_LINK", session_id=None, device_id=device,
                                     source_id=target.source_id, generation_id=target.generation_id,
                                     address_id=primary, role="PRIMARY", admitted_at_ns=stamp - 2)
        transition_collection_task(site, task, expected="ADMITTED", state="RUNNING")

    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    base = f"/api/v2/integer/catalog/devices/{device}"
    role_path, swap_path = f"{base}/management-address-roles", f"{base}/swap-management-address-roles"
    def existing_data():
        return (admitted.receipt_path.read_bytes(), *(path.read_bytes() for path in sorted(admitted.site.directory.glob("*.sqlite3"))))

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        roles = client.get(role_path, params=scope, headers=headers)
        assert roles.status_code == 200, roles.text
        initial = roles.json()
        assert initial["role_revision"] is None
        payload = _role_swap_request(initial)
        before = existing_data()
        blocked = client.post(swap_path, params=scope, headers=headers, json=payload)
        assert blocked.status_code == 409 and "drain" in blocked.json()["detail"], blocked.text
        assert existing_data() == before

        with owner.hold_site() as (site, _, __):
            finish_collection_task(site, task, outcome="FAILED", error_code="FIXTURE", observed_at_ns=stamp - 1)
        before = existing_data()
        stale = client.post(swap_path, params=scope, headers=headers,
                            json=payload | {"expected_primary_address": "192.0.2.80"})
        assert stale.status_code == 409 and existing_data() == before, stale.text
        monkeypatch.setattr(addresses, "time_ns", lambda: stamp)
        with closing(sqlite3.connect(admitted.site.directory / "static.sqlite3", timeout=0)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            locked = client.post(swap_path, params=scope, headers=headers, json=payload)
            assert locked.status_code == 409, locked.text
        assert existing_data() == before

        fault = addresses.preflight_static_snapshot
        def fail_before_commit(*args, **kwargs):
            fault(*args, **kwargs)
            raise sqlite3.OperationalError("injected rollback after role and assignment writes")

        monkeypatch.setattr(addresses, "preflight_static_snapshot", fail_before_commit)
        assert client.post(swap_path, params=scope, headers=headers, json=payload).status_code == 409
        assert existing_data() == before
        monkeypatch.setattr(addresses, "preflight_static_snapshot", fault)

        swapped = client.post(swap_path, params=scope, headers=headers, json=payload)
        assert swapped.status_code == 200, swapped.text
        result = swapped.json()
        assert (result["primary_address_id"], result["primary_address"], result["backup_address_id"], result["backup_address"]) == (
            backup, original_backup, primary, original_primary,
        )
        assert result["role_revision"] == str(stamp)
        assert client.post(swap_path, params=scope, headers=headers, json=payload).json() == result
        assert client.get(role_path, params=scope, headers=headers).json() == result

    cold = admitted.admission()
    with cold.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT address_id,role,address FROM management_addresses WHERE device_id=? ORDER BY address_id",
                          (device,)).fetchall() == [(primary, "BACKUP", original_primary), (backup, "PRIMARY", original_backup)]
        assert addresses.management_address_role_at(db, primary, "BACKUP", stamp - 1) == "PRIMARY"
        assert addresses.management_address_role_at(db, primary, "BACKUP", stamp) == "BACKUP"
        assert addresses.management_address_id_at(db, device, "PRIMARY", original_primary, stamp - 1) == primary
        assert addresses.management_address_id_at(db, device, "BACKUP", original_primary, stamp) == primary
        assert addresses.management_address_id_at(db, device, "BACKUP", original_backup, stamp - 1) == backup
        assert addresses.management_address_id_at(db, device, "PRIMARY", original_backup, stamp) == backup
        old = read_vehicle_device_address_assignments(site, device_id=device, address_id=primary, role="PRIMARY",
                                                     first_received_utc="2027-01-14T00:00:00.000Z",
                                                     last_received_utc="2027-01-14T00:00:00.000Z")
        new = read_vehicle_device_address_assignments(site, device_id=device, address_id=primary, role="BACKUP",
                                                     first_received_utc="2027-01-16T00:00:00.000Z",
                                                     last_received_utc="2027-01-16T00:00:00.000Z")
        assert len(old) == len(new) == 1 and old[0]["vehicle_id"] == new[0]["vehicle_id"] == vehicle
        assert old[0]["effective_until"] == "2027-01-15T08:00:00.001Z"
        assert new[0]["effective_from"] == "2027-01-15T08:00:00.000Z"
        for role, expected in (("PRIMARY", old), ("BACKUP", new)):
            assert read_vehicle_device_address_assignments(
                site, device_id=device, address_id=primary, role=role,
                first_received_utc="2027-01-15T08:00:00.000Z", last_received_utc="2027-01-15T08:00:00.000Z",
            ) == expected
        assert read_collection_history(site, operation="MR_MESH_LINK", device_id=device,
                                       address_id=primary, role="PRIMARY")[0].task_id == task.task_id
    snapshot = writer._static_snapshot(PersistentIntegerSite(admitted.root, 8))
    restore_root = tmp_path / "role-swap-static"
    restore_root.mkdir()
    restored = initialize_integer_site_from_snapshot(restore_root, 8, snapshot)
    assert writer._static_snapshot(restored) == snapshot
    assert cold.preview_target(device, primary).role == "BACKUP"
    assert cold.preview_target(device, backup).role == "PRIMARY"


def test_role_swap_after_address_cutover_exports_both_timelines_and_rejects_aba(admitted, monkeypatch, tmp_path, role_swap_native_writes):
    from netconsole.repositories import v2_persistent_device_organization_periods as placement

    owner = admitted.owner
    old_ip, backup_ip, new_ip = "192.0.2.70", "192.0.2.71", "192.0.2.72"
    stamp = 1_767_225_600_000_000_010
    with owner.metadata_writer().open(runtime=owner) as session:
        station = session.mutate(lambda site: site.register_organization("Switch role swap station", "station", admitted.line))
    monkeypatch.setattr(placement, "time_ns", lambda: stamp - 1)

    headers = {"x-netconsole-session": "a" * 32}
    site_scope = {"site_id": "8"}
    scope = site_scope | {"requested_launch_id": owner.launch_id}
    devices = "/api/v2/integer/catalog/devices"
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        created = client.post(devices, params=site_scope, headers=headers, json={
            "name": "Switch role swap", "kind": "switch", "org_id": str(station),
            "primary_address": old_ip, "backup_address": backup_ip,
        })
        assert created.status_code == 200, created.text
        base = f"{devices}/{created.json()['device_id']}"
        role_path, swap_path = f"{base}/management-address-roles", f"{base}/swap-management-address-roles"
        registered = client.get(role_path, params=scope, headers=headers)
        assert registered.status_code == 200, registered.text
        old_id = registered.json()["primary_address_id"]
        backup_id = registered.json()["backup_address_id"]
        monkeypatch.setattr(addresses, "time_ns", lambda: stamp)
        changed = client.post(f"{base}/change-primary-address", params=scope, headers=headers, json={
            "expected_primary_address_id": str(old_id), "expected_primary_address": old_ip,
            "replacement_primary_address": new_ip,
        })
        assert changed.status_code == 200, changed.text
        new_id = changed.json()["address_id"]
        before_swap = client.get(role_path, params=scope, headers=headers)
        assert before_swap.status_code == 200, before_swap.text
        first_request = _role_swap_request(before_swap.json())
        assert first_request["expected_primary_address_id"] == str(new_id)

        monkeypatch.setattr(addresses, "time_ns", lambda: stamp + 1)
        first = client.post(swap_path, params=scope, headers=headers, json=first_request)
        assert first.status_code == 200, first.text
        assert first.json()["backup_address_id"] == new_id
        closed = client.get(f"{base}/management-address-history", params=scope, headers=headers)
        assert closed.status_code == 200, closed.text
        item, = closed.json()["items"]
        assert (int(item["address_id"]), item["role"], item["address"]) == (old_id, "PRIMARY", old_ip)
        location_path = "/api/v2/integer/history-index/location-addresses"
        location_scope = scope | {"kind": "STATION", "location_id": str(station), "role": "PRIMARY", "limit": "1"}

        def read_location(*, instant=None, after=None):
            params = location_scope.copy()
            if instant is not None:
                params["at"] = f"2026-01-01T00:00:00.{instant:09}Z"
            if after is not None:
                params["after_id"] = str(after)
            return client.get(location_path, params=params, headers=headers)

        for instant, current in ((10, new_id), (11, backup_id), (12, backup_id), (None, backup_id)):
            page = read_location(instant=instant)
            assert page.status_code == 200, page.text
            cursor = page.json()["next_cursor"]
            assert cursor == old_id and page.json()["has_more"] is True
            archived, = page.json()["items"]
            assert (archived["address_id"], archived["role"], archived["address_closed"]) == (old_id, "PRIMARY", True)
            next_page = read_location(instant=instant, after=cursor)
            assert next_page.status_code == 200, next_page.text
            selected, = next_page.json()["items"]
            assert (selected["address_id"], selected["role"], selected["address_closed"]) == (current, "PRIMARY", False)
            assert next_page.json()["next_cursor"] is None
            out_of_scope = backup_id if current == new_id else new_id
            assert read_location(instant=instant, after=out_of_scope).status_code == 400

        monkeypatch.setattr(addresses, "time_ns", lambda: stamp + 2)
        second = client.post(swap_path, params=scope, headers=headers, json=_role_swap_request(first.json()))
        assert second.status_code == 200, second.text
        assert second.json()["primary_address_id"] == new_id
        assert second.json()["role_revision"] == str(stamp + 2)
        receipt = admitted.receipt_path.read_bytes()
        stale = client.post(swap_path, params=scope, headers=headers, json=first_request)
        assert stale.status_code == 409 and admitted.receipt_path.read_bytes() == receipt, stale.text

        exported = client.get("/api/v2/integer/static-snapshot", params={"site_id": "8"}, headers=headers)
        assert exported.status_code == 200, exported.text
        parsed = preflight_static_snapshot(exported.content, expected_site_id=8)
        assert parsed.schema == MANAGEMENT_ADDRESS_ROLE_SWAP_SNAPSHOT_SCHEMA
        assert [row["changed_at_ns"] for row in parsed.records["management_address_role_swaps"]] == [stamp + 1, stamp + 2]
        assert {row["address_id"] for row in parsed.records["management_address_periods"]} == {old_id, new_id}

    restored_root = tmp_path / "role-swap-after-cutover"
    restored_root.mkdir()
    restored = initialize_integer_site_from_snapshot(restored_root, 8, exported.content)
    assert writer._static_snapshot(restored) == exported.content


@pytest.mark.skipif(os.name != "nt", reason="requires native protected Windows startup and exclusive guards")
def test_role_swap_recovers_committed_pair_after_managed_backend_crash(control_temp):  # noqa: F811
    from test_v2_device_replacement_publication_recovery import _DEVICES, _call, _close, _native_publication_product, recovery

    start, arm, receipt, selection = _native_publication_product(
        control_temp, operation=recovery.MANAGEMENT_ADDRESS_ROLE_SWAP,
    )
    with start("before-marker") as (child, announced, _):
        assert announced["event"] == "listening", announced
        values = {"name": "Pair", "kind": "switch", "org_id": 1,
                  "primary_address": "192.0.2.20", "backup_address": "192.0.2.21"}
        status, created = _call(announced, "POST", f"{_DEVICES}?site_id=1", values)
        assert status == 200, created
        base = f"{_DEVICES}/{created['device_id']}"
        roles_path = f"{base}/management-address-roles?site_id=1"
        swap_path = f"{base}/swap-management-address-roles?site_id=1"
        status, previous = _call(announced, "GET", roles_path, launch=True)
        assert status == 200, previous
        old_receipt = receipt()
        arm.touch()
        with pytest.raises((http.client.RemoteDisconnected, ConnectionResetError)):
            _call(announced, "POST", swap_path, _role_swap_request(previous), launch=True)
        assert child.wait(timeout=10) == 73

    proof = recovery.pending_publication_path(selection.location.directory, recovery.MANAGEMENT_ADDRESS_ROLE_SWAP)
    assert proof.is_file() and receipt() == old_receipt
    with start("current") as (child, announced, events):
        assert announced["event"] == "listening", announced
        assert not proof.exists()
        status, current = _call(announced, "GET", roles_path, launch=True)
        assert status == 200, current
        assert current["primary_address_id"] == previous["backup_address_id"]
        assert current["backup_address_id"] == previous["primary_address_id"]
        assert current["primary_address"] == previous["backup_address"]
        assert current["backup_address"] == previous["primary_address"]
        assert current["role_revision"] is not None
        accepted = receipt()
        assert accepted.static_snapshot_sha256 != old_receipt.static_snapshot_sha256
        assert _call(announced, "POST", swap_path, _role_swap_request(previous), launch=True) == (200, current)
        assert receipt() == accepted
        _close(child, events)


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_native_ac_address_change_keeps_fit_ap_and_historical_address(admitted, monkeypatch, role):
    from netconsole.backend import v2_product_local_source
    from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
    from netconsole.repositories.v2_persistent_ac_mesh_link import IntegerAcMeshTarget, current_ac_mesh_address
    from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current

    owner = admitted.owner
    old_ip, unchanged_ip, new_ip = "192.0.2.70", "192.0.2.71", "192.0.2.72"
    other_role = "BACKUP" if role == "PRIMARY" else "PRIMARY"

    def register(site):
        ac = site.register_device("Controller", kind="ac")
        ap = site.register_device("Trackside FIT-AP", kind="fit_ap")
        old_id = site.register_management_address(ac, role, old_ip)
        other_id = site.register_management_address(ac, other_role, unchanged_ip)
        site.enroll_fit_ap(ap, ac)
        return ac, ap, old_id, other_id

    with owner.metadata_writer().open(runtime=owner) as session:
        ac, ap, old_id, other_id = session.mutate(register)
    monkeypatch.setattr(v2_product_local_source, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    owner.register_local_source(admitted.device, 1)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    base = f"/api/v2/integer/catalog/devices/{ac}"
    field = role.lower() + "_address"
    cutover = {f"expected_{field}_id": str(old_id), f"expected_{field}": old_ip, f"replacement_{field}": new_ip}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        path = f"{base}/change-{role.lower()}-address"
        response = client.post(path, params=scope, headers=headers, json=cutover)
        assert response.status_code == 200, response.text
        result = response.json()
        new_id = result["address_id"]
        assert (result["device_id"], result["old_address_id"], result[field]) == (ac, old_id, new_ip)
        assert new_id != old_id
        assert client.post(path, params=scope, headers=headers, json=cutover).json() == result

    cold = admitted.admission()
    with cold.hold_site() as (site, _, _), cold.hold_local_source(site) as local:
        listing = IntegerCatalog(site)
        detail = listing.get_device(ac, inventory=True)
        assert {(item.address_id, item.role, item.address) for item in detail.addresses.items} == {
            (new_id, role, new_ip), (other_id, other_role, unchanged_ip),
        }
        assert listing.get_device(ap, inventory=True).controller_id == ac
        ap_target = SimpleNamespace(device_id=ap, source_id=local.source_id, generation_id=local.generation_id)
        expected_primary = new_id if role == "PRIMARY" else other_id
        assert ProductRuntimeOpticalCoordinator._controller_identity(site, ap_target) == (ac, None, expected_primary)
        with pytest.raises(LookupError, match="target is not enrolled"):
            read_fit_ap_resource_current(site, ac_id=ac, address_id=old_id)

    with pytest.raises((LookupError, PermissionError)):
        cold.allocate_target(ac, old_id, "AC_MESH_LINK")
    target = cold.allocate_target(ac, new_id, "AC_MESH_LINK")
    source = SourceDeviceKey(target.source_id, target.generation_id, target.local_device_id)
    with cold.hold_site() as (site, _, _):
        assert current_ac_mesh_address(site, IntegerAcMeshTarget(8, source, ac, old_id, role)) is None
        assert current_ac_mesh_address(site, IntegerAcMeshTarget(8, source, ac, new_id, role)) == new_ip

    with catalog.open_v2_persistent_catalog(
        cold.enrollment, session_token="a" * 32, launch_id=cold.launch_id,
        runtime_admission=cold, live_static_enrollment=cold.live_static_enrollment,
    ) as app, TestClient(app) as client:
        history = client.get(f"{base}/management-address-history", params=scope, headers=headers)
        assert history.status_code == 200, history.text
        closed, = history.json()["items"]
        assert (int(closed["address_id"]), closed["role"], closed["address"]) == (old_id, role, old_ip)


@pytest.mark.parametrize("swap_roles", [False, True])
def test_ac_mesh_raw_and_facts_remain_readable_after_address_change(admitted, monkeypatch, swap_roles, role_swap_native_writes):
    from dataclasses import asdict

    from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import C08_MESH_V9, parse_native_ac_mesh_rows
    from netconsole.backend import v2_product_local_source
    from netconsole.repositories.v2_integer_foundation import _AC_MESH_LINK_DDL
    from netconsole.repositories.v2_persistent_ac_mesh_link import IntegerAcMeshTarget, publish_ac_mesh_observations

    owner = admitted.owner
    old_ip = "192.0.2.70"

    def register(site):
        ac = site.register_device("Controller", kind="ac")
        if swap_roles:
            site.register_management_address(ac, "PRIMARY", "192.0.2.71")
        return ac, site.register_management_address(ac, "BACKUP", old_ip)

    with owner.metadata_writer().open(runtime=owner) as session:
        ac, address = session.mutate(register)
    with closing(admitted.site._open("history", writable=True)) as db, db:
        db.execute(_AC_MESH_LINK_DDL)
    monkeypatch.setattr(v2_product_local_source, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    owner.register_local_source(admitted.device, 1)
    allocated = owner.allocate_target(ac, address, "AC_MESH_LINK")
    preview = owner.preview_target(ac, address)
    key = SourceDeviceKey(allocated.source_id, allocated.generation_id, allocated.local_device_id)
    target = IntegerAcMeshTarget(8, key, ac, address, "BACKUP")
    stamp = 1_800_000_000_000_000_000
    raw = (
        b"<AC>display wlan mesh-link ap\n09:22:01\nAP name : AP-01\n"
        b"Peer Name             Peer Mac        Local Mac        Status   RSSI  Rx/Tx\n"
        b"MR-02                 0011-2233-4455  6677-8899-aabb  Forwarding -52   123/456\n<AC>\n"
    )
    with owner.hold_site() as (site, _, _):
        task = admit_collection_task(site, operation="AC_MESH_LINK", session_id=None, source_id=key.source_id,
                                     generation_id=key.generation_id, device_id=ac, address_id=address,
                                     role=target.role, admitted_at_ns=stamp - 1)
        transition_collection_task(site, task, expected="ADMITTED", state="RUNNING")
        locator = f"ac_mesh_link/session-{task.session_id}/1.raw"
        raw_path = site.directory / "raw" / locator
        raw_path.parent.mkdir(parents=True)
        raw_path.write_bytes(raw)
        receipt_path = raw_path.with_suffix(".receipt")
        receipt = json.dumps({"kind": "ac-mesh-link-v9", "schema": 1, "target": asdict(target), "address": old_ip,
                              "task_id": task.task_id, "session_id": task.session_id, "sequence": 1,
                              "command": C08_MESH_V9, "received_ns": stamp, "size": len(raw),
                              "raw_sha256": sha256(raw).hexdigest()}, sort_keys=True, separators=(",", ":")).encode("ascii")
        receipt_path.write_bytes(receipt)
        digest = sha256(receipt).hexdigest()
        rows = tuple((task.session_id, 1, index, ac, address, key.source_id, key.generation_id, stamp, *row, digest)
                     for index, row in enumerate(parse_native_ac_mesh_rows(raw), 1))
        assert publish_ac_mesh_observations(site, rows) == len(rows) == 1
        finish_collection_task(site, task, outcome="OBSERVED", fact_count=len(rows), raw_receipt_sha256=digest,
                               raw_file_id=raw_path.stat().st_ino.to_bytes(16, "little").hex(),
                               receipt_file_id=receipt_path.stat().st_ino.to_bytes(16, "little").hex(),
                               raw_locator=locator, observed_at_ns=stamp)

    monkeypatch.setattr(addresses, "time_ns", lambda: stamp + 1)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        base = f"/api/v2/integer/catalog/devices/{ac}"
        if swap_roles:
            original = client.get(f"{base}/management-address-roles", params=scope, headers=headers)
            assert original.status_code == 200, original.text
            changed = client.post(f"{base}/swap-management-address-roles", params=scope, headers=headers,
                                  json=_role_swap_request(original.json()))
        else:
            changed = client.post(f"{base}/change-backup-address", params=scope,
                                  headers=headers, json={"expected_backup_address_id": str(address),
                                  "expected_backup_address": old_ip, "replacement_backup_address": "192.0.2.72"})
        assert changed.status_code == 200, changed.text

    cold = admitted.admission()
    with catalog.open_v2_persistent_catalog(
        cold.enrollment, session_token="a" * 32, launch_id=cold.launch_id,
        runtime_admission=cold, live_static_enrollment=cold.live_static_enrollment,
    ) as app, TestClient(app) as client:
        path = f"/api/v2/integer/history-index/ac-mesh/{task.task_id}/result"
        params = scope | {"device_id": str(ac), "address_id": str(address), "role": target.role,
                          "session_id": str(task.session_id), "receipt_sha256": digest}
        history = client.get(path, params=params, headers=headers)
        assert history.status_code == 200, history.text
        assert history.json()["command"]["observed_address"] == old_ip
        assert len(history.json()["command"]["observations"]) == 1
        evidence = client.get(path + "/raw", params=params, headers=headers)
        assert evidence.status_code == 200, evidence.text
        assert evidence.content == raw
        if swap_roles:
            with pytest.raises(PermissionError, match="reserved exact endpoint"):
                cold.allocate_target(ac, address, "AC_MESH_LINK", expected_target=preview)
            new = cold.allocate_target(ac, address, "AC_MESH_LINK", expected_target=cold.preview_target(ac, address))
            assert (new.address_id, new.role, new.address) == (address, "PRIMARY", old_ip)
            assert client.get(path, params=params | {"role": "PRIMARY"}, headers=headers).status_code == 403
        else:
            replacement = params | {"address_id": str(changed.json()["address_id"])}
            assert client.get(path, params=replacement, headers=headers).status_code == 403


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_native_mr_address_change_preserves_vehicle_and_exact_history(admitted, monkeypatch, role):
    from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import mr_command_contract
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.backend import v2_product_local_source
    from netconsole.repositories.v2_integer_foundation import _create_vehicle_assignment_schema
    from netconsole.repositories.v2_online_mr_sessions import create_online_mr_session, finish_online_mr_session

    owner = admitted.owner
    old_ip = "192.0.2.71"
    other_role = "BACKUP" if role == "PRIMARY" else "PRIMARY"
    other_ip = "192.0.2.72"
    new_ip = "192.0.2.73"
    changed_at = 1_800_000_000_000_000_001
    successor_start = "2027-01-15T08:00:00.000Z"
    predecessor_end = "2027-01-15T08:00:00.001Z"
    start = "2026-12-01T00:00:00.000Z"
    monkeypatch.setattr(addresses, "time_ns", lambda: changed_at)

    def prepare(site):
        vehicle = site.register_vehicle("Train-MR")
        device = site.register_device("Train MR", kind="mr")
        old_id = site.register_management_address(device, role, old_ip)
        other_id = site.register_management_address(device, other_role, other_ip)
        with closing(site._open("static", writable=True)) as db, db:
            _create_vehicle_assignment_schema(db)
        return vehicle, device, old_id, other_id

    with owner.metadata_writer().open(runtime=owner) as session:
        vehicle, device, old_id, other_id = session.mutate(prepare)

    monkeypatch.setattr(v2_product_local_source, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    owner.register_local_source(admitted.device, 1)
    target = owner.allocate_target(device, old_id, "MR_MESH_LINK")
    raw_bytes = b"synthetic MR command with no parseable observations"
    received_ns = changed_at - 1
    with owner.hold_site() as (site, root, held):
        source_scope = {"source_id": target.source_id, "generation_id": target.generation_id}
        online = create_online_mr_session(site, launch_id=owner.launch_id, device_id=device, address_id=old_id,
                                          role=role, address=old_ip, period_seconds=30)
        task = admit_collection_task(site, operation="MR_MESH_LINK", session_id=None, device_id=device,
                                     address_id=old_id, role=role, admitted_at_ns=received_ns - 1, **source_scope)
        transition_collection_task(site, task, expected="ADMITTED", state="RUNNING")
        domain, kind, command, _ = mr_command_contract(task.operation)
        locator = f"{domain}/session-{task.session_id}/1.raw"
        path = site.directory / "raw" / locator
        path.parent.mkdir(parents=True)
        path.write_bytes(raw_bytes)
        receipt_path = path.with_suffix(".receipt")
        receipt = json.dumps({
            "kind": kind, "schema": 1,
            "target": {"site_id": 8, "device_id": device, "address_id": old_id, "role": role,
                       "source": source_scope | {"local_device_id": target.local_device_id}},
            "address": old_ip, "task_id": task.task_id, "session_id": task.session_id, "sequence": 1,
            "command": command, "received_ns": received_ns, "size": len(raw_bytes),
            "raw_sha256": sha256(raw_bytes).hexdigest(),
        }, sort_keys=True, separators=(",", ":")).encode("ascii")
        receipt_path.write_bytes(receipt)
        digest = sha256(receipt).hexdigest()
        finish_collection_task(
            site, task, outcome="RAW_ONLY", fact_count=None, raw_receipt_sha256=digest, raw_locator=locator,
            raw_file_id=_pin_raw_object(root, path, held)[1], receipt_file_id=_pin_raw_object(root, receipt_path, held)[1],
            observed_at_ns=received_ns,
        )

    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    rail = "/api/v2/integer/catalog/rail-base-data"
    device_path = f"/api/v2/integer/catalog/devices/{device}"
    field = role.lower() + "_address"
    payload = {f"expected_{field}_id": str(old_id), f"expected_{field}": old_ip, f"replacement_{field}": new_ip}
    assignment_request = {"vehicle_id": str(vehicle), "device_id": str(device), "address_id": str(old_id),
                          "role": role, "expected_address": old_ip, "effective_from": start}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assigned = client.post(rail + "/vehicle-assignments", params=scope, headers=headers, json=assignment_request)
        assert assigned.status_code == 200, assigned.text
        old_assignment = assigned.json()["vehicle_assignments"][0]
        path = device_path + f"/change-{role.lower()}-address"
        blocked = client.post(path, params=scope, headers=headers, json=payload)
        assert blocked.status_code == 409 and "Online MR" in blocked.json()["detail"], blocked.text
        with owner.hold_site() as (site, _, __):
            finish_online_mr_session(site, online, launch_id=owner.launch_id, state="STOPPED")
        conflict = client.post(path, params=scope, headers=headers, json=payload | {f"replacement_{field}": other_ip})
        assert conflict.status_code == 409 and "already belongs" in conflict.json()["detail"], conflict.text
        saved = client.post(path, params=scope, headers=headers, json=payload)
        assert saved.status_code == 200, saved.text
        assert saved.json()["device_id"] == device
        new_id = saved.json()["address_id"]
        assert new_id not in {old_id, other_id}
        retried = client.post(path, params=scope, headers=headers, json=payload)
        assert retried.json() == saved.json()
        stale = client.post(rail + "/vehicle-assignments", params=scope, headers=headers,
                            json=assignment_request | {"effective_from": predecessor_end})
        assert stale.status_code == 409, stale.text
        invalid_end = client.put(rail + f"/vehicle-assignments/{old_assignment['assignment_id']}", params=scope,
                                 headers=headers, json={"expected_effective_until": predecessor_end,
                                                        "effective_until": "2027-01-15T08:00:00.002Z"})
        assert invalid_end.status_code == 409, invalid_end.text
        with owner.hold_site() as (site, _, __):
            with pytest.raises(PermissionError, match="address was closed"):
                create_online_mr_session(site, launch_id=owner.launch_id, device_id=device, address_id=old_id,
                                         role=role, address=old_ip, period_seconds=30)

    reopened = admitted.admission()
    with catalog.open_v2_persistent_catalog(
        reopened.enrollment, session_token="a" * 32, launch_id=reopened.launch_id,
        runtime_admission=reopened, live_static_enrollment=reopened.live_static_enrollment,
    ) as app, TestClient(app) as client:
        scope["requested_launch_id"] = reopened.launch_id
        record = client.get(rail, params=scope, headers=headers)
        assert record.status_code == 200, record.text
        assert {(row["address_id"], row["role"], row["address"]) for row in record.json()["mr_addresses"]} == {
            (new_id, role, new_ip), (other_id, other_role, other_ip),
        }
        old, new = record.json()["vehicle_assignments"]
        assert old == old_assignment | {"effective_until": predecessor_end}
        assert new == old_assignment | {"assignment_id": new["assignment_id"], "address_id": new_id,
                                        "address": new_ip, "effective_from": successor_start}
        old_address = client.get(device_path + "/management-address-history", params=scope, headers=headers)
        assert old_address.status_code == 200, old_address.text
        assert old_address.json()["items"] == [{"address_id": old_id, "role": role, "address": old_ip,
                                                "opened_at_ns": None, "closed_at_ns": str(changed_at)}]
        history = "/api/v2/integer/history-index/mr-mesh"
        history_scope = scope | {"device_id": str(device), "address_id": str(old_id), "role": role}
        result = client.get(history + "/archive", params=history_scope | {
            "from_ns": str(received_ns), "before_ns": str(changed_at),
        }, headers=headers)
        assert result.status_code == 200, result.text
        archived, = result.json()["items"]
        assert archived["task_id"] == task.task_id and archived["outcome"] == "RAW_ONLY"
        raw = client.get(f"{history}/{task.task_id}/result/raw", params=history_scope | {
            "session_id": str(task.session_id), "receipt_sha256": digest,
        }, headers=headers)
        assert raw.status_code == 200 and raw.content == raw_bytes, raw.text
        assert raw.headers["x-netconsole-raw-receipt-sha256"] == digest
        assert client.get(history + "/latest", params=history_scope, headers=headers).status_code == 403
        latest = client.get(history + "/latest", params=history_scope | {"address_id": str(new_id)}, headers=headers)
        assert latest.status_code == 200 and latest.json()["command"] is None, latest.text


def _change(admitted, *, role="PRIMARY", old_id=1, old_ip="192.0.2.1", new_ip="192.0.2.2", approve=True):
    owner = admitted.owner
    operation = partial(
        addresses.change_management_address, device_id=admitted.device, role=role,
        expected_address_id=old_id, expected_address=old_ip, replacement_address=new_ip,
    )
    with owner.metadata_writer().open(runtime=owner) as session:
        return session.mutate(operation, management_address_periods=approve)


def _static_state(admitted):
    owner = admitted.owner
    with owner.hold_site():
        return writer._static_snapshot(PersistentIntegerSite(owner.enrollment.root, owner.enrollment.site_id))


def test_fit_ap_address_generations_reuse_historical_ip_only_with_verified_observation(admitted, monkeypatch):
    owner = admitted.owner
    first_ip, middle_ip = "192.0.2.30", "192.0.2.31"

    def register(site):
        device = site.register_device("FIT-AP address generation", kind="fit_ap")
        address_id = site.register_management_address(device, "PRIMARY", first_ip)
        return device, address_id

    with owner.metadata_writer().open(runtime=owner) as session:
        device, first_id = session.mutate(register)
    original = _static_state(admitted)
    common = {
        "device_id": device,
        "role": "PRIMARY",
        "expected_address_id": first_id,
        "expected_address": first_ip,
        "replacement_address": middle_ip,
    }
    with owner.metadata_writer().open(runtime=owner) as session:
        with pytest.raises(DeviceEditConflict, match="supported kind"):
            session.mutate(partial(addresses.change_management_address, **common), management_address_periods=True)
    assert _static_state(admitted) == original
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        response = client.post(
            f"/api/v2/integer/catalog/devices/{device}/change-primary-address",
            params={"site_id": "8", "requested_launch_id": owner.launch_id},
            headers={"x-netconsole-session": "a" * 32},
            json={
                "expected_primary_address_id": str(first_id),
                "expected_primary_address": first_ip,
                "replacement_primary_address": middle_ip,
            },
        )
        assert response.status_code == 409, response.text
    assert _static_state(admitted) == original

    stamps = iter((1_800_000_000_000_000_001, 1_800_000_000_000_000_002))
    monkeypatch.setattr(addresses, "time_ns", lambda: next(stamps))
    with owner.metadata_writer().open(runtime=owner) as session:
        middle_id = session.mutate(
            partial(addresses.change_management_address, **common, verified_fit_ap_observation=True),
            management_address_periods=True,
        )
        last_id = session.mutate(
            partial(
                addresses.change_management_address, device_id=device, role="PRIMARY",
                expected_address_id=middle_id, expected_address=middle_ip, replacement_address=first_ip,
                verified_fit_ap_observation=True,
            ),
            management_address_periods=True,
        )

    cold = admitted.admission()
    with cold.hold_site() as (site, _, _), closing(site._open("static")) as db:
        assert first_id < middle_id < last_id
        assert db.execute(
            "SELECT address_id,device_id,role,address FROM management_addresses WHERE device_id=? ORDER BY address_id",
            (device,),
        ).fetchall() == [
            (first_id, device, "PRIMARY", first_ip),
            (middle_id, device, "PRIMARY", middle_ip),
            (last_id, device, "PRIMARY", first_ip),
        ]
        assert db.execute(
            "SELECT address_id,opened_at_ns,closed_at_ns,successor_address_id FROM management_address_periods ORDER BY address_id"
        ).fetchall() == [
            (first_id, None, 1_800_000_000_000_000_001, middle_id),
            (middle_id, 1_800_000_000_000_000_001, 1_800_000_000_000_000_002, last_id),
            (last_id, 1_800_000_000_000_000_002, None, None),
        ]
        active = db.execute(
            "SELECT a.address_id,a.address FROM management_addresses a WHERE a.device_id=?"
            + addresses.active_management_address_filter(db),
            (device,),
        ).fetchall()
        assert active == [(last_id, first_ip)]
        assert addresses.management_address_id_at(db, device, "PRIMARY", first_ip, 1_800_000_000_000_000_000) == first_id
        assert addresses.management_address_id_at(db, device, "PRIMARY", middle_ip, 1_800_000_000_000_000_001) == middle_id
        assert addresses.management_address_id_at(db, device, "PRIMARY", first_ip, 1_800_000_000_000_000_002) == last_id
        assert db.execute("SELECT seq FROM sqlite_sequence WHERE name='management_addresses'").fetchone()[0] >= last_id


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
    monkeypatch.setattr(addresses, "time_ns", lambda: 1_800_000_000_000_000_001)
    returned_id = _change(admitted, old_id=new_id, old_ip="192.0.2.2", new_ip="192.0.2.1")
    assert returned_id > new_id and returned_id != 1
    current = admitted.admission()
    with current.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT address_id,address FROM management_addresses WHERE role='PRIMARY' ORDER BY address_id").fetchall() == [
            (1, "192.0.2.1"), (new_id, "192.0.2.2"), (returned_id, "192.0.2.1"),
        ]
        assert addresses.management_address_id_at(db, admitted.device, "PRIMARY", "192.0.2.1", 1_799_999_999_999_999_999) == 1
        assert addresses.management_address_id_at(db, admitted.device, "PRIMARY", "192.0.2.1", 1_800_000_000_000_000_001) == returned_id
    monkeypatch.setattr(addresses, "time_ns", lambda: 1_800_000_000_000_000_002)
    next_id = _change(admitted, old_id=returned_id, old_ip="192.0.2.1", new_ip="192.0.2.3")
    assert next_id > returned_id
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


def test_address_generation_migration_preserves_ids_indexes_and_foreign_keys(tmp_path):
    import sqlite3

    database = tmp_path / "static.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
            CREATE TABLE devices(device_id INTEGER PRIMARY KEY);
            INSERT INTO devices VALUES (7);
            CREATE TABLE management_addresses(
                address_id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id INTEGER NOT NULL REFERENCES devices(device_id),
                role TEXT NOT NULL, address TEXT NOT NULL, UNIQUE(device_id,role,address)
            );
            INSERT INTO management_addresses VALUES (11,7,'PRIMARY','192.0.2.1');
            CREATE INDEX management_addresses_device_role_idx ON management_addresses(device_id,role);
            CREATE TABLE address_observations(
                observation_id INTEGER PRIMARY KEY,
                address_id INTEGER NOT NULL REFERENCES management_addresses(address_id)
            );
            INSERT INTO address_observations VALUES (1,11);
        """)

    class Site:
        def _open(self, name, *, writable=False):
            assert name == "static" and writable
            db = sqlite3.connect(database)
            db.execute("PRAGMA foreign_keys=ON")
            return db

    with closing(Site()._open("static", writable=True)) as db:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("PRAGMA legacy_alter_table=ON")
        db.execute("BEGIN IMMEDIATE")
        addresses._rebuild_management_address_generations(db)
        assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        db.rollback()
    with sqlite3.connect(database) as db:
        assert not addresses.management_address_generation_schema_present(db)
        assert db.execute("SELECT address_id FROM management_addresses").fetchall() == [(11,)]

    with closing(Site()._open("static", writable=True)) as db:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("PRAGMA legacy_alter_table=ON")
        db.execute("BEGIN IMMEDIATE")
        addresses._rebuild_management_address_generations(db)
        assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        db.commit()
    with sqlite3.connect(database) as db:
        assert addresses.management_address_generation_schema_present(db)
        assert db.execute("SELECT address_id,device_id,role,address FROM management_addresses").fetchall() == [
            (11, 7, "PRIMARY", "192.0.2.1"),
        ]
        assert db.execute("PRAGMA foreign_key_list(address_observations)").fetchone()[2] == "management_addresses"
        assert db.execute("PRAGMA index_list(management_addresses)").fetchall()[0][1] == "management_addresses_device_role_idx"
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        db.execute("INSERT INTO management_addresses(device_id,role,address) VALUES (7,'PRIMARY','192.0.2.1')")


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


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_closed_address_rejects_new_targets_but_exact_task_history_and_raw_remain(admitted, role):
    from netconsole.repositories.v2_persistent_config_snapshots import preview_config_batch_targets
    from netconsole.repositories.v2_persistent_device_software_version import read_device_software_version_current
    from netconsole.repositories.v2_persistent_heartbeat_facts import require_current_heartbeat_target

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
    old_id, old_ip = (1, "192.0.2.1") if role == "PRIMARY" else (backup_id, "192.0.2.10")
    other_id = backup_id if role == "PRIMARY" else 1
    other_role = "BACKUP" if role == "PRIMARY" else "PRIMARY"
    field = role.lower() + "_address"
    payload = b"synthetic LLDP observation"
    receipt = json.dumps({"kind": "switch-lldp", "raw_sha256": sha256(payload).hexdigest()}).encode()
    digest = sha256(receipt).hexdigest()
    with owner.hold_site() as (site, _, __):
        assert preview_runtime_target(site, device, old_id).address == old_ip
        assert resolve_runtime_target(site, device, old_id, **source_scope).local_device_id == 41
        task = admit_collection_task(
            site, operation="SWITCH_LLDP", session_id=9001, device_id=device, address_id=old_id,
            role=role, admitted_at_ns=10, **source_scope,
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

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        switched = client.post(f"/api/v2/integer/catalog/devices/{device}/change-{role.lower()}-address",
            params={"site_id": "8", "requested_launch_id": owner.launch_id}, headers={"x-netconsole-session": "a" * 32},
            json={f"expected_{field}_id": str(old_id), f"expected_{field}": old_ip,
                  f"replacement_{field}": "192.0.2.2"})
        assert switched.status_code == 200, switched.text
        new_id = switched.json()["address_id"]
    reopened = admitted.admission()
    with catalog.open_v2_persistent_catalog(
        reopened.enrollment, session_token="a" * 32, launch_id=reopened.launch_id,
        runtime_admission=reopened, live_static_enrollment=reopened.live_static_enrollment,
    ) as app, TestClient(app) as client:
        headers = {"x-netconsole-session": "a" * 32}
        scope = {"site_id": "8", "requested_launch_id": reopened.launch_id}
        history = client.get(f"/api/v2/integer/catalog/devices/{device}/management-address-history", params=scope, headers=headers)
        assert history.status_code == 200, history.text
        assert history.headers["Cache-Control"] == "no-store"
        previous, = history.json()["items"]
        assert (previous["address_id"], previous["role"], previous["address"]) == (old_id, role, old_ip)
        assert previous["opened_at_ns"] is None and int(previous["closed_at_ns"]) > 0
        for selected, selected_role, expected in ((old_id, role, [task.task_id]), (old_id, other_role, []),
                                                  (new_id, role, []), (other_id, other_role, [])):
            rows = client.get("/api/v2/integer/tasks/history", params={**scope, "operation": "SWITCH_LLDP",
                "device_id": str(device), "address_id": str(selected),
                "role": selected_role}, headers=headers)
            assert rows.status_code == 200, rows.text
            assert [row["task_id"] for row in rows.json()["items"]] == expected
    with reopened.hold_site() as (site, _, __):
        with pytest.raises(PermissionError, match="selected management address is not current"):
            preview_runtime_target(site, device, old_id)
        with pytest.raises(PermissionError, match="management address is closed"):
            resolve_runtime_target(site, device, old_id, **source_scope)
        quick_ping = QuickPingAdmission(site.site_id, 1, source, generation, device, old_id, role)
        with pytest.raises(ValueError, match="approved Quick Ping target or address is not current"):
            _admit_under_held_pins(site, quick_ping, approved_address=old_ip)
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT task_id FROM tasks").fetchall() == [(task.task_id,)]
        assert preview_runtime_target(site, device, new_id).address == "192.0.2.2"
        assert resolve_runtime_target(site, device, new_id, **source_scope).address == "192.0.2.2"
        other = resolve_runtime_target(site, device, other_id, **source_scope)
        assert (other.role, other.address) == (other_role, "192.0.2.10" if role == "PRIMARY" else "192.0.2.1")
        assert preview_config_batch_targets(site, (device,), role)[0]["address_id"] == str(new_id)
        with pytest.raises(LookupError, match="software version target is no longer current"):
            read_device_software_version_current(site, device_id=device, address_id=old_id)
        with pytest.raises(PermissionError, match="current independently approved integer target"):
            require_current_heartbeat_target(site, SimpleNamespace(
                device_id=device, address_id=old_id, role=role, target=old_ip, **source_scope,
            ))
        require_current_heartbeat_target(site, SimpleNamespace(
            device_id=device, address_id=new_id, role=role, target="192.0.2.2", **source_scope,
        ))
        assert read_collection_history(site, operation="SWITCH_LLDP", device_id=device, address_id=new_id) == ()
        assert read_collection_history(site, operation="SWITCH_LLDP", device_id=device, address_id=old_id) == (original[0],)
        assert read_exact_persisted_task_raw_evidence(site, task.task_id, task.session_id, digest) == original
        with pytest.raises(PermissionError, match="task/receipt scope changed"):
            read_exact_persisted_task_raw_evidence(site, task.task_id, task.session_id + 1, digest)
        admitted_other = admit_collection_task(site, operation="SWITCH_LLDP", session_id=9002, device_id=device,
            address_id=other_id, role=other_role, admitted_at_ns=12, **source_scope)
        assert (admitted_other.address_id, admitted_other.role) == (other_id, other_role)


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_other_device_address_change_preserves_identity_and_quick_ping_target(admitted, role):
    owner = admitted.owner
    devices_path = "/api/v2/integer/catalog/devices"
    target_path = "/api/v2/integer/quick-ping/target"
    headers = {"x-netconsole-session": "a" * 32}
    site_scope = {"site_id": "8"}
    scope = site_scope | {"requested_launch_id": owner.launch_id}
    primary, backup, replacement = "192.0.2.50", "192.0.2.51", "192.0.2.52"
    field = role.lower() + "_address"
    directory = admitted.site.directory
    databases = [directory / f"{domain}.sqlite3" for domain in ("static", "dynamic", "tasks", "history")]

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        registration = client.post(devices_path, params=site_scope, headers=headers, json={
            "name": "Station equipment", "kind": "other", "org_id": str(admitted.line),
            "primary_address": primary, "backup_address": backup,
        })
        assert registration.status_code == 200, registration.text
        device = registration.json()["device_id"]
        detail_path = f"{devices_path}/{device}"
        detail_scope = site_scope | {"inventory": "true"}
        original = client.get(detail_path, params=detail_scope, headers=headers).json()
        old, = (item for item in original["addresses"]["items"] if item["role"] == role)
        unchanged, = (item for item in original["addresses"]["items"] if item["role"] != role)
        target_scope = site_scope | {"launch_id": owner.launch_id, "device_id": str(device)}
        old_target = target_scope | {"address_id": str(old["address_id"])}
        current = client.get(target_path, params=old_target, headers=headers)
        assert current.status_code == 200, current.text
        assert (current.json()["address"], current.json()["role"]) == (old["address"], role)

        change_path = f"{detail_path}/change-{role.lower()}-address"
        change = {f"expected_{field}_id": str(old["address_id"]), f"expected_{field}": old["address"],
                  f"replacement_{field}": replacement}
        protected = {path: path.read_bytes() for path in (*databases, admitted.marker, admitted.receipt_path)}
        conflict = client.post(change_path, params=scope, headers=headers, json=change | {
            f"replacement_{field}": unchanged["address"],
        })
        assert conflict.status_code == 409, conflict.text
        assert all(path.read_bytes() == previous for path, previous in protected.items())

        changed = client.post(change_path, params=scope, headers=headers, json=change)
        assert changed.status_code == 200, changed.text
        result = changed.json()
        successor = result["address_id"]
        assert (result["device_id"], result["old_address_id"], result[field]) == (device, old["address_id"], replacement)
        assert type(successor) is int and successor > max(old["address_id"], unchanged["address_id"])
        receipt = owner.static_receipt
        repeated = client.post(change_path, params=scope, headers=headers, json=change)
        assert repeated.status_code == 200 and repeated.json() == result
        assert owner.static_receipt == receipt
        assert all(path.read_bytes() == protected[path] for path in databases[1:])

    reopened = admitted.admission()
    with catalog.open_v2_persistent_catalog(
        reopened.enrollment, session_token="a" * 32, launch_id=reopened.launch_id,
        runtime_admission=reopened, live_static_enrollment=reopened.live_static_enrollment,
    ) as app, TestClient(app) as client:
        detail = client.get(detail_path, params=detail_scope, headers=headers)
        assert detail.status_code == 200, detail.text
        saved = detail.json()
        assert saved["device"] == original["device"]
        assert sorted(saved["addresses"]["items"], key=lambda row: row["address_id"]) == [
            unchanged, {"address_id": successor, "role": role, "address": replacement},
        ]
        inventory = client.get(devices_path, params=detail_scope | {"kind": "other"}, headers=headers)
        assert inventory.status_code == 200, inventory.text
        row, = inventory.json()["items"]
        assert (row["device_id"], row[field]) == (device, replacement)
        history = client.get(f"{detail_path}/management-address-history",
                             params=scope | {"requested_launch_id": reopened.launch_id}, headers=headers)
        assert history.status_code == 200, history.text
        previous, = history.json()["items"]
        assert (previous["address_id"], previous["role"], previous["address"]) == (old["address_id"], role, old["address"])
        assert previous["opened_at_ns"] is None and int(previous["closed_at_ns"]) > 0
        old_target = old_target | {"launch_id": reopened.launch_id}
        assert client.get(target_path, params=old_target, headers=headers).status_code == 403
        new_target = client.get(target_path, params=old_target | {"address_id": str(successor)}, headers=headers)
        assert new_target.status_code == 200, new_target.text
        target = new_target.json()
        assert (target["device_id"], target["address_id"], target["role"], target["address"]) == (
            device, successor, role, replacement,
        )


def test_management_address_history_checks_exact_scope_and_paginates_after_repeated_moves(admitted, monkeypatch):
    owner = admitted.owner
    device = admitted.device
    token = {"x-netconsole-session": "a" * 32}
    path = f"/api/v2/integer/catalog/devices/{device}/management-address-history"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    monkeypatch.setattr(addresses, "MANAGEMENT_ADDRESS_HISTORY_PAGE_SIZE", 1)
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.get(path, params=scope).status_code == 401
        assert client.get(path, params={**scope, "site_id": "9"}, headers=token).status_code == 409
        assert client.get(path, params={**scope, "requested_launch_id": "f" * 32}, headers=token).status_code == 409
        assert client.get(path, params=[*scope.items(), ("site_id", "8")], headers=token).status_code == 409
        assert client.get(path, params={**scope, "before_address_id": "01"}, headers=token).status_code == 400
        assert client.get(path.replace(f"/{device}/", "/999/"), params=scope, headers=token).status_code == 404
        empty = client.get(path, params=scope, headers=token)
        assert empty.status_code == 200
        assert empty.json()["items"] == [] and empty.json()["next_cursor"] is None

    working = admitted.admission()
    fixture = SimpleNamespace(owner=working, device=device)
    first_successor = _change(fixture)
    latest_primary = _change(fixture, old_id=first_successor, old_ip="192.0.2.2", new_ip="192.0.2.3")
    reopened = admitted.admission()
    scope["requested_launch_id"] = reopened.launch_id
    with catalog.open_v2_persistent_catalog(
        reopened.enrollment, session_token="a" * 32, launch_id=reopened.launch_id,
        runtime_admission=reopened, live_static_enrollment=reopened.live_static_enrollment,
    ) as app, TestClient(app) as client:
        first = client.get(path, params=scope, headers=token)
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["device_id"] == device and body["site_id"] == 8 and body["launch_id"] == reopened.launch_id
        item, = body["items"]
        assert (item["address_id"], item["address"], item["role"]) == (first_successor, "192.0.2.2", "PRIMARY")
        assert int(item["opened_at_ns"]) < int(item["closed_at_ns"])
        assert body["next_cursor"] == first_successor
        second = client.get(path, params={**scope, "before_address_id": str(first_successor)}, headers=token)
        assert second.status_code == 200, second.text
        assert second.json()["items"] == [{"address_id": 1, "role": "PRIMARY", "address": "192.0.2.1",
                                          "opened_at_ns": None, "closed_at_ns": item["opened_at_ns"]}]
        assert second.json()["next_cursor"] is None
        current = client.get(f"/api/v2/integer/catalog/devices/{device}", params={"site_id": "8", "inventory": "true"}, headers=token)
        assert current.status_code == 200, current.text
        assert current.json()["addresses"]["items"] == [{"address_id": latest_primary, "role": "PRIMARY", "address": "192.0.2.3"}]


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_native_catalog_cutover_keeps_stopped_plan_and_reconciles_exact_retry(admitted, role):
    owner = admitted.owner
    old_id, old_ip = 1, "192.0.2.1"
    if role == "BACKUP":
        old_ip = "192.0.2.10"
        with owner.metadata_writer().open(runtime=owner) as session:
            old_id = session.mutate(lambda site: site.register_management_address(admitted.device, role, old_ip))
    field = role.lower() + "_address"
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    plan_scope = {"site_id": "8", "launch_id": owner.launch_id}
    path = f"/api/v2/integer/catalog/devices/{admitted.device}/change-{role.lower()}-address"
    plan_path = "/api/v2/integer/unattended/plan"
    cutover = {f"expected_{field}_id": str(old_id), f"expected_{field}": old_ip,
               f"replacement_{field}": "192.0.2.2"}
    endpoint = {"operation": "SWITCH_LLDP", "device_id": str(admitted.device), "address_id": str(old_id),
                "role": role, "address": old_ip}
    plan = {"quick_ping_targets": [], "heartbeat_targets": [], "syslog": False, "period_seconds": 17,
            "switch_targets": [endpoint]}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready", headers=headers).json()[f"device_{field}_change_enabled"]
        body = {"plan": plan, "expected_revision": None, "syslog_revision": None}
        saved = client.put(plan_path, params=plan_scope, headers=headers, json=body)
        assert saved.status_code == 200, saved.text
        saved = saved.json()
        assert saved["plan"]["switch_targets"][0]["state"] == "READY"
        old_receipt = owner.static_receipt
        assert client.post(path, params=scope, json=cutover).status_code == 401
        assert client.post(path, params=scope | {"site_id": "9"}, headers=headers, json=cutover).status_code == 409
        assert client.post(path, params=scope | {"requested_launch_id": "stale"}, headers=headers, json=cutover).status_code == 409
        assert client.post(path, params=scope | {"other": ""}, headers=headers, json=cutover).status_code == 409
        assert client.post(path, params=scope, headers=headers, json=cutover | {f"expected_{field}_id": old_id}).status_code == 422
        assert client.post(path, params=scope, headers=headers, json=cutover | {f"expected_{field}": "192.0.2.16"}).status_code == 409
        if role == "BACKUP":
            wrong_role = cutover | {f"expected_{field}_id": "1", f"expected_{field}": "192.0.2.1"}
            assert client.post(path, params=scope, headers=headers, json=wrong_role).status_code == 409
            collision = cutover | {f"replacement_{field}": "192.0.2.1"}
            assert client.post(path, params=scope, headers=headers, json=collision).status_code == 409
        assert owner.static_receipt == old_receipt
        changed = client.post(path, params=scope, headers=headers, json=cutover)
        assert changed.status_code == 200, changed.text
        result = changed.json()
        assert result["site_id"] == 8 and result["launch_id"] == owner.launch_id
        assert (result["device_id"], result["old_address_id"], result[field]) == (admitted.device, old_id, "192.0.2.2")
        assert result["address_id"] != old_id
        current_receipt = owner.static_receipt
        assert current_receipt != old_receipt
        repeated = client.post(path, params=scope, headers=headers, json=cutover)
        assert repeated.status_code == 200, repeated.text
        assert repeated.json() == result and owner.static_receipt == current_receipt
        readback = client.get(plan_path, params=plan_scope, headers=headers).json()
        assert readback["revision"] == saved["revision"]
        assert readback["plan"]["switch_targets"] == [saved["plan"]["switch_targets"][0] | {
            "state": "UNAVAILABLE", "reason": "ADDRESS_CLOSED",
        }]
        assert client.put(plan_path, params=plan_scope, headers=headers,
                          json=body | {"expected_revision": saved["revision"]}).status_code == 409
        newer = client.post(path, params=scope, headers=headers, json={
            f"expected_{field}_id": str(result["address_id"]), f"expected_{field}": "192.0.2.2",
            f"replacement_{field}": "192.0.2.3",
        })
        assert newer.status_code == 200, newer.text
        assert client.post(path, params=scope, headers=headers, json=cutover).status_code == 409


@pytest.mark.parametrize("kind", ["switch", "ac"])
def test_competing_backup_cutovers_commit_one_successor(admitted, kind):
    owner = admitted.owner
    def register(site):
        device = admitted.device if kind == "switch" else site.register_device("Controller", kind="ac")
        return device, site.register_management_address(device, "BACKUP", "192.0.2.10")

    with owner.metadata_writer().open(runtime=owner) as session:
        device, backup = session.mutate(register)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    path = f"/api/v2/integer/catalog/devices/{device}/change-backup-address"
    original = {"expected_backup_address_id": str(backup), "expected_backup_address": "192.0.2.10"}
    start = Barrier(2, timeout=10)
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def cutover(replacement):
            start.wait()
            return client.post(path, params=scope, headers=headers,
                               json=original | {"replacement_backup_address": replacement})

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(cutover, ("192.0.2.20", "192.0.2.21"), timeout=30))
        assert sorted(reply.status_code for reply in replies) == [200, 409]
        winner = next(reply.json() for reply in replies if reply.status_code == 200)
        assert client.post(path, params=scope, headers=headers,
                           json=original | {"replacement_backup_address": winner["backup_address"]}).json() == winner
    with owner.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT address_id,role,address FROM management_addresses ORDER BY address_id").fetchall() == [
            (1, "PRIMARY", "192.0.2.1"), (backup, "BACKUP", "192.0.2.10"),
            (winner["address_id"], "BACKUP", winner["backup_address"]),
        ]
        assert db.execute("SELECT successor_address_id FROM management_address_periods WHERE address_id=?",
                          (backup,)).fetchone() == (winner["address_id"],)


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_native_catalog_cutover_waits_for_terminal_and_resident_plan(admitted, monkeypatch, role):
    from netconsole.backend import v2_product_local_source, v2_product_runtime_resident_plan
    from netconsole.backend.v2_product_runtime_terminal import NativeTerminalCredential, ProductRuntimeTerminal
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from test_v2_product_runtime_terminal import Transport

    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        backup = session.mutate(lambda site: site.register_management_address(admitted.device, "BACKUP", "192.0.2.10"))
    old_id, old_ip = (1, "192.0.2.1") if role == "PRIMARY" else (backup, "192.0.2.10")
    field = role.lower() + "_address"
    for module in (v2_product_local_source, v2_product_runtime_resident_plan):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    owner.register_local_source(admitted.device, backup if role == "PRIMARY" else 1)
    with owner.hold_site() as (site, _, __), owner.hold_local_source(site) as source:
        plan = {"site_id": site.site_id, "syslog_enabled": False, "period_seconds": 17,
                "quick_ping": [{"device_id": admitted.device, "address_id": old_id}], "heartbeat": [], "mr_mesh_link": []}
        claims = {"plan": plan, "source_id": source.source_id, "generation_id": source.generation_id, "syslog_revision": None}

    budget = ResourceBudget()
    terminal = ProductRuntimeTerminal(
        owner, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1), factory=Transport,
    )
    selection = terminal.selection(admitted.device, old_id, "SSH")
    credential = NativeTerminalCredential(22, "fixture", "synthetic")
    handle = terminal.open(selection, credential)["session_handle"]
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    path = f"/api/v2/integer/catalog/devices/{admitted.device}/change-{role.lower()}-address"
    cutover = {f"expected_{field}_id": str(old_id), f"expected_{field}": old_ip,
               f"replacement_{field}": "192.0.2.2"}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment, runtime_terminal=terminal,
    ) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready", headers=headers).json()[f"device_{field}_change_enabled"]
        before = owner.static_receipt
        denied = client.post(path, params=scope, headers=headers, json=cutover)
        assert denied.status_code == 409 and "terminal and SFTP" in denied.text
        assert terminal.close(handle)
        started = owner.append_resident_plan_event("START_PENDING", **claims)
        active = owner.append_resident_plan_event("ACTIVE", **claims, prior=started)
        denied = client.post(path, params=scope, headers=headers, json=cutover)
        assert denied.status_code == 409 and "resident plan" in denied.text
        stopping = owner.append_resident_plan_event("STOP_REQUESTED", **claims, prior=active)
        denied = client.post(path, params=scope, headers=headers, json=cutover)
        assert denied.status_code == 409 and "resident plan" in denied.text
        assert owner.static_receipt == before
        owner.append_resident_plan_event("REVOKED", **claims, prior=stopping)
        changed = client.post(path, params=scope, headers=headers, json=cutover)
        assert changed.status_code == 200, changed.text
        with pytest.raises(PermissionError, match="selected management address is not current"):
            terminal.open(selection, credential)
        successor = terminal.selection(admitted.device, changed.json()["address_id"], "SSH")
        assert successor.address == "192.0.2.2"
        assert terminal.close(terminal.open(successor, credential)["session_handle"])
        assert owner.local_source_state() == "READY"
        # Resubmitting the old exact identity must stop before any new admission.
        refused = client.post("/api/v2/integer/unattended/start",
            params={"site_id": "8", "launch_id": owner.launch_id}, headers=headers, json={
                "quick_ping_targets": [{"device_id": str(admitted.device), "address_id": str(old_id)}],
                "heartbeat_targets": [], "syslog": False, "syslog_revision": None, "period_seconds": 17,
            })
        assert refused.status_code == 403 and "selected target unavailable" in refused.text
        with owner.hold_site() as (site, _, __), closing(site._open("tasks")) as db:
            assert db.execute("SELECT count(*) FROM tasks").fetchone() == (0,)


@pytest.mark.parametrize("pending", [False, True])
def test_native_catalog_rejects_cutover_of_local_source_endpoint(admitted, monkeypatch, pending):
    from netconsole.backend import v2_product_local_source, v2_product_runtime_admission

    owner = admitted.owner
    monkeypatch.setattr(v2_product_local_source, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    if pending:
        def stop_pending(*_args):
            raise PermissionError("synthetic profile publication interruption")

        monkeypatch.setattr(v2_product_runtime_admission, "finish_profile", stop_pending)
        with pytest.raises(PermissionError, match="publication interruption"):
            owner.register_local_source(admitted.device, 1)
    else:
        owner.register_local_source(admitted.device, 1)
    receipt = owner.static_receipt
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        response = client.post(f"/api/v2/integer/catalog/devices/{admitted.device}/change-primary-address",
            params={"site_id": "8", "requested_launch_id": owner.launch_id}, headers={"x-netconsole-session": "a" * 32},
            json={"expected_primary_address_id": "1", "expected_primary_address": "192.0.2.1",
                  "replacement_primary_address": "192.0.2.2"})
        assert response.status_code == 409 and "local collector source endpoint" in response.text
    assert owner.static_receipt == receipt


def test_quick_ping_cutover_requires_confirmed_abandonment_of_unclaimed_preparation(admitted):
    from netconsole.repositories.v2_integer_foundation import _FORMAL_QUICK_PING_SCHEMA
    from netconsole.repositories.v2_persistent_quick_ping_admission import _abandon_preparation_under_held_pins

    owner = admitted.owner

    def register_peer(site):
        source = site.register_source("simulated collector")
        generation = site.enroll_source_generation(source)
        site.bind_source_device(SourceDeviceKey(source, generation, 41), admitted.device)
        return source, generation

    with owner.metadata_writer().open(runtime=owner) as session:
        source, generation = session.mutate(register_peer)
    with closing(admitted.site._open("tasks", writable=True)) as db, db:
        db.execute(_FORMAL_QUICK_PING_SCHEMA["tasks"][1])
    request = QuickPingAdmission(8, 41, source, generation, admitted.device, 1, "PRIMARY")
    with owner.hold_site() as (site, _, __):
        preparation = _admit_under_held_pins(site, request, approved_address="192.0.2.1")
        with closing(site._open("tasks")) as db:
            assert db.execute("SELECT operation FROM collection_admissions WHERE task_id=?", (preparation.task_id,)).fetchone() == ("QUICK_PING",)
    with pytest.raises(DeviceEditConflict, match="requires confirmed collection drain"):
        _change(admitted)
    with owner.hold_site() as (site, _, __):
        assert _abandon_preparation_under_held_pins(site, request, preparation)
    assert _change(admitted) != 1
    with owner.hold_site() as (site, _, __), closing(site._open("tasks")) as db:
        assert db.execute("SELECT state FROM tasks WHERE task_id=?", (preparation.task_id,)).fetchone() == ("PREPARATION_ABANDONED",)


def test_machine_transfer_preflight_preserves_history_but_refuses_closed_address(admitted, tmp_path):
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from netconsole.backend.v2_persistent_catalog_child import _machine_resources
    from netconsole.repositories.v2_static_resource_pack import UnsupportedStaticMetadataTransfer, _resource_rows
    from test_v2_machine_transfer import _fact

    owner = admitted.owner

    def register_peer(site):
        source = site.register_source("simulated collector")
        generation = site.enroll_source_generation(source)
        site.bind_source_device(SourceDeviceKey(source, generation, 41), admitted.device)
        return source, generation

    with owner.metadata_writer().open(runtime=owner) as session:
        source, generation = session.mutate(register_peer)
    _change(admitted)
    with pytest.raises(UnsupportedStaticMetadataTransfer, match="management address periods"):
        _resource_rows(_static_state(admitted), site_id=8)
    with pytest.raises(UnsupportedStaticMetadataTransfer, match="management address periods"):
        _machine_resources(admitted.site)
    package = tmp_path / "returned-ports.zip"
    payload = b"synthetic ports"
    member = "raw/71.bin"
    transfer.export_machine_return(package, site_id=8, source_id=source, generation_id=generation,
        base_revision=0, revision=1, resources=[],
        facts=[_fact(71, 41, "SWITCH_PORT_INVENTORY", "192.0.2.1", [], member, payload, 10)], raw={member: payload})
    with pytest.raises(ValueError, match="cannot publish a closed management address period"):
        transfer.import_machine_return(admitted.site, package, source_id=source, generation_id=generation)
    assert not transfer._ledger_path(admitted.site).exists()
    assert not (transfer._ledger_path(admitted.site).parent / "import-pending.json").exists()
    with owner.hold_site() as (site, _, __), closing(site._open("tasks")) as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (0,)
        assert transfer._address_id(site, admitted.device, "PRIMARY", "192.0.2.1") == 1


def test_snapshot_validation_rejects_rebinding_a_successor(admitted):
    _change(admitted)
    body = json.loads(_static_state(admitted))
    body["records"]["management_address_periods"][1]["opened_at_ns"] = "1800000000000000001"
    tampered = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="exact successor"):
        preflight_static_snapshot(tampered, expected_site_id=8)


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_closed_switch_target_keeps_facts_but_drops_current_and_neighbor_mapping(admitted, role):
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

    old_id, old_ip = 1, "192.0.2.1"
    with owner.metadata_writer().open(runtime=owner) as session:
        source, generation, reporter, reporter_address = session.mutate(enroll_reporter)
        if role == "BACKUP":
            old_ip = "192.0.2.10"
            old_id = session.mutate(lambda site: site.register_management_address(target, role, old_ip))

    old_target = {"device_id": target, "address_id": old_id}
    old_request = IntegerTracksideSwitchRequest(8, source, generation, 41, target, old_id, role)
    reporter_query = {"device_id": reporter, "address_id": reporter_address, "limit": 10, "cursor": None}
    neighbors = [{"local_interface": "GigabitEthernet1/0/1", "neighbor_ip": old_ip}]
    target_row = (target, old_id, source, generation, 100, "a" * 64, "[]")
    report_row = (reporter, reporter_address, source, generation, 101, "b" * 64, json.dumps(neighbors))
    port_scope = {**old_target, "source_id": source, "generation_id": generation, "evidence": "c" * 64,
                  "ports": ({"interface_name": "GigabitEthernet1/0/1", "link_status": "UP"},)}
    with owner.hold_site() as (site, _, __):
        with closing(site._open("static")) as db:
            assert _read_current_switch_address(db, old_request) == (old_ip,)
        _publish_verified_switch_lldp(site, target_row)
        _publish_verified_switch_lldp(site, report_row)
        observed = read_switch_lldp_current(site, **reporter_query)
        assert observed["neighbor_associations"] == [
            {"state": "MAPPED", "device_id": target, "address_id": old_id, "role": role},
        ]
        publish_switch_port_snapshot(site, task_id=1, session_id=1, observed_at_ns=102, **port_scope)
        original = read_switch_port_facts(site, task_id=1)

    new_id = _change(admitted, role=role, old_id=old_id, old_ip=old_ip)
    with admitted.admission().hold_site() as (site, _, __):
        with closing(site._open("static")) as db:
            assert _read_current_switch_address(db, old_request) is None
            assert _read_current_switch_address(
                db, IntegerTracksideSwitchRequest(8, source, generation, 41, target, new_id, role),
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
            assert db.execute("SELECT address_id FROM switch_port_current").fetchall() == [(old_id,)]
            assert db.execute("SELECT address_id FROM switch_lldp_current ORDER BY address_id").fetchall() == sorted([
                (old_id,), (reporter_address,),
            ])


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


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_cutover_waits_for_exact_task_and_history_drain_on_the_device(admitted, role):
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
    expected = {} if role == "PRIMARY" else {"role": role, "old_id": backup, "old_ip": "192.0.2.10"}
    pending_address, pending_role = (backup, "BACKUP") if role == "PRIMARY" else (1, "PRIMARY")
    with owner.hold_site() as (site, _, __):
        admit_collection_task(site, session_id=9002, device_id=unrelated, address_id=other_address, role="PRIMARY", **scope)
        pending = admit_collection_task(site, session_id=9001, device_id=device, address_id=pending_address, role=pending_role, **scope)

    before = owner.static_receipt
    with pytest.raises(DeviceEditConflict, match="requires confirmed collection drain"):
        _change(admitted, **expected)
    with owner.hold_site() as (site, _, __):
        transition_collection_task(site, pending, expected="ADMITTED", state="RUNNING")
    with pytest.raises(DeviceEditConflict, match="requires confirmed collection drain"):
        _change(admitted, **expected)
    assert owner.static_receipt == before
    assert not list(admitted.control.glob("management-address-periods-before-*"))

    completion = {"outcome": "CANCELLED", "observed_at_ns": 11}
    with owner.hold_site() as (site, _, __):
        finish_collection_task(site, pending, **completion)
    with closing(admitted.site._open("history", writable=True)) as db, db:
        db.execute("DELETE FROM collection_history_index WHERE task_id=?", (pending.task_id,))
    with pytest.raises(DeviceEditConflict, match="requires confirmed collection drain"):
        _change(admitted, **expected)
    with owner.hold_site() as (site, _, __):
        finish_collection_task(site, pending, **completion)
    new_id = _change(admitted, **expected)
    assert new_id not in {1, backup, other_address}
