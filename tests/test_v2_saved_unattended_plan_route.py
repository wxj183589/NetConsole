"""Actual protected Static plan route and native cold read, not a mock store."""
from contextlib import closing
from hashlib import sha256
import json

import pytest
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from test_v2_runtime_metadata_write import admitted  # noqa: F401
from test_v2_product_runtime_heartbeat import runtime_site_fixture, enrolled  # noqa: F401


def assert_cold_saved_plan(current, previous, launch_id):
    current_management = current["management"]
    previous_management = previous["management"]
    assert current_management["action_token"] != previous_management["action_token"]
    assert current == previous | {
        "launch_id": launch_id,
        "management": previous_management | {"action_token": current_management["action_token"]},
    }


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
        assert_cold_saved_plan(loaded.json(), latest, restarted.launch_id)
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


@pytest.mark.parametrize("switch_operations_with_mr", [
    (), ("SWITCH_LLDP",), ("SWITCH_PORT_INVENTORY",), ("SWITCH_LLDP", "SWITCH_PORT_INVENTORY"),
])
def test_saved_switch_plan_route_adds_backed_up_extension_and_cold_reads_reviewed_selection(admitted, switch_operations_with_mr):
    owner, site = admitted.owner, admitted.site
    path = "/api/v2/integer/unattended/plan"
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": str(site.site_id), "launch_id": owner.launch_id}
    with closing(site._open("static")) as db:
        address_id, role, address = db.execute(
            "SELECT address_id,role,address FROM management_addresses WHERE device_id=?", (admitted.device,),
        ).fetchone()
    endpoint = {"device_id": str(admitted.device), "address_id": str(address_id), "role": role, "address": address}
    switch_targets = [endpoint | {"operation": op} for op in ("SWITCH_PORT_INVENTORY", "SWITCH_LLDP")]
    legacy = {"quick_ping_targets": [{"device_id": str(admitted.device), "address_id": str(address_id)}],
              "heartbeat_targets": [], "syslog": False, "period_seconds": None}
    plan = legacy | {"quick_ping_targets": [], "period_seconds": 17, "switch_targets": switch_targets}
    nonstatic = {file: file.read_bytes() for file in site.directory.glob("*.sqlite3") if file.name != "static.sqlite3"}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        if switch_operations_with_mr:
            created = client.post("/api/v2/integer/catalog/devices", params={"site_id": scope["site_id"]},
                                  headers=headers, json={"name": "Ground MR", "kind": "mr",
                                  "org_id": str(admitted.line), "primary_address": "192.0.2.81", "backup_address": None})
            assert created.status_code == 200, created.text
            mr = created.json()["device_id"]
            with closing(site._open("static")) as db:
                mr_address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (mr,)).fetchone()
            plan = plan | {"mr_mesh_targets": [{"device_id": str(mr), "address_id": str(mr_address)}],
                           "switch_targets": [row for row in switch_targets if row["operation"] in switch_operations_with_mr]}

        def save(selected, revision):
            return client.put(path, params=scope, headers=headers, json={
                "plan": selected, "expected_revision": revision, "syslog_revision": None,
            })

        initial = save(legacy, None)
        assert initial.status_code == 200, initial.text
        previous = initial.json()["revision"]
        before = (site.directory / "static.sqlite3").read_bytes()
        assert save(plan, None).status_code == 409
        assert save(plan | {"switch_targets": [row | {"address": "192.0.2.99"} for row in switch_targets]}, previous).status_code == 409
        assert list(admitted.control.glob("unattended-switch-plan-before-*")) == []
        assert (site.directory / "static.sqlite3").read_bytes() == before
        response = save(plan, previous)
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved["revision"] != previous
        if switch_operations_with_mr:
            assert [row["state"] for row in saved["plan"]["mr_mesh_targets"]] == ["READY"]
        assert saved["plan"]["switch_targets"] == [
            row | {"device_id": admitted.device, "address_id": address_id, "state": "READY", "device_name": "before", "reason": None}
            for row in plan["switch_targets"]
        ]
        backup, = admitted.control.glob("unattended-switch-plan-before-*.sqlite3")
        assert backup.read_bytes() == before
        assert json.loads(backup.with_suffix(".json").read_bytes())["backup_sha256"] == sha256(before).hexdigest()
        assert client.get(path, params=scope, headers=headers).json() == saved

    cold = admitted.admission()
    restarted = ProductRuntimeAdmission(admitted.selection, cold.static_receipt, "b" * 32)
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token="a" * 32, launch_id=restarted.launch_id,
        runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
    ) as app, TestClient(app) as client:
        new_scope = scope | {"launch_id": restarted.launch_id}
        assert_cold_saved_plan(client.get(path, params=new_scope, headers=headers).json(), saved, restarted.launch_id)
        retired = client.delete(f"/api/v2/integer/catalog/devices/{admitted.device}", params={"site_id": str(site.site_id)}, headers=headers)
        assert retired.status_code == 200, retired.text
        changed = client.get(path, params=new_scope, headers=headers).json()
        assert changed["revision"] == saved["revision"]
        assert changed["plan"]["switch_targets"] == [
            row | {"state": "UNAVAILABLE", "reason": "TARGET_RETIRED"} for row in saved["plan"]["switch_targets"]
        ]
        assert changed["plan"]["mr_mesh_targets"] == saved["plan"]["mr_mesh_targets"]
    assert all(file.read_bytes() == before for file, before in nonstatic.items())
    assert not any(file.is_file() for file in (site.directory / "raw").rglob("*"))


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
        assert_cold_saved_plan(loaded.json(), latest.json(), restarted.launch_id)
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


