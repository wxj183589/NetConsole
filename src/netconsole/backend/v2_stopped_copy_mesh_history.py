"""Manifest-bound, read-only copies of original MR/AC command observations."""
from contextlib import closing
import re
from sqlite3 import DatabaseError

from fastapi import HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import mr_command_contract
from netconsole.backend.v2_product_runtime_mr_history import (
    C08_MESH_V9, MAX_AC_MESH_RAW, MAX_MR_MESH_RAW, _reconcile_mesh_command_payload,
)
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_site_copy_read import _StoppedCopyReadLease
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionHistoryItem, _verify_collection_schema, read_collection_raw_evidence, read_collection_task,
)

_PATH = "/api/v2/integer/history-index/copied-mesh-observations"
_NO_STORE = {"Cache-Control": "no-store"}
_EVIDENCE = "MANIFEST_BOUND_COPIED_NATIVE_TASKS_RAW_FACTS_RECONCILED"


def _verified_copied_command(site, item):
    # Only called with the actual manifest-pinned read-only copy lease. The
    # original NTFS file IDs do not carry over to the copied files.
    if type(site) is not _StoppedCopyReadLease or not site.active():
        raise PermissionError("verified active stopped-copy lease required")
    ac = item.operation == "AC_MESH_LINK"
    if item.operation not in {"MR_MESH_LINK", "AC_MESH_LINK"}:
        raise ValueError("unsupported copied command observation")
    if ac:
        domain, kind, wire_command, parser = "ac_mesh_link", "ac-mesh-link-v9", C08_MESH_V9, None
    else:
        domain, kind, wire_command, parser = mr_command_contract(item.operation)
    match = re.fullmatch(rf"{domain}/session-([1-9][0-9]*)/([1-9][0-9]*)\.raw", item.raw_locator or "")
    if match is None or int(match[1]) != item.session_id or item.outcome != "OBSERVED":
        raise ValueError("copied original command locator differs")
    sequence = require_id(int(match[2]))
    task = read_collection_task(site, item.task_id)
    if task is None or (task.session_id, task.operation, task.state, task.outcome, task.fact_count, task.completed_at_ns) != (
        item.session_id, item.operation, "COMPLETED", "OBSERVED", item.fact_count, item.observed_at_ns,
    ):
        raise ValueError("copied command terminal Tasks differ")
    indexed, payload, receipt = read_collection_raw_evidence(site, item.task_id)
    if indexed != item or len(payload) > (MAX_AC_MESH_RAW if ac else MAX_MR_MESH_RAW) or len(receipt) > 4096:
        raise ValueError("copied command Raw evidence differs")

    def verify_admission(target, expected_task, observed_address):
        # Reconcile historical source generation, not a fabricated current
        # local collector profile. The preserved source binding must be exact.
        key = target.source
        with closing(site._open("static")) as db:
            rows = db.execute(
                "SELECT a.address FROM devices d JOIN management_addresses a USING(device_id) "
                "JOIN source_device_bindings b USING(device_id) "
                "JOIN source_generations g ON g.source_id=b.source_id AND g.generation_id=b.generation_id "
                "WHERE d.device_id=? AND d.kind=? AND a.address_id=? AND a.role=? "
                "AND b.source_id=? AND b.generation_id=? AND b.local_device_id=? LIMIT 2",
                (item.device_id, "ac" if ac else "mr", item.address_id, item.role,
                 key.source_id, key.generation_id, key.local_device_id),
            ).fetchall()
        if rows != [(observed_address,)]:
            raise ValueError("copied command Static source/address binding differs")
        with closing(site._open("tasks")) as db:
            _verify_collection_schema(db, "tasks")
            rows = db.execute(
                "SELECT c.session_id,c.operation,c.source_id,c.generation_id,c.device_id,c.address_id,c.role,"
                "c.completed_at_ns,c.outcome,c.fact_count,c.raw_receipt_sha256,c.raw_file_id,c.receipt_file_id,c.raw_locator,"
                "t.state,s.source_id,s.generation_id FROM collection_admissions c JOIN tasks t USING(task_id) "
                "JOIN sessions s ON s.session_id=c.session_id AND s.task_id=c.task_id WHERE c.task_id=? LIMIT 2",
                (item.task_id,),
            ).fetchall()
        if rows != [(
            item.session_id,item.operation,item.source_id,item.generation_id,item.device_id,item.address_id,item.role,
            item.observed_at_ns,item.outcome,item.fact_count,item.raw_receipt_sha256,item.raw_file_id,item.receipt_file_id,
            item.raw_locator,"COMPLETED",item.source_id,item.generation_id,
        )] or read_collection_task(site,item.task_id)!=expected_task:
            raise ValueError("copied command historical admission evidence differs")

    return _reconcile_mesh_command_payload(site,item,payload,receipt,task,sequence,kind,wire_command,parser,
        verify_admission=verify_admission,origin="COPIED_NATIVE_CAPTURE")


