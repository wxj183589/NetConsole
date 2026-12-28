"""Actual loopback Syslog Raw/Facts and cold event projection (Linux native pin seam)."""
from dataclasses import replace
from pathlib import Path
import socket

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import (
    v2_persistent_syslog_raw_run as raw, v2_persistent_syslog_history as history,
    v2_persistent_syslog_segment as segment, v2_persistent_raw_pair as pair,
)
from netconsole.application.rail_transit.v2_ap_connection_evidence import project_verified_syslog_ap_connection
from netconsole.backend import v2_product_syslog_evidence as evidence, v2_persistent_catalog as catalog
from netconsole.backend import v2_product_runtime_syslog_history as replay
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.services.ground_unattended import integer_syslog_ingress
from test_v2_product_runtime_heartbeat import enrolled  # noqa: F401
from test_v2_product_runtime_syslog import _port, runtime_site_fixture
from test_v2_product_heartbeat_approval import _wait
from test_v2_persistent_syslog_raw_run import runtime_syslog_test_receive_bounds


def test_verified_native_cold_radio_events_preserve_exact_provenance_without_guessing_ap(monkeypatch,tmp_path,enrolled):
    # Model the actual MR sender before the fixture pins the Static resource.
    from test_v2_product_runtime_heartbeat import seed_runtime_heartbeat_catalog as seed
    monkeypatch.setattr("test_v2_product_runtime_heartbeat.seed_runtime_heartbeat_catalog",
                        lambda directory: seed(directory,first_kind="mr"))
    owned,leaf,_,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,writable_receipt=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    monkeypatch.setattr(integer_syslog_ingress,"_GROUP_WAIT_SECONDS",0.075)
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:
        pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    monkeypatch.setattr(evidence,"_protected_profile",protected)
    fixture=(Path(__file__).parent/"fixtures"/"ground_unattended"/"h3c_mr_syslog_3cd.txt").read_bytes().splitlines()
    malformed=b"<189>Dec 22 12:00:00 host WMESH/5/MESH_LINKUP: no details"
    partial=b"<189>Dec 22 12:00:00 host WMESH/5/MESH_LINKUP: peer TEST-PEER_0200-0000-0001"
    aware=(b"<189>1 2026-12-22T04:00:00+08:00 host app - - - "
           b"WMESH/5/MESH_LINKUP: Mesh Link on interface WLAN-MeshLink1 is up: peer MAC = 0200-0000-0003, peer radio mode = 3, RSSI = 25")
    payloads=(*fixture,malformed,partial,aware)
    token="a"*32
    headers={"x-netconsole-session":token}
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    url="/api/v2/integer/syslog"
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token=token,launch_id=owned.launch_id,
            runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,
            json={"device_id":"11","address_id":"22"}).status_code==200
        old=client.get(url+"/config",params=scope,headers=headers).json()["saved_listener"]
        config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
        configured=client.put(url+"/config",params=scope,headers=headers,
            json={**config.as_settings(),"expected_revision":old["revision"]})
        assert configured.status_code==200,configured.text
        assert client.post(url+"/reopen",params=scope,headers=headers).status_code==200
        address=("127.0.0.1",config.port)
        with socket.create_connection(address,timeout=2) as tcp,socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
            for index,data in enumerate(payloads):
                if index%2:
                    tcp.sendall(str(len(data)).encode()+b" "+data)
                else:
                    udp.sendto(data,address)
        _wait(lambda: client.get(url+"/status",params=scope,headers=headers).json()["storage"]["sealed_records"]==len(payloads))
        task=next(r for r in client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["other_runs"]
            if r["owner"]=="syslog")
        stopped=client.post(f"/api/v2/integer/unattended/syslog-runs/{task['run_id']}/stop",
            params={**scope,"session_id":str(task["session_id"])},headers=headers)
        assert stopped.status_code==200 and stopped.json()["archive_confirmed"] is True
        assert client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200

    # New runtime launch, not a running owner's readback. Capture the exact
    # binding returned by the existing verified segment reader (the B read
    # endpoint will expose this same object to the projector in production).
    monkeypatch.setattr(replay,"_protected_profile",protected)
    reopened=ProductRuntimeAdmission(owned._selection,owned._receipt,"b"*32)
    bound_by_locator={}
    read_segment=replay.read_enrolled_syslog_segment
    def retaining_binding(*args,**kwargs):
        result=read_segment(*args,**kwargs)
        bound=result[0]
        bound_by_locator[bound.raw_locator]=bound
        return result
    monkeypatch.setattr(replay,"read_enrolled_syslog_segment",retaining_binding)
    low,high=runtime_syslog_test_receive_bounds(leaf)
    with reopened.hold_site(exclusive=True) as (site,root,_held):
        rows,more,origins,events,originals=replay.read_held_enrolled_syslog_page(reopened,site,root,
            device_id=11,address_id=22,received_from_ns=low,received_before_ns=high+1,
            limit=32,include_origins=True,include_radio_events=True,include_original_payloads=True)
        assert not more and len(rows)==len(payloads)
        seen={}
        for row,origin,event,original in zip(rows,origins,events,originals,strict=True):
            locator=f"syslog/run-{row[3]}-session-{row[0]}-stream-{row[1]}/{row[4]}.raw"
            args={"site_id":site.site_id,"row":row,"event":event,"origin":origin,"original":original,
                  "bound":bound_by_locator[locator],"current_role":"BACKUP"}
            projected=project_verified_syslog_ap_connection(**args)
            if original[0]==fixture[0]:
                assert projected is None
                continue
            assert projected is not None
            seen[original[0]]=projected
            assert projected["task_id"]==args["bound"].task_id
            assert projected["task_session_id"]==args["bound"].session_id
            assert projected["raw_session_id"]==row[0]
            assert projected["raw_locator"]==locator and projected["raw_sha256"]==row[10]
            assert projected["segment_receipt_sha256"]==row[11] and projected["received_ns"]==str(row[8])
            assert projected["historical_role"] is None and projected["current_catalog_role"]=="BACKUP"
            assert projected["ap_device_id"] is None and projected["ap_identity_state"]=="UNKNOWN"
            assert projected["previous_ap_device_id"] is None
            assert projected["device_id"]==11 and projected["address_id"]==22
            assert (str(projected["source_id"]),str(projected["generation_id"]))==tuple(map(str,original[1]))
            with pytest.raises(ValueError,match="payload or receipt"):
                project_verified_syslog_ap_connection(**(args|{"original":(original[0]+b"tamper",original[1])}))
            with pytest.raises(ValueError,match="payload or receipt"):
                project_verified_syslog_ap_connection(**(args|{"bound":replace(args["bound"],raw_receipt_sha256="0"*64)}))
        assert [seen[data]["event_kind"] for data in fixture[1:]]==["LINK_UP","ACTIVE_LINK_SWITCH","LINK_DOWN","ACTIVE_LINK_SWITCH"]
        assert seen[fixture[2]]["old_active_link_missing"] is True and seen[fixture[2]]["previous_peer_mac"] is None
        assert seen[fixture[4]]["previous_peer_mac"]=="0200-0000-0001"
        assert seen[fixture[4]]["peer_mac"]=="0200-0000-0002"
        assert seen[fixture[4]]["peer_radio_mac"]=="0200-0000-00b1"
        assert seen[fixture[4]]["previous_peer_radio_mac"]=="0200-0000-00a1"
        assert seen[fixture[3]]["reason_raw"]=="Weak RSSI (local)"
        assert seen[malformed]["evidence_state"]=="MALFORMED" and seen[malformed]["event_kind"] is None
        assert seen[partial]["evidence_state"]=="PARTIAL" and seen[partial]["event_kind"] is None
        assert seen[aware]["device_time_with_offset"]=="2026-12-22T04:00:00+08:00"
        assert seen[aware]["reported_time_text"]=="2026-12-22T04:00:00+08:00"
        assert seen[fixture[1]]["device_time_with_offset"] is None
