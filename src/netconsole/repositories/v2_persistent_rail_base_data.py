"""Native site-scoped rail base resources: no inferred station order or vehicle facts."""

from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime

from netconsole.core.v2_history_index_scope import history_epoch_millis
from netconsole.core.v2_integer_identity import encode_id
from netconsole.core.v2_static_snapshot_validation import MAX_VEHICLE_OPERATING_REFERENCES
from netconsole.repositories.v2_integer_foundation import (
    DeviceEditConflict, VEHICLE_OPERATING_SCOPE_PROJECTIONS, _management_address, _name,
    create_vehicle_operating_scope_schema, vehicle_operating_scope_schema_present,
)
from netconsole.repositories.v2_persistent_device_batch import (
    BatchScopeChanged,
    _id,
    _validate_destination,
)
from netconsole.repositories.v2_persistent_management_address import (
    active_management_address_filter, management_address_has_role, read_management_address_period,
)
from netconsole.repositories.v2_persistent_rail_placement import _has_organization_retirements

_MAX=5000


class VehicleOperatingScopeSchemaRequired(ValueError):
    """The authorized Catalog writer must back up Static before first activation."""


@dataclass(frozen=True, slots=True)
class VehicleOperatingScope:
    station_ids: tuple[int, ...] = ()
    segment_ids: tuple[int, ...] = ()

    def wire(self):
        return {
            "station_ids": [encode_id(value) for value in self.station_ids],
            "segment_ids": [encode_id(value) for value in self.segment_ids],
        }


def decode_vehicle_operating_scope(value: object) -> VehicleOperatingScope:
    if type(value) is not dict or set(value) != {"station_ids", "segment_ids"}:
        raise ValueError("exact vehicle operating station and segment IDs required")

    def ids(items):
        if type(items) is not list or len(items) > MAX_VEHICLE_OPERATING_REFERENCES:
            raise ValueError("vehicle operating scope exceeds its reference limit")
        distinct = {_id(item) for item in items}
        if len(distinct) != len(items):
            raise ValueError("vehicle operating scope IDs must be unique")
        return tuple(sorted(distinct))

    return VehicleOperatingScope(ids(value["station_ids"]), ids(value["segment_ids"]))


def _vehicle_operating_scope(db, vehicle_id, present):
    if not present:
        return VehicleOperatingScope()
    return VehicleOperatingScope(*(tuple(row[0] for row in db.execute(
        f"SELECT {column} FROM {table} WHERE vehicle_id=? ORDER BY {column} LIMIT ?",
        (vehicle_id, MAX_VEHICLE_OPERATING_REFERENCES + 1),
    )) for table, (_, column), _ in VEHICLE_OPERATING_SCOPE_PROJECTIONS))


def _replace_vehicle_operating_scope(db, vehicle_id, scope, *, present, allow_schema):
    active = ""
    if _has_organization_retirements(db):
        active = "AND NOT EXISTS (SELECT 1 FROM organization_retirements r WHERE r.org_id=o.org_id)"
    active_stations = f"SELECT o.org_id FROM organizations o WHERE o.kind='station' {active}"
    if scope.station_ids or scope.segment_ids:
        stations = {row[0] for row in db.execute(active_stations)}
        segments = {segment for segment, start, end in db.execute("SELECT segment_id,from_org_id,to_org_id FROM rail_segments")
                    if start in stations and end in stations}
        if not stations.issuperset(scope.station_ids) or not segments.issuperset(scope.segment_ids):
            raise BatchScopeChanged("vehicle operating scope requires active registered station and segment identities")
        if not present:
            if not allow_schema:
                raise VehicleOperatingScopeSchemaRequired("vehicle operating scope requires approved Static schema activation")
            create_vehicle_operating_scope_schema(db)
            present = True
    if present:
        for (table, (_, column), _), selected in zip(
            VEHICLE_OPERATING_SCOPE_PROJECTIONS, (scope.station_ids, scope.segment_ids), strict=True,
        ):
            db.execute(f"DELETE FROM {table} WHERE vehicle_id=?", (vehicle_id,))
            if db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] + len(selected) > MAX_VEHICLE_OPERATING_REFERENCES:
                raise ValueError("vehicle operating scope exceeds its reference limit")
            db.executemany(f"INSERT INTO {table}(vehicle_id,{column}) VALUES (?,?)",
                           ((vehicle_id, target) for target in selected))
    if _vehicle_operating_scope(db, vehicle_id, present) != scope:
        raise BatchScopeChanged("vehicle operating scope readback mismatch")

