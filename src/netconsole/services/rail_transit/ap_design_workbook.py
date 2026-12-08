"""Read and write AP design workbooks without mutating engineering records."""

from __future__ import annotations

import ast
import hashlib
import json
import math
import operator
import re
from xml.etree.ElementTree import ParseError
from collections import Counter
from datetime import date, datetime, time
from decimal import Decimal, Inexact, localcontext
from io import BytesIO
from pathlib import PurePosixPath
from sys import float_info
from typing import Any
from uuid import NAMESPACE_URL, uuid5
from zipfile import BadZipFile, ZipFile

from openpyxl import Workbook
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

from netconsole.utils.excel_workbook import (
    load_workbook_without_unsupported_image_warning,
)
from netconsole.utils.mileage import parse_mileage_to_meters

_MAX_WORKBOOK_BYTES = 20 * 1024 * 1024
_MAX_EXPANDED_BYTES = 128 * 1024 * 1024
_MAX_GRID_CELLS = 500_000
_EXTRA = "附加字段"
_SCHEMA = "NetConsole Rail AP Design 1"
_ARCHIVE_SHEET = "_来源结构"
_ARCHIVED_RULE_FIELDS = {"workbook_source", "access_line_alternatives"}
_DISTANCE_HEADERS = ("距上个AP（米）", "距上个AP", "距上一个AP（米）", "距上一个AP", "AP间距", "间距", "距上一AP间距离（米）", "距上一AP（米）")
_DISTANCE_EVIDENCE_HEADERS = frozenset({"距上个ap米", "距上个ap", "距上一个ap米"})
_CELL_REFERENCE = re.compile(r"[A-Z]{1,3}[1-9]\d{0,6}\Z")
_DISTANCE_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_EXCEL_NUMBER_MIN = Decimal.from_float(float_info.min)
_EXCEL_NUMBER_MAX = Decimal.from_float(float_info.max)

POINT = {
    "id": ("点位ID",),
    "auxiliary_id": ("辅助线路ID",),
    "auxiliary_name": ("辅助线路名称", "区域名称", "场段名称"),
    "auxiliary_type": ("区域类型",),
    "code": ("AP编号", "轨旁AP编号", "点位编号", "AP名称编号", "AP名称"),
    "side": ("线别",),
    "direction": ("方向", "上下行"),
    "mileage_m": ("里程米", "公里标", "AP里程", "里程", "左线里程", "右线里程", "桩号"),
    "continuous_m": ("连续里程米", "物理距离"),
    "station_id": ("站点ID", "物理站点", "车站", "站点"),
    "owner_station_id": ("归属站点ID", "归属车站", "归属站点", "AP归属站点"),
    "interval_id": ("区间ID", "物理区间ID"),
    "_interval_display": ("物理区间名称",),
    "source": ("点位来源",),
    "locked": ("锁定",),
    "active": ("启用",),
    "remark": ("备注", "说明"),
    "quantity": ("数量", "AP数量"),
    "location": ("安装位置", "设备位置", "点位说明"),
    "curve_radius_m": ("曲线半径", "半径"),
    "curve_start_m": ("曲线开始", "曲线起点", "曲线开始里程"),
    "curve_end_m": ("曲线终点", "曲线结束", "曲线终点里程"),
    "original_interval_label": ("AP归属区间", "归属区间", "轨旁AP归属区间", "区间"),
    "distance_to_prev_m": _DISTANCE_HEADERS,
}
STATION = {
    "id": ("站点ID",),
    "station_uid": ("组织站点ID",),
    "code": ("车站序号", "序号", "车站编号", "站点编号"),
    "name": ("车站名称", "站点名称", "车站", "站点", "站名"),
    "engineering_name": ("工程站名",),
    "official_name": ("正式运营站名",),
    "operating_name_status": ("正式站名核验状态",),
    "sequence": ("工程顺序",),
    "station_type": ("车站类型",),
    "shared_center_m": ("共用中心里程",),
    "left_m": ("左线里程", "左线中心里程"),
    "right_m": ("右线里程", "右线中心里程"),
    "platform_length_m": ("站台长度米", "站台长度"),
    "platform_type": ("站台形式",),
    "environment": ("车站环境",),
    "original_station_form": ("车站形式",),
    "location": ("地理位置",),
    "transfer_lines": ("换乘线路",),
    "remark": ("备注", "站台长度备注"),
}
SIDE = {
    "side": ("线别",),
    "low_endpoint_name": ("小里程端点名称",),
    "start_m": ("设计起点", "起点里程", "开始里程"),
    "high_endpoint_name": ("大里程端点名称",),
    "end_m": ("设计终点", "终点里程", "结束里程"),
    "start_segment": ("起点链段",),
    "end_segment": ("终点链段",),
    "direction": ("方向", "上下行"),
    "prefix": ("AP编号前缀",),
}
CURVE = {
    "side": ("线别",),
    "code": ("曲线编号",),
    "radius_m": ("曲线半径", "半径"),
    "start_m": ("曲线开始", "曲线起点", "曲线开始里程"),
    "end_m": ("曲线终点", "曲线结束", "曲线终点里程"),
    "transition_length_m": ("缓和曲线长度",),
    "length_m": ("曲线长度",),
    "curve_direction": ("曲线转向",),
    "remark": ("备注",),
}
ENVIRONMENT = {
    "side": ("线别",),
    "start_m": ("起点里程",),
    "end_m": ("终点里程",),
    "environment": ("线路环境",),
}
BOUNDARY = {
    "side": ("线别",),
    "from_station_id": ("小里程归属站点ID",),
    "to_station_id": ("大里程归属站点ID",),
    "mileage_m": ("分界里程",),
    "segment": ("链段",),
}
CHAINAGE = {
    "side": ("线别",),
    "before_m": ("变更前里程", "断链前里程", "断链前", "起始公里标"),
    "after_m": ("变更后里程", "断链后里程", "断链后", "目标公里标"),
    "remark": ("备注",),
}
CHAINAGE_SEGMENT = {
    "id": ("链段ID",),
    "side": ("线别",),
    "number": ("链段序号",),
    "start_m": ("起点里程",),
    "end_m": ("终点里程",),
    "start_segment": ("起点链段",),
    "end_segment": ("终点链段",),
    "remark": ("备注",),
}
REGION = {
    "id": ("工程区域ID",),
    "name": ("工程区域名称",),
    "type": ("区域类型",),
    "station_uid": ("组织站点ID",),
    "remark": ("备注",),
}
FIBER_QUANTITY = {
    "name": ("车站或区域",),
    "source_project": ("来源项目",),
    "left_ap": ("正线AP数量（左）",),
    "right_ap": ("正线AP数量（右）",),
    "two_spare_left_up": ("融二备二左线上",),
    "two_spare_right_up": ("融二备二右线上",),
    "two_spare_left_down": ("融二备二左线下",),
    "two_spare_right_down": ("融二备二右线下",),
    "two_spare_odf": ("AP需ODF点位数量（融二备二）",),
    "one_spare_left_up": ("融二备一左线上",),
    "one_spare_right_up": ("融二备一右线上",),
    "one_spare_left_down": ("融二备一左线下",),
    "one_spare_right_down": ("融二备一右线下",),
    "one_spare_odf": ("AP需ODF点位数量（融二备一）",),
    "source_sheet": ("来源工作表",),
    "source_row": ("来源行",),
    "source_sha256": ("来源工作簿 SHA-256",),
}
_FIBER_SOURCE_HEADER = (
    "车站", "正线AP数量（左）", "正线AP数量（右）", "左线上", "右线上", "左线下", "右线下",
    "AP需ODF点位数量（融二备二）", "左线上", "右线上", "左线下", "右线下", "AP需ODF点位数量（融二备一）",
)
_FIBER_PROJECTS = {"杭10二期": "杭州10号线二期", "杭10三期": "杭州10号线三期", "杭德": "杭德线"}

