"""Drive the actual source Electron child protocol on a disposable TEST site."""
import json
import queue
import subprocess
import sys
import threading
from contextlib import closing
from http.client import HTTPConnection
from time import monotonic, sleep

import pytest

from netconsole.backend.electron_runtime import parse_options
from netconsole.core.runtime_environment import test_data_root_base as isolated_base
from netconsole.core.v2_integer_identity import JSON_MAX_SAFE_ID, encode_id
from netconsole.repositories.v2_integer_foundation import initialize_integer_site

TOKEN = "a-development-session-token-only-for-tests"
LAUNCH_ID = "a" * 32
PROGRAM = [sys.executable, "-m", "netconsole.backend.electron_runtime",
           "--dev-mode", "--v2-integer-runtime", "--host", "127.0.0.1", "--port", "0"]


@pytest.fixture(params=(7001, JSON_MAX_SAFE_ID + 1))
def integer_scope(monkeypatch, tmp_path, request):
    monkeypatch.setenv("NETCONSOLE_PROJECT_ROOT", str(tmp_path / "checkout"))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for key in ("NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_V2_REPOSITORY_PROFILE",
                "NETCONSOLE_V2_REPOSITORY_ROOT", "NETCONSOLE_V2_SITE_UUID"):
        monkeypatch.delenv(key, raising=False)
    run = isolated_base() / "_runs" / "electron-integer" / "one"
    run.mkdir(parents=True)
    # The shared app logger resolves its own data path while importing the
    # Electron module. Keep that path on the same disposable TEST base, but
    # separate from the integer site and its four databases.
    log_root = isolated_base() / "_runs" / "electron-integer" / "logger"
    log_root.mkdir()
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(log_root))
    site = initialize_integer_site(run, request.param)
    site.register_device("source-only device")
    with closing(site._open("static", writable=True)) as db, db:
        db.executemany(
            "INSERT INTO devices(device_id,name,kind) VALUES (?,?,'other')",
            ((JSON_MAX_SAFE_ID + 1, "adjacent A"), (JSON_MAX_SAFE_ID + 2, "adjacent B")),
        )
    return site, {"root": str(run), "site_id": encode_id(site.site_id), "launch_id": LAUNCH_ID}


def request(port, route, token=TOKEN, method="GET"):
    conn = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request(method, route, headers={"x-netconsole-session": token} if token else {})
        response = conn.getresponse()
        return response.status, response.getheader("Cache-Control"), response.read()
    finally:
        conn.close()


@pytest.mark.parametrize("args", [
    ["--v2-integer-runtime", "--port", "0"],
    ["--v2-integer-runtime", "--port", "5000", "--dev-mode"],
    ["--v2-integer-runtime", "--port", "0", "--dev-mode", "--allow-production-write"],
])
def test_integer_mode_rejects_nonprivate_options(args):
    with pytest.raises(SystemExit):
        parse_options(args)


def test_integer_mode_accepts_only_a_trusted_loopback_renderer_origin():
    options = parse_options([
        "--dev-mode", "--v2-integer-runtime", "--host", "127.0.0.1", "--port", "0",
        "--renderer-origin", "http://127.0.0.1:5173",
    ])
    assert options.renderer_origin == "http://127.0.0.1:5173"
    with pytest.raises(SystemExit):
        parse_options([
            "--dev-mode", "--v2-integer-runtime", "--host", "127.0.0.1", "--port", "0",
            "--renderer-origin", "http://localhost:5173",
        ])


