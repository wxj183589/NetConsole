"""Canonical saved Ground plan; a configuration, never collection authority."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from netconsole.backend.v2_product_quick_ping_batch import QuickPingBatchTarget, parse_quick_ping_batch
from netconsole.core.v2_integer_identity import require_id


@dataclass(frozen=True, slots=True)
class SavedUnattendedPlan:
    quick_ping_targets: tuple[QuickPingBatchTarget, ...]
    heartbeat_targets: tuple[QuickPingBatchTarget, ...]
    mr_mesh_targets: tuple[QuickPingBatchTarget, ...]
    syslog: bool
    period_seconds: int | None

    def payload(self) -> dict:
        def targets(rows):
            return [{"device_id": str(row.device_id), "address_id": str(row.address_id)} for row in rows]
        return {"quick_ping_targets": targets(self.quick_ping_targets),
                "heartbeat_targets": targets(self.heartbeat_targets),
                "mr_mesh_targets": targets(self.mr_mesh_targets),
                "syslog": self.syslog, "period_seconds": self.period_seconds}

    def repository_payload(self, site_id: int) -> dict:
        def targets(rows):
            return [{"device_id": row.device_id, "address_id": row.address_id} for row in rows]
        return {"site_id": require_id(site_id), "syslog_enabled": self.syslog,
                "period_seconds": self.period_seconds, "quick_ping": targets(self.quick_ping_targets),
                "heartbeat": targets(self.heartbeat_targets),"mr_mesh_link":targets(self.mr_mesh_targets)}

    def revision(self, site_id: int) -> str:
        return sha256(json.dumps(self.repository_payload(site_id), ensure_ascii=False,
                                 sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def parse_saved_unattended_plan(payload: object) -> SavedUnattendedPlan:
    """Same bounded integer target parser as the actual native start contract."""
    if type(payload) is not dict or set(payload) not in ({
        "quick_ping_targets", "heartbeat_targets", "syslog", "period_seconds"
    },{"quick_ping_targets", "heartbeat_targets", "mr_mesh_targets", "syslog", "period_seconds"}):
        raise ValueError("exact saved unattended configuration required")
    def targets(key):
        rows = payload[key]
        if type(rows) is not list:
            raise ValueError("invalid saved target list")
        return parse_quick_ping_batch({"targets": rows}) if rows else ()
    quick_ping, heartbeat = targets("quick_ping_targets"), targets("heartbeat_targets")
    mesh=targets("mr_mesh_targets") if "mr_mesh_targets" in payload else ()
    if len(mesh)>2 or len({target.device_id for target in mesh})!=len(mesh):raise ValueError("select at most two distinct MR Mesh devices")
    syslog, period = payload["syslog"], payload["period_seconds"]
    if type(syslog) is not bool or not (quick_ping or heartbeat or mesh or syslog):
        raise ValueError("at least one saved source required")
    if period is not None and (type(period) is not int or not (5 if mesh else 1) <= period <= 3600
                               or not (quick_ping or heartbeat or mesh)):
        raise ValueError("bounded finite round period required")
    if mesh and (type(period) is not int or not 5<=period<=3600):
        raise ValueError("MR Mesh unattended cycles require an interval of at least five seconds")
    return SavedUnattendedPlan(quick_ping, heartbeat, mesh, syslog, period)


def parse_saved_unattended_write(payload: object) -> tuple[SavedUnattendedPlan, str | None, str | None]:
    """CAS revision and fresh Syslog config proof are not saved plan fields."""
    if type(payload) is not dict or set(payload) != {"plan", "expected_revision", "syslog_revision"}:
        raise ValueError("exact saved unattended write required")
    plan = parse_saved_unattended_plan(payload["plan"])
    expected, syslog_revision = payload["expected_revision"], payload["syslog_revision"]
    def valid(value):
        return type(value) is str and re.fullmatch("[a-f0-9]{64}", value) is not None
    if expected is not None and not valid(expected):
        raise ValueError("invalid saved plan revision")
    if (plan.syslog and not valid(syslog_revision)) or (not plan.syslog and syslog_revision is not None):
        raise ValueError("current saved Syslog settings revision required")
    return plan, expected, syslog_revision


def reviewed_unattended_plan(site, plan: dict | None, *, schema_ready: bool) -> dict:
    """Read current catalog relationships once; saved selections never grant capture."""
    from contextlib import closing
    from ipaddress import ip_address
    from netconsole.core.v2_integer_identity import encode_id

    if type(schema_ready) is not bool:
        raise ValueError("invalid saved plan schema state")
    if plan is None:
        return {"schema_ready": schema_ready, "revision": None, "plan": None}
    legacy_fields={"site_id","syslog_enabled","period_seconds","quick_ping","heartbeat"}
    current_fields=legacy_fields|{"mr_mesh_link"}
    if (not schema_ready or type(plan) is not dict or set(plan) not in (legacy_fields,current_fields)
            or require_id(plan["site_id"]) != site.site_id):
        raise ValueError("saved plan scope unavailable")

    def wire_targets(rows):
        if type(rows) is not list or any(type(row) is not dict or set(row)!={"device_id","address_id"} for row in rows):
            raise ValueError("invalid stored target list")
        return [{"device_id":str(require_id(row["device_id"])),
                 "address_id":str(require_id(row["address_id"]))} for row in rows]
    parsed = parse_saved_unattended_plan({
        "quick_ping_targets":wire_targets(plan["quick_ping"]),
        "heartbeat_targets":wire_targets(plan["heartbeat"]),
        "mr_mesh_targets":wire_targets(plan.get("mr_mesh_link",[])),
        "syslog":plan["syslog_enabled"],"period_seconds":plan["period_seconds"],
    })
    ids=tuple(sorted({row.address_id for row in (*parsed.quick_ping_targets,*parsed.heartbeat_targets,*parsed.mr_mesh_targets)}))
    evidence={}
    if ids:
        # The caller owns its native lease/transaction guard or the ordinary
        # Static writer's exclusive pinned gate. No second owner is acquired.
        with closing(site._open("static")) as db:
            rows=db.execute(
                """SELECT d.device_id,a.address_id,d.name,d.retired,a.role,a.address,d.kind
                   FROM management_addresses a JOIN devices d USING(device_id)
                   WHERE a.address_id IN (""" + ",".join("?" for _ in ids) + ")",ids).fetchall()
        evidence={(row[0],row[1]):row for row in rows}
    def review(targets, *, require_mr=False):
        output=[]
        for target in targets:
            row=evidence.get((target.device_id,target.address_id))
            name=role=address=None
            reason="TARGET_NOT_CURRENT"
            if row is not None:
                _,_,raw_name,retired,raw_role,raw_address,device_kind=row
                if type(raw_name) is str and 1<=len(raw_name)<=255:
                    name=raw_name
                if require_mr and device_kind!="mr":
                    reason="TARGET_KIND_MISMATCH"
                elif retired:
                    reason="TARGET_RETIRED"
                else:
                    reason="ADDRESS_UNUSABLE"
                    try:
                        ip=ip_address(raw_address)
                        if name is not None and raw_role in {"PRIMARY","BACKUP"} and str(ip)==raw_address and not ip.is_unspecified and not ip.is_multicast:
                            role,address,reason=raw_role,raw_address,None
                    except (TypeError,ValueError):
                        pass
            output.append({"device_id":encode_id(target.device_id),"address_id":encode_id(target.address_id),
                           "state":"READY" if reason is None else "UNAVAILABLE",
                           "device_name":name,"role":role,"address":address,"reason":reason})
        return output
    return {"schema_ready":True,"revision":parsed.revision(site.site_id),"plan":{
        "quick_ping_targets":review(parsed.quick_ping_targets),"heartbeat_targets":review(parsed.heartbeat_targets),
        "mr_mesh_targets":review(parsed.mr_mesh_targets,require_mr=True),
        "syslog":parsed.syslog,"period_seconds":parsed.period_seconds,
    }}
