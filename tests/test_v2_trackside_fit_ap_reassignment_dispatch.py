"""Trackside parent dispatch must use the AP's live controller association."""

from contextlib import closing, contextmanager
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_ac_resources as raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_product_ac_resources_approval as approval
from netconsole.backend import v2_product_fit_ap_optical_approval as optical_approval
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend import v2_product_ssh_credentials as credentials
from netconsole.backend import v2_product_trackside_optical_parent_route as route
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_integer_foundation import read_fit_ap_assignment_periods
from netconsole.repositories.v2_parent_child_journal import read_parent_children, read_parent_journal
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence, read_collection_task
from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current
from test_v2_product_runtime_ac_resources import _OUTPUTS
from test_v2_runtime_metadata_write import _configure_native_fit_ap_fixture, admitted  # noqa: F401


@pytest.mark.parametrize("peer", ["none", "excluded", "selected"])
def test_reassigned_fit_ap_cannot_dispatch_its_old_ac(admitted, monkeypatch, peer):  # noqa: F811
    owner = admitted.owner
    _configure_native_fit_ap_fixture(monkeypatch)
    old_ip, new_ip, ap_ip = "192.0.2.20", "192.0.2.21", "192.0.2.24"
    ap_name = "AP-01"
    peer_ip = "192.0.2.25"
    peer_ap = None
    with owner.metadata_writer().open(runtime=owner) as writer:
        old_ac = writer.mutate(lambda site: site.save_device("AC A", kind="ac", primary_address=old_ip))
        new_ac = writer.mutate(lambda site: site.save_device("AC B", kind="ac", primary_address=new_ip))
        ap = writer.mutate(lambda site: site.save_device(ap_name, kind="fit_ap", primary_address=ap_ip))
        writer.mutate(lambda site: site.enroll_fit_ap(ap, old_ac))
        if peer != "none":
            peer_ap = writer.mutate(lambda site: site.save_device("AP-02", kind="fit_ap", primary_address=peer_ip))
            writer.mutate(lambda site: site.enroll_fit_ap(peer_ap, old_ac))
    ips = {old_ac: old_ip, new_ac: new_ip, ap: ap_ip}
    if peer_ap is not None:
        ips[peer_ap] = peer_ip
    with closing(admitted.site._open("static")) as db:
        addresses = {device_id: address_id for device_id, address_id in db.execute(
            "SELECT device_id,address_id FROM management_addresses",
        ) if device_id in ips}
    owner.register_local_source(admitted.device, 1)

    class FixtureCredentials:
        def __init__(self, runtime):
            assert runtime is owner

        def status(self, device_id, address_id):
            assert addresses[device_id] == address_id
            return {"configured": True, "unreadable": False, "role": "PRIMARY",
                    "address": ips[device_id], "scope_key": (device_id, address_id)}

        def resolve(self, device_id, address_id, *, expected_scope):
            assert (device_id, address_id) == expected_scope
            return SimpleNamespace(port=22, username="fixture", password="synthetic")

    monkeypatch.setattr(credentials, "ProductSshCredentialStore", FixtureCredentials)
    for module in (raw, approval):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=lambda path, payload: path.write_bytes(payload),
    ))
    ssh_calls = []

    @contextmanager
    def ssh(slot, *, credential_provider, **_options):
        assert credential_provider(slot).slot == slot
        ip = slot.capture.approved_address
        ssh_calls.append(ip)
        yield SimpleNamespace(host=ip, send_command_timing=lambda command, **_opts: _OUTPUTS[command])

    monkeypatch.setattr(approval, "open_native_ac_resource_ssh_session", ssh)
    fixture_optical_ssh = optical_approval.open_native_fit_ap_ssh_session

    @contextmanager
    def optical_ssh(slot, *, credential_provider, **options):
        if slot.target.approved_address == ap_ip:
            with fixture_optical_ssh(slot, credential_provider=credential_provider, **options) as session:
                yield session
            return
        assert slot.target.approved_address == peer_ip
        assert credential_provider(slot.target).target == slot.target
        yield SimpleNamespace(host=peer_ip, send_command_timing=lambda _command, **_opts: (
            "GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
            "Current diagnostic parameters:\r\n"
            "Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
            "43       3.31       6.10     -7.55         -6.09\r\n"
        ))

    monkeypatch.setattr(optical_approval, "open_native_fit_ap_ssh_session", optical_ssh)
    budget = ResourceBudget()
    owners = {
        operation: coordinator(owner, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
        for operation, coordinator in (
            ("FIT_AP_OPTICAL", ProductRuntimeOpticalCoordinator),
            ("AC_FIT_AP_RESOURCES", ProductRuntimeAcResourceCoordinator),
            ("SWITCH_LLDP", ProductRuntimeSwitchLldpCoordinator),
            ("SWITCH_PORT_INVENTORY", ProductRuntimeSwitchPortCoordinator),
        )
    }
    freeze, release, dispatch_done = Event(), Event(), Event()
    pause = False
    to_thread = route.asyncio.to_thread

    async def gate_dispatch(function, *args, **kwargs):
        if not pause or function.__name__ != "dispatch_parent":
            return await to_thread(function, *args, **kwargs)

        def run():
            freeze.set()
            try:
                assert release.wait(10), "the fixture never released Trackside dispatch"
                return function(*args, **kwargs)
            finally:
                dispatch_done.set()

        return await to_thread(run)

    monkeypatch.setattr(route.asyncio, "to_thread", gate_dispatch)
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(admitted.site.site_id), "requested_launch_id": owner.launch_id}

    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=headers["x-netconsole-session"], launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment, runtime_finite_owners=owners,
    ) as app, TestClient(app) as client:
        def start(key, selected_name=ap_name):
            response = client.post(f"{route._PATH}/start", params=scope,
                                   headers=headers | {"Idempotency-Key": key * 32},
                                   json={"role": "PRIMARY", "ap_name": selected_name})
            assert response.status_code == 202, response.text
            return int(response.json()["parent_task_id"])

        def terminal(parent):
            deadline = monotonic() + 10
            while monotonic() < deadline:
                response = client.get(f"{route._PATH}/status", params=scope | {"parent_task_id": str(parent)}, headers=headers)
                assert response.status_code == 200, response.text
                result = response.json()
                if result["summary"]["active"] == 0:
                    return result
                sleep(0.02)
            raise AssertionError(result)

        def ac_item(result):
            item, = (item for item in result["items"] if item["kind"] == "AC_RESOURCES")
            return item

        prior = ac_item(terminal(start("b")))
        assert prior["state"] == "observed", prior
        prior_task = int(prior["task_id"])
        with owner.hold_site() as (site, _, __):
            historical = read_collection_raw_evidence(site, prior_task)
            current_before = read_fit_ap_resource_current(site, ac_id=old_ac, address_id=addresses[old_ac])
            with closing(site._open("tasks")) as db:
                sessions_before = set(db.execute("SELECT task_id,session_id FROM sessions"))
        assert current_before["status"] == "observed" and ssh_calls == [old_ip]

        pause = True
        try:
            stale = start("c", "AP-" if peer == "selected" else ap_name)
            assert freeze.wait(5), "Trackside dispatch did not reach the admission gate"
            with owner.hold_site() as (site, _, __):
                frozen = read_parent_journal(site, stale).restore_scope()
                member, = (target for target in frozen.targets if int(target.device_id) == ap)
                assert (member.kind, member.ac_id) == ("fit_ap", str(old_ac))
                if peer_ap is not None:
                    assert any(target.device_id == str(peer_ap) and target.ac_id == str(old_ac) for target in frozen.targets)
                children = read_parent_children(site, stale)
                ac_child, = (row for row in children if row.identity.child_kind == "AC_RESOURCES")
                assert ac_child.identity.scope_target_id == ap
                optical_targets = {row.identity.target_id for row in children if row.identity.child_kind == "FIT_AP_OPTICAL"}
                assert optical_targets == ({ap, peer_ap} if peer == "selected" else {ap})
                assert all(row.state == "PENDING" and row.latest_attempt is None for row in children)
            reassigned = client.put(f"/api/v2/integer/catalog/devices/{ap}/fit-ap-controller", params=scope, headers=headers, json={
                "ap_name": ap_name, "ap_org_id": None, "ac_id": str(new_ac), "ac_name": "AC B", "ac_org_id": None,
                "ac_primary_address": new_ip, "ac_backup_address": None,
                "expected_ac_id": str(old_ac), "expected_assignment_period": "0",
            })
            assert reassigned.status_code == 200, reassigned.text
            with owner.hold_site() as (site, _, __), closing(site._open("static")) as db:
                assert db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (ap,)).fetchone() == (new_ac,)
                assert read_fit_ap_assignment_periods(db, (ap,)) == {ap: 1}
                assert db.execute("SELECT retired FROM devices WHERE device_id=?", (old_ac,)).fetchone() == (0,)
                assert read_fit_ap_resource_current(site, ac_id=old_ac, address_id=addresses[old_ac]) == current_before
        finally:
            pause = False
            release.set()

        assert dispatch_done.wait(10), "the frozen Trackside task never settled"
        stale_result = terminal(stale)
        stale_ac = ac_item(stale_result)
        optical = {int(item["fit_ap_id"]): item for item in stale_result["items"] if item["kind"] == "FIT_AP_OPTICAL"}
        assert (optical[ap]["state"], optical[ap]["task_id"], optical[ap]["session_id"]) == ("failed", None, None)
        with owner.hold_site() as (site, _, __):
            assert read_collection_raw_evidence(site, prior_task) == historical
            journal = read_parent_journal(site, stale)
            children = read_parent_children(site, stale)
            child, = (row for row in children if row.identity.child_kind == "AC_RESOURCES")
            stale_ap, = (row for row in children if row.identity.child_kind == "FIT_AP_OPTICAL" and row.identity.target_id == ap)
            assert (stale_ap.state, stale_ap.latest_attempt) == ("FAILED", None)
            with closing(site._open("tasks")) as db:
                assert db.execute("SELECT state FROM tasks WHERE task_id=?", (stale,)).fetchone() == ("FAILED",)
                new_sessions = set(db.execute("SELECT task_id,session_id FROM sessions")) - sessions_before
            current_after = read_fit_ap_resource_current(site, ac_id=old_ac, address_id=addresses[old_ac])
            for row in children:
                attempt = row.latest_attempt
                if attempt is None:
                    continue
                task = read_collection_task(site, attempt.owner_task_id)
                history, raw_payload, receipt = read_collection_raw_evidence(site, attempt.owner_task_id)
                assert (task.task_id, task.session_id, task.state, task.outcome) == (
                    attempt.owner_task_id, attempt.owner_session_id, "COMPLETED", "OBSERVED",
                )
                assert (history.task_id, history.session_id, history.device_id, history.address_id, history.role) == (
                    task.task_id, task.session_id, row.identity.target_id, row.identity.address_id, "PRIMARY",
                )
                assert history.raw_receipt_sha256 == task.raw_receipt_sha256 == attempt.raw_receipt_sha256
                assert raw_payload and receipt
        stale_calls = ssh_calls[:]

        new = ac_item(terminal(start("d")))
        assert new["state"] == "observed", new
        assert ssh_calls == [*stale_calls, new_ip]
        with owner.hold_site() as (site, _, __):
            evidence, _, _ = read_collection_raw_evidence(site, int(new["task_id"]))
            assert (evidence.device_id, evidence.address_id, evidence.role) == (new_ac, addresses[new_ac], "PRIMARY")
            assert read_collection_raw_evidence(site, prior_task) == historical

        if peer == "selected":
            assert (journal.aggregate_state, child.state, stale_calls) == ("PARTIAL", "OBSERVED", [old_ip, old_ip]), stale_ac
            assert optical[peer_ap]["state"] == "observed", optical[peer_ap]
            assert new_sessions == {
                (int(item["task_id"]), int(item["session_id"])) for item in (stale_ac, optical[peer_ap])
            }
        else:
            assert (journal.aggregate_state, child.state, child.latest_attempt, new_sessions,
                    stale_calls, current_after == current_before) == (
                "FAILED", "FAILED", None, set(), [old_ip], True,
            ), f"Trackside parent {stale} old AC child {stale_ac}; captured sessions {stale_calls}"
            assert (stale_ac["state"], stale_ac["task_id"], stale_ac["session_id"]) == ("failed", None, None)
