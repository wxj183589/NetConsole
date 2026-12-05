import pytest

from netconsole.services.rail_transit.ap_design_calculation import ChainageAxis, DesignInputError, calculate_design


@pytest.fixture
def design():
    line = {
        "start_m": 0, "end_m": 2400, "curves": [], "environments": [],
        "ownership_boundaries": [{"from_station_id": "a", "to_station_id": "b", "mileage_m": 1400}],
    }
    return {
        "rules": {
            "end_clearance_m": 10, "min_spacing_m": 50, "target_spacing_m": 100, "max_spacing_m": 150,
            "variants": [{"radius_max_m": 400, "min_spacing_m": 50, "target_spacing_m": 80, "max_spacing_m": 100}],
        },
        "stations": [
            {"id": "a", "code": "22", "name": "A", "left_m": 500, "right_m": 500, "platform_length_m": 140},
            {"id": "b", "code": "23", "name": "B", "left_m": 1900, "right_m": 1900, "platform_length_m": 140},
        ],
        "left": {**line, "direction": "down", "prefix": "ZAP"},
        "right": {**line, "direction": "up", "prefix": "YAP"},
        "chainages": [], "auxiliary": [], "points": [],
    }


def test_generates_repeatable_side_coordinates_with_an_independent_owner_boundary(design):
    design["left"]["curves"] = [{"start_m": 800, "end_m": 1200, "radius_m": 350}]
    result = calculate_design(design, scope="project")
    assert result == calculate_design(design, scope="project")
    assert result["issues"] == []
    left = [point for point in result["points"] if point["side"] == "left"]
    right = [point for point in result["points"] if point["side"] == "right"]
    assert left[0]["code"] == "ZAP22-01" and left[0]["direction"] == "down"
    assert right[0]["code"] == "YAP22-01" and right[0]["direction"] == "up"
    assert {420, 580, 1820, 1980}.issubset({point["mileage_m"] for point in left})
    curve = [point["mileage_m"] for point in left if 800 <= point["mileage_m"] <= 1200]
    assert set(b - a for a, b in zip(curve, curve[1:])) == {80}
    interval = [point for point in left if point["from_station_id"] and point["to_station_id"]]
    assert len({point["interval_id"] for point in interval}) == 1
    assert {point["owner_station_id"] for point in interval} == {"a", "b"}
    assert all(point["owner_station_id"] == ("a" if point["continuous_m"] < 1400 else "b") for point in interval)


def test_preserves_manual_imported_and_quantity_only_auxiliary_points(design):
    manual = {"id": "manual", "code": "ZAP22-01", "side": "left", "mileage_m": 700, "source": "manual", "locked": True}
    auxiliary = {"id": "aux", "code": "C01", "side": "left", "quantity": 3, "source": "import", "auxiliary_id": "yard"}
    design["points"] = [manual, auxiliary]
    result = calculate_design(design)
    assert result["issues"] == []
    assert {point["id"]: point for point in result["points"]}["manual"] == {**manual, "continuous_m": 700}
    assert auxiliary in result["points"]
    assert len({point["code"] for point in result["points"]}) == len(result["points"])


def test_reports_fixed_spacing_conflicts_without_overwriting_existing_points(design):
    design["points"] = [{"id": "manual", "code": "manual", "side": "left", "mileage_m": 421, "source": "manual"}]
    result = calculate_design(design)
    assert result["points"] == design["points"]
    assert result["issues"][0]["code"] == "SPACING_CONFLICT"


def test_distinguishes_repeated_and_skipped_engineering_chainage():
    repeated = ChainageAxis(1000, 2500, [{"before_m": 1500, "after_m": 1400}])
    assert repeated.coordinate(1450, 1, "AP") == 450
    assert repeated.coordinate(1450, 2, "AP") == 550
    assert repeated.mileage(500) == (1400, 2)
    with pytest.raises(DesignInputError, match="指定长短链段号"):
        repeated.coordinate(1450, None, "AP")
    skipped = ChainageAxis(1000, 2500, [{"before_m": 1500, "after_m": 1600}])
    assert skipped.coordinate(1650, None, "AP") == 550
    with pytest.raises(DesignInputError, match="超出线路范围"):
        skipped.coordinate(1550, None, "AP")
