"""Read historical auxiliary worksheets with parallel and sectional point bands."""

import math
import re
import unicodedata
from uuid import NAMESPACE_URL, uuid5

from netconsole.services.rail_transit.ap_design_workbook_parallel import read_parallel_auxiliary_rows


def _key(value: object) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or ""))).casefold()


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _cell(row: list, index: int):
    return row[index] if index < len(row) else None


def _number(value: object) -> int | float | None:
    return value if type(value) in {int, float} and math.isfinite(value) else None


def _quantity(value: object) -> int:
    number = _number(value)
    return int(number) if number is not None and number > 0 and number == int(number) else 0


def _sheet(
    sheets: dict[str, list[list]], signature: dict[int, str],
) -> tuple[str, list[list]] | None:
    matches = [
        (title, rows) for title, rows in sheets.items()
        if rows and all(_key(_cell(rows[0], column)) == _key(label) for column, label in signature.items())
    ]
    return matches[0] if len(matches) == 1 else None


def _issue(issues: list[dict], code: str, message: str, sheet: str, row: int, field: str) -> None:
    issues.append({"code": code, "message": message, "sheet": sheet, "row": row, "field": field})


def _line(data: dict, scope: str, sheet: str, name: str, area: str, row: int) -> str:
    identifier = str(uuid5(NAMESPACE_URL, f"{scope}:auxiliary:{sheet}:{row}:{name}"))
    data["auxiliary"].append({
        "id": identifier, "name": name, "type": area, "source_sheet": sheet, "source_row": row,
    })
    return identifier


def _point(
    data: dict, scope: str, sheet: str, row: int, line_id: str, side: str, quantity: int, **fields,
) -> None:
    code = _text(fields.pop("code", None))
    data["points"].append({
        "id": str(uuid5(NAMESPACE_URL, f"{scope}:auxiliary-point:{sheet}:{row}:{side}")),
        "code": code, "side": side, "direction": "not_applicable", "quantity": quantity,
        "source": "import", "active": True, "locked": False, "auxiliary_id": line_id,
        "source_sheet": sheet, "source_row": row,
        **{key: value for key, value in fields.items() if value is not None and value != ""},
    })


def _stabling(data: dict, scope: str, title: str, rows: list[list], points: list[dict]) -> None:
    station_by_row: dict[tuple[int, str], tuple[str, int]] = {}
    for side, column in (("left", 1), ("right", 7)):
        station, station_row = "", 0
        for row_number, row in enumerate(rows[1:], 2):
            name = _text(_cell(row, column))
            if name:
                station, station_row = name, row_number
            station_by_row[row_number, side] = station, station_row

    line_ids: dict[tuple[int, str], str] = {}
    for point in points:
        row_number, side = point["source_row"], point["side"]
        row = rows[row_number - 1]
        station, station_row = station_by_row[row_number, side]
        count = _quantity(point.get("quantity"))
        if not count:
            continue
        remark = point["remark"]
        area = "stabling" if "存车" in remark else "turnback" if "折返" in remark else "other"
        key = station_row, station
        if key not in line_ids:
            line_ids[key] = _line(data, scope, title, station or title, area, station_row or row_number)
        _point(
            data, scope, title, row_number, line_ids[key], side, count,
            code=point["code"], mileage_m=point["mileage_m"], station_id=station,
            owner_station_id=_cell(row, 5) if side == "left" else None,
            distance_to_prev_m=_number(_cell(row, 2 if side == "left" else 8)), remark=remark,
        )


def _access(data: dict, scope: str, title: str, rows: list[list]) -> None:
    line_id = ""
    side = ""
    for row_number, row in enumerate(rows[1:], 2):
        first = _text(_cell(row, 0))
        if ("车辆段" in first or "停车场" in first) and first.endswith(("左线", "右线")):
            area = "depot_access" if "车辆段" in first else "yard_access"
            line_id = _line(data, scope, title, first, area, row_number)
            side = "left" if first.endswith("左线") else "right"
        mileage = _number(_cell(row, 0))
        count = _quantity(_cell(row, 2))
        if not line_id or mileage is None or not count:
            continue
        _point(
            data, scope, title, row_number, line_id, side, count,
            code=_cell(row, 6), mileage_m=mileage, owner_station_id=_cell(row, 7),
            distance_to_prev_m=_number(_cell(row, 1)), curve_radius_m=_number(_cell(row, 3)),
            curve_start_m=_number(_cell(row, 4)), curve_end_m=_number(_cell(row, 5)),
            chainage_note=_text(_cell(row, 8)), remark=_text(_cell(row, 9)),
        )


