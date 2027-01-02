"""Real first-run bootstrap, protected receipt and native launch with Linux Win32 seams."""
from contextlib import ExitStack,contextmanager,closing
from dataclasses import replace
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.application.rail_transit import v2_static_catalog_selected as selected_files
from netconsole.backend import (v2_product_first_run as first,v2_product_native_launch_prepare as prepare,
    v2_product_native_launch as native,v2_product_site_create as creation,v2_product_runtime_admission as runtime,
    v2_product_local_source as local_source,v2_persistent_catalog_writer as writer)
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as collector


@pytest.mark.parametrize("schema6,filename",[
    (False,"Static.json"),(True,"Static.json"),("empty","Static.json"),(True,"杭州9号线-基础资料.json"),
    ("plan","无人值守轻量包.json"),("legacy-plan","旧版无人值守轻量包.json"),
    ("vehicle-scope", "车辆运营范围.json"),
])
def test_first_run_requires_confirmation_preserves_source_and_cold_native_launch(tmp_path,monkeypatch,caplog,schema6,filename):
    empty=schema6=="empty"
    has_plan=schema6 in ("plan","legacy-plan")
    site_id=1 if empty else 55
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE","0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA",raising=False)
    monkeypatch.setattr(foundation,"test_data_root_base",lambda:tmp_path)
    # Test-data roots are under pytest's isolated fixture harness.
    source_root=tmp_path/"_runs"/"first-import"/"source";source_root.mkdir(parents=True)
    source=foundation.initialize_integer_site(source_root,55)
    line=source.register_organization("first line","line")
    source.register_site_profile("First imported line",line)
    station = source.register_organization("Station","station",line)
    device=source.save_device("Switch",kind="switch",org_id=line,primary_address="192.0.2.55")
    if schema6 is True:
        source.set_syslog_settings()
        blank=source.register_organization("Retired node","other",line)
        source.retire_unused_organization(blank,expected_name="Retired node",expected_kind="other",expected_parent_id=line)
        with closing(source._open("static",writable=True)) as db,db:
            db.execute("INSERT INTO device_metadata VALUES(?,?,?,?,?,?)",(device,"Company","Model","Serial","USER_CONFIRMED",101))
        raw=writer._static_snapshot(source)
    elif has_plan:
        from netconsole.repositories.v2_persistent_unattended_plan import save_unattended_plan
        source.set_syslog_settings()
        with closing(source._open("static")) as db:
            address=db.execute("SELECT address_id FROM management_addresses WHERE device_id=?",(device,)).fetchone()[0]
        saved_plan={"site_id":55,"syslog_enabled":True,"period_seconds":None,
            "quick_ping":[{"device_id":device,"address_id":address}],"heartbeat":[],"mr_mesh_link":[]}
        if schema6=="legacy-plan":
            # Exported by b4dfd51ad before Schema 10 introduced MR MESH plan targets.
            raw=(Path(__file__).parent/"fixtures"/"ground_unattended"/"first-run-plan-schema7.json").read_bytes()
            legacy=json.loads(raw)
            assert legacy["schema"]==7 and "unattended_plan_mesh_targets" not in legacy["records"]
        else:
            save_unattended_plan(source,saved_plan,None)
            raw=writer._static_snapshot(source)
            assert json.loads(raw)["schema"]==10
    elif schema6 == "vehicle-scope":
        from netconsole.repositories.v2_persistent_rail_base_data import VehicleOperatingScope, add_registered_vehicle
        source.set_syslog_settings()
        operating = VehicleOperatingScope((station,), ())
        add_registered_vehicle(source, "Vehicle with scope", None, operating_scope=operating, allow_scope_schema=True)
        snapshot = json.loads(source._export_complete_static_snapshot())
        assert (snapshot["schema"], snapshot["base_schema"]) == (21, 4)
        del snapshot["records"]["syslog_settings"]
        snapshot["base_schema"] = 3
        raw = first._canonical(snapshot)
    else:
        raw=source.export_static_snapshot(include_site_profile=True)
    downloads=tmp_path/"Downloads";downloads.mkdir()
    package=downloads/filename;package.write_bytes(raw)
    appdata=tmp_path/"AppData";appdata.mkdir()
    destination=tmp_path/"Business";destination.mkdir()
    operator=appdata/"NetConsole-V2-Operator"
    target=destination/"NetConsoleData-v2"
    volume="17"*8
    locks={}
    class Native:
        def open_checked(self,path,stack,*,directory,read_control,raw_writer=False,snapshot_reader=False,pinned_index=False):
            if not path.exists(): raise FileNotFoundError(path)
            assert directory==path.is_dir() and not path.is_symlink()
            state=locks.setdefault(path,[])
            kind="write" if raw_writer else "read" if snapshot_reader else "pin"
            if (kind=="write" and any(x in ("read","write") for x in state)) or (kind=="read" and "write" in state):
                raise PermissionError("native fixture sharing violation")
            state.append(kind);stack.callback(state.remove,kind)
            return path,SimpleNamespace(volume=int(volume,16),file_id=path.stat().st_ino.to_bytes(16,"little"))
        def create_empty_raw_slot(self,path,stack):
            path.touch(exist_ok=False)
            return self.open_checked(path,stack,directory=False,read_control=True,raw_writer=True)
        def snapshot_length(self,path,limit):
            if path.stat().st_size>limit: raise ValueError("length bound")
            return path.stat().st_size
        def read_snapshot(self,path,length):return path.read_bytes()[:length]
        def snapshot_chunks(self,path,length):yield self.read_snapshot(path,length)
        def rewind(self,path):pass
    class Acl:
        _owner="S-1-5-21-1"
        def check(self,*a,**k):pass
    @contextmanager
    def pin(path):
        assert path.is_dir() and not path.is_symlink()
        with ExitStack() as held:
            yield SimpleNamespace(canonical_root=path,volume_id=volume,file_id=path.stat().st_ino.to_bytes(16,"little").hex(),api=Native(),acl=Acl(),held=held)
    for module in (first,selected_files):
        monkeypatch.setattr(module,"pin_selected_windows_directory",pin)
    from netconsole.storage import v2_host_operator_approval as host_approval
    for module in (first,controls,prepare,native,writer,local_source,host_approval):
        monkeypatch.setattr(module,"_protected_profile",pin)
    for module in (first,bootstrap,runtime,collector,writer):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (bootstrap,creation,prepare,native):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(first,"_create_native_directory",lambda path,owner:path.mkdir())
    monkeypatch.setattr(first,"token_hex",lambda n:"a"*32)
    monkeypatch.setattr(bootstrap.IntegerPersistentBootstrapOperator,"_reject_test_promotion",staticmethod(lambda:None))
    monkeypatch.setattr(bootstrap,"_rename_no_replace",lambda a,b:a.rename(b) if not b.exists() else (_ for _ in ()).throw(FileExistsError(b)))
    monkeypatch.setattr(controls,"_Win32",Native);monkeypatch.setattr(controls,"_PrivateCaptureAcl",Acl)
    monkeypatch.setattr(controls,"_BOUNDARY_NAMES",frozenset())
    # Native production parser correctly rejects pytest TEST roots; preserve
    # every other receipt field and use the test-only root lexical seam.
    original_parse=controls._parse
    def parse(raw,location,expected_site_id,expected_site_schema,**kwargs):
        body=json.loads(raw)
        assert body["root"]==str(target)
        body["root"]=str(Path(target.anchor)/"synthetic-first-run-data")
        return replace(original_parse(first._canonical(body),location,expected_site_id,expected_site_schema,**kwargs),root=target)
    monkeypatch.setattr(controls,"_parse",parse)
    def command(follow,override=None):
        request=override or ({"command":"preview-first-empty","data_parent":str(destination),"display_name":"Blank first line"} if empty else {"command":"preview-first-import","data_parent":str(destination),"package":str(package)})
        control=StringIO(json.dumps(request)+"\n"+json.dumps(follow)+"\n");out=StringIO()
        result=first.serve_first_run(control,out,operator=operator)
        return result,[json.loads(row) for row in out.getvalue().splitlines()]
    if empty:
        status,events=command({}, {"command":"preview-first-empty","data_parent":str(destination),"display_name":"Blank first line","package":str(package)})
        assert status!=0 and [e["event"] for e in events]==["failed"]
        assert not operator.exists() and not target.exists()
    status,events=command({"command":"cancel-first-import","preview_id":"a"*32})
    assert status==0 and [e["event"] for e in events]==["preview","cancelled"]
    assert not operator.exists() and not target.exists()
    status,events=command({"command":"confirm-first-import","preview_id":"a"*32})
    assert status==0,events
    assert [e["event"] for e in events]==["preview","created"]
    assert events[0]["preview"]["source_snapshot_sha256"]==(None if empty else sha256(raw).hexdigest())
    assert (events[0]["preview"]["installed_snapshot_sha256"]==sha256(raw).hexdigest()) is (schema6 is True or has_plan)
    assert package.read_bytes()==raw
    assert json.loads((operator/"first-run-pending.json").read_bytes())["state"]=="COMMITTED"
    assert (operator/"catalog-runtime").is_dir()
    assert json.loads((operator/"site-create-highwater.json").read_bytes())["last_site_id"]==site_id
    selection=controls.read_fixed_catalog_selection(operator)
    receipt=controls.read_approved_catalog_receipt(selection.location,expected_site_id=site_id,expected_site_schema=3)
    first.verify_first_run_completion(operator,receipt)
    launch=native.consume_product_native_launch(selection,receipt)
    reopened=runtime.ProductRuntimeAdmission(selection,receipt,launch)
    if empty:
        from netconsole.backend import v2_product_runtime_config_snapshot_recovery as recovery
        from netconsole.backend.v2_product_runtime_config_snapshot import ProductRuntimeConfigSnapshotCoordinator
        from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

        monkeypatch.setattr(recovery, "_protected_profile", local_source._protected_profile)
        assert reopened.local_source_state() == "SETUP_REQUIRED"
        with reopened.hold_site() as (site, _, __):
            with pytest.raises(PermissionError, match="current machine-local source provenance unavailable"):
                with reopened.hold_local_source(site):
                    pytest.fail("an empty first-run site has no local collector source")
            stores = {name: site.directory / f"{name}.sqlite3" for name in ("static", "dynamic", "tasks", "history")}
        before_recovery = {name: path.read_bytes() for name, path in stores.items()}
        budget = ResourceBudget()
        ProductRuntimeConfigSnapshotCoordinator(
            reopened, "CONFIG_SNAPSHOT", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
        )
        assert "CONFIG_SNAPSHOT recovery unavailable" not in caplog.text
        assert {name: path.read_bytes() for name, path in stores.items()} == before_recovery
    with reopened.hold_site() as (site,_,__):
        with closing(site._open("static")) as db:
            assert db.execute("SELECT display_name FROM site_profile").fetchone()==(("Blank first line" if empty else "First imported line"),)
            assert db.execute("SELECT name FROM devices").fetchall()==([] if empty else [("Switch",)])
            if schema6 is True:
                assert db.execute("SELECT source FROM device_metadata").fetchall()==[("USER_CONFIRMED",)]
                assert db.execute("SELECT org_id FROM organization_retirements").fetchall()==[(blank,)]
        from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan
        assert read_unattended_plan(site)==(saved_plan if has_plan else None)
        from netconsole.repositories.v2_config_snapshot_schema import require_mr_mesh_current_schema

        require_mr_mesh_current_schema(site)
        with closing(site._open("history")) as db:
            assert db.execute(
                "SELECT sql FROM sqlite_schema WHERE name IN ('ac_mesh_link_observations','ac_mesh_link_history_range') ORDER BY name",
            ).fetchall() == [(foundation._AC_MESH_HISTORY_RANGE_DDL,), (foundation._AC_MESH_LINK_DDL,)]
        if empty:
            from netconsole.repositories.v2_static_catalog_export import export_static_catalog

            initial = json.loads(export_static_catalog(site, site_id=site_id))
            assert initial["schema"] == 9
            assert initial["records"]["vehicle_device_address_assignments"] == []
            with closing(site._open("tasks")) as db:
                assert db.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)
        if has_plan:
            from netconsole.repositories.v2_static_catalog_export import export_static_catalog
            assert export_static_catalog(site,site_id=site_id)==raw
            with closing(site._open("tasks")) as db:
                assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()==(0,)
        if schema6 == "vehicle-scope":
            from netconsole.repositories.v2_persistent_rail_base_data import read_rail_base_data
            from netconsole.repositories.v2_static_catalog_export import export_static_catalog

            installed = json.loads(export_static_catalog(site, site_id=site_id))
            assert (installed["schema"], installed["base_schema"]) == (21, 4)
            assert read_rail_base_data(site)["vehicles"][0]["operating_scope"] == operating.wire()
    if empty:
        _assert_first_vehicle_assignment(operator, target, reopened, pin, parse, Native, Acl, monkeypatch)
    before={path:path.read_bytes() for path in target.rglob("*") if path.is_file()}
    status,events=command({"command":"confirm-first-import","preview_id":"a"*32})
    assert status!=0 and [e["event"] for e in events]==["failed"]
    assert all(path.read_bytes()==data for path,data in before.items())
    # Failure after actual DATA/CONTROL creation but before launch ticket is
    # committed leaves independent pending evidence. A later wizard cannot
    # overwrite or reinitialize either partially admitted directory.
    appdata2=tmp_path/"AppData2";appdata2.mkdir()
    destination=tmp_path/"Business2";destination.mkdir()
    operator=appdata2/"NetConsole-V2-Operator";target=destination/"NetConsoleData-v2"
    monkeypatch.setattr(first,"stage_fixed_product_native_launch",lambda *_a,**_kw: (_ for _ in ()).throw(OSError("injected ticket failure")))
    status,events=command({"command":"confirm-first-import","preview_id":"a"*32})
    assert status!=0 and [e["event"] for e in events]==["preview","failed"]
    assert json.loads((operator/"first-run-pending.json").read_bytes())["state"]=="PENDING"
    assert (target/str(site_id)/"static.sqlite3").exists()
    selection=controls.read_fixed_catalog_selection(operator)
    receipt=controls.read_approved_catalog_receipt(selection.location,expected_site_id=site_id,expected_site_schema=3)
    with pytest.raises(PermissionError,match="completion"):
        first.verify_first_run_completion(operator,receipt)
    retained={path:path.read_bytes() for path in target.rglob("*") if path.is_file()}
    status,events=command({"command":"confirm-first-import","preview_id":"a"*32})
    assert status!=0 and [e["event"] for e in events]==["failed"]
    assert all(path.read_bytes()==data for path,data in retained.items())


