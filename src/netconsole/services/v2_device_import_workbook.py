"""Select a visible device worksheet and convert it to the native import table."""

import csv
from io import BytesIO, StringIO
from pathlib import PurePosixPath
from xml.etree.ElementTree import ParseError
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.utils.exceptions import InvalidFileException

MAX_WORKBOOK_BYTES = 1024 * 1024
_MAX_EXPANDED_BYTES = 4 * MAX_WORKBOOK_BYTES
_MAX_XML_PART_BYTES = 1024 * 1024
_HEADERS = ("名称", "类型", "主地址", "备用地址")


def build_device_import_template() -> bytes:
    """Build the bounded four-column blank template entirely in memory."""
    workbook = Workbook()
    try:
        sheet = workbook.active
        sheet.title = "设备导入"
        sheet.append(_HEADERS)
        sheet.freeze_panes = "A2"
        notes = ("设备名称按文本填写，可保留前导零。",
                 "填写 switch、ac、fit_ap、mr、other，或对应的中文类型。",
                 "填写单个 IPv4 或 IPv6 地址，不能为空。",
                 "可留空，填写时使用单个 IPv4 或 IPv6 地址。")
        for column, width, note in zip("ABCD", (28, 20, 26, 26), notes, strict=True):
            sheet.column_dimensions[column].width = width
            sheet.column_dimensions[column].number_format = "@"
            header = sheet[f"{column}1"]
            header.font = Font(bold=True, color="FFFFFF")
            header.fill = PatternFill(fill_type="solid", fgColor="245A81")
            header.comment = Comment(note, "NetConsole")
            for row in range(2, 102):
                sheet[f"{column}{row}"].number_format = "@"
        output = BytesIO()
        workbook.save(output)
        return output.getvalue()
    finally:
        workbook.close()


def _check_archive(content: bytes) -> None:
    if not content.startswith(b"PK\x03\x04") or len(content) > MAX_WORKBOOK_BYTES:
        raise ValueError("请选择不超过 1 MiB 的有效 .xlsx 文件")
    try:
        with ZipFile(BytesIO(content)) as archive:
            items = archive.infolist()
            if len(items) > 128 or sum(item.file_size for item in items) > _MAX_EXPANDED_BYTES:
                raise ValueError("工作簿解压体积超限")
            names = {item.filename for item in items}
            if len(names) != len(items) or not {"[Content_Types].xml", "xl/workbook.xml"} <= names:
                raise ValueError("工作簿结构无效")
            for item in items:
                name = item.filename
                path = PurePosixPath(name)
                # ZipInfo normalizes Windows separators and truncates NULs in filename.
                if (name != item.orig_filename or "\\" in name or path.is_absolute()
                    or ".." in path.parts or ":" in name
                    or item.flag_bits & 1 or item.compress_type not in (ZIP_DEFLATED, ZIP_STORED)):
                    raise ValueError("工作簿包含不支持的内部条目")
                if "vbaproject" in name.lower() or name.lower().startswith("xl/externallinks/"):
                    raise ValueError("不支持含宏或外部链接的工作簿")
                if name.lower().endswith((".xml", ".rels")):
                    if item.file_size > _MAX_XML_PART_BYTES:
                        raise ValueError("工作簿 XML 部件超限")
                    with archive.open(item) as part:
                        data = part.read(_MAX_XML_PART_BYTES + 1)
                    if len(data) > _MAX_XML_PART_BYTES:
                        raise ValueError("工作簿 XML 部件超限")
                    declaration = data[:4096].upper()
                    if b"<!DOCTYPE" in declaration or b"<!ENTITY" in declaration:
                        raise ValueError("工作簿包含不支持的 XML 声明")
    except BadZipFile as exc:
        raise ValueError("工作簿 ZIP 结构无效") from exc


def read_device_workbook(
    filename: str, content: bytes, sheet_name: str | None = None,
) -> tuple[list[str], str | None, tuple[str, ...] | None]:
    if not filename.lower().endswith(".xlsx") or any(sep in filename for sep in ("/", "\\")):
        raise ValueError("请选择 .xlsx 工作簿")
    try:
        _check_archive(content)
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            visible = {sheet.title: sheet for sheet in workbook.worksheets if sheet.sheet_state == "visible"}
            if not visible:
                raise ValueError("工作簿没有可见的设备工作表")
            if sheet_name is None and len(visible) > 1:
                return list(visible), None, None
            if sheet_name is not None and sheet_name not in visible:
                raise ValueError("所选设备工作表不存在或不可见")
            sheet = visible[sheet_name] if sheet_name is not None else next(iter(visible.values()))
            # Do not let inaccurate worksheet dimensions hide non-empty cells.
            sheet.reset_dimensions()
            output = StringIO(newline="")
            writer = csv.writer(output, delimiter="\t", lineterminator="\n")
            column_order: tuple[int, ...] = ()
            last_content_position = 0
            for line, cells in enumerate(sheet.iter_rows(), 1):
                has_content = any(cell.value is not None for cell in cells)
                if line > 101:
                    if not has_content:
                        continue
                    raise ValueError("工作表只允许表头和最多 100 行数据")
                if any(cell.value is not None for cell in cells[4:]):
                    raise ValueError(f"第 {line} 行只能填写四列")
                values = []
                for column, cell in enumerate(cells[:4]):
                    coordinate = f"{'ABCD'[column]}{line}"
                    value = cell.value
                    if value is not None and (cell.data_type in ("f", "e") or not isinstance(value, str)):
                        raise ValueError(f"第 {line} 行 {coordinate} 仅支持文本单元格，不支持公式")
                    # Embedded line breaks would shift later TSV source line numbers.
                    if value is not None and ("\r" in value or "\n" in value):
                        raise ValueError(f"第 {line} 行 {coordinate} 不支持单元格内换行")
                    values.append(value or "")
                values.extend([""] * (4 - len(values)))
                if line == 1:
                    if set(values) != set(_HEADERS):
                        raise ValueError("第 1 行必须各填写一次标准表头：名称、类型、主地址、备用地址")
                    column_order = tuple(values.index(header) for header in _HEADERS)
                writer.writerow(values[index] for index in column_order)
                if has_content:
                    last_content_position = output.tell()
                if output.tell() > 65536:
                    raise ValueError("表格超过 64 KiB，请分批")
            text = output.getvalue()[:last_content_position]
            if not text or len(text.encode("utf-8")) > 65536:
                raise ValueError("工作表为空或超过 64 KiB")
            return list(visible), text, tuple("ABCD"[index] for index in column_order)
        finally:
            workbook.close()
    except (BadZipFile, InvalidFileException, ParseError, UnicodeError, KeyError, IndexError, TypeError, OSError) as exc:
        raise ValueError("工作簿已损坏或无法读取") from exc
