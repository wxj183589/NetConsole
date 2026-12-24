"""Read-only inventory of V1 history sources and V2 four-database targets.

The inventory deliberately does not migrate, copy, open in write mode, or
create files below either data root.  It records source tables and V2 target
tables so a later controlled migration can bind each source to an explicit
contract instead of guessing from directory names.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

V2_DATABASES = ("static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3")
V1_DATABASES = ("devices.db", "tasks.db")
V1_TASK_TABLES = ("task_events", "task_results", "task_snapshots")
V2_HISTORY_TABLES = (
    "collection_history_index",
    "device_events",
    "fit_ap_resource_facts",
    "quick_ping_test_samples_v1",
    "switch_port_facts",
    "ac_mesh_link_observations",
    "mr_mesh_link_observations",
)


class HistoryInventoryError(ValueError):
    """Raised when an inventory root cannot be inspected safely."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _safe_root(value: Path | str, label: str) -> Path:
    supplied = Path(value).expanduser()
    if _is_link_or_reparse(supplied) or not supplied.is_dir():
        raise HistoryInventoryError(f"{label} must be a real directory: {supplied}")
    root = supplied.resolve()
    if _is_link_or_reparse(root) or not root.is_dir():
        raise HistoryInventoryError(f"{label} must be a real directory: {root}")
    return root


def _is_link_or_reparse(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        attributes = int(getattr(path.lstat(), "st_file_attributes", 0) or 0)
    except (FileNotFoundError, OSError):
        return False
    return bool(attributes & 0x400)


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _read_database(path: Path) -> dict[str, Any]:
    if _is_link_or_reparse(path) or not path.is_file():
        return {"path": path.name, "status": "MISSING", "tables": []}
    try:
        uri = f"file:{path.as_posix()}?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=5) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            tables: list[dict[str, Any]] = []
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ):
                name = str(row[0])
                identifier = _quote_identifier(name)
                columns = [str(item[1]) for item in connection.execute(f"PRAGMA table_info({identifier})")]
                count = int(connection.execute(f"SELECT COUNT(*) FROM {identifier}").fetchone()[0])
                tables.append({"name": name, "rows": count, "columns": columns})
            return {
                "path": path.name,
                "status": "PASS",
                "bytes": path.stat().st_size,
                "tables": tables,
            }
    except (OSError, sqlite3.Error) as exc:
        return {"path": path.name, "status": "ERROR", "error": f"{type(exc).__name__}: {exc}", "tables": []}


def _table_map(database: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(item["name"]): item for item in database.get("tables", [])}


def _legacy_site(site: Path) -> dict[str, Any]:
    databases = {name: _read_database(site / "db" / name) for name in V1_DATABASES}
    device_tables = _table_map(databases["devices.db"])
    task_tables = _table_map(databases["tasks.db"])
    history_tables = sorted(name for name in device_tables if name.endswith("_history"))
    task_sources = sorted(name for name in V1_TASK_TABLES if name in task_tables)
    external_root = site / "db" / "history"
    external_files = []
    if external_root.is_dir() and not external_root.is_symlink():
        external_files = sorted(
            item.relative_to(site).as_posix()
            for item in external_root.rglob("*")
            if item.is_file() and not item.is_symlink()
        )
    return {
        "site_id": site.name,
        "databases": databases,
        "legacy_history_tables": history_tables,
        "task_history_sources": task_sources,
        "external_history_files": external_files,
        "source_contract": {
            "devices_current_and_history": bool(history_tables),
            "task_event_and_result_archive": bool(task_sources),
            "external_history_store_present": bool(external_files),
        },
    }


def _v2_site(site: Path) -> dict[str, Any]:
    databases = {name: _read_database(site / name) for name in V2_DATABASES}
    history = _table_map(databases["history.sqlite3"])
    missing = [name for name, item in databases.items() if item["status"] != "PASS"]
    return {
        "site_id": site.name,
        "databases": databases,
        "raw_files": sorted(
            item.relative_to(site).as_posix()
            for item in (site / "raw").rglob("*")
            if item.is_file() and not item.is_symlink()
        )
        if (site / "raw").is_dir()
        else [],
        "history_tables": sorted(name for name in history if name in V2_HISTORY_TABLES),
        "target_contract": {
            "four_databases_present": not missing,
            "history_index_present": "collection_history_index" in history,
            "raw_is_external_to_history": True,
        },
        "missing_or_unreadable": missing,
    }


def inventory_v1_v2_history(v1_root: Path | str, v2_root: Path | str) -> dict[str, Any]:
    """Return a read-only source/target inventory for two explicit roots."""

    legacy_root = _safe_root(v1_root, "V1 root")
    product_root = _safe_root(v2_root, "V2 root")
    sites_root = legacy_root / "sites"
    legacy_sites = (
        [_legacy_site(site) for site in sorted(sites_root.iterdir(), key=lambda p: p.name.casefold()) if site.is_dir() and not site.is_symlink()]
        if sites_root.is_dir()
        else []
    )
    v2_sites = [
        _v2_site(site)
        for site in sorted(product_root.iterdir(), key=lambda p: p.name.casefold())
        if site.is_dir() and not site.is_symlink()
    ]
    source_tables = sorted(
        {table for site in legacy_sites for table in site["legacy_history_tables"]}
        | {table for site in legacy_sites for table in site["task_history_sources"]}
    )
    target_tables = sorted({table for site in v2_sites for table in site["history_tables"]})
    return {
        "generated_at": _now(),
        "v1_root": str(legacy_root),
        "v2_root": str(product_root),
        "read_only": True,
        "legacy_sites": legacy_sites,
        "v2_sites": v2_sites,
        "summary": {
            "legacy_site_count": len(legacy_sites),
            "v2_site_count": len(v2_sites),
            "legacy_history_source_table_count": len(source_tables),
            "v2_history_target_table_count": len(target_tables),
            "legacy_history_source_tables": source_tables,
            "v2_history_target_tables": target_tables,
            "v1_to_v2_import_entrypoint_present": False,
        },
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v1-root", type=Path, required=True)
    parser.add_argument("--v2-root", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    report = inventory_v1_v2_history(args.v1_root, args.v2_root)
    payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output is None:
        print(payload, end="")
    else:
        output = args.output.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload, encoding="utf-8")
        print(json.dumps({"output": str(output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
