"""Canonical saved Ground plan; a configuration, never collection authority."""
from dataclasses import dataclass
import re

from netconsole.backend.v2_product_ac_resource_batch import AcResourceBatchTarget, parse_targets as parse_ac_resource_targets
from netconsole.backend.v2_product_quick_ping_batch import QuickPingBatchTarget, parse_quick_ping_batch
from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_unattended_plan_contract import (
    AC_MESH_PLAN_FIELD, AC_MESH_TARGET_LIMIT, AC_MESH_WIRE_FIELD, AC_PLAN_FIELD, MR_RADIO_PLAN_FIELD, MR_RADIO_WIRE_FIELD,
    OPTICAL_PLAN_FIELD, OPTICAL_TARGET_FIELDS,
    OPTICAL_TARGET_IDS, OPTICAL_TARGET_LIMIT, is_combined_dedicated_plan, validate_unattended_ac_mesh_targets,
    SWITCH_PLAN_FIELD, plan_digest, validate_unattended_ac_target, validate_unattended_mr_radio_targets, validate_unattended_optical_targets,
    validate_unattended_switch_targets,
)


def ac_plan_target(target):
    return {"device_id": int(target.ac_id), "address_id": int(target.address_id),
            "role": target.role, "address": target.address}


def parse_unattended_ac_targets(raw):
    if (type(raw) is not list or len(raw) > 64
            or any(type(row) is not dict or set(row) != {"device_id", "address_id", "role", "address"} for row in raw)):
        raise ValueError("select exact AC resource endpoints")
    targets = parse_ac_resource_targets([
        {"ac_id": row["device_id"], "address_id": row["address_id"], "role": row["role"], "address": row["address"]}
        for row in raw
    ]) if raw else ()
    for target in targets:
        validate_unattended_ac_target(ac_plan_target(target))
    return targets


def endpoint_plan_wire(target):
    return target | {"device_id": str(target["device_id"]), "address_id": str(target["address_id"])}


def parse_unattended_ac_mesh_targets(raw):
    if type(raw) is not list or len(raw) > AC_MESH_TARGET_LIMIT:
        raise ValueError("select at most two exact AC Mesh-Link endpoints")
    return tuple(validate_unattended_ac_mesh_targets([
        ac_plan_target(row) for row in parse_unattended_ac_targets(raw)
    ]))


def parse_unattended_mr_radio_targets(raw):
    if type(raw) is not list or len(raw) > 1:
        raise ValueError("select one exact MR radio endpoint")
    if not raw:
        return ()
    selected, = raw
    if type(selected) is not dict or selected.keys() != {"device_id", "address_id", "role", "address", "radio"}:
        raise ValueError("an exact MR management endpoint and radio are required")
    target, = parse_quick_ping_batch({"targets": [
        {key: selected[key] for key in ("device_id", "address_id")},
    ]})
    return tuple(validate_unattended_mr_radio_targets([
        selected | {"device_id": target.device_id, "address_id": target.address_id},
    ]))


def parse_reviewed_switch_targets(raw):
    if type(raw) is not list or len(raw) > 4:
        raise ValueError("select at most two devices and four switch operations")
    selected = []
    for row in raw:
        if type(row) is not dict or set(row) != {"operation", "device_id", "address_id", "role", "address"}:
            raise ValueError("select an exact switch operation and reviewed endpoint")
        target, = parse_quick_ping_batch({"targets": [{"device_id": row["device_id"], "address_id": row["address_id"]}]})
        selected.append(row | {"device_id": target.device_id, "address_id": target.address_id})
    return tuple(validate_unattended_switch_targets(selected))


def optical_plan_wire(target):
    return target | {key: str(target[key]) for key in OPTICAL_TARGET_IDS}


def parse_unattended_optical_targets(raw):
    if type(raw) is not list or len(raw) > OPTICAL_TARGET_LIMIT:
        raise ValueError("select a bounded set of trackside FIT-AP optical endpoints")
    selected = []
    for target in raw:
        if type(target) is not dict or target.keys() != set(OPTICAL_TARGET_FIELDS):
            raise ValueError("select exact AP and AC optical endpoints")
        ap, ac = parse_quick_ping_batch({"targets": [
            {"device_id": target["device_id"], "address_id": target["address_id"]},
            {"device_id": target["ac_id"], "address_id": target["ac_address_id"]},
        ]})
        selected.append(target | dict(zip(OPTICAL_TARGET_IDS, (ap.device_id, ap.address_id, ac.device_id, ac.address_id),
                                          strict=True)))
    return tuple(validate_unattended_optical_targets(selected))


