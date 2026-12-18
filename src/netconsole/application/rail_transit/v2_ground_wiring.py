"""Site-pinned composition for finite V2 Ground product tasks."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event

from netconsole.core.v2_collection_engine import (
    Capture,
    CollectionEngine,
    CollectionIssue,
    CollectionMode,
    CollectionProgress,
    DurableReceipt,
    ObservationKey,
    Received,
    SegmentState,
    StreamKey,
    TransferState,
    VerifiedReplay,
    check_pressure,
)
from netconsole.core.v2_collection_resources import Pressure, ResourceBudget, decide_pressure
from netconsole.core.v2_identity_contract import _uuid
from netconsole.models.api.ground_unattended import (
    GroundActionResponseDTO, GroundMeasuredModeResponseDTO, GroundModeProgressDTO, GroundModeResourceDTO,
)
from netconsole.services.v2_collection_resource_probe import IsolatedResourceProbe
from netconsole.services.v2_ground_run_registry import GroundRunRegistry
from netconsole.services.v2_h3c_optical_replay import H3COpticalReplay
from netconsole.services.v2_syslog_history_replay import SyslogHistoryReplay
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_sealed_transfer import export_sealed_transfer
from netconsole.services.ground_unattended.application_service import GroundUnattendedError, GroundV2ModePorts


@dataclass(frozen=True, slots=True)
class CapturePorts:
    stream: StreamKey
    selectors: tuple[str, ...]
    read: Callable[[str, float, Event], Capture]
    confirm: Callable[[Received], DurableReceipt]
    segment: FileReceiptSink | None = None
    transfer_destination: Path | None = None


@dataclass(frozen=True, slots=True)
class ReplayPorts:
    stream: StreamKey
    load: Callable[[], Iterable[VerifiedReplay]]
    parse: Callable[[Received], object]
    project: Callable[[ObservationKey, object], None]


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
    replay: Callable[[], ReplayPorts] | None = None
    optical_replay: H3COpticalReplay | None = None
    syslog_replay: SyslogHistoryReplay | None = None
    runs: GroundRunRegistry | None = None
    resource_probe: IsolatedResourceProbe | None = None
    budget: ResourceBudget = ResourceBudget()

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
        if sum(port is not None for port in (self.replay, self.optical_replay, self.syslog_replay)) > 1:
            raise ValueError("choose one trusted replay capability for this product process")
        if not (self.optical_replay or self.syslog_replay or any(callable(x) for x in (self.capture, self.replay))):
            raise ValueError("explicit Ground capabilities required")

    def ports(self, site_name: str) -> GroundV2ModePorts | None:
        if site_name != self.legacy_site:
            return None
        return GroundV2ModePorts(
            collect_only=self._capture if self.capture is not None else None,
            offline_replay=self._replay if any((self.replay, self.optical_replay, self.syslog_replay)) else None,
            status=self.runs.status if self.runs is not None else None,
            stop=self.runs.stop if self.runs is not None else None,
            resources=self._resources if self.resource_probe is not None else None,
        )

    def close(self) -> None:
        if self.runs is not None:
            if not self.runs.close():
                raise TimeoutError("Ground V2 cooperative stop still pending")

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
        if self.runs is not None:
            return self.runs.submit_observed(site, mode, work)
        return _dto(work(Event(), None), mode)

    def _require_scope(self, site: str, stream: StreamKey) -> None:
        if site != self.legacy_site or type(stream) is not StreamKey or stream.site_id != self.authority_site:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 任务绑定与当前局点不符", status_code=409)

    def _capture(self, site: str) -> GroundActionResponseDTO:
        return self._start(site, CollectionMode.COLLECT_ONLY, lambda stop, observe: self._collect(site, stop, observe))

    def _collect(self, site: str, stop: Event, observe: Callable[[CollectionProgress], None] | None) -> CollectionProgress:
        if site != self.legacy_site or self.capture is None:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 采集任务绑定不可用", status_code=409)
        opts = self.capture()
        if type(opts) is not CapturePorts:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 采集通道错误", status_code=409)
        self._require_scope(site, opts.stream)
        if opts.segment is not None and (type(opts.segment) is not FileReceiptSink or opts.segment.stream != opts.stream):
            raise GroundUnattendedError("GROUND_V2_SCOPE", "原始数据封段与采集作用域不符", status_code=409)
        if opts.transfer_destination is not None and (
            opts.segment is None or not isinstance(opts.transfer_destination, Path)
        ):
            raise GroundUnattendedError("GROUND_V2_SCOPE", "导出必须使用本地登记的封段和目标", status_code=409)
        outcome = self.engine.execute(
            CollectionMode.COLLECT_ONLY, stream=opts.stream, stop=stop, timeout_s=5,
            selectors=opts.selectors, acquire=opts.read, persist=opts.confirm,
            pressure=self._pressure if self.resource_probe is not None else None, observe=observe,
        )
        if opts.segment is None:
            return outcome
        if opts.transfer_destination is not None:
            outcome = replace(outcome, raw_transfer_state=TransferState.NOT_EXPORTED)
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
        try:
            export_sealed_transfer(opts.segment, opts.transfer_destination)
        except (OSError, RuntimeError, ValueError):
            # May include a post-publication directory fsync failure. Never
            # advertise absence or claim success on uncertain publication.
            return replace(outcome, raw_transfer_state=TransferState.EXPORT_UNCONFIRMED,
                           last_issue=CollectionIssue.EXPORT_UNCONFIRMED, failed=outcome.failed + 1)
        return replace(outcome, raw_transfer_state=TransferState.EXPORTED)

    def _replay(self, site: str) -> GroundActionResponseDTO:
        return self._start(site, CollectionMode.OFFLINE_REPLAY, lambda stop, observe: self._play(site, stop, observe))

    def _play(self, site: str, stop: Event, observe: Callable[[CollectionProgress], None] | None) -> CollectionProgress:
        if site != self.legacy_site:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 回放任务绑定不可用", status_code=409)
        if self.resource_probe is not None and (issue := check_pressure(self._pressure, analysis=True)):
            return CollectionProgress(last_issue=issue)
        native = self.optical_replay or self.syslog_replay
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
                last_issue=accepted.last_issue or (CollectionIssue(worker.last_failure)
                                                   if worker.last_failure in {"PARSE_FAILED", "PROJECT_FAILED"}
                                                   else CollectionIssue.PROJECT_FAILED if worker.failures else None),
            )
        if self.replay is None:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 回放任务绑定不可用", status_code=409)
        opts = self.replay()
        if type(opts) is not ReplayPorts:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 回放通道错误", status_code=409)
        self._require_scope(site, opts.stream)
        return self.engine.execute(
            CollectionMode.OFFLINE_REPLAY, stream=opts.stream, stop=stop, timeout_s=5,
            replay=opts.load(), parse=opts.parse, project=opts.project,
            pressure=self._pressure if self.resource_probe is not None else None, observe=observe,
        )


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
