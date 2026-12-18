"""Explicit isolated capture port for real resident Heartbeat fping shards."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock
from uuid import UUID, uuid4, uuid5

from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT
from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_collection_engine import (
    Capture,
    CollectionEngine,
    CollectionMode,
    Limits,
    Received,
)
from netconsole.core.v2_identity_contract import CaptureFormat, StreamKey, TargetRole
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_heartbeat_timing_witness import TIMED_HEARTBEAT_SELECTOR, commit_witness


# Sorted, immutable roster: target address, MR identity, PRIMARY/BACKUP/UNKNOWN.
HeartbeatRoster = tuple[tuple[str, str, str], ...]
HEARTBEAT_NATIVE_PROFILE = "netconsole.heartbeat.fping_shard.v1"
HEARTBEAT_TIMED_PROFILE = "netconsole.heartbeat.fping_shard_timed.v1"
UNTIMED_HEARTBEAT_SELECTOR = "fping_combined_output"
HEARTBEAT_TEST_RECEIPTS = 4096
HEARTBEAT_TEST_PAYLOAD_BYTES = 16 * 1024 * 1024


def heartbeat_shard_source(site_uuid: str, roster: HeartbeatRoster, *, timed: bool = False) -> str:
    profile = HEARTBEAT_TIMED_PROFILE if timed else HEARTBEAT_NATIVE_PROFILE
    role_order = json.dumps([profile, roster], ensure_ascii=True, separators=(",", ":"))
    return str(uuid5(UUID(site_uuid), role_order))


def heartbeat_shard_descriptor(site: str, mode: CollectionMode, roster: HeartbeatRoster, *, timed: bool = False) -> dict:
    return {
        "source_profile": HEARTBEAT_TIMED_PROFILE if timed else HEARTBEAT_NATIVE_PROFILE,
        "site_alias": site,
        "collection_mode": mode.value,
        "targets": [{"ip": ip, "mr_id": mr, "address_role": role} for ip, mr, role in roster],
    }



HEARTBEAT_RAW_INCOMPLETE = "HEARTBEAT_RAW_INCOMPLETE"


class HeartbeatRawDrainIncomplete(RuntimeError):
    """A finished shard has no confirmed complete Raw generation."""

    def __init__(self) -> None:
        super().__init__(HEARTBEAT_RAW_INCOMPLETE)


@dataclass(slots=True)
class _TestBudget:
    lock: Lock = field(default_factory=Lock)
    streams: int = 0
    records: int = 0
    payload_bytes: int = 0


@dataclass(frozen=True, slots=True)
class HeartbeatOutputBinding:
    persist: Callable[[bytes], None] | None
    seal: Callable[[], None]
    persist_timed: Callable[[bytes, str, int], None] | None = None


@dataclass(frozen=True, slots=True)
class HeartbeatV2Output:
    site_alias: str
    site_uuid: str
    capture_root: Path
    mode: CollectionMode = CollectionMode.STANDARD
    _budget: _TestBudget = field(default_factory=_TestBudget, init=False, repr=False)
    engine: CollectionEngine = field(
        default_factory=lambda: CollectionEngine(
            Limits(concurrent=4, max_response_bytes=FPING_OUTPUT_LIMIT, max_steps=1),
        )
    )

    timed_witness: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        if type(self.timed_witness) is not bool or self.timed_witness and self.mode is not CollectionMode.COLLECT_ONLY:
            raise ValueError("timed Heartbeat evidence requires explicit COLLECT_ONLY")
        if type(self.mode) is not CollectionMode or self.mode not in (
            CollectionMode.STANDARD,
            CollectionMode.COLLECT_ONLY,
        ):
            raise ValueError(
                "resident Heartbeat accepts STANDARD or COLLECT_ONLY, not OFFLINE_REPLAY"
            )
        if (
            not self.site_alias
            or str(UUID(self.site_uuid)) != self.site_uuid
            or not UUID(self.site_uuid).int
        ):
            raise ValueError("explicit adopted Heartbeat site mapping required")

    def guard(self, site: str, active_dir: Path, db_path: Path) -> None:
        base = safe_path(
            repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
        )
        active = os.environ.get("NETCONSOLE_DATA_ROOT", "")
        if (
            os.name != "posix"
            or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or site != self.site_alias
            or not active
            or not Path(active).is_absolute()
        ):
            raise PermissionError(
                "Heartbeat capture requires explicit site-bound POSIX TEST configuration"
            )
        active_root = safe_path(Path(active))
        journal_root = safe_path(self.capture_root)
        if (
            not active_root.is_relative_to(base)
            or len(active_root.relative_to(base).parts) < 3
            or not safe_path(active_dir).is_relative_to(active_root)
            or not safe_path(db_path).is_relative_to(active_root)
            or journal_root != self.capture_root
            or not journal_root.is_relative_to(base)
            or len(journal_root.relative_to(base).parts) != 3
            or journal_root.name != "v2-capture"
            or journal_root.is_relative_to(active_root)
            or active_root.is_relative_to(journal_root)
        ):
            raise PermissionError(
                "Heartbeat requires independent isolated TEST data and capture roots"
            )

    def bind(
        self, *, site: str, session: str, generation: str, roster: HeartbeatRoster
    ) -> HeartbeatOutputBinding:
        if site != self.site_alias:
            raise PermissionError("Heartbeat site mismatch")
        if not roster or any(
            not target or not mr or role not in {"PRIMARY", "BACKUP", "UNKNOWN"}
            for target, mr, role in roster
        ):
            raise ValueError("Heartbeat requires an explicit shard roster")
        with self._budget.lock:
            if self._budget.streams >= 64:
                raise RuntimeError("isolated Heartbeat capture stream budget exhausted")
            self._budget.streams += 1
        stream = StreamKey(self.site_uuid, heartbeat_shard_source(self.site_uuid, roster, timed=self.timed_witness),
                           session, generation)
        sink = FileReceiptSink(self.capture_root, stream)
        sink.register_source_descriptor(heartbeat_shard_descriptor(site, self.mode, roster, timed=self.timed_witness))
        sequence = 0
        accepted_record = Event()

        def capture(line: bytes, *, stamp: str | None = None, timeout_ms: int | None = None) -> None:
            nonlocal sequence
            with self._budget.lock:
                if (
                    self._budget.records >= HEARTBEAT_TEST_RECEIPTS
                    or self._budget.payload_bytes + len(line) > HEARTBEAT_TEST_PAYLOAD_BYTES
                ):
                    raise RuntimeError(
                        "isolated Heartbeat capture record budget exhausted"
                    )
                self._budget.records += 1
                self._budget.payload_bytes += len(line)
            # A record may be diagnostic, invalid text or any member of this shard.
            # It is not honest to claim a particular MR address role before parsing.
            def persist_received(item: Received):
                receipt = sink.commit(item)
                if self.timed_witness:
                    commit_witness(sink, item, receipt, stamp, timeout_ms)
                return receipt

            progress = self.engine.execute(
                CollectionMode.COLLECT_ONLY,
                stream=stream,
                stop=accepted_record,
                timeout_s=60,
                selectors=((TIMED_HEARTBEAT_SELECTOR if self.timed_witness else UNTIMED_HEARTBEAT_SELECTOR),),
                first_sequence=sequence + 1,
                acquire=lambda *_: Capture(
                    line, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.UNKNOWN
                ),
                persist=persist_received if self.timed_witness else sink.commit,
            )
            if (
                progress.persisted != 1
                or progress.failed
                or progress.last_issue is not None
            ):
                raise RuntimeError(
                    f"Heartbeat raw receipt unconfirmed: {progress.last_issue}"
                )
            sequence += 1

        def seal() -> None:
            sink.seal(first_sequence=1, confirmed_count=sequence)

        if self.timed_witness:
            return HeartbeatOutputBinding(None, seal, lambda line, stamp, timeout: capture(line, stamp=stamp, timeout_ms=timeout))
        return HeartbeatOutputBinding(capture, seal)


def capture_generation() -> str:
    return str(uuid4())
