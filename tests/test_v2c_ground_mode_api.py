"""Actual backend lifespan + router + site service; forbidden device workers."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.v2_collection_engine import CollectionMode, CollectionProgress
from netconsole.models.api.ground_unattended import GroundActionResponseDTO, GroundMeasuredModeResponseDTO, GroundModeProgressDTO
from netconsole.services.ground_unattended.application_service import GroundUnattendedError, GroundV2ModePorts

PATH = "/api/rail-transit/ground-unattended"


@pytest.fixture
def ground(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    # iperf bundled tool discovery is Windows-specific; this task never uses it.
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda _: None)
    app = create_app(paths=PathResolver(tmp_path / "app", tmp_path / "data"))
    service = app.state.ground_unattended_application_service
    seen = []
    def forbidden(*args, **kwargs):
        pytest.fail("legacy device or profile validation was reached")
    monkeypatch.setattr(service.supervisor, "request", forbidden)
    monkeypatch.setattr(service, "_validate_network_profile", forbidden)
    monkeypatch.setattr(service.supervisor, "start", forbidden)
    monkeypatch.setattr(service.supervisor.heartbeat, "start", forbidden)
    with TestClient(app) as client:
        yield service, client, seen


def test_mode_product_routes_fail_closed_or_dispatch_only_selected_port(ground):
    service, client, seen = ground
    site = service.current_site_id()
    def fake(which):
        def run(site_id):
            seen.append((which, site_id))
            return GroundActionResponseDTO(state="COMPLETED", message=which)
        return run
    service.v2_mode_ports = GroundV2ModePorts(offline_replay=fake("offline"))
    modes = client.get(PATH + "/execution-modes")
    assert modes.status_code == 200 and modes.json()["site_id"] == site
    assert {v["mode"]: v["available"] for v in modes.json()["modes"]} == {
        "STANDARD": False, "COLLECT_ONLY": False, "OFFLINE_REPLAY": True,
    }
    def start(mode, **option):
        return client.post(PATH + "/start", json={"mode": mode, "expected_site_id": site, **option})
    assert start("COLLECT_ONLY").status_code == 409
    assert start("OFFLINE_REPLAY", expected_site_id="wrong-site").status_code == 409
    assert start("OFFLINE_REPLAY", expected_site_id="").status_code == 422
    assert start("replay").status_code == 422
    assert client.post(PATH + "/start?mode=OFFLINE_REPLAY").status_code == 422
    assert client.post(PATH + "/start", content=b"null", headers={"Content-Type": "application/json"}).status_code == 422
    assert client.post(PATH + "/start", json={}).status_code == 422
    assert client.post(PATH + "/start").status_code == 409
    assert seen == []
    assert start("OFFLINE_REPLAY").json()["message"] == "offline"
    service.v2_mode_ports = GroundV2ModePorts(collect_only=fake("collect"))
    assert start("OFFLINE_REPLAY").status_code == 409
    assert start("COLLECT_ONLY").json()["message"] == "collect"
    assert seen == [("offline", site), ("collect", site)]
    with pytest.raises(GroundUnattendedError, match="未知"):
        service.start_now(site, mode="GO_LIVE")


def test_cannot_enable_controlled_ports_by_post_or_runtime_mutation(ground, monkeypatch):
    service, client, _ = ground
    site = service.current_site_id()
    service.v2_mode_ports = GroundV2ModePorts(offline_replay=lambda _: pytest.fail("unsafe replay"))
    body = {"mode": "OFFLINE_REPLAY", "expected_site_id": site}
    for extra in [{"path": "/device"}, {"v2_mode_ports": {}}, {"transport": "socket"}]:
        assert client.post(PATH + "/start", json={**body, **extra}).status_code == 422
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    assert client.post(PATH + "/start", json=body).status_code == 409
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setattr(service, "_legacy_collection_disabled_at_init", False)
    assert client.post(PATH + "/start", json=body).status_code == 409


def test_old_client_and_explicit_standard_use_existing_start_path(ground, monkeypatch):
    service, client, seen = ground
    monkeypatch.delenv("NETCONSOLE_COLLECTION_MODE")
    assert client.post(PATH + "/start").status_code == 409  # process booted with live acquisition disabled
    monkeypatch.setattr(service, "_legacy_collection_disabled_at_init", False)
    monkeypatch.setattr(service.repository, "get_profile", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr(service.repository, "get_active_run", lambda: None)
    monkeypatch.setattr(service, "_validate_network_profile", lambda *a, **k: None)
    monkeypatch.setattr(service.supervisor, "request", lambda command: seen.append(command))
    for response in (client.post(PATH + "/start"), client.post(PATH + "/start", json={"mode": "STANDARD"})):
        assert response.status_code == 202 and response.json()["state"] == "STARTING"
    assert seen == ["start", "start"]


def test_typed_engine_receipt_exposes_observed_counts_only(ground):
    service, client, _ = ground
    site = service.current_site_id()
    measured = CollectionProgress(received=5, persisted=5, parsed=4, projected=4, failed=1)
    service.v2_mode_ports = GroundV2ModePorts(offline_replay=lambda _: GroundMeasuredModeResponseDTO(
        mode=CollectionMode.OFFLINE_REPLAY, state="ERROR", message="fixture; one parse failed",
        progress=GroundModeProgressDTO.from_engine(measured),
    ))
    resp = client.post(PATH + "/start", json={"mode": "OFFLINE_REPLAY", "expected_site_id": site})
    assert resp.status_code == 202
    assert resp.json()["progress"] == {"received": 5, "persisted": 5, "parsed": 4, "projected": 4,
                                      "failed": 1, "duplicate_raw_receipts": 0, "last_issue": None}
    service.v2_mode_ports = GroundV2ModePorts(offline_replay=lambda _: GroundActionResponseDTO(state="STARTING"))
    bare = client.post(PATH + "/start", json={"mode": "OFFLINE_REPLAY", "expected_site_id": site})
    assert "progress" not in bare.json()


@pytest.mark.parametrize("mode,counts", [
    (CollectionMode.COLLECT_ONLY, CollectionProgress(received=1, persisted=1, parsed=1)),
    (CollectionMode.OFFLINE_REPLAY, CollectionProgress(received=1)),
    (CollectionMode.STANDARD, CollectionProgress(projected=1)),
])
def test_impossible_mode_counts_rejected(mode, counts):
    with pytest.raises(ValueError):
        GroundMeasuredModeResponseDTO(mode=mode, state="COMPLETED", progress=GroundModeProgressDTO.from_engine(counts))


def test_managed_run_routes_validate_scope_before_status_and_stop(ground, monkeypatch):
    from netconsole.models.api.ground_unattended import GroundModeRunStatusDTO

    service, client, seen = ground
    site = service.current_site_id()
    mode = CollectionMode.OFFLINE_REPLAY
    run_id = "v2run_" + "8" * 32
    status_url = PATH + "/execution-runs/" + run_id
    body = {"mode": "OFFLINE_REPLAY", "expected_site_id": site}
    state = "RUNNING"
    spoof = False

    def get(site_id, selected_mode, ident):
        seen.append(("status", site_id, selected_mode, ident))
        if ident != run_id or not spoof and selected_mode != mode:
            raise GroundUnattendedError("GROUND_V2_RUN_NOT_FOUND", "未找到任务", status_code=404)
        return GroundModeRunStatusDTO(site_id="other" if spoof else site_id, mode=mode, run_id=run_id, state=state)

    def stop(site_id, selected_mode, ident):
        seen.append(("stop", site_id, selected_mode, ident))
        return GroundModeRunStatusDTO(site_id=site_id, mode=mode, run_id=run_id, state="STOP_REQUESTED")

    def old_stop(*args, **kwargs):
        pytest.fail("the legacy stop action must not be invoked")

    monkeypatch.setattr(service, "stop", old_stop)
    service.v2_mode_ports = GroundV2ModePorts(
        offline_replay=lambda _: GroundActionResponseDTO(state="STARTING", run_id=run_id),
        collect_only=lambda _: GroundActionResponseDTO(state="STARTING"),
        status=get, stop=stop,
    )
    modes = client.get(PATH + "/execution-modes").json()["modes"]
    assert all(not entry["can_status"] and not entry["can_stop"] for entry in modes if entry["mode"] == "STANDARD")
    assert all(entry["can_status"] and entry["can_stop"] for entry in modes if entry["mode"] != "STANDARD")
    assert client.get(status_url, params=body).headers["cache-control"] == "no-store"
    assert client.get(status_url, params=body).json()["progress"] is None
    assert client.post(status_url + "/stop", json=body).json()["state"] == "STOP_REQUESTED"
    assert seen.count(("stop", site, mode, run_id)) == 1
    seen.clear()
    assert client.get(status_url, params={**body, "expected_site_id": "wrong"}).status_code == 409
    assert client.post(status_url + "/stop", json={**body, "expected_site_id": "wrong"}).status_code == 409
    assert client.post(status_url + "/stop", json={**body, "mode": "STANDARD"}).status_code == 422
    assert client.get(status_url, params={**body, "mode": "STANDARD"}).status_code == 422
    assert client.get(status_url.replace(run_id, "legacy-run"), params=body).status_code == 422
    assert seen == []
    assert client.post(status_url + "/stop", json={**body, "mode": "COLLECT_ONLY"}).status_code == 404
    assert client.post(status_url.replace(run_id, "v2run_" + "0" * 32) + "/stop", json=body).status_code == 404
    spoof = True
    assert client.post(status_url + "/stop", json=body).status_code == 404
    assert not any(call[0] == "stop" for call in seen)
    spoof = False
    state = "COMPLETED"
    assert client.post(status_url + "/stop", json=body).json()["state"] == "COMPLETED"
    assert not any(call[0] == "stop" for call in seen)


def test_unwired_managed_run_has_no_stop_or_status_even_with_start_port(ground):
    service, client, seen = ground
    site = service.current_site_id()
    service.v2_mode_ports = GroundV2ModePorts(
        collect_only=lambda _: GroundActionResponseDTO(state="COMPLETED"),
        stop=lambda *args: seen.append(args),
    )
    modes = client.get(PATH + "/execution-modes").json()["modes"]
    collect = next(mode for mode in modes if mode["mode"] == "COLLECT_ONLY")
    assert collect["available"] and not collect["can_status"] and not collect["can_stop"]
    url = PATH + "/execution-runs/v2run_" + "a" * 32
    body = {"mode": "COLLECT_ONLY", "expected_site_id": site}
    assert client.get(url, params=body).status_code == 409
    assert client.post(url + "/stop", json=body).status_code == 409
    assert not seen


def test_optional_resources_endpoint_reports_measured_zero_and_unknown_without_paths(ground, monkeypatch):
    from netconsole.core.v2_collection_resources import ResourceSample, decide_pressure
    from netconsole.models.api.ground_unattended import GroundModeResourceDTO

    service, client, seen = ground
    site = service.current_site_id()
    url = PATH + "/execution-resources"
    assert not client.get(PATH + "/execution-modes").json()["can_resources"]
    assert client.get(url, params={"expected_site_id": site}).status_code == 409

    observations = ResourceSample(
        disk_free_bytes=1024, cpu_percent=None, rss_bytes=35, pending_locators=0,
        durable_bytes_per_second=0, open_connections=None, persistence_latency_ms=4.5,
    )
    def sample(site_id):
        seen.append(site_id)
        return GroundModeResourceDTO.from_sample(site_id, observations, pressure=decide_pressure(observations))

    service.v2_mode_ports = GroundV2ModePorts(resources=sample)
    assert client.get(PATH + "/execution-modes").json()["can_resources"]
    assert client.get(url, params={"expected_site_id": "wrong-site"}).status_code == 409
    assert client.get(url).status_code == 422
    assert seen == []   # Checking capability and wrong site never samples.
    resp = client.get(url, params={"expected_site_id": site})
    assert resp.status_code == 200 and resp.headers["cache-control"] == "no-store"
    assert seen == [site]
    frozen = resp.json()
    assert frozen["site_id"] == site and frozen["sampled_at"]
    assert frozen["disk_free_bytes"] == 1024 and frozen["rss_bytes"] == 35
    assert frozen["queue_depth"] == 0 and frozen["raw_write_bytes_per_second"] == 0
    assert frozen["cpu_percent"] is None and frozen["network_connections"] is None
    assert frozen["collection_delay_ms"] is None and frozen["sqlite_lock_wait_ms"] is None
    assert frozen["raw_write_latency_ms"] == 4.5
    assert frozen["pressure_action"] == "STOP_CAPTURE" and frozen["pressure_reasons"] == ["DISK_RESERVE"]
    assert not any("path" in key or "root" in key for key in frozen)
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")
    assert not client.get(PATH + "/execution-modes").json()["can_resources"]
    assert client.get(url, params={"expected_site_id": site}).status_code == 409
    assert seen == [site]


def test_resources_bad_provider_or_mismatched_site_do_not_expose_provider_details(ground):
    from netconsole.models.api.ground_unattended import GroundModeResourceDTO

    service, client, _seen = ground
    site = service.current_site_id()
    def failed(_):
        raise OSError("/test/example-marker.txt")
    for sample in (failed, lambda _: GroundModeResourceDTO(site_id="other-site")):
        service.v2_mode_ports = GroundV2ModePorts(resources=sample)
        resp = client.get(PATH + "/execution-resources", params={"expected_site_id": site})
        assert resp.status_code == 503
        assert "example-marker" not in resp.text and "other-site" not in resp.text
    for payload in [{"cpu_percent": 101}, {"queue_depth": -1}, {"raw_write_latency_ms": float("inf")},
                    {"pressure_reasons": ["path supplied by a provider"]}]:
        with pytest.raises(ValueError):
            GroundModeResourceDTO(site_id=site, **payload)


def test_resources_is_single_flight_and_does_not_queue(ground):
    from threading import Event, Thread

    from netconsole.models.api.ground_unattended import GroundModeResourceDTO

    service, client, seen = ground
    site = service.current_site_id()
    entered, finish = Event(), Event()

    def sample(site_id):
        entered.set()
        assert finish.wait(3)
        return GroundModeResourceDTO(site_id=site_id)

    service.v2_mode_ports = GroundV2ModePorts(resources=sample)
    url = PATH + "/execution-resources"
    def first():
        seen.append(client.get(url, params={"expected_site_id": site}).status_code)
    thread = Thread(target=first)
    thread.start()
    try:
        assert entered.wait(2)
        assert client.get(url, params={"expected_site_id": site}).status_code == 429
    finally:
        finish.set()
        thread.join(4)
    assert seen == [200]
