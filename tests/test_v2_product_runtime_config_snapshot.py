from contextlib import closing
from io import StringIO
import json

import pytest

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
    first=owner.run(device,backup,dispatch_id="b"*32)
    assert first["outcome"]=="OBSERVED" and first["fact_count"]==2
    assert sessions==["open","closed"] and commands==[cmd for _,cmd in capture.CONFIG_COMMANDS]
    evidence=owner.read_collection_evidence(int(first["task_id"]))
    assert evidence.task.state=="COMPLETED"
    assert [record["output"] for record in json.loads(evidence.payload)["commands"]]==results
    with closing(site._open("history")) as db:
        assert db.execute("SELECT config_type FROM config_snapshot_facts ORDER BY config_type").fetchall()==[("running",),("saved",)]
    results[1]="% Unrecognized command"
    prepare("c"*32)
    second=owner.run(device,backup,dispatch_id="c"*32)
    assert second["outcome"]=="RAW_ONLY" and second["fact_count"]==0
    evidence=owner.read_collection_evidence(int(second["task_id"]))
    assert [record["output"] for record in json.loads(evidence.payload)["commands"]]==results
    with closing(site._open("history")) as db:
        assert db.execute("SELECT count(*) FROM config_snapshot_facts").fetchone()==(2,)
    assert "synthetic" not in output.getvalue()
    owner.request_shutdown()
    assert owner.shutdown_drained