def test_real_integer_child_admission_reads_static_and_shuts_down(integer_scope):
    site, scope = integer_scope
    before = {p: p.read_bytes() for p in site.directory.glob("*.sqlite3")}
    with subprocess.Popen(PROGRAM, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
        lines = queue.Queue()

        def drain():
            for line in child.stdout:
                if line.startswith("{"):
                    lines.put(json.loads(line))
            lines.put(None)

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        try:
            child.stdin.write(json.dumps({"session_token": TOKEN, "integer_site": scope}) + "\n")
            child.stdin.flush()
            deadline = monotonic() + 55
            while True:
                event = lines.get(timeout=max(0.01, deadline - monotonic()))
                assert event is not None
                if event["event"] == "netconsole.electron_backend.listening":
                    assert event["host"] == "127.0.0.1"
                    port = event["port"]
                    break
            prefix = "/api/v2/integer"
            while True:
                try:
                    reply = request(port, f"{prefix}/ready")
                    break
                except OSError:
                    assert monotonic() < deadline
                    sleep(0.03)
            binding = {"model": "netconsole-v2-integer", "schema_version": 1,
                       "site_id": scope["site_id"], "launch_id": LAUNCH_ID}
            assert reply[:2] == (200, "no-store")
            assert json.loads(reply[2]) == {**binding, "status": "ready"}
            assert json.loads(request(port, f"{prefix}/health")[2]) == {**binding, "status": "ok"}
            assert request(port, f"{prefix}/ready", "")[0] == 401
            assert request(port, f"{prefix}/ready/")[0] == 404
            health = request(port, "/api/health")
            assert health[:2] == (200, "no-store")
            assert json.loads(health[2]) == {
                "status": "ok",
                "version": "v2-integer-test",
                "build_id": "netconsole-v2-integer-1",
            }
            context = request(port, "/api/v1/sites/runtime-context")
            assert context[:2] == (200, "no-store")
            assert json.loads(context[2]) == {
                "active_site_id": scope["site_id"],
                "registry_revision": LAUNCH_ID,
                "sites": [{
                    "site_id": scope["site_id"],
                    "display_name": "V2 Integer TEST",
                    "active": True,
                }],
            }
            catalog = request(
                port,
                f"{prefix}/catalog/devices?site_id={scope['site_id']}&limit=1",
            )
            assert catalog[:2] == (200, "no-store")
            assert json.loads(catalog[2]) == {
                **binding,
                "items": [{
                    "device_id": 1,
                    "name": "source-only device",
                    "kind": "other",
                    "org_id": None,
                    "retired": False,
                }],
                "next_cursor": 1,
                "has_more": True,
            }
            catalog_route = f"{prefix}/catalog/devices?site_id={scope['site_id']}&limit=1&after_id="
            next_page = json.loads(request(port, f"{catalog_route}1")[2])
            assert next_page["items"][0]["device_id"] == "9007199254740992"
            assert next_page["next_cursor"] == "9007199254740992"
            last_page = json.loads(request(port, f"{catalog_route}{next_page['next_cursor']}")[2])
            assert last_page["items"][0]["device_id"] == "9007199254740993"
            assert last_page["next_cursor"] is None and not last_page["has_more"]
            assert request(port, f"{prefix}/catalog/devices")[0] == 422
            assert request(port, f"{prefix}/catalog/devices?site_id=1")[0] == 409
            for invalid in ("01", "9223372036854775808", "9" * 5000):
                assert request(port, f"{prefix}/catalog/devices?site_id={scope['site_id']}&after_id={invalid}")[0] == 400
            assert request(port, f"{prefix}/catalog/devices?site_id={scope['site_id']}", "")[0] == 401
            assert request(port, f"{prefix}/static-snapshot", method="POST")[0] == 405
            assert request(port, f"{prefix}/static-snapshot") == (
                200, "no-store", site.export_static_snapshot(),
            )
            child.stdin.write('{"command":"shutdown"}\n{"command":"exit"}\n')
            child.stdin.flush()
            assert child.wait(timeout=20) == 0
            reader.join(timeout=3)
            events = list(lines.queue)
            assert any(e and e["event"] == "netconsole.electron_backend.shutdown_complete" for e in events)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
    assert {p: p.read_bytes() for p in before} == before


def test_incorrect_integer_site_exits_before_binding(integer_scope):
    _, scope = integer_scope
    completed = subprocess.run(
        PROGRAM, input=json.dumps({"session_token": TOKEN, "integer_site": {**scope, "site_id": 1}}) + "\n",
        capture_output=True, text=True, timeout=55, check=False,
    )
    assert completed.returncode == 3
    events = [json.loads(line) for line in completed.stdout.splitlines() if line.startswith("{")]
    assert "netconsole.electron_backend.startup_failed" in [entry["event"] for entry in events]
    assert "netconsole.electron_backend.listening" not in [entry["event"] for entry in events]
    assert TOKEN not in completed.stdout + completed.stderr
