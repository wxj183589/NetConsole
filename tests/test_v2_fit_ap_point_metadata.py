from contextlib import closing
from functools import partial
import json

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_static_catalog_upgrade import compare_static_upgrade
from netconsole.application.rail_transit.v2_static_catalog_import import _snapshot_preview
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.core.v2_fit_ap_point_metadata import validate_fit_ap_point_fields
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_collector_source import _validate
from netconsole.repositories.v2_persistent_fit_ap_point_metadata import read_fit_ap_point_metadata
from netconsole.repositories.v2_persistent_management_address import change_switch_primary_address
from netconsole.repositories.v2_persistent_rail_placement import add_rail_placement, register_rail_placement_segment
from netconsole.repositories.v2_static_catalog_export import export_static_catalog
from netconsole.repositories.v2_static_resource_pack import UnsupportedStaticMetadataTransfer, _resource_rows
from test_v2_runtime_metadata_write import admitted  # noqa: F401,F811


@pytest.mark.parametrize(("given", "canonical"), [
    ("zdk 0012 + 034.5678900", "ZDK12+034.56789"),
    ("12034.5678900", "K12+034.56789"),
    ("YDK1+1000.010", "YDK2+000.01"),
    ("CDK0+0", "CDK0+000"),
    ("RDK1+001.000000000000001", "RDK1+001.000000000000001"),
    ("0", "K0+000"),
])
def test_point_mileage_round_trip_preserves_explicit_prefix_and_precision(given, canonical):
    assert validate_fit_ap_point_fields({"mileage": given}) == {"mileage": canonical}
    assert validate_fit_ap_point_fields({"mileage": canonical}) == {"mileage": canonical}


def test_point_patch_distinguishes_omission_from_explicit_clear():
    assert validate_fit_ap_point_fields({"mileage": None}) == {"mileage": None}
    assert validate_fit_ap_point_fields({"location_note": None}) == {"location_note": None}
    assert validate_fit_ap_point_fields({"direction": None}) == {"direction": None}
    assert validate_fit_ap_point_fields({"location_note": " 联络通道\n检修门侧 "}) == {
        "location_note": "联络通道\n检修门侧",
    }


@pytest.mark.parametrize("fields", [
    {}, {"direction": "up"}, {"direction": "UP "}, {"direction": "ZDK"}, {"direction": 1},
    {"mileage": 12}, {"mileage": "-1"},
    {"mileage": "QK1+010"}, {"mileage": "1e3"}, {"mileage": "１２"},
    {"mileage": "K1+"}, {"mileage": " "}, {"mileage": "9" * 65},
    {"location_note": " \n "}, {"location_note": "a\0b"}, {"location_note": "\ud800"},
    {"location_note": "x" * 2001},
])
def test_invalid_point_patch_cannot_clear_or_write(fields):
    with pytest.raises(ValueError):
        validate_fit_ap_point_fields(fields)