class CopyMeshCursorInvalid(ValueError):
    pass


def _page(site, operation, device, address, role, start, before, after, limit):
    scope=(site.site_id,operation,device,address,role,start,before)
    # Peer-return wrappers have independent provenance and are deliberately not
    # represented as original native command observations from the copy.
    where=("site_id=? AND operation=? AND device_id=? AND address_id=? AND role=? "
           "AND observed_at_ns>=? AND observed_at_ns<? AND outcome='OBSERVED' "
           "AND COALESCE(raw_locator,'') NOT LIKE 'machine-transfer/%'")
    with closing(site._open("history")) as db:
        _verify_collection_schema(db,"history")
        budget=1000
        def progress():
            nonlocal budget
            budget-=1
            return int(budget<=0 or not site.active())
        db.set_progress_handler(progress,1000)
        if after is not None:
            if db.execute("SELECT task_id FROM collection_history_index WHERE "+where+
                          " AND (observed_at_ns,task_id)=(?,?) LIMIT 2",(*scope,*after)).fetchall()!=[(after[1],)]:
                raise CopyMeshCursorInvalid("copied Mesh cursor outside selected range")
            where+=" AND (observed_at_ns,task_id)>(?,?)"
            scope+=after
        rows=db.execute(
            "SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,"
            "observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator "
            "FROM collection_history_index WHERE "+where+" ORDER BY observed_at_ns,task_id LIMIT ?",(*scope,limit+1),
        ).fetchall()
    return tuple(CollectionHistoryItem(*row) for row in rows[:limit]),len(rows)>limit


def install_stopped_copy_mesh_history(app,site,launch_id,manifest_sha256,scope):
    @app.get(_PATH)
    def history(request:Request,response:Response,site_id:str,requested_launch_id:str,
                operation:str,device_id:str,address_id:str,role:str,from_ns:str,before_ns:str,
                after_ns:str|None=None,after_task_id:str|None=None,limit:int=Query(4,ge=1,le=4)):
        scope(site_id,response)
        if requested_launch_id!=launch_id:
            raise HTTPException(409,"stopped-copy Mesh history scope changed",headers=_NO_STORE)
        def number(value):
            if not isinstance(value,str) or re.fullmatch(r"[1-9][0-9]{0,18}",value) is None:
                raise ValueError("invalid integer scope")
            return require_id(int(value))
        try:
            keys=[key for key,_ in request.query_params.multi_items()]
            if len(keys)!=len(set(keys)) or set(keys)-{"site_id","requested_launch_id","operation","device_id","address_id",
                    "role","from_ns","before_ns","after_ns","after_task_id","limit"}:
                raise ValueError("invalid copied Mesh query")
            device,address,start,end=map(number,(device_id,address_id,from_ns,before_ns))
            if (operation not in {"MR_MESH_LINK","AC_MESH_LINK"} or role not in {"PRIMARY","BACKUP"}
                    or not 0<end-start<=31*86400*10**9 or (after_ns is None)!=(after_task_id is None)):
                raise ValueError("invalid copied Mesh scope")
            after=None if after_ns is None else (number(after_ns),number(after_task_id))
        except (ValueError,TypeError):
            raise HTTPException(400,"invalid copied Mesh scope",headers=_NO_STORE) from None
        try:
            with site.transaction_guard():
                _require_enrolled_history_target(site,device,address,role)
                with closing(site._open("static")) as db:
                    if db.execute("SELECT kind FROM devices WHERE device_id=?",(device,)).fetchone()!=(
                        "ac" if operation=="AC_MESH_LINK" else "mr",
                    ):
                        raise PermissionError("copied Mesh operation does not match target kind")
                page,more=_page(site,operation,device,address,role,start,end,after,limit)
                items=[_verified_copied_command(site,item) for item in page]
        except CopyMeshCursorInvalid:
            raise HTTPException(400,"invalid copied Mesh cursor",headers=_NO_STORE) from None
        except PermissionError:
            raise HTTPException(403 if site.active() else 503,"copied Mesh scope unavailable",headers=_NO_STORE) from None
        except (ValueError,TypeError,LookupError,OSError,RuntimeError,DatabaseError):
            raise HTTPException(503,"copied Mesh evidence unavailable",headers=_NO_STORE) from None
        return {"site_id":encode_id(site.site_id),"launch_id":launch_id,"device_id":encode_id(device),
                "address_id":encode_id(address),"role":role,"from_ns":from_ns,"before_ns":before_ns,
                "operation":operation,"manifest_sha256":manifest_sha256,"evidence":_EVIDENCE,
                "coverage":"COPIED_NATIVE_OBSERVED_COMMANDS_ONLY","items":items,"has_more":more,
                "next_cursor":None if not more else {"received_ns":items[-1]["received_ns"],"task_id":items[-1]["task_id"]}}
