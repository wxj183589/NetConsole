"""Actual SQLite metadata edits through the enrolled product runtime; native handles emulated."""
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
from netconsole.application.rail_transit import v2_integer_persistent_collector_lease as collector
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_persistent_catalog_writer as writer
from netconsole.backend import v2_product_static_publication as replacement_recovery
from netconsole.backend import v2_product_runtime_admission as runtime
from netconsole.backend import v2_product_runtime_resident_plan as resident_plan
from netconsole.backend import v2_product_local_source as local_source
from netconsole.backend import v2_product_primary_anchor as primary_anchor
from netconsole.backend import v2_product_runtime_syslog_history as syslog_history
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.repositories import v2_persistent_catalog as repo_catalog
from netconsole.storage import v2_catalog_operator_receipt as controls


@pytest.fixture
def admitted(tmp_path,monkeypatch):
    root=tmp_path/"data";root.mkdir()
    operator=tmp_path/"NetConsole-V2-Operator";operator.mkdir()
    control=operator/"catalog-control";control.mkdir()
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE","0")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA",raising=False)
    site=foundation.initialize_integer_site(root,8)
    line=site.register_organization("line","line")
    site.register_site_profile("test primary",line)
    site.set_syslog_settings()
    device=site.save_device("before",kind="switch",org_id=line,primary_address="192.0.2.1")
    guard=site.directory/collector._GUARD;guard.touch()
    persistent=foundation.PersistentIntegerSite(root,8)
    digest=sha256(writer._static_snapshot(persistent)).hexdigest()
    volume="17"*8
    root_id="31"*16
    control_id="51"*16
    pin=bootstrap.IntegerPersistentBootstrapPin(volume,root_id,8,digest)
    marker=root/".netconsole-v2-persistent";marker.write_bytes(bootstrap._marker_bytes(pin,state="READY"))
    receipt_path=control/"catalog-enrollment.json"
    receipt_path.write_bytes(json.dumps({
        "kind":"netconsole-v2-catalog-enrollment","schema":1,"site_id":8,"state":"READY","root":str(root),
        "site_schema":foundation._SCHEMA_VERSION,"root_volume_id":volume,"root_file_id":root_id,
        "static_snapshot_sha256":digest,"ready_marker_sha256":sha256(marker.read_bytes()).hexdigest(),
    },sort_keys=True,separators=(",",":")).encode())
    monkeypatch.setattr(controls,"_BOUNDARY_NAMES",frozenset())
    location=controls.TrustedCatalogReceiptLocation(control,volume,control_id)
    selection=controls.ApprovedCatalogSelection(location,8)
    locks={}
    class Native:
        def open_checked(self,path,stack,*,directory,read_control,raw_writer=False,snapshot_reader=False,pinned_index=False):
            if not path.exists(): raise FileNotFoundError(path)
            assert not path.is_symlink() and path.is_dir()==directory
            kind="write" if raw_writer else "read" if snapshot_reader else "pin"
            active=locks.setdefault(path,[])
            if kind=="write" and any(v in ("read","write") for v in active) or kind=="read" and "write" in active:
                raise PermissionError("native sharing violation")
            active.append(kind)
            stack.callback(active.remove,kind)
            return path,SimpleNamespace(volume=int(volume,16),file_id=path.stat().st_ino.to_bytes(16,"little"))
        def create_empty_raw_slot(self,path,stack):
            path.touch(exist_ok=False)
            return self.open_checked(path,stack,directory=False,read_control=True,raw_writer=True)
        def snapshot_length(self,path,limit):
            size=path.stat().st_size
            if size>limit: raise ValueError("native snapshot limit")
            return size
        def read_snapshot(self,path,length): return path.read_bytes()[:length]
        def snapshot_chunks(self,path,length): yield self.read_snapshot(path,length)
        def rewind(self,path): pass
    class Acl:
        _owner="S-1-5-21-1"
        def check(self,*_a,**_kw): pass
    @contextmanager
    def root_pin(path):
        assert path==root
        yield SimpleNamespace(canonical_root=root,volume_id=volume,file_id=root_id,api=Native(),acl=Acl())
    @contextmanager
    def control_pin(path):
        assert path==control
        yield SimpleNamespace(canonical_root=control,volume_id=volume,file_id=control_id,api=Native(),acl=Acl())
    for module in (writer,runtime,collector):
        monkeypatch.setattr(module,"pin_persistent_windows_root",root_pin)
    from netconsole.storage import v2_persistent_bootstrap as storage_bootstrap
    monkeypatch.setattr(storage_bootstrap,"pin_persistent_windows_root",root_pin)
    # Bind the already imported recovery consumer so teardown restores its native pin.
    for module in (writer, controls, local_source, primary_anchor, resident_plan, syslog_history):
        monkeypatch.setattr(module,"_protected_profile",control_pin)
    for module in (writer,controls,repo_catalog):
        monkeypatch.setattr(module,"_Win32",Native)
        monkeypatch.setattr(module,"_PrivateCaptureAcl",Acl)
    # Keep canonical parser, substitute only the isolated test path that the
    # real product rightly refuses as a production data-root candidate.
    actual_parse=controls._parse
    def parse(raw,location,expected_site_id,expected_site_schema,**kw):
        value=json.loads(raw)
        assert value["root"]==str(root)
        value["root"]=str(Path(root.anchor)/"synthetic-data-root")
        fake=json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
        return replace(actual_parse(fake,location,expected_site_id,expected_site_schema,**kw),root=root)
    monkeypatch.setattr(controls,"_parse",parse)
    monkeypatch.setattr(writer,"_parse",parse)
    monkeypatch.setattr(writer,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(primary_anchor,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(replacement_recovery,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(replacement_recovery,"_rename_no_replace",Path.rename)
    monkeypatch.setattr(replacement_recovery,"_move_ticket",Path.rename)

    @contextmanager
    def rename_replacement_proof(profile, path):
        with ExitStack() as held:
            yield replacement_recovery._pin_raw_object(profile, path, held, write=True)

    monkeypatch.setattr(replacement_recovery,"_rename_ticket",rename_replacement_proof)
    def admission():
        receipt=controls.read_approved_catalog_receipt(location,expected_site_id=8,expected_site_schema=foundation._SCHEMA_VERSION)
        return runtime.ProductRuntimeAdmission(selection,receipt,"a"*32)
    runtime_owner=admission()
    return SimpleNamespace(root=root,control=control,site=site,device=device,line=line,marker=marker,
        receipt_path=receipt_path,owner=runtime_owner,admission=admission,guard=guard,locks=locks,selection=selection,Native=Native,Acl=Acl)


def test_enrolled_product_metadata_edit_no_grant_and_restart_preserves_ids(admitted):
    owner=admitted.owner
    headers={"x-netconsole-session":"a"*32}
    base="/api/v2/integer/catalog/devices"
    params={"site_id":"8"}
    initial=owner.static_receipt
    # Runtime must not acquire an independently staged long-lived writer
    # alongside its own native mutation guard.
    with pytest.raises(ValueError, match="cannot be held together"):
        with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
            runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment,catalog_write_owner=object()):
            pytest.fail("two Catalog writer scopes opened")
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        caps=client.get("/api/v2/integer/ready",headers=headers).json()
        assert caps["metadata_edit_enabled"] and not caps["write_enabled"] and not caps["address_correction_enabled"]
        payload={"name":"updated","kind":"switch","org_id":admitted.line}
        fit_ap_payload={**payload,"kind":"fit_ap"}
        path=f"{base}/{admitted.device}"
        assert client.put(path,params=params,json=payload).status_code==401
        assert client.post(base,params=params,headers=headers,json={**payload,"primary_address":None,"backup_address":None}).status_code==400
        assert client.delete(path,params={"site_id":"9"},headers=headers).status_code==409
        assert client.put(path,params=params,headers=headers,json={**payload,"kind":"mr"}).status_code==400
        assert client.post(base,params=params,headers=headers,json={**fit_ap_payload,"primary_address":"192.0.2.3","backup_address":None}).status_code==400
        assert client.put(path,params=params,headers=headers,json=fit_ap_payload).status_code==400
        assert client.put(path,params=params,headers=headers,json={**payload,"primary_address":"192.0.2.2","backup_address":None}).status_code==400
        response=client.put(path,params=params,headers=headers,json=payload)
        assert response.status_code==200,response.text
        assert owner.static_receipt != initial
        assert client.get("/api/v2/integer/ready",headers=headers).json()["metadata_edit_enabled"]
        assert client.put(path,params=params,headers=headers,json={**payload,"name":"again"}).status_code==200
        assert client.get(path,params=params,headers=headers).status_code==200
    assert not (admitted.control/"product-catalog-write-approval.json").exists()
    restarted=admitted.admission()
    assert restarted.static_receipt==owner.static_receipt
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            assert db.execute("SELECT device_id,name,kind,org_id FROM devices").fetchall()==[(admitted.device,"again","switch",admitted.line)]
            assert db.execute("SELECT address_id,address FROM management_addresses").fetchall()==[(1,"192.0.2.1")]


def test_enrolled_product_replaces_device_with_same_installation_identity(admitted):
    owner = admitted.owner
    headers = {"x-netconsole-session": "a" * 32}
    base = "/api/v2/integer/catalog/devices"
    path = f"{base}/{admitted.device}"
    params = {"site_id": "8"}
    archive_params = {**params, "inventory": "true", "include_replacements": "true"}
    payload = {
        "name": "before", "kind": "switch", "org_id": str(admitted.line),
        "primary_address": "192.0.2.1", "backup_address": None,
    }
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        replacement_path = f"{path}/replace"
        replacement_params = {**params, "requested_launch_id": owner.launch_id}
        original = client.get(path, params=params, headers=headers).json()
        assert client.get(path, params=archive_params, headers=headers).json()["replacements"] == {
            "predecessor_id": None, "successor_id": None,
        }
        assert "replacements" not in client.get(path, params={**params, "inventory": "true"}, headers=headers).json()
        original_address_id = original["addresses"]["items"][0]["address_id"]
        replacement = {**payload, "expected_primary_address_id": original_address_id}
        assert client.post(replacement_path, params=replacement_params, headers=headers, json=replacement).status_code == 409
        assert client.delete(path, params=params, headers=headers).status_code == 200
        previous = client.get(path, params=params, headers=headers)
        assert previous.status_code == 200
        assert previous.json()["device"]["retired"]
        assert client.post(base, params=params, headers=headers, json=payload).status_code == 400
        assert client.post(replacement_path, params=replacement_params | {"requested_launch_id": "stale"},
                           headers=headers, json=replacement).status_code == 409
        assert client.post(replacement_path, params=replacement_params, headers=headers,
                           json=replacement | {"expected_primary_address_id": 999}).status_code == 409
        response = client.post(replacement_path, params=replacement_params, headers=headers, json=replacement)
        assert response.status_code == 200, response.text
        new_id = response.json()["device_id"]
        assert str(new_id) != str(admitted.device)
        new_path = f"{base}/{new_id}"
        result = client.get(new_path, params=params, headers=headers).json()
        assert result["device"]["name"] == "before" and not result["device"]["retired"]
        new_address = result["addresses"]["items"][0]
        assert new_address["address_id"] != original_address_id and new_address["address"] == "192.0.2.1"
        assert client.get(path, params=params, headers=headers).json() == previous.json()
        assert client.post(replacement_path, params=replacement_params, headers=headers, json=replacement).status_code == 409
        assert client.put(new_path, params=params, headers=headers,
                          json={"name": "renamed", "kind": "switch", "org_id": str(admitted.line)}).status_code == 200
        assert client.delete(new_path, params=params, headers=headers).status_code == 200
        assert client.post(replacement_path, params=replacement_params, headers=headers, json=replacement).status_code == 409
    assert list(admitted.control.glob("device-replacement-before-*.sqlite3"))
    restarted = admitted.admission()
    assert restarted.static_receipt == owner.static_receipt
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT * FROM device_replacements").fetchall() == [(admitted.device, int(new_id))]
    with catalog.open_v2_persistent_catalog(
        restarted.enrollment, session_token="a" * 32, launch_id=restarted.launch_id,
        runtime_admission=restarted, live_static_enrollment=restarted.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.get(path, params=archive_params).status_code == 401
        assert client.get(path, params={**archive_params, "site_id": "9"}, headers=headers).status_code == 409
        old_detail = client.get(path, params=archive_params, headers=headers).json()
        new_detail = client.get(new_path, params=archive_params, headers=headers).json()
        assert old_detail["launch_id"] == new_detail["launch_id"] == restarted.launch_id
        assert old_detail["replacements"] == {"predecessor_id": None, "successor_id": new_id}
        assert new_detail["replacements"] == {"predecessor_id": admitted.device, "successor_id": None}
        assert old_detail["addresses"]["items"][0]["address_id"] == original_address_id
        assert new_detail["addresses"]["items"][0]["address_id"] == new_address["address_id"]


def test_backup_only_replacement_preserves_original_history_and_resolves_new_target(admitted, monkeypatch):
    from netconsole.repositories.v2_persistent_collection_tasks import (
        admit_collection_task, finish_collection_task, read_collection_history_task,
    )
    from netconsole.repositories.v2_persistent_management_address import change_management_address

    owner = admitted.owner
    address, previous_ip = "192.0.2.22", "192.0.2.23"
    values = {"name": "Backup-only switch", "kind": "switch", "org_id": admitted.line,
              "primary_address": None, "backup_address": address}
    with owner.metadata_writer().open(runtime=owner) as session:
        device = session.mutate(lambda site: site.save_device(**(values | {"backup_address": previous_ip})))
    with owner.hold_site() as (site, _, _), closing(site._open("static")) as db:
        closed_address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (device,)).fetchone()
    with owner.metadata_writer().open(runtime=owner) as session:
        old_address = session.mutate(lambda site, **options: change_management_address(
            site, device, role="BACKUP", expected_address_id=closed_address, expected_address=previous_ip,
            replacement_address=address, **options,
        ), management_address_periods=True)

    monkeypatch.setattr(local_source, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    owner.register_local_source(admitted.device, 1)
    target = owner.allocate_target(device, old_address, "SWITCH_LLDP")
    with owner.hold_site() as (site, _, _):
        history = admit_collection_task(
            site, operation="SWITCH_LLDP", session_id=None, source_id=target.source_id,
            generation_id=target.generation_id, device_id=device, address_id=old_address,
            role="BACKUP", admitted_at_ns=10,
        )
        finish_collection_task(site, history, outcome="CANCELLED")

    headers = {"x-netconsole-session": "a" * 32}
    path = f"/api/v2/integer/catalog/devices/{device}"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    payload = values | {"org_id": str(admitted.line), "expected_primary_address_id": None,
                        "expected_backup_address_id": old_address}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        assert client.delete(path, params={"site_id": "8"}, headers=headers).status_code == 200
        for invalid_id in (1, closed_address):
            invalid = payload | {"expected_backup_address_id": invalid_id}
            assert client.post(path + "/replace", params=scope, headers=headers, json=invalid).status_code == 409
        assert client.post(path + "/replace", params=scope | {"site_id": "9"}, headers=headers, json=payload).status_code == 409
        baseline = admitted.site._export_complete_static_snapshot()
        receipt = owner.static_receipt
        before = {file: file.read_bytes() for file in (
            *admitted.site.directory.glob("*.sqlite3"), admitted.marker, admitted.receipt_path,
        )}
        assert len(before) == 6
        for setting, limit in (
            ("_STATIC_EXPORT_BYTES", len(baseline)),
            ("_STATIC_EXPORT_LIMIT", sum(map(len, json.loads(baseline)["records"].values()))),
        ):
            with monkeypatch.context() as limits:
                limits.setattr(foundation, setting, limit)
                refused = client.post(path + "/replace", params=scope, headers=headers, json=payload)
                assert refused.status_code == 409, refused.text
                assert [file.name for file, data in before.items() if file.read_bytes() != data] == [], refused.text
                assert refused.json()["detail"] == {
                    "code": "STATIC_SNAPSHOT_CAPACITY_EXCEEDED",
                    "message": "基础资料超过快照容量上限，变更未写入",
                }, refused.text
                assert refused.headers["cache-control"] == "no-store"
                assert owner.static_receipt == admitted.admission().static_receipt == receipt
                assert admitted.site._export_complete_static_snapshot() == baseline

        changed = client.post(path + "/replace", params=scope, headers=headers, json=payload)
        assert changed.status_code == 200, changed.text
        successor = int(changed.json()["device_id"])
        assert successor != device
    assert all(file.read_bytes() == data for file, data in before.items() if file.name in {
        "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3",
    })

    cold = admitted.admission()
    scope["requested_launch_id"] = cold.launch_id
    detail_scope = {"site_id": "8", "inventory": "true", "include_replacements": "true"}
    with catalog.open_v2_persistent_catalog(
        cold.enrollment, session_token="a" * 32, launch_id=cold.launch_id,
        runtime_admission=cold, live_static_enrollment=cold.live_static_enrollment,
    ) as app, TestClient(app) as client:
        prior = client.get(path, params=detail_scope, headers=headers).json()
        new_path = f"/api/v2/integer/catalog/devices/{successor}"
        current = client.get(new_path, params=detail_scope, headers=headers).json()
        assert prior["device"]["retired"] and not current["device"]["retired"]
        assert int(prior["replacements"]["successor_id"]) == successor
        assert int(current["replacements"]["predecessor_id"]) == device
        prior_endpoint, = prior["addresses"]["items"]
        endpoint, = current["addresses"]["items"]
        assert (int(prior_endpoint["address_id"]), prior_endpoint["role"], prior_endpoint["address"]) == (old_address, "BACKUP", address)
        new_address = int(endpoint["address_id"])
        assert new_address != old_address
        assert (endpoint["role"], endpoint["address"]) == ("BACKUP", address)
        address_history = client.get(path + "/management-address-history", params=scope, headers=headers)
        assert address_history.status_code == 200, address_history.text
        former_endpoint, = address_history.json()["items"]
        assert (int(former_endpoint["address_id"]), former_endpoint["role"], former_endpoint["address"]) == (
            closed_address, "BACKUP", previous_ip,
        )
        successor_history = client.get(new_path + "/management-address-history", params=scope, headers=headers)
        assert successor_history.status_code == 200 and successor_history.json()["items"] == [], successor_history.text
        target_path = "/api/v2/integer/quick-ping/target"
        selection = {"site_id": "8", "launch_id": cold.launch_id, "device_id": str(successor), "address_id": str(new_address)}
        assert client.get(target_path, params=selection | {"address_id": str(old_address)}, headers=headers).status_code == 403
        assert client.get(target_path, params=selection | {"device_id": str(device), "address_id": str(old_address)},
                          headers=headers).status_code == 403
        assert client.get(target_path, params=selection | {"site_id": "9"}, headers=headers).status_code == 409
        result = client.get(target_path, params=selection, headers=headers)
        assert result.status_code == 200, result.text
        assert (result.json()["role"], result.json()["address"]) == ("BACKUP", address)
        history_path = "/api/v2/integer/tasks/history"
        query = scope | {"operation": "SWITCH_LLDP", "device_id": str(device), "address_id": str(old_address), "role": "BACKUP"}
        result = client.get(history_path, params=query, headers=headers)
        assert result.status_code == 200, result.text
        item, = result.json()["items"]
        assert (int(item["device_id"]), int(item["address_id"]), int(item["task_id"]), item["outcome"]) == (
            device, old_address, history.task_id, "CANCELLED",
        )
        assert client.get(history_path, params=query | {"device_id": str(successor), "address_id": str(new_address)},
                          headers=headers).json()["items"] == []

    with cold.hold_site() as (site, _, _):
        item = read_collection_history_task(site, history.task_id)
        assert (item.device_id, item.address_id, item.role, item.outcome) == (device, old_address, "BACKUP", "CANCELLED")
    target = cold.allocate_target(successor, new_address, "SWITCH_LLDP")
    assert (target.device_id, target.address_id, target.role, target.address) == (successor, new_address, "BACKUP", address)


def test_device_replacement_survives_concurrent_retry_and_static_restore(admitted):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Event

    from netconsole.application.rail_transit.v2_static_catalog_upgrade import apply_static_upgrade, create_static_upgrade
    from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
    from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
    from netconsole.repositories.v2_persistent_collector_source import _validate
    from netconsole.repositories.v2_persistent_device_replacement import register_device_replacement
    from netconsole.repositories.v2_static_catalog_export import export_static_catalog

    site = admitted.site
    assert site.retire_managed_device(admitted.device)
    base = writer._static_snapshot(site)
    with closing(site._open("static")) as db:
        address_id, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (admitted.device,)).fetchone()
    start = Barrier(2)

    def attempt():
        start.wait(timeout=10)
        try:
            return register_device_replacement(
                site, admitted.device, expected_primary_address_id=address_id,
                name="before", kind="switch", org_id=admitted.line,
                primary_address="192.0.2.1", backup_address=None,
            )
        except foundation.DeviceEditConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(attempt) for _ in range(2)]
        results = [task.result(timeout=10) for task in attempts]
    replacement, = [identity for identity in results if identity is not None]
    live = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
    target = export_static_catalog(live, site_id=8)
    assert target == writer._static_snapshot(site)
    assert json.loads(target)["schema"] == 12
    assert preflight_static_snapshot(target, expected_site_id=8).records["device_replacements"] == (
        {"old_device_id": admitted.device, "new_device_id": replacement},
    )

    peer_root = admitted.root.parent / "replacement-upgrade"
    peer_root.mkdir()
    peer = foundation.initialize_integer_site_from_snapshot(peer_root, 8, base)
    package = create_static_upgrade(base, target, site_id=8)
    assert apply_static_upgrade(peer, package, expected_base=sha256(base).hexdigest())["device_replacements"] == 1
    assert writer._static_snapshot(peer) == target

    restore_root = admitted.root.parent / "replacement-restore"
    restore_root.mkdir()
    restored = foundation.initialize_integer_site_from_snapshot(restore_root, 8, target)
    assert writer._static_snapshot(restored) == target

    port_id = site.register_port(replacement, "GigabitEthernet1/0/1")
    upgraded = writer._static_snapshot(site)
    package = create_static_upgrade(target, upgraded, site_id=8)
    assert json.loads(package)["schema"] == 12
    assert apply_static_upgrade(restored, package, expected_base=sha256(target).hexdigest()) == {"ports": 1}
    assert writer._static_snapshot(restored) == upgraded
    omitted = json.loads(upgraded)
    omitted["records"]["device_replacements"].clear()
    with pytest.raises(ValueError, match="cannot omit an existing resource"):
        create_static_upgrade(target, json.dumps(omitted, ensure_ascii=False, sort_keys=True,
                                                 separators=(",", ":")).encode(), site_id=8)
    with closing(restored._open("static")) as db:
        assert db.execute("SELECT device_id FROM ports WHERE port_id=?", (port_id,)).fetchone() == (replacement,)
        _validate(db, site.site_id, "static")
    with pytest.raises(foundation.DeviceEditConflict, match="already has a registered replacement"):
        register_device_replacement(
            restored, admitted.device, expected_primary_address_id=address_id,
            name="before", kind="switch", org_id=admitted.line,
            primary_address="192.0.2.1", backup_address=None,
        )


@pytest.mark.parametrize("failure",["receipt","successor"])
def test_enrolled_metadata_refuses_additive_and_uncertain_publication(admitted,monkeypatch,failure):
    owner=admitted.owner
    original_profile=primary_anchor._protected_profile
    @contextmanager
    def missing_roster_profile(path):
        if path==admitted.control.parent:
            yield SimpleNamespace(canonical_root=path,volume_id=owner.static_receipt.root_volume_id,
                file_id="7"*32,api=admitted.Native(),acl=admitted.Acl())
        else:
            with original_profile(path) as held:
                yield held
    monkeypatch.setattr(primary_anchor,"_protected_profile",missing_roster_profile)
    headers={"x-netconsole-session":"a"*32}
    base=f"/api/v2/integer/catalog/devices/{admitted.device}"
    payload={"name":"must preserve","kind":"switch","org_id":admitted.line}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        extra=admitted.root/"9";extra.mkdir()
        assert not client.get("/api/v2/integer/ready",headers=headers).json()["metadata_edit_enabled"]
        assert client.put(base,params={"site_id":"8"},headers=headers,json=payload).status_code==409
        assert admitted.site.device(admitted.device)[1]=="before"
        extra.rmdir()
        def fail(path,data):
            if path==admitted.receipt_path: raise OSError("simulated receipt publication failure")
            path.write_bytes(data)
        if failure=="receipt":
            monkeypatch.setattr(writer,"_write_marker_handle",fail)
        else:
            monkeypatch.setattr(runtime.ProductRuntimeAdmission,"accept_static_successor",
                                lambda *_: (_ for _ in ()).throw(PermissionError("successor readback unconfirmed")))
        assert client.put(base,params={"site_id":"8"},headers=headers,json=payload).status_code==409
        assert json.loads(admitted.marker.read_bytes())["state"]=="INCOMPLETE"
        assert not client.get("/api/v2/integer/ready",headers=headers).json()["metadata_edit_enabled"]
        assert admitted.site.device(admitted.device)[1]=="must preserve"
    with pytest.raises((ValueError,PermissionError)):
        admitted.admission()


def test_exact_organization_rename_uses_enrolled_native_guard_and_successor(admitted):
    owner = admitted.owner
    previous = owner.static_receipt
    with owner.hold_site():
        with pytest.raises(PermissionError, match="sharing"):
            with owner.metadata_writer().open(runtime=owner):
                pytest.fail("writer overlapped the native collector guard")
    assert owner.static_receipt == previous
    headers={"x-netconsole-session":"a"*32}
    path=f"/api/v2/integer/catalog/organizations/{admitted.line}/rename"
    params={"site_id":"8"}
    payload={"name":"Renamed line","expected_name":"line","expected_kind":"line","expected_parent_id":None}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["organization_rename_enabled"]
        assert client.put(path,params=params,json=payload).status_code==401
        assert client.put(path,params={"site_id":"9"},headers=headers,json=payload).status_code==409
        result=client.put(path,params=params,headers=headers,json=payload)
        assert result.status_code==200,result.text
        assert result.json()["org_id"]==admitted.line
        assert client.put(path,params=params,headers=headers,json=payload).status_code==400
    assert owner.static_receipt != previous
    assert not (admitted.control/"product-catalog-write-approval.json").exists()
    restarted = admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            assert db.execute("SELECT org_id,name,kind,parent_org_id FROM organizations").fetchall() == [
                (admitted.line,"Renamed line","line",None)]
            assert db.execute("SELECT device_id,org_id FROM devices").fetchall()==[(admitted.device,admitted.line)]
            assert db.execute("SELECT line_org_id FROM site_profile").fetchall()==[(admitted.line,)]


def test_device_engineering_batch_uses_metadata_edit_gate_and_per_item_cas(admitted):
    owner=admitted.owner
    headers={"x-netconsole-session":"a"*32}
    base="/api/v2/integer/catalog/device-engineering-attributes/batch"
    params={"site_id":"8","requested_launch_id":owner.launch_id}
    payload={"items":[{"device_id":str(admitted.device),"expected_updated_at_ns":None,
                         "fields":{"project_phase":"phase_2","work_scope_status":"excluded",
                                   "work_scope_reason":"现场联调"}}]}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["metadata_edit_enabled"]
        assert client.post(base,params=params,json=payload).status_code==401
        saved=client.post(base,params=params,headers=headers,json=payload)
        assert saved.status_code==200,saved.text
        item=saved.json()["items"][0]
        assert item["status"]=="SAVED"
        assert item["engineering_attributes"]["project_phase"]=="phase_2"
        assert item["engineering_attributes"]["work_scope_status"]=="excluded"
        assert item["engineering_attributes"]["work_scope_reason"]=="现场联调"
        assert type(item["engineering_attributes"]["updated_at_ns"]) is str
        stale=client.post(base,params=params,headers=headers,json=payload).json()["items"][0]
        assert stale=={"device_id":admitted.device,"status":"CONFLICT"}
        inventory=client.get("/api/v2/integer/catalog/devices",params={"site_id":"8","inventory":"true"},headers=headers).json()
        projected=next(row for row in inventory["items"] if str(row["device_id"])==str(admitted.device))
        assert projected["engineering_attributes"]==item["engineering_attributes"]
        clear=client.post(base,params=params,headers=headers,json={"items":[{"device_id":str(admitted.device),
            "expected_updated_at_ns":item["engineering_attributes"]["updated_at_ns"],"fields":{"work_scope_reason":None}}]})
        assert clear.status_code==200
        assert clear.json()["items"][0]["engineering_attributes"]["work_scope_reason"] is None


def test_primary_metadata_successor_chain_preserves_additive_original_anchor(admitted, monkeypatch):
    """Primary actual mutation + independently anchored secondary data; no rebase writes."""
    from contextlib import closing

    owner = admitted.owner
    old = owner.static_receipt
    # Build an independently initialized secondary in staging; its original
    # anchor is the current primary receipt. Existing writer still blocks
    # numeric dependent sites until this proof chain is wired at parent.
    staging = admitted.root.parent / "secondary-staging"
    staging.mkdir()
    second = foundation.initialize_integer_site(staging,9)
    second_device = second.register_device("second")
    (second.directory / collector._GUARD).touch()
    secondary_raw = json.dumps({
        "kind":"netconsole-v2-site-ready","schema":1,"profile":"integer-v2","state":"READY",
        "site_id":9,"site_schema":3,"root_volume_id":old.root_volume_id,"root_file_id":old.root_file_id,
        "static_snapshot_sha256":"9"*64,"primary_ready_marker_sha256":old.ready_marker_sha256,
    },sort_keys=True,separators=(",",":")).encode()
    (second.directory / repo_catalog._ADDITIVE_MARKER).write_bytes(secondary_raw)
    secondary = controls.ApprovedCatalogReceipt(
        old.root,old.root_volume_id,old.root_file_id,9,old.site_schema,"9"*64,sha256(secondary_raw).hexdigest(),
        old.site_id,old.ready_marker_sha256,
    )
    headers={"x-netconsole-session":"a"*32}
    path=f"/api/v2/integer/catalog/devices/{admitted.device}"
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
            runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        for name in ("second primary revision","third primary revision"):
            result=client.put(path,params={"site_id":"8"},headers=headers,json={
                "name":name,"kind":"switch","org_id":admitted.line,
            })
            assert result.status_code==200,result.text
    current=owner.static_receipt
    assert current.ready_marker_sha256 != old.ready_marker_sha256
    assert len(list(admitted.control.glob("primary-static-successor-*.json")))==2
    before={p.relative_to(second.directory):p.read_bytes() for p in second.directory.rglob("*") if p.is_file()}
    destination=admitted.root/"9"
    second.directory.rename(destination)
    # Verify through the actual protected chain; plain old digest still fails.
    with pytest.raises(ValueError,match="pin mismatch"):
        with repo_catalog.open_pinned_catalog_scope(primary_anchor.enrollment_for_receipt(secondary)):
            pass
    proof=primary_anchor.verify_primary_anchor_successor(admitted.selection,current,secondary)
    assert proof.original_marker_sha256==old.ready_marker_sha256
    assert proof.current_marker_sha256==current.ready_marker_sha256
    enrollment=primary_anchor.enrollment_for_receipt(secondary,verified_primary_anchor=proof)
    with repo_catalog.open_pinned_catalog_scope(enrollment) as site:
        # sqlite3.Connection's context manager leaves the file open on Windows.
        # Release this test-owned handle before simulating a directory replacement.
        with closing(site._open("static")) as db:
            assert db.execute("SELECT device_id,name FROM devices").fetchall()==[(second_device,"second")]
    assert not any(admitted.locks.values())
    assert {p.relative_to(destination):p.read_bytes() for p in destination.rglob("*") if p.is_file()}==before
    edge=admitted.control/f"primary-static-successor-{old.ready_marker_sha256}.json"
    original=edge.read_bytes()
    edge.write_bytes(b"{}")
    with pytest.raises((ValueError,PermissionError)):
        primary_anchor.verify_primary_anchor_successor(admitted.selection,current,secondary)
    edge.write_bytes(original)
    wrong=replace(secondary,root_file_id="f"*32)
    with pytest.raises(PermissionError):
        primary_anchor.verify_primary_anchor_successor(admitted.selection,current,wrong)

    # Protected roster is a distinct authority. This fixture emulates only
    # native receipt/roster IO while using actual selected marker and files.
    operator=admitted.control.parent
    sibling_control=operator/"secondary-control"
    sibling_control.mkdir()
    location=controls.TrustedCatalogReceiptLocation(sibling_control,old.root_volume_id,"6"*32)
    roster_file=operator/"catalog-site-roster.json"
    roster_file.write_text(json.dumps({"sites":[9]}),encoding="utf-8")
    sibling_receipt=sibling_control/"catalog-enrollment.json"
    sibling_receipt.write_text(json.dumps({"site":9,"anchor":secondary.ready_marker_sha256}),encoding="utf-8")
    @contextmanager
    def profile(path):
        native_ids={operator:"7"*32,admitted.control:admitted.selection.location.file_id,sibling_control:location.file_id}
        assert path in native_ids
        yield SimpleNamespace(canonical_root=path,volume_id=old.root_volume_id,file_id=native_ids[path],
                              api=admitted.Native(),acl=admitted.Acl())
    monkeypatch.setattr(primary_anchor,"_protected_profile",profile)
    monkeypatch.setattr(controls,"read_fixed_catalog_roster",lambda *_:{})
    with pytest.raises(PermissionError,match="roster"):
        primary_anchor.validate_primary_dependents(admitted.selection,current)
    monkeypatch.setattr(controls,"read_fixed_catalog_roster",lambda *_:{9:location})
    read_receipt=primary_anchor.read_approved_catalog_receipt
    def roster_receipt(candidate,**kwargs):
        if candidate==location:
            assert kwargs=={"expected_site_id":9,"expected_site_schema":3,"additive":True}
            return secondary
        return read_receipt(candidate,**kwargs)
    monkeypatch.setattr(primary_anchor,"read_approved_catalog_receipt",roster_receipt)
    assert primary_anchor.validate_primary_dependents(admitted.selection,current)==frozenset({9})
    # The primary writer can acquire its exclusive marker while additive
    # markers and protected receipt/roster remain read-pinned. Emulated
    # native sharing rejects a competing writer to those exact identities.
    from contextlib import ExitStack
    with primary_anchor.hold_primary_dependents(admitted.selection,current) as held_ids:
        assert held_ids==frozenset({9})
        with ExitStack() as held:
            admitted.Native().open_checked(admitted.marker,held,directory=False,read_control=True,raw_writer=True)
            for blocked in (roster_file,sibling_receipt,destination/repo_catalog._ADDITIVE_MARKER,destination/"ready"):
                with pytest.raises(PermissionError,match="sharing"):
                    admitted.Native().open_checked(blocked,held,directory=False,read_control=True,raw_writer=True)
        assert admitted.locks[destination]
    # POSIX can rename despite the emulated Windows pin; independent return
    # recheck must still reject a same-numeric-ID replacement.
    import shutil
    detached=admitted.root/"secondary-old"
    with pytest.raises(PermissionError,match="identity changed"):
        with primary_anchor.hold_primary_dependents(admitted.selection,current):
            destination.rename(detached)
            shutil.copytree(detached,destination)
    assert not any(admitted.locks.values())
    shutil.rmtree(destination)
    detached.rename(destination)
    destination.rename(detached)
    with pytest.raises(PermissionError,match="roster"):
        primary_anchor.validate_primary_dependents(admitted.selection,current)
    detached.rename(destination)
    unknown=admitted.root/"10";unknown.mkdir()
    with pytest.raises(PermissionError,match="roster"):
        primary_anchor.validate_primary_dependents(admitted.selection,current)
    unknown.rmdir()
    stage=admitted.root/".10.netconsole-v2-persistent-interrupted";stage.mkdir()
    with pytest.raises(PermissionError,match="unfinished"):
        primary_anchor.validate_primary_dependents(admitted.selection,current)
    stage.rmdir()
    assert {p.relative_to(destination):p.read_bytes() for p in destination.rglob("*") if p.is_file()}==before


def test_exact_organization_rename_uses_enrolled_native_guard_and_successor(admitted):
    owner = admitted.owner
    previous = owner.static_receipt
    with owner.hold_site():
        with pytest.raises(PermissionError, match="sharing"):
            with owner.metadata_writer().open(runtime=owner):
                pytest.fail("writer overlapped the native collector guard")
    assert owner.static_receipt == previous
    with owner.metadata_writer().open(runtime=owner) as writer_session:
        assert writer_session.mutate(lambda site: site.rename_organization(
            admitted.line, "Renamed line", expected_name="line", expected_kind="line", expected_parent_id=None,
        )) == admitted.line
    assert owner.static_receipt != previous
    assert not (admitted.control/"product-catalog-write-approval.json").exists()
    restarted = admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            assert db.execute("SELECT org_id,name,kind,parent_org_id FROM organizations").fetchall() == [
                (admitted.line,"Renamed line","line",None)]
            assert db.execute("SELECT device_id,org_id FROM devices").fetchall()==[(admitted.device,admitted.line)]
            assert db.execute("SELECT line_org_id FROM site_profile").fetchall()==[(admitted.line,)]


def _registered_secondary(admitted, monkeypatch):
    """Provision a real isolated additive site and protected roster witness."""
    old = admitted.owner.static_receipt
    second = foundation.initialize_integer_site(admitted.root, 9)
    line = second.register_organization("second line", "line")
    second.register_site_profile("second site", line)
    second.set_syslog_settings()
    second.register_device("second device")
    (second.directory / collector._GUARD).touch()
    digest = sha256(writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,9))).hexdigest()
    secondary_raw = json.dumps({
        "kind":"netconsole-v2-site-ready","schema":1,"profile":"integer-v2","state":"READY",
        "site_id":9,"site_schema":3,"root_volume_id":old.root_volume_id,"root_file_id":old.root_file_id,
        "static_snapshot_sha256":digest,"primary_ready_marker_sha256":old.ready_marker_sha256,
    },sort_keys=True,separators=(",",":")).encode()
    secondary_marker = second.directory / repo_catalog._ADDITIVE_MARKER
    secondary_marker.write_bytes(secondary_raw)
    secondary = controls.ApprovedCatalogReceipt(
        old.root,old.root_volume_id,old.root_file_id,9,old.site_schema,digest,sha256(secondary_raw).hexdigest(),
        old.site_id,old.ready_marker_sha256,
    )
    operator = admitted.control.parent
    secondary_control = operator/"catalog-control-9"
    secondary_control.mkdir()
    (secondary_control/"catalog-enrollment.json").write_bytes(json.dumps({
        "kind":"netconsole-v2-catalog-enrollment","schema":2,"site_id":9,"state":"READY","root":str(old.root),
        "site_schema":old.site_schema,"root_volume_id":old.root_volume_id,"root_file_id":old.root_file_id,
        "static_snapshot_sha256":digest,"ready_marker_sha256":secondary.ready_marker_sha256,
        "primary_site_id":8,"primary_ready_marker_sha256":old.ready_marker_sha256,
    },sort_keys=True,separators=(",",":")).encode())
    location = controls.TrustedCatalogReceiptLocation(secondary_control,old.root_volume_id,"6"*32)
    roster = operator/"catalog-site-roster.json"
    roster.write_bytes(json.dumps({
        "kind":"netconsole-v2-catalog-site-roster","schema":1,"primary_site_id":8,
        "sites":[{"site_id":9,"volume_id":old.root_volume_id,"file_id":"6"*32}],
    },sort_keys=True,separators=(",",":")).encode())
    original_profile = primary_anchor._protected_profile
    @contextmanager
    def profile(path):
        if path==admitted.control:
            with original_profile(path) as held:
                yield held
        else:
            assert path in (operator,secondary_control)
            with original_profile(admitted.control) as native:
                yield SimpleNamespace(canonical_root=path,volume_id=old.root_volume_id,
                    file_id="7"*32 if path==operator else "6"*32,api=native.api,acl=native.acl)
    monkeypatch.setattr(primary_anchor,"_protected_profile",profile)
    monkeypatch.setattr(controls,"_protected_profile",profile)
    # The production parser requires the fixed operator directory name,
    # whereas this synthetic fixture's parent is a pytest scratch path.
    monkeypatch.setattr(controls,"read_fixed_catalog_roster",lambda *_:{9:location})
    before = {p.relative_to(second.directory):p.read_bytes() for p in second.directory.rglob("*") if p.is_file()}
    return secondary, secondary_marker, roster, before