def test_native_point_metadata_exact_patch_and_cold_snapshot(admitted, monkeypatch, tmp_path):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        ac = session.mutate(lambda site: site.save_device("AC1", kind="ac", primary_address="192.0.2.21"))
        other_ac = session.mutate(lambda site: site.save_device("AC2", kind="ac", primary_address="192.0.2.22"))
        ap = session.mutate(lambda site: site.save_device("AP1", kind="fit_ap"))
        session.mutate(lambda site: site.enroll_fit_ap(ap, ac))
    base = admitted.site._export_complete_static_snapshot()
    baseline = owner.static_receipt
    headers = {"x-netconsole-session": "a" * 32}
    query = {"site_id": "8", "requested_launch_id": owner.launch_id, "ac_id": str(ac)}
    path = f"/api/v2/integer/catalog/devices/{ap}/fit-ap-point-metadata"

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def patch(fields, revision=None, period="0", *, params=query):
            return client.patch(path, params=params, headers=headers, json={
                "expected_updated_at_ns": revision, "expected_assignment_period": period, "fields": fields,
            })

        assert client.get(path, params=query).status_code == 401
        initial = client.get(path, params=query, headers=headers)
        assert initial.status_code == 200, initial.text
        assert initial.headers["cache-control"] == "no-store"
        assert initial.json() == {
            "model": "netconsole-v2-integer", "schema_version": 1,
            "site_id": 8, "launch_id": owner.launch_id, "fit_ap_id": ap, "ac_id": ac,
            "assignment_period": "0", "updated_at_ns": None, "mileage": None, "location_note": None, "editable": True,
            "direction": None, "station_override": None, "effective_station": None,
        }
        assert patch({"mileage": None}).json() == initial.json()
        assert patch({"location_note": "test"}, params=query | {"ac_id": str(other_ac)}).status_code == 409
        assert patch({"location_note": "test"}, params=query | {"requested_launch_id": "b" * 32}).status_code == 409
        assert patch({"location_note": "test"}, params=query | {"site_id": "9"}).status_code == 409
        assert patch({"location_note": "test"}, period="1").status_code == 409
        assert patch({"mileage": "unconfirmed"}).status_code == 422
        assert owner.static_receipt == baseline

        fields = {"mileage": "zdk 2+321.010", "location_note": " 联络通道 "}
        with monkeypatch.context() as cap:
            cap.setattr(foundation, "_STATIC_EXPORT_BYTES", len(base))
            rejected = patch(fields)
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["detail"]["code"] == "STATIC_SNAPSHOT_CAPACITY_EXCEEDED"
            assert owner.static_receipt == baseline and admitted.site._export_complete_static_snapshot() == base
        saved = patch(fields)
        assert saved.status_code == 200, saved.text
        observed = saved.json()
        stamp = observed["updated_at_ns"]
        assert observed["mileage"] == "ZDK2+321.01" and observed["location_note"] == "联络通道"
        assert int(stamp) > 0
        unchanged = owner.static_receipt
        assert patch(fields, stamp).json() == observed
        assert patch({"location_note": "stale"}).status_code == 409
        assert owner.static_receipt == unchanged

        partial = patch({"location_note": None}, stamp).json()
        assert partial["location_note"] is None and partial["mileage"] == observed["mileage"]
        cleared = patch({"mileage": None}, partial["updated_at_ns"]).json()
        assert cleared["mileage"] is None and cleared["location_note"] is None
        assert int(cleared["updated_at_ns"]) > int(stamp)
        assert patch({"location_note": "stale"}).status_code == 409
        last = patch({"location_note": "检修门侧"}, cleared["updated_at_ns"]).json()

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __):
        with closing(site._open("static")) as db:
            _validate(db, site.site_id, "static")
        snapshot = export_static_catalog(site, site_id=site.site_id)
        assert json.loads(snapshot)["schema"] == 18
        assert snapshot == admitted.site._export_complete_static_snapshot()
        assert read_fit_ap_point_metadata(site, ap, ac).location_note == "检修门侧"
    parsed = preflight_static_snapshot(snapshot, expected_site_id=8)
    assert parsed.records["fit_ap_point_metadata"] == ({
        "fit_ap_id": ap, "mileage": None, "location_note": "检修门侧", "updated_at_ns": int(last["updated_at_ns"]),
    },)
    with pytest.raises(UnsupportedStaticMetadataTransfer, match="point metadata"):
        _resource_rows(snapshot, site_id=8)
    with pytest.raises(ValueError, match="point metadata"):
        compare_static_upgrade(base, snapshot, site_id=8, allow_existing=True)
    restored_root = tmp_path / "restored"
    restored_root.mkdir()
    restored = foundation.initialize_integer_site_from_snapshot(restored_root, 8, snapshot)
    assert restored._export_complete_static_snapshot() == snapshot
    assert read_fit_ap_point_metadata(restored, ap, ac).location_note == last["location_note"]

    wrong_kind = json.loads(snapshot)
    wrong_kind["records"]["fit_ap_point_metadata"][0]["fit_ap_id"] = ac
    with pytest.raises(ValueError, match="existing V2 FIT-AP"):
        canonical = json.dumps(wrong_kind, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        preflight_static_snapshot(canonical, expected_site_id=8)

    combined = json.loads(snapshot)
    records = combined["records"]
    addresses = records["management_addresses"]
    prior = addresses[0]
    successor = addresses[-1]["address_id"] + 1
    addresses.append({**prior, "address_id": successor, "address": "192.0.2.198"})
    records["management_address_periods"] = [
        {"address_id": prior["address_id"], "opened_at_ns": None, "closed_at_ns": 1, "successor_address_id": successor},
        {"address_id": successor, "opened_at_ns": 1, "closed_at_ns": None, "successor_address_id": None},
    ]
    first_station = records["organizations"][-1]["org_id"] + 1
    records["organizations"] += [
        {"org_id": first_station + offset, "parent_org_id": admitted.line, "kind": "station", "name": name}
        for offset, name in enumerate(("A", "B"))
    ]
    records["rail_segments"] = [{"segment_id": 1, "from_org_id": first_station, "to_org_id": first_station + 1, "direction": "UP"}]
    records["fit_ap_segments"] = [{"fit_ap_id": ap, "segment_id": 1}]
    records["fit_ap_segment_assignment_periods"] = [
        {"period_id": 1, "fit_ap_id": ap, "segment_id": 1, "effective_from": "2026-01-01T00:00:00.000Z", "effective_until": None},
    ]
    canonical = json.dumps(combined, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    preview = _snapshot_preview(canonical, preflight_static_snapshot(canonical, expected_site_id=8), "v2-Static.json")
    assert (preview.snapshot_schema, preview.fit_ap_segment_assignment_periods,
            preview.management_address_periods, preview.fit_ap_point_metadata) == (18, 1, 2, 1)
    combined_root = tmp_path / "combined"
    combined_root.mkdir()
    combined_site = foundation.initialize_integer_site_from_snapshot(combined_root, 8, canonical)
    assert combined_site._export_complete_static_snapshot() == canonical

    del records["fit_ap_point_metadata"]
    combined["schema"] = 17
    canonical = json.dumps(combined, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    preview = _snapshot_preview(canonical, preflight_static_snapshot(canonical, expected_site_id=8), "v2-Static.json")
    assert (preview.snapshot_schema, preview.fit_ap_segment_assignment_periods,
            preview.management_address_periods, preview.fit_ap_point_metadata) == (17, 1, 2, None)
    schema17_root = tmp_path / "schema17"
    schema17_root.mkdir()
    restored17 = foundation.initialize_integer_site_from_snapshot(schema17_root, 8, canonical)
    assert restored17._export_complete_static_snapshot() == canonical
    assert read_fit_ap_point_metadata(restored17, ap, ac).station_override is None


@pytest.mark.parametrize("existing_point", [True, False])
def test_native_current_station_override_does_not_change_organization_or_history(admitted, monkeypatch, tmp_path, existing_point):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        station = writer.mutate(lambda site: site.register_organization("登记车站", "station", admitted.line))
        override = writer.mutate(lambda site: site.register_organization("覆盖车站", "station", admitted.line))
        retired = writer.mutate(lambda site: site.register_organization("已停用车站", "station", admitted.line))
        writer.mutate(lambda site: site.retire_unused_organization(retired, expected_name="已停用车站",
                      expected_kind="station", expected_parent_id=admitted.line), organization_retirement=True)
        ac = writer.mutate(lambda site: site.save_device("AC1", kind="ac", primary_address="192.0.2.41"))
        ap = writer.mutate(lambda site: site.save_device("AP1", kind="fit_ap", org_id=station))
        writer.mutate(lambda site: site.enroll_fit_ap(ap, ac))
    headers = {"x-netconsole-session": "a" * 32}
    params = {"site_id": "8", "requested_launch_id": owner.launch_id, "ac_id": str(ac)}
    path = f"/api/v2/integer/catalog/devices/{ap}/fit-ap-point-metadata"
    fallback = {"org_id": station, "name": "登记车站"}
    chosen = {"org_id": override, "name": "覆盖车站"}

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def patch(fields, revision=None):
            return client.patch(path, params=params, headers=headers, json={
                "expected_updated_at_ns": revision, "expected_assignment_period": "0", "fields": fields,
            })

        initial = client.get(path, params=params, headers=headers).json()
        assert initial["station_override"] is None and initial["effective_station"] == fallback
        assert patch({"station_org_id": None}).json() == initial
        if existing_point:
            first = patch({"mileage": "1234", "location_note": "设备箱"})
            assert first.status_code == 200, first.text
            initial = first.json()
        revision = initial["updated_at_ns"]
        previous = admitted.site._export_complete_static_snapshot()
        previous_receipt = owner.static_receipt
        if existing_point:
            assert json.loads(previous)["schema"] == 18
        for invalid in (str(admitted.line), str(retired), "9999999"):
            assert patch({"station_org_id": invalid}, revision).status_code == 409
        assert patch({"station_org_id": override}, revision).status_code == 422
        fields = {"station_org_id": str(override)}
        with monkeypatch.context() as cap:
            cap.setattr(foundation, "_STATIC_EXPORT_BYTES", len(previous))
            refused = patch(fields, revision)
            assert refused.status_code == 409 and refused.json()["detail"]["code"] == "STATIC_SNAPSHOT_CAPACITY_EXCEEDED"
        assert admitted.site._export_complete_static_snapshot() == previous and owner.static_receipt == previous_receipt
        written = patch(fields, revision)
        assert written.status_code == 200, written.text
        saved = written.json()
        assert saved["station_override"] == saved["effective_station"] == chosen
        assert saved["mileage"] == initial["mileage"] and saved["location_note"] == initial["location_note"]
        assert client.get(path, params=params, headers=headers).json() == saved
        assert patch(fields, saved["updated_at_ns"]).json() == saved
        assert patch({"station_org_id": None}, revision).status_code == 409

        with owner.metadata_writer().open(runtime=owner) as writer:
            with pytest.raises(ValueError, match="referenced by a FIT-AP station override"):
                writer.mutate(lambda site: site.retire_unused_organization(override, expected_name="覆盖车站",
                              expected_kind="station", expected_parent_id=admitted.line), organization_retirement=True)
        current_snapshot = admitted.site._export_complete_static_snapshot()
        removed = patch({"station_org_id": None}, saved["updated_at_ns"])
        assert removed.status_code == 200, removed.text
        cleared = removed.json()
        assert cleared["station_override"] is None and cleared["effective_station"] == fallback
        assert int(cleared["updated_at_ns"]) > int(saved["updated_at_ns"])
        assert cleared["mileage"] == saved["mileage"] and cleared["location_note"] == saved["location_note"]
        assert client.get(path, params=params, headers=headers).json() == cleared

    assert len(list(admitted.control.glob("fit-ap-station-override-before-*.sqlite3"))) == 1
    parsed = preflight_static_snapshot(current_snapshot, expected_site_id=8)
    assert parsed.schema == 19
    assert _snapshot_preview(current_snapshot, parsed, "Static.json").fit_ap_station_overrides == 1
    point, = parsed.records["fit_ap_point_metadata"]
    assert point["station_org_id"] == override
    for rejected_station in (admitted.line, retired):
        invalid_snapshot = json.loads(current_snapshot)
        invalid_snapshot["records"]["fit_ap_point_metadata"][0]["station_org_id"] = rejected_station
        data = json.dumps(invalid_snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        with pytest.raises(ValueError, match="active registered station"):
            preflight_static_snapshot(data, expected_site_id=8)
    assert next(row["org_id"] for row in parsed.records["devices"] if row["device_id"] == ap) == station
    assert parsed.records["fit_ap_segments"] == ()
    target = tmp_path / "restored-override"
    target.mkdir()
    restored = foundation.initialize_integer_site_from_snapshot(target, 8, current_snapshot)
    assert restored._export_complete_static_snapshot() == current_snapshot
    assert read_fit_ap_point_metadata(restored, ap, ac).station_override == (override, "覆盖车站")

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __):
        with closing(site._open("static")) as db:
            _validate(db, site.site_id, "static")
        restored_clear = read_fit_ap_point_metadata(site, ap, ac)
        snapshot = export_static_catalog(site, site_id=site.site_id)
        assert restored_clear.station_override is None and restored_clear.registered_station == (station, "登记车站")
        assert snapshot == admitted.site._export_complete_static_snapshot()
    clear = preflight_static_snapshot(snapshot, expected_site_id=8)
    assert clear.schema == 19
    assert _snapshot_preview(snapshot, clear, "Static.json").fit_ap_station_overrides == 0


@pytest.mark.parametrize("previous_schema", [17, 18, 19])
def test_native_point_direction_is_independent_of_mileage_station_and_segments(admitted, tmp_path, previous_schema):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        start = writer.mutate(lambda site: site.register_organization("A", "station", admitted.line))
        end = writer.mutate(lambda site: site.register_organization("B", "station", admitted.line))
        segment = writer.mutate(partial(register_rail_placement_segment, from_org_id=start, to_org_id=end, direction="UP"))
        ac = writer.mutate(lambda site: site.save_device("AC1", kind="ac", primary_address="192.0.2.21"))
        ap = writer.mutate(lambda site: site.save_device("AP1", kind="fit_ap", org_id=start))
        sibling = writer.mutate(lambda site: site.save_device("AP2", kind="fit_ap", org_id=start))
        for device_id in (ap, sibling):
            writer.mutate(partial(type(admitted.site).enroll_fit_ap, fit_ap_id=device_id, ac_id=ac))
            writer.mutate(partial(add_rail_placement, device_id=device_id, segment_id=segment), fit_ap_segment_periods=True)
        writer.mutate(partial(change_switch_primary_address, device_id=admitted.device, expected_address_id=1,
                              expected_address="192.0.2.1", replacement_address="192.0.2.2"), management_address_periods=True)
    params = {"site_id": "8", "requested_launch_id": owner.launch_id, "ac_id": str(ac)}
    headers = {"x-netconsole-session": "a" * 32}
    path = f"/api/v2/integer/catalog/devices/{ap}/fit-ap-point-metadata"
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        def patch(fields, before):
            return client.patch(path, params=params, headers=headers, json={
                "expected_updated_at_ns": before["updated_at_ns"],
                "expected_assignment_period": before["assignment_period"], "fields": fields,
            })

        before = client.get(path, params=params, headers=headers).json()
        assert before["direction"] is None
        if previous_schema >= 18:
            response = patch({"mileage": "YDK1+002", "location_note": "设备箱"}, before)
            assert response.status_code == 200, response.text
            before = response.json()
        if previous_schema == 19:
            response = patch({"station_org_id": str(end)}, before)
            assert response.status_code == 200, response.text
            before = response.json()
        prior = preflight_static_snapshot(admitted.site._export_complete_static_snapshot(), expected_site_id=8)
        assert prior.schema == previous_schema
        receipt = owner.static_receipt
        assert patch({"direction": None}, before).json() == before
        assert patch({"direction": "YDK"}, before).status_code == 422
        assert owner.static_receipt == receipt
        response = patch({"direction": "DOWN"}, before)
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved["direction"] == "DOWN"
        assert {key: saved[key] for key in ("mileage", "location_note", "station_override", "effective_station")} == {
            key: before[key] for key in ("mileage", "location_note", "station_override", "effective_station")
        }
        assert patch({"direction": "UP"}, before).status_code == 409
        assert patch({"direction": "DOWN"}, saved).json() == saved
        snapshot = admitted.site._export_complete_static_snapshot()
        response = patch({"direction": None}, saved)
        assert response.status_code == 200, response.text
        assert response.json()["direction"] is None
        assert response.json()["mileage"] == saved["mileage"]
        assert response.json()["station_override"] == saved["station_override"]

    assert len(list(admitted.control.glob("fit-ap-point-direction-before-*.sqlite3"))) == 1
    parsed = preflight_static_snapshot(snapshot, expected_site_id=8)
    assert parsed.schema == 20
    assert {key: value for key, value in parsed.records.items() if key != "fit_ap_point_metadata"} == {
        key: value for key, value in prior.records.items() if key != "fit_ap_point_metadata"
    }
    preview = _snapshot_preview(snapshot, parsed, "Static.json")
    assert preview.fit_ap_point_directions == 1
    assert preview.fit_ap_station_overrides == int(previous_schema == 19)
    target = tmp_path / "restored-direction"
    target.mkdir()
    restored = foundation.initialize_integer_site_from_snapshot(target, 8, snapshot)
    assert restored._export_complete_static_snapshot() == snapshot
    assert read_fit_ap_point_metadata(restored, ap, ac).direction == "DOWN"
    assert read_fit_ap_point_metadata(restored, sibling, ac).direction is None
    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __):
        with closing(site._open("static")) as db:
            _validate(db, site.site_id, "static")
        assert read_fit_ap_point_metadata(site, ap, ac).direction is None
        cleared = export_static_catalog(site, site_id=site.site_id)
    assert _snapshot_preview(cleared, preflight_static_snapshot(cleared, expected_site_id=8), "Static.json").fit_ap_point_directions == 0
