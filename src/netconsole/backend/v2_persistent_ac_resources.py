"""AC resource collection route inside the authenticated integer Catalog."""

import re
import sqlite3

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.backend.v2_product_ac_resources_approval import ProductAcResourceOwner
from netconsole.backend.v2_persistent_collection_admission import run_catalog_collection
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import encode_id, require_id

_NO_STORE = {"Cache-Control": "no-store"}


def _id(value: str) -> int:
    if re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise HTTPException(400, "invalid integer AC resource identity", headers=_NO_STORE)
    try:
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer AC resource identity", headers=_NO_STORE) from None


def install_persistent_ac_resource_route(
    app: FastAPI, site, launch_id: str, *, owner: ProductAcResourceOwner | None = None,
    scheduler: CollectionScheduler | None = None, runtime_owner=None,
) -> None:
    if (owner is not None or runtime_owner is not None) and type(scheduler) is not CollectionScheduler:
        raise ValueError("Host collection owner requires the shared Catalog scheduler")
    if owner is not None and (
        type(owner) is not ProductAcResourceOwner or owner.request.site_id != site.site_id
        or not owner.matches(owner.live_static_enrollment.catalog, launch_id)
        or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory
    ):
        raise ValueError("AC resource owner differs from authenticated Catalog scope")

    if runtime_owner is not None:
        from netconsole.backend.v2_product_runtime_ac_resources import ProductRuntimeAcResourceCoordinator
        if (type(runtime_owner) is not ProductRuntimeAcResourceCoordinator
                or not runtime_owner.matches(runtime_owner.live_static_enrollment.catalog,launch_id)
                or runtime_owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory):
            raise ValueError("runtime AC resource owner differs from authenticated Catalog scope")

    @app.post("/api/v2/integer/catalog/ac-fit-ap-resources/collect")
    def collect_ac_resources(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        ac_id: str, address_id: str,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "persistent V2 AC resource scope changed", headers=_NO_STORE)
        if (
            sorted(key for key, _ in request.query_params.multi_items())
            != ["ac_id", "address_id", "requested_launch_id", "site_id"]
            or request.headers.get("content-length") not in (None, "0")
            or "transfer-encoding" in request.headers
        ):
            raise HTTPException(400, "AC resource collection accepts only exact scope, no payload", headers=_NO_STORE)
        ac, address = _id(ac_id), _id(address_id)
        dispatch_id = request.headers.get("x-netconsole-ac-resource-request")
        use_runtime = runtime_owner is not None and runtime_owner.has_request(dispatch_id)
        if not use_runtime and (owner is None or (ac, address) != (owner.request.ac_id, owner.request.address_id)):
            raise HTTPException(403, "operator AC resource approval required", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            return {
                "site_id": encode_id(site.site_id), "launch_id": launch_id,
                "ac_id": encode_id(ac), "address_id": encode_id(address),
                **run_catalog_collection(
                    scheduler, operation="AC_FIT_AP_RESOURCES", site_id=site.site_id,
                    device_id=ac, lease_active=site.active,
                    run=(lambda: runtime_owner.run(ac,address,dispatch_id=dispatch_id)) if use_runtime else (lambda: owner.run(dispatch_id=dispatch_id)),
                ),
            }
        except PermissionError:
            raise HTTPException(403, "operator AC resource approval unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, TypeError, ValueError, RuntimeError):
            raise HTTPException(503, "AC resource collection did not publish Current", headers=_NO_STORE) from None
