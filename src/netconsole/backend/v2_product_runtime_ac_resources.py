"""Ordinary AC/FIT-AP resource task using the existing finite native owner."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_ac_resources import ApprovedAcResourceSlot, _read_current_address
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import IntegerAcResourceCapture
from netconsole.backend.v2_product_ac_resources_approval import ProductAcResourceOwner
from netconsole.backend.v2_product_fit_ap_credentials import PendingAcResourceCredential
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, admit_collection_task, finish_collection_task, read_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import (
    _qualify, read_fit_ap_resource_current, _FIT_AP_RESOURCE_CURRENT_DDL, _FIT_AP_RESOURCE_FACTS_DDL,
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


class RuntimeAcResourceOwner(ProductAcResourceOwner):
    """Actual source provenance and durable admission replace per-operation grant files."""

    def __init__(self, runtime, binding, *, budget, sample):
        self._runtime_admission, self._runtime_binding = runtime, binding
        self._cancelled_unstarted = False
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

    def request_shutdown(self):
        super().request_shutdown()
        if not self._lock.acquire(blocking=False):
            return
        try:
            if not self._used and not self._cancelled_unstarted:
                try:
                    with self._runtime_admission.hold_site() as (site,_,__):
                        item=self._runtime_binding.admission
                        status=read_collection_task(site,item.task_id)
                        if status is not None and status.state=="ADMITTED":
                            finish_collection_task(site,item,outcome="CANCELLED",error_code="owner_stopped_before_dispatch")
                            self._cancelled_unstarted=True
                except (OSError,RuntimeError,ValueError,DatabaseError):
                    self._close_unconfirmed=True
                    raise
        finally:
            self._lock.release()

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
        with closing(site._open(domain)) as db:
            _qualify(db,site.site_id,domain,table,ddl)


class ProductRuntimeAcResourceCoordinator(ProductRuntimeFiniteCoordinator):
    operations=frozenset({"AC_FIT_AP_RESOURCES"})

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
        with self._admission.hold_site() as (site,_,__):
            from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
            if preview_runtime_target(site,ac_id,address_id).kind!="ac":
                raise PermissionError("runtime AC resource read target kind changed")
            return read_fit_ap_resource_current(site,ac_id=ac_id,address_id=address_id)
