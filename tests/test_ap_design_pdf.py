import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.backend.api.rail_ap_design_router import router
from netconsole.core.ap_design_geometry import geometry_interval_names
from netconsole.models.api.rail_ap_design import DesignData
from netconsole.services.export.common_exporters import ExportCancelled
from netconsole.services.export.export_handlers import run_generic_export_handler
from netconsole.services.export.export_job import ExportJob
from netconsole.services.rail_transit.ap_design_engineering import engineering_preview
from netconsole.services.rail_transit.ap_design_pdf import _point_mileage, write_design_pdf


def _payload(scope, **selection):
    return {
        "project_name": "正式工程报告", "project_id": "test-rail", "version": 2, "version_status": "published",
        "data": {
            "rules": {},
            "stations": [
                {"id": "first", "name": "一号站", "left_m": 100, "right_m": 100},
                {"id": "second", "name": "二号站", "left_m": 500, "right_m": 500},
            ],
            "left": {"start_m": 0, "end_m": 800, "direction": "down", "curves": [{"start_m": 160, "end_m": 240, "radius_m": 600}]},
            "right": {"start_m": 0, "end_m": 800, "direction": "up"}, "chainages": [],
            "regions": [{"id": "depot", "name": "车辆段", "type": "depot"}],
            "auxiliary": [{"id": "entry", "name": "入段线", "type": "depot_entry", "region_id": "depot", "station_id": "first"}],
            "facility_counts": [{"region_id": "depot", "indoor_count": 4, "yard_count": 1}],
            "points": [
                {"id": "left", "side": "left", "direction": "down", "code": "ZAP1-01", "mileage_m": 191.925,
                 "distance_to_prev_m": 99.9250000000029, "distance_to_prev_display_m": "99.925", "owner_station_id": "first", "interval_id": "formal"},
                {"id": "right", "side": "right", "direction": "up", "code": "YAP2-01", "mileage_m": 250, "owner_station_id": "second", "interval_id": "formal"},
                {"id": "aux", "side": "shared", "direction": "not_applicable", "code": "CRD-AP1-01", "mileage_m": 0,
                 "auxiliary_id": "entry", "chainage_prefix": "CRDK"},
            ],
        },
        "selection": {"scope": scope, **selection},
        "interval_labels": {"left": "一号站—二号站", "right": "一号站—二号站"},
    }


@pytest.mark.parametrize("scope,selection,count", [
    ("all", {}, 3), ("station", {"station_id": "first"}, 2), ("interval", {"interval_id": "formal"}, 2),
    ("conditions", {}, 0), ("facilities", {}, 0),
])
def test_pdf_export_generates_selectable_text_pages_and_respects_selection(tmp_path, scope, selection, count):
    job = ExportJob("report", "ap_design_pdf", "demo", str(tmp_path / "final.pdf"),
                    params={"payload": _payload(scope, **selection)}, tmp_path=str(tmp_path / "temp.part"))
    result = run_generic_export_handler(job)
    content = (tmp_path / "final.pdf").read_bytes()
    assert result["row_count"] == count
    assert content.startswith(b"%PDF-") and content.rstrip().endswith(b"%%EOF")
    assert re.search(rb"/Type\s*/Page\b", content) and b"/ToUnicode" in content
    assert not re.search(rb"/Subtype\s*/Image\b", content)
    assert not (tmp_path / "temp.part").exists()


def test_pdf_export_retains_precise_mileage_and_cancellation_does_not_create_file(tmp_path):
    assert _point_mileage({"mileage_m": 46765.4935, "side": "left"}) == "ZDK46+765.4935"
    assert _point_mileage({"mileage_m": 0, "auxiliary_id": "route", "chainage_prefix": "CRDK"}) == "CRDK0+000"
    target = tmp_path / "cancelled.pdf"
    with pytest.raises(ExportCancelled):
        write_design_pdf(target, _payload("all"), should_cancel=lambda: True)
    assert not target.exists()


