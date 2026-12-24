"""Ground mixed finite native fixture, separate from Syslog ownership."""
import pytest
from fastapi.testclient import TestClient
from netconsole.application.rail_transit import (
    v2_persistent_syslog_raw_run as raw,
    v2_persistent_syslog_history as history,
    v2_persistent_syslog_segment as segment,
)
from netconsole.backend import v2_product_syslog_evidence as evidence
from netconsole.backend import v2_persistent_catalog as catalog
from test_v2_product_runtime_heartbeat import runtime_site_fixture, enrolled  # noqa: F401
from test_v2_product_heartbeat_approval import _wait

@pytest.mark.parametrize("continuous,cancel,partial_failure",[
    (False,False,False),(False,True,False),(True,False,False),(True,True,False),
    (True,False,True),
])
def test_continuous_mixed_finite_batches_overlap_only_independent_device(monkeypatch,tmp_path,enrolled,cancel,continuous,partial_failure):
    """Real native QP/HB owners share two slots, but never submit colliding devices concurrently."""
    import json
    from threading import Event,Lock
    from concurrent.futures import ThreadPoolExecutor
    from netconsole.application.rail_transit import (
        v2_persistent_heartbeat_desktop as adapter,
        v2_persistent_quick_ping_facts as qp_facts,v2_persistent_quick_ping_raw as qp_raw,
        v2_persistent_quick_ping_runner as qp_runner,v2_persistent_quick_ping_raw_provision as qp_provision,
        v2_persistent_quick_ping_native as qp_native,
    )
    from netconsole.backend import electron_integer_quick_ping as qp_desktop
    from test_v2_product_heartbeat_approval import _Child
    from test_v2_persistent_heartbeat import _STAMP
    from test_v2_persistent_collector_lease import _RAW_TIME
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment,qp_facts,qp_raw,qp_runner,qp_provision):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence,qp_raw,qp_provision):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(qp_desktop,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    qp_entered,hb_independent_entered,release_qp,qp_exited=Event(),Event(),Event(),Event()
    overlap_verified=Event();qp_refill_entered=Event()
    active=set()
    lock=Lock()
    started=[]
    class QuickChild:
        def __init__(self,target):self.target=target
        def records(self):
            device=44 if self.target=="192.0.2.4" else 11
            with lock:
                assert device not in active
                active.add(device);started.append(("QP",device))
                if device==44:
                    assert 11 in active and 33 not in active
                    qp_refill_entered.set()
            try:
                for i in range(3):
                    yield (json.dumps({"resp":{"host":self.target,"seq":i,"size":72,"rtt":.1}})+"\n").encode(),_RAW_TIME,100
                    if i==0 and device==44 and partial_failure:
                        raise OSError("injected incomplete native capture")
                    if i==0 and device==11:
                        qp_entered.set()
                        assert hb_independent_entered.wait(8),"independent HB was delayed behind QP"
                        assert release_qp.wait(10)
                yield (json.dumps({"summary":{"host":self.target,"xmt":3,"rcv":3,"loss":0}})+"\n").encode(),"2026-12-21T00:01:01.123+08:00",100
            finally:
                with lock:active.remove(device)
                if device==11:qp_exited.set()
        def request_stop(self):release_qp.set()
        def finish(self):return 0
    monkeypatch.setattr(qp_native,"_spawn_desktop",lambda target,*_:QuickChild(target))
    def fping(**kwargs):
        target=kwargs["target"];device=33 if target=="192.0.2.3" else 11
        with lock:
            assert device not in active, "same device concurrent native owner"
            active.add(device);started.append(("HB",device))
        try:
            kwargs["process_observer"](_Child())
            if device==33:
                hb_independent_entered.set()
                assert qp_entered.wait(8),"QP did not overlap independent Heartbeat"
                with lock:assert active=={11,33}
            else:assert qp_exited.is_set(),"colliding Heartbeat started before QP exit"
            kwargs["persist_timed_output"](json.dumps({"resp":{"host":target,"seq":1,"rtt":4.25}}).encode(),_STAMP,kwargs["timeout_ms"])
            if device==33:overlap_verified.set()
            if cancel and device==33:assert kwargs["stop_event"].wait(10)
            return iter(())
        finally:
            with lock:active.remove(device)
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        plan={"quick_ping_targets":[chosen] if cancel else [chosen,{"device_id":"44","address_id":"24"}],"heartbeat_targets":[{"device_id":"33","address_id":"23"},{"device_id":"11","address_id":"21"}],
              "syslog":False,"syslog_revision":None,**({"period_seconds":3600} if continuous else {})}
        executor=ThreadPoolExecutor(max_workers=1)
        future=executor.submit(client.post,"/api/v2/integer/unattended/start",params=scope,headers=headers,json=plan)
        try:
            if continuous:
                accepted=future.result(timeout=5)
                assert accepted.status_code==202,accepted.text
            assert qp_entered.wait(8) and hb_independent_entered.wait(8) and overlap_verified.wait(8)
            status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            assert status["heartbeat_batch"]["items"][1]["state"]=="NOT_STARTED"
            assert status["heartbeat_batch"]["items"][1]["reason"]=="WAITING_FOR_QUICK_PING_DEVICE"
            if cancel:
                if continuous:
                    # A failing single-owner stop request must not keep the
                    # actual independent native Heartbeat batch running or
                    # let the aggregate claim a clean shutdown.
                    from netconsole.backend.v2_persistent_heartbeat import _HeartbeatProductOwner
                    original_signal=_HeartbeatProductOwner.request_shutdown
                    def failed_signal(owner):
                        if owner._application is None:
                            raise OSError("injected native stop failure")
                        return original_signal(owner)
                    with monkeypatch.context() as fault:
                        fault.setattr(_HeartbeatProductOwner,"request_shutdown",failed_signal)
                        stop=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
                        assert stop.status_code==202,stop.text
                        assert stop.json()["state"]=="DRAIN_PENDING"
                        _wait(lambda: not active)
                        assert client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==202
                else:
                    stop=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
                    assert stop.status_code in {200,202},stop.text
            else:
                assert qp_refill_entered.wait(8),"independent HB completion did not release its slot to a queued QP device"
                release_qp.set()
                if continuous:
                    if partial_failure:
                        _wait(lambda:client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["cycle"]["state"]=="FAILED")
                    else:
                        _wait(lambda:client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["cycle"]["rounds_completed"]==1)
                else:
                    accepted=future.result(timeout=10)
                    assert accepted.status_code==202,accepted.text
                result=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
                assert result["heartbeat_batch"]["complete_windows"]
                assert [r["observed"] for r in result["heartbeat_batch"]["items"]]==[1,1]
                if partial_failure:
                    assert not result["cycle"]["active"] and result["cycle"]["rounds_started"]==1 and result["cycle"]["rounds_completed"]==0
                    assert result["cycle"]["fault"]=="QUICK_PING_ROUND_INCOMPLETE"
                    assert result["cycle"]["last_results"]==[{"owner":"quick_ping","status":"PARTIAL"},{"owner":"heartbeat","status":"PARTIAL"}]
                    assert result["owners"]["quick_ping"]["state"]=="PARTIAL"
                    assert result["owners"]["heartbeat"]["state"]=="PARTIAL"
                    batch=client.get("/api/v2/integer/quick-ping/batch/status",params=scope,headers=headers).json()
                    assert batch["status"]=="partial" and not batch["drain_unconfirmed"]
                    assert batch["items"][0]["state"]=="COMPLETED" and batch["items"][0]["facts"]==3
                    assert batch["items"][1]["state"]=="FAILED_UNCONFIRMED" and batch["items"][1]["facts"] is None
                    assert batch["items"][1]["raw_records"]>=1 and batch["items"][1]["persisted_state"]!="COMPLETED"
                elif continuous:
                    assert result["cycle"]["last_results"]==[{"owner":"quick_ping","status":"COMPLETED"},{"owner":"heartbeat","status":"PARTIAL"}]
                    # The shared Quick Ping owner remains reserved during the
                    # real continuation's WAITING period; another workspace
                    # must not overwrite its results or cancel its next round.
                    before=client.get("/api/v2/integer/quick-ping/batch/status",params=scope,headers=headers).json()
                    assert client.post("/api/v2/integer/quick-ping/batch/start",params=scope,headers=headers,json={"targets":[chosen]}).status_code==409
                    assert client.post("/api/v2/integer/quick-ping/start",params=scope,headers=headers,json=chosen).status_code==409
                    assert client.post("/api/v2/integer/quick-ping/batch/stop",params=scope,headers=headers).status_code==409
                    assert client.get("/api/v2/integer/quick-ping/batch/status",params=scope,headers=headers).json()==before
                else:
                    assert accepted.json()["start_results"]==[{"owner":"quick_ping","status":"ACCEPTED"},{"owner":"heartbeat","status":"PARTIAL"}]
        finally:
            release_qp.set()
            _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200)
            executor.shutdown(wait=True)
        terminal=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
        assert not terminal["cycle"]["active"] and terminal["state"]=="DRAINED"
        assert not active
        rows=terminal["heartbeat_batch"]["items"]
        if cancel:
            assert ("HB",11) not in started and rows[1]["run_id"] is None and rows[1]["state"]=="NOT_STARTED"
        else:
            assert started.index(("HB",11))>started.index(("QP",11))

