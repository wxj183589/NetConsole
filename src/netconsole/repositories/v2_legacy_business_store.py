"""Isolated SQLite proof of a frozen business readback, never raw byte authority."""

from __future__ import annotations

import json
import math
import os
import sqlite3
import stat
import sys
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import islice
from pathlib import Path
from typing import Iterator

from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_identity_contract import StreamKey, _hash, _num
from netconsole.core.v2_legacy_business_contract import FROZEN_REPLAY_COMMIT, FROZEN_REPLAY_SCHEMA, FROZEN_SCHEMA_SHA256

FROZEN_PARSER_VERSION = f"netconsole.legacy-replay.v1@{FROZEN_REPLAY_COMMIT}"
_FILE = "v2-legacy-business.sqlite"
_DIRECTORY = "v2-b12-business"
_MAX_PAGES = 65_536
_PAGE_SIZE = 4096
_MAX_DB_BYTES = _MAX_PAGES * _PAGE_SIZE
_TCP_ATTACHMENT = "archived_syslog_tcp_application_payload"
_PERSISTED = tuple((name, kind) for name, kind in FROZEN_REPLAY_SCHEMA if kind.rstrip("?") != "BLOB")
_IDX = {name: i for i, (name, _) in enumerate(_PERSISTED)}
_SCOPE = (
    "CREATE TABLE pinned_scope(id INTEGER PRIMARY KEY CHECK(id=1), manifest TEXT NOT NULL,"
    " completed_sha256 TEXT) STRICT"
)
_ROWS = (
    "CREATE TABLE candidate("
    + ",".join(f"{name} {kind.rstrip('?')}" + ("" if kind.endswith("?") else " NOT NULL") for name, kind in _PERSISTED)
    + ",decoded_offset INTEGER NOT NULL,archive_line_length INTEGER NOT NULL,tcp_payload_length INTEGER,"
    " attachment_kind TEXT,mapped_metadata_sha256 TEXT NOT NULL,PRIMARY KEY(line_number)) STRICT, WITHOUT ROWID"
)
_INSERT = "INSERT INTO candidate VALUES(" + ",".join("?" for _ in range(len(_PERSISTED) + 5)) + ")"
_CLASSES = {str: "TEXT", int: "INTEGER", float: "REAL"}


class CandidateStoreConflict(ValueError):
    """The pinned TEST candidate must never be overwritten with competing data."""


def _wire(value) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


@dataclass(frozen=True, slots=True)
class CandidateScope:
    stream: StreamKey
    profile: str
    parser_version: str
    schema_sha256: str
    decoded_sha256: str
    decoded_length: int
    record_count: int
    prepared_sha256: str
    first_archive_ordinal: int

    def __post_init__(self):
        if (
            type(self.stream) is not StreamKey or self.profile not in {"legacy_quick_ping_jsonl", "legacy_syslog_tcp_jsonl"}
            or self.parser_version != FROZEN_PARSER_VERSION or self.schema_sha256 != FROZEN_SCHEMA_SHA256
        ):
            raise ValueError("explicit frozen candidate scope and schema required")
        _hash(self.decoded_sha256)
        _hash(self.prepared_sha256)
        for value in (self.decoded_length, self.record_count, self.first_archive_ordinal):
            _num(value)
        if self.decoded_length > 64 * 1024 * 1024 or self.record_count > 250_000:
            raise ValueError("frozen candidate scope exceeds segment bounds")


