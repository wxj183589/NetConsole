"""Bounded, fair admission for the shared V2 collection engine."""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from threading import Condition, Event, Thread
from time import monotonic

from netconsole.core.v2_collection_resources import Pressure, ResourceAction

_LOGGER = logging.getLogger(__name__)
_START_ROLLBACK_TIMEOUT = 2.0
_DISPATCH_RETRY_SECONDS = 0.05


class ScheduleAdmission(str):
    ACCEPTED = "ACCEPTED"
    ALREADY_ACTIVE = "ALREADY_ACTIVE"
    WAITING_CAPACITY = "WAITING_CAPACITY"
    SATURATED = "SATURATED"
    RESOURCE_HOLD = "RESOURCE_HOLD"
    RESOURCE_STOP = "RESOURCE_STOP"
    DRAIN_UNCONFIRMED = "DRAIN_UNCONFIRMED"
    STOPPED = "STOPPED"


class CollectionPrelaunchResourceBlocked(RuntimeError):
    """Submission or worker preflight rejected the ticket before owner start."""
    def __init__(self, pressure: Pressure):
        self.admission = (
            ScheduleAdmission.RESOURCE_STOP if pressure.action is ResourceAction.STOP_CAPTURE
            else ScheduleAdmission.RESOURCE_HOLD
        )
        self.pressure = pressure
        self.reasons = pressure.reasons
        super().__init__(self.admission)


@dataclass(slots=True)
class _Job:
    job_id: str
    device_key: str
    priority: int
    run: Callable[[Event], object]
    future: Future[object]
    stop: Event
    estimated_bytes: int
    submitted_at: float
    ticket: int
    exclusive: bool = False
    dependency_keys: tuple[str,...] = ()
    owner_token: object | None = None
    reserve_dispatch: Callable[[Event], AbstractContextManager[object] | None] | None = None
    retry_dispatch_at: float = 0.0
    waited_for_dispatch: bool = False


