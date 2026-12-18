"""Scoped decoded-command receipts for the actual AC Mesh-Link collector."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Event, Lock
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
from netconsole.core.v2_identity_contract import CaptureFormat, DeviceKey, StreamKey, TargetRole
from netconsole.services.vehicle_mr_online import VehicleMrOnlineStore
from netconsole.storage.v2_collection_file_raw import FileReceiptSink, _wire
from netconsole.storage.v2_generation_seal import GenerationSeal
from netconsole.storage.v2_sealed_transfer import (
    MAX_RECEIVER_BATCH_BYTES, RegisteredShardProfile, SealedTransferPin, SealedTransferReport,
    export_sealed_transfer, read_registered_shard,
)

_MAX_TEXT_BYTES = 4 * 1024 * 1024
_SOURCE = "netconsole.ac.mesh_link.command_text.v1"
C08_CLOCK = "display clock"
C08_MESH_V9 = "display wlan mesh-link ap"
C08_HISTORY = "display wlan mesh-link switch-history"
C08_MESH_V5 = "display wlan mesh-link ap all"
_COMMAND_SELECTORS = {
    C08_CLOCK: "ac_clock",
    C08_MESH_V9: "ac_mesh_link_v9",
    C08_HISTORY: "ac_mesh_switch_history",
    C08_MESH_V5: "ac_mesh_link_v5",
}
CLI_FAILURE_MARKERS = (
    "% unrecognized command", "% incomplete command", "% wrong parameter", "permission denied", "error:",
)
_HISTORY_CLI_REJECTION = re.compile(
    r"(?:\A|(?<=[\r\n]))[^\S\r\n]*(?:" + "|".join(map(re.escape, CLI_FAILURE_MARKERS)) + ")",
    re.IGNORECASE,
)


def needs_mesh_v5_fallback(output: str) -> bool:
    text = str(output or "")
    lowered = text.casefold()
    return not text.strip() or any(marker in lowered for marker in CLI_FAILURE_MARKERS)


def _component(value: str) -> bool:
    return (type(value) is str and 0 < len(value) <= 128 and Path(value).name == value
            and value not in (".", "..") and "\\" not in value and "\x00" not in value)


def _source_id(device: DeviceKey) -> str:
    return str(uuid5(
        UUID(device.site_id), json.dumps([_SOURCE, device.device_id], separators=(",", ":")),
    ))


@dataclass(frozen=True, slots=True)
class AcMeshPollOrigin:
    """Sender route and exact command plan from independent enrollment, not from an inbox."""

    site_alias: str
    controller_key: str
    controller: DeviceKey
    artifact_key: str
    source_type: str
    stream: StreamKey
    requested_history: bool
    used_v5: bool

    def __post_init__(self) -> None:
        if (not all(_component(value) for value in (self.site_alias, self.controller_key, self.artifact_key))
                or type(self.controller) is not DeviceKey or type(self.stream) is not StreamKey
                or self.stream.site_id != self.controller.site_id or self.stream.source_id != _source_id(self.controller)
                or type(self.source_type) is not str or self.source_type not in ("ac_live_refresh", "ac_resident_poll")
                or type(self.requested_history) is not bool or type(self.used_v5) is not bool):
            raise ValueError("independently enrolled AC Mesh-Link poll scope required")

    @property
    def commands(self) -> tuple[str, ...]:
        return (C08_CLOCK, C08_MESH_V9) + ((C08_HISTORY,) if self.requested_history else ()) + (
            (C08_MESH_V5,) if self.used_v5 else ()
        )

    def _descriptor(self) -> dict:
        # Unchanged C08 source descriptor. The independently enrolled request's
        # exact choices are checked by count + selectors, not scanner guesses.
        return {
            "source_profile": _SOURCE,
            "site_alias": self.site_alias,
            "controller_key": self.controller_key,
            "controller_uuid": self.controller.device_id,
            "poll_key": self.artifact_key,
            "source_type": self.source_type,
            "text_encoding": "utf-8",
            "commands_by_selector": {selector: cmd for cmd, selector in _COMMAND_SELECTORS.items()},
        }

    def _profile(self) -> RegisteredShardProfile:
        return RegisteredShardProfile(
            _wire({"stream": asdict(self.stream), "metadata": self._descriptor()}),
            tuple(_COMMAND_SELECTORS[cmd] for cmd in self.commands),
            CaptureFormat.CLI_RESPONSE_TEXT, TargetRole.UNKNOWN,
            len(self.commands), MAX_RECEIVER_BATCH_BYTES, MAX_RECEIVER_BATCH_BYTES,
            require_utf8=True, require_nonempty=False,
        )


@dataclass(frozen=True, slots=True)
class AcMeshPollHandoff:
    origin: AcMeshPollOrigin
    report: SealedTransferReport
    # Text returned is not a claim of valid or complete history.
    optional_history: str


def _history_state(text: str | None) -> str:
    if text is None:
        return "NOT_REQUESTED"
    if not text.strip():
        return "NO_TEXT"
    if _HISTORY_CLI_REJECTION.search(text):
        return "CLI_REJECTED"
    return "TEXT_RETURNED"


def verify_native_ac_mesh_poll(
    staged: Path, *, site_alias: str, controller: DeviceKey, registered: AcMeshPollOrigin, expected: SealedTransferPin,
) -> AcMeshPollHandoff:
    """Check all pinned records, then only branch/diagnostic semantics; no business replay or writes."""
    if (type(registered) is not AcMeshPollOrigin or type(expected) is not SealedTransferPin
            or type(controller) is not DeviceKey or controller != registered.controller
            or site_alias != registered.site_alias or expected.stream != registered.stream):
        raise ValueError("receiver AC Mesh-Link site, controller and exact poll enrollment required")
    report, records = read_registered_shard(
        staged, expected=expected, shard=registered._profile(), count=len(registered.commands),
    )
    responses = {r.selector: r.capture.payload.decode("utf-8") for r in records}
    v9 = responses[_COMMAND_SELECTORS[C08_MESH_V9]]
    selected = responses[_COMMAND_SELECTORS[C08_MESH_V5]] if registered.used_v5 else v9
    if needs_mesh_v5_fallback(v9) != registered.used_v5 or needs_mesh_v5_fallback(selected):
        raise ValueError("received AC response path differs from the enrolled completed main command plan")
    return AcMeshPollHandoff(registered, report, _history_state(responses.get(_COMMAND_SELECTORS[C08_HISTORY])))


@dataclass(frozen=True, slots=True)
class _PendingPoll:
    persist: Callable[[str, str], None]
    confirm_product_success: Callable[[], None]


@dataclass(frozen=True, slots=True)
class _CompletedPoll:
    origin: AcMeshPollOrigin
    seal: GenerationSeal
    history_state: str


@dataclass(slots=True)
class _Budget:
    lock: Lock = field(default_factory=Lock)
    polls: int = 0
    total_bytes: int = 0
    claimed: set[str] = field(default_factory=set)
    completed: dict[str, _CompletedPoll] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MeshLinkV2Capture:
    """Independent TEST authority, pinned to a product site and controller."""

    site_alias: str
    site_uuid: str
    controller_key: str
    controller_uuid: str
    capture_root: Path
    _budget: _Budget = field(default_factory=_Budget, init=False, repr=False)
    _engine: CollectionEngine = field(
        default_factory=lambda: CollectionEngine(
            Limits(concurrent=4, max_response_bytes=_MAX_TEXT_BYTES, max_steps=1),
        ),
        init=False,
        repr=False,
    )

    def __post_init__(self) -> None:
        for value in (self.site_uuid, self.controller_uuid):
            if str(UUID(value)) != value or not UUID(value).int:
                raise ValueError(
                    "Mesh-Link requires adopted V2 site and controller UUIDs"
                )
        if (
            not self.site_alias
            or not self.controller_key
            or len(self.controller_key) > 128
        ):
            raise ValueError("Mesh-Link requires explicit product identity aliases")

    def guard(
        self, paths: PathResolver, site: str, *, controller_key: str | None = None
    ) -> None:
        active = os.environ.get("NETCONSOLE_DATA_ROOT", "")
        if (
            os.name != "posix"
            or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or self.site_alias != site
            or not active
            or not Path(active).is_absolute()
            or (controller_key is not None and controller_key != self.controller_key)
        ):
            raise PermissionError(
                "isolated Mesh-Link site/controller binding or TEST authority mismatch"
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
            or not safe_path(paths.site_db_path(site)).is_relative_to(active_root)
            or not safe_path(paths.site_dir(site)).is_relative_to(active_root)
            or root != self.capture_root
            or not root.is_relative_to(base)
            or len(root.relative_to(base).parts) != 3
            or root.name != "v2-capture"
            or root.is_relative_to(active_root)
            or active_root.is_relative_to(root)
        ):
            raise PermissionError(
                "Mesh-Link requires an independent isolated capture root and DataRoot"
            )

        for directory in (
            paths.ac_mesh_link_staging_root(site),
            paths.ac_mesh_link_snapshots_root(site),
            paths.ac_mesh_link_failures_root(site),
        ):
            if not safe_path(directory).is_relative_to(active_root):
                raise PermissionError("Mesh-Link artifact root escapes TEST DataRoot")
        for database in (
            paths.site_db_path(site),
            VehicleMrOnlineStore.database_path(paths, site),
        ):
            for path in (
                database,
                database.with_name(database.name + "-wal"),
                database.with_name(database.name + "-shm"),
            ):
                candidate = safe_path(path)
                if not candidate.is_relative_to(active_root) or (
                    candidate.exists() and candidate.stat().st_nlink != 1
                ):
                    raise PermissionError(
                        "Mesh-Link database must be a private isolated file"
                    )

    def bind(
        self,
        paths: PathResolver,
        *,
        site: str,
        controller_key: str,
        artifact_key: str,
        source_type: str,
        requested_history: bool,
    ) -> _PendingPoll:
        self.guard(paths, site, controller_key=controller_key)
        controller = DeviceKey(self.site_uuid, self.controller_uuid)
        stream = StreamKey(self.site_uuid, _source_id(controller), str(uuid4()), str(uuid4()))
        pending = AcMeshPollOrigin(site, controller_key, controller, artifact_key, source_type, stream,
                                   requested_history, False)
        safe_path(paths.ac_mesh_link_staging_root(site) / artifact_key)
        safe_path(paths.ac_mesh_link_failures_root(site) / artifact_key)
        with self._budget.lock:
            if self._budget.polls >= 32 or artifact_key in self._budget.claimed:
                raise RuntimeError("isolated Mesh-Link poll key reused or capture budget exhausted")
            self._budget.polls += 1
            self._budget.claimed.add(artifact_key)
        sink = FileReceiptSink(self.capture_root, stream)
        sink.register_source_descriptor(pending._descriptor())
        expected_commands = pending.commands
        finished_commands: list[str] = []
        received_bytes = 0
        history_state = "NOT_REQUESTED"
        used_v5 = False
        # A fully returned response must be acknowledged before honoring a racing cancel.
        acquired = Event()

        def persist(command: str, text: str) -> None:
            nonlocal expected_commands, received_bytes, used_v5, history_state
            sequence = len(finished_commands)
            if (sequence >= len(expected_commands) or command != expected_commands[sequence]
                    or type(text) is not str or len(text) > _MAX_TEXT_BYTES):
                raise ValueError("out-of-plan or oversized Mesh-Link response")
            selector = _COMMAND_SELECTORS[command]
            payload = text.encode("utf-8", errors="strict")
            with self._budget.lock:
                if self._budget.total_bytes + len(payload) > 16 * 1024 * 1024:
                    raise RuntimeError(
                        "isolated Mesh-Link capture byte budget exhausted"
                    )
                self._budget.total_bytes += len(payload)
            result = self._engine.execute(
                CollectionMode.COLLECT_ONLY,
                stream=stream,
                stop=acquired,
                timeout_s=60,
                selectors=(selector,),
                first_sequence=sequence + 1,
                acquire=lambda *_: Capture(
                    payload, CaptureFormat.CLI_RESPONSE_TEXT, TargetRole.UNKNOWN
                ),
                persist=sink.commit,
            )
            if result.persisted != 1 or result.failed or result.replayed or result.last_issue is not None:
                raise RuntimeError("Mesh-Link command durability was not confirmed")
            finished_commands.append(command)
            received_bytes += len(payload)
            if command == C08_MESH_V9 and needs_mesh_v5_fallback(text):
                used_v5 = True
                expected_commands = (*expected_commands, C08_MESH_V5)
            if command == C08_HISTORY:
                history_state = _history_state(text)

        def confirm_product_success() -> None:
            # A successful C08 snapshot and a transferable C14 shard are
            # separate. Neither a prefix nor a valid over-budget poll is ready.
            if (tuple(finished_commands) != expected_commands or received_bytes > MAX_RECEIVER_BATCH_BYTES
                    or self.capture_root.parent != paths.data_root.parent):
                return
            origin = AcMeshPollOrigin(site, controller_key, controller, artifact_key, source_type, stream,
                                      requested_history, used_v5)
            try:
                self.guard(paths, site, controller_key=controller_key)
                seal = sink.seal(first_sequence=1, confirmed_count=len(finished_commands))
            except (OSError, ValueError):
                return  # Never invalidate the already successful product snapshot.
            with self._budget.lock:
                self._budget.completed[artifact_key] = _CompletedPoll(origin, seal, history_state)

        return _PendingPoll(persist, confirm_product_success)

    def export_completed(self, artifact_key: str, destination: Path) -> AcMeshPollHandoff:
        """Sender capability for a genuinely completed product poll, never an arbitrary Raw directory."""
        if not _component(artifact_key):
            raise ValueError("an explicit completed AC Mesh-Link poll key is required")
        with self._budget.lock:
            completed = self._budget.completed.get(artifact_key)
        if completed is None:
            raise ValueError("AC Mesh-Link poll has no confirmed eligible handoff")
        sink = FileReceiptSink(self.capture_root, completed.origin.stream, create=False)
        report = export_sealed_transfer(
            sink, destination, expected_seal=completed.seal, shard=completed.origin._profile(),
        )
        return AcMeshPollHandoff(completed.origin, report, completed.history_state)