@dataclass(frozen=True, slots=True)
class StoredCandidateRow:
    fields: tuple
    decoded_offset: int
    archive_line_length: int
    tcp_payload_length: int | None
    attachment_kind: str | None
    mapped_metadata_sha256: str

    def wire_values(self, scope: CandidateScope) -> tuple:
        if type(self.fields) is not tuple or len(self.fields) != len(_PERSISTED):
            raise ValueError("all frozen non-BLOB fields required")
        for value, (label, kind) in zip(self.fields, _PERSISTED, strict=True):
            if value is None and kind.endswith("?"):
                continue
            actual = _CLASSES.get(type(value))
            if (
                actual is None or kind.rstrip("?") not in {actual, "ANY"}
                or (type(value) is float and not math.isfinite(value))
                or (type(value) is int and not -(1 << 63) <= value < (1 << 63))
                or (type(value) is str and (len(value) > 1_048_576 or len(value.encode("utf-8")) > 1_048_576))
            ):
                raise ValueError(f"invalid frozen candidate SQLite value in {label}")
        seq = self.fields[_IDX["line_number"]]
        if (
            not 1 <= seq <= scope.record_count
            or self.fields[_IDX["archive_ordinal"]] != scope.first_archive_ordinal + seq - 1
            or self.fields[_IDX["source_rank"]] != int(scope.profile == "legacy_syslog_tcp_jsonl")
        ):
            raise ValueError("candidate row outside pinned legacy coordinates")
        _hash(self.fields[_IDX["archive_line_sha256"]])
        _hash(self.mapped_metadata_sha256)
        _num(self.decoded_offset, 0)
        _num(self.archive_line_length)
        if self.archive_line_length > 1_048_576 or self.decoded_offset + self.archive_line_length > scope.decoded_length:
            raise ValueError("external archive row locator exceeds pin")
        wire_sha = self.fields[_IDX["wire_sha256"]]
        if self.tcp_payload_length is None:
            if self.attachment_kind is not None or wire_sha is not None:
                raise ValueError("inconsistent absent TCP attachment")
        else:
            _num(self.tcp_payload_length, 0)
            _hash(wire_sha)
            if (
                scope.profile != "legacy_syslog_tcp_jsonl" or self.attachment_kind != _TCP_ATTACHMENT
                or self.tcp_payload_length > 256 * 1024
            ):
                raise ValueError("invalid external TCP payload locator")
        return (
            *self.fields, self.decoded_offset, self.archive_line_length, self.tcp_payload_length,
            self.attachment_kind, self.mapped_metadata_sha256,
        )

    @classmethod
    def from_wire(cls, row: tuple):
        return cls(row[:-5], *row[-5:])


@dataclass(frozen=True, slots=True)
class CandidateCompletion:
    record_count: int
    stored_rows_sha256: str


