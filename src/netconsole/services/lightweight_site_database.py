"""Materialize a fresh lightweight site database from the frozen export snapshot."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.core.ap_design_schema import AP_DESIGN_BASELINE_SCHEMA, AP_DESIGN_SCHEMA
from netconsole.core.database import Database
from netconsole.core.sqlite_utils import configure_sqlite_connection
from netconsole.models.device_address import InvalidDeviceAddressError, normalize_ip_address
from netconsole.repositories.ap_identity_repository import ApIdentityRepository


_DESIGN = {
    "rail_ap_design_schema", "rail_ap_design_project", "rail_ap_design_version",
    "rail_ap_design_point_identity", "rail_ap_design_point", "rail_ap_design_audit",
    "rail_ap_design_association", "rail_ap_design_association_history",
    "rail_ap_design_baseline", "rail_ap_design_baseline_audit",
}
_AP_DESIGN_BASELINE_TABLES = frozenset({
    "rail_ap_design_baseline", "rail_ap_design_baseline_audit",
})
_AP_DESIGN_LEGACY_TABLES = frozenset(_DESIGN - _AP_DESIGN_BASELINE_TABLES)
_SCOPED = {
    "rail_infra_node": "node_uid IN scope_nodes",
    "rail_infra_node_name": "node_uid IN scope_nodes",
    "rail_infra_node_layout": "node_uid IN scope_nodes",
    "rail_infra_relation_state": "relation_type='organization_node' AND source_uid IN scope_nodes",
    "rail_infra_relation_history": "relation_type='organization_node' AND source_uid IN scope_nodes",
    "rail_infra_relation_audit": """operation='organization_node' AND json_valid(payload_json)
        AND json_extract(payload_json,'$.uid') IN scope_nodes""",
    "ap_extension_points": """(belong_type='__base_station__' AND json_valid(raw_payload_json)
        AND json_extract(raw_payload_json,'$.node_uid') IN scope_nodes)
        OR (belong_type='__base_section__' AND json_valid(raw_payload_json)
        AND json_extract(raw_payload_json,'$.start_node_uid') IN scope_nodes
        AND json_extract(raw_payload_json,'$.end_node_uid') IN scope_nodes)""",
}
_TRACKSIDE_PLANNING_TABLES = frozenset({
    "ac_station_ap_capacity", "ac_trackside_ap_plan", "ac_trackside_ap_plan_settings",
    "rail_ap_vlan_plans", "rail_ap_vlan_groups", "rail_ap_vlan_group_members",
    "rail_ap_vlan_assignments", "rail_ap_vlan_allocations",
})
ENGINEERING_TABLES = frozenset(_DESIGN | _SCOPED.keys() | _TRACKSIDE_PLANNING_TABLES)

MIGRATION_SCHEMA_VERSION = 3
_ORGANIZATION = frozenset({
    "rail_infra_node", "rail_infra_node_name", "rail_infra_node_layout",
    "rail_infra_project", "rail_infra_node_project", "rail_infra_device_project",
    "rail_infra_device_link", "rail_infra_device_section", "rail_infra_ac_service",
    "rail_infra_train", "rail_infra_train_mr", "rail_infra_ap_assignment",
    "rail_infra_relation_state", "rail_infra_relation_history",
})
# Only columns used by the local device and engineering views. Credentials or
# arbitrary new columns in the source schema never become transport fields.
_PROJECTED_COLUMNS = {
    "devices": tuple("""
        id device_uuid name system_name mac_address location group_id
        device_vendor device_type work_scope_status work_scope_reason work_scope_updated_at
        work_scope_updated_by primary_address backup_address protocol port
        username password ssh_username ssh_password telnet_username telnet_password
        tunnel1_username tunnel1_password tunnel2_username tunnel2_password snmp_ro_community
        ssh_enabled ssh_port telnet_enabled telnet_port snmp_enabled snmp_v1_enabled snmp_v2c_enabled
        snmp_port snmp_timeout_ms snmp_retries https_port remark created_at updated_at
    """.split()),
    "device_facts": tuple("""
        id device_uuid sysname model serial_number mac_address software_version bootrom_version
        vendor uptime collected_at updated_at
    """.split()),
    "device_interfaces": tuple("""
        id site_id device_uuid interface_name link_status admin_status physical_status protocol_status
        speed interface_type port_status port_mode pvid native_vlan tagged_vlans untagged_vlans
        description ip_address mac_address vlan collected_at updated_at last_seen_at source_revision
    """.split()),
    "device_lldp_neighbors": tuple("""
        id site_id device_uuid local_interface scope neighbor_sysname neighbor_mac neighbor_interface
        neighbor_ip neighbor_device_uuid collected_at updated_at last_seen_at source_revision
    """.split()),
    "device_optical_modules": tuple("""
        id site_id device_uuid interface_name rx_power tx_power module_model module_serial_number module_vendor
        status collected_at updated_at last_seen_at source_revision
    """.split()),
    "ac_fit_ap_optical": tuple("""
        id ac_device_uuid ap_uuid ap_name ap_mac ap_ip site lldp_neighbor lldp_source lldp_confidence
        lldp_collected_at lldp_local_interface lldp_local_interface_normalized lldp_neighbor_name
        lldp_neighbor_mac lldp_neighbor_mac_normalized lldp_neighbor_interface lldp_match_status
        neighbor_interface neighbor_mac neighbor_device_name optical_interface optical_interface_normalized
        link_match_status source neighbor_name neighbor_rx_power interface_name tx_power rx_power
        optical_alarm_status status module_model module_serial_number module_vendor collected_at updated_at
    """.split()),
    "ac_fit_ap_resources": tuple("""
        id ac_device_uuid ap_uuid ap_name apid ap_ip ap_mac model serial_number serial_identity_key
        state state_raw state_display
        group_name online_time connection_ip connection_state connection_time
        site_key site lldp_neighbor lldp_source lldp_confidence
        lldp_collected_at lldp_local_interface lldp_local_interface_normalized lldp_neighbor_name
        lldp_neighbor_mac lldp_neighbor_mac_normalized lldp_neighbor_interface lldp_match_status
        optical_interface optical_interface_normalized optical_rx_power optical_tx_power
        optical_collected_at optical_match_status collected_at updated_at
    """.split()),
}
_MIGRATION_TABLES = frozenset(_DESIGN | _ORGANIZATION | _PROJECTED_COLUMNS.keys() | {
    "ap_extension_points", "device_groups", "ap_optical_treatment", "ap_optical_treatment_events",
    "trackside_ap_optical_lifecycle",
} | _TRACKSIDE_PLANNING_TABLES)
_INITIALIZED_RUNTIME_ROWS = (
    "device_interface_retention_meta", "device_lldp_retention_meta", "device_optical_retention_meta",
    "device_fact_retention_meta", "fit_ap_resource_retention_meta", "fit_ap_unauthenticated_retention_meta",
    "station_online_summary_retention_meta", "fit_ap_lldp_retention_meta", "optical_retention_meta",
    "fit_ap_radio_retention_meta",
)
_SITE_SCOPED = frozenset({
    "device_groups", "ap_extension_points", "ap_optical_treatment", "ap_optical_treatment_events",
    "trackside_ap_optical_lifecycle",
    "device_interfaces", "device_lldp_neighbors", "device_optical_modules",
})
# These facts were historically written with the per-database scope key "site".
_LEGACY_LOCAL_SCOPE_TABLES = frozenset({
    "ap_extension_points", "device_interfaces", "device_lldp_neighbors",
    "device_optical_modules", "ap_optical_treatment", "ap_optical_treatment_events",
})

_BUSINESS_KEYS = {
    "rail_infra_node": ("node_type", "code"),
    "devices": ("device_uuid",),
    "device_groups": ("site_id", "name"),
    "device_facts": ("device_uuid",),
    "device_interfaces": ("device_uuid", "interface_name"),
    "ac_fit_ap_resources": ("ac_device_uuid", "ap_uuid"),
    "ap_optical_treatment": ("site_id", "ap_identity"),
    "ap_optical_treatment_events": ("event_uuid",),
    "trackside_ap_optical_lifecycle": ("site_id", "ap_uuid", "optical_interface"),
    "rail_ap_design_project": ("name",),
    "rail_ap_design_version": ("project_id", "number"),
    "ap_extension_points": ("belong_type", "section_id"),
    "ac_station_ap_capacity": ("site_name",),
    "ac_trackside_ap_plan": ("mode", "station_name"),
    "rail_ap_vlan_plans": ("line_id",),
    "rail_ap_vlan_groups": ("line_id", "group_code"),
    "rail_ap_vlan_group_members": ("group_id", "station_id"),
    "rail_ap_vlan_assignments": ("assignment_type", "target_id"),
    "rail_ap_vlan_allocations": ("ap_id",),
}
_LOCAL_EVENT_IDS = frozenset({
    "rail_ap_design_audit", "rail_ap_design_association_history", "rail_ap_design_baseline_audit",
})


def merge_engineering(
    incoming: Path, target: Path, *, apply: bool, package_id: str,
    expected_preview: str = "", migration: bool = False,
    before_commit: Callable[[sqlite3.Connection], None] | None = None,
) -> dict:
    """Compare stable records and apply only an unambiguous engineering update."""
    mode = "rw" if apply else "ro"
    with closing(sqlite3.connect(target.resolve().as_uri() + f"?mode={mode}", uri=True)) as conn, conn:
        conn.row_factory = sqlite3.Row
        configure_sqlite_connection(conn, foreign_keys=True)
        if before_commit is not None:
            conn.execute("PRAGMA main.synchronous=FULL")
        if not apply:
            conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("ATTACH DATABASE ? AS package", (incoming.resolve().as_uri() + "?mode=ro",))
        conn.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        conn.execute("PRAGMA defer_foreign_keys=ON")
        existing = {row[0] for row in conn.execute("SELECT name FROM main.sqlite_schema WHERE type='table'")}
        available = {row[0] for row in conn.execute("SELECT name FROM package.sqlite_schema WHERE type='table'")}
        missing_design = _DESIGN - existing
        baseline_upgrade = (
            bool(_AP_DESIGN_BASELINE_TABLES & available - existing)
            and _AP_DESIGN_LEGACY_TABLES <= existing
        )
        planned = []
        updates = []
        conflicts = []
        device_conflict_counts: dict[str, int] = {}
        pending = []
        publications = []
        review_points = set()
        table_scope = _MIGRATION_TABLES if migration else ENGINEERING_TABLES
        target_scope = target.parent.parent.name
        for table in sorted(table_scope & available):
            schema = conn.execute(f'PRAGMA package.table_info("{table}")').fetchall()
            keys = tuple(row["name"] for row in sorted(schema, key=lambda row: row["pk"]) if row["pk"])
            columns = tuple(row["name"] for row in schema)
            target_columns = tuple(row["name"] for row in conn.execute(f'PRAGMA main.table_info("{table}")'))
            if not keys or not all(field.isidentifier() for field in columns):
                conflicts.append(f"{table}：工程包表结构无效")
                continue
            if table not in existing and not (
                (table in _DESIGN and missing_design == _DESIGN)
                or (table in _AP_DESIGN_BASELINE_TABLES and baseline_upgrade)
            ):
                conflicts.append(f"{table}：目标局点缺少兼容表")
                continue
            if table in existing and target_columns != columns:
                conflicts.append(f"{table}：列结构不兼容")
                continue
            if migration and table in _PROJECTED_COLUMNS:
                columns = tuple(field for field in columns if field in _PROJECTED_COLUMNS[table])
            selected = ", ".join(f'"{field}"' for field in columns)
            order = ", ".join(f'"{field}"' for field in keys)
            rows = conn.execute(f'SELECT {selected} FROM package."{table}" ORDER BY {order}').fetchall()
            for item in rows:
                row = dict(item)
                if migration and table in _SITE_SCOPED and row.get("site_id"):
                    row["site_id"] = target_scope
                key = tuple(row[field] for field in keys)
                predicate = " AND ".join(f'"{field}" IS ?' for field in keys)
                local = conn.execute(f'SELECT * FROM main."{table}" WHERE {predicate}', key).fetchone() if table in existing else None
                if table in _LOCAL_EVENT_IDS:
                    fields = tuple(field for field in columns if field != "id")
                    where = " AND ".join(f'"{field}" IS ?' for field in fields)
                    if table in existing and conn.execute(f'SELECT 1 FROM main."{table}" WHERE {where}', tuple(row[field] for field in fields)).fetchone():
                        continue
                    planned.append((table, fields, tuple(row[field] for field in fields)))
                    continue
                if local is not None:
                    if all(local[field] == row[field] for field in columns):
                        continue
                    changes = {field for field in columns if local[field] != row[field]}
                    allowed = _publication_change(conn, table, local, row, changes)
                    if allowed:
                        updates.append((table, allowed, key[0]))
                        if table == "rail_ap_design_project":
                            delta, affected = _publication_delta(conn, local["published_version_id"], row["published_version_id"])
                            publications.append({"project_id": key[0], **delta})
                            review_points.update(affected)
                    elif table == "rail_ap_design_association" and changes <= {"review_required", "updated_at"}:
                        continue
                    elif migration and table == "devices" and keys == ("id",) and local["device_uuid"] and row["device_uuid"]:
                        # A no-op save only advances updated_at. Exact equality
                        # of every other field (including UUID) needs no write.
                        if changes == {"updated_at"}:
                            continue
                        # Device group/FK references and the integer key belong
                        # to this database. A shared number is not a shared device.
                        different = str(local["device_uuid"]).casefold() != str(row["device_uuid"]).casefold()
                        if different:
                            code = "DEVICE_LOCAL_ID_COLLISION"
                            reason = f"设备本地编号 {key[0]} 对应不同设备 UUID，已阻止覆盖或自动换号"
                            matches = conn.execute(
                                "SELECT id FROM main.devices WHERE device_uuid=? COLLATE BINARY LIMIT 2",
                                (row["device_uuid"],),
                            ).fetchall()
                            if len(matches) == 1 and matches[0]["id"] != key[0]:
                                reason += f"；包内编号 {key[0]} 的稳定 UUID 在接收端已有编号 {matches[0]['id']}"
                            conflicts.append(reason)
                        else:
                            code = "DEVICE_STABLE_UUID_CONTENT_CONFLICT"
                            conflicts.append(f"设备本地编号 {key[0]} 的稳定 UUID 相同，但资料内容不同，已阻止覆盖")
                        device_conflict_counts[code] = device_conflict_counts.get(code, 0) + 1
                    else:
                        conflicts.append(f"{table} {key}：相同 ID 内容不同")
                    continue
                business_keys = _BUSINESS_KEYS.get(table, ())
                if table in existing and business_keys and all(row[field] for field in business_keys):
                    where = " AND ".join(f'"{field}"=?' for field in business_keys)
                    classify_device = migration and table == "devices" and keys == ("id",)
                    projection = "id, device_uuid" if classify_device else "1"
                    owner = conn.execute(
                        f'SELECT {projection} FROM main."{table}" WHERE {where}',
                        tuple(row[field] for field in business_keys),
                    ).fetchone()
                    if owner is not None:
                        if classify_device and owner["device_uuid"] == row["device_uuid"] and owner["id"] != key[0]:
                            code = "DEVICE_STABLE_UUID_DIFFERENT_LOCAL_ID"
                            device_conflict_counts[code] = device_conflict_counts.get(code, 0) + 1
                            conflicts.append("同一稳定设备 UUID 在两端的本地编号不同，已阻止覆盖或自动换号")
                        else:
                            conflicts.append(f"{table} {key}：业务身份已被其他 ID 使用")
                        continue
                if table == "ap_extension_points" and row["belong_type"] == "__base_section__":
                    conflict = _interval_conflict(conn, row)
                    if conflict:
                        conflicts.append(f"正式区段 {row['section_id']}：{conflict}")
                        continue
                if table == "rail_ap_design_association" and row["status"] == "active":
                    if table in existing and conn.execute(
                        "SELECT 1 FROM main.rail_ap_design_association WHERE status='active' AND (ap_uuid=? OR point_id=?)",
                        (row["ap_uuid"], row["point_id"]),
                    ).fetchone():
                        conflicts.append(f"{table} {key}：设备或点位已有活动关联")
                        continue
                if (
                    migration and table == "ac_fit_ap_resources" and table in existing
                    and "serial_identity_key" in target_columns
                    and row.get("ac_device_uuid") and row.get("ap_uuid")
                ):
                    serial_key = fit_ap_serial_identity_key(row.get("serial_number"))
                    if serial_key and conn.execute(
                        "SELECT 1 FROM main.ac_fit_ap_resources "
                        "WHERE ac_device_uuid=? AND serial_identity_key=? AND ap_uuid<>? LIMIT 1",
                        (row["ac_device_uuid"], serial_key, row["ap_uuid"]),
                    ).fetchone():
                        conflicts.append("同一 AC 的 FIT-AP 序列号已归属另一设备，未导入或覆盖。")
                        continue
                insert_columns = columns
                if migration and table == "devices":
                    try:
                        address = normalize_ip_address(row["primary_address"], allow_empty=False)
                    except InvalidDeviceAddressError:
                        conflicts.append(f"{table} {key}：管理地址无效")
                        continue
                    if conn.execute("SELECT 1 FROM main.devices WHERE normalized_primary_address=?", (address,)).fetchone():
                        conflicts.append(f"{table} {key}：管理地址已被其他设备使用")
                        continue
                    insert_columns = (*columns, "normalized_primary_address")
                    row["normalized_primary_address"] = address
                planned.append((table, insert_columns, tuple(row[field] for field in insert_columns)))
        if "rail_ap_design_association" in available:
            pending = [row[0] for row in conn.execute(
                "SELECT DISTINCT a.ap_uuid FROM package.rail_ap_design_association a "
                "WHERE a.status='active' AND NOT EXISTS (SELECT 1 FROM main.ac_fit_ap_resources r WHERE r.ap_uuid=a.ap_uuid)"
                + (" AND NOT EXISTS (SELECT 1 FROM package.ac_fit_ap_resources r WHERE r.ap_uuid=a.ap_uuid)"
                   if migration and "ac_fit_ap_resources" in available else "")
            )]
        token = hashlib.sha256(json.dumps([package_id, planned, updates, publications, pending], sort_keys=True, default=str).encode()).hexdigest()
        if apply and expected_preview and expected_preview != token:
            conflicts.append("预览后的目标工程数据已变化，请重新检查")
        result = {"inserts": len(planned), "updates": len(updates), "conflicts": conflicts,
                  "unmatched_ap_refs": sorted(pending), "publications": publications, "preview_token": token}
        if device_conflict_counts:
            result["device_conflict_counts"] = device_conflict_counts
        if not apply or conflicts or not (planned or updates or before_commit):
            return result
        if baseline_upgrade:
            for statement in AP_DESIGN_BASELINE_SCHEMA:
                conn.execute(statement)
        if missing_design == _DESIGN and available.intersection(_DESIGN):
            for statement in AP_DESIGN_SCHEMA:
                conn.execute(statement)
        for table, field, key in sorted(updates, key=lambda update: update[0] != "rail_ap_design_version"):
            column, value = field
            conn.execute(f'UPDATE main."{table}" SET "{column}"=? WHERE id=?', (value, key))
        for table, columns, data in planned:
            fields = ", ".join(f'"{field}"' for field in columns)
            placeholders = ", ".join("?" for _ in columns)
            conn.execute(f'INSERT INTO main."{table}" ({fields}) VALUES ({placeholders})', data)
        if review_points:
            conn.executemany(
                "UPDATE rail_ap_design_association SET review_required=1 WHERE status='active' AND point_id=?",
                [(point,) for point in sorted(review_points)],
            )
        if "rail_infra_node" in available:
            conn.execute(
                "INSERT OR IGNORE INTO main.schema_metadata(key,value,created_at,updated_at) "
                "SELECT key,value,created_at,updated_at FROM package.schema_metadata "
                "WHERE key='rail_organization_initialized_v1' AND EXISTS (SELECT 1 FROM main.rail_infra_node)"
            )
        conn.execute(
            "INSERT INTO rail_infra_relation_audit(audit_id,site_id,operation,payload_json,created_at) "
            "VALUES (?, ?, 'lightweight_engineering_import', ?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
            (uuid4().hex, target.parent.parent.name, json.dumps({"package_id": package_id, **result})),
        )
        violations = conn.execute("PRAGMA main.foreign_key_check").fetchone()
        if violations:
            raise sqlite3.IntegrityError(f"工程数据外键校验失败：{violations[0]}")
        if before_commit is not None:
            before_commit(conn)
        return result


def _interval_conflict(conn, record):
    source = json.loads(record["raw_payload_json"])
    uid = source.get("interval_uid")
    if not uid:
        return "缺少共享区间 ID"
    start, end = source.get("start_node_uid"), source.get("end_node_uid")
    endpoints = {start, end}
    for (payload,) in conn.execute(
        "SELECT raw_payload_json FROM main.ap_extension_points WHERE belong_type='__base_section__' "
        "AND json_valid(raw_payload_json) AND (json_extract(raw_payload_json,'$.interval_uid')=? OR "
        "(json_extract(raw_payload_json,'$.start_node_uid') IN (?,?) AND json_extract(raw_payload_json,'$.end_node_uid') IN (?,?)))",
        (uid, start, end, start, end),
    ):
        existing = json.loads(payload)
        same_uid = existing.get("interval_uid") == uid
        same_endpoints = {existing.get("start_node_uid"), existing.get("end_node_uid")} == endpoints
        if same_uid and not same_endpoints:
            return "相同区间 ID 对应不同车站"
        if same_endpoints and not same_uid and source.get("path_code") == existing.get("path_code"):
            return "相同线路和端点已使用其他区间 ID"
        if same_uid and source.get("direction_role") == existing.get("direction_role"):
            return "区间方向已由其他区段占用"
    return ""


def _publication_delta(conn, before_id, after_id):
    def snapshot(schema, version):
        source = conn.execute(f"SELECT data_json FROM {schema}.rail_ap_design_version WHERE id=?", (version,)).fetchone()
        stations = {row["id"]: row for row in json.loads(source[0]).get("stations", [])}
        points = {row[0]: json.loads(row[1]) for row in conn.execute(
            f"SELECT point_id,data_json FROM {schema}.rail_ap_design_point WHERE version_id=?", (version,)
        )}
        return stations, points

    before_stations, before = snapshot("main", before_id)
    after_stations, after = snapshot("package", after_id)
    fields = ("code", "active", "mileage_m", "continuous_m", "direction", "interval_id", "owner_station_id")
    changes = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        delta = {field: [old.get(field), new.get(field)] for field in fields if old and new and old.get(field) != new.get(field)}
        old_name = before_stations.get((old or {}).get("owner_station_id"), {}).get("name")
        new_name = after_stations.get((new or {}).get("owner_station_id"), {}).get("name")
        if old_name != new_name:
            delta["station_name"] = [old_name, new_name]
        if old is None or new is None or delta:
            changes.append({"point_id": key, "kind": "added" if old is None else "removed" if new is None else "changed",
                            "code": (new or old).get("code"), "fields": delta})
    return {"before_version": before_id, "after_version": after_id, "points": changes}, {row["point_id"] for row in changes}


def _publication_change(conn, table, local, incoming, changes):
    if table == "rail_ap_design_version" and changes == {"status"}:
        if local["status"] == "published" and incoming["status"] == "archived":
            return ("status", "archived")
    if table == "rail_ap_design_project" and changes == {"published_version_id"}:
        old = conn.execute(
            "SELECT number, status FROM package.rail_ap_design_version WHERE id=?", (local["published_version_id"],)
        ).fetchone()
        new = conn.execute(
            "SELECT number, status FROM package.rail_ap_design_version WHERE id=?", (incoming["published_version_id"],)
        ).fetchone()
        if old and new and old["status"] == "archived" and new["status"] == "published" and old["number"] < new["number"]:
            return ("published_version_id", incoming["published_version_id"])
    return None


def engineering_difference(incoming: Path, existing: Path) -> str:
    """Check all imported engineering records without changing either site."""
    with closing(sqlite3.connect(incoming.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("ATTACH DATABASE ? AS existing", (existing.as_uri() + "?mode=ro",))
        conn.execute("BEGIN")
        for table in sorted(ENGINEERING_TABLES):
            if not conn.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone():
                continue
            if not conn.execute("SELECT 1 FROM existing.sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone():
                return table
            columns = [row[1] for row in conn.execute(f'PRAGMA main.table_info("{table}")')]
            if table in _LOCAL_EVENT_IDS:
                columns = [column for column in columns if column != "id"]
            selected = ", ".join(f'"{column}"' for column in columns)
            if conn.execute(
                f'SELECT {selected} FROM main."{table}" EXCEPT '
                f'SELECT {selected} FROM existing."{table}" LIMIT 1'
            ).fetchone():
                return table
        return ""


_TRACKSIDE_TABLES_V1 = (
    "ac_fit_ap_resources", "ap_extension_points", "ap_optical_treatment",
    "ap_optical_treatment_events", "trackside_ap_optical_lifecycle", "rail_infra_ap_assignment",
    "device_interfaces", "device_lldp_neighbors", "device_optical_modules", "ac_fit_ap_optical",
)
_TRACKSIDE_TABLES = (*sorted(_TRACKSIDE_PLANNING_TABLES), *_TRACKSIDE_TABLES_V1)


def _trackside_content(conn: sqlite3.Connection, *, schema_version: int = 2) -> str:
    digest = hashlib.sha256()
    tables = _TRACKSIDE_TABLES_V1 if schema_version == 1 else _TRACKSIDE_TABLES
    if schema_version not in {1, 2}:
        raise ValueError("不支持的轨旁 AP 业务快照版本")
    for table in tables:
        schema = conn.execute(f'PRAGMA main.table_info("{table}")').fetchall()
        primary_key = [row[1] for row in sorted(schema, key=lambda row: row[5]) if row[5]]
        order = ", ".join(f'"{column}"' for column in primary_key)
        digest.update((table + "\n").encode())
        for row in conn.execute(f'SELECT * FROM "{table}" ORDER BY {order}'):
            digest.update((json.dumps(tuple(row), ensure_ascii=False, separators=(",", ":")) + "\n").encode())
    return digest.hexdigest()


def validate_migration_database(path: Path, manifest: dict) -> None:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM main.sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*'"
        )}
        if not {"schema_metadata", *_TRACKSIDE_TABLES} <= tables:
            raise ValueError("迁移数据库缺少必要表")
        for table in sorted(tables):
            if not table.isidentifier():
                raise ValueError("迁移数据库含无效表名")
            if table not in _MIGRATION_TABLES and table != "schema_metadata":
                # APP initialization creates empty schema for compatibility.
                if conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
                    raise ValueError("迁移数据库含白名单外记录")
                continue
            columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
            if table in _MIGRATION_TABLES:
                count = conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
                if count != manifest["ap_design_engineering"]["counts"].get(table, 0):
                    raise ValueError("迁移数据库记录数量与清单不一致")
                _scan_json_columns(conn, table, columns)
        snapshot = manifest["trackside_snapshot"]
        snapshot_schema = snapshot.get("schema_version")
        content = _trackside_content(conn, schema_version=snapshot_schema)
        if (snapshot["source_site_id"] != manifest["site_id"] or snapshot_schema not in {1, 2}
                or snapshot["content_sha256"] != content or snapshot["business_revision"] != content
                or snapshot["snapshot_id"] != content or not snapshot["generated_at"]):
            raise ValueError("轨旁 AP 业务快照版本或哈希无效")
        if conn.execute("PRAGMA main.foreign_key_check").fetchone():
            raise ValueError("轻量包缺少关联记录")


_SENSITIVE_KEY = re.compile(r"(?:password|passwd|secret|token|privatekey|community|credential|authentication|authorization)", re.I)


def _has_sensitive_json(value: object) -> bool:
    if isinstance(value, dict):
        return any(
            (_SENSITIVE_KEY.search(re.sub(r"[^a-z]", "", field.lower())) and item not in (None, "", False))
            or _has_sensitive_json(item)
            for field, item in value.items()
        )
    if isinstance(value, list):
        return any(_has_sensitive_json(item) for item in value)
    return False


def _scan_json_columns(conn: sqlite3.Connection, table: str, columns) -> None:
    for field in sorted(field for field in columns if field.endswith("_json")):
        if not field.isidentifier():
            raise ValueError("迁移数据库含无效字段")
        for (value,) in conn.execute(f'SELECT "{field}" FROM main."{table}" WHERE "{field}" IS NOT NULL'):
            if value and _has_sensitive_json(json.loads(value)):
                raise ValueError(f"{table} 包含未批准的敏感业务字段")


def build_site_migration_database(source: Path, target: Path, *, site_id: str, physical_site: str) -> dict:
    """Generate an independent dataset from a read-only SQLite snapshot."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(target)
    Database(target).initialize()
    with closing(sqlite3.connect(target.resolve().as_uri() + "?mode=rw", uri=True)) as conn, conn:
        configure_sqlite_connection(conn)
        conn.execute("ATTACH DATABASE ? AS frozen", (source.resolve().as_uri() + "?mode=ro",))
        conn.execute("BEGIN")
        source_tables = {row[0] for row in conn.execute("SELECT name FROM frozen.sqlite_schema WHERE type='table'")}
        for table in _INITIALIZED_RUNTIME_ROWS:
            conn.execute(f'DELETE FROM main."{table}"')
        ApIdentityRepository.clear_initialized_migration_state(conn)
        if source_tables & _DESIGN:
            if not _AP_DESIGN_LEGACY_TABLES <= source_tables:
                raise ValueError("源局点 AP 设计表不完整")
            for statement in AP_DESIGN_SCHEMA:
                conn.execute(statement)
        counts = {}
        if source_tables & _AP_DESIGN_LEGACY_TABLES:
            counts.update({table: 0 for table in _DESIGN})
        if source_tables & _TRACKSIDE_PLANNING_TABLES:
            counts.update({table: 0 for table in _TRACKSIDE_PLANNING_TABLES})
        for table in sorted((_MIGRATION_TABLES | {"schema_metadata"}) & source_tables):
            target_columns = tuple(row[1] for row in conn.execute(f'PRAGMA main.table_info("{table}")'))
            source_columns = {row[1] for row in conn.execute(f'PRAGMA frozen.table_info("{table}")')}
            columns = tuple(field for field in _PROJECTED_COLUMNS.get(table, target_columns) if field in source_columns)
            fields = ", ".join(f'"{field}"' for field in columns)
            where, params = "", ()
            if table in _SITE_SCOPED:
                scopes = (
                    "?, ?, 'current', 'site'"
                    if table in _LEGACY_LOCAL_SCOPE_TABLES
                    else "?, ?, 'current'"
                )
                where = f" WHERE site_id IN ({scopes})"
                params = (site_id, physical_site)
                if table != "device_groups":
                    where += " OR site_id IS NULL OR site_id=''"
            elif table == "schema_metadata":
                where = " WHERE key IN ('rail_infrastructure_schema_version', 'rail_organization_initialized_v1')"
            verb = "INSERT OR REPLACE" if table == "schema_metadata" else "INSERT"
            conn.execute(f'{verb} INTO main."{table}" ({fields}) SELECT {fields} FROM frozen."{table}"{where}', params)
            if table in _MIGRATION_TABLES:
                counts[table] = conn.execute("SELECT changes()").fetchone()[0]
                _scan_json_columns(conn, table, columns)
        if conn.execute("PRAGMA main.foreign_key_check").fetchone():
            raise ValueError("轻量包缺少关联记录")
        if conn.execute(
            "SELECT 1 FROM devices d LEFT JOIN device_groups g ON d.group_id=g.id "
            "WHERE d.group_id IS NOT NULL AND g.id IS NULL"
        ).fetchone():
            raise ValueError("轻量包设备引用了缺失或跨局点的分组")
        content = _trackside_content(conn)
        snapshot = {
            "schema_version": 2, "snapshot_id": content, "business_revision": content,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "content_sha256": content, "source_site_id": site_id,
        }
        conn.commit()
        conn.execute("DETACH DATABASE frozen")
        conn.execute("PRAGMA main.journal_mode=DELETE")
        return {"schema_version": MIGRATION_SCHEMA_VERSION, "counts": counts, "trackside_snapshot": snapshot}
