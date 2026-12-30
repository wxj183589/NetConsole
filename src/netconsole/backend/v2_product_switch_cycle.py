"""Bounded switch rounds using the Catalog's native finite collectors."""

from dataclasses import dataclass
import json
from secrets import token_hex
from sqlite3 import DatabaseError
from threading import Event, Lock

from netconsole.backend.v2_catalog_switch_parent_child_adapter import (
    ParentChildEvidence,
    ParentChildUnresolved,
    provide_saved_switch_credentials,
    read_switch_collection_evidence,
)
from netconsole.backend.v2_persistent_collection_admission import CatalogCollectionNotStarted, catalog_collection_job_id
from netconsole.repositories.v2_ground_switch_dispatch_origins import (
    GroundSwitchDispatch, admit_ground_switch_dispatch, close_ground_switch_cycle, complete_ground_switch_round,
    create_ground_switch_cycle_origin, read_ground_switch_dispatch_origins, start_ground_switch_round,
)
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, finish_collection_task, read_exact_persisted_task_raw_evidence,
)


_COLLECTION_ERRORS = (OSError, RuntimeError, ValueError, DatabaseError)
_TERMINAL_OUTCOMES = frozenset({"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"})


def read_ground_switch_round_evidence(runtime, *, launch_id, cycle_id, round_number, require_membership=False):
    """Read the exact admitted portion of a round. Launch closure requires separate proof."""
    with runtime.hold_site() as (site, _, __), site.transaction_guard():
        origins = read_ground_switch_dispatch_origins(
            site, launch_id=launch_id, cycle_id=cycle_id, round_number=round_number,
            require_membership=require_membership,
        )
        return tuple((origin, _read_dispatch_evidence(runtime, site, origin)) for origin in origins)


def _read_dispatch_evidence(runtime, site, origin):
    admission = origin.admission
    evidence = read_switch_collection_evidence(runtime, admission.task_id, admission.session_id, admission=admission)
    if (isinstance(evidence, ParentChildEvidence) and evidence.outcome in _TERMINAL_OUTCOMES
            and evidence.raw_receipt_sha256 is not None):
        item, _, receipt = read_exact_persisted_task_raw_evidence(
            site, admission.task_id, admission.session_id, evidence.raw_receipt_sha256,
        )
        metadata = json.loads(receipt)
        if type(metadata) is not dict:
            raise ValueError("Ground switch receipt lacks its exact endpoint")
        scope = metadata if item.operation == "SWITCH_LLDP" else metadata.get("capture")
        key = "address" if item.operation == "SWITCH_LLDP" else "approved_address"
        if type(scope) is not dict or scope.get(key) != origin.address:
            raise PermissionError("Ground switch Raw endpoint differs from its original dispatch")
    return evidence


@dataclass(slots=True)
class _SwitchCycleAttempt:
    coordinator: object
    dispatch: GroundSwitchDispatch
    admission: CollectionAdmission | None = None
    prepared: object | None = None