@dataclass(frozen=True, slots=True)
class SavedUnattendedPlan:
    quick_ping_targets: tuple[QuickPingBatchTarget, ...]
    heartbeat_targets: tuple[QuickPingBatchTarget, ...]
    mr_mesh_targets: tuple[QuickPingBatchTarget, ...]
    syslog: bool
    period_seconds: int | None
    ac_resource_targets: tuple[AcResourceBatchTarget, ...] = ()
    switch_targets: tuple[dict, ...] = ()
    fit_ap_optical_targets: tuple[dict, ...] = ()
    ac_mesh_targets: tuple[dict, ...] = ()
    mr_radio_targets: tuple[dict, ...] = ()

    def payload(self) -> dict:
        def targets(rows):
            return [{"device_id": str(row.device_id), "address_id": str(row.address_id)} for row in rows]
        result = {"quick_ping_targets": targets(self.quick_ping_targets),
                "heartbeat_targets": targets(self.heartbeat_targets),
                "mr_mesh_targets": targets(self.mr_mesh_targets),
                "syslog": self.syslog, "period_seconds": self.period_seconds}
        if self.ac_resource_targets:
            result["ac_resource_targets"] = [endpoint_plan_wire(ac_plan_target(row)) for row in self.ac_resource_targets]
        if self.switch_targets:
            result[SWITCH_PLAN_FIELD] = [endpoint_plan_wire(row) for row in self.switch_targets]
        if self.fit_ap_optical_targets:
            result[OPTICAL_PLAN_FIELD] = [optical_plan_wire(row) for row in self.fit_ap_optical_targets]
        if self.ac_mesh_targets:
            result[AC_MESH_WIRE_FIELD] = [endpoint_plan_wire(row) for row in self.ac_mesh_targets]
        if self.mr_radio_targets:
            result[MR_RADIO_WIRE_FIELD] = [endpoint_plan_wire(row) for row in self.mr_radio_targets]
        return result

    def repository_payload(self, site_id: int) -> dict:
        def targets(rows):
            return [{"device_id": row.device_id, "address_id": row.address_id} for row in rows]
        result = {"site_id": require_id(site_id), "syslog_enabled": self.syslog,
                "period_seconds": self.period_seconds, "quick_ping": targets(self.quick_ping_targets),
                "heartbeat": targets(self.heartbeat_targets),"mr_mesh_link":targets(self.mr_mesh_targets)}
        if self.ac_resource_targets:
            result[AC_PLAN_FIELD] = [ac_plan_target(row) for row in self.ac_resource_targets]
        if self.switch_targets:
            result[SWITCH_PLAN_FIELD] = [row.copy() for row in self.switch_targets]
        if self.fit_ap_optical_targets:
            result[OPTICAL_PLAN_FIELD] = [row.copy() for row in self.fit_ap_optical_targets]
        if self.ac_mesh_targets:
            result[AC_MESH_PLAN_FIELD] = [row.copy() for row in self.ac_mesh_targets]
        if self.mr_radio_targets:
            result[MR_RADIO_PLAN_FIELD] = [row.copy() for row in self.mr_radio_targets]
        return result

    def revision(self, site_id: int) -> str:
        return plan_digest(self.repository_payload(site_id))


