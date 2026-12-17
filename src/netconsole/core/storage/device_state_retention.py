"""Current device facts with bounded optical and LLDP state snapshots."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from netconsole.core.storage.lldp_incidents import (
    lldp_neighbor_key as _lldp_key,
    record_incident_recovery,
    record_missing_incident,
)
from netconsole.core.storage.optical_retention import optical_observation_is_older
from netconsole.utils.interface_normalize import normalize_interface_name

RETENTION_AUTHORITY = "bounded_v1"
OPTICAL_FAILURE_STATUSES = frozenset({
    "offline", "not_collected", "failed", "timeout", "stale", "collection_failed",
    "connection_failed", "authentication_failed", "unknown",
})

LLDP_COLUMNS = (
    "device_uuid", "local_interface", "scope", "chassis_type", "chassis_id",
    "neighbor_sysname", "neighbor_mac", "port_id_type", "neighbor_interface",
    "neighbor_ip", "holdtime", "ttl", "port_description", "system_description",
    "system_capabilities", "pvid", "operational_mau", "max_frame_size",
    "neighbor_device_uuid", "collected_at", "collect_run_uuid", "raw_log_path",
    "updated_at",
)
LLDP_STATE_COLUMNS = tuple(
    field for field in LLDP_COLUMNS
    if field not in {"collected_at", "collect_run_uuid", "raw_log_path", "updated_at"}
)
OPTICAL_COLUMNS = (
    "device_uuid", "interface_name", "rx_power", "tx_power", "temperature", "voltage",
    "bias_current", "module_model", "module_serial_number", "module_vendor", "wavelength",
    "transmission_distance", "connector_type", "device_vendor", "device_reported_status",
    "threshold_source", "transceiver_mode", "vendor_part_number", "vendor_revision",
    "vendor_serial_number", "rx_low_alarm", "rx_high_alarm", "tx_low_alarm", "tx_high_alarm",
    "rx_low_warning", "rx_high_warning", "tx_low_warning", "tx_high_warning", "status",
    "collected_at", "collect_run_uuid", "raw_log_path", "updated_at",
)
OPTICAL_STATE_COLUMNS = tuple(
    field for field in OPTICAL_COLUMNS
    if field not in {"collected_at", "collect_run_uuid", "raw_log_path", "updated_at"}
)


def _text(value: object) -> str:
    return str(value or "").strip()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _json_value(value: object) -> object:
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return value


def _state_json(row: dict[str, Any], fields: tuple[str, ...]) -> str:
    return json.dumps(
        {field: _json_value(row.get(field)) for field in fields},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _fingerprint(state_json: str) -> str:
    return hashlib.sha256(state_json.encode("utf-8")).hexdigest()


def _authority_enabled(conn, table: str) -> bool:
    try:
        row = conn.execute(
            f"SELECT value FROM {table} WHERE key='authority'"
        ).fetchone()
    except Exception:
        return False
    return _text(row[0] if row is not None else "") == RETENTION_AUTHORITY


def device_lldp_retention_authority_enabled(conn) -> bool:
    return _authority_enabled(conn, "device_lldp_retention_meta")


def device_optical_retention_authority_enabled(conn) -> bool:
    return _authority_enabled(conn, "device_optical_retention_meta")


def _set_authority(conn, table: str) -> None:
    conn.execute(
        f"INSERT INTO {table}(key,value) VALUES ('authority',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (RETENTION_AUTHORITY,),
    )


def _projection(row: dict[str, Any], *, site_id: str, fields: tuple[str, ...], state_fields: tuple[str, ...], now: str) -> dict[str, Any]:
    result = {field: _json_value(row.get(field)) for field in fields}
    result["site_id"] = _text(site_id)
    result["collected_at"] = _text(row.get("collected_at")) or now
    result["updated_at"] = _text(row.get("updated_at")) or now
    state = _state_json(result, state_fields)
    result["state_json"] = state
    result["state_fingerprint"] = _fingerprint(state)
    result["source_revision"] = _text(row.get("source_revision") or row.get("collect_run_uuid"))
    return result


def _history_key_sql(prefix: str = "") -> str:
    return (
        f"{prefix}site_id, {prefix}device_uuid, {prefix}local_interface, "
        f"{prefix}chassis_id, {prefix}neighbor_interface"
    )


def _insert_history(
    conn,
    table: str,
    fields: tuple[str, ...],
    projection: dict[str, Any],
    *,
    previous_state_json: str,
    now: str,
    change_kind: str = "change",
) -> None:
    all_fields = (*fields, "site_id", "state_json", "state_fingerprint", "previous_state_json", "changed_at", "source_revision", "change_kind", "created_at")
    values = [projection.get(field) for field in fields]
    values.extend([projection["site_id"], projection["state_json"], projection["state_fingerprint"], previous_state_json, projection["collected_at"], projection["source_revision"], change_kind, now])
    conn.execute(
        f"INSERT INTO {table} ({', '.join(all_fields)}) VALUES ({', '.join('?' for _ in all_fields)})",
        values,
    )


def _trim_lldp_history(conn, projection: dict[str, Any], *, limit: int = 10) -> None:
    conn.execute(
        "DELETE FROM device_lldp_neighbors_history WHERE id IN ("
        "SELECT id FROM device_lldp_neighbors_history "
        "WHERE site_id=? AND device_uuid=? AND local_interface=? "
        "ORDER BY changed_at DESC, id DESC LIMIT -1 OFFSET ?"
        ")",
        (
            projection.get("site_id"),
            projection.get("device_uuid"),
            projection.get("local_interface"),
            limit,
        ),
    )


def mark_device_lldp_neighbor_missing(
    conn,
    current: dict[str, Any],
    *,
    site_id: str,
    now: str,
) -> bool:
    """Retain the last neighbor snapshot and record one confirmed disappearance."""
    if int(current.get("neighbor_present") or 0) == 0:
        conn.execute(
            "UPDATE device_lldp_neighbors SET last_poll_at=? WHERE id=?",
            (now, current["id"]),
        )
        return False
    snapshot = {field: current.get(field) for field in LLDP_COLUMNS}
    snapshot["collected_at"] = now
    snapshot["updated_at"] = now
    projection = _projection(
        snapshot,
        site_id=site_id,
        fields=LLDP_COLUMNS,
        state_fields=LLDP_STATE_COLUMNS,
        now=now,
    )
    projection["state_json"] = _text(current.get("state_json")) or "{}"
    projection["state_fingerprint"] = _text(current.get("state_fingerprint"))
    _insert_history(
        conn,
        "device_lldp_neighbors_history",
        LLDP_COLUMNS,
        projection,
        previous_state_json=projection["state_json"],
        now=now,
        change_kind="missing",
    )
    _trim_lldp_history(conn, projection)
    conn.execute(
        "UPDATE device_lldp_neighbors SET neighbor_present=0, first_missing_at=?, last_poll_at=? WHERE id=?",
        (now, now, current["id"]),
    )
    record_missing_incident(conn, current, site_id, now)
    return True


def upsert_device_lldp_current_and_history(
    conn,
    row: dict[str, Any],
    *,
    site_id: str,
    now: str = "",
    replace_local: bool = False,
    preserve_current: bool = False,
    complete_snapshot: bool = False,
) -> dict[str, Any]:
    timestamp = now or _now()
    projection = _projection(row, site_id=site_id, fields=LLDP_COLUMNS, state_fields=LLDP_STATE_COLUMNS, now=timestamp)
    _set_authority(conn, "device_lldp_retention_meta")
    key = _lldp_key(projection)
    candidates = conn.execute(
        "SELECT * FROM device_lldp_neighbors WHERE device_uuid=?",
        (key[0],),
    ).fetchall()
    current = next((item for item in candidates if _lldp_key(dict(item)) == key), None)
    if current is None and replace_local:
        same_interface = [
            item
            for item in candidates
            if normalize_interface_name(dict(item).get("local_interface")).casefold() == key[1]
        ]
        if len(same_interface) == 1:
            current = same_interface[0]
    if current is None:
        recovered_at = ""
        if not preserve_current and record_incident_recovery(conn, projection, site_id, projection["collected_at"]):
            recovered_at = projection["collected_at"]
            _insert_history(
                conn, "device_lldp_neighbors_history", LLDP_COLUMNS, projection,
                previous_state_json="{}", now=timestamp, change_kind="recovered",
            )
            _trim_lldp_history(conn, projection)
        fields = (*LLDP_COLUMNS, "site_id", "state_json", "state_fingerprint", "first_seen_at", "last_seen_at", "changed_at", "source_revision")
        values = [projection.get(field) for field in fields]
        values[fields.index("first_seen_at")] = projection["collected_at"]
        values[fields.index("last_seen_at")] = projection["collected_at"]
        values[fields.index("changed_at")] = None
        fields = (*fields, "previous_state_json", "previous_collected_at")
        values.extend(["{}", ""])
        fields = (*fields, "neighbor_present", "last_poll_at", "recovered_at")
        values.extend([1, projection["collected_at"], recovered_at])
        conn.execute(f"INSERT INTO device_lldp_neighbors ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})", values)
        return projection
    current_data = dict(current)
    if projection["collected_at"] < _text(current_data.get("last_poll_at") or current_data.get("collected_at")):
        return {**current_data, "stale_observation": True}
    changed = _text(current_data.get("state_fingerprint")) != projection["state_fingerprint"]
    was_missing = int(current_data.get("neighbor_present") or 0) == 0
    same_neighbor = _lldp_key(current_data) == key
    if changed:
        _insert_history(conn, "device_lldp_neighbors_history", LLDP_COLUMNS, projection, previous_state_json=_text(current_data.get("state_json")) or "{}", now=timestamp)
        _trim_lldp_history(conn, projection)
    if not preserve_current and (was_missing or not same_neighbor) and (
        record_incident_recovery(conn, projection, site_id, projection["collected_at"])
        or (was_missing and same_neighbor)
    ):
        recovered_at = projection["collected_at"]
        _insert_history(
            conn,
            "device_lldp_neighbors_history",
            LLDP_COLUMNS,
            projection,
            previous_state_json=_text(current_data.get("state_json")) or "{}",
            now=timestamp,
            change_kind="recovered",
        )
        _trim_lldp_history(conn, projection)
    else:
        recovered_at = _text(current_data.get("recovered_at")) if same_neighbor else ""
    if preserve_current:
        return current_data
    neighbor_present = 1
    first_missing_at = ""
    fields = (*LLDP_COLUMNS, "site_id", "state_json", "state_fingerprint", "last_seen_at", "changed_at", "source_revision", "neighbor_present", "last_poll_at", "first_missing_at", "recovered_at", "previous_state_json", "previous_collected_at")
    values = [projection.get(field) for field in LLDP_COLUMNS]
    values.extend([projection["site_id"], projection["state_json"], projection["state_fingerprint"], projection["collected_at"], projection["collected_at"] if changed else current_data.get("changed_at"), projection["source_revision"], neighbor_present, projection["collected_at"], first_missing_at, recovered_at, current_data.get("state_json") if changed else current_data.get("previous_state_json", "{}"), current_data.get("collected_at") if changed else current_data.get("previous_collected_at", ""), current_data["id"]])
    assignments = ", ".join(f"{field}=?" for field in fields)
    conn.execute(f"UPDATE device_lldp_neighbors SET {assignments} WHERE id=?", values)
    return {**current_data, **projection, "last_seen_at": projection["collected_at"]}


def _optical_key(row: dict[str, Any]) -> tuple[str, str]:
    return (_text(row.get("device_uuid")), _text(row.get("interface_name")).casefold())


def upsert_device_optical_current_and_history(
    conn,
    row: dict[str, Any],
    *,
    site_id: str,
    now: str = "",
    preserve_current: bool = False,
    append_history: bool = False,
) -> dict[str, Any]:
    timestamp = now or _now()
    status = _text(row.get("status") or row.get("device_reported_status")).casefold()
    if status in OPTICAL_FAILURE_STATUSES:
        current = conn.execute(
            "SELECT * FROM device_optical_modules WHERE device_uuid=? AND lower(interface_name)=? ORDER BY id DESC LIMIT 1",
            _optical_key(row),
        ).fetchone()
        return dict(current) if current is not None else {"device_uuid": _text(row.get("device_uuid")), "interface_name": _text(row.get("interface_name")), "collection_status": status, "stale_observation": True}
    projection = _projection(row, site_id=site_id, fields=OPTICAL_COLUMNS, state_fields=OPTICAL_STATE_COLUMNS, now=timestamp)
    _set_authority(conn, "device_optical_retention_meta")
    key = _optical_key(projection)
    current = conn.execute(
        "SELECT * FROM device_optical_modules WHERE device_uuid=? AND lower(interface_name)=? ORDER BY id DESC LIMIT 1",
        key,
    ).fetchone()
    if current is None:
        fields = (*OPTICAL_COLUMNS, "site_id", "state_json", "state_fingerprint", "first_seen_at", "last_seen_at", "changed_at", "source_revision")
        values = [projection.get(field) for field in fields]
        values[fields.index("first_seen_at")] = projection["collected_at"]
        values[fields.index("last_seen_at")] = projection["collected_at"]
        values[fields.index("changed_at")] = None
        conn.execute(f"INSERT INTO device_optical_modules ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})", values)
        if append_history:
            _insert_history(
                conn,
                "device_optical_modules_history",
                OPTICAL_COLUMNS,
                projection,
                previous_state_json="{}",
                now=timestamp,
                change_kind="sample",
            )
        return projection
    current_data = dict(current)
    observation_at = projection["collected_at"]
    previous_observation_at = _text(current_data.get("last_seen_at") or current_data.get("collected_at"))
    if optical_observation_is_older(observation_at, previous_observation_at):
        return {**current_data, "stale_observation": True}
    if status == "no_module":
        # An absent module is a device state. Keep the last measured power and its provenance.
        for field in ("rx_power", "tx_power", "collected_at", "collect_run_uuid", "raw_log_path"):
            projection[field] = current_data.get(field)
        projection["state_json"] = _state_json(projection, OPTICAL_STATE_COLUMNS)
        projection["state_fingerprint"] = _fingerprint(projection["state_json"])
    changed = _text(current_data.get("state_fingerprint")) != projection["state_fingerprint"]
    if preserve_current:
        if append_history:
            _insert_history(
                conn,
                "device_optical_modules_history",
                OPTICAL_COLUMNS,
                projection,
                previous_state_json=_text(current_data.get("state_json")) or "{}",
                now=timestamp,
                change_kind="change" if changed else "sample",
            )
        return current_data
    if append_history:
        _insert_history(
            conn,
            "device_optical_modules_history",
            OPTICAL_COLUMNS,
            projection,
            previous_state_json=_text(current_data.get("state_json")) or "{}",
            now=timestamp,
            change_kind="change" if changed else "sample",
        )
    fields = (*OPTICAL_COLUMNS, "site_id", "state_json", "state_fingerprint", "last_seen_at", "changed_at", "source_revision", "previous_state_json", "previous_collected_at")
    values = [projection.get(field) for field in OPTICAL_COLUMNS]
    values.extend([projection["site_id"], projection["state_json"], projection["state_fingerprint"], observation_at, observation_at if changed else current_data.get("changed_at"), projection["source_revision"], current_data.get("state_json") if changed else current_data.get("previous_state_json", "{}"), current_data.get("collected_at") if changed else current_data.get("previous_collected_at", ""), current_data["id"]])
    assignments = ", ".join(f"{field}=?" for field in fields)
    conn.execute(f"UPDATE device_optical_modules SET {assignments} WHERE id=?", values)
    return {**current_data, **projection, "last_seen_at": observation_at}


__all__ = [
    "device_lldp_retention_authority_enabled",
    "device_optical_retention_authority_enabled",
    "mark_device_lldp_neighbor_missing",
    "upsert_device_lldp_current_and_history",
    "upsert_device_optical_current_and_history",
]
