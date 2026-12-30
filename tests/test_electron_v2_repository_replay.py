"""Drive the real Electron Python child protocol without a renderer or collectors."""
import json
import os
import queue
import socket
import subprocess
import sys
import threading
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlencode
from uuid import UUID

import pytest

from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.v2_collection_engine import CollectionMode, CollectionProgress
from netconsole.core.v2_identity_contract import ObservationKey, StreamKey
from netconsole.repositories.v2_shadow import Shadow
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

pytestmark = pytest.mark.skipif(os.name != "posix", reason="private POSIX TEST replay only")

_HANDSHAKE = "synthetic-electron-session-abcdefghijklmnopqrstuvwxyz"
_SITE = str(UUID(int=1))
_PROGRAM = [sys.executable, "-m", "netconsole.backend.electron_runtime", "--port", "0"]
_MODE = ["--dev-mode", "--v2-repository-replay"]
_SYSLOG_MODE = ["--dev-mode", "--v2-synthetic-syslog"]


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


def _handshake(**initial):
    return json.dumps({"session_token": _HANDSHAKE, **initial}) + "\n"


def _snapshot(repo):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in repo.iterdir()}


def _request(port, path, method="GET", token=_HANDSHAKE, *, payload=None):
    with_connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        headers = {DESKTOP_SESSION_HEADER: token} if token else {}
        data = json.dumps(payload) if payload is not None else None
        if data is not None:
            headers["Content-Type"] = "application/json"
        with_connection.request(method, path, body=data, headers=headers)
        result = with_connection.getresponse()
        return result.status, result.read()
    finally:
        with_connection.close()