@dataclass(frozen=True, slots=True)
class LegacyCandidateStore:
    root: Path
    scope: CandidateScope

    def _root(self) -> Path:
        if (
            sys.platform != "linux" or runtime_mode() is not RuntimeMode.TEST
            or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
            or type(self.scope) is not CandidateScope
        ):
            raise ValueError("requires explicit Linux TEST with production writes denied")
        base = safe_path(repository_workspace_root() / "test-data" / "NetConsole" / "_runs")
        active = os.environ.get("NETCONSOLE_DATA_ROOT")
        if not self.root.is_absolute() or not active or not Path(active).is_absolute():
            raise ValueError("explicit absolute isolated TEST paths required")
        root, active_root = safe_path(self.root), safe_path(Path(active))
        if (
            not root.is_relative_to(base) or len(root.relative_to(base).parts) != 3 or root.name != _DIRECTORY
            or root.is_relative_to(active_root) or active_root.is_relative_to(root)
        ):
            raise ValueError("expected isolated TEST run v2-b12-business outside the active DataRoot")
        return root

    def create(self) -> None:
        root = self._root()
        root.mkdir(mode=0o700, exist_ok=False)
        path = root / _FILE
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db:
            db.execute(f"PRAGMA page_size={_PAGE_SIZE}")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            db.execute(_SCOPE)
            db.execute(_ROWS)
            db.execute("INSERT INTO pinned_scope VALUES(1,?,NULL)", (_wire(asdict(self.scope)).decode("ascii"),))
            db.commit()

    @contextmanager
    def _db(self, *, write: bool = False) -> Iterator[tuple[sqlite3.Connection, str | None]]:
        root = self._root()
        directory = root.stat()
        if directory.st_uid != os.geteuid() or stat.S_IMODE(directory.st_mode) != 0o700:
            raise ValueError("candidate directory must be owner-private")
        path = safe_path(root / _FILE)
        info = path.stat()
        if (
            not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600 or not 0 < info.st_size <= _MAX_DB_BYTES
            or any(os.path.lexists(str(path) + ext) for ext in ("-wal", "-shm"))
        ):
            raise ValueError("expected private bounded TEST database without WAL family")
        journal = safe_path(Path(str(path) + "-journal"))
        if journal.exists():
            journal_info = journal.stat()
            if (
                not stat.S_ISREG(journal_info.st_mode) or journal_info.st_uid != os.geteuid()
                or journal_info.st_nlink != 1 or stat.S_IMODE(journal_info.st_mode) & 0o077
            ):
                raise ValueError("candidate rollback journal is not private")
        mode = "rw" if write else "ro"
        with closing(sqlite3.connect(path.as_uri() + f"?mode={mode}", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if not write:
                db.execute("PRAGMA query_only=ON")
            if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise ValueError("candidate requires DELETE rollback journal mode")
            if db.execute("PRAGMA page_size").fetchone() != (_PAGE_SIZE,):
                raise CandidateStoreConflict("candidate page size changed")
            if write:
                db.execute("PRAGMA synchronous=FULL")
                db.execute(f"PRAGMA max_page_count={_MAX_PAGES}")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if {r[0] for r in db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL")} != {_SCOPE, _ROWS}:
                raise CandidateStoreConflict("candidate Schema pin disagrees")
            row = db.execute("SELECT id,manifest,completed_sha256 FROM pinned_scope LIMIT 2").fetchall()
            if len(row) != 1 or row[0][:2] != (1, _wire(asdict(self.scope)).decode("ascii")):
                raise CandidateStoreConflict("candidate source, parser or schema pin disagrees")
            complete = row[0][2]
            if complete is not None:
                _hash(complete)
            yield db, complete
            if write:
                db.commit()

    def stage(self, records) -> int:
        rows = [record.wire_values(self.scope) for record in islice(records, 257)]
        if not 1 <= len(rows) <= 256:
            raise ValueError("TEST candidate chunk requires 1..256 records")
        added = 0
        with self._db(write=True) as (db, complete):
            for row in rows:
                prior = db.execute("SELECT * FROM candidate WHERE line_number=?", (row[_IDX["line_number"]],)).fetchone()
                if prior is None and complete is None:
                    db.execute(_INSERT, row)
                    added += 1
                elif prior is None or _wire(prior) != _wire(row):
                    raise CandidateStoreConflict("same candidate coordinate, different result")
        return added

    def _digest(self, scope: CandidateScope, db: sqlite3.Connection, expected=None) -> str:
        digest = sha256(b"netconsole:v2:persisted-legacy-candidate:v1\0" + _wire(asdict(scope)))
        count, offset = 0, 0
        actual = db.execute("SELECT * FROM candidate ORDER BY line_number")
        for row in actual:
            record = StoredCandidateRow.from_wire(row)
            record.wire_values(scope)
            count += 1
            if row[_IDX["line_number"]] != count or record.decoded_offset != offset:
                raise CandidateStoreConflict("candidate coordinates or external offsets are incomplete")
            offset += record.archive_line_length
            wire = _wire(row)
            if expected is not None:
                wanted = next(expected, None)
                if wanted is None or _wire(wanted.wire_values(scope)) != wire:
                    raise CandidateStoreConflict("SQLite candidate readback differs from computed values")
            digest.update(len(wire).to_bytes(8, "big") + wire)
        if (
            count != scope.record_count or offset != scope.decoded_length
            or (expected is not None and next(expected, None) is not None)
        ):
            raise CandidateStoreConflict("candidate record count or extents disagree")
        return digest.hexdigest()

    def complete(self, expected) -> CandidateCompletion:
        with self._db(write=True) as (db, prior):
            digest = self._digest(self.scope, db, iter(expected))
            if prior is None:
                db.execute("UPDATE pinned_scope SET completed_sha256=? WHERE id=1", (digest,))
            elif prior != digest:
                raise CandidateStoreConflict("completed SQLite candidate fingerprint differs")
            return CandidateCompletion(self.scope.record_count, digest)

    def rows(self) -> Iterator[StoredCandidateRow]:
        with self._db() as (db, complete):
            if complete is None:
                raise CandidateStoreConflict("candidate stage has not completed")
            if self._digest(self.scope, db) != complete:
                raise CandidateStoreConflict("completed SQLite candidate fingerprint differs")
            for row in db.execute("SELECT * FROM candidate ORDER BY line_number"):
                yield StoredCandidateRow.from_wire(row)
