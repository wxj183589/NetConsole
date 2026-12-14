"""Add only safely attributable historical device evidence to a candidate DB.

The current candidate remains authoritative: existing non-empty values and
current identities are never replaced. Source and target are both outside the
normal application path; only the target candidate is opened writable.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from netconsole.core.sqlite_utils import configure_sqlite_connection

try:
    from .incremental_site_diff import (
        HISTORICAL_ROOT_NAMES,
        _devices,
        _facts,
        _open_readonly,
        compare_devices,
    )
except ImportError:  # direct `python scripts/maintenance/...py` execution
    from incremental_site_diff import (
        HISTORICAL_ROOT_NAMES,
        _devices,
        _facts,
        _open_readonly,
        compare_devices,
    )


class RecoveryError(RuntimeError):
    pass


SECRET_FIELDS = {
    "password",
    "ssh_password",
    "telnet_password",
    "snmp_ro_community",
    "tunnel1_password",
    "tunnel2_password",
}
DEVICE_FILL_FIELDS = {
    "name",
    "system_name",
    "mac_address",
    "station",
    "station_id",
    "location",
    "group_id",
    "device_vendor",
    "device_type",
    "project_phase",
    "work_scope_status",
    "work_scope_reason",
    "work_scope_updated_at",
    "work_scope_updated_by",
    "primary_address",
    "normalized_primary_address",
    "backup_address",
    "protocol",
    "port",
    "username",
    "password",
    "ssh_enabled",
    "ssh_port",
    "ssh_username",
    "ssh_password",
    "telnet_enabled",
    "telnet_port",
    "telnet_username",
    "telnet_password",
    "snmp_enabled",
    "snmp_v1_enabled",
    "snmp_v2c_enabled",
    "snmp_port",
    "snmp_ro_community",
    "snmp_timeout_ms",
    "snmp_retries",
    "https_port",
    "tunnel_enabled",
    "tunnel1_enabled",
    "tunnel1_host",
    "tunnel1_port",
    "tunnel1_username",
    "tunnel1_password",
    "tunnel1_local_port_mode",
    "tunnel1_local_port",
    "tunnel2_enabled",
    "tunnel2_host",
    "tunnel2_port",
    "tunnel2_username",
    "tunnel2_password",
    "tunnel2_local_port_mode",
    "tunnel2_local_port",
    "remark",
}
SNAPSHOT_KEYS = {
    "device_interfaces": ("device_uuid", "interface_name"),
    "device_lldp_neighbors": (
        "device_uuid",
        "local_interface",
        "neighbor_mac",
        "neighbor_interface",
    ),
    "device_optical_modules": ("device_uuid", "interface_name"),
    "device_credential_states": ("device_uuid", "credential_field"),
    "ac_fit_ap_resources": ("ap_uuid",),
    "ac_fit_ap_details": ("ap_uuid",),
    "ac_fit_ap_radio_details": ("ap_uuid", "radio_id"),
    "ac_fit_ap_optical": ("ap_uuid", "interface_name"),
}
HISTORY_TABLES = {
    "device_interfaces_history",
    "device_lldp_neighbors_history",
    "device_optical_modules_history",
}
FACT_FIELDS = {
    "sysname",
    "model",
    "serial_number",
    "mac_address",
    "software_version",
    "bootrom_version",
    "vendor",
    "uptime",
    "collected_at",
    "collect_run_uuid",
    "raw_log_path",
    "updated_at",
}


def _present(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f'PRAGMA table_info("{table}")')}


def _rows(connection: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    if table not in {
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }:
        return []
    return [dict(row) for row in connection.execute(f'SELECT * FROM "{table}"')]


def _key(row: dict[str, Any], fields: tuple[str, ...], device_map: dict[str, str]) -> tuple[Any, ...]:
    values = []
    for field in fields:
        value = row.get(field)
        if field in {"device_uuid", "ac_device_uuid", "neighbor_device_uuid"}:
            value = device_map.get(str(value), value)
        values.append(str(value).strip() if value is not None else None)
    return tuple(values)


def _signature(row: dict[str, Any], columns: set[str], device_map: dict[str, str]) -> tuple[Any, ...]:
    values = []
    for field in sorted(columns - {"id"}):
        value = row.get(field)
        if field in {"device_uuid", "ac_device_uuid", "neighbor_device_uuid"}:
            value = device_map.get(str(value), value)
        if isinstance(value, bytes):
            value = value.hex()
        values.append((field, value))
    return tuple(values)


def _insert_common(
    connection: sqlite3.Connection,
    table: str,
    source_row: dict[str, Any],
    target_columns: set[str],
    device_map: dict[str, str],
    target_uuid: str | None = None,
) -> None:
    source_columns = set(source_row)
    columns = sorted((source_columns & target_columns) - {"id"})
    values = []
    for column in columns:
        value = source_row[column]
        if column == "device_uuid":
            value = target_uuid or device_map.get(str(value), value)
        elif column in {"ac_device_uuid", "neighbor_device_uuid"}:
            value = device_map.get(str(value), value)
        values.append(value)
    quoted = ", ".join(f'"{column}"' for column in columns)
    placeholders = ", ".join("?" for _ in columns)
    connection.execute(
        f'INSERT INTO "{table}" ({quoted}) VALUES ({placeholders})',
        values,
    )


def _scope_check(
    target_db: Path,
    historical_db: Path,
    historical_root: Path,
    output: Path,
    *,
    site_id: str,
) -> None:
    workspace_root = Path("D:/study/NetConsole-Workspace/test-data/NetConsole").resolve()
    if workspace_root not in target_db.resolve().parents:
        raise RecoveryError(f"TARGET_OUTSIDE_WORKSPACE:{target_db}")
    if workspace_root not in output.resolve().parents:
        raise RecoveryError(f"REPORT_OUTSIDE_WORKSPACE:{output}")
    if historical_root.name.casefold() not in HISTORICAL_ROOT_NAMES:
        raise RecoveryError(f"HISTORICAL_ROOT_OUT_OF_SCOPE:{historical_root}")
    if "netconsoledata-1211" in str(historical_root).casefold():
        raise RecoveryError("D1211_OUT_OF_SCOPE")
    if not target_db.is_file() or not historical_db.is_file():
        raise RecoveryError("DATABASE_MISSING")
    expected_historical = historical_root / "sites" / site_id / "db" / "devices.db"
    if historical_db.resolve() != expected_historical.resolve():
        raise RecoveryError(f"HISTORICAL_DATABASE_OUT_OF_SCOPE:{historical_db}")
    target_tail = tuple(part.casefold() for part in target_db.resolve().parts[-4:])
    if target_tail != ("sites", site_id.casefold(), "db", "devices.db"):
        raise RecoveryError(f"TARGET_DATABASE_OUT_OF_SCOPE:{target_db}")
    if target_db.resolve() == historical_db.resolve():
        raise RecoveryError("TARGET_EQUALS_SOURCE")


def merge_device_database(
    target_db: Path,
    historical_db: Path,
    *,
    site_id: str,
) -> dict[str, Any]:
    with closing(_open_readonly(historical_db)) as source, sqlite3.connect(target_db, timeout=10) as target:
        target.row_factory = sqlite3.Row
        configure_sqlite_connection(target, busy_timeout_ms=10_000, foreign_keys=True)
        target_devices = _devices(target)
        source_devices = _devices(source)
        target_facts = _facts(target)
        source_facts = _facts(source)
        comparison = compare_devices(target_devices, source_devices, target_facts, source_facts)
        target_by_id = {row.get("id"): row for row in target_devices}
        source_by_id = {row.get("id"): row for row in source_devices}
        device_map: dict[str, str] = {}
        matched_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for item in comparison["matched"]:
            current = target_by_id.get(item["current_row_id"])
            historical = source_by_id.get(item["historical_row_id"])
            if not current or not historical:
                continue
            old_uuid = str(historical.get("device_uuid") or "")
            new_uuid = str(current.get("device_uuid") or "")
            if old_uuid and new_uuid:
                device_map[old_uuid] = new_uuid
            matched_pairs.append((current, historical))

        filled_fields: Counter[str] = Counter()
        filled_secrets: Counter[str] = Counter()
        for current, historical in matched_pairs:
            target_columns = _columns(target, "devices")
            updates: list[tuple[str, Any]] = []
            for field in sorted(DEVICE_FILL_FIELDS & target_columns):
                if _present(current.get(field)) or not _present(historical.get(field)):
                    continue
                updates.append((field, historical[field]))
            for field, value in updates:
                target.execute(
                    f'UPDATE devices SET "{field}"=? WHERE id=?',
                    (value, current["id"]),
                )
                filled_fields[field] += 1
                if field in SECRET_FIELDS:
                    filled_secrets[field] += 1

        table_actions: Counter[str] = Counter()
        table_conflicts: Counter[str] = Counter()
        tables = [
            "device_interfaces",
            "device_lldp_neighbors",
            "device_optical_modules",
            "device_credential_states",
            "ac_fit_ap_resources",
            "ac_fit_ap_details",
            "ac_fit_ap_radio_details",
            "ac_fit_ap_optical",
        ]
        for table in tables:
            if not _columns(target, table) or not _columns(source, table):
                continue
            keys = SNAPSHOT_KEYS[table]
            target_keys = {
                _key(row, keys, {})
                for row in _rows(target, table)
            }
            for row in _rows(source, table):
                key = _key(row, keys, device_map)
                if any(value in (None, "") for value in key):
                    continue
                if key in target_keys:
                    table_conflicts[table] += 1
                    continue
                _insert_common(target, table, row, _columns(target, table), device_map)
                target_keys.add(key)
                table_actions[table] += 1

        for table in sorted(HISTORY_TABLES):
            target_columns = _columns(target, table)
            source_columns = _columns(source, table)
            if not target_columns or not source_columns:
                continue
            target_signatures = {
                _signature(row, target_columns & source_columns, {})
                for row in _rows(target, table)
            }
            for row in _rows(source, table):
                signature = _signature(row, target_columns & source_columns, device_map)
                if signature in target_signatures:
                    continue
                _insert_common(target, table, row, target_columns, device_map)
                target_signatures.add(signature)
                table_actions[table] += 1

        target_fact_rows = _rows(target, "device_facts")
        target_fact_by_uuid = {str(row.get("device_uuid")): row for row in target_fact_rows}
        source_fact_rows = _rows(source, "device_facts")
        source_fact_by_uuid = {}
        for row in sorted(source_fact_rows, key=lambda item: int(item.get("id") or 0), reverse=True):
            source_fact_by_uuid.setdefault(str(row.get("device_uuid")), row)
        fact_filled = 0
        fact_inserted = 0
        fact_columns = _columns(target, "device_facts")
        for old_uuid, source_fact in source_fact_by_uuid.items():
            new_uuid = device_map.get(old_uuid)
            if not new_uuid:
                continue
            current_fact = target_fact_by_uuid.get(new_uuid)
            if current_fact:
                for field in sorted(FACT_FIELDS & fact_columns):
                    if _present(current_fact.get(field)) or not _present(source_fact.get(field)):
                        continue
                    target.execute(
                        f'UPDATE device_facts SET "{field}"=? WHERE id=?',
                        (source_fact[field], current_fact["id"]),
                    )
                    fact_filled += 1
                continue
            _insert_common(target, "device_facts", source_fact, fact_columns, device_map, new_uuid)
            fact_inserted += 1
        target.commit()

    return {
        "format": "netconsole-d229-incremental-device-recovery-v1",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "site_id": site_id,
        "target_database": str(target_db),
        "historical_database": str(historical_db),
        "current_identity_preserved": True,
        "historical_only_devices_inserted": 0,
        "historical_only_devices_pending_review": comparison["historical_only_count"],
        "conflict_count": comparison["conflict_count"],
        "matched_devices": comparison["matched_count"],
        "target_devices_before": comparison["current_count"],
        "historical_devices": comparison["historical_count"],
        "device_fields_filled": dict(sorted(filled_fields.items())),
        "secret_fields_filled_counts": dict(sorted(filled_secrets.items())),
        "secret_values_recorded": False,
        "snapshot_rows_inserted": dict(sorted(table_actions.items())),
        "snapshot_rows_kept_current": dict(sorted(table_conflicts.items())),
        "facts_fields_filled": fact_filled,
        "facts_rows_inserted": fact_inserted,
        "history_rows_inserted": sum(
            count for table, count in table_actions.items() if table in HISTORY_TABLES
        ),
        "source_write_allowed": False,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-id", required=True, choices=("hzdt-09", "hzl10"))
    parser.add_argument("--target-db", type=Path, required=True)
    parser.add_argument("--historical-db", type=Path, required=True)
    parser.add_argument("--historical-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        _scope_check(
            args.target_db,
            args.historical_db,
            args.historical_root,
            args.output,
            site_id=args.site_id,
        )
        report = merge_device_database(args.target_db, args.historical_db, site_id=args.site_id)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, sqlite3.Error, RecoveryError) as exc:
        print(f"BLOCKED: {exc}")
        return 2
    print(json.dumps({
        "status": "PASS",
        "site_id": args.site_id,
        "matched_devices": report["matched_devices"],
        "device_fields_filled": report["device_fields_filled"],
        "snapshot_rows_inserted": report["snapshot_rows_inserted"],
        "facts_rows_inserted": report["facts_rows_inserted"],
        "history_rows_inserted": report["history_rows_inserted"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
