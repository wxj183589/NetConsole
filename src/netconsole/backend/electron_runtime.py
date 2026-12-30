from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import socket
from sqlite3 import DatabaseError
import stat
import sys
import threading
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from time import monotonic, perf_counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TextIO
from urllib.parse import urlsplit

import uvicorn
from fastapi import Body, FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from uvicorn._types import ASGISendEvent
from uvicorn.protocols.utils import ClientDisconnected
from uvicorn.protocols.websockets.websockets_sansio_impl import WebSocketsSansIOProtocol
from websockets.exceptions import InvalidState
from websockets.protocol import State

from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.electron_integer_heartbeat import IntegerHeartbeatTestApplication
from netconsole.backend.electron_integer_quick_ping import IntegerQuickPingTestApplication
from netconsole.backend.electron_integer_syslog import IntegerSyslogTestApplication
from netconsole.core.backend_instance_lock import BackendInstanceLock
from netconsole.core.paths import PathResolver
from netconsole.core.performance_profiling import begin_request_profile, end_request_profile
from netconsole.core.runtime_environment import (
    is_packaged_runtime,
    reject_legacy_desktop_on_v2_root,
    repository_workspace_root,
    validate_data_root,
)
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.storage_manifest import (
    prepare_storage_manifest,
    validate_storage_manifest_read_only,
)
from netconsole.core.runtime_profile import read_host_environment_profile
from netconsole.core.startup_detailed_profile import startup_profile
from netconsole.core.test_storage import safe_path
from netconsole.services.v2_product_repository import (
    product_reader_from_environment,
    product_repository_is_requested,
)


_SESSION_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,256}$")
_WARM_HANDOFF_OWNER_RE = re.compile(r"^[a-f0-9]{32}$")


class _DesktopWebSocketProtocol(WebSocketsSansIOProtocol):
    async def send(self, message: ASGISendEvent) -> None:
        if message["type"] == "websocket.send" and self.transport.is_closing():
            # A TCP reset may close the transport before a WebSocket close frame arrives.
            raise ClientDisconnected()
        await super().send(message)

    def shutdown(self) -> None:
        started = perf_counter()
        requested_at = getattr(getattr(self.app, "state", None), "shutdown_requested_at", None)
        phase = f"protocol_close_{id(self):x}"
        _emit_shutdown_component(
            sys.stdout,
            "uvicorn_websocket_connection",
            "STOP_REQUESTED",
            phase,
            requested_at=requested_at,
            active_tasks=len(self.tasks),
            active_connections=len(self.connections),
            started_at=started,
        )
        try:
            super().shutdown()
        except InvalidState:
            # The renderer can start the close handshake before Uvicorn's
            # shutdown sweep. A second close frame must not abort lifespan.
            if self.conn.state not in (State.CLOSING, State.CLOSED):
                _emit_shutdown_component(
                    sys.stdout,
                    "uvicorn_websocket_connection",
                    "FAILED",
                    phase,
                    requested_at=requested_at,
                    active_tasks=len(self.tasks),
                    active_connections=len(self.connections),
                    failure_reason="InvalidState",
                    started_at=started,
                )
                raise
            self.transport.close()
        except BaseException as exc:
            _emit_shutdown_component(
                sys.stdout,
                "uvicorn_websocket_connection",
                "FAILED",
                phase,
                requested_at=requested_at,
                active_tasks=len(self.tasks),
                active_connections=len(self.connections),
                failure_reason=exc.__class__.__name__,
                started_at=started,
            )
            raise
        _emit_shutdown_component(
            sys.stdout,
            "uvicorn_websocket_connection",
            "STOPPED",
            phase,
            requested_at=requested_at,
            active_tasks=len(self.tasks),
            active_connections=len(self.connections),
            started_at=started,
        )


def data_environment(data_root):
    """Compatibility seam for startup tests and embedders.

    The runtime preflight now performs bounded source-development recovery;
    retaining this module-level seam keeps existing launch tests able to stub
    the preflight without weakening the production path.
    """

    from netconsole.core.legacy_startup_environment import prepare_startup_environment

    return prepare_startup_environment(data_root)


def create_app(*args, **kwargs) -> FastAPI:
    """Load the ordinary Desktop factory only when that runtime builds its app."""
    from netconsole.backend.api.main import create_app as create_desktop_app

    return create_desktop_app(*args, **kwargs)


@dataclass(frozen=True)
class ElectronRuntimeOptions:
    host: str
    port: int
    renderer_origin: str | None = None
    development: bool = False
    allow_production_write: bool = False
    v2_repository_replay: bool = False
    v2_synthetic_syslog: bool = False
    v2_integer_runtime: bool = False


@dataclass(frozen=True)
class ElectronRuntimeHandshake:
    session_token: str
    warm_handoff_owner_id: str = ""
    ground_terminal_pin: object = None
    synthetic_syslog_alias: object = None
    integer_site: object = None
    integer_syslog: object = None
    integer_quick_ping: object = None
    integer_heartbeat: object = None


def parse_options(argv: list[str] | None = None) -> ElectronRuntimeOptions:
    parser = argparse.ArgumentParser(prog="netconsole-electron-backend")
    parser.add_argument("--host", choices=("127.0.0.1",), default="127.0.0.1")
    parser.add_argument("--port", type=_valid_port, required=True)
    parser.add_argument("--renderer-origin", type=_loopback_http_origin)
    parser.add_argument("--dev-mode", action="store_true")
    parser.add_argument("--allow-production-write", action="store_true")
    isolated = parser.add_mutually_exclusive_group()
    isolated.add_argument("--v2-repository-replay", action="store_true")
    isolated.add_argument("--v2-synthetic-syslog", action="store_true")
    isolated.add_argument("--v2-integer-runtime", action="store_true")
    values = parser.parse_args(argv)
    if values.dev_mode and is_packaged_runtime():
        parser.error("development mode is unavailable in packaged runtime")
    if (values.v2_repository_replay or values.v2_synthetic_syslog) and (
        not values.dev_mode or values.allow_production_write or values.renderer_origin
    ):
        parser.error("V2 repository replay requires standalone development with no renderer or production writes")
    if values.v2_synthetic_syslog and values.port != 0:
        parser.error("Synthetic Syslog requires an ephemeral local HTTP listener")
    if values.v2_integer_runtime and (
        not values.dev_mode or values.allow_production_write or values.port != 0
    ):
        parser.error("integer runtime requires standalone development and an ephemeral loopback port")
    if values.allow_production_write:
        import os

        os.environ["NETCONSOLE_ALLOW_PRODUCTION_WRITE"] = "1"
    return ElectronRuntimeOptions(
        values.host,
        values.port,
        values.renderer_origin,
        values.dev_mode,
        values.allow_production_write,
        values.v2_repository_replay,
        values.v2_synthetic_syslog,
        values.v2_integer_runtime,
    )


