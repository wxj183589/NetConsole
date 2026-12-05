from netconsole.services.rail_transit.ap_design_workbook_parallel import read_parallel_auxiliary_rows


def test_parallel_auxiliary_columns_keep_each_number_and_own_mileage():
    rows = [
        ["左线里程", "车站", "距上个\nAP(米)", "数量", "AP编号", "轨旁AP归属区间",
         "右线里程", "车站", "距上个AP（米）", "数量", "AP编号", "备注"],
        [None, "25.测试站", None, None, None, None, None, "25.测试站"],
        [51545, None, 0, 1, "ZAP25-CCX-01", None, "YDK51+550", None, 0, 1, "YAP25-CCX-01", "两条存车线"],
        [51695, None, 150, 1, "ZAP25-CCX-02", None, 51700, None, 150, 1, "YAP25-CCX-02"],
        [None, None, None, 2, "合计", None, None, None, None, 2, "合计"],
    ]
    points = read_parallel_auxiliary_rows(rows)
    assert [(point["code"], point["side"], point["mileage_m"]) for point in points] == [
        ("ZAP25-CCX-01", "left", 51545), ("ZAP25-CCX-02", "left", 51695),
        ("YAP25-CCX-01", "right", 51550), ("YAP25-CCX-02", "right", 51700),
    ]
    assert sum(point["quantity"] for point in points) == 4
    assert [point["distance_to_prev_m"] for point in points] == [0, 150, 0, 150]
    assert all(point["direction"] == "not_applicable" for point in points)
    assert all(point["original_interval_label"] == "25.测试站" for point in points)
    assert all(point["source_station_label"] == "25.测试站" for point in points)
    assert [point["source_row"] for point in points] == [3, 4, 3, 4]
    assert read_parallel_auxiliary_rows([["里程", "AP编号"], [0, "OTHER-01"]]) is None

    unnumbered = [rows[0], rows[1], [51545, None, 0, 3, None, None, 0, None, 0, 1, None],
                  [None, None, None, 4, None, None, None, None, None, 4, None]]
    assert read_parallel_auxiliary_rows(unnumbered) == []
    assert [(item["mileage_m"], item["quantity"], item["code"])
            for item in read_parallel_auxiliary_rows(unnumbered, include_unnumbered=True)] == [(51545, 3, ""), (0, 1, "")]
