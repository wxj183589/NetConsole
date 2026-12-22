"""Host-only FIT-AP target admission over the existing protected V2 Static lease."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from ipaddress import ip_address

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, _reserve_persistent_v2_collector,
)
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_persistent_fit_ap_target import IntegerFitApRequest, _read_current_fit_ap_address


@dataclass(frozen=True, slots=True)
class TrustedFitApTargetApproval:
    """Exact endpoint selected by the trusted host, not a renderer payload."""

    reservation: ApprovedV2CollectorReservation
    request: IntegerFitApRequest
    approved_address: str

    def __post_init__(self) -> None:
        if (
            type(self.reservation) is not ApprovedV2CollectorReservation
            or type(self.request) is not IntegerFitApRequest
            or self.reservation.enrollment.site_id != self.request.site_id
            or type(self.approved_address) is not str or "%" in self.approved_address
        ):
            raise ValueError("FIT-AP requires an exact operator-approved integer target in its selected site")
        endpoint = ip_address(self.approved_address)
        if (
            str(endpoint) != self.approved_address or endpoint.is_unspecified or endpoint.is_multicast
            or self.approved_address == "255.255.255.255"
        ):
            raise ValueError("FIT-AP requires a canonical usable IP address")


@contextmanager
def hold_persistent_fit_ap_target(
    approval: TrustedFitApTargetApproval,
) -> Iterator[IntegerFitApRequest]:
    """Hold checked parent/address/generation while the host owns the guard.

    The explicit integer request is also the scope for later Raw and Facts
    attribution. This does not authorize network commands or any writes; a
    caller must separately own those capabilities and recheck on any later
    publication outside this context.
    """
    if runtime_mode() is not RuntimeMode.DESKTOP or type(approval) is not TrustedFitApTargetApproval:
        raise PermissionError("FIT-AP needs a trusted Desktop target approval")
    with _reserve_persistent_v2_collector(approval.reservation) as site:
        if _read_current_fit_ap_address(site, approval.request) != approval.approved_address:
            raise PermissionError("approved FIT-AP target is not current in its scoped AC and source generation")
        yield approval.request
