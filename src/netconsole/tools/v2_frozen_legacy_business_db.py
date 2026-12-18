"""Optional TEST candidate persistence and verified two-BLOB recombination."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import islice
from typing import Iterator

from netconsole.core.v2_legacy_business_contract import FROZEN_REPLAY_COLUMNS, FROZEN_SCHEMA_SHA256
from netconsole.core.v2_legacy_observation import LegacySegmentBinding
from netconsole.repositories.v2_legacy_business_store import (
    CandidateCompletion,
    CandidateScope,
    CandidateStoreConflict,
    LegacyCandidateStore,
    StoredCandidateRow,
)
from netconsole.tools.v2_frozen_legacy_adapter import FROZEN_LEGACY_ADAPTER_VERSION, FrozenLegacyProfileAdapter
from netconsole.tools.v2_legacy_business_parity import LegacyBusinessCoordinates, LegacyBusinessReader, _provenance
from netconsole.tools.v2_legacy_segment_intake import PreparedLegacyRow, PreparedReceipt, PreparedSegment

_RAW_FIELDS = {"archive_line", "wire_payload"}
_STORED_COLUMNS = tuple(name for name in FROZEN_REPLAY_COLUMNS if name not in _RAW_FIELDS)


@dataclass(frozen=True, slots=True)
class BusinessPersistenceResult:
    completion: CandidateCompletion
    new_rows: int
    replayed_rows: int


def pinned_candidate_scope(
    binding: LegacySegmentBinding, coords: LegacyBusinessCoordinates, expected: PreparedReceipt,
) -> CandidateScope:
    if (
        type(binding) is not LegacySegmentBinding or type(coords) is not LegacyBusinessCoordinates
        or type(expected) is not PreparedReceipt or binding.stream != expected.stream
        or binding.origin.decoded_sha256 != expected.decoded_sha256
        or binding.origin.record_count != expected.record_count
    ):
        raise ValueError("explicit matching adopted segment and prepared receipt required")
    return CandidateScope(
        expected.stream, binding.origin.profile.value, FROZEN_LEGACY_ADAPTER_VERSION,
        FROZEN_SCHEMA_SHA256, expected.decoded_sha256, expected.decoded_length,
        expected.record_count, expected.staged_sha256, coords.first_archive_ordinal,
    )


def _require(
    store: LegacyCandidateStore, prepared: PreparedSegment, binding: LegacySegmentBinding,
    coords: LegacyBusinessCoordinates, expected: PreparedReceipt,
) -> None:
    if type(store) is not LegacyCandidateStore or type(prepared) is not PreparedSegment:
        raise ValueError("explicit TEST candidate store and prepared segment required")
    if store.scope != pinned_candidate_scope(binding, coords, expected):
        raise CandidateStoreConflict("candidate store pin disagrees with authorized input")
    prepared.verify_for(binding, expected)


def _locator(entry: PreparedLegacyRow) -> tuple:
    mapped = entry.observation
    attachment = mapped.attachment
    return (
        entry.decoded_byte_offset, mapped.envelope.raw.byte_length,
        None if attachment is None else attachment.raw.byte_length,
        None if attachment is None else attachment.kind.value, mapped.envelope.metadata_sha256,
    )


def _computed(
    adapter: FrozenLegacyProfileAdapter, prepared: PreparedSegment, binding: LegacySegmentBinding,
    coords: LegacyBusinessCoordinates, expected: PreparedReceipt,
) -> Iterator[StoredCandidateRow]:
    reader = adapter.business_reader(prepared, binding, coords, expected=expected)
    for entry, cells in zip(prepared.rows(), reader.rows, strict=True):
        _provenance(cells, entry, binding, coords, "computed")
        fields = tuple(value for name, value in zip(FROZEN_REPLAY_COLUMNS, cells, strict=True) if name not in _RAW_FIELDS)
        yield StoredCandidateRow(fields, *_locator(entry))


def persist_frozen_business_candidate(
    store: LegacyCandidateStore, adapter: FrozenLegacyProfileAdapter, prepared: PreparedSegment,
    binding: LegacySegmentBinding, coords: LegacyBusinessCoordinates, *,
    expected: PreparedReceipt, chunk_size: int = 128,
) -> BusinessPersistenceResult:
    if (
        type(adapter) is not FrozenLegacyProfileAdapter or adapter.profile is not binding.origin.profile
        or type(chunk_size) is not int or not 1 <= chunk_size <= 256
    ):
        raise ValueError("explicit frozen profile and bounded candidate chunk size required")
    _require(store, prepared, binding, coords, expected)
    records = _computed(adapter, prepared, binding, coords, expected)
    added = 0
    while chunk := list(islice(records, chunk_size)):
        added += store.stage(chunk)
    completion = store.complete(_computed(adapter, prepared, binding, coords, expected))
    return BusinessPersistenceResult(completion, added, expected.record_count - added)


def sqlite_business_reader(
    store: LegacyCandidateStore, prepared: PreparedSegment, binding: LegacySegmentBinding,
    coords: LegacyBusinessCoordinates, *, expected: PreparedReceipt,
) -> LegacyBusinessReader:
    """Read actual SQLite fields; use matching prepared original bytes for BLOB cells only."""
    _require(store, prepared, binding, coords, expected)

    def result_rows():
        for record, entry in zip(store.rows(), prepared.rows(), strict=True):
            if (
                record.decoded_offset, record.archive_line_length, record.tcp_payload_length,
                record.attachment_kind, record.mapped_metadata_sha256,
            ) != _locator(entry):
                raise CandidateStoreConflict("persisted external-raw locator disagrees with prepared evidence")
            cells = dict(zip(_STORED_COLUMNS, record.fields, strict=True))
            mapped = entry.observation
            cells["archive_line"] = mapped.historical_row
            cells["wire_payload"] = None if mapped.attachment is None else mapped.attachment.content
            row = tuple(cells[name] for name in FROZEN_REPLAY_COLUMNS)
            _provenance(row, entry, binding, coords, "SQLite readback")
            yield row

    return LegacyBusinessReader(FROZEN_REPLAY_COLUMNS, result_rows())
