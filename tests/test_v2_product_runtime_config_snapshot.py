from contextlib import closing,contextmanager
from io import StringIO
import json

import pytest
from threading import Event
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as product
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER

from netconsole.application.rail_transit import v2_config_snapshot_capture as capture
from netconsole.backend import v2_product_runtime_config_snapshot as owner_module
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_config_snapshot_capture import _RUNNING,_SAVED


def test_runtime_config_exact_private_prepare_raw_facts_and_rejected_capture(ordinary,monkeypatch):
    f=ordinary;site=f.site
    device=site.register_device("Config switch",kind="switch")
    primary=site.register_management_address(device,"PRIMARY","192.0.2.81")
    backup=site.register_management_address(device,"BACKUP","192.0.2.82")
    monkeypatch.setattr(capture,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    publish=owner_module._publish_approved_empty_pair
    monkeypatch.setattr(owner_module,"_publish_approved_empty_pair",lambda *a,**kw:publish(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    commands=[];results=[_RUNNING,_SAVED]
    class Host:
        host="192.0.2.82"
        def send_command_timing(self,command,**kwargs):
            commands.append(command)
            return results[(command==capture.CONFIG_COMMANDS[1][1])]
    sessions=[]
    def open_session(address,credential,*args,**kwargs):
        assert address=="192.0.2.82" and credential.port==22 and credential.username=="fixture"
        sessions.append("open")
        return Host(),object()
    monkeypatch.setattr(owner_module,"_open_direct",open_session)
    monkeypatch.setattr(owner_module,"_close_owned",lambda *_:sessions.append("closed"))
    budget=ResourceBudget()
    owner=owner_module.ProductRuntimeConfigSnapshotCoordinator(f.runtime,"CONFIG_SNAPSHOT",budget=budget,sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    output=StringIO()
    def private(message):
        assert runtime_finite_private_command(message,coordinators={"CONFIG_SNAPSHOT":owner},site_id=site.site_id,
            launch_id=f.launch,running=lambda:True,output=output)
        return json.loads(output.getvalue().splitlines()[-1])
    def prepare(token):
        result=private({"command":"prepare-runtime-collection","operation":"config-snapshot","request_id":token,
            "site_id":str(site.site_id),"launch_id":f.launch,"device_id":str(device),"address_id":str(backup)})
        assert result["status"]=="prepared"
        scope=result["scope"]
        assert scope["address"]=="192.0.2.82" and scope["role"]=="BACKUP"
        assert private({"command":"provide-config-snapshot-credential","request_id":token,"scope":scope,
            "port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
    prepare("b"*32)
    with pytest.raises(PermissionError):
        owner.run(device,primary,dispatch_id="b"*32)
    assert not sessions
    @contextmanager
    def live_scope(enrollment,**kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        try:yield view
        finally:view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"device_id":str(device),"address_id":str(backup)}
    headers={DESKTOP_SESSION_HEADER:"b"*32}
    path="/api/v2/integer/catalog/config-snapshot"
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token="b"*32,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"CONFIG_SNAPSHOT":owner}) as app:
      with TestClient(app) as client:
        assert client.post(path+"/collect",params=params,headers=headers).status_code==403
        assert client.post(path+"/collect",params=params|{"address_id":str(primary)},headers=headers|{"x-netconsole-config-snapshot-request":"b"*32}).status_code==403
        assert not sessions
        response=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-config-snapshot-request":"b"*32})
        assert response.status_code==200,response.text
        first=response.json()
        assert first["status"]=="observed" and first["count"]==2
        assert client.get(path,params=params,headers=headers).json()["items"][0]["task_id"]==first["task_id"]
        body=client.get(path+"/"+first["task_id"],params=params,headers=headers).json()
        assert "SYNTHETIC" in body["running"] and "SAVED" in body["saved"]
        assert client.get(path+"/"+first["task_id"],params=params|{"address_id":str(primary)},headers=headers).status_code==503
        task_scope={"site_id":str(site.site_id),"launch_id":f.launch}
        snapshot=client.get("/api/v2/integer/unattended/tasks",params=task_scope,headers=headers).json()
        assert snapshot["other_runs"][0]["owner"]=="config_snapshot"
        # Cold owner object has no current-launch retained results, yet exact selected persistent snapshots remain available.
        cold=owner_module.ProductRuntimeConfigSnapshotCoordinator(f.runtime,"CONFIG_SNAPSHOT",budget=budget,
            sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
        assert cold.snapshot_content(device,backup,int(first["task_id"]))["running"]==body["running"]
        results[1]="% Unrecognized command"
        prepare("c"*32)
        response=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-config-snapshot-request":"c"*32})
        assert response.status_code==200,response.text
        second=response.json()
        assert second["status"]=="raw_only" and second["count"] is None
        assert client.get(path+"/"+second["task_id"],params=params,headers=headers).status_code==503
        evidence=owner.read_collection_evidence(int(second["task_id"]))
        assert [record["output"] for record in json.loads(evidence.payload)["commands"]]==results
        assert owner.read_collection_evidence(int(first["task_id"])).task.state=="COMPLETED"

    assert sessions==["open","closed","open","closed"] and commands==[cmd for _,cmd in capture.CONFIG_COMMANDS]*2
    with closing(site._open("history")) as db:
        assert db.execute("SELECT config_type FROM config_snapshot_facts ORDER BY config_type").fetchall()==[("running",),("saved",)]
    assert "synthetic" not in output.getvalue()
    owner.request_shutdown()
    assert owner.shutdown_drained
