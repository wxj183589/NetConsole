"""Ordinary authenticated product runtime MR/AC finite collection.

A parent-owned runtime admission resolves native target identity, allocates
Tasks and the original Raw pair and supplies a one-shot credential scope.
No operator grant file, renderer-supplied source or caller-supplied task is
accepted here. Existing finite owners retain the same durable claim, Raw-first
dispatch, exact task completion and cancellation behaviour.
"""
from collections import OrderedDict
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from sqlite3 import DatabaseError, OperationalError, SQLITE_BUSY, SQLITE_LOCKED
from threading import RLock
from time import time_ns

from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import (
    AcMeshProjection, AcMeshSlot, retry_closed_ac_mesh_index,
)
from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import (
    ApprovedMrMeshProjection, ApprovedMrMeshRawSlot, _held_verified_mr_raw, _pin_approved_mr_raw_pair,
    mr_command_contract, retry_closed_mr_mesh_index,
)
from netconsole.backend.v2_product_finite_collection_readback import read_exact_finite_collection
from netconsole.backend.v2_product_ac_mesh_approval import PendingAcMeshCredential, ProductAcMeshOwner
from netconsole.backend.v2_product_ac_mesh_dispatch import AcMeshDispatchBinding, AcMeshDispatchUnconfirmed
from netconsole.backend.v2_product_runtime_ac_mesh_recovery import ac_mesh_runtime_scope_digest
from netconsole.backend.v2_product_runtime_ssh_drain import RuntimeFiniteSshDrainOwner, RuntimeFiniteSshDrainCoordinator, BoundedSwitchPreparations
from netconsole.backend.v2_product_mr_mesh_approval import PendingMrMeshCredential, ProductMrMeshOwner
from netconsole.backend.v2_product_mr_mesh_dispatch import (
    MrMeshDispatchBinding, MrMeshDispatchDeferred, MrMeshDispatchUnconfirmed,
)
from netconsole.core.v2_collection_resources import ResourceBudget
from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id, encode_id
from netconsole.repositories.v2_persistent_ac_mesh_link import IntegerAcMeshTarget, _qualify as qualify_ac, read_exact_ac_mesh_task
from netconsole.repositories.v2_ac_mesh_runtime_origins import (
    AcMeshRuntimeOrigin, _DISPATCH_DDL, _DISPATCH_TABLE, _RESIDENT_DDL, _RESIDENT_TABLE,
    _exact_origin_table, _origin_binding, _origin_schema, _proof_digest, _require_no_ac_mesh_history,
    _resident_round_digest, admit_ordinary_ac_mesh, start_ordinary_ac_mesh_dispatch,
)
from netconsole.repositories.v2_mr_runtime_dispatch_origins import (
    admit_mr_radio_cycle_round, finish_mr_radio_cycle_pre_dispatch_failure, record_mr_runtime_dispatch_origin,
)
from netconsole.repositories.v2_online_mr_sessions import admit_online_mr_round, finish_online_mr_pre_dispatch_failure
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionHistoryItem, CollectionTaskStatus, _commit_collection_finish, _prepare_collection_finish,
    _require_committed_admission, _tasks_history_transaction, admit_collection_task, finish_collection_task,
    read_collection_history_task, read_collection_task,
)
from netconsole.repositories.v2_persistent_mr_mesh_link import IntegerMrMeshTarget, _qualify as qualify_mr
from netconsole.services.online_mr.v2_native_mr_radio_statistics import (
    MR_RADIO_SCOPED_OPERATIONS, MR_RADIO_STATISTICS, SUPPORTED_AR5DRV_RADIOS,
)
from netconsole.repositories.v2_persistent_mr_mesh_link import (
    read_latest_native_mesh_history, require_mr_device_dispatch_clear, start_mr_mesh_dispatch,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex

_TERMINAL = frozenset({"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"})
_MAX_RETAINED = 64


class AcCycleRoundPreparationFailed(RuntimeError):
    """Keep the scheduler-free AC admission attached to its original cycle."""

    def __init__(self, origin, token, resident_round, cause):
        super().__init__("AC Mesh-Link cycle round preparation failed")
        self.origin, self.token, self.resident_round = origin, token, resident_round
        self.error_code, self.observed_at_ns = type(cause).__name__, time_ns()


class MrCycleRoundPreparationFailed(RuntimeError):
    """A persisted MR cycle round failed before dispatch."""

    def __init__(self, admission, *, error_code, confirmed):
        super().__init__("MR cycle round preparation failed")
        self.admission = admission
        self.error_code = error_code
        self.confirmed = confirmed


def _is_sqlite_contention(error):
    return isinstance(error, OperationalError) and (getattr(error, "sqlite_errorcode", 0) & 0xFF) in {
        SQLITE_BUSY, SQLITE_LOCKED,
    }


class _RuntimeMeshAuthority(RuntimeFiniteSshDrainOwner):
    """An in-memory binding under the already authenticated, enrolled parent."""

    def __init__(self, admission, binding, *, budget, sample):
        self._runtime_admission, self._runtime_binding = admission, binding
        self._initialize_runtime_drain()
        pending = self._pending_type(binding)
        super().__init__(admission._selection, admission._receipt, admission.launch_id,
                         credential_provider=pending, budget=budget, sample=sample)

    @property
    def _close_unconfirmed(self):
        return self._terminal_unconfirmed

    @_close_unconfirmed.setter
    def _close_unconfirmed(self,value):
        self._terminal_unconfirmed=value

    def _drain_admission(self):
        return self._admission()

    def _drain_forbidden_ids(self):
        slot=self._runtime_binding.slot
        return (slot.reservation.enrollment.approved_root_file_id,slot.reservation.guard_file_id,
                slot.static_file_id,slot.directory_id,slot.raw_file_id,slot.receipt_file_id)

    @contextmanager
    def _hold_grant(self, selection, receipt, launch_id):
        if (selection, receipt, launch_id) != (
            self._runtime_admission._selection, self._runtime_admission._receipt, self._runtime_admission.launch_id,
        ):
            raise PermissionError("native runtime Mesh-Link launch changed")
        from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target
        slot = self._runtime_binding.slot

        def require_local_source():
            with self._runtime_admission.hold_site() as (site, _, __), self._runtime_admission.hold_local_source(site) as identity:
                selected = resolve_runtime_target(
                    site, self._device_id(slot.target), slot.target.address_id,
                    source_id=identity.source_id, generation_id=identity.generation_id,
                )
                key = slot.target.source
                if (selected.source_id,selected.generation_id,selected.local_device_id,selected.role,selected.address) != (
                    key.source_id,key.generation_id,key.local_device_id,slot.target.role,slot.address,
                ):
                    raise PermissionError("runtime Mesh-Link local provenance changed")

        with self._runtime_admission.hold_identity():
            require_local_source()
            yield self._runtime_binding
            require_local_source()

    @property
    def pending(self):
        return self._credential_provider


class RuntimeMrMeshOwner(_RuntimeMeshAuthority, ProductMrMeshOwner):
    """MR-specific transport and Facts with ordinary Host-owned admission."""

    _pending_closed_index: tuple[ApprovedMrMeshProjection, str] | None = None
    _pending_closed_failure: tuple[str, str] | None = None

    def __init__(self, admission, binding, *, budget, sample, ordinary_dispatch=False):
        self._ordinary_dispatch = ordinary_dispatch
        super().__init__(admission, binding, budget=budget, sample=sample)

    def _start_dispatch(self, site, admission):
        if not self._ordinary_dispatch:
            return super()._start_dispatch(site, admission)
        slot = self._runtime_binding.slot
        launch_id = self._runtime_binding.launch_id
        start_mr_mesh_dispatch(
            site, admission, record_origin=lambda db: record_mr_runtime_dispatch_origin(db, admission, slot, launch_id),
        )
        self._used = True
        self._terminal_unconfirmed = True

    @classmethod
    def _read_task(cls, *args):
        from netconsole.repositories.v2_persistent_mr_mesh_link import read_exact_mr_mesh_task
        return read_exact_mr_mesh_task(*args, operation=cls._operation)

    @classmethod
    def _validate_scope(cls, *args, **kwargs):
        from netconsole.repositories.v2_persistent_mr_mesh_link import current_mr_mesh_scope
        return current_mr_mesh_scope(*args, operation=cls._operation, **kwargs)

    def recover_drain(self):
        if super().recover_drain():
            return True
        if not self._stop.is_set():
            return False
        # A stopped pre-dispatch owner can lack a parked SSH guard. Its
        # original admission still needs exact terminal Tasks/History proof.
        try:
            return self.cancel_unstarted_after_rejection()
        except (OSError, RuntimeError, ValueError, DatabaseError):
            return False

    def _retain_closed_terminal(self, projection, publish_error, index_error):
        cause = publish_error.__cause__
        failed_analysis = type(publish_error) is MrMeshDispatchUnconfirmed and (
            isinstance(cause, ValueError) or _is_sqlite_contention(cause)
        )
        deferred_analysis = type(publish_error) is MrMeshDispatchDeferred and cause is None
        if ((failed_analysis or deferred_analysis) and type(projection) is ApprovedMrMeshProjection
                and projection.received_ns is not None and _is_sqlite_contention(index_error)):
            self._pending_closed_index = projection, type(publish_error).__name__

    def _retain_unconfirmed_close(self, projection, index_error):
        probe = self._exit_probe
        if probe is None or not _is_sqlite_contention(index_error):
            return
        if projection is not None and (type(projection) is not ApprovedMrMeshProjection or projection.received_ns is None):
            return

        def confirm_exit_and_index():
            # The shared drain calls this probe under the original parked device lease.
            if not probe():
                return False
            with self._hold_grant(self._selection, self._receipt, self._binding.launch_id) as grant:
                if grant != self._runtime_binding:
                    return False
                if projection is None:
                    if not self._index_closed_without_raw(grant.slot):
                        return False
                else:
                    if projection.slot != grant.slot:
                        return False
                    with _held_verified_mr_raw(projection, publish=True, allow_raw_only=False) as (site, _, _, state):
                        if state != "RUNNING":
                            return False
                        self._index_unconfirmed_close(site, self._admission(), projection)
                self._exit_probe = probe
            return True

        self._exit_probe = confirm_exit_and_index

    def _retain_closed_capture_failure(self, outcome, error_code, index_error):
        if _is_sqlite_contention(index_error):
            self._pending_closed_failure = outcome, error_code

    def _hold_empty_raw_pair(self, site, root, held, slot, *, states):
        enrollment = slot.reservation.enrollment
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id, enrollment.approved_root_file_id):
            return False
        address, task = self._read_task(site, slot.target, slot.task_id, slot.session_id)
        if address != slot.address or task.state not in states:
            return False
        raw, receipt = _pin_approved_mr_raw_pair(site, root, held, slot)
        return root.api.snapshot_length(raw, 1) == root.api.snapshot_length(receipt, 1) == 0

    def _index_closed_without_raw(self, slot: ApprovedMrMeshRawSlot) -> bool:
        """Keep the original empty Raw pair pinned while retrying the close record."""
        enrollment = slot.reservation.enrollment
        with self._reserve() as site, self._pin_readback_root(enrollment.root) as root, ExitStack() as held:
            if not self._hold_empty_raw_pair(site, root, held, slot, states=("RUNNING",)):
                return False
            self._index_unconfirmed_close(site, self._admission(), None)
        return True

    def _recover_closed_failure(self, outcome, error_code):
        runtime = self._runtime_admission
        admission = self._admission()
        with (self._hold_grant(self._selection, self._receipt, self._binding.launch_id) as grant,
              runtime.hold_site() as (site, root, held), runtime.hold_local_source(site)):
            if grant != self._runtime_binding or not self._hold_empty_raw_pair(
                site, root, held, grant.slot, states=("RUNNING", outcome),
            ):
                return False
            with site.transaction_guard():
                finish_collection_task(site, admission, outcome=outcome, error_code=error_code)
                task = read_collection_task(site, admission.task_id)
                history = read_collection_history_task(site, admission.task_id)
            if history is None or task != CollectionTaskStatus(
                admission.task_id, admission.session_id, admission.operation, outcome, outcome, None, history.observed_at_ns,
            ) or history != CollectionHistoryItem(
                admission.task_id, admission.session_id, admission.site_id, admission.operation, admission.source_id,
                admission.generation_id, admission.device_id, admission.address_id, admission.role,
                history.observed_at_ns, outcome, None, None, None, None, None,
            ):
                return False
        return True

    def _recover_closed_terminal(self):
        failure = self._pending_closed_failure
        if failure is not None:
            if not self._recover_closed_failure(*failure):
                return False
            self._pending_closed_failure = None
            return True
        pending = self._pending_closed_index
        if pending is None:
            return False
        projection, error_code = pending
        with self._hold_grant(self._selection, self._receipt, self._binding.launch_id) as grant:
            if grant != self._runtime_binding or projection.slot != grant.slot:
                return False
            runtime = self._runtime_admission
            with runtime.hold_site() as (site, root, held), runtime.hold_local_source(site):
                retry_closed_mr_mesh_index(projection, operation=self._operation, error_code=error_code)
                self._remember_terminal_readback(
                    self._admission(), outcome="RAW_ONLY", count=None, receipt_sha256=projection.receipt_sha256,
                )
                readback = read_exact_finite_collection(
                    root, site, held, proof=self._readback, forbidden_ids=self._drain_forbidden_ids(),
                )
                if readback.item.observed_at_ns != projection.received_ns:
                    return False
        self._pending_closed_index = None
        return True


