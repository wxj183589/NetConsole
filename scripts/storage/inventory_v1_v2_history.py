"""Read-only inventory of V1 history sources and V2 four-database targets.

The inventory deliberately does not migrate, copy, open in write mode, or
create files below either data root.  It records source tables and V2 target
tables so a later controlled migration can bind each source to an explicit
contract instead of guessing from directory names.

Stop writers before running. Each database is checked separately. Windows
also denies concurrent write access while reading a database. This does not
provide a cross-database snapshot.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import stat
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from netconsole.core.data_root_configuration import read_machine_data_root
from netconsole.storage.quiescent_sqlite import QuiescentSqliteError, read_quiescent_sqlite

V2_DATABASES = ("static.sqlite3", "dynamic.sqlite3", "tasks.sqlite3", "history.sqlite3")
V2_SCHEMA_VERSION = 3
V1_DATABASES = ("devices.db", "tasks.db")
V1_TASK_TABLES = ("task_events", "task_results", "task_snapshots")
V2_HISTORY_TABLES = (
    "collection_history_index",
    "config_snapshot_facts",
    "device_events",
    "heartbeat_facts",
    "heartbeat_test_facts_v1",
    "fit_ap_resource_facts",
    "mr_mesh_switch_history_facts",
    "quick_ping_completion_evidence",
    "quick_ping_facts",
    "quick_ping_test_samples_v1",
    "syslog_facts",
    "switch_port_facts",
    "ac_mesh_link_observations",
    "mr_mesh_link_observations",
)


class HistoryInventoryError(ValueError):
    """Raised when an inventory root cannot be inspected safely."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _absolute(value: Path | str) -> Path:
    path = Path(value).expanduser()
    if ".." in path.parts or (path.anchor and not path.is_absolute()):
        raise HistoryInventoryError(f"ambiguous path: {path}")
    path = path.absolute()
    if os.name == "nt" and (
        path.anchor.startswith("\\")
        or any(":" in part or part.endswith((" ", ".")) for part in path.parts[1:])
    ):
        raise HistoryInventoryError(f"expected a local Windows path without aliases: {path}")
    return path


