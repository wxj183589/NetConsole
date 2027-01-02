import asyncio
import gzip
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
from types import SimpleNamespace
from urllib.parse import urlencode
from zipfile import ZipFile

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect, Request

from netconsole.application.rail_transit import v2_local_mesh_log as mesh
from netconsole.backend import v2_local_mesh_log as backend_mesh
from netconsole.backend import v2_local_mesh_log_history as durable_mesh
from netconsole.backend import v2_persistent_catalog
from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_local_mesh_log import (
    LOCAL_MESH_INSPECT_PATH,
    install_local_mesh_log_inspection,
)
from netconsole.core.mr_collect.parser.online_mr_parser import parse_mesh_link_text
from netconsole.models.mesh_log_models import PAIRED_METRICS
from netconsole.parsers.mesh_log_parser import MeshLogParser, inspect_mesh_log_bytes
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401

_SCOPE = {"site_id": "41", "requested_launch_id": "a" * 32, "format": "text"}
_HEADERS = {"X-NetConsole-Session": "synthetic", "Content-Type": "application/octet-stream"}
_CLOCK = b"[1] 2025/12/03 10:12:33.579 (3)\r\n"
_ACTIVE = ("[1] Active 30f5-277a-5a2f 2025/12/03 10:12:30 0d 00h 00m 03s 1 "
           + " ".join(["36/43"] * len(PAIRED_METRICS)) + "\r\n").encode()
_STANDBY = _ACTIVE.replace(b"Active", b"Standy").replace(b"30f5-277a-5a2f", b"30f5-277a-5a30")


def test_product_local_mesh_analysis_does_not_load_legacy_sqlite_service():
    src = Path(__file__).resolve().parents[1] / "src"
    check = """
import sys

sys.path.insert(0, sys.argv[1])
sys.modules["netconsole.services.mesh_log_analysis_service"] = None
from netconsole.backend.v2_local_mesh_log import install_local_mesh_log_inspection
"""
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-c", check, str(src)],
        capture_output=True, text=True, timeout=20,
    )
    assert child.returncode == 0, child.stdout + child.stderr


@pytest.fixture
def site():
    return SimpleNamespace(site_id=41, active=lambda: True)


@pytest.fixture
def app(site):
    app = FastAPI()
    app.add_middleware(DesktopSessionMiddleware, token="synthetic")
    install_local_mesh_log_inspection(app, site, "a" * 32)
    yield app
    app.state.request_local_mesh_shutdown()


def _post(app, body, *, headers=None, **params):
    with TestClient(app) as client:
        return client.post(LOCAL_MESH_INSPECT_PATH, params={**_SCOPE, **params},
                           headers=_HEADERS if headers is None else headers, content=body)


@pytest.mark.parametrize("compressed", (False, True))
def test_inspection_preserves_raw_clocks_and_observations_with_two_digest_layers(app, compressed):
    text = b"\xef\xbb\xbf" + _CLOCK + _ACTIVE + _STANDBY + "设备附注\r\n".encode("gb18030")
    raw = gzip.compress(text, mtime=1) if compressed else text
    check = inspect_mesh_log_bytes(raw, "test.log.gz" if compressed else "test.log")
    response = _post(app, raw, format="gzip" if compressed else "text", expected_sha256=check.raw_sha256)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["scope"] == "LOCAL_FILE_PREVIEW_ONLY"
    assert result["verification"] == "MATCHED_EXPECTED_RAW_SHA256"
    assert result["raw_sha256"] == check.raw_sha256 and result["content_sha256"] == check.content_sha256
    assert "设备附注" in result["preview"]
    assert result["preview_first_log_time"] == result["preview_last_log_time"] == "2025-12-03T10:12:33.579000"
    assert [row["reported_link_state"] for row in result["observations"]] == ["Active", "Standy"]
    assert [row["line"] for row in result["observations"]] == [2, 3]
    assert result["observations"][0]["local_rssi"] == 36
    assert not {"events", "tasks", "history", "facts"} & result.keys()


def test_full_local_analysis_returns_source_bound_json_report_without_database_state(app):
    raw = _CLOCK + _ACTIVE + _CLOCK.replace(b"33.579 (3)", b"34.579 (4)") + _ACTIVE.replace(
        b"30f5-277a-5a2f", b"30f5-277a-5a30",
    )
    with TestClient(app) as client:
        response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
            **_SCOPE, "source_name": "mr.log", "expected_sha256": sha256(raw).hexdigest(),
        }, headers=_HEADERS, content=raw)
        assert response.status_code == 200
        result = response.json()
        assert result["record_count"] == 2 and result["event_count"] == 1
        assert result["report_format"] == "json"
        assert result["source"]["raw_sha256"] == sha256(raw).hexdigest()
        report = client.get(LOCAL_MESH_INSPECT_PATH + "/reports/" + result["report_id"], params={
            "site_id": "41", "requested_launch_id": "a" * 32,
        }, headers={"X-NetConsole-Session": "synthetic"})
        assert report.status_code == 200
        assert report.headers["content-type"] == "application/json"
        assert len(report.content) == result["report_size"]
        assert sha256(report.content).hexdigest() == result["report_sha256"]
        body = report.json()
        assert body["scope"] == "LOCAL_FILE_READ_ONLY"
        assert len(body["records"]) == 2 and body["events"][0]["event_type"] == "ACTIVE_SWITCH"
        assert body["source"]["name"] == "mr.log"
        assert client.get(LOCAL_MESH_INSPECT_PATH + "/reports/" + result["report_id"], params={
            "site_id": "42", "requested_launch_id": "a" * 32,
        }, headers={"X-NetConsole-Session": "synthetic"}).status_code == 409
        report_id = result["report_id"]
    app.state.clear_local_mesh_reports()
    with TestClient(app) as client:
        assert client.get(LOCAL_MESH_INSPECT_PATH + "/reports/" + report_id, params={
            "site_id": "41", "requested_launch_id": "a" * 32,
        }, headers={"X-NetConsole-Session": "synthetic"}).status_code == 404


@pytest.fixture(params=[False, pytest.param(True, marks=pytest.mark.skipif(os.name != "nt", reason="native NTFS Raw"))])
def native_raw(request):
    return request.param


