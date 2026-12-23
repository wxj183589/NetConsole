"""Bounded ordinary multi-target Quick Ping using the existing native owner.

One selected address enters the shared Catalog scheduler at a time. This is
not another pool or collector. Other operations can take scheduler turns
between targets, and the native site guard remains exclusive. A queued or
unattempted selection is never represented as a persisted Task.
"""
from collections.abc import Callable
from concurrent.futures import CancelledError, Future, TimeoutError
from dataclasses import asdict, dataclass
import re
from threading import Event, Lock
from sqlite3 import DatabaseError
from time import monotonic

from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    PublishedQuickPingCompletion, TrustedQuickPingPreparationApproval,
    abandon_persistent_quick_ping_preparation, read_persisted_quick_ping_task_state, read_enrolled_quick_ping_completion,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_native import quick_ping_configuration
from netconsole.application.rail_transit.v2_persistent_quick_ping_runner import QuickPingStopped
from netconsole.backend.electron_integer_quick_ping import IntegerQuickPingDesktopApplication
from netconsole.backend.v2_persistent_collection_admission import (
    _QUEUE_START_SECONDS, _RAW_LIMIT, catalog_collection_job_id,
)
from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.core.v2_collection_scheduler import CollectionScheduler, ScheduleAdmission
from netconsole.core.v2_integer_identity import encode_id, require_id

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

    def wire(self):
        return {key: encode_id(value) if value is not None and key.endswith("_id") else value
                for key, value in asdict(self).items()}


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
        self._pending: tuple[str, Future] | None = None
        self._active: tuple[IntegerQuickPingDesktopApplication, _TargetOutcome] | None = None

    @property
    def busy(self):
        with self._lock:
            return self._running or self._active is not None

    def snapshot(self):
        with self._lock:
            return {
                "status": self._state.lower(), "batch_sequence": self._sequence,
                "drain_unconfirmed": self._state == "DRAIN_UNCONFIRMED",
                "items": [row.wire() for row in self._rows],
            }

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

    def _update(self, row, **changes):
        with self._lock:
            for key, value in changes.items():
                setattr(row,key,value)

    def request_stop(self):
        self._stop.set()
        with self._lock:
            pending, active = self._pending, self._active
        if pending is not None:
            self._scheduler.cancel_pending(*pending)
        if active is not None:
            active[0].request_stop()

    def request_shutdown(self):
        with self._lock:
            self._closed = True
        self.request_stop()

    def shutdown_drained(self):
        if not self._drain_lock.acquire(blocking=False):
            return False
        try:
            with self._lock:
                if self._running:
                    return False
                active = self._active
            if active is None:
                return True
            application, row = active
            try:
                if not application.release_after_confirmed_exit():
                    return False
            except Exception:
                return False
            self._record_persisted(application, row)
            with self._lock:
                if self._active is active:
                    self._active = None
                    self._state = "FAILED"
                    row.state, row.reason = "FAILED_UNCONFIRMED", "DRAIN_CONFIRMED_AFTER_FAILURE"
            return True
        finally:
            self._drain_lock.release()

    def start(self, payload):
        targets = parse_quick_ping_batch(payload)
        with self._lock:
            if self._closed or not self._lease_active():
                raise RuntimeError("Quick Ping batch host stopping")
            if self._running or self._active is not None:
                raise RuntimeError("Quick Ping batch already owns an operation")
            self._running = True
            self._stop.clear()
            self._sequence += 1
            self._state = "RUNNING"
            self._rows = [_TargetOutcome(item.device_id,item.address_id) for item in targets]
        try:
            for row in self._rows:
                if self._stop.is_set() or not self._lease_active():
                    break
                if not self._submit_one(row):
                    break
                # A native child with uncertain exit still owns this site.
                with self._lock:
                    if self._active is not None:
                        break
        finally:
            with self._lock:
                for row in self._rows:
                    if row.admission == "NOT_SUBMITTED":
                        row.reason = "STOPPED_BEFORE_ADMISSION" if self._stop.is_set() else "BATCH_ADMISSION_HALTED"
                if self._active is not None:
                    self._state = "DRAIN_UNCONFIRMED"
                elif all(row.state == "COMPLETED" for row in self._rows):
                    self._state = "COMPLETED"
                elif self._stop.is_set():
                    self._state = "CANCELLED"
                else:
                    self._state = "PARTIAL"
                self._pending = None
                self._running = False
        return self.snapshot()

    def _submit_one(self, row):
        deadline = monotonic() + _QUEUE_START_SECONDS
        job_id = catalog_collection_job_id("QUICK_PING",self._runtime.enrollment.site_id,row.device_id)

        def dispatch(stop):
            if stop.is_set() or self._stop.is_set() or monotonic() >= deadline or not self._lease_active():
                self._update(row,state="NOT_STARTED",reason="STOPPED_OR_EXPIRED_BEFORE_DISPATCH")
                return
            self._update(row,state="PREPARING",admission="DISPATCHED")
            self._capture(row,stop)

        self._update(row,state="QUEUED",admission="SUBMITTING")
        try:
            admission, future = self._scheduler.submit(
                job_id,f"{self._runtime.enrollment.site_id}:{row.device_id}",dispatch,estimated_raw_bytes=_RAW_LIMIT,
            )
        except (OSError, RuntimeError, TypeError, ValueError):
            self._update(row,state="NOT_STARTED",admission="SUBMISSION_FAILED",reason="ADMISSION_REJECTED")
            return False
        if admission != ScheduleAdmission.ACCEPTED or future is None:
            self._update(row,state="NOT_STARTED",admission=admission,reason="ADMISSION_REJECTED")
            return False
        with self._lock:
            if row.admission == "SUBMITTING":
                row.admission = "ACCEPTED"
            self._pending = (job_id,future)
        if self._stop.is_set():
            self._scheduler.cancel_pending(job_id,future)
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
        except CancelledError:
            self._update(row,state="NOT_STARTED",reason="QUEUE_CANCELLED")
            return False
        except Exception:
            # Failure after dispatch may have consumed a durable admission.
            # Do not assert it was unstarted or invent an ID.
            self._update(row,state="FAILED_UNCONFIRMED",reason="DISPATCH_FAILED")
        finally:
            with self._lock:
                self._pending = None
        return not self._stop.is_set() and self._lease_active()

    def _record_persisted(self, application, row):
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
        except (OSError, RuntimeError, ValueError, TypeError, DatabaseError):
            self._update(row,persisted_state=None)
        return row.persisted_state

    def _capture(self, row, stop):
        application = None
        completed = None
        drained = True
        try:
            with self._runtime.hold_identity(), hold_profile(self._runtime) as (_, __, identity, file_id):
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
                    application = self._runtime.prepare_quick_ping(row.device_id,row.address_id)
                    if type(application) is not IntegerQuickPingDesktopApplication:
                        raise TypeError("invalid native Quick Ping batch application")
                    admitted = application.approval.start.approved_admission
                    with self._lock:
                        self._active = (application,row)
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
                    completed = application.run_verified()
                    if (type(completed) is not PublishedQuickPingCompletion or completed.admitted != admitted
                            or completed.launch_id != self._runtime.launch_id
                            or completed.probes != quick_ping_configuration()["probe_count"]):
                        raise RuntimeError("native Quick Ping completion evidence differs")
                    self._update(row,facts=completed.probes,state="COMPLETED")
                except QuickPingStopped:
                    self._update(row,state="CANCELLED",reason="OWNER_STOPPED")
                except Exception:
                    self._update(row,state="FAILED_UNCONFIRMED",reason="NATIVE_OWNER_FAILED")
                finally:
                    if type(application) is IntegerQuickPingDesktopApplication:
                        try:
                            drained = application.release_after_confirmed_exit()
                        except Exception:
                            drained = False
                        self._update(row,raw_records=application.raw_records)
                        if not drained:
                            self._update(row,state="DRAIN_UNCONFIRMED",reason="NATIVE_EXIT_UNCONFIRMED")
                        else:
                            persisted = self._record_persisted(application,row)
                            if row.state == "COMPLETED":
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
                                                or len(probes) != row.facts):
                                            raise PermissionError("Quick Ping batch durable proof projection differs")
                                    except (OSError, ValueError, RuntimeError, TypeError, DatabaseError):
                                        self._update(row,state="FAILED_UNCONFIRMED",reason="COMPLETION_PROOF_UNAVAILABLE")
                            with self._lock:
                                self._active = None
        except Exception:
            # The after-owner identity verification also matters. Preserve
            # task/session and raw/fact counts even if it now fails closed.
            self._update(row,state="FAILED_UNCONFIRMED" if drained else "DRAIN_UNCONFIRMED",reason="NATIVE_SCOPE_UNCONFIRMED")
