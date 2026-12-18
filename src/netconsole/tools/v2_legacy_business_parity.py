"""Full-field comparison to the frozen 8.6 legacy SQLite business readback."""

from __future__ import annotations

import math
from dataclasses import dataclass
from hashlib import sha256
from struct import pack
from typing import Iterable

from netconsole.core.v2_identity_contract import TargetRole
from netconsole.core.v2_legacy_observation import LegacyProfile, LegacySegmentBinding
from netconsole.tools.v2_legacy_segment_intake import PreparedLegacyRow, PreparedReceipt, PreparedSegment

FROZEN_REPLAY_COMMIT = "b8ae8de960804b4803470a5e04c9ada31eda036c"
FROZEN_REPLAY_TABLE = "replay_observations"

# Ordered exactly as in 8.6 collection_legacy_replay.py _SCHEMA. Type, not
# SQLite affinity, is part of this comparison; '?' means nullable.
_COLUMNS = (
    ("source_rank", "INTEGER"),
    ("archive_ordinal", "INTEGER"),
    ("source_file", "TEXT"),
    ("line_number", "INTEGER"),
    ("evidence_type", "TEXT"),
    ("archive_line", "BLOB"),
    ("archive_line_sha256", "TEXT"),
    ("sample_raw_json", "TEXT?"),
    ("wire_payload", "BLOB?"),
    ("wire_sha256", "TEXT?"),
    ("target", "TEXT?"),
    ("address_role", "TEXT?"),
    ("peer_port", "INTEGER?"),
    ("transport", "TEXT?"),
    ("received_time", "TEXT?"),
    ("received_timezone", "TEXT?"),
    ("source_time", "TEXT?"),
    ("source_timezone", "TEXT?"),
    ("source_time_origin", "TEXT?"),
    ("sample_time", "TEXT?"),
    ("sample_time_timezone", "TEXT?"),
    ("native_sequence", "INTEGER?"),
    ("peer_sequence", "INTEGER?"),
    ("native_run_id", "TEXT?"),
    ("device_id", "ANY?"),
    ("device_uuid", "TEXT?"),
    ("device_confidence", "TEXT?"),
    ("identity_status", "TEXT?"),
    ("mr_id", "TEXT?"),
    ("report_schema", "INTEGER?"),
    ("archival_parse_status", "TEXT?"),
    ("archival_status", "TEXT?"),
    ("sample_raw_type", "TEXT?"),
    ("backend", "TEXT?"),
    ("truncated", "INTEGER?"),
    ("ok", "INTEGER?"),
    ("observed_rtt_ms", "REAL?"),
    ("observed_loss_percent", "REAL?"),
    ("observation_error", "TEXT?"),
    ("ping_status", "TEXT?"),
    ("rtt_display_ms", "REAL?"),
    ("loss_percent", "REAL?"),
    ("syslog_projection_status", "TEXT?"),
    ("syslog_projection_error", "TEXT?"),
    ("syslog_format", "TEXT?"),
    ("declared_timestamp", "TEXT?"),
    ("declared_epoch_us", "INTEGER?"),
    ("declared_time_quality", "TEXT?"),
    ("syslog_facility", "INTEGER?"),
    ("syslog_severity", "INTEGER?"),
    ("syslog_hostname", "TEXT?"),
    ("syslog_app_name", "TEXT?"),
    ("syslog_message", "TEXT?"),
    ("syslog_projection_input_truncated", "INTEGER?"),
)
FROZEN_REPLAY_COLUMNS = tuple(name for name, _ in _COLUMNS)
_INDEX = {name: i for i, name in enumerate(FROZEN_REPLAY_COLUMNS)}
_DOMAIN = b"netconsole:v2:legacy54-sqlite-readback:v1\0"
FROZEN_SCHEMA_SHA256 = sha256(
    _DOMAIN + FROZEN_REPLAY_COMMIT.encode("ascii") + b"\0"
    + "\n".join(f"{name}:{kind}" for name, kind in _COLUMNS).encode("ascii"),
).hexdigest()
_MISSING_ROW = object()
_MAX_CELL_BYTES = 1024 * 1024
_SQLITE_TYPES = {int: "INTEGER", float: "REAL", str: "TEXT", bytes: "BLOB"}
_SUPPORTED = {
    LegacyProfile.QUICK_PING: (0, "legacy_quick_ping_jsonl"),
    LegacyProfile.SYSLOG_TCP: (1, "legacy_syslog_wire"),
}


class LegacyBusinessMismatch(ValueError):
    """Category and immutable field name only: never display business content."""


@dataclass(frozen=True, slots=True)
class LegacyBusinessCoordinates:
    """Established old replay position from its already authorized source manifest."""

    first_archive_ordinal: int

    def __post_init__(self):
        if type(self.first_archive_ordinal) is not int or not 1 <= self.first_archive_ordinal < (1 << 63):
            raise ValueError("old archive ordinal must be explicitly pinned")


@dataclass(frozen=True, slots=True)
class LegacyBusinessReader:
    """Trusted, read-only caller-supplied result; order and storage classes are mandatory."""

    columns: tuple[str, ...]
    rows: Iterable[tuple]


@dataclass(frozen=True, slots=True)
class LegacyBusinessParity:
    verified_rows: int
    compared_columns_per_row: int
    frozen_schema_sha256: str
    matched_rows_sha256: str


