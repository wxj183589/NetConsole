"""Explicit TEST-only prepared legacy segment to History locator bridge."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import islice

from netconsole.core.v2_legacy_observation import LegacySegmentBinding
from netconsole.repositories.v2_shadow import LegacyCatalogReceipt, Shadow
from netconsole.tools.v2_legacy_segment_intake import PreparedReceipt, PreparedSegment


@dataclass(frozen=True, slots=True)
class CatalogedLegacySegment:
    verified_rows: int
    new_observations: int
    replayed_observations: int
    already_complete: bool


def _records(prepared: PreparedSegment):
    for entry in prepared.rows():
        mapped = entry.observation
        yield mapped.envelope, entry.decoded_byte_offset, dict(mapped.immutable_metadata)


def catalog_prepared_segment(
    shadow: Shadow,
    prepared: PreparedSegment,
    binding: LegacySegmentBinding,
    *,
    expected: PreparedReceipt,
    chunk_size: int = 128,
) -> CatalogedLegacySegment:
    """Recover/copy verified locators; does not store raw bodies or publish a data root.

    The caller must carry the adopted upstream authority and full independently
    pinned ingress controls into preparation and this verification step. To read
    body bytes again, retain that privately pinned source and rerun preparation.
    """
    if (
        type(shadow) is not Shadow or not shadow.legacy_history
        or type(prepared) is not PreparedSegment or type(expected) is not PreparedReceipt
        or shadow.site != expected.stream.site_id
        or type(chunk_size) is not int or not 1 <= chunk_size <= 256
    ):
        raise ValueError("explicit compatible TEST shadow and bound ingress required")
    prepared.verify_for(binding, expected)
    receipt = LegacyCatalogReceipt(
        expected.stream, expected.decoded_sha256, expected.decoded_length,
        expected.record_count, expected.staged_sha256,
    )
    was_complete = shadow.prepare_legacy_ingress(receipt)
    added = 0
    if not was_complete:
        records = _records(prepared)
        while chunk := list(islice(records, chunk_size)):
            added += shadow.stage_legacy_records(receipt, chunk)
    shadow.complete_legacy_ingress(receipt, _records(prepared))
    return CatalogedLegacySegment(receipt.record_count, added, receipt.record_count - added, was_complete)
