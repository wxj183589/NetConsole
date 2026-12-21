"""Exact local native Heartbeat bytes and closed integer TEST receipts; no History publication."""

from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import sqlite3
import stat

from netconsole.core.ping.fping_v5_models import validate_timed_parser_inputs
from netconsole.core.ping.fping_v5_parser import parse_fping_v5_json_line
from netconsole.core.test_storage import safe_path
from netconsole.repositories.v2_integer_heartbeat_test import (
    HEARTBEAT_TEST_LOOPBACK, HeartbeatClaim, IntegerHeartbeatTestScope, require_heartbeat_test_claim,
)
from netconsole.storage.v2_syslog_test_segment import _require_test, append_durable_raw

_INDEX = "heartbeat-receipts.sqlite3"
_RAW = "capture.raw"
_LIMIT = 128
_MAX_BYTES = 256 * 1024
_MAX_RECORD = 64 * 1024
_TIMEOUT = 1000
_METADATA = """CREATE TABLE segment (
    id INTEGER PRIMARY KEY CHECK(id=1), scope TEXT NOT NULL,
    sealed_count INTEGER CHECK(sealed_count BETWEEN 1 AND 128)
) STRICT;"""
_RECORDS = """CREATE TABLE receipt (
    sequence INTEGER PRIMARY KEY CHECK(sequence BETWEEN 1 AND 128),
    offset INTEGER NOT NULL CHECK(offset >= 0), size INTEGER NOT NULL CHECK(size BETWEEN 1 AND 65536),
    digest TEXT NOT NULL CHECK(length(digest)=64), host_read_time TEXT NOT NULL,
    timeout_ms INTEGER NOT NULL CHECK(timeout_ms=1000)
) STRICT;"""
_TIMING_FIELDS = ("planned_ns", "send_started_ns", "send_returned_ns", "deadline_ns", "event_ns", "skipped_slots")
_TIMING = frozenset(_TIMING_FIELDS)


@dataclass(frozen=True, slots=True)
class IntegerHeartbeatReceipt:
    sequence: int
    offset: int
    size: int
    sha256: str
    host_read_time: str
    timeout_ms: int


@dataclass(frozen=True, slots=True)
class IntegerHeartbeatReplay:
    scope: IntegerHeartbeatTestScope
    raw: bytes
    receipts: tuple[IntegerHeartbeatReceipt, ...]


def _path(site, scope) -> Path:
    base = site.directory / "raw" / "heartbeat"
    result = base / f"task-{scope.task_id}-session-{scope.session_id}"
    if safe_path(result) != result:
        raise PermissionError("Heartbeat Raw scope must be canonical")
    return result


def _scope_bytes(scope) -> str:
    return json.dumps(astuple(scope), separators=(",", ":"), ensure_ascii=True)


