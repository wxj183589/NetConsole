from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from tests.support.ac_management_web_fixture import (
    build_ac_management_fixture,
    seed_ac_management_radio_current_for_history,
)
from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.parsers.h3c.ac.wlan_ap_verbose_parser import parse_wlan_ap_verbose
from netconsole.repositories.ac_repository import AcRepository
from netconsole.services.h3c_ac_collect_service import _verbose_detail_payload


class _NoopAsyncService:
    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


def _fingerprint(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def test_operation_summary_uses_reported_totals_and_current_site(tmp_path: Path) -> None:
    paths, db_path, _ = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute("UPDATE ac_ap_summary SET total_aps = 5 WHERE ac_device_uuid = 'ac-1'")
        conn.commit()
    app = create_app(RuntimeMode.SERVER, paths=paths, frontend_dist=tmp_path / "missing")
    with TestClient(app) as client:
        response = client.get("/api/ac-management/operation-summary?expected_site=demo")
        assert response.status_code == 200
        result = response.json()
        assert result["site_id"] == "demo"
        assert (result["total"], result["online"], result["offline"], result["unknown"]) == (5, 2, 1, 2)
        assert result["reported_controllers"] == 1
        assert result["updated_at"]
        assert client.get("/api/ac-management/operation-summary?expected_site=other").status_code == 409


def test_desktop_ap_detail_returns_stored_serial_and_empty_value(tmp_path: Path) -> None:
    paths, db_path, _ = build_ac_management_fixture(tmp_path)
    with Database(db_path).connect() as conn:
        conn.execute("UPDATE ac_fit_ap_resources SET serial_number = ' ' WHERE ap_uuid = 'ap-offline'")
        conn.commit()
    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        agent_service=_NoopAsyncService(),  # type: ignore[arg-type]
        traffic_service=_NoopAsyncService(),  # type: ignore[arg-type]
        frontend_dist=tmp_path / "missing",
        desktop_session_token="fixture-session",
    )
    with TestClient(app) as client:
        endpoint = "/api/ac-management/aps"
        assert client.get(f"{endpoint}/ap-online").status_code == 401
        headers = {"x-netconsole-session": "fixture-session"}
        online = client.get(f"{endpoint}/ap-online", headers=headers)
        offline = client.get(f"{endpoint}/ap-offline", headers=headers)
        serial_search = client.get(endpoint, params={"query": "secret-sn-1"}, headers=headers)
        stale_site = client.get(endpoint, params={"expected_site_id": "another-site"}, headers=headers)

    assert online.status_code == offline.status_code == 200
    assert online.json()["serial_number"] == "SECRET-SN-1"
    assert offline.json()["serial_number"] == ""
    assert online.json()["collection_tasks"] == []
    assert serial_search.status_code == 200
    assert stale_site.status_code == 409
    assert serial_search.json()["total"] == 1
    assert serial_search.json()["items"][0]["desktop_serial_number"] == "SECRET-SN-1"


def test_ap_detail_returns_collected_group_for_the_selected_ap(tmp_path: Path) -> None:
    paths, db_path, _ = build_ac_management_fixture(tmp_path)
    fixture = Path(__file__).parent / "fixtures" / "h3c" / "ac" / "real_display_wlan_ap_verbose.txt"
    row = parse_wlan_ap_verbose(fixture.read_text(encoding="utf-8"))[0]
    detail, _ = _verbose_detail_payload(row, {"ap_uuid": "ap-online"}, "ac-1", "rc1-collection", "")
    AcRepository(Database(db_path)).upsert_fit_ap_detail(detail)
    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(),
        frontend_dist=tmp_path / "missing",
        desktop_session_token="fixture-session",
    )
    with TestClient(app) as client:
        headers = {"x-netconsole-session": "fixture-session"}
        online = client.get("/api/ac-management/aps/ap-online", headers=headers)
        offline = client.get("/api/ac-management/aps/ap-offline", headers=headers)
        page = client.get("/api/ac-management/aps", params={"query": "AP-Online"}, headers=headers)

    assert online.status_code == offline.status_code == 200
    assert online.json()["detail"]["ap_group_name"] == "Line12"
    assert not offline.json()["detail"].get("ap_group_name")
    assert page.status_code == 200
    assert page.json()["items"][0]["ap_group_name"] == "Line12"


