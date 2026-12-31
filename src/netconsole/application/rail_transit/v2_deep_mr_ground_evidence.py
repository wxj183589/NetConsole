"""Read-only boundary for an owner-held native Ground snapshot; not installed.

Core supplies the context, clock and source under the same owner lock and held
site lease. This boundary checks consistency, not authenticity of arbitrary
DTOs. No production source, authorization, history or READY is provided here.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from sqlite3 import DatabaseError
from threading import Lock
from typing import Protocol

from netconsole.application.rail_transit.v2_deep_mr_eligibility import (
    DeepMrGroundObservation,
    DeepMrGroundScope,
    DeepMrQualification,
    DeepMrQualificationState,
    qualify_deep_mr,
)
from netconsole.core.v2_integer_identity import require_id


@dataclass(frozen=True, slots=True)
class DeepMrGroundReadContext:
    scope: DeepMrGroundScope
    last_consumed_sequence: int
    max_observations: int
    max_age_ns: int
    max_gap_ns: int
    long_stay_ns: int

    def __post_init__(self) -> None:
        if type(self.scope) is not DeepMrGroundScope:
            raise ValueError("exact Core Ground scope required")
        if type(self.last_consumed_sequence) is not int:
            raise ValueError("exact Core Ground replay floor required")
        if self.last_consumed_sequence != 0:
            require_id(self.last_consumed_sequence)
        for value in (self.max_observations, self.max_age_ns, self.max_gap_ns, self.long_stay_ns):
            require_id(value)
        require_id(self.max_observations + 1)


@dataclass(frozen=True, slots=True)
class DeepMrGroundSnapshot:
    current_scope: DeepMrGroundScope
    captured_ns: int
    high_water_sequence: int
    complete: bool
    observations: tuple[DeepMrGroundObservation, ...]


class DeepMrGroundSnapshotReader(Protocol):
    def __call__(self, scope: DeepMrGroundScope, *, limit: int) -> DeepMrGroundSnapshot | None:
        """In one native snapshot read current scope, independent high-water and rows.

        Use the owner's monotonic clock for capture and observation times.
        Read at most limit rows without pagination, deduplication or silently
        trimming the qualification window. Derive high-water independently of
        returned rows. Overflow must be detectable; report loss, truncation,
        timeout or an unproven window as incomplete or unavailable. The owner
        must consume eligible evidence atomically in the same live scope and
        advance its replay floor; this reader does not consume it. Never
        substitute history, replay or client input for native observations.
        """
        ...


def read_deep_mr_ground_eligibility(
    context: DeepMrGroundReadContext, *, read_snapshot: DeepMrGroundSnapshotReader | None,
    monotonic_ns: Callable[[], int],
) -> DeepMrQualification:
    """Run one bounded read and qualify without allocating or authorizing work."""
    unknown = DeepMrQualification(DeepMrQualificationState.UNKNOWN)
    if type(context) is not DeepMrGroundReadContext or read_snapshot is None:
        return unknown
    try:
        started_ns = monotonic_ns()
        if type(started_ns) is not int or started_ns < 0:
            return unknown
        snapshot = read_snapshot(context.scope, limit=context.max_observations + 1)
        now_ns = monotonic_ns()
    except (DatabaseError, OSError, RuntimeError, ValueError):
        return unknown
    if (type(now_ns) is not int or now_ns < started_ns or type(snapshot) is not DeepMrGroundSnapshot
            or type(snapshot.captured_ns) is not int or not started_ns <= snapshot.captured_ns <= now_ns
            or snapshot.complete is not True or type(snapshot.current_scope) is not DeepMrGroundScope
            or snapshot.current_scope != context.scope or type(snapshot.observations) is not tuple
            or not 1 <= len(snapshot.observations) <= context.max_observations):
        return unknown
    try:
        high_water = require_id(snapshot.high_water_sequence)
    except ValueError:
        return unknown
    latest = snapshot.observations[-1]
    if (high_water <= context.last_consumed_sequence or type(latest) is not DeepMrGroundObservation
            or type(latest.observed_ns) is not int or latest.observed_ns > snapshot.captured_ns):
        return unknown
    return qualify_deep_mr(
        context.scope, current_scope=snapshot.current_scope, observations=snapshot.observations,
        latest_sequence=high_water, now_ns=now_ns, max_observations=context.max_observations,
        max_age_ns=context.max_age_ns, max_gap_ns=context.max_gap_ns, long_stay_ns=context.long_stay_ns,
    )


class DeepMrGroundEvidenceConsumer:
    """One shared replay cursor for an exact live scope, using the existing Owner lock.

    Call from outside that non-reentrant lock. The owner must use the same
    instance for every contender in this scope and retain the cursor for its
    lifetime; creating a second cursor or resetting its floor is not safe.
    The bounded snapshot source must not reenter the owner, wait for a worker,
    or perform unbounded I/O while the owner lock is held. This primitive does
    not install a source or transition the dispatch gate.
    """

    def __init__(
        self, context: DeepMrGroundReadContext, *, owner_lock: Lock,
        monotonic_ns: Callable[[], int], read_snapshot: DeepMrGroundSnapshotReader | None,
    ) -> None:
        if type(context) is not DeepMrGroundReadContext or type(owner_lock) is not Lock:
            raise TypeError("exact Core context and existing non-reentrant Owner lock required")
        self._context = context
        self._owner_lock = owner_lock
        self._monotonic_ns = monotonic_ns
        self._read_snapshot = read_snapshot
        self._last_clock_ns = -1

    def _checked_clock(self) -> int:
        now_ns = self._monotonic_ns()
        if type(now_ns) is not int or now_ns < self._last_clock_ns or now_ns < 0:
            raise ValueError("Deep MR owner monotonic clock regressed or is invalid")
        self._last_clock_ns = now_ns
        return now_ns

    def consume(self, scope: DeepMrGroundScope) -> DeepMrQualification:
        with self._owner_lock:
            if type(scope) is not DeepMrGroundScope or scope != self._context.scope:
                return DeepMrQualification(DeepMrQualificationState.UNKNOWN)
            result = read_deep_mr_ground_eligibility(
                self._context, read_snapshot=self._read_snapshot, monotonic_ns=self._checked_clock,
            )
            if result.state is DeepMrQualificationState.ELIGIBLE:
                assert result.evidence is not None
                self._context = replace(self._context, last_consumed_sequence=result.evidence.sequence)
            return result