def roll_vehicle_device_address_assignment(db, device_id, role, old_id, new_id, changed_at_ns, *, new_role=None):
    """Keep the reviewed vehicle assignment across an MR address or role cutover."""
    from netconsole.repositories.v2_integer_foundation import _verify_vehicle_assignment_schema

    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='vehicle_device_address_assignments'").fetchone() is None:
        return
    _verify_vehicle_assignment_schema(db)
    changed_ms, submillis = divmod(changed_at_ns, 1_000_000)

    def utc_millis(epoch_ms):
        seconds, millis = divmod(epoch_ms, 1000)
        return datetime.fromtimestamp(seconds, UTC).replace(microsecond=millis * 1000).isoformat(
            timespec="milliseconds",
        ).replace("+00:00", "Z")

    # Exact address ID and role distinguish observations in the cutover millisecond.
    successor_start = utc_millis(changed_ms)
    predecessor_end = utc_millis(changed_ms + bool(submillis))
    affected = db.execute(
        """SELECT assignment_id,vehicle_id,effective_from,effective_until FROM vehicle_device_address_assignments
           WHERE device_id=? AND address_id=? AND role=? AND (effective_until IS NULL OR effective_until>?) LIMIT 2""",
        (device_id, old_id, role, successor_start),
    ).fetchall()
    if not affected:
        return
    if len(affected) != 1 or affected[0][2] >= successor_start:
        raise DeviceEditConflict("resolve future or conflicting vehicle assignments for this MR address before changing it")
    assignment, vehicle, _, finish = affected[0]
    if db.execute("SELECT 1 FROM vehicle_device_address_assignments LIMIT 1 OFFSET ?", (_MAX - 1,)).fetchone():
        raise DeviceEditConflict("rail base-data workspace limit exceeded")
    if finish is None or finish > predecessor_end:
        db.execute("UPDATE vehicle_device_address_assignments SET effective_until=? WHERE assignment_id=?",
                   (predecessor_end, assignment))
    db.execute(
        """INSERT INTO vehicle_device_address_assignments
           (vehicle_id,device_id,address_id,role,effective_from,effective_until) VALUES (?,?,?,?,?,?)""",
        (vehicle, device_id, new_id, new_role or role, successor_start, finish),
    )


