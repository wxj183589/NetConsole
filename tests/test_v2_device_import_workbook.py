from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill

from netconsole.services.v2_device_import_workbook import (
    _check_archive,
    read_device_workbook,
)

HEADERS = ("名称", "类型", "主地址", "备用地址")


def test_empty_download_template_has_exact_headers_and_text_input_cells():
    from netconsole.services.v2_device_import_workbook import build_device_import_template

    content = build_device_import_template()
    assert len(content) < 65536
    workbook = load_workbook(BytesIO(content))
    try:
        assert workbook.sheetnames == ["设备导入"]
        sheet = workbook.active
        assert tuple(cell.value for cell in sheet[1]) == HEADERS
        assert sheet.max_column == 4 and sheet.max_row == 101
        assert all(cell.value is None and cell.number_format == "@"
                   for row in sheet.iter_rows(min_row=2, max_row=101) for cell in row)
        assert sheet.freeze_panes == "A2"
    finally:
        workbook.close()
    assert read_device_workbook("设备模板.xlsx", content) == (
        ["设备导入"], "名称\t类型\t主地址\t备用地址\n", ("A", "B", "C", "D"),
    )


def test_template_round_trip_preserves_a_text_device_name_with_leading_zeros():
    from netconsole.services.v2_device_import_workbook import build_device_import_template

    workbook = load_workbook(BytesIO(build_device_import_template()))
    try:
        for column, value in enumerate(("0007", "switch", "192.0.2.7", "192.0.2.8"), 1):
            workbook.active.cell(2, column).value = value
        output = BytesIO()
        workbook.save(output)
    finally:
        workbook.close()
    _, text, _ = read_device_workbook("已填写模板.xlsx", output.getvalue())
    assert text == "名称\t类型\t主地址\t备用地址\n0007\tswitch\t192.0.2.7\t192.0.2.8\n"


def workbook_bytes(rows=(), *, headers=HEADERS, extra_columns=False, formula=False):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    if extra_columns:
        sheet["E1"] = "隐藏的额外字段"
    if formula:
        sheet["A2"] = "=1+1"
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def test_reads_exact_device_rows_and_normalizes_empty_cells():
    content = workbook_bytes([("交换机A", "switch", "192.0.2.1", None)])

    sheets, text, columns = read_device_workbook("devices.XLSX", content)
    assert columns == ("A", "B", "C", "D")
    assert sheets == ["Sheet"]

    assert text == "名称\t类型\t主地址\t备用地址\n交换机A\tswitch\t192.0.2.1\t\n"


def test_maps_reordered_headers_without_losing_blank_source_rows():
    content = workbook_bytes(
        [(), ("192.0.2.2", "switch", "192.0.2.1", "交换机A")],
        headers=("备用地址", "类型", "主地址", "名称"),
    )
    _, text, columns = read_device_workbook("devices.xlsx", content)
    assert columns == ("D", "B", "C", "A")
    assert text == "名称\t类型\t主地址\t备用地址\n\t\t\t\n交换机A\tswitch\t192.0.2.1\t192.0.2.2\n"


@pytest.mark.parametrize("last_row", [200, 1048576])
def test_ignores_empty_formatted_tail_without_hiding_device_rows(last_row):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(HEADERS)
    sheet.append(("交换机A", "switch", "192.0.2.1", None))
    sheet[f"A{last_row}"].fill = PatternFill(fill_type="solid", fgColor="FFFF00")
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()

    _, text, _ = read_device_workbook("devices.xlsx", stream.getvalue())
    assert text == "名称\t类型\t主地址\t备用地址\n交换机A\tswitch\t192.0.2.1\t\n"


def test_rejects_nonempty_tail_after_blank_rows_instead_of_silently_truncating():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(HEADERS)
    sheet.append(("交换机A", "switch", "192.0.2.1", None))
    sheet["A200"] = "不能丢失的设备"
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()

    with pytest.raises(ValueError, match="最多 100 行"):
        read_device_workbook("devices.xlsx", stream.getvalue())


@pytest.mark.parametrize("headers", [("名称", "名称", "主地址", "备用地址"), ("名称", "类型", "主地址"),
                                    ("设备别名", "类型", "主地址", "备用地址")])
def test_rejects_duplicate_missing_or_unknown_headers(headers):
    with pytest.raises(ValueError, match="第 1 行.*标准表头"):
        read_device_workbook("devices.xlsx", workbook_bytes(headers=headers))