PROJECT_ENGINEERING = {
    "line_name": ("线路名称",),
    "design_version": ("设计版本",),
    "description": ("设计说明",),
    "cad_x": ("CAD起点X",),
    "cad_y": ("CAD起点Y",),
    "cad_unit": ("CAD坐标单位",),
    "cad_crs": ("CAD坐标系",),
}
PROJECT_DRAWING = {
    "id": ("图纸ID",),
    "name": ("图纸名称",),
    "version": ("图纸版本",),
    "reference": ("图纸引用",),
    "remark": ("备注",),
}
FACILITY_COUNT = {
    "id": ("数量记录ID",),
    "region_id": ("工程区域ID",),
    "indoor_count": ("库内AP数量",),
    "yard_count": ("场站内AP数量",),
    "other_count": ("其他区域AP数量",),
    "remark": ("备注",),
}
AUXILIARY = {
    "id": ("辅助线路ID",),
    "name": ("辅助线路名称", "区域名称"),
    "type": ("区域类型",),
    "region_id": ("工程区域ID",),
    "start_name": ("线路起点名称",),
    "station_id": ("所属设计车站ID",),
    "end_name": ("线路终点名称",),
    "connection_uid": ("接轨节点ID",),
    "length_m": ("线路长度米",),
    "positioning": ("定位方式",),
    "direction": ("出入线方向",),
    "chainage_prefix": ("公里标前缀",),
    "start_m": ("线路起点里程",),
    "end_m": ("线路终点里程",),
    "connection_mode": ("接轨方式",),
    "start_connection_side": ("起点接轨正线",),
    "start_connection_m": ("起点接轨公里标",),
    "end_connection_side": ("终点接轨正线",),
    "end_connection_m": ("终点接轨公里标",),
    "active": ("有效状态",),
    "rules": ("线路布点规则",),
    "remark": ("备注",),
}
RULE = {
    "min_spacing_m": ("最小间距",),
    "target_spacing_m": ("目标间距",),
    "max_spacing_m": ("最大间距",),
    "end_clearance_m": ("端点间距",),
    "environment": ("线路环境",),
    "radius_max_m": ("曲线半径上限",),
}
_RULE_OPTIONS = ("规则类型", "rule_type")
_NUMERIC = frozenset(
    {
        "platform_length_m",
        "radius_m",
        "transition_length_m",
        "quantity",
        "distance_to_prev_m",
        "start_segment",
        "end_segment",
        "segment",
        "number",
        "sequence",
        "indoor_count",
        "yard_count",
        "other_count",
    }
)
_SHEET_NAMES = {
    "封面": "cover",
    "布点设计说明": "notes",
    "正线设置": "side",
    "布点规则": "rules",
    "左线正线段": "left",
    "右线正线段": "right",
    "站点信息": "stations",
    "车站信息": "stations",
    "曲线资料": "curves",
    "线路环境": "environment",
    "归属分界": "boundary",
    "长短链": "chainages",
    "长短链管理": "chainages",
    "链段管理": "chainage_segments",
    "工程区域": "regions",
    "工程基础资料": "project_engineering",
    "CAD图纸资料": "drawings",
    "场段人工数量": "facility_counts",
    "工程AP数量统计": "engineering_statistics",
    "辅助线路": "auxiliary",
    "AP布置清单": "points",
    "设计点位资源清单": "points",
    "辅助线路点位": "auxiliary_points",
    "AP归属区间": "ownership",
    "AP归属区间(调整)": "adjustments",
    "数量合计": "summary",
    "设计版本变更表": "history",
    "岔道": "auxiliary_points",
    "折返线&存车线": "auxiliary_points",
    "车辆段&停车场地下出入线": "auxiliary_points",
    "试车线": "auxiliary_points",
    "光纤统计": "fiber_statistics",
    "光纤数量合计": "summary",
    "存车线&折返线": "auxiliary_points",
    "车辆段&停车场出入线": "auxiliary_points",
    "车辆段&停车场出入线(双线部署)": "auxiliary_points",
    "车辆段&停车场出入线(部分共用)": "auxiliary_points",
    "咽喉区&运用库": "auxiliary_points",
}


def _key(value: Any) -> str:
    return re.sub(
        r"[\s_&：:（）()]+", "", ("" if value is None else str(value)).strip()
    ).casefold()


_SHEET_KIND = {_key(name): kind for name, kind in _SHEET_NAMES.items()}


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return value


def _check_archive(content: bytes) -> None:
    if not content or len(content) > _MAX_WORKBOOK_BYTES:
        raise ValueError("工作簿为空或超过 20 MiB")
    try:
        with ZipFile(BytesIO(content)) as archive:
            items = archive.infolist()
            if (
                len(items) > 2048
                or sum(item.file_size for item in items) > _MAX_EXPANDED_BYTES
            ):
                raise ValueError("工作簿解压体积超限")
            for item in items:
                path = PurePosixPath(item.filename.replace("\\", "/"))
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or re.match(r"^[A-Za-z]:", item.filename)
                ):
                    raise ValueError("工作簿包含不安全的内部路径")
            if (
                "[Content_Types].xml" not in archive.namelist()
                or "xl/workbook.xml" not in archive.namelist()
            ):
                raise ValueError("文件不是有效的 XLSX 工作簿")
    except BadZipFile as error:
        raise ValueError("文件不是有效的 XLSX 工作簿") from error


def _empty_data() -> dict[str, Any]:
    sides = {
        side: {"curves": [], "environments": [], "ownership_boundaries": []}
        for side in ("left", "right")
    }
    return {
        "rules": {},
        "stations": [],
        **sides,
        "chainages": [],
        "chainage_segments": [],
        "regions": [],
        "project_engineering": {},
        "facility_counts": [],
        "auxiliary": [],
        "points": [],
    }


def _issue(
    issues: list[dict],
    code: str,
    message: str,
    sheet: str,
    row: int | None = None,
    field: str = "",
) -> None:
    issues.append(
        {"code": code, "message": message, "sheet": sheet, "row": row, "field": field}
    )


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    return parse_mileage_to_meters(value)


