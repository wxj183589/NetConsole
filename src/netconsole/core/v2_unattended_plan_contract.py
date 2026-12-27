"""Portable, credential-free integer unattended plan contract."""
from hashlib import sha256
import json

from netconsole.core.v2_integer_identity import require_id

OPERATIONS = ("HEARTBEAT", "MR_MESH_LINK", "QUICK_PING")
_PLAN_FIELDS={"site_id","syslog_enabled","period_seconds","quick_ping","heartbeat","mr_mesh_link"}


def validate_unattended_plan(plan):
    """The stable saved plan uses internal positive integer identities."""
    legacy_fields=_PLAN_FIELDS-{"mr_mesh_link"}
    if type(plan) is not dict or set(plan) not in (legacy_fields,_PLAN_FIELDS):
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
    probes=bool(result["quick_ping"] or result["heartbeat"] or result["mr_mesh_link"])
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
