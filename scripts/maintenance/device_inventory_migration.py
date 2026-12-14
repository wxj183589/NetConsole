"""Map a legacy device database into the current device schema.

The source is read-only.  Device identity is resolved per site and related
rows are copied only after the device map is proven.  A name alone never
creates or merges an identity.
"""

from __future__ import annotations

import ipaddress
import sqlite3
import uuid
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable

from netconsole.models.device import DEVICE_TYPES, Device
from netconsole.core.ap_identity.normalizers import normalize_mac, normalize_mac_key


class DeviceMigrationError(RuntimeError):
    """Raised when a device row cannot be mapped without guessing."""


DEVICE_CREDENTIAL_FIELDS = (
    "ssh_enabled",
    "ssh_port",
    "ssh_username",
    "ssh_password",
)
DEVICE_BASIC_SIGNAL_FIELDS = (
    "system_name",
    "mac_address",
    "device_vendor",
    "device_type",
    "primary_address",
    "normalized_primary_address",
    "project_phase",
    "work_scope_status",
    "debugging_status",
)


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _text(value: object) -> str:
    return str(value or "").strip()


def _present(value: object) -> bool:
    return value is not None and str(value).strip() != ""


def _field_preservation(
    source_rows: Iterable[dict[str, Any]],
    mapped_rows: Iterable[dict[str, Any]],
    fields: Iterable[str],
) -> dict[str, dict[str, int | str]]:
    source = list(source_rows)
    mapped = list(mapped_rows)
    result: dict[str, dict[str, int | str]] = {}
    for field in fields:
        source_count = sum(_present(row.get(field)) for row in source)
        mapped_count = sum(_present(row.get(field)) for row in mapped)
        result[field] = {
            "source_nonempty": source_count,
            "mapped_nonempty": mapped_count,
            "status": "PASS" if source_count == mapped_count else "PARTIAL",
        }
    return result


def _valid_uuid4(value: object) -> bool:
    text = _text(value)
    try:
        return str(uuid.UUID(text, version=4)) == text.casefold()
    except (TypeError, ValueError, AttributeError):
        return False


def _normalized_ip(value: object) -> str | None:
    text = _text(value)
    if not text:
        return None
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return None


def _source_uri(path: Path, *, immutable: bool) -> str:
    query = "mode=ro" + ("&immutable=1" if immutable else "")
    return path.resolve().as_uri() + "?" + query


def _table_columns(connection: sqlite3.Connection, table: str) -> list[str]:
    return [
        str(row[1])
        for row in connection.execute(f"PRAGMA table_info({_quote(table)})")
    ]


def _target_column_info(connection: sqlite3.Connection, table: str) -> dict[str, dict[str, Any]]:
    return {
        str(row[1]): {
            "not_null": bool(row[3]),
            "default": row[4],
            "primary_key": bool(row[5]),
        }
        for row in connection.execute(f"PRAGMA table_info({_quote(table)})")
    }


def _facts_by_uuid(connection: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='device_facts'"
    ).fetchone():
        return {}
    columns = set(_table_columns(connection, "device_facts"))
    selected = [
        column
        for column in ("device_uuid", "serial_number", "mac_address", "model", "sysname")
        if column in columns
    ]
    if "device_uuid" not in selected:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for row in connection.execute(
        f"SELECT {', '.join(_quote(column) for column in selected)} "
        "FROM device_facts ORDER BY id DESC"
        if "id" in columns
        else f"SELECT {', '.join(_quote(column) for column in selected)} FROM device_facts"
    ):
        item = dict(zip(selected, row))
        result.setdefault(_text(item.get("device_uuid")), item)
    return result


def _identity_for_row(row: dict[str, Any], fact: dict[str, Any]) -> tuple[str, str] | None:
    source_uuid = _text(row.get("device_uuid"))
    if _valid_uuid4(source_uuid):
        return "STABLE_UUID", source_uuid.casefold()
    if source_uuid and source_uuid.casefold() not in {"0", "none", "null", "unknown", "-"}:
        # Legacy device_uuid values are source-stable identities even when they predate UUID4 generation.
        return "STABLE_SOURCE_ID", source_uuid.casefold()
    mac = normalize_mac_key(row.get("mac_address") or fact.get("mac_address"))
    if mac:
        return "MAC", mac
    serial = _text(fact.get("serial_number") or row.get("serial_number"))
    if serial:
        return "SERIAL", serial.casefold()
    address = _normalized_ip(
        row.get("primary_address") or row.get("ip_address") or row.get("management_ip")
    )
    device_type = _text(row.get("device_type") or row.get("type"))
    if address and device_type:
        return "ADDRESS_TYPE", f"{address}|{device_type.casefold()}"
    return None