def _parsed(field: str, value: Any) -> Any:
    if field in {"cad_x", "cad_y"}:
        try:
            coordinate = float(value) if not isinstance(value, bool) else math.nan
        except (TypeError, ValueError, OverflowError):
            return None
        return coordinate if math.isfinite(coordinate) else None
    if field == "rules":
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None
    if field == "distance_to_prev_m" and type(value) in (float, int):
        return value if _cached_excel_number(value) is not None else None
    if field.endswith("_m") or field in _NUMERIC:
        return _number(value)
    compact = _key(value)
    if field == "direction":
        return {"上行": "up", "下行": "down", "不适用": "not_applicable"}.get(
            compact, str(value).strip()
        )
    if field == "side":
        return {
            "左线": "left",
            "左": "left",
            "右线": "right",
            "右": "right",
            "共用": "shared",
        }.get(compact, str(value).strip())
    if field in {"active", "locked"}:
        return {
            "true": True,
            "false": False,
            "1": True,
            "0": False,
            "是": True,
            "否": False,
        }.get(compact)
    return _json_value(value) if field == "_extra" else str(value).strip()


def _mapping(header: list, fields: dict[str, tuple[str, ...]]) -> dict[int, str]:
    aliases = {
        _key(alias): field
        for field, labels in fields.items()
        for alias in (field, *labels)
    }
    aliases.update(
        {
            _key(_EXTRA): "_extra",
            **{_key(alias): "rule_type" for alias in _RULE_OPTIONS},
        }
    )
    mapping: dict[int, str] = {}
    for index, value in enumerate(header):
        field = aliases.get(_key(value))
        if field and field not in mapping.values():
            mapping[index] = field
    return mapping


def _read_rows(
    rows: list[list], fields: dict, required: set[str], sheet: str, issues: list[dict],
    *, preserve_distance_evidence: bool = False, distance_decimals: dict[str, str] | None = None,
    allow_empty_required: bool = False,
) -> list[dict]:
    result: list[dict] = []
    header: list = []
    mapping: dict[int, str] = {}
    for row_number, values in enumerate(rows, start=1):
        possible = _mapping(values, fields)
        if required.issubset(possible.values()) and len(possible) >= 2:
            mapping = possible
            header = values
            continue
        if not mapping or all(
            values[index] in (None, "")
            for index, field in mapping.items()
            if allow_empty_required or field in required
        ):
            continue
        item = {}
        unknown = {}
        for index, value in enumerate(values):
            if value is None or value == "":
                continue
            field = mapping.get(index)
            if not field:
                unknown[str(header[index] or f"列{index + 1}")] = _json_value(value)
                continue
            if field == "_interval_display":
                continue
            if field == "_extra":
                try:
                    extra = json.loads(value)
                    if isinstance(extra, dict):
                        item = {**extra, **item}
                except (ValueError, TypeError):
                    _issue(
                        issues,
                        "INVALID_EXTRA_FIELDS",
                        "附加字段无法解析",
                        sheet,
                        row_number,
                        field,
                    )
                continue
            parsed = _parsed(field, value)
            if parsed is None:
                _issue(
                    issues,
                    "INVALID_VALUE",
                    "字段无法转换，保留原始值待确认",
                    sheet,
                    row_number,
                    field,
                )
                unknown[field] = _json_value(value)
            else:
                item[field] = parsed
                if preserve_distance_evidence and field == "distance_to_prev_m" and _key(header[index]) in _DISTANCE_EVIDENCE_HEADERS:
                    unknown[str(header[index])] = _json_value(value)
                if field == "distance_to_prev_m" and distance_decimals:
                    coordinate = f"{get_column_letter(index + 1)}{row_number}"
                    if coordinate in distance_decimals:
                        item["distance_to_prev_display_m"] = distance_decimals[coordinate]
        if unknown:
            item["source_extra_fields"] = {
                **item.get("source_extra_fields", {}),
                **unknown,
            }
        item.setdefault("source_sheet", sheet)
        item.setdefault("source_row", row_number)
        result.append(item)
    return result


def _excel_decimal(value: object) -> Decimal:
    if not isinstance(value, Decimal):
        if type(value) not in (int, float):
            raise ValueError("not an Excel number")
        value = Decimal(str(value))
    if not value.is_finite() or (value and not _EXCEL_NUMBER_MIN <= abs(value) <= _EXCEL_NUMBER_MAX):
        raise ValueError("outside the Excel numeric range")
    return value


def _cached_excel_number(value: object) -> Decimal | None:
    try:
        return _excel_decimal(value)
    except ValueError:
        return None


def _distance_formula_value(sheet, cached, coordinate: str, *, verify_display: bool = False) -> Decimal | None:
    """Resolve bounded scalar arithmetic on the current sheet without invoking Excel functions."""
    values: dict[str, Decimal] = {}
    visited: set[str] = set()
    scale = Decimal(0)

    def scalar(node: ast.AST, depth: int, expression: str) -> Decimal:
        nonlocal scale
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            value = Decimal(ast.get_source_segment(expression, node) or "")
        elif isinstance(node, ast.Name) and _CELL_REFERENCE.fullmatch(node.id):
            value = resolve(node.id, depth + 1)
        elif isinstance(node, ast.BinOp) and (arithmetic := _DISTANCE_OPERATORS.get(type(node.op))) is not None:
            value = arithmetic(scalar(node.left, depth, expression), scalar(node.right, depth, expression))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = scalar(node.operand, depth, expression)
            if isinstance(node.op, ast.USub):
                value = -value
        else:
            raise ValueError("unsupported scalar formula")
        value = _excel_decimal(value)
        scale = max(scale, abs(value))
        return value

    def resolve(cell: str, depth: int) -> Decimal:
        if cell in values:
            return values[cell]
        if cell in visited or depth > 32 or len(visited) >= 128:
            raise ValueError("formula dependency limit")
        visited.add(cell)
        row, column = coordinate_to_tuple(cell)
        if row > sheet.max_row or column > sheet.max_column:
            raise ValueError("cell reference outside sheet")
        source = sheet[cell]
        raw = cached[cell].value if source.data_type == "f" else source.value
        cached_decimal = _cached_excel_number(raw)
        if cached_decimal is not None and (source.data_type != "f" or not verify_display):
            values[cell] = cached_decimal
            return values[cell]
        if source.data_type != "f" or not isinstance(source.value, str) or len(source.value) > 160:
            raise ValueError("unsupported cell value")
        expression = source.value.removeprefix("=").replace("$", "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9+*/(). \-]+", expression):
            raise ValueError("unsupported formula syntax")
        value = scalar(ast.parse(expression, mode="eval").body, depth, expression)
        if verify_display and cached_decimal is not None:
            tolerance = Decimal(str(math.ulp(float(max(scale, abs(value)))))) * 4
            if abs(cached_decimal - value) > tolerance:
                raise ValueError("cached value materially disagrees with source formula")
        values[cell] = value
        return value

    try:
        with localcontext() as context:
            context.prec = 48
            value = resolve(coordinate, 0)
            return None if verify_display and context.flags[Inexact] else value
    except (SyntaxError, ValueError, ArithmeticError):
        return None


