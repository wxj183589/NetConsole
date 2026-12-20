import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.dev.nc_dev_capabilities import SOURCE, DevCapabilities, _read_build


def test_source_metadata_fixed_scope(monkeypatch, tmp_path):
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "foreign"))
    result = _read_build()
    assert len(result["git_sha"]) == 40
    assert result["evidence"] == "source_metadata_only"
    assert result["electron_app_version"]
    assert "path" not in result


def test_dev_server_not_selected_by_product_package_configuration():
    package = json.loads((SOURCE / "apps/desktop_electron/package.json").read_text(encoding="utf-8"))
    assert set(package["build"]["files"]) == {"dist/main/**/*", "dist/preload/**/*", "package.json"}
    assert "nc_dev_mcp" not in json.dumps(package["build"])
    config = (SOURCE / "pyproject.toml").read_text(encoding="utf-8")
    assert 'where = ["src"]' in config
    assert "mcp==" not in config


def test_server_does_not_start_by_default():
    script = SOURCE / "scripts/dev/nc_dev_mcp.py"
    result = subprocess.run([sys.executable, str(script)], timeout=8, capture_output=True)
    assert result.returncode == 2
    assert not result.stdout


def test_capabilities_run_without_transport_and_network_switch_is_rejected():
    capabilities = DevCapabilities()
    assert capabilities.get_build() == _read_build()
    assert capabilities.list_instances()["scope"] == "server_owned_only"
    script = SOURCE / "scripts/dev/nc_dev_mcp.py"
    result = subprocess.run([sys.executable, str(script), "--stdio", "--http"],
                            timeout=8, capture_output=True)
    assert result.returncode == 2
    assert not result.stdout


@pytest.mark.skipif(importlib.util.find_spec("mcp") is None, reason="requires separate verified Dev MCP SDK")
def test_real_mcp_stdio_discovers_and_calls_without_data_access():
    from mcp import Client, StdioServerParameters

    async def smoke():
        options = StdioServerParameters(
            command=sys.executable,
            args=[str(SOURCE / "scripts/dev/nc_dev_mcp.py"), "--stdio"],
            env={k: os.environ[k] for k in ("PYTHONPATH",) if k in os.environ},
        )
        async with Client(options) as client:
            tools = await client.list_tools()
            assert {x.name for x in tools.tools} == {"nc_dev_get_build", "nc_dev_list_instances"}
            meta = await client.call_tool("nc_dev_get_build", {})
            assert not meta.is_error
            assert meta.structured_content == _read_build()
            instances = await client.call_tool("nc_dev_list_instances", {})
            assert instances.structured_content["instances"] == []
            assert instances.structured_content["gui_verified"] is False

    asyncio.run(asyncio.wait_for(smoke(), timeout=15))
