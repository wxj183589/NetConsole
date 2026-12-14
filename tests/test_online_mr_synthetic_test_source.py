from __future__ import annotations

import json
from types import SimpleNamespace
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.api.online_mr_synthetic_test_router import router
from netconsole.backend.api.online_mr_router import router as online_mr_router
from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.online_mr.query_service import OnlineMrQueryService
from netconsole.services.online_mr.synthetic_test_source import SyntheticOnlineMrTestSource


def _source(tmp_path: Path) -> tuple[PathResolver, SyntheticOnlineMrTestSource]:
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path)
    paths.site_dir("site-a").mkdir(parents=True)
    return paths, SyntheticOnlineMrTestSource(paths)


def test_synthetic_session_uses_online_mr_query_contract_and_keeps_source_locator(tmp_path: Path) -> None:
    paths, source = _source(tmp_path)
    source.create_session(
        site_id="site-a",
        session_id="synthetic-1",
        mr_name="MR-01",
        device_id=7,
        device_name="Train 07 MR",
    )
    sample_time = "2026-10-21T12:00:00+00:00"
    source.append_sample(
        "synthetic-1",
        timestamp=sample_time,
        metrics={"rssi": -54, "tx_busy": 23.5, "ping_rtt": 2.4, "ping_loss": 0, "throughput": 80.2},
    )

    series = OnlineMrQueryService(paths).query_metrics(
        "site-a",
        "synthetic-1",
        ["rssi", "tx_busy", "ping_rtt", "ping_loss", "iperf_bitrate"],
        start_time="2026-10-21T11:59:59+00:00",
        end_time="2026-10-21T12:00:01+00:00",
    )
    by_metric = {item.metric_type.value: item for item in series}
    assert set(by_metric) == {"rssi", "tx_busy", "ping_rtt", "ping_loss", "iperf_bitrate"}
    assert all(len(item.points) == 1 for item in by_metric.values())
    assert all(item.points[0].raw_timestamp == sample_time for item in by_metric.values())
    raw_path = paths.online_mr_session_dir("site-a", "MR-01", "synthetic-1") / "raw" / "synthetic_test_samples.jsonl"
    raw = json.loads(raw_path.read_text(encoding="utf-8").splitlines()[1])
    assert raw["source_id"] == "synthetic-online-mr:synthetic-1"
    assert by_metric["rssi"].points[0].dimensions["link_state"] == "ACTIVE"


def test_synthetic_lifecycle_failures_and_cleanup_are_owned(tmp_path: Path) -> None:
    paths, source = _source(tmp_path)
    source.create_session(
        site_id="site-a",
        session_id="synthetic-life",
        mr_name="MR-01",
        device_id=7,
        device_name="Train 07 MR",
    )
    assert source.current_session_id("site-a") == "synthetic-life"
    assert source.transition("synthetic-life", "pause")["state"] == "PAUSED"
    with pytest.raises(ValueError, match="paused"):
        source.append_sample("synthetic-life", timestamp="2026-10-21T12:00:00Z", metrics={"rssi": -50})
    assert source.transition("synthetic-life", "resume")["state"] == "COLLECTING"
    source.fail_next_metrics("synthetic-life", [503, 502, 504])
    assert [source.before_metric_query("synthetic-life") for _ in range(4)] == [503, 502, 504, None]
    assert source.transition("synthetic-life", "disconnect")["state"] == "RECONNECTING"
    assert source.before_metric_query("synthetic-life") == 503
    assert source.transition("synthetic-life", "crash")["state"] == "FAILED"
    assert source.current_session_id("site-a") is None
    assert source.transition("synthetic-life", "recover")["state"] == "COLLECTING"
    assert source.current_session_id("site-a") == "synthetic-life"

    session_dir = paths.online_mr_session_dir("site-a", "MR-01", "synthetic-life")
    source.transition("synthetic-life", "end")
    source.cleanup("synthetic-life")
    assert not session_dir.exists()


