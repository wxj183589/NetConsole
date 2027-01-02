"""Read-only HZL10 D2 audit for real MESH/archive evidence.

Only accepts an offline working copy named d2-audit-input inside a canonical
TEST run. Never initialize a repository or open an installed DataRoot. Quiesce
the source and create a self-contained snapshot before running this tool.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from netconsole.core.paths import PathResolver  # noqa: E402
from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode  # noqa: E402
from netconsole.core.runtime_mode import RuntimeMode  # noqa: E402
from netconsole.core.test_storage import safe_path  # noqa: E402
from netconsole.services.vehicle_mr_online import (  # noqa: E402
    H3CComwareV9VehicleMrMeshLinkParser,
)


GROUND_TABLES = (
    "ground_unattended_ac_snapshots",
    "ground_unattended_events",
    "ground_unattended_ping_summaries",
    "ground_unattended_wmesh_events",
)


@dataclass(frozen=True)
class AuditInput:
    root: Path
    site: str

    def resolver(self) -> PathResolver:
        if runtime_mode() != RuntimeMode.TEST:
            raise ValueError("D2 audit requires explicit TEST mode")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", self.site):
            raise ValueError("invalid site identifier")
        if re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", self.site, re.I):
            raise ValueError("invalid site identifier")
        # Inspect lexical components before resolving an alias on the TEST base.
        base = safe_path(repository_workspace_root(REPO_ROOT) / "test-data" / "NetConsole" / "_runs")
        if not self.root.is_absolute() or not self.root.is_relative_to(base):
            raise ValueError("source is not an isolated D2 working copy")
        root = safe_path(self.root)
        if root.name != "d2-audit-input" or len(root.relative_to(base).parts) < 3:
            raise ValueError("source must be a d2-audit-input under a task/run")
        active = os.environ.get("NETCONSOLE_DATA_ROOT")
        if active:
            configured = Path(active).resolve()
            if root.is_relative_to(configured) or configured.is_relative_to(root):
                raise ValueError("active DataRoot overlaps audit input")
        return PathResolver(data_root=root)

    def database(self, kind: str) -> Path:
        resolver = self.resolver()
        if kind == "online":
            return safe_path(resolver.online_mr_root(self.site) / "parsed" / "vehicle_mr_online.sqlite")
        if kind == "ground":
            return safe_path(resolver.ground_unattended_db_path(self.site))
        raise ValueError("unregistered D2 database")


def _ordinary_file(path: Path) -> Path:
    path = safe_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("D2 audit requires an unshared regular file")
    return path


@contextmanager
def _immutable_connection(source: AuditInput, kind: str) -> Iterator[sqlite3.Connection]:
    path = _ordinary_file(source.database(kind))
    # Immutable SQLite deliberately ignores journals: silently accepting a hot
    # copy here could certify stale or partially committed business facts.
    if any(os.path.lexists(f"{path}{ext}") for ext in ("-wal", "-shm", "-journal")):
        raise ValueError("uncheckpointed or active audit snapshot")
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA temp_store=MEMORY")
        # Restrict this handle to the SELECTs/metadata used below. query_only
        # alone would not fence off ATTACH or PRAGMA changes.
        def allow(action, arg1, arg2, _db, _source):
            allowed = (
                action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ)
                or (action == sqlite3.SQLITE_FUNCTION and arg2 in {"min", "max", "count", "sum", "coalesce"})
                or (action == sqlite3.SQLITE_PRAGMA and arg2 is None and arg1 in {"query_only", "journal_mode"})
            )
            return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY

        connection.set_authorizer(allow)
        yield connection


def _iter_files(root: Path) -> Iterator[Path]:
    def fail(exc: OSError) -> None:
        raise exc

    if not safe_path(root).exists():
        return
    for directory, dirnames, filenames in os.walk(root, onerror=fail, followlinks=False):
        for name in dirnames:
            safe_path(Path(directory) / name)
        for name in filenames:
            yield _ordinary_file(Path(directory) / name)


def _tree_inventory(root: Path) -> dict[str, Any]:
    files = list(_iter_files(root))
    sizes = []
    mtimes = []
    extensions = Counter()
    for path in files:
        stat_result = path.stat()
        sizes.append(stat_result.st_size)
        mtimes.append(stat_result.st_mtime)
        extensions[path.suffix.casefold() or "<none>"] += 1
    return {
        "exists": root.is_dir(),
        "file_count": len(files),
        "bytes": sum(sizes),
        "extensions": dict(sorted(extensions.items())),
        "host_mtime_min": min(mtimes) if mtimes else None,
        "host_mtime_max": max(mtimes) if mtimes else None,
    }


def _mesh_snapshot_audit(mesh_root: Path, source: AuditInput) -> dict[str, Any]:
    snapshot_dirs = sorted(
        path for path in (mesh_root / "snapshots").iterdir() if path.is_dir() and not path.is_symlink()
    )
    parser = H3CComwareV9VehicleMrMeshLinkParser()
    started = time.perf_counter()
    parse_status = Counter()
    link_status = Counter()
    raw_time_keys: list[str] = []
    raw_link_count = 0
    raw_files = 0
    raw_empty = 0
    raw_failures = 0
    for snapshot_dir in snapshot_dirs:
        raw_path = snapshot_dir / "raw" / "mesh_link_raw.log"
        if not raw_path.is_file():
            continue
        raw_files += 1
        raw_text = _ordinary_file(raw_path).read_text(encoding="utf-8", errors="replace")
        if not raw_text.strip():
            raw_empty += 1
        result = parser.parse(raw_text)
        parse_status[result.parse_status] += 1
        if result.parse_status != "OK":
            raw_failures += 1
        raw_time_keys.append(result.ac_time)
        raw_link_count += len(result.links)
        link_status.update(link.status for link in result.links)
    elapsed_seconds = time.perf_counter() - started

    with _immutable_connection(source, "online") as connection:
        snapshot_row = connection.execute(
            """
            SELECT COUNT(*), COALESCE(SUM(link_count), 0), MIN(ac_time), MAX(ac_time),
                   SUM(CASE WHEN parse_status = 'OK' THEN 1 ELSE 0 END)
            FROM vehicle_mr_online_snapshots
            """
        ).fetchone()
        link_row = connection.execute(
            "SELECT COUNT(*), MIN(ac_time), MAX(ac_time) FROM vehicle_mr_online_links"
        ).fetchone()
        index_names = [
            row[1]
            for row in connection.execute(
                "SELECT type, name FROM sqlite_master WHERE type = 'index' ORDER BY name"
            )
        ]
    raw_unique_times = set(raw_time_keys)
    db_snapshot_count, db_link_sum, db_min, db_max, db_ok_count = snapshot_row
    db_link_count, db_link_min, db_link_max = link_row
    return {
        "snapshot_dirs": len(snapshot_dirs),
        "raw_files": raw_files,
        "raw_empty_files": raw_empty,
        "raw_parse_status": dict(parse_status),
        "raw_failure_count": raw_failures,
        "raw_unique_ac_times": len(raw_unique_times),
        "raw_link_count": raw_link_count,
        "raw_link_status": dict(link_status),
        "raw_ac_time_min": min(raw_unique_times) if raw_unique_times else None,
        "raw_ac_time_max": max(raw_unique_times) if raw_unique_times else None,
        "db_snapshot_count": db_snapshot_count,
        "db_snapshot_ok_count": db_ok_count,
        "db_link_count_sum": db_link_sum,
        "db_link_table_count": db_link_count,
        "db_ac_time_min": db_min,
        "db_ac_time_max": db_max,
        "db_link_ac_time_min": db_link_min,
        "db_link_ac_time_max": db_link_max,
        "db_indexes": index_names,
        "raw_parse_elapsed_seconds": round(elapsed_seconds, 3),
        "reconciliation": {
            "snapshot_count_match": len(snapshot_dirs) == db_snapshot_count,
            "snapshot_time_key_match": len(raw_unique_times) == db_snapshot_count,
            "link_count_sum_match": raw_link_count == db_link_sum == db_link_count,
            "all_raw_parse_ok": raw_files == parse_status.get("OK", 0),
        },
    }


def _ground_sqlite_audit(source: AuditInput, kind: str) -> dict[str, Any]:
    if not source.database(kind).exists():
        return {"exists": False}
    with _immutable_connection(source, kind) as connection:
        table_names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        counts = {}
        for table in GROUND_TABLES:
            if table in table_names:
                counts[table] = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        return {
            "exists": True,
            "table_count": len(table_names),
            "selected_table_counts": counts,
            "journal_mode": journal_mode,
            "query_only": connection.execute("PRAGMA query_only").fetchone()[0],
        }


def audit(data_root: Path, site_id: str) -> dict[str, Any]:
    source = AuditInput(data_root, site_id)
    resolver = source.resolver()
    site_root = safe_path(resolver.site_dir(site_id))
    rail_root = safe_path(resolver.rail_transit_root(site_id))
    if not site_root.is_dir() or not rail_root.is_dir():
        raise ValueError(f"site or rail_transit root is missing: {site_root}")

    ac_mesh_root = resolver.ac_mesh_link_root(site_id)
    ground_root = resolver.ground_unattended_root(site_id)
    mesh_root = resolver.site_mesh_root(site_id)
    # Validate the entire candidate tree before reading metadata, logs or SQLite.
    inventory = _tree_inventory(site_root)
    meta_count = sum(1 for _ in (ac_mesh_root / "snapshots").glob("*/snapshot_meta.json"))
    return {
        "contract": {
            "data_root": str(data_root),
            "site_id": site_id,
            "sqlite_open": "mode=ro&immutable=1; PRAGMA query_only=ON",
            "source_write_allowed": False,
            "path_resolver_call": "PathResolver(data_root=...)",
        },
        "paths": {
            "site_root": str(site_root),
            "ground_unattended": str(ground_root),
            "ac_mesh_link": str(ac_mesh_root),
            "online_mr": str(resolver.online_mr_root(site_id)),
            "legacy_mr_raw_mesh": str(mesh_root),
            "legacy_mr_raw_mesh_exists": mesh_root.is_dir(),
        },
        "inventory": {
            "site": inventory,
            "ground_unattended": _tree_inventory(ground_root),
            "ac_mesh_link": _tree_inventory(ac_mesh_root),
            "online_mr": _tree_inventory(resolver.online_mr_root(site_id)),
        },
        "ac_mesh_link": {
            "snapshot_meta_count": meta_count,
            "reconciliation": _mesh_snapshot_audit(ac_mesh_root, source),
        },
        "sqlite": {
            "ground_index": _ground_sqlite_audit(source, "ground"),
            "vehicle_mr_online": _ground_sqlite_audit(source, "online"),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True, help="Offline d2-audit-input in a canonical TEST task/run containing sites/")
    parser.add_argument("--site", default="hzl10")
    args = parser.parse_args()
    result = audit(args.data_root, args.site)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
