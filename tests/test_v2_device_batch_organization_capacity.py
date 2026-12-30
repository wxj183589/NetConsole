import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.repositories import v2_integer_foundation as foundation

pytest_plugins = ("test_v2_runtime_metadata_write",)


@pytest.mark.parametrize("under_station", [False, True], ids=["no-station", "same-station"])
def test_batch_organization_snapshot_capacity_rolls_back_before_publication(admitted, monkeypatch, under_station):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        parent = admitted.line
        if under_station:
            parent = writer.mutate(lambda site: site.register_organization("Station", "station", admitted.line))
        origin = writer.mutate(lambda site: site.register_organization("Origin", "other", parent))
        for index in range(8):
            writer.mutate(lambda site: site.register_organization(f"Filler {index}", "other", parent))
        destination = writer.mutate(lambda site: site.register_organization("Destination", "other", parent))
    assert len(str(destination)) > len(str(origin))

    token = "a" * 32
    headers = {"x-netconsole-session": token}
    site_scope = {"site_id": "8"}
    scope = site_scope | {"requested_launch_id": owner.launch_id}
    devices_path = "/api/v2/integer/catalog/devices"
    batch_path = f"{devices_path}/batch-organization"
    targets = []
    before_addresses = {}
    before_assignments = {}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=token, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        for name, primary, backup in (("First switch", "192.0.2.31", "192.0.2.32"),
                                      ("Second switch", "192.0.2.41", None)):
            values = {"name": name, "kind": "switch", "org_id": str(origin),
                      "primary_address": primary, "backup_address": backup}
            created = client.post(devices_path, params=site_scope, headers=headers, json=values)
            assert created.status_code == 200, created.text
            device_id = created.json()["device_id"]
            targets.append(values | {"device_id": str(device_id)})
            detail = client.get(f"{devices_path}/{device_id}", params=site_scope, headers=headers)
            assert detail.status_code == 200, detail.text
            before_addresses[device_id] = detail.json()["addresses"]
            assignments = client.get(f"{devices_path}/{device_id}/station-assignments", params=scope, headers=headers)
            assert assignments.status_code == 200, assignments.text
            before_assignments[device_id] = assignments.json()["items"]

        baseline = admitted.site._export_complete_static_snapshot()
        before_receipt = owner.static_receipt
        paths = (*admitted.site.directory.glob("*.sqlite3"), admitted.marker, admitted.receipt_path)
        before = {path: path.read_bytes() for path in paths}
        assert len(before) == 6
        payload = {"targets": targets, "destination": {
            "org_id": str(destination), "name": "Destination", "kind": "other", "parent_org_id": str(parent),
        }}
        with monkeypatch.context() as limits:
            limits.setattr(foundation, "_STATIC_EXPORT_BYTES", len(baseline))
            rejected = client.post(batch_path, params=scope, headers=headers, json=payload)
            assert rejected.status_code == 409, rejected.text
            assert [path.name for path, raw in before.items() if path.read_bytes() != raw] == [], rejected.text
            assert rejected.json()["detail"]["code"] == "STATIC_SNAPSHOT_CAPACITY_EXCEEDED", rejected.text
            assert rejected.headers["cache-control"] == "no-store"
            assert owner.static_receipt == admitted.admission().static_receipt == before_receipt
            assert admitted.site._export_complete_static_snapshot() == baseline

        accepted = client.post(batch_path, params=scope, headers=headers, json=payload)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["changed_ids"] == list(before_addresses)

    assert all(path.read_bytes() == raw for path, raw in before.items() if path.name in {
        "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3",
    })
    cold = ProductRuntimeAdmission(admitted.selection, admitted.admission().static_receipt, "b" * 32)
    assert cold.static_receipt.static_snapshot_sha256 != before_receipt.static_snapshot_sha256
    with catalog.open_v2_persistent_catalog(
        cold.enrollment, session_token=token, launch_id=cold.launch_id,
        runtime_admission=cold, live_static_enrollment=cold.live_static_enrollment,
    ) as app, TestClient(app) as client:
        for device_id, addresses in before_addresses.items():
            detail = client.get(f"{devices_path}/{device_id}", params=site_scope | {"inventory": True}, headers=headers)
            assert detail.status_code == 200, detail.text
            device = detail.json()["device"]
            assert (device["device_id"], device["org_id"]) == (device_id, destination)
            assert detail.json()["addresses"] == addresses

            for address in addresses["items"]:
                selected = client.get("/api/v2/integer/quick-ping/target", headers=headers, params=site_scope | {
                    "launch_id": cold.launch_id, "device_id": str(device_id), "address_id": str(address["address_id"]),
                })
                assert selected.status_code == 200, selected.text
                target = selected.json()
                assert (int(target["device_id"]), int(target["address_id"])) == (device_id, int(address["address_id"]))
                assert (target["role"], target["address"]) == (address["role"], address["address"])

            assignments = client.get(f"{devices_path}/{device_id}/station-assignments", headers=headers,
                                     params=scope | {"requested_launch_id": cold.launch_id})
            assert assignments.status_code == 200, assignments.text
            if under_station:
                current, prior = assignments.json()["items"]
                previously_open, = before_assignments[device_id]
                assert (current["org_id"], current["station_org_id"], current["effective_until_ns"]) == (
                    destination, parent, None,
                )
                assert prior == previously_open | {"effective_until_ns": current["effective_from_ns"]}
            else:
                assert assignments.json()["items"] == before_assignments[device_id] == []
