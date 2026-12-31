from __future__ import annotations

import asyncio
import io
import json
import socket
import subprocess
import struct
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from uvicorn.lifespan.on import LifespanOn
from uvicorn.protocols.utils import ClientDisconnected
from uvicorn.server import ServerState
from websockets.protocol import State

from netconsole.backend.api.main import DESKTOP_SESSION_HEADER, DesktopShutdownAdmissionMiddleware
from netconsole.backend.restart_admission import RestartAdmission
from netconsole.backend.electron_runtime import (
    _DesktopUvicornServer,
    ElectronRuntimeOptions,
    _DesktopWebSocketProtocol,
    _desktop_uvicorn_loop,
    build_app,
    emit_shutdown_ack,
    emit_shutdown_complete,
    emit_shutdown_received,
    _restart_drain_succeeded,
    _start_shutdown_progress_monitor,
    _stop_shutdown_progress_monitor,
    parse_options,
    read_runtime_handshake,
    read_session_token,
    wait_for_exit_command,
    watch_control_stream,
)
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.ap_identity import ApIdentityQueryService


TOKEN = "electron-test-token-abcdefghijklmnopqrstuvwxyz"


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("--v2-repository-replay", "V2 repository replay startup refused or failed"),
        ("--v2-synthetic-syslog", "Synthetic Syslog development startup refused or failed"),
    ],
)
def test_isolated_replay_preflight_does_not_load_legacy_backend(tmp_path, monkeypatch, mode, message):
    active = tmp_path / "fresh-active"
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "invalid-fixture-mode")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    code = """
import sys
from netconsole.backend import electron_runtime

legacy_modules = {
    "netconsole.backend.api.main",
    "netconsole.core.database",
    "netconsole.core.legacy_startup_environment",
    "netconsole.repositories.task_repository",
    "netconsole.services.job_center.task_application_service",
}
status = electron_runtime.main(sys.argv[1:])
loaded = legacy_modules.intersection(sys.modules)
assert not loaded, f"isolated replay loaded legacy modules: {sorted(loaded)}"
raise SystemExit(status)
"""
    result = subprocess.run(
        [sys.executable, "-c", code, "--port", "0", "--dev-mode", mode],
        input=json.dumps({"session_token": TOKEN}) + "\n",
        text=True, capture_output=True, timeout=20, check=False,
    )
    assert result.returncode == 3, result.stderr
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    assert events == [{"event": "netconsole.electron_backend.startup_failed", "message": message}]
    assert not active.exists()


def test_replay_route_modules_do_not_load_legacy_backend(tmp_path):
    active = tmp_path / "fresh-active"
    code = """
import sys
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI
from netconsole.backend import electron_runtime, electron_terminal_receipt
from netconsole.backend.api import v2_product_repository_router
from netconsole.backend.electron_loopback_syslog import register_synthetic_syslog

active = Path(sys.argv[1])
app = FastAPI()
register_synthetic_syslog(app, active=active, authority_site=str(UUID(int=1)))
api = "/api/rail-transit/ground-unattended"
paths = app.openapi()["paths"]
assert set(paths) == {f"{api}/start", f"{api}/execution-runs/{{run_id}}", f"{api}/execution-runs/{{run_id}}/stop"}
assert "post" in paths[f"{api}/start"]
assert "get" in paths[f"{api}/execution-runs/{{run_id}}"]
assert "post" in paths[f"{api}/execution-runs/{{run_id}}/stop"]
assert not active.exists()
assert not (active.parent / "ground-run-ledger").exists()
assert not (active.parent / "v2-capture").exists()

legacy_modules = {
    "netconsole.backend.api.main",
    "netconsole.core.database",
    "netconsole.core.legacy_startup_environment",
    "netconsole.repositories.ground_probe_facts",
    "netconsole.repositories.ground_unattended_repository",
    "netconsole.repositories.task_repository",
    "netconsole.services.ap_identity.query_service",
    "netconsole.services.ground_unattended.application_service",
    "netconsole.services.ground_unattended.history_query",
    "netconsole.services.job_center.local_process_adapter",
    "netconsole.services.job_center.task_application_service",
}
loaded = legacy_modules.intersection(sys.modules)
assert not loaded, f"isolated replay routes loaded legacy modules: {sorted(loaded)}"
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(active)],
        text=True, capture_output=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stderr


def test_ground_v2_ports_and_error_remain_available_from_ordinary_backend():
    from netconsole.services.ground_unattended import application_service, errors, history_query, v2_mode_ports

    assert application_service.GroundV2ModePorts is v2_mode_ports.GroundV2ModePorts
    assert application_service.GroundUnattendedError is errors.GroundUnattendedError
    assert application_service.GroundHistoryQueryError is history_query.GroundHistoryQueryError
    assert history_query.GroundHistoryQueryError is errors.GroundHistoryQueryError


def test_terminal_receipt_replays_sealed_ledger_without_legacy_modules(tmp_path, monkeypatch):
    active = tmp_path / "active"
    active.mkdir(mode=0o700)
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    code = """
import json
import sys
from dataclasses import asdict
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.electron_terminal_receipt import register_terminal_receipt
from netconsole.core.v2_collection_engine import CollectionMode, CollectionProgress
from netconsole.services.v2_ground_run_registry import GroundRunRegistry

active = Path(sys.argv[1])
ledger = active.parent / "ground-run-ledger"
ledger.mkdir(mode=0o700)
site, authority_site = "demo", str(UUID(int=1))
mode = CollectionMode.OFFLINE_REPLAY
writer = GroundRunRegistry(ledger, active_data_root=active)
try:
    start = writer.submit(site, mode, lambda _stop: CollectionProgress())
    deadline = monotonic() + 5
    while monotonic() < deadline:
        terminal = writer.status(site, mode, start.run_id)
        if terminal.state == "COMPLETED":
            break
        sleep(0.01)
    else:
        raise AssertionError("synthetic terminal receipt was not saved")
    payload = json.loads(json.dumps(asdict(writer.pin_terminal(authority_site, site, mode, start.run_id))))
finally:
    assert writer.close()

