"""Opt-in formal Quick Ping History projection under independently pinned stores."""

from contextlib import closing
import re
import sqlite3

from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_quick_ping_admission import _admission_transaction

_SAMPLE_DDL = """CREATE TABLE quick_ping_facts (
    session_id INTEGER NOT NULL CHECK(session_id > 0),
    probe_sequence INTEGER NOT NULL CHECK(probe_sequence BETWEEN 0 AND 2),
    site_id INTEGER NOT NULL CHECK(site_id > 0),
    task_id INTEGER NOT NULL CHECK(task_id > 0),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY','BACKUP')),
    received_at TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('REPLY','NO_REPLY')),
    rtt_ms REAL,
    receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256) = 64),
    run_sha256 TEXT NOT NULL CHECK(length(run_sha256) = 64),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32),
    CHECK((outcome='REPLY' AND rtt_ms IS NOT NULL AND rtt_ms BETWEEN 0 AND 60000)
       OR (outcome='NO_REPLY' AND rtt_ms IS NULL)),
    PRIMARY KEY(session_id, probe_sequence)
) STRICT, WITHOUT ROWID"""
_SELECT = "SELECT * FROM quick_ping_facts WHERE session_id=? ORDER BY probe_sequence"
_SQL_FIELDS = "INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


def _publish_verified_facts(site, history, session_id: int, rows: tuple[tuple, ...]) -> None:
    _no_live_journals(history)
    with closing(sqlite3.connect(history.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
            raise ValueError("Quick Ping Facts requires rollback-format History")
        db.execute("BEGIN IMMEDIATE")
        try:
            if db.execute("SELECT site_id,domain,version FROM site_meta LIMIT 2").fetchall() != [
                (site.site_id, "history", 3),
            ]:
                raise ValueError("Quick Ping Facts History identity mismatch")
            schema = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='quick_ping_facts'").fetchone()
            if schema is None or re.sub(r"\s+", " ", schema[0]) != re.sub(r"\s+", " ", _SAMPLE_DDL):
                raise ValueError("Quick Ping Facts History not independently provisioned")
            if db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name='quick_ping_facts'",
            ).fetchone():
                raise ValueError("Quick Ping Facts cannot execute History triggers")
            saved = tuple(db.execute(_SELECT, (session_id,)).fetchall())
            if saved and saved != rows:
                raise ValueError("Quick Ping History already has conflicting session facts")
            if not saved:
                db.executemany(_SQL_FIELDS, rows)
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    with closing(site._open("history")) as db:
        if tuple(db.execute(_SELECT, (session_id,)).fetchall()) != rows:
            raise ValueError("Quick Ping Facts cold History readback did not verify")


def _mark_quick_ping_complete(site, task_id: int) -> None:
    # Last commit only. Once History has committed, interrupted terminal
    # publication is retried only after exact persisted Facts equality.
    with _admission_transaction(site) as db:
        if db.execute(
            "UPDATE tasks SET state='COMPLETED' WHERE task_id=? AND state='DISPATCH_CLAIMED'", (task_id,),
        ).rowcount != 1:
            raise ValueError("Quick Ping terminal state changed")
