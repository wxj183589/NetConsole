import io
import zipfile

import pytest
from openpyxl import Workbook, load_workbook

from netconsole.services.rail_transit.ap_design_workbook import (
    read_design_workbook,
    write_design_workbook,
)


def workbook_bytes(workbook):
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def test_distance_column_prefers_cache_and_evaluates_uncached_scalar_formula():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "左线正线段"
    sheet.append(["左线里程", "车站", "距上个\nAP(米)", "数量", "AP编号"])
    sheet.append([100, None, 130, 1, "ZAP01-01"])
    sheet.append([199.925, None, "=$A3-$A$2", 1, "ZAP01-02"])
    sheet.append([200, None, "=A4-A4", 1, "ZAP01-03"])
    sheet.append([300, None, "=SUM(A4,A5)", 1, "ZAP01-04"])
    content = add_cached_result(workbook_bytes(workbook), 1, "A4-A4", 20)
    result = read_design_workbook(content)
    points = result["data"]["points"]
    assert [point.get("distance_to_prev_m") for point in points] == [130, pytest.approx(99.925), 20, None]
    formulas = result["layout"]["sheets"][0]["formulas"]
    assert formulas["C3"]["cached"] is None
    assert formulas["C3"]["evaluated"] == pytest.approx(99.925)
    assert formulas["C4"]["cached"] == 20
    assert "display_decimal" not in formulas["C4"]
    assert any(item["code"] == "FORMULA_UNRESOLVED" and item["field"] == "C5" for item in result["issues"])


def test_distance_decimal_display_retains_raw_formula_cache_without_global_rounding():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "左线正线段"
    sheet.append(["左线里程", "车站", "距上个\nAP(米)", "数量", "AP编号"])
    sheet.append([46875, None, 130, 1, "ZAP01-01"])
    sheet.append(["=A2+99.925", None, "=A3-A2", 1, "ZAP01-02"])
    sheet.append([47000, None, 0.123456789012345, 1, "ZAP01-03"])
    sheet.append([47001, None, "=0.123456789012345+0", 1, "ZAP01-04"])
    content = workbook_bytes(workbook)
    for formula, cache in (
        ("A2+99.925", "46974.925000000003"),
        ("A3-A2", "99.9250000000029"),
        ("0.123456789012345+0", "0.123456789012345"),
    ):
        content = add_cached_result(content, 1, formula, cache)
    result = read_design_workbook(content)
    _, noisy, literal, precise_formula = result["data"]["points"]
    assert noisy["distance_to_prev_m"] == 99.9250000000029
    assert noisy["distance_to_prev_display_m"] == "99.925"
    assert literal["distance_to_prev_m"] == 0.123456789012345
    assert "distance_to_prev_display_m" not in literal
    assert precise_formula["distance_to_prev_display_m"] == "0.123456789012345"


def test_distance_formula_display_keeps_verified_decimal_text_bounded():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "左线正线段"
    sheet.append(["左线里程", "车站", "距上个AP(米)", "数量", "AP编号"])
    formulas = (("1E-200*1E-200", 0), ("1E100+0", "1e100"), ("1E-100+0", "1e-100"))
    for index, (formula, _) in enumerate(formulas, 1):
        sheet.append([100 + index, None, f"={formula}", 1, f"ZAP01-{index:02d}"])
    content = workbook_bytes(workbook)
    for formula, cache in formulas:
        content = add_cached_result(content, 1, formula, cache)
    points = read_design_workbook(content)["data"]["points"]
    assert [point.get("distance_to_prev_m") for point in points] == [0, 1e100, 1e-100]
    assert all("distance_to_prev_display_m" not in point for point in points)


def add_cached_result(content, sheet, formula, expected):
    target = f"xl/worksheets/sheet{sheet}.xml"
    source = io.BytesIO(content)
    output = io.BytesIO()
    with (
        zipfile.ZipFile(source) as incoming,
        zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as outgoing,
    ):
        for path in incoming.namelist():
            data = incoming.read(path)
            if path == target:
                empty = f"<f>{formula}</f><v></v>".encode()
                assert empty in data
                data = data.replace(
                    empty, f"<f>{formula}</f><v>{expected}</v>".encode()
                )
            outgoing.writestr(path, data)
    return output.getvalue()


