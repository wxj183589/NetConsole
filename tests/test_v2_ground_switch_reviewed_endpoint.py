from contextlib import closing
from threading import Event

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_ground_switch_cycle as ground
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_unattended_plan import parse_saved_unattended_plan, reviewed_unattended_plan
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_unattended_plan import plan_digest, read_unattended_plan, save_unattended_plan
from test_v2_ground_switch_launch import _GROUND, _TOKEN, _wait, switch_runtime  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401


def test_saved_switch_targets_use_ordered_exact_endpoints_and_keep_legacy_digest(tmp_path):
    site = initialize_integer_site(tmp_path, 8)
    first = site.register_device("First switch", kind="switch")
    second = site.register_device("Second switch", kind="switch")
    address = site.register_management_address(first, "BACKUP", "192.0.2.69")
    other_address = site.register_management_address(second, "PRIMARY", "192.0.2.80")
    backup = {"device_id": str(first), "address_id": str(address), "role": "BACKUP", "address": "192.0.2.69"}
    primary = {"device_id": str(second), "address_id": str(other_address), "role": "PRIMARY", "address": "192.0.2.80"}
    targets = [backup | {"operation": "SWITCH_PORT_INVENTORY"}, primary | {"operation": "SWITCH_LLDP"},
               backup | {"operation": "SWITCH_LLDP"}]
    options = {"quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": [], "syslog": False, "period_seconds": 17}
    legacy = parse_saved_unattended_plan(options | {"quick_ping_targets": [{"device_id": str(first), "address_id": str(address)}]})
    assert legacy.revision(site.site_id) == plan_digest(legacy.repository_payload(site.site_id) | {"switch_targets": []})
    save_unattended_plan(site, legacy.repository_payload(site.site_id), None)

    plan = parse_saved_unattended_plan(options | {"switch_targets": targets})
    assert plan.payload()["switch_targets"] == targets
    persisted = plan.repository_payload(site.site_id)
    with pytest.raises(ValueError, match="changed"):
        save_unattended_plan(site, persisted, None)
    save_unattended_plan(site, persisted, legacy.revision(site.site_id))
    assert read_unattended_plan(site) == persisted
    revision = plan.revision(site.site_id)
    assert parse_saved_unattended_plan(options | {"switch_targets": targets[::-1]}).revision(site.site_id) != revision
    for invalid in (
        {"switch_targets": targets + [targets[0]]},
        {"switch_targets": [targets[0], targets[-1] | {"role": "PRIMARY"}]},
        {"switch_targets": [targets[0], targets[-1] | {"address_id": str(other_address)}]},
        {"switch_targets": [targets[0] | {"credential": "synthetic"}]},
        {"switch_targets": [targets[0] | {"operation": "CONFIG_SNAPSHOT"}]},
        {"period_seconds": None},
    ):
        with pytest.raises(ValueError):
            parse_saved_unattended_plan(options | {"switch_targets": targets} | invalid)

    with pytest.raises(ValueError, match="saved address reference"):
        site.save_device("First switch", kind="switch", device_id=first, primary_address=None, backup_address="192.0.2.70")
    # Simulate an externally changed Static endpoint in this isolated fixture.
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("UPDATE management_addresses SET address=? WHERE address_id=?", ("192.0.2.70", address))
    reviewed = reviewed_unattended_plan(site, read_unattended_plan(site), schema_ready=True)
    assert reviewed["revision"] == revision
    assert [(row["operation"], row["role"], row["address"], row["reason"]) for row in reviewed["plan"]["switch_targets"]] == [
        ("SWITCH_PORT_INVENTORY", "BACKUP", "192.0.2.69", "ADDRESS_CHANGED"),
        ("SWITCH_LLDP", "PRIMARY", "192.0.2.80", None),
        ("SWITCH_LLDP", "BACKUP", "192.0.2.69", "ADDRESS_CHANGED"),
    ]
    with pytest.raises(ValueError, match="SWITCH endpoint unavailable"):
        save_unattended_plan(site, persisted, revision)


