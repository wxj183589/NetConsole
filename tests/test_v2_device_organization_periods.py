"""Persistent history location queries retain confirmed device placement over time."""
from contextlib import closing
from datetime import datetime, timezone
import json

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.core.v2_history_index_scope import history_epoch_nanos
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories import v2_persistent_device_organization_periods as periods
from netconsole.repositories.v2_integer_foundation import initialize_integer_site_from_snapshot
from netconsole.repositories.v2_persistent_collector_source import _validate
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from test_v2_runtime_metadata_write import admitted  # noqa: F401,F811


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _timestamp(ns):
    seconds, remainder = divmod(ns, 10**9)
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + f".{remainder:09}Z"


@pytest.mark.parametrize("operation", ["batch", "edit", "parent"])
def test_station_address_scope_uses_the_requested_time_after_device_move(admitted, operation, monkeypatch):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        origin = session.mutate(lambda site: site.register_organization("Origin", "station", admitted.line))
        destination = session.mutate(lambda site: site.register_organization("Destination", "station", admitted.line))
        cabinet = (session.mutate(lambda site: site.register_organization("Cabinet", "other", origin))
                   if operation == "parent" else origin)

    token = "a" * 32
    headers = {"x-netconsole-session": token}
    site_scope = {"site_id": "8"}
    scope = site_scope | {"requested_launch_id": owner.launch_id}
    device_path = "/api/v2/integer/catalog/devices"
    addresses = "/api/v2/integer/history-index/location-addresses"
    origin_scope = {"kind": "STATION", "location_id": str(origin)}
    destination_scope = {"kind": "STATION", "location_id": str(destination)}
    payload = {"name": "Move switch", "kind": "switch", "org_id": str(cabinet),
               "primary_address": "192.0.2.31", "backup_address": None}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=token, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        created = client.post(device_path, params=site_scope, headers=headers, json=payload)
        assert created.status_code == 200, created.text
        device = created.json()["device_id"]
        current_origin = client.get(addresses, params=scope | origin_scope, headers=headers)
        assert current_origin.status_code == 200, current_origin.text
        original_address, = current_origin.json()["items"]
        before_move = _utc_now()
        if operation == "batch":
            moved = client.post(device_path + "/batch-organization", params=scope, headers=headers, json={
                "targets": [payload | {"device_id": str(device)}],
                "destination": {"org_id": str(destination), "name": "Destination", "kind": "station",
                                "parent_org_id": str(admitted.line)},
            })
            assert moved.status_code == 200, moved.text
            assert moved.json()["changed_ids"] == [device]
        elif operation == "edit":
            moved = client.put(f"{device_path}/{device}", params=site_scope, headers=headers, json={
                "name": payload["name"], "kind": payload["kind"], "org_id": str(destination),
            })
            assert moved.status_code == 200, moved.text
        else:
            moved = client.put(f"/api/v2/integer/catalog/organizations/{cabinet}/move", params=scope, headers=headers, json={
                "target_id": destination,
                "expected": {"name": "Cabinet", "kind": "other", "parent_id": origin},
                "expected_target": {"name": "Destination", "kind": "station", "parent_id": admitted.line},
            })
            assert moved.status_code == 200, moved.text

    restarted = ProductRuntimeAdmission(admitted.selection, owner.static_receipt, "b" * 32)
    previous_scope = scope.copy()
    scope["requested_launch_id"] = restarted.launch_id
    after_move = _utc_now()
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token=token, launch_id=restarted.launch_id,
        runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def read(location, at=None):
            params = scope | location
            if at is not None:
                params["at"] = at
            response = client.get(addresses, params=params, headers=headers)
            assert response.status_code == 200, response.text
            items = response.json()["items"]
            if at is not None:
                for item in items:
                    assert int(item.pop("placement_verified_through_ns")) >= history_epoch_nanos(at)
            return items

        assert read(origin_scope) == []
        assert read(destination_scope) == [original_address]
        old, = read(origin_scope, before_move)
        assert {key: old[key] for key in original_address} == original_address
        begin, end = int(old["placement_from_ns"]), int(old["placement_until_ns"])
        assert begin <= history_epoch_nanos(before_move) < end <= history_epoch_nanos(after_move)
        assert read(destination_scope, before_move) == []
        assert read(origin_scope, after_move) == []
        new, = read(destination_scope, after_move)
        assert {key: new[key] for key in original_address} == original_address
        assert (int(new["placement_from_ns"]), new["placement_until_ns"]) == (end, None)
        assert read(origin_scope, _timestamp(end - 1)) == [old]
        assert read(origin_scope, _timestamp(end)) == []
        assert read(destination_scope, _timestamp(end)) == [new]
        assert read(origin_scope, "2000-01-01T00:00:00.000Z") == []
        location_query = client.get("/api/v2/integer/history-index/locations",
                                    params=scope | {"at": before_move}, headers=headers)
        assert location_query.json()["stations"] == [{"org_id": origin, "name": "Origin"}]
        placement = client.get("/api/v2/integer/history-index/location-devices",
                               params=scope | origin_scope | {"at": before_move}, headers=headers)
        assert placement.json()["evidence"] == "RECORDED_STATION_ASSIGNMENT_AT_TIME"
        historical_device, = placement.json()["items"]
        assert int(historical_device.pop("placement_verified_through_ns")) >= history_epoch_nanos(before_move)
        assert historical_device == {
            "device_id": device, "name": payload["name"], "kind": "switch", "org_id": cabinet,
            "retired": False, "placement_from_ns": old["placement_from_ns"],
            "placement_until_ns": old["placement_until_ns"],
        }
        assignment_path = f"{device_path}/{device}/station-assignments"
        assert client.get(assignment_path, params=scope).status_code == 401
        assert client.get(assignment_path, params=previous_scope, headers=headers).status_code == 409
        assert client.get(assignment_path, params=scope | {"site_id": "9"}, headers=headers).status_code == 409
        assert client.get(assignment_path, params=scope | {"before_period_id": "0"}, headers=headers).status_code == 400
        assert client.get(f"{device_path}/9999/station-assignments", params=scope, headers=headers).status_code == 404

        monkeypatch.setattr(periods, "_PAGE_SIZE", 1)
        newest = client.get(assignment_path, params=scope, headers=headers)
        assert newest.status_code == 200, newest.text
        assert newest.headers["cache-control"] == "no-store"
        response = newest.json()
        assert response["device_id"] == device and response["launch_id"] == restarted.launch_id
        current, = response["items"]
        assert current == {
            "period_id": response["next_cursor"], "org_id": cabinet if operation == "parent" else destination,
            "org_name": "Cabinet" if operation == "parent" else "Destination", "station_org_id": destination,
            "station_name": "Destination", "effective_from_ns": str(end), "effective_until_ns": None,
        }
        earlier = client.get(assignment_path, params=scope | {"before_period_id": response["next_cursor"]}, headers=headers)
        assert earlier.status_code == 200, earlier.text
        assert earlier.json()["next_cursor"] is None
        closed, = earlier.json()["items"]
        assert closed == {
            "period_id": closed["period_id"], "org_id": cabinet, "org_name": "Cabinet" if operation == "parent" else "Origin",
            "station_org_id": origin, "station_name": "Origin", "effective_from_ns": str(begin), "effective_until_ns": str(end),
        }
        assert closed["period_id"] < current["period_id"]

    with restarted.hold_site() as (site, _, __):
        snapshot = export_static_catalog(site, site_id=8)
    assert snapshot == admitted.site._export_complete_static_snapshot()
    parsed = preflight_static_snapshot(snapshot, expected_site_id=8)
    assert parsed.schema == 22
    restored_root = admitted.root.parent / "organization-period-restore"
    restored_root.mkdir()
    restored = initialize_integer_site_from_snapshot(restored_root, 8, snapshot)
    with closing(restored._open("static")) as db:
        _validate(db, 8, "static")
    assert restored._export_complete_static_snapshot() == snapshot
    invalid = json.loads(snapshot)
    invalid["records"]["device_organization_periods"][0]["effective_until_ns"] = old["placement_from_ns"]
    with pytest.raises(ValueError, match="positive duration"):
        preflight_static_snapshot(json.dumps(invalid, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(),
                                  expected_site_id=8)


def test_vehicle_scope_and_witnessed_device_placement_survive_cold_restore(admitted, monkeypatch):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        start = session.mutate(lambda site: site.register_organization("Start", "station", admitted.line))
        end = session.mutate(lambda site: site.register_organization("End", "station", admitted.line))
        segment = session.mutate(lambda site: site.register_rail_segment(start, end, "UP"))
        legacy_device = session.mutate(lambda site: site.save_device(
            "Unwitnessed switch", kind="switch", org_id=start, primary_address="192.0.2.40",
        ))

    headers = {"x-netconsole-session": "a" * 32}
    site_scope = {"site_id": "8"}
    scope = site_scope | {"requested_launch_id": owner.launch_id}
    base = "/api/v2/integer/catalog"
    history = "/api/v2/integer/history-index/location-devices"
    vehicle_scope = {"station_ids": [str(start), str(end)], "segment_ids": [str(segment)]}
    station_scope = {"kind": "STATION", "location_id": str(start)}
    device_payload = {"name": "Witnessed switch", "kind": "switch", "org_id": start,
                      "primary_address": "192.0.2.41", "backup_address": None}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        registered = client.post(f"{base}/rail-base-data/vehicles", params=scope, headers=headers,
                                 json={"fleet_code": "Train 1", "home": None, "operating_scope": vehicle_scope})
        assert registered.status_code == 200, registered.text
        vehicle = registered.json()["vehicle_id"]
        with owner.hold_site() as (site, _, __):
            schema_21 = preflight_static_snapshot(export_static_catalog(site, site_id=8), expected_site_id=8)
        assert schema_21.schema == 21
        assert schema_21.records["vehicle_operating_stations"] == tuple(
            {"vehicle_id": vehicle, "station_org_id": station} for station in (start, end)
        )
        assert schema_21.records["vehicle_operating_segments"] == ({"vehicle_id": vehicle, "segment_id": segment},)

        assignment_path = f"{base}/devices/{legacy_device}/station-assignments"
        no_witness = client.get(assignment_path, params=scope, headers=headers)
        assert no_witness.status_code == 200, no_witness.text
        assert no_witness.json()["items"] == []

        created = client.post(f"{base}/devices", params=site_scope, headers=headers, json=device_payload)
        assert created.status_code == 200, created.text
        device = created.json()["device_id"]
        now = _utc_now()
        historical_scope = scope | station_scope | {"at": now}
        ordinary = client.get(history, params=scope | station_scope, headers=headers)
        assert ordinary.status_code == 200, ordinary.text
        assert {row["device_id"] for row in ordinary.json()["items"]} == {legacy_device, device}
        witnessed = client.get(history, params=historical_scope, headers=headers)
        assert witnessed.status_code == 200, witnessed.text
        item, = witnessed.json()["items"]
        assert item["device_id"] == device
        with owner.hold_site() as (site, _, __):
            snapshot = export_static_catalog(site, site_id=8)
        parsed = preflight_static_snapshot(snapshot, expected_site_id=8)
        assert parsed.schema == 22 and parsed.base_schema == schema_21.base_schema
        for table in ("vehicle_operating_stations", "vehicle_operating_segments"):
            assert parsed.records[table] == schema_21.records[table]

        receipt = owner.static_receipt
        monkeypatch.setattr(periods, "time_ns", lambda: int(item["placement_from_ns"]))
        rejected = client.put(f"{base}/devices/{device}", params=site_scope, headers=headers,
                              json={"name": device_payload["name"], "kind": "switch", "org_id": end})
        assert rejected.status_code == 400, rejected.text
        assert "change time" in rejected.json()["detail"]
        assert owner.static_receipt == receipt
        with owner.hold_site() as (site, _, __):
            assert export_static_catalog(site, site_id=8) == snapshot

    admitted.site.directory.rename(admitted.root.parent / "original-test-site")
    restored = initialize_integer_site_from_snapshot(admitted.root, 8, snapshot)
    assert restored._export_complete_static_snapshot() == snapshot
    admitted.guard.touch()
    restarted = admitted.admission()
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token="a" * 32, launch_id=restarted.launch_id,
        runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
    ) as app, TestClient(app) as client:
        historical_scope["requested_launch_id"] = restarted.launch_id
        read = client.get(history, params=historical_scope, headers=headers)
        assert read.status_code == 200, read.text
        retained, = read.json()["items"]
        assert retained["device_id"] == device and retained["placement_from_ns"] == item["placement_from_ns"]


