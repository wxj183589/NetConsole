"""Bounded coordination for protocol-specific collection and V2 raw receipts.

Adapters own the transport and must enforce the input byte limit at the read
boundary. No sockets, threads, data roots or durability primitives live here.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum
from threading import BoundedSemaphore, Event
from time import monotonic, time_ns

from netconsole.core.v2_collection_resources import Pressure, ResourceAction
from netconsole.core.v2_collection_scheduler import CollectionScheduler
from netconsole.core.v2_identity_contract import (
    MAX_SAFE_INTEGER,
    CaptureFormat,
    ObservationKey,
    RawObject,
    StreamKey,
    TargetRole,
    _token,
)


class CollectionMode(str, Enum):
    STANDARD = "STANDARD"
    COLLECT_ONLY = "COLLECT_ONLY"
    OFFLINE_REPLAY = "OFFLINE_REPLAY"


class DispatchAdmission(str, Enum):
    ACCEPTED = "ACCEPTED"
    ALREADY_ACTIVE = "ALREADY_ACTIVE"
    SATURATED = "SATURATED"
    STOPPED = "STOPPED"


class CaptureGenerationUnavailable(Exception):
    """The registered generation could not accept a fresh capture; no read was made."""


class RetryableCaptureError(Exception):
    """Adapter failure with no completed response; may be attempted again."""


class CollectionIssue(str, Enum):
    BUSY = "BUSY"
    CANCELLED = "CANCELLED"
    DEADLINE = "DEADLINE"
    RECEIVE_FAILED = "RECEIVE_FAILED"
    RAW_LIMIT = "RAW_LIMIT"
    CAPTURE_GENERATION_UNAVAILABLE = "CAPTURE_GENERATION_UNAVAILABLE"
    DURABILITY_UNCONFIRMED = "DURABILITY_UNCONFIRMED"
    RECEIPT_READ_FAILED = "RECEIPT_READ_FAILED"
    ANALYSIS_LEDGER_FAILED = "ANALYSIS_LEDGER_FAILED"
    FAILURE_RECEIPT_FAILED = "FAILURE_RECEIPT_FAILED"
    PARSE_FAILED = "PARSE_FAILED"
    PROJECT_FAILED = "PROJECT_FAILED"
    INVALID_REPLAY = "INVALID_REPLAY"
    ANALYSIS_DEFERRED = "ANALYSIS_DEFERRED"
    RESOURCE_HOLD = "RESOURCE_HOLD"
    RESOURCE_STOP = "RESOURCE_STOP"
    RESOURCE_UNAVAILABLE = "RESOURCE_UNAVAILABLE"
    SOURCE_DRAIN_UNCONFIRMED = "SOURCE_DRAIN_UNCONFIRMED"
    SEAL_FAILED = "SEAL_FAILED"
    EXPORT_UNCONFIRMED = "EXPORT_UNCONFIRMED"
    EXPORT_DEFERRED = "EXPORT_DEFERRED"


class SegmentState(str, Enum):
    SEALED = "SEALED"
    SEALED_PARTIAL = "SEALED_PARTIAL"
    NOT_SEALED = "NOT_SEALED"
    SEAL_FAILED = "SEAL_FAILED"



class TransferState(str, Enum):
    EXPORTED = "EXPORTED"
    NOT_EXPORTED = "NOT_EXPORTED"
    EXPORT_UNCONFIRMED = "EXPORT_UNCONFIRMED"


@dataclass(frozen=True, slots=True)
class Capture:
    payload: bytes
    format: CaptureFormat
    role: TargetRole

    def __post_init__(self) -> None:
        if type(self.payload) is not bytes or type(self.format) is not CaptureFormat or type(self.role) is not TargetRole:
            raise ValueError("capture requires immutable bytes, explicit format and role")


@dataclass(frozen=True, slots=True)
class Received:
    key: ObservationKey
    selector: str
    attempt: int
    capture: Capture
    # Local process receipt clock; not a device clock or historical correction.
    host_received_ns: int

    def __post_init__(self) -> None:
        if type(self.key) is not ObservationKey or type(self.capture) is not Capture:
            raise ValueError("typed capture and observation key required")
        _token(self.selector)
        if type(self.attempt) is not int or not 1 <= self.attempt <= 4:
            raise ValueError("invalid capture attempt")
        if type(self.host_received_ns) is not int or self.host_received_ns < 0:
            raise ValueError("invalid recorded receipt clock")


@dataclass(frozen=True, slots=True)
class DurableReceipt:
    key: ObservationKey
    raw: RawObject
    replayed: bool = False

    def __post_init__(self) -> None:
        if (type(self.key) is not ObservationKey or type(self.raw) is not RawObject
                or self.raw.site_id != self.key.stream.site_id or type(self.replayed) is not bool):
            raise ValueError("invalid scoped raw receipt")


@dataclass(frozen=True, slots=True)
class VerifiedReplay:
    received: Received
    receipt: DurableReceipt


@dataclass(frozen=True, slots=True)
class SourceCaptureProgress:
    name: str
    received: int
    persisted: int
    failed: int
    last_issue: CollectionIssue | None
    raw_segment_state: SegmentState | None


@dataclass(frozen=True, slots=True)
class CollectionProgress:
    received: int = 0
    persisted: int = 0
    parsed: int = 0
    projected: int = 0
    failed: int = 0
    replayed: int = 0
    last_issue: CollectionIssue | None = None

    dispatched: int = 0
    deferred: int = 0
    raw_segment_state: SegmentState | None = None
    raw_transfer_state: TransferState | None = None
    source_counts: tuple[SourceCaptureProgress, ...] = ()

    @property
    def unfinished_raw(self) -> int:
        return self.received - self.persisted


@dataclass(frozen=True, slots=True)
class Limits:
    concurrent: int = 2
    max_response_bytes: int = 256 * 1024
    max_steps: int = 64
    retries: int = 0

    def __post_init__(self) -> None:
        for value, minimum, maximum in (
            (self.concurrent, 1, 64), (self.max_response_bytes, 1, 4 * 1024 * 1024),
            (self.max_steps, 1, 4096), (self.retries, 0, 3),
        ):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError("collection limit outside supported range")
        if self.concurrent * self.max_response_bytes > 64 * 1024 * 1024:
            raise ValueError("aggregate raw admission budget exceeds 64 MiB")


def check_pressure(probe: Callable[[], Pressure] | None, *, analysis: bool) -> CollectionIssue | None:
    if probe is None:
        return None
    try:
        result = probe()
    except (OSError, RuntimeError, ValueError):
        return CollectionIssue.RESOURCE_UNAVAILABLE
    if type(result) is not Pressure:
        return CollectionIssue.RESOURCE_UNAVAILABLE
    if result.action is ResourceAction.STOP_CAPTURE:
        return CollectionIssue.RESOURCE_STOP
    if result.action is ResourceAction.HOLD_NEW_CAPTURE:
        return CollectionIssue.RESOURCE_HOLD
    if analysis and not result.may_start_analysis:
        return CollectionIssue.ANALYSIS_DEFERRED
    return None


# A fully inspected observation may deliberately have no business fact. It
# still reaches an atomic batch projector so Catalog coverage remains complete.
RAW_ONLY_REPLAY = object()


class CollectionEngine:
    """One in-flight raw response per admitted job; no internal wait queue."""

    def __init__(self, limits: Limits = Limits()) -> None:
        if type(limits) is not Limits:
            raise ValueError("explicit collection Limits required")
        self.limits = limits
        self._slots = BoundedSemaphore(limits.concurrent)

    def create_scheduler(
        self, *, max_queue: int = 128, aging_seconds: float = 1.0,
        resource_probe: Callable[[], Pressure] | None = None,
    ) -> CollectionScheduler:
        """Create the only shared admission path for asynchronous V2 jobs."""
        return CollectionScheduler(
            max_active=self.limits.concurrent,
            max_queue=max_queue,
            raw_budget_bytes=self.limits.concurrent * self.limits.max_response_bytes,
            aging_seconds=aging_seconds,
            resource_probe=resource_probe,
        )

    def execute(
        self,
        mode: CollectionMode,
        *,
        stream: StreamKey,
        stop: Event,
        timeout_s: float,
        selectors: tuple[str, ...] = (),
        first_sequence: int = 1,
        acquire: Callable[[str, float, Event], Capture | Received] | None = None,
        persist: Callable[[Received], DurableReceipt] | None = None,
        replay: Iterable[VerifiedReplay] | None = None,
        parse: Callable[[Received], object] | None = None,
        project: Callable[[ObservationKey, object], None] | None = None,
        project_batch: Callable[[tuple[tuple[ObservationKey, object], ...]], int] | None = None,
        dispatch: Callable[[Received, DurableReceipt], DispatchAdmission] | None = None,
        pressure: Callable[[], Pressure] | None = None,
        observe: Callable[[CollectionProgress], None] | None = None,
    ) -> CollectionProgress:
        """Run an explicit mode using bounded adapter-supplied capabilities.

        Projectors must idempotently key transactions by observation and parser
        version. Adapter timeouts govern transport I/O; this layer is cooperative.
        """
        if type(mode) is not CollectionMode or type(stream) is not StreamKey:
            raise ValueError("explicit mode and stream required")
        if observe is not None and not callable(observe):
            raise ValueError("explicit progress observer required")
        if pressure is not None and not callable(pressure):
            raise ValueError("explicit resource sampler required")
        if not isinstance(stop, Event):
            raise ValueError("explicit cooperative stop token required")
        if type(timeout_s) not in (int, float) or not 0 < timeout_s <= 3600:
            raise ValueError("invalid collection deadline")
        if type(selectors) is not tuple or len(selectors) > self.limits.max_steps:
            raise ValueError("selectors must be bounded")
        if type(first_sequence) is not int or not 1 <= first_sequence <= MAX_SAFE_INTEGER - max(0, len(selectors) - 1):
            raise ValueError("sequence range outside the wire contract")
        for selector in selectors:
            _token(selector)
        if mode is CollectionMode.OFFLINE_REPLAY:
            if acquire is not None or persist is not None or selectors or replay is None:
                raise ValueError("offline replay cannot invoke live acquisition or raw writes")
        elif not selectors or not callable(acquire) or not callable(persist) or replay is not None:
            raise ValueError("capture modes require an adapter and a durable sink")
        if project_batch is not None and (
            mode is not CollectionMode.OFFLINE_REPLAY or not callable(project_batch)
            or project is not None or dispatch is not None or self.limits.max_steps > 32
        ):
            raise ValueError("atomic projection requires an explicitly bounded offline batch")
        if mode is CollectionMode.COLLECT_ONLY:
            if parse is not None or project is not None or dispatch is not None:
                raise ValueError("collect-only cannot invoke business parsing or projection")
        elif dispatch is not None:
            if not callable(dispatch) or parse is not None or project is not None:
                raise ValueError("select either async dispatch or synchronous parse/project")
        elif not callable(parse) or (not callable(project) and project_batch is None):
            raise ValueError("analysis modes require parser and idempotent projection")
        if not self._slots.acquire(blocking=False):
            return CollectionProgress(last_issue=CollectionIssue.BUSY)
        try:
            return self._run(mode, stream, stop, monotonic() + timeout_s, selectors,
                             first_sequence, acquire, persist, replay, parse, project, project_batch, dispatch, pressure, observe)
        finally:
            self._slots.release()

    def _run(self, mode, stream, stop, deadline, selectors, first, acquire, persist, replay, parse, project, project_batch,
             dispatch, pressure, observe):
        received = persisted = parsed = projected = failed = duplicates = 0
        dispatched = deferred = 0
        issue = None

        def progress():
            return CollectionProgress(received, persisted, parsed, projected, failed, duplicates, issue,
                                      dispatched, deferred)

        def report():
            if observe is not None:
                try:
                    observe(progress())
                except Exception:
                    # Live telemetry must not prevent the next durable write.
                    pass

        def halted():
            if stop.is_set():
                return CollectionIssue.CANCELLED
            if monotonic() >= deadline:
                return CollectionIssue.DEADLINE
            return None

        batch = []
        iterator = iter(replay if replay is not None else selectors)
        previous = 0
        exhausted = object()
        for index in range(self.limits.max_steps + 1):
            if boundary := halted():
                issue = boundary
                break
            item = next(iterator, exhausted)
            if item is exhausted:
                break
            if index == self.limits.max_steps:
                failed += 1
                issue = CollectionIssue.INVALID_REPLAY
                break
            if mode is CollectionMode.OFFLINE_REPLAY:
                if (
                    type(item) is not VerifiedReplay or type(item.received) is not Received
                    or type(item.receipt) is not DurableReceipt
                    or item.received.key.stream != stream or item.received.key.sequence <= previous
                    or len(item.received.capture.payload) > self.limits.max_response_bytes
                    or not self._matches(item.received, item.receipt)
                ):
                    failed += 1
                    issue = CollectionIssue.INVALID_REPLAY
                    break
                response = item.received
                receipt = item.receipt
                previous = response.key.sequence
                persisted += 1
                received += 1
                report()
            else:
                response = None
                for attempt in range(1, self.limits.retries + 2):
                    if boundary := halted() or check_pressure(pressure, analysis=False):
                        issue = boundary
                        break
                    try:
                        capture = acquire(item, max(0.0, deadline - monotonic()), stop)
                    except CaptureGenerationUnavailable:
                        failed += 1
                        issue = CollectionIssue.CAPTURE_GENERATION_UNAVAILABLE
                        break
                    except RetryableCaptureError:
                        if attempt == self.limits.retries + 1:
                            failed += 1
                            issue = CollectionIssue.RECEIVE_FAILED
                        continue
                    except Exception:
                        failed += 1
                        issue = CollectionIssue.RECEIVE_FAILED
                        break
                    key = ObservationKey(stream, first + index)
                    if type(capture) is Received:
                        # Some trusted sources record the observation at ingress.
                        # Preserve that clock, but never adopt another observation.
                        if capture.key != key or capture.selector != item or capture.attempt != attempt:
                            failed += 1
                            issue = CollectionIssue.RECEIVE_FAILED
                            break
                        payload = capture.capture
                    else:
                        payload = capture
                    if type(payload) is not Capture or len(payload.payload) > self.limits.max_response_bytes:
                        failed += 1
                        issue = CollectionIssue.RAW_LIMIT
                        break
                    response = capture if type(capture) is Received else Received(key, item, attempt, payload, time_ns())
                    break
                if response is None:
                    break
                # Drain a response that already returned, even when the stop
                # or deadline was signaled during the blocking adapter read.
                received += 1
                report()
                try:
                    receipt = persist(response)
                    if not self._matches(response, receipt):
                        raise ValueError("sink did not confirm this response")
                except Exception:
                    failed += 1
                    issue = CollectionIssue.DURABILITY_UNCONFIRMED
                    break
                persisted += 1
                duplicates += int(receipt.replayed)
                report()
            if mode is CollectionMode.COLLECT_ONLY:
                continue
            if boundary := halted() or check_pressure(pressure, analysis=True):
                issue = boundary
                deferred += 1
                report()
                if boundary is CollectionIssue.ANALYSIS_DEFERRED and mode is CollectionMode.STANDARD:
                    # Soft pressure defers only business work; continue acquiring
                    # and confirming Raw while disk and admission permit it.
                    continue
                break
            if dispatch is not None:
                try:
                    admission = dispatch(response, receipt)
                except Exception:
                    admission = None
                if admission is DispatchAdmission.ACCEPTED or admission is DispatchAdmission.ALREADY_ACTIVE:
                    dispatched += 1
                else:
                    # Raw is already committed. Cold replay enumerates durable observations,
                    # not just notifications accepted by this process.
                    deferred += 1
                    issue = CollectionIssue.ANALYSIS_DEFERRED
                continue
            try:
                result = parse(response)
            except Exception:
                failed += 1
                issue = CollectionIssue.PARSE_FAILED
                continue
            if project_batch is None or result is not RAW_ONLY_REPLAY:
                parsed += 1
            report()
            if boundary := halted():
                issue = boundary
                break
            if project_batch is not None:
                batch.append((response.key, result))
                continue
            try:
                project(response.key, result)
            except Exception:
                failed += 1
                issue = CollectionIssue.PROJECT_FAILED
            else:
                projected += 1
                report()
        if project_batch is not None and batch and issue is None and not failed:
            issue = halted() or check_pressure(pressure, analysis=True)
            if issue is None:
                try:
                    added = project_batch(tuple(batch))
                    if type(added) is not int or not 0 <= added <= parsed:
                        raise ValueError("invalid committed batch count")
                except Exception:
                    failed += 1
                    issue = CollectionIssue.PROJECT_FAILED
                else:
                    projected = added
            report()
        return progress()

    @staticmethod
    def _matches(response: Received, receipt: object) -> bool:
        return (
            type(receipt) is DurableReceipt and type(receipt.replayed) is bool
            and receipt.key == response.key
            and receipt.raw == RawObject.from_bytes(response.key.stream.site_id, response.capture.payload)
        )
