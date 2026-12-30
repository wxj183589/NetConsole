"""One native Online MR session and its exact finite collection rounds."""
from contextlib import closing
from dataclasses import dataclass
from ipaddress import ip_address
import re
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _mr_online_session_schema_ready, _verify_exact_table
from netconsole.repositories.v2_persistent_collection_tasks import (
    _COLLECTION_TASK_STATUS_SELECT,
    _HOST_CLOSE_CONFIRMED_PREFIX,
    CollectionAdmission,
    CollectionHistoryItem,
    _collection_task_status,
    _commit_collection_finish,
    _insert_collection_admission,
    _prepare_collection_finish,
    _require_collection_domains,
    _require_failed_online_mr_evidence,
    _tasks_history_transaction,
    _tasks_transaction,
    _validate_scope,
    _verify_collection_schema,
)
from netconsole.repositories.v2_persistent_management_address import management_address_is_closed

_OPERATION = "MR_MESH_LINK"
ONLINE_MR_PRE_DISPATCH_RECOVERY_ERROR = "OWNER_EXITED_BEFORE_DISPATCH"
_PRE_DISPATCH_CANCELLATION_REASONS = (ONLINE_MR_PRE_DISPATCH_RECOVERY_ERROR, "owner_stopped_before_dispatch")
_TERMINAL = {"OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED", "CANCELLED": "CANCELLED"}
_SESSION_COLUMNS = """m.online_session_id,m.launch_id,m.device_id,m.address_id,m.role,m.address,
                       m.period_seconds,m.state,m.created_at_ns,m.closed_at_ns"""
_SESSION_SELECT = f"SELECT {_SESSION_COLUMNS} FROM mr_online_sessions AS m"
_DISPATCHED_ROUND_SELECT = """SELECT r.online_session_id,m.launch_id,m.address,t.state,a.admitted_at_ns,a.started_at_ns,
                                     a.task_id,a.session_id,a.operation,a.source_id,a.generation_id,
                                     a.device_id,a.address_id,a.role
  FROM mr_online_session_rounds AS r JOIN mr_online_sessions AS m USING(online_session_id)
  JOIN collection_admissions AS a ON a.task_id=r.task_id AND a.session_id=r.session_id
  JOIN tasks AS t ON t.task_id=r.task_id
  JOIN sessions AS s ON s.session_id=r.session_id AND s.task_id=r.task_id
 WHERE r.confirmed=0 AND m.state IN ('RUNNING','DRAIN_UNCONFIRMED') AND a.operation='MR_MESH_LINK'
   AND (m.device_id,m.address_id,m.role)=(a.device_id,a.address_id,a.role)
   AND (a.source_id,a.generation_id)=(s.source_id,s.generation_id)
   AND ((t.state='DISPATCH_CLAIMED' AND a.started_at_ns IS NULL)
     OR (t.state='RUNNING' AND a.started_at_ns>=a.admitted_at_ns))
   AND a.outcome IS NULL AND a.fact_count IS NULL AND a.completed_at_ns IS NULL AND a.error_code IS NULL
   AND a.raw_receipt_sha256 IS NULL AND a.raw_file_id IS NULL AND a.receipt_file_id IS NULL AND a.raw_locator IS NULL"""
_GROUP_TABLE = "mr_online_cycle_members"
_GROUP_DDL = """CREATE TABLE mr_online_cycle_members (
    launch_id TEXT NOT NULL CHECK(length(launch_id)=32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    cycle_id TEXT NOT NULL CHECK(length(cycle_id)=32 AND cycle_id NOT GLOB '*[^0-9a-f]*'),
    position INTEGER NOT NULL CHECK(position IN (1,2)),
    online_session_id INTEGER NOT NULL UNIQUE REFERENCES mr_online_sessions(online_session_id),
    PRIMARY KEY(launch_id,cycle_id,position)
) STRICT, WITHOUT ROWID"""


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
    group_cycle_id: str | None = None
    group_position: int | None = None
    group_size: int | None = None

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


@dataclass(frozen=True, slots=True)
class OnlineMrDispatchedRound:
    online_session_id: int
    launch_id: str
    address: str
    task_state: str
    admitted_at_ns: int
    started_at_ns: int | None
    admission: CollectionAdmission


def _launch(launch_id: str) -> str:
    if type(launch_id) is not str or re.fullmatch(r"[0-9a-f]{32}", launch_id) is None:
        raise ValueError("canonical Online MR launch required")
    return launch_id


def _require_schema(db) -> None:
    if not _mr_online_session_schema_ready(db):
        raise ValueError("Online MR session Tasks schema requires stopped upgrade")