@pytest.fixture
def open_formal_mesh_client(ordinary, monkeypatch, native_raw):  # noqa: F811
    from netconsole.backend import v2_product_local_source
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    from netconsole.repositories.v2_integer_foundation import _FORMAL_QUICK_PING_SCHEMA

    site, runtime = ordinary.site, ordinary.runtime
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute(_FORMAL_QUICK_PING_SCHEMA["tasks"][1])

    @contextmanager
    def live_scope(*args, **kwargs):
        view = _ReadOnlySite(site.directory, site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    def write_and_flush(path, chunks):
        with path.open("r+b") as stream:
            for chunk in chunks:
                assert len(chunk) <= 64 * 1024
                stream.write(chunk)

    def snapshot_chunks(api, path, length):
        with path.open("rb") as stream:
            remaining = length
            while remaining:
                chunk = stream.read(min(remaining, 64 * 1024))
                assert chunk
                yield chunk
                remaining -= len(chunk)
            assert not stream.read(1)

    monkeypatch.setattr(v2_persistent_catalog, "open_pinned_live_static_catalog_scope", live_scope)
    monkeypatch.setattr(durable_mesh, "_protected_profile", v2_product_local_source._protected_profile)
    if native_raw:
        from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
        from netconsole.storage.v2_windows_capture_probe import _Win32
        from test_v2_integer_trackside_switch_application import _set_owner_private_acl

        _set_owner_private_acl(site.directory / "raw")
        original_hold = ProductRuntimeAdmission.hold_site

        @contextmanager
        def hold_with_native_raw(owner, **kwargs):
            with original_hold(owner, **kwargs) as (current, _, held), ExitStack() as fixture_pins:
                api = _Win32()
                _, identity = api.open_checked(site.root, fixture_pins, directory=True)
                yield current, SimpleNamespace(api=api, acl=_PrivateCaptureAcl(),
                    volume_id=f"{int(identity.volume):016x}", file_id=bytes(identity.file_id).hex()), held

        monkeypatch.setattr(ProductRuntimeAdmission, "hold_site", hold_with_native_raw)
    else:
        monkeypatch.setattr(durable_mesh, "_write_and_flush_new_file", write_and_flush)
        with runtime.hold_site() as (_, root, __):
            monkeypatch.setattr(type(root.api), "snapshot_chunks", snapshot_chunks)

    @contextmanager
    def open_client(owner):
        with v2_persistent_catalog.open_v2_persistent_catalog(
            owner.enrollment, session_token="b" * 32, launch_id=owner.launch_id,
            live_static_enrollment=owner.live_static_enrollment, runtime_admission=owner,
        ) as product_app, TestClient(product_app, raise_server_exceptions=False) as client:
            scope = dict(site_id=str(site.site_id), requested_launch_id=owner.launch_id)
            yield client, scope

    return open_client


@pytest.mark.parametrize("failure", [OSError, TimeoutError])
def test_formal_local_mesh_retry_uses_only_the_original_sealed_raw(ordinary, monkeypatch, open_formal_mesh_client, failure):  # noqa: F811
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    site, runtime = ordinary.site, ordinary.runtime
    headers = _HEADERS | {"X-NetConsole-Session": "b" * 32}
    raw = gzip.compress(_CLOCK + _ACTIVE + _STANDBY + b"\n" * (130 * 1024), compresslevel=0, mtime=1)
    digest = sha256(raw).hexdigest()
    history_url = LOCAL_MESH_INSPECT_PATH + "/history"

    def fail_once(*args, **kwargs):
        raise failure("interrupted after Raw seal")

    with open_formal_mesh_client(runtime) as (client, scope):
        with monkeypatch.context() as stopping:
            stopping.setattr(mesh.LocalMeshLogInspection, "analyze_report", fail_once)
            response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=scope | {
                "format": "gzip", "source_name": "mr.log.gz", "expected_sha256": digest,
            }, headers=headers, content=raw)
        assert response.status_code == (503 if failure is OSError else 408), response.text
        item, = client.get(history_url, params=scope, headers=headers).json()["items"]
        assert item["state"] == "RAW_ONLY"
        assert item["failure_code"] == ("REPORT_FAILED" if failure is OSError else "INTERRUPTED")
        parse_error = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=scope | {
            "format": "gzip", "source_name": "bad.gz",
        }, headers=headers, content=b"not gzip")
        assert parse_error.status_code == 422
        invalid, _ = client.get(history_url, params=scope, headers=headers).json()["items"]
        assert invalid["failure_code"] == "PARSE_FAILED"

    cold = ProductRuntimeAdmission(runtime._selection, runtime._receipt, "d" * 32)
    binding = {key: item[key] for key in ("raw_sha256", "origin_launch_id", "session_id")}
    raw_file = site.directory / "raw" / "local_mesh_log" / f"session-{item['session_id']}" / "input.raw"
    raw_id = raw_file.stat().st_ino
    original = mesh.LocalMeshLogInspection.analyze_report
    calls = []

    def count_reports(*args, **kwargs):
        calls.append(kwargs["evidence"]["task_id"])
        return original(*args, **kwargs)

    monkeypatch.setattr(mesh.LocalMeshLogInspection, "analyze_report", count_reports)
    with open_formal_mesh_client(cold) as (client, scope):
        retry_url = f"{history_url}/{item['task_id']}/retry"
        params = scope | binding
        assert client.post(retry_url, params=params | {"requested_launch_id": runtime.launch_id}, headers=headers).status_code == 409
        assert client.post(retry_url, params=params | {"session_id": invalid["session_id"]}, headers=headers).status_code == 404
        assert client.post(retry_url, params=params | {"raw_sha256": "0" * 64}, headers=headers).status_code == 404
        assert client.post(retry_url, params=params | {"origin_launch_id": cold.launch_id}, headers=headers).status_code == 404
        invalid_binding = {key: invalid[key] for key in binding}
        assert client.post(f"{history_url}/{invalid['task_id']}/retry", params=scope | invalid_binding,
                           headers=headers).status_code == 404

        raw_file.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        assert client.post(retry_url, params=params, headers=headers).status_code == 503
        assert calls == []
        assert client.get(history_url, params=scope, headers=headers).json()["items"] == [invalid, item]
        raw_file.write_bytes(raw)

        response = client.post(retry_url, params=params, headers=headers)
        assert response.status_code == 200, response.text
        assert client.post(retry_url, params=params, headers=headers).json() == response.json()
        assert calls == [item["task_id"]]
        finished = response.json()
        assert (finished["task_id"], finished["session_id"], finished["origin_launch_id"]) == (
            item["task_id"], item["session_id"], item["origin_launch_id"],
        )
        assert finished["source"]["raw_sha256"] == digest
        assert client.get(f"{history_url}/{item['task_id']}/raw", params=params, headers=headers).content == raw
    assert raw_file.stat().st_ino == raw_id
    assert len(list(raw_file.parent.glob("*.json"))) == 1
    third = ProductRuntimeAdmission(runtime._selection, runtime._receipt, "e" * 32)
    with open_formal_mesh_client(third) as (client, scope):
        replayed = client.get(f"{history_url}/{item['task_id']}", params=scope, headers=headers)
        assert replayed.status_code == 200 and replayed.json() == finished | {"launch_id": third.launch_id}
        assert len(client.get(history_url, params=scope, headers=headers).json()["items"]) == 2
        assert calls == [item["task_id"]]
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT t.state,s.session_id FROM tasks t JOIN sessions s USING(task_id) ORDER BY t.task_id").fetchall() == [
            ("COMPLETED", int(item["session_id"])), ("FAILED", int(invalid["session_id"])),
        ]


@pytest.mark.parametrize("exact_stop", [False, True], ids=["shutdown", "task-stop"])
def test_formal_local_mesh_retry_drains_original_task(ordinary, monkeypatch, open_formal_mesh_client, exact_stop):  # noqa: F811
    runtime = ordinary.runtime
    original_analyze = mesh.LocalMeshLogInspection.analyze_report
    headers = _HEADERS | {"X-NetConsole-Session": "b" * 32}
    raw = _CLOCK + _ACTIVE
    history_url = LOCAL_MESH_INSPECT_PATH + "/history"
    entered = Event()
    release = Event()

    def fail_after_sealing(*args, **kwargs):
        raise OSError("initial report failed")

    def hold_retry(*args, check_active, **kwargs):
        entered.set()
        assert release.wait(10)
        check_active()
        raise OSError("retry was not interrupted")

    with open_formal_mesh_client(runtime) as (client, scope):
        with monkeypatch.context() as stopping:
            stopping.setattr(mesh.LocalMeshLogInspection, "analyze_report", fail_after_sealing)
            response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=scope | {
                "format": "text", "source_name": "mr.log",
            }, headers=headers, content=raw)
        assert response.status_code == 503
        item, = client.get(history_url, params=scope, headers=headers).json()["items"]
        retry_url = f"{history_url}/{item['task_id']}/retry"
        params = scope | {key: item[key] for key in ("session_id", "origin_launch_id", "raw_sha256")}
        monkeypatch.setattr(mesh.LocalMeshLogInspection, "analyze_report", hold_retry)
        with ThreadPoolExecutor(max_workers=1) as executor:
            request = executor.submit(client.post, retry_url, params=params, headers=headers)
            try:
                assert entered.wait(10)
                assert client.post(retry_url, params=params, headers=headers).status_code == 409
                if exact_stop:
                    # Separate HTTP request, as made by a second task panel.
                    running, = client.get(history_url, params=scope, headers=headers).json()["items"]
                    assert (running["task_id"], running["state"]) == (item["task_id"], "RAW_READY")
                    stop_url = f"{history_url}/{item['task_id']}/stop"
                    stop_params = params | {"attempt_id": running["stop_attempt_id"]}
                    for wrong in ({"session_id": str(int(item["session_id"]) + 1)}, {"raw_sha256": "0" * 64},
                                  {"requested_launch_id": "1" * 32}, {"attempt_id": "0" * 32}):
                        assert client.post(stop_url, params=stop_params | wrong, headers=headers).status_code == 409
                    assert client.post(stop_url, params=stop_params, headers={"Content-Type": "application/octet-stream"}).status_code == 401
                    stopped = client.post(stop_url, params=stop_params, headers=headers)
                    assert stopped.json()["status"] == "STOP_REQUESTED"
                    pending, = client.get(history_url, params=scope, headers=headers).json()["items"]
                    assert pending["state"] == "RAW_READY" and "stop_attempt_id" not in pending
                    assert client.post(retry_url, params=params, headers=headers).status_code == 409
                else:
                    client.app.state.request_local_mesh_shutdown()
                    assert not client.app.state.local_mesh_shutdown_drained()
                    assert client.post(retry_url, params=params, headers=headers).status_code == 503
            finally:
                release.set()
            finished = request.result(timeout=10)
        if not exact_stop:
            assert client.app.state.local_mesh_shutdown_drained()
        else:
            assert client.post(stop_url, params=stop_params, headers=headers).status_code == 409
            retained, = client.get(history_url, params=scope, headers=headers).json()["items"]
            assert (retained["task_id"], retained["state"], retained["failure_code"]) == (
                item["task_id"], "RAW_ONLY", "INTERRUPTED",
            )
            assert client.get(f"{history_url}/{item['task_id']}/raw", params=params, headers=headers).content == raw
    if exact_stop:
        assert stopped.status_code == 202, stopped.text
    assert finished.status_code == (408 if exact_stop else 503)
    with closing(ordinary.site._open("tasks")) as tasks, closing(ordinary.site._open("history")) as history:
        assert tasks.execute("SELECT t.task_id,s.session_id,t.state FROM tasks t JOIN sessions s USING(task_id)").fetchall() == [
            (int(item["task_id"]), int(item["session_id"]), "FAILED"),
        ]
        assert history.execute("SELECT state,failure_code,report_id FROM local_mesh_analyses").fetchall() == [
            ("RAW_ONLY", "INTERRUPTED", None),
        ]
    if exact_stop:
        entered.clear()
        release.clear()

        transition = durable_mesh.LocalMeshLogHistory._transition

        def hold_commit(site, row, state, **updates):
            if state == "COMPLETED":
                entered.set()
                assert release.wait(10)
            return transition(site, row, state, **updates)

        with open_formal_mesh_client(runtime) as (client, _):
            monkeypatch.setattr(mesh.LocalMeshLogInspection, "analyze_report", original_analyze)
            monkeypatch.setattr(durable_mesh.LocalMeshLogHistory, "_transition", staticmethod(hold_commit))
            with ThreadPoolExecutor(max_workers=1) as executor:
                request = executor.submit(client.post, retry_url, params=params, headers=headers)
                try:
                    assert entered.wait(10)
                    current, = client.get(history_url, params=scope, headers=headers).json()["items"]
                    assert current["stop_attempt_id"] != stop_params["attempt_id"]
                    assert client.post(stop_url, params=stop_params, headers=headers).status_code == 409
                    assert client.post(stop_url, params=stop_params | {
                        "attempt_id": current["stop_attempt_id"],
                    }, headers=headers).status_code == 202
                finally:
                    release.set()
                assert request.result(timeout=10).status_code == 200
            completed, = client.get(history_url, params=scope, headers=headers).json()["items"]
            assert (completed["task_id"], completed["session_id"], completed["state"]) == (
                item["task_id"], item["session_id"], "COMPLETED",
            )


