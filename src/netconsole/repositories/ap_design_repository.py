"""Versioned rail AP design storage, independent of actual device ownership."""

import hashlib
import json
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

from netconsole.core.ap_design_schema import AP_DESIGN_BASELINE_SCHEMA, AP_DESIGN_SCHEMA, AP_DESIGN_SCHEMA_VERSION
from netconsole.core.database import Database
from netconsole.models.api.rail_ap_design import (
    DesignAssociation,
    DesignAssociationEvent,
    DesignAssociationHistory,
    DesignAssociationRequest,
    DesignBaselineConfirm,
    DesignData,
    DesignPlanningSummary,
    DesignProject,
    DesignPublish,
    DesignPublishPreview,
    DesignRow,
    DesignStationPlanningSummary,
    DesignVersion,
    DesignVersionDetail,
    DesignWorkspace,
    PublishedDesignPoint,
)

_VERSION_COLUMNS = "id, number, status, revision, created_at"
_LINK_COLUMNS = "id, ap_uuid, point_id, version_id, status, review_required, created_at, updated_at"
_FORMAL_SNAPSHOT_FIELDS = ("formal_interval_uid", "formal_interval_name", "formal_start_station", "formal_end_station", "formal_endpoint_uids")
_MATERIAL_POINT_FIELDS = (
    "side", "direction", "mileage_m", "continuous_m", "chainage_segment", "station_id", "owner_station_id",
    "interval_id", "from_station_id", "to_station_id", "auxiliary_id", "active",
)
_AUXILIARY_DIRECTIONS = {"up", "down", "not_applicable"}


class ApDesignError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.status = status


LEGACY_AP_PLAN_READ_ONLY_CODE = "AP_DESIGN_LEGACY_PLAN_READ_ONLY"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _json(data) -> str:
    try:
        return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError) as error:
        raise ApDesignError("AP_DESIGN_INVALID_DATA", "设计数据含有无法保存的值", 422) from error


def _point_ids(points: list[DesignRow]) -> list[str]:
    ids: list[str] = []
    for point in points:
        candidate = point.get("id")
        try:
            identifier = str(UUID(candidate)) if isinstance(candidate, str) else ""
        except ValueError:
            identifier = ""
        if not identifier or identifier != candidate:
            raise ApDesignError("AP_DESIGN_INVALID_POINT_ID", "设计点位需要规范的 UUID", 422)
        ids.append(identifier)
    if len(set(ids)) != len(ids):
        raise ApDesignError("AP_DESIGN_DUPLICATE_POINT", "同一版本包含重复的设计点位 UUID", 422)
    return ids


def _connection_has_schema(conn: sqlite3.Connection) -> bool:
    installed = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'rail_ap_design_schema'"
    ).fetchone()
    if installed is None:
        return False
    versions = [row["version"] for row in conn.execute("SELECT version FROM rail_ap_design_schema")]
    if versions != [AP_DESIGN_SCHEMA_VERSION]:
        raise ApDesignError("AP_DESIGN_SCHEMA_UNSUPPORTED", "当前程序不支持该 AP 布点设计数据库版本", 503)
    return True


def _baseline_version_id(conn: sqlite3.Connection, project_id: str) -> str | None:
    table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'rail_ap_design_baseline'"
    ).fetchone()
    if table is None:
        return None
    row = conn.execute(
        "SELECT version_id FROM rail_ap_design_baseline WHERE project_id = ?", (project_id,)
    ).fetchone()
    return row["version_id"] if row is not None else None


def _as_project(
    row: sqlite3.Row, *, baseline_version_id: str | None = None,
) -> DesignProject:
    current_id = row["published_version_id"]
    return DesignProject(
        id=row["id"], name=row["name"], published_version_id=current_id,
        baseline_version_id=baseline_version_id,
        baseline_status=(
            "PENDING_CONFIRMATION" if not current_id or not baseline_version_id
            else "CURRENT" if current_id == baseline_version_id else "CONFIRMED"
        ),
    )


def _project(conn: sqlite3.Connection, project_id: str) -> DesignProject:
    row = None
    if _connection_has_schema(conn):
        row = conn.execute(
            "SELECT id, name, published_version_id FROM rail_ap_design_project WHERE id = ?", (project_id,)
        ).fetchone()
    if row is None:
        raise ApDesignError("AP_DESIGN_PROJECT_NOT_FOUND", "找不到设计项目", 404)
    return _as_project(row, baseline_version_id=_baseline_version_id(conn, project_id))


def _version(conn: sqlite3.Connection, project_id: str, version_id: str) -> sqlite3.Row:
    row = conn.execute(
        f"SELECT {_VERSION_COLUMNS}, data_json FROM rail_ap_design_version WHERE id = ? AND project_id = ?",
        (version_id, project_id),
    ).fetchone()
    if row is None:
        raise ApDesignError("AP_DESIGN_VERSION_NOT_FOUND", "找不到设计版本", 404)
    return row


def _points(conn: sqlite3.Connection, version_id: str, point_id: str = "") -> list[DesignRow]:
    sql = "SELECT data_json FROM rail_ap_design_point WHERE version_id = ?"
    if point_id:
        rows = conn.execute(f"{sql} AND point_id = ?", (version_id, point_id))
    else:
        rows = conn.execute(f"{sql} ORDER BY position", (version_id,))
    return [json.loads(row["data_json"]) for row in rows]


def _station_map(data_json: str) -> tuple[dict[str, DesignRow], Counter[str]]:
    stations = json.loads(data_json)["stations"]
    named_rows = [row for row in stations if isinstance(row.get("id"), str) and row["id"]]
    id_counts = Counter(row["id"] for row in named_rows)
    org_uids = Counter(row["station_uid"] for row in named_rows if isinstance(row.get("station_uid"), str))
    return {row["id"]: row for row in named_rows if id_counts[row["id"]] == 1}, org_uids


def _org_uid(row: DesignRow, count: Counter[str]) -> str:
    value = row.get("station_uid")
    return value if isinstance(value, str) and count[value] == 1 else ""


def _planning_quantity(point: DesignRow) -> int:
    value = point.get("quantity")
    if type(value) is int and value >= 0:
        return value
    if type(value) is float and math.isfinite(value) and value >= 0 and value.is_integer():
        return int(value)
    return 1


def _planning_bucket(point: DesignRow) -> tuple[str, str]:
    auxiliary_id = str(point.get("auxiliary_id") or "").strip()
    if auxiliary_id:
        return "auxiliary", auxiliary_id
    station_id = str(point.get("owner_station_id") or point.get("station_id") or "").strip()
    return ("station", station_id) if station_id else ("unassigned", "")


def _legacy_vlan_values(row: sqlite3.Row) -> list[str]:
    values = []
    raw_values = [row["management_vlan"], row["ap_management_vlans"]]
    for raw in raw_values:
        if raw in (None, ""):
            continue
        text = str(raw).strip()
        if text.startswith("["):
            try:
                raw_values.extend(json.loads(text))
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
            continue
        for value in re.split(r"[,，;；/\s]+", text):
            value = value.strip()
            if value.isdigit() and 1 <= int(value) <= 4094 and value not in values:
                values.append(value)
    return values


def _changed_station_ids(before_json: str, after_json: str) -> set[str]:
    before_stations, before_counts = _station_map(before_json)
    after_stations, after_counts = _station_map(after_json)
    return {
        key for key in before_stations.keys() | after_stations.keys()
        if _org_uid(before_stations.get(key, {}), before_counts) != _org_uid(after_stations.get(key, {}), after_counts)
    }


