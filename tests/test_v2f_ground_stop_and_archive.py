"""Actual stop-and-archive HTTP and managed dual-source stop, without device I/O."""

from __future__ import annotations

import base64
import gzip
import io
import json
import os
import socket
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from queue import Full
from threading import Event, local
from time import monotonic, sleep
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_ground_wiring import GroundV2Wiring
from netconsole.application.rail_transit.v2_multi_source_capture import CaptureLane, MultiSourceCapturePlan
from netconsole.backend.api.ground_unattended_router import router
from netconsole.core.feature_flags import FeatureGate
from netconsole.core.paths import PathResolver
from netconsole.core.v2_collection_engine import Capture, CollectionEngine
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, StreamKey, TargetRole
from netconsole.repositories.ground_unattended_repository import GroundUnattendedRepository
from netconsole.services.ground_unattended import syslog_runtime as runtime
from netconsole.services.ground_unattended.application_service import GroundUnattendedApplicationService
from netconsole.services.ground_unattended.supervisor import GroundUnattendedSupervisor
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from tests.test_ground_unattended_schedule import _BaseQuery, _MeshQuery, _VehicleQuery, _network_service
from tests.test_v2d_ground_terminal_receipt import MODE, SITE, V2, get, uid
from tests.test_v2d_ground_terminal_receipt import setup as _managed_setup
managed_setup = _managed_setup


_ROOT = "/api/rail-transit/ground-unattended"
_SITE = "site-a"
_LISTEN = ("192.0.2.110", 55140)
_PEER = ("198.51.100.93", 1514)
_FIRST = b"<34>1 2026-12-18T13:30:01+08:00 f23-test-app ingest 17 FIRST - test payload one"
_SECOND = b"<34>1 2026-12-18T13:30:03+08:00 f23-test-app ingest 19 SECOND - test payload two"


def _deny(*_args, **_kwargs):
    pytest.fail("F23 forbids actual socket I/O and device pollers")


class _NoUdp:
    def __init__(self):
        self.closed = Event()

    def setsockopt(self, *_):
        pass

    def settimeout(self, *_):
        pass

    def bind(self, address):
        assert address == _LISTEN

    def getsockname(self):
        return _LISTEN

    def close(self):
        self.closed.set()

    def recvfrom(self, count):
        assert count >= 4096
        self.closed.wait(0.02)
        raise socket.timeout()


class _SocketAPI:
    def __getattr__(self, name):
        return getattr(socket, name)

    @staticmethod
    def socket(*_):
        return _NoUdp()


class _NoTcp:
    def __init__(self, address, handler):
        assert address == _LISTEN and handler is runtime._GroundTcpHandler
        self.closed = Event()

    def serve_forever(self, **_):
        assert self.closed.wait(10)

    def shutdown(self):
        self.closed.set()

    server_close = shutdown


def _wait(predicate):
    timeout = monotonic() + 6
    while monotonic() < timeout:
        value = predicate()
        if value:
            return value
        sleep(0.01)
    pytest.fail("F23 actual worker did not reach expected state")


def _payload(record):
    return base64.b64decode(record["raw_bytes_base64"], validate=True)


def _inject(receiver, payload):
    handler = object.__new__(runtime._GroundTcpHandler)
    handler.server = receiver._tcp_server
    handler.client_address = _PEER
    handler.rfile = io.BytesIO(str(len(payload)).encode() + b" " + payload)
    handler.handle()


def _legacy_app(paths, monkeypatch):
    repository = GroundUnattendedRepository(paths.ground_unattended_db_path(_SITE), site_id=_SITE)
    run_clock = datetime.now(ZoneInfo("Asia/Shanghai")).replace(hour=15, minute=0, second=0, microsecond=0)
    # The manual-start API persists its own wall-clock start time. Keep that
    # test clock aligned with the fixture supervisor clock; otherwise an
    # afternoon run appears to have a start in the future and recovery closes
    # it before the intended stop/restore assertions execute.
    from netconsole.services.ground_unattended import application_service as ground_service

    class FixtureDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return run_clock.astimezone().replace(tzinfo=None)
            return run_clock.astimezone(tz)

    monkeypatch.setattr(ground_service, "datetime", FixtureDateTime)
    supervisor = GroundUnattendedSupervisor(
        paths, site_id=_SITE, repository=repository, base_query=_BaseQuery(),
        mesh_query=_MeshQuery(), vehicle_query=_VehicleQuery(), network_service=_network_service(),
        now_provider=lambda: run_clock,
    )
    monkeypatch.setattr(supervisor, "_schedule_arp_poll", lambda *_: None)
    monkeypatch.setattr(supervisor, "_ensure_ac_resident_pollers", lambda *_: None)
    monkeypatch.setattr(supervisor, "_poll_if_due", lambda *_a, **_kw: None)
    app = FastAPI()
    app.state.feature_gate = FeatureGate(root=paths.app_root, packaged_runtime=False)
    app.state.feature_gate.features["module.ground_unattended"].update(enabled=True)
    app.state.ground_unattended_application_service = GroundUnattendedApplicationService(
        paths, site_id=_SITE, repository=repository, supervisor=supervisor, network_service=_network_service(),
    )
    app.include_router(router, prefix="/api")
    return app, repository, supervisor


def _close(supervisor, app):
    supervisor.syslog_receiver.stop()
    app.state.ground_unattended_application_service.quick_ping.close()
    for executor in (supervisor._config_executor, supervisor._ac_basic_executor, supervisor._arp_executor):
        executor.shutdown(wait=True, cancel_futures=True)


def _guard_device_sockets(monkeypatch):
    # asyncio may use CPython's TCP-loopback socketpair fallback on Windows.
    # Keep the exception inside that stdlib call and permit only its own newly
    # bound ephemeral endpoint. Application/device sockets remain denied.
    original_pair = socket.socketpair
    original_bind = socket.socket.bind
    original_connect = socket.socket.connect
    creating_pair = local()

    def pair(*args, **kwargs):
        if getattr(creating_pair, "active", False):
            _deny()
        creating_pair.active = True
        creating_pair.endpoint = None
        try:
            return original_pair(*args, **kwargs)
        finally:
            creating_pair.active = False
            creating_pair.endpoint = None

    def bind(sock, address):
        if not (getattr(creating_pair, "active", False)
                and creating_pair.endpoint is None
                and sock.type == socket.SOCK_STREAM
                and isinstance(address, tuple)
                and address[:2] in {("127.0.0.1", 0), ("::1", 0)}):
            _deny()
        original_bind(sock, address)
        creating_pair.endpoint = sock.getsockname()[:2]

    def connect(sock, address):
        if not (getattr(creating_pair, "active", False)
                and sock.type == socket.SOCK_STREAM
                and isinstance(address, tuple)
                and address[:2] == creating_pair.endpoint):
            _deny()
        return original_connect(sock, address)

    monkeypatch.setattr(socket, "socketpair", pair)
    monkeypatch.setattr(socket.socket, "bind", bind)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _deny)
    monkeypatch.setattr(socket, "getaddrinfo", _deny)


