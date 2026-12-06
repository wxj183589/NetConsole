"""Preserve geometry explicitly supported by historical workbook cells."""

import re
from uuid import NAMESPACE_URL, uuid5

from netconsole.services.rail_transit.ap_design_chainage_source import _prefix
from netconsole.utils.mileage import parse_mileage_to_meters


def _track(line, points, *, name, source_range, station_id):
    sheet = line["source_sheet"]
    return {
        "id": str(uuid5(NAMESPACE_URL, f"{line['id']}/{sheet}/{source_range}")),
        "side": points[0]["side"], "name": name, "station_id": station_id,
        "source_sheet": sheet, "source_range": source_range,
        "observed_start_m": min(p["mileage_m"] for p in points),
        "observed_end_m": max(p["mileage_m"] for p in points),
        "point_ids": [p["id"] for p in points],
    }


def _stabling_tracks(line, points, rows, station_ids):
    if not rows or len(rows[0]) < 12 or (rows[0][0], rows[0][6]) != ("左线里程", "右线里程"):
        return []
    tracks = []
    for row_number, row in enumerate(rows[1:], 2):
        if not re.fullmatch(r"(?:2|两)\s*条存车线", str(row[11] or "").strip()):
            continue
        if row_number > 2 and rows[row_number - 2][11] == row[11]:
            continue
        end = next((n - 1 for n in range(row_number + 1, len(rows) + 1)
                    if rows[n - 1][11] != row[11]), len(rows))
        header = rows[row_number - 2]
        for side, side_label, start_col, end_col, station_col in (
            ("left", "左线", "A", "E", 1), ("right", "右线", "G", "K", 7),
        ):
            selected = [p for p in points if p["side"] == side and row_number <= p["source_row"] <= end]
            station_id = station_ids.get(header[station_col])
            if station_id and selected and all(p.get("owner_station_id") == station_id for p in selected):
                tracks.append({**_track(line, selected, name=f"{side_label}存车线", station_id=station_id,
                                        source_range=f"{start_col}{row_number - 1}:{end_col}{end}"),
                               "track_count_cell": f"L{row_number}", "track_count_raw": row[11]})
    return tracks


def _access_track(line, points, rows):
    if not rows or rows[0][0] != "里程" or not points:
        return []
    first, last = min(p["source_row"] for p in points), max(p["source_row"] for p in points)
    if first < 4 or last >= len(rows):
        return []
    name = rows[first - 3][0]
    origin, start_label = rows[first - 2][:2]
    terminal, end_label = rows[last][:2]
    owners = {p.get("owner_station_id") for p in points}
    prefix = _prefix(origin)
    start = parse_mileage_to_meters(str(origin)[len(prefix):]) if prefix else parse_mileage_to_meters(origin)
    end = parse_mileage_to_meters(terminal)
    if (not isinstance(name, str) or "线" not in name or "设计起点" not in str(start_label)
            or "设计终点" not in str(end_label) or None in (start, end)
            or len(owners) != 1 or len({p["side"] for p in points}) != 1
            or not all(start <= p["mileage_m"] <= end for p in points) or start >= end):
        return []
    return [{**_track(line, points, name=name, source_range=f"A{first - 2}:B{last + 1}",
                      station_id=next(iter(owners))),
             "start_m": start, "end_m": end, "start_name": start_label, "end_name": end_label,
             "chainage_prefix": prefix, "start_source": {"cell": f"A{first - 1}", "raw": origin},
             "end_source": {"cell": f"A{last + 1}", "raw": terminal}}]


def preserve_legacy_geometry(data, rows_by_sheet, sheets):
    points = {}
    for point in data["points"]:
        points.setdefault(point["source_sheet"], {})[point["source_row"], point["side"]] = point
    station_ids = {f"{s.get('code')}.{s.get('name')}": s["id"] for s in data["stations"]}
    for line in data["auxiliary"]:
        title = line.get("source_sheet")
        local = [p for p in points.get(title, {}).values()
                 if p.get("auxiliary_id") == line["id"] and p.get("mileage_m") is not None]
        rows = rows_by_sheet.get(title, [])
        if title == "存车线&折返线":
            tracks = _stabling_tracks(line, local, rows, station_ids)
        elif title == "车辆段&停车场出入线":
            tracks = _access_track(line, local, rows)
        else:
            continue
        if tracks:
            line["source_tracks"] = tracks

    formulas = {sheet["name"]: sheet["formulas"] for sheet in sheets}
    for equation in data["chainages"]:
        title, side, row = equation.get("source_sheet"), equation.get("side"), equation.get("source_row")
        before, after = equation.get("before_m"), equation.get("after_m")
        if side not in ("left", "right") or equation.get("requires_review") or not row or None in (before, after) or after >= before:
            continue
        sheet = formulas.get(title, {})
        prev, current = (points.get(title, {}).get((n, side)) for n in (row - 1, row))
        if not prev or not current or None in (prev.get("mileage_m"), current.get("mileage_m")):
            continue
        previous_formula = sheet.get(f"A{row - 1}", {}).get("formula", "").replace(" ", "")
        current_formula = sheet.get(f"A{row}", {}).get("formula", "").replace(" ", "")
        adjustment = re.fullmatch(rf"=A{row - 1}\+C{row}-(\d+(?:\.\d+)?)(?:[+-]\d+(?:\.\d+)?)*", current_formula)
        if (after < prev["mileage_m"] < before < current["mileage_m"]
                and previous_formula == f"=A{row - 2}+C{row - 1}"
                and adjustment and abs(float(adjustment[1]) - (before - after)) < 1):
            data[side].setdefault("source_projection_chainage_segments", {})[prev["id"]] = {
                "before_equation_row": row, "source_sheet": title, "source_range": f"A{row - 1}:A{row}",
                "source_row": row - 1, "mileage_m": prev["mileage_m"],
            }