@pytest.mark.parametrize("corrupt_verification", [False, True])
def test_formal_local_mesh_retry_after_shutdown_during_raw_verification(
    ordinary, monkeypatch, open_formal_mesh_client, corrupt_verification,  # noqa: F811
):
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    site, runtime = ordinary.site, ordinary.runtime
    headers = _HEADERS | {"X-NetConsole-Session": "b" * 32}
    raw = gzip.compress(_CLOCK + _ACTIVE + _STANDBY + b"\n" * (130 * 1024), compresslevel=0, mtime=1)
    digest = sha256(raw).hexdigest()
    upload = {"format": "gzip", "source_name": "mr.log.gz", "expected_sha256": digest}
    history = LOCAL_MESH_INSPECT_PATH + "/history"
    analyze = LOCAL_MESH_INSPECT_PATH + "/analyze"
    reads, chunks, analyses = [], [], []
    original_analyze = durable_mesh.LocalMeshLogHistory._analyze

    def count_analysis(self, site, root, row, directory, source, check_active):
        analyses.append(row["task_id"])
        return original_analyze(self, site, root, row, directory, source, check_active)

    monkeypatch.setattr(durable_mesh.LocalMeshLogHistory, "_analyze", count_analysis)

    with open_formal_mesh_client(runtime) as (client, scope):
        with runtime.hold_site() as (_, root, __):
            api_type = type(root.api)
        snapshot_chunks = api_type.snapshot_chunks

        def stop_during_read(api, handle, size):
            reads.append(size)
            for index, chunk in enumerate(snapshot_chunks(api, handle, size)):
                if index == 0:
                    client.app.state.request_local_mesh_shutdown()
                    assert not client.app.state.local_mesh_shutdown_drained()
                    if corrupt_verification:
                        chunk = bytes((chunk[0] ^ 1,)) + chunk[1:]
                chunks.append(len(chunk))
                yield chunk

        with monkeypatch.context() as stopping:
            stopping.setattr(api_type, "snapshot_chunks", stop_during_read)
            response = client.post(analyze, params=scope | upload, headers=headers, content=raw)
        assert response.status_code == (422 if corrupt_verification else 503), response.text
        assert client.app.state.local_mesh_shutdown_drained()
        assert reads == [len(raw)] and sum(chunks) == len(raw)
        assert len(chunks) > 1 and max(chunks) <= 64 * 1024
        assert analyses == []
        expected = ("UNCONFIRMED", "RAW_UNCONFIRMED") if corrupt_verification else ("RAW_ONLY", "INTERRUPTED")
        with closing(site._open("history")) as db:
            (task_id, session_id, raw_id, state, failure, report_id, size, checksum), = db.execute(
                "SELECT task_id,session_id,raw_file_id,state,failure_code,report_id,raw_size,raw_sha256 "
                "FROM local_mesh_analyses",
            )
        assert (state, failure, report_id, size, checksum) == (*expected, None, len(raw), digest)
        with closing(site._open("tasks")) as db:
            task_state = "DRAIN_UNCONFIRMED" if corrupt_verification else "FAILED"
            assert db.execute("SELECT t.task_id,s.session_id,t.state FROM tasks t JOIN sessions s USING(task_id)").fetchall() == [
                (task_id, session_id, task_state),
            ]
        raw_file = site.directory / "raw" / "local_mesh_log" / f"session-{session_id}" / "input.raw"
        assert list(raw_file.parent.iterdir()) == [raw_file]
        assert raw_file.read_bytes() == raw
        initial_ino = raw_file.stat().st_ino

    cold = ProductRuntimeAdmission(runtime._selection, runtime._receipt, "d" * 32)
    detail = f"{history}/{task_id}"
    with open_formal_mesh_client(cold) as (client, scope):
        item, = client.get(history, params=scope, headers=headers).json()["items"]
        assert (item["task_id"], item["session_id"], item["state"], item["failure_code"], item["report_id"]) == (
            str(task_id), str(session_id), *expected, None,
        )
        assert analyses == []
        identity = {key: item[key] for key in ("session_id", "origin_launch_id", "raw_sha256")}
        params = scope | identity
        if corrupt_verification:
            assert client.get(detail + "/raw", params=params, headers=headers).status_code == 404
            assert client.post(detail + "/retry", params=params, headers=headers).status_code == 404
            assert client.post(analyze, params=scope | upload, headers=headers, content=raw).status_code == 422
            assert analyses == []
            return
        assert client.get(detail + "/raw", params=params, headers=headers).content == raw
        assert client.post(analyze, params=scope | upload, headers=headers, content=raw[:-1]).status_code == 422
        assert client.get(history, params=scope, headers=headers).json()["items"] == [item]
        raw_file.write_bytes(raw[:-1] + bytes((raw[-1] ^ 1,)))
        damaged = client.post(detail + "/retry", params=params, headers=headers)
        assert damaged.status_code == 503
        assert client.get(history, params=scope, headers=headers).json()["items"] == [item]
        assert analyses == []
        raw_file.write_bytes(raw)

        response = client.post(detail + "/retry", params=params, headers=headers)
        assert response.status_code == 200, response.text
        result = response.json()
        assert (result["task_id"], result["session_id"], result["origin_launch_id"]) == (
            item["task_id"], item["session_id"], item["origin_launch_id"],
        )
        assert client.post(analyze, params=scope | upload, headers=headers, content=raw).json() == result
        assert client.post(detail + "/retry", params=params, headers=headers).json() == result
        assert analyses == [task_id]
    assert raw_file.stat().st_ino == initial_ino
    assert len(list(raw_file.parent.glob("*.json"))) == 1
    with closing(site._open("history")) as db:
        assert db.execute("SELECT task_id,session_id,raw_file_id FROM local_mesh_analyses").fetchall() == [
            (task_id, session_id, raw_id),
        ]

    third = ProductRuntimeAdmission(runtime._selection, runtime._receipt, "e" * 32)
    with open_formal_mesh_client(third) as (client, scope):
        replay = client.get(detail, params=scope, headers=headers)
        assert replay.status_code == 200 and replay.json() == result | {"launch_id": third.launch_id}
        report = client.get(LOCAL_MESH_INSPECT_PATH + f"/reports/{result['report_id']}", params=scope, headers=headers)
        assert report.status_code == 200 and sha256(report.content).hexdigest() == result["report_sha256"]
        finished, = client.get(history, params=scope, headers=headers).json()["items"]
        assert (finished["task_id"], finished["state"]) == (item["task_id"], "COMPLETED")
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT t.state,s.session_id FROM tasks t JOIN sessions s USING(task_id)").fetchall() == [
            ("COMPLETED", int(item["session_id"])),
        ]


