"""Rebuild converted site facts into the product schema. Keep converted inputs and manifests for rollback."""

from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.maintenance.rebuild_site_facts import quote, read_only, rebuild_site
from scripts.maintenance.stage_rail_engineering import table_fingerprints
from netconsole.core.ap_design_schema import AP_DESIGN_SCHEMA
from netconsole.repositories.history_store import OUTBOX_SCHEMA


# Retired modules and SNMPv3 fields are recoverable in the retained, fingerprinted input.
RETIRED_TABLES = (
    "wifi_observations",
    "wifi_survey_points",
    "wifi_floor_plans",
    "wifi_survey_sessions",
    "cloud_sync_documents",
    "cloud_sync_runs",
    "cloud_sync_profiles",
)
RETIRED_DEVICE_FIELDS = (
    "snmp_context_name",
    "snmp_rw_community",
    "snmp_v3_enabled",
    "snmp_version",
    "snmpv3_auth_password",
    "snmpv3_auth_protocol",
    "snmpv3_priv_password",
    "snmpv3_priv_protocol",
    "snmpv3_security_level",
    "snmpv3_username",
)


def build(converted: Path, base: Path, out: Path):
    manifests = sorted(converted.glob("*/manifest.json"))
    if len(manifests) != 9 or out.exists():
        raise ValueError("require nine converted sites and a fresh staging destination")
    with TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp)
        candidate = work / "candidate"
        evidence = {}
        for manifest in manifests:
            site = manifest.parent.name
            meta = json.loads(manifest.read_text(encoding="utf-8"))
            source = manifest.parent / "devices.db"
            scratch = work / "input.db"
            with (
                closing(read_only(source)) as original,
                closing(sqlite3.connect(scratch)) as facts,
                closing(read_only(base)) as product,
                closing(sqlite3.connect(":memory:")) as schema,
            ):
                original.execute("BEGIN")
                if (
                    meta["site"] != site
                    or table_fingerprints(original) != meta["after"]
                ):
                    raise ValueError(f"{site}: converted facts changed")
                original.backup(facts)
                product.backup(schema)
                tables = set(meta["after"])
                if "rail_ap_design_schema" in tables:
                    for sql in AP_DESIGN_SCHEMA:
                        schema.execute(sql)
                if {"history_outbox", "history_state"} & tables:
                    schema.executescript(OUTBOX_SCHEMA)
                archived = {}
                for table in RETIRED_TABLES:
                    if table not in tables:
                        continue
                    if table != "cloud_sync_profiles" and meta["after"][table]["count"]:
                        raise ValueError(
                            f"{site}: populated retired table {table} requires review"
                        )
                    archived[table] = meta["after"][table]
                    facts.execute(f"DROP TABLE {quote(table)}")
                fields = set(meta["after"]["devices"]["columns"])
                removed = sorted(fields.intersection(RETIRED_DEVICE_FIELDS))
                if removed:
                    if facts.execute(
                        "SELECT 1 FROM devices WHERE COALESCE(snmp_v3_enabled,0) != 0 LIMIT 1"
                    ).fetchone():
                        raise ValueError(
                            f"{site}: active SNMPv3 requires explicit mapping"
                        )
                    for name in removed:
                        facts.execute(f"ALTER TABLE devices DROP COLUMN {quote(name)}")
                added = []
                if "neighbor_name" not in meta["after"]["ac_fit_ap_optical"]["columns"]:
                    col = next(
                        c
                        for c in schema.execute("PRAGMA table_info(ac_fit_ap_optical)")
                        if c[1] == "neighbor_name"
                    )
                    if col[2].upper() != "TEXT" or (col[3] and col[4] is None):
                        raise ValueError("review release neighbor_name default")
                    ddl = (
                        "TEXT"
                        + (" NOT NULL" if col[3] else "")
                        + (" DEFAULT " + col[4] if col[4] is not None else "")
                    )
                    facts.execute(
                        "ALTER TABLE ac_fit_ap_optical ADD COLUMN neighbor_name " + ddl
                    )
                    added.append("ac_fit_ap_optical.neighbor_name")
                facts.commit()
                result = rebuild_site(
                    scratch, schema, candidate / "sites" / site / "db/devices.db"
                )
                evidence[site] = {
                    "source_manifest": str(manifest.resolve()),
                    "retained_source_tables": archived,
                    "retained_device_columns": removed,
                    "added_defaults": added,
                    "result": result,
                }
            scratch.unlink()
        (candidate / "site-schema-reconciliation.json").write_text(
            json.dumps(evidence, ensure_ascii=False), encoding="utf-8"
        )
        candidate.rename(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("converted", "base", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    safe = Path(__file__).resolve().parents[3] / "test-data/NetConsole"
    if safe.resolve() not in args.output.resolve().parents:
        parser.error(
            "output must be under the isolated project test-data/NetConsole directory"
        )
    build(args.converted, args.base, args.output)
