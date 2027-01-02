"""Reconcile the two independently issued Hangzhou Line 9 phase-one sources."""

import hashlib
import re
from io import BytesIO
from uuid import NAMESPACE_URL, uuid5

from netconsole.services.rail_transit.ap_design_workbook import _check_archive
from netconsole.utils.excel_workbook import load_workbook_without_unsupported_image_warning
from netconsole.utils.mileage import parse_mileage_to_meters

_NUMBERING = "一期区间AP编号"
_TRACKS = ("左线&车场出入线", "右线&车场出入线")
_FACILITY = "车辆段&停车场"


def _uid(value):
    return str(uuid5(NAMESPACE_URL, f"netconsole:hangzhou-line9-phase1:{value}"))


def _sheets(content, required):
    _check_archive(content)
    workbook = load_workbook_without_unsupported_image_warning(BytesIO(content), data_only=True, keep_links=False, read_only=True)
    try:
        sheets = {}
        for sheet in workbook:
            name = sheet.title.strip()
            if name not in required:
                continue
            if name in sheets:
                raise ValueError(f"一期资料包含名称重复的工作表：{name}")
            sheets[name] = sheet
        if not required <= sheets.keys():
            raise ValueError(f"一期资料缺少工作表：{', '.join(sorted(required - sheets.keys()))}")
        if sum(sheets[name].max_row * sheets[name].max_column for name in required) > 500_000:
            raise ValueError("一期工作簿单元格范围过大")
        return {name: list(sheets[name].values) for name in required}
    finally:
        workbook.close()


def _point(code, sheet, row, **fields):
    return {
        "id": _uid(f"point:{code}"), "code": code, "active": True, "locked": True,
        "source": "import", "source_sheet": sheet, "source_row": row, "quantity": 1, **fields,
    }


def _numbered_range(label, quantity):
    match = re.fullmatch(r"([A-Z-]+?)(\d+)\s*--\s*([A-Z-]+?)(\d+)", str(label or "").strip())
    if not match:
        raise ValueError(f"无法识别一期库内编号范围：{label}")
    prefix, first, last_prefix, last = match.groups()
    if prefix.replace("-", "") != last_prefix.replace("-", "") or int(last) - int(first) + 1 != quantity:
        raise ValueError(f"一期库内编号与数量不符：{label}")
    return [f"{prefix}{number:0{len(first)}d}" for number in range(int(first), int(last) + 1)]