@pytest.mark.parametrize("interruption", ["STAGING_RAW", "RAW_READY", "PARTIAL_RAW", "NO_RAW"])
def test_formal_local_mesh_history_raw_and_report_survive_backend_reopen(ordinary, monkeypatch, native_raw, interruption, open_formal_mesh_client):  # noqa: F811
    from netconsole.backend.v2_product_abrupt_writer_recovery import verify_interrupted_tasks
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission

    site, runtime = ordinary.site, ordinary.runtime
    open_client = open_formal_mesh_client
    headers = _HEADERS | {"X-NetConsole-Session": "b" * 32}
    text = _CLOCK + _ACTIVE + _STANDBY + b"\n" * (130 * 1024)
    raw = gzip.compress(text, compresslevel=0, mtime=1)
    history = LOCAL_MESH_INSPECT_PATH + "/history"
    invalid = b"incomplete gzip fixture"
    interrupted = gzip.compress(text + b"\r\n", mtime=1)
    raw_root = site.directory / "raw" / "local_mesh_log"

    with open_client(runtime) as (client, scope):
        assert client.get(history, params=scope, headers=headers).json()["items"] == []
        # The managed product must never mount the compatibility writers.
        old_mesh = "/api/rail-transit/mesh-analysis"
        for path in (
            "/api/online-mr/mesh-analysis/import",
            old_mesh + "/bundles/import",
            old_mesh + "/local-scans/1/import",
            old_mesh + "/sessions/1/rebuild",
            old_mesh + "/sessions/1/maintenance",
        ):
            assert client.post(path, headers=headers).status_code == 404, path
        assert client.get(old_mesh + "/profiles", headers=headers).status_code == 404
        query = scope | dict(format="gzip", source_name="mr.log.gz", expected_sha256=sha256(raw).hexdigest())
        response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=query, headers=headers, content=raw)
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved["record_count"] == 2
        assert saved["source"]["content_sha256"] == sha256(text).hexdigest()
        assert client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=query | {"source_name": "other.gz"},
                           headers=headers, content=raw).json() == saved
        bad_query = query | {"expected_sha256": sha256(invalid).hexdigest()}
        assert client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=bad_query, headers=headers,
                           content=invalid).status_code == 422
        assert client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=query, headers=headers,
                           content=b"incorrect digest").status_code == 422
        first = client.get(history, params=scope | {"limit": 1}, headers=headers).json()
        assert len(first["items"]) == 1 and first["items"][0]["state"] == "RAW_ONLY"
        failed = first["items"][0]
        failed_session = failed["session_id"]
        assert client.get(history, params=scope | {"before_task": first["next_before_task"]},
                          headers=headers).json()["items"][0]["task_id"] == saved["task_id"]
        transition = durable_mesh.LocalMeshLogHistory._transition

        def interrupted_before_raw_ready(site, row, state, **updates):
            if state == "RAW_READY":
                if interruption == "RAW_READY":
                    transition(site, row, state, **updates)
                elif interruption == "PARTIAL_RAW":
                    (raw_root / f"session-{row['session_id']}" / "input.raw").write_bytes(interrupted[:8])
                raise RuntimeError("simulated loss before recording the sealed Raw result")
            return transition(site, row, state, **updates)

        def interrupted_before_raw_created(*args, **kwargs):
            raise RuntimeError("simulated loss before creating the Raw evidence")

        with monkeypatch.context() as stopping:
            if interruption == "NO_RAW":
                stopping.setattr(durable_mesh.LocalMeshLogHistory, "_capture_raw", interrupted_before_raw_created)
            else:
                stopping.setattr(durable_mesh.LocalMeshLogHistory, "_transition", staticmethod(interrupted_before_raw_ready))
            response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=query | {
                "expected_sha256": sha256(interrupted).hexdigest(),
            }, headers=headers, content=interrupted)
            assert response.status_code == 503
        interrupted_task = client.get(history, params=scope, headers=headers).json()["items"][0]
        assert interrupted_task["state"] == ("RAW_READY" if interruption == "RAW_READY" else "STAGING_RAW")

    assert (raw_root / f"session-{failed_session}" / "input.raw").read_bytes() == invalid
    raw_path = raw_root / f"session-{saved['session_id']}" / "input.raw"
    assert raw_path.read_bytes() == raw
    report_id = saved["report_id"]
    report_route = LOCAL_MESH_INSPECT_PATH + f"/reports/{report_id}"
    report_path = raw_path.with_name(report_id + ".json")
    with closing(site._open("tasks")) as db:
        assert db.execute("SELECT t.state,s.source_id,s.generation_id FROM tasks t JOIN sessions s USING(task_id) "
                          "WHERE t.task_id=? AND s.session_id=?", (saved["task_id"], saved["session_id"])).fetchone() == (
            "COMPLETED", None, None,
        )
    cold = ProductRuntimeAdmission(runtime._selection, runtime._receipt, "d" * 32)
    with open_client(cold) as (client, scope):
        last = client.get(history, params=scope, headers=headers).json()["items"][0]
        assert last["task_id"] == interrupted_task["task_id"] and last["state"] == "UNCONFIRMED"
        retry = scope | dict(format="gzip", source_name="another-name.log.gz",
                             expected_sha256=sha256(interrupted).hexdigest())
        blocked = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=retry, headers=headers, content=interrupted)
        assert blocked.status_code == (422 if interruption == "NO_RAW" else 503), blocked.text
        replay_path = history + f"/{saved['task_id']}"
        raw_route = replay_path + "/raw"
        raw_scope = scope | {"session_id": saved["session_id"], "origin_launch_id": saved["origin_launch_id"],
                             "raw_sha256": saved["source"]["raw_sha256"]}
        downloaded = client.get(raw_route, params=raw_scope, headers=headers)
        assert downloaded.status_code == 200 and downloaded.content == raw
        assert downloaded.headers["content-type"] == "application/gzip"
        assert downloaded.headers["cache-control"] == "no-store"
        assert downloaded.headers["content-length"] == str(len(raw))
        assert downloaded.headers["x-content-sha256"] == sha256(raw).hexdigest()
        for changes, expected in (({"site_id": "999"}, 409), ({"requested_launch_id": runtime.launch_id}, 409),
                                  ({"session_id": failed_session}, 404), ({"origin_launch_id": "1" * 32}, 404),
                                  ({"raw_sha256": "1" * 64}, 404), ({"session_id": "01"}, 400), ({"extra": "1"}, 400)):
            assert client.get(raw_route, params=raw_scope | changes, headers=headers).status_code == expected
        assert client.get(raw_route, params=raw_scope).status_code == 401
        failed_scope = scope | {key: failed[key] for key in ("session_id", "origin_launch_id", "raw_sha256")}
        failed_raw = client.get(history + f"/{failed['task_id']}/raw", params=failed_scope, headers=headers)
        assert failed_raw.status_code == 200 and failed_raw.content == invalid
        interrupted_scope = scope | {key: last[key] for key in ("session_id", "origin_launch_id", "raw_sha256")}
        assert client.get(history + f"/{last['task_id']}/raw", params=interrupted_scope, headers=headers).status_code == 404
        assert client.get(replay_path, params=scope, headers=headers).json() == saved | {
            "site_id": scope["site_id"], "launch_id": cold.launch_id,
        }
        assert client.get(replay_path, params=scope | {"requested_launch_id": runtime.launch_id},
                          headers=headers).status_code == 409
        assert client.get(report_route, params=scope).status_code == 401
        report = client.get(report_route, params=scope, headers=headers)
        assert report.status_code == 200 and sha256(report.content).hexdigest() == saved["report_sha256"]
        assert report.json()["records"][0]["source_line_number"] == 2
        assert report.json()["evidence"] == {"task_id": saved["task_id"], "session_id": saved["session_id"],
            "site_id": scope["site_id"], "origin_launch_id": runtime.launch_id, "input_format": "gzip"}
        original_report = report_path.read_bytes()
        report_path.write_bytes(original_report[:-1] + b" ")
        assert client.get(report_route, params=scope, headers=headers).status_code == 503
        assert client.get(raw_route, params=raw_scope, headers=headers).content == raw
        report_path.write_bytes(original_report)
        raw_path.write_bytes(raw[:-1] + bytes((raw[-1] ^ 1,)))
        assert client.get(replay_path, params=scope, headers=headers).status_code == 503
        assert client.get(raw_route, params=raw_scope, headers=headers).status_code == 503

    interrupted_raw = raw_root / f"session-{interrupted_task['session_id']}" / "input.raw"
    # Exercise pre-retry databases through startup, settlement and the first new upload.
    if not native_raw:
        with closing(site._open("history", writable=True)) as db, db:
            db.execute("ALTER TABLE local_mesh_analyses RENAME TO fixture_current_analyses")
            db.execute(durable_mesh._PRE_RETRY_DDL)
            columns = ",".join(row[1] for row in db.execute("PRAGMA table_info(local_mesh_analyses)"))
            db.execute(f"INSERT INTO local_mesh_analyses SELECT {columns} FROM fixture_current_analyses")
            db.execute("DROP TABLE fixture_current_analyses")
    with runtime.hold_site(exclusive=True) as (current, root, _):
        @contextmanager
        def pinned_root(path):
            assert path == site.root
            yield root

        monkeypatch.setattr(durable_mesh, "pin_persistent_windows_root", pinned_root)
        exact_receipt = SimpleNamespace(root=site.root, root_volume_id=root.volume_id, root_file_id=root.file_id)
        verify_interrupted_tasks(current, prior_launch_id=runtime.launch_id, receipt=exact_receipt)
        with pytest.raises(PermissionError, match="pending writer evidence"):
            verify_interrupted_tasks(current, prior_launch_id="f" * 32, receipt=exact_receipt)
        if interruption == "RAW_READY":
            interrupted_raw.write_bytes(interrupted[:-1] + bytes((interrupted[-1] ^ 1,)))
            with pytest.raises(ValueError, match="digest differs"):
                verify_interrupted_tasks(current, prior_launch_id=runtime.launch_id, receipt=exact_receipt)
            interrupted_raw.write_bytes(interrupted)
            with closing(site._open("tasks", writable=True)) as db, db:
                unknown_task = db.execute("INSERT INTO tasks(state) VALUES ('RUNNING')").lastrowid
            with pytest.raises(PermissionError, match="Task states or owner bindings"):
                verify_interrupted_tasks(current, prior_launch_id=runtime.launch_id, receipt=exact_receipt)
            with closing(site._open("tasks", writable=True)) as db, db:
                db.execute("UPDATE tasks SET state='CANCELLED' WHERE task_id=?", (unknown_task,))

    recovered = ProductRuntimeAdmission(runtime._selection, runtime._receipt, "e" * 32,
                                        recovered_writer_launch_id=runtime.launch_id)
    complete = interruption in {"STAGING_RAW", "RAW_READY"}
    with open_client(recovered) as (client, scope):
        settled = client.get(history, params=scope, headers=headers).json()["items"][0]
        deadline = time.monotonic() + 10
        while settled["state"] == "RAW_READY" and time.monotonic() < deadline:
            time.sleep(0.02)
            settled = client.get(history, params=scope, headers=headers).json()["items"][0]
        assert (settled["task_id"], settled["state"], settled["failure_code"]) == (
            interrupted_task["task_id"], "COMPLETED" if complete else "CANCELLED", None if complete else "INTERRUPTED",
        )
        assert settled["session_id"] == interrupted_task["session_id"]
        assert settled["origin_launch_id"] == runtime.launch_id
        assert settled["input_format"] == "gzip"
        raw_query = scope | {key: settled[key] for key in ("session_id", "origin_launch_id", "raw_sha256")}
        response = client.get(history + f"/{settled['task_id']}/raw", params=raw_query, headers=headers)
        assert response.status_code == (200 if complete else 404)
        if complete:
            assert response.content == interrupted
            auto_report = client.get(history + f"/{settled['task_id']}", params=scope, headers=headers).json()
            assert auto_report["report_id"] == settled["report_id"] and auto_report["record_count"] == 2
        items = client.get(history, params=scope, headers=headers).json()["items"]
        assert len(items) == 3 and items[1] == failed and items[2]["report_id"] == report_id
    if not complete:
        if interruption == "PARTIAL_RAW":
            assert interrupted_raw.read_bytes() == interrupted[:8]
        else:
            assert not interrupted_raw.exists()

    later = ProductRuntimeAdmission(runtime._selection, runtime._receipt, "f" * 32)
    with open_client(later) as (client, scope):
        def submit_same_file():
            return client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=retry | scope,
                               headers=headers, content=interrupted)

        if interruption == "PARTIAL_RAW":
            interrupted_raw.write_bytes(interrupted)
            assert submit_same_file().status_code == 422
            interrupted_raw.write_bytes(b"x" + interrupted[1:8])
            assert submit_same_file().status_code == 503
            interrupted_raw.write_bytes(interrupted[:8])
            if not native_raw:
                original_transaction = durable_mesh._tasks_history_transaction

                @contextmanager
                def fail_admission(current):
                    with original_transaction(current) as db:
                        yield db
                        raise RuntimeError("simulated failure after replacing the digest binding")

                with closing(site._open("tasks")) as db:
                    task_count = db.execute("SELECT count(*) FROM tasks").fetchone()
                    session_count = db.execute("SELECT count(*) FROM sessions").fetchone()
                with monkeypatch.context() as failed_commit:
                    failed_commit.setattr(durable_mesh, "_tasks_history_transaction", fail_admission)
                    assert submit_same_file().status_code == 503
                with closing(site._open("history")) as db:
                    assert db.execute("SELECT sql FROM sqlite_schema WHERE name='local_mesh_analyses'").fetchone() == (
                        durable_mesh._PRE_RETRY_DDL,
                    )
                with closing(site._open("tasks")) as db:
                    assert db.execute("SELECT count(*) FROM tasks").fetchone() == task_count
                    assert db.execute("SELECT count(*) FROM sessions").fetchone() == session_count

        if interruption == "NO_RAW" and not native_raw:
            capturing, release = Event(), Event()
            capture_raw = durable_mesh.LocalMeshLogHistory._capture_raw

            def hold_capture(*args, **kwargs):
                capturing.set()
                assert release.wait(10)
                return capture_raw(*args, **kwargs)

            with monkeypatch.context() as parallel, ThreadPoolExecutor(max_workers=1) as executor:
                parallel.setattr(durable_mesh.LocalMeshLogHistory, "_capture_raw", hold_capture)
                pending = executor.submit(submit_same_file)
                try:
                    assert capturing.wait(10)
                    assert submit_same_file().status_code == 409
                finally:
                    release.set()
                response = pending.result(timeout=10)
        else:
            response = submit_same_file()
        assert response.status_code == 200, response.text
        replacement = response.json()
        assert submit_same_file().json() == replacement
        if complete:
            assert replacement["task_id"] == interrupted_task["task_id"]
            assert replacement["session_id"] == interrupted_task["session_id"]
            assert replacement["origin_launch_id"] == runtime.launch_id
            assert replacement["source"]["name"] == "mr.log.gz"
            assert replacement["report_id"] == settled["report_id"]
        else:
            assert int(replacement["task_id"]) > int(interrupted_task["task_id"])
            assert int(replacement["session_id"]) > int(interrupted_task["session_id"])
            assert replacement["origin_launch_id"] == later.launch_id
            assert replacement["source"]["name"] == retry["source_name"]
            assert (raw_root / f"session-{replacement['session_id']}" / "input.raw").read_bytes() == interrupted
            first = client.get(history, params=scope | {"limit": 1}, headers=headers).json()
            assert first["items"][0]["task_id"] == replacement["task_id"]
            previous = client.get(history, params=scope | {"before_task": first["next_before_task"]},
                                  headers=headers).json()["items"][0]
            assert previous == settled
            direct = client.get(history + f"/{interrupted_task['task_id']}", params=scope, headers=headers)
            assert direct.json() == settled | {"site_id": scope["site_id"], "launch_id": later.launch_id}
            if interruption == "PARTIAL_RAW":
                assert interrupted_raw.read_bytes() == interrupted[:8]
            else:
                assert not interrupted_raw.exists()

    restarted = ProductRuntimeAdmission(runtime._selection, runtime._receipt, "1" * 32)
    with open_client(restarted) as (client, scope):
        readback = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params=retry | scope,
                               headers=headers, content=interrupted)
        assert readback.status_code == 200, readback.text
        assert readback.json() == replacement | {"launch_id": restarted.launch_id}


