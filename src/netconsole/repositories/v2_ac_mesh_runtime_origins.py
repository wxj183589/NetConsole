"""Durable ordinary AC Mesh-Link origins in the native Tasks store."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from time import time_ns

from netconsole.repositories.v2_integer_foundation import _verify_collection_schema, _verify_exact_table
from netconsole.repositories.v2_persistent_ac_mesh_link import _qualify
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, CollectionHistoryItem, _COLLECTION_TASK_STATUS_SELECT, _collection_task_status,
    _commit_collection_finish, _insert_collection_admission,
    _prepare_collection_finish, _require_collection_domains, _require_committed_admission,
    _tasks_history_transaction, _tasks_transaction, _transition_collection_task_in_transaction, _validate_scope,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex

_OPERATION = "AC_MESH_LINK"
_TABLE = "ac_mesh_runtime_origins"
_DDL = """CREATE TABLE ac_mesh_runtime_origins (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256) = 64),
    proof_sha256 TEXT NOT NULL CHECK(length(proof_sha256) = 64),
    UNIQUE(launch_id, request_sha256)
) STRICT"""
_DISPATCH_TABLE = "ac_mesh_runtime_dispatch_proofs"
_DISPATCH_DDL = """CREATE TABLE ac_mesh_runtime_dispatch_proofs (
    task_id INTEGER PRIMARY KEY REFERENCES ac_mesh_runtime_origins(task_id),
    scope_sha256 TEXT NOT NULL CHECK(length(scope_sha256) = 64)
) STRICT"""
_RESIDENT_TABLE = "ac_mesh_resident_rounds"
_RESIDENT_DDL = """CREATE TABLE ac_mesh_resident_rounds (
    task_id INTEGER PRIMARY KEY REFERENCES ac_mesh_runtime_origins(task_id),
    cycle_id TEXT NOT NULL CHECK(length(cycle_id) = 32),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 1 AND 45),
    proof_sha256 TEXT NOT NULL CHECK(length(proof_sha256) = 64),
    UNIQUE(cycle_id, task_id)
) STRICT"""
_TERMINAL = frozenset(("COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"))
_RUNNING_DISPATCH = """SELECT a.task_id,a.session_id,a.device_id,a.address_id,a.role,
                              o.launch_id,o.request_sha256,o.proof_sha256,a.started_at_ns,d.scope_sha256
                       FROM ac_mesh_runtime_dispatch_proofs d JOIN ac_mesh_runtime_origins o USING(task_id)
                       JOIN collection_admissions a USING(task_id,session_id) JOIN tasks t USING(task_id)
                       WHERE t.state='RUNNING' AND a.operation='AC_MESH_LINK' AND a.started_at_ns IS NOT NULL
                         AND a.completed_at_ns IS NULL AND a.outcome IS NULL"""


@dataclass(frozen=True, slots=True)
class AcMeshRuntimeOrigin:
    admission: CollectionAdmission
    launch_id: str
    request_sha256: str
    proof_sha256: str

    def __post_init__(self):
        if (not _hex(self.launch_id, 32) or self.launch_id == "0" * 32
                or not _hex(self.request_sha256, 64) or not _hex(self.proof_sha256, 64)):
            raise ValueError("ordinary AC Mesh-Link origin identity is invalid")

    def matches_scope(self, scope_sha256):
        return self.proof_sha256 == _proof_digest(self.admission, self.launch_id, self.request_sha256, scope_sha256)


def _proof_digest(admission, launch_id, request_sha256, scope_sha256):
    if not _hex(scope_sha256, 64):
        raise ValueError("ordinary AC Mesh-Link origin scope digest is invalid")
    return sha256(
        f"{admission.task_id}:{admission.session_id}:{launch_id}:{request_sha256}:{scope_sha256}".encode("ascii"),
    ).hexdigest()


def _exact_origin_table(db, table, ddl, *, create=False):
    objects = db.execute(
        "SELECT type, name FROM main.sqlite_schema WHERE name=? OR (tbl_name=? AND sql IS NOT NULL)",
        (table, table),
    ).fetchall()
    if not objects:
        if not create:
            return False
        db.execute(ddl)
    elif objects != [("table", table)]:
        raise ValueError("ordinary AC Mesh-Link origin schema has unexpected objects")
    _verify_exact_table(db, table, ddl, "ordinary AC Mesh-Link origin")
    return True


def _origin_schema(db, *, create=False):
    if not _exact_origin_table(db, _TABLE, _DDL, create=create):
        return False
    if db.execute(
        "SELECT 1 FROM main.sqlite_schema WHERE type='trigger' AND tbl_name IN ('tasks', 'sessions', 'collection_admissions')",
    ).fetchone():
        raise ValueError("ordinary AC Mesh-Link origin requires unmodified Task and Session writers")
    return True


def has_ac_mesh_runtime_origin_schema(site) -> bool:
    """Check presence so older Tasks stores can skip AC recovery startup."""
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        return db.execute("SELECT 1 FROM main.sqlite_schema WHERE name=?", (_TABLE,)).fetchone() is not None


def _resident_round_digest(cycle_id, address, origin_proof):
    return sha256(f"{cycle_id}:{address}:{origin_proof}".encode("ascii")).hexdigest()


def admit_ordinary_ac_mesh(site, *, target, launch_id, request_sha256, scope_sha256, resident_round=None):
    """Allocate Task, Session, admission and positive origin in one commit."""
    if target.site_id != site.site_id:
        raise ValueError("ordinary AC Mesh-Link target is outside the selected site")
    values = _validate_scope(
        site, _OPERATION, None, target.source.source_id, target.source.generation_id,
        target.ac_id, target.address_id, target.role,
    )
    with _tasks_transaction(site) as db:
        _origin_schema(db, create=True)
        admission = _insert_collection_admission(db, values, _OPERATION, target.role, time_ns())
        origin = AcMeshRuntimeOrigin(
            admission, launch_id, request_sha256, _proof_digest(admission, launch_id, request_sha256, scope_sha256),
        )
        db.execute(
            "INSERT INTO ac_mesh_runtime_origins VALUES (?, ?, ?, ?, ?)",
            (admission.task_id, admission.session_id, origin.launch_id, origin.request_sha256, origin.proof_sha256),
        )
        if resident_round is not None:
            cycle_id, address = resident_round
            if not _hex(cycle_id, 32):
                raise ValueError("resident AC Mesh-Link cycle identity is invalid")
            _exact_origin_table(db, _RESIDENT_TABLE, _RESIDENT_DDL, create=True)
            db.execute(
                "INSERT INTO ac_mesh_resident_rounds VALUES (?,?,?,?)",
                (admission.task_id, cycle_id, address, _resident_round_digest(cycle_id, address, origin.proof_sha256)),
            )
    return admission


def require_resident_ac_mesh_terminal(site, *, origin_launch_id, cycle_id, source_id, generation_id, endpoints):
    """Prove all exact old-cycle Task, Session and History outcomes before replacing the cycle."""
    _require_collection_domains(site, "tasks", "history")
    if not _hex(origin_launch_id, 32) or not _hex(cycle_id, 32):
        raise ValueError("resident AC Mesh-Link cycle binding is invalid")
    endpoints = frozenset(endpoints)
    if not 1 <= len(endpoints) <= 2:
        raise ValueError("resident AC Mesh-Link selection must contain one or two endpoints")
    source = source_id, generation_id
    last = {}
    with site.transaction_guard(), closing(site._open("tasks")) as tasks, closing(site._open("history")) as history:
        has_rounds = _exact_origin_table(tasks, _RESIDENT_TABLE, _RESIDENT_DDL)
        has_origins = _origin_schema(tasks)
        if has_rounds and not has_origins:
            raise PermissionError("resident AC Mesh-Link cycle lacks its ordinary admission origins")
        if not has_origins:
            return ()
        _verify_collection_schema(tasks, "tasks")
        # A missing round binding must not hide an unresolved original launch
        # command. Check the selected devices independently of the round index.
        for device, _, _, _ in endpoints:
            if tasks.execute(
                """SELECT 1 FROM ac_mesh_runtime_origins o JOIN collection_admissions a USING(task_id)
                   LEFT JOIN tasks t USING(task_id) WHERE o.launch_id=? AND a.device_id=?
                     AND (t.state IS NULL OR t.state NOT IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED')) LIMIT 1""",
                (origin_launch_id, device),
            ).fetchone():
                raise PermissionError("resident AC Mesh-Link Task, Session and History terminal is unconfirmed")
        if not has_rounds:
            return ()
        _verify_collection_schema(history, "history")
        _qualify(history, site.site_id)
        rounds = tasks.execute(
            """SELECT r.task_id,r.address,r.proof_sha256,o.launch_id,o.session_id,o.request_sha256,o.proof_sha256,
                      a.device_id,a.address_id,a.role,a.started_at_ns
               FROM ac_mesh_resident_rounds r LEFT JOIN ac_mesh_runtime_origins o USING(task_id)
               LEFT JOIN collection_admissions a USING(task_id) WHERE r.cycle_id=? ORDER BY r.task_id""", (cycle_id,),
        )
        has_dispatch_proofs = _exact_origin_table(tasks, _DISPATCH_TABLE, _DISPATCH_DDL)
        for task_id, address, proof, launch, session_id, request_sha, origin_sha, device, address_id, role, started in rounds:
            endpoint = device, address_id, role, address
            row = tasks.execute(_COLLECTION_TASK_STATUS_SELECT + " WHERE ca.task_id=?", (task_id,)).fetchone()
            if (launch != origin_launch_id or endpoint not in endpoints or not _hex(origin_sha, 64)
                    or proof != _resident_round_digest(cycle_id, address, origin_sha)
                    or row is None or row[:3] != (task_id, session_id, _OPERATION) or row[11:13] != source):
                raise PermissionError("resident AC Mesh-Link round differs from the original selection")
            status = _collection_task_status(row)
            evidence = history.execute(
                """SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                          observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
                   FROM collection_history_index WHERE task_id=?""", (task_id,),
            ).fetchone()
            if status.state not in _TERMINAL or evidence != (
                task_id, session_id, site.site_id, _OPERATION, *source, device, address_id, role,
                status.completed_at_ns, status.outcome, status.fact_count, *row[7:11],
            ):
                raise PermissionError("resident AC Mesh-Link Task, Session and History terminal is unconfirmed")
            dispatch = tasks.execute(
                "SELECT scope_sha256 FROM ac_mesh_runtime_dispatch_proofs WHERE task_id=?", (task_id,),
            ).fetchone() if has_dispatch_proofs else None
            if (started is None) != (dispatch is None) or (evidence[12] is not None and dispatch is None):
                raise PermissionError("resident AC Mesh-Link dispatch proof differs from its terminal")
            admission = CollectionAdmission(site.site_id, task_id, session_id, _OPERATION, *source, device, address_id, role)
            last[endpoint] = (AcMeshRuntimeOrigin(admission, launch, request_sha, origin_sha),
                              CollectionHistoryItem(*evidence), started, dispatch[0] if dispatch else None)
    return tuple(last.values())


