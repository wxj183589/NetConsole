"""Ordinary AC/FIT-AP resource task using the existing finite native owner."""
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.application.rail_transit.v2_persistent_ac_resources import (
    ApprovedAcResourceSlot, _current_ac_history_item, _pin_ac_resource_folder, _read_current_address,
    _receipt, _RAW_LIMIT, _RECEIPT_LIMIT,
    read_current_ac_unauthenticated, verify_ac_resource_readback, verify_native_ac_current,
)
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import (
    IntegerAcResourceCapture, read_capture_fit_ap_identity_periods,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_ac_resources_approval import ProductAcResourceOwner
from netconsole.backend.v2_product_finite_collection_readback import read_exact_finite_collection
from netconsole.backend.v2_product_fit_ap_credentials import PendingAcResourceCredential
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator, _is_sqlite_contention
from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
from netconsole.backend.v2_product_runtime_ssh_drain import RuntimeFiniteSshDrainOwner, RuntimeFiniteSshDrainCoordinator
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, CollectionHistoryItem, CollectionTaskStatus, admit_collection_task,
    finish_collection_task, read_closed_collection_task, read_collection_history_task, read_collection_task,
    validate_collection_history_tasks_binding,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import (
    _qualify, _ac_transaction_guard, read_fit_ap_resource_current, _FIT_AP_RESOURCE_CURRENT_DDL, _FIT_AP_RESOURCE_FACTS_DDL,
)
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target


def _require_parent_child_admission_metadata(parent_admission, child_ref):
    if (getattr(parent_admission, "child_ref", None) != child_ref
            or type(getattr(parent_admission, "attempt_number", None)) is not int
            or parent_admission.attempt_number <= 0
            or type(getattr(parent_admission, "parent_revision", None)) is not int
            or parent_admission.parent_revision <= 0):
        raise PermissionError("AC resource parent child admission metadata differs")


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


@dataclass(frozen=True, slots=True)
class ParentChildEvidence:
    task_id: int
    session_id: int
    operation: str
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str
    outcome: str
    fact_count: int | None
    raw_receipt_sha256: str | None
    receipt_refs: tuple[dict[str, str], ...]


@dataclass(frozen=True, slots=True)
class ParentChildUnresolved:
    task_id: int
    session_id: int
    state: str
    reason: str


class RuntimeAcResourceOwner(RuntimeFiniteSshDrainOwner, ProductAcResourceOwner):
    """Actual source provenance and durable admission replace per-operation grant files."""

    def __init__(self, runtime, binding, *, budget, sample, ordinary_preparation, allow_stopped_failed_raw):
        self._runtime_admission, self._runtime_binding = runtime, binding
        self.ordinary_preparation = ordinary_preparation
        self._cancelled_unstarted = False
        self._initialize_runtime_drain()
        super().__init__(runtime._selection, runtime._receipt, runtime.launch_id,
                         credential_provider=PendingAcResourceCredential(runtime.launch_id,binding.slot),
                         budget=budget,sample=sample, allow_stopped_failed_raw=allow_stopped_failed_raw)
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

    def park_batch_reservation(self, scheduler, device_key):
        scheduler.park_device(device_key, self)
        if self._parked_guard is not None:
            self.bind_parked_scheduler(scheduler, device_key)

    def _record_close_failure(self, grant, admission, index_ids, witness, *, observed_at_ns):
        try:
            super()._record_close_failure(grant, admission, index_ids, witness, observed_at_ns=observed_at_ns)
        except DatabaseError as exc:
            probe = self._exit_probe
            if probe is not None and _is_sqlite_contention(exc):
                # The shared drain invokes this under the original parked device reservation.
                def confirm_exit_and_index():
                    return probe() and self._recover_close_index(grant, admission, index_ids, witness, observed_at_ns)

                self._exit_probe = confirm_exit_and_index
            raise

    def _recover_close_index(self, original_grant, admission, index_ids, witness, observed_at_ns):
        runtime = self._runtime_admission
        with (
            self._hold_grant(self._selection, self._receipt, self._grant.launch) as grant,
            runtime.hold_site() as (site, root, held),
            runtime.hold_local_source(site),
            site.transaction_guard(),
        ):
            if grant != original_grant or (admission, index_ids) != (grant.admission, self._expected_index_ids()):
                return False
            self._assert_target(resolve_runtime_target(site, admission.device_id, admission.address_id,
                source_id=admission.source_id, generation_id=admission.generation_id))
            slot = grant.slot
            folder = _pin_ac_resource_folder(root, site, slot, held)
            raw, raw_id = _pin_raw_object(root, folder / "1.raw", held)
            receipt, receipt_id = _pin_raw_object(root, folder / "1.receipt", held)
            if (raw_id, receipt_id) != (slot.raw_file_id, slot.receipt_file_id):
                return False
            if witness is None:
                if root.api.snapshot_length(raw, 1) or root.api.snapshot_length(receipt, 1):
                    return False
                raw_binding = (None, None, None, None)
            else:
                payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, _RAW_LIMIT))
                body = root.api.read_snapshot(receipt, root.api.snapshot_length(receipt, _RECEIPT_LIMIT))
                if not payload or sha256(body).hexdigest() != witness.receipt_sha256 or body != _receipt(
                    slot.capture, admission.session_id, payload, observed_at_ns,
                ):
                    return False
                raw_binding = (witness.receipt_sha256, raw_id, receipt_id,
                    f"ac_fit_ap_resources/session-{admission.session_id}/1.raw")

            with closing(site._open("history")) as db:
                _qualify(db, site.site_id, "history", "fit_ap_resource_facts", _FIT_AP_RESOURCE_FACTS_DDL)
                if db.execute("SELECT 1 FROM fit_ap_resource_facts WHERE task_id=? OR session_id=?",
                              (admission.task_id, admission.session_id)).fetchone() is not None:
                    return False
            expected = CollectionHistoryItem(
                admission.task_id, admission.session_id, admission.site_id, admission.operation,
                admission.source_id, admission.generation_id, admission.device_id, admission.address_id, admission.role,
                observed_at_ns, "DRAIN_UNCONFIRMED", None, *raw_binding,
            )
            history = read_collection_history_task(site, admission.task_id)
            if history is None:
                if read_collection_task(site, admission.task_id) != CollectionTaskStatus(
                    admission.task_id, admission.session_id, admission.operation, "RUNNING", None, None, None,
                ):
                    return False
                finish_collection_task(
                    site, admission, outcome=expected.outcome, error_code="HOST_CLOSE_UNCONFIRMED",
                    observed_at_ns=observed_at_ns, raw_receipt_sha256=expected.raw_receipt_sha256,
                    raw_file_id=expected.raw_file_id, receipt_file_id=expected.receipt_file_id,
                    raw_locator=expected.raw_locator,
                )
                history = read_collection_history_task(site, admission.task_id)
            if history not in (expected, replace(expected, outcome="FAILED")):
                return False
            validate_collection_history_tasks_binding(site, (history,))
        if witness is not None:
            self._collection_result(grant, admission, index_ids, expected.outcome, witness.receipt_sha256, None)
        return True

    def recover_dispatch(self) -> bool:
        return self.recover_dispatch_result() is not None

    def recover_dispatch_result(self) -> CollectionHistoryItem | None:
        """Recover an exact dispatch and return its verified terminal History."""
        if self._parked_guard is not None and not self.recover_drain():
            return None
        if not self._runtime_capture_lock.acquire(blocking=False):
            return None
        try:
            # Hold the same outer lock as run() through cancellation/readback.
            # This also covers a late collect that already passed route lookup.
            if self._parked_guard is not None:
                return None
            if not self._used and not self.cancel_unstarted_after_rejection():
                return None
            if self._close_unconfirmed:
                return None
            admission = self._drain_admission()
            with self._runtime_admission.hold_site() as (site, root, held):
                with site.transaction_guard():
                    task = read_closed_collection_task(site, admission.task_id)
                    history = read_collection_history_task(site, admission.task_id)
                if task is None or history is None or (
                    task.task_id, task.session_id, task.operation, history.site_id, history.source_id,
                    history.generation_id, history.device_id, history.address_id, history.role,
                ) != (
                    admission.task_id, admission.session_id, admission.operation, admission.site_id, admission.source_id,
                    admission.generation_id, admission.device_id, admission.address_id, admission.role,
                ):
                    return None
                if task.state not in {"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"}:
                    return None
                if task.raw_receipt_sha256 is None:
                    empty = self._readback is None and task.fact_count is None and all(value is None for value in (
                        history.raw_locator, history.raw_file_id, history.receipt_file_id,
                    ))
                    return history if empty else None
                proof = self._readback
                if proof is None or proof.admission != admission:
                    return None
                verified = read_exact_finite_collection(
                    root, site, held, proof=proof, forbidden_ids=self._drain_forbidden_ids(),
                )
                if (verified.task, verified.item) != (task, history):
                    return None
                if task.outcome == "OBSERVED":
                    verify_ac_resource_readback(site, history, verified.payload)
                return history
        finally:
            self._runtime_capture_lock.release()


