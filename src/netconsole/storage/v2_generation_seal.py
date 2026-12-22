"""Close one finite TEST generation using only already confirmed raw receipts."""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Callable
from dataclasses import asdict, dataclass
from hashlib import sha256

from netconsole.core.atomic_file import atomic_write_bytes
from netconsole.core.v2_identity_contract import MAX_SAFE_INTEGER, ObservationKey, StreamKey
from netconsole.storage.v2_collection_file_raw import (
    _GENERATION_SEAL,
    _MAX_RESPONSE,
    _SOURCE_DESCRIPTOR,
    _SOURCE_DESCRIPTOR_LIMIT,
    FileReceiptSink, _is_reparse, _owned,
    _fsync,
    _read,
    _wire,
)

MAX_SEALED_RECEIPTS = 4096
MAX_SEALED_RAW_BYTES = 64 * 1024 * 1024
_MAX_SEAL = 4096
_RECORD = re.compile(r"([1-9][0-9]{0,15})\.(raw|json)\Z")
_SEAL_STAGE = re.compile(r"\.generation\.seal\.[a-zA-Z0-9_-]{8}\.tmp\Z")


@dataclass(frozen=True, slots=True)
class GenerationSeal:
    stream: StreamKey
    first_sequence: int
    confirmed_count: int
    raw_byte_count: int
    source_descriptor_sha256: str | None
    ordered_receipts_sha256: str


def _range(first: int, count: int) -> range:
    if type(first) is not int or type(count) is not int or not 0 <= count <= MAX_SEALED_RECEIPTS:
        raise ValueError("invalid confirmed range or seal receipt budget exceeded")
    if not 1 <= first <= MAX_SAFE_INTEGER - max(0, count - 1):
        raise ValueError("invalid first sequence or seal range overflow")
    return range(first, first + count)


def _receipt_hasher(stream: StreamKey, expected: range, descriptor_digest: str | None):
    digest = sha256(b"netconsole:v2:ordered-generation-receipts:v1\0")
    digest.update(_wire({
        "stream": asdict(stream), "first_sequence": expected.start,
        "confirmed_count": len(expected), "source_descriptor_sha256": descriptor_digest,
    }) + b"\n")
    return digest


def _summary(
    sink: FileReceiptSink, expected: range, *, stage_pair: Callable[[bytes, bytes], None] | None = None,
) -> GenerationSeal:
    """Verify each pair under lock. An optional visitor writes only to a private, unpublished stage."""
    count = 0
    ignored_stage = False
    with os.scandir(sink.stream_root) as entries:
        for entry in entries:
            if entry.name in {".capture.lock", _SOURCE_DESCRIPTOR, _GENERATION_SEAL}:
                continue
            if _SEAL_STAGE.fullmatch(entry.name):
                # A killed sealer before rename may leave one private staged marker.
                # It is not a receipt and never authorizes publication.
                info = entry.stat(follow_symlinks=False)
                if (ignored_stage or not stat.S_ISREG(info.st_mode) or _is_reparse(info) or info.st_nlink != 1
                        or not _owned(info) or (os.name != "nt" and stat.S_IMODE(info.st_mode) != 0o600)
                        or info.st_size > _MAX_SEAL):
                    raise ValueError("unexpected seal staging artifact")
                ignored_stage = True
                continue
            match = _RECORD.fullmatch(entry.name)
            if match is None or int(match[1]) not in expected:
                raise ValueError("unexpected entry outside the confirmed receipt range")
            count += 1
            if count > 2 * len(expected):
                raise ValueError("extra file in the confirmed receipt range")
    if count != 2 * len(expected):
        raise ValueError("missing file in the confirmed receipt range")

    try:
        descriptor = _read(sink.stream_root / _SOURCE_DESCRIPTOR, _SOURCE_DESCRIPTOR_LIMIT)
    except FileNotFoundError:
        descriptor_digest = None
    else:
        fields = json.loads(descriptor)
        if type(fields) is not dict or type(fields.get("metadata")) is not dict or _wire({
            "stream": asdict(sink.stream), "metadata": fields["metadata"],
        }) != descriptor:
            raise ValueError("invalid sealed source descriptor")
        descriptor_digest = sha256(descriptor).hexdigest()

    digest = _receipt_hasher(sink.stream, expected, descriptor_digest)
    total = 0
    for sequence in expected:
        try:
            verified, receipt = sink._replay_locked(
                ObservationKey(sink.stream, sequence), min(_MAX_RESPONSE, MAX_SEALED_RAW_BYTES - total),
            )
        except (KeyError, TypeError, RecursionError) as exc:
            raise ValueError("invalid canonical receipt in generation seal") from exc
        total += verified.receipt.raw.byte_length
        # Each receipt is exactly one ASCII canonical JSON object and pins raw SHA+length.
        digest.update(receipt + b"\n")
        if stage_pair is not None:
            stage_pair(receipt, verified.received.capture.payload)
    return GenerationSeal(sink.stream, expected.start, len(expected), total, descriptor_digest, digest.hexdigest())


def _encode(seal: GenerationSeal) -> bytes:
    return _wire({"version": 1, **asdict(seal)})


def seal_generation(sink: FileReceiptSink, first_sequence: int, confirmed_count: int) -> GenerationSeal:
    expected = _range(first_sequence, confirmed_count)
    with sink._validated():
        return _seal_locked(sink, expected)


def _seal_locked(sink: FileReceiptSink, expected: range) -> GenerationSeal:
    path = sink.stream_root / _GENERATION_SEAL
    try:
        prior = _read(path, _MAX_SEAL)
    except FileNotFoundError:
        prior = None
    seal = _summary(sink, expected)
    encoded = _encode(seal)
    if prior is None:
        # All writers and sealers share the lock. Rename while holding it,
        # after checking absence, avoids a crash between hard-link/unlink
        # leaving a published seal with two names and nlink=2.
        atomic_write_bytes(path, encoded)
    elif prior != encoded:
        raise ValueError("generation seal conflict")
    _fsync(sink.stream_root)
    return seal


def verify_generation(sink: FileReceiptSink) -> GenerationSeal:
    with sink._validated():
        data = _read(sink.stream_root / _GENERATION_SEAL, _MAX_SEAL)
        decoded = json.loads(data)
        if type(decoded) is not dict:
            raise ValueError("invalid generation seal")
        expected = _range(decoded.get("first_sequence"), decoded.get("confirmed_count"))
        seal = _summary(sink, expected)
        if data != _encode(seal):
            raise ValueError("generation seal evidence mismatch")
        _fsync(sink.stream_root)
        return seal
