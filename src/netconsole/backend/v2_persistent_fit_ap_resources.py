"""Read the V2 AC FIT-AP resource snapshot through the authenticated Catalog."""

import re
import sqlite3

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.backend.v2_product_ac_resources_approval import ProductAcResourceOwner
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_fit_ap_resources import read_fit_ap_resource_current

_NO_STORE = {"Cache-Control": "no-store"}


def _id(value: str) -> int:
    if re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise HTTPException(400, "invalid integer AC resource identity", headers=_NO_STORE)
    try:
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer AC resource identity", headers=_NO_STORE) from None


def install_persistent_fit_ap_resources_route(
    app: FastAPI, site, launch_id: str, *, owner: ProductAcResourceOwner | None = None,
) -> None:
    if owner is not None and (
        type(owner) is not ProductAcResourceOwner or owner.request.site_id != site.site_id
        or not owner.matches(owner.live_static_enrollment.catalog, launch_id)
        or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory
    ):
        raise ValueError("AC resource owner differs from authenticated Catalog scope")
    @app.get("/api/v2/integer/catalog/ac-fit-ap-resources")
    def ac_fit_ap_resources(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        ac_id: str, address_id: str, limit: int = Query(100, ge=1, le=1000),
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "persistent V2 AC resource scope changed", headers=_NO_STORE)
        # FastAPI has already validated the bounded limit; identity and site
        # checks remain explicit because this route is also exposed in copies.
        ac, address = _id(ac_id), _id(address_id)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            if owner is not None and "dynamic" not in site.domains:
                current = owner.read_current(ac_id=ac, address_id=address)
            else:
                current = read_fit_ap_resource_current(site, ac_id=ac, address_id=address)
        except PermissionError:
            raise HTTPException(403, "operator AC resource read scope required", headers=_NO_STORE) from None
        except LookupError:
            raise HTTPException(404, "AC resource target is not enrolled", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, TypeError, ValueError, RuntimeError):
            raise HTTPException(503, "AC resource Current is unavailable", headers=_NO_STORE) from None
        return {
            "site_id": encode_id(site.site_id), "launch_id": launch_id,
            "ac_id": encode_id(ac), "address_id": encode_id(address),
            "status": current["status"],
            "source_id": None if current.get("source_id") is None else encode_id(current["source_id"]),
            "generation_id": None if current.get("generation_id") is None else encode_id(current["generation_id"]),
            "observed_at_ns": None if current.get("observed_at_ns") is None else str(current["observed_at_ns"]),
            "evidence": current.get("evidence"), "items": current["items"][:limit],
        }