def _sheet_snapshot(
    sheet, cached, issues: list[dict]
) -> tuple[list[list], dict[str, Any]]:
    formulas: dict[str, dict] = {}
    red_cells: list[str] = []
    rows = []
    distance_columns: set[int] = set()
    distance_headers = {_key(label) for label in ("distance_to_prev_m", *_DISTANCE_HEADERS)}
    for row in sheet.iter_rows():
        cells = []
        distance_columns.update(cell.column for cell in row if _key(cell.value) in distance_headers)
        for cell in row:
            value = cell.value
            color = cell.font.color
            if value is not None and color and (
                (color.type == "rgb" and color.rgb[-6:].upper() in {"FF0000", "C00000"})
                or (color.type == "indexed" and color.indexed in {2, 10})
            ):
                red_cells.append(cell.coordinate)
            if cell.data_type == "f":
                computed = cached[cell.coordinate]
                value = None if computed.data_type == "e" else computed.value
                formulas[cell.coordinate] = {
                    "formula": getattr(cell.value, "text", str(cell.value)),
                    "cached": _json_value(computed.value),
                }
                if cell.column in distance_columns:
                    if _cached_excel_number(value) is not None:
                        decimal_value = _distance_formula_value(sheet, cached, cell.coordinate, verify_display=True)
                        if decimal_value is not None:
                            decimal_text = format(decimal_value, "f")
                            if "." in decimal_text:
                                decimal_text = decimal_text.rstrip("0").rstrip(".")
                            if len(decimal_text) <= 64:
                                formulas[cell.coordinate]["display_decimal"] = decimal_text
                    else:
                        decimal_value = _distance_formula_value(sheet, cached, cell.coordinate)
                        value = float(decimal_value) if decimal_value is not None else None
                        if value is not None:
                            formulas[cell.coordinate]["evaluated"] = value
                if value is None:
                    _issue(
                        issues,
                        "FORMULA_UNRESOLVED",
                        "公式没有可用缓存值，待确认",
                        sheet.title,
                        cell.row,
                        cell.coordinate,
                    )
            elif cell.data_type == "e":
                _issue(
                    issues,
                    "CELL_ERROR",
                    "单元格含 Excel 错误值，待确认",
                    sheet.title,
                    cell.row,
                    cell.coordinate,
                )
                value = None
            cells.append(value)
        rows.append(cells)
    merges = list(sheet.merged_cells.ranges)
    for merged in merges:
        value = rows[merged.min_row - 1][merged.min_col - 1]
        # Merged columns are often presentation headers. Only carry vertical group labels into data rows.
        if merged.min_col == merged.max_col:
            for index in range(merged.min_row, merged.max_row):
                rows[index][merged.min_col - 1] = value
    return rows, {
        "name": sheet.title,
        "merged_ranges": [str(item) for item in merges],
        "formulas": formulas,
        "red_cells": red_cells,
        "red_source_values": {
            coord: formulas[coord]["formula"] if coord in formulas else _json_value(sheet[coord].value)
            for coord in red_cells
        },
    }


def _add_station_form(item: dict) -> None:
    text = item.get("original_station_form", "")
    for key, vocabulary in {
        "environment": {"高架": "elevated", "地下": "underground", "地面": "at_grade"},
        "platform_type": {"侧式": "side", "岛式": "island"},
    }.items():
        matches = [label for source, label in vocabulary.items() if source in text]
        if len(matches) == 1 and key not in item:
            item[key] = matches[0]


def _read_mainline_metadata(
    data: dict, kind: str, rows: list[list], title: str, issues: list[dict], points: list[dict]
) -> None:
    side = data[kind]
    labels = {
        _key(alias): field
        for field in ("start_m", "end_m", "direction", "prefix")
        for alias in SIDE[field]
    }
    found: dict[str, set] = {}
    headers: dict[str, int] = {}
    for row in rows:
        mapped = {field: index for index, field in _mapping(row, POINT).items()}
        if {"mileage_m", "station_id", "code"}.issubset(mapped):
            headers = mapped
        for index, cell in enumerate(row[:-1]):
            field = labels.get(_key(cell))
            if (
                not field
                or row[index + 1] in (None, "")
                or _key(row[index + 1]) in labels
            ):
                continue
            value = _parsed(field, row[index + 1])
            if value is None or (field == "direction" and value not in {"up", "down"}):
                continue
            found.setdefault(field, set()).add(value)
    if headers:
        station_column = headers["station_id"]
        mileage_column = headers["mileage_m"]
        project = ""
        points_by_row = {point["source_row"]: point for point in points}
        for number, row in enumerate(rows, 1):
            heading = row[mileage_column]
            if isinstance(heading, str) and re.fullmatch(r".+线(?:[一二三四五六七八九十0-9]+期)?", heading.strip()) and sum(
                cell not in (None, "") for cell in row
            ) == 1:
                project = heading.strip()
            if project and number in points_by_row:
                points_by_row[number]["source_project"] = project
            station_text = str(row[station_column] or "").strip()
            mileage = _number(row[mileage_column])
            if mileage is None:
                continue
            if "设计起点" in station_text:
                found.setdefault("start_m", set()).add(mileage)
            if "设计终点" in station_text:
                found.setdefault("end_m", set()).add(mileage)
            station = re.fullmatch(r"(\d+)\s*[.．、-]\s*(\D.+)", station_text)
            if station and not row[headers["code"]]:
                details = " ".join(str(cell) for cell in row if isinstance(cell, str))
                platform = re.search(r"站台长度\s*(\d+(?:\.\d+)?)\s*[mM米]", details)
                item = {
                    "code": station[1], "name": station[2], f"{kind}_m": mileage,
                    "source_sheet": title, "source_row": number, "original_station_form": details,
                }
                if project:
                    item["source_project"] = project
                if platform:
                    item["platform_length_m"] = _number(platform[1])
                _add_station_form(item)
                data["stations"].append(item)
            for cell in row:
                if not isinstance(cell, str):
                    continue
                match = re.fullmatch(
                    r"\s*([A-Z]*\d+\+\d+(?:\.\d+)?)\s*(长链|短链)\s*(\d+(?:\.\d+)?)\s*[mM米]\s*[=＝]\s*([A-Z]*\d+\+\d+(?:\.\d+)?)\s*",
                    cell, re.IGNORECASE,
                )
                if not match:
                    continue
                before, after = _number(match[1]), _number(match[4])
                expected = float(match[3]) * (1 if match[2] == "长链" else -1)
                inconsistent = before is None or after is None or abs(before - after - expected) > 0.002
                data["chainages"].append({
                    "side": kind, "before_m": before, "after_m": after, "remark": cell,
                    "source_sheet": title, "source_row": number, "requires_review": inconsistent,
                })
                if inconsistent:
                    _issue(issues, "CHAINAGE_DELTA_CONFLICT", "长短链两端里程与标注差值不一致，须人工复核", title, number)
    for field, values in found.items():
        if field in side:
            values.add(side[field])
        if len(values) == 1:
            side[field] = next(iter(values))
        else:
            side.pop(field, None)
            _issue(
                issues,
                "ALIGNMENT_METADATA_CONFLICT",
                "同一线别的设计参数存在冲突，待确认",
                title,
                field=field,
            )
    side.setdefault("direction", "down" if kind == "left" else "up")

    fields = {"start_m", "end_m", "radius_m"}
    curves = _read_rows(rows, CURVE, fields, title, issues)
    existing = {
        (curve.get("start_m"), curve.get("end_m"), curve.get("radius_m"))
        for curve in side["curves"]
    }
    for curve in curves:
        if not fields.issubset(curve):
            continue
        key = (curve["start_m"], curve["end_m"], curve["radius_m"])
        if key not in existing:
            curve.pop("side", None)
            side["curves"].append(curve)
            existing.add(key)


