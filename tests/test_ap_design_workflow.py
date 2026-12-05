from copy import deepcopy

from netconsole.core.ap_design_geometry import station_center
from netconsole.core.ap_design_workflow import engineering_impact, engineering_workflow_error
from netconsole.services.rail_transit.ap_design_quantity_summary import engineering_quantity_summary


def test_summary_counts_unique_points_and_manual_facilities_with_direction_split():
    left = {"id": "l", "side": "left", "owner_station_id": "s"}
    right = {"id": "r", "side": "right", "owner_station_id": "s"}
    data = {
        "stations": [{"id": "s", "name": "乙站", "shared_center_m": 200}],
        "regions": [{"id": "depot", "name": "西车辆段", "type": "depot"},
                    {"id": "yard", "name": "北停车场", "type": "parking_yard"}],
        "auxiliary": [{"id": "a", "region_id": "depot", "type": "depot_entry"},
                      {"id": "b", "region_id": "depot", "type": "depot_exit"},
                      {"id": "c", "type": "stabling"}],
        "facility_counts": [{"id": "f1", "region_id": "depot", "indoor_count": 8, "yard_count": 2},
                            {"id": "f2", "region_id": "yard", "indoor_count": 2, "yard_count": 1}],
        "points": [left, left, right, {"id": "in", "auxiliary_id": "a", "owner_station_id": "s"},
                   {"id": "out", "auxiliary_id": "b", "quantity": 2},
                   {"id": "stable", "auxiliary_id": "c", "owner_station_id": "s"},
                   {"id": "inactive", "side": "right", "active": False}],
    }
    alignments = {
        side: {"anchors": [{"id": "s", "kind": "station", "position_m": 100}],
               "points": [{"id": uid, "position_m": value}]}
        for side, uid, value in [("left", "l", 90), ("right", "r", 110)]
    }
    assert engineering_workflow_error(data) == ""
    result = engineering_quantity_summary(data, alignments)
    assert (result["total"], result["point_total"], result["manual_total"]) == (19, 6, 13)
    assert [(row["type"], row["count"]) for row in result["access"]] == [("depot_entry", 1), ("depot_exit", 2)]
    station = result["stations"][0]
    assert (station["left_low"], station["right_high"], station["count"]) == (1, 1, 4)
    assert all(not row["point_ids"] for row in result["totals"] if row["source"] == "manual")
    data["auxiliary"][0]["type"] = "operations"
    assert "一种数量来源" in engineering_workflow_error(data)


def test_station_shared_mileage_and_impact_keep_geometry_independent_of_cad_coordinates():
    station = {"id": "s", "shared_center_m": 600, "left_m": 610}
    before = {
        "project_engineering": {"cad_origin": {"x": -24000, "y": 188888, "unit": "mm", "crs": "local"}},
        "stations": [station], "left": {"curves": []}, "right": {"curves": []},
        "points": [{"id": "l", "side": "left", "mileage_m": 620}, {"id": "r", "side": "right", "mileage_m": 630}],
    }
    after = deepcopy(before)
    after["left"]["curves"].append({"start_m": 600, "end_m": 650, "length_m": 49, "curve_direction": "left"})
    assert station_center(station, "left") == 610
    assert station_center(station, "right") == 600
    assert engineering_workflow_error(before) == ""
    assert engineering_impact(before, after) == {"changed_sections": ["left"], "affected_point_ids": ["l"]}
    assert after["points"] == before["points"]
    after["project_engineering"]["cad_origin"]["x"] = 42
    assert engineering_impact(before, after)["affected_point_ids"] == ["l", "r"]
