"""Authenticated, optional persistent V2 Catalog capability; no legacy fallback."""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
import re
import sqlite3

from fastapi import FastAPI, HTTPException, Query, Response

from netconsole.backend.desktop_session import DesktopSessionMiddleware
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_catalog import IntegerCatalog
from netconsole.repositories.v2_persistent_catalog import (
    TrustedV2CatalogEnrollment, open_pinned_catalog_scope,
)
from netconsole.repositories.v2_static_catalog_export import export_static_catalog

_NO_STORE = {"Cache-Control": "no-store"}


def _optional_id(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        if re.fullmatch("[1-9][0-9]{0,18}", value) is None:
            raise ValueError
        return require_id(int(value))
    except ValueError as exc:
        raise HTTPException(400, "invalid persistent V2 identity", headers=_NO_STORE) from exc


def _wire_item(row) -> dict:
    return {
        key: encode_id(value) if value is not None and key.endswith("_id") else value
        for key, value in asdict(row).items()
    }


def _wire_page(page) -> dict:
    return {
        "has_more": page.has_more,
        "next_cursor": None if page.next_cursor is None else encode_id(page.next_cursor),
        "items": [_wire_item(row) for row in page.items],
    }


def _read_catalog[T](operation: Callable[[], T]) -> T:
    try:
        return operation()
    except (OSError, sqlite3.DatabaseError, ValueError) as exc:
        raise HTTPException(503, "persistent V2 Catalog unavailable", headers=_NO_STORE) from exc


@contextmanager
def open_v2_persistent_catalog(
    enrollment: TrustedV2CatalogEnrollment, *, session_token: str, launch_id: str,
) -> Iterator[FastAPI]:
    """The authenticated backend capability, scoped to the parent-owned lease.

    Nothing is listened on or started by this factory. A future explicitly
    enrolled local Electron child must own the lifetime and bind loopback;
    there is intentionally no direct executable route or default switch here.
    """
    if (
        not isinstance(session_token, str) or not 32 <= len(session_token) <= 256
        or re.fullmatch("[A-Za-z0-9_-]+", session_token) is None
        or not isinstance(launch_id, str) or re.fullmatch("[0-9a-f]{32}", launch_id) is None
    ):
        raise ValueError("invalid persistent V2 parent session")
    with open_pinned_catalog_scope(enrollment) as site:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
        app.add_middleware(DesktopSessionMiddleware, token=session_token)
        binding = {
            "model": "netconsole-v2-integer", "site_id": encode_id(site.site_id),
            "schema_version": 1, "launch_id": launch_id,
        }

        @app.get("/api/v2/integer/ready")
        def ready(response: Response) -> dict:
            if not site.active():
                raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            return {**binding, "status": "ready", "profile": "persistent-readonly"}

        def scope(site_id: str, response: Response) -> IntegerCatalog:
            if site_id != str(binding["site_id"]):
                raise HTTPException(409, "persistent V2 site scope changed", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            return IntegerCatalog(site)

        # Shared with the private owned Desktop save action, never bound to a
        # renderer-supplied path or separate storage scope.
        app.state.capture_static_snapshot = lambda: export_static_catalog(site, site_id=site.site_id)

        @app.get("/api/v2/integer/static-snapshot")
        def static_snapshot(response: Response, site_id: str) -> Response:
            scope(site_id, response)
            payload = _read_catalog(app.state.capture_static_snapshot)
            return Response(payload, media_type="application/json", headers=_NO_STORE)

        @app.get("/api/v2/integer/catalog/devices")
        def devices(response: Response, site_id: str, after_id: str | None = None,
                    name: str | None = Query(None, max_length=100), device_id: str | None = None,
                    limit: int = Query(100, ge=1, le=500)) -> dict:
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
                          limit: int = Query(100, ge=1, le=500)) -> dict:
            catalog = scope(site_id, response)
            cursor = _optional_id(after_id)
            page = _read_catalog(lambda: catalog.list_organizations(after_id=cursor, limit=limit))
            return {**binding, **_wire_page(page)}

        @app.get("/api/v2/integer/catalog/devices/{device_id}")
        def device(response: Response, site_id: str, device_id: str,
                   after_address_id: str | None = None, after_port_id: str | None = None,
                   limit: int = Query(100, ge=1, le=500)) -> dict:
            catalog = scope(site_id, response)
            identity = _optional_id(device_id)
            if identity is None:
                raise HTTPException(400, "persistent V2 device identity is required", headers=_NO_STORE)
            address_cursor, port_cursor = _optional_id(after_address_id), _optional_id(after_port_id)
            record = _read_catalog(lambda: catalog.get_device(
                identity, after_address_id=address_cursor, after_port_id=port_cursor, limit=limit,
            ))
            if record is None:
                raise HTTPException(404, "persistent V2 device not found", headers=_NO_STORE)
            return {
                **binding, "device": _wire_item(record.device),
                "controller_id": None if record.controller_id is None else encode_id(record.controller_id),
                "addresses": _wire_page(record.addresses), "ports": _wire_page(record.ports),
            }

        yield app
