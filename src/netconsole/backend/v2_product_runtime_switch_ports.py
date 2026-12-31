"""Ordinary switch port inventory requests reuse the existing native Raw-first owner."""
from contextlib import closing, contextmanager, ExitStack
from hashlib import sha256
import json
from dataclasses import dataclass, replace
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_switch_lldp import ApprovedSwitchLldpSlot
from netconsole.application.rail_transit.v2_persistent_switch_port_capture import (
    ApprovedSwitchPortSlot, SwitchPortRawWitness, _read_switch_port_pair, _receipt, verify_switch_port_readback,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_switch_ports import IntegerSwitchPortCapture, confirmed_switch_port_vendor
from netconsole.application.rail_transit.v2_integer_trackside_switch import IntegerTracksideSwitchRequest, _read_current_switch_address
from netconsole.backend.v2_product_switch_ports_approval import ProductSwitchPortOwner
from netconsole.backend.v2_product_fit_ap_credentials import PendingSwitchPortCredential
from netconsole.backend.v2_product_finite_collection_readback import (
    ExactFiniteCollectionReadback, pin_collection_indexes, read_exact_finite_collection,
)
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.backend.v2_product_runtime_ssh_drain import (
    RuntimeFiniteSshDrainOwner, RuntimeFiniteSshDrainCoordinator, RuntimeSwitchPreparations, RuntimeSwitchTargetChanged,
    require_prepared_switch_vendor,
)
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_ground_switch_dispatch_origins import bind_ground_switch_raw
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, CollectionHistoryItem, CollectionTaskStatus, finish_collection_task,
    read_collection_task,
    read_collection_history, read_collection_history_task, read_collection_raw_evidence,
    validate_collection_history_tasks_binding, _read_completed_raw_binding, _require_raw_tasks_history_binding,
)
from netconsole.repositories.v2_persistent_management_address import management_address_role_at
from netconsole.repositories.v2_persistent_switch_ports import (
    _qualify, _CURRENT_COLUMNS, _FACT_COLUMNS, _SWITCH_PORT_CURRENT_DDL, _SWITCH_PORT_FACTS_DDL, read_switch_port_current, read_switch_port_facts, _port_transaction_guard,
)
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target, preview_runtime_target
from netconsole.repositories.v2_switch_collection_admission import require_switch_device_available
from netconsole.repositories.v2_switch_runtime_origins import admit_runtime_switch_task, bind_runtime_switch_raw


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


@dataclass(frozen=True, slots=True)
class _PendingSwitchPortIndex:
    admission: CollectionAdmission
    index_ids: tuple[str, str]
    witness: SwitchPortRawWitness
    error_code: str | None


@dataclass(frozen=True, slots=True)
class _PendingSwitchPortNoRawIndex:
    admission: CollectionAdmission
    index_ids: tuple[str, str]
    outcome: str
    error_code: str
    observed_at_ns: int


