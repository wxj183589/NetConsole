from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import uuid4

from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.optical_rx_threshold import evaluate_optical_rx
from netconsole.core.sources.ap_business_optical import evaluate_ap_business_rx
from netconsole.utils.interface_normalize import normalize_interface_name


OPTICAL_RETENTION_AUTHORITY = "bounded_v1"
OPTICAL_ISSUE_STATUSES = frozenset(
    {"abnormal", "alarm", "link_abnormal", "link_down", "no_light", "notice", "warning"}
)
OPTICAL_NO_DATA_STATUSES = frozenset(
    {
        "",
        "unknown",
        "not_collected",
        "not_applicable",
        "skipped",
        "offline",
        "no_module",
        "failed",
        "timeout",
        "stale",
        "collection_failed",
        "connection_failed",
        "authentication_failed",
        "empty_configured_port",
    }
)
_OPTICAL_KEYS = ("site_id", "ap_identity", "side")
_OPTICAL_COLUMNS = (
    "site_id", "ap_identity", "ap_uuid", "ap_name", "ap_mac", "ap_mac_normalized",
    "serial_number", "side", "switch_device_id", "switch_name", "switch_interface",
    "rx_dbm", "tx_dbm", "status", "source", "collected_at", "last_seen_at",
    "state_json", "state_fingerprint", "payload_json", "source_revision", "endpoint_id",
)


def _text(value: object) -> str:
    return str(value or "").strip()


def optical_observation_is_older(incoming: object, current: object) -> bool:
    """Compare collector ISO timestamps. Legacy naive values use local device-service time."""
    if not current:
        return False
    if not incoming:
        return True
    try:
        # timestamp() interprets the legacy naive local time in the host's zone.
        incoming_time = datetime.fromisoformat(str(incoming)).timestamp()
        current_time = datetime.fromisoformat(str(current)).timestamp()
        return incoming_time < current_time
    except (ValueError, OverflowError, OSError):
        # Preserve the ordering used by legacy non-ISO sources.
        return str(incoming) < str(current)


def _first(row: dict[str, Any], *fields: str) -> object:
    for field in fields:
        value = row.get(field)
        if value not in (None, ""):
            return value
    return ""


def _number_text(value: object) -> str:
    text = _text(value)
    if not text:
        return ""
    token = text.split()[0]
    try:
        number = Decimal(token)
    except InvalidOperation:
        return text
    normalized = format(number.normalize(), "f")
    return normalized.rstrip("0").rstrip(".") if "." in normalized else normalized


def _canonical_status(value: object) -> str:
    return _text(value).casefold()


def optical_ap_identity(row: dict[str, Any]) -> str:
    ap_uuid = _text(row.get("ap_uuid"))
    if ap_uuid:
        return ap_uuid
    ap_mac = normalize_mac_key(row.get("ap_mac"))
    if ap_mac:
        return f"mac:{ap_mac}"
    raise ValueError("optical resource identity is missing ap_uuid and normalized ap_mac")


def _status_for_side(row: dict[str, Any], side: str, rx: object, threshold_dbm: float | None) -> str:
    if side == "AP":
        reported = _first(row, "ap_optical_status", "optical_alarm_status", "status")
    else:
        reported = _first(row, "switch_optical_status", "neighbor_optical_status", "neighbor_status")
    status = _canonical_status(reported)
    if status in {"success", "ok"}:
        status = ""
    if threshold_dbm is not None:
        return evaluate_optical_rx(rx, reported_status=status, threshold_dbm=threshold_dbm).status
    if not status and rx not in (None, ""):
        return str(evaluate_ap_business_rx(rx))
    return status or "unknown"


