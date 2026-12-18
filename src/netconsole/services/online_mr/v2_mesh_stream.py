"""Fence and retain decoded fragments from the actual vehicle MR MESH repeat stream."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from time import time_ns

from netconsole.core.v2_collection_engine import Capture, Received
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, TargetRole
from netconsole.services.online_mr.collection_commands import repeat_command_group
from netconsole.services.online_mr.v2_switch_history import MrHistoryBinding, MrScopedCapture, MrV2CaptureBlocked

SELECTOR = "vehicle_mesh_repeat_fragment"
_MAX_FRAGMENT = 64 * 1024
_MAX_GENERATION_BYTES = 16 * 1024 * 1024
_MAX_GENERATION_FRAGMENTS = 4096


class MrMeshStreamCapture(MrScopedCapture):
    """One finite interactive stream per generation; no unsupervised rollover."""

    def __init__(self, root: Path, binding: MrHistoryBinding) -> None:
        super().__init__(root, binding)
        self._role: TargetRole | None = None
        self.confirmed_fragments = self.confirmed_bytes = 0

    def bind(self, role: TargetRole, protocol: str, commands: tuple[str, ...], configured_interval: int):
        if not self._started or self._role is not None or type(role) is not TargetRole or role not in self._sinks:
            raise MrV2CaptureBlocked("MESH V2 needs a known address role in a fresh run")
        if (type(protocol) is not str or protocol not in {"ssh", "telnet"}
                or type(configured_interval) is not int or not 1 <= configured_interval <= 3600
                or commands != repeat_command_group("mesh_link", interval=configured_interval)):
            raise MrV2CaptureBlocked("Unsupported MESH V2 repeat configuration")
        sink = self._sinks[role]
        try:
            sink.register_source_descriptor({
                "source_profile": "online_mr_vehicle_mesh_repeat_v1",
                "source_format": CaptureFormat.CLI_STREAM_FRAGMENT.value,
                "product_site": self.binding.product_site,
                "product_device_id": self.binding.product_device_id,
                "device": asdict(self.binding.device),
                "address_role": role.value,
                "transport": protocol,
                "command_group": list(commands),
                "encoding": "utf-8",
            })
        except (OSError, ValueError) as exc:
            raise MrV2CaptureBlocked("MESH V2 source descriptor not durable") from exc
        self._role = role

        def receive(fragment: object) -> None:
            # Netmiko's read_channel returns decoded text (not transport bytes);
            # arbitrary bytes, line boundaries and command completion are not inferred.
            collected_at = time_ns()
            if type(fragment) is not str or not fragment or len(fragment) > _MAX_FRAGMENT:
                raise MrV2CaptureBlocked("MESH V2 fragment type or size unsupported")
            try:
                raw = fragment.encode("utf-8", errors="strict")
            except UnicodeError as exc:
                raise MrV2CaptureBlocked("MESH V2 fragment cannot be encoded losslessly") from exc
            if (len(raw) > _MAX_FRAGMENT or self.confirmed_fragments >= _MAX_GENERATION_FRAGMENTS
                    or self.confirmed_bytes + len(raw) > _MAX_GENERATION_BYTES):
                raise MrV2CaptureBlocked("MESH V2 raw capture capacity exhausted")
            key = ObservationKey(sink.stream, 1 + self.confirmed_fragments)
            item = Received(key, SELECTOR, 1, Capture(raw, CaptureFormat.CLI_STREAM_FRAGMENT, role), collected_at)
            try:
                receipt = sink.commit(item)
            except (OSError, ValueError) as exc:
                raise MrV2CaptureBlocked("MESH V2 fragment receipt not confirmed") from exc
            if (receipt.key != key or receipt.replayed
                    or receipt.raw != RawObject.from_bytes(sink.stream.site_id, raw)):
                raise MrV2CaptureBlocked("MESH V2 fragment receipt does not match observation")
            self.confirmed_fragments += 1
            self.confirmed_bytes += len(raw)

        return receive

    def seal(self):
        if self._role is None:
            raise MrV2CaptureBlocked("MESH V2 has no confirmed source to seal")
        try:
            return self._sinks[self._role].seal(first_sequence=1, confirmed_count=self.confirmed_fragments)
        except (OSError, ValueError) as exc:
            raise MrV2CaptureBlocked("MESH V2 finite capture seal failed verification") from exc
