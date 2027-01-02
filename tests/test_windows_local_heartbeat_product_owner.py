"""Use the normal TEST backend/router; only the native capture reader is substituted."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Event
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import v2_windows_local_heartbeat_history as local
from netconsole.application.rail_transit.v2_heartbeat_timed_replay import (
    HeartbeatProbe, HeartbeatQualifiedObservation, WindowsLocalTestHeartbeatBatch,
)
from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_heartbeat_shard_contract import heartbeat_shard_source
from netconsole.core.v2_identity_contract import ObservationKey, RawObject, StreamKey

_PATH = "/api/rail-transit/ground-unattended/history"
_TOKEN = "X" * 48
_HEADERS = {"x-netconsole-session": _TOKEN}


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    active = tmp_path / "active"
    active.mkdir()
    capture = tmp_path / "v2-capture"
    capture.mkdir()
    source = capture / "fixture.raw"
    source.write_bytes(b"untouched test source")
    for name, value in {
        "NETCONSOLE_RUNTIME_MODE": "test", "NETCONSOLE_STORAGE_MODE": "isolated_test",
        "NETCONSOLE_COLLECTION_MODE": "disabled", "NETCONSOLE_ALLOW_PRODUCTION_WRITE": "0",
        "NETCONSOLE_DATA_ROOT": str(active),
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_V2_REPOSITORY_ROOT", "NETCONSOLE_V2_SITE_UUID",
                 "NETCONSOLE_V2_REPOSITORY_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(local, "require_windows_test_capture_scope", lambda root, scope: None)
    identity = object()
    monkeypatch.setattr(local, "probe_private_windows_capture", lambda root, scope: nullcontext(identity))
    def test_pointer(root, scope):
        return (root.parent / "active" / "config" / "application.json").read_bytes()

    monkeypatch.setattr(local, "read_windows_test_active_app_config", test_pointer)
    site = str(UUID(int=100))
    roster = (("127.0.0.1", "test-mr", "PRIMARY"),)
    stream = StreamKey(site, heartbeat_shard_source(site, roster, timed=True), str(UUID(int=2)), str(UUID(int=3)))
    registration = local.LocalTestHeartbeatRegistration(capture, "demo", site, "demo", stream, roster)
    raw = RawObject.from_bytes(site, b"untouched test source")
    record = HeartbeatQualifiedObservation(
        ObservationKey(stream, 1), raw, "2026-12-20T12:00:00Z", 1000,
        HeartbeatProbe("127.0.0.1", "test-mr", "PRIMARY", 1, "REPLY", 0.25, 64, "", "", ""),
    )
    query = {
        "projection": "windows_local_test_heartbeat", "expected_site_id": site,
        "run_id": stream.session_id, "expected_generation_id": stream.generation_id,
    }
    return (PathResolver(tmp_path / "app", active), registration, query, source,
            WindowsLocalTestHeartbeatBatch(stream, (record,)))


def _boot(fixture, *, owner=True):
    paths, registration, _, _, _ = fixture
    return create_app(
        RuntimeMode.TEST, paths=paths, desktop_session_token=_TOKEN,
        local_test_heartbeat_owner=local.WindowsLocalHeartbeatOwner(registration) if owner else None,
    )


def test_auth_scope_and_no_storage_mutation(fixture, monkeypatch):
    paths, _, query, source, batch = fixture
    calls = []
    monkeypatch.setattr(local, "qualify_closed_windows_test_heartbeat", lambda *args, **kw: calls.append(args) or batch)
    app = _boot(fixture)
    with TestClient(app) as client:
        prior_paths = sorted(p.relative_to(paths.data_root) for p in paths.data_root.rglob("*"))
        before = source.read_bytes()
        assert client.get(_PATH, params=query).status_code == 401
        for key in ("expected_site_id", "run_id", "expected_generation_id"):
            assert client.get(_PATH, headers=_HEADERS, params=query | {key: str(UUID(int=999))}).status_code == 409
        assert client.get(_PATH, headers=_HEADERS, params=query | {"path": "/invalid"}).status_code == 422
        assert calls == []
        response = client.get(_PATH, headers=_HEADERS, params=query | {"page_size": 1})
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store", response.text
        assert response.json()["items"][0]["details"]["source_mode"] == "windows_local_test_heartbeat"
        assert response.json()["items"][0]["status"] == "REPLY"
        assert len(calls) == 1
        assert source.read_bytes() == before
        assert sorted(p.relative_to(paths.data_root) for p in paths.data_root.rglob("*")) == prior_paths
        assert set(p.name for p in source.parent.iterdir()) == {"fixture.raw"}
    reopened = _boot(fixture, owner=False)
    with TestClient(reopened) as client:
        assert client.get(_PATH, headers=_HEADERS, params=query).status_code == 409
    assert len(calls) == 1


def test_missing_pointer_never_falls_back_or_calls_the_native_reader(fixture, monkeypatch):
    paths, _, query, _, _ = fixture

    def forbidden(*args, **kwargs):
        pytest.fail("missing active pointer reached native evidence")

    monkeypatch.setattr(local, "qualify_closed_windows_test_heartbeat", forbidden)
    app = _boot(fixture)
    with TestClient(app) as client:
        pointer = paths.app_config_path
        retired_name = paths.legacy_app_config_path
        assert not retired_name.exists()
        pointer.rename(retired_name)
        try:
            response = client.get(_PATH, headers=_HEADERS, params=query)
            assert response.status_code == 409
            assert response.headers["Cache-Control"] == "no-store"
            assert not pointer.exists()
        finally:
            retired_name.rename(pointer)


def test_real_rebind_revokes_in_flight_read_and_never_rearms(fixture, monkeypatch):
    _, _, query, _, batch = fixture
    started, finish = Event(), Event()

    def native(*args, **kwargs):
        started.set()
        assert finish.wait(10)
        return batch

    monkeypatch.setattr(local, "qualify_closed_windows_test_heartbeat", native)
    app = _boot(fixture)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as thread:
        in_flight = thread.submit(client.get, _PATH, headers=_HEADERS, params=query)
        try:
            assert started.wait(10)
            # Exercise the exact callback installed by the product app. A
            # no-op rebind of this same alias must also revoke permanently.
            app.state.site_application_service._runtime_rebind_handler("demo")
        finally:
            finish.set()
        rejected = in_flight.result(timeout=10)
        assert rejected.status_code == 409 and "items" not in rejected.json(), rejected.text
        assert client.get(_PATH, headers=_HEADERS, params=query).status_code == 409



def test_pointer_publication_gap_cannot_leak_completed_old_read(fixture, monkeypatch):
    from netconsole.services.site_storage import SiteApplicationService

    paths, _, query, _, batch = fixture
    # Establish both registered TEST fixtures before locking the initial pointer.
    setup = SiteApplicationService(paths)
    setup.manager.ensure_demo_site()
    setup.create_site("isolated-alt", "isolated alternate", activate=False)
    setup.manager.set_current_site_reference("demo", site_id="demo")
    started, finish = Event(), Event()

    def native(*args, **kwargs):
        started.set()
        assert finish.wait(25)
        return batch

    monkeypatch.setattr(local, "qualify_closed_windows_test_heartbeat", native)
    app = _boot(fixture)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as thread:
        sites = app.state.site_application_service
        previous_id = "demo"
        in_flight = thread.submit(client.get, _PATH, headers=_HEADERS, params=query)
        try:
            assert started.wait(20), in_flight.result(timeout=1).text if in_flight.done() else "no native read"
            # Persist A->B before the existing product callback runs.
            sites.manager.set_current_site_reference("isolated-alt", site_id="isolated-alt")
            stale = client.get(_PATH.rsplit("/", 1)[0] + "/execution-modes", headers=_HEADERS)
            assert stale.status_code == 200 and "windows_local_heartbeat_history" not in stale.json()
        finally:
            finish.set()
        rejected = in_flight.result(timeout=10)
        assert rejected.status_code == 409 and "items" not in rejected.json()
        # Complete the real B->A handoff and prove the original owner stays revoked.
        sites._runtime_rebind_handler("isolated-alt")
        sites.switch_site(previous_id)
        assert client.get(_PATH, headers=_HEADERS, params=query).status_code == 409
        modes = client.get(_PATH.rsplit("/", 1)[0] + "/execution-modes", headers=_HEADERS)
        assert modes.status_code == 200
        assert "windows_local_heartbeat_history" not in modes.json()
        assert modes.headers["Cache-Control"] == "no-store"


def test_real_lifespan_shutdown_permanently_revokes_claim(fixture, monkeypatch):
    _, _, query, _, batch = fixture
    reads = []
    monkeypatch.setattr(local, "qualify_closed_windows_test_heartbeat", lambda *args, **kw: reads.append(args) or batch)
    app = _boot(fixture)
    with TestClient(app) as client:
        assert client.get(_PATH, headers=_HEADERS, params=query).status_code == 200
    with pytest.raises(ValueError, match="scope changed"):
        app.state.local_test_heartbeat_owner.read(
            alias="demo", site=query["expected_site_id"], run=query["run_id"],
            generation=query["expected_generation_id"], page=1, page_size=1,
        )
    assert len(reads) == 1


def test_owner_requires_explicit_path_and_session_before_native_claim(fixture, monkeypatch):
    paths, registration, _, _, _ = fixture

    def forbidden(*args, **kwargs):
        pytest.fail("invalid startup reached native claim")

    monkeypatch.setattr(local, "probe_private_windows_capture", forbidden)
    for args in (
        {"paths": paths}, {"desktop_session_token": _TOKEN},
        {"paths": paths, "desktop_session_token": "weak"},
    ):
        with pytest.raises(ValueError, match="session-protected TEST app"):
            create_app(RuntimeMode.TEST, local_test_heartbeat_owner=local.WindowsLocalHeartbeatOwner(registration), **args)



def test_startup_rejects_mismatched_or_ambiguous_product_pointer(fixture, monkeypatch):
    for pointer in (
        b'{"current_site":"demo","active_site_id":"other","trackside_site_activation":"r"}',
        b'{"current_site":"demo","active_site_id":"demo","active_site_id":"demo"}',
        b'{"current_site":"demo","active_site_id":17}',
        b'{"current_site":"demo"',
    ):
        monkeypatch.setattr(local, "read_windows_test_active_app_config", lambda *args: pointer)
        with pytest.raises(ValueError):
            _boot(fixture)


def test_pinned_history_consumer_cannot_mistake_local_owner_for_detached_publisher(fixture, monkeypatch):
    _, _, query, _, batch = fixture
    reads = []
    monkeypatch.setattr(local, "qualify_closed_windows_test_heartbeat", lambda *args, **kw: reads.append(args) or batch)
    app = _boot(fixture)
    with TestClient(app) as client:
        capabilities = client.get(_PATH.rsplit("/", 1)[0] + "/execution-modes", headers=_HEADERS)
        assert capabilities.status_code == 200
        assert capabilities.json().get("v2_heartbeat_history_available") is not True
        assert capabilities.headers["Cache-Control"] == "no-store"
        assert capabilities.json()["windows_local_heartbeat_history"] == {
            "site_alias": "demo", "site_uuid": query["expected_site_id"],
            "run_id": query["run_id"], "generation_id": query["expected_generation_id"],
        }
        # Keep the exact current Renderer pinned call separate: it needs a
        # detached publisher, not the presence of an unrelated local owner.
        detached = {"projection": "v2_heartbeat", "data_type": "heartbeat", "expected_site_id": "demo",
                    "page": 1, "page_size": 32, "sort_order": "asc"}
        assert client.get(_PATH, headers=_HEADERS, params=detached).status_code == 409
        assert client.get(
            _PATH, headers=_HEADERS, params=query | {"data_type": "heartbeat", "sort_order": "asc"},
        ).status_code == 422
        assert not reads
        response = client.get(_PATH, headers=_HEADERS, params=query)
        assert response.status_code == 200, response.text
        item = response.json()["items"][0]
        assert item["details"]["source_mode"] == "windows_local_test_heartbeat"
        assert item["details"]["site_uuid"] == query["expected_site_id"]
        assert item["details"]["site_alias"] == "demo"
        assert len(reads) == 1



def test_local_binding_discovery_is_not_evidence_and_does_not_change_default_shape(fixture, monkeypatch):
    def no_evidence(*args, **kwargs):
        pytest.fail("discovery must not open the sealed observations")

    monkeypatch.setattr(local, "qualify_closed_windows_test_heartbeat", no_evidence)
    modes_path = _PATH.rsplit("/", 1)[0] + "/execution-modes"
    ordinary = _boot(fixture, owner=False)
    with TestClient(ordinary) as client:
        original = client.get(modes_path, headers=_HEADERS)
        assert original.status_code == 200
        assert "windows_local_heartbeat_history" not in original.json()
    app = _boot(fixture)
    with TestClient(app) as client:
        pointer_reads = []
        read_pointer = local.read_windows_test_active_app_config

        def count_pointer(*args):
            pointer_reads.append(args)
            return read_pointer(*args)

        monkeypatch.setattr(local, "read_windows_test_active_app_config", count_pointer)
        assert client.get(modes_path).status_code == 401
        assert client.get(modes_path, headers=_HEADERS, params={"site_id": "arbitrary"}).json() == original.json()
        assert pointer_reads == []
        advertised = client.get(modes_path, headers=_HEADERS)
        without_binding = advertised.json()
        assert without_binding.pop("windows_local_heartbeat_history")["site_alias"] == "demo"
        assert without_binding == original.json()
        assert len(pointer_reads) == 1
        monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "enabled")
        try:
            disabled = client.get(modes_path, headers=_HEADERS)
            assert disabled.status_code == 200
            assert "windows_local_heartbeat_history" not in disabled.json()
            assert disabled.json().get("v2_heartbeat_history_available") is not True
            assert len(pointer_reads) == 1
        finally:
            monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
