"""Bounded multi-address Heartbeat windows over the existing native scheduler."""
from concurrent.futures import CancelledError, TimeoutError
from threading import Event, Lock
from time import monotonic

from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id, _RAW_LIMIT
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
        self._pending = {}
        self._round = 0

    @property
    def busy(self):
        with self._lock:
            return self._running or bool(self._owners)

    def snapshot(self):
        with self._lock:
            rows = [dict(row) for row in self._rows]
            active = self._running or bool(self._owners)
            complete = bool(rows) and all(row["state"] in {"COMPLETED","PARTIAL"} for row in rows)
            if self._owners and not self._running:
                status = "DRAIN_UNCONFIRMED"
            elif self._running:
                status = "RUNNING" if any(row["state"]=="RUNNING" for row in rows) else "QUEUED"
            elif complete:
                status = "COMPLETED" if all(row["state"] == "COMPLETED" for row in rows) else "PARTIAL"
            elif self._stop.is_set() and rows:
                status = "CANCELLED"
            else:
                status = "FAILED" if rows else "READY"
            return {"active":active,"round":self._round,"state":status,"complete_windows":complete,"items":rows}

    def _update(self, row, **values):
        with self._lock:
            row.update(values)

    def request_shutdown(self):
        with self._lock:
            self._closed = True
            pending, owners = tuple(self._pending.items()), tuple(self._owners.values())
        self._stop.set()
        for job_id, future in pending:
            self._scheduler.cancel_pending(job_id,future)
        for owner, _row in owners:
            owner.request_shutdown()

    def shutdown_drained(self):
        if not self._drain.acquire(blocking=False):
            return False
        try:
            with self._lock:
                if self._running:
                    return False
                owners = tuple(self._owners.items())
            for key,(owner,row) in owners:
                if owner.close():
                    self._record(row,owner)
                    with self._lock:
                        self._owners.pop(key,None)
            return not self.busy
        finally:
            self._drain.release()

    def _record(self,row,owner,*,terminal=True):
        evidence = owner.run_snapshot()
        if not evidence or evidence["status"] != "READ":
            if terminal:self._update(row,state="UNCONFIRMED")
            return
        tasks=evidence["tasks"]
        observed=sum(task["outcome"]=="OBSERVED" and task["fact_count"]==1 for task in tasks)
        raw_only=sum(task["outcome"]=="RAW_ONLY" for task in tasks)
        unobserved=sum(task["outcome"]=="CANCELLED" for task in tasks)
        failed=sum(task["outcome"] in {"FAILED","DRAIN_UNCONFIRMED"} or (task["outcome"]=="OBSERVED" and task["fact_count"]!=1) for task in tasks)
        pending=sum(task["outcome"] is None for task in tasks)
        counts = dict(run_id=evidence["run_id"],task_count=len(tasks),observed=observed,
                      raw_only=raw_only,unobserved=unobserved,failed=failed,pending=pending)
        if terminal:
            counts["state"] = ("CANCELLED" if self._stop.is_set() else "UNCONFIRMED" if failed or pending or not observed
                               else "COMPLETED" if observed==len(tasks) else "PARTIAL")
        self._update(row,**counts)

    def _dispatch(self,row,target,stop):
        if self._stop.is_set() or stop.is_set() or not self._lease_active():
            self._update(row,state="NOT_STARTED",reason="STOPPED_BEFORE_DISPATCH")
            return
        owner = _HeartbeatProductOwner(None,self._runtime)
        key=(target.device_id,target.address_id)
        with self._lock:
            self._owners[key]=(owner,row)
        try:
            if self._stop.is_set() or stop.is_set():
                self._update(row,state="NOT_STARTED",reason="STOPPED_BEFORE_ADMISSION")
                return
            result=owner.start(key)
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
            if drained:
                with self._lock:
                    self._owners.pop(key,None)
            else:
                self._update(row,state="DRAIN_UNCONFIRMED",reason="NATIVE_EXIT_UNCONFIRMED")

    def run(self,targets):
        if not 1<=len(targets)<=64 or len(set(targets))!=len(targets):
            raise ValueError("bounded distinct Heartbeat targets required")
        with self._lock:
            if self._closed or self._running or self._owners or not self._lease_active():
                raise RuntimeError("Heartbeat batch already active or stopped")
            self._running=True
            self._round+=1
            self._rows=[{"device_id":encode_id(target.device_id),"address_id":encode_id(target.address_id),
                         "address":None,"role":None,"state":"NOT_STARTED","reason":None,"run_id":None,
                         "task_count":None,"observed":None,"raw_only":None,"unobserved":None,"failed":None,"pending":None}
                        for target in targets]
            rows=tuple(zip(self._rows,targets,strict=True))
        try:
            for row,target in rows:
                preview=self._runtime.preview_target(target.device_id,target.address_id)
                self._update(row,address=preview.address,role=preview.role)
            remaining=list(rows)
            while remaining and not self._stop.is_set() and self._lease_active():
                wave=[]; devices=set()
                for row,target in remaining:
                    if target.device_id not in devices:
                        wave.append((row,target));devices.add(target.device_id)
                    if len(wave)>=self._scheduler.max_active:break
                accepted=[]
                rejected=False
                for row,target in wave:
                    if self._stop.is_set():break
                    remaining.remove((row,target))
                    job_id=catalog_collection_job_id("HEARTBEAT",self._runtime.enrollment.site_id,target.device_id)
                    self._update(row,state="QUEUED")
                    try:
                        admission,future=self._scheduler.submit(job_id,f"{self._runtime.enrollment.site_id}:{target.device_id}",
                            lambda stop,row=row,target=target:self._dispatch(row,target,stop),
                            estimated_raw_bytes=_RAW_LIMIT,exclusive=False)
                    except (OSError,RuntimeError,TypeError,ValueError):
                        self._update(row,state="NOT_STARTED",reason="ADMISSION_REJECTED")
                        rejected=True;break
                    if admission!=ScheduleAdmission.ACCEPTED or future is None:
                        self._update(row,state="NOT_STARTED",reason=str(admission))
                        rejected=True;break
                    with self._lock:
                        self._pending[job_id]=future
                    if self._stop.is_set():
                        self._scheduler.cancel_pending(job_id,future)
                    accepted.append((row,job_id,future,monotonic()+5))
                for row,job_id,future,deadline in accepted:
                    try:
                        try:future.result(timeout=max(0,deadline-monotonic()))
                        except TimeoutError:
                            if self._scheduler.cancel_pending(job_id,future):
                                self._update(row,state="NOT_STARTED",reason="QUEUE_START_DEADLINE")
                                rejected=True;continue
                            future.result()
                    except (CollectionPrelaunchResourceBlocked,CancelledError):
                        self._update(row,state="NOT_STARTED",reason="RESOURCE_OR_STOP_BEFORE_DISPATCH")
                        rejected=True
                    except Exception:
                        self._update(row,state="UNCONFIRMED",reason="DISPATCH_FAILED")
                        rejected=True
                    finally:
                        with self._lock:self._pending.pop(job_id,None)
                with self._lock:
                    if self._owners or rejected:break
        finally:
            with self._lock:
                for row in self._rows:
                    if row["state"]=="NOT_STARTED" and row["reason"] is None:
                        row["reason"]="STOPPED_BEFORE_ADMISSION" if self._stop.is_set() else "BATCH_HALTED"
                self._running=False
        return self.snapshot()
