"""Durable ordinary AC Mesh-Link origins in the native Tasks store."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from time import time_ns

from netconsole.repositories.v2_integer_foundation import _verify_collection_schema, _verify_exact_table
from netconsole.repositories.v2_persistent_ac_mesh_link import _qualify
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _commit_collection_finish, _insert_collection_admission,
    _prepare_collection_finish, _require_collection_domains, _tasks_history_transaction,
    _tasks_transaction, _validate_scope,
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


def _origin_schema(db, *, create=False):
    objects = db.execute(
        "SELECT type, name FROM main.sqlite_schema WHERE name=? OR (tbl_name=? AND sql IS NOT NULL)",
        (_TABLE, _TABLE),
    ).fetchall()
    if not objects:
        if not create:
            return False
        db.execute(_DDL)
    elif objects != [("table", _TABLE)]:
        raise ValueError("ordinary AC Mesh-Link origin schema has unexpected objects")
    _verify_exact_table(db, _TABLE, _DDL, "ordinary AC Mesh-Link origin")
    if db.execute(
        "SELECT 1 FROM main.sqlite_schema WHERE type='trigger' AND tbl_name IN ('tasks', 'sessions')",
    ).fetchone():
        raise ValueError("ordinary AC Mesh-Link origin requires unmodified Task and Session writers")
    return True


def has_ac_mesh_runtime_origin_schema(site) -> bool:
    """Check presence so older Tasks stores can skip AC recovery startup."""
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        return db.execute("SELECT 1 FROM main.sqlite_schema WHERE name=?", (_TABLE,)).fetchone() is not None


def admit_ordinary_ac_mesh(site, *, target, launch_id, request_sha256, scope_sha256):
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
    return admission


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


def cancel_prior_ac_mesh_origin(site, origin: AcMeshRuntimeOrigin):
    admission = origin.admission
    if admission.operation != _OPERATION:
        raise ValueError("ordinary origin requires an AC Mesh-Link admission")
    finish = _prepare_collection_finish(
        site, admission, outcome="CANCELLED", error_code="OWNER_EXITED_BEFORE_DISPATCH",
    )
    with _tasks_history_transaction(site) as db:
        if not _origin_schema(db) or db.execute(
            """SELECT session_id, launch_id, request_sha256, proof_sha256 FROM ac_mesh_runtime_origins
               WHERE task_id=?""", (admission.task_id,),
        ).fetchone() != (admission.session_id, origin.launch_id, origin.request_sha256, origin.proof_sha256):
            raise PermissionError("ordinary AC Mesh-Link origin changed before recovery")
        state = db.execute(
            """SELECT state, started_at_ns, completed_at_ns FROM tasks JOIN collection_admissions USING(task_id)
               WHERE task_id=?""", (admission.task_id,),
        ).fetchone()
        if state != ("ADMITTED", None, None):
            raise PermissionError("ordinary AC Mesh-Link task has dispatch or terminal evidence")
        _qualify(db, site.site_id, schema="history_db")
        if db.execute(
            "SELECT 1 FROM history_db.collection_history_index WHERE task_id=? OR session_id=?",
            (admission.task_id, admission.session_id),
        ).fetchone() or db.execute(
            "SELECT 1 FROM history_db.ac_mesh_link_observations WHERE session_id=? LIMIT 1", (admission.session_id,),
        ).fetchone():
            raise PermissionError("ordinary AC Mesh-Link task already has History evidence")
        _commit_collection_finish(db, site, admission, **finish)
        if db.execute(
            """SELECT state, outcome, completed_at_ns FROM tasks JOIN collection_admissions USING(task_id)
               WHERE task_id=?""", (admission.task_id,),
        ).fetchone() != ("CANCELLED", "CANCELLED", finish["completed"]):
            raise PermissionError("ordinary AC Mesh-Link cancellation readback differs")
