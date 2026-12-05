from copy import deepcopy

import pytest

from netconsole.core.ap_design_geometry import ChainageAxis, DesignInputError, align_geometry, assign_intervals, engineering_references
from netconsole.services.rail_transit.ap_design_calculation import generate_auxiliary
from netconsole.services.rail_transit.ap_design_engineering import engineering_preview


@pytest.fixture
def design():
    line = {"start_m": 1000, "end_m": 2500, "low_endpoint_name": "西站（延长线）", "high_endpoint_name": "车辆段方向"}
    return {
        "left": {**line, "direction": "down"}, "right": {**line, "direction": "up"},
        "rules": {"min_spacing_m": 80, "target_spacing_m": 100, "max_spacing_m": 120},
        "stations": [
            {"id": "st2", "name": "乙站", "left_m": 2000, "right_m": 2000},
            {"id": "st1", "name": "甲站", "left_m": 1300, "right_m": 1300, "station_uid": "org1"},
        ],
        "chainages": [], "chainage_segments": [], "points": [], "auxiliary": [], "regions": [],
    }


def test_termini_are_ordered_by_chainage_and_share_no_fake_station_ids(design):
    down = align_geometry(design, "left", "p")[2]
    up = align_geometry(design, "right", "p")[2]
    assert [row["name"] for row in down] == ["西站（延长线）—甲站区间", "甲站—乙站区间", "乙站—车辆段方向区间"]
    assert [row["from_id"] for row in down] == ["st1", "st2", "design-endpoint:left:high"]
    assert [row["from_id"] for row in up] == ["design-endpoint:right:low", "st1", "st2"]
    assert down[1]["id"] == up[1]["id"]
    design["left"]["low_endpoint_name"] = "车辆基地西侧"
    renamed = align_geometry(design, "left", "p")[2]
    assert renamed[0]["id"] == down[0]["id"]
    assert renamed[0]["name"] == "车辆基地西侧—甲站区间"
    design["stations"][1]["left_m"] = 1000
    assert len(align_geometry(design, "left", "p")[2]) == 2


def test_three_explicit_segments_resolve_repeated_boundary_and_detect_invalid_references(design):
    design["chainages"] = [
        {"side": "left", "before_m": 1500, "after_m": 1400},
        {"side": "left", "before_m": 1900, "after_m": 1950},
    ]
    design["chainage_segments"] = [
        {"side": "left", "id": f"seg-{number}", "number": number, "start_m": start, "end_m": end,
         "start_segment": number, "end_segment": number}
        for number, start, end in [(10, 1000, 1500), (20, 1400, 1900), (30, 1950, 2500)]
    ]
    axis = ChainageAxis.for_alignment(design, "left")
    assert axis.coordinate(1500, 10, "AP") == axis.coordinate(1400, 20, "AP") == 500
    assert axis.coordinate(1450, 10, "AP") == 450
    assert axis.coordinate(1450, 20, "AP") == 550
    assert axis.mileage(1000) == (1950, 30)
    with pytest.raises(DesignInputError):
        axis.coordinate(1450, None, "AP")
    design["chainage_segments"][1]["start_segment"] = 99
    with pytest.raises(DesignInputError, match="起止分段号"):
        ChainageAxis.for_alignment(design, "left")


def test_design_assignments_preserve_explicit_references_and_statistical_drilldown(design):
    point = {"side": "left", "direction": "down", "owner_station_id": "st1", "mileage_m": 1100, "active": True}
    design["points"] = [
        {**point, "id": "terminal"}, {**point, "id": "explicit", "interval_id": "given"},
        {**point, "id": "excluded", "active": False}, {**point, "id": "unset", "interval_source": "unassigned_manual"},
    ]
    assign_intervals(design, "p")
    terminal, explicit, _, unset = design["points"]
    assert terminal["from_station_id"] == "" and terminal["to_station_id"] == "st1"
    assert explicit["interval_id"] == "given" and "interval_id" not in unset
    result = engineering_preview(design, "p")
    assert result["statistics"]["total"] == 3
    assert result["statistics"]["by_owner"][0]["point_ids"] == ["terminal", "explicit", "unset"]
    assert result["statistics"]["station_count"] == 1


def test_independent_yard_and_depot_lines_and_region_statistics(design):
    design["regions"] = [
        {"id": "yard", "name": "停车场", "type": "parking_yard"},
        {"id": "depot", "name": "车辆段", "type": "depot"},
    ]
    design["auxiliary"] = [
        {"id": f"line-{index}", "region_id": area, "type": "stabling", "name": f"存车线 {index}", "length_m": 200,
         "positioning": "local", "rules": deepcopy(design["rules"])}
        for index, area in enumerate(("yard", "yard", "depot", "depot"))
    ]
    used = set()
    for line in design["auxiliary"]:
        design["points"].extend(generate_auxiliary(line, [], "p", used))
    result = engineering_preview(design, "p")
    assert engineering_references(design) == ""
    assert len({point["id"] for point in design["points"]}) == 12
    assert len(result["aux_alignments"]) == 4
    stats = result["statistics"]
    assert (stats["total"], stats["auxiliary"], stats["auxiliary_count"]) == (12, 12, 4)
    assert [region["count"] for region in stats["by_region"]] == [6, 6]
    for row in stats["by_auxiliary"]:
        assert (row["length_m"], row["average_spacing_m"], row["compliant"]) == (200, 100, 2)
    design["auxiliary"].pop()
    assert "AP 点位" in engineering_references(design)
