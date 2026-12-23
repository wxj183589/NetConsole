"""Bounded, read-only database health maintenance on a positively held site."""
from contextlib import closing
import sqlite3
from time import monotonic

_DOMAINS=("static","dynamic","tasks","history")
_TOTAL_SECONDS=12.0
_PER_DATABASE_SECONDS=3.0


def require_quiescent_task_rows(site):
    """Refuse unresolved/unknown durable task states before maintenance."""
    deadline=monotonic()+_PER_DATABASE_SECONDS
    with closing(site._open("tasks")) as db:
        db.set_progress_handler(lambda: int(monotonic()>=deadline),1000)
        try:
            if db.execute("SELECT 1 FROM tasks WHERE state NOT IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED') LIMIT 1").fetchone():
                raise PermissionError("collection tasks remain active or unconfirmed")
        except sqlite3.DatabaseError as exc:
            raise PermissionError("task quiescence could not be confirmed") from exc
        finally:
            db.set_progress_handler(None,0)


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
