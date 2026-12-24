"""One-way adoption of pinned V1 structured ping history into an isolated V2 integer site."""

from contextlib import closing
from dataclasses import dataclass
from gzip import GzipFile
from hashlib import sha256
from io import BytesIO
from ipaddress import IPv4Address
import json
from math import isfinite
import re
from sqlite3 import IntegrityError
import stat
from unicodedata import category
from zlib import error as ZlibError

from netconsole.core.test_storage import safe_path
from netconsole.core.v2_history_index_scope import history_utc_millis
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import IntegerSite, _verify_exact_table
from netconsole.repositories.v2_persistent_catalog import _no_live_journals, _rollback_header
from netconsole.storage.v2_collection_file_raw import _one, _read

_MAX_BYTES = 8 * 1024 * 1024
_MAX_ROW_BYTES = 128 * 1024
_MAX_ROWS = 10_000
_SEGMENTS = """CREATE TABLE imported_v1_ping_segments (
    segment_id INTEGER PRIMARY KEY,
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    kind TEXT NOT NULL CHECK(kind IN ('QUICK_PING','HEARTBEAT')),
    issuer TEXT NOT NULL,
    legacy_site TEXT NOT NULL,
    legacy_run TEXT NOT NULL,
    source_name TEXT NOT NULL,
    digest TEXT NOT NULL UNIQUE,
    byte_length INTEGER NOT NULL CHECK(byte_length > 0),
    row_count INTEGER NOT NULL CHECK(row_count > 0),
    UNIQUE(issuer, legacy_site, kind, source_name)
) STRICT"""
_SAMPLES = """CREATE TABLE imported_v1_ping_samples (
    segment_id INTEGER NOT NULL REFERENCES imported_v1_ping_segments(segment_id),
    ordinal INTEGER NOT NULL CHECK(ordinal > 0),
    byte_offset INTEGER NOT NULL CHECK(byte_offset >= 0),
    byte_length INTEGER NOT NULL CHECK(byte_length > 0),
    line_digest TEXT NOT NULL,
    target_ip TEXT NOT NULL,
    address_role TEXT CHECK(address_role IN ('PRIMARY','BACKUP')),
    recorded_time TEXT NOT NULL,
    recorded_utc TEXT,
    legacy_sample_id TEXT,
    probe_sequence INTEGER CHECK(probe_sequence >= 0),
    ok INTEGER CHECK(ok IN (0,1)),
    rtt_ms REAL CHECK(rtt_ms >= 0),
    warmup_ignored INTEGER CHECK(warmup_ignored IN (0,1)),
    sample_key TEXT NOT NULL UNIQUE,
    PRIMARY KEY(segment_id, ordinal)
) STRICT"""


def _text(value: object, *, limit: int = 256) -> str:
    if (type(value) is not str or not 1 <= len(value) <= limit or not value.strip()
            or any(category(c).startswith("C") for c in value)):
        raise ValueError("invalid V1 history text")
    return value


def _label(value: str) -> bool:
    return (0 < len(value) <= 160 and value[0].isalnum() and not value.endswith((".", " "))
            and all(c.isalnum() or c in "_.- " for c in value))


@dataclass(frozen=True, slots=True)
class V1PingHistoryApproval:
    """Out-of-band selection and pins. Never derive approval from the submitted segment."""

    site_id: int
    kind: str
    issuer: str
    legacy_site: str
    legacy_run: str
    source_name: str
    sha256: str
    byte_length: int
    row_count: int

    def __post_init__(self) -> None:
        require_id(self.site_id)
        if self.kind not in ("QUICK_PING", "HEARTBEAT") or type(self.kind) is not str:
            raise ValueError("unsupported V1 ping history profile")
        if any(not _label(_text(value)) for value in (self.issuer, self.legacy_site)):
            raise ValueError("invalid V1 history origin label")
        # Source paths are provenance labels only. V1 reuses the same basename
        # across targets and runs, so enrollment preserves the relative path.
        if any(not _label(part) for part in _text(self.source_name, limit=512).split("/")):
            raise ValueError("invalid V1 history source name")
        _text(self.legacy_run)
        if (re.fullmatch("[0-9a-f]{64}", _text(self.sha256)) is None
                or type(self.byte_length) is not int or not 1 <= self.byte_length <= _MAX_BYTES
                or type(self.row_count) is not int or not 1 <= self.row_count <= _MAX_ROWS):
            raise ValueError("invalid V1 history segment pins")

    def _values(self) -> tuple:
        return (self.site_id, self.kind, self.issuer, self.legacy_site, self.legacy_run, self.source_name,
                self.sha256, self.byte_length, self.row_count)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate V1 history field")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("nonfinite V1 history JSON constant")