def test_ac_management_get_api_is_read_only_and_redacts_serial_number(tmp_path: Path) -> None:
    paths, db_path, files = build_ac_management_fixture(tmp_path)
    repository = AcRepository(Database(db_path))
    ap = repository.get_fit_ap_resource_by_uuid("ac-1", "ap-online")
    assert ap is not None
    seed_ac_management_radio_current_for_history(db_path, "ap-online")
    repository.upsert_fit_ap_resource("ac-1", ap)
    assert repository.apply_fit_ap_connection_records(
        "ac-1",
        [
            {
                "ap_uuid": "ap-online",
                "ap_name": ap.get("ap_name"),
                "ap_mac": ap.get("ap_mac"),
                "connection_ip": "192.0.2.10",
                "connection_state": "Run",
                "connection_time": "08-01 00:01:00",
                "raw_time": "08-01 00:01:00",
                "resolved_time": "2026-08-01 00:01:00",
                "collected_at": "2026-08-01T00:01:01+00:00",
                "raw_line": "AP-Online 192.0.2.10 Run 08-01 00:01:00",
                "site_key": "demo",
            }
        ],
    ) == 1
    with Database(db_path).connect() as conn:
        conn.execute("UPDATE ac_ap_summary SET cpu_usage = '16%', memory_usage = '47%' WHERE ac_device_uuid = 'ac-1'")
        conn.execute("UPDATE devices SET https_port = 10443 WHERE device_uuid = 'ac-1'")
        conn.commit()
    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        agent_service=_NoopAsyncService(),  # type: ignore[arg-type]
        traffic_service=_NoopAsyncService(),  # type: ignore[arg-type]
        frontend_dist=tmp_path / "missing",
    )

    with TestClient(app) as client:
        warmup = client.get("/api/ac-management/summary")
        assert warmup.status_code == 200
        before_db = _fingerprint(db_path)
        before_config = _fingerprint(files["running"])
        summary = client.get("/api/ac-management/summary")
        aps = client.get("/api/ac-management/aps?page=1&page_size=2&status=offline")
        online_aps = client.get("/api/ac-management/aps?page=1&page_size=2&status=online")
        serial_search = client.get("/api/ac-management/aps", params={"query": "secret-sn-1"})
        detail = client.get("/api/ac-management/aps/ap-offline")
        optical_anomalies = client.get("/api/ac-management/optical-anomalies")
        radio_history = client.get("/api/ac-management/aps/ap-online/history/radio")
        connection_history = client.get(
            "/api/ac-management/aps/ap-online/history/connection"
        )
        windowed_connection_history = client.get(
            "/api/ac-management/aps/ap-online/history/connection",
            params={
                "start_time": "2026-08-01T00:00:00Z",
                "end_time": "2026-08-01T00:02:00Z",
            },
        )
        switched_site_history = client.get(
            "/api/ac-management/aps/ap-online/history/radio",
            params={"expected_site_id": "another-site"},
        )
        invalid_history = client.get("/api/ac-management/aps/ap-online/history/unknown")
        snapshots = client.get("/api/ac-management/config-snapshots")
        running_id = next(item["id"] for item in snapshots.json()["items"] if item["type"] == "running")
        content = client.get(f"/api/ac-management/config-snapshots/{running_id}")
        diff = client.get(f"/api/ac-management/config-snapshots/{running_id}/diff")
        after_db = _fingerprint(db_path)
        after_config = _fingerprint(files["running"])

    assert summary.status_code == 200
    assert summary.json()["ap_total"] == 3
    assert summary.json()["acs"][0]["cpu_usage"] == "16%"
    assert summary.json()["acs"][0]["memory_usage"] == "47%"
    assert summary.json()["acs"][0]["https_port"] == 10443
    assert summary.json()["optical_anomalies"] == 2
    assert aps.json()["items"][0]["id"] == "ap-offline"
    assert aps.json()["filter_options"] == {
        "stations": ["车站A", "车站B"],
        "sections": ["A-B 区间", "B-C 区间"],
        "models": ["WA-Test"],
        "switches": ["接入交换机"],
    }
    assert [item["id"] for item in online_aps.json()["items"]] == ["ap-online"]
    assert online_aps.json()["items"][0]["state_display"] == "运行(备)"
    assert "desktop_serial_number" not in online_aps.json()["items"][0]
    assert "SECRET-SN" not in online_aps.text
    assert serial_search.status_code == 200
    assert serial_search.json()["total"] == 0
    assert detail.status_code == 200
    assert radio_history.status_code == 200
    assert connection_history.status_code == 200
    assert windowed_connection_history.status_code == 200
    assert switched_site_history.status_code == 409
    assert radio_history.json()["total"] == 2
    assert radio_history.json()["items"][0]["status"] == "Up"
    assert connection_history.json()["total"] == 1
    assert connection_history.json()["items"][0]["raw_time"] == "08-01 00:01:00"
    assert windowed_connection_history.json()["total"] == 1
    assert "raw_log_path" not in radio_history.text
    assert invalid_history.status_code == 422
    assert len(detail.json()["radios"]) == 2
    assert detail.json()["radios"][0]["status"] == "Up"
    assert detail.json()["radios"][0]["usage"] == "12"
    assert detail.json()["radios"][0]["clients"] == 3
    assert detail.json()["connection"]["state"] == "Run"
    assert detail.json()["optical"]["ap_online_status"] == "offline"
    assert detail.json()["optical"]["is_current_anomaly"] is True
    assert detail.json()["optical"]["data_freshness"] == "fresh"
    assert set(detail.json()["recent_change_counts"]) == {"radio", "lldp", "optical", "connection"}
    assert all(0 <= count <= 10 for count in detail.json()["recent_change_counts"].values())
    assert [item["id"] for item in optical_anomalies.json()["items"]] == ["ap-online", "ap-offline"]
    assert "serial" not in detail.text.casefold()
    assert "SECRET-SN" not in detail.text
    assert content.status_code == 200
    assert diff.status_code == 200
    diff_body = diff.json()
    assert diff_body["left_label"].startswith("saved · ")
    assert diff_body["right_label"].startswith("running · ")
    assert diff_body["left_content"]
    assert diff_body["right_content"]
    assert diff_body["diff_rows"]
    assert diff_body["diff_summary"]["modified"] >= 1
    assert all(set(row) == {"left_line", "left_text", "status", "right_line", "right_text"} for row in diff_body["diff_rows"])
    assert "file_path" not in diff.text
    assert str(files["running"]) not in diff.text
    assert after_db == before_db
    assert after_config == before_config


