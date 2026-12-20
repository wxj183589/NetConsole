"""Local stdio adapter for NetConsole Dev, never imported by the product."""

from __future__ import annotations

import argparse
import subprocess
from typing import Any

if __package__:
    from .nc_dev_capabilities import BuildInfo, DevCapabilities
else:
    from nc_dev_capabilities import BuildInfo, DevCapabilities


def make_server(capabilities: DevCapabilities | None = None) -> Any:
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    capabilities = capabilities if capabilities is not None else DevCapabilities()
    server = MCPServer("NetConsole Dev", instructions=(
        "Development checkout only. Tools report source or server-owned state. "
        "No desktop, filesystem, SQL, shell, real data or network access is granted."
    ))

    @server.tool()
    def nc_dev_get_build() -> BuildInfo:
        """Read Git HEAD and the Electron source manifest, not a running product."""
        try:
            return capabilities.get_build()
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ToolError("Cannot validate the development checkout") from None

    @server.tool()
    def nc_dev_list_instances() -> dict[str, Any]:
        """Report owned instances only. Never enumerate other running applications."""
        return capabilities.list_instances()

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stdio", required=True, action="store_true", help="Enable the isolated dev process")
    parser.parse_args()
    make_server().run()


if __name__ == "__main__":
    main()
