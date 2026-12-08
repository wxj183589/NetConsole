"""Rebuild production site device databases in a fresh workspace candidate directory."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from netconsole.core.ap_design_schema import AP_DESIGN_SCHEMA, AP_DESIGN_SCHEMA_VERSION
from netconsole.core.database import CURRENT_SCHEMA_VERSION, Database, _execute_sql_script_in_transaction
from netconsole.core.rail_infrastructure_schema import RAIL_DEVICE_ENGINEERING_REVISION_SCHEMA, RAIL_INFRASTRUCTURE_SCHEMA_VERSION
from netconsole.repositories.rail_ap_engineering_repository import FIT_AP_METADATA_FIELDS


def table_fingerprints(conn: sqlite3.Connection, *, sort_columns: bool = False) -> dict:
    result = {}
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
        table = '"' + name.replace('"', '""') + '"'
        columns = list(conn.execute(f"PRAGMA table_info({table})"))
        if sort_columns:
            columns.sort(key=lambda col: col[1])
        order = sorted((row[5], index + 1) for index, row in enumerate(columns) if row[5])
        sort = ", ".join(str(index) for _, index in order) or "rowid"
        digest = hashlib.sha256()
        count = 0
        select = ", ".join('"' + col[1].replace('"', '""') + '"' for col in columns)
        for row in conn.execute(f"SELECT {select} FROM {table} ORDER BY {sort}"):
            encoded = json.dumps(tuple(row), ensure_ascii=True, separators=(",", ":"), default=lambda blob: {"blob": blob.hex()})
            digest.update(encoded.encode("ascii") + b"\n")
            count += 1
        result[name] = {"count": count, "sha256": digest.hexdigest(), "columns": [column[1] for column in columns]}
    return result


def metadata_rows(conn: sqlite3.Connection) -> dict:
    return {
        table: {row[0]: row[1:] for row in conn.execute(f"SELECT * FROM {table}")}
        for table in ("schema_metadata", "ap_identity_source_state")
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    }


def expected_metadata_change(table: str, before: dict, after: dict) -> bool:
    if before.keys() - after.keys():
        return False
    for key, row in after.items():
        previous = before.get(key)
        if previous == row:
            continue
        value = row[0]
        if table == "ap_identity_source_state":
            if key != "current" or previous is None or value < previous[0]:
                return False
        elif key == "schema_version":
            if value != CURRENT_SCHEMA_VERSION:
                return False
        elif key == "rail_infrastructure_schema_version":
            if value != RAIL_INFRASTRUCTURE_SCHEMA_VERSION:
                return False
        elif key in {"base_data_revision", "trackside_ap_business_revision", "trackside_ap_fit_ap_resource_revision", "trackside_ap_treatment_event_revision"}:
            if not str(value).isdigit() or (previous is not None and int(value) < int(previous[0])):
                return False
        elif key == "ap_optical_treatment_serial_backfill":
            try:
                counts = json.loads(value)
                if counts != {"AMBIGUOUS": 0, "MATCHED": 0, "UNMATCHED": 0}:
                    return False
            except (TypeError, ValueError):
                return False
        else:
            return False
    return True


def reconcile_old_tables(before: dict, after: dict, before_metadata: dict, after_metadata: dict) -> tuple[list[str], dict]:
    unexpected = []
    expected = {}
    for table, fingerprint in before.items():
        current = after.get(table)
        if current == fingerprint:
            continue
        if current is not None and fingerprint["count"] == current["count"] == 0:
            expected[table] = "empty_table_schema_change"
        elif table in before_metadata and current is not None and current["columns"] == fingerprint["columns"] and expected_metadata_change(table, before_metadata[table], after_metadata.get(table, {})):
            expected[table] = "known_migration_metadata"
        else:
            unexpected.append(table)
    return unexpected, expected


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
            before_metadata = metadata_rows(copy)
            previous_engineering = set(copy.execute("SELECT * FROM rail_ap_engineering")) if "rail_ap_engineering" in before else set()
            previous_device_engineering = set(copy.execute("SELECT * FROM rail_device_engineering")) if "rail_device_engineering" in before else set()
    database = Database(target)
    database.initialize()
    with closing(sqlite3.connect(target)) as conn:
        fields = ", ".join(FIT_AP_METADATA_FIELDS)
        existing_ap = set(conn.execute(f"SELECT {fields} FROM rail_ap_engineering"))
        new_ap = set()
        if "ac_fit_ap_metadata" in before:
            new_ap = set(conn.execute(f"SELECT {fields} FROM ac_fit_ap_metadata "
                                      "WHERE NOT EXISTS (SELECT 1 FROM rail_ap_engineering r WHERE r.ap_uuid=ac_fit_ap_metadata.ap_uuid)"))
            placeholders = ", ".join("?" for _ in FIT_AP_METADATA_FIELDS)
            conn.executemany(f"INSERT INTO rail_ap_engineering ({fields}) VALUES ({placeholders})", sorted(new_ap, key=lambda row: row[0]))
        existing_devices = set(conn.execute("SELECT * FROM rail_device_engineering"))
        new_devices = set(conn.execute("""SELECT device_uuid, station_id, COALESCE(station, ''), project_phase, updated_at FROM devices
            WHERE NOT EXISTS (SELECT 1 FROM rail_device_engineering r WHERE r.device_uuid=devices.device_uuid)"""))
        null_stations = conn.execute("""SELECT device_uuid FROM devices WHERE station IS NULL
            AND NOT EXISTS (SELECT 1 FROM rail_device_engineering r WHERE r.device_uuid=devices.device_uuid)""").fetchall()
        conn.execute("""INSERT INTO rail_device_engineering
            (device_uuid, station_id, station_name, project_phase, updated_at)
            SELECT device_uuid, station_id, COALESCE(station, ''), project_phase, updated_at FROM devices
            WHERE NOT EXISTS (SELECT 1 FROM rail_device_engineering r WHERE r.device_uuid=devices.device_uuid)""")
        # The compatibility projection trigger writes the canonical empty station
        # label. Preserve the valid legacy NULL representation in this rebuild.
        conn.executemany("UPDATE devices SET station=NULL WHERE device_uuid=?", null_stations)
        conn.commit()
        actual_ap = set(conn.execute(f"SELECT {fields} FROM rail_ap_engineering"))
        current_device_engineering = set(conn.execute("SELECT * FROM rail_device_engineering"))
        expected_ap = existing_ap | new_ap
        expected_devices = existing_devices | new_devices
        missing = len(expected_ap ^ actual_ap)
        missing_device_engineering = len(expected_devices ^ current_device_engineering)
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        after = table_fingerprints(conn)
        after_metadata = metadata_rows(conn)
        current_engineering = set(conn.execute("SELECT * FROM rail_ap_engineering"))
    database.initialize(startup_policy="production_safe")
    changed, expected = reconcile_old_tables(before, after, before_metadata, after_metadata)
    if "rail_ap_engineering" in changed and missing == 0 and previous_engineering <= current_engineering:
        changed.remove("rail_ap_engineering")
        expected["rail_ap_engineering"] = "legacy_engineering_backfill"
    if ("rail_device_engineering" in changed and missing_device_engineering == 0
            and previous_device_engineering <= current_device_engineering):
        changed.remove("rail_device_engineering")
        expected["rail_device_engineering"] = "legacy_device_engineering_backfill"
    return {"integrity": integrity, "foreign_key_violations": len(fk), "missing_engineering": missing,
            "missing_device_engineering": missing_device_engineering,
            "before": before, "after": after, "changed_old_tables": changed, "expected_old_table_changes": expected}


def retire_ap_metadata(target: Path) -> None:
    """Remove the reconciled legacy AP table from an isolated candidate."""
    with closing(sqlite3.connect(target.as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ac_fit_ap_metadata'").fetchone():
            if conn.execute("""SELECT 1 FROM ac_fit_ap_metadata legacy WHERE NOT EXISTS (
                    SELECT 1 FROM rail_ap_engineering rail WHERE rail.ap_uuid=legacy.ap_uuid) LIMIT 1""").fetchone():
                raise ValueError("legacy AP engineering row does not have a rail authority")
        conn.execute("DROP VIEW IF EXISTS rail_ap_engineering_read")
        conn.execute("DROP TABLE IF EXISTS ac_fit_ap_metadata")
        conn.execute("""INSERT OR IGNORE INTO schema_metadata(key, value, created_at, updated_at)
            VALUES ('legacy_ap_metadata_retired', '1', datetime('now'), datetime('now'))""")
        if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",) or conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("AP metadata retirement integrity check failed")


def retire_fit_ap_resource_engineering(target: Path) -> None:
    """Retire empty engineering columns while retaining the observed site hint."""
    with closing(sqlite3.connect(target.as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        for table, fields in (
            ("ac_fit_ap_resources", ("mileage", "location_note", "direction")),
            ("ap_entities", ("milestone", "location_note", "direction")),
        ):
            columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            for field in fields:
                if field not in columns:
                    continue
                if conn.execute(f"SELECT 1 FROM {table} WHERE NULLIF(TRIM({field}), '') IS NOT NULL LIMIT 1").fetchone():
                    raise ValueError(f"unreconciled FIT AP engineering field: {table}.{field}")
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {field}")
        if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",) or conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("FIT AP resource retirement integrity check failed")


def retire_device_engineering_columns(target: Path) -> None:
    with closing(sqlite3.connect(target.as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        columns = {row[1] for row in conn.execute("PRAGMA table_info(devices)")}
        fields = {"station", "station_id", "project_phase"}
        if not fields & columns:
            return
        if not fields <= columns or conn.execute("""SELECT 1 FROM devices d
                LEFT JOIN rail_device_engineering r USING (device_uuid)
                WHERE r.device_uuid IS NULL OR COALESCE(d.station,'') != r.station_name
                  OR d.station_id != r.station_id OR d.project_phase != r.project_phase LIMIT 1""").fetchone():
            raise ValueError("unreconciled device engineering fields")
        conn.execute("DROP TRIGGER IF EXISTS trg_rail_device_engineering_projection_insert")
        conn.execute("DROP TRIGGER IF EXISTS trg_rail_device_engineering_projection_update")
        conn.execute("DROP INDEX IF EXISTS idx_devices_station_id")
        conn.execute("DROP INDEX IF EXISTS idx_devices_project_phase")
        for field in sorted(fields):
            conn.execute(f"ALTER TABLE devices DROP COLUMN {field}")
        _execute_sql_script_in_transaction(conn, RAIL_DEVICE_ENGINEERING_REVISION_SCHEMA)
        conn.execute("""INSERT INTO schema_metadata(key, value, created_at, updated_at)
            VALUES ('legacy_device_engineering_retired', '1', datetime('now'), datetime('now'))""")
        if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",) or conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("device engineering retirement integrity check failed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development", type=Path)
    parser.add_argument("--retire-ap-metadata", action="store_true")
    parser.add_argument("--retire-device-engineering", action="store_true")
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
            if (not result["changed_old_tables"] and not result["missing_engineering"]
                    and not result["missing_device_engineering"] and not result["foreign_key_violations"]
                    and result["integrity"] == [("ok",)]):
                if args.retire_ap_metadata:
                    retire_ap_metadata(target)
                    retire_fit_ap_resource_engineering(target)
                    result["retired_ap_metadata"] = True
                if args.retire_device_engineering:
                    retire_device_engineering_columns(target)
                    Database(target).initialize(startup_policy="production_safe")
                    result["retired_device_engineering"] = True
        except Exception as exc:
            result = {"error": f"{type(exc).__name__}: {exc}"}
        results[site.name] = result
        print(site.name, result.get("error") or result["changed_old_tables"], flush=True)
        evidence.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return int(not results or any(r.get("error") or r.get("foreign_key_violations") or r.get("missing_engineering") or r.get("missing_device_engineering")
                                  or r.get("integrity") != [("ok",)] or r.get("changed_old_tables") for r in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