def _workshops(data: dict, scope: str, title: str, rows: list[list]) -> None:
    area_types = {"咽喉区": "throat", "运用库": "operations", "列检库": "inspection", "检修库": "maintenance"}
    facility = ""
    for row_number, row in enumerate(rows[1:], 2):
        facility = _text(_cell(row, 0)) or facility
        location = _text(_cell(row, 1))
        count = _quantity(_cell(row, 4))
        code = _text(_cell(row, 5))
        if not facility or not location or not count:
            continue
        name = f"{facility} / {location}"
        line_id = _line(data, scope, title, name, area_types.get(location, "other"), row_number)
        _point(
            data, scope, title, row_number, line_id, "shared", count, code=code, location=name,
            placement_rule=_text(_cell(row, 2)), drawing_location=_text(_cell(row, 3)),
            remark=_text(_cell(row, 6)),
        )


def _summary(data: dict, sheets: dict[str, list[list]], issues: list[dict]) -> None:
    summary = _sheet(sheets, {2: "左线（正线段）", 3: "右线（正线段）", 4: "存车线&折返线", 11: "总数"})
    if not summary:
        return
    title, rows = summary
    for row_number, row in enumerate(rows[1:], 2):
        if _key(_cell(row, 1)) != _key("已设计AP数量"):
            continue
        total = _quantity(_cell(row, 11))
        recorded = sum(_quantity(point.get("quantity", 1)) for point in data["points"])
        data["rules"]["source_quantity_summary"] = {
            "sheet": title,
            "row": row_number,
            "declared": total,
            "detail": recorded,
        }
        if total != recorded:
            _issue(
                issues, "SOURCE_QUANTITY_MISMATCH",
                f"原表汇总 {total}，可核对的点位明细数量 {recorded}，相差 {total - recorded}，待确认",
                title, row_number, "quantity",
            )
        return


def supplement_line15_auxiliary(
    data: dict, rows_by_sheet: dict[str, list[list]], issues: list[dict], *, identity_scope: str,
) -> None:
    """Replace generic auxiliary records only when the three source table signatures agree."""
    parallel = [
        (title, rows, points) for title, rows in rows_by_sheet.items()
        if (points := read_parallel_auxiliary_rows(rows, include_unnumbered=True)) is not None
    ]
    access = _sheet(rows_by_sheet, {
        0: "里程", 2: "数量", 3: "曲线半径", 6: "AP编号", 8: "长/短链",
    })
    workshops = _sheet(rows_by_sheet, {
        1: "位置", 2: "布点原则", 3: "布点坐标说明", 4: "AP数量", 5: "AP编号",
    })
    if not (len(parallel) == 1 and access and workshops):
        return
    stabling = parallel[0]

    replaced_titles = {sheet[0] for sheet in (stabling, access, workshops)}
    data["points"] = [point for point in data["points"] if point.get("source_sheet") not in replaced_titles]
    data["auxiliary"] = [line for line in data["auxiliary"] if line.get("source_sheet") not in replaced_titles]
    issues[:] = [
        issue for issue in issues
        if issue.get("sheet") not in replaced_titles or issue.get("code") != "UNMAPPED_SHEET"
    ]
    _stabling(data, identity_scope, *stabling)
    _access(data, identity_scope, *access)
    _workshops(data, identity_scope, *workshops)

    for point in data["points"]:
        if point.get("source_sheet") in replaced_titles and not point["code"]:
            _issue(
                issues, "POINT_CODE_UNRESOLVED", "来源行未配置 AP 编号，发布前需确认",
                point["source_sheet"], point["source_row"], "code",
            )
    _summary(data, rows_by_sheet, issues)
