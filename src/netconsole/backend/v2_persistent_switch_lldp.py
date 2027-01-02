"""Bounded current switch LLDP route on an authenticated closed integer Catalog."""

import re
import sqlite3

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.backend.v2_product_switch_lldp_approval import ProductSwitchLldpOwner
from netconsole.backend.v2_product_runtime_ssh_drain import install_exact_switch_stop_route, run_native_finite_ssh_collection
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_switch_lldp import SwitchLldpPageChanged, read_switch_lldp_current

_NO_STORE = {"Cache-Control": "no-store"}


def _id(value: str) -> int:
    try:
        if re.fullmatch("[1-9][0-9]{0,18}", value) is None:
            raise ValueError
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer switch LLDP identity", headers=_NO_STORE) from None


def install_persistent_switch_lldp_route(
    app: FastAPI, site, launch_id: str, *, owner: ProductSwitchLldpOwner | None = None,
    scheduler: CollectionScheduler | None = None, runtime_owner=None, child_service=None,
) -> None:
    if (owner is not None or runtime_owner is not None) and type(scheduler) is not CollectionScheduler:
        raise ValueError("Host collection owner requires the shared Catalog scheduler")
    if owner is not None and (
        type(owner) is not ProductSwitchLldpOwner or owner.request.site_id != site.site_id
        or not owner.matches(owner.live_static_enrollment.catalog, launch_id)
        or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory
    ):
        raise ValueError("switch LLDP owner differs from authenticated Catalog scope")

    if runtime_owner is not None:
        from netconsole.backend.v2_product_runtime_switch_lldp import ProductRuntimeSwitchLldpCoordinator
        if (type(runtime_owner) is not ProductRuntimeSwitchLldpCoordinator
                or not runtime_owner.matches(runtime_owner.live_static_enrollment.catalog, launch_id)
                or runtime_owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory):
            raise ValueError("runtime LLDP owner differs from authenticated Catalog scope")
    if child_service is not None and not child_service.matches(site, scheduler, "SWITCH_LLDP", runtime_owner):
        raise ValueError("switch LLDP child service differs from Catalog owner scope")

    install_exact_switch_stop_route(app,site,launch_id,operation="SWITCH_LLDP",runtime_owner=runtime_owner,
                                    scheduler=scheduler,child_service=child_service)

    @app.get("/api/v2/integer/catalog/switch-lldp")
    def switch_lldp(
        request: Request, response: Response, site_id: str, requested_launch_id: str, device_id: str, address_id: str,
        cursor: str | None = Query(None, max_length=68), limit: int = Query(40, ge=1, le=100),
    ) -> dict:
        expected_keys = ["address_id", "device_id", "requested_launch_id", "site_id"]
        if "limit" in request.query_params:
            expected_keys.append("limit")
        if cursor is not None:
            expected_keys.append("cursor")
        if (sorted(key for key, _ in request.query_params.multi_items()) != sorted(expected_keys)
                or request.headers.get("content-length") not in (None, "0")
                or "transfer-encoding" in request.headers):
            raise HTTPException(400, "switch LLDP accepts only exact scope", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 switch LLDP scope changed", headers=_NO_STORE)
        switch, address = _id(device_id), _id(address_id)
        if cursor is not None and re.fullmatch(r"[a-f0-9]{64}:[1-9][0-9]{0,2}", cursor) is None:
            raise HTTPException(400, "invalid switch LLDP cursor", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            if runtime_owner is not None and "dynamic" not in site.domains:
                page = runtime_owner.read_current(device_id=switch, address_id=address, limit=limit, cursor=cursor)
            elif owner is not None and "dynamic" not in site.domains:
                page = owner.read_current(device_id=switch, address_id=address, limit=limit, cursor=cursor)
            else:
                page = read_switch_lldp_current(site, device_id=switch, address_id=address, limit=limit, cursor=cursor)
        except PermissionError:
            raise HTTPException(403, "operator switch LLDP read scope required", headers=_NO_STORE) from None
        except LookupError:
            raise HTTPException(404, "switch LLDP target is not enrolled", headers=_NO_STORE) from None
        except SwitchLldpPageChanged:
            raise HTTPException(409, "switch LLDP observation changed", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError, RuntimeError):
            raise HTTPException(503, "switch LLDP current data unavailable", headers=_NO_STORE) from None
        response.headers.update(_NO_STORE)
        return {
            "site_id": encode_id(site.site_id), "launch_id": launch_id, "device_id": encode_id(switch),
            "address_id": encode_id(address), **page,
        }

    @app.get("/api/v2/integer/catalog/switch-lldp/collect/status")
    def collect_status(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        device_id: str, address_id: str,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 switch LLDP scope changed", headers=_NO_STORE)
        if sorted(key for key, _ in request.query_params.multi_items()) != [
            "address_id", "device_id", "requested_launch_id", "site_id",
        ]:
            raise HTTPException(400, "switch LLDP accepts only exact scope", headers=_NO_STORE)
        switch, address = _id(device_id), _id(address_id)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        available = (
            owner is not None and (switch, address) == (owner.request.device_id, owner.request.address_id)
            and owner.collection_available()
        )
        return {
            "site_id": encode_id(site.site_id), "launch_id": launch_id, "device_id": encode_id(switch),
            "address_id": encode_id(address), "collection_available": available,
        }

    @app.post("/api/v2/integer/catalog/switch-lldp/collect/recover")
    def recover_switch(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        device_id: str, address_id: str,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 switch LLDP recovery scope changed", headers=_NO_STORE)
        if (sorted(key for key, _ in request.query_params.multi_items())
                != ["address_id", "device_id", "requested_launch_id", "site_id"]
                or request.headers.get("content-length") not in (None, "0")
                or "transfer-encoding" in request.headers):
            raise HTTPException(400, "switch LLDP recovery requires only exact scope", headers=_NO_STORE)
        switch,address = _id(device_id),_id(address_id)
        dispatch_id = request.headers.get("x-netconsole-switch-request")
        if runtime_owner is None or not runtime_owner.has_request(dispatch_id):
            raise HTTPException(403, "original switch LLDP owner required", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            confirmed = (child_service.recover("SWITCH_LLDP", switch, address, dispatch_id)
                         if child_service is not None else runtime_owner.recover_exact(switch,address,dispatch_id))
        except PermissionError:
            raise HTTPException(403, "original switch LLDP recovery scope differs",headers=_NO_STORE) from None
        except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
            confirmed = False
        return {"site_id":encode_id(site.site_id),"launch_id":launch_id,"device_id":encode_id(switch),
                "address_id":encode_id(address),"status":"drained" if confirmed else "unconfirmed"}

    @app.post("/api/v2/integer/catalog/switch-lldp/collect")
    def collect_switch(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        device_id: str, address_id: str,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 switch LLDP scope changed", headers=_NO_STORE)
        if (
            sorted(key for key, _ in request.query_params.multi_items())
            != ["address_id", "device_id", "requested_launch_id", "site_id"]
            or request.headers.get("content-length") not in (None, "0")
            or "transfer-encoding" in request.headers
        ):
            raise HTTPException(400, "switch LLDP accepts only exact scope, no payload", headers=_NO_STORE)
        switch, address = _id(device_id), _id(address_id)
        dispatch_id = request.headers.get("x-netconsole-switch-request")
        use_runtime = runtime_owner is not None and runtime_owner.has_request(dispatch_id)
        if not use_runtime and (owner is None or (switch, address) != (owner.request.device_id, owner.request.address_id)):
            raise HTTPException(403, "operator switch LLDP approval required", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            if child_service is None:
                result = run_native_finite_ssh_collection(
                    scheduler, site=site, operation="SWITCH_LLDP", device_id=switch, address_id=address,
                    dispatch_id=dispatch_id, runtime_owner=runtime_owner if use_runtime else None,
                    fixed_owner=owner if not use_runtime else None,
                )
            elif use_runtime:
                result = child_service.run("SWITCH_LLDP", switch, address, dispatch_id)
            else:
                result = child_service.run_fixed("SWITCH_LLDP", owner, dispatch_id)
            return {
                "site_id": encode_id(site.site_id), "launch_id": launch_id, "device_id": encode_id(switch),
                "address_id": encode_id(address), **result,
            }
        except PermissionError:
            raise HTTPException(403, "operator switch LLDP approval unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError, RuntimeError):
            raise HTTPException(503, "switch LLDP collection did not publish current", headers=_NO_STORE) from None
