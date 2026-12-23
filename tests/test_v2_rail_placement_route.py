"""The mature engineering operation uses the ordinary native Static writer."""
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from test_v2_runtime_metadata_write import admitted  # noqa: F401


def test_rail_placement_explicit_registered_segment_and_cold_read(admitted):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as session:
        start=session.mutate(lambda s:s.register_organization("A","station",admitted.line))
        end=session.mutate(lambda s:s.register_organization("B","station",admitted.line))
        ap=session.mutate(lambda s:s.save_device("AP1",kind="fit_ap",org_id=start))
    headers={"x-netconsole-session":"a"*32}
    path="/api/v2/integer/catalog/rail-placement"
    scope={"site_id":"8","requested_launch_id":owner.launch_id}
    untouched={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p.name!="static.sqlite3"}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        assert client.get(path,params=scope).status_code==401
        data=client.get(path,params=scope,headers=headers).json()
        assert data["placements"]==[]
        assert data["segments"]==[]
        segment_values={"from_org_id":str(start),"to_org_id":str(end),"direction":"UP"}
        assert client.post(path+"/segments",params=scope,headers=headers,json=segment_values|{"to_org_id":str(start)}).status_code==400
        assert client.post(path+"/segments",params=scope,headers=headers,json=segment_values|{"to_org_id":str(admitted.line)}).status_code==400
        assert client.post(path+"/segments",params=scope,headers=headers,json=segment_values|{"direction":"\n"}).status_code==400
        registration=client.post(path+"/segments",params=scope,headers=headers,json=segment_values)
        assert registration.status_code==200,registration.text
        segment=registration.json()["segment_id"]
        assert registration.json()["segments"]==[{"segment_id":segment,"from_org_id":start,"to_org_id":end,"direction":"UP"}]
        assert client.post(path+"/segments",params=scope,headers=headers,json=segment_values|{"direction":"上行"}).status_code==400
        values={"device_id":str(ap),"segment_id":str(segment)}
        assert client.put(path,params=scope|{"requested_launch_id":"b"*32},headers=headers,json=values).status_code==409
        assert client.put(path,params=scope,headers=headers,json=values|{"device_id":str(admitted.device)}).status_code==400
        assert client.put(path,params=scope,headers=headers,json=values|{"segment_id":"999"}).status_code==400
        result=client.put(path,params=scope,headers=headers,json=values)
        assert result.status_code==200,result.text
        assert result.json()["created"] is True
        assert result.json()["placements"]==[{"device_id":ap,"segment_id":segment}]
    restarted=admitted.admission()
    with catalog.open_v2_persistent_catalog(restarted.enrollment,session_token="a"*32,launch_id=restarted.launch_id,
        runtime_admission=restarted,live_static_enrollment=restarted.live_static_enrollment) as app,TestClient(app) as client:
        assert client.get(path,params=scope,headers=headers).json()["placements"]==[{"device_id":ap,"segment_id":segment}]
    assert all(p.read_bytes()==old for p,old in untouched.items())