class RuntimeMrSwitchHistoryOwner(RuntimeMrMeshOwner):
    """Same runtime MR lifecycle, distinct exact command and operation."""
    _operation = "MR_MESH_SWITCH_HISTORY"
    _raw_domain = "mr_mesh_switch_history"


class RuntimeMrChannelBusyOwner(RuntimeMrMeshOwner):
    """One exact radio-scoped MR Channel Busy command under the native MR owner."""
    _operation = "MR_CHANNEL_BUSY"
    _raw_domain = "mr_channel_busy"


class RuntimeMrRadioStatisticsOwner(RuntimeMrMeshOwner):
    """One standalone approved ar5drv statistics capture."""
    _operation = MR_RADIO_STATISTICS
    _raw_domain = "mr_radio_statistics"


class RuntimeAcMeshOwner(_RuntimeMeshAuthority, ProductAcMeshOwner):
    """AC-specific transport and Facts with ordinary Host-owned admission."""

    _pending_closed_index: tuple[AcMeshProjection, str] | None = None

    def _start_dispatch(self, site, admission):
        binding = self._runtime_binding
        slot = binding.slot
        scope = ac_mesh_runtime_scope_digest(self._runtime_admission, slot.target, slot.address)
        start_ordinary_ac_mesh_dispatch(site, admission, slot, binding.launch_id, scope)
        self._used = True
        self._terminal_unconfirmed = True

    def _retain_closed_terminal(self, projection, publish_error, index_error):
        if (type(publish_error) is AcMeshDispatchUnconfirmed and type(projection) is AcMeshProjection
                and _is_sqlite_contention(publish_error.__cause__) and _is_sqlite_contention(index_error)):
            self._pending_closed_index = projection, type(publish_error).__name__

    def _recover_closed_terminal(self):
        pending = self._pending_closed_index
        if pending is None:
            return False
        projection, error_code = pending
        with self._hold_grant(self._selection, self._receipt, self._binding.launch_id) as grant:
            if grant != self._runtime_binding or projection.slot != grant.slot:
                return False
            runtime = self._runtime_admission
            with runtime.hold_site() as (site, root, held), runtime.hold_local_source(site):
                retry_closed_ac_mesh_index(projection, error_code=error_code)
                self._remember_terminal_readback(
                    self._admission(), outcome="RAW_ONLY", count=None, receipt_sha256=projection.receipt_sha256,
                )
                readback = read_exact_finite_collection(
                    root, site, held, proof=self._readback, forbidden_ids=self._drain_forbidden_ids(),
                )
                if readback.item.observed_at_ns != projection.received_ns:
                    return False
        self._pending_closed_index = None
        return True


