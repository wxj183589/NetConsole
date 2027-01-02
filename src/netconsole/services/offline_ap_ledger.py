from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re

from netconsole.parsers.h3c.ac.state_mapper import classify_fit_ap_state
from netconsole.utils.station_normalize import normalize_station_value


OFFLINE_AP_STATUS_TEXT = "离线"
HISTORICAL_DATA_TEXT = "历史数据"
NO_HISTORY_DATA_TEXT = "none"
UNASSIGNED_SITE_TEXT = "未归属"
NO_HISTORY_LLDP_TEXT = "离线AP无历史LLDP记录"

OFFLINE_AP_LEDGER_COLUMNS = (
    ("ac.station", "site"),
    ("ac.ap_name", "ap_name"),
    ("ac.ap_mac", "ap_mac"),
    ("trackside.export.ap_serial_number", "serial_number"),
    ("field.status", "ap_status"),
    ("trackside.export.last_online_time", "last_online_time"),
    ("trackside.export.offline_at", "offline_time"),
    ("trackside.export.connection_state", "connection_state"),
    ("ac.historical_switch", "historical_switch_name"),
    ("ac.historical_interface", "historical_switch_interface"),
)

OFFLINE_AP_STATS_COLUMNS = (
    ("ac.ap_total", "total_aps"),
    ("ac.online", "online_aps"),
    ("ac.offline", "offline_aps"),
    ("ac.offline_rate", "offline_rate"),
    ("ac.offline_with_lldp", "offline_with_lldp"),
    ("ac.offline_without_lldp", "offline_without_lldp"),
    ("ac.offline_locatable", "offline_locatable"),
    ("ac.offline_unlocatable", "offline_unlocatable"),
)

OFFLINE_AP_HEADER_LABELS = {
    "ac.ap_name": "AP名称",
    "ac.ap_mac": "AP_MAC",
    "trackside.export.ap_serial_number": "序列号",
    "field.status": "AP状态",
    "ac.station": "归属站点",
    "trackside.export.offline_at": "离线时间",
    "trackside.export.last_online_time": "最后上线时间",
    "trackside.export.connection_state": "当前状态",
    "ac.historical_switch": "历史邻居交换机",
    "ac.historical_interface": "历史邻居接口",
    "ac.ap_total": "AP总数",
    "ac.online": "在线AP数",
    "ac.offline": "离线AP数",
    "ac.offline_rate": "离线率",
    "ac.offline_with_lldp": "有历史LLDP记录",
    "ac.offline_without_lldp": "无历史LLDP记录",
    "ac.offline_locatable": "可定位交换机接口",
    "ac.offline_unlocatable": "无法定位交换机接口",
}


def offline_ap_headers(columns: tuple[tuple[str, str], ...]) -> list[str]:
    return [OFFLINE_AP_HEADER_LABELS.get(key, key) for key, _field in columns]


def build_device_lookup_by_name(devices: list[object]) -> dict[str, dict[str, object | None]]:
    lookup: dict[str, dict[str, object | None]] = {}
    for device in devices or []:
        payload = {
            "device_uuid": getattr(device, "device_uuid", None),
            "name": getattr(device, "name", None),
            "sysname": getattr(device, "system_name", None),
            "station": getattr(device, "station", None),
        }
        for value in (payload["name"], payload["sysname"]):
            key = _normalize_name(value)
            if key:
                lookup[key] = payload
        device_uuid = _normalize_name(payload["device_uuid"])
        if device_uuid:
            lookup[f"uuid:{device_uuid}"] = payload
    return lookup


