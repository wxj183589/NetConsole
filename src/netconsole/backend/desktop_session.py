"""Shared desktop session gate, without importing application or storage wiring."""
from http.cookies import SimpleCookie
import secrets

from starlette.responses import JSONResponse

DESKTOP_SESSION_COOKIE = "netconsole_desktop_session"
DESKTOP_SESSION_HEADER = "x-netconsole-session"


class DesktopSessionMiddleware:
    def __init__(self, app, *, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in {"http", "websocket"} or scope.get("path") == "/__desktop_session":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        supplied_header = headers.get(DESKTOP_SESSION_HEADER.encode("ascii"), b"").decode(
            "ascii", errors="ignore"
        )
        cookie = SimpleCookie()
        cookie.load(headers.get(b"cookie", b"").decode("latin-1"))
        supplied = cookie.get(DESKTOP_SESSION_COOKIE)
        header_authenticated = bool(supplied_header) and secrets.compare_digest(
            supplied_header, self.token
        )
        cookie_authenticated = supplied is not None and secrets.compare_digest(
            supplied.value, self.token
        )
        if header_authenticated or cookie_authenticated:
            scope.setdefault("state", {})["desktop_session_authenticated"] = True
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4401, "reason": "desktop session required"})
            return
        content = (
            {
                "ok": False,
                "error": {
                    "code": "ONLINE_MR_WEB_AUTH_REQUIRED",
                    "message": "当前请求缺少主程序短期 WebHost 会话",
                    "details": {},
                },
            }
            if str(scope.get("path") or "").startswith("/api/rail-transit/online-mr-control")
            else {"detail": "desktop session required"}
        )
        response = JSONResponse(status_code=401, content=content)
        await response(scope, receive, send)
