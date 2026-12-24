"""Read-only trackside AP business surface on the authenticated integer Catalog."""
import re
import sqlite3

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_trackside_ap_export import build_trackside_ap_workbook
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_trackside_ap import (read_trackside_ap_business, read_trackside_ap_inventory_summary,
    read_trackside_ap_placement, read_trackside_ap_selection, read_trackside_ap_reported_states, TracksideEvidenceScopeLimit, validate_trackside_ap_evidence_filters, validate_trackside_ap_rx_evaluation)

_NO_STORE = {"Cache-Control": "no-store"}


def install_persistent_trackside_ap_route(app: FastAPI, site, launch_id: str, *,runtime=None) -> None:
    # Private parent action only: never a renderer file path or download route.
    app.state.capture_trackside_ap_workbook = (
        lambda: build_trackside_ap_workbook(site, launch_id=launch_id)
    ) if "dynamic" in getattr(site, "domains", ()) else None

    def require_scope(request: Request, response: Response, site_id: str, requested_launch_id: str, allowed: set[str]) -> None:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 trackside AP scope changed", headers=_NO_STORE)
        actual = [key for key, _ in request.query_params.multi_items()]
        if len(set(actual)) != len(actual) or set(actual) - allowed:
            raise HTTPException(400, "invalid trackside AP page scope", headers=_NO_STORE)

    def require_filters(ap_name: str | None, station: str | None, station_id: str | None) -> int | None:
        for value in (ap_name, station):
            if value is not None and (not value or value != value.strip() or any(ord(char) < 32 for char in value)):
                raise HTTPException(400, "invalid trackside AP inventory filter", headers=_NO_STORE)
        try:
            if station_id is None:
                return None
            if station is not None or re.fullmatch(r"[1-9][0-9]{0,18}", station_id) is None:
                raise ValueError
            return require_id(int(station_id))
        except ValueError:
            raise HTTPException(400, "invalid trackside AP station identity", headers=_NO_STORE) from None

    def require_organization(station: str | None, station_id: str | None, organization_id: str | None,
                             include_descendants: str | None) -> tuple[int | None, bool]:
        try:
            if include_descendants not in (None, "0", "1") or (
                organization_id is None and include_descendants is not None
            ):
                raise ValueError
            if organization_id is None:
                return None, False
            if station is not None or station_id is not None or re.fullmatch(r"[1-9][0-9]{0,18}", organization_id) is None:
                raise ValueError
            return require_id(int(organization_id)), include_descendants == "1"
        except ValueError:
            raise HTTPException(400, "invalid trackside AP organization scope", headers=_NO_STORE) from None

    @app.get("/api/v2/integer/catalog/trackside-ap/summary")
    def trackside_ap_summary(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        ap_name: str | None = Query(None, max_length=200), station: str | None = Query(None, max_length=200),
        station_id: str | None = Query(None, max_length=19),
        organization_id: str | None = Query(None, max_length=19), include_descendants: str | None = Query(None, max_length=1),
    ) -> dict:
        require_scope(request, response, site_id, requested_launch_id, {"site_id", "requested_launch_id", "ap_name", "station", "station_id", "organization_id", "include_descendants"})
        station_key = require_filters(ap_name, station, station_id)
        organization, descendants = require_organization(station, station_id, organization_id, include_descendants)
        try:
            summary = read_trackside_ap_inventory_summary(
                site, ap_name=ap_name, station=station, station_id=station_key,
                organization_id=organization, include_descendants=descendants,
            )
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "persistent V2 trackside AP summary unavailable", headers=_NO_STORE) from None
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **summary}

    @app.get("/api/v2/integer/catalog/trackside-ap/reported-states")
    def reported_states(request:Request,response:Response,site_id:str,requested_launch_id:str,
        after_id:str|None=None,limit:int=Query(40,ge=1,le=40),
        ap_name:str|None=Query(None,max_length=200),station:str|None=Query(None,max_length=200),
        station_id:str|None=Query(None,max_length=19),organization_id:str|None=Query(None,max_length=19),
        include_descendants:str|None=Query(None,max_length=1)):
        require_scope(request,response,site_id,requested_launch_id,
            {"site_id","requested_launch_id","after_id","limit","ap_name","station","station_id","organization_id","include_descendants"})
        station_key=require_filters(ap_name,station,station_id)
        organization,descendants=require_organization(station,station_id,organization_id,include_descendants)
        try:
            if after_id is not None and re.fullmatch(r"[1-9][0-9]{0,18}",after_id) is None:
                raise ValueError
            cursor=None if after_id is None else require_id(int(after_id))
        except ValueError:
            raise HTTPException(400,"invalid AP report cursor",headers=_NO_STORE) from None
        options=dict(after_id=cursor,limit=limit,ap_name=ap_name,station=station,station_id=station_key,
            organization_id=organization,include_descendants=descendants)
        try:
            if runtime is not None and "dynamic" not in site.domains:
                with runtime.hold_site() as (native,_,__),native.transaction_guard():
                    result=read_trackside_ap_reported_states(native,**options)
            else:
                result=read_trackside_ap_reported_states(site,**options)
        except TracksideEvidenceScopeLimit:
            raise HTTPException(409,"AP report exceeds bounded scope; narrow inventory",headers=_NO_STORE) from None
        except (OSError,ValueError,RuntimeError,sqlite3.DatabaseError):
            raise HTTPException(503,"AP AC reported states unavailable",headers=_NO_STORE) from None
        return {"site_id":encode_id(site.site_id),"launch_id":launch_id,**result}

    @app.get("/api/v2/integer/catalog/trackside-ap")
    def trackside_ap(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        after_id: str | None = None, limit: int = Query(40, ge=1, le=40),
        ap_name: str | None = Query(None, max_length=200), station: str | None = Query(None, max_length=200),
        station_id: str | None = Query(None, max_length=19),
        organization_id: str | None = Query(None, max_length=19), include_descendants: str | None = Query(None, max_length=1),
        optical_state:str|None=Query(None,max_length=20),association_state:str|None=Query(None,max_length=20),
        reported_query:str|None=Query(None,max_length=200),rx_threshold_dbm:float|None=None,optical_anomaly_only:str|None=Query(None,max_length=1),
    ) -> dict:
        require_scope(request, response, site_id, requested_launch_id,
                      {"site_id", "requested_launch_id", "after_id", "limit", "ap_name", "station", "station_id", "organization_id", "include_descendants", "optical_state", "association_state", "reported_query", "rx_threshold_dbm", "optical_anomaly_only"})
        try:
            validate_trackside_ap_evidence_filters(optical_state,association_state,reported_query)
            if optical_anomaly_only not in (None,"0","1"):raise ValueError
            validate_trackside_ap_rx_evaluation(rx_threshold_dbm,optical_anomaly_only=="1")
        except ValueError:
            raise HTTPException(400,"invalid AP evidence filter",headers=_NO_STORE) from None
        station_key = require_filters(ap_name, station, station_id)
        organization, descendants = require_organization(station, station_id, organization_id, include_descendants)
        try:
            if after_id is not None and re.fullmatch(r"[1-9][0-9]{0,18}", after_id) is None:
                raise ValueError
            cursor = None if after_id is None else require_id(int(after_id))
        except ValueError:
            raise HTTPException(400, "invalid trackside AP cursor", headers=_NO_STORE) from None
        try:
            options=dict(after_id=cursor,limit=limit,ap_name=ap_name,station=station,station_id=station_key,
                organization_id=organization,include_descendants=descendants,optical_state=optical_state,association_state=association_state,reported_query=reported_query,rx_threshold_dbm=rx_threshold_dbm,optical_anomaly_only=optical_anomaly_only=="1")
            if runtime is not None and "dynamic" not in site.domains:
                try:
                    with runtime.hold_site() as (native,_,__),native.transaction_guard():
                        page=read_trackside_ap_business(native,**options)
                except TracksideEvidenceScopeLimit:
                    raise
                except (OSError,ValueError,RuntimeError,sqlite3.DatabaseError):
                    # Current cannot be inferred when the trusted read owner
                    # is temporarily unavailable; explicitly Static-only.
                    page=read_trackside_ap_business(site,**options)
            else:page=read_trackside_ap_business(site,**options)
        except TracksideEvidenceScopeLimit:
            raise HTTPException(409,"AP evidence range exceeds bounded scan; narrow inventory scope",headers=_NO_STORE) from None
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "persistent V2 trackside AP data unavailable", headers=_NO_STORE) from None
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **page,
                **({"rx_threshold_dbm":rx_threshold_dbm} if rx_threshold_dbm is not None else {})}


    if runtime is not None:
        if not runtime.matches(runtime.enrollment,launch_id) or runtime.enrollment.site_id!=site.site_id or runtime.enrollment.root/str(site.site_id)!=site.directory:
            raise PermissionError("trackside export native owner differs from site")

        @app.get("/api/v2/integer/catalog/trackside-ap/export")
        def export_selected(request:Request,response:Response,site_id:str,requested_launch_id:str,mode:str,
            selected_ids:str|None=Query(None,max_length=1280),ap_name:str|None=Query(None,max_length=200),
            station:str|None=Query(None,max_length=200),station_id:str|None=None,organization_id:str|None=None,include_descendants:str|None=None,
            optical_state:str|None=Query(None,max_length=20),association_state:str|None=Query(None,max_length=20),
            reported_query:str|None=Query(None,max_length=200),rx_threshold_dbm:float|None=None,optical_anomaly_only:str|None=Query(None,max_length=1)):
            allowed={"site_id","requested_launch_id","mode","selected_ids","ap_name","station","station_id","organization_id","include_descendants","optical_state","association_state","reported_query","rx_threshold_dbm","optical_anomaly_only"}
            require_scope(request,response,site_id,requested_launch_id,allowed)
            selected=()
            if mode=="selected":
                if selected_ids is None or set(request.query_params.keys()) & {"ap_name","station","station_id","organization_id","include_descendants","optical_state","association_state","reported_query","optical_anomaly_only"}:
                    raise HTTPException(400,"exact selected AP scope required",headers=_NO_STORE)
                try:
                    values=selected_ids.split(",")
                    if not 1<=len(values)<=64 or len(set(values))!=len(values) or any(re.fullmatch("[1-9][0-9]{0,18}",v) is None for v in values):raise ValueError
                    selected=tuple(require_id(int(v)) for v in values)
                except ValueError:raise HTTPException(400,"invalid selected AP identities",headers=_NO_STORE) from None
            elif mode!="filtered" or selected_ids is not None:
                raise HTTPException(400,"invalid AP export scope",headers=_NO_STORE)
            try:
                validate_trackside_ap_evidence_filters(optical_state,association_state,reported_query)
                if optical_anomaly_only not in (None,"0","1"):raise ValueError
                validate_trackside_ap_rx_evaluation(rx_threshold_dbm,optical_anomaly_only=="1")
            except ValueError:
                raise HTTPException(400,"invalid AP evidence filter",headers=_NO_STORE) from None
            station_key=require_filters(ap_name,station,station_id)
            organization,descendants=require_organization(station,station_id,organization_id,include_descendants)
            if mode=="filtered" and all(v is None for v in (ap_name,station,station_key,organization,reported_query)) and optical_anomaly_only!="1":
                raise HTTPException(400,"explicit AP inventory filter required",headers=_NO_STORE)
            try:
                # A full multi-page Current report is a point-in-time read.
                # Acquire exclusive native scope; never stop another owner.
                if not runtime.collector_guard_drained:raise PermissionError("active native capture prevents consistent export")
                with runtime.hold_site(exclusive=True) as (native,_,__),native.transaction_guard():
                    workbook=build_trackside_ap_workbook(native,launch_id=launch_id,ap_name=ap_name,station=station,
                        station_id=station_key,organization_id=organization,include_descendants=descendants,selected_ids=selected,
                        optical_state=optical_state,association_state=association_state,reported_query=reported_query,rx_threshold_dbm=rx_threshold_dbm,optical_anomaly_only=optical_anomaly_only=="1")
                if not site.active():raise PermissionError("trackside AP export lease ended")
            except (OSError,ValueError,RuntimeError,sqlite3.DatabaseError):
                raise HTTPException(409,"trackside AP export requires consistent available Current data; stop active capture if needed",headers=_NO_STORE) from None
            return Response(workbook.data,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={**_NO_STORE,"Content-Disposition":'attachment; filename="netconsole-v2-trackside-ap.xlsx"',"Content-Length":str(len(workbook.data))})

    @app.get("/api/v2/integer/catalog/trackside-ap/selection")
    def trackside_ap_selection(request: Request, response: Response, site_id: str, requested_launch_id: str,
        role: str, ap_name: str | None = Query(None, max_length=200),
        station_id: str | None = Query(None, max_length=19),
        organization_id: str | None = Query(None, max_length=19),
        include_descendants: str | None = Query(None, max_length=1)) -> dict:
        require_scope(request, response, site_id, requested_launch_id,
                      {"site_id", "requested_launch_id", "role", "ap_name", "station_id", "organization_id", "include_descendants"})
        station_key = require_filters(ap_name, None, station_id)
        organization, descendants = require_organization(None, station_id, organization_id, include_descendants)
        if role not in ("PRIMARY", "BACKUP") or station_key is None and organization is None:
            raise HTTPException(400, "exact AP organization and role required", headers=_NO_STORE)
        try:
            result = read_trackside_ap_selection(site, role=role, station_id=station_key, organization_id=organization,
                                                 include_descendants=descendants, ap_name=ap_name)
        except LookupError:
            raise HTTPException(404, "AP organization not enrolled", headers=_NO_STORE) from None
        except OverflowError:
            raise HTTPException(413, "AP selection exceeds 5000 devices", headers=_NO_STORE) from None
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "AP selection unavailable", headers=_NO_STORE) from None
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **result}

    @app.get("/api/v2/integer/catalog/trackside-ap/placement")
    def trackside_ap_placement(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        fit_ap_id: str = Query(..., max_length=19), after_id: str | None = Query(None, max_length=19),
        limit: int = Query(40, ge=1, le=40),
    ) -> dict:
        require_scope(request, response, site_id, requested_launch_id,
                      {"site_id", "requested_launch_id", "fit_ap_id", "after_id", "limit"})
        try:
            if re.fullmatch(r"[1-9][0-9]{0,18}", fit_ap_id) is None or (
                after_id is not None and re.fullmatch(r"[1-9][0-9]{0,18}", after_id) is None
            ):
                raise ValueError
            ap = require_id(int(fit_ap_id))
            cursor = None if after_id is None else require_id(int(after_id))
        except ValueError:
            raise HTTPException(400, "invalid trackside AP placement identity", headers=_NO_STORE) from None
        try:
            placement = read_trackside_ap_placement(site, fit_ap_id=ap, after_id=cursor, limit=limit)
        except LookupError:
            raise HTTPException(404, "FIT-AP placement target not enrolled", headers=_NO_STORE) from None
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "persistent trackside AP placement unavailable", headers=_NO_STORE) from None
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **placement}