def test_aggregate_stop_waits_for_unadmitted_preflight_request(monkeypatch,tmp_path,enrolled):
    """A blocked preflight still owns its request, even with zero native tickets."""
    from threading import Event
    from concurrent.futures import ThreadPoolExecutor
    owned,leaf,_,__,___=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    entered,release=Event(),Event()
    original=owned.preview_target
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        def preview(device,address):
            entered.set()
            assert release.wait(8)
            return original(device,address)
        monkeypatch.setattr(owned,"preview_target",preview)
        plan={"quick_ping_targets":[chosen],"heartbeat_targets":[],"syslog":False,"syslog_revision":None}
        executor=ThreadPoolExecutor(max_workers=1)
        future=executor.submit(client.post,"/api/v2/integer/unattended/start",params=scope,headers=headers,json=plan)
        try:
            assert entered.wait(5)
            status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            stopped=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
            assert stopped.status_code==202,stopped.text
            assert not status["aggregate_start_available"] and status["aggregate_request_pending"]
            assert stopped.json()["state"]=="DRAIN_PENDING" and stopped.json()["aggregate_request_pending"]
            assert not future.done()
        finally:
            release.set()
            result=future.result(timeout=8)
            executor.shutdown(wait=True)
        assert result.status_code==409,result.text
        _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200)
        terminal=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
        assert terminal["state"]=="DRAINED" and not terminal["aggregate_request_pending"] and not terminal["live_targets"]
        tasks=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
        assert tasks["quick_ping_task"]=={"status":"NOT_BOUND","task":None} and not tasks["quick_ping_batch_tasks"] and not tasks["other_runs"]

