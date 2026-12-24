"""Actual protected Static plan route and native cold read, not a mock store."""
from contextlib import closing
from hashlib import sha256
import json

from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from test_v2_runtime_metadata_write import admitted  # noqa: F401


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
        listener=client.get("/api/v2/integer/syslog/config",params=scope,headers=headers).json()["saved_listener"]
        plan={"quick_ping_targets":[target],"heartbeat_targets":[target],"syslog":True,"period_seconds":None}
        body={"plan":plan,"expected_revision":None,"syslog_revision":listener["revision"]}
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
        assert value["plan"]["period_seconds"] is None and value["plan"]["syslog"]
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
        assert loaded.json()==latest|{"launch_id":restarted.launch_id}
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
