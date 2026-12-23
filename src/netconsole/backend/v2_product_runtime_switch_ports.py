"""Ordinary switch port inventory requests reuse the existing native Raw-first owner."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_switch_lldp import ApprovedSwitchLldpSlot
from netconsole.application.rail_transit.v2_persistent_switch_port_capture import ApprovedSwitchPortSlot
from netconsole.application.rail_transit.v2_persistent_switch_ports import IntegerSwitchPortCapture
from netconsole.application.rail_transit.v2_integer_trackside_switch import IntegerTracksideSwitchRequest, _read_current_switch_address
from netconsole.backend.v2_product_switch_ports_approval import ProductSwitchPortOwner
from netconsole.backend.v2_product_fit_ap_credentials import PendingSwitchPortCredential
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.backend.v2_product_runtime_ssh_drain import RuntimeFiniteSshDrainOwner, RuntimeFiniteSshDrainCoordinator
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, admit_collection_task, finish_collection_task, read_collection_task,
)
from netconsole.repositories.v2_persistent_switch_ports import (
    _qualify, _CURRENT_COLUMNS, _FACT_COLUMNS, _SWITCH_PORT_CURRENT_DDL, _SWITCH_PORT_FACTS_DDL, read_switch_port_current, _port_transaction_guard,
)
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target, preview_runtime_target


@dataclass(frozen=True, slots=True)
class RuntimeSwitchPortBinding:
    slot: ApprovedSwitchPortSlot
    host_slot: ApprovedSwitchLldpSlot
    launch: str
    admission: CollectionAdmission

    @property
    def data_ids(self):
        slot = self.slot
        return (slot.reservation.enrollment.approved_root_file_id, slot.reservation.guard_file_id,
                slot.static_file_id, slot.dynamic_file_id, slot.raw_directory_id, slot.raw_file_id,
                slot.receipt_file_id)


class RuntimeSwitchPortOwner(RuntimeFiniteSshDrainOwner, ProductSwitchPortOwner):
    def __init__(self, runtime, binding, *, budget, sample):
        self._runtime_admission, self._runtime_binding = runtime, binding
        self._cancelled_unstarted = False
        self._initialize_runtime_drain()
        super().__init__(runtime._selection, runtime._receipt, runtime.launch_id,
                         credential_provider=PendingSwitchPortCredential(runtime.launch_id, binding.host_slot),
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
            raise PermissionError("runtime switch port launch changed")
        request = self._runtime_binding.host_slot.request
        with runtime.hold_identity(), hold_profile(runtime) as (_, __, identity, file_id):
            if (identity is None or identity.state != "COMMITTED" or file_id != runtime._local_profile_id
                    or (identity.source_id, identity.generation_id) != (request.source_id, request.generation_id)):
                raise PermissionError("runtime switch port local source profile changed")
            yield self._runtime_binding

    @contextmanager
    def _hold_evidence(self, grant):
        if grant != self._runtime_binding:
            raise PermissionError("runtime switch port binding changed")
        yield None

    def _expected_index_ids(self):
        return self._runtime_admission.pins.tasks_file_id, self._runtime_admission.pins.history_file_id

    def _admit_task(self, site, grant):
        request = grant.host_slot.request
        if grant != self._runtime_binding:
            raise PermissionError("runtime switch port binding changed")
        with site.transaction_guard(), closing(site._open("static")) as db:
            if _read_current_switch_address(db, request) != (grant.slot.target.approved_address,):
                raise PermissionError("runtime switch port selected target changed")
        current = read_collection_task(site, grant.admission.task_id)
        if current is None or (current.session_id, current.operation, current.state) != (
            grant.admission.session_id, "SWITCH_PORT_INVENTORY", "ADMITTED",
        ):
            raise PermissionError("runtime switch port exact prepared task changed")
        return grant.admission

    def _revalidate_analysis(self):
        request = self._runtime_binding.host_slot.request
        current = self._runtime_admission.resolve_target(request.device_id, request.address_id, "SWITCH_PORT_INVENTORY")
        if (current.kind,current.source_id,current.generation_id,current.local_device_id,current.role,current.address) != (
            "switch",request.source_id,request.generation_id,request.local_device_id,request.role,self._runtime_binding.host_slot.approved_address,
        ):
            raise PermissionError("runtime switch port target changed before projection")

    def _claim(self, grant, evidence):
        if grant != self._runtime_binding or evidence is not None:
            raise PermissionError("runtime switch port durable dispatch changed")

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
                if task is not None and (task.session_id, task.operation) == (item.session_id, "SWITCH_PORT_INVENTORY"):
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


def qualify_runtime_switch_port(site):
    for domain, table, columns, ddl in (
        ("dynamic","switch_port_current",_CURRENT_COLUMNS,_SWITCH_PORT_CURRENT_DDL),
        ("history","switch_port_facts",_FACT_COLUMNS,_SWITCH_PORT_FACTS_DDL),
    ):
        with _port_transaction_guard(site), closing(site._open(domain)) as db:
            _qualify(db,site.site_id,table,columns,domain)
            if db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?",(table,)).fetchone() != (ddl,) or db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name=?",(table,),
            ).fetchone() is not None:
                raise ValueError("runtime switch port exact schema differs")


class ProductRuntimeSwitchPortCoordinator(RuntimeFiniteSshDrainCoordinator, ProductRuntimeFiniteCoordinator):
    operations = frozenset({"SWITCH_PORT_INVENTORY"})

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # At most two unfinished preparations. Once an exact terminal Tasks
        # row and native close are read, no repeated scan of all old owners is
        # necessary to admit unrelated devices.
        self._unresolved_preparations = set()

    def prepare(self, device_id, address_id, request_id):
        with self._lock:
            scope=super().prepare(device_id,address_id,request_id)
            self._unresolved_preparations.add(request_id)
            return scope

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
            raise RuntimeError("switch port device or prepared-owner budget already occupied")
        self._release_stale_preparation()

    def _retain_prepared(self):
        # Checked before allocation, while the coordinator lock is held.
        pass

    def _release_stale_preparation(self):
        from netconsole.backend.v2_product_runtime_mesh import _MAX_RETAINED
        if len(self._prepared)>=_MAX_RETAINED:
            stale=next((key for key in self._prepared if key not in self._unresolved_preparations),None)
            if stale is None:raise RuntimeError("switch port retained-owner budget occupied")
            del self._prepared[stale]

    def control_tasks(self,scheduler):
        # Expose all actual current live owners and the latest terminal task.
        # History belongs to the separate bounded persistent Tasks query.
        with self._lock:
            latest=next(reversed(self._prepared.values()),None)
            if latest is None:return []
            current=[item for key,item in self._prepared.items() if key in self._unresolved_preparations]
        if latest not in current:current.append(latest)
        result=[]
        for item in current:
            try:
                row=self._control_status(item,scheduler)
                selected=item.owner._runtime_binding.host_slot
                row.update(target={"address":selected.approved_address,"role":selected.request.role})
                result.append(row)
            except (OSError,RuntimeError,ValueError,DatabaseError):continue
        return result

    def _make_owner(self, device_id, address_id):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
        runtime = self._admission
        p = runtime.pins
        preview = runtime.preview_target(device_id, address_id)
        if preview.kind != "switch":
            raise PermissionError("runtime switch port selection is not a switch")
        allocated = runtime.allocate_target(device_id, address_id, self.operation)
        with runtime.hold_site() as (site, root, held), runtime.hold_local_source(site) as identity:
            target = resolve_runtime_target(site, device_id, address_id, source_id=identity.source_id, generation_id=identity.generation_id)
            if target != allocated or target.kind != preview.kind or (target.address, target.role) != (preview.address, preview.role):
                raise PermissionError("runtime switch port selected target changed during allocation")
            qualify_runtime_switch_port(site)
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
                    root, site, held, operation_directory="switch_port_inventory", session_id=admitted.session_id,
                )
                capture = IntegerSwitchPortCapture(site.site_id,target.source_id,target.generation_id,
                    target.device_id,target.address_id,target.address)
                slot = ApprovedSwitchPortSlot(p.reservation,capture,admitted.session_id,p.dynamic_file_id,
                    directory,raw,receipt,p.static_file_id)
                host_slot = ApprovedSwitchLldpSlot(p.reservation,request,target.address,admitted.session_id,
                    p.dynamic_file_id,directory,raw,receipt,static_file_id=p.static_file_id)
                binding = RuntimeSwitchPortBinding(slot,host_slot,runtime.launch_id,admitted)
            except BaseException as exc:
                finish_collection_task(site, admitted, outcome="FAILED", error_code=type(exc).__name__)
                raise
        try:
            return RuntimeSwitchPortOwner(runtime, binding, budget=self._budget, sample=self._sample)
        except BaseException as exc:
            with runtime.hold_site() as (site, _, __):
                finish_collection_task(site, admitted, outcome="FAILED", error_code=type(exc).__name__)
            raise

    def read_current(self, *, device_id, address_id):
        with self._lock:
            latest = self._latest(device_id, address_id)
        if latest and latest.unattended_state in {"BUSY", "DRAIN_UNCONFIRMED"}:
            raise RuntimeError("runtime switch port Current waits for confirmed drain")
        with self._admission.hold_site() as (site, _, __):
            if preview_runtime_target(site, device_id, address_id).kind != "switch":
                raise PermissionError("runtime switch port read is not a registered switch")
            return read_switch_port_current(site, device_id=device_id, address_id=address_id)
