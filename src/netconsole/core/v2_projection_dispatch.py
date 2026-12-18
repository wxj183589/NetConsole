"""Bounded, asynchronous notification of already-durable observations.

Raw is the durable backlog, not this queue. On recovery/retry the owner feeds a
stream of durable observations through the engine's OFFLINE_REPLAY path. The
projector MUST atomically compare immutable ticket metadata and commit its
business facts + completion marker by Ticket.work_key. Separate parser versions
must never overwrite earlier results. No transport or data-root selection here.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from threading import Condition, Thread

from netconsole.core.v2_collection_engine import DispatchAdmission, DurableReceipt, Received
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, TargetRole, _token


@dataclass(frozen=True, slots=True)
class Ticket:
    observation: ObservationKey
    raw: RawObject
    selector: str
    attempt: int
    host_received_ns: int
    format: CaptureFormat
    role: TargetRole
    parser: str
    version: str

    @property
    def work_key(self) -> tuple[ObservationKey, str, str]:
        return self.observation, self.parser, self.version


@dataclass(frozen=True, slots=True)
class DispatchStats:
    outstanding: int
    parsed: int
    projected: int
    duplicates: int
    failures: int
    last_failure: str | None


class ProjectionDispatcher:
    """One parser worker. Capacity includes its running ticket; queue holds no bytes."""

    def __init__(self, *, parser: str, version: str, capacity: int, max_bytes: int,
                 load: Callable[[Ticket], Received], completed: Callable[[Ticket], bool],
                 parse: Callable[[Received], object], project: Callable[[Ticket, object], None],
                 record_failure: Callable[[Ticket, str], None]) -> None:
        _token(parser)
        _token(version)
        if type(capacity) is not int or not 1 <= capacity <= 4096:
            raise ValueError("invalid admission capacity")
        if type(max_bytes) is not int or not 1 <= max_bytes <= 4 * 1024 * 1024:
            raise ValueError("invalid per-observation read cap")
        if not all(map(callable, (load, completed, parse, project, record_failure))):
            raise ValueError("dispatcher requires durable reader, ledger, parser, projector and failure recorder")
        self._parser, self._version = parser, version
        self._capacity, self._max_bytes = capacity, max_bytes
        self._load, self._completed = load, completed
        self._parse, self._project, self._record_failure = parse, project, record_failure
        self._condition = Condition()
        self._queue: deque[Ticket] = deque()
        self._active: dict[tuple[ObservationKey, str, str], Ticket] = {}
        self._closed = False
        self._parsed = self._projected = self._failures = self._duplicates = 0
        self._last_failure: str | None = None
        self._worker = Thread(target=self._run, name="nc-v2-project", daemon=True)
        self._worker.start()

    def _ticket(self, item: Received, raw: RawObject) -> Ticket:
        if (type(item) is not Received or len(item.capture.payload) > self._max_bytes
                or RawObject.from_bytes(item.key.stream.site_id, item.capture.payload) != raw):
            raise ValueError("raw hash, scope, length or limit mismatch")
        return Ticket(item.key, raw, item.selector, item.attempt, item.host_received_ns,
                      item.capture.format, item.capture.role, self._parser, self._version)

    def submit(self, item: Received, receipt: DurableReceipt) -> DispatchAdmission:
        if type(item) is not Received or type(receipt) is not DurableReceipt or receipt.key != item.key:
            raise ValueError("durable receipt required for this observation")
        ticket = self._ticket(item, receipt.raw)
        with self._condition:
            if self._closed:
                return DispatchAdmission.STOPPED
            previous = self._active.get(ticket.work_key)
            if previous is not None:
                if previous != ticket:
                    raise ValueError("same observation has conflicting immutable evidence")
                return DispatchAdmission.ALREADY_ACTIVE
            if len(self._active) >= self._capacity:
                return DispatchAdmission.SATURATED
            self._active[ticket.work_key] = ticket
            self._queue.append(ticket)
            self._condition.notify_all()
            return DispatchAdmission.ACCEPTED

    def stats(self) -> DispatchStats:
        with self._condition:
            return DispatchStats(len(self._active), self._parsed, self._projected, self._duplicates,
                                 self._failures, self._last_failure)

    def stop(self, timeout: float = 0) -> bool:
        """Close admission immediately. Queued locators drain; collection need not wait."""
        if not 0 <= timeout <= 3600:
            raise ValueError("invalid stop deadline")
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        self._worker.join(timeout)
        return not self._worker.is_alive()

    def _process(self, ticket: Ticket) -> None:
        stage = "READ_FAILED"
        try:
            # Reader must bound reads using ticket.raw.byte_length before allocating.
            item = self._load(ticket)
            if self._ticket(item, ticket.raw) != ticket:
                raise ValueError("immutable evidence changed")
            stage = "LEDGER_FAILED"
            done = self._completed(ticket)
            if type(done) is not bool:
                raise ValueError("explicit completion acknowledgment required")
            if done:
                with self._condition:
                    self._duplicates += 1
                return
            stage = "PARSE_FAILED"
            value = self._parse(item)
            with self._condition:
                self._parsed += 1
            stage = "PROJECT_FAILED"
            self._project(ticket, value)
            with self._condition:
                self._projected += 1
        except Exception:
            try:
                self._record_failure(ticket, stage)
            except Exception:
                stage += "+FAILURE_RECEIPT_FAILED"
            with self._condition:
                self._failures += 1
                self._last_failure = stage

    def _run(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._queue or self._closed)
                if not self._queue:
                    return
                ticket = self._queue.popleft()
            try:
                self._process(ticket)
            finally:
                with self._condition:
                    del self._active[ticket.work_key]
                    self._condition.notify_all()
