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
class DeepMrTask:
    task_id: int
    session_id: int

    def __post_init__(self) -> None:
        require_id(self.task_id)
        require_id(self.session_id)


@dataclass(frozen=True, slots=True)
class DeepMrProbeReadback:
    scope: DeepMrScope
    work_unit_id: str
    task: DeepMrTask
    sampled_address: str
    sample_ns: int
    observed_ns: int
    process_alive: bool
    sample_committed: bool


@dataclass(frozen=True, slots=True)
class DeepMrDispatchReadback:
    """Independent readback of dispatch for the reserved MR task, not authorization."""

    scope: DeepMrScope
    work_unit_id: str
    mr_task: DeepMrTask
    dispatched_ns: int
    observed_ns: int


@dataclass(frozen=True, slots=True)
class DeepMrDrainReadback:
    scope: DeepMrScope
    work_unit_id: str
    stop_id: str
    observed_ns: int
    probe_task: DeepMrTask
    mr_task: DeepMrTask | None
    # None means no MR allocation; False means positively proven not dispatched.
    mr_dispatched: bool | None
    probe_drained: bool
    mr_drained: bool
    scheduler_released: bool
    raw_sealed: bool
    tasks_terminal: bool


class DeepMrState(StrEnum):
    PREPARING = "PREPARING"
    READY = "READY"
    MR_AUTHORIZED = "MR_AUTHORIZED"
    MR_DISPATCHED = "MR_DISPATCHED"
    DRAIN_PENDING = "DRAIN_PENDING"
    CLOSED = "CLOSED"


def _require_token(value: str) -> None:
    if type(value) is not str or re.fullmatch(r"[a-f0-9]{32}", value) is None:
        raise ValueError("exact owner-issued work or stop identity required")