def _group_schema_ready(db):
    objects = db.execute(
        "SELECT type,name FROM sqlite_schema WHERE name=? OR (tbl_name=? AND sql IS NOT NULL)",
        (_GROUP_TABLE, _GROUP_TABLE),
    ).fetchall()
    if not objects:
        return False
    if objects != [("table", _GROUP_TABLE)]:
        raise ValueError("unsupported Online MR cycle group Tasks schema")
    _verify_exact_table(db, _GROUP_TABLE, _GROUP_DDL, "Online MR cycle group Tasks")
    return True


def _session_select(db):
    if _group_schema_ready(db):
        return f"""SELECT {_SESSION_COLUMNS},g.cycle_id,g.position,
                   NULLIF((SELECT count(*) FROM mr_online_cycle_members AS members
                           WHERE members.launch_id=g.launch_id AND members.cycle_id=g.cycle_id),0)
                   FROM mr_online_sessions AS m LEFT JOIN mr_online_cycle_members AS g USING(online_session_id)"""
    return _SESSION_SELECT


def _validate_target(device_id, address_id, role, address, period_seconds):
    require_id(device_id)
    require_id(address_id)
    if (role not in ("PRIMARY", "BACKUP") or type(address) is not str or str(ip_address(address)) != address
            or type(period_seconds) is not int or not 5 <= period_seconds <= 3600):
        raise ValueError("exact Online MR session target and period required")


def _insert_session(db, *, launch_id, device_id, address_id, role, address, period_seconds):
    return db.execute(
        """INSERT INTO mr_online_sessions(
            launch_id,device_id,address_id,role,address,period_seconds,state,created_at_ns
        ) VALUES(?,?,?,?,?,?,'RUNNING',?) RETURNING online_session_id""",
        (launch_id, device_id, address_id, role, address, period_seconds, time_ns()),
    ).fetchone()[0]


def _require_open_address(site, address_id):
    with closing(site._open("static")) as static:
        static.execute("BEGIN")
        if management_address_is_closed(static, address_id):
            raise PermissionError("Online MR address was closed before admission")


def create_online_mr_session(site, *, launch_id, device_id, address_id, role, address, period_seconds):
    _launch(launch_id)
    _validate_target(device_id, address_id, role, address, period_seconds)
    with _tasks_transaction(site) as db:
        _require_schema(db)
        _require_open_address(site, address_id)
        online_id = _insert_session(db, launch_id=launch_id, device_id=device_id, address_id=address_id,
                                    role=role, address=address, period_seconds=period_seconds)
        return _read_session(db, site, online_id)


def create_online_mr_group(site, *, launch_id, cycle_id, targets, period_seconds):
    _launch(launch_id)
    _cycle(cycle_id)
    if not 1 <= len(targets) <= 2 or (len(targets) == 2 and (
            targets[0][0] == targets[1][0] or targets[0][1] == targets[1][1])):
        raise ValueError("exact Online MR cycle requires one or two distinct devices and management addresses")
    for target in targets:
        _validate_target(*target, period_seconds)
    with _tasks_transaction(site) as db:
        _require_schema(db)
        if not _group_schema_ready(db):
            db.execute(_GROUP_DDL)
        for position, (device_id, address_id, role, address) in enumerate(targets, start=1):
            _require_open_address(site, address_id)
            online_id = _insert_session(db, launch_id=launch_id, device_id=device_id, address_id=address_id,
                                        role=role, address=address, period_seconds=period_seconds)
            db.execute(
                "INSERT INTO mr_online_cycle_members(launch_id,cycle_id,position,online_session_id) VALUES(?,?,?,?)",
                (launch_id, cycle_id, position, online_id),
            )
        return _read_group(db, site, launch_id, cycle_id, member_count=len(targets))


def _cycle(cycle_id):
    if type(cycle_id) is not str or re.fullmatch(r"[0-9a-f]{32}", cycle_id) is None:
        raise ValueError("canonical Online MR group cycle required")
    return cycle_id


def _read_group(db, site, launch_id, cycle_id, *, member_count):
    rows = db.execute(
        f"""SELECT {_SESSION_COLUMNS},g.cycle_id,g.position
            FROM mr_online_cycle_members AS g LEFT JOIN mr_online_sessions AS m USING(online_session_id)
            WHERE g.launch_id=? AND g.cycle_id=? ORDER BY g.position""", (launch_id, cycle_id),
    ).fetchall()
    if not rows:
        return None
    members = tuple(OnlineMrSession(site.site_id, *row, len(rows)) for row in rows)
    if (tuple(member.group_position for member in members) != tuple(range(1, member_count + 1))
            or any(member.launch_id != launch_id for member in members)
            or len({member.device_id for member in members}) != member_count
            or len({member.address_id for member in members}) != member_count
            or len({member.period_seconds for member in members}) != 1):
        raise ValueError("Online MR group members differ from the original cycle")
    for member in members:
        _validate_target(member.device_id, member.address_id, member.role, member.address, member.period_seconds)
    return members