def test_windows_style_event_loop_socketpair_keeps_direct_sockets_denied(monkeypatch):
    fallback = getattr(socket, "_fallback_socketpair", None)
    if fallback is None:
        pytest.skip("This Python does not expose the TCP socketpair fallback")
    monkeypatch.setattr(socket, "socketpair", fallback)
    _guard_device_sockets(monkeypatch)
    left, right = socket.socketpair()
    with left, right:
        left.sendall(b"F23")
        right.settimeout(1)
        assert right.recv(3) == b"F23"
    with socket.socket() as direct:
        with pytest.raises(pytest.fail.Exception, match="forbids actual socket"):
            direct.bind(("127.0.0.1", 0))


@pytest.fixture
def legacy(tmp_path, monkeypatch):
    monkeypatch.delenv("NETCONSOLE_COLLECTION_MODE", raising=False)
    monkeypatch.delenv("NETCONSOLE_GROUND_SYSLOG_INGRESS_SPOOL_MAX_KIB", raising=False)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setattr(runtime, "socket", _SocketAPI())
    monkeypatch.setattr(runtime, "TcpServer", _NoTcp)
    _guard_device_sockets(monkeypatch)
    paths = PathResolver(tmp_path / "app", tmp_path / "data")
    paths.site_dir(_SITE).mkdir(parents=True)
    app, repo, supervisor = _legacy_app(paths, monkeypatch)
    repo.save_profile(repo.get_profile().model_copy(update={
        "enabled": True, "syslog_server_ip": _LISTEN[0], "syslog_server_port": _LISTEN[1],
        "syslog_transport": "TCP", "udp_queue_capacity": 100,
    }))
    try:
        with TestClient(app) as client:
            yield paths, app, repo, supervisor, client
    finally:
        _close(supervisor, app)


def test_formal_ground_start_and_stop_run_through_supervisor_scheduler_worker(legacy, monkeypatch):
    _, _, repository, supervisor, client = legacy
    submitted: list[str] = []
    original_submit = supervisor.task_scheduler.submit

    def record_submit(task_type, callback, **kwargs):
        submitted.append(str(task_type))
        return original_submit(task_type, callback, **kwargs)

    monkeypatch.setattr(supervisor.task_scheduler, "submit", record_submit)
    started = client.post(
        _ROOT + "/start",
        json={"mode": "STANDARD", "expected_site_id": _SITE},
    )
    assert started.status_code == 202, started.text
    supervisor.start()
    try:
        run = _wait(lambda: (
            active if (active := repository.get_active_run()) and active["state"] == "RUNNING" else None
        ))
        assert run is not None

        stopped = client.post(_ROOT + "/stop-and-archive")
        assert stopped.status_code == 202, stopped.text
        operation_id = stopped.json()["operation_id"]
        operation = _wait(lambda: (
            current.json() if (current := client.get(_ROOT + "/operations/" + operation_id)).status_code == 200
            and current.json()["operation_state"] in {"COMPLETED", "FAILED"} else None
        ))
        assert operation["operation_state"] == "COMPLETED"
        assert operation["archive_outcome"] == {"kind": "READY"}

        snapshot = supervisor.task_scheduler.snapshot()
        assert snapshot["queue_lengths"]["GROUND_ORCHESTRATION"] == 0
        assert snapshot["completed_tasks"] >= 1
        assert submitted.count("GROUND_ORCHESTRATION") >= 2
    finally:
        if supervisor.running:
            supervisor.close(timeout_seconds=5, record_run_checkpoint=False)


def _start(client, supervisor):
    answer = client.post(_ROOT + "/start", json={"mode": "STANDARD", "expected_site_id": _SITE})
    assert answer.status_code == 202, answer.text
    supervisor._tick()
    run = supervisor.repository.get_active_run()
    assert run and run["state"] == "RUNNING"
    return run


def _stop(client, supervisor, expected_run):
    answer = client.post(_ROOT + "/stop-and-archive")
    assert answer.status_code == 202, answer.text
    assert answer.json()["run_id"] == expected_run and answer.json()["state"] == "STOPPING"
    supervisor._tick()
    result = client.get(_ROOT + "/operations/" + answer.json()["operation_id"])
    assert result.status_code == 200, result.text
    return result.json()


def _active_raw(repo, run_id):
    rows = repo.list_raw_files_for_run(run_id)
    assert rows and all(row["parse_status"] and row["status"] != "OPEN" for row in rows)
    out = {}
    for row in rows:
        rel = row["relative_path"]
        path = repo.db_path.parent / rel
        registered = path if path.is_file() else repo.db_path.parent / row["gzip_path"]
        stored = registered.read_bytes()
        data = gzip.decompress(stored) if registered != path else stored
        assert sha256(data).hexdigest() == row["sha256"]
        out[rel] = (row["file_id"], tuple(_payload(json.loads(line)) for line in data.splitlines()), registered.stat().st_mtime_ns, stored)
    return out


@pytest.mark.parametrize("route", ["stop", "stop-and-archive"])
def test_stop_rejects_a_stale_site_or_run_target_without_dispatching(legacy, route):
    _, _, repo, supervisor, client = legacy
    run_id = _start(client, supervisor)["run_id"]
    before = repo.get_run(run_id)
    incomplete = client.post(f"{_ROOT}/{route}", json={"expected_site_id": _SITE})
    assert incomplete.status_code == 422 and repo.get_run(run_id) == before
    for target, code in (
        ({"expected_site_id": "site-other", "expected_run_id": run_id}, "GROUND_SITE_CHANGED"),
        ({"expected_site_id": _SITE, "expected_run_id": "previous-run"}, "GROUND_RUN_CHANGED"),
    ):
        answer = client.post(f"{_ROOT}/{route}", json=target)
        assert answer.status_code == 409, answer.text
        assert answer.json()["detail"]["code"] == code
        assert repo.get_run(run_id) == before and repo.list_operations(run_id=run_id) == []
    answer = client.post(f"{_ROOT}/{route}", json={"expected_site_id": _SITE, "expected_run_id": run_id})
    assert answer.status_code == 202 and answer.json()["run_id"] == run_id


@pytest.mark.parametrize("route", ["stop", "stop-and-archive"])
def test_stop_queue_rejection_closes_operation_and_restores_run(legacy, monkeypatch, route):
    _, _, repo, supervisor, client = legacy
    run_id = _start(client, supervisor)["run_id"]

    def reject_request(*_args, **_kwargs):
        raise RuntimeError("GROUND_ORCHESTRATION_QUEUE_FULL")

    monkeypatch.setattr(supervisor, "request", reject_request)
    response = client.post(_ROOT + f"/{route}")

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "GROUND_ORCHESTRATION_QUEUE_FULL"
    assert repo.get_run(run_id)["state"] == "RUNNING"
    [operation] = repo.list_operations(run_id=run_id)
    assert operation["operation_state"] == "FAILED"
    assert operation["operation_stage"] == "QUEUE_REJECTED"
    assert operation["failure_code"] == "GROUND_ORCHESTRATION_QUEUE_FULL"
    assert operation["completed_at"]


