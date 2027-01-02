"""Bounded receipt-segment experiment with caller-owned TEST handles.

This implements the ordering contract, not the Windows product authority.
The caller owns and pre-provisions the segment and SQLite index. This module
does not create a directory or file, register a source, or enable a listener.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import json
import os
import sqlite3
import stat
from typing import BinaryIO, Iterator

from netconsole.storage.v2_syslog_receipt_witness import WindowsTestSyslogScopeWitness, decode_syslog_receipt_witness

from netconsole.core.ping.fping_v5_models import TIMED_OUTPUT_SELECTOR, validate_timed_parser_inputs
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_engine import Capture, DurableReceipt, Received, VerifiedReplay
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, StreamKey, TargetRole

_MAX_SEGMENT = 8 * 1024 * 1024
_MAX_PAYLOAD = 65_535
_MAX_COUNT = 256


def _require_test() -> None:
    if (
        runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_STORAGE_MODE") != "isolated_test"
        or os.environ.get("NETCONSOLE_COLLECTION_MODE") != "disabled"
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
    ):
        raise PermissionError("isolated TEST only; no product capture authority")


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def append_durable_raw(raw: BinaryIO, *, confirmed_end: int, payload: bytes) -> None:
    """Sync one append on an owned file; the caller commits the receipt separately.

    The caller must hold exclusive write authority and confirm that the file
    extent matches confirmed_end. On error, leave any unconfirmed bytes intact
    for the caller's recovery path. A successful return is not a receipt.
    """
    raw.seek(confirmed_end)
    if raw.write(payload) != len(payload):
        raise OSError("short Raw segment write")
    raw.flush()
    os.fsync(raw.fileno())


class _TestReceiptSegment:
    """One pre-existing segment and a dedicated WAL/FULL SQLite confirmation index."""

    __test__ = False

    def __init__(
        self, raw: BinaryIO, index: sqlite3.Connection, stream: StreamKey,
        *, capture_format: CaptureFormat, role: TargetRole, selector: str | None = None,
    ) -> None:
        _require_test()
        if type(stream) is not StreamKey:
            raise ValueError("one adopted TEST stream is required")
        self._raw = raw
        self._index = index
        self._stream = stream
        self._format, self._role, self._selector = capture_format, role, selector
        # Scope encoding for existing Syslog segments (including crash recovery) stays unchanged.
        self._scope = _canonical(asdict(stream) if selector is None else {
            "stream": asdict(stream), "selector": selector, "role": role.value,
        })
        self._size()
        with self._transaction():
            index.execute(
                "CREATE TABLE IF NOT EXISTS test_syslog_segment ("
                "id INTEGER PRIMARY KEY CHECK(id=1), scope TEXT NOT NULL, sealed_count INTEGER)"
            )
            index.execute(
                "CREATE TABLE IF NOT EXISTS test_syslog_receipt ("
                "sequence INTEGER PRIMARY KEY, offset INTEGER NOT NULL, "
                "size INTEGER NOT NULL, digest TEXT NOT NULL, witness TEXT NOT NULL)"
            )
            row = index.execute("SELECT scope FROM test_syslog_segment WHERE id=1").fetchone()
            if row is None:
                if self._size() != 0 or self._last_sequence() is not None:
                    raise ValueError("unowned bytes or receipts in pre-existing segment")
                index.execute("INSERT INTO test_syslog_segment VALUES (1, ?, NULL)", (self._scope,))
            elif row[0] != self._scope:
                raise ValueError("receipt index belongs to another stream")

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        _require_test()
        if self._index.in_transaction:
            raise ValueError("segment cannot borrow an active transaction")
        if (
            str(self._index.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal"
            or int(self._index.execute("PRAGMA synchronous").fetchone()[0]) != 2
        ):
            raise ValueError("WAL with synchronous=FULL is required")
        self._index.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._index.commit()
        except BaseException:
            self._index.rollback()
            raise

    def _size(self) -> int:
        opened = os.fstat(self._raw.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
            raise ValueError("the Raw segment must be a private regular file with one link")
        if not 0 <= opened.st_size <= _MAX_SEGMENT:
            raise ValueError("TEST segment byte limit exceeded")
        return opened.st_size

    def _last_sequence(self):
        return self._index.execute(
            "SELECT sequence, offset + size FROM test_syslog_receipt ORDER BY sequence DESC LIMIT 1"
        ).fetchone()

    def _sealed(self) -> int | None:
        row = self._index.execute("SELECT scope, sealed_count FROM test_syslog_segment WHERE id=1").fetchone()
        if row is None or row[0] != self._scope:
            raise ValueError("segment scope is not confirmed")
        return row[1]

    def _read_row(self, row) -> VerifiedReplay:
        sequence, offset, size, digest, witness = row
        if (
            not 1 <= sequence <= _MAX_COUNT or not 0 <= size <= _MAX_PAYLOAD
            or not 0 <= offset <= _MAX_SEGMENT or offset + size > self._size()
        ):
            raise ValueError("receipt range is outside the TEST segment")
        self._raw.seek(offset)
        payload = self._raw.read(size)
        raw = RawObject.from_bytes(self._stream.site_id, payload)
        if raw.byte_length != size or raw.sha256 != digest:
            raise ValueError("Raw bytes do not match the committed receipt")
        key = ObservationKey(self._stream, sequence)
        if self._format is CaptureFormat.SYSLOG_APPLICATION_BYTES:
            metadata = decode_syslog_receipt_witness(witness, key, raw)
        else:
            metadata = json.loads(witness)
        if self._selector is not None:
            if metadata.get("selector") != self._selector:
                raise ValueError("invalid timed Quick Ping selector")
            self._parser_inputs(metadata)
        received = Received(
            key, metadata["selector"], metadata["attempt"],
            Capture(payload, self._format, self._role), metadata["received_at"],
        )
        return VerifiedReplay(received, DurableReceipt(received.key, raw, replayed=True))

    @staticmethod
    def _parser_inputs(metadata: dict) -> tuple[str, int]:
        return validate_timed_parser_inputs(metadata.get("received_ts"), metadata.get("timeout_ms"))

    def _persist(
        self, received: Received, parser: tuple[str, int] | None = None,
        *, syslog_scope: WindowsTestSyslogScopeWitness | None = None,
    ) -> DurableReceipt:
        if (
            type(received) is not Received or received.key.stream != self._stream
            or received.capture.format is not self._format
            or received.capture.role is not self._role
            or (self._selector is not None and received.selector != self._selector)
            or len(received.capture.payload) > _MAX_PAYLOAD
        ):
            raise ValueError("capture input does not belong to the adopted TEST stream")
        metadata = {
            "selector": received.selector, "attempt": received.attempt, "received_at": received.host_received_ns,
        }
        if self._selector is not None:
            if parser is None:
                raise ValueError("missing capture-time parser inputs")
            metadata["received_ts"], metadata["timeout_ms"] = validate_timed_parser_inputs(*parser)
        syslog_raw = (RawObject.from_bytes(self._stream.site_id, received.capture.payload)
                      if self._format is CaptureFormat.SYSLOG_APPLICATION_BYTES else None)
        if syslog_scope is not None:
            if type(syslog_scope) is not WindowsTestSyslogScopeWitness or syslog_raw is None:
                raise ValueError("only a typed Syslog scope witness can bind this receipt")
            metadata["scope"] = syslog_scope.encode_fields(received.key, syslog_raw)
        witness = _canonical(metadata)
        if syslog_raw is not None:
            decode_syslog_receipt_witness(witness, received.key, syslog_raw)
        sequence = received.key.sequence
        with self._transaction():
            sealed = self._sealed()
            prior = self._index.execute(
                "SELECT sequence, offset, size, digest, witness FROM test_syslog_receipt WHERE sequence=?",
                (sequence,),
            ).fetchone()
            if prior is not None:
                replay = self._read_row(prior)
                if replay.received != received or prior[4] != witness:
                    raise ValueError("immutable capture observation conflict")
                return replay.receipt
            if sealed is not None:
                raise ValueError("the capture generation is sealed")
            last = self._last_sequence()
            expected, confirmed_end = (1, 0) if last is None else (last[0] + 1, last[1])
            if sequence != expected or sequence > _MAX_COUNT:
                raise ValueError("non-contiguous or oversized capture generation")
            if self._size() != confirmed_end:
                raise ValueError("unconfirmed Raw tail; preserve the segment for review")
            payload = received.capture.payload
            if confirmed_end + len(payload) > _MAX_SEGMENT:
                raise ValueError("TEST segment byte limit exceeded")
            raw = syslog_raw or RawObject.from_bytes(self._stream.site_id, payload)
            append_durable_raw(self._raw, confirmed_end=confirmed_end, payload=payload)
            self._index.execute(
                "INSERT INTO test_syslog_receipt VALUES (?, ?, ?, ?, ?)",
                (sequence, confirmed_end, raw.byte_length, raw.sha256, witness),
            )
        return DurableReceipt(received.key, raw)

    def _verify_sealed_inventory(self, expected_count: int):
        if type(expected_count) is not int or not 0 <= expected_count <= _MAX_COUNT:
            raise ValueError("invalid confirmed source count")
        rows = self._index.execute(
            "SELECT sequence, offset, size, digest, witness FROM test_syslog_receipt ORDER BY sequence"
        ).fetchmany(_MAX_COUNT + 1)
        if len(rows) != expected_count:
            raise ValueError("accepted source count differs from committed receipts")
        offset = 0
        verified = []
        for sequence, row in enumerate(rows, 1):
            if row[:2] != (sequence, offset):
                raise ValueError("gap or overlap in confirmed Raw receipts")
            verified.append((self._read_row(row), row[4]))
            offset += row[2]
        if self._size() != offset:
            raise ValueError("unconfirmed Raw tail; preserve the segment for review")
        return tuple(verified)

    def seal(self, confirmed_source_count: int) -> None:
        with self._transaction():
            prior = self._sealed()
            if prior is not None and prior != confirmed_source_count:
                raise ValueError("conflicting Raw seal")
            self._verify_sealed_inventory(confirmed_source_count)
            if prior is None:
                self._index.execute(
                    "UPDATE test_syslog_segment SET sealed_count=? WHERE id=1",
                    (confirmed_source_count,),
                )

    def _sealed_rows(self):
        with self._transaction():
            count = self._sealed()
            if count is None:
                raise ValueError("no confirmed capture generation seal")
            return self._verify_sealed_inventory(count)



@dataclass(frozen=True, slots=True)
class TimedQuickPingReplay:
    capture: VerifiedReplay
    received_ts: str
    timeout_ms: int


class TestSyslogReceiptSegment(_TestReceiptSegment):
    def __init__(self, raw: BinaryIO, index: sqlite3.Connection, stream: StreamKey) -> None:
        super().__init__(raw, index, stream, capture_format=CaptureFormat.SYSLOG_APPLICATION_BYTES,
                         role=TargetRole.UNKNOWN)

    def persist(self, received: Received, *, scope: WindowsTestSyslogScopeWitness | None = None) -> DurableReceipt:
        return self._persist(received, syslog_scope=scope)

    def replay_sealed(self) -> tuple[VerifiedReplay, ...]:
        return tuple(entry for entry, _ in self._sealed_rows())


class TestQuickPingReceiptSegment(_TestReceiptSegment):
    """Original fping output and parser-time inputs confirmed in the same receipt."""

    def __init__(self, raw: BinaryIO, index: sqlite3.Connection, stream: StreamKey, *, role: TargetRole) -> None:
        if role is not TargetRole.PRIMARY and role is not TargetRole.BACKUP:
            raise ValueError("explicit Quick Ping target role required")
        super().__init__(raw, index, stream, capture_format=CaptureFormat.PROCESS_OUTPUT_BYTES, role=role,
                         selector=TIMED_OUTPUT_SELECTOR)

    def persist(self, received: Received, stamp: str, timeout: int) -> DurableReceipt:
        return self._persist(received, (stamp, timeout))

    def replay_sealed(self) -> tuple[TimedQuickPingReplay, ...]:
        return tuple(
            TimedQuickPingReplay(entry, *self._parser_inputs(json.loads(witness)))
            for entry, witness in self._sealed_rows()
        )
