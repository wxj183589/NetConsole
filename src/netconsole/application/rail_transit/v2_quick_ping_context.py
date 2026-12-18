"""Opt-in TEST capture and detached handoff of original native fping parser inputs."""
from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from netconsole.application.rail_transit.v2_quick_ping_transfer import QuickPingOriginPin, _validated_output
from netconsole.core.ping.fping_v5_models import FpingV5Sample
from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT
from netconsole.core.ping.fping_v5_parser import parse_fping_v5_json_line
from netconsole.core.v2_collection_engine import CollectionMode, Received
from netconsole.core.v2_identity_contract import ObservationKey, RawObject
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingOutputScope, QuickPingV2Output
from netconsole.storage.v2_collection_file_raw import FileReceiptSink, _directory, _fsync, _one, _read, _wire
from netconsole.storage.v2_sealed_transfer import SealedTransferPin
from netconsole.storage.v2_single_transfer_adoption import restore_single

_SELECTOR = "fping_combined_output_timed_v1"
_LIMIT = 8192


def _witness(origin: QuickPingOriginPin, stamp: str, timeout: int) -> bytes:
    if (type(origin) is not QuickPingOriginPin or type(timeout) is not int or not 1 <= timeout <= 60_000
            or type(stamp) is not str or len(stamp) > 40):
        raise ValueError("invalid capture-time parser inputs")
    moment = datetime.fromisoformat(stamp)
    if moment.utcoffset() is None or moment.isoformat(timespec="milliseconds") != stamp:
        raise ValueError("explicit canonical host receive time and offset required")
    return _wire({
        "schema": "netconsole.quick_ping.parser_inputs/v1", "clock": "host_output_read_local_offset",
        "origin": asdict(origin), "received_ts": stamp, "timeout_ms": timeout,
    })


def _guard_run(root: Path) -> None:
    active = Path(os.environ.get("NETCONSOLE_DATA_ROOT", ""))
    if not active.is_absolute() or active.parent != root.parent or active.name == "v2-quick-ping-witness":
        raise ValueError("Quick Ping witness must be a sibling of this run's TEST DataRoot")


def timed_quick_ping_output(
    *, site_alias: str, site_uuid: str, capture_root: Path, mode: CollectionMode,
) -> QuickPingV2Output:
    """New acquisitions only. Write Raw first; a missing witness never authorizes parsing."""
    def store(scope: QuickPingOutputScope, item: Received, stamp: str, timeout: int):
        _guard_run(capture_root)
        if scope.site_alias != site_alias or item.selector != _SELECTOR or item.capture.role.value != scope.address_role:
            raise ValueError("timed Quick Ping capture profile or scope mismatch")
        origin = QuickPingOriginPin(
            item.key, RawObject.from_bytes(site_uuid, item.capture.payload), scope, item.host_received_ns,
        )
        witness = _witness(origin, stamp, timeout)
        if len(witness) > _LIMIT:
            raise ValueError("Quick Ping capture witness too large")
        sink = FileReceiptSink(capture_root, item.key.stream)
        receipt = sink.commit(item)
        # Independent on-disk evidence, not a cache and not a change to the Raw ZIP format.
        root = capture_root.parent / "v2-quick-ping-witness"
        with sink._validated():
            path = root / f"{sink.stream_root.name}-{item.key.sequence}.witness"
            record = sha256(witness).hexdigest().encode("ascii") + b"\n" + witness
            if receipt.replayed:
                _directory(root)
                if _read(path, _LIMIT + 65) != record:
                    raise ValueError("conflicting original Quick Ping witness")
                _fsync(root)
            else:
                root.mkdir(mode=0o700, exist_ok=True)
                _directory(root)
                _fsync(root.parent)
                _one(path, record, _LIMIT + 65)
        return receipt

    def untimed(*_):
        raise ValueError("timed profile requires an original runner timestamp and timeout")

    return QuickPingV2Output(site_alias, site_uuid, untimed, mode, persist_timed=store)


@dataclass(frozen=True, slots=True)
class QuickPingWitnessHandoff:
    origin: QuickPingOriginPin
    witness: bytes
    witness_sha256: str


