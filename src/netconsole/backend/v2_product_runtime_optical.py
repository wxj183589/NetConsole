"""Ordinary authenticated FIT-AP optical selection on the enrolled V2 site."""

from contextlib import closing, contextmanager, ExitStack, nullcontext
from hashlib import sha256
import re
from dataclasses import dataclass
from sqlite3 import DatabaseError
from time import time_ns

from netconsole.application.rail_transit.v2_fit_ap_host_session import HostFitApSshCloseUnconfirmed
from netconsole.application.rail_transit.v2_persistent_fit_ap import FitApOpticalCapture, TrustedFitApTargetApproval, _fit_ap_optical_rows, _MAX_OPTICAL_BYTES
from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import (
    ApprovedFitApOpticalSlot, NativeFitApOpticalDeferred, _read_verified_native_optical_pair,
    _verify_fit_ap_optical_receipt, _power, _RECEIPT_LIMIT,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_fit_ap_credentials import PendingFitApCredential
from netconsole.backend.v2_product_fit_ap_optical_approval import ProductFitApOpticalOwner
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.backend.v2_product_site_ssh_relay import ProductSiteSshRelayStore
from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
from netconsole.core.v2_integer_identity import SourceDeviceKey, encode_id, require_id
from netconsole.repositories.v2_finite_batch_origins import FiniteBatchOrigin
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, CollectionHistoryItem, CollectionTaskStatus, finish_collection_task,
    read_collection_task, read_collection_tasks, read_failed_optical_raw_binding, read_collection_history,
    read_collection_history_task, _read_completed_raw_binding, _require_raw_tasks_history_binding,
    validate_collection_history_tasks_binding,
)
from netconsole.repositories.v2_fit_ap_optical_batch_origins import admit_optical_batch_target
from netconsole.repositories.v2_fit_ap_optical_runtime_origins import admit_runtime_optical_task
from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest, _read_current_fit_ap_address
from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current, _qualify
from netconsole.repositories.v2_integer_foundation import read_fit_ap_assignment_periods
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter


class OpticalBatchScopeChanged(PermissionError):
    """The operator-selected AP/controller/address no longer matches Static."""


class OpticalBatchPreparationFailed(RuntimeError):
    """An exact Task was admitted, but no native owner could be constructed."""

    def __init__(self,admission:CollectionAdmission,error_code:str):
        super().__init__("optical native preparation failed after admission")
        self.admission=admission
        self.error_code=error_code


def _require_parent_child_admission_metadata(parent_admission, child_ref):
    if (getattr(parent_admission, "child_ref", None) != child_ref
            or type(getattr(parent_admission, "attempt_number", None)) is not int
            or parent_admission.attempt_number <= 0
            or type(getattr(parent_admission, "parent_revision", None)) is not int
            or parent_admission.parent_revision <= 0):
        raise PermissionError("FIT-AP parent child admission metadata differs")


def _resolve_parent_optical_frozen_target(scope, *, scope_target_id, device_id, address_id, address_role):
    frozen_targets = [target for target in scope.targets if target.device_id == str(scope_target_id)]
    if len(frozen_targets) != 1 or frozen_targets[0].kind != "fit_ap" or scope_target_id != device_id:
        raise PermissionError("FIT-AP target is absent or ambiguous in frozen scope")
    frozen = frozen_targets[0]
    frozen_addresses = [item for item in frozen.addresses if (
        item.address_id == str(address_id) and item.role == address_role
    )]
    if len(frozen_addresses) != 1:
        raise PermissionError("FIT-AP address is absent or ambiguous in frozen scope")
    from netconsole.core.v2_integer_identity import require_id
    return frozen_addresses[0].role, frozen_addresses[0].address, require_id(int(frozen.ac_id))


@dataclass(frozen=True, slots=True)
class RuntimeOpticalBinding:
    slot: ApprovedFitApOpticalSlot
    launch: str
    admission: CollectionAdmission
    assignment_period: int | None = None

    @property
    def data_ids(self):
        slot = self.slot
        return (
            slot.target.reservation.enrollment.approved_root_file_id,
            slot.target.reservation.guard_file_id, slot.static_file_id, slot.dynamic_file_id,
            slot.raw_directory_id, slot.raw_file_id, slot.receipt_file_id,
        )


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


