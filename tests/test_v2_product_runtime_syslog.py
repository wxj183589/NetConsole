"""Ordinary product Syslog dual-protocol sockets, native Raw/Facts and restart."""
import socket
import pytest

from fastapi.testclient import TestClient

from netconsole.application.rail_transit import (
    v2_persistent_syslog_raw_run as raw,
    v2_persistent_syslog_history as history,
    v2_persistent_syslog_segment as segment,
    v2_persistent_raw_pair as pair,
)
from netconsole.backend import v2_product_syslog_evidence as evidence
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from test_v2_product_runtime_heartbeat import runtime_site_fixture, enrolled  # noqa: F401
from test_v2_product_heartbeat_approval import _wait
from test_v2_persistent_syslog_raw_run import (
    assert_runtime_syslog_counts, runtime_syslog_test_receive_bounds, corrupt_runtime_syslog_test_raw_binding,
)


def _port():
    with socket.socket() as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        tcp.bind(("127.0.0.1", 0))
        port = tcp.getsockname()[1]
        udp.bind(("127.0.0.1", port))
        return port


@pytest.mark.parametrize("additive", [False, True])
def test_runtime_syslog_two_real_dual_protocol_runs_and_saved_config(monkeypatch, tmp_path, enrolled, additive):
    owned, leaf, control, pin, protected = runtime_site_fixture(monkeypatch, tmp_path, enrolled, additive=additive)
    primary = owned.enrollment.root / "8"
    primary_before = {path.name:path.read_bytes() for path in primary.glob("*.sqlite3")} if additive else {}
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
    for module in (raw, history, segment):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    for module in (raw, evidence):
        monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *a, **kw: pair._publish_approved_empty_pair(*a, **kw, write_and_flush=lambda path,data:path.write_bytes(data)))
    monkeypatch.setattr(evidence, "_protected_profile", protected)
    first = SyslogListenerConfig("127.0.0.1", _port(), True, True)
    token = "a"*32
    headers = {"x-netconsole-session": token}
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    url = "/api/v2/integer/syslog"
    run_ids = []
    with catalog.open_v2_persistent_catalog(owned.enrollment, session_token=token, launch_id=owned.launch_id,
            runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment) as app, TestClient(app) as client:
        assert client.get(url+"/status",params=scope).status_code == 401
        initial = client.get(url+"/status",params=scope,headers=headers).json()
        assert initial["runtime_owner"] and not initial["runtime_admission"] and initial["state"]=="READY"
        assert not list(control.glob("syslog-runtime*"))
        assert client.post("/api/v2/integer/runtime/local-source", params=scope,headers=headers,
                           json={"device_id":"11","address_id":"22"}).status_code == 200
        assert client.get(url+"/status",params=scope,headers=headers).json()["runtime_admission"] is True
        original = client.get(url+"/config",params=scope,headers=headers).json()["saved_listener"]
        payload = {**first.as_settings(),"expected_revision":original["revision"]}
        assert client.put(url+"/config",params=scope,json=payload).status_code == 401
        assert client.put(url+"/config",params={**scope,"site_id":"10"},headers=headers,json=payload).status_code == 409
        saved = client.put(url+"/config",params=scope,headers=headers,json=payload)
        assert saved.status_code==200, saved.text
        assert saved.json()["saved_listener"]["port"]==first.port
        assert client.put(url+"/config",params=scope,headers=headers,json=payload).status_code==409
        for idx in range(2):
            config = SyslogListenerConfig("127.0.0.1", _port(), True, True)
            status=client.get(url+"/status",params=scope,headers=headers).json()
            payload={**config.as_settings(),"expected_revision":status["saved_listener"]["revision"]}
            saved=client.put(url+"/config",params=scope,headers=headers,json=payload)
            assert saved.status_code==200,saved.text
            assert client.post(url+"/reopen",params=scope,headers=headers,json={"port":514}).status_code==400
            assert client.post(url+"/reopen",params={**scope,"port":"514"},headers=headers).status_code==400
            started=client.post(url+"/reopen",params=scope,headers=headers)
            assert started.status_code==200,started.text
            state=started.json()
            address=("127.0.0.1",config.port)
            assert state["tcp_address"]==state["udp_address"]=={"host":"127.0.0.1","port":config.port}
            assert not state["runtime_admission"]
            assert client.put(url+"/config",params=scope,headers=headers,json={**payload,"expected_revision":saved.json()["saved_listener"]["revision"]}).status_code==409
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as udp:
                udp.sendto(f"<34>Dec 22 12:00:00 host UDP-{idx}".encode(),address)
            with socket.create_connection(address,timeout=2) as tcp:
                data=f"<34>Dec 22 12:00:00 host TCP-{idx}".encode()
                tcp.sendall(str(len(data)).encode()+b" "+data)
            def task_run():
                rows=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["other_runs"]
                return next(row for row in rows if row["owner"]=="syslog")
            _wait(lambda: len(task_run()["tasks"])==2)
            stopped=client.post(url+"/stop",params=scope,headers=headers)
            assert stopped.status_code==200,stopped.text
            assert stopped.json()["runtime_admission"] and stopped.json()["state"]=="STOPPED"
            rows=client.get(url+"/readback",params=scope,headers=headers).json()["readback"]
            assert {row["transport"] for row in rows}=={"UDP","TCP"}
            assert all(row["device_id"]==11 for row in rows)
            current=task_run()
            run_ids.append(current["run_id"])
            assert current["tasks_binding"]=="READ"
            assert all(task["outcome"]=="OBSERVED" and task["fact_count"]==1 for task in current["tasks"])
        assert run_ids[1]>run_ids[0]
        assert client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200
    assert_runtime_syslog_counts(leaf)
    assert len(list(control.glob("syslog-runtime-*-closed.proof"))) == 2
    if additive:
        assert {path.name:path.read_bytes() for path in primary.glob("*.sqlite3")} == primary_before


    # After product owner has drained both runs, open a new native launch.
    # No per-query staged History grant exists; every page is anchored to
    # the original automatic allocation/segment/close proof and terminal Tasks.
    from netconsole.backend import v2_product_runtime_syslog_history as replay
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    monkeypatch.setattr(replay, "_protected_profile", protected)
    reopened = ProductRuntimeAdmission(owned._selection, owned._receipt, "b"*32)
    low, high = runtime_syslog_test_receive_bounds(leaf)
    params = {"site_id":str(reopened.enrollment.site_id),"requested_launch_id":reopened.launch_id,
              "device_id":"11","address_id":"22","received_from_ns":str(low),
              "received_before_ns":str(high+1),"limit":2}
    endpoint = "/api/v2/integer/history-index/syslog-facts"
    with catalog.open_v2_persistent_catalog(reopened.enrollment, session_token=token, launch_id=reopened.launch_id,
            runtime_admission=reopened, live_static_enrollment=reopened.live_static_enrollment) as server, TestClient(server) as client:
        assert client.get(endpoint,params=params).status_code == 401
        assert client.get(endpoint,params=params | {"site_id":"999"},headers=headers).status_code == 409
        assert client.get(endpoint,params=params | {"device_id":"99"},headers=headers).status_code == 403
        response = client.get(endpoint,params=params,headers=headers)
        assert response.status_code == 200, response.text
        first_page = response.json()
        assert first_page["evidence"] == "ENROLLED_TASKS_RAW_FACTS_RECONCILED" and first_page["has_more"]
        cursor = {f"after_{key}":str(value) for key,value in first_page["next_cursor"].items()}
        second = client.get(endpoint,params=params | cursor,headers=headers)
        assert second.status_code == 200, second.text
        items = first_page["items"] + second.json()["items"]
        assert len(items) == 4 and {item["run_id"] for item in items} == set(run_ids) and not second.json()["has_more"]
        assert {item["message"] for item in items} == {"UDP-0","TCP-0","UDP-1","TCP-1"}
        assert len({(item["session_id"],item["raw_stream_id"],item["sequence"]) for item in items}) == 4
        raw_path = leaf/"raw"/"syslog"/f"run-{run_ids[0]}-session-{run_ids[0]}-stream-{run_ids[0]}"/"1.raw"
        original = raw_path.read_bytes()
        from datetime import UTC, datetime, timedelta
        import base64
        import json
        from netconsole.backend import v2_unattended_history_export as export
        from netconsole.storage import v2_catalog_operator_receipt as controls
        monkeypatch.setattr(controls,"_protected_profile",protected)
        epoch = datetime(1970,1,1,tzinfo=UTC)
        start = (epoch+timedelta(milliseconds=low//1_000_000)).isoformat(timespec="milliseconds")
        end = (epoch+timedelta(milliseconds=high//1_000_000+1)).isoformat(timespec="milliseconds")
        selection = dict(operation="SYSLOG",from_at=start,before_at=end,device_id=None,address_id=None)
        with monkeypatch.context() as patch:
            patch.setattr(export,"_ENROLLED_PAGE",1)
            spool = export.build_enrolled_unattended_history_export(reopened,**selection)
        document = json.loads(b"".join(export.iter_enrolled_export(spool)))
        assert spool.closed and document["summary"] == {"items":4,"facts":4,"complete_committed_range":True}
        assert {item["facts"][0]["message"] for item in document["items"]} == {"UDP-0","TCP-0","UDP-1","TCP-1"}
        assert all(base64.b64decode(item["raw"]["payload_base64"]).startswith(b"NCSYSLOG\x01") for item in document["items"])
        assert document["interval"]["time_basis"] == "RECEIVED_AT"
        assert "RAW_ONLY_OR_MISSING_NOT_ENUMERATED" in document["coverage"]
        export_endpoint="/api/v2/integer/unattended/history/export"
        query={"site_id":params["site_id"],"requested_launch_id":reopened.launch_id,
               "operation":"SYSLOG","from_at":start,"before_at":end}
        assert client.get(export_endpoint,params=query).status_code==401
        assert client.get(export_endpoint,params=query|{"requested_launch_id":"c"*32},headers=headers).status_code==409
        assert client.get(export_endpoint,params=query|{"device_id":"11","address_id":"22"},headers=headers).status_code==409
        # No renderer filesystem path is accepted; existing Main Save chooses it.
        assert client.get(export_endpoint,params=query|{"path":"anything"},headers=headers).status_code==400
        response=client.get(export_endpoint,params=query,headers=headers)
        assert response.status_code==200,response.text
        assert response.headers["cache-control"]=="no-store"
        assert response.headers["content-disposition"]=='attachment; filename="netconsole-v2-unattended-syslog.json"'
        assert int(response.headers["content-length"])==len(response.content)
        assert response.json()==document
        with pytest.raises(ValueError,match="整站范围"):
            export.build_enrolled_unattended_history_export(reopened,**(selection|{"device_id":11,"address_id":22}))
        raw_path.write_bytes(original + b"x")
        with pytest.raises(ValueError):
            export.build_enrolled_unattended_history_export(reopened,**selection)
        assert client.get(endpoint,params=params,headers=headers).status_code == 503
        denied=client.get(export_endpoint,params=query,headers=headers)
        assert denied.status_code==409 and "content-disposition" not in denied.headers
        raw_path.write_bytes(original)
        corrupt_runtime_syslog_test_raw_binding(leaf)
        assert client.get(endpoint,params=params,headers=headers).status_code == 403
