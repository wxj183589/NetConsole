"""Exact selected-device diagnostic collection over the native V2 Owner."""
import re
import sqlite3
from contextlib import nullcontext

from fastapi import HTTPException, Request, Response

from netconsole.backend.v2_product_runtime_config_snapshot import ProductRuntimeConfigSnapshotCoordinator
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import require_id

_NO_STORE = {"Cache-Control": "no-store"}
_BASE = "/api/v2/integer/catalog/device-diagnostic"


def _integer(value):
    if type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise ValueError("noncanonical device diagnostic identity")
    return require_id(int(value))


def install_persistent_device_diagnostic_routes(app, site, launch_id, *, owner, scheduler, runtime=None):
    if owner is not None and (type(owner) is not ProductRuntimeConfigSnapshotCoordinator
            or owner.operation != "DEVICE_DIAGNOSTIC"
            or type(scheduler) is not CollectionScheduler
            or not owner.matches(owner.live_static_enrollment.catalog, launch_id)
            or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory):
        raise PermissionError("device diagnostic owner differs from selected native Catalog")

    def collect(request: Request, response: Response, site_id: str, requested_launch_id: str,
                device_id: str, address_id: str):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (sorted(key for key, _ in request.query_params.multi_items())
                != ["address_id", "device_id", "requested_launch_id", "site_id"]
                or request.headers.get("content-length") not in (None, "0")
                or "transfer-encoding" in request.headers):
            raise HTTPException(400, "device diagnostic requires exact selection", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "device diagnostic site scope changed", headers=_NO_STORE)
        try:
            device, address = _integer(device_id), _integer(address_id)
        except ValueError:
            raise HTTPException(400, "invalid device diagnostic target", headers=_NO_STORE) from None
        if owner is None or not site.active():
            raise HTTPException(503, "device diagnostic native capability unavailable", headers=_NO_STORE)
        dispatch = request.headers.get("x-netconsole-device-diagnostic-request")
        if not owner.has_request(dispatch):
            raise HTTPException(403, "device diagnostic private dispatch required", headers=_NO_STORE)
        try:
            result = owner.run_scheduled(scheduler, device, address, dispatch, site.active)
        except PermissionError:
            raise HTTPException(403, "device diagnostic prepared target or credential differs", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError, RuntimeError):
            raise HTTPException(503, "device diagnostic finalization unavailable", headers=_NO_STORE) from None
        return {
            "site_id": site_id, "launch_id": launch_id, "device_id": device_id, "address_id": address_id,
            "task_id": result["task_id"], "session_id": result["session_id"],
            "status": result["outcome"].lower(), "count": result["fact_count"],
            "raw_receipt_sha256": result["raw_receipt_sha256"],
        }

    def software_version_current(request: Request, response: Response, site_id: str, requested_launch_id: str,
                                 device_id: str, address_id: str):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (sorted(key for key, _ in request.query_params.multi_items())
                != ["address_id", "device_id", "requested_launch_id", "site_id"]):
            raise HTTPException(400, "software version requires exact selected target", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "software version site scope changed", headers=_NO_STORE)
        try:
            device, address = _integer(device_id), _integer(address_id)
        except ValueError:
            raise HTTPException(400, "invalid software version Current identity", headers=_NO_STORE) from None
        try:
            from netconsole.repositories.v2_config_snapshot_schema import require_device_diagnostic_schema
            from netconsole.repositories.v2_persistent_device_software_version import read_device_software_version_current
            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, _, __):
                require_device_diagnostic_schema(owned)
                result = read_device_software_version_current(owned, device_id=device, address_id=address)
            if not site.active():
                raise PermissionError("software version Current lease ended")
        except LookupError:
            raise HTTPException(404, "software version target is not enrolled", headers=_NO_STORE) from None
        except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
            raise HTTPException(503, "software version Current unavailable", headers=_NO_STORE) from None
        return {
            **result, "site_id": site_id, "launch_id": launch_id,
            "device_id": device_id, "address_id": address_id,
            **({"source_id": str(result["source_id"]), "generation_id": str(result["generation_id"])}
               if result.get("status") == "observed" else {}),
        }

    def software_version_history(request: Request, response: Response, site_id: str, requested_launch_id: str,
                                 device_id: str, address_id: str, after_observed_at_ns: str | None = None,
                                 after_task_id: str | None = None, limit: int = 20):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        allowed = {"site_id", "requested_launch_id", "device_id", "address_id",
                   "after_observed_at_ns", "after_task_id", "limit"}
        required = {"site_id", "requested_launch_id", "device_id", "address_id"}
        if len(keys) != len(set(keys)) or not required <= set(keys) or set(keys) - allowed:
            raise HTTPException(400, "software version History requires exact selected target", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "software version History scope changed", headers=_NO_STORE)
        if (after_observed_at_ns is None) != (after_task_id is None) or not 1 <= limit <= 100:
            raise HTTPException(400, "invalid software version History cursor or page size", headers=_NO_STORE)
        try:
            device, address = _integer(device_id), _integer(address_id)
            after = None if after_task_id is None else (_integer(after_observed_at_ns), _integer(after_task_id))
        except ValueError:
            raise HTTPException(400, "invalid software version History identity or cursor", headers=_NO_STORE) from None
        try:
            from netconsole.repositories.v2_config_snapshot_schema import require_device_diagnostic_schema
            from netconsole.repositories.v2_persistent_device_software_version import read_device_software_version_history
            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, _, __):
                require_device_diagnostic_schema(owned)
                items, next_cursor = read_device_software_version_history(
                    owned, device_id=device, address_id=address, after=after, limit=limit,
                )
            if not site.active():
                raise PermissionError("software version History lease ended")
        except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
            raise HTTPException(503, "software version History unavailable", headers=_NO_STORE) from None
        if runtime is None:
            for item in items:
                item["raw_receipt_sha256"] = None
        return {
            "site_id": site_id, "launch_id": launch_id, "device_id": device_id, "address_id": address_id,
            "items": [{**item, **{key: str(item[key]) for key in
                         ("task_id", "session_id", "site_id", "device_id", "address_id",
                          "source_id", "generation_id")}} for item in items],
            "next_cursor": None if next_cursor is None else
                {"observed_at_ns": str(next_cursor[0]), "task_id": str(next_cursor[1])},
        }

    app.add_api_route(_BASE + "/collect", collect, methods=["POST"], name="v2-device-diagnostic-collect")
    app.add_api_route(_BASE + "/software-version/current", software_version_current, methods=["GET"],
                      name="v2-device-software-version-current")
    app.add_api_route(_BASE + "/software-version/history", software_version_history, methods=["GET"],
                      name="v2-device-software-version-history")
