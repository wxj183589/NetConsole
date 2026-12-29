"""One explicitly selected FIT-AP group, using the existing finite Task and SSH owners."""
from dataclasses import dataclass, asdict
from concurrent.futures import CancelledError, wait, FIRST_COMPLETED
from ipaddress import ip_address
from sqlite3 import DatabaseError
from threading import Event, RLock, Thread
from time import monotonic
from secrets import token_hex
import json
import re

from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import NativeFitApOpticalDeferred
from netconsole.backend.v2_persistent_collection_admission import _RAW_LIMIT, _QUEUE_START_SECONDS, catalog_collection_job_id
from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
from netconsole.backend.v2_product_runtime_optical import OpticalBatchScopeChanged, OpticalBatchPreparationFailed
from netconsole.core.v2_collection_scheduler import ScheduleAdmission, CollectionPrelaunchResourceBlocked
from netconsole.core.v2_integer_identity import require_id, encode_id
from netconsole.repositories.v2_finite_batch_origins import FiniteBatchOrigin
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_persistent_collection_tasks import finish_collection_task, read_collection_task, read_collection_history_task

_MAX_TARGETS = 1000


@dataclass(frozen=True, slots=True)
class OpticalGroupTarget:
    device_id: str
    address_id: str
    ac_id: str
    role: str
    address: str


def parse_targets(items):
    if type(items) is not list or not 1 <= len(items) <= _MAX_TARGETS:
        raise ValueError("invalid optical batch target count")
    result = []
    for item in items:
        if type(item) is not dict or set(item) != {"device_id", "address_id", "ac_id", "role", "address"}:
            raise ValueError("invalid optical group target fields")
        for key in ("device_id", "address_id", "ac_id"):
            value = item[key]
            if type(value) is not str or not re.fullmatch(r"[1-9][0-9]{0,18}", value):
                raise ValueError("canonical optical group target required")
            require_id(int(value))
        if item["role"] not in ("PRIMARY", "BACKUP") or type(item["address"]) is not str or str(ip_address(item["address"])) != item["address"]:
            raise ValueError("exact optical management address required")
        result.append(OpticalGroupTarget(**item))
    if len({item.device_id for item in result}) != len(result):
        raise ValueError("duplicate optical device selection")
    return tuple(result)