class RuntimeFitApOpticalOwner(ProductFitApOpticalOwner):
    """Reuse native optical Raw/Current assembly and exact terminal evidence.

    The independent parent runtime owns the selected site and private pending
    credential; the durable Tasks dispatch claim replaces a per-operation
    externally provisioned grant/consumed-proof file.
    """

    _retain_unconfirmed = True

    def __init__(self, admission, binding, *, budget, sample, ordinary_preparation):
        self._runtime_admission, self._runtime_binding = admission, binding
        self._settled_unstarted = False
        self._unstarted_failure: tuple[int, str] | None = None
        self.ordinary_preparation = ordinary_preparation
        super().__init__(
            admission._selection, admission._receipt, admission.launch_id,
            credential_provider=PendingFitApCredential(admission.launch_id, binding.slot.target),
            budget=budget, sample=sample,
            relay_provider=ProductSiteSshRelayStore(admission._selection, admission.static_receipt).resolve_for_credential,
        )
        self._last_task_id = binding.admission.task_id

    @contextmanager
    def _hold_grant(self, selection, receipt, launch_id):
        if (selection, receipt, launch_id) != (
            self._runtime_admission._selection, self._runtime_admission._receipt, self._runtime_admission.launch_id,
        ):
            raise PermissionError("runtime optical launch changed")
        from netconsole.backend.v2_product_local_source import hold_profile
        with self._runtime_admission.hold_site(), hold_profile(self._runtime_admission) as (_, __, identity, file_id):
            target = self._runtime_binding.slot.capture.target.target
            if identity is None or identity.state != "COMMITTED" or file_id != self._runtime_admission._local_profile_id or (
                identity.source_id, identity.generation_id
            ) != (target.source_id, target.generation_id):
                raise PermissionError("runtime optical local source profile changed")
            yield self._runtime_binding

    @contextmanager
    def _hold_evidence(self, grant):
        if grant != self._runtime_binding:
            raise PermissionError("runtime optical binding changed")
        # The exact preallocated Tasks admission is the durable evidence;
        # there is no second independent operator evidence directory.
        yield None

    @contextmanager
    def _hold_readback(self):
        # Read the exact sealed evidence under the current approved Static
        # generation. The original grant is still required for dispatch.
        runtime = self._runtime_admission
        target = self._runtime_binding.slot.capture.target.target
        with runtime.hold_site() as scope, runtime.hold_local_source(scope[0]) as source:
            if (source.source_id, source.generation_id) != (target.source_id, target.generation_id):
                raise PermissionError("runtime optical readback source changed")
            yield scope

    def _admit_task(self, site, grant):
        if grant != self._runtime_binding:
            raise PermissionError("runtime optical binding changed")
        current = read_collection_task(site, grant.admission.task_id)
        if current is None or (current.session_id, current.operation, current.state) != (
            grant.admission.session_id, "FIT_AP_OPTICAL", "ADMITTED",
        ):
            raise PermissionError("runtime optical task is not the exact prepared admission")
        request = grant.slot.capture.target
        period = None
        with site.transaction_guard():
            address = _read_current_fit_ap_address(site, request)
            if grant.assignment_period is not None:
                with closing(site._open("static")) as static:
                    period = read_fit_ap_assignment_periods(static, (request.fit_ap_id,)).get(request.fit_ap_id, 0)
        if address != grant.slot.target.approved_address or period != grant.assignment_period:
            self._reject_unstarted("target_changed_before_dispatch", site)
            raise PermissionError("runtime optical target differs from current Static relation")
        return grant.admission

    def _claim(self, grant, profile):
        # Base owner has already atomically verified the exact persisted
        # admission and advanced ADMITTED -> DISPATCH_CLAIMED -> RUNNING.
        if profile is not None or grant != self._runtime_binding:
            raise PermissionError("runtime optical durable dispatch context changed")

    def _revalidate_analysis(self):
        request = self._runtime_binding.slot.capture.target
        target = self._runtime_admission.resolve_target(request.fit_ap_id, request.address_id, "FIT_AP_OPTICAL")
        if (target.source_id, target.generation_id, target.local_device_id, target.role, target.address) != (
            request.target.source_id, request.target.generation_id, request.target.local_device_id,
            request.role, self._runtime_binding.slot.target.approved_address,
        ):
            raise PermissionError("runtime optical source/target changed before analysis")

    @property
    def pending(self):
        return self._credential_provider

    def request_shutdown(self):
        super().request_shutdown()
        if not self._lock.acquire(blocking=False):
            return
        try:
            if not self._used and (not self._settled_unstarted or self._close_unconfirmed):
                self._settle_unstarted()
        finally:
            self._lock.release()

    def reject_before_dispatch(self, error_code):
        with self._lock:
            if not self._used and not self._stop.is_set():
                self._reject_unstarted(error_code)

    def _reject_unstarted(self, error_code, native_site=None):
        self._unstarted_failure = (time_ns(), error_code)
        super().request_shutdown()
        self._settle_unstarted(native_site)

    def _settle_unstarted(self, native_site=None):
        """Settle the original admission under the same lock as dispatch."""
        admission = self._runtime_binding.admission
        task_scope = (admission.task_id, admission.session_id, admission.operation)
        rejected_at, error_code = self._unstarted_failure or (None, "owner_stopped_before_dispatch")
        outcome = "CANCELLED" if rejected_at is None else "FAILED"
        self._close_unconfirmed = True
        scope = self._runtime_admission.hold_site() if native_site is None else nullcontext((native_site, None, None))
        with scope as (site, _, __), site.transaction_guard():
            task = read_collection_task(site, admission.task_id)
            history = read_collection_history_task(site, admission.task_id)
            if task == CollectionTaskStatus(*task_scope, "ADMITTED", None, None, None):
                if history is not None:
                    return False
                finish_collection_task(
                    site, admission, outcome=outcome, error_code=error_code, observed_at_ns=rejected_at,
                )
                task = read_collection_task(site, admission.task_id)
                history = read_collection_history_task(site, admission.task_id)
            if history is None:
                return False
            completed_at = history.observed_at_ns if rejected_at is None else rejected_at
            if task != CollectionTaskStatus(*task_scope, outcome, outcome, None, completed_at) or history != CollectionHistoryItem(
                admission.task_id, admission.session_id, admission.site_id, admission.operation, admission.source_id,
                admission.generation_id, admission.device_id, admission.address_id, admission.role,
                completed_at, outcome, None, None, None, None, None,
            ):
                return False
            committed_error = _require_raw_tasks_history_binding(site, history)
            if rejected_at is not None and committed_error != error_code:
                return False
        self._settled_unstarted = True
        self._close_unconfirmed = False
        return True

    def recover_dispatch(self, *, preparation_only=False):
        """Confirm exact readback or revoke dispatch before it can claim the task."""
        if not self._lock.acquire(blocking=False):
            return False
        admission = self._runtime_binding.admission
        try:
            if not self._used:
                # run() checks the stop flag under this same lock, including
                # when the HTTP route already selected this owner for scheduling.
                super().request_shutdown()
                return self._settle_unstarted()
            if preparation_only or self._close_unconfirmed or self._readback is None or self._readback.admission != admission:
                return False
        finally:
            self._lock.release()
        # The one-use owner cannot dispatch again. This verifies terminal
        # Tasks and History, the native Raw pair and exact admission identity.
        evidence = self.read_collection_evidence(admission.task_id)
        return evidence is not None

    @property
    def unattended_state(self):
        state = super().unattended_state
        return "STOPPED" if state == "NOT_STARTED" and self._settled_unstarted else state

    def failed_raw_receipt(self,site,task):
        """A stopped FAILED owner may advertise only its exact sealed receipt.

        Drain confirmation already independently verified the original pinned
        Raw pair. Polling checks only its mirrored Tasks/History index; the
        ordinary replay route revalidates and reads the actual Raw bytes.
        """
        if (task.state,task.outcome,task.fact_count)!=("FAILED","FAILED",None):
            return None
        if not self._lock.acquire(blocking=False):
            return None
        try:
            proof=self._readback
            admission=self._runtime_binding.admission
            if (proof is None or proof is not self._drain_readback or proof.admission!=admission
                or proof.outcome!="FAILED" or proof.count is not None or self._close_unconfirmed
                or not self._stop.is_set() or (task.task_id,task.session_id,task.operation)!=(admission.task_id,admission.session_id,admission.operation)):
                return None
            item=read_failed_optical_raw_binding(site,admission=admission,locator=proof.raw_locator,
                receipt_sha256=proof.receipt_sha256,raw_file_id=proof.raw_file_id,receipt_file_id=proof.receipt_file_id)
            if item.observed_at_ns!=task.completed_at_ns:
                return None
            return item.raw_receipt_sha256
        except (OSError,RuntimeError,ValueError,DatabaseError):
            # Receipt readback uncertainty must not hide the real FAILED task.
            return None
        finally:
            self._lock.release()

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


