from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.support.ac_mesh_link_web_fixture import build_ac_mesh_link_fixture
from netconsole.backend.api.main import create_app
from netconsole.core.runtime_mode import RuntimeMode


class _NoopAsyncService:
    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


def _fingerprint(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def test_mesh_link_get_api_is_read_only_and_raw_unavailable_is_not_an_error(tmp_path: Path) -> None:
    paths, devices_db, mesh_db = build_ac_mesh_link_fixture(tmp_path)
    tasks_db = paths.site_tasks_db_path("demo")
    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        task_service=object(),  # type: ignore[arg-type]
        agent_service=_NoopAsyncService(),  # type: ignore[arg-type]
        traffic_service=_NoopAsyncService(),  # type: ignore[arg-type]
        frontend_dist=tmp_path / "missing",
    )

    with TestClient(app) as client:
        assert client.get("/api/ac-management/mesh-links/summary").status_code == 200
        before = (_fingerprint(devices_db), _fingerprint(mesh_db), tasks_db.exists())
        summary = client.get("/api/ac-management/mesh-links/summary")
        links = client.get("/api/ac-management/mesh-links/current?match_status=matched")
        mrs = client.get("/api/ac-management/mesh-links/mrs")
        detail = client.get("/api/ac-management/mesh-links/mrs/mr-01-ct")
        snapshots = client.get("/api/ac-management/mesh-links/snapshots")
        raw_tail = client.get("/api/ac-management/mesh-links/raw-tail")
        trains = client.get("/api/rail-transit/train-online/trains")
        train_detail = client.get("/api/rail-transit/train-online/trains/01")
        after = (_fingerprint(devices_db), _fingerprint(mesh_db), tasks_db.exists())

    assert summary.status_code == 200
    assert links.status_code == 200
    assert mrs.status_code == 200
    assert detail.status_code == 200
    assert snapshots.status_code == 200
    assert raw_tail.status_code == 200
    assert trains.status_code == 200
    assert train_detail.status_code == 200
    assert {"overall_status", "ct", "tc", "reason_code", "reason_text"} <= set(train_detail.json())
    assert {"current_ap_name", "current_ap_mac", "mesh_radio", "match_status"} <= set(train_detail.json()["ct"])
    assert "status" not in train_detail.json()
    assert "tc1" not in train_detail.json()
    assert raw_tail.json()["available"] is False
    removed_fields = {"link_status", "channel", "bandwidth", "ap_online_status", "optical_status"}
    assert removed_fields.isdisjoint(links.json()["items"][0])
    assert {"link_status", "ap_online_status", "optical_status"}.isdisjoint(mrs.json()["items"][0])
    assert "client" not in "".join((summary.text, links.text, mrs.text, detail.text)).casefold()
    assert after == before


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-8", "gb18030", "gbk"])
def test_mesh_link_raw_tail_uses_external_text_encoding_fallback(tmp_path: Path, encoding: str) -> None:
    paths, _devices_db, _mesh_db = build_ac_mesh_link_fixture(tmp_path)
    raw_path = paths.ac_mesh_link_snapshot_dir("demo", "mesh-session-1") / "raw" / "mesh_link_raw.log"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes("display wlan mesh-link ap\r\n车地原始回显\r\n".encode(encoding))
    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        task_service=object(),  # type: ignore[arg-type]
        agent_service=_NoopAsyncService(),  # type: ignore[arg-type]
        traffic_service=_NoopAsyncService(),  # type: ignore[arg-type]
        frontend_dist=tmp_path / "missing",
    )

    with TestClient(app) as client:
        response = client.get(
            "/api/ac-management/mesh-links/raw-tail",
            params={"snapshot_id": 1, "limit": 10},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["available"] is True
    assert payload["lines"][-1] == "车地原始回显"
    assert "�" not in "\n".join(payload["lines"])


def test_mesh_link_raw_tail_reports_unrecognized_encoding_without_replacement(tmp_path: Path) -> None:
    paths, _devices_db, _mesh_db = build_ac_mesh_link_fixture(tmp_path)
    raw_path = paths.ac_mesh_link_snapshot_dir("demo", "mesh-session-1") / "raw" / "mesh_link_raw.log"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes(b"\xff\xfe\x00\x81\x82\x83")
    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        task_service=object(),  # type: ignore[arg-type]
        agent_service=_NoopAsyncService(),  # type: ignore[arg-type]
        traffic_service=_NoopAsyncService(),  # type: ignore[arg-type]
        frontend_dist=tmp_path / "missing",
    )

    with TestClient(app) as client:
        response = client.get("/api/ac-management/mesh-links/raw-tail", params={"snapshot_id": 1})

    assert response.status_code == 200
    payload = response.json()
    assert payload["available"] is False
    assert "编码无法识别" in payload["message"]
    assert payload["lines"] == []


