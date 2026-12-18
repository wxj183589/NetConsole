"""Phase B01 pure identity contract. No I/O or default product registration."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
from uuid import UUID

SCHEMA_VERSION = 1
MAX_SAFE_INTEGER = (1 << 53) - 1
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_TOKEN = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")


def _uuid(value: str) -> None:
    if type(value) is not str:
        raise ValueError("UUID must be a canonical string")
    try:
        result = UUID(value)
    except ValueError as exc:
        raise ValueError("invalid UUID") from exc
    if result.int == 0 or str(result) != value:
        raise ValueError("UUID must be non-nil, lowercase and hyphenated")


def _num(value: int, lower: int = 1) -> None:
    if type(value) is not int or not lower <= value <= MAX_SAFE_INTEGER:
        raise ValueError("integer outside the supported wire range")


def _token(value: str) -> None:
    if type(value) is not str or not _TOKEN.fullmatch(value):
        raise ValueError("invalid contract token")


def _hash(value: str) -> None:
    if type(value) is not str or not _SHA256.fullmatch(value):
        raise ValueError("invalid SHA-256")


@dataclass(frozen=True, slots=True)
class DeviceKey:
    site_id: str
    device_id: str

    def __post_init__(self) -> None:
        _uuid(self.site_id)
        _uuid(self.device_id)


@dataclass(frozen=True, slots=True)
class LocalDeviceBinding:
    """A short key resolves inside one site and one authority only."""

    authority_id: str
    local_id: int
    device: DeviceKey
    incarnation_id: str
    domain: str

    def __post_init__(self) -> None:
        _uuid(self.authority_id)
        _uuid(self.incarnation_id)
        _token(self.domain)
        _num(self.local_id)
        if type(self.device) is not DeviceKey:
            raise ValueError("device must be a scoped DeviceKey")

    @property
    def scope_key(self) -> tuple[str, str, str, str, int]:
        return self.device.site_id, self.authority_id, self.incarnation_id, self.domain, self.local_id



@dataclass(frozen=True, slots=True)
class LegacySiteAlias:
    issuer_id: str
    original: str

    def __post_init__(self) -> None:
        _uuid(self.issuer_id)
        if type(self.original) is not str or not self.original.startswith("site-"):
            raise ValueError("legacy site alias must start with site-")
        _uuid(self.original[5:])

    @property
    def legacy_uuid_body(self) -> str:
        # Not authority to establish a V2 Site ID.
        return self.original[5:]


def immutable_metadata_digest(fields: dict[str, str | int | bool | None]) -> str:
    """Canonical UTF-8 metadata v1: flat map, ASCII keys, no floats."""
    if type(fields) is not dict:
        raise ValueError("metadata requires a flat mapping")
    for key, value in fields.items():
        _token(key)
        if type(value) is int and not -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
            raise ValueError("metadata integer outside the wire range")
        if value is not None and type(value) not in {str, int, bool}:
            raise ValueError("unsupported metadata value")
    try:
        data = json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("metadata must be valid UTF-8") from exc
    return sha256(b"netconsole:v2:immutable-metadata:v1\0" + data).hexdigest()


@dataclass(frozen=True, slots=True)
class StreamKey:
    site_id: str
    source_id: str
    session_id: str
    generation_id: str

    def __post_init__(self) -> None:
        for value in (self.site_id, self.source_id, self.session_id, self.generation_id):
            _uuid(value)


@dataclass(frozen=True, slots=True)
class ObservationKey:
    stream: StreamKey
    sequence: int

    def __post_init__(self) -> None:
        if type(self.stream) is not StreamKey:
            raise ValueError("an observation requires a StreamKey")
        _num(self.sequence)


@dataclass(frozen=True, slots=True)
class RawObject:
    site_id: str
    sha256: str
    byte_length: int

    def __post_init__(self) -> None:
        _uuid(self.site_id)
        _hash(self.sha256)
        _num(self.byte_length, 0)

    @classmethod
    def from_bytes(cls, site_id: str, data: bytes) -> RawObject:
        if type(data) is not bytes:
            raise ValueError("raw object requires immutable bytes")
        return cls(site_id, sha256(data).hexdigest(), len(data))


class TargetRole(Enum):
    PRIMARY = "PRIMARY"
    BACKUP = "BACKUP"
    UNKNOWN = "UNKNOWN"


class CaptureFormat(Enum):
    HISTORICAL_JSON = "historical_json"
    CLI_RESPONSE_TEXT = "cli_response_text"
    CLI_STREAM_FRAGMENT = "cli_stream_fragment"
    CAPTURED_FRAME = "captured_frame"
    # TCP/UDP application payload only, not a packet or a complete wire frame.
    SYSLOG_APPLICATION_BYTES = "syslog_application_bytes"
    # Combined child stdout/stderr; never raw ICMP or a packet capture.
    PROCESS_OUTPUT_BYTES = "process_output_bytes"


@dataclass(frozen=True, slots=True)
class ObservationEnvelope:
    key: ObservationKey
    raw: RawObject
    capture_format: CaptureFormat
    source_profile: str
    role: TargetRole
    # Digest of canonical typed, immutable metadata (including original time
    # evidence). Parser version and admin/receive-at-import time are excluded.
    metadata_sha256: str

    def __post_init__(self) -> None:
        if type(self.key) is not ObservationKey or type(self.raw) is not RawObject:
            raise ValueError("observation requires typed key and raw object")
        if self.key.stream.site_id != self.raw.site_id:
            raise ValueError("raw objects cannot cross the observation's site")
        if type(self.capture_format) is not CaptureFormat or type(self.role) is not TargetRole:
            raise ValueError("format and target role must be explicit")
        _token(self.source_profile)
        _hash(self.metadata_sha256)


@dataclass(frozen=True, slots=True)
class BatchKey:
    stream: StreamKey
    first_sequence: int
    last_sequence: int

    def __post_init__(self) -> None:
        if type(self.stream) is not StreamKey:
            raise ValueError("a batch requires one StreamKey")
        _num(self.first_sequence)
        _num(self.last_sequence)
        if self.last_sequence < self.first_sequence:
            raise ValueError("invalid batch range")


class ReplayDisposition(Enum):
    NEW = "NEW"
    IDENTICAL_REPLAY = "IDENTICAL_REPLAY"
    CONFLICT = "CONFLICT"


def classify_replay(previous: ObservationEnvelope | None, incoming: ObservationEnvelope) -> ReplayDisposition:
    """Compare a single lookup result; a mismatched key indicates caller error."""
    if type(incoming) is not ObservationEnvelope:
        raise ValueError("incoming observation must be a typed envelope")
    if previous is None:
        return ReplayDisposition.NEW
    if type(previous) is not ObservationEnvelope or previous.key != incoming.key:
        raise ValueError("previous observation must match the incoming key")
    if previous == incoming:
        return ReplayDisposition.IDENTICAL_REPLAY
    return ReplayDisposition.CONFLICT