def test_registered_secondary_survives_primary_a_b_a_and_noop_generations(admitted, monkeypatch):
    owner = admitted.owner
    initial = owner.static_receipt
    secondary, secondary_marker, roster, before = _registered_secondary(admitted,monkeypatch)
    revisions=[initial.ready_marker_sha256]
    for name, generation in (("B",1),("before",2),("before",2),("C",3)):
        with owner.metadata_writer().open(runtime=owner) as session:
            # Native dependent holds remain through primary mutation and proof.
            assert "read" in admitted.locks[secondary_marker]
            assert "read" in admitted.locks[roster]
            assert session.mutate(lambda site:site.save_device(name,kind="switch",org_id=admitted.line,
                                device_id=admitted.device))==admitted.device
        current=owner.static_receipt
        assert json.loads(admitted.marker.read_bytes())["catalog_generation"]==generation
        assert current.static_snapshot_sha256 == initial.static_snapshot_sha256 if name=="before" else current.static_snapshot_sha256 != initial.static_snapshot_sha256
        if len(revisions)==generation+1:
            assert current.ready_marker_sha256==revisions[-1]
        else:
            assert current.ready_marker_sha256 not in revisions
            revisions.append(current.ready_marker_sha256)
        proof=primary_anchor.verify_primary_anchor_successor(admitted.selection,current,secondary)
        assert proof.original_marker_sha256==initial.ready_marker_sha256
        with repo_catalog.open_pinned_catalog_scope(primary_anchor.enrollment_for_receipt(secondary,verified_primary_anchor=proof)) as site:
            with site._open("static") as db:
                assert db.execute("SELECT name FROM devices").fetchall()==[("second device",)]
        assert {p.relative_to(secondary_marker.parent):p.read_bytes() for p in secondary_marker.parent.rglob("*") if p.is_file()}==before
    assert len(revisions)==4
    assert len(list(admitted.control.glob("primary-static-successor-*.json")))==3
    assert admitted.admission().static_receipt==owner.static_receipt


