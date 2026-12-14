"""Organization and switch context over the shared engineering authorities."""

import logging
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable
from functools import partial
from threading import Lock

from netconsole.core.database import Database
from netconsole.core.site_identity import validate_site_name
from netconsole.models.api.rail_infrastructure import (
    ApAssignmentBatchRequest,
    ApEngineeringAssignmentDTO,
    InfrastructureDTO,
    InfrastructureNodeDTO,
    InfrastructureSwitchApContextDTO,
    InfrastructureSwitchApContextPageDTO,
    OrganizationBatchRequest,
    OrganizationDeviceReassignmentRequest,
    OrganizationNodeOperationRequest,
    OrganizationNodeRequest,
    StationApResourceDTO,
    StationAreaGroupDTO,
    StationSwitchDTO,
    StationWorkspaceDTO,
)
from netconsole.models.api.rail_transit_base_data import MileageDTO, SectionDTO
from netconsole.repositories.rail_infrastructure_repository import RailInfrastructureRepository
from netconsole.repositories.rail_relationship_repository import RelationshipError
from netconsole.services.ap_identity.query_service import ApIdentityMapService
from netconsole.services.ap_identity.runtime_context import ApRuntimeContextService, load_site_contexts
from netconsole.services.rail_transit.base_data_write_guard import BaseDataWriteGuard, BaseDataWriteGuardError
from netconsole.utils.interface_sort import interface_sort_key

RelationshipApplicationError = RelationshipError
_LOGGER = logging.getLogger(__name__)

_SPECIAL_AREA_LABELS = {
    "stabling": "存车线",
    "access_line": "出入线",
    "turnback_track": "折返线",
    "crossover": "渡线",
    "tail_track": "站后折返线",
    "loop": "环线",
    "siding": "侧线",
    "other": "其他工程区域",
}
_FACILITY_AREA_TYPES = {
    "storage_track": "stabling",
    "depot_connection": "access_line",
    "turnback_track": "turnback_track",
    "crossover": "crossover",
    "tail_track": "tail_track",
    "loop": "loop",
    "siding": "siding",
    "other": "other",
}
_AREA_ORDER = (
    "up", "down", "stabling", "access_line", "turnback_track",
    "crossover", "tail_track", "loop", "siding", "other",
)


def _assignment_area_type(section) -> str:
    area_type = str(getattr(section, "engineering_area_type", "mainline") or "mainline")
    return "section" if area_type == "mainline" else area_type


def _assignment_candidate(ap: StationApResourceDTO, node: InfrastructureNodeDTO) -> ApEngineeringAssignmentDTO | None:
    mileage = ap.mileage
    if (ap.assignment is not None or ap.station_affiliation_status != "confirmed"
            or ap.recognition_status != "identified" or not mileage or not mileage.valid or mileage.meters is None):
        return None
    matches = []
    for section in node.sections:
        if (not section.enabled or section.source_kind == "legacy_ap_derived"
                or section.section_mileage_source == "unavailable" or section.section_mileage_open_end
                or section.section_mileage_start_m is None or section.section_mileage_end_m is None):
            continue
        if mileage.line_type and section.line_side.upper() != mileage.line_type.upper():
            continue
        lower, upper = sorted((section.section_mileage_start_m, section.section_mileage_end_m))
        if lower <= mileage.meters <= upper:
            matches.append(section)
    if len(matches) != 1:
        return None
    section = matches[0]
    area_type = _assignment_area_type(section)
    direction = {"increasing": "up", "decreasing": "down"}.get(section.direction_role) if area_type == "section" else "not_applicable"
    if not direction:
        return None
    return ApEngineeringAssignmentDTO(
        ap_identity_entity_id=ap.ap_identity_entity_id, station_uid=node.uid, station_name=node.name,
        direction=direction, section_uid=section.id, section_name=section.name, area_type=area_type,
    )


