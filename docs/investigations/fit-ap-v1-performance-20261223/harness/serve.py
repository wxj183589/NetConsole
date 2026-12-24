"""Run the real FastAPI backend (SERVER mode) on 127.0.0.1 against a seeded data root."""

from __future__ import annotations

import sys

import uvicorn

from netconsole.core import tool_path_resolver

# The sandbox is Linux; only the built-in iperf/ipop path lookup is Windows-only.
tool_path_resolver.platform_tools_dir_name = lambda **_kwargs: "windows-x64"

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode

if __name__ == "__main__":
    port = int(sys.argv[1])
    app = create_app(RuntimeMode.SERVER, paths=PathResolver())
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