def read_runtime_handshake(stream: TextIO) -> ElectronRuntimeHandshake:
    raw = stream.readline(4097)
    if not raw or len(raw) > 4096:
        raise ValueError("missing or oversized Electron runtime handshake")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("invalid Electron runtime handshake") from exc
    token = payload.get("session_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or _SESSION_TOKEN_RE.fullmatch(token) is None:
        raise ValueError("invalid Electron runtime session token")
    owner_id = payload.get("warm_handoff_owner_id", "") if isinstance(payload, dict) else ""
    if not isinstance(owner_id, str) or (owner_id and _WARM_HANDOFF_OWNER_RE.fullmatch(owner_id) is None):
        raise ValueError("invalid Electron runtime warm handoff owner")
    # Only the explicit development replay entry interprets the writer pin.
    alias = payload.get("synthetic_syslog_alias")
    if "synthetic_syslog_alias" in payload and not isinstance(alias, str):
        alias = ""  # Explicit malformed input is not the default demo.
    return ElectronRuntimeHandshake(
        token, owner_id, payload.get("ground_terminal_pin"), alias, payload.get("integer_site"),
        payload.get("integer_syslog"), payload.get("integer_quick_ping"), payload.get("integer_heartbeat"),
    )


def read_session_token(stream: TextIO) -> str:
    return read_runtime_handshake(stream).session_token


def build_app(
    options: ElectronRuntimeOptions,
    session_token: str,
    *,
    paths: PathResolver | None = None,
    startup_stage: Callable[[str], None] | None = None,
) -> FastAPI:
    if _SESSION_TOKEN_RE.fullmatch(session_token) is None:
        raise ValueError("invalid Electron runtime session token")
    reject_legacy_desktop_on_v2_root(None)
    paths = paths if paths is not None else PathResolver()
    reject_legacy_desktop_on_v2_root(paths.data_root)
    startup_profile_enabled = os.environ.get("NETCONSOLE_STARTUP_SQL_PROFILE") == "1"
    profile = token = None
    profile_started = monotonic()
    if startup_profile_enabled:
        profile, token = begin_request_profile(
            "startup-app-build", "STARTUP", "/__startup__",
        )
    try:
        with startup_profile().stage("backend.create_app"):
            app = create_app(
                RuntimeMode.DESKTOP,
                paths=paths,
                desktop_session_token=session_token,
                rail_base_data_write_feature_enabled=True,
                rail_base_data_desktop_write_enabled=True,
                online_mr_web_control_enabled=True,
                api_documentation_enabled=options.development,
                development_api_enabled=options.development,
                development_runtime_label="electron-development" if options.development else "electron-production",
                development_frontend_mode="vite" if options.renderer_origin else "dist",
                startup_stage=startup_stage,
            )
    except Exception:
        if profile is not None:
            _emit_startup_sql_profile(profile, profile_started, "failed")
        raise
    else:
        if profile is not None:
            _emit_startup_sql_profile(profile, profile_started, "complete")
    finally:
        if token is not None:
            end_request_profile(token)
    if options.renderer_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[options.renderer_origin],
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", DESKTOP_SESSION_HEADER],
        )
    return app


def _emit_startup_sql_profile(profile, started_at: float, status: str) -> None:
    payload = {
        "event": "netconsole.electron_backend.startup_sql_profile",
        "status": status,
        "duration_ms": round((monotonic() - started_at) * 1000, 3),
        "sql_count": profile.sql_count,
        "sql_ms": round(profile.sql_ms, 3),
        "slowest_sql": [
            {"elapsed_ms": round(elapsed_ms, 3), "statement": statement}
            for elapsed_ms, statement in profile.slowest_sql
        ],
    }
    correlation_id = str(os.environ.get("NETCONSOLE_STARTUP_CORRELATION_ID") or "").strip()
    if correlation_id:
        payload["correlation_id"] = correlation_id
    print(json.dumps(payload, separators=(",", ":")), flush=True)


