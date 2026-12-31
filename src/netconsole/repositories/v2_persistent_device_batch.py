"""Atomic device metadata selection operations. No identity or history deletion."""
import re
from contextlib import closing

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_foundation import (
    _installation_identity_role_filter, _verify_org_retirement_schema, require_vehicle_mr_periods_ended,
)
from netconsole.repositories.v2_persistent_device_organization_periods import record_device_organization_periods
from netconsole.repositories.v2_persistent_management_address import active_management_address_filter


class BatchScopeChanged(ValueError):
    pass

def _id(value,nullable=False):
    if value is None and nullable:return None
    if type(value) is not str or not re.fullmatch(r"[1-9][0-9]{0,18}",value):raise ValueError("exact integer identity required")
    return require_id(int(value))

def parse_device_move(payload):
    if type(payload) is not dict or set(payload)!={"targets","destination"}:raise ValueError("explicit batch targets and destination required")
    targets=payload["targets"]
    if type(targets) is not list or not 1<=len(targets)<=100:raise ValueError("select between 1 and 100 devices")
    result=[]
    for r in targets:
        if type(r) is not dict or set(r)!={"device_id","name","kind","org_id","primary_address","backup_address"}:raise ValueError("exact selected device snapshot required")
        if type(r["name"]) is not str or not 1<=len(r["name"])<=255 or r["kind"] not in ("switch","ac","fit_ap","mr","other"):raise ValueError("invalid selected device metadata")
        if any(a is not None and (type(a) is not str or not 1<=len(a)<=45) for a in (r["primary_address"],r["backup_address"])):raise ValueError("invalid selected management address")
        result.append((_id(r["device_id"]),r["name"],r["kind"],_id(r["org_id"],True),r["primary_address"],r["backup_address"]))
    if len({r[0] for r in result})!=len(result):raise ValueError("duplicate selected device")
    destination = payload["destination"]
    if destination is None:
        return result, None
    fields = {"org_id", "name", "kind", "parent_org_id"}
    if (type(destination) is not dict or set(destination) not in (fields, fields | {"ancestors"})
            or type(destination["name"]) is not str or not 1 <= len(destination["name"]) <= 255
            or destination["kind"] not in ("line", "station", "depot", "parking_yard", "other")):
        raise ValueError("exact destination organization snapshot required")
    snapshot = (_id(destination["org_id"]), destination["name"], destination["kind"],
                _id(destination["parent_org_id"], True))
    if "ancestors" not in destination:
        return result, snapshot
    ancestors = destination["ancestors"]
    if type(ancestors) is not list or any(
        type(item) is not list or len(item) != 2 or type(item[1]) is not str or not 1 <= len(item[1]) <= 255
        for item in ancestors
    ):
        raise ValueError("exact destination organization ancestor identities required")
    return result, (*snapshot, tuple((_id(org_id), name) for org_id, name in ancestors))

def _validate_destination(db,d):
    if d is None:return None
    i,n,k,p=d
    if db.execute("SELECT name,kind,parent_org_id FROM organizations WHERE org_id=?",(i,)).fetchone()!=(n,k,p):raise BatchScopeChanged("destination organization changed")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'").fetchone():
        _verify_org_retirement_schema(db)
        if db.execute("SELECT 1 FROM organization_retirements WHERE org_id=?",(i,)).fetchone():raise BatchScopeChanged("destination organization retired")
    return i


def _validate_move_destination(db, destination):
    if destination is None:
        return None
    target = _validate_destination(db, destination[:4])
    if len(destination) == 5:
        parent = destination[3]
        for org_id, name in destination[4]:
            if org_id != parent:
                raise BatchScopeChanged("destination organization path changed")
            actual = db.execute(
                "SELECT name,parent_org_id FROM organizations WHERE org_id=?", (org_id,),
            ).fetchone()
            if actual is None or actual[0] != name:
                raise BatchScopeChanged("destination organization path changed")
            parent = actual[1]
        if parent is not None:
            raise BatchScopeChanged("destination organization path changed")
    return target


def _read_devices(db,targets):
    ids=[r[0] for r in targets];ph=",".join("?" for _ in ids)
    active = active_management_address_filter(db)
    return {r[0]:r[1:] for r in db.execute(f"""SELECT device_id,name,kind,org_id,
       (SELECT address FROM management_addresses a WHERE device_id=d.device_id AND role='PRIMARY'{active} ORDER BY address_id LIMIT 1),
       (SELECT address FROM management_addresses a WHERE device_id=d.device_id AND role='BACKUP'{active} ORDER BY address_id LIMIT 1),retired
       FROM devices d WHERE device_id IN ({ph})""",ids)}

