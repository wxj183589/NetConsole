"""Integer-only TEST Quick Ping admission over the V2 authority stores."""

from contextlib import closing
from dataclasses import dataclass

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import IntegerSite


LOOPBACK = "127.0.0.1"
_ROLES = frozenset({"PRIMARY", "BACKUP"})


@dataclass(frozen=True, slots=True)
class IntegerQuickPingRequest:
    site_id: int
    task_id: int
    session_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str

    def __post_init__(self) -> None:
        for value in (
            self.site_id, self.task_id, self.session_id, self.source_id,
            self.generation_id, self.device_id, self.address_id,
        ):
            require_id(value)
        if type(self.role) is not str or self.role not in _ROLES:
            raise ValueError("Quick Ping requires an explicit management address role")


@dataclass(frozen=True, slots=True)
class IntegerQuickPingTarget:
    site_id: int
    task_id: int
    session_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str
    address: str

    def __post_init__(self) -> None:
        for value in (
            self.site_id, self.task_id, self.session_id, self.source_id,
            self.generation_id, self.device_id, self.address_id,
        ):
            require_id(value)
        if type(self.role) is not str or self.role not in _ROLES or self.address != LOOPBACK:
            raise ValueError("Quick Ping target is outside the TEST loopback scope")


TEST_ADMITTED = "ADMITTED"
TEST_RUNNING = "QUICK_PING_TEST_RUNNING"
TEST_COMPLETED = "QUICK_PING_TEST_COMPLETED"
TEST_CANCELLED = "QUICK_PING_TEST_CANCELLED"
TEST_FAILED = "QUICK_PING_TEST_FAILED"


def _require_scope(site, request):
    if type(site) is not IntegerSite or type(request) is not IntegerQuickPingRequest or request.site_id != site.site_id:
        raise PermissionError("Quick Ping requires the same admitted integer TEST site")


def _task_session(tasks, request, state):
    row = tasks.execute(
        """SELECT 1 FROM tasks t JOIN sessions s ON s.task_id=t.task_id
           WHERE t.task_id=? AND s.session_id=? AND t.state=? AND s.source_id=? AND s.generation_id=?
             AND NOT EXISTS (SELECT 1 FROM sessions o WHERE o.task_id=t.task_id AND o.session_id<>s.session_id)""",
        (request.task_id, request.session_id, state, request.source_id, request.generation_id),
    ).fetchone()
    if row != (1,):
        raise PermissionError("Quick Ping requires the matching single-session task in the required TEST state")


def _static_target(site, request):
    # One Static read snapshot; a historical generation is not capture authority.
    with closing(site._open("static")) as db:
        row = db.execute(
            """SELECT a.address FROM devices d JOIN management_addresses a ON a.device_id=d.device_id
               WHERE d.device_id=? AND d.retired=0 AND a.address_id=? AND a.role=? AND a.address=?
                 AND EXISTS (SELECT 1 FROM source_device_bindings b
                    WHERE b.source_id=? AND b.generation_id=? AND b.device_id=d.device_id
                      AND b.generation_id=(SELECT MAX(g.generation_id) FROM source_generations g WHERE g.source_id=b.source_id))""",
            (request.device_id, request.address_id, request.role, LOOPBACK, request.source_id, request.generation_id),
        ).fetchone()
    if row != (LOOPBACK,):
        raise PermissionError("Quick Ping target is not the authorized TEST loopback address of the current source generation")
    return IntegerQuickPingTarget(
        request.site_id, request.task_id, request.session_id, request.source_id,
        request.generation_id, request.device_id, request.address_id, request.role, row[0],
    )


def resolve_integer_quick_ping_target(site, request):
    """Read-only preview, not a reservation or permission to spawn."""
    _require_scope(site, request)
    with closing(site._open("tasks")) as db:
        _task_session(db, request, TEST_ADMITTED)
    return _static_target(site, request)


def reserve_integer_quick_ping_target(site, request):
    """Consume the one eligible task/session before any Raw creation or spawn."""
    _require_scope(site, request)
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _task_session(db, request, TEST_ADMITTED)
        target = _static_target(site, request)
        _transition(db, request, TEST_ADMITTED, TEST_RUNNING)
    return target