@pytest.mark.parametrize("archive_first", [False, True], ids=["normal-first", "archive-first"])
def test_overlapping_stop_modes_report_the_durable_existing_mode(legacy, archive_first):
    paths, _, repo, supervisor, client = legacy
    run_id = _start(client, supervisor)["run_id"]
    _inject(supervisor.syslog_receiver, _FIRST)
    _wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 1)
    first_route, other_route = (
        ("stop-and-archive", "stop") if archive_first else ("stop", "stop-and-archive")
    )
    accepted = client.post(f"{_ROOT}/{first_route}")
    assert accepted.status_code == 202, accepted.text
    operation_id = accepted.json()["operation_id"]
    duplicate = client.post(f"{_ROOT}/{first_route}")
    assert duplicate.status_code == 202 and duplicate.json()["operation_id"] == operation_id
    assert "existing_stop_mode" not in duplicate.json()
    before = repo.get_run(run_id)
    pending = repo.get_operation(operation_id)

    conflicting = client.post(f"{_ROOT}/{other_route}")
    assert conflicting.status_code == 202, conflicting.text
    assert conflicting.json()["operation_id"] == operation_id
    assert conflicting.json()["existing_stop_mode"] == ("STOP_AND_ARCHIVE" if archive_first else "STOP")
    assert "未切换" in conflicting.json()["message"]
    assert repo.get_run(run_id) == before and repo.list_operations(run_id=run_id) == [pending]

    supervisor._tick()
    terminal = client.get(f"{_ROOT}/operations/{operation_id}")
    assert terminal.status_code == 200 and terminal.json()["operation_state"] == "COMPLETED"
    assert len(repo.list_operations(run_id=run_id)) == 1 and repo.get_active_run() is None
    if archive_first:
        assert terminal.json()["archive_outcome"] == {"kind": "READY"}
        [row] = repo.list_archives()
        artifact = paths.ground_unattended_root(_SITE) / row["relative_path"]
        assert sha256(artifact.read_bytes()).hexdigest() == row["sha256"]
    else:
        assert terminal.json()["operation_type"] == "STOP"
        assert "archive_outcome" not in terminal.json() and repo.list_archives() == []


@pytest.mark.parametrize("stale_route", ["stop", "stop-and-archive"])
def test_delayed_stop_does_not_reopen_a_run_that_finished_archiving(legacy, monkeypatch, stale_route):
    paths, _, repo, supervisor, client = legacy
    run = _start(client, supervisor)
    run_id = run["run_id"]
    _inject(supervisor.syslog_receiver, _FIRST)
    _wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 1)
    entered, release = Event(), Event()
    original = repo.create_active_operation_if_absent

    def delay_first_stop(values, **kwargs):
        if not entered.is_set():
            entered.set()
            assert release.wait(10)
        return original(values, **kwargs)

    monkeypatch.setattr(repo, "create_active_operation_if_absent", delay_first_stop)
    with ThreadPoolExecutor(max_workers=1) as pool:
        stale = pool.submit(client.post, f"{_ROOT}/{stale_route}")
        try:
            assert entered.wait(10)
            completed = _stop(client, supervisor, run_id)
            assert completed["archive_outcome"] == {"kind": "READY"}
            row = repo.get_archive(completed["result_summary"]["archive_id"])
            artifact = paths.ground_unattended_root(_SITE) / row["relative_path"]
            before = artifact.read_bytes()
            terminal = repo.get_run(run_id)
            assert repo.get_active_run() is None
        finally:
            release.set()
        rejected = stale.result(timeout=10)

    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["detail"]["code"] == "RUN_NOT_ACTIVE"
    assert repo.get_run(run_id) == terminal and repo.get_active_run() is None
    assert [item["operation_id"] for item in repo.list_operations(run_id=run_id)] == [
        completed["operation_id"]
    ]
    assert artifact.read_bytes() == before
    assert sha256(before).hexdigest() == row["sha256"]


def test_ready_archive_survives_cold_catalog_and_does_not_claim_resident_ping_stopped(legacy, monkeypatch):
    paths, _, repo, supervisor, client = legacy
    a = _start(client, supervisor)
    _inject(supervisor.syslog_receiver, _FIRST)
    _inject(supervisor.syslog_receiver, _SECOND)
    _wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 2)
    op = _stop(client, supervisor, a["run_id"])
    assert op["operation_state"] == "COMPLETED", op
    assert op["archive_outcome"] == {"kind": "READY"}
    summary = op["result_summary"]
    assert summary["ping"] == {"success": True, "state": "RESIDENT"} and not summary["fping_processes_exited"]
    assert summary["syslog"]["data_complete"] and summary["syslog"]["projection_flushed"]
    assert summary["archive_status"] == "READY"
    assert summary["syslog_record_count"] == 2
    row = repo.get_archive(summary["archive_id"])
    target = paths.ground_unattended_root(_SITE) / row["relative_path"]
    saved = target.read_bytes()
    assert sha256(saved).hexdigest() == row["sha256"] == summary["archive_sha256"]
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["run_id"] == a["run_id"] and manifest["site_id"] == _SITE
        [raw] = [file for file in manifest["files"] if file["path"].startswith("realtime/syslog/")]
        data = archive.read(raw["path"])
        assert raw["sha256"] == sha256(data).hexdigest()
        records = [json.loads(line) for line in data.splitlines()]
        assert [record["global_receive_sequence"] for record in records] == [1, 2]
        assert tuple(_payload(record) for record in records) == (_FIRST, _SECOND)
    assert not supervisor.syslog_receiver.running and not repo.get_active_run()

    b = _start(client, supervisor)
    assert b["run_date"] == a["run_date"] and b["run_id"] != a["run_id"]
    _inject(supervisor.syslog_receiver, _SECOND)
    _wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 1)
    newer = _stop(client, supervisor, b["run_id"])
    assert newer["result_summary"]["archive_status"] == "READY"
    assert newer["result_summary"]["archive_id"] != row["archive_id"] and target.read_bytes() == saved

    app2, cold_repo, supervisor2 = _legacy_app(paths, monkeypatch)
    try:
        with TestClient(app2) as cold:
            catalog = cold.get(_ROOT + "/archives")
            assert catalog.status_code == 200, catalog.text
            assert {item["archive_id"] for item in catalog.json()["items"]} == {row["archive_id"], newer["result_summary"]["archive_id"]}
            checked = cold.post(_ROOT + f"/archives/{row['archive_id']}/verify")
            assert checked.status_code == 200, checked.text
            assert checked.json()["validation"]["status"] == "READY"
            assert checked.json()["validation"]["archive_sha256"] == row["sha256"]
            assert cold_repo.get_archive(row["archive_id"])["sha256"] == sha256(saved).hexdigest()
            assert not supervisor2.syslog_receiver.running and target.read_bytes() == saved
    finally:
        _close(supervisor2, app2)


