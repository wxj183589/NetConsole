"""Bounded ordinary multi-target Quick Ping using the existing native owner.

Independent device addresses refill bounded slots in the shared Catalog
scheduler. This is not another pool. Device identity stays exclusive, while
the trusted runtime owns one physical site guard for active native owners. A queued or
unattempted selection is never represented as a persisted Task.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import CancelledError, Future, TimeoutError
from dataclasses import dataclass, field, fields
import re
from threading import Event, Lock
from sqlite3 import DatabaseError, OperationalError
from time import monotonic
from typing import TYPE_CHECKING

from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    PublishedQuickPingCompletion, TrustedQuickPingPreparationApproval,
    _is_sqlite_busy, abandon_persistent_quick_ping_preparation, finish_stopped_quick_ping,
    read_persisted_quick_ping_task_state, read_enrolled_quick_ping_completion,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_native import quick_ping_configuration
from netconsole.application.rail_transit.v2_persistent_quick_ping_runner import QuickPingStopped, _owned_cancel_evidence
from netconsole.backend.electron_integer_quick_ping import IntegerQuickPingDesktopApplication
from netconsole.backend.v2_persistent_collection_admission import (
    _QUEUE_START_SECONDS, _RAW_LIMIT, catalog_collection_job_id, wait_for_catalog_connection_capacity,
)
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.backend.v2_product_runtime_quick_ping_recovery import read_failed_quick_ping_history
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.core.v2_collection_scheduler import CollectionScheduler, ScheduleAdmission, CollectionPrelaunchResourceBlocked
from netconsole.core.v2_integer_identity import encode_id, require_id

if TYPE_CHECKING:
    from netconsole.repositories.v2_resident_probe_execution import ResidentProbeExecution

_MAX_TARGETS = 64


@dataclass(frozen=True, slots=True)
class QuickPingBatchTarget:
    device_id: int
    address_id: int


def parse_quick_ping_batch(payload):
    if type(payload) is not dict or set(payload) != {"targets"} or type(payload["targets"]) is not list:
        raise ValueError("select management addresses for Quick Ping")
    if not 1 <= len(payload["targets"]) <= _MAX_TARGETS:
        raise ValueError("Quick Ping batch target count outside bounded range")
    targets = []
    for item in payload["targets"]:
        if type(item) is not dict or set(item) != {"device_id", "address_id"} or not all(
            type(v) is str and re.fullmatch("[1-9][0-9]{0,18}", v) for v in item.values()
        ):
            raise ValueError("canonical selected device and address integers required")
        targets.append(QuickPingBatchTarget(require_id(int(item["device_id"])), require_id(int(item["address_id"]))))
    if len(set(targets)) != len(targets):
        raise ValueError("duplicate Quick Ping device/address selection")
    return tuple(targets)


@dataclass(slots=True)
class _TargetOutcome:
    device_id: int
    address_id: int
    role: str | None = None
    address: str | None = None
    state: str = "NOT_STARTED"
    admission: str = "NOT_SUBMITTED"
    task_id: int | None = None
    session_id: int | None = None
    persisted_state: str | None = None
    facts: int | None = None
    raw_records: int | None = None
    reason: str | None = None
    _pending_cancel: QuickPingStopped | None = field(default=None, repr=False, compare=False)
    _resident_execution: ResidentProbeExecution | None = field(default=None, repr=False, compare=False)

    def wire(self):
        result = {}
        for attr in fields(self):
            if not attr.name.startswith("_"):
                value = getattr(self, attr.name)
                result[attr.name] = encode_id(value) if value is not None and attr.name.endswith("_id") else value
        return result


class ProductQuickPingBatch:
    """Selected-site batch coordinator, retaining per-item durable evidence."""

    def __init__(self, runtime: ProductRuntimeAdmission, scheduler: CollectionScheduler, *,
                 lease_active: Callable[[], bool]):
        if type(runtime) is not ProductRuntimeAdmission or type(scheduler) is not CollectionScheduler or not callable(lease_active):
            raise TypeError("Quick Ping batch requires enrolled native runtime and shared scheduler")
        self._runtime, self._scheduler, self._lease_active = runtime, scheduler, lease_active
        self._lock = Lock()
        self._drain_lock = Lock()
        self._stop = Event()
        self._closed = False
        self._running = False
        self._sequence = 0
        self._state = "READY"
        self._rows: list[_TargetOutcome] = []
        self._pending: dict[str, Future] = {}
        self._active: dict[tuple[int,int], tuple[IntegerQuickPingDesktopApplication, _TargetOutcome]] = {}

    @property
    def busy(self):
        with self._lock:
            return self._running or bool(self._active)

    def snapshot(self):
        with self._lock:
            return {
                "status": self._state.lower(), "batch_sequence": self._sequence,
                "drain_unconfirmed": self._state == "DRAIN_UNCONFIRMED",
                "items": [row.wire() for row in self._rows],
            }

    def _control_row(self,row,application):
        if application is not None:
            approval=self._runtime.revalidate_quick_ping(application.approval)
            state=read_persisted_quick_ping_task_state(approval)
        else:
            state=row.persisted_state
        if state not in {"ADMITTED","DISPATCH_CLAIMED","COMPLETED","CANCELLED","FAILED","PREPARATION_ABANDONED"}:
            raise PermissionError("Quick Ping persisted task unavailable")
        job=catalog_collection_job_id("QUICK_PING",self._runtime.enrollment.site_id,row.device_id)
        return {"task_id":encode_id(row.task_id),"session_id":encode_id(row.session_id),"operation":"QUICK_PING",
                "state":state,"native_outcome":row.state,"individual_cancel_available":application is not None or self._scheduler.owns_job(job,row)}

    def control_tasks(self):
        with self._lock:
            rows=[(row,self._active.get((row.device_id,row.address_id))) for row in self._rows if row.task_id is not None and row.session_id is not None]
        result=[]
        for row,pair in rows:
            application=pair[0] if pair is not None and pair[1] is row else None
            try:
                result.append(self._control_row(row,application))
            except (OSError,RuntimeError,ValueError,TypeError,DatabaseError):
                continue
        return result

    def cancel_exact_task(self,task_id,session_id):
        with self._lock:
            matches=[row for row in self._rows if (row.task_id,row.session_id)==(task_id,session_id)]
            if len(matches)!=1:raise PermissionError("exact current Quick Ping task required")
            row=matches[0]
            key=(row.device_id,row.address_id)
            pair=self._active.get(key)
            application=pair[0] if pair is not None and pair[1] is row else None
        job=catalog_collection_job_id("QUICK_PING",self._runtime.enrollment.site_id,row.device_id)
        if application is not None:
            try:application.request_stop()
            except Exception:self._update(row,reason="STOP_REQUEST_UNCONFIRMED")
            self._scheduler.cancel_owned(job,row)
            if self._drain_lock.acquire(blocking=False):
                try:
                    self._try_release_parked(key, application, row, settled_state="PARTIAL")
                finally:self._drain_lock.release()
        with self._lock:
            current=self._active.get(key)
            if current is None or current[1] is not row:application=None
            else:application=current[0]
        result=self._control_row(row,application)
        return {**result,"drain":"DRAINED" if not result["individual_cancel_available"] else "DRAIN_PENDING"}

    def read_completed(self, task_id: int, session_id: int):
        """Exact latest batch item, re-read independently from committed proof."""
        require_id(task_id)
        require_id(session_id)
        with self._lock:
            if not any((row.task_id,row.session_id)==(task_id,session_id) and row.state=="COMPLETED"
                       and row.persisted_state=="COMPLETED" for row in self._rows):
                raise PermissionError("Quick Ping batch completion is not owned")
        with self._runtime.hold_site() as (site,root,held):
            return read_enrolled_quick_ping_completion(
                site,root,held,task_id=task_id,session_id=session_id,capture_launch_id=self._runtime.launch_id,
            )

    def read_failed(self, task_id: int, session_id: int):
        require_id(task_id)
        require_id(session_id)
        with self._lock:
            if not any((row.task_id, row.session_id, row.state, row.persisted_state) == (
                task_id, session_id, "FAILED", "FAILED",
            ) for row in self._rows):
                return None
        with self._runtime.hold_site() as (site, root, held):
            return read_failed_quick_ping_history(
                self._runtime, site, root, held, launch=self._runtime.launch_id, task=task_id, session=session_id,
            )

    def _update(self, row, **changes):
        with self._lock:
            for key, value in changes.items():
                setattr(row,key,value)

    def request_stop(self):
        self._stop.set()
        with self._lock:
            pending, active = tuple(self._pending.items()), tuple(self._active.values())
        for ticket in pending:
            self._scheduler.cancel_pending(*ticket)
        for application, row in active:
            try:
                application.request_stop()
            except Exception:
                # Still request every other independently owned child to
                # stop. Only its actual native exit can prove this one drained.
                self._update(row, reason="STOP_REQUEST_UNCONFIRMED")

    def request_shutdown(self):
        with self._lock:
            self._closed = True
        self.request_stop()

    def _try_release_parked(self, key, application, row, *, settled_state):
        """Keep the exact recovery owner until its Task and scheduler release are verified."""
        site_id = self._runtime.enrollment.site_id
        job = catalog_collection_job_id("QUICK_PING", site_id, row.device_id)
        device_key = f"{site_id}:{row.device_id}"
        with self._lock:
            if self._active.get(key) != (application, row):
                return
        if self._scheduler.owns_job(job, row) or not self._scheduler.owns_parked_device(device_key, application):
            return
        pending_cancel = row._pending_cancel
        try:
            if application.release_after_confirmed_exit() is not True:
                return
            application.settle_timeout()
            if pending_cancel is None:
                pending_cancel = application.take_recovered_stop()
                if pending_cancel is not None:
                    self._update(row, _pending_cancel=pending_cancel)
            if pending_cancel is not None:
                approval = self._runtime.revalidate_quick_ping(application.approval)
                finish_stopped_quick_ping(approval, pending_cancel, retry=True)
        except Exception:
            return
        persisted = self._record_persisted(application, row)
        if persisted is None or (pending_cancel is not None and persisted != "CANCELLED"):
            return
        if self._scheduler.release_parked_device(device_key, application) is not True:
            return
        with self._lock:
            self._active.pop(key)
            if persisted == "FAILED":
                row.state, row.reason = "FAILED", "QUICK_PING_NATIVE_DEADLINE"
            elif pending_cancel is None:
                row.state, row.reason = "FAILED_UNCONFIRMED", "DRAIN_CONFIRMED_AFTER_FAILURE"
            else:
                row.state, row.reason = "CANCELLED", "OWNER_STOPPED"
                row._pending_cancel = None
            if not self._active and not self._running and self._state == "DRAIN_UNCONFIRMED":
                self._state = self._result_state() if pending_cancel is not None or persisted == "FAILED" else settled_state

    def shutdown_drained(self):
        if not self._drain_lock.acquire(blocking=False):
            return False
        try:
            with self._lock:
                if self._running:
                    return False
                active = tuple(self._active.items())
            for key, (application, row) in active:
                self._try_release_parked(key, application, row, settled_state="FAILED")
            return not self.busy
        finally:
            self._drain_lock.release()

    def start(
        self, payload, *, peer_complete: Event | None = None,
        on_device_complete: Callable[[int], None] | None = None, cancel_before_start: Event | None = None,
        connection_hold_stop: Event | None = None, resident_execution: ResidentProbeExecution | None = None,
    ):
        def admission_active():
            return self._lease_active() and (connection_hold_stop is None or not connection_hold_stop.is_set())

        targets = parse_quick_ping_batch(payload)
        with self._lock:
            if self._closed or not self._lease_active():
                raise RuntimeError("Quick Ping batch host stopping")
            if self._running or self._active:
                raise RuntimeError("Quick Ping batch already owns an operation")
            self._running = True
            self._stop.clear()
            if cancel_before_start is not None and cancel_before_start.is_set():
                self._stop.set()
            self._sequence += 1
            self._state = "RUNNING"
            self._rows = [
                _TargetOutcome(item.device_id, item.address_id, _resident_execution=resident_execution)
                for item in targets
            ]
        try:
            remaining = list(self._rows)
            device_rows={}
            if on_device_complete is not None:
                for row in self._rows:device_rows.setdefault(row.device_id,[]).append(row)
            inflight = {}
            wake = Event()
            waiting_connection = False
            # One accepted ticket per device; completion of an independent
            # device permits the next address without waiting for a slow peer.
            while remaining or inflight:
                wake.clear()
                for device_id, ticket in tuple(inflight.items()):
                    _, _, future, deadline = ticket
                    if not future.done() and (future.running() or monotonic() < deadline):
                        continue
                    retry = self._join_one(*ticket, hold_connections=connection_hold_stop is not None)
                    del inflight[device_id]
                    if retry:
                        remaining.insert(0, ticket[0])
                        waiting_connection = True
                        continue
                    if on_device_complete is not None and not self._stop.is_set():
                        with self._lock:
                            verified=all(row.state=="COMPLETED" and row.persisted_state=="COMPLETED"
                                for row in device_rows[device_id])
                        if verified:
                            # The future completed only after its scheduler
                            # fence released; all selected addresses have
                            # separately verified durable completion.
                            on_device_complete(device_id)
                if waiting_connection:
                    if not inflight:
                        if not wait_for_catalog_connection_capacity(self._scheduler, self._stop, admission_active):
                            break
                        waiting_connection = False
                    elif not self._scheduler.resource_pressure().connection_limited:
                        waiting_connection = False
                waiting_capacity=False
                attempted_waiting=set()
                while (remaining and not self._stop.is_set()
                       and not waiting_connection and admission_active() and len(inflight) < (
                           self._scheduler.max_active if peer_complete is None or peer_complete.is_set() else 1)):
                    row = next((item for item in remaining if item.device_id not in inflight and item.device_id not in attempted_waiting), None)
                    if row is None:
                        break
                    ticket = self._submit_one(row, immediate_slot=peer_complete is not None,
                                              connection_hold_stop=connection_hold_stop)
                    if ticket == ScheduleAdmission.RESOURCE_HOLD:
                        waiting_connection = True
                        break
                    if ticket == ScheduleAdmission.WAITING_CAPACITY:
                        # Keep this row outside the queue and try another
                        # independent device (same mixed owner only).
                        waiting_capacity=True
                        attempted_waiting.add(row.device_id)
                        continue
                    remaining.remove(row)
                    if ticket is None:
                        # Record this target's admission failure and keep
                        # independent devices eligible for the same batch.
                        continue
                    inflight[row.device_id] = ticket
                    ticket[2].add_done_callback(lambda _: wake.set())
                if not inflight:
                    if waiting_connection:
                        continue
                    if waiting_capacity and remaining and not self._stop.is_set() and admission_active():
                        self._stop.wait(.05)
                        continue
                    break
                deadlines = [ticket[3] for ticket in inflight.values()
                             if not ticket[2].running() and not ticket[2].done()]
                wait=max(0.0,min(deadlines)-monotonic()) if deadlines else None
                if waiting_connection or waiting_capacity or peer_complete is not None and remaining and len(inflight)<self._scheduler.max_active:
                    wait=.05 if wait is None else min(wait,.05)
                wake.wait(wait)
        finally:
            with self._lock:
                if connection_hold_stop is not None and connection_hold_stop.is_set():
                    self._stop.set()
                for row in self._rows:
                    if row.admission == "NOT_SUBMITTED":
                        row.reason = "STOPPED_BEFORE_ADMISSION" if self._stop.is_set() else "BATCH_ADMISSION_HALTED"
                self._state = self._result_state()
                self._pending.clear()
                self._running = False
        return self.snapshot()

    def _result_state(self):
        if self._active:
            return "DRAIN_UNCONFIRMED"
        if all(row.state == "COMPLETED" for row in self._rows):
            return "COMPLETED"
        if self._stop.is_set() and all(row.state in {"COMPLETED", "CANCELLED", "NOT_STARTED"} for row in self._rows):
            has_evidence = any(
                (type(row.facts) is int and row.facts > 0)
                or (type(row.raw_records) is int and row.raw_records > 0)
                for row in self._rows
            )
            return "PARTIAL" if has_evidence else "CANCELLED"
        return "PARTIAL"

    def _submit_one(self, row, *, immediate_slot=False, connection_hold_stop=None):
        deadline = monotonic() + _QUEUE_START_SECONDS
        job_id = catalog_collection_job_id("QUICK_PING",self._runtime.enrollment.site_id,row.device_id)

        def dispatch(stop):
            if (stop.is_set() or self._stop.is_set() or monotonic() >= deadline or not self._lease_active()
                    or connection_hold_stop is not None and connection_hold_stop.is_set()):
                self._update(row,state="NOT_STARTED",reason="STOPPED_OR_EXPIRED_BEFORE_DISPATCH")
                return
            self._update(row,state="PREPARING",admission="DISPATCHED")
            self._capture(row,stop)

        self._update(row,state="NOT_STARTED" if immediate_slot else "QUEUED",admission="SUBMITTING",reason=None)
        try:
            admission, future = self._scheduler.submit(
                job_id,f"{self._runtime.enrollment.site_id}:{row.device_id}",dispatch,estimated_raw_bytes=_RAW_LIMIT,owner_token=row,
                **({"immediate_slot": True} if immediate_slot else {}),
                **({"raise_resource_blocked": True} if connection_hold_stop is not None else {}),
            )
        except CollectionPrelaunchResourceBlocked as blocked:
            if connection_hold_stop is not None and blocked.pressure.connection_limited:
                self._update(row,state="NOT_STARTED",admission="NOT_SUBMITTED",reason="WAITING_FOR_SHARED_SLOT")
                return ScheduleAdmission.RESOURCE_HOLD
            admission, future = blocked.admission, None
        except (OSError, RuntimeError, TypeError, ValueError):
            self._update(row,state="NOT_STARTED",admission="SUBMISSION_FAILED",reason="ADMISSION_REJECTED")
            return None
        if admission == ScheduleAdmission.WAITING_CAPACITY:
            self._update(row,state="NOT_STARTED",admission="NOT_SUBMITTED",reason="WAITING_FOR_SHARED_SLOT")
            return admission
        if admission != ScheduleAdmission.ACCEPTED or future is None:
            self._update(row,state="NOT_STARTED",admission=admission,
                         reason="RESOURCE_ADMISSION_REJECTED" if admission in (
                             ScheduleAdmission.RESOURCE_STOP, ScheduleAdmission.RESOURCE_HOLD,
                         ) else "ADMISSION_REJECTED")
            return None
        with self._lock:
            if row.admission == "SUBMITTING":
                row.admission = "ACCEPTED"
                row.state = "QUEUED"
            self._pending[job_id] = future
        if self._stop.is_set():
            self._scheduler.cancel_pending(job_id,future)
        return row, job_id, future, deadline

    def _join_one(self, row, job_id, future, deadline, *, hold_connections):
        """Report whether the same unstarted target can be submitted again."""
        try:
            try:
                future.result(timeout=max(0.0,deadline-monotonic()))
            except TimeoutError:
                if self._scheduler.cancel_pending(job_id,future):
                    self._update(row,state="NOT_STARTED",reason="QUEUE_START_DEADLINE")
                    return False
                # Once running, never turn a waiting timeout into a lost
                # owner result or claim that accepted Raw has been discarded.
                future.result()
        except CollectionPrelaunchResourceBlocked as blocked:
            if hold_connections and blocked.pressure.connection_limited and row.admission == "ACCEPTED":
                self._update(row,state="NOT_STARTED",admission="NOT_SUBMITTED",reason="WAITING_FOR_SHARED_SLOT")
                return True
            self._update(row,state="NOT_STARTED",admission=blocked.admission,reason="RESOURCE_CHANGED_BEFORE_DISPATCH")
            return False
        except CancelledError:
            self._update(row,state="NOT_STARTED",reason="QUEUE_CANCELLED")
            return False
        except Exception:
            # Failure after dispatch may have consumed a durable admission.
            # Do not assert it was unstarted or invent an ID.
            self._update(row,state="FAILED_UNCONFIRMED",reason="DISPATCH_FAILED")
        finally:
            with self._lock:
                self._pending.pop(job_id, None)
        return False

    def _record_persisted(self, application, row, *, retry_cancel: QuickPingStopped | None = None):
        try:
            approval = self._runtime.revalidate_quick_ping(application.approval)
            state = read_persisted_quick_ping_task_state(approval)
            if state == "ADMITTED":
                # The exact owner never claimed dispatch, no process exists.
                # Abandon the consumed preparation rather than reusing IDs.
                p = self._runtime.pins
                preparation = TrustedQuickPingPreparationApproval(
                    approval.start.scope,p.static_file_id,p.history_file_id,approval.start.approved_address,
                )
                abandon_persistent_quick_ping_preparation(preparation,approval.start.approved_admission)
                state = read_persisted_quick_ping_task_state(approval)
            self._update(row,persisted_state=state)
        except (OSError, RuntimeError, ValueError, TypeError, DatabaseError) as error:
            if (isinstance(error, OperationalError) and _is_sqlite_busy(error)
                    and retry_cancel is not None and _owned_cancel_evidence(retry_cancel) is not None):
                self._update(row, persisted_state=None, _pending_cancel=retry_cancel)
            else:
                self._update(row,persisted_state=None)
        return row.persisted_state

    def _capture(self, row, stop):
        application = None
        stopped = None
        completed = None
        completion_verified = False
        cancellation_verified = False
        durable_readback = False
        native_failed = False
        drained = True
        try:
            with self._runtime.hold_site(), hold_profile(self._runtime) as (_, __, identity, file_id):
                if identity is None or identity.state != "COMMITTED" or file_id != self._runtime._local_profile_id:
                    self._update(row,state="NOT_STARTED",reason="LOCAL_SOURCE_UNCONFIRMED")
                    return
                try:
                    preview = self._runtime.preview_target(row.device_id,row.address_id)
                    self._update(row,role=preview.role,address=preview.address)
                except PermissionError:
                    self._update(row,state="NOT_STARTED",reason="TARGET_REJECTED")
                    return
                with self._lock:
                    if self._stop.is_set() or stop.is_set() or not self._lease_active():
                        row.state, row.reason = "NOT_STARTED", "STOPPED_BEFORE_DURABLE_ADMISSION"
                        return
                    # From here a native admission transaction can be in
                    # flight. A later cancellation may consume and abandon
                    # its exact ID, but must never launch an unowned child.
                    row.state, row.admission = "ADMITTING", "PREPARING_DURABLE_TASK"
                try:
                    application = self._runtime.prepare_quick_ping(
                        row.device_id, row.address_id, resident_execution=row._resident_execution,
                    )
                    if type(application) is not IntegerQuickPingDesktopApplication:
                        raise TypeError("invalid native Quick Ping batch application")
                    admitted = application.approval.start.approved_admission
                    with self._lock:
                        self._active[(row.device_id, row.address_id)] = (application,row)
                        row.task_id,row.session_id = admitted.task_id,admitted.session_id
                        row.role = application.approval.start.scope.approved_request.role
                        row.address = application.approval.start.approved_address
                        row.state = "RUNNING"
                        row.admission = "DURABLY_ADMITTED"
                    request = application.approval.start.scope.approved_request
                    if (request.source_id,request.generation_id) != (identity.source_id,identity.generation_id):
                        raise PermissionError("Quick Ping admitted source differs from held local provenance")
                    if self._stop.is_set() or stop.is_set() or not self._lease_active():
                        application.request_stop()
                    # The batch confirms cancellation with its own release and readback below.
                    completed = application.run_verified(finalize_stop=False)
                    if (type(completed) is not PublishedQuickPingCompletion or completed.admitted != admitted
                            or completed.launch_id != self._runtime.launch_id
                            or completed.probes != quick_ping_configuration()["probe_count"]):
                        raise RuntimeError("native Quick Ping completion evidence differs")
                    # Do not expose a terminal row while the independent
                    # persisted Task/Raw readback and owner drain are pending.
                    completion_verified = True
                except QuickPingStopped as error:
                    stopped = error
                except Exception:
                    native_failed = True
                finally:
                    if type(application) is IntegerQuickPingDesktopApplication:
                        try:
                            drained = application.release_after_confirmed_exit()
                        except Exception:
                            drained = False
                        self._update(row,raw_records=application.raw_records)
                        recovered_stop = application.take_recovered_stop() if drained and stopped is None else None
                        if recovered_stop is not None:
                            stopped = recovered_stop
                        if drained and stopped is not None:
                            try:
                                approval = self._runtime.revalidate_quick_ping(application.approval)
                                finish_stopped_quick_ping(approval, stopped)
                            except (OSError, RuntimeError, ValueError, TypeError, DatabaseError) as exc:
                                retry_busy = (isinstance(exc, OperationalError) and _is_sqlite_busy(exc)
                                              and _owned_cancel_evidence(stopped) is not None)
                                if recovered_stop is not None or retry_busy:
                                    self._update(row, _pending_cancel=stopped)
                                else:
                                    self._update(row,state="FAILED_UNCONFIRMED",reason="CANCELLATION_TASK_READBACK_UNCONFIRMED")
                        persisted = None
                        if drained and application.timeout_pending:
                            try:
                                application.settle_timeout()
                            except OperationalError:
                                # Retain the same owner and proof until the Tasks write can finish.
                                pass
                        timeout_pending = application.timeout_pending
                        if drained and row._pending_cancel is None and not timeout_pending:
                            persisted = self._record_persisted(
                                application, row, retry_cancel=stopped if row.state == "RUNNING" else None,
                            )
                        if not drained or row._pending_cancel is not None or timeout_pending:
                            self._scheduler.park_device(f"{self._runtime.enrollment.site_id}:{row.device_id}", application)
                            if not drained:
                                reason = "NATIVE_EXIT_UNCONFIRMED"
                            elif timeout_pending:
                                reason = "TIMEOUT_TASK_READBACK_UNCONFIRMED"
                            else:
                                reason = "CANCELLATION_TASK_READBACK_UNCONFIRMED"
                            self._update(row, state="DRAIN_UNCONFIRMED", reason=reason)
                            if not drained:
                                self.request_stop()
                        else:
                            if stopped is not None and row.state == "RUNNING":
                                cancellation_verified = persisted in {"PREPARATION_ABANDONED", "CANCELLED"}
                                if not cancellation_verified:
                                    self._update(row,state="FAILED_UNCONFIRMED",reason="CANCELLATION_TASK_READBACK_UNCONFIRMED")
                            if completion_verified and row.state == "RUNNING":
                                if persisted != "COMPLETED":
                                    self._update(row,state="FAILED_UNCONFIRMED",reason="COMMITTED_TASK_READBACK_UNCONFIRMED")
                                else:
                                    try:
                                        with self._runtime.hold_site() as (site,root,held):
                                            target,probes,address = read_enrolled_quick_ping_completion(
                                                site,root,held,task_id=row.task_id,session_id=row.session_id,
                                                capture_launch_id=self._runtime.launch_id,
                                            )
                                        if ((target.device_id,target.address_id,target.role,address)
                                                != (row.device_id,row.address_id,row.role,row.address)
                                                or len(probes) != completed.probes):
                                            raise PermissionError("Quick Ping batch durable proof projection differs")
                                        durable_readback = True
                                    except (OSError, ValueError, RuntimeError, TypeError, DatabaseError):
                                        self._update(row,state="FAILED_UNCONFIRMED",reason="COMPLETION_PROOF_UNAVAILABLE")
                            with self._lock:
                                self._active.pop((row.device_id,row.address_id), None)
                    if native_failed and stopped is None and drained and row.state != "DRAIN_UNCONFIRMED":
                        if row.persisted_state == "FAILED":
                            self._update(row, state="FAILED", reason="QUICK_PING_NATIVE_DEADLINE")
                        else:
                            self._update(row, state="FAILED_UNCONFIRMED", reason="NATIVE_OWNER_FAILED")
            if cancellation_verified:
                self._update(row,state="CANCELLED",reason="OWNER_STOPPED")
            elif durable_readback:
                # The surrounding site/profile holds have also exited cleanly.
                # A single lock publishes facts and the final state together.
                self._update(row,facts=completed.probes,state="COMPLETED")
        except Exception:
            # The after-owner identity verification also matters. Preserve
            # task/session and raw/fact counts even if it now fails closed.
            pending_drain = (not drained or row._pending_cancel is not None
                             or type(application) is IntegerQuickPingDesktopApplication and application.timeout_pending)
            self._update(row,state="DRAIN_UNCONFIRMED" if pending_drain else "FAILED_UNCONFIRMED",reason="NATIVE_SCOPE_UNCONFIRMED")