def _read_cycle(site, *, launch_id, cycle_id, member_count):
    _require_collection_domains(site, "tasks")
    _launch(launch_id)
    _cycle(cycle_id)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _require_schema(db)
        members = (_read_group(db, site, launch_id, cycle_id, member_count=member_count)
                   if _group_schema_ready(db) else None)
    if not site.active():
        raise PermissionError("Online MR group read ended with its lease")
    return members


def read_online_mr_group(site, *, launch_id, cycle_id):
    return _read_cycle(site, launch_id=launch_id, cycle_id=cycle_id, member_count=2)


def read_online_mr_resident_cycle(site, *, launch_id, cycle_id, target_ids, period_seconds):
    """Read only the exact Sessions admitted for a verified resident plan selection."""
    if not 1 <= len(target_ids) <= 2 or type(period_seconds) is not int or not 5 <= period_seconds <= 3600:
        raise ValueError("exact resident Online MR targets and period required")
    expected = tuple((require_id(device_id), require_id(address_id)) for device_id, address_id in target_ids)
    members = _read_cycle(site, launch_id=launch_id, cycle_id=cycle_id, member_count=len(expected))
    if members is not None and (
            tuple((member.device_id, member.address_id) for member in members) != expected
            or any(member.period_seconds != period_seconds for member in members)):
        raise PermissionError("Online MR cycle differs from the original resident plan targets or period")
    return members


def _require_resident_rounds_terminal(tasks, history, site_id, member, source, *, require_no_rounds):
    rounds = tasks.execute(
        """SELECT r.round_number,r.task_id,r.session_id,r.confirmed,a.device_id,a.address_id,a.role
             FROM mr_online_session_rounds AS r LEFT JOIN collection_admissions AS a USING(task_id)
            WHERE r.online_session_id=? ORDER BY r.round_number""",
        (member.online_session_id,),
    )
    endpoint = member.device_id, member.address_id, member.role
    for expected_round, (number, task_id, session_id, confirmed, device_id, address_id, role) in enumerate(rounds, 1):
        if require_no_rounds:
            raise PermissionError("unactivated resident MR cycle has an admitted round")
        if number != expected_round or confirmed != 1 or (device_id, address_id, role) != endpoint:
            raise PermissionError("resident MR cycle has an unconfirmed or different round")
        task = tasks.execute(_COLLECTION_TASK_STATUS_SELECT + " WHERE ca.task_id=?", (task_id,)).fetchone()
        terminal = history.execute(
            """SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                      observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
                 FROM collection_history_index WHERE task_id=?""", (task_id,),
        ).fetchone()
        if (task is None or task[:3] != (task_id, session_id, _OPERATION) or task[11:13] != source
                or _collection_task_status(task).state != _TERMINAL.get(task[4])
                or (task[4] in {"OBSERVED", "RAW_ONLY"} and task[7] is None)
                or terminal != (task_id, session_id, site_id, _OPERATION, *source, *endpoint,
                                task[6], task[4], task[5], *task[7:11])):
            raise PermissionError("resident MR round differs from its Tasks or History terminal evidence")


def require_resident_mr_terminal(site, *, launch_id, cycle_id, targets, period_seconds, source_id, generation_id,
                                 retired_owner_closed=False, require_no_rounds=False):
    """Reconcile the exact persisted cycle after the caller verifies its plan and owner exit."""
    _require_collection_domains(site, "tasks", "history")
    _launch(launch_id)
    _cycle(cycle_id)
    if (type(targets) is not tuple or not 1 <= len(targets) <= 2
            or type(retired_owner_closed) is not bool or type(require_no_rounds) is not bool):
        raise ValueError("one or two exact resident MR endpoints and verified close state required")
    for target in targets:
        if type(target) is not tuple or len(target) != 4:
            raise ValueError("exact resident MR endpoint required")
        _validate_target(*target, period_seconds)
    source = require_id(source_id), require_id(generation_id)
    acceptable = {"STOPPED", "PARTIAL", "FAILED", "ROUND_LIMIT"}
    if require_no_rounds:
        acceptable = {"STOPPED", "FAILED"}
    elif retired_owner_closed:
        acceptable.update({"RUNNING", "DRAIN_UNCONFIRMED"})
    with site.transaction_guard(), closing(site._open("tasks")) as tasks, closing(site._open("history")) as history:
        tasks.execute("BEGIN")
        history.execute("BEGIN")
        _require_schema(tasks)
        members = (_read_group(tasks, site, launch_id, cycle_id, member_count=len(targets))
                   if _group_schema_ready(tasks) else None)
        if members is not None:
            _verify_collection_schema(tasks, "tasks")
            _verify_collection_schema(history, "history")
            for member, endpoint in zip(members, targets, strict=True):
                if ((member.device_id, member.address_id, member.role, member.address) != endpoint
                        or member.period_seconds != period_seconds):
                    raise PermissionError("resident MR cycle differs from its exact plan endpoints or period")
                if (member.state not in acceptable or (member.state == "RUNNING") != (member.closed_at_ns is None)
                        or (member.closed_at_ns is not None and member.closed_at_ns < member.created_at_ns)):
                    raise PermissionError("resident MR session drain is unconfirmed")
                _require_resident_rounds_terminal(tasks, history, site.site_id, member, source,
                                                  require_no_rounds=require_no_rounds)
    if not site.active():
        raise PermissionError("resident MR terminal read ended with its lease")
    return members


