"""Persisted task summaries for the enrolled product and its closed read-only fallback."""
from contextlib import nullcontext
from dataclasses import asdict
import re
from sqlite3 import DatabaseError

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task_summary, read_persisted_task_page

_NO_STORE = {"Cache-Control": "no-store"}


def install_closed_task_summaries(app: FastAPI, site, launch_id: str):
    """Register the list only for the existing closed lease."""
    _install_task_summary_page(app, site, launch_id, runtime=None)


def _install_task_summary_page(app: FastAPI, site, launch_id: str, runtime):
    @app.get("/api/v2/integer/tasks/history")
    def task_history(request: Request, response: Response, site_id: str, requested_launch_id: str,
                     operation: str | None = None, state: str | None = None,
                     before_session_id: str | None = None, limit: int = 50,
                     time_kind: str | None = None, from_at: str | None = None, before_at: str | None = None):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id) or not site.active():
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
        keys = [key for key, _ in request.query_params.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) - {
            "site_id", "requested_launch_id", "operation", "state", "before_session_id", "limit",
            "time_kind", "from_at", "before_at",
        }:
            raise HTTPException(400, "invalid task history query", headers=_NO_STORE)
        try:
            cursor = None if before_session_id is None else int(before_session_id)
            if cursor is not None and str(cursor) != before_session_id:
                raise ValueError("noncanonical cursor")
            scope = runtime.hold_site() if runtime is not None else nullcontext((site, None, None))
            with scope as (owned, _, __):
                rows, next_cursor, unknown_time_count = read_persisted_task_page(
                    owned, operation=operation, state=state, before_session_id=cursor, limit=limit,
                    time_kind=time_kind, from_at=from_at, before_at=before_at,
                )
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError):
            raise HTTPException(409, "persisted Tasks unavailable or invalid scope", headers=_NO_STORE) from None
        if not site.active():
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
        for row in rows:
            if runtime is None:
                # The closed lease authorizes summaries only. Do not advertise exact Raw lookup.
                row["raw_receipt_sha256"] = None
            for name in ("task_id", "session_id", "device_id", "address_id", "admitted_at_ns", "completed_at_ns"):
                if row[name] is not None:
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
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError, PermissionError):
            raise HTTPException(409, "persisted Tasks unavailable or invalid scope", headers=_NO_STORE) from None
        if not site.active():
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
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