@pytest.mark.parametrize("encoding", ("utf-8-sig", "gb18030"))
def test_full_local_analysis_reads_bounded_chunks_and_preserves_source_lines(app, monkeypatch, encoding):
    raw = ("\u8bbe\u5907\uff1a\U00020000\u2028\r\n" + _CLOCK.decode() + _ACTIVE.decode()).encode(encoding)
    input_files = []

    class BoundedInput(BytesIO):
        def read(self, size=-1):
            assert size == 2
            return super().read(size)

    def make_input(**kwargs):
        input_files.append(BoundedInput())
        return input_files[-1]

    monkeypatch.setattr(backend_mesh, "SpooledTemporaryFile", make_input)
    monkeypatch.setattr(mesh, "_ANALYSIS_READ_BYTES", 2)
    with TestClient(app) as client:
        result = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
            **_SCOPE, "source_name": "mesh.log", "expected_sha256": sha256(raw).hexdigest(),
        }, headers=_HEADERS, content=raw)
        assert result.status_code == 200
        assert len(input_files) == 1 and input_files[0].closed
        report = client.get(LOCAL_MESH_INSPECT_PATH + "/reports/" + result.json()["report_id"], params={
            "site_id": "41", "requested_launch_id": "a" * 32,
        }, headers={"X-NetConsole-Session": "synthetic"}).json()
    assert report["source"]["raw_sha256"] == sha256(raw).hexdigest()
    assert report["source"]["content_sha256"] == sha256(raw.removeprefix(b"\xef\xbb\xbf")).hexdigest()
    assert [row["source_line_number"] for row in report["records"]] == [4]


@pytest.mark.parametrize("overlong_record", (False, True))
def test_full_local_analysis_bounds_lines_across_chunks(app, monkeypatch, overlong_record):
    monkeypatch.setattr(mesh, "_ANALYSIS_READ_BYTES", 11)
    monkeypatch.setattr(mesh, "_MAX_ANALYSIS_LINE_CHARS", 256)
    prefix = b" " * 270 + (b"[1]" if overlong_record else b"ignored") + b"\r\n"
    with TestClient(app) as client:
        response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
            **_SCOPE, "source_name": "mesh.log",
        }, headers=_HEADERS, content=prefix + _CLOCK + _ACTIVE)
        if overlong_record:
            assert response.status_code == 413
            assert response.json()["detail"] == "MESH analysis row exceeds the supported line limit"
        else:
            assert response.status_code == 200
            assert response.json()["record_count"] == 1


def test_full_local_analysis_archives_all_records_and_events_over_old_limit(app):
    count = 20_001
    start = datetime(2025, 12, 3, 10, 12, 33)
    boundary = 20_000
    switched = _ACTIVE.replace(b"30f5-277a-5a2f", b"30f5-277a-5a30")
    text = b"".join(
        f"[1] {start + timedelta(seconds=index):%Y/%m/%d %H:%M:%S}.579 (3)\r\n".encode()
        + (_ACTIVE if index < boundary else switched)
        for index in range(count)
    ) + b"[1] Active invalid row\r\n"
    raw = gzip.compress(text, mtime=1)
    raw_digest, content_digest = sha256(raw).hexdigest(), sha256(text).hexdigest()
    report_scope = {"site_id": "41", "requested_launch_id": "a" * 32}
    with TestClient(app) as client:
        response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
            **report_scope, "format": "gzip", "source_name": "mr.log.gz", "expected_sha256": raw_digest,
        }, headers=_HEADERS, content=raw)
        assert response.status_code == 200, response.text
        result = response.json()
        assert (result["report_format"], result["record_count"], result["event_count"], result["issue_count"]) == (
            "zip", count, 1, 1,
        )
        report_path = LOCAL_MESH_INSPECT_PATH + "/reports/" + result["report_id"]
        report = client.get(report_path, params=report_scope, headers=_HEADERS)
        assert report.status_code == 200
        assert report.headers["content-type"] == "application/zip"
        assert len(report.content) == int(report.headers["content-length"]) == result["report_size"]
        assert sha256(report.content).hexdigest() == report.headers["x-content-sha256"] == result["report_sha256"]
        with ZipFile(BytesIO(report.content)) as bundle:
            assert bundle.namelist() == ["mesh-analysis.json"]
            body = json.loads(bundle.read("mesh-analysis.json"))
        assert body["source"] == result["source"] == {
            "name": "mr.log.gz", "raw_size": len(raw), "expanded_size": len(text),
            "raw_sha256": raw_digest, "content_sha256": content_digest,
        }
        assert body["summary"] == result["summary"]
        assert [row["source_line_number"] for row in body["records"]] == list(range(2, 2 * count + 1, 2))
        assert body["events"][0]["event_type"] == "ACTIVE_SWITCH"
        assert body["events"][0]["source_line_number"] == 2 * count
        assert body["issues"][0]["line_number"] == 2 * count + 1
        assert client.get(report_path, params=report_scope, headers=_HEADERS).content == report.content


