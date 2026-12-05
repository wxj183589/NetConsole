from io import BytesIO

from openpyxl import Workbook

from netconsole.services.rail_transit.ap_design_workbook import read_design_workbook, write_design_workbook


def test_access_points_keep_explicit_source_chainage_prefix_until_section_end():
    book = Workbook()
    sheet = book.active
    sheet.title = "车辆段&停车场出入线"
    sheet.append(["里程", "距上个AP（米）", "数量", "AP编号"])
    sheet.append(["两线连接一"])
    sheet.append(["CRDK0", "工程设计起点"])
    sheet.append([0, 0, 1, "AP-A"])
    sheet.append([120, 120, 1, "AP-B"])
    sheet.append([200, "工程设计终点"])
    sheet.append([220, 100, 1, "AP-C"])
    sheet.append(["XDK0+300.125", 80.125, 1, "AP-D"])
    content = BytesIO()
    book.save(content)

    data = read_design_workbook(content.getvalue(), identity_scope="fixture")["data"]
    a, b, c, d = data["points"]
    assert a["mileage_m"] == 0 and b["mileage_m"] == 120
    assert a["chainage_prefix"] == b["chainage_prefix"] == "CRDK"
    assert a["chainage_prefix_source"] == {"sheet": sheet.title, "cell": "A3", "raw": "CRDK0"}
    assert "chainage_prefix" not in c
    assert (d["chainage_prefix"], d["mileage_m"]) == ("XDK", 300.125)
    assert d["chainage_prefix_source"]["cell"] == "A8"

    reopened = read_design_workbook(write_design_workbook(data), identity_scope="fixture")["data"]
    assert [point.get("chainage_prefix") for point in reopened["points"]] == ["CRDK", "CRDK", None, "XDK"]
    assert reopened["points"][0]["chainage_prefix_source"] == a["chainage_prefix_source"]
