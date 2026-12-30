"""Ordinary selected switch+address, actual SQLite/Raw, private Host request."""
from contextlib import closing, contextmanager
from hashlib import sha256
from io import StringIO
import json
import sqlite3
from threading import Event

from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit import v2_persistent_switch_port_capture as raw
from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
from netconsole.backend import v2_product_switch_ports_approval as fixed
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator, qualify_runtime_switch_port
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend import v2_persistent_catalog as product
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks
from netconsole.repositories.v2_persistent_switch_ports import publish_switch_port_snapshot, read_switch_port_current
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL, _FRAMED_LLDP, _zte_outputs


@pytest.mark.parametrize("profile_state", ["missing", "replaced"])
@pytest.mark.parametrize("damage", ["raw_missing", "raw_changed", "projection_changed", "locator_missing", "locator_changed", "history_source_changed"])
def test_native_switch_current_verifies_original_target_after_profile_loss(ordinary, monkeypatch, profile_state, damage):  # noqa: F811
    from fastapi import FastAPI
    from netconsole.backend.desktop_session import DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
    from netconsole.backend.v2_persistent_switch_ports import install_persistent_switch_ports_route
    from netconsole.backend.v2_persistent_trackside_ap import _hold_native_trackside_port_verifier
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_switch_ports import publish_switch_port_snapshot, read_switch_port_current

    f = ordinary
    site = f.site
    devices = [site.register_device(name, kind="switch") for name in ("Switch A", "Switch B")]
    addresses = [site.register_management_address(device, "PRIMARY", f"192.0.2.{81 + i}")
                 for i, device in enumerate(devices)]
    for device in devices:
        write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    original = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair",
        lambda *a, **kw: original(*a, **kw, write_and_flush=lambda p, b: p.write_bytes(b)))
    calls = []
    class Host:
        def __init__(self, host):
            self.host = host
        def send_command_timing(self, command, **kwargs):
            calls.append((self.host, command))
            # Both switches expose the same port and LLDP neighbor. Only the
            # actual captured target and optical value distinguish their facts.
            optical = _OPTICAL if self.host.endswith("81") else _OPTICAL.replace("-2.10", "-8.40")
            return dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, optical), strict=True))[command]
    @contextmanager
    def session(slot, *, credential_provider, **kwargs):
        assert credential_provider(slot).slot == slot
        yield Host(slot.approved_address)
    monkeypatch.setattr(fixed, "open_native_switch_ssh_session", session)
    budget = ResourceBudget()
    def new_owner(runtime):
        return ProductRuntimeSwitchPortCoordinator(runtime, "SWITCH_PORT_INVENTORY", budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    def app_for(runtime, owner, scheduler):
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b" * 32)
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        child_service = CatalogSwitchCollectionService(view, scheduler, port_owner=owner)
        install_persistent_switch_ports_route(app, view, runtime.launch_id, runtime_owner=owner, scheduler=scheduler,
                                              runtime=runtime, child_service=child_service)
        return app
    path = "/api/v2/integer/catalog/switch-port-inventory"
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}
    def params(runtime, index):
        return {"site_id": str(site.site_id), "requested_launch_id": runtime.launch_id,
                "device_id": str(devices[index]), "address_id": str(addresses[index])}
    def trackside_verified(runtime, index):
        with runtime.hold_site() as (native, root, _), native.transaction_guard():
            with closing(native._open("dynamic")) as db:
                row = db.execute("SELECT device_id,address_id,source_id,generation_id,observed_at_ns,evidence,ports_json "
                    "FROM switch_port_current WHERE device_id=? AND address_id=?",
                    (devices[index], addresses[index])).fetchone()
            with _hold_native_trackside_port_verifier(runtime, native, root) as verify:
                return verify(row)
    owner = new_owner(f.runtime)
    proofs = []
    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(f.runtime, owner, scheduler)) as client:
        for i in range(2):
            token = str(i + 1) * 32
            selected = owner.prepare(devices[i], addresses[i], token)
            owner.provide(token, selected, 22, "fixture", "synthetic")
            response = client.post(path + "/collect", params=params(f.runtime, i),
                headers=headers | {"x-netconsole-switch-port-request": token})
            assert response.status_code == 200 and response.json()["status"] == "observed", response.text
            proofs.append(owner.read_collection_evidence(int(response.json()["task_id"])))
    peer = site.register_device("Independent peer switch", kind="switch")
    peer_address = site.register_management_address(peer, "PRIMARY", "192.0.2.83")
    peer_source = site.register_source("local-collector:independent-peer")
    peer_generation = site.enroll_source_generation(peer_source)
    site.bind_source_device(SourceDeviceKey(peer_source, peer_generation, 1), peer)
    with f.runtime.hold_site() as (native, _, __):
        current = read_switch_port_current(native, device_id=devices[0], address_id=addresses[0])
        publish_switch_port_snapshot(native, task_id=9001, session_id=9002, device_id=peer, address_id=peer_address,
            source_id=peer_source, generation_id=peer_generation, observed_at_ns=proofs[0].item.observed_at_ns,
            evidence=current["evidence"], ports=current["items"])
    devices.append(peer)
    addresses.append(peer_address)
    owner.request_shutdown()
    assert owner.shutdown_drained
    f.profile_path.unlink()
    restart = admission.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
    assert restart.local_source_state() == "SETUP_REQUIRED"
    if profile_state == "replaced":
        restart.register_local_source(devices[0], addresses[0])
        assert restart.resolve_target(devices[0], addresses[0]).source_id != proofs[0].item.source_id
    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(restart, new_owner(restart), scheduler)) as client:
        before = {p: p.read_bytes() for p in site.directory.rglob("*") if p.is_file()}
        for i, expected in enumerate(("-2.10", "-8.40")):
            result = client.get(path, params=params(restart, i), headers=headers)
            assert result.status_code == 200, result.text
            assert next(row for row in result.json()["items"] if row["interface_name"] == "GigabitEthernet1/0/1")["rx_power"] == expected
            assert trackside_verified(restart, i)
        assert all(p.read_bytes() == content for p, content in before.items())
        def history(index):
            stamp = proofs[index].item.observed_at_ns
            return client.get(path + "/optical-history", params=params(restart, index) | {
                "interface": "GE1/0/1", "from_ns": str(stamp - 1), "before_ns": str(stamp + 1),
            }, headers=headers)
        assert history(0).json()["items"][0]["rx_dbm"] == -2.1
        assert history(1).json()["items"][0]["rx_dbm"] == -8.4
        raw_path = site.directory / "raw" / proofs[0].item.raw_locator
        original_raw = raw_path.read_bytes()
        with closing(site._open("dynamic")) as db:
            original_ports = db.execute("SELECT ports_json FROM switch_port_current WHERE device_id=? AND address_id=?",
                (devices[0], addresses[0])).fetchone()[0]
        if damage == "raw_missing":
            raw_path.unlink()
        elif damage == "raw_changed":
            raw_path.write_bytes(original_raw.replace(b"-2.10", b"-1.11"))
        elif damage == "history_source_changed":
            with closing(site._open("history", writable=True)) as db, db:
                db.execute("UPDATE collection_history_index SET source_id=? WHERE task_id=?",
                    (peer_source, proofs[0].item.task_id))
        elif damage.startswith("locator_"):
            with closing(site._open("history", writable=True)) as db, db:
                db.execute("UPDATE collection_history_index SET raw_locator=? WHERE task_id=?",
                    (None if damage == "locator_missing" else "switch_port_inventory/session-999999/1.raw",
                     proofs[0].item.task_id))
        else:
            changed = json.loads(original_ports)
            next(row for row in changed if row["interface_name"] == "GigabitEthernet1/0/1")["rx_power"] = "-1.11"
            with closing(site._open("dynamic", writable=True)) as db, db:
                db.execute("UPDATE switch_port_current SET ports_json=? WHERE device_id=? AND address_id=?",
                    (json.dumps(changed), devices[0], addresses[0]))
        try:
            damaged = {p: p.read_bytes() for p in site.directory.rglob("*") if p.is_file()}
            response = client.get(path, params=params(restart, 0), headers=headers)
            assert response.status_code == 503, response.text
            assert not trackside_verified(restart, 0)
            assert trackside_verified(restart, 1)
            assert trackside_verified(restart, 2)
            other = client.get(path, params=params(restart, 1), headers=headers)
            assert other.status_code == 200, other.text
            assert next(row for row in other.json()["items"] if row["interface_name"] == "GigabitEthernet1/0/1")["rx_power"] == "-8.40"
            assert history(1).json()["items"][0]["rx_dbm"] == -8.4
            if damage == "locator_missing":
                assert history(0).json()["items"] == []
            elif damage == "history_source_changed":
                assert history(0).status_code == 403
            elif damage.startswith(("raw_", "locator_")):
                assert history(0).status_code == 503
            else:
                assert history(0).json()["items"][0]["rx_dbm"] == -2.1
            assert all(p.read_bytes() == content for p, content in damaged.items())
        finally:
            if damage.startswith("raw_"):
                raw_path.write_bytes(original_raw)
            elif damage == "history_source_changed":
                with closing(site._open("history", writable=True)) as db, db:
                    db.execute("UPDATE collection_history_index SET source_id=? WHERE task_id=?",
                        (proofs[0].item.source_id, proofs[0].item.task_id))
            elif damage.startswith("locator_"):
                with closing(site._open("history", writable=True)) as db, db:
                    db.execute("UPDATE collection_history_index SET raw_locator=? WHERE task_id=?",
                        (proofs[0].item.raw_locator, proofs[0].item.task_id))
            else:
                with closing(site._open("dynamic", writable=True)) as db, db:
                    db.execute("UPDATE switch_port_current SET ports_json=? WHERE device_id=? AND address_id=?",
                        (original_ports, devices[0], addresses[0]))
        assert client.get(path, params=params(restart, 0), headers=headers).status_code == 200
    assert len(calls) == 6