def _check_regular(handle) -> int:
    info = os.fstat(handle.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_BYTES:
        raise ValueError("Heartbeat Raw is outside its owned file budget")
    return info.st_size


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate native Heartbeat JSON fields")
    return values


def _probe_record(payload: bytes) -> tuple | None:
    try:
        body = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        return None  # Transport noise remains Raw-only.
    if type(body) is not dict or not ({"resp", "timeout"} & body.keys()):
        return None
    if len(body) != 1:
        raise ValueError("ambiguous native Heartbeat record")
    kind, probe = next(iter(body.items()))
    if (
        type(probe) is not dict or probe.get("host") != HEARTBEAT_TEST_LOOPBACK
        or type(probe.get("seq")) is not int or not 0 <= probe["seq"] <= 2
        or type(probe.get("probe_timing")) is not dict or probe["probe_timing"].keys() != _TIMING
        or any(type(v) is not int or not 0 <= v < 2**63 for v in probe["probe_timing"].values())
        or any(probe["probe_timing"][key] <= 0 for key in _TIMING - {"skipped_slots"})
        or probe["probe_timing"]["deadline_ns"] - probe["probe_timing"]["send_started_ns"] != _TIMEOUT * 1_000_000
    ):
        raise ValueError("native Heartbeat timing or loopback identity is invalid")
    if kind == "resp":
        rtt = probe.get("rtt")
        if type(rtt) not in (int, float) or not 0 <= rtt <= _TIMEOUT or not isfinite(rtt):
            raise ValueError("native Heartbeat reply RTT is invalid")
    return (probe["seq"], kind, tuple(probe["probe_timing"][key] for key in _TIMING_FIELDS))


def _probe_sequence(payload: bytes) -> int | None:
    record = _probe_record(payload)
    return record[0] if record else None


def project_integer_heartbeat_test_facts(replay: IntegerHeartbeatReplay) -> tuple[tuple, ...]:
    if type(replay) is not IntegerHeartbeatReplay:
        raise ValueError("Heartbeat projection requires a closed integer replay")
    facts = []
    for receipt in replay.receipts:
        payload = replay.raw[receipt.offset:receipt.offset + receipt.size]
        record = _probe_record(payload)
        if record is None:
            continue
        sequence, kind, timing = record
        sample = parse_fping_v5_json_line(payload.decode("utf-8"), receipt.host_read_time, receipt.timeout_ms)
        reply = kind == "resp"
        if (
            sample is None or sample.target != HEARTBEAT_TEST_LOOPBACK or sample.seq != sequence
            or sample.ok is not reply or sample.ts != receipt.host_read_time or sample.timeout_ms != receipt.timeout_ms
        ):
            raise ValueError("Heartbeat production parser disagrees with the verified native record")
        facts.append((
            receipt.sequence, receipt.sha256, receipt.host_read_time, sequence,
            "REPLY" if reply else "TIMEOUT", sample.rtt_ms, receipt.timeout_ms, *timing,
        ))
    if sorted(row[3] for row in facts) != [0, 1, 2]:
        raise ValueError("Heartbeat History projection requires complete native evidence")
    return tuple(facts)


class IntegerHeartbeatTestWriter:
    def __init__(self, raw, index):
        self._raw, self._index = raw, index
        self._count = self._end = 0
        self._probes: set[int] = set()
        self._sealed = False

    def persist(self, data: bytes, stamp: str, timeout_ms: int) -> None:
        validate_timed_parser_inputs(stamp, timeout_ms)
        if (
            self._sealed or self._count >= _LIMIT or type(data) is not bytes
            or not 1 <= len(data) <= _MAX_RECORD or timeout_ms != _TIMEOUT
            or self._end + len(data) > _MAX_BYTES or _check_regular(self._raw) != self._end
        ):
            raise ValueError("Heartbeat Raw receipt bounds or extent mismatch")
        append_durable_raw(self._raw, confirmed_end=self._end, payload=data)
        self._index.execute("INSERT INTO receipt VALUES (?,?,?,?,?,?)", (
            self._count + 1, self._end, len(data), sha256(data).hexdigest(), stamp, timeout_ms,
        ))
        self._count += 1
        self._end += len(data)
        # Report invalid/wrong native proof only after the exact output is retained.
        sequence = _probe_sequence(data)
        if sequence is not None:
            if sequence in self._probes:
                raise ValueError("duplicate native Heartbeat probe within one run")
            self._probes.add(sequence)

    def seal(self) -> None:
        if self._sealed or self._probes != {0, 1, 2} or _check_regular(self._raw) != self._end:
            raise ValueError("Heartbeat has no complete bounded native sequence")
        if self._index.execute("UPDATE segment SET sealed_count=? WHERE id=1 AND sealed_count IS NULL", (
            self._count,
        )).rowcount != 1:
            raise ValueError("Heartbeat Raw was already sealed")
        self._sealed = True


@contextmanager
def open_integer_heartbeat_test_raw(site, scope):
    _require_test()
    require_heartbeat_test_claim(site, scope, HeartbeatClaim.RUNNING)
    directory = _path(site, scope)
    directory.parent.mkdir(exist_ok=True)
    directory.mkdir()
    index_path = directory / _INDEX
    with (directory / _RAW).open("x+b", buffering=0) as raw:
        with index_path.open("xb"):
            pass
        with closing(sqlite3.connect(f"{index_path.as_uri()}?mode=rw", uri=True, isolation_level=None)) as db:
            if db.execute("PRAGMA journal_mode=WAL").fetchone() != ("wal",):
                raise OSError("Heartbeat receipt WAL unavailable")
            db.execute("PRAGMA synchronous=FULL")
            db.executescript(_METADATA + _RECORDS)
            db.execute("INSERT INTO segment VALUES (1,?,NULL)", (_scope_bytes(scope),))
            try:
                yield IntegerHeartbeatTestWriter(raw, db)
            finally:
                if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() != (0, 0, 0):
                    raise OSError("Heartbeat receipt checkpoint was not confirmed")


def _read_closed(site, scope, state) -> IntegerHeartbeatReplay:
    _require_test()
    require_heartbeat_test_claim(site, scope, state)
    directory = _path(site, scope)
    index = directory / _INDEX
    if safe_path(index) != index or any(index.with_name(index.name + tail).exists() for tail in ("-wal", "-shm", "-journal")):
        raise ValueError("Heartbeat index is not a closed checkpoint")
    raw_path = directory / _RAW
    if safe_path(raw_path) != raw_path:
        raise ValueError("Heartbeat Raw path is not canonical")
    with raw_path.open("rb") as file, closing(sqlite3.connect(f"{index.as_uri()}?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        size = _check_regular(file)
        raw = file.read(_MAX_BYTES + 1)
        if len(raw) != size:
            raise ValueError("Heartbeat Raw changed during closed verification")
        meta = db.execute("SELECT scope,sealed_count FROM segment WHERE id=1").fetchone()
        records = db.execute("SELECT sequence,offset,size,digest,host_read_time,timeout_ms FROM receipt ORDER BY sequence LIMIT ?", (
            _LIMIT + 1,
        )).fetchall()
    if meta != (_scope_bytes(scope), len(records)) or not 1 <= len(records) <= _LIMIT:
        raise ValueError("Heartbeat receipt seal or integer scope mismatch")
    receipts, probes, end = [], [], 0
    for ordinal, record in enumerate(records, 1):
        item = IntegerHeartbeatReceipt(*record)
        validate_timed_parser_inputs(item.host_read_time, item.timeout_ms)
        body = raw[end:end + item.size]
        if (
            item.sequence != ordinal or item.offset != end or not 1 <= item.size <= _MAX_RECORD
            or len(body) != item.size or sha256(body).hexdigest() != item.sha256 or item.timeout_ms != _TIMEOUT
        ):
            raise ValueError("Heartbeat receipt extent, clock or Raw digest mismatch")
        sequence = _probe_sequence(body)
        if sequence is not None:
            probes.append(sequence)
        receipts.append(item)
        end += item.size
    if end != len(raw) or sorted(probes) != [0, 1, 2]:
        raise ValueError("Heartbeat Raw contains an unconfirmed tail or incomplete probes")
    return IntegerHeartbeatReplay(scope, raw, tuple(receipts))


def verify_heartbeat_test_running_raw(site, scope) -> IntegerHeartbeatReplay:
    return _read_closed(site, scope, HeartbeatClaim.RUNNING)


def read_integer_heartbeat_test_raw(site, scope) -> IntegerHeartbeatReplay:
    return _read_closed(site, scope, HeartbeatClaim.COMPLETED)