def _read_auxiliary_evidence(rows, title, items, issues):
    if not rows or not items:
        return
    header = [_key(value) for value in rows[0]]
    if _key("AP编号") not in header:
        return
    point_by_row = {point["source_row"]: point for point in items}
    quantity_column = next((i for i, label in enumerate(header) if label in {"数量", "ap数量"}), None)
    if quantity_column is None:
        return
    heading = ""
    for number, row in enumerate(rows[1:], 2):
        point = point_by_row.get(number)
        if title in {"试车线", "车辆段&停车场地下出入线"} and header[0] == "起点里程":
            if point:
                if (mileage := _number(row[0])) is not None:
                    point["mileage_m"] = mileage
                if heading:
                    point["auxiliary_name"] = heading
            elif row[0] is None and len(row) > 1 and isinstance(row[1], str):
                heading = row[1].strip()
        if _key(row[0]) == "合计" and (declared := _number(row[quantity_column])) is not None:
            detail = sum(item.get("quantity", 1) for item in items)
            if detail != declared:
                _issue(issues, "SOURCE_QUANTITY_MISMATCH",
                       f"原表合计 {declared}，编号明细数量 {detail}，待确认", title, number, "quantity")


def _check_project_summaries(data, rows_by_sheet, issues):
    summary = rows_by_sheet.get("数量合计", [])
    counts = Counter()
    for point in data["points"]:
        project = point.get("source_project")
        if project and point.get("side") in {"left", "right"}:
            counts[project, point["side"]] += point.get("quantity", 1)
    ownership_titles = set()
    ownership = rows_by_sheet.get("AP归属区间", [])
    for index, row in enumerate(ownership[:-1]):
        if not row or not isinstance(row[0], str) or not ownership[index + 1] or ownership[index + 1][0] != "车站":
            continue
        if row[0] in ownership_titles:
            _issue(issues, "SOURCE_PROJECT_LABEL_REPEATED",
                   f"原表重复使用工程名称 {row[0]}，工程对应关系待核实", "AP归属区间", index + 1)
        ownership_titles.add(row[0])
    for index in range(2, len(summary)):
        row = summary[index]
        header = [_key(value) for value in summary[index - 1]]
        if not row or row[0] != "已设计" or header[1:3] != ["左线正线段", "右线正线段"]:
            continue
        project = str(summary[index - 2][0] or "").strip()
        for column, side in ((1, "left"), (2, "right")):
            if (project, side) in counts and _number(row[column]) != counts[project, side]:
                detail = counts[project, side]
                _issue(issues, "SOURCE_QUANTITY_MISMATCH",
                       f"{project}{header[column]}原表汇总 {row[column]}，明细 {detail}，待确认",
                       "数量合计", index + 1, "quantity")


def _read_fiber_quantities(rows: list[list], title: str, issues: list[dict], *, canonical: bool) -> list[dict]:
    if canonical:
        items = _read_rows(rows, FIBER_QUANTITY, {"name"}, title, issues)
        for item in items:
            for field in tuple(FIBER_QUANTITY)[2:14] + ("source_row",):
                if field in item:
                    value = item.pop(field)
                    if value.isdecimal():
                        item[field] = int(value)
                    else:
                        _issue(issues, "INVALID_VALUE", "光纤统计数量待确认", title, item.get("source_row"), field)
        return items
    if not rows or tuple(rows[0][:13]) != _FIBER_SOURCE_HEADER:
        return []
    fields = tuple(FIBER_QUANTITY)[2:14]
    items = []
    project = None
    for index, values in enumerate(rows[1:], start=2):
        label = values[0]
        if label in _FIBER_PROJECTS and all(value is None for value in values[1:13]):
            project = _FIBER_PROJECTS[label]
            continue
        if not project or not isinstance(label, str) or not label.partition(".")[0].isdigit():
            continue
        item = {"name": label, "source_project": project, "source_sheet": title, "source_row": index}
        for key, value in zip(fields, values[1:13]):
            if type(value) is int and value >= 0:
                item[key] = value
            elif value is not None:
                _issue(issues, "INVALID_VALUE", "光纤统计数量待确认", title, index, key)
        items.append(item)
    return items


def _apply_sheet(
    data: dict,
    kind: str,
    rows: list[list],
    title: str,
    issues: list[dict],
    *,
    canonical: bool,
    distance_decimals: dict[str, str],
) -> list[dict]:
    if kind == "stations":
        items = _read_rows(rows, STATION, {"name"}, title, issues)
        for item in items:
            _add_station_form(item)
        data["stations"].extend(items)
    elif kind in {"left", "right", "points", "auxiliary_points"}:
        items = _read_rows(
            rows, POINT, {"id"} if canonical else {"code"}, title, issues,
            preserve_distance_evidence=not canonical,
            distance_decimals=distance_decimals,
        )
        if kind == "auxiliary_points" and not canonical:
            from netconsole.services.rail_transit.ap_design_workbook_parallel import read_parallel_auxiliary_rows

            parallel = read_parallel_auxiliary_rows(rows)
            if parallel is not None:
                items = parallel
                for item in items:
                    column = "C" if item["side"] == "left" else "I"
                    coordinate = f"{column}{item['source_row']}"
                    if coordinate in distance_decimals:
                        item["distance_to_prev_display_m"] = distance_decimals[coordinate]
        if kind in {"left", "right"} and not canonical:
            _read_mainline_metadata(data, kind, rows, title, issues, items)
        if kind == "auxiliary_points" and not canonical:
            _read_auxiliary_evidence(rows, title, items, issues)
        for item in items:
            item.setdefault("source_sheet", title)
            if kind in {"left", "right"}:
                item.setdefault("side", kind)
                if not canonical:
                    item.setdefault("direction", data[kind].get("direction"))
            if kind == "auxiliary_points" and not canonical:
                item.setdefault("source_area", title)
                item.setdefault("side", "shared")
                item.setdefault("direction", "not_applicable")
            item.setdefault("source", "import")
            item.setdefault("locked", False)
            item.setdefault("active", True)
        data["points"].extend(items)
    elif kind == "rules":
        items = _read_rows(rows, RULE, {"target_spacing_m"}, title, issues)
        for item in items:
            mode = item.pop("rule_type", "")
            if mode == "variant" or "environment" in item or "radius_max_m" in item:
                data["rules"].setdefault("variants", []).append(item)
            else:
                data["rules"].update(item)
    elif kind == "fiber_statistics":
        items = _read_fiber_quantities(rows, title, issues, canonical=canonical)
        if items:
            data["project_engineering"]["fiber_quantities"] = items
    elif kind in {"project_engineering", "drawings"}:
        fields, required = (
            (PROJECT_ENGINEERING, {"line_name"}) if kind == "project_engineering" else (PROJECT_DRAWING, {"name"})
        )
        items = _read_rows(rows, fields, required, title, issues, allow_empty_required=kind == "project_engineering")
        engineering = data["project_engineering"]
        if kind == "project_engineering" and items:
            project = {key: value for key, value in items[0].items() if key not in {"source_sheet", "source_row"}}
            origin = {key.removeprefix("cad_"): project.pop(key) for key in tuple(project) if key.startswith("cad_")}
            if origin:
                project["cad_origin"] = origin
            engineering.update(project)
            if len(items) > 1:
                _issue(issues, "MULTIPLE_PROJECT_HEADERS", "工程基础资料包含多行，请核对", title)
        elif kind == "drawings" and items:
            engineering["drawings"] = items
    elif kind in {"chainages", "chainage_segments", "regions", "auxiliary", "facility_counts"}:
        fields, required = {
            "chainages": (CHAINAGE, {"before_m", "after_m"}),
            "chainage_segments": (CHAINAGE_SEGMENT, {"side", "number"}),
            "regions": (REGION, {"name"}),
            "auxiliary": (AUXILIARY, {"name"}),
            "facility_counts": (FACILITY_COUNT, {"id"}),
        }[kind]
        items = _read_rows(rows, fields, required, title, issues)
        data[kind].extend(items)
    elif kind in {"side", "curves", "environment", "boundary"}:
        fields, required, target = {
            "side": (SIDE, {"side"}, ""),
            "curves": (CURVE, {"start_m", "end_m", "radius_m"}, "curves"),
            "environment": (
                ENVIRONMENT,
                {"start_m", "end_m", "environment"},
                "environments",
            ),
            "boundary": (BOUNDARY, {"mileage_m"}, "ownership_boundaries"),
        }[kind]
        items = _read_rows(rows, fields, required, title, issues)
        for item in items:
            side = item.pop("side", None)
            if side not in {"left", "right"}:
                _issue(
                    issues,
                    "SIDE_UNRESOLVED",
                    "缺少左/右线，待确认",
                    title,
                    item["source_row"],
                    "side",
                )
                continue
            if target:
                data[side][target].append(item)
            else:
                data[side].update(item)
    else:
        items = []
    return items


