"""Ordinary enrolled local MR command observations, independently reconciled with Raw."""
from contextlib import ExitStack
from hashlib import sha256
import json
import re
from sqlite3 import DatabaseError

from fastapi import HTTPException, Query, Request, Response
from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.v2_integer_identity import encode_id, require_id, SourceDeviceKey
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_raw_evidence, read_collection_task, read_collection_tasks
from netconsole.repositories.v2_persistent_mr_mesh_link import read_native_mesh_history_page, read_mr_mesh_observations, IntegerMrMeshTarget, read_exact_mr_mesh_task
from netconsole.repositories.v2_persistent_ac_mesh_link import IntegerAcMeshTarget, read_exact_ac_mesh_task, read_ac_mesh_observations
from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import _rows as ac_rows, _MAX_RAW as MAX_AC_MESH_RAW, C08_MESH_V9
from types import SimpleNamespace
from netconsole.services.online_mr.v2_native_mesh_projection import locate_native_mr_mesh_rows, MAX_MR_MESH_RAW

_PATH = "/api/v2/integer/history-index/mr-mesh"
_AC_PATH = "/api/v2/integer/history-index/ac-mesh"
_SWITCH_PATH = "/api/v2/integer/history-index/mr-mesh-switch-history"
_CHANNEL_BUSY_PATH = "/api/v2/integer/history-index/mr-channel-busy"
_RADIO_STATISTICS_PATH = "/api/v2/integer/history-index/mr-radio-statistics"
_NO_STORE = {"Cache-Control":"no-store"}


def _history_number(value):
    if not isinstance(value, str) or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise ValueError("invalid integer scope")
    return require_id(int(value))


def _archive_items(site, page):
    """Reconcile committed index metadata with bounded exact Tasks IDs. Raw is checked on opening a row."""
    tasks = read_collection_tasks(site, [item.task_id for item in page])
    items = []
    for item in page:
        task = tasks.get(item.task_id)
        raw_only = item.outcome == "RAW_ONLY"
        raw_domain = {"MR_MESH_LINK": "mr_mesh_link",
                      "MR_MESH_SWITCH_HISTORY": "mr_mesh_switch_history",
                      "MR_CHANNEL_BUSY": "mr_channel_busy", "MR_RADIO_STATISTICS": "mr_radio_statistics"}.get(item.operation)
        if (raw_domain is None or task is None or (task.session_id, task.operation, task.state, task.outcome, task.fact_count,
                            task.completed_at_ns, task.raw_receipt_sha256) != (
                item.session_id, item.operation, "RAW_ONLY" if raw_only else "COMPLETED", item.outcome,
                item.fact_count, item.observed_at_ns, item.raw_receipt_sha256)
                or (item.fact_count is not None if raw_only else not 1 <= (item.fact_count or 0) <= 256)
                or re.fullmatch(r"[0-9a-f]{64}", item.raw_receipt_sha256 or "") is None
                or re.fullmatch(rf"{raw_domain}/session-{item.session_id}/[1-9][0-9]*\.raw", item.raw_locator or "") is None
                or not item.raw_file_id or not item.receipt_file_id):
            raise ValueError("MR archive terminal evidence does not match its index")
        items.append({"site_id": encode_id(item.site_id), "operation": item.operation,
                      "device_id": encode_id(item.device_id), "address_id": encode_id(item.address_id), "role": item.role,
                      "task_id": encode_id(item.task_id), "session_id": encode_id(item.session_id),
                      "observed_at_ns": str(item.observed_at_ns), "outcome": item.outcome, "fact_count": item.fact_count,
                      "raw_receipt_sha256": item.raw_receipt_sha256, "raw_locator": item.raw_locator})
    return items


def _observation_evidence(item, payload, receipt, *, original_receipt, origin):
    """Only reported snapshots; neither capture time nor online time proves a transition."""
    return {
        "observation_semantics": "OBSERVATION_ONLY",
        "origin": origin,
        "site_id": encode_id(item.site_id),
        "device_id": encode_id(item.device_id),
        "address_id": encode_id(item.address_id),
        "historical_role": item.role,
        "raw_locator": item.raw_locator,
        "raw_sha256": sha256(payload).hexdigest(),
        "raw_receipt_sha256": sha256(receipt).hexdigest(),
        "original_receipt_sha256": sha256(original_receipt).hexdigest(),
        "terminal_at_ns": str(item.observed_at_ns),
    }


