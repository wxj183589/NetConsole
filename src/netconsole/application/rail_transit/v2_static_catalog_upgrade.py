"""Versioned additive-only complete V2 Static upgrade.

Both peers must have the exact preceding canonical Static snapshot. A standard
first-site snapshot is not an upgrade instruction. No existing record, ID,
source binding, history, task, or Raw is overwritten or deleted.
"""
from contextlib import closing
from hashlib import sha256
import json
import re

from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.core.v2_static_snapshot_validation import MAX_SNAPSHOT_BYTES, preflight_static_snapshot
from netconsole.repositories import v2_integer_foundation as foundation

MAX_UPGRADE_BYTES=MAX_SNAPSHOT_BYTES+2048
_KIND="netconsole-v2-static-upgrade"
_FIELDS={"kind","schema","site_id","base_snapshot_sha256","target_snapshot_sha256","target"}
_ALLOCATED={"organizations","devices","management_addresses","ports","rail_segments","vehicles"}
_FIXED={"site_profile","syslog_settings","organization_retirements"}


def _canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()


def _projections():
    return (foundation._STATIC_EXPORT_PROJECTIONS+foundation._STATIC_RAIL_PROJECTIONS
            +foundation._STATIC_SITE_PROJECTIONS+foundation._STATIC_COLLECTION_PROJECTIONS
            +foundation._STATIC_METADATA_PROJECTIONS+foundation._STATIC_ORG_RETIREMENT_PROJECTIONS)


def _row_key(table,row,columns):
    return (row[columns[0]],row[columns[1]]) if table=="fit_ap_segments" else (row[columns[0]],)


def compare_additive_static(base:bytes,target:bytes,*,site_id:int):
    previous=preflight_static_snapshot(base,expected_site_id=site_id)
    following=preflight_static_snapshot(target,expected_site_id=site_id)
    if not previous.records.get("site_profile") or set(previous.records)!=set(following.records):
        raise ValueError("Static upgrade requires identical complete schema; explicit extension activation is separate")
    delta={}
    for table,columns,_ in _projections():
        if table not in previous.records:
            continue
        old={_row_key(table,row,columns):row for row in previous.records[table]}
        new={_row_key(table,row,columns):row for row in following.records[table]}
        if any(new.get(key)!=row for key,row in old.items()):
            raise ValueError("Static upgrade cannot modify or omit an existing resource")
        delta[table]=[row for key,row in new.items() if key not in old]
        if table in _FIXED and delta[table]:
            raise ValueError("Static upgrade cannot alter existing site configuration or retirement history")
        if table in _ALLOCATED and any(row[columns[0]]<=max((key[0] for key in old),default=0) for row in delta[table]):
            raise ValueError("Static upgrade cannot fill historical integer ID gaps")
    new_devices={row["device_id"] for row in delta.get("devices",())}
    seen_orgs=set()
    for row in previous.records["organizations"]:
        seen_orgs.add((row["parent_org_id"],row["kind"],row["name"]))
    for row in delta.get("organizations",()):
        key=(row["parent_org_id"],row["kind"],row["name"])
        if key in seen_orgs:
            raise ValueError("Static upgrade new organization duplicates an existing business identity")
        seen_orgs.add(key)
    addresses={row["device_id"]:{} for row in following.records["devices"]}
    for row in following.records["management_addresses"]:
        addresses[row["device_id"]][row["role"]]=row["address"]
    def device_key(row):
        return (row["kind"],row["org_id"],row["name"],
                addresses[row["device_id"]].get("PRIMARY"),addresses[row["device_id"]].get("BACKUP"))
    identities={device_key(row) for row in previous.records["devices"]}
    for row in delta.get("devices",()):
        key=device_key(row)
        if key in identities:
            raise ValueError("Static upgrade new device duplicates an existing business identity")
        identities.add(key)
    if any(row["retired"] for row in delta.get("devices",())):
        raise ValueError("new device upgrade rows must be active")
    for table in ("fit_ap_ac","fit_ap_segments"):
        if any(row["fit_ap_id"] not in new_devices for row in delta.get(table,())):
            raise ValueError("Static upgrade cannot change associations of an existing FIT-AP")
    if any(row["device_id"] not in new_devices for row in delta.get("device_metadata",())):
        raise ValueError("Static upgrade cannot add or rewrite an independent existing device confirmation")
    roles=set()
    for row in following.records["management_addresses"]:
        key=(row["device_id"],row["role"])
        if key in roles:
            raise ValueError("Static upgrade requires unique management address roles")
        roles.add(key)
    if not any(delta.values()):
        raise ValueError("Static upgrade contains no new resources")
    return previous,following,delta


