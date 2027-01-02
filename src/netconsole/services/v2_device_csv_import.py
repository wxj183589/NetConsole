"""Read the supported device CSV format into the native V2 import table."""

import csv
from io import StringIO

from netconsole.utils.text_encoding import decode_bytes_with_fallback

MAX_CSV_BYTES = 1024 * 1024
_NAME = "设备名称"
_PRIMARY = "主用地址"
_BACKUP = "备用地址"
_KIND = "设备类型"
_OUTPUT_HEADERS = (
    "名称", "类型", "主地址", "备用地址", "设备ID", "原主用地址",
    "建设阶段", "当前工作状态", "投运状态", "当前工作状态说明", "投运状态说明",
)
_SUPPORTED = {
    _NAME, _PRIMARY, _BACKUP, _KIND, "设备ID", "原主用地址",
    "建设阶段", "当前工作状态", "投运状态", "当前工作状态说明", "投运状态说明",
}
_SOURCE_KIND = {
    "SW": "switch",
    "AC": "ac",
    "FIT-AP": "fit_ap",
    "FAT-AP": "fit_ap",
    "Cloud-AP": "fit_ap",
    "MR": "mr",
    "FW": "other",
    "Route": "other",
    "Other": "other",
}


def read_device_csv(filename: str, content: bytes) -> tuple[list[str], str, None]:
    """Validate and normalize a supported device CSV without touching storage."""
    if not filename.lower().endswith(".csv") or any(separator in filename for separator in ("/", "\\")):
        raise ValueError("请选择 .csv 文件")
    if len(content) > MAX_CSV_BYTES:
        raise ValueError("CSV 超过 1 MiB")
    try:
        text = decode_bytes_with_fallback(content, replace_on_failure=False).text
        reader = csv.reader(StringIO(text, newline=""), strict=True)
        first = next(reader, None)
        has_metadata = bool(first and first[0].strip() == "#NETCONSOLE_META")
        header = next(reader, None) if has_metadata else first
        required = {_NAME, _PRIMARY, _BACKUP, _KIND}
        if not header or len(header) != len(set(header)) or not required.issubset(header):
            raise ValueError("设备 CSV 表头不受支持")
        indexes = {name: index for index, name in enumerate(header)}
        output = StringIO(newline="")
        writer = csv.writer(output, delimiter="\t", lineterminator="\n")
        writer.writerow(_OUTPUT_HEADERS)
        output_line = 1
        count = 0
        for cells in reader:
            line = reader.line_num
            if not cells or all(not value.strip() for value in cells):
                continue
            count += 1
            if count > 100:
                raise ValueError(f"第 {line} 行超出每批 100 条限制")
            if len(cells) != len(header):
                raise ValueError(f"第 {line} 行字段数与表头不一致")
            for index, value in enumerate(cells):
                if header[index] not in _SUPPORTED and value.strip():
                    raise ValueError(f"第 {line} 行包含导入范围外的非空字段，请清空后重试")
            raw_kind = cells[indexes[_KIND]].strip()
            kind = _SOURCE_KIND.get(raw_kind)
            if kind is None:
                raise ValueError(f"第 {line} 行设备类型不受支持")

            def value(column: str) -> str:
                index = indexes.get(column)
                return "" if index is None else cells[index]

            row = (
                value(_NAME), kind, value(_PRIMARY), value(_BACKUP),
                value("设备ID"), value("原主用地址"), value("建设阶段"),
                value("当前工作状态"), value("投运状态"), value("当前工作状态说明"),
                value("投运状态说明"),
            )
            # Keep the same physical line number for preview errors and receipts.
            row_lines = 1 + sum(cell.count("\n") for cell in row)
            output.write("\n" * (line - output_line - row_lines))
            writer.writerow(row)
            output_line = line
        normalized = output.getvalue()
        if count == 0:
            raise ValueError("设备 CSV 没有设备记录")
        if len(normalized.encode("utf-8")) > 65536:
            raise ValueError("CSV 转换后超过 64 KiB，请分批")
        return ["CSV"], normalized, None
    except (csv.Error, UnicodeError, StopIteration) as exc:
        raise ValueError("设备 CSV 格式无法解析") from exc
