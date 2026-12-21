"""Bounded integer TEST Quick Ping Raw bytes and durable receipts."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import sqlite3

from netconsole.core.ping.fping_v5_models import validate_timed_parser_inputs
from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT
from netconsole.core.runtime_environment import production_write_allowed, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_integer_quick_ping import (
    TEST_COMPLETED, TEST_RUNNING, IntegerQuickPingTarget, require_integer_quick_ping_task,
)


MAX_RECORDS = 8
MAX_RAW_BYTES = FPING_OUTPUT_LIMIT * MAX_RECORDS


@dataclass(frozen=True, slots=True)
class IntegerQuickPingReceipt:
    sequence: int
    offset: int
    size: int
    sha256: str
    received_at: str
    timeout_ms: int


@dataclass(frozen=True, slots=True)
class IntegerQuickPingReplay:
    target: IntegerQuickPingTarget
    raw: bytes
    receipts: tuple[IntegerQuickPingReceipt, ...]


def _capture_directory(site: IntegerSite, target: IntegerQuickPingTarget) -> Path:
    if target.site_id != site.site_id:
        raise PermissionError("Quick Ping Raw target belongs to another integer site")
    parent = safe_path(site.directory / "raw" / "quick_ping")
    name = f"task-{target.task_id}-session-{target.session_id}"
    path = safe_path(parent / name)
    if not path.is_relative_to(parent):
        raise ValueError("Quick Ping Raw path escaped the integer site")
    return path


def _require_test_site(site: IntegerSite, target: IntegerQuickPingTarget) -> None:
    if (
        type(site) is not IntegerSite
        or type(target) is not IntegerQuickPingTarget
        or runtime_mode() is not RuntimeMode.TEST
        or production_write_allowed()
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
    ):
        raise PermissionError("integer Quick Ping Raw requires an isolated TEST site")
    site.verify_ready()


def _guard(site: IntegerSite, target: IntegerQuickPingTarget) -> Path:
    _require_test_site(site, target)
    require_integer_quick_ping_task(site, target, TEST_RUNNING)
    parent = safe_path(site.directory / "raw")
    parent.mkdir(exist_ok=True)
    directory = _capture_directory(site, target)
    if directory.exists():
        raise ValueError("Quick Ping Raw capture already exists; preserve the prior evidence")
    directory.parent.mkdir(exist_ok=True)
    return directory


class IntegerQuickPingRawStore:
    """One-use writer; a sealed capture can only be reopened read-only."""

    def __init__(self, site: IntegerSite, target: IntegerQuickPingTarget, directory: Path, raw, index):
        self.site = site
        self.target = target
        self.directory = directory
        self.raw_path = directory / "capture.raw"
        self.receipt_path = directory / "receipts.sqlite3"
        self._raw = raw
        self._index = index
        self._closed = False
        self._sealed = False

    @classmethod
    def open_for_capture(cls, site: IntegerSite, target: IntegerQuickPingTarget) -> "IntegerQuickPingRawStore":
        directory = _guard(site, target)
        directory.mkdir()
        raw_path = directory / "capture.raw"
        receipt_path = directory / "receipts.sqlite3"
        raw = raw_path.open("xb")
        try:
            index = sqlite3.connect(receipt_path, isolation_level=None)
            if index.execute("PRAGMA journal_mode=WAL").fetchone() != ("wal",):
                raise RuntimeError("Quick Ping TEST receipt WAL unavailable")
            index.execute("PRAGMA synchronous=FULL")
            if index.execute("PRAGMA synchronous").fetchone() != (2,):
                raise RuntimeError("Quick Ping TEST receipt FULL sync unavailable")
            index.executescript(
                """
                CREATE TABLE capture_meta (
                    id INTEGER PRIMARY KEY CHECK(id=1),
                    site_id INTEGER NOT NULL CHECK(site_id > 0),
                    task_id INTEGER NOT NULL CHECK(task_id > 0),
                    session_id INTEGER NOT NULL CHECK(session_id > 0),
                    source_id INTEGER NOT NULL CHECK(source_id > 0),
                    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
                    device_id INTEGER NOT NULL CHECK(device_id > 0),
                    address_id INTEGER NOT NULL CHECK(address_id > 0),
                    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
                    address TEXT NOT NULL CHECK(address = '127.0.0.1'),
                    sealed INTEGER NOT NULL CHECK(sealed IN (0,1)),
                    record_count INTEGER NOT NULL CHECK(record_count BETWEEN 0 AND 8)
                ) STRICT;
                CREATE TABLE quick_ping_receipts (
                    sequence INTEGER PRIMARY KEY CHECK(sequence > 0),
                    offset INTEGER NOT NULL CHECK(offset >= 0),
                    size INTEGER NOT NULL CHECK(size > 0),
                    sha256 TEXT NOT NULL CHECK(length(sha256) = 64),
                    received_at TEXT NOT NULL,
                    timeout_ms INTEGER NOT NULL CHECK(timeout_ms BETWEEN 1 AND 60000)
                ) STRICT;
                """,
            )
            index.execute(
                """
                INSERT INTO capture_meta VALUES (1,?,?,?,?,?,?,?,?,?,0,0)
                """,
                (
                    target.site_id, target.task_id, target.session_id, target.source_id,
                    target.generation_id, target.device_id, target.address_id,
                    target.role, target.address,
                ),
            )
        except BaseException:
            raw.close()
            try:
                index.close()
            except UnboundLocalError:
                pass
            raise
        return cls(site, target, directory, raw, index)

    def persist(self, payload: bytes, received_at: str, timeout_ms: int) -> IntegerQuickPingReceipt:
        if self._closed or self._sealed:
            raise ValueError("Quick Ping Raw writer is closed or sealed")
        if type(payload) is not bytes or not payload or len(payload) > FPING_OUTPUT_LIMIT:
            raise ValueError("Quick Ping Raw record exceeds its bound")
        received_at, timeout_ms = validate_timed_parser_inputs(received_at, timeout_ms)
        current = os.fstat(self._raw.fileno()).st_size
        if current + len(payload) > MAX_RAW_BYTES:
            raise ValueError("Quick Ping Raw capture exceeds its bound")
        count = self._index.execute("SELECT record_count, sealed FROM capture_meta WHERE id=1").fetchone()
        if count is None or count[1] or count[0] >= MAX_RECORDS:
            raise ValueError("Quick Ping Raw record budget is exhausted")
        sequence = int(count[0]) + 1
        digest = sha256(payload).hexdigest()
        self._raw.seek(current)
        if self._raw.write(payload) != len(payload):
            raise OSError("Quick Ping Raw write was incomplete")
        self._raw.flush()
        os.fsync(self._raw.fileno())
        self._index.execute("BEGIN IMMEDIATE")
        try:
            self._index.execute(
                "INSERT INTO quick_ping_receipts VALUES (?,?,?,?,?,?)",
                (sequence, current, len(payload), digest, received_at, timeout_ms),
            )
            self._index.execute(
                "UPDATE capture_meta SET record_count=? WHERE id=1", (sequence,),
            )
            self._index.execute("COMMIT")
        except BaseException:
            self._index.execute("ROLLBACK")
            raise
        return IntegerQuickPingReceipt(sequence, current, len(payload), digest, received_at, timeout_ms)

    def seal(self) -> None:
        if self._closed or self._sealed:
            raise ValueError("Quick Ping Raw writer is closed or already sealed")
        row = self._index.execute(
            "SELECT sealed, record_count FROM capture_meta WHERE id=1",
        ).fetchone()
        if row is None or row[0] or not 1 <= row[1] <= MAX_RECORDS:
            raise ValueError("Quick Ping Raw capture has no complete bounded records")
        total = self._index.execute("SELECT COALESCE(SUM(size),0) FROM quick_ping_receipts").fetchone()[0]
        if total != os.fstat(self._raw.fileno()).st_size:
            raise ValueError("Quick Ping Raw tail is not fully receipted")
        self._raw.flush()
        os.fsync(self._raw.fileno())
        self._index.execute("BEGIN IMMEDIATE")
        try:
            self._index.execute("UPDATE capture_meta SET sealed=1 WHERE id=1")
            self._index.execute("COMMIT")
        except BaseException:
            self._index.execute("ROLLBACK")
            raise
        self._sealed = True

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._index.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() != (0, 0, 0):
                raise RuntimeError("Quick Ping TEST receipt WAL truncation unconfirmed")
        finally:
            try:
                self._raw.close()
            finally:
                self._index.close()

    def __enter__(self) -> "IntegerQuickPingRawStore":
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.close()

    @classmethod
    def read_sealed(cls, site: IntegerSite, target: IntegerQuickPingTarget) -> IntegerQuickPingReplay:
        return cls._read_sealed(site, target, TEST_COMPLETED)

    @classmethod
    def _verify_sealed_claim(cls, site: IntegerSite, target: IntegerQuickPingTarget) -> IntegerQuickPingReplay:
        return cls._read_sealed(site, target, TEST_RUNNING)

    @classmethod
    def _read_sealed(cls, site: IntegerSite, target: IntegerQuickPingTarget, state: str) -> IntegerQuickPingReplay:
        _require_test_site(site, target)
        require_integer_quick_ping_task(site, target, state)
        directory = _capture_directory(site, target)
        raw_path = safe_path(directory / "capture.raw")
        receipt_path = safe_path(directory / "receipts.sqlite3")
        if not raw_path.is_file() or not receipt_path.is_file():
            raise ValueError("Quick Ping Raw capture is incomplete")
        for suffix in ("-wal", "-shm", "-journal"):
            try:
                receipt_path.with_name(receipt_path.name + suffix).lstat()
            except FileNotFoundError:
                continue
            raise ValueError("Quick Ping TEST receipt index is not a closed checkpoint")
        with raw_path.open("rb") as raw, closing(
            sqlite3.connect(f"{receipt_path.as_uri()}?mode=ro&immutable=1", uri=True),
        ) as index:
            index.execute("PRAGMA query_only=ON")
            meta = index.execute(
                "SELECT site_id,task_id,session_id,source_id,generation_id,device_id,address_id,role,address,sealed,record_count "
                "FROM capture_meta WHERE id=1",
            ).fetchone()
            expected = (
                target.site_id, target.task_id, target.session_id, target.source_id,
                target.generation_id, target.device_id, target.address_id,
                target.role, target.address, 1,
            )
            if meta is None or tuple(meta[:10]) != expected:
                raise ValueError("Quick Ping Raw receipt scope mismatch")
            data = raw.read(MAX_RAW_BYTES + 1)
            if len(data) > MAX_RAW_BYTES:
                raise ValueError("Quick Ping Raw capture exceeds its bound")
            rows = index.execute(
                "SELECT sequence,offset,size,sha256,received_at,timeout_ms "
                "FROM quick_ping_receipts ORDER BY sequence LIMIT ?",
                (MAX_RECORDS + 1,),
            ).fetchall()
            if len(rows) != meta[10] or not 1 <= len(rows) <= MAX_RECORDS:
                raise ValueError("Quick Ping Raw receipt count is not sealed")
            receipts = []
            end = 0
            for expected_sequence, row in enumerate(rows, 1):
                sequence, offset, size, digest, received_at, timeout_ms = row
                if sequence != expected_sequence or offset != end or size <= 0:
                    raise ValueError("Quick Ping Raw receipt range is not contiguous")
                validate_timed_parser_inputs(received_at, timeout_ms)
                payload = data[offset:offset + size]
                if len(payload) != size or sha256(payload).hexdigest() != digest:
                    raise ValueError("Quick Ping Raw bytes do not match their receipt")
                receipts.append(IntegerQuickPingReceipt(*row))
                end += size
            if end != len(data):
                raise ValueError("Quick Ping Raw has an unreceipted tail")
        return IntegerQuickPingReplay(target, data, tuple(receipts))
