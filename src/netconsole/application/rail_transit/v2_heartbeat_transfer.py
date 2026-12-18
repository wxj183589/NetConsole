"""Typed, private TEST handoff of one complete C05 collector shard, Raw only."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from ipaddress import ip_address
from pathlib import Path
from typing import ClassVar

from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.core.v2_identity_contract import CaptureFormat, StreamKey, TargetRole
from netconsole.services.ground_unattended.heartbeat_v2 import (
    HEARTBEAT_TEST_PAYLOAD_BYTES, HEARTBEAT_TEST_RECEIPTS, UNTIMED_HEARTBEAT_SELECTOR, HeartbeatRoster,
    heartbeat_shard_descriptor, heartbeat_shard_source,
)
from netconsole.storage.v2_collection_file_raw import FileReceiptSink, _wire
from netconsole.storage.v2_heartbeat_timing_witness import TIMED_HEARTBEAT_SELECTOR
from netconsole.storage.v2_sealed_transfer import (
    RegisteredShardProfile, SealedTransferPin, SealedTransferReport, export_sealed_transfer, verify_sealed_transfer,
)


@dataclass(frozen=True, slots=True)
class HeartbeatShardOrigin:
    """Roster and generation from the trusted C05 registration, never incoming ZIP fields."""

    site_alias: str
    stream: StreamKey
    roster: HeartbeatRoster
    _timed: ClassVar[bool] = False

    def __post_init__(self) -> None:
        if (type(self.site_alias) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", self.site_alias)
                or type(self.stream) is not StreamKey or type(self.roster) is not tuple
                or not 1 <= len(self.roster) <= 32):
            raise ValueError("explicit C05 site, stream and finite roster required")
        ip_keys = set()
        for target in self.roster:
            if type(target) is not tuple or len(target) != 3:
                raise ValueError("typed Heartbeat roster entries required")
            ip, mr, role = target
            if (type(ip) is not str or not 0 < len(ip) <= 64
                    or type(mr) is not str or not mr.strip() or len(mr) > 256
                    or type(role) is not str or role not in ("PRIMARY", "BACKUP", "UNKNOWN")):
                raise ValueError("malformed Heartbeat roster entry")
            address = ip_address(ip)
            if address in ip_keys:
                raise ValueError("ambiguous Heartbeat roster address")
            ip_keys.add(address)
        if heartbeat_shard_source(self.stream.site_id, self.roster, timed=self._timed) != self.stream.source_id:
            raise ValueError("Heartbeat roster differs from the registered source identity")

    def _profile(self) -> RegisteredShardProfile:
        metadata = heartbeat_shard_descriptor(self.site_alias, CollectionMode.COLLECT_ONLY, self.roster, timed=self._timed)
        return RegisteredShardProfile(
            _wire({"stream": asdict(self.stream),
                   "metadata": metadata}),
            TIMED_HEARTBEAT_SELECTOR if self._timed else UNTIMED_HEARTBEAT_SELECTOR,
            CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.UNKNOWN,
            HEARTBEAT_TEST_RECEIPTS, FPING_OUTPUT_LIMIT, HEARTBEAT_TEST_PAYLOAD_BYTES, require_single_lf=True,
        )


@dataclass(frozen=True, slots=True)
class TimedHeartbeatShardOrigin(HeartbeatShardOrigin):
    """Distinct lifetime, descriptor and selector. It is not an upgraded F13 capture."""

    _timed: ClassVar[bool] = True


def export_native_heartbeat_shard(
    sender: FileReceiptSink, *, registered: HeartbeatShardOrigin, destination: Path,
) -> SealedTransferReport:
    """Export only a complete, already durably sealed COLLECT_ONLY generation."""
    if type(sender) is not FileReceiptSink or type(registered) is not HeartbeatShardOrigin or sender.stream != registered.stream:
        raise ValueError("export requires a trusted capture-side Heartbeat shard")
    return export_sealed_transfer(sender, destination, shard=registered._profile())


def verify_native_heartbeat_shard(
    staged: Path, *, site_alias: str, site_uuid: str, registered: HeartbeatShardOrigin, expected: SealedTransferPin,
) -> SealedTransferReport:
    """Verify independent origin and hashes, streaming without extraction or parsing.

    The roster is registration evidence only. An individual record is unparsed
    combined child output with UNKNOWN role. Returns no GAP or availability claim.
    """
    if (type(registered) is not HeartbeatShardOrigin or type(expected) is not SealedTransferPin
            or registered.stream != expected.stream or site_alias != registered.site_alias
            or site_uuid != registered.stream.site_id):
        raise ValueError("receiver Heartbeat site and exact shard enrollment required")
    return verify_sealed_transfer(staged, expected=expected, shard=registered._profile())
