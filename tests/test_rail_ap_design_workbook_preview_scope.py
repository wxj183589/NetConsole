"""Exercise version-bound preview through the product's read-only XLSX route."""

from uuid import uuid4

from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.models.api.rail_ap_design import DesignData, DesignPublish
from netconsole.repositories.ap_design_repository import ApDesignRepository
from netconsole.services.rail_transit.ap_design_workbook import write_design_workbook
from netconsole.services.site_manager import SiteManager
from netconsole.services.site_storage import SiteRecord, SiteRegistryRepository


def test_workbook_preview_validates_exact_site_project_and_draft_version(tmp_path):
    paths = PathResolver(tmp_path)
    registry = SiteRegistryRepository(paths)
    sites = {}
    for site in ("demo", "other"):
        database = Database(paths.site_db_path(site))
        database.initialize()
        registry.register(SiteRecord(site, site, paths.site_dir(site)))
        sites[site] = ApDesignRepository(database)
    repository = sites["demo"]
    project = repository.create_project("项目甲", DesignData())
    project_id = project.project.id
    draft = project.version
    latest = repository.create_version(project_id, draft.id).version
    latest = repository.save(project_id, latest.id, latest.revision, DesignData(points=[{
        "id": str(uuid4()), "code": "Z01-01", "side": "left", "direction": "down",
        "mileage_m": 1000, "continuous_m": 1000, "source": "import", "locked": True, "active": True,
    }])).version
    foreign = repository.create_project("同局点其他项目", DesignData())
    other = sites["other"].create_project("其他局点", DesignData())
    SiteManager(paths).set_current_site_reference("demo", site_id="demo")
    app = create_app(RuntimeMode.TEST, paths=paths, frontend_dist=tmp_path / "missing")
    app.state.feature_gate.features["module.rail_ap_design"] = dict(visible=True, enabled=True)
    endpoint = f"/api/rail-transit/ap-design/projects/{project_id}/workbook-preview"
    workbook = write_design_workbook(draft.data.model_dump(mode="json"))
    malformed_dual = {
        "file": ("numbers.xlsx", b"not a workbook"),
        "engineering_plan": ("plan.xlsx", b"not a workbook"),
    }
    with TestClient(app) as client:
        for site, version_id, expected_code in (
            ("demo", foreign.version.id, "AP_DESIGN_VERSION_NOT_FOUND"),
            ("demo", other.version.id, "AP_DESIGN_VERSION_NOT_FOUND"),
            ("other", draft.id, "AP_DESIGN_PROJECT_NOT_FOUND"),
        ):
            response = client.post(endpoint, params={"site_id": site, "version_id": version_id}, files=malformed_dual)
            assert response.status_code == 404, response.text
            assert response.json()["detail"]["code"] == expected_code
        # Legacy callers still check the latest version; explicit preview checks only its selected draft.
        legacy = client.post(endpoint, params={"site_id": "demo"}, files=malformed_dual)
        current = client.post(endpoint, params={"site_id": "demo", "version_id": latest.id}, files=malformed_dual)
        assert legacy.status_code == current.status_code == 409
        old = client.post(endpoint, params={"site_id": "demo", "version_id": draft.id}, files=malformed_dual)
        assert old.status_code == 422, old.text
        assert "有效的 XLSX" in old.json()["detail"]
        preview = client.post(endpoint, params={"site_id": "demo", "version_id": draft.id}, files={
            "file": ("design.xlsx", workbook),
        })
        assert preview.status_code == 200, preview.text
        assert preview.json()["target"] == {
            "site_id": "demo", "project_id": project_id, "version_id": draft.id, "revision": draft.revision,
        }
        legacy_single = client.post(endpoint, params={"site_id": "demo"}, files={"file": ("design.xlsx", workbook)})
        assert legacy_single.status_code == 200, legacy_single.text
        assert "target" not in legacy_single.json()
        assert repository.workspace(project_id, draft.id).version == draft
        assert repository.workspace(project_id, latest.id).version == latest
        published = repository.publish(project_id, latest.id, DesignPublish(
            revision=latest.revision, expected_published_version_id=None, explicit_confirmation=True,
        )).version
        assert published.status == "published"
        rejected = client.post(endpoint, params={"site_id": "demo", "version_id": published.id}, files={
            "file": ("design.xlsx", workbook),
        })
        assert rejected.status_code == 409, rejected.text
        assert "草稿" in rejected.json()["detail"]
        assert repository.workspace(project_id, published.id).version == published
