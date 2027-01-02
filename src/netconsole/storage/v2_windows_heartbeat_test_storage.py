"""Isolated NTFS Heartbeat timing receipts. No product default or crash-WAL opening."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import BinaryIO, Iterator

from netconsole.core.v2_collection_engine import Capture, CollectionMode, DurableReceipt, Received
from netconsole.core.v2_identity_contract import CaptureFormat, ObservationKey, RawObject, StreamKey, TargetRole
from netconsole.core.v2_heartbeat_shard_contract import (
    HeartbeatRoster, heartbeat_shard_descriptor, heartbeat_shard_source,
)
from netconsole.storage.v2_collection_file_raw import _wire
from netconsole.storage.v2_heartbeat_timing_witness import (
    TIMED_HEARTBEAT_SELECTOR,
    HeartbeatTimingWitness,
    _encoded,
    verified_inputs,
)
from netconsole.storage.v2_syslog_test_segment import _require_test
from netconsole.storage.v2_windows_capture_probe import (
    open_private_windows_test_closed_heartbeat_view,
    open_private_windows_test_raw,
    open_private_windows_test_receipt_index,
)

_MAX_SEGMENT = 16 * 1024 * 1024
_MAX_RECEIPTS = 4096

_META_SQL = (
    "CREATE TABLE heartbeat_segment (id INTEGER PRIMARY KEY CHECK(id=1), "
    "stream BLOB NOT NULL, descriptor BLOB NOT NULL, sealed_count INTEGER)"
)
_RECEIPT_SQL = (
    "CREATE TABLE heartbeat_receipt (sequence INTEGER PRIMARY KEY, "
    "offset INTEGER NOT NULL, size INTEGER NOT NULL, digest TEXT NOT NULL, witness BLOB NOT NULL)"
)
_RECEIPT_COLUMNS = (
    "sequence, offset, size, CASE WHEN length(digest) = 64 THEN digest END, "
    "CASE WHEN typeof(witness) = 'blob' AND length(witness) BETWEEN 1 AND 4096 THEN witness END"
)


def heartbeat_windows_test_scope(stream: StreamKey) -> str:
    if type(stream) is not StreamKey:
        raise TypeError("typed Heartbeat stream required")
    return sha256(_wire(asdict(stream))).hexdigest()


@contextmanager
def open_private_windows_test_heartbeat(
    root: Path, stream: StreamKey, *, site_alias: str, roster: HeartbeatRoster,
) -> Iterator[_HeartbeatReceiptSegment]:
    _require_test()
    scope = heartbeat_windows_test_scope(stream)
    # The pinned Raw writer excludes an independent writer before either opens the index.
    with open_private_windows_test_raw(root, scope) as raw:
        with open_private_windows_test_receipt_index(root, scope) as db:
            yield _HeartbeatReceiptSegment(raw, db, stream, site_alias=site_alias, roster=roster)


class _HeartbeatReceiptReadModel:
    def __init__(
        self, raw: BinaryIO, db: sqlite3.Connection, stream: StreamKey, *,
        site_alias: str, roster: HeartbeatRoster, snapshot_size: int | None = None,
    ) -> None:
        _require_test()
        if (
            type(stream) is not StreamKey or type(site_alias) is not str or not site_alias.strip()
            or len(site_alias) > 128 or type(roster) is not tuple
            or not 1 <= len(roster) <= _MAX_RECEIPTS
            or any(
                type(row) is not tuple or len(row) != 3
                or any(type(value) is not str or not 0 < len(value) <= 128 for value in row)
                or row[2] not in {"PRIMARY", "BACKUP", "UNKNOWN"}
                for row in roster
            )
            or len({row[0] for row in roster}) != len(roster)
            or heartbeat_shard_source(stream.site_id, roster, timed=True) != stream.source_id
        ):
            raise ValueError("native Heartbeat shard descriptor mismatch")
        self._raw, self._db, self._stream = raw, db, stream
        self._snapshot_size = snapshot_size
        self._identity = _wire(asdict(stream)), _wire(
            heartbeat_shard_descriptor(site_alias, CollectionMode.COLLECT_ONLY, roster, timed=True)
        )

    def _schema(self) -> list[tuple]:
        return [tuple(row) for row in self._db.execute("SELECT type, name, sql FROM sqlite_schema LIMIT 3")]

    def _size(self) -> int:
        size = self._snapshot_size if self._snapshot_size is not None else os.fstat(self._raw.fileno()).st_size
        if size > _MAX_SEGMENT:
            raise ValueError("Heartbeat Raw exceeds the TEST segment budget")
        return size

    def _seal_count(self) -> int | None:
        if sorted(self._schema()) != [
            ("table", "heartbeat_receipt", _RECEIPT_SQL),
            ("table", "heartbeat_segment", _META_SQL),
        ]:
            raise ValueError("unexpected Heartbeat TEST index schema")
        row = self._db.execute("SELECT stream, descriptor, sealed_count FROM heartbeat_segment WHERE id=1").fetchone()
        if row is None or row[:2] != self._identity:
            raise ValueError("Heartbeat index belongs to another shard")
        if row[2] is not None and (
            type(row[2]) is not int or not 1 <= row[2] <= _MAX_RECEIPTS
        ):
            raise ValueError("invalid Heartbeat seal")
        return row[2]

    def _verified_row(self, row: tuple) -> tuple[Received, RawObject]:
        sequence, offset, size, digest, encoded = row
        if (
            type(sequence) is not int or not 1 <= sequence <= _MAX_RECEIPTS
            or type(offset) is not int or type(size) is not int
            or offset < 0 or size <= 0 or offset + size > self._size()
            or type(digest) is not str or len(digest) != 64
            or type(encoded) is not bytes or not 0 < len(encoded) <= 4096
        ):
            raise ValueError("invalid Heartbeat receipt extent")
        self._raw.seek(offset)
        payload = self._raw.read(size)
        obj = RawObject.from_bytes(self._stream.site_id, payload)
        if obj.byte_length != size or obj.sha256 != digest:
            raise ValueError("Heartbeat Raw does not match confirmed receipt")
        witness = HeartbeatTimingWitness(encoded, sha256(encoded).hexdigest())
        try:
            host_received_ns = json.loads(encoded)["receipt_host_ns"]
        except (KeyError, TypeError) as exc:
            raise ValueError("invalid Heartbeat receipt clock") from exc
        item = Received(
            ObservationKey(self._stream, sequence), TIMED_HEARTBEAT_SELECTOR, 1,
            Capture(payload, CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.UNKNOWN), host_received_ns,
        )
        verified_inputs(witness, item)
        return item, obj

    def _inventory(self, count: int) -> Iterator[tuple[Received, DurableReceipt, bytes]]:
        rows = self._db.execute(
            f"SELECT {_RECEIPT_COLUMNS} FROM heartbeat_receipt ORDER BY sequence LIMIT ?",
            (_MAX_RECEIPTS + 1,),
        )
        end, seen = 0, 0
        for seen, row in enumerate(rows, 1):
            if seen > count or row[0] != seen or row[1] != end:
                raise ValueError("non-contiguous Heartbeat receipts")
            item, obj = self._verified_row(row)
            end += obj.byte_length
            yield item, DurableReceipt(item.key, obj, replayed=True), row[4]
        if seen != count or end != self._size():
            raise ValueError("unconfirmed Heartbeat Raw tail or count mismatch; preserve for review")

    def _sealed_records(self) -> tuple[tuple[Received, DurableReceipt, bytes], ...]:
        count = self._seal_count()
        if count is None:
            raise ValueError("validated Heartbeat seal required")
        return tuple(self._inventory(count))


class _HeartbeatReceiptSegment(_HeartbeatReceiptReadModel):
    def __init__(
        self, raw: BinaryIO, db: sqlite3.Connection, stream: StreamKey, *,
        site_alias: str, roster: HeartbeatRoster,
    ) -> None:
        super().__init__(raw, db, stream, site_alias=site_alias, roster=roster)
        self._lock = Lock()
        db.execute("PRAGMA trusted_schema=OFF")
        with self._transaction():
            schema = self._schema()
            if not schema and self._size() == 0:
                db.execute(_META_SQL)
                db.execute(_RECEIPT_SQL)
                db.execute("INSERT INTO heartbeat_segment VALUES (1, ?, ?, NULL)", self._identity)
            self._seal_count()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        _require_test()
        with self._lock:
            db = self._db
            if (
                db.in_transaction or db.execute("PRAGMA journal_mode").fetchone()[0] != "wal"
                or db.execute("PRAGMA synchronous").fetchone()[0] != 2
            ):
                raise ValueError("independent WAL/FULL transaction required")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def confirm_timed(self, item: Received, host_read_time: str, launch_timeout_ms: int) -> DurableReceipt:
        if type(item) is not Received or item.key.stream != self._stream:
            raise ValueError("wrong Heartbeat stream")
        payload = item.capture.payload
        if not 0 < len(payload) <= _MAX_SEGMENT:
            raise ValueError("invalid Heartbeat Raw length")
        encoded = _encoded(item, host_read_time, launch_timeout_ms)
        obj = RawObject.from_bytes(self._stream.site_id, payload)
        HeartbeatTimingWitness(encoded, sha256(encoded).hexdigest())
        sequence = item.key.sequence
        with self._transaction():
            db = self._db
            sealed = self._seal_count()
            existing = db.execute(
                f"SELECT {_RECEIPT_COLUMNS} FROM heartbeat_receipt WHERE sequence=?", (sequence,)
            ).fetchone()
            if existing is not None:
                previous, previous_obj = self._verified_row(existing)
                if previous != item or existing[4] != encoded:
                    raise ValueError("immutable Heartbeat observation or time conflict")
                return DurableReceipt(item.key, previous_obj, replayed=True)
            if sealed is not None:
                raise ValueError("Heartbeat generation sealed")
            last = db.execute(
                "SELECT sequence, offset + size FROM heartbeat_receipt ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            expected, end = (1, 0) if last is None else (last[0] + 1, last[1])
            if not (sequence == expected <= _MAX_RECEIPTS and 0 <= end <= _MAX_SEGMENT - len(payload)):
                raise ValueError("non-contiguous or oversized Heartbeat generation")
            if self._size() != end:
                raise ValueError("unconfirmed Heartbeat Raw tail; preserve for review")
            self._raw.seek(end)
            if self._raw.write(payload) != len(payload):
                raise OSError("short Heartbeat Raw write")
            self._raw.flush()
            os.fsync(self._raw.fileno())
            db.execute("INSERT INTO heartbeat_receipt VALUES (?, ?, ?, ?, ?)", (
                sequence, end, obj.byte_length, obj.sha256, encoded,
            ))
        return DurableReceipt(item.key, obj)

    def seal(self, expected_count: int) -> None:
        if type(expected_count) is not int or not 1 <= expected_count <= _MAX_RECEIPTS:
            raise ValueError("explicit completed Heartbeat record count required")
        with self._transaction():
            sealed = self._seal_count()
            if sealed is not None and sealed != expected_count:
                raise ValueError("Heartbeat generation seal is immutable")
            for _ in self._inventory(expected_count):
                pass
            if sealed is None:
                self._db.execute("UPDATE heartbeat_segment SET sealed_count=? WHERE id=1", (expected_count,))

    def require_empty(self) -> None:
        """A new child must not reopen a generation with prior evidence."""
        with self._transaction():
            if self._seal_count() is not None or self._size() or self._db.execute(
                "SELECT 1 FROM heartbeat_receipt LIMIT 1"
            ).fetchone() is not None:
                raise ValueError("finite Heartbeat producer requires a new generation")

    def read_sealed(self) -> tuple[tuple[Received, DurableReceipt, bytes], ...]:
        # Existing writer-owned, local read; no sender-origin transfer proof.
        with self._transaction():
            return self._sealed_records()


def read_closed_windows_test_heartbeat(
    root: Path, stream: StreamKey, *, site_alias: str, roster: HeartbeatRoster,
) -> tuple[tuple[Received, DurableReceipt, bytes], ...]:
    """Verify an entire locally sealed TEST generation without writer authority."""
    with open_private_windows_test_closed_heartbeat_view(root, heartbeat_windows_test_scope(stream)) as (raw, db):
        with BytesIO(raw) as snapshot:
            model = _HeartbeatReceiptReadModel(
                snapshot, db, stream, site_alias=site_alias, roster=roster, snapshot_size=len(raw),
            )
            result = model._sealed_records()
    return result
