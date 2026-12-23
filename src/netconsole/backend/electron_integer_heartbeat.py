"""Authenticated native Heartbeat and explicitly closed history in the isolated integer TEST backend."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from secrets import compare_digest
from sqlite3 import Error as SQLiteError
from threading import Event, Lock
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response

from netconsole.application.rail_transit.v2_integer_heartbeat_desktop import (
    IntegerHeartbeatDesktopRuntime,
    TrustedIntegerHeartbeatDesktopApproval,
)
from netconsole.application.rail_transit.v2_persistent_heartbeat_desktop import (
    TrustedHeartbeatNativeRun, make_native_heartbeat_desktop,
)
from netconsole.application.rail_transit.v2_integer_managed_owner import (
    IntegerManagedCapacityFull, IntegerManagedOwner, IntegerManagedOwnerStopping, IntegerManagedProfile,
    IntegerManagedStartUsed,
    IntegerManagedTask, IntegerManagedTestManifest, IntegerManagedWorkerNotStarted,
)
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_integer_heartbeat_test import (
    HeartbeatClaim, IntegerHeartbeatTestScope, require_heartbeat_test_claim, require_heartbeat_test_history,
)
from netconsole.services.job_center.local_process_adapter import default_process_budget
from netconsole.services.ground_unattended import heartbeat_v2 as native_heartbeat

_API = "/api/v2/integer/heartbeat"
_START = "x-netconsole-heartbeat-start"
_NO_STORE = {"Cache-Control": "no-store"}


class IntegerHeartbeatDesktopApplication:
    """Formal Desktop facade; host approval owns execution and persistence."""

    def __init__(self, approval: TrustedIntegerHeartbeatDesktopApproval, **kwargs) -> None:
        self._runtime = IntegerHeartbeatDesktopRuntime(approval, **kwargs)

    @classmethod
    def from_native_run(cls, approval: TrustedHeartbeatNativeRun, *, process_budget=None):
        desktop, runner = make_native_heartbeat_desktop(approval)
        return cls(desktop, runner=runner, process_budget=process_budget)

    @property
    def state(self) -> str:
        return self._runtime.state

    @property
    def drained(self) -> bool:
        return self._runtime.drained

    def start(self) -> None:
        self._runtime.start()

    def stop(self, *, timeout: float = 2.0) -> bool:
        return self._runtime.stop(timeout=timeout)

    def request_shutdown(self) -> None:
        self._runtime.request_shutdown()

    def release_after_confirmed_exit(self) -> bool:
        return self._runtime.release_after_confirmed_exit()

    def readback(self) -> tuple[dict[str, object], ...]:
        return self._runtime.readback()

    def collection_tasks(self) -> tuple[dict[str, object], ...]:
        return self._runtime.collection_tasks()


def _read_time(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("explicit offset required")
    return stamp.astimezone(UTC)


def _heartbeat_fact(row: tuple) -> dict:
    return {
        "receipt_sequence": row[0], "receipt_digest": row[1], "host_read_time": row[2],
        "probe_sequence": row[3], "outcome": row[4], "rtt_ms": row[5], "event_ns": str(row[11]),
    }


class IntegerHeartbeatTestApplication:
    def __init__(self, raw: object, *, site: IntegerSite, launch_id: str, session_token: str):
        closed_history = type(raw) is dict and "mode" in raw
        if closed_history:
            if type(raw["mode"]) is not str or raw["mode"] != "closed_history":
                raise ValueError("invalid integer Heartbeat TEST launch mode")
            raw = {key: value for key, value in raw.items() if key != "mode"}
        manifest = IntegerManagedTestManifest.from_raw(
            raw, launch_id=launch_id, session_token=session_token,
            expected_task=IntegerManagedTask.HEARTBEAT, expected_profile=IntegerManagedProfile.HEARTBEAT,
        )
        scope = IntegerHeartbeatTestScope(
            manifest.site_id, manifest.task_id, manifest.session_id, manifest.source_id,
            manifest.generation_id, manifest.device_id, manifest.address_id, manifest.role,
        )
        self._site, self._scope, self._launch_id = site, scope, launch_id
        self._stop = Event()
        self._lock, self._child_lock = Lock(), Lock()
        self._child = None
        self._receipts = 0
        self._owner: IntegerManagedOwner | None = None
        if closed_history:
            # The existing trusted launch may select only a completed, verified
            # TEST session. No capture owner or start route is created.
            native_heartbeat.read_verified_integer_heartbeat_test_history(site, scope)
            return
        require_heartbeat_test_claim(site, scope, HeartbeatClaim.ADMITTED, current_target=True)
        require_heartbeat_test_history(site)
        native_heartbeat._require_windows_loopback_runner()
        self._owner = IntegerManagedOwner(
            manifest, capture=self._capture, stop=self._stop.set, child_exit_confirmed=self._exit_confirmed,
            on_completed=self._completed, on_failed=self._failed, thread_name="integer-test-heartbeat",
            process_budget=default_process_budget(),
        )

    def _observe_child(self, child) -> None:
        with self._child_lock:
            self._child = child

    def _exit_confirmed(self) -> bool:
        with self._child_lock:
            child = self._child
            if child is not None:
                if child.poll() is None:
                    return False
                # The native runner still owns its cleanup. Drop only our
                # reference after positive exit proof so Popen can reap its handle.
                self._child = None
        return True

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
        if self._owner is not None:
            self._owner.request_shutdown()

    def _stop_and_join(self) -> bool:
        return self._owner is None or self._owner.stop_and_join()

    @asynccontextmanager
    async def lifespan(self, _app: FastAPI):
        try:
            yield
        finally:
            if self._owner is not None and not await asyncio.to_thread(self._stop_and_join):
                raise RuntimeError("integer Heartbeat TEST drain not confirmed")

    def _verify_scope(self, site_id: str, launch_id: str) -> None:
        if (site_id, launch_id) != (str(self._scope.site_id), self._launch_id):
            raise HTTPException(409, "integer Heartbeat launch scope changed", headers=_NO_STORE)

    def _status(self) -> dict:
        if self._owner is None:
            verified = self._verified_history()
            return {
                "state": "COMPLETED", "confirmed_facts": verified.witness.published_facts,
                "sealed_receipts": verified.witness.sealed_receipts, "drain_unconfirmed": False,
            }
        snapshot = self._owner.snapshot()
        complete = snapshot.state == "COMPLETED"
        return {
            "state": snapshot.state, "confirmed_facts": 3 if complete else 0,
            "sealed_receipts": self._receipts if complete else 0, "drain_unconfirmed": snapshot.drain_unconfirmed,
        }

    def _verified_history(self) -> native_heartbeat.VerifiedIntegerHeartbeatHistory:
        with self._lock:
            if self._owner is not None and self._owner.snapshot().state != "COMPLETED":
                raise HTTPException(409, "integer Heartbeat Facts are not confirmed", headers=_NO_STORE)
        try:
            return native_heartbeat.read_verified_integer_heartbeat_test_history(self._site, self._scope)
        except (OSError, RuntimeError, ValueError, SQLiteError):
            raise HTTPException(503, "integer Heartbeat Facts verification failed", headers=_NO_STORE) from None

    def register(self, app: FastAPI) -> None:
        owner = self._owner
        if owner is not None:
            @app.post(f"{_API}/start", status_code=202)
            def start(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
                self._verify_scope(site_id, launch_id)
                with self._lock:
                    if getattr(app.state, "accepting_work", True) is False:
                        raise HTTPException(503, "integer Heartbeat runtime is stopping", headers=_NO_STORE)
                    try:
                        owner.start(request.headers.getlist(_START))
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
            if owner is None:
                return self._status()
            with self._lock:
                return self._status()

        @app.get(f"{_API}/facts")
        def facts(response: Response, site_id: str, launch_id: str) -> dict:
            self._verify_scope(site_id, launch_id)
            response.headers.update(_NO_STORE)
            return {"facts": [_heartbeat_fact(row) for row in self._verified_history().facts]}

        @app.get(f"{_API}/history")
        def history(
            response: Response, site_id: str, launch_id: str,
            starts_at: str = Query(default="", max_length=40),
            ends_at: str = Query(default="", max_length=40),
            page: int = Query(default=1, ge=1, le=32),
            page_size: int = Query(default=16, ge=1, le=32),
            order: Literal["asc", "desc"] = "asc",
            expected_witness: str | None = Query(default=None, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
        ) -> dict:
            self._verify_scope(site_id, launch_id)
            response.headers.update(_NO_STORE)
            try:
                lower = _read_time(starts_at) if starts_at else None
                upper = _read_time(ends_at) if ends_at else None
                if lower is not None and upper is not None and lower > upper:
                    raise ValueError("invalid range")
            except (ValueError, OverflowError):
                raise HTTPException(422, "invalid integer Heartbeat receive-time range", headers=_NO_STORE) from None

            # Reopen and verify the whole closed batch before limiting it.
            verified = self._verified_history()
            if expected_witness is not None and not compare_digest(
                expected_witness, verified.witness.ordered_evidence_sha256,
            ):
                raise HTTPException(409, "integer Heartbeat History witness changed", headers=_NO_STORE)
            matches = []
            for row in verified.facts:
                try:
                    received = _read_time(row[2])
                except (ValueError, OverflowError):
                    raise HTTPException(503, "invalid verified Heartbeat receive time", headers=_NO_STORE) from None
                if (lower is None or received >= lower) and (upper is None or received <= upper):
                    matches.append(row)
            if order == "desc":
                matches.reverse()  # Retain receipt order; host clocks may step.
            offset = (page - 1) * page_size
            return {
                "scope": {
                    "site_id": encode_id(self._scope.site_id), "task_id": encode_id(self._scope.task_id),
                    "session_id": encode_id(self._scope.session_id), "source_id": encode_id(self._scope.source_id),
                    "generation_id": encode_id(self._scope.generation_id), "device_id": encode_id(self._scope.device_id),
                    "address_id": encode_id(self._scope.address_id), "role": self._scope.role,
                },
                "terminal_witness": asdict(verified.witness),
                "items": [{
                    **_heartbeat_fact(row),
                    "native_timing": {
                        # These process-local monotonic values are never compared across sessions.
                        "clock": "probe_monotonic",
                        "timeout_ms": row[6], "planned_ns": str(row[7]),
                        "send_started_ns": str(row[8]), "send_returned_ns": str(row[9]),
                        "deadline_ns": str(row[10]), "event_ns": str(row[11]), "skipped_slots": row[12],
                    },
                } for row in matches[offset:offset + page_size]],
                "page": page, "page_size": page_size, "total": len(matches),
                "has_more": offset + page_size < len(matches),
            }

        if owner is not None:
            @app.post(f"{_API}/stop")
            def stop(response: Response, site_id: str, launch_id: str) -> dict:
                self._verify_scope(site_id, launch_id)
                if not self._stop_and_join():
                    raise HTTPException(503, "integer Heartbeat TEST drain not confirmed", headers=_NO_STORE)
                response.headers.update(_NO_STORE)
                with self._lock:
                    return self._status()
