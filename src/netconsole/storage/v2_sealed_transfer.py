"""File-only transfer of sealed V2 evidence in a private isolated TEST workspace.

Not an 8.6 Collection Bundle, import tool, live endpoint, or proof of sender identity.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import stat
import struct
import tempfile
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO
from zipfile import ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_collection_engine import Capture, Received
from netconsole.core.v2_identity_contract import (
    CaptureFormat, ObservationKey, RawObject, StreamKey, TargetRole, _hash, _token,
)
from netconsole.storage.v2_collection_file_raw import (
    _GENERATION_SEAL, _MAX_RECEIPT, _MAX_RESPONSE, _SOURCE_DESCRIPTOR, _SOURCE_DESCRIPTOR_LIMIT,
    FileReceiptSink, _directory, _fsync, _read, _wire,
)
from netconsole.storage.v2_generation_seal import (
    MAX_SEALED_RAW_BYTES, MAX_SEALED_RECEIPTS, GenerationSeal, _encode, _range, _receipt_hasher, _summary,
)

PROFILE = "netconsole-v2-sealed-raw/v1"
_DATA = "observations.bin"
_MANIFEST = "manifest.json"
_MEMBERS = (_DATA, _MANIFEST)
_FRAME = struct.Struct(">II")
_EOCD = struct.Struct("<4s4H2LH")
_CENTRAL = struct.Struct("<4s6H3L5H2L")
_LOCAL = struct.Struct("<4s5H3L2H")
_MAX_DATA = MAX_SEALED_RAW_BYTES + MAX_SEALED_RECEIPTS * (_MAX_RECEIPT + _FRAME.size)
_MAX_MANIFEST = 256 * 1024
_MAX_ZIP = _MAX_DATA + _MAX_MANIFEST + 4096
_BUFFER = 256 * 1024
MAX_RECEIVER_RECORDS = 32
MAX_RECEIVER_BATCH_BYTES = 2 * 1024 * 1024


class TransferPublicationUncertain(OSError):
    """A complete archive is visible; directory durability is unconfirmed."""


@dataclass(frozen=True, slots=True)
class SealedTransferPin:
    """Adopt these independently from the archive; do not generate from incoming bytes."""

    stream: StreamKey
    ordered_receipts_sha256: str
    archive_sha256: str

    def __post_init__(self) -> None:
        if type(self.stream) is not StreamKey:
            raise ValueError("expected typed StreamKey")
        _hash(self.ordered_receipts_sha256)
        _hash(self.archive_sha256)


@dataclass(frozen=True, slots=True)
class RegisteredShardProfile:
    """External descriptor plus record invariants, checked while streaming one sealed shard."""

    descriptor: bytes
    selector: str | tuple[str, ...]
    capture_format: CaptureFormat
    role: TargetRole
    max_records: int
    max_record_bytes: int
    max_raw_bytes: int
    require_single_lf: bool = False
    require_utf8: bool = False
    require_nonempty: bool = True

    def __post_init__(self) -> None:
        if type(self.selector) is tuple:
            if not 1 <= len(self.selector) <= MAX_SEALED_RECEIPTS or len(self.selector) != self.max_records:
                raise ValueError("registered command plan must declare its exact bounded count")
            for item in self.selector:
                _token(item)
        else:
            _token(self.selector)
        if (type(self.descriptor) is not bytes or not 0 < len(self.descriptor) <= _SOURCE_DESCRIPTOR_LIMIT
                or type(self.capture_format) is not CaptureFormat or type(self.role) is not TargetRole
                or type(self.max_records) is not int or not 1 <= self.max_records <= MAX_SEALED_RECEIPTS
                or type(self.max_record_bytes) is not int or not 1 <= self.max_record_bytes <= _MAX_RESPONSE
                or type(self.max_raw_bytes) is not int or not self.max_record_bytes <= self.max_raw_bytes <= MAX_SEALED_RAW_BYTES
                or type(self.require_single_lf) is not bool or type(self.require_utf8) is not bool
                or type(self.require_nonempty) is not bool):
            raise ValueError("registered shard profile requires a bounded descriptor and record contract")


@dataclass(frozen=True, slots=True)
class SealedTransferReport:
    seal: GenerationSeal
    archive_sha256: str
    archive_byte_count: int

    @property
    def pin(self) -> SealedTransferPin:
        return SealedTransferPin(self.seal.stream, self.seal.ordered_receipts_sha256, self.archive_sha256)


def _guard(path: Path) -> None:
    active = os.environ.get("NETCONSOLE_DATA_ROOT", "")
    if (os.name not in {"posix", "nt"} or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or not active or not Path(active).is_absolute()):
        raise ValueError("sealed transfer requires isolated TEST")
    base = safe_path(repository_workspace_root() / "test-data" / "NetConsole" / "_runs")
    parent = safe_path(path.parent)
    data_root = safe_path(Path(active))
    if (
        not path.is_absolute() or path.suffix != ".zip" or path.name.startswith(".")
        or parent != path.parent or not parent.is_relative_to(base)
        or len(parent.relative_to(base).parts) != 3 or parent.name != "v2-transfer"
        or not data_root.is_relative_to(base) or parent.is_relative_to(data_root) or data_root.is_relative_to(parent)
    ):
        raise ValueError("transfer must use a private independent TEST directory")
    # A matching site/stream pin identifies evidence, not the run entitled to read it.
    if not data_root.is_relative_to(parent.parent):
        raise ValueError("transfer directory does not belong to the active TEST run")
    try:
        info = path.lstat()
    except FileNotFoundError:
        pass
    else:
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise FileExistsError("transfer destination is a reparse point")
    _directory(parent.parent)
    _directory(parent)


def _descriptor(raw: bytes | None, stream: StreamKey) -> str | None:
    if raw is None:
        return None
    fields = json.loads(raw)
    if (
        type(fields) is not dict or type(fields.get("metadata")) is not dict
        or _wire({"stream": asdict(stream), "metadata": fields["metadata"]}) != raw
    ):
        raise ValueError("invalid source descriptor in transfer")
    return sha256(raw).hexdigest()


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    # Ignore atime, which our own reads may change.
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink, info.st_mode)


def _size_hash(file: BinaryIO) -> tuple[int, str]:
    info = os.fstat(file.fileno())
    if (
        not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
        or os.name != "nt" and info.st_uid != os.geteuid()
        or os.name != "nt" and stat.S_IMODE(info.st_mode) != 0o600
        or not 0 < info.st_size <= _MAX_ZIP
    ):
        raise ValueError("unsafe or oversized private transfer archive")
    file.seek(0)
    digest = sha256()
    length = 0
    while chunk := file.read(_BUFFER):
        length += len(chunk)
        if length > info.st_size:
            raise ValueError("transfer size changed during verification")
        digest.update(chunk)
    if length != info.st_size or _stamp(os.fstat(file.fileno())) != _stamp(info):
        raise ValueError("transfer changed during verification")
    return length, digest.hexdigest()


def _headers(file: BinaryIO, length: int) -> int:
    """Preflight fixed bounded central directory before constructing ZipFile."""
    if length <= _EOCD.size:
        raise ValueError("truncated transfer")
    file.seek(-_EOCD.size, os.SEEK_END)
    sig, disk, cdisk, count, total, central_size, start, comment = _EOCD.unpack(file.read(_EOCD.size))
    expected_size = sum(_CENTRAL.size + len(name) for name in _MEMBERS)
    if (
        sig != b"PK\x05\x06" or disk or cdisk or count != 2 or total != 2 or comment
        or central_size != expected_size or start + central_size + _EOCD.size != length
    ):
        raise ValueError("unsupported transfer central directory")
    if length >= _EOCD.size + 20:
        file.seek(-(_EOCD.size + 20), os.SEEK_END)
        if file.read(4) == b"PK\x06\x07":
            raise ValueError("ZIP64 is not supported")
    file.seek(start)
    for name in _MEMBERS:
        header = _CENTRAL.unpack(file.read(_CENTRAL.size))
        encoded = name.encode("ascii")
        if (header[0] != b"PK\x01\x02" or header[10:14] != (len(encoded), 0, 0, 0)
                or file.read(len(encoded)) != encoded):
            raise ValueError("unexpected transfer central member")
    return start


def _members(file: BinaryIO, archive: ZipFile, start: int) -> None:
    members = archive.infolist()
    if [item.filename for item in members] != list(_MEMBERS):
        raise ValueError("unexpected or repeated transfer member")
    cursor = 0
    for item, limit in zip(members, (_MAX_DATA, _MAX_MANIFEST), strict=True):
        if (
            item.header_offset != cursor or item.flag_bits or item.extra or item.comment
            or item.compress_type != ZIP_STORED or item.compress_size != item.file_size
            or not 0 <= item.file_size <= limit or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
        ):
            raise ValueError("unsafe transfer member")
        file.seek(cursor)
        signature, _, flags, method, _, _, crc, compressed, size, name_len, extra_len = _LOCAL.unpack(
            file.read(_LOCAL.size),
        )
        name = item.filename.encode("ascii")
        if (
            signature != b"PK\x03\x04" or flags or method != ZIP_STORED
            or (crc, compressed, size) != (item.CRC, item.file_size, item.file_size)
            or extra_len or name_len != len(name) or file.read(name_len) != name
        ):
            raise ValueError("transfer local/central metadata mismatch")
        cursor += _LOCAL.size + name_len + size
    if cursor != start:
        raise ValueError("hidden or missing transfer bytes")


def _manifest_frame(file, size: int) -> bytes:
    value = file.read(size)
    if len(value) != size:
        raise ValueError("truncated transfer observation")
    return value


def _audit(file, manifest: dict, seal: GenerationSeal, collected: list[Received] | None = None,
           shard: RegisteredShardProfile | None = None) -> None:
    expected_range = _range(seal.first_sequence, seal.confirmed_count)
    order = _receipt_hasher(seal.stream, expected_range, seal.source_descriptor_sha256)
    data_hash = sha256()
    size = total = 0
    for sequence in expected_range:
        header = _manifest_frame(file, _FRAME.size)
        meta_size, raw_size = _FRAME.unpack(header)
        min_raw = int(shard is not None and shard.require_nonempty)
        max_raw = shard.max_record_bytes if shard is not None else _MAX_RESPONSE
        if not 0 < meta_size <= _MAX_RECEIPT or not min_raw <= raw_size <= min(max_raw, seal.raw_byte_count - total):
            raise ValueError("observation exceeds transfer byte budget")
        metadata = _manifest_frame(file, meta_size)
        raw = _manifest_frame(file, raw_size)
        if shard is not None and shard.require_single_lf and (not raw.endswith(b"\n") or raw.count(b"\n") != 1):
            raise ValueError("unterminated or combined output record in registered shard")
        if shard is not None and shard.require_utf8:
            try:
                raw.decode("utf-8", errors="strict")
            except UnicodeError as exc:
                raise ValueError("record is not the registered UTF-8 adapter text") from exc
        expected = ObservationKey(seal.stream, sequence)
        fields = json.loads(metadata)
        received = Received(
            expected, fields["selector"], fields["attempt"],
            Capture(raw, CaptureFormat(fields["format"]), TargetRole(fields["role"])), fields["host_received_ns"],
        )
        if _wire(FileReceiptSink._metadata(received, RawObject.from_bytes(seal.stream.site_id, raw))) != metadata:
            raise ValueError("V2 typed receipt or Raw object mismatch")
        if shard is not None:
            selector = shard.selector[sequence - 1] if type(shard.selector) is tuple else shard.selector
            if (received.selector != selector or received.attempt != 1
                    or received.capture.format is not shard.capture_format or received.capture.role is not shard.role):
                raise ValueError("observation violates the registered shard capture type or scope")
        if collected is not None:
            collected.append(received)
        for value in (header, metadata, raw):
            data_hash.update(value)
        order.update(metadata + b"\n")
        size += _FRAME.size + meta_size + raw_size
        total += raw_size
    if file.read(1):
        raise ValueError("unlisted transfer observation")
    if (total, order.hexdigest(), size, data_hash.hexdigest()) != (
        seal.raw_byte_count, seal.ordered_receipts_sha256, manifest["records_bytes"], manifest["records_sha256"],
    ):
        raise ValueError("sealed transfer summary disagrees with evidence")


def _verified(file: BinaryIO, *, pin: SealedTransferPin | None, collected: list[Received] | None = None,
              byte_limit: int = 0, count: int = 1, shard: RegisteredShardProfile | None = None) -> SealedTransferReport:
    # pin=None is only for self-check of the fresh private export temp file.
    before = os.fstat(file.fileno())
    length, digest = _size_hash(file)
    if pin is not None and digest != pin.archive_sha256:
        raise ValueError("whole transfer SHA-256 differs from trusted pin")
    start = _headers(file, length)
    with ZipFile(file) as archive:
        _members(file, archive, start)
        raw_manifest = archive.read(_MANIFEST)
        manifest = json.loads(raw_manifest)
        if (type(manifest) is not dict or set(manifest) != {
            "profile", "seal", "source_descriptor_b64", "records_bytes", "records_sha256",
        } or manifest["profile"] != PROFILE or _wire(manifest) != raw_manifest):
            raise ValueError("unsupported or noncanonical sealed V2 transfer profile")
        seal_fields = dict(manifest["seal"])
        seal_fields["stream"] = StreamKey(**seal_fields["stream"])
        seal = GenerationSeal(**seal_fields)
        _range(seal.first_sequence, seal.confirmed_count)
        _hash(seal.ordered_receipts_sha256)
        _hash(manifest["records_sha256"])
        descriptor_b64 = manifest["source_descriptor_b64"]
        descriptor = base64.b64decode(descriptor_b64, validate=True) if descriptor_b64 is not None else None
        if (
            descriptor is not None and (len(descriptor) > _SOURCE_DESCRIPTOR_LIMIT
                                         or base64.b64encode(descriptor).decode("ascii") != descriptor_b64)
            or _descriptor(descriptor, seal.stream) != seal.source_descriptor_sha256
            or (pin is not None and (seal.stream, seal.ordered_receipts_sha256)
                != (pin.stream, pin.ordered_receipts_sha256))
            or type(seal.raw_byte_count) is not int or not 0 <= seal.raw_byte_count <= MAX_SEALED_RAW_BYTES
            or type(manifest["records_bytes"]) is not int
            or manifest["records_bytes"] != archive.getinfo(_DATA).file_size
        ):
            raise ValueError("wrong sealed transfer scope, descriptor or size")
        if shard is not None and (
            descriptor != shard.descriptor or seal.first_sequence != 1
            or not 1 <= seal.confirmed_count <= shard.max_records
            or type(shard.selector) is tuple and seal.confirmed_count != len(shard.selector)
            or seal.raw_byte_count > shard.max_raw_bytes
        ):
            raise ValueError("transfer differs from the registered shard descriptor or finite range")
        if collected is not None and (
            seal.confirmed_count != count or (shard is None and descriptor is not None) or seal.raw_byte_count > byte_limit
        ):
            if shard is not None:
                raise ValueError("registered shard exceeds the exact receiver count or byte limit")
            if count == 1:
                raise ValueError("one descriptor-free observation within the receiver byte limit required")
            raise ValueError("descriptor-free batch must match the enrolled count and receiver byte limit")
        with archive.open(_DATA) as member:
            _audit(member, manifest, seal, collected, shard)
    if _stamp(before) != _stamp(os.fstat(file.fileno())):
        raise ValueError("transfer evidence changed during inspection")
    return SealedTransferReport(seal, digest, length)


def verify_sealed_transfer(
    path: Path, *, expected: SealedTransferPin, shard: RegisteredShardProfile | None = None,
) -> SealedTransferReport:
    """Validate one archive through the same FD. Never extracts or mutates data."""
    _guard(path)
    if type(expected) is not SealedTransferPin or shard is not None and type(shard) is not RegisteredShardProfile:
        raise ValueError("independent transfer pin and typed optional shard profile required")
    try:
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as file:
            return _verified(file, pin=expected, shard=shard)
    except (BadZipFile, struct.error, binascii.Error, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("invalid sealed V2 transfer archive") from exc


def read_single_sealed_transfer(
    path: Path, *, expected: SealedTransferPin, byte_limit: int,
) -> tuple[SealedTransferReport, Received]:
    """Return only after all checks finish on the same FD; no write or extraction."""
    if type(byte_limit) is not int or not 0 <= byte_limit <= _MAX_RESPONSE:
        raise ValueError("bounded payload required")
    report, items = _read_enrolled(path, expected, count=1, byte_limit=byte_limit)
    return report, items[0]


def read_sealed_batch(
    path: Path, *, expected: SealedTransferPin, count: int, byte_limit: int,
) -> tuple[SealedTransferReport, tuple[Received, ...]]:
    """Collect a small descriptor-free batch only after the standard whole-file checks."""
    if (type(count) is not int or not 2 <= count <= MAX_RECEIVER_RECORDS or type(byte_limit) is not int
            or not 0 <= byte_limit <= MAX_RECEIVER_BATCH_BYTES):
        raise ValueError("finite receiver batch count and bytes required")
    return _read_enrolled(path, expected, count=count, byte_limit=byte_limit)


def read_registered_shard(
    path: Path, *, expected: SealedTransferPin, shard: RegisteredShardProfile, count: int,
) -> tuple[SealedTransferReport, tuple[Received, ...]]:
    """Collect at most one small registered shard, with exact count and independent pins."""
    if type(shard) is not RegisteredShardProfile or type(count) is not int or not 1 <= count <= MAX_RECEIVER_RECORDS:
        raise ValueError("explicit bounded receiver shard admission required")
    return _read_enrolled(path, expected, count=count, byte_limit=MAX_RECEIVER_BATCH_BYTES, shard=shard)


def _read_enrolled(path, expected, *, count, byte_limit, shard=None):
    _guard(path)
    if type(expected) is not SealedTransferPin:
        raise ValueError("independent transfer pin required")
    items: list[Received] = []
    try:
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as file:
            report = _verified(file, pin=expected, collected=items, byte_limit=byte_limit, count=count, shard=shard)
    except (BadZipFile, struct.error, binascii.Error, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("invalid sealed V2 transfer archive") from exc
    return report, tuple(items)


def _zip_info(name: str) -> ZipInfo:
    info = ZipInfo(name)
    info.create_system = 3
    return info


def _archive(sink: FileReceiptSink, file: BinaryIO) -> GenerationSeal:
    marker = _read(sink.stream_root / _GENERATION_SEAL, _MAX_RECEIPT)
    declared = json.loads(marker)
    expected = _range(declared["first_sequence"], declared["confirmed_count"])
    try:
        descriptor = _read(sink.stream_root / _SOURCE_DESCRIPTOR, _SOURCE_DESCRIPTOR_LIMIT)
    except FileNotFoundError:
        descriptor = None
    digest = sha256()
    size = 0
    with ZipFile(file, "w", compression=ZIP_STORED, allowZip64=False) as archive:
        with archive.open(_zip_info(_DATA), "w") as member:
            def stage_pair(metadata: bytes, raw: bytes) -> None:
                nonlocal size
                for value in (_FRAME.pack(len(metadata), len(raw)), metadata, raw):
                    size += len(value)
                    digest.update(value)
                    member.write(value)

            seal = _summary(sink, expected, stage_pair=stage_pair)
            if _encode(seal) != marker:
                raise ValueError("source does not match its confirmed seal")
        archive.writestr(_zip_info(_MANIFEST), _wire({
            "profile": PROFILE, "seal": asdict(seal),
            "source_descriptor_b64": base64.b64encode(descriptor).decode("ascii") if descriptor is not None else None,
            "records_bytes": size, "records_sha256": digest.hexdigest(),
        }))
    return seal


def export_sealed_transfer(
    sink: FileReceiptSink, destination: Path, *, expected_seal: GenerationSeal | None = None,
    shard: RegisteredShardProfile | None = None,
) -> SealedTransferReport:
    """Publish a verified local copy of one sealed generation, never overwriting."""
    _guard(destination)
    if (type(sink) is not FileReceiptSink or destination.parent.parent != sink.root.parent
            or expected_seal is not None and type(expected_seal) is not GenerationSeal
            or shard is not None and type(shard) is not RegisteredShardProfile):
        raise ValueError("transfer and capture must belong to the same isolated run")
    with sink._validated():
        fd, stage_name = tempfile.mkstemp(prefix=".v2-transfer-", suffix=".tmp", dir=destination.parent)
        stage = Path(stage_name)
        try:
            with os.fdopen(fd, "w+b") as file:
                seal = _archive(sink, file)
                if expected_seal is not None and seal != expected_seal:
                    raise ValueError("export generation differs from the independently inspected sender seal")
                file.flush()
                os.fsync(file.fileno())
                report = _verified(file, pin=None, shard=shard)
                if report.seal != seal:
                    raise ValueError("staged archive does not match the captured seal")
            _guard(destination)
            # Hard-link no-replace publication even when two destinations race.
            os.link(stage, destination, follow_symlinks=False)
        finally:
            stage.unlink(missing_ok=True)
        try:
            _fsync(destination.parent)
        except OSError as exc:
            raise TransferPublicationUncertain("transfer visible; directory durability unconfirmed") from exc
        return report
