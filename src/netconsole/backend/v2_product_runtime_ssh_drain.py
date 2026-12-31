"""Shared exact native finite SSH drain lifecycle, not a second scheduler."""
from contextlib import ExitStack, closing
import re
from sqlite3 import DatabaseError
from netconsole.core.v2_integer_identity import encode_id
from threading import Lock
from time import time_ns

from netconsole.backend.v2_product_finite_collection_readback import read_exact_finite_collection
from netconsole.backend.v2_persistent_collection_admission import run_catalog_collection, CatalogCollectionNotStarted, catalog_collection_job_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionHistoryItem, CollectionTaskStatus, _require_committed_admission,
    confirm_collection_drain, finish_collection_task, read_collection_task, read_collection_history_task,
    _read_completed_raw_binding,
)


class RuntimeSwitchTargetChanged(PermissionError):
    """The exact prepared switch target changed before dispatch."""


def require_prepared_switch_vendor(site, device_id, expected_vendor):
    from netconsole.application.rail_transit.v2_persistent_switch_ports import (
        confirmed_switch_port_vendor,
    )

    try:
        vendor = confirmed_switch_port_vendor(site, device_id)
    except PermissionError as exc:
        raise RuntimeSwitchTargetChanged("runtime switch confirmed vendor unavailable") from exc
    if vendor != expected_vendor:
        raise RuntimeSwitchTargetChanged("runtime switch confirmed vendor changed")


