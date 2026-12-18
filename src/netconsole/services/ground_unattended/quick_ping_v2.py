"""Opt-in adapter for actual Quick Ping child output, not ICMP wire frames."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4, uuid5

from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT
from netconsole.core.v2_collection_engine import (
    Capture, CollectionEngine, CollectionMode, DurableReceipt, Limits, Received,
)
from netconsole.core.v2_identity_contract import CaptureFormat, StreamKey, TargetRole, _uuid
from netconsole.services.v2_raw_response_store import _guard_workspace


@dataclass(frozen=True, slots=True)
class QuickPingOutputScope:
    site_alias: str
    run_id: str
    mr_id: str
    target_ip: str
    address_role: str


def quick_ping_source_id(site_uuid: str, scope: QuickPingOutputScope) -> str:
    """Stable product source key; keep v1 wire identity unchanged."""
    return str(uuid5(UUID(site_uuid), json.dumps(
        ["netconsole.quick_ping.fping_output.v1", scope.mr_id, TargetRole(scope.address_role).value, scope.target_ip],
        separators=(",", ":"), ensure_ascii=True,
    )))


@dataclass(frozen=True, slots=True)
class QuickPingV2Output:
    """Pinned site mapping and durable sink supplied by the isolated composition."""

    site_alias: str
    site_uuid: str
    persist: Callable[[QuickPingOutputScope, Received], DurableReceipt]
    mode: CollectionMode = CollectionMode.STANDARD
    engine: CollectionEngine = field(default_factory=lambda: CollectionEngine(
        Limits(concurrent=4, max_response_bytes=FPING_OUTPUT_LIMIT, max_steps=1)
    ))

    def __post_init__(self) -> None:
        _uuid(self.site_uuid)
        if not self.site_alias or not callable(self.persist):
            raise ValueError("explicit site alias and durable sink required")
        if type(self.mode) is not CollectionMode or self.mode is CollectionMode.OFFLINE_REPLAY:
            raise ValueError("offline or unspecified mode cannot start Quick Ping acquisition")

    def guard(self, site: str, output_root: Path) -> None:
        if site != self.site_alias:
            raise PermissionError("Quick Ping site binding mismatch")
        _guard_workspace(output_root)

    def bind(self, scope: QuickPingOutputScope) -> Callable[[bytes], None]:
        if scope.site_alias != self.site_alias:
            raise PermissionError("Quick Ping site binding mismatch")
        role = TargetRole(scope.address_role)
        source = quick_ping_source_id(self.site_uuid, scope)
        stream = StreamKey(self.site_uuid, source, str(UUID(scope.run_id.removeprefix("quick-ping-"))), str(uuid4()))
        sequence = 0
        # Upstream already owns a complete bounded record when it calls us.
        # User cancellation may suppress later parsing, not this one write.
        drain = Event()

        def persist(line: bytes) -> None:
            nonlocal sequence
            result = self.engine.execute(
                CollectionMode.COLLECT_ONLY, stream=stream, stop=drain, timeout_s=60,
                selectors=("fping_combined_output",), first_sequence=sequence + 1,
                acquire=lambda *_: Capture(line, CaptureFormat.PROCESS_OUTPUT_BYTES, role),
                persist=lambda received: self.persist(scope, received),
            )
            if result.persisted != 1 or result.failed or result.last_issue is not None:
                raise RuntimeError(f"no durable Quick Ping receipt: {result.last_issue}")
            sequence += 1

        return persist