def _verify_native_optical_page(site,root,rows,*,fit_ap_id,address_id,target,local):
    """Verify each distinct persisted receipt independently of today's profile.

    Dynamic stores capture time; terminal History records task completion
    time. Seek on the existing target/time index from capture time, then
    require one terminal row with the exact receipt digest. Later unsuccessful
    collections leave the original Current and its receipt in place.
    """
    from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target
    proof_rows = rows
    if not proof_rows:
        return
    if local is not None and any(row[2] == local.source_id and row[3] != local.generation_id for row in proof_rows):
        raise ValueError("optical Current local generation differs")
    with closing(site._open("static")) as static:
        period = read_fit_ap_assignment_periods(static, (fit_ap_id,)).get(fit_ap_id, 0)
    interfaces=[row[0] for row in proof_rows]
    with closing(site._open("dynamic")) as db:
        _qualify(db,site.site_id)
        physical=db.execute("SELECT interface,ac_id,source_id,generation_id,observed_at_ns,rx_dbm,tx_dbm,"
            "module_status,optical_status,evidence "
            "FROM fit_ap_optical_current WHERE fit_ap_id=? AND address_id=? AND interface IN ("
            + ",".join("?" for _ in interfaces)+")",(fit_ap_id,address_id,*interfaces)).fetchall()
    by_interface={row[0]:row for row in physical}
    groups={}
    for row in proof_rows:
        matched=by_interface.get(row[0])
        if matched is None or matched[:-1]!=row or type(matched[-1]) is not str or re.fullmatch(r"[0-9a-f]{64}",matched[-1]) is None:
            raise ValueError("optical Current changed during verification")
        key=(row[1],row[2],row[3],row[4],matched[-1])
        groups.setdefault(key,[]).append(row)
    for (ac_id,source,generation,stamp,digest),selected in groups.items():
        matches=read_collection_history(site,operation="FIT_AP_OPTICAL",device_id=fit_ap_id,address_id=address_id,
            after_observed_at_ns=stamp,receipt_sha256=digest,limit=2)
        if len(matches)!=1:
            raise ValueError("optical Current terminal receipt unavailable or ambiguous")
        item=matches[0]
        if (item.source_id,item.generation_id,item.role,item.outcome)!=(source,generation,target.role,"OBSERVED") or type(item.fact_count) is not int or not 1<=item.fact_count<=128:
            raise ValueError("optical Current terminal History unconfirmed")
        if (item.raw_locator or "").startswith("machine-transfer/"):
            # The locator selects the verifier only. No fallback on failed peer proof.
            if period:
                raise ValueError("peer optical receipt does not establish the local assignment period")
            _verify_peer_optical_group(site, root, item, ac_id=ac_id, stamp=stamp, selected=selected)
            continue
        match=re.fullmatch(r"fit_ap_optical/session-([1-9][0-9]{0,18})/([1-9][0-9]{0,18})\.raw",item.raw_locator or "")
        if match is None or int(match[1])!=item.session_id:
            raise ValueError("optical Current native Raw locator differs")
        sequence=require_id(int(match[2]))
        exact=_read_completed_raw_binding(site,operation=item.operation,locator=item.raw_locator,source_id=source,generation_id=generation,
            device_id=fit_ap_id,address_id=address_id,role=target.role,fact_count=item.fact_count,receipt_sha256=digest)
        if exact!=item:
            raise ValueError("optical Current Tasks/History binding changed")
        ap=resolve_runtime_target(site,fit_ap_id,address_id,source_id=source,generation_id=generation)
        if (ap.kind,ap.role,ap.address)!=("fit_ap",target.role,target.address):
            raise ValueError("optical Current target changed")
        with closing(site._open("static")) as db:
            bindings=db.execute("SELECT local_device_id FROM source_device_bindings WHERE device_id=? AND source_id=? AND generation_id=? LIMIT 2",
                (ac_id,source,generation)).fetchall()
        if len(bindings)!=1:
            raise ValueError("optical Current controller source identity is ambiguous")
        request=IntegerFitApRequest(site.site_id,SourceDeviceKey(source,generation,bindings[0][0]),
            SourceDeviceKey(source,generation,ap.local_device_id),ac_id,fit_ap_id,address_id,target.role)
        if _read_current_fit_ap_address(site,request)!=target.address:
            raise ValueError("optical Current registered parent/address changed")
        capture=FitApOpticalCapture(request,item.session_id,sequence)
        # Hold only this actual Raw pair; page handles do not accumulate.
        with ExitStack() as held:
            folder=site.directory/"raw"/"fit_ap_optical"/f"session-{item.session_id}"
            _pin_raw_object(root,folder.parent,held,directory=True)
            _pin_raw_object(root,folder,held,directory=True)
            raw,raw_id=_pin_raw_object(root,folder/f"{sequence}.raw",held)
            receipt,receipt_id=_pin_raw_object(root,folder/f"{sequence}.receipt",held)
            if (raw_id,receipt_id)!=(item.raw_file_id,item.receipt_file_id):
                raise ValueError("optical Current native Raw identities differ")
            payload=root.api.read_snapshot(raw,root.api.snapshot_length(raw,_MAX_OPTICAL_BYTES))
            body=root.api.read_snapshot(receipt,root.api.snapshot_length(receipt,_RECEIPT_LIMIT))
            if sha256(body).hexdigest()!=digest or _verify_fit_ap_optical_receipt(body,capture,target.address,payload,stamp)!=period:
                raise ValueError("optical Current native receipt/Raw scope differs")
            parsed=_fit_ap_optical_rows(payload)
            expected={row["optical_interface_normalized"]:(
                row["optical_interface_normalized"],ac_id,source,generation,stamp,_power(row["rx_power"]),
                _power(row["tx_power"]),row.get("module_status") or "unknown",
                row.get("optical_status") or "unknown")
                for row in parsed}
            if len(expected)!=len(parsed) or len(parsed)!=item.fact_count or any(expected.get(row[0])!=row for row in selected):
                raise ValueError("optical Current differs from verified original interface Facts")
    if not site.active():
        raise ValueError("optical Current lease ended")


def _verify_peer_optical_group(site, root, item, *, ac_id, stamp, selected):
    from netconsole.application.rail_transit.v2_machine_transfer import verify_imported_resource_history

    with ExitStack() as held:
        try:
            _, _, parsed, evidence, _, captured_at = verify_imported_resource_history(
                site, root, held, item, _expected_optical_controller=ac_id,
            )
        except (AttributeError, KeyError, TypeError) as exc:
            raise ValueError("optical Current peer receipt is malformed") from exc
        expected = {row["interface"]: (row["interface"], ac_id, item.source_id, item.generation_id,
                     captured_at, row["rx_dbm"], row["tx_dbm"],
                     row.get("module_status") or "unknown",row.get("optical_status") or "unknown")
                    for row in parsed}
        if (evidence != "ORIGINAL_RECEIPT_REPARSED_AND_TASK_INDEX" or captured_at != stamp
                or len(expected) != len(parsed) or any(expected.get(row[0]) != row for row in selected)):
            raise ValueError("optical Current differs from verified peer interface Facts")


