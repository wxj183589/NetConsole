"""Drive the actual source Electron child protocol on a disposable TEST site."""
import hashlib
import json
import queue
import socket
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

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
            assert request(port, f"{prefix}/syslog/status")[0] == 404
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


def test_integer_runtime_native_device_crud_is_scoped_and_keeps_addresses_independent(integer_scope):
    from netconsole.backend.electron_runtime import _build_integer_runtime

    site, scope = integer_scope
    station = site.register_organization("TEST station", "station")
    app = _build_integer_runtime(TOKEN, scope)
    headers = {"x-netconsole-session": TOKEN}
    with TestClient(app) as client:
        payload = {
            "name": "managed switch", "kind": "switch", "org_id": str(station),
            "primary_address": "192.0.2.41", "backup_address": None,
        }
        created = client.post(
            "/api/v2/integer/catalog/devices", params={"site_id": scope["site_id"]},
            headers=headers, json=payload,
        )
        assert created.status_code == 200
        device_id = created.json()["device_id"]
        updated = {
            "name": "managed switch renamed", "kind": "switch", "org_id": None,
        }
        assert client.put(
            f"/api/v2/integer/catalog/devices/{device_id}",
            params={"site_id": scope["site_id"]}, headers=headers, json=updated,
        ).status_code == 200
        detail = client.get(
            f"/api/v2/integer/catalog/devices/{device_id}",
            params={"site_id": scope["site_id"]}, headers=headers,
        )
        assert detail.status_code == 200
        body = detail.json()
        assert body["device"]["name"] == "managed switch renamed"
        assert body["device"]["org_id"] is None
        assert [(row["role"], row["address"]) for row in body["addresses"]["items"]] == [
            ("PRIMARY", "192.0.2.41"),
        ]
        address_id = body["addresses"]["items"][0]["address_id"]
        unsafe = {
            **payload, "name": "managed switch renamed", "org_id": None,
            "primary_address": None, "backup_address": "2001:db8::41",
        }
        refused = client.put(
            f"/api/v2/integer/catalog/devices/{device_id}",
            params={"site_id": scope["site_id"]}, headers=headers, json=unsafe,
        )
        assert refused.status_code == 400
        assert client.get(
            f"/api/v2/integer/catalog/devices/{device_id}",
            params={"site_id": scope["site_id"]}, headers=headers,
        ).json()["addresses"]["items"][0]["address_id"] == address_id
        assert client.delete(
            f"/api/v2/integer/catalog/devices/{device_id}",
            params={"site_id": scope["site_id"]}, headers=headers,
        ).json()["retired"] is True
        assert client.get(
            "/api/v2/integer/catalog/devices",
            params={"site_id": scope["site_id"], "device_id": device_id}, headers=headers,
        ).json()["items"][0]["retired"] is True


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

