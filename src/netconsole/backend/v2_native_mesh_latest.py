"""Most recent independently verified native MR/AC command, not live link state."""
import re
from sqlite3 import DatabaseError

from fastapi import HTTPException, Request, Response

from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
from netconsole.repositories.v2_persistent_mr_mesh_link import read_latest_native_mesh_history, read_native_mr_mesh_current

_NO_STORE={"Cache-Control":"no-store"}
_PATH="/api/v2/integer/history-index"
_COVERAGE="LATEST_NATIVE_OBSERVED_OR_RAW_ONLY_COMMAND_NOT_LIVE_LINK_STATE"


def install_native_mesh_latest(app,runtime,*,lease_active,verify_command):
    @app.get(_PATH+"/mr-mesh/latest")
    @app.get(_PATH+"/ac-mesh/latest")
    def latest(request:Request,response:Response,site_id:str,requested_launch_id:str,
               device_id:str,address_id:str,role:str):
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(runtime.enrollment.site_id),runtime.launch_id):
            raise HTTPException(409,"Mesh-Link latest scope changed",headers=_NO_STORE)
        operation="AC_MESH_LINK" if request.url.path==_PATH+"/ac-mesh/latest" else "MR_MESH_LINK"
        try:
            if sorted(k for k,_ in request.query_params.multi_items())!=["address_id","device_id","requested_launch_id","role","site_id"] or role not in {"PRIMARY","BACKUP"}:
                raise ValueError()
            if any(re.fullmatch(r"[1-9][0-9]{0,18}",v) is None for v in (device_id,address_id)):
                raise ValueError()
            device,address=map(lambda v:require_id(int(v)),(device_id,address_id))
        except ValueError:
            raise HTTPException(400,"invalid native Mesh-Link latest scope",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        try:
            with runtime.hold_site() as (site,root,_held),runtime.hold_local_source(site) as identity:
                _require_enrolled_history_target(site,device,address,role,current_only=True)
                if operation == "MR_MESH_LINK":
                    current = read_native_mr_mesh_current(
                        site, device_id=device, address_id=address, role=role,
                        source_id=identity.source_id, generation_id=identity.generation_id,
                    )
                    item = read_latest_native_mesh_history(
                        site, operation=operation, device_id=device, address_id=address, role=role,
                        source_id=identity.source_id, generation_id=identity.generation_id,
                    )
                    if item is not None and item.outcome == "OBSERVED":
                        current_item = (read_collection_history_task(site, current["task_id"])
                                        if current is not None else None)
                        if current is not None and (current_item is None or (
                            current_item.task_id, current_item.session_id, current_item.operation, current_item.outcome,
                            current_item.fact_count, current_item.device_id, current_item.address_id, current_item.role,
                            current_item.source_id, current_item.generation_id, current_item.observed_at_ns,
                            current_item.raw_receipt_sha256,
                        ) != (
                            current["task_id"], current["session_id"], "MR_MESH_LINK", "OBSERVED",
                            len(current["observations"]), device, address, role, identity.source_id,
                            identity.generation_id, current["received_ns"], current["receipt_sha256"],
                        )):
                            raise ValueError("MR Mesh-Link Current differs from its exact Tasks/History terminal record")
                else:
                    current = None
                    item=read_latest_native_mesh_history(site,operation=operation,device_id=device,address_id=address,role=role,
                        source_id=identity.source_id,generation_id=identity.generation_id)
                command=verify_command(site,root,item,allow_raw_only=True) if item is not None else None
                if current is not None and item is not None and item.task_id == current["task_id"]:
                    reported = tuple((
                        observation.get("peer_name"), observation.get("peer_mac"), observation.get("bssid"),
                        observation.get("interface"), observation.get("reported_link_state"), observation.get("rssi"),
                        observation.get("radio_mode"), observation.get("reported_online_time"),
                    ) for observation in command["observations"])
                    if reported != tuple(tuple(observation) for observation in current["observations"]):
                        raise ValueError("MR Mesh-Link Current differs from its exact Raw-verified facts")
        except PermissionError:
            raise HTTPException(403,"native Mesh-Link latest scope unavailable",headers=_NO_STORE) from None
        except (ValueError,TypeError,LookupError,OSError,RuntimeError,DatabaseError,KeyError):
            raise HTTPException(503,"native Mesh-Link latest evidence unavailable",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        return {"site_id":encode_id(runtime.enrollment.site_id),"launch_id":runtime.launch_id,
                "device_id":encode_id(device),"address_id":encode_id(address),"role":role,"operation":operation,
                "coverage":_COVERAGE,"outcome":item.outcome if item else None,"fact_count":item.fact_count if item else None,
                **({"current_projection":"MISSING_BACKFILL_REQUIRED" if item is not None and item.outcome == "OBSERVED" and current is None else
                    "VERIFIED" if current is not None else "NOT_APPLICABLE"} if operation == "MR_MESH_LINK" else {}),
                "evidence":("NATIVE_LOCAL_SOURCE_NO_VERIFIED_COMMAND" if item is None else
                    "NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED" if item.outcome=="RAW_ONLY" else
                    "NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED"),"command":command}