@pytest.mark.parametrize("use_saved,vendor,failure_kind", [
    (False,"H3C","cli_error"),(True,"H3C","cli_error"),(True,"ZTE","cli_error"),
    (True,"H3C","empty_lldp"),(True,"H3C","empty_optical"),
    (True,"H3C","truncated_lldp"),(True,"H3C","mismatched_lldp"),(True,"H3C","partial_lldp_row"),
])
def test_ordinary_switch_port_selected_address_raw_current_readback_and_cancel(ordinary, monkeypatch, use_saved, vendor, failure_kind):
    f = ordinary
    site = f.site
    device = site.register_device("Ordinary switch", kind="switch")
    primary = site.register_management_address(device, "PRIMARY", "192.0.2.81")
    backup = site.register_management_address(device, "BACKUP", "192.0.2.82")
    monkeypatch.setattr(raw,"pin_persistent_windows_root",admission.pin_persistent_windows_root)
    monkeypatch.setattr(raw,"_reserve_persistent_v2_collector",admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(fixed,"pin_persistent_windows_root",admission.pin_persistent_windows_root)
    monkeypatch.setattr(fixed,"_reserve_persistent_v2_collector",admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    monkeypatch.setattr(ports,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    original = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *a,**kw: original(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    @contextmanager
    def external(*args):
        pytest.fail("ordinary switch port may not open external grant")
        yield
    monkeypatch.setattr(fixed,"_hold_native_grant",external)
    outputs=_zte_outputs() if vendor == "ZTE" else dict(zip(ports._COMMANDS,(_INTERFACE,_LLDP,_OPTICAL),strict=True))
    expected_rows=ports.parse_switch_port_outputs(outputs,vendor=vendor)
    expected_rx="-11.9" if vendor == "ZTE" else "-2.10"
    optical_port="xgei-0/1/1/2" if vendor == "ZTE" else "GigabitEthernet1/0/1"
    calls = []
    class Host:
        host = "192.0.2.82"
        def send_command_timing(self, command, **kw):
            calls.append(command)
            return outputs[command]
    host = Host()
    @contextmanager
    def session(slot, *, credential_provider, **kw):
        assert kw["vendor"] == vendor
        assert credential_provider(slot).slot == slot
        assert slot.approved_address == host.host
        yield host
        calls.append("closed")
    monkeypatch.setattr(fixed,"open_native_switch_ssh_session",session)
    budget = ResourceBudget()
    owner = ProductRuntimeSwitchPortCoordinator(f.runtime,"SWITCH_PORT_INVENTORY",budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    output=StringIO()
    def private(message):
        assert runtime_finite_private_command(message,coordinators={"SWITCH_PORT_INVENTORY":owner},site_id=site.site_id,
            launch_id=f.launch,running=lambda:True,output=output)
        return json.loads(output.getvalue().splitlines()[-1])
    def prepare(token,target=backup):
        return private({"command":"prepare-runtime-collection","operation":"switch-port-inventory","request_id":token,
            "site_id":str(site.site_id),"launch_id":f.launch,"device_id":str(device),"address_id":str(target)})
    assert prepare("a"*32,f.other_address)["status"]=="failed"
    assert prepare("f"*32)["status"]=="failed"  # unconfirmed vendor never issues H3C fallback
    assert not calls
    write_device_metadata(site,device,vendor=vendor,model=None,serial=None,expected_updated_at_ns=None)
    assert prepare("b"*32)["status"]=="prepared"
    scope=json.loads(output.getvalue().splitlines()[-1])["scope"]
    assert scope["role"]=="BACKUP" and scope["address"]==host.host
    if use_saved:
        from netconsole.backend import v2_product_ssh_credentials as local_ssh
        from netconsole.backend import v2_product_local_source as profile
        from hashlib import sha256
        vault={}
        def protect(payload,entropy):
            cipher=sha256(payload+entropy).digest(); vault[(cipher,entropy)]=payload
            return cipher
        def unprotect(cipher,entropy): return vault[(cipher,entropy)]
        monkeypatch.setattr(local_ssh,"protect_windows_data",protect)
        monkeypatch.setattr(local_ssh,"unprotect_windows_data",unprotect)
        monkeypatch.setattr(local_ssh,"_protected_profile",profile._protected_profile)
        monkeypatch.setattr(local_ssh,"_write_marker_handle",lambda p,b:p.write_bytes(b))
        store=local_ssh.ProductSshCredentialStore(f.runtime)
        store.save(device,backup,local_ssh.SshConfiguration(22,"fixture","synthetic"))
        selected=store.status(device,backup)
        def saved(**fields):
            message={"command":"local-ssh-use-prepared","operation":"switch-port-inventory",
                "request_id":"b"*32,"scope":scope,"scope_key":selected["scope_key"],
                "site_id":str(site.site_id),"launch_id":f.launch,"device_id":str(device),"address_id":str(backup),**fields}
            assert local_ssh.local_ssh_private_command(message,store=store,coordinators={"SWITCH_PORT_INVENTORY":owner},
                site_id=site.site_id,launch_id=f.launch,running=lambda:True,output=output)
            return json.loads(output.getvalue().splitlines()[-1])
        assert saved(scope_key="0"*64)["status"]=="failed"
        assert saved(address_id=str(primary))["status"]=="failed"
        assert saved()["status"]=="accepted"
        assert saved()["status"]=="failed"
    else:
        assert private({"command":"provide-switch-port-inventory-credential","request_id":"b"*32,
            "scope":scope,"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
    assert not calls and "synthetic" not in output.getvalue()
    @contextmanager
    def live_scope(enrollment, **kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    with f.runtime.hold_site() as (native_site, _, __):
        qualify_runtime_switch_port(native_site)
    scope={"site_id":str(site.site_id),"launch_id":f.launch}
    query={"site_id":str(site.site_id),"requested_launch_id":f.launch}
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token="b"*32,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"SWITCH_PORT_INVENTORY":owner}) as app:
        path="/api/v2/integer/catalog/switch-port-inventory"
        params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"device_id":str(device),"address_id":str(backup)}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        with TestClient(app) as client:
            status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            assert status["owners"]["switch_port_inventory"]["configured"] is True
            assert client.post(path+"/collect",params=params,headers=headers).status_code==403
            assert client.post(path+"/collect",params=params|{"address_id":str(primary)},
                headers=headers|{"x-netconsole-switch-port-request":"b"*32}).status_code==403
            assert not calls
            result=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-switch-port-request":"b"*32})
            assert result.status_code==200,result.text
            assert result.json()["status"]=="observed" and result.json()["count"]==len(expected_rows)
            proof=owner.read_collection_evidence(int(result.json()["task_id"]))
            assert [item["output"] for item in json.loads(proof.payload)["commands"]]==list(outputs.values()) and proof.task.state=="COMPLETED"
            task_id=str(result.json()["task_id"])
            snapshot=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
            run=snapshot["other_runs"][0]
            assert run["owner"]=="switch_port_inventory" and run["identity_origin"]=="HOST_BOUND_SESSION"
            assert run["tasks"][0]["operation"]=="SWITCH_PORT_INVENTORY" and str(run["tasks"][0]["task_id"])==task_id
            exact=client.get(f"/api/v2/integer/collection-tasks/{task_id}",params=query,headers=headers)
            assert exact.status_code==200 and exact.json()["state"]=="COMPLETED"
            history=client.get("/api/v2/integer/collection-history",params={**query,"operation":"SWITCH_PORT_INVENTORY",
                "device_id":str(device),"address_id":str(backup)},headers=headers)
            assert history.status_code==200 and str(history.json()["items"][0]["task_id"])==task_id
            response=client.get(f"/api/v2/integer/collection-history/{task_id}/raw",params=query,headers=headers)
            assert response.status_code==200 and response.content==proof.payload
            current=client.get(path,params=params,headers=headers).json()
            assert next(row for row in current["items"] if row["interface_name"]==optical_port)["rx_power"]==expected_rx
            assert int(current["observed_at_ns"])==proof.item.observed_at_ns
            assert client.get(path,params=params|{"address_id":str(primary)},headers=headers).json()["status"]=="absent"
            assert owner.task_snapshot()["tasks"][0]["operation"]=="SWITCH_PORT_INVENTORY"
            view = _ReadOnlySite(site.directory, site.site_id, Event())
            previous = read_switch_port_current(view, device_id=device, address_id=backup)
            view.closed.set()
            changed_command = next(reversed(outputs))
            complete_outputs = outputs | {changed_command: outputs[changed_command] + "\n"}
            commit_finish = collection_tasks._commit_collection_finish
            injected = []

            def fail_after_terminal_writes(db, task_site, task, **terminal):
                commit_finish(db, task_site, task, **terminal)
                if task.operation == "SWITCH_PORT_INVENTORY" and terminal["outcome"] == "OBSERVED":
                    assert calls[-1] == "closed"
                    injected.append(task.task_id)
                    raise sqlite3.OperationalError("injected switch port terminal write failure")

            with monkeypatch.context() as fault:
                fault.setattr(collection_tasks, "_commit_collection_finish", fail_after_terminal_writes)
                fault.setitem(outputs, changed_command, complete_outputs[changed_command])
                dispatch = "0123456789abcdef" * 2
                prepared = prepare(dispatch)
                assert prepared["status"] == "prepared"
                assert private({"command": "provide-switch-port-inventory-credential", "request_id": dispatch,
                    "scope": prepared["scope"], "port": 22, "username": "fixture", "password": "synthetic"})["status"] == "accepted"
                rolled_back = client.post(path + "/collect", params=params,
                    headers=headers | {"x-netconsole-switch-port-request": dispatch})
                assert rolled_back.status_code == 200 and rolled_back.json()["status"] == "raw_only", rolled_back.text

            fault_task = int(rolled_back.json()["task_id"])
            assert injected == [fault_task]
            retained = owner.read_collection_evidence(fault_task)
            assert [item["output"] for item in json.loads(retained.payload)["commands"]] == list(complete_outputs.values())
            assert retained.task.state == retained.item.outcome == "RAW_ONLY"
            assert retained.item.fact_count is None
            cold_fault_view = _ReadOnlySite(site.directory, site.site_id, Event())
            try:
                assert read_switch_port_current(cold_fault_view, device_id=device, address_id=backup) == previous
                with closing(cold_fault_view._open("history")) as db:
                    assert db.execute("SELECT task_id FROM switch_port_facts").fetchall() == [(int(task_id),)]
                    assert db.execute("SELECT outcome,raw_receipt_sha256 FROM collection_history_index WHERE task_id=?",
                        (fault_task,)).fetchone() == ("RAW_ONLY", retained.item.raw_receipt_sha256)
            finally:
                cold_fault_view.closed.set()
            previous_output=list(outputs.values())[0]
            if failure_kind == "cli_error":
                outputs[list(outputs)[1]]="% Unrecognized command"
                failed_outputs=[previous_output,"% Unrecognized command"]
            elif failure_kind in {"truncated_lldp","mismatched_lldp","partial_lldp_row"}:
                outputs[ports._COMMANDS[1]]={
                    "truncated_lldp":_FRAMED_LLDP.rsplit("<SW>",1)[0],
                    "mismatched_lldp":_FRAMED_LLDP.rsplit("<SW>",1)[0]+"<OTHER>\n",
                    "partial_lldp_row":_FRAMED_LLDP.replace("192.0.2.20\n","192.0.2.20\nGE1/0/2 SECOND-NEIGHBOR\n"),
                }[failure_kind]
                failed_outputs=list(outputs.values())
            else:
                outputs[ports._COMMANDS[1 if failure_kind == "empty_lldp" else 2]]=" \r\n\t"
                failed_outputs=list(outputs.values())
            next_scope=prepare("c"*32)["scope"]
            assert private({"command":"provide-switch-port-inventory-credential","request_id":"c"*32,
                "scope":next_scope,"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
            failed=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-switch-port-request":"c"*32})
            assert failed.status_code==200 and failed.json()["status"]=="raw_only"
            evidence=owner.read_collection_evidence(int(failed.json()["task_id"]))
            assert [item["output"] for item in json.loads(evidence.payload)["commands"]]==failed_outputs and evidence.task.state=="RAW_ONLY"
            assert client.get(path,params=params,headers=headers).json()==current
            assert next(row for row in client.get(path,params=params,headers=headers).json()["items"] if row["interface_name"]==optical_port)["rx_power"]==expected_rx
            # The retained Raw/index alone cannot certify corrupted business Facts.
            with closing(site._open("history",writable=True)) as db,db:
                db.execute("UPDATE switch_port_facts SET ports_json='[]' WHERE task_id=?",(task_id,))
            with pytest.raises(ValueError,match="immutable Facts differ"):
                owner.read_collection_evidence(int(task_id))
            assert client.get(path,params=params,headers=headers).status_code==503
            assert prepare("d"*32,primary)["scope"]["role"]=="PRIMARY"
            assert private({"command":"cancel-runtime-collection","operation":"switch-port-inventory","request_id":"d"*32,
                "site_id":str(site.site_id),"launch_id":f.launch})["status"]=="cancelled"
            assert owner.task_snapshot()["tasks"][0]["state"]=="CANCELLED"
            stop=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
            assert stop.status_code==200 and stop.json()["owners"]["switch_port_inventory"]["drain"]=="DRAINED"
    assert owner.shutdown_drained
    from netconsole.repositories.v2_persistent_collection_tasks import read_exact_persisted_task_raw
    cold=_ReadOnlySite(site.directory,site.site_id,Event())
    try:
        item,preserved=read_exact_persisted_task_raw(cold,evidence.item.task_id,evidence.item.session_id,evidence.item.raw_receipt_sha256)
        assert item.outcome=="RAW_ONLY" and preserved==evidence.payload
    finally:
        cold.closed.set()


@pytest.mark.parametrize("domain,table",[("dynamic","switch_port_current"),("history","switch_port_facts")])
def test_runtime_switch_port_capability_requires_actual_schemas(ordinary,domain,table):
    site=ordinary.site
    qualify_runtime_switch_port(site)
    with closing(site._open(domain,writable=True)) as db,db:
        db.execute(f"DROP TABLE {table}")
    with pytest.raises(ValueError):
        qualify_runtime_switch_port(site)


@pytest.mark.parametrize("stop_first", [False,True])
def test_two_selected_switches_share_finite_scheduler_and_exact_task_ownership(ordinary, monkeypatch, stop_first, request):
    from concurrent.futures import ThreadPoolExecutor
    import socket
    from threading import Lock

    import netmiko

    from netconsole.application.rail_transit import v2_switch_host_session as host_session

    f=ordinary;site=f.site
    device_a,device_b=(site.register_device(name,kind="switch") for name in ("Switch A","Switch B"))
    for device in (device_a, device_b):
        write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    a=site.register_management_address(device_a,"PRIMARY","192.0.2.81")
    alternate=site.register_management_address(device_a,"BACKUP","192.0.2.82")
    b=site.register_management_address(device_b,"PRIMARY","192.0.2.83")
    for module in (raw,fixed):
        monkeypatch.setattr(module,"pin_persistent_windows_root",admission.pin_persistent_windows_root)
        monkeypatch.setattr(module,"_reserve_persistent_v2_collector",admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    monkeypatch.setattr(ports,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    monkeypatch.setattr(host_session, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    original=raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *args,**kwargs:original(*args,**kwargs,write_and_flush=lambda p,data:p.write_bytes(data)))
    outputs=dict(zip(ports._COMMANDS,(_INTERFACE,_LLDP,_OPTICAL),strict=True))
    both=Event();release=Event();opened=set();closed=set();lock=Lock()
    sockets = []

    def connect(endpoint, *, timeout):
        assert endpoint in {("192.0.2.81", 22), ("192.0.2.83", 22)} and timeout > 0
        owned, peer = socket.socketpair()
        peer.settimeout(1)
        with lock:
            sockets.append((owned, peer))
        return owned

    def cleanup_sockets():
        for owned, peer in sockets:
            owned.close()
            peer.close()

    request.addfinalizer(cleanup_sockets)

    class Host:
        RETURN = "\n"
        protocol = "ssh"

        def __init__(self, *, host, sock, **_options):
            self.host = host
            self.sock = sock

        def establish_connection(self):
            assert self.sock.fileno() != -1

        def write_channel(self, _text):
            pass

        def session_preparation(self):
            pass

        def clear_buffer(self, *, backoff):
            assert not backoff

        def disconnect(self):
            assert self.sock.fileno() == -1
            with lock:
                closed.add(self.host)

        def send_command_timing(self,command,**kwargs):
            if command==ports._COMMANDS[0]:
                with lock:
                    opened.add(self.host)
                    if len(opened)==2:both.set()
                assert release.wait(8)
            return outputs[command]
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(netmiko, "ConnectHandler", Host)
    assert not (site.directory / "raw" / "switch_lldp").exists()
    budget=ResourceBudget()
    owner=ProductRuntimeSwitchPortCoordinator(f.runtime,"SWITCH_PORT_INVENTORY",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    output=StringIO()
    def private(message):
        assert runtime_finite_private_command(message,coordinators={"SWITCH_PORT_INVENTORY":owner},site_id=site.site_id,launch_id=f.launch,running=lambda:True,output=output)
        return json.loads(output.getvalue().splitlines()[-1])
    def prepare(token,device,address):
        return private({"command":"prepare-runtime-collection","operation":"switch-port-inventory","request_id":token,
            "site_id":str(site.site_id),"launch_id":f.launch,"device_id":str(device),"address_id":str(address)})
    for token,device,address in (("a"*32,device_a,a),("b"*32,device_b,b)):
        result=prepare(token,device,address)
        assert result["status"]=="prepared",result
        assert private({"command":"provide-switch-port-inventory-credential","request_id":token,
            "scope":result["scope"],"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
    assert prepare("c"*32,device_a,alternate)["status"]=="failed"
    @contextmanager
    def live_scope(enrollment,**kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        try:yield view
        finally:view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    query={"site_id":str(site.site_id),"requested_launch_id":f.launch}
    scope={"site_id":str(site.site_id),"launch_id":f.launch}
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token="b"*32,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"SWITCH_PORT_INVENTORY":owner}) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as workers:
        path="/api/v2/integer/catalog/switch-port-inventory"
        futures=[workers.submit(client.post,path+"/collect",params=query|{"device_id":str(device),"address_id":str(address)},
                     headers=headers|{"x-netconsole-switch-port-request":token}) for token,device,address in (("a"*32,device_a,a),("b"*32,device_b,b))]
        try:
            assert both.wait(6),"distinct native switch devices did not overlap"
            ready=client.get("/api/v2/integer/ready",headers=headers).json()
            assert ready["collection_finite_budget"]["dispatched_slots"]==2
            snapshot=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
            active=snapshot["switch_port_tasks"]
            assert len(active)==2 and all(row["state"]=="RUNNING" and row["individual_cancel_available"] for row in active),active
            assert len({row["session_id"] for row in active})==2
            if stop_first:
                first_owner=owner.exact_dispatch_owner(device_a,a,"a"*32)
                target=next(row for row in active if row["task_id"]==first_owner.last_task_id)
                stop_query=query|{"device_id":str(device_a),"address_id":str(a)}
                stop_headers=headers|{"x-netconsole-switch-port-request":"a"*32}
                assert client.post(path+"/collect/stop",params=stop_query,headers=headers).status_code==403
                assert client.post(path+"/collect/stop",params=stop_query|{"address_id":str(alternate)},headers=stop_headers).status_code==403
                assert client.post(path+"/collect/stop",params=stop_query,headers=headers|{"x-netconsole-switch-port-request":"b"*32}).status_code==403
                cancelled=client.post(path+"/collect/stop",params=stop_query,headers=stop_headers)
                assert cancelled.status_code==202 and cancelled.json()["drain"]=="DRAIN_PENDING",cancelled.text
                assert str(cancelled.json()["task_id"])==str(target["task_id"])
                assert str(cancelled.json()["session_id"])==str(target["session_id"])
                assert not owner.exact_dispatch_owner(device_b,b,"b"*32)._stop.is_set()
        finally:release.set()
        results=[future.result(timeout=8) for future in futures]
        assert results[1].status_code==200 and results[1].json()["status"]=="observed",results[1].text
        evidence=owner.read_collection_evidence(int(results[1].json()["task_id"]))
        assert evidence.task.state=="COMPLETED" and evidence.item.fact_count==2 and evidence.payload
        if stop_first:
            first_owner=owner.exact_dispatch_owner(device_a,a,"a"*32)
            stopped=first_owner.task_snapshot()["tasks"][0]
            assert stopped["state"]=="RAW_ONLY",stopped
            proof=first_owner.read_collection_evidence(first_owner.last_task_id)
            assert proof.task.state=="RAW_ONLY" and proof.item.outcome=="RAW_ONLY" and proof.item.fact_count is None
            assert proof.item.address_id==a and proof.item.device_id==device_a and proof.payload
            cold=client.get(f"/api/v2/integer/collection-history/{first_owner.last_task_id}/raw",params=query,headers=headers)
            assert cold.status_code==200 and cold.content==proof.payload
            drained=client.post(path+"/collect/stop",params=stop_query,headers=stop_headers)
            assert drained.status_code==200 and drained.json()["drain"]=="DRAINED"
            assert drained.json()["state"]==stopped["state"]
            assert str(drained.json()["task_id"])==str(first_owner.last_task_id)
            assert drained.json()["raw_receipt_sha256"]==proof.item.raw_receipt_sha256
            raw_path=site.directory/"raw"/proof.item.raw_locator
            raw_path.write_bytes(b"modified synthetic switch Raw")
            try:
                unavailable=client.post(path+"/collect/stop",params=stop_query,headers=stop_headers)
                assert unavailable.status_code==200 and unavailable.json()["state"]==stopped["state"]
                assert unavailable.json()["raw_receipt_sha256"] is None
            finally:
                raw_path.write_bytes(proof.payload)
        else:
            assert results[0].status_code==200 and results[0].json()["status"]=="observed",results[0].text
            evidence=owner.read_collection_evidence(int(results[0].json()["task_id"]))
            assert evidence.task.state=="COMPLETED" and evidence.item.fact_count==2 and evidence.payload
        assert closed==opened=={"192.0.2.81","192.0.2.83"}
        assert len(sockets) == 2 and all(owned.fileno() == -1 and peer.recv(1) == b"" for owned, peer in sockets)
        assert not (site.directory / "raw" / "switch_lldp").exists()
        ready=client.get("/api/v2/integer/ready",headers=headers).json()
        assert ready["collection_finite_budget"]["dispatched_slots"]==0
        assert ready["collection_finite_budget"]["reserved_raw_bytes"]==0
        assert f.runtime.collector_guard_drained
        assert prepare("d"*32,device_a,alternate)["status"]=="prepared"
        assert owner.cancel("d"*32)


def test_native_switch_port_cold_current_refuses_raw_only_projection_after_index_boundary(ordinary,monkeypatch):
    """A confirmed Raw pair and projected Facts are not terminal task proof."""
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task,read_collection_history_task,read_collection_raw_evidence
    f=ordinary;site=f.site
    device=site.register_device("Switch at interruption",kind="switch")
    address=site.register_management_address(device,"PRIMARY","192.0.2.81")
    backup=site.register_management_address(device,"BACKUP","192.0.2.82")
    write_device_metadata(site,device,vendor="H3C",model=None,serial=None,expected_updated_at_ns=None)
    for module in (raw,fixed):
        monkeypatch.setattr(module,"pin_persistent_windows_root",admission.pin_persistent_windows_root)
        monkeypatch.setattr(module,"_reserve_persistent_v2_collector",admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    monkeypatch.setattr(ports,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    original=raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *a,**kw:original(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    class Host:
        def __init__(self,address):
            self.host=address

        def send_command_timing(self,command,**kw):
            optical=_OPTICAL if self.host=="192.0.2.81" else _OPTICAL.replace("-2.10","-8.40")
            return dict(zip(ports._COMMANDS,(_INTERFACE,_LLDP,optical),strict=True))[command]
    @contextmanager
    def session(slot,*,credential_provider,**kw):
        assert credential_provider(slot).slot==slot
        yield Host(slot.approved_address)
    monkeypatch.setattr(fixed,"open_native_switch_ssh_session",session)
    @contextmanager
    def live_scope(enrollment,**kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        try:yield view
        finally:view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    budget=ResourceBudget()
    def new_owner(runtime):
        return ProductRuntimeSwitchPortCoordinator(runtime,"SWITCH_PORT_INVENTORY",budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    owner=new_owner(f.runtime)
    out=StringIO()
    def private(message):
        assert runtime_finite_private_command(message,coordinators={"SWITCH_PORT_INVENTORY":owner},
            site_id=site.site_id,launch_id=f.launch,running=lambda:True,output=out)
        return json.loads(out.getvalue().splitlines()[-1])
    def prepare(token,address_id=address):
        scope=owner.prepare(device,address_id,token)
        assert private({"command":"provide-switch-port-inventory-credential","request_id":token,"scope":scope,
            "port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
    path="/api/v2/integer/catalog/switch-port-inventory"
    params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"device_id":str(device),"address_id":str(address)}
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    def open_app(runtime,coord):
        return product.open_v2_persistent_catalog(runtime.enrollment,session_token="b"*32,launch_id=runtime.launch_id,
            live_static_enrollment=runtime.live_static_enrollment,runtime_admission=runtime,
            runtime_finite_owners={"SWITCH_PORT_INVENTORY":coord})
    prepare("b"*32)
    with open_app(f.runtime,owner) as app,TestClient(app) as client:
        first=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-switch-port-request":"b"*32})
        assert first.status_code==200 and first.json()["status"]=="observed"
        first_task=int(first.json()["task_id"])
        prepare("f"*32,backup)
        backup_capture=client.post(path+"/collect",params=params|{"address_id":str(backup)},
            headers=headers|{"x-netconsole-switch-port-request":"f"*32})
        assert backup_capture.status_code==200 and backup_capture.json()["status"]=="observed",backup_capture.text
        backup_task=int(backup_capture.json()["task_id"])
        with f.runtime.hold_site() as (native_site,_,__):
            first_proof=read_collection_raw_evidence(native_site,first_task)
            backup_proof=read_collection_raw_evidence(native_site,backup_task)
        assert client.get(path,params=params,headers=headers).json()["status"]=="observed"
        # Simulate interruption after the actual durable Dynamic+Facts commit,
        # before the owner can acknowledge the projection. Native handling
        # seals the original Raw as RAW_ONLY, not a completed observation.
        publish = fixed.publish_approved_switch_ports

        def commit_then_fail(projection, *, admission, stop):
            with raw._reserve_persistent_v2_collector(
                projection.reservation, approved_static_file_id=projection.static_file_id,
            ) as reserved:
                assert publish_switch_port_snapshot(
                    reserved, task_id=admission.task_id, session_id=admission.session_id,
                    device_id=admission.device_id, address_id=admission.address_id,
                    source_id=admission.source_id, generation_id=admission.generation_id,
                    observed_at_ns=projection.observed_at_ns, evidence=projection.raw_sha256,
                    ports=list(projection.ports),
                ) == 2
            raise OSError("injected post-projection shutdown")
        monkeypatch.setattr(fixed,"publish_approved_switch_ports",commit_then_fail)
        prepare("c"*32)
        second=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-switch-port-request":"c"*32})
        assert second.status_code==200 and second.json()["status"]=="raw_only"
        failed_task=int(second.json()["task_id"])
        with f.runtime.hold_site() as (native_site,_,__):
            assert read_collection_task(native_site,failed_task).state=="RAW_ONLY"
            assert read_collection_history_task(native_site,failed_task).outcome=="RAW_ONLY"
        with closing(site._open("history")) as db:
            assert db.execute("SELECT count(*) FROM switch_port_facts WHERE task_id=?",(failed_task,)).fetchone()==(1,)
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("DELETE FROM management_addresses WHERE address_id=?",(backup,))
    # Fresh native runtime owns no hot finite result. Exact stored Raw and
    # Facts survive, but cannot masquerade as a completed dynamic snapshot.
    restart=admission.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"d"*32)
    cold=new_owner(restart)
    before={p:p.read_bytes() for p in site.directory.rglob("*") if p.is_file()}
    with open_app(restart,cold) as app,TestClient(app) as client:
        result=client.get(path,params=params|{"requested_launch_id":restart.launch_id},headers=headers)
        assert result.status_code==503,result.text
        selected=first_proof[0]
        history_query={"site_id":str(site.site_id),"requested_launch_id":restart.launch_id,
                       "session_id":str(selected.session_id),"receipt_sha256":selected.raw_receipt_sha256}
        selected_path=f"/api/v2/integer/tasks/history/{first_task}/switch-port-facts"
        history_response=client.get(selected_path,params=history_query,headers=headers)
        assert history_response.status_code==200,history_response.text
        report=history_response.json()
        assert report["evidence"]=="NATIVE_RAW_REPARSED_COMMITTED_FACTS" and len(report["items"])==2
        history=client.get("/api/v2/integer/collection-history",params=params|{
            "requested_launch_id":restart.launch_id,"operation":"SWITCH_PORT_INVENTORY","limit":"1",
        },headers=headers)
        assert history.status_code==200 and history.json()["items"]==[] and history.json()["next_cursor"] is None,history.text
        history_list="/api/v2/integer/tasks/history"
        list_query={
            "site_id":str(site.site_id),"requested_launch_id":restart.launch_id,
            "operation":"SWITCH_PORT_INVENTORY","device_id":str(device),"limit":"50",
        }
        persisted_history=client.get(history_list,params=list_query,headers=headers)
        assert persisted_history.status_code==200,persisted_history.text
        rows=persisted_history.json()["items"]
        assert [(int(row["task_id"]),row["state"],int(row["address_id"]),row["role"]) for row in rows]==[
            (failed_task,"RAW_ONLY",address,"PRIMARY"),(backup_task,"COMPLETED",backup,"BACKUP"),
            (first_task,"COMPLETED",address,"PRIMARY"),
        ]
        assert rows[1]["current_address"] is None and int(rows[1]["device_id"])==device
        exact_backup=list_query|{"address_id":str(backup),"role":"BACKUP","limit":"1"}
        empty=client.get(history_list,params=exact_backup,headers=headers)
        assert empty.status_code==200 and empty.json()["items"]==[] and empty.json()["next_cursor"] is not None,empty.text
        next_page=client.get(history_list,params=exact_backup|{"before_session_id":str(empty.json()["next_cursor"])},headers=headers)
        assert next_page.status_code==200 and next_page.json()["items"]==[rows[1]],next_page.text
        wrong_role=client.get(history_list,params=list_query|{"address_id":str(backup),"role":"PRIMARY"},headers=headers)
        assert wrong_role.status_code==200 and wrong_role.json()["items"]==[],wrong_role.text
        backup_query=history_query|{"session_id":str(rows[1]["session_id"]),"receipt_sha256":rows[1]["raw_receipt_sha256"]}
        backup_path=f"{history_list}/{backup_task}"
        backup_facts=client.get(backup_path+"/switch-port-facts",params=backup_query,headers=headers)
        assert backup_facts.status_code==200,backup_facts.text
        assert backup_facts.headers["cache-control"] == "no-store"
        assert backup_facts.headers["content-type"] == "application/json"
        assert int(backup_facts.headers["content-length"]) == len(backup_facts.content)
        assert backup_facts.headers["x-content-sha256"] == sha256(backup_facts.content).hexdigest()
        assert backup_facts.headers["x-netconsole-raw-receipt-sha256"] == backup_proof[0].raw_receipt_sha256
        backup_report=backup_facts.json()
        assert backup_report["captured_address"]=="192.0.2.82" and backup_report["role"]=="BACKUP"
        assert int(backup_report["address_id"])==backup and int(backup_report["device_id"])==device
        assert any(row.get("rx_power")=="-8.40" for row in backup_report["items"])
        raw_response=client.get(backup_path+"/raw",params=backup_query,headers=headers)
        assert raw_response.status_code==200 and raw_response.content==backup_proof[1],raw_response.text
        assert raw_response.headers["x-netconsole-raw-receipt-sha256"]==backup_proof[0].raw_receipt_sha256
        for suffix in ("/raw","/switch-port-facts"):
            for mismatched in ({"session_id":history_query["session_id"]},{"receipt_sha256":history_query["receipt_sha256"]}):
                assert client.get(backup_path+suffix,params=backup_query|mismatched,headers=headers).status_code==409
        from netconsole.repositories.v2_persistent_switch_ports import read_switch_port_facts
        with restart.hold_site() as (native_site,_,__):
            assert report["items"]==read_switch_port_facts(native_site,task_id=first_task)["items"]
            failed_index=read_collection_history_task(native_site,failed_task)
        assert client.get(selected_path,params=history_query).status_code==401
        assert client.get(selected_path,params=history_query|{"session_id":str(failed_index.session_id)},headers=headers).status_code==409
        assert client.get(selected_path,params=history_query|{"requested_launch_id":f.launch},headers=headers).status_code==409
        assert client.get(f"/api/v2/integer/tasks/history/{failed_task}/switch-port-facts",params=history_query|{"session_id":str(failed_index.session_id),"receipt_sha256":failed_index.raw_receipt_sha256},headers=headers).status_code==409
        assert all(path.read_bytes()==value for path,value in before.items())
        with closing(site._open("history",writable=True)) as db,db:
            original_ports=db.execute("SELECT ports_json FROM switch_port_facts WHERE task_id=?",(first_task,)).fetchone()[0]
            db.execute("UPDATE switch_port_facts SET ports_json='[]' WHERE task_id=?",(first_task,))
        try:
            assert client.get(selected_path,params=history_query,headers=headers).status_code==409
        finally:
            with closing(site._open("history",writable=True)) as db,db:
                db.execute("UPDATE switch_port_facts SET ports_json=? WHERE task_id=?",(original_ports,first_task))
        with restart.hold_site() as (native_site,_,__):
            assert read_collection_raw_evidence(native_site,first_task)==first_proof
            retained=read_collection_raw_evidence(native_site,failed_task)
            assert retained[0].outcome=="RAW_ONLY" and retained[1]
    # No automatic repair or deletion. A later explicitly invoked successful
    # native capture may publish a new confirmed Current in the ordinary way.
    monkeypatch.setattr(fixed,"publish_approved_switch_ports",publish)
    final=admission.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"e"*32)
    recovered=new_owner(final)
    selected=recovered.prepare(device,address,"d"*32)
    recovered.provide("d"*32,selected,22,"fixture","synthetic")
    query=params|{"requested_launch_id":final.launch_id}
    with open_app(final,recovered) as app,TestClient(app) as client:
        third=client.post(path+"/collect",params=query,headers=headers|{"x-netconsole-switch-port-request":"d"*32})
        assert third.status_code==200 and third.json()["status"]=="observed",third.text
        assert client.get(path,params=query,headers=headers).json()["status"]=="observed"
        with final.hold_site() as (native_site,_,__):
            assert read_collection_raw_evidence(native_site,first_task)==first_proof
            assert read_collection_raw_evidence(native_site,failed_task)==retained
    assert site.retire_device(device)
    retired_runtime=admission.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"f"*32)
    with open_app(retired_runtime,new_owner(retired_runtime)) as app,TestClient(app) as client:
        retired_list=client.get(history_list,params=list_query|{"requested_launch_id":retired_runtime.launch_id},headers=headers)
        assert retired_list.status_code==200,retired_list.text
        assert rows[1] in retired_list.json()["items"]
        retained_raw=client.get(backup_path+"/raw",params=backup_query|{"requested_launch_id":retired_runtime.launch_id},headers=headers)
        assert retained_raw.status_code==200 and retained_raw.content==backup_proof[1],retained_raw.text


@pytest.mark.parametrize("fallback_committed", [False, True])
@pytest.mark.parametrize("outcome", ["RAW_ONLY", "FAILED", "CANCELLED"])
def test_switch_port_recovers_original_closed_task(ordinary, monkeypatch, fallback_committed, outcome):
    site = ordinary.site
    device = site.register_device("Switch terminal retry", kind="switch")
    address = site.register_management_address(device, "PRIMARY", "192.0.2.81")
    backup = site.register_management_address(device, "BACKUP", "192.0.2.82")
    write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    original_publish = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: original_publish(
        *args, **kwargs, write_and_flush=lambda path, body: path.write_bytes(body),
    ))
    outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    ssh = []
    inject_read_failure = False

    class Host:
        host = "192.0.2.81"

        def send_command_timing(self, command, **kwargs):
            ssh.append(command)
            if inject_read_failure and outcome != "RAW_ONLY":
                if outcome == "CANCELLED":
                    self.stop.set()
                raise OSError("injected failure before a command reply")
            return outputs[command]

    @contextmanager
    def session(slot, *, credential_provider, stop, **kwargs):
        assert credential_provider(slot).slot == slot
        ssh.append(("open", slot.session_id))
        try:
            host = Host()
            host.stop = stop
            yield host
        finally:
            ssh.append(("closed", slot.session_id))

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(fixed, "open_native_switch_ssh_session", session)
    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    owner = ProductRuntimeSwitchPortCoordinator(ordinary.runtime, "SWITCH_PORT_INVENTORY", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    path = "/api/v2/integer/catalog/switch-port-inventory"
    params = {"site_id": str(site.site_id), "requested_launch_id": ordinary.launch,
              "device_id": str(device), "address_id": str(address)}
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}

    def prepare(token):
        scope = owner.prepare(device, address, token)
        owner.provide(token, scope, 22, "fixture", "synthetic")
        return headers | {"x-netconsole-switch-port-request": token}

    with product.open_v2_persistent_catalog(
        ordinary.runtime.enrollment, session_token="b" * 32, launch_id=ordinary.launch,
        live_static_enrollment=ordinary.runtime.live_static_enrollment, runtime_admission=ordinary.runtime,
        runtime_finite_owners={"SWITCH_PORT_INVENTORY": owner},
    ) as app, TestClient(app) as client:
        first = client.post(path + "/collect", params=params, headers=prepare("b" * 32))
        assert first.status_code == 200 and first.json()["status"] == "observed", first.text
        previous = client.get(path, params=params, headers=headers).json()
        assert previous["status"] == "observed"
        commit = collection_tasks._commit_collection_finish
        original_finish = fixed.finish_collection_task
        fault_active = True
        terminal_writes = []

        def interrupt(db, task_site, task, **terminal):
            commit(db, task_site, task, **terminal)
            if terminal["outcome"] == outcome:
                terminal_writes.append((task.task_id, terminal["completed"]))
            if terminal["outcome"] == "OBSERVED" or (
                terminal["outcome"] == outcome and fault_active and not fallback_committed
            ):
                raise sqlite3.OperationalError("injected interruption before terminal commit")

        def interrupt_ack(*args, **kwargs):
            result = original_finish(*args, **kwargs)
            if kwargs["outcome"] == outcome and fault_active and fallback_committed:
                raise OSError("injected interruption after terminal commit")
            return result

        monkeypatch.setattr(collection_tasks, "_commit_collection_finish", interrupt)
        monkeypatch.setattr(fixed, "finish_collection_task", interrupt_ack)
        inject_read_failure = True
        exact_headers = prepare("c" * 32)
        failed = client.post(path + "/collect", params=params, headers=exact_headers)
        assert failed.status_code == 503, failed.text
        exact_owner = owner.exact_dispatch_owner(device, address, "c" * 32)
        item = exact_owner._drain_admission()
        commands = list(outputs) if outcome == "RAW_ONLY" else [next(iter(outputs))]
        assert ssh[-(len(commands) + 2):] == [("open", item.session_id), *commands, ("closed", item.session_id)]
        ssh_before = ssh.copy()
        assert not ordinary.runtime.collector_guard_drained
        scheduler, lease_key = exact_owner._parked_scheduler
        assert scheduler.owns_parked_device(lease_key, exact_owner)
        recover = path + "/collect/recover"
        assert client.post(recover, params=params, headers=headers).status_code == 403
        assert client.post(recover, params=params | {"address_id": str(backup)}, headers=exact_headers).status_code == 403
        assert client.post(recover, params=params, headers=headers | {
            "x-netconsole-switch-port-request": "d" * 32,
        }).status_code == 403
        assert client.get(path, params=params, headers=headers).status_code == 503
        with ordinary.runtime.hold_site() as (active_site, _, __):
            task = collection_tasks.read_collection_task(active_site, item.task_id)
        assert task.state == (outcome if fallback_committed else "RUNNING")
        [(written_task, attempted_at_ns)] = terminal_writes
        assert written_task == item.task_id
        fault_active = False
        raw_path = site.directory / "raw" / "switch_port_inventory" / f"session-{item.session_id}" / "1.raw"
        original_raw = raw_path.read_bytes()
        original_receipt = raw_path.with_suffix(".receipt").read_bytes()
        assert bool(original_raw) == bool(original_receipt) == (outcome == "RAW_ONLY")
        raw_path.write_bytes(original_raw + b"tampered fixture")
        try:
            denied = client.post(recover, params=params, headers=exact_headers)
            assert denied.json()["status"] == "unconfirmed", denied.text
            assert terminal_writes == [(item.task_id, attempted_at_ns)]
            assert scheduler.owns_parked_device(lease_key, exact_owner)
        finally:
            raw_path.write_bytes(original_raw)
        for _ in range(2):
            recovered = client.post(recover, params=params, headers=exact_headers)
            assert recovered.json()["status"] == "drained", recovered.text
        assert [task_id for task_id, _ in terminal_writes] == [item.task_id] * (1 if fallback_committed else 2)
        assert ssh == ssh_before
        assert not scheduler.owns_parked_device(lease_key, exact_owner)
        assert ordinary.runtime.collector_guard_drained
        assert client.get(path, params=params, headers=headers).json() == previous
        with ordinary.runtime.hold_site() as (active_site, _, __):
            task = collection_tasks.read_collection_task(active_site, item.task_id)
            history = collection_tasks.read_collection_history_task(active_site, item.task_id)
            if outcome == "RAW_ONLY":
                _, payload, receipt = collection_tasks.read_collection_raw_evidence(active_site, item.task_id)
                assert (payload, receipt) == (original_raw, original_receipt)
            else:
                error_code = collection_tasks._require_raw_tasks_history_binding(active_site, history)
                assert error_code == ("OSError" if outcome == "FAILED" else "cancelled")
                assert history.observed_at_ns == attempted_at_ns
                assert (history.raw_receipt_sha256, history.raw_file_id, history.receipt_file_id, history.raw_locator) == (None,) * 4
        assert (task.state, task.session_id, task.outcome, task.fact_count) == (outcome, item.session_id, outcome, None)
        assert (history.task_id, history.session_id, history.device_id, history.address_id, history.outcome) == (
            item.task_id, item.session_id, device, address, outcome,
        )
        assert (history.source_id, history.generation_id, history.role) == (item.source_id, item.generation_id, item.role)
        with closing(site._open("history")) as db:
            assert db.execute("SELECT count(*) FROM switch_port_facts WHERE task_id=?", (item.task_id,)).fetchone() == (0,)


@pytest.mark.parametrize("index_committed", [False, True], ids=["rolled-back", "lost-ack"])
@pytest.mark.parametrize("setup_failure", [False, True], ids=["sealed-raw", "setup-without-raw"])
def test_switch_port_shutdown_retries_original_close_index(ordinary, monkeypatch, index_committed, setup_failure):
    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed

    site, runtime = ordinary.site, ordinary.runtime
    device = site.register_device("Switch close retry", kind="switch")
    address = site.register_management_address(device, "PRIMARY", "192.0.2.81")
    write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(ports, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish_pair = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish_pair(
        *args, **kwargs, write_and_flush=lambda path, body: path.write_bytes(body),
    ))
    outputs = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))
    connections, commands, probes, index_writes = [], [], [], []
    exit_confirmed = False
    index_fault = True

    class Host:
        host = "192.0.2.81"

        def send_command_timing(self, command, **kwargs):
            commands.append(command)
            return outputs[command]

    @contextmanager
    def session(slot, *, credential_provider, **kwargs):
        assert credential_provider(slot).slot == slot
        connections.append(slot.session_id)

        def confirm_exit():
            probes.append(slot.session_id)
            return exit_confirmed

        if not setup_failure:
            yield Host()
        raise HostFitApSshCloseUnconfirmed("injected native close failure", confirm_exit)

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    commit_finish = collection_tasks._commit_collection_finish
    finish = fixed.finish_collection_task

    def interrupt_index(db, active_site, task, **terminal):
        commit_finish(db, active_site, task, **terminal)
        if terminal["outcome"] == "DRAIN_UNCONFIRMED":
            index_writes.append((task.task_id, terminal["completed"]))
            if index_fault and not index_committed:
                raise sqlite3.OperationalError("injected rollback of close index")

    def miss_ack(*args, **kwargs):
        result = finish(*args, **kwargs)
        if index_fault and index_committed and kwargs["outcome"] == "DRAIN_UNCONFIRMED":
            raise OSError("injected missing acknowledgment after committing close index")
        return result

    monkeypatch.setattr(collection_tasks, "_commit_collection_finish", interrupt_index)
    monkeypatch.setattr(fixed, "finish_collection_task", miss_ack)
    monkeypatch.setattr(fixed, "open_native_switch_ssh_session", session)
    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    owner = ProductRuntimeSwitchPortCoordinator(runtime, "SWITCH_PORT_INVENTORY", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    token = "c" * 32
    selected = owner.prepare(device, address, token)
    owner.provide(token, selected, 22, "fixture", "synthetic")
    path = "/api/v2/integer/catalog/switch-port-inventory"
    params = {"site_id": str(site.site_id), "requested_launch_id": ordinary.launch,
              "device_id": str(device), "address_id": str(address)}
    headers = {DESKTOP_SESSION_HEADER: "b" * 32, "x-netconsole-switch-port-request": token}
    with product.open_v2_persistent_catalog(
        runtime.enrollment, session_token="b" * 32, launch_id=ordinary.launch,
        live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
        runtime_finite_owners={"SWITCH_PORT_INVENTORY": owner},
    ) as app, TestClient(app) as client:
        response = client.post(path + "/collect", params=params, headers=headers)
        assert response.status_code == 503, response.text
        original = owner.exact_dispatch_owner(device, address, token)
        item = original._drain_admission()
        scheduler, lease = original._parked_scheduler
        with runtime.hold_site() as (active_site, _, __):
            task = collection_tasks.read_collection_task(active_site, item.task_id)
        assert task.state == ("DRAIN_UNCONFIRMED" if index_committed else "RUNNING")
        index_fault = False
        assert app.state.probe_owned_shutdown() == "pending"
        assert scheduler.owns_parked_device(lease, original) and not runtime.collector_guard_drained
        assert len(index_writes) == 1
        exit_confirmed = True
        raw_path = site.directory / "raw" / "switch_port_inventory" / f"session-{item.session_id}" / "1.raw"
        receipt_path = raw_path.with_suffix(".receipt")
        original_receipt = receipt_path.read_bytes()
        if setup_failure:
            changed_receipt = b"unexpected receipt"
        else:
            change = json.loads(original_receipt)
            change["capture"]["source_id"] = item.source_id + 1
            changed_receipt = json.dumps(change, sort_keys=True, separators=(",", ":")).encode("ascii")
        receipt_path.write_bytes(changed_receipt)
        try:
            assert app.state.probe_owned_shutdown() == "pending"
            assert scheduler.owns_parked_device(lease, original) and not runtime.collector_guard_drained
            assert len(index_writes) == 1
        finally:
            receipt_path.write_bytes(original_receipt)
        assert app.state.probe_owned_shutdown() == "closed"
        assert app.state.probe_owned_shutdown() == "closed"
        assert not scheduler.owns_parked_device(lease, original) and runtime.collector_guard_drained
        assert connections == [item.session_id] and commands == ([] if setup_failure else list(outputs))
        assert probes == [item.session_id] * 2
        assert index_writes == [index_writes[0]] * (1 if index_committed else 2)
        with runtime.hold_site() as (active_site, _, __):
            history = collection_tasks.read_collection_history_task(active_site, item.task_id)
            task = collection_tasks.read_collection_task(active_site, item.task_id)
            assert (task.state, task.outcome, task.fact_count) == ("FAILED", "FAILED", None)
            assert (history.task_id, history.session_id, history.source_id, history.generation_id,
                    history.device_id, history.address_id, history.role, history.observed_at_ns, history.outcome) == (
                item.task_id, item.session_id, item.source_id, item.generation_id,
                device, address, item.role, index_writes[0][1], "FAILED",
            )
            if setup_failure:
                assert history.raw_locator is None
            else:
                evidence, payload, receipt = collection_tasks.read_collection_raw_evidence(active_site, item.task_id)
                assert evidence == history and payload == raw_path.read_bytes() and receipt == original_receipt
            assert read_switch_port_current(active_site, device_id=device, address_id=address)["status"] == "absent"
        with closing(site._open("history")) as db:
            assert db.execute("SELECT count(*) FROM switch_port_facts WHERE task_id=?", (item.task_id,)).fetchone() == (0,)
