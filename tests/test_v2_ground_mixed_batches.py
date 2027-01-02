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

@pytest.mark.parametrize("continuous,cancel,partial_failure,external_slot,benchmark,local_stop",[
    (False,False,False,False,False,False),(False,True,False,False,False,False),(True,False,False,False,False,False),(True,True,False,False,False,False),
    (True,False,True,False,False,False),(True,False,False,True,False,False),(True,False,False,True,True,False),(True,True,False,False,False,True),
])
def test_continuous_mixed_finite_batches_overlap_only_independent_device(monkeypatch,tmp_path,enrolled,cancel,continuous,partial_failure,external_slot,benchmark,local_stop):
    """Real native QP/HB owners share two slots, but never submit colliding devices concurrently."""
    import json
    from time import monotonic,sleep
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
    timings={}
    scheduled=[]
    if external_slot:
        from contextlib import contextmanager
        original_scheduler=catalog.open_catalog_collection_scheduler
        @contextmanager
        def capture_scheduler(*args,**kwargs):
            with original_scheduler(*args,**kwargs) as scheduler:
                scheduled.append(scheduler)
                yield scheduler
        monkeypatch.setattr(catalog,"open_catalog_collection_scheduler",capture_scheduler)
    class QuickChild:
        def __init__(self,target):self.target=target
        def records(self):
            device=44 if self.target=="192.0.2.4" else 11
            with lock:
                assert device not in active
                active.add(device);started.append(("QP",device));timings[("QP",device)]=[monotonic()]
                if device==44:
                    if not benchmark:assert 11 in active and 33 not in active
                    qp_refill_entered.set()
            try:
                for i in range(3):
                    yield (json.dumps({"resp":{"host":self.target,"seq":i,"size":72,"rtt":.1}})+"\n").encode(),_RAW_TIME,100
                    if i==0 and device==44 and partial_failure:
                        raise OSError("injected incomplete native capture")
                    if i==0 and device==11:
                        qp_entered.set()
                        if benchmark:sleep(.7)
                        else:
                            assert hb_independent_entered.wait(8),"independent HB was delayed behind QP"
                            assert release_qp.wait(10)
                    if i==0 and device==44 and benchmark:sleep(.1)
                yield (json.dumps({"summary":{"host":self.target,"xmt":3,"rcv":3,"loss":0}})+"\n").encode(),"2026-12-21T00:01:01.123+08:00",100
            finally:
                with lock:active.remove(device);timings[("QP",device)].append(monotonic())
                if device==11:qp_exited.set()
        def request_stop(self):release_qp.set()
        def finish(self):return 0
    monkeypatch.setattr(qp_native,"_spawn_desktop",lambda target,*_:QuickChild(target))
    def fping(**kwargs):
        target=kwargs["target"];device=33 if target=="192.0.2.3" else 11
        with lock:
            assert device not in active, "same device concurrent native owner"
            active.add(device);started.append(("HB",device));timings[("HB",device)]=[monotonic()]
        try:
            kwargs["process_observer"](_Child())
            if device==33:
                hb_independent_entered.set()
                if benchmark:sleep(.5)
                else:
                    assert qp_entered.wait(8),"QP did not overlap independent Heartbeat"
                    with lock:assert active=={11,33}
            else:
                assert qp_exited.is_set(),"colliding Heartbeat started before QP exit"
                if benchmark:sleep(.1)
            kwargs["persist_timed_output"](json.dumps({"resp":{"host":target,"seq":1,"rtt":4.25}}).encode(),_STAMP,kwargs["timeout_ms"])
            if device==33:overlap_verified.set()
            if cancel and device==33:assert kwargs["stop_event"].wait(10)
            return iter(())
        finally:
            with lock:active.remove(device);timings[("HB",device)].append(monotonic())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    external_entered,external_release=Event(),Event()
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        external_future=None
        if external_slot:
            def external_capture(stop):
                external_entered.set()
                assert external_release.wait(12)
                return {"status":"synthetic independent finite owner exited"}
            admission,external_future=scheduled[0].submit("external-finite-owner",f"{owned.enrollment.site_id}:777",
                external_capture,estimated_raw_bytes=1024,owner_token=external_entered)
            assert admission=="ACCEPTED" and external_entered.wait(3)
            assert scheduled[0].budget_snapshot()["dispatched_slots"]==1
        plan={"quick_ping_targets":[chosen] if cancel else [chosen,{"device_id":"44","address_id":"24"}],"heartbeat_targets":[{"device_id":"33","address_id":"23"},{"device_id":"11","address_id":"21"}],
              "syslog":False,"syslog_revision":None,**({"period_seconds":3600} if continuous else {})}
        executor=ThreadPoolExecutor(max_workers=1)
        round_start=monotonic()
        future=executor.submit(client.post,"/api/v2/integer/unattended/start",params=scope,headers=headers,json=plan)
        try:
            if continuous:
                accepted=future.result(timeout=5)
                assert accepted.status_code==202,accepted.text
            if external_slot:
                # One actual scheduler slot is occupied by an independent
                # controlled owner. Whichever mixed worker acquires the
                # second slot, its sibling must not consume a queued ticket.
                _wait(lambda: qp_entered.is_set() or hb_independent_entered.is_set())
                if not benchmark:assert scheduled[0].budget_snapshot()["pending_tickets"]==0
                external_release.set()
                assert external_future.result(timeout=3)["status"].endswith("exited")
            assert qp_entered.wait(8) and hb_independent_entered.wait(8) and overlap_verified.wait(8)
            status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            if not benchmark:
                assert status["heartbeat_batch"]["items"][1]["state"]=="NOT_STARTED"
                assert status["heartbeat_batch"]["items"][1]["reason"]=="WAITING_FOR_QUICK_PING_DEVICE"
            if cancel:
                if local_stop:
                    generation=status["cycle"]["generation"]
                    def stop_local():
                        result=client.post("/api/v2/integer/unattended/cycle/stop",params=scope,headers=headers,json={"generation":generation})
                        assert result.status_code in (200,202),result.text
                        return result.status_code==200
                    _wait(stop_local)
                    result=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
                    assert result["state"]=="OPEN" and result["cycle"]["state"]=="STOPPED" and not result["cycle"]["local_stop_pending"]
                    assert result["aggregate_reserved_owners"]==[] and not active
                    assert result["heartbeat_batch"]["items"][0]["observed"]==1
                elif continuous:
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
                if benchmark:
                    batch=client.get("/api/v2/integer/quick-ping/batch/status",params=scope,headers=headers).json()
                    assert [row["facts"] for row in batch["items"]]==[3,3]
                    assert all(row["persisted_state"]=="COMPLETED" for row in batch["items"])
                    qp,hb=timings[("QP",11)],timings[("HB",33)]
                    overlap=max(0,min(qp[1],hb[1])-max(qp[0],hb[0]))
                    print(f"MIXED_BENCH elapsed_ms={(monotonic()-round_start)*1000:.1f} independent_overlap_ms={overlap*1000:.1f} QP_facts=6 HB_observed=2")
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
            external_release.set()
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
            assert client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["aggregate_reserved_owners"]==["heartbeat"]
            assert client.post("/api/v2/integer/heartbeat/start",params=scope,headers=headers,json=chosen).status_code==409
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


