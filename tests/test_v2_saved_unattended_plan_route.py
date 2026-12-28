"""Actual protected Static plan route and native cold read, not a mock store."""
from contextlib import closing
from hashlib import sha256
import json

from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from test_v2_runtime_metadata_write import admitted  # noqa: F401
from test_v2_product_runtime_heartbeat import runtime_site_fixture, enrolled  # noqa: F401


def test_saved_plan_route_empty_first_write_cas_cold_read_and_retired_target(admitted):
    owner=admitted.owner
    path="/api/v2/integer/unattended/plan"
    headers={"x-netconsole-session":"a"*32}
    scope={"site_id":"8","launch_id":owner.launch_id}
    static=admitted.site.directory/"static.sqlite3"
    before=static.read_bytes()
    nonstatic={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p!=static}
    with closing(admitted.site._open("static")) as db:
        address=db.execute("SELECT address_id FROM management_addresses WHERE device_id=?",(admitted.device,)).fetchone()[0]
    target={"device_id":str(admitted.device),"address_id":str(address)}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        assert client.get(path,params=scope).status_code==401
        assert client.get(path,params=scope|{"launch_id":"b"*32},headers=headers).status_code==409
        # Old Static is read without implicit DDL/backup or any business start.
        empty=client.get(path,params=scope,headers=headers)
        assert empty.status_code==200,empty.text
        assert {key:empty.json()[key] for key in ("schema_ready","revision","plan")}=={"schema_ready":False,"revision":None,"plan":None}
        assert static.read_bytes()==before and not list(admitted.control.glob("unattended-plan-before-*"))
        plan={"quick_ping_targets":[target],"heartbeat_targets":[target],"syslog":False,"period_seconds":None}
        body={"plan":plan,"expected_revision":None,"syslog_revision":None}
        for invalid in [
            body|{"expected_revision":"f"*64},
            body|{"syslog_revision":"f"*64},
            body|{"plan":plan|{"quick_ping_targets":[target|{"address_id":"999"}]}},
        ]:
            denied=client.put(path,params=scope,headers=headers,json=invalid)
            assert denied.status_code in (400,409),denied.text
        assert static.read_bytes()==before and not list(admitted.control.glob("unattended-plan-before-*"))
        saved=client.put(path,params=scope,headers=headers,json=body)
        assert saved.status_code==200,saved.text
        value=saved.json()
        assert value["schema_ready"] and len(value["revision"])==64
        for key in ("quick_ping_targets","heartbeat_targets"):
            assert value["plan"][key]==[{"device_id":admitted.device,"address_id":address,"state":"READY",
                                       "device_name":"before","role":"PRIMARY","address":"192.0.2.1","reason":None}]
        assert value["plan"]["period_seconds"] is None and not value["plan"]["syslog"]
        assert client.get(path,params=scope,headers=headers).json()==value
        backups=list(admitted.control.glob("unattended-plan-before-*.sqlite3"))
        assert len(backups)==1 and backups[0].read_bytes()==before
        proof,=admitted.control.glob("unattended-plan-before-*.json")
        assert json.loads(proof.read_bytes())["backup_sha256"]==sha256(before).hexdigest()
        assert client.put(path,params=scope,headers=headers,json=body).status_code==409
        updated=client.put(path,params=scope,headers=headers,json=body|{
            "expected_revision":value["revision"],"plan":plan|{"period_seconds":12}})
        assert updated.status_code==200,updated.text
        latest=updated.json()
        assert latest["revision"]!=value["revision"] and latest["plan"]["period_seconds"]==12
        assert list(admitted.control.glob("unattended-plan-before-*.sqlite3"))==backups
    # New actual native runtime launch and cold DB lease; no implicit collection.
    cold=admitted.admission()
    restarted=ProductRuntimeAdmission(admitted.selection,cold.static_receipt,"b"*32)
    with catalog.open_v2_persistent_catalog(restarted.enrollment,session_token="a"*32,launch_id=restarted.launch_id,
        runtime_admission=restarted,live_static_enrollment=restarted.live_static_enrollment) as app,TestClient(app) as client:
        new_scope=scope|{"launch_id":restarted.launch_id}
        loaded=client.get(path,params=new_scope,headers=headers)
        assert loaded.status_code==200,loaded.text
        assert loaded.json()==latest|{"launch_id":restarted.launch_id}
        retired=client.delete(f"/api/v2/integer/catalog/devices/{admitted.device}",params={"site_id":"8"},headers=headers)
        assert retired.status_code==200,retired.text
        changed=client.get(path,params=new_scope,headers=headers).json()
        assert changed["revision"]==latest["revision"]
        assert changed["plan"]["quick_ping_targets"]==[{"device_id":admitted.device,"address_id":address,
            "state":"UNAVAILABLE","device_name":"before","role":None,"address":None,"reason":"TARGET_RETIRED"}]
        denied=client.put(path,params=new_scope,headers=headers,json=body|{"expected_revision":latest["revision"]})
        assert denied.status_code==409,denied.text
    assert all(p.read_bytes()==old for p,old in nonstatic.items())
    assert not any(item.is_file() for item in (admitted.site.directory/"raw").rglob("*"))


