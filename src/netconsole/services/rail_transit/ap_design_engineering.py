"""Version-scoped engineering geometry and statistics for the design workspace."""

from collections import defaultdict
from statistics import mean

from netconsole.core.ap_design_geometry import (
    SIDES, ChainageAxis, DesignInputError, _numeric, _ranges, align_geometry, interval_at,
    requires_mainline_geometry, station_center,
)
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
        "start_m": start, "end_m": end, "length_m": end - start,
        "direction": line.get("direction") if line.get("direction") in {"up", "down"} else "not_applicable",
        "anchors": [{
            "id": bound, "name": line.get(f"{bound}_name") or "线路端点", "kind": "endpoint",
            "mileage_m": mileage, "position_m": mileage - start,
        } for bound, mileage in (("start", start), ("end", end))],
        "intervals": [], "ranges": [
            {"id": f'{line["id"]}:curve:{index}', "kind": "curve", "start_m": low - start, "end_m": high - start,
             "label": f"R {radius:g} m", "source_start_m": low, "source_end_m": high}
            for index, row in enumerate(line.get("curves") or [])
            if (low := _numeric(row.get("start_m"))) is not None
            and (high := _numeric(row.get("end_m"))) is not None
            and (radius := _numeric(row.get("radius_m"))) is not None
            and start <= low < high <= end and radius > 0
        ],
        "points": [
            {"id": point["id"], "position_m": point["mileage_m"] - start, "interval_id": ""}
            for point in points if _numeric(point.get("mileage_m")) is not None and start <= point["mileage_m"] <= end
        ],
    }


def _source_tracks(line, points):
    """Draw physically documented limits, or the observed AP span with distinct labels."""
    by_id = {point["id"]: point for point in points}
    for source in line.get("source_tracks") or []:
        identifiers = source.get("point_ids", [])
        if not identifiers or any(uid not in by_id for uid in identifiers):
            continue
        selected = [by_id[uid] for uid in identifiers]
        start, end = _numeric(source.get("start_m")), _numeric(source.get("end_m"))
        confirmed = start is not None and end is not None
        track = {**source, "positioning": "chainage", "parent_id": line["id"], "type": line.get("type"),
                 "region_id": line.get("region_id"), "bounds_source": "engineering" if confirmed else "observed_points"}
        if not confirmed:
            track.update(start_m=source.get("observed_start_m"), end_m=source.get("observed_end_m"),
                         start_name="首个源表 AP", end_name="末个源表 AP")
        projection = _aux_projection(track, selected)
        if projection and len(projection["points"]) == len(selected):
            yield track, projection


def _connected_auxiliary_tracks(lines, data, axes, issues, points_by_line):
    """Project only explicitly documented turnout positions onto the mainline axes."""
    result = []
    for line in lines:
        if line.get("active") is False or line.get("type") not in {"stabling", "turnback", "other"}:
            continue
        side = line.get("start_connection_side")
        start = _numeric(line.get("start_m"))
        end = _numeric(line.get("end_m"))
        turnout = _numeric(line.get("start_connection_m"))
        mode = line.get("connection_mode")
        if side not in axes or mode not in {"single", "double"} or start is None or end is None or turnout is None:
            continue
        if line.get("type") == "turnback" and mode != "double":
            continue
        if (line.get("positioning") != "chainage" or not line.get("chainage_prefix")
                or line.get("chainage_prefix") != data[side].get("chainage_prefix")):
            continue
        end_side = line.get("end_connection_side")
        end_turnout = _numeric(line.get("end_connection_m"))
        if mode == "double" and (end_side not in axes or end_turnout is None):
            continue
        if mode == "double" and line["chainage_prefix"] != data[end_side].get("chainage_prefix"):
            continue
        try:
            first = axes[side].coordinate(start, None, "辅助线路起点")
            last = axes[side].coordinate(end, None, "辅助线路终点")
            first_turnout = axes[side].coordinate(turnout, None, "起点接轨公里标")
            last_turnout = (axes[end_side].coordinate(end_turnout, None, "终点接轨公里标")
                            if mode == "double" else None)
        except DesignInputError as error:
            issues.append({"code": error.code, "auxiliary_id": line["id"], "message": str(error)})
            continue
        if last <= first:
            issues.append({"code": "AUX_TRACK_ORDER", "auxiliary_id": line["id"],
                           "message": f'{line.get("name", "辅助线路")}的工程起止里程顺序待核查'})
            continue
        mapped_points = []
        for point in points_by_line.get(line["id"], []):
            mileage = _numeric(point.get("mileage_m"))
            if mileage is None or not start <= mileage <= end:
                continue
            try:
                mapped_points.append({"id": point["id"], "position_m": axes[side].coordinate(
                    mileage, point.get("chainage_segment"), "辅助线路 AP")})
            except DesignInputError as error:
                issues.append({"code": error.code, "auxiliary_id": line["id"], "point_id": point["id"],
                               "message": str(error)})
        result.append({"id": line["id"], "name": line.get("name", ""), "type": line["type"],
                       "start_side": side, "end_side": end_side if last_turnout is not None else None,
                       "start_m": start, "end_m": end, "start_position_m": first, "end_position_m": last,
                       "start_connection_position_m": first_turnout,
                       "end_connection_position_m": last_turnout, "points": mapped_points})
    return result


