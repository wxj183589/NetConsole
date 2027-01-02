from contextlib import closing
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.repositories import v2_integer_foundation as foundation
from test_v2_runtime_metadata_write import admitted  # noqa:F401


def test_exact_organization_move_keeps_references_across_restart(admitted):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as w:
        station=w.mutate(lambda s:s.register_managed_organization("Station","station",admitted.line))
        parent=w.mutate(lambda s:s.register_managed_organization("Region","other",admitted.line))
        child=w.mutate(lambda s:s.register_managed_organization("Child","other",station))
        duplicate_parent=w.mutate(lambda s:s.register_managed_organization("Duplicate Region","other",admitted.line))
        w.mutate(lambda s:s.register_managed_organization("Station","station",duplicate_parent))
        retired=w.mutate(lambda s:s.register_managed_organization("Retired Region","other",admitted.line))
        w.mutate(lambda s:s.retire_unused_organization(retired,expected_name="Retired Region",expected_kind="other",expected_parent_id=admitted.line), organization_retirement=True)
        other=w.mutate(lambda s:s.register_managed_organization("Other","station",admitted.line))
        segment=w.mutate(lambda s:s.register_rail_segment(station,other,"UP"))
        device=w.mutate(lambda s:s.create_managed_device("Station switch",kind="switch",org_id=station,primary_address="192.0.2.60",backup_address=None))
    path=f"/api/v2/integer/catalog/organizations/{station}/move"
    scope={"site_id":"8","requested_launch_id":owner.launch_id}
    headers={"x-netconsole-session":"a"*32}
    values={"expected":{"name":"Station","kind":"station","parent_id":admitted.line},"target_id":parent,"expected_target":{"name":"Region","kind":"other","parent_id":admitted.line}}
    other_db={f:f.read_bytes() for f in admitted.site.directory.glob("*.sqlite3") if f.name!="static.sqlite3"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        assert c.get("/api/v2/integer/ready",headers=headers).json()["organization_move_enabled"]
        assert c.put(path,params=scope,json=values).status_code==401
        assert c.put(path,params=scope|{"requested_launch_id":"stale"},headers=headers,json=values).status_code==409
        assert c.put(path,params=scope,headers=headers,json=values|{"expected_target":{"name":"Changed","kind":"other","parent_id":admitted.line}}).status_code==400
        assert c.put(path,params=scope,headers=headers,json=values|{"target_id":child,"expected_target":{"name":"Child","kind":"other","parent_id":station}}).status_code==400
        assert c.put(path,params=scope,headers=headers,json=values|{"target_id":duplicate_parent,"expected_target":{"name":"Duplicate Region","kind":"other","parent_id":admitted.line}}).status_code==400
        assert c.put(path,params=scope,headers=headers,json=values|{"target_id":retired,"expected_target":{"name":"Retired Region","kind":"other","parent_id":admitted.line}}).status_code==400
        root_values=values|{"expected":{"name":"line","kind":"line","parent_id":None}}
        assert c.put(f"/api/v2/integer/catalog/organizations/{admitted.line}/move",params=scope,headers=headers,json=root_values).status_code==400
        result=c.put(path,params=scope,headers=headers,json=values)
        assert result.status_code==200,result.text
        assert result.json()["parent_id"]==parent
        assert c.put(path,params=scope,headers=headers,json=values).status_code==400
    restarted=admitted.admission()
    with restarted.hold_site() as (s,_,__):
        with closing(s._open("static")) as db:
            assert db.execute("SELECT parent_org_id FROM organizations WHERE org_id=?",(station,)).fetchone()==(parent,)
            assert db.execute("SELECT parent_org_id FROM organizations WHERE org_id=?",(child,)).fetchone()==(station,)
            assert db.execute("SELECT org_id FROM devices WHERE device_id=?",(device,)).fetchone()==(station,)
            assert db.execute("SELECT from_org_id,to_org_id FROM rail_segments WHERE segment_id=?",(segment,)).fetchone()==(station,other)
    assert all(f.read_bytes()==raw for f,raw in other_db.items())


def test_organization_move_rolls_back_when_static_snapshot_is_full(admitted, monkeypatch):
    owner = admitted.owner
    line = admitted.line
    with owner.metadata_writer().open(runtime=owner) as writer:
        station = writer.mutate(lambda site: site.register_managed_organization("Station", "station", line))
        endpoint = writer.mutate(lambda site: site.register_managed_organization("Endpoint", "station", line))
        segment = writer.mutate(lambda site: site.register_rail_segment(station, endpoint, "UP"))
        for index in range(6):
            writer.mutate(lambda site: site.register_managed_organization(f"Region {index}", "other", line))
        parent = writer.mutate(lambda site: site.register_managed_organization("Destination", "other", line))
    assert line < 10 <= parent
    receipt = owner.static_receipt
    snapshot = admitted.site._export_complete_static_snapshot()
    paths = (admitted.marker, admitted.receipt_path, *admitted.site.directory.glob("*.sqlite3"))
    original_bytes = {path: path.read_bytes() for path in paths}
    scope = {"site_id": "8", "requested_launch_id": owner.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    route = f"/api/v2/integer/catalog/organizations/{station}/move"
    rail_base = "/api/v2/integer/catalog/rail-base-data"
    payload = {
        "expected": {"name": "Station", "kind": "station", "parent_id": line},
        "target_id": parent,
        "expected_target": {"name": "Destination", "kind": "other", "parent_id": line},
    }
    with catalog.open_v2_persistent_catalog(
        owner.enrollment, session_token="a" * 32, launch_id=owner.launch_id,
        runtime_admission=owner, live_static_enrollment=owner.live_static_enrollment,
    ) as app, TestClient(app) as client:
        original = client.get(rail_base, params=scope, headers=headers)
        assert original.status_code == 200, original.text
        with monkeypatch.context() as limits:
            limits.setattr(foundation, "_STATIC_EXPORT_BYTES", len(snapshot))
            rejected = client.put(route, params=scope, headers=headers, json=payload)
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["detail"]["code"] == "STATIC_SNAPSHOT_CAPACITY_EXCEEDED"
            assert rejected.headers["cache-control"] == "no-store"
            assert all(path.read_bytes() == content for path, content in original_bytes.items())
            assert owner.static_receipt == admitted.admission().static_receipt == receipt
            assert client.get(rail_base, params=scope, headers=headers).json() == original.json()

        saved = client.put(route, params=scope, headers=headers, json=payload)
        assert saved.status_code == 200, saved.text
        assert (saved.json()["org_id"], saved.json()["parent_id"]) == (station, parent)

    restarted = admitted.admission()
    assert restarted.static_receipt != receipt
    with restarted.hold_site() as (site, _, __), closing(site._open("static")) as db:
        assert db.execute("SELECT parent_org_id FROM organizations WHERE org_id=?", (station,)).fetchone() == (parent,)
        assert db.execute(
            "SELECT from_org_id,to_org_id,direction FROM rail_segments WHERE segment_id=?", (segment,),
        ).fetchone() == (station, endpoint, "UP")
