"""Scoped decoded-command receipts for the actual AC Mesh-Link collector."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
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
from netconsole.core.v2_identity_contract import CaptureFormat, StreamKey, TargetRole
from netconsole.services.vehicle_mr_online import VehicleMrOnlineStore
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

_MAX_TEXT_BYTES = 4 * 1024 * 1024
_SOURCE = "netconsole.ac.mesh_link.command_text.v1"


@dataclass(slots=True)
class _Budget:
    lock: Lock = field(default_factory=Lock)
    polls: int = 0
    total_bytes: int = 0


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
        selectors: Mapping[str, str],
    ) -> Callable[[str, str], None]:
        self.guard(paths, site, controller_key=controller_key)
        if (
            not artifact_key
            or len(artifact_key) > 128
            or Path(artifact_key).name != artifact_key
            or artifact_key in {".", ".."}
            or "\\" in artifact_key
            or source_type not in {"ac_live_refresh", "ac_resident_poll"}
        ):
            raise ValueError("invalid Mesh-Link poll evidence scope")
        safe_path(paths.ac_mesh_link_staging_root(site) / artifact_key)
        safe_path(paths.ac_mesh_link_failures_root(site) / artifact_key)
        with self._budget.lock:
            if self._budget.polls >= 32:
                raise RuntimeError("isolated Mesh-Link poll budget exhausted")
            self._budget.polls += 1
        source = uuid5(
            UUID(self.site_uuid),
            json.dumps([_SOURCE, self.controller_uuid], separators=(",", ":")),
        )
        stream = StreamKey(self.site_uuid, str(source), str(uuid4()), str(uuid4()))
        sink = FileReceiptSink(self.capture_root, stream)
        sink.register_source_descriptor(
            {
                "source_profile": _SOURCE,
                "site_alias": site,
                "controller_key": controller_key,
                "controller_uuid": self.controller_uuid,
                "poll_key": artifact_key,
                "source_type": source_type,
                "text_encoding": "utf-8",
                "commands_by_selector": {
                    selector: cmd for cmd, selector in selectors.items()
                },
            }
        )
        sequence = 0
        attempted = set()
        # A fully returned response must be acknowledged before honoring a racing cancel.
        acquired = Event()

        def persist(command: str, text: str) -> None:
            nonlocal sequence
            selector = selectors[command]
            if command in attempted or len(text) > _MAX_TEXT_BYTES:
                raise ValueError("duplicate or oversized Mesh-Link response")
            attempted.add(command)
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
            if result.persisted != 1 or result.failed or result.last_issue is not None:
                raise RuntimeError("Mesh-Link command durability was not confirmed")
            sequence += 1

        return persist
