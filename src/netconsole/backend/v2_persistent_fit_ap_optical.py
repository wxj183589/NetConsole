"""Read-only optical route installed only inside the authenticated integer Catalog."""

from hashlib import sha256
import re
import sqlite3

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import NativeFitApOpticalDeferred
from netconsole.backend.v2_product_fit_ap_optical_approval import ProductFitApOpticalOwner
from netconsole.backend.v2_persistent_collection_admission import run_catalog_collection
from netconsole.backend.v2_persistent_finite_batch_readback import prior_batch_member, prior_batch_status
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_fit_ap_optical_batch_origins import read_optical_batch_key, read_optical_batch_targets
from netconsole.repositories.v2_persistent_fit_ap_optical import read_fit_ap_optical_current

_NO_STORE = {"Cache-Control": "no-store"}


def _id(value: str) -> int:
    try:
        if re.fullmatch("[1-9][0-9]{0,18}", value) is None:
            raise ValueError
        return require_id(int(value))
    except ValueError:
        raise HTTPException(400, "invalid integer FIT-AP optical identity", headers=_NO_STORE) from None


def _read_prior_batch(
    runtime, batch_launch_id: str | None = None, batch_id: str | None = None, *,
    task_identity: tuple[int, int] | None = None,
) -> dict:
    with runtime.hold_site() as (site, _, __), site.transaction_guard():
        if task_identity is not None:
            batch_launch_id, batch_id = read_optical_batch_key(site, *task_identity)
            if batch_launch_id == runtime.launch_id:
                raise LookupError("ordinary optical batch belongs to the current launch")
        origins = read_optical_batch_targets(site, launch_id=batch_launch_id, batch_id=batch_id)
        if not origins:
            raise LookupError("ordinary optical batch not found")
        if task_identity is not None and not any(
            (admission.task_id, admission.session_id) == task_identity for _, admission, _, _ in origins
        ):
            raise ValueError("ordinary optical batch does not contain its selected task")
        selected_count = origins[0][0].selected_count
        items = [
            {"device_id": str(admission.device_id), "ac_id": str(ac_id), **prior_batch_member(site, admission, address)}
            for _, admission, ac_id, address in origins
        ]
    status = prior_batch_status(items, selected_count, complete_states={"observed"})
    return {"batch_id": batch_id, "batch_launch_id": batch_launch_id, "status": status,
            "selected_count": selected_count, "items": items}