def _cell(value: object, field: str, kind: str, side: str) -> tuple[bytes, bytes]:
    if value is None:
        if kind.endswith("?"):
            return (b"n", b"")
        raise LegacyBusinessMismatch(f"{side}: missing required {field}")
    actual = _SQLITE_TYPES.get(type(value))
    if actual is None or kind.rstrip("?") not in {actual, "ANY"}:
        raise LegacyBusinessMismatch(f"{side}: wrong SQLite storage class for {field}")
    if type(value) is int:
        if not -(1 << 63) <= value < (1 << 63):
            raise LegacyBusinessMismatch(f"{side}: invalid SQLite integer for {field}")
        return b"i", pack("!q", value)
    if type(value) is float:
        if not math.isfinite(value):
            raise LegacyBusinessMismatch(f"{side}: nonfinite REAL for {field}")
        return b"r", pack("!d", value)
    if len(value) > _MAX_CELL_BYTES:
        raise LegacyBusinessMismatch(f"{side}: oversized value in {field}")
    try:
        payload = value if type(value) is bytes else value.encode("utf-8")
    except UnicodeEncodeError:
        raise LegacyBusinessMismatch(f"{side}: invalid UTF-8 text in {field}") from None
    if len(payload) > _MAX_CELL_BYTES:
        raise LegacyBusinessMismatch(f"{side}: oversized value in {field}")
    return (b"b" if type(value) is bytes else b"t"), payload


def _provenance(
    row: tuple, entry: PreparedLegacyRow, binding: LegacySegmentBinding, coords: LegacyBusinessCoordinates, side: str,
) -> None:
    mapped = entry.observation
    ordinal = mapped.envelope.key.sequence
    attachment = mapped.attachment
    rank, evidence = _SUPPORTED[binding.origin.profile]
    provenance = mapped.immutable_metadata
    controls = {
        "source_rank": rank,
        "archive_ordinal": coords.first_archive_ordinal + ordinal - 1,
        "source_file": binding.origin.segment_name,
        "line_number": ordinal,
        "evidence_type": evidence,
        "archive_line": mapped.historical_row,
        "archive_line_sha256": mapped.envelope.raw.sha256,
        "wire_payload": attachment.content if attachment else None,
        "wire_sha256": attachment.raw.sha256 if attachment else None,
        "address_role": None if mapped.envelope.role is TargetRole.UNKNOWN else mapped.envelope.role.value,
        "target": provenance["legacy_target_hint"],
        "transport": provenance["archived_transport"],
        "native_sequence": provenance["legacy_native_sequence"],
        "native_run_id": provenance["legacy_run"],
        "received_time": provenance["received_time_text"],
        "received_timezone": provenance["received_time_zone_basis"],
        "source_time": provenance["reported_time_text"],
        "source_timezone": provenance["reported_time_zone_basis"],
        "source_time_origin": provenance["reported_time_source_basis"],
        "sample_time": provenance["sample_time_text"],
        "sample_time_timezone": provenance["sample_time_zone_basis"],
    }
    for field, expected in controls.items():
        value = row[_INDEX[field]]
        if type(value) is not type(expected) or value != expected:
            raise LegacyBusinessMismatch(f"{side}: prepared source evidence disagrees in {field}")


def compare_legacy_business_readback(
    prepared: PreparedSegment,
    binding: LegacySegmentBinding,
    coords: LegacyBusinessCoordinates,
    *,
    expected: PreparedReceipt,
    reference: LegacyBusinessReader,
    candidate: LegacyBusinessReader,
) -> LegacyBusinessParity:
    """Verify entire ingress, then stream two independent 54-column readbacks.

    This opens no files or DB and does not itself run either business parser.
    The caller must supply separately obtained, correctly scoped result streams.
    """
    if (
        type(prepared) is not PreparedSegment or type(binding) is not LegacySegmentBinding
        or type(coords) is not LegacyBusinessCoordinates or binding.origin.profile not in _SUPPORTED
    ):
        raise ValueError("frozen 54-column replay supports only verified historical Quick Ping and Syslog")
    for side, reader in (("reference", reference), ("candidate", candidate)):
        if type(reader) is not LegacyBusinessReader or reader.columns != FROZEN_REPLAY_COLUMNS:
            raise LegacyBusinessMismatch(f"{side}: frozen 54-column order differs")
    if reference is candidate or reference.rows is candidate.rows:
        raise LegacyBusinessMismatch("independent reference and candidate result streams required")
    prepared.verify_for(binding, expected)
    reference_rows = iter(reference.rows)
    candidate_rows = iter(candidate.rows)
    if reference_rows is candidate_rows:
        raise LegacyBusinessMismatch("readback streams share one cursor")
    digest = sha256(_DOMAIN + bytes.fromhex(FROZEN_SCHEMA_SHA256))
    count = 0
    for entry in prepared.rows():
        count += 1
        left = next(reference_rows, _MISSING_ROW)
        right = next(candidate_rows, _MISSING_ROW)
        for side, row in (("reference", left), ("candidate", right)):
            if type(row) is not tuple or len(row) != len(_COLUMNS):
                raise LegacyBusinessMismatch(f"{side}: expected a complete 54-column record for prepared row {count}")
            _provenance(row, entry, binding, coords, side)
        for column, a, b in zip(_COLUMNS, left, right, strict=True):
            field, kind = column
            left_cell = _cell(a, field, kind, "reference")
            right_cell = _cell(b, field, kind, "candidate")
            if left_cell != right_cell:
                raise LegacyBusinessMismatch(f"row {count}: full-field readback differs in {field}")
            tag, payload = left_cell
            digest.update(tag + pack("!I", len(payload)))
            digest.update(payload)
    if next(reference_rows, _MISSING_ROW) is not _MISSING_ROW or next(candidate_rows, _MISSING_ROW) is not _MISSING_ROW:
        raise LegacyBusinessMismatch("readback has trailing records beyond the prepared segment")
    return LegacyBusinessParity(count, len(FROZEN_REPLAY_COLUMNS), FROZEN_SCHEMA_SHA256, digest.hexdigest())