def _read_pinned_command_pair(site, root, item, held, *, domain_name, max_raw):
    match = re.fullmatch(rf"{domain_name}/session-([1-9][0-9]*)/([1-9][0-9]*)\.raw", item.raw_locator or "")
    if match is None or int(match[1]) != item.session_id:
        raise ValueError("invalid native MR raw locator")
    sequence = require_id(int(match[2]))
    domain = site.directory / "raw" / domain_name
    folder = domain / f"session-{item.session_id}"
    _pin_raw_object(root, domain, held, directory=True)
    _pin_raw_object(root, folder, held, directory=True)
    raw, raw_id = _pin_raw_object(root, folder / f"{sequence}.raw", held)
    receipt, receipt_id = _pin_raw_object(root, folder / f"{sequence}.receipt", held)
    if raw_id == receipt_id or (raw_id, receipt_id) != (item.raw_file_id, item.receipt_file_id):
        raise PermissionError("MR original Raw identities changed")
    payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, max_raw))
    body = root.api.read_snapshot(receipt, root.api.snapshot_length(receipt, 4096))
    indexed, checked_payload, checked_receipt = read_collection_raw_evidence(site, item.task_id)
    if indexed != item or payload != checked_payload or body != checked_receipt:
        raise ValueError("MR Raw index changed")
    return sequence, payload, body


