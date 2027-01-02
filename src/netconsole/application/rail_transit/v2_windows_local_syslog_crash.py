"""One-app Windows TEST receipt evidence, not a recovery or history source."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from threading import Event, Lock
from uuid import UUID, uuid5

from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_identity_contract import StreamKey
from netconsole.storage.v2_syslog_crash_verifier import VerifiedWindowsTestCrash, verify_windows_test_crash_receipts
from netconsole.storage.v2_windows_capture_probe import (
    probe_private_windows_capture, read_windows_test_active_app_config, require_windows_test_capture_scope,
)


@dataclass(frozen=True, slots=True)
class LocalTestSyslogCrashRegistration:
    capture_root: Path
    site_alias: str
    run_id: str
    slot: str
    stream: StreamKey

    def __post_init__(self) -> None:
        if (
            not isinstance(self.capture_root, Path)
            or type(self.site_alias) is not str
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", self.site_alias)
            or type(self.run_id) is not str
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", self.run_id)
            or type(self.slot) is not str or not re.fullmatch(r"[0-9a-f]{64}", self.slot)
            or type(self.stream) is not StreamKey
            or self.stream.session_id != str(uuid5(
                UUID(self.stream.site_id), "netconsole.ground-syslog.session.v1:" + self.run_id,
            ))
        ):
            raise ValueError("explicit local Syslog crash run identity required")


class WindowsLocalSyslogCrashOwner:
    def __init__(self, registration: LocalTestSyslogCrashRegistration) -> None:
        if type(registration) is not LocalTestSyslogCrashRegistration:
            raise ValueError("explicit local Syslog crash registration required")
        self._registration = registration
        self._closed = Event()
        self._reading = Lock()
        self._identity = None
        self._pointer: bytes | None = None

    @staticmethod
    def _no_unrelated_configuration() -> None:
        if os.environ.get("NETCONSOLE_DEV_REAL_DATA") not in {None, "0"} or any(
            name in os.environ for name in (
                "NETCONSOLE_V2_REPOSITORY_ROOT", "NETCONSOLE_V2_SITE_UUID",
                "NETCONSOLE_V2_REPOSITORY_PROFILE", "NETCONSOLE_SITE_DATA_MODE",
            )
        ):
            raise ValueError("Syslog receipt verification requires isolated TEST metadata")

    def claim(self, mode: RuntimeMode, active: Path) -> None:
        with self._reading:
            reg = self._registration
            if (
                mode is not RuntimeMode.TEST or active != reg.capture_root.parent / "active"
                or self._identity is not None or self._closed.is_set()
            ):
                raise ValueError("Syslog receipt evidence must belong to one TEST app")
            self._no_unrelated_configuration()
            require_windows_test_capture_scope(reg.capture_root, reg.slot)
            with probe_private_windows_capture(reg.capture_root, reg.slot, leaf="1.raw") as identity:
                self._identity = identity

    def bind_active_pointer(self, alias: str) -> None:
        with self._reading:
            reg = self._registration
            if alias != reg.site_alias or self._identity is None or self._pointer is not None or self._closed.is_set():
                raise ValueError("Syslog receipt evidence site does not match this TEST app")
            pointer = self._read_pointer()
            self._pointer = pointer

    def _read_pointer(self) -> bytes:
        reg = self._registration
        raw = read_windows_test_active_app_config(reg.capture_root, reg.slot)

        def unique(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError("ambiguous TEST application pointer")
                value[key] = item
            return value

        pointer = json.loads(raw, object_pairs_hook=unique)
        if (type(pointer) is not dict or pointer.get("current_site") != reg.site_alias
                or pointer.get("active_site_id", "") not in ("", reg.site_alias)):
            raise ValueError("Syslog receipt evidence site no longer matches")
        return raw

    def close(self) -> None:
        self._closed.set()

    def read(self) -> VerifiedWindowsTestCrash:
        if not self._reading.acquire(blocking=False):
            raise BlockingIOError("TEST Syslog evidence verification already running")
        try:
            self._no_unrelated_configuration()
            if self._closed.is_set() or self._pointer is None or self._read_pointer() != self._pointer:
                raise ValueError("Syslog receipt evidence scope changed")
            reg = self._registration
            with probe_private_windows_capture(reg.capture_root, reg.slot, leaf="1.raw") as identity:
                if identity != self._identity:
                    raise ValueError("Syslog receipt evidence object replaced")
                # SQLite is opened only against the verifier's exclusive analysis copy.
                report = verify_windows_test_crash_receipts(reg.capture_root, reg.slot, reg.stream)
            if self._closed.is_set() or self._read_pointer() != self._pointer:
                raise ValueError("Syslog receipt evidence scope changed during read")
            return report
        finally:
            self._reading.release()
