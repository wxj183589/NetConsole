"""Verify Windows isolated TEST crash receipts against a private SQLite analysis copy."""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid5

from netconsole.core.v2_identity_contract import ObservationKey, RawObject, StreamKey, _hash
from netconsole.storage.v2_syslog_receipt_witness import WindowsTestSyslogScopeWitness, decode_syslog_receipt_witness
from netconsole.storage.v2_syslog_test_segment import _MAX_COUNT, _MAX_PAYLOAD, _MAX_SEGMENT, _canonical, _require_test
from netconsole.storage.v2_windows_capture_probe import (
    WindowsCaptureProbe,
    WindowsTestCrashSnapshot,
    _open_private_windows_test_closed_receipt_view,
    _CRASH_OPTIONAL,
    _CRASH_REQUIRED,
    probe_private_windows_capture,
    read_private_windows_test_crash_snapshot,
)


@dataclass(frozen=True, slots=True)
class VerifiedWindowsTestCrash:
    confirmed_count: int
    confirmed_bytes: int
    unconfirmed_raw_bytes: int
    sealed_count: int | None


def verify_windows_test_crash_receipts(root: Path, scope: str, expected: StreamKey) -> VerifiedWindowsTestCrash:
    """Report confirmed bytes; never reopen SQLite against the original or create a seal."""
    _require_test()
    # Keep the trusted private run pinned while SQLite uses a fresh child of it.
    with probe_private_windows_capture(root, scope):
        captured = read_private_windows_test_crash_snapshot(root, scope)
        return _verify_crash_copy(captured, expected, root.parent)


