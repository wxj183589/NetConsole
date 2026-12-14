"""Materialize reliable legacy rail-organization evidence in the current schema.

Only explicit ``__base_station__`` rows are promoted.  Section rows remain in
the current base-data tables because the current model derives paired interval
views from those rows; this tool does not invent a section node or a line.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from netconsole.core.database import Database  # noqa: E402
from netconsole.repositories.rail_infrastructure_repository import (  # noqa: E402
    RailInfrastructureRepository,
)
from netconsole.services.database_upgrade.sqlite_consistency import diagnose_sqlite  # noqa: E402


class RailInfrastructureMigrationError(RuntimeError):
    """Raised when legacy organization evidence is unsafe to promote."""


_NODE_TYPES = {"station", "depot", "parking_yard"}


def _text(value: object) -> str:
    return str(value or "").strip()


def _source_uri(path: Path) -> str:
    # The caller proves source consistency before migration.  ``mode=ro`` still
    # reads a valid WAL; ``immutable=1`` would hide committed rows in a fixture
    # whose WAL has not been checkpointed.
    return path.resolve().as_uri() + "?mode=ro"


def _station_evidence(source_db: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read explicit station rows and reject ambiguous identity evidence."""

    with closing(sqlite3.connect(_source_uri(source_db), uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ap_extension_points'"
        ).fetchone()
        if table is None:
            raise RailInfrastructureMigrationError("SOURCE_BASE_DATA_TABLE_MISSING")
        rows = connection.execute(
            "SELECT station_id, station_name, raw_payload_json "
            "FROM ap_extension_points WHERE belong_type='__base_station__' "
            "ORDER BY station_id, id"
        )
        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        by_station_id: dict[str, dict[str, Any]] = {}
        by_node_uid: dict[str, dict[str, Any]] = {}
        for row in rows:
            station_id = _text(row["station_id"])
            name = _text(row["station_name"])
            try:
                payload = json.loads(row["raw_payload_json"] or "{}")
            except (TypeError, ValueError):
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            node_uid = _text(payload.get("node_uid"))
            kind = _text(payload.get("node_type"))
            code = _text(payload.get("code")) or _text(payload.get("source_order_text"))
            item = {
                "station_id": station_id,
                "node_uid": node_uid,
                "kind": kind,
                "code": code,
                "name": name or _text(payload.get("canonical_station_name")),
                "sort_order": payload.get("sort_order") or payload.get("source_order") or 0,
            }
            reason = ""
            if not station_id or not item["name"] or not node_uid:
                reason = "MISSING_EXPLICIT_STATION_ID_NAME_OR_NODE_UID"
            elif kind not in _NODE_TYPES:
                reason = f"UNSUPPORTED_NODE_TYPE:{kind or 'empty'}"
            elif station_id in by_station_id and by_station_id[station_id] != item:
                reason = "DUPLICATE_STATION_ID_CONFLICT"
            elif node_uid in by_node_uid and by_node_uid[node_uid] != item:
                reason = "DUPLICATE_NODE_UID_CONFLICT"
            if reason:
                rejected.append({**item, "reason": reason})
                continue
            by_station_id[station_id] = item
            by_node_uid[node_uid] = item
            accepted.append(item)
        return accepted, rejected


def migrate_rail_infrastructure(
    source_db: Path,
    target_db: Path,
    *,
    site_id: str,
) -> dict[str, Any]:
    """Promote explicit station evidence and initialize current organization relations."""

    source_db = source_db.resolve(strict=True)
    target_db = target_db.resolve(strict=True)
    if source_db == target_db:
        raise RailInfrastructureMigrationError("SOURCE_AND_TARGET_MUST_DIFFER")
    before = diagnose_sqlite(source_db)
    if before.get("migration_status") != "PASS":
        raise RailInfrastructureMigrationError(
            f"SOURCE_CONSISTENCY_NOT_PROVEN:{before.get('reason', before.get('consistency_status'))}"
        )
    accepted, rejected = _station_evidence(source_db)
    report: dict[str, Any] = {
        "format": "netconsole-d226-rail-infrastructure-migration-v1",
        "source_db": str(source_db),
        "target_db": str(target_db),
        "site_id": site_id,
        "promotion_policy": "EXPLICIT_BASE_STATION_ROWS_ONLY",
        "source_station_rows": len(accepted) + len(rejected),
        "accepted_station_rows": len(accepted),
        "rejected_station_rows": len(rejected),
        "rejected": rejected,
        "status": "PARTIAL" if rejected else "PASS",
        "organization_initialized": False,
        "device_links_added": 0,
        "node_types": {},
        "source_consistency": {
            "status": "PASS",
            "fingerprint": before.get("consistency_fingerprint"),
        },
    }
    if not accepted:
        after = diagnose_sqlite(source_db)
        if (
            after.get("migration_status") != "PASS"
            or after.get("consistency_fingerprint") != before.get("consistency_fingerprint")
        ):
            raise RailInfrastructureMigrationError("SOURCE_CHANGED_DURING_RAIL_MIGRATION")
        report["status"] = "BLOCKED"
        report["reason"] = "NO_RELIABLE_STATION_EVIDENCE"
        return report
    stations = {
        key: {
            "uid": item["node_uid"],
            "kind": item["kind"],
            "code": item["code"],
            "name": item["name"],
        }
        for item in accepted
        for key in (item["station_id"], item["node_uid"])
    }
    before_links: int
    after_links: int
    database = Database(target_db)
    with closing(database.connect_readonly()) as connection, connection:
        before_links = int(
            connection.execute("SELECT count(*) FROM rail_infra_device_link").fetchone()[0]
        )
        marker = connection.execute(
            "SELECT 1 FROM schema_metadata WHERE key='rail_organization_initialized_v1'"
        ).fetchone()
    if marker is None:
        revision = RailInfrastructureRepository(database).base_revision()
        RailInfrastructureRepository(database).initialize_organization(site_id, stations, revision)
    with closing(database.connect_readonly()) as connection, connection:
        after_links = int(
            connection.execute("SELECT count(*) FROM rail_infra_device_link").fetchone()[0]
        )
        nodes = [
            dict(row)
            for row in connection.execute(
                "SELECT node_type, count(*) AS count FROM rail_infra_node GROUP BY node_type"
            )
        ]
        report["organization_initialized"] = connection.execute(
            "SELECT 1 FROM schema_metadata WHERE key='rail_organization_initialized_v1'"
        ).fetchone() is not None
    report["device_links_added"] = max(0, after_links - before_links)
    report["node_types"] = {row["node_type"]: row["count"] for row in nodes}
    if not report["organization_initialized"]:
        report["status"] = "BLOCKED"
        report["reason"] = "ORGANIZATION_MARKER_NOT_WRITTEN"
    after = diagnose_sqlite(source_db)
    if (
        after.get("migration_status") != "PASS"
        or after.get("consistency_fingerprint") != before.get("consistency_fingerprint")
    ):
        raise RailInfrastructureMigrationError("SOURCE_CHANGED_DURING_RAIL_MIGRATION")
    return report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-db", type=Path, required=True)
    parser.add_argument("--target-db", type=Path, required=True)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        report = migrate_rail_infrastructure(args.source_db, args.target_db, site_id=args.site_id)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": report["status"], "accepted": report["accepted_station_rows"]}))
        return 0 if report["status"] == "PASS" else 2
    except (OSError, sqlite3.Error, RailInfrastructureMigrationError) as exc:
        print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