@contextmanager
def _replay_child(
    *, options=_MODE, runtime="v2_repository_replay", program=_PROGRAM, expected_rc=0, observed_events=None, **initial,
):
    with subprocess.Popen(
        program + options, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as process:
        lines = queue.Queue()

        def drain():
            for line in process.stdout:
                if observed_events is not None:
                    observed_events.extend(_events(line))
                lines.put(line)
            lines.put(None)

        stdout_reader = threading.Thread(target=drain, daemon=True)
        stdout_reader.start()
        try:
            process.stdin.write(_handshake(**initial))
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
            assert status == 200 and json.loads(health)["status"] == "ok"
            if runtime is not None:
                assert json.loads(health) == {"status": "ok", "runtime": runtime}
            yield port
            process.stdin.write('{"command":"shutdown"}\n{"command":"exit"}\n')
            process.stdin.flush()
            assert process.wait(timeout=15) == expected_rc
            stdout_reader.join(timeout=2)
            assert not stdout_reader.is_alive()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def test_actual_electron_backend_subprocess_replays_only_repository_metadata(replay_env):
    active, repo = replay_env
    before = _snapshot(repo)
    with _replay_child() as port:
        path = f"/api/v2/sites/{_SITE}/repository"
        assert _request(port, path, token=None)[0] == 401
        assert _request(port, path, token="wrong-token")[0] == 401
        status, result = _request(port, path)
        assert status == 200 and json.loads(result)["site_id"] == _SITE
        assert _request(port, f"/api/v2/sites/{UUID(int=2)}/repository")[0] == 404
        assert _request(port, path, method="POST")[0] == 405
        assert _request(port, "/api/rail-transit/ground-unattended/start", method="POST")[0] == 404
        assert _request(port, "/openapi.json")[0] == 404
        assert _request(port, "/api/rail-transit/ground-unattended/execution-runs/v2run_" + "1" * 32)[0] == 404
    assert _snapshot(repo) == before and not any(active.iterdir())


@pytest.fixture
def writer_pin(replay_env):
    active, _ = replay_env
    ledger = active.parent / "ground-run-ledger"
    ledger.mkdir(mode=0o700)
    site = "demo"
    mode = CollectionMode.OFFLINE_REPLAY
    writer = GroundRunRegistry(ledger, active_data_root=active)
    try:
        start = writer.submit(site, mode, lambda _stop: CollectionProgress())
        deadline = monotonic() + 5
        while monotonic() < deadline:
            finished = writer.status(site, mode, start.run_id)
            if finished.state == "COMPLETED":
                break
            sleep(0.01)
        else:
            pytest.fail(f"writer did not confirm the synthetic terminal run: {finished.state}")
        pin = writer.pin_terminal(_SITE, site, mode, start.run_id)
    finally:
        assert writer.close()
    yield asdict(pin), finished.model_dump(mode="json"), ledger


def test_actual_child_reads_writer_pinned_terminal_only(replay_env, writer_pin):
    active, repo = replay_env
    pin, expected, ledger = writer_pin
    before = _snapshot(repo), _snapshot(ledger)
    base = "/api/rail-transit/ground-unattended/execution-runs/"
    query = urlencode({"mode": pin["mode"].value, "expected_site_id": pin["site"]})
    endpoint = base + pin["run_id"] + "?" + query
    for ledger_part in ledger.iterdir():
        ledger_part.chmod(0o400)
    with _replay_child(ground_terminal_pin=pin) as port:
        assert _request(port, endpoint, token=None)[0] == 401
        status, payload = _request(port, endpoint)
        assert status == 200 and json.loads(payload) == expected
        assert _request(port, base + "v2run_" + "1" * 32 + "?" + query)[0] == 404
        assert _request(port, endpoint.replace("demo", "other"))[0] == 409
        assert _request(port, endpoint.replace("OFFLINE_REPLAY", "COLLECT_ONLY"))[0] == 404
        assert _request(port, endpoint + "&path=/ignored")[0] == 422
        assert _request(port, base + pin["run_id"] + "/stop", method="POST")[0] == 404
        assert _request(port, "/api/rail-transit/ground-unattended/start", method="POST")[0] == 404
        assert (_snapshot(repo), _snapshot(ledger)) == before
        # Reverification returns unavailable if the confirmed ledger is no
        # longer the same bytes; the reader never repairs the file.
        ledger_file = ledger / "runs.json"
        ledger_file.chmod(0o600)
        ledger_file.write_bytes(ledger_file.read_bytes() + b"\n")
        changed = _snapshot(ledger)
        assert _request(port, endpoint)[0] == 503
        assert _snapshot(ledger) == changed
    assert _snapshot(repo) == before[0] and not any(active.iterdir())


@pytest.mark.parametrize("case", ["extra-path", "wrong-authority", "wrong-digest", "warm", "desktop", "open-writer"])
def test_replay_child_refuses_ineligible_terminal_handoff_before_listen(replay_env, writer_pin, monkeypatch, case):
    active, repo = replay_env
    pin, _, ledger = writer_pin
    options = _MODE
    initial = {"ground_terminal_pin": pin}
    if case == "extra-path":
        pin["ledger_path"] = str(ledger)
    elif case == "wrong-authority":
        pin["authority_site"] = str(UUID(int=2))
    elif case == "wrong-digest":
        pin["ledger_sha256"] = "0" * 64
    elif case == "warm":
        initial["warm_handoff_owner_id"] = "a" * 32
    elif case == "desktop":
        options = []
        monkeypatch.delenv("NETCONSOLE_V2_REPOSITORY_ROOT")
        monkeypatch.delenv("NETCONSOLE_V2_SITE_UUID")
    open_writer = GroundRunRegistry(ledger, active_data_root=active) if case == "open-writer" else None
    try:
        before = _snapshot(repo), _snapshot(ledger)
        process = subprocess.run(
            _PROGRAM + options, input=_handshake(**initial), capture_output=True, text=True, timeout=20, check=False,
        )
    finally:
        if open_writer is not None:
            assert open_writer.close()
    assert process.returncode == 3, process.stderr
    events = _events(process.stdout)
    assert len(events) == 1 and events[0]["event"] == "netconsole.electron_backend.startup_failed"
    assert str(ledger) not in process.stdout and pin["run_id"] not in process.stdout
    assert (_snapshot(repo), _snapshot(ledger)) == before and not any(active.iterdir())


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
    (True, _SYSLOG_MODE),
    (False, [*_SYSLOG_MODE, "--port", "43121"]),
    (False, [*_SYSLOG_MODE, "--allow-production-write"]),
])
def test_parse_refuses_unsupported_replay_without_changing_production_guard(monkeypatch, packaged, args):
    from netconsole.backend import electron_runtime

    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setattr(electron_runtime, "is_packaged_runtime", lambda: packaged)
    with pytest.raises(SystemExit) as error:
        electron_runtime.parse_options(["--port", "0", *args])
    assert error.value.code == 2
    assert os.environ["NETCONSOLE_ALLOW_PRODUCTION_WRITE"] == "0"



