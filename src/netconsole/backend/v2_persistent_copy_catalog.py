"""Actual authenticated product read-only Catalog over stopped-copy manifest evidence.

This app has no production enrollment, writer owners, collector grant consumer,
source database, or generic path/SQL API. Stable Catalog/Facts queries are
shared with the normal product; only the HTTP read surface is bound here.
"""

from contextlib import contextmanager
import re
import sqlite3

from fastapi import FastAPI, HTTPException, Query, Request, Response
from starlette.responses import JSONResponse

from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.backend.v2_persistent_catalog import _optional_id, _read_catalog, _wire_item, _wire_page
from netconsole.backend.v2_persistent_fit_ap_optical import install_persistent_fit_ap_optical_route
from netconsole.backend.v2_persistent_history_index import _id, _wire_cursor, _wire_item as _wire_history_item
from netconsole.backend.v2_persistent_switch_lldp import install_persistent_switch_lldp_route
from netconsole.backend.v2_persistent_trackside_ap import install_persistent_trackside_ap_route
from netconsole.core.v2_history_index_scope import HistoryIndexCursor, HistoryIndexSelection, history_utc_millis
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_integer_site_copy_read import TrustedStoppedSiteCopyEnrollment, open_verified_stopped_site_copy
from netconsole.repositories.v2_persistent_history_index import HistoryIndexCursorInvalid, HistoryIndexUnavailable, read_history_index

_NO_STORE = {"Cache-Control": "no-store"}


class _ReadOnlyCopyMethods:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] not in {"GET", "HEAD"}:
            await JSONResponse(
                {"detail": "stopped site copy is read-only"}, status_code=405, headers=_NO_STORE,
            )(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403})
        else:
            await self.app(scope, receive, send)