def test_published_archive_registration_is_not_a_fresh_integrity_check(legacy):
    paths, _, repo, supervisor, client = legacy
    run = _start(client, supervisor)
    _inject(supervisor.syslog_receiver, _FIRST)
    _wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 1)
    completed = _stop(client, supervisor, run["run_id"])
    assert completed["archive_outcome"] == {"kind": "READY"}
    archive_id = completed["result_summary"]["archive_id"]
    detail_url = f"{_ROOT}/archives/{archive_id}"
    download_url = f"{_ROOT}/artifacts/{archive_id}/download"
    original = repo.get_archive(archive_id)
    archive = paths.ground_unattended_root(_SITE) / original["relative_path"]
    saved = archive.read_bytes()
    checked = client.get(detail_url + "/detail")
    assert checked.status_code == 200 and checked.json()["validation"]["archive_sha256"] == sha256(saved).hexdigest()
    assert client.get(download_url).content == saved

    archive.write_bytes(saved[:-1])  # TEST-only disk fault, not a change to the persisted archive receipt.
    for failed in (client.post(detail_url + "/verify"), client.get(download_url)):
        assert failed.status_code == 409 and failed.json()["detail"]["code"] == "ARCHIVE_INTEGRITY_FAILED"
    assert client.get(detail_url + "/summary-download").status_code == 200
    assert repo.get_archive(archive_id) == original
    assert client.get(detail_url).json()["archive_status"] == "READY"

    archive.write_bytes(saved)
    verified = client.post(detail_url + "/verify")
    assert verified.status_code == 200 and verified.json()["validation"]["archive_sha256"] == sha256(saved).hexdigest()
    assert client.get(download_url).content == saved
    assert repo.get_archive(archive_id) == original


@pytest.mark.parametrize("retained_plain", [False, True], ids=["managed-gzip", "cleanup-pending-plain"])
def test_same_day_restart_after_write_failure_preserves_confirmed_owner_and_never_publishes_mixed_zip(
    legacy, monkeypatch, retained_plain,
):
    paths, _, repo, supervisor, client = legacy
    a = _start(client, supervisor)
    _inject(supervisor.syslog_receiver, _FIRST)
    _wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 1)
    with monkeypatch.context() as hook:
        def fail_export(*_args, **_kwargs):
            raise OSError("F23 synthetic archive write fault")
        hook.setattr(supervisor.archive_service, "_write_zip", fail_export)
        if retained_plain:
            unlink = Path.unlink

            def keep_registered_copy(path, *args, **kwargs):
                if path.suffix == ".ndjson" and "realtime" in path.parts and "syslog" in path.parts:
                    raise OSError("F23 synthetic deferred cleanup")
                return unlink(path, *args, **kwargs)

            hook.setattr(Path, "unlink", keep_registered_copy)
        op = _stop(client, supervisor, a["run_id"])
    assert op["operation_state"] == "FAILED" and op["failure_code"] == "GROUND_UNATTENDED_ARCHIVE_FAILED"
    assert op["result_summary"]["syslog"]["data_complete"] and op["result_summary"]["syslog"]["projection_flushed"]
    assert op["result_summary"]["archive_status"] == "FAILED"
    old = _active_raw(repo, a["run_id"])
    [old_row] = repo.list_raw_files_for_run(a["run_id"])
    assert (repo.db_path.parent / old_row["relative_path"]).is_file() is retained_plain
    assert (repo.db_path.parent / old_row["gzip_path"]).is_file()

    b = _start(client, supervisor)
    assert b["run_date"] == a["run_date"] and b["run_id"] != a["run_id"]
    # The old actual raw registry record must not be reassigned at B startup.
    assert repo.get_raw_file(old_row["file_id"]) == old_row
    assert not repo.list_raw_files_for_run(b["run_id"])
    _inject(supervisor.syslog_receiver, _SECOND)
    _wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 1)
    after = _stop(client, supervisor, b["run_id"])
    assert after["operation_state"] == "FAILED" and after["failure_code"] == "GROUND_UNATTENDED_ARCHIVE_FAILED", after
    assert after["result_summary"]["syslog"]["data_complete"]
    assert _active_raw(repo, a["run_id"]) == old
    assert {payload for _, records, _, _ in _active_raw(repo, b["run_id"]).values() for payload in records} == {_SECOND}
    assert all(archive["archive_status"] != "READY" for archive in repo.list_archives())
    assert not list(paths.ground_unattended_archives_dir(_SITE).glob("*.zip"))
    app2, cold_repo, supervisor2 = _legacy_app(paths, monkeypatch)
    try:
        # Recovery of the earlier FAILED catalog row uses the same archive service.
        # It must not absorb the later stopped run or mutate either registration.
        supervisor2._recover_on_start()
        assert cold_repo.get_raw_file(old_row["file_id"]) == old_row
        assert _active_raw(cold_repo, a["run_id"]) == old
        assert all(archive["archive_status"] != "READY" for archive in cold_repo.list_archives())
        assert not list(paths.ground_unattended_archives_dir(_SITE).glob("*.zip"))
    finally:
        _close(supervisor2, app2)


