"""Pure Deep MR qualification; no production reader or runtime is installed.

Only an owner-serialized Core reader may supply input from a real native source.
Its read must be strictly bounded and reject overflow, never trim the window.
It must independently verify that samples are distinct native observations in
one scope-local acquisition stream, not repeated projections, and read the
current high-water mark. All times must use the same monotonic owner clock.
This function cannot verify provenance, read probes or transition to READY.
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import ip_address

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_product_runtime_targets import RuntimeCollectionTarget


@dataclass(frozen=True, slots=True)
class DeepMrGroundScope:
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
            raise ValueError("exact Ground launch required")
        target = self.target
        if type(target) is not RuntimeCollectionTarget or target.kind != "mr" or target.role not in ("PRIMARY", "BACKUP"):
            raise ValueError("exact Ground MR target and role required")
        for value in (target.device_id, target.address_id, target.source_id, target.generation_id, target.local_device_id):
            require_id(value)
        if self.role_revision is not None:
            require_id(self.role_revision)
        endpoint = ip_address(target.address)
        if str(endpoint) != target.address or endpoint.is_unspecified or endpoint.is_multicast or getattr(endpoint, "scope_id", None):
            raise ValueError("usable canonical Ground MR address required")


@dataclass(frozen=True, slots=True)
class DeepMrGroundObservation:
    scope: DeepMrGroundScope
    evidence_id: int
    sequence: int
    observed_ns: int
    online: bool | None
    mainline: bool | None
    ap_id: int | None


class DeepMrQualificationState(StrEnum):
    UNKNOWN = "UNKNOWN"
    OFFLINE = "OFFLINE"
    NOT_MAINLINE = "NOT_MAINLINE"
    LONG_STAY = "LONG_STAY"
    ELIGIBLE = "ELIGIBLE"


@dataclass(frozen=True, slots=True)
class DeepMrQualification:
    state: DeepMrQualificationState
    evidence: DeepMrGroundObservation | None = None
    expires_ns: int | None = None


def qualify_deep_mr(
    scope: DeepMrGroundScope, *, current_scope: DeepMrGroundScope,
    observations: tuple[DeepMrGroundObservation, ...], latest_sequence: int,
    now_ns: int, max_age_ns: int, max_gap_ns: int, long_stay_ns: int, max_observations: int,
) -> DeepMrQualification:
    """Assess a contiguous current window; absence of a switch is not motion evidence."""
    unknown = DeepMrQualification(DeepMrQualificationState.UNKNOWN)
    if (type(now_ns) is not int or now_ns < 0
            or any(type(value) is not int or value <= 0 for value in (max_age_ns, max_gap_ns, long_stay_ns, max_observations))):
        raise ValueError("invalid Deep MR owner clock or qualification limits")
    if (type(scope) is not DeepMrGroundScope or type(current_scope) is not DeepMrGroundScope
            or scope != current_scope or type(observations) is not tuple
            or not 1 <= len(observations) <= max_observations):
        return unknown
    try:
        require_id(latest_sequence)
    except ValueError:
        return unknown
    seen = set()
    previous = None
    for sample in observations:
        if (type(sample) is not DeepMrGroundObservation or type(sample.scope) is not DeepMrGroundScope
                or sample.scope != scope or type(sample.observed_ns) is not int
                or not 0 <= sample.observed_ns <= now_ns
                or (sample.online is not None and type(sample.online) is not bool)
                or (sample.mainline is not None and type(sample.mainline) is not bool)):
            return unknown
        try:
            require_id(sample.evidence_id)
            require_id(sample.sequence)
            if sample.ap_id is not None:
                require_id(sample.ap_id)
        except ValueError:
            return unknown
        if sample.evidence_id in seen or (previous is not None and (
            sample.sequence != previous.sequence + 1
            or not 0 < sample.observed_ns - previous.observed_ns <= max_gap_ns
        )):
            return unknown
        seen.add(sample.evidence_id)
        previous = sample

    latest = observations[-1]
    expires_ns = latest.observed_ns + max_age_ns
    if latest.sequence != latest_sequence or now_ns >= expires_ns:
        return unknown
    if latest.online is False:
        return DeepMrQualification(DeepMrQualificationState.OFFLINE)
    if latest.mainline is False:
        return DeepMrQualification(DeepMrQualificationState.NOT_MAINLINE)
    if (latest.observed_ns - observations[0].observed_ns < long_stay_ns
            or any(row.online is not True or row.mainline is not True or row.ap_id is None for row in observations)):
        return unknown

    # The latest same-AP suffix gives a lower bound for long stay. The last
    # distinct AP observation bounds when the current stay could have started.
    first_same_ns = latest.observed_ns
    for index in range(len(observations) - 2, -1, -1):
        row = observations[index]
        if row.ap_id != latest.ap_id:
            expires_ns = min(expires_ns, row.observed_ns + long_stay_ns)
            break
        first_same_ns = row.observed_ns
    if latest.observed_ns - first_same_ns >= long_stay_ns:
        return DeepMrQualification(DeepMrQualificationState.LONG_STAY)
    if now_ns >= expires_ns:
        return unknown
    return DeepMrQualification(DeepMrQualificationState.ELIGIBLE, latest, expires_ns)
