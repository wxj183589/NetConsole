"""Desktop route for native resident execution history."""

import re
from sqlite3 import DatabaseError

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.backend.v2_product_resident_plan_execution_history import (
    ResidentExecutionQueryError,
    list_resident_plan_executions,
    read_latest_resident_plan_execution,
)
from netconsole.core.v2_integer_identity import require_id


_NO_STORE = {"Cache-Control": "no-store"}
_QUERY_FIELDS = frozenset(("site_id", "launch_id", "plan_generation", "cursor", "limit", "include_latest"))
_DECIMAL = re.compile(r"[1-9][0-9]{0,18}")
_LAUNCH = re.compile(r"[0-9a-f]{32}")


def _integer(value):
    if not _DECIMAL.fullmatch(value):
        raise ValueError("invalid integer query parameter")
    return require_id(int(value))


def install_resident_plan_execution_routes(app: FastAPI, runtime, *, lease_active):
    @app.get("/api/v2/integer/unattended/plan/executions")
    def plan_executions(request: Request, response: Response):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        query = request.query_params
        keys = [name for name, _ in query.multi_items()]
        if len(keys) != len(set(keys)) or set(keys) - _QUERY_FIELDS:
            raise HTTPException(400, "invalid resident execution query", headers=_NO_STORE)
        try:
            site_id = _integer(query.get("site_id", ""))
            launch_id = query.get("launch_id", "")
            if not _LAUNCH.fullmatch(launch_id):
                raise ValueError("invalid launch identity")
            generation = _integer(query["plan_generation"]) if "plan_generation" in query else None
            limit = _integer(query.get("limit", "20"))
            include_latest = "include_latest" in query
            if include_latest and (query["include_latest"] != "1" or "cursor" in query):
                raise ValueError("latest completion requires the first page")
        except ValueError:
            raise HTTPException(400, "invalid resident execution query", headers=_NO_STORE) from None
        if (site_id, launch_id) != (runtime.enrollment.site_id, runtime.launch_id) or not lease_active():
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
        try:
            page = list_resident_plan_executions(runtime, plan_generation=generation, cursor=query.get("cursor"), limit=limit)
            if include_latest:
                page["latest_completed"] = read_latest_resident_plan_execution(runtime, plan_generation=generation)
        except ResidentExecutionQueryError:
            raise HTTPException(400, "invalid resident execution query", headers=_NO_STORE) from None
        except (OSError, ValueError, TypeError, RuntimeError, DatabaseError):
            raise HTTPException(409, "resident execution evidence unavailable or invalid", headers=_NO_STORE) from None
        if not lease_active():
            raise HTTPException(409, "selected site/runtime changed", headers=_NO_STORE)
        return page