def read_vehicle_role_window_assignments(site, *, vehicle_id: int, role: str, start: str, before: str):
    """Read a bounded exact vehicle/address-role manifest, including retired endpoints."""
    from netconsole.core.v2_integer_identity import require_id
    from netconsole.core.v2_history_index_scope import history_utc_millis
    from netconsole.repositories.v2_integer_foundation import _verify_vehicle_assignment_schema

    require_id(vehicle_id)
    if role not in {"PRIMARY", "BACKUP"}:
        raise ValueError("exact vehicle address role required")
    with site.transaction_guard(), closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        _verify_vehicle_assignment_schema(db)
        rows = db.execute("""SELECT a.assignment_id,a.vehicle_id,v.fleet_code,a.device_id,a.address_id,a.role,
                   a.effective_from,a.effective_until
            FROM vehicle_device_address_assignments a JOIN vehicles v USING(vehicle_id)
            WHERE a.vehicle_id=? AND a.role=? AND a.effective_from<?
              AND (a.effective_until IS NULL OR a.effective_until>?)
            ORDER BY a.effective_from,a.assignment_id LIMIT 9""", (vehicle_id, role, before, start)).fetchall()
        if len(rows) > 8:
            raise ValueError("vehicle role window exceeds 8 assignments")
        for row in rows:
            for value in (row[0], row[1], row[3], row[4]):
                require_id(value)
            if (history_utc_millis(row[6]) != row[6]
                    or row[7] is not None and history_utc_millis(row[7]) != row[7]):
                raise ValueError("noncanonical vehicle role assignment interval")
            lower, upper = max(start, row[6]), min(before, row[7] or before)
            conflict = db.execute("""SELECT 1 FROM vehicle_device_address_assignments
                WHERE assignment_id<>? AND device_id=? AND address_id=? AND role=?
                AND effective_from<? AND (effective_until IS NULL OR effective_until>?) LIMIT 1""",
                (row[0], row[3], row[4], role, upper, lower)).fetchone()
            if conflict:
                raise ValueError("vehicle role window has conflicting endpoint assignments")
    keys = ("assignment_id", "vehicle_id", "fleet_code", "device_id", "address_id", "role", "effective_from", "effective_until")
    return tuple(dict(zip(keys, row, strict=True)) for row in rows)


def read_vehicle_device_address_assignments(
    site, *, device_id: int, address_id: int, role: str, first_received_utc: str, last_received_utc: str,
    include_address_period: bool = False,
):
    """Read assignments overlapping the observation times on one exact History page."""
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        present = db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'"
        ).fetchone()
        if present is None:
            return ()
        rows = db.execute(
            """SELECT a.vehicle_id, v.fleet_code, a.device_id, a.address_id, a.role,
                      a.effective_from, a.effective_until
               FROM vehicle_device_address_assignments a INDEXED BY vehicle_assignment_range
               LEFT JOIN vehicles v ON v.vehicle_id = a.vehicle_id
               WHERE a.device_id = ? AND a.address_id = ? AND a.role = ?
                 AND a.effective_from <= ? AND (a.effective_until IS NULL OR a.effective_until > ?)""",
            (device_id, address_id, role, last_received_utc, first_received_utc),
        ).fetchall()
        period_fields = {}
        if include_address_period:
            binding = db.execute(
                "SELECT device_id,role FROM management_addresses WHERE address_id=?", (address_id,),
            ).fetchone()
            period_fields["address_period"] = (
                read_management_address_period(db, address_id)
                if binding and binding[0] == device_id and management_address_has_role(db, address_id, binding[1], role) else None
            )
    return tuple({
        "vehicle_id": row[0], "fleet_code": row[1], "device_id": row[2], "address_id": row[3],
        "role": row[4], "effective_from": row[5], "effective_until": row[6],
        **period_fields,
    } for row in rows)