@pytest.mark.parametrize("invalid_second_target",[False,True])
def test_saved_unattended_mr_mesh_plan_routes_two_exact_static_targets_without_partial_start(monkeypatch,tmp_path,enrolled,invalid_second_target):
    import sqlite3
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget,ResourceSample
    from netconsole.backend import v2_product_mesh_cycle as mesh_cycles
    owned,_,__,___,____=runtime_site_fixture(monkeypatch,tmp_path,enrolled)
    # The fixture has two independently addressable devices. Make both MR
    # identities in Static so route preflight exercises the production kind gate.
    with sqlite3.connect(owned.enrollment.root/str(owned.enrollment.site_id)/"static.sqlite3") as db:
        db.execute("UPDATE devices SET kind='mr' WHERE device_id IN (11,33)")
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    starts=[]
    budget=ResourceBudget()
    owner=ProductRuntimeMeshCoordinator(owned,"MR_MESH_LINK",budget=budget,
        sample=lambda:ResourceSample(budget.disk_soft_bytes+1))
    def capture_start(_self,cycle,targets,period,*,stop_group_on_failure):
        assert stop_group_on_failure
        starts.append((cycle,targets,period))
    monkeypatch.setattr(mesh_cycles.ProductMeshCycleGroup,"start",capture_start)
    monkeypatch.setattr(mesh_cycles.ProductMeshCycleGroup,"active",property(lambda _self:False))
    monkeypatch.setattr(mesh_cycles.ProductMeshCycleGroup,"shutdown_drained",property(lambda _self:True))
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment,
        runtime_finite_owners={"MR_MESH_LINK":owner}) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,
            json={"device_id":"11","address_id":"21"}).status_code==200
        plan={"quick_ping_targets":[],"heartbeat_targets":[],
              "mr_mesh_targets":[{"device_id":"11","address_id":"21"},
                                   {"device_id":"33","address_id":"23"}],
              "syslog":False,"syslog_revision":None,"period_seconds":3600}
        submitted=plan if not invalid_second_target else plan|{"mr_mesh_targets":[
            plan["mr_mesh_targets"][0],{"device_id":"44","address_id":"24"}]}
        result=client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,json=submitted)
        if invalid_second_target:
            assert result.status_code==403
            assert starts==[]
            status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            assert status["mr_mesh_cycle"] is None or status["mr_mesh_cycle"]["rounds_started"]==0
            return
        assert result.status_code==202,result.text
        assert len(starts)==1
        cycle_id,targets,period=starts[0]
        assert len(cycle_id)==32 and period==3600
        assert [(target.device_id,target.address_id,target.role,target.address) for target in targets]==[
            ("11","21","PRIMARY","192.0.2.1"),("33","23","PRIMARY","192.0.2.3")]
        assert result.json()["start_results"]==[{"owner":"mr_mesh_link","status":"QUEUED","cycle_id":cycle_id}]
        stopped=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
        assert stopped.status_code in (200,202),stopped.text
        _wait(lambda:not client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["cycle"]["active"])


def test_ground_exact_cycle_stop_does_not_stop_independent_mesh_successor(monkeypatch, tmp_path, enrolled):  # noqa: F811
    import json
    import sqlite3
    from io import StringIO
    from threading import Event, current_thread

    from netconsole.backend import v2_product_mesh_cycle as mesh_cycles
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample

    owned, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled)
    with sqlite3.connect(owned.enrollment.root / str(owned.enrollment.site_id) / "static.sqlite3") as db:
        db.execute("UPDATE devices SET kind='mr' WHERE device_id IN (11,33)")
    budget = ResourceBudget()
    owner = ProductRuntimeMeshCoordinator(
        owned, "MR_MESH_LINK", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1),
    )
    ground_entered = Event()
    fail_ground = Event()
    successor_entered = Event()
    release_successor = Event()
    native_stop_pending = Event()
    release_native_stop = Event()
    native_stop_returned = Event()
    preflight_devices = set()

    def controlled_credential(_self, _store, target):
        if target.device_id not in preflight_devices:
            preflight_devices.add(target.device_id)
            return "fixture-scope"
        if target.device_id == "11":
            ground_entered.set()
            assert fail_ground.wait(10)
            raise PermissionError("injected Ground worker preflight failure")
        successor_entered.set()
        assert release_successor.wait(10)
        return "fixture-scope"

    monkeypatch.setattr(mesh_cycles.ProductMeshCycle, "_credential", controlled_credential)
    stop_if_current = mesh_cycles.ProductMeshCycleGroup.stop_if_current

    def delay_native_stop(group, cycle_id):
        if current_thread().name == "v2-mesh-observation-cycle" and cycle_id != "b" * 32:
            native_stop_pending.set()
            assert release_native_stop.wait(12)
            stop_if_current(group, cycle_id)
            native_stop_returned.set()
        else:
            stop_if_current(group, cycle_id)

    monkeypatch.setattr(mesh_cycles.ProductMeshCycleGroup, "stop_if_current", delay_native_stop)
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
        runtime_finite_owners={"MR_MESH_LINK": owner},
    ) as app, TestClient(app) as client:
        target = {"device_id": "11", "address_id": "21"}
        source = client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers, json=target)
        assert source.status_code == 200
        plan = {"quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": [target],
                "syslog": False, "syslog_revision": None, "period_seconds": 3600}
        started = client.post("/api/v2/integer/unattended/start", params=scope, headers=headers, json=plan)
        assert started.status_code == 202, started.text
        ground_cycle = started.json()["start_results"][0]["cycle_id"]
        stop_path = "/api/v2/integer/unattended/cycle/stop"
        generation = {"generation": started.json()["cycle"]["generation"]}
        successor_id = "b" * 32
        successor_started = False
        def read_status():
            return client.get("/api/v2/integer/unattended/status", params=scope, headers=headers).json()

        try:
            assert ground_entered.wait(3)
            pending = read_status()
            assert pending["cycle"]["state"] == "RUNNING" and pending["cycle"]["rounds_completed"] == 0
            assert pending["mr_mesh_cycle"]["cycle_id"] == ground_cycle and pending["mr_mesh_cycle"]["rounds_completed"] == 0
            fail_ground.set()
            assert native_stop_pending.wait(5)
            _wait(lambda: owner.cycle.shutdown_drained)
            original = owner.cycle.snapshot()
            assert original["cycle_id"] == ground_cycle and original["state"] == "failed"
            _wait(lambda: not read_status()["cycle"]["active"])
            failed = read_status()["cycle"]
            assert failed["state"] == "FAILED" and failed["fault"] == "MR_MESH_ROUND_INCOMPLETE"
            assert failed["rounds_started"] == failed["rounds_completed"] == 0
            assert failed["local_stop_available"]
            output = StringIO()
            assert mesh_cycles.runtime_mesh_cycle_private_command(
                {"command": "start-mesh-cycle", "request_id": successor_id, **scope, "operation": "mr-mesh-link",
                 "target": {"device_id": "33", "address_id": "23", "role": "PRIMARY", "address": "192.0.2.3"},
                 "period_seconds": 3600},
                coordinators={"MR_MESH_LINK": owner}, site_id=owned.enrollment.site_id,
                launch_id=owned.launch_id, running=lambda: True, output=output,
            )
            successor_started = json.loads(output.getvalue())["status"] == "accepted"
            assert successor_started, output.getvalue()
            assert successor_entered.wait(5)
            release_native_stop.set()
            assert native_stop_returned.wait(5)
            assert owner.cycle.snapshot()["state"] == "preparing"

            def ground_stopped():
                stop = client.post(stop_path, params=scope, headers=headers, json=generation)
                assert stop.status_code in (200, 202), stop.text
                status = stop.json()
                successor = status["mr_mesh_cycle"]
                assert successor["cycle_id"] == successor_id and successor["active"]
                assert successor["state"] == "preparing", successor
                if stop.status_code == 202:
                    return False
                assert status["cycle"]["state"] == "STOPPED"
                return True

            _wait(ground_stopped)
        finally:
            fail_ground.set()
            release_native_stop.set()
            if successor_started:
                owner.cycle.stop(successor_id)
            release_successor.set()
            _wait(lambda: owner.cycle.shutdown_drained)
            status = client.get("/api/v2/integer/unattended/status", params=scope, headers=headers).json()
            if status["cycle"]["local_stop_available"]:
                _wait(lambda: client.post(stop_path, params=scope, headers=headers, json=generation).status_code == 200)


