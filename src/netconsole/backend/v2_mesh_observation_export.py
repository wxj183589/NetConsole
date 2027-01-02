"""Exact original-receipt-time Mesh observations and local MR command archives."""
from base64 import b64encode
from contextlib import nullcontext
from hashlib import sha256
import json
import os
import re
from sqlite3 import DatabaseError
from tempfile import TemporaryFile

from fastapi import HTTPException,Request
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse
from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
from netconsole.backend.v2_product_runtime_mr_history import _verified_command, verified_peer_command
from netconsole.backend.v2_unattended_history_export import iter_enrolled_export
from netconsole.core.v2_history_index_scope import history_epoch_millis
from netconsole.core.v2_integer_identity import encode_id,require_id
from netconsole.repositories.v2_imported_mesh_timeline import read_imported_mesh_timeline
from netconsole.repositories.v2_persistent_mr_mesh_link import read_native_mesh_history_page

_PATH="/api/v2/integer/history-index/mesh-observation-export"
_NO_STORE={"Cache-Control":"no-store"}
_MAX_COMMANDS=256
_MAX_OBSERVATIONS=16384
_MAX_BYTES=32*1024*1024
_PAGE=4
_DEFAULT_ARCHIVE_OPERATIONS = {"MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS"}
_MR_ARCHIVE_OPERATIONS = _DEFAULT_ARCHIVE_OPERATIONS | {"MR_MESH_LINK"}
_EXPORT_QUERY = {"site_id", "requested_launch_id", "device_id", "address_id", "role", "operation",
                 "origin", "from_at", "before_at", "format", "include_raw_only"}


def build_mesh_observation_export(runtime,*,operation,origin,device_id,address_id,role,from_at,before_at,
                                  include_raw_only=False):
    require_id(device_id);require_id(address_id)
    start,end=history_epoch_millis(from_at)*1_000_000,history_epoch_millis(before_at)*1_000_000
    archive_command = include_raw_only or operation in _DEFAULT_ARCHIVE_OPERATIONS
    supported_operations = _MR_ARCHIVE_OPERATIONS | {"AC_MESH_LINK"}
    if (operation not in supported_operations or origin not in {"NATIVE_CAPTURE","MACHINE_RETURN"} or
        type(include_raw_only) is not bool or
        archive_command and (origin != "NATIVE_CAPTURE" or operation not in _MR_ARCHIVE_OPERATIONS) or
        role not in {"PRIMARY","BACKUP"} or not 0<start<end<=9223372036854775807 or end-start>31*86400*10**9):
        raise ValueError("invalid exact MR history export scope")
    peer=origin=="MACHINE_RETURN"
    spool=TemporaryFile(mode="w+b")
    def encode(value):
        return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")
    def write(fragment):
        if spool.tell()+len(fragment)>_MAX_BYTES:
            raise ValueError("Mesh-Link 导出超过32 MiB安全上限，请缩小时间范围")
        spool.write(fragment)
    try:
        count=0;observations=0;cursor=None
        with runtime.hold_site(exclusive=True) as (site,root,_held), (nullcontext(None) if peer else runtime.hold_local_source(site)) as identity:
            _require_enrolled_history_target(site,device_id,address_id,role)
            header={"model":"netconsole-v2-mesh-command-observations","schema_version":1,"site_id":encode_id(site.site_id),
                    "operation":operation,"origin":origin,"device_id":encode_id(device_id),"address_id":encode_id(address_id),"role":role,
                    "interval":{"from_ns":str(start),"before_ns":str(end),"time_basis":"ORIGINAL_RECEIVED_NS","before_exclusive":True},
                    "evidence":"MACHINE_RETURN_TASKS_RAW_FACTS_RECONCILED" if peer else "NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED",
                    "coverage":"COMPLETE_SELECTED_COMMITTED_OBSERVATIONS_ONLY_RAW_ONLY_OR_MISSING_NOT_ENUMERATED",
                    "source_scope":"VERIFIED_MAPPED_PEER_SOURCES" if peer else {"source_id":encode_id(identity.source_id),"generation_id":encode_id(identity.generation_id)},
                    "note":"Reported command observations only, not inferred connection switches or historical duration."}
            if include_raw_only:
                header.update(
                    evidence="NATIVE_LOCAL_SOURCE_TASKS_RAW_AND_AVAILABLE_FACTS_RECONCILED",
                    coverage="COMPLETE_SELECTED_COMMITTED_OBSERVED_AND_RAW_ONLY_COMMANDS",
                    note="Committed commands include verified Raw. RAW_ONLY commands have no parsed observations.",
                )
            write(encode(header)[:-1]+b',"items":[')
            while True:
                scope=dict(operation=operation,device_id=device_id,address_id=address_id,role=role,
                           start=start,before=end,after=cursor,limit=_PAGE)
                if archive_command:
                    page,more=read_native_mesh_history_page(
                        site,operation=operation,device_id=device_id,address_id=address_id,role=role,
                        source_id=identity.source_id,generation_id=identity.generation_id,
                        start=start,before=end,after=cursor,limit=_PAGE,outcome=None,
                    )
                    commands=[]
                    for item in page:
                        command, payload, wrapper = _verified_command(
                            site, root, item, include_raw=True, allow_raw_only=True, allow_retired=True,
                        )
                        commands.append((item,command,payload,wrapper,wrapper))
                elif peer:
                    page,more=read_imported_mesh_timeline(site,**scope)
                    commands=[]
                    for item,received in page:
                        command,payload,wrapper=verified_peer_command(site,root,item,received,operation=operation,include_raw=True)
                        original=json.loads(wrapper)["source_receipt"].encode("ascii")
                        commands.append((item,command,payload,wrapper,original))
                else:
                    native,more=read_native_mesh_history_page(site,source_id=identity.source_id,generation_id=identity.generation_id,**scope)
                    page=tuple((item,item.observed_at_ns) for item in native)
                    commands=[]
                    for item,_received in page:
                        command, payload, original = _verified_command(site, root, item, include_raw=True, allow_retired=True)
                        commands.append((item,command,payload,original,original))
                for item,command,payload,wrapper,original in commands:
                    fact_count=item.fact_count or 0
                    if count>=_MAX_COMMANDS or observations+fact_count>_MAX_OBSERVATIONS:
                        raise ValueError("Mesh-Link 导出超过256个命令或16384条观测上限，请缩小时间范围")
                    if not start<=int(command["received_ns"])<end or sha256(wrapper).hexdigest()!=item.raw_receipt_sha256:
                        raise ValueError("MR exact exported receipt differs")
                    raw_payload_sha256 = sha256(payload).hexdigest()
                    raw_receipt_sha256 = sha256(wrapper).hexdigest()
                    command.update(operation=operation, outcome=item.outcome,
                                   fact_count=item.fact_count if item.outcome == "RAW_ONLY" else len(command["observations"]),
                                   origin=origin, terminal_at_ns=str(item.observed_at_ns),
                                   raw_sha256=raw_payload_sha256, raw_payload_sha256=raw_payload_sha256,
                                   raw_payload_base64=b64encode(payload).decode("ascii"),
                                   raw_receipt_base64=b64encode(wrapper).decode("ascii"),
                                   raw_receipt_sha256=raw_receipt_sha256,
                                   original_receipt_base64=b64encode(original).decode("ascii"),
                                   original_receipt_sha256=sha256(original).hexdigest())
                    if peer:
                        command.update(mapped_return_receipt_base64=b64encode(wrapper).decode("ascii"),mapped_return_receipt_sha256=item.raw_receipt_sha256)
                    write((b"," if count else b"")+encode(command));count+=1;observations+=len(command["observations"])
                if not more:break
                if count>=_MAX_COMMANDS or not page:
                    raise ValueError("Mesh-Link 导出超过256个命令上限，请缩小时间范围")
                if archive_command:
                    last=page[-1];cursor=(last.observed_at_ns,last.task_id)
                else:
                    last,stamp=page[-1];cursor=(stamp,last.task_id)
            if not site.active():
                raise PermissionError("Mesh-Link export lease ended")
            write(b'],"summary":'+encode({"commands":count,"observations":observations,"complete_selected_committed_range":True})+b"}")
        spool.seek(0)
        return spool
    except BaseException:
        spool.close()
        raise