def settle_retired_unstarted_resident_mr_cycle(site, *, launch_id, cycle_id, claimed_at_ns, targets, period_seconds):
    """Stop an exact zero-round MR cycle after its retired claim is proved by the caller."""
    _launch(launch_id)
    _cycle(cycle_id)
    claimed_at_ns = require_id(claimed_at_ns)
    if type(targets) is not tuple or not 1 <= len(targets) <= 2:
        raise ValueError("one or two exact retired MR claim targets required")
    for target in targets:
        _validate_target(*target, period_seconds)
    with _tasks_transaction(site) as db:
        _require_schema(db)
        members = (_read_group(db, site, launch_id, cycle_id, member_count=len(targets))
                   if _group_schema_ready(db) else None)
        if members is None:
            raise PermissionError("retired MR claim lacks its exact native Sessions")
        for member, target in zip(members, targets, strict=True):
            if ((member.device_id, member.address_id, member.role, member.address) != target
                    or member.period_seconds != period_seconds or member.created_at_ns < claimed_at_ns
                    or member.state not in {"RUNNING", "STOPPED"}
                    or (member.state == "RUNNING") != (member.closed_at_ns is None)
                    or (member.closed_at_ns is not None and member.closed_at_ns < member.created_at_ns)):
                raise PermissionError("retired MR Session differs from its original claim")
            if db.execute("SELECT 1 FROM mr_online_session_rounds WHERE online_session_id=? LIMIT 1",
                          (member.online_session_id,)).fetchone():
                raise PermissionError("unactivated resident MR claim has an admitted round")
        closed_at_ns = max(time_ns(), *(member.created_at_ns for member in members))
        db.executemany(
            "UPDATE mr_online_sessions SET state='STOPPED',closed_at_ns=? WHERE online_session_id=? AND state='RUNNING'",
            ((closed_at_ns, member.online_session_id) for member in members),
        )


def _read_session(db, site, online_session_id):
    row = db.execute(_session_select(db) + " WHERE m.online_session_id=?", (require_id(online_session_id),)).fetchone()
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


def finish_online_mr_pre_dispatch_failure(site, session: OnlineMrSession, admission: CollectionAdmission, *,
                                         launch_id, error_code):
    """Commit the original no-dispatch failure and its round confirmation together."""
    if (admission.site_id, admission.operation, admission.device_id, admission.address_id, admission.role) != (
        session.site_id, _OPERATION, session.device_id, session.address_id, session.role,
    ):
        raise PermissionError("Online MR preparation failure target differs")
    prepared = _prepare_collection_finish(site, admission, outcome="FAILED", error_code=error_code)
    round_key = (session.online_session_id, admission.task_id, admission.session_id)
    with _tasks_history_transaction(site) as db:
        _require_schema(db)
        current = _require_owned_session(db, site, session, launch_id)
        if current.state not in {"RUNNING", "DRAIN_UNCONFIRMED"}:
            raise PermissionError("Online MR session no longer accepts preparation failure")
        row = db.execute(
            """SELECT t.state,r.confirmed FROM mr_online_session_rounds AS r
               JOIN collection_admissions AS a USING(task_id) JOIN tasks AS t USING(task_id)
               WHERE r.online_session_id=? AND r.task_id=? AND r.session_id=? AND a.started_at_ns IS NULL""",
            round_key,
        ).fetchone()
        if row not in {("ADMITTED", 0), ("FAILED", 1)}:
            raise PermissionError("Online MR preparation failure lacks exact pre-dispatch admission")
        _commit_collection_finish(db, site, admission, **prepared)
        db.execute(
            "UPDATE mr_online_session_rounds SET confirmed=1 WHERE online_session_id=? AND task_id=? AND session_id=?",
            round_key,
        )