@pytest.mark.parametrize("cancel", [False, True])
def test_actual_cli_runs_only_the_bound_synthetic_syslog(replay_env, cancel):
    active, repo = replay_env
    before = _snapshot(repo)
    base = "/api/rail-transit/ground-unattended"
    raw = active.parent / "v2-capture"
    body = {"mode": "COLLECT_ONLY", "expected_site_id": "demo"}
    with _replay_child(options=_SYSLOG_MODE, runtime="v2_synthetic_syslog") as port:
        assert _request(port, base + "/start", "POST", token=None, payload=body)[0] == 401
        assert _request(port, base + "/start", "POST", payload={**body, "expected_site_id": "wrong"})[0] == 409
        for extra in ({"listen_host": "0.0.0.0"}, {"listen_port": 6514}, {"payload": "external"}, {"path": "/tmp"}):
            assert _request(port, base + "/start", "POST", payload={**body, **extra})[0] == 422
        assert _request(port, base + "/start", "POST", payload={**body, "mode": "OFFLINE_REPLAY"})[0] == 422
        assert _request(port, "/api/v1/sites")[0] == 404
        assert _request(port, f"/api/v2/sites/{_SITE}/repository")[0] == 404
        assert not raw.exists()
        code, data = _request(port, base + "/start", "POST", payload=body)
        assert code == 202, data
        endpoint = base + "/execution-runs/" + json.loads(data)["run_id"]
        query = "?" + urlencode(body)
        assert _request(port, base + "/start", "POST", payload=body)[0] == 409
        assert _request(port, endpoint + query.replace("demo", "wrong"))[0] == 409
        if cancel:
            deadline = monotonic() + 3
            while not list(raw.glob("*/1.json")) and monotonic() < deadline:
                sleep(0.005)
            assert list(raw.glob("*/1.json"))
            code, data = _request(port, endpoint + "/stop", "POST", payload=body)
            assert code == 200 and json.loads(data)["state"] == "STOP_REQUESTED", data
        deadline = monotonic() + 5
        while monotonic() < deadline:
            code, data = _request(port, endpoint + query)
            assert code == 200, data
            terminal = json.loads(data)
            if terminal["state"] in {"COMPLETED", "FAILED", "CANCELLED"}:
                break
            sleep(0.025)
        assert terminal["state"] == ("CANCELLED" if cancel else "COMPLETED"), terminal
        progress = terminal["progress"]
        count = 1 if cancel else 2
        assert (progress["received"], progress["persisted"], progress["parsed"], progress["projected"]) == (
            count, count, 0, 0,
        )
        assert progress["raw_segment_state"] == ("SEALED_PARTIAL" if cancel else "SEALED")

    receipt = json.loads(next(raw.glob("*/1.json")).read_bytes())
    stream = StreamKey(**receipt["stream"])
    sink = FileReceiptSink(raw, stream, create=False)
    assert sink.verify_seal().confirmed_count == count
    for sequence in range(1, count + 1):
        item = sink.replay(ObservationKey(stream, sequence))
        assert item.received.capture.payload == f"<31>NetConsole synthetic Syslog sample {sequence}\r\n".encode()
    assert _snapshot(repo) == before and not any(active.iterdir())


def test_synthetic_syslog_refuses_production_or_preexisting_writer_storage(replay_env, monkeypatch):
    active, _ = replay_env
    for reason in ("production", "stale"):
        if reason == "production":
            monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
        else:
            monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
            (active.parent / "ground-run-ledger").mkdir(mode=0o700)
        process = subprocess.run(
            _PROGRAM + _SYSLOG_MODE, input=_handshake(), capture_output=True, text=True, timeout=20, check=False,
        )
        assert process.returncode == 3, process.stderr
        assert [event["event"] for event in _events(process.stdout)] == ["netconsole.electron_backend.startup_failed"]
        assert not (active.parent / "v2-capture").exists() and not any(active.iterdir())