@dataclass(frozen=True, slots=True)
class _Prepared:
    request_id: str
    owner: object
    device_id: int
    address_id: int


class ProductRuntimeFiniteCoordinator:
    """Bounded one-shot private finite task lifecycle shared by native runtime collectors."""

    operations = frozenset()

    def __init__(self, admission, operation: str, *, budget, sample):
        from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
        if type(admission) is not ProductRuntimeAdmission or operation not in self.operations:
            raise PermissionError("native runtime Mesh-Link owner requires exact parent admission")
        if type(budget) is not ResourceBudget or not callable(sample):
            raise ValueError("native runtime Mesh-Link requires shared resource evidence")
        self._admission, self.operation = admission, operation
        self._budget, self._sample = budget, sample
        self._lock = RLock()
        self._prepared: OrderedDict[str, _Prepared] = OrderedDict()
        self._stopping = False
        self._seen_requests: set[str] = set()

    @property
    def live_static_enrollment(self):
        return self._admission.live_static_enrollment

    def matches(self, enrollment, launch_id):
        return self._admission.matches(enrollment, launch_id)

    def _get(self, request_id: str, device_id=None, address_id=None) -> _Prepared:
        if not _hex(request_id, 32):
            raise PermissionError("runtime Mesh-Link requires exact private dispatch identity")
        prepared = self._prepared.get(request_id)
        if prepared is None or (device_id is not None and (device_id,address_id) != (prepared.device_id,prepared.address_id)):
            raise PermissionError("runtime Mesh-Link selection differs from prepared task")
        return prepared

    def _make_owner(self, device_id: int, address_id: int):
        raise NotImplementedError("concrete runtime finite owner required")

    def _check_preparation(self, device_id: int):
        previous = self._latest()
        if previous is not None:
            snapshot = previous.task_snapshot()
            if (snapshot["status"] != "READ" or len(snapshot["tasks"]) != 1
                or snapshot["tasks"][0]["state"] not in _TERMINAL
                or previous.unattended_state in {"BUSY", "DRAIN_UNCONFIRMED", "NOT_STARTED"}):
                raise RuntimeError("runtime Mesh-Link prior command is not terminal")

    def _retain_prepared(self):
        if len(self._prepared) >= _MAX_RETAINED:
            self._prepared.popitem(last=False)

    def prepare(self, device_id: int, address_id: int, request_id: str, *, radio=None, online_session=None,
                expected_target=None, resident_ac_round=None, radio_cycle_round=None, ac_cycle_token=None) -> dict:
        """Private parent-only prepare. No device connection or credential yet."""
        require_id(device_id); require_id(address_id)
        if not _hex(request_id, 32):
            raise PermissionError("runtime Mesh-Link request ID invalid")
        with self._lock:
            if self._stopping or request_id in self._seen_requests:
                raise PermissionError("runtime Mesh-Link owner stopping or duplicate private request")
            self._check_preparation(device_id)
            # Retain replay tokens for the launch; a private parent request ID
            # never becomes an internal business identity. Reserve its use
            # before any allocation that might fail after consuming IDs.
            self._seen_requests.add(request_id)
            options = {}
            if radio is not None:
                options["radio"] = radio
            if online_session is not None:
                options["online_session"] = online_session
            if expected_target is not None:
                options["expected_target"] = expected_target
            if self.operation == "AC_MESH_LINK":
                options["request_sha256"] = sha256(request_id.encode("ascii")).hexdigest()
                if resident_ac_round is not None:
                    options["resident_ac_round"] = resident_ac_round
                if ac_cycle_token is not None:
                    options["ac_cycle_token"] = ac_cycle_token
            elif resident_ac_round is not None:
                raise PermissionError("resident AC Mesh-Link round requires its native owner")
            if radio_cycle_round is not None:
                if self.operation != MR_RADIO_STATISTICS:
                    raise PermissionError("MR radio cycle round requires its native owner")
                options["radio_cycle_round"] = radio_cycle_round
            owner = self._make_owner(device_id, address_id, **options)
            self._retain_prepared()
            self._prepared[request_id] = _Prepared(request_id, owner, device_id, address_id)
            return owner.pending.scope

    def has_request(self, request_id: str) -> bool:
        with self._lock:
            return request_id in self._seen_requests

    def provide(self, request_id, scope, port, username, password):
        with self._lock:
            if self._stopping:
                raise PermissionError("runtime Mesh-Link owner stopping")
            item = self._get(request_id)
            self._admission.require_current()
            if not item.owner.accepts_pending_credential(item.owner._runtime_binding, item.owner.pending):
                raise PermissionError("runtime Mesh-Link credential scope changed")
            item.owner.pending.supply(scope, port, username, password, request_id)

    def run(self, device_id: int, address_id: int, *, dispatch_id: str) -> dict:
        """Called only through the actual shared authenticated Catalog scheduler."""
        require_id(device_id); require_id(address_id)
        with self._lock:
            if self._stopping:
                raise PermissionError("runtime Mesh-Link owner stopping")
            owner = self._get(dispatch_id, device_id, address_id).owner
        return owner.run(dispatch_id=dispatch_id)

    def cancel(self, request_id: str) -> bool:
        with self._lock:
            owner = self._get(request_id).owner
        owner.request_shutdown()
        return owner.shutdown_drained

    def request_shutdown(self):
        with self._lock:
            self._stopping = True
            for item in self._prepared.values():
                item.owner.request_shutdown()

    @property
    def shutdown_drained(self):
        with self._lock:
            return self._stopping and all(item.owner.shutdown_drained for item in self._prepared.values())

    @property
    def unattended_state(self):
        with self._lock:
            states = [item.owner.unattended_state for item in self._prepared.values()]
            if "BUSY" in states:
                return "BUSY"
            if "DRAIN_UNCONFIRMED" in states:
                return "DRAIN_UNCONFIRMED"
            return "ATTEMPTED" if states else "NOT_STARTED"

    def current_target(self):
        with self._lock:
            latest = next(reversed(self._prepared.values()), None)
            return (latest.device_id,latest.address_id) if latest else None

    def _latest(self, device_id=None, address_id=None):
        return next((item.owner for item in reversed(self._prepared.values()) if device_id is None
                     or (item.device_id,item.address_id) == (device_id,address_id)), None)

    def task_snapshot(self):
        with self._lock:
            latest = self._latest()
        return latest.task_snapshot() if latest else None

    def owns_task(self, task_id: int) -> bool:
        with self._lock:
            return any(item.owner.last_task_id == task_id for item in self._prepared.values())

    def latest_task_id(self, device_id: int, address_id: int):
        with self._lock:
            owner = self._latest(device_id, address_id)
        return owner.last_task_id if owner else None

    def read_collection_evidence(self, task_id: int):
        with self._lock:
            matches = [item.owner for item in self._prepared.values() if item.owner.last_task_id == task_id]
        if len(matches) != 1:
            raise PermissionError("runtime Mesh-Link task is not current-launch owned")
        return matches[0].read_collection_evidence(task_id)