def _build_v2_repository_replay(
    session_token: str, ground_terminal_pin: object, *,
    synthetic_syslog: bool = False, synthetic_syslog_alias: object = None,
) -> FastAPI:
    """Bind isolated metadata and optional terminal receipt; no product workers."""
    from netconsole.backend.api.v2_product_repository_router import repository

    if (
        os.name != "posix"
        or os.environ.get("NETCONSOLE_RUNTIME_MODE") != "test"
        or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
        or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
        or any(key in os.environ for key in ("NETCONSOLE_V2_H3C_CAPTURE_ROOT", "NETCONSOLE_V2_H3C_SITE_KEY"))
    ):
        raise ValueError("V2 repository replay requires explicitly isolated TEST storage with collection disabled")
    active = Path(os.environ.get("NETCONSOLE_DATA_ROOT", ""))
    repo = Path(os.environ.get("NETCONSOLE_V2_REPOSITORY_ROOT", ""))
    base = safe_path(repository_workspace_root() / "test-data" / "NetConsole" / "_runs")
    if (
        not active.is_absolute() or not repo.is_absolute()
        or safe_path(active) != active or safe_path(repo) != repo
        or not active.is_relative_to(base) or len(active.relative_to(base).parts) != 3
        or repo != active.parent / "v2-shadow"
    ):
        raise ValueError("V2 repository replay requires independent roots in the same TEST run")
    for directory in (active.parent, active, repo):
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("V2 repository replay requires owner-only directories")
    if any(active.iterdir()):
        raise ValueError("V2 repository replay requires a fresh empty active DataRoot")

    paths = PathResolver(data_root=active)
    reader = product_reader_from_environment(RuntimeMode.TEST, paths)
    if reader is None:
        raise ValueError("V2 repository replay requires the enrolled repository")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.v2_repository_reader = reader
    if not synthetic_syslog:
        app.add_api_route("/api/v2/sites/{site_uuid}/repository", repository, methods=["GET"])
    if ground_terminal_pin is not None:
        from netconsole.backend.electron_terminal_receipt import register_terminal_receipt

        register_terminal_receipt(app, active=active, authority_site=reader.site, payload=ground_terminal_pin)
    if synthetic_syslog:
        from netconsole.backend.electron_loopback_syslog import register_synthetic_syslog

        register_synthetic_syslog(app, active=active, authority_site=reader.site, requested_alias=synthetic_syslog_alias)
    app.add_middleware(DesktopSessionMiddleware, token=session_token)

    @app.get("/api/health")
    def replay_health() -> dict[str, str]:
        return {"status": "ok", "runtime": "v2_synthetic_syslog" if synthetic_syslog else "v2_repository_replay"}

    return app


