"""Deterministic engineering suggestions for the two independent alignments."""

from bisect import bisect_right
from dataclasses import dataclass
from math import ceil, floor, isfinite
from uuid import NAMESPACE_URL, uuid5


class DesignInputError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise DesignInputError("MISSING_ENGINEERING_VALUE", f"{field}必须填写有效数值")
    return float(value)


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

    def coordinate(self, mileage: object, segment: int | None, field: str) -> float:
        value = _number(mileage, field)
        matches = [
            item.distance + value - item.start for index, item in enumerate(self.segments, 1)
            if item.start <= value <= item.end and (segment is None or segment == index)
        ]
        if len(set(matches)) != 1:
            raise DesignInputError("CHAINAGE_AMBIGUOUS", f"{field}超出线路范围或需指定长短链段号：{value:g}")
        return matches[0]

    def mileage(self, distance: float) -> tuple[float, int]:
        index = bisect_right(self.starts, distance) - 1
        segment = self.segments[index]
        return round(segment.start + distance - segment.distance, 3), index + 1


@dataclass(frozen=True)
class Spacing:
    minimum: float
    target: float
    maximum: float

    @classmethod
    def read(cls, row: dict):
        limits = cls(*(_number(row.get(f"{field}_spacing_m"), f"{label}间距") for field, label in (
            ("min", "最小"), ("target", "目标"), ("max", "容忍")
        )))
        if not 0 < limits.minimum <= limits.target <= limits.maximum:
            raise DesignInputError("SPACING_RULE", "间距应满足 0 < 最小间距 ≤ 目标间距 ≤ 容忍间距")
        return limits

    def gaps(self, length: float) -> int:
        minimum_count = max(1, ceil(length / self.maximum - 1e-9))
        maximum_count = floor(length / self.minimum + 1e-9)
        if minimum_count > maximum_count:
            raise DesignInputError("SPACING_CONFLICT", f"{length:.3f} m 的固定区段无法同时满足最小及容忍间距")
        return min(max(round(length / self.target), minimum_count), maximum_count)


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


def _spacing_at(rules: dict, base: Spacing, radius: float | None, environment: str | None) -> Spacing:
    candidates = []
    for row in rules.get("variants", []):
        maximum_radius = row.get("radius_max_m")
        specified_environment = row.get("environment")
        if specified_environment and specified_environment != environment:
            continue
        if maximum_radius is not None and (radius is None or radius > _number(maximum_radius, "规则半径上限")):
            continue
        if radius is not None and maximum_radius is None:
            continue
        candidates.append((not bool(specified_environment), maximum_radius if maximum_radius is not None else float("inf"), row))
    if candidates:
        candidates.sort(key=lambda item: item[:2])
        if len(candidates) > 1 and candidates[0][:2] == candidates[1][:2]:
            raise DesignInputError("RULE_CONFLICT", "同一环境和半径存在多个间距规则")
        return Spacing.read(candidates[0][2])
    if radius is not None or environment in {"sound_barrier", "隔音屏"}:
        raise DesignInputError("RULE_MISSING", "曲线或隔音屏区段缺少明确的项目布点规则")
    return base


def _formal_interval(from_station: dict, to_station: dict) -> str:
    return str(uuid5(NAMESPACE_URL, f"netconsole/ap-design/interval/{from_station['id']}/{to_station['id']}"))