def _observed_stabling_tracks(source_tracks, data, axes, points_by_line):
    """Place workbook AP spans on their mainline axis without inventing turnout endpoints."""
    result = []
    for track in source_tracks:
        side = track.get("side")
        if track.get("type") != "stabling" or side not in axes or not track.get("station_id"):
            continue
        prefix = track.get("chainage_prefix")
        main_prefix = data[side].get("chainage_prefix") or ("ZDK" if side == "left" else "YDK")
        if prefix and prefix != main_prefix:
            continue
        selected = {point["id"]: point for point in points_by_line[track["parent_id"]]
                    if point.get("side") == side and point.get("owner_station_id") == track["station_id"]}
        if not track.get("point_ids") or any(uid not in selected for uid in track["point_ids"]):
            continue
        axis = axes[side]
        try:
            mapped = [{"id": uid, "position_m": axis.coordinate(
                selected[uid]["mileage_m"], selected[uid].get("chainage_segment"), "存车线 AP")}
                for uid in track["point_ids"]]
        except DesignInputError:
            continue
        positions = [item["position_m"] for item in mapped]
        if len(positions) < 2 or max(positions) <= min(positions):
            continue
        result.append({
            "id": track["id"], "name": track["name"], "type": "stabling",
            "station_id": track["station_id"], "bounds_source": "observed_points",
            "start_side": side, "start_m": track["start_m"], "end_m": track["end_m"],
            "start_position_m": min(positions), "end_position_m": max(positions),
            "points": mapped,
        })
    return result


def _geometry_input(data, side):
    """Keep valid axis data while retaining diagnostics for omitted anchors."""
    stations = []
    missing = []
    non_mainline = []
    for station in data.get("stations", []):
        if station_center(station, side) is None:
            (missing if requires_mainline_geometry(station) else non_mainline).append(station)
        else:
            stations.append(station)
    if not missing and not non_mainline:
        return data, missing, non_mainline
    # A missing station center is a reviewable omission; it must not erase the
    # valid mainline axis or move the station's AP points to a made-up position.
    return {**data, "stations": stations}, missing, non_mainline


def _preview_geometry(data, side, scope):
    line = data[side]
    geometry_data, missing_stations, non_mainline_stations = _geometry_input(data, side)
    source = data["rules"].get("source_workbook_identity") or {}
    corrections = [row for row in data.get("chainages", []) if row.get("side") == side]
    unresolved = [row for row in corrections if row.get("requires_review")]
    axis = None
    omissions = []
    if (
        unresolved and source.get("sha256")
        and not any(row.get("side") == side for row in data.get("chainage_segments", []))
        and all(row.get("source_sheet") and row.get("source_row") for row in unresolved)
    ):
        omissions = unresolved
        axis = ChainageAxis.for_alignment({**data, "chainages": [
            row for row in data.get("chainages", []) if row not in omissions
        ]}, side)
    axis, anchors, intervals = align_geometry(geometry_data, side, scope, axis=axis)
    bindings = line.get("source_projection_chainage_segments") or {}
    numbered = {
        row.get("source_row"): (index, row)
        for index, row in enumerate((row for row in corrections if row not in omissions), 1)
        if row.get("source_row")
    }
    return axis, anchors, intervals, omissions, bindings, numbered, missing_stations, non_mainline_stations


def _project_chainage(point, axis, bindings, equations):
    segment = point.get("chainage_segment")
    binding = bindings.get(point["id"], {}) if segment is None else {}
    evidence = equations.get(binding.get("before_equation_row"))
    if evidence:
        number, correction = evidence
        mileage = _numeric(point.get("mileage_m"))
        before, after = correction.get("before_m"), correction.get("after_m")
        if (
            mileage is not None and mileage == binding.get("mileage_m")
            and point.get("source_sheet") == correction.get("source_sheet") == binding.get("source_sheet")
            and point.get("source_row") == binding.get("source_row")
            and after <= mileage <= before
        ):
            segment = number
    return axis.coordinate(point.get("mileage_m"), segment, "工程公里标")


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