@pytest.mark.parametrize("cycle_fault", ["member-failed", "identity-changed", "failure-before-round", "failure-during-round"])
def test_ground_mixed_heartbeat_stops_renewing_on_exact_mesh_fault(monkeypatch, tmp_path, enrolled, cycle_fault):  # noqa: F811
    import json
    import sqlite3
    from threading import Event

    from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as adapter
    from netconsole.backend import v2_product_mesh_cycle as mesh_cycles
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from test_v2_persistent_heartbeat import _STAMP
    from test_v2_product_heartbeat_approval import _Child

    owned, leaf, *_ = runtime_site_fixture(monkeypatch, tmp_path, enrolled, extra_devices=True)
    with sqlite3.connect(leaf / "static.sqlite3") as db:
        db.execute("UPDATE devices SET kind='mr' WHERE device_id IN (11,33)")
    budget = ResourceBudget()
    owner = ProductRuntimeMeshCoordinator(owned, "MR_MESH_LINK", budget=budget,
        sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    release_mesh = {device: Event() for device in ("11", "33")}
    preflight_devices = set()
    changed_identity = Event()
    heartbeat_entered = Event()
    release_heartbeat = Event()
    heartbeat_runs = []

    def controlled_credential(_self, _store, target):
        if target.device_id not in preflight_devices:
            preflight_devices.add(target.device_id)
            return "fixture-scope"
        assert release_mesh[target.device_id].wait(10)
        raise PermissionError("injected MR worker preflight failure")

    original_snapshot = mesh_cycles.ProductMeshCycleGroup.snapshot

    def mesh_snapshot(group):
        snapshot = original_snapshot(group)
        return snapshot | {"cycle_id": "f" * 32} if changed_identity.is_set() else snapshot

    def fping(**kwargs):
        target = kwargs["target"]
        heartbeat_runs.append(target)
        heartbeat_entered.set()
        if cycle_fault == "failure-during-round":
            assert release_heartbeat.wait(10)
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](json.dumps({"resp": {"host": target, "seq": 1, "rtt": 4.25}}).encode(),
            _STAMP, kwargs["timeout_ms"])
        return iter(())

    monkeypatch.setattr(mesh_cycles.ProductMeshCycle, "_credential", controlled_credential)
    monkeypatch.setattr(mesh_cycles.ProductMeshCycleGroup, "snapshot", mesh_snapshot)
    monkeypatch.setattr(adapter, "run_fping_v5_json", fping)
    if cycle_fault == "failure-before-round":
        start_continuation = catalog.UnattendedCycleOwner.start

        def start_after_mesh_failure(continuation, *args, **kwargs):
            release_mesh["11"].set()
            _wait(lambda: owner.cycle.snapshot()["members"][0]["state"] == "failed")
            return start_continuation(continuation, *args, **kwargs)

        monkeypatch.setattr(catalog.UnattendedCycleOwner, "start", start_after_mesh_failure)
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    hb_target = {"device_id": "44", "address_id": "24"}
    plan = {"quick_ping_targets": [], "heartbeat_targets": [hb_target],
            "mr_mesh_targets": [{"device_id": "11", "address_id": "21"}, {"device_id": "33", "address_id": "23"}],
            "syslog": False, "syslog_revision": None, "period_seconds": 3600}
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
        runtime_finite_owners={"MR_MESH_LINK": owner},
    ) as app, TestClient(app) as client:
        prefix = "/api/v2/integer/unattended"
        assert client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers, json=hb_target).status_code == 200

        def read_status():
            return client.get(prefix + "/status", params=scope, headers=headers).json()

        try:
            started = client.post(prefix + "/start", params=scope, headers=headers, json=plan)
            assert started.status_code == 202, started.text
            assert heartbeat_entered.wait(5)
            failed_in_round = cycle_fault in {"failure-before-round", "failure-during-round"}
            if cycle_fault == "failure-during-round":
                release_mesh["11"].set()
                # Do not wait for the finite sibling to finish before stopping MR.
                _wait(lambda: owner.cycle.snapshot()["members"][1]["state"] == "stopping")
                release_heartbeat.set()
            if not failed_in_round:
                _wait(lambda: read_status()["cycle"]["state"] == "WAITING")
                if cycle_fault == "member-failed":
                    release_mesh["11"].set()
                else:
                    changed_identity.set()
            _wait(lambda: not read_status()["cycle"]["active"])
            paused = read_status()
            assert paused["heartbeat_batch"]["items"][0]["observed"] == 1
            assert heartbeat_runs == ["192.0.2.4"]
            assert paused["cycle"]["state"] == "FAILED" and paused["cycle"]["fault"] == "MR_MESH_ROUND_INCOMPLETE"
            assert paused["cycle"]["rounds_started"] == 1
            assert paused["cycle"]["rounds_completed"] == (0 if failed_in_round else 1)
            assert paused["cycle"]["last_results"] == [{"owner": "heartbeat", "status": "PARTIAL"}]
            assert paused["cycle"]["local_stop_available"]
            assert paused["mr_mesh_cycle"]["members"][1]["state"] in {"stopping", "stopped"}
            for release in release_mesh.values():
                release.set()
            _wait(lambda: owner.cycle.shutdown_drained)
            healthy = owner.cycle.snapshot()["members"][1]
            assert healthy["state"] == "stopped" and healthy["rounds_started"] == 0
        finally:
            release_heartbeat.set()
            changed_identity.clear()
            for release in release_mesh.values():
                release.set()
            status = read_status()
            if status["cycle"]["local_stop_available"]:
                payload = {"generation": status["cycle"]["generation"]}
                _wait(lambda: client.post(prefix + "/cycle/stop", params=scope, headers=headers, json=payload).status_code == 200)
            assert owner.cycle.shutdown_drained and not read_status()["cycle"]["active"]


