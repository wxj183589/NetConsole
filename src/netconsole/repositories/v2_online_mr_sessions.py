"""One native Online MR session and its exact finite collection rounds."""
from contextlib import closing
from dataclasses import dataclass
from ipaddress import ip_address
import re
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _mr_online_session_schema_ready
from netconsole.repositories.v2_persistent_collection_tasks import (
    _insert_collection_admission,
    _require_collection_domains,
    _tasks_transaction,
    _validate_scope,
)

_OPERATION = "MR_MESH_LINK"
_TERMINAL = {"OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED", "CANCELLED": "CANCELLED"}
_SESSION_SELECT = """SELECT online_session_id,launch_id,device_id,address_id,role,address,
                            period_seconds,state,created_at_ns,closed_at_ns FROM mr_online_sessions"""


@dataclass(frozen=True, slots=True)
class OnlineMrSession:
    site_id: int
    online_session_id: int
    launch_id: str
    device_id: int
    address_id: int
    role: str
    address: str
    period_seconds: int
    state: str
    created_at_ns: int
    closed_at_ns: int | None

    def read_state(self, current_launch_id: str) -> str:
        if self.state == "RUNNING" and self.launch_id != current_launch_id:
            return "INTERRUPTED"
        return self.state


@dataclass(frozen=True, slots=True)
class OnlineMrRound:
    round_number: int
    task_id: int
    session_id: int
    confirmed: bool
    state: str
    outcome: str | None
    fact_count: int | None
    raw_receipt_sha256: str | None
    completed_at_ns: int | None


def _launch(launch_id: str) -> str:
    if type(launch_id) is not str or re.fullmatch(r"[0-9a-f]{32}", launch_id) is None:
        raise ValueError("canonical Online MR launch required")
    return launch_id


def _require_schema(db) -> None:
    if not _mr_online_session_schema_ready(db):
        raise ValueError("Online MR session Tasks schema requires stopped upgrade")


def create_online_mr_session(site, *, launch_id, device_id, address_id, role, address, period_seconds):
    _launch(launch_id)
    require_id(device_id)
    require_id(address_id)
    if (role not in ("PRIMARY", "BACKUP") or type(address) is not str or str(ip_address(address)) != address
            or type(period_seconds) is not int or not 5 <= period_seconds <= 3600):
        raise ValueError("exact Online MR session target and period required")
    with _tasks_transaction(site) as db:
        _require_schema(db)
        row = db.execute(
            """INSERT INTO mr_online_sessions(
                launch_id,device_id,address_id,role,address,period_seconds,state,created_at_ns
            ) VALUES(?,?,?,?,?,?,'RUNNING',?) RETURNING online_session_id""",
            (launch_id, device_id, address_id, role, address, period_seconds, time_ns()),
        ).fetchone()
        return _read_session(db, site, row[0])


def _read_session(db, site, online_session_id):
    row = db.execute(_SESSION_SELECT + " WHERE online_session_id=?", (require_id(online_session_id),)).fetchone()
    return None if row is None else OnlineMrSession(site.site_id, *row)


def _require_owned_session(db, site, session, launch_id):
    current = _read_session(db, site, session.online_session_id)
    if current is None or current != session or current.launch_id != _launch(launch_id):
        raise PermissionError("Online MR session or launch changed")
    return current


def admit_online_mr_round(site, session: OnlineMrSession, *, launch_id, source_id, generation_id):
    """Bind the finite round and its integer Task/Session in one commit before Raw allocation."""
    values = _validate_scope(site, _OPERATION, None, source_id, generation_id,
                             session.device_id, session.address_id, session.role)
    with _tasks_transaction(site) as db:
        _require_schema(db)
        current = _require_owned_session(db, site, session, launch_id)
        if current.state != "RUNNING":
            raise PermissionError("Online MR session no longer admits rounds")
        previous = db.execute(
            """SELECT round_number,confirmed FROM mr_online_session_rounds
               WHERE online_session_id=? ORDER BY round_number DESC LIMIT 1""",
            (session.online_session_id,),
        ).fetchone()
        if previous is not None and not previous[1]:
            raise PermissionError("previous Online MR round lacks terminal proof")
        round_number = previous[0] + 1 if previous is not None else 1
        admission = _insert_collection_admission(db, values, _OPERATION, session.role, time_ns())
        db.execute(
            "INSERT INTO mr_online_session_rounds(online_session_id,round_number,task_id,session_id) VALUES(?,?,?,?)",
            (session.online_session_id, round_number, admission.task_id, admission.session_id),
        )
        return admission