def recover_online_mr_pre_dispatch_round(
    site, *, task_id, session_id, current_launch_id, source_id, generation_id,
):
    """Atomically record an old launch's exact pre-dispatch cancellation and round proof."""
    task_id, session_id = require_id(task_id), require_id(session_id)
    current_launch_id = _launch(current_launch_id)
    source_id, generation_id = require_id(source_id), require_id(generation_id)
    with _tasks_history_transaction(site) as db:
        if not _mr_online_session_schema_ready(db):
            return False
        row = db.execute(
            """SELECT r.online_session_id,r.session_id,r.confirmed,m.launch_id,m.state,m.device_id,m.address_id,
                      m.created_at_ns,
                      m.role,a.session_id,a.operation,a.source_id,a.generation_id,a.device_id,a.address_id,a.role,
                      a.outcome,a.fact_count,a.completed_at_ns,a.raw_receipt_sha256,a.raw_file_id,
                      a.receipt_file_id,a.raw_locator,a.error_code,a.started_at_ns,t.state,
                      s.task_id,s.source_id,s.generation_id,
                      h.task_id,h.session_id,h.site_id,h.operation,h.source_id,h.generation_id,h.device_id,
                      h.address_id,h.role,h.observed_at_ns,h.outcome,h.fact_count,h.raw_receipt_sha256,
                      h.raw_file_id,h.receipt_file_id,h.raw_locator
                 FROM mr_online_session_rounds AS r
                 LEFT JOIN mr_online_sessions AS m USING(online_session_id)
                 JOIN collection_admissions AS a USING(task_id) JOIN tasks AS t USING(task_id)
                 LEFT JOIN sessions AS s ON s.session_id=r.session_id
                 LEFT JOIN history_db.collection_history_index AS h USING(task_id)
                WHERE r.task_id=?""",
            (task_id,),
        ).fetchone()
        if row is None:
            return False
        (online_id, bound_session_id, confirmed, old_launch, session_state, device_id, address_id, session_created_at_ns, role,
         admitted_session_id, operation, source, generation, admitted_device, admitted_address, admitted_role, outcome,
         fact_count, completed, raw_receipt, raw_file, receipt_file, raw_locator, stored_error, started, task_state,
         session_task, session_source, session_generation, *history) = row
        if (_launch(old_launch) == current_launch_id or session_state not in {"RUNNING", "DRAIN_UNCONFIRMED"}
                or (bound_session_id, admitted_session_id) != (session_id, session_id) or started is not None
                or operation != _OPERATION or (source, generation) != (source_id, generation_id)
                or (device_id, address_id, role) != (admitted_device, admitted_address, admitted_role)
                or (session_task, session_source, session_generation) != (task_id, source, generation)):
            raise PermissionError("Online MR restart round no longer matches its original admission")
        if task_state == "ADMITTED":
            if confirmed or history[0] is not None or any(value is not None for value in (
                outcome, fact_count, completed, raw_receipt, raw_file, receipt_file, raw_locator, stored_error,
            )):
                raise PermissionError("Online MR pre-dispatch Task has conflicting terminal evidence")
            admission = CollectionAdmission(
                site.site_id, task_id, session_id, operation, source, generation,
                admitted_device, admitted_address, admitted_role,
            )
            prepared = _prepare_collection_finish(
                site, admission, outcome="CANCELLED", error_code=ONLINE_MR_PRE_DISPATCH_RECOVERY_ERROR,
                observed_at_ns=max(time_ns(), session_created_at_ns),
            )
            _commit_collection_finish(db, site, admission, **prepared)
        else:
            if (task_state != "CANCELLED" or outcome != "CANCELLED" or fact_count is not None or completed is None
                    or any(value is not None for value in (raw_receipt, raw_file, receipt_file, raw_locator))
                    or stored_error not in _PRE_DISPATCH_CANCELLATION_REASONS):
                raise PermissionError("Online MR restart Task is not an exact no-Raw pre-dispatch cancellation")
            expected_history = (
                task_id, session_id, site.site_id, operation, source, generation, admitted_device,
                admitted_address, admitted_role, completed, "CANCELLED", None, None, None, None, None,
            )
            if tuple(history) != expected_history:
                raise PermissionError("Online MR pre-dispatch cancellation History readback differs")
            if confirmed:
                return True
        if db.execute(
            "UPDATE mr_online_session_rounds SET confirmed=1 "
            "WHERE online_session_id=? AND task_id=? AND session_id=? AND confirmed=0",
            (online_id, task_id, session_id),
        ).rowcount != 1:
            raise PermissionError("Online MR pre-dispatch round binding changed during recovery")
    return True


