from contextlib import closing, contextmanager
from hashlib import sha256
from io import StringIO
import json
from threading import Event
from time import monotonic,sleep

import pytest
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as product
from netconsole.backend import v2_product_runtime_config_snapshot as owner_module
from netconsole.backend import v2_product_ssh_credentials as local_ssh
from netconsole.backend import v2_product_local_source as profile
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_config_batch import runtime_config_batch_private_command
from netconsole.application.rail_transit import v2_config_snapshot_capture as capture
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa:F401
from test_v2_product_runtime_optical import ordinary  # noqa:F401
from test_v2_runtime_metadata_write import admitted  # noqa:F401
from test_v2_config_snapshot_capture import _RUNNING,_SAVED

def test_selected_configuration_group_preflight_and_shared_actual_tasks(ordinary,monkeypatch):
    f=ordinary;site=f.site
    targets=[]
    for name,ip,kind in (("batch switch","192.0.2.81","switch"),("batch AC","192.0.2.82","ac")):
        device=site.register_device(name,kind=kind)
        address=site.register_management_address(device,"PRIMARY",ip)
        targets.append(dict(device_id=str(device),address_id=str(address),role="PRIMARY",address=ip))
    vault={}
    def protect(payload,entropy):
        cipher=sha256(payload+entropy).digest();vault[(cipher,entropy)]=payload;return cipher
    monkeypatch.setattr(local_ssh,"protect_windows_data",protect)
    monkeypatch.setattr(local_ssh,"unprotect_windows_data",lambda c,e:vault[(c,e)])
    monkeypatch.setattr(local_ssh,"_protected_profile",profile._protected_profile)
    monkeypatch.setattr(local_ssh,"_write_marker_handle",lambda p,b:p.write_bytes(b))
    store=local_ssh.ProductSshCredentialStore(f.runtime)
    def save(item):
        store.save(int(item["device_id"]),int(item["address_id"]),local_ssh.SshConfiguration(22,"fixture","synthetic"))
    save(targets[0])
    monkeypatch.setattr(capture,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    publish=owner_module._publish_approved_empty_pair
    monkeypatch.setattr(owner_module,"_publish_approved_empty_pair",lambda *a,**kw:publish(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    calls=[]; entered=Event();release=Event();blocking=Event()
    running=_RUNNING.replace("return","interface GigabitEthernet1/0/1\r\n description ERROR: uplink lost\r\nreturn")
    saved=_SAVED.replace("return","interface GigabitEthernet1/0/1\r\n description unknown command counter\r\nreturn")
    class Host:
        def __init__(self,address):self.host=address
        def send_command_timing(self,command,**kwargs):
            calls.append((self.host,command))
            if blocking.is_set():
                entered.set();assert release.wait(5)
            return running if command==capture.CONFIG_COMMANDS[0][1] else saved
    monkeypatch.setattr(owner_module,"_open_direct",lambda address,*a,**kw:(Host(address),object()))
    monkeypatch.setattr(owner_module,"_close_owned",lambda *_:None)
    budget=ResourceBudget()
    owner=owner_module.ProductRuntimeConfigSnapshotCoordinator(f.runtime,"CONFIG_SNAPSHOT",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    @contextmanager
    def live_scope(enrollment,**kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        try:yield view
        finally:view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    scope={"site_id":str(site.site_id),"requested_launch_id":f.launch}
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    path="/api/v2/integer/catalog/config-snapshot"
    def start(token):
        output=StringIO()
        assert runtime_config_batch_private_command({"command":"start-config-batch","request_id":token,"site_id":str(site.site_id),"launch_id":f.launch,"targets":targets},
            owner=owner,site_id=site.site_id,launch_id=f.launch,running=lambda:True,output=output)
        assert json.loads(output.getvalue())["status"]=="accepted"
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token="b"*32,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"CONFIG_SNAPSHOT":owner}) as app:
      with TestClient(app) as client:
        def finished():
            end=monotonic()+10
            while monotonic()<end:
                response=client.get(path+"/batch",params=scope,headers=headers)
                assert response.status_code==200,response.text
                result=response.json()
                if result["status"] not in {"running","preflight"}:return result
                sleep(.025)
            raise AssertionError("group did not finalize")
        preview=client.get(path+"/batch-targets",params=[*scope.items(),("role","BACKUP"),*[("device_id",t["device_id"]) for t in targets]],headers=headers)
        assert preview.status_code==200,preview.text
        assert [x["reason"] for x in preview.json()["items"]]==["requested_address_missing"]*2
        start("c"*32);result=finished()
        assert result["status"]=="partial"
        assert [x["state"] for x in result["items"]]==["not_submitted","blocked"]
        assert not calls and all(x["task_id"] is None for x in result["items"])
        save(targets[1]);start("d"*32);result=finished()
        assert result["status"]=="completed",result
        assert len(calls)==4 and [c[0] for c in calls]==[targets[0]["address"]]*2+[targets[1]["address"]]*2
        for target,item in zip(targets,result["items"],strict=True):
            assert item["state"]=="observed" and item["fact_count"]==2 and item["raw_receipt_sha256"]
            response=client.get(path+"/"+item["task_id"],params=scope|{k:target[k] for k in ("device_id","address_id")},headers=headers)
            assert response.status_code==200,response.text
            body=response.json()
            assert "description ERROR: uplink lost" in body["running"]
            assert "description unknown command counter" in body["saved"]
            selected=scope|{k:target[k] for k in ("device_id","address_id")}
            comparison=client.get(path+"/compare",params=selected|{
                "task_id":item["task_id"],"config_type":"saved",
                "right_device_id":target["device_id"],"right_address_id":target["address_id"],
                "right_task_id":item["task_id"],"right_config_type":"running",
            },headers=headers)
            assert comparison.status_code==200,comparison.text
            assert comparison.json()["left"]["content"]==body["saved"]
            assert comparison.json()["right"]["content"]==body["running"]
            exported=client.get(path+"/"+item["task_id"]+"/export",
                params=selected|{"config_type":"running","format":"txt"},headers=headers)
            assert exported.status_code==200 and exported.content==body["running"].encode("utf-8")
            cold=owner_module.ProductRuntimeConfigSnapshotCoordinator(f.runtime,"CONFIG_SNAPSHOT",budget=budget,
                sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
            assert cold.snapshot_content(int(target["device_id"]),int(target["address_id"]),int(item["task_id"]))["running"]==body["running"]

        blocking.set();start("e"*32)
        try:
            assert entered.wait(5)
            stopped=client.post(path+"/batch/stop",params=scope|{"batch_id":"e"*32},headers=headers)
            assert stopped.status_code==200,stopped.text
        finally:release.set()
        result=finished()
        assert result["status"]=="cancelled",result
        assert result["items"][0]["state"]=="raw_only",result
        assert result["items"][0]["raw_receipt_sha256"]
        assert result["items"][1]["state"]=="not_submitted" and result["items"][1]["task_id"] is None
        assert len(calls)==5



def test_config_batch_rejects_corrected_address_before_admitting_tasks(admitted, monkeypatch):
    from netconsole.backend import v2_product_runtime_admission as admission
    from netconsole.backend import v2_product_runtime_config_snapshot_recovery as recovery
    from netconsole.repositories.v2_persistent_device_import import create_device_import, preview_device_import

    runtime = admitted.owner
    device, address = admitted.device, 1

    def register_anchor(site):
        anchor = site.save_device("Source anchor", kind="switch", org_id=admitted.line, primary_address="192.0.2.2")
        with closing(site._open("static")) as db:
            anchor_address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (anchor,)).fetchone()
        return anchor, anchor_address

    with runtime.metadata_writer().open(runtime=runtime) as writer:
        anchor = writer.mutate(register_anchor)
    for module in (profile, admission):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, payload: path.write_bytes(payload))
    monkeypatch.setattr(recovery, "_protected_profile", profile._protected_profile)
    runtime.register_local_source(*anchor)
    preview_target = runtime.preview_target(device, address)
    assert preview_target.address == "192.0.2.1"

    def correct_address(ip):
        source = f"名称\t类型\t主地址\t备用地址\nbefore\tswitch\t{ip}\t\n"
        destination = (admitted.line, "line", "line", None)
        with runtime.hold_site() as (site, _, __):
            preview = preview_device_import(site, source, destination, "DEVICE_NAME", "UPDATE_ONLY")
        assert not preview["errors"]
        with runtime.metadata_writer().open(runtime=runtime) as writer:
            writer.mutate(lambda site: create_device_import(
                site, source, destination, preview["preview_digest"], "DEVICE_NAME", "UPDATE_ONLY",
            ))

    def stored_evidence():
        directory = admitted.site.directory
        databases = tuple((directory / f"{name}.sqlite3").read_bytes() for name in ("tasks", "history", "dynamic"))
        return databases, tuple(sorted((directory / "raw").rglob("*")))

    original_evidence = stored_evidence()
    visited = []

    def credential_status(_store, device_id, address_id):
        assert (device_id, address_id) == (device, address)
        visited.append((device_id, address_id))
        if len(visited) == 2:
            correct_address("192.0.2.4")
        return {"configured": True, "unreadable": False, "role": preview_target.role,
                "address": preview_target.address, "scope_key": "synthetic"}

    monkeypatch.setattr(local_ssh.ProductSshCredentialStore, "status", credential_status)
    monkeypatch.setattr(owner_module, "_open_direct", lambda *_a, **_kw: pytest.fail("stale batch opened SSH"))
    budget = ResourceBudget()
    owner = owner_module.ProductRuntimeConfigSnapshotCoordinator(
        runtime, "CONFIG_SNAPSHOT", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    launch = runtime.launch_id
    scope = {"site_id": str(admitted.site.site_id), "requested_launch_id": launch}
    token = "a" * 32
    with product.open_v2_persistent_catalog(
        runtime.enrollment, session_token=token, launch_id=launch, runtime_admission=runtime,
        live_static_enrollment=runtime.live_static_enrollment, runtime_finite_owners={"CONFIG_SNAPSHOT": owner},
    ) as app, TestClient(app) as client:
        output = StringIO()
        assert runtime_config_batch_private_command({
            "command": "start-config-batch", "request_id": "b" * 32, "site_id": scope["site_id"], "launch_id": launch,
            "targets": [{"device_id": str(device), "address_id": str(address), "role": preview_target.role,
                         "address": preview_target.address}],
        }, owner=owner, site_id=admitted.site.site_id, launch_id=launch, running=lambda: True, output=output)
        assert json.loads(output.getvalue())["status"] == "accepted"
        for _ in range(200):
            response = client.get("/api/v2/integer/catalog/config-snapshot/batch", params=scope,
                                  headers={DESKTOP_SESSION_HEADER: token})
            assert response.status_code == 200, response.text
            result = response.json()
            if result["status"] not in {"preflight", "running"}:
                break
            sleep(.025)
        else:
            pytest.fail("group did not finalize")

    assert visited == [(device, address)] * 2
    assert runtime.preview_target(device, address).address == "192.0.2.4"
    with runtime.hold_site() as (site, _, __), closing(site._open("static")) as db:
        binding = db.execute("SELECT 1 FROM source_device_bindings WHERE device_id=?", (device,)).fetchone()
    item, = result["items"]
    assert (binding, item["task_id"], item["session_id"]) == (None, None, None), result
    assert stored_evidence() == original_evidence
    correct_address("192.0.2.5")
    assert runtime.preview_target(device, address).address == "192.0.2.5"