class ProductRuntimeMeshCoordinator(BoundedSwitchPreparations, RuntimeFiniteSshDrainCoordinator, ProductRuntimeFiniteCoordinator):
    """Concrete AC/MR intake; all other finite collectors use separate native policies."""

    operations = frozenset({"AC_MESH_LINK", "MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", *MR_RADIO_SCOPED_OPERATIONS})

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self._cycle_reservations={}
        self.cycle=None

    def reserve_cycle(self,token,device_id):
        self.reserve_cycles(((token,device_id),))

    def reserve_cycles(self,entries):
        entries=tuple(entries)
        devices={require_id(device) for _,device in entries}
        limit = 1 if self.operation in MR_RADIO_SCOPED_OPERATIONS else 2
        if not 1<=len(entries)<=limit or len(devices)!=len(entries) or len({token for token,_ in entries})!=len(entries):
            raise ValueError("distinct bounded Mesh-Link cycle devices required")
        with self._lock:
            if self.operation not in {"AC_MESH_LINK", "MR_MESH_LINK", *MR_RADIO_SCOPED_OPERATIONS} or self._stopping or self._cycle_reservations:
                raise PermissionError("runtime Mesh-Link cycle already owned or unsupported")
            for device in devices:self._check_preparation(device)
            live={self._prepared[k].device_id for k in self._unresolved_preparations}
            if live&devices or len(live|devices)>2:
                raise RuntimeError("runtime Mesh-Link cycle group budget occupied")
            if self.operation != "AC_MESH_LINK":
                with self._admission.hold_site() as (site, _, __), self._admission.hold_local_source(site) as identity:
                    for device in devices:
                        require_mr_device_dispatch_clear(
                            site, source_id=identity.source_id, generation_id=identity.generation_id, device_id=device,
                        )
            self._cycle_reservations=dict(entries)

    def release_cycle(self,token):
        with self._lock:
            if token not in self._cycle_reservations:
                raise PermissionError("runtime Mesh-Link cycle ownership differs")
            del self._cycle_reservations[token]

    def prepare(self, device_id, address_id, request_id, *, radio=None):
        with self._lock:
            if self.operation == "MR_MESH_SWITCH_HISTORY":
                if radio is not None:
                    raise ValueError("MR switch-history does not accept a radio selector")
                return RuntimeFiniteSshDrainCoordinator.prepare(self,device_id,address_id,request_id)
            if self.operation in MR_RADIO_SCOPED_OPERATIONS:
                if type(radio) is not int or radio not in SUPPORTED_AR5DRV_RADIOS:
                    raise ValueError("native MR command requires an exact approved radio selector")
            elif radio is not None:
                raise ValueError("radio selector is reserved for radio-scoped MR commands")
            reserved=set(self._cycle_reservations.values())
            if device_id in reserved or (reserved and self.operation in MR_RADIO_SCOPED_OPERATIONS):
                raise PermissionError("runtime Mesh-Link cycle owns this device")
            if reserved:
                live={self._prepared[key].device_id for key in self._unresolved_preparations if self._is_live(self._prepared[key])}
                if len(reserved|live|{device_id})>2:
                    raise RuntimeError("runtime Mesh-Link unrelated preparation budget occupied")
            if self.operation in MR_RADIO_SCOPED_OPERATIONS:
                return ProductRuntimeFiniteCoordinator.prepare(self,device_id,address_id,request_id,radio=radio)
            return super().prepare(device_id,address_id,request_id)

    def prepare_cycle(self,token,device_id,address_id,request_id,*,radio=None,online_session=None,resident_ac_round=None,
                      radio_cycle_round=None):
        with self._lock:
            if self._cycle_reservations.get(token)!=device_id:
                raise PermissionError("runtime Mesh-Link cycle device ownership differs")
            if online_session is not None and self.operation != "MR_MESH_LINK":
                raise PermissionError("Online MR rounds require the MR Mesh-Link owner")
            if resident_ac_round is not None and self.operation != "AC_MESH_LINK":
                raise PermissionError("resident AC Mesh-Link rounds require the AC Mesh-Link owner")
            if (radio_cycle_round is not None) != (self.operation == MR_RADIO_STATISTICS):
                raise PermissionError("MR radio statistics requires its exact cycle round selection")
            if self.operation in MR_RADIO_SCOPED_OPERATIONS:
                if type(radio) is not int or radio not in SUPPORTED_AR5DRV_RADIOS:
                    raise ValueError("MR cycle requires an exact radio selector")
                scope = ProductRuntimeFiniteCoordinator.prepare(
                    self, device_id, address_id, request_id, radio=radio, radio_cycle_round=radio_cycle_round,
                )
            else:
                if radio is not None:
                    raise ValueError("radio selector requires a radio-scoped MR cycle")
                options = {"ac_cycle_token": token} if self.operation == "AC_MESH_LINK" else {}
                scope = super().prepare(device_id,address_id,request_id,online_session=online_session,
                                        resident_ac_round=resident_ac_round, **options)
            return scope,self._get(request_id,device_id,address_id).owner

    def require_prepared_radio(self, device_id, address_id, dispatch_id, radio):
        owner = self.exact_dispatch_owner(device_id, address_id, dispatch_id)
        if (self.operation not in MR_RADIO_SCOPED_OPERATIONS or owner._operation != self.operation
                or owner._runtime_binding.slot.radio != radio):
            raise PermissionError("runtime MR radio differs from the prepared task")

    def request_shutdown(self):
        with self._lock:
            self._stopping=True
        if self.cycle is not None:
            self.cycle.stop()
        super().request_shutdown()

    @property
    def shutdown_drained(self):
        return (self.cycle is None or self.cycle.shutdown_drained) and super().shutdown_drained

    @property
    def unattended_state(self):
        state=super().unattended_state
        if self.cycle is not None and self.cycle.active and state not in {"BUSY","DRAIN_UNCONFIRMED"}:
            return "OWNED"
        return state

    def _check_preparation(self, device_id):
        if self.operation in {"MR_MESH_SWITCH_HISTORY", *MR_RADIO_SCOPED_OPERATIONS}:
            return ProductRuntimeFiniteCoordinator._check_preparation(self,device_id)
        return super()._check_preparation(device_id)

    def _retain_prepared(self):
        if self.operation in {"MR_MESH_SWITCH_HISTORY", *MR_RADIO_SCOPED_OPERATIONS}:
            return ProductRuntimeFiniteCoordinator._retain_prepared(self)
        return super()._retain_prepared()

    def control_tasks(self,scheduler):
        """Exact per-target controls for the two native MR/AC batch preparations."""
        from sqlite3 import DatabaseError
        rows=[]
        for item in self._current_switch_items():
            try:
                slot=item.owner._runtime_binding.slot
                row=self._control_status(item,scheduler)
                row.update(target={"device_id":encode_id(item.device_id),"address_id":encode_id(item.address_id),
                                   "address":slot.address,"role":slot.target.role})
                rows.append(row)
            except (OSError,RuntimeError,ValueError,DatabaseError):
                continue
        return rows

    def _settle_mr_cycle_pre_dispatch_failure(self, site, session, admission, *, cycle_id, error_code):
        if self.operation == MR_RADIO_STATISTICS:
            finish_mr_radio_cycle_pre_dispatch_failure(
                site, admission, launch_id=self._admission.launch_id, cycle_id=cycle_id, error_code=error_code,
            )
        else:
            finish_online_mr_pre_dispatch_failure(
                site, session, admission, launch_id=self._admission.launch_id, error_code=error_code,
            )

    def retry_ac_cycle_pre_dispatch_failure(self, failure, token):
        """Settle only the current cycle's original AC admission without Raw or dispatch."""
        if type(failure) is not AcCycleRoundPreparationFailed:
            raise PermissionError("exact AC Mesh-Link preparation failure required")
        origin = failure.origin
        admitted = origin.admission
        with self._lock:
            runtime = self._admission
            if (self.operation != "AC_MESH_LINK" or admitted.operation != self.operation
                    or origin.launch_id != runtime.launch_id or failure.token is not token
                    or self._cycle_reservations.get(token) != admitted.device_id):
                raise PermissionError("AC Mesh-Link preparation reservation changed")
            with runtime.hold_site() as (site, _, __), runtime.hold_local_source(site) as identity:
                if (site.site_id, identity.source_id, identity.generation_id) != (
                    admitted.site_id, admitted.source_id, admitted.generation_id,
                ) or runtime.launch_id != origin.launch_id:
                    raise PermissionError("AC Mesh-Link preparation source or launch changed")
                finish = _prepare_collection_finish(
                    site, admitted, outcome="FAILED", error_code=failure.error_code,
                    observed_at_ns=failure.observed_at_ns,
                )
                with _tasks_history_transaction(site) as db:
                    _require_committed_admission(db, admitted)
                    if not _origin_schema(db) or _origin_binding(db, admitted.task_id) != (
                        admitted.session_id, origin.launch_id, origin.request_sha256, origin.proof_sha256,
                    ):
                        raise PermissionError("AC Mesh-Link preparation origin changed")
                    if failure.resident_round is not None:
                        cycle_id, address = failure.resident_round
                        if not _exact_origin_table(db, _RESIDENT_TABLE, _RESIDENT_DDL) or db.execute(
                            "SELECT cycle_id,address,proof_sha256 FROM ac_mesh_resident_rounds WHERE task_id=?",
                            (admitted.task_id,),
                        ).fetchone() != (cycle_id, address, _resident_round_digest(cycle_id, address, origin.proof_sha256)):
                            raise PermissionError("resident AC Mesh-Link preparation origin changed")
                    if _exact_origin_table(db, _DISPATCH_TABLE, _DISPATCH_DDL) and db.execute(
                        "SELECT 1 FROM ac_mesh_runtime_dispatch_proofs WHERE task_id=?", (admitted.task_id,),
                    ).fetchone() is not None:
                        raise PermissionError("AC Mesh-Link preparation already has dispatch evidence")
                    self._confirm_ac_cycle_pre_dispatch_terminal(db, site, admitted, finish)

    @staticmethod
    def _confirm_ac_cycle_pre_dispatch_terminal(db, site, admitted, finish):
        task_sql = """SELECT t.state,a.started_at_ns,a.completed_at_ns,a.outcome,a.error_code,
                             a.fact_count,a.raw_receipt_sha256,a.raw_file_id,a.receipt_file_id,a.raw_locator
                      FROM collection_admissions a JOIN tasks t USING(task_id) WHERE a.task_id=?"""
        task = (admitted.task_id,)
        state = db.execute(task_sql, task).fetchone()
        if state == ("ADMITTED",) + (None,) * 9:
            _require_no_ac_mesh_history(db, site, admitted)
            _commit_collection_finish(db, site, admitted, **finish)
            state = db.execute(task_sql, task).fetchone()
        stamp = finish["completed"]
        if state != ("FAILED", None, stamp, "FAILED", finish["error_code"]) + (None,) * 5:
            raise PermissionError("AC Mesh-Link preparation terminal Tasks differ")
        history = db.execute(
            """SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                      observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
               FROM history_db.collection_history_index WHERE task_id=? OR session_id=?""",
            (admitted.task_id, admitted.session_id),
        ).fetchall()
        if history != [(
            admitted.task_id, admitted.session_id, admitted.site_id, admitted.operation, admitted.source_id,
            admitted.generation_id, admitted.device_id, admitted.address_id, admitted.role,
            stamp, "FAILED", None, None, None, None, None,
        )] or db.execute(
            "SELECT 1 FROM history_db.ac_mesh_link_observations WHERE session_id=? LIMIT 1", (admitted.session_id,),
        ).fetchone() is not None:
            raise PermissionError("AC Mesh-Link preparation terminal History differs")

    def _fail_pre_dispatch(self, site, admitted, online_session, exc, *, radio_cycle_id=None):
        # Allocated IDs and partial Raw are never reused or overwritten. The
        # owner has not entered the scheduler and no credential was delivered.
        error_code = type(exc).__name__
        if online_session is None and radio_cycle_id is None:
            finish_collection_task(site, admitted, outcome="FAILED", error_code=error_code)
            return
        try:
            self._settle_mr_cycle_pre_dispatch_failure(
                site, online_session, admitted, cycle_id=radio_cycle_id, error_code=error_code,
            )
        except Exception as failure:
            raise MrCycleRoundPreparationFailed(admitted, error_code=error_code, confirmed=False) from failure
        raise MrCycleRoundPreparationFailed(admitted, error_code=error_code, confirmed=True) from exc

    def retry_mr_cycle_pre_dispatch_failure(self, token, session, admission, *, cycle_id, error_code):
        with self._lock:
            if (self.operation not in {"MR_MESH_LINK", MR_RADIO_STATISTICS}
                    or self._cycle_reservations.get(token) != admission.device_id):
                raise PermissionError("MR cycle preparation failure reservation differs")
            with self._admission.hold_site() as (site, _, __):
                self._settle_mr_cycle_pre_dispatch_failure(
                    site, session, admission, cycle_id=cycle_id, error_code=error_code,
                )

    def _make_owner(self, device_id: int, address_id: int, *, radio=None, online_session=None, request_sha256=None,
                    resident_ac_round=None, radio_cycle_round=None, ac_cycle_token=None):
        from netconsole.backend.v2_product_runtime_admission import provision_finite_raw
        from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target

        ac = self.operation == "AC_MESH_LINK"
        raw_domain = "ac_mesh_link" if ac else mr_command_contract(self.operation, radio)[0]
        switch = self.operation == "MR_MESH_SWITCH_HISTORY"
        channel_busy = self.operation == "MR_CHANNEL_BUSY"
        if switch:
            from netconsole.repositories.v2_config_snapshot_schema import require_mr_switch_history_schema
            with self._admission.hold_site() as (site,_,__):
                require_mr_switch_history_schema(site)
        if channel_busy:
            from netconsole.repositories.v2_config_snapshot_schema import require_channel_busy_schema
            with self._admission.hold_site() as (site,_,__):
                require_channel_busy_schema(site)
        if self.operation == MR_RADIO_STATISTICS:
            from netconsole.repositories.v2_config_snapshot_schema import require_mr_radio_statistics_schema
            with self._admission.hold_site() as (site, _, __):
                require_mr_radio_statistics_schema(site)
        p = self._admission.pins
        preview = self._admission.preview_target(device_id,address_id)
        if preview.kind != ("ac" if ac else "mr"):
            raise PermissionError("runtime Mesh-Link target has the wrong native device kind")
        if resident_ac_round is not None and (preview.role, preview.address) != resident_ac_round[1:]:
            raise PermissionError("resident AC Mesh-Link endpoint changed before allocation")
        if radio_cycle_round is not None and (preview.role, preview.address) != radio_cycle_round[2:4]:
            raise PermissionError("MR radio cycle endpoint changed before allocation")
        allocated = self._admission.allocate_target(device_id,address_id,self.operation)
        radio_cycle_id = radio_cycle_round[0] if radio_cycle_round is not None else None
        ac_origin = ac_resident_round = None
        with self._admission.hold_site() as (site, root, held), self._admission.hold_local_source(site) as identity:
            selected = resolve_runtime_target(site, device_id, address_id, source_id=identity.source_id,
                                              generation_id=identity.generation_id)
            if selected != allocated or selected.kind != preview.kind:
                raise PermissionError("runtime Mesh-Link target or local provenance changed after allocation")
            if resident_ac_round is not None and (selected.role, selected.address) != resident_ac_round[1:]:
                raise PermissionError("resident AC Mesh-Link endpoint changed before admission")
            if radio_cycle_round is not None and (selected.role, selected.address) != radio_cycle_round[2:4]:
                raise PermissionError("MR radio cycle endpoint changed before admission")
            if not ac:
                require_mr_device_dispatch_clear(
                    site, source_id=identity.source_id, generation_id=identity.generation_id, device_id=device_id,
                )
            with site.transaction_guard(), closing(site._open("history")) as db:
                (qualify_ac if ac else qualify_mr)(db, site.site_id, **({} if ac else {"operation":self.operation}))
            target = (IntegerAcMeshTarget if ac else IntegerMrMeshTarget)(
                site.site_id, SourceDeviceKey(selected.source_id, selected.generation_id, selected.local_device_id),
                selected.device_id, selected.address_id, selected.role,
            )
            if ac:
                launch_id = self._admission.launch_id
                scope_digest = ac_mesh_runtime_scope_digest(self._admission, target, selected.address)
                ac_resident_round = (resident_ac_round[0], selected.address) if resident_ac_round is not None else None
                admitted = admit_ordinary_ac_mesh(
                    site, target=target, launch_id=launch_id, request_sha256=request_sha256,
                    scope_sha256=scope_digest, resident_round=ac_resident_round,
                )
                if ac_cycle_token is not None:
                    ac_origin = AcMeshRuntimeOrigin(
                        admitted, launch_id, request_sha256,
                        _proof_digest(admitted, launch_id, request_sha256, scope_digest),
                    )
            elif radio_cycle_round is not None:
                cycle_id, round_number, _, address, period_seconds, resident_plan_sha256 = radio_cycle_round
                admitted = admit_mr_radio_cycle_round(
                    site, target=target, launch_id=self._admission.launch_id, cycle_id=cycle_id,
                    round_number=round_number, address=address, radio=radio, period_seconds=period_seconds,
                    resident_plan_sha256=resident_plan_sha256,
                )
            elif online_session is None:
                admitted = admit_collection_task(
                    site, operation=self.operation, session_id=None, source_id=selected.source_id,
                    generation_id=selected.generation_id, device_id=selected.device_id, address_id=selected.address_id,
                    role=selected.role,
                )
            else:
                if (site.site_id, selected.device_id, selected.address_id, selected.role, selected.address) != (
                    online_session.site_id, online_session.device_id, online_session.address_id,
                    online_session.role, online_session.address,
                ):
                    raise PermissionError("Online MR round target differs from the exact session")
                admitted = admit_online_mr_round(
                    site,online_session,launch_id=self._admission.launch_id,
                    source_id=selected.source_id,generation_id=selected.generation_id,
                )
            try:
                directory_id, raw_file_id, receipt_file_id = provision_finite_raw(
                    root, site, held, operation_directory=raw_domain, session_id=admitted.session_id,
                )
                slot = (AcMeshSlot if ac else ApprovedMrMeshRawSlot)(
                    p.reservation, target, selected.address, admitted.task_id, admitted.session_id, 1,
                    p.static_file_id, p.tasks_file_id, p.history_file_id, directory_id, raw_file_id, receipt_file_id,
                    **({} if ac else {"operation":self.operation, "radio":radio}),
                )
                binding = (AcMeshDispatchBinding if ac else MrMeshDispatchBinding)(slot, self._admission.launch_id)
            except BaseException as exc:
                if ac_origin is not None:
                    raise AcCycleRoundPreparationFailed(ac_origin, ac_cycle_token, ac_resident_round, exc) from exc
                self._fail_pre_dispatch(site, admitted, online_session, exc, radio_cycle_id=radio_cycle_id)
                raise
        try:
            owner_type = (RuntimeAcMeshOwner if ac else RuntimeMrChannelBusyOwner if channel_busy
                          else RuntimeMrSwitchHistoryOwner if switch else RuntimeMrRadioStatisticsOwner
                          if self.operation == MR_RADIO_STATISTICS else RuntimeMrMeshOwner)
            origin_options = ({"ordinary_dispatch": True}
                              if not ac and online_session is None else {})
            return owner_type(
                self._admission, binding, budget=self._budget, sample=self._sample, **origin_options,
            )
        except BaseException as exc:
            if ac_origin is not None:
                raise AcCycleRoundPreparationFailed(ac_origin, ac_cycle_token, ac_resident_round, exc) from exc
            with self._admission.hold_site() as (site, _, __):
                self._fail_pre_dispatch(site, admitted, online_session, exc, radio_cycle_id=radio_cycle_id)
            raise

    def read_current_observation(self, device_id:int, address_id:int):
        """Return current-launch Task state separately from the last verified device observation."""
        if self.operation != "AC_MESH_LINK":
            raise PermissionError("not an AC Mesh-Link observation owner")
        from netconsole.backend.v2_product_runtime_mr_history import _verified_command
        from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target

        runtime = self._admission
        with self._lock:
            latest = self._latest(device_id,address_id)
        with runtime.hold_site() as (site, root, _):
            target = preview_runtime_target(site, device_id, address_id)
            if target.kind != "ac":
                raise PermissionError("runtime AC Mesh-Link target kind changed")
            if latest is None and runtime.local_source_state() == "SETUP_REQUIRED":
                return "NOT_STARTED", None, False
            with runtime.hold_local_source(site) as identity, site.transaction_guard():
                active_task = None
                if latest is not None:
                    slot = latest._runtime_binding.slot
                    address, active_task = read_exact_ac_mesh_task(site, slot.target, slot.task_id, slot.session_id)
                    if (slot.target.role, address, slot.target.source.source_id, slot.target.source.generation_id) != (
                        target.role, target.address, identity.source_id, identity.generation_id,
                    ):
                        raise PermissionError("runtime AC Mesh-Link current Task scope changed")
                item = read_latest_native_mesh_history(
                    site, operation=self.operation, device_id=device_id, address_id=address_id, role=target.role,
                    source_id=identity.source_id, generation_id=identity.generation_id, observed_only=True,
                )
                command = _verified_command(site, root, item) if item is not None else None
                if command is not None and command["observed_address"] != target.address:
                    raise PermissionError("runtime AC Mesh-Link verified observation address changed")
                state = active_task.state if active_task else "NOT_STARTED"
                same_task = item is not None and active_task is not None and item.task_id == active_task.task_id
                return state, command, same_task


