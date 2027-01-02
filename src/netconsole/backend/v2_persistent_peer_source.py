"""Explicit human-reviewed peer source setup on the authenticated native runtime."""
from fastapi import Body, FastAPI, HTTPException, Request, Response
from sqlite3 import DatabaseError

_NO_STORE={"Cache-Control":"no-store"}


def install_peer_source_routes(app:FastAPI,site,launch_id,runtime):
    if runtime is None:return

    @app.post("/api/v2/integer/runtime/peer-source")
    def peer_source(request:Request,response:Response,site_id:str,requested_launch_id:str,payload:object=Body(...)):
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if site_id!=str(site.site_id) or requested_launch_id!=launch_id or not site.active():
            raise HTTPException(409,"selected site/runtime changed",headers=_NO_STORE)
        if type(payload) is not dict or payload.get("confirmed") is not True:
            raise HTTPException(400,"explicit independently reviewed peer action required",headers=_NO_STORE)
        # Only exact typed operations; a descriptor from a return bundle cannot
        # mint a peer. No raw paths, arbitrary IDs or general SQL exposed.
        try:
            action=payload.get("action")
            if action=="issue" and set(payload)=={"confirmed","action","name"}:
                result=runtime.issue_peer_descriptor(payload["name"])
            elif action=="accept" and set(payload)=={"confirmed","action","descriptor","device_id","address_id"}:
                runtime.register_local_source(runtime._peer_integer(payload["device_id"]),runtime._peer_integer(payload["address_id"]),issued=payload["descriptor"])
                result={"status":"registered"}
            elif action=="describe" and set(payload)=={"confirmed","action","device_id"}:
                result=runtime.describe_peer_device(runtime._peer_integer(payload["device_id"]))
            elif action=="bind" and set(payload)=={"confirmed","action","descriptor","device_id"}:
                runtime.confirm_peer_device(runtime._peer_integer(payload["device_id"]),payload["descriptor"])
                result={"status":"bound"}
            else:
                raise ValueError("unknown peer action")
        except (OSError,ValueError,TypeError,RuntimeError,DatabaseError,LookupError,KeyError):
            raise HTTPException(409,"peer enrollment or reviewed mapping blocked; prior identities preserved",headers=_NO_STORE) from None
        if not site.active():raise HTTPException(409,"selected site/runtime changed",headers=_NO_STORE)
        return {"site_id":site_id,"launch_id":launch_id,"result":result}
