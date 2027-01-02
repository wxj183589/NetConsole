"""Site-pinned composition for finite V2 Ground product tasks."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from hashlib import sha256
import os
from pathlib import Path
from threading import Event, Lock

from netconsole.application.rail_transit.v2_multi_source_capture import (
    MultiSourceCapturePlan, MultiSourceCaptureResult, bind_segment_acquisition, bind_segment_confirmation,
    execute_capture_plan,
)
from netconsole.core.v2_collection_engine import (
    Capture,
    CollectionEngine,
    CollectionIssue,
    CollectionMode,
    CollectionProgress,
    DurableReceipt,
    Limits,
    ObservationKey,
    Received,
    SegmentState,
    SourceCaptureProgress,
    StreamKey,
    TransferState,
    VerifiedReplay,
    check_pressure,
)
from netconsole.core.v2_collection_resources import Pressure, ResourceBudget, decide_pressure
from netconsole.core.v2_identity_contract import _token, _uuid
from netconsole.core.v2_projection_dispatch import ProjectionDispatcher, Ticket
from netconsole.models.api.ground_unattended import (
    GroundReplayPreflightDTO, GroundReplaySource, GroundActionResponseDTO, GroundMeasuredModeResponseDTO, GroundModeProgressDTO, GroundModeResourceDTO,
)
from netconsole.repositories.v2_shadow import Shadow
from netconsole.services.ground_unattended.errors import GroundUnattendedError
from netconsole.services.ground_unattended.history_v2_heartbeat import HeartbeatHistoryReader
from netconsole.services.ground_unattended.history_v2_quick_ping import QuickPingBatchReader, QuickPingHistoryReader
from netconsole.services.ground_unattended.v2_mode_ports import GroundV2ModePorts
from netconsole.services.v2_collection_resource_probe import IsolatedResourceProbe
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.services.v2_h3c_optical_replay import H3COpticalReplay
from netconsole.services.v2_syslog_history_replay import SyslogHistoryReplay, SyslogReplayPin
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_sealed_transfer import SealedTransferPin, export_sealed_transfer


@dataclass(frozen=True, slots=True)
class CapturePorts:
    stream: StreamKey
    selectors: tuple[str, ...]
    read: Callable[[str, float, Event], Capture | Received]
    confirm: Callable[[Received], DurableReceipt]
    segment: FileReceiptSink | None = None
    transfer_destination: Path | None = None
    # Only a trusted, registered adapter owns this bounded stop/drain callback.
    close_source: Callable[[], None] | None = None


@dataclass(frozen=True, slots=True)
class ReplayPorts:
    stream: StreamKey
    load: Callable[[], Iterable[VerifiedReplay]]
    parse: Callable[[Received], object]
    project: Callable[[ObservationKey, object], None] | None
    project_batch: Callable[[tuple[tuple[ObservationKey, object], ...]], int] | None = None
    preflight: Callable[[], GroundReplayPreflightDTO] | None = None


@dataclass(frozen=True, slots=True)
class StandardPorts:
    """Finite synthetic source data, not a physical command or source callback."""

    sink: FileReceiptSink
    fixtures: tuple[tuple[str, Capture], ...]
    parser_id: str
    version: str
    parse: Callable[[Received], object]
    completed: Callable[[Ticket], bool]
    project: Callable[[Ticket, object], None]
    record_failure: Callable[[Ticket, str], None]

    def __post_init__(self) -> None:
        if type(self.sink) is not FileReceiptSink or type(self.fixtures) is not tuple or not 1 <= len(self.fixtures) <= 16:
            raise ValueError("STANDARD preview requires a finite scoped TEST fixture")
        _token(self.parser_id)
        _token(self.version)
        seen = set()
        for pair in self.fixtures:
            if type(pair) is not tuple or len(pair) != 2:
                raise ValueError("invalid STANDARD fixture record")
            selector, sample = pair
            _token(selector)
            if type(sample) is not Capture or len(sample.payload) > 256 * 1024 or selector in seen:
                raise ValueError("oversized fixture bytes or repeated fixture selector")
            seen.add(selector)
        if len({sample.role for _, sample in self.fixtures}) != 1:
            raise ValueError("one explicit address role per synthetic STANDARD stream")
        if not all(map(callable, (self.parse, self.completed, self.project, self.record_failure))):
            raise ValueError("explicit separate parser, ledger, projector and failure ports required")


@dataclass(slots=True)
class _StandardState:
    lock: Lock = field(default_factory=Lock)
    closing: Event = field(default_factory=Event)
    outstanding: ProjectionDispatcher | None = None


@dataclass(frozen=True, slots=True)
class GroundV2Wiring:
    """Only internal startup can inject ports; HTTP exposes no input paths or targets.

    The finite connection and replay capabilities are separate, so offline
    execution cannot call the live callback even if both are configured.
    """

    legacy_site: str
    authority_site: str
    engine: CollectionEngine
    # Factories run/recover only an explicitly enrolled local TEST job.
    capture: Callable[[], CapturePorts] | None = None
    capture_plan: Callable[[], MultiSourceCapturePlan] | None = None
    replay: Callable[[], ReplayPorts] | None = None
    optical_replay: H3COpticalReplay | None = None
    syslog_replay: SyslogHistoryReplay | None = None
    runs: GroundRunRegistry | None = None
    resource_probe: IsolatedResourceProbe | None = None
    budget: ResourceBudget = ResourceBudget()
    standard: Callable[[], StandardPorts] | None = None
    quick_ping_history: QuickPingHistoryReader | None = None
    heartbeat_history: HeartbeatHistoryReader | None = None
    heartbeat_history_guard: Callable[[], bool] | None = None
    dual_replay_root: Path | None = None
    _dual_replay_busy: tuple[Lock, Lock] = field(default_factory=lambda: (Lock(), Lock()), init=False,
                                                repr=False, compare=False)
    _standard_state: _StandardState = field(default_factory=_StandardState, init=False, repr=False, compare=False)
    _capture_source_unconfirmed: Event = field(default_factory=Event, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        _uuid(self.authority_site)
        if (type(self.legacy_site) is not str or not self.legacy_site
                or len(self.legacy_site) > 96 or not self.legacy_site.isascii()
                or not all(ch.isalnum() or ch in "_-" for ch in self.legacy_site)):
            raise ValueError("a single exact product site must be enrolled")
        if type(self.engine) is not CollectionEngine:
            raise ValueError("bounded collection engine required")
        if self.runs is not None and type(self.runs) is not GroundRunRegistry:
            raise ValueError("isolated Ground run registry required")
        if (self.resource_probe is not None and type(self.resource_probe) is not IsolatedResourceProbe
                or type(self.budget) is not ResourceBudget):
            raise ValueError("isolated resource sampler and budget required")
        for enrolled, expected in ((self.optical_replay, H3COpticalReplay), (self.syslog_replay, SyslogHistoryReplay)):
            if enrolled is not None and (
                type(enrolled) is not expected or enrolled.scope != (self.legacy_site, self.authority_site)
            ):
                raise ValueError("native replay must match the two independent site pins")
        if self.heartbeat_history is not None or self.heartbeat_history_guard is not None:
            if (not callable(self.heartbeat_history) or not callable(self.heartbeat_history_guard)
                    or not self.heartbeat_history_guard() or not callable(self.replay)
                    or any(port is not None for port in (self.quick_ping_history, self.syslog_replay, self.optical_replay,
                                                         self.capture, self.capture_plan, self.runs, self.standard,
                                                         self.dual_replay_root))):
                raise ValueError("Heartbeat History must be a separate, active offline binding")
        if self.dual_replay_root is not None:
            if not self.dual_replay_root.is_absolute() or not self._dual_run_matches():
                raise ValueError("dual replay must be bound to its active TEST receiver run")
            if (not callable(self.replay) or self.syslog_replay is None
                    or type(self.quick_ping_history) is not QuickPingBatchReader
                    or any(port is not None for port in (self.optical_replay, self.capture, self.capture_plan,
                                                         self.runs, self.standard))):
                raise ValueError("dual replay requires exactly the two independent offline capabilities")
        elif sum(port is not None for port in (self.replay, self.optical_replay, self.syslog_replay)) > 1:
            raise ValueError("choose one trusted replay capability for this product process")
        if self.capture_plan is not None and (not callable(self.capture_plan) or self.capture is not None):
            raise ValueError("choose one registered single-source or multi-source capture")
        if not (self.optical_replay or self.syslog_replay or any(
            callable(x) for x in (self.capture, self.capture_plan, self.replay, self.standard)
        )):
            raise ValueError("explicit Ground capabilities required")

    @classmethod
    def for_received_syslog(
        cls, *, site_alias: str, shadow: Shadow, staged: Path, archive_pin: SealedTransferPin, origin: SyslogReplayPin,
    ) -> GroundV2Wiring:
        """Trusted TEST startup only; receiver can replay/read History but cannot collect."""
        from netconsole.application.rail_transit.v2_syslog_transfer import adopt_syslog_transfer

        target = adopt_syslog_transfer(staged, site_alias=site_alias, shadow=shadow, archive_pin=archive_pin, origin=origin)
        return cls(site_alias, shadow.site, CollectionEngine(), syslog_replay=target)

    @classmethod
    def for_received_quick_ping(cls, *, site_alias, shadow, staged, archive_pin, origin, witness, expected_witness_sha256):
        """Trusted startup only: one captured native output, no acquisition or production routing."""
        from netconsole.application.rail_transit.v2_quick_ping_history import quick_ping_history_ports

        ports, read = quick_ping_history_ports(site_alias=site_alias, shadow=shadow, staged=staged, archive_pin=archive_pin,
                                         origin=origin, witness=witness, expected_witness_sha256=expected_witness_sha256)
        return cls(site_alias, shadow.site, CollectionEngine(), replay=lambda: ports, quick_ping_history=read)

    @classmethod
    def for_received_quick_ping_batch(cls, *, site_alias, shadow, staged, archive_pin, handoffs):
        """Trusted isolated startup, not a client-supplied import capability."""
        from netconsole.application.rail_transit.v2_quick_ping_batch_history import quick_ping_batch_history_ports

        ports, read = quick_ping_batch_history_ports(site_alias, shadow, staged, archive_pin, handoffs)
        return cls(site_alias, shadow.site, CollectionEngine(Limits(max_steps=len(handoffs))),
                   replay=lambda: ports, quick_ping_history=read)

    @classmethod
    def for_received_heartbeat(cls, *, site_alias, shadow, staged, enrolled, expected, witnesses):
        """Trusted TEST registration; not a third lane in the F10 two-source process."""
        from netconsole.application.rail_transit.v2_heartbeat_history import heartbeat_history_ports

        ports, read, guard = heartbeat_history_ports(
            shadow=shadow, staged=staged, site_alias=site_alias, enrolled=enrolled, expected=expected, witnesses=witnesses,
        )
        return cls(site_alias, shadow.site, CollectionEngine(Limits(max_steps=len(witnesses))),
                   replay=lambda: ports, heartbeat_history=read, heartbeat_history_guard=guard)

    @classmethod
    def for_managed_heartbeat(cls, *, site_alias, shadow, enrolled, expected, witnesses):
        """Reopen enrolled Raw custody and original witness pins with no staging file."""
        from netconsole.application.rail_transit.v2_heartbeat_history import managed_heartbeat_history_ports

        ports, read, guard = managed_heartbeat_history_ports(
            shadow=shadow, site_alias=site_alias, enrolled=enrolled,
            expected=expected, witnesses=witnesses,
        )
        return cls(site_alias, shadow.site, CollectionEngine(Limits(max_steps=len(witnesses))),
                   replay=lambda: ports, heartbeat_history=read, heartbeat_history_guard=guard)

    @classmethod
    def for_received_quick_ping_and_syslog(
        cls, *, site_alias, shadow, ping_staged, ping_archive_pin, ping_handoffs,
        syslog_staged, syslog_archive_pin, syslog_origin,
    ):
        """Same TEST receiver and authority, two separately pinned source-specific replays."""
        from netconsole.application.rail_transit.v2_quick_ping_batch_history import quick_ping_batch_history_ports
        from netconsole.application.rail_transit.v2_syslog_transfer import adopt_syslog_transfer

        if (type(ping_archive_pin) is not SealedTransferPin or type(syslog_archive_pin) is not SealedTransferPin
                or ping_staged == syslog_staged or ping_staged.parent != syslog_staged.parent
                or ping_archive_pin.stream.site_id != syslog_archive_pin.stream.site_id
                or ping_archive_pin.stream.source_id == syslog_archive_pin.stream.source_id):
            raise ValueError("two independently pinned inputs in one receiver and one site required")
        ports, read = quick_ping_batch_history_ports(site_alias, shadow, ping_staged, ping_archive_pin, ping_handoffs)
        syslog = adopt_syslog_transfer(syslog_staged, site_alias=site_alias, shadow=shadow,
                                      archive_pin=syslog_archive_pin, origin=syslog_origin)
        return cls(site_alias, shadow.site, CollectionEngine(Limits(max_steps=len(ping_handoffs))),
                   replay=lambda: ports, quick_ping_history=read, syslog_replay=syslog, dual_replay_root=Path(os.environ["NETCONSOLE_DATA_ROOT"]))

    def _dual_run_matches(self) -> bool:
        return (self.dual_replay_root is not None
                and os.environ.get("NETCONSOLE_DATA_ROOT") == str(self.dual_replay_root)
                and os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") == "0")

    def ports(self, site_name: str) -> GroundV2ModePorts | None:
        if site_name != self.legacy_site:
            return None
        return GroundV2ModePorts(
            collect_only=self._capture if self.capture is not None or self.capture_plan is not None else None,
            offline_replay=self._replay if (
                self.dual_replay_root is None and any((self.replay, self.optical_replay, self.syslog_replay))
            ) else None,
            offline_replay_source=self._replay_source if self.dual_replay_root is not None else None,
            replay_sources=("quick_ping", "syslog") if self.dual_replay_root is not None else (),
            replay_scope_valid=self._dual_run_matches if self.dual_replay_root is not None else self.heartbeat_history_guard,
            replay_preflight=self._replay_preflight if self.dual_replay_root is not None else None,
            status=self.runs.status if self.runs is not None else None,
            stop=self.runs.stop if self.runs is not None else None,
            resources=self._resources if self.resource_probe is not None else None,
            isolated_standard=self._standard if callable(self.standard) else None,
            quick_ping_history=self.quick_ping_history,
            heartbeat_history=self.heartbeat_history,
            syslog_history=self.syslog_replay.read_published if self.syslog_replay is not None else None,
        )

    def close(self) -> None:
        state = self._standard_state
        state.closing.set()
        pending_standard = True
        if state.lock.acquire(timeout=0.5):
            try:
                worker = state.outstanding
                pending_standard = worker is not None and not worker.stop(0.5)
            finally:
                state.lock.release()
        pending_managed = self.runs is not None and not self.runs.close()
        if pending_standard or pending_managed:
            raise TimeoutError("Ground V2 cooperative stop still pending")
        if self._capture_source_unconfirmed.is_set():
            raise RuntimeError("Ground V2 capture source drain is unconfirmed")

    def _resources(self, site: str) -> GroundModeResourceDTO:
        if site != self.legacy_site or self.resource_probe is None:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "资源探针未绑定此局点", status_code=409)
        sample = self.resource_probe.sample()
        return GroundModeResourceDTO.from_sample(site, sample, pressure=decide_pressure(sample, self.budget))

    def _pressure(self) -> Pressure:
        return decide_pressure(self.resource_probe.sample(), self.budget)

    def _start(self, site: str, mode: CollectionMode,
               work: Callable[[Event, Callable[[CollectionProgress], None] | None], CollectionProgress],
               ) -> GroundActionResponseDTO:
        if site != self.legacy_site:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 任务绑定与当前局点不符", status_code=409)
        if self._standard_state.closing.is_set():
            return _dto(CollectionProgress(last_issue=CollectionIssue.CANCELLED), mode)
        if self.runs is not None:
            return self.runs.submit_observed(site, mode, work)
        # A request may cancel itself; its token must not close the owner.
        return _dto(work(Event(), None), mode)

    def _require_scope(self, site: str, stream: StreamKey) -> None:
        if site != self.legacy_site or type(stream) is not StreamKey or stream.site_id != self.authority_site:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 任务绑定与当前局点不符", status_code=409)

    def _standard(self, site: str) -> GroundActionResponseDTO:
        if site != self.legacy_site or not callable(self.standard):
            raise GroundUnattendedError("GROUND_V2_SCOPE", "隔离 STANDARD 样本未绑定此局点", status_code=409)
        state = self._standard_state
        if not state.lock.acquire(blocking=False):
            return _dto(CollectionProgress(last_issue=CollectionIssue.BUSY), CollectionMode.STANDARD)
        try:
            if state.closing.is_set():
                return _dto(CollectionProgress(last_issue=CollectionIssue.CANCELLED), CollectionMode.STANDARD)
            if state.outstanding is not None:
                if not state.outstanding.stop():
                    return _dto(CollectionProgress(last_issue=CollectionIssue.BUSY), CollectionMode.STANDARD)
                state.outstanding = None
            opts = self.standard()
            if type(opts) is not StandardPorts:
                raise GroundUnattendedError("GROUND_V2_SCOPE", "隔离 STANDARD 样本配置无效", status_code=409)
            self._require_scope(site, opts.sink.stream)
            max_bytes = min(256 * 1024, self.engine.limits.max_response_bytes)
            if len(opts.fixtures) > self.engine.limits.max_steps or any(
                len(sample.payload) > max_bytes for _, sample in opts.fixtures
            ):
                return _dto(CollectionProgress(last_issue=CollectionIssue.RAW_LIMIT, failed=1), CollectionMode.STANDARD)
            try:
                opts.sink.register_source_descriptor({
                    "source_profile": "ground_isolated_standard_synthetic_v1",
                    "fixtures": [
                        [selector, sample.format.value, len(sample.payload), sha256(sample.payload).hexdigest()]
                        for selector, sample in opts.fixtures
                    ],
                    "address_role": opts.fixtures[0][1].role.value,
                    "synthetic": True, "parser": opts.parser_id, "version": opts.version,
                })
            except (OSError, ValueError) as exc:
                raise GroundUnattendedError("GROUND_V2_SCOPE", "隔离 STANDARD 样本无法登记", status_code=409) from exc
            fixtures = dict(opts.fixtures)
            worker = ProjectionDispatcher(
                parser=opts.parser_id, version=opts.version, capacity=len(fixtures), max_bytes=max_bytes,
                load=lambda ticket: opts.sink.replay(ticket.observation).received,
                completed=opts.completed, parse=opts.parse, project=opts.project, record_failure=opts.record_failure,
            )
            state.outstanding = worker
            try:
                accepted = self.engine.execute(
                    CollectionMode.STANDARD, stream=opts.sink.stream, stop=state.closing, timeout_s=5,
                    selectors=tuple(fixtures), acquire=lambda selector, _remaining, _stop: fixtures[selector],
                    persist=opts.sink.commit, dispatch=worker.submit,
                    pressure=self._pressure if self.resource_probe is not None else None,
                )
            finally:
                finished = worker.stop(5)
                if finished:
                    state.outstanding = None
            counts = worker.stats()
            problem = accepted.last_issue
            if not finished:
                problem = CollectionIssue.DEADLINE
            elif problem is None and counts.failures:
                problem = _projection_issue(counts.last_failure)
            return _dto(replace(accepted, parsed=counts.parsed, projected=counts.projected,
                                failed=accepted.failed + counts.failures, last_issue=problem),
                        CollectionMode.STANDARD)
        finally:
            state.lock.release()

    def _require_source_drained(self) -> None:
        if self._capture_source_unconfirmed.is_set():
            raise GroundUnattendedError(
                "GROUND_V2_SOURCE_DRAIN_UNCONFIRMED", "上一次采集源未确认排空；本进程不再启动采集", status_code=409,
            )

    def _capture(self, site: str) -> GroundActionResponseDTO:
        self._require_source_drained()
        return self._start(site, CollectionMode.COLLECT_ONLY, lambda stop, observe: self._collect(site, stop, observe))

    def _collect(self, site: str, stop: Event, observe: Callable[[CollectionProgress], None] | None) -> CollectionProgress:
        self._require_source_drained()
        if self.capture_plan is not None:
            return self._collect_many(site, stop, observe)
        if site != self.legacy_site or self.capture is None:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 采集任务绑定不可用", status_code=409)
        opts = self.capture()
        if type(opts) is not CapturePorts:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 采集通道错误", status_code=409)
        if opts.close_source is not None and not callable(opts.close_source):
            raise GroundUnattendedError("GROUND_V2_SCOPE", "采集源未提供有效排空回调", status_code=409)
        try:
            if opts.close_source is not None and self.runs is None:
                raise GroundUnattendedError("GROUND_V2_SCOPE", "采集源的排空必须由受管任务确认", status_code=409)
            self._require_scope(site, opts.stream)
            if opts.segment is not None and (type(opts.segment) is not FileReceiptSink or opts.segment.stream != opts.stream):
                raise GroundUnattendedError("GROUND_V2_SCOPE", "原始数据封段与采集作用域不符", status_code=409)
            if opts.transfer_destination is not None and (
                opts.segment is None or not isinstance(opts.transfer_destination, Path)
            ):
                raise GroundUnattendedError("GROUND_V2_SCOPE", "导出必须使用本地登记的封段和目标", status_code=409)
            outcome = self.engine.execute(
                CollectionMode.COLLECT_ONLY, stream=opts.stream, stop=stop, timeout_s=5,
                selectors=opts.selectors, acquire=bind_segment_acquisition(opts.read, opts.segment),
                persist=bind_segment_confirmation(opts.confirm, opts.segment),
                pressure=self._pressure if self.resource_probe is not None else None, observe=observe,
            )
        finally:
            if opts.close_source is not None:
                try:
                    opts.close_source()
                except Exception:
                    self._capture_source_unconfirmed.set()
        if self._capture_source_unconfirmed.is_set():
            issue = outcome.last_issue
            return replace(
                outcome, failed=outcome.failed + 1,
                last_issue=CollectionIssue.SOURCE_DRAIN_UNCONFIRMED
                if issue is None or issue is CollectionIssue.CANCELLED else issue,
                raw_segment_state=SegmentState.NOT_SEALED if opts.segment is not None else None,
                raw_transfer_state=TransferState.NOT_EXPORTED if opts.transfer_destination is not None else None,
            )
        if opts.segment is None:
            return outcome
        if opts.transfer_destination is not None:
            outcome = replace(outcome, raw_transfer_state=TransferState.NOT_EXPORTED)
        if outcome.last_issue is CollectionIssue.CAPTURE_GENERATION_UNAVAILABLE:
            return outcome
        if not outcome.persisted or outcome.received != outcome.persisted:
            return replace(outcome, raw_segment_state=SegmentState.NOT_SEALED)
        try:
            opts.segment.seal(first_sequence=1, confirmed_count=outcome.persisted)
        except (OSError, RuntimeError, ValueError):
            return replace(outcome, raw_segment_state=SegmentState.SEAL_FAILED,
                           last_issue=CollectionIssue.SEAL_FAILED, failed=outcome.failed + 1)
        complete = outcome.persisted == len(opts.selectors) and not outcome.failed and outcome.last_issue is None
        outcome = replace(outcome, raw_segment_state=SegmentState.SEALED if complete else SegmentState.SEALED_PARTIAL)
        if not complete or opts.transfer_destination is None:
            return outcome
        # Export is optional new I/O. A stop or resource warning while closing
        # must not discard a confirmed seal or start a fresh copy afterward.
        if stop.is_set():
            return replace(outcome, last_issue=CollectionIssue.CANCELLED)
        if self.resource_probe is not None and (issue := check_pressure(self._pressure, analysis=True)):
            return replace(outcome, last_issue=CollectionIssue.EXPORT_DEFERRED
                           if issue is CollectionIssue.ANALYSIS_DEFERRED else issue)
        try:
            export_sealed_transfer(opts.segment, opts.transfer_destination)
        except (OSError, RuntimeError, ValueError):
            # May include a post-publication directory fsync failure. Never
            # advertise absence or claim success on uncertain publication.
            return replace(outcome, raw_transfer_state=TransferState.EXPORT_UNCONFIRMED,
                           last_issue=CollectionIssue.EXPORT_UNCONFIRMED, failed=outcome.failed + 1)
        return replace(outcome, raw_transfer_state=TransferState.EXPORTED)

    def _collect_many(self, site: str, stop: Event,
                      observe: Callable[[CollectionProgress], None] | None) -> CollectionProgress:
        if site != self.legacy_site or self.capture_plan is None:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "多源计划未绑定此局点", status_code=409)
        plan = self.capture_plan()
        if type(plan) is not MultiSourceCapturePlan or plan.authority_site != self.authority_site:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "多源计划与当前权威局点不符", status_code=409)

        def measured(result: MultiSourceCaptureResult) -> CollectionProgress:
            return replace(result.progress, source_counts=tuple(
                SourceCaptureProgress(source.name, source.progress.received, source.progress.persisted,
                                      source.progress.failed, source.progress.last_issue,
                                      source.progress.raw_segment_state)
                for source in result.sources
            ))

        result = execute_capture_plan(
            plan, engine=self.engine, stop=stop, pressure=self._pressure if self.resource_probe is not None else None,
            observe_sources=(lambda snapshot: observe(measured(snapshot))) if observe is not None else None,
        )
        return measured(result)

    def _replay(self, site: str) -> GroundActionResponseDTO:
        return self._start(site, CollectionMode.OFFLINE_REPLAY, lambda stop, observe: self._play(site, stop, observe))

    def _replay_preflight(self, site: str, source: GroundReplaySource) -> GroundReplayPreflightDTO:
        if site != self.legacy_site or source not in ("quick_ping", "syslog") or not self._dual_run_matches():
            raise GroundUnattendedError("GROUND_V2_SCOPE", "未登记的离线来源预检范围", status_code=409)
        lock = self._dual_replay_busy[0 if source == "quick_ping" else 1]
        if not lock.acquire(blocking=False):
            raise GroundUnattendedError("GROUND_REPLAY_PREFLIGHT_BUSY", "该来源正在核验或重放，请稍后再查", status_code=429)
        try:
            if source == "syslog" and self.syslog_replay is not None:
                return self.syslog_replay.preflight()
            if source == "quick_ping" and self.replay is not None:
                opts = self.replay()
                self._require_scope(site, opts.stream)
                if callable(opts.preflight):
                    return opts.preflight()
            raise GroundUnattendedError("GROUND_V2_SCOPE", "该来源没有预检入口", status_code=409)
        finally:
            lock.release()

    def _replay_source(self, site: str, source: GroundReplaySource) -> GroundActionResponseDTO:
        if site != self.legacy_site or source not in ("quick_ping", "syslog") or not self._dual_run_matches():
            raise GroundUnattendedError("GROUND_V2_SCOPE", "未明确登记的离线重放来源", status_code=409)
        lock = self._dual_replay_busy[0 if source == "quick_ping" else 1]
        if not lock.acquire(blocking=False):
            return _dto(CollectionProgress(last_issue=CollectionIssue.BUSY), CollectionMode.OFFLINE_REPLAY)
        try:
            return self._start(site, CollectionMode.OFFLINE_REPLAY,
                               lambda stop, observe: self._play(site, stop, observe, source))
        finally:
            lock.release()

    def _play(self, site: str, stop: Event, observe: Callable[[CollectionProgress], None] | None,
              source: GroundReplaySource | None = None) -> CollectionProgress:
        if site != self.legacy_site:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 回放任务绑定不可用", status_code=409)
        if self.resource_probe is not None and (issue := check_pressure(self._pressure, analysis=True)):
            return CollectionProgress(last_issue=issue)
        if (self.dual_replay_root is not None and (source not in ("quick_ping", "syslog") or not self._dual_run_matches())
                or self.dual_replay_root is None and source is not None):
            raise GroundUnattendedError("GROUND_V2_SCOPE", "未明确登记的离线重放来源", status_code=409)
        native = None if source == "quick_ping" else self.optical_replay or self.syslog_replay
        if native is not None:
            # Native replay accepts only independently pinned already saved evidence.
            try:
                accepted, worker = native.run(stop=stop)
            except (ValueError, OSError) as exc:
                raise GroundUnattendedError(
                    "GROUND_V2_REPLAY_UNAVAILABLE", "未能验证已保存的原始观测", status_code=409
                ) from exc
            return CollectionProgress(
                received=accepted.received, persisted=accepted.persisted,
                parsed=worker.parsed, projected=worker.projected,
                failed=accepted.failed + worker.failures,
                last_issue=accepted.last_issue or (_projection_issue(worker.last_failure) if worker.failures else None),
            )
        if self.replay is None:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 回放任务绑定不可用", status_code=409)
        opts = self.replay()
        if type(opts) is not ReplayPorts:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 回放通道错误", status_code=409)
        self._require_scope(site, opts.stream)
        return self.engine.execute(
            CollectionMode.OFFLINE_REPLAY, stream=opts.stream, stop=stop, timeout_s=5,
            replay=opts.load(), parse=opts.parse, project=opts.project, project_batch=opts.project_batch,
            pressure=self._pressure if self.resource_probe is not None else None, observe=observe,
        )


def _projection_issue(last_failure: str | None) -> CollectionIssue:
    if last_failure and last_failure.endswith("+FAILURE_RECEIPT_FAILED"):
        return CollectionIssue.FAILURE_RECEIPT_FAILED
    return {
        "READ_FAILED": CollectionIssue.RECEIPT_READ_FAILED,
        "LEDGER_FAILED": CollectionIssue.ANALYSIS_LEDGER_FAILED,
        "PARSE_FAILED": CollectionIssue.PARSE_FAILED,
        "PROJECT_FAILED": CollectionIssue.PROJECT_FAILED,
    }.get(last_failure, CollectionIssue.PROJECT_FAILED)


def _dto(result: CollectionProgress, mode: CollectionMode) -> GroundActionResponseDTO:
    ok = not result.failed and result.last_issue is None
    names = ("读取、确认、解析、投影" if mode is CollectionMode.OFFLINE_REPLAY else "接收、持久化、解析、投影")
    summary = f"{names}：{result.received}/{result.persisted}/{result.parsed}/{result.projected}"
    if result.last_issue is not None:
        summary += f"；{result.last_issue.value}"
    return GroundMeasuredModeResponseDTO(
        mode=mode, progress=GroundModeProgressDTO.from_engine(result),
        accepted=ok, state="COMPLETED" if ok else "ERROR", message=summary,
    )
