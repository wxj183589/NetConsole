"""Electron Quick Ping backends: isolated TEST compatibility and formal Desktop service."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager
from sqlite3 import Error as SQLiteError, OperationalError
from threading import Lock

from fastapi import FastAPI, HTTPException, Request, Response

from netconsole.application.rail_transit.v2_integer_quick_ping import (
    IntegerQuickPingOwner, read_verified_integer_quick_ping_facts,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    PublishedQuickPingCompletion, TrustedQuickPingFactsApproval, TrustedQuickPingPreparationApproval,
    _is_sqlite_busy, abandon_persistent_quick_ping_preparation, finish_stopped_quick_ping, finish_timed_out_quick_ping,
    publish_verified_quick_ping_completion,
    read_published_quick_ping_facts,
    require_ready_quick_ping_facts,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_native import WindowsDesktopQuickPingAdapter
from netconsole.application.rail_transit.v2_persistent_quick_ping_runner import QuickPingStopped, QuickPingTimedOut
from netconsole.application.rail_transit.v2_integer_managed_owner import (
    IntegerManagedCapacityFull, IntegerManagedOwner, IntegerManagedOwnerStopping, IntegerManagedProfile,
    IntegerManagedStartUsed,
    IntegerManagedTask, IntegerManagedTestManifest, IntegerManagedWorkerNotStarted,
)
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_integer_quick_ping import (
    TEST_CANCELLED, TEST_FAILED, IntegerQuickPingRequest,
    require_integer_quick_ping_facts_schema, require_integer_quick_ping_task, resolve_integer_quick_ping_target,
)
from netconsole.services.job_center.process_budget import default_process_budget

_API = "/api/v2/integer/quick-ping"
_START_HEADER = "x-netconsole-quick-ping-start"
_NO_STORE = {"Cache-Control": "no-store"}


class IntegerQuickPingDesktopApplication:
    """Callable Desktop service over the formally approved Raw/Facts chain."""

    def __init__(
        self, approval: TrustedQuickPingFactsApproval, *,
        completion_writer: Callable[[PublishedQuickPingCompletion], bool] | None = None,
        preparation: TrustedQuickPingPreparationApproval | None = None,
    ):
        if runtime_mode() is not RuntimeMode.DESKTOP:
            raise ValueError("formal integer Quick Ping requires RuntimeMode.DESKTOP")
        if type(approval) is not TrustedQuickPingFactsApproval:
            raise ValueError("formal integer Quick Ping approval is required")
        if preparation is not None and (
            type(preparation) is not TrustedQuickPingPreparationApproval
            or preparation.scope != approval.start.scope
            or preparation.approved_address != approval.start.approved_address
            or preparation.history_file_id != approval.history_file_id
        ):
            raise ValueError("Quick Ping preparation differs from its exact execution approval")
        self._approval = approval
        self._completion_writer = completion_writer
        self._preparation = preparation
        self._adapter = WindowsDesktopQuickPingAdapter(approval.start, approval.slots)
        self._run = None
        self._pending_stop: QuickPingStopped | None = None
        self._pending_timeout: QuickPingTimedOut | None = None

    @property
    def approval(self) -> TrustedQuickPingFactsApproval:
        return self._approval

    def run(self) -> int:
        return self.run_verified().probes

    def run_verified(self, *, finalize_stop: bool = True) -> PublishedQuickPingCompletion:
        """Return committed evidence and finalize a direct owner-confirmed stop."""
        if self._run is None:
            require_ready_quick_ping_facts(self._approval)
            try:
                self._run = self._adapter.run()
            except QuickPingTimedOut as timed_out:
                self._pending_timeout = timed_out
                raise
            except QuickPingStopped as stopped:
                if finalize_stop:
                    try:
                        self._finalize_stop(stopped)
                    except OperationalError as error:
                        if _is_sqlite_busy(error):
                            self._pending_stop = stopped
                        raise
                raise
        return publish_verified_quick_ping_completion(
            self._approval, self._run, current_launch_id=self._approval.launch_id,
        )

    def _finalize_stop(self, stopped: QuickPingStopped, *, retry: bool = False) -> None:
        start = self._approval.start
        if self._preparation is not None and stopped.confirms_unclaimed_start(start):
            abandon_persistent_quick_ping_preparation(self._preparation, start.approved_admission)
        else:
            finish_stopped_quick_ping(self._approval, stopped, retry=retry)

    def retry_stop_finalization(self) -> bool:
        """Finish only this application's retained owner-confirmed stop."""
        if self._pending_stop is None:
            self._pending_stop = self.take_recovered_stop()
        if self._pending_stop is None:
            return False
        self._finalize_stop(self._pending_stop, retry=True)
        self._pending_stop = None
        return True

    @property
    def timeout_pending(self) -> bool:
        return self._pending_timeout is not None

    def settle_timeout(self) -> bool:
        timed_out = self._pending_timeout
        if timed_out is None:
            return False
        try:
            finish_timed_out_quick_ping(self._approval, timed_out)
        except (OSError, RuntimeError, TypeError, ValueError, SQLiteError) as error:
            if isinstance(error, OperationalError) and _is_sqlite_busy(error):
                raise
            self._pending_timeout = None
            return False
        self._pending_timeout = None
        return True

    def take_recovered_stop(self) -> QuickPingStopped | None:
        return self._adapter.take_recovered_stop()

    def persist_completion(self, completion: PublishedQuickPingCompletion) -> bool:
        """Publish only via the optional protected Host writer."""
        return self._completion_writer(completion) if self._completion_writer is not None else False

    def readback(self):
        return read_published_quick_ping_facts(self._approval)

    @property
    def raw_records(self) -> int:
        return self._adapter.raw_records

    def request_stop(self) -> bool:
        adapter = getattr(self, "_adapter", None)
        return True if adapter is None else adapter.request_stop()

    def release_after_confirmed_exit(self) -> bool:
        adapter = getattr(self, "_adapter", None)
        if adapter is None:
            return True
        if not adapter.release_after_confirmed_exit():
            return False
        if self._pending_timeout is None:
            self._pending_timeout = adapter.take_recovered_timeout()
        return True


