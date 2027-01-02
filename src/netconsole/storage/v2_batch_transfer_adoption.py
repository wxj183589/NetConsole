"""Adopt one already-validated, finite enrolled generation in private TEST Raw."""

from __future__ import annotations

import os
import json
import stat
from pathlib import Path

from netconsole.core.v2_collection_engine import Received, VerifiedReplay
from netconsole.core.v2_identity_contract import ObservationKey, RawObject, _hash
from netconsole.storage.v2_collection_file_raw import (
    _GENERATION_SEAL, _MAX_RECEIPT, _MAX_RESPONSE, _SOURCE_DESCRIPTOR, _SOURCE_DESCRIPTOR_LIMIT,
    FileReceiptSink, _directory, _fsync, _read, _wire,
)
from netconsole.storage.v2_generation_seal import GenerationSeal, _encode, _range, _receipt_hasher, _seal_locked
from netconsole.storage.v2_sealed_transfer import MAX_RECEIVER_BATCH_BYTES, MAX_RECEIVER_RECORDS, _descriptor


def _existing(path: Path, limit: int) -> bytes | None:
    try:
        return _read(path, limit)
    except FileNotFoundError:
        return None


def _check_stage(path: Path, limit: int) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1 or info.st_uid != os.geteuid() or info.st_size > limit):
        raise ValueError("unsafe interrupted batch stage")
    return True


def _put_unpublished(stage: Path, target: Path, contents: bytes) -> None:
    # Same capture lock as all ordinary writers. The caller verified target absence.
    # The single private stage is never a durable pair; its name binds it to this seal.
    fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(contents)
        handle.flush()
        os.fsync(handle.fileno())
    os.rename(stage, target)
    _fsync(target.parent)


