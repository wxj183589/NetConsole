"""Ordinary AC resource parent scope, native Raw/Tasks/Facts with emulated Windows handles."""
from contextlib import closing, contextmanager
from io import StringIO
import json
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_persistent_ac_resources as raw
from netconsole.application.rail_transit import v2_persistent_fit_ap_resources as capture
from netconsole.backend import v2_product_ac_resources_approval as fixed
from netconsole.backend import v2_product_runtime_admission as admission_module
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.backend.v2_product_runtime_ac_resources import (
    ProductRuntimeAcResourceCoordinator, qualify_runtime_ac_resource, _require_parent_child_admission_metadata,
)
from netconsole.backend import v2_persistent_catalog as product
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401


def test_ac_parent_adapter_prunes_only_exact_terminal_owner_bindings(ordinary):
    coordinator = ProductRuntimeAcResourceCoordinator(
        ordinary.runtime, "AC_FIT_AP_RESOURCES", budget=ResourceBudget(), sample=lambda: ResourceSample(0),
    )

    def owner(task_id, session_id, state, *, runtime_state="STOPPED"):
        admission = SimpleNamespace(task_id=task_id, session_id=session_id)
        snapshot = {
            "status": "READ",
            "tasks": [{
                "task_id": str(task_id), "session_id": str(session_id),
                "operation": "AC_FIT_AP_RESOURCES", "state": state,
            }],
        }
        return SimpleNamespace(
            _runtime_binding=SimpleNamespace(admission=admission), unattended_state=runtime_state,
            task_snapshot=lambda: snapshot,
        )

    terminal = owner(11, 21, "COMPLETED")
    active = owner(12, 22, "RUNNING", runtime_state="BUSY")
    mismatched = owner(13, 23, "COMPLETED")
    mismatched.task_snapshot = lambda: {
        "status": "READ",
        "tasks": [{
            "task_id": "999", "session_id": "23",
            "operation": "AC_FIT_AP_RESOURCES", "state": "COMPLETED",
        }],
    }
    coordinator._prepared.update({
        "terminal": SimpleNamespace(owner=terminal),
        "active": SimpleNamespace(owner=active),
        "mismatched": SimpleNamespace(owner=mismatched),
    })

    coordinator._prune_terminal_parent_owners()

    assert set(coordinator._prepared) == {"active", "mismatched"}


@pytest.mark.parametrize("attempt,revision", [(1, 1), (3, 7)])
def test_ac_resource_parent_admission_requires_exact_attempt_metadata(attempt, revision):
    from types import SimpleNamespace
    _require_parent_child_admission_metadata(
        SimpleNamespace(child_ref="c" * 64, attempt_number=attempt, parent_revision=revision), "c" * 64,
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"child_ref": "d" * 64},
        {"attempt_number": 0},
        {"attempt_number": True},
        {"parent_revision": 0},
        {"parent_revision": True},
    ],
)
def test_ac_resource_parent_admission_rejects_invalid_attempt_metadata(changes):
    from types import SimpleNamespace
    values = {"child_ref": "c" * 64, "attempt_number": 1, "parent_revision": 1} | changes
    with pytest.raises(PermissionError):
        _require_parent_child_admission_metadata(SimpleNamespace(**values), "c" * 64)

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
            child_evidence = owner.read_parent_child(int(task_id), proof.task.session_id)
            assert (child_evidence.task_id, child_evidence.session_id, child_evidence.operation,
                    child_evidence.device_id, child_evidence.address_id, child_evidence.outcome) == (
                proof.task.task_id, proof.task.session_id, "AC_FIT_AP_RESOURCES", ac, backup, "OBSERVED",
            )
            assert {item["kind"] for item in child_evidence.receipt_refs} == {"raw_payload", "raw_receipt"}
            retained = owner._prepared.copy()
            owner._prepared.clear()
            try:
                assert owner.read_parent_child(int(task_id), proof.task.session_id) == child_evidence
            finally:
                owner._prepared.update(retained)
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


def test_ac_parent_child_cold_unstarted_cancel_remains_unresolved(ordinary, enrolled_fit_ap):  # noqa: F811
    from netconsole.backend.v2_product_runtime_ac_resources import ParentChildUnresolved
    from netconsole.repositories.v2_persistent_collection_tasks import admit_collection_task, read_collection_task

    f = ordinary
    _, old, *_ = enrolled_fit_ap
    coordinator = ProductRuntimeAcResourceCoordinator(
        f.runtime, "AC_FIT_AP_RESOURCES", budget=ResourceBudget(), sample=lambda: ResourceSample(0),
    )
    with f.runtime.hold_site() as (active_site, _, __):
        with f.runtime.hold_local_source(active_site) as source:
            admission = admit_collection_task(
                active_site, operation="AC_FIT_AP_RESOURCES", session_id=None,
                source_id=source.source_id, generation_id=source.generation_id,
                device_id=old.request.ac_id, address_id=old.request.address_id, role=old.request.role,
            )
        unresolved = coordinator.cancel_unstarted_parent_child(admission.task_id, admission.session_id)
        assert type(unresolved) is ParentChildUnresolved
        assert (unresolved.task_id, unresolved.session_id, unresolved.state) == (
            admission.task_id, admission.session_id, "ADMITTED",
        )
        assert read_collection_task(active_site, admission.task_id).state == "ADMITTED"