def test_facilities_pdf_limits_counts_to_selected_region(tmp_path, monkeypatch):
    payload = _payload("facilities", region_id="depot")
    data = payload["data"]
    data["regions"].append({"id": "yard", "name": "停车场", "type": "parking_yard"})
    data["auxiliary"].append({"id": "yard-line", "name": "停车场入线", "type": "yard_access", "region_id": "yard"})
    data["facility_counts"].append({"region_id": "yard", "indoor_count": 27})
    tables = {}
    monkeypatch.setattr("netconsole.services.rail_transit.ap_design_pdf._Plan.table",
                        lambda _self, title, _headings, rows, _widths: tables.update({title: rows}))
    write_design_pdf(tmp_path / "regional.pdf", payload)
    assert tables["车辆段与停车场"] == [("车辆段", 4, 1, 0, 5, "")]
    assert tables["出入线路"] == [("入段线", 1)]
    assert tables["工程数量汇总"][-1] == ("区域 AP 合计", 6, "去重后合计")


def test_pdf_endpoint_validates_scope_and_queues_saved_revision(monkeypatch):
    calls = []
    payload = _payload("all")
    payload["data"]["rules"]["workbook_source"] = {"sheets": ["private source structure"]}
    workspace = SimpleNamespace(
        version=SimpleNamespace(data=DesignData(**payload["data"]), number=2, status="published", revision=3),
        project=SimpleNamespace(name="正式工程报告"), point_interval_labels=payload["interval_labels"],
    )
    monkeypatch.setattr("netconsole.backend.api.rail_ap_design_router.get_project", lambda *_: workspace)

    def enqueue(site, project, version, data, *, pdf):
        calls.append((site, project, version, data, pdf))
        return {"task_id": "engineering-report"}

    app = FastAPI()
    app.include_router(router, prefix="/api")
    for dependency in router.dependencies:
        app.dependency_overrides[dependency.dependency] = lambda: None
    app.state.rail_transit_web_application_service = SimpleNamespace(start_ap_design_export=enqueue)
    derived_id = next(iter(geometry_interval_names(workspace.version.data.model_dump(), "test-rail")["left"]))
    with TestClient(app) as client:
        target = "/api/rail-transit/ap-design/projects/test-rail/versions/design-v2/export-pdf?site_id=demo"
        assert client.post(target, json={"scope": "station", "station_id": "unknown"}).status_code == 422
        assert client.post(target, json={"scope": "interval", "interval_id": "unknown"}).status_code == 422
        assert client.post(target, json={"scope": "facilities", "region_id": "unknown"}).status_code == 422
        stale = client.post(target, json={"scope": "all", "revision": 2})
        assert stale.status_code == 409 and stale.json()["detail"]["code"] == "AP_DESIGN_STALE_REVISION"
        assert calls == []
        assert client.post(target, json={"scope": "interval", "interval_id": "formal"}).json() == {"task_id": "engineering-report"}
        assert client.post(target, json={"scope": "interval", "interval_id": derived_id, "revision": 3}).status_code == 200
        assert client.post(target, json={"scope": "facilities", "region_id": "depot", "revision": 3}).status_code == 200
        data_with_pending_chainage = workspace.version.data.model_dump()
        data_with_pending_chainage["rules"]["source_workbook_identity"] = {"sha256": "a" * 64}
        data_with_pending_chainage["chainages"] = [{
            "side": "left", "before_m": 370, "after_m": 340, "source_sheet": "左线正线段",
            "source_row": 18, "requires_review": True,
        }]
        assert "left" not in geometry_interval_names(data_with_pending_chainage, "test-rail")
        preview = engineering_preview(data_with_pending_chainage, "test-rail")
        preview_interval = preview["alignments"]["left"]["intervals"][0]["id"]
        assert preview_interval not in geometry_interval_names(data_with_pending_chainage, "test-rail")["right"]
        workspace.version.data = DesignData(**data_with_pending_chainage)
        assert client.post(target, json={"scope": "interval", "interval_id": preview_interval, "revision": 3}).status_code == 200
    [(site, project, version, data, pdf), (_, _, _, _, geometry_pdf), (_, _, _, _, facility_pdf),
     (_, _, _, _, pending_chainage_pdf)] = calls
    assert (site, project, version) == ("demo", "正式工程报告", 2)
    assert "workbook_source" not in data["rules"]
    assert pdf["revision"] == 3 and pdf["version_status"] == "published" and pdf["selection"]["interval_id"] == "formal"
    assert geometry_pdf["selection"]["interval_id"] == derived_id
    assert facility_pdf["selection"]["region_id"] == "depot"
    assert pending_chainage_pdf["selection"]["interval_id"] == preview_interval