class SwitchCollectionCycle:
    """One caller-driven round at a time, retaining at most one native dispatch."""

    def __init__(self, service, targets, devices):
        self._service = service
        self._targets = targets
        self._devices = devices
        self._cycle_id = token_hex(16)
        self._round_number = 0
        self._lock = Lock()
        self._admission_lock = Lock()
        self._admission_closed = Event()
        self._stop_requested = Event()
        self._running = False
        self._released = False
        self._attempt = None
        self._last_round_evidence = ()
        self._origin_runtime = None
        self._origin = None
        self._pending_ac_batch_id = None
        self._listener_confirmed = True

    @property
    def devices(self):
        return self._devices

    @property
    def cycle_id(self):
        return self._cycle_id

    @property
    def last_round_evidence(self) -> tuple[ParentChildEvidence, ...]:
        with self._lock:
            return self._last_round_evidence

    def persist_origin(self, runtime, expected_source):
        """Record the reviewed selection before publishing the Ground cycle to its caller."""
        with self._lock, runtime.hold_site() as (site, _, __), site.transaction_guard(), runtime.hold_local_source(site) as source:
            if self._origin is not None or self._running or self._admission_closed.is_set():
                raise PermissionError("Ground switch cycle origin cannot be rebound")
            if (source.source_id, source.generation_id) != expected_source:
                raise PermissionError("Ground switch cycle source changed during admission")
            selected = []
            for operation, device, address, preview in self._targets:
                if preview is None or preview_runtime_target(site, device, address) != preview:
                    raise PermissionError("Ground switch cycle endpoint changed during admission")
                selected.append({"operation": operation, "device_id": device, "address_id": address,
                                 "role": preview.role, "address": preview.address})
            self._origin = create_ground_switch_cycle_origin(
                site, launch_id=runtime.launch_id, cycle_id=self._cycle_id, source_id=source.source_id,
                generation_id=source.generation_id, targets=selected,
            )
            self._origin_runtime = runtime

    def begin_ac_round(self, batch_id, *, activation_sha256):
        """Start the exact mixed round before the AC batch can admit a Task."""
        with self._lock:
            self._require_available_round()
            if self._origin is None or self._pending_ac_batch_id is not None:
                raise PermissionError("mixed Ground round requires an exact available switch cycle")
            self._start_origin_round(ac_batch_id=batch_id, activation_sha256=activation_sha256)
            self._last_round_evidence = ()
            self._pending_ac_batch_id = batch_id

    def _require_available_round(self):
        self._service._require_cycle(self)
        if self._running or self._admission_closed.is_set() or self._attempt is not None:
            raise RuntimeError("switch collection cycle unavailable or prior dispatch unconfirmed")

    def _start_origin_round(self, *, ac_batch_id=None, activation_sha256=None):
        runtime = self._origin_runtime
        with runtime.hold_site() as (site, _, __), site.transaction_guard(), runtime.hold_local_source(site) as source:
            if (source.source_id, source.generation_id) != (self._origin.source_id, self._origin.generation_id):
                raise PermissionError("Ground switch cycle source changed before its round")
            self._origin = start_ground_switch_round(
                site, self._origin, ac_batch_id=ac_batch_id, activation_sha256=activation_sha256,
            )
            self._round_number = self._origin.rounds_started

    def run_round(self, *, ac_batch_id=None, confirm_listener=None) -> tuple[ParentChildEvidence, ...]:
        """Return terminal evidence in target order and keep the reservation between rounds."""
        with self._lock:
            self._require_available_round()
            if ac_batch_id != self._pending_ac_batch_id:
                raise PermissionError("switch round differs from its original AC batch")
            self._pending_ac_batch_id = None
            self._running = True
            self._last_round_evidence = ()
            self._listener_confirmed = confirm_listener is None
        try:
            if self._origin is None:
                self._round_number += 1
            elif ac_batch_id is None:
                self._start_origin_round()
            for position, (operation, device_id, address_id, expected_target) in enumerate(self._targets, 1):
                with self._lock:
                    if self._admission_closed.is_set() or (confirm_listener is not None and not confirm_listener()):
                        break
                    dispatch = GroundSwitchDispatch(self._cycle_id, self._round_number, position, token_hex(16))
                    attempt = self._prepare(operation, device_id, address_id, expected_target, dispatch)
                dispatch_error = None
                try:
                    if attempt.prepared is not None:
                        self._dispatch(attempt)
                except (CatalogCollectionNotStarted, *_COLLECTION_ERRORS) as error:
                    dispatch_error = error
                with self._lock:
                    try:
                        self._finish_attempt(attempt)
                    except _COLLECTION_ERRORS as readback_error:
                        if dispatch_error is not None:
                            raise dispatch_error from readback_error
                        raise
            if confirm_listener is not None and not confirm_listener():
                raise PermissionError("Ground switch round lacks its live Syslog listener")
            with self._lock:
                self._listener_confirmed = True
                self._confirm_origin_round()
            return self.last_round_evidence
        finally:
            with self._lock:
                self._running = False

    def _confirm_origin_round(self):
        origin = self._origin
        evidence = self._last_round_evidence
        if (not self._listener_confirmed or origin is None or origin.rounds_started == origin.rounds_completed
                or len(evidence) != len(origin.targets) or any(item.outcome != "OBSERVED" for item in evidence)):
            return
        with self._origin_runtime.hold_site() as (site, _, __):
            self._origin = complete_ground_switch_round(
                site, origin, tuple((item.task_id, item.session_id) for item in evidence),
            )

    def _prepare(self, operation, device_id, address_id, expected_target, dispatch):
        coordinator = self._service._owner(operation)
        attempt = self._attempt = _SwitchCycleAttempt(coordinator, dispatch)

        def admit_ground(site, target):
            # Only the Tasks transaction shares the stop lock. Owner and Raw setup follow it.
            with self._admission_lock:
                if self._admission_closed.is_set():
                    raise PermissionError("Ground switch cycle admission is closed")
                attempt.admission = admit_ground_switch_dispatch(
                    site, launch_id=coordinator._admission.launch_id, dispatch=dispatch,
                    operation=coordinator.operation, target=target, require_cycle_origin=self._origin is not None,
                )
                return attempt.admission

        try:
            attempt.prepared = coordinator._prepare_bound_switch(
                device_id, address_id, dispatch.dispatch_id, cycle=self, admit_ground=admit_ground,
                expected_target=expected_target,
            )
        except _COLLECTION_ERRORS:
            if attempt.admission is None:
                self._attempt = None
                raise
            # An allocation failure may have already settled the original Task.
            # Keep its admission even if the settling write itself was interrupted.
        return attempt

    def close_admission(self):
        """Fence new dispatches and leave any committed Task to drain."""
        with self._admission_lock:
            self._admission_closed.set()

    def _dispatch(self, attempt):
        prepared, coordinator = attempt.prepared, attempt.coordinator
        rejection = "SAVED_SWITCH_SSH_CREDENTIAL_UNAVAILABLE"
        try:
            provide_saved_switch_credentials(coordinator, prepared, attempt.admission.role)
            rejection = "SWITCH_COLLECTION_REJECTED_BEFORE_CLAIM"
            if self._stop_requested.is_set():
                prepared.owner.request_shutdown()
                return
            self._service._run(
                coordinator, prepared.device_id, prepared.address_id, prepared.request_id,
                connection_hold_stop=self._stop_requested,
            )
        except _COLLECTION_ERRORS:
            if not prepared.owner.reject_unstarted(error_code=rejection):
                raise

    def _finish_attempt(self, attempt):
        admission = attempt.admission
        runtime = attempt.coordinator._admission
        dispatch = attempt.dispatch
        with runtime.hold_site() as (site, _, __):
            origins = read_ground_switch_dispatch_origins(
                site, launch_id=runtime.launch_id, cycle_id=dispatch.cycle_id, round_number=dispatch.round_number,
            )
        if not origins or (origins[-1].dispatch, origins[-1].admission) != (dispatch, admission):
            raise PermissionError("Ground switch collection has no exact original dispatch")
        evidence = read_switch_collection_evidence(runtime, admission.task_id, admission.session_id, admission=admission)
        if attempt.prepared is None and isinstance(evidence, ParentChildUnresolved) and evidence.state == "ADMITTED":
            # This admission never mounted a native owner or entered the scheduler.
            with runtime.hold_site() as (site, _, __):
                finish_collection_task(site, admission, outcome="FAILED", error_code="SWITCH_CYCLE_PREPARATION_FAILED")
            evidence = read_switch_collection_evidence(runtime, admission.task_id, admission.session_id, admission=admission)
        if not isinstance(evidence, ParentChildEvidence) or evidence.outcome not in _TERMINAL_OUTCOMES:
            raise RuntimeError("switch cycle dispatch has no confirmed terminal evidence")
        if attempt.prepared is not None:
            attempt.coordinator.release_switch_cycle_dispatch(attempt.prepared)
        self._last_round_evidence += (evidence,)
        self._attempt = None

    def stop(self) -> bool:
        """Stop only the original dispatch. A pending close keeps the device reserved."""
        with self._lock:
            if self._released:
                return True
            self._stop_requested.set()
            self.close_admission()
            attempt = self._attempt
            if attempt is not None:
                try:
                    if attempt.prepared is not None and not self._stop_dispatch(attempt):
                        return False
                    if self._running:
                        return False
                    self._finish_attempt(attempt)
                except _COLLECTION_ERRORS:
                    return False
            if self._running:
                return False
            if self._origin is not None:
                try:
                    self._confirm_origin_round()
                    with self._origin_runtime.hold_site() as (site, _, __):
                        self._origin = close_ground_switch_cycle(site, self._origin)
                except _COLLECTION_ERRORS:
                    return False
            self._service._release_cycle(self)
            self._released = True
            return True

    def _stop_dispatch(self, attempt):
        prepared, admission, coordinator = attempt.prepared, attempt.admission, attempt.coordinator
        scheduler = self._service.scheduler
        coordinator.cancel_exact_task(scheduler, admission.task_id, admission.session_id)
        if not coordinator.recover_exact(prepared.device_id, prepared.address_id, prepared.request_id):
            return False
        job = catalog_collection_job_id(admission.operation, admission.site_id, admission.device_id)
        return not scheduler.owns_job(job, prepared.owner)