def create_static_upgrade(base:bytes,target:bytes,*,site_id:int)->bytes:
    compare_additive_static(base,target,site_id=site_id)
    raw=_canonical({"kind":_KIND,"schema":1,"site_id":encode_id(site_id),
        "base_snapshot_sha256":sha256(base).hexdigest(),"target_snapshot_sha256":sha256(target).hexdigest(),
        "target":json.loads(target)})
    if len(raw)>MAX_UPGRADE_BYTES:
        raise ValueError("Static upgrade exceeds bounded package size")
    return raw


def read_static_upgrade(raw:bytes,*,site_id:int):
    if type(raw) is not bytes or not 0<len(raw)<=MAX_UPGRADE_BYTES:
        raise ValueError("Static upgrade bytes exceed bound")
    try:
        value=json.loads(raw)
        if _canonical(value)!=raw:
            raise ValueError("noncanonical upgrade")
    except (ValueError,TypeError,UnicodeError,RecursionError) as exc:
        raise ValueError("invalid Static version upgrade package") from exc
    if (type(value) is not dict or set(value)!=_FIELDS or value["kind"]!=_KIND
        or type(value["schema"]) is not int or value["schema"]!=1 or decode_id(value["site_id"])!=site_id
        or any(type(value[key]) is not str or not re.fullmatch(r"[0-9a-f]{64}",value[key])
               for key in ("base_snapshot_sha256","target_snapshot_sha256"))):
        raise ValueError("exact versioned Static upgrade for selected site required")
    target=_canonical(value["target"])
    if sha256(target).hexdigest()!=value["target_snapshot_sha256"]:
        raise ValueError("Static upgrade target digest differs")
    preflight_static_snapshot(target,expected_site_id=site_id)
    return value["base_snapshot_sha256"],value["target_snapshot_sha256"],target


def _verify_rows(db,records):
    for table,columns,_ in _projections():
        if table not in records:
            continue
        order=",".join(columns[:2]) if table=="fit_ap_segments" else columns[0]
        expected=[tuple(row[col] for col in columns) for row in records[table]]
        if db.execute(f"SELECT {','.join(columns)} FROM {table} ORDER BY {order}").fetchall()!=expected:
            raise ValueError("Static upgrade exact transactional resource readback differs")


def apply_static_upgrade(site,raw:bytes,*,expected_base:str):
    """Caller owns ordinary native stopped writer; update only new Static rows."""
    from netconsole.backend.v2_persistent_catalog_writer import _static_snapshot
    site_id=require_id(site.site_id)
    base_digest,target_digest,target=read_static_upgrade(raw,site_id=site_id)
    base=_static_snapshot(site)
    if sha256(base).hexdigest()!=base_digest or base_digest!=expected_base:
        raise ValueError("Static upgrade requires the exact preceding enrolled snapshot")
    previous,following,delta=compare_additive_static(base,target,site_id=site_id)
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        db.execute("PRAGMA defer_foreign_keys=ON")
        _verify_rows(db,previous.records)
        highwater=dict(db.execute("SELECT name,seq FROM sqlite_sequence"))
        for table,columns,_ in _projections():
            rows=delta.get(table,())
            if table in _ALLOCATED and any(row[columns[0]]<=highwater.get(table,0) for row in rows):
                raise ValueError("Static upgrade would reuse a consumed integer ID")
            if rows:
                db.executemany(f"INSERT INTO {table}({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                               [tuple(row[col] for col in columns) for row in rows])
        _verify_rows(db,following.records)
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None or db.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
            raise ValueError("upgraded Static database integrity check failed")
    if sha256(_static_snapshot(site)).hexdigest()!=target_digest:
        raise ValueError("upgraded Static canonical snapshot differs")
    return {table:len(rows) for table,rows in delta.items() if rows}
