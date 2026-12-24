"""Ordinary AC resource parent scope, native Raw/Tasks/Facts with emulated Windows handles."""
from contextlib import closing, contextmanager
from io import StringIO
import json
import sqlite3
from threading import Event

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_ac_resources as raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.backend import v2_product_ac_resources_approval as fixed
from netconsole.backend import v2_product_runtime_admission as admission_module
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator, qualify_runtime_ac_resource
from netconsole.backend import v2_persistent_catalog as product
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories import v2_persistent_collection_tasks as collection_tasks
from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401

_OUTPUTS={
    "display wlan ap all":"AP name APID State Model Serial ID Group name Online time\nAP-01 1 R/M WA6624X SN-01 default 1:00:00\n",
    "display wlan ap all address":"AP name IP address MAC address\nAP-01 192.0.2.41 0011-2233-4455\n",
    "display wlan ap all radio":"AP name RID State Channel BW Usage TxPower Clients\nAP-01 1 Up 149 40 27 17 0\n",
}


def test_ordinary_ac_resources_raw_first_exact_current_and_cancel(ordinary,enrolled_fit_ap,monkeypatch):
    f=ordinary;site,old,*_=enrolled_fit_ap
    ac=old.request.ac_id
    backup=site.register_management_address(ac,"BACKUP","192.0.2.45")
    monkeypatch.setattr(raw,"pin_persistent_windows_root",admission_module.pin_persistent_windows_root)
    monkeypatch.setattr(raw,"_reserve_persistent_v2_collector",admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(fixed,"pin_persistent_windows_root",admission_module.pin_persistent_windows_root)
    monkeypatch.setattr(fixed,"_reserve_persistent_v2_collector",admission_module._reserve_persistent_v2_collector)
    monkeypatch.setattr(raw,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    monkeypatch.setattr(capture,"runtime_mode",lambda:RuntimeMode.DESKTOP)
    original=raw._publish_approved_empty_pair
    monkeypatch.setattr(raw,"_publish_approved_empty_pair",lambda *a,**kw:original(*a,**kw,write_and_flush=lambda p,b:p.write_bytes(b)))
    @contextmanager
    def external(*args):
        pytest.fail("ordinary AC resource must not open independently staged per-operation grant")
        yield
    monkeypatch.setattr(fixed,"_hold_native_grant",external)
    calls=[]; reject=False
    class Host:
        host="192.0.2.45"
        def send_command_timing(self,command,**kw):
            calls.append(command)
            return "% Unrecognized command" if reject else _OUTPUTS[command]
    host=Host()
    @contextmanager
    def session(slot,*,credential_provider,**kw):
        assert credential_provider(slot).slot==slot
        yield host
        calls.append("closed")
    monkeypatch.setattr(fixed,"open_native_ac_resource_ssh_session",session)
    budget=ResourceBudget()
    owner=ProductRuntimeAcResourceCoordinator(f.runtime,"AC_FIT_AP_RESOURCES",budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    output=StringIO()
    def private(message):
        assert runtime_finite_private_command(message,coordinators={"AC_FIT_AP_RESOURCES":owner},
            site_id=site.site_id,launch_id=f.launch,running=lambda:True,output=output)
        assert message=={}
        return json.loads(output.getvalue().splitlines()[-1])
    def prepare(token,target=backup):
        return private({"command":"prepare-runtime-collection","operation":"ac-fit-ap-resources",
            "request_id":token,"site_id":str(site.site_id),"launch_id":f.launch,
            "device_id":str(ac),"address_id":str(target)})
    assert prepare("a"*32,f.other_address)["status"]=="failed"
    state=prepare("b"*32)
    assert state["status"]=="prepared" and state["scope"]["role"]=="BACKUP"
    scope=state["scope"]
    assert not calls
    assert private({"command":"provide-ac-fit-ap-resources-credential","request_id":"b"*32,
        "scope":scope,"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
    assert "synthetic" not in output.getvalue()
    @contextmanager
    def live_scope(enrollment, **kwargs):
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()
    monkeypatch.setattr(product,"open_pinned_live_static_catalog_scope",live_scope)
    with f.runtime.hold_site() as (native_site, _, __):
        qualify_runtime_ac_resource(native_site)
    scope={"site_id":str(site.site_id),"launch_id":f.launch}
    query={"site_id":str(site.site_id),"requested_launch_id":f.launch}
    with product.open_v2_persistent_catalog(f.runtime.enrollment,session_token="b"*32,launch_id=f.launch,
        live_static_enrollment=f.runtime.live_static_enrollment,runtime_admission=f.runtime,
        runtime_finite_owners={"AC_FIT_AP_RESOURCES":owner}) as app:
        path="/api/v2/integer/catalog/ac-fit-ap-resources"
        params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"ac_id":str(ac),"address_id":str(backup)}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        with TestClient(app) as client:
            status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            assert status["owners"]["ac_fit_ap_resources"]["configured"] is True
            assert client.post(path+"/collect",params=params,headers=headers).status_code==403
            result=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-resource-request":"b"*32})
            assert result.status_code==200,result.text
            assert result.json()["status"]=="observed" and result.json()["count"]==1
            proof=owner.read_collection_evidence(int(result.json()["task_id"]))
            assert json.loads(proof.payload)==_OUTPUTS and proof.task.state=="COMPLETED"
            task_id=str(result.json()["task_id"])
            snapshot=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
            run=snapshot["other_runs"][0]
            assert run["owner"]=="ac_fit_ap_resources" and run["identity_origin"]=="HOST_BOUND_SESSION"
            assert run["tasks"][0]["operation"]=="AC_FIT_AP_RESOURCES" and str(run["tasks"][0]["task_id"])==task_id
            exact=client.get(f"/api/v2/integer/collection-tasks/{task_id}",params=query,headers=headers)
            assert exact.status_code==200 and exact.json()["state"]=="COMPLETED"
            history=client.get("/api/v2/integer/collection-history",params={**query,"operation":"AC_FIT_AP_RESOURCES",
                "device_id":str(ac),"address_id":str(backup)},headers=headers)
            assert history.status_code==200 and str(history.json()["items"][0]["task_id"])==task_id
            response=client.get(f"/api/v2/integer/collection-history/{task_id}/raw",params=query,headers=headers)
            assert response.status_code==200 and json.loads(response.content)==_OUTPUTS
            current=client.get(path,params=params,headers=headers).json()
            from openpyxl import load_workbook
            from io import BytesIO
            export_query=params|{"role":"BACKUP","address":"192.0.2.45",
                **{key:str(current[key]) for key in ("source_id","generation_id","observed_at_ns","evidence")}}
            exported=client.get(path+"/export",params=export_query,headers=headers)
            assert exported.status_code==200,exported.text[:100]
            workbook=load_workbook(BytesIO(exported.content),read_only=True)
            data=list(workbook["AC采集资源快照"].values)[1]
            assert data[0]=="AP-01" and data[2]=="192.0.2.41"
            note=dict(workbook["导出说明"].values)
            assert note["采集管理地址"]=="192.0.2.45" and note["地址角色"]=="BACKUP"
            assert note["本次 Current 观测证据"]==current["evidence"]
            workbook.close()
            assert client.get(path+"/export",params=export_query|{"evidence":"0"*64},headers=headers).status_code==409
            assert client.get(path+"/export",params=export_query|{"role":"PRIMARY"},headers=headers).status_code==409
            assert client.get(path,params=params,headers=headers).json()["items"][0]["ap_name"]=="AP-01"
            assert calls==[*capture.FIT_AP_RESOURCE_COMMANDS,"closed"]
            reject=True
            second=prepare("c"*32)
            assert second["status"]=="prepared"
            assert private({"command":"provide-ac-fit-ap-resources-credential","request_id":"c"*32,
                "scope":second["scope"],"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
            raw_only=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-resource-request":"c"*32})
            assert raw_only.status_code==200 and raw_only.json()["status"]=="raw_only",raw_only.text
            evidence=owner.read_collection_evidence(int(raw_only.json()["task_id"]))
            assert evidence.task.state=="RAW_ONLY" and all(value=="% Unrecognized command" for value in json.loads(evidence.payload).values())
            assert client.get(path,params=params,headers=headers).json()["items"][0]["ap_name"]=="AP-01"
            with closing(site._open("history")) as db:
                assert db.execute("SELECT count(*) FROM fit_ap_resource_facts").fetchone()==(1,)
            view=_ReadOnlySite(site.directory,site.site_id,Event())
            previous=read_fit_ap_resource_current(view,ac_id=ac,address_id=backup)
            view.closed.set()
            reject=False
            refreshed={name:value.replace("AP-01","AP-02") for name,value in _OUTPUTS.items()}
            commit_finish=collection_tasks._commit_collection_finish
            failed_tasks=[]

            def fail_after_observed_writes(db,task_site,admission,**prepared):
                commit_finish(db,task_site,admission,**prepared)
                if admission.operation=="AC_FIT_AP_RESOURCES" and prepared["outcome"]=="OBSERVED":
                    assert calls[-1]=="closed"
                    failed_tasks.append(admission.task_id)
                    raise sqlite3.OperationalError("injected AC resource terminal write failure")

            with monkeypatch.context() as fault:
                fault.setattr(collection_tasks,"_commit_collection_finish",fail_after_observed_writes)
                for name,value in refreshed.items():
                    fault.setitem(_OUTPUTS,name,value)
                retry=prepare("7"*32)
                assert retry["status"]=="prepared"
                assert private({"command":"provide-ac-fit-ap-resources-credential","request_id":"7"*32,
                    "scope":retry["scope"],"port":22,"username":"fixture","password":"synthetic"})["status"]=="accepted"
                failed=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-resource-request":"7"*32})
                assert failed.status_code==200 and failed.json()["status"]=="raw_only",failed.text

            failed_id=int(failed.json()["task_id"])
            assert failed_tasks==[failed_id]
            retained=owner.read_collection_evidence(failed_id)
            assert json.loads(retained.payload)==refreshed
            assert retained.task.state==retained.item.outcome=="RAW_ONLY"
            assert retained.item.fact_count is None
            assert retained.item.raw_receipt_sha256==failed.json()["raw_receipt_sha256"]
            reopened=_ReadOnlySite(site.directory,site.site_id,Event())
            recovered=read_fit_ap_resource_current(reopened,ac_id=ac,address_id=backup)
            assert recovered==previous
            with closing(reopened._open("history")) as db:
                assert db.execute("SELECT task_id FROM fit_ap_resource_facts").fetchall()==[(int(task_id),)]
                assert db.execute("SELECT outcome,fact_count,raw_receipt_sha256 FROM collection_history_index WHERE task_id=?",
                    (failed_id,)).fetchone()==("RAW_ONLY",None,retained.item.raw_receipt_sha256)
            # A valid Raw digest and matching terminal index cannot hide
            # corrupted immutable business Facts.
            with closing(site._open("history",writable=True)) as db,db:
                db.execute("UPDATE fit_ap_resource_facts SET resources_json='[]' WHERE task_id=?",(result.json()["task_id"],))
            with pytest.raises(ValueError,match="committed Fact differs"):
                owner.read_collection_evidence(int(result.json()["task_id"]))
            assert prepare("d"*32)["status"]=="prepared"
            assert private({"command":"cancel-runtime-collection","operation":"ac-fit-ap-resources","request_id":"d"*32,
                "site_id":str(site.site_id),"launch_id":f.launch})["status"]=="cancelled"
            assert owner.task_snapshot()["tasks"][0]["state"]=="CANCELLED"
            stop=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
            assert stop.status_code==200 and stop.json()["owners"]["ac_fit_ap_resources"]["drain"]=="DRAINED"
    assert owner.shutdown_drained


@pytest.mark.parametrize("domain,table",[("dynamic","fit_ap_resource_current"),("history","fit_ap_resource_facts")])
def test_runtime_ac_resource_capability_requires_both_actual_schemas(ordinary,domain,table):
    site=ordinary.site
    qualify_runtime_ac_resource(site)
    with closing(site._open(domain,writable=True)) as db,db:
        db.execute(f"DROP TABLE {table}")
    with pytest.raises((ValueError,RuntimeError)):
        qualify_runtime_ac_resource(site)