def _state_json(rx_dbm: str, tx_dbm: str, status: str) -> str:
    return json.dumps(
        {"rx_dbm": rx_dbm, "status": status, "tx_dbm": tx_dbm},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _state_fingerprint(rx_dbm: str, tx_dbm: str, status: str) -> str:
    return hashlib.sha256(_state_json(rx_dbm, tx_dbm, status).encode("utf-8")).hexdigest()


def _json_default(value: object) -> object:
    return str(value)


def build_optical_projection(
    row: dict[str, Any],
    *,
    site_id: str,
    side: str,
    now: str,
    threshold_dbm: float | None = None,
) -> dict[str, Any] | None:
    normalized_side = _text(side).upper()
    if normalized_side not in {"AP", "SWITCH"}:
        raise ValueError(f"unsupported optical side: {side}")
    switch_device_id = _text(row.get("switch_device_id") or row.get("device_uuid"))
    switch_interface = normalize_interface_name(
        row.get("switch_interface") or row.get("neighbor_interface") or row.get("interface_name")
    )
    if normalized_side == "SWITCH":
        if not switch_device_id or not switch_interface:
            raise ValueError("switch optical endpoint requires device UUID and physical interface")
        identity = f"switch:{switch_device_id}:{switch_interface.casefold()}"
    else:
        identity = optical_ap_identity(row)
    if normalized_side == "AP":
        rx_value = _first(row, "rx_dbm", "ap_rx_power", "rx_power")
        tx_value = _first(row, "tx_dbm", "ap_tx_power", "tx_power")
    else:
        rx_value = _first(row, "switch_rx_power", "neighbor_rx_power")
        tx_value = _first(row, "switch_tx_power", "neighbor_tx_power")
    status = _status_for_side(row, normalized_side, rx_value, threshold_dbm)
    has_measurement = any(value not in (None, "") for value in (rx_value, tx_value))
    has_module_metadata = normalized_side == "AP" and any(
        row.get(field) not in (None, "")
        for field in ("module_model", "module_serial_number", "module_vendor", "temperature", "voltage", "bias_current")
    )
    if not has_measurement and not has_module_metadata and status not in OPTICAL_ISSUE_STATUSES:
        return None
    if normalized_side == "SWITCH":
        collected_at = _text(row.get("switch_collected_at") or row.get("switch_optical_updated_at"))
        if not collected_at:
            raise ValueError("switch optical endpoint requires its own collection timestamp")
    else:
        collected_at = _text(_first(row, "collected_at", "optical_collected_at", "updated_at")) or now
    endpoint_id = (
        f"switch:{switch_device_id}:{switch_interface.casefold()}"
        if normalized_side == "SWITCH"
        else _text(row.get("ap_uuid")) or f"mac:{normalize_mac_key(row.get('ap_mac')) or ''}"
    )
    rx_dbm = _number_text(rx_value)
    tx_dbm = _number_text(tx_value)
    state_json = _state_json(rx_dbm, tx_dbm, status)
    return {
        "site_id": _text(site_id),
        "ap_identity": identity,
        "ap_uuid": _text(row.get("ap_uuid")),
        "ap_name": _text(row.get("ap_name")),
        "ap_mac": _text(row.get("ap_mac")),
        "ap_mac_normalized": normalize_mac_key(row.get("ap_mac")) or "",
        "serial_number": _text(row.get("serial_number")),
        "side": normalized_side,
        "switch_device_id": switch_device_id,
        "switch_name": _text(row.get("switch_name") or row.get("neighbor_device_name") or row.get("device_name")),
        "switch_interface": switch_interface,
        "rx_dbm": rx_dbm,
        "tx_dbm": tx_dbm,
        "status": status,
        "source": _text(row.get("source") or row.get("lldp_source")) or "optical_refresh",
        "collected_at": collected_at,
        "last_seen_at": collected_at,
        "state_json": state_json,
        "state_fingerprint": _state_fingerprint(rx_dbm, tx_dbm, status),
        "payload_json": json.dumps(dict(row), ensure_ascii=False, sort_keys=True, default=_json_default, separators=(",", ":")),
        "source_revision": _text(row.get("source_revision") or row.get("collect_run_uuid")),
        "endpoint_id": endpoint_id,
    }


def _upsert_current(conn, projection: dict[str, Any], *, now: str) -> None:
    fields = (
        *_OPTICAL_COLUMNS,
        "first_seen_at",
        "created_at",
        "updated_at",
        "previous_state_json",
        "previous_collected_at",
        "last_changed_at",
    )
    mutable = [
        field
        for field in (
            *_OPTICAL_COLUMNS,
            "updated_at",
            "previous_state_json",
            "previous_collected_at",
            "last_changed_at",
        )
        if field not in _OPTICAL_KEYS
    ]
    values = [projection[field] for field in _OPTICAL_COLUMNS]
    conn.execute(
        f"INSERT INTO optical_current ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)}) "
        "ON CONFLICT(site_id, ap_identity, side) DO UPDATE SET "
        + ", ".join(f"{field}=excluded.{field}" for field in mutable),
        (
            *values,
            projection["collected_at"],
            now,
            now,
            projection.get("previous_state_json", "{}"),
            projection.get("previous_collected_at", ""),
            projection.get("last_changed_at", ""),
        ),
    )


def _insert_history(
    conn,
    projection: dict[str, Any],
    *,
    previous_state_json: str,
    now: str,
    change_kind: str = "change",
) -> None:
    fields = (*_OPTICAL_COLUMNS, "previous_state_json", "changed_at", "change_kind", "created_at")
    values = [projection.get(field) for field in _OPTICAL_COLUMNS]
    values.extend([previous_state_json, projection["collected_at"], change_kind, now])
    conn.execute(
        f"INSERT INTO optical_history ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
        values,
    )


def _legacy_optical_history_retired(conn) -> bool:
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name IN ('ac_fit_ap_optical_history', 'ap_optical_history')"
    ).fetchall()
    return not rows