def build_offline_ap_ledger(
    *,
    fit_ap_resources: list[dict[str, object | None]],
    latest_lldp_by_ap: dict[str, dict[str, object | None]] | None = None,
    device_lookup_by_name: dict[str, dict[str, object | None]] | None = None,
    resource_history_rows: list[dict[str, object | None]] | None = None,
    **_ignored: object,
) -> tuple[dict[str, object | None], list[dict[str, object | None]]]:
    resources = list(fit_ap_resources or [])
    lldp_index = latest_lldp_by_ap or {}
    device_lookup = device_lookup_by_name or {}
    offline_at_index = _offline_at_index(resource_history_rows or [])
    online_keys = {
        key
        for resource in resources
        if not is_connection_offline(resource)
        for key in _ap_key_candidates(resource)
    }

    ledger: list[dict[str, object | None]] = []
    for resource in resources:
        if not is_connection_offline(resource):
            continue
        if any(key in online_keys for key in _ap_key_candidates(resource)):
            continue
        lldp = lldp_index.get(_ap_key(resource), {})
        switch_name = _historical_switch_name(lldp)
        switch_device = _historical_switch_device(lldp, device_lookup)
        switch_interface = _historical_switch_interface(lldp)
        has_lldp = bool(lldp)
        # The trackside scope already resolved this AP to a stable station.
        # Historical LLDP still describes the neighbor, not the AP's current ownership.
        scoped_station = (
            str(resource.get("site") or "").strip()
            if resource.get("_scope_reference_id") and resource.get("station_id")
            else ""
        )
        site = (
            scoped_station or normalize_station_value(switch_device)
            or normalize_station_value(resource) or UNASSIGNED_SITE_TEXT
        )
        ledger.append(
            {
                "ap_uuid": resource.get("ap_uuid"),
                "ac_device_uuid": resource.get("ac_device_uuid"),
                "ap_name": resource.get("ap_name"),
                "ap_mac": _ap_mac(resource, lldp),
                "ap_ip": resource.get("ap_ip"),
                "serial_number": resource.get("serial_number"),
                "ap_status": str(resource.get("connection_state") or "Offline"),
                "last_online_time": _last_online_time(resource),
                "offline_time": _offline_at_for_resource(resource, offline_at_index),
                "offline_at": _offline_at_for_resource(resource, offline_at_index),
                "connection_state": str(resource.get("connection_state") or "Offline"),
                "site": site,
                "device_uuid": switch_device.get("device_uuid"),
                "historical_switch_name": switch_name,
                "historical_switch_interface": switch_interface,
                "last_lldp_at": lldp.get("collected_at"),
                "is_ap_offline": True,
                "data_source": HISTORICAL_DATA_TEXT if has_lldp else NO_HISTORY_DATA_TEXT,
                "lldp_data_source": HISTORICAL_DATA_TEXT if has_lldp else "none",
                "optical_data_source": "none",
                "historical_interface_occupied": False,
                "offline_reason": "ap_idle" if has_lldp else "ap_idle,no_history_lldp",
                "offline_remark": "" if has_lldp else NO_HISTORY_LLDP_TEXT,
                "_history_lldp": lldp,
                "_device_match": switch_device,
            }
        )
    ledger = sorted(
        ledger,
        key=lambda row: (
            str(row.get("site") or ""),
            str(row.get("offline_at") or ""),
            str(row.get("ap_name") or ""),
        ),
    )
    return build_offline_ap_stats(resources, ledger), ledger


def build_current_ap_history_indexes(
    current_lldp_rows: list[dict[str, object | None]],
    resources: list[dict[str, object | None]],
) -> tuple[dict[str, dict[str, object | None]], dict[str, dict[str, object | None]]]:
    """Build offline-AP indexes from the bounded Current snapshot only.

    Trackside page/export paths must not reconstruct a current view by scanning
    Legacy HistoryStore or the recent-history table.  The bounded LLDP Current
    rows are already the authoritative projection for this purpose.
    """

    current_by_key: dict[str, dict[str, object | None]] = {}
    for row in current_lldp_rows or []:
        for key in _ap_key_candidates(row):
            current_by_key.setdefault(key, row)
        resource_key = str(row.get("resource_key") or "").strip().casefold()
        if resource_key:
            current_by_key.setdefault(f"uuid:{resource_key}", row)

    lldp: dict[str, dict[str, object | None]] = {}
    for resource in resources or []:
        if not is_connection_offline(resource):
            continue
        key = _ap_key(resource)
        if not key:
            continue
        current = next(
            (
                current_by_key[candidate]
                for candidate in _ap_key_candidates(resource)
                if candidate in current_by_key
            ),
            None,
        )
        if current:
            lldp[key] = current
    return lldp, {}


