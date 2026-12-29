"""Current registered engineering scope for choosing exact historical device identities.

A Static placement is not a historical position. These readers never associate
vehicles, MR observations, controller children or adjacent segments by inference.
"""
from contextlib import closing
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_catalog import _device, _page
from netconsole.repositories.v2_persistent_management_address import management_address_period_schema_present
from netconsole.repositories.v2_persistent_rail_placement import _active_station_ids, read_active_rail_stations

_MAX_CHOICES=5000


def read_history_locations(site):
    with site.transaction_guard(),closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        stations=read_active_rail_stations(db,limit=_MAX_CHOICES+1)
        segments=db.execute("SELECT segment_id,from_org_id,to_org_id,direction FROM rail_segments ORDER BY segment_id LIMIT ?",(_MAX_CHOICES+1,)).fetchall()
        if max(len(stations),len(segments))>_MAX_CHOICES:
            raise ValueError("registered history location choices exceed bound")
        active={row[0] for row in stations}
        if any(row[1] not in active or row[2] not in active for row in segments):
            raise ValueError("registered segment references invalid station")
    if not site.active():
        raise PermissionError("history location scope ended")
    return {"stations":[{"org_id":encode_id(i),"name":name} for i,name in stations],
            "segments":[{"segment_id":encode_id(i),"from_org_id":encode_id(a),"to_org_id":encode_id(b),"direction":direction}
                        for i,a,b,direction in segments]}


def _location_scope(db,kind,location_id):
    if kind=="STATION":
        if db.execute("SELECT org_id FROM organizations WHERE org_id=? AND kind='station'",(location_id,)).fetchone()!=(location_id,) or _active_station_ids(db,(location_id,))!={location_id}:
            raise PermissionError("registered current station unavailable")
        prefix=("WITH RECURSIVE subtree(org_id) AS (SELECT org_id FROM organizations WHERE org_id=? "
                "UNION SELECT o.org_id FROM organizations o JOIN subtree s ON o.parent_org_id=s.org_id) ")
        base=" FROM devices d WHERE d.org_id IN (SELECT org_id FROM subtree)"
        args=(location_id,)
    else:
        endpoints=db.execute("SELECT s.from_org_id,s.to_org_id FROM rail_segments s "
                             "JOIN organizations a ON a.org_id=s.from_org_id AND a.kind='station' "
                             "JOIN organizations b ON b.org_id=s.to_org_id AND b.kind='station' WHERE s.segment_id=?",
                             (location_id,)).fetchone()
        if endpoints is None or _active_station_ids(db,endpoints)!=set(endpoints):
            raise PermissionError("registered current segment unavailable")
        prefix=""
        base=" FROM devices d JOIN fit_ap_segments p ON p.fit_ap_id=d.device_id WHERE p.segment_id=? AND d.kind='fit_ap'"
        args=(location_id,)
    return prefix,base,args


def read_history_location_devices(site,*,kind,location_id,after=None,search=None,limit=100):
    require_id(location_id)
    if kind not in {"STATION","SEGMENT"} or not 1<=limit<=100 or search is not None and (
        not 1<=len(search)<=100 or search.strip()!=search or any(ord(c)<32 for c in search)):
        raise ValueError("invalid current engineering history selection")
    if after is not None:
        require_id(after)
    with site.transaction_guard(),closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        prefix,base,args=_location_scope(db,kind,location_id)
        if search is not None:
            base+=" AND instr(lower(d.name),lower(?))>0"
            args+=(search,)
        remaining=1000
        def budget():
            nonlocal remaining
            remaining-=1
            return remaining<=0
        db.set_progress_handler(budget,1000)
        if after is not None:
            if db.execute(prefix+"SELECT d.device_id"+base+" AND d.device_id=? LIMIT 2",(*args,after)).fetchall()!=[(after,)]:
                raise ValueError("device page cursor outside registered engineering selection")
            base+=" AND d.device_id>?"
            args+=(after,)
        rows=db.execute(prefix+"SELECT d.device_id,d.name,d.kind,d.org_id,d.retired"+base+
                        " ORDER BY d.device_id LIMIT ?",(*args,limit+1)).fetchall()
    if not site.active():
        raise PermissionError("history location scope ended")
    return _page(rows,limit,_device)


def read_history_location_addresses(site,*,kind,location_id,role=None,after=None,search=None,limit=32):
    """List exact address identities for devices in the current engineering scope."""
    require_id(location_id)
    if (kind not in {"STATION","SEGMENT"} or type(limit) is not int or not 1<=limit<=32
            or role not in {None,"PRIMARY","BACKUP"} or search is not None and (
                not 1<=len(search)<=100 or search.strip()!=search or any(ord(c)<32 for c in search))):
        raise ValueError("invalid current engineering address selection")
    if after is not None:
        require_id(after)
    with site.transaction_guard(),closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        prefix,base,args=_location_scope(db,kind,location_id)
        base=base.replace(" FROM devices d"," FROM devices d JOIN management_addresses m ON m.device_id=d.device_id",1)
        address_closed = "0"
        if management_address_period_schema_present(db):
            address_closed = ("EXISTS (SELECT 1 FROM management_address_periods p "
                              "WHERE p.address_id=m.address_id AND p.closed_at_ns IS NOT NULL)")
        if search is not None:
            base+=" AND instr(lower(d.name),lower(?))>0"
            args+=(search,)
        if role is not None:
            base+=" AND m.role=?"
            args+=(role,)
        remaining=1000
        def budget():
            nonlocal remaining
            remaining-=1
            return remaining<=0
        db.set_progress_handler(budget,1000)
        if after is not None:
            if db.execute(prefix+"SELECT m.address_id"+base+" AND m.address_id=? LIMIT 2",(*args,after)).fetchall()!=[(after,)]:
                raise ValueError("address cursor outside current registered engineering selection")
            base+=" AND m.address_id>?"
            args+=(after,)
        rows=db.execute(prefix+f"SELECT m.address_id,d.device_id,d.name,d.kind,d.retired,m.role,m.address,{address_closed}"+base+
                        " ORDER BY m.address_id LIMIT ?",(*args,limit+1)).fetchall()
    if not site.active():
        raise PermissionError("history engineering address scope ended")
    items=[]
    from ipaddress import ip_address
    for aid,did,name,device_kind,retired,selected_role,address,closed in rows[:limit]:
        require_id(aid);require_id(did)
        if (selected_role not in {"PRIMARY","BACKUP"} or device_kind not in {"switch","ac","fit_ap","mr","other"}
                or str(ip_address(address))!=address or retired not in {0,1}):
            raise ValueError("registered management address shape invalid")
        items.append({"address_id":encode_id(aid),"device_id":encode_id(did),"name":name,"kind":device_kind,
                      "retired":bool(retired),"role":selected_role,"address":address,
                      "address_closed":bool(closed)})
    more=len(rows)>limit
    return {"items":items,"has_more":more,"next_cursor":items[-1]["address_id"] if more else None}
