"""The same session gate can be reused without constructing legacy storage."""
import os
from pathlib import Path
import subprocess
import sys

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from netconsole.backend.desktop_session import (
    DESKTOP_SESSION_COOKIE,
    DESKTOP_SESSION_HEADER,
    DesktopSessionMiddleware,
)


def test_import_has_no_legacy_path_resolution_even_without_data_root():
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("NETCONSOLE_")}
    source = Path(__file__).resolve().parents[1] / "src"
    script = """
import sys
sys.path.insert(0, sys.argv[1])
from netconsole.backend.desktop_session import DesktopSessionMiddleware
assert 'netconsole.backend.api.main' not in sys.modules
assert 'netconsole.core.app_logger' not in sys.modules
assert 'netconsole.core.paths' not in sys.modules
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", script, str(source)], check=True, env=env)


def test_desktop_session_existing_header_cookie_and_bypass_contract():
    token = "synthetic-desktop-session-test-value"
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token=token)

    @app.get("/probe")
    def probe(request: Request):
        return {"authenticated": request.state.desktop_session_authenticated}

    with TestClient(app) as client:
        assert client.get("/probe").status_code == 401
        assert client.get("/probe", headers={DESKTOP_SESSION_HEADER: "wrong"}).status_code == 401
        assert client.get("/probe", headers={DESKTOP_SESSION_HEADER: token}).json() == {"authenticated": True}
        client.cookies.set(DESKTOP_SESSION_COOKIE, token)
        assert client.get("/probe").json() == {"authenticated": True}
        client.cookies.clear()
        assert client.get("/__desktop_session").status_code == 404
        assert client.get("/api/rail-transit/online-mr-control/test").json()["error"]["code"] == (
            "ONLINE_MR_WEB_AUTH_REQUIRED"
        )
    # Keep backwards-compatible source imports used by current Electron runtime.
    from netconsole.backend.api import main

    assert main.DesktopSessionMiddleware is DesktopSessionMiddleware
    assert main.DESKTOP_SESSION_HEADER == DESKTOP_SESSION_HEADER
    assert main.DESKTOP_SESSION_COOKIE == DESKTOP_SESSION_COOKIE
