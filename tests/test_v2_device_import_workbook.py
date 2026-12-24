from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook

from netconsole.services.v2_device_import_workbook import (
    _check_archive,
    device_workbook_to_table,
)

HEADERS = ("名称", "类型", "主地址", "备用地址")


def workbook_bytes(rows=(), *, extra_columns=False, formula=False):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(HEADERS)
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

    text = device_workbook_to_table("devices.XLSX", content)

    assert text == "名称\t类型\t主地址\t备用地址\n交换机A\tswitch\t192.0.2.1\t\n"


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
        device_workbook_to_table(filename, content)


def test_rejects_oversized_workbook_without_materializing_archive():
    content = bytes.fromhex("504b0304") + b"x" * (1024 * 1024 - 3)

    with pytest.raises(ValueError, match="1 MiB"):
        device_workbook_to_table("devices.xlsx", content)


def test_rejects_workbooks_with_more_than_one_sheet():
    workbook = Workbook()
    workbook.create_sheet("Second")
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()

    with pytest.raises(ValueError, match="只包含一张"):
        device_workbook_to_table("devices.xlsx", stream.getvalue())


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