def _build_integer_runtime(
    session_token: str,
    raw_scope: object,
    renderer_origin: str | None = None,
    raw_syslog: object = None,
    raw_quick_ping: object = None,
    raw_heartbeat: object = None,
) -> FastAPI:
    """Open an already initialized isolated integer site without bootstrapping legacy storage."""
    from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    from netconsole.repositories.v2_integer_foundation import IntegerSite

    if (
        type(raw_scope) is not dict or raw_scope.keys() != {"root", "site_id", "launch_id"}
        or type(raw_scope["root"]) is not str or len(raw_scope["root"]) > 3000
        or "\0" in raw_scope["root"]
        or type(raw_scope["launch_id"]) is not str
        or re.fullmatch(r"[a-f0-9]{32}", raw_scope["launch_id"]) is None
        or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
        or product_repository_is_requested()
    ):
        raise ValueError("invalid isolated integer site admission")
    requested_root = Path(raw_scope["root"])
    if validate_data_root(requested_root, mode=RuntimeMode.TEST) != requested_root:
        raise ValueError("integer runtime requires a canonical TEST directory")
    reject_legacy_desktop_on_v2_root(requested_root)
    site = IntegerSite(requested_root, decode_id(raw_scope["site_id"]))
    site.verify_ready()
    binding = {
        "model": "netconsole-v2-integer", "schema_version": 1,
        "site_id": encode_id(site.site_id), "launch_id": raw_scope["launch_id"],
    }
    syslog = None if raw_syslog is None else IntegerSyslogTestApplication(
        raw_syslog, directory=site.directory, site_id=site.site_id,
        launch_id=raw_scope["launch_id"], session_token=session_token,
    )
    quick_ping = None if raw_quick_ping is None else IntegerQuickPingTestApplication(
        raw_quick_ping, site=site, launch_id=raw_scope["launch_id"], session_token=session_token,
    )

    if type(raw_heartbeat) is dict and any(
        type(other) is dict and raw_heartbeat.get("start_capability") == other.get("start_capability")
        for other in (raw_syslog, raw_quick_ping)
    ):
        raise ValueError("integer Heartbeat requires a distinct TEST start capability")
    heartbeat = None if raw_heartbeat is None else IntegerHeartbeatTestApplication(
        raw_heartbeat, site=site, launch_id=raw_scope["launch_id"], session_token=session_token,
    )
    collection_owners = tuple(owner for owner in (syslog, quick_ping, heartbeat) if owner is not None)

    def signal_collection_shutdown() -> None:
        # Signal every owner before any joined wait, including the stdin control
        # path. No disk work, task join, or socket teardown in this phase.
        for owner in collection_owners:
            owner.request_shutdown()

    @asynccontextmanager
    async def collection_lifespan(app: FastAPI):
        async with AsyncExitStack() as stack:
            for owner in collection_owners:
                await stack.enter_async_context(owner.lifespan(app))
            try:
                yield
            finally:
                # SIGTERM or stdin EOF also use this path. ExitStack drains
                # all owners even when an earlier wait is unconfirmed.
                signal_collection_shutdown()

    app = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False,
        lifespan=collection_lifespan if collection_owners else None,
    )
    for owner in collection_owners:
        owner.register(app)
    if collection_owners:
        app.state.signal_integer_collection_shutdown = signal_collection_shutdown
    app.add_middleware(DesktopSessionMiddleware, token=session_token)
    if renderer_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[renderer_origin],
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", DESKTOP_SESSION_HEADER],
        )

    @app.get("/api/v2/integer/ready")
    def ready(response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        return {**binding, "status": "ready"}

    @app.get("/api/v2/integer/health")
    def health(response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        return {**binding, "status": "ok"}

    @app.get("/api/health")
    def renderer_health(response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        return {
            "status": "ok",
            "version": "v2-integer-test",
            "build_id": "netconsole-v2-integer-1",
        }

    @app.get("/api/v1/sites/runtime-context")
    def renderer_site_context(response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        return {
            "active_site_id": binding["site_id"],
            "registry_revision": binding["launch_id"],
            "sites": [{
                "site_id": binding["site_id"],
                "display_name": "V2 Integer TEST",
                "active": True,
            }],
        }

    @app.get("/api/v2/integer/static-snapshot")
    def read_static_snapshot() -> Response:
        try:
            payload = site.export_static_snapshot()
        except (ValueError, OSError, DatabaseError):
            return Response(status_code=503, headers={"Cache-Control": "no-store"})
        return Response(payload, media_type="application/json", headers={"Cache-Control": "no-store"})

    def require_catalog_site(site_id: str) -> None:
        if site_id != str(binding["site_id"]):
            raise HTTPException(status_code=409, detail="integer catalog site scope changed")

    def require_catalog_id(value: str) -> int:
        if re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
            raise HTTPException(status_code=400, detail="expected a canonical positive integer")
        try:
            return require_id(int(value))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="ID is outside SQLite integer range") from exc

    def wire_item(item) -> dict:
        values = item.__dict__ if hasattr(item, "__dict__") else {
            field: getattr(item, field) for field in item.__slots__
        }
        return {
            key: encode_id(value) if key.endswith("_id") and value is not None else value
            for key, value in values.items()
        }

    def wire_page(page) -> dict:

        return {
            "items": [wire_item(item) for item in page.items],
            "next_cursor": None if page.next_cursor is None else encode_id(page.next_cursor),
            "has_more": page.has_more,
        }

    @app.get("/api/v2/integer/catalog/devices")
    def list_integer_devices(
        response: Response,
        site_id: str,
        after_id: str | None = None,
        name: str | None = Query(None, max_length=100),
        device_id: str | None = None,
        limit: int = Query(100, ge=1, le=500),
    ) -> dict:
        response.headers["Cache-Control"] = "no-store"
        require_catalog_site(site_id)
        cursor = None if after_id is None else require_catalog_id(after_id)
        if name is None and device_id is None:
            page = IntegerCatalog(site).list_devices(after_id=cursor, limit=limit)
        else:
            identity = None if device_id is None else require_catalog_id(device_id)
            if name is not None and (identity is not None or not name or name != name.strip() or any(ord(c) < 32 for c in name)):
                raise HTTPException(status_code=400, detail="invalid integer device search")
            page = IntegerCatalog(site).find_devices(
                name_contains=name, exact_device_id=identity, after_id=cursor, limit=limit,
            )
        return {**binding, **wire_page(page)}

    @app.get("/api/v2/integer/catalog/devices/{device_id}")
    def get_integer_device(
        response: Response,
        site_id: str,
        device_id: str,
        after_address_id: str | None = None,
        after_port_id: str | None = None,
        limit: int = Query(100, ge=1, le=500),
    ) -> dict:
        response.headers["Cache-Control"] = "no-store"
        require_catalog_site(site_id)
        identity = require_catalog_id(device_id)
        address_cursor = None if after_address_id is None else require_catalog_id(after_address_id)
        port_cursor = None if after_port_id is None else require_catalog_id(after_port_id)
        record = IntegerCatalog(site).get_device(
            identity, after_address_id=address_cursor, after_port_id=port_cursor, limit=limit,
        )
        if record is None:
            raise HTTPException(status_code=404, detail="integer device not found")
        return {
            **binding,
            "device": wire_item(record.device),
            "controller_id": None if record.controller_id is None else encode_id(record.controller_id),
            "addresses": wire_page(record.addresses),
            "ports": wire_page(record.ports),
        }

    def write_device_payload(payload: object, *, allow_address_omission: bool = False) -> dict[str, object | None]:
        metadata_fields = {"name", "kind", "org_id"}
        address_fields = {"primary_address", "backup_address"}
        if type(payload) is not dict or set(payload) not in (
            {"name", "kind", "org_id", "primary_address", "backup_address"},
            metadata_fields if allow_address_omission else set(),
        ):
            raise HTTPException(status_code=422, detail="device payload must contain the native V2 fields")
        if type(payload["name"]) is not str or type(payload["kind"]) is not str:
            raise HTTPException(status_code=422, detail="device name and kind are required")
        values: dict[str, object | None] = {"name": payload["name"], "kind": payload["kind"]}
        for key in ("org_id",):
            value = payload[key]
            values[key] = None if value is None else require_catalog_id(str(value))
        for key in address_fields:
            if key not in payload:
                continue
            value = payload[key]
            if value is not None and type(value) is not str:
                raise HTTPException(status_code=422, detail=f"{key} must be a string or null")
            values[key] = value
        return values

    @app.post("/api/v2/integer/catalog/devices")
    def create_integer_device(response: Response, site_id: str, payload: object = Body(...)) -> dict:
        response.headers["Cache-Control"] = "no-store"
        require_catalog_site(site_id)
        values = write_device_payload(payload)
        try:
            device_id = site.save_device(**values)
        except (DatabaseError, ValueError) as exc:
            raise HTTPException(status_code=409 if isinstance(exc, DatabaseError) else 400, detail=str(exc)) from exc
        return {**binding, "device_id": encode_id(device_id)}

    @app.put("/api/v2/integer/catalog/devices/{device_id}")
    def update_integer_device(response: Response, site_id: str, device_id: str, payload: object = Body(...)) -> dict:
        response.headers["Cache-Control"] = "no-store"
        require_catalog_site(site_id)
        values = write_device_payload(payload, allow_address_omission=True)
        try:
            saved_id = site.save_device(**values, device_id=require_catalog_id(device_id))
        except (DatabaseError, ValueError) as exc:
            raise HTTPException(status_code=409 if isinstance(exc, DatabaseError) else 400, detail=str(exc)) from exc
        return {**binding, "device_id": encode_id(saved_id)}

    @app.delete("/api/v2/integer/catalog/devices/{device_id}")
    def retire_integer_device(response: Response, site_id: str, device_id: str) -> dict:
        response.headers["Cache-Control"] = "no-store"
        require_catalog_site(site_id)
        try:
            if not site.retire_device(require_catalog_id(device_id)):
                raise HTTPException(status_code=404, detail="integer device not found or already retired")
        except DatabaseError as exc:
            raise HTTPException(status_code=409, detail="integer device could not be retired") from exc
        return {**binding, "device_id": encode_id(require_catalog_id(device_id)), "retired": True}

    return app


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    options = parse_options(argv)
    control_stream = stdin or sys.stdin
    handshake = read_runtime_handshake(control_stream)
    session_token = handshake.session_token
    started_at = monotonic()
    startup_profile().mark("backend.process_started")
    isolated = options.v2_repository_replay or options.v2_synthetic_syslog or options.v2_integer_runtime
    active_site_recovery = None
    try:
        # DESKTOP does not assemble the isolated V2 repository. Reject its settings
        # before path resolution, storage recovery, the instance lock, or binding.
        if not isolated and product_repository_is_requested():
            raise ValueError("V2 repository settings require the isolated TEST backend, not Electron Desktop")
        if not options.v2_integer_runtime and any(
            scope is not None for scope in (
                handshake.integer_site, handshake.integer_syslog, handshake.integer_quick_ping, handshake.integer_heartbeat,
            )
        ):
            raise ValueError("integer site requires isolated integer runtime")
        if not options.v2_repository_replay and handshake.ground_terminal_pin is not None:
            raise ValueError("Ground terminal receipts require isolated V2 repository replay")
        if not options.v2_synthetic_syslog and handshake.synthetic_syslog_alias is not None:
            raise ValueError("Synthetic Syslog alias requires its isolated development mode")
        app = None
        if isolated:
            if handshake.warm_handoff_owner_id:
                raise ValueError("V2 repository replay cannot replace a Desktop runtime")
            if options.v2_integer_runtime:
                app = _build_integer_runtime(
                    session_token,
                    handshake.integer_site,
                    options.renderer_origin,
                    handshake.integer_syslog,
                    handshake.integer_quick_ping,
                    handshake.integer_heartbeat,
                )
            else:
                app = _build_v2_repository_replay(
                    session_token, handshake.ground_terminal_pin, synthetic_syslog=options.v2_synthetic_syslog,
                    synthetic_syslog_alias=handshake.synthetic_syslog_alias,
                )
            lock = nullcontext()
        else:
            collection_profile = os.environ.get("NETCONSOLE_COLLECTION_MODE", "").strip().casefold()
            if collection_profile not in {"", "disabled", "enabled", "standard"}:
                # An invalid opt-out must not fall back to ordinary acquisition.
                raise ValueError("NETCONSOLE_COLLECTION_MODE must be disabled, enabled, or standard for Electron Desktop")
            reject_legacy_desktop_on_v2_root(None)
            _emit_startup_stage("paths_resolving", started_at)
            paths = PathResolver()
            if hasattr(paths, "data_root"):
                reject_legacy_desktop_on_v2_root(paths.data_root)
                data_environment(paths.data_root)
            _emit_startup_stage("paths_resolved", started_at)
            _log_host_environment_summary(paths)
            _emit_startup_stage("instance_lock_acquiring", started_at)
            active_site_id = str(os.environ.get("NETCONSOLE_ACTIVE_SITE_ID") or "").strip()
            lock = BackendInstanceLock(
                paths,
                active_site_id=active_site_id,
                warm_handoff_owner_id=handshake.warm_handoff_owner_id,
            )
        with lock as instance_lock:
            if not isolated:
                _emit_startup_stage("instance_lock_acquired", started_at)
                read_only_snapshot = (
                    os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
                    and os.environ.get("NETCONSOLE_SITE_DATA_MODE", "").strip().casefold() == "read_only"
                )
                if getattr(instance_lock, "warm_handoff", False):
                    _emit_startup_stage("storage_manifest_reused", started_at)
                elif read_only_snapshot:
                    validate_storage_manifest_read_only(paths)
                    _emit_startup_stage("storage_manifest_read_only_validated", started_at)
                else:
                    _emit_startup_stage("storage_manifest_preparing", started_at)
                    prepare_storage_manifest(paths)
                    _emit_startup_stage("storage_manifest_ready", started_at)
            _emit_startup_stage("listener_binding", started_at)
            listener = socket.create_server((options.host, options.port), family=socket.AF_INET)
            actual_port = int(listener.getsockname()[1])
            try:
                _emit_startup_stage("listener_bound", started_at)
                print(
                    json.dumps(
                        {
                            "event": "netconsole.electron_backend.listening",
                            "host": options.host,
                            "port": actual_port,
                        },
                        separators=(",", ":"),
                    ),
                    flush=True,
                )
                _emit_startup_stage("application_building", started_at)
                if app is None:
                    from netconsole.backend.api.main import ActiveSiteStartupError

                    try:
                        app = build_app(
                            options,
                            session_token,
                            paths=paths,
                            startup_stage=lambda stage: _emit_startup_stage(stage, started_at),
                        )
                    except ActiveSiteStartupError as exc:
                        active_site_recovery = exc.recovery_sites
                        raise
                _emit_startup_stage("application_built", started_at)
                _emit_startup_stage("listener_ready", started_at)
                server = _DesktopUvicornServer(
                    uvicorn.Config(
                        app,
                        host=options.host,
                        port=actual_port,
                        log_level="warning",
                        access_log=False,
                        loop=_desktop_uvicorn_loop(),
                        ws=_DesktopWebSocketProtocol,
                    )
                )
                app.state.electron_uvicorn_server = server
                _emit_shutdown_component(
                    sys.stdout,
                    "uvicorn",
                    "RUNNING",
                    "server_loop",
                    requested_at=started_at,
                    active_tasks=0,
                    active_connections=0,
                    active_processes=1,
                )
                control_thread = threading.Thread(
                    target=watch_control_stream,
                    args=(control_stream, server, sys.stdout, lambda: _begin_runtime_shutdown(app, sys.stdout)),
                    kwargs={"restart_app": None if isolated else app},
                    name="netconsole-electron-control",
                    daemon=True,
                )
                control_thread.start()
                server.run(sockets=[listener])
                requires_collection_drain = (
                    options.v2_synthetic_syslog or handshake.integer_syslog is not None
                    or handshake.integer_quick_ping is not None or handshake.integer_heartbeat is not None
                )
                if requires_collection_drain and not _restart_drain_succeeded(app, server):
                    raise RuntimeError("isolated collection shutdown not confirmed")
                _emit_shutdown_component(
                    sys.stdout,
                    "uvicorn",
                    "STOPPED",
                    "server_loop",
                    requested_at=started_at,
                    active_tasks=0,
                    active_connections=0,
                    active_processes=0,
                )
                _stop_shutdown_progress_monitor(app)
                _emit_shutdown_progress_from_app(app, sys.stdout, "persistence_draining")
                restart_reason = getattr(app.state, "restart_reason", None)
                if not isolated and restart_reason is None and not _restart_drain_succeeded(app, server):
                    # A released listener does not establish that the Ground
                    # services (or other lifespan components) drained safely.
                    _emit_shutdown_component(
                        sys.stdout,
                        "backend_runtime",
                        "FAILED",
                        "shutdown_drain_unconfirmed",
                        requested_at=getattr(app.state, "shutdown_requested_at", None),
                        failure_reason="DRAIN_UNCONFIRMED",
                    )
                    print('{"event":"netconsole.electron_backend.shutdown_failed","reason":"DRAIN_UNCONFIRMED"}',
                          flush=True)
                    return 4
                _emit_shutdown_component(
                    sys.stdout,
                    "backend_runtime",
                    "STOPPED",
                    "shutdown_complete",
                    requested_at=getattr(app.state, "shutdown_requested_at", None),
                    active_tasks=len(server.server_state.tasks),
                    active_connections=len(server.server_state.connections),
                    active_threads=threading.active_count(),
                    active_processes=0,
                )
                if restart_reason:
                    print(json.dumps({
                        "event": "netconsole.electron_backend.restart_drain",
                        "successful": _restart_drain_succeeded(app, server),
                    }), file=sys.stdout, flush=True)
                emit_shutdown_complete(sys.stdout)
                wait_for_exit_command(control_stream)
            finally:
                listener.close()
    except Exception as exc:
        print(
            json.dumps(
                {
                    "event": "netconsole.electron_backend.startup_failed",
                    "message": (
                        "Synthetic Syslog development startup refused or failed" if options.v2_synthetic_syslog
                        else "V2 integer development startup refused or failed" if options.v2_integer_runtime
                        else "V2 repository replay startup refused or failed" if isolated else str(exc)
                    ),
                    **(
                        {"active_site_recovery": active_site_recovery}
                        if active_site_recovery is not None
                        else {}
                    ),
                },
                ensure_ascii=True,
                separators=(",", ":"),
            ),
            flush=True,
        )
        return 3
    return 0


def _desktop_uvicorn_loop() -> str:
    # A peer reset can interrupt the Windows Proactor transport's cleanup before
    # it detaches from the server, leaving Server.wait_closed() pending.
    return "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"


def _restart_drain_succeeded(app: FastAPI, server: uvicorn.Server) -> bool:
    lifespan = server.lifespan
    return (
        not getattr(app.state, "shutdown_failed", False)
        and not lifespan.shutdown_failed
        and not lifespan.error_occurred
    )


class _DesktopUvicornServer(uvicorn.Server):
    async def shutdown(self, sockets=None) -> None:
        started = perf_counter()
        requested_at = getattr(self.config.app.state, "shutdown_requested_at", None)

        def emit_snapshot(component: str, status: str, phase: str) -> None:
            _emit_shutdown_component(
                sys.stdout,
                component,
                status,
                phase,
                requested_at=requested_at,
                active_tasks=len(self.server_state.tasks),
                active_connections=len(self.server_state.connections),
                active_processes=0,
                started_at=started,
            )

        emit_snapshot("uvicorn", "STOP_REQUESTED", "closing_listener")
        try:
            await super().shutdown(sockets=sockets)
        except BaseException as exc:
            _emit_shutdown_component(
                sys.stdout,
                "uvicorn",
                "FAILED",
                "server_shutdown",
                requested_at=requested_at,
                active_tasks=len(self.server_state.tasks),
                active_connections=len(self.server_state.connections),
                failure_reason=exc.__class__.__name__,
                started_at=started,
            )
            raise
        emit_snapshot("uvicorn", "STOPPED", "server_shutdown_complete")

    async def _wait_tasks_to_complete(self) -> None:
        state = self.server_state
        requested_at = getattr(self.config.app.state, "shutdown_requested_at", None)
        started = perf_counter()

        async def report_pending() -> None:
            last_reported_at = 0.0
            while True:
                counts = (len(state.connections), len(state.tasks))
                now = perf_counter()
                if counts != (0, 0) and now - last_reported_at >= 1.0:
                    phase = (
                        "http_connections"
                        if counts[0]
                        else "asgi_tasks"
                        if counts[1]
                        else "listener_close"
                    )
                    _emit_shutdown_component(
                        sys.stdout,
                        "uvicorn_drain",
                        "DRAINING" if any(counts) else "RUNNING",
                        phase,
                        requested_at=requested_at,
                        active_tasks=counts[1],
                        active_connections=counts[0],
                        started_at=started,
                    )
                    last_reported_at = now
                await asyncio.sleep(1.0)

        monitor = asyncio.create_task(report_pending())
        try:
            await super()._wait_tasks_to_complete()
        except BaseException as exc:
            _emit_shutdown_component(
                sys.stdout,
                "uvicorn_drain",
                "FAILED",
                "wait_tasks_to_complete",
                requested_at=requested_at,
                active_tasks=len(state.tasks),
                active_connections=len(state.connections),
                failure_reason=exc.__class__.__name__,
                started_at=started,
            )
            raise
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        _emit_shutdown_component(
            sys.stdout,
            "uvicorn_drain",
            "STOPPED",
            "wait_tasks_to_complete",
            requested_at=requested_at,
            active_tasks=len(state.tasks),
            active_connections=len(state.connections),
            started_at=started,
        )


def _emit_startup_stage(stage: str, started_at: float) -> None:
    startup_profile().mark(f"backend.stage.{stage}", stage=stage)
    print(
        json.dumps(
            {
                "event": "netconsole.electron_backend.startup_stage",
                "stage": stage,
                "elapsed_ms": round((monotonic() - started_at) * 1000, 3),
            },
            separators=(",", ":"),
        ),
        flush=True,
    )


def watch_control_stream(
    stream: TextIO,
    server: uvicorn.Server,
    output: TextIO | None = None,
    on_shutdown: Callable[[], None] | None = None,
    *,
    restart_app: FastAPI | None = None,
) -> None:
    for raw in stream:
        if len(raw) > 4096:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        restarting = False
        if restart_app is not None and isinstance(payload, dict):
            command = payload.get("command")
            ticket = payload.get("ticket")
            if isinstance(ticket, str) and re.fullmatch(r"[a-f0-9-]{36}", ticket):
                admission = restart_app.state.restart_admission
                if command == "prepare_restart":
                    snapshot = _prepare_runtime_restart(restart_app, ticket)
                    print(json.dumps({
                        "event": "netconsole.electron_backend.restart_prepared",
                        "ticket": ticket,
                        **snapshot,
                    }), file=output or sys.stdout, flush=True)
                    continue
                if command == "cancel_restart":
                    admission.release(ticket)
                    continue
                reason = payload.get("reason")
                if command == "shutdown" and reason in ("scheduled_restart", "manual_restart"):
                    if not admission.commit(ticket):
                        continue
                    restart_app.state.restart_reason = reason
                    restarting = True
        if restarting or payload == {"command": "shutdown"}:
            if on_shutdown is not None:
                on_shutdown()
            emit_shutdown_received(output or sys.stdout)
            server.should_exit = True
            return
    server.should_exit = True


def _prepare_runtime_restart(app: FastAPI, ticket: str) -> dict[str, object]:
    """Reserve the shutdown boundary before inspecting potentially active services."""
    state = app.state
    admission = state.restart_admission
    if not state.accepting_work or state.runtime_services_status not in {"ready", "degraded"}:
        return {"ready": False, "reason": "runtime_unavailable"}
    reserved, active = admission.reserve(ticket)
    if not reserved:
        return {"ready": False, "reason": "active_requests", "active_requests": active}
    snapshot: dict[str, object] = {"active_requests": active}
    ready = False
    try:
        tasks = state.task_service.active_task_snapshot()
        snapshot["active_tasks"] = tasks["active_tasks"]
        snapshot["active_workers"] = tasks["active_workers"]
        snapshot["process_budget_active"] = int(tasks.get("process_budget_active", 0) or 0)
        terminal_count = len(state.terminal_session_manager.list_active())
        sftp_count = sum(
            str(item.get("state", "")).upper() in {"CONNECTING", "CONNECTED"}
            for item in state.terminal_sftp_manager.list_sessions()
        )
        snapshot["active_sessions"] = terminal_count + sftp_count
        ground = state.ground_unattended_supervisor
        if ground is not None:
            snapshot["ground_active"] = ground.repository.get_active_run() is not None
            raw = ground.syslog_receiver.health_snapshot()
            snapshot["raw_queue"] = raw["udp_queue_length"]
            snapshot["parser_queue"] = raw["parser_queue_size"]
            snapshot["sqlite_pending"] = raw["database_pending_count"]
        if snapshot["active_tasks"] or snapshot["active_workers"] or snapshot["process_budget_active"]:
            return {**snapshot, "ready": False, "reason": "active_tasks"}
        if snapshot["active_sessions"]:
            return {**snapshot, "ready": False, "reason": "active_sessions"}
        if snapshot.get("sqlite_pending"):
            return {**snapshot, "ready": False, "reason": "ground_sqlite_pending"}
        ready = state.accepting_work
        return {**snapshot, "ready": ready, "reason": "" if ready else "runtime_unavailable"}
    except Exception:
        return {**snapshot, "ready": False, "reason": "activity_unknown"}
    finally:
        if not ready:
            admission.release(ticket)


def _begin_runtime_shutdown(app: FastAPI, output: TextIO) -> None:
    """Close task admission before uvicorn starts lifespan teardown."""
    app.state.shutdown_requested_at = perf_counter()
    app.state.accepting_work = False
    signal_collection = getattr(app.state, "signal_integer_collection_shutdown", None)
    if callable(signal_collection):
        signal_collection()
    begin_shutdown = getattr(app.state, "task_service", None)
    begin_shutdown = getattr(begin_shutdown, "begin_shutdown", None)
    snapshot = begin_shutdown() if callable(begin_shutdown) else {}
    app.state.shutdown_task_snapshot = snapshot if isinstance(snapshot, dict) else {}
    emit_shutdown_progress(
        output,
        "draining_tasks",
        active_tasks=snapshot.get("active_tasks") if isinstance(snapshot, dict) else None,
        active_workers=snapshot.get("active_workers") if isinstance(snapshot, dict) else None,
    )
    _start_shutdown_progress_monitor(
        app,
        output,
        initial_snapshot=snapshot if isinstance(snapshot, dict) else None,
    )


def _emit_shutdown_component(
    output: TextIO,
    component_name: str,
    status: str,
    phase: str,
    *,
    requested_at: float | None = None,
    active_tasks: int | None = None,
    active_connections: int | None = None,
    active_threads: int | None = None,
    active_sockets: int | None = None,
    active_processes: int | None = None,
    pending_transactions: int | None = None,
    failure_reason: str = "",
    started_at: float | None = None,
) -> None:
    now = perf_counter()
    payload = {
        "event": "netconsole.electron_backend.shutdown_component",
        "component_name": component_name,
        "status": status,
        "phase": phase,
        "requested_at": requested_at,
        "started_at": started_at or now,
        "completed_at": now if status in {"STOPPED", "FAILED", "TIMEOUT"} else None,
        "shutdown_duration_ms": round((now - started_at) * 1000, 3) if started_at else None,
        "active_tasks": active_tasks,
        "active_connections": active_connections,
        "active_threads": active_threads,
        "active_sockets": active_sockets,
        "active_processes": active_processes,
        "pending_transactions": pending_transactions,
        "failure_reason": failure_reason,
    }
    print(json.dumps(payload, separators=(",", ":")), file=output, flush=True)


def _start_shutdown_progress_monitor(
    app: FastAPI,
    output: TextIO,
    *,
    initial_snapshot: dict[str, object] | None = None,
) -> None:
    if getattr(app.state, "shutdown_progress_thread", None) is not None:
        return
    stop_event = threading.Event()
    app.state.shutdown_progress_stop = stop_event

    def monitor() -> None:
        previous: tuple[int | None, int | None] | None = (
            (
                initial_snapshot.get("active_tasks"),
                initial_snapshot.get("active_workers"),
            )
            if initial_snapshot is not None
            else None
        )
        while not stop_event.wait(0.2):
            snapshot_factory = getattr(getattr(app.state, "task_service", None), "active_task_snapshot", None)
            snapshot = snapshot_factory() if callable(snapshot_factory) else {}
            if not isinstance(snapshot, dict):
                continue
            counts = (
                snapshot.get("active_tasks"),
                snapshot.get("active_workers"),
            )
            if counts == previous:
                continue
            previous = counts
            emit_shutdown_progress(
                output,
                "draining_tasks",
                active_tasks=counts[0],
                active_workers=counts[1],
            )

    thread = threading.Thread(
        target=monitor,
        name="netconsole-shutdown-progress",
        daemon=True,
    )
    app.state.shutdown_progress_thread = thread
    thread.start()


def _stop_shutdown_progress_monitor(app: FastAPI) -> None:
    stop_event = getattr(app.state, "shutdown_progress_stop", None)
    thread = getattr(app.state, "shutdown_progress_thread", None)
    if stop_event is None:
        return
    stop_event.set()
    if isinstance(thread, threading.Thread) and thread is not threading.current_thread():
        thread.join(timeout=1.0)
    app.state.shutdown_progress_stop = None
    app.state.shutdown_progress_thread = None


def _log_host_environment_summary(paths: PathResolver) -> None:
    """Profile reads are advisory; never trigger synchronous hardware discovery."""
    profile = read_host_environment_profile(paths.host_environment_profile_path)
    if profile is None:
        return
    try:
        def value(group: object, key: str) -> object:
            item = getattr(group, "get", lambda *_: None)(key)
            return getattr(item, "value", "unknown")

        print(
            "HOST_ENVIRONMENT "
            f"os={value(profile.os, 'platform')} "
            f"cpu_logical={value(profile.cpu, 'logical_processors')} "
            f"memory_bytes={value(profile.memory, 'bytes')} "
            f"virtualization={value(profile.virtualization, 'status')}",
            file=sys.stderr,
            flush=True,
        )
        print(
            "STORAGE_ENVIRONMENT "
            f"volume={value(profile.storage, 'volume')} "
            f"media={value(profile.storage, 'media_type')} "
            f"hardware_raid={value(profile.storage, 'hardware_raid')} "
            f"raid_level={value(profile.storage, 'raid_level')}",
            file=sys.stderr,
            flush=True,
        )
    except Exception:
        return


def _emit_shutdown_progress_from_app(app: FastAPI, output: TextIO, phase: str) -> None:
    snapshot_factory = getattr(getattr(app.state, "task_service", None), "active_task_snapshot", None)
    snapshot = snapshot_factory() if callable(snapshot_factory) else {}
    emit_shutdown_progress(
        output,
        phase,
        active_tasks=snapshot.get("active_tasks") if isinstance(snapshot, dict) else None,
        active_workers=snapshot.get("active_workers") if isinstance(snapshot, dict) else None,
    )


def emit_shutdown_received(output: TextIO) -> None:
    print(
        '{"event":"netconsole.electron_backend.shutdown_received"}',
        file=output,
        flush=True,
    )


def emit_shutdown_progress(
    output: TextIO,
    phase: str,
    *,
    active_tasks: int | None = None,
    active_workers: int | None = None,
) -> None:
    payload: dict[str, object] = {
        "event": "netconsole.electron_backend.shutdown_progress",
        "phase": str(phase),
    }
    if active_tasks is not None:
        payload["active_tasks"] = max(0, int(active_tasks))
    if active_workers is not None:
        payload["active_workers"] = max(0, int(active_workers))
    print(json.dumps(payload, separators=(",", ":")), file=output, flush=True)


def emit_shutdown_complete(output: TextIO) -> None:
    print(
        '{"event":"netconsole.electron_backend.shutdown_complete"}',
        file=output,
        flush=True,
    )


def emit_shutdown_ack(output: TextIO) -> None:
    """Legacy command-receipt signal; it never proves lifespan completion."""
    print(
        '{"event":"netconsole.electron_backend.shutdown_ack"}',
        file=output,
        flush=True,
    )


def wait_for_exit_command(stream: TextIO) -> None:
    for raw in stream:
        if len(raw) > 4096:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if payload == {"command": "exit"}:
            return


def _valid_port(value: str) -> int:
    port = int(value)
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 0 and 65535")
    return port


def _loopback_http_origin(value: str) -> str:
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError as exc:
        raise argparse.ArgumentTypeError("renderer origin has an invalid port") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or port is None
        or not 1 <= port <= 65535
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise argparse.ArgumentTypeError(
            "renderer origin must be an http://127.0.0.1:<port> origin"
        )
    return f"http://127.0.0.1:{port}"


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ElectronRuntimeOptions",
    "ElectronRuntimeHandshake",
    "build_app",
    "emit_shutdown_complete",
    "emit_shutdown_ack",
    "emit_shutdown_received",
    "emit_shutdown_progress",
    "main",
    "parse_options",
    "read_runtime_handshake",
    "read_session_token",
    "wait_for_exit_command",
    "watch_control_stream",
]
