"""Pure B12 mapping of externally verified historical observation rows."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Iterable, Mapping

from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ObservationEnvelope,
    ObservationKey,
    RawObject,
    StreamKey,
    TargetRole,
    _hash,
    _num,
    _uuid,
    immutable_metadata_digest,
)

_LEGACY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
_INVALID_SEGMENT_CHAR = re.compile(r'[\\:\x00-\x1f\x7f<>?"*|]')
_ROW_LIMIT = 1024 * 1024
_HEARTBEAT_ROW_LIMIT = 64 * 1024
_TCP_PAYLOAD_LIMIT = 256 * 1024
_MAX_SEGMENT_BINDINGS = 100_000
MetadataValue = str | int | bool | None


class LegacyProfile(Enum):
    QUICK_PING = "legacy_quick_ping_jsonl"
    SYSLOG_TCP = "legacy_syslog_tcp_jsonl"
    HEARTBEAT = "legacy_heartbeat_structured_jsonl"


class LegacyAttachmentKind(Enum):
    ARCHIVED_SYSLOG_TCP_APPLICATION_PAYLOAD = "archived_syslog_tcp_application_payload"


def _text(value: str | None, limit: int = 1024) -> None:
    if value is None:
        return
    if type(value) is not str or not value.strip() or len(value) > limit:
        raise ValueError("invalid archived metadata text")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("invalid archived metadata text") from exc


@dataclass(frozen=True, slots=True)
class LegacySegmentOrigin:
    """Key and decoded-byte pin from a verified legacy file/segment description."""

    issuer_id: str
    site_slug: str = field(repr=False)
    collection_id: str
    segment_name: str = field(repr=False)
    decoded_sha256: str
    profile: LegacyProfile
    record_count: int

    def __post_init__(self) -> None:
        _uuid(self.issuer_id)
        _hash(self.decoded_sha256)
        _num(self.record_count)
        for value in (self.site_slug, self.collection_id):
            if type(value) is not str or not _LEGACY_ID.fullmatch(value):
                raise ValueError("invalid legacy site/collection identifier")
        _text(self.segment_name, 512)
        if (
            type(self.segment_name) is not str
            or _INVALID_SEGMENT_CHAR.search(self.segment_name)
            or any(not p or p in (".", "..") or p.endswith((" ", ".")) for p in self.segment_name.split("/"))
        ):
            raise ValueError("legacy segment must be a portable relative provenance name")
        if type(self.profile) is not LegacyProfile:
            raise ValueError("explicit verified legacy source profile required")


@dataclass(frozen=True, slots=True)
class LegacySegmentBinding:
    """Explicitly adopted, repeatable mapping: one original segment per sequence namespace."""

    origin: LegacySegmentOrigin
    stream: StreamKey

    def __post_init__(self) -> None:
        if type(self.origin) is not LegacySegmentOrigin or type(self.stream) is not StreamKey:
            raise ValueError("typed issuer-scoped origin and adopted stream required")


def validate_legacy_segment_bindings(bindings: Iterable[LegacySegmentBinding]) -> None:
    """Check exact-replay/no-remapping and no namespace collisions before streaming."""
    origins: dict[tuple[str, str, str, str], LegacySegmentBinding] = {}
    streams: dict[StreamKey, LegacySegmentOrigin] = {}
    for index, binding in enumerate(bindings):
        if index >= _MAX_SEGMENT_BINDINGS or type(binding) is not LegacySegmentBinding:
            raise ValueError("too many or invalid legacy segment bindings")
        origin = binding.origin
        key = (origin.issuer_id, origin.site_slug, origin.collection_id, origin.segment_name.casefold())
        if origins.setdefault(key, binding) != binding:
            raise ValueError("legacy origin has conflicting adopted scope, profile or decoded pin")
        if streams.setdefault(binding.stream, origin) != origin:
            raise ValueError("different legacy segments cannot share an observation namespace")


@dataclass(frozen=True, slots=True)
class RecordedClock:
    """Exactly as supplied by the verified profile; never date- or zone-normalized here."""

    original_text: str = field(repr=False)
    timezone_basis: str | None = None
    source_basis: str | None = None

    def __post_init__(self) -> None:
        if self.original_text is None:
            raise ValueError("clock marker requires original time evidence")
        _text(self.original_text)
        _text(self.timezone_basis, 64)
        _text(self.source_basis, 128)


@dataclass(frozen=True, slots=True)
class VerifiedLegacyRow:
    """Input contract with a profile-aware verifier; this type is not itself a verifier."""

    origin: LegacySegmentOrigin
    ordinal: int
    raw_line: bytes = field(repr=False)
    role: TargetRole
    legacy_run_id: str | None = None
    native_sequence: int | None = None
    legacy_event_id: str | None = None
    target_hint: str | None = field(default=None, repr=False)
    reported_clock: RecordedClock | None = None
    received_clock: RecordedClock | None = None
    sample_clock: RecordedClock | None = None
    explicit_gap: bool = False
    transport: str | None = None
    tcp_payload: bytes | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if type(self.origin) is not LegacySegmentOrigin or type(self.role) is not TargetRole:
            raise ValueError("verified origin and explicit target role required")
        _num(self.ordinal)
        if self.ordinal > self.origin.record_count:
            raise ValueError("legacy ordinal exceeds the verified segment row count")
        if self.native_sequence is not None:
            _num(self.native_sequence, 0)
        for text in (self.legacy_run_id, self.legacy_event_id, self.target_hint):
            _text(text)
        for clock in (self.reported_clock, self.received_clock, self.sample_clock):
            if clock is not None and type(clock) is not RecordedClock:
                raise ValueError("clock evidence requires a typed marker")
        limit = _HEARTBEAT_ROW_LIMIT if self.origin.profile is LegacyProfile.HEARTBEAT else _ROW_LIMIT
        if (
            type(self.raw_line) is not bytes or not 0 < len(self.raw_line) <= limit
            or b"\n" in self.raw_line.removesuffix(b"\n")
            or (self.ordinal != 1 and self.raw_line.startswith(b"\xef\xbb\xbf"))
        ):
            raise ValueError("invalid raw historical row boundary")
        if type(self.explicit_gap) is not bool:
            raise ValueError("gap flag must preserve explicit source evidence")
        if self.origin.profile is LegacyProfile.SYSLOG_TCP:
            if (type(self.transport) is not str or not self.transport.isascii() or self.transport.lower() != "tcp") and not (
                self.transport is None and self.explicit_gap and self.tcp_payload is None
            ):
                raise ValueError("Syslog attachment requires explicitly archived TCP")
            if self.tcp_payload is None:
                if not self.explicit_gap:
                    raise ValueError("complete Syslog row is missing its archived TCP payload")
            elif type(self.tcp_payload) is not bytes or len(self.tcp_payload) > _TCP_PAYLOAD_LIMIT:
                raise ValueError("invalid archived TCP application payload")
        elif self.transport is not None or self.tcp_payload is not None:
            raise ValueError("historical Ping/Heartbeat JSON cannot supply wire evidence")


@dataclass(frozen=True, slots=True)
class LegacyAttachment:
    kind: LegacyAttachmentKind
    raw: RawObject
    content: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class MappedLegacyObservation:
    envelope: ObservationEnvelope
    historical_row: bytes = field(repr=False)
    immutable_metadata: Mapping[str, MetadataValue] = field(repr=False)
    attachment: LegacyAttachment | None


def map_legacy_observation(
    row: VerifiedLegacyRow, binding: LegacySegmentBinding, *, expected_site_id: str,
) -> MappedLegacyObservation:
    """Convert one authorized row; do not open files, verify bundles, or adopt origin IDs."""
    _uuid(expected_site_id)
    if type(row) is not VerifiedLegacyRow or type(binding) is not LegacySegmentBinding:
        raise ValueError("typed legacy observation and adopted binding required")
    if binding.stream.site_id != expected_site_id or row.origin != binding.origin:
        raise ValueError("legacy source does not match the explicitly selected site/issuer/segment")
    attachment = None
    if row.tcp_payload is not None:
        attachment = LegacyAttachment(
            LegacyAttachmentKind.ARCHIVED_SYSLOG_TCP_APPLICATION_PAYLOAD,
            RawObject.from_bytes(expected_site_id, row.tcp_payload), row.tcp_payload,
        )
    metadata: dict[str, MetadataValue] = {
        "legacy_issuer": row.origin.issuer_id,
        "legacy_site": row.origin.site_slug,
        "legacy_collection": row.origin.collection_id,
        "legacy_segment": row.origin.segment_name,
        "legacy_segment_decoded_sha256": row.origin.decoded_sha256,
        "legacy_segment_record_count": row.origin.record_count,
        "legacy_ordinal": row.ordinal,
        "legacy_run": row.legacy_run_id,
        "legacy_native_sequence": row.native_sequence,
        "legacy_event_id": row.legacy_event_id,
        "legacy_target_hint": row.target_hint,
        "explicit_gap": row.explicit_gap,
        "archived_transport": row.transport,
        "attachment_kind": attachment.kind.value if attachment else None,
        "attachment_sha256": attachment.raw.sha256 if attachment else None,
        "attachment_length": attachment.raw.byte_length if attachment else None,
    }
    for kind, clock in (
        ("reported", row.reported_clock), ("received", row.received_clock), ("sample", row.sample_clock),
    ):
        metadata[f"{kind}_time_text"] = clock.original_text if clock else None
        metadata[f"{kind}_time_zone_basis"] = clock.timezone_basis if clock else None
        metadata[f"{kind}_time_source_basis"] = clock.source_basis if clock else None
    envelope = ObservationEnvelope(
        ObservationKey(binding.stream, row.ordinal), RawObject.from_bytes(expected_site_id, row.raw_line),
        CaptureFormat.HISTORICAL_JSON, row.origin.profile.value, row.role, immutable_metadata_digest(metadata),
    )
    return MappedLegacyObservation(envelope, row.raw_line, MappingProxyType(metadata), attachment)