@contextmanager
def open_v2_stopped_copy_catalog(
    enrollment: TrustedStoppedSiteCopyEnrollment, manifest: bytes, *, session_token: str, launch_id: str,
):
    """One independently verified copied site, not a normal product writable root."""
    if (
        type(enrollment) is not TrustedStoppedSiteCopyEnrollment or type(manifest) is not bytes
        or not isinstance(session_token, str) or not 32 <= len(session_token) <= 256
        or re.fullmatch("[A-Za-z0-9_-]+", session_token) is None
        or not isinstance(launch_id, str) or re.fullmatch("[0-9a-f]{32}", launch_id) is None
    ):
        raise PermissionError("invalid stopped-copy product session")
    with open_verified_stopped_site_copy(enrollment, manifest) as site:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
        app.add_middleware(_ReadOnlyCopyMethods)
        app.add_middleware(DesktopSessionMiddleware, token=session_token)
        binding = {
            "model": "netconsole-v2-integer", "schema_version": 1,
            "site_id": encode_id(site.site_id), "launch_id": launch_id,
        }

        def scope(site_id, response):
            if site_id != str(site.site_id):
                raise HTTPException(409, "stopped-copy site scope changed", headers=_NO_STORE)
            if not site.active():
                raise HTTPException(503, "stopped-copy lease ended", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            return IntegerCatalog(site)

        @app.get("/api/v2/integer/ready")
        def ready(response: Response):
            scope(str(site.site_id), response)
            return {**binding, "status": "ready", "profile": "persistent-readonly"}

        @app.get("/api/v2/integer/catalog/devices")
        def devices(response: Response, site_id: str, after_id: str | None = None,
                    name: str | None = Query(None, max_length=100), device_id: str | None = None,
                    limit: int = Query(100, ge=1, le=500)):
            catalog = scope(site_id, response)
            cursor = _optional_id(after_id)
            if name is None and device_id is None:
                page = _read_catalog(lambda: catalog.list_devices(after_id=cursor, limit=limit))
            else:
                identity = _optional_id(device_id)
                if name is not None and (
                    identity is not None or not name or name != name.strip() or any(ord(c) < 32 for c in name)
                ):
                    raise HTTPException(400, "invalid persistent V2 Catalog search", headers=_NO_STORE)
                page = _read_catalog(lambda: catalog.find_devices(
                    name_contains=name, exact_device_id=identity, after_id=cursor, limit=limit,
                ))
            return {**binding, **_wire_page(page)}

        @app.get("/api/v2/integer/catalog/organizations")
        def organizations(response: Response, site_id: str, after_id: str | None = None,
                          limit: int = Query(100, ge=1, le=500)):
            catalog = scope(site_id, response)
            page = _read_catalog(lambda: catalog.list_organizations(after_id=_optional_id(after_id), limit=limit))
            return {**binding, **_wire_page(page)}

        @app.get("/api/v2/integer/catalog/site-profile")
        def site_profile(response: Response, site_id: str):
            catalog = scope(site_id, response)
            profile = _read_catalog(catalog.get_site_profile)
            if profile is None:
                raise HTTPException(404, "persistent V2 site profile not found", headers=_NO_STORE)
            return {**binding, "site_profile": _wire_item(profile)}

        @app.get("/api/v2/integer/catalog/devices/{device_id}")
        def device(response: Response, site_id: str, device_id: str,
                   after_address_id: str | None = None, after_port_id: str | None = None,
                   limit: int = Query(100, ge=1, le=500)):
            catalog = scope(site_id, response)
            identity = _optional_id(device_id)
            if identity is None:
                raise HTTPException(400, "persistent V2 device identity is required", headers=_NO_STORE)
            addresses, ports = _optional_id(after_address_id), _optional_id(after_port_id)
            record = _read_catalog(lambda: catalog.get_device(
                identity, after_address_id=addresses, after_port_id=ports, limit=limit,
            ))
            if record is None:
                raise HTTPException(404, "persistent V2 device not found", headers=_NO_STORE)
            return {
                **binding, "device": _wire_item(record.device),
                "controller_id": None if record.controller_id is None else encode_id(record.controller_id),
                "addresses": _wire_page(record.addresses), "ports": _wire_page(record.ports),
            }

        install_persistent_fit_ap_optical_route(app, site, launch_id)
        install_persistent_switch_lldp_route(app, site, launch_id)
        install_persistent_trackside_ap_route(app, site, launch_id)
        # The copied site is for read/analysis only. Do not expose the
        # private export callback installed by the shared AP table.
        app.state.capture_trackside_ap_workbook = None

        @app.get("/api/v2/integer/history-index")
        def history_index(
            request: Request, response: Response, site_id: str, requested_launch_id: str, kind: str,
            device_id: str, address_id: str, role: str, received_from: str, received_before: str,
            after_received_utc: str | None = None, after_collection_id: str | None = None,
            after_sequence: str | None = None, limit: int = Query(32, ge=1, le=100),
        ):
            scope(site_id, response)
            if requested_launch_id != launch_id:
                raise HTTPException(409, "stopped-copy history scope changed", headers=_NO_STORE)
            keys = [key for key, _ in request.query_params.multi_items()]
            if len(keys) != len(set(keys)) or set(keys) - {
                "site_id", "requested_launch_id", "kind", "device_id", "address_id", "role",
                "received_from", "received_before", "after_received_utc", "after_collection_id", "after_sequence", "limit",
            }:
                raise HTTPException(400, "invalid History metadata query", headers=_NO_STORE)
            try:
                selection = HistoryIndexSelection(kind, _id(device_id), _id(address_id), role,
                                                  history_utc_millis(received_from), history_utc_millis(received_before))
                cursor = None
                values = (after_received_utc, after_collection_id, after_sequence)
                if any(value is not None for value in values):
                    if any(value is None for value in values):
                        raise ValueError("all History cursor fields required")
                    cursor = HistoryIndexCursor(history_utc_millis(after_received_utc), _id(after_collection_id),
                                                _id(after_sequence, zero=kind == "QUICK_PING"))
                    cursor.validate(selection)
            except (TypeError, ValueError):
                raise HTTPException(400, "invalid History metadata scope or cursor", headers=_NO_STORE) from None
            try:
                items, more = read_history_index(site, selection, after=cursor, limit=limit)
            except HistoryIndexCursorInvalid:
                raise HTTPException(400, "invalid History metadata cursor", headers=_NO_STORE) from None
            except HistoryIndexUnavailable:
                raise HTTPException(503, "copied History index unavailable; copy unchanged", headers=_NO_STORE) from None
            except (OSError, RuntimeError, TypeError, ValueError, sqlite3.DatabaseError):
                raise HTTPException(503, "copied History metadata unavailable", headers=_NO_STORE) from None
            return {
                "site_id": encode_id(site.site_id), "launch_id": launch_id, "kind": kind,
                "device_id": encode_id(selection.device_id), "address_id": encode_id(selection.address_id), "role": role,
                "received_from": selection.received_from, "received_before": selection.received_before,
                "evidence": "COMMITTED_FACT_METADATA_ONLY", "coverage": "RAW_ONLY_OR_MISSING_NOT_ENUMERATED",
                "items": [_wire_history_item(item, kind) for item in items], "has_more": more,
                "next_cursor": _wire_cursor(items[-1].cursor()) if more else None,
            }

        yield app


__all__ = ["open_v2_stopped_copy_catalog"]
