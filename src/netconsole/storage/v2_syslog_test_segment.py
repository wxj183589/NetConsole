"""Bounded Syslog receipt-segment experiment with caller-owned TEST handles.

This implements the ordering contract, not the Windows product authority.
The caller owns and pre-provisions the segment and SQLite index. This module
does not create a directory or file, register a source, or enable a listener.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
import json
import os
import sqlite3
import stat
from typing import BinaryIO, Iterator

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


class TestSyslogReceiptSegment:
    """One pre-existing segment and a dedicated WAL/FULL SQLite confirmation index."""

    __test__ = False

    def __init__(self, raw: BinaryIO, index: sqlite3.Connection, stream: StreamKey) -> None:
        _require_test()
        if type(stream) is not StreamKey:
            raise ValueError("one adopted TEST stream is required")
        self._raw = raw
        self._index = index
        self._stream = stream
        self._scope = _canonical(asdict(stream))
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
        metadata = json.loads(witness)
        received = Received(
            ObservationKey(self._stream, sequence), metadata["selector"], metadata["attempt"],
            Capture(payload, CaptureFormat.SYSLOG_APPLICATION_BYTES, TargetRole.UNKNOWN), metadata["received_at"],
        )
        return VerifiedReplay(received, DurableReceipt(received.key, raw, replayed=True))

    def persist(self, received: Received) -> DurableReceipt:
        if (
            type(received) is not Received or received.key.stream != self._stream
            or received.capture.format is not CaptureFormat.SYSLOG_APPLICATION_BYTES
            or received.capture.role is not TargetRole.UNKNOWN
            or len(received.capture.payload) > _MAX_PAYLOAD
        ):
            raise ValueError("Syslog input does not belong to the adopted TEST stream")
        witness = _canonical({
            "selector": received.selector, "attempt": received.attempt, "received_at": received.host_received_ns,
        })
        sequence = received.key.sequence
        with self._transaction():
            sealed = self._sealed()
            prior = self._index.execute(
                "SELECT sequence, offset, size, digest, witness FROM test_syslog_receipt WHERE sequence=?",
                (sequence,),
            ).fetchone()
            if prior is not None:
                replay = self._read_row(prior)
                if replay.received != received:
                    raise ValueError("immutable Syslog observation conflict")
                return replay.receipt
            if sealed is not None:
                raise ValueError("the Syslog generation is sealed")
            last = self._last_sequence()
            expected, confirmed_end = (1, 0) if last is None else (last[0] + 1, last[1])
            if sequence != expected or sequence > _MAX_COUNT:
                raise ValueError("non-contiguous or oversized Syslog generation")
            if self._size() != confirmed_end:
                raise ValueError("unconfirmed Raw tail; preserve the segment for review")
            payload = received.capture.payload
            if confirmed_end + len(payload) > _MAX_SEGMENT:
                raise ValueError("TEST segment byte limit exceeded")
            raw = RawObject.from_bytes(self._stream.site_id, payload)
            self._raw.seek(confirmed_end)
            if self._raw.write(payload) != len(payload):
                raise OSError("short Syslog segment write")
            self._raw.flush()
            os.fsync(self._raw.fileno())
            self._index.execute(
                "INSERT INTO test_syslog_receipt VALUES (?, ?, ?, ?, ?)",
                (sequence, confirmed_end, raw.byte_length, raw.sha256, witness),
            )
        return DurableReceipt(received.key, raw)

    def _verify_sealed_inventory(self, expected_count: int) -> tuple[VerifiedReplay, ...]:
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
                raise ValueError("gap or overlap in confirmed Syslog receipts")
            verified.append(self._read_row(row))
            offset += row[2]
        if self._size() != offset:
            raise ValueError("unconfirmed Raw tail; preserve the segment for review")
        return tuple(verified)

    def seal(self, confirmed_source_count: int) -> None:
        with self._transaction():
            prior = self._sealed()
            if prior is not None and prior != confirmed_source_count:
                raise ValueError("conflicting Syslog seal")
            self._verify_sealed_inventory(confirmed_source_count)
            if prior is None:
                self._index.execute(
                    "UPDATE test_syslog_segment SET sealed_count=? WHERE id=1",
                    (confirmed_source_count,),
                )

    def replay_sealed(self) -> tuple[VerifiedReplay, ...]:
        with self._transaction():
            count = self._sealed()
            if count is None:
                raise ValueError("no confirmed Syslog generation seal")
            return self._verify_sealed_inventory(count)
