"""Verify Windows isolated TEST crash receipts against a private SQLite analysis copy."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from netconsole.core.v2_identity_contract import RawObject, StreamKey
from netconsole.storage.v2_syslog_test_segment import _MAX_COUNT, _MAX_PAYLOAD, _canonical, _require_test
from netconsole.storage.v2_windows_capture_probe import (
    WindowsTestCrashSnapshot,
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
                return _verify_index(db, files["1.raw"], expected)
        except sqlite3.Error as error:
            raise ValueError("unreadable TEST crash receipt index") from error


def _verify_index(db: sqlite3.Connection, raw: bytes, expected: StreamKey) -> VerifiedWindowsTestCrash:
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
    if db.execute("PRAGMA journal_mode").fetchone() != ("wal",) or db.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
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
    for ordinal, (sequence, begin, size, digest, witness) in enumerate(rows, 1):
        if (
            any(type(value) is not int for value in (sequence, begin, size)) or sequence != ordinal
            or begin != offset or not 0 <= size <= _MAX_PAYLOAD or begin + size > len(raw)
            or type(digest) is not str or len(digest) != 64 or type(witness) is not str or len(witness) > 1024
        ):
            raise ValueError("invalid TEST crash receipt extent")
        if RawObject.from_bytes(expected.site_id, raw[begin:begin + size]).sha256 != digest:
            raise ValueError("TEST crash Raw differs from committed receipt")
        info = json.loads(witness)
        if (
            not isinstance(info, dict) or set(info) != {"selector", "attempt", "received_at"}
            or info["selector"] != "syslog_udp_application" or type(info["attempt"]) is not int or info["attempt"] != 1
            or type(info["received_at"]) is not int or info["received_at"] < 0 or witness != _canonical(info)
        ):
            raise ValueError("invalid TEST crash receipt witness")
        offset += size
    if sealed is not None and (type(sealed) is not int or sealed != len(rows) or offset != len(raw)):
        raise ValueError("TEST crash seal conflicts with validated bytes or receipts")
    return VerifiedWindowsTestCrash(len(rows), offset, len(raw) - offset, sealed)