def test_formal_plan_saves_fresh_syslog_revision_and_cold_launch_explicitly_runs_native_ping_heartbeat(monkeypatch,tmp_path,enrolled):
    from netconsole.application.rail_transit import (
        v2_persistent_heartbeat_desktop as adapter,
        v2_persistent_syslog_raw_run as raw,v2_persistent_syslog_history as history,v2_persistent_syslog_segment as segment,
        v2_persistent_quick_ping_facts as qp_facts,v2_persistent_quick_ping_raw as qp_raw,
        v2_persistent_quick_ping_runner as qp_runner,v2_persistent_quick_ping_raw_provision as qp_provision,
        v2_persistent_quick_ping_native as qp_native,
    )
    from netconsole.backend import electron_integer_quick_ping as qp_desktop,v2_product_syslog_evidence as evidence
    from netconsole.storage import v2_catalog_operator_receipt as controls
    from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
    from test_v2_product_heartbeat_approval import _Child,_wait
    from test_v2_persistent_heartbeat import _STAMP
    from test_v2_persistent_collector_lease import _RAW_TIME
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True,extra_devices=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment,qp_facts,qp_raw,qp_runner,qp_provision):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence,qp_raw,qp_provision):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(qp_desktop,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    actual_runs=[]
    class QuickChild:
        def __init__(self,target):self.target=target
        def records(self):
            actual_runs.append(("QP",self.target))
            for seq in range(3):
                yield (json.dumps({"resp":{"host":self.target,"seq":seq,"size":72,"rtt":.1}})+"\n").encode(),_RAW_TIME,100
            yield (json.dumps({"summary":{"host":self.target,"xmt":3,"rcv":3,"loss":0}})+"\n").encode(),"2026-12-21T00:01:01.123+08:00",100
        def request_stop(self):pass
        def finish(self):return 0
    monkeypatch.setattr(qp_native,"_spawn_desktop",lambda target,*_:QuickChild(target))
    def fping(**kwargs):
        actual_runs.append(("HB",kwargs["target"]))
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](json.dumps({"resp":{"host":kwargs["target"],"seq":1,"rtt":4.25}}).encode(),_STAMP,kwargs["timeout_ms"])
        return iter(())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    plan={"quick_ping_targets":[chosen],"heartbeat_targets":[{"device_id":"33","address_id":"23"}],"syslog":True,"period_seconds":None}
    path="/api/v2/integer/unattended/plan"
    original=(leaf/"static.sqlite3").read_bytes()
    tasks=(leaf/"tasks.sqlite3").read_bytes()
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        config=client.get("/api/v2/integer/syslog/config",params=scope,headers=headers)
        assert config.status_code==200,config.text
        revision=config.json()["saved_listener"]["revision"]
        invalid=client.put(path,params=scope,headers=headers,json={"plan":plan,"expected_revision":None,"syslog_revision":"f"*64})
        assert invalid.status_code==409,invalid.text
        assert (leaf/"static.sqlite3").read_bytes()==original
        assert not list(control.glob("unattended-plan-before-*"))
        body={"plan":plan,"expected_revision":None,"syslog_revision":revision}
        saved=client.put(path,params=scope,headers=headers,json=body)
        assert saved.status_code==200,saved.text
        assert saved.json()["plan"]["syslog"] and saved.json()["plan"]["quick_ping_targets"][0]["role"]=="BACKUP"
        # User explicitly selects just finite owners for this saved plan;
        # no site listener starts automatically or is modified.
        plan=plan|{"syslog":False}
        latest=client.put(path,params=scope,headers=headers,json={"plan":plan,"expected_revision":saved.json()["revision"],"syslog_revision":None})
        assert latest.status_code==200,latest.text
        assert not actual_runs
        assert (leaf/"tasks.sqlite3").read_bytes()==tasks
    receipt=controls.read_approved_catalog_receipt(owned._selection.location,expected_site_id=owned.enrollment.site_id,expected_site_schema=_SCHEMA_VERSION)
    restarted=ProductRuntimeAdmission(owned._selection,receipt,"b"*32)
    new_scope=scope|{"launch_id":restarted.launch_id}
    # The native root/receipt fixture is still the same product server lease.
    with catalog.open_v2_persistent_catalog(restarted.enrollment,session_token="a"*32,launch_id=restarted.launch_id,
        runtime_admission=restarted,live_static_enrollment=restarted.live_static_enrollment) as app,TestClient(app) as client:
        loaded=client.get(path,params=new_scope,headers=headers)
        assert loaded.status_code==200,loaded.text
        assert loaded.json()==latest.json()|{"launch_id":restarted.launch_id}
        assert not actual_runs and (leaf/"tasks.sqlite3").read_bytes()==tasks
        assert client.post("/api/v2/integer/runtime/local-source",params=new_scope,headers=headers,json=chosen).status_code==200
        # This is an explicit new start, using the exact current reviewed
        # integer plan; no saved revision can authorize a collector.
        payload={"quick_ping_targets":[{key:str(row[key]) for key in ("device_id","address_id")} for row in loaded.json()["plan"]["quick_ping_targets"]],
            "heartbeat_targets":[{key:str(row[key]) for key in ("device_id","address_id")} for row in loaded.json()["plan"]["heartbeat_targets"]],
            "syslog":False,"syslog_revision":None}
        started=client.post("/api/v2/integer/unattended/start",params=new_scope,headers=headers,json=payload)
        assert started.status_code==202,started.text
        status=client.get("/api/v2/integer/unattended/tasks",params=new_scope,headers=headers).json()
        assert sorted(actual_runs)==[("HB","192.0.2.3"),("QP","127.0.0.1")]
        assert len(status["quick_ping_batch_tasks"])==1
        quick=status["quick_ping_batch_tasks"][0]
        assert quick["state"]=="COMPLETED" and quick["native_outcome"]=="COMPLETED"
        qfacts=client.get("/api/v2/integer/quick-ping/batch/history",params=new_scope|{
            "task_id":str(quick["task_id"]),"session_id":str(quick["session_id"])},headers=headers)
        assert qfacts.status_code==200,qfacts.text
        assert [fact["probe_sequence"] for fact in qfacts.json()["facts"]]==[0,1,2]
        hb,=status["heartbeat_batch"]["items"]
        assert (hb["device_id"],hb["address_id"],hb["observed"])==(33,23,1) and hb["run_id"] is not None
        _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=new_scope,headers=headers).status_code==200)
        assert client.get("/api/v2/integer/unattended/status",params=new_scope,headers=headers).json()["state"]=="DRAINED"
    from test_v2_persistent_heartbeat import assert_synthetic_heartbeat_identity
    assert_synthetic_heartbeat_identity(leaf, hb["run_id"], [(33,23)])