class RuntimeFiniteSshDrainOwner:
    def _initialize_runtime_drain(self):
        self._runtime_capture_lock = Lock()
        self._parked_guard = None
        self._parked_scheduler = None
        self._unstarted_error_code = None

    def _drain_admission(self):
        return self._runtime_binding.admission

    def _drain_forbidden_ids(self):
        return self._runtime_binding.data_ids

    def _recover_closed_terminal(self):
        return False

    def run(self, *, dispatch_id=None):
        # Keep the same native physical guard from preflight until actual
        # SSH close, Raw, Current and terminal History are all known. A
        # failed close cannot hand this site's ownership to stopped copy.
        if not self._runtime_capture_lock.acquire(blocking=False):
            raise RuntimeError("runtime finite SSH capture already active")
        held = ExitStack()
        try:
            if self._parked_guard is not None:
                raise RuntimeError("runtime finite SSH native drain unconfirmed")
            held.enter_context(self._runtime_admission.hold_site())
            try:
                return super().run(dispatch_id=dispatch_id)
            finally:
                if self._close_unconfirmed:
                    self._parked_guard = held
                    held = None
        except RuntimeSwitchTargetChanged:
            # Super has released the owner lock. Discard the private credential
            # and settle its original admission before another dispatch can run.
            with self._lock:
                self._reject_unstarted_locked(error_code="SWITCH_COLLECTION_REJECTED_BEFORE_CLAIM")
            raise
        finally:
            try:
                if held is not None:
                    held.close()
            finally:
                self._runtime_capture_lock.release()

    def bind_parked_scheduler(self, scheduler, key):
        with self._runtime_capture_lock:
            if self._parked_guard is None:
                raise RuntimeError("runtime finite SSH native guard was not parked")
            self._parked_scheduler = (scheduler,key)

    def recover_drain(self):
        """Complete this owner's exact pending terminal work before releasing its native guard."""
        if not self._runtime_capture_lock.acquire(blocking=False):
            return False
        try:
            if not self._lock.acquire(blocking=False):
                return False
            try:
                try:
                    if self._parked_guard is None:
                        if self._unstarted_error_code and self._close_unconfirmed:
                            self._settle_unstarted_locked()
                        return not self._close_unconfirmed
                    if self._parked_scheduler is None:
                        return False
                    scheduler,key = self._parked_scheduler
                    if not scheduler.owns_parked_device(key,self):
                        return False
                    if self._exit_probe is None:
                        if not self._recover_closed_terminal():
                            return False
                    else:
                        if not self._exit_probe():
                            return False
                        item = self._drain_admission()
                        with self._runtime_admission.hold_site() as (site, root, held):
                            confirm_collection_drain(site, item, confirmed_at_ns=time_ns())
                            task = read_collection_task(site,item.task_id)
                            history = read_collection_history_task(site,item.task_id)
                            if (task is None or history is None or task.state != "FAILED" or history.outcome != "FAILED"
                                    or task.session_id != item.session_id or history.session_id != item.session_id):
                                return False
                            if self._readback is not None:
                                read_exact_finite_collection(root,site,held,proof=self._readback,
                                    forbidden_ids=self._drain_forbidden_ids())
                    self._parked_guard.close()
                    if not scheduler.release_parked_device(key,self):
                        return False
                    self._parked_guard = None
                    self._parked_scheduler = None
                    self._exit_probe = None
                    self._close_unconfirmed = False
                    return True
                except (OSError, RuntimeError, ValueError, DatabaseError):
                    return False
            finally:
                self._lock.release()
        finally:
            self._runtime_capture_lock.release()

    @property
    def shutdown_drained(self):
        if self._stop.is_set() and self._parked_guard is not None:
            self.recover_drain()
        # Runtime pre-dispatch cancellations require exact Tasks/History
        # proof before falling through to the fixed owner's drain check.
        return (self._parked_guard is None and (self._used or self._cancelled_unstarted)
                and super().shutdown_drained)

    def _settle_unstarted_locked(self):
        if not self._used and not self._cancelled_unstarted and self._parked_guard is None:
            outcome = "FAILED" if self._unstarted_error_code else "CANCELLED"
            error_code = self._unstarted_error_code or "owner_stopped_before_dispatch"
            try:
                with self._runtime_admission.hold_site() as (site, _, __), site.transaction_guard():
                    item = self._drain_admission()
                    status = read_collection_task(site, item.task_id)
                    if status is None or (status.task_id, status.session_id, status.operation) != (
                        item.task_id, item.session_id, item.operation,
                    ):
                        raise PermissionError("exact pre-dispatch collection Task changed")
                    if status.state == "ADMITTED":
                        finish_collection_task(site, item, outcome=outcome, error_code=error_code)
                        status = read_collection_task(site, item.task_id)

                    with closing(site._open("tasks")) as db:
                        _require_committed_admission(db, item)
                    history = read_collection_history_task(site, item.task_id)
                    if history is None or status != CollectionTaskStatus(
                        item.task_id, item.session_id, item.operation, outcome, outcome,
                        None, history.observed_at_ns,
                    ) or history != CollectionHistoryItem(
                        item.task_id, item.session_id, item.site_id, item.operation, item.source_id,
                        item.generation_id, item.device_id, item.address_id, item.role,
                        history.observed_at_ns, outcome, None, None, None, None, None,
                    ):
                        raise PermissionError("pre-dispatch terminal Tasks and History readback differs")
                # This flag records that the native owner was stopped before dispatch.
                self._cancelled_unstarted = True
                self._close_unconfirmed = False
            except (OSError, RuntimeError, ValueError, DatabaseError):
                self._close_unconfirmed = True
                raise

    def request_shutdown(self):
        super().request_shutdown()
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._settle_unstarted_locked()
        finally:
            self._lock.release()

    def cancel_unstarted_after_rejection(self):
        # A duplicate HTTP for an already running private ticket must NOT
        # stop the actual first owner, even if its scheduler submit rejected.
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self._used or self._parked_guard is not None:
                return False
            super().request_shutdown()
            self._settle_unstarted_locked()
            return self._cancelled_unstarted
        finally:
            self._lock.release()

    def reject_unstarted(self, *, error_code):
        """Settle the original unused owner when preparation or native validation rejects it."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            return self._reject_unstarted_locked(error_code=error_code)
        finally:
            self._lock.release()

    def _reject_unstarted_locked(self, *, error_code):
        if self._used or self._parked_guard is not None:
            return False
        if not self._stop.is_set():
            # Keep this reason in the original owner if the index needs a retry.
            self._unstarted_error_code = error_code
        super().request_shutdown()
        self._settle_unstarted_locked()
        return self._cancelled_unstarted


class BoundedSwitchPreparations:
    """Opt-in bounded, device-exclusive switch preparation for two-target waves.

    Actual acquisition still uses the existing global scheduler. Other finite
    owners retain their own preparation policies.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # At most two unfinished preparations. Once an exact terminal Tasks
        # row and native close are read, no repeated scan of all old owners is
        # necessary to admit unrelated devices.
        self._unresolved_preparations = set()

    def prepare(self, device_id, address_id, request_id, **options):
        with self._lock:
            if request_id in self._prepared and request_id not in self._seen_requests:
                raise PermissionError("switch cycle owns this dispatch")
            scope=super().prepare(device_id,address_id,request_id,**options)
            self._unresolved_preparations.add(request_id)
            return scope

    def _prepare_bound_switch(self, device_id, address_id, request_id, *, cycle=None, **options):
        from netconsole.backend.v2_product_runtime_mesh import _Prepared
        with self._lock:
            if self._stopping or request_id in self._seen_requests or request_id in self._prepared:
                raise PermissionError("bound switch owner unavailable or duplicate")
            self._check_preparation(device_id)
            if cycle is None:
                self._seen_requests.add(request_id)
            owner = self._make_owner(device_id, address_id, **options)
            prepared = _Prepared(request_id, owner, device_id, address_id)
            self._prepared[request_id] = prepared
            self._unresolved_preparations.add(request_id)
            return prepared

    def unresolved_switch_devices(self):
        with self._lock:
            return {self._prepared[key].device_id for key in self._unresolved_preparations
                    if self._is_live(self._prepared[key])}

    def release_switch_cycle_dispatch(self, prepared):
        with self._lock:
            if (self._prepared.get(prepared.request_id) is not prepared
                    or prepared.request_id in self._seen_requests or self._is_live(prepared)):
                raise PermissionError("exact terminal switch cycle dispatch required")
            self._unresolved_preparations.discard(prepared.request_id)
            del self._prepared[prepared.request_id]

    def _is_live(self, item):
        from netconsole.backend.v2_product_runtime_mesh import _TERMINAL
        owner=item.owner
        if owner.unattended_state in {"BUSY","NOT_STARTED","DRAIN_UNCONFIRMED"}:
            return True
        snapshot=owner.task_snapshot()
        return (snapshot["status"]!="READ" or len(snapshot["tasks"])!=1
                or snapshot["tasks"][0]["state"] not in _TERMINAL)

    def _check_preparation(self, device_id):
        # Only this device-exclusive native owner is widened. The shared
        # scheduler still governs actual starts, raw budgets and cross-
        # operation device slots. Two pending exact owners are the bound.
        for key in tuple(self._unresolved_preparations):
            if not self._is_live(self._prepared[key]):
                self._unresolved_preparations.remove(key)
        active=[self._prepared[key] for key in self._unresolved_preparations]
        if len(active)>=2 or any(item.device_id==device_id for item in active):
            raise RuntimeError("switch device or prepared-owner budget already occupied")
        self._release_stale_preparation()

    def _retain_prepared(self):
        # Checked before allocation, while the coordinator lock is held.
        pass

    def _release_stale_preparation(self):
        from netconsole.backend.v2_product_runtime_mesh import _MAX_RETAINED
        if len(self._prepared)>=_MAX_RETAINED:
            stale=next((key for key in self._prepared if key in self._seen_requests
                        and key not in self._unresolved_preparations),None)
            if stale is None:raise RuntimeError("switch retained-owner budget occupied")
            del self._prepared[stale]

    def _current_switch_items(self):
        # Include all unfinished exact owners and the latest retained terminal
        # row; full persistent History remains in the separate paged query.
        with self._lock:
            latest=next(reversed(self._prepared.values()),None)
            if latest is None:
                return []
            current=[item for key,item in self._prepared.items() if key in self._unresolved_preparations]
            if latest not in current:
                current.append(latest)
        return current


