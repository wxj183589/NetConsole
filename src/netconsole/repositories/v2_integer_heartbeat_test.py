"""Integer TEST Heartbeat admission, separate from Quick Ping and the UUID collector."""

from contextlib import closing
from dataclasses import astuple, dataclass
from enum import StrEnum

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import IntegerSite

HEARTBEAT_TEST_LOOPBACK = "127.0.0.1"


class HeartbeatClaim(StrEnum):
    ADMITTED = "HEARTBEAT_TEST_ADMITTED"
    RUNNING = "HEARTBEAT_TEST_RUNNING"
    COMPLETED = "HEARTBEAT_TEST_COMPLETED"
    CANCELLED = "HEARTBEAT_TEST_CANCELLED"
    FAILED = "HEARTBEAT_TEST_FAILED"


@dataclass(frozen=True, slots=True)
class IntegerHeartbeatTestScope:
    site_id: int
    task_id: int
    session_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    role: str

    def __post_init__(self):
        for value in astuple(self)[:-1]:
            require_id(value)
        if type(self.role) is not str or self.role not in ("PRIMARY", "BACKUP"):
            raise ValueError("Heartbeat requires a registered address role")


def _scope(site: IntegerSite, scope: IntegerHeartbeatTestScope) -> None:
    if type(site) is not IntegerSite or type(scope) is not IntegerHeartbeatTestScope or site.site_id != scope.site_id:
        raise PermissionError("Heartbeat requires the admitted integer TEST site")


def _require_task(db, scope: IntegerHeartbeatTestScope, state: HeartbeatClaim) -> None:
    row = db.execute(
        """SELECT 1 FROM tasks t JOIN sessions s ON s.task_id=t.task_id
           WHERE t.task_id=? AND s.session_id=? AND t.state=? AND s.source_id=? AND s.generation_id=?
             AND NOT EXISTS (SELECT 1 FROM sessions other WHERE other.task_id=t.task_id AND other.session_id<>s.session_id)""",
        (scope.task_id, scope.session_id, state, scope.source_id, scope.generation_id),
    ).fetchone()
    if row != (1,):
        raise PermissionError("Heartbeat requires its single matching task/session in the required TEST state")


def _require_current_target(site: IntegerSite, scope: IntegerHeartbeatTestScope) -> None:
    with closing(site._open("static")) as db:
        row = db.execute(
            """SELECT 1 FROM devices d JOIN management_addresses a ON a.device_id=d.device_id
               WHERE d.device_id=? AND d.retired=0 AND a.address_id=? AND a.role=? AND a.address=?
                 AND EXISTS (SELECT 1 FROM source_device_bindings b
                    WHERE b.source_id=? AND b.generation_id=? AND b.device_id=d.device_id
                      AND b.generation_id=(SELECT MAX(g.generation_id) FROM source_generations g WHERE g.source_id=b.source_id))""",
            (scope.device_id, scope.address_id, scope.role, HEARTBEAT_TEST_LOOPBACK, scope.source_id, scope.generation_id),
        ).fetchone()
    if row != (1,):
        raise PermissionError("Heartbeat requires the authorized loopback address of the current generation")


def require_heartbeat_test_claim(site, scope, state, *, current_target=False) -> None:
    _scope(site, scope)
    with closing(site._open("tasks")) as db:
        _require_task(db, scope, state)
    if current_target:
        _require_current_target(site, scope)


def reserve_heartbeat_test_claim(site: IntegerSite, scope: IntegerHeartbeatTestScope) -> None:
    _scope(site, scope)
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _require_task(db, scope, HeartbeatClaim.ADMITTED)
        # Read-only Static uses a separate snapshot, rechecked again before spawn.
        _require_current_target(site, scope)
        _transition(db, scope, HeartbeatClaim.ADMITTED, HeartbeatClaim.RUNNING)


def finish_heartbeat_test_claim(site, scope, state) -> None:
    _scope(site, scope)
    if type(state) is not HeartbeatClaim or state not in (HeartbeatClaim.COMPLETED, HeartbeatClaim.CANCELLED, HeartbeatClaim.FAILED):
        raise ValueError("Heartbeat requires a typed terminal TEST state")
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _require_task(db, scope, HeartbeatClaim.RUNNING)
        _transition(db, scope, HeartbeatClaim.RUNNING, state)


def _transition(db, scope, before, after):
    if db.execute("UPDATE tasks SET state=? WHERE task_id=? AND state=?", (after, scope.task_id, before)).rowcount != 1:
        raise PermissionError("Heartbeat TEST claim was lost")