def _station_area_groups(node, aps: list[StationApResourceDTO]) -> list[StationAreaGroupDTO]:
    formal_sections = [
        section for section in node.sections
        if section.enabled and section.source_kind != "legacy_ap_derived"
    ]
    section_uids: dict[str, list[str]] = {key: [] for key in _AREA_ORDER}
    configured: set[str] = set()
    for section in formal_sections:
        area_type = _assignment_area_type(section)
        if area_type == "section":
            key = "up" if section.direction_role == "increasing" else "down" if section.direction_role == "decreasing" else ""
        else:
            key = area_type
        if key in section_uids:
            configured.add(key)
            section_uids[key].append(section.id)
    if node.station is not None:
        configured.update(
            _FACILITY_AREA_TYPES[facility]
            for facility in node.station.track_facilities
            if facility in _FACILITY_AREA_TYPES
        )

    counts = {key: 0 for key in configured}
    for item in aps:
        assignment = item.assignment
        if assignment is None or assignment.station_uid != node.uid:
            continue
        key = assignment.direction if assignment.area_type == "section" else assignment.area_type
        if key in counts:
            counts[key] += 1

    groups = []
    for key in _AREA_ORDER:
        if key not in configured:
            continue
        direction = key if key in {"up", "down"} else "not_applicable"
        label = "上行区间" if key == "up" else "下行区间" if key == "down" else _SPECIAL_AREA_LABELS[key]
        groups.append(StationAreaGroupDTO(
            key=key,
            label=label,
            area_type="section" if key in {"up", "down"} else key,
            direction=direction,
            section_uids=section_uids[key],
            ap_count=counts[key],
        ))
    return groups


def _station_ap_sort_key(item: StationApResourceDTO):
    return (
        item.switch_name.casefold(),
        interface_sort_key(item.interface_name),
        item.ap_name.casefold(),
        item.ap_identity_entity_id,
    )


def _station_terminal_section_ids(node: InfrastructureNodeDTO) -> set[str]:
    intervals: dict[str, list[SectionDTO]] = defaultdict(list)
    for section in node.sections:
        if (
            section.interval_uid
            and section.enabled
            and section.source_kind != "legacy_ap_derived"
            and section.section_kind == "terminal_extension"
            and section.engineering_area_type == "mainline"
        ):
            intervals[section.interval_uid].append(section)
    ids = set()
    for sections in intervals.values():
        by_direction = {section.direction_role: section for section in sections}
        if len(sections) != 2 or set(by_direction) != {"increasing", "decreasing"}:
            continue
        up, down = by_direction["increasing"], by_direction["decreasing"]
        if up.path_code != down.path_code:
            continue
        endpoints = ((up.start_node_type, up.start_node_uid), (up.end_node_type, up.end_node_uid))
        opposite = ((down.start_node_type, down.start_node_uid), (down.end_node_type, down.end_node_uid))
        if ("station", node.uid) not in endpoints or opposite not in {endpoints, endpoints[::-1]}:
            continue
        other_uid = next((uid for kind, uid in endpoints if kind == "terminal_endpoint"), "")
        if other_uid and other_uid != node.uid:
            ids.update((up.id, down.id))
    return ids


def _station_trackside_scope(
    snapshot: InfrastructureDTO,
    node: InfrastructureNodeDTO,
    *,
    include_interval_aps: bool,
) -> tuple[str, ...]:
    station_uids = {node.uid}
    if include_interval_aps:
        interval_uids = {node.small_mileage_interval_uid, node.large_mileage_interval_uid} - {""}
        station_uids.update(
            endpoint_uid
            for interval in snapshot.nodes
            if interval.kind == "section" and interval.uid in interval_uids
            for section in interval.sections
            for endpoint_type, endpoint_uid in (
                (section.start_node_type, section.start_node_uid),
                (section.end_node_type, section.end_node_uid),
            )
            if endpoint_type == "station" and endpoint_uid
        )

    values: set[str] = set()
    for station in snapshot.nodes:
        if station.kind != "station" or station.uid not in station_uids:
            continue
        values.update(value for value in (station.name, station.code) if value)
        values.update(alias.name for alias in station.aliases if alias.name)
        if station.station is not None:
            values.update(value for value in (
                station.station.name,
                station.station.canonical_station_name,
                station.station.source_station_value,
                station.station.source_station_key,
            ) if value)
    return tuple(sorted(values))


