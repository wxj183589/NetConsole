"""Current product launch's aggregate collector observation and terminal drain.

Individual independently approved owners remain the only collection entry points.
This route does not construct owners, authorize work, or claim finalization of
business data based solely on process exit.
"""
from collections.abc import Callable

from fastapi import FastAPI, HTTPException, Request, Response

_PATH = "/api/v2/integer/unattended"
_NO_STORE = {"Cache-Control": "no-store"}


def install_persistent_unattended_routes(
    app: FastAPI, binding: dict, *, lease_active: Callable[[], bool],
    snapshot: Callable[[], dict], drain: Callable[[], str], tasks_snapshot: Callable[[], dict],
) -> None:
    def require_scope(request: Request, response: Response, site_id: str, launch_id: str):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, launch_id) != (str(binding["site_id"]), binding["launch_id"]):
            raise HTTPException(409, "persistent V2 unattended scope changed", headers=_NO_STORE)
        if sorted(key for key, _ in request.query_params.multi_items()) != ["launch_id", "site_id"]:
            raise HTTPException(400, "unattended accepts only the current site and launch", headers=_NO_STORE)
        if request.method == "POST" and (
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
