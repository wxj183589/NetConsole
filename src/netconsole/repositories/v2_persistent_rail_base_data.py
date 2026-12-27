"""Native site-scoped rail base resources: no inferred station order or vehicle facts."""

from contextlib import closing

from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_integer_foundation import _name
from netconsole.repositories.v2_persistent_device_batch import (
    BatchScopeChanged,
    _validate_destination,
)
from netconsole.repositories.v2_persistent_rail_placement import _active_station_ids

_MAX=5000

def read_vehicle_device_address_assignments(
    site, *, device_id: int, address_id: int, role: str, first_received_utc: str, last_received_utc: str,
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
    return tuple({
        "vehicle_id": row[0], "fleet_code": row[1], "device_id": row[2], "address_id": row[3],
        "role": row[4], "effective_from": row[5], "effective_until": row[6],
    } for row in rows)

def read_rail_base_data(site):
    with closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        homes=db.execute("""SELECT h.org_id,h.name,h.kind,h.parent_org_id,p.name FROM organizations h
            LEFT JOIN organizations p ON p.org_id=h.parent_org_id
            WHERE h.kind IN ('depot','parking_yard') ORDER BY h.org_id LIMIT ?""",(_MAX+1,)).fetchall()
        stations=db.execute("SELECT s.org_id,s.name,s.parent_org_id,p.name FROM organizations s LEFT JOIN organizations p ON p.org_id=s.parent_org_id WHERE s.kind='station' ORDER BY s.org_id LIMIT ?",(_MAX+1,)).fetchall()
        profile=db.execute("SELECT display_name FROM site_profile WHERE site_id=?",(site.site_id,)).fetchone()
        segments=db.execute("SELECT segment_id,from_org_id,to_org_id,direction FROM rail_segments ORDER BY segment_id LIMIT ?",(_MAX+1,)).fetchall()
        vehicles=db.execute("SELECT vehicle_id,fleet_code,home_org_id FROM vehicles ORDER BY vehicle_id LIMIT ?",(_MAX+1,)).fetchall()
        if max(map(len,(homes,stations,segments,vehicles)))>_MAX:raise ValueError("rail base-data workspace limit exceeded")
        ids=_active_station_ids(db,tuple(r[0] for r in homes+stations))
        homes=[r for r in homes if r[0] in ids];stations=[r for r in stations if r[0] in ids]
        names={r[0]:r[1] for r in stations};home_names={r[0]:r[1] for r in homes}
        if any(a not in names or b not in names for _,a,b,_ in segments) or any(h is not None and h not in home_names for _,_,h in vehicles):raise ValueError("rail resource references invalid")
    parent_names={r[0]:r[3] for r in stations}
    return {"site_name":None if profile is None else profile[0],"stations":[{"org_id":encode_id(i),"name":n,"parent_org_id":None if p is None else encode_id(p),"parent_name":pname} for i,n,p,pname in stations],
        "segments":[{"segment_id":encode_id(i),"from_org_id":encode_id(a),"to_org_id":encode_id(b),"from_station":names[a],"from_parent":parent_names[a],"to_station":names[b],"to_parent":parent_names[b],"direction":d} for i,a,b,d in segments],
        "homes":[{"org_id":encode_id(i),"name":n,"kind":k,"parent_org_id":None if p is None else encode_id(p),"parent_name":pname} for i,n,k,p,pname in homes],
        "vehicles":[{"vehicle_id":encode_id(i),"fleet_code":code,"home_org_id":None if h is None else encode_id(h),"home_name":home_names.get(h)} for i,code,h in vehicles]}

def add_registered_vehicle(site,fleet_code,home):
    code=_name(fleet_code)
    if len(code)>80 or any(ord(c)<32 or ord(c)==127 for c in code):raise ValueError("vehicle fleet code invalid")
    read_rail_base_data(site)
    with closing(site._open("static")) as db:
        target=_validate_destination(db,home)
        if home is not None and home[2] not in ("depot","parking_yard"):raise ValueError("vehicle home must be a depot or parking yard")
        if db.execute("SELECT 1 FROM vehicles WHERE fleet_code=?",(code,)).fetchone():raise BatchScopeChanged("vehicle fleet code already registered")
        if db.execute("SELECT count(*) FROM vehicles").fetchone()[0]>=_MAX:raise ValueError("rail base-data workspace limit exceeded")
    return site.register_vehicle(code,home_org_id=target)


def edit_registered_vehicle(site,vehicle_id,expected_code,expected_home,fleet_code,home):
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
        target=_validate_destination(db,home)
        if home is not None and home[2] not in ("depot","parking_yard"):
            raise ValueError("vehicle home must be a depot or parking yard")
        if db.execute("SELECT 1 FROM vehicles WHERE fleet_code=? AND vehicle_id<>?",(code,identity)).fetchone():
            raise BatchScopeChanged("vehicle fleet code already registered")
        db.execute("UPDATE vehicles SET fleet_code=?,home_org_id=? WHERE vehicle_id=?",(code,target,identity))
        if db.execute("SELECT fleet_code,home_org_id FROM vehicles WHERE vehicle_id=?",(identity,)).fetchone()!=(code,target):
            raise BatchScopeChanged("vehicle update readback mismatch")
        return identity


def export_rail_base_data(site,category):
    """Exact Static-only CSV; no fabricated ordering, mileage or vehicle quality."""
    import csv
    from io import StringIO
    data=read_rail_base_data(site)
    headers={
        "stations":("已登记车站（非站序）","上级组织"),
        "segments":("登记起点站","起点上级组织","登记终点站","终点上级组织","登记方向"),
        "vehicles":("列车/车辆编号","所属车辆段/停车场"),
    }
    if category not in headers:raise ValueError("invalid rail base-data export category")
    keys={
        "stations":("name","parent_name"),"segments":("from_station","from_parent","to_station","to_parent","direction"),"vehicles":("fleet_code","home_name"),
    }
    def cell(value):
        value="" if value is None else str(value)
        return "'"+value if value.startswith(("\t","\r","\n")) or value.lstrip().startswith(("=","+","-","@")) else value
    output=StringIO(newline="")
    writer=csv.writer(output,quoting=csv.QUOTE_ALL)
    writer.writerow(("局点",*headers[category]))
    for row in data[category]:writer.writerow([cell(data["site_name"]),*[cell(row[key]) for key in keys[category]]])
    payload=output.getvalue().encode("utf-8-sig")
    if len(payload)>8*1024*1024:raise ValueError("rail base-data export exceeds 8 MiB")
    return payload
