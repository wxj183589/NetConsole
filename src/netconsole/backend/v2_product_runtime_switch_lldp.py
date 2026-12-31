"""Ordinary switch LLDP requests reuse the existing native Raw-first owner."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
from dataclasses import dataclass, replace
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_switch_lldp import (
    ApprovedSwitchLldpSlot, _pin_switch_lldp_folder, _read_verified_switch_lldp_pair,
    _switch_lldp_receipt, _verified_switch_lldp_raw, _RAW_LIMIT, _RECEIPT_LIMIT,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_integer_trackside_switch import IntegerTracksideSwitchRequest, _read_current_switch_address
from netconsole.backend.v2_product_switch_lldp_approval import ProductSwitchLldpOwner
from netconsole.backend.v2_product_finite_collection_readback import (
    ExactFiniteCollectionReadback, pin_collection_indexes, read_exact_finite_collection,
)
from netconsole.backend.v2_product_runtime_ssh_drain import (
    RuntimeFiniteSshDrainOwner, RuntimeFiniteSshDrainCoordinator, RuntimeSwitchPreparations, RuntimeSwitchTargetChanged,
    require_prepared_switch_vendor,
)
from netconsole.backend.v2_product_fit_ap_credentials import PendingSwitchLldpCredential
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_ground_switch_dispatch_origins import bind_ground_switch_raw
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, CollectionHistoryItem, CollectionTaskStatus,
    finish_collection_task, read_collection_task,
    read_collection_history, read_collection_history_task, _read_completed_raw_binding,
    _require_raw_tasks_history_binding, validate_collection_history_tasks_binding,
)
from netconsole.repositories.v2_persistent_management_address import management_address_role_at
from netconsole.repositories.v2_persistent_switch_lldp import _qualify, _READ, read_switch_lldp_current, _lldp_transaction_guard
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target, preview_runtime_target
from netconsole.repositories.v2_switch_collection_admission import require_switch_device_available
from netconsole.repositories.v2_switch_runtime_origins import admit_runtime_switch_task, bind_runtime_switch_raw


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


@dataclass(frozen=True, slots=True)
class _PendingLldpNoRawIndex:
    admission: CollectionAdmission
    index_ids: tuple[str, str]
    outcome: str
    error_code: str
    observed_at_ns: int


def _empty_raw_pair(root, site, slot, held):
    folder = _pin_switch_lldp_folder(root, site, slot, held)
    raw, raw_id = _pin_raw_object(root, folder / "1.raw", held)
    receipt, receipt_id = _pin_raw_object(root, folder / "1.receipt", held)
    return (raw_id, receipt_id) == (slot.raw_file_id, slot.receipt_file_id) and (
        root.api.snapshot_length(raw, 1) == root.api.snapshot_length(receipt, 1) == 0
    )


class RuntimeSwitchLldpOwner(RuntimeFiniteSshDrainOwner, ProductSwitchLldpOwner):
    def __init__(self, runtime, binding, *, budget, sample):
        self._runtime_admission, self._runtime_binding = runtime, binding
        self._cancelled_unstarted = False
        self._pending_no_raw_index: _PendingLldpNoRawIndex | None = None
        self._index_recovered_at: int | None = None
        self._initialize_runtime_drain()
        self._receipt = runtime._receipt
        super().__init__(runtime._selection, self._receipt, runtime.launch_id,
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
        if (selection, receipt, launch_id) != (runtime._selection, self._receipt, runtime.launch_id):
            raise PermissionError("runtime LLDP launch changed")
        request = self._runtime_binding.slot.request
        with runtime.hold_identity(), hold_profile(runtime) as (_, __, identity, file_id):
            if (identity is None or identity.state != "COMMITTED" or file_id != runtime._local_profile_id
                    or (identity.source_id, identity.generation_id) != (request.source_id, request.generation_id)):
                raise PermissionError("runtime LLDP local source profile changed")
            if receipt != runtime._receipt:
                raise RuntimeSwitchTargetChanged("runtime LLDP prepared Catalog approval changed")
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
                raise RuntimeSwitchTargetChanged("runtime LLDP selected target changed")
        require_prepared_switch_vendor(site, request.device_id, grant.slot.vendor)
        current = read_collection_task(site, grant.admission.task_id)
        if current is None or (current.session_id, current.operation, current.state) != (
            grant.admission.session_id, "SWITCH_LLDP", "ADMITTED",
        ):
            raise PermissionError("runtime LLDP exact prepared task changed")
        return grant.admission

    def _claim(self, grant, evidence):
        if grant != self._runtime_binding or evidence is not None:
            raise PermissionError("runtime LLDP durable dispatch changed")

    def _record_close_failure(self, grant, admission, witness, proof, *, observed_at_ns):
        try:
            super()._record_close_failure(grant, admission, witness, proof, observed_at_ns=observed_at_ns)
        except (OSError, RuntimeError, ValueError, DatabaseError):
            probe = self._exit_probe
            if probe is not None:
                # The shared drain calls this under its existing owner locks and
                # only while the original scheduler reservation is parked. An
                # interrupted setup close has no capture witness or Raw proof.
                def confirm_exit_and_index():
                    return probe() and self._recover_close_index(grant, admission, witness, proof, observed_at_ns)

                self._exit_probe = confirm_exit_and_index
            raise

    def _record_closed_no_raw(self, grant, admission, index_ids, outcome, *, error_code, observed_at_ns):
        try:
            super()._record_closed_no_raw(
                grant, admission, index_ids, outcome, error_code=error_code, observed_at_ns=observed_at_ns,
            )
        except (OSError, RuntimeError, ValueError, DatabaseError):
            self._pending_no_raw_index = _PendingLldpNoRawIndex(admission, index_ids, outcome, error_code, observed_at_ns)
            raise

    def _recover_closed_terminal(self):
        pending = self._pending_no_raw_index
        if pending is None:
            return False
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
            if not _empty_raw_pair(root, site, grant.slot, held):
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
                    site, item, outcome=pending.outcome, error_code=pending.error_code, observed_at_ns=pending.observed_at_ns,
                )
                history = read_collection_history_task(site, item.task_id)
            return history == expected and _require_raw_tasks_history_binding(site, history) == pending.error_code

    def _recover_close_index(self, original_grant, original_admission, witness, proof, observed_at_ns):
        runtime = self._runtime_admission
        with (
            self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
            runtime.hold_site() as (site, root, held),
            runtime.hold_local_source(site),
            site.transaction_guard(),
        ):
            item, slot = grant.admission, grant.slot
            if grant != original_grant or item != original_admission:
                return False
            if witness is None and proof is None:
                if not _empty_raw_pair(root, site, slot, held):
                    return False
                raw_binding = (None, None, None, None)
            elif witness is None or proof is None:
                return False
            else:
                if (proof.admission, proof.index_ids) != (item, self._expected_index_ids()) or witness != replace(
                    witness, reservation=slot.reservation, request=slot.request,
                    approved_address=slot.approved_address, session_id=slot.session_id,
                    static_file_id=slot.static_file_id, dynamic_file_id=slot.dynamic_file_id,
                    vendor=slot.vendor, raw_directory_id=slot.raw_directory_id,
                    raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
                ):
                    return False
                _, stamp = _read_verified_switch_lldp_pair(root, site, held, witness)
                if stamp != observed_at_ns:
                    return False
                raw_binding = (proof.receipt_sha256, proof.raw_file_id, proof.receipt_file_id, proof.raw_locator)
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
            return True

    @property
    def index_recovery_pending(self):
        return self._pending_index is not None

    @property
    def shutdown_drained(self):
        return super().shutdown_drained and not self.index_recovery_pending

    def recover_pending_index(self) -> bool | None:
        """Reconcile the original dispatch's terminal index after native SSH exit."""
        if not self._runtime_capture_lock.acquire(blocking=False):
            return False
        try:
            if not self._lock.acquire(blocking=False):
                return False
            try:
                pending, recovered_at = self._pending_index, self._index_recovered_at
                if pending is None and recovered_at is None:
                    return None
                if self._close_unconfirmed or self._parked_guard is not None:
                    return False
                runtime = self._runtime_admission
                with (
                    self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
                    runtime.hold_site() as (site, root, held),
                    runtime.hold_local_source(site),
                    site.transaction_guard(),
                ):
                    if pending is not None:
                        witness = pending.witness
                        slot = grant.slot
                        if ((pending.admission, pending.index_ids) != (grant.admission, self._expected_index_ids())
                                or witness != replace(
                                    witness, reservation=slot.reservation, request=slot.request,
                                    approved_address=slot.approved_address, session_id=slot.session_id,
                                    static_file_id=slot.static_file_id, dynamic_file_id=slot.dynamic_file_id,
                                    vendor=slot.vendor, raw_directory_id=slot.raw_directory_id,
                                    raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
                                )):
                            return False
                        _, recovered_at = _read_verified_switch_lldp_pair(root, site, held, witness)
                        item = pending.admission
                        proof = ExactFiniteCollectionReadback(
                            item, pending.index_ids, pending.outcome, None, witness.receipt_sha256,
                            witness.raw_directory_id, witness.raw_file_id, witness.receipt_file_id,
                            f"switch_lldp/session-{item.session_id}/1.raw",
                        )
                        status = read_collection_task(site, item.task_id)
                        if status is None or (status.session_id, status.operation) != (item.session_id, item.operation):
                            return False
                        if status.state == "RUNNING":
                            if (status.outcome, status.fact_count, status.completed_at_ns) != (None, None, None):
                                return False
                            if read_collection_history_task(site, item.task_id) is not None:
                                return False
                            finish_collection_task(
                                site, item, outcome=pending.outcome, error_code=pending.reason,
                                raw_receipt_sha256=proof.receipt_sha256, raw_file_id=proof.raw_file_id,
                                receipt_file_id=proof.receipt_file_id, raw_locator=proof.raw_locator,
                                observed_at_ns=recovered_at,
                            )
                    else:
                        proof = self._readback
                    if proof is None:
                        return False
                    verified = read_exact_finite_collection(root, site, held, proof=proof, forbidden_ids=grant.data_ids)
                    if verified.item.observed_at_ns != recovered_at:
                        return False
                    item = verified.item
                    exact = _read_completed_raw_binding(
                        site, operation=item.operation, locator=item.raw_locator, source_id=item.source_id,
                        generation_id=item.generation_id, device_id=item.device_id, address_id=item.address_id,
                        role=item.role, fact_count=None, receipt_sha256=proof.receipt_sha256,
                        allow_raw_only=proof.outcome == "RAW_ONLY", allow_cancelled=proof.outcome == "CANCELLED",
                    )
                    if exact != item:
                        return False
                self._readback, self._index_recovered_at = proof, recovered_at
                self._pending_index = None
                return True
            finally:
                self._lock.release()
        finally:
            self._runtime_capture_lock.release()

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


