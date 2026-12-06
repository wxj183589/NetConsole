"""Version-owned engineering workflow rules and impact checks."""

from netconsole.core.ap_design_geometry import _numeric

FACILITY_TYPES = {"depot", "parking_yard"}
COUNT_FIELDS = ("indoor_count", "yard_count", "other_count")
ACCESS_TYPES = {"depot_entry", "depot_exit", "depot_access", "yard_entry", "yard_exit", "yard_access"}
STABLING_TYPES = {"stabling", "turnback"}
FACILITY_INTERIOR_TYPES = {"operations", "inspection", "maintenance", "scheduled", "wheel_lathe", "wash", "parking_area", "throat"}


def engineering_workflow_error(data: dict) -> str:
    project = data.get("project_engineering", {})
    origin = project.get("cad_origin")
    if origin is not None:
        if not isinstance(origin, dict) or any(
            value is not None and _numeric(value) is None for value in (origin.get("x"), origin.get("y"))
        ):
            return "CAD 坐标须为有效数字"
        if any(not isinstance(origin.get(key, ""), str) for key in ("unit", "crs")):
            return "CAD 坐标单位及坐标系须为文本"
    drawings = project.get("drawings", [])
    if not isinstance(drawings, list) or any(not isinstance(row, dict) or not isinstance(row.get("id"), str)
                                            or not row["id"] for row in drawings):
        return "CAD 图纸资料须具有稳定标识"
    if len({row["id"] for row in drawings}) != len(drawings):
        return "CAD 图纸资料标识重复"
    regions = {row.get("id"): row for row in data.get("regions", [])}
    station_ids = {row.get("id") for row in data.get("stations", [])}
    if any(row.get("station_id") and row["station_id"] not in station_ids for row in data.get("auxiliary", [])):
        return "辅助线路仍关联已移除的设计车站"
    occupied_lines = {
        point.get("auxiliary_id") for point in data.get("points", []) if point.get("active") is not False
    }
    detailed_regions = {
        line.get("region_id") for line in data.get("auxiliary", []) if line.get("id") in occupied_lines
        and line.get("type") in FACILITY_INTERIOR_TYPES
    }
    seen = set()
    ids = set()
    for row in data.get("facility_counts", []):
        identifier, region = row.get("id"), row.get("region_id")
        if not isinstance(identifier, str) or not identifier or identifier in ids:
            return "人工数量记录标识缺失或重复"
        if not isinstance(region, str) or region in seen or regions.get(region, {}).get("type") not in FACILITY_TYPES:
            return "每个车辆段或停车场仅可维护一条人工数量记录"
        if any(type(row.get(field, 0)) is not int or not 0 <= row.get(field, 0) <= 1_000_000 for field in COUNT_FIELDS):
            return "人工统计数量须为非负整数"
        if region in detailed_regions and any(row.get(field, 0) for field in COUNT_FIELDS):
            return "该区域已有库内或场站 AP 点位，请核对后选择一种数量来源"
        ids.add(identifier)
        seen.add(region)
    sequence = [row["sequence"] for row in data.get("stations", []) if row.get("sequence") is not None]
    if any(type(value) is not int or value < 1 for value in sequence) or len(set(sequence)) != len(sequence):
        return "已填写的车站顺序须为互不重复的正整数"
    return ""


def engineering_impact(before: dict, after: dict) -> dict:
    watched = ("project_engineering", "stations", "left", "right", "chainages", "chainage_segments", "auxiliary", "rules", "regions")
    changed = [key for key in watched if before.get(key) != after.get(key)]
    global_change = any(key in changed for key in ("project_engineering", "stations", "rules"))
    sides = {side for side in ("left", "right") if side in changed}
    for key in ("chainages", "chainage_segments"):
        if key in changed:
            for side in ("left", "right"):
                if [row for row in before.get(key, []) if row.get("side") == side] != [
                    row for row in after.get(key, []) if row.get("side") == side
                ]:
                    sides.add(side)
    old_lines = {row["id"]: row for row in before.get("auxiliary", []) if row.get("id")}
    new_lines = {row["id"]: row for row in after.get("auxiliary", []) if row.get("id")}
    affected_lines = {uid for uid in old_lines.keys() | new_lines.keys() if old_lines.get(uid) != new_lines.get(uid)}
    return {
        "changed_sections": changed,
        "affected_point_ids": [
            point["id"] for point in after.get("points", []) if point.get("active") is not False and (
                global_change or point.get("side") in sides and not point.get("auxiliary_id")
                or point.get("auxiliary_id") in affected_lines or "regions" in changed and point.get("auxiliary_id")
            )
        ],
    }