def read_online_mr_pre_dispatch_recovery_candidates(site, *, current_launch_id, source_id, generation_id, after_task_id=0, limit=64):
    """Page only old-launch, no-Raw cancellations left unconfirmed by an earlier runtime."""
    _require_collection_domains(site, "tasks")
    current_launch_id = _launch(current_launch_id)
    source_id, generation_id = require_id(source_id), require_id(generation_id)
    if type(after_task_id) is not int or after_task_id < 0 or type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError("bounded Online MR pre-dispatch recovery page required")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        if not _mr_online_session_schema_ready(db):
            return ()
        rows = db.execute(
            """SELECT r.task_id,r.session_id FROM mr_online_session_rounds AS r
                 JOIN mr_online_sessions AS m USING(online_session_id)
                 JOIN collection_admissions AS a USING(task_id) JOIN tasks AS t USING(task_id)
                WHERE r.confirmed=0 AND r.task_id>? AND m.launch_id<>? AND m.state IN ('RUNNING','DRAIN_UNCONFIRMED')
                  AND a.operation=? AND a.source_id=? AND a.generation_id=? AND t.state='CANCELLED'
                  AND a.outcome='CANCELLED' AND a.error_code IN (?,?) AND a.started_at_ns IS NULL
                  AND a.fact_count IS NULL AND a.raw_receipt_sha256 IS NULL AND a.raw_file_id IS NULL
                  AND a.receipt_file_id IS NULL AND a.raw_locator IS NULL
                ORDER BY r.task_id LIMIT ?""",
            (after_task_id, current_launch_id, _OPERATION, source_id, generation_id,
             *_PRE_DISPATCH_CANCELLATION_REASONS, limit),
        ).fetchall()
    if not site.active():
        raise PermissionError("Online MR recovery page ended with its Tasks lease")
    return tuple(rows)


def read_online_mr_dispatched_recovery_candidates(site, *, current_launch_id, source_id, generation_id, after_task_id, limit):
    """Find exact old Online MR rounds that started without committing a terminal result."""
    _require_collection_domains(site, "tasks")
    if type(after_task_id) is not int or after_task_id < 0 or type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError("bounded Online MR dispatch recovery page required")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        if not _mr_online_session_schema_ready(db):
            return ()
        rows = db.execute(
            _DISPATCHED_ROUND_SELECT + """ AND r.task_id>? AND m.launch_id<>? AND a.source_id=? AND a.generation_id=?
                                          ORDER BY r.task_id LIMIT ?""",
            (after_task_id, _launch(current_launch_id), require_id(source_id), require_id(generation_id), limit),
        ).fetchall()
    if not site.active():
        raise PermissionError("Online MR dispatch recovery page ended with its Tasks lease")
    return tuple(OnlineMrDispatchedRound(*row[:6], CollectionAdmission(site.site_id, *row[6:])) for row in rows)