def test_historical_formats_and_cached_formula_evidence():
    workbook = Workbook()
    workbook.active.title = "封面"
    stations = workbook.create_sheet("站点信息")
    stations.append(
        ["序号", "车站名称", "车站形式", "地理位置", "换乘线路", "站台长度备注"]
    )
    stations.append(["22", "测试站", "高架岛式", "测试坐标", "R2", "保留原始备注"])
    left = workbook.create_sheet("左线正线段")
    left.append(["AP编号", "里程", "归属车站", "原始说明", "方向"])
    left.append(["ZAP22-01", "=24000+200", "测试站", "凭证 A", "下行"])
    left.append(["ZAP22-02", "=24100+50", None, "凭证 B", "下行"])
    left.merge_cells("C2:C3")
    right = workbook.create_sheet("右线正线段")
    right.append(["AP编号", "里程", "归属车站", "方向"])
    right.append(["YAP22-01", "YDK24+180", "未登记站", "上行"])
    special = workbook.create_sheet("车辆段&停车场出入线（双线部署）")
    special.append(["AP编号", "公里标", "线别", "方向"])
    special.append(["C-01", "CDK2+150", "共用", "不适用"])
    workbook.create_sheet("咽喉区&运用库")["A1"] = "原始场段"
    adjustments = workbook.create_sheet("AP归属区间 (调整)")
    adjustments.append(["序号", "调整日期", "左线小里程方向数量", "调整说明"])
    adjustments.append([22, "2024-01-02", 7, "保留拆分"])
    workbook.create_sheet("工程附注")["A1"] = "未知字段须保留"
    content = add_cached_result(workbook_bytes(workbook), 3, "24000+200", 24200)
    result = read_design_workbook(content, identity_scope="fixture")
    station = result["data"]["stations"][0]
    assert (station["code"], station["environment"], station["platform_type"]) == (
        "22",
        "elevated",
        "island",
    )
    assert station["remark"] == "保留原始备注"
    by_code = {row["code"]: row for row in result["data"]["points"]}
    assert by_code["ZAP22-01"]["mileage_m"] == 24200
    assert by_code["ZAP22-01"]["source_extra_fields"] == {"原始说明": "凭证 A"}
    assert by_code["ZAP22-02"]["mileage_m"] is None
    assert (
        by_code["ZAP22-01"]["owner_station_id"]
        == by_code["ZAP22-02"]["owner_station_id"]
        == station["id"]
    )
    assert by_code["YAP22-01"]["original_owner_station_id"] == "未登记站"
    assert by_code["YAP22-01"]["owner_station_id"] == ""
    assert by_code["C-01"]["source_area"] == "车辆段&停车场出入线（双线部署）"
    [line] = result["data"]["auxiliary"]
    assert line["id"] == by_code["C-01"]["auxiliary_id"]
    assert line["name"] == "车辆段&停车场出入线（双线部署）"
    sheets = {sheet["name"]: sheet for sheet in result["layout"]["sheets"]}
    assert sheets["左线正线段"]["merged_ranges"] == ["C2:C3"]
    assert sheets["左线正线段"]["formulas"] == {
        "B2": {"formula": "=24000+200", "cached": 24200},
        "B3": {"formula": "=24100+50", "cached": None},
    }
    assert sheets["AP归属区间 (调整)"]["rows"][1][2:] == [7, "保留拆分"]
    assert sheets["工程附注"]["rows"] == [["未知字段须保留"]]
    codes = {entry["code"] for entry in result["issues"]}
    assert {"FORMULA_UNRESOLVED", "STATION_UNRESOLVED", "UNKNOWN_SHEET"}.issubset(codes)
    assert result["data"]["chainage_segments"] == []
    assert result["data"]["regions"] == []


def test_workbook_roundtrip_keeps_endpoint_names_chainage_segments_and_regions():
    data = {
        "left": {"low_endpoint_name": "西端", "high_endpoint_name": "东端", "start_m": 0, "end_m": 810.125},
        "right": {"low_endpoint_name": "西端右线", "high_endpoint_name": "东端右线", "start_m": 5, "end_m": 819},
        "chainage_segments": [dict(
            side="left", id="segment-left-a", number=0, start_m=0, end_m=660.125,
            start_segment=0, end_segment=1, remark="长链前",
        )],
        "regions": [dict(id="region-yard", name="车辆段", type="depot", station_uid="formal-station", remark="工程区域")],
        "auxiliary": [dict(
            id="aux-1", name="入段线", type="depot_entry", region_id="region-yard", start_name="岔口",
            end_name="停车库", connection_uid="formal-switch", length_m=122.125, positioning="chainage",
            direction="down", chainage_prefix="CRDK", start_m=0, end_m=122.125,
            connection_mode="single", start_connection_side="left", start_connection_m=0, active=True,
            rules={"min_spacing_m": 70, "variants": [{"radius_max_m": 300}]},
            remark="按设计资料布置",
        )],
    }
    imported = read_design_workbook(write_design_workbook(data))
    assert imported["issues"] == []
    for kind in ("left", "right"):
        assert {field: imported["data"][kind][field] for field in data[kind]} == data[kind]
    for kind in ("chainage_segments", "regions", "auxiliary"):
        [source], [record] = data[kind], imported["data"][kind]
        assert {field: record[field] for field in source} == source


