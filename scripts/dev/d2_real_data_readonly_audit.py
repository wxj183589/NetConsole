"""Read-only HZL10 D2 audit for real MESH/archive evidence.

The command deliberately does not use any repository/store initializer.  The
input data root is opened through ``PathResolver(data_root=...)`` only for
path derivation and every SQLite connection uses ``mode=ro&immutable=1``.
The command prints JSON to stdout; callers should redirect it to a project
diagnostic directory, never to the source backup.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterator


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from netconsole.core.paths import PathResolver  # noqa: E402
from netconsole.services.vehicle_mr_online import (  # noqa: E402
    H3CComwareV9VehicleMrMeshLinkParser,
)


GROUND_TABLES = (
    "ground_unattended_ac_snapshots",
    "ground_unattended_events",
    "ground_unattended_ping_summaries",
    "ground_unattended_wmesh_events",
)


def _immutable_connection(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(path)
    uri = f"{path.resolve().as_uri()}?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    connection.execute("PRAGMA query_only=ON")
    return connection


def _iter_files(root: Path) -> Iterator[Path]:
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [name for name in dirnames if not (Path(directory) / name).is_symlink()]
        for filename in filenames:
            path = Path(directory) / filename
            if not path.is_symlink() and path.is_file():
                yield path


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


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _mesh_snapshot_audit(mesh_root: Path, online_db: Path) -> dict[str, Any]:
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
    raw_failures: list[dict[str, str]] = []
    for snapshot_dir in snapshot_dirs:
        raw_path = snapshot_dir / "raw" / "mesh_link_raw.log"
        if not raw_path.is_file():
            continue
        raw_files += 1
        raw_text = raw_path.read_text(encoding="utf-8", errors="replace")
        if not raw_text.strip():
            raw_empty += 1
        result = parser.parse(raw_text)
        parse_status[result.parse_status] += 1
        if result.parse_status != "OK":
            raw_failures.append(
                {"snapshot": snapshot_dir.name, "error": result.error_message or "unknown"}
            )
        raw_time_keys.append(result.ac_time)
        raw_link_count += len(result.links)
        link_status.update(link.status for link in result.links)
    elapsed_seconds = time.perf_counter() - started

    with _immutable_connection(online_db) as connection:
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
        "raw_failures": raw_failures[:20],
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


def _ground_sqlite_audit(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"exists": False}
    with _immutable_connection(path) as connection:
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
    data_root = data_root.resolve()
    resolver = PathResolver(data_root=data_root)
    site_root = resolver.site_dir(site_id)
    rail_root = resolver.rail_transit_root(site_id)
    if not site_root.is_dir() or not rail_root.is_dir():
        raise ValueError(f"site or rail_transit root is missing: {site_root}")

    ac_mesh_root = resolver.ac_mesh_link_root(site_id)
    online_db = resolver.online_mr_root(site_id) / "parsed" / "vehicle_mr_online.sqlite"
    ground_root = resolver.ground_unattended_root(site_id)
    mesh_root = resolver.site_mesh_root(site_id)
    snapshot_meta = sorted((ac_mesh_root / "snapshots").glob("*/snapshot_meta.json"))
    meta_sample = _read_json(snapshot_meta[0]) if snapshot_meta else None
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
            "site": _tree_inventory(site_root),
            "ground_unattended": _tree_inventory(ground_root),
            "ac_mesh_link": _tree_inventory(ac_mesh_root),
            "online_mr": _tree_inventory(resolver.online_mr_root(site_id)),
        },
        "ac_mesh_link": {
            "snapshot_meta_count": len(snapshot_meta),
            "sample_snapshot_meta": meta_sample,
            "reconciliation": _mesh_snapshot_audit(ac_mesh_root, online_db),
        },
        "sqlite": {
            "ground_index": _ground_sqlite_audit(ground_root / "index.sqlite"),
            "vehicle_mr_online": _ground_sqlite_audit(online_db),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True, help="NetConsole data root containing sites/")
    parser.add_argument("--site", default="hzl10")
    args = parser.parse_args()
    result = audit(args.data_root, args.site)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