def finish_retired_online_mr_dispatched_round(site, candidate: OnlineMrDispatchedRound, *, current_launch_id,
                                             projection=None):
    """Commit the original round while the caller holds exact launch and Raw proof."""
    admission = candidate.admission
    if _launch(candidate.launch_id) == _launch(current_launch_id):
        raise PermissionError("Online MR dispatch recovery requires a retired launch")
    if projection is None:
        prepared = _prepare_collection_finish(
            site, admission, outcome="FAILED", error_code="RETIRED_LAUNCH_CLOSED_WITHOUT_RAW",
            observed_at_ns=max(time_ns(), candidate.started_at_ns or candidate.admitted_at_ns),
        )
    else:
        from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import ApprovedMrMeshProjection

        if type(projection) is not ApprovedMrMeshProjection or candidate.task_state != "RUNNING":
            raise PermissionError("retired Online MR Raw requires the original started command")
        slot = projection.slot
        target = slot.target
        if ((slot.operation, slot.task_id, slot.session_id, slot.address, slot.sequence,
             target.site_id, target.device_id, target.address_id, target.role,
             target.source.source_id, target.source.generation_id)
                != (_OPERATION, admission.task_id, admission.session_id, candidate.address, 1,
                    site.site_id, admission.device_id, admission.address_id, admission.role,
                    admission.source_id, admission.generation_id)
                or projection.received_ns is None or projection.received_ns < candidate.started_at_ns):
            raise PermissionError("retired Online MR Raw differs from the original session")
        prepared = _prepare_collection_finish(
            site, admission, outcome="RAW_ONLY", error_code="RETIRED_LAUNCH_CLOSED_WITH_RAW",
            observed_at_ns=projection.received_ns, raw_receipt_sha256=projection.receipt_sha256,
            raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
            raw_locator=f"mr_mesh_link/session-{admission.session_id}/1.raw",
        )
    with _tasks_history_transaction(site) as db:
        _require_schema(db)
        row = db.execute(_DISPATCHED_ROUND_SELECT + " AND r.task_id=?", (admission.task_id,)).fetchone()
        if row is None or OnlineMrDispatchedRound(*row[:6], CollectionAdmission(site.site_id, *row[6:])) != candidate:
            raise PermissionError("Online MR dispatched round changed during recovery")
        if db.execute(
            """SELECT 1 FROM history_db.collection_history_index WHERE task_id=?
               UNION ALL SELECT 1 FROM history_db.mr_mesh_link_observations WHERE session_id=? LIMIT 1""",
            (admission.task_id, admission.session_id),
        ).fetchone() is not None:
            raise PermissionError("Online MR dispatched round already has conflicting History")
        _commit_collection_finish(db, site, admission, **prepared)
        if db.execute(
            """UPDATE mr_online_session_rounds SET confirmed=1
                WHERE online_session_id=? AND task_id=? AND session_id=? AND confirmed=0""",
            (candidate.online_session_id, admission.task_id, admission.session_id),
        ).rowcount != 1:
            raise PermissionError("Online MR dispatched round changed before confirmation")


def read_online_mr_terminal_recovery_candidates(site, *, current_launch_id, source_id, generation_id, after_task_id, limit):
    """Find old local rounds whose Tasks commit may have preceded round confirmation."""
    _require_collection_domains(site, "tasks")
    current_launch_id = _launch(current_launch_id)
    source_id, generation_id = require_id(source_id), require_id(generation_id)
    if type(after_task_id) is not int or after_task_id < 0 or type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError("bounded Online MR terminal recovery page required")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        if not _mr_online_session_schema_ready(db):
            return ()
        rows = db.execute(
            """SELECT r.task_id,r.session_id,r.online_session_id,m.launch_id,m.address FROM mr_online_session_rounds AS r
                 JOIN mr_online_sessions AS m USING(online_session_id)
                 JOIN collection_admissions AS a USING(task_id) JOIN tasks AS t USING(task_id)
                WHERE r.confirmed=0 AND r.task_id>? AND m.launch_id<>? AND m.state IN ('RUNNING','DRAIN_UNCONFIRMED')
                  AND a.operation=? AND a.source_id=? AND a.generation_id=?
                  AND ((t.state,a.outcome) IN (('COMPLETED','OBSERVED'),('RAW_ONLY','RAW_ONLY'))
                    OR ((t.state,a.outcome)=('FAILED','FAILED') AND a.fact_count IS NULL
                        AND a.raw_receipt_sha256 IS NOT NULL AND a.error_code GLOB ?)
                    OR ((t.state,a.outcome) IN (('FAILED','FAILED'),('CANCELLED','CANCELLED'))
                        AND a.started_at_ns BETWEEN a.admitted_at_ns AND a.completed_at_ns
                        AND a.error_code NOT IN (?,?) AND a.fact_count IS NULL
                        AND a.raw_receipt_sha256 IS NULL AND a.raw_file_id IS NULL
                        AND a.receipt_file_id IS NULL AND a.raw_locator IS NULL))
                ORDER BY r.task_id LIMIT ?""",
            (after_task_id, current_launch_id, _OPERATION, source_id, generation_id,
             _HOST_CLOSE_CONFIRMED_PREFIX + "*", *_PRE_DISPATCH_CANCELLATION_REASONS, limit),
        ).fetchall()
    if not site.active():
        raise PermissionError("Online MR recovery page ended with its Tasks lease")
    return tuple(rows)


