"""One finite isolated Ground COLLECT_ONLY plan over scoped capture lanes.

Transport constructors and business parsing do not live in this module. The
same existing Ground CollectionEngine admits every lane through its bounded
scheduler; this caller never creates an unbounded lane thread per request.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import CancelledError, Future
from dataclasses import dataclass, field, replace
from threading import Event, Lock
from time import monotonic
from types import MethodType

from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_engine import (
    Capture,
    CaptureGenerationUnavailable,
    CollectionEngine,
    CollectionIssue,
    CollectionMode,
    CollectionProgress,
    DurableReceipt,
    Received,
    SegmentState,
)
from netconsole.core.v2_collection_resources import Pressure
from netconsole.core.v2_collection_scheduler import ScheduleAdmission
from netconsole.core.v2_identity_contract import CaptureFormat, StreamKey, TargetRole, _token, _uuid
from netconsole.storage.v2_collection_file_raw import FileReceiptSink


@dataclass(frozen=True, slots=True)
class CaptureLane:
    name: str
    stream: StreamKey
    selectors: tuple[str, ...]
    read: Callable[[str, float, Event], Capture]
    confirm: Callable[[Received], DurableReceipt]
    expected_format: CaptureFormat
    expected_role: TargetRole
    segment: FileReceiptSink | None = None

    def __post_init__(self) -> None:
        _token(self.name)
        if (type(self.stream) is not StreamKey or type(self.selectors) is not tuple
                or not 1 <= len(self.selectors) <= 64
                or not callable(self.read) or not callable(self.confirm)
                or type(self.expected_format) is not CaptureFormat or type(self.expected_role) is not TargetRole):
            raise ValueError("typed finite COLLECT_ONLY lane required")
        for selector in self.selectors:
            _token(selector)
        if self.segment is not None and (
            type(self.segment) is not FileReceiptSink or self.segment.stream != self.stream
        ):
            raise ValueError("segment authority must match this lane")


@dataclass(frozen=True, slots=True)
class MultiSourceCapturePlan:
    authority_site: str
    lanes: tuple[CaptureLane, ...]
    _admission: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        _uuid(self.authority_site)
        if (type(self.lanes) is not tuple or not 2 <= len(self.lanes) <= 4
                or any(type(lane) is not CaptureLane for lane in self.lanes)):
            raise ValueError("a plan requires 2 to 4 bounded source lanes")
        names, sources = set(), set()
        for lane in self.lanes:
            if (lane.stream.site_id != self.authority_site
                    or lane.name in names or lane.stream.source_id in sources):
                raise ValueError("mixed site or overlapping source admission")
            names.add(lane.name)
            sources.add(lane.stream.source_id)


@dataclass(frozen=True, slots=True)
class SourceCaptureOutcome:
    name: str
    stream: StreamKey
    progress: CollectionProgress


@dataclass(frozen=True, slots=True)
class MultiSourceCaptureResult:
    progress: CollectionProgress
    sources: tuple[SourceCaptureOutcome, ...]


def _combine(results: tuple[CollectionProgress, ...]) -> CollectionProgress:
    # A confirmed write/parse-independent source failure takes precedence over
    # cancellation and admission; each exact issue is still in the source row.
    issues = [part.last_issue for part in results if part.last_issue is not None]
    last_issue = next(
        (issue for issue in (CollectionIssue.DURABILITY_UNCONFIRMED, CollectionIssue.SEAL_FAILED)
         if issue in issues),
        next((issue for issue in issues if issue is not CollectionIssue.CANCELLED),
             issues[0] if issues else None),
    )
    return CollectionProgress(
        received=sum(p.received for p in results), persisted=sum(p.persisted for p in results),
        failed=sum(p.failed for p in results), replayed=sum(p.replayed for p in results),
        last_issue=last_issue,
        # There is no combined archive or combined transfer to claim here.
    )


def bind_segment_confirmation(
    confirm: Callable[[Received], DurableReceipt], segment: FileReceiptSink | None,
) -> Callable[[Received], DurableReceipt]:
    """Count a receipt only if the segment we will seal owns this exact observation."""
    if segment is None or (
        isinstance(confirm, MethodType) and confirm.__self__ is segment and confirm.__func__ is FileReceiptSink.commit
    ):
        # The ordinary sink checks the full immutable observation in its own commit.
        return confirm

    def confirm_and_verify(item: Received) -> DurableReceipt:
        receipt = confirm(item)
        verified = segment.replay(item.key)
        # A callback may manage a catalog or a second root with the same StreamKey.
        # Matching the bytes alone cannot distinguish independently timed samples.
        if (type(receipt) is not DurableReceipt or verified.received != item
                or verified.receipt.key != receipt.key or verified.receipt.raw != receipt.raw):
            raise ValueError("registered segment did not confirm this observation")
        return receipt

    return confirm_and_verify


def bind_segment_acquisition(
    read: Callable[[str, float, Event], Capture | Received], segment: FileReceiptSink | None,
) -> Callable[[str, float, Event], Capture | Received]:
    if segment is None:
        return read
    admitted = False

    def acquire(selector, timeout, token):
        nonlocal admitted
        # Inside engine admission: cancellation, concurrency, deadline and
        # resource-stop retain their established precedence over this check.
        if not admitted:
            try:
                segment.require_open_for_capture()
            except (OSError, ValueError, RuntimeError) as exc:
                raise CaptureGenerationUnavailable from exc
            admitted = True
        return read(selector, timeout, token)

    return acquire


def _run_lane(
    lane: CaptureLane, *, engine: CollectionEngine, stop: Event, deadline: float,
    pressure: Callable[[], Pressure] | None, observe: Callable[[CollectionProgress], None],
) -> CollectionProgress:
    remaining = deadline - monotonic()
    if stop.is_set():
        return CollectionProgress(last_issue=CollectionIssue.CANCELLED)
    if remaining <= 0:
        return CollectionProgress(last_issue=CollectionIssue.DEADLINE)

    def acquire(selector, timeout, token):
        capture = lane.read(selector, timeout, token)
        if (type(capture) is not Capture or capture.format is not lane.expected_format
                or capture.role is not lane.expected_role):
            raise ValueError("capture does not match its explicit source format and role")
        return capture

    outcome = engine.execute(
        CollectionMode.COLLECT_ONLY, stream=lane.stream, stop=stop, timeout_s=remaining,
        selectors=lane.selectors, acquire=bind_segment_acquisition(acquire, lane.segment),
        persist=bind_segment_confirmation(lane.confirm, lane.segment),
        pressure=pressure, observe=observe,
    )
    if lane.segment is None or outcome.last_issue is CollectionIssue.CAPTURE_GENERATION_UNAVAILABLE:
        return outcome
    if outcome.persisted == 0 or outcome.persisted != outcome.received:
        return replace(outcome, raw_segment_state=SegmentState.NOT_SEALED)
    try:
        lane.segment.seal(first_sequence=1, confirmed_count=outcome.persisted)
    except (OSError, RuntimeError, ValueError):
        return replace(
            outcome, raw_segment_state=SegmentState.SEAL_FAILED,
            last_issue=CollectionIssue.SEAL_FAILED, failed=outcome.failed + 1,
        )
    complete = outcome.persisted == len(lane.selectors) and not outcome.failed and outcome.last_issue is None
    return replace(outcome, raw_segment_state=SegmentState.SEALED if complete else SegmentState.SEALED_PARTIAL)


def execute_capture_plan(
    plan: MultiSourceCapturePlan, *, engine: CollectionEngine, stop: Event, timeout_s: float = 5,
    pressure: Callable[[], Pressure] | None = None, observe: Callable[[CollectionProgress], None] | None = None,
    observe_sources: Callable[[MultiSourceCaptureResult], None] | None = None,
) -> MultiSourceCaptureResult:
    """Join all admitted lanes before returning; do not infer drain from timeout.

    Adapters must respect their finite remaining I/O timeout and the shared
    stop token. A noncooperating lane keeps the managed task outstanding.
    """
    if (os.name not in {"posix", "nt"} or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or os.environ.get("NETCONSOLE_COLLECTION_MODE", "").strip().casefold() != "disabled"):
        raise ValueError("explicit isolated TEST with legacy collection disabled required")
    if (type(plan) is not MultiSourceCapturePlan or type(engine) is not CollectionEngine
            or not isinstance(stop, Event) or type(timeout_s) not in (int, float) or not 0 < timeout_s <= 10
            or (pressure is not None and not callable(pressure)) or (observe is not None and not callable(observe))
            or (observe_sources is not None and not callable(observe_sources))):
        raise ValueError("typed finite collection plan and deadline required")
    if len(plan.lanes) > engine.limits.concurrent or any(
        len(lane.selectors) > engine.limits.max_steps for lane in plan.lanes
    ):
        raise ValueError("plan exceeds the existing collection engine budget")

    def empty(issue: CollectionIssue) -> MultiSourceCaptureResult:
        progress = CollectionProgress(last_issue=issue)
        return MultiSourceCaptureResult(
            progress, tuple(SourceCaptureOutcome(lane.name, lane.stream, progress) for lane in plan.lanes),
        )

    if not plan._admission.acquire(blocking=False):
        return empty(CollectionIssue.BUSY)
    try:
        if stop.is_set():
            return empty(CollectionIssue.CANCELLED)
        deadline = monotonic() + timeout_s
        results: dict[str, CollectionProgress] = {}
        lock = Lock()

        def update(name: str, progress: CollectionProgress) -> None:
            with lock:
                results[name] = progress
                if observe is None and observe_sources is None:
                    return
                # Only observed lanes appear; a lane that has not emitted a
                # measured update is not replaced with invented zero counters.
                sources = tuple(SourceCaptureOutcome(lane.name, lane.stream, results[lane.name])
                                for lane in plan.lanes if lane.name in results)
                total = _combine(tuple(source.progress for source in sources))
                for notify, snapshot in ((observe, total), (observe_sources, MultiSourceCaptureResult(total, sources))):
                    if notify is not None:
                        try:
                            notify(snapshot)
                        except Exception:
                            # Display telemetry must not interrupt durability.
                            pass

        def worker(lane: CaptureLane, _job_stop: Event) -> None:
            try:
                outcome = _run_lane(
                    lane, engine=engine, stop=stop, deadline=deadline,
                    pressure=pressure, observe=lambda progress: update(lane.name, progress),
                )
            except BaseException:
                # Preserve last measured counters and expose an explicit failed lane.
                with lock:
                    partial = results.get(lane.name, CollectionProgress())
                outcome = replace(partial, failed=partial.failed + 1, last_issue=CollectionIssue.RECEIVE_FAILED)
            update(lane.name, outcome)

        scheduler = engine.create_scheduler(max_queue=len(plan.lanes), resource_probe=pressure)
        futures: list[tuple[CaptureLane, Future[object]]] = []
        try:
            for index, lane in enumerate(plan.lanes):
                if stop.is_set():
                    issue = CollectionIssue.CANCELLED
                else:
                    try:
                        admission, future = scheduler.submit(
                            f"{plan.authority_site}:{lane.name}", str(lane.stream.source_id),
                            lambda job_stop, lane=lane: worker(lane, job_stop),
                            estimated_raw_bytes=engine.limits.max_response_bytes,
                        )
                    except (RuntimeError, OSError):
                        issue = CollectionIssue.BUSY
                    else:
                        if admission == ScheduleAdmission.ACCEPTED and future is not None:
                            futures.append((lane, future))
                            continue
                        issue = {
                            ScheduleAdmission.RESOURCE_HOLD: CollectionIssue.RESOURCE_HOLD,
                            ScheduleAdmission.RESOURCE_STOP: CollectionIssue.RESOURCE_STOP,
                        }.get(admission, CollectionIssue.BUSY)
                # Earlier admitted workers may already have received and
                # persisted observations. Expose only non-admitted lanes as
                # blocked; never replace their predecessors' measured results.
                for unadmitted in plan.lanes[index:]:
                    update(unadmitted.name, CollectionProgress(last_issue=issue))
                break
            for lane, future in futures:
                try:
                    future.result()
                except CancelledError:
                    with lock:
                        partial = results.get(lane.name, CollectionProgress())
                    update(lane.name, replace(partial, last_issue=CollectionIssue.CANCELLED))
                except (RuntimeError, OSError):
                    with lock:
                        partial = results.get(lane.name, CollectionProgress())
                    update(lane.name, replace(partial, failed=partial.failed + 1,
                                              last_issue=CollectionIssue.RECEIVE_FAILED))
        finally:
            # Drain every previously accepted job even if a later submit fails.
            scheduler.shutdown()
        sources = tuple(SourceCaptureOutcome(lane.name, lane.stream, results[lane.name]) for lane in plan.lanes)
        return MultiSourceCaptureResult(_combine(tuple(source.progress for source in sources)), sources)
    finally:
        plan._admission.release()
