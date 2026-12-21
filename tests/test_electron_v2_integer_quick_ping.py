"""Actual Electron backend child HTTP verification; Linux substitutes only fping."""

from contextlib import closing, contextmanager
from http.client import HTTPConnection
import json
import os
from queue import Queue
import socket
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep

import pytest

from netconsole.core.runtime_environment import test_data_root_base as isolated_base
from netconsole.repositories.v2_integer_foundation import initialize_integer_site
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories.v2_integer_quick_ping import (
    TEST_CANCELLED, TEST_COMPLETED, IntegerQuickPingRequest, resolve_integer_quick_ping_target,
)
from netconsole.storage.v2_integer_quick_ping import IntegerQuickPingRawStore

_ARGS = ["--dev-mode", "--v2-integer-runtime", "--host", "127.0.0.1", "--port", "0"]
_SESSION = "local-electron-test-session-token-not-a-secret"
_CAPABILITY = "a" * 48
_LAUNCH = "b" * 32
_PREFIX = "/api/v2/integer/quick-ping"

# Only the test-owned process harness replaces this dependency. Shipping code
# has no environment, CLI or HTTP switch to select a runner.
_TEST_CHILD = r'''
import json
from netconsole.core.ping.fping_v5_parser import parse_fping_v5_json_line
from netconsole.application.rail_transit import v2_integer_quick_ping as quick_ping
from netconsole.backend.electron_runtime import main
import sys

mode = sys.argv.pop(1)
def fixture_runner(*, target, persist_timed_output, stop_event, **_options):
    assert target == "127.0.0.1"
    for seq in range(3):
        body = {"host": target, "seq": seq}
        kind = "timeout" if seq == 1 else "resp"
        if kind == "resp":
            body.update(rtt=0.125, size=64)
        frame = (json.dumps({kind: body}) + "\n").encode()
        if mode in ("cancel", "dual"):
            frame = b"first test frame\n"
        persist_timed_output(frame, "2026-01-01T00:00:00.000+00:00", 100)
        if mode in ("cancel", "dual"):
            assert stop_event.wait(4.0)
            return
        yield parse_fping_v5_json_line(frame.decode(), "2026-01-01T00:00:00.000+00:00", 100)

quick_ping.run_fping_v5_json = fixture_runner
if mode == "start-stop-race":
    from netconsole.application.rail_transit.v2_integer_managed_owner import IntegerManagedOwner
    original_start = IntegerManagedOwner.start
    def start_after_shutdown(self, supplied):
        # The actual HTTP controller has passed its outer admission checks.
        # Initiating shutdown here deterministically exercises the owner's boundary.
        self.request_shutdown()
        return original_start(self, supplied)
    IntegerManagedOwner.start = start_after_shutdown
if mode == "dual":
    from threading import Event
    from netconsole.backend.electron_integer_quick_ping import IntegerQuickPingTestApplication
    from netconsole.backend.electron_integer_syslog import IntegerSyslogTestApplication
    ping_signal, syslog_signal = Event(), Event()

    def mark_signal(owner, marker):
        original = owner.request_shutdown
        def checked(self):
            original(self)
            marker.set()
        owner.request_shutdown = checked

    def check_before_join(owner, method):
        original = getattr(owner, method)
        def checked(self):
            assert ping_signal.is_set() and syslog_signal.is_set()
            return original(self)
        setattr(owner, method, checked)

    mark_signal(IntegerQuickPingTestApplication, ping_signal)
    mark_signal(IntegerSyslogTestApplication, syslog_signal)
    check_before_join(IntegerQuickPingTestApplication, "_stop_and_join")
    check_before_join(IntegerSyslogTestApplication, "close")
raise SystemExit(main())
'''


