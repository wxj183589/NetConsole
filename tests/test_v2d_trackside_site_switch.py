"""Actual hot site activation and scoped Trackside/Ground reads on two TEST sites."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event, current_thread

import pytest

from netconsole.core.database import Database
from netconsole.models.device import Device
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from tests.test_site_storage_api import _client

TRACKSIDE = "/api/rail-transit/trackside-ap-business"
GROUND_STATUS = "/api/rail-transit/ground-unattended/status"
SHARED_SWITCH = "283627f6-4ad9-4fd6-b15f-2fb33a702359"


def _seed_switch(paths, site: str, name: str) -> None:
    database = Database(paths.site_db_path(site))
    groups = DeviceGroupRepository(database, site)
    group = next((group for group in groups.list() if group.name == "车站"), None) or groups.create("车站")
    device = DeviceRepository(database).create(
        Device(
            device_uuid=SHARED_SWITCH, name=name, station=f"Station-{name}", group_id=group.id,
            device_type="SW", device_vendor="H3C", project_phase="phase_1",
            work_scope_status="included", primary_address="198.51.100.244",
        )
    )
    DeviceFactRepository(database).replace_device_interfaces(str(device.device_uuid), [{
        "interface_name": "XGE1/0/1", "description": f"Trackside AP {name}", "link_status": "UP",
        "port_status": "access", "pvid": "921",
    }])


def test_trackside_pinned_http_read_retires_and_ground_generations_close(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "persistent")
    # The Desktop activation route is authentic; the unrelated packaged
    # Windows-only iperf locator has no cloud Linux executable.
    monkeypatch.setattr("netconsole.backend.api.main.find_iperf_tool", lambda *_: None)
    revisions = set()

    with _client(tmp_path) as client:
        app = client.app
        paths = app.state.paths
        assert client.get("/api/v1/sites/active").json()["site_id"] == "demo"
        assert client.post("/api/v1/sites", json={
            "site_id": "line-b", "display_name": "TEST B", "activate": False,
        }).status_code == 201
        _seed_switch(paths, "demo", "Alpha")
        _seed_switch(paths, "line-b", "Bravo")

        service = app.state.trackside_ap_business_query_service
        list_rows = service.list_rows
        reading = Event()
        release = Event()
        finished = Event()
        seen = []

        def read(site, **kwargs):
            result = list_rows(site, **kwargs)
            seen.append((site, sum(row.switch_device_uuid == SHARED_SWITCH for row in result.items)))
            if site == "demo" and not reading.is_set():
                reading.set()  # Repository read completed; hold the HTTP result only.
                try:
                    assert release.wait(8)
                finally:
                    finished.set()
            return result

        monkeypatch.setattr(service, "list_rows", read)

        closed = []
        visited = []

        def switch(target: str) -> None:
            old_ground = app.state.ground_unattended_supervisor
            old_application = app.state.ground_unattended_application_service
            quick_close = old_application.quick_ping.close
            with monkeypatch.context() as context:
                def close_quick_ping():
                    closed.append(old_application.site_id)
                    return quick_close()

                context.setattr(old_application.quick_ping, "close", close_quick_ping)
                # Only a harmless queued callback and its actual worker thread;
                # never start a protocol receiver, fping or a device collection.
                worker = old_ground._config_executor.submit(current_thread).result(timeout=3)
                assert worker.is_alive()
                preflight = client.post(f"/api/v1/sites/{target}/activate/preflight")
                assert preflight.status_code == 200 and preflight.json()["ready"], preflight.text
                activated = client.post(f"/api/v1/sites/{target}/activate", json={"confirmed": True})
                assert activated.status_code == 200, activated.text
            result = activated.json()
            assert result["site_id"] == target and result["restart_required"] is False
            assert result["runtime_revision"] not in revisions
            revisions.add(result["runtime_revision"])
            assert not worker.is_alive()
            assert not old_ground.running
            assert not old_ground.heartbeat.running
            assert not old_ground.syslog_receiver.running
            for executor in (old_ground._config_executor, old_ground._ac_basic_executor, old_ground._arp_executor):
                with pytest.raises(RuntimeError, match="shutdown"):
                    executor.submit(lambda: None)
            current = app.state.ground_unattended_supervisor
            assert current is not old_ground and current not in visited
            visited.append(old_ground)
            assert current.site_id == target and not current.running
            assert not current.heartbeat.running and not current.syslog_receiver.running
            assert client.get("/api/v1/sites/active").json()["site_id"] == target
            status = client.get(GROUND_STATUS)
            assert status.status_code == 200, status.text
            assert status.json()["site_id"] == target

        def rows(site, name):
            response = client.get(f"{TRACKSIDE}/rows", params={"expected_site": site})
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["site_id"] == site
            same_identity = [row for row in data["items"] if row["switch_device_uuid"] == SHARED_SWITCH]
            assert len(same_identity) == 1, data
            row = same_identity[0]
            assert row["device_name"] == name
            assert row["description"] == f"Trackside AP {name}"

        watched = ("/rows", "/plan/online-status")
        with ThreadPoolExecutor(max_workers=1) as requester:
            pending = requester.submit(client.get, f"{TRACKSIDE}/rows", params={"expected_site": "demo"})
            try:
                assert reading.wait(5)
                switch("line-b")
                assert not pending.done()
                for route in watched:
                    mismatch = client.get(f"{TRACKSIDE}{route}", params={"expected_site": "demo"})
                    assert mismatch.status_code == 409, mismatch.text
                    assert "TRACKSIDE_AP_SITE_CHANGED" in mismatch.text
                # Mismatched request never reached the SQLite-backed query.
                assert seen == [("demo", 1)]
                rows("line-b", "Bravo")
            finally:
                release.set()
            rejected = pending.result(timeout=8)
            assert finished.is_set() and rejected.status_code == 409, rejected.text
            assert "TRACKSIDE_AP_SITE_CHANGED" in rejected.text
        for target, name in (("demo", "Alpha"), ("line-b", "Bravo"), ("demo", "Alpha")):
            switch(target)
            rows(target, name)
        assert closed == ["demo", "line-b", "demo", "line-b"]
        # Keep older callers working without an expected-site parameter.
        assert client.get(f"{TRACKSIDE}/rows").json()["site_id"] == "demo"
