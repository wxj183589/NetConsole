"""Bounded Online MR decoded repeat fragments, prior to any legacy normalization."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from time import time_ns
from typing import ClassVar

from netconsole.core.v2_collection_engine import Capture, Received
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, StreamKey, TargetRole
from netconsole.services.online_mr.collection_commands import repeat_command_group
from netconsole.services.online_mr.v2_switch_history import MrHistoryBinding, MrScopedCapture, MrV2CaptureBlocked
from netconsole.storage.v2_collection_file_raw import FileReceiptSink, _wire
from netconsole.storage.v2_generation_seal import GenerationSeal
from netconsole.storage.v2_sealed_transfer import RegisteredShardProfile

SELECTOR = "vehicle_mesh_repeat_fragment"  # Existing C07b profile remains unchanged.
_CHANNEL_BUSY_SELECTOR = "vehicle_channel_busy_repeat_fragment"
_MAX_FRAGMENT = 64 * 1024
_MAX_GENERATION_BYTES = 16 * 1024 * 1024
_MAX_GENERATION_FRAGMENTS = 4096


@dataclass(frozen=True, slots=True)
class MrRepeatShardOrigin:
    """Explicit enrolled device, lane and successful route; never inferred from an inbox ZIP."""

    binding: MrHistoryBinding
    task: str
    role: TargetRole
    protocol: str
    interval: int
    radio: int | None = None

    def __post_init__(self) -> None:
        if (type(self.binding) is not MrHistoryBinding or type(self.task) is not str
                or self.task not in ("mesh_link", "channel_busy") or type(self.role) is not TargetRole
                or self.role not in (TargetRole.PRIMARY, TargetRole.BACKUP)
                or type(self.protocol) is not str or self.protocol not in ("ssh", "telnet")
                or type(self.interval) is not int or not 1 <= self.interval <= 3600
                or (self.task == "mesh_link" and self.radio is not None)
                or (self.task == "channel_busy" and (type(self.radio) is not int or not 1 <= self.radio <= 3))):
            raise ValueError("registered Online MR repeat route and configuration required")

    @property
    def stream(self) -> StreamKey:
        return self.binding.primary if self.role is TargetRole.PRIMARY else self.binding.backup

    @property
    def selector(self) -> str:
        return SELECTOR if self.task == "mesh_link" else _CHANNEL_BUSY_SELECTOR

    @property
    def commands(self) -> tuple[str, ...]:
        return repeat_command_group(self.task, interval=self.interval, radio_id=self.radio or 1)

    def _descriptor(self) -> dict:
        return {
            "source_profile": f"online_mr_vehicle_{'mesh' if self.task == 'mesh_link' else 'channel_busy'}_repeat_v1",
            "source_format": CaptureFormat.CLI_STREAM_FRAGMENT.value,
            "product_site": self.binding.product_site,
            "product_device_id": self.binding.product_device_id,
            "device": asdict(self.binding.device),
            "address_role": self.role.value,
            "transport": self.protocol,
            "command_group": list(self.commands),
            "encoding": "utf-8",
        }

    def _profile(self) -> RegisteredShardProfile:
        return RegisteredShardProfile(
            _wire({"stream": asdict(self.stream), "metadata": self._descriptor()}),
            self.selector, CaptureFormat.CLI_STREAM_FRAGMENT, self.role,
            _MAX_GENERATION_FRAGMENTS, _MAX_FRAGMENT, _MAX_GENERATION_BYTES, require_utf8=True,
        )


class _MrRepeatStreamCapture(MrScopedCapture):
    """One finite interactive stream per run; no auto-failover within a generation."""

    task: ClassVar[str]

    def __init__(self, root: Path, binding: MrHistoryBinding) -> None:
        super().__init__(root, binding)
        self._bound: MrRepeatShardOrigin | None = None
        self._completed_seal: GenerationSeal | None = None
        self.confirmed_fragments = self.confirmed_bytes = 0

    def begin(self, product_site: str, product_device_id: int | None, active_root: Path) -> None:
        if active_root.parent != self._sinks[TargetRole.PRIMARY].root.parent:
            raise MrV2CaptureBlocked("MR V2 repeat stream must belong to the active private TEST run")
        super().begin(product_site, product_device_id, active_root)

    def bind(
        self, role: TargetRole, protocol: str, commands: tuple[str, ...], configured_interval: int,
        *, radio: int | None = None,
    ) -> Callable[[object], None]:
        if not self._started or self._bound is not None:
            raise MrV2CaptureBlocked("MR V2 repeat requires a known address role in a fresh run")
        try:
            origin = MrRepeatShardOrigin(self.binding, self.task, role, protocol, configured_interval, radio)
        except ValueError as exc:
            raise MrV2CaptureBlocked("Unsupported MR V2 repeat configuration") from exc
        if commands != origin.commands:
            raise MrV2CaptureBlocked("Unsupported MR V2 repeat command group")
        sink = self._sinks[role]
        try:
            sink.register_source_descriptor(origin._descriptor())
        except (OSError, ValueError) as exc:
            raise MrV2CaptureBlocked("MR V2 repeat source descriptor not durable") from exc
        self._bound = origin

        def receive(fragment: object) -> None:
            # Netmiko read_channel returns decoded text. Boundaries do not
            # identify complete commands, wire packets or independent MESH facts.
            collected_at = time_ns()
            if type(fragment) is not str or not fragment or len(fragment) > _MAX_FRAGMENT:
                raise MrV2CaptureBlocked("MR V2 repeat fragment type or size unsupported")
            try:
                raw = fragment.encode("utf-8", errors="strict")
            except UnicodeError as exc:
                raise MrV2CaptureBlocked("MR V2 repeat fragment cannot be encoded losslessly") from exc
            if (len(raw) > _MAX_FRAGMENT or self.confirmed_fragments >= _MAX_GENERATION_FRAGMENTS
                    or self.confirmed_bytes + len(raw) > _MAX_GENERATION_BYTES):
                raise MrV2CaptureBlocked("MR V2 repeat raw capture capacity exhausted")
            key = ObservationKey(sink.stream, 1 + self.confirmed_fragments)
            item = Received(
                key, origin.selector, 1, Capture(raw, CaptureFormat.CLI_STREAM_FRAGMENT, role), collected_at,
            )
            try:
                receipt = sink.commit(item)
            except (OSError, ValueError) as exc:
                raise MrV2CaptureBlocked("MR V2 repeat fragment receipt not confirmed") from exc
            if (receipt.key != key or receipt.replayed
                    or receipt.raw != RawObject.from_bytes(sink.stream.site_id, raw)):
                raise MrV2CaptureBlocked("MR V2 repeat fragment receipt does not match observation")
            self.confirmed_fragments += 1
            self.confirmed_bytes += len(raw)

        return receive

    def seal(self) -> GenerationSeal:
        if self._bound is None or not self.confirmed_fragments:
            raise MrV2CaptureBlocked("MR V2 repeat has no confirmed fragments to seal")
        try:
            return self._sinks[self._bound.role].seal(first_sequence=1, confirmed_count=self.confirmed_fragments)
        except (OSError, ValueError) as exc:
            raise MrV2CaptureBlocked("MR V2 finite capture seal failed verification") from exc

    def _confirm_product_stop(self, seal: GenerationSeal) -> None:
        # The actual worker calls this only after it drains, the sink seals and
        # the product commits normal STOPPED, never on manual open of old Raw.
        self._completed_seal = seal

    def _completed_handoff(self) -> tuple[FileReceiptSink, MrRepeatShardOrigin, GenerationSeal]:
        if self._bound is None or self._completed_seal is None:
            raise MrV2CaptureBlocked("MR V2 repeat product has no normally stopped handoff")
        return self._sinks[self._bound.role], self._bound, self._completed_seal


class MrMeshStreamCapture(_MrRepeatStreamCapture):
    """Existing C07b MESH source (not the AC Mesh-Link source)."""

    task = "mesh_link"


class MrChannelBusyStreamCapture(_MrRepeatStreamCapture):
    """Separate opt-in Channel Busy stream, not historical text or MESH."""

    task = "channel_busy"
