"""Authenticated execution of an already privately confirmed V2 save request."""

import re
from sqlite3 import DatabaseError

from fastapi import HTTPException, Request, Response

from netconsole.backend.v2_product_runtime_config_save_force import ProductRuntimeConfigSaveForceCoordinator
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import require_id

_NO_STORE = {"Cache-Control": "no-store"}
_BASE = "/api/v2/integer/catalog/config-save-force"
_KEYS = ["address_id", "device_id", "requested_launch_id", "site_id"]
_ID = re.compile(r"[1-9][0-9]{0,18}")
_REQUEST_ID = re.compile(r"[0-9a-f]{32}")


def install_persistent_config_save_force(app, site, launch_id, *, owner, scheduler, launch_stopping):
    if (type(owner) is not ProductRuntimeConfigSaveForceCoordinator or type(scheduler) is not CollectionScheduler
            or not owner.matches(owner.live_static_enrollment.catalog, launch_id)
            or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory):
        raise PermissionError("configuration write owner differs from the selected native Catalog")

    def lease_active():
        return site.active() and not launch_stopping()

    def selected(request, response, site_id, requested_launch_id, device_id, address_id):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (sorted(key for key, _ in request.query_params.multi_items()) != _KEYS
                or request.headers.get("content-length") not in (None, "0")
                or "transfer-encoding" in request.headers):
            raise HTTPException(400, "configuration write requires exact selection", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "configuration write site scope changed", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "configuration write lease ended", headers=_NO_STORE)
        try:
            ids = (device_id, address_id)
            if not all(_ID.fullmatch(value) for value in ids):
                raise ValueError("noncanonical configuration write target")
            device, address = (require_id(int(value)) for value in ids)
        except ValueError:
            raise HTTPException(400, "invalid configuration write target", headers=_NO_STORE) from None
        requests = request.headers.getlist("x-netconsole-config-save-force-request")
        if len(requests) != 1 or not _REQUEST_ID.fullmatch(requests[0]):
            raise HTTPException(403, "configuration write private dispatch required", headers=_NO_STORE)
        return device, address, requests[0]

    @app.post(_BASE + "/execute")
    def execute(request: Request, response: Response, site_id: str, requested_launch_id: str,
                device_id: str, address_id: str):
        device, address, dispatch = selected(request, response, site_id, requested_launch_id, device_id, address_id)
        try:
            result = owner.run_scheduled(scheduler, device, address, dispatch, lease_active)
        except PermissionError:
            raise HTTPException(403, "configuration write prepared target or credential differs", headers=_NO_STORE) from None
        except (OSError, DatabaseError, ValueError, RuntimeError):
            raise HTTPException(503, "configuration write finalization unavailable", headers=_NO_STORE) from None
        return {
            "site_id": site_id, "launch_id": launch_id, "device_id": device_id, "address_id": address_id,
            "task_id": result["task_id"], "session_id": result["session_id"], "status": result["outcome"].lower(),
            "raw_receipt_sha256": result["raw_receipt_sha256"], "drain": result["drain"],
        }