def move_device_organizations(site, targets, destination, *, allow_organization_period_schema=None):
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        target=_validate_move_destination(db,destination);current=_read_devices(db,targets)
        if any(current.get(r[0])!=(*r[1:],0) for r in targets):raise BatchScopeChanged("selected device metadata changed or retired")
        changed=[r[0] for r in targets if r[3]!=target]
        if changed:
            marks = ",".join("?" for _ in changed)
            active = active_management_address_filter(db)
            # Reserve matching installation identities, including retired peers.
            # The destination also includes all devices moving there in this transaction.
            conflict = db.execute(f"""
                WITH moving(device_id) AS (SELECT device_id FROM devices WHERE device_id IN ({marks}))
                SELECT 1 FROM moving m
                JOIN devices incoming ON incoming.device_id = m.device_id
                JOIN management_addresses a ON a.device_id = incoming.device_id{active}
                    AND {_installation_identity_role_filter('a')}
                JOIN devices peer ON peer.name = incoming.name AND peer.kind = incoming.kind
                    AND peer.device_id <> incoming.device_id
                JOIN management_addresses p ON p.device_id = peer.device_id
                    AND p.role = a.role AND p.address = a.address AND {_installation_identity_role_filter('p')}
                WHERE peer.org_id IS ? OR peer.device_id IN (SELECT device_id FROM moving)
                LIMIT 1
                """, (*changed, target)).fetchone()
            if conflict:
                raise BatchScopeChanged("batch destination device identity conflict")
        db.executemany("UPDATE devices SET org_id=? WHERE device_id=?",[(target,i) for i in changed])
        periods_changed = record_device_organization_periods(
            site, db, device_ids=tuple(changed), allow_schema=allow_organization_period_schema,
        )
        if changed and not periods_changed:
            site._export_complete_static_snapshot(connection=db)
        after=_read_devices(db,targets)
        if any(after.get(r[0])!=(r[1],r[2],target,r[4],r[5],0) for r in targets):raise BatchScopeChanged("batch organization readback mismatch")
        return changed

def readback_device_organizations(site,targets,destination,changed):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        try:
            target=_validate_move_destination(db,destination)
        except BatchScopeChanged:
            # The move has committed. A stale independent readback must not
            # reuse a pre-write rejection that promises no devices moved.
            raise BatchScopeChanged("batch organization readback mismatch") from None
        after=_read_devices(db,targets)
        if any(after.get(r[0])!=(r[1],r[2],target,r[4],r[5],0) for r in targets):raise BatchScopeChanged("batch organization readback mismatch")
    return {"device_ids":[encode_id(r[0]) for r in targets],"changed_ids":[encode_id(i) for i in changed],"org_id":None if target is None else encode_id(target)}

def parse_device_retirement(payload):
    if type(payload) is not dict or set(payload)!={"targets"}:raise ValueError("explicit selected retirement targets required")
    return parse_device_move({"targets":payload["targets"],"destination":None})[0]
def retire_device_selection(site,targets):
    from netconsole.repositories.v2_persistent_fit_ap_mac_periods import record_fit_ap_mac_device_retirement

    if any(r[2] == "fit_ap" for r in targets):
        raise BatchScopeChanged("FIT-AP is an AC child resource; use AC FIT-AP resources")
    ids=[r[0] for r in targets];ph=",".join("?" for _ in ids)
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("BEGIN IMMEDIATE");current=_read_devices(db,targets)
        if any(current.get(r[0])!=(*r[1:],0) for r in targets):raise BatchScopeChanged("selected device metadata changed or retired")
        if db.execute(f"""SELECT 1 FROM fit_ap_ac r JOIN devices d ON d.device_id=r.fit_ap_id
        WHERE r.ac_id IN ({ph}) AND d.retired=0 AND r.fit_ap_id NOT IN ({ph}) LIMIT 1""",ids+ids).fetchone():
            raise BatchScopeChanged("current FIT-AP dependents must be explicitly selected")
        require_vehicle_mr_periods_ended(db, tuple(ids))
        db.execute(f"UPDATE devices SET retired=1 WHERE device_id IN ({ph})",ids)
        record_fit_ap_mac_device_retirement(site, db, device_ids=tuple(ids))
        after=_read_devices(db,targets)
        if any(after.get(r[0])!=(*r[1:],1) for r in targets):raise BatchScopeChanged("batch retirement readback mismatch")
        return ids

def readback_retired_devices(site,targets):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN");after=_read_devices(db,targets)
        if any(after.get(r[0])!=(*r[1:],1) for r in targets):raise BatchScopeChanged("batch retirement readback mismatch")
    return {"device_ids":[encode_id(r[0]) for r in targets],"retired":True}
