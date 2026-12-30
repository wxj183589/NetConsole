"""Controller history through the native Catalog writer, cold read, and Static restore."""

from hashlib import sha256
import json

from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit.v2_static_catalog_import import _snapshot_preview
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_persistent_catalog_child import _machine_resources
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, initialize_integer_site_from_snapshot
from netconsole.repositories import v2_persistent_fit_ap_controller_history as history
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from netconsole.repositories.v2_static_resource_pack import UnsupportedStaticMetadataTransfer, _resource_rows
from test_v2_runtime_metadata_write import _capture_native_fit_ap, _configure_native_fit_ap_fixture, admitted  # noqa: F401


@pytest.mark.parametrize("register_first", [False, True])
def test_catalog_witnesses_exact_controller_assignment_and_keeps_it_after_restart(admitted, monkeypatch, register_first):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        ap = writer.mutate(lambda site: site.register_device("AP", kind="fit_ap", org_id=admitted.line))
        address = writer.mutate(lambda site: site.register_management_address(ap, "PRIMARY", "192.0.2.24"))
        old_ac = writer.mutate(lambda site: site.save_device(
            "Old AC", kind="ac", org_id=admitted.line, primary_address="192.0.2.20",
        ))
        new_ac = writer.mutate(lambda site: site.save_device(
            "New AC", kind="ac", org_id=admitted.line, primary_address="192.0.2.21",
        ))
        if not register_first:
            writer.mutate(lambda site: site.enroll_fit_ap(ap, old_ac))
        else:
            station = writer.mutate(lambda site: site.register_organization("Station A", "station", admitted.line))
            end = writer.mutate(lambda site: site.register_organization("Station B", "station", admitted.line))
            segment = writer.mutate(lambda site: site.register_rail_segment(station, end, "UP"))

    token = "a" * 32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    device_path = f"/api/v2/integer/catalog/devices/{ap}"
    association_path = device_path + "/fit-ap-controller"
    history_path = association_path + "-history"
    old = {"ap_name": "AP", "ap_org_id": str(admitted.line), "ac_id": str(old_ac), "ac_name": "Old AC",
           "ac_org_id": str(admitted.line), "ac_primary_address": "192.0.2.20", "ac_backup_address": None}
    new = old | {"ac_id": str(new_ac), "ac_name": "New AC", "ac_primary_address": "192.0.2.21",
                 "expected_ac_id": str(old_ac), "expected_assignment_period": "0"}
    coordinator = _configure_native_fit_ap_fixture(monkeypatch)(owner)
    owner.register_local_source(ap, address)
    optical_scope = scope | {"fit_ap_id": str(ap), "address_id": str(address)}
    with owner.hold_site() as (site, _, __):
        baseline = export_static_catalog(site, site_id=8)
        assert _resource_rows(baseline, site_id=8)[("fit_ap", ap)]["ac_id"] == (None if register_first else old_ac)

    times = iter((101, 101, 102) if register_first else (102,))
    monkeypatch.setattr(history, "time_ns", lambda: next(times))
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=token, launch_id=owner.launch_id, runtime_admission=owner,
        live_static_enrollment=owner.live_static_enrollment, runtime_finite_owners={"FIT_AP_OPTICAL": coordinator},
    ) as app, TestClient(app) as client:
        empty = client.get(history_path, params=scope, headers=headers)
        assert empty.status_code == 200 and empty.json()["items"] == [], empty.text
        static_file = admitted.site.directory / "static.sqlite3"
        if register_first:
            catalog_path = "/api/v2/integer/catalog"
            vehicle = client.post(catalog_path + "/rail-base-data/vehicles", params=scope, headers=headers,
                                  json={"fleet_code": "Train 1", "home": None, "operating_scope": {
                                      "station_ids": [str(station), str(end)], "segment_ids": [str(segment)],
                                  }})
            assert vehicle.status_code == 200, vehicle.text
            switch = client.post(catalog_path + "/devices", params={"site_id": "8"}, headers=headers,
                                 json={"name": "Station switch", "kind": "switch", "org_id": station,
                                       "primary_address": "192.0.2.40", "backup_address": None})
            assert switch.status_code == 200, switch.text
            with owner.hold_site() as (site, _, __):
                previous_snapshot = preflight_static_snapshot(export_static_catalog(site, site_id=8), expected_site_id=8)
            assert previous_snapshot.schema == 22
            raw_before = static_file.read_bytes()
            registration = client.post(association_path, params=scope, headers=headers, json=old)
            assert registration.status_code == 200, registration.text
            before_rejected_change = owner.static_receipt
            rejected = client.put(association_path, params=scope, headers=headers, json=new)
            assert rejected.status_code == 400 and "last recorded assignment" in rejected.json()["detail"], rejected.text
            assert owner.static_receipt == before_rejected_change
        old_task = _capture_native_fit_ap(client, coordinator, optical_scope, headers, "c" * 32, old_ac)
        with owner.hold_site() as (site, _, __):
            old_evidence = read_collection_raw_evidence(site, old_task)
        if not register_first:
            raw_before = static_file.read_bytes()
        reassigned = client.put(association_path, params=scope, headers=headers, json=new)
        assert reassigned.status_code == 200 and reassigned.json()["ac_id"] == new_ac, reassigned.text
        assert client.put(association_path, params=scope, headers=headers, json=new).status_code == 409
        new_task = _capture_native_fit_ap(client, coordinator, optical_scope, headers, "d" * 32, new_ac)

        read = client.get(history_path, params=scope, headers=headers)
        assert read.status_code == 200, read.text
        change = {"assignment_period": "1", "previous_ac_id": old_ac, "previous_ac_name": "Old AC",
                  "ac_id": new_ac, "ac_name": "New AC", "effective_from_ns": "102", "effective_until_ns": None}
        initial = {"assignment_period": "0", "previous_ac_id": None, "previous_ac_name": None,
                   "ac_id": old_ac, "ac_name": "Old AC", "effective_from_ns": "101", "effective_until_ns": "102"}
        assert read.json()["items"] == ([change, initial] if register_first else [change])
        older = client.get(history_path, params=scope | {"before_assignment_period": "1"}, headers=headers)
        assert older.status_code == 200 and older.json()["items"] == ([initial] if register_first else []), older.text
        assert client.get(history_path, params=scope).status_code == 401
        assert client.get(history_path, params=scope | {"site_id": "9"}, headers=headers).status_code == 409
        assert client.get(history_path, params=scope | {"requested_launch_id": "c" * 32}, headers=headers).status_code == 409
        retired = client.delete(device_path, params={"site_id": "8"}, headers=headers)
        assert retired.status_code == 200, retired.text

    saved, = admitted.control.glob("fit-ap-controller-history-before-8-*.sqlite3")
    assert saved.read_bytes() == raw_before
    restarted = ProductRuntimeAdmission(admitted.selection, owner.static_receipt, "b" * 32)
    assert restarted.static_receipt == owner.static_receipt
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token=token, launch_id=restarted.launch_id, runtime_admission=restarted,
        live_static_enrollment=restarted.live_static_enrollment,
    ) as app, TestClient(app) as client:
        read_after_restart = client.get(history_path, params=scope | {"requested_launch_id": restarted.launch_id}, headers=headers)
        assert read_after_restart.status_code == 200 and read_after_restart.json()["items"] == read.json()["items"]
    with restarted.hold_site() as (site, _, __):
        assert read_collection_raw_evidence(site, old_task) == old_evidence
        first, _, first_receipt = old_evidence
        second, _, second_receipt = read_collection_raw_evidence(site, new_task)
        assert first.task_id != second.task_id and first.session_id != second.session_id
        assert first.device_id == second.device_id == ap and first.address_id == second.address_id == address
        first_raw = json.loads(first_receipt)
        second_raw = json.loads(second_receipt)
        assert first_raw["capture"]["target"]["ac_id"] == old_ac and first_raw["schema"] == 1
        assert second_raw["capture"]["target"]["ac_id"] == new_ac and second_raw["assignment_period"] == 1
        snapshot = export_static_catalog(site, site_id=8)
        assert sha256(snapshot).hexdigest() == restarted.static_receipt.static_snapshot_sha256
        assert snapshot == PersistentIntegerSite(admitted.root, 8)._export_complete_static_snapshot()
        with pytest.raises(UnsupportedStaticMetadataTransfer, match="use full Static snapshot"):
            _machine_resources(site)
    with pytest.raises(UnsupportedStaticMetadataTransfer, match="FIT-AP controller history"):
        _resource_rows(snapshot, site_id=8)

    parsed = preflight_static_snapshot(snapshot, expected_site_id=8)
    assert parsed.schema == 23 and parsed.base_schema == 14
    preview = _snapshot_preview(snapshot, parsed, "Static.json")
    assert preview.fit_ap_controller_transitions == (2 if register_first else 1)
    if register_first:
        for table in ("vehicle_operating_stations", "vehicle_operating_segments", "device_organization_periods"):
            assert parsed.records[table] == previous_snapshot.records[table]
        assert (preview.vehicle_operating_stations, preview.vehicle_operating_segments, preview.device_organization_periods) == (2, 1, 1)
    forged = json.loads(snapshot)
    forged["records"]["fit_ap_controller_transitions"][-1]["ac_id"] = admitted.device
    invalid = json.dumps(forged, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="incompatible device identities"):
        preflight_static_snapshot(invalid, expected_site_id=8)
    restore_root = admitted.site.directory.parent.parent / "restored-fit-ap-history"
    restore_root.mkdir()
    restored = initialize_integer_site_from_snapshot(restore_root, 8, snapshot)
    assert restored._export_complete_static_snapshot() == snapshot
    items, cursor, unwitnessed = history.read_fit_ap_controller_history(restored, ap)
    assert cursor is unwitnessed is None
    assert items[0].previous_ac_id == old_ac and items[0].ac_id == new_ac
    assert any(row["device_id"] == ap and row["retired"] for row in parsed.records["devices"])
