"""Rebuild production site device databases in a fresh workspace candidate directory."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from netconsole.core.ap_design_schema import AP_DESIGN_SCHEMA, AP_DESIGN_SCHEMA_VERSION
from netconsole.core.database import Database
from netconsole.repositories.rail_ap_engineering_repository import FIT_AP_METADATA_FIELDS


def table_fingerprints(conn: sqlite3.Connection) -> dict:
    result = {}
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
        table = '"' + name.replace('"', '""') + '"'
        columns = list(conn.execute(f"PRAGMA table_info({table})"))
        order = sorted((row[5], index + 1) for index, row in enumerate(columns) if row[5])
        sort = ", ".join(str(index) for _, index in order) or "rowid"
        digest = hashlib.sha256()
        count = 0
        for row in conn.execute(f"SELECT * FROM {table} ORDER BY {sort}"):
            encoded = json.dumps(row, ensure_ascii=True, separators=(",", ":"), default=lambda blob: {"blob": blob.hex()})
            digest.update(encoded.encode("ascii") + b"\n")
            count += 1
        result[name] = {"count": count, "sha256": digest.hexdigest(), "columns": [column[1] for column in columns]}
    return result


def merge_design(source: Path, dev_site: Path, candidate: Path) -> dict:
    def site_meta(path: Path) -> str:
        return json.loads((path / "site_meta.json").read_text(encoding="utf-8-sig"))["site_uuid"]
    if not dev_site.is_dir():
        return {}
    if not site_meta(source) or site_meta(source) != site_meta(dev_site):
        raise ValueError("site UUID mismatch")
    dev_db = (dev_site / "db" / "devices.db").resolve()
    with closing(sqlite3.connect(candidate.resolve().as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("ATTACH DATABASE ? AS dev", (dev_db.as_uri() + "?mode=ro",))
        conn.execute("BEGIN IMMEDIATE")
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM dev.sqlite_master WHERE type='table' AND name GLOB 'rail_ap_design_*' ORDER BY name"
        )]
        if not tables:
            return {}
        if conn.execute("SELECT version FROM dev.rail_ap_design_schema").fetchall() != [(AP_DESIGN_SCHEMA_VERSION,)]:
            raise ValueError("unsupported design schema")
        if not conn.execute("SELECT 1 FROM main.sqlite_master WHERE name='rail_ap_design_schema'").fetchone():
            for statement in AP_DESIGN_SCHEMA:
                conn.execute(statement)
        conn.execute("PRAGMA defer_foreign_keys=ON")
        result = {}
        for table in tables:
            if not table.replace("_", "").isalnum():
                raise ValueError("invalid design table")
            def columns(db: str) -> list[str]:
                return [r[1] for r in conn.execute(f"PRAGMA {db}.table_info({table})")]
            if columns("main") != columns("dev"):
                raise ValueError(f"{table} column mismatch")
            if not conn.execute(f"SELECT 1 FROM main.{table} LIMIT 1").fetchone():
                conn.execute(f"INSERT INTO main.{table} SELECT * FROM dev.{table}")
            if conn.execute(f"SELECT * FROM dev.{table} EXCEPT SELECT * FROM main.{table} LIMIT 1").fetchone():
                raise ValueError(f"{table} row conflict")
            result[table] = conn.execute(f"SELECT COUNT(*) FROM dev.{table}").fetchone()[0]
        if conn.execute("""SELECT 1 FROM main.rail_ap_design_association a
                WHERE a.status='active' AND NOT EXISTS (SELECT 1 FROM main.ac_fit_ap_resources r WHERE r.ap_uuid=a.ap_uuid)
                LIMIT 1""").fetchone() or conn.execute("PRAGMA main.foreign_key_check").fetchone():
            raise ValueError("design reference mismatch")
        return result


def stage(source: Path, target: Path) -> dict:
    target.parent.mkdir(parents=True, exist_ok=False)
    # Pin a live SQLite read snapshot, including committed WAL frames.
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(target)) as copy:
            original.backup(copy)
            before = table_fingerprints(copy)
    database = Database(target)
    database.initialize()
    with closing(sqlite3.connect(target)) as conn:
        fields = ", ".join(FIT_AP_METADATA_FIELDS)
        conn.execute(f"INSERT INTO rail_ap_engineering ({fields}) SELECT {fields} FROM ac_fit_ap_metadata")
        conn.commit()
        missing = conn.execute(
            f"SELECT COUNT(*) FROM (SELECT {fields} FROM ac_fit_ap_metadata EXCEPT SELECT {fields} FROM rail_ap_engineering)"
        ).fetchone()[0]
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        after = table_fingerprints(conn)
    database.initialize(startup_policy="production_safe")
    return {"integrity": integrity, "foreign_key_violations": len(fk), "missing_engineering": missing,
            "before": before, "after": after, "changed_old_tables": [k for k,v in before.items() if after.get(k) != v]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    candidate = args.candidate.resolve()
    workspace = Path(__file__).resolve().parents[3]
    if not candidate.is_relative_to((workspace / "test-data" / "NetConsole").resolve()):
        parser.error("candidate must be a fresh NetConsole workspace test-data subdirectory")
    source = args.source.resolve()
    if source == candidate or source in candidate.parents or candidate in source.parents:
        parser.error("source and candidate must be disjoint")
    evidence = candidate.with_name(candidate.name + "-reconciliation.json")
    if evidence.exists():
        parser.error("candidate evidence already exists")
    candidate.mkdir(parents=True, exist_ok=False)
    results = {}
    for site in sorted((source / "sites").iterdir()):
        path = site / "db" / "devices.db"
        if not path.is_file():
            continue
        try:
            target = candidate / "sites" / site.name / "db" / "devices.db"
            result = stage(path, target)
            if args.development:
                result["design_increment"] = merge_design(site, args.development / "sites" / site.name, target)
        except Exception as exc:
            result = {"error": f"{type(exc).__name__}: {exc}"}
        results[site.name] = result
        print(site.name, result.get("error") or result["changed_old_tables"], flush=True)
        evidence.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return int(not results or any(r.get("error") or r.get("foreign_key_violations") or r.get("missing_engineering")
                                  or r.get("integrity") != [("ok",)] or r.get("changed_old_tables") for r in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
