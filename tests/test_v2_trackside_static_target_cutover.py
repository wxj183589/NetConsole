"""Closed endpoint history must not change the current Trackside task scope."""

from threading import Event

import pytest
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_trackside_optical_parent_route as route
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_parent_child_journal import read_parent_children, read_parent_journal
from test_v2_product_trackside_optical_parent_route import _client, route_runtime  # noqa: F401
from test_v2_runtime_metadata_write import admitted  # noqa: F401


@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
@pytest.mark.parametrize("ap_only", [False, True])
def test_trackside_parent_uses_current_static_after_cutover(admitted, monkeypatch, role, ap_only):  # noqa: F811
    owner = admitted.owner
    other_role = "BACKUP" if role == "PRIMARY" else "PRIMARY"

    def register(site):
        origin = site.register_organization("Origin", "station", admitted.line)
        destination = site.register_organization("Destination", "station", admitted.line)
        site.register_rail_segment(origin, destination, "UP")
        ac = site.register_device("Trackside AC", kind="ac", org_id=destination)
        ap = site.register_device("Trackside AP", kind="fit_ap", org_id=destination)
        site.enroll_fit_ap(ap, ac)
        ap_address = site.register_management_address(ap, role, "192.0.2.82")
        switch = site.register_device("Trackside switch", kind="switch", org_id=origin)
        endpoints = []
        for device, old_ip, other_ip, new_ip in (
            (ac, "192.0.2.80", "192.0.2.81", "192.0.2.90"),
            (switch, "192.0.2.83", "192.0.2.84", "192.0.2.93"),
        ):
            old_id = site.register_management_address(device, role, old_ip)
            site.register_management_address(device, other_role, other_ip)
            endpoints.append((device, old_id, old_ip, new_ip))
        return destination, ac, ap, ap_address, switch, endpoints

    with owner.metadata_writer().open(runtime=owner) as session:
        destination, ac, ap, ap_address, switch, endpoints = session.mutate(register)

    headers = {"x-netconsole-session": "a" * 32}
    site_scope = {"site_id": "8"}
    scope = site_scope | {"requested_launch_id": owner.launch_id}
    devices_path = "/api/v2/integer/catalog/devices"
    field = f"{role.lower()}_address"
    successors = {}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        moved = client.put(f"{devices_path}/{switch}", params=site_scope, headers=headers,
                           json={"name": "Trackside switch", "kind": "switch", "org_id": str(destination)})
        assert moved.status_code == 200, moved.text
        for device, old_id, old_ip, new_ip in endpoints:
            changed = client.post(f"{devices_path}/{device}/change-{role.lower()}-address", params=scope, headers=headers, json={
                f"expected_{field}_id": str(old_id), f"expected_{field}": old_ip, f"replacement_{field}": new_ip,
            })
            assert changed.status_code == 200, changed.text
            successors[device] = changed.json()["address_id"]

    restarted = admitted.admission()
    budget = ResourceBudget()
    owners = {
        operation: coordinator(restarted, operation, budget=budget, sample=lambda: ResourceSample(0))
        for operation, coordinator in (
            ("FIT_AP_OPTICAL", ProductRuntimeOpticalCoordinator),
            ("AC_FIT_AP_RESOURCES", ProductRuntimeAcResourceCoordinator),
            ("SWITCH_LLDP", ProductRuntimeSwitchLldpCoordinator),
            ("SWITCH_PORT_INVENTORY", ProductRuntimeSwitchPortCoordinator),
        )
    }
    # Exercise the installed parent and durable dispatch scope without reaching real SSH endpoints.
    dispatched = []
    dispatch_entered = Event()

    def capture_dispatch(self, site, parent, frozen_scope, *, request_id_factory, stopping):
        dispatched.append(parent.parent_task_id)
        dispatch_entered.set()
        return parent, ()

    monkeypatch.setattr(route.TracksideOpticalParentService, "start_pending", capture_dispatch)
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token="a" * 32, launch_id=restarted.launch_id,
        runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
        runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        scope["requested_launch_id"] = restarted.launch_id
        for device, old_id, old_ip, _ in endpoints:
            history = client.get(f"{devices_path}/{device}/management-address-history", params=scope, headers=headers)
            assert history.status_code == 200, history.text
            closed, = history.json()["items"]
            assert (closed["address_id"], closed["address"], closed["role"]) == (old_id, old_ip, role)

        selector = {"organization_id": str(destination), "include_descendants": True, "role": role}
        if ap_only:
            selector["ap_name"] = "Trackside AP"
        started = client.post(f"{route._PATH}/start", params=scope,
                              headers=headers | {"Idempotency-Key": "c" * 32}, json=selector)
        assert started.status_code == 202, started.text
        parent_id = int(started.json()["parent_task_id"])
        children = {row["kind"]: (int(row["target_id"]), int(row["address_id"]), row["address"], row["role"])
                    for row in started.json()["items"]}
        expected = {
            "FIT_AP_OPTICAL": (ap, ap_address, "192.0.2.82", role),
            "AC_RESOURCES": (ac, successors[ac], "192.0.2.90", role),
        }
        if not ap_only:
            expected["SWITCH_PORT_INVENTORY"] = expected["SWITCH_LLDP"] = (
                switch, successors[switch], "192.0.2.93", role,
            )
        assert children == expected
        assert dispatch_entered.wait(5), "the formal route did not dispatch the frozen parent"

    assert dispatched == [parent_id]
    with restarted.hold_site() as (site, _, __):
        assert read_parent_journal(site, parent_id).restore_scope().address_role == role
        assert {row.identity.child_kind: (row.identity.target_id, row.identity.address_id, row.identity.address_role)
                for row in read_parent_children(site, parent_id)} == {
            kind: (device, address, target_role) for kind, (device, address, _, target_role) in expected.items()
        }


def test_trackside_parent_rejects_two_current_controller_addresses(route_runtime, monkeypatch):  # noqa: F811
    site, runtime = route_runtime
    ac = site.register_device("Ambiguous AC", kind="ac")
    ap = site.register_device("Trackside AP", kind="fit_ap")
    site.enroll_fit_ap(ap, ac)
    site.register_management_address(ap, "PRIMARY", "192.0.2.101")
    site.register_management_address(ac, "PRIMARY", "192.0.2.102")
    site.register_management_address(ac, "PRIMARY", "192.0.2.103")

    params = {"site_id": str(site.site_id), "requested_launch_id": "a" * 32}
    with _client(site, runtime, monkeypatch) as client:
        result = client.post(f"{route._PATH}/start", params=params, headers={"Idempotency-Key": "d" * 32},
                             json={"role": "PRIMARY"})
        assert result.status_code == 422, result.text
        assert result.json()["detail"]["code"] == "AC_OPTICAL_ADDRESS_AMBIGUOUS"
        assert client.get(f"{route._PATH}/current", params=params).json()["status"] == "idle"
