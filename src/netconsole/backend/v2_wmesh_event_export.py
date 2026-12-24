"""Exact selected mapped Syslog event/message export, including original payload bytes."""
from base64 import b64encode
from dataclasses import asdict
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
from netconsole.backend.v2_product_runtime_syslog_history import read_held_enrolled_syslog_page
from netconsole.backend.v2_unattended_history_export import iter_enrolled_export
from netconsole.core.v2_history_index_scope import history_epoch_millis
from netconsole.core.v2_integer_identity import encode_id,require_id

_PATH="/api/v2/integer/history-index/wmesh-event-export"
_NO_STORE={"Cache-Control":"no-store"}
_MAX_SCAN=4096
_MAX_BYTES=32*1024*1024
_PAGE=32
_TYPES={"WMESH_ALL","MESH_LINKUP","MESH_LINKDOWN","MESH_ACTIVELINK_SWITCH","IFNET_PHY_UPDOWN","MR_LOG","SYSLOG_ALL"}
_MAC=re.compile(r"(?:[a-f0-9]{12}|(?:[a-f0-9]{2}:){5}[a-f0-9]{2}|(?:[a-f0-9]{2}-){5}[a-f0-9]{2}|(?:[a-f0-9]{4}-){2}[a-f0-9]{4}|(?:[a-f0-9]{4}\.){2}[a-f0-9]{4})",re.I)


def _mac(value):
    return re.sub(r"[-:.]","",value).lower() if isinstance(value,str) and _MAC.fullmatch(value) else None


def _matches(event,message,kind,mac,field,keyword):
    if kind in {"MR_LOG","SYSLOG_ALL"}:
        type_match=True
    elif kind=="WMESH_ALL":
        type_match=event.family=="WMESH" and event.event_type in {"MESH_LINKUP","MESH_LINKDOWN","MESH_ACTIVELINK_SWITCH"}
    else:
        type_match=event.event_type==kind and event.family==("IFNET" if kind=="IFNET_PHY_UPDOWN" else "WMESH")
    if not type_match or keyword and (not isinstance(message,str) or keyword.lower() not in message.lower()):
        return False
    if not mac:
        return True
    if event.state not in {"PARSED","PARTIAL"}:
        return False
    values=(event.previous_peer_radio_mac,event.peer_radio_mac) if field=="RADIO" else (event.previous_peer_mac,event.peer_mac)
    return mac in (_mac(value) for value in values)


def build_wmesh_event_export(runtime,*,device_id,address_id,role,from_at,before_at,event_type,mac="",mac_field="PEER",keyword=""):
    start,end=history_epoch_millis(from_at)*1_000_000,history_epoch_millis(before_at)*1_000_000
    all_syslog=event_type=="SYSLOG_ALL"
    max_days=31 if all_syslog else 1
    if not (0<=start<end<=9223372036854775807 and end-start<=max_days*86400*10**9) or role not in {"PRIMARY","BACKUP"} or event_type not in _TYPES:
        raise ValueError("invalid event export window or role")
    require_id(device_id);require_id(address_id)
    if type(keyword) is not str or len(keyword)>256 or any(ord(c)<32 for c in keyword):
        raise ValueError("invalid event export keyword")
    if all_syslog and (mac or keyword or mac_field!="PEER"):
        raise ValueError("exact selected Syslog export cannot include additional filters")
    normalized=_mac(mac)
    if mac_field not in {"PEER","RADIO"} or mac and (normalized is None or event_type in {"IFNET_PHY_UPDOWN","MR_LOG"}):
        raise ValueError("invalid exact event MAC filter")
    spool=TemporaryFile(mode="w+b")
    def write(data):
        if spool.tell()+len(data)>_MAX_BYTES:
            raise ValueError("所选地址日志导出超过32 MiB安全上限，请缩小时间范围" if all_syslog else "所选事件导出超过32 MiB安全上限，请缩小时间范围")
        spool.write(data)
    def encoded(value):
        return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")
    try:
        count=0;scanned=0;cursor=None
        with runtime.hold_site(exclusive=True) as (site,root,_held):
            _require_enrolled_history_target(site,device_id,address_id,role)
            header={"model":"netconsole-v2-syslog-message-history" if all_syslog else "netconsole-v2-structured-wmesh-history","schema_version":1,"site_id":encode_id(site.site_id),
                    "device_id":encode_id(device_id),"address_id":encode_id(address_id),"current_catalog_role":role,
                    "interval":{"from_ns":str(start),"before_ns":str(end),"time_basis":"ORIGINAL_RECEIVED_NS","before_exclusive":True},
                    "filter":({"event_type":event_type} if all_syslog else {"event_type":event_type,"mac":normalized,"mac_field":mac_field,"keyword":keyword}),
                    "evidence":"SELECTED_COMMITTED_MAPPED_TASKS_RAW_FACTS_RECONCILED",
                    "coverage":"ALL_MATCHING_COMMITTED_MAPPED_ROWS_ONLY_RAW_ONLY_OR_MISSING_NOT_ENUMERATED",
                    "note":"Syslog role is current Catalog selection, not historical role. Raw bytes are the exact selected message or frame payload, not the entire mixed-device segment. Segment receipt digest is local native receipt or peer import wrapper digest."}
            write(encoded(header)[:-1]+b',"items":[')
            while True:
                rows,more,origins,events,originals=read_held_enrolled_syslog_page(runtime,site,root,device_id=device_id,address_id=address_id,
                     received_from_ns=start,received_before_ns=end,after=cursor,limit=_PAGE,include_origins=True,include_radio_events=True,include_original_payloads=True)
                scanned+=len(rows)
                if scanned>_MAX_SCAN or scanned==_MAX_SCAN and more:
                    raise ValueError("所选地址范围超过4096条已提交日志上限，请缩小时间范围" if all_syslog else "所选事件范围超过4096条已提交日志扫描上限，请缩小时间范围")
                for row,origin,event,(payload,source) in zip(rows,origins,events,originals,strict=True):
                    if not _matches(event,row[15],event_type,normalized,mac_field,keyword):
                        continue
                    # page omits parser column; [15] is actual message, [14] priority.
                    item={"session_id":encode_id(row[0]),"raw_stream_id":encode_id(row[1]),"sequence":encode_id(row[2]),
                          "run_id":encode_id(row[3]),"segment_id":encode_id(row[4]),"transport":row[5],"source_ip":row[6],"source_port":row[7],
                          "received_ns":str(row[8]),"raw_bytes":row[9],"raw_sha256":row[10],"segment_receipt_sha256":row[11],
                          "parse_state":row[12],"format":row[13],"priority":row[14],"message":row[15],"reported_time_text":row[16],
                          "device_time_with_offset":row[17],"device_id":encode_id(row[18]),"address_id":encode_id(row[19]),"mapping_state":row[20],
                          "origin":origin,"source_id":source[0],"generation_id":source[1],"radio_event":asdict(event),
                          "original_payload_base64":b64encode(payload).decode("ascii")}
                    if len(payload)!=item["raw_bytes"] or sha256(payload).hexdigest()!=item["raw_sha256"]:
                        raise ValueError("selected original Syslog message evidence differs")
                    write((b"," if count else b"")+encoded(item));count+=1
                if not more:
                    break
                if not rows:
                    raise ValueError("empty continuation page")
                last=rows[-1];cursor=(last[8],*last[:3])
            if not site.active():
                raise PermissionError("event export lease ended")
            write(b'],"summary":'+encoded({"scanned_committed_rows":scanned,"matched_rows":count,"complete_selected_committed_range":True})+b"}")
        spool.seek(0)
        return spool
    except BaseException:
        spool.close()
        raise


