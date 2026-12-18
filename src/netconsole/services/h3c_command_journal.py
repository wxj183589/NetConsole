"""Isolated V2-C sink for the product H3C adapter. Never enabled by default.

One bounded artifact atomically commits metadata and its associated decoded text.
No fabricated V2 UUIDs: site/session/device are scoped product keys until bound.
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from netconsole.core.atomic_file import atomic_write_bytes
from netconsole.core.command_observation import (
    CommandObservation,
    CommandSink,
    CommandSinkFactory,
)
from netconsole.core.paths import PathResolver
from netconsole.core.interprocess_lock import interprocess_file_lock
from netconsole.services.v2_raw_response_store import (
    MAX_RESPONSE_BYTES,
    require_isolated_raw_workspace,
    ensure_private_raw_directory,
    sync_raw_directory,
)

MAX_HEADER = 8192
PROFILE = "h3c_comware_trackside_v1"
_MAGIC = b"NC-H3C-RESPONSE-1\n"


def _encode(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=True, separators=(",", ":"), sort_keys=True
    ).encode("ascii")


def _scope(site: str, session: str, device: str) -> dict[str, str]:
    values = {"site_key": site, "session_key": session, "device_uuid": device}
    if any(
        type(v) is not str or not v.strip() or len(v) > 256 for v in values.values()
    ):
        raise ValueError("missing or oversized product identity")
    return values


class IsolatedH3CJournal:
    """Private POSIX sandbox, durable single-command acknowledgements, cooperative writers."""

    def __init__(self, workspace: Path) -> None:
        require_isolated_raw_workspace(workspace)
        self.workspace = workspace
        self.root = workspace / "v2c-h3c-commands"
        ensure_private_raw_directory(self.root)
        # Ensure the containing directory links also survive a process/host stop.
        current = self.root
        while True:
            sync_raw_directory(current)
            if current == Path("/tmp"):
                break
            current = current.parent

    def _path(self, scope: dict[str, str], sequence: int) -> Path:
        require_isolated_raw_workspace(self.workspace)
        ensure_private_raw_directory(self.root)
        return self.root / self._filename(scope, sequence)

    @staticmethod
    def _filename(scope: dict[str, str], sequence: int) -> str:
        if type(sequence) is not int or not 1 <= sequence <= 4:
            raise ValueError("unexpected H3C trackside command sequence")
        return sha256(_encode(scope)).hexdigest() + f"-{sequence}.response"

    @staticmethod
    def _read_bytes(path: Path) -> bytes:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            bound = MAX_RESPONSE_BYTES + MAX_HEADER + 100
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > bound:
                raise ValueError("invalid H3C capture artifact")
            data = f.read(bound + 1)
            if len(data) != st.st_size:
                raise ValueError("H3C capture changed during read")
            return data

    def bind(self, site: str, session: str, device: str) -> CommandSink:
        scope = _scope(site, session, device)

        def commit(event: CommandObservation) -> None:
            path = self._path(scope, event.sequence)
            data = (
                b""
                if event.text is None
                else event.text.encode("utf-8", errors="strict")
            )
            if len(data) > MAX_RESPONSE_BYTES:
                raise ValueError("CLI response exceeds storage limit")
            metadata = asdict(event)
            del metadata["text"]
            head = _encode(
                {
                    **scope,
                    "profile": PROFILE,
                    "event": metadata,
                    "encoding": "utf-8",
                    "has_text": event.text is not None,
                    "byte_length": len(data),
                    "sha256": sha256(data).hexdigest()
                    if event.text is not None
                    else None,
                }
            )
            if len(head) > MAX_HEADER:
                raise ValueError("oversized CLI event metadata")
            encoded = head + b"\n" + data
            artifact = (
                _MAGIC + sha256(encoded).hexdigest().encode("ascii") + b"\n" + encoded
            )
            lock = self.root / ".publish.lock"
            try:
                info = lock.lstat()
            except FileNotFoundError:
                pass
            else:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("invalid command journal lock")
            with interprocess_file_lock(lock, timeout_seconds=10):
                try:
                    old = self._read_bytes(path)
                except FileNotFoundError:
                    atomic_write_bytes(path, artifact)
                else:
                    if old != artifact:
                        raise ValueError("immutable command evidence conflict")
                sync_raw_directory(self.root)

        return commit

    def read(
        self, site: str, session: str, device: str, sequence: int
    ) -> CommandObservation:
        return self.read_existing(self.workspace, site, session, device, sequence)

    @classmethod
    def read_existing(
        cls, workspace: Path, site: str, session: str, device: str, sequence: int
    ) -> CommandObservation:
        """Verify a completed publication; never mkdir, create a lock, sync or clean up."""
        require_isolated_raw_workspace(workspace)
        root = workspace / "v2c-h3c-commands"
        require_isolated_raw_workspace(root)
        scope = _scope(site, session, device)
        raw = cls._read_bytes(root / cls._filename(scope, sequence))
        if not raw.startswith(_MAGIC):
            raise ValueError("unknown command evidence format")
        digest, encoded = raw[len(_MAGIC) :].split(b"\n", 1)
        if digest != sha256(encoded).hexdigest().encode("ascii"):
            raise ValueError("command evidence checksum mismatch")
        header, data = encoded.split(b"\n", 1)
        if len(header) > MAX_HEADER or len(data) > MAX_RESPONSE_BYTES:
            raise ValueError("oversized command evidence")
        info = json.loads(header)
        if (
            any(info[k] != v for k, v in scope.items())
            or info["profile"] != PROFILE
            or info["event"]["sequence"] != sequence
            or info["encoding"] != "utf-8"
            or info["byte_length"] != len(data)
            or (not info["has_text"] and data)
            or info["sha256"]
            != (sha256(data).hexdigest() if info["has_text"] else None)
        ):
            raise ValueError("command evidence identity or payload mismatch")
        return CommandObservation(
            **info["event"], text=data.decode() if info["has_text"] else None
        )


def isolated_factory_from_environment(
    paths: PathResolver,
    site: str,
    database_path: Path,
) -> CommandSinkFactory | None:
    """Actual product opt-in; both a site pin and isolated product DataRoot are required."""
    from netconsole.core.runtime_environment import repository_workspace_root
    from netconsole.core.test_storage import safe_path

    root = os.environ.get("NETCONSOLE_V2_H3C_CAPTURE_ROOT")
    pin = os.environ.get("NETCONSOLE_V2_H3C_SITE_KEY")
    if root is None and pin is None:
        return None
    active = os.environ.get("NETCONSOLE_DATA_ROOT")
    if (
        not root
        or not site
        or pin != site
        or not active
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
    ):
        raise ValueError(
            "explicit isolated capture configuration and matching product site required"
        )
    active_base = safe_path(
        repository_workspace_root() / "test-data" / "NetConsole" / "_runs"
    )
    active_root = safe_path(Path(active))
    if (
        active_root != paths.data_root
        or not active_root.is_relative_to(active_base)
        or len(active_root.relative_to(active_base).parts) < 3
    ):
        raise ValueError("isolated product DataRoot required")
    expected = safe_path(paths.site_db_path(site))
    if (
        not expected.is_relative_to(active_root)
        or expected != safe_path(database_path)
        or Path(site).name != site
        or site in {".", ".."}
    ):
        raise ValueError(
            "capture source does not match the isolated product site database"
        )
    journal = IsolatedH3CJournal(Path(root))

    def bind(bound_site: str, session: str, device: str) -> CommandSink:
        if bound_site != pin:
            raise ValueError("command evidence site does not match runtime pin")
        return journal.bind(bound_site, session, device)

    return bind