def test_workbook_roundtrip_keeps_cad_station_curve_and_manual_facility_inputs():
    data = {
        "project_engineering": {
            "line_name": "九号线", "design_version": "V2", "description": "项目说明",
            "cad_origin": {"x": -10.125, "y": 0, "unit": "m", "crs": "现场坐标系"},
            "drawings": [{"id": "cad-01", "name": "工程基图", "version": "A2", "reference": "归档图号123", "remark": "不含实物"}],
        },
        "stations": [{"id": "station-1", "name": "示例站", "sequence": 0, "station_type": "underground", "shared_center_m": 0}],
        "left": {"start_m": 0, "end_m": 980, "curves": [{"radius_m": 600, "start_m": 100, "end_m": 270, "length_m": 180.25, "curve_direction": "left"}]},
        "facility_counts": [{"id": "count-1", "region_id": "depot-1", "indoor_count": 11, "yard_count": 0, "other_count": 1, "remark": "根据图纸统计"}],
        "engineering_summary": {
            "totals": [{"name": "正线左线", "count": 6, "source": "points"}], "point_total": 6, "manual_total": 12, "total": 18,
            "stations": [{"name": "示例站", "count": 6, "left_low": 2, "left_high": 4}],
            "facilities": [{"name": "示例车辆段", "type": "depot", "indoor_count": 11, "yard_count": 0, "other_count": 1, "count": 12}],
            "access": [{"name": "正线联络", "type": "depot_entry", "count": 0}],
        },
    }
    encoded = write_design_workbook(data)
    result = read_design_workbook(encoded)
    assert result["issues"] == []
    for kind in ("stations", "facility_counts"):
        [source], [record] = data[kind], result["data"][kind]
        assert {field: record[field] for field in source} == source
    engineering = result["data"]["project_engineering"]
    assert engineering["cad_origin"] == data["project_engineering"]["cad_origin"]
    assert {field: engineering[field] for field in ("line_name", "design_version", "description")} == {
        field: data["project_engineering"][field] for field in ("line_name", "design_version", "description")
    }
    [drawing] = data["project_engineering"]["drawings"]
    assert {field: engineering["drawings"][0][field] for field in drawing} == drawing
    [curve] = data["left"]["curves"]
    assert {field: result["data"]["left"]["curves"][0][field] for field in curve} == curve
    assert "engineering_summary" not in result["data"]
    workbook = load_workbook(io.BytesIO(encoded), read_only=True)
    stats_rows = [tuple(cell for cell in row if cell is not None) for row in workbook["工程AP数量统计"].values]
    assert ("全线AP总数", 18, "汇总") in stats_rows
    assert ("示例车辆段", "车辆段", 11, 0, 1, 12, "人工统计") in stats_rows
    workbook.close()


def test_export_job_derives_summary_from_version_data():
    from netconsole.models.api.rail_ap_design import DesignData

    data = DesignData(
        regions=[{"id": "yard", "name": "北停车场", "type": "parking_yard"}],
        facility_counts=[{"id": "count", "region_id": "yard", "indoor_count": 9}],
        points=[{"id": "left", "code": "Z-01", "side": "left", "direction": "down", "quantity": 3}],
    ).model_dump()
    workbook = load_workbook(io.BytesIO(write_design_workbook({
        **data, "engineering_summary_project_id": "project",
    })), read_only=True)
    rows = [tuple(cell for cell in row if cell is not None) for row in workbook["工程AP数量统计"].values]
    assert ("全线AP总数", 12, "汇总") in rows
    workbook.close()


def test_stable_ids_and_duplicate_codes_require_confirmation():
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "左线正线段"
    worksheet.append(["AP编号", "公里标", "方向"])
    worksheet.append(["ZAP22-01", 100, "下行"])
    worksheet.append(["zap22-01", 300, "下行"])
    worksheet.append(["ZAP22-02", 450, "下行"])
    first = read_design_workbook(workbook_bytes(workbook), identity_scope="project")
    worksheet["B4"] = 451
    second = read_design_workbook(workbook_bytes(workbook), identity_scope="project")
    duplicate_ids = [row["id"] for row in first["data"]["points"][:2]]
    assert len(set(duplicate_ids)) == 2
    assert duplicate_ids == [row["id"] for row in second["data"]["points"][:2]]
    assert (
        len(
            [issue for issue in first["issues"] if issue["code"] == "DUPLICATE_AP_CODE"]
        )
        == 2
    )
    assert first["data"]["points"][2]["id"] == second["data"]["points"][2]["id"]