class RuntimeSwitchPortOwner(RuntimeFiniteSshDrainOwner, ProductSwitchPortOwner):
    def __init__(self, runtime, binding, *, budget, sample):
        self._runtime_admission, self._runtime_binding = runtime, binding
        self._cancelled_unstarted = False
        self._pending_closed_index: _PendingSwitchPortIndex | None = None
        self._pending_no_raw_index: _PendingSwitchPortNoRawIndex | None = None
        self._initialize_runtime_drain()
        self._receipt = runtime._receipt
        super().__init__(runtime._selection, self._receipt, runtime.launch_id,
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
        if (selection, receipt, launch_id) != (runtime._selection, self._receipt, runtime.launch_id):
            raise PermissionError("runtime switch port launch changed")
        request = self._runtime_binding.host_slot.request
        with runtime.hold_identity(), hold_profile(runtime) as (_, __, identity, file_id):
            if (identity is None or identity.state != "COMMITTED" or file_id != runtime._local_profile_id
                    or (identity.source_id, identity.generation_id) != (request.source_id, request.generation_id)):
                raise PermissionError("runtime switch port local source profile changed")
            if receipt != runtime._receipt:
                raise RuntimeSwitchTargetChanged("runtime switch port prepared Catalog approval changed")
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
                raise RuntimeSwitchTargetChanged("runtime switch port selected target changed")
        require_prepared_switch_vendor(site, request.device_id, grant.slot.target.vendor)
        current = read_collection_task(site, grant.admission.task_id)
        if current is None or (current.session_id, current.operation, current.state) != (
            grant.admission.session_id, "SWITCH_PORT_INVENTORY", "ADMITTED",
        ):
            raise PermissionError("runtime switch port exact prepared task changed")
        return grant.admission

    def _revalidate_analysis(self):
        request = self._runtime_binding.host_slot.request
        current = self._runtime_admission.resolve_target(request.device_id, request.address_id, "SWITCH_PORT_INVENTORY")
        with self._runtime_admission.hold_site() as (site, _, __):
            if confirmed_switch_port_vendor(site, request.device_id) != self._runtime_binding.slot.target.vendor:
                raise PermissionError("runtime switch port confirmed vendor changed before projection")
        if (current.kind,current.source_id,current.generation_id,current.local_device_id,current.role,current.address) != (
            "switch",request.source_id,request.generation_id,request.local_device_id,request.role,self._runtime_binding.host_slot.approved_address,
        ):
            raise PermissionError("runtime switch port target changed before projection")

    def _claim(self, grant, evidence):
        if grant != self._runtime_binding or evidence is not None:
            raise PermissionError("runtime switch port durable dispatch changed")

    def _record_raw(self, grant, admission, index_ids, outcome, witness, *, error_code=None):
        try:
            return super()._record_raw(grant, admission, index_ids, outcome, witness, error_code=error_code)
        except (OSError, RuntimeError, ValueError, DatabaseError):
            if outcome == "RAW_ONLY":
                # This path already exited the native SSH session. A close failure
                # records DRAIN_UNCONFIRMED and keeps its separate exit probe.
                self._pending_closed_index = _PendingSwitchPortIndex(admission, index_ids, witness, error_code)
            raise

    def _record_close_failure(self, grant, admission, index_ids, witness, *, observed_at_ns):
        try:
            super()._record_close_failure(grant, admission, index_ids, witness, observed_at_ns=observed_at_ns)
        except (OSError, RuntimeError, ValueError, DatabaseError):
            probe = self._exit_probe
            if probe is not None:
                # The drain calls this after checking the original parked device lease.
                def confirm_exit_and_index():
                    return probe() and self._recover_close_index(grant, admission, index_ids, witness, observed_at_ns)

                self._exit_probe = confirm_exit_and_index
            raise

    def _record_closed_no_raw(self, grant, admission, index_ids, outcome, *, error_code, observed_at_ns):
        try:
            super()._record_closed_no_raw(
                grant, admission, index_ids, outcome, error_code=error_code, observed_at_ns=observed_at_ns,
            )
        except (OSError, RuntimeError, ValueError, DatabaseError):
            # The capture's SSH context has exited or failed before opening.
            self._pending_no_raw_index = _PendingSwitchPortNoRawIndex(
                admission, index_ids, outcome, error_code, observed_at_ns,
            )
            raise

    def _recover_closed_no_raw(self, pending: _PendingSwitchPortNoRawIndex) -> bool:
        runtime = self._runtime_admission
        with (
            self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
            runtime.hold_site() as (site, root, held),
            runtime.hold_local_source(site),
            site.transaction_guard(),
        ):
            item = grant.admission
            if (pending.admission, pending.index_ids) != (item, self._expected_index_ids()):
                return False
            pin_collection_indexes(root, site, held, forbidden_ids=grant.data_ids, expected=pending.index_ids)
            if _read_switch_port_pair(root, site, grant.slot, held) != (b"", b""):
                return False

            expected = CollectionHistoryItem(
                item.task_id, item.session_id, item.site_id, item.operation, item.source_id,
                item.generation_id, item.device_id, item.address_id, item.role, pending.observed_at_ns,
                pending.outcome, None, None, None, None, None,
            )
            history = read_collection_history_task(site, item.task_id)
            if history is None:
                running = CollectionTaskStatus(item.task_id, item.session_id, item.operation, "RUNNING", None, None, None)
                if read_collection_task(site, item.task_id) != running:
                    return False
                finish_collection_task(
                    site, item, outcome=expected.outcome, error_code=pending.error_code,
                    observed_at_ns=expected.observed_at_ns,
                )
                history = read_collection_history_task(site, item.task_id)
            return history == expected and _require_raw_tasks_history_binding(site, history) == pending.error_code

    def _recover_close_index(self, original_grant, admission, index_ids, witness, observed_at_ns):
        runtime = self._runtime_admission
        with (
            self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
            runtime.hold_site() as (site, root, held),
            runtime.hold_local_source(site),
            site.transaction_guard(),
        ):
            item, slot = grant.admission, grant.slot
            if grant != original_grant or (admission, index_ids) != (item, self._expected_index_ids()):
                return False
            payload, receipt = _read_switch_port_pair(root, site, slot, held)
            if witness is None:
                if payload or receipt:
                    return False
                raw_binding = (None, None, None, None)
            else:
                if not payload or witness.observed_at_ns != observed_at_ns or (
                    sha256(receipt).hexdigest() != witness.receipt_sha256
                    or receipt != _receipt(slot.target, item.session_id, payload, observed_at_ns)
                ):
                    return False
                raw_binding = (witness.receipt_sha256, slot.raw_file_id, slot.receipt_file_id,
                               f"switch_port_inventory/session-{item.session_id}/1.raw")
            expected = CollectionHistoryItem(
                item.task_id, item.session_id, item.site_id, item.operation, item.source_id,
                item.generation_id, item.device_id, item.address_id, item.role, observed_at_ns,
                "DRAIN_UNCONFIRMED", None, *raw_binding,
            )
            history = read_collection_history_task(site, item.task_id)
            if history is None:
                task = read_collection_task(site, item.task_id)
                if task is None or (task.state, task.session_id, task.operation, task.fact_count) != (
                    "RUNNING", item.session_id, item.operation, None,
                ):
                    return False
                finish_collection_task(
                    site, item, outcome=expected.outcome, error_code="HOST_CLOSE_UNCONFIRMED",
                    raw_receipt_sha256=expected.raw_receipt_sha256, raw_file_id=expected.raw_file_id,
                    receipt_file_id=expected.receipt_file_id, raw_locator=expected.raw_locator,
                    observed_at_ns=expected.observed_at_ns,
                )
                history = read_collection_history_task(site, item.task_id)
            if history not in (expected, replace(expected, outcome="FAILED")):
                return False
            validate_collection_history_tasks_binding(site, (history,))
        if witness is not None:
            self._collection_result(grant, item, index_ids, expected.outcome, witness.receipt_sha256, None)
        return True

    def _recover_closed_terminal(self):
        if self._pending_no_raw_index is not None:
            return self._recover_closed_no_raw(self._pending_no_raw_index)
        pending = self._pending_closed_index
        if pending is None:
            return False
        runtime = self._runtime_admission
        with (
            self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
            runtime.hold_site() as (site, root, held),
            site.transaction_guard(),
        ):
            item, slot, witness = grant.admission, grant.slot, pending.witness
            if (pending.admission, pending.index_ids) != (item, self._expected_index_ids()):
                return False
            payload, receipt = _read_switch_port_pair(root, site, slot, held)
            if sha256(receipt).hexdigest() != witness.receipt_sha256 or receipt != _receipt(
                slot.target, item.session_id, payload, witness.observed_at_ns,
            ):
                return False
            proof = ExactFiniteCollectionReadback(
                item, pending.index_ids, "RAW_ONLY", None, witness.receipt_sha256,
                slot.raw_directory_id, slot.raw_file_id, slot.receipt_file_id,
                f"switch_port_inventory/session-{item.session_id}/1.raw",
            )
            task = read_collection_task(site, item.task_id)
            if task is None or (task.session_id, task.operation) != (item.session_id, item.operation):
                return False
            if task.state == "RUNNING":
                if task.fact_count is not None or read_collection_history_task(site, item.task_id) is not None:
                    return False
                finish_collection_task(
                    site, item, outcome="RAW_ONLY", error_code=pending.error_code,
                    raw_receipt_sha256=proof.receipt_sha256, raw_file_id=proof.raw_file_id,
                    receipt_file_id=proof.receipt_file_id, raw_locator=proof.raw_locator,
                    observed_at_ns=witness.observed_at_ns,
                )
            verified = read_exact_finite_collection(root, site, held, proof=proof, forbidden_ids=grant.data_ids)
            if verified.item.observed_at_ns != witness.observed_at_ns:
                return False
            validate_collection_history_tasks_binding(site, (verified.item,))
        self._readback = proof
        return True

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


def _verified_native_port_current(site, root, current, *, device_id, address_id, role, address, source, generation, native_required=True):
    """Prove one terminal native observation by the existing exact History index.

    Dynamic and Facts can already be committed when the later Tasks/History
    transaction fails. An ordinary cold reader must not report that projection
    as a successful collection. This is read-only; no evidence is erased.
    """
    stamp=int(current["observed_at_ns"])
    # Exact target+timestamp seek. No history/facts full-table scan.
    bound=stamp+1 if stamp<9223372036854775807 else None
    items=read_collection_history(site,operation="SWITCH_PORT_INVENTORY",device_id=device_id,
        address_id=address_id,after_observed_at_ns=stamp,before_observed_at_ns=bound,limit=2)
    # A lost or newly registered private Profile does not change the origin
    # of an indexed observation. Exact target, source, generation and timestamp
    # require the terminal proof even if its locator is missing or damaged.
    # Peer/import observations without that index keep their reader contract.
    # Only an unindexed legacy peer observation may use this compatibility
    # path. An existing target/time History row with a different provenance
    # is conflicting evidence and must pass the exact checks below.
    if not native_required and not items:
        return
    if len(items)!=1:
        raise ValueError("switch port Current terminal History is not unique")
    item=items[0]
    # A role swap preserves the endpoint ID and the original capture proof.
    with closing(site._open("static")) as static:
        captured_role=management_address_role_at(static,address_id,role,stamp)
    if (item.observed_at_ns,item.source_id,item.generation_id,item.role,item.outcome,item.fact_count)!=(
        stamp,source,generation,captured_role,"OBSERVED",len(current["items"])):
        raise ValueError("switch port Current terminal History is unconfirmed")
    if (item.raw_locator or "").startswith("machine-transfer/"):
        from netconsole.application.rail_transit.v2_machine_transfer import verify_imported_resource_history
        with ExitStack() as held:
            try:
                payload,_,facts,_,_,_=verify_imported_resource_history(site,root,held,item)
            except (KeyError,TypeError) as exc:
                raise ValueError("switch port Current imported evidence is malformed") from exc
            if sha256(payload).hexdigest()!=current["evidence"] or facts!=current["items"]:
                raise ValueError("switch port Current differs from imported immutable Facts")
        return
    locator=f"switch_port_inventory/session-{item.session_id}/1.raw"
    if item.raw_locator!=locator or not item.raw_receipt_sha256:
        raise ValueError("switch port Current native locator differs")
    # The shared exact binding verifies all committed Tasks admission and
    # History columns including receipt identities and COMPLETED state.
    exact=_read_completed_raw_binding(site,operation=item.operation,locator=locator,source_id=source,
        generation_id=generation,device_id=device_id,address_id=address_id,role=captured_role,
        fact_count=item.fact_count,receipt_sha256=item.raw_receipt_sha256)
    if exact!=item:
        raise ValueError("switch port Current terminal binding changed")
    with ExitStack() as held:
        folder=site.directory/"raw"/"switch_port_inventory"/f"session-{item.session_id}"
        _pin_raw_object(root,folder.parent,held,directory=True)
        _pin_raw_object(root,folder,held,directory=True)
        raw,raw_id=_pin_raw_object(root,folder/"1.raw",held)
        receipt,receipt_id=_pin_raw_object(root,folder/"1.receipt",held)
        if (raw_id,receipt_id)!=(item.raw_file_id,item.receipt_file_id):
            raise ValueError("switch port Current native Raw identities differ")
        indexed,payload,body=read_collection_raw_evidence(site,item.task_id)
        if (indexed!=item or sha256(payload).hexdigest()!=current["evidence"]
                or root.api.read_snapshot(raw,root.api.snapshot_length(raw,4*1024*1024))!=payload
                or root.api.read_snapshot(receipt,root.api.snapshot_length(receipt,4096))!=body):
            raise ValueError("switch port Current native Raw proof differs")
        # Vendor belongs to the actual captured Raw, not later archive edits.
        decoded=json.loads(payload)
        scope=decoded.get("scope") if type(decoded) is dict else None
        if type(scope) is not dict:
            raise ValueError("switch port Current Raw scope invalid")
        target=IntegerSwitchPortCapture(site.site_id,source,generation,device_id,address_id,address,
            vendor=scope.get("vendor","H3C"))
        if body!=_receipt(target,item.session_id,payload,stamp):
            raise ValueError("switch port Current exact receipt differs")
        verify_switch_port_readback(site,target,item.task_id,item.session_id,stamp,payload,item.fact_count)
        if read_switch_port_facts(site,task_id=item.task_id)["items"]!=current["items"]:
            raise ValueError("switch port Current differs from immutable Facts")


class ProductRuntimeSwitchPortCoordinator(RuntimeSwitchPreparations, RuntimeFiniteSshDrainCoordinator, ProductRuntimeFiniteCoordinator):
    operations = frozenset({"SWITCH_PORT_INVENTORY"})

    def _control_status(self, item, scheduler):
        status = super()._control_status(item, scheduler)
        admission = item.owner._drain_admission()
        if scheduler.owns_parked_device(f"{admission.site_id}:{admission.device_id}", item.owner):
            status["individual_cancel_available"] = True
        return status

    def control_tasks(self,scheduler):
        # Expose all actual current live owners and the latest terminal task.
        # History belongs to the separate bounded persistent Tasks query.
        result=[]
        for item in self._current_switch_items():
            try:
                row=self._control_status(item,scheduler)
                selected=item.owner._runtime_binding.host_slot
                row.update(target={"address":selected.approved_address,"role":selected.request.role})
                result.append(row)
            except (OSError,RuntimeError,ValueError,DatabaseError):continue
        return result

    def _make_owner(self, device_id, address_id, *, parent_child=None, admit_ground=None, expected_target=None):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
        runtime = self._admission
        p = runtime.pins
        preview = runtime.preview_target(device_id, address_id)
        if preview.kind != "switch":
            raise PermissionError("runtime switch port selection is not a switch")
        with runtime.hold_site() as (site, _, __):
            vendor = confirmed_switch_port_vendor(site, device_id)
        allocated = runtime.allocate_target(device_id, address_id, self.operation, expected_target=expected_target)
        with runtime.hold_site() as (site, root, held), site.transaction_guard(), runtime.hold_local_source(site) as identity:
            target = resolve_runtime_target(site, device_id, address_id, source_id=identity.source_id, generation_id=identity.generation_id)
            if target != allocated or target.kind != preview.kind or (target.address, target.role) != (preview.address, preview.role):
                raise PermissionError("runtime switch port selected target changed during allocation")
            if confirmed_switch_port_vendor(site, device_id) != vendor:
                raise PermissionError("runtime switch port confirmed vendor changed during allocation")
            require_switch_device_available(
                site, source_id=target.source_id, generation_id=target.generation_id, device_id=device_id,
                parent_child_scope=(parent_child[0], self.operation, address_id) if parent_child is not None else None,
            )
            qualify_runtime_switch_port(site)
            request = IntegerTracksideSwitchRequest(
                site.site_id, target.source_id, target.generation_id, target.local_device_id,
                target.device_id, target.address_id, target.role,
            )
            standalone = None
            if admit_ground is not None:
                if parent_child is not None:
                    raise ValueError("Ground switch dispatch requires its exact cycle owner")
                admitted = admit_ground(site, target)
            elif parent_child is None:
                standalone = admit_runtime_switch_task(
                    site, operation=self.operation, target=target, launch_id=runtime.launch_id, vendor=vendor,
                )
                admitted = standalone.admission
            else:
                _, child_ref, admit, expected_role, expected_address = parent_child
                parent_admission = admit(target.source_id, target.generation_id)
                admitted = getattr(parent_admission, "admission", None)
                if (getattr(parent_admission, "child_ref", None) != child_ref
                        or not isinstance(admitted, CollectionAdmission)
                        or (admitted.site_id, admitted.operation, admitted.source_id, admitted.generation_id,
                            admitted.device_id, admitted.address_id, admitted.role)
                        != (site.site_id, self.operation, target.source_id, target.generation_id,
                            target.device_id, target.address_id, target.role)
                        or (target.role, target.address) != (expected_role, expected_address)):
                    raise PermissionError("runtime switch port parent admission differs from frozen child target")
            try:
                directory, raw, receipt = provision_finite_raw(
                    root, site, held, operation_directory="switch_port_inventory", session_id=admitted.session_id,
                )
                if standalone is not None:
                    bind_runtime_switch_raw(site, standalone, raw_file_id=raw, receipt_file_id=receipt)
                elif admit_ground is not None:
                    bind_ground_switch_raw(
                        site, admitted, launch_id=runtime.launch_id, target=target, vendor=vendor,
                        raw_file_id=raw, receipt_file_id=receipt,
                    )
                capture = IntegerSwitchPortCapture(site.site_id,target.source_id,target.generation_id,
                    target.device_id,target.address_id,target.address,vendor)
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

    def prepare_parent_child_target(self, *, parent_task_id, child_ref, scope, identity, request_id, admit):
        from netconsole.core.v2_integer_identity import require_id
        from netconsole.storage.v2_catalog_operator_receipt import _hex
        require_id(parent_task_id)
        device_id, address_id = require_id(identity.target_id), require_id(identity.address_id)
        if (identity.child_kind != "SWITCH_PORT_INVENTORY" or identity.scope_target_id != device_id
                or identity.address_role not in {"PRIMARY", "BACKUP"}
                or scope.site_id != str(self._admission.enrollment.site_id)
                or scope.address_role != identity.address_role
                or not _hex(child_ref, 64) or not _hex(request_id, 32) or not callable(admit)):
            raise PermissionError("exact frozen switch-port parent child identity required")
        targets = [target for target in scope.targets if target.device_id == str(device_id) and target.kind == "switch"]
        addresses = [address for target in targets for address in target.addresses
                     if address.address_id == str(address_id) and address.role == identity.address_role]
        if len(targets) != 1 or len(addresses) != 1:
            raise PermissionError("switch port target is absent or ambiguous in frozen Static scope")
        target = targets[0]
        if getattr(target, "ready", False) is not True:
            raise PermissionError("switch port target is not ready in frozen Static scope")
        return self._prepare_bound_switch(
            device_id, address_id, request_id,
            parent_child=(parent_task_id, child_ref, admit, addresses[0].role, addresses[0].address),
        )

    def read_current(self, *, device_id, address_id):
        with self._lock:
            latest = self._latest(device_id, address_id)
        if latest and latest.unattended_state in {"BUSY", "DRAIN_UNCONFIRMED"}:
            raise RuntimeError("runtime switch port Current waits for confirmed drain")
        from netconsole.backend.v2_product_local_source import hold_profile
        from netconsole.repositories.v2_persistent_collector_source import read_local_source_identity
        runtime=self._admission
        with runtime.hold_site() as (site, root, _), site.transaction_guard():
            target=preview_runtime_target(site,device_id,address_id)
            if target.kind!="switch":
                raise PermissionError("runtime switch port read is not a registered switch")
            current=read_switch_port_current(site,device_id=device_id,address_id=address_id)
            if current["status"]=="absent":
                return current
            with closing(site._open("dynamic")) as db:
                provenance=db.execute("SELECT source_id,generation_id,observed_at_ns,evidence FROM switch_port_current "
                    "WHERE device_id=? AND address_id=?",(device_id,address_id)).fetchone()
            if provenance is None or (str(provenance[2]),provenance[3])!=(current["observed_at_ns"],current["evidence"]):
                raise ValueError("switch port Current changed during read")
            with hold_profile(runtime) as (_,__,local,file_id):
                if local is None:
                    if runtime._local_profile_id is not None:
                        raise ValueError("switch port local source profile disappeared")
                elif (file_id!=runtime._local_profile_id or local.state!="COMMITTED"
                        or not read_local_source_identity(site,local.source_id,local.generation_id,local.name)):
                    raise ValueError("switch port local source profile differs")
                elif provenance[0]==local.source_id:
                    if provenance[1]!=local.generation_id:
                        raise ValueError("switch port Current local generation differs")
                _verified_native_port_current(site,root,current,device_id=device_id,address_id=address_id,
                    role=target.role,address=target.address,source=provenance[0],generation=provenance[1],
                    native_required=local is not None and provenance[0]==local.source_id)
            return current
