"""Adopt one already-validated, finite descriptor-free generation in private TEST Raw."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from netconsole.core.v2_collection_engine import Received
from netconsole.core.v2_identity_contract import RawObject
from netconsole.storage.v2_collection_file_raw import (
    _GENERATION_SEAL, _MAX_RECEIPT, FileReceiptSink, _fsync, _read, _wire,
)
from netconsole.storage.v2_generation_seal import GenerationSeal, _encode, _range, _receipt_hasher, _seal_locked
from netconsole.storage.v2_sealed_transfer import MAX_RECEIVER_BATCH_BYTES, MAX_RECEIVER_RECORDS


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


def restore_batch(sink: FileReceiptSink, items: tuple[Received, ...], seal: GenerationSeal) -> GenerationSeal:
    if (type(items) is not tuple or not 2 <= len(items) <= MAX_RECEIVER_RECORDS
            or seal.stream != sink.stream or seal.source_descriptor_sha256 is not None
            or seal.confirmed_count != len(items) or seal.raw_byte_count > MAX_RECEIVER_BATCH_BYTES):
        raise ValueError("finite descriptor-free generation required")
    interval = _range(seal.first_sequence, len(items))
    order = _receipt_hasher(sink.stream, interval, None)
    marker = sink.stream_root / _GENERATION_SEAL
    intent = sink.stream_root / (".batch-intent-" + seal.ordered_receipts_sha256)
    stage = sink.stream_root / (".batch-stage-" + seal.ordered_receipts_sha256)
    allowed = {".capture.lock", marker.name, intent.name, stage.name}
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
