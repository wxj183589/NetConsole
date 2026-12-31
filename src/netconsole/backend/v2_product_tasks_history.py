"""Persisted task summaries for the enrolled product and its closed read-only fallback."""
from contextlib import ExitStack, nullcontext
from dataclasses import asdict
from hashlib import sha256
import re
from sqlite3 import DatabaseError

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_parent_child_journal import read_parent_batch_progress
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_closed_collection_raw,
    read_collection_history_task,
    read_collection_task,
    read_collection_task_summary,
    read_exact_persisted_task_raw,
    read_persisted_task_page,
)

_NO_STORE = {"Cache-Control": "no-store"}
_TASK_RAW_MAX_BYTES = 4 * 1024 * 1024
_TASK_RECEIPT_MAX_BYTES = 4096


def _verify_task_raw_file_identity(root, site, item, payload):
    """Re-read the exact indexed Raw pair under native file-identity pins."""
    raw_root = site.directory / "raw"
    raw_path = raw_root / item.raw_locator
    receipt_path = raw_path.with_suffix(".receipt")
    with ExitStack() as held:
        folders = []
        folder = raw_path.parent
        while folder != raw_root:
            folders.append(folder)
            folder = folder.parent
        for folder in reversed(folders):
            _pin_raw_object(root, folder, held, directory=True)
        raw_handle, raw_file_id = _pin_raw_object(root, raw_path, held)
        receipt_handle, receipt_file_id = _pin_raw_object(root, receipt_path, held)
        if (raw_file_id, receipt_file_id) != (item.raw_file_id, item.receipt_file_id):
            raise PermissionError("persisted task Raw file identity changed")
        raw_length = root.api.snapshot_length(raw_handle, _TASK_RAW_MAX_BYTES)
        receipt_length = root.api.snapshot_length(receipt_handle, _TASK_RECEIPT_MAX_BYTES)
        pinned_payload = root.api.read_snapshot(raw_handle, raw_length)
        receipt = root.api.read_snapshot(receipt_handle, receipt_length)
    if pinned_payload != payload or sha256(receipt).hexdigest() != item.raw_receipt_sha256:
        raise PermissionError("persisted task Raw pair differs from its committed receipt")


def install_closed_task_summaries(app: FastAPI, site, launch_id: str):
    """Register summary reads for the existing closed lease."""
    _install_task_summary_page(app, site, launch_id, runtime=None)
    _install_task_raw(app, site, launch_id, runtime=None)