@pytest.mark.parametrize("terminal_raw_only,syslog_mode", [
    (False, None), (True, None), (False, "retained"), (False, "replaced"),
], ids=["observed", "terminal-raw-only", "retained-syslog", "replaced-syslog"])
def test_ground_mr_only_counts_skipped_exact_observed_rounds_and_persists_history(
    monkeypatch, tmp_path, enrolled, terminal_raw_only, syslog_mode,  # noqa: F811
):
    import socket
    import sqlite3
    from collections import Counter
    from contextlib import contextmanager
    from threading import Event, current_thread
    from types import SimpleNamespace
    from time import monotonic, sleep, time_ns

    from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mesh
    from netconsole.backend import v2_product_mesh_cycle as mesh_cycles
    from netconsole.backend import v2_product_mr_mesh_approval as approvals
    from netconsole.backend import v2_product_mr_mesh_dispatch as dispatch
    from netconsole.backend import v2_product_runtime_admission as admission
    from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeMeshCoordinator
    from netconsole.backend.v2_product_runtime_syslog import ProductRuntimeSyslog
    from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
    from test_v2_persistent_heartbeat import seed_runtime_heartbeat_catalog
    from test_v2_persistent_mr_mesh_link import MR_MESH_COMMAND, _RESPONSE
    from test_v2_persistent_syslog_raw_run import assert_synthetic_syslog_raw_hashes
    from test_v2_product_runtime_syslog import SyslogListenerConfig, _port, history, pair, segment
    from test_v2_product_runtime_syslog import evidence as syslog_evidence
    from test_v2_product_runtime_syslog import raw as syslog_raw
    from test_v2_product_runtime_syslog import resident_plan, runtime_site_fixture as syslog_runtime_site_fixture

    def seed(directory):
        seed_runtime_heartbeat_catalog(directory)
        with sqlite3.connect(directory / "static.sqlite3") as db:
            db.execute("UPDATE devices SET kind='mr' WHERE device_id IN (11,33)")

    monkeypatch.setattr("test_v2_product_runtime_heartbeat.seed_runtime_heartbeat_catalog", seed)
    independent_syslog = syslog_mode is not None
    build_site = syslog_runtime_site_fixture if independent_syslog else runtime_site_fixture
    owned, leaf, control, pin, protected = build_site(
        monkeypatch, tmp_path, enrolled, writable_receipt=independent_syslog,
    )
    monkeypatch.setattr(mesh, "runtime_mode", lambda: mesh.RuntimeMode.DESKTOP)
    for module in (mesh, approvals, dispatch):
        monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
    monkeypatch.setattr(admission, "_write_marker_handle", lambda path, data: path.write_bytes(data))
    publish = dispatch._publish_approved_empty_pair
    monkeypatch.setattr(dispatch, "_publish_approved_empty_pair", lambda root, folder, **kwargs:
        publish(root, folder, write_and_flush=lambda path, data: path.write_bytes(data), **kwargs))
    if independent_syslog:
        monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop")
        for module in (syslog_raw, history, segment):
            monkeypatch.setattr(module, "pin_persistent_windows_root", pin)
        for module in (syslog_raw, syslog_evidence, resident_plan):
            monkeypatch.setattr(module, "_write_marker_handle", lambda path, data: path.write_bytes(data))
        monkeypatch.setattr(syslog_evidence, "_protected_profile", protected)
        monkeypatch.setattr(segment, "_publish_approved_empty_pair", lambda *args, **kwargs:
            pair._publish_approved_empty_pair(*args, **kwargs, write_and_flush=lambda path, data: path.write_bytes(data)))

    class CredentialStore:
        def __init__(self, runtime):
            assert runtime is owned

        def status(self, device, address):
            target = owned.preview_target(device, address)
            return {"configured": True, "unreadable": False, "role": target.role,
                    "address": target.address, "scope_key": str(address)}

        def resolve(self, device, address, expected_scope):
            assert expected_scope == self.status(device, address)["scope_key"]
            return SimpleNamespace(port=22, username="fixture", password="fixture")

    calls = Counter()
    release_lagging_member = Event()
    release_observer = Event()
    raw_only = f"<MR>{MR_MESH_COMMAND}\n% Unrecognized command\n<MR>\n".encode()

    @contextmanager
    def open_session(slot, *, credential_provider, budget, sample, stop):
        assert credential_provider(slot).slot == slot

        def send_command(command, **_kwargs):
            assert command == MR_MESH_COMMAND
            calls[slot.target.device_id] += 1
            if slot.target.device_id == 33 and calls[33] == 1:
                assert release_lagging_member.wait(12)
            if terminal_raw_only and slot.target.device_id == 11 and calls[11] == 3:
                return raw_only.decode()
            return _RESPONSE.decode()

        yield SimpleNamespace(host=slot.address, send_command_timing=send_command)

    group_snapshot = mesh_cycles.ProductMeshCycleGroup.snapshot

    def snapshot(group):
        if current_thread().name == "native-unattended-continuation":
            assert release_observer.wait(25)
        return group_snapshot(group)

    monkeypatch.setattr(mesh_cycles, "ProductSshCredentialStore", CredentialStore)
    monkeypatch.setattr(mesh_cycles.ProductMeshCycleGroup, "snapshot", snapshot)
    monkeypatch.setattr(approvals, "open_native_mr_mesh_ssh_session", open_session)
    budget = ResourceBudget()
    owner = ProductRuntimeMeshCoordinator(owned, "MR_MESH_LINK", budget=budget,
                                          sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    scope = {"site_id": str(owned.enrollment.site_id), "launch_id": owned.launch_id}
    headers = {"x-netconsole-session": "a" * 32}
    targets = [{"device_id": "11", "address_id": "21"}, {"device_id": "33", "address_id": "23"}]
    plan = {"quick_ping_targets": [], "heartbeat_targets": [], "mr_mesh_targets": targets,
            "syslog": False, "syslog_revision": None, "period_seconds": 5}
    with catalog.open_v2_persistent_catalog(
        owned.enrollment, session_token="a" * 32, launch_id=owned.launch_id,
        runtime_admission=owned, live_static_enrollment=owned.live_static_enrollment,
        runtime_finite_owners={"MR_MESH_LINK": owner},
    ) as app, TestClient(app) as client:
        prefix = "/api/v2/integer/unattended"
        assert client.post("/api/v2/integer/runtime/local-source", params=scope, headers=headers,
                           json=targets[0]).status_code == 200

        def wait_native(predicate):
            deadline = monotonic() + 20
            while monotonic() < deadline:
                rows = group_snapshot(owner.cycle)["members"]
                if predicate(rows):
                    return rows
                sleep(.05)
            pytest.fail(str(rows))

        def read_cycle():
            return client.get(prefix + "/status", params=scope, headers=headers).json()["cycle"]

        if independent_syslog:
            syslog_url = "/api/v2/integer/syslog"
            config = SyslogListenerConfig("127.0.0.1", _port(), tcp_enabled=False, udp_enabled=True)
            current = client.get(syslog_url + "/config", params=scope, headers=headers)
            assert current.status_code == 200, current.text
            configured = client.put(syslog_url + "/config", params=scope, headers=headers, json={
                **config.as_settings(), "expected_revision": current.json()["saved_listener"]["revision"],
            })
            assert configured.status_code == 200, configured.text
            plan.update(syslog=True, syslog_revision=configured.json()["saved_listener"]["revision"])
            assert client.post(syslog_url + "/reopen", params=scope, headers=headers).status_code == 200
            original_marker, = control.glob("syslog-runtime-*-allocated.proof")

            def listener_status():
                response = client.get(syslog_url + "/status", params=scope, headers=headers)
                assert response.status_code == 200, response.text
                return response.json()

            def receive_syslog(message, count):
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                    udp.sendto(message, (config.address, config.port))
                _wait(lambda: listener_status()["traffic"]["UDP"]["raw_confirmed_records"] == count)

            original_messages = (b"<34>Dec 22 12:00:00 host independent-before-mr",
                                 b"<34>Dec 22 12:00:01 host independent-after-mr")
            receive_syslog(original_messages[0], 1)

        capture_start = time_ns()
        if syslog_mode == "replaced":
            read_scope = ProductRuntimeSyslog.current_scope.fget
            read_loss = ProductRuntimeSyslog.loss_snapshot.fget
            sampled_listener = Event()
            replaced_listener = Event()

            def capture_listener(application):
                result = read_loss(application)
                sampled_listener.set()
                return result

            def replace_after_scope_read(application):
                scope = read_scope(application)
                if sampled_listener.is_set() and not replaced_listener.is_set():
                    replaced_listener.set()
                    assert application.stop() is True
                    application.reopen()
                    assert read_scope(application) != scope
                return scope

            with monkeypatch.context() as replacement:
                replacement.setattr(ProductRuntimeSyslog, "loss_snapshot", property(capture_listener))
                replacement.setattr(ProductRuntimeSyslog, "current_scope", property(replace_after_scope_read))
                refused = client.post(prefix + "/start", params=scope, headers=headers, json=plan)
            release_lagging_member.set()
            release_observer.set()
            assert replaced_listener.is_set()
            assert refused.status_code == 409, refused.text
            assert "existing Syslog owner changed" in refused.json()["detail"]
            assert owner.cycle.snapshot()["cycle_id"] is None and not calls
            with sqlite3.connect(leaf / "tasks.sqlite3") as db:
                assert db.execute("SELECT count(*) FROM collection_admissions WHERE operation='MR_MESH_LINK'").fetchone() == (0,)
            assert not list((leaf / "raw" / "mr_mesh_link").rglob("*.raw"))
            assert listener_status()["state"] == "RUNNING"
            assert original_marker in set(control.glob("syslog-runtime-*-allocated.proof"))
            receive_syslog(original_messages[1], 1)
            _wait(lambda: client.post(syslog_url + "/stop", params=scope, headers=headers).status_code == 200)
            assert_synthetic_syslog_raw_hashes(leaf, original_messages, expected_runs=2)
            return

        started = client.post(prefix + "/start", params=scope, headers=headers, json=plan)
        assert started.status_code == 202, started.text
        generation = {"generation": started.json()["cycle"]["generation"]}
        try:
            if independent_syslog:
                assert {row["owner"]: row["status"] for row in started.json()["start_results"]} == {
                    "mr_mesh_link": "QUEUED", "syslog": "RETAINED",
                }
                assert read_cycle()["syslog_ownership"] == "RETAINED_INDEPENDENT"
            skewed = wait_native(lambda rows: rows[0]["rounds_completed"] == 1 and calls[33] == 1)
            assert skewed[1]["rounds_completed"] == 0 and read_cycle()["rounds_completed"] == 0
            release_lagging_member.set()
            if terminal_raw_only:
                wait_native(lambda rows: not any(row["active"] for row in rows))
            else:
                wait_native(lambda rows: all(row["rounds_completed"] == 2 for row in rows))
            release_observer.set()
            deadline = monotonic() + 3
            while monotonic() < deadline and read_cycle()["rounds_completed"] < 2:
                sleep(.02)
            cycle = read_cycle()
            assert cycle["rounds_completed"] == 2
            if terminal_raw_only:
                assert cycle["state"] == "FAILED" and cycle["fault"] == "MR_MESH_ROUND_INCOMPLETE"
                assert cycle["rounds_started"] == 3 and calls[11] == 3
            else:
                assert cycle["state"] == "WAITING" and cycle["rounds_started"] == 2
        finally:
            release_lagging_member.set()
            release_observer.set()
            _wait(lambda: client.post(prefix + "/cycle/stop", params=scope, headers=headers, json=generation).status_code == 200)

        assert owner.cycle.shutdown_drained and read_cycle()["rounds_completed"] == 2
        if independent_syslog:
            assert listener_status()["state"] == "RUNNING"
            assert not list(control.glob("syslog-runtime-*-closed.proof"))
            receive_syslog(original_messages[1], 2)
            assert list(control.glob("syslog-runtime-*-allocated.proof")) == [original_marker]
            _wait(lambda: client.post(syslog_url + "/stop", params=scope, headers=headers).status_code == 200)
            assert_synthetic_syslog_raw_hashes(leaf, original_messages, expected_runs=1)
        history_url = "/api/v2/integer/history-index/mr-mesh"
        history_scope = {"site_id": scope["site_id"], "requested_launch_id": scope["launch_id"]}
        window = {"from_ns": str(capture_start), "before_ns": str(time_ns())}
        for target in targets:
            target_scope = history_scope | target | {"role": "PRIMARY"}
            archive = client.get(history_url + "/archive", params=target_scope | window, headers=headers)
            assert archive.status_code == 200, archive.text
            items = archive.json()["items"]
            observed = [item for item in items if item["outcome"] == "OBSERVED"]
            assert len(observed) >= 2 and len({item["session_id"] for item in observed}) == len(observed)
            for item in items:
                evidence = owner.read_collection_evidence(int(item["task_id"]))
                result_scope = target_scope | {"session_id": item["session_id"], "receipt_sha256": item["raw_receipt_sha256"]}
                expected = raw_only if terminal_raw_only and target == targets[0] and item["outcome"] == "RAW_ONLY" else _RESPONSE
                assert evidence.item.fact_count == item["fact_count"] == (2 if item["outcome"] == "OBSERVED" else None)
                assert evidence.item.raw_receipt_sha256 == item["raw_receipt_sha256"]
                raw = client.get(f"{history_url}/{item['task_id']}/result/raw", params=result_scope, headers=headers)
                assert raw.status_code == 200 and raw.content == evidence.payload == expected
            if terminal_raw_only and target == targets[0]:
                assert [item["outcome"] for item in items].count("RAW_ONLY") == 1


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


def test_mixed_wait_outside_scheduler_is_cancellable_without_any_durable_task(monkeypatch,tmp_path,enrolled):
    from contextlib import contextmanager
    from threading import Event
    owned,_,__,___,____=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    captured=[]
    original=catalog.open_catalog_collection_scheduler
    @contextmanager
    def capture(*args,**kwargs):
        with original(*args,**kwargs) as scheduler:
            captured.append(scheduler)
            yield scheduler
    monkeypatch.setattr(catalog,"open_catalog_collection_scheduler",capture)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        for i in range(2):
            entered=Event()
            def external(stop,entered=entered):
                entered.set()
                assert stop.wait(10)
            assert captured[0].submit(f"external:{i}",f"{owned.enrollment.site_id}:{777+i}",external,estimated_raw_bytes=1024)[0]=="ACCEPTED"
            assert entered.wait(3)
        try:
            plan={"quick_ping_targets":[chosen],"heartbeat_targets":[{"device_id":"33","address_id":"23"}],
                  "syslog":False,"syslog_revision":None,"period_seconds":3600}
            assert client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,json=plan).status_code==202
            def waiting():
                qp=client.get("/api/v2/integer/quick-ping/batch/status",params=scope,headers=headers).json()["items"]
                hb=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["heartbeat_batch"]["items"]
                return qp and hb and qp[0]["reason"]==hb[0]["reason"]=="WAITING_FOR_SHARED_SLOT"
            _wait(waiting)
            snapshot=captured[0].budget_snapshot()
            assert snapshot["dispatched_slots"]==2 and snapshot["pending_tickets"]==0 and snapshot["reserved_raw_bytes"]==2048
        finally:
            _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200)
        tasks=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
        assert not tasks["quick_ping_batch_tasks"] and not tasks["heartbeat_batch_windows"] and not tasks["other_runs"]
        qp=client.get("/api/v2/integer/quick-ping/batch/status",params=scope,headers=headers).json()["items"]
        hb=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["heartbeat_batch"]["items"]
        assert qp[0]["state"]=="NOT_STARTED" and qp[0]["task_id"] is None and hb[0]["state"]=="NOT_STARTED" and hb[0]["run_id"] is None


