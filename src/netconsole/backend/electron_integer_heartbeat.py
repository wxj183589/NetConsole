"""Authenticated one-use native Heartbeat in the isolated integer Electron TEST backend."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from sqlite3 import Error as SQLiteError
from threading import Event, Lock

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.application.rail_transit.v2_integer_managed_owner import (
    IntegerManagedCapacityFull, IntegerManagedOwner, IntegerManagedOwnerStopping, IntegerManagedProfile,
    IntegerManagedStartUsed,
    IntegerManagedTask, IntegerManagedTestManifest, IntegerManagedWorkerNotStarted,
)
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_integer_heartbeat_test import (
    HeartbeatClaim, IntegerHeartbeatTestScope, require_heartbeat_test_claim, require_heartbeat_test_history,
)
from netconsole.services.ground_unattended import heartbeat_v2 as native_heartbeat

_API = "/api/v2/integer/heartbeat"
_START = "x-netconsole-heartbeat-start"
_NO_STORE = {"Cache-Control": "no-store"}


class IntegerHeartbeatTestApplication:
    def __init__(self, raw: object, *, site: IntegerSite, launch_id: str, session_token: str):
        manifest = IntegerManagedTestManifest.from_raw(
            raw, launch_id=launch_id, session_token=session_token,
            expected_task=IntegerManagedTask.HEARTBEAT, expected_profile=IntegerManagedProfile.HEARTBEAT,
        )
        scope = IntegerHeartbeatTestScope(
            manifest.site_id, manifest.task_id, manifest.session_id, manifest.source_id,
            manifest.generation_id, manifest.device_id, manifest.address_id, manifest.role,
        )
        require_heartbeat_test_claim(site, scope, HeartbeatClaim.ADMITTED, current_target=True)
        require_heartbeat_test_history(site)
        native_heartbeat._require_windows_loopback_runner()
        self._site, self._scope, self._launch_id = site, scope, launch_id
        self._stop = Event()
        self._lock, self._child_lock = Lock(), Lock()
        self._child = None
        self._receipts = 0
        self._owner = IntegerManagedOwner(
            manifest, capture=self._capture, stop=self._stop.set, child_exit_confirmed=self._exit_confirmed,
            on_completed=self._completed, on_failed=self._failed, thread_name="integer-test-heartbeat",
        )

    def _observe_child(self, child) -> None:
        with self._child_lock:
            self._child = child

    def _exit_confirmed(self) -> bool:
        with self._child_lock:
            return self._child is None or self._child.poll() is not None

    def _capture(self):
        return native_heartbeat.capture_windows_test_integer_heartbeat(
            self._site, self._scope, stop_event=self._stop, process_observer=self._observe_child,
        )

    def _completed(self, replay) -> None:
        with self._lock:
            self._receipts = len(replay.receipts)

    def _failed(self, _error: Exception) -> str:
        for durable, visible in ((HeartbeatClaim.CANCELLED, "CANCELLED"), (HeartbeatClaim.FAILED, "FAILED")):
            try:
                require_heartbeat_test_claim(self._site, self._scope, durable)
            except (OSError, RuntimeError, ValueError, SQLiteError):
                continue
            return visible
        return "FAILED_UNCONFIRMED"

    def request_shutdown(self) -> None:
        self._owner.request_shutdown()

    def _stop_and_join(self) -> bool:
        return self._owner.stop_and_join()

    @asynccontextmanager
    async def lifespan(self, _app: FastAPI):
        try:
            yield
        finally:
            if not await asyncio.to_thread(self._stop_and_join):
                raise RuntimeError("integer Heartbeat TEST drain not confirmed")

    def _verify_scope(self, site_id: str, launch_id: str) -> None:
        if (site_id, launch_id) != (str(self._scope.site_id), self._launch_id):
            raise HTTPException(409, "integer Heartbeat launch scope changed", headers=_NO_STORE)

    def _status(self) -> dict:
        snapshot = self._owner.snapshot()
        complete = snapshot.state == "COMPLETED"
        return {
            "state": snapshot.state, "confirmed_facts": 3 if complete else 0,
            "sealed_receipts": self._receipts if complete else 0, "drain_unconfirmed": snapshot.drain_unconfirmed,
        }

    def register(self, app: FastAPI) -> None:
        @app.post(f"{_API}/start", status_code=202)
        def start(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            self._verify_scope(site_id, launch_id)
            with self._lock:
                if getattr(app.state, "accepting_work", True) is False:
                    raise HTTPException(503, "integer Heartbeat runtime is stopping", headers=_NO_STORE)
                try:
                    self._owner.start(request.headers.getlist(_START))
                except PermissionError:
                    raise HTTPException(403, "integer Heartbeat start authority required", headers=_NO_STORE) from None
                except IntegerManagedOwnerStopping:
                    raise HTTPException(503, "integer Heartbeat runtime is stopping", headers=_NO_STORE) from None
                except IntegerManagedCapacityFull:
                    raise HTTPException(503, "integer native process capacity is temporarily full", headers=_NO_STORE) from None
                except IntegerManagedWorkerNotStarted:
                    raise HTTPException(503, "integer Heartbeat worker did not start", headers=_NO_STORE) from None
                except IntegerManagedStartUsed:
                    raise HTTPException(409, "integer Heartbeat start authority used", headers=_NO_STORE) from None
                result = self._status()
            response.headers.update(_NO_STORE)
            return result

        @app.get(f"{_API}/status")
        def status(response: Response, site_id: str, launch_id: str) -> dict:
            self._verify_scope(site_id, launch_id)
            response.headers.update(_NO_STORE)
            with self._lock:
                return self._status()

        @app.get(f"{_API}/facts")
        def facts(response: Response, site_id: str, launch_id: str) -> dict:
            self._verify_scope(site_id, launch_id)
            response.headers.update(_NO_STORE)
            with self._lock:
                if self._owner.snapshot().state != "COMPLETED":
                    raise HTTPException(409, "integer Heartbeat Facts are not confirmed", headers=_NO_STORE)
            try:
                rows = native_heartbeat.read_verified_integer_heartbeat_test_facts(self._site, self._scope)
            except (OSError, RuntimeError, ValueError, SQLiteError):
                raise HTTPException(503, "integer Heartbeat Facts verification failed", headers=_NO_STORE) from None
            return {"facts": [{
                "receipt_sequence": row[0], "receipt_digest": row[1], "host_read_time": row[2],
                "probe_sequence": row[3], "outcome": row[4], "rtt_ms": row[5], "event_ns": str(row[11]),
            } for row in rows]}

        @app.post(f"{_API}/stop")
        def stop(response: Response, site_id: str, launch_id: str) -> dict:
            self._verify_scope(site_id, launch_id)
            if not self._stop_and_join():
                raise HTTPException(503, "integer Heartbeat TEST drain not confirmed", headers=_NO_STORE)
            response.headers.update(_NO_STORE)
            with self._lock:
                return self._status()
