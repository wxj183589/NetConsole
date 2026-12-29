from pathlib import Path

from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode


def test_generic_backend_has_retired_the_legacy_database_upgrade_api(tmp_path: Path) -> None:
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    token = "database-upgrade-session-token-123456"
    app = create_app(RuntimeMode.TEST, paths=paths, desktop_session_token=token)
    registered = app.openapi()["paths"]
    assert "/api/v1/sites/active" in registered
    assert not any(path.startswith("/api/database-upgrades") for path in registered)

    client = TestClient(app, base_url="http://127.0.0.1", headers={"X-NetConsole-Session": token})
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/database-upgrades").status_code == 404
    assert client.post("/api/database-upgrades/upgrade", json={"database_kind": "mesh_derived", "profile_id": "old"}).status_code == 404
    assert client.post("/api/database-upgrades/backups/batch-delete", json={"confirmed": True}).status_code == 404
