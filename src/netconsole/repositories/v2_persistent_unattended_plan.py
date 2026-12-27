"""Explicit Static saved plan extension, no running collector or credentials."""
from contextlib import closing
import re

from netconsole.core.v2_unattended_plan_contract import OPERATIONS, validate_unattended_plan, plan_digest

_OPTIONS_DDL = """CREATE TABLE unattended_plan_options (
    site_id INTEGER PRIMARY KEY CHECK(site_id > 0),
    syslog_enabled INTEGER NOT NULL CHECK(syslog_enabled IN (0,1)),
    period_seconds INTEGER CHECK(period_seconds IS NULL OR period_seconds BETWEEN 1 AND 3600)
) STRICT"""
_TARGETS_DDL = """CREATE TABLE unattended_plan_targets (
    operation TEXT NOT NULL CHECK(operation IN ('QUICK_PING','HEARTBEAT','MR_MESH_LINK')),
    position INTEGER NOT NULL CHECK(position BETWEEN 0 AND 63),
    device_id INTEGER NOT NULL REFERENCES devices(device_id),
    address_id INTEGER NOT NULL REFERENCES management_addresses(address_id),
    PRIMARY KEY(operation,position),
    UNIQUE(operation,device_id,address_id)
) STRICT, WITHOUT ROWID"""
_LEGACY_TARGETS_DDL = _TARGETS_DDL.replace("('QUICK_PING','HEARTBEAT','MR_MESH_LINK')","('QUICK_PING','HEARTBEAT')")
_MESH_TARGETS_DDL = """CREATE TABLE unattended_plan_mesh_targets (
    position INTEGER NOT NULL CHECK(position BETWEEN 0 AND 1),
    device_id INTEGER NOT NULL REFERENCES devices(device_id),
    address_id INTEGER NOT NULL REFERENCES management_addresses(address_id),
    PRIMARY KEY(position),
    UNIQUE(device_id,address_id)
) STRICT, WITHOUT ROWID"""
_STATIC_UNATTENDED_PLAN_PROJECTIONS=(
    ("unattended_plan_options",("site_id","syslog_enabled","period_seconds"),(0,)),
    ("unattended_plan_targets",("operation","position","device_id","address_id"),(2,3)),
)
_STATIC_UNATTENDED_MESH_PROJECTION=(("unattended_plan_mesh_targets",("position","device_id","address_id"),(1,2)),)


def _unattended_schema_present(db):
    from netconsole.repositories.v2_integer_foundation import _verify_exact_table
    names=dict(db.execute(
        "SELECT name,type FROM sqlite_schema WHERE name IN ('unattended_plan_options','unattended_plan_targets')"))
    if not names:
        return False
    if names!={"unattended_plan_options":"table","unattended_plan_targets":"table"}:
        raise ValueError("incomplete unattended plan Static extension")
    _verify_exact_table(db,"unattended_plan_options",_OPTIONS_DDL,"Static unattended plan options")
    target_sql=db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='unattended_plan_targets'").fetchone()[0]
    if target_sql not in {_TARGETS_DDL,_LEGACY_TARGETS_DDL}:
        raise ValueError("invalid unattended plan Static target schema")
    mesh_present=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_mesh_targets'").fetchone() is not None
    if mesh_present:_verify_exact_table(db,"unattended_plan_mesh_targets",_MESH_TARGETS_DDL,"Static unattended MR Mesh plan targets")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name IN ('unattended_plan_options','unattended_plan_targets','unattended_plan_mesh_targets')").fetchone():
        raise ValueError("unexpected unattended plan Static trigger")
    return True


def _create_unattended_plan_schema(db,*,include_mesh=True):
    if _unattended_schema_present(db):
        raise ValueError("unattended plan extension already exists")
    db.execute(_OPTIONS_DDL)
    db.execute(_TARGETS_DDL)
    if include_mesh:db.execute(_MESH_TARGETS_DDL)
    _unattended_schema_present(db)


def unattended_plan_schema_present(site):
    with closing(site._open("static")) as db:
        return _unattended_schema_present(db)


def _validate_target_pairs(db,plan,*,active):
    # Separate DB FKs ensure stable entity references. Verify the actual
    # address belongs to this device, with its real role, in this same
    # transaction; no inference from an IP, label or another site.
    for key in ("quick_ping","heartbeat","mr_mesh_link"):
        for target in plan[key]:
            row=db.execute(
                "SELECT d.retired,a.role,d.kind FROM devices d JOIN management_addresses a USING(device_id) "
                "WHERE d.device_id=? AND a.address_id=?",
                (target["device_id"],target["address_id"]),
            ).fetchone()
            if (row is None or row[1] not in {"PRIMARY","BACKUP"} or (active and row[0])
                    or key=="mr_mesh_link" and row[2]!="mr"):
                raise ValueError("unattended device/address identity missing, mismatched or retired")


