"""Deep MR single-session gate, not installed by the Product runtime.

The caller must serialize transitions under its existing owner lock and supply
fresh, independently read back Core evidence, never Renderer input. This gate
neither dispatches workers nor makes process, Raw or Tasks observations itself.
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import ip_address

from netconsole.backend.v2_product_mesh_cycle import parse_mesh_cycle_target
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_product_runtime_targets import RuntimeCollectionTarget, RuntimeTargetPreview


@dataclass(frozen=True, slots=True)
class DeepMrScope:
    site_id: int
    launch_id: str
    online_session_id: int
    vehicle_id: int
    assignment_id: int
    target: RuntimeCollectionTarget
    role_revision: int | None

    def __post_init__(self) -> None:
        for value in (self.site_id, self.online_session_id, self.vehicle_id, self.assignment_id):
            require_id(value)
        if type(self.launch_id) is not str or re.fullmatch(r"[a-f0-9]{32}", self.launch_id) is None:
            raise ValueError("exact Deep MR launch required")
        target = self.target
        if type(target) is not RuntimeCollectionTarget or target.kind != "mr":
            raise ValueError("native MR target required")
        for value in (target.device_id, target.address_id, target.source_id, target.generation_id, target.local_device_id):
            require_id(value)
        if self.role_revision is not None:
            require_id(self.role_revision)
        parse_mesh_cycle_target({
            "device_id": str(target.device_id), "address_id": str(target.address_id),
            "role": target.role, "address": target.address,
        })
        address = ip_address(target.address)
        if address.is_unspecified or address.is_multicast:
            raise ValueError("usable Deep MR management address required")

    @property
    def endpoint(self) -> RuntimeTargetPreview:
        target = self.target
        return RuntimeTargetPreview(
            target.device_id, target.address_id, target.role, target.address, target.kind, self.role_revision,
        )


@dataclass(frozen=True, slots=True)
class DeepMrEligibility:
    scope: DeepMrScope
    evidence_id: int
    observed_ns: int
    expires_ns: int
    eligible: bool


@dataclass(frozen=True, slots=True)
class DeepMrProbeReadback:
    scope: DeepMrScope
    task_id: int
    task_session_id: int
    sampled_address: str
    sample_ns: int
    process_alive: bool
    sample_committed: bool


@dataclass(frozen=True, slots=True)
class DeepMrDrainReadback:
    scope: DeepMrScope
    probe_drained: bool
    mr_drained: bool
    scheduler_released: bool
    raw_sealed: bool
    tasks_terminal: bool


class DeepMrState(StrEnum):
    PREPARING = "PREPARING"
    READY = "READY"
    MR_DISPATCHED = "MR_DISPATCHED"
    DRAIN_PENDING = "DRAIN_PENDING"
    CLOSED = "CLOSED"


class DeepMrSessionGate:
    """Consume one original qualification and permit at most one MR dispatch."""

    def __init__(
        self, scope: DeepMrScope, *, current_scope: DeepMrScope, current_endpoint: RuntimeTargetPreview,
        eligibility: DeepMrEligibility, probe_task_id: int, probe_task_session_id: int, now_ns: int,
    ) -> None:
        if type(scope) is not DeepMrScope:
            raise TypeError("exact Deep MR scope required")
        require_id(probe_task_id)
        require_id(probe_task_session_id)
        self._scope = scope
        self._eligibility = eligibility
        self._probe_ids = (probe_task_id, probe_task_session_id)
        self._opened_ns = now_ns
        self._require_eligible(current_scope, current_endpoint, eligibility, now_ns)
        self._state = DeepMrState.PREPARING

    @property
    def state(self) -> DeepMrState:
        return self._state

    def _require_scope(self, scope: DeepMrScope) -> None:
        if type(scope) is not DeepMrScope or scope != self._scope:
            raise PermissionError("Deep MR scope changed")

    def _require_eligible(self, scope, endpoint, eligibility, now_ns) -> None:
        self._require_scope(scope)
        if type(endpoint) is not RuntimeTargetPreview or endpoint != self._scope.endpoint:
            raise PermissionError("Deep MR endpoint changed")
        if type(eligibility) is not DeepMrEligibility or eligibility != self._eligibility:
            raise PermissionError("Deep MR qualification changed")
        self._require_scope(eligibility.scope)
        require_id(eligibility.evidence_id)
        if (eligibility.eligible is not True
                or any(type(value) is not int for value in (eligibility.observed_ns, eligibility.expires_ns, now_ns))
                or not 0 <= eligibility.observed_ns <= now_ns < eligibility.expires_ns
                or now_ns < self._opened_ns):
            raise PermissionError("Deep MR qualification is not current and eligible")

    def _require_probe(self, readback: DeepMrProbeReadback, now_ns: int) -> None:
        if type(readback) is not DeepMrProbeReadback:
            raise TypeError("exact Deep MR probe readback required")
        self._require_scope(readback.scope)
        require_id(readback.task_id)
        require_id(readback.task_session_id)
        if ((readback.task_id, readback.task_session_id) != self._probe_ids
                or readback.sampled_address != self._scope.target.address
                or type(readback.sample_ns) is not int or not self._opened_ns <= readback.sample_ns <= now_ns
                or readback.process_alive is not True or readback.sample_committed is not True):
            raise PermissionError("Deep MR probe lacks exact live and durable sample evidence")

    def confirm_probe(self, readback: DeepMrProbeReadback, *, now_ns: int) -> None:
        if self._state is not DeepMrState.PREPARING:
            raise RuntimeError("Deep MR probe confirmation is out of order")
        self._require_eligible(self._scope, self._scope.endpoint, self._eligibility, now_ns)
        self._require_probe(readback, now_ns)
        self._state = DeepMrState.READY

    def authorize_mr(
        self, *, current_scope: DeepMrScope, current_endpoint: RuntimeTargetPreview,
        eligibility: DeepMrEligibility, readback: DeepMrProbeReadback, now_ns: int,
    ) -> None:
        if self._state is not DeepMrState.READY:
            raise RuntimeError("Deep MR cannot dispatch before probe readiness or dispatch twice")
        self._require_eligible(current_scope, current_endpoint, eligibility, now_ns)
        self._require_probe(readback, now_ns)
        self._state = DeepMrState.MR_DISPATCHED

    def request_stop(self, scope: DeepMrScope) -> None:
        self._require_scope(scope)
        if self._state is not DeepMrState.CLOSED:
            self._state = DeepMrState.DRAIN_PENDING

    def confirm_closed(self, proof: DeepMrDrainReadback) -> None:
        if type(proof) is not DeepMrDrainReadback:
            raise TypeError("exact Deep MR drain readback required")
        self._require_scope(proof.scope)
        if self._state not in (DeepMrState.DRAIN_PENDING, DeepMrState.CLOSED):
            raise RuntimeError("Deep MR must close admission before confirming drain")
        if not all(value is True for value in (
            proof.probe_drained, proof.mr_drained, proof.scheduler_released, proof.raw_sealed, proof.tasks_terminal,
        )):
            raise PermissionError("Deep MR drain or durable terminal evidence is unconfirmed")
        self._state = DeepMrState.CLOSED
