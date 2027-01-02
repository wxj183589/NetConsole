"""Electron integer Syslog backends: formal Desktop adapter and TEST owner."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack, asynccontextmanager, closing
import hashlib
import json
import os
from pathlib import Path
import re
from secrets import compare_digest
import sqlite3
from threading import Event, Lock

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.application.rail_transit.v2_integer_syslog_desktop import (
    IntegerSyslogDesktopRuntime,
    TrustedIntegerSyslogDesktopApproval,
)
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.services.ground_unattended.integer_syslog_ingress import validate_integer_syslog_test_config
from netconsole.services.ground_unattended.integer_syslog_runtime import IntegerSyslogRuntimeSession
from netconsole.services.local_network_services.syslog_listener_config import SyslogListenerConfig
from netconsole.storage.v2_integer_syslog_test_receipt import IntegerSyslogTestReceiptStore

_API = "/api/v2/integer/syslog"
_CAPABILITY = "x-netconsole-syslog-start"
_CONFIG_REVISION = "x-netconsole-syslog-config-revision"
_NO_STORE = {"Cache-Control": "no-store"}


class IntegerSyslogDesktopApplication:
    """Formal Desktop facade; the host approval owns config and persistence."""

    def __init__(self, approval: TrustedIntegerSyslogDesktopApproval):
        self._runtime = IntegerSyslogDesktopRuntime(approval)

    @property
    def state(self):
        return self._runtime.state

    @property
    def address(self):
        return self._runtime.address

    @property
    def tcp_address(self):
        return self._runtime.tcp_address

    @property
    def udp_address(self):
        return self._runtime.udp_address

    @property
    def saved_listener(self) -> SyslogListenerConfig:
        return self._runtime.saved_listener

    @property
    def saved_revision(self) -> str:
        return self._runtime.saved_revision

    @property
    def loss_snapshot(self) -> dict[str, int | str]:
        return self._runtime.loss_snapshot

    def start(self) -> tuple[str, int]:
        return self._runtime.start()

    def stop(self, *, timeout: float = 2.0) -> bool:
        return self._runtime.stop(timeout=timeout)

    def request_shutdown(self) -> None:
        self._runtime.request_shutdown()

    def reopen(self) -> tuple[str, int]:
        return self._runtime.reopen()

    def readback(self) -> tuple[dict[str, object], ...]:
        return self._runtime.readback()


class IntegerSyslogTestApplication:
    def __init__(self, raw: object, *, directory: Path, site_id: int, launch_id: str, session_token: str):
        if (
            runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
            or type(raw) is not dict
            or raw.keys() != {"site_id", "launch_id", "run_id", "session_id", "stream_id", "start_capability"}
            or decode_id(raw["site_id"]) != site_id
            or raw["launch_id"] != launch_id
            or type(raw["start_capability"]) is not str
            or re.fullmatch(r"[a-z0-9]{48,96}", raw["start_capability"]) is None
            or compare_digest(raw["start_capability"], session_token)
        ):
            raise ValueError("invalid isolated integer Syslog authority")
        self._directory = directory
        self._site_id = site_id
        self._launch = launch_id
        self._run, self._session, self._stream = (decode_id(raw[k]) for k in ("run_id", "session_id", "stream_id"))
        self._capability: str | None = raw["start_capability"]
        self._lock = Lock()
        self._shutting_down = Event()
        self._session_owner: IntegerSyslogRuntimeSession | None = None
        self._resources: ExitStack | None = None
        self._terminal_count = 0
        self._has_committed_run = False
        self._state = "READY"
        self._terminal_loss: dict[str, int | str] = {}

    @asynccontextmanager
    async def lifespan(self, _app: FastAPI):
        try:
            yield
        finally:
            await asyncio.to_thread(self.close)

    def _check_scope(self, site_id: str, launch_id: str) -> None:
        if site_id != str(self._site_id) or launch_id != self._launch:
            raise HTTPException(409, "integer Syslog launch scope changed", headers=_NO_STORE)

    def _state_payload(self) -> dict:
        owner = self._session_owner
        state = owner.state.value if owner and self._state == "RUNNING" else self._state
        address = owner.address if owner and state in {"RUNNING", "PARTIAL"} else None
        observed = owner.loss_snapshot() if owner else self._terminal_loss
        loss = {key: value for key, value in observed.items() if value}
        return {
            "state": state,
            "port": address[1] if address else None,
            "confirmed_facts": len(owner.readback()) if owner and self._state == "RUNNING" else self._terminal_count,
            **({"observed_loss": loss} if loss else {}),
        }

    def _ensure_accepting(self, app: FastAPI) -> None:
        if self._shutting_down.is_set() or getattr(app.state, "accepting_work", True) is False:
            raise HTTPException(503, "integer Syslog runtime is stopping", headers=_NO_STORE)

    def _listener_intent(self) -> tuple[SyslogListenerConfig, str | None]:
        site = IntegerSite(self._directory.parent, self._site_id)
        if site.directory != self._directory:
            raise ValueError("integer Syslog settings site mismatch")
        row = site.read_syslog_settings()
        if row is None:
            return SyslogListenerConfig(), None
        config = SyslogListenerConfig(
            address=row["bind_address"], port=row["port"],
            tcp_enabled=row["tcp_enabled"], udp_enabled=row["udp_enabled"],
        )
        # Same settings for the same exact site yield the same revision across
        # runs/restarts; the launch and start capability still authorize execution.
        version = hashlib.sha256(
            json.dumps([str(self._site_id), config.as_settings()], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return config, version

    def _approved_listener_config(self, request: Request) -> SyslogListenerConfig | None:
        values = request.headers.getlist(_CONFIG_REVISION)
        if not values:
            return None  # Existing explicitly armed synthetic ephemeral mode.
        if len(values) != 1 or re.fullmatch(r"[0-9a-f]{64}", values[0]) is None:
            raise HTTPException(400, "invalid Syslog settings revision", headers=_NO_STORE)
        try:
            config, revision = self._listener_intent()
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            raise HTTPException(503, "Syslog settings unavailable", headers=_NO_STORE) from None
        if revision is None or not compare_digest(values[0], revision):
            raise HTTPException(409, "Syslog settings changed or are not saved", headers=_NO_STORE)
        try:
            validate_integer_syslog_test_config(config)
        except (TypeError, ValueError):
            raise HTTPException(400, "saved settings cannot bind outside isolated loopback", headers=_NO_STORE) from None
        return config

    def _open_and_start(self, config: SyslogListenerConfig | None) -> None:
        # Only a fresh, exclusively created managed run is eligible for write.
        # Prior receipts are never deleted, replaced, or re-opened by this endpoint.
        root = safe_path(self._directory / "integer-syslog")
        root.mkdir(exist_ok=True)
        directory = safe_path(root / str(self._run))
        directory.mkdir()
        raw_path = safe_path(directory / "integer-syslog.raw")
        index_path = safe_path(directory / "integer-syslog.sqlite3")
        pending = ExitStack()
        try:
            raw = pending.enter_context(raw_path.open("x+b", buffering=0))
            db = sqlite3.connect(index_path.as_uri() + "?mode=rwc", uri=True, check_same_thread=False)
            pending.callback(db.close)
            if db.execute("PRAGMA journal_mode=WAL").fetchone() != ("wal",):
                raise RuntimeError("isolated integer Syslog WAL unavailable")
            db.execute("PRAGMA synchronous=FULL")
            durable = IntegerSyslogTestReceiptStore(
                raw, db, site_id=self._site_id, run_id=self._run, session_id=self._session, raw_stream_id=self._stream,
            )
            owner = IntegerSyslogRuntimeSession(site_id=self._site_id, run_id=self._run, durable=durable)
            self._session_owner = owner
            self._resources = pending.pop_all()
            if self._shutting_down.is_set():
                owner.request_shutdown()
            owner.start(config=config)
        finally:
            pending.close()

    def request_shutdown(self) -> None:
        self._shutting_down.set()
        owner = self._session_owner
        if owner is not None:
            owner.request_shutdown()

    def close(self) -> None:
        with self._lock:
            self._capability = None
            if self._session_owner is None:
                if self._state == "READY":
                    self._state = "STOPPED"
                return
            if not self._session_owner.stop():
                self._state = "UNAVAILABLE"
                raise RuntimeError("integer Syslog drain not confirmed")
            assert self._resources is not None
            try:
                self._terminal_loss = self._session_owner.loss_snapshot()
                self._terminal_count = len(self._session_owner.readback())
                self._state = "UNAVAILABLE" if self._terminal_loss.get("failure_code") else "STOPPED"
                self._has_committed_run = self._state == "STOPPED"
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                self._terminal_loss.setdefault("failure_code", "EVIDENCE_READ_FAILED")
                self._state = "UNAVAILABLE"
                raise
            finally:
                self._resources.close()
                self._resources = None
                self._session_owner = None

    def _read_history(self, *, after_sequence: int, start_ns: int, end_ns: int, limit: int) -> dict:
        directory = safe_path(self._directory / "integer-syslog" / str(self._run))
        raw_path = safe_path(directory / "integer-syslog.raw")
        index_path = safe_path(directory / "integer-syslog.sqlite3")
        with raw_path.open("rb", buffering=0) as raw, closing(
            sqlite3.connect(index_path.as_uri() + "?mode=ro", uri=True)
        ) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            store = IntegerSyslogTestReceiptStore(
                raw, db, site_id=self._site_id, run_id=self._run, session_id=self._session,
                raw_stream_id=self._stream, read_only=True,
            )
            result = store.read_verified_history(
                after_sequence=after_sequence, start_ns=start_ns, end_ns=end_ns, limit=limit,
            )
            for row in result["items"]:
                for key in ("site_id", "run_id", "session_id", "raw_stream_id"):
                    row[key] = encode_id(row[key])
                row["received_ns"] = str(row["received_ns"])
            return result

    def register(self, app: FastAPI) -> None:
        @app.post(f"{_API}/start")
        def start(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            self._check_scope(site_id, launch_id)
            self._ensure_accepting(app)
            supplied = request.headers.getlist(_CAPABILITY)
            with self._lock:
                self._ensure_accepting(app)
                if self._capability is None:
                    raise HTTPException(409, "integer Syslog start authority used", headers=_NO_STORE)
                if (
                    len(supplied) != 1
                    or not supplied[0].isascii()
                    or not compare_digest(supplied[0], self._capability)
                ):
                    raise HTTPException(403, "integer Syslog start authority required", headers=_NO_STORE)
                config = self._approved_listener_config(request)
                self._capability = None
                try:
                    self._open_and_start(config)
                    self._state = "RUNNING"
                    result = self._state_payload()
                except (OSError, RuntimeError, ValueError, sqlite3.Error):
                    self._state = "UNAVAILABLE"
                    raise HTTPException(503, "integer Syslog runtime unavailable", headers=_NO_STORE) from None
            response.headers.update(_NO_STORE)
            return result

        @app.get(f"{_API}/listener-settings")
        def listener_settings(response: Response, site_id: str, launch_id: str) -> dict:
            self._check_scope(site_id, launch_id)
            try:
                config, revision = self._listener_intent()
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                raise HTTPException(503, "Syslog settings unavailable", headers=_NO_STORE) from None
            response.headers.update(_NO_STORE)
            return {
                **config.as_settings(), "revision": revision,
                "saved": revision is not None, "auto_start": False,
            }

        @app.get(f"{_API}/status")
        def status(response: Response, site_id: str, launch_id: str) -> dict:
            self._check_scope(site_id, launch_id)
            response.headers.update(_NO_STORE)
            with self._lock:
                return self._state_payload()

        @app.get(f"{_API}/history")
        def history(
            response: Response, site_id: str, launch_id: str, run_id: str, session_id: str,
            start_ns: int, end_ns: int, after_sequence: int = 0, limit: int = 50,
        ) -> dict:
            # Registered only for the opt-in Syslog owner behind the existing desktop session middleware.
            self._check_scope(site_id, launch_id)
            if run_id != str(self._run) or session_id != str(self._session):
                raise HTTPException(409, "integer Syslog History run scope changed", headers=_NO_STORE)
            if (
                not 0 <= after_sequence <= 2**63 - 1
                or not 0 <= start_ns < end_ns <= 2**63 - 1
                or not 1 <= limit <= 100
            ):
                raise HTTPException(400, "invalid Syslog History cursor, interval or page size", headers=_NO_STORE)
            with self._lock:
                if self._state == "UNAVAILABLE":
                    raise HTTPException(503, "Syslog History evidence unavailable", headers=_NO_STORE)
                if self._state != "STOPPED" or not self._has_committed_run:
                    raise HTTPException(409, "Syslog History requires an explicitly stopped run", headers=_NO_STORE)
                try:
                    result = self._read_history(
                        after_sequence=after_sequence, start_ns=start_ns, end_ns=end_ns, limit=limit,
                    )
                except (OSError, RuntimeError, ValueError, sqlite3.Error):
                    raise HTTPException(503, "Syslog History evidence unavailable", headers=_NO_STORE) from None
            response.headers.update(_NO_STORE)
            return result

        @app.post(f"{_API}/stop")
        def stop(response: Response, site_id: str, launch_id: str) -> dict:
            self._check_scope(site_id, launch_id)
            response.headers.update(_NO_STORE)
            try:
                self.close()
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                raise HTTPException(503, "integer Syslog drain not confirmed", headers=_NO_STORE) from None
            with self._lock:
                return self._state_payload()