def test_primary_writer_rechecks_unregistered_namespace_before_and_after_mutation(admitted,monkeypatch):
    owner=admitted.owner
    _registered_secondary(admitted,monkeypatch)
    unknown=admitted.root/"10"
    with owner.metadata_writer().open(runtime=owner) as session:
        unknown.mkdir()
        with pytest.raises(PermissionError,match="namespace"):
            session.mutate(lambda site:pytest.fail("unknown site should block before DB commit"))
        unknown.rmdir()
    original=owner.static_receipt
    with pytest.raises(writer.PersistentCatalogWriteBlocked,match="uncertain"):
        with owner.metadata_writer().open(runtime=owner) as session:
            def changed_namespace(site):
                result=site.save_device("committed but blocked",kind="switch",org_id=admitted.line,device_id=admitted.device)
                unknown.mkdir()
                return result
            session.mutate(changed_namespace)
    assert json.loads(admitted.marker.read_bytes())["state"]=="INCOMPLETE"
    assert owner.static_receipt==original
    assert admitted.site.device(admitted.device)[1]=="committed but blocked"


def test_primary_writer_uncertain_dependent_postcheck_blocks_exact_successor(admitted,monkeypatch):
    owner=admitted.owner
    secondary, marker, roster, before=_registered_secondary(admitted,monkeypatch)
    real_accept=runtime.ProductRuntimeAdmission.accept_static_successor
    def changed_after_successor(self,previous,successor):
        real_accept(self,previous,successor)
        # Emulate an external actor bypassing the native readonly pin. The
        # real native pin disallows an ordinary competing write; readback
        # still detects unexpected modification and stops the primary.
        roster.write_bytes(b"{}")
    monkeypatch.setattr(runtime.ProductRuntimeAdmission,"accept_static_successor",changed_after_successor)
    with pytest.raises(writer.PersistentCatalogWriteBlocked,match="dependent postcheck"):
        with owner.metadata_writer().open(runtime=owner) as session:
            session.mutate(lambda site:site.save_device("committed before drift",kind="switch",org_id=admitted.line,device_id=admitted.device))
    assert json.loads(admitted.marker.read_bytes())["state"]=="INCOMPLETE"
    assert admitted.site.device(admitted.device)[1]=="committed before drift"
    assert {p.relative_to(marker.parent):p.read_bytes() for p in marker.parent.rglob("*") if p.is_file()}==before
    with pytest.raises((ValueError,PermissionError)):
        admitted.admission()



@pytest.mark.parametrize("failure", [
    "static-locked", "publish-failed", "intent-replaced", "address-changed", "old-rollback", "old-publish",
])
def test_local_source_registration_recovers_only_exact_pending_intent(admitted, monkeypatch, failure):
    import sqlite3

    owner = admitted.owner
    static = admitted.site.directory / "static.sqlite3"
    profile = admitted.control / local_source.profile_filename(admitted.site.site_id)
    with closing(admitted.site._open("static")) as db:
        address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (admitted.device,)).fetchone()
    before = {path: path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3")}
    begin = runtime.begin_profile
    readers = []
    payload = {"device_id": str(admitted.device), "address_id": str(address)}
    url = "/api/v2/integer/runtime/local-source"
    headers = {"x-netconsole-session": "a" * 32}

    def open_catalog(admission):
        return catalog.open_v2_persistent_catalog(
            admission.enrollment, session_token="a" * 32, launch_id=admission.launch_id,
            runtime_admission=admission, live_static_enrollment=admission.live_static_enrollment,
        )

    def register(client, admission, chosen=payload):
        return client.post(url, params={"site_id": "8", "launch_id": admission.launch_id}, headers=headers, json=chosen)

    def publish_intent_and_hold_reader(*args):
        file_id = begin(*args)
        reader = sqlite3.connect(static, check_same_thread=False)
        readers.append(reader)
        reader.execute("BEGIN")
        assert reader.execute("SELECT count(*) FROM sources").fetchone() == (0,)
        return file_id

    def interrupt_publication(*_args):
        raise PermissionError("synthetic protected intent publication interrupted")

    database_committed = failure in {"publish-failed", "old-publish"}

    monkeypatch.setattr(local_source, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    with monkeypatch.context() as patch, open_catalog(owner) as app, TestClient(app) as client:
        if database_committed:
            patch.setattr(runtime, "finish_profile", interrupt_publication)
        else:
            patch.setattr(runtime, "begin_profile", publish_intent_and_hold_reader)
        try:
            failed = register(client, owner)
            assert failed.status_code == 409, failed.text
        finally:
            for reader in readers:
                reader.close()
    pending = json.loads(profile.read_bytes())
    assert pending["state"] == "PENDING"
    assert pending["expected_endpoint"] == {"role": "PRIMARY", "address": "192.0.2.1"}
    if database_committed:
        assert static.read_bytes() != before[static]
    else:
        assert len(readers) == 1
        assert {path: path.read_bytes() for path in before} == before

    if failure in {"old-rollback", "old-publish"}:
        pending.pop("expected_endpoint")
        profile.write_bytes(json.dumps(pending, sort_keys=True, separators=(",", ":")).encode())
    if failure == "address-changed":
        with owner.metadata_writer().open(runtime=owner) as session:
            session.mutate(lambda site: site.save_device(
                "before", kind="switch", org_id=admitted.line, device_id=admitted.device,
                primary_address="192.0.2.2", backup_address=None,
            ))
    unchanged_static = static.read_bytes()
    restarted = runtime.ProductRuntimeAdmission(owner._selection, owner.static_receipt, "b" * 32)
    with open_catalog(restarted) as app, TestClient(app) as client:
        if failure in {"address-changed", "old-rollback"}:
            assert restarted.local_source_state() == "BLOCKED"
            assert register(client, restarted).status_code == 409
            assert static.read_bytes() == unchanged_static
            assert json.loads(profile.read_bytes()) == pending
            return
        assert restarted.local_source_state() == "SETUP_REQUIRED"
        assert register(client, restarted, chosen=payload | {"address_id": "999"}).status_code == 409
        if failure == "intent-replaced":
            replacement = profile.with_suffix(".replacement")
            replacement.write_bytes(profile.read_bytes())
            replacement.replace(profile)
            assert register(client, restarted).status_code == 409
            assert restarted.local_source_state() == "BLOCKED"
            assert static.read_bytes() == before[static]
            assert json.loads(profile.read_bytes()) == pending
            return
        retried = register(client, restarted)
        assert retried.status_code == 200, retried.text
    committed = json.loads(profile.read_bytes())
    assert committed.pop("state") == "COMMITTED"
    assert committed == {key: value for key, value in pending.items() if key not in {"state", "expected_endpoint"}}
    assert restarted.local_source_state() == "READY"
    target = restarted.resolve_target(admitted.device, address)
    assert (target.source_id, target.generation_id, target.local_device_id) == (
        pending["source_id"], pending["generation_id"], pending["local_device_id"],
    )
    assert all(path.read_bytes() == snapshot for path, snapshot in before.items() if path != static)

def test_ordinary_managed_device_creation_native_writer_receipt_and_registered_secondary(admitted,monkeypatch):
    owner=admitted.owner
    secondary, marker, roster, before=_registered_secondary(admitted,monkeypatch)
    previous=owner.static_receipt
    nonstatic = {p.name:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p.name!="static.sqlite3"}
    with owner.metadata_writer().open(runtime=owner) as session:
        new=session.mutate(lambda site:site.create_managed_device(
            "New switch",kind="switch",org_id=admitted.line,primary_address="192.0.2.1",backup_address=None))
    assert new>admitted.device and owner.static_receipt!=previous
    with owner.metadata_writer().open(runtime=owner) as session:
        with pytest.raises(ValueError,match="identity already exists"):
            session.mutate(lambda site:site.create_managed_device(
                "New switch",kind="switch",org_id=admitted.line,primary_address="192.0.2.1",backup_address="192.0.2.2"))
    assert {p.name:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p.name!="static.sqlite3"}==nonstatic
    assert {p.relative_to(marker.parent):p.read_bytes() for p in marker.parent.rglob("*") if p.is_file()}==before
    current=owner.static_receipt
    proof=primary_anchor.verify_primary_anchor_successor(admitted.selection,current,secondary)
    with repo_catalog.open_pinned_catalog_scope(primary_anchor.enrollment_for_receipt(secondary,verified_primary_anchor=proof)):
        pass
    restarted=admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            assert db.execute("SELECT name,kind,org_id FROM devices WHERE device_id=?",(new,)).fetchone()==(
                "New switch","switch",admitted.line)
            assert db.execute("SELECT address_id,role,address FROM management_addresses WHERE device_id=?",(new,)).fetchall()==[
                (2,"PRIMARY","192.0.2.1")]
            assert db.execute("SELECT count(*) FROM source_device_bindings WHERE device_id=?",(new,)).fetchone()==(0,)
    assert not (admitted.control/"product-catalog-write-approval.json").exists()


def test_enrolled_product_managed_device_creation_http_and_restart(admitted):
    owner=admitted.owner
    headers={"x-netconsole-session":"a"*32}
    base="/api/v2/integer/catalog/devices"
    params={"site_id":"8"}
    payload={"name":"new switch","kind":"switch","org_id":admitted.line,
             "primary_address":"192.0.2.22","backup_address":None}
    initial=owner.static_receipt
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["device_create_enabled"]
        assert client.post(base,params=params,json=payload).status_code==401
        assert client.post(base,params={"site_id":"9"},headers=headers,json=payload).status_code==409
        assert client.post(base,params=params,headers=headers,json={**payload,"primary_address":None}).status_code==400
        assert client.post(base,params=params,headers=headers,json={**payload,"device_id":99}).status_code==422
        assert owner.static_receipt==initial
        result=client.post(base,params=params,headers=headers,json=payload)
        assert result.status_code==200,result.text
        device_id=result.json()["device_id"]
        assert device_id>admitted.device
        assert owner.static_receipt!=initial
        path=f"{base}/{device_id}"
        readback=client.get(path,params=params,headers=headers)
        assert readback.status_code==200,readback.text
        assert client.post(base,params=params,headers=headers,json=payload).status_code==400
        assert client.delete(path,params={"site_id":"9"},headers=headers).status_code==409
    assert not (admitted.control/"product-catalog-write-approval.json").exists()
    restarted=admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            assert db.execute("SELECT device_id,name,org_id FROM devices ORDER BY device_id").fetchall()==[
                (admitted.device,"before",admitted.line),(device_id,"new switch",admitted.line)]
            assert db.execute("SELECT device_id,address FROM management_addresses ORDER BY address_id").fetchall()==[
                (admitted.device,"192.0.2.1"),(device_id,"192.0.2.22")]

def test_enrolled_retire_preserves_integer_references_and_history(admitted):
    owner=admitted.owner
    headers={"x-netconsole-session":"a"*32}
    base="/api/v2/integer/catalog/devices"
    path=f"{base}/{admitted.device}"
    params={"site_id":"8"}
    previous=owner.static_receipt
    from contextlib import closing
    with closing(admitted.site._open("history",writable=True)) as db, db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,?)",
                   (admitted.device,"kept"))
    (admitted.site.directory/"raw"/"preserved.bin").write_bytes(b"isolated historical raw")
    nonstatic={file: file.read_bytes() for file in admitted.site.directory.glob("*.sqlite3")
               if file.name!="static.sqlite3"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["device_retire_enabled"]
        assert client.delete(path,params=params).status_code==401
        assert client.delete(path,params={"site_id":"9"},headers=headers).status_code==409
        with owner.hold_site():
            assert client.delete(path,params=params,headers=headers).status_code==409
        assert owner.static_receipt==previous
        reply=client.delete(path,params=params,headers=headers)
        assert reply.status_code==200,reply.text
        assert reply.json()["retired"] is True
        assert client.delete(path,params=params,headers=headers).status_code==404
        assert client.get(path,params=params,headers=headers).status_code==200
    restarted=admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            assert db.execute("SELECT device_id,name,retired FROM devices").fetchall()==[(admitted.device,"before",1)]
        with site._open("static") as db:
            assert db.execute("SELECT address_id,device_id,address FROM management_addresses").fetchall()==[
                (1,admitted.device,"192.0.2.1")]
    assert owner.static_receipt!=previous
    assert all(path.read_bytes()==before for path,before in nonstatic.items())
    assert (admitted.site.directory/"raw"/"preserved.bin").read_bytes()==b"isolated historical raw"

@pytest.mark.parametrize("changed", ["name", "organization"])
@pytest.mark.parametrize("role", ["PRIMARY", "BACKUP"])
def test_address_enrollment_rejects_stale_metadata_without_overwriting_current_archive(admitted, changed, role):
    owner = admitted.owner
    primary = "192.0.2.3" if role == "PRIMARY" else "192.0.2.1"
    with owner.metadata_writer().open(runtime=owner) as session:
        device = admitted.device if role == "BACKUP" else session.mutate(lambda site: site.save_device(
            "before", kind="switch", org_id=admitted.line, primary_address=None, backup_address="192.0.2.2"))
        other = session.mutate(lambda site: site.register_organization("Other", "station", admitted.line))
        current_name = "Changed independently" if changed == "name" else "before"
        current_org = other if changed == "organization" else admitted.line
        session.mutate(lambda site: site.save_device(
            current_name, kind="switch", org_id=current_org, device_id=device))
    payload = {"name":"before", "kind":"switch", "org_id":admitted.line,
               "primary_address":primary, "backup_address":"192.0.2.2",
               "expected_name":"before", "expected_kind":"switch", "expected_org_id":str(admitted.line),
               "expected_primary_address":"192.0.2.1" if role == "BACKUP" else None,
               "expected_backup_address":"192.0.2.2" if role == "PRIMARY" else None}
    with owner.hold_site() as (site, _, __), site._open("static") as db:
        original_addresses = db.execute("SELECT address_id,role,address FROM management_addresses WHERE device_id=? ORDER BY address_id", (device,)).fetchall()
    before = {path:path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3")}
    receipt = owner.static_receipt
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a"*32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        path = f"/api/v2/integer/catalog/devices/{device}"
        response = client.put(path, params={"site_id":"8"}, headers={"x-netconsole-session":"a"*32}, json=payload)
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "device metadata changed; refresh before editing"
        assert owner.static_receipt == receipt
        assert all(path.read_bytes() == raw for path, raw in before.items())
        # A fresh explicit baseline permits the intended addition and metadata edit.
        payload.update(expected_name=current_name, expected_org_id=str(current_org))
        accepted = client.put(path, params={"site_id":"8"}, headers={"x-netconsole-session":"a"*32}, json=payload)
        assert accepted.status_code == 200, accepted.text
    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), site._open("static") as db:
        assert db.execute("SELECT name,org_id FROM devices WHERE device_id=?", (device,)).fetchone() == ("before", admitted.line)
        addresses = db.execute("SELECT address_id,role,address FROM management_addresses WHERE device_id=? ORDER BY address_id", (device,)).fetchall()
        assert len(addresses) == 2 and addresses[:1] == original_addresses
        assert {(role, value) for _, role, value in addresses} == {("PRIMARY", primary), ("BACKUP", "192.0.2.2")}


@pytest.mark.parametrize("changed", ["name", "organization", "ungrouped"])
@pytest.mark.parametrize("retired_peer", [False, True])
@pytest.mark.parametrize("extra_primary", [False, True])
def test_metadata_edit_rejects_existing_device_identity_atomically(admitted, changed, retired_peer, extra_primary):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        other_org = session.mutate(lambda site: site.register_organization("Other", "station", admitted.line))
        target_name = "existing peer" if changed == "name" else "before"
        target_org = None if changed == "ungrouped" else other_org if changed == "organization" else admitted.line
        peer = session.mutate(lambda site: site.create_managed_device(
            target_name, kind="switch", org_id=target_org,
            primary_address="192.0.2.8" if extra_primary else "192.0.2.1"))
        if extra_primary:
            session.mutate(lambda site: site.register_management_address(peer, "PRIMARY", "192.0.2.1"))
        if retired_peer:
            session.mutate(lambda site: site.retire_managed_device(peer))
    receipt = owner.static_receipt
    before = {path:path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3")}
    payload = {"name":target_name, "kind":"switch", "org_id":target_org,
               "expected_name":"before", "expected_kind":"switch", "expected_org_id":str(admitted.line)}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a"*32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        path = f"/api/v2/integer/catalog/devices/{admitted.device}"
        response = client.put(path, params={"site_id":"8"}, headers={"x-netconsole-session":"a"*32}, json=payload)
        assert response.status_code == 409, response.text
        assert "identity already exists" in response.json()["detail"]
        assert owner.static_receipt == receipt
        assert all(path.read_bytes() == raw for path, raw in before.items())
        # A distinct identity remains editable using the same current baseline.
        payload["name"] = "distinct edited device"
        accepted = client.put(path, params={"site_id":"8"}, headers={"x-netconsole-session":"a"*32}, json=payload)
        assert accepted.status_code == 200, accepted.text
    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), site._open("static") as db:
        assert db.execute("SELECT name,org_id FROM devices WHERE device_id=?", (admitted.device,)).fetchone() == (
            "distinct edited device", target_org)
        assert db.execute("SELECT address_id,address FROM management_addresses WHERE device_id=?", (admitted.device,)).fetchall() == [
            (1, "192.0.2.1")]
        assert db.execute("SELECT name,org_id,retired FROM devices WHERE device_id=?", (peer,)).fetchone() == (
            target_name, target_org, int(retired_peer))


@pytest.mark.parametrize("same_primary", [False, True])
def test_metadata_edit_keeps_different_primary_and_unchanged_legacy_identity_valid(admitted, same_primary):
    owner = admitted.owner
    name = "before" if same_primary else "same name different primary"
    with owner.metadata_writer().open(runtime=owner) as session:
        session.mutate(lambda site: site.save_device(
            name, kind="switch", org_id=admitted.line,
            primary_address="192.0.2.1" if same_primary else "192.0.2.2"))
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a"*32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        response = client.put(f"/api/v2/integer/catalog/devices/{admitted.device}",
            params={"site_id":"8"}, headers={"x-netconsole-session":"a"*32},
            json={"name":name, "kind":"switch", "org_id":admitted.line,
                  "expected_name":"before", "expected_kind":"switch", "expected_org_id":str(admitted.line)})
        assert response.status_code == 200, response.text
    with admitted.admission().hold_site() as (site, _, __), site._open("static") as db:
        assert db.execute("SELECT name FROM devices WHERE device_id=?", (admitted.device,)).fetchone() == (name,)