@pytest.mark.parametrize("size_limit", ("MESH_REPORT_MAX_BYTES", "_MAX_REPORT_JSON_BYTES"))
def test_full_local_analysis_rejects_report_size_during_bounded_encoding(app, monkeypatch, size_limit):
    monkeypatch.setattr(mesh, "_PLAIN_REPORT_BYTES", 128)
    monkeypatch.setattr(mesh, size_limit, 256)
    with TestClient(app) as client:
        response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
            **_SCOPE, "source_name": "mr.log",
        }, headers=_HEADERS, content=_CLOCK + _ACTIVE)
    assert response.status_code == 413


def test_full_local_analysis_bounds_record_and_issue_materialization(app, monkeypatch):
    monkeypatch.setattr(mesh, "_MAX_ANALYSIS_ENTRIES", 1)
    raw = _CLOCK + _ACTIVE + _CLOCK.replace(b"33.579 (3)", b"34.579 (4)") + _STANDBY
    with TestClient(app) as client:
        response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
            **_SCOPE, "source_name": "mr.log",
        }, headers=_HEADERS, content=raw)
    assert response.status_code == 413


def test_expired_report_payload_is_released_by_its_timer(app, monkeypatch):
    monkeypatch.setattr(backend_mesh, "_REPORT_TTL_SECONDS", 0.1)
    monkeypatch.setattr(mesh, "_REPORT_SPOOL_MEMORY_BYTES", 64)
    opened = []
    original = mesh.SpooledTemporaryFile

    def track_spool(**options):
        spool = original(**options)
        opened.append(spool)
        return spool

    monkeypatch.setattr(mesh, "SpooledTemporaryFile", track_spool)
    raw = _CLOCK + _ACTIVE
    with TestClient(app) as client:
        response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
            **_SCOPE, "source_name": "mr.log",
        }, headers=_HEADERS, content=raw)
    assert response.status_code == 200
    report_id = response.json()["report_id"]
    deadline = time.monotonic() + 1
    assert len(opened) == 1
    while not opened[0].closed and time.monotonic() < deadline:
        time.sleep(0.005)
    assert opened[0].closed
    with TestClient(app) as client:
        expired = client.get(LOCAL_MESH_INSPECT_PATH + "/reports/" + report_id, params={
            "site_id": "41", "requested_launch_id": "a" * 32,
        }, headers=_HEADERS)
        assert expired.status_code == 404


def test_ended_catalog_lease_releases_report_payload(app, site):
    raw = _CLOCK + _ACTIVE
    with TestClient(app) as client:
        response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
            **_SCOPE, "source_name": "mr.log",
        }, headers=_HEADERS, content=raw)
        report_id = response.json()["report_id"]
        site.active = lambda: False
        download = client.get(LOCAL_MESH_INSPECT_PATH + "/reports/" + report_id, params={
            "site_id": "41", "requested_launch_id": "a" * 32,
        }, headers={"X-NetConsole-Session": "synthetic"})
    assert download.status_code == 404


def test_replaced_report_closes_after_active_stream_and_disconnected_current_report_can_retry(app, monkeypatch):
    monkeypatch.setattr(mesh, "_REPORT_SPOOL_MEMORY_BYTES", 64)
    opened = []
    original = mesh.SpooledTemporaryFile

    def track_spool(**options):
        spool = original(**options)
        opened.append(spool)
        return spool

    monkeypatch.setattr(mesh, "SpooledTemporaryFile", track_spool)
    download_route = next(route for route in app.routes if route.path.endswith("/reports/{report_id}"))
    scope = {"site_id": "41", "requested_launch_id": "a" * 32}
    asgi_scope = {"type": "http", "asgi": {"spec_version": "2.4"},
                  "query_string": f"site_id=41&requested_launch_id={scope['requested_launch_id']}".encode(),
                  "state": {"desktop_session_authenticated": True}}

    async def collect(download, disconnect=False):
        chunks = []

        async def send(message):
            if message["type"] == "http.response.body":
                if disconnect:
                    raise OSError("client disconnected")
                chunks.append(message["body"])

        await download(asgi_scope, None, send)
        return b"".join(chunks)

    with TestClient(app) as client:
        def generate(name):
            response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
                **_SCOPE, "source_name": name,
            }, headers=_HEADERS, content=_CLOCK + _ACTIVE)
            assert response.status_code == 200
            return response.json()

        def read(report):
            return client.get(LOCAL_MESH_INSPECT_PATH + "/reports/" + report["report_id"],
                              params=scope, headers=_HEADERS)

        original_report = generate("original.log")
        stream = download_route.endpoint(Request(asgi_scope), original_report["report_id"], **scope)
        newer_report = generate("newer.log")
        assert not opened[0].closed
        assert read(original_report).status_code == 404
        assert read(newer_report).status_code == 409
        assert sha256(asyncio.run(collect(stream))).hexdigest() == original_report["report_sha256"]
        assert opened[0].closed

        second_stream = download_route.endpoint(Request(asgi_scope), newer_report["report_id"], **scope)
        with pytest.raises(ClientDisconnect):
            asyncio.run(collect(second_stream, disconnect=True))
        assert not opened[1].closed
        assert sha256(read(newer_report).content).hexdigest() == newer_report["report_sha256"]
        final_stream = download_route.endpoint(Request(asgi_scope), newer_report["report_id"], **scope)
        app.state.request_local_mesh_shutdown()
        assert not app.state.local_mesh_shutdown_drained() and not opened[1].closed
        assert read(newer_report).status_code == 404
        assert sha256(asyncio.run(collect(final_stream))).hexdigest() == newer_report["report_sha256"]
        assert opened[1].closed
        assert app.state.local_mesh_shutdown_drained()


def test_stream_accepts_split_bom_and_concatenated_gzip_members():
    text = b"\xef\xbb\xbf" + _CLOCK + _ACTIVE
    raw = gzip.compress(text[:1]) + b"\x00\x00" + gzip.compress(text[1:])
    scanner = mesh.LocalMeshLogInspection(compressed=True)
    for byte in raw:
        scanner.feed(bytes((byte,)))
    result = scanner.result(expected_sha256=None)
    assert result["raw_sha256"] == sha256(raw).hexdigest()
    assert result["content_sha256"] == sha256(text[3:]).hexdigest()
    assert len(result["observations"]) == 1


def test_preview_omits_partial_lines_but_hashes_all_bytes(app, monkeypatch):
    raw = _CLOCK + _ACTIVE + _STANDBY
    monkeypatch.setattr(mesh, "MESH_PREVIEW_BYTES", len(_CLOCK + _ACTIVE) + 3)
    response = _post(app, raw)
    result = response.json()
    assert result["verification"] == "COMPUTED_RAW_SHA256"
    assert result["preview_truncated"] is True
    assert result["preview"].encode() == (_CLOCK + _ACTIVE).replace(b"\r\n", b"\n")
    assert result["raw_sha256"] == sha256(raw).hexdigest()
    assert result["preview_observation_count"] == 0
    assert result["scan"]["complete_clock_blocks"] == 0
    assert result["next_preview_offset"] == 0


@pytest.mark.parametrize("compressed", (False, True))
def test_explicit_search_revisits_the_cut_snapshot_and_skips_to_a_valid_observation(app, compressed):
    prefix = b"x" * (mesh.MESH_PREVIEW_BYTES - len(_CLOCK + _STANDBY + _CLOCK) - 3) + b"\r\n"
    zero_active = _ACTIVE.replace(b"03s 1 ", b"03s 0 ")
    later_clock = _CLOCK.replace(b"33.579 (3)", b"34.579 (4)")
    last_clock = _CLOCK.replace(b"33.579 (3)", b"35.579 (5)")
    blank_region = b"non-observation line\r\n" * 9000
    # The first partial snapshot appears usable until the truncated Active LinkCnt=0 row is read.
    text = prefix + _CLOCK + _STANDBY + _CLOCK + zero_active + blank_region + later_clock + _ACTIVE + last_clock
    raw = gzip.compress(text, mtime=1) if compressed else text
    params = {"format": "gzip" if compressed else "text"}
    expected = sha256(raw).hexdigest()

    first = _post(app, raw, **params).json()
    assert first["preview_search"] == "INITIAL"
    assert first["preview_observation_count"] == 0
    assert "Standy" in first["preview"]
    assert first["next_preview_offset"] == len(prefix)

    cursor = first["next_preview_offset"]
    found = _post(app, raw, **params, search_from=cursor, expected_sha256=expected).json()
    assert found["preview_search"] == "FOUND"
    assert found["verification"] == "MATCHED_EXPECTED_RAW_SHA256"
    assert found["raw_sha256"] == first["raw_sha256"] == expected
    assert found["content_sha256"] == first["content_sha256"] == sha256(text).hexdigest()
    assert found["preview_bytes"] == len(later_clock + _ACTIVE)
    assert found["observations"][0]["line"] == 9007
    assert found["observations"][0]["sample_time"] == "2025-12-03T10:12:34.579000"
    assert found["scan"] == {"complete_clock_blocks": 1, "invalid_active_snapshots": 0,
                             "zero_count_rows": 0, "oversize_clock_blocks": 1}
    assert found["next_preview_offset"] == len(text) - len(last_clock)

    eof = _post(app, raw, **params, search_from=found["next_preview_offset"], expected_sha256=expected).json()
    assert eof["preview_search"] == "EOF_WITHOUT_OBSERVATIONS"
    assert eof["next_preview_offset"] is None and not eof["observations"]
    assert eof["scan"]["complete_clock_blocks"] == 1
    assert _post(app, raw, **params, search_from=cursor).status_code == 400
    assert _post(app, raw, **params, search_from=cursor, expected_sha256="0" * 64).status_code == 422