@pytest.mark.parametrize("fail_primary",[False,True])
def test_shared_device_heartbeat_releases_after_all_its_verified_quick_ping_addresses_not_other_device(monkeypatch,tmp_path,enrolled,fail_primary):
    import json
    from threading import Event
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
    for module in (qp_facts,qp_raw,qp_runner,qp_provision):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (qp_raw,qp_provision):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(qp_desktop,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    active44,release44,entered_hb,release_hb,second_address_entered,release_second=Event(),Event(),Event(),Event(),Event(),Event()
    exited=[]
    class Child:
        def __init__(self,target):self.target=target
        def records(self):
            try:
                if self.target=="192.0.2.4":
                    active44.set()
                    assert release44.wait(12)
                if self.target=="127.0.0.1":
                    second_address_entered.set()
                    assert release_second.wait(10)
                for i in range(3):
                    yield (json.dumps({"resp":{"host":self.target,"seq":i,"size":72,"rtt":.1}})+"\n").encode(),_RAW_TIME,100
                    if i==0 and self.target=="192.0.2.1" and fail_primary:
                        raise OSError("capture proof incomplete")
                yield (json.dumps({"summary":{"host":self.target,"xmt":3,"rcv":3,"loss":0}})+"\n").encode(),"2026-12-21T00:01:01.123+08:00",100
            finally:
                exited.append(self.target)
        def request_stop(self):release44.set();release_second.set()
        def finish(self):return 0
    monkeypatch.setattr(qp_native,"_spawn_desktop",lambda target,*_:Child(target))
    def fping(**kwargs):
        assert "192.0.2.1" in exited and "127.0.0.1" in exited
        assert ("192.0.2.4" in exited)==fail_primary
        kwargs["process_observer"](_Child())
        entered_hb.set()
        assert release_hb.wait(10)
        kwargs["persist_timed_output"](json.dumps({"resp":{"host":kwargs["target"],"seq":1,"rtt":4.25}}).encode(),_STAMP,kwargs["timeout_ms"])
        return iter(())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    primary={"device_id":"11","address_id":"21"}
    backup={"device_id":"11","address_id":"22"}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=primary).status_code==200
        plan={"quick_ping_targets":[primary,{"device_id":"44","address_id":"24"},backup],"heartbeat_targets":[primary],
              "syslog":False,"syslog_revision":None,"period_seconds":3600}
        assert client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,json=plan).status_code==202
        try:
            assert active44.wait(5) and second_address_entered.wait(5)
            assert not entered_hb.is_set(),"same device admitted before selected backup ended"
            release_second.set()
            if fail_primary:
                _wait(lambda: "127.0.0.1" in exited)
                assert not entered_hb.is_set(),"unconfirmed primary must not release early"
                release44.set()
                assert entered_hb.wait(5)
            else:
                assert entered_hb.wait(5),"verified same device was held behind unrelated long-running QP"
                batch=client.get("/api/v2/integer/quick-ping/batch/status",params=scope,headers=headers).json()
                proven=[row for row in batch["items"] if str(row["device_id"])=="11"]
                assert len(proven)==2 and all(row["state"]==row["persisted_state"]=="COMPLETED" and row["facts"]==3 for row in proven)
                assert batch["items"][1]["state"]=="RUNNING" and "192.0.2.4" not in exited
            release44.set();release_hb.set()
            _wait(lambda:client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["cycle"]["state"]==("FAILED" if fail_primary else "WAITING"))
            status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            assert status["heartbeat_batch"]["items"][0]["observed"]==1
        finally:
            release44.set();release_hb.set();release_second.set()
            _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200)