def test_mr_mesh_plan_rejects_unusable_identity_before_first_static_write(admitted):
    owner,site=admitted.owner,admitted.site
    with owner.metadata_writer().open(runtime=owner) as session:
        mr_device=session.mutate(lambda current:current.save_device("MR invalid address",kind="mr",org_id=admitted.line,
            primary_address="192.0.2.88"))
    with closing(site._open("static")) as db:
        mr_address=db.execute("SELECT address_id FROM management_addresses WHERE device_id=?",(mr_device,)).fetchone()[0]
    # Keep the integer identity and MR kind valid, but make the associated
    # address unusable. The route must reject this before creating the first
    # saved-plan schema or its backup.
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("UPDATE management_addresses SET address=? WHERE address_id=?",("not-an-ip",mr_address))
    static=site.directory/"static.sqlite3"
    before=static.read_bytes()
    path="/api/v2/integer/unattended/plan"
    scope={"site_id":str(site.site_id),"launch_id":owner.launch_id}
    headers={"x-netconsole-session":"a"*32}
    body={"plan":{"quick_ping_targets":[],"heartbeat_targets":[],"mr_mesh_targets":[
        {"device_id":str(mr_device),"address_id":str(mr_address)}],"syslog":False,"period_seconds":5},
        "expected_revision":None,"syslog_revision":None}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        denied=client.put(path,params=scope,headers=headers,json=body)
        assert denied.status_code==409,denied.text
    assert static.read_bytes()==before
    assert not list(admitted.control.glob("unattended-plan-before-*"))
