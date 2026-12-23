"""Shared exact native finite SSH drain lifecycle, not a second scheduler."""
from contextlib import ExitStack
from sqlite3 import DatabaseError
from threading import Lock
from time import time_ns

from netconsole.backend.v2_product_finite_collection_readback import read_exact_finite_collection
from netconsole.backend.v2_persistent_collection_admission import run_catalog_collection, CatalogCollectionNotStarted, catalog_collection_job_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    confirm_collection_drain, finish_collection_task, read_collection_task, read_collection_history_task,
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
            device_id=device_id,lease_active=site.active,runtime_shared_owner=runtime_owner is not None,run=capture)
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
