from pathlib import Path

from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver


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