@contextmanager
def running_syslog_child(scope, *, token=TOKEN, capability="c" * 48, run_id=19):
    authorization = {
        "site_id": scope["site_id"], "launch_id": scope["launch_id"],
        "run_id": run_id, "session_id": 20, "stream_id": 21, "start_capability": capability,
    }
    with subprocess.Popen(PROGRAM, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
        events = queue.Queue()

        def drain():
            for line in child.stdout:
                if line.startswith("{"):
                    events.put(json.loads(line))
            events.put(None)

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        try:
            child.stdin.write(json.dumps({
                "session_token": token, "integer_site": scope, "integer_syslog": authorization,
            }) + "\n")
            child.stdin.flush()
            deadline = monotonic() + 55
            while True:
                event = events.get(timeout=max(0.01, deadline - monotonic()))
                assert event is not None
                if event["event"] == "netconsole.electron_backend.listening":
                    port = event["port"]
                    break
            while True:
                try:
                    assert request(port, "/api/v2/integer/ready", token=token)[0] == 200
                    break
                except OSError:
                    assert monotonic() < deadline
                    sleep(0.03)
            query = f"?site_id={scope['site_id']}&launch_id={scope['launch_id']}"
            yield port, query
            child.stdin.write('{"command":"shutdown"}\n{"command":"exit"}\n')
            child.stdin.flush()
            assert child.wait(timeout=20) == 0
            reader.join(timeout=3)
            assert any(e and e["event"] == "netconsole.electron_backend.shutdown_complete" for e in list(events.queue))
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


@pytest.mark.parametrize("explicit_stop", (True, False))
def test_integer_syslog_real_child_one_use_and_no_cross_launch_writes(integer_scope, monkeypatch, explicit_stop):
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    site, scope = integer_scope
    scope_b = {**scope, "launch_id": "b" * 32}
    token_b = "distinct-desktop-session-token-for-second-child"
    capability_a = "c" * 48
    capability_b = "d" * 48
    root = site.directory / "integer-syslog"
    prefix = "/api/v2/integer/syslog"

    def call(port, action, query, *, token=TOKEN, capability=None):
        headers = {"x-netconsole-session": token}
        if capability is not None:
            headers["x-netconsole-syslog-start"] = capability
        with closing(HTTPConnection("127.0.0.1", port, timeout=4)) as connection:
            connection.request("GET" if action in {"status", "history"} else "POST", f"{prefix}/{action}{query}", headers=headers)
            response = connection.getresponse()
            return response.status, response.getheader("Cache-Control"), json.loads(response.read())

    def wait_facts(port, query, count):
        deadline = monotonic() + 4
        while True:
            code, cache, state = call(port, "status", query)
            assert (code, cache) == (200, "no-store")
            if state["confirmed_facts"] == count:
                return
            assert monotonic() < deadline
            sleep(0.025)

    history_args = "&run_id=19&session_id=20&start_ns=0&end_ns=9223372036854775807&limit=1"
    udp = b"<189>integer app UDP synthetic sample"
    tcp = b"<188>integer app TCP synthetic sample"
    with running_syslog_child(scope) as (port, query):
        assert call(port, "status", query) == (200, "no-store", {
            "state": "READY", "port": None, "confirmed_facts": 0,
        })
        assert call(port, "start", query, token=token_b, capability=capability_a)[0] == 401
        assert call(port, "start", query, capability=capability_b)[0] == 403
        assert call(port, "start", query.replace(f"site_id={scope['site_id']}", "site_id=1"), capability=capability_a)[0] == 409
        assert call(port, "start", query.replace(LAUNCH_ID, "b" * 32), capability=capability_a)[0] == 409
        assert call(port, "history", query + history_args, token=token_b)[0] == 401
        assert call(port, "history", query + history_args)[0] == 409
        assert not root.exists()

        code, cache, state = call(port, "start", query, capability=capability_a)
        assert (code, cache) == (200, "no-store")
        # The native ephemeral range is operating-system configuration, not an API promise.
        assert state["state"] == "RUNNING" and 0 < state["port"] <= 65535
        assert call(port, "start", query, capability=capability_a)[0] == 409
        address = ("127.0.0.1", state["port"])
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            assert sender.sendto(udp, address) == len(udp)
        wait_facts(port, query, 1)
        with socket.create_connection(address, timeout=4) as sender:
            sender.sendall(str(len(tcp)).encode() + b" " + tcp)
        wait_facts(port, query, 2)
        assert call(port, "history", query + history_args)[0] == 409
        raw = root / "19" / "integer-syslog.raw"
        assert raw.read_bytes() == udp + tcp
        with running_syslog_child(scope_b, token=token_b, capability=capability_b) as (other_port, other_query):
            assert call(other_port, "start", query, token=token_b, capability=capability_b)[0] == 409
            assert call(other_port, "start", other_query, token=token_b, capability=capability_a)[0] == 403
            assert call(other_port, "start", other_query, token=token_b, capability=capability_b)[0] == 503
            assert raw.read_bytes() == udp + tcp
        assert call(port, "stop", query, token=token_b)[0] == 401
        assert call(port, "stop", query.replace(LAUNCH_ID, "b" * 32))[0] == 409
        if explicit_stop:
            assert call(port, "stop", query) == (200, "no-store", {
                "state": "STOPPED", "port": None, "confirmed_facts": 2,
            })
            assert call(port, "start", query, capability=capability_a)[0] == 409
            assert call(port, "history", query + history_args.replace("session_id=20", "session_id=21"))[0] == 409
            assert call(port, "history", query + history_args.replace("limit=1", "limit=101"))[0] == 400
            code, cache, page = call(port, "history", query + history_args)
            assert (code, cache, page["next_after_sequence"]) == (200, "no-store", 1)
            first = page["items"][0]
            assert first["sequence"] == 1 and first["transport"] == "UDP"
            assert first["site_id"] == encode_id(site.site_id)
            assert type(first["received_ns"]) is str
            code, cache, page = call(port, "history", query + history_args + "&after_sequence=1")
            assert (code, cache, page["next_after_sequence"]) == (200, "no-store", None)
            second = page["items"][0]
            assert second["sequence"] == 2 and second["transport"] == "TCP"
            by_time = history_args.replace("start_ns=0", f"start_ns={second['received_ns']}")
            assert [row["sequence"] for row in call(port, "history", query + by_time)[2]["items"]] == [2]
            assert call(port, "history", query + by_time + "&after_sequence=2")[2] == {
                "items": [], "next_after_sequence": None,
            }

            # A damaged committed Raw must fail, even if filters would produce an empty page.
            try:
                raw.write_bytes(b"!" + udp[1:] + tcp)
                assert call(port, "history", query + by_time + "&after_sequence=2")[0] == 503
            finally:
                raw.write_bytes(udp + tcp)
            with closing(sqlite3.connect(raw.with_suffix(".sqlite3"))) as db:
                db.execute("UPDATE integer_syslog_fact SET fact_json = '{}' WHERE sequence = 1")
                db.commit()
            assert call(port, "history", query + by_time + "&after_sequence=2")[0] == 503
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(address)
    assert raw.read_bytes() == udp + tcp


def test_integer_syslog_stop_releases_tcp_and_udp_with_open_tcp_client(integer_scope, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    _site, scope = integer_scope
    prefix = "/api/v2/integer/syslog"

    def call(port, action, query, *, start=False):
        headers = {"x-netconsole-session": TOKEN}
        if start:
            headers["x-netconsole-syslog-start"] = "c" * 48
        with closing(HTTPConnection("127.0.0.1", port, timeout=4)) as connection:
            connection.request("POST", f"{prefix}/{action}{query}", headers=headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())

    with running_syslog_child(scope) as (port, query):
        code, state = call(port, "start", query, start=True)
        assert code == 200 and state["state"] == "RUNNING"
        address = ("127.0.0.1", state["port"])
        with socket.create_connection(address, timeout=4) as client:
            payload = b"<189>stop while TCP client remains open"
            client.sendall(str(len(payload)).encode() + b" " + payload)
            deadline = monotonic() + 4
            while True:
                with closing(HTTPConnection("127.0.0.1", port, timeout=4)) as connection:
                    connection.request("GET", f"{prefix}/status{query}", headers={"x-netconsole-session": TOKEN})
                    response = connection.getresponse()
                    state = json.loads(response.read())
                if state["confirmed_facts"] == 1:
                    break
                assert monotonic() < deadline
                sleep(0.025)

            code, stopped = call(port, "stop", query)
            assert (code, stopped["state"], stopped["port"]) == (200, "STOPPED", None)
            client.settimeout(1)
            try:
                assert client.recv(1) == b""
            except ConnectionResetError:
                pass

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp_probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                tcp_probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            tcp_probe.bind(address)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp_probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                udp_probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            udp_probe.bind(address)


def test_saved_syslog_settings_are_approved_per_run_and_never_auto_apply(integer_scope, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    site, scope = integer_scope
    prefix = "/api/v2/integer/syslog"

    def call(port, query, endpoint, *, revision=None, token=TOKEN):
        headers = {"x-netconsole-session": token, "x-netconsole-syslog-start": "c" * 48}
        if revision is not None:
            headers["x-netconsole-syslog-config-revision"] = revision
        with closing(HTTPConnection("127.0.0.1", port, timeout=6)) as connection:
            method = "GET" if endpoint in {"listener-settings", "status"} else "POST"
            connection.request(method, f"{prefix}/{endpoint}{query}", headers=headers)
            response = connection.getresponse()
            return response.status, response.getheader("Cache-Control"), json.loads(response.read())

    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as first_port,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as second_port,
    ):
        first_port.bind(("127.0.0.1", 0))
        second_port.bind(("127.0.0.1", 0))
        first, second = first_port.getsockname()[1], second_port.getsockname()[1]
        while first == second:
            first_port.close()
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as retry:
                retry.bind(("127.0.0.1", 0))
                first = retry.getsockname()[1]

    with running_syslog_child(scope) as (port, query):
        assert call(port, query, "listener-settings", token="wrong")[0] == 401
        assert call(port, query, "listener-settings") == (200, "no-store", {
            "address": "0.0.0.0", "port": 514, "tcp_enabled": True, "udp_enabled": True,
            "revision": None, "saved": False, "auto_start": False,
        })
        site.set_syslog_settings()
        default_revision = call(port, query, "listener-settings")[2]["revision"]
        assert call(port, query, "start", revision=default_revision)[0] == 400  # Never binds 514.
        assert not (site.directory / "integer-syslog").exists()
        site.set_syslog_settings(bind_address="127.0.0.1", port=first, udp_enabled=False)
        read = call(port, query, "listener-settings")[2]
        assert read["saved"] and not read["auto_start"] and read["port"] == first
        assert read["revision"] != default_revision
        assert call(port, query, "start", revision=default_revision)[0] == 409
        assert call(port, query, "status")[2]["state"] == "READY"
        assert call(port, query, "start", revision=read["revision"])[2]["port"] == first

        # Repository save races with active collection; it changes only the next start intent.
        site.set_syslog_settings(bind_address="127.0.0.1", port=second, tcp_enabled=False)
        next_intent = call(port, query, "listener-settings")[2]
        assert next_intent["revision"] != read["revision"] and next_intent["port"] == second
        assert call(port, query, "status")[2]["port"] == first
        with socket.create_connection(("127.0.0.1", first), timeout=3) as sender:
            sender.sendall(b"<189>configured TCP only\n")
        assert call(port, query, "stop")[2]["state"] == "STOPPED"

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", first))
    next_launch = {**scope, "launch_id": "b" * 32}
    with running_syslog_child(next_launch, run_id=22) as (port, query):
        assert call(port, query, "listener-settings")[2] == next_intent
        assert call(port, query, "status")[2]["state"] == "READY"
        assert call(port, query, "start", revision=read["revision"])[0] == 409
        assert call(port, query, "start", revision=next_intent["revision"])[2]["port"] == second
        assert call(port, query, "stop")[2]["state"] == "STOPPED"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", second))


def test_untrusted_integer_syslog_handshake_exits_before_listener(integer_scope, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    site, scope = integer_scope
    completed = subprocess.run(
        PROGRAM, input=json.dumps({
            "session_token": TOKEN, "integer_site": scope,
            "integer_syslog": {
                "site_id": 1, "launch_id": LAUNCH_ID, "run_id": 19,
                "session_id": 20, "stream_id": 21, "start_capability": "c" * 48,
            },
        }) + "\n",
        capture_output=True, text=True, timeout=55, check=False,
    )
    assert completed.returncode == 3
    assert "netconsole.electron_backend.startup_failed" in completed.stdout
    assert "netconsole.electron_backend.listening" not in completed.stdout
    assert "c" * 48 not in completed.stdout + completed.stderr
    assert not (site.directory / "integer-syslog").exists()


def test_integer_syslog_real_child_capacity_refusal_remains_unavailable_after_stop(integer_scope, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    site, scope = integer_scope
    message = b"<189>bounded fixture"
    refused = b"<190>must not enter Raw"
    prefix = "/api/v2/integer/syslog"

    def call(port, action, query, *, start=False):
        headers = {"x-netconsole-session": TOKEN}
        if start:
            headers["x-netconsole-syslog-start"] = "c" * 48
        with closing(HTTPConnection("127.0.0.1", port, timeout=8)) as connection:
            connection.request("GET" if action == "status" else "POST", f"{prefix}/{action}{query}", headers=headers)
            response = connection.getresponse()
            assert response.status == 200
            return json.loads(response.read())

    def frame(value):
        return str(len(value)).encode() + b" " + value

    with running_syslog_child(scope) as (port, query):
        state = call(port, "start", query, start=True)
        assert state["state"] == "RUNNING"
        address = ("127.0.0.1", state["port"])
        with socket.create_connection(address, timeout=4) as sender:
            sender.sendall(256 * frame(message) + frame(refused))
            deadline = monotonic() + 20
            while True:
                state = call(port, "status", query)
                if state["state"] == "UNAVAILABLE":
                    break
                assert monotonic() < deadline
                sleep(0.025)
        expected = {
            "state": "UNAVAILABLE", "port": None, "confirmed_facts": 256,
            "observed_loss": {"failure_code": "CAPACITY_EXHAUSTED", "capacity_rejections": 1},
        }
        assert state == expected
        assert call(port, "stop", query) == expected
        assert call(port, "status", query) == expected
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(address)
    raw = site.directory / "integer-syslog" / "19" / "integer-syslog.raw"
    assert raw.read_bytes() == 256 * message
    index = raw.with_name("integer-syslog.sqlite3")
    for suffix in ("-wal", "-shm"):
        assert not index.with_name(index.name + suffix).exists()
    with closing(sqlite3.connect(index.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        rows = db.execute(
            "SELECT r.sequence,r.offset,r.size,r.digest,f.raw_sha256 "
            "FROM integer_syslog_receipt r JOIN integer_syslog_fact f USING(sequence) ORDER BY r.sequence"
        ).fetchall()
        assert db.execute("SELECT COUNT(*) FROM integer_syslog_receipt").fetchone() == (256,)
        assert db.execute("SELECT COUNT(*) FROM integer_syslog_fact").fetchone() == (256,)
    digest = hashlib.sha256(message).hexdigest()
    assert rows == [(number, (number - 1) * len(message), len(message), digest, digest) for number in range(1, 257)]
