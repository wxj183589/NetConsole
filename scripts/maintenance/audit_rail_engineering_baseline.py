"""Read nine-site engineering inventory from a registered, quiescent data root."""
from __future__ import annotations

import argparse
import json
from contextlib import closing
from pathlib import Path

from scripts.maintenance.preview_rail_node_alias_recovery import readonly
from scripts.maintenance.restore_single_site import checked_path, checked_site_relative, load_registry

TABLES = (
    "rail_infra_node", "rail_infra_node_name", "rail_infra_project",
    "rail_infra_node_project", "rail_infra_device_project", "rail_infra_device_link",
    "rail_infra_device_section", "rail_infra_ac_service", "rail_infra_train",
    "rail_infra_train_mr", "rail_infra_ap_assignment", "rail_ap_engineering",
    "rail_ap_design_project", "rail_ap_design_version", "rail_ap_design_point_identity",
    "rail_ap_design_point", "rail_ap_design_association", "rail_ap_design_association_history",
)


def audit(root: Path) -> dict:
    root = checked_path(root)
    registry = checked_path(root / "config" / "site_registry.json")
    initial_registry = registry.read_bytes()
    sites = []
    for record in load_registry(registry)["sites"]:
        database = checked_path(root / checked_site_relative(record) / "db" / "devices.db")
        before = database.stat()
        with closing(readonly(database)) as connection:
            connection.execute("PRAGMA query_only=ON")
            available = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            tables = {}
            for table in TABLES:
                if table in available:
                    tables[table] = {
                        "columns": [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')],
                        "rows": connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0],
                    }
                else:
                    tables[table] = None
            nodes = (
                connection.execute(
                    "SELECT node_uid,node_type,code,official_name FROM rail_infra_node ORDER BY node_uid"
                ).fetchall()
                if "rail_infra_node" in available else []
            )
            resources = {row[0] for row in connection.execute(
                "SELECT DISTINCT ap_uuid FROM ac_fit_ap_resources WHERE ap_uuid IS NOT NULL AND ap_uuid != ''"
            )} if "ac_fit_ap_resources" in available else set()
            linked = {row[0] for row in connection.execute(
                "SELECT DISTINCT ap_uuid FROM rail_ap_design_association WHERE status='active'"
            )} if "rail_ap_design_association" in available else set()
        after = database.stat()
        wal = database.with_name(database.name + "-wal")
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or (
            wal.exists() and wal.stat().st_size
        ):
            raise RuntimeError(f"Database changed while inventory was running: {database}")
        sites.append({
            "site_id": record["site_id"], "relative_path": record["relative_path"],
            "tables": tables, "nodes": nodes,
            "fit_ap_resources": len(resources),
            "with_active_design": len(resources & linked),
            "without_active_design": len(resources - linked),
            "active_design_without_resource": len(linked - resources),
        })
    if registry.read_bytes() != initial_registry:
        raise RuntimeError("Registry changed while inventory was running")
    return {
        "source": str(root), "sites": sites,
        "node_match_fields": ["site_id", "node_uid", "node_type", "code", "official_name"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.root), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