def read_prior_ac_mesh_origins(site, *, current_launch_id, source_id, generation_id, after_task_id, limit):
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        if not _origin_schema(db):
            return ()
        _verify_collection_schema(db, "tasks")
        return db.execute(
            """SELECT origin.task_id, origin.session_id, admission.device_id, admission.address_id, admission.role,
                      origin.launch_id, origin.request_sha256, origin.proof_sha256
               FROM ac_mesh_runtime_origins AS origin JOIN tasks USING(task_id)
               JOIN collection_admissions AS admission USING(task_id, session_id)
               WHERE origin.task_id>? AND origin.launch_id<>? AND tasks.state='ADMITTED'
                 AND admission.operation=? AND admission.source_id=? AND admission.generation_id=?
               ORDER BY origin.task_id LIMIT ?""",
            (after_task_id, current_launch_id, _OPERATION, source_id, generation_id, limit),
        ).fetchall()


def _origin_binding(db, task_id):
    return db.execute(
        "SELECT session_id,launch_id,request_sha256,proof_sha256 FROM ac_mesh_runtime_origins WHERE task_id=?",
        (task_id,),
    ).fetchone()


def _dispatch_scope_digest(origin, slot, started_at_ns):
    target = slot.target
    if (slot.sequence != 1 or origin.admission != CollectionAdmission(
        target.site_id, slot.task_id, slot.session_id, _OPERATION, target.source.source_id,
        target.source.generation_id, target.ac_id, target.address_id, target.role,
    )):
        raise PermissionError("ordinary AC Mesh-Link dispatch differs from the admitted target")
    return sha256(
        f"{origin.proof_sha256}:{started_at_ns}:{slot.directory_id}:{slot.raw_file_id}:{slot.receipt_file_id}"
        .encode("ascii"),
    ).hexdigest()


