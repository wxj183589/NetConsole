from copy import deepcopy
from types import SimpleNamespace

import pytest

from netconsole.core.ap_design_geometry import (
    ChainageAxis, DesignInputError, align_geometry, assign_intervals, engineering_publication_issue,
    engineering_references,
)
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


def test_actual_ap_uses_same_engineering_axis_without_fabricating_position(design):
    design["left"]["chainage_prefix"] = "ZDK"
    assignment = SimpleNamespace(area_type="section", direction="down")
    mileage = SimpleNamespace(valid=True, line_type="ZDK", meters=1301.25)
    actual = SimpleNamespace(ap_uuid="actual", mileage=mileage, assignment=assignment, station_affiliation_status="confirmed")
    missing = SimpleNamespace(**{**vars(actual), "ap_uuid": "missing", "mileage": None})
    conflict = SimpleNamespace(**{**vars(actual), "ap_uuid": "conflict", "station_affiliation_status": "conflict"})
    result = engineering_preview(design, "p", actual_aps=[actual, missing, conflict])
    assert result["actual_positions"] == {"actual": {"side": "left", "position_m": 301.25}}


def test_missing_station_geometry_keeps_valid_axes_and_reports_review(design):
    design["stations"].append({
        "id": "business-station", "name": "业务归属站", "code": "13", "station_uid": "org13",
        "business_only": True,
    })
    design["points"] = [
        {"id": "left-point", "side": "left", "direction": "down", "mileage_m": 1100, "active": True},
        {"id": "right-point", "side": "right", "direction": "up", "mileage_m": 1100, "active": True},
    ]

    result = engineering_preview(design, "p")

    assert result["success"]
    assert set(result["alignments"]) == {"left", "right"}
    assert all(len(axis["points"]) == 1 for axis in result["alignments"].values())
    assert [(issue["side"], issue["code"]) for issue in result["issues"][:2]] == [
        ("left", "STATION_GEOMETRY_NOT_REQUIRED"), ("right", "STATION_GEOMETRY_NOT_REQUIRED"),
    ]
    assert all("不参与主线几何锚定" in issue["message"] for issue in result["issues"][:2])


def test_missing_mainline_station_is_not_silently_ignored(design):
    design["stations"].append({"id": "missing-mainline", "name": "缺资料正线站", "station_type": "station"})
    result = engineering_preview(design, "p")

    assert result["success"]
    assert set(result["alignments"]) == {"left", "right"}
    diagnostics = [issue for issue in result["issues"] if issue["station_id"] == "missing-mainline"]
    assert {(issue["side"], issue["severity"]) for issue in diagnostics} == {
        ("left", "error"), ("right", "error"),
    }
    assert all("正线节点" in issue["message"] for issue in diagnostics)


def test_non_mainline_station_does_not_block_segment_publication(design):
    design["chainage_segments"] = [
        {"id": "left-segment", "side": "left", "number": 1, "start_m": 1000, "end_m": 2500},
        {"id": "right-segment", "side": "right", "number": 1, "start_m": 1000, "end_m": 2500},
    ]
    design["stations"].append({
        "id": "depot", "name": "车辆段", "node_type": "depot", "participates_in_direction": False,
    })

    engineering_publication_issue({**design, "points": []})


def test_documented_auxiliary_turnouts_project_without_inventing_missing_connections(design):
    design["auxiliary"] = [
        {"id": "stabling", "name": "存车线", "type": "stabling", "positioning": "chainage",
         "chainage_prefix": "ZDK", "start_m": 1500, "end_m": 1800, "start_connection_side": "left",
         "start_connection_m": 1500, "connection_mode": "single"},
        {"id": "turnback", "name": "折返线", "type": "turnback", "positioning": "chainage",
         "chainage_prefix": "ZDK", "start_m": 1900, "end_m": 2100, "start_connection_side": "left",
         "start_connection_m": 1900, "end_connection_side": "right", "end_connection_m": 2100,
         "connection_mode": "double"},
        {"id": "missing", "name": "未确认连接", "type": "stabling", "positioning": "chainage",
         "chainage_prefix": "ZDK", "start_m": 1200, "end_m": 1300},
    ]
    design["left"]["chainage_prefix"] = design["right"]["chainage_prefix"] = "ZDK"
    design["points"] = [{"id": "aux-ap", "auxiliary_id": "stabling", "mileage_m": 1600,
                          "side": "shared", "active": True}]
    projected = engineering_preview(design, "p")["connected_auxiliary_tracks"]
    assert [row["id"] for row in projected] == ["stabling", "turnback"]
    assert (projected[0]["start_position_m"], projected[0]["end_position_m"]) == (500, 800)
    assert projected[0]["end_connection_position_m"] is None
    assert projected[0]["points"] == [{"id": "aux-ap", "position_m": 600}]
    assert projected[1]["end_side"] == "right"


