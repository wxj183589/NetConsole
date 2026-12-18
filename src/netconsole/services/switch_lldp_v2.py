"""Isolated capture port for the existing switch LLDP Device Task Center worker."""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock
from typing import Protocol
from uuid import UUID, uuid4, uuid5

from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_collection_engine import (
    Capture,
    CollectionEngine,
    CollectionMode,
    Limits,
)
from netconsole.core.v2_identity_contract import CaptureFormat, StreamKey, TargetRole
from netconsole.storage.v2_collection_file_raw import FileReceiptSink


LLDP_CAPTURE_BYTES = 128_000
LLDP_SELECTORS = ("switch_lldp_list", "switch_lldp_verbose")


class SimulatedSwitchChannel(Protocol):
    def send_command_timing(self, command: str, **options: object) -> str: ...
    def disconnect(self) -> None: ...


@dataclass(slots=True)
class _Budget:
    lock: Lock = field(default_factory=Lock)
    runs: int = 0


@dataclass(frozen=True, slots=True)
class SwitchLldpV2Port:
    site_key: str
    site_uuid: str
    device_key: str
    device_uuid: str
    capture_root: Path
    simulated_connection: Callable[[], SimulatedSwitchChannel]
    encoding: str = "utf-8"
    _budget: _Budget = field(default_factory=_Budget, init=False, repr=False)

    def __post_init__(self) -> None:
        for value in (self.site_uuid, self.device_uuid):
            if str(UUID(value)) != value or not UUID(value).int:
                raise ValueError(
                    "LLDP requires explicit adopted site/device identities"
                )
        if (
            not self.site_key
            or not self.device_key
            or not callable(self.simulated_connection)
        ):
            raise ValueError("LLDP requires pinned product keys and mock transport")

    def guard(self, paths: PathResolver, site: str, device_keys: Sequence[str]) -> None:
        active = os.environ.get("NETCONSOLE_DATA_ROOT", "")
        if (
            not active
            or not Path(active).is_absolute()
            or os.name != "posix"
            or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or site != self.site_key
            or tuple(device_keys) != (self.device_key,)
        ):
            raise PermissionError(
                "isolated LLDP site/device binding or TEST authority mismatch"
            )
        base = safe_path(
            repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
        )
        active_root = safe_path(Path(active))
        root = safe_path(self.capture_root)
        if (
            paths.data_root != active_root
            or not active_root.is_relative_to(base)
            or len(active_root.relative_to(base).parts) < 3
            or root != self.capture_root
            or not root.is_relative_to(base)
            or len(root.relative_to(base).parts) != 3
            or root.name != "v2-capture"
            or root.is_relative_to(active_root)
            or active_root.is_relative_to(root)
        ):
            raise PermissionError(
                "LLDP requires separate isolated TEST data and capture roots"
            )
        database = paths.site_db_path(site)
        for path in (
            database,
            database.with_name(database.name + "-wal"),
            database.with_name(database.name + "-shm"),
        ):
            candidate = safe_path(path)
            if not candidate.is_relative_to(active_root) or (
                candidate.exists() and candidate.stat().st_nlink != 1
            ):
                raise PermissionError("LLDP database must be an unshared isolated file")

    def bind(
        self, *, job_id: str, commands: tuple[str, ...]
    ) -> Callable[[str, str], None]:
        if len(commands) != len(LLDP_SELECTORS) or not job_id or len(job_id) > 128:
            raise ValueError("invalid LLDP observation scope")
        with self._budget.lock:
            if self._budget.runs >= 32:
                raise RuntimeError("isolated LLDP test run budget exhausted")
            self._budget.runs += 1
        profile = "netconsole.switch.lldp.command_text.v1"
        source = uuid5(UUID(self.site_uuid), f"{profile}:{self.device_uuid}")
        stream = StreamKey(self.site_uuid, str(source), str(uuid4()), str(uuid4()))
        sink = FileReceiptSink(self.capture_root, stream)
        sink.register_source_descriptor(
            {
                "source_profile": profile,
                "site_key": self.site_key,
                "device_key": self.device_key,
                "device_uuid": self.device_uuid,
                "job_id": job_id,
                "encoding": "utf-8",
                "commands_by_selector": dict(
                    zip(LLDP_SELECTORS, commands, strict=True)
                ),
            }
        )
        engine = CollectionEngine(
            Limits(concurrent=1, max_response_bytes=LLDP_CAPTURE_BYTES, max_steps=1)
        )
        commit_completed = Event()
        sequence = 0

        def persist(command: str, text: str) -> None:
            nonlocal sequence
            if (
                sequence >= len(commands)
                or commands[sequence] != command
                or len(text) > LLDP_CAPTURE_BYTES
            ):
                raise ValueError("invalid command order or oversized decoded text")
            payload = text.encode("utf-8", errors="strict")
            result = engine.execute(
                CollectionMode.COLLECT_ONLY,
                stream=stream,
                stop=commit_completed,
                timeout_s=60,
                selectors=(LLDP_SELECTORS[sequence],),
                first_sequence=sequence + 1,
                acquire=lambda *_: Capture(
                    payload, CaptureFormat.CLI_RESPONSE_TEXT, TargetRole.UNKNOWN
                ),
                persist=sink.commit,
            )
            if result.persisted != 1 or result.failed or result.last_issue is not None:
                raise RuntimeError("LLDP V2 raw receipt not confirmed")
            sequence += 1

        return persist
