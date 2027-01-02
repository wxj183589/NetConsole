"""Non-enabled Deep MR Tasks binding prototype, not a Product upgrade.

Caller owns the transaction and existing owner lock. Only relationships and
stop intent are recorded; no sample, receipt, dispatch or drain evidence.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import re
import sqlite3

from netconsole.core.v2_integer_identity import require_id

DDL = """CREATE TABLE deep_mr_work_bindings (
    work_unit_id TEXT PRIMARY KEY CHECK(length(work_unit_id)=32 AND work_unit_id NOT GLOB '*[^0-9a-f]*'),
    online_session_id INTEGER NOT NULL REFERENCES mr_online_sessions(online_session_id),
    probe_task_id INTEGER NOT NULL UNIQUE,
    probe_session_id INTEGER NOT NULL UNIQUE,
    mr_task_id INTEGER UNIQUE,
    mr_session_id INTEGER UNIQUE,
    stop_id TEXT CHECK(stop_id IS NULL OR (length(stop_id)=32 AND stop_id NOT GLOB '*[^0-9a-f]*')),
    revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0),
    FOREIGN KEY(probe_task_id,probe_session_id) REFERENCES sessions(task_id,session_id),
    FOREIGN KEY(mr_task_id,mr_session_id) REFERENCES sessions(task_id,session_id),
    CHECK((mr_task_id IS NULL)=(mr_session_id IS NULL)),
    CHECK(mr_task_id IS NULL OR (mr_task_id<>probe_task_id AND mr_session_id<>probe_session_id))
) STRICT, WITHOUT ROWID"""


@dataclass(frozen=True, slots=True)
class DeepMrWorkBinding:
    work_unit_id: str
    online_session_id: int
    probe_task_id: int
    probe_session_id: int
    mr_task_id: int | None
    mr_session_id: int | None
    stop_id: str | None
    revision: int


def _token(value):
    if type(value) is not str or re.fullmatch(r"[a-f0-9]{32}", value) is None:
        raise ValueError("exact work/launch/stop identity required")


@contextmanager
def _atomic(db):
    if not db.in_transaction or db.execute("PRAGMA foreign_keys").fetchone() != (1,):
        raise ValueError("caller-owned transaction with foreign keys required")
    db.execute("SAVEPOINT deep_mr_binding")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK TO deep_mr_binding")
        db.execute("RELEASE deep_mr_binding")
        raise
    else:
        db.execute("RELEASE deep_mr_binding")


def create_binding_schema(db):
    """Explicit fresh-fixture provisioning only; never called by startup."""
    with _atomic(db):
        db.execute("CREATE UNIQUE INDEX deep_mr_exact_session ON sessions(task_id,session_id)")
        db.execute(DDL)
        for statement in _trigger_ddl():
            db.execute(statement)


def _trigger_ddl():
    for event, exclusion in (("INSERT", ""),
                             ("UPDATE OF work_unit_id,online_session_id,probe_task_id,probe_session_id,mr_task_id,mr_session_id",
                              " AND b.work_unit_id<>OLD.work_unit_id")):
        name = "insert" if event == "INSERT" else "update"
        yield f"""CREATE TRIGGER deep_mr_binding_{name} BEFORE {event}
            ON deep_mr_work_bindings BEGIN
            SELECT RAISE(ABORT,'Deep MR child reused across work or role') WHERE EXISTS (
                SELECT 1 FROM deep_mr_work_bindings b WHERE (
                    b.probe_task_id IN (NEW.probe_task_id,NEW.mr_task_id)
                    OR b.mr_task_id IN (NEW.probe_task_id,NEW.mr_task_id)
                    OR b.probe_session_id IN (NEW.probe_session_id,NEW.mr_session_id)
                    OR b.mr_session_id IN (NEW.probe_session_id,NEW.mr_session_id)
                ){exclusion});
            SELECT RAISE(ABORT,'Deep MR probe admission mismatch') WHERE NOT EXISTS (
                SELECT 1 FROM collection_admissions a
                JOIN sessions s ON (s.task_id,s.session_id)=(a.task_id,a.session_id)
                JOIN mr_online_sessions m ON m.online_session_id=NEW.online_session_id
                WHERE (a.task_id,a.session_id)=(NEW.probe_task_id,NEW.probe_session_id)
                  AND a.operation='QUICK_PING'
                  AND (a.device_id,a.address_id,a.role)=(m.device_id,m.address_id,m.role)
                  AND (a.source_id,a.generation_id)=(s.source_id,s.generation_id));
            SELECT RAISE(ABORT,'Deep MR round admission mismatch') WHERE NEW.mr_task_id IS NOT NULL
                AND NOT EXISTS (
                SELECT 1 FROM collection_admissions a
                JOIN sessions s ON (s.task_id,s.session_id)=(a.task_id,a.session_id)
                JOIN mr_online_session_rounds r ON (r.task_id,r.session_id)=(a.task_id,a.session_id)
                JOIN mr_online_sessions m ON m.online_session_id=r.online_session_id
                JOIN collection_admissions p ON
                    (p.task_id,p.session_id)=(NEW.probe_task_id,NEW.probe_session_id)
                WHERE (a.task_id,a.session_id)=(NEW.mr_task_id,NEW.mr_session_id)
                  AND r.online_session_id=NEW.online_session_id AND a.operation='MR_MESH_LINK'
                  AND (a.device_id,a.address_id,a.role)=(m.device_id,m.address_id,m.role)
                  AND (a.source_id,a.generation_id)=(s.source_id,s.generation_id)
                  AND (a.source_id,a.generation_id)=(p.source_id,p.generation_id));
            END"""


def _require_binding_capability(db):
    """Version-1 exact capability; never repair or adopt same-named objects."""
    with sqlite3.connect(":memory:") as expected:
        expected.execute("CREATE TABLE sessions(task_id INTEGER,session_id INTEGER)")
        expected.execute("CREATE UNIQUE INDEX deep_mr_exact_session ON sessions(task_id,session_id)")
        expected.execute(DDL)
        for statement in _trigger_ddl():
            expected.execute(statement)
        query = ("SELECT type,name,tbl_name,sql FROM sqlite_schema WHERE "
                 "name IN ('deep_mr_work_bindings','deep_mr_exact_session',"
                 "'deep_mr_binding_insert','deep_mr_binding_update') "
                 "OR tbl_name='deep_mr_work_bindings' ORDER BY type,name")
        if db.execute(query).fetchall() != expected.execute(query).fetchall():
            raise ValueError("complete exact Deep MR binding capability required")


def read_work_binding(db, work_unit_id):
    _token(work_unit_id)
    row = db.execute("SELECT work_unit_id,online_session_id,probe_task_id,probe_session_id,"
                     "mr_task_id,mr_session_id,stop_id,revision FROM deep_mr_work_bindings "
                     "WHERE work_unit_id=?", (work_unit_id,)).fetchone()
    if row is None:
        raise LookupError("Deep MR work not found")
    return DeepMrWorkBinding(*row)


def _session(db, online_session_id, launch_id):
    require_id(online_session_id)
    _token(launch_id)
    row = db.execute("SELECT launch_id,device_id,address_id,role,state FROM mr_online_sessions "
                     "WHERE online_session_id=?", (online_session_id,)).fetchone()
    if row is None or row[0] != launch_id or row[4] != "RUNNING":
        raise ValueError("original running Online MR session required")
    return row[1:4]


def _task(db, task_id, session_id, operation, target, *, require_admitted=True):
    require_id(task_id)
    require_id(session_id)
    row = db.execute("SELECT a.operation,a.device_id,a.address_id,a.role,a.source_id,a.generation_id,"
                     "s.source_id,s.generation_id,t.state FROM collection_admissions a "
                     "JOIN sessions s ON (s.task_id,s.session_id)=(a.task_id,a.session_id) "
                     "JOIN tasks t ON t.task_id=a.task_id WHERE a.task_id=? AND a.session_id=?",
                     (task_id, session_id)).fetchone()
    if (row is None or row[:4] != (operation, *target) or row[4:6] != row[6:8]
            or (require_admitted and row[8] != "ADMITTED")):
        raise ValueError("exact undispatched child admission required")
    return row[4:6]


def bind_probe(db, *, work_unit_id, online_session_id, launch_id, task_id, session_id):
    """Use in the probe admission transaction before dispatch, not afterwards."""
    _token(work_unit_id)
    with _atomic(db):
        _require_binding_capability(db)
        target = _session(db, online_session_id, launch_id)
        _task(db, task_id, session_id, "QUICK_PING", target)
        old = db.execute("SELECT 1 FROM deep_mr_work_bindings WHERE work_unit_id=?", (work_unit_id,)).fetchone()
        if old is not None:
            bound = read_work_binding(db, work_unit_id)
            if ((bound.online_session_id, bound.probe_task_id, bound.probe_session_id)
                    != (online_session_id, task_id, session_id) or bound.stop_id is not None):
                raise ValueError("work already bound or stopped")
            return bound
        db.execute("INSERT INTO deep_mr_work_bindings(work_unit_id,online_session_id,probe_task_id,probe_session_id) "
                   "VALUES (?,?,?,?)", (work_unit_id, online_session_id, task_id, session_id))
        return read_work_binding(db, work_unit_id)


def bind_mr(db, *, work_unit_id, launch_id, expected_revision, task_id, session_id):
    """Use in MR round admission transaction; does not authorize dispatch."""
    require_id(task_id)
    require_id(session_id)
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("nonnegative revision required")
    with _atomic(db):
        _require_binding_capability(db)
        bound = read_work_binding(db, work_unit_id)
        target = _session(db, bound.online_session_id, launch_id)
        source = _task(db, task_id, session_id, "MR_MESH_LINK", target)
        probe_source = db.execute("SELECT source_id,generation_id FROM collection_admissions "
                                  "WHERE task_id=? AND session_id=?",
                                  (bound.probe_task_id, bound.probe_session_id)).fetchone()
        member = db.execute("SELECT 1 FROM mr_online_session_rounds WHERE online_session_id=? "
                            "AND task_id=? AND session_id=?",
                            (bound.online_session_id, task_id, session_id)).fetchone()
        if source != probe_source or member is None:
            raise ValueError("MR round/source belongs to different work")
        if bound.stop_id is not None or bound.revision != expected_revision or bound.mr_task_id is not None:
            raise ValueError("work stopped, revision changed or MR already bound")
        db.execute("UPDATE deep_mr_work_bindings SET mr_task_id=?,mr_session_id=?,revision=revision+1 "
                   "WHERE work_unit_id=? AND revision=? AND stop_id IS NULL AND mr_task_id IS NULL",
                   (task_id, session_id, work_unit_id, expected_revision))
        return read_work_binding(db, work_unit_id)


def request_work_stop(db, *, work_unit_id, expected_revision, stop_id):
    """CAS stop intent only; no terminal/Raw/process claims.

    Capability damage rejects durable success. The owner must still stop its
    native resources safely; this database API does not control that action.
    """
    _token(stop_id)
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("nonnegative revision required")
    with _atomic(db):
        _require_binding_capability(db)
        bound = read_work_binding(db, work_unit_id)
        if bound.stop_id == stop_id:
            return bound
        if bound.stop_id is not None or bound.revision != expected_revision:
            raise ValueError("stop identity or work revision changed")
        db.execute("UPDATE deep_mr_work_bindings SET stop_id=?,revision=revision+1 "
                   "WHERE work_unit_id=? AND revision=? AND stop_id IS NULL",
                   (stop_id, work_unit_id, expected_revision))
        return read_work_binding(db, work_unit_id)


def read_verified_work_binding(db, work_unit_id, *, online_session_id, launch_id,
                               device_id, address_id, role, source_id, generation_id):
    """Read exact upstream relationships in the caller's existing transaction.

    Expected identities come from the caller's retained native scope, not from
    this row or Renderer. Accepts running/terminal children and closed sessions;
    verifies relationships only, never dispatch, sample, Raw or close success.
    Failure must not prevent the owner's independent native safety stop.
    No transaction, repair, commit or authority mutation is performed here.
    """
    if not db.in_transaction:
        raise ValueError("caller-owned read transaction required")
    for value in (online_session_id, device_id, address_id, source_id, generation_id):
        require_id(value)
    _token(launch_id)
    if role not in ("PRIMARY", "BACKUP"):
        raise ValueError("exact original role required")
    _require_binding_capability(db)
    bound = read_work_binding(db, work_unit_id)
    if bound.online_session_id != online_session_id:
        raise ValueError("original Online MR binding differs")
    session = db.execute("SELECT launch_id,device_id,address_id,role FROM mr_online_sessions "
                         "WHERE online_session_id=?", (online_session_id,)).fetchone()
    target = (device_id, address_id, role)
    if session != (launch_id, *target):
        raise ValueError("original Online MR scope differs")
    expected_source = (source_id, generation_id)
    if _task(db, bound.probe_task_id, bound.probe_session_id, "QUICK_PING", target,
             require_admitted=False) != expected_source:
        raise ValueError("original probe source differs")
    if bound.mr_task_id is not None:
        if _task(db, bound.mr_task_id, bound.mr_session_id, "MR_MESH_LINK", target,
                 require_admitted=False) != expected_source:
            raise ValueError("original MR source differs")
        if db.execute("SELECT 1 FROM mr_online_session_rounds WHERE online_session_id=? "
                      "AND task_id=? AND session_id=?",
                      (online_session_id, bound.mr_task_id, bound.mr_session_id)).fetchone() is None:
            raise ValueError("original MR round differs")
    return bound