@pytest.mark.parametrize("fault", ["projection", "raw_gap"])
@pytest.mark.parametrize(("trigger", "ac_stop_timeout"), [
    ("manual", False),
    ("manual", True),
    ("schedule", True),
])
def test_stop_status_separates_projection_deferral_from_unwritten_raw(legacy, monkeypatch, fault, trigger, ac_stop_timeout):
    paths, _, repo, supervisor, client = legacy
    clock = [supervisor.now_provider()]
    frozen_end = None
    if trigger == "manual":
        run = _start(client, supervisor)
    else:
        repo.save_profile(repo.get_profile().model_copy(update={
            "schedule_start_time": "07:00", "schedule_end_time": "23:00", "timezone": "Asia/Shanghai",
        }))
        monkeypatch.setattr(supervisor, "now_provider", lambda: clock[0])
        supervisor._tick()  # Real scheduling decision; no manual start or stop request.
        run = repo.get_active_run()
        assert run and run["state"] == "RUNNING"
        frozen_end = datetime.fromisoformat(run["scheduled_end_at"])
        assert frozen_end.hour == 23
        repo.save_profile(repo.get_profile().model_copy(update={"schedule_end_time": "16:00"}))
    receiver = supervisor.syslog_receiver
    with monkeypatch.context() as hook:
        if ac_stop_timeout:
            def request_stop_run(*, site_name, run_id, timeout_seconds):
                assert site_name == _SITE and run_id == run["run_id"] and timeout_seconds > 0
                return SimpleNamespace(success=False, pollers=[])

            hook.setattr(supervisor, "ac_resident_service", SimpleNamespace(
                request_stop_run=request_stop_run, list_statuses=lambda **_scope: [],
            ))
        if fault == "projection":
            def full(*_args):
                raise Full("F23 simulated parser queue admission pressure")
            hook.setattr(receiver._parser_queue, "put_nowait", full)
            hook.setattr(receiver, "_PARSER_SPOOL_MAX_BYTES", 1)
        else:
            write = runtime.RawStreamWriter.write
            def reject_second(writer, record, timestamp):
                if _payload(record) == _SECOND:
                    raise OSError("F23 synthetic raw sink failure before write")
                return write(writer, record, timestamp)
            hook.setattr(runtime.RawStreamWriter, "write", reject_second)
        _inject(receiver, _FIRST)
        _inject(receiver, _SECOND)
        if fault == "projection":
            _wait(lambda: receiver.health_snapshot()["projection_deferred_count"] == 2)
        else:
            _wait(lambda: receiver.health_snapshot()["raw_write_failed_count"] == 1)
        health = client.get(_ROOT + "/health")
        assert health.status_code == 200, health.text
        assert health.json()["received"] == 2
        if frozen_end is None:
            op = _stop(client, supervisor, run["run_id"])
            assert op["stop_trigger"] == "USER_STOP_AND_ARCHIVE"
        else:
            clock[0] = frozen_end - timedelta(seconds=1)
            supervisor._tick()
            assert repo.get_active_run()["state"] == "RUNNING"
            assert client.get(_ROOT + "/operations/latest").json() is None
            clock[0] = frozen_end
            supervisor._tick()
            accepted = client.get(_ROOT + "/operations/active")
            assert accepted.status_code == 200, accepted.text
            receipt = accepted.json()
            assert receipt["run_id"] == run["run_id"] and receipt["operation_type"] == "STOP_AND_ARCHIVE"
            assert receipt["stop_trigger"] == "SCHEDULE_END" and receipt["requested_by"] == "schedule"
            assert receipt["operation_state"] == "RUNNING" and receipt["operation_stage"] == "STOP_REQUESTED"
            supervisor._tick()  # Finalize the scheduled operation using the same real worker and archive boundary.
            latest = client.get(_ROOT + "/operations/latest")
            assert latest.status_code == 200, latest.text
            op = latest.json()
            assert op["operation_id"] == receipt["operation_id"] and op["stop_trigger"] == "SCHEDULE_END"
            assert client.get(_ROOT + "/operations/" + op["operation_id"]).json() == op
            assert client.get(_ROOT + "/operations/active").json() is None
    assert op["operation_state"] == "FAILED"
    summary = op["result_summary"]
    assert summary.get("archive_status") != "READY"
    assert summary["syslog"]["received_count"] == 2 and not summary["syslog"]["alive_thread_names"]
    ac_failures = [row for row in summary["stop_failures"] if row["component"] == "ac_resident_poller"]
    assert [row["code"] for row in ac_failures] == (["AC_POLLER_STOP_TIMEOUT"] if ac_stop_timeout else [])
    if ac_stop_timeout:
        assert op["failure_code"] == "AC_POLLER_STOP_TIMEOUT"
        assert summary["ac_resident_stop_state"] == "TIMED_OUT"
        assert repo.get_run(run["run_id"])["state"] == "COMPLETED"  # Ended, not a safe-stop/ZIP receipt.
    codes = {row["code"] for row in summary["stop_failures"] if row["component"] == "syslog"}
    retained = {payload for _, records, _, _ in _active_raw(repo, run["run_id"]).values() for payload in records}
    if fault == "projection":
        assert op["archive_outcome"] == {"kind": "PROJECTION_DEFERRED"}
        assert codes == {"SYSLOG_PROJECTION_DEFERRED"}
        assert summary["syslog_stop_state"] == "PROJECTION_DEFERRED"
        assert summary["syslog"]["data_complete"] and not summary["syslog"]["projection_flushed"]
        assert summary["syslog"]["dropped_count"] == 0 and retained == {_FIRST, _SECOND}
    else:
        assert op["archive_outcome"] == {"kind": "RAW_INCOMPLETE"}
        assert "SYSLOG_RAW_INCOMPLETE" in codes and "SYSLOG_PROJECTION_DEFERRED" not in codes
        assert not summary["syslog"]["data_complete"] and summary["syslog"]["dropped_count"] == 1
        assert retained == {_FIRST}
    assert client.get(_ROOT + "/archives").json()["items"] == []
    assert not list(paths.ground_unattended_archives_dir(_SITE).glob("*.zip"))