def install_mesh_observation_export(app,runtime,*,lease_active):
    @app.get(_PATH)
    def route(request:Request,site_id:str,requested_launch_id:str,device_id:str,address_id:str,role:str,operation:str,origin:str,
              from_at:str,before_at:str,format:str="json",include_raw_only:str|None=None):
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(runtime.enrollment.site_id),runtime.launch_id):
            raise HTTPException(409,"Mesh-Link export scope changed",headers=_NO_STORE)
        def integer(value):
            if not re.fullmatch(r"[1-9][0-9]{0,18}",value):
                raise ValueError("invalid integer scope")
            return require_id(int(value))
        try:
            keys=[k for k,_ in request.query_params.multi_items()]
            if len(keys)!=len(set(keys)) or set(keys)-_EXPORT_QUERY or format!="json":
                raise ValueError("invalid Mesh-Link export query")
            if include_raw_only is not None and (include_raw_only != "true" or origin != "NATIVE_CAPTURE"
                                                 or operation not in _MR_ARCHIVE_OPERATIONS):
                raise ValueError("invalid MR archive export query")
            device,address=integer(device_id),integer(address_id)
        except ValueError:
            raise HTTPException(400,"invalid Mesh-Link export scope",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        spool=None
        try:
            spool=build_mesh_observation_export(runtime,operation=operation,origin=origin,device_id=device,address_id=address,role=role,
                                                from_at=from_at,before_at=before_at,include_raw_only=include_raw_only=="true")
            if not lease_active():
                raise PermissionError("Mesh-Link export lease ended")
            return StreamingResponse(iter_enrolled_export(spool),media_type="application/json",
                        headers={**_NO_STORE,"Content-Disposition":'attachment; filename="netconsole-v2-mesh-observations.json"',
                                 "Content-Length":str(os.fstat(spool.fileno()).st_size)},background=BackgroundTask(spool.close))
        except PermissionError:
            if spool is not None:spool.close()
            raise HTTPException(403,"Mesh-Link export scope or stopped native proof unavailable",headers=_NO_STORE) from None
        except ValueError:
            if spool is not None:spool.close()
            raise HTTPException(409,"Mesh-Link export limit or evidence mismatch; no partial file",headers=_NO_STORE) from None
        except (OSError,RuntimeError,DatabaseError,TypeError,KeyError,LookupError):
            if spool is not None:spool.close()
            raise HTTPException(503,"Mesh-Link export evidence unavailable",headers=_NO_STORE) from None
        except BaseException:
            if spool is not None:spool.close()
            raise
