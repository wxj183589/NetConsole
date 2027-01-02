"""Explicit Static saved plan extension, no running collector or credentials."""
from contextlib import closing
import re

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_management_address import management_address_is_closed
from netconsole.core.v2_unattended_plan_contract import (
    AC_MESH_PLAN_FIELD, AC_PLAN_FIELD, DEDICATED_PLAN_FIELDS, DEDICATED_PLAN_TABLE, DEDICATED_TARGET_LIMIT, OPERATIONS,
    MR_RADIO_PLAN_FIELD, MR_RADIO_PLAN_TABLE, MR_RADIO_TARGET_FIELDS,
    OPTICAL_PLAN_FIELD, OPTICAL_TARGET_FIELDS, PLAN_GENERATION_TABLE, SWITCH_PLAN_FIELD,
    dedicated_plan_targets, plan_digest, validate_unattended_plan,
)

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
_AC_TARGETS_DDL = """CREATE TABLE unattended_plan_ac_targets (
    position INTEGER PRIMARY KEY CHECK(position BETWEEN 0 AND 63),
    device_id INTEGER NOT NULL UNIQUE REFERENCES devices(device_id),
    address_id INTEGER NOT NULL REFERENCES management_addresses(address_id),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 2 AND 45)
) STRICT, WITHOUT ROWID"""
_SWITCH_TARGETS_DDL = """CREATE TABLE unattended_plan_switch_targets (
    position INTEGER PRIMARY KEY CHECK(position BETWEEN 0 AND 3),
    operation TEXT NOT NULL CHECK(operation IN ('SWITCH_LLDP','SWITCH_PORT_INVENTORY')),
    device_id INTEGER NOT NULL REFERENCES devices(device_id),
    address_id INTEGER NOT NULL REFERENCES management_addresses(address_id),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 2 AND 45),
    UNIQUE(operation,device_id)
) STRICT, WITHOUT ROWID"""
_DEDICATED_TARGETS_DDL = """CREATE TABLE unattended_plan_dedicated_targets (
    operation TEXT NOT NULL CHECK(operation IN ('FIT_AP_OPTICAL','AC_MESH_LINK')),
    position INTEGER NOT NULL CHECK(position BETWEEN 0 AND 31),
    device_id INTEGER NOT NULL REFERENCES devices(device_id),
    address_id INTEGER NOT NULL REFERENCES management_addresses(address_id),
    ac_id INTEGER REFERENCES devices(device_id),
    ac_address_id INTEGER REFERENCES management_addresses(address_id),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 2 AND 45),
    ac_address TEXT CHECK(length(ac_address) BETWEEN 2 AND 45),
    PRIMARY KEY(operation,position),
    UNIQUE(operation,device_id),
    CHECK((operation='FIT_AP_OPTICAL' AND ac_id IS NOT NULL AND ac_address_id IS NOT NULL AND ac_address IS NOT NULL)
       OR (operation='AC_MESH_LINK' AND ac_id IS NULL AND ac_address_id IS NULL AND ac_address IS NULL))
) STRICT, WITHOUT ROWID"""
_GENERATION_DDL = """CREATE TABLE unattended_plan_generation (
    site_id INTEGER PRIMARY KEY CHECK(site_id > 0),
    generation INTEGER NOT NULL CHECK(generation > 1)
) STRICT, WITHOUT ROWID"""
_RADIO_TARGETS_DDL = """CREATE TABLE unattended_plan_radio_targets (
    position INTEGER PRIMARY KEY CHECK(position=0),
    device_id INTEGER NOT NULL UNIQUE REFERENCES devices(device_id),
    address_id INTEGER NOT NULL REFERENCES management_addresses(address_id),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 2 AND 45),
    radio INTEGER NOT NULL CHECK(radio BETWEEN 1 AND 3)
) STRICT, WITHOUT ROWID"""
_STATIC_UNATTENDED_PLAN_PROJECTIONS=(
    ("unattended_plan_options",("site_id","syslog_enabled","period_seconds"),(0,)),
    ("unattended_plan_targets",("operation","position","device_id","address_id"),(2,3)),
)
_STATIC_UNATTENDED_MESH_PROJECTION=(("unattended_plan_mesh_targets",("position","device_id","address_id"),(1,2)),)
_STATIC_UNATTENDED_AC_PROJECTION = (("unattended_plan_ac_targets", ("position", "device_id", "address_id", "role", "address"), (1, 2)),)
_STATIC_UNATTENDED_SWITCH_PROJECTION = ((
    "unattended_plan_switch_targets", ("position", "operation", "device_id", "address_id", "role", "address"), (2, 3),
),)
_STATIC_UNATTENDED_DEDICATED_PROJECTION = ((
    DEDICATED_PLAN_TABLE, DEDICATED_PLAN_FIELDS, (2, 3, 4, 5),
),)
_STATIC_UNATTENDED_GENERATION_PROJECTION = ((PLAN_GENERATION_TABLE, ("site_id", "generation"), (0, 1)),)
_STATIC_UNATTENDED_RADIO_PROJECTION = ((MR_RADIO_PLAN_TABLE, ("position", *MR_RADIO_TARGET_FIELDS), (1, 2)),)


