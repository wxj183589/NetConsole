import csv
import hashlib
import io
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.repositories.ground_probe_facts import GroundProbeFactsRepository
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)


def test_vehicle_quality_route_is_a_formal_probe_facts_caller(tmp_path: Path, monkeypatch) -> None:
    paths = PathResolver(tmp_path / "app", tmp_path / "data")
    app = create_app(paths=paths)
    app.state.ground_unattended_repository = object()
    app.state.ground_unattended_application_service = type(
        "Service",
        (),
        {
            "current_site_id": lambda self: "demo",
            "vehicle_quality_report": lambda self, site_id, **query: {
                "site_id": site_id, "schema": "ground_vehicle_quality_v2", **query,
            },
        },
    )()
    with TestClient(app) as client:
        response = client.get(
            "/api/rail-transit/ground-unattended/history/vehicle-quality",
            params={"start": "2026-12-23T00:00:00Z", "end": "2026-12-23T01:00:00Z", "train_id": "train-1", "mr_role": "CT"},
        )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "site_id": "demo", "schema": "ground_vehicle_quality_v2", "start": "2026-12-23T00:00:00Z",
        "end": "2026-12-23T01:00:00Z", "grain": "total", "time_zone": "UTC",
        "page": 1, "page_size": 100,
        "filters": {"train_id": "train-1", "mr_role": "CT"},
    }


def test_vehicle_quality_export_runs_through_export_process_and_includes_all_report_rows(tmp_path: Path) -> None:
    paths = PathResolver(tmp_path / "app", tmp_path / "data")
    app = create_app(paths=paths)
    db_path = paths.ground_unattended_db_path("demo")
    GroundUnattendedRepository(db_path, site_id="demo")
    facts = GroundProbeFactsRepository.alongside(db_path, "demo")
    start = datetime(2026, 12, 23, tzinfo=UTC)
    records = [
        {"report_schema": 2, "site_id": "demo", "train_id": f"train-{index:03}", "mr_id": "mr-ct",
         "mr_role": "CT", "target_ip": "192.0.2.1", "ts": (start + timedelta(seconds=index)).isoformat(),
         "ok": True, "rtt_ms": 12}
        for index in range(205)
    ]
    raw = b"".join(json.dumps(row).encode() + b"\n" for row in records)
    facts.ingest(io.BytesIO(raw), source="heartbeat", segment_id="vehicle-export", sha256=hashlib.sha256(raw).hexdigest())
    with TestClient(app) as client:
        stale_site = client.post(
            "/api/rail-transit/ground-unattended/history/vehicle-quality/export",
            params={"expected_site": "previous-site"},
            json={"start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat()},
        )
        assert stale_site.status_code == 409
        response = client.post(
            "/api/rail-transit/ground-unattended/history/vehicle-quality/export",
            json={"start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat(), "grain": "total",
                  "mr_role": "CT"},
        )
        assert response.status_code == 202, response.text
        task_id = response.json()["task_id"]
        deadline = time.monotonic() + 30
        snapshot = {}
        while time.monotonic() < deadline:
            snapshot = client.get(f"/api/job-center/tasks/{task_id}").json()
            if snapshot.get("status") in {"FAILED", "CANCELLED"}:
                break
            if snapshot.get("status") == "COMPLETED" and (snapshot.get("artifact_download") or {}).get("sha256"):
                break
            time.sleep(0.05)
        assert snapshot["status"] == "COMPLETED", snapshot
        artifact = snapshot["artifact_download"]
        download = client.get(artifact["api_path"])
        assert download.status_code == 200, (artifact, download.text)
        rows = list(csv.reader(download.content.decode("utf-8-sig").splitlines()))
        assert len(rows) == 207
        assert rows[0][0] == "#NETCONSOLE_META"
        assert rows[1][0] == "bucket" and "probe_total" in rows[1]
        assert rows[2][1] == "train-000"
        assert rows[-1][1] == "train-204"