def _uses_station_ids(point: DesignRow, keys: set[str]) -> bool:
    return any(str(point.get(field) or "") in keys for field in (
        "station_id", "owner_station_id", "from_station_id", "to_station_id",
    ))


def _workspace(conn: sqlite3.Connection, project_id: str, version_id: str = "") -> DesignWorkspace:
    project = _project(conn, project_id)
    versions = [DesignVersion(**dict(row)) for row in conn.execute(
        f"SELECT {_VERSION_COLUMNS} FROM rail_ap_design_version WHERE project_id = ? ORDER BY number DESC",
        (project_id,),
    )]
    selected = _version(conn, project_id, version_id or versions[0].id)
    data = DesignData(**json.loads(selected["data_json"]), points=_points(conn, selected["id"]))
    return DesignWorkspace(
        project=project,
        versions=versions,
        version=DesignVersionDetail(
            id=selected["id"], number=selected["number"], status=selected["status"],
            revision=selected["revision"], created_at=selected["created_at"], data=data,
        ),
    )


def _check_draft(row: sqlite3.Row, revision: int) -> None:
    if row["status"] != "draft":
        raise ApDesignError("AP_DESIGN_IMMUTABLE_VERSION", "已发布和已归档的版本只能查看")
    if row["revision"] != revision:
        raise ApDesignError("AP_DESIGN_STALE_REVISION", "设计草稿已更新，请刷新后重试")


def _audit(conn: sqlite3.Connection, version_id: str, action: str, details: dict) -> None:
    conn.execute(
        "INSERT INTO rail_ap_design_audit(version_id, action, details_json, created_at) VALUES (?, ?, ?, ?)",
        (version_id, action, _json(details), _now()),
    )


def _insert_version(conn: sqlite3.Connection, project_id: str, number: int, data_json: str) -> str:
    identifier = str(uuid4())
    conn.execute(
        "INSERT INTO rail_ap_design_version(id, project_id, number, status, revision, data_json, created_at) "
        "VALUES (?, ?, ?, 'draft', 0, ?, ?)",
        (identifier, project_id, number, data_json, _now()),
    )
    return identifier


def _ensure_design_schema(conn: sqlite3.Connection) -> None:
    if not _connection_has_schema(conn):
        for statement in AP_DESIGN_SCHEMA:
            conn.execute(statement)
        conn.execute("INSERT INTO rail_ap_design_schema(version) VALUES (?)", (AP_DESIGN_SCHEMA_VERSION,))
    else:
        for statement in AP_DESIGN_BASELINE_SCHEMA:
            conn.execute(statement.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))


def _workbook_point_backfill(
    persisted: dict, proposed: dict, *, distance: bool, chainage_prefix: bool,
    display_evidence: set[tuple[str, int, float, str]] | None = None,
) -> tuple[list[tuple[str, str]], Counter] | None:
    distance_field = "distance_to_prev_m"
    prefix_field = "chainage_prefix"
    evidence_field = "chainage_prefix_source"
    display_field = "distance_to_prev_display_m"
    fields = {distance_field} if distance else set()
    if chainage_prefix:
        fields.update((prefix_field, evidence_field))
    if display_evidence is not None:
        fields.add(display_field)
    if not persisted or persisted.keys() != proposed.keys():
        return None
    old_codes = {point.get("code") for point in persisted.values()}
    if len(old_codes) != len(persisted) or not all(isinstance(code, str) and code for code in old_codes):
        return None
    changes = []
    counts = Counter()
    for identifier, current in persisted.items():
        source = proposed[identifier]
        if {key: value for key, value in current.items() if key not in fields} != {
            key: value for key, value in source.items() if key not in fields
        }:
            return None
        updates = {}
        if distance:
            value = source.get(distance_field)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                return None
            existing = current.get(distance_field)
            if existing is not None and existing != value:
                return None
            if existing is None:
                extras = current.get("source_extra_fields") or {}
                if not any(extras.get(key) == value for key in ("距上个\nAP(米)", "距上个AP(米)", "距上个AP（米）")):
                    return None
                updates[distance_field] = value
                counts["distance"] += 1
        if chainage_prefix:
            before = current.get(prefix_field), current.get(evidence_field)
            after = source.get(prefix_field), source.get(evidence_field)
            if before != after:
                prefix, evidence = after
                if (before != (None, None) or not current.get("auxiliary_id")
                    or not isinstance(prefix, str) or not prefix.endswith("DK")
                    or not isinstance(evidence, dict) or evidence.get("sheet") != current.get("source_sheet")
                    or not isinstance(evidence.get("cell"), str) or not evidence["cell"].startswith("A")
                    or not isinstance(evidence.get("raw"), str) or not evidence["raw"].startswith(prefix)):
                    return None
                updates.update({prefix_field: prefix, evidence_field: evidence})
                counts["chainage_prefix"] += 1
        if display_evidence is not None:
            before, after = current.get(display_field), source.get(display_field)
            if before != after:
                marker = source.get("source_sheet"), source.get("source_row"), source.get(distance_field), after
                if before is not None or not isinstance(after, str) or marker not in display_evidence:
                    return None
                updates[display_field] = after
                counts["distance_display"] += 1
        if updates:
            changes.append((_json({**current, **updates}), identifier))
    return changes, counts


def _distance_display_evidence(data: DesignData) -> set[tuple[str, int, float, str]]:
    evidence = set()
    for sheet in data.rules.get("workbook_source", {}).get("sheets", []):
        for coordinate, source in sheet.get("formulas", {}).items():
            row = re.fullmatch(r"[A-Z]+(\d+)", coordinate)
            value = source.get("evaluated", source.get("cached"))
            display = source.get("display_decimal")
            if (row and type(value) in (int, float) and math.isfinite(value)
                and isinstance(display, str) and re.fullmatch(r"\d+(?:\.\d+)?", display)):
                evidence.add((sheet["name"], int(row[1]), value, display))
    return evidence


def _publish_diff(
    conn: sqlite3.Connection, version_id: str, previous_id: str | None, changed_station_ids: set[str],
) -> DesignPublishPreview:
    new = {point["id"]: point for point in _points(conn, version_id)}
    old = {point["id"]: point for point in _points(conn, previous_id)} if previous_id else {}
    active = [point for point in new.values() if point.get("active", True)]
    if not active and not previous_id:
        raise ApDesignError("AP_DESIGN_NO_ACTIVE_POINTS", "发布版本需要至少一个有效设计点位", 422)
    codes = set()
    for point in active:
        code = point.get("code")
        quantity = point.get("quantity")
        unnumbered_auxiliary = bool(point.get("auxiliary_id")) and type(quantity) is int and quantity > 0
        if not isinstance(code, str) or (not code.strip() and not unnumbered_auxiliary) or (
            code.strip() and code.strip().casefold() in codes
        ):
            raise ApDesignError("AP_DESIGN_INVALID_POINT_CODE", "有效设计点位须有唯一的设计编号", 422)
        if code.strip():
            codes.add(code.strip().casefold())
        side, direction = point.get("side"), point.get("direction")
        if side not in ("left", "right", "shared") or not isinstance(direction, str) or direction not in _AUXILIARY_DIRECTIONS:
            raise ApDesignError("AP_DESIGN_INVALID_POINT_DIRECTION", "有效设计点位须有明确的线别及方向", 422)
        for field in ("mileage_m", "continuous_m"):
            value = point.get(field)
            if value is not None and (type(value) not in {int, float} or not math.isfinite(value)):
                raise ApDesignError("AP_DESIGN_INVALID_POINT_MILEAGE", "设计点位公里标或连续里程无效", 422)
    return DesignPublishPreview(
        expected_published_version_id=previous_id,
        added=[point for point_id, point in new.items() if point_id not in old],
        changed=[
            point for point_id, point in new.items()
            if point_id in old and (point != old[point_id] or _uses_station_ids(point, changed_station_ids))
        ],
        removed=[point for point_id, point in old.items() if point_id not in new],
    )


