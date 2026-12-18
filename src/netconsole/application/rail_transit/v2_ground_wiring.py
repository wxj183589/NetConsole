"""Site-pinned composition for finite V2 Ground product tasks."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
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
    StreamKey,
    VerifiedReplay,
)
from netconsole.core.v2_identity_contract import _uuid
from netconsole.models.api.ground_unattended import (
    GroundActionResponseDTO,
    GroundMeasuredModeResponseDTO,
    GroundModeProgressDTO,
)
from netconsole.services.v2_h3c_optical_replay import H3COpticalReplay
from netconsole.services.ground_unattended.application_service import GroundUnattendedError, GroundV2ModePorts


@dataclass(frozen=True, slots=True)
class CapturePorts:
    stream: StreamKey
    selectors: tuple[str, ...]
    read: Callable[[str, float, Event], Capture]
    confirm: Callable[[Received], DurableReceipt]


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

    def __post_init__(self) -> None:
        _uuid(self.authority_site)
        if (type(self.legacy_site) is not str or not self.legacy_site
                or len(self.legacy_site) > 96 or not self.legacy_site.isascii()
                or not all(ch.isalnum() or ch in "_-" for ch in self.legacy_site)):
            raise ValueError("a single exact product site must be enrolled")
        if type(self.engine) is not CollectionEngine:
            raise ValueError("bounded collection engine required")
        if self.optical_replay is not None and (
            type(self.optical_replay) is not H3COpticalReplay
            or self.replay is not None
            or self.optical_replay.scope != (self.legacy_site, self.authority_site)
        ):
            raise ValueError("optical replay must be the only replay capability and match the two site pins")
        if not (self.optical_replay or any(callable(x) for x in (self.capture, self.replay))):
            raise ValueError("explicit Ground capabilities required")

    def ports(self, site_name: str) -> GroundV2ModePorts | None:
        if site_name != self.legacy_site:
            return None
        return GroundV2ModePorts(
            collect_only=self._capture if self.capture is not None else None,
            offline_replay=self._replay if self.replay is not None or self.optical_replay is not None else None,
        )

    def _require_scope(self, site: str, stream: StreamKey) -> None:
        if site != self.legacy_site or type(stream) is not StreamKey or stream.site_id != self.authority_site:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 任务绑定与当前局点不符", status_code=409)

    def _capture(self, site: str) -> GroundActionResponseDTO:
        if site != self.legacy_site or self.capture is None:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 采集任务绑定不可用", status_code=409)
        opts = self.capture()
        if type(opts) is not CapturePorts:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 采集通道错误", status_code=409)
        self._require_scope(site, opts.stream)
        return _dto(self.engine.execute(
            CollectionMode.COLLECT_ONLY, stream=opts.stream, stop=Event(), timeout_s=5,
            selectors=opts.selectors, acquire=opts.read, persist=opts.confirm,
        ), CollectionMode.COLLECT_ONLY)

    def _replay(self, site: str) -> GroundActionResponseDTO:
        if site != self.legacy_site:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 回放任务绑定不可用", status_code=409)
        if self.optical_replay is not None:
            # Existing Ground action can expose the explicitly scoped, completed
            # offline job without any use of its live acquisition configuration.
            try:
                accepted, worker = self.optical_replay.run(record_failure=lambda _ticket, _issue: None)
            except (ValueError, OSError, TimeoutError) as exc:
                raise GroundUnattendedError(
                    "GROUND_V2_OPTICAL_UNAVAILABLE", "未能验证已保存的光功率响应", status_code=409
                ) from exc
            return _dto(CollectionProgress(
                received=accepted.received, persisted=accepted.persisted,
                parsed=worker.parsed, projected=worker.projected,
                failed=accepted.failed + worker.failures, replayed=worker.duplicates,
                last_issue=accepted.last_issue or (CollectionIssue.PROJECT_FAILED if worker.failures else None),
            ), CollectionMode.OFFLINE_REPLAY)
        if self.replay is None:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 回放任务绑定不可用", status_code=409)
        opts = self.replay()
        if type(opts) is not ReplayPorts:
            raise GroundUnattendedError("GROUND_V2_SCOPE", "V2 回放通道错误", status_code=409)
        self._require_scope(site, opts.stream)
        return _dto(self.engine.execute(
            CollectionMode.OFFLINE_REPLAY, stream=opts.stream, stop=Event(), timeout_s=5,
            replay=opts.load(), parse=opts.parse, project=opts.project,
        ), CollectionMode.OFFLINE_REPLAY)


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