def confirm_online_mr_round(site, session: OnlineMrSession, *, launch_id, task_id, session_id,
                            outcome, fact_count, raw_receipt_sha256):
    """Record scheduler/owner terminal proof after reconciling the committed Tasks outcome."""
    if outcome not in _TERMINAL:
        raise ValueError("terminal Online MR round outcome required")
    with _tasks_transaction(site) as db:
        _require_schema(db)
        current = _require_owned_session(db, site, session, launch_id)
        if current.state not in {"RUNNING", "DRAIN_UNCONFIRMED"}:
            raise PermissionError("Online MR session no longer accepts round proof")
        row = db.execute(
            """SELECT a.session_id,a.operation,a.device_id,a.address_id,a.role,t.state,a.outcome,a.fact_count,
                      a.raw_receipt_sha256
               FROM mr_online_session_rounds AS r JOIN collection_admissions AS a USING(task_id)
               JOIN tasks AS t USING(task_id) JOIN sessions AS s ON s.session_id=r.session_id
               WHERE r.online_session_id=? AND r.task_id=? AND r.session_id=a.session_id AND s.task_id=r.task_id
                 AND (s.source_id,s.generation_id)=(a.source_id,a.generation_id)""",
            (session.online_session_id, require_id(task_id)),
        ).fetchone()
        if row != (require_id(session_id), _OPERATION, session.device_id, session.address_id, session.role,
                   _TERMINAL[outcome], outcome, fact_count, raw_receipt_sha256):
            raise PermissionError("Online MR round proof differs from its exact Tasks outcome")
        if db.execute(
            "UPDATE mr_online_session_rounds SET confirmed=1 WHERE online_session_id=? AND task_id=? AND session_id=?",
            (session.online_session_id, task_id, session_id),
        ).rowcount != 1:
            raise PermissionError("Online MR round proof has no exact session binding")


def finish_online_mr_session(site, session: OnlineMrSession, *, launch_id, state):
    if state not in {"STOPPED", "PARTIAL", "FAILED", "DRAIN_UNCONFIRMED", "ROUND_LIMIT"}:
        raise ValueError("terminal Online MR session state required")
    with _tasks_transaction(site) as db:
        _require_schema(db)
        current = _require_owned_session(db, site, session, launch_id)
        if current.state != "RUNNING" and not (current.state == "DRAIN_UNCONFIRMED" and state == "PARTIAL"):
            raise PermissionError("Online MR session already closed")
        if state in {"STOPPED", "PARTIAL", "ROUND_LIMIT"} and db.execute(
            "SELECT 1 FROM mr_online_session_rounds WHERE online_session_id=? AND confirmed=0 LIMIT 1",
            (session.online_session_id,),
        ).fetchone() is not None:
            raise PermissionError("Online MR session lacks confirmed round drain")
        db.execute(
            "UPDATE mr_online_sessions SET state=?,closed_at_ns=? WHERE online_session_id=?",
            (state, max(time_ns(), session.created_at_ns), session.online_session_id),
        )
        return _read_session(db, site, session.online_session_id)


def read_online_mr_session(site, online_session_id, *, after_round=0, limit=32):
    """Read a bounded admitted session page without resuming or altering capture."""
    _require_collection_domains(site, "tasks")
    if type(after_round) is not int or not 0 <= after_round <= 100000 or type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError("bounded Online MR round page required")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _require_schema(db)
        session = _read_session(db, site, online_session_id)
        if session is None:
            return None
        rows = db.execute(
            """SELECT r.round_number,r.task_id,r.session_id,r.confirmed,t.state,a.outcome,a.fact_count,
                      a.raw_receipt_sha256,a.completed_at_ns,a.session_id,a.operation,a.device_id,a.address_id,a.role,
                      s.task_id,s.source_id,s.generation_id,a.source_id,a.generation_id
               FROM mr_online_session_rounds AS r LEFT JOIN tasks AS t USING(task_id)
               LEFT JOIN collection_admissions AS a USING(task_id) LEFT JOIN sessions AS s ON s.session_id=r.session_id
               WHERE r.online_session_id=? AND r.round_number>? ORDER BY r.round_number LIMIT ?""",
            (online_session_id, after_round, limit + 1),
        ).fetchall()
    if not site.active():
        raise PermissionError("Online MR session read ended with its lease")
    for number, row in enumerate(rows, start=after_round + 1):
        expected = (row[2], _OPERATION, session.device_id, session.address_id, session.role, row[1], *row[17:19])
        if row[0] != number or row[9:17] != expected or None in row[15:17] or row[4] is None:
            raise ValueError("Online MR round differs from its exact admitted Task or Session")
        if row[3] and (row[4] != _TERMINAL.get(row[5]) or row[8] is None):
            raise ValueError("confirmed Online MR round lost terminal Tasks evidence")
    rounds = tuple(OnlineMrRound(*row[:3], bool(row[3]), *row[4:9]) for row in rows[:limit])
    return session, rounds, rounds[-1].round_number if len(rows) > limit else None


def list_online_mr_session_history(site, launch_id, *, before_id=None, limit=32):
    """Read a newest-first page of same-site sessions outside the live cycle."""
    _require_collection_domains(site, "tasks")
    _launch(launch_id)
    if type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError("bounded Online MR session page required")
    scope = " WHERE (launch_id<>? OR state<>'RUNNING')"
    params = [launch_id]
    if before_id is not None:
        scope += " AND online_session_id<?"
        params.append(require_id(before_id))
    params.append(limit + 1)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _require_schema(db)
        rows = db.execute(_SESSION_SELECT + scope + " ORDER BY online_session_id DESC LIMIT ?", params).fetchall()
    if not site.active():
        raise PermissionError("Online MR session history read ended with its lease")
    items = tuple(OnlineMrSession(site.site_id, *row) for row in rows[:limit])
    return items, items[-1].online_session_id if len(rows) > limit else None