def _validate_engineering_publication(conn, row, version_id, previous_json):
    from netconsole.core.ap_design_geometry import DesignInputError, engineering_changes, engineering_publication_issue

    data = json.loads(row["data_json"])
    try:
        engineering_publication_issue({**data, "points": _points(conn, version_id)})
    except DesignInputError as error:
        raise ApDesignError(error.code, str(error), 422) from error
    return engineering_changes(json.loads(previous_json) if previous_json else {}, data)


def _active_association(conn: sqlite3.Connection, ap_uuid: str) -> DesignAssociation | None:
    row = conn.execute(
        f"SELECT {_LINK_COLUMNS} FROM rail_ap_design_association WHERE ap_uuid = ? AND status = 'active'", (ap_uuid,)
    ).fetchone()
    return DesignAssociation(**dict(row)) if row is not None else None


def _association_history(conn: sqlite3.Connection, ap_uuid: str) -> DesignAssociationHistory:
    if not _connection_has_schema(conn):
        return DesignAssociationHistory(history=[])
    rows = conn.execute(
        "SELECT action, before_json, after_json, created_at FROM rail_ap_design_association_history "
        "WHERE ap_uuid = ? ORDER BY id DESC", (ap_uuid,),
    )
    history = []
    for row in rows:
        before = json.loads(row["before_json"]) if row["before_json"] else None
        after = json.loads(row["after_json"]) if row["after_json"] else None
        metadata = (after or {}).pop("_audit", {})
        history.append(DesignAssociationEvent(
            action=row["action"],
            before=before, after=after,
            created_at=row["created_at"],
            **metadata,
        ))
    return DesignAssociationHistory(current=_active_association(conn, ap_uuid), history=history)