def _install_task_summary_page(app: FastAPI, site, launch_id: str, runtime):
    @app.get("/api/v2/integer/tasks/history/{task_id}/fit-ap-subjects")
    def task_fit_ap_subjects(request: Request, task_id: str, site_id: str, requested_launch_id: str,
                             session_id: str, receipt_sha256: str, entity_kind: str,
                             fit_ap_id: str, ac_id: str, after_ordinal: int = 0, limit: int = 100):
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id) or not site.active():
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if (len(keys) != len(set(keys)) or set(keys) - {"site_id", "requested_launch_id", "session_id",
                "receipt_sha256", "entity_kind", "fit_ap_id", "ac_id", "after_ordinal", "limit"}):
            raise HTTPException(400, "invalid typed subject query", headers=_NO_STORE)
        try:
            if (entity_kind != "FIT_AP" or not 1 <= limit <= 100 or after_ordinal < 0
                    or not re.fullmatch(r"[a-f0-9]{64}", receipt_sha256)
                    or any(re.fullmatch(r"[1-9][0-9]{0,18}", value) is None
                           for value in (task_id, session_id, fit_ap_id, ac_id))):
                raise ValueError("exact typed AP subject selection required")
            task, session, ap, ac = map(lambda value: require_id(int(value)), (task_id, session_id, fit_ap_id, ac_id))
            from netconsole.repositories.v2_persistent_fit_ap_subjects import read_history_subjects

            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, root, _):
                item, payload = read_exact_persisted_task_raw(owned, task, session, receipt_sha256)
                if runtime is not None:
                    _verify_task_raw_file_identity(root, owned, item, payload)
                subjects = read_history_subjects(owned, task_id=task, session_id=session)
                chosen = [subject for subject in subjects if (subject.fit_ap_id, subject.ac_id) == (ap, ac)]
                if not chosen or len({subject.observation_kind for subject in chosen}) != 1:
                    raise ValueError("original AP subject not found or kind ambiguous")
                chosen.sort(key=lambda subject: subject.observation_ordinal)
                if after_ordinal and after_ordinal not in {subject.observation_ordinal for subject in chosen}:
                    raise ValueError("cursor is outside original AP scope")
                remaining = [subject for subject in chosen if subject.observation_ordinal > after_ordinal]
                page = remaining[:limit]
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError, PermissionError):
            raise HTTPException(409, "persisted AP subject cannot be verified", headers=_NO_STORE) from None
        return JSONResponse({"site_id": site_id, "launch_id": launch_id, "task_id": encode_id(task),
                             "session_id": encode_id(session), "raw_receipt_sha256": receipt_sha256,
                             "items": [asdict(subject) | {"fit_ap_id": encode_id(subject.fit_ap_id),
                                        "ac_id": encode_id(subject.ac_id)} for subject in page],
                             "next_after_ordinal": page[-1].observation_ordinal if len(remaining) > limit else None},
                            headers=_NO_STORE)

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
            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, _, __):
                verify_interrupted_syslog = None
                if runtime is not None:
                    from netconsole.backend.v2_product_runtime_syslog_history import has_interrupted_syslog_task_index

                    def verify_interrupted_syslog(item):
                        return has_interrupted_syslog_task_index(runtime, owned, item)

                rows, next_cursor, unknown_time_count = read_persisted_task_page(
                    owned, operation=operation, state=state, before_session_id=cursor, limit=limit,
                    time_kind=time_kind, from_at=from_at, before_at=before_at,
                    device_id=target_device,address_id=target_address,target_role=role,
                    verify_interrupted_syslog=verify_interrupted_syslog,
                )
                if runtime is not None:
                    from netconsole.backend.v2_product_runtime_quick_ping_recovery import (
                        add_failed_quick_ping_capture_launches, add_interrupted_quick_ping_receipts,
                    )

                    add_interrupted_quick_ping_receipts(runtime, owned, rows)
                    add_failed_quick_ping_capture_launches(owned, rows)
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError):
            raise HTTPException(409, "persisted Tasks unavailable or invalid scope", headers=_NO_STORE) from None
        if not site.active():
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
        for row in rows:
            for name in ("task_id", "session_id", "source_id", "generation_id",
                         "device_id", "address_id", "admitted_at_ns",
                         "completed_at_ns", "quick_ping_source_id", "quick_ping_generation_id"):
                if row.get(name) is not None:
                    row[name] = encode_id(row[name])
        return {"site_id": site_id, "launch_id": launch_id, "items": rows, "unknown_time_count": unknown_time_count,
                "next_cursor": None if next_cursor is None else encode_id(next_cursor)}

    @app.get("/api/v2/integer/tasks/{task_id}")
    def task_exact(request: Request, response: Response, task_id: str,
                   site_id: str | None = None, requested_launch_id: str | None = None):
        """Read one exact persisted Tasks row without consulting History or Raw."""
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if (len(keys) != len(set(keys))
                or set(keys) != {"site_id", "requested_launch_id"}):
            raise HTTPException(400, "invalid exact task query", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
        if re.fullmatch(r"[1-9][0-9]{0,18}", task_id) is None:
            raise HTTPException(400, "invalid exact task identity", headers=_NO_STORE)
        try:
            exact_task_id = require_id(int(task_id))
        except ValueError:
            raise HTTPException(400, "invalid exact task identity", headers=_NO_STORE) from None
        try:
            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, _, __):
                if "tasks" not in owned.domains:
                    raise ValueError("persistent Tasks domain is not admitted")
                status = read_collection_task_summary(owned, exact_task_id)
                parent = read_parent_batch_progress(owned, exact_task_id) if status is None else None
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError, PermissionError):
            raise HTTPException(409, "persisted Tasks unavailable or invalid scope", headers=_NO_STORE) from None
        if not site.active():
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
        if parent is not None:
            business_status = {
                "SUCCEEDED": "SUCCESS",
                "PARTIAL": "PARTIAL_SUCCESS" if parent.counts["observed"] else "FAILED",
                "FAILED": "FAILED",
                "CANCELLED": "CANCELLED",
            }.get(parent.aggregate_state)
            if parent.counts["drain_unconfirmed"]:
                business_status = "DRAIN_UNCONFIRMED"
            return {"site_id": encode_id(site.site_id), "launch_id": launch_id, "task": {
                "task_id": encode_id(exact_task_id), "session_id": None, "operation": parent.operation,
                "state": parent.state, "outcome": None, "fact_count": None, "completed_at_ns": None,
                "created_at_ns": encode_id(parent.created_at_ns), "business_status": business_status,
                "batch": {"cancel_requested": parent.cancel_requested, "counts": parent.counts,
                          "by_operation": parent.by_operation},
            }}
        if status is None:
            raise HTTPException(404, "collection task not found", headers=_NO_STORE)
        summary = asdict(status)
        summary.pop("raw_receipt_sha256", None)
        for name in ("task_id", "session_id"):
            summary[name] = encode_id(summary[name])
        if summary["completed_at_ns"] is not None:
            summary["completed_at_ns"] = encode_id(summary["completed_at_ns"])
        return {"site_id": encode_id(site.site_id), "launch_id": launch_id, "task": summary}


