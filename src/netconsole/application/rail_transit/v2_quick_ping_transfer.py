"""Trusted private TEST handoff of enrolled Quick Ping child-output observations; Raw only."""

from __future__ import annotations

import re
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
from uuid import UUID

from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT
from netconsole.core.v2_collection_engine import DurableReceipt
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, TargetRole
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingOutputScope, quick_ping_source_id
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_batch_transfer_adoption import restore_batch
from netconsole.storage.v2_generation_seal import GenerationSeal
from netconsole.storage.v2_sealed_transfer import (
    MAX_RECEIVER_RECORDS, SealedTransferPin, read_sealed_batch, read_single_sealed_transfer,
)
from netconsole.storage.v2_single_transfer_adoption import restore_single


@dataclass(frozen=True, slots=True)
class QuickPingOriginPin:
    """Independent sender receipt/target pins, never derived from the incoming ZIP."""
    observation: ObservationKey
    raw: RawObject
    scope: QuickPingOutputScope
    host_received_ns: int

    def __post_init__(self) -> None:
        if (type(self.observation) is not ObservationKey or type(self.raw) is not RawObject
                or type(self.scope) is not QuickPingOutputScope):
            raise ValueError("trusted Quick Ping receipt and origin required")
        stream, scope = self.observation.stream, self.scope
        if (self.raw.site_id != stream.site_id or not 0 < self.raw.byte_length <= FPING_OUTPUT_LIMIT
                or type(self.host_received_ns) is not int or not 0 <= self.host_received_ns < 2**63
                or not isinstance(scope.site_alias, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", scope.site_alias)
                or type(scope.mr_id) is not str or not scope.mr_id.strip() or len(scope.mr_id) > 256
                or type(scope.target_ip) is not str or str(IPv4Address(scope.target_ip)) != scope.target_ip
                or scope.address_role not in ("PRIMARY", "BACKUP")
                or scope.run_id != "quick-ping-" + UUID(stream.session_id).hex
                or quick_ping_source_id(stream.site_id, scope) != stream.source_id):
            raise ValueError("Quick Ping source, site, role, run, clock or raw pin mismatch")


def adopt_quick_ping_output(
    staged: Path, *, site_alias: str, site_uuid: str, archive_pin: SealedTransferPin, origin: QuickPingOriginPin,
) -> DurableReceipt:
    """Restore original combined stdout/stderr; no decode, History write or network access.

    Only the enrolled legacy site alias/UUID and independent target pins authorize adoption.
    Even valid JSON stays process output. This does not claim an ICMP frame or a parsed sample.
    """
    report, item = _validated_output(staged, site_alias, site_uuid, archive_pin, origin, "fping_combined_output")
    sink = FileReceiptSink(staged.parent.parent / "v2-capture", archive_pin.stream)
    restore_single(sink, item, report.seal)
    return sink.inspect_receipt(item.key, max_bytes=origin.raw.byte_length).receipt


def _validated_output(staged, site_alias, site_uuid, archive_pin, origin, selector):
    if (type(origin) is not QuickPingOriginPin or type(archive_pin) is not SealedTransferPin
            or archive_pin.stream != origin.observation.stream or site_alias != origin.scope.site_alias
            or site_uuid != archive_pin.stream.site_id):
        raise ValueError("receiver does not own this Quick Ping site and stream")
    report, item = read_single_sealed_transfer(staged, expected=archive_pin, byte_limit=origin.raw.byte_length)
    _check_record(item, origin, selector)
    return report, item


def _check_record(item, origin, selector):
    if (item.key != origin.observation or item.selector != selector or item.attempt != 1
            or item.capture.role is not TargetRole(origin.scope.address_role)
            or item.capture.format is not CaptureFormat.PROCESS_OUTPUT_BYTES
            or item.host_received_ns != origin.host_received_ns
            or RawObject.from_bytes(origin.raw.site_id, item.capture.payload) != origin.raw):
        raise ValueError("Quick Ping typed receipt differs from the trusted origin")


def adopt_quick_ping_batch(
    staged: Path, *, site_alias: str, site_uuid: str, archive_pin: SealedTransferPin,
    origins: tuple[QuickPingOriginPin, ...],
) -> GenerationSeal:
    """Raw only. Independently enroll every untimed record for one target and one source generation."""
    report, items = _validated_batch(staged, site_alias, site_uuid, archive_pin, origins, "fping_combined_output")
    sink = FileReceiptSink(staged.parent.parent / "v2-capture", archive_pin.stream)
    return restore_batch(sink, items, report.seal)


def _validated_batch(staged, site_alias, site_uuid, archive_pin, origins, selector):
    if (type(archive_pin) is not SealedTransferPin or type(origins) is not tuple
            or not 2 <= len(origins) <= MAX_RECEIVER_RECORDS or site_uuid != archive_pin.stream.site_id
            or any(type(o) is not QuickPingOriginPin for o in origins)):
        raise ValueError("explicit site, stream and finite ordered Quick Ping pins required")
    first = origins[0]
    for i, origin in enumerate(origins):
        if (origin.observation.stream != archive_pin.stream or origin.scope.site_alias != site_alias
                or origin.scope != first.scope or origin.observation.sequence != first.observation.sequence + i):
            raise ValueError("Quick Ping pins must describe one contiguous ordered target stream")
    report, items = read_sealed_batch(staged, expected=archive_pin, count=len(origins),
                                      byte_limit=sum(o.raw.byte_length for o in origins))
    for item, origin in zip(items, origins, strict=True):
        _check_record(item, origin, selector)
    return report, items