def sender_quick_ping_handoff(
    sender: FileReceiptSink, key: ObservationKey, scope: QuickPingOutputScope,
) -> QuickPingWitnessHandoff:
    """Read one known confirmed sender observation, never the incoming archive or current config."""
    _guard_run(sender.root)
    evidence = sender.inspect_receipt(key, max_bytes=FPING_OUTPUT_LIMIT)
    observed = evidence.received
    if observed.selector != _SELECTOR or observed.capture.role.value != scope.address_role:
        raise ValueError("sender observation has no native timed Quick Ping profile")
    origin = QuickPingOriginPin(key, evidence.receipt.raw, scope, observed.host_received_ns)
    root = sender.root.parent / "v2-quick-ping-witness"
    _directory(root)
    record = _read(root / f"{sender.stream_root.name}-{key.sequence}.witness", _LIMIT + 65)
    digest, separator, witness = record.partition(b"\n")
    if not separator or sha256(witness).hexdigest().encode("ascii") != digest:
        raise ValueError("damaged sender capture-time witness")
    _inputs(witness, origin)
    return QuickPingWitnessHandoff(origin, witness, digest.decode("ascii"))


def _inputs(witness: bytes, origin: QuickPingOriginPin) -> tuple[str, int]:
    try:
        fields = json.loads(witness)
        stamp, timeout = fields["received_ts"], fields["timeout_ms"]
        if _witness(origin, stamp, timeout) != witness:
            raise ValueError("witness is not bound to this exact Quick Ping origin")
    except (KeyError, TypeError, RecursionError) as exc:
        raise ValueError("invalid Quick Ping witness") from exc
    return stamp, timeout


@dataclass(frozen=True, slots=True)
class QuickPingReplayResult:
    origin: QuickPingOriginPin
    sample: FpingV5Sample | None
    status: str


def _strict_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate fping field")
        obj[key] = value
    return obj


def _sample(data: bytes, target: str, stamp: str, timeout: int) -> FpingV5Sample | None:
    # Keep the mature parser, but admit only its two known single-target sample shapes.
    # No coercing absent targets, peer clocks, non-finite numbers, bools or ambiguous events.
    try:
        line = data.decode("utf-8")
        obj = json.loads(line, object_pairs_hook=_strict_object)
    except (ValueError, RecursionError):
        return None
    if type(obj) is not dict or len(obj) != 1:
        return None
    kind, body = next(iter(obj.items()))
    if kind not in ("resp", "timeout") or type(body) is not dict or body.get("host") != target:
        return None
    if type(body.get("seq")) is not int or not 0 <= body["seq"] < 2**63:
        return None
    if set(body) != ({"host", "seq", "rtt", "size"} if kind == "resp" else {"host", "seq"}):
        return None
    if kind == "resp":
        rtt, size = body.get("rtt"), body.get("size")
        if (type(rtt) not in (int, float) or not 0 <= rtt <= 1e308 or not math.isfinite(rtt)
                or type(size) is not int or not 0 <= size <= 65535):
            return None
    return parse_fping_v5_json_line(line, stamp, timeout)


def replay_timed_quick_ping(
    staged: Path, *, site_alias: str, site_uuid: str, archive_pin: SealedTransferPin,
    origin: QuickPingOriginPin, witness: bytes, expected_witness_sha256: str,
) -> QuickPingReplayResult:
    """One bounded native observation. Pins are supplied independently by the sender.

    Never read an old archive's environment or infer input clocks from receipt nanoseconds.
    No History writes, no collector, no partner clock; diagnostics still retain exact Raw.
    """
    _, readback, stamp, timeout = _adopt_timed_output(
        staged, site_alias, site_uuid, archive_pin, origin, witness, expected_witness_sha256,
    )
    item = readback.received
    parsed = _sample(item.capture.payload, origin.scope.target_ip, stamp, timeout)
    return QuickPingReplayResult(origin, parsed, "PARSED_NATIVE_OUTPUT" if parsed else "RAW_ONLY_UNSUPPORTED")


def _adopt_timed_output(staged, site_alias, site_uuid, archive_pin, origin, witness, expected_witness_sha256):
    stamp, timeout = _trusted_inputs(witness, origin, expected_witness_sha256)
    report, item = _validated_output(staged, site_alias, site_uuid, archive_pin, origin, _SELECTOR)
    sink = FileReceiptSink(staged.parent.parent / "v2-capture", archive_pin.stream)
    restore_single(sink, item, report.seal)
    readback = sink.inspect_receipt(item.key, max_bytes=origin.raw.byte_length)
    if readback.received != item or readback.receipt.raw != origin.raw:
        raise ValueError("receiver readback differs from the admitted original")
    return sink, readback, stamp, timeout


def _trusted_inputs(witness, origin, expected_witness_sha256):
    if (type(witness) is not bytes or not 0 < len(witness) <= _LIMIT
            or sha256(witness).hexdigest() != expected_witness_sha256):
        raise ValueError("trusted original Quick Ping witness required")
    return _inputs(witness, origin)