def test_rejects_embedded_line_break_at_the_original_row():
    content = workbook_bytes([(), ("A\nB", "switch", "192.0.2.1", None)])
    with pytest.raises(ValueError, match="第 3 行 A3.*换行"):
        read_device_workbook("devices.xlsx", content)


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        ("devices.csv", bytes.fromhex("504b0304") + b"bad", "请选择 .xlsx"),
        ("../devices.xlsx", bytes.fromhex("504b0304") + b"bad", "请选择 .xlsx"),
        ("devices.xlsx", b"not a workbook", "有效 .xlsx"),
        ("devices.xlsx", workbook_bytes([("A", "switch", "192.0.2.1", None)] * 101), "最多 100 行"),
        ("devices.xlsx", workbook_bytes([("A", "switch", "192.0.2.1", None)], formula=True), "公式"),
        ("devices.xlsx", workbook_bytes([("A", "switch", "192.0.2.1", None)], extra_columns=True), "只能填写四列"),
    ],
)
def test_rejects_files_and_cells_outside_the_device_template(filename, content, message):
    with pytest.raises(ValueError, match=message):
        read_device_workbook(filename, content)


def test_v1_csv_adapter_maps_confirmed_core_columns_and_utf8_bom():
    from netconsole.services.v2_v1_device_csv_adapter import read_v1_device_csv

    header = "\u8bbe\u5907\u540d\u79f0,\u4e3b\u7528\u5730\u5740,\u5907\u7528\u5730\u5740,\u8bbe\u5907\u7c7b\u578b,\u5bc6\u7801\n"
    source = "#NETCONSOLE_META,type=device_template_csv,app_version=v1.4.3\n" + header + "Switch A,192.0.2.1,192.0.2.2,SW,\nAC A,192.0.2.3,,AC,\n"
    sheets, table, columns = read_v1_device_csv("devices.csv", b"\xef\xbb\xbf" + source.encode("utf-8"))

    assert sheets == ["CSV"] and columns is None
    assert table == (
        "\u540d\u79f0\t\u7c7b\u578b\t\u4e3b\u5730\u5740\t\u5907\u7528\u5730\u5740\t\u8bbe\u5907ID\t\u539f\u4e3b\u7528\u5730\u5740\t\u5efa\u8bbe\u9636\u6bb5\t\u5f53\u524d\u5de5\u4f5c\u72b6\u6001\t\u6295\u8fd0\u72b6\u6001\t\u5f53\u524d\u5de5\u4f5c\u72b6\u6001\u8bf4\u660e\t\u6295\u8fd0\u72b6\u6001\u8bf4\u660e\n"
        "\nSwitch A\tswitch\t192.0.2.1\t192.0.2.2\t\t\t\t\t\t\t\nAC A\tac\t192.0.2.3\t\t\t\t\t\t\t\t\n"
    )


@pytest.mark.parametrize("encoding", ["utf-8", "gb18030"])
def test_v1_csv_adapter_accepts_supported_text_encodings(encoding):
    from netconsole.services.v2_v1_device_csv_adapter import read_v1_device_csv

    source = (
        "\u8bbe\u5907\u540d\u79f0,\u4e3b\u7528\u5730\u5740,\u5907\u7528\u5730\u5740,\u8bbe\u5907\u7c7b\u578b\n"
        "\u4ea4\u6362\u673aA,192.0.2.1,,SW\n"
    )
    _, table, _ = read_v1_device_csv("devices.csv", source.encode(encoding))

    assert "\u4ea4\u6362\u673aA\tswitch\t192.0.2.1\t\t\t\t\t\t\t\t\n" in table
    data_row = table.splitlines()[1].split("\t")
    assert len(data_row) == 11
    assert data_row[:3] == ["\u4ea4\u6362\u673aA", "switch", "192.0.2.1"]


@pytest.mark.parametrize("field", ["password", "unknown"])
def test_v1_csv_adapter_rejects_nonempty_noncore_cells_without_echoing_values(field):
    from netconsole.services.v2_v1_device_csv_adapter import read_v1_device_csv

    column = "\u5bc6\u7801" if field == "password" else "unrecognized"
    secret = "sensitive-cell-value"
    source = (
        "\u8bbe\u5907\u540d\u79f0,\u4e3b\u7528\u5730\u5740,\u5907\u7528\u5730\u5740,\u8bbe\u5907\u7c7b\u578b," + column + "\n"
        "Switch A,192.0.2.1,,SW," + secret + "\n"
    )
    with pytest.raises(ValueError) as rejected:
        read_v1_device_csv("devices.csv", source.encode("utf-8"))

    assert "第 2 行" in str(rejected.value)
    assert secret not in str(rejected.value)