def start_ordinary_ac_mesh_dispatch(site, admission, slot, launch_id, scope_sha256):
    """Bind the original Raw pair in the transaction that starts its command."""
    with _tasks_transaction(site) as db:
        if not _origin_schema(db):
            raise PermissionError("ordinary AC Mesh-Link admission origin missing")
        binding = _origin_binding(db, admission.task_id)
        if binding is None or binding[:2] != (admission.session_id, launch_id):
            raise PermissionError("ordinary AC Mesh-Link admission origin changed before dispatch")
        origin = AcMeshRuntimeOrigin(admission, *binding[1:])
        if not origin.matches_scope(scope_sha256):
            raise PermissionError("ordinary AC Mesh-Link origin is outside the dispatch scope")
        _exact_origin_table(db, _DISPATCH_TABLE, _DISPATCH_DDL, create=True)
        _transition_collection_task_in_transaction(db, admission, "ADMITTED", "DISPATCH_CLAIMED")
        _transition_collection_task_in_transaction(db, admission, "DISPATCH_CLAIMED", "RUNNING")
        (started_at_ns,) = db.execute(
            "SELECT started_at_ns FROM collection_admissions WHERE task_id=?", (admission.task_id,),
        ).fetchone()
        db.execute(
            "INSERT INTO ac_mesh_runtime_dispatch_proofs VALUES (?,?)",
            (admission.task_id, _dispatch_scope_digest(origin, slot, started_at_ns)),
        )


