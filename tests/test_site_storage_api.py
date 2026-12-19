from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import write_data_environment
from netconsole.core.runtime_mode import DataEnvironmentInfo, DataEnvironmentMode, RuntimeMode
from netconsole.models.task_snapshot import TaskSnapshot, utc_now_iso
from netconsole.models.task_state import TaskState
from netconsole.services.site_lifecycle import SiteAuditService, _latest_modified_at
from netconsole.services import site_ssh_relay
from netconsole.services.site_storage import (
    SitePackageService,
    SiteRecord,
    SiteRegistryRepository,
)
from netconsole.services.production_database_maintenance import PRODUCTION_SITE_ALLOWLIST


TOKEN = "site-storage-session-token-123456"


def _client(tmp_path: Path, *, production: bool = False) -> TestClient:
    app_root = tmp_path / "app"
    paths = PathResolver(app_root=app_root, data_root=tmp_path / "data")
    if production:
        write_data_environment(
            paths.data_root,
            DataEnvironmentInfo(DataEnvironmentMode.PRODUCTION, readonly_warning=True),
        )
        paths.config_dir.mkdir(parents=True, exist_ok=True)
        paths.ensure_site_dirs("demo")
        Database(paths.site_db_path("demo")).initialize()
        paths.ensure_site_dirs("sxl1")
        Database(paths.site_db_path("sxl1")).initialize()
        (paths.config_dir / "site_registry.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "sites": [
                        {
                            "site_id": "sxl1",
                            "display_name": PRODUCTION_SITE_ALLOWLIST["sxl1"],
                            "relative_path": "sites/sxl1",
                        },
                        {
                            "site_id": "demo",
                            "display_name": "演示局点",
                            "relative_path": "sites/demo",
                        },
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (paths.config_dir / "storage-manifest.json").write_text(
            json.dumps(
                {
                    "format_version": 1,
                    "data_root": str(paths.data_root.resolve()),
                    "installation_id": "test-production-installation",
                    "schema_version": 1,
                }
            ),
            encoding="utf-8",
        )
        paths.app_config_path.write_text(
            json.dumps({"active_site_id": "sxl1", "current_site": "sxl1"}),
            encoding="utf-8",
        )
    app = create_app(
        RuntimeMode.DESKTOP,
        paths=paths,
        desktop_session_token=TOKEN,
        api_documentation_enabled=True,
    )
    return TestClient(
        app, base_url="http://127.0.0.1", headers={"X-NetConsole-Session": TOKEN}
    )


def test_site_registry_create_list_and_activate(tmp_path: Path) -> None:
    client = _client(tmp_path)

    created = client.post(
        "/api/v1/sites",
        json={
            "site_id": "line-12",
            "display_name": "宁波地铁12号线",
            "activate": False,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["site_id"] == "line-12"
    assert any(
        item["site_id"] == "line-12" for item in client.get("/api/v1/sites").json()
    )

    preflight = client.post("/api/v1/sites/line-12/activate/preflight")
    assert preflight.status_code == 200, preflight.text
    preflight_payload = preflight.json()
    assert preflight_payload["ready"] is True
    assert preflight_payload["target_site_id"] == "line-12"
    assert preflight_payload["previous_site_id"] == "demo"
    assert isinstance(preflight_payload["registry_revision"], str)
    assert client.get("/api/v1/sites/active").json()["site_id"] == "demo"

    activated = client.post("/api/v1/sites/line-12/activate", json={"confirmed": True})
    assert activated.status_code == 200, activated.text
    activated_payload = activated.json()
    assert activated_payload["site_id"] == "line-12"
    assert activated_payload["site_name"] == "宁波地铁12号线"
    assert activated_payload["restart_required"] is False
    assert activated_payload["site_root"].endswith("sites\\line-12")
    assert isinstance(activated_payload["registry_revision"], str)
    assert isinstance(activated_payload["switch_revision"], str)
    assert activated_payload["revision"] == activated_payload["switch_revision"]
    assert isinstance(activated_payload["runtime_revision"], str)
    assert client.get("/api/v1/sites/active").json()["site_id"] == "line-12"


def test_ephemeral_read_only_site_switch_api_does_not_require_persistent_storage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path)
    for site_id in ("line-a", "line-b"):
        created = client.post(
            "/api/v1/sites",
            json={"site_id": site_id, "display_name": site_id},
        )
        assert created.status_code == 201, created.text
    monkeypatch.setenv("NETCONSOLE_DEV_REAL_DATA", "1")
    monkeypatch.setenv("NETCONSOLE_SITE_DATA_MODE", "read_only")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_SITE_SWITCH_MODE", "ephemeral_read_only")

    switched = client.post(
        "/api/v1/sites/line-b/activate", json={"confirmed": True}
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["read_only"] is True
    assert client.get("/api/v1/sites/active").json()["site_id"] == "line-b"

    switched_back = client.post(
        "/api/v1/sites/line-a/activate", json={"confirmed": True}
    )
    assert switched_back.status_code == 200, switched_back.text
    assert client.get("/api/v1/sites/active").json()["site_id"] == "line-a"


def test_ephemeral_site_switch_rebinds_device_detail_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path)
    for site_id in ("line-a", "line-b"):
        created = client.post(
            "/api/v1/sites",
            json={"site_id": site_id, "display_name": site_id},
        )
        assert created.status_code == 201, created.text

    def activate(site_id: str) -> None:
        response = client.post(
            f"/api/v1/sites/{site_id}/activate", json={"confirmed": True}
        )
        assert response.status_code == 200, response.text

    def add_device(name: str) -> str:
        response = client.post(
            "/api/device-management/devices",
            json={"name": name, "primary_address": "192.0.2.50"},
        )
        assert response.status_code == 201, response.text
        return response.json()["device"]["device_uuid"]

    activate("line-a")
    line_a_uuid = add_device("LINE-A")
    activate("line-b")
    line_b_uuid = add_device("LINE-B")
    activate("line-a")

    monkeypatch.setenv("NETCONSOLE_DEV_REAL_DATA", "1")
    monkeypatch.setenv("NETCONSOLE_SITE_DATA_MODE", "read_only")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_SITE_SWITCH_MODE", "ephemeral_read_only")

    activate("line-b")
    assert client.get(
        f"/api/device-management/devices/{line_b_uuid}/overview"
    ).status_code == 200
    assert client.get(
        f"/api/device-management/devices/{line_a_uuid}/overview"
    ).status_code == 404

    activate("line-a")
    assert client.get(
        f"/api/device-management/devices/{line_a_uuid}/overview"
    ).status_code == 200
    assert client.get(
        f"/api/device-management/devices/{line_b_uuid}/overview"
    ).status_code == 404


def test_site_runtime_context_does_not_scan_site_contents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(tmp_path)

    def reject_directory_size(_root: Path) -> int:
        raise AssertionError("runtime context must not calculate directory sizes")

    monkeypatch.setattr("netconsole.services.site_storage._directory_size", reject_directory_size)
    response = client.get("/api/v1/sites/runtime-context")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["active_site_id"] == "demo"
    assert payload["registry_revision"]
    assert payload["sites"] == [
        {"site_id": "demo", "display_name": "演示局点", "active": True}
    ]


def test_site_runtime_database_status_checks_active_primary_database(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path)

    response = client.get("/api/v1/sites/runtime-context/database")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["site_id"] == "demo"
    assert payload["status"] == "normal"
    assert payload["size_bytes"] > 0


def test_runtime_rebind_closes_old_jump_manager_before_starting_new_site(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(tmp_path)
    paths = client.app.state.paths
    site_service = client.app.state.site_application_service
    site_service.create_site("line-2", "二号线")

    events: list[str] = []
    old_key = (str(paths.data_root.resolve()).casefold(), "demo")

    class FakeOldManager:
        def close(self) -> None:
            events.append("close:demo")

    monkeypatch.setitem(site_ssh_relay._MANAGERS, old_key, FakeOldManager())
    monkeypatch.setattr(site_service, "active_site_id", lambda: "line-2")

    started: list[tuple[str, str]] = []

    def fake_auto_start(_self, site_id: str) -> dict[str, object]:
        assert old_key not in site_ssh_relay._MANAGERS
        started.append((site_id, "RUNNING"))
        events.append(f"start:{site_id}")
        return {"runtime_status": "RUNNING"}

    monkeypatch.setattr(
        site_ssh_relay.SiteSSHRelayService,
        "auto_start_if_enabled",
        fake_auto_start,
    )

    rebind = site_service._runtime_rebind_handler
    assert rebind is not None
    rebind("line-2")

    assert events == ["close:demo", "start:line-2"]
    assert started == [("line-2", "RUNNING")]


def test_device_inventory_remains_isolated_on_round_trip_site_switch(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        for site_id in ("stage-a", "stage-b"):
            response = client.post(
                "/api/v1/sites",
                json={"site_id": site_id, "display_name": site_id, "activate": False},
            )
            assert response.status_code == 201, response.text

        def activate(site_id: str) -> None:
            preflight = client.post(f"/api/v1/sites/{site_id}/activate/preflight")
            assert preflight.status_code == 200, preflight.text
            assert preflight.json()["ready"] is True
            result = client.post(f"/api/v1/sites/{site_id}/activate", json={"confirmed": True})
            assert result.status_code == 200, result.text
            assert result.json()["site_id"] == site_id
            assert client.get("/api/v1/sites/active").json()["site_id"] == site_id

        def add_device(name: str, address: str) -> str:
            result = client.post(
                "/api/device-management/devices", json={"name": name, "primary_address": address}
            )
            assert result.status_code == 201, result.text
            return result.json()["device"]["device_uuid"]

        def add_group(name: str, uuid: str) -> None:
            result = client.post("/api/device-management/groups", json={"name": name})
            assert result.status_code in (200, 201), result.text
            assigned = client.post(
                "/api/device-management/groups/assign",
                json={"device_uuids": [uuid], "group_id": result.json()["id"]},
            )
            assert assigned.status_code == 200, assigned.text

        def assert_inventory(name: str, expected: set[str], other_uuid: str, ungrouped: int) -> None:
            inventory = client.get("/api/device-management/devices")
            assert inventory.status_code == 200, inventory.text
            assert inventory.json()["total"] == len(expected)
            assert {row["device_uuid"] for row in inventory.json()["items"]} == expected
            assert client.get("/api/device-management/groups/totals").json() == {
                "total": len(expected), "ungrouped": ungrouped,
            }
            groups = client.get("/api/device-management/groups")
            assert groups.status_code == 200, groups.text
            assert {row["name"] for row in groups.json() if row["name"].endswith(" Group")} == {f"{name} Group"}
            filtered = client.get("/api/device-management/devices", params={"search": name})
            assert filtered.status_code == 200, filtered.text
            assert filtered.json()["total"] == len(expected)
            assert client.get(f"/api/device-management/devices/{other_uuid}").status_code == 404

        activate("stage-a")
        a = add_device("Alpha", "192.0.2.31")
        add_group("Alpha Group", a)
        activate("stage-b")
        b = add_device("Bravo", "192.0.2.31")
        b2 = add_device("Bravo spare", "192.0.2.32")
        add_group("Bravo Group", b)
        assert a != b
        assert_inventory("Bravo", {b, b2}, a, ungrouped=1)

        activate("stage-a")
        assert_inventory("Alpha", {a}, b, ungrouped=0)
        details = client.get(f"/api/device-management/devices/{a}")
        assert details.status_code == 200, details.text
        assert details.json()["device"]["device_uuid"] == a


def test_ground_runtime_rebinds_across_site_switch_and_restart(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        site_service = client.app.state.site_application_service
        site_service.create_site("line-10", "十号线")
        site_service.create_site("line-12", "十二号线")

        for site_id in ("line-10", "line-12", "line-10"):
            activated = client.post(
                f"/api/v1/sites/{site_id}/activate",
                json={"confirmed": True},
            )
            assert activated.status_code == 200, activated.text
            assert client.get("/api/v1/sites/active").json()["site_id"] == site_id
            status = client.get("/api/rail-transit/ground-unattended/status")
            assert status.status_code == 200, status.text
            assert status.json()["site_id"] == site_id
            assert client.app.state.ground_unattended_application_service.site_id == site_id
            assert client.app.state.ground_unattended_repository.site_id == site_id

    with _client(tmp_path) as restarted:
        assert restarted.get("/api/v1/sites/active").json()["site_id"] == "line-10"
        status = restarted.get("/api/rail-transit/ground-unattended/status")
        assert status.status_code == 200, status.text
        assert status.json()["site_id"] == "line-10"
        assert restarted.app.state.ground_unattended_supervisor.site_id == "line-10"


def test_desktop_playback_remains_ready_across_site_rebind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    from time import monotonic, sleep

    from netconsole.backend import electron_runtime
    from netconsole.backend.api import main
    from netconsole.services.ground_unattended.heartbeat_supervisor import (
        HeartbeatSupervisor,
    )

    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    if sys.platform != "win32":
        # The unrelated bundled traffic tool has no Linux desktop build.
        monkeypatch.setattr(main, "find_iperf_tool", lambda _paths: None)

    def reject_collection(*_args: object, **_kwargs: object) -> None:
        pytest.fail("playback-only desktop rebind attempted to start collection")

    monkeypatch.setattr(main.GroundUnattendedSupervisor, "start", reject_collection)
    monkeypatch.setattr(HeartbeatSupervisor, "start", reject_collection)
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    app = electron_runtime.build_app(
        electron_runtime.ElectronRuntimeOptions(host="127.0.0.1", port=8123),
        TOKEN, paths=paths,
    )
    with TestClient(app, base_url="http://127.0.0.1", headers={"X-NetConsole-Session": TOKEN}) as client:
        site_service = app.state.site_application_service
        site_service.create_site("playback-a", "Playback A")
        site_service.create_site("playback-b", "Playback B")

        def assert_playback_ready() -> None:
            response = client.get("/api/health")
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["data_environment"] == "test"
            assert payload["production_write_allowed"] is False
            assert payload["unattended_status"] == "playback_only"
            assert payload["unattended_ready"] is True
            assert payload["unattended_error"] == ""

        deadline = monotonic() + 10
        while not client.get("/api/health").json()["runtime_services_ready"]:
            assert monotonic() < deadline, "desktop deferred startup did not finish"
            sleep(0.05)
        assert_playback_ready()
        for site_id in ("playback-a", "playback-b", "playback-a"):
            activated = client.post(f"/api/v1/sites/{site_id}/activate", json={"confirmed": True})
            assert activated.status_code == 200, activated.text
            assert client.get("/api/v1/sites/active").json()["site_id"] == site_id
            assert_playback_ready()


@pytest.mark.parametrize("failure", ["none", "old-stop", "old-quick-ping", "new-start", "new-stop", "restore-start"])
def test_desktop_ground_handoff_drains_old_workers_before_starting_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    from time import monotonic, sleep

    from netconsole.backend import electron_runtime
    from netconsole.backend.api import main
    from netconsole.services.ground_unattended.heartbeat_supervisor import (
        HeartbeatSupervisor,
    )
    from netconsole.services.ground_unattended.quick_ping import QuickPingService

    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "enabled")
    monkeypatch.setattr(main, "find_iperf_tool", lambda _paths: None)
    monkeypatch.setattr(main, "_DESKTOP_DEFERRED_RUNTIME_DELAY_SECONDS", 0)
    active: set[tuple[str, str]] = set()
    events: list[tuple[str, str, str]] = []
    ground_starts: list[object] = []
    overlaps: list[tuple[str, str]] = []
    armed = True

    def start(worker, kind: str) -> None:
        if any(site != worker.site_id for site, _ in active):
            overlaps.append((worker.site_id, kind))
        events.append(("start", worker.site_id, kind))
        active.add((worker.site_id, kind))
        if kind == "ground":
            ground_starts.append(worker)
            if worker.site_id == "handoff-b" and failure in {"new-start", "new-stop", "restore-start"}:
                raise RuntimeError("synthetic target Ground start failure")
            if failure == "restore-start" and worker.site_id == "demo" and len(ground_starts) > 1:
                raise RuntimeError("synthetic original Ground start failure")

    def close(worker, kind: str) -> None:
        site = worker.site_id
        events.append(("close", site, kind))
        if armed and kind == "ground" and (
            (site == "demo" and failure == "old-stop")
            or (site == "handoff-b" and failure == "new-stop")
        ):
            raise RuntimeError("synthetic drain failure")
        active.discard((site, kind))

    original_close = QuickPingService.close

    def close_quick_ping(service, **kwargs):
        if armed and failure == "old-quick-ping" and service.site_id == "demo":
            raise RuntimeError("synthetic Quick Ping child or Raw drain unconfirmed")
        return original_close(service, **kwargs)

    monkeypatch.setattr(QuickPingService, "close", close_quick_ping)
    monkeypatch.setattr(main.GroundUnattendedSupervisor, "start", lambda self: start(self, "ground"))
    monkeypatch.setattr(main.GroundUnattendedSupervisor, "close", lambda self, **_kw: close(self, "ground"))
    monkeypatch.setattr(HeartbeatSupervisor, "start", lambda self: start(self, "heartbeat"))
    monkeypatch.setattr(HeartbeatSupervisor, "close", lambda self, **_kw: close(self, "heartbeat"))
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    app = electron_runtime.build_app(
        electron_runtime.ElectronRuntimeOptions(host="127.0.0.1", port=8123),
        TOKEN, paths=paths,
    )
    with TestClient(app, base_url="http://127.0.0.1", headers={"X-NetConsole-Session": TOKEN}) as client:
        try:
            app.state.site_application_service.create_site("handoff-b", "Handoff B")
            deadline = monotonic() + 10
            while not client.get("/api/health").json()["runtime_services_ready"]:
                assert monotonic() < deadline, "desktop deferred startup did not finish"
                sleep(0.05)
            assert active == {("demo", "heartbeat"), ("demo", "ground")}
            original = ground_starts[-1]
            events.clear()
            response = client.post("/api/v1/sites/handoff-b/activate", json={"confirmed": True})
            health = client.get("/api/health").json()
            assert not overlaps, events
            if failure == "none":
                assert response.status_code == 200, response.text
                assert active == {("handoff-b", "ground"), ("handoff-b", "heartbeat")}
                assert health["active_site_id"] == "handoff-b" and health["unattended_ready"]
                assert events.index(("close", "demo", "ground")) < events.index(("start", "handoff-b", "heartbeat"))
            elif failure == "new-start":
                assert response.status_code == 409, response.text
                assert active == {("demo", "heartbeat"), ("demo", "ground")}
                assert health["active_site_id"] == "demo" and health["unattended_ready"]
                assert ground_starts[-1] is not original
            elif failure == "restore-start":
                assert response.status_code == 409, response.text
                assert "未确认恢复" in response.json()["detail"]["message"]
                assert health["active_site_id"] == "demo" and not health["unattended_ready"]
                assert health["unattended_error"] == "GROUND_SITE_RESTORE_START_FAILED"
                unavailable = client.get("/api/rail-transit/ground-unattended/status")
                assert unavailable.status_code == 503
                assert unavailable.json()["detail"]["code"] == "GROUND_SITE_RESTORE_START_FAILED"
                assert not active and len(ground_starts) == 3
            else:
                assert response.status_code == 409, response.text
                assert health["active_site_id"] == "demo" and not health["unattended_ready"]
                assert health["unattended_status"] == "failed"
                assert "未确认恢复" in response.json()["detail"]["message"]
                unavailable = client.get("/api/rail-transit/ground-unattended/status")
                assert unavailable.status_code == 503
                assert unavailable.json()["detail"]["code"] == "GROUND_SITE_HANDOFF_BLOCKED"
                before_retry = list(events)
                retried = client.post("/api/v1/sites/handoff-b/activate", json={"confirmed": True})
                assert retried.status_code == 409
                assert events == before_retry
                if failure in {"old-stop", "old-quick-ping"}:
                    assert not any(action == "start" for action, _, _ in events), events
                else:
                    assert sum(worker.site_id == "demo" for worker in ground_starts) == 1
        finally:
            armed = False


@pytest.mark.parametrize("during_startup", [False, True])
def test_desktop_site_rebind_fences_ground_before_auxiliary_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, during_startup: bool,
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic, sleep

    from fastapi import HTTPException

    from netconsole.backend import electron_runtime
    from netconsole.backend.api import main
    from netconsole.services.ground_unattended.heartbeat_supervisor import (
        HeartbeatSupervisor,
    )

    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "enabled")
    monkeypatch.setattr(main, "find_iperf_tool", lambda _paths: None)
    monkeypatch.setattr(main, "_DESKTOP_DEFERRED_RUNTIME_DELAY_SECONDS", 0)
    entered, release, rebind_entered, release_rebind = Event(), Event(), Event(), Event()
    events: list[tuple[str, str]] = []
    writes: list[str] = []

    def start_heartbeat(worker) -> None:
        events.append(("heartbeat-start", worker.site_id))
        if during_startup and worker.site_id == "demo":
            entered.set()
            assert release.wait(10), "test did not release initial Ground startup"

    def intercept_start_now(service, site_id, *_args, **_kwargs) -> None:
        writes.append(site_id)
        raise HTTPException(status_code=400, detail="synthetic write reached old Ground service")

    monkeypatch.setattr(HeartbeatSupervisor, "start", start_heartbeat)
    monkeypatch.setattr(HeartbeatSupervisor, "close", lambda self, **_: events.append(("heartbeat-stop", self.site_id)))
    monkeypatch.setattr(main.GroundUnattendedSupervisor, "start", lambda self: events.append(("ground-start", self.site_id)))
    monkeypatch.setattr(main.GroundUnattendedSupervisor, "close", lambda self, **_: events.append(("ground-stop", self.site_id)))
    monkeypatch.setattr(main.GroundUnattendedApplicationService, "start_now", intercept_start_now)
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    app = electron_runtime.build_app(
        electron_runtime.ElectronRuntimeOptions(host="127.0.0.1", port=8123),
        TOKEN, paths=paths,
    )
    with (
        TestClient(app, base_url="http://127.0.0.1", headers={"X-NetConsole-Session": TOKEN}) as client,
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        site_service = app.state.site_application_service
        site_service.create_site("concurrent-b", "Concurrent B")
        # Block the first auxiliary binding after the persisted site pointer
        # changes, before Ground begins to drain.
        task_service = app.state.task_service
        original = task_service.rebind_site

        def pause_auxiliary_binding(target: str) -> None:
            if target == "concurrent-b":
                rebind_entered.set()
                assert release_rebind.wait(10), "test did not release auxiliary rebind"
            original(target)

        monkeypatch.setattr(task_service, "rebind_site", pause_auxiliary_binding)
        try:
            if during_startup:
                assert entered.wait(10)
            else:
                deadline = monotonic() + 10
                while not client.get("/api/health").json()["runtime_services_ready"]:
                    assert monotonic() < deadline
                    sleep(0.05)
            pending = executor.submit(client.post, "/api/v1/sites/concurrent-b/activate", json={"confirmed": True})
            assert rebind_entered.wait(10)
            assert client.get("/api/v1/sites/active").json()["site_id"] == "concurrent-b"
            health = client.get("/api/health").json()
            assert health["unattended_status"] == "switching" and not health["unattended_ready"]
            prefix = "/api/rail-transit/ground-unattended"
            reading = client.get(f"{prefix}/status")
            writing = client.post(f"{prefix}/start")
            assert reading.status_code == 503, reading.text
            assert reading.json()["detail"]["code"] == "GROUND_SITE_SWITCHING"
            assert writing.status_code == 503, writing.text
            assert not writes
            assert ("ground-start", "concurrent-b") not in events
            release.set()
            release_rebind.set()
            response = pending.result(timeout=10)
            assert response.status_code == 200, response.text
            assert events.index(("ground-stop", "demo")) < events.index(("heartbeat-start", "concurrent-b"))
            restored = client.get(f"{prefix}/status")
            assert restored.status_code == 200, restored.text
            assert restored.json()["site_id"] == "concurrent-b"
        finally:
            release.set()
            release_rebind.set()


def test_site_export_freezes_requested_stable_context_before_worker_start(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path)
    paths = client.app.state.paths
    legacy_name = "宁波地铁12号线"
    paths.ensure_site_dirs(legacy_name)
    Database(paths.site_db_path(legacy_name)).initialize()
    SiteRegistryRepository(paths).register(
        SiteRecord("legacy-line-12", legacy_name, paths.sites_dir / legacy_name)
    )
    legacy = next(
        item for item in client.get("/api/v1/sites").json()
        if item["display_name"] == legacy_name
    )
    captured: list[object] = []

    def capture(job: object, **_kwargs: object) -> str:
        captured.append(job)
        return str(getattr(job, "job_id"))

    client.app.state.site_process_adapter.start_job = capture
    response = client.post(
        f"/api/v1/sites/{legacy['site_id']}/export",
        json={
            "destination_path": str(tmp_path / "user selected" / "宁波轻量.zip"),
            "package_type": "lightweight",
        },
    )

    assert response.status_code == 202, response.text
    assert len(captured) == 1
    params = dict(getattr(captured[0], "params"))
    assert params["site_id"] == legacy["site_id"]
    assert params["site_name"] == legacy_name
    assert params["site_directory_name"] == legacy_name
    assert params["site_display_name"] == legacy_name
    assert params["site_storage_key"] == f"sites/{legacy_name}"
    assert params["data_root"] == str(paths.data_root)
    assert params["app_root"] == str(paths.app_root)


def test_batch_lightweight_export_requires_desktop_session_and_preserves_explicit_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from fastapi import HTTPException

    from netconsole.backend.api import site_storage_router
    from netconsole.models.api.site_storage import SiteBatchLightweightExportRequest, SiteTaskResponse

    unauthenticated = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(runtime_mode=RuntimeMode.DESKTOP)),
        url=SimpleNamespace(hostname="127.0.0.1"),
        state=SimpleNamespace(desktop_session_authenticated=False),
    )
    with pytest.raises(HTTPException) as denied:
        site_storage_router._desktop(unauthenticated)
    assert denied.value.status_code == 401

    scoped: list[str] = []
    submitted: list[tuple[str, dict[str, object]]] = []

    class FakeSites:
        def get_site(self, site_id: str) -> dict[str, str]:
            assert site_id in {"demo", "site-one"}
            scoped.append(f"get:{site_id}")
            return {"site_id": site_id}

        def ensure_no_active_tasks(self, site_id: str) -> None:
            scoped.append(f"tasks:{site_id}")

    monkeypatch.setattr(site_storage_router, "_sites", lambda *_args: FakeSites())

    def submit(_request, task_type: str, params: dict[str, object]):
        submitted.append((task_type, params))
        return SiteTaskResponse(task_id="batch-task", task_type=task_type)

    monkeypatch.setattr(site_storage_router, "_submit", submit)
    payload = {
        "destination_path": str(tmp_path / "exports" / "selected.zip"),
        "site_ids": ["demo", "site-one"],
        "table_preferences": {"rail.trackside-ap-business.table.main": {"order": ["site"]}},
    }
    with pytest.raises(HTTPException) as duplicate:
        site_storage_router.export_lightweight_bundle(None, SiteBatchLightweightExportRequest(
            **{**payload, "site_ids": ["demo", "demo"]},
        ))
    assert duplicate.value.status_code == 422
    with pytest.raises(HTTPException) as excessive_preferences:
        site_storage_router.export_lightweight_bundle(None, SiteBatchLightweightExportRequest(
            **{**payload, "table_preferences": {"too-big": "x" * (256 * 1024 + 1)}},
        ))
    assert excessive_preferences.value.status_code == 422
    accepted = site_storage_router.export_lightweight_bundle(None, SiteBatchLightweightExportRequest(**payload))
    assert accepted.task_type == "site_batch_lightweight_export"
    assert scoped == ["get:demo", "tasks:demo", "get:site-one", "tasks:site-one"]
    assert submitted == [("site_batch_lightweight_export", {
        "site_ids": ["demo", "site-one"],
        "destination_path": payload["destination_path"],
        "table_preferences": payload["table_preferences"],
    })]
    assert "token" not in json.dumps(submitted)


def test_batch_lightweight_export_submits_named_task(tmp_path: Path) -> None:
    client = _client(tmp_path)
    captured: list[object] = []

    def capture(job: object, **_kwargs: object) -> str:
        captured.append(job)
        return str(getattr(job, "job_id"))

    client.app.state.site_process_adapter.start_job = capture
    response = client.post(
        "/api/v1/sites/export-lightweight-bundle/v2",
        json={
            "destination_path": str(tmp_path / "exports" / "demo-bundle.zip"),
            "site_ids": ["demo"],
            "table_preferences": {},
        },
    )

    assert response.status_code == 202, response.text
    assert len(captured) == 1
    job = captured[0]
    assert getattr(job, "task_type") == "site_batch_lightweight_export"
    assert getattr(job, "params")["task_name"] == "批量导出轻量包"


def test_task_result_storage_diagnostics_defaults_off_and_exposes_no_payload(
    tmp_path: Path,
) -> None:
    response = _client(tmp_path).get("/api/v1/sites/demo/task-result-storage")
    payload = response.json()

    assert response.status_code == 200, response.text
    assert payload == {
        "schema_version": 5,
        "task_result_storage_state": "RESULT_REF_AUTHORITY",
        "persisted_rollout_state": "RESULT_REF_AUTHORITY",
        "revision": 1,
        "updated_at": payload["updated_at"],
        "task_results_rows": 0,
        "persisted_dual_write_active": False,
        "persisted_ref_authority_active": True,
        "runtime_write_state": "RESULT_REF_AUTHORITY",
        "runtime_dual_write_active": False,
        "runtime_ref_authority_active": True,
        "dual_write_active": False,
        "ref_authority_active": True,
    }
    assert str(payload["updated_at"])


def test_site_info_patch_updates_summary_and_rejects_duplicate_name(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path)
    for site_id, name in (("line-1", "一号线"), ("line-2", "二号线")):
        response = client.post(
            "/api/v1/sites", json={"site_id": site_id, "display_name": name}
        )
        assert response.status_code == 201, response.text

    updated = client.patch(
        "/api/v1/sites/line-1",
        json={
            "display_name": " 杭州地铁10号线 ",
            "line_name": "杭州地铁10号线",
            "project_type": "PIS车地无线系统",
        },
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["display_name"] == "杭州地铁10号线"
    assert updated.json()["line_name"] == "杭州地铁10号线"
    assert updated.json()["project_type"] == "PIS车地无线系统"
    conflict = client.patch(
        "/api/v1/sites/line-2",
        json={
            "display_name": "杭州地铁10号线",
            "line_name": None,
            "project_type": None,
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "SITE_NAME_CONFLICT"


def test_site_trash_requires_exact_name_and_rejects_current_demo_and_tasks(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path)
    created = client.post(
        "/api/v1/sites", json={"site_id": "line-1", "display_name": "一号线"}
    )
    assert created.status_code == 201, created.text

    mismatch = client.post(
        "/api/v1/sites/line-1/trash",
        json={"confirm_display_name": " 一号线 "},
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["detail"]["code"] == "SITE_TRASH_CONFIRMATION_MISMATCH"

    demo = client.post(
        "/api/v1/sites/demo/trash", json={"confirm_display_name": "演示局点"}
    )
    assert demo.status_code == 409
    assert demo.json()["detail"]["code"] in {"SITE_TRASH_CURRENT", "SITE_TRASH_DEMO"}

    client.app.state.task_service.create_external_task(
        task_id="running-trash-task",
        task_type="site_export",
        task_name="导出局点",
        source="external",
        site_name="line-1",
    )
    blocked = client.post(
        "/api/v1/sites/line-1/trash", json={"confirm_display_name": "一号线"}
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "SITE_HAS_ACTIVE_TASKS"


def test_site_trash_allows_non_current_demo_with_exact_confirmation_in_production(tmp_path: Path) -> None:
    client = _client(tmp_path, production=True)
    created = client.post(
        "/api/v1/sites",
        json={
            "site_id": "line-1",
            "display_name": "一号线",
            "activate": False,
            "authorization_token": "SITE_CREATE_AUTHORIZED",
        },
    )
    assert created.status_code == 201, created.text
    activated = client.post(
        "/api/v1/sites/line-1/activate",
        json={"confirmed": True, "authorization_token": "SITE_ACTIVATE_AUTHORIZED"},
    )
    assert activated.status_code == 200, activated.text

    blocked = client.post(
        "/api/v1/sites/demo/trash",
        json={"confirm_display_name": "演示局点"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "SITE_OPERATION_AUTHORIZATION_REQUIRED"

    deleted = client.post(
        "/api/v1/sites/demo/trash",
        json={
            "confirm_display_name": "演示局点",
            "authorization_token": "SITE_TRASH_AUTHORIZED",
        },
    )

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["recoverable"] is True
    assert all(item["site_id"] != "demo" for item in client.get("/api/v1/sites").json())


def test_site_trash_moves_non_current_site_and_refreshes_list(tmp_path: Path) -> None:
    client = _client(tmp_path)
    display_name = "长" * 65
    created = client.post(
        "/api/v1/sites", json={"site_id": "line-1", "display_name": display_name}
    )
    source = Path(created.json()["path"])

    trashed = client.post(
        "/api/v1/sites/line-1/trash", json={"confirm_display_name": display_name}
    )

    assert trashed.status_code == 200, trashed.text
    assert trashed.json()["recoverable"] is True
    assert not source.exists()
    assert trashed.json()["trash_path"].startswith(".trash/")
    assert all(
        item["site_id"] != "line-1" for item in client.get("/api/v1/sites").json()
    )


def test_legacy_chinese_site_is_listed_and_activated_by_stable_id(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path)
    paths = client.app.state.paths
    legacy_name = "宁波地铁12号线"
    paths.ensure_site_dirs(legacy_name)
    Database(paths.site_db_path(legacy_name)).initialize()
    SiteRegistryRepository(paths).register(
        SiteRecord("legacy-line-12", legacy_name, paths.sites_dir / legacy_name)
    )

    listed = client.get("/api/v1/sites")

    assert listed.status_code == 200, listed.text
    legacy = next(item for item in listed.json() if item["display_name"] == legacy_name)
    assert legacy["site_id"].startswith("legacy-")

    activated = client.post(
        f"/api/v1/sites/{legacy['site_id']}/activate", json={"confirmed": True}
    )

    assert activated.status_code == 200, activated.text
    assert activated.json()["site_id"] == legacy["site_id"]


def test_site_switch_is_blocked_by_active_task(tmp_path: Path) -> None:
    client = _client(tmp_path)
    client.post(
        "/api/v1/sites", json={"site_id": "line-12", "display_name": "十二号线"}
    )
    client.app.state.task_service.create_external_task(
        task_id="running-task",
        task_type="test",
        task_name="运行任务",
        source="external",
        site_name="line-12",
    )

    response = client.post("/api/v1/sites/line-12/activate/preflight")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "SITE_HAS_ACTIVE_TASKS"
    blocking = response.json()["detail"]["details"]["blocking_tasks"]
    assert blocking[0] == {
        "task_id": "running-task",
        "task_type": "test",
        "task_name": "运行任务",
        "status": "PENDING",
        "created_at": blocking[0]["created_at"],
        "updated_at": blocking[0]["updated_at"],
        "blocking_reason": "任务状态为 PENDING，任务宿主仍可能继续执行",
        "recoverable": False,
        "stale": False,
    }

    activation = client.post("/api/v1/sites/line-12/activate", json={"confirmed": True})
    assert activation.status_code == 409
    assert activation.json()["detail"]["code"] == "SITE_HAS_ACTIVE_TASKS"


def test_terminal_task_history_does_not_block_site_switch(tmp_path: Path) -> None:
    client = _client(tmp_path)
    client.post(
        "/api/v1/sites", json={"site_id": "line-12", "display_name": "十二号线"}
    )
    repository = client.app.state.task_service.repository("line-12")
    now = utc_now_iso()
    for status in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
        repository.save(
            TaskSnapshot(
                task_id=f"history-{status.value.lower()}",
                task_type="test",
                task_name="历史任务",
                status=status,
                created_time=now,
                updated_time=now,
                source="local",
                site_name="line-12",
            )
        )

    response = client.post("/api/v1/sites/line-12/activate", json={"confirmed": True})

    assert response.status_code == 200, response.text
    assert client.get("/api/v1/sites/active").json()["site_id"] == "line-12"


def test_site_preflight_does_not_create_missing_task_database(tmp_path: Path) -> None:
    client = _client(tmp_path)
    client.post(
        "/api/v1/sites", json={"site_id": "line-12", "display_name": "十二号线"}
    )
    tasks_db = client.app.state.paths.site_tasks_db_path("line-12")
    assert not tasks_db.exists()

    response = client.post("/api/v1/sites/line-12/activate/preflight")

    assert response.status_code == 200, response.text
    assert not tasks_db.exists()


def test_dead_local_task_is_reconciled_before_site_switch(tmp_path: Path) -> None:
    client = _client(tmp_path)
    client.post(
        "/api/v1/sites", json={"site_id": "line-12", "display_name": "十二号线"}
    )
    repository = client.app.state.task_service.repository("line-12")
    now = utc_now_iso()
    repository.save(
        TaskSnapshot(
            task_id="stale-running",
            task_type="test",
            task_name="残留任务",
            status=TaskState.RUNNING,
            created_time=now,
            updated_time=now,
            source="local",
            owner_pid=999999,
            site_name="line-12",
        )
    )

    response = client.post("/api/v1/sites/line-12/activate", json={"confirmed": True})

    assert response.status_code == 200, response.text
    restored = repository.get("stale-running")
    assert restored is not None and restored.status is TaskState.FAILED


def test_unhosted_pending_task_is_reconciled_before_site_switch(tmp_path: Path) -> None:
    client = _client(tmp_path)
    client.post(
        "/api/v1/sites", json={"site_id": "line-12", "display_name": "十二号线"}
    )
    repository = client.app.state.task_service.repository("line-12")
    now = utc_now_iso()
    repository.save(
        TaskSnapshot(
            task_id="stale-pending",
            task_type="test",
            task_name="未启动残留任务",
            status=TaskState.PENDING,
            created_time=now,
            updated_time=now,
            source="local",
            owner_pid=0,
            site_name="line-12",
        )
    )

    response = client.post("/api/v1/sites/line-12/activate", json={"confirmed": True})

    assert response.status_code == 200, response.text
    restored = repository.get("stale-pending")
    assert restored is not None and restored.status is TaskState.FAILED


def test_active_task_in_current_site_blocks_switch(tmp_path: Path) -> None:
    client = _client(tmp_path)
    client.post(
        "/api/v1/sites", json={"site_id": "line-12", "display_name": "十二号线"}
    )
    client.app.state.task_service.create_external_task(
        task_id="current-site-task",
        task_type="test",
        task_name="当前局点任务",
        source="external",
        site_name="demo",
    )

    response = client.post("/api/v1/sites/line-12/activate", json={"confirmed": True})

    assert response.status_code == 409
    tasks = response.json()["detail"]["details"]["blocking_tasks"]
    assert [item["task_id"] for item in tasks] == ["current-site-task"]


def test_data_root_validation_returns_safe_error_and_snapshot(tmp_path: Path) -> None:
    client = _client(tmp_path)
    snapshot = client.get("/api/v1/storage/data-root")
    assert snapshot.status_code == 200
    assert snapshot.json()["active_site_id"]

    unsafe = client.post(
        "/api/v1/storage/data-root/validate",
        json={"path": str(tmp_path / "app" / "nested")},
    )
    assert unsafe.status_code == 422
    assert unsafe.json()["detail"]["code"] == "DATA_ROOT_UNSAFE_LOCATION"


def test_site_package_inspect_does_not_write_on_invalid_package(tmp_path: Path) -> None:
    client = _client(tmp_path)
    package = tmp_path / "invalid.ncsite"
    package.write_bytes(b"not a zip")

    response = client.post(
        "/api/v1/sites/import/inspect", json={"package_path": str(package)}
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "SITE_IMPORT_INVALID_PACKAGE"


def test_full_package_export_requires_no_password_or_sensitive_bootstrap(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path)
    captured: list[tuple[object, dict[str, object]]] = []

    def capture(job: object, **kwargs: object) -> str:
        captured.append((job, kwargs))
        return str(getattr(job, "job_id"))

    client.app.state.site_process_adapter.start_job = capture
    response = client.post(
        "/api/v1/sites/demo/export",
        json={
            "destination_path": str(tmp_path / "full.ncsite"),
            "package_type": "full_migration",
        },
    )

    assert response.status_code == 202, response.text
    job, kwargs = captured[0]
    serialized = str(getattr(job, "to_dict")())
    assert "migration_password" not in serialized
    assert "credential_policy" not in serialized
    assert kwargs == {}


@pytest.mark.parametrize(
    ("package_type", "suffix"),
    [("full_migration", ".ncsite"), ("lightweight", ".zip")],
)
def test_site_package_inspect_and_import_share_the_same_api_entry(
    tmp_path: Path,
    package_type: str,
    suffix: str,
) -> None:
    client = _client(tmp_path)
    package = tmp_path / f"site{suffix}"
    SitePackageService(
        client.app.state.paths,
        client.app.state.site_application_service,
    ).export_site("demo", package, package_type=package_type)

    inspected = client.post(
        "/api/v1/sites/import/inspect",
        json={"package_path": str(package)},
    )

    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["encrypted"] is False
    assert inspected.json()["contains_credentials"] is True
    if package_type == "lightweight":
        assert inspected.json()["ap_design_engineering"]["schema_version"] == 3
    assert inspected.json()["package_type"] == package_type
    assert inspected.json()["package_profile"] == (
        "full" if package_type == "full_migration" else "lightweight"
    )

    captured: list[tuple[object, dict[str, object]]] = []

    def capture(job: object, **kwargs: object) -> str:
        captured.append((job, kwargs))
        return str(getattr(job, "job_id"))

    client.app.state.site_process_adapter.start_job = capture
    submitted = client.post(
        "/api/v1/sites/import",
        json={
            "package_path": str(package),
            "site_id": f"restored-demo-{package_type}",
            "display_name": f"恢复演示局点-{package_type}",
        },
    )

    assert submitted.status_code == 202, submitted.text
    job, kwargs = captured[0]
    serialized = str(getattr(job, "to_dict")())
    assert "migration_password" not in serialized
    assert "credential_policy" not in serialized
    assert kwargs == {}


def test_site_storage_contract_is_in_openapi(tmp_path: Path) -> None:
    client = _client(tmp_path)
    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    paths = schema.json()["paths"]
    assert "/api/v1/sites" in paths
    assert "/api/v1/storage/data-root/migrate" in paths
    assert "/api/v1/sites/{site_id}/audit" in paths
    assert "/api/v1/sites/{site_id}/cleanup/prepare" in paths
    assert "/api/v1/sites/{site_id}/retention/scan" in paths
    assert "/api/v1/sites/{site_id}/retention/latest" in paths
    assert "/api/v1/sites/{site_id}/retention/apply" in paths
    assert "/api/v1/sites/recycle/{cleanup_token}/restore" in paths
    assert "site-and-storage" in paths["/api/v1/sites"]["get"]["tags"]


def test_site_audit_and_cleanup_prepare_are_redacted(tmp_path: Path) -> None:
    client = _client(tmp_path)
    paths = client.app.state.paths
    SiteAuditService(paths).audit_all(site_id="demo")

    audit = client.get("/api/v1/sites/demo/audit/latest")
    plan = client.post("/api/v1/sites/demo/cleanup/prepare")

    assert audit.status_code == 200, audit.text
    assert "physical_path" not in audit.json()
    assert "file_manifest" not in audit.json()
    assert "manifest_path" not in audit.json()
    assert str(paths.data_root) not in audit.text
    assert plan.status_code == 200, plan.text
    assert set(plan.json()) == {
        "cleanup_token",
        "site_id",
        "classification",
        "blocking_reasons",
        "recoverable",
        "can_delete",
    }


def test_latest_modified_at_skips_file_removed_during_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    existing = tmp_path / "existing.db"
    existing.touch()
    vanished = tmp_path / "agents.db-shm"
    original_stat = Path.stat

    def stat(path: Path, *args: object, **kwargs: object) -> object:
        if path == vanished:
            raise FileNotFoundError(path)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    assert _latest_modified_at([vanished, existing])


def test_cleanup_api_requires_audit_and_explicit_confirmation(tmp_path: Path) -> None:
    client = _client(tmp_path)
    paths = client.app.state.paths
    shell = paths.ensure_site_dirs("legacy-shell")
    Database(shell / "db" / "devices.db").initialize()
    SiteRegistryRepository(paths).register(
        SiteRecord("legacy-shell-id", "Legacy 空壳", shell)
    )

    missing = client.post("/api/v1/sites/legacy-shell-id/cleanup/prepare")
    assert missing.status_code == 422
    assert missing.json()["detail"]["code"] == "SITE_AUDIT_REQUIRED"

    SiteAuditService(paths).audit_all(site_id="legacy-shell-id")
    prepared = client.post("/api/v1/sites/legacy-shell-id/cleanup/prepare")
    assert prepared.status_code == 200, prepared.text
    token = prepared.json()["cleanup_token"]
    rejected = client.post(
        "/api/v1/sites/legacy-shell-id/cleanup/apply",
        json={"cleanup_token": token, "confirmed": False},
    )
    assert rejected.status_code == 422


def test_retention_scan_and_apply_use_server_owned_candidates(tmp_path: Path) -> None:
    client = _client(tmp_path)
    paths = client.app.state.paths
    report = client.app.state.site_retention_service.scan("demo")

    latest = client.get("/api/v1/sites/demo/retention/latest")
    assert latest.status_code == 200, latest.text
    assert latest.json()["scan_token"] == report["scan_token"]
    assert all(
        set(item).issuperset(
            {
                "candidate_id",
                "category",
                "relative_path",
                "recommended_action",
                "safe",
            }
        )
        for item in latest.json()["candidates"]
    )
    assert str(paths.data_root) not in latest.text

    rejected = client.post(
        "/api/v1/sites/demo/retention/apply",
        json={
            "scan_token": report["scan_token"],
            "candidate_ids": ["not-a-server-candidate"],
            "confirmed": False,
        },
    )
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "SITE_RETENTION_CONFIRMATION_REQUIRED"


def test_retention_scan_submits_site_scoped_job(tmp_path: Path) -> None:
    client = _client(tmp_path)
    captured: list[object] = []

    def capture(job: object, **_kwargs: object) -> str:
        captured.append(job)
        return str(getattr(job, "job_id"))

    client.app.state.site_process_adapter.start_job = capture
    response = client.post("/api/v1/sites/demo/retention/scan")

    assert response.status_code == 202, response.text
    job = captured[0]
    payload = getattr(job, "to_dict")()
    assert payload["task_type"] == "site_retention_scan"
    assert payload["params"]["resource_keys"] == ["site-database-maintenance:demo"]
    assert "path" not in payload["params"]


def test_demo_rebuild_rejects_user_data_bypass(tmp_path: Path) -> None:
    client = _client(tmp_path)
    response = client.post(
        "/api/v1/sites/demo/rebuild", json={"confirmed": True, "allow_user_data": True}
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "DEMO_USER_DATA_EXPORT_REQUIRED"


def test_isolated_storage_is_read_only_and_redacted(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    client = _client(tmp_path)

    listed = client.get("/api/v1/sites")
    active = client.get("/api/v1/sites/active")
    snapshot = client.get("/api/v1/storage/data-root")

    assert listed.status_code == 200
    assert all("path" not in item for item in listed.json())
    assert active.status_code == 200
    assert "path" not in active.json()
    assert snapshot.status_code == 200
    assert snapshot.json() == {
        "data_root": "<temporary>",
        "default_data_root": "<unavailable>",
        "site_count": 1,
        "active_site_id": "demo",
        "storage_mode": "isolated_test",
        "data_root_kind": "temporary",
        "persistent": False,
    }

    writes = (
        ("/api/v1/sites", {"site_id": "line-12", "display_name": "十二号线"}),
        ("/api/v1/sites/demo/activate", {"confirmed": True}),
        ("/api/v1/sites/demo/migrate", {"path": str(tmp_path / "target")}),
        (
            "/api/v1/sites/demo/export",
            {"destination_path": str(tmp_path / "site.ncsite")},
        ),
        (
            "/api/v1/sites/import/inspect",
            {"package_path": str(tmp_path / "site.ncsite")},
        ),
        ("/api/v1/sites/import", {"package_path": str(tmp_path / "site.ncsite")}),
        ("/api/v1/sites/demo/audit", {}),
        ("/api/v1/sites/demo/cleanup/prepare", {}),
        ("/api/v1/sites/demo/retention/scan", {}),
        (
            "/api/v1/sites/demo/retention/apply",
            {
                "scan_token": "0" * 64,
                "candidate_ids": ["candidate"],
                "confirmed": True,
            },
        ),
        ("/api/v1/sites/demo/rebuild", {"confirmed": True}),
        ("/api/v1/sites/recycle/1234567890abcdef/restore", {"confirmed": True}),
        ("/api/v1/storage/data-root/validate", {"path": str(tmp_path / "target")}),
        (
            "/api/v1/storage/data-root/migration-plan",
            {"path": str(tmp_path / "target")},
        ),
        ("/api/v1/storage/data-root/migrate", {"path": str(tmp_path / "target")}),
    )
    for path, payload in writes:
        response = client.post(path, json=payload)
        assert response.status_code == 403, (path, response.text)


def test_site_storage_tasks_are_visible_as_cancellable_in_job_center(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path)
    client.app.state.task_service.create_external_task(
        task_id="site-export-task",
        task_type="site_export",
        task_name="导出局点",
        source="local",
        owner="site-storage",
        site_name="demo",
    )

    task = client.get("/api/job-center/tasks/site-export-task")

    assert task.status_code == 200
    assert task.json()["cancellable"] is True


def test_site_cleanup_commit_tasks_are_not_cancellable(tmp_path: Path) -> None:
    client = _client(tmp_path)
    client.app.state.task_service.create_external_task(
        task_id="site-cleanup-task",
        task_type="site_cleanup_apply",
        task_name="安全清理局点",
        source="local",
        owner="site-storage",
        site_name="demo",
    )

    task = client.get("/api/job-center/tasks/site-cleanup-task")

    assert task.status_code == 200
    assert task.json()["cancellable"] is False
    assert "不可停止" in task.json()["cancel_reason"]


def test_site_retention_apply_task_is_not_cancellable(tmp_path: Path) -> None:
    client = _client(tmp_path)
    client.app.state.task_service.create_external_task(
        task_id="site-retention-task",
        task_type="site_retention_apply",
        task_name="执行局点数据清理",
        source="local",
        owner="site-storage",
        site_name="demo",
    )

    task = client.get("/api/job-center/tasks/site-retention-task")

    assert task.status_code == 200
    assert task.json()["cancellable"] is False
    assert "不可停止" in task.json()["cancel_reason"]
