"""NetConsole development-only local MCP. No product imports or listener."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, TypedDict

SOURCE = Path(__file__).resolve().parents[2]


class BuildInfo(TypedDict):
    git_sha: str
    branch: str | None
    electron_app_version: str
    evidence: str


def _git_metadata(root: Path, *arguments: str) -> str:
    # A parent MCP host must not redirect these reads to another repository.
    environment = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    environment.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    return subprocess.run(
        ["git", "--no-pager", "-C", str(root), *arguments],
        stdin=subprocess.DEVNULL, capture_output=True, check=True, encoding="utf-8",
        errors="strict", timeout=3, env=environment,
    ).stdout.strip()


def _read_build(root: Path = SOURCE) -> BuildInfo:
    if not (root / ".git").exists():
        raise ValueError("A checked-out NetConsole source tree is required")
    manifest = root / "apps" / "desktop_electron" / "package.json"
    if manifest.is_symlink() or not manifest.resolve().is_relative_to(root) or manifest.stat().st_size > 64 * 1024:
        raise ValueError("Unexpected Electron source manifest")
    package = json.loads(manifest.read_text(encoding="utf-8"))
    version = package.get("version") if package.get("name") == "netconsole-desktop-electron" else None
    sha = _git_metadata(root, "rev-parse", "--verify", "HEAD")
    branch = _git_metadata(root, "rev-parse", "--abbrev-ref", "HEAD")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9][0-9A-Za-z.+-]{0,63}", version):
        raise ValueError("Unrecognized NetConsole Electron package version")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Unexpected Git object ID")
    if branch != "HEAD" and not re.fullmatch(r"[A-Za-z0-9_./-]{1,160}", branch):
        branch = "HEAD"  # Do not echo an unexpected ref name to an agent.
    return {
        "git_sha": sha,
        "branch": None if branch == "HEAD" else branch,
        "electron_app_version": version,
        "evidence": "source_metadata_only",
    }


def make_server() -> Any:
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    server = MCPServer("NetConsole Dev", instructions=(
        "Development checkout only. Tools report source or server-owned state. "
        "No desktop, filesystem, SQL, shell, real data or network access is granted."
    ))

    @server.tool()
    def nc_dev_get_build() -> BuildInfo:
        """Read Git HEAD and the Electron source manifest, not a running product."""
        try:
            return _read_build()
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ToolError("Cannot validate the development checkout") from None

    @server.tool()
    def nc_dev_list_instances() -> dict[str, Any]:
        """Report owned instances only. Never enumerate other running applications."""
        return {"instances": [], "scope": "server_owned_only", "attach_enabled": False,
                "launch_enabled": False, "gui_verified": False}

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stdio", required=True, action="store_true", help="Enable the isolated dev process")
    parser.parse_args()
    make_server().run()


if __name__ == "__main__":
    main()
