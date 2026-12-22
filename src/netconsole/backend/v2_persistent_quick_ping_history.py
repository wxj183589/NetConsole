"""Host-owned read-only Quick Ping History capability for the product API."""

from collections.abc import Callable
from dataclasses import dataclass, field

from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    TrustedQuickPingFactsApproval, read_published_quick_ping_facts,
)
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_quick_ping_facts import PublishedQuickPingFact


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

    def read(self) -> tuple[PublishedQuickPingFact, ...]:
        if self.revalidate is not None and self.revalidate() != self.approval:
            raise PermissionError("Quick Ping History authority changed")
        return read_published_quick_ping_facts(self.approval)


@dataclass(frozen=True, slots=True)
class TrustedQuickPingPriorRunApproval:
    """Host evidence of one persisted launch, scoped to the current product launch."""

    audience_launch_id: str
    completed: TrustedQuickPingFactsApproval

    def __post_init__(self) -> None:
        if (
            type(self.completed) is not TrustedQuickPingFactsApproval
            or type(self.audience_launch_id) is not str
            or len(self.audience_launch_id) != 32
            or any(char not in "0123456789abcdef" for char in self.audience_launch_id)
            or self.audience_launch_id == self.completed.launch_id
        ):
            raise ValueError("Quick Ping prior-run evidence requires distinct prior and audience launches")


def read_prior_quick_ping_history(
    enrollment: TrustedV2CatalogEnrollment,
    *,
    current_launch_id: str,
    prior_launch_id: str,
    task_id: int,
    session_id: int,
    read_host_approval: Callable[[], TrustedQuickPingPriorRunApproval | None],
) -> tuple[PublishedQuickPingFact, ...]:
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
    admitted = run.start.approved_admission
    if (
        approval.audience_launch_id != current_launch_id
        or run.launch_id != prior_launch_id
        or run.start.scope.reservation.enrollment != enrollment
        or (admitted.task_id, admitted.session_id) != (task_id, session_id)
    ):
        raise PermissionError("Quick Ping prior-run scope changed")
    return read_published_quick_ping_facts(run)