def prepare_line9_phase1(numbering, plan, *, nodes=()):
    numbered = _sheets(numbering, {_NUMBERING})[_NUMBERING]
    source = _sheets(plan, {*_TRACKS, _FACILITY, "数量合计"})
    if (len(numbered) < 3 or len(numbered[1]) < 17
            or any(numbered[1][index] != "AP设计编号" for index in (2, 11))
            or any(len(source[sheet]) < 2 or len(source[sheet][0]) < 12
                   or source[sheet][0][8] != "AP编号" for sheet in _TRACKS)
            or len(source[_FACILITY]) < 2 or len(source[_FACILITY][0]) < 7
            or source[_FACILITY][0][5] != "AP编号"
            or len(source["数量合计"]) < 3 or len(source["数量合计"][2]) < 15):
        raise ValueError("工作簿版式与一期编号表和 V1.7 工程方案不一致")
    if list(source["数量合计"][2][column] for column in (2, 5, 8, 10, 12, 13, 14)) != [210, 210, 24, 18, 20, 8, 490]:
        raise ValueError("V1.7 数量合计与一期 490 点口径不符")
    points, stations, auxiliary, issues = [], {}, [], []
    regions = [
        {"id": _uid("CLD"), "name": "昌达路车辆段", "type": "depot"},
        {"id": _uid("TCC"), "name": "四堡停车场", "type": "parking_yard"},
    ]
    data = {"stations": [], "points": points, "auxiliary": auxiliary, "regions": regions,
            "project_engineering": {"line_name": "杭州地铁9号线一期"},
            "rules": {"line_name": "杭州地铁9号线一期", "min_spacing_m": 80, "target_spacing_m": 130, "max_spacing_m": 170}}
    for side, direction, prefix, offset, sheet in zip(("left", "right"), ("down", "up"), ("Z", "Y"), (0, 9), _TRACKS):
        supplemental = {}
        curves = []
        access = {}
        for row, values in enumerate(source[sheet][1:], 2):
            mileage, station, form, distance, quantity, radius, start, end, code, _, _, remark = values[:12]
            meters = parse_mileage_to_meters(mileage)
            if station and (match := re.fullmatch(r"(\d+)\.(.+)", str(station))):
                order, name = match.groups()
                record = stations.setdefault(name, {"id": _uid(f"station:{name}"), "name": name, "engineering_name": name,
                                                    "operating_name_status": "pending", "sequence": int(order),
                                                    "original_station_form": form, "source_sheet": sheet, "source_row": row})
                record[f"{side}_m"] = meters
            if code and re.fullmatch(f"{prefix}\\d+", str(code)):
                supplemental[code] = (row, meters, distance)
            if isinstance(mileage, str) and (chain := re.match(r"([A-Z]+XK)\d", mileage)):
                group = access.setdefault(chain[1], {"points": [], "curves": [], "endpoints": [], "notes": []})
                if remark:
                    group["notes"].append(str(remark))
                    group["endpoints"].extend(parse_mileage_to_meters(mark) for mark in re.findall(rf"{chain[1]}\d+\+\d+(?:\.\d+)?", str(remark)))
                if radius and start is not None and end is not None:
                    group["curves"].append({"radius_m": radius, "start_m": parse_mileage_to_meters(start),
                                            "end_m": parse_mileage_to_meters(end), "source_row": row})
                if code and quantity == 1 and meters is not None:
                    group["points"].append((code, row, meters, distance))
            elif radius and start is not None and end is not None:
                curves.append({"radius_m": radius, "start_m": parse_mileage_to_meters(start),
                               "end_m": parse_mileage_to_meters(end), "source_row": row})
        interval = owner = station_code = ""
        main = []
        for row, values in enumerate(numbered[2:], 3):
            section, owner_cell, code, mileage, distance, code_cell, operating, remark = values[offset:offset + 8]
            interval = str(section).strip() if section else interval
            owner = str(owner_cell).strip() if owner_cell else owner
            station_code = str(code_cell) if code_cell is not None else station_code
            if not code:
                continue
            meters = parse_mileage_to_meters(mileage)
            if not re.fullmatch(f"{prefix}\\d+", str(code)) or meters is None or owner not in stations or not interval:
                raise ValueError(f"一期编号表第 {row} 行 {side} 缺少有效身份、里程或归属")
            bounds = [stations.get(item.strip(), {}).get("id", "") for item in interval.split("-")]
            point = _point(code, _NUMBERING, row, side=side, direction=direction, mileage_m=meters, chainage_prefix="K",
                           operating_code=operating, original_station_code=station_code, original_mileage=mileage,
                           original_interval_label=interval, distance_to_prev_m=distance, remark=remark or "",
                           owner_station_id=stations[owner]["id"], interval_id=_uid(f"interval:{interval}"),
                           interval_source="workbook_station_chainage", from_station_id=bounds[0],
                           to_station_id=bounds[1] if len(bounds) == 2 else "")
            main.append(point)
            if code in supplemental:
                source_row, other_mileage, other_distance = supplemental[code]
                point["supplemental_source"] = {"sheet": sheet, "row": source_row, "mileage_m": other_mileage, "distance_to_prev_m": other_distance}
                if meters != other_mileage or distance != other_distance:
                    issues.append({"code": "PHASE1_SOURCE_DIFFERENCE", "sheet": sheet, "row": source_row,
                                   "message": f"{code} 编号表里程/间距 {meters}/{distance}，V1.7 {other_mileage}/{other_distance}，采用编号表"})
        if len(main) != 210 or len({point["code"] for point in main}) != 210:
            raise ValueError(f"一期 {side} 编号表必须包含 210 个唯一点位")
        points.extend(main)
        outside = sorted(supplemental.keys() - {point["code"] for point in main})
        for code in outside:
            issues.append({"code": "PHASE1_PLAN_ONLY", "sheet": sheet, "row": supplemental[code][0],
                           "message": f"{code} 仅见于 V1.7，保留来源差异"})
        data[side] = {"start_m": min(point["mileage_m"] for point in main), "end_m": 46682,
                      "chainage_prefix": "K", "direction": direction, "prefix": prefix, "curves": curves}
        for chain, group in access.items():
            codes = group["points"]
            if not codes or len(group["endpoints"]) < 2:
                raise ValueError(f"{sheet} {chain} 缺少出入线点位或端点")
            facility = codes[0][0].split("-")[0]
            entering = chain in {"RDXK", "RCXK"}
            group_id = _uid(f"aux:{chain}")
            name = next(item["name"] for item in regions if item["id"] == _uid(facility))
            auxiliary.append({"id": group_id, "name": f"{name}{'入场' if entering else '出场'}线",
                              "type": f"{'depot' if facility == 'CLD' else 'yard'}_{'entry' if entering else 'exit'}",
                              "region_id": _uid(facility), "connection_uid": _uid(f"connection:{facility}"),
                              "start_name": "正线接轨端", "end_name": name, "positioning": "chainage",
                              "direction": direction, "chainage_prefix": chain, "start_m": min(group["endpoints"]),
                              "end_m": max(group["endpoints"]), "curves": group["curves"], "source_notes": group["notes"]})
            points.extend(_point(code, sheet, row, side=side, direction=direction, auxiliary_id=group_id,
                                 auxiliary_type=auxiliary[-1]["type"], chainage_prefix=chain, mileage_m=meters, distance_to_prev_m=distance)
                          for code, row, meters, distance in codes)
    for row, values in enumerate(source[_FACILITY][1:], 2):
        _, location, _, coordinates, quantity, label, _ = values[:7]
        if not quantity:
            continue
        codes = _numbered_range(label, quantity)
        region = _uid(codes[0].split("-")[0])
        group_id = _uid(f"aux:{codes[0]}")
        auxiliary.append({"id": group_id, "type": "depot_track", "name": location, "region_id": region, "positioning": "unpositioned"})
        points.extend(_point(code, _FACILITY, row, side="shared", direction="not_applicable",
                             auxiliary_id=group_id, location=location, source_coordinates=coordinates) for code in codes)
    if len(points) != 490 or len({point["id"] for point in points}) != 490:
        raise ValueError("两份一期资料未能核对出 490 个唯一 AP 点位")
    for name, station in stations.items():
        candidates = [node for node in nodes if node.kind == "station" and (
            node.name == name or any(alias.name == name and not alias.valid_to for alias in getattr(node, "aliases", ()))
        )]
        if len(candidates) == 1:
            station.update(station_uid=candidates[0].uid, official_name=candidates[0].name,
                           name=candidates[0].name, operating_name_status="verified")
    data["stations"] = sorted(stations.values(), key=lambda row: row["sequence"])
    hashes = [hashlib.sha256(content).hexdigest() for content in (numbering, plan)]
    layout = {"schema": "hangzhou-line9-phase1", "source_sha256": hashlib.sha256("".join(hashes).encode()).hexdigest(),
              "numbering_sha256": hashes[0], "plan_sha256": hashes[1], "sheets": [], "reconciliation": issues}
    data["rules"]["source_workbook_identity"] = {"sha256": layout["source_sha256"], "source_version": "V1.7 + 一期编号表"}
    return {"data": data, "issues": issues, "layout": layout}
