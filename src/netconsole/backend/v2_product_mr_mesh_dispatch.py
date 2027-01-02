"""Private V2 Host caller for one approved MR/MESH command capture.

This is the missing execution seam beside the existing MR/MESH Raw and
History projection. It does not create tasks, credentials, connections or
authority; the Host supplies the already approved slot and session.
"""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from sqlite3 import DatabaseError
from threading import Event, Lock
from time import time_ns
from typing import Protocol

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    _reserve_persistent_v2_collector,
)
from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import (
    ApprovedMrMeshProjection,
    ApprovedMrMeshRawSlot,
    canonical_mr_mesh_receipt,
    mr_command_contract,
    project_mr_mesh,
    read_mr_mesh,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import (
    _pin_raw_object,
    _publish_approved_empty_pair,
)
from netconsole.core.v2_collection_resources import (
    ResourceBudget,
    ResourceSample,
    decide_pressure,
)
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_mr_mesh_link import current_mr_mesh_scope
from netconsole.services.online_mr.v2_native_mesh_projection import (
    MAX_MR_MESH_RAW,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_MAX_RECEIPT = 4096


class MrMeshHostSession(Protocol):
    """Small protocol for an already-owned, endpoint-pinned Host session."""

    host: str

    def send_command_timing(
        self, command_string: str, *, read_timeout: float, last_read: float,
        strip_prompt: bool, strip_command: bool,
    ) -> str:  # pragma: no cover - protocol declaration
        raise NotImplementedError


def capture_mr_mesh(
    slot: ApprovedMrMeshRawSlot,
    *,
    session: MrMeshHostSession,
    budget: ResourceBudget,
    sample: Callable[[], ResourceSample],
    stop: Event,
) -> ApprovedMrMeshProjection:
    """Capture one approved MR/MESH response into the preallocated Raw pair."""
    if (
        type(slot) is not ApprovedMrMeshRawSlot
        or not callable(getattr(session, "send_command_timing", None))
        or getattr(session, "host", None) != slot.address
        or type(budget) is not ResourceBudget
        or not callable(sample)
        or type(stop) is not Event
    ):
        raise ValueError("MR Mesh-Link requires an approved Host session and resource evidence")
    domain_name, _, command, _ = mr_command_contract(slot.operation, slot.radio)
    enrollment = slot.reservation.enrollment
    with _reserve_persistent_v2_collector(
        slot.reservation,
        approved_static_file_id=slot.static_file_id,
        approved_tasks_file_id=slot.tasks_file_id,
    ) as site, pin_persistent_windows_root(enrollment.root) as root:
        address, state = current_mr_mesh_scope(site, slot.target, slot.task_id, slot.session_id, operation=slot.operation)
        if address != slot.address or state not in {"DISPATCH_CLAIMED", "RUNNING"}:
            raise PermissionError("MR Mesh-Link task is not the approved dispatch scope")
        if (root.volume_id, root.file_id) != (
            enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        ):
            raise PermissionError("MR Mesh-Link Raw root differs from Host approval")
        layer = site.directory / "raw"
        domain = layer / domain_name
        folder = domain / f"session-{slot.session_id}"
        with ExitStack() as held:
            _pin_raw_object(root, layer, held, directory=True)
            _pin_raw_object(root, domain, held, directory=True)
            folder_id = _pin_raw_object(root, folder, held, directory=True)[1]
            if folder_id != slot.directory_id:
                raise PermissionError("MR Mesh-Link Raw directory differs from approval")
            _publish_approved_empty_pair(
                root, folder, sequence=slot.sequence,
                raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
                payload=None, receipt=None, payload_limit=MAX_MR_MESH_RAW,
                receipt_limit=_MAX_RECEIPT,
            )
            if stop.is_set() or not decide_pressure(sample(), budget).may_start_capture:
                raise InterruptedError("MR Mesh-Link stopped or resource budget unavailable")
            response = session.send_command_timing(
                command, read_timeout=12, last_read=2,
                strip_prompt=False, strip_command=False,
            )
            if type(response) is not str or not 1 <= len(response) <= MAX_MR_MESH_RAW:
                raise ValueError("empty or oversized MR Mesh-Link response")
            payload = response.encode("utf-8", errors="strict")
            if len(payload) > MAX_MR_MESH_RAW:
                raise ValueError("oversized MR Mesh-Link response bytes")
            received_ns = time_ns()
            receipt = canonical_mr_mesh_receipt(slot, payload, received_ns)
            _publish_approved_empty_pair(
                root, folder, sequence=slot.sequence,
                raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
                payload=payload, receipt=receipt, payload_limit=MAX_MR_MESH_RAW,
                receipt_limit=_MAX_RECEIPT,
            )
            return ApprovedMrMeshProjection(slot, sha256(receipt).hexdigest(), received_ns)


@dataclass(frozen=True, slots=True)
class MrMeshDispatchBinding:
    slot: ApprovedMrMeshRawSlot
    launch_id: str

    def __post_init__(self) -> None:
        import re
        if type(self.slot) is not ApprovedMrMeshRawSlot or type(self.launch_id) is not str or not re.fullmatch(r"[0-9a-f]{32}", self.launch_id):
            raise ValueError("MR Mesh-Link Host requires the exact approved slot and launch")


@dataclass(frozen=True, slots=True)
class MrMeshDispatchOutcome:
    projection: ApprovedMrMeshProjection
    observations: int


class MrMeshDispatchUnconfirmed(RuntimeError):
    def __init__(self, projection: ApprovedMrMeshProjection):
        super().__init__("MR Mesh-Link Raw retained; observation publication is unconfirmed")
        self.projection = projection


class MrMeshDispatchDeferred(MrMeshDispatchUnconfirmed):
    """Durable Raw exists but shutdown, pressure or revoked approval prevented analysis."""


class HostMrMeshDispatch:
    """One finite approved command using a session already owned by the Host."""

    def __init__(
        self,
        binding: MrMeshDispatchBinding,
        *,
        session: MrMeshHostSession,
        revalidate: Callable[[], MrMeshDispatchBinding | None],
        budget: ResourceBudget,
        sample: Callable[[], ResourceSample],
    ) -> None:
        if (
            type(binding) is not MrMeshDispatchBinding
            or not callable(revalidate)
            or type(budget) is not ResourceBudget
            or not callable(sample)
            or getattr(session, "host", None) != binding.slot.address
            or not callable(getattr(session, "send_command_timing", None))
        ):
            raise ValueError("MR Mesh-Link requires independent approval, Host session and resource evidence")
        self._binding, self._session, self._revalidate = binding, session, revalidate
        self._budget, self._sample = budget, sample
        self._stop, self._lock = Event(), Lock()
        self._used = False
        self._outcome: MrMeshDispatchOutcome | None = None

    def matches(self, enrollment: TrustedV2CatalogEnrollment, launch_id: str) -> bool:
        return (enrollment, launch_id) == (self._binding.slot.reservation.enrollment, self._binding.launch_id)

    def _require_binding(self) -> None:
        current = self._revalidate()
        if type(current) is not MrMeshDispatchBinding or current != self._binding:
            raise PermissionError("MR Mesh-Link Host dispatch approval changed")

    def request_shutdown(self) -> None:
        self._stop.set()

    @property
    def shutdown_drained(self) -> bool:
        if not self._stop.is_set() or not self._lock.acquire(blocking=False):
            return False
        self._lock.release()
        return True

    def run(self, *, capture_only=False):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("MR Mesh-Link dispatch already running")
        try:
            if self._used or self._stop.is_set():
                raise PermissionError("MR Mesh-Link dispatch already attempted or stopping")
            self._require_binding()
            self._used = True
            projection = capture_mr_mesh(
                self._binding.slot, session=self._session, budget=self._budget,
                sample=self._sample, stop=self._stop,
            )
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
                raise MrMeshDispatchDeferred(projection)
            self._require_binding()
        except MrMeshDispatchDeferred:
            raise
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError) as cause:
            raise MrMeshDispatchDeferred(projection) from cause
        try:
            count = project_mr_mesh(projection, finalize_closed_task=finalize_closed_task)
        except (OSError, RuntimeError, TypeError, ValueError, DatabaseError) as cause:
            raise MrMeshDispatchUnconfirmed(projection) from cause
        outcome = MrMeshDispatchOutcome(projection, count)
        self._outcome = outcome
        return outcome

    def verify_owner_completed(self, outcome: MrMeshDispatchOutcome) -> int:
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("MR Mesh-Link dispatch still busy")
        try:
            # A completed capture is still evidence when shutdown arrives after
            # publication; this is independent readback, not a new command.
            if type(outcome) is not MrMeshDispatchOutcome or outcome is not self._outcome:
                raise PermissionError("MR Mesh-Link completion witness does not belong to this dispatch")
            count = len(read_mr_mesh(outcome.projection))
            if count != outcome.observations:
                raise ValueError("MR Mesh-Link completed observation count changed")
            return count
        finally:
            self._lock.release()

__all__ = [
    "HostMrMeshDispatch", "MrMeshDispatchBinding", "MrMeshDispatchOutcome",
    "MrMeshDispatchUnconfirmed", "MrMeshDispatchDeferred", "MrMeshHostSession", "capture_mr_mesh",
]
