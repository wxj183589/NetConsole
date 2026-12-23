"""Native product archive UI contract: actual authenticated route and writer."""
from contextlib import closing
from io import StringIO
import csv

from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from test_v2_runtime_metadata_write import admitted  # noqa: F401


def test_native_archive_metadata_route_first_save_update_export_and_cold_read(admitted):
    owner=admitted.owner
    headers={"x-netconsole-session":"a"*32}
    path=f"/api/v2/integer/catalog/devices/{admitted.device}/archive-metadata"
    scope={"site_id":"8","requested_launch_id":owner.launch_id}
    initial=owner.static_receipt
    untouched={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3") if p.name!="static.sqlite3"}
    values={"vendor":"H3C","model":"=confirmed","serial":None,"expected_updated_at_ns":None}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get("/api/v2/integer/ready",headers=headers).json()["device_archive_metadata_edit_enabled"]
        assert client.get(path,params=scope).status_code==401
        assert client.get(path,params=scope,headers=headers).json()["metadata"] is None
        before=(admitted.site.directory/"static.sqlite3").read_bytes()
        for invalid in ({"vendor":" unverified "},{"model":"\ninvalid"},{"serial":12},{"expected_updated_at_ns":"01"},{"source":"GUESS"}):
            assert client.put(path,params=scope,headers=headers,json=values|invalid).status_code in (400,422)
        assert not list(admitted.control.glob("device-metadata-before-*.sqlite3"))
        assert (admitted.site.directory/"static.sqlite3").read_bytes()==before
        assert client.put(path,params=scope|{"requested_launch_id":"b"*32},headers=headers,json=values).status_code==409
        saved=client.put(path,params=scope,headers=headers,json=values)
        assert saved.status_code==200,saved.text
        record=saved.json()["metadata"]
        assert {k:record[k] for k in ("vendor","model","serial","source")}=={"vendor":"H3C","model":"=confirmed","serial":None,"source":"USER_CONFIRMED"}
        assert client.get(path,params=scope,headers=headers).json()["metadata"]==record
        assert owner.static_receipt!=initial
        assert len(list(admitted.control.glob("device-metadata-before-*.sqlite3")))==1
        assert client.put(path,params=scope,headers=headers,json=values).status_code==409
        changed=client.put(path,params=scope,headers=headers,json=values|{
            "serial":"S-123","expected_updated_at_ns":record["updated_at_ns"]})
        assert changed.status_code==200,changed.text
        latest=changed.json()["metadata"]
        assert latest["serial"]=="S-123"
        export=client.get("/api/v2/integer/catalog/device-archive/export",params=scope,headers=headers)
        assert export.status_code==200,export.text
        row=next(csv.DictReader(StringIO(export.content.decode("utf-8-sig"))))
        assert row["厂商"]=="H3C" and row["型号"]=="'=confirmed" and row["序列号"]=="S-123" and row["资料来源"]=="用户确认"
    restarted=admitted.admission()
    with catalog.open_v2_persistent_catalog(restarted.enrollment,session_token="a"*32,launch_id=restarted.launch_id,
        runtime_admission=restarted,live_static_enrollment=restarted.live_static_enrollment) as app,TestClient(app) as client:
        assert client.get(path,params=scope,headers=headers).json()["metadata"]==latest
        assert client.delete(f"/api/v2/integer/catalog/devices/{admitted.device}",params={"site_id":"8"},headers=headers).status_code==200
        assert client.get(path,params=scope,headers=headers).json()["metadata"]==latest
        assert client.put(path,params=scope,headers=headers,json=values|{"expected_updated_at_ns":latest["updated_at_ns"]}).status_code in (403,409)
    assert all(p.read_bytes()==old for p,old in untouched.items())