@pytest.mark.parametrize("addition", ["PRIMARY", "BOTH", "BACKUP_RENAME", "BACKUP_MOVE"])
@pytest.mark.parametrize("retired_peer", [False, True])
def test_address_addition_rejects_duplicate_device_identity_without_partial_writes(admitted, addition, retired_peer):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        other_org = session.mutate(lambda site: site.register_organization("Other", "station", admitted.line))
        device = admitted.device
        if addition in {"PRIMARY", "BOTH"}:
            device = session.mutate(lambda site: site.save_device(
                "before", kind="switch", org_id=admitted.line,
                backup_address="192.0.2.2" if addition == "PRIMARY" else None))
        name = "peer" if addition == "BACKUP_RENAME" else "before"
        org = other_org if addition == "BACKUP_MOVE" else admitted.line
        peer = admitted.device if addition in {"PRIMARY", "BOTH"} else session.mutate(
            lambda site: site.create_managed_device(name, kind="switch", org_id=org, primary_address="192.0.2.1"))
        if retired_peer:
            session.mutate(lambda site: site.retire_managed_device(peer))
    receipt = owner.static_receipt
    before = {path:path.read_bytes() for path in admitted.site.directory.glob("*.sqlite3")}
    values = {"name":name, "kind":"switch", "org_id":org,
              "primary_address":"192.0.2.1", "backup_address":"192.0.2.2"}
    if addition == "BOTH":
        with owner.metadata_writer().open(runtime=owner) as session:
            with pytest.raises(foundation.DeviceEditConflict, match="identity already exists"):
                session.mutate(lambda site: site.add_managed_device_addresses(
                    device, **values, expected_roles=frozenset({"PRIMARY", "BACKUP"}),
                    expected_metadata=("before", "switch", admitted.line)))
    else:
        payload = {**values, "expected_name":"before", "expected_kind":"switch", "expected_org_id":str(admitted.line),
                   "expected_primary_address":None if addition == "PRIMARY" else "192.0.2.1",
                   "expected_backup_address":"192.0.2.2" if addition == "PRIMARY" else None}
        with catalog.open_v2_persistent_catalog(
            owner.enrollment, session_token="a"*32, launch_id=owner.launch_id,
            runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
        ) as app, TestClient(app) as client:
            response = client.put(f"/api/v2/integer/catalog/devices/{device}",
                params={"site_id":"8"}, headers={"x-netconsole-session":"a"*32}, json=payload)
            assert response.status_code == 409, response.text
            assert "identity already exists" in response.json()["detail"]
    assert owner.static_receipt == receipt
    assert all(path.read_bytes() == raw for path, raw in before.items())
    assert admitted.admission().static_receipt == receipt


@pytest.mark.parametrize("different", ["name", "kind", "organization"])
@pytest.mark.parametrize("both_roles", [False, True])
def test_address_addition_allows_shared_ip_for_distinct_device_identity(admitted, different, both_roles):
    owner = admitted.owner
    name = "distinct name" if different == "name" else "before"
    with owner.metadata_writer().open(runtime=owner) as session:
        org = session.mutate(lambda site: site.register_organization("Other", "station", admitted.line)) if different == "organization" else admitted.line
        if different == "kind":
            session.mutate(lambda site: site.save_device("before", kind="ac", org_id=admitted.line, device_id=admitted.device))
        device = session.mutate(lambda site: site.save_device(name, kind="switch", org_id=org,
            backup_address=None if both_roles else "192.0.2.2"))
    values = {"name":name, "kind":"switch", "org_id":org,
              "primary_address":"192.0.2.1", "backup_address":"192.0.2.2"}
    if both_roles:
        with owner.metadata_writer().open(runtime=owner) as session:
            assert session.mutate(lambda site: site.add_managed_device_addresses(device, **values,
                expected_roles=frozenset({"PRIMARY", "BACKUP"}))) == device
    else:
        with catalog.open_v2_persistent_catalog(
            owner.enrollment, session_token="a"*32, launch_id=owner.launch_id,
            runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
        ) as app, TestClient(app) as client:
            response = client.put(f"/api/v2/integer/catalog/devices/{device}",
                params={"site_id":"8"}, headers={"x-netconsole-session":"a"*32}, json=values)
            assert response.status_code == 200, response.text
    with admitted.admission().hold_site() as (site, _, __), site._open("static") as db:
        assert db.execute("SELECT name,kind,org_id FROM devices WHERE device_id=?", (device,)).fetchone() == (name, "switch", org)
        assert db.execute("SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY role", (device,)).fetchall() == [
            ("BACKUP", "192.0.2.2"), ("PRIMARY", "192.0.2.1")]
        assert db.execute("SELECT address_id,address FROM management_addresses WHERE device_id=?", (admitted.device,)).fetchall() == [(1, "192.0.2.1")]


def test_backup_addition_preserves_unchanged_legacy_duplicate_identity(admitted):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        device = session.mutate(lambda site: site.save_device(
            "before", kind="switch", org_id=admitted.line, primary_address="192.0.2.1"))
        assert session.mutate(lambda site: site.add_managed_device_address(
            device, "before", kind="switch", org_id=admitted.line,
            primary_address="192.0.2.1", backup_address="192.0.2.1")) == device
    with admitted.admission().hold_site() as (site, _, __), site._open("static") as db:
        assert db.execute("SELECT role,address FROM management_addresses WHERE device_id=? ORDER BY role", (device,)).fetchall() == [
            ("BACKUP", "192.0.2.1"), ("PRIMARY", "192.0.2.1")]


def test_enrolled_backup_enrollment_http_retains_old_address_id_and_history(admitted):
    owner=admitted.owner
    headers={"x-netconsole-session":"a"*32}
    path=f"/api/v2/integer/catalog/devices/{admitted.device}"
    params={"site_id":"8"}
    payload={"name":"before","kind":"switch","org_id":admitted.line,
             "primary_address":"192.0.2.1","backup_address":"192.0.2.2"}
    previous=owner.static_receipt
    from contextlib import closing
    with closing(admitted.site._open("history",writable=True)) as db, db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,?)",
                   (admitted.device,"kept"))
    history=admitted.site.directory/"history.sqlite3"
    before=history.read_bytes()
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["device_backup_add_enabled"]
        assert client.put(path,params=params,json=payload).status_code==401
        assert client.put(path,params={"site_id":"9"},headers=headers,json=payload).status_code==409
        assert client.put(path,params=params,headers=headers,json={**payload,"primary_address":"192.0.2.99"}).status_code==400
        assert client.put(path,params=params,headers=headers,json={**payload,"backup_address":"0.0.0.0"}).status_code==400
        assert owner.static_receipt==previous
        result=client.put(path,params=params,headers=headers,json=payload)
        assert result.status_code==200,result.text
        assert client.put(path,params=params,headers=headers,json=payload).status_code==400
        assert client.put(path,params=params,headers=headers,json={**payload,"backup_address":"192.0.2.3"}).status_code==400
    restarted=admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            assert db.execute("SELECT address_id,device_id,role,address FROM management_addresses ORDER BY address_id").fetchall()==[
                (1,admitted.device,"PRIMARY","192.0.2.1"),(2,admitted.device,"BACKUP","192.0.2.2")]
    assert history.read_bytes()==before
    assert owner.static_receipt!=previous


def test_additive_writer_anchor_holds_primary_and_roster_without_locking_selected_site(admitted, monkeypatch):
    secondary, marker, roster, _ = _registered_secondary(admitted,monkeypatch)
    operator=admitted.control.parent
    secondary_control=operator/"catalog-control-9"
    selection=controls.ApprovedCatalogSelection(
        controls.TrustedCatalogReceiptLocation(secondary_control,secondary.root_volume_id,"6"*32),9,True)
    (operator/"catalog-selection.json").write_bytes(b"isolated primary selection")
    monkeypatch.setattr(controls,"read_fixed_catalog_selection",lambda *_:admitted.selection)
    monkeypatch.setattr(writer,"_protected_profile",primary_anchor._protected_profile)
    proof=primary_anchor.verify_primary_anchor_successor(admitted.selection,admitted.owner.static_receipt,secondary)
    enrollment=primary_anchor.enrollment_for_receipt(secondary,verified_primary_anchor=proof)
    before={p:p.read_bytes() for p in [admitted.marker,admitted.receipt_path,roster,marker,
                                        secondary_control/"catalog-enrollment.json"]}
    with writer.hold_additive_writer_anchor(selection,secondary,enrollment) as verify:
        verify()
        assert "read" in admitted.locks[admitted.marker]
        assert "read" in admitted.locks[admitted.receipt_path]
        assert "read" not in admitted.locks.get(marker,[])
        assert "read" not in admitted.locks.get(secondary_control/"catalog-enrollment.json",[])
        unknown=admitted.root/"10"
        unknown.mkdir()
        try:
            with pytest.raises(PermissionError,match="anchor|namespace"):
                verify()
        finally: unknown.rmdir()
        verify()
    assert all(path.read_bytes()==raw for path,raw in before.items())


def _additive_runtime(admitted, monkeypatch):
    from netconsole.backend import v2_product_native_launch as native, v2_product_launch_rotation as rotation
    secondary, marker, roster, _ = _registered_secondary(admitted,monkeypatch)
    operator=admitted.control.parent
    secondary_control=operator/"catalog-control-9"
    selection=controls.ApprovedCatalogSelection(
        controls.TrustedCatalogReceiptLocation(secondary_control,secondary.root_volume_id,"6"*32),9,True)
    (operator/"catalog-selection.json").write_bytes(b"isolated primary selection")
    monkeypatch.setattr(controls,"read_fixed_catalog_selection",lambda *_:admitted.selection)
    for module in (writer,local_source,native,rotation,resident_plan):
        monkeypatch.setattr(module,"_protected_profile",primary_anchor._protected_profile)
    monkeypatch.setattr(rotation,"pin_persistent_windows_root",writer.pin_persistent_windows_root)
    monkeypatch.setattr(native,"_write_marker_handle",lambda p,b:p.write_bytes(b))
    monkeypatch.setattr(rotation,"_write_marker_handle",lambda p,b:p.write_bytes(b))
    from contextlib import ExitStack
    @contextmanager
    def rename_pin(control,path):
        with ExitStack() as held:
            yield native._pin_raw_object(control,path,held)
    monkeypatch.setattr(rotation,"_rename_ticket",rename_pin)
    monkeypatch.setattr(rotation,"_move_ticket",lambda path,archive:path.rename(archive))
    with admitted.owner.metadata_writer().open(runtime=admitted.owner) as session:
        session.mutate(lambda site:site.save_device("primary advanced",kind="switch",org_id=admitted.line,device_id=admitted.device))
    proof=primary_anchor.verify_primary_anchor_successor(admitted.selection,admitted.owner.static_receipt,secondary)
    assert proof.current_marker_sha256!=secondary.primary_ready_marker_sha256
    launch=rotation.stage_first_additive_runtime_launch(selection,secondary,verified_primary_anchor=proof)
    assert native.consume_product_native_launch(selection,secondary)==launch
    owner=runtime.ProductRuntimeAdmission(selection,secondary,launch,verified_primary_anchor=proof)
    return SimpleNamespace(owner=owner,original=secondary,marker=marker,roster=roster,selection=selection,
                           control=secondary_control,proof=proof,native=native,rotation=rotation,launch=launch)


def test_secondary_http_generation_roundtrip_and_real_native_cold_rotation(admitted,monkeypatch):
    f=_additive_runtime(admitted,monkeypatch)
    before={p:p.read_bytes() for p in [admitted.marker,admitted.receipt_path,f.roster,
        *[p for p in admitted.site.directory.rglob("*") if p.is_file()]]}
    original=f.owner.static_receipt
    path="/api/v2/integer/catalog/devices/1"
    params={"site_id":"9"}
    headers={"x-netconsole-session":"a"*32}
    payload={"name":"secondary changed","kind":"other","org_id":None}
    history=f.owner.enrollment.root/"9"/"history.sqlite3"
    history_before=history.read_bytes()
    with catalog.open_v2_persistent_catalog(f.owner.enrollment,session_token="a"*32,launch_id=f.launch,
            runtime_admission=f.owner,live_static_enrollment=f.owner.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["metadata_edit_enabled"]
        assert client.put(path,params={"site_id":"8"},headers=headers,json=payload).status_code==409
        with f.owner.hold_site():
            assert client.put(path,params=params,headers=headers,json=payload).status_code==409
        markers=[]
        for name,generation in (("secondary changed",1),("second device",2),("second device",2)):
            reply=client.put(path,params=params,headers=headers,json={**payload,"name":name})
            assert reply.status_code==200,reply.text
            value=json.loads(f.marker.read_bytes())
            assert value["catalog_generation"]==generation
            assert value["primary_ready_marker_sha256"]==original.primary_ready_marker_sha256
            markers.append(f.owner.static_receipt.ready_marker_sha256)
        assert markers[0]!=markers[1] and markers[1]==markers[2] and original.ready_marker_sha256 not in markers
        assert f.owner.static_receipt.static_snapshot_sha256==original.static_snapshot_sha256
        assert app.state.probe_owned_shutdown()=="closed"
        successor=app.state.capture_catalog_successor()
        assert successor==f.owner.static_receipt and successor!=original
    f.native.persist_product_native_launch_closed(f.selection,original,f.launch,catalog_successor=successor,runtime_successor=True)
    fresh=f.rotation.rotate_stopped_product_native_launch(f.selection,successor,verified_primary_anchor=f.proof)
    assert fresh!=f.launch and f.native.consume_product_native_launch(f.selection,successor)==fresh
    restarted=runtime.ProductRuntimeAdmission(f.selection,successor,fresh,verified_primary_anchor=f.proof)
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            assert db.execute("SELECT device_id,name FROM devices").fetchall()==[(1,"second device")]
    assert history.read_bytes()==history_before
    assert all(p.read_bytes()==raw for p,raw in before.items())

def test_secondary_uncertain_receipt_publication_stops_only_exact_selected_marker(admitted,monkeypatch):
    f=_additive_runtime(admitted,monkeypatch)
    before={p:p.read_bytes() for p in [admitted.marker,admitted.receipt_path,f.roster,
        *[p for p in admitted.site.directory.rglob("*") if p.is_file()]]}
    receipt_path=f.control/"catalog-enrollment.json"
    old_receipt=receipt_path.read_bytes()
    old_marker=admitted.marker.read_bytes()
    def uncertain(path,raw):
        if path==receipt_path:
            raise OSError("synthetic additive receipt publication failure")
        path.write_bytes(raw)
    monkeypatch.setattr(writer,"_write_marker_handle",uncertain)
    headers={"x-netconsole-session":"a"*32}
    payload={"name":"preserved committed secondary","kind":"other","org_id":None}
    with catalog.open_v2_persistent_catalog(f.owner.enrollment,session_token="a"*32,launch_id=f.launch,
            runtime_admission=f.owner,live_static_enrollment=f.owner.live_static_enrollment) as app, TestClient(app) as client:
        response=client.put("/api/v2/integer/catalog/devices/1",params={"site_id":"9"},headers=headers,json=payload)
        assert response.status_code==409
        assert json.loads(f.marker.read_bytes())["state"]=="INCOMPLETE"
        assert receipt_path.read_bytes()==old_receipt
        secondary=foundation.PersistentIntegerSite(admitted.root,9)
        assert secondary.device(1)==(1,"preserved committed secondary",False)
        assert not client.get("/api/v2/integer/ready",headers=headers).json()["metadata_edit_enabled"]
        assert app.state.probe_owned_shutdown()=="closed"
        with pytest.raises((OSError, ValueError, RuntimeError)):
            app.state.capture_catalog_successor()
    assert all(p.read_bytes()==raw for p,raw in before.items())
    assert admitted.marker.read_bytes()==old_marker
    with pytest.raises((OSError, ValueError, RuntimeError)):
        f.rotation.rotate_stopped_product_native_launch(f.selection,f.original,verified_primary_anchor=f.proof)


@pytest.mark.parametrize("additive",[False,True])
def test_ordinary_organization_creation_http_scoped_parent_and_stable_readback(admitted,monkeypatch,additive):
    f=_additive_runtime(admitted,monkeypatch) if additive else None
    owner=f.owner if f else admitted.owner
    site_id=9 if additive else 8
    previous=owner.static_receipt
    params={"site_id":str(site_id)}
    headers={"x-netconsole-session":"a"*32}
    with owner.hold_site() as (site, _, __), closing(site._open("static")) as db:
        parent_name, = db.execute("SELECT name FROM organizations WHERE org_id=1").fetchone()
    payload={"name":"Verified new station","kind":"station","parent_id":1,
             "expected_parent":{"name":parent_name,"kind":"line","parent_id":None}}
    create_params = {**params, "requested_launch_id": owner.launch_id}
    path="/api/v2/integer/catalog/organizations"
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
            runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        caps=client.get("/api/v2/integer/ready",headers=headers).json()
        assert caps["organization_create_enabled"] and not caps["write_enabled"]
        assert client.post(path,params=create_params,json=payload).status_code==401
        assert client.post(path,params={"site_id":str(8 if additive else 9)},headers=headers,json=payload).status_code==409
        assert client.post(path,params=params,headers=headers,json=payload).status_code==409
        assert client.post(path,params=create_params,headers=headers,json={k:v for k,v in payload.items() if k!="expected_parent"}).status_code==422
        for invalid in ({"parent_id":None},{"parent_id":9999},{"kind":"line"},{"kind":{}},{"org_id":20}):
            assert client.post(path,params=create_params,headers=headers,json={**payload,**invalid}).status_code in (400,409,422)
        assert owner.static_receipt==previous
        result=client.post(path,params=create_params,headers=headers,json=payload)
        assert result.status_code==200,result.text
        org_id=result.json()["org_id"]
        assert org_id>1
        assert client.post(path,params=create_params,headers=headers,json=payload).status_code==400
        assert client.put(f"{path}/{org_id}",params=params,headers=headers,json={"name":"move","parent_id":None}).status_code==404
        result=client.get(path,params=params,headers=headers)
        assert result.status_code==200
        assert any(row["org_id"]==org_id and row["parent_org_id"]==1 for row in result.json()["items"])
    if additive:
        restarted=runtime.ProductRuntimeAdmission(f.selection,owner.static_receipt,"b"*32,verified_primary_anchor=f.proof)
    else:
        restarted=admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            assert db.execute("SELECT org_id,name,kind,parent_org_id FROM organizations WHERE org_id=?",(org_id,)).fetchone()==(
                org_id,"Verified new station","station",1)
            assert db.execute("SELECT line_org_id FROM site_profile").fetchall()==[(1,)]
    assert owner.static_receipt!=previous


@pytest.mark.parametrize("limit", ["bytes", "rows"])
def test_organization_creation_keeps_catalog_ready_when_snapshot_is_full(admitted, monkeypatch, limit):
    owner = admitted.owner
    before_snapshot = admitted.site._export_complete_static_snapshot()
    before_receipt = owner.static_receipt
    paths = (admitted.marker, admitted.receipt_path, *admitted.site.directory.glob("*.sqlite3"))
    before = {path: path.read_bytes() for path in paths}
    route = "/api/v2/integer/catalog/organizations"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    data = {"name": "New station", "kind": "station", "parent_id": admitted.line,
            "expected_parent": {"name": "line", "kind": "line", "parent_id": None}}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        with monkeypatch.context() as limits:
            if limit == "bytes":
                limits.setattr(foundation, "_STATIC_EXPORT_BYTES", len(before_snapshot))
            else:
                rows = sum(map(len, json.loads(before_snapshot)["records"].values()))
                limits.setattr(foundation, "_STATIC_EXPORT_LIMIT", rows)
            rejected = client.post(route, params=scope, headers=headers, json=data)
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["detail"] == {
                "code": "STATIC_SNAPSHOT_CAPACITY_EXCEEDED",
                "message": "基础资料超过快照容量上限，变更未写入",
            }
            assert rejected.headers["cache-control"] == "no-store"
            assert all(path.read_bytes() == raw for path, raw in before.items())
            assert owner.static_receipt == before_receipt
            assert admitted.admission().static_receipt == before_receipt

        saved = client.post(route, params=scope, headers=headers, json=data)
        assert saved.status_code == 200, saved.text
        identity = saved.json()["org_id"]
    restarted = admitted.admission()
    assert restarted.static_receipt != before_receipt
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT org_id, parent_org_id FROM organizations WHERE name=?", (data["name"],)).fetchall() == [
            (identity, admitted.line),
        ]


