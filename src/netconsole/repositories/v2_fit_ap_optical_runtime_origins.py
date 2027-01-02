"""Exact originating launch and endpoint for a single FIT-AP optical Task."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from time import time_ns

from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_integer_foundation import _finite_batch_origin_schema_ready, _verify_collection_schema
from netconsole.storage.v2_catalog_operator_receipt import _hex


_OPERATION = "FIT_AP_OPTICAL"
_TABLE = "fit_ap_optical_runtime_origins"
_DDL = """CREATE TABLE fit_ap_optical_runtime_origins (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    ac_id INTEGER NOT NULL CHECK(ac_id > 0),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 2 AND 45),
    proof_sha256 TEXT NOT NULL CHECK(length(proof_sha256) = 64 AND proof_sha256 NOT GLOB '*[^0-9a-f]*')
) STRICT"""


@dataclass(frozen=True, slots=True)
class OpticalRuntimeOrigin:
    admission: tasks.CollectionAdmission
    ac_id: int
    address: str
    admitted_at_ns: int
    state: str


def optical_runtime_origin_schema_ready(db, *, create=False):
    return _finite_batch_origin_schema_ready(db, _TABLE, _DDL, "standalone optical origin", create=create)


def _origin_proof(admission, launch_id, ac_id, address, admitted_at_ns):
    return sha256(dumps((
        admission.site_id, admission.task_id, admission.session_id, admission.operation,
        admission.source_id, admission.generation_id, admission.device_id, admission.address_id,
        admission.role, launch_id, ac_id, address, admitted_at_ns,
    ), separators=(",", ":")).encode("ascii")).hexdigest()


def admit_runtime_optical_task(site, *, target, address, launch_id):
    """Commit the original endpoint in the same transaction as Task and Session."""
    if target.site_id != site.site_id or not _hex(launch_id, 32) or launch_id == "0" * 32:
        raise PermissionError("standalone optical admission launch or site differs")
    values = tasks._validate_scope(
        site, _OPERATION, None, target.target.source_id, target.target.generation_id,
        target.fit_ap_id, target.address_id, target.role,
    )
    stamp = time_ns()
    with tasks._tasks_transaction(site) as db:
        optical_runtime_origin_schema_ready(db, create=True)
        admission = tasks._insert_collection_admission(db, values, _OPERATION, target.role, stamp)
        inserted = db.execute(
            "INSERT INTO fit_ap_optical_runtime_origins VALUES (?, ?, ?, ?, ?, ?)",
            (admission.task_id, admission.session_id, launch_id, target.ac_id, address,
             _origin_proof(admission, launch_id, target.ac_id, address, stamp)),
        )
        if inserted.rowcount != 1:
            raise ValueError("standalone optical origin was not committed")
        tasks._require_committed_admission(db, admission)
    return admission


def read_retired_optical_origins(site, *, launch_id, source_id, generation_id, after_task_id):
    """Bound each read to the exact local source and the verified exited launch."""
    tasks._require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        if not optical_runtime_origin_schema_ready(db):
            return ()
        _verify_collection_schema(db, "tasks")
        rows = db.execute(
            """SELECT o.task_id,o.session_id,o.ac_id,o.address,o.proof_sha256,
                      a.operation,a.device_id,a.address_id,a.role,a.admitted_at_ns,t.state
               FROM fit_ap_optical_runtime_origins o JOIN tasks t USING(task_id)
               JOIN collection_admissions a USING(task_id)
               WHERE o.launch_id=? AND a.source_id=? AND a.generation_id=? AND o.task_id>?
                 AND t.state IN ('ADMITTED','DISPATCH_CLAIMED','RUNNING','DRAIN_UNCONFIRMED')
               ORDER BY o.task_id LIMIT 64""",
            (launch_id, source_id, generation_id, after_task_id),
        ).fetchall()
        origins = []
        for task, session, ac, address, proof, operation, ap, endpoint, role, stamp, state in rows:
            admission = tasks.CollectionAdmission(site.site_id, task, session, operation, source_id, generation_id,
                                                   ap, endpoint, role)
            if operation != _OPERATION or proof != _origin_proof(admission, launch_id, ac, address, stamp):
                raise PermissionError("standalone optical origin differs from its admission")
            tasks._require_committed_admission(db, admission)
            origins.append(OpticalRuntimeOrigin(admission, ac, address, stamp, state))
    return tuple(origins)