def _read_plan(db,site_id,*,present):
    if not present:
        return None
    options=db.execute("SELECT site_id,syslog_enabled,period_seconds FROM unattended_plan_options LIMIT 2").fetchall()
    rows=db.execute("SELECT operation,position,device_id,address_id FROM unattended_plan_targets ORDER BY operation,position LIMIT 129").fetchall()
    if not options:
        if rows:
            raise ValueError("unattended plan targets have no stored options")
        return None
    if len(options)!=1 or options[0][0]!=site_id or options[0][1] not in (0,1) or len(rows)>128:
        raise ValueError("invalid saved unattended plan scope")
    result={"site_id":site_id,"syslog_enabled":bool(options[0][1]),"period_seconds":options[0][2],"quick_ping":[],"heartbeat":[],"mr_mesh_link":[]}
    for operation,position,device,address in rows:
        if operation not in OPERATIONS:
            raise ValueError("invalid unattended target operation")
        items=result[operation.lower()]
        if position!=len(items):
            raise ValueError("unattended target positions are not continuous")
        items.append({"device_id":device,"address_id":address})
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_mesh_targets'").fetchone():
        mesh_rows=db.execute("SELECT position,device_id,address_id FROM unattended_plan_mesh_targets ORDER BY position LIMIT 3").fetchall()
        if len(mesh_rows)>2:raise ValueError("unattended MR Mesh target limit exceeded")
        for position,device,address in mesh_rows:
            if position!=len(result["mr_mesh_link"]):raise ValueError("unattended MR Mesh target positions are not continuous")
            result["mr_mesh_link"].append({"device_id":device,"address_id":address})
    result=validate_unattended_plan(result)
    # A later retirement must not erase or reassign the saved target.
    # It is preserved and reported unavailable by the ordinary product.
    _validate_target_pairs(db,result,active=False)
    return result


def read_unattended_plan(site):
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        plan=_read_plan(db,site.site_id,present=_unattended_schema_present(db))
    if callable(getattr(site,"active",None)) and not site.active():
        raise PermissionError("saved unattended plan lease ended")
    return plan


def _replace_plan(db,plan):
    db.execute("DELETE FROM unattended_plan_targets")
    db.execute("DELETE FROM unattended_plan_mesh_targets")
    db.execute("DELETE FROM unattended_plan_options")
    db.execute("INSERT INTO unattended_plan_options VALUES (?,?,?)",
        (plan["site_id"],int(plan["syslog_enabled"]),plan["period_seconds"]))
    for operation in OPERATIONS:
        if operation=="MR_MESH_LINK":continue
        db.executemany("INSERT INTO unattended_plan_targets VALUES (?,?,?,?)",
            ((operation,pos,t["device_id"],t["address_id"]) for pos,t in enumerate(plan[operation.lower()])))
    db.executemany("INSERT INTO unattended_plan_mesh_targets VALUES (?,?,?)",
        ((pos,t["device_id"],t["address_id"]) for pos,t in enumerate(plan["mr_mesh_link"])))


def save_unattended_plan(site,plan,expected_digest):
    """Called only under explicit native Static writer intent + first backup."""
    plan=validate_unattended_plan(plan)
    if expected_digest is not None and (type(expected_digest) is not str or not re.fullmatch("[0-9a-f]{64}",expected_digest)):
        raise ValueError("invalid unattended plan revision")
    if plan["site_id"]!=site.site_id:
        raise PermissionError("unattended plan site differs")
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        present=_unattended_schema_present(db)
        prior=_read_plan(db,site.site_id,present=present)
        actual=None if prior is None else plan_digest(prior)
        if expected_digest!=actual:
            raise ValueError("saved unattended plan changed; refresh before saving")
        _validate_target_pairs(db,plan,active=True)
        if not present:
            _create_unattended_plan_schema(db)
        elif db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_mesh_targets'").fetchone() is None:
            db.execute(_MESH_TARGETS_DDL)
        if prior!=plan:
            _replace_plan(db,plan)
        if _read_plan(db,site.site_id,present=True)!=plan:
            raise ValueError("saved unattended plan readback differs")
    return plan
