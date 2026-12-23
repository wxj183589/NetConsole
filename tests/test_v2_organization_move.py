from contextlib import closing
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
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
