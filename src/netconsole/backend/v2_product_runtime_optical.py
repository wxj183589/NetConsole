"""Ordinary authenticated FIT-AP optical selection on the enrolled V2 site."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_fit_ap import FitApOpticalCapture, TrustedFitApTargetApproval
from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import ApprovedFitApOpticalSlot, NativeFitApOpticalDeferred
from netconsole.backend.v2_product_fit_ap_credentials import PendingFitApCredential
from netconsole.backend.v2_product_fit_ap_optical_approval import ProductFitApOpticalOwner
from netconsole.backend.v2_product_runtime_mesh import ProductRuntimeFiniteCoordinator
from netconsole.backend.v2_persistent_collection_admission import catalog_collection_job_id
from netconsole.core.v2_integer_identity import SourceDeviceKey, encode_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, admit_collection_task, finish_collection_task, read_collection_task,
)
from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest, _read_current_fit_ap_address
from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current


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

    def _admit_task(self, site, grant):
        if grant != self._runtime_binding:
            raise PermissionError("runtime optical binding changed")
        current = read_collection_task(site, grant.admission.task_id)
        if current is None or (current.session_id, current.operation, current.state) != (
            grant.admission.session_id, "FIT_AP_OPTICAL", "ADMITTED",
        ):
            raise PermissionError("runtime optical task is not the exact prepared admission")
        if _read_current_fit_ap_address(site, grant.slot.capture.target) != grant.slot.target.approved_address:
            finish_collection_task(
                site, grant.admission, outcome="FAILED", error_code="target_changed_before_dispatch",
            )
            self._used = True
            self.pending.discard()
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

    batch = None

    def attach_batch(self, scheduler, lease_active):
        from netconsole.backend.v2_product_optical_batch import ProductOpticalBatch
        if self.batch is not None:
            raise RuntimeError("optical batch already attached")
        self.batch = ProductOpticalBatch(self,scheduler,lease_active)

    def _control_row(self,item,scheduler,site):
        owner=item.owner;a=owner._runtime_binding.admission
        task=read_collection_task(site,a.task_id)
        if task is None or (task.session_id,task.operation)!=(a.session_id,"FIT_AP_OPTICAL"):
            raise PermissionError("exact optical persisted task unavailable")
        key=catalog_collection_job_id(self.operation,a.site_id,item.device_id)
        active=scheduler.owns_job(key,owner) or self.batch is not None and self.batch.owns_active_dispatch(item.request_id)
        return {"task_id":encode_id(task.task_id),"session_id":encode_id(task.session_id),"operation":task.operation,"state":task.state,
                "outcome":task.outcome,"fact_count":task.fact_count,"individual_cancel_available":active or task.state in {"ADMITTED","DISPATCH_CLAIMED","RUNNING","DRAIN_UNCONFIRMED"}}

    def control_tasks(self,scheduler):
        with self._lock:items=tuple(self._prepared.values())
        if not items:return []
        rows=[]
        try:
            with self._admission.hold_site() as (site,_,__):
                for item in items:
                    try:rows.append(self._control_row(item,scheduler,site))
                    except (OSError,RuntimeError,ValueError,DatabaseError):continue
        except (OSError,RuntimeError,ValueError,DatabaseError):pass
        return rows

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
            if self.batch is None or self._stopping or self._blocked_previous():
                raise PermissionError("optical batch unavailable or prior owner not drained")
            self.batch.start(request_id,targets)

    def prepare(self, device_id, address_id, request_id):
        with self._lock:
            if self.batch is not None and (self.batch.busy or self.batch.snapshot()["status"] == "drain_unconfirmed"):
                raise RuntimeError("optical batch owns finite dispatch")
            if self._blocked_previous():
                raise RuntimeError("optical owner not drained")
            return super().prepare(device_id,address_id,request_id)

    def prepare_batch_target(self, device_id,address_id,request_id,expected_ac_id):
        from netconsole.backend.v2_product_runtime_mesh import _MAX_RETAINED, _Prepared, _TERMINAL
        from netconsole.storage.v2_catalog_operator_receipt import _hex
        from netconsole.core.v2_integer_identity import require_id
        require_id(device_id);require_id(address_id);require_id(expected_ac_id)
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
            owner = self._make_owner(device_id,address_id)
            self._prepared[request_id] = _Prepared(request_id,owner,device_id,address_id)
            if owner._runtime_binding.slot.capture.target.ac_id != expected_ac_id:
                owner.request_shutdown()
                raise PermissionError("optical controller changed before native admission")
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
            request=owner._runtime_binding.slot.capture.target
            with self._admission.hold_site() as (site,_,__):
                item,payload,receipt=read_collection_raw_evidence(site,owner.last_task_id)
                if (item,payload)!=(proof.item,proof.payload):
                    raise PermissionError("optical batch Raw evidence changed")
                stamp=json.loads(receipt)["observed_at_ns"]
                rows=tuple((request.fit_ap_id,request.address_id,row["optical_interface_normalized"],
                            request.ac_id,request.target.source_id,request.target.generation_id,stamp,
                            _power(row["rx_power"]),_power(row["tx_power"]),item.raw_receipt_sha256)
                           for row in _fit_ap_optical_rows(payload))
                if len(rows) != item.fact_count:
                    raise PermissionError("optical batch Current count differs")
                verify_optical_current_rows(site,rows)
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
            if owner.unattended_state=="DRAIN_UNCONFIRMED" and not owner.confirm_drain():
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
            owner=self._get(dispatch,device_id,address_id).owner
        if owner is None or (self.batch is not None and self.batch.owns_parked_owner(owner)):
            return False
        return self.recover_parked_owner(owner,scheduler,device_id)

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
        return (self.batch is None or not self.batch.busy) and super().shutdown_drained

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
                """SELECT address_id,role FROM management_addresses WHERE device_id=?
                   ORDER BY CASE role WHEN 'PRIMARY' THEN 0 ELSE 1 END,address_id LIMIT 3""",
                (controller_id,),
            ).fetchall()
            if not addresses or len(addresses) > 2 or len({role for _,role in addresses}) != len(addresses):
                raise PermissionError("runtime optical controller local binding cannot be safely allocated")
            return controller_id, None, addresses[0][0]

    def _make_owner(self, device_id: int, address_id: int, *, parent_child=None):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw

        runtime = self._admission
        p = runtime.pins
        # Runtime admission owns exact local source allocation; no renderer or
        # per-operation file supplies a source/generation or controller ID.
        preview = runtime.preview_target(device_id, address_id)
        if preview.kind != "fit_ap":
            raise PermissionError("runtime optical target is not FIT-AP")
        ap = runtime.allocate_target(device_id, address_id, "FIT_AP_OPTICAL")
        if ap.kind != preview.kind or (ap.address, ap.role) != (preview.address, preview.role):
            raise PermissionError("runtime optical selected address changed during binding")
        with runtime.hold_site() as (site, _, __):
            controller_id, controller_local, controller_address = self._controller_identity(site, ap)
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
            if _read_current_fit_ap_address(site, target) != ap.address:
                raise PermissionError("runtime optical Static relation changed")
            approved = TrustedFitApTargetApproval(p.reservation, target, ap.address)
            if parent_child is None:
                admitted = admit_collection_task(
                    site, operation=self.operation, session_id=None, source_id=ap.source_id,
                    generation_id=ap.generation_id, device_id=ap.device_id, address_id=ap.address_id, role=ap.role,
                )
            else:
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

    def dispatch_parent_child(self, prepared):
        """Dispatch only the exact FIT-AP owner mounted by parent-child prepare."""
        from netconsole.backend.v2_product_optical_batch import OpticalGroupTarget
        from netconsole.backend.v2_product_ssh_credentials import ProductSshCredentialStore
        from netconsole.backend.v2_persistent_collection_admission import _QUEUE_START_SECONDS, _RAW_LIMIT, catalog_collection_job_id
        from netconsole.core.v2_collection_scheduler import ScheduleAdmission
        from time import monotonic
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
        config=store.resolve(device_id,address_id,expected_scope=key)
        if config is None or not self.batch.lease_active():
            raise PermissionError("optical parent child credential or lease unavailable")
        deadline=monotonic()+_QUEUE_START_SECONDS
        def run(stop):
            if stop.is_set() or monotonic()>=deadline or not self.batch.lease_active():
                return False
            self.provide(request_id,owner.pending.scope,config.port,config.username,config.password)
            try:
                return self.run(device_id,address_id,dispatch_id=request_id)
            except NativeFitApOpticalDeferred:
                return True
        admission,future=self.batch.scheduler.submit(catalog_collection_job_id(self.operation,self._admission.enrollment.site_id,device_id),
            f"{self._admission.enrollment.site_id}:{device_id}",run,estimated_raw_bytes=_RAW_LIMIT,
            dependency_keys=(f"{self._admission.enrollment.site_id}:{target_binding.ac_id}",),owner_token=owner)
        if admission!=ScheduleAdmission.ACCEPTED or future is None:
            raise RuntimeError("optical parent child scheduler admission rejected")
        future.result(timeout=_QUEUE_START_SECONDS+120)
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
            with self._admission.hold_site() as (site, _, __):
                task = read_collection_task(site, admission.task_id)
            if task is None or (task.session_id, task.operation, task.state, task.outcome) != (
                admission.session_id, admission.operation, "DRAIN_UNCONFIRMED", "DRAIN_UNCONFIRMED",
            ):
                raise PermissionError("exact FIT-AP optical drain task unavailable")
            return ParentChildEvidence(
                task.task_id, task.session_id, task.operation, admission.source_id, admission.generation_id,
                admission.device_id, admission.address_id, admission.role, "DRAIN_UNCONFIRMED", None, None, (),
            )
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
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
        with self._admission.hold_site() as (site, _, __):
            task = read_collection_task(site, task_id)
            row = read_collection_history_task(site, task_id)
            if task is None or (task.session_id, task.operation) != (session_id, self.operation):
                raise PermissionError("exact persisted FIT-AP parent child required")
            if row is None:
                return ParentChildUnresolved(task_id, session_id, task.state, "terminal History evidence unavailable")
            terminal_state = {
                "OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY",
                "CANCELLED": "CANCELLED", "FAILED": "FAILED",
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
            refs = ()
            if row.raw_receipt_sha256 is not None:
                from netconsole.repositories.v2_persistent_collection_tasks import (
                    _read_completed_raw_binding, read_collection_raw_evidence,
                )
                exact = _read_completed_raw_binding(
                    site, operation=self.operation, locator=row.raw_locator, source_id=row.source_id,
                    generation_id=row.generation_id, device_id=row.device_id, address_id=row.address_id,
                    role=row.role, fact_count=row.fact_count, receipt_sha256=row.raw_receipt_sha256,
                    allow_raw_only=row.outcome == "RAW_ONLY",
                )
                if exact != row:
                    raise PermissionError("persisted FIT-AP parent child Raw binding differs")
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
        with self._admission.hold_site() as (site, _, __):
            target = preview_runtime_target(site, fit_ap_id, address_id)
            if target.kind != "fit_ap":
                raise PermissionError("runtime optical read is not FIT-AP")
            return read_fit_ap_optical_current(site, fit_ap_id=fit_ap_id, address_id=address_id, after=after, limit=limit)
