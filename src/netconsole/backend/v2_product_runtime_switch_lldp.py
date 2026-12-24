"""Ordinary switch LLDP requests reuse the existing native Raw-first owner."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_switch_lldp import ApprovedSwitchLldpSlot
from netconsole.application.rail_transit.v2_integer_trackside_switch import IntegerTracksideSwitchRequest, _read_current_switch_address
from netconsole.backend.v2_product_switch_lldp_approval import ProductSwitchLldpOwner
from netconsole.backend.v2_product_runtime_ssh_drain import RuntimeFiniteSshDrainOwner, RuntimeFiniteSshDrainCoordinator, BoundedSwitchPreparations
from netconsole.backend.v2_product_fit_ap_credentials import PendingSwitchLldpCredential
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, admit_collection_task, finish_collection_task, read_collection_task,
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


class RuntimeSwitchLldpOwner(RuntimeFiniteSshDrainOwner, ProductSwitchLldpOwner):
    def __init__(self, runtime, binding, *, budget, sample):
        self._runtime_admission, self._runtime_binding = runtime, binding
        self._cancelled_unstarted = False
        self._initialize_runtime_drain()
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
        from netconsole.application.rail_transit.v2_persistent_switch_ports import confirmed_switch_port_vendor
        if confirmed_switch_port_vendor(site, request.device_id) != "H3C":
            raise PermissionError("runtime LLDP confirmed vendor changed")
        current = read_collection_task(site, grant.admission.task_id)
        if current is None or (current.session_id, current.operation, current.state) != (
            grant.admission.session_id, "SWITCH_LLDP", "ADMITTED",
        ):
            raise PermissionError("runtime LLDP exact prepared task changed")
        return grant.admission

    def _claim(self, grant, evidence):
        if grant != self._runtime_binding or evidence is not None:
            raise PermissionError("runtime LLDP durable dispatch changed")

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


class ProductRuntimeSwitchLldpCoordinator(BoundedSwitchPreparations, RuntimeFiniteSshDrainCoordinator, ProductRuntimeFiniteCoordinator):
    operations = frozenset({"SWITCH_LLDP"})

    def control_snapshot(self,scheduler):
        current=self._current_switch_items()
        if not current:
            return None
        rows=[]
        for item in current:
            try:
                row=self._control_status(item,scheduler)
                slot=item.owner._runtime_binding.slot
                row.update(target={"address":slot.approved_address,"role":slot.request.role})
                rows.append(row)
            except (OSError,RuntimeError,ValueError,DatabaseError):
                continue
        return {"session_id":encode_id(current[-1].owner._drain_admission().session_id),
                "status":"READ" if rows else "UNAVAILABLE","tasks":rows}

    def _make_owner(self, device_id, address_id):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
        runtime = self._admission
        p = runtime.pins
        preview = runtime.preview_target(device_id, address_id)
        if preview.kind != "switch":
            raise PermissionError("runtime LLDP selection is not a switch")
        from netconsole.application.rail_transit.v2_persistent_switch_ports import confirmed_switch_port_vendor
        with runtime.hold_site() as (site, _, __):
            if confirmed_switch_port_vendor(site, device_id) != "H3C":
                raise PermissionError("standalone LLDP is not yet supported for this switch vendor")
        allocated = runtime.allocate_target(device_id, address_id, self.operation)
        with runtime.hold_site() as (site, root, held), runtime.hold_local_source(site) as identity:
            target = resolve_runtime_target(site, device_id, address_id, source_id=identity.source_id, generation_id=identity.generation_id)
            if target != allocated or target.kind != preview.kind or (target.address, target.role) != (preview.address, preview.role):
                raise PermissionError("runtime LLDP selected target changed during allocation")
            if confirmed_switch_port_vendor(site, device_id) != "H3C":
                raise PermissionError("runtime LLDP confirmed vendor changed during allocation")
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

    def read_current(self, *, device_id, address_id, limit, cursor):
        with self._lock:
            latest = self._latest(device_id, address_id)
        if latest and latest.unattended_state in {"BUSY", "DRAIN_UNCONFIRMED"}:
            raise RuntimeError("runtime LLDP Current waits for confirmed drain")
        with self._admission.hold_site() as (site, _, __):
            if preview_runtime_target(site, device_id, address_id).kind != "switch":
                raise PermissionError("runtime LLDP read is not a registered switch")
            return read_switch_lldp_current(site, device_id=device_id, address_id=address_id, limit=limit, cursor=cursor)