class IntegerQuickPingTestApplication:
    def __init__(self, raw: object, *, site: IntegerSite, launch_id: str, session_token: str):
        if runtime_mode() is not RuntimeMode.TEST:
            raise ValueError("invalid isolated integer Quick Ping authority")
        manifest = IntegerManagedTestManifest.from_raw(
            raw,
            launch_id=launch_id,
            session_token=session_token,
            expected_task=IntegerManagedTask.QUICK_PING,
            expected_profile=IntegerManagedProfile.QUICK_PING,
            allow_existing_quick_ping_manifest=True,
        )
        request = IntegerQuickPingRequest(
            manifest.site_id, manifest.task_id, manifest.session_id, manifest.source_id,
            manifest.generation_id, manifest.device_id, manifest.address_id, manifest.role,
        )
        self._target = resolve_integer_quick_ping_target(site, request)
        require_integer_quick_ping_facts_schema(site)
        self._site = site
        self._launch_id = launch_id
        self._lock = Lock()
        self._samples = 0
        self._receipts = 0
        owner = IntegerQuickPingOwner(site, request)
        self._owner = IntegerManagedOwner(
            manifest,
            capture=owner.capture,
            stop=owner.stop,
            child_exit_confirmed=owner.child_exit_confirmed,
            on_completed=self._capture_completed,
            on_failed=self._capture_failed,
            thread_name="integer-test-quick-ping",
            process_budget=default_process_budget(),
        )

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
        snapshot = self._owner.snapshot()
        return {
            "state": snapshot.state,
            "samples": self._samples,
            "sealed_receipts": self._receipts,
            "drain_unconfirmed": snapshot.drain_unconfirmed,
        }

    def _capture_completed(self, outcome) -> None:
        with self._lock:
            self._samples = len(outcome.samples)
            self._receipts = len(outcome.replay.receipts)

    def _capture_failed(self, _error: Exception) -> str:
        state = "FAILED_UNCONFIRMED"
        for durable, visible in ((TEST_CANCELLED, "CANCELLED"), (TEST_FAILED, "FAILED")):
            try:
                require_integer_quick_ping_task(self._site, self._target, durable)
            except (OSError, RuntimeError, ValueError, SQLiteError):
                continue
            state = visible
            break
        return state

    def request_shutdown(self) -> None:
        self._owner.request_shutdown()

    def _stop_and_join(self) -> bool:
        return self._owner.stop_and_join()

    def _check_accepting(self, app: FastAPI) -> None:
        if self._owner.is_shutting_down() or getattr(app.state, "accepting_work", True) is False:
            raise HTTPException(503, "integer Quick Ping runtime is stopping", headers=_NO_STORE)

    def register(self, app: FastAPI) -> None:
        @app.post(f"{_API}/start", status_code=202)
        def start(request: Request, response: Response, site_id: str, launch_id: str) -> dict:
            self._verify_scope(site_id, launch_id)
            self._check_accepting(app)
            supplied = request.headers.getlist(_START_HEADER)
            with self._lock:
                self._check_accepting(app)
                try:
                    self._owner.start(supplied)
                except PermissionError:
                    raise HTTPException(403, "integer Quick Ping start authority required", headers=_NO_STORE)
                except IntegerManagedOwnerStopping:
                    raise HTTPException(503, "integer Quick Ping runtime is stopping", headers=_NO_STORE) from None
                except IntegerManagedCapacityFull:
                    raise HTTPException(503, "integer native process capacity is temporarily full", headers=_NO_STORE) from None
                except IntegerManagedWorkerNotStarted:
                    raise HTTPException(503, "integer Quick Ping worker did not start", headers=_NO_STORE) from None
                except IntegerManagedStartUsed:
                    raise HTTPException(409, "integer Quick Ping start authority used", headers=_NO_STORE) from None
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
                if self._owner.snapshot().state != "COMPLETED":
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
