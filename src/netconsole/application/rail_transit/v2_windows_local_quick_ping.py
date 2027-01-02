"""Explicit one-slot Windows TEST Quick Ping. No default route or Facts writer."""

import json
import os
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock

from netconsole.core.ping.fping_v5_finite import LOOPBACK, _run_windows_finite_loopback
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_identity_contract import TargetRole, _uuid
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingOutputScope, QuickPingV2Output
from netconsole.storage.v2_syslog_test_segment import TimedQuickPingReplay
from netconsole.storage.v2_windows_capture_probe import (
    probe_private_windows_capture, read_windows_test_active_app_config,
)
from netconsole.storage.v2_windows_quick_ping_test_storage import open_private_windows_test_quick_ping


def capture_preallocated_windows_test_loopback(
    capture_root: Path, slot: str, site_uuid: str, scope: QuickPingOutputScope, stop: Event,
    *, owner_scope=None,
) -> tuple[TimedQuickPingReplay, ...]:
    if type(scope) is not QuickPingOutputScope or scope.target_ip != LOOPBACK or stop.is_set():
        raise ValueError("finite Quick Ping requires one explicit live TEST loopback scope")
    _require_isolated_environment()
    role = TargetRole(scope.address_role)

    def active_pointer() -> bytes:
        return _active_pointer(capture_root, slot, scope)

    def reject_untimed(*_args):
        raise ValueError("finite Quick Ping requires capture-time inputs")

    pointer = active_pointer()
    # The writer is supplied only inside the admitted one-use scope below.
    def persist(_scope, received, stamp, timeout):
        return writer.persist(received, stamp, timeout)

    adapter = QuickPingV2Output(scope.site_alias, site_uuid, reject_untimed, persist_timed=persist)
    stream = adapter.prepare_stream(scope)
    with open_private_windows_test_quick_ping(capture_root, slot, stream, role=role) as writer:
        with owner_scope() if owner_scope is not None else nullcontext():
            if active_pointer() != pointer or stop.is_set():
                raise ValueError("finite Quick Ping TEST authority changed before launch")
        bundled = Path(__file__).resolve().parents[4] / "resources/tools/windows-x64/fping/fping.exe"
        count = _run_windows_finite_loopback(
            bundled, adapter.bind(scope, admitted_stream=stream), stop,
        )
        with owner_scope() if owner_scope is not None else nullcontext():
            if active_pointer() != pointer or stop.is_set():
                raise ValueError("finite Quick Ping TEST authority changed before sealing")
            writer.seal(count)
            return writer.replay_sealed()

def _require_isolated_environment() -> None:
    if os.environ.get("NETCONSOLE_DEV_REAL_DATA") not in {None, "0"} or any(
        name in os.environ for name in (
            "NETCONSOLE_V2_REPOSITORY_ROOT", "NETCONSOLE_V2_SITE_UUID",
            "NETCONSOLE_V2_REPOSITORY_PROFILE", "NETCONSOLE_SITE_DATA_MODE",
        )
    ):
        raise ValueError("finite Quick Ping requires isolated TEST metadata")


def _active_pointer(capture_root: Path, slot: str, scope: QuickPingOutputScope) -> bytes:
    def unique_pointer(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("ambiguous finite Quick Ping TEST pointer")
            result[key] = value
        return result

    raw = read_windows_test_active_app_config(capture_root, slot)
    body = json.loads(raw, object_pairs_hook=unique_pointer)
    if (
        type(body) is not dict or body.get("current_site") != scope.site_alias
        or body.get("active_site_id", "") not in ("", scope.site_alias)
    ):
        raise ValueError("finite Quick Ping does not belong to the active TEST site")
    return raw


@dataclass(frozen=True, slots=True)
class LocalTestQuickPingRegistration:
    capture_root: Path
    slot: str
    site_uuid: str
    scope: QuickPingOutputScope

    def __post_init__(self) -> None:
        _uuid(self.site_uuid)
        if (
            not isinstance(self.capture_root, Path)
            or type(self.slot) is not str
            or len(self.slot) != 64 or any(ch not in "0123456789abcdef" for ch in self.slot)
            or type(self.scope) is not QuickPingOutputScope or self.scope.target_ip != LOOPBACK
            or self.scope.address_role not in (TargetRole.PRIMARY.value, TargetRole.BACKUP.value)
            or not self.scope.site_alias or not self.scope.mr_id
        ):
            raise ValueError("explicit finite Quick Ping TEST registration required")


@dataclass(frozen=True, slots=True)
class LocalTestQuickPingEvidence:
    samples: tuple[TimedQuickPingReplay, ...]
    raw_summary: TimedQuickPingReplay


class WindowsLocalQuickPingOwner:
    """A single injected in-process capability; never registered as an HTTP route."""

    def __init__(self, registration: LocalTestQuickPingRegistration) -> None:
        if type(registration) is not LocalTestQuickPingRegistration:
            raise ValueError("explicit finite Quick Ping TEST registration required")
        self._registration = registration
        self._lock = Lock()
        self._stopped = Event()
        self._identity = None
        self._pointer = None
        self._running = False
        self._used = False

    def claim(self, mode: RuntimeMode, active_root: Path) -> None:
        reg = self._registration
        with self._lock:
            if (
                mode is not RuntimeMode.TEST or active_root != reg.capture_root.parent / "active"
                or self._identity is not None or self._stopped.is_set()
            ):
                raise ValueError("finite Quick Ping must belong to one private TEST app")
            _require_isolated_environment()
            with probe_private_windows_capture(reg.capture_root, reg.slot) as identity:
                self._identity = identity

    def bind_active_pointer(self) -> None:
        reg = self._registration
        with self._lock:
            if self._identity is None or self._pointer is not None or self._stopped.is_set():
                raise ValueError("finite Quick Ping TEST pointer can only be bound once")
            self._pointer = _active_pointer(reg.capture_root, reg.slot, reg.scope)

    def start(self) -> None:
        with self._lock:
            if self._pointer is None or self._running or self._stopped.is_set():
                raise ValueError("finite Quick Ping requires one active TEST lifespan")
            self._running = True

    def close(self) -> None:
        with self._lock:
            self._stopped.set()

    @contextmanager
    def _scope(self):
        reg = self._registration
        with self._lock:
            if self._stopped.is_set() or not self._running:
                raise ValueError("finite Quick Ping TEST owner is not active")
            _require_isolated_environment()
            with probe_private_windows_capture(reg.capture_root, reg.slot) as identity:
                if identity != self._identity:
                    raise ValueError("finite Quick Ping TEST slot identity changed")
                if _active_pointer(reg.capture_root, reg.slot, reg.scope) != self._pointer:
                    raise ValueError("finite Quick Ping TEST app pointer changed")
                yield

    def capture(self) -> LocalTestQuickPingEvidence:
        reg = self._registration
        with self._scope():
            if self._used:
                raise ValueError("finite Quick Ping TEST owner is one-use")
            self._used = True
        frames = capture_preallocated_windows_test_loopback(
            reg.capture_root, reg.slot, reg.site_uuid, reg.scope, self._stopped,
            owner_scope=self._scope,
        )
        # The finite runner verified three responses and the final summary.
        # Do not pass the summary off as a network observation or a Fact.
        return LocalTestQuickPingEvidence(frames[:3], frames[3])
