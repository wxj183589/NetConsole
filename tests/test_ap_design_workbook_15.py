from netconsole.services.rail_transit.ap_design_workbook_15 import supplement_line15_auxiliary


def _tables():
    return {
        "辅助股道": [
            [
                "左线里程", "车站", "距上个\nAP(米)", "数量", "AP编号", "轨旁AP归属区间",
                "右线里程", "车站", "距上个AP(米)", "数量", "AP编号", "备注",
            ],
            [None, "01.测试站", None, None, None, None, None, "01.测试站"],
            [0, None, 0, 1, None, None, 0, None, 0, 1, None, "2条存车线"],
            [160, None, 160, 0, None, None, None, None, None, None],
            [None, None, None, 1, None, None, None, None, None, 1],
        ],
        "附属进出线": [
            ["里程", "距上个AP(米)", "数量", "曲线半径", "曲线开始", "曲线终点", "AP编号", "轨旁AP归属区间", "长/短链"],
            ["试验车辆段入段线左线"],
            [0, 0, 1],
            [None, None, 1],
            ["试验停车场出入段线右线"],
            [150, 0, 1, 320, 100, 220, None, "01.测试站", "修正原文", "备注原文"],
            [None, None, 1],
        ],
        "库区记录": [
            [None, "位置", "布点原则", "布点坐标说明", "AP数量", "AP编号", "备注"],
            ["试验车辆段", "咽喉区", "就近覆盖", "见图样", 18, "CLD-YH01~18"],
            [None, "运用库", None, None, 4, "CLD-YYK01~04"],
            [None, None, None, None, 22],
        ],
        "原表统计": [
            [None, None, "左线\n（正线段）", "右线\n（正线段）", "存车线&折返线", None, None, None, None, None, None, "总数"],
            [None, "已设计AP数量", 1, 0, 2, None, None, None, None, None, None, 28],
        ],
    }


def _data():
    return {
        "rules": {},
        "points": [
            {"id": "main", "code": "Z01-01", "source_sheet": "主线"},
            {"id": "generic", "code": "GEN-01", "source_sheet": "库区记录"},
        ],
        "auxiliary": [{"id": "generic-line", "source_sheet": "库区记录"}],
    }


def test_supplement_grouped_auxiliary_sheets_retains_only_source_records():
    data = _data()
    issues = [{"code": "UNMAPPED_SHEET", "sheet": "附属进出线"}]
    supplement_line15_auxiliary(data, _tables(), issues, identity_scope="project")

    points = data["points"][1:]
    assert [point["quantity"] for point in points] == [1, 1, 1, 1, 18, 4]
    assert [point["side"] for point in points] == ["left", "right", "left", "right", "shared", "shared"]
    assert all(point["direction"] == "not_applicable" for point in points)
    assert points[0]["mileage_m"] == 0
    assert points[0]["auxiliary_id"] == points[1]["auxiliary_id"]
    assert points[0]["code"] == ""
    assert points[3]["owner_station_id"] == "01.测试站"
    assert points[3]["chainage_note"] == "修正原文"
    assert points[4]["code"] == "CLD-YH01~18"
    assert points[4]["drawing_location"] == "见图样"
    assert points[5]["location"] == "试验车辆段 / 运用库"
    assert len({point["id"] for point in points}) == len(points)
    assert len(data["auxiliary"]) == 5
    assert data["rules"]["source_quantity_summary"] == {
        "sheet": "原表统计", "row": 2, "declared": 28, "detail": 27,
    }
    assert [issue["code"] for issue in issues] == ["POINT_CODE_UNRESOLVED"] * 4 + ["SOURCE_QUANTITY_MISMATCH"]

    other_scope = _data()
    supplement_line15_auxiliary(other_scope, _tables(), [], identity_scope="other-project")
    assert not {point["id"] for point in other_scope["points"][1:]} & {point["id"] for point in points}


def test_partial_sheet_signature_keeps_generic_rows():
    data = _data()
    tables = _tables()
    del tables["附属进出线"]
    supplement_line15_auxiliary(data, tables, [], identity_scope="project")
    assert data == _data()
