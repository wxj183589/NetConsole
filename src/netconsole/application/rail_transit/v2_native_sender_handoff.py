"""Private, opted-in sender material for existing native Ground transfer profiles.

Only a trusted capture-side caller can issue pins. These helpers do not sign,
authenticate, attach to, or infer provenance from a received transfer.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from netconsole.application.rail_transit.v2_quick_ping_context import (
    _SELECTOR as _TIMED_PING_SELECTOR,
    QuickPingWitnessHandoff,
    sender_quick_ping_handoff,
)
from netconsole.application.rail_transit.v2_quick_ping_transfer import _check_record
from netconsole.core.v2_collection_engine import CollectionMode, Received
from netconsole.core.v2_identity_contract import ObservationKey, RawObject, StreamKey
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingOutputScope
from netconsole.services.ground_unattended.syslog_v2 import SyslogCaptureScope, SyslogV2Capture, SyslogWitnessUnavailable
from netconsole.services.v2_syslog_history_replay import SyslogReplayPin, validate_syslog_observation
from netconsole.storage.v2_collection_file_raw import FileReceiptSink, _directory, _fsync, _one, _read, _wire
from netconsole.storage.v2_sealed_transfer import (
    MAX_RECEIVER_BATCH_BYTES, MAX_RECEIVER_RECORDS, SealedTransferPin, export_sealed_transfer,
)

_SCHEMA = "netconsole.syslog.capture_context/v1"
_LIMIT = 4096


def _sender_run(root: Path) -> None:
    active = Path(os.environ.get("NETCONSOLE_DATA_ROOT", ""))
    if (not active.is_absolute() or active.parent != root.parent
            or os.environ.get("NETCONSOLE_COLLECTION_MODE", "").strip().casefold() != "disabled"):
        raise ValueError("sender handoff requires the active isolated run with legacy collection disabled")


def _with_key(sink: FileReceiptSink, key: ObservationKey):
    root = sink.root.parent / "v2-syslog-witness"
    return root, root / f"{sink.stream_root.name}-{key.sequence}.witness"


def _wire_witness(origin: SyslogReplayPin) -> bytes:
    return _wire({"schema": _SCHEMA, "origin": asdict(origin)})


def _stored_witness(sink: FileReceiptSink, key: ObservationKey) -> tuple[SyslogReplayPin, str]:
    folder, path = _with_key(sink, key)
    _directory(folder)
    packet = _read(path, _LIMIT)
    digest, sep, encoded = packet.partition(b"\n")
    if not sep or digest != sha256(encoded).hexdigest().encode("ascii"):
        raise ValueError("unverified sender Syslog capture witness")
    try:
        fields = json.loads(encoded)["origin"]
        identity = fields["observation"]
        fields["observation"] = ObservationKey(StreamKey(**identity["stream"]), identity["sequence"])
        fields["scope"] = SyslogCaptureScope(**fields["scope"])
        origin = SyslogReplayPin(**fields)
        if _wire_witness(origin) != encoded or origin.observation != key:
            raise ValueError("Syslog witness does not match the captured observation")
    except (KeyError, TypeError, RecursionError, AttributeError) as exc:
        raise ValueError("invalid sender Syslog capture witness") from exc
    return origin, digest.decode("ascii")


def witnessed_syslog_capture(*, site_alias: str, site_uuid: str, capture_root: Path) -> SyslogV2Capture:
    """Use the existing C06 native callback, storing the original receiver scope."""
    def store(scope: SyslogCaptureScope, item: Received):
        _sender_run(capture_root)
        if scope.site_alias != site_alias or item.key.stream.site_id != site_uuid:
            raise ValueError("sender site binding mismatch")
        raw = RawObject.from_bytes(site_uuid, item.capture.payload)
        origin = SyslogReplayPin(item.key, scope, raw.sha256, raw.byte_length, item.host_received_ns)
        validate_syslog_observation(origin, item, raw)
        encoded = _wire_witness(origin)
        witness = sha256(encoded).hexdigest().encode("ascii") + b"\n" + encoded
        if len(witness) > _LIMIT:
            raise ValueError("Syslog sender capture witness exceeds its limit")
        sink = FileReceiptSink(capture_root, item.key.stream)
        receipt = sink.commit(item)
        folder, path = _with_key(sink, receipt.key)
        try:
            with sink._validated():
                if receipt.replayed:
                    # A Raw-only retry cannot retroactively give old bytes a new
                    # peer ordinal/time. Only a previous identical witness counts.
                    _directory(folder)
                    if _read(path, _LIMIT) != witness:
                        raise ValueError("conflicting Syslog capture witness")
                    _fsync(folder)
                else:
                    folder.mkdir(mode=0o700, exist_ok=True)
                    _directory(folder)
                    _fsync(folder.parent)
                    _one(path, witness, _LIMIT)
        except (OSError, ValueError) as exc:
            raise SyslogWitnessUnavailable(receipt) from exc
        return receipt

    return SyslogV2Capture(site_alias, site_uuid, store, CollectionMode.COLLECT_ONLY)


@dataclass(frozen=True, slots=True)
class SenderSyslogHandoff:
    archive_pin: SealedTransferPin
    origin: SyslogReplayPin
    witness_sha256: str


@dataclass(frozen=True, slots=True)
class SenderQuickPingHandoff:
    archive_pin: SealedTransferPin
    handoffs: tuple[QuickPingWitnessHandoff, ...]


def export_witnessed_syslog(sender: FileReceiptSink, key: ObservationKey, destination: Path) -> SenderSyslogHandoff:
    """Read sender-owned records and write a separate C14 ZIP; no receive inference."""
    if type(sender) is not FileReceiptSink or type(key) is not ObservationKey or sender.stream != key.stream:
        raise ValueError("explicit Syslog sender observation required")
    _sender_run(sender.root)
    seal = sender.verify_seal()
    if (seal.first_sequence != key.sequence or seal.confirmed_count != 1
            or seal.source_descriptor_sha256 is not None):
        raise ValueError("expected exactly one native descriptor-free Syslog observation")
    origin, witness_sha256 = _stored_witness(sender, key)
    observed = sender.inspect_receipt(key, max_bytes=origin.expected_length)
    validate_syslog_observation(origin, observed.received, observed.receipt.raw)
    # A previous witness visibility/directory fsync error must not become proof
    # until the same saved evidence is durable. This does not alter its values.
    _fsync(_with_key(sender, key)[0])
    return SenderSyslogHandoff(export_sealed_transfer(sender, destination, expected_seal=seal).pin,
                               origin, witness_sha256)


def export_witnessed_quick_ping_batch(
    sender: FileReceiptSink, scope: QuickPingOutputScope, destination: Path,
) -> SenderQuickPingHandoff:
    """Require every original sender fping timestamp/timeout witness before publication."""
    if type(sender) is not FileReceiptSink or type(scope) is not QuickPingOutputScope:
        raise ValueError("explicit Quick Ping sender target required")
    _sender_run(sender.root)
    seal = sender.verify_seal()
    if (not 2 <= seal.confirmed_count <= MAX_RECEIVER_RECORDS or seal.raw_byte_count > MAX_RECEIVER_BATCH_BYTES
            or seal.source_descriptor_sha256 is not None):
        raise ValueError("expected finite native Quick Ping batch")
    handoffs = []
    for seq in range(seal.first_sequence, seal.first_sequence + seal.confirmed_count):
        key = ObservationKey(sender.stream, seq)
        handoff = sender_quick_ping_handoff(sender, key, scope)
        item = sender.inspect_receipt(key, max_bytes=handoff.origin.raw.byte_length)
        _check_record(item.received, handoff.origin, _TIMED_PING_SELECTOR)
        handoffs.append(handoff)
    _fsync(sender.root.parent / "v2-quick-ping-witness")
    return SenderQuickPingHandoff(export_sealed_transfer(sender, destination, expected_seal=seal).pin,
                                  tuple(handoffs))