@pytest.mark.parametrize("same_device,local_stop",[(False,False),(True,False),(False,True)])
def test_quick_ping_only_continuation_allows_independent_heartbeat_without_bypassing_device_fence(monkeypatch,tmp_path,enrolled,same_device,local_stop):
    import json
    from threading import Event
    from concurrent.futures import ThreadPoolExecutor
    from netconsole.application.rail_transit import (
        v2_persistent_heartbeat_desktop as adapter, v2_persistent_quick_ping_facts as qp_facts,
        v2_persistent_quick_ping_raw as qp_raw,v2_persistent_quick_ping_runner as qp_runner,
        v2_persistent_quick_ping_raw_provision as qp_provision,v2_persistent_quick_ping_native as qp_native,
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
    qp_entered,qp_release,qp_exited,hb_entered=Event(),Event(),Event(),Event()
    class QuickChild:
        def __init__(self,target):self.target=target
        def records(self):
            try:
                qp_entered.set()
                assert qp_release.wait(10)
                for seq in range(3):
                    yield (json.dumps({"resp":{"host":self.target,"seq":seq,"size":72,"rtt":.1}})+"\n").encode(),_RAW_TIME,100
                yield (json.dumps({"summary":{"host":self.target,"xmt":3,"rcv":3,"loss":0}})+"\n").encode(),"2026-12-21T00:01:01.123+08:00",100
            finally:qp_exited.set()
        def request_stop(self):qp_release.set()
        def finish(self):return 0
    monkeypatch.setattr(qp_native,"_spawn_desktop",lambda target,*_:QuickChild(target))
    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        if same_device:assert qp_exited.is_set()
        else:assert not qp_exited.is_set()
        kwargs["persist_timed_output"](json.dumps({"resp":{"host":kwargs["target"],"seq":1,"rtt":4.25}}).encode(),_STAMP,kwargs["timeout_ms"])
        hb_entered.set()
        assert kwargs["stop_event"].wait(8)
        return iter(())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    target={"device_id":"11","address_id":"21"} if same_device else {"device_id":"33","address_id":"23"}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        plan={"quick_ping_targets":[chosen],"heartbeat_targets":[],"syslog":False,"syslog_revision":None,"period_seconds":3600}
        assert client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,json=plan).status_code==202
        executor=ThreadPoolExecutor(max_workers=1)
        try:
            assert qp_entered.wait(5)
            owner_status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
            assert owner_status["aggregate_reserved_owners"]==["quick_ping"]
            hb=executor.submit(client.post,"/api/v2/integer/heartbeat/start",params=scope,headers=headers,json=target)
            if same_device:
                denied=hb.result(timeout=3)
                assert denied.status_code==503 and "ALREADY_ACTIVE" in denied.text,denied.text
                assert not hb_entered.is_set()
                assert not any(run["owner"]=="heartbeat" for run in client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["other_runs"])
                qp_release.set()
                _wait(lambda:client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["cycle"]["rounds_completed"]==1)
                hb=executor.submit(client.post,"/api/v2/integer/heartbeat/start",params=scope,headers=headers,json=target)
            else:
                assert hb_entered.wait(5)
                assert not qp_exited.is_set()
            result=hb.result(timeout=8)
            assert result.status_code==202,result.text
            assert hb_entered.wait(5)
            if local_stop:
                generation=owner_status["cycle"]["generation"]
                assert owner_status["cycle"]["local_stop_available"]
                assert client.post("/api/v2/integer/unattended/cycle/stop",params=scope,headers=headers,json={"generation":generation+1}).status_code==409
                def local_drain():
                    result=client.post("/api/v2/integer/unattended/cycle/stop",params=scope,headers=headers,json={"generation":generation})
                    assert result.status_code in (200,202),result.text
                    return result.status_code==200
                _wait(local_drain)
                status=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
                assert status["state"]=="OPEN" and status["cycle"]["state"]=="STOPPED" and not status["cycle"]["local_stop_pending"]
                assert status["aggregate_reserved_owners"]==[]
                assert qp_exited.is_set()
                assert not client.get("/api/v2/integer/heartbeat/status",params=scope,headers=headers).json()["drained"]
                # Independent Heartbeat still owns its actual device and
                # a new user start on the same live launch can collect.
                assert client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,json=plan).status_code==202
                _wait(lambda:client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["cycle"]["rounds_completed"]==1)
                assert client.post("/api/v2/integer/unattended/cycle/stop",params=scope,headers=headers,json={"generation":generation}).status_code==409
                assert client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["cycle"]["active"]
                return
            stopped=client.post("/api/v2/integer/heartbeat/stop",params=scope,headers=headers)
            assert stopped.status_code==200 and stopped.json()["drained"],stopped.text
            if not same_device:
                assert not qp_exited.is_set()
                assert client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["cycle"]["active"]
                qp_release.set()
            _wait(lambda:client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()["cycle"]["rounds_completed"]==1)
            _wait(lambda:client.get("/api/v2/integer/heartbeat/status",params=scope,headers=headers).json()["drained"])
            facts=client.get("/api/v2/integer/heartbeat/facts",params=scope,headers=headers)
            assert facts.status_code==200 and facts.json()["count"]==1
        finally:
            qp_release.set()
            executor.shutdown(wait=True)
            _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200)
        terminal=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
        assert terminal["state"]=="DRAINED" and not terminal["cycle"]["active"]


