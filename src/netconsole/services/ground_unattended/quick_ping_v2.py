"""Opt-in adapter for actual Quick Ping child output, not ICMP wire frames."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4, uuid5

from netconsole.core.ping.fping_v5_models import TIMED_OUTPUT_SELECTOR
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

    # Explicit isolated composition only; no legacy capture is retroactively eligible.
    persist_timed: Callable[[QuickPingOutputScope, Received, str, int], DurableReceipt] | None = None

    def __post_init__(self) -> None:
        _uuid(self.site_uuid)
        if not self.site_alias or not callable(self.persist) or (self.persist_timed is not None and not callable(self.persist_timed)):
            raise ValueError("explicit site alias and durable sink required")
        if type(self.mode) is not CollectionMode or self.mode is CollectionMode.OFFLINE_REPLAY:
            raise ValueError("offline or unspecified mode cannot start Quick Ping acquisition")

    def guard(self, site: str, output_root: Path) -> None:
        if site != self.site_alias:
            raise PermissionError("Quick Ping site binding mismatch")
        _guard_workspace(output_root)

    def _scope_identity(self, scope: QuickPingOutputScope) -> tuple[str, str, str]:
        if scope.site_alias != self.site_alias:
            raise PermissionError("Quick Ping site binding mismatch")
        source = quick_ping_source_id(self.site_uuid, scope)
        return self.site_uuid, source, str(UUID(scope.run_id.removeprefix("quick-ping-")))

    def prepare_stream(self, scope: QuickPingOutputScope) -> StreamKey:
        """Allocate one generation before acquisition; do not open the sink."""
        return StreamKey(*self._scope_identity(scope), str(uuid4()))

    def bind(
        self, scope: QuickPingOutputScope, *, admitted_stream: StreamKey | None = None,
    ) -> Callable[..., None]:
        identity = self._scope_identity(scope)
        if admitted_stream is None:
            stream = StreamKey(*identity, str(uuid4()))
        elif type(admitted_stream) is StreamKey and (
            admitted_stream.site_id, admitted_stream.source_id, admitted_stream.session_id
        ) == identity:
            stream = admitted_stream
        else:
            raise PermissionError("Quick Ping stream binding mismatch")
        role = TargetRole(scope.address_role)
        sequence = 0
        # Upstream already owns a complete bounded record when it calls us.
        # User cancellation may suppress later parsing, not this one write.
        drain = Event()

        def persist(line: bytes, stamp: str | None = None, timeout: int | None = None) -> None:
            nonlocal sequence
            timed = self.persist_timed
            if timed is not None:
                if stamp is None or timeout is None:
                    raise ValueError("capture-time parser inputs are missing")
                selector = TIMED_OUTPUT_SELECTOR

                def write(received: Received) -> DurableReceipt:
                    return timed(scope, received, stamp, timeout)
            else:
                if stamp is not None or timeout is not None:
                    raise ValueError("untimed fping sink cannot confirm parser inputs")
                selector = "fping_combined_output"
                write = partial(self.persist, scope)
            result = self.engine.execute(
                CollectionMode.COLLECT_ONLY, stream=stream, stop=drain, timeout_s=60,
                selectors=(selector,), first_sequence=sequence + 1,
                acquire=lambda *_: Capture(line, CaptureFormat.PROCESS_OUTPUT_BYTES, role),
                persist=write,
            )
            if result.persisted != 1 or result.failed or result.last_issue is not None:
                raise RuntimeError(f"no durable Quick Ping receipt: {result.last_issue}")
            sequence += 1

        return persist
