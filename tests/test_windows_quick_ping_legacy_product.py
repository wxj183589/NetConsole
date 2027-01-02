"""Opt-in Windows product HTTP comparison. Loopback only; not V2 Raw."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic, sleep
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.ping import fping_v5_runner as runner
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.tool_path_resolver import resolve_network_tool
from netconsole.models.api.rail_transit_base_data import VehicleMrDTO, VehicleMrPageDTO
from netconsole.services.ground_unattended.quick_ping import open_quick_ping_segment


_native_loopback = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("NETCONSOLE_TEST_WINDOWS_BUNDLED_FPING") != "1",
    reason="explicit native Windows loopback permission required",
)
_API = "/api/rail-transit/ground-unattended/quick-ping"
_LOOPBACK = "127.0.0.1"
_FPING_FILES = {
    "fping.exe": "1d9758eb14e99123f5217020cbc19d8ecfd18a5a8afcd727e9b310c6edd53c1e",
    "cygwin1.dll": "d5562774ec1475bd1dab84c5249b273e60cc53e6aa968981414a4d6a3f8e2bfd",
}


def _stage_tool(paths):
    source = Path(__file__).resolve().parents[1] / "resources/tools/windows-x64/fping"
    target = paths.app_root / "tools/windows-x64/fping"
    target.mkdir(parents=True)
    for name, digest in _FPING_FILES.items():
        assert hashlib.sha256((source / name).read_bytes()).hexdigest() == digest
        shutil.copyfile(source / name, target / name)
        assert hashlib.sha256((target / name).read_bytes()).hexdigest() == digest
    expected = (target / "fping.exe").resolve()
    choice = resolve_network_tool("fping", paths)
    assert choice.mode == choice.source == "builtin"
    assert not choice.fallback_used and not choice.configured_path
    assert choice.effective_path == expected
    return expected


def _get(client, path, **params):
    result = client.get(path, params=params)
    assert result.status_code == 200, result.text
    return result.json()


def _wait(read, ready, seconds):
    until = monotonic() + seconds
    while monotonic() < until:
        value = read()
        if ready(value):
            return value
        sleep(0.05)
    pytest.fail("native Quick Ping did not reach the required state")


@_native_loopback
def test_native_quick_ping_product_stops_and_cold_reads_loopback(tmp_path, monkeypatch):
    _exercise_product_lifetime(tmp_path, monkeypatch, application_close=False, synthetic_child=False)


@_native_loopback
def test_native_quick_ping_product_lifespan_closes_active_loopback(tmp_path, monkeypatch):
    _exercise_product_lifetime(tmp_path, monkeypatch, application_close=True, synthetic_child=False)


@pytest.mark.skipif(os.name != "posix", reason="cloud synthetic timed output producer")
def test_cloud_quick_ping_product_lifespan_closes_active_child(tmp_path, monkeypatch):
    _exercise_product_lifetime(tmp_path, monkeypatch, application_close=True, synthetic_child=True)


def _exercise_product_lifetime(tmp_path, monkeypatch, *, application_close, synthetic_child):
    data_root = tmp_path.resolve() / "data"
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(data_root))
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    for name in ("NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_COLLECTION_MODE", "NETCONSOLE_ACTIVE_SITE_ID",
                 "NETCONSOLE_V2_REPOSITORY_ROOT", "NETCONSOLE_V2_SITE_UUID",
                 "NETCONSOLE_V2_REPOSITORY_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    paths = PathResolver(tmp_path.resolve() / "app", data_root)
    assert paths.data_environment.mode.value == "test"
    if synthetic_child:
        from netconsole.services.ground_unattended import quick_ping

        executable = paths.app_root / "synthetic-fping"
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.touch()
        (executable.parent / "cygwin1.dll").touch()
        monkeypatch.setattr(quick_ping, "resolve_network_tool", lambda *_: SimpleNamespace(effective_path=executable))
    else:
        executable = _stage_tool(paths)
    children = []
    fallback_kills = []

    class ProcessBoundary:
        def __getattr__(self, name):
            return getattr(subprocess, name)

        @staticmethod
        def run(args, **kwargs):
            assert Path(args[0]).resolve() == executable and args[1:] in (["-v"], ["-h"])
            if synthetic_child:
                return subprocess.CompletedProcess(args, 0, stdout="synthetic JSON output -J", stderr="")
            return subprocess.run(args, **kwargs)

        @staticmethod
        def Popen(args, **kwargs):
            assert Path(args[0]).resolve() == executable
            assert args[1:] == ["-J", "-b", "64", "-i", "25", "-l", "-p", "200", "-t", "200", _LOOPBACK]
            assert kwargs.get("cwd") == executable.parent and not kwargs.get("shell", False)
            if synthetic_child:
                # Emit fixed test samples (no socket/ICMP) from a real owned child.
                args = [sys.executable, "-u", "-c", """
import json
import time
for index in range(100):
    print(json.dumps({"resp": {"host": "127.0.0.1", "seq": index, "size": 64, "rtt": 0.25}}), flush=True)
    time.sleep(0.2)
