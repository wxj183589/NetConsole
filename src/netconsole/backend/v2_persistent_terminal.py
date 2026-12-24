"""Authenticated local live terminal I/O; opening uses private parent channel only."""
import json
import re

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.backend.v2_product_runtime_terminal import ProductRuntimeTerminal
from netconsole.core.v2_integer_identity import require_id

_NO_STORE={"Cache-Control":"no-store"}
_MAX_BODY=100*1024


def _id(value):
    try:
        if re.fullmatch("[1-9][0-9]{0,18}",value) is None:
            raise ValueError
        return require_id(int(value))
    except (TypeError,ValueError):
        raise HTTPException(400,"invalid terminal live handle",headers=_NO_STORE) from None


async def _body(request,fields):
    data=bytearray()
    async for chunk in request.stream():
        if len(data)+len(chunk)>_MAX_BODY:
            raise HTTPException(413,"terminal message too large",headers=_NO_STORE)
        data.extend(chunk)
    try:
        def unique(pairs):
            obj={}
            for key,value in pairs:
                if key in obj:
                    raise ValueError("duplicate field")
                obj[key]=value
            return obj
        obj=json.loads(data,object_pairs_hook=unique)
        if type(obj) is not dict or obj.keys()!=set(fields):
            raise ValueError
        return obj
    except (UnicodeError,ValueError):
        raise HTTPException(400,"invalid terminal message",headers=_NO_STORE) from None


