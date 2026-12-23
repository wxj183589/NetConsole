"""Bounded, fair admission for the shared V2 collection engine."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from threading import Condition, Event, Thread
from time import monotonic

from netconsole.core.v2_collection_resources import Pressure, ResourceAction


class ScheduleAdmission(str):
    ACCEPTED = "ACCEPTED"
    ALREADY_ACTIVE = "ALREADY_ACTIVE"
    SATURATED = "SATURATED"
    RESOURCE_HOLD = "RESOURCE_HOLD"
    RESOURCE_STOP = "RESOURCE_STOP"
    STOPPED = "STOPPED"


class CollectionPrelaunchResourceBlocked(RuntimeError):
    """A queued ticket reached the worker but no owner was started."""
    def __init__(self, pressure: Pressure):
        self.admission = (
            ScheduleAdmission.RESOURCE_STOP if pressure.action is ResourceAction.STOP_CAPTURE
            else ScheduleAdmission.RESOURCE_HOLD
        )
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
    exclusive: bool = False
    submitted_at: float = field(default_factory=monotonic)
    ticket: int = 0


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
        self._active_exclusive = False
        self._reserved_bytes = 0
        self._ticket = 0
        self._served = 0
        self._last_served: dict[str, int] = {}
        self._closed = False
        self._workers = [
            Thread(target=self._worker, name=f"v2-collection-{index}", daemon=True)
            for index in range(max_active)
        ]
        for worker in self._workers:
            worker.start()

    def submit(
        self,
        job_id: str,
        device_key: str,
        run: Callable[[Event], object],
        *,
        priority: int = 50,
        estimated_raw_bytes: int = 0,
        exclusive: bool = False,
    ) -> tuple[str, Future[object] | None]:
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("job_id is required")
        if not isinstance(device_key, str) or not device_key.strip():
            raise ValueError("device_key is required")
        if not callable(run):
            raise ValueError("job runner is required")
        if type(priority) is not int or not 0 <= priority <= 100:
            raise ValueError("priority must be between 0 and 100")
        if type(estimated_raw_bytes) is not int or not 0 <= estimated_raw_bytes <= self.raw_budget_bytes:
            raise ValueError("estimated raw bytes exceed the scheduler budget")
        if type(exclusive) is not bool:
            raise ValueError("exclusive scheduler admission must be boolean")
        pressure = self._pressure()
        if pressure is ResourceAction.STOP_CAPTURE:
            return ScheduleAdmission.RESOURCE_STOP, None
        if pressure is ResourceAction.HOLD_NEW_CAPTURE:
            return ScheduleAdmission.RESOURCE_HOLD, None
        with self._condition:
            if self._closed:
                return ScheduleAdmission.STOPPED, None
            if job_id in self._jobs:
                return ScheduleAdmission.ALREADY_ACTIVE, None
            if device_key in self._active_devices or device_key in self._queues:
                return ScheduleAdmission.ALREADY_ACTIVE, None
            if len(self._jobs) >= self.max_queue or self._reserved_bytes + estimated_raw_bytes > self.raw_budget_bytes:
                return ScheduleAdmission.SATURATED, None
            future: Future[object] = Future()
            self._ticket += 1
            job = _Job(job_id, device_key, priority, run, future, Event(), estimated_raw_bytes, exclusive=exclusive, ticket=self._ticket)
            self._jobs[job_id] = job
            self._queues[device_key] = deque((job,))
            self._reserved_bytes += estimated_raw_bytes
            self._condition.notify()
            return ScheduleAdmission.ACCEPTED, future

    def cancel(self, job_id: str) -> bool:
        with self._condition:
            job = self._jobs.get(job_id)
            if job is None:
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

    def cancel_pending(self, job_id: str, future: Future[object]) -> bool:
        """Cancel only the exact still-queued ticket, never a later retry.

        A running capture may already own durable Raw; callers must join it
        instead of converting a queue deadline into a device interruption.
        """
        with self._condition:
            job = self._jobs.get(job_id)
            if job is None or job.future is not future or job.device_key not in self._queues:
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

    def budget_snapshot(self) -> dict:
        """Atomic scheduler reservation counts, not persisted or running Task evidence."""
        with self._condition:
            return {
                "dispatched_slots": len(self._active_devices),
                "pending_tickets": len(self._jobs) - len(self._active_devices),
                "max_active_slots": self.max_active,
                "max_admitted_tickets": self.max_queue,
                "reserved_raw_bytes": self._reserved_bytes,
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

    def resource_pressure(self) -> Pressure:
        """Fresh typed evidence, without interrupting any admitted owner."""
        if self._resource_probe is None:
            return Pressure(ResourceAction.NORMAL, ())
        try:
            pressure = self._resource_probe()
        except (OSError, RuntimeError, ValueError):
            return Pressure(ResourceAction.STOP_CAPTURE, ("RESOURCE_PROBE_FAILED",))
        if type(pressure) is not Pressure:
            return Pressure(ResourceAction.STOP_CAPTURE, ("RESOURCE_PROBE_INVALID",))
        return pressure

    def _pressure(self) -> ResourceAction | None:
        pressure = self.resource_pressure()
        return None if pressure.may_start_capture else pressure.action

    def _pick(self) -> _Job | None:
        now = monotonic()
        candidates = [queue[0] for device, queue in self._queues.items() if device not in self._active_devices and queue]
        if not candidates or self._active_exclusive:
            return None
        def score(job: _Job) -> tuple[float, float, int]:
            age_bonus = min(100.0, (now - job.submitted_at) / self.aging_seconds * 25.0)
            return job.priority + age_bonus, now - job.submitted_at, -self._last_served.get(job.device_key, 0)
        candidate = max(candidates, key=score)
        # A selected exclusive job is a drain barrier, not a competing
        # worker: do not let newer shared jobs keep it waiting forever.
        if candidate.exclusive and self._active_devices:
            return None
        return candidate

    def _worker(self) -> None:
        while True:
            with self._condition:
                while not self._closed and not self._queues:
                    self._condition.wait()
                if self._closed and not self._queues:
                    return
                job = self._pick()
                if job is None:
                    self._condition.wait()
                    continue
                queue = self._queues.pop(job.device_key)
                queue.popleft()
                self._active_devices.add(job.device_key)
                self._active_exclusive = job.exclusive
                self._served += 1
                self._last_served[job.device_key] = self._served
            failure = None
            try:
                if not job.future.set_running_or_notify_cancel():
                    continue
                try:
                    # A pending ticket may wait behind a different device.
                    # Re-sample before any owner/Raw/Task admission; never
                    # interpret resource pressure as a request to kill a
                    # capture that already started.
                    pressure = self.resource_pressure()
                    if not pressure.may_start_capture:
                        raise CollectionPrelaunchResourceBlocked(pressure)
                    result = job.run(job.stop)
                except BaseException as exc:
                    failure = exc
            finally:
                with self._condition:
                    self._active_devices.discard(job.device_key)
                    if job.exclusive:
                        self._active_exclusive = False
                    self._jobs.pop(job.job_id, None)
                    self._reserved_bytes -= job.estimated_bytes
                    self._condition.notify_all()
            # Publish terminal completion only after releasing reservations.
            # Waiting callers and completion callbacks can then safely submit
            # the next capture for this same device without a false BUSY.
            if failure is not None:
                job.future.set_exception(failure)
            else:
                job.future.set_result(result)