def build_latest_ap_history_indexes(
    repository,
    resources: list[dict[str, object | None]],
) -> tuple[dict[str, dict[str, object | None]], dict[str, dict[str, object | None]]]:
    """Compatibility helper for non-trackside legacy callers.

    New trackside page/export code uses :func:`build_current_ap_history_indexes`.
    This wrapper remains only for old task handlers and migration-era callers
    that have not yet been moved to an explicit Current snapshot input.
    """

    lldp: dict[str, dict[str, object | None]] = {}
    for resource in resources:
        if not is_fit_ap_offline(resource):
            continue
        key = _ap_key(resource)
        ap_uuid = str(resource.get("ap_uuid") or "")
        if not key or not ap_uuid:
            continue
        latest_getter = getattr(repository, "list_latest_ap_lldp_history", None)
        latest_row = latest_getter(ap_uuid) if callable(latest_getter) else None
        rows = [latest_row] if latest_row else repository.list_fit_ap_lldp_history_by_ap(ap_uuid, limit=1)
        if rows:
            lldp[key] = rows[0]
    return lldp, {}


def build_offline_ap_stats(
    fit_ap_resources: list[dict[str, object | None]],
    ledger_rows: list[dict[str, object | None]],
) -> dict[str, object | None]:
    total = len(fit_ap_resources or [])
    offline = len(ledger_rows or [])
    online = max(total - offline, 0)
    with_lldp = sum(1 for row in ledger_rows if row.get("last_lldp_at"))
    locatable = sum(1 for row in ledger_rows if row.get("historical_switch_name") and row.get("historical_switch_interface"))
    return {
        "total_aps": total,
        "online_aps": online,
        "offline_aps": offline,
        "offline_rate": f"{offline / total:.1%}" if total else "0.0%",
        "offline_with_lldp": with_lldp,
        "offline_without_lldp": offline - with_lldp,
        "offline_locatable": locatable,
        "offline_unlocatable": offline - locatable,
    }


def append_offline_fit_ap_optical_rows(
    current_rows: list[dict[str, object | None]],
    ledger_rows: list[dict[str, object | None]],
) -> list[dict[str, object | None]]:
    by_key = {_ap_key(row): dict(row) for row in current_rows}
    for offline in ledger_rows:
        key = _ap_key(offline)
        base = by_key.get(key, {})
        by_key[key] = {
            **base,
            "ac_device_uuid": offline.get("ac_device_uuid") or base.get("ac_device_uuid"),
            "ap_uuid": offline.get("ap_uuid") or base.get("ap_uuid"),
            "ap_name": offline.get("ap_name") or base.get("ap_name"),
            "ap_mac": offline.get("ap_mac") or base.get("ap_mac"),
            "ap_ip": offline.get("ap_ip") or base.get("ap_ip"),
            "site": offline.get("site") or base.get("site"),
            "neighbor_device_name": offline.get("historical_switch_name") or base.get("neighbor_device_name"),
            "neighbor_interface": offline.get("historical_switch_interface") or base.get("neighbor_interface"),
            "optical_alarm_status": OFFLINE_AP_STATUS_TEXT,
            "ap_optical_status": "offline",
            "is_ap_offline": True,
            "data_source": offline.get("data_source"),
            "optical_data_source": offline.get("optical_data_source"),
            "lldp_data_source": offline.get("lldp_data_source"),
            "offline_remark": offline.get("offline_remark"),
            "updated_at": offline.get("last_lldp_at"),
        }
    return list(by_key.values())


def write_offline_ap_stats_sheet(sheet, stats: dict[str, object | None], headers: list[str]) -> None:
    sheet.append(headers)
    sheet.append([_display_value(stats.get(field)) for _key, field in OFFLINE_AP_STATS_COLUMNS])
    _format_sheet(sheet)


def write_offline_ap_ledger_sheet(sheet, rows: list[dict[str, object | None]], headers: list[str]) -> None:
    sheet.append(headers)
    for row in rows:
        sheet.append([str(row.get(field) or "") if field == "offline_at" else _display_value(row.get(field)) for _key, field in OFFLINE_AP_LEDGER_COLUMNS])
    _format_sheet(sheet)


