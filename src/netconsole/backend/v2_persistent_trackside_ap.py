"""Read-only trackside AP business surface on the authenticated integer Catalog."""
import re
import sqlite3

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_trackside_ap_export import build_trackside_ap_workbook
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_trackside_ap import read_trackside_ap_business, read_trackside_ap_inventory_summary

_NO_STORE = {"Cache-Control": "no-store"}


def install_persistent_trackside_ap_route(app: FastAPI, site, launch_id: str) -> None:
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

    @app.get("/api/v2/integer/catalog/trackside-ap/summary")
    def trackside_ap_summary(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        ap_name: str | None = Query(None, max_length=200), station: str | None = Query(None, max_length=200),
        station_id: str | None = Query(None, max_length=19),
    ) -> dict:
        require_scope(request, response, site_id, requested_launch_id, {"site_id", "requested_launch_id", "ap_name", "station", "station_id"})
        organization = require_filters(ap_name, station, station_id)
        try:
            summary = read_trackside_ap_inventory_summary(site, ap_name=ap_name, station=station, station_id=organization)
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "persistent V2 trackside AP summary unavailable", headers=_NO_STORE) from None
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **summary}

    @app.get("/api/v2/integer/catalog/trackside-ap")
    def trackside_ap(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        after_id: str | None = None, limit: int = Query(40, ge=1, le=40),
        ap_name: str | None = Query(None, max_length=200), station: str | None = Query(None, max_length=200),
        station_id: str | None = Query(None, max_length=19),
    ) -> dict:
        require_scope(request, response, site_id, requested_launch_id,
                      {"site_id", "requested_launch_id", "after_id", "limit", "ap_name", "station", "station_id"})
        organization = require_filters(ap_name, station, station_id)
        try:
            if after_id is not None and re.fullmatch(r"[1-9][0-9]{0,18}", after_id) is None:
                raise ValueError
            cursor = None if after_id is None else require_id(int(after_id))
        except ValueError:
            raise HTTPException(400, "invalid trackside AP cursor", headers=_NO_STORE) from None
        try:
            page = read_trackside_ap_business(site, after_id=cursor, limit=limit, ap_name=ap_name, station=station, station_id=organization)
        except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
            raise HTTPException(503, "persistent V2 trackside AP data unavailable", headers=_NO_STORE) from None
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **page}