def test_actual_managed_dual_stop_drains_two_sources_and_never_reopens_their_sealed_generations(managed_setup):
    app, reader, _snapshot, active, ledger = managed_setup
    base = active.parent / "v2-capture"
    sources = {
        "quick_ping": (CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY, (
            b'{"resp":{"host":"192.0.2.9","seq":1,"rtt":0}}\r\n',
            b'{"resp":{"host":"192.0.2.9","seq":2,"rtt":2.5}}\r\n',
        )),
        "syslog": (CaptureFormat.SYSLOG_APPLICATION_BYTES, TargetRole.UNKNOWN, (_FIRST, _SECOND)),
    }
    sinks = {
        name: FileReceiptSink(base, StreamKey(V2, uid(40 + index), uid(50 + index), uid(60 + index)))
        for index, name in enumerate(sources)
    }
    admitted = {name: Event() for name in sources}
    release_inflight = Event()
    calls = []
    phase = "stop"

    def capture_plan():
        def lane(name, sink):
            fmt, role, payload = sources[name]
            def read(selector, _remaining, stop_token):
                calls.append((phase, name, selector))
                if phase == "stop":
                    assert selector in {"one", "two"}
                    if selector == "two":
                        admitted[name].set()
                        assert stop_token.wait(4) and release_inflight.wait(4)
                return Capture(payload[int(selector == "two")], fmt, role)
            selectors = ("one", "two", "do-not-read") if phase == "stop" else ("one",)
            return CaptureLane(name, sink.stream, selectors, read, sink.commit, fmt, role, segment=sink)
        return MultiSourceCapturePlan(V2, tuple(lane(name, sink) for name, sink in sinks.items()))

    body = {"expected_site_id": SITE, "mode": MODE.value}

    def start(client):
        result = client.post(_ROOT + "/start", json=body)
        assert result.status_code == 202, result.text
        return result.json()["run_id"]

    def terminal(client, run):
        def settled():
            answer = get(client, run)
            assert answer.status_code == 200, answer.text
            state = answer.json()
            return state if state["state"] in {"COMPLETED", "FAILED", "CANCELLED"} else None
        return _wait(settled)

    original = GroundRunRegistry(ledger, active_data_root=active)
    try:
        wiring = GroundV2Wiring(SITE, V2, CollectionEngine(), runs=original, capture_plan=capture_plan)
        with TestClient(app(ground_v2_wiring=wiring)) as client:
            run = start(client)
            try:
                assert all(event.wait(4) for event in admitted.values())
                for name, sink in sinks.items():
                    assert sink.replay(ObservationKey(sink.stream, 1)).received.capture.payload == sources[name][2][0]
                # The daily stop cannot claim or shut down a managed run.
                legacy_stop = client.post(_ROOT + "/stop-and-archive")
                assert legacy_stop.status_code == 409, legacy_stop.text
                stopped = client.post(_ROOT + f"/execution-runs/{run}/stop", json=body)
                assert stopped.status_code == 200, stopped.text
                assert stopped.json()["state"] == "STOP_REQUESTED"
            finally:
                release_inflight.set()
            status = terminal(client, run)
            assert status["state"] == "CANCELLED"
            progress = status["progress"]
            assert (progress["received"], progress["persisted"], progress["parsed"], progress["projected"]) == (4, 4, 0, 0)
            assert "raw_transfer_state" not in progress
            for source in progress["source_counts"]:
                assert source["last_issue"] == "CANCELLED" and source["raw_segment_state"] == "SEALED_PARTIAL"
                assert source["received"] == source["persisted"] == 2
            assert len(calls) == 4
            pin = original.pin_terminal(V2, SITE, MODE, run)
    finally:
        assert original.close()

    def snapshot():
        return {
            name: [(path.name, sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
                   for path in sorted(sink.stream_root.iterdir()) if path.is_file()]
            for name, sink in sinks.items()
        }

    before = snapshot()
    with TestClient(app(ground_v2_terminal_reader=reader(pin))) as readonly:
        assert get(readonly, run).json() == status
        assert readonly.get(_ROOT + "/archives").json()["items"] == []
    for name, sink in sinks.items():
        assert sink.verify_seal().confirmed_count == 2
        assert tuple(sink.replay(ObservationKey(sink.stream, i)).received.capture.payload for i in (1, 2)) == sources[name][2]

    old_sinks = dict(sinks)
    reopened = GroundRunRegistry(ledger, active_data_root=active)
    try:
        wiring = GroundV2Wiring(SITE, V2, CollectionEngine(), runs=reopened, capture_plan=capture_plan)
        with TestClient(app(ground_v2_wiring=wiring)) as new:
            phase = "same-generation"
            rejected = terminal(new, start(new))
            assert rejected["state"] == "FAILED" and len(calls) == 4
            assert {source["last_issue"] for source in rejected["progress"]["source_counts"]} == {"CAPTURE_GENERATION_UNAVAILABLE"}
            assert snapshot() == before
            for offset, (name, sink) in enumerate(sinks.items()):
                sinks[name] = FileReceiptSink(base, replace(sink.stream, generation_id=uid(70 + offset)))
            phase = "new-generation"
            fresh = terminal(new, start(new))
            assert fresh["state"] == "COMPLETED" and len(calls) == 6
            assert {source["raw_segment_state"] for source in fresh["progress"]["source_counts"]} == {"SEALED"}
            assert get(new, run).json() == status
    finally:
        assert reopened.close()
    sinks.update(old_sinks)
    assert snapshot() == before


@pytest.mark.skipif(os.name != "posix", reason="requires the POSIX isolated V2 Raw and run ledger")
def test_managed_dual_stop_during_lifespan_exit_retains_only_confirmed_raw(managed_setup, monkeypatch):
    from netconsole.services.ground_unattended.application_service import GroundUnattendedError

    build_app, reader, snapshot, active, ledger = managed_setup
    payloads = {
        "quick_ping": (b'{"resp":{"host":"127.0.0.1","seq":1,"rtt":0}}\r\n',
                       b'{"resp":{"host":"127.0.0.1","seq":2,"rtt":0.25}}\r\n'),
        "syslog": (_FIRST, _SECOND),
    }
    sources = (
        ("quick_ping", TargetRole.PRIMARY, CaptureFormat.PROCESS_OUTPUT_BYTES),
        ("syslog", TargetRole.UNKNOWN, CaptureFormat.SYSLOG_APPLICATION_BYTES),
    )
    pending = {name: Event() for name, _, _ in sources}
    release = {name: Event() for name, _, _ in sources}
    sinks, lanes, acquisitions = {}, [], []
    for index, (name, role, fmt) in enumerate(sources):
        stream = StreamKey(V2, uid(110 + index), uid(120 + index), uid(130 + index))
        sink = sinks[name] = FileReceiptSink(active.parent / "v2-capture", stream)

        def read(selector, _remaining, _token, *, lane=name, observation_kind=fmt, target_role=role):
            acquisitions.append((lane, selector))
            assert selector in {"first", "last"}
            return Capture(payloads[lane][selector == "last"], observation_kind, target_role)

        def confirm(item, *, lane=name, store=sink):
            if item.key.sequence == 2:
                pending[lane].set()
                assert release[lane].wait(4), "fixture did not release owned confirmation"
                if lane == "syslog":
                    raise OSError("synthetic sink rejected the second Syslog receipt before write")
            return store.commit(item)

        lanes.append(CaptureLane(name, stream, ("first", "last", "must-not-acquire"), read, confirm, fmt, role, segment=sink))

    plan = MultiSourceCapturePlan(V2, tuple(lanes))
    owner = GroundRunRegistry(ledger, active_data_root=active)
    closing = Event()
    close = owner.close

    def observe_actual_close(*args, **kwargs):
        closing.set()
        return close(*args, **kwargs)

    monkeypatch.setattr(owner, "close", observe_actual_close)
    app = build_app(ground_v2_wiring=GroundV2Wiring(SITE, V2, CollectionEngine(), runs=owner, capture_plan=lambda: plan))
    scope = {"expected_site_id": SITE, "mode": MODE.value}
    requested = Event()
    run_ids = []

    def run_lifespan():
        with TestClient(app) as client:
            started = client.post(_ROOT + "/start", json=scope)
            assert started.status_code == 202, started.text
            run_ids.append(started.json()["run_id"])
            assert all(event.wait(3) for event in pending.values())
            assert client.get(_ROOT + "/archives").json()["items"] == []
            stopped = client.post(_ROOT + f"/execution-runs/{run_ids[0]}/stop", json=scope)
            assert stopped.status_code == 200 and stopped.json()["state"] == "STOP_REQUESTED"
            still_pending = get(client, run_ids[0])
            assert still_pending.status_code == 200 and still_pending.json()["state"] == "STOP_REQUESTED"
            with pytest.raises(GroundUnattendedError) as rejected:
                owner.pin_terminal(V2, SITE, MODE, run_ids[0])
            assert rejected.value.code == "GROUND_V2_RUN_NOT_TERMINAL"
            requested.set()

    try:
        with ThreadPoolExecutor(max_workers=1) as worker:
            exited = worker.submit(run_lifespan)
            try:
                assert requested.wait(12)
                assert closing.wait(3)
                run_id, = run_ids
                assert not exited.done()
                release["quick_ping"].set()
                wait_until_sealed = monotonic() + 2
                while True:
                    try:
                        confirm_count = sinks["quick_ping"].verify_seal().confirmed_count
                    except FileNotFoundError:
                        assert monotonic() < wait_until_sealed, "healthy lane never confirmed its seal"
                        sleep(0.01)
                    else:
                        assert confirm_count == 2
                        break
                document = json.loads((ledger / "runs.json").read_bytes())
                assert [(row["run_id"], row["state"]) for row in document["runs"]] == [(run_id, "STOP_REQUESTED")]
                with pytest.raises(GroundUnattendedError) as rejected_pin:
                    owner.pin_terminal(V2, SITE, MODE, run_id)
                assert rejected_pin.value.code == "GROUND_V2_RUN_REGISTRY_UNAVAILABLE"
                assert not exited.done()
            finally:
                for event in release.values():
                    event.set()
            exited.result(timeout=8)
        assert not getattr(app.state, "shutdown_failed", False)
        assert sorted(acquisitions) == [(name, selector) for name, _, _ in sources for selector in ("first", "last")]
    finally:
        assert owner.close()

    writer = GroundRunRegistry(ledger, active_data_root=active)
    try:
        pin = writer.pin_terminal(V2, SITE, MODE, run_id)
    finally:
        assert writer.close()
    original = snapshot()
    with TestClient(build_app(ground_v2_terminal_reader=reader(pin))) as cold:
        response = get(cold, run_id)
        assert response.status_code == 200, response.text
        status = response.json()
        assert status["state"] == "FAILED"
        progress = status["progress"]
        assert (progress["received"], progress["persisted"], progress["failed"], progress["projected"]) == (4, 3, 1, 0)
        assert progress["last_issue"] == "DURABILITY_UNCONFIRMED"
        assert "raw_transfer_state" not in progress and "raw_segment_state" not in progress
        assert [(row["name"], row["received"], row["persisted"], row["last_issue"], row["raw_segment_state"])
                for row in progress["source_counts"]] == [
            ("quick_ping", 2, 2, "CANCELLED", "SEALED_PARTIAL"),
            ("syslog", 2, 1, "DURABILITY_UNCONFIRMED", "NOT_SEALED"),
        ]
        assert cold.get(_ROOT + "/archives").json()["items"] == []
    assert snapshot() == original
    assert not list(active.rglob("*.zip"))
    for name, sink in sinks.items():
        assert sink.replay(ObservationKey(sink.stream, 1)).received.capture.payload == payloads[name][0]
    assert sinks["quick_ping"].replay(ObservationKey(sinks["quick_ping"].stream, 2)).received.capture.payload == payloads["quick_ping"][1]
    with pytest.raises(FileNotFoundError):
        sinks["syslog"].replay(ObservationKey(sinks["syslog"].stream, 2))
    with pytest.raises(FileNotFoundError):
        sinks["syslog"].verify_seal()


@pytest.mark.parametrize("ac_failed_to_drain", [False, True])
def test_cold_recovery_between_run_end_and_normal_stop_receipt_keeps_drain_result(
    legacy, monkeypatch, ac_failed_to_drain,
):
    paths, _, repo, supervisor, client = legacy
    run_id = _start(client, supervisor)["run_id"]
    _inject(supervisor.syslog_receiver, _FIRST)
    _wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 1)
    operation = client.post(_ROOT + "/stop", json={"expected_site_id": _SITE, "expected_run_id": run_id})
    assert operation.status_code == 202, operation.text
    operation_id = operation.json()["operation_id"]
    update = repo.update_operation

    class LostTerminalPublication(RuntimeError):
        pass

    def stop_terminal_write(target, **changes):
        if target == operation_id and changes.get("operation_state") in {"COMPLETED", "FAILED"}:
            raise LostTerminalPublication("synthetic process exit before stop receipt")
        return update(target, **changes)

    with monkeypatch.context() as fault:
        fault.setattr(repo, "update_operation", stop_terminal_write)
        if ac_failed_to_drain:
            fault.setattr(supervisor, "ac_resident_service", SimpleNamespace(
                request_stop_run=lambda **_scope: SimpleNamespace(success=False, pollers=[]),
                list_statuses=lambda **_scope: [],
            ))
        with pytest.raises(LostTerminalPublication):
            supervisor._tick()

    durable_run = repo.get_run(run_id)
    durable_operation = repo.get_operation(operation_id)
    assert durable_run["state"] == "COMPLETED"
    assert durable_operation["operation_stage"] == "FINALIZING"
    failures = durable_operation["result_summary"]["stop_failures"]
    assert bool(failures) is ac_failed_to_drain
    assert bool(durable_run["error_code"]) is ac_failed_to_drain
    before = _active_raw(repo, run_id)

    restarted, cold_repo, cold = _legacy_app(paths, monkeypatch)
    try:
        cold._recover_on_start()
        with TestClient(restarted) as cold_client:
            lookup = cold_client.get(_ROOT + "/operations/" + operation_id)
        assert lookup.status_code == 200, lookup.text
        recovered = lookup.json()
        assert recovered["operation_state"] == ("FAILED" if ac_failed_to_drain else "COMPLETED")
        assert recovered["failure_code"] == (durable_run["error_code"] if ac_failed_to_drain else "")
        assert recovered["result_summary"]["stop_failures"] == failures
        assert _active_raw(cold_repo, run_id) == before
        assert cold_repo.get_run(run_id) == durable_run
    finally:
        _close(cold, restarted)


