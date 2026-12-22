"""Only exact opt-in V2 History metadata indexes; explicit stopped maintenance."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
import sqlite3

from netconsole.core.v2_history_index_scope import history_epoch_millis
from netconsole.repositories.v2_integer_foundation import (
    _HISTORY_RECEIVED_MS, _SCHEMA_VERSION, _verify_formal_heartbeat_schema, _verify_formal_quick_ping_schema,
    _verify_formal_syslog_schema,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_history_index import _KINDS

# Canonical V2 History tables only. Stream by their known stable integer keys;
# never infer an old schema, silently discard an unknown table, or fetchall
# high-frequency rows.
_ORDER = {
    "site_meta": "site_id,domain,version",
    "sqlite_sequence": "name,seq",
    "device_events": "event_id",
    "quick_ping_test_samples_v1": "session_id,receipt_sequence",
    "quick_ping_facts": "session_id,probe_sequence",
    "heartbeat_facts": "run_id,sequence",
    "syslog_facts": "session_id,raw_stream_id,sequence",
}
# Syslog copy pages order by an integer nanosecond key, not the generic
# offset-aware metadata reader's received_at expression.  Keep that reader's
# allowed kinds separate; this is only a stopped, independently backed-up
# maintenance capability (never part of default collection provisioning).
_SYSLOG_HISTORY_RANGE_DDL = (
    "CREATE INDEX syslog_facts_mapped_history_range ON syslog_facts("
    "device_id,address_id,received_ns,session_id,raw_stream_id,sequence) WHERE mapping_state='MAPPED'"
)
_MAINTENANCE_KINDS = {
    **{kind: value[:3] for kind, value in _KINDS.items()},
    "SYSLOG": ("syslog_facts", "syslog_facts_mapped_history_range", _SYSLOG_HISTORY_RANGE_DDL),
}
_INDEXES = {value[1]: (value[0], value[2]) for value in _MAINTENANCE_KINDS.values()}


@dataclass(frozen=True, slots=True)
class HistoryLogicalSnapshot:
    digest: str
    row_counts: tuple[tuple[str, int], ...]
    user_version: int


@dataclass(frozen=True, slots=True)
class HistoryIndexUpgradeResult:
    created: tuple[str, ...]
    logical: HistoryLogicalSnapshot
    schema_version_before: int
    schema_version_after: int


def _encode(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"


def _selected_tables(kinds):
    if (type(kinds) is not tuple or not kinds
            or any(type(kind) is not str or kind not in _MAINTENANCE_KINDS for kind in kinds)
            or kinds != tuple(sorted(set(kinds)))):
        raise ValueError("explicit canonical V2 History index capabilities required")
    return {_MAINTENANCE_KINDS[kind][0] for kind in kinds}


def _index_state(db):
    existing = set()
    for name, (table, ddl) in _INDEXES.items():
        row = db.execute("SELECT type,tbl_name,sql FROM sqlite_schema WHERE name=?", (name,)).fetchone()
        if row is not None:
            if row[:2] != ("index", table) or " ".join((row[2] or "").split()) != " ".join(ddl.split()):
                raise ValueError("existing History metadata index differs; never replace it automatically")
            existing.add(name)
    return existing


def _snapshot(db, site_id, kinds):
    selected = _selected_tables(kinds)
    if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [(site_id, "history", _SCHEMA_VERSION)]:
        raise ValueError("History maintenance site/domain/schema differs from approval")
    if "quick_ping_facts" in selected:
        _verify_formal_quick_ping_schema(db, "history")
    if "heartbeat_facts" in selected:
        _verify_formal_heartbeat_schema(db)
    if "syslog_facts" in selected:
        _verify_formal_syslog_schema(db, "history")
    _index_state(db)
    schema = tuple(row for row in db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name,tbl_name",
    ) if row[1] not in _INDEXES)
    tables = {name for kind, name, _, _ in schema if kind == "table"}
    if not selected <= tables or tables - _ORDER.keys() or any(kind not in {"table", "index"} for kind, *_ in schema):
        raise ValueError("unknown or incomplete formal V2 History schema; maintenance refused")
    # Exclude only the precisely verified optional indexes. All other
    # schema, user_version, row contents and ID allocation records must match.
    version = db.execute("PRAGMA user_version").fetchone()[0]
    digest = sha256(_encode((version, schema)))
    counts = []
    for table in sorted(tables):
        digest.update(_encode(table))
        expression = f",{_HISTORY_RECEIVED_MS}" if table in selected and table != "syslog_facts" else ""
        count = 0
        with closing(db.execute(f"SELECT *{expression} FROM {table} ORDER BY {_ORDER[table]}")) as rows:
            for row in rows:
                if expression:
                    if type(row[-1]) is not int or history_epoch_millis(row[9]) != row[-1]:
                        raise ValueError("History timestamp lacks an exact supported metadata index key")
                    row = row[:-1]
                if table == "syslog_facts" and table in selected and (type(row[8]) is not int or row[8] < 0):
                    raise ValueError("Syslog timestamp lacks an exact integer receive key")
                digest.update(_encode(row))
                count += 1
        counts.append((table, count))
    return HistoryLogicalSnapshot(digest.hexdigest(), tuple(counts), version)


def _integrity(db):
    if db.execute("PRAGMA integrity_check(1)").fetchall() != [("ok",)]:
        raise ValueError("History maintenance integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("History maintenance foreign-key check failed")


def read_history_logical_snapshot(site, kinds):
    """Verified backup/readback content, not a write authority."""
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _integrity(db)
        return _snapshot(db, site.site_id, kinds)


def _upgrade_history_indexes(site, history, kinds, *, backup, require_original_backup_bytes):
    """Called exclusively beneath operator-approved stopped native pins.

    Rollback-format database only. All validation before the first fixed DDL
    and again before COMMIT; cold verification after COMMIT. A failed cold
    verification is unconfirmed, not an automatic rollback or restore.
    """
    _selected_tables(kinds)
    if type(backup) is not HistoryLogicalSnapshot or not callable(require_original_backup_bytes):
        raise ValueError("independently verified History backup required")
    if not site.active() or history != site.directory / "history.sqlite3":
        raise PermissionError("History index upgrade is outside held site")
    _no_live_journals(history)
    desired = {_MAINTENANCE_KINDS[kind][1] for kind in kinds}
    with closing(sqlite3.connect(history.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",) or db.execute("PRAGMA synchronous").fetchone() != (2,):
            raise ValueError("History index maintenance requires FULL rollback-format SQLite")
        db.execute("BEGIN IMMEDIATE")
        try:
            _integrity(db)
            before = _snapshot(db, site.site_id, kinds)
            if before != backup:
                raise ValueError("current History contents differ from independently verified backup")
            schema_before = db.execute("PRAGMA schema_version").fetchone()[0]
            existing = _index_state(db)
            missing = tuple(sorted(desired - existing))
            if missing:
                # Physical bytes must match the stopped-source copy before any
                # first DDL. On an exact-index repeat the verified logical data,
                # not changed page layout, is the invariant; no writes needed.
                if require_original_backup_bytes() is not True:
                    raise ValueError("current History bytes differ from the stopped-source backup")
                for name in missing:
                    db.execute(_INDEXES[name][1])
                if _snapshot(db, site.site_id, kinds) != before:
                    raise ValueError("History logical data changed during index maintenance")
                _integrity(db)
            if _index_state(db) != existing | set(missing):
                raise ValueError("History index capabilities differ from approved changes")
            schema_after = db.execute("PRAGMA schema_version").fetchone()[0]
            if schema_after - schema_before != len(missing):
                raise ValueError("unexpected History schema generation change")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    _no_live_journals(history)
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _integrity(db)
        if (_snapshot(db, site.site_id, kinds) != before
                or _index_state(db) != existing | set(missing)
                or db.execute("PRAGMA schema_version").fetchone()[0] != schema_after):
            raise RuntimeError("History index maintenance cold verification unconfirmed; preserve backup")
    return HistoryIndexUpgradeResult(missing, before, schema_before, schema_after)
