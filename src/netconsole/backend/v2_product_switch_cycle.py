"""Bounded switch rounds using the Catalog's native finite collectors."""

from dataclasses import dataclass
import json
from secrets import token_hex
from sqlite3 import DatabaseError
from threading import Lock

from netconsole.backend.v2_catalog_switch_parent_child_adapter import (
    ParentChildEvidence,
    ParentChildUnresolved,
    provide_saved_switch_credentials,
    read_switch_collection_evidence,
)
from netconsole.backend.v2_persistent_collection_admission import CatalogCollectionNotStarted, catalog_collection_job_id
from netconsole.repositories.v2_ground_switch_dispatch_origins import (
    GroundSwitchDispatch, read_ground_switch_dispatch_origins,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, finish_collection_task, read_exact_persisted_task_raw_evidence,
)


_COLLECTION_ERRORS = (OSError, RuntimeError, ValueError, DatabaseError)
_TERMINAL_OUTCOMES = frozenset({"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"})


def read_ground_switch_round_evidence(runtime, *, launch_id, cycle_id, round_number):
    """Read the exact admitted portion of a round. Launch closure requires separate proof."""
    with runtime.hold_site() as (site, _, __), site.transaction_guard():
        origins = read_ground_switch_dispatch_origins(
            site, launch_id=launch_id, cycle_id=cycle_id, round_number=round_number,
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

    def retain_admission(self, admission):
        self.admission = admission


class SwitchCollectionCycle:
    """One caller-driven round at a time, retaining at most one native dispatch."""

    def __init__(self, service, targets, devices):
        self._service = service
        self._targets = targets
        self._devices = devices
        self._cycle_id = token_hex(16)
        self._round_number = 0
        self._lock = Lock()
        self._running = False
        self._stopped = False
        self._released = False
        self._attempt = None
        self._last_round_evidence = ()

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

    def run_round(self) -> tuple[ParentChildEvidence, ...]:
        """Return terminal evidence in target order and keep the reservation between rounds."""
        with self._lock:
            self._service._require_cycle(self)
            if self._running or self._stopped or self._attempt is not None:
                raise RuntimeError("switch collection cycle unavailable or prior dispatch unconfirmed")
            self._running = True
            self._round_number += 1
            self._last_round_evidence = ()
        try:
            for position, (operation, device_id, address_id, expected_target) in enumerate(self._targets, 1):
                with self._lock:
                    if self._stopped:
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
            return self.last_round_evidence
        finally:
            with self._lock:
                self._running = False

    def _prepare(self, operation, device_id, address_id, expected_target, dispatch):
        coordinator = self._service._owner(operation)
        attempt = self._attempt = _SwitchCycleAttempt(coordinator, dispatch)
        try:
            attempt.prepared = coordinator._prepare_bound_switch(
                device_id, address_id, dispatch.dispatch_id, cycle=self, on_admitted=attempt.retain_admission,
                expected_target=expected_target, ground_dispatch=dispatch,
            )
        except _COLLECTION_ERRORS:
            if attempt.admission is None:
                self._attempt = None
                raise
            # An allocation failure may have already settled the original Task.
            # Keep its admission even if the settling write itself was interrupted.
        return attempt

    def _dispatch(self, attempt):
        prepared, coordinator = attempt.prepared, attempt.coordinator
        rejection = "SAVED_SWITCH_SSH_CREDENTIAL_UNAVAILABLE"
        try:
            provide_saved_switch_credentials(coordinator, prepared, attempt.admission.role)
            rejection = "SWITCH_COLLECTION_REJECTED_BEFORE_CLAIM"
            with self._lock:
                stopped = self._stopped
            if stopped:
                prepared.owner.request_shutdown()
                return
            self._service._run(coordinator, prepared.device_id, prepared.address_id, prepared.request_id)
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
            self._stopped = True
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