class ApDesignRepository:
    def __init__(self, database: Database):
        self.database = database

    @contextmanager
    def _transaction(self, *, write: bool = False):
        connection = self.database.connect() if write else self.database.connect_readonly()
        with closing(connection) as conn, conn:
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn

    def list_projects(self, station_uid: str = "") -> list[DesignProject]:
        with self._transaction() as conn:
            if not _connection_has_schema(conn):
                return []
            rows = conn.execute(
                "SELECT p.id, p.name, p.published_version_id, v.data_json "
                "FROM rail_ap_design_project p "
                "LEFT JOIN rail_ap_design_version v ON v.id = p.published_version_id "
                "ORDER BY p.name, p.id"
            )
            projects = []
            for row in rows:
                if station_uid:
                    if not row["data_json"]:
                        continue
                    try:
                        _, station_counts = _station_map(row["data_json"])
                    except (TypeError, KeyError, json.JSONDecodeError):
                        continue
                    if station_counts[station_uid] != 1:
                        continue
                projects.append(_as_project(
                    row, baseline_version_id=_baseline_version_id(conn, row["id"]),
                ))
            return projects

    def legacy_planning_policy(self) -> dict[str, object]:
        """Describe whether the historical per-station AP plan remains writable."""
        with self._transaction() as conn:
            if not _connection_has_schema(conn):
                return {
                    "authority": "legacy_compatibility",
                    "project_ids": [],
                    "project_names": [],
                    "message": "当前局点没有正式 AP 设计项目，可维护历史兼容规划。",
                }
            rows = conn.execute(
                "SELECT p.id, p.name, v.status AS published_status "
                "FROM rail_ap_design_project p "
                "LEFT JOIN rail_ap_design_version v ON v.id = p.published_version_id "
                "ORDER BY p.name, p.id"
            ).fetchall()
            if not rows:
                return {
                    "authority": "legacy_compatibility",
                    "project_ids": [],
                    "project_names": [],
                    "message": "当前局点没有正式 AP 设计项目，可维护历史兼容规划。",
                }
            published = [row for row in rows if row["published_status"] == "published"]
            if len(published) == 1:
                return {
                    "authority": "formal_published",
                    "project_ids": [published[0]["id"]],
                    "project_names": [published[0]["name"]],
                    "message": "当前局点已有正式 AP 规划，旧规划入口只读；数量以正式发布版本为准。",
                }
            if len(published) > 1:
                return {
                    "authority": "formal_ambiguous",
                    "project_ids": [row["id"] for row in published],
                    "project_names": [row["name"] for row in published],
                    "message": "当前局点存在多个正式 AP 项目，旧规划入口只读；请在正式 AP 规划中选择项目。",
                }
            return {
                "authority": "formal_pending",
                "project_ids": [row["id"] for row in rows],
                "project_names": [row["name"] for row in rows],
                "message": "当前局点存在 AP 设计项目但尚无正式发布版本，旧规划入口只读；请先在正式 AP 规划中发布版本。",
            }

    def ensure_legacy_planning_write_allowed(self) -> None:
        policy = self.legacy_planning_policy()
        if policy["authority"] != "legacy_compatibility":
            raise ApDesignError(
                LEGACY_AP_PLAN_READ_ONLY_CODE,
                str(policy["message"]),
            )

    def planning_summary(self, project_id: str) -> DesignPlanningSummary:
        with self._transaction() as conn:
            project = _project(conn, project_id)
            current_id = project.published_version_id
            baseline_id = project.baseline_version_id
            if not current_id:
                return DesignPlanningSummary(
                    project_id=project_id, baseline_version_id=baseline_id,
                    current_version_id=None, baseline_status=project.baseline_status,
                )

            current_row = _version(conn, project_id, current_id)
            current_data = json.loads(current_row["data_json"])
            current_points = {
                point["id"]: point for point in _points(conn, current_id)
                if point.get("active", True)
            }
            baseline_points = {}
            baseline_data = {}
            if baseline_id:
                baseline_row = _version(conn, project_id, baseline_id)
                baseline_data = json.loads(baseline_row["data_json"])
                baseline_points = {
                    point["id"]: point for point in _points(conn, baseline_id)
                    if point.get("active", True)
                }

            station_maps = {}
            for key, data in (("current", current_data), ("baseline", baseline_data)):
                try:
                    station_maps[key] = _station_map(_json(data))[0]
                except (KeyError, TypeError, json.JSONDecodeError):
                    station_maps[key] = {}
            auxiliary_maps = {
                key: {
                    str(row.get("id")): row for row in data.get("auxiliary", [])
                    if isinstance(row, dict) and row.get("id")
                }
                for key, data in (("current", current_data), ("baseline", baseline_data))
            }
            entries: dict[tuple[str, str], dict] = {}

            def entry(bucket: tuple[str, str]) -> dict:
                return entries.setdefault(bucket, {
                    "location_class": bucket[0], "station_id": bucket[1],
                    "baseline_count": 0, "current_count": 0,
                    "added_count": 0, "removed_count": 0,
                    "moved_in_count": 0, "moved_out_count": 0,
                    "current_ids": [], "baseline_ids": [],
                })

            current_buckets = {}
            for identifier, point in current_points.items():
                bucket = _planning_bucket(point)
                current_buckets[identifier] = bucket
                current_entry = entry(bucket)
                current_entry["current_count"] += _planning_quantity(point)
                current_entry["current_ids"].append(identifier)
            baseline_buckets = {}
            for identifier, point in baseline_points.items():
                bucket = _planning_bucket(point)
                baseline_buckets[identifier] = bucket
                baseline_entry = entry(bucket)
                baseline_entry["baseline_count"] += _planning_quantity(point)
                baseline_entry["baseline_ids"].append(identifier)

            if baseline_id:
                for identifier in current_points.keys() & baseline_points.keys():
                    current_bucket = current_buckets[identifier]
                    baseline_bucket = baseline_buckets[identifier]
                    current_quantity = _planning_quantity(current_points[identifier])
                    baseline_quantity = _planning_quantity(baseline_points[identifier])
                    if current_bucket != baseline_bucket:
                        entry(current_bucket)["moved_in_count"] += current_quantity
                        entry(baseline_bucket)["moved_out_count"] += baseline_quantity
                    elif current_quantity > baseline_quantity:
                        entry(current_bucket)["added_count"] += current_quantity - baseline_quantity
                    elif baseline_quantity > current_quantity:
                        entry(current_bucket)["removed_count"] += baseline_quantity - current_quantity
                for identifier in current_points.keys() - baseline_points.keys():
                    entry(current_buckets[identifier])["added_count"] += _planning_quantity(current_points[identifier])
                for identifier in baseline_points.keys() - current_points.keys():
                    entry(baseline_buckets[identifier])["removed_count"] += _planning_quantity(baseline_points[identifier])

            associated: dict[str, bool] = {}
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'rail_ap_design_association'"
            ).fetchone():
                associated = {
                    row["point_id"]: bool(row["review_required"])
                    for row in conn.execute(
                        "SELECT point_id, review_required FROM rail_ap_design_association WHERE status = 'active'"
                    )
                }

            legacy_rows = []
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ac_trackside_ap_plan'"
            ).fetchone():
                legacy_rows = conn.execute(
                    "SELECT station_id, station_name, management_vlan, ap_management_vlans, remark "
                    "FROM ac_trackside_ap_plan WHERE mode = 'unified' ORDER BY sort_order, id"
                ).fetchall()

            def label_for(bucket: tuple[str, str]) -> tuple[str, str, str]:
                kind, identifier = bucket
                if kind == "station":
                    row = station_maps["current"].get(identifier) or station_maps["baseline"].get(identifier) or {}
                    return str(row.get("station_uid") or ""), str(row.get("name") or identifier or "待确定"), identifier
                if kind == "auxiliary":
                    row = auxiliary_maps["current"].get(identifier) or auxiliary_maps["baseline"].get(identifier) or {}
                    return "", str(row.get("name") or identifier or "辅助线路"), identifier
                return "", "待确定", ""

            for bucket, item in entries.items():
                station_uid, station_name, station_id = label_for(bucket)
                candidates = {value for value in (station_id, station_uid, station_name) if value}
                legacy = next((row for row in legacy_rows if (
                    str(row["station_id"] or "") in candidates or str(row["station_name"] or "") in candidates
                )), None)
                item["station_uid"] = station_uid
                item["station_name"] = station_name
                item["station_id"] = station_id
                item["associated_count"] = sum(1 for identifier in item["current_ids"] if identifier in associated)
                item["review_required_count"] = sum(
                    1 for identifier in item["current_ids"] if associated.get(identifier, False)
                )
                item["pending_count"] = len(item["current_ids"]) - item["associated_count"]
                item["management_vlans"] = _legacy_vlan_values(legacy) if legacy else []
                item["remark"] = str(legacy["remark"] or "") if legacy else ""

            items = [DesignStationPlanningSummary(**{
                key: value for key, value in item.items()
                if key not in {"current_ids", "baseline_ids"}
            }) for item in sorted(
                entries.values(), key=lambda item: (0 if item["location_class"] == "station" else 1, item["station_name"], item["station_id"])
            )]
            return DesignPlanningSummary(
                project_id=project_id, baseline_version_id=baseline_id, current_version_id=current_id,
                baseline_status=project.baseline_status,
                baseline_total=sum(item.baseline_count for item in items),
                current_total=sum(item.current_count for item in items),
                associated_total=sum(item.associated_count for item in items),
                pending_total=sum(item.pending_count for item in items), items=items,
            )

    def confirm_baseline(self, project_id: str, request: DesignBaselineConfirm) -> DesignWorkspace:
        with self._transaction(write=True) as conn:
            _ensure_design_schema(conn)
            project = _project(conn, project_id)
            candidate = conn.execute(
                "SELECT id, status FROM rail_ap_design_version WHERE id = ? AND project_id = ?",
                (request.version_id, project_id),
            ).fetchone()
            if candidate is None:
                raise ApDesignError("AP_DESIGN_VERSION_NOT_FOUND", "找不到设计版本", 404)
            if candidate["status"] not in {"published", "archived"}:
                raise ApDesignError("AP_DESIGN_BASELINE_NOT_PUBLISHED", "基线必须选择已发布或已归档版本", 422)
            published = conn.execute(
                "SELECT 1 FROM rail_ap_design_audit WHERE version_id = ? AND action = 'publish' LIMIT 1",
                (request.version_id,),
            ).fetchone()
            if published is None:
                raise ApDesignError("AP_DESIGN_BASELINE_NOT_PUBLISHED", "基线版本缺少正式发布记录", 422)
            previous = _baseline_version_id(conn, project_id)
            if previous != request.version_id:
                now = _now()
                conn.execute(
                    "INSERT INTO rail_ap_design_baseline(project_id, version_id, confirmed_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(project_id) DO UPDATE SET version_id = excluded.version_id, confirmed_at = excluded.confirmed_at",
                    (project_id, request.version_id, now),
                )
                conn.execute(
                    "INSERT INTO rail_ap_design_baseline_audit(project_id, version_id, action, details_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (project_id, request.version_id, "confirm" if previous is None else "replace",
                     _json({"previous_version_id": previous, "explicit_confirmation": True}), now),
                )
            return _workspace(conn, project_id, project.published_version_id or request.version_id)

    def workspace(self, project_id: str, version_id: str = "") -> DesignWorkspace:
        with self._transaction() as conn:
            return _workspace(conn, project_id, version_id)

    def create_project(self, name: str, data: DesignData) -> DesignWorkspace:
        name = name.strip()
        if not 1 <= len(name) <= 120:
            raise ApDesignError("AP_DESIGN_PROJECT_NAME_REQUIRED", "请输入设计项目名称", 422)
        with self._transaction(write=True) as conn:
            _ensure_design_schema(conn)
            project_id = str(uuid4())
            conn.execute("INSERT INTO rail_ap_design_project(id, name, created_at) VALUES (?, ?, ?)", (
                project_id, name, _now(),
            ))
            version_id = _insert_version(conn, project_id, 1, _json(data.model_dump(exclude={"points"})))
            _audit(conn, version_id, "create", {"name": name})
            return _workspace(conn, project_id, version_id)

    def ingest_published_workbook(
        self, name: str, data: DesignData, *, apply: bool,
        backfill_distance: bool = False, backfill_chainage_prefix: bool = False, backfill_distance_display: bool = False,
    ) -> dict:
        identity = data.rules["source_workbook_identity"]
        ids = _point_ids(data.points)
        maintenance = backfill_distance or backfill_chainage_prefix or backfill_distance_display
        display_evidence = _distance_display_evidence(data) if backfill_distance_display else None
        with self._transaction(write=apply) as conn:
            if _connection_has_schema(conn):
                matches = conn.execute(
                    "SELECT p.id AS project_id, p.published_version_id, v.id, v.data_json FROM rail_ap_design_project p "
                    "LEFT JOIN rail_ap_design_version v ON p.id = v.project_id WHERE p.name = ?",
                    (name,),
                ).fetchall()
                for row in matches:
                    prior = json.loads(row["data_json"])["rules"].get("source_workbook_identity") if row["data_json"] else None
                    if prior and all(prior.get(key) == identity[key] for key in ("sha256", "source_version")):
                        persisted = {point["id"]: point for point in _points(conn, row["id"])}
                        proposed = {point["id"]: point for point in data.points}
                        if persisted == proposed:
                            return {"state": "exists", "project_id": row["project_id"], "version_id": row["id"], "point_count": len(ids)}
                        if maintenance and row["id"] == row["published_version_id"]:
                            backfill = _workbook_point_backfill(
                                persisted, proposed, distance=backfill_distance, chainage_prefix=backfill_chainage_prefix,
                                display_evidence=display_evidence,
                            )
                            if backfill and backfill[0]:
                                changes, counts = backfill
                                kind = next(iter(counts)) if len(counts) == 1 else "point_metadata"
                                if apply:
                                    conn.executemany(
                                        "UPDATE rail_ap_design_point SET data_json = ? WHERE point_id = ? AND version_id = ?",
                                        ((payload, identifier, row["id"]) for payload, identifier in changes),
                                    )
                                    _audit(conn, row["id"], "save", {
                                        "kind": f"workbook_{kind}_backfill",
                                        "source_sha256": identity["sha256"],
                                        "source_version": identity["source_version"],
                                        "operator": identity.get("imported_by", ""),
                                        "point_count": len(changes),
                                        **{f"{field}_count": count for field, count in counts.items()},
                                    })
                                return {
                                    "state": f"{kind}_backfilled" if apply else f"{kind}_backfill_preview",
                                    "project_id": row["project_id"], "version_id": row["id"],
                                    "point_count": len(ids),
                                    **{f"updated_{field}_count": count for field, count in counts.items()},
                                }
                if matches:
                    persisted = _points(conn, matches[0]["id"]) if matches[0]["id"] else []
                    old = {point["code"]: point for point in persisted}
                    new = {point["code"]: point for point in data.points}
                    return {
                        "state": "conflict", "project_id": matches[0]["project_id"], "point_count": len(ids),
                        "added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys()),
                        "changed": sorted(code for code in old.keys() & new.keys() if old[code] != new[code]),
                    }
            if maintenance:
                raise ApDesignError("AP_DESIGN_BACKFILL_VERSION_NOT_FOUND", "未找到待补录的已发布设计版本", 404)
            if not apply:
                return {"state": "preview", "point_count": len(ids)}
            _ensure_design_schema(conn)
            project_id = str(uuid4())
            conn.execute("INSERT INTO rail_ap_design_project(id, name, created_at) VALUES (?, ?, ?)", (
                project_id, name, _now(),
            ))
            version_id = _insert_version(conn, project_id, 1, _json(data.model_dump(exclude={"points"})))
            conn.executemany("INSERT INTO rail_ap_design_point_identity(id, project_id) VALUES (?, ?)", (
                (identifier, project_id) for identifier in ids
            ))
            conn.executemany(
                "INSERT INTO rail_ap_design_point(version_id, point_id, project_id, position, data_json) VALUES (?, ?, ?, ?, ?)",
                ((version_id, identifier, project_id, index, _json(data.points[index])) for index, identifier in enumerate(ids)),
            )
            _publish_diff(conn, version_id, None, set())
            conn.execute("UPDATE rail_ap_design_version SET status = 'published', revision = 1 WHERE id = ?", (version_id,))
            conn.execute("UPDATE rail_ap_design_project SET published_version_id = ? WHERE id = ?", (version_id, project_id))
            _audit(conn, version_id, "create", {"name": name, "workbook": identity})
            _audit(conn, version_id, "publish", {"previous_version_id": None, "workbook": identity, "added": ids})
            return {"state": "published", "project_id": project_id, "version_id": version_id, "point_count": len(ids)}

    def backfill_workbook_geometry(
        self, name: str, data: DesignData, *, version_ids: list[str], apply: bool, expected_fingerprint: str = "",
    ) -> dict:
        identity = data.rules["source_workbook_identity"]
        keys = ("id", "code", "side", "source_sheet", "source_row", "quantity", "mileage_m", "owner_station_id", "auxiliary_id")
        expected = {p["id"]: tuple(p.get(key) for key in keys) for p in data.points}
        tracks = {row["id"]: row["source_tracks"] for row in data.auxiliary if row.get("source_tracks")}
        bindings = {side: getattr(data, side)["source_projection_chainage_segments"] for side in ("left", "right")
                    if getattr(data, side).get("source_projection_chainage_segments")}
        if not (tracks or bindings) or not version_ids or len(set(version_ids)) != len(version_ids):
            raise ApDesignError("AP_DESIGN_NO_WORKBOOK_GEOMETRY", "缺少可核验的几何资料或目标版本", 422)
        with self._transaction(write=apply) as conn:
            if not _connection_has_schema(conn):
                raise ApDesignError("AP_DESIGN_PROJECT_NOT_FOUND", "找不到设计项目", 404)
            plans = []
            for version_id in sorted(version_ids):
                row = conn.execute(
                    "SELECT v.* FROM rail_ap_design_version v JOIN rail_ap_design_project p ON v.project_id = p.id "
                    "WHERE p.name = ? AND v.id = ?", (name, version_id),
                ).fetchone()
                if row is None:
                    raise ApDesignError("AP_DESIGN_VERSION_NOT_FOUND", "找不到指定版本", 404)
                metadata = json.loads(row["data_json"])
                prior = metadata["rules"].get("source_workbook_identity", {})
                points = _points(conn, version_id)
                actual = {p["id"]: tuple(p.get(key) for key in keys) for p in points}
                if (any(prior.get(key) != identity[key] for key in ("sha256", "source_version"))
                        or actual != expected or metadata.get("chainages", []) != data.chainages):
                    raise ApDesignError("AP_DESIGN_SOURCE_CONFLICT", "工作簿或已保存版本与原始点位、断链不一致", 409)
                lines = {item["id"]: item for item in metadata["auxiliary"]}
                if tracks.keys() - lines.keys():
                    raise ApDesignError("AP_DESIGN_SOURCE_CONFLICT", "已保存版本的辅助线路与工作簿不一致", 409)
                for uid, values in tracks.items():
                    if lines[uid].get("source_tracks") not in (None, values):
                        raise ApDesignError("AP_DESIGN_SOURCE_CONFLICT", "已有辅助线路资料与工作簿不一致", 409)
                    lines[uid]["source_tracks"] = values
                for side, values in bindings.items():
                    scope = metadata[side]
                    if scope.get("source_projection_chainage_segments") not in (None, values):
                        raise ApDesignError("AP_DESIGN_SOURCE_CONFLICT", "已有断链投影资料与工作簿不一致", 409)
                    scope["source_projection_chainage_segments"] = values
                plans.append((row, points, _json(metadata)))
            fingerprint = hashlib.sha256(_json({
                "sha256": identity["sha256"], "tracks": tracks, "bindings": bindings,
                "versions": [(dict(row), points) for row, points, _ in plans],
            }).encode("utf-8")).hexdigest()
            if apply and fingerprint != expected_fingerprint:
                raise ApDesignError("AP_DESIGN_STALE_REVISION", "补录预览已失效，请重新核对", 409)
            changed = []
            for row, points, updated in plans:
                if updated == row["data_json"]:
                    continue
                changed.append({"id": row["id"], "number": row["number"], "revision": row["revision"], "point_count": len(points)})
                if apply:
                    conn.execute("UPDATE rail_ap_design_version SET data_json = ?, revision = revision + 1 WHERE id = ?",
                                 (updated, row["id"]))
                    _audit(conn, row["id"], "save", {
                        "kind": "workbook_source_geometry_backfill", "source_sha256": identity["sha256"],
                        "operator": identity.get("imported_by", ""), "source_version": identity["source_version"],
                        "auxiliary_track_count": sum(map(len, tracks.values())),
                        "segment_binding_count": sum(map(len, bindings.values())),
                    })
            return {"state": "geometry_backfilled" if apply else "geometry_backfill_preview", "fingerprint": fingerprint,
                    "versions": changed, "source_tracks": tracks, "source_projection_chainage_segments": bindings}

    def create_version(self, project_id: str, base_version_id: str) -> DesignWorkspace:
        with self._transaction(write=True) as conn:
            project = _project(conn, project_id)
            latest = conn.execute(
                "SELECT id, number FROM rail_ap_design_version WHERE project_id = ? ORDER BY number DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            base_id = base_version_id or project.published_version_id or latest["id"]
            base = _version(conn, project_id, base_id)
            version_id = _insert_version(conn, project_id, latest["number"] + 1, base["data_json"])
            conn.execute(
                "INSERT INTO rail_ap_design_point(version_id, point_id, project_id, position, data_json) "
                "SELECT ?, point_id, project_id, position, data_json FROM rail_ap_design_point WHERE version_id = ?",
                (version_id, base_id),
            )
            _audit(conn, version_id, "fork", {"base_version_id": base_id})
            return _workspace(conn, project_id, version_id)

    def save(self, project_id: str, version_id: str, revision: int, data: DesignData) -> DesignWorkspace:
        from netconsole.core.ap_design_geometry import assign_intervals, engineering_references
        from netconsole.core.ap_design_workflow import engineering_impact, engineering_workflow_error

        updated = data.model_dump()
        if error := engineering_references(updated) or engineering_workflow_error(updated):
            raise ApDesignError("AP_DESIGN_ENGINEERING_REFERENCE", error, 422)
        ids = _point_ids(data.points)
        with self._transaction(write=True) as conn:
            _project(conn, project_id)
            selected = _version(conn, project_id, version_id)
            _check_draft(selected, revision)
            stored = DesignData(**json.loads(selected["data_json"]), points=_points(conn, version_id))
            impact = engineering_impact(stored.model_dump(), updated)
            old_points = {point["id"]: point for point in stored.points}
            interval_fields = (
                "side", "direction", "mileage_m", "chainage_segment", "auxiliary_id", "interval_id",
                "interval_source", "from_station_id", "to_station_id",
            )
            candidates = [
                point for point in updated["points"]
                if point["id"] not in old_points
                or any(point.get(key) != old_points[point["id"]].get(key) for key in interval_fields)
            ]
            # Keep unrelated saved interval references intact during a point metadata edit.
            assign_intervals({**updated, "points": candidates}, project_id)
            data = DesignData(**updated)
            payload = _json(data.model_dump(exclude={"points"}))
            point_payloads = [_json(point) for point in data.points]
            if payload == _json(stored.model_dump(exclude={"points"})) and data.points == _points(conn, version_id):
                return _workspace(conn, project_id, version_id)
            conn.executemany(
                "INSERT INTO rail_ap_design_point_identity(id, project_id) VALUES (?, ?) ON CONFLICT(id) DO NOTHING",
                [(identifier, project_id) for identifier in ids],
            )
            conn.execute("DELETE FROM rail_ap_design_point WHERE version_id = ?", (version_id,))
            try:
                conn.executemany(
                    "INSERT INTO rail_ap_design_point(version_id, point_id, project_id, position, data_json) "
                    "VALUES (?, ?, ?, ?, ?)",
                    [(version_id, identifier, project_id, index, point_payloads[index])
                     for index, identifier in enumerate(ids)],
                )
            except sqlite3.IntegrityError as error:
                raise ApDesignError("AP_DESIGN_FOREIGN_POINT", "设计点位 UUID 已归属于另一项目") from error
            conn.execute(
                "UPDATE rail_ap_design_version SET revision = revision + 1, data_json = ? WHERE id = ?",
                (payload, version_id),
            )
            previous_review = self._saved_review(conn, version_id)
            impact["affected_point_ids"] = sorted(
                (set(previous_review["affected_point_ids"]) | set(impact["affected_point_ids"])) & set(ids)
            )
            impact["changed_sections"] = sorted(set(previous_review["changed_sections"]) | set(impact["changed_sections"]))
            _audit(conn, version_id, "save", {"revision": revision + 1, "point_count": len(ids), "engineering_review": impact})
            return _workspace(conn, project_id, version_id)

    def check_draft(self, project_id: str, version_id: str, revision: int) -> None:
        with self._transaction() as conn:
            _project(conn, project_id)
            _check_draft(_version(conn, project_id, version_id), revision)

    @staticmethod
    def _saved_review(conn, version_id):
        row = conn.execute(
            "SELECT details_json FROM rail_ap_design_audit WHERE version_id = ? AND action = 'save' ORDER BY id DESC LIMIT 1",
            (version_id,),
        ).fetchone()
        details = json.loads(row["details_json"]) if row else {}
        return details.get("engineering_review", {"changed_sections": [], "affected_point_ids": []})

    def engineering_context(self, project_id, version_id):
        with self._transaction() as conn:
            _project(conn, project_id)
            version = _version(conn, project_id, version_id)
            review = self._saved_review(conn, version_id) if version["status"] == "draft" else {
                "changed_sections": [], "affected_point_ids": [],
            }
            return DesignData(**json.loads(version["data_json"])), review

    def publish_preview(self, project_id: str, version_id: str, revision: int) -> DesignPublishPreview:
        with self._transaction() as conn:
            project = _project(conn, project_id)
            row = _version(conn, project_id, version_id)
            _check_draft(row, revision)
            previous_id = project.published_version_id
            prior = _version(conn, project_id, previous_id)["data_json"] if previous_id else None
            changed_station_ids = _changed_station_ids(prior, row["data_json"]) if prior else set()
            delta = _publish_diff(conn, version_id, previous_id, changed_station_ids)
            delta.engineering_changes = _validate_engineering_publication(conn, row, version_id, prior)
            delta.review_point_ids = self._saved_review(conn, version_id)["affected_point_ids"]
            return delta

    def publish(self, project_id: str, version_id: str, request: DesignPublish) -> DesignWorkspace:
        with self._transaction(write=True) as conn:
            project = _project(conn, project_id)
            row = _version(conn, project_id, version_id)
            if row["status"] == "published" and project.published_version_id == version_id and row["revision"] == request.revision + 1:
                prior = conn.execute(
                    "SELECT details_json FROM rail_ap_design_audit WHERE version_id = ? AND action = 'publish'",
                    (version_id,),
                ).fetchone()
                if prior and json.loads(prior["details_json"])["previous_version_id"] == (request.expected_published_version_id or None):
                    return _workspace(conn, project_id, version_id)
            _check_draft(row, request.revision)
            previous_id = project.published_version_id
            if previous_id != (request.expected_published_version_id or None):
                raise ApDesignError("AP_DESIGN_STALE_PUBLICATION", "当前发布版本已变更，请重新预览")
            prior = _version(conn, project_id, previous_id)["data_json"] if previous_id else None
            changed_station_ids = _changed_station_ids(prior, row["data_json"]) if prior else set()
            delta = _publish_diff(conn, version_id, previous_id, changed_station_ids)
            changed_engineering = _validate_engineering_publication(conn, row, version_id, prior)
            if previous_id:
                previous = {point["id"]: point for point in _points(conn, previous_id)}
                review_ids = {point["id"] for point in (*delta.removed, *delta.added)}
                review_ids.update(
                    point["id"] for point in delta.changed
                    if _uses_station_ids(point, changed_station_ids)
                    or any(point.get(key) != previous[point["id"]].get(key) for key in _MATERIAL_POINT_FIELDS)
                )
                conn.executemany(
                    "UPDATE rail_ap_design_association SET review_required = 1, updated_at = ? "
                    "WHERE point_id = ? AND status = 'active'",
                    [(_now(), identifier) for identifier in review_ids],
                )
                conn.execute("UPDATE rail_ap_design_version SET status = 'archived' WHERE id = ?", (previous_id,))
            conn.execute(
                "UPDATE rail_ap_design_version SET status = 'published', revision = revision + 1 WHERE id = ?",
                (version_id,),
            )
            conn.execute("UPDATE rail_ap_design_project SET published_version_id = ? WHERE id = ?", (
                version_id, project_id,
            ))
            _audit(conn, version_id, "publish", {
                "previous_version_id": previous_id,
                "added": [point["id"] for point in delta.added],
                "changed": [point["id"] for point in delta.changed],
                "removed": [point["id"] for point in delta.removed],
                "engineering_changes": changed_engineering,
                "review_point_ids": self._saved_review(conn, version_id)["affected_point_ids"],
            })
            return _workspace(conn, project_id, version_id)

    def published_points(
        self, station_uid: str = "", interval_ids: tuple[str, ...] = (), point_id: str = "",
    ) -> list[PublishedDesignPoint]:
        from netconsole.core.ap_design_geometry import geometry_interval_names, geometry_name

        with self._transaction() as conn:
            if not _connection_has_schema(conn):
                if point_id:
                    raise ApDesignError("AP_DESIGN_STALE_POINT", "点位不再属于当前有效发布版本")
                return []
            versions = conn.execute(
                "SELECT v.id, v.project_id, v.number, v.data_json FROM rail_ap_design_project p "
                "JOIN rail_ap_design_version v ON v.id = p.published_version_id ORDER BY p.name, p.id"
            ).fetchall()
            links = {}
            for row in conn.execute(
                f"SELECT {_LINK_COLUMNS}, (SELECT json_extract(h.after_json, '$._audit.design_snapshot.formal_interval_uid') "
                "FROM rail_ap_design_association_history h WHERE h.ap_uuid = a.ap_uuid "
                "AND json_extract(h.after_json, '$.id') = a.id ORDER BY h.id DESC LIMIT 1) AS confirmed_interval "
                ", NOT EXISTS (SELECT 1 FROM ac_fit_ap_resources r WHERE r.ap_uuid=a.ap_uuid) AS device_missing "
                "FROM rail_ap_design_association a WHERE status = 'active'"
            ):
                fields = dict(row)
                confirmed_interval = fields.pop("confirmed_interval") or ""
                device_missing = bool(fields.pop("device_missing"))
                links[row["point_id"]] = (DesignAssociation(**fields), confirmed_interval, device_missing)
            result = []
            for version in versions:
                station_by_id, org_uids = _station_map(version["data_json"])
                points = _points(conn, version["id"], point_id)
                names = geometry_interval_names(json.loads(version["data_json"]), version["project_id"]) if any(
                    point.get("interval_source") == "design_geometry" for point in points
                ) else {}
                for point in points:
                    if not point.get("active", True):
                        continue
                    owner = station_by_id.get(str(point.get("owner_station_id") or ""), {})
                    station = station_by_id.get(str(point.get("station_id") or ""), {})
                    lower = station_by_id.get(str(point.get("from_station_id") or ""), {})
                    higher = station_by_id.get(str(point.get("to_station_id") or ""), {})
                    owner_uid, station_point_uid, lower_uid, higher_uid = (
                        _org_uid(station_row, org_uids) for station_row in (owner, station, lower, higher)
                    )
                    if station_uid and (
                        station_uid not in (owner_uid, station_point_uid, lower_uid, higher_uid)
                        and point.get("interval_id") not in interval_ids
                    ):
                        continue
                    link, confirmed_interval, device_missing = links.get(point["id"], (None, "", False))
                    result.append(PublishedDesignPoint(
                        project_id=version["project_id"], version_id=version["id"], version_number=version["number"],
                        point=point, from_station_uid=lower_uid, to_station_uid=higher_uid,
                        owner_station_uid=owner_uid, owner_station_name=str(owner.get("name") or ""),
                        physical_interval_label=geometry_name(point, names),
                        association=link, association_device_missing=device_missing,
                        confirmed_formal_interval_uid=confirmed_interval,
                    ))
            if point_id and not result:
                raise ApDesignError("AP_DESIGN_STALE_POINT", "点位不再属于当前有效发布版本")
            return result

    def association_history(self, ap_uuid: str) -> DesignAssociationHistory:
        with self._transaction() as conn:
            return _association_history(conn, ap_uuid)

    def change_association(self, ap_uuid: str, request: DesignAssociationRequest) -> DesignAssociationHistory:
        return self.change_associations([(ap_uuid, request)])[0]

    def change_associations(
        self, requests: list[tuple[str, DesignAssociationRequest]], *, formal_intervals: dict | None = None,
    ) -> list[DesignAssociationHistory]:
        with self._transaction(write=True) as conn:
            results = []
            for ap_uuid, request in requests:
                try:
                    results.append(self._change_association(conn, ap_uuid, request, formal_intervals or {}))
                except ApDesignError as exc:
                    if len(requests) == 1:
                        raise
                    raise ApDesignError(exc.code, f"设备 {ap_uuid}：{exc}", exc.status) from exc
            return results

    def _change_association(
        self, conn: sqlite3.Connection, ap_uuid: str, request: DesignAssociationRequest, formal_intervals: dict,
    ) -> DesignAssociationHistory:
        if not _connection_has_schema(conn):
            raise ApDesignError("AP_DESIGN_NO_PUBLISHED_VERSION", "请先发布设计版本")
        before = _active_association(conn, ap_uuid)
        if (before.id if before else "") != request.expected_association_id:
            raise ApDesignError("AP_DESIGN_STALE_ASSOCIATION", "设计关联已变更，请刷新后重试")
        if request.action == "link" and before is not None:
            raise ApDesignError("AP_DESIGN_ALREADY_LINKED", "实际 AP 已关联设计点位")
        if request.action != "link" and before is None:
            raise ApDesignError("AP_DESIGN_ASSOCIATION_MISSING", "实际 AP 没有可操作的活动关联", 404)

        replaced = None
        if request.expected_replaced_association_id and (request.action != "link" or not request.reason.strip()):
            raise ApDesignError("AP_DESIGN_REPLACEMENT_INVALID", "更换实际 AP 需要选择未关联设备并填写原因", 422)
        version_id = ""
        interval = {}
        migration = None
        if request.action in {"link", "replace"}:
            actual_ap = conn.execute(
                "SELECT e.ap_name FROM ap_entities e WHERE e.ap_uuid = ? AND EXISTS "
                "(SELECT 1 FROM ac_fit_ap_resources r WHERE r.ap_uuid = e.ap_uuid)", (ap_uuid,),
            ).fetchone()
            if actual_ap is None:
                raise ApDesignError("AP_DESIGN_ACTUAL_AP_NOT_FOUND", "找不到选中的实际 FIT-AP", 404)
            published = conn.execute(
                "SELECT p.version_id, p.data_json, v.data_json AS version_data FROM rail_ap_design_point p "
                "JOIN rail_ap_design_project j ON j.id = p.project_id AND j.published_version_id = p.version_id "
                "JOIN rail_ap_design_version v ON v.id = p.version_id "
                "WHERE p.point_id = ?", (request.point_id,),
            ).fetchone()
            point = json.loads(published["data_json"]) if published is not None else {}
            if published is None or not point.get("active", True):
                raise ApDesignError("AP_DESIGN_STALE_POINT", "选中点位不在当前有效发布版本中")
            if not str(point.get("code") or "").strip() or point.get("quantity", 1) != 1:
                raise ApDesignError("AP_DESIGN_POINT_NOT_INDIVIDUAL", "未编号或合计数量记录不能关联单台实际 AP", 422)
            version_id = published["version_id"]
            if request.station_uid:
                stations, counts = _station_map(published["version_data"])
                owner = stations.get(point.get("owner_station_id") or point.get("station_id"), {})
                if _org_uid(owner, counts) != request.station_uid:
                    actual_station = conn.execute("SELECT official_name FROM rail_infra_node WHERE node_uid=?", (request.station_uid,)).fetchone()
                    design_station = conn.execute("SELECT official_name FROM rail_infra_node WHERE node_uid=?", (_org_uid(owner, counts),)).fetchone()
                    raise ApDesignError(
                        "AP_DESIGN_WRONG_STATION", f"实际 AP {actual_ap[0] or ap_uuid}（{actual_station[0] if actual_station else request.station_uid}）"
                        f"与设计 AP {point['code']}（{design_station[0] if design_station else owner.get('name') or '待确认'}）归属站冲突",
                    )
            if version_id != request.expected_published_version_id:
                raise ApDesignError("AP_DESIGN_STALE_PUBLICATION", "点位发布版本已变更，请刷新后重试")
            interval = formal_intervals.get((version_id, request.point_id), {})
            if before and before.point_id == request.point_id:
                previous = _association_history(conn, ap_uuid)
                snapshot = next((event.design_snapshot for event in previous.history if event.after and event.after.id == before.id), None) or {}
                old_uid, new_uid = snapshot.get("formal_interval_uid"), interval.get("formal_interval_uid")
                endpoints = snapshot.get("formal_endpoint_uids")
                new_endpoints = interval.get("formal_endpoint_uids")
                if old_uid and old_uid == new_uid and endpoints and new_endpoints and endpoints != new_endpoints:
                    raise ApDesignError("AP_DESIGN_INTERVAL_ENDPOINTS_CHANGED", "正式区间起止节点已变化，请先核对工程关系")
                if old_uid and old_uid != new_uid:
                    if not endpoints:
                        version = conn.execute("SELECT data_json FROM rail_ap_design_version WHERE id=?", (before.version_id,)).fetchone()
                        station_rows, counts = _station_map(version[0])
                        endpoints = sorted(_org_uid(station_rows.get(snapshot.get(key), {}), counts)
                                           for key in ("from_station_id", "to_station_id"))
                    if (not new_uid or not all(endpoints) or endpoints != new_endpoints
                            or request.migration_from_uid != old_uid or request.migration_to_uid != new_uid
                            or not request.migration_evidence.strip() or not request.reason.strip()):
                        raise ApDesignError("AP_DESIGN_INTERVAL_MIGRATION_REQUIRED", "正式区间身份变化须核对同一物理端点及迁移依据后确认")
                    migration = {"from_uid": old_uid, "to_uid": new_uid, "evidence": request.migration_evidence.strip()}
            if (request.migration_from_uid or request.migration_to_uid or request.migration_evidence) and not migration:
                raise ApDesignError("AP_DESIGN_INTERVAL_MIGRATION_STALE", "区间迁移当前状态已变化，请刷新预览")
            if before and before.point_id == request.point_id and before.version_id == version_id and not before.review_required:
                history = _association_history(conn, ap_uuid)
                snapshot = next((event.design_snapshot for event in history.history if event.after and event.after.id == before.id), None)
                if all((snapshot or {}).get(key) == value for key, value in interval.items()):
                    return history
            occupied = conn.execute(
                f"SELECT {_LINK_COLUMNS} FROM rail_ap_design_association WHERE point_id = ? AND status = 'active'",
                (request.point_id,),
            ).fetchone()
            if request.expected_replaced_association_id:
                if not occupied or occupied["id"] != request.expected_replaced_association_id:
                    raise ApDesignError("AP_DESIGN_STALE_ASSOCIATION", "设计关联已变更，请刷新后重试")
                replaced = DesignAssociation(**dict(occupied))
            elif occupied and occupied["ap_uuid"] != ap_uuid:
                raise ApDesignError("AP_DESIGN_POINT_OCCUPIED", "设计点位已关联另一台实际 AP")

        now = _now()
        after = None
        if replaced:
            conn.execute("UPDATE rail_ap_design_association SET status = 'replaced', updated_at = ? WHERE id = ?",
                         (now, replaced.id))
        if before is not None:
            status = {"replace": "replaced", "close": "closed", "unlink": "unlinked"}[request.action]
            conn.execute("UPDATE rail_ap_design_association SET status = ?, updated_at = ? WHERE id = ?", (
                status, now, before.id,
            ))
            after = before.model_copy(update={"status": status, "updated_at": now})
        if version_id:
            after = DesignAssociation(
                id=str(uuid4()), ap_uuid=ap_uuid, point_id=request.point_id, version_id=version_id,
                status="active", review_required=False, created_at=now, updated_at=now,
            )
            conn.execute(
                "INSERT INTO rail_ap_design_association(id, point_id, version_id, ap_uuid, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'active', ?, ?)",
                (after.id, after.point_id, version_id, ap_uuid, now, now),
            )
        previous = replaced or before
        action = "replace" if replaced else request.action
        audit_after = after.model_dump() if after else {}
        prior_design = None
        prior_interval = {}
        if previous:
            history = _association_history(conn, previous.ap_uuid)
            stored = next((event.design_snapshot for event in history.history if event.after and event.after.id == previous.id), None)
            prior_interval = {key: stored[key] for key in _FORMAL_SNAPSHOT_FIELDS if stored and key in stored}
            saved = conn.execute(
                "SELECT data_json FROM rail_ap_design_point WHERE version_id = ? AND point_id = ?",
                (previous.version_id, previous.point_id),
            ).fetchone()
            prior_design = json.loads(saved["data_json"]) if saved else None
        design = point if version_id else prior_design
        snapshot_fields = (
            "id", "code", "side", "direction", "mileage_m", "chainage_prefix", "interval_id",
            "auxiliary_id", "owner_station_id", "from_station_id", "to_station_id",
        )
        audit_after["_audit"] = {
            "actor": "desktop-session", "reason": request.reason.strip(),
            "design_snapshot": {
                **{key: design.get(key) for key in snapshot_fields}, **(interval if version_id else prior_interval),
                **({"interval_migration": migration} if migration else {}),
            } if design else None,
            "before_design_snapshot": {**{key: prior_design.get(key) for key in snapshot_fields}, **prior_interval} if prior_design else None,
        }
        event = (action, previous.model_dump_json() if previous else None,
                 json.dumps(audit_after, ensure_ascii=False), now)
        conn.executemany(
            "INSERT INTO rail_ap_design_association_history(ap_uuid, action, before_json, after_json, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            [(uid, *event) for uid in ([ap_uuid, replaced.ap_uuid] if replaced else [ap_uuid])],
        )
        return _association_history(conn, ap_uuid)