def _path_stat(path: Path) -> os.stat_result | None:
    """Check every path component before accessing its children."""
    for component in (*reversed(path.parents), path):
        try:
            metadata = component.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(metadata.st_mode) or (
            getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise HistoryInventoryError(f"symlink or reparse point is not allowed: {component}")
        if component != path and not stat.S_ISDIR(metadata.st_mode):
            raise HistoryInventoryError(f"path ancestor is not a directory: {component}")
    return metadata


def _protected_roots() -> tuple[Path, ...]:
    if os.name != "nt":
        return ()
    configured = read_machine_data_root()
    return (Path("D:/NetConsoleData"),) + ((configured.resolve(),) if configured else ())


def _reject_production(path: Path, roots: tuple[Path, ...]) -> None:
    if any(path.is_relative_to(root) or root.is_relative_to(path) for root in roots):
        raise HistoryInventoryError(f"path overlaps the production data root: {path}")


def _safe_root(value: Path | str, label: str, protected: tuple[Path, ...]) -> Path:
    path = _absolute(value)
    _reject_production(path, protected)
    metadata = _path_stat(path)
    if metadata is None or not stat.S_ISDIR(metadata.st_mode):
        raise HistoryInventoryError(f"{label} must be a real directory: {path}")
    root = path.resolve(strict=True)
    _reject_production(root, protected)
    return root


def _directory_entries(directory: Path) -> Iterator[tuple[Path, os.stat_result]]:
    metadata = _path_stat(directory)
    if metadata is None:
        return
    if not stat.S_ISDIR(metadata.st_mode):
        raise HistoryInventoryError(f"expected a directory: {directory}")
    for child in sorted(directory.iterdir(), key=lambda item: item.name.casefold()):
        child_metadata = _path_stat(child)
        if child_metadata is None:
            raise HistoryInventoryError(f"directory entry changed during inventory: {child}")
        yield child, child_metadata


def _walk_files(directory: Path) -> Iterator[tuple[Path, os.stat_result]]:
    pending = [directory]
    while pending:
        for path, metadata in _directory_entries(pending.pop()):
            if stat.S_ISDIR(metadata.st_mode):
                pending.append(path)
            elif stat.S_ISREG(metadata.st_mode):
                yield path, metadata


def _inventory_files(directory: Path, site: Path) -> list[str]:
    return sorted(path.relative_to(site).as_posix() for path, _ in _walk_files(directory))


def _business_files(site: Path) -> dict[str, dict[str, dict[str, int]]]:
    """Count file entries and bytes, never infer observations from filenames or archive counts."""
    groups: dict[str, dict[str, dict[str, int]]] = {}
    for root in ("files/rail_transit", "files/network_tools", "files/config_center", "raw/config"):
        for path, metadata in _walk_files(site / root):
            parts = path.relative_to(site / root).parts
            group = root
            if len(parts) > 1 and root in ("files/rail_transit", "files/network_tools"):
                group = f"{root}/{parts[0]}"
            counts = groups.setdefault(group, {}).setdefault(path.suffix.lower(), {"files": 0, "bytes": 0})
            counts["files"] += 1
            counts["bytes"] += metadata.st_size
    return groups


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _read_database(
    path: Path,
    *,
    expected_identity: tuple[int, str, int] | None = None,
) -> dict[str, Any]:
    def collect(connection: sqlite3.Connection) -> dict[str, Any]:
        tables: list[dict[str, Any]] = []
        names = sorted(
            str(row[1]) for row in connection.execute("PRAGMA main.table_list")
            if row[2] == "table" and not row[1].startswith("sqlite_")
        )
        for name in names:
            identifier = _quote_identifier(name)
            columns = [str(item[1]) for item in connection.execute(f"PRAGMA table_info({identifier})")]
            count = int(connection.execute(f"SELECT COUNT(*) FROM {identifier}").fetchone()[0])
            tables.append({"name": name, "rows": count, "columns": columns})
        result: dict[str, Any] = {
            "path": path.name,
            "status": "PASS",
            "bytes": path.stat().st_size,
            "tables": tables,
        }
        if expected_identity is not None:
            expected_site_id, expected_domain, expected_version = expected_identity
            expected = {
                "site_id": expected_site_id,
                "domain": expected_domain,
                "version": expected_version,
            }
            site_meta = _table_map({"tables": tables}).get("site_meta")
            observed: list[tuple[Any, ...]] = []
            identity_status = "MISSING"
            if site_meta is not None:
                columns = site_meta["columns"]
                if columns == ["site_id", "domain", "version"]:
                    observed = [
                        tuple(row)
                        for row in connection.execute(
                            "SELECT site_id, domain, version FROM site_meta"
                        ).fetchall()
                    ]
                    identity_status = "PASS" if observed == [
                        (expected_site_id, expected_domain, expected_version)
                    ] else "MISMATCH"
                else:
                    identity_status = "INVALID"
            result["identity"] = {
                "status": identity_status,
                "expected": expected,
                "observed": [list(row) for row in observed],
            }
        return result

    try:
        return read_quiescent_sqlite(path, collect)
    except FileNotFoundError:
        return {"path": path.name, "status": "MISSING", "tables": []}
    except QuiescentSqliteError as exc:
        return {"path": path.name, "status": "BLOCKED", "error": str(exc), "tables": []}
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
    external_files = _inventory_files(site / "db" / "history", site)
    indexes = {
        relative: _read_database(site / relative)
        for relative in ("files/rail_transit/ground_unattended/index.sqlite", "files/rail_transit/mr_raw_mesh/catalog.sqlite")
    }
    return {
        "site_id": site.name,
        "databases": databases,
        "legacy_history_tables": history_tables,
        "task_history_sources": task_sources,
        "external_history_files": external_files,
        "business_files": _business_files(site),
        "business_indexes": indexes,
        "source_contract": {
            "devices_current_and_history": bool(history_tables),
            "task_event_and_result_archive": bool(task_sources),
            "external_history_store_present": bool(external_files) or any(
                db["status"] == "PASS" for db in indexes.values()
            ),
        },
    }


def _v2_site(site: Path) -> dict[str, Any]:
    try:
        site_id = int(site.name)
    except ValueError:
        site_id = None
    identity_expectations = {
        name: (site_id, Path(name).stem, V2_SCHEMA_VERSION)
        for name in V2_DATABASES
    } if site_id is not None and site_id > 0 and str(site_id) == site.name else {}
    databases = {
        name: _read_database(
            site / name,
            expected_identity=identity_expectations.get(name),
        )
        for name in V2_DATABASES
    }
    history = _table_map(databases["history.sqlite3"])
    missing = [name for name, item in databases.items() if item["status"] != "PASS"]
    identity_mismatches = [
        name for name, item in databases.items()
        if item.get("status") == "PASS" and item.get("identity", {}).get("status") != "PASS"
    ]
    if not identity_expectations:
        identity_mismatches = list(V2_DATABASES)
    return {
        "site_id": site.name,
        "databases": databases,
        "raw_files": _inventory_files(site / "raw", site),
        "history_tables": sorted(name for name in history if name in V2_HISTORY_TABLES),
        "target_contract": {
            "four_databases_present": not missing,
            "history_index_present": "collection_history_index" in history,
            "raw_is_external_to_history": True,
            "four_database_identity_valid": not identity_mismatches and not missing,
        },
        "missing_or_unreadable": missing,
        "identity_mismatches": identity_mismatches,
    }


def inventory_v1_v2_history(v1_root: Path | str, v2_root: Path | str) -> dict[str, Any]:
    """Return a read-only source/target inventory for two explicit roots."""

    protected = _protected_roots()
    return _inventory(_safe_root(v1_root, "V1 root", protected), _safe_root(v2_root, "V2 root", protected))


def _inventory(legacy_root: Path, product_root: Path) -> dict[str, Any]:
    legacy_sites = [
        _legacy_site(site) for site, metadata in _directory_entries(legacy_root / "sites")
        if stat.S_ISDIR(metadata.st_mode)
    ]
    v2_sites = [
        _v2_site(site) for site, metadata in _directory_entries(product_root)
        if stat.S_ISDIR(metadata.st_mode)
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
            "v1_database_status_counts": dict(Counter(
                database["status"] for site in legacy_sites for database in site["databases"].values()
            )),
            "v2_database_status_counts": dict(Counter(
                database["status"] for site in v2_sites for database in site["databases"].values()
            )),
            "v1_to_v2_import_entrypoint_present": False,
        },
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v1-root", type=Path, required=True)
    parser.add_argument("--v2-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="new file in an existing directory outside both roots")
    return parser


def _validated_output(value: Path, roots: tuple[Path, ...], protected: tuple[Path, ...]) -> Path:
    output = _absolute(value)
    if any(output.is_relative_to(root) for root in roots):
        raise HistoryInventoryError(f"output must be outside both data roots: {output}")
    _reject_production(output, protected)
    parent = _safe_root(output.parent, "output parent", protected)
    output = parent / output.name
    if any(output.is_relative_to(root) for root in roots):
        raise HistoryInventoryError(f"output must be outside both data roots: {output}")
    if _path_stat(output) is not None:
        raise FileExistsError(f"output file already exists: {output}")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        protected = _protected_roots()
        roots = (_safe_root(args.v1_root, "V1 root", protected), _safe_root(args.v2_root, "V2 root", protected))
        output = _validated_output(args.output, roots, protected) if args.output is not None else None
        report = _inventory(*roots)
        payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        if output is None:
            print(payload, end="")
        else:
            output = _validated_output(output, roots, protected)
            with output.open("x", encoding="utf-8") as handle:
                handle.write(payload)
            print(json.dumps({"output": str(output)}, ensure_ascii=False))
    except (HistoryInventoryError, OSError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