def install_persisted_task_history(app: FastAPI, site, launch_id: str, runtime):
    if runtime is None:
        return
    _install_task_summary_page(app, site, launch_id, runtime)

    @app.get("/api/v2/integer/tasks/history/{task_id}/switch-lldp-neighbors")
    @app.get("/api/v2/integer/tasks/history/{task_id}/switch-port-facts")
    def switch_task_history(request: Request, task_id: str, site_id: str,
                               requested_launch_id: str, session_id: str, receipt_sha256: str):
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
        report = JSONResponse({"site_id": site_id, "launch_id": launch_id, **result}, headers=_NO_STORE)
        report.headers["X-Content-SHA256"] = sha256(report.body).hexdigest()
        report.headers["X-NetConsole-Raw-Receipt-SHA256"] = result["receipt_sha256"]
        return report

    _install_task_raw(app, site, launch_id, runtime)


def _install_task_raw(app: FastAPI, site, launch_id: str, runtime):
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
            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, root, __):
                if runtime is None:
                    selected, payload = read_closed_collection_raw(owned, task, require_failed_switch_proof=True)
                    evidence = selected
                    status = read_collection_task(owned, task)
                    if (selected.site_id, selected.task_id, selected.session_id, selected.raw_receipt_sha256) != (
                        site.site_id, task, session, receipt_sha256,
                    ):
                        raise ValueError("closed exact task identity differs")
                else:
                    selected=read_collection_history_task(owned,task)
                    if selected is None:
                        raise LookupError("persisted task not indexed")
                    if (selected.site_id,selected.task_id,selected.session_id,selected.raw_receipt_sha256)!=(site.site_id,task,session,receipt_sha256):
                        raise ValueError("exact persisted task identity differs")
                    status=read_collection_task(owned,task)
                    if selected.operation!="SYSLOG":
                        evidence,payload=read_exact_persisted_task_raw(owned,task,session,receipt_sha256)
                        _verify_task_raw_file_identity(root, owned, evidence, payload)
            if selected.operation=="SYSLOG" and runtime is not None:
                # Syslog helper owns its independent allocation, close and
                # segment proof leases. No generic read fallback.
                from netconsole.backend.v2_product_runtime_syslog_history import read_enrolled_syslog_task_raw
                result=read_enrolled_syslog_task_raw(runtime,task)
                if result is None:
                    raise LookupError("persisted Syslog task evidence not found")
                evidence,payload=result
            expected_state={"OBSERVED":"COMPLETED","RAW_ONLY":"RAW_ONLY","FAILED":"FAILED","CANCELLED":"CANCELLED",
                            "UNCONFIRMED":"UNCONFIRMED"}.get(evidence.outcome)
            if (evidence.operation, evidence.outcome, evidence.fact_count) == ("HEARTBEAT", "DRAIN_UNCONFIRMED", None):
                expected_state = "DRAIN_UNCONFIRMED"
            if runtime is not None and evidence.operation == "SYSLOG" and evidence.outcome == "DRAIN_UNCONFIRMED":
                expected_state = "DRAIN_UNCONFIRMED"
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