def install_persistent_fit_ap_optical_route(
    app: FastAPI, site, launch_id: str, *, owner: ProductFitApOpticalOwner | None = None,
    scheduler: CollectionScheduler | None = None, runtime_owner=None, ground_reserved=None,
) -> None:
    """Attach to the existing Desktop-session middleware and parent-owned lease."""
    if (owner is not None or runtime_owner is not None) and type(scheduler) is not CollectionScheduler:
        raise ValueError("Host collection owner requires the shared Catalog scheduler")
    if owner is not None and (
        type(owner) is not ProductFitApOpticalOwner or owner.request.site_id != site.site_id
        or not owner.matches(owner.live_static_enrollment.catalog, launch_id)
        or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory
    ):
        raise ValueError("FIT-AP optical owner differs from authenticated Catalog scope")
    if runtime_owner is not None:
        from netconsole.backend.v2_product_runtime_optical import ProductRuntimeOpticalCoordinator
        if type(runtime_owner) is not ProductRuntimeOpticalCoordinator or not runtime_owner.matches(
            runtime_owner.live_static_enrollment.catalog, launch_id,
        ) or runtime_owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory:
            raise ValueError("runtime FIT-AP optical owner differs from authenticated Catalog scope")

    if runtime_owner is not None:
        runtime_owner.attach_batch(scheduler, site.active, ground_reserved=ground_reserved)

        def batch_scope(request, response, site_id, launch):
            response.headers.update(_NO_STORE)
            if getattr(request.state, "desktop_session_authenticated", False) is not True:
                raise HTTPException(401, "desktop session required", headers=_NO_STORE)
            if (site_id,launch) != (str(site.site_id),launch_id) or not site.active():
                raise HTTPException(409, "optical batch scope changed", headers=_NO_STORE)

        @app.get("/api/v2/integer/catalog/fit-ap-optical/batch/status")
        def optical_batch_status(request: Request, response: Response, site_id: str, requested_launch_id: str,
                                 summary: str | None = None, batch_launch_id: str | None = None,
                                 batch_id: str | None = None, task_id: str | None = None,
                                 session_id: str | None = None):
            batch_scope(request, response, site_id, requested_launch_id)
            query = sorted(key for key, _ in request.query_params.multi_items())
            task_identity = None
            if task_id is not None or session_id is not None:
                if query != ["requested_launch_id", "session_id", "site_id", "task_id"]:
                    raise HTTPException(400, "invalid prior optical task scope", headers=_NO_STORE)
                task_identity = (_id(task_id or ""), _id(session_id or ""))
            elif batch_launch_id is not None or batch_id is not None:
                if (query != ["batch_id", "batch_launch_id", "requested_launch_id", "site_id"]
                        or re.fullmatch(r"[0-9a-f]{32}", batch_id or "") is None
                        or re.fullmatch(r"[0-9a-f]{32}", batch_launch_id or "") is None
                        or batch_launch_id == requested_launch_id):
                    raise HTTPException(400, "invalid prior optical batch scope", headers=_NO_STORE)
            if task_identity is not None or batch_id is not None:
                try:
                    snapshot = _read_prior_batch(
                        runtime_owner._admission, batch_launch_id, batch_id, task_identity=task_identity,
                    )
                except LookupError:
                    raise HTTPException(404, "prior optical batch not found", headers=_NO_STORE) from None
                except (OSError, ValueError, RuntimeError, sqlite3.DatabaseError):
                    raise HTTPException(503, "prior optical batch evidence unavailable", headers=_NO_STORE) from None
                batch_scope(request, response, site_id, requested_launch_id)
                return {"site_id": site_id, "launch_id": launch_id, **snapshot}
            expected = ["requested_launch_id","site_id"] if summary is None else ["requested_launch_id","site_id","summary"]
            if query != expected or summary not in (None, "1"):
                raise HTTPException(400,"invalid optical batch status scope",headers=_NO_STORE)
            return {"site_id":site_id,"launch_id":launch_id,**runtime_owner.batch.snapshot(summary=summary=="1")}

        @app.post("/api/v2/integer/catalog/fit-ap-optical/batch/stop")
        def optical_batch_stop(request: Request,response: Response,site_id: str,requested_launch_id: str,batch_id: str):
            batch_scope(request,response,site_id,requested_launch_id)
            if sorted(key for key,_ in request.query_params.multi_items()) != ["batch_id","requested_launch_id","site_id"] or (
                request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
                raise HTTPException(400,"invalid optical batch stop scope",headers=_NO_STORE)
            try:
                runtime_owner.batch.stop(batch_id)
                runtime_owner.batch.recover(batch_id)
                snapshot = runtime_owner.batch.snapshot(group=batch_id)
            except PermissionError:
                raise HTTPException(409,"optical batch identity changed",headers=_NO_STORE) from None
            return {"site_id":site_id,"launch_id":launch_id,**snapshot}

    if runtime_owner is not None:
        @app.get("/api/v2/integer/catalog/fit-ap-optical/local-history")
        def local_optical_history(request:Request,response:Response,site_id:str,requested_launch_id:str,
            fit_ap_id:str,address_id:str,from_ns:str,before_ns:str,cursor_ns:str|None=None,cursor_task:str|None=None,
            limit:int=Query(8,ge=1,le=8)):
            batch_scope(request,response,site_id,requested_launch_id)
            required={"site_id","requested_launch_id","fit_ap_id","address_id","from_ns","before_ns"}
            keys=[key for key,_ in request.query_params.multi_items()]
            if not required<=set(keys) or len(keys)!=len(set(keys)) or set(keys)-required-{"cursor_ns","cursor_task","limit"}:
                raise HTTPException(400,"invalid local optical History scope",headers=_NO_STORE)
            ap,address,start,end=map(_id,(fit_ap_id,address_id,from_ns,before_ns))
            cursor=None if cursor_ns is None else _id(cursor_ns)
            task=None if cursor_task is None else _id(cursor_task)
            if start>=end or end-start>31*86400*10**9 or (cursor is None)!=(task is None) or cursor is not None and not start<=cursor<end:
                raise HTTPException(400,"invalid local optical History time scope",headers=_NO_STORE)
            try:
                page=runtime_owner.read_local_optical_history(fit_ap_id=ap,address_id=address,from_ns=start,before_ns=end,
                    cursor_ns=cursor,cursor_task=task,limit=limit)
            except (PermissionError,LookupError,ValueError,OSError,RuntimeError,sqlite3.DatabaseError):
                raise HTTPException(503,"native optical History evidence unavailable",headers=_NO_STORE) from None
            return {"site_id":encode_id(site.site_id),"launch_id":launch_id,"fit_ap_id":encode_id(ap),"address_id":encode_id(address),
                "from_ns":str(start),"before_ns":str(end),"evidence":"LOCAL_RAW_RECEIPT_REPARSED_AND_TASK_INDEX",**page}

        @app.get("/api/v2/integer/catalog/fit-ap-optical/local-history/{task_id}/raw")
        def local_optical_history_raw(
            request: Request, response: Response, site_id: str, requested_launch_id: str,
            fit_ap_id: str, address_id: str, task_id: str, session_id: str, ac_id: str, receipt_sha256: str,
        ):
            batch_scope(request, response, site_id, requested_launch_id)
            keys = sorted(key for key, _ in request.query_params.multi_items())
            if keys != ["ac_id", "address_id", "fit_ap_id", "receipt_sha256", "requested_launch_id", "session_id", "site_id"] or (
                re.fullmatch(r"[a-f0-9]{64}", receipt_sha256) is None
            ):
                raise HTTPException(400, "invalid local optical Raw scope", headers=_NO_STORE)
            ap, address, task, session, ac = map(_id, (fit_ap_id, address_id, task_id, session_id, ac_id))
            try:
                payload = runtime_owner.read_local_optical_history_raw(
                    fit_ap_id=ap, address_id=address, task_id=task, session_id=session, ac_id=ac,
                    receipt_sha256=receipt_sha256,
                )
            except LookupError:
                raise HTTPException(404, "native optical Raw evidence not found", headers=_NO_STORE) from None
            except (PermissionError, ValueError, OSError, RuntimeError, sqlite3.DatabaseError):
                raise HTTPException(503, "native optical Raw evidence unavailable", headers=_NO_STORE) from None
            batch_scope(request, response, site_id, requested_launch_id)
            return Response(payload, media_type="application/octet-stream", headers={
                **_NO_STORE,
                "X-NetConsole-Raw-Receipt-SHA256": receipt_sha256,
                "X-NetConsole-Raw-Payload-SHA256": sha256(payload).hexdigest(),
            })

    if runtime_owner is not None:
        @app.post("/api/v2/integer/catalog/fit-ap-optical/recover")
        def recover_optical(request: Request,response: Response,site_id: str,requested_launch_id: str,
                            fit_ap_id: str,address_id: str):
            batch_scope(request,response,site_id,requested_launch_id)
            if sorted(key for key,_ in request.query_params.multi_items()) != ["address_id","fit_ap_id","requested_launch_id","site_id"] or (
                request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
                raise HTTPException(400,"invalid optical recovery scope",headers=_NO_STORE)
            ap,address=_id(fit_ap_id),_id(address_id)
            dispatch=request.headers.get("x-netconsole-optical-request")
            try:
                confirmed=runtime_owner.recover_target(dispatch,ap,address,scheduler)
            except PermissionError:
                raise HTTPException(403,"exact native optical recovery owner required",headers=_NO_STORE) from None
            return {"site_id":site_id,"launch_id":launch_id,"fit_ap_id":fit_ap_id,"address_id":address_id,
                    "status":"drained" if confirmed else "unconfirmed"}

    @app.get("/api/v2/integer/catalog/fit-ap-optical")
    def fit_ap_optical(
        request: Request, response: Response, site_id: str, requested_launch_id: str, fit_ap_id: str, address_id: str,
        after: str = Query("", max_length=80), limit: int = Query(40, ge=1, le=100),
    ) -> dict:
        query_keys = [key for key, _ in request.query_params.multi_items()]
        if (
            len(query_keys) != len(set(query_keys))
            or not {"site_id", "requested_launch_id", "fit_ap_id", "address_id"} <= set(query_keys)
            or set(query_keys) - {"site_id", "requested_launch_id", "fit_ap_id", "address_id", "after", "limit"}
        ):
            raise HTTPException(400, "invalid FIT-AP optical current scope", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 optical scope changed", headers=_NO_STORE)
        ap, address = _id(fit_ap_id), _id(address_id)
        if any(ord(c) < 32 for c in after):
            raise HTTPException(400, "invalid optical cursor", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            if runtime_owner is not None and "dynamic" not in site.domains:
                rows, cursor = runtime_owner.read_current(fit_ap_id=ap, address_id=address, after=after, limit=limit)
            elif owner is not None and "dynamic" not in site.domains:
                rows, cursor = owner.read_current(fit_ap_id=ap, address_id=address, after=after, limit=limit)
            else:
                rows, cursor = read_fit_ap_optical_current(
                    site, fit_ap_id=ap, address_id=address, after=after, limit=limit,
                )
        except PermissionError:
            raise HTTPException(403, "operator optical read scope required", headers=_NO_STORE) from None
        except LookupError:
            raise HTTPException(404, "FIT-AP optical target is not enrolled", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError, RuntimeError):
            raise HTTPException(503, "FIT-AP optical data is unavailable", headers=_NO_STORE) from None
        response.headers.update(_NO_STORE)
        return {
            "site_id": encode_id(site.site_id), "launch_id": launch_id, "fit_ap_id": encode_id(ap),
            "address_id": encode_id(address), "next_cursor": cursor, "items": [{
                "interface": interface, "ac_id": encode_id(ac), "source_id": encode_id(source),
                "generation_id": encode_id(generation), "observed_at_ns": str(stamp), "rx_dbm": rx, "tx_dbm": tx,
                "module_status": module_status, "optical_status": optical_status,
            } for interface, ac, source, generation, stamp, rx, tx, module_status, optical_status in rows],
        }


    @app.post("/api/v2/integer/catalog/fit-ap-optical/collect")
    def collect_optical(
        request: Request, response: Response, site_id: str, requested_launch_id: str,
        fit_ap_id: str, address_id: str,
    ) -> dict:
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if site_id != str(site.site_id) or requested_launch_id != launch_id:
            raise HTTPException(409, "persistent V2 optical scope changed", headers=_NO_STORE)
        if (
            sorted(key for key, _value in request.query_params.multi_items())
            != ["address_id", "fit_ap_id", "requested_launch_id", "site_id"]
            or request.headers.get("content-length") not in (None, "0")
            or "transfer-encoding" in request.headers
        ):
            raise HTTPException(400, "FIT-AP optical accepts only exact scope, no payload", headers=_NO_STORE)
        ap, address = _id(fit_ap_id), _id(address_id)
        dispatch_id = request.headers.get("x-netconsole-optical-request")
        use_runtime = runtime_owner is not None and runtime_owner.has_request(dispatch_id)
        if not use_runtime and (owner is None or (ap, address) != (owner.request.fit_ap_id, owner.request.address_id)):
            raise HTTPException(403, "operator optical collection approval required", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            exact_owner = runtime_owner.batch_owner_token(dispatch_id,ap,address) if use_runtime else owner
            ac_id = (exact_owner._runtime_binding.slot.capture.target.ac_id if use_runtime else exact_owner.request.ac_id)
            def run_and_fence():
                try:
                    return runtime_owner.run(ap,address,dispatch_id=dispatch_id) if use_runtime else exact_owner.run(dispatch_id=dispatch_id)
                finally:
                    if exact_owner.unattended_state == "DRAIN_UNCONFIRMED":
                        scheduler.park_device(f"{site.site_id}:{ap}",exact_owner)
            return {"site_id": encode_id(site.site_id), "launch_id": launch_id, **run_catalog_collection(
                    scheduler, operation="FIT_AP_OPTICAL", site_id=site.site_id,
                    device_id=ap, lease_active=site.active,run=run_and_fence,
                    dependency_keys=(f"{site.site_id}:{ac_id}",),owner_token=exact_owner if use_runtime else None,
                    native_ssh=exact_owner._collector is None,
                )}
        except NativeFitApOpticalDeferred as deferred:
            capture = deferred.projection.capture
            return {
                "site_id": encode_id(site.site_id), "launch_id": launch_id, "status": "raw_only",
                "task_id": (encode_id(runtime_owner.latest_task_id(ap, address)) if use_runtime else
                            None if owner.last_task_id is None else encode_id(owner.last_task_id)),
                "session_id": encode_id(capture.session_id), "sequence": encode_id(capture.sequence), "count": None,
            }
        except PermissionError:
            raise HTTPException(403, "operator optical collection approval unavailable", headers=_NO_STORE) from None
        except (OSError, sqlite3.DatabaseError, ValueError, RuntimeError):
            raise HTTPException(503, "FIT-AP optical collection did not publish current", headers=_NO_STORE) from None
