"""Current product launch's bounded, metadata-only authenticated API evidence."""
from collections import deque
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
import re

from fastapi import FastAPI, HTTPException, Request, Response

_ROUTE = "/api/v2/integer/diagnostics/requests"
_CAPACITY = 200
_TEMPLATE = re.compile(r"/api/v2/integer/[a-zA-Z0-9_/{}/-]{1,160}")
_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
_NO_STORE = {"Cache-Control": "no-store"}


class RuntimeRequestJournal:
    """No bodies, query strings, request paths, errors, network or file contents."""

    def __init__(self):
        self._rows = deque(maxlen=_CAPACITY)
        self._sequence = 0
        self._lock = Lock()

    def record(self, *, template, method, status, completed, elapsed):
        if (type(template) is not str or template == _ROUTE or _TEMPLATE.fullmatch(template) is None
                or method not in _METHODS):
            return
        with self._lock:
            self._sequence += 1
            self._rows.append({
                "sequence": self._sequence,
                "observed_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "method": method, "route_template": template,
                "http_status": status, "completed": completed,
                "elapsed_ms": round(max(0, elapsed) * 1000, 1),
            })

    def snapshot(self):
        with self._lock:
            return {"capacity": _CAPACITY, "total_observed": self._sequence,
                    "items": list(reversed(self._rows))}


class RuntimeRequestJournalMiddleware:
    def __init__(self, app, *, journal):
        self.app = app
        self.journal = journal

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = monotonic()
        status = None
        completed = False

        async def observe(message):
            nonlocal status, completed
            await send(message)
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body" and not message.get("more_body", False):
                completed = True

        try:
            await self.app(scope, receive, observe)
        finally:
            if scope.get("state", {}).get("desktop_session_authenticated") is True:
                # This is the registered server route pattern, never scope.path.
                route = getattr(scope.get("route"), "path", None)
                self.journal.record(template=route, method=scope.get("method"),
                                    status=status, completed=completed, elapsed=monotonic()-start)


def install_runtime_request_diagnostics(app: FastAPI, site, launch_id, *, stopped_copy=False):
    if stopped_copy:
        from netconsole.repositories.v2_integer_site_copy_read import _StoppedCopyReadLease
        if type(site) is not _StoppedCopyReadLease:
            raise ValueError("independently verified stopped-copy diagnostics lease required")
    journal = RuntimeRequestJournal()
    app.add_middleware(RuntimeRequestJournalMiddleware, journal=journal)

    @app.get(_ROUTE)
    def requests(request: Request, response: Response, site_id: str, requested_launch_id: str):
        response.headers.update(_NO_STORE)
        if getattr(request.state, "desktop_session_authenticated", False) is not True:
            raise HTTPException(401, "desktop session required", headers=_NO_STORE)
        if (site_id, requested_launch_id) != (str(site.site_id), launch_id):
            raise HTTPException(409, "runtime diagnostic scope changed", headers=_NO_STORE)
        if sorted(key for key, _ in request.query_params.multi_items()) != ["requested_launch_id", "site_id"]:
            raise HTTPException(400, "runtime diagnostics accepts exact scope", headers=_NO_STORE)
        if not site.active():
            raise HTTPException(503, "runtime diagnostic scope ended", headers=_NO_STORE)
        return {"site_id": str(site.site_id), "launch_id": launch_id,
                "retention": "CURRENT_LAUNCH_BOUNDED", "runtime_kind":"STOPPED_COPY" if stopped_copy else "PRODUCT",
                **journal.snapshot()}
