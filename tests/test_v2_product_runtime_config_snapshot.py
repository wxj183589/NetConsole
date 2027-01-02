from contextlib import closing,contextmanager
from io import StringIO
import json
from shutil import copyfile

import pytest
from threading import Event
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as product
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER

from netconsole.application.rail_transit import v2_config_snapshot_capture as capture
from netconsole.backend import v2_product_runtime_config_snapshot as owner_module
from netconsole.backend import v2_product_runtime_config_snapshot_recovery as recovery
from netconsole.backend.v2_product_runtime_mesh import runtime_finite_private_command
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_config_snapshot_capture import _RUNNING,_SAVED
from test_v2_runtime_metadata_write import admitted  # noqa: F401


@pytest.mark.parametrize("operation", ("CONFIG_SNAPSHOT", "DEVICE_DIAGNOSTIC"))
def test_config_read_address_correction_rejects_stale_target_without_binding(admitted, monkeypatch, tmp_path, operation):
    from netconsole.backend import v2_product_local_source as local_source
    from netconsole.backend import v2_product_runtime_admission as admission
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
    for module in (local_source, admission):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, payload: path.write_bytes(payload))
    monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
    runtime.register_local_source(*anchor)
    assert runtime.preview_target(device, address).address == "192.0.2.1"
    if operation == "DEVICE_DIAGNOSTIC":
        from netconsole.repositories.v2_config_snapshot_schema import upgrade_stopped_config_schema

        site = admitted.site
        backup = tmp_path / "diagnostic-schema-backup"
        backup.mkdir()
        for name in ("tasks.sqlite3", "history.sqlite3", "dynamic.sqlite3"):
            copyfile(site.directory / name, backup / name)
        upgrade_stopped_config_schema(
            _ReadOnlySite(site.directory, site.site_id, Event()), backup_root=backup,
            recheck_stopped=lambda: True, capability="DEVICE_DIAGNOSTIC_SCHEMA_V1",
        )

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
        indexes = tuple((directory / f"{name}.sqlite3").read_bytes() for name in ("tasks", "history", "dynamic"))
        return indexes, tuple(sorted((directory / "raw").rglob("*")))

    original_evidence = stored_evidence()
    allocate = runtime.allocate_target

    def correct_before_binding(*args, **kwargs):
        correct_address("192.0.2.4")
        return allocate(*args, **kwargs)

    monkeypatch.setattr(owner_module, "_open_direct", lambda *_a, **_kw: pytest.fail("stale request opened SSH"))
    budget = ResourceBudget()
    coordinator = owner_module.ProductRuntimeConfigSnapshotCoordinator(
        runtime, operation, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    with monkeypatch.context() as patch:
        patch.setattr(runtime, "allocate_target", correct_before_binding)
        with pytest.raises(PermissionError, match="target.*(differs|changed)"):
            coordinator.prepare(device, address, "b" * 32)

    assert runtime.preview_target(device, address).address == "192.0.2.4"
    with runtime.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT 1 FROM source_device_bindings WHERE device_id=?", (device,)).fetchone() is None
    assert stored_evidence() == original_evidence
    correct_address("192.0.2.5")
    assert runtime.preview_target(device, address).address == "192.0.2.5"


def test_config_history_route_passes_exact_paging_cursor_and_rejects_partial_scope(monkeypatch,tmp_path):
    from fastapi import FastAPI
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_config_snapshot as routes

    calls=[]
    class Scheduler:
        pass

    class Owner:
        live_static_enrollment=SimpleNamespace(catalog=SimpleNamespace(root=tmp_path))
        def matches(self,*args):
            return True
        def attach_batch(self,*args):
            pass
        def snapshot_history(self,device,address,*,before=None):
            calls.append((device,address,before))
            return []
        def snapshot_history_page(self,device,address,*,before=None):
            calls.append((device,address,before))
            return {"items":[],"has_more":True}

    monkeypatch.setattr(routes,"ProductRuntimeConfigSnapshotCoordinator",Owner)
    monkeypatch.setattr(routes,"CollectionScheduler",Scheduler)
    app=FastAPI()
    @app.middleware("http")
    async def authenticated(request,call_next):
        request.state.desktop_session_authenticated=True
        return await call_next(request)

    routes.install_persistent_config_snapshot_routes(app,SimpleNamespace(site_id=1,directory=tmp_path/"1",active=lambda:True),
        "a"*32,owner=Owner(),scheduler=Scheduler())
    params={"site_id":"1","requested_launch_id":"a"*32,"device_id":"9007199254740993","address_id":"2"}
    path="/api/v2/integer/catalog/config-snapshot"
    with TestClient(app) as client:
        first=client.get(path,params=params)
        assert first.status_code==200 and first.json()['has_more'] is True
        assert client.get(path,params=params|{"before_observed_at_ns":"40","before_task_id":"9007199254740994"}).status_code==200
        assert calls==[(9007199254740993,2,None),(9007199254740993,2,(40,9007199254740994))]
        for extra in ({"before_task_id":"1"},{"before_observed_at_ns":"40"},
                      {"before_observed_at_ns":"0","before_task_id":"1"}):
            assert client.get(path,params=params|extra).status_code==400
        assert len(calls)==2


def test_config_snapshot_batch_export_requires_exact_same_address_and_returns_manifest(tmp_path,monkeypatch):
    from fastapi import FastAPI
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_config_snapshot as routes

    class Owner:
        live_static_enrollment=SimpleNamespace(catalog=SimpleNamespace(root=tmp_path))
        def matches(self,*args): return True
        def attach_batch(self,*args): pass
        def snapshot_content(self,device,address,task):
            return {"running":f"running-{task}","saved":f"saved-{task}","observed_at_ns":str(task+100),
                    "role":"PRIMARY","address":"192.0.2.1"}

    class Scheduler: pass
    monkeypatch.setattr(routes,"ProductRuntimeConfigSnapshotCoordinator",Owner)
    monkeypatch.setattr(routes,"CollectionScheduler",Scheduler)
    app=FastAPI()
    @app.middleware("http")
    async def authenticated(request,call_next):
        request.state.desktop_session_authenticated=True
        return await call_next(request)
    routes.install_persistent_config_snapshot_routes(app,SimpleNamespace(site_id=1,directory=tmp_path/"1",active=lambda:True),
        "a"*32,owner=Owner(),scheduler=Scheduler())
    params={"site_id":"1","requested_launch_id":"a"*32,"format":"zip"}
    selections={"selections":[{"device_id":"9","address_id":"6","task_id":"13","config_type":"running"},
                              {"device_id":"9","address_id":"6","task_id":"14","config_type":"saved"}]}
    with TestClient(app) as client:
        response=client.post("/api/v2/integer/catalog/config-snapshot/batch/export",params=params,json=selections,
                             headers={DESKTOP_SESSION_HEADER:"b"*32})
        assert response.status_code==200
        assert response.headers["content-type"].startswith("application/zip")
        from io import BytesIO
        from zipfile import ZipFile
        with ZipFile(BytesIO(response.content)) as archive:
            assert archive.namelist()==["manifest.json","01-running.txt","02-saved.txt"]
            manifest=json.loads(archive.read("manifest.json"))
            assert manifest["items"][0]["task_id"]=="13"
        invalid=client.post("/api/v2/integer/catalog/config-snapshot/batch/export",params=params,json={
            "selections":selections["selections"]+[{"device_id":"10","address_id":"6","task_id":"15","config_type":"running"}]},
            headers={DESKTOP_SESSION_HEADER:"b"*32})
        assert invalid.status_code==400


def test_runtime_config_exact_private_prepare_raw_facts_and_rejected_capture(ordinary,monkeypatch,tmp_path):
    f=ordinary;site=f.site
    # Model a real existing native site before the new capability. Preserve
    # all rows while restoring the exact prior SQLite constraints in this
    # disposable fixture, then use the actual stopped upgrade + backup.
    import sqlite3,shutil
    from netconsole.repositories import v2_integer_foundation as schema
    from netconsole.repositories.v2_config_snapshot_schema import upgrade_stopped_config_schema,require_config_snapshot_schema
    for domain,table,ddl in (("tasks","collection_admissions",schema._PRE_CONFIG_ADMISSION_DDL),
                              ("history","collection_history_index",schema._PRE_CONFIG_HISTORY_DDL)):
        with sqlite3.connect(site.directory/(domain+".sqlite3")) as db:
            db.execute(f"ALTER TABLE {table} RENAME TO previous_fixture")
            db.execute(ddl)
            db.execute(f"INSERT INTO {table} SELECT * FROM previous_fixture")
            db.execute("DROP TABLE previous_fixture")
            if domain=="history":
                db.execute("DROP TABLE config_snapshot_facts")
                db.execute(schema._COLLECTION_HISTORY_LOOKUP_DDL)
                db.execute(schema._COLLECTION_HISTORY_RAW_LOCATOR_DDL)
    stopped=_ReadOnlySite(site.directory,site.site_id,Event())
    with pytest.raises(ValueError):
        require_config_snapshot_schema(stopped)
    backup=tmp_path/"existing-config-backup";backup.mkdir()
    for domain in ("tasks","history"):
        name=domain+".sqlite3"
        shutil.copyfile(site.directory/name,backup/name)
    upgrade_stopped_config_schema(stopped,backup_root=backup,recheck_stopped=lambda:True)
    require_config_snapshot_schema(stopped)
    # New native launch owns the already-upgraded SAME old site; do not
    # reuse the prior runtime's in-memory admission state.
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    old_runtime=f.runtime
    f.launch="e"*32
    f.runtime=ProductRuntimeAdmission(old_runtime._selection,old_runtime._receipt,f.launch)
    assert f.runtime.local_source_state()=="READY"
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
    def prepare(token,selected_device=device,selected_address=backup,role="BACKUP"):
        result=private({"command":"prepare-runtime-collection","operation":"config-snapshot","request_id":token,
            "site_id":str(site.site_id),"launch_id":f.launch,"device_id":str(selected_device),"address_id":str(selected_address)})
        assert result["status"]=="prepared"
        scope=result["scope"]
        assert scope["address"]=="192.0.2.82" and scope["role"]==role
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
        results[:]=[_RUNNING.replace("SYNTHETIC","LATER_VERSION"),_SAVED.replace("SAVED","LATER_SAVED")]
        prepare("d"*32)
        response=client.post(path+"/collect",params=params,headers=headers|{"x-netconsole-config-snapshot-request":"d"*32})
        assert response.status_code==200,response.text
        third=response.json()
        assert third["status"]=="observed"
        comparison=params|{"task_id":first["task_id"],"config_type":"running",
            "right_device_id":str(device),"right_address_id":str(backup),"right_task_id":third["task_id"],"right_config_type":"running"}
        diff=client.get(path+"/compare",params=comparison,headers=headers)
        assert diff.status_code==200,diff.text
        assert "SYNTHETIC" in diff.json()["left"]["content"] and "LATER_VERSION" in diff.json()["right"]["content"]
        assert diff.json()["comparison"]["summary"]["modified"]==1
        assert client.get(path+"/compare",params=comparison|{"right_task_id":second["task_id"]},headers=headers).status_code==503
        assert client.get(path+"/compare",params=comparison|{"right_address_id":str(primary)},headers=headers).status_code==503
        assert client.get(path+"/compare",params=comparison|{"right_task_id":first["task_id"]},headers=headers).status_code==400
        assert client.get(path+"/compare",params=comparison|{"requested_launch_id":"9"*32},headers=headers).status_code==409
        # A separately enrolled AC sharing the test IP remains a different
        # integer target; cross-device comparison cannot infer identity by IP.
        other=site.register_device("Other Config AC",kind="ac")
        other_addr=site.register_management_address(other,"PRIMARY","192.0.2.82")
        results[:]=[_RUNNING.replace("SYNTHETIC","OTHER_AC"),_SAVED]
        prepare("e"*32,other,other_addr,"PRIMARY")
        response=client.post(path+"/collect",params=params|{"device_id":str(other),"address_id":str(other_addr)},
            headers=headers|{"x-netconsole-config-snapshot-request":"e"*32})
        assert response.status_code==200,response.text
        fourth=response.json()
        cross=client.get(path+"/compare",params=comparison|{"right_device_id":str(other),"right_address_id":str(other_addr),
            "right_task_id":fourth["task_id"]},headers=headers)
        assert cross.status_code==200,cross.text
        assert cross.json()["left"]["device_id"]!=cross.json()["right"]["device_id"] and "OTHER_AC" in cross.json()["right"]["content"]



    assert sessions==["open","closed"]*4 and commands==[cmd for _,cmd in capture.CONFIG_COMMANDS]*4
    with closing(site._open("history")) as db:
        assert db.execute("SELECT config_type FROM config_snapshot_facts ORDER BY config_type").fetchall()==[("running",)]*3+[("saved",)]*3
    assert "synthetic" not in output.getvalue()
    owner.request_shutdown()
    assert owner.shutdown_drained

    # Actual cold native Catalog launch after first capture: a fresh runtime
    # and authentic session token, same persisted site and selected identity.
    cold_launch="f"*32
    cold_runtime=ProductRuntimeAdmission(f.runtime._selection,f.runtime._receipt,cold_launch)
    cold_owner=owner_module.ProductRuntimeConfigSnapshotCoordinator(cold_runtime,"CONFIG_SNAPSHOT",budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    with product.open_v2_persistent_catalog(cold_runtime.enrollment,session_token="d"*32,launch_id=cold_launch,
        live_static_enrollment=cold_runtime.live_static_enrollment,runtime_admission=cold_runtime,
        runtime_finite_owners={"CONFIG_SNAPSHOT":cold_owner}) as reopened:
      with TestClient(reopened) as client:
        reopened_params=params|{"requested_launch_id":cold_launch}
        reopened_headers={DESKTOP_SESSION_HEADER:"d"*32}
        history=client.get(path,params=reopened_params,headers=reopened_headers)
        assert history.status_code==200,history.text
        assert {row["outcome"] for row in history.json()["items"]}=={"OBSERVED","RAW_ONLY"}
        newest=history.json()["items"][0]
        older=client.get(path,params=reopened_params|{"before_observed_at_ns":newest["observed_at_ns"],
            "before_task_id":newest["task_id"]},headers=reopened_headers)
        assert older.status_code==200,older.text
        assert older.json()["items"]==history.json()["items"][1:]
        for invalid in ({"before_task_id":newest["task_id"]},{"before_observed_at_ns":"0","before_task_id":"1"}):
            assert client.get(path,params=reopened_params|invalid,headers=reopened_headers).status_code==400
        payload=client.get(path+"/"+first["task_id"],params=reopened_params,headers=reopened_headers)
        assert payload.status_code==200 and payload.json()["running"]==body["running"]

        from hashlib import sha256
        # The configuration-center Raw action seeks just above the selected session in persisted Tasks.
        selected=next(row for row in history.json()["items"] if row["task_id"]==first["task_id"])
        task_scope={"site_id":params["site_id"],"requested_launch_id":cold_launch}
        task_page=client.get("/api/v2/integer/tasks/history",headers=reopened_headers,params=task_scope|{
            "operation":"CONFIG_SNAPSHOT","state":"COMPLETED","device_id":str(device),"limit":50,
            "before_session_id":str(int(selected["session_id"])+1),
        })
        assert task_page.status_code==200,task_page.text
        assert len(task_page.json()["items"])==1
        task=task_page.json()["items"][0]
        assert tuple(str(task[key]) for key in ("task_id","session_id","device_id","address_id","completed_at_ns"))==(
            selected["task_id"],selected["session_id"],str(device),str(backup),selected["observed_at_ns"],
        )
        assert (task["state"],task["outcome"],task["fact_count"],task["raw_receipt_sha256"])==(
            "COMPLETED","OBSERVED",2,first["raw_receipt_sha256"],
        )
        raw_path=f"/api/v2/integer/tasks/history/{selected['task_id']}/raw"
        raw_scope=task_scope|{"session_id":selected["session_id"],"receipt_sha256":task["raw_receipt_sha256"]}
        raw=client.get(raw_path,params=raw_scope,headers=reopened_headers)
        assert raw.status_code==200,raw.text
        assert raw.headers["x-netconsole-raw-receipt-sha256"]==task["raw_receipt_sha256"]
        assert raw.headers["x-netconsole-raw-payload-sha256"]==sha256(raw.content).hexdigest()
        assert raw.json()["scope"]["address_id"]==backup
        assert [item["output"] for item in raw.json()["commands"]]==[_RUNNING,_SAVED]
        assert client.get(raw_path,params=raw_scope|{"session_id":second["session_id"]},headers=reopened_headers).status_code==409
        assert client.get(raw_path,params=raw_scope|{"receipt_sha256":"0"*64},headers=reopened_headers).status_code==409

        cold_diff=client.get(path+"/compare",params=comparison|{"requested_launch_id":cold_launch},headers=reopened_headers)
        assert cold_diff.status_code==200 and cold_diff.json()["comparison"]["summary"]["modified"]==1
        txt=client.get(path+"/"+first["task_id"]+"/export",params=reopened_params|{"config_type":"running","format":"txt"},headers=reopened_headers)
        assert txt.status_code==200 and txt.content==body["running"].encode()
        assert txt.headers["x-netconsole-content-sha256"]==sha256(txt.content).hexdigest()
        snapshot_json=client.get(path+"/"+first["task_id"]+"/export",params=reopened_params|{"config_type":"saved","format":"json"},headers=reopened_headers)
        assert snapshot_json.status_code==200 and snapshot_json.json()["body_sha256"]==sha256(body["saved"].encode()).hexdigest()
        assert snapshot_json.json()["content"]==body["saved"] and snapshot_json.json()["role"]=="BACKUP"
        scope_key={"kind":"snapshot","site_id":str(site.site_id),"launch_id":cold_launch,"device_id":str(device),
            "address_id":str(backup),"task_id":first["task_id"],"config_type":"saved","format":"json"}
        assert snapshot_json.headers["x-netconsole-config-export-key"]==sha256(json.dumps(scope_key,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        comparison_json=client.get(path+"/compare/export",params=comparison|{"requested_launch_id":cold_launch,"format":"json"},headers=reopened_headers)
        assert comparison_json.status_code==200 and comparison_json.json()["comparison"]==cold_diff.json()["comparison"]
        comparison_txt=client.get(path+"/compare/export",params=comparison|{"requested_launch_id":cold_launch,"format":"txt"},headers=reopened_headers)
        assert comparison_txt.status_code==200 and "SYNTHETIC" in comparison_txt.text and "LATER_VERSION" in comparison_txt.text
        assert client.get(path+"/"+second["task_id"]+"/export",params=reopened_params|{"config_type":"running","format":"txt"},headers=reopened_headers).status_code==503
        assert client.get(path+"/compare/export",params=comparison|{"requested_launch_id":cold_launch,"format":"txt","right_task_id":second["task_id"]},headers=reopened_headers).status_code==503
        # Retirement closes collection admission but preserves exact historical readback.
        with sqlite3.connect(site.directory/"static.sqlite3") as db:
            db.execute("UPDATE devices SET retired=1 WHERE device_id=?",(device,))
        retired_history=client.get(path,params=reopened_params,headers=reopened_headers)
        assert retired_history.status_code==200 and first["task_id"] in {row["task_id"] for row in retired_history.json()["items"]}
        retired_body=client.get(path+"/"+first["task_id"],params=reopened_params,headers=reopened_headers)
        assert retired_body.status_code==200 and retired_body.json()["running"]==body["running"]
        retired_export=client.get(path+"/"+first["task_id"]+"/export",
            params=reopened_params|{"config_type":"saved","format":"txt"},headers=reopened_headers)
        assert retired_export.status_code==200 and retired_export.content==body["saved"].encode()
        from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
        with cold_runtime.hold_site() as (retired_site,_,__):
            with pytest.raises(PermissionError):preview_runtime_target(retired_site,device,backup)
        empty_device=site.register_device("Retired config without history",kind="switch")
        empty_address=site.register_management_address(empty_device,"PRIMARY","192.0.2.83")
        with sqlite3.connect(site.directory/"static.sqlite3") as db:
            db.execute("UPDATE devices SET retired=1 WHERE device_id=?",(empty_device,))
        empty_scope=reopened_params|{"device_id":str(empty_device),"address_id":str(empty_address)}
        empty_history=client.get(path,params=empty_scope,headers=reopened_headers)
        assert empty_history.status_code==200 and empty_history.json()["items"]==[]
        assert client.get(path+"/"+first["task_id"],params=empty_scope,headers=reopened_headers).status_code==503



def test_config_comparison_never_reports_missing_or_over_budget_as_equal():
    from netconsole.backend.v2_persistent_config_snapshot import _bounded_diff
    assert _bounded_diff("sysname A","sysname A")["summary"]=={"added":0,"removed":0,"modified":0}
    too_large="\n".join("line "+str(i) for i in range(4000))
    assert _bounded_diff(too_large,too_large) is None