"""]
            child = subprocess.Popen(args, **kwargs)
            children.append(child)
            kill = child.kill

            def tracked_fallback_kill():
                fallback_kills.append(child.pid)
                kill()

            child.kill = tracked_fallback_kill
            return child

    monkeypatch.setattr(runner, "subprocess", ProcessBoundary())
    assert runner.check_fping_v5_available(fping_path=executable).available
    app = create_app(RuntimeMode.TEST, paths=paths)
    service = app.state.ground_unattended_application_service
    assert service.quick_ping.runner is runner.run_fping_v5_json
    assert service.quick_ping.v2_output is None
    site = service.current_site_id()
    mr = VehicleMrDTO(id="pc11-loopback", name="TEST only", train_id="pc11-train", train_no="001",
                      mr_position_code="CT", management_ip=_LOOPBACK, backup_management_ip="")
    service.base_query = SimpleNamespace(
        list_mrs=lambda site_id, *, page, page_size: VehicleMrPageDTO(items=[mr] if page == 1 else [], total=1),
    )
    # Exercise the actual readiness middleware/lifespan. Only background
    # services unrelated to the single synthetic Quick Ping run are suppressed.
    monkeypatch.setattr(service.supervisor.heartbeat, "start", lambda: None)
    monkeypatch.setattr(service.supervisor, "start", lambda: None)
    monkeypatch.setattr(app.state.site_ssh_relay_service, "auto_start_if_enabled", lambda _site: {})
    monkeypatch.setattr(app.state.file_management_service, "start", lambda: None)
    if app.state.device_task_application_service is not None:
        monkeypatch.setattr(app.state.device_task_application_service, "dispatch_schedules", lambda _site: None)

    async def no_traffic_background():
        return None

    monkeypatch.setattr(app.state.traffic_service, "start", no_traffic_background)
    params = {"expected_site_id": site, "target_ip": _LOOPBACK, "include_total": "true", "limit": 100}
    target = {"target_ip": _LOOPBACK, "mr_id": mr.id, "address_role": "PRIMARY"}
    payload = {"interval_ms": 200, "timeout_ms": 200, "max_in_flight": 8,
               "packet_size": 64, "duration_seconds": 15 if application_close else 8, "targets": [target]}
    try:
        with TestClient(app) as client:
            assert app.state.runtime_services_ready, app.state.runtime_services_status
            rejected = client.post(_API, json={**payload, "targets": [{**target, "target_ip": "127.0.0.2"}]})
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["detail"]["code"] == "QUICK_PING_ADDRESS_NOT_IN_INVENTORY" and not children
            started = client.post(_API, json=payload)
            assert started.status_code == 202, started.text
            run_id = started.json()["run_id"]
            path = f"{_API}/{run_id}"
            _wait(lambda: _get(client, path), lambda run: run["state"] == "RUNNING" and run["stats"]["received"] > 0, 6)
            if application_close:
                warm = _wait(lambda: _get(client, path + "/samples", **params), lambda page: bool(page["items"]), 6)
                assert warm["total"] is None and warm["has_more"]
                assert _get(client, path)["state"] == "RUNNING"
                assert len(children) == 1 and children[0].poll() is None
                assert children[0].stdout is not None and not children[0].stdout.closed
                # No /stop. Exiting TestClient invokes actual create_app shutdown.
            else:
                stopped = client.post(path + "/stop")
                assert stopped.status_code == 202, stopped.text
                final = _wait(lambda: _get(client, path), lambda run: run["state"] not in {"RUNNING", "STOPPING"}, 6)
                assert final["state"] == "CANCELLED" and final["ended_at"] and not final["error"]
                assert len(children) == 1 and children[0].poll() is not None
                warm = _get(client, path + "/samples", **params)
                assert warm["total"] == final["stats"]["raw_samples"] > 0 and not warm["has_more"]
        if application_close:
            assert not getattr(app.state, "shutdown_failed", False)
            assert len(children) == 1 and children[0].poll() is not None
            assert children[0].stdout is not None and children[0].stdout.closed
            assert not fallback_kills
    finally:
        # Assertion failures must not leak the test's one known child.
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    cold_app = create_app(RuntimeMode.TEST, paths=paths)
    cold_client = TestClient(cold_app)
    try:
        cold = _get(cold_client, path + "/samples", **params)
        if application_close:
            final = _get(cold_client, path, expected_site_id=site)
            assert final["state"] == "CANCELLED" and final["ended_at"] and not final["error"]
            assert cold["total"] == final["stats"]["raw_samples"] >= len(warm["items"]) > 0
            assert not cold["has_more"]
            assert all(sample in cold["items"] for sample in warm["items"])
            other_scope = cold_client.get(path + "/samples", params={**params, "target_ip": "127.0.0.2"})
            assert other_scope.status_code == 422
            assert other_scope.json()["detail"]["code"] == "QUICK_PING_TARGET_INVALID"
            other_site = cold_client.get(path + "/samples", params={**params, "expected_site_id": "unrelated-test-site"})
            assert other_site.status_code == 409
        else:
            assert cold["total"] == warm["total"] and cold["items"] == warm["items"]
        root = paths.ground_unattended_root(site).resolve()

        def validate_segment(candidate):
            assert candidate.resolve().is_relative_to(root) and not candidate.is_symlink()

        records = []
        for relative in final["segment_paths"]:
            candidate = root / relative
            validate_segment(candidate)
            with open_quick_ping_segment(site, run_id, candidate, validate_segment) as (stream, size):
                read_bytes = 0
                for row in stream:
                    assert row.endswith(b"\n")
                    records.append(json.loads(row))
                    read_bytes += len(row)
                assert read_bytes == size
        assert len(records) == cold["total"]
        assert all((row["site_id"], row["quick_ping_run_id"], row["target_ip"], row["mr_id"], row["address_role"])
                   == (site, run_id, _LOOPBACK, mr.id, "PRIMARY") for row in records)
    finally:
        cold_client.close()
        cold_app.state.ground_unattended_application_service.close()