def _verified_command(site, root, item, *, include_raw=False, allow_raw_only=False, allow_retired=False):
    """Reconcile terminal command evidence with pinned Raw and any persisted Facts."""
    ac = item.operation == "AC_MESH_LINK"
    switch = item.operation == "MR_MESH_SWITCH_HISTORY"
    channel_busy = item.operation == "MR_CHANNEL_BUSY"
    radio_statistics = item.operation == "MR_RADIO_STATISTICS"
    if item.operation not in {"MR_MESH_LINK", "AC_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS"}:
        raise ValueError("invalid Mesh-Link operation")
    from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import mr_command_contract
    if ac:
        domain_name,kind,wire_command,parser = "ac_mesh_link","ac-mesh-link-v9",C08_MESH_V9,None
    elif channel_busy or radio_statistics:
        domain_name = item.operation.lower()
    else:
        domain_name,kind,wire_command,parser = mr_command_contract(item.operation)
    raw_only = allow_raw_only and item.outcome == "RAW_ONLY"
    if raw_only and item.fact_count is not None:
        raise ValueError("RAW_ONLY command cannot claim a fact count")
    task = read_collection_task(site, item.task_id)
    if task is None or (task.session_id,task.operation,task.state,task.outcome,task.fact_count,task.completed_at_ns) != (
        item.session_id,item.operation,"RAW_ONLY" if raw_only else "COMPLETED","RAW_ONLY" if raw_only else "OBSERVED",item.fact_count,item.observed_at_ns):
        raise ValueError("MR terminal Tasks mismatch")
    with ExitStack() as held:
        sequence, payload, body = _read_pinned_command_pair(
            site, root, item, held, domain_name=domain_name, max_raw=MAX_AC_MESH_RAW if ac else MAX_MR_MESH_RAW,
        )
        fields=json.loads(body)
        target=fields.get("target",{})
        if type(target) is not dict or type(target.get("source")) is not dict:
            raise ValueError("MR original receipt target malformed")
        radio = None
        if channel_busy or radio_statistics:
            command_name = "channelbusy" if channel_busy else "statistics"
            radio_match = re.fullmatch(rf"display ar5drv ([123]) {command_name}", fields.get("command", ""))
            if radio_match is None:
                raise ValueError("MR Raw receipt radio binding is invalid")
            radio = int(radio_match[1])
            if radio_statistics:
                from netconsole.repositories.v2_mr_runtime_dispatch_origins import require_mr_radio_statistics_dispatch_radio
                require_mr_radio_statistics_dispatch_radio(site, item.task_id, radio)
            domain_name, kind, wire_command, parser = mr_command_contract(item.operation, radio)
        source=target["source"]
        target_field = "ac_id" if ac else "device_id"
        expected={"kind":kind,"schema":1,"target": {
            "site_id":item.site_id,target_field:item.device_id,"address_id":item.address_id,"role":item.role,
            "source":{"source_id":item.source_id,"generation_id":item.generation_id,
                      "local_device_id":require_id(source.get("local_device_id"))}},
            "address":fields.get("address"),"task_id":item.task_id,"session_id":item.session_id,
            "sequence":sequence,"command":wire_command,"received_ns":item.observed_at_ns,
            "size":len(payload),"raw_sha256":sha256(payload).hexdigest()}
        from ipaddress import ip_address
        if str(ip_address(expected["address"]))!=expected["address"] or body!=json.dumps(expected,sort_keys=True,separators=(",",":")).encode("ascii") or sha256(body).hexdigest()!=item.raw_receipt_sha256:
            raise ValueError("MR original receipt scope differs")
        target_cls = IntegerAcMeshTarget if ac else IntegerMrMeshTarget
        target_identity = target_cls(item.site_id, SourceDeviceKey(item.source_id,item.generation_id,source["local_device_id"]),
                                     item.device_id,item.address_id,item.role)
        with site.transaction_guard():
            if ac:
                address, exact = read_exact_ac_mesh_task(
                    site, target_identity, item.task_id, item.session_id, allow_closed_address=True,
                )
                if address != expected["address"]:
                    raise ValueError("AC Mesh-Link Raw address differs from its registered address")
            else:
                _, exact = read_exact_mr_mesh_task(site, target_identity, item.task_id, item.session_id,
                                                  operation=item.operation, allow_retired=allow_retired or raw_only)
            if exact != task:
                raise ValueError("Mesh-Link exact admission changed")
        if raw_only:
            command={"task_id":encode_id(item.task_id),"session_id":encode_id(item.session_id),
                     "received_ns":str(item.observed_at_ns),"source_id":encode_id(item.source_id),
                     "generation_id":encode_id(item.generation_id),"observed_address":expected["address"],
                     **_observation_evidence(item,payload,body,original_receipt=body,origin="NATIVE_CAPTURE"),
                     "observation_semantics":"RAW_ONLY_UNPARSED","observations":[],
                     **({"radio": radio} if radio_statistics else {})}
            return (command,payload,body) if include_raw else command
        located = ()
        if ac:
            projection = SimpleNamespace(slot=SimpleNamespace(session_id=item.session_id,sequence=sequence,target=target_identity),
                                         receipt_sha256=item.raw_receipt_sha256)
            rows=ac_rows(projection,payload,item.observed_at_ns)
        elif channel_busy:
            from netconsole.repositories.v2_persistent_mr_channel_busy import read_channel_busy_observations
            parsed = parser(payload, radio=radio)
            rows = tuple((item.session_id, sequence, ordinal, item.device_id, item.address_id, item.source_id,
                          item.generation_id, item.observed_at_ns, row.radio, row.row_index, row.device_time,
                          row.ctl_busy, row.tx_busy, row.rx_busy, row.ext_busy, row.ctl_channel, row.channel_band,
                          row.bandwidth_mhz, row.record_interval_seconds, item.raw_receipt_sha256)
                         for ordinal, row in enumerate(parsed, 1))
        else:
            located = locate_native_mr_mesh_rows(payload) if item.operation == "MR_MESH_LINK" else ()
            rows=tuple((item.session_id,sequence,ordinal,item.device_id,item.address_id,item.source_id,item.generation_id,
                        item.observed_at_ns,*record,item.raw_receipt_sha256)
                       for ordinal,record in enumerate(
                           (record for _, record in located) if item.operation == "MR_MESH_LINK"
                           else parser(payload, radio=radio) if radio_statistics else parser(payload), 1))
        if len(rows)!=item.fact_count or not 1<=len(rows)<=256:
            raise ValueError("Mesh-Link original observation count differs")
        with site.transaction_guard():
            if channel_busy:
                read_channel_busy_observations(site, rows)
            else:
                (read_ac_mesh_observations if ac else read_mr_mesh_observations)(site,rows,**({} if ac else {"operation":item.operation}))
        observations=wire_mesh_observations(item.operation,tuple(row[8:-1] for row in rows),raw_rows=located)
        command={"task_id":encode_id(item.task_id),"session_id":encode_id(item.session_id),
                 "received_ns":str(item.observed_at_ns),"source_id":encode_id(item.source_id),
                 "generation_id":encode_id(item.generation_id),"observed_address":expected["address"],
                 "observations":observations,
                 **_observation_evidence(item,payload,body,original_receipt=body,origin="NATIVE_CAPTURE")}
        if switch:
            command["observation_semantics"]="DEVICE_REPORTED_SWITCH_HISTORY"
        if radio_statistics:
            command["radio"] = radio
            command["observation_semantics"] = "DEVICE_REPORTED_RADIO_COUNTERS"
        return (command,payload,body) if include_raw else command