def test_aggregate_stop_waits_for_direct_batch_request_before_admission(monkeypatch,tmp_path,enrolled):
    """Direct Quick Ping owns the actual request even before native batch entry."""
    from threading import Event
    from concurrent.futures import ThreadPoolExecutor
    from netconsole.backend.v2_product_quick_ping_batch import ProductQuickPingBatch
    owned,_,__,___,____=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    entered,release=Event(),Event()
    original=ProductQuickPingBatch.start
    def delayed_start(batch,*args,**kwargs):
        entered.set()
        assert release.wait(8)
        return original(batch,*args,**kwargs)
    monkeypatch.setattr(ProductQuickPingBatch,"start",delayed_start)
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        executor=ThreadPoolExecutor(max_workers=1)
        future=executor.submit(client.post,"/api/v2/integer/quick-ping/batch/start",params=scope,headers=headers,json={"targets":[chosen]})
        try:
            assert entered.wait(5)
            stopped=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
            assert stopped.status_code==202,stopped.text
            assert stopped.json()["state"]=="DRAIN_PENDING" and not future.done()
        finally:
            release.set()
            result=future.result(timeout=8)
            executor.shutdown(wait=True)
        assert result.status_code==409,result.text
        _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200)
        tasks=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
        assert tasks["quick_ping_task"]=={"status":"NOT_BOUND","task":None} and not tasks["quick_ping_batch_tasks"]