def test_search_handles_chunked_crlf_and_closes_a_snapshot_at_eof():
    text = b"\xef\xbb\xbfA\rB\r\nC\n" + _CLOCK + _ACTIVE.rstrip()
    scanner = mesh.LocalMeshLogInspection(compressed=False, search_from=0)
    for byte in text:
        scanner.feed(bytes((byte,)))
    result = scanner.result(expected_sha256=sha256(text).hexdigest())
    assert result["preview_search"] == "FOUND"
    assert result["next_preview_offset"] is None
    assert result["observations"][0]["line"] == 5


def test_initial_preview_does_not_cut_through_crlf(app, monkeypatch):
    raw = _CLOCK + _ACTIVE
    monkeypatch.setattr(mesh, "MESH_PREVIEW_BYTES", len(_CLOCK) - 1)
    result = _post(app, raw).json()
    assert result["preview_bytes"] == 0
    assert result["next_preview_offset"] == 0


def test_initial_preview_preserves_a_complete_block_before_the_cut(app, monkeypatch):
    later_clock = _CLOCK.replace(b"33.579 (3)", b"34.579 (4)")
    first_block = _CLOCK + _ACTIVE
    text = first_block + later_clock + _STANDBY
    monkeypatch.setattr(mesh, "MESH_PREVIEW_BYTES", len(first_block + later_clock) + 2)
    first = _post(app, text).json()
    assert [row["line"] for row in first["observations"]] == [2]
    assert first["next_preview_offset"] == len(first_block)
    found = _post(app, text, search_from=first["next_preview_offset"], expected_sha256=first["raw_sha256"]).json()
    assert [row["line"] for row in found["observations"]] == [4]
    assert found["next_preview_offset"] is None


@pytest.mark.parametrize("compressed", (False, True))
def test_preview_events_keep_original_source_lines_across_large_log_continuation(app, compressed):
    first_block = _CLOCK + _STANDBY
    skipped_clock = _CLOCK.replace(b"33.579 (3)", b"34.579 (4)")
    resumed_clock = _CLOCK.replace(b"33.579 (3)", b"35.579 (5)")
    text = first_block + skipped_clock + b"non-observation line\r\n" * 12000 + resumed_clock + _STANDBY
    raw = gzip.compress(text, mtime=1) if compressed else text
    params = {"format": "gzip" if compressed else "text"}

    first_response = _post(app, raw, **params)
    assert first_response.status_code == 200
    first = first_response.json()
    assert first["preview_search"] == "INITIAL"
    assert first["next_preview_offset"] == len(first_block)
    assert first["observations"][0]["line"] == first["preview_events"][0]["source_line_number"] == 2

    resumed_response = _post(app, raw, **params, search_from=first["next_preview_offset"],
                             expected_sha256=first["raw_sha256"])
    assert resumed_response.status_code == 200
    resumed = resumed_response.json()
    assert resumed["preview_search"] == "FOUND" and resumed["next_preview_offset"] is None
    assert resumed["raw_sha256"] == first["raw_sha256"] == sha256(raw).hexdigest()
    assert resumed["content_sha256"] == first["content_sha256"] == sha256(text).hexdigest()
    event, = resumed["preview_events"]
    observation, = resumed["observations"]
    assert event["event_type"] == "NO_ACTIVE"
    assert event["source_line_number"] == observation["line"] == 12005
    assert text.splitlines()[event["source_line_number"] - 1] == _STANDBY.rstrip()


def test_initial_preview_separates_invalid_active_snapshots_and_other_zero_slots(app):
    zero_active = _ACTIVE.replace(b"03s 1 ", b"03s 0 ")
    zero_standby = _STANDBY.replace(b"03s 1 ", b"03s 0 ")
    later_clock = _CLOCK.replace(b"33.579 (3)", b"34.579 (4)")
    text = _CLOCK + _STANDBY + _CLOCK + zero_active + later_clock + _ACTIVE + zero_standby

    result = _post(app, text).json()
    assert result["scan"] == {"complete_clock_blocks": 2, "invalid_active_snapshots": 1,
                              "zero_count_rows": 1, "oversize_clock_blocks": 0}
    assert result["preview_observation_count"] == 1
    assert [row["line"] for row in result["observations"]] == [6]
    assert zero_active.decode().strip() in result["preview"]
    assert result["preview_issue_count"] == 2


def test_search_reports_zero_evidence_even_when_skipping_or_hitting_eof(app):
    zero_active = _ACTIVE.replace(b"03s 1 ", b"03s 0 ")
    zero_standby = _STANDBY.replace(b"03s 1 ", b"03s 0 ")
    later_clock = _CLOCK.replace(b"33.579 (3)", b"34.579 (4)")
    last_clock = _CLOCK.replace(b"33.579 (3)", b"35.579 (5)")
    first = _CLOCK + zero_active
    second = later_clock + _ACTIVE
    text = first + second + last_clock + zero_standby
    digest = sha256(text).hexdigest()

    found = _post(app, text, expected_sha256=digest, search_from=0).json()
    assert found["preview_search"] == "FOUND"
    assert found["scan"] == {"complete_clock_blocks": 2, "invalid_active_snapshots": 1,
                             "zero_count_rows": 0, "oversize_clock_blocks": 0}
    assert found["next_preview_offset"] == len(first + second)
    assert found["preview_observation_count"] == 1
    assert [row["line"] for row in found["observations"]] == [4]

    eof = _post(app, text, expected_sha256=digest, search_from=found["next_preview_offset"]).json()
    assert eof["preview_search"] == "EOF_WITHOUT_OBSERVATIONS"
    assert eof["scan"] == {"complete_clock_blocks": 1, "invalid_active_snapshots": 0,
                           "zero_count_rows": 1, "oversize_clock_blocks": 0}
    assert eof["preview_observation_count"] == 0 and eof["observations"] == []


@pytest.mark.parametrize("invalid_clock", [b"[1] 2025-02-30 10:12:33.579 (4)\r\n", b"[1] 2025/12/03 25:12:33.579 (4)\r\n"])
def test_invalid_clock_disqualifies_only_its_observations(app, tmp_path, invalid_clock):
    next_clock = b"[1] 2025/12/03 10:12:34.579 (5)\r\n"
    text = _CLOCK + _ACTIVE + invalid_clock + _STANDBY + next_clock + _STANDBY
    original = datetime(2025, 12, 3, 10, 12, 33, 579000)
    recovered = datetime(2025, 12, 3, 10, 12, 34, 579000)
    expected = [(2, original, "3"), (6, recovered, "5")]

    response = _post(app, text)
    assert response.status_code == 200
    result = response.json()
    assert "Standy" in result["preview"]
    assert [(row["line"], row["sample_time"]) for row in result["observations"]] == [
        (2, original.isoformat()), (6, recovered.isoformat()),
    ]

    path = tmp_path / "broken-clock-meshlog.log"
    path.write_bytes(text)
    _, offline, issues = MeshLogParser().parse_file(path)
    assert [(row.source_line_number, row.sample_time, row.timestamp_tag) for row in offline] == expected
    assert (3, "时间格式异常") in {(issue.line_number, issue.issue_type) for issue in issues}
    assert (4, "缺少采样时间") in {(issue.line_number, issue.issue_type) for issue in issues}

    online, state, message = parse_mesh_link_text(text.decode(), datetime(2025, 12, 3))
    assert [(row.source_line_number, row.sample_time, row.timestamp_tag) for row in online] == expected
    assert state == "PARTIAL"
    assert "采样时间格式异常" in message


def test_readable_log_without_observations_is_separate_from_corrupt_input(app):
    result = _post(app, b"log note without a clock\n").json()
    assert result["preview_observation_count"] == 0 and result["observations"] == []
    assert result["preview_first_log_time"] is None
    assert result["scan"]["complete_clock_blocks"] == 0
    clock_only = _post(app, _CLOCK).json()
    assert clock_only["scan"]["complete_clock_blocks"] == 1 and not clock_only["observations"]
    assert _post(app, b"\x01\x00\x00").status_code == 422
    assert _post(app, b"").status_code == 422
    assert _post(app, b"invalid gzip", format="gzip").status_code == 422
    assert _post(app, gzip.compress(_CLOCK)[:-2], format="gzip").status_code == 422


def test_preview_reports_active_switch_only_inside_checked_samples(app):
    next_clock = _CLOCK.replace(b"33.579 (3)", b"34.579 (4)")
    next_active = _ACTIVE.replace(b"30f5-277a-5a2f", b"30f5-277a-5a30")

    response = _post(app, _CLOCK + _ACTIVE + next_clock + next_active)

    assert response.status_code == 200
    assert response.json()["preview_events"] == [{
        "event_type": "ACTIVE_SWITCH", "radio": 1,
        "previous_sample_time": "2025-12-03T10:12:33.579000",
        "current_sample_time": "2025-12-03T10:12:34.579000",
        "observed_window_ms": 1000, "from_peer_mac": "30:f5:27:7a:5a:2f",
        "to_peer_mac": "30:f5:27:7a:5a:30", "source_line_number": 4,
    }]


