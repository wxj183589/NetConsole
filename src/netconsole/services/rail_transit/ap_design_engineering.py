"""Version-scoped engineering geometry and statistics for the design workspace."""

from collections import defaultdict
from statistics import mean

from netconsole.core.ap_design_geometry import SIDES, DesignInputError, _measurement, _numeric, _ranges, align_geometry, interval_at, station_center
from netconsole.core.ap_design_workflow import engineering_workflow_error
from netconsole.services.rail_transit.ap_design_calculation import Spacing, _spacing_at
from netconsole.services.rail_transit.ap_design_quantity_summary import engineering_quantity_summary


def _groups(points, key, names):
    groups = {}
    for point in points:
        identifier = key(point) or ""
        group = groups.setdefault(identifier, {
            "id": identifier, "name": names.get(identifier, "待完善"), "count": 0, "point_ids": [],
        })
        group["count"] += point.get("quantity") or 1
        group["point_ids"].append(point["id"])
    return list(groups.values())


def _line_spacing(line, points, default, point_spacing=None):
    length = _numeric(line.get("length_m"))
    if length is None and _numeric(line.get("start_m")) is not None and _numeric(line.get("end_m")) is not None:
        length = abs(line["end_m"] - line["start_m"])
    rules = line.get("rules") or default
    if not isinstance(rules, dict):
        rules = {}
    low, high = _numeric(rules.get("min_spacing_m")), _numeric(rules.get("max_spacing_m"))
    evidence = point_spacing or {}
    gaps = [
        evidence.get(point["id"], {}).get("distance_m", _numeric(point.get("distance_to_prev_m"))) for point in points
    ]
    sample = [gap for gap in gaps if gap is not None and gap > 0]
    has_rule = low is not None and high is not None and 0 < low <= high
    statuses = []
    for point, gap in zip(points, gaps):
        state = evidence.get(point["id"], {}).get("status")
        if state is None and has_rule and gap is not None and gap > 0:
            state = "compliant" if low <= gap <= high else "exceeded"
        statuses.append(state or "pending")
    return {
        "length_m": length, "average_spacing_m": mean(sample) if sample else None,
        "min_spacing_m": min(sample, default=None), "max_spacing_m": max(sample, default=None),
        "compliant": statuses.count("compliant"),
        "exceeded": statuses.count("exceeded"),
        "pending": sum(bool(point.get("uncertain") or status == "pending") for point, status in zip(points, statuses)),
    }


def _aux_projection(line, points):
    start, end = _numeric(line.get("start_m")), _numeric(line.get("end_m"))
    length = _numeric(line.get("length_m"))
    if line.get("positioning") == "local":
        start = 0 if start is None else start
        end = start + length if end is None and length is not None else end
    elif line.get("positioning") != "chainage":
        return None
    if start is None or end is None or end <= start or (length is not None and abs(end - start - length) > 1e-6):
        return None
    return {
        "start_m": start, "end_m": end, "length_m": end - start, "direction": "not_applicable",
        "anchors": [{
            "id": bound, "name": line.get(f"{bound}_name") or "线路端点", "kind": "endpoint",
            "mileage_m": mileage, "position_m": mileage - start,
        } for bound, mileage in (("start", start), ("end", end))],
        "intervals": [], "ranges": [],
        "points": [
            {"id": point["id"], "position_m": point["mileage_m"] - start, "interval_id": ""}
            for point in points if _numeric(point.get("mileage_m")) is not None and start <= point["mileage_m"] <= end
        ],
    }


def _measured_gaps(mapped, reverse=False):
    ordered = sorted(mapped, key=lambda row: row["position_m"], reverse=reverse)
    return {
        point["id"]: round(abs(point["position_m"] - previous["position_m"]), 6)
        for previous, point in zip(ordered, ordered[1:])
    }