def restore_batch(
    sink: FileReceiptSink, items: tuple[Received, ...], seal: GenerationSeal, *, descriptor: bytes | None = None,
) -> GenerationSeal:
    minimum = 1 if descriptor is not None else 2
    if (type(items) is not tuple or not minimum <= len(items) <= MAX_RECEIVER_RECORDS
            or seal.stream != sink.stream or _descriptor_digest(descriptor, sink.stream) != seal.source_descriptor_sha256
            or seal.confirmed_count != len(items) or seal.raw_byte_count > MAX_RECEIVER_BATCH_BYTES):
        raise ValueError("finite enrolled generation and its exact source descriptor required")
    interval = _range(seal.first_sequence, len(items))
    order = _receipt_hasher(sink.stream, interval, seal.source_descriptor_sha256)
    marker = sink.stream_root / _GENERATION_SEAL
    intent = sink.stream_root / (".batch-intent-" + seal.ordered_receipts_sha256)
    stage = sink.stream_root / (".batch-stage-" + seal.ordered_receipts_sha256)
    allowed = {".capture.lock", marker.name, intent.name, stage.name}
    source_path = sink.stream_root / _SOURCE_DESCRIPTOR
    if descriptor is not None:
        allowed.add(source_path.name)
    pairs = []
    total = 0
    for seq, item in zip(interval, items, strict=True):
        raw, receipt = sink._locations(item.key)
        payload = item.capture.payload
        meta = _wire(sink._metadata(item, RawObject.from_bytes(sink.stream.site_id, payload)))
        if item.key.sequence != seq or len(meta) > _MAX_RECEIPT:
            raise ValueError("unexpected batch order or oversize receipt")
        order.update(meta + b"\n")
        total += len(payload)
        allowed.update((raw.name, receipt.name))
        pairs.append((raw, receipt, payload, meta))
    if total != seal.raw_byte_count or order.hexdigest() != seal.ordered_receipts_sha256:
        raise ValueError("batch does not reproduce trusted seal")

    with sink._validated():
        with os.scandir(sink.stream_root) as entries:
            if any(entry.name not in allowed for entry in entries):
                raise ValueError("receiver generation contains unrelated evidence or a competing batch")
        prior = _existing(marker, _MAX_RECEIPT)
        if prior is not None and prior != _encode(seal):
            raise ValueError("receiver sealed generation conflict")

        # Check *all* existing pairs before changing any. Never repair a missing Raw
        # beneath an already published receipt; never replace conflicting evidence.
        pending = []
        if descriptor is not None:
            saved_descriptor = _existing(source_path, _SOURCE_DESCRIPTOR_LIMIT)
            if saved_descriptor is None:
                pending.append((source_path, descriptor))
            elif saved_descriptor != descriptor:
                raise ValueError("receiver source descriptor conflict")
        for raw, receipt, payload, meta in pairs:
            saved, proof = _existing(raw, len(payload)), _existing(receipt, _MAX_RECEIPT)
            if ((saved is not None and saved != payload)
                    or (proof is not None and (saved is None or proof != meta))):
                raise ValueError("receiver durable evidence conflict")
            if saved is None:
                pending.append((raw, payload))
            if proof is None:
                pending.append((receipt, meta))
        intent_exists = _check_stage(intent, 0)
        stage_exists = _check_stage(stage, MAX_RECEIVER_BATCH_BYTES)
        if prior is not None:
            # A crash after publishing the marker but before clearing its intent
            # is a replay, not permission to re-create any missing evidence.
            if pending or stage_exists:
                raise ValueError("incomplete evidence under receiver seal")
            _fsync(sink.stream_root)
        else:
            if not intent_exists:
                if stage_exists:
                    raise ValueError("orphan stage without receiver intent")
                os.close(os.open(intent, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
            _fsync(sink.stream_root)
            if stage_exists:
                stage.unlink()  # unconfirmed bytes of exactly this private batch
            for target, contents in pending:
                _put_unpublished(stage, target, contents)
            # Keep intent continuously until the complete marker itself is durable.
            # A different batch cannot append even if power was lost after the last pair.
            for item, (_, _, payload, meta) in zip(items, pairs, strict=True):
                replayed, stored = sink._replay_locked(item.key, len(payload))
                if stored != meta or replayed.received != item:
                    raise ValueError("receiver readback does not reproduce pinned evidence")
            _put_unpublished(stage, marker, _encode(seal))
        if prior is None or intent_exists:
            intent.unlink()
            _fsync(sink.stream_root)
        if _seal_locked(sink, interval) != seal:
            raise ValueError("receiver seal readback mismatch")
        return seal



def _descriptor_digest(descriptor: bytes | None, stream) -> str | None:
    if descriptor is None:
        return None
    if type(descriptor) is not bytes or not 0 < len(descriptor) <= _SOURCE_DESCRIPTOR_LIMIT:
        raise ValueError("invalid receiver source descriptor size")
    return _descriptor(descriptor, stream)


def inspect_published_batch(sink: FileReceiptSink, seal: GenerationSeal, *, descriptor: bytes) -> tuple[VerifiedReplay, ...]:
    """Read a complete immutable receiver-owned batch, without repairing or relying on incoming ZIP."""
    if (seal.stream != sink.stream or not 1 <= seal.confirmed_count <= MAX_RECEIVER_RECORDS
            or not 0 <= seal.raw_byte_count <= MAX_RECEIVER_BATCH_BYTES
            or type(descriptor) is not bytes or _descriptor_digest(descriptor, sink.stream) != seal.source_descriptor_sha256):
        raise ValueError("expected exact private receiver batch registration")
    sink._guard()
    _directory(sink.root)
    _directory(sink.stream_root)
    interval = _range(seal.first_sequence, seal.confirmed_count)
    marker = sink.stream_root / _GENERATION_SEAL
    descriptor_file = sink.stream_root / _SOURCE_DESCRIPTOR
    order = _receipt_hasher(sink.stream, interval, seal.source_descriptor_sha256)
    allowed = {".capture.lock", marker.name, descriptor_file.name}
    items = []
    total = 0
    for n in interval:
        key = ObservationKey(sink.stream, n)
        allowed.update(p.name for p in sink._locations(key))
        item, metadata = sink._read_published_pair(key, min(_MAX_RESPONSE, seal.raw_byte_count - total))
        order.update(metadata + b"\n")
        total += item.receipt.raw.byte_length
        items.append(item)
    with os.scandir(sink.stream_root) as entries:
        if any(entry.name not in allowed for entry in entries):
            raise ValueError("unexpected or unsettled private receiver batch")
    if (total != seal.raw_byte_count or order.hexdigest() != seal.ordered_receipts_sha256
            or _read(marker, _MAX_RECEIPT) != _encode(seal)
            or _read(descriptor_file, _SOURCE_DESCRIPTOR_LIMIT) != descriptor):
        raise ValueError("receiver batch descriptor, receipt order or seal no longer matches")
    return tuple(items)



def open_published_batch(
    sink: FileReceiptSink, *, ordered_receipts_sha256: str, count: int, descriptor: bytes,
) -> GenerationSeal:
    """Open already managed custody with original receipt pins, not an inbox/archive path."""
    _hash(ordered_receipts_sha256)
    if type(count) is not int or not 1 <= count <= MAX_RECEIVER_RECORDS or type(descriptor) is not bytes:
        raise ValueError("complete bounded receiver batch registration required")
    sink._guard()
    _directory(sink.root)
    _directory(sink.stream_root)
    marker = _read(sink.stream_root / _GENERATION_SEAL, _MAX_RECEIPT)
    data = json.loads(marker)
    if type(data) is not dict or type(data.get("raw_byte_count")) is not int:
        raise ValueError("invalid managed generation marker")
    seal = GenerationSeal(sink.stream, 1, count, data["raw_byte_count"], _descriptor_digest(descriptor, sink.stream),
                          ordered_receipts_sha256)
    if marker != _encode(seal):
        raise ValueError("managed seal does not match the independent receipt enrollment")
    inspect_published_batch(sink, seal, descriptor=descriptor)
    return seal