def _verify_crash_copy(captured: WindowsTestCrashSnapshot, expected: StreamKey, staging_root: Path) -> VerifiedWindowsTestCrash:
    _require_test()
    if type(captured) is not WindowsTestCrashSnapshot or type(expected) is not StreamKey:
        raise ValueError("typed TEST crash snapshot and enrolled stream are required")
    limits = _CRASH_REQUIRED | _CRASH_OPTIONAL
    files = dict(captured.files)
    keys = dict(captured.file_ids)
    if (
        len(files) != len(captured.files) or len(keys) != len(captured.file_ids)
        or set(files) != set(keys) or set(files) - limits.keys() or _CRASH_REQUIRED.keys() - set(files)
        or not captured.volume or type(captured.stream_id) is not bytes or len(captured.stream_id) != 16
        or any(type(key) is not bytes or len(key) != 16 or not any(key) for key in keys.values())
        or len(set(keys.values())) != len(keys)
        or any(type(body) is not bytes or len(body) > limits[name] for name, body in files.items())
        or not files["receipts.sqlite3"] or not files["receipts.sqlite3-wal"]
    ):
        raise ValueError("invalid TEST crash snapshot inventory")
    with TemporaryDirectory(prefix="v2-crash-verify-", dir=staging_root) as temporary:
        scratch = Path(temporary)
        # SHM is the transient WAL index. Keep its captured bytes untouched, but
        # let SQLite reconstruct its own SHM in this exclusive analysis directory.
        for name in ("receipts.sqlite3", "receipts.sqlite3-wal"):
            with (scratch / name).open("xb") as output:
                output.write(files[name])
        url = (scratch / "receipts.sqlite3").as_uri() + "?mode=ro"
        try:
            with closing(sqlite3.connect(url, uri=True, timeout=1.0)) as db:
                db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 256 * 1024)
                db.execute("PRAGMA query_only=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                summary, _ = _verify_index(db, files["1.raw"], expected)
                return summary
        except sqlite3.Error as error:
            raise ValueError("unreadable TEST crash receipt index") from error


@dataclass(frozen=True, slots=True)
class ClosedWindowsTestSyslogWitness:
    key: ObservationKey
    raw: RawObject
    scope: WindowsTestSyslogScopeWitness
    payload: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class VerifiedClosedWindowsTestSyslog:
    summary: VerifiedWindowsTestCrash
    # None is deliberate: older-only or mixed generations have no attributable batch.
    witnesses: tuple[ClosedWindowsTestSyslogWitness, ...] | None = field(repr=False)

    content_sha256: tuple[str, str]


@dataclass(frozen=True, slots=True)
class ClosedWindowsTestSyslogPin:
    """External authority for reopening the same closed TEST pair, not a published run."""

    slot: str
    stream: StreamKey
    site_alias: str
    run_id: str
    peer: tuple[str, int]
    count: int
    identity: tuple[WindowsCaptureProbe, WindowsCaptureProbe]
    content_sha256: tuple[str, str]

    def __post_init__(self) -> None:
        if (
            type(self.slot) is not str or re.fullmatch(r"[0-9a-f]{64}", self.slot) is None
            or type(self.stream) is not StreamKey
            or any(type(value) is not str or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", value) is None
                   for value in (self.site_alias, self.run_id))
            or self.stream.session_id != str(uuid5(
                UUID(self.stream.site_id), "netconsole.ground-syslog.session.v1:" + self.run_id,
            ))
            or type(self.peer) is not tuple or len(self.peer) != 2 or self.peer[0] != "127.0.0.1"
            or type(self.peer[1]) is not int or not 0 < self.peer[1] <= 65535
            or type(self.count) is not int or not 0 < self.count <= _MAX_COUNT
            or type(self.identity) is not tuple or len(self.identity) != 2
            or any(type(value) is not WindowsCaptureProbe for value in self.identity)
            or type(self.content_sha256) is not tuple or len(self.content_sha256) != 2
        ):
            raise ValueError("invalid pinned closed TEST Syslog scope")
        for digest in self.content_sha256:
            _hash(digest)


def verify_pinned_closed_windows_test_syslog(root: Path, pin: ClosedWindowsTestSyslogPin) -> VerifiedClosedWindowsTestSyslog:
    """Read and authenticate exact closed files without the original receiver object."""
    if (
        not isinstance(root, Path) or type(pin) is not ClosedWindowsTestSyslogPin
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
    ):
        raise ValueError("explicit TEST root and closed Syslog pin are required")
    result = _verify_closed_windows_test_syslog(
        root, pin.slot, pin.stream, identity=pin.identity,
        enrollment=(pin.site_alias, pin.run_id, pin.peer, pin.count), expected_sha256=pin.content_sha256,
    )
    if result.witnesses is None or len(result.witnesses) != pin.count or result.summary.unconfirmed_raw_bytes:
        raise ValueError("pinned closed TEST Syslog requires every enrolled witness")
    return result


def _verify_closed_windows_test_syslog(
    root: Path, slot: str, expected: StreamKey, *,
    identity: tuple[WindowsCaptureProbe, WindowsCaptureProbe],
    enrollment: tuple[str, str, tuple[str, int], int],
    expected_sha256: tuple[str, str] | None = None,
) -> VerifiedClosedWindowsTestSyslog:
    """Read a closed enrolled TEST pair. Only the owning receiver supplies enrollment."""
    _require_test()
    with _open_private_windows_test_closed_receipt_view(
        root, slot, syslog_identity=identity, expected_sha256=expected_sha256,
    ) as (raw, db, digests):
        if digests is None:
            raise ValueError("closed TEST Syslog requires Raw and index content pins")
        try:
            summary, witnesses = _verify_index(db, raw, expected, enrollment=enrollment)
        except sqlite3.Error as exc:
            raise ValueError("unreadable closed TEST Syslog index") from exc
    return VerifiedClosedWindowsTestSyslog(summary, witnesses, digests)


def _verify_index(
    db: sqlite3.Connection, raw: bytes, expected: StreamKey, *,
    enrollment: tuple[str, str, tuple[str, int], int] | None = None,
) -> tuple[VerifiedWindowsTestCrash, tuple[ClosedWindowsTestSyslogWitness, ...] | None]:
    if enrollment is not None and not 0 < len(raw) <= _MAX_SEGMENT:
        raise ValueError("closed TEST Syslog Raw outside bounds")
    required = {
        "test_syslog_segment": (("id", "INTEGER"), ("scope", "TEXT"), ("sealed_count", "INTEGER")),
        "test_syslog_receipt": (
            ("sequence", "INTEGER"), ("offset", "INTEGER"), ("size", "INTEGER"), ("digest", "TEXT"), ("witness", "TEXT"),
        ),
    }
    names = db.execute("SELECT name, type FROM main.sqlite_schema LIMIT 3").fetchall()
    tables = {row[1]: row[2] for row in db.execute("PRAGMA main.table_list").fetchmany(5)}
    if len(names) != 2 or dict(names) != dict.fromkeys(required, "table") or any(tables.get(name) != "table" for name in required):
        raise ValueError("unexpected TEST crash receipt schema")
    for name, columns in required.items():
        # name is always one of the two fixed internal constants above.
        schema = db.execute(f"PRAGMA main.table_xinfo({name})").fetchall()
        if tuple((row[1], row[2]) for row in schema) != columns or any(row[6] for row in schema):
            raise ValueError("unexpected TEST crash receipt columns")
    # Immutable SQLite intentionally cannot infer live WAL mode. The native
    # closed opener excludes all WAL/SHM/journal files before and after this read.
    if (enrollment is None and db.execute("PRAGMA journal_mode").fetchone() != ("wal",)) or (
        db.execute("PRAGMA main.quick_check(1)").fetchall() != [("ok",)]
    ):
        raise ValueError("TEST crash WAL or integrity verification failed")
    metadata = db.execute("SELECT id, scope, sealed_count FROM main.test_syslog_segment LIMIT 2").fetchall()
    if len(metadata) != 1 or metadata[0][:2] != (1, _canonical(asdict(expected))):
        raise ValueError("TEST crash receipts do not match enrolled stream")
    sealed = metadata[0][2]
    rows = db.execute(
        "SELECT sequence, offset, size, digest, witness FROM main.test_syslog_receipt ORDER BY sequence LIMIT ?",
        (_MAX_COUNT + 1,),
    ).fetchall()
    if len(rows) > _MAX_COUNT:
        raise ValueError("too many TEST crash receipts")
    offset = 0
    records = []
    old_receipt = False
    for ordinal, (sequence, begin, size, digest, witness) in enumerate(rows, 1):
        if (
            any(type(value) is not int for value in (sequence, begin, size)) or sequence != ordinal
            or begin != offset or not 0 <= size <= _MAX_PAYLOAD or begin + size > len(raw)
            or type(digest) is not str or len(digest) != 64 or type(witness) is not str or len(witness) > 1024
        ):
            raise ValueError("invalid TEST crash receipt extent")
        payload = raw[begin:begin + size]
        object_ref = RawObject.from_bytes(expected.site_id, payload)
        key = ObservationKey(expected, sequence)
        if object_ref.sha256 != digest:
            raise ValueError("TEST crash Raw differs from committed receipt")
        try:
            metadata = decode_syslog_receipt_witness(witness, key, object_ref)
        except ValueError as exc:
            raise ValueError("invalid TEST crash receipt witness") from exc
        if enrollment is not None:
            if scope := metadata.get("scope"):
                context = WindowsTestSyslogScopeWitness(**{
                    name: scope[name] for name in WindowsTestSyslogScopeWitness.__dataclass_fields__
                })
                if (context.site_alias, context.run_id, (context.peer_ip, context.peer_port)) != enrollment[:3]:
                    raise ValueError("closed TEST Syslog witness is outside the enrolled receiver scope")
                records.append(ClosedWindowsTestSyslogWitness(key, object_ref, context, payload))
            else:
                old_receipt = True
        offset += size
    if sealed is not None and (type(sealed) is not int or sealed != len(rows) or offset != len(raw)):
        raise ValueError("TEST crash seal conflicts with validated bytes or receipts")
    if enrollment is not None and sealed != enrollment[3]:
        raise ValueError("closed TEST Syslog seal is not the receiver's confirmed count")
    report = VerifiedWindowsTestCrash(len(rows), offset, len(raw) - offset, sealed)
    return report, tuple(records) if enrollment is not None and not old_receipt else None
