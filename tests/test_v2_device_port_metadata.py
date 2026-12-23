from contextlib import closing
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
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
