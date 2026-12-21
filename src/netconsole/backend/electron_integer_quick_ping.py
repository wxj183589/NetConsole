"""Authenticated, isolated Electron TEST ownership for one integer Quick Ping run."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import os
import re
from secrets import compare_digest
from sqlite3 import Error as SQLiteError
from threading import Event, Lock, Thread

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.application.rail_transit.v2_integer_quick_ping import (
    IntegerQuickPingOwner, read_verified_integer_quick_ping_facts,
)
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_integer_quick_ping import (
    TEST_CANCELLED, TEST_FAILED, IntegerQuickPingRequest,
    require_integer_quick_ping_facts_schema, require_integer_quick_ping_task, resolve_integer_quick_ping_target,
)

_API = "/api/v2/integer/quick-ping"
_START_HEADER = "x-netconsole-quick-ping-start"
_NO_STORE = {"Cache-Control": "no-store"}
_IDS = ("site_id", "task_id", "session_id", "source_id", "generation_id", "device_id", "address_id")
_DRAIN_SECONDS = 12.0


class IntegerQuickPingTestApplication:
    def __init__(self, raw: object, *, site: IntegerSite, launch_id: str, session_token: str):
        if (
            runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
            or type(raw) is not dict
            or raw.keys() != {*_IDS, "role", "launch_id", "start_capability"}
            or raw["launch_id"] != launch_id
            or type(raw["start_capability"]) is not str
            or re.fullmatch(r"[a-z0-9]{48,96}", raw["start_capability"]) is None
            or compare_digest(raw["start_capability"], session_token)
        ):
            raise ValueError("invalid isolated integer Quick Ping authority")
        request = IntegerQuickPingRequest(**{key: decode_id(raw[key]) for key in _IDS}, role=raw["role"])
        self._target = resolve_integer_quick_ping_target(site, request)
        require_integer_quick_ping_facts_schema(site)
        self._owner = IntegerQuickPingOwner(site, request)
        self._site = site
        self._launch_id = launch_id
        self._authority: str | None = raw["start_capability"]
        self._lock = Lock()
        self._shutting_down = Event()
        self._worker: Thread | None = None
        self._state = "READY"
        self._samples = 0
        self._receipts = 0
        self._drain_unconfirmed = False

    @asynccontextmanager
    async def lifespan(self, _app: FastAPI):
        try:
            yield
        finally:
            if not await asyncio.to_thread(self._stop_and_join):
                raise RuntimeError("integer Quick Ping TEST drain not confirmed")

    def _verify_scope(self, site_id: str, launch_id: str) -> None:
        if site_id != str(self._site.site_id) or launch_id != self._launch_id:
            raise HTTPException(409, "integer Quick Ping launch scope changed", headers=_NO_STORE)

    def _payload(self) -> dict:
        return {
            "state": self._state,
            "samples": self._samples,
            "sealed_receipts": self._receipts,
            "drain_unconfirmed": self._drain_unconfirmed,
        }

    def _execute(self) -> None:
        try:
            outcome = self._owner.capture()
        except Exception:  # noqa: BLE001 - preserve owner failure without logging evidence or capabilities
            state = "FAILED_UNCONFIRMED"
            for durable, visible in ((TEST_CANCELLED, "CANCELLED"), (TEST_FAILED, "FAILED")):
                try:
                    require_integer_quick_ping_task(self._site, self._target, durable)
                except (OSError, RuntimeError, ValueError, SQLiteError):
                    continue
                state = visible
                break
            with self._lock:
                self._state = state
        else:
            with self._lock:
                self._state = "COMPLETED"
                self._samples = len(outcome.samples)
                self._receipts = len(outcome.replay.receipts)

    def request_shutdown(self) -> None:
        self._shutting_down.set()
        self._owner.stop()

    def _stop_and_join(self) -> bool:
        self.request_shutdown()
        with self._lock:
            self._authority = None
            worker = self._worker
            if self._state == "READY":
                self._state = "STOPPED"
        if worker is not None:
            worker.join(_DRAIN_SECONDS)
        drained = (worker is None or not worker.is_alive()) and self._owner.child_exit_confirmed()
        if not drained:
            with self._lock:
                self._drain_unconfirmed = True
        return drained

    def _check_accepting(self, app: FastAPI) -> None:
        if self._shutting_down.is_set() or getattr(app.state, "accepting_work", True) is False:
            raise HTTPException(503, "integer Quick Ping runtime is stopping", headers=_NO_STORE)

    def register(self, app: FastAPI) -> None:
        @app.post(f"{_API}/start", status_code=202)
        def start(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            self._verify_scope(site_id, launch_id)
            self._check_accepting(app)
            supplied = request.headers.getlist(_START_HEADER)
            with self._lock:
                self._check_accepting(app)
                if self._authority is None:
                    raise HTTPException(409, "integer Quick Ping start authority used", headers=_NO_STORE)
                if len(supplied) != 1 or not supplied[0].isascii() or not compare_digest(supplied[0], self._authority):
                    raise HTTPException(403, "integer Quick Ping start authority required", headers=_NO_STORE)
                self._authority = None
                self._worker = Thread(target=self._execute, name="integer-test-quick-ping", daemon=False)
                self._state = "RUNNING"
                try:
                    self._worker.start()
                except RuntimeError:
                    self._worker = None
                    self._state = "FAILED_UNCONFIRMED"
                    raise HTTPException(503, "integer Quick Ping worker did not start", headers=_NO_STORE) from None
                result = self._payload()
            response.headers.update(_NO_STORE)
            return result

        @app.get(f"{_API}/status")
        def status(response: Response, site_id: str, launch_id: str) -> dict:
            self._verify_scope(site_id, launch_id)
            response.headers.update(_NO_STORE)
            with self._lock:
                return self._payload()

        @app.get(f"{_API}/facts")
        def facts(response: Response, site_id: str, launch_id: str) -> dict:
            self._verify_scope(site_id, launch_id)
            response.headers.update(_NO_STORE)
            with self._lock:
                if self._state != "COMPLETED":
                    raise HTTPException(409, "integer Quick Ping Facts are not confirmed", headers=_NO_STORE)
            try:
                rows = read_verified_integer_quick_ping_facts(self._site, self._target)
            except (OSError, RuntimeError, ValueError, SQLiteError):
                raise HTTPException(503, "integer Quick Ping Facts verification failed", headers=_NO_STORE) from None
            return {"facts": [
                {"receipt_sequence": seq, "receipt_digest": digest, "received_at": stamp,
                 "probe_sequence": probe, "outcome": "REPLY" if reply else "NO_REPLY", "rtt_ms": rtt}
                for seq, digest, stamp, probe, reply, rtt in rows
            ]}

        @app.post(f"{_API}/stop")
        def stop(response: Response, site_id: str, launch_id: str) -> dict:
            self._verify_scope(site_id, launch_id)
            if not self._stop_and_join():
                raise HTTPException(503, "integer Quick Ping TEST drain not confirmed", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            with self._lock:
                return self._payload()
