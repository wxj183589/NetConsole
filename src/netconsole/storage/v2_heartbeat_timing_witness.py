"""Original native collector read-time and launch-timeout evidence, not device time."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256

from netconsole.core.v2_collection_engine import DurableReceipt, Received
from netconsole.core.v2_identity_contract import CaptureFormat, RawObject, TargetRole, _hash
from netconsole.storage.v2_collection_file_raw import FileReceiptSink, _directory, _fsync, _one, _read, _wire

TIMED_HEARTBEAT_SELECTOR = "fping_heartbeat_combined_output_timed_v1"
_SCHEMA = "netconsole.heartbeat.read_context/v1"
_LIMIT = 4096


@dataclass(frozen=True, slots=True)
class HeartbeatTimingWitness:
    """The sender-origin SHA must be transferred independently of the received ZIP."""

    data: bytes
    expected_sha256: str

    def __post_init__(self):
        if type(self.data) is not bytes or not 0 < len(self.data) <= _LIMIT:
            raise ValueError("bounded Heartbeat read context required")
        _hash(self.expected_sha256)
        if sha256(self.data).hexdigest() != self.expected_sha256:
            raise ValueError("Heartbeat capture witness SHA mismatch")


def _encoded(item: Received, read_time: str, timeout_ms: int) -> bytes:
    if (type(item) is not Received or item.selector != TIMED_HEARTBEAT_SELECTOR or item.attempt != 1
            or item.capture.format is not CaptureFormat.PROCESS_OUTPUT_BYTES or item.capture.role is not TargetRole.UNKNOWN
            or type(timeout_ms) is not int or not 100 <= timeout_ms <= 60000
            or type(read_time) is not str or len(read_time) > 40):
        raise ValueError("explicit original Heartbeat host clock and launch timeout required")
    moment = datetime.fromisoformat(read_time)
    if moment.utcoffset() is None or moment.isoformat(timespec="milliseconds") != read_time:
        raise ValueError("Heartbeat host receive time must have its original explicit offset")
    return _wire({
        "schema": _SCHEMA, "clock": "host_combined_output_read_offset",
        "observation": asdict(item.key), "receipt_host_ns": item.host_received_ns,
        "raw": asdict(RawObject.from_bytes(item.key.stream.site_id, item.capture.payload)),
        "host_read_time": read_time, "launch_timeout_ms": timeout_ms,
    })


def verified_inputs(witness: HeartbeatTimingWitness, item: Received) -> tuple[str, int]:
    if type(witness) is not HeartbeatTimingWitness:
        raise ValueError("independently pinned Heartbeat timing witness required")
    try:
        fields = json.loads(witness.data)
        read_time, timeout_ms = fields["host_read_time"], fields["launch_timeout_ms"]
        if _encoded(item, read_time, timeout_ms) != witness.data:
            raise ValueError("Heartbeat timing witness does not bind this exact Raw receipt")
    except (KeyError, TypeError, RecursionError) as exc:
        raise ValueError("invalid Heartbeat timing witness") from exc
    return read_time, timeout_ms


def _location(sink: FileReceiptSink, item: Received):
    sink._locations(item.key)
    folder = sink.root.parent / "v2-heartbeat-witness"
    return folder, folder / f"{sink.stream_root.name}-{item.key.sequence}.witness"


def commit_witness(
    sink: FileReceiptSink, item: Received, confirmed: DurableReceipt, read_time: str, timeout_ms: int,
) -> None:
    """Keep an original context only after the Raw receipt; never fill a previously missing witness."""
    raw = RawObject.from_bytes(sink.stream.site_id, item.capture.payload)
    if type(confirmed) is not DurableReceipt or confirmed.key != item.key or confirmed.raw != raw:
        raise ValueError("cannot witness a different Raw receipt")
    try:
        payload = _encoded(item, read_time, timeout_ms)
        if len(payload) > _LIMIT:
            raise ValueError("Heartbeat timing witness over limit")
        pinned = sha256(payload).hexdigest().encode("ascii") + b"\n" + payload
        folder, destination = _location(sink, item)
        with sink._validated():
            if confirmed.replayed:
                _directory(folder)
                if _read(destination, _LIMIT + 65) != pinned:
                    raise ValueError("different original capture context")
                _fsync(folder)
            else:
                folder.mkdir(mode=0o700, exist_ok=True)
                _directory(folder)
                _fsync(folder.parent)
                _one(destination, pinned, _LIMIT + 65)
    except (OSError, ValueError) as exc:
        raise OSError("Heartbeat Raw retained; original timing witness unconfirmed") from exc


def inspect_sender_witness(sink: FileReceiptSink, item: Received) -> HeartbeatTimingWitness:
    folder, location = _location(sink, item)
    _directory(folder)
    digest, separator, data = _read(location, _LIMIT + 65).partition(b"\n")
    if not separator:
        raise ValueError("invalid original Heartbeat witness")
    witness = HeartbeatTimingWitness(data, digest.decode("ascii"))
    verified_inputs(witness, item)
    _fsync(folder)
    return witness
