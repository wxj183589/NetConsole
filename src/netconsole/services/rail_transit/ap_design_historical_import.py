"""Reconcile a published historical engineering workbook before a controlled import."""

import re
from bisect import bisect_right
from collections import Counter
from uuid import NAMESPACE_URL, uuid5

from netconsole.models.api.rail_ap_design import DesignData
from netconsole.services.rail_transit.ap_design_workbook import read_design_workbook
from netconsole.services.rail_transit.station_import_match import resolve_station_import_match

_CATEGORIES = ("left", "right", "stabling", "depot_entry")
_AUXILIARY = {"存车线&折返线": "stabling", "车辆段&停车场出入线": "depot_entry"}


def _quantity(value) -> int:
    if value in (None, ""):
        return 0
    if type(value) not in (float, int) or int(value) != value or value < 0:
        raise ValueError(f"工作簿数量无效：{value}")
    return int(value)


def _reconcile_counts(data: dict, summary: list, ownership: list) -> Counter:
    stations = {f"{item['code']}.{item['name']}": item["id"] for item in data["stations"]}
    expected = {}
    for row in ownership:
        if row[0] in stations:
            row_counts = [_quantity(value) for value in row[2:6]]
            if sum(row_counts) != _quantity(row[1]):
                raise ValueError(f"归属汇总不一致：{row[0]}")
            expected[stations[row[0]]] = row_counts
    if set(expected) != set(stations.values()):
        raise ValueError("缺少完整的车站归属汇总")
    total_row = next(row for row in summary if row[1] == "已设计AP数量")
    totals = [_quantity(value) for value in total_row[2:6]]
    if sum(totals) != _quantity(total_row[8]):
        raise ValueError("工程总量与明细分类不一致")
    result = Counter()
    aux = {line["id"]: _AUXILIARY[line["source_sheet"]] for line in data["auxiliary"]}
    for item in data["auxiliary"]:
        item["type"] = aux[item["id"]]
    for category, total in zip(_CATEGORIES, totals, strict=True):
        points = [point for point in data["points"] if aux.get(point.get("auxiliary_id"), point["side"]) == category]
        result[category] = sum(_quantity(point.get("quantity", 1)) for point in points)
        if result[category] != total:
            raise ValueError(f"{category} 明细数量与原表不一致")
        observed = Counter()
        missing = []
        for point in points:
            if point.get("owner_station_id"):
                observed[point["owner_station_id"]] += _quantity(point.get("quantity", 1))
            else:
                missing.append(point)
        for station, counts in expected.items():
            observed[station] -= counts[_CATEGORIES.index(category)]
        delta = {station: count for station, count in observed.items() if count}
        if len(missing) == len(delta) == 1 and next(iter(delta.values())) == -_quantity(missing[0].get("quantity", 1)):
            missing[0]["owner_station_id"] = next(iter(delta))
            missing[0]["owner_source"] = "workbook_unique_station_quantity_reconciliation"
        elif missing or delta:
            raise ValueError(f"{category} 工程归属不能通过原表唯一核对")
    return result


def _station_mapping(data: dict, nodes: list, aliases: dict[str, str], evidence: list[str]) -> None:
    formal = [node for node in nodes if node.kind == "station" and node.station and node.station.enabled]
    by_base_id = {node.station.id: node for node in formal}
    for station in data["stations"]:
        name = station["name"]
        match = resolve_station_import_match({"station_name": name}, [node.station for node in formal])
        method = match.method
        if match.status == "missing":
            official_alias = [node for node in formal if any(
                alias.name == name and alias.name_type in {"engineering", "former", "historical", "official"}
                for alias in node.aliases
            )]
            approved = aliases.get(name)
            if len(official_alias) == 1 and not approved:
                match = resolve_station_import_match({"station_id": official_alias[0].station.id}, [node.station for node in formal])
                method = "official_alias"
            elif approved and not official_alias:
                match = resolve_station_import_match({"station_name": approved}, [node.station for node in formal])
                method = "confirmed_engineering_alias"
        station["mapping_status"] = match.status
        if match.status != "resolved":
            continue
        node = by_base_id[match.station_id]
        station.update(station_uid=node.uid, mapped_station_name=node.name, mapping_method=method)
        if method == "confirmed_engineering_alias":
            station["mapping_sources"] = evidence
    mapped = Counter(station["station_uid"] for station in data["stations"] if station.get("station_uid"))
    if any(count != 1 for count in mapped.values()):
        raise ValueError("多个工程车站映射到同一正式车站")