def test_historical_alignment_reads_explicit_design_limits_and_embedded_side_curves():
    workbook = Workbook()
    left = workbook.active
    left.title = "左线正线段"
    left.append(["设计起点", "ZDK20+000", "设计终点", "ZDK21+000", "方向", "下行"])
    left.append(["AP编号", "里程", "方向", "曲线开始", "曲线终点", "曲线半径"])
    left.append(["ZAP22-01", "ZDK20+500", "下行", "ZDK20+400", "ZDK20+600", 800])
    left.append(["ZAP22-02", "ZDK20+550", "下行", "ZDK20+400", "ZDK20+600", 800])
    right = workbook.create_sheet("右线正线段")
    right.append(["AP编号", "里程", "方向", "曲线开始", "曲线终点", "曲线半径"])
    right.append(["YAP22-01", "YDK20+300", "上行", "YDK20+200", "YDK20+350", 500])
    result = read_design_workbook(workbook_bytes(workbook))
    data = result["data"]
    assert (
        data["left"]["start_m"],
        data["left"]["end_m"],
        data["left"]["direction"],
    ) == (20_000, 21_000, "down")
    assert len(data["left"]["curves"]) == len(data["right"]["curves"]) == 1
    assert data["left"]["curves"][0]["radius_m"] == 800
    assert data["right"]["curves"][0]["radius_m"] == 500
    assert "start_m" not in data["right"]


def test_native_workbook_roundtrip_keeps_stable_identity_and_input_scope():
    row = {
        "id": "p-left",
        "code": "ZAP22-01",
        "side": "left",
        "direction": "down",
        "mileage_m": 1000,
        "continuous_m": 985,
        "station_id": "station",
        "owner_station_id": "station",
        "interval_id": "segment",
        "source": "manual",
        "locked": True,
        "active": True,
        "remark": "=1+2",
        "source_extra_fields": {"来源列": "复测"},
    }
    shared = {
        **row,
        "id": "p-shared",
        "code": "C01",
        "side": "shared",
        "direction": "not_applicable",
        "quantity": 3,
        "owner_station_id": "",
        "active": False,
    }
    auxiliary = {"id": "aux", "name": "场段", "type": "depot", "points": [shared]}
    data = {
        "rules": {
            "min_spacing_m": 80,
            "target_spacing_m": 100,
            "max_spacing_m": 150,
            "end_clearance_m": 30,
            "variants": [
                {
                    "environment": "tunnel",
                    "min_spacing_m": 60,
                    "target_spacing_m": 70,
                    "max_spacing_m": 80,
                }
            ],
        },
        "stations": [
            {
                "id": "station",
                "station_uid": "node",
                "name": "测试",
                "code": "022",
                "left_m": 100,
                "right_m": 105,
            }
        ],
        "left": {
            "start_m": 100,
            "end_m": 1800,
            "direction": "down",
            "prefix": "ZAP",
            "curves": [{"code": "C22", "start_m": 140, "end_m": 200, "radius_m": 600}],
            "environments": [{"start_m": 100, "end_m": 1800, "environment": "tunnel"}],
            "ownership_boundaries": [
                {
                    "from_station_id": "station",
                    "to_station_id": "station2",
                    "mileage_m": 980,
                }
            ],
        },
        "right": {"start_m": 90, "end_m": 1850, "direction": "up", "prefix": "YAP"},
        "chainages": [
            {"side": "left", "before_m": 300, "after_m": 315, "remark": "里程变更"}
        ],
        "auxiliary": [auxiliary],
        "points": [shared, row],
    }
    provenance = {
        "sheets": [
            {"name": "原工作表", "formulas": {"B2": {"formula": "=1", "cached": 1}}}
        ]
    }
    content = write_design_workbook(data, project_name="测试", layout=provenance)
    result = read_design_workbook(content, identity_scope="fixture")
    assert not result["issues"]
    assert result["layout"]["prior_source"] == provenance
    for exported, imported in zip(
        data["points"], result["data"]["points"], strict=True
    ):
        assert {field: imported[field] for field in exported} == exported
    assert result["data"]["stations"][0]["code"] == "022"
    assert result["data"]["left"]["curves"][0]["radius_m"] == 600
    assert result["data"]["left"]["ownership_boundaries"][0]["mileage_m"] == 980
    assert result["data"]["rules"]["variants"][0]["target_spacing_m"] == 70
    assert result["data"]["chainages"][0]["after_m"] == 315
    assert result["data"]["auxiliary"][0]["points"] == [shared]
    with io.BytesIO(content) as stream:
        workbook = load_workbook(stream)
        assert not any(
            cell.data_type == "f"
            for sheet in workbook
            for line in sheet
            for cell in line
        )
        assert workbook["左线正线段"].freeze_panes == "A2"
        workbook.close()


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not an Excel file",
        pytest.param(b"PK" * (11 * 1024 * 1024), id="oversized"),
    ],
)
def test_invalid_workbook_is_rejected(content):
    with pytest.raises(ValueError):
        read_design_workbook(content)

