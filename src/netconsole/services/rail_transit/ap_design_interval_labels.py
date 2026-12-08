"""Resolve AP design interval labels from current organization metadata."""

import logging
from collections import Counter, defaultdict
from itertools import pairwise

from netconsole.models.api.rail_ap_design import DesignData, DesignRow, PublishedDesignPoint
from netconsole.models.api.rail_infrastructure import InfrastructureNodeDTO
from netconsole.models.api.rail_transit_base_data import SectionDTO

_LOG = logging.getLogger(__name__)
_DIRECTIONS = {"up": "上行", "down": "下行"}


def _adjacent_stations(nodes: dict[str, InfrastructureNodeDTO]) -> set[tuple[str, str]]:
    paths = defaultdict(list)
    for node in nodes.values():
        if node.station.participates_in_direction:
            paths[node.station.path_code].append(node)
    pairs = set()
    for stations in paths.values():
        for field in ("sort_order", "source_order"):
            order = {node.uid: getattr(node.station, field) for node in stations}
            if None not in order.values() and len(set(order.values())) == len(order):
                pairs.update((lower.uid, higher.uid) for lower, higher in pairwise(
                    sorted(stations, key=lambda node: order[node.uid])
                ))
                break
    return pairs


class DesignIntervalLabels:
    def design_geometry(self, point: DesignRow, owner: DesignRow, name: str) -> str:
        formal = self.stations.get(owner.get("station_uid"))
        owner_name = formal.name if formal else owner.get("name")
        return " · ".join(filter(None, (owner_name, _DIRECTIONS.get(point.get("direction")), name)))

    def __init__(self, nodes: list[InfrastructureNodeDTO]):
        self.stations = {
            node.uid: node for node in nodes
            if node.kind == "station" and node.station and node.station.enabled
        }
        self.adjacent = _adjacent_stations(self.stations)
        sections: dict[str, dict[str, SectionDTO]] = defaultdict(dict)
        for node in nodes:
            for section in node.sections:
                if (
                    section.enabled and section.interval_uid
                    and section.source_kind != "legacy_ap_derived"
                    and section.engineering_area_type == "mainline"
                    and section.section_kind in {"between_stations", "terminal_extension"}
                ):
                    sections[section.interval_uid][section.id] = section
        self.formal = {}
        self.formal_ids = set(sections)
        for uid, group in sections.items():
            directions = {section.direction_role: section for section in group.values()}
            up = directions.get("increasing")
            down = directions.get("decreasing")
            if len(group) != 2 or not up or not down:
                continue
            endpoints = (up.start_node_uid, up.end_node_uid)
            reverse = (down.end_node_uid, down.start_node_uid)
            terminal = up.section_kind == "terminal_extension"
            if (
                not all(endpoints) or endpoints[0] == endpoints[1]
                or up.path_code != down.path_code or up.section_kind != down.section_kind
                or (endpoints != reverse and not (
                    terminal and endpoints == (down.start_node_uid, down.end_node_uid)
                ))
            ):
                continue
            self.formal[uid] = (endpoints, {"up": up, "down": down})

    def _label(
        self, point: DesignRow, endpoints: tuple[str, str], owner: str,
    ) -> str:
        uid = point.get("interval_id")
        direction = point.get("direction")
        if not uid:
            return "未关联"
        name = ""
        direction_name = _DIRECTIONS.get(direction, "")
        if uid in self.formal:
            formal_endpoints, sections = self.formal[uid]
            section = sections.get(direction)
            if section and all(not known or known == formal for known, formal in zip(endpoints, formal_endpoints)):
                direction_name = section.line_direction or direction_name
                name = section.name.removesuffix(f"-{direction_name}").strip()
                if not name and section.start_station and section.end_station:
                    name = f"{section.start_station}—{section.end_station}区间"
        elif (
            uid not in self.formal_ids and not point.get("auxiliary_id")
            and point.get("interval_source") == "workbook_station_chainage"
            and endpoints in self.adjacent and direction_name
        ):
            start, end = (self.stations[node_uid].name for node_uid in endpoints)
            if start and end:
                name = f"{start}—{end}区间"
        return " · ".join(filter(None, (owner, direction_name, name))) if name else "待确定"

    def workspace(self, data: DesignData) -> dict[str, str]:
        ids = Counter(row.get("id") for row in data.stations)
        mappings = Counter(row.get("station_uid") for row in data.stations)
        stations = {row["id"]: row for row in data.stations if row.get("id") and ids[row["id"]] == 1}

        def mapped(row: DesignRow) -> str:
            uid = row.get("station_uid")
            return uid if uid and mappings[uid] == 1 else ""

        labels = {}
        unresolved = Counter()
        for point in data.points:
            if not point.get("interval_id"):
                continue
            endpoints = tuple(mapped(stations.get(point.get(field), {})) for field in ("from_station_id", "to_station_id"))
            owner = stations.get(point.get("owner_station_id"), {})
            node = self.stations.get(mapped(owner))
            label = self._label(point, endpoints, node.name if node else str(owner.get("name") or ""))
            labels[point["id"]] = label
            if label == "待确定":
                unresolved[point["interval_id"]] += 1
        if unresolved:
            _LOG.info("Unresolved AP design interval references: %s", dict(unresolved))
        return labels

    def published(self, design: PublishedDesignPoint) -> str:
        owner = self.stations.get(design.owner_station_uid)
        return self._label(
            design.point, (design.from_station_uid, design.to_station_uid),
            owner.name if owner else design.owner_station_name,
        )

    def published_formal_section(self, design: PublishedDesignPoint) -> SectionDTO | None:
        candidates = self.published_formal_candidates(design)
        return candidates[0] if len(candidates) == 1 else None

    def published_formal_candidates(self, design: PublishedDesignPoint) -> list[SectionDTO]:
        if design.point.get("auxiliary_id"):
            return []
        endpoints = (design.from_station_uid, design.to_station_uid)
        direction = design.point.get("direction")
        requested = design.point.get("interval_id")
        if requested in self.formal:
            formal_endpoints, sections = self.formal[requested]
            return [sections[direction]] if direction in sections and all(
                not known or known == target for known, target in zip(endpoints, formal_endpoints)
            ) else []
        if requested in self.formal_ids or design.point.get("interval_source") not in {"workbook_station_chainage", "design_geometry"}:
            return []
        if not all(endpoints) or endpoints not in self.adjacent:
            return []
        matches = [sections[direction] for formal_endpoints, sections in self.formal.values()
                   if formal_endpoints == endpoints and direction in sections]
        return sorted(matches, key=lambda section: section.id)