def test_mesh_link_router_exposes_one_controlled_post_operation(tmp_path: Path) -> None:
    paths, _devices_db, _mesh_db = build_ac_mesh_link_fixture(tmp_path)
    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        task_service=object(),  # type: ignore[arg-type]
        agent_service=_NoopAsyncService(),  # type: ignore[arg-type]
        traffic_service=_NoopAsyncService(),  # type: ignore[arg-type]
        frontend_dist=tmp_path / "missing",
    )
    routes = {
        (path, method.upper())
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/api/ac-management/mesh-links")
        for method in operations
    }

    assert routes
    assert {method for _path, method in routes} == {"GET", "POST"}
    assert {path for path, method in routes if method == "POST"} == {"/api/ac-management/mesh-links/refresh"}
    assert all(
        operation.get("deprecated") is True
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/api/ac-management/mesh-links") and "/archive/" not in path
        for operation in operations.values()
    )
    assert "client_count" not in str(app.openapi()).casefold()
    assert all(not path.endswith(("/collect", "/command", "/start", "/stop")) for path, _method in routes)
    parameters = {
        parameter["name"]
        for path, operations in app.openapi()["paths"].items()
        if path in {"/api/ac-management/mesh-links/current", "/api/ac-management/mesh-links/mrs"}
        for operation in operations.values()
        for parameter in operation.get("parameters", [])
    }
    assert {"link_status", "ap_online_status", "offline_ap_only", "optical_anomaly_only"}.isdisjoint(parameters)


def test_offline_mr_history_pages_use_registered_mac_and_unambiguous_name(tmp_path: Path) -> None:
    paths, devices_db, mesh_db = build_ac_mesh_link_fixture(tmp_path)
    observed_at = "2026-07-14 12:00:00"
    with closing(sqlite3.connect(devices_db)) as conn, conn:
        conn.executemany(
            "UPDATE devices SET name = ?, system_name = ?, mac_address = ? WHERE device_uuid = ?",
            [
                ("列车01-MR-CT", "MR-01-A", "1000-0000-0001", "mr-01-ct"),
                ("列车01-MR-CT", "MR-01-B", "1000-0000-0002", "mr-02-ct"),
            ],
        )
    with closing(sqlite3.connect(mesh_db)) as conn, conn:
        conn.execute("UPDATE vehicle_mr_online_links SET peer_mac = '10:00:00:00:00:01' WHERE id = 1")
        conn.execute("UPDATE vehicle_mr_online_links SET peer_name = '列车01-MR-CT' WHERE id = 2")
        conn.execute(
            """INSERT INTO vehicle_mr_online_snapshots
               (session_id, sample_index, local_time, link_count, parse_status, created_at)
               VALUES ('mesh-session-1', 2, '2026-07-14 12:01:00', 0, 'ok', '2026-07-14 12:01:00')""",
        )
        first_id = conn.execute(
            """INSERT INTO vehicle_mr_online_links (session_id, snapshot_id, ac_time, peer_name, peer_mac)
               VALUES ('mesh-session-1', 1, ?, 'MR-01-A', '')""",
            (observed_at,),
        ).lastrowid
        conn.executemany(
            """INSERT INTO vehicle_mr_online_links (session_id, snapshot_id, ac_time, peer_name, peer_mac)
               VALUES ('mesh-session-1', 1, ?, ?, ?)""",
            [
                (observed_at, "列车01-MR-CT", ""),
                (observed_at, "列车03-MR-CT", "10:00:00:00:00:01"),
            ],
        )

    app = create_app(
        RuntimeMode.SERVER,
        paths=paths,
        task_service=object(),  # type: ignore[arg-type]
        agent_service=_NoopAsyncService(),  # type: ignore[arg-type]
        traffic_service=_NoopAsyncService(),  # type: ignore[arg-type]
        frontend_dist=tmp_path / "missing",
    )
    root = "/api/ac-management/mesh-links/mrs"
    with TestClient(app) as client:
        before = (_fingerprint(devices_db), _fingerprint(mesh_db))
        for mr_id, total, expected in (("mr-01-ct", 2, [first_id, 1, None]), ("mr-02-ct", 1, [2, None])):
            for page, expected_id in enumerate(expected, start=1):
                response = client.get(f"{root}/{mr_id}", params={"page": page, "page_size": 1})
                assert response.status_code == 200
                detail = response.json()
                assert detail["current_links"] == []
                assert detail["history_total"] == total
                assert [(row["id"], row["mr_id"]) for row in detail["history_links"]] == (
                    [] if expected_id is None else [(expected_id, mr_id)]
                )
        assert (_fingerprint(devices_db), _fingerprint(mesh_db)) == before