app = FastAPI()
before = {part.name: part.read_bytes() for part in ledger.iterdir()}
register_terminal_receipt(app, active=active, authority_site=authority_site, payload=payload)
path = f"/api/rail-transit/ground-unattended/execution-runs/{start.run_id}"
with TestClient(app) as client:
    response = client.get(path, params={"expected_site_id": site, "mode": mode.value})
    assert response.status_code == 200
    assert response.json() == terminal.model_dump(mode="json")
    assert response.headers["Cache-Control"] == "no-store"
    response = client.get(path, params={"expected_site_id": "other", "mode": mode.value})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "GROUND_V2_SCOPE"
assert not any(active.iterdir())
assert {part.name: part.read_bytes() for part in ledger.iterdir()} == before
legacy_modules = {
    "netconsole.backend.api.main",
    "netconsole.core.database",
    "netconsole.services.ground_unattended.application_service",
    "netconsole.services.job_center.local_process_adapter",
    "netconsole.services.job_center.task_application_service",
    "netconsole.repositories.task_repository",
}
loaded = legacy_modules.intersection(sys.modules)
assert not loaded, f"terminal receipt loaded legacy modules: {sorted(loaded)}"
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(active)],
        text=True, capture_output=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("mode", "accepted"),
    [
        (None, True), ("", True), ("   ", True),
        ("enabled", True), ("STANDARD", True), (" DiSaBlEd ", True),
        ("disable", False), ("OFFLINE_REPLAY", False), ("COLLECT_ONLY", False),
        ("unrecognized-test-marker", False),
    ],
)
def test_electron_cli_checks_explicit_collection_profile_before_storage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str | None, accepted: bool,
) -> None:
    active = tmp_path / "fresh-active"
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(active))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    for name in ("NETCONSOLE_V2_REPOSITORY_ROOT", "NETCONSOLE_V2_SITE_UUID", "NETCONSOLE_V2_REPOSITORY_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    if mode is None:
        monkeypatch.delenv("NETCONSOLE_COLLECTION_MODE", raising=False)
    else:
        monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", mode)
    code = """
from netconsole.backend import electron_runtime

def deny_storage():
    raise RuntimeError("fixture stopped at the storage boundary")

electron_runtime.PathResolver = deny_storage
raise SystemExit(electron_runtime.main(["--port", "0"]))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        input=json.dumps({"session_token": TOKEN}) + "\n",
        text=True, capture_output=True, timeout=20, check=False,
    )
    assert result.returncode == 3, result.stderr
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    assert all(item["event"] != "netconsole.electron_backend.listening" for item in events)
    assert events[-1]["event"] == "netconsole.electron_backend.startup_failed"
    if accepted:
        assert [event.get("stage") for event in events[:-1]] == ["paths_resolving"]
        assert events[-1]["message"] == "fixture stopped at the storage boundary"
    else:
        assert len(events) == 1
        assert events[-1]["message"] == "NETCONSOLE_COLLECTION_MODE must be disabled, enabled, or standard for Electron Desktop"
        assert "unrecognized-test-marker" not in result.stdout
    assert not active.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows transport shutdown regression")
def test_desktop_server_drains_lifespan_after_windows_peer_resets() -> None:
    drained = False

    @asynccontextmanager
    async def lifespan(_app):
        nonlocal drained
        yield
        drained = True

    config = uvicorn.Config(
        FastAPI(lifespan=lifespan), host="127.0.0.1", port=0, loop=_desktop_uvicorn_loop()
    )
    server = _DesktopUvicornServer(config)

    async def exercise() -> None:
        assert isinstance(asyncio.get_running_loop(), asyncio.SelectorEventLoop)
        async with asyncio.TaskGroup() as tasks:
            running = tasks.create_task(server.serve())
            async with asyncio.timeout(5):
                while not server.started:
                    await asyncio.sleep(0.01)
                address = server.servers[0].sockets[0].getsockname()
                for _ in range(8):
                    with socket.socket() as peer:
                        peer.settimeout(1)
                        peer.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH", 1, 0))
                        peer.connect(address)
                        peer.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n")
                        await asyncio.sleep(0.005)
                server.should_exit = True
                await running
        assert not server.server_state.connections
        assert not server.server_state.tasks
        with socket.socket() as probe:
            probe.settimeout(1)
            assert probe.connect_ex(address) != 0

    with asyncio.Runner(loop_factory=config.get_loop_factory()) as runner:
        runner.run(exercise())
    assert drained


def test_restart_requires_successful_uvicorn_and_component_shutdown() -> None:
    app = FastAPI()
    server = uvicorn.Server(uvicorn.Config(app))
    server.lifespan = LifespanOn(server.config)
    assert _restart_drain_succeeded(app, server)
    server.lifespan.shutdown_failed = True
    assert not _restart_drain_succeeded(app, server)
    server.lifespan.shutdown_failed = False
    server.lifespan.error_occurred = True
    assert not _restart_drain_succeeded(app, server)
    server.lifespan.error_occurred = False
    app.state.shutdown_failed = True
    assert not _restart_drain_succeeded(app, server)


def test_desktop_uvicorn_shutdown_reports_connection_and_task_drain(
    capsys: pytest.CaptureFixture[str],
) -> None:
    class Listener:
        async def wait_closed(self) -> None:
            return None

    async def exercise() -> None:
        server = _DesktopUvicornServer(uvicorn.Config(FastAPI()))
        server.config.app.state.shutdown_requested_at = 1.0
        server.servers = [Listener()]
        connection = object()
        task = asyncio.create_task(asyncio.sleep(0))
        server.server_state.connections.add(connection)
        server.server_state.tasks.add(task)

        async def release() -> None:
            await asyncio.sleep(0.01)
            server.server_state.connections.discard(connection)
            server.server_state.tasks.discard(task)
            await task

        await asyncio.gather(server._wait_tasks_to_complete(), release())

    asyncio.run(exercise())
    records = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if "shutdown_component" in line
    ]

    assert [record["status"] for record in records] == ["DRAINING", "STOPPED"]
    assert records[0]["component_name"] == "uvicorn_drain"
    assert records[0]["active_connections"] == 1
    assert records[0]["active_tasks"] == 1
    assert records[1]["active_connections"] == 0
    assert records[1]["active_tasks"] == 0


@pytest.mark.parametrize("state", [State.OPEN, State.CLOSING, State.CLOSED])
def test_desktop_websocket_shutdown_closes_transport_during_peer_close(state, capsys) -> None:
    async def exercise() -> None:
        closed = []
        writes = []
        protocol = _DesktopWebSocketProtocol(uvicorn.Config(FastAPI()), ServerState(), {})
        protocol.transport = SimpleNamespace(close=lambda: closed.append(True), write=writes.append)
        protocol.handshake_complete = True
        protocol.conn.state = state

        protocol.shutdown()

        assert closed == [True]
        assert bool(writes) is (state is State.OPEN)
        assert protocol.queue.get_nowait() == {"type": "websocket.disconnect", "code": 1012}

    asyncio.run(exercise())
    records = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if "shutdown_component" in line
    ]

    assert [record["status"] for record in records] == ["STOP_REQUESTED", "STOPPED"]
    assert all(record["component_name"] == "uvicorn_websocket_connection" for record in records)


def test_desktop_websocket_reports_transport_loss_before_peer_close() -> None:
    async def exercise() -> None:
        writes = []
        closing = False
        protocol = _DesktopWebSocketProtocol(uvicorn.Config(FastAPI()), ServerState(), {})
        protocol.transport = SimpleNamespace(is_closing=lambda: closing, write=writes.append)
        protocol.handshake_complete = True
        protocol.conn.state = State.OPEN

        await protocol.send({"type": "websocket.send", "text": "heartbeat"})
        assert len(writes) == 1

        closing = True
        with pytest.raises(ClientDisconnected):
            await protocol.send({"type": "websocket.send", "text": "heartbeat"})
        assert len(writes) == 1

    asyncio.run(exercise())


def test_electron_runtime_accepts_only_loopback_configuration() -> None:
    options = parse_options(
        [
            "--host",
            "127.0.0.1",
            "--port",
            "0",
            "--renderer-origin",
            "http://127.0.0.1:5173",
        ]
    )

    assert options == ElectronRuntimeOptions(
        host="127.0.0.1",
        port=0,
        renderer_origin="http://127.0.0.1:5173",
        development=False,
    )


def test_electron_runtime_accepts_explicit_loopback_development_mode() -> None:
    options = parse_options(
        [
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
            "--renderer-origin",
            "http://127.0.0.1:5173",
            "--dev-mode",
        ]
    )

    assert options == ElectronRuntimeOptions(
        host="127.0.0.1",
        port=8000,
        renderer_origin="http://127.0.0.1:5173",
        development=True,
    )


def test_packaged_electron_runtime_rejects_development_mode(monkeypatch) -> None:
    from netconsole.backend import electron_runtime

    monkeypatch.setattr(electron_runtime, "is_packaged_runtime", lambda: True)

    with pytest.raises(SystemExit):
        parse_options(["--host", "127.0.0.1", "--port", "8000", "--dev-mode"])


@pytest.mark.parametrize(
    "arguments",
    [
        ["--host", "0.0.0.0", "--port", "43123"],
        ["--port", "-1"],
        ["--port", "43123", "--renderer-origin", "https://127.0.0.1:5173"],
        ["--port", "43123", "--renderer-origin", "http://localhost:5173"],
        ["--port", "43123", "--renderer-origin", "http://127.0.0.1:5173/path"],
    ],
)
def test_electron_runtime_rejects_unsafe_configuration(arguments: list[str]) -> None:
    with pytest.raises(SystemExit):
        parse_options(arguments)


def test_session_token_is_read_from_bounded_stdin_json() -> None:
    assert read_session_token(io.StringIO(f'{{"session_token":"{TOKEN}"}}\n')) == TOKEN


def test_runtime_handshake_accepts_a_bounded_warm_handoff_owner() -> None:
    handshake = read_runtime_handshake(io.StringIO(json.dumps({
        "session_token": TOKEN,
        "warm_handoff_owner_id": "a" * 32,
    }) + "\n"))

    assert handshake.session_token == TOKEN
    assert handshake.warm_handoff_owner_id == "a" * 32


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "not-json\n",
        '{"session_token":"short"}\n',
        '{"session_token":"contains spaces and is deliberately long enough"}\n',
        f'{{"session_token":"{TOKEN}","warm_handoff_owner_id":"invalid"}}\n',
    ],
)
def test_session_token_rejects_invalid_handshake(payload: str) -> None:
    with pytest.raises(ValueError):
        read_session_token(io.StringIO(payload))


def test_control_stream_requests_shutdown_and_ignores_unknown_messages() -> None:
    server = SimpleNamespace(should_exit=False)
    shutdown_requested = False

    def mark_shutdown() -> None:
        nonlocal shutdown_requested
        shutdown_requested = True

    watch_control_stream(
        io.StringIO('not-json\n{"command":"unknown"}\n{"command":"shutdown"}\n'),
        server,
        on_shutdown=mark_shutdown,
    )

    assert server.should_exit is True


@pytest.mark.parametrize("ground_backlog", [False, True])
def test_restart_reservation_locks_write_admission_until_shutdown(ground_backlog: bool) -> None:
    admission = RestartAdmission()
    app = FastAPI()
    app.state.restart_admission = admission
    app.state.accepting_work = True
    app.state.runtime_services_status = "ready"
    app.state.task_service = SimpleNamespace(
        active_task_snapshot=lambda: {"active_tasks": 0, "active_workers": 0},
    )
    app.state.terminal_session_manager = SimpleNamespace(list_active=lambda: [])
    app.state.terminal_sftp_manager = SimpleNamespace(list_sessions=lambda: [])
    raw_health = {"udp_queue_length": 3, "parser_queue_size": 2, "database_pending_count": 1}
    app.state.ground_unattended_supervisor = (
        SimpleNamespace(
            repository=SimpleNamespace(get_active_run=lambda: {"run_id": "isolated"}),
            syslog_receiver=SimpleNamespace(health_snapshot=lambda: raw_health),
        )
        if ground_backlog
        else None
    )
    app.add_middleware(DesktopShutdownAdmissionMiddleware, state=app.state, admission=admission)

    @app.post("/write")
    def write() -> dict[str, bool]:
        return {"saved": True}

    ticket = "a" * 36
    server = SimpleNamespace(should_exit=False)
    output = io.StringIO()

    def control():
        yield json.dumps({"command": "prepare_restart", "ticket": ticket})
        assert json.loads(output.getvalue().splitlines()[-1])["reason"] == "active_requests"
        admission.leave()
        if ground_backlog:
            yield json.dumps({"command": "prepare_restart", "ticket": ticket})
            status = json.loads(output.getvalue().splitlines()[-1])
            assert status["ready"] is False
            assert status["reason"] == "ground_sqlite_pending"
            assert status["ground_active"] is True
            assert status["sqlite_pending"] == 1
            assert client.post("/write").status_code == 200
            raw_health["database_pending_count"] = 0

        yield json.dumps({"command": "prepare_restart", "ticket": ticket})
        assert json.loads(output.getvalue().splitlines()[-1])["ready"] is True
        assert client.get("/read").status_code == 404
        assert client.post("/write").status_code == 503
        yield json.dumps({"command": "shutdown", "ticket": "b" * 36, "reason": "scheduled_restart"})
        assert not server.should_exit
        yield json.dumps({"command": "shutdown", "ticket": ticket, "reason": "scheduled_restart"})

    with TestClient(app) as client:
        assert client.post("/write").status_code == 200
        assert admission.enter()
        watch_control_stream(control(), server, output, restart_app=app)
        assert client.post("/write").status_code == 503
    assert server.should_exit
    assert app.state.restart_reason == "scheduled_restart"


def test_restart_waits_for_global_process_budget() -> None:
    from netconsole.backend import electron_runtime

    app = FastAPI()
    app.state.restart_admission = RestartAdmission()
    app.state.accepting_work = True
    app.state.runtime_services_status = "ready"
    app.state.task_service = SimpleNamespace(
        active_task_snapshot=lambda: {
            "active_tasks": 0, "active_workers": 0, "process_budget_active": 1,
        },
    )
    app.state.terminal_session_manager = SimpleNamespace(list_active=lambda: [])
    app.state.terminal_sftp_manager = SimpleNamespace(list_sessions=lambda: [])
    app.state.ground_unattended_supervisor = None

    result = electron_runtime._prepare_runtime_restart(app, "c" * 36)

    assert result == {
        "active_requests": 0,
        "active_tasks": 0,
        "active_workers": 0,
        "process_budget_active": 1,
        "active_sessions": 0,
        "ready": False,
        "reason": "active_tasks",
    }


def test_shutdown_progress_monitor_emits_only_count_changes() -> None:
    output = io.StringIO()
    values = [{"active_tasks": 6, "active_workers": 2}, {"active_tasks": 3, "active_workers": 1}, {"active_tasks": 0, "active_workers": 0}]
    app = FastAPI()
    app.state.task_service = SimpleNamespace(active_task_snapshot=lambda: values[0])
    _start_shutdown_progress_monitor(app, output)
    import time

    time.sleep(0.25)
    app.state.task_service.active_task_snapshot = lambda: values[1]
    time.sleep(0.25)
    app.state.task_service.active_task_snapshot = lambda: values[2]
    time.sleep(0.25)
    _stop_shutdown_progress_monitor(app)
    progress = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [item["active_tasks"] for item in progress] == [6, 3, 0]


def test_shutdown_lifecycle_events_are_emitted_as_bounded_json_events() -> None:
    output = io.StringIO()

    emit_shutdown_received(output)
    output.seek(0)
    assert json.loads(output.readline()) == {
        "event": "netconsole.electron_backend.shutdown_received"
    }
    output = io.StringIO()
    emit_shutdown_complete(output)
    assert json.loads(output.getvalue()) == {
        "event": "netconsole.electron_backend.shutdown_complete"
    }
    output = io.StringIO()
    emit_shutdown_ack(output)

    assert json.loads(output.getvalue()) == {
        "event": "netconsole.electron_backend.shutdown_ack"
    }


def test_build_app_forwards_startup_stage_callback(monkeypatch) -> None:
    stages: list[str] = []
    captured: dict[str, object] = {}

    def fake_create_app(*args, **kwargs):
        captured.update(kwargs)
        return FastAPI()

    monkeypatch.setattr("netconsole.backend.electron_runtime.create_app", fake_create_app)

    build_app(
        ElectronRuntimeOptions(host="127.0.0.1", port=0),
        "a" * 32,
        startup_stage=stages.append,
    )

    assert captured["startup_stage"] == stages.append


def test_build_app_emits_opt_in_startup_sql_profile(monkeypatch, tmp_path, capsys) -> None:
    from netconsole.backend import electron_runtime
    from netconsole.core.performance_profiling import current_request_profile
    from netconsole.core.sqlite_utils import connect_sqlite

    def profiled_create_app(*_args, **_kwargs):
        with connect_sqlite(tmp_path / 'startup-profile.sqlite') as connection:
            connection.execute('CREATE TABLE startup_profile (value INTEGER)')
            connection.execute('SELECT COUNT(*) FROM startup_profile').fetchone()
        return FastAPI()

    monkeypatch.setattr(electron_runtime, 'create_app', profiled_create_app)
    monkeypatch.setenv('NETCONSOLE_STARTUP_SQL_PROFILE', '1')
    monkeypatch.setenv('NETCONSOLE_STARTUP_CORRELATION_ID', 'phase-c-sql-test')

    build_app(ElectronRuntimeOptions(host='127.0.0.1', port=0), 'a' * 32)

    event = json.loads(capsys.readouterr().out)
    assert event['event'] == 'netconsole.electron_backend.startup_sql_profile'
    assert event['status'] == 'complete'
    assert event['sql_count'] == 3
    assert event['sql_ms'] >= 0
    assert event['correlation_id'] == 'phase-c-sql-test'
    assert current_request_profile() is None


def test_desktop_shutdown_admission_rejects_new_mutating_requests() -> None:
    app = FastAPI()
    app.state.accepting_work = False
    app.add_middleware(DesktopShutdownAdmissionMiddleware, state=app.state)

    @app.get("/read")
    def read() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/write")
    def write() -> dict[str, bool]:
        return {"ok": True}

    with TestClient(app) as client:
        assert client.get("/read").status_code == 200
        response = client.post("/write")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"


def test_startup_failure_protocol_is_ascii_and_preserves_chinese(monkeypatch, capsys) -> None:
    from netconsole.backend import electron_runtime
    from netconsole.core.storage_manifest import StorageCompatibilityError

    class InstanceLock:
        def __init__(self, _paths, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            pass

    paths = SimpleNamespace(host_environment_profile_path=Path("missing-host-profile.json"))
    monkeypatch.setattr(electron_runtime, "PathResolver", lambda: paths)
    monkeypatch.setattr(electron_runtime, "BackendInstanceLock", InstanceLock)
    monkeypatch.setattr(
        electron_runtime,
        "prepare_storage_manifest",
        lambda _paths: (_ for _ in ()).throw(StorageCompatibilityError("数据目录初始化失败")),
    )

    result = electron_runtime.main(
        ["--host", "127.0.0.1", "--port", "0"],
        stdin=io.StringIO(f'{{"session_token":"{TOKEN}"}}\n'),
    )
    output = capsys.readouterr().out
    events = [json.loads(line) for line in output.splitlines()]

    assert result == 3
    assert output.isascii()
    assert [event["stage"] for event in events[:-1]] == [
        "paths_resolving",
        "paths_resolved",
        "instance_lock_acquiring",
        "instance_lock_acquired",
        "storage_manifest_preparing",
    ]
    assert events[-1]["message"] == "数据目录初始化失败"


@pytest.mark.parametrize("setting,value", [
    ("NETCONSOLE_V2_REPOSITORY_ROOT", "not-a-production-path"),
    ("NETCONSOLE_V2_SITE_UUID", "not-a-site"),
    ("NETCONSOLE_V2_REPOSITORY_PROFILE", ""),
])
def test_desktop_rejects_isolated_v2_before_any_storage_preflight(
    monkeypatch, capsys, setting, value,
) -> None:
    from netconsole.backend import electron_runtime

    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv(setting, value)

    def unexpected_storage():
        pytest.fail("unsupported V2 configuration reached path resolution")

    monkeypatch.setattr(electron_runtime, "PathResolver", unexpected_storage)
    result = electron_runtime.main(
        ["--port", "0"],
        stdin=io.StringIO(f'{{"session_token":"{TOKEN}"}}\n'),
    )
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert result == 3
    assert events == [{
        "event": "netconsole.electron_backend.startup_failed",
        "message": "V2 repository settings require the isolated TEST backend, not Electron Desktop",
    }]


def test_slow_storage_manifest_is_announced_before_work_starts(monkeypatch, capsys) -> None:
    from netconsole.backend import electron_runtime
    from netconsole.core.storage_manifest import StorageCompatibilityError

    class InstanceLock:
        def __init__(self, _paths, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            pass

    def slow_manifest(_paths) -> None:
        output = capsys.readouterr().out
        stages = [json.loads(line)["stage"] for line in output.splitlines()]
        assert stages[-1] == "storage_manifest_preparing"
        raise StorageCompatibilityError("simulated slow storage stop")

    monkeypatch.setattr(electron_runtime, "PathResolver", lambda: object())
    monkeypatch.setattr(electron_runtime, "BackendInstanceLock", InstanceLock)
    monkeypatch.setattr(electron_runtime, "prepare_storage_manifest", slow_manifest)

    result = electron_runtime.main(
        ["--host", "127.0.0.1", "--port", "0"],
        stdin=io.StringIO(f'{{"session_token":"{TOKEN}"}}\n'),
    )

    assert result == 3


def test_upgrade_recovery_is_announced_before_storage_scan(monkeypatch, tmp_path: Path) -> None:
    from netconsole.backend.api import main as api_main
    from netconsole.core.runtime_mode import RuntimeMode

    stages: list[str] = []

    def slow_recovery(_paths):
        assert stages[-1] == "upgrade_recovery_started"
        raise RuntimeError("simulated slow recovery stop")

    monkeypatch.setattr(api_main, "recover_incomplete_upgrades", slow_recovery)

    with pytest.raises(RuntimeError, match="simulated slow recovery stop"):
        api_main.create_app(
            RuntimeMode.TEST,
            paths=SimpleNamespace(
                host_environment_profile_path=tmp_path / "missing-host-profile.json",
                settings_path=tmp_path / "missing-settings.json",
            ),
            startup_stage=stages.append,
        )


def test_active_site_storage_stages_are_emitted_before_slow_operations(monkeypatch) -> None:
    from netconsole.backend.api import main as api_main

    stages: list[str] = []

    class SlowDatabase:
        def __init__(self, _path) -> None:
            pass

        def exists(self) -> bool:
            return True

        def initialize(self) -> None:
            assert stages[-1] == "active_site_database_initializing"

    class SlowFactRepository:
        def __init__(self, _database) -> None:
            pass

        def recover_orphaned_collect_runs(self, *, stale_before: str):
            assert stale_before
            return []

    class SlowIdentityService:
        def __init__(self, _database) -> None:
            pass

        def ensure_index(self, reason: str) -> None:
            assert reason == "backend_startup"
            assert stages[-1] == "ap_identity_index_initializing"

    paths = SimpleNamespace(site_db_path=lambda _site_name: Path("slow-storage.sqlite"))
    monkeypatch.setattr(api_main, "Database", SlowDatabase)
    monkeypatch.setattr(api_main, "DeviceFactRepository", SlowFactRepository)
    monkeypatch.setattr(api_main, "ApIdentityQueryService", SlowIdentityService)

    api_main._initialize_active_site_database(
        paths,
        "demo",
        startup_stage=stages.append,
    )

    assert stages == [
        "active_site_database_initializing",
        "active_site_database_ready",
        "ap_identity_index_initializing",
        "ap_identity_index_ready",
    ]


def test_delayed_collect_run_recovery_waits_for_idle_task_owner(monkeypatch) -> None:
    from netconsole.backend.api import main as api_main

    sleeps: list[float] = []
    recovery_calls: list[tuple[object, tuple[object, ...]]] = []
    state = {"continue": True, "busy": True}

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 2:
            state["busy"] = False

    async def fake_to_thread(function, *args):
        recovery_calls.append((function, args))
        return []

    monkeypatch.setattr(api_main.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(api_main.asyncio, "to_thread", fake_to_thread)
    paths = SimpleNamespace()

    asyncio.run(
        api_main._schedule_collect_run_recovery(
            paths,
            "demo",
            should_continue=lambda: state["continue"],
            is_busy=lambda: state["busy"],
            grace_seconds=301,
            retry_seconds=60,
        )
    )

    assert sleeps == [301, 60]
    assert recovery_calls == [
        (api_main._recover_active_site_collect_runs, (paths, "demo"))
    ]


@pytest.mark.parametrize(
    "snapshot, expected_busy",
    [
        ({"active_tasks": 1, "active_workers": 0}, True),
        ({"active_tasks": 0, "active_workers": 1}, True),
        ({"active_tasks": 0, "active_workers": 0, "process_budget_active": 1}, True),
        ({"active_tasks": 0, "active_workers": 0}, False),
    ],
)
def test_collect_run_recovery_busy_guard_respects_current_task_owner(
    snapshot: dict[str, int], expected_busy: bool
) -> None:
    from netconsole.backend.api import main as api_main

    task_service = SimpleNamespace(active_task_snapshot=lambda: snapshot)

    assert api_main._collect_run_recovery_busy(task_service) is expected_busy


def test_collect_run_recovery_busy_guard_fails_closed_for_unavailable_owner() -> None:
    from netconsole.backend.api import main as api_main

    assert api_main._collect_run_recovery_busy(SimpleNamespace()) is True
    assert api_main._collect_run_recovery_busy(
        SimpleNamespace(active_task_snapshot=lambda: ["invalid"])
    ) is True


@pytest.mark.parametrize("site_recovery", [False, True])
def test_runtime_holds_backend_instance_lock_before_building_application(monkeypatch, capsys, site_recovery) -> None:
    from netconsole.backend import electron_runtime
    from netconsole.backend.api.main import ActiveSiteStartupError

    events: list[object] = []
    recovery_sites = [{"locator": "candidate", "name": "恢复局点"}]

    class InstanceLock:
        warm_handoff = False

        def __init__(self, _paths, **kwargs) -> None:
            events.append(("lock_constructed", kwargs))

        def __enter__(self):
            events.append("lock_acquired")
            return self

        def __exit__(self, *_args) -> None:
            events.append("lock_released")

    class Listener:
        def getsockname(self):
            return ("127.0.0.1", 43210)

        def close(self) -> None:
            events.append("listener_closed")

    monkeypatch.setenv("NETCONSOLE_ACTIVE_SITE_ID", "site-new")
    monkeypatch.setattr(
        electron_runtime,
        "PathResolver",
        lambda: SimpleNamespace(data_root=Path("isolated-data-root")),
    )
    monkeypatch.setattr(electron_runtime, "data_environment", lambda _root: None)
    monkeypatch.setattr(electron_runtime, "_log_host_environment_summary", lambda _paths: None)
    monkeypatch.setattr(electron_runtime, "BackendInstanceLock", InstanceLock)
    monkeypatch.setattr(electron_runtime, "prepare_storage_manifest", lambda _paths: None)
    monkeypatch.setattr(electron_runtime.socket, "create_server", lambda *_args, **_kwargs: Listener())

    def build_app_after_lock(*_args, **_kwargs):
        assert events[1] == "lock_acquired"
        events.append("application_building")
        if site_recovery:
            error = ActiveSiteStartupError("UNKNOWN_SITE", "局点需要恢复", data_root=Path("isolated-data-root"))
            error.recovery_sites = recovery_sites
            raise error
        raise RuntimeError("stop after lock-order assertion")

    monkeypatch.setattr(electron_runtime, "build_app", build_app_after_lock)

    result = electron_runtime.main(
        ["--host", "127.0.0.1", "--port", "0"],
        stdin=io.StringIO(f'{{"session_token":"{TOKEN}"}}\n'),
    )

    assert result == 3
    failure = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert failure["event"] == "netconsole.electron_backend.startup_failed"
    if site_recovery:
        assert failure["active_site_recovery"] == recovery_sites
    else:
        assert "active_site_recovery" not in failure
    assert events == [
        (
            "lock_constructed",
            {"active_site_id": "site-new", "warm_handoff_owner_id": ""},
        ),
        "lock_acquired",
        "application_building",
        "listener_closed",
        "lock_released",
    ]


def test_exit_command_wait_ignores_unknown_messages_and_eof() -> None:
    wait_for_exit_command(io.StringIO('not-json\n{"command":"unknown"}\n{"command":"exit"}\n'))
    wait_for_exit_command(io.StringIO(""))


def test_control_stream_eof_also_requests_shutdown() -> None:
    server = SimpleNamespace(should_exit=False)
    watch_control_stream(io.StringIO(""), server)

    assert server.should_exit is True


def test_electron_runtime_authenticates_http_with_ephemeral_header(tmp_path, monkeypatch) -> None:
    from netconsole.backend import electron_runtime

    original_create_app = electron_runtime.create_app

    def isolated_create_app(*args, **kwargs):
        from netconsole.core.paths import PathResolver

        kwargs["paths"] = PathResolver(tmp_path)
        kwargs["frontend_dist"] = tmp_path / "missing-web-dist"
        return original_create_app(*args, **kwargs)

    monkeypatch.setattr(electron_runtime, "create_app", isolated_create_app)
    app = build_app(ElectronRuntimeOptions("127.0.0.1", 43123), TOKEN)

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 401
        response = client.get(
            "/api/health",
            headers={DESKTOP_SESSION_HEADER: TOKEN},
        )

    assert response.status_code == 200
    assert response.json()["data_root"]
    assert response.json()["active_site_id"]
    assert response.json()["storage_schema_version"] == 1
    assert response.json()["status"] == "ok"


def test_electron_runtime_build_app_emits_the_shared_backend_identity_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from netconsole.backend import electron_runtime
    from netconsole.backend.api import main as api_main

    original_create_app = electron_runtime.create_app
    events: list[tuple[str, str]] = []

    def isolated_create_app(*args, **kwargs):
        kwargs["paths"] = PathResolver(tmp_path)
        kwargs["frontend_dist"] = tmp_path / "missing-web-dist"
        return original_create_app(*args, **kwargs)

    monkeypatch.setattr(electron_runtime, "create_app", isolated_create_app)
    monkeypatch.setattr(
        api_main.app_logger,
        "log_info",
        lambda event, detail="", **_kwargs: events.append((event, detail)),
    )

    build_app(ElectronRuntimeOptions("127.0.0.1", 43123), TOKEN)

    identity_events = [detail for event, detail in events if event == "BUILD_IDENTITY"]
    assert len(identity_events) == 1
    assert "frontend_commit=unknown" in identity_events[0]


def test_electron_backend_initializes_legacy_active_site_before_device_query(
    tmp_path: Path,
) -> None:
    paths = PathResolver(
        app_root=tmp_path / "app",
        data_root=tmp_path / "data",
    )
    site = "legacy-site"
    paths.ensure_site_dirs(site)
    database = Database(paths.site_db_path(site))
    database.initialize()
    created = DeviceRepository(database).create(
        Device(
            name="冻结旧库设备",
            primary_address="198.51.100.81",
            ssh_username="admin",
            ssh_password="secret",
        )
    )
    with database.connect() as connection:
        connection.execute("DROP INDEX IF EXISTS idx_devices_work_scope_status")
        connection.execute("DROP INDEX IF EXISTS idx_devices_project_phase")
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(devices)")
        }
        for column in (
            "work_scope_updated_by",
            "work_scope_updated_at",
            "work_scope_reason",
            "work_scope_status",
            "project_phase",
        ):
            if column in columns:
                connection.execute(f"ALTER TABLE devices DROP COLUMN {column}")
        connection.execute(
            "UPDATE schema_metadata SET value = ? WHERE key = 'schema_version'",
            ("2026.07.29.device_primary_address_identity",),
        )
        connection.commit()

    app = build_app(
        ElectronRuntimeOptions("127.0.0.1", 43123),
        TOKEN,
        paths=paths,
    )
    with TestClient(app) as client:
        response = client.get(
            "/api/device-management/devices",
            headers={DESKTOP_SESSION_HEADER: TOKEN},
        )
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["device_uuid"] == created.device_uuid
    assert response.json()["items"][0]["project_phase"] == "phase_1"
    assert response.json()["items"][0]["work_scope_status"] == "included"

    backups = sorted(
        (
            paths.site_files_dir(site)
            / "backups"
            / "database-migrations"
        ).glob("devices-site-*-before-work-scope-status-*.sqlite")
    )
    assert len(backups) == 1

    restarted = build_app(
        ElectronRuntimeOptions("127.0.0.1", 43123),
        TOKEN,
        paths=paths,
    )
    with TestClient(restarted) as client:
        response = client.get(
            "/api/device-management/devices",
            headers={DESKTOP_SESSION_HEADER: TOKEN},
        )
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert len(
        list(
            (
                paths.site_files_dir(site)
                / "backups"
                / "database-migrations"
            ).glob("devices-site-*-before-work-scope-status-*.sqlite")
        )
    ) == 1


def test_electron_backend_startup_refreshes_stale_identity_index(
    tmp_path: Path,
) -> None:
    paths = PathResolver(
        app_root=tmp_path / "app",
        data_root=tmp_path / "data",
    )
    paths.ensure_site_dirs("demo")
    database = Database(paths.site_db_path("demo"))
    database.initialize()
    AcRepository(database).upsert_ap_extension_point(
        {
            "ap_name": "AP-STARTUP-STALE",
            "ap_point_code": "AP-STARTUP-STALE",
            "ap_vendor": "H3C",
            "ap_mac_display": "74ad-cb9d-3320",
            "station_name": "测试站",
            "belong_type": "station",
        }
    )
    before = ApIdentityQueryService(database).index_state()

    build_app(
        ElectronRuntimeOptions("127.0.0.1", 43123),
        TOKEN,
        paths=paths,
    )

    after = ApIdentityQueryService(database).index_state()
    assert before is not None
    assert after is not None
    assert before["revision"] == 0
    assert after["revision"] == 1
    assert after["source_revision"] >= 0


def test_electron_runtime_does_not_publish_api_documentation(tmp_path, monkeypatch) -> None:
    from netconsole.backend import electron_runtime

    original_create_app = electron_runtime.create_app

    def isolated_create_app(*args, **kwargs):
        from netconsole.core.paths import PathResolver

        kwargs["paths"] = PathResolver(tmp_path)
        kwargs["frontend_dist"] = tmp_path / "missing-web-dist"
        return original_create_app(*args, **kwargs)

    monkeypatch.setattr(electron_runtime, "create_app", isolated_create_app)
    app = build_app(ElectronRuntimeOptions("127.0.0.1", 43123), TOKEN)

    with TestClient(app) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            response = client.get(path, headers={DESKTOP_SESSION_HEADER: TOKEN})
            assert response.status_code == 404
        assert client.get(
            "/api/dev/runtime-status",
            headers={DESKTOP_SESSION_HEADER: TOKEN},
        ).status_code == 404

    assert app.state.api_documentation_enabled is False


def test_electron_development_runtime_is_authenticated_and_redacted(tmp_path, monkeypatch) -> None:
    from netconsole.backend import electron_runtime

    original_create_app = electron_runtime.create_app

    def isolated_create_app(*args, **kwargs):
        from netconsole.core.paths import PathResolver

        kwargs["paths"] = PathResolver(tmp_path)
        kwargs["frontend_dist"] = tmp_path / "missing-web-dist"
        return original_create_app(*args, **kwargs)

    monkeypatch.setattr(electron_runtime, "create_app", isolated_create_app)
    app = build_app(
        ElectronRuntimeOptions(
            "127.0.0.1",
            8000,
            "http://127.0.0.1:5173",
            development=True,
        ),
        TOKEN,
    )

    with TestClient(app, client=("127.0.0.1", 50123)) as client:
        assert client.get("/api/dev/runtime-status").status_code == 401
        response = client.get(
            "/api/dev/runtime-status",
            headers={DESKTOP_SESSION_HEADER: TOKEN},
        )
        session = client.post(
            "/api/dev/session",
            headers={DESKTOP_SESSION_HEADER: TOKEN},
        )
        cookie_status = client.get("/api/dev/runtime-status")
        docs = client.get("/openapi.json")

    assert response.status_code == 200
    body = response.json()
    assert body["runtime_mode"] == "electron-development"
    assert body["frontend_mode"] == "vite"
    assert body["data_root"] == "<redacted>"
    assert body["storage_mode"] == "persistent"
    assert body["data_root_kind"] == "persistent"
    assert body["persistent"] is True
    assert str(tmp_path) not in response.text
    assert TOKEN not in response.text
    assert session.status_code == 204
    set_cookie = session.headers["set-cookie"].lower()
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie
    assert "path=/" in set_cookie
    assert cookie_status.status_code == 200
    assert docs.status_code == 200
    assert app.state.api_documentation_enabled is True


def test_electron_development_api_rejects_non_loopback_client(tmp_path, monkeypatch) -> None:
    from netconsole.backend import electron_runtime

    original_create_app = electron_runtime.create_app

    def isolated_create_app(*args, **kwargs):
        from netconsole.core.paths import PathResolver

        kwargs["paths"] = PathResolver(tmp_path)
        kwargs["frontend_dist"] = tmp_path / "missing-web-dist"
        return original_create_app(*args, **kwargs)

    monkeypatch.setattr(electron_runtime, "create_app", isolated_create_app)
    app = build_app(
        ElectronRuntimeOptions("127.0.0.1", 8000, development=True),
        TOKEN,
    )

    with TestClient(app, client=("192.0.2.10", 50123)) as client:
        response = client.get(
            "/api/dev/runtime-status",
            headers={DESKTOP_SESSION_HEADER: TOKEN},
        )

    assert response.status_code == 403


def test_electron_runtime_cors_is_limited_to_declared_vite_origin(tmp_path, monkeypatch) -> None:
    from netconsole.backend import electron_runtime

    original_create_app = electron_runtime.create_app

    def isolated_create_app(*args, **kwargs):
        from netconsole.core.paths import PathResolver

        kwargs["paths"] = PathResolver(tmp_path)
        kwargs["frontend_dist"] = tmp_path / "missing-web-dist"
        return original_create_app(*args, **kwargs)

    monkeypatch.setattr(electron_runtime, "create_app", isolated_create_app)
    app = build_app(
        ElectronRuntimeOptions("127.0.0.1", 43123, "http://127.0.0.1:5173"),
        TOKEN,
    )

    with TestClient(app) as client:
        allowed = client.options(
            "/api/health",
            headers={
                "Origin": "http://127.0.0.1:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": DESKTOP_SESSION_HEADER,
            },
        )
        denied = client.options(
            "/api/health",
            headers={
                "Origin": "http://127.0.0.1:5174",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": DESKTOP_SESSION_HEADER,
            },
        )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
    assert "access-control-allow-origin" not in denied.headers


@pytest.mark.parametrize("reservation", ["name", "marker", "explicit"])
def test_persistent_v2_never_enters_legacy_electron_bootstrap(tmp_path, monkeypatch, reservation):
    import io
    from types import SimpleNamespace

    from netconsole.backend import electron_runtime

    path = tmp_path / ("NetConsoleData-dev-v2" if reservation == "name" else "custom-development")
    if reservation == "marker":
        path.mkdir()
        # Corrupt metadata still reserves the directory from legacy writes.
        (path / ".netconsole-v2-persistent").write_bytes(b"not a ready manifest")
    if reservation == "explicit":
        monkeypatch.setenv("NETCONSOLE_V2_PERSISTENT", "1")
    monkeypatch.setattr(electron_runtime, "PathResolver", lambda: SimpleNamespace(data_root=path))
    monkeypatch.setattr(
        electron_runtime, "read_runtime_handshake",
        lambda _: SimpleNamespace(session_token="a" * 32, ground_terminal_pin=None, synthetic_syslog_alias=None),
    )
    for operation in ("data_environment", "prepare_storage_manifest", "BackendInstanceLock", "create_app"):
        monkeypatch.setattr(electron_runtime, operation, lambda *_a, **_k: pytest.fail("legacy bootstrap invoked"))
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(path))
    with pytest.raises(RuntimeError, match="V2_PERSISTENT_RUNTIME_NOT_WIRED"):
        electron_runtime.build_app(electron_runtime.ElectronRuntimeOptions("127.0.0.1", 43123), "a" * 32)
    # Real CLI reports the controlled backend startup failure instead of binding.
    assert electron_runtime.main(["--port", "43123"], stdin=io.StringIO()) != 0
    assert not (path / "runtime").exists()
    assert not (path / "sites").exists()


@pytest.mark.parametrize("reservation", ["name", "marker", "explicit"])
@pytest.mark.parametrize("injected", [False, True])
def test_direct_backend_factory_refuses_reserved_v2_before_storage(tmp_path, monkeypatch, reservation, injected):
    from types import SimpleNamespace

    from netconsole.backend.api import main
    from netconsole.core.runtime_mode import RuntimeMode

    path = tmp_path / ("NetConsoleData-dev-v2" if reservation == "name" else "custom-development")
    if reservation == "marker":
        path.mkdir()
        (path / ".netconsole-v2-persistent").write_bytes(b"not a ready manifest")
    if reservation == "explicit":
        monkeypatch.setenv("NETCONSOLE_V2_PERSISTENT", "1")

    def storage_entered(*_args, **_kwargs):
        pytest.fail("legacy storage entered before reserved-root admission")

    paths = SimpleNamespace(data_root=path)
    monkeypatch.setattr(main, "PathResolver", lambda: paths)
    monkeypatch.setattr(main, "prepare_startup_environment", storage_entered)
    with pytest.raises(RuntimeError, match="V2_PERSISTENT_RUNTIME_NOT_WIRED"):
        main.create_app(RuntimeMode.SERVER, paths=paths if injected else None)
    assert not (path / "runtime").exists()
    assert not (path / "sites").exists()
