"""Ordinary AC resource parent scope, native Raw/Tasks/Facts with emulated Windows handles."""
from contextlib import closing, contextmanager
from io import StringIO
import json
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_ac_resources as raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.backend import v2_product_ac_resources_approval as fixed
from netconsole.backend import v2_product_runtime_admission as admission_module
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.v2_persistent_ac_resources import install_persistent_ac_resource_route
from netconsole.backend.v2_persistent_fit_ap_resources import install_persistent_fit_ap_resources_route
from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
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
    with open_catalog_collection_scheduler() as scheduler:
        app=FastAPI();app.add_middleware(DesktopSessionMiddleware,token="b"*32)
        view=_ReadOnlySite(site.directory,site.site_id,Event(),domains=("static",))
        install_persistent_ac_resource_route(app,view,f.launch,scheduler=scheduler,runtime_owner=owner)
        install_persistent_fit_ap_resources_route(app,view,f.launch,runtime_owner=owner)
        path="/api/v2/integer/catalog/ac-fit-ap-resources"
        params={"site_id":str(site.site_id),"requested_launch_id":f.launch,"ac_id":str(ac),"address_id":str(backup)}
        headers={DESKTOP_SESSION_HEADER:"b"*32}
        with TestClient(app) as client:
            assert client.post(path+"/collect",params=params,headers=headers).status_code==403
            result=client.post(path+"/collect",params=params,headers={**headers,"x-netconsole-ac-resource-request":"b"*32})
            assert result.status_code==200,result.text
            assert result.json()["status"]=="observed" and result.json()["count"]==1
            proof=owner.read_collection_evidence(int(result.json()["task_id"]))
            assert json.loads(proof.payload)==_OUTPUTS and proof.task.state=="COMPLETED"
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
    owner.request_shutdown();assert owner.shutdown_drained