class RailInfrastructureApplicationService:
    def __init__(
        self, base_query, trackside_query, *,
        guard: BaseDataWriteGuard | None = None,
        resolve_site: Callable[[str], str] | None = None,
    ):
        self.base_query = base_query
        self.trackside_query = trackside_query
        self.guard = guard
        self.resolve_site = resolve_site
        self._runtime_contexts: dict[tuple[str, bool], ApRuntimeContextService] = {}
        self._runtime_lock = Lock()

    def ap_runtime_snapshot(self, site_id: str, macs: list[str]):
        site = self.site_id(site_id)
        return self.runtime_context(site).lookup(macs)

    def runtime_context(self, site: str, *, peer: bool = False) -> ApRuntimeContextService:
        with self._runtime_lock:
            key = (site, peer)
            service = self._runtime_contexts.get(key)
            if service is None:
                database = self._organization_repository(site).database
                identity = ApIdentityMapService(database)
                service = ApRuntimeContextService(
                    identity, partial(load_site_contexts, identity),
                    resolve=(identity.resolve_peer_macs if peer else partial(identity.resolve_current_ap_macs, ap_role="trackside")),
                )
                self._runtime_contexts[key] = service
        return service

    def close_runtime_contexts(self) -> None:
        with self._runtime_lock:
            for service in self._runtime_contexts.values():
                service.close()
            self._runtime_contexts.clear()
    def site_id(self, supplied: str) -> str:
        site = validate_site_name(supplied or self.base_query.current_site_id())
        return self.resolve_site(site) if self.resolve_site is not None else site

    def infrastructure(self, site_id: str) -> InfrastructureDTO:
        site = self.site_id(site_id)
        result = self.base_query.infrastructure(site)
        if self.guard is not None:
            denial, _ = self.guard.write_denial(self.guard.status(site))
            result.organization_writable = result.schema_available and not denial
        return result

    def _authorize_write(self, site: str, *, confirmed: bool) -> None:
        if self.guard is None:
            raise RelationshipError("BASE_DATA_WRITE_DISABLED", "组织结构写入未启用")
        try:
            self.guard.authorize_apply(site, explicit_confirmation=confirmed)
        except BaseDataWriteGuardError as exc:
            raise RelationshipError(exc.code, str(exc)) from exc

    def initialize(self, site_id: str) -> InfrastructureDTO:
        site = self.site_id(site_id)
        self._authorize_write(site, confirmed=True)
        repository = self._organization_repository(site)
        revision = repository.base_revision()
        snapshot = self.base_query.infrastructure(site)
        if snapshot.organization_initialized:
            return self.infrastructure(site)
        if not snapshot.schema_available:
            raise RelationshipError("RELATION_MIGRATION_REQUIRED", "局点数据库需要升级")
        stations = {
            key: {"uid": node.uid, "kind": node.kind, "code": node.code, "name": node.name}
            for node in snapshot.nodes
            if node.station is not None and node.kind in {"station", "depot", "parking_yard"}
            for key in (node.station.id, node.uid)
        }
        repository.initialize_organization(site, stations, revision)
        return self.infrastructure(site)

    def organization_catalog(self, site_id: str):
        site = self.site_id(site_id)
        return self._organization_repository(site).organization_catalog(site)

    def change_organization_assets(self, site_id: str, payload: OrganizationBatchRequest, *, preview: bool):
        site = self.site_id(site_id)
        repository = self._organization_repository(site)
        try:
            self._authorize_write(
                site, confirmed=preview or payload.explicit_confirmation
            )
            return repository.change_organization_assets(site, payload, preview=preview)
        except BaseDataWriteGuardError as exc:
            raise RelationshipError(exc.code, str(exc)) from exc

    def _organization_repository(self, site: str) -> RailInfrastructureRepository:
        database = Database(self.base_query.paths.site_db_path(site))
        if not database.exists():
            raise RelationshipError("RELATION_REFERENCE_MISSING", "局点数据库不存在")
        return RailInfrastructureRepository(database)

    def save_organization_node(self, site_id: str, payload: OrganizationNodeRequest) -> str:
        site = self.site_id(site_id)
        repository = self._organization_repository(site)
        try:
            self._authorize_write(site, confirmed=payload.explicit_confirmation)
            return repository.save_organization_node(site, payload)
        except BaseDataWriteGuardError as exc:
            raise RelationshipError(exc.code, str(exc)) from exc

    def organization_node_preflight(self, site_id: str, node_uid: str):
        site = self.site_id(site_id)
        return self._organization_repository(site).organization_node_preflight(node_uid)

    def delete_organization_node(
        self, site_id: str, node_uid: str, payload: OrganizationNodeOperationRequest,
    ):
        site = self.site_id(site_id)
        try:
            self._authorize_write(site, confirmed=payload.explicit_confirmation)
            return self._organization_repository(site).delete_organization_node(site, node_uid, payload)
        except BaseDataWriteGuardError as exc:
            raise RelationshipError(exc.code, str(exc)) from exc

    def merge_organization_node(
        self, site_id: str, node_uid: str, payload: OrganizationNodeOperationRequest,
    ):
        site = self.site_id(site_id)
        try:
            self._authorize_write(site, confirmed=payload.explicit_confirmation)
            return self._organization_repository(site).merge_organization_node(site, node_uid, payload)
        except BaseDataWriteGuardError as exc:
            raise RelationshipError(exc.code, str(exc)) from exc

    def reassign_organization_devices(
        self,
        site_id: str,
        node_uid: str,
        payload: OrganizationDeviceReassignmentRequest,
    ):
        site = self.site_id(site_id)
        try:
            self._authorize_write(site, confirmed=payload.explicit_confirmation)
            return self._organization_repository(site).reassign_organization_devices(
                site, node_uid, payload
            )
        except BaseDataWriteGuardError as exc:
            raise RelationshipError(exc.code, str(exc)) from exc

    def ap_resources(
        self, site_id: str, *, station: str = "", query: str = "", page: int = 1,
        page_size: int = 50, ac_device_uuid: str = "", ap_group: str = "",
        recognition_status: str = "",
    ):
        return self.trackside_query.list_rows(
            self.site_id(site_id), station=station, query=query, page=page,
            page_size=page_size, ac_device_uuid=ac_device_uuid, ap_group=ap_group,
            recognition_status=recognition_status,
        )

    def switch_aps(
        self, site_id: str, device_uuid: str, page: int
    ) -> InfrastructureSwitchApContextPageDTO:
        result = self.trackside_query.list_rows(
            self.site_id(site_id),
            page=page,
            confirmed_switch_uuid=device_uuid,
        )
        return InfrastructureSwitchApContextPageDTO(
            items=[
                InfrastructureSwitchApContextDTO(
                    row_id=item.row_id,
                    ap_uuid=item.ap_uuid,
                    ap_name=item.ap_name,
                    interface_name=item.interface_name,
                    link_status=item.link_status,
                    identity_match_status=item.identity_match_status,
                    recognition_status=item.recognition_status,
                    primary_reason_label=item.primary_reason_label,
                    section_ids=item.point_engineering_context.section_ids,
                )
                for item in result.items
            ],
            total=result.total,
            page=result.page,
            page_size=result.page_size,
            partial_data=result.partial_data,
            unavailable_sources=[
                item.label or item.source for item in result.unavailable_sources
            ],
        )

    def _station_node(self, site: str, station_uid: str):
        snapshot = self.infrastructure(site)
        node = next(
            (item for item in snapshot.nodes if item.uid == station_uid and item.kind == "station"),
            None,
        )
        if node is None:
            raise RelationshipError("RELATION_REFERENCE_MISSING", "正线车站不存在")
        return snapshot, node

    def _station_ap_mileages(self, site: str, entities: set[str]) -> dict[str, MileageDTO]:
        if not entities:
            return {}
        try:
            identity = ApIdentityMapService(Database(self.base_query.paths.site_db_path(site)))
            revision = identity.revision_state()
            if revision.status != "ready":
                return {}
            identity_bindings = {
                str(row["entity_id"]): f"ap:{str(row['base_record_id']).removeprefix('ap:')}"
                for row in identity.list_entities()
                if row["base_record_id"]
            }
            binding_counts = Counter(identity_bindings.values())
            base_ids = {
                entity_id: base_id
                for entity_id, base_id in identity_bindings.items()
                if entity_id in entities and binding_counts[base_id] == 1
            }
            if not base_ids:
                return {}
            requested = set(base_ids.values())
            base_mileages = {
                ap.id: ap.mileage
                for ap in self.base_query.list_ap_location_items(site)
                if ap.id in requested and ap.mileage.valid
            }
            if identity.revision_state().revision_token != revision.revision_token:
                return {}
        except (OSError, sqlite3.Error, ValueError):
            _LOGGER.warning("车站区间 AP 基础里程读取失败", exc_info=True)
            return {}
        return {
            entity_id: base_mileages[base_id]
            for entity_id, base_id in base_ids.items()
            if base_id in base_mileages
        }

    def station_workspace(
        self, site_id: str, station_uid: str, *, include_interval_aps: bool = False
    ) -> StationWorkspaceDTO:
        site = self.site_id(site_id)
        snapshot, node = self._station_node(site, station_uid)
        switches = [device for device in node.devices if device.device_role == "switch"]
        interval_section_ids: set[str] = set()
        terminal_section_ids: set[str] = set()
        if include_interval_aps:
            interval_ids = {node.small_mileage_interval_uid, node.large_mileage_interval_uid} - {""}
            interval_section_ids = {
                section.id
                for interval in snapshot.nodes
                if interval.kind == "section" and interval.uid in interval_ids
                for section in interval.sections
            }
            terminal_section_ids = _station_terminal_section_ids(node)
        switch_stations: dict[str, list[tuple[str, str, str]]] = {}
        switch_names = {device.device_uuid: device.name for device in switches}
        for station_node in snapshot.nodes:
            if station_node.kind != "station":
                continue
            physical_station_id = station_node.station.id if station_node.station else ""
            for device in station_node.devices:
                if device.device_role != "switch":
                    continue
                switch_names.setdefault(device.device_uuid, device.name)
                value = (station_node.uid, physical_station_id, station_node.name)
                values = switch_stations.setdefault(device.device_uuid, [])
                if value not in values:
                    values.append(value)
        section_names = {section.id: section.name for section in node.sections}
        assignments = self._organization_repository(site).ap_assignments(section_names=section_names)
        persisted_relations = self._organization_repository(site).ap_physical_relations(
            statuses={"current", "historical", "conflict"}
        )
        persisted_by_entity = {
            str(item.get("source_uid") or item.get("entity_id") or ""): item
            for item in persisted_relations
            if str(item.get("source_uid") or item.get("entity_id") or "").strip()
        }
        resources: dict[str, StationApResourceDTO] = {}
        interval_resources: dict[str, StationApResourceDTO] = {}
        switch_counts: dict[str, int] = {}
        page = 1
        station_scope = _station_trackside_scope(
            snapshot, node, include_interval_aps=include_interval_aps,
        )
        while switches or interval_section_ids or terminal_section_ids:
            result = self.trackside_query.list_rows(
                site, page=page, page_size=200, stations=station_scope,
            )
            for item in result.items:
                persisted = persisted_by_entity.get(item.ap_identity_entity_id)
                persisted_status = str(persisted.get("status") or "") if persisted else ""
                current_lldp_match = (
                    item.lldp_match_status == "MATCHED"
                    and item.ap_match_source in {"LLDP_MAC", "LLDP_SWITCH_INTERFACE"}
                    and bool(item.ap_identity_entity_id)
                )
                historical_lldp_match = (
                    item.lldp_match_status == "LLDP_SNAPSHOT_STALE"
                    and item.lldp_history_status == "stale_snapshot"
                    and bool(item.ap_identity_entity_id)
                    and bool(item.switch_device_uuid)
                    and bool(item.interface_name)
                )
                persisted_match = bool(
                    persisted
                    and str(persisted.get("target_uid") or persisted.get("switch_device_uuid") or "").strip()
                    and persisted_status in {"current", "historical", "conflict"}
                )
                if not (current_lldp_match or historical_lldp_match or persisted_match):
                    continue
                key = item.ap_identity_entity_id
                switch_id = str(
                    (persisted or {}).get("target_uid")
                    or (persisted or {}).get("switch_device_uuid")
                    or item.switch_device_uuid
                    or ""
                )
                interface_name = str(
                    (persisted or {}).get("interface_name") or item.interface_name or ""
                )
                physical_candidates = switch_stations.get(switch_id, [])
                if persisted and str(persisted.get("station_uid") or "").strip():
                    physical_candidates = [
                        (
                            str(persisted.get("station_uid") or ""),
                            str(persisted.get("station_id") or ""),
                            str(persisted.get("station_name") or ""),
                        )
                    ]
                assignment = assignments.get(key)
                in_station = key not in resources and any(value[0] == node.uid for value in physical_candidates)
                in_interval = (
                    key not in interval_resources
                    and bool(physical_candidates)
                    and assignment is not None
                    and assignment.area_type == "section"
                    and (
                        assignment.section_uid in interval_section_ids
                        or (assignment.section_uid in terminal_section_ids and assignment.station_uid == node.uid)
                    )
                )
                if not in_station and not in_interval:
                    continue
                if len(physical_candidates) != 1:
                    physical_station_uid = ""
                    physical_station_id = ""
                    physical_station_name = ""
                    affiliation_status = "conflict"
                    affiliation_reason = "AP_PHYSICAL_STATION_AMBIGUOUS"
                else:
                    physical_station_uid, physical_station_id, physical_station_name = (
                        physical_candidates[0]
                    )
                    if persisted_status == "conflict":
                        affiliation_status = "conflict"
                        affiliation_reason = str(
                            persisted.get("conflict_reason") or "AP_PHYSICAL_RELATION_CONFLICT"
                        )
                    elif not physical_station_id:
                        affiliation_status = "unresolved"
                        affiliation_reason = "STABLE_STATION_ID_MISSING"
                    elif assignment and assignment.station_uid != physical_station_uid:
                        affiliation_status = "conflict"
                        affiliation_reason = "AP_ENGINEERING_STATION_CONFLICT"
                    else:
                        affiliation_status = "confirmed"
                        affiliation_reason = ""
                resource = StationApResourceDTO(
                    row_id=item.row_id,
                    ap_identity_entity_id=item.ap_identity_entity_id,
                    ap_uuid=item.ap_uuid,
                    ap_name=item.ap_name,
                    ap_mac=item.ap_mac,
                    serial_number=item.serial_number,
                    model=item.model,
                    switch_device_uuid=switch_id,
                    switch_name=switch_names.get(switch_id, "") or item.device_name,
                    interface_name=interface_name,
                    link_status=item.link_status,
                    recognition_status=item.recognition_status,
                    physical_station_uid=physical_station_uid,
                    physical_station_id=physical_station_id,
                    physical_station_name=physical_station_name,
                    physical_station_source=(
                        "persisted_switch_lldp_historical"
                        if persisted_status == "historical"
                        else "persisted_switch_lldp_exact"
                        if persisted
                        else "switch_lldp_exact_stale"
                        if historical_lldp_match
                        else "switch_lldp_exact"
                    ),
                    station_affiliation_status=affiliation_status,
                    station_affiliation_reason=(
                        "LLDP_SNAPSHOT_STALE"
                        if historical_lldp_match and not affiliation_reason
                        else affiliation_reason
                    ),
                    assignment=assignment,
                )
                if in_station:
                    resources[key] = resource
                    switch_counts[switch_id] = switch_counts.get(switch_id, 0) + 1
                if in_interval:
                    interval_resources[key] = resource
            if page * result.page_size >= result.total:
                break
            page += 1
        # A persisted relation is the restart-safe source of physical
        # organization.  Keep the page query as an enrichment source, but do
        # not lose a durable relation when the transient trackside projection
        # is empty or stale after process restart.
        for persisted in persisted_relations:
            key = str(persisted.get("source_uid") or "")
            switch_id = str(
                persisted.get("target_uid") or persisted.get("switch_device_uuid") or ""
            )
            if not key or not switch_id or key in resources:
                continue
            physical_candidates = [
                (
                    str(persisted.get("station_uid") or ""),
                    str(persisted.get("station_id") or ""),
                    str(persisted.get("station_name") or ""),
                )
            ]
            if not physical_candidates[0][0]:
                physical_candidates = switch_stations.get(switch_id, [])
            assignment = assignments.get(key)
            in_station = any(value[0] == node.uid for value in physical_candidates)
            in_interval = (
                assignment is not None
                and assignment.area_type == "section"
                and (
                    assignment.section_uid in interval_section_ids
                    or (assignment.section_uid in terminal_section_ids and assignment.station_uid == node.uid)
                )
            )
            if not in_station and not in_interval:
                continue
            if len(physical_candidates) != 1:
                physical_station_uid = physical_station_id = physical_station_name = ""
                affiliation_status = "conflict"
                affiliation_reason = "AP_PHYSICAL_STATION_AMBIGUOUS"
            else:
                physical_station_uid, physical_station_id, physical_station_name = physical_candidates[0]
                affiliation_status = "conflict" if persisted.get("status") == "conflict" else "confirmed"
                affiliation_reason = str(persisted.get("conflict_reason") or "")
                if not physical_station_id and affiliation_status == "confirmed":
                    affiliation_status = "unresolved"
                    affiliation_reason = "STABLE_STATION_ID_MISSING"
            resource = StationApResourceDTO(
                row_id=f"auto:{key}",
                ap_identity_entity_id=key,
                ap_uuid=str(persisted.get("ap_uuid") or ""),
                ap_name=str(persisted.get("ap_name") or ""),
                ap_mac=str(persisted.get("ap_mac") or ""),
                serial_number=str(persisted.get("serial_number") or ""),
                model=str(persisted.get("model") or ""),
                switch_device_uuid=switch_id,
                switch_name=str(persisted.get("switch_name") or switch_names.get(switch_id) or ""),
                interface_name=str(persisted.get("interface_name") or ""),
                link_status="historical" if persisted.get("status") == "historical" else "current",
                recognition_status="identified" if persisted.get("ap_uuid") else "unidentified",
                physical_station_uid=physical_station_uid,
                physical_station_id=physical_station_id,
                physical_station_name=physical_station_name,
                physical_station_source=(
                    "persisted_switch_lldp_historical"
                    if persisted.get("status") == "historical"
                    else "persisted_switch_lldp_exact"
                ),
                station_affiliation_status=affiliation_status,
                station_affiliation_reason=affiliation_reason,
                assignment=assignment,
            )
            if in_station:
                resources[key] = resource
                switch_counts[switch_id] = switch_counts.get(switch_id, 0) + 1
            if in_interval:
                interval_resources[key] = resource
        if include_interval_aps:
            mileages = self._station_ap_mileages(site, set(resources) | set(interval_resources))
            for resource in (*resources.values(), *interval_resources.values()):
                resource.mileage = mileages.get(resource.ap_identity_entity_id)
            for resource in resources.values():
                resource.assignment_candidate = _assignment_candidate(resource, node)
        aps = sorted(resources.values(), key=_station_ap_sort_key)
        work_scopes = {device.work_scope_status for device in node.devices if device.work_scope_status}
        station = node.station
        return StationWorkspaceDTO(
            revision=self._organization_repository(site).base_revision(),
            station_uid=node.uid,
            station_name=node.name,
            station_code=node.code,
            line_name=snapshot.line_name,
            construction_stage=node.construction_stage,
            work_scope_status=next(iter(work_scopes)) if len(work_scopes) == 1 else None,
            platform_layout=station.platform_layout if station else "unknown",
            direction_configured=bool(
                station
                and station.center_mileage_m is not None
                and any(section.direction_role in {"increasing", "decreasing"} for section in node.sections)
            ),
            writable=snapshot.organization_writable,
            switches=[
                StationSwitchDTO(device_uuid=device.device_uuid, name=device.name, ap_count=switch_counts.get(device.device_uuid, 0))
                for device in switches
            ],
            aps=aps,
            interval_aps=sorted(interval_resources.values(), key=_station_ap_sort_key),
            sections=node.sections,
            area_groups=_station_area_groups(node, aps),
        )

    def change_ap_assignments(
        self,
        site_id: str,
        payload: ApAssignmentBatchRequest,
        *,
        preview: bool,
    ):
        site = self.site_id(site_id)
        _, node = self._station_node(site, payload.station_uid)
        self._authorize_write(site, confirmed=preview or payload.explicit_confirmation)
        station_workspace = self.station_workspace(site, node.uid)
        physical_ids = {
            ap.ap_identity_entity_id for ap in station_workspace.aps
            if ap.station_affiliation_status == "confirmed" and ap.recognition_status == "identified"
            and ap.physical_station_uid == node.uid
        }
        if not set(payload.ap_identity_entity_ids) <= physical_ids:
            raise RelationshipApplicationError(
                "AP_PHYSICAL_STATION_UNCONFIRMED", "所选 AP 必须由当前车站交换机的精确 LLDP 关系确认",
            )
        valid_sections = {
            section.id: (section.name, section.direction_role, _assignment_area_type(section))
            for section in node.sections
            if section.enabled and section.source_kind != "legacy_ap_derived"
            and (_assignment_area_type(section) != "section" or section.direction_role in {"increasing", "decreasing"})
        }
        return self._organization_repository(site).change_ap_assignments(
            site,
            payload,
            station_name=node.name,
            valid_sections=valid_sections,
            preview=preview,
        )
