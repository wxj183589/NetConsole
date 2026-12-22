"""Opt-in formal Quick Ping History projection under independently pinned stores."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import re
import sqlite3

from netconsole.repositories.v2_integer_foundation import _verify_formal_quick_ping_schema
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_quick_ping_admission import (
    AdmittedQuickPing, ClaimedQuickPingDispatch, QuickPingAdmission, _admission_transaction, _exact_task_state, _require_task_site,
)


_SELECT = "SELECT * FROM quick_ping_facts WHERE session_id=? ORDER BY probe_sequence"
_SQL_FIELDS = "INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


def _facts_content_sha256(rows: tuple[tuple, ...]) -> str:
    # Row/schema order is fixed. Normalize the SQLite-equivalent signed zero
    # so an RTT of -0.0 and SQLite's readback 0.0 have one representation.
    canonical = tuple((*row[:11], 0.0 if row[11] == 0.0 else row[11], *row[12:]) for row in rows)
    data = json.dumps(canonical, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return sha256(data).hexdigest()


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


def _read_published_facts(
    site, admitted, target, launch_id: str, *, expected_facts_sha256: str | None = None,
) -> tuple[PublishedQuickPingFact, ...]:
    with closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_quick_ping_schema(db, "history")
        rows = tuple(db.execute(_SELECT, (admitted.session_id,)).fetchall())
    if len(rows) != 3:
        raise ValueError("completed Quick Ping History has incomplete probe facts")
    scope = (admitted.site_id, admitted.task_id, target.source_id, target.generation_id,
             target.device_id, target.address_id, target.role)
    results = []
    receipts = set()
    runs = set()
    for i, row in enumerate(rows):
        stamp, outcome, rtt, digest, run_digest, launch = row[9:]
        if type(stamp) is not str or len(stamp) > 40:
            raise ValueError("published Quick Ping History has invalid receive time")
        received = datetime.fromisoformat(stamp)
        if received.utcoffset() is None or received.isoformat(timespec="milliseconds") != stamp:
            raise ValueError("published Quick Ping History has invalid receive time")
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
    if expected_facts_sha256 is not None and _facts_content_sha256(rows) != expected_facts_sha256:
        raise ValueError("published Quick Ping History differs from independently approved Facts digest")
    return tuple(results)


def read_stopped_copy_quick_ping_facts(
    site, *, task_id: int, session_id: int, prior_launch_id: str,
) -> tuple[QuickPingAdmission, tuple[PublishedQuickPingFact, ...]]:
    """Match copied Tasks and committed History; the caller holds the approved byte manifest.

    This is not a source-run approval or a fresh Raw verification. It must not
    resolve the original site, consult mutable Static, or enable a collector.
    """
    if not site.active():
        raise PermissionError("stopped-copy lease ended")
    if type(prior_launch_id) is not str or re.fullmatch("[a-f0-9]{32}", prior_launch_id) is None:
        raise ValueError("invalid copied Quick Ping launch identity")
    with closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_quick_ping_schema(db, "tasks")
        rows = db.execute(
            """SELECT t.state,a.admission_id,s.source_id,s.generation_id,a.device_id,a.address_id,a.role
               FROM quick_ping_admissions AS a JOIN sessions AS s USING(session_id)
               JOIN tasks AS t USING(task_id) WHERE t.task_id=? AND s.session_id=? LIMIT 2""",
            (task_id, session_id),
        ).fetchall()
    if len(rows) != 1 or rows[0][0] != "COMPLETED":
        raise PermissionError("exact completed copied Quick Ping task is required")
    target = QuickPingAdmission(site.site_id, *rows[0][1:])
    admitted = AdmittedQuickPing(site.site_id, target.admission_id, task_id, session_id)
    probes = _read_published_facts(site, admitted, target, prior_launch_id)
    if not site.active():
        raise PermissionError("stopped-copy lease ended")
    return target, probes


def _mark_quick_ping_complete(site, claim: ClaimedQuickPingDispatch) -> None:
    # Last commit only. Recheck the complete durable scope in the same write
    # transaction; the earlier Raw check cannot authorize a changed task.
    admitted, request = claim.admitted, claim.approved_target
    _require_task_site(site, request, admitted)
    with _admission_transaction(site) as db:
        if _exact_task_state(db, request, admitted) != "DISPATCH_CLAIMED" or db.execute(
            "UPDATE tasks SET state='COMPLETED' WHERE task_id=? AND state='DISPATCH_CLAIMED'", (admitted.task_id,),
        ).rowcount != 1:
            raise ValueError("Quick Ping terminal state or scope changed")