def _assert_first_vehicle_assignment(operator, target, owner, pin, parse, native_handles, acl, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from fastapi.testclient import TestClient

    from netconsole.backend import v2_persistent_catalog as catalog, v2_product_primary_anchor as primary_anchor
    from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
    from netconsole.repositories import v2_persistent_catalog as repo_catalog
    from netconsole.repositories.v2_static_catalog_export import export_static_catalog
    from netconsole.storage import v2_persistent_bootstrap as storage_bootstrap

    monkeypatch.setattr(storage_bootstrap, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(primary_anchor, "_protected_profile", pin)
    for module in (writer, repo_catalog):
        monkeypatch.setattr(module, "_Win32", native_handles)
        monkeypatch.setattr(module, "_PrivateCaptureAcl", acl)
    for module in (writer, primary_anchor):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(writer, "_parse", parse)

    headers = {"x-netconsole-session": "a" * 32}
    rail = "/api/v2/integer/catalog/rail-base-data"
    organizations = "/api/v2/integer/catalog/organizations"
    segments = "/api/v2/integer/catalog/rail-placement/segments"
    empty_scope = {"station_ids": [], "segment_ids": []}
    databases = [target / "1" / f"{domain}.sqlite3" for domain in ("dynamic", "tasks", "history")]
    before = {path: path.read_bytes() for path in databases}

    def open_catalog(admission):
        return catalog.open_v2_persistent_catalog(
            admission.enrollment, session_token="a" * 32, launch_id=admission.launch_id,
            runtime_admission=admission, live_static_enrollment=admission.live_static_enrollment,
        )

    with open_catalog(owner) as app, TestClient(app) as client:
        scope = {"site_id": "1", "requested_launch_id": owner.launch_id}
        ready = client.get("/api/v2/integer/ready", headers=headers)
        assert ready.status_code == 200, ready.text
        assert ready.json()["rail_vehicle_assignment_write_enabled"]
        device = client.post("/api/v2/integer/catalog/devices", params=scope, headers=headers, json={
            "name": "First MR", "kind": "mr", "org_id": "1", "primary_address": "192.0.2.77", "backup_address": None,
        })
        assert device.status_code == 200, device.text
        vehicle = client.post(f"{rail}/vehicles", params=scope, headers=headers, json={"fleet_code": "Train A", "home": None})
        assert vehicle.status_code == 200, vehicle.text
        base = client.get(rail, params=scope, headers=headers)
        assert base.status_code == 200, base.text
        assert base.json()["vehicle_assignment_schema_enabled"]
        assert base.json()["vehicle_assignments"] == []
        vehicle_id = vehicle.json()["vehicle_id"]
        assert base.json()["vehicles"][0]["operating_scope"] == empty_scope
        address, = base.json()["mr_addresses"]
        assert address["device_id"] == device.json()["device_id"]
        saved = client.post(f"{rail}/vehicle-assignments", params=scope, headers=headers, json={
            "vehicle_id": str(vehicle.json()["vehicle_id"]), "device_id": str(address["device_id"]),
            "address_id": str(address["address_id"]), "role": address["role"],
            "expected_address": address["address"], "effective_from": "2026-12-21T00:00:00.000Z",
        })
        assert saved.status_code == 200, saved.text
        assignment = {
            "assignment_id": saved.json()["assignment_id"], "vehicle_id": vehicle.json()["vehicle_id"],
            "fleet_code": "Train A", **address, "effective_from": "2026-12-21T00:00:00.000Z", "effective_until": None,
        }
        assert saved.json()["vehicle_assignments"] == [assignment]

        stations = []
        for name in ("Origin", "Next", "Independent station"):
            registered = client.post(organizations, params=scope, headers=headers, json={
                "name": name, "kind": "station", "parent_id": "1",
                "expected_parent": {"name": "Blank first line", "kind": "line", "parent_id": None},
            })
            assert registered.status_code == 200, registered.text
            stations.append(registered.json()["org_id"])
        segment_ids = []
        for direction in ("UP", "DOWN"):
            registered = client.post(segments, params=scope, headers=headers, json={
                "from_org_id": str(stations[0]), "to_org_id": str(stations[1]), "direction": direction,
            })
            assert registered.status_code == 200, registered.text
            segment_ids.append(registered.json()["segment_id"])

        vehicle_path = f"{rail}/vehicles/{vehicle_id}"
        vehicle_update = {"fleet_code": "Train A", "home": None, "expected_fleet_code": "Train A", "expected_home_org_id": None}
        saved_scope = {"station_ids": stations[1:], "segment_ids": segment_ids}
        requested_scope = {field: list(map(str, values)) for field, values in saved_scope.items()}
        wrong = client.put(vehicle_path, params=scope, headers=headers, json={
            **vehicle_update, "fleet_code": "Must not change", "operating_scope": {"station_ids": ["1"], "segment_ids": []},
            "expected_operating_scope": empty_scope,
        })
        assert wrong.status_code == 409, wrong.text
        with owner.hold_site() as (site, _, __):
            assert preflight_static_snapshot(export_static_catalog(site, site_id=1), expected_site_id=1).schema == 9
        successful = client.put(vehicle_path, params=scope, headers=headers, json={
            **vehicle_update, "operating_scope": {**requested_scope, "station_ids": requested_scope["station_ids"][::-1]},
            "expected_operating_scope": empty_scope,
        })
        assert successful.status_code == 200, successful.text
        assert successful.json()["vehicles"][0]["operating_scope"] == saved_scope
        with owner.hold_site() as (site, _, __):
            full_snapshot = export_static_catalog(site, site_id=1)
            assert sha256(full_snapshot).hexdigest() == owner._receipt.static_snapshot_sha256
            proof = preflight_static_snapshot(full_snapshot, expected_site_id=1)
            assert (proof.schema, proof.base_schema) == (21, 9)
        backup, = (operator / "catalog-control").glob("vehicle-operating-scope-before-*.sqlite3")
        assert backup.with_suffix(".json").is_file()
        stale = client.put(vehicle_path, params=scope, headers=headers, json={
            **vehicle_update, "fleet_code": "Must not change", "operating_scope": empty_scope,
            "expected_operating_scope": empty_scope,
        })
        assert stale.status_code == 409
        legacy = client.put(vehicle_path, params=scope, headers=headers, json=vehicle_update)
        assert legacy.status_code == 200, legacy.text
        assert legacy.json()["vehicles"][0]["operating_scope"] == saved_scope

        def revise_scope(station_ids):
            return client.put(vehicle_path, params=scope, headers=headers, json={
                **vehicle_update, "expected_operating_scope": requested_scope,
                "operating_scope": {**requested_scope, "station_ids": list(map(str, station_ids))},
            })

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(revise_scope, ([stations[0], stations[-1]], stations)))
        assert sorted(result.status_code for result in results) == [200, 409]
        winner = next(result for result in results if result.status_code == 200)
        saved_scope = winner.json()["vehicles"][0]["operating_scope"]
        requested_scope = {field: list(map(str, values)) for field, values in saved_scope.items()}
        retirement = client.request("DELETE", f"{organizations}/{stations[-1]}/retire", params={"site_id": "1"}, headers=headers, json={
            "expected_name": "Independent station", "expected_kind": "station", "expected_parent_id": 1,
        })
        assert retirement.status_code == 400
        assert "vehicle operating scope" in retirement.text

    selection = controls.read_fixed_catalog_selection(operator)
    receipt = controls.read_approved_catalog_receipt(selection.location, expected_site_id=1, expected_site_schema=3)
    first.verify_first_run_completion(operator, receipt)
    restarted = runtime.ProductRuntimeAdmission(selection, receipt, "b" * 32)
    with open_catalog(restarted) as app, TestClient(app) as client:
        scope = {"site_id": "1", "requested_launch_id": restarted.launch_id}
        read = client.get(rail, params=scope, headers=headers)
        assert read.status_code == 200, read.text
        assert read.json()["vehicle_assignments"] == [assignment]
        assert read.json()["vehicles"][0]["operating_scope"] == saved_scope
        cleared = client.put(vehicle_path, params=scope, headers=headers, json={
            **vehicle_update, "operating_scope": empty_scope, "expected_operating_scope": requested_scope,
        })
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["vehicles"][0]["operating_scope"] == empty_scope
        assert cleared.json()["vehicle_assignments"] == [assignment]
        rejected = client.post(f"{rail}/vehicles", params=scope, headers=headers, json={
            "fleet_code": "Rejected train", "home": None,
            "operating_scope": {"station_ids": [str(stations[-1])], "segment_ids": ["999999"]},
        })
        assert rejected.status_code == 409
        created = client.post(f"{rail}/vehicles", params=scope, headers=headers, json={
            "fleet_code": "Train B", "home": None,
            "operating_scope": {"station_ids": list(map(str, stations[:2])), "segment_ids": list(map(str, segment_ids))},
        })
        assert created.status_code == 200, created.text
        assert [row["fleet_code"] for row in created.json()["vehicles"]] == ["Train A", "Train B"]
    assert all(path.read_bytes() == snapshot for path, snapshot in before.items())
