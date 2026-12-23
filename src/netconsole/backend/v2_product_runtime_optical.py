"""Ordinary authenticated FIT-AP optical selection on the enrolled V2 site."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_fit_ap import FitApOpticalCapture, TrustedFitApTargetApproval
from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import ApprovedFitApOpticalSlot
from netconsole.backend.v2_product_fit_ap_credentials import PendingFitApCredential
from netconsole.backend.v2_product_fit_ap_optical_approval import ProductFitApOpticalOwner
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.core.v2_integer_identity import SourceDeviceKey, encode_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, admit_collection_task, finish_collection_task, read_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest, _read_current_fit_ap_address
from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current


@dataclass(frozen=True, slots=True)
class RuntimeOpticalBinding:
    slot: ApprovedFitApOpticalSlot
    launch: str
    admission: CollectionAdmission

    @property
    def data_ids(self):
        slot = self.slot
        return (
            slot.target.reservation.enrollment.approved_root_file_id,
            slot.target.reservation.guard_file_id, slot.static_file_id, slot.dynamic_file_id,
            slot.raw_directory_id, slot.raw_file_id, slot.receipt_file_id,
        )


class RuntimeFitApOpticalOwner(ProductFitApOpticalOwner):
    """Reuse native optical Raw/Current assembly and exact terminal evidence.

    The independent parent runtime owns the selected site and private pending
    credential; the durable Tasks dispatch claim replaces a per-operation
    externally provisioned grant/consumed-proof file.
    """

    def __init__(self, admission, binding, *, budget, sample):
        self._runtime_admission, self._runtime_binding = admission, binding
        self._cancelled_unstarted = False
        super().__init__(
            admission._selection, admission._receipt, admission.launch_id,
            credential_provider=PendingFitApCredential(admission.launch_id, binding.slot.target),
            budget=budget, sample=sample,
        )
        self._last_task_id = binding.admission.task_id

    @contextmanager
    def _hold_grant(self, selection, receipt, launch_id):
        if (selection, receipt, launch_id) != (
            self._runtime_admission._selection, self._runtime_admission._receipt, self._runtime_admission.launch_id,
        ):
            raise PermissionError("runtime optical launch changed")
        with self._runtime_admission.hold_identity():
            yield self._runtime_binding

    @contextmanager
    def _hold_evidence(self, grant):
        if grant != self._runtime_binding:
            raise PermissionError("runtime optical binding changed")
        # The exact preallocated Tasks admission is the durable evidence;
        # there is no second independent operator evidence directory.
        yield None

    def _admit_task(self, site, grant):
        if grant != self._runtime_binding or _read_current_fit_ap_address(site, grant.slot.capture.target) != grant.slot.target.approved_address:
            raise PermissionError("runtime optical target differs from current Static relation")
        current = read_collection_task(site, grant.admission.task_id)
        if current is None or (current.session_id, current.operation, current.state) != (
            grant.admission.session_id, "FIT_AP_OPTICAL", "ADMITTED",
        ):
            raise PermissionError("runtime optical task is not the exact prepared admission")
        return grant.admission

    def _claim(self, grant, profile):
        # Base owner has already atomically verified the exact persisted
        # admission and advanced ADMITTED -> DISPATCH_CLAIMED -> RUNNING.
        if profile is not None or grant != self._runtime_binding:
            raise PermissionError("runtime optical durable dispatch context changed")

    def _revalidate_analysis(self):
        self._runtime_admission.require_current()

    @property
    def pending(self):
        return self._credential_provider

    def request_shutdown(self):
        super().request_shutdown()
        if not self._lock.acquire(blocking=False):
            return
        try:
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
                if task is None or (task.session_id, task.operation) != (item.session_id, "FIT_AP_OPTICAL"):
                    return snapshot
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


class ProductRuntimeOpticalCoordinator(ProductRuntimeFiniteCoordinator):
    operations = frozenset({"FIT_AP_OPTICAL"})

    @staticmethod
    def _controller_address(site, ap_id):
        with closing(site._open("static")) as db:
            rows = db.execute(
                """SELECT ac.device_id, a.address_id FROM fit_ap_ac r
                   JOIN devices ac ON ac.device_id=r.ac_id AND ac.kind='ac' AND ac.retired=0
                   JOIN management_addresses a ON a.device_id=ac.device_id AND a.role='PRIMARY'
                   WHERE r.fit_ap_id=? LIMIT 2""", (ap_id,),
            ).fetchall()
        if len(rows) != 1:
            raise PermissionError("runtime optical controller lacks a unique enrolled management address")
        return rows[0]

    def _make_owner(self, device_id: int, address_id: int):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw

        runtime = self._admission
        p = runtime.pins
        # Runtime admission owns exact local source allocation; no renderer or
        # per-operation file supplies a source/generation or controller ID.
        ap = runtime.allocate_target(device_id, address_id, "FIT_AP_OPTICAL")
        if ap.kind != "fit_ap":
            raise PermissionError("runtime optical target is not FIT-AP")
        with runtime.hold_site() as (site, _, __):
            controller_id, controller_address = self._controller_address(site, device_id)
        controller = runtime.allocate_target(controller_id, controller_address, "AC_FIT_AP_RESOURCES")
        if controller.kind != "ac" or (ap.source_id, ap.generation_id) != (controller.source_id, controller.generation_id):
            raise PermissionError("runtime optical AC and FIT-AP are not in one local source generation")
        with runtime.hold_site() as (site, root, held):
            # Both exact bindings and relationship are re-read after the
            # writer's allocation transaction, before Tasks/Raw admission.
            target = IntegerFitApRequest(
                site.site_id, SourceDeviceKey(controller.source_id, controller.generation_id, controller.local_device_id),
                SourceDeviceKey(ap.source_id, ap.generation_id, ap.local_device_id),
                controller.device_id, ap.device_id, ap.address_id, ap.role,
            )
            if _read_current_fit_ap_address(site, target) != ap.address:
                raise PermissionError("runtime optical Static relation changed")
            approved = TrustedFitApTargetApproval(p.reservation, target, ap.address)
            admitted = admit_collection_task(
                site, operation=self.operation, session_id=None, source_id=ap.source_id,
                generation_id=ap.generation_id, device_id=ap.device_id, address_id=ap.address_id, role=ap.role,
            )
            try:
                directory_id, raw_id, receipt_id = provision_finite_raw(
                    root, site, held, operation_directory="fit_ap_optical", session_id=admitted.session_id,
                )
                slot = ApprovedFitApOpticalSlot(
                    approved, FitApOpticalCapture(target, admitted.session_id, 1),
                    p.dynamic_file_id, directory_id, raw_id, receipt_id, p.static_file_id,
                )
                binding = RuntimeOpticalBinding(slot, runtime.launch_id, admitted)
            except BaseException as exc:
                finish_collection_task(site, admitted, outcome="FAILED", error_code=type(exc).__name__)
                raise
        try:
            return RuntimeFitApOpticalOwner(runtime, binding, budget=self._budget, sample=self._sample)
        except BaseException as exc:
            with runtime.hold_site() as (site, _, __):
                finish_collection_task(site, admitted, outcome="FAILED", error_code=type(exc).__name__)
            raise

    def read_current(self, *, fit_ap_id, address_id, after, limit):
        target = self._admission.resolve_target(fit_ap_id, address_id, self.operation)
        if target.kind != "fit_ap":
            raise PermissionError("runtime optical read is not FIT-AP")
        with self._lock:
            latest = self._latest(fit_ap_id, address_id)
        if latest and latest.unattended_state in {"BUSY", "DRAIN_UNCONFIRMED"}:
            raise RuntimeError("runtime optical Current waits for confirmed drain")
        # Exact current device/address under enrolled runtime root/index/guard.
        # No broad Dynamic lease is exposed to the renderer.
        with self._admission.hold_site() as (site, _, __):
            return read_fit_ap_optical_current(site, fit_ap_id=fit_ap_id, address_id=address_id, after=after, limit=limit)