def qualify_runtime_ac_resource(site):
    for domain,table,ddl in (
        ("dynamic","fit_ap_resource_current",_FIT_AP_RESOURCE_CURRENT_DDL),
        ("history","fit_ap_resource_facts",_FIT_AP_RESOURCE_FACTS_DDL),
    ):
        with _ac_transaction_guard(site), closing(site._open(domain)) as db:
            _qualify(db,site.site_id,domain,table,ddl)


class ProductRuntimeAcResourceCoordinator(RuntimeFiniteSshDrainCoordinator, ProductRuntimeFiniteCoordinator):
    operations=frozenset({"AC_FIT_AP_RESOURCES"})
    _TERMINAL_STATES = frozenset({"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"})

    batch = None

    def attach_batch(self, scheduler, lease_active):
        from netconsole.backend.v2_product_ac_resource_batch import ProductAcResourceBatch
        if self.batch is not None:
            raise RuntimeError("AC resource batch already attached")
        self.batch = ProductAcResourceBatch(self, scheduler, lease_active)

    def start_batch(self, request_id, targets, *, cycle_owner=None, resident=None):
        with self._lock:
            if self.batch is None or self._stopping:
                raise PermissionError("AC resource batch unavailable or stopping")
            self.batch.start(request_id, targets, cycle_owner=cycle_owner, resident=resident)

    def reserve_cycle(self, cycle_owner, targets):
        selected_devices = {int(target.ac_id) for target in targets}
        with self._lock:
            if self.batch is None or self._stopping:
                raise RuntimeError("AC resource cycle unavailable or stopping")
            site_id = self._admission.enrollment.site_id
            for item in self._prepared.values():
                owner = item.owner
                if item.device_id not in selected_devices and not owner.ordinary_preparation:
                    continue
                job = catalog_collection_job_id(self.operation, site_id, item.device_id)
                if (not self._has_terminal_task(owner) or self.batch.scheduler.owns_job(job, owner)
                        or self.batch.scheduler.owns_parked_device(f"{site_id}:{item.device_id}", owner)):
                    raise RuntimeError("AC resource cycle conflicts with an existing collection")
            self.batch.reserve_cycle(cycle_owner, targets)

    def prepare(self, device_id, address_id, request_id, *, radio=None):
        if radio is not None:
            raise PermissionError("AC resource owner does not accept a radio target")
        with self._lock:
            if self.batch is not None and (self.batch.busy or self.batch.cycle_reserved()):
                raise RuntimeError("AC resource batch owns finite dispatch")
            return super().prepare(device_id, address_id, request_id)

    def prepare_batch_target(self, device_id, address_id, request_id, expected_role, expected_address, *,
                             resident=None, ordinary_origin=None):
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
            owner = self._make_owner(
                device_id, address_id, batch_preparation=True, resident=resident, ordinary_origin=ordinary_origin,
                expected_batch_endpoint=(expected_role, expected_address),
            )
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
        key = catalog_collection_job_id(self.operation, self._admission.enrollment.site_id, item.device_id)
        recovered = True
        if not grouped:
            owner.request_shutdown()
            scheduler.cancel_owned(key, owner)
            if owner.ordinary_preparation and owner.unattended_state == "DRAIN_UNCONFIRMED":
                # Retry the original close/index proof, not collection. An
                # ordinary HTTP owner is not recovered by the batch stop path.
                recovered = self.recover_parked_owner(owner, scheduler, item.device_id) is not None
        after = self._control_status(item, scheduler)
        drained = recovered and owner.shutdown_drained and not after["individual_cancel_available"] and after["state"] in {
            "COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED",
        }
        return {**after, "drain": "DRAINED" if drained else "DRAIN_PENDING"}

    def _control_status(self, item, scheduler):
        owner = item.owner
        admission = owner._drain_admission()
        with self._admission.hold_site() as (site, _, __):
            task = read_collection_task(site, admission.task_id)
            history = read_collection_history_task(site, admission.task_id)
        if task is None or (task.session_id, task.operation) != (admission.session_id, admission.operation):
            raise PermissionError("exact persisted AC resource task unavailable")
        if history is not None and (history.session_id, history.operation) != (admission.session_id, admission.operation):
            raise PermissionError("exact AC resource History differs from Tasks owner")
        receipt_sha256 = None
        if history is not None and history.raw_receipt_sha256 is not None:
            try:
                proof = item.owner.read_collection_evidence(task.task_id)
                if proof.item == history:
                    receipt_sha256 = history.raw_receipt_sha256
            except (OSError, RuntimeError, ValueError, LookupError, DatabaseError):
                pass
        key = catalog_collection_job_id(self.operation, admission.site_id, item.device_id)
        active = scheduler.owns_job(key, owner) or scheduler.owns_parked_device(f"{admission.site_id}:{item.device_id}", owner)
        cancelable = active or task.state in {"ADMITTED", "DISPATCH_CLAIMED", "RUNNING", "DRAIN_UNCONFIRMED"}
        return {
            "task_id": encode_id(task.task_id), "session_id": encode_id(task.session_id),
            "operation": task.operation, "state": task.state, "outcome": task.outcome,
            "fact_count": task.fact_count,
            "raw_receipt_sha256": receipt_sha256,
            "individual_cancel_available": cancelable,
        }

    def read_batch_evidence(self, dispatch):
        with self._lock:
            owner = self._get(dispatch).owner
        return owner.read_collection_evidence(owner.last_task_id)

    def recover_parked_owner(self, owner, scheduler, device_id) -> CollectionHistoryItem | None:
        with self._lock:
            if not any(item.owner is owner and item.device_id == device_id for item in self._prepared.values()):
                return None
        try:
            key = f"{self._admission.enrollment.site_id}:{device_id}"
            result = owner.recover_dispatch_result()
            if result is None:
                return None
            # Native drain already releases its bound scheduler reservation.
            # An unstarted task may only have the batch's scheduler reservation.
            if scheduler.owns_parked_device(key, owner):
                scheduler.release_parked_device(key, owner)
            return None if scheduler.owns_parked_device(key, owner) else result
        except (OSError, RuntimeError, ValueError, DatabaseError):
            return None

    def recover_target(self, dispatch, device_id, address_id, scheduler):
        with self._lock:
            owner = self._get(dispatch, device_id, address_id).owner
        if self.batch is not None and self.batch.owns_parked_owner(owner):
            return False
        return self.recover_parked_owner(owner, scheduler, device_id) is not None

    def recover_exact(self, device_id, address_id, dispatch_id):
        owner = self.exact_dispatch_owner(device_id, address_id, dispatch_id)
        if not owner.ordinary_preparation:
            return False
        try:
            return owner.recover_dispatch()
        except (OSError, LookupError, RuntimeError, ValueError, DatabaseError):
            return False

    def request_shutdown(self):
        with self._lock:
            self._stopping = True
        if self.batch is not None:
            self.batch.close_readback_admission()
            self.batch.stop()
            self.batch.recover_drain()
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
        return (self._stopping and (self.batch is None or (self.batch.recover_drain() and self.batch.readback_idle))
                and super().shutdown_drained)

    def _make_owner(self, device_id, address_id, *, radio=None, parent_child=None, batch_preparation=False,
                    resident=None, ordinary_origin=None, expected_batch_endpoint=None):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
        if radio is not None:
            raise PermissionError("AC resource owner does not accept a radio target")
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
            if resident is not None:
                from netconsole.repositories.v2_ac_resource_resident_origins import admit_resident_ac_resource

                activation, batch_id = resident
                admitted = admit_resident_ac_resource(site, capture=capture, launch_id=runtime.launch_id,
                                                      activation=activation, batch_id=batch_id)
            elif ordinary_origin is not None:
                from netconsole.repositories.v2_ac_resource_batch_origins import admit_ac_resource_batch_target

                if (target.role, target.address) != expected_batch_endpoint:
                    raise PermissionError("AC management address changed before ordinary batch admission")
                admitted = admit_ac_resource_batch_target(site, capture=capture, launch_id=runtime.launch_id,
                                                         origin=ordinary_origin)
            elif parent_child is None:
                admitted=admit_collection_task(site,operation=self.operation,session_id=None,source_id=target.source_id,
                    generation_id=target.generation_id,device_id=target.device_id,address_id=target.address_id,role=target.role)
            else:
                child_ref, admit, expected_role, expected_address = parent_child
                if (target.role, target.address) != (expected_role, expected_address):
                    raise PermissionError("AC resource target differs from frozen parent child")
                parent_admission=admit(target.source_id,target.generation_id)
                _require_parent_child_admission_metadata(parent_admission, child_ref)
                admitted=getattr(parent_admission,"admission",None)
                if type(admitted) is not CollectionAdmission or (
                    admitted.site_id,admitted.operation,admitted.source_id,admitted.generation_id,
                    admitted.device_id,admitted.address_id,admitted.role
                )!=(site.site_id,self.operation,target.source_id,target.generation_id,
                    target.device_id,target.address_id,target.role):
                    raise PermissionError("AC resource parent admission differs from exact runtime target")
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
            return RuntimeAcResourceOwner(
                runtime, binding, budget=self._budget, sample=self._sample,
                ordinary_preparation=parent_child is None and not batch_preparation,
                allow_stopped_failed_raw=batch_preparation or parent_child is not None,
            )
        except BaseException as exc:
            with runtime.hold_site() as (site,_,__):
                finish_collection_task(site,admitted,outcome="FAILED",error_code=type(exc).__name__)
            raise

    def prepare_parent_child_target(self, *, parent_task_id, child_ref, scope, identity, request_id, admit):
        """Prepare one exact parent-owned AC resource child without dispatching it."""
        from netconsole.backend.v2_product_runtime_mesh import _MAX_RETAINED, _Prepared
        from netconsole.storage.v2_catalog_operator_receipt import _hex
        from netconsole.application.rail_transit.v2_frozen_static_scope import FrozenStaticScopeSnapshot
        from netconsole.core.v2_integer_identity import require_id
        from netconsole.repositories.v2_parent_child_journal import ParentChildIdentity
        require_id(parent_task_id)
        if type(scope) is not FrozenStaticScopeSnapshot or type(identity) is not ParentChildIdentity:
            raise TypeError("frozen parent scope and exact child identity required")
        device_id, address_id = require_id(identity.target_id), require_id(identity.address_id)
        scope_target_id = require_id(identity.scope_target_id)
        if identity.child_kind != "AC_RESOURCES":
            raise PermissionError("parent child is not an exact AC resource identity")
        if scope.site_id != str(self._admission.enrollment.site_id) or scope.address_role != identity.address_role:
            raise PermissionError("AC resource parent scope differs")
        if not _hex(child_ref, 64) or not _hex(request_id, 32) or not callable(admit):
            raise ValueError("parent child reference, request id, or admission callback is invalid")
        with self._lock:
            at_capacity = len(self._prepared) >= _MAX_RETAINED
        if at_capacity:
            self._prune_terminal_parent_owners()
        frozen_targets = [target for target in scope.targets if target.device_id == str(scope_target_id)]
        if len(frozen_targets) != 1:
            raise PermissionError("AC resource scope target is absent or ambiguous in frozen scope")
        frozen = frozen_targets[0]
        if scope_target_id == device_id:
            if frozen.kind != "ac":
                raise PermissionError("AC resource target kind differs from frozen scope")
            frozen_addresses = [item for item in frozen.addresses if (
                item.address_id == str(address_id) and item.role == identity.address_role
            )]
            if len(frozen_addresses) != 1:
                raise PermissionError("AC resource address is absent or ambiguous in frozen scope")
            expected_role, expected_address = frozen_addresses[0].role, frozen_addresses[0].address
        else:
            # The journal's frozen member can be the FIT-AP while the native
            # AC resource owner targets that member's associated AC. The AC
            # address itself is revalidated by _make_owner against the live
            # approved integer-address record before admission.
            if frozen.kind != "fit_ap" or frozen.ac_id != str(device_id):
                raise PermissionError("AC resource target is not the frozen FIT-AP associated AC")
            target = self._admission.preview_target(device_id, address_id)
            if target.kind != "ac" or target.role != identity.address_role:
                raise PermissionError("AC resource address differs from the current approved AC target")
            expected_role, expected_address = target.role, target.address
        with self._lock:
            if self._stopping or not _hex(request_id,32) or request_id in self._seen_requests:
                raise PermissionError("AC resource parent child unavailable or duplicate")
            if self.batch is not None and self.batch.cycle_reserved(device_id):
                raise RuntimeError("AC resource cycle owns this device")
            for item in self._prepared.values():
                if item.device_id==device_id and item.owner.unattended_state in {"BUSY","NOT_STARTED","DRAIN_UNCONFIRMED"}:
                    raise RuntimeError("same AC already owns a native task")
            if len(self._prepared)>=_MAX_RETAINED:
                raise RuntimeError("AC resource owner retention full")
            owner=self._make_owner(device_id,address_id,parent_child=(child_ref,admit,expected_role,expected_address))
            capture=owner._runtime_binding.slot.capture
            if (capture.role,capture.approved_address)!=(expected_role,expected_address):
                owner.request_shutdown()
                with self._admission.hold_site() as (site,_,__):
                    finish_collection_task(site,owner._runtime_binding.admission,outcome="FAILED",error_code="TARGET_CHANGED_BEFORE_DISPATCH")
                raise PermissionError("AC management address changed before parent dispatch")
            prepared = _Prepared(request_id,owner,device_id,address_id)
            self._seen_requests.add(request_id)
            self._prepared[request_id]=prepared
            return prepared

    def _has_terminal_task(self, owner):
        if owner.unattended_state in {"BUSY", "NOT_STARTED", "DRAIN_UNCONFIRMED"}:
            return False
        admission = owner._runtime_binding.admission
        snapshot = owner.task_snapshot()
        tasks = snapshot.get("tasks")
        if snapshot.get("status") != "READ" or not isinstance(tasks, list) or len(tasks) != 1:
            return False
        task = tasks[0]
        return (str(task.get("task_id")), str(task.get("session_id")), task.get("operation")) == (
            str(admission.task_id), str(admission.session_id), self.operation,
        ) and task.get("state") in self._TERMINAL_STATES

    def _prune_terminal_parent_owners(self):
        """Release bindings only when their exact native Tasks row is terminal."""
        with self._lock:
            candidates = tuple(self._prepared.items())
        terminal = []
        for request_id, item in candidates:
            try:
                if self._has_terminal_task(item.owner):
                    terminal.append((request_id, item))
            except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError, DatabaseError):
                continue
        if terminal:
            with self._lock:
                for request_id, item in terminal:
                    if self._prepared.get(request_id) is item:
                        del self._prepared[request_id]

    def dispatch_parent_child(self, prepared, *, stop_requested=lambda: False):
        """Dispatch only the exact owner mounted by parent-child prepare."""
        from netconsole.backend.v2_product_ac_resource_batch import AcResourceBatchTarget
        from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
        from netconsole.backend.v2_persistent_collection_admission import CatalogCollectionNotStarted, run_catalog_collection
        if self.batch is None:
            raise RuntimeError("AC parent child requires the shared collection scheduler")
        with self._lock:
            item = self._prepared.get(getattr(prepared, "request_id", None))
            if item is None or item is not prepared:
                raise PermissionError("exact prepared AC parent child required")
        request_id, device_id, address_id, owner = item.request_id, item.device_id, item.address_id, item.owner
        capture=owner._runtime_binding.slot.capture
        target=AcResourceBatchTarget(str(device_id),str(address_id),capture.role,capture.approved_address)
        store=ProductSshCredentialStore(self._admission)
        key,_=self.batch._credential_key(store,target)
        scheduler = self.batch.scheduler
        site_id = self._admission.enrollment.site_id
        device_key = f"{site_id}:{device_id}"

        def run():
            if self.batch._credential_key(store,target)[0]!=key:
                raise PermissionError("AC parent child credential changed before dispatch")
            config=store.resolve(device_id,address_id,expected_scope=key)
            if config is None:
                raise PermissionError("AC parent child credential unavailable before dispatch")
            try:
                self.provide(request_id,owner.pending.scope,config.port,config.username,config.password)
            finally:
                del config
            try:
                return self.run(device_id, address_id, dispatch_id=request_id)
            except HostFitApSshCloseUnconfirmed:
                return False  # The parent reads the exact pending drain below.
            finally:
                if owner._parked_guard is not None:
                    owner.park_batch_reservation(scheduler, device_key)

        try:
            run_catalog_collection(
                scheduler, operation=self.operation, site_id=site_id, device_id=device_id,
                lease_active=lambda: self.batch.lease_active() and not stop_requested(),
                run=run, owner_token=owner, connection_hold_stop=owner._stop, exclusive=False,
                native_ssh=True,
            )
        except CatalogCollectionNotStarted:
            owner.request_shutdown()
        evidence = self._parent_child_evidence(owner)
        if (evidence.task_id,evidence.session_id,evidence.device_id,evidence.address_id,evidence.role)!=(
            owner._runtime_binding.admission.task_id,owner._runtime_binding.admission.session_id,device_id,address_id,
            owner._runtime_binding.slot.capture.role):
            raise PermissionError("AC parent child terminal evidence changed")
        return evidence

    def cancel_parent_child(self,task_id,session_id):
        item=self._task_owner(task_id,session_id)
        owner = item.owner
        owner.request_shutdown()
        if self.batch is not None:
            from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
            key = catalog_collection_job_id(self.operation, owner._runtime_binding.admission.site_id, item.device_id)
            self.batch.scheduler.cancel_owned(key, owner)
            if owner.unattended_state == "DRAIN_UNCONFIRMED":
                self.recover_parked_owner(owner, self.batch.scheduler, item.device_id)
            return owner.shutdown_drained and not self.batch.scheduler.owns_job(key, owner)
        return owner.shutdown_drained

    def read_parent_child(self,task_id,session_id):
        try:
            item=self._task_owner(task_id,session_id)
        except PermissionError:
            return self._read_persisted_parent_child(task_id, session_id)
        owner=item.owner
        if owner._runtime_binding.admission.session_id != session_id:
            raise PermissionError("exact AC parent child session required")
        return self._parent_child_evidence(owner)

    def cancel_unstarted_parent_child(self,task_id,session_id):
        try:
            item = self._task_owner(task_id, session_id)
        except PermissionError:
            # No native owner remains to prove that an ADMITTED row was never
            # dispatched. Preserve uncertainty for the parent journal.
            with self._admission.hold_site() as (site, _, __):
                task = read_collection_task(site, task_id)
                if task is None or (task.session_id, task.operation) != (session_id, self.operation):
                    raise PermissionError("exact persisted AC parent child required")
            return ParentChildUnresolved(task_id, session_id, task.state, "owner absent; no safe terminal proof")
        owner = item.owner
        with self._admission.hold_site() as (site, _, __):
            task=read_collection_task(site,task_id)
            if task is None or (task.session_id,task.operation,task.state)!=(session_id,self.operation,"ADMITTED"):
                raise PermissionError("AC parent child is no longer an exact unstarted admission")
        owner.request_shutdown()
        return self.read_parent_child(task_id, session_id)

    def _parent_child_evidence(self, owner):
        admission = owner._runtime_binding.admission
        state = owner.unattended_state
        if state == "STOPPED":
            return self._read_persisted_parent_child(admission.task_id, admission.session_id)
        if state == "DRAIN_UNCONFIRMED":
            evidence = self._read_persisted_parent_child(admission.task_id, admission.session_id)
            if not isinstance(evidence, ParentChildEvidence) or (
                evidence.outcome, evidence.source_id, evidence.generation_id,
                evidence.device_id, evidence.address_id, evidence.role,
            ) != (
                "DRAIN_UNCONFIRMED", admission.source_id, admission.generation_id,
                admission.device_id, admission.address_id, admission.role,
            ):
                raise PermissionError("exact AC resource drain task unavailable")
            slot = owner._runtime_binding.slot
            if evidence.raw_receipt_sha256 is not None and tuple(ref["id"] for ref in evidence.receipt_refs) != (
                slot.raw_file_id, slot.receipt_file_id,
            ):
                raise PermissionError("AC resource drain Raw differs from owner approval")
            if owner._readback is not None and evidence.raw_receipt_sha256 != owner._readback.receipt_sha256:
                raise PermissionError("AC resource drain receipt differs from original capture")
            return evidence
        if owner._readback is None and owner.shutdown_drained:
            return self._read_persisted_parent_child(admission.task_id, admission.session_id)
        proof = owner.read_collection_evidence(owner.last_task_id)
        row = proof.item
        refs = ()
        if row.raw_receipt_sha256 is not None:
            with self._admission.hold_site() as (site, _, __):
                from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
                _, payload, receipt = read_collection_raw_evidence(site, row.task_id)
            slot = owner._runtime_binding.slot
            refs = (
                {"kind": "raw_payload", "id": str(slot.raw_file_id), "sha256": sha256(payload).hexdigest()},
                {"kind": "raw_receipt", "id": str(slot.receipt_file_id), "sha256": sha256(receipt).hexdigest()},
            )
        return ParentChildEvidence(
            row.task_id, row.session_id, row.operation, admission.source_id, admission.generation_id,
            row.device_id, row.address_id, row.role, row.outcome or "FAILED", row.fact_count,
            row.raw_receipt_sha256, refs,
        )

    def _read_persisted_parent_child(self, task_id, session_id):
        with self._admission.hold_site() as (site, _, __):
            try:
                task = read_closed_collection_task(site, task_id)
            except (PermissionError, ValueError) as exc:
                if "lacks its committed Raw receipt" in str(exc):
                    raise PermissionError("persisted observed AC child has no committed Raw receipt") from exc
                raise PermissionError("persisted AC parent child Tasks and History evidence differs") from exc
            row = read_collection_history_task(site, task_id)
            if task is None or (task.session_id, task.operation) != (session_id, self.operation):
                raise PermissionError("exact persisted AC parent child required")
            if row is None:
                return ParentChildUnresolved(task_id, session_id, task.state, "terminal History evidence unavailable")
            terminal_state = {
                "OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY",
                "FAILED": "FAILED", "CANCELLED": "CANCELLED",
                "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
            }.get(row.outcome)
            if (
                terminal_state is None
                or (task.task_id, task.session_id, task.operation, task.state, task.outcome, task.fact_count,
                    task.completed_at_ns, task.raw_receipt_sha256)
                != (row.task_id, row.session_id, row.operation, terminal_state, row.outcome, row.fact_count,
                    row.observed_at_ns, row.raw_receipt_sha256)
                or row.operation != self.operation
            ):
                raise PermissionError("persisted AC parent child Tasks and History evidence differs")
            if row.outcome == "OBSERVED" and row.raw_receipt_sha256 is None:
                raise PermissionError("persisted observed AC child has no committed Raw receipt")
            refs = ()
            if row.raw_receipt_sha256 is not None:
                from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
                _, payload, receipt = read_collection_raw_evidence(site, task_id)
                if row.outcome == "OBSERVED":
                    verify_ac_resource_readback(site, row, payload)
                refs = (
                    {"kind": "raw_payload", "id": str(row.raw_file_id), "sha256": sha256(payload).hexdigest()},
                    {"kind": "raw_receipt", "id": str(row.receipt_file_id), "sha256": sha256(receipt).hexdigest()},
                )
        return ParentChildEvidence(
            row.task_id, row.session_id, row.operation, row.source_id, row.generation_id,
            row.device_id, row.address_id, row.role, row.outcome, row.fact_count,
            row.raw_receipt_sha256, refs,
        )
    def read_current(self,*,ac_id,address_id,include_assignment_periods=False):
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
                        payload=verify_native_ac_current(site,root,held,current,role=target.role,address=target.address)
                    except PermissionError as exc:
                        raise ValueError("AC Current terminal evidence is unconfirmed") from exc
                    if include_assignment_periods:
                        current["assignment_periods"] = read_capture_fit_ap_identity_periods(json.loads(payload))
            return current

    def read_unauthenticated(self, **selection):
        with self._admission.hold_site() as (site,root,held):
            return read_current_ac_unauthenticated(site,root,held,**selection)
