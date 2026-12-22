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
