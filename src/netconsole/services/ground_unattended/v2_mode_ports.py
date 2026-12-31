"""Site-bound V2 Ground lifecycle ports shared by runtime compositions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.models.api.ground_unattended import (
    GroundActionResponseDTO,
    GroundModeResourceDTO,
    GroundModeRunStatusDTO,
    GroundReplayPreflightDTO,
    GroundReplaySource,
)
from netconsole.services.ground_unattended.history_v2_heartbeat import HeartbeatHistoryReader
from netconsole.services.ground_unattended.history_v2_quick_ping import QuickPingHistoryReader
from netconsole.services.v2_syslog_history_replay import PublishedSyslogEvent


@dataclass(frozen=True, slots=True)
class GroundV2ModePorts:
    """Site-bound finite task entries; the replay port has no capture capability."""

    collect_only: Callable[[str], GroundActionResponseDTO] | None = None
    offline_replay: Callable[[str], GroundActionResponseDTO] | None = None
    offline_replay_source: Callable[[str, GroundReplaySource], GroundActionResponseDTO] | None = None
    replay_sources: tuple[GroundReplaySource, ...] = ()
    replay_scope_valid: Callable[[], bool] | None = None
    replay_preflight: Callable[[str, GroundReplaySource], GroundReplayPreflightDTO] | None = None
    status: Callable[[str, CollectionMode, str], GroundModeRunStatusDTO] | None = None
    stop: Callable[[str, CollectionMode, str], GroundModeRunStatusDTO] | None = None
    terminal_status: Callable[[str, CollectionMode, str], GroundModeRunStatusDTO] | None = None
    terminal_status_mode: CollectionMode | None = None
    resources: Callable[[str], GroundModeResourceDTO] | None = None
    isolated_standard: Callable[[str], GroundActionResponseDTO] | None = None
    syslog_history: Callable[[], PublishedSyslogEvent] | None = None
    quick_ping_history: QuickPingHistoryReader | None = None
    heartbeat_history: HeartbeatHistoryReader | None = None