class ProductOpticalBatch:
    """One orchestration thread; all capture executes on the shared scheduler.

    Unsubmitted targets are not persisted as fictitious Tasks. Once prepared,
    the native owner must drain and provides exact committed Tasks/History/Raw.
    """
    def __init__(self, coordinator, scheduler, lease_active):
        self.coordinator, self.scheduler, self.lease_active = coordinator, scheduler, lease_active
        self.runtime = coordinator._admission
        self._lock = RLock()
        self._stop = Event()
        self._active = False
        self._seen = set()
        self._group = None
        self._status = "idle"
        self._rows = []
        self._pending = {}
        self._dispatch = {}
        self._parked = {}
        self._unmounted = {} # exact admitted Tasks with no native owner and unresolved terminal evidence
        self._preparation_admissions = {} # current group's pre-owner failures, including verified terminal records
        self._individual_cancelled=set()

    @property
    def busy(self):
        with self._lock:
            return self._active

    def snapshot(self, *, summary=False, group=None):
        with self._lock:
            if group is not None and group != self._group:
                raise PermissionError("optical group scope changed")
            result={"batch_id":self._group,"status":self._status}
            if not summary:
                result["items"]=[row.copy() for row in self._rows]
            return result

    def start(self, group, targets):
        if type(group) is not str or not re.fullmatch("[0-9a-f]{32}", group):
            raise ValueError("invalid private optical group identity")
        with self._lock:
            if self._active or self._parked or self._unmounted or self._status == "drain_unconfirmed" or group in self._seen or not self.lease_active():
                raise PermissionError("optical group active, stopped or duplicate")
            self._seen.add(group)
            self._group, self._status, self._active = group, "preflight", True
            self._stop.clear();self._individual_cancelled.clear();self._preparation_admissions.clear()
            self._rows = [asdict(t) | {"state": "waiting", "reason": None, "task_id": None, "session_id": None,
                                      "fact_count": None, "raw_receipt_sha256": None, "name": None} for t in targets]
        try:
            Thread(target=self._run, args=(targets,), name="v2-optical-batch", daemon=False).start()
        except BaseException:
            with self._lock:
                self._active, self._status = False, "failed"
            raise

    def stop(self, group=None):
        with self._lock:
            if group is not None and self._group != group:
                raise PermissionError("optical group scope changed")
            self._stop.set()
            pending, dispatches = list(self._pending.values()), list(self._dispatch.values())
        for job, future, _ in pending:
            self.scheduler.cancel_pending(job,future)
        for dispatch in dispatches:
            try:
                self.coordinator.cancel(dispatch)
            except (OSError, RuntimeError, ValueError, DatabaseError):
                pass

    def owns_parked_owner(self,owner):
        with self._lock:
            return any(value is owner for value in self._parked.values())

    def cancel_exact_owner(self,owner,dispatch,device_id):
        # The private group row token belongs to its originally submitted
        # scheduler job. Never signal another target or set the group stop.
        with self._lock:
            index=next((i for i,value in self._dispatch.items() if value==dispatch),None)
            parked=next((i for i,value in self._parked.items() if value is owner),None)
            if index is None and parked is None:return False
            if index is not None:
                self._individual_cancelled.add(index)
                token=self._rows[index]
            else:token=None
        owner.request_shutdown()
        if index is not None:
            self.scheduler.cancel_owned(catalog_collection_job_id("FIT_AP_OPTICAL",self.runtime.enrollment.site_id,device_id),token)
        if parked is not None and self.coordinator.recover_parked_owner(owner,self.scheduler,device_id):
            self._mark_recovered(parked,owner)
            with self._lock:
                if self._status=="drain_unconfirmed" and not self._parked and all(row["state"]!="drain_unconfirmed" for row in self._rows):self._status="partial"
        return True

    def owns_active_dispatch(self,dispatch):
        with self._lock:return dispatch in self._dispatch.values()

    def recover(self, group=None):
        """Confirm exact retained owners only; never reissue an optical command."""
        with self._lock:
            current_group = self._group
            if group is not None and group != current_group:
                raise PermissionError("optical group scope changed")
            if self._active:
                return False
            parked = tuple(
                (index, owner, int(self._rows[index]["device_id"])) for index, owner in self._parked.items()
            )
            unmounted=tuple(self._unmounted.items())
        for index, owner, device in parked:
            if self.coordinator.recover_parked_owner(owner, self.scheduler, device):
                self._mark_recovered(index,owner)
        for index,preparation in unmounted:
            if self._confirm_unmounted_failure(*preparation):
                with self._lock:
                    if self._group == current_group and self._unmounted.get(index) is preparation:
                        self._unmounted.pop(index)
                        self._rows[index].update(state="failed",reason="native_preparation_failed")
        with self._lock:
            if self._group != current_group:
                if group is not None:
                    raise PermissionError("optical group scope changed")
                return False
            if self._status=="drain_unconfirmed" and not self._parked and not self._unmounted and all(row["state"]!="drain_unconfirmed" for row in self._rows):
                self._status="partial"
            return self._status!="drain_unconfirmed"

    def preparation_control_candidates(self,limit):
        """Freeze the bounded current-group preparation identities."""
        with self._lock:
            group=self._group
            recover_available=not self._active and self._status=="drain_unconfirmed"
            # Pending terminal evidence comes first; include newest verified
            # failures with whatever current-view budget remains.
            pending=tuple(self._unmounted)
            latest=tuple(reversed(self._preparation_admissions))
            indices=(list(pending)+[index for index in latest if index not in self._unmounted])[:limit]
            entries=[(self._preparation_admissions[index][0],self._rows[index].copy(),index in self._unmounted) for index in indices]
        return group,recover_available,entries

    @staticmethod
    def preparation_control_tasks(candidates,statuses,limit):
        """Read-only rendering from the same persisted snapshot as mounted owners."""
        group,recover_available,entries=candidates
        rows=[]
        for admission,row,unconfirmed in entries[:limit]:
            try:
                task=statuses.get(admission.task_id)
                if task is None or (task.task_id,task.session_id,task.operation)!=(admission.task_id,admission.session_id,admission.operation):
                    continue
                if task.state not in {"ADMITTED","FAILED"} or task.outcome not in {None,"FAILED"} or task.fact_count is not None:
                    continue
                if not unconfirmed and (task.state,task.outcome)!=("FAILED","FAILED"):
                    continue
                rows.append({"task_id":encode_id(task.task_id),"session_id":encode_id(task.session_id),"operation":task.operation,
                    "state":task.state,"outcome":task.outcome,"fact_count":None,"raw_receipt_sha256":None,
                    "individual_cancel_available":False,
                    "preparation":{"batch_id":group,"address":row["address"],"role":admission.role,
                        "terminal_unconfirmed":unconfirmed,"recovery_available":unconfirmed and recover_available}})
            except (OSError,RuntimeError,ValueError,DatabaseError):
                continue
        return rows

    def _confirm_unmounted_failure(self,admission,error_code):
        """No owner was mounted and no native dispatch could have started.

        Read the original Task/History; a still-unstarted ADMITTED row can
        safely be finalized as FAILED. Never reinterpret any other outcome.
        """
        try:
            with self.runtime.hold_site() as (site,_,__),site.transaction_guard():
                task=read_collection_task(site,admission.task_id)
                if task is None or (task.session_id,task.operation)!=(admission.session_id,admission.operation):
                    return False
                if task.state=="ADMITTED":
                    finish_collection_task(site,admission,outcome="FAILED",error_code=error_code)
                    task=read_collection_task(site,admission.task_id)
                item=read_collection_history_task(site,admission.task_id)
                return task is not None and item is not None and (
                    task.task_id,task.session_id,task.operation,task.state,task.outcome,task.fact_count,task.completed_at_ns
                )==(admission.task_id,admission.session_id,admission.operation,"FAILED","FAILED",None,item.observed_at_ns) and (
                    item.task_id,item.session_id,item.site_id,item.operation,item.source_id,item.generation_id,
                    item.device_id,item.address_id,item.role,item.outcome,item.fact_count,item.raw_receipt_sha256,
                    item.raw_file_id,item.receipt_file_id,item.raw_locator
                )==(admission.task_id,admission.session_id,admission.site_id,admission.operation,admission.source_id,admission.generation_id,
                    admission.device_id,admission.address_id,admission.role,"FAILED",None,None,None,None,None)
        except (OSError,RuntimeError,ValueError,DatabaseError):
            return False

    def _mark_recovered(self,index,owner):
        """Preserve the exact failed owner's sealed Raw without claiming Facts."""
        with self._lock:
            if self._parked.get(index) is not owner:
                return
            row=self._rows[index].copy()
        evidence={}
        try:
            proof=owner.read_collection_evidence(owner.last_task_id)
            item=proof.item
            request=owner._runtime_binding.slot.capture.target
            if (proof.task.state,proof.task.outcome,item.outcome,item.fact_count)==("FAILED","FAILED","FAILED",None) and (
                str(item.task_id),str(item.session_id),str(item.device_id),str(item.address_id),item.role,str(request.ac_id)
            )==(
                str(row["task_id"]),str(row["session_id"]),row["device_id"],row["address_id"],row["role"],row["ac_id"]
            ) and type(item.raw_receipt_sha256) is str and re.fullmatch(r"[0-9a-f]{64}",item.raw_receipt_sha256):
                # The original owner has reverified Tasks/History, source
                # identity, pinned Raw/receipt bytes and the approved AC.
                evidence={"raw_receipt_sha256":item.raw_receipt_sha256}
        except (OSError,RuntimeError,ValueError,DatabaseError):
            pass
        with self._lock:
            if self._parked.get(index) is owner:
                self._parked.pop(index)
                self._rows[index].update(state="failed",reason="native_exit_confirmed_after_prior_failure",**evidence)

    @staticmethod
    def _ids(row):
        return int(row.device_id), int(row.address_id)

    def _change(self, index, **fields):
        with self._lock:
            self._rows[index].update(fields)

    def _validate_target(self, target):
        # Same current registered relation and exact selected role/address.
        with self.runtime.hold_site() as (site, _, __):
            with site.transaction_guard():
                detail = IntegerCatalog(site).get_device(int(target.device_id), limit=500)
            if (detail is None or detail.device.kind != "fit_ap" or detail.device.retired
                or detail.controller_id != int(target.ac_id) or detail.addresses.has_more):
                raise OpticalBatchScopeChanged("optical target relationship changed")
            addresses = [a for a in detail.addresses.items if a.role == target.role]
            if len(addresses) != 1 or (addresses[0].address_id, addresses[0].address) != (int(target.address_id),target.address):
                raise OpticalBatchScopeChanged("optical target address changed")
            return detail.device.name

    def _credential_key(self, store, target):
        name = self._validate_target(target)
        status = store.status(*self._ids(target))
        if (status["role"], status["address"], status["configured"], status["unreadable"]) != (target.role,target.address,True,False):
            raise PermissionError("saved credential unavailable")
        return status["scope_key"], name

    def _run(self, targets):
        store = ProductSshCredentialStore(self.runtime)
        keys = []
        try:
            # A physical parent reservation spans all selected tasks and
            # gaps between them, without holding the short SQLite gate.
            with self.runtime.hold_site():
                # All selected addresses must have usable saved credentials before
                # any device command begins. Missing ones are reported, not skipped.
                for index, target in enumerate(targets):
                    if self._stop.is_set() or not self.lease_active():
                        return
                    try:
                        key,name = self._credential_key(store,target)
                        keys.append(key)
                        self._change(index,state="ready",name=name)
                    except (OSError, RuntimeError, ValueError, DatabaseError):
                        keys.append(None)
                        self._change(index,state="blocked",reason="target_or_saved_credential_unavailable")
                if any(key is None for key in keys):
                    return
                with self._lock:
                    self._status = "running"
                self._run_waves(targets,keys,store)
        except (OSError, RuntimeError, ValueError, DatabaseError):
            pass
        finally:
            with self._lock:
                for row in self._rows:
                    if row["state"] in ("running", "preparing"):
                        row.update(state="drain_unconfirmed",reason="group_execution_unconfirmed")
                    elif row["state"] in ("waiting", "ready", "queued"):
                        row.update(state="not_submitted",reason="stopped_before_admission" if self._stop.is_set() else "group_not_admitted")
                if any(row["state"] == "drain_unconfirmed" for row in self._rows):
                    self._status = "drain_unconfirmed"
                elif all(row["state"] == "observed" for row in self._rows):
                    self._status = "completed"
                elif self._stop.is_set():
                    self._status = "cancelled"
                else:
                    self._status = "partial"
                self._pending.clear()
                self._dispatch.clear()
                self._active = False

    def _run_waves(self,targets,keys,store):
        remaining=list(range(len(targets)))
        active={}
        halted=False
        try:
            while remaining or active:
                if self._stop.is_set() or not self.lease_active():
                    halted=True
                # Distinct AC/target groups only. Retain admitted futures,
                # regardless of later admission failure.
                while not halted and remaining and len(active)<2:
                    acs={targets[i].ac_id for i in active}
                    pos=next((p for p,i in enumerate(remaining) if targets[i].ac_id not in acs),None)
                    if pos is None:
                        break
                    index=remaining.pop(pos)
                    queued=self._submit(index,targets[index],keys[index],store)
                    if queued is None:
                        # Keep independent FIT-AP targets eligible after one
                        # target's scheduler admission is rejected.
                        continue
                    active[index]=queued
                if not active:
                    break
                # Stop expired/unsubmitted work only. Running owners continue
                # until native closure, preserving every durable receipt.
                for index,(job,future,deadline) in tuple(active.items()):
                    if self._stop.is_set() or monotonic()>=deadline:
                        self.scheduler.cancel_pending(job,future)
                wait([future for _,future,_ in active.values()],timeout=.05,return_when=FIRST_COMPLETED)
                for index,(job,future,_) in tuple(active.items()):
                    if not future.done():
                        continue
                    try:
                        if not future.result():
                            continue
                    except CancelledError:
                        self._change(index,state="not_submitted",reason="stopped_or_expired_before_dispatch")
                    except CollectionPrelaunchResourceBlocked:
                        self._change(index,state="not_submitted",reason="resource_prelaunch_blocked")
                    except (OSError,RuntimeError,ValueError,DatabaseError):
                        # Scheduler resource rejection before command is not
                        # a started Task. A native dispatch exception remains
                        # unconfirmed, never converted to a clean idle slot.
                        with self._lock:
                            state=self._rows[index]["state"]
                        self._change(index,state="not_submitted" if state=="queued" else "drain_unconfirmed",
                                     reason="resource_or_dispatch_unconfirmed")
                    finally:
                        del active[index]
                        with self._lock:
                            self._pending.pop(index,None)
                if halted:
                    for job,future,_ in active.values():
                        self.scheduler.cancel_pending(job,future)
        finally:
            # A coordinator exception must never abandon an already admitted
            # native task. Signal cancellation and join exact futures.
            for index,(job,future,_) in active.items():
                self.scheduler.cancel_pending(job,future)
                try:
                    future.result()
                except (CancelledError,OSError,RuntimeError,ValueError,DatabaseError):
                    with self._lock:
                        if self._rows[index]["state"] in ("running","preparing"):
                            self._rows[index].update(state="drain_unconfirmed",reason="group_exception")
                finally:
                    with self._lock:
                        self._pending.pop(index,None)

    def _submit(self, index, target, key, store):
        device, address = self._ids(target)
        job = catalog_collection_job_id("FIT_AP_OPTICAL",self.runtime.enrollment.site_id,device)
        deadline = monotonic() + _QUEUE_START_SECONDS
        def run(stop):
            if stop.is_set() or self._stop.is_set() or monotonic() >= deadline or not self.lease_active():
                return False
            return self._capture(index,target,key,store)
        self._change(index,state="queued")
        admission, future = self.scheduler.submit(job, f"{self.runtime.enrollment.site_id}:{device}", run, estimated_raw_bytes=_RAW_LIMIT, dependency_keys=(f"{self.runtime.enrollment.site_id}:{target.ac_id}",),owner_token=self._rows[index])
        if admission != ScheduleAdmission.ACCEPTED or future is None:
            self._change(index,state="not_submitted",reason="scheduler_unavailable")
            return None
        queued=(job,future,deadline)
        with self._lock:
            self._pending[index]=queued
        if self._stop.is_set():
            self.scheduler.cancel_pending(job,future)
        return queued

    def _capture(self,index,target,key,store):
        dispatch = token_hex(16)
        device,address = self._ids(target)
        prepared = False
        owner_token = None
        try:
            if self._credential_key(store,target)[0] != key or self._stop.is_set():
                raise PermissionError("optical selected credential changed")
            self._change(index,state="preparing")
            with self._lock:
                origin = FiniteBatchOrigin(self._group, index + 1, len(self._rows))
            scope = self.coordinator.prepare_batch_target(
                device, address, dispatch, int(target.ac_id), target.role, target.address, ordinary_origin=origin,
            )
            prepared = True
            owner_token = self.coordinator.batch_owner_token(dispatch)
            with self._lock:
                self._dispatch[index] = dispatch
            if (scope.get("fit_ap_id"),scope.get("address_id"),scope.get("ac_id"),scope.get("role"),scope.get("address")) != (
                target.device_id,target.address_id,target.ac_id,target.role,target.address
            ):
                raise OpticalBatchScopeChanged("prepared optical scope changed")
            if not self.lease_active():
                raise PermissionError("optical batch lease ended")
            self._validate_target(target)
            config = store.resolve(device,address,expected_scope=key)
            if config is None or self._stop.is_set():
                raise PermissionError("saved optical credential unavailable or operation stopped")
            self.coordinator.provide(dispatch,scope,config.port,config.username,config.password)
            del config
            self._change(index,state="running")
            try:
                self.coordinator.run(device,address,dispatch_id=dispatch)
            except NativeFitApOpticalDeferred:
                pass
            proof = self.coordinator.read_batch_evidence(dispatch)
            item = proof.item
            task = item.task_id
            if item.outcome not in ("OBSERVED","RAW_ONLY") or (item.device_id,item.address_id,item.role) != (device,address,target.role):
                raise PermissionError("optical exact terminal evidence differs")
            self._change(index,state=item.outcome.lower(),task_id=str(task),session_id=str(item.session_id),
                         fact_count=item.fact_count,raw_receipt_sha256=item.raw_receipt_sha256)
            with self._lock:individual=index in self._individual_cancelled
            return item.outcome == "OBSERVED" or individual and item.outcome=="RAW_ONLY"
        except OpticalBatchPreparationFailed as error:
            admission=error.admission
            preparation=(admission,error.error_code)
            verified=self._confirm_unmounted_failure(*preparation)
            with self._lock:
                # Retain only the immutable admission/error code, not a
                # traceback that could retain native handles or frames.
                self._preparation_admissions[index]=preparation
                if not verified:
                    self._unmounted[index]=preparation
            self._change(index,state="failed" if verified else "drain_unconfirmed",
                reason="native_preparation_failed" if verified else "admission_terminal_unconfirmed",
                task_id=str(admission.task_id),session_id=str(admission.session_id))
            return False
        except (OSError, RuntimeError, ValueError, DatabaseError) as exc:
            state, facts = "failed", {}
            changed_scope=isinstance(exc,OpticalBatchScopeChanged)
            if not prepared:
                # If an exceptional return occurred after registration, find
                # only this exact dispatch owner and retain its actual Task.
                try:
                    owner_token=self.coordinator.batch_owner_token(dispatch,device,address)
                    prepared=True
                except (OSError,RuntimeError,ValueError,DatabaseError):
                    pass
            if prepared:
                # Discard any pending credential and close the admitted task
                # before reading its terminal state. An unstarted admission
                # can transition ADMITTED -> CANCELLED during this stop.
                try:
                    drained = self.coordinator.cancel(dispatch)
                except (OSError, RuntimeError, ValueError, DatabaseError):
                    drained = False
                try:
                    snapshot = self.coordinator.batch_task_snapshot(dispatch)
                    task = snapshot["tasks"][0] if snapshot and snapshot["status"] == "READ" and len(snapshot["tasks"]) == 1 else None
                except (OSError,RuntimeError,ValueError,DatabaseError):
                    task = None
                if task:
                    facts = {"task_id":task["task_id"],"session_id":task["session_id"]}
                if not drained or task is None:
                    state = "drain_unconfirmed"
                    # Before this actual worker returns, retain its exact
                    # device key and Raw budget for the unconfirmed owner.
                    # Do not release on a failed Task read or timed-out SSH.
                    self.scheduler.park_device(f"{self.runtime.enrollment.site_id}:{device}",owner_token)
                    with self._lock:
                        self._parked[index]=owner_token
                elif task["outcome"] in ("OBSERVED","RAW_ONLY"):
                    state = "readback_unconfirmed"
                else:
                    with self._lock:individual=index in self._individual_cancelled
                    if (self._stop.is_set() or individual or changed_scope) and task["state"]=="CANCELLED":state="cancelled"
            reason=("target_scope_changed_after_admission" if prepared else "target_scope_changed_before_admission") if changed_scope else (
                "task_stopped" if state=="cancelled" else "capture_or_verified_readback_failed")
            self._change(index,state=state,reason=reason,**facts)
            with self._lock:individual=index in self._individual_cancelled
            return individual and state=="cancelled"
        finally:
            with self._lock:
                self._dispatch.pop(index,None)


def optical_batch_private_command(message, *, coordinator, site_id, launch_id, running, output):
    if type(message) is not dict or message.get("command") != "start-fit-ap-batch":
        return False
    request = message.get("request_id")
    result = {"event":"start-fit-ap-batch","request_id":request,"status":"failed"}
    try:
        if (coordinator is None or not running() or set(message) != {"command","request_id","site_id","launch_id","targets"}
            or (message["site_id"],message["launch_id"]) != (str(site_id),launch_id)):
            raise PermissionError("optical group private scope differs")
        coordinator.start_batch(request,parse_targets(message["targets"]))
        result["status"] = "accepted"
    except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
        pass
    finally:
        message.clear()
    output.write(json.dumps(result,separators=(",",":"))+"\n")
    output.flush()
    return True