def test_ac_management_repeated_multi_filter_params_are_server_paginated(tmp_path: Path) -> None:
    paths, _db_path, _files = build_ac_management_fixture(tmp_path)
    app = create_app(
        RuntimeMode.SERVER, paths=paths,
        agent_service=_NoopAsyncService(),  # type: ignore[arg-type]
        traffic_service=_NoopAsyncService(),  # type: ignore[arg-type]
        frontend_dist=tmp_path / "missing",
    )
    with TestClient(app) as client:
        result = client.get("/api/ac-management/aps", params=[
            ("statuses", "online"), ("statuses", "offline"),
            ("page", "1"), ("page_size", "1"),
        ])
        next_page = client.get("/api/ac-management/aps", params=[
            ("statuses", "online"), ("statuses", "offline"),
            ("page", "2"), ("page_size", "1"),
        ])
        legacy = client.get("/api/ac-management/aps?status=offline")
        invalid = client.get("/api/ac-management/aps", params=[
            ("stations", "x") for _ in range(101)
        ])
    assert result.status_code == 200
    assert result.json()["total"] == 2
    assert len(result.json()["items"]) == 1
    assert next_page.status_code == 200
    assert next_page.json()["items"][0]["id"] != result.json()["items"][0]["id"]
    assert legacy.status_code == 200
    assert legacy.json()["total"] == 1
    assert invalid.status_code == 422


