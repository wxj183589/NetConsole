import os
from collections import Counter
from pathlib import Path
from uuid import uuid4

import pytest

from netconsole.core.database import Database
from netconsole.models.api.rail_ap_design import DesignData
from netconsole.repositories.ap_design_repository import ApDesignError, ApDesignRepository
from netconsole.services.rail_transit.ap_design_engineering import engineering_preview
from netconsole.services.rail_transit.ap_design_historical_geometry import preserve_legacy_geometry
from netconsole.services.rail_transit.ap_design_historical_import import prepare_historical_design


@pytest.fixture
def line9_workbook():
    source = os.environ.get("NETCONSOLE_LINE9_ENGINEERING_WORKBOOK")
    if not source:
        pytest.skip("Set NETCONSOLE_LINE9_ENGINEERING_WORKBOOK to the original 190-AP workbook")
    data, audit = prepare_historical_design(
        Path(source).read_bytes(),
        identity={"sha256": "b311e55d4b4d02833abd20e72406a3b68bf8f5cfd177c79b58d0d41962ee6b3d",
                  "full_name": "杭州地铁9号线二期", "source_version": "v1.0.2"},
        nodes=[], aliases={}, evidence=[],
    )
    assert audit["counts"] == {"left": 88, "right": 89, "stabling": 4, "depot_entry": 9}
    return data.model_dump()


def test_real_line9_workbook_engineering_projection(line9_workbook):
    data = line9_workbook
    result = engineering_preview(data, "real-line9")
    assert result["success"], result["issues"]
    assert [(len(axis["points"]), len(axis["anchors"]), len(axis["intervals"]))
            for axis in result["alignments"].values()] == [(88, 9, 8), (89, 9, 8)]
    assert sorted(len(axis["points"]) for axis in result["aux_alignments"].values()) == [2, 2, 9]
    plotted = Counter(point["id"] for axis in (*result["alignments"].values(), *result["aux_alignments"].values())
                      for point in axis["points"])
    assert plotted == Counter(point["id"] for point in data["points"])
    assert len(plotted) == 190
    assert all(point.get("mileage_m") is not None for point in data["points"])
    assert result["alignments"]["left"]["length_m"] == pytest.approx(9993.301)
    assert any(issue["code"] == "SOURCE_CHAINAGE_REVIEW" and issue["row"] == 18 for issue in result["issues"])
    for axis in result["alignments"].values():
        for point in axis["points"]:
            interval = next((row for row in axis["intervals"] if row["start_m"] <= point["position_m"] <= row["end_m"]), None)
            assert interval is not None
            assert interval["start_m"] <= point["position_m"] <= interval["end_m"]

    stations = {station["id"]: str(station["code"]) for station in data["stations"]}
    counts = {stations[station["id"]]: (station["left"], station["right"], station["stabling"], station["access"])
              for station in result["engineering_summary"]["stations"]}
    assert counts == {
        "22": (11, 12, 0, 9), "23": (11, 11, 0, 0), "24": (14, 14, 0, 0), "25": (13, 13, 4, 0),
        "26": (15, 15, 0, 0), "27": (14, 14, 0, 0), "28": (10, 10, 0, 0),
    }


