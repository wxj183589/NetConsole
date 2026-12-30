"""A frozen Trackside group cannot collect a switch moved out before dispatch."""

from contextlib import closing, contextmanager
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_switch_lldp as lldp_raw
from netconsole.application.rail_transit import v2_persistent_switch_port_capture as port_raw
from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
from netconsole.backend import v2_catalog_switch_parent_child_adapter as switch_adapter
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_switch_lldp_approval as lldp_approval
from netconsole.backend import v2_product_switch_ports_approval as ports_approval
from netconsole.backend import v2_product_trackside_optical_parent_route as route
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_parent_child_journal import read_parent_children, read_parent_journal
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_raw_evidence, read_collection_task,
)
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from test_v2_persistent_switch_lldp import _END, _HEADER, _ROW
from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL
from test_v2_runtime_metadata_write import _configure_native_fit_ap_fixture, admitted  # noqa: F401


@pytest.mark.parametrize("after_admission", [False, True], ids=["before-child-admission", "before-native-claim"])
def test_trackside_group_move_after_freeze_prevents_stale_child_dispatch(admitted, monkeypatch, after_admission):  # noqa: F811
    owner = admitted.owner
    _configure_native_fit_ap_fixture(monkeypatch)
    ip = "192.0.2.82"
    name = "Station switch"
    with owner.metadata_writer().open(runtime=owner) as writer:
        origin = writer.mutate(lambda site: site.register_organization("Origin", "station", admitted.line))
        destination = writer.mutate(lambda site: site.register_organization("Destination", "station", admitted.line))
        device = writer.mutate(lambda site: site.save_device(name, kind="switch", org_id=origin, primary_address=ip))
        writer.mutate(lambda site: write_device_metadata(
            site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None,
        ), device_metadata=True)
    owner.register_local_source(admitted.device, 1)
    with closing(admitted.site._open("static")) as db:
        address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (device,)).fetchone()

    class SavedCredential:
        def __init__(self, runtime):
            assert runtime is owner

        def status(self, device_id, address_id):
            assert (device_id, address_id) == (device, address)
            return {"configured": True, "unreadable": False, "role": "PRIMARY", "scope_key": (device, address)}

        def resolve(self, device_id, address_id, *, expected_scope):
            assert (device_id, address_id) == expected_scope == (device, address)
            return SimpleNamespace(port=22, username="fixture", password="synthetic")

    monkeypatch.setattr(switch_adapter, "ProductSshCredentialStore", SavedCredential)
    for raw, approval in ((lldp_raw, lldp_approval), (port_raw, ports_approval)):
        monkeypatch.setattr(raw, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(approval, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
        publish = raw._publish_approved_empty_pair
        monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, publish=publish, **kwargs: publish(
            *args, **kwargs, write_and_flush=lambda path, payload: path.write_bytes(payload),
        ))
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    output = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    calls = []

    @contextmanager
    def ssh(slot, *, credential_provider, replies):
        assert credential_provider(slot).slot == slot and slot.approved_address == ip
        calls.append(slot.request.device_id)
        yield SimpleNamespace(host=ip, send_command_timing=lambda command, **_opts: replies[command])

    monkeypatch.setattr(lldp_approval, "open_native_switch_ssh_session", lambda slot, *, credential_provider, **_opts: ssh(
        slot, credential_provider=credential_provider, replies={ports._COMMANDS[1]: (_HEADER + _ROW + _END).decode()},
    ))
    monkeypatch.setattr(ports_approval, "open_native_switch_ssh_session", lambda slot, *, credential_provider, **_opts: ssh(
        slot, credential_provider=credential_provider, replies=output,
    ))
    budget = ResourceBudget()
    owners = {
        operation: factory(owner, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
        for operation, factory in (
            ("FIT_AP_OPTICAL", ProductRuntimeOpticalCoordinator),
            ("AC_FIT_AP_RESOURCES", ProductRuntimeAcResourceCoordinator),
            ("SWITCH_LLDP", ProductRuntimeSwitchLldpCoordinator),
            ("SWITCH_PORT_INVENTORY", ProductRuntimeSwitchPortCoordinator),
        )
    }
    entered, release, dispatch_done = Event(), Event(), Event()
    pause = False
    to_thread = route.asyncio.to_thread
    dispatch_child = switch_adapter.CatalogSwitchParentChildAdapter.dispatch_parent_child

    def wait_for_move():
        entered.set()
        assert release.wait(10), "timed out before dispatch resumed"

    async def gate_dispatch(function, *args, **kwargs):
        if not pause or function.__name__ != "dispatch_parent":
            return await to_thread(function, *args, **kwargs)

        def run():
            try:
                if not after_admission:
                    wait_for_move()
                return function(*args, **kwargs)
            finally:
                dispatch_done.set()

        return await to_thread(run)

    def gate_child(adapter, prepared, **kwargs):
        if after_admission and pause:
            wait_for_move()
        return dispatch_child(adapter, prepared, **kwargs)

    monkeypatch.setattr(route.asyncio, "to_thread", gate_dispatch)
    monkeypatch.setattr(switch_adapter.CatalogSwitchParentChildAdapter, "dispatch_parent_child", gate_child)
    headers = {"x-netconsole-session": "a" * 32}
    site_query = {"site_id": str(admitted.site.site_id)}
    scope = site_query | {"requested_launch_id": owner.launch_id}
    parent_path = route._PATH
    operation_names = {"SWITCH_LLDP", "SWITCH_PORT_INVENTORY"}

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=headers["x-netconsole-session"], launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment, runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def start(organization, key):
            response = client.post(f"{parent_path}/start", params=scope, headers=headers | {"Idempotency-Key": key * 32},
                                   json={"role": "PRIMARY", "organization_id": str(organization), "include_descendants": True})
            assert response.status_code == 202, response.text
            result = response.json()
            assert {item["kind"] for item in result["items"]} == operation_names
            return int(result["parent_task_id"])

        def terminal(task_id):
            deadline = monotonic() + 10
            while monotonic() < deadline:
                response = client.get(f"{parent_path}/status", params=scope | {"parent_task_id": str(task_id)}, headers=headers)
                assert response.status_code == 200, response.text
                result = response.json()
                if result["summary"]["active"] == 0:
                    return result
                sleep(0.02)
            raise AssertionError(result)

        prior = terminal(start(origin, "b"))
        assert all(item["state"] == "observed" for item in prior["items"]), prior
        with owner.hold_site() as (site, _, __):
            evidence = {int(item["task_id"]): read_collection_raw_evidence(site, int(item["task_id"])) for item in prior["items"]}
        assert calls == [device, device]

        def move_switch(organization):
            return client.put(f"/api/v2/integer/catalog/devices/{device}", params=site_query, headers=headers,
                              json={"name": name, "kind": "switch", "org_id": str(organization)})

        pause = True
        try:
            stale_parent = start(origin, "c")
            assert entered.wait(5), "dispatch did not reach the selected admission boundary"
            with owner.hold_site() as (site, _, __):
                frozen = read_parent_journal(site, stale_parent).restore_scope()
                frozen_device, = (target for target in frozen.targets if int(target.device_id) == device)
                assert frozen_device.organization_id == str(origin)
                children = read_parent_children(site, stale_parent)
                assert sorted(row.state for row in children) == (
                    ["PENDING", "RUNNING"] if after_admission else ["PENDING", "PENDING"]
                )
                admitted_attempts = tuple(row.latest_attempt for row in children if row.latest_attempt is not None)
                assert len(admitted_attempts) == int(after_admission)
                for attempt in admitted_attempts:
                    task = read_collection_task(site, attempt.owner_task_id)
                    assert (task.session_id, task.state) == (attempt.owner_session_id, "ADMITTED")
            moved = move_switch(destination)
            assert moved.status_code == (409 if after_admission else 200), moved.text
            with closing(admitted.site._open("static")) as db:
                expected_org = origin if after_admission else destination
                assert db.execute("SELECT org_id FROM devices WHERE device_id=?", (device,)).fetchone() == (expected_org,)
        finally:
            pause = False
            release.set()

        assert dispatch_done.wait(10), "parent dispatch did not release its native lease"
        original = terminal(stale_parent)
        stale_calls = calls[:]
        with owner.hold_site() as (site, _, __):
            assert {task: read_collection_raw_evidence(site, task) for task in evidence} == evidence
            old_children = read_parent_children(site, stale_parent)
            finished_attempts = tuple(row.latest_attempt for row in old_children if row.latest_attempt is not None)
            if after_admission:
                first = admitted_attempts[0]
                matching, = (attempt for attempt in finished_attempts if attempt.owner_task_id == first.owner_task_id)
                assert (first.owner_session_id, first.number) == (matching.owner_session_id, matching.number)
                task = read_collection_task(site, matching.owner_task_id)
                history, _, _ = read_collection_raw_evidence(site, matching.owner_task_id)
                assert matching.outcome == history.outcome == "OBSERVED"
                assert task.state == "COMPLETED" and task.session_id == history.session_id == matching.owner_session_id
        if after_admission:
            assert original["status"] == "completed", original["items"]
            assert len(finished_attempts) == 2 and all(row.state == "OBSERVED" for row in old_children)
            assert stale_calls == [device] * 4
            moved = move_switch(destination)
            assert moved.status_code == 200, moved.text
        else:
            assert stale_calls == [device, device], original["items"]
            assert original["status"] == "failed"
            assert all(row.state == "FAILED" for row in old_children), original["items"]
            assert not finished_attempts
        current = terminal(start(destination, "d"))
        assert all(item["state"] == "observed" for item in current["items"]), current
        assert {item["task_id"] for item in current["items"]}.isdisjoint({item["task_id"] for item in prior["items"]})
        assert len(calls) == len(stale_calls) + 2
