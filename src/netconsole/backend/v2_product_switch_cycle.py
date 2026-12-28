"""Bounded switch rounds using the Catalog's native finite collectors."""

from dataclasses import dataclass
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
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission, finish_collection_task


_COLLECTION_ERRORS = (OSError, RuntimeError, ValueError, DatabaseError)
_TERMINAL_OUTCOMES = frozenset({"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"})


@dataclass(slots=True)
class _SwitchCycleAttempt:
    coordinator: object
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
            self._last_round_evidence = ()
        try:
            for operation, device_id, address_id, expected_target in self._targets:
                with self._lock:
                    if self._stopped:
                        break
                    attempt = self._prepare(operation, device_id, address_id, expected_target)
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

    def _prepare(self, operation, device_id, address_id, expected_target):
        coordinator = self._service._owner(operation)
        attempt = self._attempt = _SwitchCycleAttempt(coordinator)
        try:
            attempt.prepared = coordinator._prepare_bound_switch(
                device_id, address_id, token_hex(16), cycle=self, on_admitted=attempt.retain_admission,
                expected_target=expected_target,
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