def _ownership_segments(data, side, axis, anchors, intervals):
    """Use explicit ownership boundaries; leave undocumented interstation ownership pending."""
    stations = {row["id"]: row for row in data.get("stations", [])}
    boundaries = {}
    for row in data[side].get("ownership_boundaries", []):
        pair = (row.get("from_station_id"), row.get("to_station_id"))
        try:
            boundaries[pair] = axis.coordinate(row.get("mileage_m"), row.get("segment"), "工程归属分界")
        except DesignInputError:
            continue
    result = []
    for interval in intervals:
        low, high = interval["start_m"], interval["end_m"]
        left, right = interval["lower_id"], interval["higher_id"]
        if left in stations and right in stations:
            boundary = boundaries.get((left, right))
            if boundary is not None and low < boundary < high:
                result.extend((
                    {"start_m": low, "end_m": boundary, "owner_station_id": left, "source": "explicit"},
                    {"start_m": boundary, "end_m": high, "owner_station_id": right, "source": "explicit"},
                ))
            else:
                result.append({"start_m": low, "end_m": high, "owner_station_id": "", "source": "pending"})
        else:
            owner = left if left in stations else right if right in stations else ""
            result.append({"start_m": low, "end_m": high, "owner_station_id": owner,
                           "source": "terminal_adjacent" if owner else "pending"})
    tones = {anchor["id"]: "orange" if index % 2 else "green"
             for index, anchor in enumerate(row for row in anchors if row["kind"] == "station")}
    return [{**row, "tone": tones.get(row["owner_station_id"], "pending")} for row in result]


def _split_curve_ranges(ranges, intervals):
    """Split visual curve spans at interval edges, retaining their original source identity."""
    result = []
    for row in ranges:
        if row["kind"] != "curve":
            result.append(row)
            continue
        cuts = sorted({row["start_m"], row["end_m"], *(
            edge for interval in intervals for edge in (interval["start_m"], interval["end_m"])
            if row["start_m"] < edge < row["end_m"]
        )})
        result.extend({**row, "id": f'{row["id"]}:{index}', "source_id": row["id"],
                       "start_m": start, "end_m": end}
                      for index, (start, end) in enumerate(zip(cuts, cuts[1:])))
    return result


def _observed_owner_ranges(mapped, source, anchors):
    """Shade only observed AP spans; never treat them as station boundaries."""
    tones = {anchor["id"]: "orange" if index % 2 else "green"
             for index, anchor in enumerate(row for row in anchors if row["kind"] == "station")}
    ordered = sorted((row["position_m"], source[row["id"]].get("owner_station_id") or "")
                     for row in mapped if row["id"] in source)
    runs = []
    for position, owner in ordered:
        if not owner:
            continue
        if runs and runs[-1][0] == owner:
            runs[-1][2] = position
        else:
            runs.append([owner, position, position])
    return [{"start_m": start, "end_m": end, "owner_station_id": owner,
             "source": "observed_points", "tone": tones.get(owner, "pending")}
            for owner, start, end in runs if end > start]


