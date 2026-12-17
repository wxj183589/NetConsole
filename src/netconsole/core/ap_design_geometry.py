"""Pure engineering coordinates and region relationships shared by design consumers."""

from bisect import bisect_right
from dataclasses import dataclass
from math import isclose, isfinite
from uuid import NAMESPACE_URL, uuid5


SIDES = ("left", "right")


def engineering_references(data):
    """Return fatal identity errors for references owned by this version."""
    identifiers = {}
    for collection in ("regions", "auxiliary", "chainage_segments"):
        ids = [row.get("id") for row in data.get(collection, [])]
        if any(not isinstance(uid, str) or not uid.strip() for uid in ids) or len(set(ids)) != len(ids):
            return f"{collection} 存在缺失或重复的稳定标识"
        identifiers[collection] = set(ids)
    if any(line.get("region_id") and line["region_id"] not in identifiers["regions"] for line in data.get("auxiliary", [])):
        return "辅助线路仍引用不存在的工程区域"
    if any(point.get("auxiliary_id") and point["auxiliary_id"] not in identifiers["auxiliary"] for point in data["points"]):
        return "AP 点位仍引用不存在的辅助线路"
    if any(row.get("side") not in SIDES for row in data.get("chainage_segments", [])):
        return "长短链分段须指定左线或右线"
    return ""


class DesignInputError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _numeric(value):
    try:
        return value if type(value) in (float, int) and isfinite(value) else None
    except OverflowError:
        return None


def _number(value: object, field: str) -> float:
    if _numeric(value) is None:
        raise DesignInputError("MISSING_ENGINEERING_VALUE", f"{field}必须填写有效数值")
    return float(value)


def station_center(station: dict, side: str):
    value = station.get(f"{side}_m")
    return station.get("shared_center_m") if value is None else value


def requires_mainline_geometry(station: dict) -> bool:
    """Require a center only for nodes that participate in mainline geometry."""
    node_type = str(station.get("node_type") or station.get("station_type") or "station").strip().casefold()
    if node_type in {"depot", "parking_lot", "parking_yard", "yard"}:
        return False
    if station.get("participates_in_direction") is False:
        return False
    if station.get("business_only") is True or station.get("mainline_geometry_required") is False:
        return False
    return True


def station_bounds(station: dict, side: str, center: float, length: float):
    """Return documented platform edges on the continuous axis, if supplied."""
    platform = _numeric(station.get("platform_length_m"))
    if platform is None or platform <= 0:
        return None
    clearance = _numeric(station.get(f"{side}_clearance_m")) or 0.0
    low_offset = _numeric(station.get(f"{side}_low_offset_m")) or 0.0
    high_offset = _numeric(station.get(f"{side}_high_offset_m")) or 0.0
    half = platform / 2 + clearance
    low, high = center - half + low_offset, center + half + high_offset
    if not 0 <= low < center < high <= length:
        raise DesignInputError("STATION_BOUNDARY", f'{station.get("name", "")}的站台边界无效')
    return low, high


@dataclass(frozen=True)
class ChainageSegment:
    start: float
    end: float
    distance: float


