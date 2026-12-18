"""Actual backend lifespan + router + site service; forbidden device workers."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.models.api.ground_unattended import GroundActionResponseDTO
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
