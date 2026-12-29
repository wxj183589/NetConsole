"""Bounded, read-only database health maintenance on a positively held site."""
from contextlib import closing, contextmanager
import sqlite3
from time import monotonic

from netconsole.repositories.v2_integer_foundation import (
    _COLLECTION_SESSIONS_DDL, _verify_collection_schema, _verify_exact_table, _verify_formal_quick_ping_schema,
)
from netconsole.repositories.v2_persistent_quick_ping_facts import _has_completion_evidence

_DOMAINS=("static","dynamic","tasks","history")
_TOTAL_SECONDS=12.0
_PER_DATABASE_SECONDS=3.0
_NEEDS_QUIESCENCE_CHECK = "state NOT IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED')"


@contextmanager
def _hold_health_snapshot(site, domain, timed_out):
    with closing(site._open(domain)) as db:
        db.set_progress_handler(timed_out, 1000)
        try:
            db.execute("BEGIN")
            yield db
        finally:
            db.set_progress_handler(None, 0)


def _require_abandoned_quick_ping_rows(site, tasks, timed_out):
    _verify_collection_schema(tasks, "tasks")
    _verify_formal_quick_ping_schema(tasks, "tasks")
    _verify_exact_table(tasks, "sessions", _COLLECTION_SESSIONS_DDL, "Tasks sessions")
    # Upgraded V2 sites record the shared admission before the native claim.
    with (
        _hold_health_snapshot(site, "static", timed_out) as static,
        _hold_health_snapshot(site, "history", timed_out) as history,
        closing(tasks.execute(
            f"""SELECT t.state,t.task_id,t.parent_task_id,s.session_id,s.source_id,s.generation_id,
                      q.admission_id,q.device_id,q.address_id,q.role,
                      EXISTS (
                          SELECT 1 FROM collection_admissions AS c
                          WHERE (c.task_id=t.task_id OR c.session_id=s.session_id)
                            AND NOT (
                                c.task_id=t.task_id AND c.session_id IS s.session_id
                                AND c.operation='QUICK_PING'
                                AND c.source_id IS s.source_id AND c.generation_id IS s.generation_id
                                AND c.device_id IS q.device_id AND c.address_id IS q.address_id AND c.role IS q.role
                                AND c.started_at_ns IS NULL AND c.completed_at_ns IS NULL AND c.outcome IS NULL
                                AND c.fact_count IS NULL AND c.error_code IS NULL AND c.raw_receipt_sha256 IS NULL
                                AND c.raw_file_id IS NULL AND c.receipt_file_id IS NULL AND c.raw_locator IS NULL
                            )
                      )
               FROM tasks AS t LEFT JOIN sessions AS s ON s.task_id=t.task_id
               LEFT JOIN quick_ping_admissions AS q USING(session_id)
               WHERE t.{_NEEDS_QUIESCENCE_CHECK} ORDER BY t.task_id""",
        )) as rows,
    ):
        _verify_collection_schema(history, "history")
        _verify_formal_quick_ping_schema(history, "history")
        has_completion = _has_completion_evidence(history)
        previous_task = None
        for state, task, parent, session, source, generation, admission, device, address, role, conflict in rows:
            if state != "PREPARATION_ABANDONED":
                raise PermissionError("collection tasks remain active or unconfirmed")
            if (timed_out() or task == previous_task or parent is not None or conflict
                    or any(type(value) is not int or value <= 0 for value in (task,session,source,generation,admission,device,address))
                    or role not in {"PRIMARY", "BACKUP"}):
                raise PermissionError("abandoned Quick Ping task ownership is unconfirmed")
            previous_task = task
            # The original target may now be retired or on a newer generation.
            if static.execute(
                """SELECT 1 FROM management_addresses AS a JOIN devices AS d USING(device_id)
                   WHERE a.device_id=? AND a.address_id=? AND a.role=? AND EXISTS (
                       SELECT 1 FROM source_device_bindings AS b
                       JOIN source_generations AS g USING(source_id,generation_id) JOIN sources USING(source_id)
                       WHERE b.source_id=? AND b.generation_id=? AND b.device_id=a.device_id
                   )""",
                (device, address, role, source, generation),
            ).fetchone() is None:
                raise PermissionError("abandoned Quick Ping target ownership is unconfirmed")
            if (history.execute(
                    "SELECT 1 FROM collection_history_index WHERE task_id=? OR session_id=?", (task, session),
                ).fetchone()
                    or history.execute("SELECT 1 FROM quick_ping_facts WHERE session_id=? LIMIT 1", (session,)).fetchone()
                    or has_completion and history.execute(
                        "SELECT 1 FROM quick_ping_completion_evidence WHERE session_id=? OR task_id=?", (session, task),
                    ).fetchone()):
                raise PermissionError("abandoned Quick Ping task has conflicting History evidence")


def require_quiescent_task_rows(site):
    """Confirm no active task blocks stopped read-only database health."""
    deadline = monotonic() + _PER_DATABASE_SECONDS

    def timed_out():
        return int(monotonic() >= deadline or not site.active())

    try:
        with site.transaction_guard(), _hold_health_snapshot(site, "tasks", timed_out) as tasks:
            pending = tasks.execute(f"SELECT state FROM tasks WHERE {_NEEDS_QUIESCENCE_CHECK} LIMIT 1").fetchone()
            if pending is not None and pending != ("PREPARATION_ABANDONED",):
                raise PermissionError("collection tasks remain active or unconfirmed")
            if pending is not None:
                _require_abandoned_quick_ping_rows(site, tasks, timed_out)
            if timed_out():
                raise PermissionError("task quiescence could not be confirmed")
    except (sqlite3.DatabaseError, ValueError) as exc:
        raise PermissionError("task quiescence could not be confirmed") from exc


def inspect_site_database_health(site, sizes):
    """Only SQLite structural and local FK checks, never Raw audit or repair."""
    if set(sizes)!=set(_DOMAINS) or any(type(n) is not int or not 0<n<=1<<50 for n in sizes.values()):
        raise ValueError("exact native database sizes required")
    deadline=monotonic()+_TOTAL_SECONDS
    rows=[]
    for domain in _DOMAINS:
        until=min(deadline,monotonic()+_PER_DATABASE_SECONDS)
        result="TIMEOUT"
        if monotonic()<until:
            try:
                with closing(site._open(domain)) as db:
                    db.set_progress_handler(lambda:int(monotonic()>=until),1000)
                    try:
                        quick=db.execute("PRAGMA quick_check(1)").fetchmany(2)
                        if quick!=[("ok",)]:
                            result="ISSUES"
                        else:
                            with closing(db.execute("PRAGMA foreign_key_check")) as cursor:
                                result="ISSUES" if cursor.fetchone() is not None else "OK"
                        if monotonic()>=until:
                            result="TIMEOUT"
                    finally:
                        db.set_progress_handler(None,0)
            except sqlite3.DatabaseError:
                result="TIMEOUT" if monotonic()>=until else "UNCONFIRMED"
        rows.append({"domain":domain,"bytes":sizes[domain],"status":result})
    return rows