def test_ac_management_router_exposes_only_fixed_controlled_posts(tmp_path: Path) -> None:
    paths, _db_path, _files = build_ac_management_fixture(tmp_path)
    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        agent_service=_NoopAsyncService(),  # type: ignore[arg-type]
        traffic_service=_NoopAsyncService(),  # type: ignore[arg-type]
        frontend_dist=tmp_path / "missing",
    )
    routes = {
        (path, method.upper())
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/api/ac-management")
        for method in operations
    }

    assert routes
    assert {path for path, method in routes if method == "POST"} == {
        "/api/ac-management/mesh-links/refresh",
        "/api/ac-management/extensions/import-preview",
        "/api/ac-management/extensions/import-apply",
        "/api/ac-management/extensions/export",
        "/api/ac-management/extensions/audits/{audit_id}/rollback",
        "/api/ac-management/fit-aps/delete",
        "/api/ac-management/fit-aps/omnipeek/preview",
        "/api/ac-management/fit-aps/omnipeek/export",
            "/api/ac-management/fit-aps/export",
            "/api/ac-management/fit-aps/verbose",
        "/api/ac-management/fit-aps/{ap_id}/external-terminal",
        "/api/ac-management/local-rebuild/{rebuild_kind}",
        "/api/ac-management/refresh/{refresh_kind}",
        "/api/ac-management/trackside-business/local-rebuild",
        "/api/ac-management/web-tasks/{task_id}/cancel",
            "/api/ac-management/web-tasks/status",
        "/api/ac-management/web-tasks/recover",
        "/api/ac-management/actions/plans",
        "/api/ac-management/actions/plans/{plan_id}/confirm",
        "/api/ac-management/actions/plans/{plan_id}/execute",
        "/api/ac-management/actions/plans/{plan_id}/reconcile",
    }
    for endpoint in ("fit-aps/metadata/import", "aps/{ap_id}/metadata"):
        assert "post" in app.openapi()["paths"][f"/api/rail-transit/infrastructure/{endpoint}"]
    assert {(path, method) for path, method in routes if method == "PUT"} == {
        ("/api/ac-management/deployments", "PUT"),
        ("/api/ac-management/fit-aps/omnipeek/preferences", "PUT"),
    }
    legacy_profile_path = "/api/ac-management/fit-aps/" + "remote-" + "terminal-" + "profile"
    assert legacy_profile_path not in {path for path, _method in routes}
    assert all(method in {"GET", "POST", "PUT"} for _path, method in routes)
    assert all(not path.endswith(("/collect", "/persistent", "/save", "/command")) for path, _method in routes)
    assert {path for path, _method in routes if "delete" in path} == {"/api/ac-management/fit-aps/delete"}


def test_ac_ap_detail_exposes_bounded_recent_change_counts(tmp_path: Path) -> None:
    paths, _db_path, _files = build_ac_management_fixture(tmp_path)
    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        agent_service=_NoopAsyncService(),  # type: ignore[arg-type]
        traffic_service=_NoopAsyncService(),  # type: ignore[arg-type]
        frontend_dist=tmp_path / "missing",
    )

    with TestClient(app) as client:
        response = client.get("/api/ac-management/aps/ap-online")

    assert response.status_code == 200
    counts = response.json()["recent_change_counts"]
    assert set(counts) == {"radio", "lldp", "optical", "connection"}
    assert all(0 <= value <= 10 for value in counts.values())
