"""Portable, credential-free integer unattended plan contract."""
from hashlib import sha256
from ipaddress import ip_address
import json

from netconsole.core.v2_integer_identity import require_id

OPERATIONS = ("HEARTBEAT", "MR_MESH_LINK", "QUICK_PING")
_PLAN_FIELDS={"site_id","syslog_enabled","period_seconds","quick_ping","heartbeat","mr_mesh_link"}
AC_PLAN_FIELD = "ac_fit_ap_resources"
SWITCH_PLAN_FIELD = "switch_targets"
OPTICAL_PLAN_FIELD = "fit_ap_optical_targets"
AC_MESH_PLAN_FIELD = "ac_mesh_link"
AC_MESH_WIRE_FIELD = "ac_mesh_targets"
MR_RADIO_PLAN_FIELD = "mr_radio_statistics"
MR_RADIO_WIRE_FIELD = "mr_radio_targets"
MR_RADIO_PLAN_TABLE = "unattended_plan_mr_radio_targets"
MR_RADIO_TARGET_FIELDS = ("device_id", "address_id", "role", "address", "radio")
DEDICATED_PLAN_TABLE = "unattended_plan_dedicated_targets"
OPTICAL_TARGET_LIMIT = 32
AC_MESH_TARGET_LIMIT = 2
DEDICATED_TARGET_LIMIT = OPTICAL_TARGET_LIMIT + AC_MESH_TARGET_LIMIT
OPTICAL_TARGET_IDS = ("device_id", "address_id", "ac_id", "ac_address_id")
OPTICAL_TARGET_FIELDS = (*OPTICAL_TARGET_IDS, "role", "address", "ac_address")
DEDICATED_PLAN_FIELDS = ("operation", "position", *OPTICAL_TARGET_FIELDS)
_OPTIONAL_SOURCES = {AC_PLAN_FIELD, SWITCH_PLAN_FIELD, OPTICAL_PLAN_FIELD, AC_MESH_PLAN_FIELD, MR_RADIO_PLAN_FIELD}
SWITCH_OPERATIONS = ("SWITCH_LLDP", "SWITCH_PORT_INVENTORY")


def is_combined_dedicated_plan(plan):
    optical = bool(plan.get(OPTICAL_PLAN_FIELD))
    ac_mesh = bool(plan.get(AC_MESH_PLAN_FIELD))
    return (optical or ac_mesh) and ((optical and ac_mesh) or any(plan.get(field) for field in (
        "quick_ping", "heartbeat", "mr_mesh_link", AC_PLAN_FIELD, SWITCH_PLAN_FIELD, "syslog_enabled",
    )))


def is_unattended_switch_ac_plan(plan):
    return (plan.get("period_seconds") is not None and bool(plan.get(SWITCH_PLAN_FIELD) and plan.get(AC_PLAN_FIELD))
            and not any(plan.get(field) for field in ("quick_ping", "heartbeat", "mr_mesh_link")))


def is_unattended_switch_syslog_plan(plan):
    return (plan.get("period_seconds") is not None and bool(plan.get(SWITCH_PLAN_FIELD) and plan.get("syslog_enabled"))
            and not any(plan.get(field) for field in ("quick_ping", "heartbeat"))
            and not (plan.get(AC_PLAN_FIELD) and plan.get("mr_mesh_link")))


def validate_unattended_ac_target(target):
    if type(target) is not dict or set(target) != {"device_id", "address_id", "role", "address"}:
        raise ValueError("unattended AC requires an exact management endpoint")
    role, address = target["role"], target["address"]
    if (role not in ("PRIMARY", "BACKUP") or type(address) is not str or len(address) > 45
            or "%" in address or str(ip_address(address)) != address):
        raise ValueError("unattended AC requires a canonical management endpoint")
    return {"device_id": require_id(target["device_id"]), "address_id": require_id(target["address_id"]),
            "role": role, "address": address}


def validate_unattended_switch_operations(targets):
    by_device = {}
    operations = set()
    if len(targets) > 4:
        raise ValueError("select at most two devices and four switch operations")
    for operation, device_id, address_id in targets:
        if (operation not in SWITCH_OPERATIONS or (device_id, operation) in operations
                or by_device.setdefault(device_id, address_id) != address_id or len(by_device) > 2):
            raise ValueError("switch cycle requires distinct operations and one address per device")
        operations.add((device_id, operation))