@pytest.mark.parametrize("batch", [False, True])
def test_retirement_closes_station_placement_before_replacement(admitted, batch):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        station = session.mutate(lambda site: site.register_organization("Station", "station", admitted.line))

    headers = {"x-netconsole-session": "a" * 32}
    site_scope = {"site_id": "8"}
    scope = site_scope | {"requested_launch_id": owner.launch_id}
    devices = "/api/v2/integer/catalog/devices"
    history = "/api/v2/integer/history-index/location-addresses"
    placement_scope = scope | {"kind": "STATION", "location_id": str(station)}
    payload = {"name": "Station switch", "kind": "switch", "org_id": str(station),
               "primary_address": "192.0.2.51", "backup_address": None}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        created = client.post(devices, params=site_scope, headers=headers, json=payload)
        assert created.status_code == 200, created.text
        original = created.json()["device_id"]
        original_path = f"{devices}/{original}"
        registered = client.get(original_path, params=site_scope, headers=headers)
        original_address = registered.json()["addresses"]["items"][0]["address_id"]
        before_retire = _utc_now()
        if batch:
            retired = client.post(f"{devices}/batch-retire", params=scope, headers=headers,
                                  json={"targets": [payload | {"device_id": str(original)}]})
        else:
            retired = client.delete(original_path, params=site_scope, headers=headers)
        assert retired.status_code == 200, retired.text
        replacement = client.post(f"{original_path}/replace", params=scope, headers=headers,
                                  json=payload | {"expected_primary_address_id": original_address})
        assert replacement.status_code == 200, replacement.text
        successor = replacement.json()["device_id"]

        def addresses_at(at):
            result = client.get(history, params=placement_scope | {"at": at}, headers=headers)
            assert result.status_code == 200, result.text
            return result.json()["items"]

        prior, = addresses_at(before_retire)
        assert (prior["device_id"], prior["address_id"]) == (original, original_address)
        assert addresses_at(_timestamp(int(prior["placement_until_ns"]))) == []
        active, = addresses_at(_utc_now())
        assert active["device_id"] == successor and active["address_id"] != original_address
        old_archive = client.get(f"{original_path}/station-assignments", params=scope, headers=headers)
        new_archive = client.get(f"{devices}/{successor}/station-assignments", params=scope, headers=headers)
        assert old_archive.status_code == new_archive.status_code == 200
        old_assignment, = old_archive.json()["items"]
        new_assignment, = new_archive.json()["items"]
        assert old_archive.json()["device_id"] == original and new_archive.json()["device_id"] == successor
        assert old_assignment["effective_until_ns"] == prior["placement_until_ns"]
        assert new_assignment["effective_until_ns"] is None
        assert new_assignment["period_id"] != old_assignment["period_id"]