def test_saved_ac_plan_first_extension_backup_roundtrip_and_frozen_address(admitted):
    from threading import Event

    from netconsole.application.rail_transit.v2_static_catalog_import import _snapshot_preview
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import apply_static_upgrade, create_static_upgrade
    from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot
    from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
    from netconsole.repositories.v2_integer_foundation import initialize_integer_site_from_snapshot
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_static_catalog_export import export_static_catalog

    owner = admitted.owner
    path = "/api/v2/integer/unattended/plan"
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "launch_id": owner.launch_id}
    static = admitted.site.directory / "static.sqlite3"
    tasks_path = admitted.site.directory / "tasks.sqlite3"
    tasks_before = tasks_path.read_bytes()
    with catalog.open_v2_persistent_catalog(owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
            runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        device = {"name": "Ground AC", "kind": "ac", "org_id": str(admitted.line),
                  "primary_address": "192.0.2.80", "backup_address": "192.0.2.81"}
        created = client.post("/api/v2/integer/catalog/devices", params={"site_id": "8"}, headers=headers, json=device)
        assert created.status_code == 200, created.text
        ac_id = created.json()["device_id"]
        with closing(admitted.site._open("static")) as db:
            address_id, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=? AND role='BACKUP'", (ac_id,)).fetchone()
        original = {"quick_ping_targets": [{"device_id": str(ac_id), "address_id": str(address_id)}],
                    "heartbeat_targets": [], "syslog": False, "period_seconds": None}
        first = client.put(path, params=scope, headers=headers, json={
            "plan": original, "expected_revision": None, "syslog_revision": None,
        })
        assert first.status_code == 200, first.text
        baseline = _static_snapshot(admitted.site)
        before = static.read_bytes()
        backups = set(admitted.control.glob("unattended-ac-plan-before-*.sqlite3"))
        target = {"device_id": str(ac_id), "address_id": str(address_id), "role": "BACKUP", "address": "192.0.2.81"}
        active = original | {"quick_ping_targets": [], "ac_resource_targets": [target], "period_seconds": 60}
        body = {"plan": active, "expected_revision": first.json()["revision"], "syslog_revision": None}
        invalid = client.put(path, params=scope, headers=headers, json=body | {"plan": active | {
            "ac_resource_targets": [target | {"role": "PRIMARY"}],
        }})
        assert invalid.status_code == 409, invalid.text
        assert set(admitted.control.glob("unattended-ac-plan-before-*.sqlite3")) == backups
        saved = client.put(path, params=scope, headers=headers, json=body)
        assert saved.status_code == 200, saved.text
        exact_backup, = set(admitted.control.glob("unattended-ac-plan-before-*.sqlite3")) - backups
        assert exact_backup.read_bytes() == before
        saved_plan = saved.json()
        expected_target = target | {"device_id": ac_id, "address_id": address_id, "state": "READY",
                                    "device_name": "Ground AC", "reason": None}
        assert saved_plan["plan"]["ac_resource_targets"] == [expected_target]
        assert client.put(path, params=scope, headers=headers, json=body).status_code == 409

    live = _ReadOnlySite(admitted.site.directory, 8, Event(), domains=("static",))
    snapshot = export_static_catalog(live, site_id=8)
    assert snapshot == _static_snapshot(admitted.site)
    checked = preflight_static_snapshot(snapshot, expected_site_id=8)
    preview = _snapshot_preview(snapshot, checked, "Ground-AC.json")
    assert preview.snapshot_schema == 13 and preview.unattended_plan_ac_targets == 1
    assert checked.records["unattended_plan_ac_targets"][0].items() >= {
        "device_id": ac_id, "address_id": address_id, "role": "BACKUP", "address": "192.0.2.81",
    }.items()
    for name, source in [("restored", snapshot), ("upgraded", baseline)]:
        root = admitted.root.parent / name
        root.mkdir()
        imported = initialize_integer_site_from_snapshot(root, 8, source)
        if name == "upgraded":
            package = create_static_upgrade(baseline, snapshot, site_id=8)
            assert apply_static_upgrade(imported, package, expected_base=sha256(baseline).hexdigest()) == {"unattended_plan_changes": 1}
        assert _static_snapshot(imported) == snapshot

    cold = ProductRuntimeAdmission(admitted.selection, owner.static_receipt, "b" * 32)
    scope["launch_id"] = cold.launch_id
    with catalog.open_v2_persistent_catalog(cold.enrollment, session_token="a" * 32, launch_id=cold.launch_id,
            runtime_admission=cold, live_static_enrollment=cold.live_static_enrollment) as app, TestClient(app) as client:
        assert_cold_saved_plan(client.get(path, params=scope, headers=headers).json(), saved_plan, cold.launch_id)
        addressed = client.put(f"/api/v2/integer/catalog/devices/{ac_id}", params={"site_id": "8"}, headers=headers,
                               json=device | {"backup_address": "192.0.2.82"})
        assert addressed.status_code == 400, addressed.text
        # Inject catalog drift only in the isolated fixture. Ordinary runtime
        # edits already refuse to replace an existing approved management IP.
        import sqlite3
        with closing(sqlite3.connect(static)) as db, db:
            db.execute("UPDATE management_addresses SET address=? WHERE address_id=?", ("192.0.2.82", address_id))
        from netconsole.backend.v2_unattended_plan import reviewed_unattended_plan
        from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan

        current = admitted.site
        review = reviewed_unattended_plan(current, read_unattended_plan(current), schema_ready=True)
        assert review["revision"] == saved_plan["revision"]
        assert review["plan"]["ac_resource_targets"] == [expected_target | {"state": "UNAVAILABLE", "reason": "ADDRESS_CHANGED"}]
        changed_snapshot = _static_snapshot(admitted.site)
        assert preflight_static_snapshot(changed_snapshot, expected_site_id=8).records["unattended_plan_ac_targets"] == checked.records["unattended_plan_ac_targets"]
        with closing(sqlite3.connect(static)) as db, db:
            db.execute("UPDATE management_addresses SET address=? WHERE address_id=?", ("192.0.2.81", address_id))
    assert tasks_path.read_bytes() == tasks_before
    assert not list((admitted.site.directory / "raw").rglob("*.raw"))
    assert owner.read_resident_plan_intent() is None


def test_mr_mesh_plan_rejects_unusable_identity_before_first_static_write(admitted, monkeypatch):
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
        def unexpected_write(*args, **kwargs):
            raise AssertionError("invalid MR target reached the Static writer")
        monkeypatch.setattr(type(owner), "metadata_writer", unexpected_write)
        denied=client.put(path,params=scope,headers=headers,json=body)
        assert denied.status_code==409,denied.text
    assert static.read_bytes()==before
    assert not list(admitted.control.glob("unattended-plan-before-*"))