def test_organization_rename_capacity_preserves_station_and_segment(admitted, monkeypatch):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        station = session.mutate(lambda site: site.register_organization("A", "station", admitted.line))
        endpoint = session.mutate(lambda site: site.register_organization("B", "station", admitted.line))
        segment = session.mutate(lambda site: site.register_rail_segment(station, endpoint, "UP"))
    before_receipt = owner.static_receipt
    before_snapshot = admitted.site._export_complete_static_snapshot()
    paths = (admitted.marker, admitted.receipt_path, *admitted.site.directory.glob("*.sqlite3"))
    before = {path: path.read_bytes() for path in paths}
    path = f"/api/v2/integer/catalog/organizations/{station}/rename"
    rail_base = "/api/v2/integer/catalog/rail-base-data"
    scope = {"site_id": "8"}
    read_scope = {**scope, "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    payload = {"name": "A renamed station", "expected_name": "A", "expected_kind": "station",
               "expected_parent_id": admitted.line}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        original = client.get(rail_base, params=read_scope, headers=headers)
        assert original.status_code == 200, original.text
        with monkeypatch.context() as limits:
            limits.setattr(foundation, "_STATIC_EXPORT_BYTES", len(before_snapshot))
            rejected = client.put(path, params=scope, headers=headers, json=payload)
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["detail"]["code"] == "STATIC_SNAPSHOT_CAPACITY_EXCEEDED"
            assert rejected.headers["cache-control"] == "no-store"
            assert all(file.read_bytes() == content for file, content in before.items())
            assert owner.static_receipt == admitted.admission().static_receipt == before_receipt
            assert client.get(rail_base, params=read_scope, headers=headers).json() == original.json()

        saved = client.put(path, params=scope, headers=headers, json=payload)
        assert saved.status_code == 200, saved.text
        assert saved.json()["org_id"] == station
        refreshed = client.get(rail_base, params=read_scope, headers=headers).json()
        assert refreshed["stations"][0] == original.json()["stations"][0] | {"name": payload["name"]}
        assert refreshed["segments"][0] == original.json()["segments"][0] | {"from_station": payload["name"]}

    restarted = admitted.admission()
    assert restarted.static_receipt != before_receipt
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT name, parent_org_id FROM organizations WHERE org_id=?", (station,)).fetchone() == (
            payload["name"], admitted.line,
        )
        assert db.execute("SELECT from_org_id, to_org_id FROM rail_segments WHERE segment_id=?", (segment,)).fetchone() == (
            station, endpoint,
        )


@pytest.mark.parametrize("change", ["rename", "move", "retire"])
def test_organization_creation_rejects_changed_parent_without_publishing(admitted, change):
    owner = admitted.owner
    line = admitted.line
    with owner.metadata_writer().open(runtime=owner) as writer:
        parent = writer.mutate(lambda site: site.register_organization("Original parent", "other", line))
        target = writer.mutate(lambda site: site.register_organization("New location", "other", line))
        if change == "move":
            foreign_line = writer.mutate(lambda site: site.register_organization("Other line", "line"))
    previous = {"name": "Original parent", "kind": "other", "parent_id": line}
    creation = {"name": "Confirmed station", "kind": "station", "parent_id": parent, "expected_parent": previous}
    base = "/api/v2/integer/catalog/organizations"
    query = {"site_id": "8"}
    scoped = {**query, "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    with catalog.open_v2_persistent_catalog(owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
            runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        if change == "move":
            before_move = owner.static_receipt
            cross_line = client.put(f"{base}/{parent}/move", params=scoped, headers=headers, json={
                "expected": previous, "target_id": foreign_line,
                "expected_target": {"name": "Other line", "kind": "line", "parent_id": None},
            })
            assert cross_line.status_code == 400 and "cross-line" in cross_line.json()["detail"]
            assert owner.static_receipt == before_move
            changed = client.put(f"{base}/{parent}/move", params=scoped, headers=headers, json={
                "expected": previous, "target_id": target, "expected_target": {
                    "name": "New location", "kind": "other", "parent_id": line,
                },
            })
            current = {**previous, "parent_id": target}
        else:
            expectation = {"expected_name": "Original parent", "expected_kind": "other", "expected_parent_id": line}
            if change == "rename":
                changed = client.put(f"{base}/{parent}/rename", params=query, headers=headers,
                                     json={**expectation, "name": "Renamed parent"})
                current = {**previous, "name": "Renamed parent"}
            else:
                changed = client.request("DELETE", f"{base}/{parent}/retire", params=query, headers=headers, json=expectation)
        assert changed.status_code == 200, changed.text

        receipt = owner.static_receipt
        files = {path: path.read_bytes() for path in (
            admitted.marker, admitted.receipt_path, *admitted.site.directory.glob("*.sqlite3"),
        )}
        conflict = client.post(base, params=scoped, headers=headers, json=creation)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["detail"]["code"] == "ORGANIZATION_PARENT_CHANGED"
        assert owner.static_receipt == receipt
        assert all(path.read_bytes() == snapshot for path, snapshot in files.items())
        if change == "retire":
            return

        accepted = client.post(base, params=scoped, headers=headers, json={**creation, "expected_parent": current})
        assert accepted.status_code == 200, accepted.text
        org_id = accepted.json()["org_id"]

    with admitted.admission().hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT name,kind,parent_org_id FROM organizations WHERE org_id=?", (org_id,)).fetchone() == (
            "Confirmed station", "station", parent,
        )


@pytest.mark.parametrize("has_backup",[False,True])
def test_ordinary_missing_primary_enrollment_retains_existing_role_identity(admitted,has_backup):
    owner=admitted.owner
    backup="192.0.2.57" if has_backup else None
    with owner.metadata_writer().open(runtime=owner) as session:
        device=session.mutate(lambda site:site.save_device("sourced device",kind="other",org_id=None,
            primary_address=None,backup_address=backup))
    with owner.hold_site() as (site,_,__):
        with site._open("static") as db:
            before=db.execute("SELECT address_id,role,address FROM management_addresses WHERE device_id=?",(device,)).fetchall()
    history=admitted.site.directory/"history.sqlite3"
    from contextlib import closing
    with closing(admitted.site._open("history",writable=True)) as db, db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,?)",
                   (device,"kept"))
    history_before=history.read_bytes()
    headers={"x-netconsole-session":"a"*32}
    path=f"/api/v2/integer/catalog/devices/{device}"
    payload={"name":"sourced device","kind":"other","org_id":None,"primary_address":"192.0.2.58","backup_address":backup}
    params={"site_id":"8"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["device_primary_add_enabled"]
        assert client.put(path,params=params,headers=headers,json={**payload,"backup_address":"192.0.2.99"}).status_code==400
        response=client.put(path,params=params,headers=headers,json=payload)
        assert response.status_code==200,response.text
        assert client.put(path,params=params,headers=headers,json=payload).status_code==400
        assert client.put(path,params=params,headers=headers,json={**payload,"primary_address":"192.0.2.59"}).status_code==400
    restarted=admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            after=db.execute("SELECT address_id,role,address FROM management_addresses WHERE device_id=? ORDER BY address_id",(device,)).fetchall()
        assert after[:-1]==before
        assert after[-1][0]>(before[-1][0] if before else 1)
        assert after[-1][1:]==("PRIMARY","192.0.2.58")
    assert history.read_bytes()==history_before


@pytest.mark.parametrize("additive",[False,True])
def test_ordinary_unused_organization_removal_keeps_exportable_highwater(admitted,monkeypatch,additive):
    f=_additive_runtime(admitted,monkeypatch) if additive else None
    owner=f.owner if f else admitted.owner
    site_id=9 if additive else 8
    params={"site_id":str(site_id)}
    headers={"x-netconsole-session":"a"*32}
    path="/api/v2/integer/catalog/organizations"
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
            runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["organization_retire_unused_enabled"]
        def add(name,parent=1):
            organizations = client.get(path, params=params, headers=headers).json()["items"]
            selected = next(row for row in organizations if row["org_id"] == parent)
            response=client.post(path,params={**params,"requested_launch_id":owner.launch_id},headers=headers,json={
                "name":name,"kind":"station","parent_id":parent,
                "expected_parent":{"name":selected["name"],"kind":selected["kind"],"parent_id":selected["parent_org_id"]},
            })
            assert response.status_code==200,response.text
            return response.json()["org_id"]
        unused=add("unused"); linked=add("linked"); parent=add("parent"); highest=add("child",parent)
        with owner.metadata_writer().open(runtime=owner) as session:
            session.mutate(lambda site:site.save_device("owned device",kind="switch",org_id=linked,primary_address="192.0.2.88"))
        def remove(identity,name,parent=1,site=site_id):
            return client.request("DELETE",f"{path}/{identity}/retire",params={"site_id":str(site)},headers=headers,
                json={"expected_name":name,"expected_kind":"station","expected_parent_id":parent})
        assert remove(unused,"wrong").status_code==400
        assert remove(unused,"unused",site=8 if additive else 9).status_code==409
        assert remove(parent,"parent").status_code==400
        assert remove(linked,"linked").status_code==400
        assert remove(highest,"child",parent).status_code==200
        result=remove(unused,"unused")
        assert result.status_code==200,result.text
        assert result.json()["retired"]
        assert add("new")>highest
        rows=client.get(path,params=params,headers=headers).json()["items"]
        assert next(row for row in rows if row["org_id"]==unused)["retired"] is True
        blocked = client.post(path,params={**params,"requested_launch_id":owner.launch_id},headers=headers,json={
            "name":"forbidden","kind":"station","parent_id":unused,
            "expected_parent":{"name":"unused","kind":"station","parent_id":1},
        })
        assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "ORGANIZATION_PARENT_CHANGED"
        assert client.put(f"{path}/{unused}/rename",params=params,headers=headers,
            json={"name":"revive","expected_name":"unused","expected_kind":"station","expected_parent_id":1}).status_code==400
    restarted=(runtime.ProductRuntimeAdmission(f.selection,owner.static_receipt,"b"*32,verified_primary_anchor=f.proof)
        if additive else admitted.admission())
    with restarted.hold_site() as (site,_,__):
        with site._open("static") as db:
            assert db.execute("SELECT org_id FROM organizations WHERE org_id=?",(unused,)).fetchone()==(unused,)
            assert db.execute("SELECT org_id FROM organization_retirements ORDER BY org_id").fetchall()==[(unused,),(highest,)]
            assert db.execute("SELECT seq FROM sqlite_sequence WHERE name='organizations'").fetchone()[0]>highest
    original=foundation.PersistentIntegerSite(restarted.enrollment.root,site_id)
    payload=writer._static_snapshot(original)
    assert json.loads(payload)["schema"]==6
    target=admitted.root.parent/f"soft-retirement-roundtrip-{site_id}"
    target.mkdir()
    copy=foundation.initialize_integer_site_from_snapshot(target,site_id,payload)
    assert writer._static_snapshot(copy)==payload
    with pytest.raises((ValueError,__import__("sqlite3").IntegrityError)):
        copy.save_device("unallowed",kind="switch",org_id=unused,primary_address="192.0.2.101")
    with pytest.raises((ValueError,__import__("sqlite3").IntegrityError)):
        copy.register_organization("unallowed","station",unused)
    from netconsole.repositories.v2_static_resource_pack import _resource_rows
    with pytest.raises(ValueError,match="organization retirement"):
        _resource_rows(payload,site_id=site_id)
    from netconsole.backend.v2_persistent_catalog_child import _machine_resources
    with pytest.raises(ValueError,match="organization retirement"):
        _machine_resources(copy)


@pytest.mark.parametrize("raw_failure",[False,True,"tampered_raw","after_raw"])
def test_peer_static_successor_survives_later_raw_failure_and_exact_retry(admitted,monkeypatch,raw_failure):
    from contextlib import closing
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from test_v2_machine_transfer import _resource, _fact
    from netconsole.core.v2_integer_identity import SourceDeviceKey
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        def enroll(site):
            peer=site.register_source("peer")
            return peer,site.enroll_source_generation(peer)
        peer,generation=session.mutate(enroll)
    # Source generation enrollment is independent and existing Static digest
    # intentionally excludes machine-local source internals.
    old=owner.static_receipt
    package=old.root.parent/"peer.zip"
    data=b"switch inventory original"
    resource=_resource(99,"new switch","switch","192.0.2.99",ports=["Gi1/0/1"])
    fact=_fact(701,99,"SWITCH_PORT_INVENTORY","192.0.2.99",
        [{"interface_name":"Gi1/0/1","status":"up"}],"raw/701.bin",data,200)
    transfer.export_machine_return(package,site_id=old.site_id,source_id=peer,generation_id=generation,
        base_revision=0,revision=1,resources=[resource],facts=[fact],raw={"raw/701.bin":data})
    fault_point="_write_raw" if raw_failure else "_address_id"
    original=getattr(transfer,fault_point)
    def interrupt(*args,**kwargs):
        if raw_failure in {"tampered_raw","after_raw"}:
            locator,digest=original(*args,**kwargs)
            if raw_failure=="tampered_raw":
                (admitted.site.directory/"raw"/locator).write_bytes(b"corrupt partial Raw")
        raise OSError("simulated later Raw failure")
    monkeypatch.setattr(transfer,fault_point,interrupt)
    with pytest.raises(OSError,match="later Raw failure"):
        with owner.metadata_writer().open(runtime=owner) as session:
            transfer.import_machine_return(session.site,package,source_id=peer,generation_id=generation,
                static_stage=lambda fn:session.mutate(fn,managed_transfer=True))
    assert owner.static_receipt!=old
    assert json.loads(admitted.marker.read_bytes())["state"]=="READY"
    reopened=admitted.admission()
    assert reopened.static_receipt==owner.static_receipt
    pending=admitted.site.directory/"raw"/"machine-transfer"/"import-pending.json"
    checkpoint=json.loads(pending.read_bytes())
    mapped=checkpoint["bindings"][0][1]
    with reopened.hold_site() as (site,_,__):
        with closing(site._open("static")) as db:
            assert db.execute("SELECT device_id,name FROM devices WHERE device_id=?",(mapped,)).fetchone()==(mapped,"new switch")
    monkeypatch.setattr(transfer,fault_point,original)
    if raw_failure=="tampered_raw":
        before=pending.read_bytes()
        with pytest.raises(ValueError,match="exact unfinished task blocked"):
            with reopened.metadata_writer().open(runtime=reopened) as session:
                transfer.import_machine_return(session.site,package,source_id=peer,generation_id=generation,
                    static_stage=lambda fn:session.mutate(fn,managed_transfer=True))
        assert pending.read_bytes()==before
        assert reopened.static_receipt==owner.static_receipt
        return
    original_task=checkpoint["inflight"][1] if raw_failure else None
    monkeypatch.setattr(transfer,"_resource_bindings",lambda *a:pytest.fail("Static identity replayed"))
    with reopened.metadata_writer().open(runtime=reopened) as session:
        report=transfer.import_machine_return(session.site,package,source_id=peer,generation_id=generation,
            static_stage=lambda fn:session.mutate(fn,managed_transfer=True))
    assert dict(report.device_bindings)=={99:mapped}
    if original_task is not None:
        assert dict(report.task_bindings)=={701:original_task}
    assert not pending.exists()
    with reopened.metadata_writer().open(runtime=reopened) as session:
        repeat=transfer.import_machine_return(session.site,package,source_id=peer,generation_id=generation,
            static_stage=lambda fn:session.mutate(fn,managed_transfer=True))
    assert not repeat.imported and repeat.task_bindings==report.task_bindings


def test_peer_static_unconfirmed_checkpoint_blocks_exact_marker_after_actual_resource_change(admitted,monkeypatch):
    from netconsole.application.rail_transit import v2_machine_transfer as transfer
    from test_v2_machine_transfer import _resource
    from contextlib import closing
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        def enroll(site):
            peer=site.register_source("peer")
            return peer,site.enroll_source_generation(peer)
        peer,generation=session.mutate(enroll)
    old=owner.static_receipt
    package=old.root.parent/"peer-uncertain.zip"
    transfer.export_machine_return(package,site_id=old.site_id,source_id=peer,generation_id=generation,
        base_revision=0,revision=1,resources=[_resource(99,"confirmed write","other","192.0.2.99")],facts=[],raw={})
    original=transfer._ImportCheckpoint.update
    def fail(checkpoint,**changes):
        if "bindings" in changes:
            raise OSError("unconfirmed binding checkpoint")
        return original(checkpoint,**changes)
    monkeypatch.setattr(transfer._ImportCheckpoint,"update",fail)
    with pytest.raises(writer.PersistentCatalogWriteBlocked,match="uncertain"):
        with owner.metadata_writer().open(runtime=owner) as session:
            transfer.import_machine_return(session.site,package,source_id=peer,generation_id=generation,
                static_stage=lambda fn:session.mutate(fn,managed_transfer=True))
    assert json.loads(admitted.marker.read_bytes())["state"]=="INCOMPLETE"
    assert owner.static_receipt==old
    with closing(admitted.site._open("static")) as db:
        assert db.execute("SELECT name FROM devices WHERE name='confirmed write'").fetchone()==("confirmed write",)
    pending=admitted.site.directory/"raw"/"machine-transfer"/"import-pending.json"
    assert json.loads(pending.read_bytes())["bindings"] is None
    with pytest.raises((PermissionError,ValueError)):
        admitted.admission()


def test_organization_retirement_rejects_existing_engineering_and_unverified_history_before_any_upgrade(admitted):
    from contextlib import closing
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        def fixtures(site):
            first=site.register_managed_organization("first","station",admitted.line)
            second=site.register_managed_organization("second","station",admitted.line)
            empty=site.register_managed_organization("empty","station",admitted.line)
            site.register_rail_segment(first,second,"UP")
            return first,second,empty
        first,second,empty=session.mutate(fixtures)
    before=owner.static_receipt
    with owner.metadata_writer().open(runtime=owner) as session:
        with pytest.raises(ValueError,match="referenced"):
            session.mutate(lambda site:site.retire_unused_organization(first,expected_name="first",
                expected_kind="station",expected_parent_id=admitted.line),organization_retirement=True)
    # Known business layer evidence means absence of org usage cannot be
    # independently proved; do not manufacture an historical relation.
    marker=admitted.site.directory/"raw"/"synthetic-existing-evidence"
    marker.write_bytes(b"existing observation, not a production sample")
    with owner.metadata_writer().open(runtime=owner) as session:
        with pytest.raises(ValueError,match="prior collection evidence"):
            session.mutate(lambda site:site.retire_unused_organization(empty,expected_name="empty",
                expected_kind="station",expected_parent_id=admitted.line),organization_retirement=True)
    assert owner.static_receipt==before
    assert marker.read_bytes()==b"existing observation, not a production sample"
    with closing(admitted.site._open("static")) as db:
        assert db.execute("SELECT 1 FROM sqlite_schema WHERE name='organization_retirements'").fetchone() is None
    assert list(admitted.control.glob("organization-retirement-before-*.sqlite3"))


@pytest.mark.parametrize("receipt_error", [OSError, FileExistsError])
def test_enrolled_primary_product_new_sites_allocate_persisted_ids_and_cold_read(admitted,monkeypatch,receipt_error):
    from netconsole.backend import v2_product_site_create as creation
    from netconsole.application.rail_transit import v2_integer_persistent_bootstrap as bootstrap
    from netconsole.storage import v2_persistent_bootstrap as storage_bootstrap
    from contextlib import closing
    owner=admitted.owner
    operator=admitted.control.parent
    original_profile=writer._protected_profile
    @contextmanager
    def profile(path):
        if path==admitted.control:
            with original_profile(path) as held: yield held
            return
        assert path==operator or path.parent==operator and path.name.startswith("catalog-control-")
        identity=path.stat().st_ino.to_bytes(16,"little").hex()
        yield SimpleNamespace(canonical_root=path,volume_id=owner.static_receipt.root_volume_id,
                              file_id=identity,api=admitted.Native(),acl=admitted.Acl())
    for module in (creation,controls,primary_anchor,writer,local_source,resident_plan):
        monkeypatch.setattr(module,"_protected_profile",profile)
    monkeypatch.setattr(creation,"_create_native_directory",lambda path,owner:path.mkdir())
    monkeypatch.setattr(creation,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(creation,"_replace_roster_file",lambda staging,target:staging.replace(target))
    monkeypatch.setattr(bootstrap,"pin_persistent_windows_root",writer.pin_persistent_windows_root)
    monkeypatch.setattr(bootstrap,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(bootstrap.IntegerPersistentBootstrapOperator,"_reject_test_promotion",staticmethod(lambda:None))
    monkeypatch.setattr(bootstrap,"_rename_no_replace",lambda source,target:source.rename(target) if not target.exists() else pytest.fail("replace attempted"))
    # The actual formula/readback, schema builder, new DATA publication and
    # protected receipt/roster are executed. Only Win32 platform APIs emulated.
    before={p:p.read_bytes() for p in [admitted.marker,admitted.receipt_path,*admitted.site.directory.glob("*.sqlite3")]}
    path="/api/v2/integer/catalog/sites"
    params={"site_id":"8","requested_launch_id":owner.launch_id}
    headers={"x-netconsole-session":"a"*32}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
            runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["site_create_enabled"]
        assert client.post(path,params=params,headers=headers,json={"display_name":"new","confirmed":False}).status_code==422
        assert client.post(path,params={**params,"requested_launch_id":"b"*32},headers=headers,json={"display_name":"new","confirmed":True}).status_code==403
        first=client.post(path,params=params,headers=headers,json={"display_name":"New line","confirmed":True})
        assert first.status_code==200,first.text
        assert first.json()["created_site_id"]==9
        second=client.post(path,params=params,headers=headers,json={"display_name":"Second new line","confirmed":True})
        assert second.status_code==200,second.text
        assert second.json()["created_site_id"]==10
        duplicate=client.post(path,params=params,headers=headers,json={"display_name":"New line","confirmed":True})
        assert duplicate.status_code==400
        from netconsole.application.rail_transit import v2_static_catalog_selected as selected_files
        from netconsole.application.rail_transit import v2_static_catalog_publish as static_publish
        from netconsole.backend.v2_persistent_catalog_child import _SelectedStaticActions
        from netconsole.repositories.v2_persistent_fit_ap_assignment import replace_fit_ap_controller
        from netconsole.repositories.v2_static_catalog_export import export_static_catalog
        from io import StringIO
        source_root=admitted.root.parent/"source-static"
        source_root.mkdir()
        source=foundation.initialize_integer_site(source_root,20)
        line=source.register_organization("Imported line","line")
        source.register_site_profile("Imported line",line)
        source.set_syslog_settings()
        station=source.register_organization("Station A","station",line)
        end=source.register_organization("Station B","station",line)
        depot=source.register_organization("Depot","depot",line)
        blank=source.register_organization("Unused","other",line)
        source.register_vehicle("Train 1",home_org_id=depot)
        source.register_rail_segment(station,end,"UP")
        device=source.save_device("Switch",kind="switch",org_id=station,primary_address="192.0.2.21",backup_address="192.0.2.22")
        source.register_port(device,"GE1/0/1")
        ac=source.save_device("AC",kind="ac",org_id=station,primary_address="192.0.2.23")
        fit=source.save_device("AP",kind="fit_ap",org_id=station)
        fit_address=source.register_management_address(fit,"PRIMARY","192.0.2.24")
        replacement=source.save_device("New AC",kind="ac",org_id=station,primary_address="192.0.2.25")
        source.enroll_fit_ap(fit,ac)
        replace_fit_ap_controller(source,fit,"AP",station,replacement,"New AC",station,"192.0.2.25",None,expected_ac_id=ac, expected_assignment_period=0)
        source.retire_unused_organization(blank,expected_name="Unused",expected_kind="other",expected_parent_id=line)
        with closing(source._open("static",writable=True)) as db,db:
            db.execute("INSERT INTO device_metadata VALUES(?,?,?,?,?,?)",(device,"Vendor","Model","Serial","USER_CONFIRMED",101))
        export_scope=repo_catalog._ReadOnlySite(source.directory,20,Event())
        incoming=export_static_catalog(export_scope,site_id=20)
        assert json.loads(incoming)["schema"]==14
        download=admitted.root.parent/"Downloads";download.mkdir()
        incoming_path=download/"site-import.json"
        @contextmanager
        def file_parent(path):
            assert path==incoming_path.parent
            yield SimpleNamespace(canonical_root=path,volume_id=owner.static_receipt.root_volume_id,
                file_id=path.stat().st_ino.to_bytes(16,"little").hex(),api=admitted.Native(),acl=admitted.Acl())
        monkeypatch.setattr(selected_files,"pin_selected_windows_directory",file_parent)
        monkeypatch.setattr(static_publish,"_rename_no_replace",bootstrap._rename_no_replace)
        with file_parent(download) as parent:
            static_publish.publish_static_catalog_export(parent,incoming_path.name,incoming,site_id=20)
        actions=_SelectedStaticActions(operator=operator,receipt=owner.static_receipt,capture=lambda:incoming,
            verify_owner=lambda:True,runtime=owner)
        def action(command,**fields):
            output=StringIO()
            message={"command":command,"request_id":"b"*32,"site_id":8,"launch_id":owner.launch_id,**fields}
            assert actions.command(message,site_id=8,launch_id=owner.launch_id,output=output)
            return json.loads(output.getvalue())
        preview=action("preview-selected-static",path=str(incoming_path))
        assert preview["status"]=="preview" and preview["preview"]["snapshot_schema"]==14
        assert preview["preview"]["fit_ap_assignment_periods"]==1
        assert preview["preview"]["device_metadata"]==1 and preview["preview"]["organization_retirements"]==1
        assert action("import-selected-static",preview_id=preview["preview_id"])["status"]=="imported"
        assert action("import-selected-static",preview_id=preview["preview_id"])["status"]=="failed"
        assert action("preview-selected-static",path=str(incoming_path))["status"]=="exists"
        assert incoming_path.read_bytes()==incoming
        assert writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,20))==incoming
        # Legal pre-Syslog schema3 becomes exact schema4 on first native
        # enrollment, with source digest kept independently and no old data.
        legacy=foundation.initialize_integer_site(source_root,21)
        line21=legacy.register_organization("Previously exported line","line")
        legacy.register_site_profile("Previously exported line",line21)
        old_snapshot=legacy.export_static_snapshot(include_site_profile=True)
        assert json.loads(old_snapshot)["schema"]==3
        old_path=download/"old-v2.json";old_path.write_bytes(old_snapshot)
        preview=action("preview-selected-static",path=str(old_path))
        assert preview["status"]=="preview" and preview["preview"]["snapshot_schema"]==3
        assert action("import-selected-static",preview_id=preview["preview_id"])["status"]=="imported"
        actual=writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,21))
        assert json.loads(actual)["schema"]==4
        record=json.loads((operator/"site-create-pending-21.json").read_bytes())
        assert record["source_snapshot_sha256"]==sha256(old_snapshot).hexdigest()
        assert record["static_snapshot_sha256"]==sha256(actual).hexdigest()
        stale=foundation.initialize_integer_site(source_root,11)
        stale_line=stale.register_organization("Stale lower site","line")
        stale.register_site_profile("Stale lower site",stale_line)
        stale_path=download/"lower.json";stale_path.write_bytes(stale.export_static_snapshot(include_site_profile=True))
        stale_preview=action("preview-selected-static",path=str(stale_path))
        assert stale_preview["status"]=="preview"
        assert action("import-selected-static",preview_id=stale_preview["preview_id"])["status"]=="exists"
        assert not (admitted.root/"11").exists()
        assert json.loads((operator/"site-create-highwater.json").read_bytes())["last_site_id"]==21
        old_roster=(operator/"catalog-site-roster.json").read_bytes()
        original=creation._replace_roster_file
        monkeypatch.setattr(creation,"_replace_roster_file",lambda *_: (_ for _ in ()).throw(OSError("injected atomic roster replace failure")))
        assert client.post(path,params=params,headers=headers,json={"display_name":"Interrupted","confirmed":True}).status_code==409
        monkeypatch.setattr(creation,"_replace_roster_file",original)
        recovered=client.post(path,params=params,headers=headers,json={"display_name":"Recovered next line","confirmed":True})
        assert recovered.status_code==200 and recovered.json()["created_site_id"]==23
        assert json.loads((operator/"site-create-pending-22.json").read_bytes())["state"]=="COMMITTED"
        assert (admitted.root/"22").exists() and (operator/"catalog-control-22").exists()
        assert (operator/"catalog-site-roster.json").read_bytes()!=old_roster
        assert not (operator/"site-create-roster-22.part").exists()
        roster_before_import=(operator/"catalog-site-roster.json").read_bytes()
        interrupted_path=download/"interrupted.json"
        interrupted_bytes=creation._snapshot(24,"Imported with lost readback")
        interrupted_path.write_bytes(interrupted_bytes)
        preview=action("preview-selected-static",path=str(interrupted_path))
        assert preview["status"]=="preview"
        original=creation._replace_roster_file
        def lose_roster_readback(staging,target):
            original(staging,target)
            raise receipt_error("injected loss after atomic roster replacement")
        with monkeypatch.context() as fault:
            fault.setattr(creation,"_replace_roster_file",lose_roster_readback)
            result=action("import-selected-static",preview_id=preview["preview_id"])
        assert json.loads((operator/"site-create-pending-24.json").read_bytes())["state"]=="PENDING"
        assert writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,24))==interrupted_bytes
        assert (operator/"catalog-site-roster.json").read_bytes()!=roster_before_import
        assert result["status"]=="unconfirmed"
        assert action("import-selected-static",preview_id=preview["preview_id"])["status"]=="failed"
        assert action("preview-selected-static",path=str(interrupted_path))["status"]=="exists"
        assert interrupted_path.read_bytes()==interrupted_bytes
        resumed=client.post(path,params=params,headers=headers,json={"display_name":"Next after import","confirmed":True})
        assert resumed.status_code==200 and resumed.json()["created_site_id"]==25
        assert json.loads((operator/"site-create-pending-24.json").read_bytes())["state"]=="COMMITTED"
        assert writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,24))==interrupted_bytes
    assert all(p.read_bytes()==raw for p,raw in before.items())
    assert json.loads((operator/"site-create-highwater.json").read_bytes())["last_site_id"]==25
    assert set(controls.read_fixed_catalog_roster(operator,8))=={9,10,20,21,22,23,24,25}
    from netconsole.backend import v2_product_native_launch as native, v2_product_launch_rotation as rotation
    for module in (native,rotation):
        monkeypatch.setattr(module,"_protected_profile",profile)
        monkeypatch.setattr(module,"_write_marker_handle",lambda p,b:p.write_bytes(b))
    monkeypatch.setattr(rotation,"pin_persistent_windows_root",writer.pin_persistent_windows_root)
    monkeypatch.setattr(controls,"read_fixed_catalog_selection",lambda *_:admitted.selection)
    for key,name in ((9,"New line"),(10,"Second new line"),(20,"Imported line"),(21,"Previously exported line")):
        location=controls.read_fixed_catalog_roster(operator,8)[key]
        receipt=controls.read_approved_catalog_receipt(location,expected_site_id=key,expected_site_schema=3,additive=True)
        proof=primary_anchor.verify_primary_anchor_successor(admitted.selection,owner.static_receipt,receipt)
        selected=controls.ApprovedCatalogSelection(location,key,True)
        launch=rotation.stage_first_additive_runtime_launch(selected,receipt,verified_primary_anchor=proof)
        assert native.consume_product_native_launch(selected,receipt)==launch
        reopened=runtime.ProductRuntimeAdmission(selected,receipt,launch,verified_primary_anchor=proof)
        with reopened.hold_site() as (site,_,__):
            with closing(site._open("static")) as db:
                assert db.execute("SELECT display_name,line_org_id FROM site_profile").fetchone()==(name,1)
                assert db.execute("SELECT count(*) FROM devices").fetchone()==((4,) if key==20 else (0,))
                has_assignment_schema = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'").fetchone() is not None
                assert has_assignment_schema == (key in (9, 10))
                if has_assignment_schema:
                    assert db.execute("SELECT COUNT(*) FROM vehicle_device_address_assignments").fetchone() == (0,)
            for domain in ("dynamic","tasks","history"):
                with closing(site._open(domain)): pass
        assert all((admitted.root/str(key)/layer).is_dir() for layer in ("raw","facts","archive","derived"))
        assert json.loads((operator/f"site-create-pending-{key}.json").read_bytes())["state"]=="COMMITTED"
        if key==20:
            _assert_imported_fit_ap_first_collection(admitted,monkeypatch,reopened,fit,fit_address,replacement)