@pytest.fixture
def prepared(monkeypatch, tmp_path):
    monkeypatch.setenv("NETCONSOLE_PROJECT_ROOT", str(tmp_path / "checkout"))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    for key in ("NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_V2_REPOSITORY_PROFILE",
                "NETCONSOLE_V2_REPOSITORY_ROOT", "NETCONSOLE_V2_SITE_UUID"):
        monkeypatch.delenv(key, raising=False)
    run = isolated_base() / "_runs" / "electron-quick-ping" / "scope"
    run.mkdir(parents=True)
    log_root = isolated_base() / "_runs" / "electron-quick-ping" / "logs"
    log_root.mkdir()
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(log_root))
    site = initialize_integer_site(run, 7001)
    device = site.register_device("isolated Quick Ping source")
    address = site.register_management_address(device, "PRIMARY", "127.0.0.1")
    source = site.register_source("electron-quick-ping")
    generation = site.enroll_source_generation(source)
    site.bind_source_device(SourceDeviceKey(source, generation, 1), device)
    with closing(site._open("tasks", writable=True)) as tasks, tasks:
        task = tasks.execute("INSERT INTO tasks(state) VALUES ('ADMITTED')").lastrowid
        session = tasks.execute(
            "INSERT INTO sessions(task_id, source_id,generation_id) VALUES (?,?,?)",
            (task, source, generation),
        ).lastrowid
    request = IntegerQuickPingRequest(site.site_id, task, session, source, generation, device, address, "PRIMARY")
    scope = {
        field: getattr(request, field) for field in (
            "site_id", "task_id", "session_id", "source_id", "generation_id", "device_id", "address_id", "role",
        )
    }
    return site, request, {
        "session_token": _SESSION,
        "integer_site": {"root": str(run), "site_id": site.site_id, "launch_id": _LAUNCH},
        "integer_quick_ping": {
            **scope, "task": "quick_ping", "profile": "quick_ping",
            "launch_id": _LAUNCH, "start_capability": _CAPABILITY,
        },
    }


def _program(mode):
    if mode == "native":
        return [sys.executable, "-m", "netconsole.backend.electron_runtime", *_ARGS]
    return [sys.executable, "-c", _TEST_CHILD, mode, *_ARGS]


def _call(port, path, *, method="GET", token=_SESSION, capability=None, start_header="x-netconsole-quick-ping-start"):
    headers = {"x-netconsole-session": token} if token else {}
    if capability is not None:
        headers[start_header] = capability
    with closing(HTTPConnection("127.0.0.1", port, timeout=16)) as conn:
        conn.request(method, path, headers=headers)
        response = conn.getresponse()
        return response.status, response.getheader("Cache-Control"), json.loads(response.read())