class ChainageAxis:
    def __init__(self, start: float, end: float, equations: list[dict]):
        self.segments: list[ChainageSegment] = []
        distance = 0.0
        for equation in [*equations, {"before_m": end, "after_m": end}]:
            before = _number(equation.get("before_m"), "断链前里程")
            after = _number(equation.get("after_m"), "断链后里程")
            if before <= start:
                raise DesignInputError("CHAINAGE_ORDER", "长短链按线路连续方向排列，每段长度必须大于零")
            self.segments.append(ChainageSegment(start, before, distance))
            distance += before - start
            start = after
        self.end = distance
        self.starts = [segment.distance for segment in self.segments]
        self.numbers = list(range(1, len(self.segments) + 1))

    @classmethod
    def for_alignment(cls, data: dict, side: str):
        line = data[side]
        start = _number(line.get("start_m"), "线路起点")
        end = _number(line.get("end_m"), "线路终点")
        corrections = [row for row in data.get("chainages", []) if row.get("side") == side]
        rows = [row for row in data.get("chainage_segments", []) if row.get("side") == side]
        if not rows:
            return cls(start, end, corrections)
        if any(type(row.get("number")) is not int or row["number"] < 1 for row in rows):
            raise DesignInputError("SEGMENT_NUMBER", "请使用正整数作为长短链分段编号")
        rows.sort(key=lambda row: row["number"])
        numbers = [row["number"] for row in rows]
        if len(set(numbers)) != len(rows):
            raise DesignInputError("SEGMENT_NUMBER", "同一线路的长短链分段编号必须唯一")
        if any(row.get(field) not in (None, number) for row, number in zip(rows, numbers)
               for field in ("start_segment", "end_segment")):
            raise DesignInputError("SEGMENT_REFERENCE", "起止分段号必须引用所在分段")
        limits = [
            (_number(row.get("start_m"), "分段起点"), _number(row.get("end_m"), "分段终点"))
            for row in rows
        ]
        if limits[0][0] != start or limits[-1][1] != end:
            raise DesignInputError("SEGMENT_COVERAGE", "分段首尾必须覆盖线路工程端点")
        equations = []
        for (_, before), (after, _) in zip(limits, limits[1:]):
            if before != after:
                matches = [row for row in corrections if (row.get("before_m"), row.get("after_m")) == (before, after)]
                if len(matches) != 1 or matches[0].get("requires_review"):
                    raise DesignInputError("SEGMENT_EQUATION", "里程跳变必须对应一条已核查的长短链修正关系")
            equations.append({"before_m": before, "after_m": after})
        used = {(row["before_m"], row["after_m"]) for row in equations if row["before_m"] != row["after_m"]}
        if any((row.get("before_m"), row.get("after_m")) not in used for row in corrections):
            raise DesignInputError("SEGMENT_EQUATION", "长短链修正关系未对应相邻分段边界")
        axis = cls(start, end, equations)
        axis.numbers = numbers
        return axis

    def coordinate(self, mileage: object, segment: int | None, field: str) -> float:
        value = _number(mileage, field)
        matches = [
            item.distance + value - item.start for index, item in zip(self.numbers, self.segments)
            if item.start <= value <= item.end and (segment is None or segment == index)
        ]
        if not matches or not isclose(min(matches), max(matches), rel_tol=0, abs_tol=1e-8):
            raise DesignInputError("CHAINAGE_AMBIGUOUS", f"{field}超出线路范围或需指定长短链段号：{value:g}")
        return matches[0]

    def mileage(self, distance: float) -> tuple[float, int]:
        index = bisect_right(self.starts, distance) - 1
        segment = self.segments[index]
        return round(segment.start + distance - segment.distance, 3), self.numbers[index]


def _ranges(axis: ChainageAxis, rows: list[dict], label: str, field: str) -> list[tuple[float, float, object]]:
    result = []
    for row in rows:
        start = axis.coordinate(row.get("start_m"), row.get("start_segment"), f"{label}起点")
        end = axis.coordinate(row.get("end_m"), row.get("end_segment"), f"{label}终点")
        if end <= start or any(start < high and end > low for low, high, _ in result):
            raise DesignInputError("RANGE_CONFLICT", f"{label}起止无效或区段重叠")
        value = row.get(field)
        if field == "radius_m" and _number(value, "曲线半径") <= 0:
            raise DesignInputError("RANGE_CONFLICT", "曲线半径必须大于零")
        result.append((start, end, value))
    return result


def align_geometry(data, side, scope, *, axis=None):
    line = data[side]
    direction = line.get("direction")
    if direction not in ("up", "down"):
        raise DesignInputError("ALIGNMENT_DIRECTION", "请配置明确的运营方向")
    if axis is None:
        if any(row.get("requires_review") for row in data.get("chainages", []) if row.get("side") == side):
            raise DesignInputError("CHAINAGE_REVIEW", "请核查长短链修正关系")
        axis = ChainageAxis.for_alignment(data, side)
    anchors = []
    bounds = {}
    for bound, position, field in (("low", 0.0, "start_m"), ("high", axis.end, "end_m")):
        anchors.append({
            "id": f"design-endpoint:{side}:{bound}", "kind": "endpoint",
            "name": line.get(f"{bound}_endpoint_name") or "线路端点",
            "mileage_m": line[field], "position_m": position,
        })
    for station in data.get("stations", []):
        mileage = station_center(station, side)
        if mileage is None:
            raise DesignInputError("STATION_CHAINAGE_MISSING", f'{station.get("name", "")}缺少工程里程')
        position = axis.coordinate(mileage, station.get(f"{side}_segment"), "站台中心")
        bounds[station["id"]] = station_bounds(station, side, position, axis.end)
        anchors.append({
            "id": station["id"], "name": station.get("name", ""), "kind": "station",
            "mileage_m": mileage, "position_m": position,
        })
    # Keep endpoints outside stations at the same coordinate so zero-length edges can be omitted.
    anchors.sort(key=lambda anchor: (anchor["position_m"], anchor["id"] == f"design-endpoint:{side}:high"))
    centers = [anchor["position_m"] for anchor in anchors if anchor["kind"] == "station"]
    if len(set(centers)) != len(centers) or len({anchor["id"] for anchor in anchors}) != len(anchors):
        raise DesignInputError("STATION_ANCHOR_CONFLICT", "车站中心位置或稳定标识重复")
    intervals = []
    for lower, higher in zip(anchors, anchors[1:]):
        if higher["position_m"] <= lower["position_m"] or not centers:
            continue
        left, right = lower["id"], higher["id"]
        terminal = lower["kind"] == "endpoint" or higher["kind"] == "endpoint"
        lower_bound = bounds.get(lower["id"])
        higher_bound = bounds.get(higher["id"])
        interval_start = lower_bound[1] if lower_bound else lower["position_m"]
        interval_end = higher_bound[0] if higher_bound else higher["position_m"]
        if interval_end <= interval_start:
            if lower_bound and higher_bound:
                raise DesignInputError("STATION_BOUNDARY", "相邻车站工程边界重叠或没有区间长度")
            continue
        seed = f"{scope}/{left}/{right}" if terminal else f"{left}/{right}"
        start, end = (lower, higher) if direction == "up" else (higher, lower)
        intervals.append({
            "id": str(uuid5(NAMESPACE_URL, f"netconsole/ap-design/interval/{seed}")),
            "name": f'{lower["name"]}—{higher["name"]}区间',
            "from_id": start["id"], "to_id": end["id"], "lower_id": left, "higher_id": right,
            "start_m": interval_start, "end_m": interval_end,
            "direction": direction, "terminal": terminal,
            "boundary_source": "station_boundary" if (lower["kind"] == "endpoint" or lower_bound)
                and (higher["kind"] == "endpoint" or higher_bound) else "station_center_reference",
        })
    return axis, anchors, intervals


