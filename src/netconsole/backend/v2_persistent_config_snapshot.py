"""Actual authenticated selected-device configuration collection and history."""
from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
import json
import re
import sqlite3
from zipfile import ZIP_DEFLATED,ZipFile

from fastapi import HTTPException,Request,Response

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


_MAX_CONFIG_EXPORT=16*1024*1024
_MAX_CONFIG_EXPORT_SELECTIONS=64


def _export_key(scope:dict):
    return sha256(json.dumps(scope,sort_keys=True,separators=(",",":")).encode("ascii")).hexdigest()


def _download(payload:bytes, media_type:str, scope:dict):
    if len(payload)>_MAX_CONFIG_EXPORT:
        raise HTTPException(413,"configuration export exceeds size budget",headers=_NO_STORE)
    return Response(content=payload,media_type=media_type,headers={
        **_NO_STORE,"X-NetConsole-Content-Sha256":sha256(payload).hexdigest(),
        "X-NetConsole-Config-Export-Key":_export_key(scope),
    })


def _comparison_document(left,right,comparison,format,scope):
    """Exactly the shown diff, never a reinterpreted or truncated comparison."""
    if comparison is None:
        raise HTTPException(413,"configuration comparison exceeds size budget",headers=_NO_STORE)
    if format=="json":
        document={"format":"netconsole-v2-config-comparison","schema":1,"left":left,"right":right,"comparison":comparison}
        return _download(json.dumps(document,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8"),
                         "application/json",scope)
    if format!="txt":
        raise HTTPException(400,"unsupported configuration export format",headers=_NO_STORE)
    # Preserve the established row/status semantics and both line numbers.
    labels=lambda side:f'{side["address"]} ({side["role"]}) · {side["config_type"]} · {side["observed_at_ns"]} · device {side["device_id"]}'
    lines=["NetConsole V2 配置差异",f'左侧 {labels(left)}',f'右侧 {labels(right)}',
           f'新增 {comparison["summary"]["added"]} · 删除 {comparison["summary"]["removed"]} · 修改 {comparison["summary"]["modified"]}']
    for row in comparison["rows"]:
        lines.append(f'{row["status"]} {row["left_line"] or ""}\t{row["left_text"]}\t|\t{row["right_line"] or ""}\t{row["right_text"]}')
    return _download(("\n".join(lines)+"\n").encode("utf-8"),"text/plain",scope)


def install_persistent_config_snapshot_routes(app,site,launch_id,*,owner,scheduler):
    if owner is not None and (type(owner) is not ProductRuntimeConfigSnapshotCoordinator
            or type(scheduler) is not CollectionScheduler
            or not owner.matches(owner.live_static_enrollment.catalog,launch_id)
            or owner.live_static_enrollment.catalog.root / str(site.site_id) != site.directory):
        raise PermissionError("configuration collection owner differs from selected native Catalog")

    if owner is not None:owner.attach_batch(scheduler,site.active)

    def batch_scope(request,response,site_id,requested_launch_id,extra=(),body=False):
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if sorted(key for key,_ in request.query_params.multi_items())!=sorted(("site_id","requested_launch_id",*extra)):
            raise HTTPException(400,"exact configuration group scope required",headers=_NO_STORE)
        if not body and (request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers):
            raise HTTPException(400,"unexpected configuration group body",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(site.site_id),launch_id):
            raise HTTPException(409,"configuration site scope changed",headers=_NO_STORE)
        if owner is None or not site.active():
            raise HTTPException(503,"configuration native capability unavailable",headers=_NO_STORE)

    @app.get(_BASE+"/batch-targets")
    def batch_targets(request:Request,response:Response,site_id:str,requested_launch_id:str,role:str):
        values=request.query_params.getlist("device_id")
        batch_scope(request,response,site_id,requested_launch_id,("role",*("device_id" for _ in values)))
        try:
            selected=tuple(_integer(value) for value in values)
            from netconsole.repositories.v2_persistent_config_snapshots import preview_config_batch_targets
            with owner._admission.hold_site() as (native,_,__):
                items=preview_config_batch_targets(native,selected,role)
        except (OSError,ValueError,RuntimeError,sqlite3.DatabaseError):
            raise HTTPException(503,"configuration group targets unavailable",headers=_NO_STORE) from None
        return {"site_id":site_id,"launch_id":launch_id,"items":items}

    @app.get(_BASE+"/batch")
    def batch_status(request:Request,response:Response,site_id:str,requested_launch_id:str):
        batch_scope(request,response,site_id,requested_launch_id)
        owner.batch.observe_recovery()
        return {"site_id":site_id,"launch_id":launch_id,**owner.batch.snapshot()}

    @app.post(_BASE+"/batch/stop")
    def batch_stop(request:Request,response:Response,site_id:str,requested_launch_id:str,batch_id:str):
        batch_scope(request,response,site_id,requested_launch_id,("batch_id",))
        if re.fullmatch("[a-f0-9]{32}",batch_id) is None:
            raise HTTPException(400,"invalid configuration group",headers=_NO_STORE)
        try:owner.batch.stop(batch_id)
        except PermissionError:
            raise HTTPException(409,"configuration group changed",headers=_NO_STORE) from None
        return {"site_id":site_id,"launch_id":launch_id,**owner.batch.snapshot(batch_id)}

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
            result=owner.run_scheduled(scheduler,device,address,dispatch,site.active)
        except PermissionError:
            raise HTTPException(403,"configuration prepared target or credential differs",headers=_NO_STORE) from None
        except (OSError,sqlite3.DatabaseError,ValueError,RuntimeError):
            raise HTTPException(503,"configuration collection finalization unavailable",headers=_NO_STORE) from None
        return {"site_id":site_id,"launch_id":launch_id,"device_id":device_id,"address_id":address_id,
                "task_id":result["task_id"],"session_id":result["session_id"],"status":result["outcome"].lower(),
                "count":result["fact_count"],"raw_receipt_sha256":result["raw_receipt_sha256"]}

    @app.get(_BASE)
    def history(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,address_id:str,
                before_observed_at_ns:str|None=None,before_task_id:str|None=None):
        extra=() if before_observed_at_ns is None and before_task_id is None else ("before_observed_at_ns","before_task_id")
        device,address=scope(request,response,site_id,requested_launch_id,device_id,address_id,extra)
        try:
            before=None if not extra else (_integer(before_observed_at_ns),_integer(before_task_id))
        except (ValueError,TypeError):
            raise HTTPException(400,"invalid configuration history cursor",headers=_NO_STORE) from None
        try:
            page_reader=getattr(owner,"snapshot_history_page",None)
            if page_reader is None:
                items=owner.snapshot_history(device,address,before=before)
                has_more=len(items)==100
            else:
                page=page_reader(device,address,before=before)
                items=page["items"]
                has_more=page["has_more"]
        except (PermissionError,ValueError,RuntimeError,OSError,sqlite3.DatabaseError):
            raise HTTPException(503,"configuration history unavailable",headers=_NO_STORE) from None
        return {"site_id":site_id,"launch_id":launch_id,"device_id":device_id,"address_id":address_id,"items":items,"has_more":has_more}

    def compare_verified(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,address_id:str,
                task_id:str,config_type:str,right_device_id:str,right_address_id:str,right_task_id:str,right_config_type:str,extra=()):
        left_device,left_address=scope(request,response,site_id,requested_launch_id,device_id,address_id,
            ("task_id","config_type","right_device_id","right_address_id","right_task_id","right_config_type",*extra))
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
                        "config_type":config_type,"observed_at_ns":left["observed_at_ns"],"content":original,"role":left["role"],"address":left["address"],"body_sha256":sha256(original.encode("utf-8")).hexdigest()},
                "right":{"device_id":right_device_id,"address_id":right_address_id,"task_id":right_task_id,
                         "config_type":right_config_type,"observed_at_ns":right["observed_at_ns"],"content":modified,"role":right["role"],"address":right["address"],"body_sha256":sha256(modified.encode("utf-8")).hexdigest()},
                "comparison":difference}

    @app.get(_BASE+"/compare")
    def compare(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,address_id:str,
                task_id:str,config_type:str,right_device_id:str,right_address_id:str,right_task_id:str,right_config_type:str):
        return compare_verified(request,response,site_id,requested_launch_id,device_id,address_id,
            task_id,config_type,right_device_id,right_address_id,right_task_id,right_config_type)

    @app.get(_BASE+"/compare/export")
    def export_comparison(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,address_id:str,
                task_id:str,config_type:str,right_device_id:str,right_address_id:str,right_task_id:str,right_config_type:str,format:str):
        if format not in {"txt","json"}:
            raise HTTPException(400,"unsupported configuration export format",headers=_NO_STORE)
        verified=compare_verified(request,response,site_id,requested_launch_id,device_id,address_id,
            task_id,config_type,right_device_id,right_address_id,right_task_id,right_config_type,extra=("format",))
        left=verified["left"]|{"site_id":site_id}
        right=verified["right"]|{"site_id":site_id}
        export_scope={"kind":"comparison","site_id":site_id,"launch_id":launch_id,"device_id":device_id,"address_id":address_id,
            "task_id":task_id,"config_type":config_type,"right_device_id":right_device_id,"right_address_id":right_address_id,
            "right_task_id":right_task_id,"right_config_type":right_config_type,"format":format}
        return _comparison_document(left,right,verified["comparison"],format,export_scope)

    @app.post(_BASE+"/batch/export")
    async def export_snapshot_batch(request:Request,response:Response,site_id:str,requested_launch_id:str,format:str):
        batch_scope(request,response,site_id,requested_launch_id,("format",),body=True)
        if format!="zip":
            raise HTTPException(400,"unsupported configuration batch export format",headers=_NO_STORE)
        try:
            if int(request.headers.get("content-length","0"))>16_384:
                raise ValueError("configuration batch selection too large")
            document=await request.json()
            if (not isinstance(document,dict) or set(document)!={"selections"}
                    or not isinstance(document["selections"],list)
                    or not 2<=len(document["selections"])<=_MAX_CONFIG_EXPORT_SELECTIONS):
                raise ValueError("invalid configuration batch selection")
            selections=[]
            for item in document["selections"]:
                if (not isinstance(item,dict) or set(item)!={"device_id","address_id","task_id","config_type"}
                        or item["config_type"] not in {"running","saved"}):
                    raise ValueError("invalid configuration batch item")
                selections.append((_integer(item["device_id"]),_integer(item["address_id"]),
                                   _integer(item["task_id"]),item["config_type"]))
            if (len(set(selections))!=len(selections)
                    or any((row[0],row[1])!=(selections[0][0],selections[0][1]) for row in selections)):
                raise ValueError("configuration batch scope differs")
        except (ValueError,TypeError,KeyError,json.JSONDecodeError):
            raise HTTPException(400,"invalid configuration batch selection",headers=_NO_STORE) from None

        entries=[]
        total_bytes=0
        try:
            for index,(device,address,task,config_type) in enumerate(selections,1):
                result=owner.snapshot_content(device,address,task)
                content=result[config_type]
                encoded=content.encode("utf-8")
                total_bytes+=len(encoded)
                if len(encoded)>1_048_576 or total_bytes>_MAX_CONFIG_EXPORT:
                    raise HTTPException(413,"configuration batch export exceeds size budget",headers=_NO_STORE)
                entries.append({"name":f"{index:02d}-{config_type}.txt","device_id":str(device),
                    "address_id":str(address),"task_id":str(task),"config_type":config_type,
                    "observed_at_ns":str(result["observed_at_ns"]),"role":result["role"],
                    "address":result["address"],"content":encoded})
            if not site.active():
                raise PermissionError("configuration read lease ended")
        except HTTPException:
            raise
        except (PermissionError,ValueError,RuntimeError,OSError,sqlite3.DatabaseError,KeyError,TypeError):
            raise HTTPException(503,"configuration batch snapshots not verified",headers=_NO_STORE) from None

        manifest={"format":"netconsole-v2-config-snapshot-batch","schema":1,"site_id":site_id,
            "launch_id":launch_id,"items":[{key:value for key,value in entry.items() if key!="content"}
                |{"body_sha256":sha256(entry["content"]).hexdigest()} for entry in entries]}
        archive=BytesIO()
        with ZipFile(archive,"w",compression=ZIP_DEFLATED,compresslevel=6) as output:
            output.writestr("manifest.json",json.dumps(manifest,ensure_ascii=False,sort_keys=True,separators=(",",":")))
            for entry in entries:
                output.writestr(entry["name"],entry["content"])
        export_scope={"kind":"batch","site_id":site_id,"launch_id":launch_id,
            "selections":[{"device_id":str(device),"address_id":str(address),"task_id":str(task),
                "config_type":config_type} for device,address,task,config_type in selections],"format":format}
        return _download(archive.getvalue(),"application/zip",export_scope)

    @app.get(_BASE+"/{task_id}/export")
    def export_snapshot(task_id:str,request:Request,response:Response,site_id:str,requested_launch_id:str,
                        device_id:str,address_id:str,config_type:str,format:str):
        device,address=scope(request,response,site_id,requested_launch_id,device_id,address_id,("config_type","format"))
        if config_type not in {"running","saved"} or format not in {"txt","json"}:
            raise HTTPException(400,"unsupported configuration export selection",headers=_NO_STORE)
        try:
            result=owner.snapshot_content(device,address,_integer(task_id))
        except (PermissionError,ValueError,RuntimeError,OSError,sqlite3.DatabaseError):
            raise HTTPException(503,"configuration export snapshot not verified",headers=_NO_STORE) from None
        payload=result[config_type].encode("utf-8")
        export_scope={"kind":"snapshot","site_id":site_id,"launch_id":launch_id,"device_id":device_id,"address_id":address_id,
                      "task_id":task_id,"config_type":config_type,"format":format}
        if format=="txt":
            return _download(payload,"text/plain",export_scope)
        document={"format":"netconsole-v2-config-snapshot","schema":1,"site_id":site_id,"device_id":device_id,
            "address_id":address_id,"task_id":task_id,"config_type":config_type,"observed_at_ns":result["observed_at_ns"],
            "body_sha256":sha256(payload).hexdigest(),"content":result[config_type],"role":result["role"],"address":result["address"]}
        return _download(json.dumps(document,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8"),"application/json",export_scope)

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
