"""Bounded AP-related device reports, intentionally separate from WMESH events."""
import re
from sqlite3 import DatabaseError

from fastapi import HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_imported_mesh_timeline import read_imported_mesh_timeline
from netconsole.repositories.v2_persistent_mr_mesh_link import read_native_mesh_history_page

_PATH="/api/v2/integer/history-index/ap-connection-command-reports"
_NO_STORE={"Cache-Control":"no-store"}
_OPERATION="MR_MESH_SWITCH_HISTORY"
_FIELDS={"site_id","requested_launch_id","device_id","address_id","role","origin","source_id","generation_id",
         "received_from_ns","received_before_ns","after_received_ns","after_task_id","limit"}


def _number(value):
    if type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}",value) is None:
        raise ValueError("noncanonical AP reported history selector")
    return require_id(int(value))


def _report(command):
    """Project only exact verified command rows: no inferred event timeline."""
    if command["observation_semantics"]!="DEVICE_REPORTED_SWITCH_HISTORY":
        raise ValueError("not an exact reported switch-history command")
    for row in command["observations"]:
        if any(row[key] is not None for key in ("event_at_ns","ap_device_id")) or row["ap_identity_state"]!="UNKNOWN":
            raise ValueError("device report cannot be promoted to a dated event or AP association")
        yield {
            "report_kind":"DEVICE_REPORTED_SWITCH_HISTORY",
            "event_kind":None,"event_at_ns":None,
            "reported_time_text":row["reported_switched_at"],
            "reported_time_basis":"MONTH_DAY_CLOCK_WITHOUT_YEAR_OR_TIMEZONE",
            "device_time_with_offset":None,
            "received_ns":command["received_ns"],"terminal_at_ns":command["terminal_at_ns"],
            "site_id":command["site_id"],"source_id":command["source_id"],"generation_id":command["generation_id"],
            "device_id":command["device_id"],"address_id":command["address_id"],
            "historical_role":command["historical_role"],"current_catalog_role":command["historical_role"],
            "observed_address":command["observed_address"],"task_id":command["task_id"],"task_session_id":command["session_id"],
            "reported_ordinal":row["ordinal"],"origin":command["origin"],
            "raw_locator":command["raw_locator"],"raw_sha256":command["raw_sha256"],
            "raw_receipt_sha256":command["raw_receipt_sha256"],"original_receipt_sha256":command["original_receipt_sha256"],
            "peer_name":row["peer_name"],"peer_mac":row["peer_mac"],
            "reported_role":row["reported_role"],"reported_reason":row["reported_reason"],
            "reported_in_rssi":row["in_rssi"],"reported_out_rssi":row["out_rssi"],
            "reported_active_time":row["reported_active_time"],
            "ap_device_id":None,"ap_identity_state":"UNKNOWN",
            "previous_peer_mac":None,"previous_ap_device_id":None,"previous_ap_identity_state":"UNKNOWN",
        }


def install_ap_connection_command_reports(app,runtime,*,lease_active):
    @app.get(_PATH)
    def reports(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,address_id:str,
                role:str,origin:str,received_from_ns:str,received_before_ns:str,
                source_id:str|None=None,generation_id:str|None=None,after_received_ns:str|None=None,
                after_task_id:str|None=None,limit:int=Query(4,ge=1,le=4)):
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(runtime.enrollment.site_id),runtime.launch_id):
            raise HTTPException(409,"AP command report scope changed",headers=_NO_STORE)
        try:
            keys=[k for k,_ in request.query_params.multi_items()]
            if len(keys)!=len(set(keys)) or set(keys)-_FIELDS or role not in {"PRIMARY","BACKUP"} or origin not in {"NATIVE_CAPTURE","MACHINE_RETURN"}:
                raise ValueError("invalid report scope")
            device,address,start,before=map(_number,(device_id,address_id,received_from_ns,received_before_ns))
            if not 0<before-start<=31*86400*10**9 or (source_id is None)!=(generation_id is None) or (after_received_ns is None)!=(after_task_id is None):
                raise ValueError("bounded report receive window and complete cursor/source required")
            source=None if source_id is None else (_number(source_id),_number(generation_id))
            after=None if after_received_ns is None else (_number(after_received_ns),_number(after_task_id))
        except (TypeError,ValueError):
            raise HTTPException(400,"invalid AP command report query",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        try:
            from netconsole.backend.v2_product_runtime_mr_history import _verified_command, verified_peer_command
            with runtime.hold_site(exclusive=origin=="MACHINE_RETURN") as (site,root,_held):
                _require_enrolled_history_target(site,device,address,role)
                query=dict(operation=_OPERATION,device_id=device,address_id=address,role=role,start=start,before=before,after=after,limit=limit)
                if origin=="MACHINE_RETURN":
                    page,more=read_imported_mesh_timeline(site,**query,source=source)
                    commands=[verified_peer_command(site,root,item,received,operation=_OPERATION) for item,received in page]
                else:
                    with runtime.hold_local_source(site) as identity:
                        effective=(identity.source_id,identity.generation_id)
                        if source is not None and source!=effective:
                            raise PermissionError("not current native collector source")
                        page,more=read_native_mesh_history_page(site,**query,source_id=effective[0],generation_id=effective[1])
                        commands=[_verified_command(site,root,item) for item in page]
                items=[report for command in commands for report in _report(command)]
                if more and not commands or not site.active():
                    raise ValueError("AP report continuation or lease unavailable")
        except PermissionError:
            raise HTTPException(403,"exact AP report scope unavailable",headers=_NO_STORE) from None
        except (OSError,RuntimeError,ValueError,TypeError,LookupError,DatabaseError,KeyError):
            raise HTTPException(503,"AP report Raw/Facts evidence unavailable",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        return {
            "model":"netconsole-v2-ap-connection-command-reports","schema_version":1,
            "site_id":encode_id(runtime.enrollment.site_id),"launch_id":runtime.launch_id,
            "device_id":encode_id(device),"address_id":encode_id(address),"current_catalog_role":role,"origin":origin,
            "source_id":None if source is None else encode_id(source[0]),"generation_id":None if source is None else encode_id(source[1]),
            "received_from_ns":str(start),"received_before_ns":str(before),
            "projection":"DEVICE_REPORTED_ROWS_ONLY_NOT_DATED_TRANSITIONS_OR_CONNECTION_STATE",
            "time_basis":"ORIGINAL_COMMAND_RECEIVED_NS_BEFORE_EXCLUSIVE",
            "coverage":"COMMITTED_VERIFIED_MR_SWITCH_HISTORY_COMMANDS_ONLY_RAW_ONLY_OR_MISSING_NOT_ENUMERATED",
            "cursor_scope":"VERIFIED_COMMAND_RECEIVED_NS_TASK_ID_NOT_REPORT_TIME",
            "command_count":len(commands),"items":items,"has_more":more,
            "next_cursor":None if not more else {"received_ns":commands[-1]["received_ns"],"task_id":commands[-1]["task_id"]},
        }