def install_wmesh_event_export(app,runtime,*,lease_active):
    @app.get(_PATH)
    def route(request:Request,site_id:str,requested_launch_id:str,device_id:str,address_id:str,role:str,from_at:str,before_at:str,
              event_type:str,mac:str="",mac_field:str="PEER",keyword:str="",format:str="json"):
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(runtime.enrollment.site_id),runtime.launch_id):
            raise HTTPException(409,"event export scope changed",headers=_NO_STORE)
        def integer(value):
            if not re.fullmatch(r"[1-9][0-9]{0,18}",value):
                raise ValueError("invalid integer identity")
            return require_id(int(value))
        try:
            keys=[k for k,_ in request.query_params.multi_items()]
            if len(keys)!=len(set(keys)) or set(keys)-{"site_id","requested_launch_id","device_id","address_id","role","from_at","before_at","event_type","mac","mac_field","keyword","format"} or format!="json":
                raise ValueError("invalid event export query")
            if event_type=="SYSLOG_ALL" and set(keys)&{"mac","mac_field","keyword"}:
                raise ValueError("exact selected Syslog export cannot include additional filters")
            device,address=integer(device_id),integer(address_id)
        except ValueError:
            raise HTTPException(400,"invalid event export scope",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        spool=None
        try:
            spool=build_wmesh_event_export(runtime,device_id=device,address_id=address,role=role,from_at=from_at,before_at=before_at,
                                           event_type=event_type,mac=mac,mac_field=mac_field,keyword=keyword)
            if not lease_active():
                raise PermissionError("event export lease ended")
            filename="netconsole-v2-syslog-messages.json" if event_type=="SYSLOG_ALL" else "netconsole-v2-wmesh-events.json"
            return StreamingResponse(iter_enrolled_export(spool),media_type="application/json",
                        headers={**_NO_STORE,"Content-Disposition":f'attachment; filename="{filename}"',
                                 "Content-Length":str(os.fstat(spool.fileno()).st_size)},background=BackgroundTask(spool.close))
        except PermissionError:
            if spool is not None: spool.close()
            raise HTTPException(403,"event export scope or stopped native proof unavailable",headers=_NO_STORE) from None
        except ValueError as error:
            if spool is not None: spool.close()
            raise HTTPException(409,str(error),headers=_NO_STORE) from None
        except (OSError,RuntimeError,DatabaseError,TypeError):
            if spool is not None: spool.close()
            raise HTTPException(503,"event export evidence unavailable",headers=_NO_STORE) from None
        except BaseException:
            if spool is not None: spool.close()
            raise
