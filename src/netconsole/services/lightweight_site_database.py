"""Materialize a fresh lightweight site database from the frozen export snapshot."""

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from netconsole.core.ap_design_schema import AP_DESIGN_SCHEMA


_DESIGN = {
    "rail_ap_design_schema", "rail_ap_design_project", "rail_ap_design_version",
    "rail_ap_design_point_identity", "rail_ap_design_point", "rail_ap_design_audit",
    "rail_ap_design_association", "rail_ap_design_association_history",
}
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
ENGINEERING_SCHEMA_VERSION = 2
ENGINEERING_TABLES = frozenset(_DESIGN | _SCOPED.keys())

_BUSINESS_KEYS = {
    "rail_infra_node": ("node_type", "code"),
    "rail_ap_design_project": ("name",),
    "rail_ap_design_version": ("project_id", "number"),
    "ap_extension_points": ("belong_type", "section_id"),
}
_LOCAL_EVENT_IDS = frozenset({"rail_ap_design_audit", "rail_ap_design_association_history"})


def merge_engineering(incoming: Path, target: Path, *, apply: bool, package_id: str, expected_preview: str = "") -> dict:
    """Compare stable records and apply only an unambiguous engineering update."""
    mode = "rw" if apply else "ro"
    with closing(sqlite3.connect(target.resolve().as_uri() + f"?mode={mode}", uri=True)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("ATTACH DATABASE ? AS package", (incoming.resolve().as_uri() + "?mode=ro",))
        conn.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        conn.execute("PRAGMA defer_foreign_keys=ON")
        existing = {row[0] for row in conn.execute("SELECT name FROM main.sqlite_schema WHERE type='table'")}
        available = {row[0] for row in conn.execute("SELECT name FROM package.sqlite_schema WHERE type='table'")}
        missing_design = _DESIGN - existing
        planned = []
        updates = []
        conflicts = []
        pending = []
        publications = []
        review_points = set()
        for table in sorted(ENGINEERING_TABLES & available):
            schema = conn.execute(f'PRAGMA package.table_info("{table}")').fetchall()
            keys = tuple(row["name"] for row in sorted(schema, key=lambda row: row["pk"]) if row["pk"])
            columns = tuple(row["name"] for row in schema)
            if not keys or not all(field.isidentifier() for field in columns):
                conflicts.append(f"{table}：工程包表结构无效")
                continue
            order = ", ".join(f'"{field}"' for field in keys)
            rows = conn.execute(f'SELECT * FROM package."{table}" ORDER BY {order}').fetchall()
            if not rows:
                continue
            if table not in existing and not (table in _DESIGN and missing_design == _DESIGN):
                conflicts.append(f"{table}：目标局点缺少兼容表")
                continue
            target_columns = tuple(row["name"] for row in conn.execute(f'PRAGMA main.table_info("{table}")'))
            if table in existing and target_columns != columns:
                conflicts.append(f"{table}：列结构不兼容")
                continue
            for row in rows:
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
                    if tuple(local) == tuple(row):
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
                    else:
                        conflicts.append(f"{table} {key}：相同 ID 内容不同")
                    continue
                business_keys = _BUSINESS_KEYS.get(table, ())
                if table in existing and business_keys and all(row[field] for field in business_keys):
                    where = " AND ".join(f'"{field}"=?' for field in business_keys)
                    if conn.execute(f'SELECT 1 FROM main."{table}" WHERE {where}', tuple(row[field] for field in business_keys)).fetchone():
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
                planned.append((table, columns, tuple(row)))
        if "rail_ap_design_association" in available:
            pending = [row[0] for row in conn.execute(
                "SELECT DISTINCT a.ap_uuid FROM package.rail_ap_design_association a "
                "WHERE a.status='active' AND NOT EXISTS (SELECT 1 FROM main.ac_fit_ap_resources r WHERE r.ap_uuid=a.ap_uuid)"
            )]
        token = hashlib.sha256(json.dumps([package_id, planned, updates, publications, pending], sort_keys=True, default=str).encode()).hexdigest()
        if apply and expected_preview and expected_preview != token:
            conflicts.append("预览后的目标工程数据已变化，请重新检查")
        result = {"inserts": len(planned), "updates": len(updates), "conflicts": conflicts,
                  "unmatched_ap_refs": sorted(pending), "publications": publications, "preview_token": token}
        if not apply or conflicts or not (planned or updates):
            return result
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
            if conn.execute(f'SELECT * FROM main."{table}" EXCEPT SELECT * FROM existing."{table}" LIMIT 1').fetchone():
                return table
        return ""


def build_lightweight_database(source: Path, target: Path) -> dict:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(target)
    with closing(sqlite3.connect(target.resolve().as_uri() + "?mode=rwc", uri=True)) as conn, conn:
        conn.execute("ATTACH DATABASE ? AS frozen", (source.resolve().as_uri() + "?mode=ro",))
        conn.execute("BEGIN")
        schema = conn.execute(
            "SELECT type,name,sql FROM frozen.sqlite_schema WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*' "
            "ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 WHEN 'view' THEN 2 ELSE 3 END"
        ).fetchall()
        tables = {name for kind, name, _ in schema if kind == "table"}
        for kind, _, sql in schema:
            if kind == "table":
                conn.execute(sql)
        conn.execute("CREATE TEMP TABLE scope_nodes(uid TEXT PRIMARY KEY)")
        if "rail_ap_design_version" in tables:
            for (payload,) in conn.execute("SELECT data_json FROM frozen.rail_ap_design_version"):
                data = json.loads(payload)
                uids = {r.get("station_uid") for r in data.get("stations", [])}
                uids.update(r.get("node_uid") for r in data.get("regions", []))
                conn.executemany("INSERT OR IGNORE INTO scope_nodes VALUES (?)", [(uid,) for uid in uids if uid])
        if "rail_infra_node_layout" in tables:
            conn.execute("""
                WITH RECURSIVE ancestors(uid) AS (
                    SELECT uid FROM scope_nodes UNION SELECT l.parent_uid FROM frozen.rail_infra_node_layout l
                    JOIN ancestors a ON a.uid=l.node_uid WHERE l.parent_uid IS NOT NULL
                ) INSERT OR IGNORE INTO scope_nodes SELECT uid FROM ancestors
            """)
        counts = {}
        for name in sorted(tables.intersection(ENGINEERING_TABLES | {"schema_metadata"})):
            where = " WHERE " + _SCOPED[name] if name in _SCOPED else ""
            if name == "schema_metadata":
                where = " WHERE key IN ('rail_infrastructure_schema_version', 'rail_organization_initialized_v1')"
            conn.execute(f'INSERT INTO main."{name}" SELECT * FROM frozen."{name}"{where}')
            if name in ENGINEERING_TABLES:
                counts[name] = conn.execute("SELECT changes()").fetchone()[0]
        for kind, _, sql in schema:
            if kind != "table":
                conn.execute(sql)
        if conn.execute("PRAGMA main.foreign_key_check").fetchone():
            raise ValueError("轻量包缺少有关联的工程记录")
        identities = {}
        for table, columns in (
            ("rail_infra_node", ("node_uid",)),
            ("rail_ap_design_project", ("id", "published_version_id")),
            ("rail_ap_design_version", ("id", "project_id")),
            ("rail_ap_design_point_identity", ("id",)),
        ):
            if table in tables:
                identities[table] = conn.execute(
                    f'SELECT {", ".join(columns)} FROM "{table}" ORDER BY 1'
                ).fetchall()
        if "ap_extension_points" in tables:
            identities["formal_intervals"] = conn.execute(
                "SELECT section_id, json_extract(raw_payload_json,'$.interval_uid') "
                "FROM main.ap_extension_points WHERE belong_type='__base_section__' ORDER BY section_id"
            ).fetchall()
        return {"schema_version": ENGINEERING_SCHEMA_VERSION, "counts": counts, "identities": identities}
