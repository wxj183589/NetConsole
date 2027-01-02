"""Read and maintain site-specific engineering relationships."""

from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field
import json
from typing import Any
from uuid import uuid4

from netconsole.repositories.rail_device_engineering_repository import device_engineering_read_source, save_device_engineering
from netconsole.core.database import Database
from netconsole.core.rail_infrastructure_schema import (
    RAIL_INFRASTRUCTURE_SCHEMA_VERSION,
    RAIL_INFRASTRUCTURE_TABLES,
)
from netconsole.models.device_detail import normalize_device_role
from netconsole.models.api.rail_infrastructure import (
    ApAssignmentBatchRequest,
    ApAssignmentBatchResultDTO,
    ApAssignmentChangeDTO,
    ApEngineeringAssignmentDTO,
    InfrastructureDeviceDTO,
    InfrastructureNameDTO,
    InfrastructureProjectDTO,
    OrganizationEngineeringPropertyDTO,
    OrganizationAssetChangeDTO,
    OrganizationAssetDTO,
    OrganizationBatchFailureDTO,
    OrganizationBatchRequest,
    OrganizationBatchResultDTO,
    OrganizationCatalogDTO,
    OrganizationDeviceReassignmentRequest,
    OrganizationDeviceReassignmentResultDTO,
    OrganizationNodeDependencyDTO,
    OrganizationNodeDependencyItemDTO,
    OrganizationNodeOperationRequest,
    OrganizationNodeOperationResultDTO,
    OrganizationNodePreflightDTO,
    OrganizationNodeRequest,
)
from netconsole.repositories.rail_transit_base_data_repository import (
    RailTransitBaseDataConstraintError,
    RailTransitBaseDataRepository,
)
from netconsole.repositories.rail_relationship_repository import RelationshipError, now
from netconsole.models.api.rail_relationship import RelationshipRecord

_DEVICE_FIELDS = "d.device_uuid AS device_uuid, d.name AS name, COALESCE(d.device_type, '') AS device_type, COALESCE(d.device_vendor, '') AS vendor"
_ORGANIZATION_MARKER = "rail_organization_initialized_v1"
_STAGE_ALIASES = {
    "phase_1": "phase_1", "phase-1": "phase_1", "一期": "phase_1",
    "phase_2": "phase_2", "phase-2": "phase_2", "二期": "phase_2",
    "phase_3": "phase_3", "phase-3": "phase_3", "三期": "phase_3",
    "other": "other", "其他": "other", "unspecified": "unspecified", "未指定": "unspecified", "": "unspecified",
}


def _construction_stage(value: str | None) -> str:
    return _STAGE_ALIASES.get(str(value or "").strip().lower(), "unspecified")


def _debugging_status(value: str | None) -> str:
    return value if value in {"included", "excluded"} else "unspecified"


@dataclass
class InfrastructureFacts:
    schema_available: bool = False
    organization_initialized: bool = False
    nodes: list[dict[str, Any]] = field(default_factory=list)
    devices: list[dict[str, Any]] = field(default_factory=list)
    links: dict[str, list[InfrastructureDeviceDTO]] = field(default_factory=lambda: defaultdict(list))
    aliases: dict[str, list[InfrastructureNameDTO]] = field(default_factory=lambda: defaultdict(list))
    projects: dict[str, list[InfrastructureProjectDTO]] = field(default_factory=lambda: defaultdict(list))
    device_service_stations: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    section_links: dict[str, list[InfrastructureDeviceDTO]] = field(default_factory=lambda: defaultdict(list))
    service_stations: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    deleted_node_uids: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class _OrganizationNodeIdentity:
    node_uid: str
    node_type: str
    code: str
    name: str
    rail_exists: bool
    station_id: str = ""
    station_name: str = ""
    source_kind: str = ""
    is_line_terminal: bool = False
    identity_conflict: str = ""


@dataclass(frozen=True)
class StationDeviceAffiliation:
    """Read-only projection from organization ownership to a stable station."""

    device_uuid: str
    node_uid: str = ""
    station_id: str = ""
    station_name: str = ""
    status: str = "unresolved"
    reason: str = ""


class RailInfrastructureRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def read(self) -> InfrastructureFacts:
        facts = InfrastructureFacts()
        if not self.database.exists():
            return facts
        with closing(self.database.connect_readonly()) as conn, conn:
            conn.execute("BEGIN")
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "devices" not in tables:
                return facts
            columns = {row[1] for row in conn.execute("PRAGMA table_info(devices)")}
            engineering_source = device_engineering_read_source(conn)
            source_has_engineering_projection = "rail_device_engineering" in tables
            source_columns = columns | (
                {"station_id", "station", "project_phase"}
                if source_has_engineering_projection
                else set()
            )
            station_id = "d.station_id" if "station_id" in source_columns else "'' AS station_id"
            fields = ", ".join([
                _DEVICE_FIELDS,
                "COALESCE(d.primary_address, '') AS primary_address" if "primary_address" in columns else "'' AS primary_address",
                "d.project_phase" if "project_phase" in source_columns else "NULL AS project_phase",
                "d.work_scope_status" if "work_scope_status" in columns else "NULL AS work_scope_status",
                "d.debugging_status" if "debugging_status" in columns else "'unspecified' AS debugging_status",
                "COALESCE((SELECT f.model FROM device_facts f WHERE f.device_uuid=d.device_uuid), '') AS model"
                if "device_facts" in tables and "model" in {row[1] for row in conn.execute("PRAGMA table_info(device_facts)")}
                else "'' AS model",
            ])
            facts.devices = [
                dict(row) for row in conn.execute(
                    f"SELECT {fields}, {station_id} FROM {engineering_source} d ORDER BY d.name, d.device_uuid"
                )
            ]
            optional_tables = {
                "rail_infra_device_section", "rail_infra_relation_history", "rail_infra_relation_audit",
                "rail_infra_relation_state", "rail_infra_node_layout", "rail_infra_ap_assignment",
            }
            if not (RAIL_INFRASTRUCTURE_TABLES - optional_tables).issubset(tables):
                return facts
            facts.schema_available = "rail_infra_ap_assignment" in tables
            facts.organization_initialized = self._organization_initialized(conn)
            node_settings = self._organization_node_settings(conn)
            facts.deleted_node_uids = {
                uid for uid, values in node_settings.items() if values.get("lifecycle_state") == "deleted"
            }
            device_properties: dict[str, list[OrganizationEngineeringPropertyDTO]] = defaultdict(list)
            for row in conn.execute(
                "SELECT dp.device_uuid, dp.project_id, p.name AS project_name, "
                "dp.commissioning_stage, dp.engineering_status, p.stage AS project_stage "
                "FROM rail_infra_device_project dp JOIN rail_infra_project p USING(project_id) "
                "ORDER BY dp.device_uuid, p.stage, p.name, dp.project_id"
            ):
                device_properties[row["device_uuid"]].append(OrganizationEngineeringPropertyDTO(
                    project_id=row["project_id"],
                    project_name=row["project_name"],
                    construction_stage=_construction_stage(row["commissioning_stage"] or row["project_stage"]),
                    debugging_status=_debugging_status(row["engineering_status"]),
                ))
            for device in facts.devices:
                device["engineering_properties"] = device_properties[device["device_uuid"]]
            facts.nodes = [
                dict(row) for row in conn.execute(
                    "SELECT node_uid AS uid, node_type AS kind, code, official_name AS name "
                    "FROM rail_infra_node UNION ALL "
                    "SELECT train_uid, 'train', train_no, name FROM rail_infra_train ORDER BY code, uid"
                )
                if row[0] not in facts.deleted_node_uids
            ]
            if "rail_infra_node_layout" in tables:
                layouts = {
                    row["node_uid"]: dict(row)
                    for row in conn.execute("SELECT * FROM rail_infra_node_layout")
                }
                for node in facts.nodes:
                    layout = layouts.get(node["uid"])
                    if layout:
                        node["parent_uid"] = layout["parent_uid"] or ""
                        node["sort_order"] = layout["sort_order"]
                        node["custom"] = bool(layout["custom"])
                        node["name"] = layout["display_name"] or node["name"]
                        node["code"] = layout["display_code"]
                    settings = node_settings.get(node["uid"], {})
                    if node["kind"] == "station":
                        node["engineering_name"] = settings.get("engineering_name") or node["name"]
                        node["formal_name"] = settings.get("formal_name") or ""
                        node["formal_name_source"] = settings.get("formal_name_source") or ""
                        for field in ("operational_status", "status_source", "verified_on", "center_mileage_m", "transfer_lines", "district"):
                            if field in settings:
                                node[field] = settings[field]
                        node["name"] = node["formal_name"] or node["engineering_name"]
                    node["construction_stage"] = _construction_stage(settings.get("construction_stage"))
                    node["debugging_status"] = _debugging_status(settings.get("debugging_status"))
                    node["remark"] = str(settings.get("remark") or "")
            for row in conn.execute(
                f"SELECT l.node_uid AS uid, {fields}, l.engineering_role AS role, l.section_uid "
                f"FROM rail_infra_device_link l JOIN {engineering_source} d ON d.device_uuid = l.device_uuid "
                "UNION ALL "
                f"SELECT a.train_uid, {fields}, 'MR-' || a.position, NULL "
                f"FROM rail_infra_train_mr a JOIN {engineering_source} d ON d.device_uuid = a.device_uuid "
                "WHERE a.active_to IS NULL ORDER BY role, name, device_uuid"
            ):
                values = dict(row)
                uid = values.pop("uid")
                facts.links[uid].append(InfrastructureDeviceDTO(
                    **values, engineering_properties=device_properties[values["device_uuid"]], source="engineering", device_role=normalize_device_role(values["device_type"], vendor=values.get("vendor"), platform=values.get("platform")),
                ))
            for row in conn.execute(
                "SELECT node_uid, name, name_type, source, valid_from, valid_to FROM rail_infra_node_name "
                "ORDER BY name_type, valid_from DESC, name_id"
            ):
                values = dict(row)
                uid = values.pop("node_uid")
                facts.aliases[uid].append(InfrastructureNameDTO(**values))
            for row in conn.execute(
                "SELECT n.node_uid, p.project_id, p.name, p.stage FROM rail_infra_node_project n "
                "JOIN rail_infra_project p ON p.project_id = n.project_id ORDER BY p.stage, p.project_id"
            ):
                values = dict(row)
                uid = values.pop("node_uid")
                facts.projects[uid].append(InfrastructureProjectDTO(**values))
            section_rows = conn.execute(
                f"SELECT s.section_uid, {fields}, s.engineering_role AS role "
                f"FROM rail_infra_device_section s JOIN {engineering_source} d ON d.device_uuid=s.device_uuid"
            ) if "rail_infra_device_section" in tables else []
            for row in section_rows:
                values = dict(row)
                uid = values.pop("section_uid")
                facts.section_links[uid].append(InfrastructureDeviceDTO(
                    **values, engineering_properties=device_properties[values["device_uuid"]], source="engineering", device_role=normalize_device_role(values["device_type"], vendor=values.get("vendor"), platform=values.get("platform"))))
            for row in conn.execute(
                "SELECT a.ac_device_uuid, station.code, station.official_name FROM rail_infra_ac_service a "
                "JOIN rail_infra_node station ON station.node_uid=a.node_uid ORDER BY station.code"
            ):
                facts.device_service_stations[row["ac_device_uuid"]].append(f"{row['code']} {row['official_name']}".strip())
            for row in conn.execute(
                "SELECT l.node_uid AS owner_uid, station.code, station.official_name "
                "FROM rail_infra_device_link l JOIN rail_infra_ac_service a ON a.ac_device_uuid = l.device_uuid "
                "JOIN rail_infra_node station ON station.node_uid = a.node_uid "
                "ORDER BY station.code, station.node_uid"
            ):
                label = f"{row['code']} {row['official_name']}".strip()
                if label not in facts.service_stations[row["owner_uid"]]:
                    facts.service_stations[row["owner_uid"]].append(label)
        return facts

    @staticmethod
    def _organization_initialized(conn) -> bool:
        return conn.execute(
            "SELECT 1 FROM schema_metadata WHERE key=?", (_ORGANIZATION_MARKER,)
        ).fetchone() is not None

    @staticmethod
    def _organization_node_settings(conn) -> dict[str, dict[str, Any]]:
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rail_infra_relation_state'"
        ).fetchone() is None:
            return {}
        settings: dict[str, dict[str, Any]] = {}
        for row in conn.execute(
            "SELECT source_uid, state_json FROM rail_infra_relation_state "
            "WHERE relation_type='organization_node'"
        ):
            try:
                value = json.loads(row["state_json"] or "{}")
            except (TypeError, ValueError):
                value = {}
            if isinstance(value, dict):
                settings[str(row["source_uid"])] = value
        return settings

    @staticmethod
    def _write_node_state(conn, uid: str, values: dict[str, Any]) -> None:
        relation_id = json.dumps(["organization_node", uid], ensure_ascii=False, separators=(",", ":"))
        conn.execute(
            "INSERT INTO rail_infra_relation_state(relation_id,relation_type,source_uid,target_uid,state_json) "
            "VALUES (?, 'organization_node', ?, '', ?) "
            "ON CONFLICT(relation_id) DO UPDATE SET state_json=excluded.state_json",
            (relation_id, uid, json.dumps(values, ensure_ascii=False, sort_keys=True)),
        )

    def base_revision(self) -> str:
        with closing(self.database.connect_readonly()) as conn:
            return self._base_revision(conn)

    def ap_physical_relations(
        self, *, statuses: set[str] | None = None
    ) -> list[dict[str, Any]]:
        """Read the batch-persisted FIT-AP physical organization projection.

        Identity and inventory fields are joined in one read so callers do not
        turn a station page into an N+1 query loop.  ``rail_infra_ap_assignment``
        is intentionally not consulted here; it remains a separate engineering
        ownership projection.
        """
        if not self.database.exists():
            return []
        with closing(self.database.connect_readonly()) as conn:
            required = {
                "rail_infra_relation_state",
                "ap_identity_entities",
                "ac_fit_ap_resources",
                "devices",
            }
            tables = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not required <= tables:
                return []
            raw_states = [
                dict(row)
                for row in conn.execute(
                    "SELECT relation_id, source_uid, target_uid, state_json "
                    "FROM rail_infra_relation_state WHERE relation_type=? "
                    "ORDER BY source_uid",
                    ("ap_physical",),
                )
            ]
            states: list[dict[str, Any]] = []
            entity_ids = []
            target_ids = []
            for row in raw_states:
                try:
                    state = json.loads(str(row.get("state_json") or "{}"))
                except (TypeError, ValueError, json.JSONDecodeError):
                    state = {}
                if not isinstance(state, dict):
                    state = {}
                status = str(state.get("status") or "pending")
                if statuses is not None and status not in statuses:
                    continue
                state["relation_id"] = row["relation_id"]
                state["source_uid"] = row["source_uid"]
                state["target_uid"] = row["target_uid"]
                states.append(state)
                entity_ids.append(str(row["source_uid"]))
                if str(row["target_uid"] or "").strip():
                    target_ids.append(str(row["target_uid"]))
            if not states:
                return []
            entity_ids = sorted(set(entity_ids))
            placeholders = ", ".join("?" for _ in entity_ids)
            entities = {
                str(row["entity_id"]): dict(row)
                for row in conn.execute(
                "SELECT entity_id, identity_status, ac_ap_uuid, ac_device_uuid, effective_ap_name, "
                    "effective_ap_mac_display, effective_ap_mac_key, effective_serial_number "
                    f"FROM ap_identity_entities WHERE entity_id IN ({placeholders})",
                    entity_ids,
                )
            }
            ap_uuids = sorted(
                {
                    str(row.get("ac_ap_uuid") or "")
                    for row in entities.values()
                    if str(row.get("ac_ap_uuid") or "").strip()
                }
            )
            resources: dict[str, dict[str, Any]] = {}
            if ap_uuids:
                ap_placeholders = ", ".join("?" for _ in ap_uuids)
                for row in conn.execute(
                    "SELECT * FROM ac_fit_ap_resources "
                    f"WHERE ap_uuid IN ({ap_placeholders}) ORDER BY id DESC",
                    ap_uuids,
                ):
                    resources.setdefault(str(row["ap_uuid"]), dict(row))
            devices: dict[str, str] = {}
            target_ids = sorted(set(target_ids))
            if target_ids:
                target_placeholders = ", ".join("?" for _ in target_ids)
                devices = {
                    str(row["device_uuid"]): str(row["name"] or "")
                    for row in conn.execute(
                        "SELECT device_uuid, name FROM devices "
                        f"WHERE device_uuid IN ({target_placeholders})",
                        target_ids,
                    )
                }
            output: list[dict[str, Any]] = []
            for state in states:
                entity = entities.get(str(state["source_uid"]), {})
                # A refreshed AP identity index may retire an entity while
                # the durable physical relation state is still present.  A
                # relation without its stable AP identity is not a trustworthy
                # business projection, so fail closed instead of returning a
                # row with blank AP fields.
                if not entity:
                    continue
                if status == "current" and str(entity.get("identity_status") or "").strip().casefold() != "matched":
                    continue
                target_uid = str(state.get("target_uid") or "").strip()
                if status == "current" and (
                    not target_uid or target_uid not in devices
                ):
                    continue
                resource = resources.get(str(entity.get("ac_ap_uuid") or ""), {})
                output.append(
                    {
                        **state,
                        "ap_uuid": str(entity.get("ac_ap_uuid") or ""),
                        "ac_device_uuid": str(entity.get("ac_device_uuid") or ""),
                        "ap_name": str(entity.get("effective_ap_name") or resource.get("ap_name") or ""),
                        "ap_mac": str(entity.get("effective_ap_mac_display") or resource.get("ap_mac") or ""),
                        "serial_number": str(entity.get("effective_serial_number") or resource.get("serial_number") or ""),
                        "model": str(resource.get("model") or ""),
                        "switch_name": devices.get(str(state.get("target_uid") or ""), ""),
                    }
                )
            return output

    def station_device_affiliations(self) -> dict[str, StationDeviceAffiliation]:
        """Project station ownership without mutating legacy device fields.

        Organization links are authoritative once organization initialization has
        completed. Legacy ``devices.station_id`` remains compatibility evidence;
        disagreement is exposed as a conflict instead of choosing either side.
        """

        if not self.database.exists():
            return {}
        with closing(self.database.connect_readonly()) as conn:
            tables = {
                str(row[0])
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            required = {
                "schema_metadata",
                "devices",
                "rail_infra_node",
                "rail_infra_node_layout",
                "rail_infra_device_link",
                "ap_extension_points",
            }
            if not required <= tables or not self._organization_initialized(conn):
                return {}

            station_rows: dict[str, list[tuple[str, str]]] = defaultdict(list)
            for row in conn.execute(
                "SELECT station_id,station_name,raw_payload_json FROM ap_extension_points "
                "WHERE belong_type='__base_station__'"
            ):
                try:
                    payload = json.loads(str(row["raw_payload_json"] or "{}"))
                except (TypeError, ValueError, json.JSONDecodeError):
                    payload = {}
                if not isinstance(payload, dict):
                    continue
                node_uid = str(
                    payload.get("node_uid") or payload.get("station_node_uid") or ""
                ).strip()
                station_id = str(row["station_id"] or "").strip()
                if node_uid and station_id:
                    value = (station_id, str(row["station_name"] or "").strip())
                    if value not in station_rows[node_uid]:
                        station_rows[node_uid].append(value)

            legacy = {
                str(row["device_uuid"]): (
                    str(row["station_id"] or "").strip(),
                    str(row["station"] or "").strip(),
                )
                for row in conn.execute(
                    f"SELECT device_uuid,station_id,station FROM {device_engineering_read_source(conn)}"
                )
            }
            station_rows_by_id: dict[str, set[tuple[str, str]]] = defaultdict(set)
            for values in station_rows.values():
                for station_id, station_name in values:
                    station_rows_by_id[station_id].add((station_id, station_name))
            links: dict[str, list[tuple[str, str]]] = defaultdict(list)
            for row in conn.execute(
                "SELECT l.device_uuid,n.node_uid,"
                "COALESCE(NULLIF(layout.display_name,''),n.official_name) AS node_name "
                "FROM rail_infra_device_link l "
                "JOIN rail_infra_node n ON n.node_uid=l.node_uid "
                "LEFT JOIN rail_infra_node_layout layout USING(node_uid) "
                "WHERE n.node_type IN ('station','depot','parking_yard') "
                "ORDER BY l.device_uuid,n.node_uid"
            ):
                value = (str(row["node_uid"]), str(row["node_name"] or "").strip())
                if value not in links[str(row["device_uuid"])]:
                    links[str(row["device_uuid"])].append(value)

            result: dict[str, StationDeviceAffiliation] = {}
            for device_uuid, nodes in links.items():
                if len(nodes) != 1:
                    result[device_uuid] = StationDeviceAffiliation(
                        device_uuid=device_uuid,
                        status="conflict",
                        reason="MULTIPLE_ORGANIZATION_STATIONS",
                    )
                    continue
                node_uid, node_name = nodes[0]
                stations = station_rows.get(node_uid, [])
                legacy_station_id, legacy_station_name = legacy.get(device_uuid, ("", ""))
                if not stations and legacy_station_id:
                    # A migrated organization link may retain the canonical
                    # node while the base-data payload has an old node UID.
                    # An exact, unique stable station_id is safe evidence;
                    # names remain display-only and never drive the match.
                    stations = list(station_rows_by_id.get(legacy_station_id, ()))
                if len(stations) != 1:
                    result[device_uuid] = StationDeviceAffiliation(
                        device_uuid=device_uuid,
                        node_uid=node_uid,
                        station_name=node_name,
                        status="conflict" if len(stations) > 1 else "unresolved",
                        reason=(
                            "MULTIPLE_STABLE_STATION_IDS"
                            if len(stations) > 1
                            else "STABLE_STATION_ID_MISSING"
                        ),
                    )
                    continue
                station_id, station_name = stations[0]
                if legacy_station_id and legacy_station_id != station_id:
                    result[device_uuid] = StationDeviceAffiliation(
                        device_uuid=device_uuid,
                        node_uid=node_uid,
                        station_name=station_name or node_name,
                        status="conflict",
                        reason="LEGACY_ORGANIZATION_STATION_CONFLICT",
                    )
                    continue
                result[device_uuid] = StationDeviceAffiliation(
                    device_uuid=device_uuid,
                    node_uid=node_uid,
                    station_id=station_id,
                    station_name=station_name or node_name,
                    status="matched",
                )
            return result

    @staticmethod
    def _require_current_schema(conn) -> None:
        row = conn.execute(
            "SELECT value FROM schema_metadata WHERE key='rail_infrastructure_schema_version'"
        ).fetchone()
        if row is None or str(row[0]) != RAIL_INFRASTRUCTURE_SCHEMA_VERSION:
            raise RelationshipError(
                "RELATION_MIGRATION_REQUIRED", "组织删除事务需要先升级局点数据库"
            )

    @staticmethod
    def _base_revision(conn) -> str:
        row = conn.execute(
            "SELECT value FROM schema_metadata WHERE key='base_data_revision'"
        ).fetchone()
        return str(row[0]) if row is not None else "0"

    def initialize_organization(self, site_id: str, stations: dict[str, dict], revision: str) -> None:
        if not self.database.exists():
            raise RelationshipError("RELATION_REFERENCE_MISSING", "局点数据库不存在")
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_current_schema(conn)
            if self._organization_initialized(conn):
                return
            if self._base_revision(conn) != revision:
                raise RelationshipError("BASE_DATA_REVISION_CONFLICT", "工程资料已变化，请刷新后重试")
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"rail_infra_node", "rail_infra_device_link", "rail_infra_train_mr", "device_groups"} <= tables:
                raise RelationshipError("RELATION_MIGRATION_REQUIRED", "局点数据库需要升级")

            centers = {}
            for kind in ("cocc", "bocc"):
                matches = conn.execute(
                    "SELECT node_uid FROM rail_infra_node WHERE node_type=?", (kind,)
                ).fetchall()
                if not matches:
                    uid = uuid4().hex
                    conn.execute(
                        "INSERT INTO rail_infra_node VALUES (?, ?, '', ?)", (uid, kind, kind.upper())
                    )
                    centers[kind.upper()] = uid
                elif len(matches) == 1:
                    centers[kind.upper()] = matches[0]["node_uid"]

            engineering_source = device_engineering_read_source(conn)
            rows = conn.execute(
                f"SELECT {_DEVICE_FIELDS}, d.station_id, COALESCE(g.name, '') AS group_name "
                f"FROM {engineering_source} d LEFT JOIN device_groups g ON g.id=d.group_id AND g.site_id=? "
                "WHERE NOT EXISTS (SELECT 1 FROM rail_infra_device_link l WHERE l.device_uuid=d.device_uuid) "
                "AND NOT EXISTS (SELECT 1 FROM rail_infra_train_mr m WHERE m.device_uuid=d.device_uuid AND m.active_to IS NULL)",
                (site_id,),
            )
            for device in rows:
                role = normalize_device_role(device["device_type"], vendor=device["vendor"])
                if role in {"access_point", "mobile_router"}:
                    continue
                group = device["group_name"].strip().upper()
                uid = centers.get(group)
                if group in {"车站", "车辆段", "停车场"}:
                    station = stations.get(device["station_id"])
                    expected_kinds = (
                        {"station", "depot", "parking_yard"}
                        if group == "车站"
                        else {"车辆段": {"depot"}, "停车场": {"parking_yard"}}[group]
                    )
                    if station is None or station["kind"] not in expected_kinds:
                        continue
                    uid = station["uid"]
                    conn.execute(
                        "INSERT INTO rail_infra_node(node_uid, node_type, code, official_name) "
                        "VALUES (:uid, :kind, :code, :name) ON CONFLICT(node_uid) DO NOTHING",
                        station,
                    )
                if uid:
                    conn.execute(
                        "INSERT INTO rail_infra_device_link(node_uid, device_uuid) VALUES (?, ?)",
                        (uid, device["device_uuid"]),
                    )
            changed = now()
            conn.execute(
                "INSERT INTO schema_metadata(key, value, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (_ORGANIZATION_MARKER, "device_groups", changed, changed),
            )

    @staticmethod
    def _organization_assets(conn, site_id: str) -> list[OrganizationAssetDTO]:
        device_columns = {row["name"] for row in conn.execute("PRAGMA table_info(devices)")}
        serial = (
            "COALESCE(df.serial_number, '')"
            if "device_facts" in {
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            else "''"
        )
        facts_join = "LEFT JOIN device_facts df ON df.device_uuid=d.device_uuid" if "device_facts" in {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        } else ""
        mac = "COALESCE(d.mac_address, '')" if "mac_address" in device_columns else "''"
        links = defaultdict(list)
        properties: dict[str, list[OrganizationEngineeringPropertyDTO]] = defaultdict(list)
        for row in conn.execute(
            "SELECT device_uuid, node_uid FROM rail_infra_device_link "
            "UNION SELECT device_uuid, train_uid FROM rail_infra_train_mr WHERE active_to IS NULL "
            "ORDER BY device_uuid, node_uid"
        ):
            links[row["device_uuid"]].append(row["node_uid"])
        for row in conn.execute(
            "SELECT dp.device_uuid, dp.project_id, p.name AS project_name, "
            "dp.commissioning_stage, dp.engineering_status, p.stage AS project_stage "
            "FROM rail_infra_device_project dp JOIN rail_infra_project p USING(project_id) "
            "ORDER BY dp.device_uuid, p.stage, p.name, dp.project_id"
        ):
            properties[row["device_uuid"]].append(OrganizationEngineeringPropertyDTO(
                project_id=row["project_id"], project_name=row["project_name"],
                construction_stage=_construction_stage(row["commissioning_stage"] or row["project_stage"]),
                debugging_status=_debugging_status(row["engineering_status"]),
            ))
        return [
            OrganizationAssetDTO(
                **dict(row), node_uids=links[row["device_uuid"]],
                project_ids=[item.project_id for item in properties[row["device_uuid"]]],
                engineering_properties=properties[row["device_uuid"]],
            )
            for row in conn.execute(
                "SELECT d.device_uuid, d.name, COALESCE(d.primary_address, '') AS address, "
                f"{mac} AS mac, {serial} AS serial, "
                "COALESCE(d.device_type, '') AS device_type, COALESCE(g.name, '') AS group_name, "
                f"d.project_phase AS legacy_project_phase, d.work_scope_status AS legacy_work_scope_status, "
                f"COALESCE(d.debugging_status, 'unspecified') AS legacy_debugging_status FROM {device_engineering_read_source(conn)} d "
                f"{facts_join} LEFT JOIN device_groups g ON g.id=d.group_id AND g.site_id=? ORDER BY d.name, d.device_uuid",
                (site_id,),
            )
        ]

    def organization_catalog(self, site_id: str) -> OrganizationCatalogDTO:
        with closing(self.database.connect_readonly()) as conn, conn:
            conn.execute("BEGIN")
            if not self._organization_initialized(conn):
                raise RelationshipError("ORGANIZATION_NOT_INITIALIZED", "请先初始化组织结构")
            projects = [
                InfrastructureProjectDTO(**dict(row)) for row in conn.execute(
                    "SELECT project_id, name, stage FROM rail_infra_project ORDER BY stage, name"
                )
            ]
            return OrganizationCatalogDTO(
                revision=self._base_revision(conn), projects=projects, devices=self._organization_assets(conn, site_id)
            )

    def ap_assignments(
        self,
        *,
        section_names: dict[str, str] | None = None,
    ) -> dict[str, ApEngineeringAssignmentDTO]:
        section_names = section_names or {}
        with closing(self.database.connect_readonly()) as conn:
            if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rail_infra_ap_assignment'"
            ).fetchone():
                return {}
            rows = conn.execute(
                "SELECT a.*, COALESCE(NULLIF(l.display_name,''),n.official_name) AS station_name "
                "FROM rail_infra_ap_assignment a JOIN rail_infra_node n ON n.node_uid=a.station_uid "
                "LEFT JOIN rail_infra_node_layout l USING(node_uid) "
                "WHERE a.area_type <> 'unspecified'"
            )
            return {
                row["ap_identity_entity_id"]: ApEngineeringAssignmentDTO(
                    ap_identity_entity_id=row["ap_identity_entity_id"],
                    station_uid=row["station_uid"],
                    station_name=row["station_name"],
                    direction=row["direction"],
                    section_uid=row["section_uid"],
                    section_name=section_names.get(row["section_uid"], row["section_uid"]),
                    area_type=row["area_type"],
                    updated_at=row["updated_at"],
                )
                for row in rows
            }

    def change_ap_assignments(
        self,
        site_id: str,
        request: ApAssignmentBatchRequest,
        *,
        station_name: str,
        valid_sections: dict[str, tuple[str, str, str]],
        preview: bool,
    ) -> ApAssignmentBatchResultDTO:
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_current_schema(conn)
            if self._base_revision(conn) != request.revision:
                raise RelationshipError("BASE_DATA_REVISION_CONFLICT", "AP 工程归属已变化，请刷新后重试")
            station = conn.execute(
                "SELECT node_type FROM rail_infra_node WHERE node_uid=?", (request.station_uid,)
            ).fetchone()
            if station is None or station["node_type"] != "station":
                raise RelationshipError("RELATION_REFERENCE_MISSING", "所属正线车站不存在")

            section_name = ""
            section_role = "unknown"
            if request.area_type == "unspecified":
                if request.section_uid or request.direction != "unspecified":
                    raise RelationshipError("RELATION_INVALID", "未归属 AP 不应设置方向或区间")
            else:
                section = valid_sections.get(request.section_uid)
                if section is None:
                    raise RelationshipError("RELATION_REFERENCE_MISSING", "只能选择该站已配置的正式区间")
                section_name, section_role, section_area_type = section
                if request.area_type == "section":
                    if section_area_type != "section":
                        raise RelationshipError("RELATION_INVALID", "所选区间不是正线区间")
                    if request.direction not in {"up", "down"}:
                        raise RelationshipError("RELATION_INVALID", "正线区间必须选择上行或下行")
                    expected_role = "increasing" if request.direction == "up" else "decreasing"
                    if section_role not in {expected_role, "unknown"}:
                        raise RelationshipError("RELATION_INVALID", "所选区间与方向配置不一致")
                elif section_area_type != request.area_type:
                    raise RelationshipError("RELATION_INVALID", "所选工程区域与区域类型不一致")
                elif request.direction != "not_applicable":
                    raise RelationshipError("RELATION_INVALID", "特殊工程区域的方向必须为不适用")

            unique_ids = list(dict.fromkeys(value.strip() for value in request.ap_identity_entity_ids if value.strip()))
            if not unique_ids:
                raise RelationshipError("RELATION_INVALID", "没有可维护的 AP 身份")
            placeholders = ",".join("?" for _ in unique_ids)
            identities = {
                row["entity_id"]: row["identity_status"]
                for row in conn.execute(
                    f"SELECT entity_id, identity_status FROM ap_identity_entities WHERE entity_id IN ({placeholders})",
                    unique_ids,
                )
            }
            failures = []
            valid_ids = []
            for entity_id in unique_ids:
                status = identities.get(entity_id)
                if status != "matched":
                    failures.append(OrganizationBatchFailureDTO(
                        device_uuid=entity_id,
                        code="AP_IDENTITY_UNCONFIRMED",
                        message="AP 身份未确认，不能写入工程归属",
                    ))
                else:
                    valid_ids.append(entity_id)

            existing_rows = {
                row["ap_identity_entity_id"]: dict(row)
                for row in conn.execute(
                    f"SELECT * FROM rail_infra_ap_assignment WHERE ap_identity_entity_id IN ({placeholders})",
                    unique_ids,
                )
            }
            changed_at = now()
            changes: list[ApAssignmentChangeDTO] = []
            for entity_id in valid_ids:
                before_row = existing_rows.get(entity_id)
                before = None if before_row is None else ApEngineeringAssignmentDTO(
                    ap_identity_entity_id=entity_id,
                    station_uid=before_row["station_uid"],
                    direction=before_row["direction"],
                    section_uid=before_row["section_uid"],
                    area_type=before_row["area_type"],
                    updated_at=before_row["updated_at"],
                )
                if request.area_type == "unspecified":
                    if before is None:
                        continue
                    after = None
                else:
                    if before_row is not None and all((
                        before_row["station_uid"] == request.station_uid,
                        before_row["direction"] == request.direction,
                        before_row["section_uid"] == request.section_uid,
                        before_row["area_type"] == request.area_type,
                    )):
                        continue
                    after = ApEngineeringAssignmentDTO(
                        ap_identity_entity_id=entity_id,
                        station_uid=request.station_uid,
                        station_name=station_name,
                        direction=request.direction,
                        section_uid=request.section_uid,
                        section_name=section_name,
                        area_type=request.area_type,
                        updated_at=changed_at,
                    )
                changes.append(ApAssignmentChangeDTO(before=before, after=after))
                if preview:
                    continue
                relation_id = json.dumps(["ap_engineering_assignment", entity_id], ensure_ascii=False, separators=(",", ":"))
                before_json = before.model_dump_json() if before else "{}"
                after_json = after.model_dump_json() if after else "{}"
                event_id = uuid4().hex
                if after is None:
                    conn.execute(
                        "DELETE FROM rail_infra_ap_assignment WHERE ap_identity_entity_id=?",
                        (entity_id,),
                    )
                    action = "terminate"
                    target_uid = before.station_uid if before else request.station_uid
                    reason = "AP 工程归属解除"
                else:
                    conn.execute(
                        "INSERT INTO rail_infra_ap_assignment "
                        "(ap_identity_entity_id,station_uid,direction,section_uid,area_type,updated_by,updated_at) "
                        "VALUES (?,?,?,?,?,'organization',?) ON CONFLICT(ap_identity_entity_id) DO UPDATE SET "
                        "station_uid=excluded.station_uid,direction=excluded.direction,section_uid=excluded.section_uid,"
                        "area_type=excluded.area_type,updated_by=excluded.updated_by,updated_at=excluded.updated_at",
                        (entity_id, request.station_uid, request.direction, request.section_uid, request.area_type, changed_at),
                    )
                    action = "create" if before is None else "update"
                    target_uid = request.station_uid
                    reason = "AP 工程归属变更"
                conn.execute(
                    "INSERT INTO rail_infra_relation_history "
                    "(event_id,relation_type,relation_id,action,source_uid,target_uid,before_json,after_json,actor,reason,changed_at,revision) "
                    "VALUES (?, 'ap_engineering_assignment', ?, ?, ?, ?, ?, ?, 'organization', ?, ?, ?)",
                    (event_id, relation_id, action, entity_id, target_uid,
                     before_json, after_json, reason, changed_at, request.revision),
                )
                if after is None:
                    conn.execute("DELETE FROM rail_infra_relation_state WHERE relation_id=?", (relation_id,))
                else:
                    conn.execute(
                        "INSERT INTO rail_infra_relation_state(relation_id,relation_type,source_uid,target_uid,state_json) "
                        "VALUES (?, 'ap_engineering_assignment', ?, ?, ?) ON CONFLICT(relation_id) DO UPDATE SET "
                        "target_uid=excluded.target_uid,state_json=excluded.state_json",
                        (relation_id, entity_id, request.station_uid, after_json),
                    )
                conn.execute(
                    "INSERT INTO rail_infra_relation_audit(audit_id,event_id,site_id,operation,payload_json,response_json,created_at) "
                    "VALUES (?, ?, ?, 'ap_engineering_assignment', ?, ?, ?)",
                    (uuid4().hex, event_id, site_id, request.model_dump_json(), after_json, changed_at),
                )
            revision = request.revision if preview else self._base_revision(conn)
            return ApAssignmentBatchResultDTO(revision=revision, changes=changes, failures=failures)

    def save_organization_node(self, site_id: str, request: OrganizationNodeRequest) -> str:
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_current_schema(conn)
            if not self._organization_initialized(conn) or self._base_revision(conn) != request.revision:
                raise RelationshipError("BASE_DATA_REVISION_CONFLICT", "设备或组织已变化，请刷新")
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rail_infra_relation_audit'"
            ).fetchone() is None:
                raise RelationshipError("RELATION_MIGRATION_REQUIRED", "组织历史记录需要局点数据库升级")
            if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rail_infra_node_layout'"
            ).fetchone():
                raise RelationshipError("RELATION_MIGRATION_REQUIRED", "组织层级需要局点数据库升级")
            nodes = {
                row["node_uid"]: dict(row) for row in conn.execute(
                    "SELECT n.*, l.parent_uid, l.display_name, l.display_code, l.sort_order, l.custom "
                    "FROM rail_infra_node n LEFT JOIN rail_infra_node_layout l USING(node_uid)"
                )
            }
            settings = self._organization_node_settings(conn)
            nodes = {
                uid: values for uid, values in nodes.items()
                if settings.get(uid, {}).get("lifecycle_state") != "deleted"
            }
            before = nodes.get(request.node_uid)
            name = request.name.strip()
            name_fields = {}
            if request.kind == "station":
                previous = settings.get(request.node_uid, {})
                legacy = (before["display_name"] or before["official_name"]) if before else name
                engineering = previous.get("engineering_name") or legacy
                formal = previous.get("formal_name", "")
                source = previous.get("formal_name_source", "")
                if request.engineering_name is not None:
                    engineering = request.engineering_name.strip()
                elif name and request.formal_name is None and name != (formal or engineering):
                    if formal:
                        raise RelationshipError("RELATION_INVALID", "请使用独立站名字段修改已核实的车站")
                    engineering = name
                if request.formal_name is not None:
                    formal = request.formal_name.strip()
                if request.formal_name_source is not None:
                    source = request.formal_name_source.strip()
                if not engineering or (formal and not source):
                    raise RelationshipError("RELATION_INVALID", "请填写工程名称及正式站名的核实来源")
                name = formal or engineering
                name_fields = dict(engineering_name=engineering, formal_name=formal, formal_name_source=source)
            if not name or (request.node_uid and not before):
                raise RelationshipError("RELATION_INVALID", "组织名称或节点无效")
            if before and before["node_type"] != request.kind:
                raise RelationshipError("RELATION_INVALID", "既有节点的组织类型不可修改")
            uid = request.node_uid or uuid4().hex
            parent = request.parent_uid if not before or "parent_uid" in request.model_fields_set else before["parent_uid"]
            parent_uid = parent
            visited = {uid}
            while parent:
                ancestor = nodes.get(parent)
                if parent in visited or not ancestor:
                    raise RelationshipError("RELATION_INVALID", "上级组织不存在或形成循环")
                visited.add(parent)
                parent = ancestor["parent_uid"]

            changed_at = now()
            if before is None:
                conn.execute(
                    "INSERT INTO rail_infra_node VALUES (?, ?, '', ?)", (uid, request.kind, name)
                )
            else:
                previous_name = before["display_name"] or before["official_name"]
                if previous_name != name:
                    conn.execute(
                        "INSERT INTO rail_infra_node_name(name_id,node_uid,name,name_type,source,valid_to) "
                        "VALUES (?, ?, ?, 'historical', 'organization', ?)",
                        (uuid4().hex, uid, previous_name, changed_at),
                    )
            conn.execute(
                "INSERT INTO rail_infra_node_layout VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(node_uid) DO UPDATE SET parent_uid=excluded.parent_uid, "
                "display_name=excluded.display_name, display_code=excluded.display_code, sort_order=excluded.sort_order",
                (uid, parent_uid or None, name,
                 request.code.strip() if not before or "code" in request.model_fields_set else before["display_code"] or before["code"],
                 request.sort_order if not before or "sort_order" in request.model_fields_set else before["sort_order"] or 0,
                 int(not before)),
            )
            before_state = settings.get(uid, {})
            if request.historical_names:
                if request.kind != "station" or any(len(alias.strip()) > 120 for alias in request.historical_names):
                    raise RelationshipError("RELATION_INVALID", "历史站名需属于正线车站且不超过 120 个字符")
                existing = {row[0] for row in conn.execute(
                    "SELECT name FROM rail_infra_node_name WHERE node_uid=?", (uid,)
                )}
                for alias in dict.fromkeys(name.strip() for name in request.historical_names):
                    if alias and alias not in existing:
                        conn.execute(
                            "INSERT INTO rail_infra_node_name(name_id,node_uid,name,name_type,source,valid_to) "
                            "VALUES (?, ?, ?, 'historical', 'organization', ?)",
                            (uuid4().hex, uid, alias, changed_at),
                        )
            if before and name_fields:
                old_engineering = before_state.get("engineering_name") or legacy
                if old_engineering != name_fields["engineering_name"] and (old_engineering != previous_name or previous_name == name):
                    conn.execute(
                        "INSERT INTO rail_infra_node_name(name_id,node_uid,name,name_type,source,valid_to) "
                        "VALUES (?, ?, ?, 'historical', 'organization', ?)",
                        (uuid4().hex, uid, old_engineering, changed_at),
                    )
            after_state = {
                **before_state,
                **name_fields,
                **{field: getattr(request, field).strip() for field in ("construction_stage", "debugging_status", "remark")
                   if field in request.model_fields_set or field not in before_state},
                "lifecycle_state": "active",
                "merged_into": "",
            }
            self._write_node_state(conn, uid, after_state)
            relation_id = json.dumps(["organization_node", uid], ensure_ascii=False, separators=(",", ":"))
            conn.execute(
                "INSERT INTO rail_infra_relation_history "
                "(event_id,relation_type,relation_id,action,source_uid,target_uid,before_json,after_json,"
                "actor,reason,changed_at,revision) VALUES (?, 'organization_node', ?, ?, ?, '', ?, ?, "
                "'organization', '组织节点属性变更', ?, ?)",
                (
                    uuid4().hex, relation_id, "create" if before is None else "update", uid,
                    json.dumps({"node": before, "settings": before_state}, ensure_ascii=False, default=str),
                    json.dumps({"node": request.model_dump(), "settings": after_state}, ensure_ascii=False),
                    changed_at, request.revision,
                ),
            )
            conn.execute(
                "INSERT INTO rail_infra_relation_audit(audit_id,site_id,operation,payload_json,created_at) "
                "VALUES (?, ?, 'organization_node', ?, ?)",
                (uuid4().hex, site_id, json.dumps({"before": before, "after": request.model_dump(), "uid": uid}), changed_at),
            )
            return uid

    def organization_node_preflight(self, node_uid: str) -> OrganizationNodePreflightDTO:
        with closing(self.database.connect_readonly()) as conn, conn:
            conn.execute("BEGIN")
            return self._organization_node_preflight(conn, node_uid)

    @staticmethod
    def _organization_node_identity(conn, node_uid: str) -> _OrganizationNodeIdentity:
        rail = conn.execute(
            "SELECT n.node_uid,n.node_type,n.code,"
            "COALESCE(NULLIF(l.display_name,''),n.official_name) AS name "
            "FROM rail_infra_node n LEFT JOIN rail_infra_node_layout l USING(node_uid) "
            "WHERE n.node_uid=?",
            (node_uid,),
        ).fetchone()
        matches: list[dict[str, Any]] = []
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ap_extension_points'"
        ).fetchone():
            for row in conn.execute(
                "SELECT station_id,station_name,raw_payload_json FROM ap_extension_points "
                "WHERE belong_type='__base_station__'"
            ):
                try:
                    payload = json.loads(str(row["raw_payload_json"] or "{}"))
                except (TypeError, ValueError, json.JSONDecodeError):
                    payload = {}
                if not isinstance(payload, dict):
                    continue
                stable_uid = str(
                    payload.get("node_uid") or payload.get("station_node_uid") or ""
                ).strip()
                if stable_uid != node_uid:
                    continue
                matches.append({
                    "station_id": str(row["station_id"] or "").strip(),
                    "station_name": str(row["station_name"] or "").strip(),
                    "payload": payload,
                })
        if rail is None and not matches:
            raise RelationshipError("RELATION_REFERENCE_MISSING", "组织节点不存在或已删除")
        identity_conflict = ""
        if len(matches) > 1:
            identity_conflict = "同一组织节点对应多个基础资料 station_id"
        station = matches[0] if matches else None
        payload = station["payload"] if station else {}
        station_kind = {
            "station": "station",
            "depot": "depot",
            "parking_lot": "parking_yard",
            "parking_yard": "parking_yard",
        }.get(str(payload.get("node_type") or "station"), "station")
        if rail is not None and station and str(rail["node_type"]) != station_kind:
            identity_conflict = "组织节点类型与基础资料节点类型不一致"
        return _OrganizationNodeIdentity(
            node_uid=node_uid,
            node_type=str(rail["node_type"]) if rail is not None else station_kind,
            code=(
                str(
                    rail["code"]
                    or payload.get("code")
                    or payload.get("source_order_text")
                    or ""
                )
                if rail is not None
                else str(payload.get("code") or payload.get("source_order_text") or "")
            ),
            name=(
                str(rail["name"] or "")
                if rail is not None
                else str(station["station_name"] or "")
            ),
            rail_exists=rail is not None,
            station_id=str(station["station_id"] or "") if station else "",
            station_name=str(station["station_name"] or "") if station else "",
            source_kind=str(payload.get("source_kind") or "") if station else "",
            is_line_terminal=bool(payload.get("is_line_terminal")) if station else False,
            identity_conflict=identity_conflict,
        )

    def _organization_node_preflight(self, conn, node_uid: str) -> OrganizationNodePreflightDTO:
        settings = self._organization_node_settings(conn)
        if settings.get(node_uid, {}).get("lifecycle_state") == "deleted":
            raise RelationshipError("RELATION_REFERENCE_MISSING", "组织节点不存在或已删除")
        node = self._organization_node_identity(conn, node_uid)
        dependencies: list[OrganizationNodeDependencyDTO] = []

        def add(
            kind: str,
            label: str,
            values: list[str],
            details: list[OrganizationNodeDependencyItemDTO] | None = None,
            *,
            count: int | None = None,
        ) -> None:
            actual_count = len(values) if count is None else count
            if actual_count:
                dependencies.append(OrganizationNodeDependencyDTO(
                    kind=kind,
                    label=label,
                    count=actual_count,
                    items=values[:50],
                    details=(details or [])[:50],
                ))

        child_rows = list(conn.execute(
                "SELECT n.node_uid,COALESCE(NULLIF(l.display_name,''),n.official_name) "
                "FROM rail_infra_node_layout l JOIN rail_infra_node n USING(node_uid) "
                "WHERE l.parent_uid=? ORDER BY l.sort_order,n.official_name", (node_uid,)
            ))
        child_rows = [row for row in child_rows if settings.get(str(row[0]), {}).get("lifecycle_state") != "deleted"]
        add(
            "children",
            "下级组织",
            [str(row[1]) for row in child_rows],
            [OrganizationNodeDependencyItemDTO(item_id=str(row[0]), label=str(row[1]), source="rail_infra_node_layout") for row in child_rows],
        )
        linked_devices = list(conn.execute(
                "SELECT d.device_uuid,d.name FROM rail_infra_device_link l JOIN devices d USING(device_uuid) "
                "WHERE l.node_uid=? ORDER BY d.name,d.device_uuid", (node_uid,)
            ))
        add(
            "devices",
            "工程关联设备",
            [str(row["name"]) for row in linked_devices],
            [self._device_dependency(row, "rail_infra_device_link") for row in linked_devices],
        )
        station_devices = []
        if node.station_id:
            station_devices = list(conn.execute(
                f"SELECT device_uuid,name FROM {device_engineering_read_source(conn)} WHERE station_id=? ORDER BY name,device_uuid",
                (node.station_id,),
            ))
        add(
            "device_station_field",
            "设备站点字段",
            [str(row["name"]) for row in station_devices],
            [self._device_dependency(row, "device_station_field") for row in station_devices],
        )
        add("projects", "建设项目", [
            str(row[0]) for row in conn.execute(
                "SELECT p.name FROM rail_infra_node_project np JOIN rail_infra_project p USING(project_id) "
                "WHERE np.node_uid=? ORDER BY p.name,p.project_id", (node_uid,)
            )
        ])
        add("ac_services", "AC 服务关系", [
            str(row[0]) for row in conn.execute(
                "SELECT d.name FROM rail_infra_ac_service s JOIN devices d ON d.device_uuid=s.ac_device_uuid "
                "WHERE s.node_uid=? ORDER BY d.name,d.device_uuid", (node_uid,)
            )
        ])

        if node.station_id:
            summary = RailTransitBaseDataRepository._station_reference_summary(
                conn, node.station_name or node.name, station_id=node.station_id
            )
            for key, label in (
                ("section_start_count", "区间起点引用"),
                ("section_end_count", "区间终点引用"),
                ("ap_count", "轨旁 AP 引用"),
                ("plan_count", "轨旁 AP 规划引用"),
            ):
                count = int(summary.get(key) or 0)
                if count:
                    add(key, label, [f"{count} 项"], count=count)

        known = {
            ("rail_infra_node_layout", "parent_uid"),
            ("rail_infra_device_link", "node_uid"),
            ("rail_infra_node_project", "node_uid"),
            ("rail_infra_ac_service", "node_uid"),
            ("rail_infra_node_layout", "node_uid"),
            ("rail_infra_node_name", "node_uid"),
        }
        unknown: list[str] = []
        if node.identity_conflict:
            unknown.append(node.identity_conflict)
        for table_row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            table = str(table_row[0])
            quoted_table = '"' + table.replace('"', '""') + '"'
            for fk in conn.execute(f"PRAGMA foreign_key_list({quoted_table})"):
                if str(fk[2]) != "rail_infra_node":
                    continue
                column = str(fk[3])
                if (table, column) in known:
                    continue
                quoted_column = '"' + column.replace('"', '""') + '"'
                count = int(conn.execute(
                    f"SELECT COUNT(*) FROM {quoted_table} WHERE {quoted_column}=?", (node_uid,)
                ).fetchone()[0])
                if count:
                    unknown.append(f"{table}.{column}（{count}）")
        add("unknown", "未知引用来源", unknown)
        if node.is_line_terminal:
            add("line_terminal", "线路端点保护", ["请先调整线路端点与延伸区间"])
        blocked = bool(unknown or node.is_line_terminal)
        status = "BLOCKED" if blocked else "REQUIRES_MERGE" if dependencies else "CAN_DELETE"
        return OrganizationNodePreflightDTO(
            node_uid=node_uid,
            node_name=node.name,
            node_code=node.code,
            node_type=node.node_type,
            station_id=node.station_id,
            source_kind=node.source_kind,
            revision=self._base_revision(conn),
            status=status,
            can_delete=status == "CAN_DELETE",
            dependencies=dependencies,
        )

    @staticmethod
    def _device_dependency(row, source: str) -> OrganizationNodeDependencyItemDTO:
        device_uuid = str(row["device_uuid"])
        device_name = str(row["name"] or device_uuid)
        return OrganizationNodeDependencyItemDTO(
            item_id=device_uuid,
            label=device_name,
            source=source,
            device_uuid=device_uuid,
            device_name=device_name,
            archive_path=f"/devices/{device_uuid}",
        )

    def delete_organization_node(
        self, site_id: str, node_uid: str, request: OrganizationNodeOperationRequest,
    ) -> OrganizationNodeOperationResultDTO:
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_current_schema(conn)
            if self._base_revision(conn) != request.revision:
                raise RelationshipError("BASE_DATA_REVISION_CONFLICT", "组织已变化，请重新执行删除预检")
            preview = self._organization_node_preflight(conn, node_uid)
            if not request.explicit_confirmation:
                raise RelationshipError("EXPLICIT_CONFIRMATION_REQUIRED", "请确认删除预检结果")
            if not preview.can_delete:
                raise RelationshipError(preview.status, "节点仍有依赖，请先调整归属或合并节点")
            changed_at = now()
            before = self._organization_node_settings(conn).get(node_uid, {})
            identity = self._organization_node_identity(conn, node_uid)
            after = {
                **before,
                "lifecycle_state": "deleted",
                "merged_into": "",
                "node_snapshot": self._node_snapshot(identity),
            }
            self._write_node_state(conn, node_uid, after)
            self._record_node_operation(
                conn, site_id, node_uid, "", "terminate", "organization_node_delete",
                before, after, changed_at, request.revision,
            )
            self._delete_base_station(conn, identity)
            self._delete_rail_node(conn, identity)
            return OrganizationNodeOperationResultDTO(
                node_uid=node_uid, revision=self._base_revision(conn), status="DELETED"
            )

    def merge_organization_node(
        self, site_id: str, node_uid: str, request: OrganizationNodeOperationRequest,
    ) -> OrganizationNodeOperationResultDTO:
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_current_schema(conn)
            if self._base_revision(conn) != request.revision:
                raise RelationshipError("BASE_DATA_REVISION_CONFLICT", "组织已变化，请重新执行合并预检")
            if not request.explicit_confirmation or not request.target_uid or request.target_uid == node_uid:
                raise RelationshipError("RELATION_INVALID", "请选择不同的目标节点并确认合并")
            settings = self._organization_node_settings(conn)
            if (
                settings.get(node_uid, {}).get("lifecycle_state") == "deleted"
                or settings.get(request.target_uid, {}).get("lifecycle_state") == "deleted"
            ):
                raise RelationshipError("RELATION_REFERENCE_MISSING", "源节点或目标节点不可用")
            preview = self._organization_node_preflight(conn, node_uid)
            if preview.status == "BLOCKED":
                raise RelationshipError("BLOCKED", "节点存在未知依赖或端点保护，不能合并")
            source = self._organization_node_identity(conn, node_uid)
            target = self._organization_node_identity(conn, request.target_uid)
            if source.node_type != target.node_type:
                raise RelationshipError("RELATION_INVALID", "仅允许合并相同类型的组织节点")
            if source.station_id and not target.station_id:
                raise RelationshipError("RELATION_INVALID", "基础资料节点只能合并到同类型正式工程节点")
            parent = request.target_uid
            while parent:
                if parent == node_uid:
                    raise RelationshipError("RELATION_INVALID", "目标节点位于源节点下级，不能形成循环")
                row = conn.execute(
                    "SELECT parent_uid FROM rail_infra_node_layout WHERE node_uid=?", (parent,)
                ).fetchone()
                parent = str(row[0] or "") if row else ""

            self._materialize_rail_node(conn, target)
            source_station_devices = []
            if source.station_id:
                source_station_devices = list(conn.execute(
                    f"SELECT device_uuid,device_type,device_vendor FROM {device_engineering_read_source(conn)} WHERE station_id=?",
                    (source.station_id,),
                ))
            if source.station_id:
                try:
                    RailTransitBaseDataRepository._migrate_station_name_references(
                        conn,
                        source.station_name or source.name,
                        target.station_name or target.name,
                        source_station_id=source.station_id,
                        target_station_id=target.station_id,
                    )
                    RailTransitBaseDataRepository._migrate_section_node_uids(
                        conn,
                        source_uids=[source.node_uid],
                        target_uid=target.node_uid,
                    )
                    RailTransitBaseDataRepository._assert_no_section_self_loops(conn)
                except RailTransitBaseDataConstraintError as exc:
                    raise RelationshipError("RELATION_CONFLICT", str(exc)) from exc
            conn.execute(
                "INSERT OR IGNORE INTO rail_infra_device_link(node_uid,device_uuid,engineering_role,section_uid) "
                "SELECT ?,device_uuid,engineering_role,section_uid FROM rail_infra_device_link WHERE node_uid=?",
                (request.target_uid, node_uid),
            )
            conn.execute("DELETE FROM rail_infra_device_link WHERE node_uid=?", (node_uid,))
            for device in source_station_devices:
                role = normalize_device_role(
                    device["device_type"], vendor=device["device_vendor"]
                )
                if role in {"access_point", "mobile_router"} or conn.execute(
                    "SELECT 1 FROM rail_infra_device_link WHERE device_uuid=?",
                    (device["device_uuid"],),
                ).fetchone():
                    continue
                conn.execute(
                    "INSERT INTO rail_infra_device_link(node_uid,device_uuid) VALUES (?,?)",
                    (target.node_uid, device["device_uuid"]),
                )
            conn.execute(
                "INSERT OR IGNORE INTO rail_infra_node_project(node_uid,project_id) "
                "SELECT ?,project_id FROM rail_infra_node_project WHERE node_uid=?",
                (request.target_uid, node_uid),
            )
            conn.execute("DELETE FROM rail_infra_node_project WHERE node_uid=?", (node_uid,))
            conn.execute(
                "INSERT OR IGNORE INTO rail_infra_ac_service(ac_device_uuid,node_uid) "
                "SELECT ac_device_uuid,? FROM rail_infra_ac_service WHERE node_uid=?",
                (request.target_uid, node_uid),
            )
            conn.execute("DELETE FROM rail_infra_ac_service WHERE node_uid=?", (node_uid,))
            conn.execute(
                "UPDATE rail_infra_node_layout SET parent_uid=? WHERE parent_uid=?",
                (request.target_uid, node_uid),
            )
            changed_at = now()
            before = settings.get(node_uid, {})
            after = {
                **before,
                "lifecycle_state": "deleted",
                "merged_into": request.target_uid,
                "node_snapshot": self._node_snapshot(source),
            }
            self._write_node_state(conn, node_uid, after)
            self._record_node_operation(
                conn, site_id, node_uid, request.target_uid, "replace", "organization_node_merge",
                before, after, changed_at, request.revision,
            )
            self._delete_base_station(conn, source)
            self._delete_rail_node(conn, source)
            return OrganizationNodeOperationResultDTO(
                node_uid=node_uid, target_uid=request.target_uid,
                revision=self._base_revision(conn), status="MERGED",
            )

    def reassign_organization_devices(
        self,
        site_id: str,
        node_uid: str,
        request: OrganizationDeviceReassignmentRequest,
    ) -> OrganizationDeviceReassignmentResultDTO:
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_current_schema(conn)
            if self._base_revision(conn) != request.revision:
                raise RelationshipError(
                    "BASE_DATA_REVISION_CONFLICT", "组织已变化，请重新执行删除预检"
                )
            if not request.explicit_confirmation or request.target_uid == node_uid:
                raise RelationshipError("EXPLICIT_CONFIRMATION_REQUIRED", "请选择目标节点并确认调整")
            source = self._organization_node_identity(conn, node_uid)
            target = self._organization_node_identity(conn, request.target_uid)
            if source.node_type != target.node_type or not source.station_id or not target.station_id:
                raise RelationshipError("RELATION_INVALID", "设备站点字段只能调整到同类型正式工程节点")
            self._materialize_rail_node(conn, target)
            moved = 0
            changed_at = now()
            for device_uuid in dict.fromkeys(request.device_uuids):
                row = conn.execute(
                    f"SELECT device_uuid,name,station_id,station FROM {device_engineering_read_source(conn)} WHERE device_uuid=?",
                    (device_uuid,),
                ).fetchone()
                if row is None or str(row["station_id"] or "") != source.station_id:
                    raise RelationshipError(
                        "RELATION_CONFLICT", "设备站点归属已变化，请重新执行删除预检"
                    )
                save_device_engineering(
                    conn, device_uuid, site_id, station_id=target.station_id,
                    station_name=target.station_name or target.name,
                )
                conn.execute(
                    "DELETE FROM rail_infra_device_link WHERE node_uid=? AND device_uuid=?",
                    (source.node_uid, device_uuid),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO rail_infra_device_link(node_uid,device_uuid) VALUES (?,?)",
                    (target.node_uid, device_uuid),
                )
                self._record_device_reassignment(
                    conn,
                    site_id,
                    device_uuid,
                    str(row["name"] or device_uuid),
                    source,
                    target,
                    changed_at,
                    request.revision,
                )
                moved += 1
            preflight = self._organization_node_preflight(conn, node_uid)
            return OrganizationDeviceReassignmentResultDTO(
                revision=self._base_revision(conn), moved_count=moved, preflight=preflight
            )

    @staticmethod
    def _node_snapshot(node: _OrganizationNodeIdentity) -> dict[str, Any]:
        return {
            "node_uid": node.node_uid,
            "node_type": node.node_type,
            "code": node.code,
            "name": node.name,
            "station_id": node.station_id,
            "station_name": node.station_name,
            "source_kind": node.source_kind,
        }

    @staticmethod
    def _materialize_rail_node(conn, node: _OrganizationNodeIdentity) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO rail_infra_node(node_uid,node_type,code,official_name) "
            "VALUES (?,?,?,?)",
            (node.node_uid, node.node_type, node.code, node.name),
        )

    @staticmethod
    def _delete_base_station(conn, node: _OrganizationNodeIdentity) -> None:
        if not node.station_id:
            return
        conn.execute(
            "DELETE FROM ap_extension_points WHERE belong_type='__base_station__' AND station_id=?",
            (node.station_id,),
        )

    @staticmethod
    def _delete_rail_node(conn, node: _OrganizationNodeIdentity) -> None:
        if not node.rail_exists:
            return
        conn.execute("DELETE FROM rail_infra_node_name WHERE node_uid=?", (node.node_uid,))
        conn.execute("DELETE FROM rail_infra_node_project WHERE node_uid=?", (node.node_uid,))
        conn.execute("DELETE FROM rail_infra_device_link WHERE node_uid=?", (node.node_uid,))
        conn.execute("DELETE FROM rail_infra_ac_service WHERE node_uid=?", (node.node_uid,))
        conn.execute("DELETE FROM rail_infra_node_layout WHERE node_uid=?", (node.node_uid,))
        conn.execute("DELETE FROM rail_infra_node WHERE node_uid=?", (node.node_uid,))

    @staticmethod
    def _record_device_reassignment(
        conn,
        site_id: str,
        device_uuid: str,
        device_name: str,
        source: _OrganizationNodeIdentity,
        target: _OrganizationNodeIdentity,
        changed_at: str,
        revision: str,
    ) -> None:
        event_id = uuid4().hex
        before = {"node_uid": source.node_uid, "station_id": source.station_id}
        after = {"node_uid": target.node_uid, "station_id": target.station_id}
        conn.execute(
            "INSERT INTO rail_infra_relation_history "
            "(event_id,relation_type,relation_id,action,source_uid,target_uid,before_json,after_json,"
            "actor,reason,changed_at,revision) VALUES (?, 'device_station_binding', ?, 'replace', ?, ?, ?, ?, "
            "'organization', '调整设备工程归属', ?, ?)",
            (
                event_id,
                json.dumps(["device_station_binding", device_uuid], ensure_ascii=False),
                source.node_uid,
                target.node_uid,
                json.dumps(before, ensure_ascii=False),
                json.dumps(after, ensure_ascii=False),
                changed_at,
                revision,
            ),
        )
        conn.execute(
            "INSERT INTO rail_infra_relation_audit"
            "(audit_id,event_id,site_id,operation,payload_json,response_json,request_hash,created_at) "
            "VALUES (?,?,?,'organization_device_reassignment',?,?, '', ?)",
            (
                uuid4().hex,
                event_id,
                site_id,
                json.dumps({"device_uuid": device_uuid, "device_name": device_name}, ensure_ascii=False),
                json.dumps({"before": before, "after": after}, ensure_ascii=False),
                changed_at,
            ),
        )

    @staticmethod
    def _record_node_operation(
        conn, site_id: str, node_uid: str, target_uid: str, action: str, operation: str,
        before: dict[str, Any], after: dict[str, Any], changed_at: str, revision: str,
    ) -> None:
        event_id = uuid4().hex
        relation_id = json.dumps(["organization_node", node_uid], ensure_ascii=False, separators=(",", ":"))
        conn.execute(
            "INSERT INTO rail_infra_relation_history "
            "(event_id,relation_type,relation_id,action,source_uid,target_uid,before_json,after_json,"
            "actor,reason,changed_at,revision) VALUES (?, 'organization_node', ?, ?, ?, ?, ?, ?, "
            "'organization', ?, ?, ?)",
            (
                event_id, relation_id, action, node_uid, target_uid,
                json.dumps(before, ensure_ascii=False, sort_keys=True),
                json.dumps(after, ensure_ascii=False, sort_keys=True),
                "组织节点删除" if operation.endswith("delete") else "组织节点合并",
                changed_at, revision,
            ),
        )
        conn.execute(
            "INSERT INTO rail_infra_relation_audit"
            "(audit_id,event_id,site_id,operation,payload_json,response_json,request_hash,created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, '', ?)",
            (
                uuid4().hex, event_id, site_id, operation,
                json.dumps({"node_uid": node_uid, "target_uid": target_uid}, ensure_ascii=False),
                json.dumps({"before": before, "after": after}, ensure_ascii=False), changed_at,
            ),
        )

    def change_organization_assets(
        self, site_id: str, request: OrganizationBatchRequest, *, preview: bool,
    ) -> OrganizationBatchResultDTO:
        with closing(self.database.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if not self._organization_initialized(conn) or self._base_revision(conn) != request.revision:
                raise RelationshipError("BASE_DATA_REVISION_CONFLICT", "设备或组织已变化，请刷新预览")
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rail_infra_relation_audit'"
            ).fetchone() is None:
                raise RelationshipError("RELATION_MIGRATION_REQUIRED", "组织历史记录需要局点数据库升级")
            assets = {asset.device_uuid: asset for asset in self._organization_assets(conn, site_id)}
            additions, removals = set(request.add_projects), set(request.remove_projects)
            projects = {
                row["project_id"]: dict(row)
                for row in conn.execute("SELECT project_id, name, stage FROM rail_infra_project")
            }
            property_targets = set(request.property_project_ids)
            if not (additions | removals | property_targets) <= projects.keys() or additions & removals:
                raise RelationshipError("RELATION_INVALID", "建设项目选择无效")
            if request.node_uid and not conn.execute(
                "SELECT 1 FROM rail_infra_node WHERE node_uid=?", (request.node_uid,)
            ).fetchone():
                raise RelationshipError("RELATION_REFERENCE_MISSING", "目标组织不可用")
            changes = []
            failures = []
            for device_uuid in dict.fromkeys(request.device_uuids):
                asset = assets.get(device_uuid)
                if asset is None:
                    failures.append(OrganizationBatchFailureDTO(
                        device_uuid=device_uuid,
                        code="RELATION_REFERENCE_MISSING",
                        message="设备不存在或已被其他操作移除",
                    ))
                    continue
                nodes = asset.node_uids
                if request.node_uid:
                    try:
                        self._validate_organization_move(conn, device_uuid, request.node_uid, nodes)
                    except RelationshipError as exc:
                        failures.append(OrganizationBatchFailureDTO(
                            device_uuid=device_uuid,
                            code=exc.code,
                            message=str(exc),
                        ))
                        continue
                    nodes = [request.node_uid]
                project_ids = sorted((set(asset.project_ids) | additions) - removals)
                property_map = {item.project_id: item for item in asset.engineering_properties}
                for project_id in additions:
                    if project_id not in property_map:
                        project = projects[project_id]
                        property_map[project_id] = OrganizationEngineeringPropertyDTO(
                            project_id=project_id,
                            project_name=project["name"],
                            construction_stage=_construction_stage(project["stage"]),
                        )
                for project_id in removals:
                    property_map.pop(project_id, None)
                targets = property_targets
                if (
                    request.construction_stage is not None
                    or request.debugging_status is not None
                ) and not targets:
                    # Project properties remain editable when present, but a
                    # device-owned phase/debugging change must also work with
                    # no project relationship at all.
                    targets = set(project_ids)
                missing_targets = targets - property_map.keys()
                if missing_targets:
                    failures.append(OrganizationBatchFailureDTO(
                        device_uuid=device_uuid,
                        code="ENGINEERING_PROJECT_REQUIRED",
                        message="请先关联建设项目，再维护建设阶段或参与调试状态",
                    ))
                    continue
                for project_id in targets:
                    current = property_map[project_id]
                    property_map[project_id] = current.model_copy(update={
                        "construction_stage": request.construction_stage or current.construction_stage,
                        "debugging_status": request.debugging_status or current.debugging_status,
                    })
                legacy_phase = asset.legacy_project_phase
                legacy_debugging = asset.legacy_debugging_status
                if request.construction_stage is not None:
                    legacy_phase = request.construction_stage
                if request.debugging_status is not None:
                    legacy_debugging = request.debugging_status
                result = asset.model_copy(update={
                    "node_uids": nodes,
                    "project_ids": project_ids,
                    "engineering_properties": [property_map[key] for key in sorted(property_map)],
                    "legacy_project_phase": legacy_phase,
                    "legacy_debugging_status": legacy_debugging,
                })
                if result != asset:
                    changes.append(OrganizationAssetChangeDTO(before=asset, after=result))
            if not preview and changes:
                self._write_organization_assets(conn, site_id, changes)
            return OrganizationBatchResultDTO(
                revision=self._base_revision(conn), changes=changes, failures=failures,
            )

    @staticmethod
    def _validate_organization_move(conn, device_uuid: str, target: str, current: list[str]) -> None:
        row = conn.execute(
            f"SELECT device_type, device_vendor, station_id FROM {device_engineering_read_source(conn)} WHERE device_uuid=?", (device_uuid,)
        ).fetchone()
        role = normalize_device_role(row["device_type"], vendor=row["device_vendor"])
        if role in {"mobile_router", "access_point"} or len(current) > 1:
            raise RelationshipError("RELATION_INVALID", "AP、车载 MR 或多重工程归属需要使用专用关系")
        if conn.execute(
            "SELECT 1 FROM rail_infra_train_mr WHERE device_uuid=? AND active_to IS NULL", (device_uuid,)
        ).fetchone():
            raise RelationshipError("RELATION_INVALID", "列车资产需要使用专用关系")
        if row["station_id"] and target not in current:
            raise RelationshipError("RELATION_CONFLICT", "设备有正式站点绑定，请先核对工程资料")

    @staticmethod
    def _write_organization_assets(conn, site_id: str, changes: list[OrganizationAssetChangeDTO]) -> None:
        changed_at = now()
        history_events = []
        property_events = []
        for change in changes:
            before, after = change.before, change.after
            uid = before.device_uuid
            if after.node_uids != before.node_uids:
                for node_uid in before.node_uids:
                    conn.execute(
                        "DELETE FROM rail_infra_device_link WHERE node_uid=? AND device_uuid=?",
                        (node_uid, uid),
                    )
                    history_events.append((node_uid, uid, "terminate"))
                for node_uid in after.node_uids:
                    conn.execute(
                        "INSERT INTO rail_infra_device_link(node_uid, device_uuid) VALUES (?, ?)",
                        (node_uid, uid),
                    )
                    history_events.append((node_uid, uid, "create"))
            before_properties = {item.project_id: item for item in before.engineering_properties}
            after_properties = {item.project_id: item for item in after.engineering_properties}
            for project_id in sorted(before_properties.keys() | after_properties.keys()):
                old = before_properties.get(project_id)
                new = after_properties.get(project_id)
                if old == new:
                    continue
                if old is None and new is not None:
                    conn.execute(
                        "INSERT INTO rail_infra_device_project"
                        "(device_uuid,project_id,commissioning_stage,engineering_status) VALUES (?, ?, ?, ?)",
                        (
                            uid, project_id, new.construction_stage,
                            "" if new.debugging_status == "unspecified" else new.debugging_status,
                        ),
                    )
                    action = "create"
                elif new is None:
                    conn.execute(
                        "DELETE FROM rail_infra_device_project WHERE device_uuid=? AND project_id=?",
                        (uid, project_id),
                    )
                    action = "terminate"
                else:
                    conn.execute(
                        "UPDATE rail_infra_device_project SET commissioning_stage=?, engineering_status=? "
                        "WHERE device_uuid=? AND project_id=?",
                        (
                            new.construction_stage,
                            "" if new.debugging_status == "unspecified" else new.debugging_status,
                            uid, project_id,
                        ),
                    )
                    action = "update"
                property_events.append((uid, project_id, action, old, new))
            if (
                before.legacy_project_phase != after.legacy_project_phase
                or before.legacy_debugging_status != after.legacy_debugging_status
            ):
                device_columns = {
                    str(row[1]) for row in conn.execute("PRAGMA table_info(devices)")
                }
                if (
                    before.legacy_project_phase != after.legacy_project_phase
                    and "project_phase" not in device_columns
                ):
                    save_device_engineering(
                        conn,
                        uid,
                        site_id,
                        project_phase=after.legacy_project_phase or "unspecified",
                    )
                assignments: list[str] = []
                values: list[object] = []
                if (
                    before.legacy_project_phase != after.legacy_project_phase
                    and "project_phase" in device_columns
                ):
                    assignments.append("project_phase=?")
                    values.append(after.legacy_project_phase or "unspecified")
                if (
                    before.legacy_debugging_status != after.legacy_debugging_status
                    and "debugging_status" in device_columns
                ):
                    assignments.append("debugging_status=?")
                    values.append(after.legacy_debugging_status or "unspecified")
                if assignments:
                    conn.execute(
                        "UPDATE devices SET " + ", ".join(assignments) + " WHERE device_uuid=?",
                        [*values, uid],
                    )
        event_id = uuid4().hex
        # Store only stable identities and changed attributes in the engineering audit.
        payload = [
            change.model_dump(include={
                "before": {"device_uuid", "node_uids", "project_ids", "engineering_properties"},
                "after": {"device_uuid", "node_uids", "project_ids", "engineering_properties"},
            }) for change in changes
        ]
        conn.execute(
            "INSERT INTO rail_infra_relation_audit(audit_id, site_id, operation, payload_json, created_at) "
            "VALUES (?, ?, 'organization_assets', ?, ?)", (event_id, site_id, json.dumps(payload), changed_at)
        )
        for node_uid, device_uuid, action in history_events:
            relationship_id = json.dumps(
                ["device_node", node_uid, device_uuid], ensure_ascii=False, separators=(",", ":")
            )
            record = RelationshipRecord(
                relationship_type="device_node",
                relationship_id=relationship_id,
                source_uid=node_uid,
                target_uid=device_uuid,
                source_name=node_uid,
                target_name=device_uuid,
                status="active" if action == "create" else "terminated",
                created_at=changed_at,
                updated_at=changed_at,
                actor="organization",
                reason="组织结构设备批量变更",
            )
            state = record.model_dump_json()
            conn.execute(
                "INSERT INTO rail_infra_relation_history "
                "(event_id,relation_type,relation_id,action,source_uid,target_uid,before_json,after_json,actor,reason,changed_at) "
                "VALUES (?, 'device_node', ?, ?, ?, ?, '{}', ?, 'organization', ?, ?)",
                (uuid4().hex, relationship_id, action, node_uid, device_uuid, state, record.reason, changed_at),
            )
            conn.execute(
                "INSERT INTO rail_infra_relation_state VALUES (?, 'device_node', ?, ?, ?) "
                "ON CONFLICT(relation_id) DO UPDATE SET state_json=excluded.state_json",
                (relationship_id, node_uid, device_uuid, state),
            )
        for device_uuid, project_id, action, before_property, after_property in property_events:
            relationship_id = json.dumps(
                ["device_project", device_uuid, project_id], ensure_ascii=False, separators=(",", ":")
            )
            active_property = after_property or before_property
            values = {
                "construction_stage": active_property.construction_stage,
                "debugging_status": active_property.debugging_status,
            }
            after_record = RelationshipRecord(
                relationship_type="device_project",
                relationship_id=relationship_id,
                source_uid=device_uuid,
                target_uid=project_id,
                source_name=device_uuid,
                target_name=active_property.project_name,
                status="terminated" if action == "terminate" else "active",
                values=values,
                created_at=changed_at,
                updated_at=changed_at,
                actor="organization",
                reason="组织结构工程属性批量变更",
            )
            before_json = "{}"
            if before_property is not None:
                before_json = after_record.model_copy(update={
                    "status": "active",
                    "values": {
                        "construction_stage": before_property.construction_stage,
                        "debugging_status": before_property.debugging_status,
                    },
                }).model_dump_json()
            after_json = after_record.model_dump_json()
            conn.execute(
                "INSERT INTO rail_infra_relation_history "
                "(event_id,relation_type,relation_id,action,source_uid,target_uid,before_json,after_json,actor,reason,changed_at) "
                "VALUES (?, 'device_project', ?, ?, ?, ?, ?, ?, 'organization', ?, ?)",
                (uuid4().hex, relationship_id, action, device_uuid, project_id, before_json, after_json,
                 after_record.reason, changed_at),
            )
            conn.execute(
                "INSERT INTO rail_infra_relation_state VALUES (?, 'device_project', ?, ?, ?) "
                "ON CONFLICT(relation_id) DO UPDATE SET state_json=excluded.state_json",
                (relationship_id, device_uuid, project_id, after_json),
            )

    def end_train_mr_assignment(self, assignment_id: str, device_uuid: str, ended_at: str) -> bool:
        """End only the requested active assignment. Keep the device and its history."""
        with closing(self.database.connect()) as conn, conn:
            cursor = conn.execute(
                "UPDATE rail_infra_train_mr SET active_to = ? "
                "WHERE assignment_id = ? AND device_uuid = ? AND active_to IS NULL",
                (ended_at, assignment_id, device_uuid),
            )
            return cursor.rowcount == 1

    def mr_assignments(self) -> tuple[list[dict[str, Any]], set[str], set[tuple[str, str]]]:
        """Current explicit assignments and legacy identities superseded by engineering."""
        with closing(self.database.connect_readonly()) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='rail_infra_train_mr'").fetchone():
                return [], set(), set()
            rows = [dict(r) for r in conn.execute(
                "SELECT a.*,t.train_no,t.name AS train_name FROM rail_infra_train_mr a "
                "JOIN rail_infra_train t ON t.train_uid=a.train_uid"
            )]
            return ([r for r in rows if not r['active_to']],
                    {r['device_uuid'] for r in rows}, {(r['train_no'], r['position']) for r in rows})