def engineering_preview(data, scope, point_interval_labels=None, *, actual_aps=()):
    issues, alignments = [], {}
    axes_by_side = {}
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
            axis, anchors, intervals, omissions, bindings, equations, missing_stations, non_mainline_stations = _preview_geometry(data, side, scope)
        except (DesignInputError, KeyError, TypeError) as error:
            issues.append({"side": side, "code": getattr(error, "code", "DESIGN_GEOMETRY"), "message": str(error)})
            continue
        axes_by_side[side] = axis
        for station in missing_stations:
            issues.append({
                "side": side, "code": "STATION_CHAINAGE_MISSING", "severity": "error",
                "station_id": station.get("id"),
                "message": f'{station.get("name", "")}缺少必要工程里程，已保留有效主线几何；该正线节点仍需补齐工程资料',
            })
        for station in non_mainline_stations:
            issues.append({
                "side": side, "code": "STATION_GEOMETRY_NOT_REQUIRED", "severity": "warning",
                "station_id": station.get("id"),
                "message": f'{station.get("name", "")}为非正线业务节点，不参与主线几何锚定',
            })
        for correction in omissions:
            issues.append({
                "side": side, "code": "SOURCE_CHAINAGE_REVIEW", "severity": "warning",
                "sheet": correction["source_sheet"], "row": correction["source_row"],
                "message": f'长短链原文与差值待核查，图中暂未应用此修正：{correction.get("remark", "")}',
            })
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
                    "source_start_m": source_row.get("start_m"), "source_end_m": source_row.get("end_m"),
                } for index, ((low, high, label), source_row) in enumerate(zip(rows, data[side].get(field, []))))
            except DesignInputError as error:
                issues.append({"side": side, "code": error.code, "message": str(error)})
        mapped = []
        for point in data["points"]:
            if point.get("side") != side or point.get("auxiliary_id") or point.get("active") is False:
                continue
            try:
                position = _project_chainage(point, axis, bindings, equations)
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
        source = {point["id"]: point for point in data["points"] if point.get("side") == side}
        ownership_segments = _ownership_segments(data, side, axis, anchors, intervals)
        alignments[side] = {
            "start_m": data[side]["start_m"], "end_m": data[side]["end_m"], "length_m": axis.end,
            "direction": data[side]["direction"], "anchors": anchors, "intervals": intervals, "points": mapped,
            "coordinate_basis": "source_with_unresolved_chainage" if omissions else "engineering_chainage",
            "ranges": _split_curve_ranges(ranges, intervals),
            "ownership_segments": [*ownership_segments, *_observed_owner_ranges(mapped, source, anchors)],
            "auxiliary_links": [
                {"station_id": anchor["id"], "name": anchor["name"], "position_m": anchor["position_m"],
                 "lines": links_by_station[anchor["id"]]}
                for anchor in anchors if anchor["id"] in links_by_station
            ],
        }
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
    source_tracks = []
    for uid, line in lines.items():
        if uid not in aux_alignments:
            for track, projection in _source_tracks(line, by_line[uid]):
                source_tracks.append(track)
                aux_alignments[track["id"]] = projection
        has_source_axis = any(track["parent_id"] == uid for track in source_tracks)
        if (line.get("region_id") not in regions and not has_source_axis) or (uid not in aux_alignments and not has_source_axis):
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
        by_interval=_groups(main, lambda point: interval_ids.get(point["id"]) or point.get("interval_id"), interval_names),
        by_region=_groups(extra, lambda point: lines.get(point.get("auxiliary_id"), {}).get("region_id"),
                          {uid: row.get("name", "") for uid, row in regions.items()}),
        by_auxiliary=auxiliary, by_line=main_lines,
    )
    connected_auxiliary_tracks = [
        *_connected_auxiliary_tracks(data.get("auxiliary", []), data, axes_by_side, issues, by_line),
        *_observed_stabling_tracks(source_tracks, data, axes_by_side, by_line),
    ]
    placed = {
        row["id"] for projection in (*alignments.values(), *aux_alignments.values())
        for row in projection["points"]
    }
    missing = sum(point["id"] not in placed for point in points)
    if not alignments and not aux_alignments:
        code = "AP_DESIGN_NO_ENGINEERING_AXIS"
    elif missing:
        code = "AP_DESIGN_PARTIAL_ENGINEERING_AXIS"
    elif issues:
        code = "AP_DESIGN_ENGINEERING_REVIEW"
    else:
        code = "OK"
    actual_positions = {}
    for ap in actual_aps:
        if not ap.ap_uuid or not ap.mileage or not ap.mileage.valid or not ap.assignment:
            continue
        if ap.assignment.area_type != "section" or ap.station_affiliation_status != "confirmed":
            continue
        sides = [
            side for side, alignment in alignments.items()
            if alignment["direction"] == ap.assignment.direction
            and alignment["coordinate_basis"] == "engineering_chainage"
            and (not ap.mileage.line_type
                 or ap.mileage.line_type.upper() == str(data[side].get("chainage_prefix") or "").upper())
        ]
        if len(sides) != 1:
            continue
        side = sides[0]
        try:
            position = axes_by_side[side].coordinate(ap.mileage.meters, None, "实际 AP 工程公里标")
        except DesignInputError:
            continue
        actual_positions[ap.ap_uuid] = {"side": side, "position_m": position}
    return {
        "success": bool(alignments or aux_alignments) and not missing,
        "code": code,
        "message": issues[0]["message"] if issues else (f"{missing} 个 AP 尚不能定位" if missing else ""),
        "issues": issues, "alignments": alignments, "aux_alignments": aux_alignments, "statistics": statistic,
        "source_auxiliary_tracks": source_tracks,
        "connected_auxiliary_tracks": connected_auxiliary_tracks,
        "engineering_summary": engineering_quantity_summary(data, alignments), "point_spacing": spacing,
        "actual_positions": actual_positions,
    }