@pytest.mark.parametrize("cleanup_pending", [False, True], ids=["cleaned", "retained"])
def test_ready_archive_cold_receipt_retains_active_cleanup_state(legacy, monkeypatch, cleanup_pending):
    paths, _, repo, supervisor, client = legacy
    run_id = _start(client, supervisor)["run_id"]
    _inject(supervisor.syslog_receiver, _FIRST)
    _wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 1)
    accepted = client.post(
        _ROOT + "/stop-and-archive", json={"expected_site_id": _SITE, "expected_run_id": run_id}
    )
    assert accepted.status_code == 202, accepted.text
    operation_id = accepted.json()["operation_id"]
    update = repo.update_operation

    class LostTerminalPublication(RuntimeError):
        pass

    def interrupt_terminal_write(target, **changes):
        if target == operation_id and changes.get("operation_state") in {"COMPLETED", "FAILED"}:
            raise LostTerminalPublication("synthetic process exit before archive receipt")
        return update(target, **changes)

    def deny_active_cleanup(*_args):
        raise OSError("synthetic active directory busy")

    with monkeypatch.context() as fault:
        fault.setattr(repo, "update_operation", interrupt_terminal_write)
        if cleanup_pending:
            fault.setattr(supervisor.archive_service, "_safe_remove_active_dir", deny_active_cleanup)
        with pytest.raises(LostTerminalPublication):
            supervisor._tick()

    run = repo.get_run(run_id)
    archive = repo.get_archive_by_run(run_id)
    assert run["state"] == "COMPLETED"
    assert repo.get_operation(operation_id)["operation_stage"] == "ARCHIVE_READY"
    assert archive["archive_status"] == "READY"
    assert bool(archive["active_cleanup_pending"]) is cleanup_pending
    artifact = paths.ground_unattended_root(_SITE) / archive["relative_path"]
    archived = artifact.read_bytes()
    assert sha256(archived).hexdigest() == archive["sha256"]
    live_dir = paths.ground_unattended_active_dir(_SITE, run["run_date"])
    assert live_dir.is_dir() is cleanup_pending

    restarted, cold_repo, cold = _legacy_app(paths, monkeypatch)
    try:
        cold._recover_on_start()
        with TestClient(restarted) as cold_client:
            lookup = cold_client.get(_ROOT + "/operations/" + operation_id)
        assert lookup.status_code == 200, lookup.text
        receipt = lookup.json()
        assert receipt["operation_state"] == "COMPLETED"
        assert receipt["archive_outcome"] == {"kind": "READY"}
        assert receipt["result_summary"]["active_cleanup_pending"] is cleanup_pending
        assert receipt["result_summary"]["archive_sha256"] == archive["sha256"]
        assert cold_repo.get_archive_by_run(run_id) == archive
        assert artifact.read_bytes() == archived
        assert live_dir.is_dir() is cleanup_pending
    finally:
        _close(cold, restarted)