def export_offline_ap_ledger_xlsx(
    path: Path,
    stats: dict[str, object | None],
    rows: list[dict[str, object | None]],
    stats_headers: list[str],
    ledger_headers: list[str],
) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    stats_sheet = workbook.active
    stats_sheet.title = "AP离线情况"
    write_offline_ap_stats_sheet(stats_sheet, stats, stats_headers)
    ledger_sheet = workbook.create_sheet("离线AP台账")
    write_offline_ap_ledger_sheet(ledger_sheet, rows, ledger_headers)
    workbook.save(path)


def load_offline_ap_cache(path: Path, ac_device_uuid: str | None = None) -> dict[str, object | None] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if ac_device_uuid and str(payload.get("ac_device_uuid") or "") != str(ac_device_uuid):
        return None
    stats = payload.get("stats")
    rows = payload.get("ledger_rows")
    if not isinstance(stats, dict) or not isinstance(rows, list):
        return None
    return payload


def save_offline_ap_cache(
    path: Path,
    *,
    ac_device_uuid: str,
    stats: dict[str, object | None],
    ledger_rows: list[dict[str, object | None]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": 2,
        "ac_device_uuid": ac_device_uuid,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "stats": stats,
        "ledger_rows": [_cache_safe_row(row) for row in ledger_rows],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def is_fit_ap_offline(row: dict[str, object | None]) -> bool:
    return fit_ap_online_status(row) == "offline"


def is_connection_offline(row: dict[str, object | None]) -> bool:
    """Use connection-record state when available, with FIT-AP fallback."""

    state = str(row.get("connection_state") or "").strip().casefold()
    if state:
        return state == "offline"
    return is_fit_ap_offline(row)


def fit_ap_online_status(row: dict[str, object | None]) -> str:
    return classify_fit_ap_state(
        row.get("state"),
        row.get("state_raw"),
        row.get("state_display"),
    )


def _is_fit_ap_online(row: dict[str, object | None]) -> bool:
    return fit_ap_online_status(row) == "online"


def _offline_at_index(history_rows: list[dict[str, object | None]]) -> dict[tuple[str, str], str]:
    grouped: dict[tuple[str, str], list[dict[str, object | None]]] = {}
    for row in history_rows or []:
        for key in _ap_identity_keys(row):
            grouped.setdefault(key, []).append(row)
    result: dict[tuple[str, str], str] = {}
    for key, rows in grouped.items():
        offline_at = _current_offline_started_at(rows)
        if offline_at:
            result[key] = offline_at
    return result


def _current_offline_started_at(rows: list[dict[str, object | None]]) -> str:
    ordered = sorted(rows or [], key=lambda row: (str(row.get("collected_at") or row.get("created_at") or ""), _int_value(row.get("id"))))
    previous_online = False
    first_offline_at = ""
    latest_transition_at = ""
    for row in ordered:
        collected_at = str(row.get("collected_at") or row.get("created_at") or "")
        connection_state = str(row.get("connection_state") or "").strip().casefold()
        offline = connection_state == "offline" if connection_state else is_fit_ap_offline(row)
        online = connection_state == "run" if connection_state else _is_fit_ap_online(row)
        if offline:
            if not first_offline_at:
                first_offline_at = collected_at
            if previous_online:
                latest_transition_at = collected_at
            previous_online = False
            continue
        if online:
            previous_online = True
    return latest_transition_at or first_offline_at


def _offline_at_for_resource(resource: dict[str, object | None], offline_at_index: dict[tuple[str, str], str]) -> str:
    persisted = str(resource.get("offline_time") or "").strip()
    if persisted:
        return persisted
    for key in _ap_identity_keys(resource):
        offline_at = offline_at_index.get(key)
        if offline_at:
            return offline_at
    return str(resource.get("updated_at") or resource.get("collected_at") or "")


def _last_online_time(resource: dict[str, object | None]) -> str:
    return str(
        resource.get("last_online_time")
        or resource.get("connection_record_resolved_time")
        or resource.get("last_online_at")
        or ""
    )


def _ap_identity_keys(row: dict[str, object | None]) -> list[tuple[str, str]]:
    keys: list[tuple[str, str]] = []
    site_key = next(
        (
            str(row.get(field) or "").strip().casefold()
            for field in ("site_key", "site_id", "station_id", "station_name", "station", "site")
            if str(row.get(field) or "").strip()
        ),
        "",
    )
    serial = str(row.get("serial_number") or "").strip()
    if serial:
        if site_key:
            keys.append(("site_serial", f"{site_key}:{serial.casefold()}"))
    mac = _mac_from_text(row.get("ap_mac") or row.get("mac"))
    if mac:
        if site_key:
            keys.append(("site_mac", f"{site_key}:{mac.casefold()}"))
    return keys


def _cache_safe_row(row: dict[str, object | None]) -> dict[str, object | None]:
    return {key: value for key, value in row.items() if not str(key).startswith("_")}


def _ap_key(row: dict[str, object | None]) -> str:
    candidates = _ap_key_candidates(row)
    if candidates:
        return candidates[0]
    return ""


def _ap_key_candidates(row: dict[str, object | None]) -> list[str]:
    candidates: list[str] = []
    for prefix, value in _ap_identity_keys(row):
        candidates.append(f"{prefix}:{value}")
    for prefix, field in (("uuid", "ap_uuid"), ("ip", "ap_ip")):
        value = str(row.get(field) or "").strip().casefold()
        if value:
            candidates.append(f"{prefix}:{value}")
    return candidates


def _int_value(value: object) -> int:
    try:
        return int(str(value or "0"))
    except ValueError:
        return 0


def _normalize_name(value: object) -> str:
    return str(value or "").strip().casefold()


def _historical_switch_name(lldp: dict[str, object | None]) -> object:
    return (
        lldp.get("neighbor_switch_name")
        or lldp.get("neighbor_switch_sysname")
        or lldp.get("neighbor_device_name")
        or lldp.get("lldp_neighbor")
        or lldp.get("neighbor_sysname")
    )


def _historical_switch_device(
    lldp: dict[str, object | None],
    device_lookup: dict[str, dict[str, object | None]],
) -> dict[str, object | None]:
    """Resolve historical ownership by stable device identity before name."""

    for field in (
        "neighbor_device_uuid",
        "switch_device_uuid",
        "lldp_neighbor_device_uuid",
        "lldp_neighbor_device_id",
        "neighbor_device_id",
    ):
        value = _normalize_name(lldp.get(field))
        if value:
            device = device_lookup.get(f"uuid:{value}")
            if device is not None:
                return device
    switch_name = _historical_switch_name(lldp)
    if switch_name:
        return device_lookup.get(_normalize_name(switch_name), {})
    return {}


def _historical_switch_interface(lldp: dict[str, object | None]) -> object:
    return lldp.get("neighbor_interface")


def _ap_mac(resource: dict[str, object | None], lldp: dict[str, object | None]) -> str:
    for value in (
        resource.get("ap_mac"),
        resource.get("mac"),
        lldp.get("ap_mac"),
        lldp.get("neighbor_mac"),
        resource.get("ap_name"),
    ):
        mac = _mac_from_text(value)
        if mac:
            return mac
    return ""


def _mac_from_text(value: object) -> str:
    hex_text = re.sub(r"[^0-9a-fA-F]", "", str(value or ""))
    if len(hex_text) != 12:
        return ""
    hex_text = hex_text.casefold()
    return f"{hex_text[0:4]}-{hex_text[4:8]}-{hex_text[8:12]}"


def _display_value(value: object) -> str:
    return str(value) if value not in (None, "") else "-"


def _format_sheet(sheet) -> None:
    from openpyxl.styles import Alignment, Border, Font, Side
    from netconsole.services.excel_autosize import apply_worksheet_autofit

    alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)
    border = Border(
        left=Side(style="thin", color="D1D5DB"),
        right=Side(style="thin", color="D1D5DB"),
        top=Side(style="thin", color="D1D5DB"),
        bottom=Side(style="thin", color="D1D5DB"),
    )
    sheet.freeze_panes = "A2"
    for row in sheet.iter_rows():
        sheet.row_dimensions[row[0].row].height = 24 if row[0].row == 1 else 22
        for cell in row:
            cell.alignment = alignment
            cell.border = border
            if cell.row == 1:
                cell.font = Font(bold=True)
    apply_worksheet_autofit(sheet, maximum=60)