def confirm_recovered_online_mr_terminal_round(
    site, online_session_id, history: CollectionHistoryItem, *, current_launch_id, source_id, generation_id,
    observed_address=None, failed_raw=None, closed_launch_id=None,
):
    """Recheck the exact verified proof before changing only the round flag."""
    if (history.operation != _OPERATION or history.outcome not in _TERMINAL
            or (history.site_id, history.source_id, history.generation_id) != (site.site_id, source_id, generation_id)):
        raise PermissionError("Online MR terminal proof is out of recovery scope")
    with _tasks_history_transaction(site) as db:
        _require_schema(db)
        indexed = db.execute(
            """SELECT h.task_id,h.session_id,h.site_id,h.operation,h.source_id,h.generation_id,h.device_id,
                      h.address_id,h.role,h.observed_at_ns,h.outcome,h.fact_count,h.raw_receipt_sha256,
                      h.raw_file_id,h.receipt_file_id,h.raw_locator,m.address,a.error_code,m.launch_id,
                      a.admitted_at_ns,a.started_at_ns
                 FROM mr_online_session_rounds AS r JOIN mr_online_sessions AS m USING(online_session_id)
                 JOIN collection_admissions AS a USING(task_id) JOIN tasks AS t USING(task_id)
                 JOIN sessions AS s ON s.session_id=r.session_id AND s.task_id=r.task_id
                 JOIN history_db.collection_history_index AS h ON h.task_id=r.task_id
                WHERE r.online_session_id=? AND r.task_id=? AND r.session_id=? AND r.confirmed=0
                  AND m.launch_id<>? AND m.state IN ('RUNNING','DRAIN_UNCONFIRMED')
                  AND (m.device_id,m.address_id,m.role)=(a.device_id,a.address_id,a.role)
                  AND (a.source_id,a.generation_id)=(s.source_id,s.generation_id)
                  AND a.session_id=r.session_id AND t.state=?
                  AND (a.session_id,a.operation,a.source_id,a.generation_id,a.device_id,a.address_id,a.role,
                       a.completed_at_ns,a.outcome,a.fact_count,a.raw_receipt_sha256,a.raw_file_id,
                       a.receipt_file_id,a.raw_locator)
                   IS (h.session_id,h.operation,h.source_id,h.generation_id,h.device_id,h.address_id,h.role,
                       h.observed_at_ns,h.outcome,h.fact_count,h.raw_receipt_sha256,h.raw_file_id,
                       h.receipt_file_id,h.raw_locator)""",
            (require_id(online_session_id), history.task_id, history.session_id, _launch(current_launch_id),
             _TERMINAL[history.outcome]),
        ).fetchone()
        if indexed is None or CollectionHistoryItem(*indexed[:-5]) != history:
            raise PermissionError("Online MR terminal proof or round binding changed during recovery")
        historical_address, error_code, launch_id, admitted_at, started_at = indexed[-5:]
        if closed_launch_id is not None:
            if (closed_launch_id != launch_id or observed_address != historical_address or failed_raw is not None
                    or history.outcome not in {"FAILED", "CANCELLED"} or not error_code
                    or error_code in _PRE_DISPATCH_CANCELLATION_REASONS
                    or started_at is None or not admitted_at <= started_at <= history.observed_at_ns
                    or any(value is not None for value in (history.fact_count, history.raw_receipt_sha256,
                                                           history.raw_file_id, history.receipt_file_id, history.raw_locator))
                    or db.execute("SELECT 1 FROM history_db.mr_mesh_link_observations WHERE session_id=? LIMIT 1",
                                  (history.session_id,)).fetchone() is not None):
                raise PermissionError("Online MR closed failed round differs from its exact empty evidence")
        elif history.outcome == "FAILED":
            if failed_raw is None:
                raise PermissionError("Online MR failed round recovery requires committed Raw")
            raw, receipt = failed_raw
            _require_failed_online_mr_evidence(history, error_code, historical_address, raw=raw, receipt=receipt)
        elif history.outcome == "CANCELLED" or observed_address != historical_address:
            raise PermissionError("Online MR terminal proof differs from the original session address")
        if db.execute(
            "UPDATE mr_online_session_rounds SET confirmed=1 "
            "WHERE online_session_id=? AND task_id=? AND session_id=? AND confirmed=0",
            (online_session_id, history.task_id, history.session_id),
        ).rowcount != 1:
            raise PermissionError("Online MR terminal recovery round changed before confirmation")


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
        if current.state != "RUNNING" and not (current.state == "DRAIN_UNCONFIRMED" and state in {"PARTIAL", "FAILED"}):
            raise PermissionError("Online MR session already closed")
        if state != "DRAIN_UNCONFIRMED" and db.execute(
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
    scope = " WHERE (m.launch_id<>? OR m.state<>'RUNNING')"
    params = [launch_id]
    if before_id is not None:
        scope += " AND m.online_session_id<?"
        params.append(require_id(before_id))
    params.append(limit + 1)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _require_schema(db)
        rows = db.execute(_session_select(db) + scope + " ORDER BY m.online_session_id DESC LIMIT ?", params).fetchall()
    if not site.active():
        raise PermissionError("Online MR session history read ended with its lease")
    items = tuple(OnlineMrSession(site.site_id, *row) for row in rows[:limit])
    return items, items[-1].online_session_id if len(rows) > limit else None
