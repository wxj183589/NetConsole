"""Fixed first-party Windows product child; Catalog has no product grant reader."""

import sys
from typing import TextIO

from netconsole.backend.v2_persistent_catalog_child import _event, serve_from_parent
from netconsole.backend.v2_product_host_approval import ProductSyslogApprovalProvider, SyslogApprovalBuilder


def serve_product_from_parent(
    control: TextIO, output: TextIO, *, build_syslog_approval: SyslogApprovalBuilder | None = None,
) -> int:
    # A production durable owner must be supplied here by the trusted Python
    # host, never by Electron stdin or the renderer. Until it lands, the
    # protected Catalog remains usable and collection stays unavailable.
    return serve_from_parent(
        control, output, product_approval_provider=ProductSyslogApprovalProvider(build_syslog_approval),
    )


def main() -> int:
    if sys.platform != "win32" or len(sys.argv) != 1:
        _event(sys.stdout, "startup-blocked")
        return 1
    return serve_product_from_parent(sys.stdin, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
