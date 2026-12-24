"""Read-only V2 Catalog route for the integer switch-port current snapshot."""

import re
import sqlite3

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.backend.v2_product_runtime_ssh_drain import install_exact_switch_stop_route, run_native_finite_ssh_collection
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.backend.v2_product_switch_ports_approval import ProductSwitchPortOwner
from netconsole.repositories.v2_persistent_switch_ports import read_switch_port_current

_NO_STORE = {"Cache-Control": "no-store"}


def _id(value: str) -> int:
    try:
        if re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
            raise ValueError
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer switch port identity", headers=_NO_STORE) from None


def install_persistent_switch_ports_route(
    app: FastAPI, site, launch_id: str, *, owner: ProductSwitchPortOwner | None = None,
    scheduler: CollectionScheduler | None = None, runtime_owner=None,
) -> None:
    if (owner is not None or runtime_owner is not None) and type(scheduler) is not CollectionScheduler:
        raise ValueError("Host collection owner requires the shared Catalog scheduler")
    if owner is not None and (
        type(owner) is not ProductSwitchPortOwner or owner.request.site_id != site.site_id
        or not owner.matches(owner.live_static_enrollment.catalog, launch_id)
        or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory
    ):
        raise ValueError("switch port owner differs from authenticated Catalog scope")
    """Install only the read path; collection admission remains a shared integration point."""

    if runtime_owner is not None:
        from netconsole.backend.v2_product_runtime_switch_ports import ProductRuntimeSwitchPortCoordinator
        if (type(runtime_owner) is not ProductRuntimeSwitchPortCoordinator
                or not runtime_owner.matches(runtime_owner.live_static_enrollment.catalog, launch_id)
                or runtime_owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory):
            raise ValueError("runtime switch port owner differs from authenticated Catalog scope")

    install_exact_switch_stop_route(app,site,launch_id,operation="SWITCH_PORT_INVENTORY",runtime_owner=runtime_owner,scheduler=scheduler)

    @app.get("/api/v2/integer/catalog/switch-port-inventory")
    def switch_port_inventory(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        device_id: str, address_id: str,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (sorted(key for key, _ in request.query_params.multi_items()) != [
            "address_id", "device_id", "requested_launch_id", "site_id",
        ] or request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
            raise HTTPException(400, "switch port accepts only exact scope", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 switch port scope changed", headers=_NO_STORE)
        device, address = _id(device_id), _id(address_id)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            if runtime_owner is not None and "dynamic" not in site.domains:
                current = runtime_owner.read_current(device_id=device, address_id=address)
            elif owner is not None and "dynamic" not in site.domains:
                current = owner.read_current(device_id=device, address_id=address)
            else:
                current = read_switch_port_current(site, device_id=device, address_id=address)
        except PermissionError:
            raise HTTPException(403, "operator switch port read scope required", headers=_NO_STORE) from None
        except LookupError:
            raise HTTPException(404, "switch port target is not enrolled", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError, RuntimeError):
            raise HTTPException(503, "switch port current data unavailable", headers=_NO_STORE) from None
        return {
            "site_id": encode_id(site.site_id), "launch_id": launch_id,
            "device_id": encode_id(device), "address_id": encode_id(address), **current,
        }

    @app.post("/api/v2/integer/catalog/switch-port-inventory/collect/recover")
    def recover_switch_ports(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        device_id: str, address_id: str,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 switch port recovery scope changed", headers=_NO_STORE)
        if (sorted(key for key, _ in request.query_params.multi_items())
                != ["address_id", "device_id", "requested_launch_id", "site_id"]
                or request.headers.get("content-length") not in (None, "0")
                or "transfer-encoding" in request.headers):
            raise HTTPException(400, "switch port recovery requires only exact scope", headers=_NO_STORE)
        device,address = _id(device_id),_id(address_id)
        dispatch_id = request.headers.get("x-netconsole-switch-port-request")
        if runtime_owner is None or not runtime_owner.has_request(dispatch_id):
            raise HTTPException(403, "original switch port owner required", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            confirmed = runtime_owner.recover_exact(device,address,dispatch_id)
        except PermissionError:
            raise HTTPException(403, "original switch port recovery scope differs",headers=_NO_STORE) from None
        except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
            confirmed = False
        return {"site_id":encode_id(site.site_id),"launch_id":launch_id,"device_id":encode_id(device),
                "address_id":encode_id(address),"status":"drained" if confirmed else "unconfirmed"}

    @app.post("/api/v2/integer/catalog/switch-port-inventory/collect")
    def collect_switch_port_inventory(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        device_id: str, address_id: str,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (sorted(key for key, _ in request.query_params.multi_items()) != [
            "address_id", "device_id", "requested_launch_id", "site_id",
        ] or request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
            raise HTTPException(400, "switch port accepts only exact scope", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 switch port scope changed", headers=_NO_STORE)
        device, address = _id(device_id), _id(address_id)
        dispatch_id = request.headers.get("x-netconsole-switch-port-request")
        use_runtime = runtime_owner is not None and runtime_owner.has_request(dispatch_id)
        if not use_runtime and (owner is None or (device, address) != (owner.request.device_id, owner.request.address_id)):
            raise HTTPException(403, "switch port target differs from approved scope", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            return {
                "site_id": encode_id(site.site_id), "launch_id": launch_id,
                "device_id": encode_id(device), "address_id": encode_id(address),
                **run_native_finite_ssh_collection(
                    scheduler,site=site,operation="SWITCH_PORT_INVENTORY",device_id=device,address_id=address,
                    dispatch_id=dispatch_id,runtime_owner=runtime_owner if use_runtime else None,
                    fixed_owner=owner if not use_runtime else None,
                ),
            }
        except PermissionError:
            raise HTTPException(403, "operator switch port approval unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError, RuntimeError):
            raise HTTPException(503, "switch port collection did not publish current", headers=_NO_STORE) from None


__all__ = ["install_persistent_switch_ports_route"]