def add_vehicle_device_address_assignment(
    site, *, vehicle_id: int, device_id: int, address_id: int, role: str, expected_address: str, effective_from: str,
) -> int:
    from netconsole.core.v2_integer_identity import require_id
    from netconsole.repositories.v2_integer_foundation import _verify_vehicle_assignment_schema
    vehicle_id, device_id, address_id = require_id(vehicle_id), require_id(device_id), require_id(address_id)
    if type(role) is not str or role not in ("PRIMARY", "BACKUP"):
        raise ValueError("exact MR address role required")
    if not expected_address or _management_address(expected_address) != expected_address:
        raise ValueError("canonical expected MR address required")
    if type(effective_from) is not str or len(effective_from) != 24 or not effective_from.endswith("Z"):
        raise ValueError("vehicle assignment start must be canonical UTC milliseconds")
    try:
        if datetime.fromisoformat(effective_from[:-1] + "+00:00").isoformat(timespec="milliseconds") != effective_from[:-1] + "+00:00":
            raise ValueError
    except ValueError as exc:
        raise ValueError("vehicle assignment start must be canonical UTC milliseconds") from exc
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        present = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'").fetchone()
        if present is None:
            raise ValueError("vehicle MR assignments are unavailable in this Static schema")
        _verify_vehicle_assignment_schema(db)
        target = db.execute("""SELECT d.kind,m.role,d.retired,m.address FROM devices d
            JOIN management_addresses m ON m.device_id=d.device_id WHERE d.device_id=? AND m.address_id=?""", (device_id, address_id)).fetchone()
        if target is None or target[:2] != ("mr", role) or db.execute("SELECT 1 FROM vehicles WHERE vehicle_id=?", (vehicle_id,)).fetchone() is None:
            raise ValueError("vehicle assignment requires exact registered vehicle and MR address identity")
        if target[2]:
            raise BatchScopeChanged("selected MR device retired; refresh before assigning its address")
        if target[3] != expected_address:
            raise BatchScopeChanged("selected MR address changed; refresh before assigning it")
        period = read_management_address_period(db, address_id)
        if period is not None and (period[1] is not None
                or history_epoch_millis(effective_from) < period[0] // 1_000_000):
            raise BatchScopeChanged("vehicle assignment requires a current MR address and its effective period")
        if db.execute("""SELECT 1 FROM vehicle_device_address_assignments
            WHERE device_id=? AND address_id=? AND role=?
              AND (effective_until IS NULL OR effective_until>?) LIMIT 1""",
            (device_id, address_id, role, effective_from)).fetchone():
            raise BatchScopeChanged("MR address already has an assignment at this effective time")
        if db.execute("SELECT 1 FROM vehicle_device_address_assignments LIMIT 1 OFFSET ?", (_MAX - 1,)).fetchone():
            raise ValueError("rail base-data workspace limit exceeded")
        cursor = db.execute("""INSERT INTO vehicle_device_address_assignments
            (vehicle_id,device_id,address_id,role,effective_from,effective_until) VALUES (?,?,?,?,?,NULL)""",
            (vehicle_id, device_id, address_id, role, effective_from))
        return cursor.lastrowid

def close_vehicle_device_address_assignment(site, *, assignment_id: int, expected_effective_until: str | None, effective_until: str) -> None:
    from netconsole.core.v2_integer_identity import require_id
    from netconsole.repositories.v2_integer_foundation import _verify_vehicle_assignment_schema
    assignment_id = require_id(assignment_id)
    def timestamp(value):
        if type(value) is not str or len(value) != 24 or not value.endswith("Z"):
            raise ValueError("vehicle assignment end must be canonical UTC milliseconds")
        try:
            if datetime.fromisoformat(value[:-1] + "+00:00").isoformat(timespec="milliseconds") != value[:-1] + "+00:00":
                raise ValueError
        except ValueError as exc:
            raise ValueError("vehicle assignment end must be canonical UTC milliseconds") from exc
        return value
    effective_until = timestamp(effective_until)
    if expected_effective_until is not None:
        expected_effective_until = timestamp(expected_effective_until)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _verify_vehicle_assignment_schema(db)
        current = db.execute("SELECT device_id,address_id,role,effective_from,effective_until FROM vehicle_device_address_assignments WHERE assignment_id=?", (assignment_id,)).fetchone()
        if current is None or current[4] != expected_effective_until:
            raise BatchScopeChanged("vehicle assignment changed; refresh")
        device_id,address_id,role,effective_from,_ = current
        if effective_until <= effective_from:
            raise ValueError("vehicle assignment interval must be non-empty")
        period = read_management_address_period(db, address_id)
        if period is not None and period[1] is not None and history_epoch_millis(effective_until) > (
            period[1] + 999_999
        ) // 1_000_000:
            raise BatchScopeChanged("vehicle assignment end cannot follow MR address close")
        if db.execute("""SELECT 1 FROM vehicle_device_address_assignments
            WHERE assignment_id<>? AND device_id=? AND address_id=? AND role=?
              AND effective_from < ? AND (effective_until IS NULL OR effective_until > ?) LIMIT 1""",
            (assignment_id,device_id,address_id,role,effective_until,effective_from)).fetchone():
            raise BatchScopeChanged("MR address assignment interval conflicts with another vehicle")
        if db.execute("UPDATE vehicle_device_address_assignments SET effective_until=? WHERE assignment_id=? AND effective_until IS ?", (effective_until,assignment_id,expected_effective_until)).rowcount != 1:
            raise BatchScopeChanged("vehicle assignment changed before update")

def read_rail_base_data(site):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        active_only = ""
        if _has_organization_retirements(db):
            active_only = "AND NOT EXISTS (SELECT 1 FROM organization_retirements r WHERE r.org_id=o.org_id)"
        homes = db.execute(f"""SELECT o.org_id,o.name,o.kind,o.parent_org_id,p.name FROM organizations o
            LEFT JOIN organizations p ON p.org_id=o.parent_org_id
            WHERE o.kind IN ('depot','parking_yard') {active_only}
            ORDER BY o.org_id LIMIT ?""", (_MAX+1,)).fetchall()
        stations = db.execute(f"""SELECT o.org_id,o.name,o.parent_org_id,p.name FROM organizations o
            LEFT JOIN organizations p ON p.org_id=o.parent_org_id
            WHERE o.kind='station' {active_only}
            ORDER BY o.org_id LIMIT ?""", (_MAX+1,)).fetchall()
        profile=db.execute("SELECT display_name FROM site_profile WHERE site_id=?",(site.site_id,)).fetchone()
        segments=db.execute("SELECT segment_id,from_org_id,to_org_id,direction FROM rail_segments ORDER BY segment_id LIMIT ?",(_MAX+1,)).fetchall()
        vehicles=db.execute("SELECT vehicle_id,fleet_code,home_org_id FROM vehicles ORDER BY vehicle_id LIMIT ?",(_MAX+1,)).fetchall()
        active_address = active_management_address_filter(db)
        mr_addresses=db.execute("""SELECT d.device_id,d.name,a.address_id,a.address,a.role FROM devices d
            JOIN management_addresses a ON a.device_id=d.device_id WHERE d.kind='mr' AND d.retired=0"""
            + active_address + " ORDER BY d.device_id,a.address_id LIMIT ?", (_MAX+1,)).fetchall()
        assignment_table=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='vehicle_device_address_assignments'").fetchone() is not None
        assignments=[]
        if assignment_table:
            from netconsole.repositories.v2_integer_foundation import _verify_vehicle_assignment_schema
            _verify_vehicle_assignment_schema(db)
            assignments=db.execute("""SELECT a.assignment_id,a.vehicle_id,v.fleet_code,a.device_id,d.name,a.address_id,m.address,a.role,a.effective_from,a.effective_until
                FROM vehicle_device_address_assignments a
                JOIN vehicles v ON v.vehicle_id=a.vehicle_id
                JOIN devices d ON d.device_id=a.device_id AND d.kind='mr'
                JOIN management_addresses m ON m.address_id=a.address_id AND m.device_id=a.device_id
                ORDER BY a.assignment_id LIMIT ?""",(_MAX+1,)).fetchall()
        if max(map(len,(homes,stations,segments,vehicles,assignments,mr_addresses)))>_MAX:raise ValueError("rail base-data workspace limit exceeded")
        names={r[0]:r[1] for r in stations};home_names={r[0]:r[1] for r in homes}
        if any(a not in names or b not in names for _,a,b,_ in segments) or any(h is not None and h not in home_names for _,_,h in vehicles):raise ValueError("rail resource references invalid")
        operating = [{}, {}]
        if vehicle_operating_scope_schema_present(db):
            vehicle_ids = {row[0] for row in vehicles}
            for (table, (_, column), _), members, targets in zip(
                VEHICLE_OPERATING_SCOPE_PROJECTIONS, operating, (names, {row[0] for row in segments}), strict=True,
            ):
                rows = db.execute(f"SELECT vehicle_id,{column} FROM {table} ORDER BY vehicle_id,{column} LIMIT ?",
                                  (MAX_VEHICLE_OPERATING_REFERENCES + 1,)).fetchall()
                if len(rows) > MAX_VEHICLE_OPERATING_REFERENCES or any(v not in vehicle_ids or t not in targets for v, t in rows):
                    raise ValueError("vehicle operating scope references invalid")
                for vehicle, target in rows:
                    members.setdefault(vehicle, []).append(encode_id(target))
    parent_names={r[0]:r[3] for r in stations}
    return {"site_name":None if profile is None else profile[0],"stations":[{"org_id":encode_id(i),"name":n,"parent_org_id":None if p is None else encode_id(p),"parent_name":pname} for i,n,p,pname in stations],
        "segments":[{"segment_id":encode_id(i),"from_org_id":encode_id(a),"to_org_id":encode_id(b),"from_station":names[a],"from_parent":parent_names[a],"to_station":names[b],"to_parent":parent_names[b],"direction":d} for i,a,b,d in segments],
        "homes":[{"org_id":encode_id(i),"name":n,"kind":k,"parent_org_id":None if p is None else encode_id(p),"parent_name":pname} for i,n,k,p,pname in homes],
        "vehicles":[{"vehicle_id":encode_id(i),"fleet_code":code,"home_org_id":None if h is None else encode_id(h),"home_name":home_names.get(h),
                     "operating_scope":{"station_ids":operating[0].get(i, []), "segment_ids":operating[1].get(i, [])}} for i,code,h in vehicles],
        "vehicle_assignment_schema_enabled":assignment_table,
        "vehicle_assignments":[{"assignment_id":encode_id(i),"vehicle_id":encode_id(vehicle_id),"fleet_code":fleet_code,"device_id":encode_id(device_id),"device_name":device_name,"address_id":encode_id(address_id),"address":address,"role":role,"effective_from":effective_from,"effective_until":effective_until} for i,vehicle_id,fleet_code,device_id,device_name,address_id,address,role,effective_from,effective_until in assignments],
        "mr_addresses":[{"device_id":encode_id(device_id),"device_name":device_name,"address_id":encode_id(address_id),"address":address,"role":role} for device_id,device_name,address_id,address,role in mr_addresses]}

def add_registered_vehicle(site, fleet_code, home, *, operating_scope=None, allow_scope_schema=False):
    code=_name(fleet_code)
    if len(code)>80 or any(ord(c)<32 or ord(c)==127 for c in code):raise ValueError("vehicle fleet code invalid")
    read_rail_base_data(site)
    with closing(site._open("static", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        target=_validate_destination(db,home)
        if home is not None and home[2] not in ("depot","parking_yard"):raise ValueError("vehicle home must be a depot or parking yard")
        if db.execute("SELECT 1 FROM vehicles WHERE fleet_code=?",(code,)).fetchone():raise BatchScopeChanged("vehicle fleet code already registered")
        if db.execute("SELECT count(*) FROM vehicles").fetchone()[0]>=_MAX:raise ValueError("rail base-data workspace limit exceeded")
        identity = site.register_vehicle(code, home_org_id=target, _connection=db)
        if operating_scope is not None:
            _replace_vehicle_operating_scope(db, identity, operating_scope,
                                             present=vehicle_operating_scope_schema_present(db), allow_schema=allow_scope_schema)
        site._export_complete_static_snapshot(connection=db)
        return identity


def edit_registered_vehicle(site, vehicle_id, expected_code, expected_home, fleet_code, home, *,
                            expected_operating_scope=None, operating_scope=None, allow_scope_schema=False):
    """Change confirmed base attributes without replacing vehicle identity."""
    from netconsole.core.v2_integer_identity import require_id
    identity=require_id(vehicle_id)
    code=_name(fleet_code)
    if len(code)>80 or any(ord(c)<32 or ord(c)==127 for c in code):
        raise ValueError("vehicle fleet code invalid")
    if type(expected_code) is not str or not 1<=len(expected_code)<=80:
        raise ValueError("exact prior vehicle code required")
    read_rail_base_data(site)
    with closing(site._open("static",writable=True)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT fleet_code,home_org_id FROM vehicles WHERE vehicle_id=?",(identity,)).fetchone()!=(expected_code,expected_home):
            raise BatchScopeChanged("vehicle base data changed; refresh")
        if operating_scope is not None:
            present = vehicle_operating_scope_schema_present(db)
            if _vehicle_operating_scope(db, identity, present) != expected_operating_scope:
                raise BatchScopeChanged("vehicle operating scope changed; refresh")
            _replace_vehicle_operating_scope(db, identity, operating_scope, present=present, allow_schema=allow_scope_schema)
        target=_validate_destination(db,home)
        if home is not None and home[2] not in ("depot","parking_yard"):
            raise ValueError("vehicle home must be a depot or parking yard")
        if db.execute("SELECT 1 FROM vehicles WHERE fleet_code=? AND vehicle_id<>?",(code,identity)).fetchone():
            raise BatchScopeChanged("vehicle fleet code already registered")
        db.execute("UPDATE vehicles SET fleet_code=?,home_org_id=? WHERE vehicle_id=?",(code,target,identity))
        if db.execute("SELECT fleet_code,home_org_id FROM vehicles WHERE vehicle_id=?",(identity,)).fetchone()!=(code,target):
            raise BatchScopeChanged("vehicle update readback mismatch")
        site._export_complete_static_snapshot(connection=db)
        return identity


def export_rail_base_data(site,category):
    """Exact Static-only CSV; no fabricated ordering, mileage or vehicle quality."""
    import csv
    from io import StringIO
    data=read_rail_base_data(site)
    columns = {
        "stations": (
            ("已登记车站（非站序）", "name"), ("上级组织", "parent_name"),
            ("局点 ID", "site_id"), ("站点 ID", "org_id"), ("上级组织 ID", "parent_org_id"),
        ),
        "segments": (
            ("登记起点站", "from_station"), ("起点上级组织", "from_parent"),
            ("登记终点站", "to_station"), ("终点上级组织", "to_parent"), ("登记方向", "direction"),
            ("局点 ID", "site_id"), ("区间 ID", "segment_id"), ("起点站 ID", "from_org_id"), ("终点站 ID", "to_org_id"),
        ),
        "vehicles": (
            ("列车/车辆编号", "fleet_code"), ("所属车辆段/停车场", "home_name"),
            ("局点 ID", "site_id"), ("车辆 ID", "vehicle_id"), ("归属组织 ID", "home_org_id"),
        ),
    }
    if category not in columns:
        raise ValueError("invalid rail base-data export category")
    fields = columns[category]

    def cell(value):
        value="" if value is None else str(value)
        return "'"+value if value.startswith(("\t","\r","\n")) or value.lstrip().startswith(("=","+","-","@")) else value
    output=StringIO(newline="")
    writer=csv.writer(output,quoting=csv.QUOTE_ALL)
    writer.writerow(["局点", *(label for label, _ in fields)])
    for row in data[category]:
        values = row | {"site_id": site.site_id}
        writer.writerow([cell(data["site_name"]), *(cell(values[key]) for _, key in fields)])
    payload=output.getvalue().encode("utf-8-sig")
    if len(payload)>8*1024*1024:raise ValueError("rail base-data export exceeds 8 MiB")
    return payload
