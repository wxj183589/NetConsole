"""Pure validation for the V2 integer Static snapshot wire format.

This module only parses an already-produced payload.  It never opens a store,
reads a path, or applies any of the validated relationships.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from ipaddress import IPv4Address, ip_address
import json

from netconsole.core.v2_fit_ap_mac_period import FIT_AP_MAC_PERIOD_FIELDS, FitApMacPeriod
from netconsole.core.v2_fit_ap_point_metadata import validate_fit_ap_point_fields
from netconsole.core.v2_history_index_scope import history_epoch_millis, history_utc_millis
from netconsole.core.v2_integer_identity import decode_id, require_id
from netconsole.core.v2_unattended_plan_contract import (
    AC_MESH_PLAN_FIELD, AC_MESH_TARGET_LIMIT, AC_PLAN_FIELD, DEDICATED_PLAN_FIELDS, DEDICATED_PLAN_TABLE,
    DEDICATED_TARGET_LIMIT, MR_RADIO_PLAN_FIELD, MR_RADIO_PLAN_TABLE, MR_RADIO_TARGET_FIELDS, OPERATIONS, PLAN_GENERATION_TABLE,
    OPTICAL_PLAN_FIELD, OPTICAL_TARGET_IDS, OPTICAL_TARGET_LIMIT, SWITCH_PLAN_FIELD, dedicated_plan_targets,
    validate_unattended_ac_target, validate_unattended_mr_radio_targets, validate_unattended_plan, validate_unattended_switch_targets,
)

MAX_SNAPSHOT_ROWS = 50_000
MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024

_KIND = "netconsole-v2-static-snapshot"
_SCHEMA = 1
_RAIL_SCHEMA = 2
_SITE_PROFILE_SCHEMA = 3
_COLLECTION_SCHEMA = 4
_DEVICE_METADATA_SCHEMA = 5
_ORGANIZATION_RETIREMENT_SCHEMA = 6
_UNATTENDED_PLAN_SCHEMA = 7
_DEVICE_ENGINEERING_SCHEMA = 8
_VEHICLE_ASSIGNMENT_SCHEMA = 9
_MESH_UNATTENDED_SCHEMA = 10
_DEVICE_ENGINEERING_REASON_SCHEMA = 11
_DEVICE_REPLACEMENT_SCHEMA = 12
AC_UNATTENDED_SNAPSHOT_SCHEMA = 13
FIT_AP_ASSIGNMENT_SNAPSHOT_SCHEMA = 14
SWITCH_UNATTENDED_SNAPSHOT_SCHEMA = 15
FIT_AP_SEGMENT_PERIOD_SNAPSHOT_SCHEMA = 16
MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA = 17
FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA = 18
FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA = 19
FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA = 20
VEHICLE_OPERATING_SCOPE_SNAPSHOT_SCHEMA = 21
DEVICE_ORGANIZATION_PERIOD_SNAPSHOT_SCHEMA = 22
FIT_AP_CONTROLLER_HISTORY_SNAPSHOT_SCHEMA = 23
DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA = 24
FIT_AP_MAC_PERIOD_SNAPSHOT_SCHEMA = 25
PLAN_GENERATION_SNAPSHOT_SCHEMA = 27
MANAGEMENT_ADDRESS_ROLE_SWAP_SNAPSHOT_SCHEMA = 28
MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA = 29
MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE = "management_address_role_swaps"
MANAGEMENT_ADDRESS_ROLE_SWAP_FIELDS = ("changed_at_ns", "device_id", "primary_address_id", "backup_address_id")
_PLAN_GENERATION_FIELDS = ("site_id", "generation")
FIT_AP_CONTROLLER_TRANSITION_FIELDS = (
    "transition_id", "fit_ap_id", "assignment_period", "previous_ac_id", "ac_id", "effective_from_ns",
)
DEVICE_ORGANIZATION_PERIOD_FIELDS = (
    "period_id", "device_id", "org_id", "station_org_id", "effective_from_ns", "effective_until_ns",
)
MAX_VEHICLE_OPERATING_REFERENCES = 5000
VEHICLE_OPERATING_SCOPE_FIELDS = {
    "vehicle_operating_stations": ("vehicle_id", "station_org_id"),
    "vehicle_operating_segments": ("vehicle_id", "segment_id"),
}
_TABLE_FIELDS = {
    "organizations": ("org_id", "parent_org_id", "kind", "name"),
    "devices": ("device_id", "name", "kind", "org_id", "retired"),
    "management_addresses": ("address_id", "device_id", "role", "address"),
    "ports": ("port_id", "device_id", "name"),
    "fit_ap_ac": ("fit_ap_id", "ac_id"),
}
_RAIL_TABLE_FIELDS = {
    "rail_segments": ("segment_id", "from_org_id", "to_org_id", "direction"),
    "fit_ap_segments": ("fit_ap_id", "segment_id"),
}
_SITE_PROFILE_TABLE_FIELDS = {
    "site_profile": ("site_id", "display_name", "line_org_id"),
    "vehicles": ("vehicle_id", "fleet_code", "home_org_id"),
}
_COLLECTION_TABLE_FIELDS = {
    "syslog_settings": ("site_id", "bind_address", "port", "tcp_enabled", "udp_enabled"),
}
_DEVICE_METADATA_TABLE_FIELDS = {
    "device_metadata": ("device_id","vendor","model","serial","source","updated_at_ns"),
}
_ORG_RETIREMENT_TABLE_FIELDS = {"organization_retirements": ("org_id","retired_at_ns")}
_UNATTENDED_PLAN_TABLE_FIELDS = {
    "unattended_plan_options": ("site_id","syslog_enabled","period_seconds"),
    "unattended_plan_targets": ("operation","position","device_id","address_id"),
}
_UNATTENDED_MESH_TABLE_FIELDS={"unattended_plan_mesh_targets":("position","device_id","address_id")}
_UNATTENDED_AC_TABLE_FIELDS = {"unattended_plan_ac_targets": ("position", "device_id", "address_id", "role", "address")}
_UNATTENDED_SWITCH_TABLE_FIELDS = {
    "unattended_plan_switch_targets": ("position", "operation", "device_id", "address_id", "role", "address"),
}
_DEVICE_ENGINEERING_TABLE_FIELDS = {"device_engineering_attributes": ("device_id","project_phase","debugging_status","work_scope_status","updated_at_ns")}
_DEVICE_ENGINEERING_REASON_TABLE_FIELDS = {"device_engineering_reasons": ("device_id","work_scope_reason","updated_at_ns")}
_DEVICE_REPLACEMENT_TABLE_FIELDS = {"device_replacements": ("old_device_id", "new_device_id")}
_VEHICLE_ASSIGNMENT_TABLE_FIELDS = {"vehicle_device_address_assignments": ("assignment_id","vehicle_id","device_id","address_id","role","effective_from","effective_until")}
_FIT_AP_ASSIGNMENT_TABLE_FIELDS = {"fit_ap_assignment_periods": ("fit_ap_id", "assignment_period")}
_FIT_AP_SEGMENT_PERIOD_TABLE_FIELDS = {
    "fit_ap_segment_assignment_periods": ("period_id", "fit_ap_id", "segment_id", "effective_from", "effective_until"),
}
_MANAGEMENT_ADDRESS_PERIOD_FIELDS = {
    "management_address_periods": ("address_id", "opened_at_ns", "closed_at_ns", "successor_address_id"),
}
_FIT_AP_POINT_METADATA_FIELDS = {
    "fit_ap_point_metadata": ("fit_ap_id", "mileage", "location_note", "updated_at_ns"),
}
_TABLE_ID_FIELD = {
    "fit_ap_mac_periods": "period_id",
    "fit_ap_controller_transitions": "transition_id",
    "device_organization_periods": "period_id",
    "fit_ap_point_metadata": "fit_ap_id",
    "management_address_periods": "address_id",
    MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE: "changed_at_ns",
    "fit_ap_segment_assignment_periods": "period_id",
    "fit_ap_assignment_periods": "fit_ap_id",
    "device_replacements": "old_device_id",
    "organization_retirements": "org_id",
    PLAN_GENERATION_TABLE: "site_id",
    "unattended_plan_options": "site_id",
    "unattended_plan_mesh_targets": "position",
    "unattended_plan_ac_targets": "position",
    "unattended_plan_switch_targets": "position",
    "device_metadata": "device_id",
    "device_engineering_attributes": "device_id",
    "device_engineering_reasons": "device_id",
    "vehicle_device_address_assignments": "assignment_id",
    "organizations": "org_id",
    "devices": "device_id",
    "management_addresses": "address_id",
    "ports": "port_id",
    "fit_ap_ac": "fit_ap_id",
    "rail_segments": "segment_id",
    "site_profile": "site_id",
    "vehicles": "vehicle_id",
    "syslog_settings": "site_id",
}
_DEVICE_KINDS = {"switch", "ac", "fit_ap", "mr", "other"}
_ORGANIZATION_KINDS = {"line", "station", "depot", "parking_yard", "other"}
_ADDRESS_ROLES = {"PRIMARY", "BACKUP"}


@dataclass(frozen=True, slots=True)
class StaticSnapshotPreflight:
    """Validated, normalized Static records; no import or persistence occurs."""

    site_id: int
    records: dict[str, tuple[dict[str, object], ...]]
    schema: int
    base_schema: int

    @property
    def total_rows(self) -> int:
        return sum(len(rows) for rows in self.records.values())


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_number(value: str) -> None:
    raise ValueError("floating-point and non-finite JSON numbers are not supported")


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _keys(value: object, expected: set[str], where: str) -> dict[str, object]:
    if type(value) is not dict or set(value) != expected:
        raise ValueError(f"{where} has unknown or missing fields")
    return value


def _text(value: object, where: str, maximum: int) -> str:
    if type(value) is not str or not 1 <= len(value) <= maximum:
        raise ValueError(f"{where} is outside its text constraint")
    return value


def _id(value: object, where: str) -> int:
    try:
        return decode_id(value)
    except ValueError as exc:
        raise ValueError(f"{where} is not a canonical positive V2 ID") from exc


def _nullable_id(value: object, where: str) -> int | None:
    return None if value is None else _id(value, where)


def _enum(value: object, allowed: set[str], where: str) -> str:
    if type(value) is not str or value not in allowed:
        raise ValueError(f"{where} is not a legal value")
    return value


def validate_syslog_snapshot_settings(settings: object) -> dict[str, object]:
    """Validate portable listener settings only. This is never capture authority."""
    row = _keys(settings, set(_COLLECTION_TABLE_FIELDS["syslog_settings"]), "Syslog settings")
    address = _text(row["bind_address"], "syslog_settings.bind_address", 15)
    try:
        canonical = str(IPv4Address(address))
    except ValueError as exc:
        raise ValueError("Syslog requires an IPv4 bind address") from exc
    port, tcp, udp = row["port"], row["tcp_enabled"], row["udp_enabled"]
    if type(port) is not int or not 1 <= port <= 65_535:
        raise ValueError("Syslog shared port is out of range")
    if type(tcp) is not bool or type(udp) is not bool or not (tcp or udp):
        raise ValueError("Syslog requires at least one enabled transport")
    return {"site_id": _id(row["site_id"], "syslog_settings.site_id"),
            "bind_address": canonical, "port": port, "tcp_enabled": tcp, "udp_enabled": udp}


def _parse_row(table: str, row: dict[str, object]) -> dict[str, object]:
    if table in VEHICLE_OPERATING_SCOPE_FIELDS:
        return {field: _id(row[field], f"{table}.{field}") for field in VEHICLE_OPERATING_SCOPE_FIELDS[table]}
    if table == "fit_ap_point_metadata":
        fields = {key: row[key] for key in ("mileage", "location_note", "direction") if key in row}
        if validate_fit_ap_point_fields(fields) != fields:
            raise ValueError("FIT-AP point metadata is not canonical")
        parsed = {"fit_ap_id": _id(row["fit_ap_id"], f"{table}.fit_ap_id"), **fields,
                  "updated_at_ns": _id(row["updated_at_ns"], f"{table}.updated_at_ns")}
        if "station_org_id" in row:
            station = row["station_org_id"]
            parsed["station_org_id"] = None if station is None else _id(station, f"{table}.station_org_id")
        return parsed
    if table == "management_address_periods":
        return {
            key: None if row[key] is None and key != "address_id" else _id(row[key], f"{table}.{key}")
            for key in _MANAGEMENT_ADDRESS_PERIOD_FIELDS[table]
        }
    if table == MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE:
        return {key: _id(row[key], f"{table}.{key}") for key in MANAGEMENT_ADDRESS_ROLE_SWAP_FIELDS}
    if table == "device_replacements":
        return {key: _id(row[key], f"{table}.{key}") for key in _DEVICE_REPLACEMENT_TABLE_FIELDS[table]}
    if table == PLAN_GENERATION_TABLE:
        return {field: _id(row[field], f"{table}.{field}") for field in _PLAN_GENERATION_FIELDS}
    if table == "unattended_plan_options":
        enabled,period=row["syslog_enabled"],row["period_seconds"]
        if type(enabled) is not bool or period is not None and (type(period) is not int or not 1<=period<=3600):
            raise ValueError("invalid unattended plan options")
        return {"site_id":_id(row["site_id"],"unattended_plan_options.site_id"),"syslog_enabled":enabled,"period_seconds":period}
    if table == "unattended_plan_targets":
        position=row["position"]
        if type(position) is not int or not 0<=position<64:
            raise ValueError("invalid unattended plan target position")
        return {"operation":_enum(row["operation"],set(OPERATIONS),"unattended plan operation"),"position":position,
            "device_id":_id(row["device_id"],"unattended_plan_targets.device_id"),
            "address_id":_id(row["address_id"],"unattended_plan_targets.address_id")}
    if table == "unattended_plan_mesh_targets":
        position=row["position"]
        if type(position) is not int or not 0<=position<2:raise ValueError("invalid unattended MR Mesh target position")
        return {"position":position,"device_id":_id(row["device_id"],"unattended_plan_mesh_targets.device_id"),
            "address_id":_id(row["address_id"],"unattended_plan_mesh_targets.address_id")}
    if table == "unattended_plan_ac_targets":
        position = row["position"]
        if type(position) is not int or not 0 <= position < 64:
            raise ValueError("invalid unattended AC target position")
        target = validate_unattended_ac_target({
            "device_id": _id(row["device_id"], "unattended_plan_ac_targets.device_id"),
            "address_id": _id(row["address_id"], "unattended_plan_ac_targets.address_id"),
            "role": row["role"], "address": row["address"],
        })
        return {"position": position, **target}
    if table == "unattended_plan_switch_targets":
        position = row["position"]
        if type(position) is not int or not 0 <= position < 4:
            raise ValueError("invalid unattended switch target position")
        target, = validate_unattended_switch_targets([{
            "operation": row["operation"], "device_id": _id(row["device_id"], f"{table}.device_id"),
            "address_id": _id(row["address_id"], f"{table}.address_id"), "role": row["role"], "address": row["address"],
        }])
        return {"position": position, **target}
    if table == DEDICATED_PLAN_TABLE:
        operation, position = row["operation"], row["position"]
        if operation not in ("FIT_AP_OPTICAL", "AC_MESH_LINK"):
            raise ValueError("invalid unattended dedicated target operation")
        limit = AC_MESH_TARGET_LIMIT if operation == "AC_MESH_LINK" else OPTICAL_TARGET_LIMIT
        if type(position) is not int or not 0 <= position < limit:
            raise ValueError("invalid unattended dedicated target position")
        return row | {key: _nullable_id(row[key], f"{table}.{key}") for key in OPTICAL_TARGET_IDS}
    if table == MR_RADIO_PLAN_TABLE:
        if type(row["position"]) is not int or row["position"] != 0:
            raise ValueError("invalid unattended MR radio target position")
        target = {key: row[key] for key in MR_RADIO_TARGET_FIELDS}
        for key in ("device_id", "address_id"):
            target[key] = _id(row[key], f"{table}.{key}")
        selected, = validate_unattended_mr_radio_targets([target])
        return {"position": 0, **selected}
    if table == "organizations":
        return {
            "org_id": _id(row["org_id"], "organizations.org_id"),
            "parent_org_id": _nullable_id(row["parent_org_id"], "organizations.parent_org_id"),
            "kind": _enum(row["kind"], _ORGANIZATION_KINDS, "organizations.kind"),
            "name": _text(row["name"], "organizations.name", 255),
        }
    if table == "devices":
        if type(row["retired"]) is not bool:
            raise ValueError("devices.retired must be a JSON boolean")
        return {
            "device_id": _id(row["device_id"], "devices.device_id"),
            "name": _text(row["name"], "devices.name", 255),
            "kind": _enum(row["kind"], _DEVICE_KINDS, "devices.kind"),
            "org_id": _nullable_id(row["org_id"], "devices.org_id"),
            "retired": row["retired"],
        }
    if table == "organization_retirements":
        return {key:_id(row[key],"organization_retirements."+key) for key in ("org_id","retired_at_ns")}
    if table == "device_metadata":
        result = {"device_id": _id(row["device_id"],"device_metadata.device_id"),
                  "source": _enum(row["source"],{"USER_CONFIRMED"},"device_metadata.source"),
                  "updated_at_ns": _id(row["updated_at_ns"],"device_metadata.updated_at_ns")}
        for field in ("vendor","model","serial"):
            value=row[field]
            if value is not None:
                value=_text(value,"device_metadata."+field,255)
                if value != value.strip() or "\0" in value or any(c in value for c in "\r\n"):
                    raise ValueError("device metadata text must be explicit and canonical")
            result[field]=value
        return result
    if table == "device_engineering_attributes":
        return {
            "device_id": _id(row["device_id"],"device_engineering_attributes.device_id"),
            "project_phase": _enum(row["project_phase"],{"phase_1","phase_2","phase_3","other","unspecified"},"device_engineering_attributes.project_phase"),
            "debugging_status": _enum(row["debugging_status"],{"included","excluded","unspecified"},"device_engineering_attributes.debugging_status"),
            "work_scope_status": _enum(row["work_scope_status"],{"included","excluded"},"device_engineering_attributes.work_scope_status"),
            "updated_at_ns": _id(row["updated_at_ns"],"device_engineering_attributes.updated_at_ns"),
        }
    if table == "device_engineering_reasons":
        reason = row["work_scope_reason"]
        if type(reason) is not str or len(reason) > 2000 or "\0" in reason:
            raise ValueError("device engineering reason is outside its text constraint")
        return {
            "device_id": _id(row["device_id"], "device_engineering_reasons.device_id"),
            "work_scope_reason": reason,
            "updated_at_ns": _id(row["updated_at_ns"], "device_engineering_reasons.updated_at_ns"),
        }
    if table == "vehicle_device_address_assignments":
        from datetime import datetime
        def timestamp(value, label):
            if type(value) is not str or len(value) != 24 or not value.endswith("Z"):
                raise ValueError(f"invalid {label}")
            try:
                parsed = datetime.fromisoformat(value[:-1] + "+00:00")
            except ValueError as exc:
                raise ValueError(f"invalid {label}") from exc
            if parsed.isoformat(timespec="milliseconds") != value[:-1] + "+00:00":
                raise ValueError(f"invalid {label}")
            return value
        start = timestamp(row["effective_from"], "vehicle assignment start")
        end = None if row["effective_until"] is None else timestamp(row["effective_until"], "vehicle assignment end")
        if end is not None and end <= start:
            raise ValueError("vehicle assignment interval must be non-empty")
        role = row["role"]
        if role not in _ADDRESS_ROLES:
            raise ValueError("invalid vehicle assignment address role")
        return {
            "assignment_id": _id(row["assignment_id"], "vehicle assignment id"),
            "vehicle_id": _id(row["vehicle_id"], "vehicle assignment vehicle id"),
            "device_id": _id(row["device_id"], "vehicle assignment device id"),
            "address_id": _id(row["address_id"], "vehicle assignment address id"),
            "role": role, "effective_from": start, "effective_until": end,
        }
    if table == "management_addresses":
        address = _text(row["address"], "management_addresses.address", 45)
        # Match the registrar's storage form without rewriting an incoming canonical snapshot.
        try:
            canonical = str(ip_address(address))
        except ValueError as exc:
            raise ValueError("management address must be a canonical unscoped IP address") from exc
        if "%" in address or address != canonical:
            raise ValueError("management address must be a canonical unscoped IP address")
        return {
            "address_id": _id(row["address_id"], "management_addresses.address_id"),
            "device_id": _id(row["device_id"], "management_addresses.device_id"),
            "role": _enum(row["role"], _ADDRESS_ROLES, "management_addresses.role"),
            "address": address,
        }
    if table == "ports":
        return {
            "port_id": _id(row["port_id"], "ports.port_id"),
            "device_id": _id(row["device_id"], "ports.device_id"),
            "name": _text(row["name"], "ports.name", 255),
        }
    if table == "syslog_settings":
        return validate_syslog_snapshot_settings(row)
    if table == "site_profile":
        return {
            "site_id": _id(row["site_id"], "site_profile.site_id"),
            "display_name": _text(row["display_name"], "site_profile.display_name", 255),
            "line_org_id": _id(row["line_org_id"], "site_profile.line_org_id"),
        }
    if table == "vehicles":
        return {
            "vehicle_id": _id(row["vehicle_id"], "vehicles.vehicle_id"),
            "fleet_code": _text(row["fleet_code"], "vehicles.fleet_code", 80),
            "home_org_id": _nullable_id(row["home_org_id"], "vehicles.home_org_id"),
        }
    if table == "rail_segments":
        return {
            "segment_id": _id(row["segment_id"], "rail_segments.segment_id"),
            "from_org_id": _id(row["from_org_id"], "rail_segments.from_org_id"),
            "to_org_id": _id(row["to_org_id"], "rail_segments.to_org_id"),
            "direction": _text(row["direction"], "rail_segments.direction", 32),
        }
    if table == "fit_ap_segments":
        return {
            "fit_ap_id": _id(row["fit_ap_id"], "fit_ap_segments.fit_ap_id"),
            "segment_id": _id(row["segment_id"], "fit_ap_segments.segment_id"),
        }
    if table == "fit_ap_assignment_periods":
        return {
            "fit_ap_id": _id(row["fit_ap_id"], "fit_ap_assignment_periods.fit_ap_id"),
            "assignment_period": _id(row["assignment_period"], "fit_ap_assignment_periods.assignment_period"),
        }
    if table == "fit_ap_controller_transitions":
        period = row["assignment_period"]
        return {
            "transition_id": _id(row["transition_id"], "FIT-AP controller transition ID"),
            "fit_ap_id": _id(row["fit_ap_id"], "FIT-AP transition AP ID"),
            "assignment_period": 0 if type(period) is int and period == 0 else _id(period, "FIT-AP transition period"),
            "previous_ac_id": _nullable_id(row["previous_ac_id"], "FIT-AP transition previous AC ID"),
            "ac_id": _id(row["ac_id"], "FIT-AP transition AC ID"),
            "effective_from_ns": _id(row["effective_from_ns"], "FIT-AP transition start"),
        }
    if table == "fit_ap_mac_periods":
        period = dict(row)
        for field in ("period_id", "fit_ap_id", "ac_id", "effective_from_ns", "recorded_at_ns"):
            period[field] = _id(row[field], field)
        for field in ("effective_until_ns", "closed_at_ns"):
            period[field] = _nullable_id(row[field], field)
        generation = row["assignment_period"]
        period["assignment_period"] = 0 if type(generation) is int and generation == 0 else _id(generation, "assignment_period")
        FitApMacPeriod(**period)
        return period
    if table == "device_organization_periods":
        result = {field: _id(row[field], field) for field in DEVICE_ORGANIZATION_PERIOD_FIELDS[:-1]}
        end = row["effective_until_ns"]
        result["effective_until_ns"] = None if end is None else _id(end, "effective_until_ns")
        if end is not None and result["effective_until_ns"] <= result["effective_from_ns"]:
            raise ValueError("device organization period must have positive duration")
        return result
    if table == "fit_ap_segment_assignment_periods":
        start, end = row["effective_from"], row["effective_until"]
        if history_utc_millis(start) != start or (end is not None and (history_utc_millis(end) != end or end <= start)):
            raise ValueError("FIT-AP segment period requires a non-empty canonical UTC interval")
        return {
            "period_id": _id(row["period_id"], "FIT-AP segment period ID"),
            "fit_ap_id": _id(row["fit_ap_id"], "FIT-AP segment period AP ID"),
            "segment_id": _id(row["segment_id"], "FIT-AP segment period segment ID"),
            "effective_from": start, "effective_until": end,
        }
    return {
        "fit_ap_id": _id(row["fit_ap_id"], "fit_ap_ac.fit_ap_id"),
        "ac_id": _id(row["ac_id"], "fit_ap_ac.ac_id"),
    }


def _parse_records(
    records: dict[str, object], schema: int, *, vehicle_operating_scope: bool = False,
    device_organization_periods: bool = False, fit_ap_controller_history: bool = False,
    dedicated_plan: bool = False, fit_ap_mac_periods: bool = False, plan_generation: bool = False,
    management_address_role_swaps: bool = False, mr_radio_plan: bool = False,
) -> dict[str, tuple[dict[str, object], ...]]:
    engineering_schema = schema == _DEVICE_ENGINEERING_SCHEMA or schema in (_VEHICLE_ASSIGNMENT_SCHEMA,_MESH_UNATTENDED_SCHEMA,_DEVICE_ENGINEERING_REASON_SCHEMA) and "device_engineering_attributes" in records
    assignment_schema = schema == _VEHICLE_ASSIGNMENT_SCHEMA or schema in (_MESH_UNATTENDED_SCHEMA,_DEVICE_ENGINEERING_REASON_SCHEMA) and "vehicle_device_address_assignments" in records
    mesh_schema = schema in (_MESH_UNATTENDED_SCHEMA, _DEVICE_ENGINEERING_REASON_SCHEMA)
    tables = dict(_TABLE_FIELDS)
    has_independent_extensions = schema in (
        _DEVICE_REPLACEMENT_SCHEMA, AC_UNATTENDED_SNAPSHOT_SCHEMA, FIT_AP_ASSIGNMENT_SNAPSHOT_SCHEMA,
        SWITCH_UNATTENDED_SNAPSHOT_SCHEMA, FIT_AP_SEGMENT_PERIOD_SNAPSHOT_SCHEMA,
        MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA, FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA,
        FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA, FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA,
    )
    if schema == _DEVICE_REPLACEMENT_SCHEMA:
        tables.update(_DEVICE_REPLACEMENT_TABLE_FIELDS)
    if schema == AC_UNATTENDED_SNAPSHOT_SCHEMA:
        tables.update(_UNATTENDED_AC_TABLE_FIELDS)
    if schema == FIT_AP_ASSIGNMENT_SNAPSHOT_SCHEMA:
        tables.update(_FIT_AP_ASSIGNMENT_TABLE_FIELDS)
    if schema == SWITCH_UNATTENDED_SNAPSHOT_SCHEMA:
        tables.update(_UNATTENDED_SWITCH_TABLE_FIELDS)
    if schema == FIT_AP_SEGMENT_PERIOD_SNAPSHOT_SCHEMA:
        tables.update(_FIT_AP_SEGMENT_PERIOD_TABLE_FIELDS)
    if schema == MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA:
        tables.update(_MANAGEMENT_ADDRESS_PERIOD_FIELDS)
    if schema >= FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA:
        tables.update(_FIT_AP_POINT_METADATA_FIELDS)
        if schema >= FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA:
            tables["fit_ap_point_metadata"] += ("station_org_id",)
        if schema >= FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA:
            tables["fit_ap_point_metadata"] += ("direction",)
    if has_independent_extensions:
        extensions = (
            _RAIL_TABLE_FIELDS, _SITE_PROFILE_TABLE_FIELDS, _COLLECTION_TABLE_FIELDS,
            _DEVICE_METADATA_TABLE_FIELDS, _ORG_RETIREMENT_TABLE_FIELDS, _UNATTENDED_PLAN_TABLE_FIELDS,
            _UNATTENDED_MESH_TABLE_FIELDS, _DEVICE_ENGINEERING_TABLE_FIELDS,
            _DEVICE_ENGINEERING_REASON_TABLE_FIELDS, _VEHICLE_ASSIGNMENT_TABLE_FIELDS,
        )
        if schema >= AC_UNATTENDED_SNAPSHOT_SCHEMA:
            extensions += (_DEVICE_REPLACEMENT_TABLE_FIELDS,)
        if schema >= FIT_AP_ASSIGNMENT_SNAPSHOT_SCHEMA:
            extensions += (_UNATTENDED_AC_TABLE_FIELDS,)
        if schema >= SWITCH_UNATTENDED_SNAPSHOT_SCHEMA:
            extensions += (_FIT_AP_ASSIGNMENT_TABLE_FIELDS,)
        if schema >= FIT_AP_SEGMENT_PERIOD_SNAPSHOT_SCHEMA:
            extensions += (_UNATTENDED_SWITCH_TABLE_FIELDS,)
        if schema >= MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA:
            extensions += (_FIT_AP_SEGMENT_PERIOD_TABLE_FIELDS,)
        if schema >= FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA:
            extensions += (_MANAGEMENT_ADDRESS_PERIOD_FIELDS,)
        for extension in extensions:
            present = set(extension) & records.keys()
            if present and present != set(extension):
                raise ValueError("Static snapshot contains an incomplete extension")
            if present:
                tables.update(extension)
    elif engineering_schema:
        if not set(_DEVICE_ENGINEERING_TABLE_FIELDS).issubset(records):
            raise ValueError("schema-8 Static snapshot lacks device engineering attributes")
        extensions = (
            _RAIL_TABLE_FIELDS, _SITE_PROFILE_TABLE_FIELDS, _COLLECTION_TABLE_FIELDS,
            _DEVICE_METADATA_TABLE_FIELDS, _ORG_RETIREMENT_TABLE_FIELDS, _UNATTENDED_PLAN_TABLE_FIELDS,
            _DEVICE_ENGINEERING_TABLE_FIELDS,
        )
        for extension in extensions:
            present = set(extension) & set(records)
            if present and present != set(extension):
                raise ValueError("Static snapshot contains an incomplete schema-8 extension")
            if present:
                tables.update(extension)
    elif schema >= _RAIL_SCHEMA:
        tables.update(_RAIL_TABLE_FIELDS)
    if not has_independent_extensions and not engineering_schema and schema >= _SITE_PROFILE_SCHEMA:
        tables.update(_SITE_PROFILE_TABLE_FIELDS)
    if not has_independent_extensions and not engineering_schema and schema >= _COLLECTION_SCHEMA:
        tables.update(_COLLECTION_TABLE_FIELDS)
    # Schema 7 adds an independent optional extension to complete schema 4.
    # Older schema 5/6 feature sets stay exact; a schema-7 producer preserves
    # previously installed metadata/retirement tables without inventing them.
    if schema in (_DEVICE_METADATA_SCHEMA,_ORGANIZATION_RETIREMENT_SCHEMA) or schema in (_UNATTENDED_PLAN_SCHEMA,_VEHICLE_ASSIGNMENT_SCHEMA,_MESH_UNATTENDED_SCHEMA,_DEVICE_ENGINEERING_REASON_SCHEMA) and "device_metadata" in records:
        tables.update(_DEVICE_METADATA_TABLE_FIELDS)
    if schema==_ORGANIZATION_RETIREMENT_SCHEMA or schema in (_UNATTENDED_PLAN_SCHEMA,_VEHICLE_ASSIGNMENT_SCHEMA,_MESH_UNATTENDED_SCHEMA,_DEVICE_ENGINEERING_REASON_SCHEMA) and "organization_retirements" in records:
        if "device_metadata" not in tables:
            raise ValueError("organization retirement requires device metadata schema")
        tables.update(_ORG_RETIREMENT_TABLE_FIELDS)
    if schema==_UNATTENDED_PLAN_SCHEMA or schema in (_VEHICLE_ASSIGNMENT_SCHEMA,_MESH_UNATTENDED_SCHEMA,_DEVICE_ENGINEERING_REASON_SCHEMA) and "unattended_plan_options" in records:
        tables.update(_UNATTENDED_PLAN_TABLE_FIELDS)
    if mesh_schema and "unattended_plan_options" in records:tables.update(_UNATTENDED_MESH_TABLE_FIELDS)
    if engineering_schema:
        tables.update(_DEVICE_ENGINEERING_TABLE_FIELDS)
    if schema == _DEVICE_ENGINEERING_REASON_SCHEMA and "device_engineering_reasons" in records:
        tables.update(_DEVICE_ENGINEERING_REASON_TABLE_FIELDS)
    if assignment_schema:
        tables.update(_VEHICLE_ASSIGNMENT_TABLE_FIELDS)
    if has_independent_extensions:
        dependencies = {
            "site_profile": "rail_segments", "syslog_settings": "site_profile",
            "device_metadata": "syslog_settings", "organization_retirements": "device_metadata",
            "unattended_plan_options": "syslog_settings", "unattended_plan_mesh_targets": "unattended_plan_options",
            "unattended_plan_ac_targets": "unattended_plan_options",
            "unattended_plan_switch_targets": "unattended_plan_options",
            "device_engineering_reasons": "device_engineering_attributes",
            "vehicle_device_address_assignments": "vehicles",
            "fit_ap_segment_assignment_periods": "fit_ap_segments",
        }
        if any(table in tables and required not in tables for table, required in dependencies.items()):
            raise ValueError("Static snapshot extension dependency is missing")
    if vehicle_operating_scope:
        if not {"vehicles", "rail_segments"} <= tables.keys():
            raise ValueError("vehicle operating scope requires vehicle and rail references")
        tables.update(VEHICLE_OPERATING_SCOPE_FIELDS)
    if device_organization_periods:
        tables["device_organization_periods"] = DEVICE_ORGANIZATION_PERIOD_FIELDS
    if fit_ap_controller_history:
        tables["fit_ap_controller_transitions"] = FIT_AP_CONTROLLER_TRANSITION_FIELDS
    if fit_ap_mac_periods:
        tables["fit_ap_mac_periods"] = FIT_AP_MAC_PERIOD_FIELDS
    if dedicated_plan:
        if "unattended_plan_options" not in tables:
            raise ValueError("dedicated unattended targets require the saved plan extension")
        tables[DEDICATED_PLAN_TABLE] = DEDICATED_PLAN_FIELDS
    if plan_generation:
        if "unattended_plan_options" not in tables:
            raise ValueError("unattended plan generation requires the saved plan extension")
        tables[PLAN_GENERATION_TABLE] = _PLAN_GENERATION_FIELDS
    if management_address_role_swaps:
        tables[MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE] = MANAGEMENT_ADDRESS_ROLE_SWAP_FIELDS
    if mr_radio_plan:
        if "unattended_plan_options" not in tables:
            raise ValueError("MR radio targets require the saved plan extension")
        tables[MR_RADIO_PLAN_TABLE] = ("position", *MR_RADIO_TARGET_FIELDS)
    if set(records) != set(tables):
        raise ValueError("Static snapshot must contain exactly the tables approved for its version")
    parsed: dict[str, tuple[dict[str, object], ...]] = {}
    total = 0
    for table, fields in tables.items():
        rows = records[table]
        if type(rows) is not list:
            raise ValueError(f"{table} records must be an array")
        if table in VEHICLE_OPERATING_SCOPE_FIELDS and len(rows) > MAX_VEHICLE_OPERATING_REFERENCES:
            raise ValueError("vehicle operating scope exceeds its reference limit")
        if table == DEDICATED_PLAN_TABLE and len(rows) > DEDICATED_TARGET_LIMIT:
            raise ValueError("dedicated unattended plan exceeds its target limit")
        if table == MR_RADIO_PLAN_TABLE and len(rows) > 1:
            raise ValueError("unattended MR radio plan exceeds its target limit")
        total += len(rows)
        if total > MAX_SNAPSHOT_ROWS:
            raise ValueError("Static snapshot exceeds its total record limit")
        items: list[dict[str, object]] = []
        previous: tuple = ()
        for index, raw_row in enumerate(rows):
            row = _keys(raw_row, set(fields), f"{table}[{index}]")
            item = _parse_row(table, row)
            key = ((item["operation"],item["position"]) if table in {"unattended_plan_targets", DEDICATED_PLAN_TABLE}
                   else (item["position"],) if table in {"unattended_plan_mesh_targets", "unattended_plan_ac_targets", "unattended_plan_switch_targets", MR_RADIO_PLAN_TABLE}
                   else (require_id(item["fit_ap_id"]), require_id(item["segment_id"]))
                   if table == "fit_ap_segments" else tuple(item[field] for field in fields)
                   if table in VEHICLE_OPERATING_SCOPE_FIELDS else (require_id(item[_TABLE_ID_FIELD[table]]),))
            if key <= previous:
                raise ValueError(f"{table} IDs must be unique and ascending")
            previous = key
            items.append(item)
        parsed[table] = tuple(items)
    return parsed


def _validate_fit_ap_controller_history(records, devices):
    transitions = records["fit_ap_controller_transitions"]
    if not transitions:
        raise ValueError("FIT-AP controller history requires a witnessed transition")
    current = {row["fit_ap_id"]: row["ac_id"] for row in records["fit_ap_ac"]}
    periods = {row["fit_ap_id"]: row["assignment_period"] for row in records.get("fit_ap_assignment_periods", ())}
    latest = {}
    for row in transitions:
        ap, previous, ac, period = (row[key] for key in ("fit_ap_id", "previous_ac_id", "ac_id", "assignment_period"))
        if (ap not in current or devices.get(ac, {}).get("kind") != "ac" or previous == ac
                or (period == 0) != (previous is None)
                or previous is not None and devices.get(previous, {}).get("kind") != "ac"):
            raise ValueError("FIT-AP controller transition has incompatible device identities")
        prior = latest.get(ap)
        if prior and (period != prior["assignment_period"] + 1 or previous != prior["ac_id"]
                      or row["effective_from_ns"] <= prior["effective_from_ns"]):
            raise ValueError("FIT-AP controller transition history does not follow the witnessed assignment")
        latest[ap] = row
    if any((row["ac_id"], row["assignment_period"]) != (current[ap], periods.get(ap, 0)) for ap, row in latest.items()):
        raise ValueError("FIT-AP controller transition history differs from the current assignment")


def _validate_fit_ap_mac_periods(records, devices):
    periods = records["fit_ap_mac_periods"]
    if not periods:
        raise ValueError("FIT-AP MAC history requires verified evidence")
    current = {row["fit_ap_id"]: row["ac_id"] for row in records["fit_ap_ac"]}
    generations = {row["fit_ap_id"]: row["assignment_period"] for row in records.get("fit_ap_assignment_periods", ())}
    starts, ends = {}, {}
    for row in records.get("fit_ap_controller_transitions", ()):
        ap, ac, previous, generation, start = (row[field] for field in (
            "fit_ap_id", "ac_id", "previous_ac_id", "assignment_period", "effective_from_ns",
        ))
        starts[(ap, ac, generation)] = start
        if previous is not None:
            ends[(ap, previous, generation - 1)] = start
    latest_end = {}
    for row in sorted(periods, key=lambda period: period["effective_from_ns"]):
        ap, ac, generation, start, end = (row[field] for field in (
            "fit_ap_id", "ac_id", "assignment_period", "effective_from_ns", "effective_until_ns",
        ))
        key = (ap, ac, generation)
        opened, closed = starts.get(key), ends.get(key)
        is_current = current.get(ap) == ac and generations.get(ap, 0) == generation
        if ((not is_current and closed is None)
                or (opened is None and start != row["recorded_at_ns"])
                or (opened is not None and start < opened)
                or (closed is not None and (end is None or end > closed))
                or (end is None and (devices[ap]["retired"] or devices[ac]["retired"]))):
            raise ValueError("FIT-AP MAC evidence exceeds the verified controller assignment")
        for identity in (ap, row["mac"]):
            if identity in latest_end and (latest_end[identity] is None or latest_end[identity] > start):
                raise ValueError("FIT-AP physical MAC evidence overlaps existing evidence")
            latest_end[identity] = end


def _validate_device_organization_periods(periods, devices, organizations):
    if not periods:
        raise ValueError("device organization periods require recorded placement")
    ends = {}
    ancestors = {}
    for row in sorted(periods, key=lambda value: (
        value["device_id"], value["station_org_id"], value["effective_from_ns"],
    )):
        device_id, station_id = key = row["device_id"], row["station_org_id"]
        org_id, opened, closed = row["org_id"], row["effective_from_ns"], row["effective_until_ns"]
        if (device_id not in devices or org_id not in organizations or station_id not in organizations
                or organizations[station_id]["kind"] != "station"):
            raise ValueError("device organization period requires exact device and station references")
        if key in ends and (ends[key] is None or ends[key] > opened):
            raise ValueError("device organization periods overlap")
        ends[key] = closed
        if closed is None:
            device = devices[device_id]
            if device["org_id"] != org_id or device["kind"] == "fit_ap" or device["retired"]:
                raise ValueError("device organization period differs from current placement")
            if org_id not in ancestors:
                lineage = set()
                node = org_id
                while node is not None:
                    lineage.add(node)
                    node = organizations[node]["parent_org_id"]
                ancestors[org_id] = lineage
            if station_id not in ancestors[org_id]:
                raise ValueError("device organization period differs from current station placement")


def _validate_management_address_role_swaps(swaps, addresses, periods, devices):
    if not swaps:
        raise ValueError("management address role swap history requires a recorded swap")
    roles = {}
    timeline = {}
    affected_devices = set()
    for event in reversed(swaps):
        device, stamp = event["device_id"], event["changed_at_ns"]
        primary, backup = event["primary_address_id"], event["backup_address_id"]
        if (primary == backup or devices.get(device, {}).get("kind") not in {"switch", "ac", "mr", "other"}
                or addresses.get(primary, {}).get("address") == addresses.get(backup, {}).get("address")):
            raise ValueError("management address swap requires two addresses of one supported device")
        affected_devices.add(device)
        for address, before, after in ((primary, "PRIMARY", "BACKUP"), (backup, "BACKUP", "PRIMARY")):
            row = addresses.get(address, {})
            period = periods.get(address, {})
            opened, closed = period.get("opened_at_ns"), period.get("closed_at_ns")
            if (row.get("device_id") != device or roles.get(address, row.get("role")) != after
                    or opened is not None and opened >= stamp or closed is not None and closed <= stamp):
                raise ValueError("management address swap conflicts with the exact role or address lifetime")
            timeline.setdefault(address, []).append((stamp, before))
            roles[address] = before
    active_counts = {}
    for address_id, row in addresses.items():
        if row["device_id"] in affected_devices and periods.get(address_id, {}).get("closed_at_ns") is None:
            key = (row["device_id"], row["role"])
            active_counts[key] = active_counts.get(key, 0) + 1
    if any(active_counts.get((device, role)) != 1 for device in affected_devices for role in _ADDRESS_ROLES):
        raise ValueError("swapped management address roles require one active address for each role")
    for events in timeline.values():
        events.reverse()
    return timeline


def _association_role_at(addresses, role_timeline, address_id, stamp_ns):
    events = role_timeline.get(address_id, ())
    following = bisect_right(events, stamp_ns, key=lambda entry: entry[0])
    return events[following][1] if following < len(events) else addresses[address_id]["role"]


def _vehicle_assignment_role_matches(assignment, addresses, role_timeline):
    address_id = assignment["address_id"]
    events = role_timeline.get(address_id, ())
    if not events:
        return addresses[address_id]["role"] == assignment["role"]
    # Static role events retain nanoseconds. The MR assignment wire format is
    # millisecond-only, so a boundary millisecond can hold both exact roles.
    start = history_epoch_millis(assignment["effective_from"]) * 1_000_000 + 999_999
    if _association_role_at(addresses, role_timeline, address_id, start) != assignment["role"]:
        return False
    following = bisect_right(events, start, key=lambda entry: entry[0])
    if following == len(events):
        return True
    end = assignment["effective_until"]
    return end is not None and history_epoch_millis(end) <= (events[following][0] + 999_999) // 1_000_000


def _validate_management_address_periods(periods, addresses, role_timeline) -> None:
    if not periods:
        raise ValueError("management address periods require a recorded change")
    by_id = {row["address_id"]: row for row in periods}
    pairs = set()
    opened_ids = set()
    successors = set()
    closed_ids = set()
    for row in periods:
        address_id = row["address_id"]
        address = addresses.get(address_id)
        if address is None:
            raise ValueError("management address period requires an existing address")
        pairs.add((address["device_id"], address["role"]))
        opened, closed, successor = row["opened_at_ns"], row["closed_at_ns"], row["successor_address_id"]
        if opened is not None:
            opened_ids.add(address_id)
        if closed is None:
            if opened is None or successor is not None:
                raise ValueError("open management address period requires a start and no successor")
            continue
        if (opened is not None and opened >= closed
                or successor is None or successor <= address_id or successor in successors
                or addresses.get(successor, {}).get("device_id") != address["device_id"] or successor not in by_id
                or _association_role_at(addresses, role_timeline, successor, closed) != address["role"]
                or by_id[successor]["opened_at_ns"] != closed):
            raise ValueError("closed management address period requires its exact successor")
        successors.add(successor)
        closed_ids.add(address_id)
    if successors != opened_ids:
        raise ValueError("management address start requires a preceding recorded change")
    active_pairs = [(row["device_id"], row["role"]) for address_id, row in addresses.items()
                    if (row["device_id"], row["role"]) in pairs and address_id not in closed_ids]
    if set(active_pairs) != pairs or len(active_pairs) != len(pairs):
        raise ValueError("changed management address role requires one active address")


def _validate_device_replacements(records, devices):
    successors = set()
    fit_ap_replacements = []
    for row in records.get("device_replacements", ()):
        old, new = row["old_device_id"], row["new_device_id"]
        if old >= new or old not in devices or not devices[old]["retired"] or new not in devices or new in successors:
            raise ValueError("device replacement requires unique exact retired and new V2 device identities")
        successors.add(new)
        if "fit_ap" in (devices[old]["kind"], devices[new]["kind"]):
            if devices[old]["kind"] != devices[new]["kind"]:
                raise ValueError("FIT-AP replacement requires two FIT-AP device identities")
            fit_ap_replacements.append((old, new))
    if not fit_ap_replacements:
        return

    involved = {device for edge in fit_ap_replacements for device in edge}
    closed_addresses = {row["address_id"] for row in records.get("management_address_periods", ())
                        if row["closed_at_ns"] is not None}
    devices_with_primary = set()
    for row in records["management_addresses"]:
        device = row["device_id"]
        if device in involved and row["role"] == "PRIMARY" and row["address_id"] not in closed_addresses:
            if device in devices_with_primary:
                raise ValueError("FIT-AP replacement requires one terminal primary address per device")
            devices_with_primary.add(device)
    if devices_with_primary != involved:
        raise ValueError("FIT-AP replacement requires one terminal primary address per device")

    initial_assignment = {row["fit_ap_id"]: row for row in records.get("fit_ap_controller_transitions", ())
                          if row["fit_ap_id"] in involved and row["assignment_period"] == 0}
    initial_mac = {}
    terminal_mac = {}
    for row in records.get("fit_ap_mac_periods", ()):
        device, stamp = row["fit_ap_id"], row["effective_from_ns"]
        if device in involved:
            if device not in terminal_mac or stamp > terminal_mac[device]["effective_from_ns"]:
                terminal_mac[device] = row
            # Later additions can record historical intervals. The original row
            # is identified by allocation order rather than backdated time.
            if row["assignment_period"] == 0 and (
                device not in initial_mac or row["period_id"] < initial_mac[device]["period_id"]
            ):
                initial_mac[device] = row
    current_controller = {row["fit_ap_id"]: row["ac_id"] for row in records["fit_ap_ac"]}
    current_assignment = {row["fit_ap_id"]: row["assignment_period"] for row in records.get("fit_ap_assignment_periods", ())}
    for old, new in fit_ap_replacements:
        archived, installed, opening = terminal_mac.get(old), initial_mac.get(new), initial_assignment.get(new)
        if archived is None or installed is None or opening is None:
            raise ValueError("FIT-AP replacement requires the predecessor and successor controller and MAC evidence")
        end = archived["effective_until_ns"]
        if (archived["vendor"] != "H3C" or installed["vendor"] != "H3C" or archived["mac"] == installed["mac"]
                or archived["assignment_period"] != current_assignment.get(old, 0)
                or archived["ac_id"] != current_controller.get(old) or archived["ac_id"] != opening["ac_id"]
                or end is None or end != archived["closed_at_ns"] or end >= opening["effective_from_ns"]):
            raise ValueError("FIT-AP replacement requires distinct physical evidence across the same installation")


def _validate_relationships(records: dict[str, tuple[dict[str, object], ...]], site_id: int) -> None:
    organizations = {row["org_id"]: row for row in records["organizations"]}
    parents: dict[int, int | None] = {}
    for row in records["organizations"]:
        org_id = row["org_id"]
        parent = row["parent_org_id"]
        if type(org_id) is not int or (parent is not None and type(parent) is not int):
            raise ValueError("organization relationship was not normalized")
        if parent is not None and parent not in organizations:
            raise ValueError("organization parent foreign key is missing")
        parents[org_id] = parent
    validated: set[int] = set()
    for start in parents:
        chain: set[int] = set()
        current: int | None = start
        while current is not None and current not in validated:
            if current in chain:
                raise ValueError("organization hierarchy contains a cycle")
            chain.add(current)
            current = parents[current]
        validated.update(chain)

    retired_orgs = {row["org_id"] for row in records.get("organization_retirements",())}
    for org in retired_orgs:
        row = organizations.get(org)
        if row is None or row["kind"] == "line" or row["parent_org_id"] is None:
            raise ValueError("retired organization must retain exact non-root entity")
    if any(parent in retired_orgs for parent in parents.values()):
        raise ValueError("retired organization retains a child reference")
    if any(row["org_id"] in retired_orgs for row in records["devices"]):
        raise ValueError("retired organization retains a device reference")
    if any(row["from_org_id"] in retired_orgs or row["to_org_id"] in retired_orgs for row in records.get("rail_segments",())):
        raise ValueError("retired organization retains a rail endpoint reference")
    if any(row["home_org_id"] in retired_orgs for row in records.get("vehicles",())):
        raise ValueError("retired organization retains a vehicle reference")
    if any(row["line_org_id"] in retired_orgs for row in records.get("site_profile",())):
        raise ValueError("retired organization retains a site profile reference")
    devices = {row["device_id"]: row for row in records["devices"]}
    for row in records["devices"]:
        org_id = row["org_id"]
        if org_id is not None and org_id not in organizations:
            raise ValueError("device organization foreign key is missing")

    if any(row["device_id"] not in devices for row in records.get("device_metadata",())):
        raise ValueError("device metadata requires exact existing V2 device identity")
    if any(row["device_id"] not in devices for row in records.get("device_engineering_attributes",())):
        raise ValueError("device engineering attributes require exact existing V2 device identity")
    if "fit_ap_point_metadata" in records:
        points = records["fit_ap_point_metadata"]
        if not points or any(devices.get(row["fit_ap_id"], {}).get("kind") != "fit_ap" for row in points):
            raise ValueError("point metadata requires exact existing V2 FIT-AP identity")
        for row in points:
            station = row.get("station_org_id")
            if station is not None and (station in retired_orgs or organizations.get(station, {}).get("kind") != "station"):
                raise ValueError("FIT-AP station override requires an active registered station")

    address_keys: dict[tuple[object, object, object], list[int]] = {}
    for row in records["management_addresses"]:
        device_id = row["device_id"]
        if device_id not in devices:
            raise ValueError("management address device foreign key is missing")
        key = (device_id, row["role"], row["address"])
        address_keys.setdefault(key, []).append(row["address_id"])

    addresses = {row["address_id"]: row for row in records["management_addresses"]}
    periods = records.get("management_address_periods", ())
    role_timeline = _validate_management_address_role_swaps(
        records[MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE], addresses, {row["address_id"]: row for row in periods}, devices,
    ) if MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE in records else {}
    if "management_address_periods" in records:
        _validate_management_address_periods(periods, addresses, role_timeline)
    period_ids = {row["address_id"] for row in periods}
    for address_ids in address_keys.values():
        if len(address_ids) < 2:
            continue
        if any(address_id not in period_ids for address_id in address_ids):
            raise ValueError("reused management address requires an exact period for every generation")
        intervals = sorted(
            [
                next(row for row in periods if row["address_id"] == address_id)
                for address_id in address_ids
            ],
            key=lambda period: (period["opened_at_ns"] is not None, period["opened_at_ns"] or 0),
        )
        previous_closed = None
        for index, period in enumerate(intervals):
            opened, closed = period["opened_at_ns"], period["closed_at_ns"]
            if index and previous_closed is None:
                raise ValueError("reused management address periods overlap")
            if index and (opened is None or opened < previous_closed):
                raise ValueError("reused management address periods overlap")
            previous_closed = closed

    port_keys: set[tuple[object, object]] = set()
    for row in records["ports"]:
        device_id = row["device_id"]
        if device_id not in devices:
            raise ValueError("port device foreign key is missing")
        key = (device_id, row["name"])
        if key in port_keys:
            raise ValueError("duplicate device port")
        port_keys.add(key)

    for row in records["fit_ap_ac"]:
        fit_ap_id = row["fit_ap_id"]
        ac_id = row["ac_id"]
        if fit_ap_id not in devices or ac_id not in devices:
            raise ValueError("FIT-AP relationship foreign key is missing")
        if fit_ap_id == ac_id:
            raise ValueError("FIT-AP relationship cannot self-attach")
        if devices[fit_ap_id]["kind"] != "fit_ap" or devices[ac_id]["kind"] != "ac":
            raise ValueError("FIT-AP relationship has incompatible device kinds")
    if "fit_ap_assignment_periods" in records:
        periods = records["fit_ap_assignment_periods"]
        assigned_aps = {row["fit_ap_id"] for row in records["fit_ap_ac"]}
        if not periods or any(row["fit_ap_id"] not in assigned_aps for row in periods):
            raise ValueError("FIT-AP assignment period requires an existing controller relationship")
    if "fit_ap_controller_transitions" in records:
        _validate_fit_ap_controller_history(records, devices)
    if "fit_ap_mac_periods" in records:
        _validate_fit_ap_mac_periods(records, devices)
    _validate_device_replacements(records, devices)

    segment_ids = set()
    segment_keys = set()
    for row in records.get("rail_segments", ()):
        start, end, direction = row["from_org_id"], row["to_org_id"], row["direction"]
        if start == end or any(
            value not in organizations or organizations[value]["kind"] != "station"
            for value in (start, end)
        ):
            raise ValueError("rail segment requires two distinct station endpoints")
        if direction != direction.strip() or not direction.strip() or "\0" in direction:
            raise ValueError("rail segment requires a valid explicit direction")
        key = (start, end, direction)
        if key in segment_keys:
            raise ValueError("duplicate directed rail segment")
        segment_keys.add(key)
        segment_ids.add(row["segment_id"])
    for row in records.get("fit_ap_segments", ()):
        ap_id = row["fit_ap_id"]
        if ap_id not in devices or devices[ap_id]["kind"] != "fit_ap" or row["segment_id"] not in segment_ids:
            raise ValueError("FIT-AP segment relationship requires a FIT-AP and a known segment")
    if "device_organization_periods" in records:
        _validate_device_organization_periods(records["device_organization_periods"], devices, organizations)
    if "fit_ap_segment_assignment_periods" in records:
        periods = records["fit_ap_segment_assignment_periods"]
        if not periods:
            raise ValueError("FIT-AP segment period extension requires recorded evidence")
        last_end = {}
        for period in sorted(periods, key=lambda row: (row["fit_ap_id"], row["segment_id"], row["effective_from"])):
            ap_id, segment_id = pair = (period["fit_ap_id"], period["segment_id"])
            if ap_id not in devices or devices[ap_id]["kind"] != "fit_ap" or segment_id not in segment_ids:
                raise ValueError("FIT-AP segment period requires a FIT-AP and a known segment")
            if pair in last_end and (last_end[pair] is None or last_end[pair] > period["effective_from"]):
                raise ValueError("FIT-AP segment periods overlap")
            last_end[pair] = period["effective_until"]
        current = {(row["fit_ap_id"], row["segment_id"]) for row in records["fit_ap_segments"]}
        if any((end is None) != (pair in current) for pair, end in last_end.items()):
            raise ValueError("FIT-AP segment periods differ from current placement")

    if "site_profile" in records:
        profiles = records["site_profile"]
        if len(profiles) != 1 or profiles[0]["site_id"] != site_id:
            raise ValueError("site profile must contain exactly its own site identity")
        profile = profiles[0]
        line = organizations.get(profile["line_org_id"])
        if line is None or line["kind"] != "line":
            raise ValueError("site profile must identify a line organization")
        display_name = profile["display_name"]
        if not display_name.strip() or display_name != display_name.strip() or "\0" in display_name:
            raise ValueError("invalid site profile name")
        fleet_codes = set()
        for row in records["vehicles"]:
            code, home_id = row["fleet_code"], row["home_org_id"]
            if not code.strip() or code != code.strip() or "\0" in code or code in fleet_codes:
                raise ValueError("vehicle fleet code is invalid or duplicated")
            fleet_codes.add(code)
            if home_id is not None:
                home = organizations.get(home_id)
                if home is None or home["kind"] not in ("depot", "parking_yard"):
                    raise ValueError("vehicle home must be a depot or a parking yard")


    if "syslog_settings" in records:
        settings = records["syslog_settings"]
        if len(settings) != 1 or settings[0]["site_id"] != site_id:
            raise ValueError("Syslog settings must contain exactly their own site identity")

    if PLAN_GENERATION_TABLE in records:
        generations = records[PLAN_GENERATION_TABLE]
        if len(generations) != 1 or generations[0]["site_id"] != site_id or generations[0]["generation"] <= 1:
            raise ValueError("saved unattended plan generation is inconsistent")

    if "unattended_plan_options" in records:
        options,targets=records["unattended_plan_options"],records["unattended_plan_targets"]
        mesh_targets = records.get("unattended_plan_mesh_targets", ())
        ac_targets = records.get("unattended_plan_ac_targets", ())
        switch_targets = records.get("unattended_plan_switch_targets", ())
        dedicated_targets = dedicated_plan_targets(records.get(DEDICATED_PLAN_TABLE, ()))
        radio_targets = records.get(MR_RADIO_PLAN_TABLE, ())
        if not options:
            if targets or mesh_targets or ac_targets or switch_targets or dedicated_targets or radio_targets:
                raise ValueError("unattended plan targets require saved options")
        elif len(options)!=1 or options[0]["site_id"]!=site_id:
            raise ValueError("unattended plan site scope differs")
        else:
            plan={**options[0],"quick_ping":[],"heartbeat":[],"mr_mesh_link":[]}
            addresses_by_id={row["address_id"]:row for row in records["management_addresses"]}
            for target in targets:
                group=plan[target["operation"].lower()]
                if target["position"]!=len(group):
                    raise ValueError("unattended plan target positions are not continuous")
                device,address=target["device_id"],addresses_by_id.get(target["address_id"])
                if device not in devices or address is None or address["device_id"]!=device:
                    raise ValueError("unattended plan device/address binding differs")
                group.append({"device_id":device,"address_id":target["address_id"]})
            mesh_devices=set()
            for target in mesh_targets:
                if target["position"]!=len(plan["mr_mesh_link"]):raise ValueError("unattended MR Mesh target positions are not continuous")
                device,address=target["device_id"],addresses_by_id.get(target["address_id"])
                if device not in devices or devices[device]["kind"]!="mr" or address is None or address["device_id"]!=device or device in mesh_devices:
                    raise ValueError("unattended MR Mesh device/address binding differs")
                mesh_devices.add(device)
                plan["mr_mesh_link"].append({"device_id":device,"address_id":target["address_id"]})
            if ac_targets:
                selected = []
                for target in ac_targets:
                    device = target["device_id"]
                    address = addresses_by_id.get(target["address_id"])
                    if (target["position"] != len(selected) or device not in devices or devices[device]["kind"] != "ac"
                            or address is None or address["device_id"] != device):
                        raise ValueError("unattended AC device/address binding differs")
                    selected.append({key: target[key] for key in ("device_id", "address_id", "role", "address")})
                plan[AC_PLAN_FIELD] = selected
            if switch_targets:
                selected = []
                for target in switch_targets:
                    if target["position"] != len(selected):
                        raise ValueError("unattended switch target positions are not continuous")
                    address = addresses_by_id.get(target["address_id"])
                    if address is None or address["device_id"] != target["device_id"]:
                        raise ValueError("unattended switch device/address binding differs")
                    selected.append({key: value for key, value in target.items() if key != "position"})
                plan[SWITCH_PLAN_FIELD] = selected
            plan.update(dedicated_targets)
            if radio_targets:
                plan[MR_RADIO_PLAN_FIELD] = [{key: row[key] for key in MR_RADIO_TARGET_FIELDS} for row in radio_targets]
            for source, kind in ((OPTICAL_PLAN_FIELD, "fit_ap"), (AC_MESH_PLAN_FIELD, "ac"), (MR_RADIO_PLAN_FIELD, "mr")):
                for target in plan.get(source, ()):
                    references = [(target["device_id"], target["address_id"], kind)]
                    if source == OPTICAL_PLAN_FIELD:
                        references.append((target["ac_id"], target["ac_address_id"], "ac"))
                    if any(devices.get(device, {}).get("kind") != device_kind or
                           addresses_by_id.get(address, {}).get("device_id") != device
                           for device, address, device_kind in references):
                        raise ValueError("dedicated unattended plan device/address binding differs")
            # A later retirement is visible as unavailable at runtime, never
            # an implicit reassignment or a reason to discard a saved target.
            validate_unattended_plan(plan)

    if "vehicle_operating_stations" in records:
        vehicles = {row["vehicle_id"] for row in records["vehicles"]}
        if any(row["vehicle_id"] not in vehicles or row["station_org_id"] in retired_orgs
               or organizations.get(row["station_org_id"], {}).get("kind") != "station"
               for row in records["vehicle_operating_stations"]):
            raise ValueError("vehicle operating station must reference an existing vehicle and active station")
        if any(row["vehicle_id"] not in vehicles or row["segment_id"] not in segment_ids
               for row in records["vehicle_operating_segments"]):
            raise ValueError("vehicle operating segment must reference an existing vehicle and segment")

    if "vehicle_device_address_assignments" in records:
        vehicles = {row["vehicle_id"] for row in records.get("vehicles", ())}
        assignments = records["vehicle_device_address_assignments"]
        previous_by_id = 0
        for assignment in assignments:
            address = addresses.get(assignment["address_id"])
            if (assignment["assignment_id"] <= previous_by_id or assignment["vehicle_id"] not in vehicles
                    or address is None or address["device_id"] != assignment["device_id"]
                    or not _vehicle_assignment_role_matches(assignment, addresses, role_timeline)
                    or devices[assignment["device_id"]]["kind"] != "mr"):
                raise ValueError("vehicle assignment must reference an exact V2 MR address and vehicle")
            previous_by_id = assignment["assignment_id"]
        ranges = sorted(assignments, key=lambda row: (row["device_id"], row["address_id"], row["role"], row["effective_from"]))
        active_key = None
        latest_end = None
        for assignment in ranges:
            key = (assignment["device_id"],assignment["address_id"],assignment["role"])
            start = assignment["effective_from"]
            end = assignment["effective_until"] or "9999-12-31T23:59:59.999Z"
            if key == active_key and start < latest_end:
                raise ValueError("vehicle assignment effective intervals overlap")
            if key != active_key:
                active_key, latest_end = key, end
            elif end > latest_end:
                latest_end = end


def preflight_static_snapshot(raw: bytes, *, expected_site_id: int) -> StaticSnapshotPreflight:
    """Parse and validate one canonical producer payload without side effects."""
    expected_site_id = require_id(expected_site_id)
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_SNAPSHOT_BYTES:
        raise ValueError("Static snapshot bytes are outside the supported limit")
    try:
        body = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_float=_reject_number,
            parse_constant=_reject_number,
        )
        if _canonical_bytes(body) != raw:
            raise ValueError("Static snapshot must use canonical bytes")
    except (UnicodeDecodeError, UnicodeEncodeError, RecursionError, ValueError) as exc:
        raise ValueError("invalid Static snapshot bytes") from exc

    schema_value = body.get("schema") if type(body) is dict else None
    period_schema = schema_value == DEVICE_ORGANIZATION_PERIOD_SNAPSHOT_SCHEMA
    scope_schema = schema_value == VEHICLE_OPERATING_SCOPE_SNAPSHOT_SCHEMA
    controller_history_schema = schema_value == FIT_AP_CONTROLLER_HISTORY_SNAPSHOT_SCHEMA
    dedicated_plan_schema = schema_value == DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA
    mac_period_schema = schema_value == FIT_AP_MAC_PERIOD_SNAPSHOT_SCHEMA
    generation_schema = schema_value == PLAN_GENERATION_SNAPSHOT_SCHEMA
    role_swap_schema = schema_value == MANAGEMENT_ADDRESS_ROLE_SWAP_SNAPSHOT_SCHEMA
    mr_radio_plan_schema = schema_value == MR_RADIO_UNATTENDED_SNAPSHOT_SCHEMA
    has_generation_or_later_schema = generation_schema or role_swap_schema or mr_radio_plan_schema
    has_dedicated_or_later_schema = dedicated_plan_schema or mac_period_schema or has_generation_or_later_schema
    has_controller_or_later_schema = controller_history_schema or has_dedicated_or_later_schema
    has_period_or_later_schema = period_schema or has_controller_or_later_schema
    has_extended_schema = scope_schema or has_period_or_later_schema
    fields = {"kind", "schema", "site_id", "records"}
    if has_extended_schema:
        fields.add("base_schema")
    root = _keys(body, fields, "Static snapshot")
    base_schema = root["base_schema"] if has_extended_schema else root["schema"]
    if (
        root["kind"] != _KIND or type(root["schema"]) is not int
        or type(base_schema) is not int or base_schema not in (
            _SCHEMA, _RAIL_SCHEMA, _SITE_PROFILE_SCHEMA, _COLLECTION_SCHEMA, _DEVICE_METADATA_SCHEMA,
            _ORGANIZATION_RETIREMENT_SCHEMA, _UNATTENDED_PLAN_SCHEMA, _DEVICE_ENGINEERING_SCHEMA,
            _VEHICLE_ASSIGNMENT_SCHEMA, _MESH_UNATTENDED_SCHEMA, _DEVICE_ENGINEERING_REASON_SCHEMA,
            _DEVICE_REPLACEMENT_SCHEMA, AC_UNATTENDED_SNAPSHOT_SCHEMA, FIT_AP_ASSIGNMENT_SNAPSHOT_SCHEMA,
            SWITCH_UNATTENDED_SNAPSHOT_SCHEMA, FIT_AP_SEGMENT_PERIOD_SNAPSHOT_SCHEMA,
            MANAGEMENT_ADDRESS_PERIOD_SNAPSHOT_SCHEMA, FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA,
            FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA, FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA,
        )
    ):
        raise ValueError("unrecognized Static snapshot contract")
    site_id = _id(root["site_id"], "site_id")
    if site_id != expected_site_id:
        raise ValueError("Static snapshot belongs to a different site")
    if type(root["records"]) is not dict:
        raise ValueError("Static snapshot records must be an object")
    records = _parse_records(
        root["records"], base_schema,
        vehicle_operating_scope=scope_schema or (has_period_or_later_schema
                                                and bool(VEHICLE_OPERATING_SCOPE_FIELDS.keys() & root["records"].keys())),
        device_organization_periods=period_schema or (has_controller_or_later_schema
                                                      and "device_organization_periods" in root["records"]),
        fit_ap_controller_history=controller_history_schema or (has_dedicated_or_later_schema
                                                                and "fit_ap_controller_transitions" in root["records"]),
        dedicated_plan=dedicated_plan_schema or ((mac_period_schema or has_generation_or_later_schema)
                                                 and DEDICATED_PLAN_TABLE in root["records"]),
        fit_ap_mac_periods=mac_period_schema or (has_generation_or_later_schema and "fit_ap_mac_periods" in root["records"]),
        plan_generation=generation_schema or ((role_swap_schema or mr_radio_plan_schema) and PLAN_GENERATION_TABLE in root["records"]),
        management_address_role_swaps=role_swap_schema or (mr_radio_plan_schema and MANAGEMENT_ADDRESS_ROLE_SWAP_TABLE in root["records"]),
        mr_radio_plan=mr_radio_plan_schema,
    )
    _validate_relationships(records, site_id)
    return StaticSnapshotPreflight(site_id=site_id, records=records, schema=root["schema"], base_schema=base_schema)


validate_static_snapshot = preflight_static_snapshot

__all__ = [
    "MAX_SNAPSHOT_BYTES",
    "MAX_SNAPSHOT_ROWS",
    "StaticSnapshotPreflight",
    "preflight_static_snapshot",
    "validate_static_snapshot",
    "validate_syslog_snapshot_settings",
]
