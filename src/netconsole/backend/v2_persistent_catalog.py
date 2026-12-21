"""Authenticated, optional persistent V2 Catalog capability; no legacy fallback."""
from collections.abc import Iterator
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

_NO_STORE = {"Cache-Control": "no-store"}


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

        @app.get("/api/v2/integer/catalog/devices")
        def devices(response: Response, site_id: str, after_id: str | None = None,
                    limit: int = Query(100, ge=1, le=500)) -> dict:
            if site_id != str(binding["site_id"]):
                raise HTTPException(409, "persistent V2 site scope changed", headers=_NO_STORE)
            try:
                if after_id is not None and re.fullmatch("[1-9][0-9]{0,18}", after_id) is None:
                    raise ValueError
                offset = None if after_id is None else require_id(int(after_id))
            except ValueError as exc:
                raise HTTPException(400, "invalid persistent V2 cursor", headers=_NO_STORE) from exc
            try:
                page = IntegerCatalog(site).list_devices(after_id=offset, limit=limit)
            except (OSError, sqlite3.DatabaseError, ValueError) as exc:
                raise HTTPException(503, "persistent V2 Catalog unavailable", headers=_NO_STORE) from exc
            response.headers.update(_NO_STORE)
            return {
                **binding, "has_more": page.has_more,
                "next_cursor": None if page.next_cursor is None else encode_id(page.next_cursor),
                "items": [{
                    key: encode_id(value) if value is not None and key.endswith("_id") else value
                    for key, value in asdict(row).items()
                } for row in page.items],
            }

        yield app
