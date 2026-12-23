from contextlib import closing
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from test_v2_runtime_metadata_write import admitted  # noqa:F401

def test_native_fit_ap_assignment_exact_current_ac_snapshot_no_replacement(admitted):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as w:
        ac=w.mutate(lambda s:s.create_managed_device("AC A",kind="ac",org_id=admitted.line,primary_address="192.0.2.10",backup_address="192.0.2.11"))
        second=w.mutate(lambda s:s.create_managed_device("AC B",kind="ac",org_id=admitted.line,primary_address="192.0.2.20",backup_address=None))
        ap=w.mutate(lambda s:s.save_device("AP",kind="fit_ap",org_id=admitted.line))
    path=f"/api/v2/integer/catalog/devices/{ap}/fit-ap-controller";scope={"site_id":"8","requested_launch_id":owner.launch_id};headers={"x-netconsole-session":"a"*32}
    values={"ap_name":"AP","ap_org_id":str(admitted.line),"ac_id":str(ac),"ac_name":"AC A","ac_org_id":str(admitted.line),"ac_primary_address":"192.0.2.10","ac_backup_address":"192.0.2.11"}
    other={f:f.read_bytes() for f in admitted.site.directory.glob("*.sqlite3") if f.name!="static.sqlite3"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        assert c.get("/api/v2/integer/ready",headers=headers).json()["fit_ap_controller_create_enabled"]
        assert c.post(path,params=scope,json=values).status_code==401
        assert c.post(path,params=scope,headers=headers,json=values|{"ac_primary_address":"192.0.2.99"}).status_code==409
        assert c.post(path,params=scope,headers=headers,json=values|{"ac_id":str(admitted.device),"ac_name":"before","ac_primary_address":"192.0.2.1","ac_backup_address":None}).status_code==409
        result=c.post(path,params=scope,headers=headers,json=values);assert result.status_code==200,result.text
        assert result.json()["ac_id"]==ac
        assert c.post(path,params=scope,headers=headers,json=values|{"ac_id":str(second),"ac_name":"AC B","ac_primary_address":"192.0.2.20","ac_backup_address":None}).status_code==409
    restarted=admitted.admission()
    with restarted.hold_site() as (s,_,__):
        with closing(s._open("static")) as db:
            assert db.execute("SELECT * FROM fit_ap_ac").fetchall()==[(ap,ac)]
    assert all(f.read_bytes()==raw for f,raw in other.items())
