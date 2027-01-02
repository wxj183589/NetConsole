"""Enrolled read-only current station / explicit FIT-AP segment candidate selection."""
import re
from time import time_ns
from sqlite3 import DatabaseError
from fastapi import HTTPException, Query, Request, Response
from netconsole.core.v2_integer_identity import require_id,encode_id
from netconsole.core.v2_history_index_scope import history_epoch_nanos
from netconsole.repositories.v2_history_location_devices import read_history_locations,read_history_location_devices,read_history_location_addresses

_NO_STORE={"Cache-Control":"no-store"}


def install_history_location_scope(app,runtime,*,lease_active):
    def require_scope(request,response,site_id,launch,keys):
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,launch)!=(str(runtime.enrollment.site_id),runtime.launch_id):
            raise HTTPException(409,"history engineering scope changed",headers=_NO_STORE)
        supplied=[key for key,_ in request.query_params.multi_items()]
        if len(supplied)!=len(set(supplied)) or set(supplied)-keys:
            raise HTTPException(400,"invalid history engineering query",headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
    def binding(at=None):
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        scope = {"site_id": encode_id(runtime.enrollment.site_id), "launch_id": runtime.launch_id}
        if at is None:
            return {**scope, "evidence": "CURRENT_REGISTERED_ENGINEERING_ONLY"}
        return {**scope, "evidence": "RECORDED_STATION_ASSIGNMENT_AT_TIME", "at": at}

    def timepoint(at):
        if at is None:
            return None
        try:
            value = require_id(history_epoch_nanos(at))
            if value > time_ns():
                raise ValueError("future engineering placement is unknown")
            return value
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, "invalid historical engineering time", headers=_NO_STORE) from None
    def verified_items(items, verified_at_ns):
        if verified_at_ns is None:
            return items
        return [row | {"placement_verified_through_ns": encode_id(verified_at_ns)} for row in items]

    def ident(value):
        if not re.fullmatch(r"[1-9][0-9]{0,18}",value):
            raise ValueError("invalid location identity")
        return require_id(int(value))

    @app.get("/api/v2/integer/history-index/locations")
    def locations(request:Request,response:Response,site_id:str,requested_launch_id:str,at:str|None=None):
        require_scope(request,response,site_id,requested_launch_id,{"site_id","requested_launch_id","at"})
        at_ns = timepoint(at)
        try:
            with runtime.hold_site() as (site,_,__):
                result=read_history_locations(site, at_ns=at_ns)
        except PermissionError:
            raise HTTPException(403,"registered history locations unavailable",headers=_NO_STORE) from None
        except (ValueError,OSError,RuntimeError,TypeError,DatabaseError):
            raise HTTPException(503,"registered history locations unavailable",headers=_NO_STORE) from None
        return {**binding(at),**result}

    @app.get("/api/v2/integer/history-index/location-devices")
    def devices(request:Request,response:Response,site_id:str,requested_launch_id:str,kind:str,location_id:str,
                after_id:str|None=None,name:str|None=None,limit:int=Query(100,ge=1,le=100),at:str|None=None):
        require_scope(request,response,site_id,requested_launch_id,{"site_id","requested_launch_id","kind","location_id","after_id","name","limit","at"})
        at_ns = timepoint(at)
        verified_at_ns = time_ns() if at_ns is not None else None
        try:
            identity=ident(location_id)
            after=None if after_id is None else ident(after_id)
        except ValueError:
            raise HTTPException(400,"invalid location or cursor",headers=_NO_STORE) from None
        try:
            with runtime.hold_site() as (site,_,__):
                page=read_history_location_devices(site,kind=kind,location_id=identity,after=after,search=name,limit=limit,at_ns=at_ns)
        except PermissionError:
            raise HTTPException(403,"registered history engineering scope unavailable",headers=_NO_STORE) from None
        except ValueError:
            raise HTTPException(400,"invalid current engineering range or cursor",headers=_NO_STORE) from None
        except (OSError,RuntimeError,TypeError,DatabaseError):
            raise HTTPException(503,"bounded location device query unavailable",headers=_NO_STORE) from None
        return {**binding(at),"kind":kind,"location_id":encode_id(identity),"next_cursor":None if page.next_cursor is None else encode_id(page.next_cursor),
                "has_more":page.has_more,"items":verified_items(page.items, verified_at_ns)}

    @app.get("/api/v2/integer/history-index/location-addresses")
    def addresses(request:Request,response:Response,site_id:str,requested_launch_id:str,kind:str,location_id:str,
                  after_id:str|None=None,name:str|None=None,role:str|None=None,limit:int=Query(32,ge=1,le=32),at:str|None=None):
        require_scope(request,response,site_id,requested_launch_id,{"site_id","requested_launch_id","kind","location_id","after_id","name","role","limit","at"})
        at_ns = timepoint(at)
        verified_at_ns = time_ns() if at_ns is not None else None
        try:
            identity=ident(location_id)
            after=None if after_id is None else ident(after_id)
        except ValueError:
            raise HTTPException(400,"invalid location or address cursor",headers=_NO_STORE) from None
        try:
            with runtime.hold_site() as (site,_,__):
                page=read_history_location_addresses(site,kind=kind,location_id=identity,after=after,search=name,role=role,limit=limit,at_ns=at_ns)
        except PermissionError:
            raise HTTPException(403,"registered history engineering scope unavailable",headers=_NO_STORE) from None
        except ValueError:
            raise HTTPException(400,"invalid engineering address range or cursor",headers=_NO_STORE) from None
        except (OSError,RuntimeError,TypeError,DatabaseError):
            raise HTTPException(503,"bounded engineering address query unavailable",headers=_NO_STORE) from None
        return {**binding(at),"kind":kind,"location_id":encode_id(identity),"role":role,**page,
                "items":verified_items(page["items"], verified_at_ns)}