def test_multi_project_workbook_preserves_unconfirmed_stations_ranges_and_source_totals():
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "右线正线段"
    sheet.append(["右线里程", "车站", "AP编号"])
    for project, name in (("甲线", "东站"), ("乙线", "西站")):
        sheet.append([project])
        sheet.append([100, f"1.{name}"])
        sheet.append([130, None, project + "-AP01"])
    access = book.create_sheet("车辆段&停车场地下出入线")
    access.append(["起点里程", "车站", "数量", "AP编号"])
    access.append([None, "北车辆段出段线", 2])
    access.append([150, None, 1, "AP01"])
    access.append(["合计", None, 2])
    access["D3"].font = Font(color="FFFF0000")
    fiber = book.create_sheet("光纤统计")
    fiber.append(["车站", "光纤"])
    fiber.append(["东站", 40])
    facility = book.create_sheet("咽喉区&运用库")
    facility.append(["位置", "AP数量", "AP编号"])
    facility.append(["运用库", 32, "YYK01-32"])
    result = read_design_workbook(workbook_bytes(book))
    data = result["data"]
    assert {(x["source_project"], x["name"]) for x in data["stations"]} == {("甲线", "东站"), ("乙线", "西站")}
    point = next(x for x in data["points"] if x.get("auxiliary_name") == "北车辆段出段线")
    assert point["mileage_m"] == 150
    assert [(x["code"], x["quantity"]) for x in data["points"] if x["source_sheet"] == facility.title] == [("YYK01-32", 32)]
    sources = {x["name"]: x for x in result["layout"]["sheets"]}
    assert sources[access.title]["red_source_values"] == {"D3": "AP01"}
    assert sources[fiber.title]["rows"][1] == ["东站", 40]
    assert [issue["code"] for issue in result["issues"]] == ["SOURCE_QUANTITY_MISMATCH"]


def test_fiber_quantity_source_round_trip_and_totals():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "光纤统计"
    sheet.append([
        "车站", "正线AP数量（左）", "正线AP数量（右）", "左线上", "右线上", "左线下", "右线下",
        "AP需ODF点位数量（融二备二）", "左线上", "右线上", "左线下", "右线下", "AP需ODF点位数量（融二备一）",
    ])
    sheet.append(["杭德"])
    sheet.append(["1.仁和北站", 26, 26, 4, 4, 100, 100, 208, 3, 3, 90, 90, 186])
    sheet.append(["2.车辆段", 73, None, None, None, None, None, 292])
    sheet.append(["杭10二期"])
    sheet.append(["1.双城站", 26, 26, 68, 68, 36, 36, 208, 51, 51, 27, 27, 156])
    result = read_design_workbook(workbook_bytes(workbook))
    engineering = result["data"]["project_engineering"]
    source_rows = engineering["fiber_quantities"]
    assert [row["source_project"] for row in source_rows] == ["杭德线", "杭德线", "杭州10号线二期"]
    assert [row["source_row"] for row in source_rows] == [3, 4, 6]
    assert all(row["source_sha256"] == result["layout"]["source_sha256"] for row in source_rows)
    engineering["fiber_quantities"] = [*source_rows[:2], source_rows[0]]
    content = write_design_workbook(result["data"])
    exported = load_workbook(io.BytesIO(content), read_only=True)
    assert list(exported["光纤数量合计"].values)[1:] == [
        ("融二备二", 500, "光纤统计"),
        ("融二备一", None, "光纤统计"),
    ]
    exported.close()
    reparsed = read_design_workbook(content)["data"]["project_engineering"]
    assert reparsed["fiber_quantities"] == source_rows[:2]
