"""Isolated TEST Raw receipts for the integer Syslog ingress."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import ipaddress
import json
import os
import sqlite3
import stat
from threading import RLock
from typing import BinaryIO, Iterator

from netconsole.services.ground_unattended.integer_syslog_ingress import (
    IntegerSyslogDurableReceipt,
    IntegerSyslogEnvelope,
    IntegerSyslogRawAdmission,
    IntegerSyslogReceiptCapacityExceeded,
    IntegerSyslogTransport,
)
from netconsole.services.v2_syslog_history_replay import PARSER as SYSLOG_PARSER, _payload_fields
from netconsole.storage.v2_syslog_test_segment import (
    _MAX_COUNT,
    _MAX_PAYLOAD,
    _MAX_SEGMENT,
    _require_test,
    append_durable_raw,
)

_SEGMENT_SQL = (
    "CREATE TABLE IF NOT EXISTS integer_syslog_segment ("
    "id INTEGER PRIMARY KEY CHECK(id=1), site_id INTEGER NOT NULL, run_id INTEGER NOT NULL, "
    "session_id INTEGER NOT NULL, raw_stream_id INTEGER NOT NULL) STRICT"
)
_RECEIPT_SQL = (
    "CREATE TABLE IF NOT EXISTS integer_syslog_receipt ("
    "sequence INTEGER PRIMARY KEY, offset INTEGER NOT NULL, size INTEGER NOT NULL, digest TEXT NOT NULL, "
    "site_id INTEGER NOT NULL, run_id INTEGER NOT NULL, session_id INTEGER NOT NULL, "
    "raw_stream_id INTEGER NOT NULL, source_ip TEXT NOT NULL, source_port INTEGER NOT NULL, "
    "transport TEXT NOT NULL CHECK(transport IN ('UDP','TCP')), received_ns INTEGER NOT NULL) STRICT"
)
_FACT_SQL = (
    "CREATE TABLE IF NOT EXISTS integer_syslog_fact ("
    "sequence INTEGER PRIMARY KEY, raw_sha256 TEXT NOT NULL, parser TEXT NOT NULL, "
    "version TEXT NOT NULL, fact_json TEXT NOT NULL, "
    "FOREIGN KEY(sequence) REFERENCES integer_syslog_receipt(sequence)) STRICT"
)
_FACT_VERSION = "v1"


class IntegerSyslogTestReceiptStore:
    """Caller-owned Raw/index pair implementing the integer TEST handoff only."""

    __test__ = False

    def __init__(
        self,
        raw: BinaryIO,
        index: sqlite3.Connection,
        *,
        site_id: int,
        run_id: int,
        session_id: int,
        raw_stream_id: int,
        read_only: bool = False,
    ) -> None:
        _require_test()
        self._raw, self._index = raw, index
        self._identity = (site_id, run_id, session_id, raw_stream_id)
        if any(type(value) is not int or value <= 0 for value in self._identity):
            raise ValueError("integer Syslog TEST scope must use positive integers")
        self._lock = RLock()
        self._raw_identity: tuple[int, int] | None = None
        self._confirmed_sequence = 0
        self._confirmed_end = 0
        self._size()
        if read_only:
            if index.execute("PRAGMA query_only").fetchone() != (1,):
                raise ValueError("integer Syslog History requires query-only index")
            row = index.execute(
                "SELECT site_id, run_id, session_id, raw_stream_id FROM integer_syslog_segment WHERE id=1"
            ).fetchone()
            if row is None or tuple(row) != self._identity:
                raise ValueError("integer Syslog History index belongs to another scope")
            self._confirmed_sequence, self._confirmed_end = self._review_receipt_chain()
            return
        with self._transaction():
            index.execute(_SEGMENT_SQL)
            index.execute(_RECEIPT_SQL)
            index.execute(_FACT_SQL)
            row = index.execute(
                "SELECT site_id, run_id, session_id, raw_stream_id FROM integer_syslog_segment WHERE id=1"
            ).fetchone()
            if row is None:
                if self._size() != 0 or index.execute("SELECT 1 FROM integer_syslog_receipt LIMIT 1").fetchone():
                    raise ValueError("unowned integer Syslog TEST bytes or receipts")
                index.execute("INSERT INTO integer_syslog_segment VALUES (1, ?, ?, ?, ?)", self._identity)
            elif tuple(row) != self._identity:
                raise ValueError("integer Syslog TEST receipt index belongs to another scope")
            self._confirmed_sequence, self._confirmed_end = self._review_receipt_chain()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        _require_test()
        with self._lock:
            if self._index.in_transaction:
                raise ValueError("integer Syslog TEST receipt store cannot borrow a transaction")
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
            raise ValueError("integer Syslog TEST Raw must be a private regular file with one link")
        if not 0 <= opened.st_size <= _MAX_SEGMENT:
            raise ValueError("integer Syslog TEST Raw exceeds the segment budget")
        identity = (int(opened.st_dev), int(opened.st_ino))
        if self._raw_identity is None:
            self._raw_identity = identity
        elif identity != self._raw_identity:
            raise ValueError("integer Syslog TEST Raw handle identity changed")
        return opened.st_size

    @staticmethod
    def _valid_digest(value: object) -> bool:
        return (
            type(value) is str
            and len(value) == hashlib.sha256().digest_size * 2
            and value == value.lower()
            and all(char in "0123456789abcdef" for char in value)
        )

    def _review_receipt_chain(self) -> tuple[int, int]:
        """Review the bounded committed chain once while its Raw handle is pinned."""
        raw_size = self._size()
        rows = self._index.execute(
            "SELECT sequence, offset, size, digest, site_id, run_id, session_id, raw_stream_id, "
            "source_ip, source_port, transport, received_ns "
            "FROM integer_syslog_receipt ORDER BY sequence LIMIT ?",
            (_MAX_COUNT + 1,),
        ).fetchall()
        if len(rows) > _MAX_COUNT:
            raise ValueError("integer Syslog TEST receipt chain exceeds its bound")

        confirmed_end = 0
        for expected_sequence, row in enumerate(rows, 1):
            (
                sequence, offset, size, digest, site_id, run_id, session_id,
                raw_stream_id, source_ip, source_port, transport, received_ns,
            ) = row
            if (
                type(sequence) is not int
                or sequence != expected_sequence
                or type(offset) is not int
                or type(size) is not int
                or offset != confirmed_end
                or offset < 0
                or size < 0
                or size > _MAX_PAYLOAD
                or offset + size > _MAX_SEGMENT
                or offset + size > raw_size
            ):
                raise ValueError("integer Syslog TEST receipt chain is not ordered and contiguous")
            if (
                (site_id, run_id, session_id, raw_stream_id) != self._identity
                or not self._valid_digest(digest)
            ):
                raise ValueError("integer Syslog TEST receipt identity or digest is invalid")
            try:
                ipaddress.ip_address(source_ip)
            except (TypeError, ValueError) as exc:
                raise ValueError("integer Syslog TEST receipt source identity is invalid") from exc
            if (
                type(source_port) is not int
                or not 1 <= source_port <= 65_535
                or transport not in {"UDP", "TCP"}
                or type(received_ns) is not int
                or received_ns < 0
            ):
                raise ValueError("integer Syslog TEST receipt metadata is invalid")
            self._raw.seek(offset)
            payload = self._raw.read(size)
            if len(payload) != size or hashlib.sha256(payload).hexdigest() != digest:
                raise ValueError("integer Syslog TEST Raw payload digest admission failed")
            confirmed_end += size

        if self._size() != raw_size or confirmed_end != raw_size:
            raise ValueError("unconfirmed integer Syslog Raw tail; preserve the TEST evidence")
        return (len(rows), confirmed_end)

    def admit(self, *, site_id: int, run_id: int) -> IntegerSyslogRawAdmission | None:
        if (site_id, run_id) != self._identity[:2]:
            return None
        return IntegerSyslogRawAdmission(*self._identity)

    def next_sequence(self, admission: IntegerSyslogRawAdmission) -> int:
        if type(admission) is not IntegerSyslogRawAdmission or (
            admission.site_id,
            admission.run_id,
            admission.session_id,
            admission.raw_stream_id,
        ) != self._identity:
            raise ValueError("integer Syslog TEST admission does not match the receipt scope")
        with self._transaction():
            if self._size() != self._confirmed_end:
                raise ValueError("unconfirmed integer Syslog Raw tail; preserve the TEST evidence")
            return self._confirmed_sequence + 1

    def persist(self, envelope: IntegerSyslogEnvelope) -> IntegerSyslogDurableReceipt:
        if type(envelope) is not IntegerSyslogEnvelope or (
            envelope.site_id,
            envelope.run_id,
            envelope.session_id,
            envelope.raw_stream_id,
        ) != self._identity:
            raise ValueError("integer Syslog envelope does not belong to the TEST receipt scope")
        digest = hashlib.sha256(envelope.payload).hexdigest()
        with self._lock:
            with self._transaction():
                if self._size() != self._confirmed_end:
                    raise ValueError("unconfirmed integer Syslog Raw tail; preserve the TEST evidence")
                prior = self._index.execute(
                    "SELECT sequence, offset, size, digest, site_id, run_id, session_id, raw_stream_id, "
                    "source_ip, source_port, transport, received_ns "
                    "FROM integer_syslog_receipt WHERE sequence=?",
                    (envelope.sequence,),
                ).fetchone()
                if prior is not None:
                    if not self._matches(prior, envelope, digest):
                        raise ValueError("immutable integer Syslog Raw receipt conflict")
                    return self._receipt(envelope, digest)
                last = self._index.execute(
                    "SELECT sequence, offset + size FROM integer_syslog_receipt ORDER BY sequence DESC LIMIT 1"
                ).fetchone()
                expected, confirmed_end = (
                    self._confirmed_sequence + 1,
                    self._confirmed_end,
                )
                if last is not None and last != (self._confirmed_sequence, self._confirmed_end):
                    raise ValueError("integer Syslog TEST receipt chain changed after admission")
                if envelope.sequence != expected:
                    raise ValueError("non-contiguous integer Syslog TEST receipt sequence")
                if self._size() != confirmed_end:
                    raise ValueError("unconfirmed integer Syslog Raw tail; preserve the TEST evidence")
                if (
                    envelope.sequence > _MAX_COUNT
                    or confirmed_end + len(envelope.payload) > _MAX_SEGMENT
                    or len(envelope.payload) > _MAX_PAYLOAD
                ):
                    raise IntegerSyslogReceiptCapacityExceeded("integer Syslog TEST receipt or Raw budget exhausted")
                append_durable_raw(self._raw, confirmed_end=confirmed_end, payload=envelope.payload)
                self._index.execute(
                    "INSERT INTO integer_syslog_receipt VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        envelope.sequence, confirmed_end, len(envelope.payload), digest,
                        envelope.site_id, envelope.run_id, envelope.session_id, envelope.raw_stream_id,
                        envelope.source_ip, envelope.source_port, envelope.transport.value, envelope.received_ns,
                    ),
                )
            self._confirmed_sequence = envelope.sequence
            self._confirmed_end = confirmed_end + len(envelope.payload)
            return self._receipt(envelope, digest)

    def project(self, envelope: IntegerSyslogEnvelope, receipt: IntegerSyslogDurableReceipt) -> bool:
        """Project one already-confirmed Raw record into the isolated TEST Facts table."""
        if type(envelope) is not IntegerSyslogEnvelope or type(receipt) is not IntegerSyslogDurableReceipt:
            raise ValueError("integer Syslog Facts require typed envelope and durable receipt")
        digest = hashlib.sha256(envelope.payload).hexdigest()
        expected_receipt = self._receipt(envelope, digest)
        if receipt != expected_receipt:
            raise ValueError("integer Syslog Facts receipt does not match the admitted bytes")

        with self._lock:
            with self._transaction():
                row = self._index.execute(
                    "SELECT sequence, offset, size, digest, site_id, run_id, session_id, raw_stream_id, "
                    "source_ip, source_port, transport, received_ns "
                    "FROM integer_syslog_receipt WHERE sequence=?",
                    (envelope.sequence,),
                ).fetchone()
                if row is None or not self._matches(row, envelope, digest):
                    raise ValueError("integer Syslog Facts require a matching durable Raw receipt")
                prior = self._index.execute(
                    "SELECT raw_sha256, parser, version, fact_json FROM integer_syslog_fact WHERE sequence=?",
                    (envelope.sequence,),
                ).fetchone()
                if prior is not None:
                    if prior[:3] != (receipt.raw_sha256, SYSLOG_PARSER, _FACT_VERSION):
                        raise ValueError("immutable integer Syslog Facts projection conflict")
                    return False
                encoded = self._encode_fact(envelope, receipt)
                self._index.execute(
                    "INSERT INTO integer_syslog_fact VALUES (?, ?, ?, ?, ?)",
                    (envelope.sequence, receipt.raw_sha256, SYSLOG_PARSER, _FACT_VERSION, encoded),
                )
                return True

    @staticmethod
    def _encode_fact(envelope: IntegerSyslogEnvelope, receipt: IntegerSyslogDurableReceipt) -> str:
        fields = _payload_fields(envelope.payload)
        fact = {
            **fields,
            "site_id": envelope.site_id,
            "run_id": envelope.run_id,
            "session_id": envelope.session_id,
            "raw_stream_id": envelope.raw_stream_id,
            "sequence": envelope.sequence,
            "raw_sha256": receipt.raw_sha256,
            "raw_byte_length": receipt.raw_byte_length,
            "source_ip": envelope.source_ip,
            "source_port": envelope.source_port,
            "transport": envelope.transport.value,
            "received_ns": envelope.received_ns,
        }
        return json.dumps(fact, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def replay_facts(self) -> int:
        """Rebuild only missing Facts from the committed Raw receipt chain."""
        with self._lock:
            rows = self._index.execute(
                "SELECT sequence, offset, size, digest, site_id, run_id, session_id, raw_stream_id, "
                "source_ip, source_port, transport, received_ns "
                "FROM integer_syslog_receipt ORDER BY sequence LIMIT ?",
                (_MAX_COUNT + 1,),
            ).fetchall()
            if len(rows) > _MAX_COUNT:
                raise ValueError("integer Syslog TEST receipt count exceeds bound")
            projected = 0
            for row in rows:
                (
                    sequence, offset, size, digest, site_id, run_id, session_id,
                    raw_stream_id, source_ip, source_port, transport, received_ns,
                ) = row
                self._raw.seek(offset)
                payload = self._raw.read(size)
                if len(payload) != size or hashlib.sha256(payload).hexdigest() != digest:
                    raise ValueError("integer Syslog Facts replay Raw digest admission failed")
                envelope = IntegerSyslogEnvelope(
                    site_id, run_id, session_id, raw_stream_id, sequence, payload,
                    source_ip, source_port, IntegerSyslogTransport(transport), received_ns,
                )
                receipt = self._receipt(envelope, digest)
                projected += int(self.project(envelope, receipt))
            return projected

    def read_facts(self) -> tuple[dict[str, object], ...]:
        """Read the immutable isolated TEST Facts projection in sequence order."""
        with self._lock:
            rows = self._index.execute(
                "SELECT fact_json FROM integer_syslog_fact ORDER BY sequence LIMIT ?",
                (_MAX_COUNT + 1,),
            ).fetchall()
            if len(rows) > _MAX_COUNT:
                raise ValueError("integer Syslog TEST Facts count exceeds bound")
            facts: list[dict[str, object]] = []
            for (encoded,) in rows:
                value = json.loads(encoded)
                if type(value) is not dict:
                    raise ValueError("integer Syslog Facts row is not an object")
                facts.append(value)
            return tuple(facts)

    def read_verified_history(
        self, *, after_sequence: int, start_ns: int, end_ns: int, limit: int,
    ) -> dict[str, object]:
        """Page committed Facts by receipt cursor, independently of receive time."""
        if not 0 <= after_sequence <= 2**63 - 1 or not 0 <= start_ns < end_ns <= 2**63 - 1:
            raise ValueError("invalid Syslog History cursor or receive time interval")
        if not 1 <= limit <= 100:
            raise ValueError("invalid Syslog History page size")
        with self._lock:
            count = self._index.execute("SELECT COUNT(*) FROM integer_syslog_fact").fetchone()[0]
            if count != self._confirmed_sequence or self._index.execute(
                "SELECT 1 FROM integer_syslog_receipt r LEFT JOIN integer_syslog_fact f USING(sequence) "
                "WHERE f.sequence IS NULL OR f.raw_sha256 != r.digest OR f.parser != ? OR f.version != ? LIMIT 1",
                (SYSLOG_PARSER, _FACT_VERSION),
            ).fetchone():
                raise ValueError("incomplete or inconsistent committed Syslog Facts")
            rows = self._index.execute(
                "SELECT r.sequence, r.offset, r.size, r.digest, r.source_ip, r.source_port, "
                "r.transport, r.received_ns, f.fact_json FROM integer_syslog_receipt r "
                "JOIN integer_syslog_fact f USING(sequence) "
                "ORDER BY r.sequence LIMIT ?",
                (_MAX_COUNT + 1,),
            ).fetchall()
            if len(rows) != count or len(rows) > _MAX_COUNT:
                raise ValueError("Syslog History exceeds the committed receipt count")
            items: list[dict[str, object]] = []
            next_cursor = None
            for sequence, offset, size, digest, ip, port, transport, received_ns, fact in rows:
                self._raw.seek(offset)
                payload = self._raw.read(size)
                if len(payload) != size or hashlib.sha256(payload).hexdigest() != digest:
                    raise ValueError("Syslog History payload changed during read")
                envelope = IntegerSyslogEnvelope(
                    *self._identity, sequence, payload, ip, port, IntegerSyslogTransport(transport), received_ns,
                )
                if fact != self._encode_fact(envelope, self._receipt(envelope, digest)):
                    raise ValueError("Syslog History Facts differ from committed Raw")
                if sequence > after_sequence and start_ns <= received_ns < end_ns:
                    if len(items) < limit:
                        items.append(json.loads(fact))
                    elif next_cursor is None:
                        next_cursor = items[-1]["sequence"]
            return {"items": items, "next_after_sequence": next_cursor}

    def _matches(self, row: tuple, envelope: IntegerSyslogEnvelope, digest: str) -> bool:
        sequence, offset, size, stored_digest, *scope = row
        if (
            sequence != envelope.sequence
            or size != len(envelope.payload)
            or stored_digest != digest
            or tuple(scope) != (
                envelope.site_id, envelope.run_id, envelope.session_id, envelope.raw_stream_id,
                envelope.source_ip, envelope.source_port, envelope.transport.value, envelope.received_ns,
            )
        ):
            return False
        if offset < 0 or offset + size > self._size():
            raise ValueError("integer Syslog TEST receipt range is outside Raw")
        self._raw.seek(offset)
        return self._raw.read(size) == envelope.payload

    @staticmethod
    def _receipt(envelope: IntegerSyslogEnvelope, digest: str) -> IntegerSyslogDurableReceipt:
        return IntegerSyslogDurableReceipt(
            envelope.site_id, envelope.run_id, envelope.session_id, envelope.raw_stream_id,
            envelope.sequence, digest, len(envelope.payload),
        )
