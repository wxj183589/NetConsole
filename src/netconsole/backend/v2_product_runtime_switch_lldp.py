"""Ordinary switch LLDP requests reuse the existing native Raw-first owner."""
from contextlib import closing, contextmanager, ExitStack
from dataclasses import dataclass
from sqlite3 import DatabaseError
from threading import Lock
from time import time_ns

from netconsole.application.rail_transit.v2_persistent_switch_lldp import ApprovedSwitchLldpSlot
from netconsole.application.rail_transit.v2_integer_trackside_switch import IntegerTracksideSwitchRequest, _read_current_switch_address
from netconsole.backend.v2_product_switch_lldp_approval import ProductSwitchLldpOwner
from netconsole.backend.v2_product_finite_collection_readback import read_exact_finite_collection
from netconsole.backend.v2_product_fit_ap_credentials import PendingSwitchLldpCredential
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, admit_collection_task, finish_collection_task, read_collection_task,
    confirm_collection_drain, read_collection_history_task,
)
from netconsole.repositories.v2_persistent_switch_lldp import _qualify, read_switch_lldp_current, _lldp_transaction_guard
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target, preview_runtime_target


@dataclass(frozen=True, slots=True)
class RuntimeSwitchLldpBinding:
    slot: ApprovedSwitchLldpSlot
    launch: str
    admission: CollectionAdmission

    @property
    def data_ids(self):
        slot = self.slot
        return (slot.reservation.enrollment.approved_root_file_id, slot.reservation.guard_file_id,
                slot.static_file_id, slot.dynamic_file_id, slot.raw_directory_id, slot.raw_file_id,
                slot.receipt_file_id)


class RuntimeSwitchLldpOwner(ProductSwitchLldpOwner):
    def __init__(self, runtime, binding, *, budget, sample):
        self._runtime_admission, self._runtime_binding = runtime, binding
        self._cancelled_unstarted = False
        self._runtime_capture_lock = Lock()
        self._parked_guard = None
        self._parked_scheduler = None
        super().__init__(runtime._selection, runtime._receipt, runtime.launch_id,
                         credential_provider=PendingSwitchLldpCredential(runtime.launch_id, binding.slot),
                         budget=budget, sample=sample)
        self._last_task_id = binding.admission.task_id

    @property
    def pending(self):
        return self._credential_provider

    @contextmanager
    def _hold_grant(self, selection, receipt, launch_id):
        from netconsole.backend.v2_product_local_source import hold_profile
        runtime = self._runtime_admission
        if (selection, receipt, launch_id) != (runtime._selection, runtime._receipt, runtime.launch_id):
            raise PermissionError("runtime LLDP launch changed")
        request = self._runtime_binding.slot.request
        with runtime.hold_identity(), hold_profile(runtime) as (_, __, identity, file_id):
            if (identity is None or identity.state != "COMMITTED" or file_id != runtime._local_profile_id
                    or (identity.source_id, identity.generation_id) != (request.source_id, request.generation_id)):
                raise PermissionError("runtime LLDP local source profile changed")
            yield self._runtime_binding

    @contextmanager
    def _hold_evidence(self, grant):
        if grant != self._runtime_binding:
            raise PermissionError("runtime LLDP binding changed")
        yield None

    def _expected_index_ids(self):
        return self._runtime_admission.pins.tasks_file_id, self._runtime_admission.pins.history_file_id

    def _admit_task(self, site, grant):
        request = grant.slot.request
        if grant != self._runtime_binding:
            raise PermissionError("runtime LLDP binding changed")
        with site.transaction_guard(), closing(site._open("static")) as db:
            if _read_current_switch_address(db, request) != (grant.slot.approved_address,):
                raise PermissionError("runtime LLDP selected target changed")
        current = read_collection_task(site, grant.admission.task_id)
        if current is None or (current.session_id, current.operation, current.state) != (
            grant.admission.session_id, "SWITCH_LLDP", "ADMITTED",
        ):
            raise PermissionError("runtime LLDP exact prepared task changed")
        return grant.admission

    def _claim(self, grant, evidence):
        if grant != self._runtime_binding or evidence is not None:
            raise PermissionError("runtime LLDP durable dispatch changed")

    def run(self, *, dispatch_id=None):
        # Keep the same native physical guard from preflight until actual
        # SSH close, Raw, Current and terminal History are all known. A
        # failed close cannot hand this site's ownership to stopped copy.
        if not self._runtime_capture_lock.acquire(blocking=False):
            raise RuntimeError("runtime LLDP capture already active")
        held = ExitStack()
        try:
            if self._parked_guard is not None:
                raise RuntimeError("runtime LLDP native drain unconfirmed")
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
                raise RuntimeError("runtime LLDP native guard was not parked")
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
                    item = self._runtime_binding.admission
                    with self._runtime_admission.hold_site() as (site, root, held):
                        confirm_collection_drain(site, item, confirmed_at_ns=time_ns())
                        task = read_collection_task(site,item.task_id)
                        history = read_collection_history_task(site,item.task_id)
                        if (task is None or history is None or task.state != "FAILED" or history.outcome != "FAILED"
                                or task.session_id != item.session_id or history.session_id != item.session_id):
                            return False
                        if self._readback is not None:
                            read_exact_finite_collection(root,site,held,proof=self._readback,
                                forbidden_ids=self._runtime_binding.data_ids)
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
                    item = self._runtime_binding.admission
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

    @property
    def unattended_state(self):
        state = super().unattended_state
        return "STOPPED" if state == "NOT_STARTED" and self._cancelled_unstarted else state

    def task_snapshot(self):
        item = self._runtime_binding.admission
        snapshot = {"session_id": encode_id(item.session_id), "status": "UNAVAILABLE", "tasks": []}
        if not self._lock.acquire(blocking=False):
            return snapshot
        try:
            with self._runtime_admission.hold_site() as (site, _, __):
                task = read_collection_task(site, item.task_id)
                if task is not None and (task.session_id, task.operation) == (item.session_id, "SWITCH_LLDP"):
                    snapshot.update(status="READ", tasks=[{
                        "task_id": encode_id(task.task_id), "session_id": encode_id(task.session_id),
                        "operation": task.operation, "state": task.state, "outcome": task.outcome,
                        "fact_count": task.fact_count,
                    }])
            return snapshot
        except (OSError, RuntimeError, ValueError, DatabaseError):
            return snapshot
        finally:
            self._lock.release()