def wire_mesh_observations(operation,records,*,raw_rows=()):
    if operation=="MR_MESH_SWITCH_HISTORY":
        return [{"ordinal":i,"peer_name":r[0],"peer_mac":r[1],"reported_role":r[2],
                 "reported_reason":r[3],"in_rssi":r[4],"out_rssi":r[5],
                 "reported_switched_at":r[6],"reported_active_time":r[7],
                 "event_at_ns":None,"ap_device_id":None,"ap_identity_state":"UNKNOWN"}
                for i,r in enumerate(records,1)]
    if operation=="AC_MESH_LINK":
        return [{"ordinal":i,"device_clock":r[0],"local_ap_name":r[1],"peer_name":r[2],"peer_mac":r[3],
                 "local_mac":r[4],"reported_link_state":r[5],"rssi":r[6],"rx_packets":encode_id(r[7]) if r[7] else 0,
                 "tx_packets":encode_id(r[8]) if r[8] else 0} for i,r in enumerate(records,1)]
    if operation=="MR_MESH_LINK":
        if tuple(record for _, record in raw_rows) != tuple(records):
            raise ValueError("MR Raw row locators do not reconcile with the verified observations")
        return [{"ordinal":i,"raw_line_number":line,"peer_name":r[0],"peer_mac":r[1],"bssid":r[2],"interface":r[3],
                 "reported_link_state":r[4],"rssi":r[5],"radio_mode":r[6],"reported_online_time":r[7]}
                for i,(line,r) in enumerate(raw_rows,1)]
    if operation=="MR_CHANNEL_BUSY":
        return [{"ordinal":i,"radio":r[0],"row_index":r[1],"device_time":r[2],
                 "ctl_busy":r[3],"tx_busy":r[4],"rx_busy":r[5],"ext_busy":r[6],
                 "ctl_channel":r[7],"channel_band":r[8],"bandwidth_mhz":r[9],
                 "record_interval_seconds":r[10]} for i,r in enumerate(records,1)]
    if operation == "MR_RADIO_STATISTICS":
        return [{"ordinal": index, "radio": radio, "raw_line_number": line, "counter": counter,
                 "component": component, "value": str(value), "unit": "bytes" if counter.endswith("Bytes") else "frames"}
                for index, (radio, line, counter, component, value) in enumerate(records, 1)]
    raise ValueError("invalid Mesh-Link observations operation")


def verified_peer_command(site,root,item,received,*,operation,include_raw=False):
    from netconsole.application.rail_transit.v2_machine_transfer import _verify_imported_mesh_evidence
    with ExitStack() as pins:
        payload,body,records,source=_verify_imported_mesh_evidence(site,root,pins,item,operation=operation,include_observations=True)
    if source["received_ns"]!=received or len(records)!=item.fact_count:
        raise ValueError("peer Mesh-Link original receipt differs from selected observation")
    located = locate_native_mr_mesh_rows(payload) if operation == "MR_MESH_LINK" else ()
    command={"task_id":encode_id(item.task_id),"session_id":encode_id(item.session_id),"received_ns":str(received),
             "terminal_at_ns":str(item.observed_at_ns),"source_id":encode_id(item.source_id),"generation_id":encode_id(item.generation_id),
             "observed_address":source["address"],"observations":wire_mesh_observations(operation,records,raw_rows=located),
             **_observation_evidence(item,payload,body,original_receipt=json.loads(body)["source_receipt"].encode("ascii"),
                                     origin="MACHINE_RETURN")}
    return (command,payload,body) if include_raw else command