def read_retired_ac_mesh_dispatches(site, *, current_launch_id, source_id, generation_id, after_task_id, limit):
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        if not _origin_schema(db) or not _exact_origin_table(db, _DISPATCH_TABLE, _DISPATCH_DDL):
            return ()
        _verify_collection_schema(db, "tasks")
        return db.execute(
            _RUNNING_DISPATCH + " AND o.launch_id<>? AND a.source_id=? AND a.generation_id=? AND a.task_id>?"
            " ORDER BY a.task_id LIMIT ?", (current_launch_id, source_id, generation_id, after_task_id, limit),
        ).fetchall()


def require_ac_mesh_dispatch_scope(origin, slot, started_at_ns, dispatch_sha256):
    if _dispatch_scope_digest(origin, slot, started_at_ns) != dispatch_sha256:
        raise PermissionError("ordinary AC Mesh-Link dispatch Raw files differ from the original pair")


def finish_retired_ac_mesh_dispatch(site, origin, slot, started_at_ns, dispatch_sha256, projection, *, abrupt_writer_exit=False):
    admission = origin.admission
    require_ac_mesh_dispatch_scope(origin, slot, started_at_ns, dispatch_sha256)
    if projection is None:
        finish = _prepare_collection_finish(
            site, admission, outcome="FAILED",
            error_code="RETIRED_WRITER_EXITED_WITHOUT_RAW" if abrupt_writer_exit else "RETIRED_LAUNCH_CLOSED_WITHOUT_RAW",
            observed_at_ns=max(time_ns(), started_at_ns),
        )
    else:
        if projection.slot != slot or projection.received_ns < started_at_ns:
            raise PermissionError("ordinary AC Mesh-Link recovered capture differs from the original dispatch")
        finish = _prepare_collection_finish(
            site, admission, outcome="RAW_ONLY",
            error_code="RETIRED_WRITER_EXITED_WITH_RAW" if abrupt_writer_exit else "RETIRED_LAUNCH_CLOSED_WITH_RAW",
            observed_at_ns=projection.received_ns, raw_receipt_sha256=projection.receipt_sha256,
            raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
            raw_locator=f"ac_mesh_link/session-{admission.session_id}/1.raw",
        )
    with _tasks_history_transaction(site) as db:
        _require_committed_admission(db, admission)
        if not _origin_schema(db) or not _exact_origin_table(db, _DISPATCH_TABLE, _DISPATCH_DDL):
            raise PermissionError("ordinary AC Mesh-Link dispatch origin disappeared")
        current = db.execute(_RUNNING_DISPATCH + " AND a.task_id=?", (admission.task_id,)).fetchone()
        if current != (admission.task_id, admission.session_id, admission.device_id, admission.address_id,
                       admission.role, origin.launch_id, origin.request_sha256, origin.proof_sha256,
                       started_at_ns, dispatch_sha256):
            raise PermissionError("ordinary AC Mesh-Link dispatch origin changed before collection settlement")
        _require_no_ac_mesh_history(db, site, admission)
        _commit_collection_finish(db, site, admission, **finish)


