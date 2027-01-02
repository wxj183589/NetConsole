import socket
import json
from hashlib import sha256
import os
import statistics
import time
from pathlib import Path
from fastapi.testclient import TestClient
from test_v2_persistent_collector_lease import enrolled
from test_v2_product_runtime_heartbeat import runtime_site_fixture
from test_v2_product_runtime_syslog import _port, _wait
from netconsole.application.rail_transit import (
    v2_machine_transfer as transfer, v2_persistent_syslog_raw_run as raw,
    v2_persistent_syslog_history as history, v2_persistent_syslog_segment as segment,
    v2_persistent_raw_pair as pair,
)
from netconsole.backend import v2_persistent_catalog as catalog, v2_product_syslog_evidence as evidence, v2_product_runtime_syslog_history as replay
from netconsole.backend import v2_product_runtime_admission as runtime
from netconsole.storage import v2_catalog_operator_receipt as controls
from netconsole.application.rail_transit.v2_integer_syslog_desktop import SyslogListenerConfig
from netconsole.repositories import v2_integer_foundation as foundation
from netconsole.core.v2_integer_identity import SourceDeviceKey

def test_actual_peer_ledger_page(monkeypatch,tmp_path,enrolled):
    benchmark = os.environ.get("NETCONSOLE_AP_PEER_PAGE_BENCH") == "1"
    segment_count = 24 if benchmark else 3
    resource_count = 800 if benchmark else 0
    sender,_,_,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(segment,"_publish_approved_empty_pair",lambda *a,**kw:pair._publish_approved_empty_pair(*a,**kw,write_and_flush=lambda path,data:path.write_bytes(data)))
    for module in (evidence,replay,controls): monkeypatch.setattr(module,"_protected_profile",protected)
    sender.register_local_source(11,22)
    target=sender.resolve_target(11,22)
    token="a"*32; headers={"x-netconsole-session":token}; url="/api/v2/integer/syslog"
    params={"site_id":str(sender.enrollment.site_id),"launch_id":sender.launch_id}
    config=SyslogListenerConfig("127.0.0.1",_port(),True,True)
    data=(Path(__file__).parent/"fixtures"/"ground_unattended"/"h3c_mr_syslog_3cd.txt").read_bytes().splitlines()[4]
    with catalog.open_v2_persistent_catalog(sender.enrollment,session_token=token,launch_id=sender.launch_id,runtime_admission=sender,live_static_enrollment=sender.live_static_enrollment) as app,TestClient(app) as client:
        original=client.get(url+"/config",params=params,headers=headers).json()["saved_listener"]
        assert client.put(url+"/config",params=params,headers=headers,json={**config.as_settings(),"expected_revision":original["revision"]}).status_code==200
        assert client.post(url+"/reopen",params=params,headers=headers).status_code==200
        with socket.create_connection(("127.0.0.1",config.port),timeout=2) as tcp:
            for i in range(segment_count):
                tcp.sendall(str(len(data)).encode()+b" "+data)
                _wait(lambda: len(next(row for row in client.get("/api/v2/integer/unattended/tasks",params=params,headers=headers).json()["other_runs"] if row["owner"]=="syslog")["tasks"])==i+1)
        assert client.post(url+"/stop",params=params,headers=headers).status_code==200
    with sender.hold_site(exclusive=True) as (site,root,held):
        facts,raws,ids=transfer.capture_machine_return_syslog(sender,site,root,source_id=target.source_id,
                   generation_id=target.generation_id,exported_task_ids=[],runtime_run_evidence=replay._runtime_run_evidence,
                   read_segment=replay.read_enrolled_syslog_segment)
    assert len(facts)==segment_count
    receiver_tmp=tmp_path/"receiver";receiver_tmp.mkdir()
    # fixture value shadows the function; import explicitly.
    from test_v2_persistent_collector_lease import enrolled as enrolled_fixture
    receiver_fixture=enrolled_fixture.__wrapped__(monkeypatch,receiver_tmp)
    receiver,_,_,_,host_protected=runtime_site_fixture(monkeypatch,receiver_tmp,receiver_fixture,writable_receipt=True)
    for module in (controls,replay,evidence): monkeypatch.setattr(module,"_protected_profile",host_protected)
    recipient=foundation.PersistentIntegerSite(receiver.enrollment.root,receiver.enrollment.site_id)
    source=recipient.register_source("sender")
    gen=recipient.enroll_source_generation(source)
    assert (source,gen)==(target.source_id,target.generation_id)
    recipient.bind_source_device(SourceDeviceKey(source,gen,11),11)
    package=tmp_path/"return.zip"
    transfer.export_machine_return(package,site_id=recipient.site_id,source_id=source,generation_id=gen,
                         base_revision=0,revision=1,resources=[{"op":"upsert","local_id":1000+i,"expected_revision":0,"name":f"synthetic-resource-{i}","kind":"fit_ap","org_id":None,"primary_address":None,"backup_address":None,"controller_local_id":None,"ports":[]} for i in range(resource_count)],facts=facts,raw=raws)
    with receiver.hold_site(exclusive=True):
        result=transfer.import_machine_return(recipient,package,source_id=source,generation_id=gen,allowed_operations=frozenset({"SYSLOG"}))
    assert len(result.task_bindings)==segment_count
    ledger_path=recipient.directory/"raw"/"machine-transfer"/"import-ledger.json"
    cold=runtime.ProductRuntimeAdmission(receiver._selection,receiver._receipt,"b"*32)
    low=min(row["received_ns"] for fact in facts for row in fact["items"])
    high=max(row["received_ns"] for fact in facts for row in fact["items"])+1
    q={"site_id":str(cold.enrollment.site_id),"requested_launch_id":cold.launch_id,"device_id":"11","address_id":"22","role":"BACKUP","received_from_ns":str(low),"received_before_ns":str(high),"scan_limit":32}
    ap_path="/api/v2/integer/history-index/ap-connection-events"
    ledger_decode=transfer._decode_import_ledger
    stats=[]
    def timed(data):
        t=time.perf_counter_ns()
        try: return ledger_decode(data)
        finally: stats.append(time.perf_counter_ns()-t)
    monkeypatch.setattr(transfer,"_decode_import_ledger",timed)
    with catalog.open_v2_persistent_catalog(cold.enrollment,session_token=token,launch_id=cold.launch_id,
                runtime_admission=cold,live_static_enrollment=cold.live_static_enrollment) as app,TestClient(app) as client:
        first=client.get(ap_path,params=q,headers=headers)
        assert first.status_code==200,first.text
        expected=first.json()
        assert len(expected["items"])==segment_count and not expected["has_more"]
        assert len(stats) == 1
        assert all(item["origin"]=="MACHINE_RETURN" and item["raw_sha256"]==sha256(data).hexdigest()
                   and item["ap_identity_state"]=="UNKNOWN" for item in expected["items"])
        assert len({item["raw_locator"] for item in expected["items"]})==segment_count
        selected = expected["items"][1]
        raw_query = q | {
            "source_id": str(selected["source_id"]), "generation_id": str(selected["generation_id"]),
            "raw_origin": "MACHINE_RETURN", "raw_task_id": str(selected["task_id"]),
            "raw_task_session_id": str(selected["task_session_id"]), "raw_session_id": str(selected["raw_session_id"]),
            "raw_stream_id": str(selected["raw_stream_id"]), "raw_sequence": str(selected["sequence"]),
            "raw_sha256": selected["raw_sha256"], "segment_receipt_sha256": selected["segment_receipt_sha256"],
        }
        verified = client.get(ap_path, params=raw_query, headers=headers)
        assert verified.status_code == 200 and verified.content == data
        assert verified.headers["content-type"] == "application/octet-stream"
        assert verified.headers["cache-control"] == "no-store"
        assert verified.headers["x-netconsole-raw-payload-sha256"] == selected["raw_sha256"]
        assert verified.headers["x-netconsole-raw-receipt-sha256"] == selected["segment_receipt_sha256"]
        assert client.get(ap_path, params=raw_query).status_code == 401
        assert client.get(ap_path, params=q | {"raw_origin": "MACHINE_RETURN"}, headers=headers).status_code == 400
        assert client.get(ap_path, params=raw_query | {"raw_origin": "UNKNOWN"}, headers=headers).status_code == 400
        assert client.get(ap_path, params={k: v for k, v in raw_query.items() if k != "raw_origin"},
                          headers=headers).status_code == 403
        for wrong in ({"raw_origin": "NATIVE_CAPTURE"}, {"raw_task_id": str(expected["items"][0]["task_id"])},
                      {"generation_id": str(gen + 1)}, {"raw_sha256": "0" * 64},
                      {"segment_receipt_sha256": "0" * 64}):
            assert client.get(ap_path, params=raw_query | wrong, headers=headers).status_code == 403
        actual_reader=transfer.read_imported_syslog_segment

        # Distinct segments are still independently verified; a changed ledger
        # after the first segment cannot publish a partially verified page.
        original_ledger = ledger_path.read_bytes()
        drift = json.loads(original_ledger)
        drift["packages"][0]["revision"] = 2
        def changed_after_first(*args, **kwargs):
            result = actual_reader(*args, **kwargs)
            if result is not None and ledger_path.read_bytes() == original_ledger:
                ledger_path.write_bytes(transfer._canonical(drift))
            return result
        monkeypatch.setattr(transfer, "read_imported_syslog_segment", changed_after_first)
        try:
            rejected = client.get(ap_path, params=q, headers=headers)
            assert rejected.status_code in (403, 503) and "items" not in rejected.json()
        finally:
            ledger_path.write_bytes(original_ledger)
            monkeypatch.setattr(transfer, "read_imported_syslog_segment", actual_reader)

        # The second peer segment cannot inherit the first segment's Raw proof.
        target_raw = recipient.directory / "raw" / expected["items"][1]["raw_locator"]
        original_raw = target_raw.read_bytes()
        target_raw.write_bytes(original_raw+b"x")
        try:
            rejected = client.get(ap_path, params=q, headers=headers)
            assert rejected.status_code in (403, 503) and "items" not in rejected.json()
            replay_rejected = client.get(ap_path, params=raw_query, headers=headers)
            assert replay_rejected.status_code in (403, 503) and replay_rejected.content != data
        finally:
            target_raw.write_bytes(original_raw)

        stats.clear()
        assert client.get(ap_path, params=q, headers=headers).json()==expected
        assert len(stats)==1
        # A new page reopens and independently validates the ledger, and an
        # exact continuation yields every original event with no duplication.
        stats.clear()
        items=[]
        cursor={}
        for index in range(segment_count):
            response=client.get(ap_path,params=q|{"scan_limit":1}|cursor,headers=headers).json()
            assert len(response["items"])==1
            items.extend(response["items"])
            if index + 1 == segment_count:
                assert not response["has_more"] and response["next_cursor"] is None
            else:
                assert response["has_more"]
                cursor={f"after_{key}":str(value) for key,value in response["next_cursor"].items()}
        assert items==expected["items"] and len(stats)==segment_count
        if not benchmark:
            return
        if not Path("/proc/self/statm").exists():
            return
        import resource

        def previous_reader(*args,**kwargs):
            kwargs.pop("_page_ledger",None)
            return actual_reader(*args,**kwargs)
        def rss_kib():
            return int(Path("/proc/self/statm").read_text().split()[1])*os.sysconf("SC_PAGE_SIZE")//1024
        measures={name:{"page_ms":[],"decode_ms":[],"calls":[],"rss_start":[],"rss_end":[]} for name in ("prior","shared")}
        for index in range(20):
            for name in (("prior","shared") if index%2==0 else ("shared","prior")):
                monkeypatch.setattr(transfer,"read_imported_syslog_segment",previous_reader if name=="prior" else actual_reader)
                result=measures[name]
                stats.clear(); result["rss_start"].append(rss_kib()); t=time.perf_counter_ns()
                response=client.get(ap_path,params=q,headers=headers)
                result["page_ms"].append((time.perf_counter_ns()-t)/1e6)
                assert response.json()==expected
                result["rss_end"].append(rss_kib()); result["calls"].append(len(stats)); result["decode_ms"].append(sum(stats)/1e6)
        for name, result in measures.items():
            timings=result["page_ms"]; result["p50"]=statistics.median(timings)
            result["p95"]=sorted(timings)[18]
            result["decode_p50"]=statistics.median(result["decode_ms"])
            result["rss_boundary_minmax_kib"]=(min(result["rss_start"]+result["rss_end"]),max(result["rss_start"]+result["rss_end"]))
        print("BENCH", {"ledger_bytes":ledger_path.stat().st_size,"samples":measures,"rss_high_water_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
