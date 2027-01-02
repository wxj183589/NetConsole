"""Bounded multi-address Heartbeat windows over the existing native scheduler."""
from concurrent.futures import CancelledError, TimeoutError
from functools import partial
from threading import Event, Lock
from time import monotonic

from netconsole.backend.v2_persistent_collection_admission import (
    _RAW_LIMIT, catalog_collection_job_id, wait_for_catalog_connection_capacity,
)
from netconsole.backend.v2_persistent_heartbeat import _HeartbeatProductOwner
from netconsole.core.v2_collection_scheduler import ScheduleAdmission, CollectionPrelaunchResourceBlocked
from netconsole.core.v2_integer_identity import encode_id


class ProductHeartbeatBatch:
    """Latest bounded selection, real native per-address windows, no new worker pool."""
    def __init__(self, runtime, scheduler, lease_active):
        self._runtime, self._scheduler, self._lease_active = runtime, scheduler, lease_active
        self._lock, self._drain = Lock(), Lock()
        self._stop = Event()
        self._closed = self._running = False
        self._rows = []
        self._owners = {}
        self._native_released = set()
        self._pending = {}
        self._round = 0
        self._individual_stopping=set()
        self._drained_runs=set()

    @property
    def busy(self):
        with self._lock:
            return self._running or bool(self._owners) or bool(self._pending)

    def snapshot(self):
        with self._lock:
            rows = [dict(row) for row in self._rows]
            active = self._running or bool(self._owners) or bool(self._pending)
            complete = bool(rows) and all(row["state"] in {"COMPLETED","PARTIAL"} for row in rows)
            if self._owners and not self._running:
                status = "DRAIN_UNCONFIRMED"
            elif self._running:
                status = "RUNNING" if any(row["state"]=="RUNNING" for row in rows) else "QUEUED"
            elif complete:
                status = "COMPLETED" if all(row["state"] == "COMPLETED" for row in rows) else "PARTIAL"
            elif self._stop.is_set() and rows:
                status = "CANCELLED" if all(row["state"] in {"COMPLETED", "PARTIAL", "CANCELLED", "NOT_STARTED"}
                                            for row in rows) else "PARTIAL"
            elif any(row["state"] in {"COMPLETED","PARTIAL","CANCELLED"} for row in rows):
                status = "PARTIAL"
            else:
                status = "FAILED" if rows else "READY"
            return {"active":active,"round":self._round,"state":status,"complete_windows":complete,"items":rows}

    def _update(self, row, **values):
        with self._lock:
            row.update(values)

    def control_windows(self):
        with self._lock:
            return [{"run_id":row["run_id"],"address":row["address"],"role":row["role"],"state":row["state"],
                     "individual_stop_available":int(row["run_id"]) not in self._drained_runs}
                    for row in self._rows if row["run_id"] is not None]

    def _finish_parked(self, key, owner, row):
        with self._lock:
            current = self._owners.get(key)
            if current is None or current[0] is not owner or current[1] is not row:
                return False
            native_released = owner in self._native_released
        if not native_released:
            device_key = f"{self._runtime.enrollment.site_id}:{key[0]}"
            if not self._scheduler.release_parked_device(device_key, owner):
                return False
            with self._lock:
                self._native_released.add(owner)
        # The physical slot is free. Retain the original Owner for exact Task
        # readback until settlement is confirmed; the persisted device fence
        # independently rejects new Heartbeat windows for unfinished Tasks.
        try:
            recorded = self._record(row, owner)
        except Exception:
            recorded = False
        if not recorded:
            self._update(row, state="DRAIN_UNCONFIRMED", reason="TASK_READBACK_UNCONFIRMED")
            return False
        with self._lock:
            if row["reason"] in {"NATIVE_EXIT_UNCONFIRMED", "TASK_READBACK_UNCONFIRMED"}:
                row["reason"] = None
            self._owners.pop(key)
            self._native_released.remove(owner)
            if row["run_id"] is not None:
                self._drained_runs.add(int(row["run_id"]))
        return True

    def stop_exact_run(self,run_id):
        with self._lock:
            matches=[row for row in self._rows if row["run_id"] is not None and int(row["run_id"])==run_id]
            if len(matches)!=1:raise PermissionError("exact current Heartbeat batch window required")
            row=matches[0];key=(int(row["device_id"]),int(row["address_id"]))
            item=self._owners.get(key)
            owner=item[0] if item is not None and item[1] is row else None
            if owner is None:
                return {"run_id":encode_id(run_id),"native_state":row["state"],"drain":"DRAINED" if run_id in self._drained_runs else "DRAIN_PENDING"}
            self._individual_stopping.add(run_id)
            native_released = owner in self._native_released
        # Stop only the selected window/process and its exact scheduler token.
        # An active sibling has an independent owner and stop event.
        job=catalog_collection_job_id("HEARTBEAT",self._runtime.enrollment.site_id,key[0])
        if not native_released:
            native_released = owner.stop_exact_run(run_id)["drain"] == "DRAINED"
            self._scheduler.cancel_owned(job,row)
        if native_released and not self._scheduler.owns_job(job,row) and self._drain.acquire(blocking=False):
            try:self._finish_parked(key,owner,row)
            finally:self._drain.release()
        with self._lock:
            return {"run_id":encode_id(run_id),"native_state":row["state"],"drain":"DRAINED" if run_id in self._drained_runs else "DRAIN_PENDING"}

    def request_shutdown(self):
        with self._lock:
            self._closed = True
        self.request_stop()

    def request_stop(self):
        self._stop.set()
        with self._lock:
            pending = tuple(self._pending.items())
            owners = tuple(owner for owner, _ in self._owners.values() if owner not in self._native_released)
        error = None
        for job_id, future in pending:
            try:
                self._scheduler.cancel_pending(job_id,future)
            except Exception as exc:
                if error is None:
                    error = exc
        for owner in owners:
            try:
                owner.request_shutdown()
            except Exception as exc:
                if error is None:
                    error = exc
        # One failed acknowledgement must not leave unrelated native windows
        # running. Keep the error visible and retain all owners for drain retry.
        if error is not None:
            raise error

    def shutdown_drained(self):
        if not self._drain.acquire(blocking=False):
            return False
        try:
            with self._lock:
                if self._running:
                    return False
                owners = tuple(self._owners.items())
                native_released = self._native_released.copy()
            error = None
            for key,(owner,row) in owners:
                try:
                    if owner in native_released or owner.close():
                        self._finish_parked(key, owner, row)
                except Exception as exc:
                    # Preserve the failed owner and continue draining unrelated
                    # native windows before reporting the first failure.
                    if error is None:
                        error = exc
            if error is not None:
                raise error
            return not self.busy
        finally:
            self._drain.release()

    def _record(self,row,owner,*,terminal=True):
        evidence = owner.run_snapshot()
        if (not evidence or evidence["status"] != "READ"
                or (row["run_id"] is not None and evidence["run_id"] != row["run_id"])):
            if terminal:self._update(row,state="UNCONFIRMED")
            return False
        tasks=evidence["tasks"]
        observed=sum(task["outcome"]=="OBSERVED" and task["fact_count"]==1 for task in tasks)
        raw_only=sum(task["outcome"]=="RAW_ONLY" for task in tasks)
        unobserved=sum(task["outcome"]=="CANCELLED" for task in tasks)
        failed=sum(task["outcome"] in {"FAILED","DRAIN_UNCONFIRMED"} or (task["outcome"]=="OBSERVED" and task["fact_count"]!=1) for task in tasks)
        pending=sum(task["outcome"] is None for task in tasks)
        counts = dict(run_id=evidence["run_id"],task_count=len(tasks),observed=observed,
                      raw_only=raw_only,unobserved=unobserved,failed=failed,pending=pending)
        if terminal:
            with self._lock:individual=int(evidence["run_id"]) in self._individual_stopping
            stopping = self._stop.is_set() or individual
            if not tasks or failed or pending or stopping and raw_only:
                counts["state"] = "UNCONFIRMED"
            elif observed == len(tasks):
                counts["state"] = "COMPLETED"
            elif stopping:
                counts["state"] = "CANCELLED"
            else:
                counts["state"] = "PARTIAL" if observed else "UNCONFIRMED"
        self._update(row,**counts)
        return bool(tasks) and pending==0 and all(task["outcome"]!="DRAIN_UNCONFIRMED" for task in tasks)

    def _dispatch(self, row, target, stop, *, resident_execution=None):
        if self._stop.is_set() or stop.is_set() or not self._lease_active():
            self._update(row,state="NOT_STARTED",reason="STOPPED_BEFORE_DISPATCH")
            return
        owner = _HeartbeatProductOwner(None, self._runtime)
        key=(target.device_id,target.address_id)
        with self._lock:
            self._owners[key]=(owner,row)
        try:
            if self._stop.is_set() or stop.is_set():
                self._update(row,state="NOT_STARTED",reason="STOPPED_BEFORE_ADMISSION")
                return
            result = owner.start(key, resident_execution=resident_execution)
            self._update(row,state="RUNNING",run_id=result["run_id"])
            deadline=monotonic()+45.0
            while not owner.status()["drained"]:
                self._record(row,owner,terminal=False)
                if self._stop.is_set() or stop.is_set() or monotonic()>=deadline:
                    owner.request_shutdown()
                    owner.stop()
                    break
                self._stop.wait(.2)
            if owner.status()["drained"]:
                self._record(row,owner)
            else:
                self._update(row,state="DRAIN_UNCONFIRMED",reason="NATIVE_EXIT_UNCONFIRMED")
        except Exception:
            self._update(row,state="UNCONFIRMED",reason="WINDOW_FAILED")
        finally:
            try:
                drained=owner.status()["drained"]
            except Exception:
                drained=False
            try:
                recorded = drained and (row["run_id"] is None or self._record(row,owner))
            except Exception:
                # A failed Task read must not bypass parking before the
                # scheduler releases this worker's original reservation.
                recorded = False
            if recorded:
                with self._lock:
                    self._owners.pop(key,None)
                    if row["run_id"] is not None:self._drained_runs.add(int(row["run_id"]))
            else:
                # The original scheduler reservation belongs to this target.
                # Retain its device key and raw budget before the worker exits.
                self._scheduler.park_device(f"{self._runtime.enrollment.site_id}:{target.device_id}",owner)
                self._update(row,state="DRAIN_UNCONFIRMED",reason="NATIVE_EXIT_UNCONFIRMED")

    def run(
        self, targets, *, defer_devices=frozenset(), peer_complete: Event | None = None,
        release_peer_slot: Event | None = None, peer_device_ready=None, yield_peer_slot=None,
        cancel_before_start: Event | None = None, connection_hold_stop: Event | None = None,
        resident_execution=None,
    ):
        dispatch_native = self._dispatch
        if resident_execution is not None:
            dispatch_native = partial(dispatch_native, resident_execution=resident_execution)

        def admission_active():
            return self._lease_active() and (connection_hold_stop is None or not connection_hold_stop.is_set())

        def dispatch(row, target, stop):
            if connection_hold_stop is not None and connection_hold_stop.is_set():
                self._update(row,state="NOT_STARTED",reason="STOPPED_BEFORE_DISPATCH")
                return
            dispatch_native(row, target, stop)
        if (defer_devices and peer_complete is None or peer_device_ready is not None and not callable(peer_device_ready)
                or yield_peer_slot is not None and not callable(yield_peer_slot)):
            raise ValueError('deferred Heartbeat devices require an exact finite peer completion event')
        def eligible(device_id):
            return (device_id not in defer_devices or peer_complete is None or peer_complete.is_set()
                    or peer_device_ready is not None and peer_device_ready(device_id))
        if not 1<=len(targets)<=64 or len(set(targets))!=len(targets):
            raise ValueError("bounded distinct Heartbeat targets required")
        with self._lock:
            if self._closed or self._running or self._owners or not self._lease_active():
                raise RuntimeError("Heartbeat batch already active or stopped")
            self._running=True
            self._stop.clear()
            if cancel_before_start is not None and cancel_before_start.is_set():self._stop.set()
            self._round+=1
            self._individual_stopping.clear();self._drained_runs.clear()
            self._rows=[{"device_id":encode_id(target.device_id),"address_id":encode_id(target.address_id),
                         "address":None,"role":None,"state":"NOT_STARTED",
                         "reason":"WAITING_FOR_QUICK_PING_DEVICE" if not eligible(target.device_id) else None,
                         "run_id":None,
                         "task_count":None,"observed":None,"raw_only":None,"unobserved":None,"failed":None,"pending":None}
                        for target in targets]
            rows=tuple(zip(self._rows,targets,strict=True))
        try:
            for row,target in rows:
                preview=self._runtime.preview_target(target.device_id,target.address_id)
                self._update(row,address=preview.address,role=preview.role)
            remaining=list(rows)
            inflight={}
            wake=Event()
            waiting_connection = False
            while remaining or inflight:
                wake.clear()
                for device_id,(item,job_id,future,deadline) in tuple(inflight.items()):
                    row, _ = item
                    if not future.done() and (future.running() or monotonic()<deadline):
                        continue
                    try:
                        try:future.result(timeout=max(0,deadline-monotonic()))
                        except TimeoutError:
                            if self._scheduler.cancel_pending(job_id,future):
                                self._update(row,state="NOT_STARTED",reason="QUEUE_START_DEADLINE")
                                continue
                            future.result()
                    except CollectionPrelaunchResourceBlocked as blocked:
                        if connection_hold_stop is not None and blocked.pressure.connection_limited:
                            self._update(row,state="NOT_STARTED",reason="WAITING_FOR_SHARED_SLOT")
                            remaining.insert(0, item)
                            waiting_connection = True
                        else:
                            self._update(row,state="NOT_STARTED",reason="RESOURCE_OR_STOP_BEFORE_DISPATCH")
                    except CancelledError:
                        self._update(row,state="NOT_STARTED",reason="RESOURCE_OR_STOP_BEFORE_DISPATCH")
                    except Exception:
                        self._update(row,state="UNCONFIRMED",reason="DISPATCH_FAILED")
                    finally:
                        with self._lock:
                            self._pending.pop(job_id,None)
                            retained=any(key[0]==device_id for key in self._owners)
                        del inflight[device_id]
                        if retained:
                            for item in tuple(remaining):
                                next_row,next_target=item
                                if next_target.device_id==device_id:
                                    remaining.remove(item)
                                    self._update(next_row,state="NOT_STARTED",reason="NATIVE_EXIT_UNCONFIRMED")
                if waiting_connection:
                    if not inflight:
                        if not wait_for_catalog_connection_capacity(self._scheduler, self._stop, admission_active):
                            break
                        waiting_connection = False
                    elif not self._scheduler.resource_pressure().connection_limited:
                        waiting_connection = False
                waiting_capacity=False
                attempted_waiting=set()
                while (remaining and not self._stop.is_set()
                       and not waiting_connection and admission_active()
                       and len(inflight)+(0 if peer_complete is not None else self._scheduler.budget_snapshot()["parked_native_slots"])<(
                           self._scheduler.max_active if peer_complete is None or peer_complete.is_set() else 1)):
                    # Independent devices stay eligible even if a shared
                    # device later has unconfirmed native exit.
                    item=next((item for item in remaining if item[1].device_id not in inflight
                        and eligible(item[1].device_id) and item[1].device_id not in attempted_waiting),None)
                    if item is None:break
                    if release_peer_slot is not None:
                        release_peer_slot.clear()
                    row,target=item
                    job_id=catalog_collection_job_id("HEARTBEAT",self._runtime.enrollment.site_id,target.device_id)
                    self._update(row,state="NOT_STARTED" if peer_complete is not None else "QUEUED",reason=None)
                    try:
                        admission,future=self._scheduler.submit(job_id,f"{self._runtime.enrollment.site_id}:{target.device_id}",
                            lambda stop,row=row,target=target:dispatch(row,target,stop),
                            estimated_raw_bytes=_RAW_LIMIT,exclusive=False,owner_token=row,
                            **({"immediate_slot": True} if peer_complete is not None else {}),
                            **({"raise_resource_blocked": True} if connection_hold_stop is not None else {}))
                    except CollectionPrelaunchResourceBlocked as blocked:
                        if connection_hold_stop is not None and blocked.pressure.connection_limited:
                            self._update(row,state="NOT_STARTED",reason="WAITING_FOR_SHARED_SLOT")
                            waiting_connection = True
                            break
                        admission,future=blocked.admission,None
                    except (OSError,RuntimeError,TypeError,ValueError):
                        self._update(row,state="NOT_STARTED",reason="ADMISSION_REJECTED")
                        remaining.remove(item)
                        continue
                    if admission==ScheduleAdmission.WAITING_CAPACITY:
                        waiting_capacity=True;attempted_waiting.add(target.device_id)
                        self._update(row,state="NOT_STARTED",reason="WAITING_FOR_SHARED_SLOT")
                        continue
                    remaining.remove(item)
                    if admission!=ScheduleAdmission.ACCEPTED or future is None:
                        self._update(row,state="NOT_STARTED",reason=str(admission))
                        continue
                    with self._lock:
                        self._pending[job_id]=future
                        if row["state"]=="NOT_STARTED" and row["reason"] is None:
                            row["state"]="QUEUED"
                    if self._stop.is_set():
                        self._scheduler.cancel_pending(job_id,future)
                    inflight[target.device_id]=(item,job_id,future,monotonic()+5)
                    future.add_done_callback(lambda _:wake.set())
                if not inflight:
                    if waiting_connection:
                        continue
                    if waiting_capacity and remaining and not self._stop.is_set() and admission_active():
                        self._stop.wait(.05)
                        continue
                    # Shared devices are explicitly dependent on the other
                    # selected finite batch, not competing scheduler tickets.
                    if (remaining and not self._stop.is_set()
                            and admission_active() and peer_complete is not None and not peer_complete.is_set()):
                        if release_peer_slot is not None and all(not eligible(item[1].device_id) for item in remaining):
                            # No independent Heartbeat job remains; yield its
                            # coordination slot to the still-running QP batch.
                            if yield_peer_slot is None:release_peer_slot.set()
                            else:yield_peer_slot(tuple(item[1].device_id for item in remaining))
                        peer_complete.wait(.1)
                        continue
                    break
                deadlines=[ticket[3] for ticket in inflight.values() if not ticket[2].running() and not ticket[2].done()]
                delay=max(0,min(deadlines)-monotonic()) if deadlines else None
                # Peer completion can relax the one-slot cap while our
                # current window remains active, so do not wait solely on
                # the already running future's terminal callback.
                if waiting_connection or waiting_capacity or peer_complete is not None and remaining and len(inflight)<self._scheduler.max_active:
                    delay=.05 if delay is None else min(delay,.05)
                wake.wait(delay)
        finally:
            with self._lock:
                if connection_hold_stop is not None and connection_hold_stop.is_set():
                    self._stop.set()
                for row in self._rows:
                    if row["state"]=="NOT_STARTED" and row["reason"] in {None,"WAITING_FOR_QUICK_PING_DEVICE","WAITING_FOR_SHARED_SLOT"}:
                        row["reason"]="STOPPED_BEFORE_ADMISSION" if self._stop.is_set() else "BATCH_HALTED"
                self._running=False
        return self.snapshot()