def _intervals(data: dict, seed: str) -> None:
    for side in ("left", "right"):
        field = f"{side}_m"
        stations = sorted(data["stations"], key=lambda item: item[field])
        centers = [item[field] for item in stations]
        if len(centers) != len(set(centers)):
            raise ValueError(f"{side} 中心里程重叠")
        for point in data["points"]:
            mileage = point.get("mileage_m")
            if point.get("auxiliary_id") or point["side"] != side or mileage is None:
                continue
            index = bisect_right(centers, mileage)
            if index == 0 or index == len(stations) or mileage in centers:
                point["interval_source"] = "pending"
                continue
            lower, higher = stations[index - 1:index + 1]
            pair = f"{lower['id']}/{higher['id']}"
            point.update(
                from_station_id=lower["id"], to_station_id=higher["id"],
                interval_id=str(uuid5(NAMESPACE_URL, f"{seed}/workbook-interval/{pair}")),
                interval_source="workbook_station_chainage",
            )


def _uncertainty(data: dict, sheets: dict) -> None:
    summary_markers = {"存车线&折返线": "E3", "车辆段&停车场出入线": "F3"}
    for point in data["points"]:
        sheet = point["source_sheet"]
        cells = [cell for cell in sheets[sheet]["red_cells"] if int(re.search(r"\d+$", cell)[0]) == point["source_row"]]
        summary = summary_markers.get(sheet)
        reasons = []
        if cells:
            reasons.append(f"{sheet} {'、'.join(cells)} 红色源标记")
        if summary in sheets["数量合计"]["red_cells"]:
            reasons.append(f"数量合计 {summary} 红色数量，待现场确认")
        if reasons:
            point.update(uncertain=True, uncertainty_reasons=reasons, source_red_cells=cells)


def prepare_historical_design(
    content: bytes, *, identity: dict, nodes: list, aliases: dict[str, str], evidence: list[str],
) -> tuple[DesignData, dict]:
    name = identity["full_name"]
    seed = f"netconsole:{name}:{identity['source_version']}"
    parsed = read_design_workbook(content, identity_scope=seed)
    layout, data = parsed["layout"], parsed["data"]
    if layout["source_sha256"] != identity["sha256"]:
        raise ValueError("原始工作簿哈希与验收清单不一致")
    sheets = {sheet["name"]: sheet for sheet in layout["sheets"]}
    total = _reconcile_counts(data, sheets["数量合计"]["rows"], sheets["AP归属区间"]["rows"])
    _station_mapping(data, nodes, aliases, evidence)
    _intervals(data, seed)
    _uncertainty(data, sheets)
    notes = sheets["布点设计说明"]["rows"]
    ranges = []
    for row in notes:
        if len(row) > 3 and isinstance(row[1], str) and isinstance(row[3], (int, float)):
            bounds = re.fullmatch(r"(\d+)[-–～](\d+)", row[1])
            if bounds:
                low, high = map(int, bounds.groups())
                ranges.append({"source_label": row[0], "min_spacing_m": low, "best_max_m": high,
                               "target_spacing_m": (low + high) / 2, "max_spacing_m": row[3]})
    for side in ("left", "right"):
        prefixes = {re.match(r"[A-Za-z]+", point["code"])[0] for point in data["points"]
                    if point["side"] == side and not point.get("auxiliary_id")}
        if len(prefixes) == 1:
            data[side]["prefix"] = prefixes.pop()
    data["rules"].update(source_workbook_identity=identity, workbook_source=layout, source_spacing_rules=ranges)
    return DesignData.model_validate(data), {"counts": dict(total), "issues": parsed["issues"]}
