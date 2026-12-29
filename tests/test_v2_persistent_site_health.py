"""Stopped health accepts a genuine unclaimed Quick Ping abandonment."""

from contextlib import closing
import sqlite3
from threading import Event

import pytest

from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_site_health import require_quiescent_task_rows
from test_v2_persistent_collector_lease import _head_task, _snapshot
from test_v2_persistent_collector_lease import enrolled, prepared_admission, quick_ping  # noqa: F401


@pytest.mark.parametrize("shared_admission", [False, True])
def test_stopped_health_accepts_only_proven_abandoned_quick_ping(prepared_admission, shared_admission):  # noqa: F811
    facts, approval, tasks, _, exclusive = prepared_admission
    admitted = facts.prepare_persistent_quick_ping(approval)
    view = _ReadOnlySite(tasks.parent, admitted.site_id, Event())
    with pytest.raises(PermissionError):
        require_quiescent_task_rows(view)
    assert facts.abandon_persistent_quick_ping_preparation(approval, admitted) is True
    assert not exclusive and _head_task(tasks) == ("PREPARATION_ABANDONED",)
    with closing(sqlite3.connect(tasks)) as db, db:
        assert db.execute("SELECT operation FROM collection_admissions").fetchall() == [("QUICK_PING",)]
        if not shared_admission:
            db.execute("DELETE FROM collection_admissions WHERE task_id=?", (admitted.task_id,))
    with closing(sqlite3.connect(tasks.parent / "static.sqlite3")) as static, static:
        static.execute("INSERT INTO source_generations VALUES (7,3)")
        static.execute("UPDATE devices SET retired=1 WHERE device_id=11")
    root = approval.scope.reservation.enrollment.root
    before = _snapshot(root)
    require_quiescent_task_rows(view)
    require_quiescent_task_rows(view)
    assert _snapshot(root) == before


@pytest.mark.parametrize("conflict", [
    "drain", "bare", "missing-source", "wrong-source", "wrong-role", "two-sessions", "claimed", "facts",
    "shared-operation", "shared-generation", "shared-other-task", "shared-other-session", "shared-started", "shared-raw",
    "history-task", "history-session",
])
def test_stopped_health_rejects_unproven_abandoned_tasks(prepared_admission, conflict):  # noqa: F811
    facts, approval, tasks, _, _ = prepared_admission
    admitted = facts.prepare_persistent_quick_ping(approval)
    assert facts.abandon_persistent_quick_ping_preparation(approval, admitted) is True
    with closing(sqlite3.connect(tasks)) as connection, connection:
        if conflict == "drain":
            connection.execute("INSERT INTO tasks(state) VALUES ('DRAIN_UNCONFIRMED')")
        elif conflict == "bare":
            connection.execute("INSERT INTO tasks(state) VALUES ('PREPARATION_ABANDONED')")
        elif conflict == "missing-source":
            connection.execute("UPDATE sessions SET source_id=NULL,generation_id=NULL WHERE session_id=?", (admitted.session_id,))
        elif conflict == "wrong-source":
            connection.execute("UPDATE sessions SET source_id=9 WHERE session_id=?", (admitted.session_id,))
        elif conflict == "wrong-role":
            connection.execute("UPDATE quick_ping_admissions SET role='PRIMARY' WHERE admission_id=?", (admitted.admission_id,))
        elif conflict == "two-sessions":
            connection.execute("INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,7,2)", (admitted.task_id,))
        elif conflict == "claimed":
            connection.execute("UPDATE tasks SET state='DISPATCH_CLAIMED' WHERE task_id=?", (admitted.task_id,))
        elif conflict in {"shared-other-task", "shared-other-session"}:
            other_task = connection.execute("INSERT INTO tasks(state) VALUES ('COMPLETED')").lastrowid
            other_session = connection.execute(
                "INSERT INTO sessions(task_id,source_id,generation_id) VALUES (?,7,2)", (other_task,),
            ).lastrowid
            if conflict == "shared-other-task":
                connection.execute("UPDATE collection_admissions SET task_id=? WHERE task_id=?",
                                   (other_task, admitted.task_id))
            else:
                connection.execute("UPDATE collection_admissions SET session_id=? WHERE task_id=?",
                                   (other_session, admitted.task_id))
        elif conflict.startswith("shared-"):
            change = {
                "shared-operation": "operation='HEARTBEAT'",
                "shared-generation": "generation_id=3",
                "shared-started": "started_at_ns=admitted_at_ns",
                "shared-raw": "raw_locator='unverified-raw'",
            }[conflict]
            connection.execute(f"UPDATE collection_admissions SET {change} WHERE task_id=?", (admitted.task_id,))
    if conflict == "facts":
        with closing(sqlite3.connect(tasks.parent / "history.sqlite3")) as history, history:
            history.execute(
                "INSERT INTO quick_ping_facts VALUES (?,0,8,?,7,2,11,22,'BACKUP',?,'NO_REPLY',NULL,?,?,?)",
                (admitted.session_id, admitted.task_id, "2026-01-01T00:00:00.000+00:00", "a"*64, "b"*64, "c"*32),
            )
    if conflict in {"history-task", "history-session"}:
        task = admitted.task_id + int(conflict == "history-session")
        session = admitted.session_id + int(conflict == "history-task")
        with closing(sqlite3.connect(tasks.parent / "history.sqlite3")) as history, history:
            history.execute(
                """INSERT INTO collection_history_index(task_id,session_id,site_id,operation,source_id,generation_id,
                           device_id,address_id,role,observed_at_ns,outcome)
                   VALUES (?,?,8,'QUICK_PING',7,2,11,22,'BACKUP',1,'CANCELLED')""",
                (task, session),
            )
    root = approval.scope.reservation.enrollment.root
    before = _snapshot(root)
    with pytest.raises(PermissionError):
        require_quiescent_task_rows(_ReadOnlySite(tasks.parent, admitted.site_id, Event()))
    assert _snapshot(root) == before