@contextmanager
def _child(handshake, *, mode="fixture"):
    with subprocess.Popen(_program(mode), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
        events = Queue()

        def drain():
            for line in child.stdout:
                if line.startswith("{"):
                    events.put(json.loads(line))
            events.put(None)

        reader = Thread(target=drain, daemon=True)
        reader.start()
        try:
            child.stdin.write(json.dumps(handshake) + "\n")
            child.stdin.flush()
            deadline = monotonic() + 55
            while True:
                event = events.get(timeout=max(0.01, deadline - monotonic()))
                assert event is not None
                if event["event"] == "netconsole.electron_backend.listening":
                    assert event["host"] == "127.0.0.1"
                    port = event["port"]
                    break
            while True:
                try:
                    assert _call(port, "/api/v2/integer/ready")[0] == 200
                    break
                except OSError:
                    assert monotonic() < deadline
                    sleep(0.03)
            yield port
            child.stdin.write('{"command":"shutdown"}\n{"command":"exit"}\n')
            child.stdin.flush()
            assert child.wait(timeout=25) == 0
            reader.join(3)
            events_at_exit = list(events.queue)
            assert any(e and e["event"] == "netconsole.electron_backend.shutdown_complete" for e in events_at_exit)
            assert all(_CAPABILITY not in json.dumps(e) and _SESSION not in json.dumps(e) for e in events_at_exit)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


def _route(site, action, launch=_LAUNCH):
    return f"{_PREFIX}/{action}?site_id={site}&launch_id={launch}"


def _state(site, task):
    with closing(site._open("tasks")) as tasks:
        return tasks.execute("SELECT state FROM tasks WHERE task_id=?", (task,)).fetchone()[0]


def _wait_for(probe):
    deadline = monotonic() + 10
    while not (result := probe()):
        assert monotonic() < deadline
        sleep(0.02)
    return result


def test_actual_child_denies_no_manifest_and_bad_manifest_before_bind(prepared):
    site, _, handshake = prepared
    without = {key: value for key, value in handshake.items() if key != "integer_quick_ping"}
    with _child(without, mode="native") as port:
        assert _call(port, _route(site.site_id, "status"))[0] == 404
    malformed = {**handshake, "integer_quick_ping": {**handshake["integer_quick_ping"], "site_id": 1}}
    completed = subprocess.run(
        _program("native"), input=json.dumps(malformed) + "\n", text=True,
        capture_output=True, check=False, timeout=55,
    )
    assert completed.returncode == 3
    assert "netconsole.electron_backend.startup_failed" in completed.stdout
    assert "netconsole.electron_backend.listening" not in completed.stdout
    assert _CAPABILITY not in completed.stdout + completed.stderr
    assert not (site.directory / "raw" / "quick_ping").exists()


@pytest.mark.parametrize("variant", ("cross-profile", "heartbeat", "task-only", "profile-only", "unknown"))
def test_actual_child_denies_unsupported_profile_manifest_before_bind(prepared, variant):
    site, _, handshake = prepared
    manifest = dict(handshake["integer_quick_ping"])
    if variant == "cross-profile":
        manifest["profile"] = "heartbeat"
    elif variant == "heartbeat":
        manifest.update(task="heartbeat", profile="heartbeat")
    elif variant == "task-only":
        manifest.pop("profile")
    elif variant == "profile-only":
        manifest.pop("task")
    else:
        manifest["profile"] = "unknown"
    malformed = {**handshake, "integer_quick_ping": manifest}
    completed = subprocess.run(
        _program("native"), input=json.dumps(malformed) + "\n", text=True,
        capture_output=True, check=False, timeout=55,
    )
    assert completed.returncode == 3
    assert "netconsole.electron_backend.startup_failed" in completed.stdout
    assert "netconsole.electron_backend.listening" not in completed.stdout
    assert not (site.directory / "raw" / "quick_ping").exists()


@pytest.mark.parametrize("old_manifest", (False, True))
def test_actual_child_one_use_scope_stop_and_cold_receipts(prepared, old_manifest):
    site, request, handshake = prepared
    if old_manifest:
        manifest = {key: value for key, value in handshake["integer_quick_ping"].items() if key not in {"task", "profile"}}
        handshake = {**handshake, "integer_quick_ping": manifest}
    target = resolve_integer_quick_ping_target(site, request)
    mode = "native" if os.name == "nt" else "fixture"
    start = _route(site.site_id, "start")
    status = _route(site.site_id, "status")
    with _child(handshake, mode=mode) as port:
        assert _call(port, status) == (200, "no-store", {
            "state": "READY", "samples": 0, "sealed_receipts": 0, "drain_unconfirmed": False,
        })
        for expected, path, auth, cap in (
            (401, start, "", _CAPABILITY),
            (403, start, _SESSION, None),
            (403, start, _SESSION, "d" * 48),
            (409, _route(1, "start"), _SESSION, _CAPABILITY),
            (409, _route(site.site_id, "start", "e" * 32), _SESSION, _CAPABILITY),
        ):
            assert _call(port, path, method="POST", token=auth, capability=cap)[0] == expected
        assert not (site.directory / "raw" / "quick_ping").exists()
        assert _call(port, _route(site.site_id, "facts"))[0] == 409
        assert _call(port, start, method="POST", capability=_CAPABILITY)[:2] == (202, "no-store")
        assert _call(port, start, method="POST", capability=_CAPABILITY)[0] == 409

        def terminal():
            state = _call(port, status)[2]
            assert state["state"] in {"RUNNING", "COMPLETED"}, state
            return state if state["state"] == "COMPLETED" else None

        state = _wait_for(terminal)
        assert state["samples"] == 3 and 3 <= state["sealed_receipts"] <= 8
        assert _call(port, _route(site.site_id, "facts"), token="")[0] == 401
        code, cache, view = _call(port, _route(site.site_id, "facts"))
        assert (code, cache) == (200, "no-store")
        assert len(view["facts"]) == 3
        if mode == "fixture":
            assert [row["outcome"] for row in view["facts"]] == ["REPLY", "NO_REPLY", "REPLY"]
            assert view["facts"][1]["rtt_ms"] is None
        assert _call(port, _route(site.site_id, "stop"), method="POST", token="")[0] == 401
        assert _call(port, _route(site.site_id, "stop"), method="POST") == (200, "no-store", state)
    assert _state(site, request.task_id) == TEST_COMPLETED
    replay = IntegerQuickPingRawStore.read_sealed(site, target)
    assert replay.raw and len(replay.receipts) == state["sealed_receipts"]
    assert [row["receipt_digest"] for row in view["facts"]] == [
        replay.receipts[row["receipt_sequence"] - 1].sha256 for row in view["facts"]
    ]
    from netconsole.application.rail_transit.v2_integer_quick_ping import read_verified_integer_quick_ping_facts
    assert [row[1] for row in read_verified_integer_quick_ping_facts(site, target)] == [
        row["receipt_digest"] for row in view["facts"]
    ]


def test_actual_http_stop_between_outer_check_and_owner_admission_is_503(prepared):
    site, request, handshake = prepared
    with _child(handshake, mode="start-stop-race") as port:
        assert _call(
            port, _route(site.site_id, "start"), method="POST", capability=_CAPABILITY,
        ) == (503, "no-store", {"detail": "integer Quick Ping runtime is stopping"})
        assert _call(port, _route(site.site_id, "facts"))[0] == 409
        assert not (site.directory / "raw" / "quick_ping").exists()
    assert _state(site, request.task_id) == "ADMITTED"


@pytest.mark.parametrize("http_stop", (True, False))
def test_actual_child_cancels_and_joins_incomplete_claim(prepared, http_stop):
    site, request, handshake = prepared
    target = resolve_integer_quick_ping_target(site, request)
    with _child(handshake, mode="cancel") as port:
        assert _call(port, _route(site.site_id, "start"), method="POST", capability=_CAPABILITY)[0] == 202
        raw = _wait_for(lambda: next((site.directory / "raw" / "quick_ping").glob("*/capture.raw"), None))
        _wait_for(lambda: raw.read_bytes() == b"first test frame\n")
        if http_stop:
            assert _call(port, _route(site.site_id, "stop"), method="POST") == (200, "no-store", {
                "state": "CANCELLED", "samples": 0, "sealed_receipts": 0, "drain_unconfirmed": False,
            })
    assert _state(site, request.task_id) == TEST_CANCELLED
    assert raw.read_bytes() == b"first test frame\n"
    with pytest.raises(PermissionError, match="required TEST state"):
        IntegerQuickPingRawStore.read_sealed(site, target)


def test_dual_opted_in_child_signals_both_before_joining_either(prepared):
    site, request, handshake = prepared
    syslog_cap = "c" * 48
    handshake["integer_syslog"] = {
        "site_id": site.site_id, "launch_id": _LAUNCH, "run_id": 19,
        "session_id": 20, "stream_id": 21, "start_capability": syslog_cap,
    }
    seed = b"<189>dual-owner isolated Syslog frame"
    syslog_prefix = "/api/v2/integer/syslog"
    query = f"?site_id={site.site_id}&launch_id={_LAUNCH}"
    with _child(handshake, mode="dual") as port:
        code, _, state = _call(
            port, syslog_prefix + "/start" + query, method="POST", capability=syslog_cap,
            start_header="x-netconsole-syslog-start",
        )
        assert code == 200 and state["state"] == "RUNNING"
        address = ("127.0.0.1", state["port"])
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            assert sender.sendto(seed, address) == len(seed)
        _wait_for(lambda: _call(port, syslog_prefix + "/status" + query)[2]["confirmed_facts"] == 1)
        assert _call(port, _route(site.site_id, "start"), method="POST", capability=_CAPABILITY)[0] == 202
        ping_raw = _wait_for(lambda: next((site.directory / "raw" / "quick_ping").glob("*/capture.raw"), None))
        _wait_for(lambda: ping_raw.read_bytes() == b"first test frame\n")
    # The subprocess fixture checks signal ordering before either bounded join.
    # Both accepted prefixes survive genuine Electron control-stream shutdown.
    assert _state(site, request.task_id) == TEST_CANCELLED
    assert ping_raw.read_bytes() == b"first test frame\n"
    assert (site.directory / "integer-syslog" / "19" / "integer-syslog.raw").read_bytes() == seed
    for kind in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
        with socket.socket(socket.AF_INET, kind) as probe:
            probe.bind(address)
