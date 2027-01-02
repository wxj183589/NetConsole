"""In-process scope for an isolated local Windows Heartbeat read fixture."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3
from threading import Lock

from netconsole.application.rail_transit.v2_heartbeat_timed_replay import (
    WindowsLocalTestHeartbeatBatch,
    qualify_closed_windows_test_heartbeat,
)
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.site_identity import validate_site_name
from netconsole.core.v2_heartbeat_shard_contract import HeartbeatRoster, heartbeat_shard_source
from netconsole.core.v2_identity_contract import StreamKey
from netconsole.models.api.ground_unattended import (
    GroundHistoryPageDTO, GroundHistoryRecordDTO, WindowsLocalHeartbeatBindingDTO,
)
from netconsole.storage.v2_windows_capture_probe import (
    probe_private_windows_capture, read_windows_test_active_app_config, require_windows_test_capture_scope,
)
from netconsole.storage.v2_windows_heartbeat_test_storage import heartbeat_windows_test_scope


@dataclass(frozen=True, slots=True)
class LocalTestHeartbeatRegistration:
    """Explicitly bound by the caller in-process; there is no path input over HTTP."""

    capture_root: Path
    active_site_alias: str
    authority_site_id: str
    product_site_id: str
    stream: StreamKey
    roster: HeartbeatRoster

    def __post_init__(self) -> None:
        if (
            not isinstance(self.capture_root, Path)
            or type(self.active_site_alias) is not str
            or self.active_site_alias != validate_site_name(self.active_site_alias)
            or type(self.product_site_id) is not str
            or self.product_site_id != validate_site_name(self.product_site_id)
            or type(self.stream) is not StreamKey
            or self.stream.site_id != self.authority_site_id
            or type(self.roster) is not tuple
            or len(self.roster) != 1
            or type(self.roster[0]) is not tuple
            or len(self.roster[0]) != 3
            or self.roster[0][0] != "127.0.0.1"
            or heartbeat_shard_source(self.authority_site_id, self.roster, timed=True) != self.stream.source_id
        ):
            raise ValueError("explicit site and timed Heartbeat generation identity required")


def require_local_test_heartbeat_scope(mode: RuntimeMode, registration: LocalTestHeartbeatRegistration) -> None:
    # The closed reader repeats the native TEST and same-run checks before doing any I/O.
    if (
        mode is not RuntimeMode.TEST
        or type(registration) is not LocalTestHeartbeatRegistration
        or os.environ.get("NETCONSOLE_RUNTIME_MODE") != "test"
        or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
        or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") not in {None, "0"}
        or any(key in os.environ for key in (
            "NETCONSOLE_V2_REPOSITORY_ROOT",
            "NETCONSOLE_V2_SITE_UUID",
            "NETCONSOLE_V2_REPOSITORY_PROFILE",
        ))
    ):
        raise ValueError("Windows local history is restricted to isolated synthetic TEST")
    require_windows_test_capture_scope(registration.capture_root, heartbeat_windows_test_scope(registration.stream))


def read_local_test_heartbeat_history(
    mode: RuntimeMode, registration: LocalTestHeartbeatRegistration
) -> WindowsLocalTestHeartbeatBatch:
    require_local_test_heartbeat_scope(mode, registration)
    try:
        batch = qualify_closed_windows_test_heartbeat(
            registration.capture_root, registration.stream,
            site_alias=registration.active_site_alias, roster=registration.roster,
        )
    except sqlite3.Error as exc:
        raise ValueError("closed local Heartbeat index was not verified") from exc
    if type(batch) is not WindowsLocalTestHeartbeatBatch or batch.stream != registration.stream:
        raise ValueError("unexpected local Heartbeat scope")
    return batch


class WindowsLocalHeartbeatOwner:
    """A one-app, no-write capability; revoked bindings cannot be rearmed."""

    def __init__(self, registration: LocalTestHeartbeatRegistration) -> None:
        if type(registration) is not LocalTestHeartbeatRegistration:
            raise ValueError("explicit local Heartbeat registration required")
        self._registration = registration
        self._lock = Lock()
        self._claimed = self._closed = self._reading = False
        self._capture_identity = None
        self._startup_pointer: tuple[str, str, str] | None = None

    def claim(self, mode: RuntimeMode, active_root: Path) -> None:
        with self._lock:
            if self._claimed or self._closed or active_root != self._registration.capture_root.parent / "active":
                raise ValueError("local Heartbeat must be privately bound to its single active TEST fixture")
            require_local_test_heartbeat_scope(mode, self._registration)
            with probe_private_windows_capture(
                self._registration.capture_root, heartbeat_windows_test_scope(self._registration.stream),
            ) as identity:
                self._capture_identity = identity
            self._claimed = True

    def bind_active_pointer(self) -> None:
        """Pin the ordinary TEST app pointer after its normal bootstrap."""
        with self._lock:
            if not self._claimed or self._closed or self._startup_pointer is not None:
                raise ValueError("local Heartbeat pointer can only be bound once")
            pointer = self._active_pointer()
            if (pointer[0] != self._registration.active_site_alias
                    or pointer[1] not in ("", self._registration.product_site_id)):
                raise ValueError("local Heartbeat product site identity does not match")
            # The product TEST alias/ID and the V2 stream authority UUID may
            # differ. Pin the original product pointer, never synthesize it.
            self._startup_pointer = pointer

    def close(self) -> None:
        with self._lock:
            self._closed = True

    def _active_pointer(self) -> tuple[str, str, str]:
        registration = self._registration
        raw = read_windows_test_active_app_config(
            registration.capture_root, heartbeat_windows_test_scope(registration.stream),
        )
        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate local TEST application pointer key")
                result[key] = value
            return result

        config = json.loads(raw, object_pairs_hook=unique_object)
        if type(config) is not dict or any(key in config and type(config[key]) is not str for key in (
            "current_site", "active_site_id", "trackside_site_activation",
        )):
            raise ValueError("invalid local TEST application pointer")
        return tuple(config.get(key, "") for key in ("current_site", "active_site_id", "trackside_site_activation"))

    def binding(self, alias: str) -> WindowsLocalHeartbeatBindingDTO | None:
        """Describe a current registration without opening the sealed observations."""
        registration = self._registration
        with self._lock:
            pointer = self._startup_pointer
            if self._closed or pointer is None or alias != registration.active_site_alias:
                return None
        try:
            require_local_test_heartbeat_scope(RuntimeMode.TEST, registration)
            if self._active_pointer() != pointer:
                return None
        except (OSError, ValueError):
            return None
        with self._lock:
            if self._closed:
                return None
            stream = registration.stream
            return WindowsLocalHeartbeatBindingDTO(
                site_alias=alias, site_uuid=stream.site_id, run_id=stream.session_id, generation_id=stream.generation_id,
            )

    def read(self, *, alias: str, site: str, run: str, generation: str, page: int, page_size: int) -> GroundHistoryPageDTO:
        registration = self._registration
        stream = registration.stream
        with self._lock:
            if (self._startup_pointer is None or self._closed
                    or (alias, site, run, generation) != (
                        registration.active_site_alias, stream.site_id, stream.session_id, stream.generation_id,
                    )):
                raise ValueError("local Heartbeat scope changed")
            if self._reading:
                raise BlockingIOError("local Heartbeat read already in progress")
            self._reading = True
        try:
            pinned_pointer = self._active_pointer()
            if pinned_pointer != self._startup_pointer:
                raise ValueError("local Heartbeat active pointer changed")
            require_local_test_heartbeat_scope(RuntimeMode.TEST, registration)
            with probe_private_windows_capture(registration.capture_root, heartbeat_windows_test_scope(stream)) as identity:
                if identity != self._capture_identity:
                    raise ValueError("local Heartbeat capture was replaced")
                batch = read_local_test_heartbeat_history(RuntimeMode.TEST, registration)
            start = (page - 1) * page_size
            items = []
            for row in batch.observations[start:start + page_size]:
                probe = row.probe
                details = {
                    "source_mode": "windows_local_test_heartbeat",
                    "site_alias": alias,
                    "site_uuid": site,
                    "time_basis": "host_output_read",
                    "generation_id": generation,
                    "sequence": row.key.sequence,
                    "raw_only": probe is None,
                }
                if probe is not None:
                    details.update(rtt_ms=probe.rtt_ms, launch_timeout_ms=row.launch_timeout_ms, target=probe.target)
                items.append(GroundHistoryRecordDTO(
                    record_id=f"windows_local_test_heartbeat:{site}:{stream.source_id}:{run}:{generation}:{row.key.sequence}",
                    data_type="heartbeat", ts=row.host_output_read_time, run_id=run,
                    mr_id=probe.mr_id if probe else "", mr_role=probe.address_role if probe else "",
                    status=probe.result if probe else "RAW_ONLY", details=details,
                ))
            with self._lock:
                # The persisted pointer may publish before the in-process rebind callback.
                if self._closed or self._active_pointer() != pinned_pointer:
                    raise ValueError("local Heartbeat scope changed during read")
                count = len(batch.observations)
                return GroundHistoryPageDTO(
                    items=items, total=count, page=page, page_size=page_size,
                    has_more=start + page_size < count, sources={"heartbeat": "AVAILABLE"},
                )
        finally:
            with self._lock:
                self._reading = False