@pytest.mark.parametrize("change", [None, "role", "address"])
def test_reserving_reviewed_switch_endpoint_requires_exact_current_selection(switch_runtime, change):  # noqa: F811
    f, guard, owners, payload, *_ = switch_runtime
    targets = ground.parse_unattended_switch_targets(payload["switch_targets"])
    _, device_id, address_id = targets[0]
    target = f.runtime.preview_target(device_id, address_id)
    assert (target.role, target.address) == ("BACKUP", "192.0.2.69")
    reviewed = {(device_id, address_id): ("PRIMARY" if change == "role" else target.role, target.address)}
    if change == "address":
        assert f.site.save_device("Ground switch", kind="switch", device_id=device_id,
                                  primary_address=None, backup_address="192.0.2.70") == device_id
        current = f.runtime.preview_target(device_id, address_id)
        assert (current.role, current.address) == ("BACKUP", "192.0.2.70")

    tasks = f.site.directory / "tasks.sqlite3"
    before = tasks.read_bytes()
    view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
    with open_catalog_collection_scheduler(runtime_shared=True) as scheduler:
        service = CatalogSwitchCollectionService(view, scheduler, lldp_owner=owners["SWITCH_LLDP"],
                                                 port_owner=owners["SWITCH_PORT_INVENTORY"])
        if change:
            with pytest.raises(PermissionError, match="reviewed Ground switch endpoint changed"):
                ground.reserve_ground_switch_cycle(service, f.runtime, targets, expected_endpoints=reviewed)
            assert not guard.connections and tasks.read_bytes() == before
            return

        cycle = ground.reserve_ground_switch_cycle(service, f.runtime, targets, expected_endpoints=reviewed)
        try:
            assert not guard.connections
            with closing(f.site._open("tasks")) as db:
                assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)
                assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (0,)
                assert db.execute(
                    "SELECT rounds_started,rounds_completed,closed_at_ns FROM ground_switch_cycle_origins WHERE cycle_id=?",
                    (cycle.cycle_id,),
                ).fetchone() == (0, 0, None)
            result, fault = cycle.run_round()
            assert fault is None
            assert [item["operation"] for item in result[0]["items"]] == [operation for operation, _, _ in targets]
        finally:
            assert cycle.stop()


def test_ground_start_route_rechecks_reviewed_switch_endpoint_before_dispatch(switch_runtime):  # noqa: F811
    f, guard, owners, payload, *_ = switch_runtime
    reviewed = [target | {"role": "BACKUP", "address": "192.0.2.69"} for target in payload["switch_targets"]]
    tasks = f.site.directory / "tasks.sqlite3"
    before = tasks.read_bytes()
    with catalog.open_v2_persistent_catalog(
        f.runtime.enrollment, session_token=_TOKEN, launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment, runtime_admission=f.runtime, runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def request(method, path, **kwargs):
            return client.request(method, _GROUND + path, params=guard.scope, headers=guard.headers, **kwargs)

        try:
            denied = request("POST", "/start", json=payload | {
                "switch_targets": [target | {"address": "192.0.2.68"} for target in reviewed],
            })
            assert denied.status_code == 403, denied.text
            mixed = request("POST", "/start", json=payload | {
                "switch_targets": [reviewed[0], payload["switch_targets"][1]],
            })
            assert mixed.status_code == 400, mixed.text
            assert tasks.read_bytes() == before and guard.connections == []
            started = request("POST", "/start", json=payload | {"switch_targets": reviewed})
            assert started.status_code == 202, started.text
            result = _wait(
                lambda: request("GET", "/status").json(),
                lambda row: row["cycle"]["rounds_completed"] == 1 or row["cycle"]["state"] == "FAILED",
            )
            assert result["cycle"]["state"] == "WAITING"
            assert [operation for operation, _ in guard.connections] == [target["operation"] for target in reviewed]
            assert f.runtime.read_resident_plan_intent() is None
        finally:
            _wait(lambda: request("POST", "/stop"), lambda response: response.status_code == 200)
