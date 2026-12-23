"""Actual authenticated selected-device configuration collection and history."""
from dataclasses import asdict
import re
import sqlite3

from fastapi import HTTPException,Request,Response

from netconsole.backend.v2_persistent_collection_admission import run_catalog_collection
from netconsole.backend.v2_product_runtime_config_snapshot import ProductRuntimeConfigSnapshotCoordinator
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_integer_identity import require_id

_NO_STORE={"Cache-Control":"no-store"}
_BASE="/api/v2/integer/catalog/config-snapshot"


def _integer(value):
    if re.fullmatch(r"[1-9][0-9]{0,18}",value) is None:
        raise ValueError("noncanonical configuration identity")
    return require_id(int(value))


def _bounded_diff(original,modified):
    # Same mature comparison semantics, bounded worst-case work. Larger
    # snapshots remain independently viewable without claiming a partial diff.
    from netconsole.services.config_text import build_side_by_side_rows
    left,right=original.splitlines(),modified.splitlines()
    if len(left)+len(right)>6_000 or len(left)*len(right)>4_000_000:
        return None
    rows,added,removed,modified_count=build_side_by_side_rows(left,right)
    return {"rows":[asdict(row) for row in rows],"summary":{
        "added":added,"removed":removed,"modified":modified_count}}


def install_persistent_config_snapshot_routes(app,site,launch_id,*,owner,scheduler):
    if owner is not None and (type(owner) is not ProductRuntimeConfigSnapshotCoordinator
            or type(scheduler) is not CollectionScheduler
            or not owner.matches(owner.live_static_enrollment.catalog,launch_id)
            or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory):
        raise PermissionError("configuration collection owner differs from selected native Catalog")

    def scope(request,response,site_id,requested_launch_id,device_id,address_id,extra=()):
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (sorted(key for key,_ in request.query_params.multi_items()) != sorted(("site_id","requested_launch_id","device_id","address_id",*extra))
                or request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
            raise HTTPException(400,"configuration collection requires exact selection",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(site.site_id),launch_id):
            raise HTTPException(409,"configuration site scope changed",headers=_NO_STORE)
        try:
            target=(_integer(device_id),_integer(address_id))
        except ValueError:
            raise HTTPException(400,"invalid configuration target",headers=_NO_STORE) from None
        if not site.active() or owner is None:
            raise HTTPException(503,"configuration native capability unavailable",headers=_NO_STORE)
        return target

    @app.post(_BASE+"/collect")
    def collect(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,address_id:str):
        device,address=scope(request,response,site_id,requested_launch_id,device_id,address_id)
        dispatch=request.headers.get("x-netconsole-config-snapshot-request")
        if not owner.has_request(dispatch):
            raise HTTPException(403,"configuration private dispatch required",headers=_NO_STORE)
        try:
            result=run_catalog_collection(scheduler,operation="CONFIG_SNAPSHOT",site_id=site.site_id,device_id=device,
                lease_active=site.active,run=lambda:owner.run(device,address,dispatch_id=dispatch))
        except PermissionError:
            raise HTTPException(403,"configuration prepared target or credential differs",headers=_NO_STORE) from None
        except (OSError,sqlite3.DatabaseError,ValueError,RuntimeError):
            raise HTTPException(503,"configuration collection finalization unavailable",headers=_NO_STORE) from None
        return {"site_id":site_id,"launch_id":launch_id,"device_id":device_id,"address_id":address_id,
                "task_id":result["task_id"],"session_id":result["session_id"],"status":result["outcome"].lower(),
                "count":result["fact_count"],"raw_receipt_sha256":result["raw_receipt_sha256"]}

    @app.get(_BASE)
    def history(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,address_id:str):
        device,address=scope(request,response,site_id,requested_launch_id,device_id,address_id)
        try:
            items=owner.snapshot_history(device,address)
        except (PermissionError,ValueError,RuntimeError,OSError,sqlite3.DatabaseError):
            raise HTTPException(503,"configuration history unavailable",headers=_NO_STORE) from None
        return {"site_id":site_id,"launch_id":launch_id,"device_id":device_id,"address_id":address_id,"items":items}

    @app.get(_BASE+"/compare")
    def compare(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,address_id:str,
                task_id:str,config_type:str,right_device_id:str,right_address_id:str,right_task_id:str,right_config_type:str):
        left_device,left_address=scope(request,response,site_id,requested_launch_id,device_id,address_id,
            ("task_id","config_type","right_device_id","right_address_id","right_task_id","right_config_type"))
        try:
            left_id,right_device,right_address,right_id=(_integer(task_id),_integer(right_device_id),
                _integer(right_address_id),_integer(right_task_id))
            if (config_type not in {"running","saved"} or right_config_type not in {"running","saved"}
                    or (left_device,left_address,left_id,config_type)==(right_device,right_address,right_id,right_config_type)):
                raise ValueError("two different configuration snapshots required")
        except ValueError:
            raise HTTPException(400,"invalid configuration comparison selection",headers=_NO_STORE) from None
        try:
            left=owner.snapshot_content(left_device,left_address,left_id)
            right=owner.snapshot_content(right_device,right_address,right_id)
            original,modified=left[config_type],right[right_config_type]
            if not site.active():
                raise PermissionError("configuration read lease ended")
            difference=_bounded_diff(original,modified)
        except (PermissionError,ValueError,RuntimeError,OSError,sqlite3.DatabaseError):
            raise HTTPException(503,"configuration comparison snapshots not verified",headers=_NO_STORE) from None
        return {"site_id":site_id,"launch_id":launch_id,
                "left":{"device_id":device_id,"address_id":address_id,"task_id":task_id,
                        "config_type":config_type,"observed_at_ns":left["observed_at_ns"],"content":original},
                "right":{"device_id":right_device_id,"address_id":right_address_id,"task_id":right_task_id,
                         "config_type":right_config_type,"observed_at_ns":right["observed_at_ns"],"content":modified},
                "comparison":difference}

    @app.get(_BASE+"/{task_id}")
    def content(task_id:str,request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,address_id:str):
        device,address=scope(request,response,site_id,requested_launch_id,device_id,address_id)
        try:
            if re.fullmatch(r"[1-9][0-9]{0,18}",task_id) is None:raise ValueError
            result=owner.snapshot_content(device,address,require_id(int(task_id)))
        except (PermissionError,ValueError,RuntimeError,OSError,sqlite3.DatabaseError):
            raise HTTPException(503,"configuration content not verified",headers=_NO_STORE) from None
        diff=_bounded_diff(result["saved"],result["running"])
        return {"site_id":site_id,"launch_id":launch_id,"device_id":device_id,"address_id":address_id,
                "task_id":task_id,"comparison":diff,**result}
