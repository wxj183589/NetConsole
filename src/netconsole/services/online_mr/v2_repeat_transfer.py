"""Private, independent C14 handoff of existing Online MR repeat Raw only."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from netconsole.core.v2_identity_contract import DeviceKey
from netconsole.services.online_mr.v2_mesh_stream import MrChannelBusyStreamCapture, MrMeshStreamCapture, MrRepeatShardOrigin
from netconsole.storage.v2_sealed_transfer import (
    SealedTransferPin, SealedTransferReport, export_sealed_transfer, verify_sealed_transfer,
)


@dataclass(frozen=True, slots=True)
class MrRepeatHandoff:
    """Sender material to communicate independently of the archive. Not a signature."""

    origin: MrRepeatShardOrigin
    report: SealedTransferReport


def export_native_mr_repeat(
    capture: MrMeshStreamCapture | MrChannelBusyStreamCapture, destination: Path,
) -> MrRepeatHandoff:
    """Require the actual current product's completed capture, not a bare prefix or caller-created seal."""
    if type(capture) not in (MrMeshStreamCapture, MrChannelBusyStreamCapture):
        raise ValueError("native Online MR sender capture required")
    sink, origin, seal = capture._completed_handoff()
    report = export_sealed_transfer(sink, destination, expected_seal=seal, shard=origin._profile())
    return MrRepeatHandoff(origin, report)


def verify_native_mr_repeat(
    staged: Path, *, site_alias: str, device: DeviceKey, registered: MrRepeatShardOrigin, expected: SealedTransferPin,
) -> SealedTransferReport:
    """Verify one independently enrolled shard, read only; no packet, sample, device timing or completeness inference."""
    if (type(registered) is not MrRepeatShardOrigin or type(expected) is not SealedTransferPin
            or type(device) is not DeviceKey or device != registered.binding.device
            or site_alias != registered.binding.product_site or registered.stream != expected.stream):
        raise ValueError("receiver needs an independently registered Online MR device, site and repeat lane")
    return verify_sealed_transfer(staged, expected=expected, shard=registered._profile())