def qualify_runtime_switch_lldp(site):
    with _lldp_transaction_guard(site), closing(site._open("dynamic")) as db:
        _qualify(db, site.site_id)


class ProductRuntimeSwitchLldpCoordinator(ProductRuntimeFiniteCoordinator):
    operations = frozenset({"SWITCH_LLDP"})

    def _make_owner(self, device_id, address_id):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
        runtime = self._admission
        p = runtime.pins
        preview = runtime.preview_target(device_id, address_id)
        if preview.kind != "switch":
            raise PermissionError("runtime LLDP selection is not a switch")
        allocated = runtime.allocate_target(device_id, address_id, self.operation)
        with runtime.hold_site() as (site, root, held), runtime.hold_local_source(site) as identity:
            target = resolve_runtime_target(site, device_id, address_id, source_id=identity.source_id, generation_id=identity.generation_id)
            if target != allocated or target.kind != preview.kind or (target.address, target.role) != (preview.address, preview.role):
                raise PermissionError("runtime LLDP selected target changed during allocation")
            qualify_runtime_switch_lldp(site)
            request = IntegerTracksideSwitchRequest(
                site.site_id, target.source_id, target.generation_id, target.local_device_id,
                target.device_id, target.address_id, target.role,
            )
            admitted = admit_collection_task(
                site, operation=self.operation, session_id=None, source_id=target.source_id,
                generation_id=target.generation_id, device_id=target.device_id, address_id=target.address_id, role=target.role,
            )
            try:
                directory, raw, receipt = provision_finite_raw(
                    root, site, held, operation_directory="switch_lldp", session_id=admitted.session_id,
                )
                slot = ApprovedSwitchLldpSlot(
                    p.reservation, request, target.address, admitted.session_id, p.dynamic_file_id,
                    directory, raw, receipt, static_file_id=p.static_file_id,
                )
                binding = RuntimeSwitchLldpBinding(slot, runtime.launch_id, admitted)
            except BaseException as exc:
                finish_collection_task(site, admitted, outcome="FAILED", error_code=type(exc).__name__)
                raise
        try:
            return RuntimeSwitchLldpOwner(runtime, binding, budget=self._budget, sample=self._sample)
        except BaseException as exc:
            with runtime.hold_site() as (site, _, __):
                finish_collection_task(site, admitted, outcome="FAILED", error_code=type(exc).__name__)
            raise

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

    def read_current(self, *, device_id, address_id, limit, cursor):
        with self._lock:
            latest = self._latest(device_id, address_id)
        if latest and latest.unattended_state in {"BUSY", "DRAIN_UNCONFIRMED"}:
            raise RuntimeError("runtime LLDP Current waits for confirmed drain")
        with self._admission.hold_site() as (site, _, __):
            if preview_runtime_target(site, device_id, address_id).kind != "switch":
                raise PermissionError("runtime LLDP read is not a registered switch")
            return read_switch_lldp_current(site, device_id=device_id, address_id=address_id, limit=limit, cursor=cursor)