def _assign_ids(
    data: dict, seeded: str, issues: list[dict], *, canonical: bool
) -> None:
    auxiliary = {
        (_key(item["name"]), _key(item.get("type"))): item for item in data["auxiliary"]
    }
    for (name, area), item in auxiliary.items():
        item.setdefault(
            "id", str(uuid5(NAMESPACE_URL, f"{seeded}:auxiliary:{name}:{area}"))
        )
    if not canonical:
        merged: dict[tuple[str, str, str], dict] = {}
        for station in data["stations"]:
            raw = str(station.get("name") or "")
            named = re.fullmatch(r"(\d+)\s*[.．、-]\s*(\D.+)", raw)
            if named:
                station.update(code=named[1], name=named[2])
            code = str(station.get("code") or "")
            key = (station.get("source_project", ""), str(int(code)) if code.isdecimal() else code,
                   _key(station["name"]))
            if key not in merged:
                merged[key] = station
            else:
                for field, value in station.items():
                    if value not in (None, ""):
                        merged[key].setdefault(field, value)
        data["stations"] = list(merged.values())
    aliases: dict[str, set[str]] = {}
    station_names = Counter((item.get("code"), item.get("name")) for item in data["stations"])
    for station in data["stations"]:
        code, name = station.get("code", ""), station.get("name", "")
        if not station.get("id") and (code or name):
            identity = f"{seeded}:station:{code}:{name}"
            if station.get("source_project") and station_names[code, name] > 1:
                identity += ":" + station["source_project"]
            station["id"] = str(uuid5(NAMESPACE_URL, identity))
        for value in (station.get("id"), code, name, *station.get("source_station_labels", [])):
            if value:
                aliases.setdefault(_key(value), set()).add(station["id"])
        if code and name:
            aliases.setdefault(_key(f"{code}.{name}"), set()).add(station["id"])
    counts = Counter(point.get("code", "").casefold() for point in data["points"])
    for point in data["points"]:
        code = point.get("code", "")
        if not canonical and point.get("source_area") and not point.get("auxiliary_id"):
            name, area = (
                point.get("auxiliary_name") or point["source_area"],
                point.get("auxiliary_type", ""),
            )
            key = (_key(name), _key(area))
            line = auxiliary.get(key)
            if line is None:
                # The worksheet is an import grouping when the source has no individual facility name.
                line = {
                    "name": name,
                    "type": area,
                    "source_sheet": point["source_sheet"],
                    "id": str(
                        uuid5(NAMESPACE_URL, f"{seeded}:auxiliary:{key[0]}:{key[1]}")
                    ),
                }
                auxiliary[key] = line
                data["auxiliary"].append(line)
            point["auxiliary_id"] = line["id"]
        if code and counts[code.casefold()] > 1:
            _issue(
                issues,
                "DUPLICATE_AP_CODE",
                "AP 编号重复，须确认",
                point["source_sheet"],
                point["source_row"],
                "code",
            )
        if not point.get("id") and (code or point.get("quantity")):
            suffix = code.casefold()
            if not code or counts[suffix] > 1:
                suffix = f"{suffix}:{point['source_sheet']}:{point['source_row']}:{point.get('side', '')}"
            point["id"] = str(uuid5(NAMESPACE_URL, f"{seeded}:point:{suffix}"))
        if not canonical and not point.get("owner_station_id"):
            source_owner = point.get("original_interval_label")
            if source_owner and len(aliases.get(_key(source_owner), ())) == 1:
                point["owner_station_id"] = source_owner
        for field in ("station_id", "owner_station_id"):
            value = point.get(field)
            candidates = aliases.get(_key(value), set())
            if value and not candidates and not canonical:
                point[f"original_{field}"] = point.pop(field)
                _issue(
                    issues,
                    "STATION_UNRESOLVED",
                    "车站引用待确认",
                    point["source_sheet"],
                    point["source_row"],
                    field,
                )
            elif len(candidates) == 1:
                point[field] = next(iter(candidates))
            elif len(candidates) > 1:
                point[f"original_{field}"] = point.pop(field)
                _issue(
                    issues,
                    "STATION_AMBIGUOUS",
                    "车站引用不唯一",
                    point["source_sheet"],
                    point["source_row"],
                    field,
                )
        for field in ("mileage_m", "continuous_m"):
            point.setdefault(field, None)
        for field in ("station_id", "owner_station_id", "interval_id", "remark"):
            point.setdefault(field, "")
        if not point.get("side") or not point.get("direction"):
            _issue(
                issues,
                "POINT_DIRECTION_UNRESOLVED",
                "点位线别或方向待确认",
                point["source_sheet"],
                point["source_row"],
                "direction",
            )