def test_observed_left_and_right_stabling_spans_use_mainline_chainage_without_turnouts(design):
    station = design["stations"][1]["id"]
    tracks = []
    for side in ("left", "right"):
        tracks.append({"id": f"{side}-storage", "name": f"{side}存车线", "side": side,
                       "station_id": station, "point_ids": [f"{side}-1", f"{side}-2"],
                       "observed_start_m": 1450, "observed_end_m": 1600})
        design["points"].extend({"id": f"{side}-{index}", "side": side,
                                 "auxiliary_id": "storage", "owner_station_id": station,
                                 "mileage_m": mileage, "active": True}
                                for index, mileage in ((1, 1450), (2, 1600)))
    design["auxiliary"] = [{"id": "storage", "name": "存车线", "type": "stabling",
                            "source_tracks": tracks}]
    projected = engineering_preview(design, "p")["connected_auxiliary_tracks"]
    assert [(row["id"], row["start_side"], row["start_position_m"], row["end_position_m"])
            for row in projected] == [("left-storage", "left", 450, 600),
                                      ("right-storage", "right", 450, 600)]
    assert all(row["bounds_source"] == "observed_points" and "start_connection_position_m" not in row
               and row["station_id"] == station and len(row["points"]) == 2 for row in projected)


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
    design["stations"][1]["platform_length_m"] = 100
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


def test_missing_station_edges_remain_reference_only(design):
    design["points"] = [{"id": "reference", "side": "left", "direction": "down", "mileage_m": 1100}]
    intervals = align_geometry(design, "left", "p")[2]
    assert all(row["boundary_source"] == "station_center_reference" for row in intervals)
    assign_intervals(design, "p")
    assert "interval_id" not in design["points"][0]


def test_imported_interval_identity_is_preserved_in_projection_and_save_assignment(design):
    design["points"] = [{"id": "imported", "side": "left", "direction": "down", "mileage_m": 1500,
                         "interval_id": "workbook-id", "interval_source": "workbook_station_chainage",
                         "from_station_id": "st1", "to_station_id": "st2"}]
    mapped = engineering_preview(design, "p")["alignments"]["left"]["points"][0]
    assert mapped["interval_id"] == "workbook-id"
    assign_intervals(design, "p")
    assert design["points"][0]["interval_id"] == "workbook-id"


def test_known_station_edges_produce_real_terminal_and_between_station_spans(design):
    for station in design["stations"]:
        station["platform_length_m"] = 100
    intervals = align_geometry(design, "left", "p")[2]
    assert [(row["start_m"], row["end_m"]) for row in intervals] == [
        (0, 250), (350, 950), (1050, 1500),
    ]
    assert all(row["boundary_source"] == "station_boundary" for row in intervals)
    design["points"] = [{"id": "platform", "side": "left", "direction": "down", "mileage_m": 1300}]
    assign_intervals(design, "p")
    assert "interval_id" not in design["points"][0]


def test_curve_crosses_intervals_without_losing_source_or_inventing_ownership(design):
    design["left"]["curves"] = [{"start_m": 1200, "end_m": 2200, "radius_m": 450}]
    design["left"]["ownership_boundaries"] = [{
        "from_station_id": "st1", "to_station_id": "st2", "mileage_m": 1600,
    }]
    result = engineering_preview(design, "p")
    left = result["alignments"]["left"]
    right = result["alignments"]["right"]
    assert len(left["intervals"]) == len(right["intervals"]) == 3
    curves = [row for row in left["ranges"] if row["kind"] == "curve"]
    assert [(row["start_m"], row["end_m"]) for row in curves] == [(200, 300), (300, 1000), (1000, 1200)]
    assert len({row["source_id"] for row in curves}) == 1
    assert [(row["owner_station_id"], row["source"]) for row in left["ownership_segments"]] == [
        ("st1", "terminal_adjacent"), ("st1", "explicit"), ("st2", "explicit"), ("st2", "terminal_adjacent"),
    ]
    assert right["ownership_segments"][1]["source"] == "pending"


def test_existing_ap_owner_colors_only_observed_span(design):
    design["points"] = [
        {"id": uid, "side": "left", "direction": "down", "mileage_m": mileage,
         "owner_station_id": owner, "active": True}
        for uid, mileage, owner in (("a", 1450, "st1"), ("b", 1500, "st1"),
                                    ("c", 1800, "st2"), ("d", 1900, "st2"))
    ]
    segments = engineering_preview(design, "p")["alignments"]["left"]["ownership_segments"]
    observed = [row for row in segments if row["source"] == "observed_points"]
    assert [(row["start_m"], row["end_m"], row["tone"]) for row in observed] == [
        (450, 500, "green"), (800, 900, "orange"),
    ]
    assert segments[1]["source"] == "pending"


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
