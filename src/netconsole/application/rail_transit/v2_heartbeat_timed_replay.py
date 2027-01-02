"""Bounded read-only qualification of explicitly witnessed native Heartbeat records."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from netconsole.application.rail_transit.v2_heartbeat_transfer import TimedHeartbeatShardOrigin
from netconsole.application.rail_transit.v2_quick_ping_context import _strict_object
from netconsole.core.ping.fping_v5_parser import parse_fping_v5_json_line
from netconsole.core.v2_collection_engine import Received
from netconsole.core.v2_heartbeat_shard_contract import HeartbeatRoster
from netconsole.core.v2_identity_contract import ObservationKey, RawObject, StreamKey
from netconsole.storage.v2_collection_file_raw import FileReceiptSink
from netconsole.storage.v2_heartbeat_timing_witness import (
    HeartbeatTimingWitness, inspect_sender_witness, verified_inputs,
)
from netconsole.storage.v2_sealed_transfer import (
    MAX_RECEIVER_BATCH_BYTES, MAX_RECEIVER_RECORDS, SealedTransferPin, export_sealed_transfer, read_registered_shard,
)

from netconsole.storage.v2_windows_heartbeat_test_storage import read_closed_windows_test_heartbeat

_OPTIONAL_NATIVE_FIELDS = frozenset({"timestamp", "probe_timing"})


@dataclass(frozen=True, slots=True)
class TimedHeartbeatHandoff:
    archive_pin: SealedTransferPin
    witnesses: tuple[HeartbeatTimingWitness, ...]


@dataclass(frozen=True, slots=True)
class HeartbeatProbe:
    """Reported probe fields only. No device clock, causal, or connection-state inference."""

    target: str
    mr_id: str
    address_role: str
    fping_sequence: int
    result: str  # REPLY or TIMEOUT
    rtt_ms: float | None
    size: int | None
    backend: str
    raw_type: str
    error: str


@dataclass(frozen=True, slots=True)
class HeartbeatQualifiedObservation:
    key: ObservationKey
    raw: RawObject
    host_output_read_time: str
    launch_timeout_ms: int
    probe: HeartbeatProbe | None  # None retains the recorded output as Raw only.


@dataclass(frozen=True, slots=True)
class WindowsLocalTestHeartbeatBatch:
    """A local TEST read only, never an enrolled detached transfer."""

    stream: StreamKey
    observations: tuple[HeartbeatQualifiedObservation, ...]


def export_timed_heartbeat_shard(
    sender: FileReceiptSink, *, enrolled: TimedHeartbeatShardOrigin, destination: Path,
) -> TimedHeartbeatHandoff:
    """Send the existing C14 archive and issue independent sender-side timing pins."""
    if type(sender) is not FileReceiptSink or type(enrolled) is not TimedHeartbeatShardOrigin or sender.stream != enrolled.stream:
        raise ValueError("explicit timed Heartbeat sender enrollment required")
    seal = sender.verify_seal()
    if (seal.first_sequence != 1 or not 1 <= seal.confirmed_count <= MAX_RECEIVER_RECORDS
            or seal.raw_byte_count > MAX_RECEIVER_BATCH_BYTES):
        raise ValueError("expressly bounded timed Heartbeat shard required")
    profile = enrolled._profile()
    protected = []
    for sequence in range(1, seal.confirmed_count + 1):
        read = sender.inspect_receipt(ObservationKey(sender.stream, sequence), max_bytes=profile.max_record_bytes)
        protected.append(inspect_sender_witness(sender, read.received))
    report = export_sealed_transfer(sender, destination, expected_seal=seal, shard=profile)
    return TimedHeartbeatHandoff(report.pin, tuple(protected))


def _nonstandard_numeric(value: str):
    raise ValueError(f"unsupported nonfinite fping JSON value: {value}")


def _eligible(item: Received, read_time: str, timeout: int, roster: dict[str, tuple[str, str]]) -> HeartbeatProbe | None:
    try:
        line = item.capture.payload.decode("utf-8")
        value = json.loads(line, object_pairs_hook=_strict_object, parse_constant=_nonstandard_numeric)
    except (ValueError, RecursionError):
        return None
    if type(value) is not dict or len(value) != 1:
        return None
    kind, fields = next(iter(value.items()))
    if kind not in ("resp", "timeout") or type(fields) is not dict:
        return None
    target, sequence = fields.get("host"), fields.get("seq")
    if (type(target) is not str or target not in roster
            or type(sequence) is not int or not 0 <= sequence < 2**63):
        return None
    required = {"host", "seq", "rtt", "size"} if kind == "resp" else {"host", "seq"}
    if fields.keys() - _OPTIONAL_NATIVE_FIELDS != required:
        return None
    if kind == "resp":
        rtt, size = fields["rtt"], fields["size"]
        if (type(rtt) not in (int, float) or not 0 <= rtt <= 1e308 or not math.isfinite(rtt)
                or type(size) is not int or not 0 <= size <= 65535):
            return None
    # Use precisely the production fping parser on the original line and the
    # witnessed runner inputs, not the outer Raw receipt time or native claims.
    sample = parse_fping_v5_json_line(line, read_time, timeout)
    if (sample is None or sample.target != target or sample.seq != sequence
            or sample.ok is not (kind == "resp") or sample.ts != read_time or sample.timeout_ms != timeout):
        return None
    mr, role = roster[target]
    if role not in ("PRIMARY", "BACKUP"):
        return None
    return HeartbeatProbe(sample.target, mr, role, sample.seq, "REPLY" if sample.ok else "TIMEOUT",
                          sample.rtt_ms, sample.size, sample.backend, sample.raw_type, sample.error)


def _read_timed_heartbeat_shard(
    staged: Path, *, site_alias: str, site_uuid: str, enrolled: TimedHeartbeatShardOrigin,
    expected: SealedTransferPin, witnesses: tuple[HeartbeatTimingWitness, ...],
):
    """Verify all detached items and context pins before returning any input."""
    if (type(enrolled) is not TimedHeartbeatShardOrigin or type(expected) is not SealedTransferPin
            or enrolled.stream != expected.stream or site_alias != enrolled.site_alias or site_uuid != enrolled.stream.site_id
            or type(witnesses) is not tuple or not 1 <= len(witnesses) <= MAX_RECEIVER_RECORDS
            or any(type(w) is not HeartbeatTimingWitness for w in witnesses)):
        raise ValueError("explicit site and complete independent timed Heartbeat pins required")
    report, items = read_registered_shard(staged, expected=expected, shard=enrolled._profile(), count=len(witnesses))
    timing = tuple(verified_inputs(w, item) for item, w in zip(items, witnesses, strict=True))
    return report, items, timing


def qualify_timed_heartbeat_shard(
    staged: Path, *, site_alias: str, site_uuid: str, enrolled: TimedHeartbeatShardOrigin,
    expected: SealedTransferPin, witnesses: tuple[HeartbeatTimingWitness, ...],
) -> tuple[HeartbeatQualifiedObservation, ...]:
    """Revalidate a detached shard and witnessed inputs; interpret no unsupported or absent events."""
    _, items, timing = _read_timed_heartbeat_shard(
        staged, site_alias=site_alias, site_uuid=site_uuid, enrolled=enrolled, expected=expected, witnesses=witnesses,
    )
    roster = {target: (mr, role) for target, mr, role in enrolled.roster}
    return tuple(
        HeartbeatQualifiedObservation(item.key, RawObject.from_bytes(site_uuid, item.capture.payload), stamp, timeout,
                                      _eligible(item, stamp, timeout, roster))
        for item, (stamp, timeout) in zip(items, timing, strict=True)
    )


def qualify_closed_windows_test_heartbeat(
    root: Path, stream: StreamKey, *, site_alias: str, roster: HeartbeatRoster,
) -> WindowsLocalTestHeartbeatBatch:
    """Use existing qualification for local Windows TEST evidence only.

    No detached archive pin or sender enrollment is created. The native
    reader validates every record and closes its view before returning any
    inputs; diagnostics remain Raw-only and no Facts are published here.
    """
    records = read_closed_windows_test_heartbeat(root, stream, site_alias=site_alias, roster=roster)
    targets = {target: (mr, role) for target, mr, role in roster}
    result = []
    for item, receipt, encoded in records:
        # The digest here is only the local witness container's shape;
        # it is not an independent sender pin.
        witness = HeartbeatTimingWitness(encoded, sha256(encoded).hexdigest())
        stamp, timeout = verified_inputs(witness, item)
        result.append(HeartbeatQualifiedObservation(
            item.key, receipt.raw, stamp, timeout, _eligible(item, stamp, timeout, targets),
        ))
    return WindowsLocalTestHeartbeatBatch(stream, tuple(result))