def _verify_native_lldp_current(site,root,held,row,target,*,native_required=True):
    """Exact terminal proof for the stored reported-neighbor snapshot.

    LLDP holds the current facts in Dynamic and immutable evidence in the
    existing collection History/Raw; it has no separate LLDP fact table.
    Reparse original pinned bytes rather than inventing one.
    """
    device,address,source,generation,stamp,digest,neighbors_json=row
    # A same-time History row requires exact proof even if its locator or
    # provenance differs from Current.
    rows=read_collection_history(site,operation="SWITCH_LLDP",device_id=device,address_id=address,
        after_observed_at_ns=stamp,before_observed_at_ns=stamp+1 if stamp<9223372036854775807 else None,limit=2)
    if not native_required and not rows:
        # A peer return may index terminal time later than the capture. Find
        # its receipt before allowing the unindexed legacy path. Use the
        # digest in SQL so intervening terminal rows cannot hide the proof.
        rows=read_collection_history(site,operation="SWITCH_LLDP",device_id=device,address_id=address,
            after_observed_at_ns=stamp,receipt_sha256=digest,limit=2)
        if not rows:
            return
    if len(rows)!=1:
        raise ValueError("LLDP Current terminal History not unique")
    item=rows[0]
    # A role swap preserves the endpoint ID and the original capture proof.
    with closing(site._open("static")) as static:
        captured_role=management_address_role_at(static,address,target.role,stamp)
    if (item.source_id,item.generation_id,item.role,item.outcome,item.raw_receipt_sha256)!=(
        source,generation,captured_role,"OBSERVED",digest) or type(item.fact_count) is not int or item.fact_count<0:
        raise ValueError("LLDP Current terminal History unconfirmed")
    if (item.raw_locator or "").startswith("machine-transfer/"):
        # Imported History records terminal time. The original receipt must
        # independently prove this Current observation time and neighbors.
        from netconsole.application.rail_transit.v2_machine_transfer import verify_imported_resource_history
        try:
            _,body,neighbors,_,_,observed_at=verify_imported_resource_history(site,root,held,item)
        except (KeyError,TypeError) as exc:
            raise ValueError("LLDP Current imported evidence is malformed") from exc
        if (observed_at!=stamp or sha256(body).hexdigest()!=digest
                or json.dumps(neighbors,sort_keys=True,separators=(",",":"),ensure_ascii=True)!=neighbors_json):
            raise ValueError("LLDP Current differs from imported original receipt observations")
        return
    locator=f"switch_lldp/session-{item.session_id}/1.raw"
    if item.observed_at_ns!=stamp or item.raw_locator!=locator:
        raise ValueError("LLDP Current native timestamp or Raw locator differs")
    exact=_read_completed_raw_binding(site,operation=item.operation,locator=locator,source_id=source,generation_id=generation,
        device_id=device,address_id=address,role=captured_role,fact_count=item.fact_count,receipt_sha256=digest)
    if exact!=item:
        raise ValueError("LLDP Current Tasks/History proof changed")
    folder=site.directory/"raw"/"switch_lldp"/f"session-{item.session_id}"
    _pin_raw_object(root,folder.parent,held,directory=True)
    _pin_raw_object(root,folder,held,directory=True)
    raw,raw_id=_pin_raw_object(root,folder/"1.raw",held)
    receipt,receipt_id=_pin_raw_object(root,folder/"1.receipt",held)
    if (raw_id,receipt_id)!=(item.raw_file_id,item.receipt_file_id):
        raise ValueError("LLDP Current native Raw identities differ")
    payload=root.api.read_snapshot(raw,root.api.snapshot_length(raw,_RAW_LIMIT))
    body=root.api.read_snapshot(receipt,root.api.snapshot_length(receipt,_RECEIPT_LIMIT))
    if sha256(body).hexdigest()!=digest:
        raise ValueError("LLDP Current native receipt digest differs")
    metadata=json.loads(body)
    vendor=metadata.get("vendor","H3C") if type(metadata) is dict else None
    # The original vendor is recorded by the receipt, not assumed from a
    # later edit to the device archive. Check the actual source-local ID too.
    selected=resolve_runtime_target(site,device,address,source_id=source,generation_id=generation)
    if (selected.kind,selected.role,selected.address)!=("switch",target.role,target.address):
        raise ValueError("LLDP Current native target changed")
    request=IntegerTracksideSwitchRequest(site.site_id,source,generation,selected.local_device_id,device,address,captured_role)
    if body!=_switch_lldp_receipt(request,target.address,item.session_id,payload,stamp,vendor=vendor):
        raise ValueError("LLDP Current native Raw/receipt scope differs")
    neighbors=_verified_switch_lldp_raw(payload,vendor)
    if len(neighbors)!=item.fact_count or json.dumps(neighbors,sort_keys=True,separators=(",",":"),ensure_ascii=True)!=neighbors_json:
        raise ValueError("LLDP Current differs from verified reported-neighbor Raw Facts")
    if not site.active():
        raise ValueError("LLDP Current lease ended")


