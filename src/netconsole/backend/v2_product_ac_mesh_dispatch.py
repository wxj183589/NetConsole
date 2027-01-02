"""Internal adapter for an independently authorized AC Mesh-Link Host dispatch.

The private dispatcher owns approval issuance, session acquisition and task state.
This module deliberately provides no renderer endpoint, credentials, grant file
reader, task creator, durable claim issuer or grant issuer. An optical/LLDP grant is not an AC grant.
"""

from collections.abc import Callable
from dataclasses import dataclass
import re
from sqlite3 import DatabaseError
from threading import Event, Lock

from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import (
    AcMeshAnalysisDeferred, AcMeshHostSession, AcMeshProjection, AcMeshSlot,
    capture_ac_mesh, publish_ac_mesh, verify_ac_mesh_completion,
)
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment


@dataclass(frozen=True, slots=True)
class AcMeshDispatchBinding:
    """Typed binding supplied by the existing private Host authorization boundary."""

    slot: AcMeshSlot
    launch_id: str

    def __post_init__(self):
        if (type(self.slot) is not AcMeshSlot or type(self.launch_id) is not str
            or not re.fullmatch("[0-9a-f]{32}", self.launch_id)):
            raise ValueError("AC Mesh-Link private Host must supply the exact approved slot and launch")


@dataclass(frozen=True, slots=True)
class AcMeshDispatchOutcome:
    """Internal proof of committed observations, not proof of task completion."""

    projection: AcMeshProjection
    observations: int


class AcMeshDispatchUnconfirmed(RuntimeError):
    """Durable Raw is retained; observation publication or verification is unconfirmed."""

    def __init__(self, projection: AcMeshProjection):
        super().__init__("AC Mesh-Link Raw retained; observation publication is unconfirmed")
        self.projection = projection


class HostAcMeshDispatch:
    """One finite approved command using a session already owned by the Host.

    The caller must supply the exact current approved binding, a trusted
    independent revalidation callback, and the matching session; the adapter
    cannot acquire credentials, open a network connection or claim a task. The
    private caller remains responsible for retaining the protected approval and
    durable one-use dispatch claim across this call.
    """

    def __init__(
        self, binding: AcMeshDispatchBinding, *, session: AcMeshHostSession,
        revalidate: Callable[[], AcMeshDispatchBinding | None],
        budget: ResourceBudget, sample: Callable[[], ResourceSample],
    ):
        if (type(binding) is not AcMeshDispatchBinding or not callable(revalidate)
            or type(budget) is not ResourceBudget or not callable(sample)
            or getattr(session, "host", None) != binding.slot.address
            or not callable(getattr(session, "send_command_timing", None))):
            raise ValueError("AC Mesh-Link requires independent approved binding, exact Host session and resource evidence")
        self._binding = binding
        self._session = session
        self._revalidate = revalidate
        self._budget = budget
        self._sample = sample
        self._stop = Event()
        self._lock = Lock()
        self._used = False
        self._outcome: AcMeshDispatchOutcome | None = None

    def matches(self, enrollment: TrustedV2CatalogEnrollment, launch_id: str) -> bool:
        return (enrollment, launch_id) == (self._binding.slot.reservation.enrollment, self._binding.launch_id)

    def _require_binding(self):
        current = self._revalidate()
        if type(current) is not AcMeshDispatchBinding or current != self._binding:
            raise PermissionError("AC Mesh-Link independent Host dispatch approval changed")

    def request_shutdown(self):
        self._stop.set()

    @property
    def shutdown_drained(self) -> bool:
        """No adapter work remains; the caller still owns actual session closure."""
        if not self._stop.is_set() or not self._lock.acquire(blocking=False):
            return False
        try:
            return True
        finally:
            self._lock.release()

    def run(self, *, capture_only=False):
        """Called by the private dispatcher while holding its actual approval and claim."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("AC Mesh-Link dispatch already running")
        try:
            if self._used or self._stop.is_set():
                raise PermissionError("AC Mesh-Link dispatch already attempted or stopping")
            self._require_binding()
            self._used = True
            projection = capture_ac_mesh(
                self._binding.slot, session=self._session, budget=self._budget, sample=self._sample, stop=self._stop,
            )
            # Do not discard a command's returned bytes when shutdown or
            # independent approval revocation races with acquisition.
            if capture_only:
                self._captured = projection
                return projection
            return self._publish_captured(projection)
        finally:
            self._lock.release()

    def complete_captured(self, projection):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("Mesh-Link dispatch still busy")
        try:
            if projection is None or projection is not getattr(self, "_captured", None) or self._outcome is not None:
                raise PermissionError("Mesh-Link retained projection differs from capture")
            # Consume this exact projection once, only after native closure.
            self._captured = None
            return self._publish_captured(projection, finalize_closed_task=True)
        finally:
            self._lock.release()

    def _publish_captured(self, projection, *, finalize_closed_task=False):
        try:
            if self._stop.is_set() or not decide_pressure(self._sample(), self._budget).may_start_analysis:
                raise AcMeshAnalysisDeferred(projection)
            self._require_binding()
        except AcMeshAnalysisDeferred:
            raise
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError) as cause:
            raise AcMeshAnalysisDeferred(projection) from cause
        try:
            count = publish_ac_mesh(projection, stop=self._stop, finalize_closed_task=finalize_closed_task)
        except AcMeshAnalysisDeferred:
            raise
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError) as cause:
            raise AcMeshDispatchUnconfirmed(projection) from cause
        outcome = AcMeshDispatchOutcome(projection, count)
        self._outcome = outcome
        return outcome

    def verify_owner_completed(self, outcome: AcMeshDispatchOutcome) -> int:
        """Only verify actual task lifecycle; do not transition to COMPLETED."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("AC Mesh-Link dispatch still busy")
        try:
            if type(outcome) is not AcMeshDispatchOutcome or outcome is not self._outcome:
                raise PermissionError("AC Mesh-Link completion witness does not belong to this dispatch")
            count = verify_ac_mesh_completion(outcome.projection)
            if count != outcome.observations:
                raise ValueError("AC Mesh-Link completed observation count changed")
            return count
        finally:
            self._lock.release()
