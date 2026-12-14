"""Read-only diff of a current site database against one historical database.

The report is intentionally a decision aid, not a migration. It never writes a
source database and never emits credential values. A later recovery step must
consume its explicit INSERT/UPDATE/KEEP/CONFLICT decisions in an isolated
candidate.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable

from netconsole.core.ap_identity.normalizers import normalize_mac_key


HISTORICAL_ROOT_NAMES = {
    "netconsoledata-backup-1.5.23-20261208-2220",
    "netconsoledata-124",
    "netconsoledata.pre-1.5.24-20261209",
}
SECRET_FIELDS = {
    "password",
    "ssh_password",
    "telnet_password",
    "snmp_ro_community",
    "tunnel1_password",
    "tunnel2_password",
}
COMPARE_FIELDS = (
    "device_uuid",
    "name",
    "system_name",
    "mac_address",
    "primary_address",
    "backup_address",
    "device_vendor",
    "device_type",
    "serial_number",
    "model",
    "project_phase",
    "work_scope_status",
    "debugging_status",
    "ssh_enabled",
    "ssh_port",
    "ssh_username",
    "ssh_password",
    "telnet_enabled",
    "telnet_port",
    "snmp_enabled",
    "https_port",
    "tunnel_enabled",
    "tunnel1_enabled",
    "tunnel1_host",
    "tunnel1_port",
    "tunnel1_username",
    "tunnel1_password",
    "tunnel2_enabled",
    "tunnel2_host",
    "tunnel2_port",
    "tunnel2_username",
    "tunnel2_password",
    "created_at",
    "updated_at",
)
DOMAIN_TABLES = (
    "devices",
    "device_credential_states",
    "device_interfaces",
    "device_interfaces_history",
    "device_lldp_neighbors",
    "device_lldp_neighbors_history",
    "device_optical_modules",
    "device_optical_modules_history",
    "device_facts",
    "device_facts_history",
    "device_fact_recent",
    "ac_fit_ap_resources",
    "ac_fit_ap_details",
    "ac_fit_ap_radio_details",
    "ac_fit_ap_optical",
    "rail_infra_node",
    "rail_infra_device_link",
    "rail_ap_design_point",
    "rail_ap_design_association",
    "ground_unattended_events",
    "ground_unattended_raw_files",
    "ground_unattended_ping_summaries",
    "ground_unattended_ping_loss_intervals",
    "ground_unattended_heartbeat_states",
    "ground_unattended_heartbeat_projection",
    "mesh_session_index",
    "vehicle_mr_online_sessions",
    "vehicle_mr_online_links",
    "vehicle_mr_online_snapshots",
    "vehicle_mr_train_current_state",
    "traffic_runs",
)


class SiteDiffError(RuntimeError):
    """Raised when a diff cannot be proven read-only and site-scoped."""


def _text(value: object) -> str:
    return str(value or "").strip()


def _uri(path: Path) -> str:
    return path.resolve().as_uri() + "?mode=ro"


def _open_readonly(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise SiteDiffError(f"DATABASE_MISSING:{path}")
    connection = sqlite3.connect(_uri(path), uri=True, timeout=2)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    connection.execute("PRAGMA busy_timeout=2000")
    return connection


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }


def _facts(connection: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    if "device_facts" not in _tables(connection):
        return {}
    columns = {
        str(row[1])
        for row in connection.execute("PRAGMA table_info(device_facts)")
    }
    selected = [
        column
        for column in ("device_uuid", "serial_number", "mac_address", "model", "sysname")
        if column in columns
    ]
    if "device_uuid" not in selected:
        return {}
    order = " ORDER BY id DESC" if "id" in columns else ""
    result: dict[str, dict[str, Any]] = {}
    for row in connection.execute(
        f"SELECT {', '.join('"' + c + '"' for c in selected)} FROM device_facts{order}"
    ):
        item = dict(zip(selected, row))
        result.setdefault(_text(item.get("device_uuid")), item)
    return result


def _devices(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    if "devices" not in _tables(connection):
        raise SiteDiffError("DEVICES_TABLE_MISSING")
    columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(devices)")}
    order = "id" if "id" in columns else "rowid"
    rows = connection.execute(f"SELECT * FROM devices ORDER BY {order}").fetchall()
    return [dict(row) for row in rows]


def _norm_ip(value: object) -> str:
    try:
        return str(ipaddress.ip_address(_text(value))) if _text(value) else ""
    except ValueError:
        return _text(value).casefold()


def _value(row: dict[str, Any], fact: dict[str, Any], field: str) -> Any:
    value = row.get(field)
    if value is None or _text(value) == "":
        aliases = {
            "system_name": "sysname",
            "serial_number": "serial_number",
            "model": "model",
            "mac_address": "mac_address",
        }
        value = fact.get(aliases.get(field, field))
    return value


def _identity_keys(row: dict[str, Any], fact: dict[str, Any]) -> list[tuple[str, str]]:
    keys: list[tuple[str, str]] = []
    uuid = _text(row.get("device_uuid"))
    if uuid:
        keys.append(("UUID", uuid.casefold()))
    mac = normalize_mac_key(_value(row, fact, "mac_address"))
    if mac:
        keys.append(("MAC", mac))
    serial = _text(_value(row, fact, "serial_number"))
    if serial:
        keys.append(("SERIAL", serial.casefold()))
    address = _norm_ip(row.get("primary_address"))
    device_type = _text(row.get("device_type")).casefold()
    if address and device_type:
        keys.append(("ADDRESS_TYPE", f"{address}|{device_type}"))
    return keys


def _safe_device(row: dict[str, Any], fact: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field in (
        "id",
        "device_uuid",
        "name",
        "system_name",
        "mac_address",
        "primary_address",
        "backup_address",
        "device_vendor",
        "device_type",
        "project_phase",
        "work_scope_status",
        "debugging_status",
        "created_at",
        "updated_at",
    ):
        value = _value(row, fact, field)
        if value is not None and _text(value) != "":
            result[field] = value
    for field in ("serial_number", "model"):
        value = _value(row, fact, field)
        if value is not None and _text(value) != "":
            result[field] = value
    return result


def _present(value: Any) -> bool:
    return value is not None and _text(value) != ""


def _compare_value(field: str, value: Any) -> str:
    if field == "mac_address":
        return normalize_mac_key(value) or ""
    if field in {"primary_address", "backup_address"}:
        return _norm_ip(value)
    if value is None:
        return ""
    return str(value).strip()


def _field_state(field: str, current: Any, historical: Any) -> str:
    current_present = _present(current)
    historical_present = _present(historical)
    if not current_present and not historical_present:
        return "BOTH_EMPTY"
    if current_present and not historical_present:
        return "CURRENT_ONLY"
    if not current_present and historical_present:
        return "HISTORICAL_ONLY"
    return "EQUAL" if _compare_value(field, current) == _compare_value(field, historical) else "DIFFERENT"


def compare_devices(
    current_rows: Iterable[dict[str, Any]],
    historical_rows: Iterable[dict[str, Any]],
    current_facts: dict[str, dict[str, Any]],
    historical_facts: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    current = list(current_rows)
    historical = list(historical_rows)
    current_indexes: dict[tuple[str, str], list[int]] = defaultdict(list)
    for index, row in enumerate(current):
        for key in _identity_keys(row, current_facts.get(_text(row.get("device_uuid")), {})):
            current_indexes[key].append(index)
    duplicate_current = {
        f"{kind}:{value}": indexes
        for (kind, value), indexes in current_indexes.items()
        if len(indexes) > 1
    }
    matched: list[dict[str, Any]] = []
    used_current: set[int] = set()
    historical_only: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    field_counts: Counter[str] = Counter()
    for historical_index, historical_row in enumerate(historical):
        historical_fact = historical_facts.get(_text(historical_row.get("device_uuid")), {})
        uuid_key = next(
            (key for key in _identity_keys(historical_row, historical_fact) if key[0] == "UUID"),
            None,
        )
        candidates: set[int] = set()
        method = ""
        if uuid_key and len(current_indexes.get(uuid_key, [])) == 1:
            candidates.update(current_indexes[uuid_key])
            method = "UUID"
        else:
            for key in _identity_keys(historical_row, historical_fact):
                if key[0] == "UUID":
                    continue
                candidates.update(current_indexes.get(key, []))
            if len(candidates) == 1:
                method = "NON_UUID_STRONG_IDENTITY"
            elif len(candidates) > 1:
                conflicts.append({
                    "historical_row_id": historical_row.get("id"),
                    "reason": "AMBIGUOUS_STRONG_IDENTITY",
                    "candidate_current_row_ids": [current[index].get("id") for index in sorted(candidates)],
                    "historical": _safe_device(historical_row, historical_fact),
                })
                continue
        if len(candidates) != 1:
            historical_only.append({
                "historical_row_id": historical_row.get("id"),
                "decision": "INSERT_CANDIDATE_REQUIRES_REVIEW",
                "historical": _safe_device(historical_row, historical_fact),
            })
            continue
        current_index = next(iter(candidates))
        if current_index in used_current:
            conflicts.append({
                "historical_row_id": historical_row.get("id"),
                "reason": "MULTIPLE_HISTORICAL_ROWS_MAP_TO_CURRENT_DEVICE",
                "current_row_id": current[current_index].get("id"),
            })
            continue
        used_current.add(current_index)
        current_row = current[current_index]
        current_fact = current_facts.get(_text(current_row.get("device_uuid")), {})
        field_states = {
            field: _field_state(
                field,
                _value(current_row, current_fact, field),
                _value(historical_row, historical_fact, field),
            )
            for field in COMPARE_FIELDS
        }
        for state in field_states.values():
            if state not in {"EQUAL", "BOTH_EMPTY"}:
                field_counts[state] += 1
        changed_fields = [
            field for field, state in field_states.items()
            if state not in {"EQUAL", "BOTH_EMPTY"}
        ]
        matched.append({
            "current_row_id": current_row.get("id"),
            "historical_row_id": historical_row.get("id"),
            "match_method": method,
            "decision": "KEEP_CURRENT" if not changed_fields else "REVIEW_FIELD_DIFF",
            "changed_fields": changed_fields,
            "field_states": field_states,
            "current": _safe_device(current_row, current_fact),
            "historical": _safe_device(historical_row, historical_fact),
        })
    current_only = [
        {
            "current_row_id": row.get("id"),
            "decision": "KEEP_CURRENT",
            "current": _safe_device(row, current_facts.get(_text(row.get("device_uuid")), {})),
        }
        for index, row in enumerate(current)
        if index not in used_current
    ]
    return {
        "current_count": len(current),
        "historical_count": len(historical),
        "matched_count": len(matched),
        "current_only_count": len(current_only),
        "historical_only_count": len(historical_only),
        "conflict_count": len(conflicts),
        "duplicate_current_identity_count": len(duplicate_current),
        "field_difference_counts": dict(sorted(field_counts.items())),
        "duplicate_current_identities": duplicate_current,
        "matched": matched,
        "current_only": current_only,
        "historical_only": historical_only,
        "conflicts": conflicts,
    }


def _table_counts(connection: sqlite3.Connection, tables: Iterable[str]) -> dict[str, dict[str, Any]]:
    available = _tables(connection)
    result: dict[str, dict[str, Any]] = {}
    for table in tables:
        if table not in available:
            result[table] = {"present": False, "count": None}
            continue
        try:
            count = int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            result[table] = {"present": True, "count": count}
        except sqlite3.Error as exc:
            result[table] = {"present": True, "count": None, "error": exc.__class__.__name__}
    return result


def _fingerprint(path: Path) -> dict[str, Any]:
    before = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    after = path.stat()
    return {
        "path": str(path),
        "size_bytes": before.st_size,
        "mtime_ns": before.st_mtime_ns,
        "sha256": digest.hexdigest(),
        "changed_while_hashing": before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns,
        "size_after": after.st_size,
        "mtime_ns_after": after.st_mtime_ns,
    }


def _validate_scope(
    current_db: Path,
    historical_db: Path,
    output: Path,
    *,
    site_id: str,
    current_root: Path,
    historical_root: Path,
) -> None:
    expected_current_root = Path("D:/NetConsoleData-dev").resolve()
    if current_root.resolve() != expected_current_root:
        raise SiteDiffError(f"CURRENT_ROOT_OUT_OF_SCOPE:{current_root}")
    if historical_root.name.casefold() not in HISTORICAL_ROOT_NAMES:
        raise SiteDiffError(f"HISTORICAL_ROOT_OUT_OF_SCOPE:{historical_root}")
    if "netconsoledata-1211" in str(historical_root).casefold():
        raise SiteDiffError("D1211_OUT_OF_SCOPE")
    expected_current_db = current_root / "sites" / site_id / "db" / "devices.db"
    expected_historical_db = historical_root / "sites" / site_id / "db" / "devices.db"
    if current_db.resolve() != expected_current_db.resolve():
        raise SiteDiffError(f"CURRENT_DATABASE_OUT_OF_SCOPE:{current_db}")
    if historical_db.resolve() != expected_historical_db.resolve():
        raise SiteDiffError(f"HISTORICAL_DATABASE_OUT_OF_SCOPE:{historical_db}")
    output_root = Path("D:/study/NetConsole-Workspace/test-data/NetConsole").resolve()
    if output.resolve() != output_root and output_root not in output.resolve().parents:
        raise SiteDiffError(f"OUTPUT_OUTSIDE_WORKSPACE:{output}")
    if not current_db.is_file() or not historical_db.is_file():
        raise SiteDiffError("DATABASE_MISSING")


def diff_databases(
    current_db: Path,
    historical_db: Path,
    *,
    site_id: str,
    current_manifest: Path | None = None,
    historical_manifest: Path | None = None,
) -> dict[str, Any]:
    with closing(_open_readonly(current_db)) as current_connection, closing(
        _open_readonly(historical_db)
    ) as historical_connection:
        current_devices = _devices(current_connection)
        historical_devices = _devices(historical_connection)
        current_facts = _facts(current_connection)
        historical_facts = _facts(historical_connection)
        table_current = _table_counts(current_connection, DOMAIN_TABLES)
        table_historical = _table_counts(historical_connection, DOMAIN_TABLES)
    table_diff = {}
    for table in DOMAIN_TABLES:
        current_count = table_current[table].get("count")
        historical_count = table_historical[table].get("count")
        table_diff[table] = {
            "current": table_current[table],
            "historical": table_historical[table],
            "delta": (
                historical_count - current_count
                if current_count is not None and historical_count is not None
                else None
            ),
        }
    return {
        "format": "netconsole-d229-incremental-site-diff-v1",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "site_id": site_id,
        "current_database": _fingerprint(current_db),
        "historical_database": _fingerprint(historical_db),
        "current_manifest": str(current_manifest) if current_manifest else None,
        "historical_manifest": str(historical_manifest) if historical_manifest else None,
        "device_diff": compare_devices(
            current_devices,
            historical_devices,
            current_facts,
            historical_facts,
        ),
        "domain_table_diff": table_diff,
        "source_write_allowed": False,
        "secret_values_recorded": False,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current-db", type=Path, required=True)
    parser.add_argument("--historical-db", type=Path, required=True)
    parser.add_argument("--current-root", type=Path, required=True)
    parser.add_argument("--historical-root", type=Path, required=True)
    parser.add_argument("--site-id", required=True, choices=("hzdt-09", "hzl10"))
    parser.add_argument("--current-manifest", type=Path)
    parser.add_argument("--historical-manifest", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        _validate_scope(
            args.current_db,
            args.historical_db,
            args.output,
            site_id=args.site_id,
            current_root=args.current_root,
            historical_root=args.historical_root,
        )
        result = diff_databases(
            args.current_db,
            args.historical_db,
            site_id=args.site_id,
            current_manifest=args.current_manifest,
            historical_manifest=args.historical_manifest,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except (OSError, sqlite3.Error, SiteDiffError) as exc:
        print(f"BLOCKED: {exc}")
        return 2
    print(json.dumps({
        "status": "PASS",
        "site_id": args.site_id,
        "matched": result["device_diff"]["matched_count"],
        "current_only": result["device_diff"]["current_only_count"],
        "historical_only": result["device_diff"]["historical_only_count"],
        "conflicts": result["device_diff"]["conflict_count"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

