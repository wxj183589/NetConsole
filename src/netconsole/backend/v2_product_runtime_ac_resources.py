"""Ordinary AC/FIT-AP resource task using the existing finite native owner."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_ac_resources import (
    ApprovedAcResourceSlot, _current_ac_history_item, _read_current_address,
    read_current_ac_unauthenticated, verify_native_ac_current,
)
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import IntegerAcResourceCapture
from netconsole.backend.v2_product_ac_resources_approval import ProductAcResourceOwner
from netconsole.backend.v2_product_fit_ap_credentials import PendingAcResourceCredential
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
from netconsole.backend.v2_product_runtime_ssh_drain import RuntimeFiniteSshDrainOwner, RuntimeFiniteSshDrainCoordinator
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, admit_collection_task, finish_collection_task, read_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import (
    _qualify, _ac_transaction_guard, read_fit_ap_resource_current, _FIT_AP_RESOURCE_CURRENT_DDL, _FIT_AP_RESOURCE_FACTS_DDL,
)
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target


@dataclass(frozen=True, slots=True)
class RuntimeAcResourceBinding:
    slot: ApprovedAcResourceSlot
    launch: str
    admission: CollectionAdmission
    local_device_id: int

    @property
    def data_ids(self):
        slot = self.slot
        return (slot.reservation.enrollment.approved_root_file_id, slot.reservation.guard_file_id,
                slot.static_file_id, slot.dynamic_file_id, slot.raw_directory_id, slot.raw_file_id,
                slot.receipt_file_id)


class RuntimeAcResourceOwner(RuntimeFiniteSshDrainOwner, ProductAcResourceOwner):
    """Actual source provenance and durable admission replace per-operation grant files."""

    def __init__(self, runtime, binding, *, budget, sample):
        self._runtime_admission, self._runtime_binding = runtime, binding
        self._cancelled_unstarted = False
        self._initialize_runtime_drain()
        super().__init__(runtime._selection, runtime._receipt, runtime.launch_id,
                         credential_provider=PendingAcResourceCredential(runtime.launch_id,binding.slot),
                         budget=budget,sample=sample)
        self._last_task_id = binding.admission.task_id

    @property
    def pending(self):
        return self._credential_provider

    def _assert_target(self, target):
        capture = self._runtime_binding.slot.capture
        if (target.kind, target.source_id,target.generation_id,target.local_device_id,target.role,target.address) != (
            "ac",capture.source_id,capture.generation_id,self._runtime_binding.local_device_id,capture.role,capture.approved_address,
        ):
            raise PermissionError("runtime AC resource local target changed")

    @contextmanager
    def _hold_grant(self, selection, receipt, launch_id):
        from netconsole.backend.v2_product_local_source import hold_profile
        runtime = self._runtime_admission
        if (selection,receipt,launch_id) != (runtime._selection,runtime._receipt,runtime.launch_id):
            raise PermissionError("runtime AC resource launch changed")
        capture = self._runtime_binding.slot.capture
        with runtime.hold_identity(), hold_profile(runtime) as (_,__,identity,file_id):
            if (identity is None or identity.state!="COMMITTED" or file_id!=runtime._local_profile_id
                    or (identity.source_id,identity.generation_id)!=(capture.source_id,capture.generation_id)):
                raise PermissionError("runtime AC resource local source profile changed")
            yield self._runtime_binding

    @contextmanager
    def _hold_evidence(self, grant):
        if grant != self._runtime_binding:
            raise PermissionError("runtime AC resource binding changed")
        yield None

    def _expected_index_ids(self):
        return (self._runtime_admission.pins.tasks_file_id,self._runtime_admission.pins.history_file_id)

    def _admit_task(self, site, grant):
        capture = grant.slot.capture
        if grant!=self._runtime_binding or _read_current_address(site,capture)!=capture.approved_address:
            raise PermissionError("runtime AC resource selection changed")
        self._assert_target(resolve_runtime_target(site,capture.ac_id,capture.address_id,
            source_id=capture.source_id,generation_id=capture.generation_id))
        status=read_collection_task(site,grant.admission.task_id)
        if status is None or (status.session_id,status.operation,status.state)!=(grant.admission.session_id,"AC_FIT_AP_RESOURCES","ADMITTED"):
            raise PermissionError("runtime AC resource task admission changed")
        return grant.admission

    def _claim(self, grant, evidence):
        if grant!=self._runtime_binding or evidence is not None:
            raise PermissionError("runtime AC resource task claim changed")

    def _revalidate_analysis(self):
        capture=self._runtime_binding.slot.capture
        self._assert_target(self._runtime_admission.resolve_target(capture.ac_id,capture.address_id,"AC_FIT_AP_RESOURCES"))

    @property
    def unattended_state(self):
        state=super().unattended_state
        return "STOPPED" if state=="NOT_STARTED" and self._cancelled_unstarted else state

    def task_snapshot(self):
        item=self._runtime_binding.admission
        snapshot={"session_id":encode_id(item.session_id),"status":"UNAVAILABLE","tasks":[]}
        if not self._lock.acquire(blocking=False):
            return snapshot
        try:
            with self._runtime_admission.hold_site() as (site,_,__):
                task=read_collection_task(site,item.task_id)
                if task is not None and (task.session_id,task.operation)==(item.session_id,"AC_FIT_AP_RESOURCES"):
                    snapshot.update(status="READ",tasks=[{
                        "task_id":encode_id(task.task_id),"session_id":encode_id(task.session_id),
                        "operation":task.operation,"state":task.state,"outcome":task.outcome,"fact_count":task.fact_count,
                    }])
            return snapshot
        except (OSError,RuntimeError,ValueError,DatabaseError):
            return snapshot
        finally:
            self._lock.release()


def qualify_runtime_ac_resource(site):
    for domain,table,ddl in (
        ("dynamic","fit_ap_resource_current",_FIT_AP_RESOURCE_CURRENT_DDL),
        ("history","fit_ap_resource_facts",_FIT_AP_RESOURCE_FACTS_DDL),
    ):
        with _ac_transaction_guard(site), closing(site._open(domain)) as db:
            _qualify(db,site.site_id,domain,table,ddl)


class ProductRuntimeAcResourceCoordinator(RuntimeFiniteSshDrainCoordinator, ProductRuntimeFiniteCoordinator):
    operations=frozenset({"AC_FIT_AP_RESOURCES"})

    batch = None

    def attach_batch(self, scheduler, lease_active):
        from netconsole.backend.v2_product_ac_resource_batch import ProductAcResourceBatch
        if self.batch is not None:
            raise RuntimeError("AC resource batch already attached")
        self.batch = ProductAcResourceBatch(self, scheduler, lease_active)

    def start_batch(self, request_id, targets):
        with self._lock:
            if self.batch is None or self._stopping:
                raise PermissionError("AC resource batch unavailable or stopping")
            self.batch.start(request_id, targets)

    def prepare(self, device_id, address_id, request_id):
        with self._lock:
            if self.batch is not None and self.batch.busy:
                raise RuntimeError("AC resource batch owns finite dispatch")
            return super().prepare(device_id, address_id, request_id)

    def prepare_batch_target(self, device_id, address_id, request_id, expected_role, expected_address):
        from netconsole.backend.v2_product_runtime_mesh import _MAX_RETAINED, _Prepared
        from netconsole.storage.v2_catalog_operator_receipt import _hex
        require_id(device_id); require_id(address_id)
        with self._lock:
            if self.batch is None or not self.batch.busy or self._stopping or not _hex(request_id, 32) or request_id in self._seen_requests:
                raise PermissionError("AC resource batch not active or duplicate dispatch")
            for item in self._prepared.values():
                if item.device_id == device_id and item.owner.unattended_state in {"BUSY", "NOT_STARTED", "DRAIN_UNCONFIRMED"}:
                    raise RuntimeError("same AC already owns a native task")
            if len(self._prepared) >= _MAX_RETAINED:
                stale_id = next((key for key, item in self._prepared.items()
                    if item.owner.unattended_state not in {"BUSY", "NOT_STARTED", "DRAIN_UNCONFIRMED"}), None)
                if stale_id is None:
                    raise RuntimeError("AC resource owner retention full")
                del self._prepared[stale_id]
            self._seen_requests.add(request_id)
            owner = self._make_owner(device_id, address_id)
            capture = owner._runtime_binding.slot.capture
            if (capture.role, capture.approved_address) != (expected_role, expected_address):
                owner.request_shutdown()
                with self._admission.hold_site() as (site, _, __):
                    finish_collection_task(site, owner._runtime_binding.admission,
                                           outcome="FAILED", error_code="TARGET_CHANGED_BEFORE_DISPATCH")
                raise PermissionError("AC management address changed before native admission")
            self._prepared[request_id] = _Prepared(request_id, owner, device_id, address_id)
            return owner.pending.scope

    def batch_owner_token(self, dispatch, device_id=None, address_id=None):
        with self._lock:
            return self._get(dispatch, device_id, address_id).owner

    def batch_task_snapshot(self, dispatch):
        with self._lock:
            return self._get(dispatch).owner.task_snapshot()

    def control_snapshot(self, scheduler):
        with self._lock:
            items = tuple(self._prepared.values())
        if not items:
            return None
        rows = []
        for item in items:
            try:
                rows.append(self._control_status(item, scheduler))
            except (OSError, RuntimeError, ValueError, DatabaseError):
                continue
        latest = items[-1].owner._drain_admission()
        return {"session_id": encode_id(latest.session_id), "status": "READ" if rows else "UNAVAILABLE", "tasks": rows}

    def cancel_exact_task(self, scheduler, task_id, session_id):
        item = self._task_owner(task_id, session_id)
        owner = item.owner
        before = self._control_status(item, scheduler)
        if not before["individual_cancel_available"]:
            return {**before, "drain": "DRAINED"}
        grouped = self.batch is not None and self.batch.cancel_exact_owner(owner, item.request_id, item.device_id)
        if not grouped:
            owner.request_shutdown()
            scheduler.cancel_owned(catalog_collection_job_id(self.operation, self._admission.enrollment.site_id, item.device_id), owner)
        after = self._control_status(item, scheduler)
        drained = owner.shutdown_drained and after["state"] in {"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"}
        return {**after, "drain": "DRAINED" if drained else "DRAIN_PENDING"}

    def read_batch_evidence(self, dispatch):
        with self._lock:
            owner = self._get(dispatch).owner
        return owner.read_collection_evidence(owner.last_task_id)

    def recover_parked_owner(self, owner, scheduler, device_id):
        with self._lock:
            if not any(item.owner is owner and item.device_id == device_id for item in self._prepared.values()):
                return False
        try:
            key = f"{self._admission.enrollment.site_id}:{device_id}"
            if not scheduler.owns_parked_device(key, owner) or not owner.shutdown_drained:
                return False
            snapshot = owner.task_snapshot()
            if snapshot["status"] != "READ" or len(snapshot["tasks"]) != 1:
                return False
            return scheduler.release_parked_device(key, owner)
        except (OSError, RuntimeError, ValueError, DatabaseError):
            return False

    def recover_target(self, dispatch, device_id, address_id, scheduler):
        with self._lock:
            owner = self._get(dispatch, device_id, address_id).owner
        if self.batch is not None and self.batch.owns_parked_owner(owner):
            return False
        return self.recover_parked_owner(owner, scheduler, device_id)

    def request_shutdown(self):
        if self.batch is not None:
            self.batch.stop()
            self.batch.recover()
        super().request_shutdown()

    @property
    def unattended_state(self):
        if self.batch is not None:
            status = self.batch.snapshot(summary=True)["status"]
            if status in {"preflight", "running"}:
                return "BUSY"
            if status == "drain_unconfirmed":
                return "DRAIN_UNCONFIRMED"
        return super().unattended_state

    @property
    def shutdown_drained(self):
        if self._stopping and self.batch is not None and not self.batch.busy:
            self.batch.recover()
        return (self.batch is None or not self.batch.busy) and super().shutdown_drained

    def _make_owner(self,device_id,address_id):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
        runtime=self._admission
        p=runtime.pins
        preview=runtime.preview_target(device_id,address_id)
        if preview.kind!="ac":
            raise PermissionError("runtime resource selection is not AC")
        allocated=runtime.allocate_target(device_id,address_id,self.operation)
        with runtime.hold_site() as (site,root,held),runtime.hold_local_source(site) as identity:
            target=resolve_runtime_target(site,device_id,address_id,source_id=identity.source_id,generation_id=identity.generation_id)
            if target!=allocated or target.kind!=preview.kind:
                raise PermissionError("runtime AC resource target changed during allocation")
            qualify_runtime_ac_resource(site)
            capture=IntegerAcResourceCapture(site.site_id,target.source_id,target.generation_id,
                target.device_id,target.address_id,target.role,target.address)
            admitted=admit_collection_task(site,operation=self.operation,session_id=None,source_id=target.source_id,
                generation_id=target.generation_id,device_id=target.device_id,address_id=target.address_id,role=target.role)
            try:
                directory,raw,receipt=provision_finite_raw(root,site,held,operation_directory="ac_fit_ap_resources",
                    session_id=admitted.session_id)
                slot=ApprovedAcResourceSlot(p.reservation,capture,admitted.session_id,p.dynamic_file_id,
                    directory,raw,receipt,p.static_file_id)
                binding=RuntimeAcResourceBinding(slot,runtime.launch_id,admitted,target.local_device_id)
            except BaseException as exc:
                finish_collection_task(site,admitted,outcome="FAILED",error_code=type(exc).__name__)
                raise
        try:
            return RuntimeAcResourceOwner(runtime,binding,budget=self._budget,sample=self._sample)
        except BaseException as exc:
            with runtime.hold_site() as (site,_,__):
                finish_collection_task(site,admitted,outcome="FAILED",error_code=type(exc).__name__)
            raise

    def read_current(self,*,ac_id,address_id):
        from netconsole.backend.v2_product_local_source import hold_profile
        from netconsole.repositories.v2_persistent_collector_source import read_local_source_identity
        from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
        runtime=self._admission
        with runtime.hold_site() as (site,root,held),site.transaction_guard():
            target=preview_runtime_target(site,ac_id,address_id)
            if target.kind!="ac":
                raise PermissionError("runtime AC resource read target kind changed")
            current=read_fit_ap_resource_current(site,ac_id=ac_id,address_id=address_id)
            if current["status"]=="absent":
                return current
            # A different source from this machine's Profile can still claim
            # an indexed native observation. Reject conflicting provenance
            # before the legacy peer path can return that Current.
            try:
                _current_ac_history_item(site,current,role=target.role)
            except PermissionError as exc:
                raise ValueError("AC Current indexed source evidence differs") from exc
            # Only independently registered local native capture is changed
            # here; existing peer return retains its separate reader contract.
            with hold_profile(runtime) as (_,__,local,file_id):
                if local is None:
                    if runtime._local_profile_id is not None:
                        raise ValueError("AC Current local source profile disappeared")
                elif (local.state!="COMMITTED" or file_id!=runtime._local_profile_id
                      or not read_local_source_identity(site,local.source_id,local.generation_id,local.name)):
                    raise ValueError("AC Current local source profile differs")
                elif current["source_id"]==local.source_id:
                    if current["generation_id"]!=local.generation_id:
                        raise ValueError("AC Current local source generation differs")
                    try:
                        verify_native_ac_current(site,root,held,current,role=target.role,address=target.address)
                    except PermissionError as exc:
                        raise ValueError("AC Current terminal evidence is unconfirmed") from exc
            return current

    def read_unauthenticated(self, **selection):
        with self._admission.hold_site() as (site,root,held):
            return read_current_ac_unauthenticated(site,root,held,**selection)
