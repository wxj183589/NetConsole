"""Read-only V2 Catalog route for the integer switch-port current snapshot."""

import re
import sqlite3
import json
from hashlib import sha256
from math import isfinite

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.backend.v2_product_runtime_ssh_drain import install_exact_switch_stop_route, run_native_finite_ssh_collection
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.backend.v2_product_switch_ports_approval import ProductSwitchPortOwner
from netconsole.backend.v2_product_switch_port_history import read_exact_switch_port_history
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
    scheduler: CollectionScheduler | None = None, runtime_owner=None, runtime=None, child_service=None,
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
    if child_service is not None and not child_service.matches(site, scheduler, "SWITCH_PORT_INVENTORY", runtime_owner):
        raise ValueError("switch port child service differs from Catalog owner scope")

    install_exact_switch_stop_route(app,site,launch_id,operation="SWITCH_PORT_INVENTORY",runtime_owner=runtime_owner,
                                    scheduler=scheduler,child_service=child_service)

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

    @app.get("/api/v2/integer/catalog/switch-port-inventory/optical-history")
    def switch_optical_history(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        device_id: str, address_id: str, interface: str, from_ns: str, before_ns: str,
        cursor_ns: str | None = None, cursor_task: str | None = None,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        keys = ["address_id", "before_ns", "device_id", "from_ns", "interface", "requested_launch_id", "site_id"]
        if cursor_ns is not None and cursor_task is not None:
            keys += ["cursor_ns", "cursor_task"]
        if (sorted(key for key, _ in request.query_params.multi_items()) != sorted(keys)
                or request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers
                or (cursor_ns is None) != (cursor_task is None)):
            raise HTTPException(400, "exact switch optical History scope required", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 switch optical History scope changed", headers=_NO_STORE)
        if runtime is None or not site.active():
            raise HTTPException(503, "native switch optical History unavailable", headers=_NO_STORE)
        device, address, start, end = map(_id,(device_id,address_id,from_ns,before_ns))
        cursor = (_id(cursor_ns),_id(cursor_task)) if cursor_ns is not None else None
        from netconsole.utils.interface_normalize import normalize_interface_name
        if (not 1 <= len(interface) <= 80 or not interface.strip() or any(ord(c)<32 or ord(c)==127 for c in interface)
                or not start < end or end-start > 31*86400*10**9 or (cursor and not start<=cursor[0]<end)):
            raise HTTPException(400, "invalid switch optical History selection", headers=_NO_STORE)
        from netconsole.backend.v2_product_switch_port_history import read_exact_switch_port_history
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history
        from math import isfinite
        try:
            with runtime.hold_site() as (native_site, _, __):
                page = read_collection_history(native_site,operation="SWITCH_PORT_INVENTORY",device_id=device,address_id=address,
                    after_observed_at_ns=cursor[0] if cursor else start,before_observed_at_ns=end,
                    after_task_id=cursor[1] if cursor else None,limit=9)
            rows=[]
            for item in page[:8]:
                # Other sources and incomplete captures never become optical values.
                if item.outcome!="OBSERVED" or not (item.raw_locator or "").startswith("switch_port_inventory/"):
                    continue
                exact=read_exact_switch_port_history(runtime,item.task_id,item.session_id,item.raw_receipt_sha256)
                if (exact["device_id"],exact["address_id"],exact["role"],exact["observed_at_ns"],exact["receipt_sha256"]) != (
                        encode_id(device),encode_id(address),item.role,encode_id(item.observed_at_ns),item.raw_receipt_sha256):
                    raise ValueError("switch optical History evidence scope differs")
                matching=[row for row in exact["items"] if normalize_interface_name(row["interface_name"]).casefold()==normalize_interface_name(interface).casefold()]
                def power(field: str, matched_port: list[dict[str, object]] = matching) -> float | None:
                    value=matched_port[0].get(field) if len(matched_port)==1 else None
                    if value is None or re.fullmatch(r"[-+]?\d+(?:\.\d+)?",str(value)) is None:
                        return None
                    candidate=float(value)
                    return candidate if isfinite(candidate) else None
                rx,tx=power("rx_power"),power("tx_power")
                rows.append({"task_id":exact["task_id"],"observed_at_ns":exact["observed_at_ns"],"captured_address":exact["captured_address"],
                    "session_id":encode_id(item.session_id),
                    "role":exact["role"],"vendor":exact["vendor"],"rx_dbm":rx,"tx_dbm":tx,
                    "state":"OBSERVED" if rx is not None else "MISSING_PORT" if not matching else "AMBIGUOUS_PORT" if len(matching)>1 else "MISSING_RX",
                    "receipt_sha256":exact["receipt_sha256"]})
            if not site.active():
                raise ValueError("History lease ended")
        except PermissionError:
            raise HTTPException(403, "switch optical History scope unavailable", headers=_NO_STORE) from None
        except (OSError, ValueError, TypeError, RuntimeError, LookupError, sqlite3.DatabaseError):
            raise HTTPException(503, "switch optical History evidence unavailable", headers=_NO_STORE) from None
        last=page[7] if len(page)>8 else None
        return {"site_id":site_id,"launch_id":launch_id,"device_id":device_id,"address_id":address_id,"interface":interface,
                "items":rows,"scanned_count":min(len(page),8),"evidence":"NATIVE_RAW_REPARSED_COMMITTED_FACTS",
                "next_cursor":{"observed_at_ns":encode_id(last.observed_at_ns),"task_id":encode_id(last.task_id)} if last else None}

    @app.get("/api/v2/integer/catalog/switch-port-inventory/optical-history/export")
    def export_switch_optical_history_page(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        device_id: str, address_id: str, interface: str, from_ns: str, before_ns: str,
        task_ids: str, session_ids: str, receipt_sha256s: str,
    ) -> Response:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        expected_keys = {
            "site_id", "requested_launch_id", "device_id", "address_id", "interface",
            "from_ns", "before_ns", "task_ids", "session_ids", "receipt_sha256s",
        }
        if (len(request.query_params.multi_items()) != len(expected_keys)
                or {key for key, _ in request.query_params.multi_items()} != expected_keys
                or request.headers.get("content-length") not in (None, "0") or "transfer-encoding" in request.headers):
            raise HTTPException(400, "exact switch optical History export scope required", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 switch optical History scope changed", headers=_NO_STORE)
        if runtime is None or not site.active():
            raise HTTPException(503, "native switch optical History unavailable", headers=_NO_STORE)
        device, address, start, end = map(_id, (device_id, address_id, from_ns, before_ns))
        task_values = task_ids.split(",")
        session_values = session_ids.split(",")
        receipt_values = receipt_sha256s.split(",")
        from netconsole.utils.interface_normalize import normalize_interface_name
        if (not 1 <= len(interface) <= 80 or not interface.strip()
                or any(ord(char) < 32 or ord(char) == 127 for char in interface)
                or not start < end or end - start > 31 * 86400 * 10**9
                or not 1 <= len(task_values) <= 8 or len(session_values) != len(task_values)
                or len(receipt_values) != len(task_values) or len(set(task_values)) != len(task_values)
                or any(re.fullmatch(r"[a-f0-9]{64}", digest) is None for digest in receipt_values)):
            raise HTTPException(400, "invalid switch optical History export selection", headers=_NO_STORE)
        task_values_int = list(map(_id, task_values))
        session_values_int = list(map(_id, session_values))
        try:
            rows = []
            for task, session, receipt in zip(task_values_int, session_values_int, receipt_values, strict=True):
                exact = read_exact_switch_port_history(runtime, task, session, receipt)
                observed = int(exact["observed_at_ns"])
                if ((exact["task_id"], exact["session_id"]) != (encode_id(task), encode_id(session))
                        or (exact["device_id"], exact["address_id"]) != (encode_id(device), encode_id(address))
                        or not start <= observed < end or exact["receipt_sha256"] != receipt):
                    raise ValueError("switch optical History export evidence scope differs")
                matching = [
                    item for item in exact["items"]
                    if normalize_interface_name(item["interface_name"]).casefold()
                    == normalize_interface_name(interface).casefold()
                ]
                port = matching[0] if len(matching) == 1 else {}
                def power(field: str) -> float | None:
                    value = port.get(field)
                    if value is None or re.fullmatch(r"[-+]?\d+(?:\.\d+)?", str(value)) is None:
                        return None
                    candidate = float(value)
                    return candidate if isfinite(candidate) else None
                rx, tx = power("rx_power"), power("tx_power")
                state = ("OBSERVED" if rx is not None else "MISSING_PORT" if not matching
                         else "AMBIGUOUS_PORT" if len(matching) > 1 else "MISSING_RX")
                rows.append({
                    "task_id": exact["task_id"], "session_id": encode_id(session),
                    "observed_at_ns": exact["observed_at_ns"], "captured_address": exact["captured_address"],
                    "role": exact["role"], "vendor": exact["vendor"], "interface": interface,
                    "rx_dbm": rx, "tx_dbm": tx, "state": state,
                    "receipt_sha256": receipt,
                })
            if not site.active():
                raise ValueError("History lease ended")
        except PermissionError:
            raise HTTPException(403, "switch optical History export scope unavailable", headers=_NO_STORE) from None
        except (OSError, ValueError, TypeError, RuntimeError, LookupError, sqlite3.DatabaseError):
            raise HTTPException(503, "switch optical History Raw/Facts evidence unavailable", headers=_NO_STORE) from None
        payload = json.dumps({
            "model": "netconsole-v2-integer", "schema_version": 1,
            "site_id": site_id, "launch_id": launch_id, "device_id": device_id, "address_id": address_id,
            "interface": interface, "from_ns": from_ns, "before_ns": before_ns,
            "evidence": "NATIVE_RAW_REPARSED_COMMITTED_FACTS", "items": rows,
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(payload) > 256 * 1024:
            raise HTTPException(413, "switch optical History export exceeds the bounded page size", headers=_NO_STORE)
        response.headers.update({
            "Cache-Control": "no-store", "Content-Type": "application/json",
            "Content-Length": str(len(payload)), "X-NetConsole-Switch-Optical-Page-SHA256": sha256(payload).hexdigest(),
        })
        return Response(content=payload, headers=response.headers)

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
            confirmed = (child_service.recover("SWITCH_PORT_INVENTORY", device, address, dispatch_id)
                         if child_service is not None else runtime_owner.recover_exact(device,address,dispatch_id))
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
            if child_service is None:
                result = run_native_finite_ssh_collection(
                    scheduler, site=site, operation="SWITCH_PORT_INVENTORY", device_id=device, address_id=address,
                    dispatch_id=dispatch_id, runtime_owner=runtime_owner if use_runtime else None,
                    fixed_owner=owner if not use_runtime else None,
                )
            elif use_runtime:
                result = child_service.run("SWITCH_PORT_INVENTORY", device, address, dispatch_id)
            else:
                result = child_service.run_fixed("SWITCH_PORT_INVENTORY", owner, dispatch_id)
            return {
                "site_id": encode_id(site.site_id), "launch_id": launch_id,
                "device_id": encode_id(device), "address_id": encode_id(address), **result,
            }
        except PermissionError:
            raise HTTPException(403, "operator switch port approval unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError, RuntimeError):
            raise HTTPException(503, "switch port collection did not publish current", headers=_NO_STORE) from None


__all__ = ["install_persistent_switch_ports_route"]