class RuntimeSwitchPreparations(BoundedSwitchPreparations):
    """Serialize switch reservation with both native preparation entry points."""

    _collection_service = None

    def bind_switch_collection_service(self, service):
        with self._lock:
            if self._collection_service is not None and self._collection_service.site.active():
                raise ValueError("runtime switch collection service already attached")
            self._collection_service = service

    def prepare(self, device_id, address_id, request_id, **options):
        service = self._collection_service
        if service is None:
            return super().prepare(device_id, address_id, request_id, **options)
        with service._lock:
            service._require_unreserved(device_id)
            return super().prepare(device_id, address_id, request_id, **options)

    def _prepare_bound_switch(self, device_id, address_id, request_id, *, cycle=None, **options):
        service = self._collection_service
        if service is None:
            if cycle is not None:
                raise PermissionError("native switch cycle service unavailable")
            return super()._prepare_bound_switch(device_id, address_id, request_id, **options)
        with service._lock:
            if cycle is None:
                service._require_unreserved(device_id)
            elif service._cycle is not cycle or device_id not in cycle.devices:
                raise PermissionError("exact reserved switch cycle device required")
            return super()._prepare_bound_switch(device_id, address_id, request_id, cycle=cycle, **options)


class RuntimeFiniteSshDrainCoordinator:
    def exact_dispatch_owner(self, device_id,address_id,dispatch_id):
        with self._lock:
            return self._get(dispatch_id,device_id,address_id).owner

    def _task_owner(self, task_id, session_id):
        with self._lock:
            matches=[item for item in self._prepared.values() if (
                item.owner._drain_admission().task_id,item.owner._drain_admission().session_id)==(task_id,session_id)]
        if len(matches)!=1:
            raise PermissionError("exact current-launch finite task required")
        return matches[0]

    def _control_status(self, item, scheduler):
        owner=item.owner
        admission=owner._drain_admission()
        if hasattr(owner,"read_control_task"):
            task=owner.read_control_task()
        else:
            with self._admission.hold_site() as (site,_,__):
                task=read_collection_task(site,admission.task_id)
        if task is None or (task.session_id,task.operation)!=(admission.session_id,admission.operation):
            raise PermissionError("exact persisted finite task unavailable")
        # Tasks control status is authoritative even if the separate History
        # evidence is not available. In-flight tasks do not have a receipt yet.
        receipt = None
        if task.operation == "CONFIG_SAVE_FORCE":
            if task.raw_receipt_sha256 is not None:
                try:
                    evidence = owner.read_collection_evidence(task.task_id)
                    if evidence.task == task:
                        receipt = evidence.item.raw_receipt_sha256
                except (OSError, RuntimeError, ValueError, DatabaseError):
                    pass
        elif (task.state, task.outcome) in {("COMPLETED","OBSERVED"),("RAW_ONLY","RAW_ONLY")}:
            try:
                with self._admission.hold_site() as (site,_,__):
                    history=read_collection_history_task(site,task.task_id)
                    if history is not None and (
                        history.task_id,history.session_id,history.site_id,history.operation,
                        history.source_id,history.generation_id,history.device_id,history.address_id,history.role,
                        history.outcome,history.observed_at_ns,history.fact_count,
                    ) == (
                        admission.task_id,admission.session_id,admission.site_id,admission.operation,
                        admission.source_id,admission.generation_id,admission.device_id,admission.address_id,admission.role,
                        task.outcome,task.completed_at_ns,task.fact_count,
                    ) and type(history.raw_locator) is str and bool(history.raw_locator) and (
                        type(history.raw_receipt_sha256) is str and re.fullmatch(r"[0-9a-f]{64}",history.raw_receipt_sha256)
                    ):
                        # Verify the indexed receipt against the matching
                        # durable Tasks admission, not a guessed Task field.
                        exact=_read_completed_raw_binding(site,operation=history.operation,locator=history.raw_locator,
                            source_id=history.source_id,generation_id=history.generation_id,device_id=history.device_id,
                            address_id=history.address_id,role=history.role,fact_count=history.fact_count,
                            receipt_sha256=history.raw_receipt_sha256,allow_raw_only=task.outcome=="RAW_ONLY")
                        if exact == history:
                            receipt = history.raw_receipt_sha256
            except (OSError,RuntimeError,ValueError,DatabaseError):
                pass
        key=catalog_collection_job_id(self.operation,admission.site_id,item.device_id)
        active=scheduler.owns_job(key,owner)
        cancelable=active or task.state in {"ADMITTED","DISPATCH_CLAIMED","RUNNING","DRAIN_UNCONFIRMED"}
        if task.operation in {"SWITCH_LLDP", "SWITCH_PORT_INVENTORY"} and scheduler.owns_parked_device(
            f"{admission.site_id}:{item.device_id}", owner,
        ):
            # Terminal Tasks may be visible before the original native fence is released.
            cancelable = True
        if task.operation == "CONFIG_SAVE_FORCE" and owner.unattended_state == "DRAIN_UNCONFIRMED":
            cancelable = True
        return {"task_id":encode_id(task.task_id),"session_id":encode_id(task.session_id),"operation":task.operation,
                "state":task.state,"outcome":task.outcome,"fact_count":task.fact_count,
                "raw_receipt_sha256":receipt,"individual_cancel_available":cancelable}

    def control_snapshot(self,scheduler):
        # The actual persisted row remains visible while a running owner holds
        # its private lock. Never synthesize a task from a scheduler slot.
        with self._lock:
            item=next(reversed(self._prepared.values()),None)
        if item is None:
            return None
        admission=item.owner._drain_admission()
        try:
            task=self._control_status(item,scheduler)
            return {"session_id":encode_id(admission.session_id),"status":"READ","tasks":[task]}
        except (OSError,RuntimeError,ValueError,DatabaseError):
            return {"session_id":encode_id(admission.session_id),"status":"UNAVAILABLE","tasks":[]}

    def cancel_exact_task(self,scheduler,task_id,session_id):
        item=self._task_owner(task_id,session_id)
        owner=item.owner
        before=self._control_status(item,scheduler)
        if not before["individual_cancel_available"]:
            # Idempotent terminal readback, without permitting another task to
            # be stopped by its reused operation/device scheduler key.
            return {**before,"drain":"DRAINED"}
        owner.request_shutdown()
        key=catalog_collection_job_id(self.operation,owner._drain_admission().site_id,item.device_id)
        scheduler.cancel_owned(key,owner)
        drained=owner.shutdown_drained and not scheduler.owns_job(key,owner)
        after=self._control_status(item,scheduler)
        drained = drained and _finite_operation_terminal(after["operation"], after["state"])
        return {**after,"drain":"DRAINED" if drained else "DRAIN_PENDING"}

    def prepare(self, device_id, address_id, request_id, **options):
        with self._lock:
            previous = self._latest()
        if previous is not None and previous.unattended_state == "DRAIN_UNCONFIRMED":
            previous.recover_drain()
        return super().prepare(device_id,address_id,request_id,**options)

    def parked_dispatch(self, device_id, address_id, dispatch_id):
        with self._lock:
            owner = self._get(dispatch_id, device_id, address_id).owner
        return owner if owner._parked_guard is not None else None

    def recover_exact(self, device_id, address_id, dispatch_id):
        """Only a retained original private request can confirm its own drain."""
        with self._lock:
            owner = self._get(dispatch_id, device_id, address_id).owner
        if owner.unattended_state == "DRAIN_UNCONFIRMED" and not owner.recover_drain():
            return False
        if owner.unattended_state == "NOT_STARTED":
            # A timed-out HTTP that never reached its native owner can be
            # explicitly cancelled; don't create or start another task here.
            if not owner.cancel_unstarted_after_rejection():
                return False
        if owner.unattended_state in {"BUSY", "DRAIN_UNCONFIRMED", "NOT_STARTED"}:
            return False
        snapshot = owner.task_snapshot()
        return (snapshot["status"] == "READ" and len(snapshot["tasks"]) == 1
                and _finite_operation_terminal(self.operation, snapshot["tasks"][0]["state"]))

    def cancel_rejected(self, device_id, address_id, dispatch_id):
        with self._lock:
            selected = self._get(dispatch_id, device_id, address_id).owner
        return selected.cancel_unstarted_after_rejection()



