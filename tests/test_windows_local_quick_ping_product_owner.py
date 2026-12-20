"""Real TEST factory admission with native capture isolated at its interface."""
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_windows_local_quick_ping as local
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingOutputScope
from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService


_TOKEN = "Q" * 48


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    active = tmp_path / "active"
    capture = tmp_path / "v2-capture"
    for name, value in {
        "NETCONSOLE_DATA_ROOT": str(active), "NETCONSOLE_RUNTIME_MODE": "test",
        "NETCONSOLE_STORAGE_MODE": "isolated_test", "NETCONSOLE_COLLECTION_MODE": "disabled",
        "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
    }.items():
        monkeypatch.setenv(name, value)
    for name in (
        "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_V2_REPOSITORY_ROOT",
        "NETCONSOLE_V2_SITE_UUID", "NETCONSOLE_V2_REPOSITORY_PROFILE", "NETCONSOLE_SITE_DATA_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    identity = object()
    monkeypatch.setattr(local, "probe_private_windows_capture", lambda *_: nullcontext(identity))
    monkeypatch.setattr(
        local, "read_windows_test_active_app_config",
        lambda *_: (active / "config" / "application.json").read_bytes(),
    )
    registration = local.LocalTestQuickPingRegistration(
        capture, "f" * 64, str(UUID(int=72)),
        QuickPingOutputScope("demo", str(UUID(int=73)), "test-mr", "127.0.0.1", "PRIMARY"),
    )
    return SimpleNamespace(
        paths=PathResolver(tmp_path / "app", active),
        owner=local.WindowsLocalQuickPingOwner(registration),
    )


def _build(fixture, *, mode=RuntimeMode.TEST, token=_TOKEN):
    return create_app(
        mode, paths=fixture.paths, desktop_session_token=token,
        local_test_quick_ping_owner=fixture.owner,
        agent_service=_NoopAsyncService(), traffic_service=_NoopAsyncService(),
    )


def test_owner_only_admitted_to_session_protected_test_factory(fixture):
    for mode, token in [(RuntimeMode.DESKTOP, _TOKEN), (RuntimeMode.TEST, "weak")]:
        with pytest.raises(ValueError, match="session-protected TEST"):
            _build(fixture, mode=mode, token=token)
    app = _build(fixture)
    assert app.state.local_test_quick_ping_owner is fixture.owner
    with pytest.raises(ValueError, match="one private TEST app"):
        _build(fixture)


def test_start_is_internal_once_and_summary_is_not_a_sample(fixture, monkeypatch):
    calls = []

    def finite(*args, owner_scope):
        with owner_scope():
            calls.append(args)
        return ("r0", "r1", "r2", "summary")

    monkeypatch.setattr(local, "capture_preallocated_windows_test_loopback", finite)
    app = _build(fixture)
    with pytest.raises(ValueError, match="not active"):
        fixture.owner.capture()
    with TestClient(app, headers={"x-netconsole-session": _TOKEN}) as client:
        assert client.get("/api/health").status_code == 200
        assert client.post("/api/v2/test/quick-ping").status_code in (404, 405)
        proof = app.state.local_test_quick_ping_owner.capture()
        assert proof.samples == ("r0", "r1", "r2") and proof.raw_summary == "summary"
        with pytest.raises(ValueError, match="one-use"):
            fixture.owner.capture()
        app.state.site_application_service._runtime_rebind_handler("demo")
        with pytest.raises(ValueError, match="not active"):
            fixture.owner.capture()
    with pytest.raises(ValueError, match="not active"):
        fixture.owner.capture()
    assert len(calls) == 1


def test_scope_changes_refuse_final_seal_and_never_rearm(fixture, monkeypatch):
    def finite(*_args, owner_scope):
        pointer = fixture.paths.app_config_path
        pointer.write_text('{"current_site":"demo","active_site_id":"demo","trackside_site_activation":"new"}')
        with owner_scope():
            pytest.fail("changed app pointer reached sealing")

    monkeypatch.setattr(local, "capture_preallocated_windows_test_loopback", finite)
    with TestClient(_build(fixture)):
        with pytest.raises(ValueError, match="pointer changed"):
            fixture.owner.capture()
        with pytest.raises(ValueError, match="pointer changed"):
            fixture.owner.capture()


def test_revocation_prevents_final_seal(fixture, monkeypatch):
    def finite(*_args, owner_scope):
        fixture.owner.close()
        with owner_scope():
            pytest.fail("closed owner reached sealing")

    monkeypatch.setattr(local, "capture_preallocated_windows_test_loopback", finite)
    with TestClient(_build(fixture)):
        with pytest.raises(ValueError, match="not active"):
            fixture.owner.capture()
        with pytest.raises(ValueError, match="not active"):
            fixture.owner.capture()