def read_design_workbook(content: bytes, *, identity_scope: str = "") -> dict[str, Any]:
    """Parse XLSX and retain source evidence, with bounded scalar evaluation for AP distance formulas."""
    _check_archive(content)
    data = _empty_data()
    layout: dict[str, Any] = {
        "sheets": [],
        "schema": "",
        "source_sha256": hashlib.sha256(content).hexdigest(),
    }
    issues: list[dict] = []
    try:
        source = load_workbook_without_unsupported_image_warning(
            BytesIO(content), data_only=False, keep_links=False
        )
        cached = load_workbook_without_unsupported_image_warning(
            BytesIO(content), data_only=True, keep_links=False
        )
    except (
        BadZipFile,
        InvalidFileException,
        KeyError,
        OSError,
        ParseError,
        ValueError,
    ) as error:
        raise ValueError("工作簿无法读取") from error
    try:
        if (
            sum(sheet.max_row * sheet.max_column for sheet in source.worksheets)
            > _MAX_GRID_CELLS
        ):
            raise ValueError("工作簿单元格范围过大")
        canonical = "封面" in source and source["封面"]["B1"].value == _SCHEMA
        layout["schema"] = _SCHEMA if canonical else "historical"
        recognized = False
        rows_by_sheet = {}
        for sheet in source.worksheets:
            if sheet.title == _ARCHIVE_SHEET:
                if canonical:
                    try:
                        archive = json.loads(
                            "".join(
                                str(row[0] or "")
                                for row in sheet.iter_rows(values_only=True)
                            )
                        )
                        if isinstance(archive, dict):
                            layout["prior_source"] = archive
                    except (ValueError, TypeError):
                        _issue(
                            issues,
                            "INVALID_SOURCE_LAYOUT",
                            "来源结构档案无法解析",
                            sheet.title,
                        )
                continue
            rows, summary = _sheet_snapshot(sheet, cached[sheet.title], issues)
            rows_by_sheet[sheet.title] = rows
            kind = _SHEET_KIND.get(_key(sheet.title), "unknown")
            recognized |= kind not in {"unknown", "cover", "notes", "summary"}
            summary["kind"] = kind
            items = _apply_sheet(
                data, kind, rows, sheet.title, issues, canonical=canonical,
                distance_decimals={
                    position: formula["display_decimal"]
                    for position, formula in summary["formulas"].items()
                    if "display_decimal" in formula
                },
            )
            if kind == "fiber_statistics" and not canonical:
                for item in items:
                    item["source_sha256"] = layout["source_sha256"]
            if kind not in {"cover"} and (
                not items or kind in {"ownership", "adjustments", "history"}
            ):
                summary["rows"] = [
                    [_json_value(value) for value in row]
                    for row in rows
                    if any(value is not None for value in row)
                ]
            if kind == "unknown":
                _issue(
                    issues, "UNKNOWN_SHEET", "工作表未识别，已保留原始值", sheet.title
                )
            elif (
                not items
                and kind
                not in {
                    "cover",
                    "notes",
                    "ownership",
                    "adjustments",
                    "summary",
                    "engineering_statistics",
                    "fiber_statistics",
                    "history",
                }
                and not canonical
            ):
                _issue(
                    issues,
                    "UNMAPPED_SHEET",
                    "未找到可确认字段，已保留原始值",
                    sheet.title,
                )
            layout["sheets"].append(summary)
        if not recognized:
            raise ValueError("未找到可识别的 AP 布点资料工作表")
        seed = identity_scope or layout["source_sha256"]
        if not canonical:
            from netconsole.services.rail_transit.ap_design_workbook_15 import supplement_line15_auxiliary
            from netconsole.services.rail_transit.ap_design_workbook_s2 import supplement_parallel_alternatives

            _check_project_summaries(data, rows_by_sheet, issues)
            supplement_line15_auxiliary(data, rows_by_sheet, issues, identity_scope=seed)
            supplement_parallel_alternatives(data, rows_by_sheet, issues, identity_scope=seed)
        _assign_ids(
            data, seed, issues, canonical=canonical
        )
        if not canonical:
            from netconsole.services.rail_transit.ap_design_chainage_source import preserve_legacy_auxiliary_chainage
            from netconsole.services.rail_transit.ap_design_historical_geometry import preserve_legacy_geometry

            for title, rows in rows_by_sheet.items():
                preserve_legacy_auxiliary_chainage(data["points"], title, rows)
            preserve_legacy_geometry(data, rows_by_sheet, layout["sheets"])
        if canonical:
            archived = layout.get("prior_source") or {}
            for key, value in (archived.get("design_rule_metadata") or {}).items():
                if key in _ARCHIVED_RULE_FIELDS:
                    data["rules"][key] = value
            data["points"].sort(key=lambda point: point.get("_workbook_position", 0))
            for point in data["points"]:
                point.pop("_workbook_position", None)
    finally:
        source.close()
        cached.close()
    return {"data": data, "issues": issues, "layout": layout}


def _text(cell, value: Any) -> None:
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"


def _append_rows(
    workbook, name: str, columns: dict, rows, *, include_extra: bool = True,
    hidden_fields: tuple[str, ...] = (),
) -> None:
    sheet = workbook.create_sheet(name)
    fields = list(columns)
    sheet.append(
        [labels[0] for labels in columns.values()] + ([_EXTRA] if include_extra else [])
    )
    for row_index, row in enumerate(rows, start=2):
        for index, field in enumerate(fields, start=1):
            value = row.get(field)
            if field == "rules" and isinstance(value, dict):
                value = json.dumps(value, ensure_ascii=False, default=_json_value)
                if len(value) > 32767:
                    raise ValueError("线路布点规则超出 XLSX 单元格容量")
            _text(sheet.cell(row_index, index), value)
        extra = {key: value for key, value in row.items() if key not in columns}
        if include_extra and extra:
            encoded = json.dumps(extra, ensure_ascii=False, default=_json_value)
            if len(encoded) > 32767:
                raise ValueError("工作簿附加字段超出 XLSX 单元格容量")
            _text(sheet.cell(row_index, len(fields) + 1), encoded)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for field in hidden_fields:
        sheet.column_dimensions[get_column_letter(fields.index(field) + 1)].hidden = True