def _target_device_row(
    row: dict[str, Any],
    fact: dict[str, Any],
    *,
    target_columns: dict[str, dict[str, Any]],
    target_uuid: str,
) -> tuple[dict[str, Any], list[str]]:
    source = dict(row)
    source.update({key: value for key, value in fact.items() if not _text(source.get(key))})
    aliases = {
        "primary_address": ("primary_address", "ip_address", "management_ip", "address"),
        "system_name": ("system_name", "sysname"),
        "device_vendor": ("device_vendor", "vendor"),
        "device_type": ("device_type", "type", "role"),
        "project_phase": ("project_phase", "construction_phase"),
        "work_scope_status": ("work_scope_status", "operation_status"),
    }
    values: dict[str, Any] = {}
    warnings: list[str] = []
    for target, candidates in aliases.items():
        for candidate in candidates:
            if _text(source.get(candidate)):
                values[target] = source.get(candidate)
                break
    for column in target_columns:
        if column in source and column not in values:
            values[column] = source[column]
    values["device_uuid"] = target_uuid
    values["name"] = _text(source.get("name")) or _text(source.get("system_name"))
    if not values["name"]:
        values["name"] = f"legacy-device-{_text(source.get('id')) or 'unknown'}"
        warnings.append("NAME_FALLBACK_FROM_SOURCE_ID")

    address = _normalized_ip(values.get("primary_address"))
    if not address:
        raise DeviceMigrationError("INVALID_OR_MISSING_PRIMARY_ADDRESS")
    values["primary_address"] = address
    values["normalized_primary_address"] = address
    if values.get("mac_address"):
        normalized_mac = normalize_mac(values["mac_address"])
        if normalized_mac is None:
            raise DeviceMigrationError("INVALID_MAC_ADDRESS")
        values["mac_address"] = normalized_mac
    values["device_vendor"] = _text(values.get("device_vendor")) or "Other"
    device_type = _text(values.get("device_type")) or "Other"
    if device_type not in DEVICE_TYPES:
        raise DeviceMigrationError(f"UNSUPPORTED_DEVICE_TYPE:{device_type}")
    values["device_type"] = device_type
    values["project_phase"] = _text(values.get("project_phase")) or "unspecified"
    if values["project_phase"] not in {"phase_1", "phase_2", "phase_3", "other", "unspecified"}:
        raise DeviceMigrationError(f"UNSUPPORTED_PROJECT_PHASE:{values['project_phase']}")
    work_scope = _text(values.get("work_scope_status")).casefold()
    if work_scope in {"in_service", "included", "参与当前工作", "参与当前调试"}:
        values["work_scope_status"] = "included"
    elif work_scope in {"excluded", "retired", "suspended", "commissioning", "not_integrated", "暂不参与"}:
        values["work_scope_status"] = "excluded"
    else:
        values["work_scope_status"] = "included"
        warnings.append("WORK_SCOPE_REQUIRED_DEFAULT_INCLUDED")
    debugging = _text(values.get("debugging_status"))
    if debugging not in {"included", "excluded", "unspecified"}:
        values["debugging_status"] = "unspecified"
        warnings.append("DEBUGGING_STATUS_REQUIRED_DEFAULT_UNSPECIFIED")
    values["created_at"] = _text(values.get("created_at")) or _text(values.get("updated_at"))
    values["updated_at"] = _text(values.get("updated_at")) or values["created_at"]
    if not values["created_at"] or not values["updated_at"]:
        timestamp = datetime.now(UTC).isoformat(timespec="seconds")
        values["created_at"] = values["created_at"] or timestamp
        values["updated_at"] = values["updated_at"] or timestamp
        warnings.append("TIMESTAMP_REQUIRED_DEFAULT_NOW")

    mapped = {
        key: value
        for key, value in values.items()
        if key in target_columns and key not in {"id"}
    }
    for column, info in target_columns.items():
        if column in mapped or column in {"id", "device_uuid", "name", "primary_address", "created_at", "updated_at"}:
            continue
        if info["not_null"] and info["default"] is None:
            mapped[column] = "" if column not in {"ssh_enabled", "telnet_enabled", "snmp_enabled"} else 0
    return mapped, warnings