def _configure_native_fit_ap_fixture(monkeypatch):
    from netconsole.application.rail_transit import v2_persistent_fit_ap as fit_ap
    from netconsole.application.rail_transit import v2_persistent_fit_ap_optical as optical
    from netconsole.backend import v2_product_fit_ap_optical_approval as native_optical
    from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

    def write_marker(path, data):
        path.write_bytes(data)

    for module in (native_optical, optical):
        monkeypatch.setattr(module, "pin_persistent_windows_root", runtime.pin_persistent_windows_root)
    monkeypatch.setattr(runtime, "_write_marker_handle", write_marker)
    monkeypatch.setattr(local_source, "_write_marker_handle", write_marker)
    monkeypatch.setattr(optical, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    monkeypatch.setattr(fit_ap, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = optical._publish_approved_empty_pair
    monkeypatch.setattr(optical, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=write_marker,
    ))

    def send(command, **_kwargs):
        assert command == "display transceiver diagnosis interface"
        return (
            "GigabitEthernet1/0/2 transceiver diagnostic information:\r\n"
            "Current diagnostic parameters:\r\n"
            "Temp.(C) Voltage(V) Bias(mA) RX power(dBm) TX power(dBm)\r\n"
            "43       3.31       6.10     -7.55         -6.09\r\n"
        )

    @contextmanager
    def open_session(slot, *, credential_provider, **_kwargs):
        assert slot.target.approved_address == "192.0.2.24"
        assert credential_provider(slot.target).target == slot.target
        yield SimpleNamespace(host=slot.target.approved_address, send_command_timing=send)

    monkeypatch.setattr(native_optical, "open_native_fit_ap_ssh_session", open_session)
    budget = ResourceBudget()
    return lambda owner: ProductRuntimeOpticalCoordinator(
        owner, "FIT_AP_OPTICAL", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1)
    )


def _capture_native_fit_ap(client, coordinator, params, headers, request_id, controller):
    path = "/api/v2/integer/catalog/fit-ap-optical"
    empty = client.get(path, params=params, headers=headers)
    assert empty.status_code == 200 and empty.json()["items"] == [], empty.text
    prepared = coordinator.prepare(int(params["fit_ap_id"]), int(params["address_id"]), request_id)
    coordinator.provide(request_id, prepared, 22, "fixture", "fixture")
    capture = client.post(path + "/collect", params=params, headers=headers | {"x-netconsole-optical-request": request_id})
    assert capture.status_code == 200 and capture.json()["status"] == "observed", capture.text
    current = client.get(path, params=params, headers=headers)
    assert current.status_code == 200, current.text
    row, = current.json()["items"]
    assert row["ac_id"] == controller and row["rx_dbm"] == -7.55
    return int(capture.json()["task_id"])


def _assert_imported_fit_ap_first_collection(admitted, monkeypatch, owner, fit, address, controller):
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task

    make_coordinator = _configure_native_fit_ap_fixture(monkeypatch)
    owner.register_local_source(fit, address)
    coordinator = make_coordinator(owner)
    request_id, token = "c" * 32, "a" * 32
    params = {"site_id": "20", "requested_launch_id": owner.launch_id,
              "fit_ap_id": str(fit), "address_id": str(address)}
    headers = {"x-netconsole-session": token}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token=token, launch_id=owner.launch_id, runtime_admission=owner,
        live_static_enrollment=owner.live_static_enrollment, runtime_finite_owners={"FIT_AP_OPTICAL": coordinator},
    ) as app, TestClient(app) as client:
        task = _capture_native_fit_ap(client, coordinator, params, headers, request_id, controller)
    with owner.hold_site() as (site, _, __):
        history = read_collection_history_task(site, task)
    raw = (admitted.root / "20" / "raw" / history.raw_locator).with_suffix(".receipt").read_bytes()
    receipt = json.loads(raw)
    assert (receipt["schema"], receipt["assignment_period"]) == (2, 1)
    assert sha256(raw).hexdigest() == history.raw_receipt_sha256


