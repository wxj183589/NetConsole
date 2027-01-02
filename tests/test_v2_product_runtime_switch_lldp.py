"""Ordinary selected switch+address, actual SQLite/Raw, private Host request."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from io import StringIO
import json
import sqlite3
from threading import Event

from fastapi.testclient import TestClient
import pytest

from netconsole.application.rail_transit import v2_persistent_switch_lldp as raw
from netconsole.backend import v2_product_switch_lldp_approval as fixed
from netconsole.backend import v2_product_runtime_admission as admission
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator, qualify_runtime_switch_lldp
from netconsole.backend.v2_catalog_switch_collection_service import CatalogSwitchCollectionService
from netconsole.backend import v2_persistent_catalog as product
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_device_metadata import write_device_metadata
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_persistent_switch_lldp import _HEADER, _ROW, _END


@pytest.mark.parametrize("profile_state", ["missing", "replaced"])
@pytest.mark.parametrize("damage", ["raw_missing", "raw_changed", "projection_changed", "digest_changed", "locator_missing", "locator_changed", "history_source_changed"])
def test_native_lldp_pages_keep_original_proof_after_profile_loss(ordinary, monkeypatch, profile_state, damage):  # noqa: F811
    from fastapi import FastAPI
    from netconsole.backend.desktop_session import DesktopSessionMiddleware
    from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
    from netconsole.backend.v2_persistent_switch_lldp import install_persistent_switch_lldp_route
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    from netconsole.repositories.v2_persistent_switch_lldp import _publish_verified_switch_lldp

    f = ordinary
    site = f.site
    device = site.register_device("Original LLDP switch", kind="switch")
    address = site.register_management_address(device, "BACKUP", "192.0.2.82")
    write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    original = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair",
        lambda *a, **kw: original(*a, **kw, write_and_flush=lambda p, b: p.write_bytes(b)))
    payload = _HEADER + _ROW + _ROW.replace(b"GE1/0/1", b"GE1/0/3").replace(b"NEIGHBOR", b"SECOND__") + _END
    calls = []
    class Host:
        host = "192.0.2.82"
        def send_command_timing(self, command, **kwargs):
            calls.append(command)
            return payload.decode()
    @contextmanager
    def session(slot, *, credential_provider, **kwargs):
        assert slot.approved_address == Host.host and credential_provider(slot).slot == slot
        yield Host()
    monkeypatch.setattr(fixed, "open_native_switch_ssh_session", session)
    budget = ResourceBudget()
    def new_owner(runtime):
        return ProductRuntimeSwitchLldpCoordinator(runtime, "SWITCH_LLDP", budget=budget,
            sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    def app_for(runtime, owner, scheduler, view=None, *, with_service=False):
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b" * 32)
        view = view or _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        child_service = CatalogSwitchCollectionService(view, scheduler, lldp_owner=owner)
        install_persistent_switch_lldp_route(app, view, runtime.launch_id, runtime_owner=owner,
                                             scheduler=scheduler, child_service=child_service)
        return (app, child_service) if with_service else app
    path = "/api/v2/integer/catalog/switch-lldp"
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}
    params = {"site_id": str(site.site_id), "requested_launch_id": f.launch,
              "device_id": str(device), "address_id": str(address)}
    owner = new_owner(f.runtime)
    with open_catalog_collection_scheduler() as scheduler:
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        app, child_service = app_for(f.runtime, owner, scheduler, view, with_service=True)
        selected = child_service.prepare("SWITCH_LLDP", device, address, "b" * 32)
        owner.provide("b" * 32, selected, 22, "fixture", "synthetic")
        with TestClient(app) as client:
            result = client.post(path + "/collect", params=params, headers=headers | {"x-netconsole-switch-request": "b" * 32})
            assert result.status_code == 200 and result.json()["status"] == "observed", result.text
            proof = owner.read_collection_evidence(int(result.json()["task_id"]))
            assert proof.payload == payload and proof.item.fact_count == 2
    peer_device = site.register_device("Independent peer switch", kind="switch")
    peer_address = site.register_management_address(peer_device, "PRIMARY", "192.0.2.83")
    peer_source = site.register_source("local-collector:independent-peer")
    peer_generation = site.enroll_source_generation(peer_source)
    site.bind_source_device(SourceDeviceKey(peer_source, peer_generation, 1), peer_device)
    with f.runtime.hold_site() as (native_site, _, __):
        _publish_verified_switch_lldp(native_site, (peer_device, peer_address, peer_source, peer_generation,
            proof.item.observed_at_ns, "e" * 64,
            json.dumps(raw._verified_switch_lldp_raw(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=True)))
    owner.request_shutdown()
    assert owner.shutdown_drained
    f.profile_path.unlink()
    restart = admission.ProductRuntimeAdmission(f.runtime._selection, f.runtime._receipt, "c" * 32)
    assert restart.local_source_state() == "SETUP_REQUIRED"
    if profile_state == "replaced":
        restart.register_local_source(device, address)
        assert restart.resolve_target(device, address).source_id != proof.item.source_id
    query = params | {"requested_launch_id": restart.launch_id, "limit": "1"}
    with open_catalog_collection_scheduler() as scheduler, TestClient(app_for(restart, new_owner(restart), scheduler)) as client:
        before = {p: p.read_bytes() for p in site.directory.rglob("*") if p.is_file()}
        first = client.get(path, params=query, headers=headers)
        assert first.status_code == 200, first.text
        assert first.json()["items"][0]["neighbor_sysname"] == "NEIGHBOR"
        cursor = first.json()["next_cursor"]
        second = client.get(path, params=query | {"cursor": cursor}, headers=headers)
        assert second.status_code == 200 and second.json()["items"][0]["neighbor_sysname"] == "SECOND__", second.text
        assert all(p.read_bytes() == content for p, content in before.items())
        raw_path = site.directory / "raw" / proof.item.raw_locator
        original_raw = raw_path.read_bytes()
        with closing(site._open("dynamic")) as db:
            digest, neighbors = db.execute("SELECT evidence,neighbors_json FROM switch_lldp_current WHERE device_id=? AND address_id=?",
                (device, address)).fetchone()
        if damage == "raw_missing":
            raw_path.unlink()
        elif damage == "raw_changed":
            raw_path.write_bytes(original_raw.replace(b"NEIGHBOR", b"OTHER___"))
        elif damage == "history_source_changed":
            with closing(site._open("history", writable=True)) as db, db:
                db.execute("UPDATE collection_history_index SET source_id=? WHERE task_id=?",
                    (peer_source, proof.item.task_id))
        elif damage.startswith("locator_"):
            with closing(site._open("history", writable=True)) as db, db:
                db.execute("UPDATE collection_history_index SET raw_locator=? WHERE task_id=?",
                    (None if damage == "locator_missing" else "switch_lldp/session-999999/1.raw", proof.item.task_id))
        else:
            changed = json.loads(neighbors)
            # Corrupt only the second page; reading the first page must also
            # prove the complete native observation rather than a partial view.
            changed[1]["neighbor_sysname"] = "UNOBSERVED"
            with closing(site._open("dynamic", writable=True)) as db, db:
                db.execute("UPDATE switch_lldp_current SET evidence=?,neighbors_json=? WHERE device_id=? AND address_id=?",
                    ("0" * 64 if damage == "digest_changed" else digest,
                     neighbors if damage == "digest_changed" else json.dumps(changed, sort_keys=True, separators=(",", ":")), device, address))
        try:
            damaged = {p: p.read_bytes() for p in site.directory.rglob("*") if p.is_file()}
            response = client.get(path, params=query, headers=headers)
            assert response.status_code == 503, response.text
            peer = client.get(path, params=query | {"device_id": str(peer_device), "address_id": str(peer_address)}, headers=headers)
            assert peer.status_code == 200 and peer.json()["items"] == first.json()["items"], peer.text
            if damage != "digest_changed":
                assert client.get(path, params=query | {"cursor": cursor}, headers=headers).status_code == 503
            assert all(p.read_bytes() == content for p, content in damaged.items())
        finally:
            if damage.startswith("raw_"):
                raw_path.write_bytes(original_raw)
            elif damage == "history_source_changed":
                with closing(site._open("history", writable=True)) as db, db:
                    db.execute("UPDATE collection_history_index SET source_id=? WHERE task_id=?",
                        (proof.item.source_id, proof.item.task_id))
            elif damage.startswith("locator_"):
                with closing(site._open("history", writable=True)) as db, db:
                    db.execute("UPDATE collection_history_index SET raw_locator=? WHERE task_id=?",
                        (proof.item.raw_locator, proof.item.task_id))
            else:
                with closing(site._open("dynamic", writable=True)) as db, db:
                    db.execute("UPDATE switch_lldp_current SET evidence=?,neighbors_json=? WHERE device_id=? AND address_id=?",
                        (digest, neighbors, device, address))
        assert client.get(path, params=query, headers=headers).json() == first.json()
    assert len(calls) == 1


@pytest.mark.parametrize("vendor", ["H3C", "ZTE"])
def test_ordinary_lldp_selected_address_raw_current_readback_and_cancel(ordinary, monkeypatch, vendor):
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
    original = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *a,**kw: original(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    @contextmanager
    def external(*args):
        pytest.fail("ordinary LLDP may not open external grant")
        yield
    monkeypatch.setattr(fixed,"_hold_native_grant",external)
    from test_v2_persistent_switch_ports import _zte_outputs
    zte = _zte_outputs()
    zte = {key: zte[key] for key in raw._ZTE_LLDP_COMMANDS}
    for key in raw._ZTE_LLDP_COMMANDS[1:]:
        zte[key] = "ZXR10#" + key + "\n" + zte[key] + "ZXR10#\n"
    good = raw._zte_lldp_payload(zte) if vendor == "ZTE" else _HEADER+_ROW+_END
    payload = good
    expected_name = "PEER" if vendor == "ZTE" else "NEIGHBOR"
    zte_current = dict(zte)
    timeout_command = None
    calls = []
    blocked,entered,release=Event(),Event(),Event()
    class Host:
        host = "192.0.2.82"
        def send_command_timing(self, command, **kw):
            calls.append(command)
            if command == timeout_command:
                from netmiko.exceptions import ReadTimeout
                raise ReadTimeout("synthetic command timed out")
            if blocked.is_set():
                entered.set()
                assert release.wait(8)
            return zte_current[command] if vendor == "ZTE" else payload.decode()
    host = Host()
    @contextmanager
    def session(slot, *, credential_provider, **kw):
        assert kw["vendor"] == vendor and slot.vendor == vendor
        assert credential_provider(slot).slot == slot
        assert slot.approved_address == host.host
        yield host
        calls.append("closed")
    monkeypatch.setattr(fixed,"open_native_switch_ssh_session",session)
    budget = ResourceBudget()
    owner = ProductRuntimeSwitchLldpCoordinator(f.runtime,"SWITCH_LLDP",budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    output=StringIO()
    def private(message):
        assert runtime_finite_private_command(message,coordinators={"SWITCH_LLDP":owner},site_id=site.site_id,
            launch_id=f.launch,running=lambda:True,output=output)
        return json.loads(output.getvalue().splitlines()[-1])
    def prepare(token,target=backup):
        return private({"command":"prepare-runtime-collection","operation":"switch-lldp","request_id":token,
            "site_id":str(site.site_id),"launch_id":f.launch,"device_id":str(device),"address_id":str(target)})
    assert prepare("a"*32,f.other_address)["status"]=="failed"
    assert prepare("f"*32)["status"]=="failed" and not calls
    write_device_metadata(site, device, vendor=vendor, model=None, serial=None, expected_updated_at_ns=None)
    assert prepare("b"*32)["status"]=="prepared"
    scope=json.loads(output.getvalue().splitlines()[-1])["scope"]
    assert scope["role"]=="BACKUP" and scope["address"]==host.host
    assert private({"command":"provide-switch-lldp-credential","request_id":"b"*32,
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
        qualify_runtime_switch_lldp(native_site)
    scope={"site_id":str(site.site_id),"launch_id":f.launch}
    query={"site_id":str(site.site_id),"requested_launch_id":f.launch}
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token="b"*32,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"SWITCH_LLDP":owner}) as app:
        path="/api/v2/integer/catalog/switch-lldp"
        params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"device_id":str(device),"address_id":str(backup)}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        with TestClient(app) as client:
            status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            assert status["owners"]["switch_lldp"]["configured"] is True
            assert client.post(path+"/collect",params=params,headers=headers).status_code==403
            assert client.post(path+"/collect",params=params|{"address_id":str(primary)},
                headers=headers|{"x-netconsole-switch-request":"b"*32}).status_code==403
            assert not calls
            result=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-switch-request":"b"*32})
            assert result.status_code==200,result.text
            assert result.json()["status"]=="observed" and result.json()["count"]==1
            proof=owner.read_collection_evidence(int(result.json()["task_id"]))
            assert proof.payload==payload and proof.task.state=="COMPLETED"
            task_id=str(result.json()["task_id"])
            snapshot=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
            run=snapshot["other_runs"][0]
            assert run["owner"]=="switch_lldp" and run["identity_origin"]=="HOST_BOUND_SESSION"
            assert run["tasks"][0]["operation"]=="SWITCH_LLDP" and str(run["tasks"][0]["task_id"])==task_id
            exact=client.get(f"/api/v2/integer/collection-tasks/{task_id}",params=query,headers=headers)
            assert exact.status_code==200 and exact.json()["state"]=="COMPLETED"
            history=client.get("/api/v2/integer/collection-history",params={**query,"operation":"SWITCH_LLDP",
                "device_id":str(device),"address_id":str(backup)},headers=headers)
            assert history.status_code==200 and str(history.json()["items"][0]["task_id"])==task_id
            response=client.get(f"/api/v2/integer/collection-history/{task_id}/raw",params=query,headers=headers)
            assert response.status_code==200 and response.content==payload
            current=client.get(path,params=params,headers=headers).json()
            assert current["items"][0]["neighbor_sysname"]==expected_name
            assert int(current["observed_at_ns"])==proof.item.observed_at_ns
            assert client.get(path,params=params|{"address_id":str(primary)},headers=headers).json()["status"]=="absent"
            assert owner.task_snapshot()["tasks"][0]["operation"]=="SWITCH_LLDP"
            if vendor == "ZTE":
                assert calls == [*raw._ZTE_LLDP_COMMANDS, "closed"]
                assert current["items"][0]["neighbor_ip"] == "192.0.2.27"
            payload=b"% Unrecognized command"
            if vendor == "ZTE":
                zte_current["show version"] = "% Unrecognized command"
                payload = raw._zte_lldp_payload({"show version": zte_current["show version"]})
            next_scope=prepare("c"*32)["scope"]
            assert private({"command":"provide-switch-lldp-credential","request_id":"c"*32,
                "scope":next_scope,"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
            failed=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-switch-request":"c"*32})
            assert failed.status_code==200 and failed.json()["status"]=="raw_only"
            evidence=owner.read_collection_evidence(int(failed.json()["task_id"]))
            assert evidence.payload==payload and evidence.task.state=="RAW_ONLY"
            assert client.get(path,params=params,headers=headers).json()["items"][0]["neighbor_sysname"]==expected_name
            if vendor == "ZTE":
                zte_current = dict(zte)
                timeout_command = "show lldp entry"
                partial = raw._zte_lldp_payload({key: zte[key] for key in raw._ZTE_LLDP_COMMANDS[:2]})
                next_scope=prepare("9"*32)["scope"]
                assert private({"command":"provide-switch-lldp-credential","request_id":"9"*32,
                    "scope":next_scope,"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
                timed=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-switch-request":"9"*32})
                assert timed.status_code==200 and timed.json()["status"]=="raw_only"
                timeout_proof=owner.read_collection_evidence(int(timed.json()["task_id"]))
                assert timeout_proof.payload==partial and timeout_proof.task.state=="RAW_ONLY"
                assert timeout_proof.item.fact_count is None
                assert client.get(path,params=params,headers=headers).json()["items"][0]["neighbor_sysname"]==expected_name
                timeout_command = None
            payload=good
            if vendor == "ZTE":
                zte_current = dict(zte)
                payload = raw._zte_lldp_payload({"show version": zte["show version"]})
            blocked.set()
            next_scope=prepare("e"*32)["scope"]
            assert private({"command":"provide-switch-lldp-credential","request_id":"e"*32,
                "scope":next_scope,"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
            with ThreadPoolExecutor(max_workers=1) as workers:
                running=workers.submit(client.post,path+"/collect",params=params,headers=headers|{"x-netconsole-switch-request":"e"*32})
                try:
                    assert entered.wait(5)
                    snapshot=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
                    task=snapshot["other_runs"][0]["tasks"][0]
                    assert task["state"]=="RUNNING" and task["raw_receipt_sha256"] is None
                    response=client.post(f"/api/v2/integer/unattended/tasks/{task['task_id']}/cancel",
                        params=scope|{"session_id":str(task["session_id"]),"operation":"SWITCH_LLDP"},headers=headers)
                    assert response.status_code==202 and response.json()["drain"]=="DRAIN_PENDING",response.text
                finally:release.set()
                stopped=running.result(timeout=8)
            assert stopped.status_code==200 and stopped.json()["status"]=="raw_only",stopped.text
            proof=owner.read_collection_evidence(int(task["task_id"]))
            assert proof.item.address_id==backup and proof.item.role=="BACKUP" and proof.task.state=="CANCELLED" and proof.item.outcome=="CANCELLED"
            assert proof.item.fact_count is None and proof.payload==payload
            cold=client.get(f"/api/v2/integer/collection-history/{task['task_id']}/raw",params=query,headers=headers)
            assert cold.status_code==200 and cold.content==payload
            from hashlib import sha256
            assert cold.headers["x-netconsole-raw-payload-sha256"]==sha256(payload).hexdigest()
            assert cold.headers["x-netconsole-raw-receipt-sha256"]==proof.item.raw_receipt_sha256
            persisted=client.get(f"/api/v2/integer/collection-tasks/{task['task_id']}",params=query,headers=headers)
            assert persisted.status_code==200 and persisted.json()["state"]=="CANCELLED"
            index=client.get("/api/v2/integer/collection-history",params=query|{"operation":"SWITCH_LLDP","device_id":str(device),"address_id":str(backup)},headers=headers)
            assert index.status_code==200,index.text
            item=next(row for row in index.json()["items"] if str(row["task_id"])==str(task["task_id"]))
            assert item["outcome"]=="CANCELLED" and item["role"]=="BACKUP" and item["raw_receipt_sha256"]==proof.item.raw_receipt_sha256
            assert str(item["session_id"])==str(task["session_id"]) and item["fact_count"] is None
            assert client.get(path,params=params,headers=headers).json()["items"][0]["neighbor_sysname"]==expected_name
            assert prepare("d"*32,primary)["scope"]["role"]=="PRIMARY"
            assert private({"command":"cancel-runtime-collection","operation":"switch-lldp","request_id":"d"*32,
                "site_id":str(site.site_id),"launch_id":f.launch})["status"]=="cancelled"
            assert owner.task_snapshot()["tasks"][0]["state"]=="CANCELLED"

            retained_current = client.get(path, params=params, headers=headers).json()
            stale_scope = prepare("6" * 32)["scope"]
            owner.provide("6" * 32, stale_scope, 22, "fixture", "synthetic")
            stale_headers = headers | {"x-netconsole-switch-request": "6" * 32}
            with closing(site._open("static", writable=True)) as db, db:
                db.execute("UPDATE management_addresses SET address=? WHERE address_id=?", ("192.0.2.83", backup))
            commands_before_rejection = calls.copy()
            assert client.post(path + "/collect", params=params, headers=stale_headers).status_code == 403
            assert calls == commands_before_rejection
            with closing(site._open("static", writable=True)) as db, db:
                db.execute("UPDATE management_addresses SET address=? WHERE address_id=?", (host.host, backup))
            assert client.get(path, params=params, headers=headers).json() == retained_current

            primary_scope = prepare("7" * 32, primary)["scope"]
            owner.provide("7" * 32, primary_scope, 22, "fixture", "synthetic")
            host.host = primary_scope["address"]
            primary_params = params | {"address_id": str(primary)}
            entered.clear()
            release.clear()
            with ThreadPoolExecutor(max_workers=1) as workers:
                running = workers.submit(client.post, path + "/collect", params=primary_params,
                    headers=headers | {"x-netconsole-switch-request": "7" * 32})
                try:
                    assert entered.wait(5)
                    for action in ("stop", "recover"):
                        assert client.post(path + f"/collect/{action}", params=primary_params, headers=stale_headers).status_code == 403
                    late_stop = client.post(path + "/collect/stop", params=params, headers=stale_headers)
                    assert late_stop.status_code == 200 and late_stop.json()["state"] == "FAILED", late_stop.text
                    late_recover = client.post(path + "/collect/recover", params=params, headers=stale_headers)
                    assert late_recover.status_code == 200 and late_recover.json()["status"] == "drained", late_recover.text
                finally:
                    release.set()
                observed = running.result(timeout=8)
            assert observed.status_code == 200 and observed.json()["status"] == "observed", observed.text
            primary_evidence = owner.read_collection_evidence(int(observed.json()["task_id"]))
            assert primary_evidence.item.address_id == primary and primary_evidence.item.role == "PRIMARY"
            assert client.get(path, params=params, headers=headers).json() == retained_current
            stop=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
            assert stop.status_code==200 and stop.json()["owners"]["switch_lldp"]["drain"]=="DRAINED"
    assert owner.shutdown_drained
    # New formal launch with no original mounted LLDP owner. The cancelled
    # record has independently preserved Raw but must never regain Facts.
    restarted=admission.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"8"*32)
    history_path="/api/v2/integer/tasks/history"
    query={"site_id":str(site.site_id),"requested_launch_id":restarted.launch_id}
    with product.open_v2_persistent_catalog(restarted.enrollment,session_token="b"*32,launch_id=restarted.launch_id,
        live_static_enrollment=restarted.live_static_enrollment,runtime_admission=restarted) as cold_app, TestClient(cold_app) as client:
        assert client.get("/api/v2/integer/unattended/tasks",params={"site_id":query["site_id"],"launch_id":restarted.launch_id},headers=headers).json()["other_runs"]==[]
        page=client.get(history_path,params=query|{"operation":"SWITCH_LLDP","device_id":str(device),
            "address_id":str(backup),"role":"BACKUP"},headers=headers)
        assert page.status_code==200,page.text
        rows=page.json()["items"]
        selected=next(row for row in rows if str(row["task_id"])==str(proof.item.task_id))
        assert selected["state"]==selected["outcome"]=="CANCELLED" and selected["fact_count"] is None and selected["role"]=="BACKUP"
        assert selected["raw_receipt_sha256"]==proof.item.raw_receipt_sha256
        for captured in (selected,next(row for row in rows if row["outcome"]=="OBSERVED"),next(row for row in rows if row["outcome"]=="RAW_ONLY")):
            raw_path=f"{history_path}/{captured['task_id']}/raw"
            raw_query=query|{"session_id":str(captured["session_id"]),"receipt_sha256":captured["raw_receipt_sha256"]}
            saved=client.get(raw_path,params=raw_query,headers=headers)
            assert saved.status_code==200,saved.text
            assert saved.headers["x-netconsole-raw-payload-sha256"]==sha256(saved.content).hexdigest()
            detail_path=f"{history_path}/{captured['task_id']}/switch-lldp-neighbors"
            detail=client.get(detail_path,params=raw_query,headers=headers)
            if captured["outcome"]=="OBSERVED":
                assert detail.status_code==200,detail.text
                observed=detail.json()
                assert observed["evidence"]=="NATIVE_RAW_REPARSED_TERMINAL_NEIGHBORS" and observed["vendor"]==vendor
                assert observed["role"]=="BACKUP" and observed["captured_address"]=="192.0.2.82"
                assert observed["items"]==list(raw._verified_switch_lldp_raw(saved.content,vendor))
                assert observed["items"][0]["neighbor_sysname"]==expected_name
                assert client.get(detail_path,params=raw_query).status_code==401
                assert client.get(detail_path,params=raw_query|{"session_id":"999999"},headers=headers).status_code==409
                assert client.get(detail_path,params=raw_query|{"requested_launch_id":f.launch},headers=headers).status_code==409
                assert client.get(f"{history_path}/{captured['task_id']}/switch-port-facts",params=raw_query,headers=headers).status_code==409
                with restarted.hold_site() as (native_site,_,__):
                    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
                    original_item=read_collection_history_task(native_site,int(captured["task_id"]))
                original_path=site.directory/"raw"/original_item.raw_locator
                original_bytes=original_path.read_bytes()
                try:
                    original_path.write_bytes(original_bytes+b"tamper")
                    assert client.get(detail_path,params=raw_query,headers=headers).status_code==409
                finally:
                    original_path.write_bytes(original_bytes)
            else:
                assert detail.status_code==409,detail.text
            if captured is selected:
                assert saved.content==proof.payload
                assert client.get(raw_path,params=raw_query|{"session_id":"999999"},headers=headers).status_code==409
                with closing(site._open("tasks",writable=True)) as db,db:
                    db.execute("UPDATE collection_admissions SET role='PRIMARY' WHERE task_id=?",(proof.item.task_id,))
                try:
                    assert client.get(raw_path,params=raw_query,headers=headers).status_code==409
                    blocked=client.get(history_path,params=query|{"operation":"SWITCH_LLDP"},headers=headers).json()["items"]
                    assert next(row for row in blocked if str(row["task_id"])==str(proof.item.task_id))["raw_receipt_sha256"] is None
                finally:
                    with closing(site._open("tasks",writable=True)) as db,db:
                        db.execute("UPDATE collection_admissions SET role='BACKUP' WHERE task_id=?",(proof.item.task_id,))
        observed = next(row for row in rows if row["outcome"] == "OBSERVED")
        exact_query = query | {"session_id": str(observed["session_id"]),
                               "receipt_sha256": observed["raw_receipt_sha256"]}
        detail_path = f"{history_path}/{observed['task_id']}/switch-lldp-neighbors"
        raw_path = f"{history_path}/{observed['task_id']}/raw"
        original_response = client.get(detail_path, params=exact_query, headers=headers)
        assert original_response.status_code == 200
        original_detail = original_response.json()
        original_raw = client.get(raw_path, params=exact_query, headers=headers).content
        # Historical LLDP must remain readable when the mutable source binding
        # is cleaned up after capture. Tasks/History and the receipt remain the
        # authoritative identity for this exact observation.
        with closing(site._open("static", writable=True)) as db, db:
            db.execute("DELETE FROM source_device_bindings")
        detail = client.get(detail_path, params=exact_query, headers=headers)
        assert detail.status_code == 200 and detail.json() == original_detail
        # Current labels can change or disappear independently of the admitted
        # historical address. Keep the original role, receipt and Raw authority.
        for change, current_address in (("changed_ip", "192.0.2.182"),
                                        ("changed_role", None),
                                        ("no_addresses", None),
                                        ("retired", None)):
            with closing(site._open("static", writable=True)) as db, db:
                if change == "changed_ip":
                    db.execute("UPDATE management_addresses SET address=? WHERE address_id=?",
                               (current_address, backup))
                elif change == "changed_role":
                    db.execute("UPDATE management_addresses SET role='PRIMARY' WHERE address_id=?", (backup,))
                elif change == "no_addresses":
                    db.execute("DELETE FROM management_addresses WHERE device_id=?", (device,))
                else:
                    db.execute("UPDATE devices SET retired=1 WHERE device_id=?", (device,))
            filtered = client.get(history_path, params=query | {"operation": "SWITCH_LLDP",
                "device_id": str(device), "address_id": str(backup), "role": "BACKUP"}, headers=headers)
            assert filtered.status_code == 200, (change, filtered.text)
            historical = next(row for row in filtered.json()["items"] if row["task_id"] == observed["task_id"])
            assert historical["current_address"] == current_address
            assert historical["role"] == "BACKUP"
            assert historical["raw_receipt_sha256"] == observed["raw_receipt_sha256"]
            detail = client.get(detail_path, params=exact_query, headers=headers)
            assert detail.status_code == 200, (change, detail.text)
            assert detail.content == original_response.content
            assert detail.headers["cache-control"] == "no-store"
            assert detail.headers["content-type"] == "application/json"
            assert int(detail.headers["content-length"]) == len(detail.content)
            assert detail.headers["x-content-sha256"] == sha256(detail.content).hexdigest()
            assert detail.headers["x-netconsole-raw-receipt-sha256"] == exact_query["receipt_sha256"]
            assert client.get(detail_path, params=exact_query | {"receipt_sha256": "0" * 64}, headers=headers).status_code == 409
            saved = client.get(raw_path, params=exact_query, headers=headers)
            assert saved.status_code == 200 and saved.content == original_raw
            assert original_detail["captured_address"] == "192.0.2.82"


def test_runtime_lldp_capability_requires_actual_dynamic_schema(ordinary):
    site=ordinary.site
    qualify_runtime_switch_lldp(site)
    with closing(site._open("dynamic",writable=True)) as db,db:
        db.execute("DROP TABLE switch_lldp_current")
    with pytest.raises(ValueError):
        qualify_runtime_switch_lldp(site)


@pytest.mark.parametrize("operation,path_name", [
    ("SWITCH_LLDP", "switch-lldp"), ("SWITCH_PORT_INVENTORY", "switch-port-inventory"),
])
@pytest.mark.parametrize("settlement_fault", [None, "before_commit", "after_commit"])
@pytest.mark.parametrize("change", ["address", "vendor", "missing_vendor"])
def test_switch_rejects_stale_prepared_target(ordinary, monkeypatch, operation, path_name, settlement_fault, change):  # noqa: F811
    from netconsole.backend import v2_product_runtime_ssh_drain as ssh_drain
    from netconsole.backend import v2_product_switch_ports_approval as fixed_ports
    from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task

    fixture = ordinary
    site = fixture.site
    device = site.register_device("Switch with stale prepared target", kind="switch")
    address = site.register_management_address(device, "BACKUP", "192.0.2.82")
    metadata = write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    def unexpected_ssh(*args, **kwargs):
        pytest.fail("stale prepared target opened SSH")

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    for module in (fixed, fixed_ports):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
        monkeypatch.setattr(module, "open_native_switch_ssh_session", unexpected_ssh)
    budget = ResourceBudget()
    factory = ProductRuntimeSwitchLldpCoordinator if operation == "SWITCH_LLDP" else ProductRuntimeSwitchPortCoordinator
    owner = factory(fixture.runtime, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    dispatch_header = "x-netconsole-switch-request" if operation == "SWITCH_LLDP" else "x-netconsole-switch-port-request"
    headers = {DESKTOP_SESSION_HEADER: "b" * 32, dispatch_header: "a" * 32}
    params = {"site_id": str(site.site_id), "requested_launch_id": fixture.launch,
              "device_id": str(device), "address_id": str(address)}
    with product.open_v2_persistent_catalog(
        fixture.runtime.enrollment, session_token="b" * 32, launch_id=fixture.launch,
        live_static_enrollment=fixture.runtime.live_static_enrollment, runtime_admission=fixture.runtime,
        runtime_finite_owners={operation: owner},
    ) as app, TestClient(app) as client:
        scope = owner.prepare(device, address, "a" * 32)
        owner.provide("a" * 32, scope, 22, "fixture", "synthetic")
        original = owner.exact_dispatch_owner(device, address, "a" * 32)._drain_admission()
        if change == "address":
            with closing(site._open("static", writable=True)) as db, db:
                if operation == "SWITCH_LLDP":
                    db.execute("UPDATE management_addresses SET address=? WHERE address_id=?", ("192.0.2.83", address))
                else:
                    db.execute("UPDATE management_addresses SET role='PRIMARY' WHERE address_id=?", (address,))
        else:
            metadata = write_device_metadata(site, device, vendor="ZTE" if change == "vendor" else None,
                                             model=None, serial=None, expected_updated_at_ns=metadata.updated_at_ns)
        path = f"/api/v2/integer/catalog/{path_name}/collect"
        finish = ssh_drain.finish_collection_task

        def interrupt_settlement(native_site, item, **kwargs):
            assert item == original and kwargs["outcome"] == "FAILED"
            if settlement_fault == "after_commit":
                finish(native_site, item, **kwargs)
            raise sqlite3.OperationalError("injected exact switch terminal write interruption")

        with monkeypatch.context() as fault:
            if settlement_fault:
                fault.setattr(ssh_drain, "finish_collection_task", interrupt_settlement)
            response = client.post(path, params=params, headers=headers)
            assert response.status_code == (503 if settlement_fault else 403), response.text
            with fixture.runtime.hold_site() as (native_site, _, __):
                pending = read_collection_task(native_site, original.task_id)
            assert pending.state == ("ADMITTED" if settlement_fault == "before_commit" else "FAILED")
        recovered = client.post(path + "/recover", params=params, headers=headers)
        assert recovered.status_code == 200 and recovered.json()["status"] == "drained", recovered.text
        with fixture.runtime.hold_site() as (native_site, _, __):
            current = read_collection_task(native_site, original.task_id)
            history = read_collection_history_task(native_site, original.task_id)
        assert (current.state, current.outcome) == ("FAILED", "FAILED")
        assert (history.session_id, history.device_id, history.address_id, history.role, history.outcome) == (
            original.session_id, device, address, "BACKUP", "FAILED",
        )
        assert history.raw_locator is None and history.raw_receipt_sha256 is None
        if change == "missing_vendor":
            write_device_metadata(site, device, vendor="H3C", model=None, serial=None,
                                  expected_updated_at_ns=metadata.updated_at_ns)
        assert client.post(path, params=params, headers=headers).status_code == 403
        owner.prepare(device, address, "c" * 32)
        next_admission = owner.exact_dispatch_owner(device, address, "c" * 32)._drain_admission()
        assert next_admission.task_id != original.task_id
        assert owner.cancel("c" * 32)


@pytest.mark.parametrize("after_commit", [False, True], ids=["before_commit", "after_commit_with_conflict"])
def test_ground_stop_retries_unstarted_lldp_cancellation(ordinary, monkeypatch, after_commit):  # noqa: F811
    from dataclasses import replace

    from netconsole.backend import v2_product_runtime_ssh_drain as ssh_drain
    from netconsole.repositories.v2_persistent_collection_tasks import (
        read_collection_history_task, read_collection_task,
    )

    fixture = ordinary
    site = fixture.site
    device = site.register_device("Unstarted LLDP switch", kind="switch")
    address = site.register_management_address(device, "BACKUP", "192.0.2.82")
    write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    def unexpected_ssh(*args, **kwargs):
        pytest.fail("unstarted cancellation opened SSH")

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    monkeypatch.setattr(fixed, "open_native_switch_ssh_session", unexpected_ssh)
    budget = ResourceBudget()
    owner = ProductRuntimeSwitchLldpCoordinator(
        fixture.runtime, "SWITCH_LLDP", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    request_id = "a" * 32
    owner.prepare(device, address, request_id)
    exact_owner = owner.exact_dispatch_owner(device, address, request_id)
    task = exact_owner._drain_admission()
    finish = ssh_drain.finish_collection_task
    attempts = []
    interrupted = True

    def interrupt_cancellation(native_site, item, **kwargs):
        assert item == task and kwargs["outcome"] == "CANCELLED"
        attempts.append(interrupted)
        if not interrupted or after_commit and len(attempts) == 1:
            finish(native_site, item, **kwargs)
        if interrupted:
            raise sqlite3.OperationalError("injected interruption of pre-dispatch LLDP cancellation")

    def history_with_conflict(native_site, task_id):
        item = read_collection_history_task(native_site, task_id)
        if item is not None and item.task_id == task.task_id and interrupted:
            return replace(item, role="PRIMARY")
        return item

    def readback():
        with fixture.runtime.hold_site() as (native_site, _, _held):
            return (read_collection_task(native_site, task.task_id),
                    read_collection_history_task(native_site, task.task_id))

    monkeypatch.setattr(ssh_drain, "finish_collection_task", interrupt_cancellation)
    if after_commit:
        # Ground signals shutdown more than once. Keep the first response
        # pending until exact History is available to the owner.
        monkeypatch.setattr(ssh_drain, "read_collection_history_task", history_with_conflict)
    scope = {"site_id": str(site.site_id), "launch_id": fixture.launch}
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}
    path = "/api/v2/integer/unattended/stop"
    with product.open_v2_persistent_catalog(
        fixture.runtime.enrollment, session_token="b" * 32, launch_id=fixture.launch,
        live_static_enrollment=fixture.runtime.live_static_enrollment, runtime_admission=fixture.runtime,
        runtime_finite_owners={"SWITCH_LLDP": owner},
    ) as app, TestClient(app) as client:
        try:
            pending = client.post(path, params=scope, headers=headers)
            assert pending.status_code == 202 and pending.json()["state"] == "DRAIN_PENDING", pending.text
            first_task, first_history = readback()
            assert first_task.state == ("CANCELLED" if after_commit else "ADMITTED")
            assert (first_history is not None) == after_commit
            interrupted = False
            stopped = client.post(path, params=scope, headers=headers)
            terminal, history = readback()
            assert (terminal.task_id, terminal.session_id, terminal.operation, terminal.state, terminal.outcome,
                    terminal.completed_at_ns, terminal.fact_count, terminal.raw_receipt_sha256) == (
                task.task_id, task.session_id, task.operation, "CANCELLED", "CANCELLED",
                history.observed_at_ns, None, None,
            )
            assert (history.task_id, history.session_id, history.site_id, history.operation, history.source_id,
                    history.generation_id, history.device_id, history.address_id, history.role, history.outcome,
                    history.fact_count, history.raw_receipt_sha256, history.raw_file_id, history.receipt_file_id,
                    history.raw_locator) == (
                task.task_id, task.session_id, task.site_id, task.operation, task.source_id,
                task.generation_id, device, address, "BACKUP", "CANCELLED", None, None, None, None, None,
            )
            if after_commit:
                assert attempts == [True]
                assert (terminal, history) == (first_task, first_history)
            else:
                assert attempts[0] and attempts.count(False) == 1
            assert stopped.status_code == 200, stopped.text
            assert stopped.json()["owners"]["switch_lldp"]["drain"] == "DRAINED"
        finally:
            # A failed drain assertion must remain visible after catalog teardown.
            monkeypatch.setattr(ssh_drain, "finish_collection_task", finish)
            exact_owner._close_unconfirmed = False
            exact_owner._cancelled_unstarted = True


@pytest.mark.parametrize("stop_first", [False,True])
def test_two_selected_lldp_switches_share_finite_scheduler_and_exact_task_ownership(ordinary, monkeypatch, stop_first):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Lock

    f=ordinary;site=f.site
    device_a,device_b=(site.register_device(name,kind="switch") for name in ("Switch A","Switch B"))
    for device in (device_a, device_b):
        write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    device_c=site.register_device("Switch C",kind="switch")
    write_device_metadata(site, device_c, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    c=site.register_management_address(device_c,"PRIMARY","192.0.2.84")
    a=site.register_management_address(device_a,"PRIMARY","192.0.2.81")
    alternate=site.register_management_address(device_a,"BACKUP","192.0.2.82")
    b=site.register_management_address(device_b,"BACKUP","192.0.2.83")
    for module in (raw,fixed):
        monkeypatch.setattr(module,"pin_persistent_windows_root",admission.pin_persistent_windows_root)
        monkeypatch.setattr(module,"_reserve_persistent_v2_collector",admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    original=raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *args,**kwargs:original(*args,**kwargs,write_and_flush=lambda p,data:p.write_bytes(data)))
    payload=_HEADER+_ROW+_END
    both=Event();release=Event();opened=set();closed=set();lock=Lock()
    class Host:
        def __init__(self,address):self.host=address
        def send_command_timing(self,command,**kwargs):
            with lock:
                opened.add(self.host)
                if len(opened)==2:both.set()
            assert release.wait(8)
            return payload.decode()
    @contextmanager
    def session(slot,*,credential_provider,**kwargs):
        assert credential_provider(slot).slot==slot
        try:yield Host(slot.approved_address)
        finally:
            with lock:closed.add(slot.approved_address)
    monkeypatch.setattr(fixed,"open_native_switch_ssh_session",session)
    budget=ResourceBudget()
    owner=ProductRuntimeSwitchLldpCoordinator(f.runtime,"SWITCH_LLDP",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    output=StringIO()
    def private(message):
        assert runtime_finite_private_command(message,coordinators={"SWITCH_LLDP":owner},site_id=site.site_id,launch_id=f.launch,running=lambda:True,output=output)
        return json.loads(output.getvalue().splitlines()[-1])
    def prepare(token,device,address):
        return private({"command":"prepare-runtime-collection","operation":"switch-lldp","request_id":token,
            "site_id":str(site.site_id),"launch_id":f.launch,"device_id":str(device),"address_id":str(address)})
    for token,device,address in (("a"*32,device_a,a),("b"*32,device_b,b)):
        result=prepare(token,device,address)
        assert result["status"]=="prepared",result
        if device==device_a:
            assert prepare("e"*32,device_a,alternate)["status"]=="failed"
        assert private({"command":"provide-switch-lldp-credential","request_id":token,
            "scope":result["scope"],"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
    assert prepare("c"*32,device_c,c)["status"]=="failed"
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
        runtime_finite_owners={"SWITCH_LLDP":owner}) as app, TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as workers:
        path="/api/v2/integer/catalog/switch-lldp"
        futures=[workers.submit(client.post,path+"/collect",params=query|{"device_id":str(device),"address_id":str(address)},
                     headers=headers|{"x-netconsole-switch-request":token}) for token,device,address in (("a"*32,device_a,a),("b"*32,device_b,b))]
        try:
            assert both.wait(6),"distinct native switch devices did not overlap"
            ready=client.get("/api/v2/integer/ready",headers=headers).json()
            assert ready["collection_finite_budget"]["dispatched_slots"]==2
            snapshot=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
            active=next(run for run in snapshot["other_runs"] if run["owner"]=="switch_lldp")["tasks"]
            assert len(active)==2 and all(row["state"]=="RUNNING" and row["individual_cancel_available"] for row in active),active
            assert len({row["session_id"] for row in active})==2
            if stop_first:
                first_owner=owner.exact_dispatch_owner(device_a,a,"a"*32)
                target=next(row for row in active if row["task_id"]==first_owner.last_task_id)
                stop_query=query|{"device_id":str(device_a),"address_id":str(a)}
                stop_headers=headers|{"x-netconsole-switch-request":"a"*32}
                assert client.post(path+"/collect/stop",params=stop_query,headers=headers).status_code==403
                assert client.post(path+"/collect/stop",params=stop_query|{"address_id":str(alternate)},headers=stop_headers).status_code==403
                assert client.post(path+"/collect/stop",params=stop_query,headers=headers|{"x-netconsole-switch-request":"b"*32}).status_code==403
                cancelled=client.post(path+"/collect/stop",params=stop_query,headers=stop_headers)
                assert cancelled.status_code==202 and cancelled.json()["drain"]=="DRAIN_PENDING",cancelled.text
                assert str(cancelled.json()["task_id"])==str(target["task_id"])
                assert str(cancelled.json()["session_id"])==str(target["session_id"])
                assert not owner.exact_dispatch_owner(device_b,b,"b"*32)._stop.is_set()
        finally:release.set()
        results=[future.result(timeout=8) for future in futures]
        assert results[1].status_code==200 and results[1].json()["status"]=="observed",results[1].text
        evidence=owner.read_collection_evidence(int(results[1].json()["task_id"]))
        assert evidence.task.state=="COMPLETED" and evidence.item.fact_count==1 and evidence.payload
        assert evidence.item.address_id==b and evidence.item.role=="BACKUP"
        if stop_first:
            first_owner=owner.exact_dispatch_owner(device_a,a,"a"*32)
            stopped=first_owner.task_snapshot()["tasks"][0]
            assert stopped["state"]=="CANCELLED",stopped
            proof=first_owner.read_collection_evidence(first_owner.last_task_id)
            assert proof.task.state=="CANCELLED" and proof.item.outcome=="CANCELLED" and proof.item.fact_count is None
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
            assert evidence.task.state=="COMPLETED" and evidence.item.fact_count==1 and evidence.payload
        assert closed==opened=={"192.0.2.81","192.0.2.83"}
        ready=client.get("/api/v2/integer/ready",headers=headers).json()
        assert ready["collection_finite_budget"]["dispatched_slots"]==0
        assert ready["collection_finite_budget"]["reserved_raw_bytes"]==0
        assert f.runtime.collector_guard_drained
        assert prepare("d"*32,device_a,alternate)["status"]=="prepared"
        assert owner.cancel("d"*32)


def test_zte_first_read_timeout_is_not_swallowed():
    from netmiko.exceptions import ReadTimeout
    class Unavailable:
        def send_command_timing(self, command, **kwargs):
            assert command == "show version"
            raise ReadTimeout("synthetic first command timed out")
    with pytest.raises(ReadTimeout):
        raw._capture_zte_lldp(Unavailable(), ResourceBudget(), lambda: ResourceSample(disk_free_bytes=1<<40), Event())


@pytest.mark.parametrize(("interruption", "ground_stop"), [
    ("observed_only", False),
    ("both_writes_locked", False),
    ("cancelled_write_locked", False),
    ("fallback_postcommit", False),
    ("both_writes_locked", True),
    ("cancelled_write_locked", True),
    ("fallback_postcommit", True),
])
def test_native_lldp_cold_current_preserves_last_confirmed_projection(ordinary,monkeypatch,interruption,ground_stop):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task,read_collection_raw_evidence
    f=ordinary;site=f.site
    device=site.register_device("Switch at interruption",kind="switch")
    address=site.register_management_address(device,"PRIMARY","192.0.2.81")
    write_device_metadata(site,device,vendor="H3C",model=None,serial=None,expected_updated_at_ns=None)
    for module in (raw,fixed):
        monkeypatch.setattr(module,"pin_persistent_windows_root",admission.pin_persistent_windows_root)
        monkeypatch.setattr(module,"_reserve_persistent_v2_collector",admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    original=raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *a,**kw:original(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    class Host:
        host="192.0.2.81"
        def send_command_timing(self,command,**kw):return (_HEADER+_ROW+_END).decode()
    locked = None
    lock_on_exit = False
    exits = []
    @contextmanager
    def session(slot,*,credential_provider,**kw):
        nonlocal locked
        assert credential_provider(slot).slot==slot and kw["vendor"]=="H3C"
        yield Host()
        exits.append(slot.session_id)
        if lock_on_exit and interruption!="fallback_postcommit":
            locked=sqlite3.connect(site.directory/"tasks.sqlite3",check_same_thread=False)
            locked.execute("BEGIN IMMEDIATE")
            if interruption=="cancelled_write_locked":
                owner.exact_dispatch_owner(device,address,"c"*32)._stop.set()
    monkeypatch.setattr(fixed,"open_native_switch_ssh_session",session)
    @contextmanager
    def live_scope(enrollment,**kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        try:yield view
        finally:view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    budget=ResourceBudget()
    def new_owner(runtime):
        return ProductRuntimeSwitchLldpCoordinator(runtime,"SWITCH_LLDP",budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    def prepare(owner,token):
        selected=owner.prepare(device,address,token)
        owner.provide(token,selected,22,"fixture","synthetic")
    owner=new_owner(f.runtime)
    def open_app(runtime,coord):
        return product.open_v2_persistent_catalog(runtime.enrollment,session_token="b"*32,launch_id=runtime.launch_id,
            live_static_enrollment=runtime.live_static_enrollment,runtime_admission=runtime,
            runtime_finite_owners={"SWITCH_LLDP":coord})
    path="/api/v2/integer/catalog/switch-lldp"
    params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"device_id":str(device),"address_id":str(address)}
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    prepare(owner,"b"*32)
    with open_app(f.runtime,owner) as app,TestClient(app) as client:
        first=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-switch-request":"b"*32})
        assert first.status_code==200 and first.json()["status"]=="observed",first.text
        first_task=int(first.json()["task_id"])
        current=client.get(path,params=params,headers=headers)
        assert current.json()["status"]=="observed"
        with f.runtime.hold_site() as (native_site,_,__):
            prior=read_collection_raw_evidence(native_site,first_task)
        # Keep the original valid Raw receipt/count; tamper only reported
        # Dynamic neighbor content and ensure the normal reader rejects it.
        with closing(site._open("dynamic",writable=True)) as db,db:
            original_json=db.execute("SELECT neighbors_json FROM switch_lldp_current WHERE device_id=? AND address_id=?",(device,address)).fetchone()[0]
            altered=json.loads(original_json);altered[0]["neighbor_sysname"]="UNOBSERVED"
            db.execute("UPDATE switch_lldp_current SET neighbors_json=? WHERE device_id=? AND address_id=?",
                (json.dumps(altered,sort_keys=True,separators=(",",":")),device,address))
        try:
            assert client.get(path,params=params,headers=headers).status_code==503
        finally:
            with closing(site._open("dynamic",writable=True)) as db,db:
                db.execute("UPDATE switch_lldp_current SET neighbors_json=? WHERE device_id=? AND address_id=?",(original_json,device,address))
        raw_path=site.directory/"raw"/prior[0].raw_locator
        raw_path.write_bytes(b"modified synthetic LLDP")
        try:
            assert client.get(path,params=params,headers=headers).status_code==503
        finally:
            raw_path.write_bytes(prior[1])
        assert client.get(path,params=params,headers=headers).json()==current.json()
        from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks

        commit=collection_tasks._commit_collection_finish
        def fail_before_commit(db,active_site,task,**fields):
            commit(db,active_site,task,**fields)
            if fields["outcome"]=="OBSERVED":
                raise sqlite3.OperationalError("injected interruption before atomic LLDP commit")
        attempted=[]
        original_finish=fixed.finish_collection_task
        original_publish=fixed.publish_native_switch_lldp
        def attempt_publish(*args,**kwargs):
            attempted.append("OBSERVED")
            return original_publish(*args,**kwargs)
        def attempt_finish(*args,**kwargs):
            attempted.append(kwargs["outcome"])
            result=original_finish(*args,**kwargs)
            if interruption=="fallback_postcommit" and kwargs["outcome"]=="RAW_ONLY":
                raise OSError("injected failure after fallback COMMIT")
            return result
        if interruption in {"observed_only", "fallback_postcommit"}:
            monkeypatch.setattr(collection_tasks,"_commit_collection_finish",fail_before_commit)
        if interruption!="observed_only":
            monkeypatch.setattr(fixed,"publish_native_switch_lldp",attempt_publish)
            monkeypatch.setattr(fixed,"finish_collection_task",attempt_finish)
            lock_on_exit=True
        prepare(owner,"c"*32)
        exact_headers=headers|{"x-netconsole-switch-request":"c"*32}
        expected_outcome="CANCELLED" if interruption=="cancelled_write_locked" else "RAW_ONLY"
        try:
            failed=client.post(path+"/collect",params=params,headers=exact_headers)
            if interruption=="observed_only":
                assert failed.status_code==200 and failed.json()["status"]=="raw_only",failed.text
                failed_task=int(failed.json()["task_id"])
            else:
                from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
                assert failed.status_code==503,failed.text
                assert attempted==(["CANCELLED"] if interruption=="cancelled_write_locked" else ["OBSERVED","RAW_ONLY"])
                exact_owner=owner.exact_dispatch_owner(device,address,"c"*32)
                failed_task=exact_owner.last_task_id
                session_id=exact_owner._drain_admission().session_id
                assert exits[-1]==session_id
                folder=site.directory/"raw"/"switch_lldp"/f"session-{session_id}"
                pair=tuple((folder/name).read_bytes() for name in ("1.raw","1.receipt"))
                assert pair[0]==_HEADER+_ROW+_END and pair[1]
                recover=path+"/collect/recover"
                assert client.post(recover,params=params,headers=headers).status_code==403
                assert client.post(recover,params=params|{"address_id":str(address+1)},headers=exact_headers).status_code==403
                stopped=client.post(path+"/collect/stop",params=params,headers=exact_headers)
                assert stopped.status_code==202 and stopped.json()["drain"]=="DRAIN_PENDING"
                assert not exact_owner.shutdown_drained
                with pytest.raises(RuntimeError,match="prepared-owner budget"):
                    prepare(owner,"e"*32)
                assert client.get(path,params=params,headers=headers).status_code==503
                with f.runtime.hold_site() as (native_site,_,__):
                    status=read_collection_task(native_site,failed_task)
                    indexed=read_collection_history_task(native_site,failed_task)
                    if interruption=="fallback_postcommit":
                        assert status.state=="RAW_ONLY" and indexed.outcome=="RAW_ONLY"
                    else:
                        assert status.state=="RUNNING" and indexed is None
                if interruption!="fallback_postcommit":
                    assert client.post(recover,params=params,headers=exact_headers).json()["status"]=="unconfirmed"
                assert tuple((folder/name).read_bytes() for name in ("1.raw","1.receipt"))==pair
        finally:
            lock_on_exit=False
            if locked is not None:
                locked.close()
        if interruption!="observed_only":
            ground_path = "/api/v2/integer/unattended/stop"
            ground_scope = {"site_id": str(site.site_id), "launch_id": f.launch}
            candidate=folder/"1.raw"
            candidate.write_bytes(pair[0]+b"tampered fixture")
            try:
                if ground_stop:
                    waiting = client.post(ground_path, params=ground_scope, headers=headers)
                    assert waiting.status_code == 202 and waiting.json()["state"] == "DRAIN_PENDING", waiting.text
                    assert exact_owner.index_recovery_pending
                else:
                    assert client.post(recover,params=params,headers=exact_headers).json()["status"]=="unconfirmed"
            finally:
                candidate.write_bytes(pair[0])
            def reject_another_write(*args,**kwargs):
                pytest.fail("exact retry must not rewrite an already indexed outcome")
            if interruption=="fallback_postcommit":
                from netconsole.backend import v2_product_runtime_switch_lldp as runtime_lldp
                monkeypatch.setattr(runtime_lldp,"finish_collection_task",reject_another_write)
            if ground_stop:
                stopped = client.post(ground_path, params=ground_scope, headers=headers)
                if stopped.status_code != 200:
                    # Finish the fixture through exact recovery so teardown preserves the stop assertion.
                    client.post(recover, params=params, headers=exact_headers)
                assert stopped.status_code == 200, stopped.text
                assert stopped.json()["owners"]["switch_lldp"]["drain"] == "DRAINED"
                assert not exact_owner.index_recovery_pending
            else:
                assert client.post(recover,params=params,headers=exact_headers).json()["status"]=="drained"
            from netconsole.backend import v2_product_runtime_switch_lldp as runtime_lldp
            monkeypatch.setattr(runtime_lldp,"finish_collection_task",reject_another_write)
            monkeypatch.setattr(fixed,"finish_collection_task",reject_another_write)
            if ground_stop:
                repeated = client.post(ground_path, params=ground_scope, headers=headers)
                assert repeated.status_code == 200, repeated.text
            else:
                assert client.post(recover,params=params,headers=exact_headers).json()["status"]=="drained"
            monkeypatch.setattr(runtime_lldp,"finish_collection_task",original_finish)
            monkeypatch.setattr(fixed,"finish_collection_task",original_finish)
            assert len(exits)==2
        with f.runtime.hold_site() as (native_site,_,__):
            assert read_collection_task(native_site,failed_task).state==expected_outcome
            retained=read_collection_raw_evidence(native_site,failed_task)
            assert retained[0].outcome==expected_outcome and retained[0].fact_count is None and retained[1]
            if interruption!="observed_only":
                assert retained[1:]==pair
                assert retained[0].observed_at_ns==json.loads(pair[1])["observed_at_ns"]
        with closing(site._open("dynamic")) as db:
            assert db.execute("SELECT evidence FROM switch_lldp_current WHERE device_id=? AND address_id=?",(device,address)).fetchone()==(prior[0].raw_receipt_sha256,)
    reopened=admission.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"d"*32)
    cold=new_owner(reopened)
    before={p:p.read_bytes() for p in site.directory.rglob("*") if p.is_file()}
    with open_app(reopened,cold) as app,TestClient(app) as client:
        response=client.get(path,params=params|{"requested_launch_id":reopened.launch_id},headers=headers)
        assert response.status_code==200,response.text
        assert response.json()==current.json()|{"launch_id":reopened.launch_id}
        with reopened.hold_site() as (native_site,_,__):
            assert read_collection_raw_evidence(native_site,first_task)==prior
            assert read_collection_raw_evidence(native_site,failed_task)==retained
    assert all(p.read_bytes()==value for p,value in before.items())
    monkeypatch.setattr(collection_tasks,"_commit_collection_finish",commit)
    final=admission.ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,"e"*32)
    recovered=new_owner(final)
    prepare(recovered,"d"*32)
    query=params|{"requested_launch_id":final.launch_id}
    with open_app(final,recovered) as app,TestClient(app) as client:
        third=client.post(path+"/collect",params=query,headers=headers|{"x-netconsole-switch-request":"d"*32})
        assert third.status_code==200 and third.json()["status"]=="observed",third.text
        assert client.get(path,params=query,headers=headers).json()["items"][0]["neighbor_sysname"]=="NEIGHBOR"
        with final.hold_site() as (native_site,_,__):
            assert read_collection_raw_evidence(native_site,first_task)==prior
            assert read_collection_raw_evidence(native_site,failed_task)==retained


@pytest.mark.parametrize("index_committed", [False, True])
@pytest.mark.parametrize("setup_failure", [False, True], ids=["sealed-raw", "setup-without-raw"])
def test_native_lldp_retries_close_failure_index_with_original_exit_probe(
    ordinary, monkeypatch, index_committed, setup_failure,
):
    from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
    from netconsole.backend import v2_product_runtime_ssh_drain as drain
    from netconsole.repositories import v2_persistent_collection_tasks as tasks

    site, runtime = ordinary.site, ordinary.runtime
    device = site.register_device("Switch with delayed close confirmation", kind="switch")
    address = site.register_management_address(device, "PRIMARY", "192.0.2.81")
    backup = site.register_management_address(device, "BACKUP", "192.0.2.82")
    write_device_metadata(site, device, vendor="H3C", model=None, serial=None, expected_updated_at_ns=None)
    for module in (raw, fixed):
        monkeypatch.setattr(module, "pin_persistent_windows_root", admission.pin_persistent_windows_root)
        monkeypatch.setattr(module, "_reserve_persistent_v2_collector", admission._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish_pair = raw._publish_approved_empty_pair
    monkeypatch.setattr(raw, "_publish_approved_empty_pair", lambda *args, **kwargs: publish_pair(
        *args, **kwargs, write_and_flush=lambda path, body: path.write_bytes(body),
    ))
    connections, commands, probes = [], [], []
    exit_confirmed = False

    class Host:
        host = "192.0.2.81"

        def send_command_timing(self, command, **kwargs):
            commands.append(command)
            return (_HEADER + _ROW + _END).decode()

    @contextmanager
    def session(slot, *, credential_provider, **kwargs):
        assert credential_provider(slot).slot == slot
        connections.append(slot.session_id)

        def confirm_exit():
            probes.append(slot.session_id)
            return exit_confirmed

        if setup_failure:
            raise HostFitApSshCloseUnconfirmed("injected native setup close failure", confirm_exit)
        yield Host()
        raise HostFitApSshCloseUnconfirmed("injected native close failure", confirm_exit)

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    commit = tasks._commit_collection_finish
    finish = fixed.finish_collection_task
    fail_index = True
    close_index_attempts = []
    close_times = []

    def interrupt_index(db, active_site, task, **terminal):
        commit(db, active_site, task, **terminal)
        if terminal["outcome"] == "DRAIN_UNCONFIRMED":
            close_index_attempts.append(task.task_id)
            close_times.append(terminal["completed"])
            if fail_index and not index_committed:
                raise sqlite3.OperationalError("injected interruption before commit of close evidence")

    def miss_ack(*args, **kwargs):
        finish(*args, **kwargs)
        if fail_index and index_committed and kwargs["outcome"] == "DRAIN_UNCONFIRMED":
            raise OSError("injected missing commit acknowledgment for close evidence")

    monkeypatch.setattr(tasks, "_commit_collection_finish", interrupt_index)
    monkeypatch.setattr(fixed, "finish_collection_task", miss_ack)
    monkeypatch.setattr(fixed, "open_native_switch_ssh_session", session)
    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)
    budget = ResourceBudget()
    owner = ProductRuntimeSwitchLldpCoordinator(runtime, "SWITCH_LLDP", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    token = "c" * 32
    selected = owner.prepare(device, address, token)
    owner.provide(token, selected, 22, "fixture", "synthetic")
    path = "/api/v2/integer/catalog/switch-lldp"
    params = {"site_id": str(site.site_id), "requested_launch_id": ordinary.launch,
              "device_id": str(device), "address_id": str(address)}
    headers = {DESKTOP_SESSION_HEADER: "b" * 32, "x-netconsole-switch-request": token}
    with product.open_v2_persistent_catalog(runtime.enrollment, session_token="b" * 32, launch_id=ordinary.launch,
        live_static_enrollment=runtime.live_static_enrollment, runtime_admission=runtime,
        runtime_finite_owners={"SWITCH_LLDP": owner}) as app, TestClient(app) as client:
        failed = client.post(path + "/collect", params=params, headers=headers)
        assert failed.status_code == 503, failed.text
        original = owner.exact_dispatch_owner(device, address, token)
        item = original._drain_admission()
        scheduler, lease = original._parked_scheduler
        assert scheduler.owns_parked_device(lease, original)
        release_device = scheduler.release_parked_device
        released = []

        def release_exact(key, parked_owner):
            released.append((key, parked_owner))
            return release_device(key, parked_owner)

        monkeypatch.setattr(scheduler, "release_parked_device", release_exact)
        expected_pending = "DRAIN_UNCONFIRMED" if index_committed else "RUNNING"

        def state():
            with runtime.hold_site() as (active_site, _, __):
                return tasks.read_collection_task(active_site, item.task_id).state

        assert state() == expected_pending
        recover = path + "/collect/recover"
        assert client.post(recover, params=params | {"address_id": str(backup)}, headers=headers).status_code == 403
        assert client.post(recover, params=params | {"device_id": str(device + 1)}, headers=headers).status_code == 403
        assert client.post(recover, params=params, headers=headers | {"x-netconsole-switch-request": "d" * 32}).status_code == 403
        assert probes == []
        fail_index = False
        waiting = client.post(recover, params=params, headers=headers)
        assert waiting.json()["status"] == "unconfirmed", waiting.text
        assert state() == expected_pending and close_index_attempts == [item.task_id]
        exit_confirmed = True
        raw_dir = site.directory / "raw" / "switch_lldp" / f"session-{item.session_id}"
        raw_path = raw_dir / "1.raw"
        receipt_path = raw_dir / "1.receipt"
        original_pair = raw_path.read_bytes(), receipt_path.read_bytes()
        if setup_failure:
            assert original_pair == (b"", b"")
        raw_path.write_bytes(original_pair[0] + b" altered fixture")
        try:
            blocked = client.post(recover, params=params, headers=headers)
            assert blocked.json()["status"] == "unconfirmed", blocked.text
            assert state() == expected_pending and close_index_attempts == [item.task_id]
            assert scheduler.owns_parked_device(lease, original)
        finally:
            raw_path.write_bytes(original_pair[0])
        if setup_failure:
            receipt_path.write_bytes(b"occupied receipt fixture")
        else:
            wrong_receipt = json.loads(original_pair[1])
            wrong_receipt["request"]["address_id"] = backup
            receipt_path.write_text(json.dumps(wrong_receipt, sort_keys=True, separators=(",", ":")), encoding="ascii")
        try:
            blocked = client.post(recover, params=params, headers=headers)
            assert blocked.json()["status"] == "unconfirmed", blocked.text
            assert state() == expected_pending and close_index_attempts == [item.task_id]
            assert scheduler.owns_parked_device(lease, original)
        finally:
            receipt_path.write_bytes(original_pair[1])
        confirm_drain = drain.confirm_collection_drain

        def miss_confirm_ack(*args, **kwargs):
            confirm_drain(*args, **kwargs)
            raise OSError("injected missing commit acknowledgment for drain confirmation")

        monkeypatch.setattr(drain, "confirm_collection_drain", miss_confirm_ack)
        waiting = client.post(recover, params=params, headers=headers)
        assert waiting.json()["status"] == "unconfirmed", waiting.text
        assert state() == "FAILED" and scheduler.owns_parked_device(lease, original)
        monkeypatch.setattr(drain, "confirm_collection_drain", confirm_drain)
        for _ in range(2):
            drained = client.post(recover, params=params, headers=headers)
            assert drained.json()["status"] == "drained", drained.text
        assert not scheduler.owns_parked_device(lease, original) and runtime.collector_guard_drained
        assert released == [(lease, original)]
        assert connections == [item.session_id] and commands == ([] if setup_failure else [raw._LLDP_COMMAND])
        assert probes == [item.session_id] * 2
        assert close_index_attempts == [item.task_id] * (1 if index_committed else 2)
        assert close_times == [close_times[0]] * len(close_index_attempts)
        if setup_failure:
            with runtime.hold_site() as (active_site, _, __):
                history = tasks.read_collection_history_task(active_site, item.task_id)
                assert history == tasks.CollectionHistoryItem(
                    item.task_id, item.session_id, item.site_id, item.operation, item.source_id,
                    item.generation_id, device, address, item.role, close_times[0], "FAILED", None,
                    None, None, None, None,
                )
                tasks.validate_collection_history_tasks_binding(active_site, (history,))
                with closing(active_site._open("tasks")) as db:
                    error, = db.execute("SELECT error_code FROM collection_admissions WHERE task_id = ?",
                        (item.task_id,)).fetchone()
                assert error.startswith(tasks._HOST_CLOSE_CONFIRMED_PREFIX)
                assert int(error.removeprefix(tasks._HOST_CLOSE_CONFIRMED_PREFIX)) >= close_times[0]
            assert (raw_path.read_bytes(), receipt_path.read_bytes()) == original_pair
        else:
            proof = owner.read_collection_evidence(item.task_id)
            assert (proof.task.state, proof.task.session_id, proof.item.device_id, proof.item.address_id, proof.item.fact_count) == (
                "FAILED", item.session_id, device, address, None,
            )
            with runtime.hold_site() as (active_site, _, __):
                assert tasks.read_collection_raw_evidence(active_site, item.task_id)[1:] == original_pair
        assert client.get(path, params=params, headers=headers).json()["status"] == "absent"


@pytest.mark.parametrize("operation", ["SWITCH_LLDP", "SWITCH_PORT_INVENTORY", "CONFIG_SAVE_FORCE"])
def test_exact_stop_keeps_parked_failed_owner_pending(operation):
    from threading import Lock
    from types import SimpleNamespace
    from unittest.mock import Mock

    from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
    from netconsole.backend.v2_product_runtime_ssh_drain import RuntimeFiniteSshDrainCoordinator
    from netconsole.core.v2_collection_scheduler import CollectionScheduler, ScheduleAdmission
    from netconsole.repositories.v2_persistent_collection_tasks import CollectionTaskStatus

    coordinator = RuntimeFiniteSshDrainCoordinator()
    coordinator.operation = operation
    task = CollectionTaskStatus(11, 12, operation, "FAILED", "FAILED", None, 42)
    native = SimpleNamespace(task_id=11, session_id=12, site_id=1, operation=operation)
    owner = SimpleNamespace(
        unattended_state="DRAIN_UNCONFIRMED", shutdown_drained=False,
        _drain_admission=Mock(return_value=native), read_control_task=Mock(return_value=task), request_shutdown=Mock(),
    )
    coordinator._prepared = {"original": SimpleNamespace(owner=owner, device_id=9)}
    coordinator._lock = Lock()
    scheduler = CollectionScheduler(max_active=1, max_queue=1, raw_budget_bytes=32)
    job_id = catalog_collection_job_id(operation, 1, 9)

    def park(exact_owner):
        accepted, future = scheduler.submit(
            job_id, "1:9", lambda _stop: scheduler.park_device("1:9", exact_owner),
            owner_token=exact_owner, estimated_raw_bytes=1,
        )
        assert accepted == ScheduleAdmission.ACCEPTED and future is not None
        future.result(timeout=5)
        assert not scheduler.owns_job(job_id, exact_owner)
        assert scheduler.owns_parked_device("1:9", exact_owner)

    try:
        park(owner)
        pending = coordinator.cancel_exact_task(scheduler, 11, 12)
        assert (pending["state"], pending["drain"], pending["individual_cancel_available"]) == (
            "FAILED", "DRAIN_PENDING", True,
        )
        owner.request_shutdown.assert_called_once_with()
        assert scheduler.owns_parked_device("1:9", owner)

        # Stand in for a subsequent exact recovery releasing the original owner.
        assert scheduler.release_parked_device("1:9", owner)
        owner.unattended_state, owner.shutdown_drained = "ATTEMPTED", True
        successor = object()
        park(successor)
        drained = coordinator.cancel_exact_task(scheduler, 11, 12)
        assert (drained["drain"], drained["individual_cancel_available"]) == ("DRAINED", False)
        owner.request_shutdown.assert_called_once_with()
        assert scheduler.owns_parked_device("1:9", successor)
        assert scheduler.release_parked_device("1:9", successor)
        assert coordinator.cancel_exact_task(scheduler, 11, 12) == drained
    finally:
        scheduler.shutdown()