def install_runtime_mr_history(app, runtime, *, lease_active):
    from netconsole.backend.v2_native_mesh_latest import install_native_mesh_latest
    install_native_mesh_latest(app,runtime,lease_active=lease_active,verify_command=_verified_command)
    from netconsole.backend.v2_mesh_observation_export import install_mesh_observation_export
    install_mesh_observation_export(app,runtime,lease_active=lease_active)

    @app.get(_PATH + "/archive")
    @app.get(_SWITCH_PATH + "/archive")
    @app.get(_CHANNEL_BUSY_PATH + "/archive")
    @app.get(_RADIO_STATISTICS_PATH + "/archive")
    def archive(request: Request, response: Response, site_id: str, requested_launch_id: str, device_id: str,
                address_id: str, role: str, from_ns: str, before_ns: str, after_ns: str | None = None,
                after_task_id: str | None = None, limit: int = Query(50, ge=1, le=50)):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        operation = {_SWITCH_PATH + "/archive": "MR_MESH_SWITCH_HISTORY",
                     _CHANNEL_BUSY_PATH + "/archive": "MR_CHANNEL_BUSY",
                     _RADIO_STATISTICS_PATH + "/archive": "MR_RADIO_STATISTICS"}.get(request.url.path, "MR_MESH_LINK")
        if (site_id, requested_launch_id) != (str(runtime.enrollment.site_id), runtime.launch_id):
            raise HTTPException(409, "MR archive scope changed", headers=_NO_STORE)
        try:
            keys = [key for key, _ in request.query_params.multi_items()]
            allowed = {"site_id", "requested_launch_id", "device_id", "address_id", "role", "from_ns", "before_ns",
                       "after_ns", "after_task_id", "limit"}
            if len(keys) != len(set(keys)) or set(keys) - allowed:
                raise ValueError("invalid archive query")
            device, address, start, end = map(_history_number, (device_id, address_id, from_ns, before_ns))
            if role not in {"PRIMARY", "BACKUP"} or not 0 < end-start <= 31 * 86400 * 10**9 or (after_ns is None) != (after_task_id is None):
                raise ValueError("invalid archive window")
            after = None if after_ns is None else (_history_number(after_ns), _history_number(after_task_id))
            if after is not None and not start <= after[0] < end:
                raise ValueError("archive cursor outside window")
        except ValueError:
            raise HTTPException(400, "invalid MR archive scope", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        try:
            with runtime.hold_site() as (site, _root, _held), runtime.hold_local_source(site) as identity:
                _require_enrolled_history_target(site, device, address, role)
                page, more = read_native_mesh_history_page(
                    site, operation=operation, device_id=device, address_id=address, role=role,
                    source_id=identity.source_id, generation_id=identity.generation_id, start=start, before=end,
                    after=after, limit=limit, outcome=None,
                )
                items = _archive_items(site, page)
        except PermissionError:
            raise HTTPException(403, "MR archive scope unavailable", headers=_NO_STORE) from None
        except (ValueError, TypeError, LookupError, OSError, RuntimeError, DatabaseError):
            raise HTTPException(503, "MR archive index unavailable", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)
        cursor = None if not more else {key: items[-1][key] for key in ("observed_at_ns", "task_id")}
        return {"site_id": site_id, "launch_id": requested_launch_id, "device_id": device_id, "address_id": address_id,
                "role": role, "from_ns": from_ns, "before_ns": before_ns, "operation": operation,
                "evidence": "NATIVE_LOCAL_SOURCE_TASKS_INDEXED", "items": items, "next_cursor": cursor}

    @app.get(_PATH)
    @app.get(_AC_PATH)
    @app.get(_SWITCH_PATH)
    @app.get(_CHANNEL_BUSY_PATH)
    @app.get(_RADIO_STATISTICS_PATH)
    def history(request:Request,response:Response,site_id:str,requested_launch_id:str,device_id:str,address_id:str,
                role:str,from_ns:str,before_ns:str,after_ns:str|None=None,after_task_id:str|None=None,
                limit:int=Query(4,ge=1,le=8),outcome:str="OBSERVED"):
        operation = {_AC_PATH:"AC_MESH_LINK",_SWITCH_PATH:"MR_MESH_SWITCH_HISTORY",
                     _CHANNEL_BUSY_PATH:"MR_CHANNEL_BUSY", _RADIO_STATISTICS_PATH:"MR_RADIO_STATISTICS"}.get(request.url.path,"MR_MESH_LINK")
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(runtime.enrollment.site_id),runtime.launch_id):
            raise HTTPException(409,"MR history scope changed",headers=_NO_STORE)
        try:
            keys=[k for k,_ in request.query_params.multi_items()]
            if len(keys)!=len(set(keys)) or set(keys)-{"site_id","requested_launch_id","device_id","address_id","role","from_ns","before_ns","after_ns","after_task_id","limit","outcome"}:
                raise ValueError("invalid keys")
            if ("outcome" in keys and operation not in {"MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS"}) or outcome not in {"OBSERVED","RAW_ONLY"}:
                raise ValueError("invalid keys")
            device,address,start,end=map(_history_number,(device_id,address_id,from_ns,before_ns))
            if role not in {"PRIMARY","BACKUP"} or not 0<end-start<=31*86400*10**9 or (after_ns is None)!=(after_task_id is None):
                raise ValueError("invalid range")
            after=None if after_ns is None else (_history_number(after_ns),_history_number(after_task_id))
        except ValueError:
            raise HTTPException(400,"invalid MR history scope",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        try:
            with runtime.hold_site() as (site,root,_held), runtime.hold_local_source(site) as identity:
                _require_enrolled_history_target(site,device,address,role)
                page,more=read_native_mesh_history_page(site,operation=operation,device_id=device,address_id=address,role=role,
                    source_id=identity.source_id,generation_id=identity.generation_id,start=start,before=end,after=after,limit=limit,outcome=outcome)
                items = [_verified_command(site, root, item, allow_raw_only=outcome == "RAW_ONLY", allow_retired=True)
                         for item in page]
        except PermissionError:
            raise HTTPException(403,"MR history scope or native evidence unavailable",headers=_NO_STORE) from None
        except (ValueError,TypeError,LookupError,OSError,RuntimeError,DatabaseError):
            raise HTTPException(503,"MR history evidence unavailable",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        return {"site_id":encode_id(runtime.enrollment.site_id),"launch_id":runtime.launch_id,"device_id":encode_id(device),
                "address_id":encode_id(address),"role":role,"from_ns":from_ns,"before_ns":before_ns,
                "operation":operation,"evidence":"NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED" if outcome=="RAW_ONLY" else "NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED","items":items,"has_more":more,
                "next_cursor":None if not more else {"received_ns":items[-1]["received_ns"],"task_id":items[-1]["task_id"]}}

    @app.get(_PATH+"/{task_id}/result")
    @app.get(_AC_PATH+"/{task_id}/result")
    @app.get(_SWITCH_PATH+"/{task_id}/result")
    @app.get(_PATH+"/{task_id}/result/raw")
    @app.get(_AC_PATH+"/{task_id}/result/raw")
    @app.get(_SWITCH_PATH+"/{task_id}/result/raw")
    @app.get(_CHANNEL_BUSY_PATH+"/{task_id}/result")
    @app.get(_CHANNEL_BUSY_PATH+"/{task_id}/result/raw")
    @app.get(_RADIO_STATISTICS_PATH + "/{task_id}/result")
    @app.get(_RADIO_STATISTICS_PATH + "/{task_id}/result/raw")
    def exact_mesh_result(request:Request,response:Response,task_id:str,site_id:str,requested_launch_id:str,
                          device_id:str,address_id:str,role:str,session_id:str,receipt_sha256:str):
        """Read exactly the native batch's selected durable command, not the first history page."""
        response.headers.update(_NO_STORE)
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(runtime.enrollment.site_id),runtime.launch_id):
            raise HTTPException(409,"Mesh-Link result scope changed",headers=_NO_STORE)
        operation=("AC_MESH_LINK" if request.url.path.startswith(_AC_PATH+"/") else
                   "MR_MESH_SWITCH_HISTORY" if request.url.path.startswith(_SWITCH_PATH+"/") else
                   "MR_CHANNEL_BUSY" if request.url.path.startswith(_CHANNEL_BUSY_PATH+"/") else
                   "MR_RADIO_STATISTICS" if request.url.path.startswith(_RADIO_STATISTICS_PATH + "/") else "MR_MESH_LINK")
        try:
            if(sorted(k for k,_ in request.query_params.multi_items())!=
                    ["address_id","device_id","receipt_sha256","requested_launch_id","role","session_id","site_id"]
                    or role not in {"PRIMARY","BACKUP"} or re.fullmatch(r"[a-f0-9]{64}",receipt_sha256) is None
                    or any(re.fullmatch(r"[1-9][0-9]{0,18}",v) is None for v in (task_id,device_id,address_id,session_id))):
                raise ValueError()
            task,device,address,session=map(lambda v:require_id(int(v)),(task_id,device_id,address_id,session_id))
        except ValueError:
            raise HTTPException(400,"invalid exact Mesh-Link result scope",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
        try:
            with runtime.hold_site() as (site,root,_held),runtime.hold_local_source(site) as identity:
                _require_enrolled_history_target(site,device,address,role)
                item=read_collection_history_task(site,task)
                if item is None or (item.operation,item.device_id,item.address_id,item.role,item.source_id,
                    item.generation_id,item.session_id,item.raw_receipt_sha256)!=(
                    operation,device,address,role,identity.source_id,identity.generation_id,session,receipt_sha256
                ) or item.outcome not in {"OBSERVED","RAW_ONLY"}:
                    raise PermissionError("exact native Mesh-Link result differs")
                command, payload, raw_receipt = _verified_command(
                    site, root, item, allow_raw_only=True, include_raw=True, allow_retired=True,
                )
        except PermissionError:
            raise HTTPException(403,"exact Mesh-Link result scope unavailable",headers=_NO_STORE) from None
        except (ValueError,TypeError,LookupError,OSError,RuntimeError,DatabaseError,KeyError):
            raise HTTPException(503,"exact Mesh-Link result evidence unavailable",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        if request.url.path.endswith("/result/raw"):
            return Response(payload,media_type="application/octet-stream",headers={**_NO_STORE,
                "X-NetConsole-Raw-Receipt-SHA256":sha256(raw_receipt).hexdigest(),
                "X-NetConsole-Raw-Payload-SHA256":sha256(payload).hexdigest()})
        return {"site_id":encode_id(runtime.enrollment.site_id),"launch_id":runtime.launch_id,
                "device_id":encode_id(device),"address_id":encode_id(address),"role":role,"operation":operation,
                "outcome":item.outcome,"fact_count":item.fact_count,
                "evidence":"NATIVE_LOCAL_SOURCE_TASKS_RAW_ONLY_RECONCILED" if item.outcome=="RAW_ONLY" else "NATIVE_LOCAL_SOURCE_TASKS_RAW_FACTS_RECONCILED",
                "command":command}

    @app.get(_SWITCH_PATH+"/{task_id}/raw")
    @app.get(_CHANNEL_BUSY_PATH+"/{task_id}/raw")
    def switch_history_raw(request:Request,task_id:str,site_id:str,requested_launch_id:str,
                           device_id:str,address_id:str,role:str):
        if getattr(request.state,"desktop_session_authenticated",False) is not True:
            raise HTTPException(401,"desktop session required",headers=_NO_STORE)
        if (site_id,requested_launch_id)!=(str(runtime.enrollment.site_id),runtime.launch_id):
            raise HTTPException(409,"MR history scope changed",headers=_NO_STORE)
        try:
            if sorted(k for k,_ in request.query_params.multi_items())!=["address_id","device_id","requested_launch_id","role","site_id"] or role not in {"PRIMARY","BACKUP"}:
                raise ValueError()
            if any(re.fullmatch(r"[1-9][0-9]{0,18}",v) is None for v in (task_id,device_id,address_id)):
                raise ValueError()
            task,device,address=map(lambda v:require_id(int(v)),(task_id,device_id,address_id))
        except ValueError:
            raise HTTPException(400,"invalid MR history Raw scope",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
        try:
            with runtime.hold_site() as (site,root,_held),runtime.hold_local_source(site) as identity:
                _require_enrolled_history_target(site,device,address,role)
                item=read_collection_history_task(site,task)
                operation = "MR_CHANNEL_BUSY" if request.url.path.startswith(_CHANNEL_BUSY_PATH+"/") else "MR_MESH_SWITCH_HISTORY"
                if item is None or (item.operation,item.device_id,item.address_id,item.role,item.source_id,item.generation_id)!=(
                        operation,device,address,role,identity.source_id,identity.generation_id) or item.outcome not in {"OBSERVED","RAW_ONLY"}:
                    raise PermissionError("exact native switch-history scope required")
                _, payload, receipt = _verified_command(
                    site, root, item, include_raw=True, allow_raw_only=True, allow_retired=True,
                )
        except PermissionError:
            raise HTTPException(403,"MR history Raw scope unavailable",headers=_NO_STORE) from None
        except (ValueError,TypeError,LookupError,OSError,RuntimeError,DatabaseError):
            raise HTTPException(503,"MR history Raw evidence unavailable",headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(503,"persistent V2 lease ended",headers=_NO_STORE)
        return Response(payload,media_type="application/octet-stream",headers={
            **_NO_STORE,"X-NetConsole-Raw-Payload-SHA256":sha256(payload).hexdigest(),
            "X-NetConsole-Raw-Receipt-SHA256":sha256(receipt).hexdigest()})