def test_exact_full_static_version_upgrade_adds_resources_and_keeps_real_history(admitted,monkeypatch):
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade,apply_static_upgrade
    from contextlib import closing
    owner=admitted.owner
    # Preserve real existing synthetic business history and machine source.
    with owner.metadata_writer().open(runtime=owner) as session:
        def prepare(site):
            peer=site.register_source("known-source")
            generation=site.enroll_source_generation(peer)
            site.bind_source_device(__import__("netconsole.core.v2_integer_identity",fromlist=["SourceDeviceKey"]).SourceDeviceKey(peer,generation,88),admitted.device)
            return peer,generation
        peer,generation=session.mutate(prepare)
    with closing(admitted.site._open("history",writable=True)) as db,db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,'preserved')",(admitted.device,))
    raw_path=admitted.site.directory/"raw"/"existing.bin";raw_path.write_bytes(b"existing original")
    before={p:p.read_bytes() for p in [raw_path,*[admitted.site.directory/f"{store}.sqlite3" for store in ("dynamic","tasks","history")]]}
    base=writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,8))
    source_root=admitted.root.parent/"upgrade-source";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,8,base)
    station=source.register_managed_organization("new station","station",admitted.line)
    new_device=source.save_device("new switch",kind="switch",org_id=station,primary_address="192.0.2.22",backup_address="192.0.2.23")
    source.register_port(new_device,"Eth1/1")
    target=writer._static_snapshot(source)
    package=create_static_upgrade(base,target,site_id=8)
    prior=owner.static_receipt
    from netconsole.application.rail_transit import v2_static_catalog_selected as files
    from netconsole.application.rail_transit import v2_static_catalog_publish as publisher
    from netconsole.backend.v2_persistent_catalog_child import _SelectedStaticActions
    from io import StringIO
    download=admitted.root.parent/"UpgradeDownloads";download.mkdir()
    upgrade_path=download/"杭州9号线-升级包.json";upgrade_path.write_bytes(package)
    base_path=download/"杭9原始基础资料.json";base_path.write_bytes(base)
    @contextmanager
    def selected_parent(path):
        assert path==download
        yield SimpleNamespace(canonical_root=path,volume_id=prior.root_volume_id,file_id=path.stat().st_ino.to_bytes(16,"little").hex(),
                              api=admitted.Native(),acl=admitted.Acl())
    monkeypatch.setattr(files,"pin_selected_windows_directory",selected_parent)
    monkeypatch.setattr(bootstrap.IntegerPersistentBootstrapOperator,"_reject_test_promotion",staticmethod(lambda:None))
    monkeypatch.setattr(publisher,"_rename_no_replace",lambda a,b:a.rename(b) if not b.exists() else pytest.fail("overwrite"))
    actions=_SelectedStaticActions(operator=admitted.control.parent,receipt=prior,
        capture=lambda:writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,8)),verify_owner=lambda:True,runtime=owner)
    native_events=[]
    def command(name,**fields):
        output=StringIO()
        message={"command":name,"request_id":"a"*32,"site_id":8,"launch_id":owner.launch_id,**fields}
        assert actions.command(message,site_id=8,launch_id=owner.launch_id,output=output)
        events=[json.loads(line) for line in output.getvalue().splitlines()]
        native_events.extend(events[:-1])
        return events[-1]
    assert command("apply-selected-static-upgrade",preview_id="a"*32)["status"]=="failed"
    preview=command("preview-selected-static-upgrade",path=str(upgrade_path))
    assert preview["status"]=="preview",preview
    assert preview["preview"]["counts"]=={"organizations":1,"devices":1,"management_addresses":2,"ports":1}
    assert command("apply-selected-static-upgrade",preview_id=preview["preview_id"])["status"]=="imported"
    assert command("apply-selected-static-upgrade",preview_id=preview["preview_id"])["status"]=="failed"
    committed_snapshot=writer._static_snapshot(admitted.site)
    committed_static_bytes=(admitted.site.directory/"static.sqlite3").read_bytes()
    committed_receipt=owner.static_receipt
    # Selecting the same file again is an exact read-only no-op. No new
    # preview token, no replay of the consumed approval and no data write.
    duplicate=command("preview-selected-static-upgrade",path=str(upgrade_path))
    assert duplicate["status"]=="unchanged",duplicate
    assert "preview_id" not in duplicate and "preview" not in duplicate
    assert command("apply-selected-static-upgrade",preview_id="a"*32)["status"]=="failed"
    assert writer._static_snapshot(admitted.site)==committed_snapshot and owner.static_receipt==committed_receipt
    assert (admitted.site.directory/"static.sqlite3").read_bytes()==committed_static_bytes
    assert all(p.read_bytes()==value for p,value in before.items())
    output_path=download/"杭州9号线-新版资料.json"
    assert command("export-selected-static-upgrade",base_path=str(base_path),path=str(output_path))["status"]=="saved"
    assert output_path.read_bytes()==package
    # Real publication succeeded but independent readback failed: preserve
    # the exact bytes and classify distinctly from a refused export.
    uncertain_path=download/"uncertain.json"
    readback=publisher.verify_published_static_export
    def fail_final(held,name,raw):
        assert uncertain_path.read_bytes()==raw
        original=held.api.read_snapshot
        def fail(path,length):
            if path==uncertain_path:
                raise OSError("injected upgrade file readback failure")
            return original(path,length)
        with monkeypatch.context() as patch:
            patch.setattr(held.api,"read_snapshot",fail)
            readback(held,name,raw)
    with monkeypatch.context() as patch:
        patch.setattr(publisher,"verify_published_static_export",fail_final)
        assert command("export-selected-static-upgrade",base_path=str(base_path),path=str(uncertain_path))["status"]=="unconfirmed"
    assert uncertain_path.read_bytes()==package
    release_path=download/"uncertain-release.json"
    held_base=files._read_selected
    @contextmanager
    def fail_after_base_release(path, **kwargs):
        with held_base(path, **kwargs) as hold:
            yield hold
        if path==base_path and release_path.exists():
            assert release_path.read_bytes()==package
            raise FileExistsError("injected post-publication base release collision")
    with monkeypatch.context() as patch:
        patch.setattr(files,"_read_selected",fail_after_base_release)
        assert command("export-selected-static-upgrade",base_path=str(base_path),path=str(release_path))["status"]=="unconfirmed"
    assert release_path.read_bytes()==package
    real_rename=publisher._rename_no_replace
    def refuse_existing(a,b):
        if b.exists():
            raise FileExistsError("existing destination must not be replaced")
        return real_rename(a,b)
    with monkeypatch.context() as patch:
        patch.setattr(publisher,"_rename_no_replace",refuse_existing)
        assert command("export-selected-static-upgrade",base_path=str(base_path),path=str(release_path))["status"]=="exists"
    assert release_path.read_bytes()==package
    assert base_path.read_bytes()==base
    assert owner.static_receipt.static_snapshot_sha256==sha256(target).hexdigest()
    reopened=admitted.admission()
    with reopened.hold_site() as (site,_,__):
        with closing(site._open("static")) as db:
            assert db.execute("SELECT device_id,name FROM devices ORDER BY device_id").fetchall()==[(admitted.device,"before"),(new_device,"new switch")]
            assert db.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=88",(peer,generation)).fetchone()==(admitted.device,)
    assert all(p.read_bytes()==value for p,value in before.items())
    with reopened.metadata_writer().open(runtime=reopened) as session:
        with pytest.raises(ValueError,match="exact preceding"):
            session.mutate(lambda site:apply_static_upgrade(site,package,expected_base=reopened.static_receipt.static_snapshot_sha256),managed_transfer=True)
        with pytest.raises(ValueError,match="versioned Static"):
            session.mutate(lambda site:apply_static_upgrade(site,target,expected_base=reopened.static_receipt.static_snapshot_sha256),managed_transfer=True)
    # Version 2 explicitly carries safe labels and retirement, but an exact
    # schema1 envelope is still additive only. All existing source identities
    # and immutable historical records remain associated with the same IDs.
    with closing(source._open("static",writable=True)) as db,db:
        db.execute("UPDATE devices SET name=? WHERE device_id=?",("changed old name",admitted.device))
        db.execute("UPDATE organizations SET name=? WHERE org_id=?",("renamed station",station))
        db.execute("UPDATE site_profile SET display_name=? WHERE site_id=8",("new display name",))
    # A source can perform two individually legal operator changes between
    # the same pair of exported versions: correct a label, then retire it.
    source.save_device("corrected retired switch",kind="switch",org_id=station,device_id=new_device)
    assert source.retire_managed_device(new_device)
    evolved=writer._static_snapshot(source)
    evolved_package=create_static_upgrade(target,evolved,site_id=8)
    assert json.loads(evolved_package)["schema"]==2
    legacy=json.loads(evolved_package);legacy["schema"]=1
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import _canonical
    with reopened.metadata_writer().open(runtime=reopened) as session:
        with pytest.raises(ValueError,match="cannot modify"):
            session.mutate(lambda site:apply_static_upgrade(site,_canonical(legacy),expected_base=reopened.static_receipt.static_snapshot_sha256),managed_transfer=True)
    evolved_path=download/"杭9后续更新.json";evolved_path.write_bytes(evolved_package)
    actions=_SelectedStaticActions(operator=admitted.control.parent,receipt=reopened.static_receipt,
        capture=lambda:writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,8)),verify_owner=lambda:True,runtime=reopened)
    owner=reopened
    preview=command("preview-selected-static-upgrade",path=str(evolved_path))
    assert preview["status"]=="preview",preview
    assert preview["preview"]["counts"]=={"organization_renames":1,"device_renames":2,"device_retirements":1,"site_renames":1}
    assert ["site_renames","test primary","new display name"] in preview["preview"]["review"]
    assert ["device_renames","before","changed old name"] in preview["preview"]["review"]
    assert ["device_renames","new switch","corrected retired switch"] in preview["preview"]["review"]
    assert ["device_retirements","new switch","corrected retired switch"] in preview["preview"]["review"]
    assert command("apply-selected-static-upgrade",preview_id=preview["preview_id"])["status"]=="imported"
    assert command("apply-selected-static-upgrade",preview_id=preview["preview_id"])["status"]=="failed"
    assert native_events[-1]=={"event":"site-label-updated","site_id":"8","launch_id":owner.launch_id,"name":"new display name"}
    assert owner.static_receipt.static_snapshot_sha256==sha256(evolved).hexdigest()
    assert command("preview-selected-static-upgrade",path=str(upgrade_path))["status"]=="failed"
    assert command("preview-selected-static-upgrade",path=str(evolved_path))["status"]=="unchanged"
    again=admitted.admission()
    with again.hold_site() as (site,_,__):
        with closing(site._open("static")) as db:
            assert db.execute("SELECT device_id,name,retired FROM devices ORDER BY device_id").fetchall()==[
                (admitted.device,"changed old name",0),(new_device,"corrected retired switch",1)]
            assert db.execute("SELECT name FROM organizations WHERE org_id=?",(station,)).fetchone()==("renamed station",)
            assert db.execute("SELECT site_id,display_name,line_org_id FROM site_profile").fetchone()==(8,"new display name",admitted.line)
            assert db.execute("SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=88",(peer,generation)).fetchone()==(admitted.device,)
    assert all(p.read_bytes()==value for p,value in before.items())
    # A previously retired device cannot be renamed in a later version.
    bad=json.loads(evolved)
    next(row for row in bad["records"]["devices"] if int(row["device_id"])==new_device)["name"]="unapproved retired rename"
    with pytest.raises(ValueError,match="cannot modify"):
        create_static_upgrade(evolved,_canonical(bad),site_id=8)
    # Bundling a kind change alongside rename and retirement remains forbidden.
    bad=json.loads(evolved)
    next(row for row in bad["records"]["devices"] if int(row["device_id"])==new_device)["kind"]="mr"
    with pytest.raises(ValueError,match="cannot modify"):
        create_static_upgrade(target,_canonical(bad),site_id=8)
    # A different management address or device kind is not a metadata change.
    with closing(source._open("static",writable=True)) as db,db:
        db.execute("UPDATE management_addresses SET address=? WHERE device_id=? AND role='PRIMARY'",("192.0.2.24",new_device))
    with pytest.raises(ValueError,match="cannot modify"):
        create_static_upgrade(evolved,writer._static_snapshot(source),site_id=8)


def test_version_upgrade_respects_hidden_sqlite_highwater_and_rolls_back_all_resources(admitted):
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade,apply_static_upgrade
    from contextlib import closing
    owner=admitted.owner
    base=writer._static_snapshot(admitted.site)
    source_root=admitted.root.parent/"upgrade-source-reservation";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,8,base)
    station=source.register_managed_organization("new station","station",admitted.line)
    device=source.save_device("new switch",kind="switch",org_id=station,primary_address="192.0.2.22")
    package=create_static_upgrade(base,writer._static_snapshot(source),site_id=8)
    # Simulate a previously consumed but absent ID. Snapshot row equality alone
    # cannot authorize reusing sqlite_sequence high-water.
    with closing(admitted.site._open("static",writable=True)) as db,db:
        db.execute("UPDATE sqlite_sequence SET seq=? WHERE name='devices'",(device+1,))
    prior=owner.static_receipt
    with owner.metadata_writer().open(runtime=owner) as session:
        with pytest.raises(ValueError,match="consumed integer ID"):
            session.mutate(lambda site:apply_static_upgrade(site,package,expected_base=prior.static_snapshot_sha256),managed_transfer=True)
    with closing(admitted.site._open("static")) as db:
        assert db.execute("SELECT seq FROM sqlite_sequence WHERE name='devices'").fetchone()==(device+1,)
        assert db.execute("SELECT 1 FROM organizations WHERE org_id=?",(station,)).fetchone() is None
    assert owner.static_receipt==prior
    assert writer._static_snapshot(admitted.site)==base



@pytest.mark.parametrize("history_present",[False,True])
def test_version_upgrade_preserves_org_retirement_identity_and_rejects_prior_history(admitted,history_present):
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade,apply_static_upgrade
    from contextlib import closing
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        seeded=session.mutate(lambda site:site.register_managed_organization("already retired","station",admitted.line))
        session.mutate(lambda site:site.retire_unused_organization(seeded,expected_name="already retired",expected_kind="station",expected_parent_id=admitted.line),organization_retirement=True)
        target_org=session.mutate(lambda site:site.register_managed_organization("to retire","station",admitted.line))
    base=writer._static_snapshot(admitted.site)
    source_root=admitted.root.parent/"source-retirement-upgrade";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,8,base)
    source.retire_unused_organization(target_org,expected_name="to retire",expected_kind="station",expected_parent_id=admitted.line)
    target=writer._static_snapshot(source)
    package=create_static_upgrade(base,target,site_id=8)
    assert json.loads(package)["schema"]==2
    if history_present:
        with closing(admitted.site._open("history",writable=True)) as db,db:
            db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,'before')",(admitted.device,))
    files={p:p.read_bytes() for p in [admitted.site.directory/f"{domain}.sqlite3" for domain in ("dynamic","tasks","history")]}
    prior=owner.static_receipt
    with owner.metadata_writer().open(runtime=owner) as session:
        if history_present:
            with pytest.raises(ValueError):
                session.mutate(lambda site:apply_static_upgrade(site,package,expected_base=prior.static_snapshot_sha256),managed_transfer=True)
        else:
            assert session.mutate(lambda site:apply_static_upgrade(site,package,expected_base=prior.static_snapshot_sha256),managed_transfer=True)=={"organization_retirements":1}
    assert all(p.read_bytes()==data for p,data in files.items())
    restarted=admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with closing(site._open("static")) as db:
            assert db.execute("SELECT org_id FROM organizations WHERE org_id=?",(target_org,)).fetchone()==(target_org,)
            rows=db.execute("SELECT org_id FROM organization_retirements ORDER BY org_id").fetchall()
            assert rows==([(seeded,)] if history_present else [(seeded,),(target_org,)])
    assert writer._static_snapshot(admitted.site)==(base if history_present else target)


def test_version_upgrade_refuses_live_ap_controller_retirement_deletion_and_revival(admitted):
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade
    from contextlib import closing
    root=admitted.root.parent/"unsafe-upgrade-source";root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(root,8,writer._static_snapshot(admitted.site))
    controller=source.save_device("Controller",kind="ac",org_id=admitted.line,primary_address="192.0.2.61")
    ap=source.save_device("FIT AP",kind="fit_ap",org_id=admitted.line,primary_address="192.0.2.62")
    source.enroll_fit_ap(ap,controller)
    empty=source.register_managed_organization("unused", "station", admitted.line)
    base=writer._static_snapshot(source)
    with closing(source._open("static",writable=True)) as db,db:
        db.execute("UPDATE devices SET retired=1 WHERE device_id=?",(controller,))
    with pytest.raises(ValueError,match="current FIT-AP"):
        create_static_upgrade(base,writer._static_snapshot(source),site_id=8)
    with closing(source._open("static",writable=True)) as db,db:
        db.execute("UPDATE devices SET retired=0 WHERE device_id=?",(controller,))
        db.execute("UPDATE devices SET retired=1 WHERE device_id=?",(ap,))
    retired=writer._static_snapshot(source)
    assert json.loads(create_static_upgrade(base,retired,site_id=8))["schema"]==2
    with pytest.raises(ValueError,match="cannot modify"):
        create_static_upgrade(retired,base,site_id=8)
    with closing(source._open("static",writable=True)) as db,db:
        db.execute("DELETE FROM organizations WHERE org_id=?",(empty,))
    with pytest.raises(ValueError,match="cannot omit"):
        create_static_upgrade(retired,writer._static_snapshot(source),site_id=8)


@pytest.mark.parametrize("additive",[False,True])
def test_product_site_rename_formal_scope_duplicate_sibling_and_cold_persistence(admitted,monkeypatch,additive):
    from contextlib import closing
    f=_additive_runtime(admitted,monkeypatch)
    owner=f.owner if additive else admitted.owner
    selected=9 if additive else 8
    sibling=8 if additive else 9
    previous="second site" if additive else "test primary"
    duplicate="test primary" if additive else "second site"
    old=owner.static_receipt
    other_control=admitted.receipt_path if additive else f.control/"catalog-enrollment.json"
    before={p:p.read_bytes() for p in [other_control,admitted.marker if additive else f.marker,f.roster,
        *[p for p in (admitted.root/str(sibling)).rglob("*") if p.is_file()],
        *[admitted.root/str(selected)/f"{domain}.sqlite3" for domain in ("dynamic","tasks","history")]]}
    path="/api/v2/integer/catalog/site-profile/rename"
    params={"site_id":str(selected),"requested_launch_id":owner.launch_id}
    headers={"x-netconsole-session":"a"*32}
    base={"display_name":"Renamed exact site","expected_name":previous,"confirmed":True}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
            runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        from netconsole.backend.v2_product_site_create import verified_product_site_labels
        labels=verified_product_site_labels(owner)
        assert labels=={str(selected):previous,str(sibling):duplicate}
        events=[]
        app.state.publish_site_label=events.append
        assert client.get("/api/v2/integer/ready",headers=headers).json()["site_rename_enabled"]
        assert client.put(path,params=params,json=base).status_code==401
        assert client.put(path,params={**params,"site_id":str(sibling)},headers=headers,json=base).status_code==409
        assert client.put(path,params={**params,"requested_launch_id":"9"*32},headers=headers,json=base).status_code==409
        assert client.put(path,params=params,headers=headers,json={**base,"expected_name":"stale"}).status_code==400
        assert client.put(path,params=params,headers=headers,json={**base,"display_name":duplicate}).status_code==400
        reply=client.put(path,params=params,headers=headers,json=base)
        assert reply.status_code==200,reply.text
        assert reply.json()["display_name"]=="Renamed exact site"
        assert events==["Renamed exact site"]
        assert verified_product_site_labels(owner)=={str(selected):"Renamed exact site",str(sibling):duplicate}
        assert client.put(path,params=params,headers=headers,json=base).status_code==400
        assert client.get("/api/v2/integer/catalog/site-profile",params={"site_id":str(selected)},headers=headers).json()["site_profile"]["display_name"]=="Renamed exact site"
    assert owner.static_receipt!=old
    if additive:
        successor=owner.static_receipt
        f.native.persist_product_native_launch_closed(f.selection,old,f.launch,catalog_successor=successor,runtime_successor=True)
        fresh=f.rotation.rotate_stopped_product_native_launch(f.selection,successor,verified_primary_anchor=f.proof)
        assert f.native.consume_product_native_launch(f.selection,successor)==fresh
        restarted=runtime.ProductRuntimeAdmission(f.selection,successor,fresh,verified_primary_anchor=f.proof)
    else:
        restarted=admitted.admission()
    with restarted.hold_site() as (site,_,__):
        with closing(site._open("static")) as db:
            assert db.execute("SELECT site_id,display_name,line_org_id FROM site_profile").fetchone()==(selected,"Renamed exact site",1)
            assert db.execute("SELECT name FROM organizations WHERE org_id=1").fetchone()==(("second line" if additive else "line"),)
    assert all(p.read_bytes()==data for p,data in before.items())


def test_native_database_health_only_stopped_exact_scope_readonly_with_visible_issues(admitted,monkeypatch):
    from contextlib import closing
    from netconsole.repositories import v2_persistent_site_health as health
    owner=admitted.owner
    path="/api/v2/integer/catalog/site-storage/health"
    params={"site_id":"8","requested_launch_id":owner.launch_id}
    headers={"x-netconsole-session":"a"*32}
    before={p:p.read_bytes() for p in admitted.site.directory.rglob("*") if p.is_file()}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
            runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["site_health_check_enabled"]
        assert client.post(path,params=params,json={"confirmed":True}).status_code==401
        assert client.post(path,params=params,headers=headers,json={"confirmed":False}).status_code==422
        assert client.post(path,params={**params,"site_id":"9"},headers=headers,json={"confirmed":True}).status_code==409
        with owner.hold_site():
            assert client.post(path,params=params,headers=headers,json={"confirmed":True}).status_code==409
        response=client.post(path,params=params,headers=headers,json={"confirmed":True})
        assert response.status_code==200,response.text
        assert response.json()["scope"]=="SQLITE_STRUCTURE_AND_LOCAL_FOREIGN_KEYS_ONLY"
        from datetime import datetime
        from shutil import disk_usage
        observed=response.json()
        assert datetime.fromisoformat(observed["checked_at"]).utcoffset().total_seconds()==0
        assert observed["volume"]["total_bytes"]==disk_usage(admitted.root).total
        assert 0<=observed["volume"]["free_bytes"]<=observed["volume"]["total_bytes"]
        assert response.json()["databases"]==[{"domain":domain,"bytes":(admitted.site.directory/f"{domain}.sqlite3").stat().st_size,"status":"OK"}
            for domain in ("static","dynamic","tasks","history")]
        assert all(p.read_bytes()==data for p,data in before.items())
        # Simulated actively unresolved durable task prevents maintenance even
        # if the actual native OS guard has been released.
        with closing(admitted.site._open("tasks",writable=True)) as db,db:
            db.execute("INSERT INTO tasks(state) VALUES ('DRAIN_UNCONFIRMED')")
        assert client.post(path,params=params,headers=headers,json={"confirmed":True}).status_code==409
        # Separate synthetic corruption: only report the observed local FK issue.
        with closing(admitted.site._open("tasks",writable=True)) as db,db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("UPDATE tasks SET state='COMPLETED',parent_task_id=999999")
        corrupted=(admitted.site.directory/"tasks.sqlite3").read_bytes()
        response=client.post(path,params=params,headers=headers,json={"confirmed":True})
        assert response.status_code==200,response.text
        assert {r["domain"]:r["status"] for r in response.json()["databases"]}=={
            "static":"OK","dynamic":"OK","tasks":"ISSUES","history":"OK"}
        assert (admitted.site.directory/"tasks.sqlite3").read_bytes()==corrupted
        monkeypatch.setattr(health,"_TOTAL_SECONDS",0)
        response=client.post(path,params=params,headers=headers,json={"confirmed":True})
        assert response.status_code==200
        assert all(row["status"]=="TIMEOUT" for row in response.json()["databases"])
        from netconsole.backend import v2_product_site_health
        def unavailable(_path):
            raise OSError("volume query unavailable")
        monkeypatch.setattr(v2_product_site_health,"disk_usage",unavailable)
        response=client.post(path,params=params,headers=headers,json={"confirmed":True})
        assert response.status_code==200 and response.json()["volume"] is None


def test_version_upgrade_site_display_name_requires_exact_sibling_guard(admitted,monkeypatch):
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade,apply_static_upgrade
    from netconsole.backend.v2_product_site_create import hold_other_site_labels
    from contextlib import closing
    f=_additive_runtime(admitted,monkeypatch)
    owner=f.owner
    selected=foundation.PersistentIntegerSite(admitted.root,9)
    base=writer._static_snapshot(selected)
    source_root=admitted.root.parent/"name-upgrade-source";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,9,base)
    source.rename_site_profile("test primary",expected_name="second site")
    package=create_static_upgrade(base,writer._static_snapshot(source),site_id=9)
    prior=owner.static_receipt
    with owner.metadata_writer().open(runtime=owner) as session:
        with pytest.raises(PermissionError,match="sibling name guard"):
            session.mutate(lambda site:apply_static_upgrade(site,package,expected_base=prior.static_snapshot_sha256),managed_transfer=True)
        with pytest.raises(ValueError,match="name already exists"):
            session.mutate(lambda site:apply_static_upgrade(site,package,expected_base=prior.static_snapshot_sha256,
                site_label_guard=lambda name:hold_other_site_labels(owner,name)),managed_transfer=True)
    assert owner.static_receipt==prior and writer._static_snapshot(selected)==base
    # Actual source cannot replace the line organization identity.
    other=source.register_organization("Second line",kind="line")
    with closing(source._open("static",writable=True)) as db,db:
        db.execute("UPDATE site_profile SET line_org_id=? WHERE site_id=9",(other,))
    with pytest.raises(ValueError):
        create_static_upgrade(base,writer._static_snapshot(source),site_id=9)


