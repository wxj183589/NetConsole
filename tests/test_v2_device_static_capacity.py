"""Formal single-device writes must leave approved Static intact at capacity."""

import json

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.repositories import v2_integer_foundation as foundation

pytest_plugins = ("test_v2_runtime_metadata_write",)


@pytest.mark.parametrize(("operation", "capacity"), [
    ("create", "bytes"), ("create", "records"), ("rename", "bytes"), ("add-backup", "records"),
])
def test_device_capacity_refusal_keeps_catalog_ready_for_retry(admitted, monkeypatch, operation, capacity):
    owner = admitted.owner
    snapshot = admitted.site._export_complete_static_snapshot()
    receipt = owner.static_receipt
    before = {path: path.read_bytes() for path in (
        *admitted.site.directory.glob("*.sqlite3"), admitted.marker, admitted.receipt_path,
    )}
    scope = {"site_id": "8"}
    headers = {"x-netconsole-session": "a" * 32}
    devices = "/api/v2/integer/catalog/devices"
    original_path = f"{devices}/{admitted.device}"
    original_body = {"name": "before", "kind": "switch", "org_id": admitted.line}
    if operation == "create":
        payload = {**original_body, "name": "New switch", "org_id": None,
                   "primary_address": "192.0.2.77", "backup_address": "192.0.2.78"}
    else:
        payload = {**original_body, "expected_name": "before", "expected_kind": "switch",
                   "expected_org_id": admitted.line}
        if operation == "rename":
            payload["name"] = "Renamed switch at the same organization"
        else:
            payload.update({"primary_address": "192.0.2.1", "backup_address": "192.0.2.78",
                            "expected_primary_address": "192.0.2.1", "expected_backup_address": None})

    def write(client):
        if operation == "create":
            return client.post(devices, params=scope, json=payload)
        return client.put(original_path, params=scope, json=payload)

    def open_catalog(runtime):
        return catalog.open_v2_persistent_catalog(
            runtime.enrollment, session_token=headers["x-netconsole-session"], launch_id=runtime.launch_id,
            runtime_admission=runtime, live_static_enrollment=runtime.live_static_enrollment,
        )

    def detail(client, path):
        result = client.get(path, params=scope)
        assert result.status_code == 200, result.text
        return result.json()

    with open_catalog(owner) as app, TestClient(app, headers=headers) as client:
        existing = detail(client, original_path)
        with monkeypatch.context() as limits:
            if capacity == "bytes":
                limits.setattr(foundation, "_STATIC_EXPORT_BYTES", len(snapshot))
            else:
                row_count = sum(map(len, json.loads(snapshot)["records"].values()))
                limits.setattr(foundation, "_STATIC_EXPORT_LIMIT", row_count)
            refused = write(client)
            assert refused.status_code == 409, refused.text
            modified = [path.name for path, content in before.items() if path.read_bytes() != content]
            assert modified == [], (refused.json(), modified)
            assert refused.json()["detail"]["code"] == "STATIC_SNAPSHOT_CAPACITY_EXCEEDED", refused.text
            assert refused.headers["cache-control"] == "no-store"
            assert owner.static_receipt == receipt == admitted.admission().static_receipt
            assert detail(client, original_path) == existing

        saved = write(client)
        assert saved.status_code == 200, saved.text
        identity = saved.json()["device_id"]
        assert (identity != admitted.device) is (operation == "create")

    cold = admitted.admission()
    assert cold.static_receipt != receipt
    assert all(path.read_bytes() == data for path, data in before.items() if path.name in {
        "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3",
    })
    with open_catalog(cold) as app, TestClient(app, headers=headers) as client:
        current = detail(client, f"{devices}/{identity}")
        assert current["device"]["name"] == payload["name"]
        assert current["device"]["org_id"] == payload["org_id"]
        endpoints = {row["role"]: row for row in current["addresses"]["items"]}
        assert endpoints["PRIMARY"]["address"] == payload.get("primary_address", "192.0.2.1")
        assert (endpoints.get("BACKUP") or {}).get("address") == payload.get("backup_address")
        if operation != "create":
            original_address, = existing["addresses"]["items"]
            assert endpoints["PRIMARY"] == original_address
        for role, address in endpoints.items():
            selected = client.get("/api/v2/integer/quick-ping/target", params={
                **scope, "launch_id": cold.launch_id, "device_id": identity, "address_id": address["address_id"],
            })
            assert selected.status_code == 200, selected.text
            assert (selected.json()["device_id"], selected.json()["address_id"], selected.json()["role"],
                    selected.json()["address"]) == (identity, address["address_id"], role, address["address"])