class DeepMrSessionGate:
    """Consume one qualification and separately confirm one actual MR dispatch.

    The owner allocates a unique, never-reused work unit and stop ID. All times
    are in the same owner clock domain. Readback time is distinct from the
    original sample/dispatch time so the same committed sample may be reread.
    """

    def __init__(
        self, scope: DeepMrScope, *, current_scope: DeepMrScope, current_endpoint: RuntimeTargetPreview,
        eligibility: DeepMrEligibility, probe_task: DeepMrTask, work_unit_id: str, now_ns: int,
    ) -> None:
        if type(scope) is not DeepMrScope or type(probe_task) is not DeepMrTask:
            raise TypeError("exact Deep MR scope and probe task required")
        _require_token(work_unit_id)
        self._scope = scope
        self._work_unit_id = work_unit_id
        self._eligibility = eligibility
        self._probe_task = probe_task
        self._mr_task: DeepMrTask | None = None
        self._authorized_ns: int | None = None
        self._dispatch: DeepMrDispatchReadback | None = None
        self._stop_id: str | None = None
        self._close_proof: DeepMrDrainReadback | None = None
        self._opened_ns = now_ns
        self._last_transition_ns = 0
        self._last_sample_ns: int | None = None
        self._require_time(now_ns)
        self._require_eligible(current_scope, current_endpoint, eligibility, now_ns)
        self._last_transition_ns = now_ns
        self._state = DeepMrState.PREPARING

    @property
    def state(self) -> DeepMrState:
        return self._state

    def _require_time(self, now_ns: int, *, observed_ns: int | None = None) -> None:
        if type(now_ns) is not int or now_ns < self._last_transition_ns:
            raise PermissionError("Deep MR transition clock regressed")
        if observed_ns is not None and (
            type(observed_ns) is not int or not self._last_transition_ns <= observed_ns <= now_ns
        ):
            raise PermissionError("Deep MR readback clock is outside the current transition")

    def _require_scope(self, scope: DeepMrScope) -> None:
        if type(scope) is not DeepMrScope or scope != self._scope:
            raise PermissionError("Deep MR scope changed")

    def _require_work(self, scope: DeepMrScope, work_unit_id: str) -> None:
        self._require_scope(scope)
        if type(work_unit_id) is not str or work_unit_id != self._work_unit_id:
            raise PermissionError("Deep MR work unit changed")

    def _require_eligible(self, scope, endpoint, eligibility, now_ns) -> None:
        self._require_scope(scope)
        if type(endpoint) is not RuntimeTargetPreview:
            raise PermissionError("Deep MR endpoint changed")
        require_id(endpoint.device_id)
        require_id(endpoint.address_id)
        if endpoint.role_revision is not None:
            require_id(endpoint.role_revision)
        if endpoint != self._scope.endpoint:
            raise PermissionError("Deep MR endpoint changed")
        if type(eligibility) is not DeepMrEligibility:
            raise PermissionError("Deep MR qualification changed")
        self._require_scope(eligibility.scope)
        require_id(eligibility.evidence_id)
        if (eligibility.eligible is not True
                or any(type(value) is not int for value in (eligibility.observed_ns, eligibility.expires_ns))
                or not 0 <= eligibility.observed_ns <= now_ns < eligibility.expires_ns
                or eligibility != self._eligibility):
            raise PermissionError("Deep MR qualification is not current and eligible")

    def _require_probe(self, readback: DeepMrProbeReadback, now_ns: int) -> None:
        if type(readback) is not DeepMrProbeReadback:
            raise TypeError("exact Deep MR probe readback required")
        self._require_work(readback.scope, readback.work_unit_id)
        self._require_time(now_ns, observed_ns=readback.observed_ns)
        earliest_sample = self._opened_ns if self._last_sample_ns is None else self._last_sample_ns
        if (type(readback.observed_ns) is not int
                or type(readback.task) is not DeepMrTask or readback.task != self._probe_task
                or type(readback.sampled_address) is not str or readback.sampled_address != self._scope.target.address
                or type(readback.sample_ns) is not int or not earliest_sample <= readback.sample_ns <= readback.observed_ns
                or readback.process_alive is not True or readback.sample_committed is not True):
            raise PermissionError("Deep MR probe lacks exact live and durable sample evidence")

    def confirm_probe(self, readback: DeepMrProbeReadback, *, now_ns: int) -> None:
        if self._state is not DeepMrState.PREPARING:
            raise RuntimeError("Deep MR probe confirmation is out of order")
        self._require_probe(readback, now_ns)
        self._require_eligible(self._scope, self._scope.endpoint, self._eligibility, now_ns)
        self._last_sample_ns = readback.sample_ns
        self._last_transition_ns = now_ns
        self._state = DeepMrState.READY

    def authorize_mr(
        self, *, current_scope: DeepMrScope, current_endpoint: RuntimeTargetPreview,
        eligibility: DeepMrEligibility, readback: DeepMrProbeReadback, mr_task: DeepMrTask, now_ns: int,
    ) -> None:
        if self._state is not DeepMrState.READY:
            raise RuntimeError("Deep MR cannot authorize before probe readiness or authorize twice")
        if (type(mr_task) is not DeepMrTask or mr_task.task_id == self._probe_task.task_id
                or mr_task.session_id == self._probe_task.session_id):
            raise ValueError("a distinct exact MR task and session are required")
        self._require_probe(readback, now_ns)
        self._require_eligible(current_scope, current_endpoint, eligibility, now_ns)
        self._mr_task = mr_task
        self._authorized_ns = now_ns
        self._last_transition_ns = now_ns
        self._state = DeepMrState.MR_AUTHORIZED

    def confirm_mr_dispatch(self, readback: DeepMrDispatchReadback, *, now_ns: int) -> None:
        if (self._state not in (DeepMrState.MR_AUTHORIZED, DeepMrState.DRAIN_PENDING)
                or self._authorized_ns is None or self._dispatch is not None):
            raise RuntimeError("Deep MR dispatch confirmation is out of order")
        if type(readback) is not DeepMrDispatchReadback:
            raise TypeError("independent MR dispatch readback required")
        self._require_work(readback.scope, readback.work_unit_id)
        self._require_time(now_ns, observed_ns=readback.observed_ns)
        if (type(readback.mr_task) is not DeepMrTask or readback.mr_task != self._mr_task
                or type(readback.observed_ns) is not int or type(readback.dispatched_ns) is not int
                or not self._authorized_ns <= readback.dispatched_ns <= readback.observed_ns):
            raise PermissionError("MR dispatch evidence differs from the authorized work")
        self._dispatch = readback
        self._last_transition_ns = now_ns
        if self._state is DeepMrState.MR_AUTHORIZED:
            self._state = DeepMrState.MR_DISPATCHED

    def request_stop(self, scope: DeepMrScope, *, work_unit_id: str, stop_id: str, now_ns: int) -> None:
        self._require_work(scope, work_unit_id)
        _require_token(stop_id)
        self._require_time(now_ns)
        if self._stop_id is not None and stop_id != self._stop_id:
            raise PermissionError("Deep MR stop identity changed")
        if self._state is not DeepMrState.CLOSED:
            self._stop_id = stop_id
            self._last_transition_ns = now_ns
            self._state = DeepMrState.DRAIN_PENDING

    def confirm_closed(self, proof: DeepMrDrainReadback, *, now_ns: int) -> None:
        if type(proof) is not DeepMrDrainReadback:
            raise TypeError("exact Deep MR drain readback required")
        self._require_work(proof.scope, proof.work_unit_id)
        if self._state not in (DeepMrState.DRAIN_PENDING, DeepMrState.CLOSED):
            raise RuntimeError("Deep MR must close admission before confirming drain")
        if (type(proof.stop_id) is not str or proof.stop_id != self._stop_id
                or type(proof.probe_task) is not DeepMrTask or proof.probe_task != self._probe_task
                or (proof.mr_task is not None and type(proof.mr_task) is not DeepMrTask)
                or proof.mr_task != self._mr_task):
            raise PermissionError("Deep MR drain evidence belongs to different work")
        self._require_time(now_ns)
        if self._state is DeepMrState.CLOSED:
            if type(proof.observed_ns) is not int or proof.observed_ns < 0 or proof.observed_ns > now_ns:
                raise PermissionError("Deep MR closure observation clock is invalid")
        else:
            if type(proof.observed_ns) is not int:
                raise PermissionError("Deep MR closure observation clock is invalid")
            self._require_time(now_ns, observed_ns=proof.observed_ns)
        expected = None if self._mr_task is None else self._dispatch is not None
        if proof.mr_dispatched is not expected or not all(value is True for value in (
            proof.probe_drained, proof.mr_drained, proof.scheduler_released, proof.raw_sealed, proof.tasks_terminal,
        )):
            raise PermissionError("Deep MR drain or durable terminal evidence is unconfirmed")
        if self._state is DeepMrState.CLOSED:
            if proof != self._close_proof:
                raise PermissionError("Deep MR closure proof changed")
        else:
            self._close_proof = proof
            self._state = DeepMrState.CLOSED
        self._last_transition_ns = now_ns
