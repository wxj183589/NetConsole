"""Host-only factory for a pre-approved persistent V2 Syslog application."""

from netconsole.application.rail_transit.v2_integer_syslog_desktop import TrustedIntegerSyslogDesktopApproval
from netconsole.backend.electron_integer_syslog import IntegerSyslogDesktopApplication


class TrustedSyslogApplicationFactory:
    """Keep listener settings and Raw/Facts ownership outside renderer requests."""

    def __init__(self, approval: TrustedIntegerSyslogDesktopApproval):
        if type(approval) is not TrustedIntegerSyslogDesktopApproval:
            raise PermissionError("operator Syslog approval is required")
        self._approval = approval
        self._application = None

    def __call__(self) -> IntegerSyslogDesktopApplication:
        if self._application is None:
            self._application = IntegerSyslogDesktopApplication(self._approval)
        return self._application
