"""Add the shared V2 collector schema to an already-built V2 development root.

This is deliberately additive: it refuses missing/invalid site identity, only
upgrades the known empty/first-version collector CHECK transactionally, and
creates a SQLite backup before each mutation.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from netconsole.repositories import v2_integer_foundation as foundation


def _norm(sql: str) -> str:
    return " ".join(sql.split())


def _verify_table(db: sqlite3.Connection, name: str, ddl: str) -> bool:
    row = db.execute(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (name,),
    ).fetchone()
    if row is None:
        return False
    if _norm(row[0]) != _norm(ddl):
        raise ValueError(f"existing table {name} differs from the V2 contract")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name=?", (name,)).fetchone():
        raise ValueError(f"existing table {name} has an unsupported trigger")
    return True


def _upgrade_collection_table(db: sqlite3.Connection, name: str, ddl: str) -> bool:
    """Upgrade the first-version operation CHECK while preserving every row."""
    row = db.execute(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (name,),
    ).fetchone()
    if row is None or _norm(row[0]) == _norm(ddl):
        return False
    if name == "sessions":
        candidates = ("""CREATE TABLE sessions (
            session_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(session_id > 0),
            task_id INTEGER NOT NULL REFERENCES tasks(task_id),
            source_id INTEGER NOT NULL CHECK(source_id > 0),
            generation_id INTEGER NOT NULL CHECK(generation_id > 0)
        ) STRICT""",)
    else:
        candidates = []
        operation_clauses = (
            "('FIT_AP_OPTICAL','SWITCH_LLDP','AC_MESH_LINK','MR_MESH_LINK','HEARTBEAT','SYSLOG','AC_FIT_AP_RESOURCES','SWITCH_PORT_INVENTORY')",
            "('FIT_AP_OPTICAL','SWITCH_LLDP','AC_MESH_LINK','MR_MESH_LINK','HEARTBEAT','SYSLOG')",
            "('FIT_AP_OPTICAL','SWITCH_LLDP','AC_MESH_LINK','MR_MESH_LINK','HEARTBEAT')",
            "('FIT_AP_OPTICAL','SWITCH_LLDP','AC_MESH_LINK','MR_MESH_LINK')",
            "('FIT_AP_OPTICAL','SWITCH_LLDP')",
        )
        for operations in operation_clauses:
            item = ddl.replace(operation_clauses[0], operations)
            if item == ddl and operations != operation_clauses[0]:
                continue
            # Older development roots kept nullable scope columns so the
            # site-level SYSLOG admission could remain a valid row. Preserve
            # that semantic while rebuilding only the operation CHECK.
            legacy = item
            marker = "    CHECK((operation='SYSLOG' AND "
            if marker in legacy and "SYSLOG" not in operations:
                legacy = legacy[:legacy.index(marker)].rstrip().rstrip(",") + "\n) STRICT"
            candidates.append(legacy)
            for field in ("source_id", "generation_id", "device_id", "address_id"):
                item = item.replace(
                    f"{field} INTEGER CHECK({field} IS NULL OR {field} > 0)",
                    f"{field} INTEGER NOT NULL CHECK({field} > 0)",
                )
            item = item.replace(
                "    role TEXT CHECK(role IS NULL OR role IN ('PRIMARY','BACKUP'))",
                "    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP'))",
            )
            marker = "    CHECK((operation='SYSLOG' AND "
            if marker in item:
                item = item[:item.index(marker)].rstrip().rstrip(",") + "\n) STRICT"
            candidates.append(item)
        if name == "collection_admissions":
            candidates.extend(item.replace(
                "REFERENCES sessions(session_id)", 'REFERENCES "sessions__v1"(session_id)',
            ) for item in tuple(candidates))
        candidates = tuple(candidates)
    if _norm(row[0]) not in {_norm(item) for item in candidates} or db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name=?", (name,),
    ).fetchone():
        raise ValueError(f"existing table {name} differs from the V2 contract")
    columns = [item[1] for item in db.execute(f"PRAGMA table_info({name})").fetchall()]
    quoted = ",".join('"' + column.replace('"', '""') + '"' for column in columns)
    old_name = f"{name}__v1"
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (old_name,)).fetchone():
        raise ValueError(f"legacy upgrade target already exists: {old_name}")
    db.execute(f"ALTER TABLE {name} RENAME TO {old_name}")
    db.execute(ddl)
    db.execute(f"INSERT INTO {name}({quoted}) SELECT {quoted} FROM {old_name}")
    db.execute(f"DROP TABLE {old_name}")
    return True


def _backup(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(f"backup target already exists: {destination}")
    with sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True) as src, sqlite3.connect(destination) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError(f"backup verification failed: {destination}")


def _mutate(path: Path, site_id: int, domain: str, statements: tuple[tuple[str, str], ...], indexes=()) -> list[str]:
    if any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError(f"database has live journal sidecars: {path}")
    created: list[str] = []
    with sqlite3.connect(path, isolation_level=None, timeout=0) as db:
        rebuilds_sessions = any(name == "sessions" for name, _ddl in statements)
        db.execute("PRAGMA foreign_keys=OFF" if rebuilds_sessions else "PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError(f"database is not in DELETE journal mode: {path}")
        if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
            (site_id, domain, foundation._SCHEMA_VERSION),
        ]:
            raise ValueError(f"database identity mismatch: {path}")
        db.execute("BEGIN IMMEDIATE")
        try:
            for name, ddl in statements:
                # This historical development maintenance is not a CONFIG_SNAPSHOT
                # upgrade or downgrade authority. An already-expanded exact
                # contract must remain untouched.
                newer = {
                    "collection_admissions": foundation._COLLECTION_ADMISSION_DDL,
                    "collection_history_index": foundation._COLLECTION_HISTORY_INDEX_DDL,
                }.get(name)
                existing = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (name,)).fetchone()
                if newer and existing and _norm(existing[0]) == _norm(newer):
                    _verify_table(db, name, newer)
                    continue
                if _upgrade_collection_table(db, name, ddl):
                    created.append(f"{name}:upgraded")
                elif not _verify_table(db, name, ddl):
                    db.execute(ddl)
                    created.append(name)
            for name, table, ddl in indexes:
                row = db.execute("SELECT type,tbl_name,sql FROM sqlite_schema WHERE name=?", (name,)).fetchone()
                if row is None:
                    db.execute(ddl)
                    created.append(name)
                elif row[:2] != ("index", table) or _norm(row[2] or "") != _norm(ddl):
                    raise ValueError(f"existing index {name} differs from the V2 contract")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            if rebuilds_sessions:
                db.execute("PRAGMA foreign_keys=ON")
            raise
        if rebuilds_sessions:
            db.execute("PRAGMA foreign_keys=ON")
            violations = db.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise ValueError(f"foreign key check failed after mutation: {violations}")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError(f"quick_check failed after mutation: {path}")
    return created


def migrate(root: Path, site_ids: tuple[int, ...], backup_root: Path) -> list[tuple[int, tuple[str, ...]]]:
    root = root.resolve()
    if root != Path(r"D:/NetConsoleData-dev-v2").resolve():
        raise ValueError("this migration is restricted to D:/NetConsoleData-dev-v2")
    marker = root / ".netconsole-v2-persistent"
    if not marker.is_file():
        raise ValueError("V2 persistent root marker is missing")
    marker_body = json.loads(marker.read_text(encoding="utf-8"))
    if marker_body.get("kind") != "netconsole-v2-persistent" or marker_body.get("profile") != "integer-v2" or marker_body.get("state") != "READY":
        raise ValueError("V2 persistent root marker is not READY integer-v2")
    results: list[tuple[int, tuple[str, ...]]] = []
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for site_id in site_ids:
        site = root / str(site_id)
        if not site.is_dir() or not (site / "ready").is_file():
            raise ValueError(f"V2 site is not READY: {site}")
        created: list[str] = []
        for domain in ("dynamic", "tasks", "history"):
            source = site / f"{domain}.sqlite3"
            backup = backup_root / f"v2-collection-schema-{stamp}" / str(site_id) / source.name
            _backup(source, backup)
        created.extend(_mutate(
            site / "dynamic.sqlite3", site_id, "dynamic",
            (("fit_ap_optical_current", foundation._FIT_AP_OPTICAL_DDL),
             ("fit_ap_resource_current", foundation._FIT_AP_RESOURCE_CURRENT_DDL),
             ("switch_lldp_current", foundation._SWITCH_LLDP_CURRENT_DDL),
             ("switch_port_current", foundation._SWITCH_PORT_CURRENT_DDL)),
        ))
        created.extend(_mutate(
            site / "tasks.sqlite3", site_id, "tasks",
            (("sessions", foundation._COLLECTION_SESSIONS_DDL),
             ("collection_admissions", foundation._PRE_CONFIG_ADMISSION_DDL),),
        ))
        created.extend(_mutate(
            site / "history.sqlite3", site_id, "history",
            (("collection_history_index", foundation._PRE_CONFIG_HISTORY_DDL),
             ("fit_ap_resource_facts", foundation._FIT_AP_RESOURCE_FACTS_DDL),
             ("switch_port_facts", foundation._SWITCH_PORT_FACTS_DDL),
             ("ac_mesh_link_observations", foundation._AC_MESH_LINK_DDL),
             ("mr_mesh_link_observations", foundation._MR_MESH_LINK_DDL)),
            (("collection_history_target_time", "collection_history_index", foundation._COLLECTION_HISTORY_LOOKUP_DDL),
             ("collection_history_raw_locator", "collection_history_index", foundation._COLLECTION_HISTORY_RAW_LOCATOR_DDL)),
        ))
        results.append((site_id, tuple(created)))
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(r"D:/NetConsoleData-dev-v2"))
    parser.add_argument("--site", type=int, action="append", required=True)
    parser.add_argument("--backup-root", type=Path, default=Path(r"D:/study/NetConsole-Workspace/diagnostic"))
    args = parser.parse_args()
    results = migrate(args.root, tuple(dict.fromkeys(args.site)), args.backup_root)
    for site_id, created in results:
        print(f"site={site_id} created={','.join(created) if created else 'already-ready'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