class ProductRuntimeSwitchLldpCoordinator(RuntimeSwitchPreparations, RuntimeFiniteSshDrainCoordinator, ProductRuntimeFiniteCoordinator):
    operations = frozenset({"SWITCH_LLDP"})

    @property
    def shutdown_drained(self):
        with self._lock:
            if not self._stopping:
                return False
            pending = tuple(item.owner for item in self._prepared.values() if item.owner.index_recovery_pending)
        for owner in pending:
            try:
                owner.recover_pending_index()
            except (OSError, RuntimeError, ValueError, DatabaseError):
                # Keep this owner pending while checking the other prepared target.
                continue
        return super().shutdown_drained

    def _is_live(self, item):
        return super()._is_live(item) or item.owner.index_recovery_pending

    def recover_exact(self, device_id, address_id, dispatch_id):
        owner = self.exact_dispatch_owner(device_id, address_id, dispatch_id)
        confirmed = owner.recover_pending_index()
        return super().recover_exact(device_id, address_id, dispatch_id) if confirmed is None else confirmed

    def _control_status(self, item, scheduler):
        status = super()._control_status(item, scheduler)
        admission = item.owner._drain_admission()
        if scheduler.owns_parked_device(f"{admission.site_id}:{admission.device_id}", item.owner):
            status["individual_cancel_available"] = True
        return status

    def cancel_exact_task(self, scheduler, task_id, session_id):
        owner = self._task_owner(task_id, session_id).owner
        result = super().cancel_exact_task(scheduler, task_id, session_id)
        if owner.index_recovery_pending:
            return {**result, "drain": "DRAIN_PENDING"}
        return result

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

    def _make_owner(self, device_id, address_id, *, parent_child=None, admit_ground=None, expected_target=None):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
        runtime = self._admission
        p = runtime.pins
        preview = runtime.preview_target(device_id, address_id)
        if preview.kind != "switch":
            raise PermissionError("runtime LLDP selection is not a switch")
        from netconsole.application.rail_transit.v2_persistent_switch_ports import confirmed_switch_port_vendor
        with runtime.hold_site() as (site, _, __):
            vendor = confirmed_switch_port_vendor(site, device_id)
        allocated = runtime.allocate_target(device_id, address_id, self.operation, expected_target=expected_target)
        with runtime.hold_site() as (site, root, held), site.transaction_guard(), runtime.hold_local_source(site) as identity:
            target = resolve_runtime_target(site, device_id, address_id, source_id=identity.source_id, generation_id=identity.generation_id)
            if target != allocated or target.kind != preview.kind or (target.address, target.role) != (preview.address, preview.role):
                raise PermissionError("runtime LLDP selected target changed during allocation")
            if confirmed_switch_port_vendor(site, device_id) != vendor:
                raise PermissionError("runtime LLDP confirmed vendor changed during allocation")
            require_switch_device_available(
                site, source_id=target.source_id, generation_id=target.generation_id, device_id=device_id,
                parent_child_scope=(parent_child[0], self.operation, address_id) if parent_child is not None else None,
            )
            qualify_runtime_switch_lldp(site)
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
                    raise PermissionError("runtime LLDP parent admission differs from frozen child target")
            try:
                directory, raw, receipt = provision_finite_raw(
                    root, site, held, operation_directory="switch_lldp", session_id=admitted.session_id,
                )
                if standalone is not None:
                    bind_runtime_switch_raw(site, standalone, raw_file_id=raw, receipt_file_id=receipt)
                elif admit_ground is not None:
                    bind_ground_switch_raw(
                        site, admitted, launch_id=runtime.launch_id, target=target, vendor=vendor,
                        raw_file_id=raw, receipt_file_id=receipt,
                    )
                slot = ApprovedSwitchLldpSlot(
                    p.reservation, request, target.address, admitted.session_id, p.dynamic_file_id,
                    directory, raw, receipt, static_file_id=p.static_file_id, vendor=vendor,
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

    def prepare_parent_child_target(self, *, parent_task_id, child_ref, scope, identity, request_id, admit):
        from netconsole.core.v2_integer_identity import require_id
        from netconsole.storage.v2_catalog_operator_receipt import _hex
        require_id(parent_task_id)
        device_id, address_id = require_id(identity.target_id), require_id(identity.address_id)
        if (identity.child_kind != "SWITCH_LLDP" or identity.scope_target_id != device_id
                or identity.address_role not in {"PRIMARY", "BACKUP"}
                or scope.site_id != str(self._admission.enrollment.site_id)
                or scope.address_role != identity.address_role
                or not _hex(child_ref, 64) or not _hex(request_id, 32) or not callable(admit)):
            raise PermissionError("exact frozen LLDP parent child identity required")
        targets = [target for target in scope.targets if target.device_id == str(device_id) and target.kind == "switch"]
        addresses = [address for target in targets for address in target.addresses
                     if address.address_id == str(address_id) and address.role == identity.address_role]
        if len(targets) != 1 or len(addresses) != 1:
            raise PermissionError("LLDP target is absent or ambiguous in frozen Static scope")
        target = targets[0]
        if getattr(target, "ready", False) is not True:
            raise PermissionError("LLDP target is not ready in frozen Static scope")
        return self._prepare_bound_switch(
            device_id, address_id, request_id,
            parent_child=(parent_task_id, child_ref, admit, addresses[0].role, addresses[0].address),
        )

    def read_current(self, *, device_id, address_id, limit, cursor):
        with self._lock:
            latest = self._latest(device_id, address_id)
        if latest and (latest.unattended_state in {"BUSY", "DRAIN_UNCONFIRMED"} or latest.index_recovery_pending):
            raise RuntimeError("runtime LLDP Current waits for confirmed drain")
        from netconsole.backend.v2_product_local_source import hold_profile
        from netconsole.repositories.v2_persistent_collector_source import read_local_source_identity
        runtime=self._admission
        with runtime.hold_site() as (site,root,held),site.transaction_guard():
            target=preview_runtime_target(site,device_id,address_id)
            if target.kind!="switch":
                raise PermissionError("runtime LLDP read is not a registered switch")
            current=read_switch_lldp_current(site,device_id=device_id,address_id=address_id,limit=limit,cursor=cursor)
            if current["status"]=="absent":
                return current
            with closing(site._open("dynamic")) as db:
                _qualify(db,site.site_id)
                row=db.execute(_READ,(device_id,address_id)).fetchone()
            if row is None or str(row[4])!=current["observed_at_ns"]:
                raise ValueError("LLDP Current changed during verification")
            with hold_profile(runtime) as (_,__,local,file_id):
                if local is None:
                    if runtime._local_profile_id is not None:
                        raise ValueError("LLDP Current local source profile disappeared")
                elif (local.state!="COMMITTED" or file_id!=runtime._local_profile_id
                      or not read_local_source_identity(site,local.source_id,local.generation_id,local.name)):
                    raise ValueError("LLDP Current local source profile differs")
                elif row[2]==local.source_id:
                    if row[3]!=local.generation_id:
                        raise ValueError("LLDP Current local generation differs")
                try:
                    _verify_native_lldp_current(site,root,held,row,target,
                        native_required=local is not None and row[2]==local.source_id)
                except PermissionError as exc:
                    raise ValueError("LLDP Current terminal evidence unconfirmed") from exc
            return current