def _require_no_ac_mesh_history(db, site, admission):
    _qualify(db, site.site_id, schema="history_db")
    if db.execute(
        """SELECT 1 FROM history_db.collection_history_index WHERE task_id=? OR session_id=?
           UNION ALL SELECT 1 FROM history_db.ac_mesh_link_observations WHERE session_id=? LIMIT 1""",
        (admission.task_id, admission.session_id, admission.session_id),
    ).fetchone():
        raise PermissionError("ordinary AC Mesh-Link task already has History evidence")


def cancel_prior_ac_mesh_origin(site, origin: AcMeshRuntimeOrigin):
    admission = origin.admission
    if admission.operation != _OPERATION:
        raise ValueError("ordinary origin requires an AC Mesh-Link admission")
    finish = _prepare_collection_finish(
        site, admission, outcome="CANCELLED", error_code="OWNER_EXITED_BEFORE_DISPATCH",
    )
    with _tasks_history_transaction(site) as db:
        if not _origin_schema(db) or _origin_binding(db, admission.task_id) != (
            admission.session_id, origin.launch_id, origin.request_sha256, origin.proof_sha256,
        ):
            raise PermissionError("ordinary AC Mesh-Link origin changed before recovery")
        state = db.execute(
            """SELECT state, started_at_ns, completed_at_ns FROM tasks JOIN collection_admissions USING(task_id)
               WHERE task_id=?""", (admission.task_id,),
        ).fetchone()
        if state != ("ADMITTED", None, None):
            raise PermissionError("ordinary AC Mesh-Link task has dispatch or terminal evidence")
        _require_no_ac_mesh_history(db, site, admission)
        _commit_collection_finish(db, site, admission, **finish)
        if db.execute(
            """SELECT state, outcome, completed_at_ns FROM tasks JOIN collection_admissions USING(task_id)
               WHERE task_id=?""", (admission.task_id,),
        ).fetchone() != ("CANCELLED", "CANCELLED", finish["completed"]):
            raise PermissionError("ordinary AC Mesh-Link cancellation readback differs")