class ProductRuntimeOpticalCoordinator(ProductRuntimeFiniteCoordinator):
    operations = frozenset({"FIT_AP_OPTICAL"})

    batch = None
    _ground_reserved = None

    def attach_batch(self, scheduler, lease_active, *, ground_reserved=None):
        from netconsole.backend.v2_product_optical_batch import ProductOpticalBatch
        if self.batch is not None:
            raise RuntimeError("optical batch already attached")
        self._ground_reserved = ground_reserved
        self.batch = ProductOpticalBatch(self,scheduler,lease_active)

    def require_ground_admission(self):
        with self._lock:
            if self.batch is None or self._stopping or self.batch.busy or self._blocked_previous():
                raise PermissionError("direct FIT-AP optical owner has not drained")

    def _control_row(self,item,scheduler,site):
        task=read_collection_task(site,item.owner._runtime_binding.admission.task_id)
        return self._control_row_from_status(item,scheduler,site,task)

    def _control_row_from_status(self,item,scheduler,site,task):
        owner=item.owner;a=owner._runtime_binding.admission
        if task is None or (task.task_id,task.session_id,task.operation)!=(a.task_id,a.session_id,"FIT_AP_OPTICAL"):
            raise PermissionError("exact optical persisted task unavailable")
        key=catalog_collection_job_id(self.operation,a.site_id,item.device_id)
        active = scheduler.owns_job(key, owner) or self.batch is not None and (
            self.batch.owns_active_dispatch(item.request_id) or self.batch.owns_parked_owner(owner)
        )
        cancelable = active or task.state in {"ADMITTED", "DISPATCH_CLAIMED", "RUNNING", "DRAIN_UNCONFIRMED"}
        # Terminal Tasks can be visible before the original owner confirms readback.
        if not cancelable:
            cancelable = owner.unattended_state in {"BUSY", "DRAIN_UNCONFIRMED"}
        return {"task_id":encode_id(task.task_id),"session_id":encode_id(task.session_id),"operation":task.operation,"state":task.state,
                "outcome":task.outcome,"fact_count":task.fact_count,"individual_cancel_available":cancelable,
                **({"raw_receipt_sha256":owner.failed_raw_receipt(site,task)} if task.state=="FAILED" else {})}

    def control_tasks(self,scheduler):
        from netconsole.backend.v2_product_runtime_mesh import _MAX_RETAINED
        with self._lock:items=tuple(self._prepared.values())
        rows=[]
        preparations=[]
        candidates=self.batch.preparation_control_candidates(_MAX_RETAINED) if self.batch is not None else None
        ids=[item.owner._runtime_binding.admission.task_id for item in items]
        if candidates is not None:
            ids.extend(admission.task_id for admission,_,_ in candidates[2])
        try:
            with self._admission.hold_site() as (site,_,__):
                statuses=read_collection_tasks(site,ids)
                for item in items:
                    try:rows.append(self._control_row_from_status(item,scheduler,site,statuses.get(item.owner._runtime_binding.admission.task_id)))
                    except (OSError,RuntimeError,ValueError,DatabaseError):continue
                if candidates is not None:
                    active_count=sum(row["individual_cancel_available"] for row in rows)
                    preparations=self.batch.preparation_control_tasks(candidates,statuses,max(0,_MAX_RETAINED-active_count))
        except (OSError,RuntimeError,ValueError,DatabaseError):pass
        # Preserve every active owned Task ahead of historical terminal rows.
        # Unmounted preparation records consume only current-view capacity;
        # the separate persistent Tasks history retains the full set.
        active=[row for row in rows if row["individual_cancel_available"]]
        terminal=[row for row in reversed(rows) if not row["individual_cancel_available"]]
        return (active+preparations+terminal)[:_MAX_RETAINED]

    def cancel_exact_task(self,scheduler,task_id,session_id):
        with self._lock:
            matches=[item for item in self._prepared.values() if (item.owner._runtime_binding.admission.task_id,item.owner._runtime_binding.admission.session_id)==(task_id,session_id)]
        if len(matches)!=1:raise PermissionError("exact retained optical task required")
        item=matches[0];owner=item.owner;a=owner._runtime_binding.admission
        with self._admission.hold_site() as (site,_,__):before=self._control_row(item,scheduler,site)
        if not before["individual_cancel_available"]:return {**before,"drain":"DRAINED"}
        group=self.batch is not None and self.batch.cancel_exact_owner(owner,item.request_id,item.device_id)
        key=catalog_collection_job_id(self.operation,a.site_id,item.device_id)
        if not group:
            owner.request_shutdown()
            scheduler.cancel_owned(key,owner)
            if owner.unattended_state=="DRAIN_UNCONFIRMED":self.recover_parked_owner(owner,scheduler,item.device_id)
        with self._admission.hold_site() as (site,_,__):after=self._control_row(item,scheduler,site)
        drained=owner.shutdown_drained and not after["individual_cancel_available"] and after["state"] in {"COMPLETED","RAW_ONLY","FAILED","CANCELLED"}
        return {**after,"drain":"DRAINED" if drained else "DRAIN_PENDING"}

    def _blocked_previous(self):
        from netconsole.backend.v2_product_runtime_mesh import _TERMINAL
        for item in self._prepared.values():
            snapshot = item.owner.task_snapshot()
            if (snapshot["status"] != "READ" or len(snapshot["tasks"]) != 1
                or snapshot["tasks"][0]["state"] not in _TERMINAL
                or item.owner.unattended_state in {"BUSY","DRAIN_UNCONFIRMED","NOT_STARTED"}):
                return True
        return False

    def start_batch(self, request_id, targets):
        with self._lock:
            if (self.batch is None or self._stopping or self._blocked_previous()
                    or self._ground_reserved is not None and self._ground_reserved()):
                raise PermissionError("optical batch unavailable or prior owner not drained")
            self.batch.start(request_id,targets)

    def prepare(self, device_id, address_id, request_id, *, radio=None, expected_target=None):
        if radio is not None:
            raise ValueError("FIT-AP optical does not accept a radio selector")
        with self._lock:
            if self._ground_reserved is not None and self._ground_reserved():
                raise PermissionError("Ground unattended owns FIT-AP optical collection")
            if self.batch is not None and (self.batch.busy or self.batch.snapshot()["status"] == "drain_unconfirmed"):
                raise RuntimeError("optical batch owns finite dispatch")
            if self._blocked_previous():
                raise RuntimeError("optical owner not drained")
            return super().prepare(device_id, address_id, request_id, expected_target=expected_target)

    @contextmanager
    def hold_fit_ap_reassignment(self):
        """Fence prepared owners while the Static writer reserves the native guard."""
        with self._lock:
            # Preparing any AP captures the same site-wide Static receipt.
            if any(
                item.owner.unattended_state in {"NOT_STARTED", "BUSY", "DRAIN_UNCONFIRMED"}
                for item in self._prepared.values()
            ):
                raise PermissionError("FIT-AP optical collection must finish or be cancelled before reassignment")
            yield

    def prepare_batch_target(self, device_id, address_id, request_id, expected_ac_id, expected_role, expected_address,
                             *, ordinary_origin: FiniteBatchOrigin):
        from netconsole.backend.v2_product_runtime_mesh import _MAX_RETAINED, _Prepared, _TERMINAL
        from netconsole.storage.v2_catalog_operator_receipt import _hex
        from netconsole.core.v2_integer_identity import require_id
        require_id(device_id);require_id(address_id);require_id(expected_ac_id)
        if type(ordinary_origin) is not FiniteBatchOrigin:
            raise PermissionError("optical batch requires exact original membership")
        with self._lock:
            if self.batch is None or not self.batch.busy or self._stopping or not _hex(request_id,32) or request_id in self._seen_requests:
                raise PermissionError("optical batch not active or duplicate dispatch")
            for item in self._prepared.values():
                owner = item.owner
                if owner.unattended_state in {"BUSY","NOT_STARTED","DRAIN_UNCONFIRMED"} and (
                    item.device_id == device_id or owner._runtime_binding.slot.capture.target.ac_id == expected_ac_id):
                    raise RuntimeError("same optical AC or target already owns a native task")
            if len(self._prepared) >= _MAX_RETAINED:
                stale_id = next((key for key,item in self._prepared.items()
                    if item.owner.unattended_state not in {"BUSY","NOT_STARTED","DRAIN_UNCONFIRMED"}
                    and (snapshot:=item.owner.task_snapshot())["status"] == "READ"
                    and len(snapshot["tasks"]) == 1 and snapshot["tasks"][0]["state"] in _TERMINAL),None)
                if stale_id is None:
                    raise RuntimeError("optical owner retention full")
                del self._prepared[stale_id]
            self._seen_requests.add(request_id)
            owner = self._make_owner(
                device_id, address_id, expected_scope=(expected_ac_id, expected_role, expected_address),
                ordinary_origin=ordinary_origin,
            )
            self._prepared[request_id] = _Prepared(request_id,owner,device_id,address_id)
            # Return the exact mounted owner scope. The batch compares it and
            # retains/cancels an actual admission if Static subsequently
            # changes; do not throw away a mounted admission in this layer.
            return owner.pending.scope

    def batch_owner_token(self, dispatch, device_id=None, address_id=None):
        with self._lock:
            return self._get(dispatch,device_id,address_id).owner

    def batch_task_snapshot(self, dispatch):
        with self._lock:
            owner = self._get(dispatch).owner
        return owner.task_snapshot()

    def read_batch_evidence(self, dispatch):
        import json
        from netconsole.application.rail_transit.v2_persistent_fit_ap import _fit_ap_optical_rows
        from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _power
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
        from netconsole.repositories.v2_persistent_fit_ap_optical import verify_optical_current_rows
        with self._lock:
            owner = self._get(dispatch).owner
        proof = owner.read_collection_evidence(owner.last_task_id)
        if proof.item.outcome == "OBSERVED":
            slot = owner._runtime_binding.slot
            request = slot.capture.target
            with self._admission.hold_site() as (site,_,__):
                item,payload,receipt=read_collection_raw_evidence(site,owner.last_task_id)
                if (item,payload)!=(proof.item,proof.payload):
                    raise PermissionError("optical batch Raw evidence changed")
                stamp=json.loads(receipt)["observed_at_ns"]
                period = _verify_fit_ap_optical_receipt(receipt, slot.capture, slot.target.approved_address, payload, stamp)
                rows=tuple((request.fit_ap_id,request.address_id,row["optical_interface_normalized"],
                            request.ac_id,request.target.source_id,request.target.generation_id,stamp,
                            _power(row["rx_power"]),_power(row["tx_power"]),
                            row.get("module_status") or "unknown",row.get("optical_status") or "unknown",
                            item.raw_receipt_sha256)
                           for row in _fit_ap_optical_rows(payload))
                if len(rows) != item.fact_count:
                    raise PermissionError("optical batch Current count differs")
                verify_optical_current_rows(site, rows, assignment_period=period)
        return proof

    def recover_parked_owner(self, owner, scheduler, device_id):
        # Reach only an already mounted exact owner. A numeric ID alone is
        # never proof for releasing another collector's reservation.
        with self._lock:
            if not any(item.owner is owner and item.device_id==device_id for item in self._prepared.values()):
                return False
        try:
            key=f"{self._admission.enrollment.site_id}:{device_id}"
            if not scheduler.owns_parked_device(key,owner):
                return False
            if owner.unattended_state == "DRAIN_UNCONFIRMED" and not (
                owner.recover_dispatch(preparation_only=True) or owner.confirm_drain()
            ):
                return False
            snapshot=owner.task_snapshot()
            from netconsole.backend.v2_product_runtime_mesh import _TERMINAL
            if (not owner.shutdown_drained or snapshot["status"]!="READ" or len(snapshot["tasks"])!=1
                or snapshot["tasks"][0]["state"] not in _TERMINAL):
                return False
            return scheduler.release_parked_device(key,owner)
        except (OSError,RuntimeError,ValueError,DatabaseError):
            return False

    def recover_target(self,dispatch,device_id,address_id,scheduler):
        with self._lock:
            owner = self._get(dispatch, device_id, address_id).owner
        if self.batch is not None and (self.batch.owns_active_dispatch(dispatch) or self.batch.owns_parked_owner(owner)):
            return False
        key = f"{self._admission.enrollment.site_id}:{device_id}"
        if not owner.ordinary_preparation or scheduler.owns_parked_device(key, owner):
            return self.recover_parked_owner(owner, scheduler, device_id)
        try:
            return owner.recover_dispatch()
        except (OSError, RuntimeError, ValueError, DatabaseError):
            return False

    def recover_prepared_target(self, dispatch, device_id, address_id):
        with self._lock:
            item = self._get(dispatch, device_id, address_id)
            owner = item.owner
            admission = owner._runtime_binding.admission
            if not owner.ordinary_preparation:
                return False
            scheduler = self.batch.scheduler if self.batch is not None else None
            if self.batch is not None and (self.batch.owns_active_dispatch(dispatch) or self.batch.owns_parked_owner(owner)):
                return False
            if scheduler is not None and scheduler.owns_job(
                catalog_collection_job_id(self.operation, admission.site_id, device_id), owner
            ):
                return False
            if not owner.recover_dispatch(preparation_only=True):
                return False
            if scheduler is not None and scheduler.owns_parked_device(f"{admission.site_id}:{device_id}", owner):
                return self.recover_parked_owner(owner, scheduler, device_id)
            return True

    def request_shutdown(self):
        if self.batch is not None:
            self.batch.stop()
            self.batch.recover()
        super().request_shutdown()

    @property
    def shutdown_drained(self):
        # Close requests already signalled all exact owners. A later drain
        # probe may finish the original native cleanup without starting I/O.
        if self._stopping and self.batch is not None and not self.batch.busy:
            self.batch.recover()
            with self._lock:
                uncertain=tuple((item.owner,item.device_id) for item in self._prepared.values()
                                if item.owner.unattended_state=="DRAIN_UNCONFIRMED")
            for owner,device in uncertain:
                if not self.batch.owns_parked_owner(owner):
                    self.recover_parked_owner(owner,self.batch.scheduler,device)
        return (self.batch is None or (not self.batch.busy and self.batch.snapshot(summary=True)["status"]!="drain_unconfirmed")) and super().shutdown_drained

    @staticmethod
    def _controller_identity(site, ap):
        with site.transaction_guard(), closing(site._open("static")) as db:
            controllers = db.execute(
                """SELECT ac.device_id FROM fit_ap_ac r
                   JOIN devices ac ON ac.device_id=r.ac_id AND ac.kind='ac' AND ac.retired=0
                   WHERE r.fit_ap_id=? LIMIT 2""", (ap.device_id,),
            ).fetchall()
            if len(controllers) != 1:
                raise PermissionError("runtime optical address has no uniquely registered current AC")
            controller_id = controllers[0][0]
            bindings = db.execute(
                """SELECT local_device_id FROM source_device_bindings
                   WHERE device_id=? AND source_id=? AND generation_id=? LIMIT 2""",
                (controller_id, ap.source_id, ap.generation_id),
            ).fetchall()
            if len(bindings) > 1:
                raise PermissionError("runtime optical controller local binding is ambiguous")
            if bindings:
                # AC is a related integer identity, not a second SSH target.
                # Do not require a management address if its binding exists.
                return controller_id, bindings[0][0], None
            addresses = db.execute(
                "SELECT a.address_id,a.role FROM management_addresses a WHERE a.device_id=?"
                + active_management_address_filter(db)
                + " ORDER BY CASE a.role WHEN 'PRIMARY' THEN 0 ELSE 1 END,a.address_id LIMIT 3",
                (controller_id,),
            ).fetchall()
            if not addresses or len(addresses) > 2 or len({role for _,role in addresses}) != len(addresses):
                raise PermissionError("runtime optical controller local binding cannot be safely allocated")
            return controller_id, None, addresses[0][0]

    def _make_owner(self, device_id: int, address_id: int, *, radio=None, expected_scope: tuple[int, str, str] | None = None,
                    parent_child=None, ordinary_origin: FiniteBatchOrigin | None = None,
                    expected_target: tuple[int, str, str, int] | None = None):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
        if ordinary_origin is not None and (expected_scope is None or parent_child is not None):
            raise PermissionError("ordinary optical batch membership requires its own exact target scope")
        if radio is not None:
            raise ValueError("FIT-AP optical does not accept a radio selector")
        assignment_period = None
        if expected_target is not None:
            expected_ac, expected_role, expected_address, assignment_period = expected_target
            expected_scope = (expected_ac, expected_role, expected_address)

        runtime = self._admission
        p = runtime.pins
        # Runtime admission owns exact local source allocation; no renderer or
        # per-operation file supplies a source/generation or controller ID.
        preview = runtime.preview_target(device_id, address_id)
        if preview.kind != "fit_ap":
            raise PermissionError("runtime optical target is not FIT-AP")
        if expected_scope is not None and (preview.role,preview.address)!=expected_scope[1:]:
            raise OpticalBatchScopeChanged("selected optical management address changed before admission")
        if expected_target is not None:
            with runtime.hold_site() as (site, _, __), site.transaction_guard(), closing(site._open("static")) as static:
                controller = static.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (device_id,)).fetchone()
                period = read_fit_ap_assignment_periods(static, (device_id,)).get(device_id, 0)
                if controller != (expected_ac,) or period != assignment_period:
                    raise OpticalBatchScopeChanged("selected optical AC or assignment period changed before admission")
        ap = runtime.allocate_target(device_id, address_id, "FIT_AP_OPTICAL")
        if ap.kind != preview.kind or (ap.address, ap.role) != (preview.address, preview.role):
            if expected_scope is not None:
                raise OpticalBatchScopeChanged("selected optical management address changed during binding")
            raise PermissionError("runtime optical selected address changed during binding")
        with runtime.hold_site() as (site, _, __):
            controller_id, controller_local, controller_address = self._controller_identity(site, ap)
        if expected_scope is not None and controller_id!=expected_scope[0]:
            raise OpticalBatchScopeChanged("selected optical AC changed before admission")
        if controller_local is None:
            controller = runtime.allocate_target(controller_id, controller_address, "AC_FIT_AP_RESOURCES")
            if controller.kind != "ac" or (ap.source_id, ap.generation_id) != (controller.source_id, controller.generation_id):
                raise PermissionError("runtime optical AC and FIT-AP are not in one local source generation")
            controller_local = controller.local_device_id
        with runtime.hold_site() as (site, root, held):
            # Both exact bindings and relationship are re-read after the
            # writer's allocation transaction, before Tasks/Raw admission.
            target = IntegerFitApRequest(
                site.site_id, SourceDeviceKey(ap.source_id, ap.generation_id, controller_local),
                SourceDeviceKey(ap.source_id, ap.generation_id, ap.local_device_id),
                controller_id, ap.device_id, ap.address_id, ap.role,
            )
            # Keep the final Static relationship read and Tasks admission in
            # the same existing short runtime gate. No native I/O is begun
            # from a stale role, address or AC; Raw allocation occurs later.
            with site.transaction_guard():
                if _read_current_fit_ap_address(site, target) != ap.address:
                    if expected_scope is not None:
                        raise OpticalBatchScopeChanged("selected optical Static relation changed before admission")
                    raise PermissionError("runtime optical Static relation changed")
                if expected_scope is not None and (target.ac_id,target.role,ap.address)!=expected_scope:
                    raise OpticalBatchScopeChanged("selected optical scope changed before admission")
                if assignment_period is not None:
                    with closing(site._open("static")) as static:
                        if read_fit_ap_assignment_periods(static, (device_id,)).get(device_id, 0) != assignment_period:
                            raise OpticalBatchScopeChanged("selected optical assignment period changed before admission")
                approved = TrustedFitApTargetApproval(p.reservation, target, ap.address)
                if ordinary_origin is not None:
                    admitted = admit_optical_batch_target(
                        site, target=target, address=ap.address, launch_id=runtime.launch_id, origin=ordinary_origin,
                    )
                elif parent_child is None:
                    admitted = admit_runtime_optical_task(
                        site, target=target, address=ap.address, launch_id=runtime.launch_id,
                    )
            if parent_child is not None:
                child_ref, admit, expected_role, expected_address, expected_ac_id = parent_child
                if (ap.role, ap.address, controller_id) != (expected_role, expected_address, expected_ac_id):
                    raise PermissionError("runtime optical target differs from frozen parent child")
                parent_admission = admit(ap.source_id, ap.generation_id)
                _require_parent_child_admission_metadata(parent_admission, child_ref)
                admitted = getattr(parent_admission, "admission", None)
                if type(admitted) is not CollectionAdmission or (
                    admitted.site_id, admitted.operation, admitted.source_id, admitted.generation_id,
                    admitted.device_id, admitted.address_id, admitted.role
                ) != (site.site_id, self.operation, ap.source_id, ap.generation_id, ap.device_id, ap.address_id, ap.role):
                    raise PermissionError("runtime optical parent admission differs from exact FIT-AP target")
            try:
                directory_id, raw_id, receipt_id = provision_finite_raw(
                    root, site, held, operation_directory="fit_ap_optical", session_id=admitted.session_id,
                )
                slot = ApprovedFitApOpticalSlot(
                    approved, FitApOpticalCapture(target, admitted.session_id, 1),
                    p.dynamic_file_id, directory_id, raw_id, receipt_id, p.static_file_id,
                )
                binding = RuntimeOpticalBinding(slot, runtime.launch_id, admitted, assignment_period)
            except BaseException as exc:
                if ordinary_origin is not None and isinstance(exc,(OSError,RuntimeError,ValueError,DatabaseError)):
                    error=OpticalBatchPreparationFailed(admitted,type(exc).__name__)
                    try:
                        finish_collection_task(site,admitted,outcome="FAILED",error_code=error.error_code)
                    except (OSError,RuntimeError,ValueError,DatabaseError) as terminal_error:
                        raise error from terminal_error
                    raise error from exc
                finish_collection_task(site, admitted, outcome="FAILED", error_code=type(exc).__name__)
                raise
        try:
            return RuntimeFitApOpticalOwner(
                runtime, binding, budget=self._budget, sample=self._sample,
                ordinary_preparation=ordinary_origin is None and parent_child is None,
            )
        except BaseException as exc:
            if ordinary_origin is not None and isinstance(exc,(OSError,RuntimeError,ValueError,DatabaseError)):
                error=OpticalBatchPreparationFailed(admitted,type(exc).__name__)
                try:
                    with runtime.hold_site() as (site,_,__):
                        finish_collection_task(site,admitted,outcome="FAILED",error_code=error.error_code)
                except (OSError,RuntimeError,ValueError,DatabaseError) as terminal_error:
                    raise error from terminal_error
                raise error from exc
            with runtime.hold_site() as (site, _, __):
                finish_collection_task(site, admitted, outcome="FAILED", error_code=type(exc).__name__)
            raise

    @staticmethod
    def _local_optical_history_role(site, fit_ap_id, address_id):
        with site.transaction_guard(), closing(site._open("static")) as db:
            targets = db.execute(
                """SELECT a.role FROM management_addresses a
                   JOIN devices d USING(device_id)
                   WHERE d.device_id=? AND a.address_id=? AND d.kind='fit_ap'
                   LIMIT 2""",
                (fit_ap_id, address_id),
            ).fetchall()
        if len(targets) != 1 or targets[0][0] not in {"PRIMARY", "BACKUP"}:
            raise PermissionError("native optical History target is not FIT-AP")
        return targets[0][0]

    def read_local_optical_history(self, *, fit_ap_id,address_id,from_ns,before_ns,cursor_ns=None,cursor_task=None,limit=8):
        from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import read_native_fit_ap_optical_history

        with self._admission.hold_site() as (site, root, _):
            role = self._local_optical_history_role(site, fit_ap_id, address_id)
            return read_native_fit_ap_optical_history(site,root,fit_ap_id=fit_ap_id,address_id=address_id,
                role=role,from_ns=from_ns,before_ns=before_ns,cursor_ns=cursor_ns,cursor_task=cursor_task,limit=limit,
                include_observation_location=True)

    def read_local_optical_history_raw(self, *, fit_ap_id, address_id, task_id, session_id, ac_id, receipt_sha256):
        from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import read_native_fit_ap_optical_history_raw

        with self._admission.hold_site() as (site, root, _):
            self._local_optical_history_role(site, fit_ap_id, address_id)
            return read_native_fit_ap_optical_history_raw(
                site, root, fit_ap_id=fit_ap_id, address_id=address_id, task_id=task_id,
                session_id=session_id, ac_id=ac_id, receipt_sha256=receipt_sha256,
            )

    def prepare_parent_child_target(self, *, parent_task_id, child_ref, scope, identity, request_id, admit):
        """Prepare one exact parent-owned FIT-AP optical child without dispatching it."""
        from netconsole.application.rail_transit.v2_frozen_static_scope import FrozenStaticScopeSnapshot
        from netconsole.backend.v2_product_runtime_mesh import _MAX_RETAINED, _Prepared, _TERMINAL
        from netconsole.core.v2_integer_identity import require_id
        from netconsole.repositories.v2_parent_child_journal import ParentChildIdentity
        from netconsole.storage.v2_catalog_operator_receipt import _hex
        require_id(parent_task_id)
        if type(scope) is not FrozenStaticScopeSnapshot or type(identity) is not ParentChildIdentity:
            raise TypeError("frozen parent scope and exact child identity required")
        device_id, address_id = require_id(identity.target_id), require_id(identity.address_id)
        scope_target_id = require_id(identity.scope_target_id)
        if identity.child_kind != "FIT_AP_OPTICAL":
            raise PermissionError("parent child is not an exact FIT-AP optical identity")
        if scope.site_id != str(self._admission.enrollment.site_id) or scope.address_role != identity.address_role:
            raise PermissionError("optical parent scope differs")
        if not _hex(child_ref, 64) or not _hex(request_id, 32) or not callable(admit):
            raise ValueError("parent child reference, request id, or admission callback is invalid")
        expected_role, expected_address, expected_ac_id = _resolve_parent_optical_frozen_target(
            scope, scope_target_id=scope_target_id, device_id=device_id, address_id=address_id,
            address_role=identity.address_role,
        )
        with self._lock:
            if self._stopping or request_id in self._seen_requests:
                raise PermissionError("optical parent child unavailable or duplicate")
            for item in self._prepared.values():
                owner = item.owner
                if owner.unattended_state in {"BUSY", "NOT_STARTED", "DRAIN_UNCONFIRMED"} and (
                    item.device_id == device_id or owner._runtime_binding.slot.capture.target.ac_id == expected_ac_id
                ):
                    raise RuntimeError("same optical AC or target already owns a native task")
            if len(self._prepared) >= _MAX_RETAINED:
                stale_id = next((key for key, item in self._prepared.items()
                    if item.owner.unattended_state not in {"BUSY", "NOT_STARTED", "DRAIN_UNCONFIRMED"}
                    and (snapshot := item.owner.task_snapshot())["status"] == "READ"
                    and len(snapshot["tasks"]) == 1 and snapshot["tasks"][0]["state"] in _TERMINAL), None)
                if stale_id is None:
                    raise RuntimeError("optical owner retention full")
                del self._prepared[stale_id]
            owner = self._make_owner(
                device_id, address_id, parent_child=(child_ref, admit, expected_role, expected_address, expected_ac_id),
            )
            prepared = _Prepared(request_id, owner, device_id, address_id)
            self._seen_requests.add(request_id)
            self._prepared[request_id] = prepared
            return prepared

    def dispatch_parent_child(self, prepared, *, stop_requested=lambda: False, ac_current_is_usable=None):
        """Dispatch only the exact FIT-AP owner mounted by parent-child prepare."""
        from netconsole.backend.v2_product_optical_batch import OpticalGroupTarget
        from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
        from netconsole.backend.v2_persistent_collection_admission import CatalogCollectionNotStarted, run_catalog_collection
        if self.batch is None:
            raise RuntimeError("optical parent child requires the shared collection scheduler")
        with self._lock:
            item = self._prepared.get(getattr(prepared, "request_id", None))
            if item is None or item is not prepared:
                raise PermissionError("exact prepared FIT-AP parent child required")
        request_id, device_id, address_id, owner = item.request_id, item.device_id, item.address_id, item.owner
        target_binding=owner._runtime_binding.slot.capture.target
        target=OpticalGroupTarget(str(device_id),str(address_id),str(target_binding.ac_id),target_binding.role,owner._runtime_binding.slot.target.approved_address)
        store=ProductSshCredentialStore(self._admission)
        key,_=self.batch._credential_key(store,target)
        scheduler = self.batch.scheduler
        site_id = self._admission.enrollment.site_id
        device_key = f"{site_id}:{device_id}"

        def run():
            if ac_current_is_usable is not None and not ac_current_is_usable():
                owner.reject_before_dispatch("parent_ac_current_changed_before_dispatch")
                return False
            try:
                if self.batch._credential_key(store, target)[0] != key:
                    raise OpticalBatchScopeChanged("optical credential scope changed before dispatch")
                config = store.resolve(device_id, address_id, expected_scope=key)
                if config is None:
                    raise PermissionError("saved optical credential unavailable before dispatch")
            except OpticalBatchScopeChanged:
                owner.reject_before_dispatch("target_changed_before_dispatch")
                return False
            except PermissionError:
                owner.reject_before_dispatch("saved_credential_unavailable_before_dispatch")
                return False
            try:
                self.provide(request_id, owner.pending.scope, config.port, config.username, config.password)
            finally:
                del config
            try:
                return self.run(device_id,address_id,dispatch_id=request_id)
            except NativeFitApOpticalDeferred:
                return True
            except HostFitApSshCloseUnconfirmed:
                return False  # The parent reads the exact pending drain below.
            finally:
                if owner._drain_stack is not None:
                    scheduler.park_device(device_key, owner)

        try:
            run_catalog_collection(
                scheduler, operation=self.operation, site_id=site_id, device_id=device_id,
                lease_active=lambda: self.batch.lease_active() and not stop_requested(),
                run=run, owner_token=owner, connection_hold_stop=owner._stop, exclusive=False,
                dependency_keys=(f"{site_id}:{target_binding.ac_id}",),
                native_ssh=True,
            )
        except CatalogCollectionNotStarted:
            owner.request_shutdown()
        evidence = self._parent_child_evidence(owner)
        admission = owner._runtime_binding.admission
        if (evidence.task_id, evidence.session_id, evidence.device_id, evidence.address_id, evidence.role) != (
            admission.task_id, admission.session_id, device_id, address_id, owner._runtime_binding.slot.capture.target.role
        ):
            raise PermissionError("optical parent child terminal evidence changed")
        return evidence

    def cancel_parent_child(self, task_id, session_id):
        item = self._parent_child_owner(task_id, session_id)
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

    def read_parent_child(self, task_id, session_id):
        try:
            item = self._parent_child_owner(task_id, session_id)
        except PermissionError:
            return self._read_persisted_parent_child(task_id, session_id)
        owner = item.owner
        if owner._runtime_binding.admission.session_id != session_id:
            raise PermissionError("exact FIT-AP parent child session required")
        return self._parent_child_evidence(owner)

    def cancel_unstarted_parent_child(self, task_id, session_id):
        try:
            item = self._parent_child_owner(task_id, session_id)
        except PermissionError:
            # With no current native owner, a persisted ADMITTED row alone
            # does not prove that the owner can be safely terminalized.
            with self._admission.hold_site() as (site, _, __):
                task = read_collection_task(site, task_id)
                if task is None or (task.session_id, task.operation) != (session_id, self.operation):
                    raise PermissionError("exact persisted FIT-AP parent child required")
            return ParentChildUnresolved(task_id, session_id, task.state, "owner absent; cancellation drain unconfirmed")
        owner = item.owner
        with self._admission.hold_site() as (site, _, __):
            task = read_collection_task(site, task_id)
            if task is None or (task.session_id, task.operation, task.state) != (session_id, self.operation, "ADMITTED"):
                raise PermissionError("optical parent child is no longer an exact unstarted admission")
        owner.request_shutdown()
        return self.read_parent_child(task_id, session_id)

    def _parent_child_evidence(self, owner):
        admission = owner._runtime_binding.admission
        if owner.unattended_state == "DRAIN_UNCONFIRMED":
            if owner._drain_expected is None:
                raise PermissionError("exact FIT-AP optical drain task unavailable")
            return self._read_persisted_parent_child(
                admission.task_id, admission.session_id, expected_drain=owner._drain_expected,
            )
        if owner._readback is None and owner.shutdown_drained:
            return self._read_persisted_parent_child(admission.task_id, admission.session_id)
        proof = owner.read_collection_evidence(owner.last_task_id)
        row = proof.item
        refs = ()
        if row.raw_receipt_sha256 is not None:
            with self._admission.hold_site() as (site, _, __):
                from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence
                indexed, payload, receipt = read_collection_raw_evidence(site, row.task_id)
                if (indexed, payload) != (row, proof.payload):
                    raise PermissionError("optical parent child Raw differs from exact Owner readback")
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

    def _read_persisted_parent_child(self, task_id, session_id, *, expected_drain=None):
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence

        with self._admission.hold_site() as (site, root, _), site.transaction_guard():
            task = read_collection_task(site, task_id)
            row = read_collection_history_task(site, task_id)
            if task is None or (task.session_id, task.operation) != (session_id, self.operation):
                raise PermissionError("exact persisted FIT-AP parent child required")
            if row is None:
                return ParentChildUnresolved(task_id, session_id, task.state, "terminal History evidence unavailable")
            terminal_state = {
                "OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY",
                "CANCELLED": "CANCELLED", "FAILED": "FAILED",
                "DRAIN_UNCONFIRMED": "DRAIN_UNCONFIRMED",
            }.get(row.outcome)
            if (
                terminal_state is None
                or (task.task_id, task.session_id, task.operation, task.state, task.outcome, task.fact_count,
                    task.completed_at_ns)
                != (row.task_id, row.session_id, row.operation, terminal_state, row.outcome, row.fact_count,
                    row.observed_at_ns)
                or row.operation != self.operation
            ):
                raise PermissionError("persisted FIT-AP parent child Tasks and History evidence differs")
            if expected_drain is not None and row != expected_drain:
                raise ValueError("optical parent child drain differs from original Owner evidence")
            validate_collection_history_tasks_binding(site, (row,))
            if row.outcome == "DRAIN_UNCONFIRMED" and row.fact_count is not None:
                raise ValueError("unconfirmed FIT-AP optical drain cannot claim Facts")
            refs = ()
            if row.raw_receipt_sha256 is not None:
                if row.outcome != "DRAIN_UNCONFIRMED":
                    exact = _read_completed_raw_binding(
                        site, operation=self.operation, locator=row.raw_locator, source_id=row.source_id,
                        generation_id=row.generation_id, device_id=row.device_id, address_id=row.address_id,
                        role=row.role, fact_count=row.fact_count, receipt_sha256=row.raw_receipt_sha256,
                        allow_raw_only=row.outcome == "RAW_ONLY",
                        allow_failed_optical=row.outcome == "FAILED",
                    )
                    if exact != row:
                        raise PermissionError("persisted FIT-AP parent child Raw binding differs")
                if row.outcome in {"DRAIN_UNCONFIRMED", "FAILED"}:
                    _, _, captured_at, payload, receipt = _read_verified_native_optical_pair(site, root, row)
                    if captured_at > row.observed_at_ns:
                        raise ValueError("optical parent child capture time follows its durable completion time")
                else:
                    _, payload, receipt = read_collection_raw_evidence(site, task_id)
                refs = (
                    {"kind": "raw_payload", "id": str(row.raw_file_id), "sha256": sha256(payload).hexdigest()},
                    {"kind": "raw_receipt", "id": str(row.receipt_file_id), "sha256": sha256(receipt).hexdigest()},
                )
        return ParentChildEvidence(
            row.task_id, row.session_id, row.operation, row.source_id, row.generation_id,
            row.device_id, row.address_id, row.role, row.outcome, row.fact_count,
            row.raw_receipt_sha256, refs,
        )

    def _parent_child_owner(self, task_id, session_id):
        with self._lock:
            matches = [item for item in self._prepared.values() if (
                item.owner._runtime_binding.admission.task_id, item.owner._runtime_binding.admission.session_id
            ) == (task_id, session_id)]
        if len(matches) != 1:
            raise PermissionError("exact current-launch optical parent child required")
        return matches[0]

    def read_current(self, *, fit_ap_id, address_id, after, limit):
        from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target

        with self._lock:
            latest = self._latest(fit_ap_id, address_id)
        if latest and latest.unattended_state in {"BUSY", "DRAIN_UNCONFIRMED"}:
            raise RuntimeError("runtime optical Current waits for confirmed drain")
        # Exact current registered device/address under the same enrolled
        # runtime root/index/guard. Reading existing observations never
        # allocates a new machine-local binding or authorizes a command.
        from netconsole.backend.v2_product_local_source import hold_profile
        from netconsole.repositories.v2_persistent_collector_source import read_local_source_identity
        runtime=self._admission
        with runtime.hold_site() as (site,root,held),site.transaction_guard():
            target=preview_runtime_target(site,fit_ap_id,address_id)
            if target.kind!="fit_ap":
                raise PermissionError("runtime optical read is not FIT-AP")
            rows,cursor=read_fit_ap_optical_current(site,fit_ap_id=fit_ap_id,address_id=address_id,after=after,limit=limit)
            if not rows:
                return rows,cursor
            with hold_profile(runtime) as (_,__,local,file_id):
                if local is None:
                    if runtime._local_profile_id is not None:
                        raise ValueError("optical Current local source profile disappeared")
                elif (local.state!="COMMITTED" or file_id!=runtime._local_profile_id
                      or not read_local_source_identity(site,local.source_id,local.generation_id,local.name)):
                    raise ValueError("optical Current local source profile differs")
                try:
                    _verify_native_optical_page(site,root,rows,fit_ap_id=fit_ap_id,address_id=address_id,target=target,local=local)
                except PermissionError as exc:
                    raise ValueError("optical Current terminal evidence unconfirmed") from exc
            return rows,cursor