def _nullable_bool(value):
    if value is None:
        return None
    if type(value) is not bool:
        raise ValueError("invalid V1 history boolean")
    return int(value)


def _sample(data, approval):
    if (type(data) is not dict or type(data.get("report_schema")) is not int
            or data["report_schema"] != 2 or data.get("site_id") != approval.legacy_site):
        raise ValueError("V1 history schema or site differs from approval")
    target = _text(data.get("target_ip"), limit=15)
    if str(IPv4Address(target)) != target:
        raise ValueError("invalid V1 history target")
    if approval.kind == "QUICK_PING":
        sample = data.get("sample")
        stamp = _text(data.get("received_at"), limit=64)
        role = data.get("address_role")
        if (data.get("quick_ping_run_id") != approval.legacy_run or "automation_run_id" in data
                or type(sample) is not dict or sample.get("target") != target or sample.get("ts") != stamp
                or role not in ("PRIMARY", "BACKUP")):
            raise ValueError("V1 Quick Ping record differs from the approved run or sample origin")
        sample_id = warmup = None
    else:
        if (data.get("automation_run_id") != approval.legacy_run or "quick_ping_run_id" in data or "sample" in data
                or type(data.get("_heartbeat_projection")) is not dict or type(data.get("warmup_ignored")) is not bool):
            raise ValueError("V1 Heartbeat record differs from the approved run or sample origin")
        sample = data
        stamp = _text(data.get("ts"), limit=64)
        role = None  # V1 mr_role describes MR position, not the probe address role.
        sample_id = _text(data.get("sample_id"), limit=512)
        if not sample_id.startswith(f"{approval.legacy_run}:{target}:"):
            raise ValueError("V1 Heartbeat identity differs from the approved run and target")
        warmup = _nullable_bool(data.get("warmup_ignored"))
    if not {"seq", "ok", "rtt_ms"} <= sample.keys():
        raise ValueError("V1 history row has no complete probe fields")
    seq, ok, rtt = sample["seq"], _nullable_bool(sample["ok"]), sample["rtt_ms"]
    if seq is not None and (type(seq) is not int or not 0 <= seq < 2**63):
        raise ValueError("invalid V1 probe sequence")
    if rtt is not None and (type(rtt) not in (int, float) or not 0 <= rtt <= 2**63 or not isfinite(rtt)):
        raise ValueError("invalid V1 RTT")
    try:
        utc = history_utc_millis(stamp)
    except ValueError:
        utc = None  # Preserve the original clock without assuming a timezone or using import time.
    # Heartbeat has a writer-assigned sample ID. Quick Ping does not, so
    # treat a repeated run/target/clock/sequence as ambiguous and reject it.
    coordinate = (sample_id,) if sample_id is not None else (approval.legacy_run, target, stamp, seq)
    identity = (approval.legacy_site, approval.kind, *coordinate)
    key = sha256(json.dumps(identity, ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest()
    return target, role, stamp, utc, sample_id, seq, ok, None if rtt is None else float(rtt), warmup, key


def _parse(raw: bytes, approval: V1PingHistoryApproval) -> tuple[tuple, ...]:
    if (type(raw) is not bytes or len(raw) != approval.byte_length or sha256(raw).hexdigest() != approval.sha256
            or not raw.endswith(b"\n") or raw.count(b"\n") != approval.row_count):
        raise ValueError("V1 history segment differs from its complete approved bytes")
    records = []
    identities = set()
    offset = 0
    for ordinal, payload in enumerate(raw.split(b"\n")[:-1], 1):
        if not payload or len(payload) + 1 > _MAX_ROW_BYTES:
            raise ValueError("invalid V1 history row size")
        line = raw[offset:offset + len(payload) + 1]
        try:
            data = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_reject_constant)
            values = _sample(data, approval)
        except (ValueError, RecursionError):
            raise ValueError(f"invalid V1 {approval.kind} history row {ordinal}") from None
        if values[-1] in identities:
            raise ValueError(f"overlapping or ambiguous V1 history sample at row {ordinal}")
        identities.add(values[-1])
        records.append((ordinal, offset, len(line), sha256(line).hexdigest(), *values))
        offset += len(line)
    return tuple(records)


def decode_v1_ping_history_gzip(
    source: bytes, approval: V1PingHistoryApproval, *, compressed_sha256: str | None = None,
) -> bytes:
    """Preflight a gzip segment under the decoded pin and an optional independent container pin."""
    if (type(approval) is not V1PingHistoryApproval or type(source) is not bytes
            or not 0 < len(source) <= _MAX_BYTES or (compressed_sha256 is not None and (
                type(compressed_sha256) is not str or sha256(source).hexdigest() != compressed_sha256
            ))):
        raise ValueError("V1 compressed history differs from its approved bytes")
    try:
        with GzipFile(fileobj=BytesIO(source), mode="rb") as compressed:
            raw = compressed.read(approval.byte_length + 1)
    except (OSError, EOFError, ZlibError):
        raise ValueError("invalid V1 history gzip stream") from None
    _parse(raw, approval)
    return raw


def _private_regular_file(path):
    if safe_path(path) != path:
        raise ValueError("unsafe V2 History database path")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("V2 History needs private regular files")


def _paths(site: IntegerSite, approval: V1PingHistoryApproval, *, recover_rollback=False):
    if type(site) is not IntegerSite or type(approval) is not V1PingHistoryApproval or site.site_id != approval.site_id:
        raise PermissionError("explicit isolated V2 integer site and independent V1 history approval required")
    folder = site.directory  # Rechecks RuntimeMode.TEST, no production writes and canonical test scope.
    raw_dir = folder / "raw"
    if safe_path(raw_dir) != raw_dir or not raw_dir.is_dir():
        raise ValueError("missing or unsafe V2 raw layer")
    history = folder / "history.sqlite3"
    _private_regular_file(history)
    with history.open("rb") as handle:
        _rollback_header(handle.read(100))
    if not recover_rollback:
        _no_live_journals(history)
    else:
        # Only an explicit isolated adoption may reopen a DELETE journal.
        # SQLite acquires its own locks and rolls back; never unlink a journal.
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = history.with_name(history.name + suffix)
            try:
                _private_regular_file(sidecar)
            except FileNotFoundError:
                continue
            if suffix != "-journal":
                raise ValueError("V1 history adoption cannot recover a WAL or SHM sidecar")
    return raw_dir / f"v1-ping-history-{approval.sha256}.ndjson"


def _schema(db, *, provision=False):
    if provision and db.execute("SELECT 1 FROM sqlite_schema WHERE name IN (?, ?)", (
        "imported_v1_ping_segments", "imported_v1_ping_samples",
    )).fetchone() is None:
        db.execute(_SEGMENTS)
        db.execute(_SAMPLES)
    _verify_exact_table(db, "imported_v1_ping_segments", _SEGMENTS, "V1 ping history segments")
    _verify_exact_table(db, "imported_v1_ping_samples", _SAMPLES, "V1 ping history samples")


def _segment(db, approval):
    rows = db.execute(
        """SELECT * FROM imported_v1_ping_segments
           WHERE (issuer,legacy_site,kind,source_name)=(?,?,?,?) OR digest=? LIMIT 2""",
        (approval.issuer, approval.legacy_site, approval.kind, approval.source_name, approval.sha256),
    ).fetchall()
    if not rows:
        return None
    if len(rows) != 1 or rows[0][1:] != approval._values():
        raise ValueError("V1 history origin or raw bytes already adopted with different pins")
    return rows[0][0]


def _verify_rows(db, segment_id, expected):
    actual = tuple(db.execute(
        "SELECT * FROM imported_v1_ping_samples WHERE segment_id=? ORDER BY ordinal LIMIT ?",
        (segment_id, len(expected) + 1),
    ))
    if actual != tuple((segment_id, *row) for row in expected):
        raise ValueError("stored V1 ping History projection differs from the verified source")
    return actual


@dataclass(frozen=True, slots=True)
class V1PingHistoryReceipt:
    segment_id: int
    site_id: int
    kind: str
    sha256: str
    row_count: int
    inserted: bool


def adopt_v1_ping_history(site: IntegerSite, approval: V1PingHistoryApproval, raw: bytes) -> V1PingHistoryReceipt:
    """Store one fully checked segment. An interrupted Raw-only write is safely reusable."""
    destination = _paths(site, approval, recover_rollback=True)
    records = _parse(raw, approval)
    with closing(site._open("history", writable=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("V1 history adoption requires rollback-format V2 History")
        with db:
            db.execute("BEGIN IMMEDIATE")
            _schema(db, provision=True)
            segment_id = _segment(db, approval)
            inserted = segment_id is None
            if inserted:
                segment_id = db.execute(
                    "INSERT INTO imported_v1_ping_segments VALUES (NULL,?,?,?,?,?,?,?,?,?)", approval._values(),
                ).lastrowid
                try:
                    db.executemany(
                        "INSERT INTO imported_v1_ping_samples VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ((segment_id, *row) for row in records),
                    )
                except IntegrityError as exc:
                    if exc.sqlite_errorname == "SQLITE_CONSTRAINT_UNIQUE":
                        raise ValueError("overlapping or ambiguous V1 history samples") from None
                    raise
                _one(destination, raw, _MAX_BYTES)
            elif _read(destination, approval.byte_length) != raw:
                raise ValueError("stored V1 ping Raw differs from the verified source")
            _verify_rows(db, segment_id, records)
    if read_v1_ping_history(site, approval) != raw:
        raise ValueError("native V2 Raw/History cold readback differs from the verified V1 source")
    return V1PingHistoryReceipt(segment_id, site.site_id, approval.kind, approval.sha256, approval.row_count, inserted)


def _read_approved(site: IntegerSite, approval: V1PingHistoryApproval):
    destination = _paths(site, approval)
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _schema(db)
        segment_id = _segment(db, approval)
        if segment_id is None:
            raise ValueError("V1 ping history segment was not adopted")
        raw = _read(destination, approval.byte_length)
        return raw, _verify_rows(db, segment_id, _parse(raw, approval))


def read_v1_ping_history(site: IntegerSite, approval: V1PingHistoryApproval) -> bytes:
    """Read back original bytes only with an exact adopted and validated History projection."""
    return _read_approved(site, approval)[0]


@dataclass(frozen=True, slots=True)
class ImportedV1PingSample:
    ordinal: int
    byte_offset: int
    byte_length: int
    line_sha256: str
    target_ip: str
    address_role: str | None
    recorded_time: str
    recorded_utc: str | None
    legacy_sample_id: str | None
    probe_sequence: int | None
    reported_ok: int | None
    rtt_ms: float | None
    warmup_ignored: int | None


def query_v1_ping_history(
    site: IntegerSite, approval: V1PingHistoryApproval, *, after_ordinal: int = 0, limit: int = 32,
) -> tuple[tuple[ImportedV1PingSample, ...], bool]:
    """Page native History rows for one approved segment, in original line order."""
    if (type(approval) is not V1PingHistoryApproval or type(after_ordinal) is not int
            or not 0 <= after_ordinal <= approval.row_count or type(limit) is not int or not 1 <= limit <= 100):
        raise ValueError("invalid V1 ping History page")
    _raw, rows = _read_approved(site, approval)
    end = after_ordinal + limit
    return tuple(ImportedV1PingSample(*row[1:-1]) for row in rows[after_ordinal:end]), end < len(rows)
