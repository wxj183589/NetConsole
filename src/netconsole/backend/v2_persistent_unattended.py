"""Current product launch's aggregate collector observation and terminal drain.

Individual independently approved owners remain the only collection entry points.
This route does not construct owners, authorize work, or claim finalization of
business data based solely on process exit.
"""
from collections.abc import Callable

from fastapi import Body, FastAPI, HTTPException, Request, Response
from netconsole.backend.v2_product_quick_ping_batch import parse_quick_ping_batch
from netconsole.core.v2_integer_identity import require_id
import re

_PATH = "/api/v2/integer/unattended"
_NO_STORE = {"Cache-Control": "no-store"}


def install_persistent_unattended_routes(
    app: FastAPI, binding: dict, *, lease_active: Callable[[], bool],
    snapshot: Callable[[], dict], drain: Callable[[], str], tasks_snapshot: Callable[[], dict],
    start_plan: Callable[..., list[dict]] | None = None,
) -> None:
    def require_scope(request: Request, response: Response, site_id: str, launch_id: str, *, starting=False):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, launch_id) != (str(binding["site_id"]), binding["launch_id"]):
            raise HTTPException(409, "persistent V2 unattended scope changed", headers=_NO_STORE)
        if sorted(key for key, _ in request.query_params.multi_items()) != ["launch_id", "site_id"]:
            raise HTTPException(400, "unattended accepts only the current site and launch", headers=_NO_STORE)
        if request.method == "POST" and not starting and (
            request.headers.get("content-length") not in (None, "0") or "transfer-encoding" in request.headers
        ):
            raise HTTPException(400, "unattended drain accepts no payload", headers=_NO_STORE)
        if not lease_active():
            raise HTTPException(503, "persistent V2 lease ended", headers=_NO_STORE)

    @app.get(f"{_PATH}/status")
    def status(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        return {**binding, **snapshot()}

    @app.get(f"{_PATH}/tasks")
    def tasks(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        return {**binding, **tasks_snapshot()}

    @app.post(f"{_PATH}/stop")
    def stop(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
        require_scope(request, response, site_id, launch_id)
        result = drain()
        # Pending always retains the same owner/lease; a durable finalization
        # failure is not a clean drain even when all native resources closed.
        response.status_code = {"pending": 202, "closed": 200, "failed": 503}[result]
        return {**binding, **snapshot()}

    @app.post(f"{_PATH}/start", status_code=202)
    def start(request: Request, response: Response, site_id: str, launch_id: str, payload: object = Body(...)) -> dict:
        require_scope(request, response, site_id, launch_id, starting=True)
        if start_plan is None:
            raise HTTPException(403, "ordinary enrolled unattended start required", headers=_NO_STORE)
        try:
            targets, heartbeat, revision = parse_unattended_selection(payload)
        except (ValueError, TypeError):
            raise HTTPException(400, "select valid unattended businesses and addresses", headers=_NO_STORE) from None
        results = start_plan(response, site_id, launch_id, targets, heartbeat, revision)
        return {**binding, **snapshot(), "start_results": results}


def parse_unattended_selection(payload):
    """Validate the entire operator selection before calling any collector."""
    if type(payload) is not dict or set(payload) != {"quick_ping_targets", "heartbeat_target", "syslog", "syslog_revision"}:
        raise ValueError("exact source selection required")
    raw_targets = payload["quick_ping_targets"]
    if type(raw_targets) is not list:
        raise ValueError("invalid Quick Ping selection")
    targets = tuple() if not raw_targets else parse_quick_ping_batch({"targets": raw_targets})
    heartbeat = payload["heartbeat_target"]
    if heartbeat is not None:
        if type(heartbeat) is not dict or set(heartbeat) != {"device_id", "address_id"} or not all(
            type(value) is str and re.fullmatch("[1-9][0-9]{0,18}", value) for value in heartbeat.values()
        ):
            raise ValueError("select exact Heartbeat address")
        heartbeat = tuple(require_id(int(heartbeat[key])) for key in ("device_id", "address_id"))
    syslog, revision = payload["syslog"], payload["syslog_revision"]
    if type(syslog) is not bool or (syslog and (type(revision) is not str or not re.fullmatch("[a-f0-9]{64}", revision))) or (not syslog and revision is not None):
        raise ValueError("explicit saved Syslog settings revision required")
    if not targets and heartbeat is None and not syslog:
        raise ValueError("at least one source must be selected")
    return targets, heartbeat, revision