@pytest.mark.parametrize("local_conflict",[False,True])
def test_version_upgrade_confirmed_existing_device_archive_exact_base_and_history(admitted,monkeypatch,local_conflict):
    from contextlib import closing
    from io import StringIO
    from netconsole.repositories import v2_persistent_device_metadata as metadata
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade,apply_static_upgrade,_canonical
    from netconsole.application.rail_transit import v2_static_catalog_selected as files
    from netconsole.backend.v2_persistent_catalog_child import _SelectedStaticActions
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        other=session.mutate(lambda site:site.save_device("Existing other switch",kind="switch",org_id=admitted.line,primary_address="192.0.2.221"))
        first=session.mutate(lambda site:metadata.write_device_metadata(site,admitted.device,vendor="Old vendor",model="M",serial="S",
            expected_updated_at_ns=None),device_metadata=True)
    with closing(admitted.site._open("history",writable=True)) as db,db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,'prior')",(admitted.device,))
    raw_path=admitted.site.directory/"raw"/"former.raw";raw_path.write_bytes(b"original data")
    retained={p:p.read_bytes() for p in [raw_path,*[admitted.site.directory/f"{domain}.sqlite3" for domain in ("dynamic","tasks","history")]]}
    base=writer._static_snapshot(admitted.site)
    source_root=admitted.root.parent/"archive-upgrade-source";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,8,base)
    monkeypatch.setattr(metadata,"time_ns",lambda:first.updated_at_ns+100)
    metadata.write_device_metadata(source,admitted.device,vendor="New vendor",model="M2",serial=None,expected_updated_at_ns=first.updated_at_ns)
    metadata.write_device_metadata(source,other,vendor="Independent new",model=None,serial=None,expected_updated_at_ns=None)
    target=writer._static_snapshot(source)
    package=create_static_upgrade(base,target,site_id=8)
    assert json.loads(package)["schema"]==2
    if local_conflict:
        monkeypatch.setattr(metadata,"time_ns",lambda:first.updated_at_ns+1)
        # Even though the incoming source timestamp is newer, independent
        # confirmation on the receiving site wins: exact common base is gone.
        with owner.metadata_writer().open(runtime=owner) as session:
            local=session.mutate(lambda site:metadata.write_device_metadata(site,admitted.device,vendor="Local confirmed",model="M",serial="S",
                expected_updated_at_ns=first.updated_at_ns),device_metadata=True)
        assert local.updated_at_ns < first.updated_at_ns+100
    else:
        old=json.loads(package);old["schema"]=1
        with owner.metadata_writer().open(runtime=owner) as session:
            with pytest.raises(ValueError):
                session.mutate(lambda site:apply_static_upgrade(site,_canonical(old),expected_base=owner.static_receipt.static_snapshot_sha256),managed_transfer=True)
    current=writer._static_snapshot(admitted.site)
    prior=owner.static_receipt
    download=admitted.root.parent/"archive-upgrade-download";download.mkdir()
    selected=download/"archive-upgrade.json";selected.write_bytes(package)
    @contextmanager
    def selected_parent(path):
        assert path==download
        yield SimpleNamespace(canonical_root=path,volume_id=prior.root_volume_id,file_id=path.stat().st_ino.to_bytes(16,"little").hex(),
                              api=admitted.Native(),acl=admitted.Acl())
    monkeypatch.setattr(files,"pin_selected_windows_directory",selected_parent)
    actions=_SelectedStaticActions(operator=admitted.control.parent,receipt=prior,
        capture=lambda:writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,8)),verify_owner=lambda:True,runtime=owner)
    def command(name,**fields):
        output=StringIO()
        message={"command":name,"request_id":"a"*32,"site_id":8,"launch_id":owner.launch_id,**fields}
        assert actions.command(message,site_id=8,launch_id=owner.launch_id,output=output)
        return json.loads(output.getvalue())
    preview=command("preview-selected-static-upgrade",path=str(selected))
    if local_conflict:
        assert preview["status"]=="failed"
        assert owner.static_receipt==prior and writer._static_snapshot(admitted.site)==current
    else:
        assert preview["status"]=="preview",preview
        assert preview["preview"]["counts"]=={"device_metadata_confirmations":1,"device_metadata_updates":1}
        assert any("Old vendor" in row[2] and "New vendor" in row[2] for row in preview["preview"]["review"])
        assert command("apply-selected-static-upgrade",preview_id=preview["preview_id"])["status"]=="imported"
        assert command("apply-selected-static-upgrade",preview_id=preview["preview_id"])["status"]=="failed"
        assert owner.static_receipt.static_snapshot_sha256==sha256(target).hexdigest()
        reopened=admitted.admission()
        with reopened.hold_site() as (site,_,__):
            with closing(site._open("static")) as db:
                assert db.execute("SELECT device_id,vendor,model,serial,source FROM device_metadata ORDER BY device_id").fetchall()==[
                    (admitted.device,"New vendor","M2",None,"USER_CONFIRMED"),(other,"Independent new",None,None,"USER_CONFIRMED")]
    assert all(path.read_bytes()==value for path,value in retained.items())
    # Existing retired device metadata cannot be changed in the same package.
    with closing(source._open("static",writable=True)) as db,db:
        db.execute("UPDATE devices SET retired=1 WHERE device_id=?",(admitted.device,))
    with pytest.raises(ValueError,match="active exact existing"):
        create_static_upgrade(base,writer._static_snapshot(source),site_id=8)


@pytest.mark.parametrize("conflict",[False,True])
def test_version_upgrade_first_confirmed_existing_ap_associations(admitted,monkeypatch,conflict):
    from contextlib import closing
    from io import StringIO
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade,apply_static_upgrade,_canonical
    from netconsole.application.rail_transit import v2_static_catalog_selected as files
    from netconsole.backend.v2_persistent_catalog_child import _SelectedStaticActions
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        ac=session.mutate(lambda site:site.save_device("Controller",kind="ac",org_id=admitted.line,primary_address="192.0.2.215"))
        other=session.mutate(lambda site:site.save_device("Other controller",kind="ac",org_id=admitted.line,primary_address="192.0.2.216"))
        ap=session.mutate(lambda site:site.save_device("Previously unmatched AP",kind="fit_ap",org_id=admitted.line))
        first=session.mutate(lambda site:site.register_managed_organization("First","station",admitted.line))
        second=session.mutate(lambda site:site.register_managed_organization("Second","station",admitted.line))
        segment=session.mutate(lambda site:site.register_rail_segment(first,second,"UP"))
        another=session.mutate(lambda site:site.register_rail_segment(second,first,"DOWN"))
    with closing(admitted.site._open("history",writable=True)) as db,db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,'prior')",(ap,))
    raw_path=admitted.site.directory/"raw"/"former.raw";raw_path.write_bytes(b"original data")
    retained={p:p.read_bytes() for p in [raw_path,*[admitted.site.directory/f"{domain}.sqlite3" for domain in ("dynamic","tasks","history")]]}
    base=writer._static_snapshot(admitted.site)
    source_root=admitted.root.parent/"first-association-source";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,8,base)
    source.enroll_fit_ap(ap,ac)
    source.assign_fit_ap_segment(ap,segment)
    target=writer._static_snapshot(source)
    package=create_static_upgrade(base,target,site_id=8)
    assert json.loads(package)["schema"]==2
    if conflict:
        with owner.metadata_writer().open(runtime=owner) as session:
            session.mutate(lambda site:site.enroll_fit_ap(ap,other))
    else:
        old=json.loads(package);old["schema"]=1
        with owner.metadata_writer().open(runtime=owner) as session:
            with pytest.raises(ValueError,match="no preceding association"):
                session.mutate(lambda site:apply_static_upgrade(site,_canonical(old),expected_base=owner.static_receipt.static_snapshot_sha256),managed_transfer=True)
    current=writer._static_snapshot(admitted.site);prior=owner.static_receipt
    download=admitted.root.parent/"association-download";download.mkdir()
    selected=download/"association-upgrade.json";selected.write_bytes(package)
    @contextmanager
    def selected_parent(path):
        assert path==download
        yield SimpleNamespace(canonical_root=path,volume_id=prior.root_volume_id,file_id=path.stat().st_ino.to_bytes(16,"little").hex(),
                              api=admitted.Native(),acl=admitted.Acl())
    monkeypatch.setattr(files,"pin_selected_windows_directory",selected_parent)
    actions=_SelectedStaticActions(operator=admitted.control.parent,receipt=prior,
        capture=lambda:writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,8)),verify_owner=lambda:True,runtime=owner)
    def command(name,**fields):
        output=StringIO()
        message={"command":name,"request_id":"a"*32,"site_id":8,"launch_id":owner.launch_id,**fields}
        assert actions.command(message,site_id=8,launch_id=owner.launch_id,output=output)
        return json.loads(output.getvalue())
    preview=command("preview-selected-static-upgrade",path=str(selected))
    if conflict:
        assert preview["status"]=="failed"
        assert owner.static_receipt==prior and writer._static_snapshot(admitted.site)==current
    else:
        assert preview["status"]=="preview",preview
        assert preview["preview"]["counts"]=={"fit_ap_ac_confirmations":1,"fit_ap_segment_confirmations":1}
        assert preview["preview"]["review"]==[["fit_ap_ac_confirmations","Previously unmatched AP","Controller"],
            ["fit_ap_segment_confirmations","Previously unmatched AP","First → Second UP"]]
        assert command("apply-selected-static-upgrade",preview_id=preview["preview_id"])["status"]=="imported"
        assert command("apply-selected-static-upgrade",preview_id=preview["preview_id"])["status"]=="failed"
        assert owner.static_receipt.static_snapshot_sha256==sha256(target).hexdigest()
        reopened=admitted.admission()
        with reopened.hold_site() as (site,_,__):
            with closing(site._open("static")) as db:
                assert db.execute("SELECT fit_ap_id,ac_id FROM fit_ap_ac").fetchall()==[(ap,ac)]
                assert db.execute("SELECT fit_ap_id,segment_id FROM fit_ap_segments").fetchall()==[(ap,segment)]
    assert all(path.read_bytes()==value for path,value in retained.items())
    source.assign_fit_ap_segment(ap,another)
    with pytest.raises(ValueError,match="no preceding association"):
        create_static_upgrade(target,writer._static_snapshot(source),site_id=8)
    with closing(source._open("static",writable=True)) as db,db:
        db.execute("UPDATE fit_ap_ac SET ac_id=? WHERE fit_ap_id=?",(other,ap))
        db.execute("DELETE FROM fit_ap_segments WHERE segment_id=?",(another,))
    with pytest.raises(ValueError,match="cannot modify"):
        create_static_upgrade(target,writer._static_snapshot(source),site_id=8)
    with closing(source._open("static",writable=True)) as db,db:
        db.execute("UPDATE devices SET retired=1 WHERE device_id=?",(ap,))
    with pytest.raises(ValueError,match="active existing"):
        create_static_upgrade(base,writer._static_snapshot(source),site_id=8)


@pytest.mark.parametrize("consumed",[False,True])
def test_version_upgrade_fills_missing_management_roles_without_reuse_or_history_changes(admitted,consumed):
    from contextlib import closing
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade,apply_static_upgrade
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        backup_only=session.mutate(lambda site:site.save_device("Backup-only device",kind="other",org_id=None,
                                                               primary_address=None,backup_address="192.0.2.57"))
    with closing(admitted.site._open("history",writable=True)) as db,db:
        db.execute("INSERT INTO device_events(device_id,session_id,observed_at_ns,event_kind) VALUES (?,1,123,'prior')",(backup_only,))
    before={p:p.read_bytes() for p in [admitted.site.directory/f"{domain}.sqlite3" for domain in ("dynamic","tasks","history")]}
    base=writer._static_snapshot(admitted.site)
    source_root=admitted.root.parent/"management-upgrade-source";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,8,base)
    backup=source.register_management_address(admitted.device,"BACKUP","192.0.2.2")
    primary=source.register_management_address(backup_only,"PRIMARY","192.0.2.58")
    target=writer._static_snapshot(source)
    package=create_static_upgrade(base,target,site_id=8)
    assert json.loads(package)["schema"]==1  # Already supported, no new format required.
    prior=owner.static_receipt
    if consumed:
        with closing(admitted.site._open("static",writable=True)) as db,db:
            db.execute("UPDATE sqlite_sequence SET seq=? WHERE name='management_addresses'",(primary,))
    with owner.metadata_writer().open(runtime=owner) as session:
        if consumed:
            with pytest.raises(ValueError,match="consumed integer ID"):
                session.mutate(lambda site:apply_static_upgrade(site,package,expected_base=prior.static_snapshot_sha256),managed_transfer=True)
        else:
            assert session.mutate(lambda site:apply_static_upgrade(site,package,expected_base=prior.static_snapshot_sha256),managed_transfer=True)=={"management_addresses":2}
    reopened=admitted.admission()
    with reopened.hold_site() as (site,_,__):
        with closing(site._open("static")) as db:
            actual=db.execute("SELECT address_id,device_id,role,address FROM management_addresses ORDER BY address_id").fetchall()
    expected=[(1,admitted.device,"PRIMARY","192.0.2.1"),(2,backup_only,"BACKUP","192.0.2.57")]
    assert backup==3 and primary==4
    assert actual==(expected if consumed else [*expected,(backup,admitted.device,"BACKUP","192.0.2.2"),(primary,backup_only,"PRIMARY","192.0.2.58")])
    assert all(p.read_bytes()==data for p,data in before.items())
    assert writer._static_snapshot(admitted.site)==(base if consumed else target)
    with closing(source._open("static",writable=True)) as db,db:
        db.execute("UPDATE management_addresses SET address='192.0.2.99' WHERE address_id=1")
    with pytest.raises(ValueError,match="cannot modify"):
        create_static_upgrade(target,writer._static_snapshot(source),site_id=8)


def test_version_upgrade_committed_native_publication_failure_is_unconfirmed_not_retryable(admitted,monkeypatch):
    from io import StringIO
    from netconsole.application.rail_transit.v2_static_catalog_upgrade import create_static_upgrade
    from netconsole.application.rail_transit import v2_static_catalog_selected as files
    from netconsole.backend.v2_persistent_catalog_child import _SelectedStaticActions
    owner=admitted.owner
    prior=owner.static_receipt
    base=writer._static_snapshot(admitted.site)
    source_root=admitted.root.parent/"unconfirmed-upgrade-source";source_root.mkdir()
    source=foundation.initialize_integer_site_from_snapshot(source_root,8,base)
    source.register_managed_organization("Actually committed","station",admitted.line)
    target=writer._static_snapshot(source)
    package=create_static_upgrade(base,target,site_id=8)
    download=admitted.root.parent/"uncertain-download";download.mkdir()
    selected=download/"upgrade.json";selected.write_bytes(package)
    @contextmanager
    def selected_parent(path):
        assert path==download
        yield SimpleNamespace(canonical_root=path,volume_id=prior.root_volume_id,file_id=path.stat().st_ino.to_bytes(16,"little").hex(),
                              api=admitted.Native(),acl=admitted.Acl())
    monkeypatch.setattr(files,"pin_selected_windows_directory",selected_parent)
    actions=_SelectedStaticActions(operator=admitted.control.parent,receipt=prior,
        capture=lambda:writer._static_snapshot(foundation.PersistentIntegerSite(admitted.root,8)),verify_owner=lambda:True,runtime=owner)
    def command(name,**fields):
        output=StringIO()
        assert actions.command({"command":name,"request_id":"a"*32,"site_id":8,"launch_id":owner.launch_id,**fields},
                               site_id=8,launch_id=owner.launch_id,output=output)
        return json.loads(output.getvalue())
    preview=command("preview-selected-static-upgrade",path=str(selected))
    assert preview["status"]=="preview"
    def fail(*args):
        assert writer._static_snapshot(admitted.site)==target  # DB really committed.
        raise OSError("injected marker publication failure")
    monkeypatch.setattr(writer.PersistentCatalogWriteSession,"_publish_generation",fail)
    assert command("apply-selected-static-upgrade",preview_id=preview["preview_id"])["status"]=="unconfirmed"
    assert writer._static_snapshot(admitted.site)==target
    assert json.loads(admitted.marker.read_bytes())["state"]=="INCOMPLETE"
    assert owner.static_receipt==prior
    assert command("apply-selected-static-upgrade",preview_id=preview["preview_id"])["status"]=="failed"
    assert selected.read_bytes()==package


@pytest.mark.parametrize("damage", [None, "static-version", "history-version", "tasks-site", "dynamic-domain", "static-duplicate"])
def test_writer_guard_preflights_four_stores_read_only(monkeypatch, damage):
    import sqlite3

    domains = ("static", "dynamic", "tasks", "history")
    directory = Path(__file__).resolve().parent / "inert-writer-fixture" / "8"
    events, connections = [], []
    connect = sqlite3.connect
    owner = runtime.ProductRuntimeAdmission.__new__(runtime.ProductRuntimeAdmission)
    owner.enrollment = SimpleNamespace(root=directory.parent, site_id=8)
    owner.pins = SimpleNamespace(reservation=SimpleNamespace(guard_file_id="0" * 32))
    owner._check_root = lambda _: events.append("root-checked")
    owner._check_receipt = lambda: events.append("receipt-checked")

    @contextmanager
    def hold_identity(*, verify_exit):
        assert verify_exit is False
        events.append("files-pinned")
        try:
            yield
        finally:
            events.append("files-released")

    def pin_guard(path, held, **kwargs):
        assert path == directory / runtime._GUARD
        assert kwargs == dict(directory=False, read_control=True, raw_writer=True)
        events.append("guard-held")
        held.callback(events.append, "guard-released")
        return object(), SimpleNamespace(volume=1, file_id=bytes(16))

    @contextmanager
    def pin_root(path):
        assert path == directory.parent
        yield SimpleNamespace(
            api=SimpleNamespace(open_checked=pin_guard, snapshot_length=lambda *_: 0),
            acl=SimpleNamespace(check=lambda *_a, **_k: None), volume_id="0000000000000001",
        )

    def read_only(database, **kwargs):
        assert kwargs == {"uri": True}
        assert events[-1] in ("receipt-checked", *domains)
        name, = [name for name in domains if database == (directory / f"{name}.sqlite3").as_uri() + "?mode=ro"]
        events.append(name)
        reader = connect(":memory:")
        connections.append(reader)
        reader.execute("CREATE TABLE site_meta(site_id INTEGER, domain TEXT, version INTEGER)")
        site_id = 9 if damage == "tasks-site" and name == "tasks" else 8
        domain = "history" if damage == "dynamic-domain" and name == "dynamic" else name
        version = 4 if damage == f"{name}-version" else foundation._SCHEMA_VERSION
        row = (site_id, domain, version)
        reader.execute("INSERT INTO site_meta VALUES (?,?,?)", row)
        if damage == "static-duplicate" and name == "static":
            reader.execute("INSERT INTO site_meta VALUES (?,?,?)", row)
        reader.commit()

        def no_writes(action, *_):
            assert action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_PRAGMA)
            return sqlite3.SQLITE_OK

        reader.set_authorizer(no_writes)
        return reader

    owner.hold_identity = hold_identity
    monkeypatch.setattr(runtime, "pin_persistent_windows_root", pin_root)
    monkeypatch.setattr(runtime, "_pin_raw_object", lambda *_a, **_k: None)
    monkeypatch.setattr(repo_catalog, "_no_live_journals", lambda _: None)
    monkeypatch.setattr(sqlite3, "connect", read_only)
    try:
        if damage is None:
            with owner.hold_static_mutation():
                assert events[-4:] == list(domains)
        else:
            with pytest.raises(ValueError, match="database identity mismatch"):
                with owner.hold_static_mutation():
                    pytest.fail("writer scope yielded before four-store preflight")
            failed_domain = damage.split("-")[0]
            assert [event for event in events if event in domains] == list(domains[:domains.index(failed_domain) + 1])
        assert events[-2:] == ["guard-released", "files-released"]
        for reader in connections:
            with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
                reader.execute("SELECT 1")
    finally:
        for reader in connections:
            reader.close()