def _spacing_evidence(mapped, source, rules, reverse=False, design_ranges=None):
    computed = _measured_gaps(mapped, reverse)
    low, high = _numeric(rules.get("min_spacing_m")), _numeric(rules.get("max_spacing_m"))
    result = {}
    for row in mapped:
        uid = row["id"]
        distance = _numeric(source[uid].get("distance_to_prev_m"))
        origin = "source" if distance is not None else "geometry"
        distance = computed.get(uid) if distance is None else distance
        if distance is not None:
            status = "pending"
            lower, upper = low, high
            if design_ranges and distance > 0:
                middle = row["position_m"] + (distance / 2 if reverse else -distance / 2)
                curves, environments = design_ranges
                radius = next((value for start, end, value in curves if start <= middle < end), None)
                environment = next((value for start, end, value in environments if start <= middle < end), None)
                try:
                    requirement = _spacing_at(rules, Spacing.read(rules), radius, environment)
                    lower, upper = requirement.minimum, requirement.maximum
                except DesignInputError:
                    lower = upper = None
            if distance > 0 and lower is not None and upper is not None and 0 < lower <= upper:
                status = "compliant" if lower <= distance <= upper else "exceeded"
            result[uid] = {"distance_m": distance, "source": origin, "status": status}
    return result


def engineering_preview(data, scope, point_interval_labels=None):
    issues, alignments = [], {}
    interval_names, interval_ids = {}, {}
    spacing = {}
    links_by_station = defaultdict(list)
    for line in data.get("auxiliary", []):
        if line.get("station_id"):
            links_by_station[line["station_id"]].append({
                "id": line.get("id"), "name": line.get("name", ""), "type": line.get("type", ""),
            })
    if error := engineering_workflow_error(data):
        issues.append({"code": "ENGINEERING_WORKFLOW", "message": error})
    for side in SIDES:
        try:
            axis, anchors, intervals = align_geometry(data, side, scope)
        except (DesignInputError, KeyError, TypeError) as error:
            issues.append({"side": side, "code": getattr(error, "code", "DESIGN_GEOMETRY"), "message": str(error)})
            continue
        ranges = [{
            "id": f"{side}:segment:{number}", "kind": "chainage", "start_m": segment.distance,
            "end_m": segment.distance + segment.end - segment.start, "label": f"分段 {number}",
        } for number, segment in zip(axis.numbers, axis.segments)]
        design_ranges = {"curve": [], "environment": []}
        for kind, field, value in (("curve", "curves", "radius_m"), ("environment", "environments", "environment")):
            try:
                rows = _ranges(axis, data[side].get(field, []), "曲线" if kind == "curve" else "环境区段", value)
                design_ranges[kind] = rows
                ranges.extend({
                    "id": f"{side}:{kind}:{index}", "kind": kind, "start_m": low, "end_m": high,
                    "label": f"R {label:g} m" if kind == "curve" else str(label or ""),
                } for index, (low, high, label) in enumerate(rows))
            except DesignInputError as error:
                issues.append({"side": side, "code": error.code, "message": str(error)})
        mapped = []
        for point in data["points"]:
            if point.get("side") != side or point.get("auxiliary_id") or point.get("active") is False:
                continue
            try:
                position = _measurement(point, "mileage_m", "chainage_segment", axis)
            except DesignInputError as error:
                issues.append({"side": side, "code": error.code, "message": str(error), "point_id": point["id"]})
                continue
            interval = interval_at(intervals, position)
            identifier = point.get("interval_id")
            if interval and point.get("interval_source") != "unassigned_manual" and (
                not identifier or point.get("interval_source") == "design_geometry"
            ):
                identifier = interval["id"]
            identifier = identifier or ""
            mapped.append({"id": point["id"], "position_m": position, "interval_id": identifier})
            interval_ids[point["id"]] = identifier
            if interval and interval["id"] == identifier:
                interval_names[identifier] = interval["name"]
        alignments[side] = {
            "start_m": data[side]["start_m"], "end_m": data[side]["end_m"], "length_m": axis.end,
            "direction": data[side]["direction"], "anchors": anchors, "intervals": intervals, "points": mapped,
            "ranges": ranges,
            "auxiliary_links": [
                {"station_id": anchor["id"], "name": anchor["name"], "position_m": anchor["position_m"],
                 "lines": links_by_station[anchor["id"]]}
                for anchor in anchors if anchor["id"] in links_by_station
            ],
        }
        source = {point["id"]: point for point in data["points"] if point.get("side") == side}
        spacing.update(_spacing_evidence(
            mapped, source, data["rules"], data[side]["direction"] == "down",
            (design_ranges["curve"], design_ranges["environment"]),
        ))
        ordered = [row for row in data.get("stations", []) if type(row.get("sequence")) is int]
        if len(ordered) > 1:
            ordered.sort(key=lambda row: row["sequence"])
            try:
                positions = [axis.coordinate(station_center(row, side), row.get(f"{side}_segment"), "站台中心")
                             for row in ordered]
                if positions != sorted(positions) and positions != sorted(positions, reverse=True):
                    issues.append({"side": side, "code": "STATION_SEQUENCE_ORDER", "message": "车站顺序与连续工程里程不一致"})
            except DesignInputError:
                pass

    points = [point for point in data["points"] if point.get("active") is not False]
    lines = {row["id"]: row for row in data.get("auxiliary", []) if row.get("id")}
    regions = {row["id"]: row for row in data.get("regions", []) if row.get("id")}
    stations = {row["id"]: row.get("name", "") for row in data.get("stations", []) if row.get("id")}
    main = [point for point in points if not point.get("auxiliary_id") and point.get("side") in SIDES]
    extra = [
        point for point in points if point.get("auxiliary_id") or point.get("side") not in SIDES
    ]
    by_line = defaultdict(list)
    for point in extra:
        by_line[point.get("auxiliary_id")].append(point)
    auxiliary = _groups(extra, lambda point: point.get("auxiliary_id"), {uid: line.get("name", "") for uid, line in lines.items()})
    for uid, line in lines.items():
        if uid not in by_line:
            auxiliary.append({"id": uid, "name": line.get("name", ""), "count": 0, "point_ids": []})
    aux_alignments = {
        uid: projection for uid, line in lines.items() if (projection := _aux_projection(line, by_line[uid]))
    }
    for uid, line in lines.items():
        if line.get("region_id") not in regions or uid not in aux_alignments:
            issues.append({
                "code": "AUX_REGION_OR_POSITION", "message": f'{line.get("name", "")}的工程区域或线路定位待完善',
                "auxiliary_id": uid,
            })
        if uid in aux_alignments:
            rules = line.get("rules")
            spacing.update(_spacing_evidence(
                aux_alignments[uid]["points"], {point["id"]: point for point in by_line[uid]},
                rules if isinstance(rules, dict) else data["rules"],
            ))
    for group in auxiliary:
        group.update(_line_spacing(lines.get(group["id"], {}), by_line[group["id"] or None], data["rules"], spacing))
    main_lines = _groups(main, lambda point: point.get("side"), {"left": "左线", "right": "右线"})
    for group in main_lines:
        group.update(_line_spacing(
            {"length_m": alignments.get(group["id"], {}).get("length_m")},
            [point for point in main if point.get("side") == group["id"]], data["rules"], spacing,
        ))
    for point in main:
        name = (point_interval_labels or {}).get(point["id"])
        if point.get("interval_id") and name and name != "待确定":
            interval_names.setdefault(point["interval_id"], name.split(" · ")[-1])
    statistic = dict.fromkeys(("left", "right", "auxiliary", "total"), 0)
    for point in points:
        count = point.get("quantity") or 1
        statistic["total"] += count
        category = point.get("side")
        statistic[category if not point.get("auxiliary_id") and category in SIDES else "auxiliary"] += count
    pending_ids = {issue["point_id"] for issue in issues if issue.get("point_id")}
    statistic.update(
        station_count=sum(bool(row.get("station_uid")) for row in data.get("stations", [])),
        region_count=len(regions), auxiliary_count=len(lines),
        pending=sum(bool(point.get("uncertain") or point["id"] in pending_ids
                         or (point.get("auxiliary_id") and not lines.get(point["auxiliary_id"], {}).get("region_id")))
                    for point in points) + sum(not issue.get("point_id") for issue in issues),
        by_owner=_groups(points, lambda point: point.get("owner_station_id"), stations),
        by_direction=_groups(main, lambda point: point.get("direction"), {"up": "上行", "down": "下行"}),
        by_interval=_groups(main, lambda point: point.get("interval_id") or interval_ids.get(point["id"]), interval_names),
        by_region=_groups(extra, lambda point: lines.get(point.get("auxiliary_id"), {}).get("region_id"),
                          {uid: row.get("name", "") for uid, row in regions.items()}),
        by_auxiliary=auxiliary, by_line=main_lines,
    )
    return {
        "issues": issues, "alignments": alignments, "aux_alignments": aux_alignments, "statistics": statistic,
        "engineering_summary": engineering_quantity_summary(data, alignments), "point_spacing": spacing,
    }
