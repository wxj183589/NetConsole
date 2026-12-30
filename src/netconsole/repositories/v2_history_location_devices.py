"""Current and witnessed temporal engineering scopes for exact device selection."""
from contextlib import closing
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_catalog import _device, _page
from netconsole.repositories.v2_persistent_device_organization_periods import device_organization_period_schema_present
from netconsole.repositories.v2_persistent_management_address import (
    management_address_period_schema_present, management_address_role_swap_schema_present,
)
from netconsole.repositories.v2_persistent_rail_placement import _active_station_ids, read_active_rail_stations

_MAX_CHOICES=5000


def read_history_locations(site, *, at_ns=None):
    with site.transaction_guard(),closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        if at_ns is None:
            stations = read_active_rail_stations(db, limit=_MAX_CHOICES + 1)
            segments = db.execute("SELECT segment_id,from_org_id,to_org_id,direction FROM rail_segments ORDER BY segment_id LIMIT ?",
                                  (_MAX_CHOICES + 1,)).fetchall()
        elif device_organization_period_schema_present(db):
            stations = db.execute("""SELECT o.org_id,o.name FROM organizations o WHERE o.kind='station' AND EXISTS (
                SELECT 1 FROM device_organization_periods p WHERE p.station_org_id=o.org_id
                    AND p.effective_from_ns<=? AND (p.effective_until_ns IS NULL OR p.effective_until_ns>?))
                ORDER BY o.org_id LIMIT ?""", (at_ns, at_ns, _MAX_CHOICES + 1)).fetchall()
            segments = []
        else:
            stations, segments = [], []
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


def _location_scope(db, kind, location_id, *, at_ns=None):
    if at_ns is not None:
        if kind != "STATION":
            raise ValueError("recorded ordinary device placement requires a station")
        if db.execute("SELECT 1 FROM organizations WHERE org_id=? AND kind='station'", (location_id,)).fetchone() is None:
            raise PermissionError("registered historical station unavailable")
        if not device_organization_period_schema_present(db):
            return None
        return ("", """ FROM devices d JOIN device_organization_periods p USING(device_id)
            WHERE p.station_org_id=? AND p.effective_from_ns<=?
              AND (p.effective_until_ns IS NULL OR p.effective_until_ns>?)""", (location_id, at_ns, at_ns))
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


def _history_device(row):
    device = _device(row[:5])
    data = {"device_id": encode_id(device.device_id), "name": device.name, "kind": device.kind,
            "org_id": None if device.org_id is None else encode_id(device.org_id), "retired": device.retired}
    started, ended = row[5:]
    if started is not None:
        data["placement_from_ns"] = encode_id(started)
        data["placement_until_ns"] = None if ended is None else encode_id(ended)
    return data


def read_history_location_devices(site,*,kind,location_id,after=None,search=None,limit=100,at_ns=None):
    require_id(location_id)
    if kind not in {"STATION","SEGMENT"} or not 1<=limit<=100 or search is not None and (
        not 1<=len(search)<=100 or search.strip()!=search or any(ord(c)<32 for c in search)):
        raise ValueError("invalid current engineering history selection")
    if after is not None:
        require_id(after)
    with site.transaction_guard(),closing(site._open("static")) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        scope = _location_scope(db, kind, location_id, at_ns=at_ns)
        if scope is None:
            if after is not None:
                raise ValueError("device cursor outside recorded engineering selection")
            return _page([], limit, _history_device)
        prefix, base, args = scope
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
        org_column = "d.org_id" if at_ns is None else "p.org_id"
        periods = "NULL,NULL" if at_ns is None else "p.effective_from_ns,p.effective_until_ns"
        rows=db.execute(prefix+f"SELECT d.device_id,d.name,d.kind,{org_column},d.retired,{periods}"+base+
                        " ORDER BY d.device_id LIMIT ?",(*args,limit+1)).fetchall()
    if not site.active():
        raise PermissionError("history location scope ended")
    return _page(rows,limit,_history_device)


def read_history_location_addresses(site,*,kind,location_id,role=None,after=None,search=None,limit=32,at_ns=None):
    """List exact address identities for devices in the selected engineering scope."""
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
        scope = _location_scope(db, kind, location_id, at_ns=at_ns)
        if scope is None:
            if after is not None:
                raise ValueError("address cursor outside recorded engineering selection")
            return {"items": [], "has_more": False, "next_cursor": None}
        prefix, base, args = scope
        addresses = " FROM devices d JOIN management_addresses m ON m.device_id=d.device_id"
        address_role = "m.role"
        if at_ns is not None and management_address_role_swap_schema_present(db):
            addresses += """ LEFT JOIN management_address_role_swaps swap ON swap.changed_at_ns=(
                SELECT s.changed_at_ns FROM management_address_role_swaps s
                WHERE s.changed_at_ns>? AND s.device_id=m.device_id
                  AND (s.primary_address_id=m.address_id OR s.backup_address_id=m.address_id)
                ORDER BY s.changed_at_ns LIMIT 1)"""
            args = (at_ns, *args)
            address_role = ("CASE WHEN swap.changed_at_ns IS NULL THEN m.role "
                            "WHEN swap.primary_address_id=m.address_id THEN 'PRIMARY' ELSE 'BACKUP' END")
        base = base.replace(" FROM devices d", addresses, 1)
        address_closed = "0"
        if management_address_period_schema_present(db):
            address_closed = ("EXISTS (SELECT 1 FROM management_address_periods p "
                              "WHERE p.address_id=m.address_id AND p.closed_at_ns IS NOT NULL)")
        if search is not None:
            base+=" AND instr(lower(d.name),lower(?))>0"
            args+=(search,)
        if role is not None:
            base += f" AND {address_role}=?"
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
        periods = "NULL,NULL" if at_ns is None else "p.effective_from_ns,p.effective_until_ns"
        rows=db.execute(prefix+f"SELECT m.address_id,d.device_id,d.name,d.kind,d.retired,{address_role},m.address,{address_closed},{periods}"+base+
                        " ORDER BY m.address_id LIMIT ?",(*args,limit+1)).fetchall()
    if not site.active():
        raise PermissionError("history engineering address scope ended")
    items=[]
    from ipaddress import ip_address
    for aid,did,name,device_kind,retired,selected_role,address,closed,started,ended in rows[:limit]:
        require_id(aid);require_id(did)
        if (selected_role not in {"PRIMARY","BACKUP"} or device_kind not in {"switch","ac","fit_ap","mr","other"}
                or str(ip_address(address))!=address or retired not in {0,1}):
            raise ValueError("registered management address shape invalid")
        items.append({"address_id":encode_id(aid),"device_id":encode_id(did),"name":name,"kind":device_kind,
                      "retired":bool(retired),"role":selected_role,"address":address,
                      "address_closed":bool(closed)})
        if started is not None:
            items[-1]["placement_from_ns"] = encode_id(started)
            items[-1]["placement_until_ns"] = None if ended is None else encode_id(ended)
    more=len(rows)>limit
    return {"items":items,"has_more":more,"next_cursor":items[-1]["address_id"] if more else None}
