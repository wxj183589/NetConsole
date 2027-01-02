"""Opt-in formal Quick Ping History projection under independently pinned stores."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
import re
import sqlite3
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _verify_formal_quick_ping_schema, _verify_exact_table, _QUICK_PING_COMPLETION_EVIDENCE_DDL,
)
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_quick_ping_admission import (
    AdmittedQuickPing, ClaimedQuickPingDispatch, QuickPingAdmission, _exact_task_state, _require_task_site,
)


_SELECT = "SELECT * FROM quick_ping_facts WHERE session_id=? ORDER BY probe_sequence"
_SQL_FIELDS = "INSERT INTO quick_ping_facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


def _facts_content_sha256(rows: tuple[tuple, ...]) -> str:
    # Row/schema order is fixed. Normalize the SQLite-equivalent signed zero
    # so an RTT of -0.0 and SQLite's readback 0.0 have one representation.
    canonical = tuple((*row[:11], 0.0 if row[11] == 0.0 else row[11], *row[12:]) for row in rows)
    data = json.dumps(canonical, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return sha256(data).hexdigest()


def _has_completion_evidence(db):
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='quick_ping_completion_evidence'").fetchone() is None:
        return False
    _verify_exact_table(db, "quick_ping_completion_evidence", _QUICK_PING_COMPLETION_EVIDENCE_DDL,
                        "Quick Ping completion evidence")
    return True


def _publish_verified_facts(site, history, session_id: int, rows: tuple[tuple, ...], *, proof: bytes | None = None) -> None:
    with site.transaction_guard():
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
                if _has_completion_evidence(db):
                    if type(proof) is not bytes or not 1 <= len(proof) <= 16384:
                        raise ValueError("complete Quick Ping proof required for provisioned History")
                    evidence = (session_id, rows[0][3], rows[0][-1], _facts_content_sha256(rows), sha256(proof).hexdigest(), proof)
                    previous = db.execute(
                        "SELECT * FROM quick_ping_completion_evidence WHERE session_id=?", (session_id,),
                    ).fetchone()
                    if previous is None:
                        if saved:
                            raise ValueError("existing Quick Ping facts lack original completion evidence")
                        db.execute("INSERT INTO quick_ping_completion_evidence VALUES (?,?,?,?,?,?)", evidence)
                    elif previous != evidence:
                        raise ValueError("Quick Ping completion evidence conflicts")
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        with site.transaction_guard(), closing(site._open("history")) as db:
            if tuple(db.execute(_SELECT, (session_id,)).fetchall()) != rows:
                raise ValueError("Quick Ping Facts cold History readback did not verify")
            if _has_completion_evidence(db) and db.execute(
                "SELECT * FROM quick_ping_completion_evidence WHERE session_id=?", (session_id,),
            ).fetchone() != (session_id, rows[0][3], rows[0][-1], _facts_content_sha256(rows), sha256(proof).hexdigest(), proof):
                raise ValueError("Quick Ping completion evidence cold readback did not verify")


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
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_quick_ping_schema(db, "history")
        rows = tuple(db.execute(_SELECT, (admitted.session_id,)).fetchall())
    return _validate_published_facts(rows, admitted, target, launch_id,
                                     expected_facts_sha256=expected_facts_sha256)


def _validate_published_facts(rows, admitted, target, launch_id, *, expected_facts_sha256=None):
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


def read_task_page_quick_ping_facts(site, targets):
    """Bounded committed Facts projection, not a fresh Raw/proof verification.

    Only exact persisted COMPLETED Tasks from the selected page may enter.
    Missing/conflicting History remains unavailable to the caller.
    """
    if not site.active() or len(targets) > 100:
        raise ValueError("invalid Quick Ping task page lease")
    if not targets:
        return {}
    by_session = {admitted.session_id: (admitted, target) for admitted, target in targets}
    if len(by_session) != len(targets):
        raise ValueError("duplicate Quick Ping task session")
    rows = {session: [] for session in by_session}
    evidence_by_session = {}
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("BEGIN")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='quick_ping_facts'").fetchone() is None:
            return {}
        _verify_formal_quick_ping_schema(db, "history")
        placeholders = ",".join("?" for _ in by_session)
        for row in db.execute("SELECT * FROM quick_ping_facts WHERE session_id IN (" + placeholders +
                              ") ORDER BY session_id,probe_sequence", tuple(by_session)):
            rows[row[0]].append(row)
        has_evidence = _has_completion_evidence(db)
        if has_evidence:
            evidence_by_session = {row[0]: row[1:] for row in db.execute(
                "SELECT session_id,task_id,launch_id,facts_sha256 FROM quick_ping_completion_evidence "
                "WHERE session_id IN (" + placeholders + ")", tuple(by_session))}
    results = {}
    for session, (admitted, target) in by_session.items():
        saved = tuple(rows[session])
        if not saved:
            continue
        launch = saved[0][-1]
        try:
            if not isinstance(launch, str) or re.fullmatch("[a-f0-9]{32}", launch) is None:
                raise ValueError("invalid original Quick Ping launch")
            evidence = evidence_by_session.get(session)
            if has_evidence and (evidence is None or evidence[:2] != (admitted.task_id, launch)):
                raise ValueError("missing committed Quick Ping completion binding")
            probes = _validate_published_facts(saved, admitted, target, launch,
                                               expected_facts_sha256=evidence[2] if evidence else None)
            times = [datetime.fromisoformat(probe.received_at) for probe in probes]
            first = probes[min(range(len(times)), key=times.__getitem__)].received_at
            last = probes[max(range(len(times)), key=times.__getitem__)].received_at
            results[session] = (
                len(probes), first, last, tuple(probe.received_at for probe in probes),
                launch, target.source_id, target.generation_id,
            )
        except (ValueError, TypeError):
            # A damaged or incomplete individual History row cannot invent
            # a count or timestamp, or suppress other valid task records.
            continue
    if not site.active():
        raise PermissionError("Quick Ping task page lease ended")
    return results


def _read_quick_ping_target(site, *, task_id, session_id, launch_id, expected_state):
    require_id(task_id)
    require_id(session_id)
    if not site.active():
        raise PermissionError("stopped-copy lease ended")
    if type(launch_id) is not str or re.fullmatch("[a-f0-9]{32}", launch_id) is None:
        raise ValueError("invalid copied Quick Ping launch identity")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _verify_formal_quick_ping_schema(db, "tasks")
        rows = db.execute(
            """SELECT t.state,a.admission_id,s.source_id,s.generation_id,a.device_id,a.address_id,a.role
               FROM quick_ping_admissions AS a JOIN sessions AS s USING(session_id)
               JOIN tasks AS t USING(task_id) WHERE t.task_id=? AND s.session_id=? LIMIT 2""",
            (task_id, session_id),
        ).fetchall()
    if len(rows) != 1 or rows[0][0] != expected_state:
        raise PermissionError(f"exact {expected_state.lower()} Quick Ping task is required")
    target = QuickPingAdmission(site.site_id, *rows[0][1:])
    admitted = AdmittedQuickPing(site.site_id, target.admission_id, task_id, session_id)
    return target, admitted


def read_completed_quick_ping_facts(
    site, *, task_id: int, session_id: int, prior_launch_id: str,
) -> tuple[QuickPingAdmission, tuple[PublishedQuickPingFact, ...]]:
    """Read terminal Tasks and committed Facts under a held read lease."""
    target, admitted = _read_quick_ping_target(
        site, task_id=task_id, session_id=session_id, launch_id=prior_launch_id, expected_state="COMPLETED",
    )
    probes = _read_published_facts(site, admitted, target, prior_launch_id)
    if not site.active():
        raise PermissionError("stopped-copy lease ended")
    return target, probes



def read_stopped_copy_quick_ping_facts(site, **selection):
    """Manifest-bound copied Facts; no source Raw verification claimed."""
    return read_completed_quick_ping_facts(site, **selection)


def read_quick_ping_completion_evidence(site, *, task_id, session_id, launch_id):
    return _read_quick_ping_completion_evidence(
        site, task_id=task_id, session_id=session_id, launch_id=launch_id, expected_state="COMPLETED",
    )


def _read_quick_ping_completion_evidence(site, *, task_id, session_id, launch_id, expected_state):
    target, admitted = _read_quick_ping_target(
        site, task_id=task_id, session_id=session_id, launch_id=launch_id, expected_state=expected_state,
    )
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        if not _has_completion_evidence(db):
            raise PermissionError("original Quick Ping completion evidence not provisioned")
        evidence = db.execute(
            "SELECT * FROM quick_ping_completion_evidence WHERE session_id=?", (session_id,),
        ).fetchone()
        rows = tuple(db.execute(_SELECT, (session_id,)).fetchall())
    probes = _validate_published_facts(rows, admitted, target, launch_id)
    if evidence is None or evidence[:4] != (session_id, task_id, launch_id, _facts_content_sha256(rows)):
        raise PermissionError("original Quick Ping completion evidence differs from committed Facts")
    if (type(evidence[5]) is not bytes or not 1 <= len(evidence[5]) <= 16384
            or evidence[4] != sha256(evidence[5]).hexdigest() or not site.active()):
        raise PermissionError("original Quick Ping completion evidence invalid")
    return target, probes, rows, evidence[5]


def _mark_quick_ping_complete(site, claim: ClaimedQuickPingDispatch) -> None:
    _mark_exact_quick_ping_complete(site, claim.admitted, claim.approved_target)


def _mark_exact_quick_ping_complete(site, admitted: AdmittedQuickPing, request: QuickPingAdmission) -> None:
    # Last commit only. Recheck dedicated admission, proof, and the optional
    # shared task/index binding in one Tasks+History transaction. The shared
    # row deliberately carries no single-Raw locator for this three-receipt run.
    _require_task_site(site, request, admitted)
    from netconsole.repositories.v2_persistent_collection_tasks import (
        CollectionAdmission, _commit_collection_finish, _tasks_history_transaction,
    )
    with _tasks_history_transaction(site) as db:
        if _exact_task_state(db, request, admitted) != "DISPATCH_CLAIMED":
            raise ValueError("Quick Ping terminal state or scope changed")
        shared = db.execute(
            "SELECT task_id,session_id,operation,source_id,generation_id,device_id,address_id,role"
            " FROM collection_admissions WHERE task_id=?", (admitted.task_id,),
        ).fetchone()
        if shared is None:
            if db.execute(
                "UPDATE tasks SET state='COMPLETED' WHERE task_id=? AND state='DISPATCH_CLAIMED'",
                (admitted.task_id,),
            ).rowcount != 1:
                raise ValueError("Quick Ping terminal task state changed")
            return
        expected = (admitted.task_id, admitted.session_id, "QUICK_PING", request.source_id,
                    request.generation_id, request.device_id, request.address_id, request.role)
        if shared != expected:
            raise ValueError("Quick Ping shared collection admission differs")
        completion_table = db.execute(
            "SELECT 1 FROM history_db.sqlite_schema WHERE type='table' AND name='quick_ping_completion_evidence'"
        ).fetchone()
        proof = None
        if completion_table is not None:
            _verify_exact_table(
                db, "quick_ping_completion_evidence", _QUICK_PING_COMPLETION_EVIDENCE_DDL,
                "Quick Ping completion evidence", schema="history_db",
            )
            proof = db.execute(
                "SELECT task_id,launch_id,facts_sha256,proof_sha256,proof FROM history_db.quick_ping_completion_evidence"
                " WHERE session_id=?", (admitted.session_id,),
            ).fetchone()
        facts = db.execute(
            "SELECT count(*) FROM history_db.quick_ping_facts WHERE session_id=? AND task_id=?",
            (admitted.session_id, admitted.task_id),
        ).fetchone()
        if ((proof is not None and proof[0] != admitted.task_id)
                or (completion_table is not None and proof is None) or facts != (3,)):
            raise ValueError("Quick Ping completion proof or Facts are unavailable")
        collection = CollectionAdmission(
            site.site_id, admitted.task_id, admitted.session_id, "QUICK_PING", request.source_id,
            request.generation_id, request.device_id, request.address_id, request.role,
        )
        _commit_collection_finish(
            db, site, collection, outcome="OBSERVED", fact_count=3, raw_receipt_sha256=None,
            raw_file_id=None, receipt_file_id=None, raw_locator=None, error_code=None,
            completed=time_ns(), state="COMPLETED", facts=(), config_raw_sha256=None,
            advance_task_state=True,
        )


def _quick_ping_recovery_candidates(site, *, source_id, generation_id, current_launch_id, before_session_id, limit):
    """Page local claims and advance by the Tasks cursor even when History is empty."""
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='quick_ping_admissions'").fetchone() is None:
            return [], None
        _verify_formal_quick_ping_schema(db, "tasks")
        cursor = "" if before_session_id is None else " AND s.session_id<?"
        scope = (source_id, generation_id) if before_session_id is None else (source_id, generation_id, before_session_id)
        claimed = db.execute(
            """SELECT s.session_id,t.task_id FROM sessions AS s
               JOIN quick_ping_admissions AS a USING(session_id) JOIN tasks AS t USING(task_id)
               WHERE t.state='DISPATCH_CLAIMED' AND s.source_id=? AND s.generation_id=?"""
            + cursor + " ORDER BY s.session_id DESC LIMIT ?", (*scope, limit + 1),
        ).fetchall()
    if not claimed:
        return [], None
    task_by_session = dict(claimed[:limit])
    next_cursor = claimed[limit - 1][0] if len(claimed) > limit else None
    with site.transaction_guard(), closing(site._open("history")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if not _has_completion_evidence(db):
            return [], None
        placeholders = ",".join("?" for _ in task_by_session)
        evidence = db.execute(
            "SELECT session_id,launch_id FROM quick_ping_completion_evidence WHERE session_id IN ("
            + placeholders + ") AND launch_id<>? ORDER BY session_id DESC", (*task_by_session, current_launch_id),
        ).fetchall()
    return [(task_by_session[session], session, launch) for session, launch in evidence], next_cursor