def runtime_finite_private_command(message, *, coordinators, site_id: int, launch_id: str, running, output) -> bool:
    """Private parent command adapter, never a public HTTP credential endpoint.

    The trusted child dispatcher owns this adapter and supplies only its
    currently mounted coordinators. On normal GUI selection the parent sends
    an exact integer target; the native child returns its private credential
    scope, which the parent uses for the existing one-shot credential prompt.
    """
    import json
    import re
    from sqlite3 import DatabaseError

    names = {"ac-mesh-link": "AC_MESH_LINK", "mr-mesh-link": "MR_MESH_LINK", "mr-mesh-switch-history": "MR_MESH_SWITCH_HISTORY",
             "mr-channel-busy": "MR_CHANNEL_BUSY", "mr-radio-statistics": MR_RADIO_STATISTICS,
             "fit-ap": "FIT_AP_OPTICAL", "switch-lldp": "SWITCH_LLDP",
             "switch-port-inventory": "SWITCH_PORT_INVENTORY", "ac-fit-ap-resources": "AC_FIT_AP_RESOURCES",
             "config-snapshot": "CONFIG_SNAPSHOT", "device-diagnostic": "DEVICE_DIAGNOSTIC"}
    if type(message) is not dict:
        return False
    command = message.get("command")
    operation = message.get("operation")
    if type(command) is not str:
        return False
    if command in {"prepare-runtime-collection", "cancel-runtime-collection"}:
        if type(operation) is not str or operation not in names:
            return False
        event = "runtime-collection-prepare" if command.startswith("prepare") else "runtime-collection-cancel"
        mode = "prepare" if command.startswith("prepare") else "cancel"
    elif command == "recover-fit-ap-preparation" and operation == "fit-ap":
        event, mode = "fit-ap-preparation-recovery", "recover_preparation"
    else:
        operation = next((name for name in names if command == f"provide-{name}-credential"), None)
        if operation is None:
            return False
        event, mode = f"{operation}-credential", "credential"
    request_id = message.get("request_id")
    if not _hex(request_id, 32):
        message.clear()
        return False
    coordinator = coordinators.get(names[operation])
    if coordinator is None:
        return False
    if not isinstance(coordinator, ProductRuntimeFiniteCoordinator) or coordinator.operation != names[operation]:
        raise ValueError("private runtime Mesh-Link coordinator differs from mounted capability")
    if mode == "credential" and not coordinator.has_request(request_id):
        # A separate old fixed grant can retain its own private channel while
        # ordinary runtime requests use only the runtime coordinator.
        return False
    result = {"event": event, "request_id": request_id, "status": "failed"}
    try:
        if not running() or not coordinator.matches(coordinator.live_static_enrollment.catalog, launch_id):
            raise PermissionError("runtime Mesh-Link parent launch changed")
        if mode == "credential":
            if message.keys() != {"command", "request_id", "scope", "port", "username", "password"}:
                raise PermissionError("invalid private credential request fields")
            coordinator.provide(request_id,message["scope"],message["port"],message["username"],message["password"])
            result["status"] = "accepted"
        else:
            common = {"command", "request_id", "operation", "site_id", "launch_id"}
            expected = common | {"device_id", "address_id"} if mode in {"prepare", "recover_preparation"} else common
            if mode == "recover_preparation":
                expected.add("dispatch_id")
            if mode == "prepare" and names[operation] in MR_RADIO_SCOPED_OPERATIONS:
                expected.add("radio")
            if mode == "prepare" and operation == "fit-ap":
                expected.add("optical_selection")
            if message.keys() != expected or (message["site_id"],message["launch_id"]) != (str(site_id),launch_id):
                raise PermissionError("runtime Mesh-Link private selection scope differs")
            if mode in {"prepare", "recover_preparation"}:
                ids = (message["device_id"], message["address_id"])
                if any(type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None for value in ids):
                    raise PermissionError("runtime Mesh-Link requires canonical integer selectors")
                radio = message.get("radio")
                if names[operation] in MR_RADIO_SCOPED_OPERATIONS and (type(radio) is not int or radio not in SUPPORTED_AR5DRV_RADIOS):
                    raise PermissionError("runtime MR radio selector differs")
                target_ids = tuple(require_id(int(value)) for value in ids)
                if mode == "recover_preparation":
                    result["status"] = "cancelled" if coordinator.recover_prepared_target(message["dispatch_id"], *target_ids) else "unconfirmed"
                elif operation == "fit-ap":
                    selection = message["optical_selection"]
                    if type(selection) is not dict or selection.keys() != {"ac_id", "role", "address", "assignment_period"}:
                        raise PermissionError("runtime FIT-AP requires the selected optical scope")
                    ac_id, period = selection["ac_id"], selection["assignment_period"]
                    if (type(ac_id) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", ac_id) is None
                        or type(period) is not str or re.fullmatch(r"0|[1-9][0-9]{0,18}", period) is None
                        or selection["role"] not in ("PRIMARY", "BACKUP") or type(selection["address"]) is not str
                        or not 0 < len(selection["address"]) <= 45):
                        raise PermissionError("runtime FIT-AP optical selection is invalid")
                    exact = (require_id(int(ac_id)), selection["role"], selection["address"],
                             require_id(int(period)) if period != "0" else 0)
                    result["scope"] = coordinator.prepare(*target_ids, request_id, expected_target=exact)
                    result["status"] = "prepared"
                else:
                    result["scope"] = (
                        coordinator.prepare(*target_ids, request_id, radio=radio)
                        if names[operation] in MR_RADIO_SCOPED_OPERATIONS else coordinator.prepare(*target_ids, request_id)
                    )
                    result["status"] = "prepared"
            else:
                result["status"] = "cancelled" if coordinator.cancel(request_id) else "unconfirmed"
    except (OSError, RuntimeError, TypeError, ValueError, DatabaseError):
        pass
    finally:
        message.clear()
    output.write(json.dumps(result,separators=(",",":"))+"\n")
    output.flush()
    return True


def runtime_mesh_private_command(*args, **kwargs):
    return runtime_finite_private_command(*args, **kwargs)
