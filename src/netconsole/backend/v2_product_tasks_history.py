"""Read-only persisted task history for the normal enrolled product."""
from contextlib import contextmanager
from sqlite3 import DatabaseError
from hashlib import sha256
import re

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_collection_tasks import read_persisted_task_page, read_exact_persisted_task_raw, read_collection_task, read_collection_history_task

_NO_STORE = {"Cache-Control": "no-store"}


def install_persisted_task_history(app: FastAPI, site, launch_id: str, runtime, *, stopped_copy=False):
    if runtime is None and not stopped_copy:
        return
    if stopped_copy:
        from netconsole.repositories.v2_integer_site_copy_read import _StoppedCopyReadLease
        if runtime is not None or type(site) is not _StoppedCopyReadLease:
            raise ValueError("manifest-bound stopped-copy Tasks lease required")

    @contextmanager
    def read_owner():
        if stopped_copy:
            # Count the whole logical read before shutdown releases the
            # independently verified manifest pins.
            with site.transaction_guard():
                yield site
        else:
            with runtime.hold_site() as (owned, _, __):
                yield owned

    @app.get("/api/v2/integer/tasks/history")
    def task_history(request: Request, response: Response, site_id: str, requested_launch_id: str,
                     operation: str | None = None, state: str | None = None,
                     before_session_id: str | None = None, limit: int = 50,
                     time_kind: str | None = None, from_at: str | None = None, before_at: str | None = None,
                     device_id: str | None = None, address_id: str | None = None, role: str | None = None):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id) or not site.active():
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) - {
            "site_id", "requested_launch_id", "operation", "state", "before_session_id", "limit",
            "time_kind", "from_at", "before_at", "device_id", "address_id", "role",
        }:
            raise HTTPException(400, "invalid task history query", headers=_NO_STORE)
        try:
            cursor = None if before_session_id is None else int(before_session_id)
            if cursor is not None and str(cursor) != before_session_id:
                raise ValueError("noncanonical cursor")
            def exact_id(value):
                if value is None:
                    return None
                if not re.fullmatch(r"[1-9][0-9]{0,18}",value):
                    raise ValueError("invalid target identity")
                return require_id(int(value))
            target_device,target_address=exact_id(device_id),exact_id(address_id)
            with read_owner() as owned:
                rows, next_cursor, unknown_time_count = read_persisted_task_page(
                    owned, operation=operation, state=state, before_session_id=cursor, limit=limit,
                    time_kind=time_kind, from_at=from_at, before_at=before_at,
                    device_id=target_device,address_id=target_address,target_role=role,
                )
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError):
            raise HTTPException(409, "persisted Tasks unavailable or invalid scope", headers=_NO_STORE) from None
        if not site.active():
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
        for row in rows:
            for name in ("task_id", "session_id", "device_id", "address_id", "admitted_at_ns", "completed_at_ns"):
                if row[name] is not None:
                    row[name] = encode_id(row[name])
        return {"site_id": site_id, "launch_id": launch_id, "items": rows, "unknown_time_count": unknown_time_count,
                "next_cursor": None if next_cursor is None else encode_id(next_cursor),
                **({"evidence":"MANIFEST_BOUND_TASK_HISTORY"} if stopped_copy else {})}

    if not stopped_copy:
        @app.get("/api/v2/integer/tasks/history/{task_id}/switch-lldp-neighbors")
        @app.get("/api/v2/integer/tasks/history/{task_id}/switch-port-facts")
        def switch_task_history(request: Request, response: Response, task_id: str, site_id: str,
                                   requested_launch_id: str, session_id: str, receipt_sha256: str):
            response.headers.update(_NO_STORE)
            if getattr(request.state,"desktop_session_authenticated",False) is not True:
                raise HTTPException(401,"desktop session required",headers=_NO_STORE)
            if (site_id,requested_launch_id)!=(str(site.site_id),launch_id) or not site.active():
                raise HTTPException(409,"selected site/runtime changed",headers=_NO_STORE)
            if sorted(key for key,_ in request.query_params.multi_items())!=["receipt_sha256","requested_launch_id","session_id","site_id"]:
                raise HTTPException(400,"invalid exact switch history query",headers=_NO_STORE)
            try:
                if not all(re.fullmatch(r"[1-9][0-9]{0,18}",value) for value in (task_id,session_id)) or not re.fullmatch(r"[a-f0-9]{64}",receipt_sha256):
                    raise ValueError
                task,session=require_id(int(task_id)),require_id(int(session_id))
            except ValueError:
                raise HTTPException(400,"invalid exact switch history identity",headers=_NO_STORE) from None
            try:
                from netconsole.backend.v2_product_switch_port_history import read_exact_switch_port_history, read_exact_switch_lldp_history
                reader=read_exact_switch_lldp_history if request.url.path.endswith("/switch-lldp-neighbors") else read_exact_switch_port_history
                result=reader(runtime,task,session,receipt_sha256)
            except LookupError:
                raise HTTPException(404,"persisted switch observation not found",headers=_NO_STORE) from None
            except (OSError,ValueError,TypeError,RuntimeError,DatabaseError):
                raise HTTPException(409,"persisted switch observation cannot be verified",headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(409,"selected site/runtime changed",headers=_NO_STORE)
            return {"site_id":site_id,"launch_id":launch_id,**result}

        @app.get("/api/v2/integer/tasks/history/{task_id}/raw")
        def task_raw(request: Request, task_id: str, site_id: str, requested_launch_id: str,
                     session_id: str, receipt_sha256: str):
            if getattr(request.state,"desktop_session_authenticated",False) is not True:
                raise HTTPException(401,"desktop session required",headers=_NO_STORE)
            if (site_id,requested_launch_id)!=(str(site.site_id),launch_id) or not site.active():
                raise HTTPException(409,"selected site/runtime changed",headers=_NO_STORE)
            if sorted(key for key,_ in request.query_params.multi_items())!=["receipt_sha256","requested_launch_id","session_id","site_id"]:
                raise HTTPException(400,"invalid exact task Raw query",headers=_NO_STORE)
            try:
                if not all(re.fullmatch(r"[1-9][0-9]{0,18}",value) for value in (task_id,session_id)) or not re.fullmatch(r"[a-f0-9]{64}",receipt_sha256):
                    raise ValueError
                task,session=require_id(int(task_id)),require_id(int(session_id))
            except ValueError:
                raise HTTPException(400,"invalid exact task Raw identity",headers=_NO_STORE) from None
            try:
                with read_owner() as owned:
                    selected=read_collection_history_task(owned,task)
                    if selected is None:
                        raise LookupError("persisted task not indexed")
                    if (selected.site_id,selected.task_id,selected.session_id,selected.raw_receipt_sha256)!=(site.site_id,task,session,receipt_sha256):
                        raise ValueError("exact persisted task identity differs")
                    status=read_collection_task(owned,task)
                    if selected.operation!="SYSLOG":
                        evidence,payload=read_exact_persisted_task_raw(owned,task,session,receipt_sha256)
                if selected.operation=="SYSLOG":
                    # Syslog helper owns its independent allocation, close and
                    # segment proof leases. No generic read fallback.
                    from netconsole.backend.v2_product_runtime_syslog_history import read_enrolled_syslog_task_raw
                    result=read_enrolled_syslog_task_raw(runtime,task)
                    if result is None:
                        raise LookupError("persisted Syslog task evidence not found")
                    evidence,payload=result
                expected_state={"OBSERVED":"COMPLETED","RAW_ONLY":"RAW_ONLY","FAILED":"FAILED","CANCELLED":"CANCELLED"}.get(evidence.outcome)
                if (evidence!=selected or expected_state is None or status is None or
                    (status.task_id,status.session_id,status.operation,status.state,status.outcome,status.fact_count,status.completed_at_ns)
                    !=(task,session,evidence.operation,expected_state,evidence.outcome,evidence.fact_count,evidence.observed_at_ns)):
                    raise ValueError("exact committed Tasks/History Raw binding differs")
            except LookupError:
                raise HTTPException(404,"persisted task Raw evidence not found",headers=_NO_STORE) from None
            except (OSError,ValueError,TypeError,RuntimeError,DatabaseError):
                raise HTTPException(409,"persisted task Raw evidence unavailable or invalid scope",headers=_NO_STORE) from None
            if not site.active():
                raise HTTPException(409,"selected site/runtime changed",headers=_NO_STORE)
            return Response(payload,media_type="application/octet-stream",headers={**_NO_STORE,
                "X-NetConsole-Raw-Receipt-SHA256":receipt_sha256,"X-NetConsole-Raw-Payload-SHA256":sha256(payload).hexdigest()})
