"""Host-only factory for a pre-approved persistent V2 Quick Ping run."""

from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import TrustedQuickPingFactsApproval
from netconsole.backend.electron_integer_quick_ping import IntegerQuickPingDesktopApplication


class TrustedQuickPingApplicationFactory:
    """Keep operator approval in the host; renderer requests never create it."""

    def __init__(self, approval: TrustedQuickPingFactsApproval):
        if type(approval) is not TrustedQuickPingFactsApproval:
            raise PermissionError("operator Quick Ping approval is required")
        self._approval = approval
        self._used = False

    def __call__(self) -> IntegerQuickPingDesktopApplication:
        if self._used:
            raise RuntimeError("operator Quick Ping approval was already used")
        self._used = True
        return IntegerQuickPingDesktopApplication(self._approval)

    @property
    def device_id(self) -> int:
        return self._approval.start.scope.approved_request.device_id