def test_control_api_is_loopback_and_isolated_runtime_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, source = _source(tmp_path)
    app = FastAPI()
    app.state.runtime_mode = RuntimeMode.TEST
    app.state.online_mr_synthetic_test_source = source
    app.include_router(router, prefix="/api")
    app.include_router(online_mr_router, prefix="/api")
    app.state.online_mr_api_facade = SimpleNamespace(current_site_id=lambda: "site-a")

    class _RailService:
        def __init__(self) -> None:
            self.calls = 0

        def query_metrics(self, *_args, **_kwargs):
            self.calls += 1
            return []

    rail_service = _RailService()
    app.state.rail_transit_web_application_service = rail_service
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")

    with TestClient(app, base_url="http://127.0.0.1") as client:
        created = client.post(
            "/api/dev/online-mr-synthetic/sessions",
            json={
                "site_id": "site-a",
                "session_id": "synthetic-api",
                "mr_name": "MR-01",
                "device_id": 7,
                "device_name": "Train 07 MR",
            },
        )
        sample = client.post(
            "/api/dev/online-mr-synthetic/sessions/synthetic-api/samples",
            json={"timestamp": "2026-10-21T12:00:00Z", "metrics": {"rssi": -53}},
        )
        source.fail_next_metrics("synthetic-api", [503, 502, 504])
        failures = [
            client.get("/api/online-mr/sessions/synthetic-api/metrics?metric_types=rssi")
            for _ in range(4)
        ]
    assert created.status_code == sample.status_code == 200
    assert created.json()["source_id"] == "synthetic-online-mr:synthetic-api"
    assert sample.json()["sample_count"] == 1
    assert [response.status_code for response in failures] == [503, 502, 504, 200]
    assert rail_service.calls == 1
    source.cleanup("synthetic-api")

    app.state.runtime_mode = RuntimeMode.DESKTOP
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "desktop-development")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        denied = client.post(
            "/api/dev/online-mr-synthetic/sessions",
            json={
                "site_id": "site-a",
                "session_id": "synthetic-denied",
                "mr_name": "MR-01",
                "device_id": 7,
                "device_name": "Train 07 MR",
            },
        )
    assert denied.status_code == 403
    assert paths.online_mr_session_dir("site-a", "MR-01", "synthetic-denied").exists() is False


def test_create_app_enables_synthetic_source_only_for_explicit_isolated_test_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NETCONSOLE_STORAGE_MODE", "isolated_test")
    monkeypatch.setenv("NETCONSOLE_ENABLE_ONLINE_MR_SYNTHETIC", "1")
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path)
    site_root = paths.site_dir("site-a")
    site_root.mkdir(parents=True)
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.app_config_path.write_text('{"current_site":"site-a"}', encoding="utf-8")
    Database(paths.site_db_path("site-a")).initialize()

    app = create_app(paths=paths, frontend_dist=tmp_path / "missing-dist", runtime_mode=RuntimeMode.TEST)
    source = app.state.online_mr_synthetic_test_source
    assert isinstance(source, SyntheticOnlineMrTestSource)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        created = client.post(
            "/api/dev/online-mr-synthetic/sessions",
            json={
                "site_id": "site-a",
                "session_id": "synthetic-app",
                "mr_name": "MR-01",
                "device_id": 7,
                "device_name": "Train 07 MR",
            },
        )
        current = client.get("/api/online-mr/sessions/current")
        appended = client.post(
            "/api/dev/online-mr-synthetic/sessions/synthetic-app/samples",
            json={
                "timestamp": "2026-10-21T12:00:00Z",
                "metrics": {"rssi": -51, "tx_busy": 17.5, "ping_rtt": 3.2},
            },
        )
        metrics = client.get(
            "/api/online-mr/sessions/synthetic-app/metrics",
            params={
                "metric_types": "rssi,tx_busy,ping_rtt",
                "start_time": "2026-10-21T11:59:59+00:00",
                "end_time": "2026-10-21T12:00:01+00:00",
            },
        )
        ended = client.post("/api/dev/online-mr-synthetic/sessions/synthetic-app/actions/end")
        cleaned = client.delete("/api/dev/online-mr-synthetic/sessions/synthetic-app")

    assert created.status_code == appended.status_code == ended.status_code == 200
    assert current.status_code == 200
    assert current.json()["data"]["session_id"] == "synthetic-app"
    assert metrics.status_code == 200
    assert {row["metric_type"] for row in metrics.json()["data"]} == {"rssi", "tx_busy", "ping_rtt"}
    assert cleaned.status_code == 204
    assert not paths.online_mr_session_dir("site-a", "MR-01", "synthetic-app").exists()
