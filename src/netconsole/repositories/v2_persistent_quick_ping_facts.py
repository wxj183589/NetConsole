"""Opt-in formal Quick Ping History projection under independently pinned stores."""

from contextlib import closing
from dataclasses import dataclass
import re
import sqlite3

from netconsole.repositories.v2_integer_foundation import _verify_formal_quick_ping_schema
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_quick_ping_admission import _admission_transaction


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
            _verify_formal_quick_ping_schema(db, "history")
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


@dataclass(frozen=True, slots=True)
class PublishedQuickPingFact:
    """One previously published History probe, not a new Raw verification."""

    probe_sequence: int
    received_at: str
    outcome: str
    rtt_ms: float | None
    receipt_sha256: str


def _read_published_facts(site, admitted, target, launch_id: str) -> tuple[PublishedQuickPingFact, ...]:
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_quick_ping_schema(db, "history")
        rows = db.execute(_SELECT, (admitted.session_id,)).fetchall()
    if len(rows) != 3:
        raise ValueError("completed Quick Ping History has incomplete probe facts")
    scope = (admitted.site_id, admitted.task_id, target.source_id, target.generation_id,
             target.device_id, target.address_id, target.role)
    results = []
    receipts = set()
    runs = set()
    for i, row in enumerate(rows):
        stamp, outcome, rtt, digest, run_digest, launch = row[9:]
        if (
            row[:2] != (admitted.session_id, i) or row[2:9] != scope or launch != launch_id
            or re.fullmatch("[a-f0-9]{64}", digest) is None or re.fullmatch("[a-f0-9]{64}", run_digest) is None
            or (outcome == "REPLY" and (rtt is None or not 0 <= rtt <= 60_000))
            or (outcome == "NO_REPLY" and rtt is not None) or outcome not in {"REPLY", "NO_REPLY"}
        ):
            raise ValueError("published Quick Ping History facts differ from approved scope")
        runs.add(run_digest)
        receipts.add(digest)
        results.append(PublishedQuickPingFact(i, stamp, outcome, rtt, digest))
    if len(receipts) != 3 or len(runs) != 1:
        raise ValueError("published Quick Ping History receipt provenance is inconsistent")
    return tuple(results)


def _mark_quick_ping_complete(site, task_id: int) -> None:
    # Last commit only. Once History has committed, interrupted terminal
    # publication is retried only after exact persisted Facts equality.
    with _admission_transaction(site) as db:
        if db.execute(
            "UPDATE tasks SET state='COMPLETED' WHERE task_id=? AND state='DISPATCH_CLAIMED'", (task_id,),
        ).rowcount != 1:
            raise ValueError("Quick Ping terminal state changed")
