"""AP workbook interpretation for mutually exclusive access-line deployments."""

from __future__ import annotations

import re
from collections import defaultdict


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _quantity(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 < value <= 50_000 or int(value) != value:
        return None
    return int(value)


def _issue(issues: list[dict], code: str, message: str, sheet: str) -> None:
    issues.append(
        {"code": code, "message": message, "sheet": sheet, "row": None, "field": ""}
    )


def _access_rows(points: list[dict], rows: list[list]) -> None:
    headings = {
        index: row[0]
        for index, row in enumerate(rows, start=1)
        if row
        and isinstance(row[0], str)
        and re.search(r"出入(?:段)?线(?:左线|右线)$", row[0])
    }
    for point in points:
        previous = [key for key in headings if key < point["source_row"]]
        if not previous:
            continue
        label = headings[max(previous)]
        point["auxiliary_name"] = label
        point["auxiliary_type"] = "access_line"
        point["access_track"] = (
            "shared"
            if "左右共用" in point.get("remark", "")
            else ("left" if label.endswith("左线") else "right")
        )


def _facility_rows(
    data: dict, rows_by_sheet: dict[str, list[list]], issues: list[dict]
) -> None:
    known = next(
        (
            (name, rows)
            for name, rows in rows_by_sheet.items()
            if "咽喉区&运用库" == name.strip()
        ),
        None,
    )
    if not known:
        return
    title, rows = known
    if not rows or rows[0][1] != "位置" or rows[0][4] != "AP数量":
        return
    already_parsed = {
        point["source_row"]
        for point in data["points"]
        if point["source_sheet"] == title
    }
    synthesized = 0
    for index, row in enumerate(rows[1:], start=2):
        facility, area = (_text(value) for value in row[:2])
        count = _quantity(row[4])
        if (
            index in already_parsed
            or not facility
            or not area
            or count is None
            or row[5] not in (None, "")
        ):
            continue
        data["points"].append(
            {
                "code": "",
                "quantity": count,
                "source": "import",
                "active": True,
                "locked": False,
                "side": "shared",
                "direction": "not_applicable",
                "source_sheet": title,
                "source_row": index,
                "source_area": title,
                "auxiliary_name": f"{facility} · {area}",
                "auxiliary_type": "facility",
                "location": area,
                "remark": _text(row[6]),
                "source_extra_fields": {
                    "场段": facility,
                    "布点原则": _text(row[2]),
                    "布点坐标说明": _text(row[3]),
                },
            }
        )
        synthesized += count
    if synthesized:
        issues[:] = [
            row
            for row in issues
            if row.get("sheet") != title or row["code"] != "UNMAPPED_SHEET"
        ]


def supplement_parallel_alternatives(
    data: dict,
    rows_by_sheet: dict[str, list[list]],
    issues: list[dict],
    *,
    identity_scope: str = "",
) -> None:
    """Retain the summary's alternatives, applying a single verified deployment to the active draft."""
    shared = next(
        (name for name in rows_by_sheet if "出入线" in name and "部分共用" in name), ""
    )
    dual = next(
        (name for name in rows_by_sheet if "出入线" in name and "双线部署" in name), ""
    )
    if not shared or not dual:
        return
    totals = rows_by_sheet.get("数量合计", [])
    by_sheet = defaultdict(list)
    for point in data["points"]:
        by_sheet[point["source_sheet"]].append(point)
    options = [
        {"mode": "shared", "sheet": shared, "points": by_sheet[shared]},
        {"mode": "dual", "sheet": dual, "points": by_sheet[dual]},
    ]
    for option in options:
        _access_rows(option["points"], rows_by_sheet[option["sheet"]])
        option["access_quantity"] = sum(
            point.get("quantity", 1) for point in option["points"]
        )
    summary = {}
    if totals and len(totals[0]) > 11 and totals[0][11] == "总数":
        for row in totals[2:]:
            expected, depot, parking = (_quantity(row[index]) for index in (11, 5, 8))
            if expected and depot and parking:
                summary.setdefault(depot + parking, expected)
    recognized = (
        len(summary) == 2
        and set(summary) == {option["access_quantity"] for option in options}
        and all(option["points"] for option in options)
    )
    selected = shared if recognized else ""
    if not recognized:
        _issue(
            issues,
            "ACCESS_ALTERNATIVES_UNRESOLVED",
            "出入线双线与部分共用为互斥方案，数量未对齐，待确认",
            "数量合计",
        )
    else:
        _issue(
            issues,
            "ACCESS_ALTERNATIVE_SELECTED",
            "已按数量合计默认采用部分共用方案，保留双线部署作为备选",
            "数量合计",
        )
    for option in options:
        option["workbook_total"] = summary.get(option["access_quantity"])
        option["points"] = [dict(point) for point in option["points"]]
    data["rules"]["access_line_alternatives"] = {
        "selected": "shared" if recognized else None,
        "options": options,
    }
    data["points"] = [
        point
        for point in data["points"]
        if point["source_sheet"] not in {shared, dual}
        or point["source_sheet"] == selected
    ]
    _facility_rows(data, rows_by_sheet, issues)
