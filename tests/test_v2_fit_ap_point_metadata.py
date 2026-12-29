from contextlib import closing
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
    assert validate_fit_ap_point_fields({"location_note": " 联络通道\n检修门侧 "}) == {
        "location_note": "联络通道\n检修门侧",
    }


@pytest.mark.parametrize("fields", [
    {}, {"direction": "up"}, {"mileage": 12}, {"mileage": "-1"},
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
