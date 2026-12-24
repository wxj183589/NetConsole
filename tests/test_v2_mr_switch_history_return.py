"""Native switch-history distinct Raw/Facts return and checkpoint replay."""
from contextlib import ExitStack, closing
from hashlib import sha256
import os
from threading import Event
import json
import pytest

from test_v2_persistent_mr_mesh_link import native_mr  # noqa: F401
from netconsole.application.rail_transit import v2_machine_transfer as transfer,v2_persistent_mr_mesh_link as mesh
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import bind_existing_collection_task,transition_collection_task,read_collection_raw_evidence
from netconsole.repositories.v2_imported_mesh_timeline import read_imported_mesh_timeline
from netconsole.backend.v2_product_runtime_mr_history import verified_peer_command

OP="MR_MESH_SWITCH_HISTORY"
PAYLOAD=(b"<MR>display wlan mesh-link switch-history\n Peer Name Peer MAC Reason In/Out RSSI Switched At ActiveTime\n"
         b" bc5a-3457-cde0 bc5a-3457-cdef(A) N/A 54/0 01-01 00:00:01 01h 07m 41s\n"
         b" 0000-0000-0000(A) Link establish 0/0 12-31 23:59:59 00h 00m 07s\n<MR>\n")


@pytest.mark.parametrize("native_mr",[OP],indirect=True)
@pytest.mark.parametrize("stage",["before_raw","after_facts","after_terminal"])
def test_native_mr_switch_history_peer_return(tmp_path,monkeypatch,native_mr,stage):
    sender,slot,raw,receipt,events,confirm=native_mr
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _publish_approved_empty_pair
    from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample
    monkeypatch.setattr(dispatch,"_reserve_persistent_v2_collector",mesh._reserve_persistent_v2_collector)
    monkeypatch.setattr(dispatch,"pin_persistent_windows_root",mesh.pin_persistent_windows_root)
    def flush(path,data):
        events.append(path.name)
        with path.open("rb+") as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
    monkeypatch.setattr(dispatch,"_publish_approved_empty_pair",lambda root,folder,**kwargs:
        _publish_approved_empty_pair(root,folder,write_and_flush=flush,**kwargs))
    class Host:
        host=slot.address
        def send_command_timing(self,command,**kwargs):
            assert command=="display wlan mesh-link switch-history"
            return PAYLOAD.decode()
    budget=ResourceBudget()
    projection=dispatch.capture_mr_mesh(slot,session=Host(),budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1),stop=Event())
    assert events==["1.raw","1.receipt"] and mesh.project_mr_mesh(projection)==2
    source,generation=slot.target.source.source_id,slot.target.source.generation_id
    view=_ReadOnlySite(sender.directory,sender.site_id,Event())
    admission=bind_existing_collection_task(view,task_id=slot.task_id,session_id=slot.session_id,operation=OP,
        source_id=source,generation_id=generation,device_id=slot.target.device_id,address_id=slot.target.address_id,role=slot.target.role)
    transition_collection_task(view,admission,expected="DISPATCH_CLAIMED",state="COMPLETED")
    operation=frozenset({OP})
    facts,raws,selected=transfer.capture_machine_return_facts(view,source_id=source,generation_id=generation,
        exported_task_ids=[],read_raw_pair=lambda item:(raw.read_bytes(),receipt.read_bytes()),operations=operation)
    assert selected=={slot.task_id} and len(facts)==1
    assert [row["reported_switched_at"] for row in facts[0]["items"]]==["01-01 00:00:01","12-31 23:59:59"]
    assert facts[0]["operation"]==OP and "reported_link_state" not in facts[0]["items"][0]
    received=facts[0]["observed_at_ns"]
    host_root=tmp_path/"host";host_root.mkdir()
    host=foundation.PersistentIntegerSite(host_root,sender.site_id);host.directory.mkdir()
    foundation._build_integer_site(host.directory,host.site_id,include_formal_mr_mesh=True,include_formal_mr_switch_history=True)
    assert host.register_source("sender")==source and host.enroll_source_generation(source)==generation
    host.save_device("other",kind="switch")
    resource={"op":"upsert","local_id":slot.target.device_id,"expected_revision":0,"name":"returned MR","kind":"mr","org_id":None,
              "primary_address":None,"backup_address":slot.address,"controller_local_id":None,"ports":[]}
    package=tmp_path/"switch-return.zip"
    # Use the actual receiver package/ledger, with a terminal acknowledgement
    # later than the original command reception.
    facts[0]["terminal_at_ns"]=received+1_000_000_000
    transfer.export_machine_return(package,site_id=sender.site_id,source_id=source,generation_id=generation,base_revision=0,revision=1,
                                   resources=[resource],facts=facts,raw=raws)
    with pytest.raises(PermissionError):
        transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=frozenset({"MR_MESH_LINK"}))
    finish,write=transfer.finish_collection_task,transfer._write_raw
    def interrupted(*a,**kw):
        if stage=="after_terminal":finish(*a,**kw)
        raise OSError("interruption")
    def interrupted_raw(*a,**kw):raise OSError("interruption")
    monkeypatch.setattr(transfer,"finish_collection_task",interrupted if stage!="before_raw" else finish)
    monkeypatch.setattr(transfer,"_write_raw",interrupted_raw if stage=="before_raw" else write)
    with pytest.raises(OSError,match="interruption"):
        transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
    pending=host.directory/"raw/machine-transfer/import-pending.json"
    preserved=json.loads(pending.read_bytes())["inflight"]
    monkeypatch.setattr(transfer,"finish_collection_task",finish)
    monkeypatch.setattr(transfer,"_write_raw",write)
    host=foundation.PersistentIntegerSite(host_root,sender.site_id)
    imported=transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
    assert imported.task_bindings==((preserved[0],preserved[1]),) and not pending.exists()
    mapped=dict(imported.device_bindings)[slot.target.device_id];assert mapped!=slot.target.device_id
    reopened=_ReadOnlySite(host.directory,host.site_id,Event())
    bound,payload,body=read_collection_raw_evidence(reopened,imported.task_bindings[0][1])
    assert bound.operation==OP and payload==PAYLOAD and json.loads(body)["source_receipt"]==receipt.read_text()
    page,more=read_imported_mesh_timeline(reopened,operation=OP,device_id=mapped,address_id=bound.address_id,role="BACKUP",
        start=received-1,before=received+1)
    assert not more and page==((bound,received),)
    with mesh.pin_persistent_windows_root(slot.reservation.enrollment.root) as root:
        command=verified_peer_command(reopened,root,bound,received,operation=OP)
    assert command["observation_semantics"]=="DEVICE_REPORTED_SWITCH_HISTORY"
    assert command["origin"]=="MACHINE_RETURN" and command["historical_role"]=="BACKUP"
    assert command["raw_sha256"]==sha256(PAYLOAD).hexdigest() and command["original_receipt_sha256"]==sha256(receipt.read_bytes()).hexdigest()
    assert all(row["event_at_ns"] is None and row["ap_device_id"] is None for row in command["observations"])
    assert [row["reported_switched_at"] for row in command["observations"]]==["01-01 00:00:01","12-31 23:59:59"]
    with closing(reopened._open("history")) as db:
        assert db.execute("SELECT count(*) FROM mr_mesh_link_observations").fetchone()==(0,)
        assert db.execute("SELECT count(*) FROM mr_mesh_switch_history_facts").fetchone()==(2,)
    repeat=transfer.import_machine_return(host,package,source_id=source,generation_id=generation,allowed_operations=operation)
    assert not repeat.imported and repeat.task_bindings==imported.task_bindings
    if stage=="after_terminal":
        from fastapi.testclient import TestClient
        from test_v2_persistent_collector_lease import enrolled
        from test_v2_product_runtime_heartbeat import runtime_site_fixture
        from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
        from netconsole.backend import v2_persistent_catalog as catalog
        from netconsole.repositories.v2_config_snapshot_schema import upgrade_stopped_config_schema
        import shutil
        receiver_tmp=tmp_path/"runtime-receiver";receiver_tmp.mkdir()
        receiver_fixture=enrolled.__wrapped__(monkeypatch,receiver_tmp)
        runtime,leaf,*_=runtime_site_fixture(monkeypatch,receiver_tmp,receiver_fixture,writable_receipt=True)
        backup=receiver_tmp/"stopped-backup";backup.mkdir()
        for name in ("tasks.sqlite3","history.sqlite3"):
            shutil.copyfile(leaf/name,backup/name)
        upgrade_stopped_config_schema(_ReadOnlySite(leaf,sender.site_id,Event()),backup_root=backup,
            recheck_stopped=lambda:True,capability="MR_SWITCH_HISTORY_SCHEMA_V1")
        receiver=foundation.PersistentIntegerSite(runtime.enrollment.root,runtime.enrollment.site_id)
        assert receiver.register_source("sender")==source and receiver.enroll_source_generation(source)==generation
        with runtime.metadata_writer().open(runtime=runtime) as session:
            imported2=transfer.import_machine_return(session.site,package,source_id=source,generation_id=generation,allowed_operations=operation,
                static_stage=lambda fn:session.mutate(fn,managed_transfer=True))
        cold=ProductRuntimeAdmission(runtime._selection,runtime._receipt,"b"*32)
        view2=_ReadOnlySite(receiver.directory,receiver.site_id,Event())
        item2,_,_=read_collection_raw_evidence(view2,imported2.task_bindings[0][1])
        token="a"*32
        with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
                runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
            url="/api/v2/integer/history-index/mr-mesh-switch-history-return"
            params={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,"device_id":str(item2.device_id),
                    "address_id":str(item2.address_id)}
            window=params|{"role":"BACKUP","from_ns":str(received-1),"before_ns":str(received+1)}
            headers={"x-netconsole-session":token}
            assert client.get(url+"/observations",params=window).status_code==401
            result=client.get(url+"/observations",params=window,headers=headers)
            assert result.status_code==200,result.text
            peer,=result.json()["items"]
            assert peer["observation_semantics"]=="DEVICE_REPORTED_SWITCH_HISTORY" and peer["received_ns"]==str(received)
            assert peer["terminal_at_ns"]==str(received+1_000_000_000) and peer["source_id"]==source and peer["generation_id"]==generation
            assert client.get(url+"/observations",params=window|{"role":"PRIMARY"},headers=headers).status_code==403
            raw_result=client.get(url+f"/{item2.task_id}/raw",params=params,headers=headers)
            assert raw_result.status_code==200 and raw_result.content==PAYLOAD
            assert raw_result.headers["x-netconsole-raw-payload-sha256"]==sha256(PAYLOAD).hexdigest()
            report_url="/api/v2/integer/history-index/ap-connection-command-reports"
            report_scope=params|{"role":"BACKUP","origin":"MACHINE_RETURN","received_from_ns":str(received-1),
                                 "received_before_ns":str(received+1),"source_id":str(source),"generation_id":str(generation)}
            report=client.get(report_url,params=report_scope,headers=headers)
            assert report.status_code==200,report.text
            page=report.json()
            assert page["command_count"]==1 and page["cursor_scope"]=="VERIFIED_COMMAND_RECEIVED_NS_TASK_ID_NOT_REPORT_TIME"
            assert [r["reported_time_text"] for r in page["items"]]==["01-01 00:00:01","12-31 23:59:59"]
            assert [r["reported_ordinal"] for r in page["items"]]==[1,2]
            for r in page["items"]:
                assert r["origin"]=="MACHINE_RETURN" and r["source_id"]==source and r["generation_id"]==generation
                assert r["received_ns"]==str(received) and r["terminal_at_ns"]==str(received+1_000_000_000)
                assert r["event_kind"] is None and r["event_at_ns"] is None and r["ap_device_id"] is None
                assert r["original_receipt_sha256"]==sha256(receipt.read_bytes()).hexdigest()
                assert r["raw_sha256"]==sha256(PAYLOAD).hexdigest()
            missing=client.get(report_url,params=report_scope|{"source_id":"999"},headers=headers)
            assert missing.status_code==200 and missing.json()["items"]==[]
            assert client.get(report_url,params=report_scope|{"role":"PRIMARY"},headers=headers).status_code==403
            assert client.get(report_url,params=report_scope|{"after_received_ns":str(received),"after_task_id":"999"},headers=headers).status_code==503

    changed=tmp_path/"forged.zip"
    facts[0]["items"][0]["reported_switched_at"]="01-02 00:00:01"
    with pytest.raises(ValueError,match="Facts differ"):
        transfer.export_machine_return(changed,site_id=sender.site_id,source_id=source,generation_id=generation,base_revision=1,revision=2,
                                       resources=[],facts=facts,raw=raws)


