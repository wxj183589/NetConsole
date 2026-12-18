"""Restore one validated descriptor-free transfer into its receiver-owned Raw generation."""

from __future__ import annotations

import os

from netconsole.core.v2_collection_engine import Received
from netconsole.core.v2_identity_contract import RawObject
from netconsole.storage.v2_collection_file_raw import (
    _GENERATION_SEAL, _MAX_RECEIPT, _MAX_RESPONSE, FileReceiptSink, _fsync, _one, _read, _wire,
)
from netconsole.storage.v2_generation_seal import (
    GenerationSeal, _encode, _range, _receipt_hasher, _seal_locked, _summary,
)


def restore_single(sink: FileReceiptSink, observed: Received, seal: GenerationSeal) -> None:
    if (observed.key.stream != sink.stream or seal.stream != sink.stream or
            seal.confirmed_count != 1 or seal.first_sequence != observed.key.sequence or
            seal.source_descriptor_sha256 is not None):
        raise ValueError("single sealed observation of this receiver stream required")
    expected = _range(seal.first_sequence, 1)
    raw_path, receipt_path = sink._locations(observed.key)
    payload = observed.capture.payload
    metadata = _wire(sink._metadata(observed, RawObject.from_bytes(sink.stream.site_id, payload)))
    order = _receipt_hasher(sink.stream, expected, None)
    order.update(metadata + b"\n")
    if len(payload) != seal.raw_byte_count or order.hexdigest() != seal.ordered_receipts_sha256:
        raise ValueError("observation does not reproduce trusted sender seal")
    with sink._validated():
        # New stream, identical interrupted adoption, or identical sealed stream only.
        allowed = {".capture.lock", _GENERATION_SEAL, raw_path.name, receipt_path.name}
        with os.scandir(sink.stream_root) as entries:
            if any(entry.name not in allowed for entry in entries):
                raise ValueError("receiver generation already contains unrelated evidence")
        try:
            marker = _read(sink.stream_root / _GENERATION_SEAL, _MAX_RECEIPT)
        except FileNotFoundError:
            marker = None
        if marker is not None:
            if marker != _encode(seal) or _summary(sink, expected) != seal:
                raise ValueError("receiver generation seal conflict")
            _fsync(sink.stream_root)
            return
        try:
            prior_receipt = _read(receipt_path, _MAX_RECEIPT)
        except FileNotFoundError:
            prior_receipt = None
        if prior_receipt is not None:
            if prior_receipt != metadata or _read(raw_path, _MAX_RESPONSE) != payload:
                raise ValueError("receiver durable receipt conflict")
        else:
            _one(raw_path, payload, _MAX_RESPONSE)
            _one(receipt_path, metadata, _MAX_RECEIPT)
        if _seal_locked(sink, expected) != seal:
            raise ValueError("receiver reproduction differs from the sender seal")
