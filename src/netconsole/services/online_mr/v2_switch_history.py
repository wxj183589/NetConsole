"""Isolated V2 receipt bridge for Online MR's periodic switch-history task."""
from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Event

from netconsole.core.v2_collection_engine import Capture, CollectionEngine, CollectionMode, CollectionProgress, Limits
from netconsole.core.v2_identity_contract import (
    MAX_SAFE_INTEGER, CaptureFormat, DeviceKey, StreamKey, TargetRole, _num,
)
from netconsole.services.online_mr.collection_commands import TASK_COMMANDS
from netconsole.storage.v2_collection_file_raw import FileReceiptSink

_COMMANDS = TASK_COMMANDS["switch_history"]
_SELECTORS = ("switch_history_clock", "switch_history")
_MAX_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class MrHistoryBinding:
    """Explicit local product selection mapped to already-adopted V2 identities."""

    product_site: str
    product_device_id: int
    device: DeviceKey
    primary: StreamKey
    backup: StreamKey

    def __post_init__(self) -> None:
        if (type(self.product_site) is not str or not 0 < len(self.product_site) <= 128
                or Path(self.product_site).name != self.product_site or self.product_site in {".", ".."}
                or "/" in self.product_site or "\\" in self.product_site):
            raise ValueError("invalid pinned product site")
        _num(self.product_device_id)
        if (type(self.device) is not DeviceKey or type(self.primary) is not StreamKey
                or type(self.backup) is not StreamKey):
            raise ValueError("typed V2 device and two streams required")
        p, b = self.primary, self.backup
        if (p.site_id != self.device.site_id or b.site_id != p.site_id or p.source_id == b.source_id
                or p.session_id != b.session_id or p.generation_id != b.generation_id):
            raise ValueError("PRIMARY/BACKUP need separate sources in the same site and run")


class MrV2CaptureBlocked(RuntimeError):
    """The legacy projection must not continue without its required raw receipts."""


class MrScopedCapture:
    """TEST-only stream adoption for one product device and collection run."""

    def __init__(self, root: Path, binding: MrHistoryBinding) -> None:
        if type(binding) is not MrHistoryBinding:
            raise ValueError("explicit MR scope binding required")
        self.binding = binding
        self._sinks = {
            TargetRole.PRIMARY: FileReceiptSink(root, binding.primary),
            TargetRole.BACKUP: FileReceiptSink(root, binding.backup),
        }
        self._started = False

    def begin(self, product_site: str, product_device_id: int | None, active_root: Path) -> None:
        if (self._started or product_site != self.binding.product_site
                or type(product_device_id) is not int or product_device_id != self.binding.product_device_id):
            raise MrV2CaptureBlocked("MR V2 capture requires the pinned site and device, once per run")
        for role, sink in self._sinks.items():
            sink._guard()
            if active_root != Path(os.environ["NETCONSOLE_DATA_ROOT"]):
                raise MrV2CaptureBlocked("MR V2 runtime does not match its TEST data root")
            # A one-writer claim for each stream survives even pre-first-receipt exits.
            # Keep its operator-supplied provenance outside the raw scanner directory.
            with sink._validated():
                with os.scandir(sink.stream_root) as files:
                    if any(e.name != ".capture.lock" for e in files):
                        raise MrV2CaptureBlocked("MR V2 capture requires unused stream generations")
                claim = sink.root / f".mr-c07-{sink.stream_root.name}.json"
                try:
                    fd = os.open(claim, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                except FileExistsError as exc:
                    raise MrV2CaptureBlocked("MR V2 stream generation already claimed") from exc
                with os.fdopen(fd, "w", encoding="utf-8") as writer:
                    json.dump(dict(binding=asdict(self.binding), role=role.value), writer, ensure_ascii=True)
                    writer.flush()
                    os.fsync(writer.fileno())
                parent = os.open(sink.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.fsync(parent)
                finally:
                    os.close(parent)
        self._started = True

class MrSwitchHistoryCapture(MrScopedCapture):
    """Single caller and lifecycle, with fresh, empty generation per product run."""

    def __init__(self, root: Path, binding: MrHistoryBinding) -> None:
        super().__init__(root, binding)
        self._sequence = dict.fromkeys(self._sinks, 1)
        self._engine = CollectionEngine(Limits(concurrent=1, max_response_bytes=_MAX_BYTES, max_steps=2))
        self.last_progress: CollectionProgress | None = None

    def acquire(self, role: TargetRole, command_timeout: int, stop: Event,
                read_text: Callable[[str, int], str]) -> tuple[CollectionProgress, tuple[str, ...]]:
        if not self._started or type(role) is not TargetRole or role not in self._sinks or not callable(read_text):
            raise MrV2CaptureBlocked("MR V2 requires the actual successful connection's address role")
        if type(command_timeout) is not int or not 1 <= command_timeout <= 300:
            raise MrV2CaptureBlocked("MR V2 command timeout is not bounded")
        sink = self._sinks[role]
        try:
            sink._guard()
        except (ValueError, OSError) as exc:
            raise MrV2CaptureBlocked("MR V2 isolated capture authority unavailable") from exc
        first = self._sequence[role]
        if first > MAX_SAFE_INTEGER - 1:
            raise MrV2CaptureBlocked("MR V2 capture sequence exhausted")
        # Reserve both planned observations; a failed response leaves a hole, not
        # a fabricated empty observation. A reconnect uses another poll window.
        self._sequence[role] += 2
        legacy_text: list[str] = []
        invalid_response = False

        def read(selector, remaining, _stop):
            nonlocal invalid_response
            try:
                text = read_text(_COMMANDS[_SELECTORS.index(selector)], min(command_timeout, max(1, int(remaining))))
            except MrV2CaptureBlocked:
                invalid_response = True
                raise
            if type(text) is not str or len(text) > _MAX_BYTES:
                invalid_response = True
                raise ValueError("invalid decoded response or oversized text")
            try:
                raw = text.encode("utf-8", errors="strict")
            except UnicodeError:
                invalid_response = True
                raise
            if len(raw) > _MAX_BYTES:
                invalid_response = True
                raise ValueError("decoded UTF-8 text above capture bound")
            legacy_text.append(text)
            return Capture(raw, CaptureFormat.CLI_RESPONSE_TEXT, role)

        self.last_progress = self._engine.execute(
            CollectionMode.COLLECT_ONLY, stream=sink.stream, stop=stop, timeout_s=2 * command_timeout + 2,
            selectors=_SELECTORS, first_sequence=first, acquire=read, persist=sink.commit,
        )
        if invalid_response:
            raise MrV2CaptureBlocked("MR V2 decoded response invalid or above capture byte bound")
        return self.last_progress, tuple(legacy_text)
