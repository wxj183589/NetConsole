"""Compute the engineering count schedule from one design version."""

from netconsole.core.ap_design_geometry import _numeric
from netconsole.core.ap_design_workflow import ACCESS_TYPES, STABLING_TYPES

_POINT_GROUPS = {
    "left": "正线左线", "right": "正线右线", "stabling": "存车线及折返线",
    "auxiliary": "其他辅助线", "access": "出入线", "unclassified": "待分类点位",
}
_MANUAL_GROUPS = {
    "depot_indoor": "车辆段库内", "depot_yard": "车辆段场站内", "depot_other": "车辆段其他区域",
    "parking_yard_indoor": "停车场库内", "parking_yard_yard": "停车场场站内", "parking_yard_other": "停车场其他区域",
}


def fiber_quantity_summary(data: dict) -> dict:
    rows = {}
    for row in data.get("project_engineering", {}).get("fiber_quantities", []):
        source = (row.get("source_sha256"), row.get("source_sheet"), row.get("source_row"))
        if all(source):
            rows.setdefault(source, row)

    totals = {}
    for field in ("two_spare_odf", "one_spare_odf"):
        values = [row.get(field) for row in rows.values()]
        totals[field] = sum(values) if values and all(type(value) is int and value >= 0 for value in values) else None
    return {"rows": list(rows.values()), **totals}


def engineering_quantity_summary(data: dict, alignments: dict) -> dict:
    totals = {
        key: {"id": key, "name": label, "count": 0, "source": source, "point_ids": []}
        for source, groups in (("points", _POINT_GROUPS), ("manual", _MANUAL_GROUPS))
        for key, label in groups.items()
    }
    scope_keys = (*_POINT_GROUPS, "left_low", "left_high", "left_pending", "right_low", "right_high", "right_pending")
    stations = {
        row["id"]: {"id": row["id"], "name": row.get("name", ""), "remark": row.get("remark", ""),
                    "count": 0, "point_ids": [], **dict.fromkeys(scope_keys, 0)}
        for row in sorted(data.get("stations", []), key=lambda row: _numeric(row.get("sequence")) or float("inf"))
        if row.get("id")
    }
    lines = {row["id"]: row for row in data.get("auxiliary", []) if row.get("id")}
    regions = {row["id"]: row for row in data.get("regions", []) if row.get("id")}
    access = {
        uid: {"id": uid, "name": line.get("name", ""), "type": line["type"], "count": 0, "point_ids": []}
        for uid, line in lines.items() if line.get("type") in ACCESS_TYPES
    }
    centers = {
        side: {row["id"]: row["position_m"] for row in axis["anchors"] if row["kind"] == "station"}
        for side, axis in alignments.items()
    }
    positions = {
        side: {row["id"]: row["position_m"] for row in axis["points"]}
        for side, axis in alignments.items()
    }
    seen = set()
    for point in data.get("points", []):
        uid = point.get("id")
        if not uid or uid in seen or point.get("active") is False:
            continue
        seen.add(uid)
        aux_id = point.get("auxiliary_id")
        side = point.get("side")
        kind = lines.get(aux_id, {}).get("type")
        if aux_id:
            key = "access" if aux_id in access else "stabling" if kind in STABLING_TYPES else (
                "auxiliary" if aux_id in lines else "unclassified"
            )
        else:
            key = side if side in ("left", "right") else "unclassified"
        count = point.get("quantity", 1)
        count = count if type(count) is int and count > 0 else 1
        totals[key]["count"] += count
        totals[key]["point_ids"].append(uid)
        if aux_id in access:
            access[aux_id]["count"] += count
            access[aux_id]["point_ids"].append(uid)
        owner_id = point.get("owner_station_id") or lines.get(aux_id, {}).get("station_id")
        owner = stations.get(owner_id)
        if owner is None:
            continue
        owner["count"] += count
        owner[key] += count
        owner["point_ids"].append(uid)
        if key in ("left", "right"):
            center = centers.get(key, {}).get(owner_id)
            position = positions.get(key, {}).get(uid)
            band = "pending" if center is None or position is None or position == center else (
                "low" if position < center else "high"
            )
            owner[f"{key}_{band}"] += count
    facilities = []
    seen_regions = set()
    for row in data.get("facility_counts", []):
        region_id = row.get("region_id")
        if region_id in seen_regions:
            continue
        region = regions.get(region_id, {})
        kind = region.get("type")
        if kind not in {"depot", "parking_yard"}:
            continue
        seen_regions.add(region_id)
        counts = {}
        for group in ("indoor", "yard", "other"):
            value = row.get(f"{group}_count")
            value = value if type(value) is int and value >= 0 else 0
            counts[f"{group}_count"] = value
            totals[f"{kind}_{group}"]["count"] += value
        facilities.append({
            "id": region_id, "name": region.get("name", ""), "type": kind, "source": "manual",
            "count": sum(counts.values()), "remark": row.get("remark", ""), **counts,
        })
    point_total = sum(totals[key]["count"] for key in _POINT_GROUPS)
    manual_total = sum(totals[key]["count"] for key in _MANUAL_GROUPS)
    return {
        "totals": list(totals.values()), "stations": list(stations.values()), "facilities": facilities,
        "access": list(access.values()), "total": point_total + manual_total, "point_total": point_total,
        "manual_total": manual_total, "fiber": fiber_quantity_summary(data),
    }