def test_historical_auxiliary_and_ambiguous_point_keep_distinct_source_evidence():
    stabling, access, main = "存车线&折返线", "车辆段&停车场出入线", "左线正线段"
    data = {
        "left": {}, "right": {}, "stations": [{"id": "station", "code": "25", "name": "示例站"}],
        "auxiliary": [{"id": "stabling", "source_sheet": stabling}, {"id": "entry", "source_sheet": access}],
        "points": [], "chainages": [
            {"side": "left", "source_sheet": main, "source_row": 12, "before_m": 231, "after_m": 210},
            {"side": "left", "source_sheet": main, "source_row": 15, "before_m": 281, "after_m": 250, "requires_review": True},
        ],
    }
    for sheet, row, side, miles, auxiliary in (
        (stabling, 3, "left", 130, "stabling"), (stabling, 3, "right", 140, "stabling"),
        (stabling, 4, "left", 175, "stabling"), (stabling, 4, "right", 185, "stabling"),
        (access, 4, "shared", 0, "entry"), (access, 5, "shared", 260, "entry"),
        (main, 11, "left", 220, ""), (main, 12, "left", 245, ""),
        (main, 14, "left", 265, ""), (main, 15, "left", 300, ""),
    ):
        data["points"].append({"id": f"{side}:{row}", "source_sheet": sheet, "source_row": row, "side": side,
                               "mileage_m": miles, "auxiliary_id": auxiliary, "owner_station_id": "station"})
    rows = {
        stabling: [
            ["左线里程", *[None] * 5, "右线里程", *[None] * 5],
            [None, "25.示例站", *[None] * 5, "25.示例站", *[None] * 4],
            [None] * 11 + ["2条存车线"], [None] * 11 + ["2条存车线"],
        ],
        access: [["里程", None], ["车辆段入段线", None], ["CRDK0", "设计起点"], [0, None], [260, None], [300.25, "设计终点"]],
    }
    formulas = [{"name": main, "formulas": {
        "A11": {"formula": "=A10+C11"}, "A12": {"formula": "=A11+C12-21+1"},
        "A14": {"formula": "=A13+C14"}, "A15": {"formula": "=A14+C15-31"},
    }}]
    preserve_legacy_geometry(data, rows, formulas)
    left, right = data["auxiliary"][0]["source_tracks"]
    assert left["source_range"] == "A2:E4" and right["source_range"] == "G2:K4"
    assert left["point_ids"] == ["left:3", "left:4"] and right["point_ids"] == ["right:3", "right:4"]
    assert left["observed_start_m"] == 130 and right["observed_end_m"] == 185
    assert "start_m" not in left and "end_m" not in right
    [entry] = data["auxiliary"][1]["source_tracks"]
    assert (entry["start_m"], entry["end_m"], entry["observed_end_m"]) == (0, 300.25, 260)
    assert entry["chainage_prefix"] == "CRDK"
    assert entry["start_source"] == {"cell": "A3", "raw": "CRDK0"}
    assert data["left"]["source_projection_chainage_segments"] == {
        "left:11": {"before_equation_row": 12, "source_sheet": main, "source_range": "A11:A12", "source_row": 11, "mileage_m": 220},
    }


def test_workbook_geometry_backfill_requires_matching_snapshot_and_preserves_rows(tmp_path):
    database = Database(tmp_path / "devices.db")
    database.initialize()
    repo = ApDesignRepository(database)
    line = {"id": "entry", "name": "入段线"}
    point = {"id": str(uuid4()), "code": "A1", "auxiliary_id": "entry", "mileage_m": 0,
             "side": "shared", "direction": "not_applicable"}
    data = DesignData(rules={"source_workbook_identity": {"sha256": "a" * 64, "source_version": "V1"}},
                      auxiliary=[line], points=[point])
    created = repo.ingest_published_workbook("项目", data, apply=True)
    published_id, project_id = created["version_id"], created["project_id"]
    draft = repo.create_version(project_id, published_id)
    ids = [published_id, draft.version.id]
    updated = data.model_copy(update={"auxiliary": [{**line, "source_tracks": [{"id": "track"}]}]})
    preview = repo.backfill_workbook_geometry("项目", updated, version_ids=ids, apply=False)
    assert len(preview["versions"]) == 2
    with pytest.raises(ApDesignError, match="预览已失效"):
        repo.backfill_workbook_geometry("项目", updated, version_ids=ids, apply=True, expected_fingerprint="stale")
    changed = repo.backfill_workbook_geometry("项目", updated, version_ids=ids, apply=True, expected_fingerprint=preview["fingerprint"])
    assert len(changed["versions"]) == 2
    for version_id, revision in zip(ids, [2, 1], strict=True):
        version = repo.workspace(project_id, version_id).version
        assert version.revision == revision
        assert version.data.points == [point]
        assert version.data.auxiliary == updated.auxiliary
    assert repo.backfill_workbook_geometry("项目", updated, version_ids=ids, apply=False)["versions"] == []