def _append_engineering_statistics(workbook, summary: dict) -> None:
    sheet = workbook.create_sheet("工程AP数量统计")
    sheet.append(["全线合计", "数量", "来源"])
    for row in summary.get("totals", []):
        sheet.append([row.get("name"), row.get("count"), "人工统计" if row.get("source") == "manual" else "设计点位"])
    sheet.append(["全线设计点位量", summary.get("point_total"), "设计点位"])
    sheet.append(["全线人工数量", summary.get("manual_total"), "人工统计"])
    sheet.append(["全线AP总数", summary.get("total"), "汇总"])
    sheet.append([])
    sheet.append([
        "归属车站", "归属AP", "左线", "左线小里程", "左线大里程", "左线待确认", "右线", "右线小里程",
        "右线大里程", "右线待确认", "存车线及折返线", "辅助线路", "出入线", "备注",
    ])
    station_fields = (
        "name", "count", "left", "left_low", "left_high", "left_pending", "right", "right_low", "right_high",
        "right_pending", "stabling", "auxiliary", "access", "remark",
    )
    for row in summary.get("stations", []):
        sheet.append([row.get(key) for key in station_fields])
    sheet.append([])
    sheet.append(["车辆段及停车场", "区域类型", "库内AP", "场站内AP", "其他区域AP", "AP合计", "来源", "备注"])
    facility_types = {"depot": "车辆段", "parking_yard": "停车场", "yard": "停车场", "parking": "停车场"}
    for row in summary.get("facilities", []):
        sheet.append([
            row.get("name"), facility_types.get(row.get("type"), row.get("type")), row.get("indoor_count"),
            row.get("yard_count"), row.get("other_count"), row.get("count"), "人工统计", row.get("remark"),
        ])
    sheet.append([])
    sheet.append(["出入线", "线路类型", "AP数量", "来源"])
    access_types = {
        "depot_entry": "车辆段入段线", "depot_exit": "车辆段出段线", "depot_access": "车辆段出入线",
        "yard_entry": "停车场入场线", "yard_exit": "停车场出场线", "yard_access": "停车场出入线",
    }
    for row in summary.get("access", []):
        sheet.append([row.get("name"), access_types.get(row.get("type"), row.get("type")), row.get("count"), "设计点位"])
    for cells in sheet.iter_rows():
        for cell in cells:
            _text(cell, cell.value)
    sheet.freeze_panes = "A2"


def write_design_workbook(
    data: dict, *, project_name: str = "", layout: dict | None = None
) -> bytes:
    """Write a round-trippable XLSX, preserving optional source structure as non-executable metadata."""
    workbook = Workbook()
    cover = workbook.active
    cover.title = "封面"
    _text(cover["A1"], "AP 布点设计")
    _text(cover["B1"], _SCHEMA)
    _text(cover["A2"], project_name)
    rules = {
        key: value for key, value in data.get("rules", {}).items()
        if key != "variants" and key not in _ARCHIVED_RULE_FIELDS
    }
    variants = [
        {**item, "rule_type": "variant"}
        for item in data.get("rules", {}).get("variants", [])
    ]
    _append_rows(
        workbook,
        "布点规则",
        {**RULE, "rule_type": _RULE_OPTIONS},
        ([rules] if rules else []) + variants,
    )
    _append_rows(workbook, "站点信息", STATION, data.get("stations", []))
    engineering = data.get("project_engineering", {})
    project_row = {key: value for key, value in engineering.items() if key not in {"cad_origin", "drawings", "fiber_quantities"}}
    project_row.update({f"cad_{key}": value for key, value in (engineering.get("cad_origin") or {}).items()})
    _append_rows(workbook, "工程基础资料", PROJECT_ENGINEERING, [project_row] if project_row else [])
    _append_rows(workbook, "CAD图纸资料", PROJECT_DRAWING, engineering.get("drawings", []))
    if engineering.get("fiber_quantities"):
        from netconsole.services.rail_transit.ap_design_quantity_summary import fiber_quantity_summary

        fiber = fiber_quantity_summary(data)
        _append_rows(workbook, "光纤统计", FIBER_QUANTITY, fiber["rows"])
        sheet = workbook.create_sheet("光纤数量合计")
        sheet.append(["口径", "AP需ODF点位数量", "来源"])
        sheet.append(["融二备二", fiber["two_spare_odf"], "光纤统计"])
        sheet.append(["融二备一", fiber["one_spare_odf"], "光纤统计"])
        sheet.freeze_panes = "A2"
    targets = {"curves", "environments", "ownership_boundaries"}
    side_rows = [
        {
            **{
                key: value
                for key, value in data.get(side, {}).items()
                if key not in targets
            },
            "side": side,
        }
        for side in ("left", "right")
    ]
    _append_rows(workbook, "正线设置", SIDE, side_rows)
    for title, target, columns in (
        ("曲线资料", "curves", CURVE),
        ("线路环境", "environments", ENVIRONMENT),
        ("归属分界", "ownership_boundaries", BOUNDARY),
    ):
        _append_rows(
            workbook,
            title,
            columns,
            (
                {**row, "side": side}
                for side in ("left", "right")
                for row in data.get(side, {}).get(target, [])
            ),
        )
    _append_rows(workbook, "长短链", CHAINAGE, data.get("chainages", []))
    _append_rows(workbook, "链段管理", CHAINAGE_SEGMENT, data.get("chainage_segments", []))
    _append_rows(workbook, "工程区域", REGION, data.get("regions", []))
    _append_rows(workbook, "场段人工数量", FACILITY_COUNT, data.get("facility_counts", []))
    _append_rows(workbook, "辅助线路", AUXILIARY, data.get("auxiliary", []))
    engineering_summary = data.get("engineering_summary")
    if project_id := data.get("engineering_summary_project_id"):
        from netconsole.services.rail_transit.ap_design_engineering import engineering_preview

        engineering_summary = engineering_preview(data, project_id)["engineering_summary"]
    if isinstance(engineering_summary, dict):
        _append_engineering_statistics(workbook, engineering_summary)
    interval_labels = data.get("point_interval_labels", {})
    points = [
        {
            **row, "_workbook_position": index,
            "_interval_display": interval_labels.get(row.get("id"), "待确定" if row.get("interval_id") else "未关联"),
        }
        for index, row in enumerate(data.get("points", []))
    ]
    _append_rows(
        workbook,
        "左线正线段",
        POINT,
        (row for row in points if row.get("side") == "left" and not row.get("auxiliary_id")),
        hidden_fields=("interval_id",),
    )
    _append_rows(
        workbook,
        "右线正线段",
        POINT,
        (row for row in points if row.get("side") == "right" and not row.get("auxiliary_id")),
        hidden_fields=("interval_id",),
    )
    _append_rows(
        workbook,
        "辅助线路点位",
        POINT,
        (row for row in points if row.get("auxiliary_id") or row.get("side") not in {"left", "right"}),
        hidden_fields=("interval_id",),
    )
    _append_rows(
        workbook, "AP归属区间", {key: value for key, value in POINT.items() if key != "interval_id"},
        points, include_extra=False,
    )
    summary = [
        {
            "side": side,
            "quantity": sum(
                row.get("quantity", 1) for row in points if row.get("side") == side
            ),
        }
        for side in ("left", "right", "shared")
    ]
    _append_rows(
        workbook,
        "数量合计",
        {"side": ("线别",), "quantity": ("AP数量",)},
        summary,
        include_extra=False,
    )
    rule_metadata = {
        key: value for key, value in data.get("rules", {}).items()
        if key in _ARCHIVED_RULE_FIELDS and key != "workbook_source"
    }
    if layout or rule_metadata:
        archive = workbook.create_sheet(_ARCHIVE_SHEET)
        archive.sheet_state = "hidden"
        metadata = dict(layout or {})
        if rule_metadata:
            metadata["design_rule_metadata"] = rule_metadata
        encoded = json.dumps(metadata, ensure_ascii=False, default=_json_value)
        for index, start in enumerate(range(0, len(encoded), 30_000), start=1):
            _text(archive.cell(index, 1), encoded[start : start + 30_000])
    with BytesIO() as output:
        workbook.save(output)
        workbook.close()
        return output.getvalue()