def upsert_optical_current_and_history(
    conn,
    row: dict[str, Any],
    *,
    site_id: str,
    side: str,
    now: str,
    threshold_dbm: float | None = None,
) -> dict[str, Any] | None:
    side_fields = (
        ("ap_optical_status", "status", "collection_status", "connection_status")
        if str(side).upper() == "AP"
        else ("switch_optical_status", "neighbor_optical_status", "neighbor_status", "collection_status", "connection_status")
    )
    if any(_canonical_status(row.get(field)) in OPTICAL_NO_DATA_STATUSES - {""} for field in side_fields):
        return None
    projection = build_optical_projection(row, site_id=site_id, side=side, now=now, threshold_dbm=threshold_dbm)
    if projection is None:
        return None
    conn.execute(
        "INSERT INTO optical_retention_meta(key, value) VALUES ('authority', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value <> excluded.value",
        (OPTICAL_RETENTION_AUTHORITY,),
    )
    current = conn.execute(
        "SELECT * FROM optical_current WHERE site_id=? AND ap_identity=? AND side=?",
        tuple(projection[key] for key in _OPTICAL_KEYS),
    ).fetchone()
    if current is None:
        projection.update(
            previous_state_json="{}",
            previous_collected_at="",
            last_changed_at="",
        )
        _upsert_current(conn, projection, now=now)
        if _legacy_optical_history_retired(conn):
            _insert_history(
                conn,
                projection,
                previous_state_json="{}",
                now=now,
                change_kind="sample",
            )
        return projection
    current_data = dict(current)
    if optical_observation_is_older(projection["collected_at"], current_data.get("collected_at")):
        return {**current_data, "stale_observation": True}
    if str(current_data.get("state_fingerprint") or "") == projection["state_fingerprint"]:
        conn.execute(
            "UPDATE optical_current SET collected_at=?, last_seen_at=?, updated_at=? "
            "WHERE site_id=? AND ap_identity=? AND side=?",
            (
                projection["collected_at"], projection["collected_at"], now,
                *tuple(projection[key] for key in _OPTICAL_KEYS),
            ),
        )
        return {**current_data, "collected_at": projection["collected_at"], "last_seen_at": projection["collected_at"]}
    projection.update(
        previous_state_json=str(current_data.get("state_json") or "{}"),
        previous_collected_at=str(current_data.get("collected_at") or ""),
        last_changed_at=projection["collected_at"],
    )
    _upsert_current(conn, projection, now=now)
    return {**current_data, **projection, "last_seen_at": projection["collected_at"]}


