"""Build fresh site devices.db files from reconciled facts and a release schema template.

The facts root contains sites/<site>/db/devices.db produced by the audited source
mapping and increment reconciliation. The template is a database initialized by
the target release with all required modules enabled. Only its DDL is consumed.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from scripts.maintenance.stage_rail_engineering import table_fingerprints


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)


def rebuild_site(source: Path, template: sqlite3.Connection, target: Path) -> dict:
    target.parent.mkdir(parents=True, exist_ok=False)
    with closing(read_only(source)) as facts, closing(sqlite3.connect(target)) as dst, dst:
        facts.execute("BEGIN")
        before = table_fingerprints(facts, sort_columns=True)
        schema = template.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
            "AND sql IS NOT NULL ORDER BY rowid"
        ).fetchall()
        tables = {name for kind, name, _ in schema if kind == "table"}
        if unknown := set(before) - tables:
            raise ValueError(f"{source}: source tables missing in release schema: {sorted(unknown)}")
        for added in tables - set(before):
            if template.execute(f"SELECT 1 FROM {quote(added)} LIMIT 1").fetchone():
                raise ValueError(f"{added}: release seed data needs explicit mapping")
        if "schema_metadata" in tables and "schema_metadata" in before:
            version_query = "SELECT value FROM schema_metadata WHERE key='schema_version'"
            if facts.execute(version_query).fetchall() != template.execute(version_query).fetchall():
                raise ValueError(f"{source}: facts need migration to the release schema_version")
        dst.execute("PRAGMA foreign_keys=ON")
        dst.execute("BEGIN")
        dst.execute("PRAGMA defer_foreign_keys=ON")
        for kind, _, sql in schema:
            if kind == "table":
                dst.execute(sql)
        for name, fingerprint in before.items():
            table = quote(name)
            destination = [r[1] for r in dst.execute(f"PRAGMA table_info({table})")]
            if sorted(destination) != fingerprint["columns"]:
                raise ValueError(f"{name}: source columns differ from the release schema")
            cols = ", ".join(quote(c) for c in destination)
            params = ", ".join("?" for _ in destination)
            has_pk = any(row[5] for row in facts.execute(f"PRAGMA table_info({table})"))
            order = "" if has_pk else " ORDER BY rowid"
            rows = facts.execute(f"SELECT {cols} FROM {table}{order}")
            dst.executemany(f"INSERT INTO {table} ({cols}) VALUES ({params})", rows)
        if facts.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
            dst.execute("DELETE FROM sqlite_sequence")
            dst.executemany("INSERT INTO sqlite_sequence(name,seq) VALUES (?,?)",
                            facts.execute("SELECT name,seq FROM sqlite_sequence"))
        # Reinstall revision and audit triggers after loading already audited facts.
        for kind, _, sql in schema:
            if kind != "table":
                dst.execute(sql)
        for pragma in ("user_version", "application_id"):
            version = int(template.execute(f"PRAGMA {pragma}").fetchone()[0])
            dst.execute(f"PRAGMA {pragma}={version}")
        after = table_fingerprints(dst, sort_columns=True)
        if any(after.get(name) != fingerprint for name, fingerprint in before.items()):
            raise ValueError(f"{source}: row count or content fingerprint mismatch")
        if dst.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError(f"{source}: foreign key violation")
        if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError(f"{source}: integrity check failed")
        return after


def rebuild(facts: Path, template: Path, output: Path, *, expected_sites: int = 9,
            recover_legacy_optical: bool = False) -> None:
    facts, template, output = facts.resolve(strict=True), template.resolve(strict=True), output.resolve()
    if output.exists() or facts.is_relative_to(output) or output.is_relative_to(facts):
        raise ValueError("use a fresh output directory disjoint from source facts")
    sites = sorted((facts / "sites").iterdir())
    if len(sites) != expected_sites or not all((s / "db/devices.db").is_file() for s in sites):
        raise ValueError("site inventory differs from the expected database count")
    with TemporaryDirectory(prefix=".fact-rebuild-", dir=output.parent) as temp:
        staging = Path(temp) / "dataset"
        report = {}
        optical = {}
        for site in sites:
            rel = Path("sites") / site.name / "db/devices.db"
            schema_path = template / rel if template.is_dir() else template
            with closing(read_only(schema_path)) as schema:
                schema.execute("BEGIN")
                report[site.name] = rebuild_site(facts / rel, schema, staging / rel)
            if recover_legacy_optical:
                from scripts.maintenance.rebuild_legacy_optical import assemble_site

                with closing(read_only(staging / rel)) as db:
                    old_meta = {r[0]: r[1:] for r in db.execute("SELECT * FROM schema_metadata")}
                optical[site.name] = assemble_site(staging / rel, site.name, staging / "optical-evidence")
                with closing(read_only(staging / rel)) as db:
                    new_meta = {r[0]: r[1:] for r in db.execute("SELECT * FROM schema_metadata")}
                    if old_meta.keys() != new_meta.keys():
                        raise ValueError(f"{site.name}: metadata keys changed")
                    for key, current in new_meta.items():
                        if current == old_meta[key]:
                            continue
                        if (key not in {"trackside_ap_history_revision", "trackside_ap_business_revision"}
                                or int(current[0]) <= int(old_meta[key][0]) or current[1] != old_meta[key][1]):
                            raise ValueError(f"{site.name}: unexpected metadata change for {key}")
                    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
                        raise ValueError(f"{site.name}: reconstructed main database failed integrity checks")
                    final = table_fingerprints(db, sort_columns=True)
                    for table, entry in report[site.name].items():
                        if table not in ("optical_history", "optical_current", "schema_metadata") and final[table] != entry:
                            raise ValueError(f"{site.name}: optical assembly modified {table}")
                    report[site.name] = final
        if optical:
            (staging / "optical-reconciliation.json").write_text(
                json.dumps(optical, ensure_ascii=False, indent=2), encoding="utf-8")
        (staging / "site-facts-reconciliation.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        # Windows scanners can briefly hold newly closed database files.
        for attempt in range(6):
            try:
                staging.rename(output)
                break
            except PermissionError:
                if attempt == 5 or output.exists():
                    raise
                sleep(0.1 * (attempt + 1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("facts_root", type=Path)
    parser.add_argument("release_schema_db", type=Path, help="release-initialized database or per-site template root")
    parser.add_argument("output", type=Path)
    parser.add_argument("--recover-legacy-optical", action="store_true")
    args = parser.parse_args()
    allowed = (Path(__file__).resolve().parents[3] / "test-data/NetConsole").resolve()
    if allowed not in args.output.resolve().parents:
        parser.error("output must be a new workspace test-data/NetConsole subdirectory")
    rebuild(args.facts_root, args.release_schema_db, args.output, recover_legacy_optical=args.recover_legacy_optical)


if __name__ == "__main__":
    main()
