"""Drive the real Electron Python child protocol without a renderer or collectors."""
import json
import os
import queue
import subprocess
import sys
import threading
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import UUID

import pytest

from netconsole.backend.api.main import DESKTOP_SESSION_HEADER
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.repositories.v2_shadow import Shadow

pytestmark = pytest.mark.skipif(os.name != "posix", reason="private POSIX TEST replay only")

_HANDSHAKE = "synthetic-electron-session-abcdefghijklmnopqrstuvwxyz"
_SITE = str(UUID(int=1))
_PROGRAM = [sys.executable, "-m", "netconsole.backend.electron_runtime", "--port", "0"]
_MODE = ["--dev-mode", "--v2-repository-replay"]


@pytest.fixture
def replay_env(monkeypatch):
    base = repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "electron-v2-repository"
    base.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=base) as temporary:
        run = Path(temporary)
        active = run / "active"
        active.mkdir(mode=0o700)
        repo = run / "v2-shadow"
        for name in ("NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_RUNTIME_ROOT", "NETCONSOLE_V2_REPOSITORY_PROFILE",
                     "NETCONSOLE_V2_H3C_CAPTURE_ROOT", "NETCONSOLE_V2_H3C_SITE_KEY"):
            monkeypatch.delenv(name, raising=False)
        for name, value in {
            "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_STORAGE_MODE": "isolated_test",
            "NETCONSOLE_COLLECTION_MODE": "disabled", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
            "NETCONSOLE_DATA_ROOT": str(active), "NETCONSOLE_V2_REPOSITORY_ROOT": str(repo),
            "NETCONSOLE_V2_SITE_UUID": _SITE,
        }.items():
            monkeypatch.setenv(name, value)
        Shadow(repo, _SITE).create()
        yield active, repo


def _events(stdout):
    return [json.loads(line) for line in stdout.splitlines() if line.startswith("{")]


def _handshake():
    return json.dumps({"session_token": _HANDSHAKE}) + "\n"


def _snapshot(repo):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in repo.iterdir()}


def _request(port, path, method="GET", token=_HANDSHAKE):
    with_connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        headers = {DESKTOP_SESSION_HEADER: token} if token else {}
        with_connection.request(method, path, headers=headers)
        result = with_connection.getresponse()
        return result.status, result.read()
    finally:
        with_connection.close()


def test_actual_electron_backend_subprocess_replays_only_repository_metadata(replay_env):
    active, repo = replay_env
    before = _snapshot(repo)
    with subprocess.Popen(
        _PROGRAM + _MODE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as process:
        lines = queue.Queue()

        def drain():
            for line in process.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=drain, daemon=True).start()
        try:
            process.stdin.write(_handshake())
            process.stdin.flush()
            deadline = monotonic() + 20
            announcement = None
            while monotonic() < deadline:
                line = lines.get(timeout=max(0.01, deadline - monotonic()))
                assert line is not None, "child exited before announcing its listener"
                found = [
                    event for event in _events(line)
                    if event["event"] == "netconsole.electron_backend.listening"
                ]
                if found:
                    announcement = found[0]
                    break
            assert announcement is not None and announcement["host"] == "127.0.0.1"
            port = announcement["port"]
            while monotonic() < deadline:
                try:
                    status, health = _request(port, "/api/health")
                    break
                except OSError:
                    sleep(0.02)
            else:
                pytest.fail("loopback health did not become ready")
            assert status == 200 and json.loads(health) == {
                "status": "ok", "runtime": "v2_repository_replay",
            }
            path = f"/api/v2/sites/{_SITE}/repository"
            assert _request(port, path, token=None)[0] == 401
            assert _request(port, path, token="wrong-token")[0] == 401
            status, result = _request(port, path)
            assert status == 200 and json.loads(result)["site_id"] == _SITE
            assert _request(port, f"/api/v2/sites/{UUID(int=2)}/repository")[0] == 404
            assert _request(port, path, method="POST")[0] == 405
            assert _request(port, "/api/rail-transit/ground-unattended/start", method="POST")[0] == 404
            assert _request(port, "/openapi.json")[0] == 404
            process.stdin.write('{"command":"shutdown"}\n{"command":"exit"}\n')
            process.stdin.flush()
            assert process.wait(timeout=10) == 0
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    assert _snapshot(repo) == before and not any(active.iterdir())


@pytest.mark.parametrize("case", ["default", "collection", "persistent", "production", "nonempty", "alias", "wrong-pin", "permissions",
                                   "production-flag"])
def test_actual_electron_backend_rejects_ineligible_replay_before_listen(replay_env, monkeypatch, case):
    active, repo = replay_env
    mode = _MODE
    if case == "default":
        mode = []
    elif case == "collection":
        monkeypatch.delenv("NETCONSOLE_COLLECTION_MODE")
    elif case == "persistent":
        monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    elif case == "production":
        monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    elif case == "nonempty":
        (active / "keep").touch()
    elif case == "alias":
        alias = active.with_name("alias")
        alias.symlink_to(active)
        monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(alias))
    elif case == "wrong-pin":
        monkeypatch.setenv("NETCONSOLE_V2_SITE_UUID", str(UUID(int=2)))
    elif case == "permissions":
        active.chmod(0o755)
    elif case == "production-flag":
        mode = [*_MODE, "--allow-production-write"]
    before = _snapshot(repo)
    process = subprocess.run(_PROGRAM + mode, input=_handshake(), capture_output=True, text=True, timeout=20, check=False)
    assert process.returncode == (2 if case == "production-flag" else 3), process.stderr
    events = _events(process.stdout)
    assert not any(event["event"].endswith(".listening") for event in events)
    if case != "production-flag":
        assert events == [{
            "event": "netconsole.electron_backend.startup_failed",
            "message": (
                "V2 repository settings require the isolated TEST backend, not Electron Desktop"
                if case == "default" else "V2 repository replay startup refused or failed"
            ),
        }]
    assert _snapshot(repo) == before
    assert sorted(p.name for p in active.iterdir()) == (["keep"] if case == "nonempty" else [])


@pytest.mark.parametrize("packaged,args", [
    (True, _MODE),
    (False, [*_MODE, "--allow-production-write"]),
    (False, ["--v2-repository-replay"]),
])
def test_parse_refuses_unsupported_replay_without_changing_production_guard(monkeypatch, packaged, args):
    from netconsole.backend import electron_runtime

    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setattr(electron_runtime, "is_packaged_runtime", lambda: packaged)
    with pytest.raises(SystemExit) as error:
        electron_runtime.parse_options(["--port", "0", *args])
    assert error.value.code == 2
    assert os.environ["NETCONSOLE_ALLOW_PRODUCTION_WRITE"] == "0"
