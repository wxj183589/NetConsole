"""Shared exact native finite SSH drain lifecycle, not a second scheduler."""
from contextlib import ExitStack
import re
from sqlite3 import DatabaseError
from netconsole.core.v2_integer_identity import encode_id
from threading import Lock
from time import time_ns

from netconsole.backend.v2_product_finite_collection_readback import read_exact_finite_collection
from netconsole.backend.v2_persistent_collection_admission import run_catalog_collection, CatalogCollectionNotStarted, catalog_collection_job_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    confirm_collection_drain, finish_collection_task, read_collection_task, read_collection_history_task,
    _read_completed_raw_binding,
)


class RuntimeFiniteSshDrainOwner:
    def _initialize_runtime_drain(self):
        self._runtime_capture_lock = Lock()
        self._parked_guard = None
        self._parked_scheduler = None

    def _drain_admission(self):
        return self._runtime_binding.admission

    def _drain_forbidden_ids(self):
        return self._runtime_binding.data_ids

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
        """Recheck only this owner's retained native handles, then commit failed drain proof."""
        if not self._runtime_capture_lock.acquire(blocking=False):
            return False
        try:
            if not self._lock.acquire(blocking=False):
                return False
            try:
                if self._parked_guard is None:
                    return not self._close_unconfirmed
                if self._parked_scheduler is None or self._exit_probe is None or not self._exit_probe():
                    return False
                try:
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
                    scheduler,key = self._parked_scheduler
                    if not scheduler.owns_parked_device(key,self):
                        return False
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
        return self._parked_guard is None and super().shutdown_drained

    def _cancel_unstarted_locked(self):
        if not self._used and not self._cancelled_unstarted:
            try:
                with self._runtime_admission.hold_site() as (site, _, __):
                    item = self._drain_admission()
                    status = read_collection_task(site, item.task_id)
                    if status is not None and status.state == "ADMITTED":
                        finish_collection_task(site, item, outcome="CANCELLED", error_code="owner_stopped_before_dispatch")
                        self._cancelled_unstarted = True
            except (OSError, RuntimeError, ValueError, DatabaseError):
                self._close_unconfirmed = True
                raise

    def request_shutdown(self):
        super().request_shutdown()
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._cancel_unstarted_locked()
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
            self._cancel_unstarted_locked()
            return self._cancelled_unstarted
        finally:
            self._lock.release()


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
        # The Tasks row is authoritative for state. A receipt digest is only
        # exposed when its matching History row and durable Raw binding agree.
        receipt = None
        if (task.state, task.outcome) in {("COMPLETED","OBSERVED"),("RAW_ONLY","RAW_ONLY")}:
            try:
                with self._admission.hold_site() as (site,_,__):
                    history = read_collection_history_task(site,task.task_id)
                    expected = (
                        admission.task_id,admission.session_id,admission.site_id,admission.operation,
                        admission.source_id,admission.generation_id,admission.device_id,admission.address_id,
                        admission.role,task.outcome,task.completed_at_ns,task.fact_count,
                    )
                    actual = None if history is None else (
                        history.task_id,history.session_id,history.site_id,history.operation,
                        history.source_id,history.generation_id,history.device_id,history.address_id,
                        history.role,history.outcome,history.observed_at_ns,history.fact_count,
                    )
                    if actual == expected and type(history.raw_locator) is str and history.raw_locator and (
                        type(history.raw_receipt_sha256) is str
                        and re.fullmatch(r"[0-9a-f]{64}",history.raw_receipt_sha256)
                    ):
                        exact = _read_completed_raw_binding(
                            site,operation=history.operation,locator=history.raw_locator,source_id=history.source_id,
                            generation_id=history.generation_id,device_id=history.device_id,address_id=history.address_id,
                            role=history.role,fact_count=history.fact_count,receipt_sha256=history.raw_receipt_sha256,
                            allow_raw_only=task.outcome=="RAW_ONLY",
                        )
                        if exact == history:
                            receipt = history.raw_receipt_sha256
            except (OSError,RuntimeError,ValueError,DatabaseError):
                pass
        key=catalog_collection_job_id(self.operation,admission.site_id,item.device_id)
        active=scheduler.owns_job(key,owner)
        cancelable=active or task.state in {"ADMITTED","DISPATCH_CLAIMED","RUNNING","DRAIN_UNCONFIRMED"}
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
        if drained and after["state"] not in {"COMPLETED","RAW_ONLY","FAILED","CANCELLED"}:
            drained=False
        return {**after,"drain":"DRAINED" if drained else "DRAIN_PENDING"}

    def prepare(self, device_id, address_id, request_id):
        with self._lock:
            previous = self._latest()
        if previous is not None and previous.unattended_state == "DRAIN_UNCONFIRMED":
            previous.recover_drain()
        return super().prepare(device_id,address_id,request_id)

    def parked_dispatch(self, device_id, address_id, dispatch_id):
        with self._lock:
            owner = self._get(dispatch_id, device_id, address_id).owner
        return owner if owner.unattended_state == "DRAIN_UNCONFIRMED" else None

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
        return snapshot["status"] == "READ" and len(snapshot["tasks"]) == 1 and snapshot["tasks"][0]["state"] in {
            "COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED",
        }

    def cancel_rejected(self, device_id, address_id, dispatch_id):
        with self._lock:
            selected = self._get(dispatch_id, device_id, address_id).owner
        return selected.cancel_unstarted_after_rejection()



def run_native_finite_ssh_collection(scheduler, *, site, operation, device_id, address_id, dispatch_id,
                                 runtime_owner=None, fixed_owner=None):
    """Shared verified finite SSH route; exact private owner and fence."""
    if (runtime_owner is None) == (fixed_owner is None):
        raise PermissionError("one exact finite SSH owner required")
    key = f"{site.site_id}:{device_id}"
    exact_owner=runtime_owner.exact_dispatch_owner(device_id,address_id,dispatch_id) if runtime_owner is not None else None

    def capture():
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
            device_id=device_id,lease_active=site.active,runtime_shared_owner=runtime_owner is not None,run=capture,owner_token=exact_owner)
    except CatalogCollectionNotStarted as exc:
        duplicate_owned_ticket = exc.admission == "ALREADY_ACTIVE" and scheduler.job_state(
            catalog_collection_job_id(operation,site.site_id,device_id),
        ) is not None
        if runtime_owner is not None and not duplicate_owned_ticket:
            try:
                runtime_owner.cancel_rejected(device_id,address_id,dispatch_id)
            except (OSError, RuntimeError, ValueError, DatabaseError):
                # Keep an exact prepared task visible if cancellation cannot
                # be positively recorded before the native owner starts.
                pass
        raise