@pytest.mark.parametrize("reject_bind", [False, True])
def test_synthetic_syslog_source_releases_both_udp_sockets(replay_env, monkeypatch, reject_bind):
    from netconsole.backend.electron_loopback_syslog import _capture

    active, _ = replay_env
    original = socket.socket
    sockets = []

    class RecordedSocket(original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            sockets.append(self)

        def bind(self, address):
            assert address[0] == "127.0.0.1"
            if reject_bind and len(sockets) == 2:
                raise OSError("synthetic receiver bind failure")
            return super().bind(address)

    monkeypatch.setattr(socket, "socket", RecordedSocket)
    if reject_bind:
        with pytest.raises(OSError, match="bind failure"):
            _capture(active, _SITE)
        assert not (active.parent / "v2-capture").exists()
    else:
        ports = _capture(active, _SITE)
        bound = sockets[1].getsockname()
        assert ports.close_source is not None
        ports.close_source()
        with original(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(bound)
    assert len(sockets) >= 2
    assert all(sock.fileno() == -1 for sock in sockets)


def test_actual_synthetic_syslog_child_shutdown_drains_running_job(replay_env):
    active, _ = replay_env
    raw = active.parent / "v2-capture"
    base = "/api/rail-transit/ground-unattended"
    body = {"mode": "COLLECT_ONLY", "expected_site_id": "demo"}
    with _replay_child(options=_SYSLOG_MODE, runtime="v2_synthetic_syslog") as port:
        status, data = _request(port, base + "/start", "POST", payload=body)
        assert status == 202, data
        run = json.loads(data)["run_id"]
        deadline = monotonic() + 3
        while not list(raw.glob("*/1.json")) and monotonic() < deadline:
            sleep(0.005)
        assert list(raw.glob("*/1.json"))
        status, data = _request(port, base + f"/execution-runs/{run}?" + urlencode(body))
        assert status == 200 and json.loads(data)["state"] == "RUNNING", data
    ledger = json.loads((active.parent / "ground-run-ledger" / "runs.json").read_bytes())
    assert len(ledger["runs"]) == 1 and ledger["runs"][0]["run_id"] == run
    terminal = ledger["runs"][0]
    assert terminal["state"] == "CANCELLED"
    assert terminal["progress"]["raw_segment_state"] == "SEALED_PARTIAL"
    assert terminal["progress"]["received"] == terminal["progress"]["persisted"] == 1
    with pytest.raises(OSError):
        _request(port, "/api/health")



@pytest.mark.parametrize("case", ["production-name", "other-run", "other-authority", "explicit-null", "replay-mode"])
def test_synthetic_syslog_refuses_unenrolled_private_handshake_alias(replay_env, case):
    active, _ = replay_env
    alias = "hzl10"
    options = _SYSLOG_MODE
    if case == "other-run":
        wrong = active.parent.with_name("different-run") / "active"
        alias = "fixture-" + sha256(f"netconsole-syslog-fixture-v1\0{wrong}\0{_SITE}".encode()).hexdigest()[:24]
    if case == "other-authority":
        alias = "fixture-" + sha256(f"netconsole-syslog-fixture-v1\0{active}\0{UUID(int=2)}".encode()).hexdigest()[:24]
    if case == "explicit-null":
        alias = None
    if case == "replay-mode":
        options = _MODE
    process = subprocess.run(
        _PROGRAM + options, input=_handshake(synthetic_syslog_alias=alias),
        capture_output=True, text=True, timeout=20, check=False,
    )
    assert process.returncode == 3, process.stderr
    assert [event["event"] for event in _events(process.stdout)] == ["netconsole.electron_backend.startup_failed"]
    assert not (active.parent / "ground-run-ledger").exists()
    assert not (active.parent / "v2-capture").exists() and not any(active.iterdir())



@pytest.mark.parametrize("fail_ground", [True, False])
def test_ordinary_desktop_child_confirms_ground_drain_before_reporting_success(replay_env, monkeypatch, fail_ground):
    _, repo = replay_env
    monkeypatch.delenv("NETCONSOLE_V2_REPOSITORY_ROOT")
    monkeypatch.delenv("NETCONSOLE_V2_SITE_UUID")
    monkeypatch.delenv("NETCONSOLE_ACTIVE_SITE_ID", raising=False)
    before = _snapshot(repo)
    code = r"""
import sys
from netconsole.backend import electron_runtime
from netconsole.backend.api import main as api

# Bundled Windows iperf discovery is outside this POSIX test. Keep the
# actual Desktop app, component shutdown wrapper, server and control pipe.
api.find_iperf_tool = lambda paths: None
original = electron_runtime.create_app
def configure(*args, **kwargs):
    app = original(*args, **kwargs)
    if sys.argv[1] == "fail":
        def unconfirmed():
            raise OSError("synthetic unconfirmed Ground drain")
        app.state.ground_unattended_application_service.close = unconfirmed
    return app

electron_runtime.create_app = configure
raise SystemExit(electron_runtime.main(["--port", "0"]))
"""
    events = []
    with _replay_child(
        options=[], program=[sys.executable, "-c", code, "fail" if fail_ground else "ok"], runtime=None,
        expected_rc=4 if fail_ground else 0, observed_events=events,
    ) as port:
        assert _request(port, "/api/health")[0] == 200
    with pytest.raises(OSError):
        _request(port, "/api/health")
    assert _snapshot(repo) == before
    components = [e for e in events if e["event"] == "netconsole.electron_backend.shutdown_component"]
    expected = "FAILED" if fail_ground else "STOPPED"
    assert any(e["component_name"] == "ground_application_service" and e["status"] == expected for e in components)
    assert any(e["component_name"] == "uvicorn" and e["status"] == "STOPPED" for e in components)
    assert any(e["component_name"] == "backend_runtime" and e["status"] == expected for e in components)
    outcome = [e["event"].rsplit(".", 1)[1] for e in events if e["event"].rsplit(".", 1)[1] in {
        "shutdown_received", "shutdown_progress", "shutdown_complete", "shutdown_failed", "startup_failed",
    }]
    assert "shutdown_received" in outcome and "shutdown_progress" in outcome
    assert outcome[-1] == ("shutdown_failed" if fail_ground else "shutdown_complete")
    assert ("shutdown_complete" in outcome) is not fail_ground
    assert "startup_failed" not in outcome