def _finite_operation_terminal(operation, state):
    return state in {"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"} or (
        operation == "CONFIG_SAVE_FORCE" and state == "UNCONFIRMED"
    )


def install_exact_switch_stop_route(app, site, launch_id, *, operation, runtime_owner, scheduler, child_service=None):
    """A batch may stop only the owners whose private dispatch it prepared."""
    from fastapi import HTTPException, Request, Response
    from netconsole.core.v2_integer_identity import require_id
    paths={"SWITCH_LLDP":("switch-lldp","x-netconsole-switch-request"),
           "SWITCH_PORT_INVENTORY":("switch-port-inventory","x-netconsole-switch-port-request")}
    path,header=paths[operation]
    no_store={"Cache-Control":"no-store"}

    @app.post(f"/api/v2/integer/catalog/{path}/collect/stop")
    def stop_exact_switch(request:Request,response:Response,site_id:str,requested_launch_id:str,
                          device_id:str,address_id:str):
        response.headers.update(no_store)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=no_store)
        if (site_id,requested_launch_id)!=(str(site.site_id),launch_id):
            raise HTTPException(409,"native switch stop launch changed",headers=no_store)
        if (sorted(key for key,_ in request.query_params.multi_items())!=["address_id","device_id","requested_launch_id","site_id"]
            or request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
            raise HTTPException(400,"exact switch stop scope required",headers=no_store)
        try:
            if any(re.fullmatch(r"[1-9][0-9]{0,18}",value) is None for value in (device_id,address_id)):
                raise ValueError("invalid switch stop scope")
            device,address=require_id(int(device_id)),require_id(int(address_id))
        except ValueError:
            raise HTTPException(400,"invalid switch stop identity",headers=no_store) from None
        dispatch=request.headers.get(header)
        if (scheduler is None or type(dispatch) is not str or re.fullmatch(r"[a-f0-9]{32}",dispatch) is None
                or runtime_owner is None and child_service is None
                or runtime_owner is not None and not runtime_owner.has_request(dispatch)):
            raise HTTPException(403,"original native switch dispatch required",headers=no_store)
        if not site.active():
            raise HTTPException(503,"persistent V2 lease ended",headers=no_store)
        if runtime_owner is None:
            try:
                result = child_service.cancel_fixed(operation, device, address, dispatch)
            except PermissionError:
                raise HTTPException(403,"original fixed switch stop scope differs",headers=no_store) from None
            except (OSError,RuntimeError,ValueError,DatabaseError):
                raise HTTPException(503,"fixed switch stop drain unconfirmed",headers=no_store) from None
            response.status_code = 200 if result["drain"] == "DRAINED" else 202
            return {"site_id":encode_id(site.site_id),"launch_id":launch_id,
                    "device_id":encode_id(device),"address_id":encode_id(address),**result}
        try:
            owner=runtime_owner.exact_dispatch_owner(device,address,dispatch)
            admission=owner._drain_admission()
            if (admission.operation,admission.site_id,admission.device_id,admission.address_id)!=(operation,site.site_id,device,address):
                raise PermissionError("exact switch admission differs")
            result=(child_service.cancel(operation,device,address,dispatch) if child_service is not None
                    else runtime_owner.cancel_exact_task(scheduler,admission.task_id,admission.session_id))
            if result["drain"]=="DRAINED" and (result.get("raw_receipt_sha256") is not None or result["state"]=="CANCELLED"):
                # The batch result is a user-visible Raw claim, not merely an
                # indexed task summary. Reuse the exact native proof readback.
                try:
                    evidence=owner.read_collection_evidence(admission.task_id)
                    item=evidence.item
                    digest=item.raw_receipt_sha256
                    if (item.task_id,item.session_id,item.operation,item.outcome,item.fact_count)!=(
                        admission.task_id,admission.session_id,admission.operation,result["outcome"],result["fact_count"]
                    ) or type(digest) is not str or re.fullmatch(r"[a-f0-9]{64}",digest) is None:
                        raise PermissionError("exact stopped switch Raw differs")
                    result["raw_receipt_sha256"]=digest
                except (OSError,RuntimeError,ValueError,DatabaseError):
                    result["raw_receipt_sha256"]=None
        except PermissionError:
            raise HTTPException(403,"original native switch stop scope differs",headers=no_store) from None
        except (OSError,RuntimeError,ValueError,DatabaseError):
            raise HTTPException(503,"native switch stop drain unconfirmed",headers=no_store) from None
        response.status_code=200 if result["drain"]=="DRAINED" else 202
        return {"site_id":encode_id(site.site_id),"launch_id":launch_id,"device_id":encode_id(device),
                "address_id":encode_id(address),**result}


def run_native_finite_ssh_collection(scheduler, *, site, operation, device_id, address_id, dispatch_id,
                                 runtime_owner=None, fixed_owner=None, connection_hold_stop=None,
                                 admission_active=lambda: True, prepare_connection=None):
    """Shared verified finite SSH route; exact private owner and fence."""
    if (runtime_owner is None) == (fixed_owner is None):
        raise PermissionError("one exact finite SSH owner required")
    key = f"{site.site_id}:{device_id}"
    exact_owner=runtime_owner.exact_dispatch_owner(device_id,address_id,dispatch_id) if runtime_owner is not None else None

    def lease_active():
        # An exact task cancel also ends its connection wait before launch.
        return site.active() and admission_active() and (
            connection_hold_stop is None or exact_owner is None or not exact_owner._stop.is_set()
        )

    def capture():
        if prepare_connection is not None:
            prepare_connection()
        if runtime_owner is not None:
            try:
                return runtime_owner.run(device_id,address_id,dispatch_id=dispatch_id)
            finally:
                parked = runtime_owner.parked_dispatch(device_id,address_id,dispatch_id)
                if parked is not None:
                    scheduler.park_device(key,parked)
                    parked.bind_parked_scheduler(scheduler,key)
        try:
            return fixed_owner.run(dispatch_id=dispatch_id)
        finally:
            if fixed_owner.unattended_state == "DRAIN_UNCONFIRMED":
                scheduler.park_device(key,fixed_owner)

    try:
        return run_catalog_collection(scheduler,operation=operation,site_id=site.site_id,
            device_id=device_id,lease_active=lease_active,runtime_shared_owner=runtime_owner is not None,
            run=capture,owner_token=exact_owner if runtime_owner is not None else fixed_owner,
            connection_hold_stop=connection_hold_stop,
            native_ssh=runtime_owner is not None or fixed_owner._session is None)
    except CatalogCollectionNotStarted:
        # Resource checks can reject a duplicate before the scheduler reports ALREADY_ACTIVE.
        if runtime_owner is not None and not scheduler.owns_job(
            catalog_collection_job_id(operation, site.site_id, device_id), exact_owner,
        ):
            try:
                runtime_owner.cancel_rejected(device_id,address_id,dispatch_id)
            except (OSError, RuntimeError, ValueError, DatabaseError):
                # Keep an exact prepared task visible if cancellation cannot
                # be positively recorded before the native owner starts.
                pass
        raise