def _ac_plan_schema_present(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name='unattended_plan_ac_targets'").fetchone() is not None


def _switch_plan_schema_present(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name='unattended_plan_switch_targets'").fetchone() is not None


def _dedicated_plan_schema_present(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (DEDICATED_PLAN_TABLE,)).fetchone() is not None


def _plan_generation_schema_present(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (PLAN_GENERATION_TABLE,)).fetchone() is not None


def _radio_plan_schema_present(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name='unattended_plan_radio_targets'").fetchone() is not None


def _unattended_schema_present(db):
    from netconsole.repositories.v2_integer_foundation import _verify_exact_table
    names=dict(db.execute(
        "SELECT name,type FROM sqlite_schema WHERE name IN ('unattended_plan_options','unattended_plan_targets')"))
    if not names:
        if any(check(db) for check in (_ac_plan_schema_present, _switch_plan_schema_present,
                                       _dedicated_plan_schema_present, _plan_generation_schema_present,
                                       _radio_plan_schema_present)):
            raise ValueError("unattended endpoint targets require the base plan extension")
        return False
    if names!={"unattended_plan_options":"table","unattended_plan_targets":"table"}:
        raise ValueError("incomplete unattended plan Static extension")
    _verify_exact_table(db,"unattended_plan_options",_OPTIONS_DDL,"Static unattended plan options")
    target_sql=db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='unattended_plan_targets'").fetchone()[0]
    if target_sql not in {_TARGETS_DDL,_LEGACY_TARGETS_DDL}:
        raise ValueError("invalid unattended plan Static target schema")
    mesh_present=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_mesh_targets'").fetchone() is not None
    if mesh_present:_verify_exact_table(db,"unattended_plan_mesh_targets",_MESH_TARGETS_DDL,"Static unattended MR Mesh plan targets")
    if _ac_plan_schema_present(db):
        _verify_exact_table(db, "unattended_plan_ac_targets", _AC_TARGETS_DDL, "Static unattended AC plan targets")
    if _switch_plan_schema_present(db):
        _verify_exact_table(db, "unattended_plan_switch_targets", _SWITCH_TARGETS_DDL, "Static unattended switch plan targets")
    if _dedicated_plan_schema_present(db):
        _verify_exact_table(db, DEDICATED_PLAN_TABLE, _DEDICATED_TARGETS_DDL, "Static unattended dedicated plan targets")
    if _plan_generation_schema_present(db):
        _verify_exact_table(db, PLAN_GENERATION_TABLE, _GENERATION_DDL, "Static unattended plan generation")
    if _radio_plan_schema_present(db):
        _verify_exact_table(db, "unattended_plan_radio_targets", _RADIO_TARGETS_DDL, "Static unattended MR radio plan targets")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name IN ("
                  "'unattended_plan_options','unattended_plan_targets','unattended_plan_mesh_targets',"
                  "'unattended_plan_ac_targets','unattended_plan_switch_targets',?,?,?)",
                  (DEDICATED_PLAN_TABLE, PLAN_GENERATION_TABLE, "unattended_plan_radio_targets")).fetchone():
        raise ValueError("unexpected unattended plan Static trigger")
    return True


def _create_unattended_plan_schema(db, *, include_mesh=True, include_ac=False, include_switch=False,
                                   include_dedicated=False, include_generation=False, include_radio=False):
    if _unattended_schema_present(db):
        raise ValueError("unattended plan extension already exists")
    db.execute(_OPTIONS_DDL)
    db.execute(_TARGETS_DDL)
    if include_mesh:db.execute(_MESH_TARGETS_DDL)
    if include_ac:db.execute(_AC_TARGETS_DDL)
    if include_switch:db.execute(_SWITCH_TARGETS_DDL)
    if include_dedicated:db.execute(_DEDICATED_TARGETS_DDL)
    if include_generation:
        db.execute(_GENERATION_DDL)
    if include_radio:
        db.execute(_RADIO_TARGETS_DDL)
    _unattended_schema_present(db)


def unattended_plan_schema_present(site):
    with closing(site._open("static")) as db:
        return _unattended_schema_present(db)


def _read_plan_generation(db, site_id):
    if not _plan_generation_schema_present(db):
        return 1
    rows = db.execute(f"SELECT site_id,generation FROM {PLAN_GENERATION_TABLE} LIMIT 2").fetchall()
    if len(rows) != 1 or rows[0][0] != site_id or require_id(rows[0][1]) <= 1:
        raise ValueError("saved unattended plan generation is inconsistent")
    return rows[0][1]


def read_unattended_plan_generation(site) -> int:
    """Use the initial generation for existing sites until their first deletion."""
    with closing(site._open("static")) as db:
        db.execute("BEGIN")
        _unattended_schema_present(db)
        generation = _read_plan_generation(db, site.site_id)
    if callable(getattr(site, "active", None)) and not site.active():
        raise PermissionError("saved unattended plan lease ended")
    return generation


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
            if (row is None or row[1] not in {"PRIMARY","BACKUP"}
                    or active and (row[0] or management_address_is_closed(db, target["address_id"]))
                    or key=="mr_mesh_link" and row[2]!="mr"):
                raise ValueError("unattended device/address identity missing, mismatched or retired")
    optical_targets = plan.get(OPTICAL_PLAN_FIELD, ())
    optical_acs = tuple({"device_id": row["ac_id"], "address_id": row["ac_address_id"],
                         "role": row["role"], "address": row["ac_address"]} for row in optical_targets)
    for key, kind, targets in ((AC_PLAN_FIELD, "ac", plan.get(AC_PLAN_FIELD, ())),
                               (SWITCH_PLAN_FIELD, "switch", plan.get(SWITCH_PLAN_FIELD, ())),
                               (AC_MESH_PLAN_FIELD, "ac", plan.get(AC_MESH_PLAN_FIELD, ())),
                               (MR_RADIO_PLAN_FIELD, "mr", plan.get(MR_RADIO_PLAN_FIELD, ())),
                               (OPTICAL_PLAN_FIELD, "ac", optical_acs), (OPTICAL_PLAN_FIELD, "fit_ap", optical_targets)):
        for target in targets:
            row = db.execute(
                "SELECT d.retired,d.kind,a.role,a.address FROM devices d JOIN management_addresses a USING(device_id) "
                "WHERE d.device_id=? AND a.address_id=?", (target["device_id"], target["address_id"]),
            ).fetchone()
            if row is None or (not active and key in {AC_PLAN_FIELD, MR_RADIO_PLAN_FIELD} and row[1] != kind) or (
                active and (row != (0, kind, target["role"], target["address"])
                            or management_address_is_closed(db, target["address_id"]))
            ):
                raise ValueError(f"unattended {kind.upper()} endpoint unavailable")
            if active and key == OPTICAL_PLAN_FIELD:
                same_role = db.execute(
                    "SELECT address_id FROM management_addresses WHERE device_id=? AND role=?",
                    (target["device_id"], target["role"]),
                )
                if [address for address, in same_role if not management_address_is_closed(db, address)] != [target["address_id"]]:
                    raise ValueError("unattended optical target has an ambiguous current address role")
    if active:
        for target in optical_targets:
            if db.execute("SELECT ac_id FROM fit_ap_ac WHERE fit_ap_id=?", (target["device_id"],)).fetchone() != (target["ac_id"],):
                raise ValueError("unattended optical target AC assignment changed")


def _read_plan(db,site_id,*,present):
    if not present:
        return None
    _read_plan_generation(db, site_id)
    options=db.execute("SELECT site_id,syslog_enabled,period_seconds FROM unattended_plan_options LIMIT 2").fetchall()
    rows=db.execute("SELECT operation,position,device_id,address_id FROM unattended_plan_targets ORDER BY operation,position LIMIT 129").fetchall()
    ac_rows = db.execute("SELECT position,device_id,address_id,role,address FROM unattended_plan_ac_targets "
                         "ORDER BY position LIMIT 65").fetchall() if _ac_plan_schema_present(db) else ()
    switch_rows = db.execute(
        "SELECT position,operation,device_id,address_id,role,address FROM unattended_plan_switch_targets ORDER BY position LIMIT 5"
    ).fetchall() if _switch_plan_schema_present(db) else ()
    dedicated_rows = db.execute(
        f"SELECT operation,position,{','.join(OPTICAL_TARGET_FIELDS)} FROM {DEDICATED_PLAN_TABLE} "
        "ORDER BY operation,position LIMIT ?", (DEDICATED_TARGET_LIMIT + 1,),
    ).fetchall() if _dedicated_plan_schema_present(db) else ()
    radio_rows = db.execute(
        "SELECT position,device_id,address_id,role,address,radio FROM unattended_plan_radio_targets ORDER BY position LIMIT 2"
    ).fetchall() if _radio_plan_schema_present(db) else ()
    mesh_present = db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_mesh_targets'",
    ).fetchone() is not None
    mesh_rows = db.execute("SELECT position,device_id,address_id FROM unattended_plan_mesh_targets ORDER BY position LIMIT 3").fetchall() if mesh_present else ()
    if len(dedicated_rows) > DEDICATED_TARGET_LIMIT:
        raise ValueError("saved unattended dedicated targets exceed the target limit")
    if not options:
        if rows or mesh_rows or ac_rows or switch_rows or dedicated_rows or radio_rows:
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
    if len(mesh_rows) > 2:
        raise ValueError("unattended MR Mesh target limit exceeded")
    for position, device, address in mesh_rows:
        if position != len(result["mr_mesh_link"]):
            raise ValueError("unattended MR Mesh target positions are not continuous")
        result["mr_mesh_link"].append({"device_id": device, "address_id": address})
    if ac_rows:
        selected = []
        for position, device, address_id, role, address in ac_rows:
            if position != len(selected):
                raise ValueError("unattended AC target positions are not continuous")
            selected.append({"device_id": device, "address_id": address_id, "role": role, "address": address})
        result[AC_PLAN_FIELD] = selected
    if switch_rows:
        selected = []
        for position, operation, device_id, address_id, role, address in switch_rows:
            if position != len(selected):
                raise ValueError("unattended switch target positions are not continuous")
            selected.append({"operation": operation, "device_id": device_id, "address_id": address_id, "role": role, "address": address})
        result[SWITCH_PLAN_FIELD] = selected
    result.update(dedicated_plan_targets(dict(zip(DEDICATED_PLAN_FIELDS, row, strict=True)) for row in dedicated_rows))
    if len(radio_rows) > 1:
        raise ValueError("saved unattended MR radio target limit exceeded")
    if radio_rows:
        position, *target = radio_rows[0]
        if position != 0:
            raise ValueError("unattended MR radio target position is not zero")
        result[MR_RADIO_PLAN_FIELD] = [dict(zip(MR_RADIO_TARGET_FIELDS, target, strict=True))]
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
    db.execute("DELETE FROM unattended_plan_options")
    db.execute("INSERT INTO unattended_plan_options VALUES (?,?,?)",
        (plan["site_id"],int(plan["syslog_enabled"]),plan["period_seconds"]))
    for operation in OPERATIONS:
        if operation=="MR_MESH_LINK":continue
        db.executemany("INSERT INTO unattended_plan_targets VALUES (?,?,?,?)",
            ((operation,pos,t["device_id"],t["address_id"]) for pos,t in enumerate(plan[operation.lower()])))
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_mesh_targets'").fetchone():
        db.execute("DELETE FROM unattended_plan_mesh_targets")
        db.executemany("INSERT INTO unattended_plan_mesh_targets VALUES (?,?,?)",
            ((pos,t["device_id"],t["address_id"]) for pos,t in enumerate(plan["mr_mesh_link"])))
    elif plan["mr_mesh_link"]:
        raise ValueError("unattended MR Mesh plan requires its Static extension")
    if _ac_plan_schema_present(db):
        db.execute("DELETE FROM unattended_plan_ac_targets")
        db.executemany("INSERT INTO unattended_plan_ac_targets VALUES (?,?,?,?,?)", (
            (position, target["device_id"], target["address_id"], target["role"], target["address"])
            for position, target in enumerate(plan.get(AC_PLAN_FIELD, ()))
        ))
    if _switch_plan_schema_present(db):
        db.execute("DELETE FROM unattended_plan_switch_targets")
        db.executemany("INSERT INTO unattended_plan_switch_targets VALUES (?,?,?,?,?,?)", (
            (position, target["operation"], target["device_id"], target["address_id"], target["role"], target["address"])
            for position, target in enumerate(plan.get(SWITCH_PLAN_FIELD, ()))
        ))
    elif plan.get(SWITCH_PLAN_FIELD):
        raise ValueError("unattended switch plan requires its Static extension")
    if _dedicated_plan_schema_present(db):
        db.execute(f"DELETE FROM {DEDICATED_PLAN_TABLE}")
        db.executemany(f"INSERT INTO {DEDICATED_PLAN_TABLE} VALUES (?,?,?,?,?,?,?,?,?)", (
            (operation, position, *(target.get(key) for key in OPTICAL_TARGET_FIELDS))
            for source, operation in ((OPTICAL_PLAN_FIELD, "FIT_AP_OPTICAL"), (AC_MESH_PLAN_FIELD, "AC_MESH_LINK"))
            for position, target in enumerate(plan.get(source, ()))
        ))
    elif OPTICAL_PLAN_FIELD in plan or AC_MESH_PLAN_FIELD in plan:
        raise ValueError("unattended dedicated plan requires its Static extension")
    if _radio_plan_schema_present(db):
        db.execute("DELETE FROM unattended_plan_radio_targets")
        db.executemany("INSERT INTO unattended_plan_radio_targets VALUES (?,?,?,?,?,?)", (
            (position, *(target[field] for field in MR_RADIO_TARGET_FIELDS))
            for position, target in enumerate(plan.get(MR_RADIO_PLAN_FIELD, ()))
        ))
    elif plan.get(MR_RADIO_PLAN_FIELD):
        raise ValueError("unattended MR radio plan requires its Static extension")


def save_unattended_plan(site,plan,expected_digest):
    """Called only under explicit native Static writer intent + first backup."""
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite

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
            _create_unattended_plan_schema(db, include_ac=AC_PLAN_FIELD in plan, include_switch=SWITCH_PLAN_FIELD in plan,
                                           include_dedicated=OPTICAL_PLAN_FIELD in plan or AC_MESH_PLAN_FIELD in plan,
                                           include_radio=MR_RADIO_PLAN_FIELD in plan)
        elif db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='unattended_plan_mesh_targets'").fetchone() is None:
            db.execute(_MESH_TARGETS_DDL)
        if AC_PLAN_FIELD in plan and not _ac_plan_schema_present(db):
            db.execute(_AC_TARGETS_DDL)
        if SWITCH_PLAN_FIELD in plan and not _switch_plan_schema_present(db):
            db.execute(_SWITCH_TARGETS_DDL)
        if (OPTICAL_PLAN_FIELD in plan or AC_MESH_PLAN_FIELD in plan) and not _dedicated_plan_schema_present(db):
            db.execute(_DEDICATED_TARGETS_DDL)
        if MR_RADIO_PLAN_FIELD in plan and not _radio_plan_schema_present(db):
            db.execute(_RADIO_TARGETS_DDL)
        if prior!=plan:
            _replace_plan(db,plan)
        if _read_plan(db,site.site_id,present=True)!=plan:
            raise ValueError("saved unattended plan readback differs")
        if isinstance(site, PersistentIntegerSite):
            site._export_complete_static_snapshot(connection=db)
    return plan


def delete_unattended_plan(site, expected_digest, expected_generation) -> int:
    """Delete the selected plan and consume its generation in one Static commit."""
    from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite

    if type(expected_digest) is not str or not re.fullmatch("[0-9a-f]{64}", expected_digest):
        raise ValueError("invalid unattended plan revision")
    expected_generation = require_id(expected_generation)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        present = _unattended_schema_present(db)
        prior = _read_plan(db, site.site_id, present=present)
        current = _read_plan_generation(db, site.site_id)
        if prior is None or plan_digest(prior) != expected_digest or current != expected_generation:
            raise ValueError("saved unattended plan changed; refresh before deleting")
        following = require_id(current + 1)
        projections = (_STATIC_UNATTENDED_PLAN_PROJECTIONS + _STATIC_UNATTENDED_MESH_PROJECTION
                       + _STATIC_UNATTENDED_AC_PROJECTION + _STATIC_UNATTENDED_SWITCH_PROJECTION
                       + _STATIC_UNATTENDED_DEDICATED_PROJECTION + _STATIC_UNATTENDED_RADIO_PROJECTION)
        tables = {name for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        for table, _, _ in reversed(projections):
            if table in tables:
                db.execute(f"DELETE FROM {table}")
        if not _plan_generation_schema_present(db):
            db.execute(_GENERATION_DDL)
        db.execute(f"INSERT INTO {PLAN_GENERATION_TABLE} VALUES (?,?) "
                   "ON CONFLICT(site_id) DO UPDATE SET generation=excluded.generation", (site.site_id, following))
        if _read_plan(db, site.site_id, present=True) is not None or _read_plan_generation(db, site.site_id) != following:
            raise ValueError("deleted unattended plan readback differs")
        if isinstance(site, PersistentIntegerSite):
            site._export_complete_static_snapshot(connection=db)
    return following