def _load_source_devices(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='devices'"
    ).fetchone():
        raise DeviceMigrationError("SOURCE_DEVICES_TABLE_MISSING")
    connection.row_factory = sqlite3.Row
    columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(devices)")}
    order_column = "id" if "id" in columns else "rowid"
    return [dict(row) for row in connection.execute(f"SELECT * FROM devices ORDER BY {order_column}")]


def _prepare_device_mapping(
    source_devices: Iterable[dict[str, Any]],
    facts: dict[str, dict[str, Any]],
    *,
    site_id: str,
    target_columns: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, str], dict[str, Any]]:
    rows = list(source_devices)
    identity_groups: dict[str, list[int]] = defaultdict(list)
    identities: dict[int, tuple[str, str]] = {}
    for index, row in enumerate(rows):
        identity = _identity_for_row(row, facts.get(_text(row.get("device_uuid")), {}))
        if identity is None:
            continue
        identities[index] = identity
        identity_groups[f"{identity[0]}:{identity[1]}"].append(index)
    conflicts = [
        {
            "identity_key": key,
            "source_row_ids": [rows[index].get("id") for index in indexes],
            "reason": "DUPLICATE_STRONG_IDENTITY",
        }
        for key, indexes in sorted(identity_groups.items())
        if len(indexes) > 1
    ]
    conflict_indexes = {index for key, indexes in identity_groups.items() if len(indexes) > 1 for index in indexes}
    mapped: list[dict[str, Any]] = []
    identity_map: dict[str, str] = {}
    skipped: list[dict[str, Any]] = []
    mapping_rows: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        source_uuid = _text(row.get("device_uuid"))
        identity = identities.get(index)
        if identity is None:
            skipped.append({"source_row_id": row.get("id"), "reason": "NO_RELIABLE_IDENTITY"})
            continue
        if index in conflict_indexes:
            skipped.append({"source_row_id": row.get("id"), "reason": "DUPLICATE_STRONG_IDENTITY"})
            continue
        if identity[0] in {"STABLE_UUID", "STABLE_SOURCE_ID"}:
            target_uuid = identity[1]
            identity_status = "EXACT_SOURCE_UUID" if identity[0] == "STABLE_UUID" else "EXACT_SOURCE_DEVICE_ID"
        else:
            target_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"netconsole:device:{site_id}:{identity[0]}:{identity[1]}"))
            identity_status = f"DERIVED_FROM_{identity[0]}"
        try:
            mapped_row, warnings = _target_device_row(
                row, facts.get(source_uuid, {}), target_columns=target_columns, target_uuid=target_uuid
            )
        except DeviceMigrationError as exc:
            skipped.append({"source_row_id": row.get("id"), "reason": str(exc)})
            continue
        mapped.append(mapped_row)
        if source_uuid:
            identity_map[source_uuid] = target_uuid
        mapping_rows.append({
            "source_row_id": row.get("id"),
            "source_device_uuid": source_uuid,
            "target_device_uuid": target_uuid,
            "identity_status": identity_status,
            "identity_kind": identity[0],
            "warnings": warnings,
        })
    report = {
        "source_device_count": len(rows),
        "mapped_device_count": len(mapped),
        "skipped_device_count": len(skipped),
        "conflict_count": len(conflicts),
        "duplicate_count": len(conflicts),
        "identity_counts": {
            kind: sum(item["identity_kind"] == kind for item in mapping_rows)
            for kind in sorted({item["identity_kind"] for item in mapping_rows})
        },
        "conflicts": conflicts,
        "skipped": skipped,
        "mapping": mapping_rows,
    }
    return mapped, identity_map, report


def build_device_mapping(
    source_devices: Iterable[dict[str, Any]],
    facts: dict[str, dict[str, Any]],
    *,
    site_id: str,
) -> tuple[list[dict[str, Any]], dict[str, str], dict[str, Any]]:
    """Build a mapping with model-shaped fields for unit-level validation."""

    return _prepare_device_mapping(
        source_devices,
        facts,
        site_id=site_id,
        target_columns={
            name: {"not_null": False, "default": None}
            for name in Device.field_names()
        },
    )