def test_heartbeat_request_claim_blocks_aggregate_heartbeat_and_waits_for_shutdown(monkeypatch,tmp_path,enrolled):
    from threading import Event
    from concurrent.futures import ThreadPoolExecutor
    from netconsole.backend.v2_persistent_heartbeat import _HeartbeatProductOwner
    owned,_,__,___,____=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    entered,release=Event(),Event()
    original=_HeartbeatProductOwner.start
    def delayed_start(owner,*args,**kwargs):
        entered.set()
        assert release.wait(8)
        return original(owner,*args,**kwargs)
    monkeypatch.setattr(_HeartbeatProductOwner,"start",delayed_start)
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        executor=ThreadPoolExecutor(max_workers=1)
        future=executor.submit(client.post,"/api/v2/integer/heartbeat/start",params=scope,headers=headers,json=chosen)
        try:
            assert entered.wait(5)
            plan={"quick_ping_targets":[],"heartbeat_targets":[{"device_id":"33","address_id":"23"}],"syslog":False,"syslog_revision":None}
            assert client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,json=plan).status_code==409
            stopped=client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers)
            assert stopped.status_code==202 and stopped.json()["state"]=="DRAIN_PENDING" and not future.done(),stopped.text
        finally:
            release.set()
            result=future.result(timeout=8)
            executor.shutdown(wait=True)
        assert result.status_code==503,result.text
        _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200)
        tasks=client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()
        assert not tasks["other_runs"] and not tasks["heartbeat_batch_windows"]


def test_ordinary_heartbeat_stop_cannot_cancel_aggregate_owned_window(monkeypatch,tmp_path,enrolled):
    import json
    from threading import Event
    from netconsole.application.rail_transit import v2_persistent_heartbeat_desktop as adapter
    from test_v2_product_heartbeat_approval import _Child
    from test_v2_persistent_heartbeat import _STAMP
    owned,_,__,___,____=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    entered,exited=Event(),Event()
    def fping(**kwargs):
        kwargs["process_observer"](_Child())
        kwargs["persist_timed_output"](json.dumps({"resp":{"host":kwargs["target"],"seq":1,"rtt":4.25}}).encode(),_STAMP,kwargs["timeout_ms"])
        entered.set()
        try:assert kwargs["stop_event"].wait(12)
        finally:exited.set()
        return iter(())
    monkeypatch.setattr(adapter,"run_fping_v5_json",fping)
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        plan={"quick_ping_targets":[],"heartbeat_target":chosen,"syslog":False,"syslog_revision":None,"period_seconds":3600}
        assert client.post("/api/v2/integer/unattended/start",params=scope,headers=headers,json=plan).status_code==202
        try:
            assert entered.wait(5)
            status=client.get("/api/v2/integer/heartbeat/status",params=scope,headers=headers).json()
            assert status["run_id"] is not None and not status["drained"]
            denied=client.post("/api/v2/integer/heartbeat/stop",params=scope,headers=headers)
            assert denied.status_code==409,denied.text
            assert not exited.is_set()
            still=client.get("/api/v2/integer/heartbeat/status",params=scope,headers=headers).json()
            assert still["run_id"]==status["run_id"] and not still["drained"]
            stop_path=f"/api/v2/integer/unattended/heartbeat-runs/{status['run_id']}/stop"
            _wait(lambda:client.post(stop_path,params=scope,headers=headers).status_code==200)
            assert exited.wait(3)
            facts=client.get("/api/v2/integer/heartbeat/facts",params=scope,headers=headers)
            assert facts.status_code==200 and facts.json()["count"]==1
        finally:
            _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200)
        terminal=client.get("/api/v2/integer/unattended/status",params=scope,headers=headers).json()
        assert terminal["state"]=="DRAINED" and not terminal["cycle"]["active"]