@pytest.mark.parametrize("same_operation_scope", [True, False], ids=["verified", "wrong-scope"])
@pytest.mark.parametrize(
    "syslog_failure",
    ["raw-gap", "ingress-pending", "stop-timeout"],
)
def test_cold_recovery_keeps_stop_and_archive_raw_gap_reason_without_promoting_partial_raw(
    legacy, monkeypatch, same_operation_scope, syslog_failure,
):
    paths, _, repo, supervisor, client = legacy
    run_id = _start(client, supervisor)["run_id"]
    _inject(supervisor.syslog_receiver, _FIRST)
    _wait(lambda: supervisor.syslog_receiver.health_snapshot()["written"] == 1)
    original_write = runtime.RawStreamWriter.write
    update = repo.update_operation
    actual_stop = supervisor.syslog_receiver.stop
    expected_failure = {
        "raw-gap": "SYSLOG_RAW_INCOMPLETE",
        "ingress-pending": "SYSLOG_INGRESS_RECOVERY_REQUIRED",
        "stop-timeout": "SYSLOG_STOP_TIMEOUT",
    }[syslog_failure]

    class LostTerminalPublication(RuntimeError):
        pass

    def reject_second(writer, record, timestamp):
        if _payload(record) == _SECOND:
            raise OSError("synthetic Syslog Raw write denied before second record")
        return original_write(writer, record, timestamp)

    def stop_with_pending_ingress(**options):
        # Inject only at the receiver's stop receipt, after the real stop. This
        # tests persisted status recovery, not recovery of queued spool bytes.
        return {**actual_stop(**options), "success": False, "data_complete": False,
                "alive_thread_names": [], "ingress_spool_bytes": 8,
                "ingress_spool_state": "RECOVERY_REQUIRED"}

    def stop_with_live_thread(**options):
        return {**actual_stop(**options), "success": False, "data_complete": True,
                "alive_thread_names": ["syslog-writer"], "ingress_spool_bytes": 0,
                "ingress_spool_state": "EMPTY"}

    with monkeypatch.context() as hook:
        if syslog_failure == "ingress-pending":
            hook.setattr(supervisor.syslog_receiver, "stop", stop_with_pending_ingress)
        elif syslog_failure == "stop-timeout":
            hook.setattr(supervisor.syslog_receiver, "stop", stop_with_live_thread)
        else:
            hook.setattr(runtime.RawStreamWriter, "write", reject_second)
            _inject(supervisor.syslog_receiver, _SECOND)
            _wait(lambda: supervisor.syslog_receiver.health_snapshot()["raw_write_failed_count"] == 1)
        accepted = client.post(_ROOT + "/stop-and-archive", json={"expected_site_id": _SITE, "expected_run_id": run_id})
        assert accepted.status_code == 202, accepted.text
        operation_id = accepted.json()["operation_id"]

        def interrupt_terminal_write(target, **changes):
            if target == operation_id and changes.get("operation_state") == "FAILED":
                raise LostTerminalPublication("synthetic interruption before terminal receipt")
            return update(target, **changes)

        hook.setattr(repo, "update_operation", interrupt_terminal_write)
        with pytest.raises(LostTerminalPublication):
            supervisor._tick()

    run = repo.get_run(run_id)
    assert run["state"] == "COMPLETED" and run["error_code"] == expected_failure
    operation = repo.get_operation(operation_id)
    assert operation["operation_stage"] == "FINALIZING"
    if not same_operation_scope:
        # Corrupt only the disposable evidence scope after the real stop path.
        repo.update_operation(operation_id, result_summary={**operation["result_summary"], "run_id": "unrelated-run"})
    before = _active_raw(repo, run_id)
    assert {payload for _, records, _, _ in before.values() for payload in records} == {_FIRST}

    restarted, cold_repo, cold = _legacy_app(paths, monkeypatch)
    try:
        cold._recover_on_start()
        with TestClient(restarted) as cold_client:
            result = cold_client.get(_ROOT + "/operations/" + operation_id)
            assert result.status_code == 200, result.text
            receipt = result.json()
            assert receipt["operation_state"] == "FAILED"
            if same_operation_scope:
                assert receipt["failure_code"] == expected_failure
                assert receipt["failure_reason"] == run["error_message"]
                if syslog_failure == "stop-timeout":
                    assert "archive_outcome" not in receipt
                else:
                    assert receipt["archive_outcome"] == {"kind": "RAW_INCOMPLETE"}
            else:
                assert receipt["failure_code"] == "GROUND_OPERATION_RECOVERY_INCOMPLETE"
                assert receipt["failure_reason"] != run["error_message"]
            assert receipt["result_summary"]["ping"] == {"success": True, "state": "RESIDENT"}
            if syslog_failure == "ingress-pending":
                assert receipt["result_summary"]["syslog"]["ingress_spool_state"] == "RECOVERY_REQUIRED"
            assert cold_client.get(_ROOT + "/archives").json()["items"] == []
        assert cold_repo.get_run(run_id) == run and _active_raw(cold_repo, run_id) == before
        assert not list(paths.ground_unattended_archives_dir(_SITE).glob("*.zip"))
    finally:
        _close(cold, restarted)
