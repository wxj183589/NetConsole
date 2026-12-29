"""AC resource collection route inside the authenticated integer Catalog."""

import re
import sqlite3

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.backend.v2_product_ac_resources_approval import ProductAcResourceOwner
from netconsole.backend.v2_product_runtime_ssh_drain import run_native_finite_ssh_collection
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_ac_resource_batch_origins import read_ac_resource_batch_targets
from netconsole.repositories.v2_persistent_collection_tasks import read_closed_collection_task

_NO_STORE = {"Cache-Control": "no-store"}
_RECOVERED_STATES = {
    "COMPLETED": "observed", "RAW_ONLY": "raw_only", "FAILED": "failed", "CANCELLED": "cancelled",
    "ADMITTED": "drain_unconfirmed", "RUNNING": "drain_unconfirmed", "DRAIN_UNCONFIRMED": "drain_unconfirmed",
    "DISPATCH_CLAIMED": "drain_unconfirmed", "UNCONFIRMED": "drain_unconfirmed",
}


def _id(value: str) -> int:
    if re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise HTTPException(400, "invalid integer AC resource identity", headers=_NO_STORE)
    try:
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer AC resource identity", headers=_NO_STORE) from None


def _read_prior_batch(runtime, batch_launch_id: str, batch_id: str) -> dict:
    with runtime.hold_site() as (site, _, __), site.transaction_guard():
        origins = read_ac_resource_batch_targets(site, launch_id=batch_launch_id, batch_id=batch_id)
        if not origins:
            raise LookupError("ordinary AC resource batch not found")
        selected_count = origins[0][0].selected_count
        items = []
        for _, admission, address in origins:
            task = read_closed_collection_task(site, admission.task_id)
            if (task is None or (task.session_id, task.operation) != (admission.session_id, admission.operation)
                    or task.state not in _RECOVERED_STATES):
                raise ValueError("ordinary AC resource batch task evidence changed")
            state = _RECOVERED_STATES[task.state]
            unconfirmed = state == "drain_unconfirmed"
            items.append({
                "ac_id": str(admission.device_id), "address_id": str(admission.address_id),
                "role": admission.role, "address": address, "name": None, "state": state,
                "reason": "prior_launch_drain_unconfirmed" if unconfirmed else None,
                "task_id": str(admission.task_id), "session_id": str(admission.session_id),
                "fact_count": None if unconfirmed else task.fact_count,
                "raw_receipt_sha256": None if unconfirmed else task.raw_receipt_sha256,
            })
    states = {item["state"] for item in items}
    status = "partial"
    if "drain_unconfirmed" in states:
        status = "drain_unconfirmed"
    elif len(items) == selected_count and states <= {"observed", "raw_only"}:
        status = "completed"
    return {"batch_id": batch_id, "batch_launch_id": batch_launch_id, "status": status,
            "selected_count": selected_count, "items": items}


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

        runtime_owner.attach_batch(scheduler, site.active)

        def batch_scope(request, response, site_id, launch):
            response.headers.update(_NO_STORE)
            if getattr(request.state, "desktop_session_authenticated", False) is not True:
                raise HTTPException(401, "desktop session required", headers=_NO_STORE)
            if (site_id, launch) != (str(site.site_id), launch_id) or not site.active():
                raise HTTPException(409, "AC resource batch scope changed", headers=_NO_STORE)

        @app.get("/api/v2/integer/catalog/ac-fit-ap-resources/batch/status")
        def ac_resource_batch_status(request: Request, response: Response, site_id: str,
                                     requested_launch_id: str, summary: str | None = None,
                                     batch_launch_id: str | None = None, batch_id: str | None = None):
            batch_scope(request, response, site_id, requested_launch_id)
            query = sorted(key for key, _ in request.query_params.multi_items())
            if batch_launch_id is not None or batch_id is not None:
                if (query != ["batch_id", "batch_launch_id", "requested_launch_id", "site_id"]
                        or re.fullmatch(r"[0-9a-f]{32}", batch_id or "") is None
                        or re.fullmatch(r"[0-9a-f]{32}", batch_launch_id or "") is None
                        or batch_launch_id == requested_launch_id):
                    raise HTTPException(400, "invalid prior AC resource batch scope", headers=_NO_STORE)
                try:
                    snapshot = _read_prior_batch(runtime_owner._admission, batch_launch_id, batch_id)
                except LookupError:
                    raise HTTPException(404, "prior AC resource batch not found", headers=_NO_STORE) from None
                except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
                    raise HTTPException(503, "prior AC resource batch evidence unavailable", headers=_NO_STORE) from None
                batch_scope(request, response, site_id, requested_launch_id)
                return {"site_id": site_id, "launch_id": launch_id, **snapshot}
            expected = ["requested_launch_id", "site_id"] if summary is None else ["requested_launch_id", "site_id", "summary"]
            if query != expected or summary not in (None, "1"):
                raise HTTPException(400, "invalid AC resource batch status scope", headers=_NO_STORE)
            return {"site_id": site_id, "launch_id": launch_id, **runtime_owner.batch.snapshot(summary=summary == "1")}

        @app.post("/api/v2/integer/catalog/ac-fit-ap-resources/batch/stop")
        def ac_resource_batch_stop(request: Request, response: Response, site_id: str,
                                   requested_launch_id: str, batch_id: str):
            batch_scope(request, response, site_id, requested_launch_id)
            if sorted(key for key, _ in request.query_params.multi_items()) != ["batch_id", "requested_launch_id", "site_id"] or (
                request.headers.get("content-length") not in (None, "0") or "transfer-encoding" in request.headers):
                raise HTTPException(400, "invalid AC resource batch stop scope", headers=_NO_STORE)
            try:
                runtime_owner.batch.stop(batch_id)
                runtime_owner.batch.recover(batch_id)
                snapshot = runtime_owner.batch.snapshot(group=batch_id)
            except PermissionError:
                raise HTTPException(409, "AC resource batch identity changed", headers=_NO_STORE) from None
            return {"site_id": site_id, "launch_id": launch_id, **snapshot}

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
                **run_native_finite_ssh_collection(scheduler,site=site,operation="AC_FIT_AP_RESOURCES",
                    device_id=ac,address_id=address,dispatch_id=dispatch_id,
                    runtime_owner=runtime_owner if use_runtime else None,fixed_owner=None if use_runtime else owner),
            }
        except PermissionError:
            raise HTTPException(403, "operator AC resource approval unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, TypeError, ValueError, RuntimeError):
            raise HTTPException(503, "AC resource collection did not publish Current", headers=_NO_STORE) from None

    @app.post("/api/v2/integer/catalog/ac-fit-ap-resources/collect/recover")
    def recover_ac_resources(request: Request, response: Response, site_id: str, requested_launch_id: str,
                             ac_id: str,address_id: str) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(site.site_id),launch_id):
            raise HTTPException(409,"persistent V2 AC resource scope changed",headers=_NO_STORE)
        if (sorted(k for k,_ in request.query_params.multi_items())!=["ac_id","address_id","requested_launch_id","site_id"]
                or request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
            raise HTTPException(400,"exact AC resource recovery scope required",headers=_NO_STORE)
        ac,address=_id(ac_id),_id(address_id)
        ticket=request.headers.get("x-netconsole-ac-resource-request")
        if runtime_owner is None or not runtime_owner.has_request(ticket):
            raise HTTPException(403,"exact AC resource recovery unavailable",headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        try:
            confirmed=runtime_owner.recover_exact(ac,address,ticket)
        except PermissionError:
            raise HTTPException(403,"original AC resource recovery scope differs",headers=_NO_STORE) from None
        except (OSError,sqlite3.DatabaseError,TypeError,ValueError,RuntimeError):
            confirmed=False
        return {"site_id": site_id, "launch_id": launch_id, "ac_id": ac_id,
                "address_id": address_id, "status": "drained" if confirmed else "unconfirmed"}