def _transition(db, request, before, after):
    if db.execute("UPDATE tasks SET state=? WHERE task_id=? AND state=?", (after, request.task_id, before)).rowcount != 1:
        raise PermissionError("Quick Ping TEST task claim was lost")


def require_running_integer_quick_ping_target(site, request, target):
    _require_scope(site, request)
    with closing(site._open("tasks")) as db:
        _task_session(db, request, TEST_RUNNING)
    if _static_target(site, request) != target:
        raise PermissionError("Quick Ping target changed after its persisted claim")


def finish_integer_quick_ping_target(site, request, state):
    if state not in {TEST_COMPLETED, TEST_CANCELLED, TEST_FAILED}:
        raise ValueError("unsupported Quick Ping TEST terminal state")
    _require_scope(site, request)
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _task_session(db, request, TEST_RUNNING)
        _transition(db, request, TEST_RUNNING, state)


def require_integer_quick_ping_task(site, target, state):
    if type(target) is not IntegerQuickPingTarget:
        raise ValueError("Quick Ping requires an integer TEST target")
    request = IntegerQuickPingRequest(
        target.site_id, target.task_id, target.session_id, target.source_id,
        target.generation_id, target.device_id, target.address_id, target.role,
    )
    _require_scope(site, request)
    with closing(site._open("tasks")) as db:
        _task_session(db, request, state)


def _require_facts_schema(db):
    # Named version belongs to History only. Never auto-create, migrate or
    # rebuild another site's History from an acquisition/read path.
    schema = db.execute(
        "SELECT ncol,strict FROM pragma_table_list WHERE schema='main' AND name='quick_ping_test_samples_v1'"
    ).fetchone()
    names = (
        "session_id", "receipt_sequence", "task_id", "source_id", "generation_id", "device_id", "address_id",
        "role", "receipt_digest", "received_at", "probe_sequence", "reply", "rtt_ms",
    )
    types = ("INTEGER",) * 7 + ("TEXT",) * 3 + ("INTEGER", "INTEGER", "REAL")
    definition = db.execute(
        "SELECT name,type,[notnull],pk,hidden FROM pragma_table_xinfo('quick_ping_test_samples_v1') ORDER BY cid"
    ).fetchall()
    expected = [(name, kind, int(i < 12), (i + 1) if i < 2 else 0, 0)
                for i, (name, kind) in enumerate(zip(names, types, strict=True))]
    if schema != (13, 1) or definition != expected:
        raise ValueError("integer Quick Ping History feature is not initialized")


def require_integer_quick_ping_facts_schema(site):
    with closing(site._open("history")) as db:
        _require_facts_schema(db)


def _scope_values(target):
    return (target.task_id, target.source_id, target.generation_id, target.device_id, target.address_id, target.role)


def publish_integer_quick_ping_facts(site, target, facts):
    require_integer_quick_ping_task(site, target, TEST_RUNNING)
    if len(facts) != 3:
        raise ValueError("integer Quick Ping fact batch exceeds its bounds")
    with closing(site._open("history", writable=True)) as db, db:
        _require_facts_schema(db)
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        db.executemany(
            "INSERT INTO quick_ping_test_samples_v1 "
            "(session_id,receipt_sequence,task_id,source_id,generation_id,device_id,address_id,role,"
            "receipt_digest,received_at,probe_sequence,reply,rtt_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ((target.session_id, row[0], *_scope_values(target), *row[1:]) for row in facts),
        )


def read_integer_quick_ping_facts(site, target):
    require_integer_quick_ping_task(site, target, TEST_COMPLETED)
    with closing(site._open("history")) as db:
        _require_facts_schema(db)
        rows = db.execute(
            "SELECT task_id,source_id,generation_id,device_id,address_id,role,"
            "receipt_sequence,receipt_digest,received_at,probe_sequence,reply,rtt_ms "
            "FROM quick_ping_test_samples_v1 WHERE session_id=? ORDER BY receipt_sequence LIMIT 4",
            (target.session_id,),
        ).fetchall()
    if len(rows) != 3 or any(row[:6] != _scope_values(target) for row in rows):
        raise ValueError("integer Quick Ping durable Facts scope or batch is incomplete")
    return tuple(row[6:] for row in rows)