def _migrate_engineering_projection(
    target_db: sqlite3.Connection,
    source_devices: Iterable[dict[str, Any]],
    mapped_rows: Iterable[dict[str, Any]],
    identity_map: dict[str, str],
) -> dict[str, int]:
    """Keep legacy station evidence in the current rail-owned projection."""

    if not target_db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rail_device_engineering'"
    ).fetchone():
        return {"source_rows_with_engineering": 0, "migrated_rows": 0}
    project_phase = {
        str(row.get("device_uuid")): _text(row.get("project_phase")) or "unspecified"
        for row in mapped_rows
    }
    migrated = 0
    source_rows = 0
    for source in source_devices:
        source_uuid = _text(source.get("device_uuid"))
        target_uuid = identity_map.get(source_uuid)
        station_id = _text(source.get("station_id"))
        station_name = _text(source.get("station") or source.get("station_name"))
        if not target_uuid or not station_id and not station_name:
            continue
        source_rows += 1
        target_db.execute(
            "INSERT INTO rail_device_engineering(device_uuid,station_id,station_name,project_phase,updated_at) "
            "VALUES (?,?,?,?,?) ON CONFLICT(device_uuid) DO UPDATE SET "
            "station_id=excluded.station_id,station_name=excluded.station_name,"
            "project_phase=excluded.project_phase,updated_at=excluded.updated_at",
            (
                target_uuid,
                station_id,
                station_name,
                _text(source.get("project_phase")) or project_phase.get(target_uuid) or "unspecified",
                _text(source.get("updated_at")) or _text(source.get("created_at")),
            ),
        )
        migrated += 1
    return {"source_rows_with_engineering": source_rows, "migrated_rows": migrated}


def migrate_device_database(
    source: Path,
    target: Path,
    *,
    site_id: str,
    target_site_id: str,
    site_id_mapping: dict[str, str] | None = None,
    immutable: bool = True,
) -> dict[str, Any]:
    """Migrate the device table and return the source UUID map.

    Related tables remain in the caller's current-schema copy loop so this
    function can be used by the existing site rebuild transaction.
    """
    if not source.is_file() or not target.is_file():
        raise DeviceMigrationError(f"DATABASE_MISSING:{source}->{target}")
    with closing(sqlite3.connect(_source_uri(source, immutable=immutable), uri=True, timeout=2)) as source_db:
        source_db.execute("PRAGMA query_only=ON")
        source_devices = _load_source_devices(source_db)
        facts = _facts_by_uuid(source_db)
        with closing(sqlite3.connect(target, timeout=2)) as target_db:
            target_db.row_factory = sqlite3.Row
            target_columns = _target_column_info(target_db, "devices")
            rows, identity_map, mapping_report = _prepare_device_mapping(
                source_devices,
                facts,
                site_id=site_id,
                target_columns=target_columns,
            )
            conflicts = mapping_report["conflicts"]
            skipped = mapping_report["skipped"]
            if conflicts:
                # Do not silently choose one of two source assets with the same strong identity.
                raise DeviceMigrationError(f"DEVICE_IDENTITY_CONFLICTS:{len(conflicts)}")
            if skipped:
                raise DeviceMigrationError(f"DEVICE_ROWS_UNMAPPED:{len(skipped)}")
            target_db.execute("BEGIN")
            try:
                for row in rows:
                    columns = [column for column in target_columns if column in row and column != "id"]
                    values = [row[column] for column in columns]
                    target_db.execute(
                        f"INSERT OR REPLACE INTO devices ({', '.join(_quote(column) for column in columns)}) "
                        f"VALUES ({', '.join('?' for _ in columns)})",
                        values,
                    )
                engineering_mapping = _migrate_engineering_projection(
                    target_db, source_devices, rows, identity_map
                )
                target_db.commit()
            except Exception:
                target_db.rollback()
                raise
            return {
                "source": str(source),
                "target": str(target),
                "target_site_id": target_site_id,
                "source_device_count": len(source_devices),
                "mapped_device_count": len(rows),
                "identity_map": identity_map,
                "identity_counts": mapping_report["identity_counts"],
                "conflicts": conflicts,
                "skipped": skipped,
                "mapping": mapping_report["mapping"],
                "engineering_mapping": engineering_mapping,
                "source_facts_count": len(facts),
                "source_fact_device_match_count": sum(
                    key in identity_map for key in facts
                ),
                "credential_field_preservation": _field_preservation(
                    source_devices, rows, DEVICE_CREDENTIAL_FIELDS
                ),
                "basic_signal_field_preservation": _field_preservation(
                    source_devices, rows, DEVICE_BASIC_SIGNAL_FIELDS
                ),
                "site_id_mapping": dict(site_id_mapping or {}),
            }


__all__ = [
    "DeviceMigrationError",
    "build_device_mapping",
    "migrate_device_database",
]
