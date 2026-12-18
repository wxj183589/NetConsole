"""Stage a pinned decoded legacy segment, without publication, in Linux TEST only."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from struct import Struct
from types import MappingProxyType
from typing import BinaryIO, Iterator, Protocol

from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ObservationEnvelope,
    ObservationKey,
    RawObject,
    StreamKey,
    TargetRole,
    _hash,
    _uuid,
    immutable_metadata_digest,
)
from netconsole.core.v2_legacy_observation import (
    LegacyAttachment,
    LegacyAttachmentKind,
    LegacyProfile,
    LegacySegmentBinding,
    LegacySegmentOrigin,
    MappedLegacyObservation,
    VerifiedLegacyRow,
    map_legacy_observation,
)

MAX_DECODED_BYTES = 64 * 1024 * 1024
MAX_ROW_COUNT = 250_000
_MAX_STAGED_BYTES = 128 * 1024 * 1024
_MAX_METADATA_BYTES = 65_536
_IO_CHUNK = 256 * 1024
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.(?:ndjson|jsonl)\Z")
_HEADER = Struct("!QIII")


class LegacySegmentIntegrityError(ValueError):
    """The pinned segment could not be staged as a complete immutable observation set."""


class VerifiedProfileParser(Protocol):
    """Trusted profile-specific adapter; no writes, networking or identity inference."""

    profile: LegacyProfile

    def __call__(self, origin: LegacySegmentOrigin, ordinal: int, line: bytes) -> VerifiedLegacyRow:
        """Validate one source record and retain its original bytes."""


@dataclass(frozen=True, slots=True)
class PreparedReceipt:
    stream: StreamKey
    decoded_sha256: str
    decoded_length: int
    record_count: int
    staged_sha256: str

    def is_replay_of(self, previous: PreparedReceipt | None) -> bool:
        """A caller must supply the earlier committed receipt for this stream, if any."""
        if previous is None:
            return False
        if type(previous) is not PreparedReceipt or previous.stream != self.stream:
            raise ValueError("previous receipt must match this stream")
        if self != previous:
            raise LegacySegmentIntegrityError("conflicting receipt for adopted legacy stream")
        return True


@dataclass(frozen=True, slots=True)
class PreparedLegacyRow:
    decoded_byte_offset: int
    observation: MappedLegacyObservation


@dataclass(frozen=True, slots=True)
class PreparedSegment:
    receipt: PreparedReceipt
    _origin: LegacySegmentOrigin = field(repr=False)
    _spool: BinaryIO = field(repr=False)

    def verify_for(self, binding: LegacySegmentBinding, expected: PreparedReceipt) -> None:
        """Recheck an independently authorized ingress binding and entire private spool."""
        if (
            type(binding) is not LegacySegmentBinding or type(expected) is not PreparedReceipt
            or self.receipt != expected or self._origin != binding.origin or expected.stream != binding.stream
            or expected.decoded_sha256 != binding.origin.decoded_sha256
            or expected.record_count != binding.origin.record_count
            or not 1 <= expected.record_count <= MAX_ROW_COUNT
            or not 1 <= expected.decoded_length <= MAX_DECODED_BYTES
        ):
            raise LegacySegmentIntegrityError("prepared receipt or adopted scope does not match expected ingress")
        _hash(expected.staged_sha256)
        spool = self._spool
        spool.seek(0)
        staged_hash = sha256(b"netconsole:v2:staged-legacy-segment:v1\0")
        while chunk := spool.read(_IO_CHUNK):
            if spool.tell() > _MAX_STAGED_BYTES:
                raise LegacySegmentIntegrityError("prepared segment exceeds staging budget")
            staged_hash.update(chunk)
        if staged_hash.hexdigest() != expected.staged_sha256:
            raise LegacySegmentIntegrityError("private prepared digest does not match receipt")
        decoded_sha = sha256()
        offset = 0
        count = 0
        for entry in self.rows():
            count += 1
            if entry.decoded_byte_offset != offset:
                raise LegacySegmentIntegrityError("verified line offsets are not contiguous")
            line = entry.observation.historical_row
            decoded_sha.update(line)
            offset += len(line)
        if spool.read(1) or (offset, count, decoded_sha.hexdigest()) != (
            expected.decoded_length, expected.record_count, expected.decoded_sha256,
        ):
            raise LegacySegmentIntegrityError("prepared rows do not match decoded source receipt")

    def rows(self) -> Iterator[PreparedLegacyRow]:
        """Read prefetched rows, with independent cursors for interleaved readback."""
        spool = self._spool
        position = 0
        for ordinal in range(1, self.receipt.record_count + 1):
            spool.seek(position)
            offset, metadata_len, raw_len, attachment_len = _HEADER.unpack(spool.read(_HEADER.size))
            if not 0 < metadata_len <= _MAX_METADATA_BYTES or not 0 < raw_len <= 1024 * 1024 or attachment_len > 256 * 1024:
                raise LegacySegmentIntegrityError("private staged record frame is not bounded")
            metadata = json.loads(spool.read(metadata_len))
            metadata_fields = metadata["fields"]
            line = spool.read(raw_len)
            payload = spool.read(attachment_len)
            position = spool.tell()
            site_id = self.receipt.stream.site_id
            attachment = None
            raw = RawObject.from_bytes(site_id, line)
            if raw.sha256 != metadata["row_sha256"] or immutable_metadata_digest(metadata_fields) != metadata["fields_sha256"]:
                raise LegacySegmentIntegrityError("private staged record verification failed")
            if metadata_fields["attachment_kind"] is not None:
                payload_object = RawObject.from_bytes(site_id, payload)
                if (
                    payload_object.sha256 != metadata_fields["attachment_sha256"]
                    or payload_object.byte_length != metadata_fields["attachment_length"]
                ):
                    raise LegacySegmentIntegrityError("private staged attachment verification failed")
                attachment = LegacyAttachment(
                    LegacyAttachmentKind(metadata_fields["attachment_kind"]),
                    payload_object,
                    payload,
                )
            envelope = ObservationEnvelope(
                ObservationKey(self.receipt.stream, ordinal),
                raw,
                CaptureFormat.HISTORICAL_JSON,
                self._origin.profile.value,
                TargetRole(metadata["role"]),
                metadata["fields_sha256"],
            )
            yield PreparedLegacyRow(
                offset,
                MappedLegacyObservation(envelope, line, MappingProxyType(metadata_fields), attachment),
            )


def _private_root(root: Path) -> Path:
    if (
        sys.platform != "linux"
        or runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
    ):
        raise ValueError("Linux explicit TEST mode and production write denial required")
    base = safe_path(repository_workspace_root() / "test-data" / "NetConsole" / "_runs")
    active_text = os.environ.get("NETCONSOLE_DATA_ROOT")
    if not root.is_absolute() or not active_text or not Path(active_text).is_absolute():
        raise ValueError("explicit absolute TEST paths required")
    root = safe_path(root)
    active = safe_path(Path(active_text))
    if (
        not root.is_relative_to(base)
        or len(root.relative_to(base).parts) != 3
        or root.name != "v2-b12-intake"
        or active.is_relative_to(root)
        or root.is_relative_to(active)
    ):
        raise ValueError("expected isolated TEST run v2-b12-intake outside the active DataRoot")
    return root


def _private_regular(info: os.stat_result) -> bool:
    return (
        stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
        and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o400
    )


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _digest(source: BinaryIO, expected_len: int, copy: BinaryIO | None = None) -> str:
    source.seek(0)
    count = 0
    digest = sha256()
    while chunk := source.read(_IO_CHUNK):
        count += len(chunk)
        if count > expected_len:
            raise LegacySegmentIntegrityError("segment length exceeds independent pin")
        digest.update(chunk)
        if copy is not None:
            copy.write(chunk)
    if count != expected_len:
        raise LegacySegmentIntegrityError("segment length differs from independent pin")
    return digest.hexdigest()


def _stable_source(
    source: BinaryIO, dir_fd: int, name: str, initial: os.stat_result,
) -> None:
    opened = os.fstat(source.fileno())
    try:
        current = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        raise LegacySegmentIntegrityError("segment removed during intake") from None
    if not _private_regular(opened) or _stamp(opened) != _stamp(initial) or _stamp(current) != _stamp(initial):
        raise LegacySegmentIntegrityError("segment changed during intake")


def _stage(
    snapshot: BinaryIO, spool: BinaryIO, binding: LegacySegmentBinding, site_id: str, parser: VerifiedProfileParser,
) -> str:
    snapshot.seek(0)
    expected_rows = binding.origin.record_count
    max_line = 64 * 1024 if binding.origin.profile is LegacyProfile.HEARTBEAT else 1024 * 1024
    offset = 0
    digest = sha256(b"netconsole:v2:staged-legacy-segment:v1\0")
    for ordinal in range(1, expected_rows + 1):
        raw = snapshot.readline(max_line + 1)
        if not raw or len(raw) > max_line or not raw.strip() or (ordinal == 1 and raw.startswith(b"\x1f\x8b")):
            raise LegacySegmentIntegrityError("missing, empty, compressed or oversized historical row")
        try:
            verified = parser(binding.origin, ordinal, raw)
            if type(verified) is not VerifiedLegacyRow or verified.ordinal != ordinal or verified.raw_line != raw:
                raise ValueError("verified row does not preserve exact lineage")
            row = map_legacy_observation(verified, binding, expected_site_id=site_id)
        except (ValueError, RecursionError, OverflowError):
            raise LegacySegmentIntegrityError("historical row rejected by explicitly selected profile") from None
        wire = json.dumps(
            {
                "role": row.envelope.role.value,
                "fields": dict(row.immutable_metadata),
                "fields_sha256": row.envelope.metadata_sha256,
                "row_sha256": row.envelope.raw.sha256,
            },
            ensure_ascii=True, sort_keys=True, separators=(",", ":"),
        ).encode("ascii")
        payload = row.attachment.content if row.attachment else b""
        header = _HEADER.pack(offset, len(wire), len(raw), len(payload))
        if len(wire) > _MAX_METADATA_BYTES or (
            spool.tell() + len(header) + len(wire) + len(raw) + len(payload) > _MAX_STAGED_BYTES
        ):
            raise LegacySegmentIntegrityError("prepared segment exceeds staging budget")
        for chunk in (header, wire, raw, payload):
            digest.update(chunk)
            spool.write(chunk)
        offset += len(raw)
    if snapshot.read(1):
        raise LegacySegmentIntegrityError("historical record count differs from independent provenance")
    return digest.hexdigest()


@contextmanager
def prepare_legacy_segment(
    root: Path,
    name: str,
    binding: LegacySegmentBinding,
    parser: VerifiedProfileParser,
    *,
    expected_site_id: str,
    expected_decoded_sha256: str,
    expected_decoded_length: int,
) -> Iterator[PreparedSegment]:
    """Prepare a decoded snapshot; all user-controlled bytes stay private and read-only."""
    _uuid(expected_site_id)
    _hash(expected_decoded_sha256)
    if (
        type(binding) is not LegacySegmentBinding
        or binding.stream.site_id != expected_site_id
        or binding.origin.decoded_sha256 != expected_decoded_sha256
        or binding.origin.record_count > MAX_ROW_COUNT
        or not callable(parser) or getattr(parser, "profile", None) is not binding.origin.profile
        or type(name) is not str or not _NAME.fullmatch(name)
        or type(expected_decoded_length) is not int or not 0 < expected_decoded_length <= MAX_DECODED_BYTES
    ):
        raise ValueError("invalid independent authority, profile or size controls")
    root = _private_root(root)
    dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        directory = os.fstat(dir_fd)
        if directory.st_uid != os.geteuid() or stat.S_IMODE(directory.st_mode) != 0o700:
            raise ValueError("legacy intake directory must be owner-private")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=dir_fd), "rb") as source:
            # Fail if an archive writer holds an exclusive advisory lock.
            import fcntl

            try:
                fcntl.flock(source.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LegacySegmentIntegrityError("legacy source is locked by a writer") from None
            initial = os.fstat(source.fileno())
            if not _private_regular(initial) or initial.st_size != expected_decoded_length:
                raise LegacySegmentIntegrityError("expected a private read-only pinned regular segment")
            # Temporary objects are anonymous and tied to this directory descriptor.
            temp_root = f"/proc/self/fd/{dir_fd}"
            with tempfile.TemporaryFile(dir=temp_root) as snapshot, tempfile.TemporaryFile(dir=temp_root) as spool:
                if _digest(source, expected_decoded_length, snapshot) != expected_decoded_sha256:
                    raise LegacySegmentIntegrityError("segment does not match independent digest")
                _stable_source(source, dir_fd, name, initial)
                staged = _stage(snapshot, spool, binding, expected_site_id, parser)
                if _digest(source, expected_decoded_length) != expected_decoded_sha256:
                    raise LegacySegmentIntegrityError("segment bytes changed during intake")
                _stable_source(source, dir_fd, name, initial)
                try:
                    bound_root = safe_path(root).lstat()
                except (FileNotFoundError, ValueError):
                    raise LegacySegmentIntegrityError("private intake directory changed") from None
                if not os.path.samestat(directory, bound_root) or stat.S_IMODE(bound_root.st_mode) != 0o700:
                    raise LegacySegmentIntegrityError("private intake directory changed")
                yield PreparedSegment(PreparedReceipt(
                    binding.stream, expected_decoded_sha256, expected_decoded_length, binding.origin.record_count, staged,
                ), binding.origin, spool)
    finally:
        os.close(dir_fd)