def interval_at(intervals, position):
    index = bisect_right(intervals, position, key=lambda row: row["start_m"]) - 1
    if index >= 0 and position <= intervals[index]["end_m"]:
        return intervals[index]
    return None


def _measurement(row, value, segment, axis):
    return axis.coordinate(row.get(value), row.get(segment), "工程公里标")


def assign_intervals(data, scope):
    """Persist only derived relationships. Existing explicit or imported references take precedence."""
    for side in SIDES:
        try:
            axis, _, intervals = align_geometry(data, side, scope)
        except (DesignInputError, KeyError, TypeError):
            continue
        for point in data["points"]:
            if (
                point.get("side") != side or point.get("auxiliary_id")
                or point.get("direction") != data[side].get("direction")
                or point.get("interval_source") in {"manual", "unassigned_manual"}
                or point.get("interval_source") == "workbook_station_chainage"
                or (point.get("interval_id") and point.get("interval_source") != "design_geometry")
            ):
                continue
            try:
                position = _measurement(point, "mileage_m", "chainage_segment", axis)
            except DesignInputError:
                continue
            interval = interval_at(intervals, position)
            if interval and interval["boundary_source"] == "station_boundary":
                point.update(
                    interval_id=interval["id"], interval_source="design_geometry",
                    from_station_id="" if interval["lower_id"].startswith("design-endpoint:") else interval["lower_id"],
                    to_station_id="" if interval["higher_id"].startswith("design-endpoint:") else interval["higher_id"],
                )
    return data


def engineering_publication_issue(data):
    """Block invalid explicitly managed chainage geometry while permitting legacy unresolved data."""
    for side in SIDES:
        if not any(row.get("side") == side for row in data.get("chainage_segments", [])):
            continue
        axis = ChainageAxis.for_alignment(data, side)
        line = data[side]
        for field, column in (("curves", "radius_m"), ("environments", "environment")):
            _ranges(axis, line.get(field, []), "工程区段", column)
        for station in data.get("stations", []):
            if station_center(station, side) is None and not requires_mainline_geometry(station):
                continue
            axis.coordinate(station_center(station, side), station.get(f"{side}_segment"), "站台中心")
        for row in line.get("ownership_boundaries", []):
            axis.coordinate(row.get("mileage_m"), row.get("segment"), "归属分界")
        for point in data["points"]:
            if point.get("side") == side and not point.get("auxiliary_id") and point.get("active") is not False:
                _measurement(point, "mileage_m", "chainage_segment", axis)


def engineering_changes(before, after):
    return [key for key, default in {
        "left": {}, "right": {}, "stations": [], "chainages": [], "chainage_segments": [],
        "regions": [], "auxiliary": [], "rules": {}, "project_engineering": {}, "facility_counts": [],
    }.items() if before.get(key, default) != after.get(key, default)]


def geometry_interval_names(data, scope):
    names = {}
    for side in SIDES:
        try:
            _, _, intervals = align_geometry(data, side, scope)
        except (DesignInputError, KeyError, TypeError):
            continue
        names[side] = {interval["id"]: interval["name"] for interval in intervals}
    return names


def geometry_name(point, names):
    if point.get("interval_source") == "design_geometry":
        return names.get(point.get("side"), {}).get(point.get("interval_id"), "")
    return ""