def _alignment(
    data: dict, side: str, preserved: list[dict], previous: list[dict], scope: str,
) -> tuple[list[dict], list[dict]]:
    line = data[side]
    rules = data["rules"]
    axis = ChainageAxis(
        _number(line.get("start_m"), "线路起点"),
        _number(line.get("end_m"), "线路终点"),
        [row for row in data.get("chainages", []) if row.get("side") == side],
    )
    if any(row.get("requires_review") for row in data.get("chainages", []) if row.get("side") == side):
        raise DesignInputError("CHAINAGE_REVIEW", "请在计算前复核并更新存在差异的长短链资料")
    direction = line.get("direction")
    prefix = str(line.get("prefix") or "").strip()
    if direction not in {"up", "down"} or not prefix:
        raise DesignInputError("ALIGNMENT_IDENTITY", "须配置运营方向和设计编号前缀")
    base = Spacing.read(rules)
    curves = _ranges(axis, line.get("curves", []), "曲线", "radius_m")
    environments = _ranges(axis, line.get("environments", []), "环境区段", "environment")
    stations = []
    for station in data.get("stations", []):
        center = axis.coordinate(station.get(f"{side}_m"), station.get(f"{side}_segment"), str(station.get("name")))
        length = _number(station.get("platform_length_m"), "站台长度")
        clearance = _number(station.get(f"{side}_clearance_m", rules.get("end_clearance_m")), "端部安全距离")
        span = length / 2 + clearance
        low = center - span + _number(station.get(f"{side}_low_offset_m") or 0, "小里程端修正")
        high = center + span + _number(station.get(f"{side}_high_offset_m") or 0, "大里程端修正")
        if length <= 0 or clearance < 0 or not 0 <= low < center < high <= axis.end:
            raise DesignInputError("PLATFORM_ANCHOR", f"{station.get('name')}的站台锚点超出范围或发生倒置")
        stations.append((center, low, high, station))
    stations.sort(key=lambda item: item[0])
    if not stations or any(left[2] >= right[1] for left, right in zip(stations, stations[1:])):
        raise DesignInputError("STATION_ANCHOR_CONFLICT", "车站站台端部锚点重叠或未配置车站")
    if len({str(station.get("code") or "").strip() for _, _, _, station in stations}) != len(stations):
        raise DesignInputError("STATION_CODE_CONFLICT", "车站工程编号必须唯一")

    custom_boundaries = {}
    for row in line.get("ownership_boundaries", []):
        key = row.get("from_station_id"), row.get("to_station_id")
        if key in custom_boundaries:
            raise DesignInputError("OWNER_BOUNDARY", "同一相邻站之间只能配置一个归属分界")
        custom_boundaries[key] = axis.coordinate(row.get("mileage_m"), row.get("segment"), "工程归属分界")
    owner_boundaries = []
    for left, right in zip(stations, stations[1:]):
        boundary = custom_boundaries.pop((left[3]["id"], right[3]["id"]), (left[0] + right[0]) / 2)
        if not left[2] <= boundary <= right[1]:
            raise DesignInputError("OWNER_BOUNDARY", "工程归属分界必须位于相邻站台外侧锚点之间")
        owner_boundaries.append(boundary)
    if custom_boundaries:
        raise DesignInputError("OWNER_BOUNDARY", "归属分界引用了不相邻或不存在的车站")

    fixed = {}
    for point in preserved:
        if point.get("side") != side or point.get("active") is False or point.get("auxiliary_id"):
            continue
        coordinate = axis.coordinate(point.get("mileage_m"), point.get("chainage_segment"), str(point.get("code")))
        if coordinate in fixed:
            raise DesignInputError("FIXED_POINT_CONFLICT", "同一线路位置存在多个有效锁定、人工或导入点位")
        fixed[coordinate] = point

    breaks = sorted({
        0.0, axis.end, *fixed,
        *(position for _, low, high, _ in stations for position in (low, high)),
        *(position for low, high, _ in curves + environments for position in (low, high)),
    })
    locations = {0.0, axis.end}
    for left, right in zip(breaks, breaks[1:]):
        middle = (left + right) / 2
        radius = next((value for start, end, value in curves if start <= middle < end), None)
        environment = next((value for start, end, value in environments if start <= middle < end), None)
        rule = _spacing_at(rules, base, radius, environment)
        count = rule.gaps(right - left)
        if len(locations) + count > 10000:
            raise DesignInputError("TOO_MANY_DESIGN_POINTS", "单线生成点位超过 10000，建议按工程范围分期设计")
        locations.update(round(left + (right - left) * index / count, 3) for index in range(1, count))
        locations.add(right)

    existing_by_id = {point["id"]: point for point in previous if point.get("id")}
    used_codes = {str(point.get("code") or "").casefold() for point in preserved}
    counters = {}
    centers = [item[0] for item in stations]
    generated = []
    for coordinate in sorted(locations - fixed.keys()):
        owner = stations[bisect_right(owner_boundaries, coordinate)][3]
        station_code = str(owner.get("code") or "").strip()
        if not station_code:
            raise DesignInputError("STATION_CODE_MISSING", "生成 AP 编号前必须填写车站工程编号")
        index = bisect_right(centers, coordinate)
        pair = (stations[index - 1][3], stations[index][3]) if 0 < index < len(stations) else None
        position = round(coordinate, 3)
        mileage, segment = axis.mileage(coordinate)
        identifier = str(uuid5(NAMESPACE_URL, f"netconsole/ap-design/{scope}/{side}/{position:.3f}"))
        sequence = counters.get(station_code, 0)
        while True:
            sequence += 1
            code = f"{prefix}{station_code}-{sequence:02d}"
            if code.casefold() not in used_codes:
                break
        counters[station_code] = sequence
        used_codes.add(code.casefold())
        existing = existing_by_id.get(identifier, {})
        generated.append({
            "id": identifier, "code": code, "side": side, "direction": direction,
            "mileage_m": mileage, "continuous_m": position, "chainage_segment": segment,
            "station_id": owner["id"], "owner_station_id": owner["id"],
            "interval_id": _formal_interval(*pair) if pair else "",
            "from_station_id": pair[0]["id"] if pair else "",
            "to_station_id": pair[1]["id"] if pair else "",
            "source": "generated", "locked": False, "active": True, "remark": existing.get("remark", ""),
            "environment": next((value for start, end, value in environments if start <= coordinate < end), None),
        })
    fixed_rows = [{**point, "continuous_m": round(position, 3)} for position, point in fixed.items()]
    return generated, fixed_rows


def calculate_design(data: dict, *, scope: str = "") -> dict:
    if hasattr(data, "model_dump"):
        data = data.model_dump(mode="json", exclude_none=True)
    previous = data.get("points", [])
    preserved = [
        point for point in previous
        if point.get("locked") or point.get("source") != "generated" or point.get("active") is False
        or point.get("auxiliary_id")
    ]
    generated = []
    fixed = {}
    issues = []
    for side in ("left", "right"):
        try:
            points, updated = _alignment(data, side, preserved + generated, previous, scope)
        except (DesignInputError, TypeError, KeyError) as error:
            issues.append({
                "code": getattr(error, "code", "DESIGN_INPUT"), "message": str(error), "side": side,
            })
            continue
        generated.extend(points)
        fixed.update({point["id"]: point for point in updated})
    if issues:
        return {"points": previous, "issues": issues}
    points = [fixed.get(point["id"], point) for point in preserved] + generated
    points.sort(key=lambda point: (
        point.get("side") or "",
        point.get("continuous_m") if point.get("continuous_m") is not None else float("inf"),
        point.get("code") or "",
    ))
    return {"points": points, "issues": []}