def test_auth_scope_digest_lease_and_expansion_limits(app, site, monkeypatch):
    assert _post(app, _CLOCK, headers={}).status_code == 401
    assert _post(app, _CLOCK, site_id="42").status_code == 409
    assert _post(app, _CLOCK, path="D:/unrelated.log").status_code == 400
    assert _post(app, _CLOCK, expected_sha256="0" * 64).status_code == 422
    assert _post(app, _CLOCK, headers={**_HEADERS, "Content-Encoding": "gzip"}).status_code == 415
    monkeypatch.setattr(mesh, "MAX_MESH_LOG_BYTES", 128)
    assert _post(app, gzip.compress(b"x" * 1024), format="gzip").status_code == 413
    site.active = lambda: False
    assert _post(app, _CLOCK).status_code == 503


@pytest.mark.parametrize("suffix", ("", "/analyze"))
def test_disconnected_upload_does_not_leave_an_active_inspection(app, suffix):
    path = LOCAL_MESH_INSPECT_PATH + suffix
    params = {**_SCOPE, "source_name": "mr.log"} if suffix else _SCOPE

    async def disconnect():
        events = iter((
            {"type": "http.request", "body": _CLOCK, "more_body": True},
            {"type": "http.disconnect"},
        ))
        sent = []

        async def receive():
            return next(events)

        async def send(message):
            sent.append(message)

        await app({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
            "scheme": "http", "path": path, "query_string": urlencode(params).encode(),
            "headers": [(name.lower().encode(), value.encode()) for name, value in _HEADERS.items()],
            "server": ("test", 80), "client": ("test", 9999),
        }, receive, send)
        return sent

    assert asyncio.run(disconnect())[0]["status"] == 408
    with TestClient(app) as client:
        assert client.post(path, params=params, headers=_HEADERS, content=_CLOCK + _ACTIVE).status_code == 200


@pytest.mark.parametrize("phase", ("feed", "result"))
def test_preview_timeout_keeps_slot_until_the_interrupted_worker_exits(app, monkeypatch, phase):
    monkeypatch.setattr(mesh, "MESH_PREVIEW_BYTES", 1024)
    raw = gzip.compress(
        _CLOCK + _ACTIVE + _CLOCK.replace(b"33.579 (3)", b"34.579 (4)")
        + b"unused output\r\n" * 12000 + _CLOCK.replace(b"33.579 (3)", b"35.579 (5)") + _STANDBY,
        mtime=1,
    )
    initial = _post(app, raw, format="gzip")
    assert initial.status_code == 200 and initial.json()["next_preview_offset"] is not None
    before = initial.json()
    scope = {**_SCOPE, "format": "gzip", "search_from": before["next_preview_offset"],
             "expected_sha256": before["raw_sha256"]}
    entered = Event()
    release = Event()
    original = getattr(mesh.LocalMeshLogInspection, phase)

    def wait_on_first_call(scanner, *args, **kwargs):
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
        return original(scanner, *args, **kwargs)

    monkeypatch.setattr(mesh.LocalMeshLogInspection, phase, wait_on_first_call)
    monkeypatch.setattr(backend_mesh, "_INSPECTION_TIMEOUT_SECONDS", 1)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def resume():
                return await client.post(LOCAL_MESH_INSPECT_PATH, params=scope, headers=_HEADERS, content=raw)

            interrupted = asyncio.create_task(resume())
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                assert (await asyncio.wait_for(interrupted, 2)).status_code == 408
                assert (await resume()).status_code == 409
                assert (await client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
                    **_SCOPE, "format": "gzip", "source_name": "mr.log.gz",
                }, headers=_HEADERS, content=raw)).status_code == 409
            finally:
                release.set()

            async with asyncio.timeout(2):
                while (retry := await resume()).status_code == 409:
                    await asyncio.sleep(0.01)
            assert retry.status_code == 200
            result = retry.json()
            assert (result["site_id"], result["launch_id"]) == (_SCOPE["site_id"], _SCOPE["requested_launch_id"])
            assert result["raw_sha256"] == before["raw_sha256"] == sha256(raw).hexdigest()
            assert result["content_sha256"] == before["content_sha256"]
            assert result["preview_search"] == "FOUND"
            assert result["next_preview_offset"] is None
            observation, = result["observations"]
            assert observation["line"] == 12005

            different = gzip.compress(_CLOCK + _ACTIVE, mtime=1)
            changed = await client.post(LOCAL_MESH_INSPECT_PATH, params=scope, headers=_HEADERS, content=different)
            assert changed.status_code == 422
            fresh = await client.post(LOCAL_MESH_INSPECT_PATH, params={**_SCOPE, "format": "gzip"},
                                      headers=_HEADERS, content=different)
            assert fresh.status_code == 200 and fresh.json()["raw_sha256"] == sha256(different).hexdigest()

    asyncio.run(run())


def test_analysis_disconnect_discards_staged_report_and_keeps_slot_until_worker_exits(app, monkeypatch):
    original = mesh.LocalMeshLogInspection.analyze_report
    staged = Event()
    release_worker = Event()
    staged_reports = []

    def stage_report(scanner, *, source_name, **kwargs):
        result, payload = original(scanner, source_name=source_name, **kwargs)
        if source_name == "disconnected.log":
            staged_reports.append((result["report_id"], payload))
            staged.set()
            assert release_worker.wait(5)
        return result, payload

    monkeypatch.setattr(mesh.LocalMeshLogInspection, "analyze_report", stage_report)

    async def run():
        path = LOCAL_MESH_INSPECT_PATH + "/analyze"
        raw = _CLOCK + _ACTIVE
        download_scope = {key: _SCOPE[key] for key in ("site_id", "requested_launch_id")}
        messages = asyncio.Queue()
        messages.put_nowait({"type": "http.request", "body": raw, "more_body": False})
        sent = []

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1", "method": "POST", "scheme": "http", "path": path,
            "query_string": urlencode({**_SCOPE, "source_name": "disconnected.log"}).encode(),
            "headers": [(name.lower().encode(), value.encode()) for name, value in _HEADERS.items()],
            "server": ("test", 80), "client": ("test", 9999),
        }
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def generate(name):
                return await client.post(path, params={**_SCOPE, "source_name": name}, headers=_HEADERS, content=raw)

            async def read(report_id):
                return await client.get(LOCAL_MESH_INSPECT_PATH + "/reports/" + report_id,
                                        params=download_scope, headers=_HEADERS)

            previous = await generate("previous.log")
            assert previous.status_code == 200
            task = asyncio.create_task(app(scope, messages.get, send))
            try:
                assert await asyncio.to_thread(staged.wait, 2)
                report_id, payload = staged_reports[0]
                messages.put_nowait({"type": "http.disconnect"})
                await asyncio.wait_for(task, 2)
                assert sent[0]["status"] == 408
                assert (await generate("busy.log")).status_code == 409
                assert not payload.closed
            finally:
                release_worker.set()

            async with asyncio.timeout(2):
                while not payload.closed:
                    await asyncio.sleep(0.01)

            assert (await read(report_id)).status_code == 404
            assert (await read(previous.json()["report_id"])).status_code == 200
            retry = await generate("retry.log")
            assert retry.status_code == 200
            assert (await read(retry.json()["report_id"])).status_code == 200

    asyncio.run(run())


def test_analysis_upload_timeout_waits_for_staging_write_before_closing_input(app, monkeypatch):
    started = Event()
    release_write = Event()

    class PausedInput(BytesIO):
        def write(self, data):
            started.set()
            assert release_write.wait(5)
            return super().write(data)

    content = PausedInput()
    spool = backend_mesh.SpooledTemporaryFile
    monkeypatch.setattr(backend_mesh, "SpooledTemporaryFile", lambda **kwargs: content)
    monkeypatch.setattr(backend_mesh, "_ANALYSIS_TIMEOUT_SECONDS", 1)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def analyze():
                return await client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
                    **_SCOPE, "source_name": "mesh.log",
                }, headers=_HEADERS, content=_CLOCK + _ACTIVE)

            task = asyncio.create_task(analyze())
            try:
                assert await asyncio.to_thread(started.wait, 2)
                assert (await task).status_code == 408
                assert (await analyze()).status_code == 409
                assert not content.closed
            finally:
                release_write.set()

            async with asyncio.timeout(2):
                while not content.closed:
                    await asyncio.sleep(0.01)
            monkeypatch.setattr(backend_mesh, "SpooledTemporaryFile", spool)
            assert (await analyze()).status_code == 200

    asyncio.run(run())


def test_analysis_staging_cleans_up_after_the_http_event_loop_has_exited(app, monkeypatch):
    release_write, closed = Event(), Event()

    class PausedInput(BytesIO):
        def write(self, data):
            assert release_write.wait(5)
            return super().write(data)

        def close(self):
            super().close()
            closed.set()

    content = PausedInput()
    monkeypatch.setattr(backend_mesh, "SpooledTemporaryFile", lambda **kwargs: content)
    monkeypatch.setattr(backend_mesh, "_ANALYSIS_TIMEOUT_SECONDS", 0.2)

    try:
        with TestClient(app) as client:
            response = client.post(LOCAL_MESH_INSPECT_PATH + "/analyze", params={
                **_SCOPE, "source_name": "mesh.log",
            }, headers=_HEADERS, content=_CLOCK + _ACTIVE)
            assert response.status_code == 408
            app.state.request_local_mesh_shutdown()

        assert not app.state.local_mesh_shutdown_drained()
        assert not content.closed
    finally:
        release_write.set()

    assert closed.wait(2)
    deadline = time.monotonic() + 2
    while not app.state.local_mesh_shutdown_drained() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert app.state.local_mesh_shutdown_drained()