def test_v1_csv_adapter_rejects_unknown_category_and_more_than_100_rows():
    from netconsole.services.v2_v1_device_csv_adapter import read_v1_device_csv

    header = "\u8bbe\u5907\u540d\u79f0,\u4e3b\u7528\u5730\u5740,\u5907\u7528\u5730\u5740,\u8bbe\u5907\u7c7b\u578b\n"
    with pytest.raises(ValueError, match="第 2 行"):
        read_v1_device_csv("devices.csv", (header + "Unknown,192.0.2.1,,unmapped\n").encode())
    many = header + "".join(f"Switch {index},192.0.2.{index + 1},,SW\n" for index in range(101))
    with pytest.raises(ValueError, match="100 条限制"):
        read_v1_device_csv("devices.csv", many.encode())


@pytest.mark.parametrize(("source_kind", "expected"), [
    ("AC", "ac"), ("SW", "switch"), ("FW", "other"), ("Route", "other"),
    ("Cloud-AP", "fit_ap"), ("FIT-AP", "fit_ap"), ("FAT-AP", "fit_ap"),
    ("MR", "mr"), ("Other", "other"),
])
def test_v1_csv_adapter_maps_each_declared_v1_device_type(source_kind, expected):
    from netconsole.services.v2_v1_device_csv_adapter import read_v1_device_csv

    source = (
        "\u8bbe\u5907\u540d\u79f0,\u4e3b\u7528\u5730\u5740,\u5907\u7528\u5730\u5740,\u8bbe\u5907\u7c7b\u578b\n"
        f"Device,192.0.2.1,,{source_kind}\n"
    )
    _, table, _ = read_v1_device_csv("devices.csv", source.encode("utf-8"))

    assert table.splitlines()[1].split("\t")[1] == expected


@pytest.mark.parametrize(("status", "expected"), [
    ("in_service", "included"), ("在用", "included"),
    ("not_integrated", "excluded"), ("未并网", "excluded"),
    ("commissioning", "excluded"), ("调试中", "excluded"),
    ("suspended", "excluded"), ("暂停使用", "excluded"),
    ("retired", "excluded"), ("已退役", "excluded"),
])
def test_v1_operation_status_uses_the_v1_model_mapping(status, expected):
    from netconsole.repositories.v2_persistent_device_import import _normalize_operation_status

    assert _normalize_operation_status(status) == expected


def test_rejects_oversized_workbook_without_materializing_archive():
    content = bytes.fromhex("504b0304") + b"x" * (1024 * 1024 - 3)

    with pytest.raises(ValueError, match="1 MiB"):
        read_device_workbook("devices.xlsx", content)


def test_lists_visible_sheets_and_parses_only_the_named_sheet():
    workbook = Workbook()
    workbook.active.title = "Not a template"
    workbook.active["A1"] = "=1+1"
    second = workbook.create_sheet("设备二组")
    second.append(HEADERS)
    second.append(("交换机", "switch", "192.0.2.2", None))
    workbook.create_sheet("Hidden").sheet_state = "veryHidden"
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    content = stream.getvalue()

    assert read_device_workbook("devices.xlsx", content) == (["Not a template", "设备二组"], None, None)
    assert read_device_workbook("devices.xlsx", content, "设备二组")[1].endswith("交换机\tswitch\t192.0.2.2\t\n")
    for name in ("Hidden", "Missing", ""):
        with pytest.raises(ValueError, match="不存在或不可见"):
            read_device_workbook("devices.xlsx", content, name)
    with pytest.raises(ValueError, match="公式"):
        read_device_workbook("devices.xlsx", content, "Not a template")


@pytest.mark.parametrize("name", ["/absolute.xml", "C:/drive.xml", "../outside.xml"])
def test_rejects_archive_with_unsafe_member_names(name):
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
        archive.writestr(name, "<x/>")

    with pytest.raises(ValueError, match="内部条目"):
        _check_archive(stream.getvalue())


@pytest.mark.parametrize("separator", [b"\\", b"\x00"], ids=["backslash", "nul"])
def test_rejects_original_member_name_before_platform_normalization(separator):
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
        archive.writestr("xl/extra.xml", "<x/>")
    # The ZIP writer itself normalizes separators on Windows. Preserve the raw name in both headers.
    content = stream.getvalue().replace(b"xl/extra.xml", b"xl" + separator + b"extra.xml")

    with pytest.raises(ValueError, match="内部条目"):
        _check_archive(content)


def test_rejects_archive_with_too_many_parts():
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        for index in range(129):
            archive.writestr(f"xl/extra-{index:03}.xml", "<x/>")
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")

    with pytest.raises(ValueError, match="解压体积超限"):
        _check_archive(stream.getvalue())


def test_rejects_archive_with_expansion_over_four_mib():
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
        archive.writestr("xl/oversized.xml", " " * (4 * 1024 * 1024))

    with pytest.raises(ValueError, match="解压体积超限"):
        _check_archive(stream.getvalue())