class CollectionScheduler:
    """Fixed workers, bounded pending work, one active job per device.

    Priority is strong but not absolute: waiting jobs gain an age bonus, so a
    low-priority device cannot be starved by a continuous stream of urgent
    work. Callers own the transport and durable pipeline inside ``run``.
    """

    def __init__(
        self,
        *,
        max_active: int = 2,
        max_queue: int = 128,
        raw_budget_bytes: int = 64 * 1024 * 1024,
        aging_seconds: float = 1.0,
        resource_probe: Callable[[], Pressure] | None = None,
    ) -> None:
        if any(type(value) is not int or value < 1 for value in (max_active, max_queue, raw_budget_bytes)):
            raise ValueError("scheduler bounds must be positive integers")
        if type(aging_seconds) not in (int, float) or aging_seconds <= 0:
            raise ValueError("scheduler aging interval must be positive")
        if resource_probe is not None and not callable(resource_probe):
            raise ValueError("resource probe must be callable")
        self.max_active = max_active
        self.max_queue = max_queue
        self.raw_budget_bytes = raw_budget_bytes
        self.aging_seconds = float(aging_seconds)
        self._resource_probe = resource_probe
        self._condition = Condition()
        self._queues: dict[str, deque[_Job]] = {}
        self._jobs: dict[str, _Job] = {}
        self._active_devices: set[str] = set()
        self._parked_devices: dict[str, tuple[object,int,tuple[str,...]]] = {}
        self._exclusive_device: str | None = None
        self._reserved_bytes = 0
        self._ticket = 0
        self._closed = False
        self._workers = [
            Thread(target=self._worker, name=f"v2-collection-{index}", daemon=True)
            for index in range(max_active)
        ]
        started: list[Thread] = []
        try:
            for worker in self._workers:
                worker.start()
                started.append(worker)
        except BaseException as error:
            # Constructor failure must not orphan workers already started.
            # The partially constructed scheduler has no public shutdown path.
            with self._condition:
                self._closed = True
                self._condition.notify_all()
            deadline = monotonic() + _START_ROLLBACK_TIMEOUT
            for worker in started:
                worker.join(timeout=max(0.0, deadline - monotonic()))
            if any(worker.is_alive() for worker in started):
                raise RuntimeError("collection scheduler startup rollback did not drain") from error
            raise

    def submit(
        self,
        job_id: str,
        device_key: str,
        run: Callable[[Event], object],
        *,
        priority: int = 50,
        estimated_raw_bytes: int = 0,
        exclusive: bool = False,
        dependency_keys: tuple[str,...] = (),
        owner_token: object | None = None,
        immediate_slot: bool = False,
        raise_resource_blocked: bool = False,
        reserve_dispatch: Callable[[Event], AbstractContextManager[object] | None] | None = None,
    ) -> tuple[str, Future[object] | None]:
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("job_id is required")
        if not isinstance(device_key, str) or not device_key.strip():
            raise ValueError("device_key is required")
        if not callable(run):
            raise ValueError("job runner is required")
        if reserve_dispatch is not None and not callable(reserve_dispatch):
            raise ValueError("dispatch reservation must be callable")
        if type(priority) is not int or not 0 <= priority <= 100:
            raise ValueError("priority must be between 0 and 100")
        if type(estimated_raw_bytes) is not int or not 0 <= estimated_raw_bytes <= self.raw_budget_bytes:
            raise ValueError("estimated raw bytes exceed the scheduler budget")
        if any(type(flag) is not bool for flag in (exclusive, immediate_slot, raise_resource_blocked)):
            raise ValueError("scheduler admission flags must be boolean")
        if (type(dependency_keys) is not tuple or len(dependency_keys) > 4
                or any(type(key) is not str or not key.strip() or len(key) > 128 for key in dependency_keys)
                or len(set(dependency_keys)) != len(dependency_keys) or device_key in dependency_keys):
            raise ValueError("exact distinct scheduler dependency keys required")
        keys = {device_key, *dependency_keys}
        # A mixed native owner may wait *outside* the admitted queue until
        # a real slot is available. No raw bytes or five-second ticket are
        # consumed by a queue already holding older independent work.
        if immediate_slot:
            with self._condition:
                blocked = self._immediate_block_locked(job_id, keys, estimated_raw_bytes, exclusive)
                if blocked is not None:
                    return blocked, None
        pressure = self.resource_pressure()
        if not pressure.may_start_capture:
            blocked = CollectionPrelaunchResourceBlocked(pressure)
            if raise_resource_blocked:
                raise blocked
            return blocked.admission, None
        with self._condition:
            if immediate_slot:
                blocked = self._immediate_block_locked(job_id, keys, estimated_raw_bytes, exclusive)
                if blocked is not None:
                    return blocked, None
            if self._closed:
                return ScheduleAdmission.STOPPED, None
            if any(keys.intersection(parked[2]) for parked in self._parked_devices.values()):
                return ScheduleAdmission.DRAIN_UNCONFIRMED, None
            if job_id in self._jobs:
                return ScheduleAdmission.ALREADY_ACTIVE, None
            if any(keys.intersection((job.device_key, *job.dependency_keys)) for job in self._jobs.values()):
                return ScheduleAdmission.ALREADY_ACTIVE, None
            parked = self._parked_idle_locked()
            if len(self._jobs) + len(parked) >= self.max_queue or (
                self._reserved_bytes + sum(value[1] for value in parked) + estimated_raw_bytes > self.raw_budget_bytes
            ):
                return ScheduleAdmission.SATURATED, None
            future: Future[object] = Future()
            self._ticket += 1
            job = _Job(
                job_id, device_key, priority, run, future, Event(), estimated_raw_bytes,
                submitted_at=monotonic(), ticket=self._ticket, exclusive=exclusive,
                dependency_keys=dependency_keys, owner_token=owner_token, reserve_dispatch=reserve_dispatch,
            )
            self._jobs[job_id] = job
            self._queues[device_key] = deque((job,))
            self._reserved_bytes += estimated_raw_bytes
            self._condition.notify()
            return ScheduleAdmission.ACCEPTED, future

    def _immediate_block_locked(self, job_id, keys, estimated_raw_bytes, exclusive):
        if self._closed:
            return ScheduleAdmission.STOPPED
        if any(keys.intersection(parked[2]) for parked in self._parked_devices.values()):
            return ScheduleAdmission.DRAIN_UNCONFIRMED
        parked = self._parked_idle_locked()
        # A parked shared owner makes global-exclusive tickets ineligible.
        # Unrelated shared devices can use a free slot without bypassing eligible work.
        now = monotonic()
        queued_eligible = any(
            queue[0].retry_dispatch_at <= now and (not queue[0].exclusive or not self._parked_devices)
            for queue in self._queues.values() if queue
        )
        if (job_id in self._jobs
                or any(keys.intersection((job.device_key,*job.dependency_keys)) for job in self._jobs.values())
                or queued_eligible or self._exclusive_device is not None
                or (exclusive and (self._active_devices or self._parked_devices))
                or len(self._active_devices)+len(parked)>=self.max_active
                or len(self._jobs)+len(parked)>=self.max_queue
                or self._reserved_bytes+sum(value[1] for value in parked)+estimated_raw_bytes>self.raw_budget_bytes):
            return ScheduleAdmission.WAITING_CAPACITY
        return None

    def cancel(self, job_id: str) -> bool:
        return self._cancel(job_id)

    def owns_job(self, job_id: str, owner_token: object) -> bool:
        if owner_token is None:
            return False
        with self._condition:
            item=self._jobs.get(job_id)
            return item is not None and item.owner_token is owner_token

    def cancel_owned(self, job_id: str, owner_token: object) -> bool:
        if owner_token is None:
            return False
        return self._cancel(job_id,owner_token)

    def _cancel(self, job_id: str, owner_token: object | None=None) -> bool:
        with self._condition:
            job = self._jobs.get(job_id)
            if job is None or owner_token is not None and job.owner_token is not owner_token:
                return False
            job.stop.set()
            queued = self._queues.pop(job.device_key, None)
            if queued is not None:
                self._jobs.pop(job_id, None)
                self._reserved_bytes -= job.estimated_bytes
            self._condition.notify_all()
        # Future callbacks may re-enter the scheduler or wait for another
        # job. Invoke them only after releasing the scheduler state lock.
        if queued is not None:
            job.future.cancel()
        return True

    def cancel_pending(self, job_id: str, future: Future[object], *, keep_dispatch_wait: bool = False) -> bool:
        """Cancel only the exact still-queued ticket, never a later retry.

        A running capture may already own durable Raw; callers must join it
        instead of converting a queue deadline into a device interruption. A
        managed caller can retain a ticket already waiting on a dispatch lease.
        """
        with self._condition:
            job = self._jobs.get(job_id)
            if job is None or job.future is not future or job.device_key not in self._queues:
                return False
            if keep_dispatch_wait and job.waited_for_dispatch:
                return False
            job.stop.set()
            self._queues.pop(job.device_key)
            self._jobs.pop(job_id)
            self._reserved_bytes -= job.estimated_bytes
            self._condition.notify_all()
        future.cancel()
        return True

    def shutdown(self, *, wait: bool = True) -> None:
        """Close admission, cancel pending jobs and request cooperative drain."""
        cancelled = []
        with self._condition:
            if not self._closed:
                self._closed = True
                for job in self._jobs.values():
                    job.stop.set()
                for queue in self._queues.values():
                    for job in queue:
                        cancelled.append(job.future)
                        self._jobs.pop(job.job_id, None)
                        self._reserved_bytes -= job.estimated_bytes
                self._queues.clear()
                self._condition.notify_all()
            workers = tuple(self._workers)
        for future in cancelled:
            future.cancel()
        if wait:
            for worker in workers:
                worker.join()

    def job_state(self, job_id: str) -> str | None:
        """Observe an exact admission without creating persisted Task evidence."""
        with self._condition:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            return "QUEUED" if job.device_key in self._queues else "RUNNING"

    def _parked_idle_locked(self):
        """Retained native reservations not already accounted by a worker."""
        return tuple(value for key, value in self._parked_devices.items() if key not in self._active_devices)

    def park_device(self, device_key: str, owner: object) -> None:
        """Before worker return, fence exact device and Raw until proven exit."""
        if owner is None:
            raise ValueError("native drain owner token required")
        with self._condition:
            prior = self._parked_devices.get(device_key)
            if prior is not None:
                if prior[0] is not owner:
                    raise PermissionError("a different native owner already parked this device")
                return
            if device_key not in self._active_devices:
                raise RuntimeError("cannot park a device after its scheduler worker released")
            job = next(job for job in self._jobs.values() if job.device_key == device_key)
            self._parked_devices[device_key] = (owner, job.estimated_bytes, (job.device_key, *job.dependency_keys))
            self._condition.notify_all()

    def owns_parked_device(self, device_key: str, owner: object) -> bool:
        with self._condition:
            prior = self._parked_devices.get(device_key)
            return prior is not None and prior[0] is owner

    def release_parked_device(self, device_key: str, owner: object) -> bool:
        """Only the exact previously parked owner may report proven exit."""
        with self._condition:
            prior = self._parked_devices.get(device_key)
            if prior is None or prior[0] is not owner:
                return False
            self._parked_devices.pop(device_key)
            if self._exclusive_device == device_key and device_key not in self._active_devices:
                self._exclusive_device = None
            self._condition.notify_all()
            return True

    def budget_snapshot(self) -> dict:
        """Atomic scheduler reservation counts, not persisted or running Task evidence."""
        with self._condition:
            return {
                "dispatched_slots": len(self._active_devices),
                "pending_tickets": len(self._jobs) - len(self._active_devices),
                "max_active_slots": self.max_active,
                "max_admitted_tickets": self.max_queue,
                "parked_native_slots": len(self._parked_idle_locked()),
                "reserved_raw_bytes": self._reserved_bytes + sum(value[1] for value in self._parked_idle_locked()),
                "raw_budget_bytes": self.raw_budget_bytes,
                "admission_closed": self._closed,
            }

    @property
    def active_count(self) -> int:
        with self._condition:
            return len(self._active_devices)

    @property
    def pending_count(self) -> int:
        with self._condition:
            return len(self._jobs) - len(self._active_devices)

    @property
    def admission_closed(self) -> bool:
        with self._condition:
            return self._closed

    def resource_pressure(self) -> Pressure:
        """Fresh typed evidence, without interrupting any admitted owner."""
        if self._resource_probe is None:
            return Pressure(ResourceAction.NORMAL, ())
        try:
            pressure = self._resource_probe()
        except Exception:
            return Pressure(ResourceAction.STOP_CAPTURE, ("RESOURCE_PROBE_FAILED",))
        if type(pressure) is not Pressure:
            return Pressure(ResourceAction.STOP_CAPTURE, ("RESOURCE_PROBE_INVALID",))
        return pressure

    def _pick(self) -> tuple[_Job, AbstractContextManager[object], BaseException | None] | None:
        now = monotonic()
        candidates = [queue[0] for device, queue in self._queues.items() if device not in self._active_devices and queue]
        if self._parked_devices:
            # A parked owner prohibits any new global-exclusive job.
            candidates = [job for job in candidates if not job.exclusive]
        if (not candidates or self._exclusive_device is not None
                or len(self._active_devices) + len(self._parked_idle_locked()) >= self.max_active):
            return None
        def score(job: _Job) -> tuple[float, float, int]:
            age_bonus = min(100.0, (now - job.submitted_at) / self.aging_seconds * 25.0)
            return job.priority + age_bonus, now - job.submitted_at, -job.ticket
        for candidate in sorted(candidates, key=score, reverse=True):
            if now < candidate.retry_dispatch_at:
                continue
            scope = nullcontext()
            if candidate.reserve_dispatch is not None:
                try:
                    scope = candidate.reserve_dispatch(candidate.stop)
                    if scope is None:
                        candidate.waited_for_dispatch = True
                        candidate.retry_dispatch_at = monotonic() + _DISPATCH_RETRY_SECONDS
                        continue
                except BaseException as error:
                    return candidate, nullcontext(), error
            candidate.retry_dispatch_at = 0.0
            # Honor the drain barrier once the exclusive job can dispatch.
            if candidate.exclusive and (self._active_devices or self._parked_devices):
                try:
                    with scope:
                        return None
                except BaseException as error:
                    return candidate, nullcontext(), error
            return candidate, scope, None
        return None

    def _worker(self) -> None:
        while True:
            with self._condition:
                while not self._closed and not self._queues:
                    self._condition.wait()
                if self._closed and not self._queues:
                    return
                selected = self._pick()
                if selected is None:
                    waiting_resource = any(queue[0].retry_dispatch_at for queue in self._queues.values())
                    self._condition.wait(_DISPATCH_RETRY_SECONDS if waiting_resource else None)
                    continue
                job, scope, reservation_error = selected
                queue = self._queues.pop(job.device_key)
                queue.popleft()
                self._active_devices.add(job.device_key)
                if job.exclusive:
                    self._exclusive_device = job.device_key
            failure = None
            try:
                try:
                    with scope:
                        if not job.future.set_running_or_notify_cancel():
                            continue
                        if reservation_error is not None:
                            raise reservation_error
                        # Re-sample before owner start, including after waiting
                        # for an unrelated task or dispatch resource.
                        pressure = self.resource_pressure()
                        if not pressure.may_start_capture:
                            raise CollectionPrelaunchResourceBlocked(pressure)
                        result = job.run(job.stop)
                except BaseException as exc:
                    failure = exc
            finally:
                with self._condition:
                    self._active_devices.discard(job.device_key)
                    # An unconfirmed native exit still owns the original exclusive barrier.
                    if job.exclusive and job.device_key not in self._parked_devices:
                        self._exclusive_device = None
                    self._jobs.pop(job.job_id, None)
                    self._reserved_bytes -= job.estimated_bytes
                    self._condition.notify_all()
            # Publish terminal completion only after releasing reservations.
            # Waiting callers and completion callbacks can then safely submit
            # the next capture for this same device without a false BUSY.
            already_done = job.future.done()
            try:
                if failure is not None:
                    job.future.set_exception(failure)
                else:
                    job.future.set_result(result)
            except BaseException as error:
                # Future invokes callbacks synchronously after becoming terminal.
                # Keep the fixed worker only if the intended terminal outcome
                # was actually published. Do not hide an unfinished, cancelled,
                # already completed or incorrectly completed Future. This
                # cannot resume callbacks skipped by Future after the error.
                if (
                    not isinstance(error, Exception)
                    and not already_done
                    and job.future.done()
                    and not job.future.cancelled()
                    and job.future.exception() is failure
                    and (failure is not None or job.future.result() is result)
                ):
                    _LOGGER.exception("Collection Future completed, but its completion notification raised")
                else:
                    _LOGGER.exception("Collection Future terminal publication failed")
                    raise