def parse_saved_unattended_plan(payload: object) -> SavedUnattendedPlan:
    """Same bounded integer target parser as the actual native start contract."""
    if type(payload) is not dict or set(payload) - {"ac_resource_targets", SWITCH_PLAN_FIELD, OPTICAL_PLAN_FIELD,
                                                    AC_MESH_WIRE_FIELD, MR_RADIO_WIRE_FIELD} not in ({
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
    ac = parse_unattended_ac_targets(payload.get("ac_resource_targets", []))
    switches = parse_reviewed_switch_targets(payload.get(SWITCH_PLAN_FIELD, []))
    optical = parse_unattended_optical_targets(payload.get(OPTICAL_PLAN_FIELD, []))
    mesh_ac = parse_unattended_ac_mesh_targets(payload.get(AC_MESH_WIRE_FIELD, []))
    radio = parse_unattended_mr_radio_targets(payload.get(MR_RADIO_WIRE_FIELD, []))
    if len(mesh)>2 or len({target.device_id for target in mesh})!=len(mesh):raise ValueError("select at most two distinct MR Mesh devices")
    syslog, period = payload["syslog"], payload["period_seconds"]
    finite = bool(quick_ping or heartbeat or mesh or ac or switches)
    if radio and (finite or optical or mesh_ac or syslog or type(period) is not int or not 5 <= period <= 3600):
        raise ValueError("MR radio requires a standalone periodic plan of 5–3600 seconds")
    if optical and period is None:
        raise ValueError("trackside FIT-AP optical targets require a periodic plan")
    if mesh_ac and (type(period) is not int or period < 5):
        raise ValueError("AC Mesh-Link requires a periodic plan of at least five seconds")
    if type(syslog) is not bool or not (finite or optical or mesh_ac or radio or syslog):
        raise ValueError("at least one saved source required")
    if period is not None and (type(period) is not int or not (5 if mesh else 1) <= period <= 3600
                               or not (finite or optical or mesh_ac or radio)):
        raise ValueError("bounded finite round period required")
    if mesh and (type(period) is not int or not 5<=period<=3600):
        raise ValueError("MR Mesh unattended cycles require an interval of at least five seconds")
    if ac and period is None:
        raise ValueError("AC resource plans require a finite round period")
    if switches and period is None:
        raise ValueError("switch collection plans require a finite round period")
    return SavedUnattendedPlan(quick_ping, heartbeat, mesh, syslog, period, ac, switches, optical, mesh_ac, radio)


def require_distinct_mixed_plan_resources(plan):
    if not is_combined_dedicated_plan(plan):
        return
    devices = {field: {row["device_id"] for row in plan.get(field, ())} for field in (
        "quick_ping", "heartbeat", "mr_mesh_link", OPTICAL_PLAN_FIELD, AC_MESH_PLAN_FIELD, AC_PLAN_FIELD, SWITCH_PLAN_FIELD,
    )}
    controllers = {row["ac_id"] for row in plan.get(OPTICAL_PLAN_FIELD, ())}
    foreground = devices["quick_ping"] | devices["heartbeat"] | devices[SWITCH_PLAN_FIELD] | devices[AC_PLAN_FIELD]
    mr = devices["mr_mesh_link"]
    ac_mesh = devices[AC_MESH_PLAN_FIELD]
    optical = devices[OPTICAL_PLAN_FIELD] | controllers
    if (mr & (foreground | ac_mesh | optical) or ac_mesh & (foreground | optical)
            or controllers & devices[AC_PLAN_FIELD]):
        raise ValueError("unattended plan selects a device shared by competing collection owners")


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


def read_resident_address_role_revisions(site, plan):
    """Bind a plan review to the role revision of each of its selected addresses."""
    from contextlib import closing

    from netconsole.repositories.v2_persistent_management_address import management_address_role_swap_schema_present

    address_ids = {row["address_id"] for source in (
        "quick_ping", "heartbeat", "mr_mesh_link", AC_PLAN_FIELD, SWITCH_PLAN_FIELD, OPTICAL_PLAN_FIELD, AC_MESH_PLAN_FIELD,
    ) for row in plan.get(source, ())}
    address_ids.update(row["ac_address_id"] for row in plan.get(OPTICAL_PLAN_FIELD, ()))
    if not address_ids:
        return ()
    placeholders = ",".join("?" for _ in address_ids)
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        if not management_address_role_swap_schema_present(db):
            return ()
        return tuple(db.execute(
            f"""SELECT a.address_id,max(s.changed_at_ns)
                FROM management_addresses AS a JOIN management_address_role_swaps AS s ON s.device_id=a.device_id
                  AND (s.primary_address_id=a.address_id OR s.backup_address_id=a.address_id)
                WHERE a.address_id IN ({placeholders}) GROUP BY a.address_id ORDER BY a.address_id""",
            tuple(address_ids),
        ))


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
    if (not schema_ready or type(plan) is not dict or set(plan) - {AC_PLAN_FIELD, SWITCH_PLAN_FIELD, OPTICAL_PLAN_FIELD,
                                                                  AC_MESH_PLAN_FIELD, MR_RADIO_PLAN_FIELD} not in (legacy_fields,current_fields)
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
        "ac_resource_targets":[endpoint_plan_wire(row) for row in plan.get(AC_PLAN_FIELD, ())],
        SWITCH_PLAN_FIELD:[endpoint_plan_wire(row) for row in plan.get(SWITCH_PLAN_FIELD, ())],
        OPTICAL_PLAN_FIELD:[optical_plan_wire(row) for row in plan.get(OPTICAL_PLAN_FIELD, ())],
        AC_MESH_WIRE_FIELD:[endpoint_plan_wire(row) for row in plan.get(AC_MESH_PLAN_FIELD, ())],
        MR_RADIO_WIRE_FIELD:[endpoint_plan_wire(row) for row in plan.get(MR_RADIO_PLAN_FIELD, ())],
        "syslog":plan["syslog_enabled"],"period_seconds":plan["period_seconds"],
    })
    ids=tuple(sorted({row.address_id for row in (*parsed.quick_ping_targets,*parsed.heartbeat_targets,*parsed.mr_mesh_targets)}
                     | {int(row.address_id) for row in parsed.ac_resource_targets}
                     | {row["address_id"] for row in parsed.switch_targets}
                     | {row["address_id"] for row in parsed.ac_mesh_targets}
                     | {row["address_id"] for row in parsed.mr_radio_targets}
                     | {row[key] for row in parsed.fit_ap_optical_targets for key in ("address_id", "ac_address_id")}))
    from netconsole.repositories.v2_persistent_management_address import management_address_period_schema_present

    evidence = {}
    closed_addresses = set()
    controllers = {}
    if ids:
        # The caller owns its native lease/transaction guard or the ordinary
        # Static writer's exclusive pinned gate. No second owner is acquired.
        with closing(site._open("static")) as db:
            db.execute("BEGIN")
            if management_address_period_schema_present(db):
                closed_addresses = {row[0] for row in db.execute(
                    "SELECT address_id FROM management_address_periods WHERE closed_at_ns IS NOT NULL AND address_id IN ("
                    + ",".join("?" for _ in ids) + ")", ids,
                )}
            rows=db.execute(
                """SELECT d.device_id,a.address_id,d.name,d.retired,a.role,a.address,d.kind
                   FROM management_addresses a JOIN devices d USING(device_id)
                   WHERE a.address_id IN (""" + ",".join("?" for _ in ids) + ")",ids).fetchall()
            optical_ids = tuple(row["device_id"] for row in parsed.fit_ap_optical_targets)
            if optical_ids:
                controllers = dict(db.execute(
                    "SELECT fit_ap_id,ac_id FROM fit_ap_ac WHERE fit_ap_id IN ("
                    + ",".join("?" for _ in optical_ids) + ")", optical_ids,
                ))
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
                elif target.address_id in closed_addresses:
                    address, role, reason = raw_address, raw_role, "ADDRESS_CLOSED"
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
    reviewed = {
        "quick_ping_targets":review(parsed.quick_ping_targets),"heartbeat_targets":review(parsed.heartbeat_targets),
        "mr_mesh_targets":review(parsed.mr_mesh_targets,require_mr=True),
        "syslog":parsed.syslog,"period_seconds":parsed.period_seconds,
    }
    def review_exact(targets, kind):
        output = []
        for selected in targets:
            row = evidence.get((selected["device_id"], selected["address_id"]))
            reason = "TARGET_NOT_CURRENT"
            name = None
            if row is not None:
                _, _, raw_name, retired, role, address, device_kind = row
                if type(raw_name) is str and 1 <= len(raw_name) <= 255:
                    name = raw_name
                if device_kind != kind:
                    reason = "TARGET_KIND_MISMATCH"
                elif retired:
                    reason = "TARGET_RETIRED"
                elif (role, address) != (selected["role"], selected["address"]):
                    reason = "ADDRESS_CHANGED"
                elif selected["address_id"] in closed_addresses:
                    reason = "ADDRESS_CLOSED"
                elif name is not None and not (ip := ip_address(address)).is_unspecified and not ip.is_multicast:
                    reason = None
                else:
                    reason = "ADDRESS_UNUSABLE"
            output.append(selected | {
                "device_id": encode_id(selected["device_id"]), "address_id": encode_id(selected["address_id"]),
                "state": "READY" if reason is None else "UNAVAILABLE", "device_name": name,
                "reason": reason,
            })
        return output
    if parsed.ac_resource_targets:
        reviewed["ac_resource_targets"] = review_exact(map(ac_plan_target, parsed.ac_resource_targets), "ac")
    if parsed.switch_targets:
        reviewed[SWITCH_PLAN_FIELD] = review_exact(parsed.switch_targets, "switch")
    if parsed.fit_ap_optical_targets:
        optical = []
        for selected in parsed.fit_ap_optical_targets:
            ap, = review_exact((selected,), "fit_ap")
            controller, = review_exact(({
                "device_id": selected["ac_id"], "address_id": selected["ac_address_id"],
                "role": selected["role"], "address": selected["ac_address"],
            },), "ac")
            reason = ap["reason"]
            if reason is None and controllers.get(selected["device_id"]) != selected["ac_id"]:
                reason = "AC_ASSIGNMENT_CHANGED"
            if reason is None and controller["reason"] is not None:
                reason = "AC_ENDPOINT_UNAVAILABLE"
            optical.append(optical_plan_wire(selected) | {
                "device_name": ap["device_name"], "ac_name": controller["device_name"],
                "state": "READY" if reason is None else "UNAVAILABLE", "reason": reason,
            })
        reviewed[OPTICAL_PLAN_FIELD] = optical
    if parsed.ac_mesh_targets:
        reviewed[AC_MESH_WIRE_FIELD] = review_exact(parsed.ac_mesh_targets, "ac")
    if parsed.mr_radio_targets:
        reviewed[MR_RADIO_WIRE_FIELD] = review_exact(parsed.mr_radio_targets, "mr")
    return {"schema_ready": True, "revision": parsed.revision(site.site_id), "plan": reviewed}