@pytest.mark.parametrize("native_mr",[OP],indirect=True)
def test_switch_history_export_checkpoint_requires_same_operation(native_mr,tmp_path,monkeypatch):
    from contextlib import contextmanager,nullcontext
    from io import StringIO
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_catalog_child as child
    sender,slot,raw,receipt,_,confirm=native_mr
    assert mesh.project_mr_mesh(confirm(PAYLOAD))==2
    source,generation=slot.target.source.source_id,slot.target.source.generation_id
    view=_ReadOnlySite(sender.directory,sender.site_id,Event())
    admission=bind_existing_collection_task(view,task_id=slot.task_id,session_id=slot.session_id,operation=OP,
        source_id=source,generation_id=generation,device_id=slot.target.device_id,address_id=slot.target.address_id,role=slot.target.role)
    transition_collection_task(view,admission,expected="DISPATCH_CLAIMED",state="COMPLETED")
    @contextmanager
    def capture(previous):
        yield transfer.capture_machine_return_facts(view,source_id=source,generation_id=generation,exported_task_ids=previous,
            read_raw_pair=lambda item:(raw.read_bytes(),receipt.read_bytes()),operations=frozenset({OP}))
    exchange=tmp_path/"exchange";exchange.mkdir();destination=SimpleNamespace(canonical_root=exchange)
    original=child._write_machine_export_state
    monkeypatch.setattr(child,"_write_machine_export_state",lambda *a,**kw:(_ for _ in ()).throw(OSError("checkpoint interrupted")))
    def action(flag,filename):
        output=StringIO()
        assert child._machine_export_command({"command":"export-machine-transfer","request_id":"1"*32,
            "site_id":sender.site_id,"launch_id":"a"*32,"filename":filename,flag:True},
            destination=destination,site=sender,site_id=sender.site_id,launch_id="a"*32,source_id=source,generation_id=generation,
            output=output,capture_mr_switch_history_return=capture,hold_mr_switch_history_return=nullcontext,
            capture_mr_mesh_return=capture,hold_mr_mesh_return=nullcontext)
        return json.loads(output.getvalue())["status"]
    assert action("include_mr_switch_history_results","first.zip")=="unconfirmed"
    pending=exchange/"machine-transfer-export-pending.json"
    before=pending.read_bytes()
    assert json.loads(before)["schema"]==10 and json.loads(before)["mr_switch_history_results"] is True
    assert action("include_mr_mesh_results","wrong.zip")=="failed" and pending.read_bytes()==before
    monkeypatch.setattr(child,"_write_machine_export_state",original)
    assert action("include_mr_switch_history_results","second.zip")=="recovered" and not pending.exists()
    assert not (exchange/"second.zip").exists()
    assert transfer._read_package(exchange/"first.zip")[3][0]["operation"]==OP