def test_batch_completed_target_history_does_not_wait_for_unrelated_slow_target(monkeypatch,tmp_path,enrolled):
    import json
    from threading import Event
    from concurrent.futures import ThreadPoolExecutor
    from netconsole.application.rail_transit import (
        v2_persistent_quick_ping_facts as qp_facts,v2_persistent_quick_ping_raw as qp_raw,
        v2_persistent_quick_ping_runner as qp_runner,v2_persistent_quick_ping_raw_provision as qp_provision,
        v2_persistent_quick_ping_native as qp_native,
    )
    from netconsole.backend import electron_integer_quick_ping as qp_desktop
    from test_v2_persistent_collector_lease import _RAW_TIME
    owned,leaf,control,pin,protected=runtime_site_fixture(monkeypatch,tmp_path,enrolled,extra_devices=True)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE","desktop")
    for module in (raw,history,segment,qp_facts,qp_raw,qp_runner,qp_provision):
        monkeypatch.setattr(module,"pin_persistent_windows_root",pin)
    for module in (raw,evidence,qp_raw,qp_provision):
        monkeypatch.setattr(module,"_write_marker_handle",lambda path,data:path.write_bytes(data))
    monkeypatch.setattr(qp_desktop,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    monkeypatch.setattr(qp_native,"runtime_mode",lambda:qp_desktop.RuntimeMode.DESKTOP)
    slow_entered,slow_release,slow_exited=Event(),Event(),Event()
    proof_entered,proof_release=Event(),Event()
    from netconsole.backend.v2_product_quick_ping_batch import ProductQuickPingBatch
    original_record=ProductQuickPingBatch._record_persisted
    def delayed_record(owner,application,row,*,retry_cancel=None):
        if row.device_id==11:
            proof_entered.set()
            assert proof_release.wait(5)
        return original_record(owner,application,row,retry_cancel=retry_cancel)
    monkeypatch.setattr(ProductQuickPingBatch,"_record_persisted",delayed_record)
    class QuickChild:
        def __init__(self,target):self.target=target
        def records(self):
            is_slow=self.target=="192.0.2.4"
            try:
                if is_slow:
                    slow_entered.set()
                    assert slow_release.wait(12)
                for seq in range(3):
                    yield (json.dumps({"resp":{"host":self.target,"seq":seq,"size":72,"rtt":.1}})+"\n").encode(),_RAW_TIME,100
                yield (json.dumps({"summary":{"host":self.target,"xmt":3,"rcv":3,"loss":0}})+"\n").encode(),"2026-12-21T00:01:01.123+08:00",100
            finally:
                if is_slow:slow_exited.set()
        def request_stop(self):slow_release.set()
        def finish(self):return 0
    monkeypatch.setattr(qp_native,"_spawn_desktop",lambda target,*_:QuickChild(target))
    scope={"site_id":str(owned.enrollment.site_id),"launch_id":owned.launch_id}
    headers={"x-netconsole-session":"a"*32}
    chosen={"device_id":"11","address_id":"22"}
    with catalog.open_v2_persistent_catalog(owned.enrollment,session_token="a"*32,launch_id=owned.launch_id,
        runtime_admission=owned,live_static_enrollment=owned.live_static_enrollment) as app,TestClient(app) as client:
        assert client.post("/api/v2/integer/runtime/local-source",params=scope,headers=headers,json=chosen).status_code==200
        executor=ThreadPoolExecutor(max_workers=1)
        future=executor.submit(client.post,"/api/v2/integer/quick-ping/batch/start",params=scope,headers=headers,
                               json={"targets":[chosen,{"device_id":"44","address_id":"24"}]})
        try:
            assert slow_entered.wait(5)
            def snapshot():
                return client.get("/api/v2/integer/quick-ping/batch/status",params=scope,headers=headers).json()
            assert proof_entered.wait(5)
            provisional=next(row for row in snapshot()["items"] if row["device_id"]==11)
            assert provisional["state"]=="RUNNING" and provisional["persisted_state"] is None
            proof_release.set()
            _wait(lambda:any(row["device_id"]==11 and row["state"]=="COMPLETED" for row in snapshot()["items"]))
            live=snapshot()
            assert live["status"]=="running" and not future.done() and not slow_exited.is_set()
            fast=next(row for row in live["items"] if row["device_id"]==11)
            slow=next(row for row in live["items"] if row["device_id"]==44)
            assert slow["state"]=="RUNNING" and fast["persisted_state"]=="COMPLETED"
            query=lambda row:scope|{"task_id":str(row["task_id"]),"session_id":str(row["session_id"])}
            path="/api/v2/integer/quick-ping/batch/history"
            facts=client.get(path,params=query(fast),headers=headers)
            assert facts.status_code==200,facts.text
            probes = facts.json()["facts"]
            assert [row["probe_sequence"] for row in probes]==[0,1,2]
            assert facts.json()["target"]["device_id"]==11 and facts.json()["target"]["address_id"]==22
            assert client.get(path,params=query(slow),headers=headers).status_code==403
            raw_path = f"/api/v2/integer/quick-ping/history/{fast['task_id']}/raw"
            digest = probes[1]["raw_receipt_sha256"]
            raw_query = {**scope, "session_id": str(fast["session_id"]), "probe_sequence": 1, "receipt_sha256": digest}
            downloaded = client.get(raw_path, params=raw_query, headers=headers)
            assert downloaded.status_code == 200, downloaded.text
            assert downloaded.headers["x-netconsole-raw-receipt-sha256"] == digest
            expected = {"resp": {"host": fast["address"], "seq": 1, "size": 72, "rtt": .1}}
            assert downloaded.content == (json.dumps(expected) + "\n").encode()
            assert client.get(raw_path, params={**raw_query, "session_id": slow["session_id"]}, headers=headers).status_code == 403
            assert client.get(raw_path, params={**raw_query, "probe_sequence": 0}, headers=headers).status_code == 403
            unfinished = f"/api/v2/integer/quick-ping/history/{slow['task_id']}/raw"
            assert client.get(unfinished, params={**raw_query, "session_id": slow["session_id"]}, headers=headers).status_code == 403
            assert not future.done() and not slow_exited.is_set()
        finally:
            proof_release.set()
            slow_release.set()
            result=future.result(timeout=8)
            executor.shutdown(wait=True)
        assert result.status_code==200 and result.json()["status"]=="completed",result.text
        _wait(lambda:client.post("/api/v2/integer/unattended/stop",params=scope,headers=headers).status_code==200)

def test_direct_batch_early_stop_is_bound_to_pending_request(monkeypatch,tmp_path,enrolled):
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
        token="1"*32
        future=executor.submit(client.post,"/api/v2/integer/quick-ping/batch/start",params={**scope,"request_token":token},headers=headers,json={"targets":[chosen]})
        try:
            assert entered.wait(5)
            wrong=client.post("/api/v2/integer/quick-ping/batch/stop",params={**scope,"request_token":"2"*32},headers=headers)
            assert wrong.status_code==409,wrong.text
            stopped=client.post("/api/v2/integer/quick-ping/batch/stop",params={**scope,"request_token":token},headers=headers)
            assert stopped.status_code==200,stopped.text
            assert stopped.json()["batch_sequence"]==0 and not future.done()
        finally:
            release.set()
            result=future.result(timeout=8)
            executor.shutdown(wait=True)
        assert result.status_code==200,result.text
        assert result.json()["status"]=="cancelled"
        assert result.json()["items"][0]["task_id"] is None
        assert result.json()["items"][0]["admission"]=="NOT_SUBMITTED"
        assert client.post("/api/v2/integer/quick-ping/batch/stop",params={**scope,"request_token":token},headers=headers).status_code==409
        assert not client.get("/api/v2/integer/unattended/tasks",params=scope,headers=headers).json()["quick_ping_batch_tasks"]