def validate_unattended_switch_targets(targets):
    if type(targets) is not list or len(targets) > 4:
        raise ValueError("select at most two devices and four switch operations")
    selected = []
    endpoints = {}
    for target in targets:
        if type(target) is not dict or set(target) != {"operation", "device_id", "address_id", "role", "address"}:
            raise ValueError("unattended switch requires an exact operation and management endpoint")
        device_id, address_id = require_id(target["device_id"]), require_id(target["address_id"])
        role, address = target["role"], target["address"]
        if (role not in ("PRIMARY", "BACKUP") or type(address) is not str or len(address) > 45
                or "%" in address or str(ip := ip_address(address)) != address or ip.is_unspecified or ip.is_multicast):
            raise ValueError("unattended switch requires a canonical management endpoint")
        if endpoints.setdefault(device_id, (role, address)) != (role, address):
            raise ValueError("switch cycle requires one reviewed endpoint per device")
        selected.append(target.copy())
    validate_unattended_switch_operations([(row["operation"], row["device_id"], row["address_id"]) for row in selected])
    return selected


def validate_unattended_optical_targets(targets):
    if type(targets) is not list or len(targets) > OPTICAL_TARGET_LIMIT:
        raise ValueError("select a bounded set of exact trackside FIT-AP targets")
    selected = []
    devices = set()
    controllers = {}
    roles = set()
    for target in targets:
        if type(target) is not dict or target.keys() != set(OPTICAL_TARGET_FIELDS):
            raise ValueError("trackside FIT-AP requires exact AP and controller endpoints")
        ids = {key: require_id(target[key]) for key in OPTICAL_TARGET_IDS}
        ap, ap_address, ac, ac_address = (ids[key] for key in OPTICAL_TARGET_IDS)
        role = target["role"]
        if role not in ("PRIMARY", "BACKUP") or ap == ac or ap_address == ac_address or ap in devices:
            raise ValueError("trackside FIT-AP targets require unique APs and distinct controllers")
        roles.add(role)
        for key in ("address", "ac_address"):
            address = target[key]
            if (type(address) is not str or len(address) > 45 or "%" in address
                    or str(ip := ip_address(address)) != address or ip.is_unspecified or ip.is_multicast
                    or address == "255.255.255.255"):
                raise ValueError("trackside FIT-AP targets require canonical management addresses")
        endpoint = (ac_address, target["ac_address"])
        if len(roles) != 1 or controllers.setdefault(ac, endpoint) != endpoint:
            raise ValueError("trackside FIT-AP requires one role per round and one endpoint per AC")
        devices.add(ap)
        selected.append(target | ids)
    return selected


def validate_unattended_ac_mesh_targets(targets):
    if type(targets) is not list or len(targets) > AC_MESH_TARGET_LIMIT:
        raise ValueError("select at most two exact AC Mesh-Link endpoints")
    selected = [validate_unattended_ac_target(target) for target in targets]
    if len({target["device_id"] for target in selected}) != len(selected) or any(
        (ip := ip_address(target["address"])).is_unspecified or ip.is_multicast
        or target["address"] == "255.255.255.255" for target in selected
    ):
        raise ValueError("AC Mesh-Link requires distinct usable AC management endpoints")
    return selected


def dedicated_plan_targets(rows):
    """Read persisted ordered targets shared by Static and snapshot consumers."""
    result = {}
    for row in rows:
        operation = row["operation"]
        target = {key: row[key] for key in OPTICAL_TARGET_FIELDS}
        if operation == "FIT_AP_OPTICAL":
            field = OPTICAL_PLAN_FIELD
        elif operation == "AC_MESH_LINK" and all(target[key] is None for key in ("ac_id", "ac_address_id", "ac_address")):
            field = AC_MESH_PLAN_FIELD
            target = {key: value for key, value in target.items() if value is not None}
        else:
            raise ValueError("unattended dedicated target operation differs")
        selected = result.setdefault(field, [])
        if row["position"] != len(selected):
            raise ValueError("unattended dedicated target positions are not continuous")
        selected.append(target)
    return result


def validate_unattended_mr_radio_targets(targets):
    if type(targets) is not list or len(targets) > 1:
        raise ValueError("select one exact MR radio endpoint")
    for target in targets:
        if type(target) is not dict or target.keys() != set(MR_RADIO_TARGET_FIELDS):
            raise ValueError("MR radio plan requires an exact management endpoint and radio")
        role, address, radio = (target[key] for key in ("role", "address", "radio"))
        if (role not in ("PRIMARY", "BACKUP") or type(address) is not str or len(address) > 45 or "%" in address
                or str(ip := ip_address(address)) != address or ip.is_unspecified or ip.is_multicast
                or address == "255.255.255.255" or type(radio) is not int or not 1 <= radio <= 3):
            raise ValueError("MR radio plan requires a usable endpoint and supported radio")
        require_id(target["device_id"])
        require_id(target["address_id"])
    return [target.copy() for target in targets]