def verified_endpoint_reading(row: dict[str, Any]) -> dict[str, Any]:
    """Expose only side-specific power from legacy combined AP diagnostic records."""
    if row.get("side") != "SWITCH" or row.get("source") != "ap_optical_diag":
        return row
    try:
        payload = json.loads(row.get("payload_json") or "{}")
    except (TypeError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    result = dict(row)
    result["collected_at"] = _text(payload.get("switch_collected_at") or payload.get("switch_optical_updated_at"))
    for measurement in ("rx", "tx"):
        explicit = _first(payload, f"switch_{measurement}_power", f"neighbor_{measurement}_power")
        if explicit == "" and result.get(f"{measurement}_dbm") not in (None, ""):
            result[f"{measurement}_dbm"] = ""
            if measurement == "rx":
                result["status"] = "unverified"
    return result


def _current_side_rows(
    conn,
    site_id: str,
    ap_identity: str,
    *,
    ap_uuid: str = "",
) -> dict[str, dict[str, Any]]:
    if ap_uuid:
        rows = conn.execute(
            "SELECT * FROM optical_current "
            "WHERE site_id=? AND (ap_identity=? OR ap_uuid=?) "
            "ORDER BY updated_at ASC, id ASC",
            (site_id, ap_identity, ap_uuid),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM optical_current WHERE site_id=? AND ap_identity=?",
            (site_id, ap_identity),
        ).fetchall()
    return {
        str(row["side"]): verified_endpoint_reading(dict(row))
        for row in rows
    }


def _has_real_data(row: dict[str, Any] | None) -> bool:
    if not row:
        return False
    return bool(
        row.get("rx_dbm") not in (None, "")
        or row.get("tx_dbm") not in (None, "")
        or _canonical_status(row.get("status")) not in OPTICAL_NO_DATA_STATUSES
    )


def _side_rx(rows: dict[str, dict[str, Any]], side: str) -> str:
    return _text(rows.get(side, {}).get("rx_dbm"))


def _source_observation_is_non_valid(source_row: dict[str, Any]) -> bool:
    for field in (
        "status",
        "ap_optical_status",
        "switch_optical_status",
        "neighbor_optical_status",
        "collection_status",
        "connection_status",
    ):
        value = _canonical_status(source_row.get(field))
        if value and value in OPTICAL_NO_DATA_STATUSES:
            return True
    for field in ("primary_reason_code", "reason_code", "failure_stage"):
        if _canonical_status(source_row.get(field)) == "empty_configured_port":
            return True
    return False


_EVENT_SEVERITY_ORDER = {
    "notice": 1,
    "warning": 2,
    "abnormal": 3,
    "link_abnormal": 4,
    "link_down": 4,
    "no_light": 5,
    "alarm": 6,
}
_EVENT_METADATA_FIELDS = (
    "ap_uuid",
    "ap_name",
    "ap_mac",
    "ap_mac_normalized",
    "serial_number",
    "ap_id",
    "station_id",
    "station_name",
    "section_name",
    "direction",
    "switch_device_id",
    "switch_name",
    "switch_interface",
)


def _event_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    return {field: metadata.get(field, "") for field in _EVENT_METADATA_FIELDS}


def _event_issue_status(*statuses: str) -> str:
    valid = [status for status in statuses if status in OPTICAL_ISSUE_STATUSES]
    if not valid:
        return ""
    return max(valid, key=lambda status: _EVENT_SEVERITY_ORDER.get(status, 0))


def _event_worse_rx(previous: object, current: object) -> str:
    previous_text = _number_text(previous)
    current_text = _number_text(current)
    if not previous_text:
        return current_text
    if not current_text:
        return previous_text
    try:
        return previous_text if Decimal(previous_text) <= Decimal(current_text) else current_text
    except InvalidOperation:
        return previous_text


def _event_join_revisions(previous: object, current: object) -> str:
    values: list[str] = []
    for value in (previous, current):
        for token in _text(value).split(";"):
            if token and token not in values:
                values.append(token)
    return ";".join(values)


def _event_side_name(ap_abnormal: bool, switch_abnormal: bool) -> str:
    if ap_abnormal and switch_abnormal:
        return "BOTH"
    if ap_abnormal:
        return "AP"
    if switch_abnormal:
        return "SWITCH"
    return "NONE"


def _event_merge_side(previous: object, current: object) -> str:
    sides = {
        value
        for value in (_text(previous).upper(), _text(current).upper())
        if value in {"AP", "SWITCH", "BOTH"}
    }
    if "BOTH" in sides or len(sides) > 1:
        return "BOTH"
    return next(iter(sides), "UNKNOWN")


def _event_fingerprint(
    rows: dict[str, dict[str, Any]],
    source_row: dict[str, Any],
) -> str:
    payload = {
        "source_revision": _text(
            source_row.get("source_revision") or source_row.get("collect_run_uuid")
        ),
        "sides": {
            side: {
                "state_fingerprint": _text(row.get("state_fingerprint")),
                "status": _canonical_status(row.get("status")),
                "rx_dbm": _text(row.get("rx_dbm")),
                "tx_dbm": _text(row.get("tx_dbm")),
                "collected_at": _text(row.get("collected_at")),
            }
            for side, row in sorted(rows.items())
        },
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


def _event_count(conn, site_id: str, ap_identity: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS count FROM ap_optical_treatment_events "
        "WHERE site_id=? AND ap_identity=?",
        (site_id, ap_identity),
    ).fetchone()
    return int(row["count"] or 0) if row else 0


def _event_summary_seed(conn, site_id: str, ap_identity: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM ap_optical_treatment_events "
        "WHERE site_id=? AND ap_identity=? ORDER BY first_detected_at, id LIMIT 1",
        (site_id, ap_identity),
    ).fetchone()
    return dict(row) if row else None


def _record_ap_optical_treatment_event(
    conn,
    *,
    site_id: str,
    ap_identity: str,
    source_row: dict[str, Any],
    rows: dict[str, dict[str, Any]],
    metadata: dict[str, Any],
    abnormal_side: str,
    latest_collected: str,
    now: str,
    threshold_dbm: float | None = None,
) -> dict[str, Any] | None:
    """Persist one valid optical lifecycle transition.

    This function is deliberately called from the bounded optical writer.  It
    never treats no-data/failure rows as lifecycle boundaries and keeps the
    one-open-event invariant in SQLite as a final concurrency guard.
    """

    ap_row = rows.get("AP") or {}
    switch_row = rows.get("SWITCH") or {}
    ap_status = _canonical_status(ap_row.get("status"))
    switch_status = _canonical_status(switch_row.get("status"))
    ap_abnormal = ap_status in OPTICAL_ISSUE_STATUSES
    switch_abnormal = switch_status in OPTICAL_ISSUE_STATUSES
    source_revision = _text(
        source_row.get("source_revision") or source_row.get("collect_run_uuid")
    )
    observation_fingerprint = _event_fingerprint(rows, source_row)
    issue_type = _event_issue_status(ap_status, switch_status)
    severity = issue_type
    first_ap_rx = _side_rx(rows, "AP") if ap_abnormal else ""
    first_switch_rx = _side_rx(rows, "SWITCH") if switch_abnormal else ""
    current_ap_rx = _side_rx(rows, "AP")
    current_switch_rx = _side_rx(rows, "SWITCH")

    open_row = conn.execute(
        "SELECT * FROM ap_optical_treatment_events "
        "WHERE site_id=? AND ap_identity=? AND event_status='OPEN' "
        "ORDER BY id DESC LIMIT 1",
        (site_id, ap_identity),
    ).fetchone()
    if abnormal_side != "NONE":
        if open_row is not None:
            current = dict(open_row)
            if current.get("last_observation_fingerprint") == observation_fingerprint:
                return current
            values = {
                **current,
                **_event_metadata(metadata),
                "event_status": "OPEN",
                "last_abnormal_at": max(
                    _text(current.get("last_abnormal_at")), latest_collected
                ),
                "last_abnormal_side": abnormal_side,
                "worst_abnormal_side": _event_merge_side(
                    current.get("worst_abnormal_side"), abnormal_side
                ),
                "issue_type": issue_type or _text(current.get("issue_type")),
                "worst_severity": max(
                    _text(current.get("worst_severity")), severity,
                    key=lambda value: _EVENT_SEVERITY_ORDER.get(value, 0),
                ),
                "first_ap_rx_dbm": _text(current.get("first_ap_rx_dbm")) or first_ap_rx,
                "worst_ap_rx_dbm": _event_worse_rx(
                    current.get("worst_ap_rx_dbm"), first_ap_rx
                ),
                "first_switch_rx_dbm": _text(current.get("first_switch_rx_dbm"))
                or first_switch_rx,
                "worst_switch_rx_dbm": _event_worse_rx(
                    current.get("worst_switch_rx_dbm"),
                    first_switch_rx,
                ),
                "first_rx_dbm": _text(current.get("first_rx_dbm"))
                or first_ap_rx
                or first_switch_rx,
                "worst_rx_dbm": _event_worse_rx(
                    current.get("worst_rx_dbm"), first_ap_rx or first_switch_rx
                ),
                "source_revision_last": _event_join_revisions(
                    current.get("source_revision_last"), source_revision
                ),
                "last_observation_fingerprint": observation_fingerprint,
                "updated_at": now,
            }
            fields = tuple(
                field
                for field in values
                if field not in {"id", "event_uuid", "site_id", "ap_identity", "created_at"}
            )
            conn.execute(
                "UPDATE ap_optical_treatment_events SET "
                + ", ".join(f"{field}=?" for field in fields)
                + " WHERE id=?",
                [values[field] for field in fields] + [current["id"]],
            )
            return values

        values = {
            **_event_metadata(metadata),
            "event_uuid": uuid4().hex,
            "site_id": site_id,
            "ap_identity": ap_identity,
            "first_abnormal_side": abnormal_side,
            "worst_abnormal_side": abnormal_side,
            "last_abnormal_side": abnormal_side,
            "issue_type": issue_type,
            "initial_severity": severity,
            "worst_severity": severity,
            "first_detected_at": latest_collected,
            "last_abnormal_at": latest_collected,
            "resolved_at": "",
            "first_ap_rx_dbm": first_ap_rx,
            "worst_ap_rx_dbm": first_ap_rx,
            "recovered_ap_rx_dbm": "",
            "first_switch_rx_dbm": first_switch_rx,
            "worst_switch_rx_dbm": first_switch_rx,
            "recovered_switch_rx_dbm": "",
            "first_rx_dbm": first_ap_rx or first_switch_rx,
            "worst_rx_dbm": first_ap_rx or first_switch_rx,
            "recovered_rx_dbm": "",
            "event_status": "OPEN",
            "treatment_status": "PENDING",
            "remark": "",
            "source_revision_first": source_revision,
            "source_revision_last": source_revision,
            "backfill_key": "",
            "backfill_source": "",
            "evidence_quality": "RUNTIME",
            "evidence_json": json.dumps(
                {"backfill_keys": [], "source": "RUNTIME"},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
            "last_observation_fingerprint": observation_fingerprint,
            "created_at": now,
            "updated_at": now,
        }
        fields = tuple(values)
        conn.execute(
            "INSERT INTO ap_optical_treatment_events ("
            + ", ".join(fields)
            + ") VALUES ("
            + ", ".join("?" for _ in fields)
            + ")",
            [values[field] for field in fields],
        )
        return values

    if open_row is None:
        return None
    current = dict(open_row)
    if current.get("last_observation_fingerprint") == observation_fingerprint:
        return current
    values = {
        **current,
        **_event_metadata(metadata),
        "event_status": "RESOLVED",
        "resolved_at": latest_collected,
        "recovered_ap_rx_dbm": current_ap_rx,
        "recovered_switch_rx_dbm": current_switch_rx,
        "recovered_rx_dbm": current_ap_rx or current_switch_rx,
        "last_abnormal_side": _text(current.get("last_abnormal_side")) or abnormal_side,
        "source_revision_last": _event_join_revisions(
            current.get("source_revision_last"), source_revision
        ),
        "last_observation_fingerprint": observation_fingerprint,
        "updated_at": now,
    }
    fields = tuple(
        field
        for field in values
        if field not in {"id", "event_uuid", "site_id", "ap_identity", "created_at"}
    )
    conn.execute(
        "UPDATE ap_optical_treatment_events SET "
        + ", ".join(f"{field}=?" for field in fields)
        + " WHERE id=?",
        [values[field] for field in fields] + [current["id"]],
    )
    return values


def update_trackside_ap_optical_lifecycle(
    conn,
    *,
    site_id: str,
    ap_uuid: str,
    source_row: dict[str, Any],
    now: str,
    threshold_dbm: float | None = None,
) -> dict[str, Any] | None:
    """Maintain one independent attenuation lifecycle per AP optical endpoint."""

    return _update_trackside_ap_optical_lifecycle(
        conn, site_id=site_id, ap_uuid=ap_uuid, source_row=source_row,
        now=now, threshold_dbm=threshold_dbm,
    )


def _update_trackside_ap_optical_lifecycle(
    conn,
    *,
    site_id: str,
    ap_uuid: str,
    source_row: dict[str, Any],
    now: str,
    threshold_dbm: float | None,
    observed: tuple[tuple[str, str, str], dict[str, dict[str, Any]]] | None = None,
) -> dict[str, Any] | None:
    site_id = _text(site_id)
    ap_uuid = _text(ap_uuid)
    if not site_id or not ap_uuid:
        return None
    if not _is_trackside_ap_scope(conn, site_id=site_id, ap_uuid=ap_uuid):
        return None
    try:
        conn.execute("SELECT 1 FROM trackside_ap_optical_lifecycle LIMIT 1")
    except sqlite3.Error:
        return None

    ap_identity = _text(source_row.get("ap_identity")) or ap_uuid
    lookup = (site_id, ap_identity, ap_uuid)
    # In the same transaction both reads see the same SQLite snapshot. A
    # differing legacy identity or an autocommit caller must still re-read.
    if observed is not None and observed[0] == lookup and conn.in_transaction:
        rows = observed[1]
    else:
        rows = _current_side_rows(conn, site_id, ap_identity, ap_uuid=ap_uuid)
    ap_row = rows.get("AP") or {}
    switch_row = rows.get("SWITCH") or {}
    ap_status = _canonical_status(ap_row.get("status"))
    switch_status = _canonical_status(switch_row.get("status"))
    if not (ap_status in OPTICAL_ISSUE_STATUSES or switch_status in OPTICAL_ISSUE_STATUSES):
        if _source_observation_is_non_valid(source_row):
            return None
        if not any(_has_real_data(row) for row in rows.values()):
            return None

    optical_interface = normalize_interface_name(
        _first(
            switch_row,
            "switch_interface",
            "neighbor_interface",
            "interface_name",
        )
        or _first(source_row, "switch_interface", "neighbor_interface", "optical_interface", "interface_name")
    )
    device_uid = _text(
        _first(switch_row, "switch_device_id", "device_uuid")
        or _first(source_row, "switch_device_id", "device_uuid")
    )
    if not optical_interface or not device_uid:
        return None

    collected = [
        _text(row.get("collected_at"))
        for row in rows.values()
        if _text(row.get("collected_at"))
    ]
    source_collected = _text(source_row.get("collected_at"))
    if source_collected:
        collected.append(source_collected)
    latest_collected = max(collected or [now])
    abnormal = ap_status in OPTICAL_ISSUE_STATUSES or switch_status in OPTICAL_ISSUE_STATUSES
    severity = _event_issue_status(ap_status, switch_status)
    current_rx = _side_rx(rows, "SWITCH") or _side_rx(rows, "AP")
    threshold_text = _number_text(threshold_dbm) or _number_text(
        _first(source_row, "attenuation_threshold_dbm", "optical_threshold_dbm", "threshold_dbm")
    )
    threshold_basis = _text(
        _first(source_row, "threshold_basis", "optical_threshold_basis", "attenuation_basis")
    ) or ("configured_rx_threshold_dbm" if threshold_text else "")
    source_revision = _text(source_row.get("source_revision") or source_row.get("collect_run_uuid"))
    device_name = _text(_first(switch_row, "switch_name", "neighbor_device_name") or _first(source_row, "switch_name", "neighbor_device_name"))
    interface_identity = f"{device_uid}:{optical_interface}"
    existing = conn.execute(
        "SELECT * FROM trackside_ap_optical_lifecycle "
        "WHERE site_id=? AND ap_uuid=? AND optical_interface=?",
        (site_id, ap_uuid, optical_interface),
    ).fetchone()
    previous = dict(existing) if existing is not None else {}

    values = {
        "site_id": site_id,
        "ap_uuid": ap_uuid,
        "optical_interface": optical_interface,
        "status": "ACTIVE" if abnormal else "RECOVERED",
        "first_attenuation_at": _text(previous.get("first_attenuation_at")) or latest_collected,
        "last_attenuation_at": _text(previous.get("last_attenuation_at")),
        "last_recovered_at": _text(previous.get("last_recovered_at")),
        "severity": severity or _text(previous.get("severity")),
        "threshold_dbm": threshold_text or _text(previous.get("threshold_dbm")),
        "threshold_basis": threshold_basis or _text(previous.get("threshold_basis")),
        "current_rx_dbm": current_rx or _text(previous.get("current_rx_dbm")),
        "device_uid": device_uid,
        "device_name": device_name or _text(previous.get("device_name")),
        "interface_identity": interface_identity,
        "source_revision": source_revision or _text(previous.get("source_revision")),
        "updated_at": now,
    }
    if abnormal:
        values["last_attenuation_at"] = latest_collected
        values["last_recovered_at"] = ""
    elif existing is None:
        return None
    elif _text(previous.get("status")) == "RECOVERED":
        values["first_attenuation_at"] = _text(previous.get("first_attenuation_at"))
        values["last_attenuation_at"] = _text(previous.get("last_attenuation_at"))
        values["last_recovered_at"] = _text(previous.get("last_recovered_at"))
    else:
        values["last_recovered_at"] = latest_collected

    if existing is None:
        values["created_at"] = now
        fields = tuple(values)
        conn.execute(
            "INSERT INTO trackside_ap_optical_lifecycle ("
            + ", ".join(fields)
            + ") VALUES ("
            + ", ".join("?" for _ in fields)
            + ")",
            [values[field] for field in fields],
        )
    else:
        fields = tuple(field for field in values if field not in {"site_id", "ap_uuid", "optical_interface"})
        conn.execute(
            "UPDATE trackside_ap_optical_lifecycle SET "
            + ", ".join(f"{field}=?" for field in fields)
            + " WHERE site_id=? AND ap_uuid=? AND optical_interface=?",
            [*[values[field] for field in fields], site_id, ap_uuid, optical_interface],
        )
    return values


def _is_trackside_ap_scope(conn, *, site_id: str, ap_uuid: str) -> bool:
    """Require an exact AP-identity to trackside engineering-record link."""

    try:
        return conn.execute(
            """
            SELECT 1
            FROM ap_identity_entities e
            JOIN ap_extension_points p
              ON p.id = CAST(REPLACE(e.base_record_id, 'ap:', '') AS INTEGER)
            WHERE e.ac_ap_uuid = ?
              AND e.site_id IN (?, 'current')
              AND COALESCE(p.site_id, '') IN ('', ?)
            LIMIT 1
            """,
            (ap_uuid, site_id, site_id),
        ).fetchone() is not None
    except sqlite3.Error:
        return False


def update_ap_optical_treatment(
    conn,
    *,
    site_id: str,
    ap_identity: str,
    source_row: dict[str, Any],
    now: str,
    threshold_dbm: float | None = None,
) -> dict[str, Any] | None:
    source_ap_uuid = _text(source_row.get("ap_uuid"))
    observed_key = (site_id, ap_identity, source_ap_uuid)
    in_transaction = conn.in_transaction
    rows = _current_side_rows(conn, site_id, ap_identity, ap_uuid=source_ap_uuid)
    ap_row = rows.get("AP")
    switch_row = rows.get("SWITCH")
    ap_status = _canonical_status(ap_row.get("status") if ap_row else "")
    switch_status = _canonical_status(switch_row.get("status") if switch_row else "")
    ap_abnormal = ap_status in OPTICAL_ISSUE_STATUSES
    switch_abnormal = switch_status in OPTICAL_ISSUE_STATUSES
    if not (ap_abnormal or switch_abnormal) and _source_observation_is_non_valid(source_row):
        return None
    if not (ap_abnormal or switch_abnormal) and any(
        _canonical_status(row.get("status")) in OPTICAL_NO_DATA_STATUSES
        for row in rows.values()
    ):
        return None
    if not (ap_abnormal or switch_abnormal) and not any(_has_real_data(row) for row in rows.values()):
        return None
    _update_trackside_ap_optical_lifecycle(
        conn,
        site_id=site_id,
        ap_uuid=source_ap_uuid or _text((ap_row or {}).get("ap_uuid")),
        source_row=source_row,
        now=now,
        threshold_dbm=threshold_dbm,
        observed=(observed_key, rows) if in_transaction else None,
    )
    abnormal_side = "BOTH" if ap_abnormal and switch_abnormal else "AP" if ap_abnormal else "SWITCH" if switch_abnormal else "NONE"
    current_status = "ABNORMAL" if abnormal_side != "NONE" else "NORMAL"
    identity_params = (site_id, ap_identity)
    current = conn.execute(
        "SELECT * FROM ap_optical_treatment WHERE site_id=? AND ap_identity=?", identity_params
    ).fetchone()
    previous = dict(current) if current is not None else None
    latest_collected = max(
        [_text(row.get("collected_at")) for row in rows.values() if _text(row.get("collected_at"))]
        or [_text(source_row.get("collected_at")) or now]
    )
    station_name = _text(
        source_row.get("station_name")
        or source_row.get("station")
        or source_row.get("site")
        or (ap_row or {}).get("station_name")
    )
    if station_name.casefold() == _text(site_id).casefold():
        station_name = ""
    station_name = station_name or _text((previous or {}).get("station_name"))
    previous_data = previous or {}
    metadata = {
        "site_id": site_id,
        "ap_identity": ap_identity,
        "ap_uuid": _text(source_row.get("ap_uuid")) or _text((ap_row or {}).get("ap_uuid")) or _text(previous_data.get("ap_uuid")),
        "ap_name": _text(source_row.get("ap_name")) or _text((ap_row or {}).get("ap_name")) or _text(previous_data.get("ap_name")),
        "ap_mac": _text(source_row.get("ap_mac")) or _text((ap_row or {}).get("ap_mac")) or _text(previous_data.get("ap_mac")),
        "ap_mac_normalized": normalize_mac_key(
            source_row.get("ap_mac")
            or (ap_row or {}).get("ap_mac")
            or previous_data.get("ap_mac")
        ) or _text(previous_data.get("ap_mac_normalized")),
        "serial_number": _text(source_row.get("serial_number")) or _text((ap_row or {}).get("serial_number")) or _text(previous_data.get("serial_number")),
        "ap_id": _text(source_row.get("ap_id") or source_row.get("apid")) or _text((ap_row or {}).get("ap_id")) or _text(previous_data.get("ap_id")),
        "section_name": _text(source_row.get("section_name") or source_row.get("belong_section")) or _text((ap_row or {}).get("section_name")) or _text(previous_data.get("section_name")),
        "direction": _text(source_row.get("direction")) or _text((ap_row or {}).get("direction")) or _text(previous_data.get("direction")),
        "station_id": _text(source_row.get("station_id")) or _text(previous_data.get("station_id")),
        "station_name": station_name,
        "switch_device_id": _text((switch_row or {}).get("switch_device_id")),
        "switch_name": _text((switch_row or {}).get("switch_name")),
        "switch_interface": _text((switch_row or {}).get("switch_interface")),
        "current_ap_rx_dbm": _side_rx(rows, "AP"),
        "current_switch_rx_dbm": _side_rx(rows, "SWITCH"),
        "current_ap_tx_dbm": _text((ap_row or {}).get("tx_dbm")),
        "current_switch_tx_dbm": _text((switch_row or {}).get("tx_dbm")),
        "current_ap_status": ap_status,
        "current_switch_status": switch_status,
        "current_abnormal_side": abnormal_side,
        "last_collected_at": latest_collected,
        "updated_at": now,
    }
    _record_ap_optical_treatment_event(
        conn,
        site_id=site_id,
        ap_identity=ap_identity,
        source_row=source_row,
        rows=rows,
        metadata=metadata,
        abnormal_side=abnormal_side,
        latest_collected=latest_collected,
        now=now,
    )
    recurrence_count = max(_event_count(conn, site_id, ap_identity) - 1, 0)
    event_seed = _event_summary_seed(conn, site_id, ap_identity)
    if abnormal_side != "NONE":
        if previous is None:
            seeded_first_detected = _text((event_seed or {}).get("first_detected_at"))
            seeded_first_resolved = _text((event_seed or {}).get("resolved_at"))
            values = {
                **metadata,
                "first_detected_at": seeded_first_detected or latest_collected,
                "last_abnormal_at": latest_collected,
                "first_ap_rx_dbm": _text((event_seed or {}).get("first_ap_rx_dbm"))
                or metadata["current_ap_rx_dbm"],
                "first_switch_rx_dbm": _text((event_seed or {}).get("first_switch_rx_dbm"))
                or metadata["current_switch_rx_dbm"],
                "recovered_ap_rx_dbm": "",
                "recovered_switch_rx_dbm": "",
                "first_abnormal_side": _text((event_seed or {}).get("first_abnormal_side"))
                or abnormal_side,
                "current_status": current_status,
                "treatment_status": "RECURRENT" if recurrence_count else "PENDING",
                "first_resolved_at": seeded_first_resolved,
                "last_resolved_at": seeded_first_resolved,
                "recurrence_count": recurrence_count,
                "remark": "",
                "source_revision": _text(source_row.get("source_revision") or source_row.get("collect_run_uuid")),
                "created_at": now,
            }
            columns = tuple(values)
            conn.execute(
                f"INSERT INTO ap_optical_treatment ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                [values[column] for column in columns],
            )
            return values
        values = {
            **previous,
            **metadata,
            "last_abnormal_at": latest_collected,
            "current_status": current_status,
            "treatment_status": "RECURRENT" if recurrence_count else str(previous.get("treatment_status") or "PENDING"),
            "recurrence_count": recurrence_count,
            "source_revision": _text(source_row.get("source_revision") or source_row.get("collect_run_uuid")),
        }
    else:
        if previous is None:
            return None
        was_abnormal = str(previous.get("current_status") or "") == "ABNORMAL"
        values = {
            **previous,
            **metadata,
            "current_status": "RECOVERED" if was_abnormal else "NORMAL",
            "treatment_status": "RESOLVED",
            "recovered_ap_rx_dbm": metadata["current_ap_rx_dbm"],
            "recovered_switch_rx_dbm": metadata["current_switch_rx_dbm"],
            "first_resolved_at": str(previous.get("first_resolved_at") or latest_collected),
            "last_resolved_at": latest_collected,
            "source_revision": _text(source_row.get("source_revision") or source_row.get("collect_run_uuid")),
        }
    update_fields = tuple(field for field in values if field not in {"id", "site_id", "ap_identity", "created_at"})
    conn.execute(
        f"UPDATE ap_optical_treatment SET {', '.join(f'{field}=?' for field in update_fields)} WHERE site_id=? AND ap_identity=?",
        [*[values[field] for field in update_fields], site_id, ap_identity],
    )
    return values


def merge_optical_current_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        row = verified_endpoint_reading(row)
        key = (str(row.get("site_id") or ""), str(row.get("ap_identity") or ""))
        target = grouped.setdefault(key, {})
        try:
            payload = json.loads(str(row.get("payload_json") or "{}"))
        except json.JSONDecodeError:
            payload = {}
        if isinstance(payload, dict):
            # Each stored payload describes the collection that produced this side.
            # A prior switch observation can contain AP values from an older poll.
            if row.get("side") == "AP":
                target.update({key: value for key, value in payload.items()
                               if not key.startswith(("switch_", "neighbor_rx_", "neighbor_tx_"))})
            else:
                target.update({key: value for key, value in payload.items()
                               if key.startswith(("switch_", "neighbor_"))})
        target.update({
            "site_id": row.get("site_id"),
            "ap_identity": row.get("ap_identity"),
            "ap_uuid": row.get("ap_uuid") or target.get("ap_uuid"),
            "ap_name": row.get("ap_name") or target.get("ap_name"),
            "ap_mac": row.get("ap_mac") or target.get("ap_mac"),
            "serial_number": row.get("serial_number") or target.get("serial_number"),
        })
        if str(row.get("side") or "") == "AP":
            target.update({
                "rx_power": row.get("rx_dbm"), "tx_power": row.get("tx_dbm"),
                "ap_rx_power": row.get("rx_dbm"), "ap_tx_power": row.get("tx_dbm"),
                "ap_optical_status": row.get("status"), "ap_device_optical_status": row.get("status"),
                "ap_optical_updated_at": row.get("collected_at"), "updated_at": row.get("collected_at"),
            })
        else:
            target.update({
                "neighbor_rx_power": row.get("rx_dbm"), "switch_rx_power": row.get("rx_dbm"),
                "switch_optical_status": row.get("status"), "switch_device_optical_status": row.get("status"),
                "switch_optical_updated_at": row.get("collected_at"),
                "neighbor_device_name": row.get("switch_name") or target.get("neighbor_device_name"),
                "neighbor_interface": row.get("switch_interface") or target.get("neighbor_interface"),
            })
    return sorted(grouped.values(), key=lambda row: (str(row.get("ap_name") or ""), str(row.get("ap_identity") or "")))


__all__ = [
    "OPTICAL_RETENTION_AUTHORITY",
    "OPTICAL_ISSUE_STATUSES",
    "build_optical_projection",
    "merge_optical_current_rows",
    "optical_ap_identity",
    "update_trackside_ap_optical_lifecycle",
    "update_ap_optical_treatment",
    "upsert_optical_current_and_history",
]