def test_heartbeat_only_continuation_does_not_reserve_quick_ping(monkeypatch,tmp_path,enrolled):
    """Owner reservation protects only selected operations, not the entire site."""
    import json
    from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as adapter
    from test_v2_product_heartbeat_approval import _Child
    from test_v2_persistent_heartbeat import _STAMP
    owned,_,__,___,____=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")

    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](json.dumps({"resp":{"host":kwargs["target"],"seq":1,"rtt":4.25}}).encode(),_STAMP,kwargs["timeout_ms"])
        return iter(())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        plan={"quick_ping_targets":[],"heartbeat_targets":[{"device_id":"33","address_id":"23"}],
              "syslog":False,"syslog_revision":None,"period_seconds":3600}
        assert client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,json=plan).status_code==202
        try:
            _wait(lambda:client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["cycle"]["rounds_completed"]==1)
            # Reach the independent batch's real input validation, rather
            # than an erroneous 409 from the unrelated Heartbeat cycle.
            assert client.post("/api/v2/integer/quick-ping/batch/start",params=scope,headers=headers,json={"targets":[]}).status_code==400
            assert client.post("/api/v2/integer/quick-ping/batch/stop",params=scope,headers=headers).status_code==200
            status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            assert status["cycle"]["active"] and status["cycle"]["rounds_completed"]==1
        finally:
            _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200)


def test_batched_ground_selection_rejects_over_limit_duplicates_and_other_scope_before_admission(monkeypatch,tmp_path,enrolled):
    owned,_,__,___,____=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        for address,role in (("21","PRIMARY"),("22","BACKUP")):
            preview=client.get("/api/v2/integer/quick-ping/target",params=scope|{"device_id":"11","address_id":address},headers=headers)
            assert preview.status_code==200 and preview.json()["role"]==role
            assert str(preview.json()["address_id"])==address
        assert client.get("/api/v2/integer/quick-ping/target",params=scope|{"device_id":"11","address_id":"23"},headers=headers).status_code==403
        def forbidden(*_):
            pytest.fail("invalid batch must fail before owner target preview")
        monkeypatch.setattr(owned,"preview_target",forbidden)
        plan={"quick_ping_targets":[chosen],"heartbeat_targets":[],"syslog":False,"syslog_revision":None}
        oversized=[{"device_id":str(index+1),"address_id":str(index+101)} for index in range(65)]
        for bad in (plan|{"quick_ping_targets":oversized},plan|{"heartbeat_targets":oversized},
                    plan|{"quick_ping_targets":[chosen,chosen]},plan|{"heartbeat_targets":[chosen,chosen]}):
            assert client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,json=bad).status_code==400
        assert client.post("/api/v2/integer/unattended/start",params=scope|{"site_id":"999999"},headers=headers,json=plan).status_code==409
        tasks=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
        assert tasks["quick_ping_task"]=={"status":"NOT_BOUND","task":None}
        assert not tasks["quick_ping_batch_tasks"] and not tasks["heartbeat_batch_windows"] and not tasks["other_runs"]


def test_ground_real_disk_pressure_readback_refuses_new_batch_without_losing_stop(monkeypatch,tmp_path,enrolled):
    from types import SimpleNamespace
    from netconsole.backend import v2_persistent_collection_admission as budgets
    owned,_,__,___,____=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        monkeypatch.setattr(budgets,"disk_usage",lambda _:SimpleNamespace(free=0))
        ready=client.get("/api/v2/integer/ready",headers=headers).json()
        assert ready["collection_disk_resources"]["action"]=="STOP_CAPTURE"
        assert ready["collection_disk_resources"]["free_bytes"]==0
        assert "DISK_RESERVE" in ready["collection_disk_resources"]["reasons"]
        result=client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,
            json={"quick_ping_targets":[chosen],"heartbeat_targets":[],"syslog":False,"syslog_revision":None})
        assert result.status_code==503,result.text
        tasks=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
        assert not tasks["quick_ping_batch_tasks"] and not tasks["other_runs"]
        assert client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200
