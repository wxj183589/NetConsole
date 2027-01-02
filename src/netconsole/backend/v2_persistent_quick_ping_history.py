"""Host-owned read-only Quick Ping History capability for the product API."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
import re

from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    TrustedQuickPingCompletedReadApproval, TrustedQuickPingFactsApproval,
    read_completed_quick_ping_history, read_persisted_quick_ping_task_state, read_published_quick_ping_facts,
)
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_quick_ping_facts import PublishedQuickPingFact
from netconsole.repositories.v2_persistent_quick_ping_admission import QuickPingAdmission


@dataclass(frozen=True, slots=True)
class TrustedQuickPingHistoryReader:
    """Read a completed task using the same independently approved launch."""

    approval: TrustedQuickPingFactsApproval
    revalidate: Callable[[], TrustedQuickPingFactsApproval] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if type(self.approval) is not TrustedQuickPingFactsApproval:
            raise TypeError("Quick Ping History requires independent Host approval")
        if self.revalidate is not None and not callable(self.revalidate):
            raise TypeError("invalid Quick Ping History authority revalidation")

    def matches(self, enrollment: TrustedV2CatalogEnrollment, launch_id: str) -> bool:
        return (
            self.approval.start.scope.reservation.enrollment == enrollment
            and self.approval.launch_id == launch_id
        )

    def task_state(self) -> str:
        if self.revalidate is not None and self.revalidate() != self.approval:
            raise PermissionError("Quick Ping task authority changed")
        return read_persisted_quick_ping_task_state(self.approval)

    def read(self) -> tuple[PublishedQuickPingFact, ...]:
        if self.revalidate is not None and self.revalidate() != self.approval:
            raise PermissionError("Quick Ping History authority changed")
        return read_published_quick_ping_facts(self.approval)


@dataclass(frozen=True, slots=True)
class TrustedQuickPingPriorRunApproval:
    """Host evidence of one persisted launch, scoped to the current product launch."""

    audience_launch_id: str
    completed: TrustedQuickPingCompletedReadApproval

    def __post_init__(self) -> None:
        if (
            type(self.completed) is not TrustedQuickPingCompletedReadApproval
            or type(self.audience_launch_id) is not str
            or len(self.audience_launch_id) != 32
            or any(char not in "0123456789abcdef" for char in self.audience_launch_id)
            or self.audience_launch_id == self.completed.prior_launch_id
        ):
            raise ValueError("Quick Ping prior-run evidence requires distinct prior and audience launches")



@dataclass(frozen=True, slots=True)
class VerifiedQuickPingPriorHistory:
    """The exact historical target and Facts returned under the same verified Host approval."""

    target: QuickPingAdmission
    probes: tuple[PublishedQuickPingFact, ...]

def read_prior_quick_ping_history(
    enrollment: TrustedV2CatalogEnrollment,
    *,
    current_launch_id: str,
    prior_launch_id: str,
    task_id: int,
    session_id: int,
    read_host_approval: Callable[[], TrustedQuickPingPriorRunApproval | None],
    include_target: bool = False,
) -> tuple[PublishedQuickPingFact, ...] | VerifiedQuickPingPriorHistory:
    """Consume independently reloaded Host evidence; request fields never issue approval.

    The caller supplies the authenticated current enrollment and launch; only the
    prior launch and exact task/session IDs may originate in a renderer request.
    An independent Host reader for prior-run evidence must be installed before
    exposing this to an HTTP caller.
    """
    if (
        type(enrollment) is not TrustedV2CatalogEnrollment
        or type(prior_launch_id) is not str
        or type(current_launch_id) is not str
        or any(type(value) is not int or value <= 0 for value in (task_id, session_id))
    ):
        raise PermissionError("Quick Ping prior-run scope is invalid")
    approval = read_host_approval()
    if type(approval) is not TrustedQuickPingPriorRunApproval:
        raise PermissionError("independent Quick Ping prior-run approval is required")
    run = approval.completed
    admitted = run.admitted
    if (
        approval.audience_launch_id != current_launch_id
        or run.prior_launch_id != prior_launch_id
        or run.reservation.enrollment != enrollment
        or (admitted.task_id, admitted.session_id) != (task_id, session_id)
    ):
        raise PermissionError("Quick Ping prior-run scope changed")
    probes = read_completed_quick_ping_history(run)
    return VerifiedQuickPingPriorHistory(run.request, probes) if include_target else probes


@dataclass(frozen=True, slots=True)
class TrustedQuickPingPriorRunReader:
    """Pin the product audience to a first-party read-only Host intent loader."""

    enrollment: TrustedV2CatalogEnrollment
    current_launch_id: str
    prior_launch_id: str
    read_proof: Callable[[str, int, int], VerifiedQuickPingPriorHistory] = field(repr=False)
    read_raw: Callable[[int, int, int, str], bytes] = field(repr=False)

    def __post_init__(self) -> None:
        if (type(self.enrollment) is not TrustedV2CatalogEnrollment
                or type(self.prior_launch_id) is not str or re.fullmatch(r"[a-f0-9]{32}", self.prior_launch_id) is None
                or self.prior_launch_id == self.current_launch_id or not callable(self.read_proof)
                or not callable(self.read_raw)):
            raise TypeError("Quick Ping prior-run reader requires independently bound Host intent")

    def matches(self, enrollment: TrustedV2CatalogEnrollment, launch_id: str) -> bool:
        return self.enrollment == enrollment and self.current_launch_id == launch_id


_RECEIVE_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def parse_quick_ping_history_range(
    received_from: str | None, received_before: str | None,
) -> tuple[datetime, datetime] | None:
    """Validate a paired offset-aware receive window before accessing the store."""
    if received_from is None and received_before is None:
        return None
    if any(
        type(value) is not str or _RECEIVE_TIMESTAMP.fullmatch(value) is None
        for value in (received_from, received_before)
    ):
        raise ValueError("Quick Ping History requires a paired RFC3339 receive range")
    start, end = (
        datetime.fromisoformat(value.replace("t", "T").replace("z", "Z"))
        for value in (received_from, received_before)
    )
    if start >= end:
        raise ValueError("Quick Ping History receive range must be nonempty and increasing")
    return start, end


def page_verified_quick_ping_history(
    probes: tuple[PublishedQuickPingFact, ...], *, after: int | None, limit: int,
    received_range: tuple[datetime, datetime] | None = None,
) -> tuple[tuple[PublishedQuickPingFact, ...], int | None]:
    """Page only after the entire approved run was cold-verified."""
    if (
        type(limit) is not int or not 1 <= limit <= 3
        or (after is not None and (type(after) is not int or not 0 <= after <= 2))
        or tuple(probe.probe_sequence for probe in probes) != (0, 1, 2)
    ):
        raise ValueError("Quick Ping History page requires a verified ordered three-probe run")
    # Sequence remains authoritative for stable pagination even when the
    # observed UTC clock moves backward during the original capture.
    eligible = tuple(
        probe for probe in probes
        if (after is None or probe.probe_sequence > after)
        and (
            received_range is None
            or received_range[0] <= datetime.fromisoformat(probe.received_at) < received_range[1]
        )
    )
    page = eligible[:limit]
    return page, page[-1].probe_sequence if len(eligible) > limit else None
