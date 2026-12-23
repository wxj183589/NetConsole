from contextlib import closing
from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import Workbook

pytest_plugins = ("test_v2_runtime_metadata_write",)

from netconsole.backend import v2_persistent_catalog as catalog


def workbook_bytes_for_device_import():
    workbook = Workbook()
    workbook.active.append(("名称", "类型", "主地址", "备用地址"))
    workbook.active.append(("Excel Switch", "switch", "192.0.2.44", None))
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def test_native_workbook_upload_is_preview_input_only_and_checks_runtime_scope(admitted):
    owner=admitted.owner;headers={"x-netconsole-session":"a"*32};scope={"site_id":"8","requested_launch_id":owner.launch_id}
    d={"org_id":str(admitted.line),"name":"line","kind":"line","parent_org_id":None}
    content=workbook_bytes_for_device_import()
    before={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        path="/api/v2/integer/catalog/devices/batch-create/workbook"
        assert c.post(path,params=scope|{"filename":"devices.xlsx"},content=content,headers={"content-type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}).status_code==401
        loaded=c.post(path,params=scope|{"filename":"devices.xlsx"},content=content,headers={**headers,"content-type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"})
        assert loaded.status_code==200,loaded.text
        text=loaded.json()["text"]
        preview=c.post("/api/v2/integer/catalog/devices/batch-create/preview",params=scope,headers=headers,json={"text":text,"destination":d}).json()
        assert not preview["errors"] and preview["rows"][0]["name"]=="Excel Switch"
        assert all(p.read_bytes()==raw for p,raw in before.items())
        created=c.post("/api/v2/integer/catalog/devices/batch-create",params=scope,headers=headers,json={"text":text,"destination":d,"preview_digest":preview["preview_digest"]})
        assert created.status_code==200,created.text
        assert created.json()["rows"][0]["name"]=="Excel Switch"
        assert c.post(path,params=scope|{"filename":"devices.xlsx"},content=content[:100],headers={**headers,"content-type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}).status_code==400
        assert c.post(path,params=scope|{"filename":"devices.csv"},content=content,headers={**headers,"content-type":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}).status_code==400
        assert c.post(path,params=scope|{"filename":"devices.xlsx"},content=content,headers={**headers,"content-type":"application/json"}).status_code==415
    assert all(p.read_bytes()==raw for p,raw in before.items() if p.name!="static.sqlite3")
def test_native_import_preview_atomic_create_and_duplicate_rejection(admitted):
    owner=admitted.owner;headers={"x-netconsole-session":"a"*32};scope={"site_id":"8","requested_launch_id":owner.launch_id}
    path="/api/v2/integer/catalog/devices/batch-create";head="名称\t类型\t主地址\t备用地址\n"
    d={"org_id":str(admitted.line),"name":"line","kind":"line","parent_org_id":None}
    values={"text":head+"AC A\tAC\t192.0.2.10\t\nB\t交换机\t192.0.2.11\t192.0.2.12","destination":d}
    before={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        assert c.post(path+"/preview",params=scope,json=values).status_code==401
        invalid=c.post(path+"/preview",params=scope,headers=headers,json=values|{"text":head+"before\tswitch\t192.0.2.1\t\nBad\tAC\t\t\nX\tMR\t192.0.2.5\t\nX\tMR\t192.0.2.5\t"}).json()
        assert [r["line"] for r in invalid["errors"]]==[2,3,5] and invalid["preview_digest"] is None
        preview=c.post(path+"/preview",params=scope,headers=headers,json=values).json()
        assert not preview["errors"] and preview["preview_digest"]
        assert all(p.read_bytes()==raw for p,raw in before.items())
        assert c.post(path,params=scope,headers=headers,json=values|{"preview_digest":"0"*64}).status_code==409
        assert all(p.read_bytes()==raw for p,raw in before.items())
        result=c.post(path,params=scope,headers=headers,json=values|{"preview_digest":preview["preview_digest"]})
        assert result.status_code==200,result.text
        created=result.json()["rows"]
        assert len(created)==2 and created[0]["device_id"]!=created[1]["device_id"]
        assert c.post(path,params=scope,headers=headers,json=values|{"preview_digest":preview["preview_digest"]}).status_code==409
    restarted=admitted.admission()
    with restarted.hold_site() as (s,_,__), closing(s._open("static")) as db:
        assert db.execute("SELECT name FROM devices ORDER BY device_id").fetchall()==[("before",),("AC A",),("B",)]
        assert db.execute("SELECT role,address FROM management_addresses WHERE device_id=?",(created[0]["device_id"],)).fetchall()==[("PRIMARY","192.0.2.10")]
    assert all(p.read_bytes()==raw for p,raw in before.items() if p.name!="static.sqlite3")