def install_persistent_terminal_routes(app:FastAPI,site,launch_id,*,owner:ProductRuntimeTerminal):
    if (type(owner) is not ProductRuntimeTerminal or owner.admission.enrollment.site_id!=site.site_id
            or owner.admission.launch_id!=launch_id or owner.admission.enrollment.root/str(site.site_id)!=site.directory):
        raise ValueError("native terminal owner differs from authenticated Catalog launch")
    binding={"site_id":str(site.site_id),"launch_id":launch_id}
    path="/api/v2/integer/terminal/sessions"

    def check(request,response,site_id,requested_launch_id,extra=()):
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(site.site_id),launch_id):
            raise HTTPException(409,"native terminal scope changed",headers=_NO_STORE)
        if sorted(key for key,_ in request.query_params.multi_items())!=sorted({"site_id","requested_launch_id",*extra}):
            raise HTTPException(400,"native terminal accepts exact scope",headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503,"native terminal site lease ended",headers=_NO_STORE)

    def perform(fn):
        try:
            return fn()
        except PermissionError:
            raise HTTPException(403,"native terminal session unavailable",headers=_NO_STORE) from None
        except ValueError:
            raise HTTPException(400,"invalid native terminal input or cursor",headers=_NO_STORE) from None
        except (OSError,RuntimeError,TypeError,LookupError):
            raise HTTPException(503,"native terminal operation unconfirmed",headers=_NO_STORE) from None

    @app.get(path)
    def sessions(request:Request,response:Response,site_id:str,requested_launch_id:str):
        check(request,response,site_id,requested_launch_id)
        return {**binding,"sessions":perform(owner.list_sessions)}

    @app.get(path+"/{handle}/output")
    def read(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str,after_sequence:int):
        check(request,response,site_id,requested_launch_id,("after_sequence",))
        return {**binding,**perform(lambda:owner.poll(_id(handle),after_sequence))}

    @app.post(path+"/{handle}/input")
    async def write(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str):
        from starlette.concurrency import run_in_threadpool
        check(request,response,site_id,requested_launch_id)
        data=await _body(request,("data","input_key"))
        await run_in_threadpool(lambda:perform(lambda:owner.write(_id(handle),data["data"],data["input_key"])))
        return {**binding,"status":"accepted"}

    @app.post(path+"/{handle}/resize")
    async def resize(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str):
        from starlette.concurrency import run_in_threadpool
        check(request,response,site_id,requested_launch_id)
        data=await _body(request,("cols","rows"))
        await run_in_threadpool(lambda:perform(lambda:owner.resize(_id(handle),data["cols"],data["rows"])))
        return {**binding,"status":"accepted"}

    @app.delete(path+"/{handle}")
    def close(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str):
        check(request,response,site_id,requested_launch_id)
        closed=perform(lambda:owner.close(_id(handle)))
        if not closed:
            response.status_code=202
        return {**binding,"status":"closed" if closed else "drain_pending"}

    @app.get(path+"/{handle}/sftp")
    def sftp_directory(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str,remote_path:str):
        check(request,response,site_id,requested_launch_id,("remote_path",))
        return {**binding,**perform(lambda:owner.list_sftp(_id(handle),remote_path))}

    @app.delete(path+"/{handle}/sftp")
    def release_sftp(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str):
        check(request,response,site_id,requested_launch_id)
        if request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers:
            raise HTTPException(400,"SFTP release takes no body",headers=_NO_STORE)
        result=perform(lambda:owner.release_sftp(_id(handle)))
        if result!="closed":
            response.status_code=202
        return {**binding,"status":result}

    @app.get(path+"/{handle}/sftp/download")
    def sftp_download(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str,remote_path:str):
        check(request,response,site_id,requested_launch_id,("remote_path",))
        result=perform(lambda:owner.download_sftp(_id(handle),remote_path))
        return Response(content=result.data,media_type="application/octet-stream",headers={
            **_NO_STORE,"X-NetConsole-Content-Sha256":result.sha256,
        })

    @app.post(path+"/{handle}/sftp/mkdir")
    def sftp_mkdir(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str):
        check(request,response,site_id,requested_launch_id)
        if request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers:
            raise HTTPException(400,"private directory action takes no renderer body",headers=_NO_STORE)
        result=perform(lambda:owner.create_sftp_directory(request.headers.get("x-netconsole-sftp-mkdir-request"),_id(handle)))
        return {**binding,**result}

    @app.post(path+"/{handle}/sftp/rename")
    def sftp_rename(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str):
        check(request,response,site_id,requested_launch_id)
        if request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers:
            raise HTTPException(400,"private rename action takes no renderer body",headers=_NO_STORE)
        result=perform(lambda:owner.rename_sftp_file(request.headers.get("x-netconsole-sftp-rename-request"),_id(handle)))
        return {**binding,**result}

    @app.post(path+"/{handle}/sftp/delete")
    def sftp_delete(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str):
        check(request,response,site_id,requested_launch_id)
        if request.headers.get("content-length") not in (None,"0") or "transfer-encoding" in request.headers:
            raise HTTPException(400,"private delete action takes no renderer body",headers=_NO_STORE)
        result=perform(lambda:owner.delete_sftp_file(request.headers.get("x-netconsole-sftp-delete-request"),_id(handle)))
        return {**binding,**result}

    @app.post(path+"/{handle}/sftp/upload")
    async def sftp_upload(request:Request,response:Response,site_id:str,requested_launch_id:str,handle:str):
        from netconsole.application.rail_transit.v2_native_sftp import MAX_UPLOAD_BYTES
        from starlette.concurrency import run_in_threadpool
        check(request,response,site_id,requested_launch_id)
        length_header=request.headers.get("content-length","")
        if (not re.fullmatch(r"(?:0|[1-9][0-9]{0,7})",length_header) or "transfer-encoding" in request.headers
                or request.headers.get("content-type")!="application/octet-stream"):
            raise HTTPException(400,"SFTP upload requires bounded fixed length",headers=_NO_STORE)
        length=int(length_header)
        if length>MAX_UPLOAD_BYTES:
            raise HTTPException(413,"SFTP upload exceeds bound",headers=_NO_STORE)
        live_handle=_id(handle)
        prepared=perform(lambda:owner.claim_sftp_upload(request.headers.get("x-netconsole-sftp-request"),live_handle,length))
        try:
            payload=bytearray()
            async for chunk in request.stream():
                if len(payload)+len(chunk)>length:
                    raise HTTPException(413,"SFTP upload exceeds prepared length",headers=_NO_STORE)
                payload.extend(chunk)
            if len(payload)!=length:
                raise HTTPException(400,"SFTP upload body differs from prepared length",headers=_NO_STORE)
            result=await run_in_threadpool(lambda:perform(lambda:owner.upload_sftp(live_handle,prepared,bytes(payload))))
            return {**binding,**result}
        finally:
            owner.release_sftp_upload(prepared)
