from contextlib import closing, contextmanager
from hashlib import sha256
import json

from fastapi.testclient import TestClient
import pytest

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.repositories import v2_integer_foundation
from test_v2_runtime_metadata_write import admitted  # noqa:F401

def test_native_port_registration_rejects_alias_and_stale_identity_preserves_old_ports(admitted):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as w:
        prior=w.mutate(lambda s:s.register_port(admitted.device,"GE1/0/1"))
    path=f"/api/v2/integer/catalog/devices/{admitted.device}/ports"
    scope={"site_id":"8","requested_launch_id":owner.launch_id};headers={"x-netconsole-session":"a"*32}
    values={"device_name":"before","device_kind":"switch","expected_org_id":str(admitted.line),"port_name":"GE1/0/2"}
    other={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p.name!="static.sqlite3"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        assert c.get("/api/v2/integer/ready",headers=headers).json()["device_port_create_enabled"]
        assert c.post(path,params=scope,json=values).status_code==401
        assert c.post(path,params=scope|{"requested_launch_id":"b"*32},headers=headers,json=values).status_code==409
        assert c.post(path,params=scope,headers=headers,json=values|{"device_name":"stale"}).status_code==409
        assert c.post(path,params=scope,headers=headers,json=values|{"port_name":"GigabitEthernet1/0/1"}).status_code==409
        result=c.post(path,params=scope,headers=headers,json=values);assert result.status_code==200,result.text
        port=result.json()["port_id"]
        assert port!=prior and result.json()["name"]=="GE1/0/2"
        assert c.post(path,params=scope,headers=headers,json=values).status_code==409
    restarted=admitted.admission()
    with restarted.hold_site() as (s,_,__):
        with closing(s._open("static")) as db:
            assert db.execute("SELECT port_id,device_id,name FROM ports ORDER BY port_id").fetchall()==[(prior,admitted.device,"GE1/0/1"),(port,admitted.device,"GE1/0/2")]
    assert all(p.read_bytes()==raw for p,raw in other.items())


def test_native_port_batch_all_or_nothing_and_restart(admitted):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as w:
        prior=w.mutate(lambda s:s.register_port(admitted.device,"GE1/0/1"))
    path=f"/api/v2/integer/catalog/devices/{admitted.device}/ports/batch"
    scope={"site_id":"8","requested_launch_id":owner.launch_id};headers={"x-netconsole-session":"a"*32}
    values={"device_name":"before","device_kind":"switch","expected_org_id":str(admitted.line),"port_names":["GE1/0/2","XGE1/0/3"]}
    other={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p.name!="static.sqlite3"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        assert c.get("/api/v2/integer/ready",headers=headers).json()["device_port_batch_create_enabled"]
        assert c.post(path,params=scope,json=values).status_code==401
        assert c.post(path,params=scope,headers=headers,json=values|{"port_names":["GE1/0/2","GigabitEthernet1/0/2"]}).status_code==409
        assert c.post(path,params=scope,headers=headers,json=values|{"port_names":["GE1/0/2","GigabitEthernet1/0/1"]}).status_code==409
        assert c.post(path,params=scope,headers=headers,json=values|{"port_names":[f"GE1/0/{i}" for i in range(101)]}).status_code==400
        assert c.post(path,params=scope,headers=headers,json=values|{"device_name":"stale"}).status_code==409
        result=c.post(path,params=scope,headers=headers,json=values);assert result.status_code==200,result.text
        ports=result.json()["ports"]
        assert [r["name"] for r in ports]==values["port_names"]
        assert len({prior,*[r["port_id"] for r in ports]})==3
        assert c.post(path,params=scope,headers=headers,json=values).status_code==409
    restarted=admitted.admission()
    with restarted.hold_site() as (s,_,__):
        with closing(s._open("static")) as db:
            assert db.execute("SELECT port_id,device_id,name FROM ports ORDER BY port_id").fetchall()==[(prior,admitted.device,"GE1/0/1"),*[(r["port_id"],admitted.device,r["name"]) for r in ports]]
    assert all(p.read_bytes()==raw for p,raw in other.items())


def test_native_ports_reject_full_name_and_short_name_for_the_same_high_speed_port(admitted):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        second_device = writer.mutate(lambda site: site.register_device("second", kind="switch", org_id=admitted.line))
    path = f"/api/v2/integer/catalog/devices/{admitted.device}/ports"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    values = {"device_name": "before", "device_kind": "switch", "expected_org_id": str(admitted.line)}
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        original = client.post(path, params=scope, headers=headers,
                               json=values | {"port_name": "HundredGigE1/0/4"})
        assert original.status_code == 200, original.text

        for port_name in ("100GE1/0/4", "100GE 1/0/4", "HundredGigE 1/0/4"):
            alias = client.post(path, params=scope, headers=headers, json=values | {"port_name": port_name})
            assert alias.status_code == 409, alias.text
        for port_names in (
            ["100GE1/0/5", "100ge  1/0/4"],
            ["FortyGigE1/0/4", "40GE 1/0/4"],
            ["25GE 1/0/2", "Twenty-FiveGigE 1/0/2"],
        ):
            duplicate = client.post(path + "/batch", params=scope, headers=headers,
                                    json=values | {"port_names": port_names})
            assert duplicate.status_code == 409, duplicate.text

        distinct = client.post(path + "/batch", params=scope, headers=headers,
                               json=values | {"port_names": ["100GE1/0/5", "40GE 1/0/4", "25GE 1/0/2"]})
        assert distinct.status_code == 200, distinct.text
        for port_name in ("40GE1/0/4", "Twenty-FiveGigE1/0/2"):
            alias = client.post(path, params=scope, headers=headers, json=values | {"port_name": port_name})
            assert alias.status_code == 409, alias.text
        independent = client.post(f"/api/v2/integer/catalog/devices/{second_device}/ports", params=scope,
                                  headers=headers, json=values | {"device_name": "second", "port_name": "100GE1/0/4"})
        assert independent.status_code == 200, independent.text

    restarted = admitted.admission()
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        expected = [original.json(), *distinct.json()["ports"]]
        assert db.execute("SELECT port_id,name FROM ports WHERE device_id=? ORDER BY port_id",
                          (admitted.device,)).fetchall() == [(row["port_id"], row["name"]) for row in expected]


@pytest.mark.parametrize("suffix, selection", [
    ("", {"port_name": "GE1/0/2"}),
    ("/batch", {"port_names": ["GE1/0/2", "XGE1/0/3"]}),
])
@pytest.mark.parametrize("capacity", ["_STATIC_EXPORT_BYTES", "_STATIC_EXPORT_LIMIT"])
def test_native_port_registration_rejects_snapshot_capacity_before_commit(admitted, monkeypatch, suffix, selection, capacity):
    owner = admitted.owner
    with owner.metadata_writer().open(runtime=owner) as writer:
        prior = writer.mutate(lambda site: site.register_port(admitted.device, "GE1/0/1"))
    before_snapshot = admitted.site._export_complete_static_snapshot()
    before_receipt = owner.static_receipt
    files = [*admitted.site.directory.glob("*.sqlite3"), admitted.marker, admitted.receipt_path]
    before = {path: path.read_bytes() for path in files}
    assert len(before) == 6
    rows = json.loads(before_snapshot)["records"]
    limit = len(before_snapshot) if capacity == "_STATIC_EXPORT_BYTES" else sum(map(len, rows.values()))
    path = f"/api/v2/integer/catalog/devices/{admitted.device}/ports{suffix}"
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    values = {"device_name": "before", "device_kind": "switch", "expected_org_id": str(admitted.line), **selection}
    previous_ports = [{"port_id": prior, "device_id": admitted.device, "name": "GE1/0/1"}]
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        with monkeypatch.context() as limits:
            limits.setattr(v2_integer_foundation, capacity, limit)
            rejected = client.post(path, params=scope, headers=headers, json=values)
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["detail"]["code"] == "STATIC_SNAPSHOT_CAPACITY_EXCEEDED", rejected.text
            assert rejected.headers["cache-control"] == "no-store"
            assert json.loads(admitted.marker.read_bytes())["state"] == "READY"
            assert all(path.read_bytes() == raw for path, raw in before.items())
            assert owner.static_receipt == before_receipt
            assert admitted.admission().static_receipt == before_receipt
            assert json.loads(admitted.site._export_complete_static_snapshot())["records"]["ports"] == previous_ports

        saved = client.post(path, params=scope, headers=headers, json=values)
        assert saved.status_code == 200, saved.text
        result = saved.json()
        ports = result["ports"] if suffix else [{"port_id": result["port_id"], "name": result["name"]}]
        assert len({prior, *(port["port_id"] for port in ports)}) == 1 + len(ports)
        assert all(type(port["port_id"]) is int and port["port_id"] > 0 for port in ports)

    assert all(path.read_bytes() == raw for path, raw in before.items() if path.name in {
        "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3",
    })
    reopened = ProductRuntimeAdmission(admitted.selection, admitted.admission().static_receipt, "b" * 32)
    assert reopened.static_receipt.static_snapshot_sha256 != before_receipt.static_snapshot_sha256
    with catalog.open_v2_persistent_catalog(
        reopened.enrollment, session_token="a" * 32, launch_id=reopened.launch_id,
        runtime_admission=reopened, live_static_enrollment=reopened.live_static_enrollment,
    ) as app, TestClient(app) as client:
        snapshot = client.get("/api/v2/integer/static-snapshot", params={"site_id": "8"}, headers=headers)
        assert snapshot.status_code == 200, snapshot.text
        assert snapshot.json()["records"]["ports"] == previous_ports + [
            {**port, "device_id": admitted.device} for port in ports
        ]
        assert client.post(path, params=scope, headers=headers, json=values).status_code == 409
        assert client.post(path, params=scope | {"site_id": "9", "requested_launch_id": reopened.launch_id},
                           headers=headers, json=values).status_code == 409


def test_port_registered_through_catalog_allows_native_switch_collection_after_cold_reopen(admitted, monkeypatch):
    from netconsole.application.rail_transit import v2_persistent_switch_port_capture as capture
    from netconsole.application.rail_transit import v2_persistent_switch_ports as ports
    from netconsole.backend import v2_product_local_source as local_source
    from netconsole.backend import v2_product_runtime_admission as runtime
    from netconsole.backend import v2_product_switch_ports_approval as approval
    from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence, read_collection_task
    from netconsole.repositories.v2_persistent_switch_ports import read_switch_port_facts
    from test_v2_persistent_switch_ports import _INTERFACE, _LLDP, _OPTICAL

    owner = admitted.owner
    headers = {"x-netconsole-session": "a" * 32}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    device_path = f"/api/v2/integer/catalog/devices/{admitted.device}"
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        metadata = client.put(device_path + "/archive-metadata", params=scope, headers=headers, json={
            "vendor": "H3C", "model": None, "serial": None, "expected_updated_at_ns": None,
        })
        assert metadata.status_code == 200, metadata.text
        registered = client.post(device_path + "/ports", params=scope, headers=headers, json={
            "device_name": "before", "device_kind": "switch", "expected_org_id": str(admitted.line),
            "port_name": "GE1/0/1",
        })
        assert registered.status_code == 200, registered.text

    def write_marker(path, data):
        path.write_bytes(data)

    for module in (runtime, local_source):
        monkeypatch.setattr(module, "_write_marker_handle", write_marker)
    for module in (approval, capture):
        monkeypatch.setattr(module, "pin_persistent_windows_root", runtime.pin_persistent_windows_root)
    for module in (ports, capture):
        monkeypatch.setattr(module, "runtime_mode", lambda: RuntimeMode.DESKTOP)
    publish = capture._publish_approved_empty_pair
    monkeypatch.setattr(capture, "_publish_approved_empty_pair", lambda *args, **kwargs: publish(
        *args, **kwargs, write_and_flush=write_marker,
    ))
    replies = dict(zip(ports._COMMANDS, (_INTERFACE, _LLDP, _OPTICAL), strict=True))

    class Host:
        host = "192.0.2.1"

        def send_command_timing(self, command, **_kwargs):
            return replies[command]

    @contextmanager
    def open_session(slot, *, credential_provider, vendor, **_kwargs):
        assert vendor == "H3C" and slot.approved_address == Host.host
        assert credential_provider(slot).slot == slot
        yield Host()

    monkeypatch.setattr(approval, "open_native_switch_ssh_session", open_session)
    reopened = ProductRuntimeAdmission(admitted.selection, admitted.admission().static_receipt, "b" * 32)
    with reopened.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT port_id FROM ports WHERE device_id=? AND name=?", (admitted.device, "GE1/0/1")).fetchone() == (
            registered.json()["port_id"],
        )
        address, = db.execute("SELECT address_id FROM management_addresses WHERE device_id=?", (admitted.device,)).fetchone()
    reopened.register_local_source(admitted.device, address)
    budget = ResourceBudget()
    coordinator = ProductRuntimeSwitchPortCoordinator(
        reopened, "SWITCH_PORT_INVENTORY", budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    request_id = "c" * 32
    selected = coordinator.prepare(admitted.device, address, request_id)
    assert (selected["role"], selected["address"]) == ("PRIMARY", Host.host)
    coordinator.provide(request_id, selected, 22, "fixture", "synthetic")
    path = "/api/v2/integer/catalog/switch-port-inventory"
    params = {**scope, "requested_launch_id": reopened.launch_id,
              "device_id": str(admitted.device), "address_id": str(address)}
    with catalog.open_v2_persistent_catalog(
        reopened.enrollment, session_token="a" * 32, launch_id=reopened.launch_id, runtime_admission=reopened,
        live_static_enrollment=reopened.live_static_enrollment, runtime_finite_owners={"SWITCH_PORT_INVENTORY": coordinator},
    ) as app, TestClient(app) as client:
        result = client.post(path + "/collect", params=params, headers=headers | {"x-netconsole-switch-port-request": request_id})
        assert result.status_code == 200 and result.json()["status"] == "observed", result.text
        task_id = int(result.json()["task_id"])
        current = client.get(path, params=params, headers=headers)
        assert current.status_code == 200 and current.json()["status"] == "observed", current.text
        assert any(row["interface_name"] == "GigabitEthernet1/0/1" for row in current.json()["items"])
    with reopened.hold_site() as (site, _, __):
        task = read_collection_task(site, task_id)
        history, payload, receipt = read_collection_raw_evidence(site, task_id)
        facts = read_switch_port_facts(site, task_id=task_id)
    assert (task.state, task.outcome, history.role) == ("COMPLETED", "OBSERVED", "PRIMARY")
    assert (history.device_id, history.address_id, history.session_id) == (admitted.device, address, task.session_id)
    assert payload and sha256(receipt).hexdigest() == history.raw_receipt_sha256
    assert (facts["device_id"], facts["address_id"], facts["session_id"]) == (admitted.device, address, task.session_id)
    assert facts["items"] == current.json()["items"]
