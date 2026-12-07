"""Materialize a fresh lightweight site database from the frozen export snapshot."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path


_ASSETS = {
    "schema_metadata", "devices", "device_groups", "device_credential_states",
    "ap_entities", "ac_fit_ap_resources", "ac_fit_ap_metadata", "ac_trackside_ap_plan",
    "ac_trackside_ap_plan_settings", "device_lldp_neighbors", "fit_ap_lldp_current",
    "device_interfaces", "ap_identity_entities", "ap_identity_index_state",
    "ap_identity_mac_aliases", "ap_identity_radio_evidence", "ap_identity_source_state",
    "fit_ap_radio_current",
}
_DESIGN = {
    "rail_ap_design_schema", "rail_ap_design_project", "rail_ap_design_version",
    "rail_ap_design_point_identity", "rail_ap_design_point", "rail_ap_design_audit",
    "rail_ap_design_association", "rail_ap_design_association_history",
}
_SCOPED = {
    "rail_infra_node": "node_uid IN scope_nodes",
    "rail_infra_node_name": "node_uid IN scope_nodes",
    "rail_infra_node_layout": "node_uid IN scope_nodes",
    "rail_infra_device_link": "node_uid IN scope_nodes",
    "rail_infra_ap_assignment": "station_uid IN scope_nodes",
    "rail_infra_relation_state": "relation_type='organization_node' AND source_uid IN scope_nodes",
    "rail_infra_relation_history": "relation_type='organization_node' AND source_uid IN scope_nodes",
    "rail_infra_relation_audit": """operation='organization_node' AND json_valid(payload_json)
        AND json_extract(payload_json,'$.uid') IN scope_nodes""",
    "ap_extension_points": """NOT EXISTS (SELECT 1 FROM scope_nodes)
        OR (belong_type='__base_station__' AND json_valid(raw_payload_json)
        AND json_extract(raw_payload_json,'$.node_uid') IN scope_nodes)
        OR (belong_type='__base_section__' AND json_valid(raw_payload_json)
        AND json_extract(raw_payload_json,'$.start_node_uid') IN scope_nodes
        AND json_extract(raw_payload_json,'$.end_node_uid') IN scope_nodes)
        OR (COALESCE(belong_type,'') NOT GLOB '__base_*')""",
}


def engineering_difference(incoming: Path, existing: Path) -> str:
    """Check all imported engineering records without changing either site."""
    with closing(sqlite3.connect(incoming.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("ATTACH DATABASE ? AS existing", (existing.as_uri() + "?mode=ro",))
        conn.execute("BEGIN")
        for table in sorted(_DESIGN | _SCOPED.keys()):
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
        schema = conn.execute(
            "SELECT type,name,sql FROM frozen.sqlite_schema WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*' "
            "ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 WHEN 'view' THEN 2 ELSE 3 END"
        ).fetchall()
        tables = {name for kind, name, _ in schema if kind == "table"}
        conn.execute("BEGIN")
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
        for name in sorted(tables.intersection(_ASSETS | _DESIGN | _SCOPED.keys())):
            where = " WHERE " + _SCOPED[name] if name in _SCOPED else ""
            conn.execute(f'INSERT INTO main."{name}" SELECT * FROM frozen."{name}"{where}')
            if name in _DESIGN or name in _SCOPED:
                counts[name] = conn.execute("SELECT changes()").fetchone()[0]
        for kind, _, sql in schema:
            if kind != "table":
                conn.execute(sql)
        if conn.execute("PRAGMA main.foreign_key_check").fetchone():
            raise ValueError("轻量包缺少有关联的工程记录")
        return {"schema_version": 1, "counts": counts}
