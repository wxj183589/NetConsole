"""Actual bounded child processes using isolated local fixtures, no network."""
from threading import Event,Thread
import subprocess
import sys
from fastapi.testclient import TestClient

from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.backend import v2_local_host_diagnostic as diagnostic
from test_v2_runtime_metadata_write import admitted  # noqa:F401


def test_host_diagnostic_native_http_owned_process_output_stop_timeout(admitted,monkeypatch):
    owner=admitted.owner
    headers={"x-netconsole-session":"a"*32}
    base="/api/v2/integer/local-diagnostic/host/"
    scope={"site_id":"8","requested_launch_id":owner.launch_id}
    before={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    real_popen=subprocess.Popen
    processes=[]
    spawned=Event()
    mode=["normal"]
    def fixture(kind,target):
        assert (kind,target) in {("dns","localhost"),("traceroute","127.0.0.1"),("single_ping","127.0.0.1"),("interfaces","local"),("iperf_client","127.0.0.1:5201"),("wireless_scan","local")}
        if mode[0]=="wireless":
            return [sys.executable,"-c","print('SSID 1 : demo\\n    Authentication : WPA2-Personal\\n    Encryption : CCMP\\n    BSSID 1 : 02:00:00:00:00:01\\n        Signal : 90%\\n        Radio type : 802.11ac\\n        Channel : 36\\nSSID 2 : =2+2\\n    BSSID 1 : 02:00:00:00:00:02\\n        Signal : 50%')"]
        if mode[0]=="pending":
            return [sys.executable,"-c","import time; print('pending',flush=True); time.sleep(20)"]
        if mode[0]=="fail":
            return [sys.executable,"-c","print('diagnostic failed');raise SystemExit(2)"]
        if mode[0]=="overflow":
            return [sys.executable,"-c","print('x'*1000000)"]
        return [sys.executable,"-c","print('isolated local fixture output')"]
    def spawn(*args,**kwargs):
        process=real_popen(*args,**kwargs)
        processes.append(process)
        spawned.set()
        return process
    monkeypatch.setattr(diagnostic,"host_diagnostic_command",fixture)
    monkeypatch.setattr(diagnostic.subprocess,"Popen",spawn)
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        token="1"*32
        dns={"request_token":token,"target":"localhost"}
        trace={"request_token":token,"target":"127.0.0.1"}
        assert client.post(base+"dns",params=scope,json=dns).status_code==401
        assert client.post(base+"dns",params=scope|{"requested_launch_id":"b"*32},headers=headers,json=dns).status_code==409
        assert client.post(base+"dns",params=scope,headers=headers,json=dns|{"target":"localhost\nextra"}).status_code==422
        assert client.post(base+"traceroute",params=scope,headers=headers,json=trace|{"target":"224.0.0.1"}).status_code==422
        assert client.post(base+"dns",params=scope,headers=headers,json=dns).json()["result"]["output"]=="isolated local fixture output"
        assert client.post(base+"traceroute",params=scope,headers=headers,json=trace).json()["result"]["status"]=="completed"
        for invalid in ("224.0.0.1","255.255.255.255","0.0.0.0","::","fe80::1%1","127.0.0.1 -n 1000","localhost"):
            count=len(processes)
            assert client.post(base+"single_ping",params=scope,headers=headers,json=trace|{"target":invalid}).status_code==422
            assert len(processes)==count
        ping=client.post(base+"single_ping",params=scope,headers=headers,json=trace).json()
        assert ping["kind"]=="single_ping" and ping["target"]=="127.0.0.1" and ping["result"]["output"]=="isolated local fixture output"
        assert client.post(base+"interfaces",params=scope,headers=headers,json=trace).status_code==422
        local=client.post(base+"interfaces",params=scope,headers=headers,json=trace|{"target":"local"}).json()
        assert local["kind"]=="interfaces" and local["target"]=="local" and local["result"]["output"]=="isolated local fixture output"
        mode[0]="wireless"
        assert client.post(base+"wireless_scan",params=scope,headers=headers,json=trace).status_code==422
        scan=client.post(base+"wireless_scan",params=scope,headers=headers,json=trace|{"target":"local"}).json()["result"]
        wireless=scan["wireless"]
        assert wireless["status"]=="observed" and len(wireless["rows"])==2
        assert wireless["rows"][0]=={"ssid":"demo","bssid":"02:00:00:00:00:01","quality":90,"channel":36,"phy_type":"802.11ac","auth":"WPA2-Personal","encryption":"CCMP"}
        assert wireless["rows"][1]["ssid"]=="=2+2"
        export="/api/v2/integer/local-diagnostic/wireless-export"
        query=scope|{"scan_ref":wireless["scan_ref"],"rows":"1","format":"csv"}
        assert client.get(export,params=query).status_code==401
        for changed in ({"site_id":"9"},{"scan_ref":"f"*32},{"requested_launch_id":"b"*32},{"rows":"2"}):
            assert client.get(export,params=query|changed,headers=headers).status_code==409
        for changed in ({"rows":"1,1"},{"rows":""},{"rows":"01"},{"format":"pdf"},{"extra":"unsupported"}):
            assert client.get(export,params=query|changed,headers=headers).status_code==422
        csv_result=client.get(export,params=query,headers=headers)
        assert csv_result.status_code==200 and csv_result.headers["cache-control"]=="no-store"
        from hashlib import sha256
        assert csv_result.headers["x-netconsole-wireless-sha256"]==sha256(csv_result.content).hexdigest()
        import csv,io
        parsed=list(csv.reader(io.StringIO(csv_result.content.decode("utf-8-sig"))))
        assert len(parsed)==2 and parsed[1][5:8]==["'=2+2","02:00:00:00:00:02","50"]
        assert wireless["observed_at_utc"]==parsed[1][1] and "demo" not in csv_result.text
        xlsx=client.get(export,params=query|{"format":"xlsx"},headers=headers)
        assert xlsx.status_code==200 and xlsx.headers["content-type"]=="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        from openpyxl import load_workbook
        sheet=load_workbook(io.BytesIO(xlsx.content)).active
        assert sheet.max_row==2 and sheet["F2"].value=="=2+2" and sheet["F2"].data_type=="s"
        assert sheet["G2"].value=="02:00:00:00:00:02"
        mode[0]="normal"
        empty=client.post(base+"wireless_scan",params=scope,headers=headers,json=trace|{"target":"local"}).json()["result"]
        assert empty["wireless"]=={"status":"not_parsed","rows":[]}
        assert client.get(export,params=query,headers=headers).status_code==409
        mode[0]="overflow"
        capped=client.post(base+"wireless_scan",params=scope,headers=headers,json=trace|{"target":"local"}).json()["result"]
        assert capped["wireless"]=={"status":"truncated","rows":[]}
        mode[0]="fail"
        denied=client.post(base+"wireless_scan",params=scope,headers=headers,json=trace|{"target":"local"}).json()["result"]
        assert denied["wireless"]=={"status":"unavailable","rows":[]}
        mode[0]="normal"
        traffic={"request_token":token,"target":"127.0.0.1:5201"}
        count=len(processes)
        for invalid in (traffic,traffic|{"authorized":False},traffic|{"authorized":1}):
            assert client.post(base+"iperf_client",params=scope,headers=headers,json=invalid).status_code==422
            assert len(processes)==count
        actual=client.post(base+"iperf_client",params=scope,headers=headers,json=traffic|{"authorized":True}).json()
        assert actual["kind"]=="iperf_client" and actual["target"]==traffic["target"] and actual["result"]["output"]=="isolated local fixture output"
        mode[0]="pending";spawned.clear()
        traffic_results=[]
        second_traffic=traffic|{"request_token":"3"*32}
        traffic_thread=Thread(target=lambda:traffic_results.append(client.post(base+"iperf_client",params=scope,headers=headers,json=second_traffic|{"authorized":True})))
        traffic_thread.start();assert spawned.wait(3)
        assert client.post(base+"dns",params=scope,headers=headers,json=dns).status_code==409
        assert client.post(base+"dns/stop",params=scope,headers=headers,json={"request_token":token}).json()["status"]=="not_owned"
        assert client.post(base+"iperf_client/stop",params=scope,headers=headers,json={"request_token":token}).json()["status"]=="not_owned"
        assert processes[-1].poll() is None
        assert client.post(base+"iperf_client/stop",params=scope,headers=headers,json={"request_token":second_traffic["request_token"]}).json()["status"]=="requested"
        traffic_thread.join(4);assert not traffic_thread.is_alive()
        assert traffic_results[0].json()["request_token"]==second_traffic["request_token"]
        assert traffic_results[0].json()["result"]["status"]=="cancelled" and processes[-1].poll() is not None and processes[-1].stdout.closed
        mode[0]="normal"
        assert client.post(base+"iperf_client",params=scope,headers=headers,json=traffic|{"request_token":"4"*32,"authorized":True}).json()["result"]["status"]=="completed"
        mode[0]="fail"
        failed=client.post(base+"dns",params=scope,headers=headers,json=dns).json()["result"]
        assert failed["status"]=="failed" and failed["returncode"]==2
        mode[0]="overflow"
        bounded=client.post(base+"dns",params=scope,headers=headers,json=dns).json()["result"]
        assert bounded["output_truncated"] and len(bounded["output"])==diagnostic._MAX_OUTPUT
        mode[0]="pending";spawned.clear()
        output=[]
        thread=Thread(target=lambda:output.append(client.post(base+"single_ping",params=scope,headers=headers,json=trace)))
        thread.start();assert spawned.wait(3)
        assert client.post(base+"traceroute",params=scope,headers=headers,json=trace).status_code==409
        assert client.post(base+"traceroute/stop",params=scope,headers=headers,json={"request_token":token}).json()["status"]=="not_owned"
        assert client.post(base+"single_ping/stop",params=scope,headers=headers,json={"request_token":"2"*32}).json()["status"]=="not_owned"
        assert processes[-1].poll() is None
        assert client.post(base+"single_ping/stop",params=scope,headers=headers,json={"request_token":token}).json()["status"]=="requested"
        thread.join(4);assert not thread.is_alive()
        assert output[0].json()["result"]["status"]=="cancelled"
        assert processes[-1].poll() is not None and processes[-1].stdout.closed
        monkeypatch.setattr(diagnostic,"_TIMEOUT",0.15)
        timeout=client.post(base+"traceroute",params=scope,headers=headers,json=trace).json()["result"]
        assert timeout["status"]=="timeout" and processes[-1].poll() is not None and processes[-1].stdout.closed
        mode[0]="normal"
        assert client.post(base+"dns",params=scope,headers=headers,json=dns).json()["result"]["status"]=="completed"
        mode[0]="pending";spawned.clear();output.clear()
        monkeypatch.setattr(diagnostic,"_TIMEOUT",25)
        thread=Thread(target=lambda:output.append(client.post(base+"dns",params=scope,headers=headers,json=dns)))
        thread.start();assert spawned.wait(3)
        app.state.request_quick_ping_shutdown()
        thread.join(4);assert not thread.is_alive()
        assert output[0].json()["result"]["status"]=="cancelled"
        assert app.state.probe_owned_shutdown()=="closed"
    assert all(p.poll() is not None and p.stdout.closed for p in processes)
    assert all(p.read_bytes()==raw for p,raw in before.items())


def test_native_utilities_unavailable_is_not_fake_result(admitted):
    import os
    if os.name=="nt":return
    owner=admitted.owner
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        response=client.post("/api/v2/integer/local-diagnostic/host/dns",
            params={"site_id":"8","requested_launch_id":owner.launch_id},
            headers={"x-netconsole-session":"a"*32},json={"request_token":"1"*32,"target":"localhost"})
        assert response.status_code==422 and "缺少" in response.json()["detail"]


def test_uncertain_native_process_keeps_exact_owner_until_recovery(monkeypatch):
    monkeypatch.setattr(diagnostic,"host_diagnostic_command",lambda *_:[sys.executable,"-c","import time;time.sleep(20)"])
    runner=diagnostic.LocalHostDiagnostic()
    real_join=runner._join
    attempts=[]
    def unconfirmed_once(process,capture):
        attempts.append(process)
        return False if len(attempts)==1 else real_join(process,capture)
    monkeypatch.setattr(runner,"_join",unconfirmed_once)
    monkeypatch.setattr(diagnostic,"_TIMEOUT",0.15)
    result=runner.run("dns","a"*32,"localhost")
    assert result["status"]=="drain_unconfirmed"
    process=attempts[0]
    try:
        assert process.poll() is None
        assert runner.stop("traceroute","a"*32)=="not_owned"
        assert runner.stop("dns","b"*32)=="not_owned"
        assert runner.stop("dns","a"*32)=="drained"
        assert process.poll() is not None and process.stdout.closed
        assert runner.stop("dns","a"*32)=="not_owned"
    finally:
        if process.poll() is None:
            process.kill();process.wait()


def test_repeat_ping_actual_owned_child_scope_and_bounded_stop(admitted,monkeypatch):
    owner=admitted.owner
    headers={"x-netconsole-session":"a"*32}
    base="/api/v2/integer/local-diagnostic/host/"
    scope={"site_id":"8","requested_launch_id":owner.launch_id}
    token="7"*32
    payload={"request_token":token,"target":"127.0.0.1","count":4}
    captured=[]
    spawned=Event()
    pending=[False]
    raw_popen=subprocess.Popen
    def fixture(kind,target,*,count):
        assert (kind,target,count)==("repeat_ping","127.0.0.1",4)
        return [sys.executable,"-c","import time; print('fixture exact response',flush=True)"+("; time.sleep(20)" if pending[0] else "")]
    def spawn(*args,**kwargs):
        child=raw_popen(*args,**kwargs);captured.append(child);spawned.set();return child
    monkeypatch.setattr(diagnostic,"host_diagnostic_command",fixture)
    monkeypatch.setattr(diagnostic.subprocess,"Popen",spawn)
    before={p:p.read_bytes() for p in admitted.site.directory.glob("*.sqlite3")}
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,
        runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as client:
        for changed in ({"count":True},{"count":1},{"count":11},{"count":"4"},{"count":4.5},{"target":"127.0.0.0/24"},{"target":"224.0.0.1"},{"extra":0}):
            assert client.post(base+"repeat_ping",params=scope,headers=headers,json=payload|changed).status_code==422
        assert client.post(base+"repeat_ping",params=scope,json=payload).status_code==401
        assert client.post(base+"repeat_ping",params=scope|{"site_id":"9"},headers=headers,json=payload).status_code==409
        assert not captured
        result=client.post(base+"repeat_ping",params=scope,headers=headers,json=payload).json()
        assert result["count"]==4 and result["target"]==payload["target"] and result["result"]["output"]=="fixture exact response"
        pending[0]=True;spawned.clear()
        results=[]
        thread=Thread(target=lambda:results.append(client.post(base+"repeat_ping",params=scope,headers=headers,json=payload)))
        thread.start();assert spawned.wait(3)
        assert client.post(base+"repeat_ping",params=scope,headers=headers,json=payload).status_code==409
        assert client.post(base+"single_ping/stop",params=scope,headers=headers,json={"request_token":token}).json()["status"]=="not_owned"
        assert client.post(base+"repeat_ping/stop",params=scope,headers=headers,json={"request_token":"8"*32}).json()["status"]=="not_owned"
        assert captured[-1].poll() is None
        assert client.post(base+"repeat_ping/stop",params=scope,headers=headers,json={"request_token":token}).json()["status"]=="requested"
        thread.join(4);assert not thread.is_alive()
        assert results[0].json()["result"]["status"]=="cancelled"
    assert all(p.poll() is not None and p.stdout.closed for p in captured)
    assert all(p.read_bytes()==raw for p,raw in before.items())