def validate_unattended_plan(plan):
    """The stable saved plan uses internal positive integer identities."""
    legacy_fields=_PLAN_FIELDS-{"mr_mesh_link"}
    if type(plan) is not dict or set(plan) - _OPTIONAL_SOURCES not in (legacy_fields,_PLAN_FIELDS):
        raise ValueError("complete unattended plan required")
    site=require_id(plan["site_id"])
    enabled=plan["syslog_enabled"]
    period=plan["period_seconds"]
    if type(enabled) is not bool:
        raise ValueError("unattended Syslog selection must be boolean")
    result={"site_id":site,"syslog_enabled":enabled,"period_seconds":period}
    for key in ("quick_ping","heartbeat","mr_mesh_link"):
        targets=plan.get(key,[])
        if type(targets) is not list or len(targets)>64:
            raise ValueError("unattended target selection exceeds per-business bound")
        if key=="mr_mesh_link" and (len(targets)>2 or len({target.get("device_id") for target in targets if type(target) is dict})!=len(targets)):
            raise ValueError("MR Mesh unattended targets require at most two distinct devices")
        seen=set()
        selected=[]
        for target in targets:
            if type(target) is not dict or set(target)!={"device_id","address_id"}:
                raise ValueError("unattended target requires exact device/address identities")
            pair=(require_id(target["device_id"]),require_id(target["address_id"]))
            if pair in seen:
                raise ValueError("duplicate unattended target within business")
            seen.add(pair)
            selected.append(dict(zip(("device_id","address_id"),pair,strict=True)))
        result[key]=selected
    ac_targets = plan.get(AC_PLAN_FIELD, [])
    if type(ac_targets) is not list or len(ac_targets) > 64:
        raise ValueError("unattended AC target selection exceeds its bound")
    if ac_targets:
        selected = [validate_unattended_ac_target(target) for target in ac_targets]
        if len({target["device_id"] for target in selected}) != len(selected):
            raise ValueError("one unattended resource target per AC is required")
        if period is None:
            raise ValueError("unattended AC requires a finite round period")
        result[AC_PLAN_FIELD] = selected
    switch_targets = validate_unattended_switch_targets(plan.get(SWITCH_PLAN_FIELD, []))
    if switch_targets:
        if period is None:
            raise ValueError("unattended switch collection requires a finite round period")
        result[SWITCH_PLAN_FIELD] = switch_targets
    probes=bool(result["quick_ping"] or result["heartbeat"] or result["mr_mesh_link"] or ac_targets or switch_targets)
    optical_targets = validate_unattended_optical_targets(plan.get(OPTICAL_PLAN_FIELD, []))
    if optical_targets:
        if period is None:
            raise ValueError("trackside FIT-AP optical targets require a periodic plan")
        result[OPTICAL_PLAN_FIELD] = optical_targets
        probes = True
    mesh_ac_targets = validate_unattended_ac_mesh_targets(plan.get(AC_MESH_PLAN_FIELD, []))
    if mesh_ac_targets:
        if type(period) is not int or period < 5:
            raise ValueError("AC Mesh-Link requires a periodic plan of at least five seconds")
        result[AC_MESH_PLAN_FIELD] = mesh_ac_targets
        probes = True
    radio_targets = validate_unattended_mr_radio_targets(plan.get(MR_RADIO_PLAN_FIELD, []))
    if radio_targets:
        if probes or enabled:
            raise ValueError("MR radio requires a dedicated unattended plan")
        if type(period) is not int or not 5 <= period <= 3600:
            raise ValueError("MR radio plan requires a period of five to 3600 seconds")
        result[MR_RADIO_PLAN_FIELD] = radio_targets
        probes = True
    if not (probes or enabled):
        raise ValueError("unattended plan requires at least one selected source")
    if result["mr_mesh_link"] and (type(period) is not int or not 5<=period<=3600):
        raise ValueError("MR Mesh unattended plans require an interval of at least five seconds")
    if period is not None and (not probes or type(period) is not int or not (5 if result["mr_mesh_link"] else 1)<=period<=3600):
        raise ValueError("unattended period must match selected probe sources")
    return result


def plan_digest(plan):
    checked=validate_unattended_plan(plan)
    return sha256(json.dumps(checked,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
