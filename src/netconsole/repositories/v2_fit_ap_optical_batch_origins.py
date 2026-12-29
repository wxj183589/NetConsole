"""Task admission and provenance for an ordinary FIT-AP optical batch."""

from contextlib import closing
from time import time_ns

from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_finite_batch_origins import FiniteBatchOrigin, batch_origin_proof
from netconsole.repositories.v2_integer_foundation import _optical_batch_origin_schema_ready, _verify_collection_schema
from netconsole.storage.v2_catalog_operator_receipt import _hex


_OPERATION = "FIT_AP_OPTICAL"


def admit_optical_batch_target(site, *, target, address, launch_id, origin):
    if type(origin) is not FiniteBatchOrigin or not _hex(launch_id, 32) or target.site_id != site.site_id:
        raise PermissionError("invalid ordinary optical batch admission scope")
    values = tasks._validate_scope(site, _OPERATION, None, target.target.source_id, target.target.generation_id,
                                   target.fit_ap_id, target.address_id, target.role)
    with tasks._tasks_transaction(site) as db:
        _optical_batch_origin_schema_ready(db, create=True)
        admission = tasks._insert_collection_admission(db, values, _OPERATION, target.role, time_ns())
        inserted = db.execute(
            "INSERT INTO fit_ap_optical_batch_origins VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (admission.task_id, admission.session_id, launch_id, origin.batch_id, origin.position,
             origin.selected_count, admission.device_id, target.ac_id, address,
             batch_origin_proof(admission, address, launch_id, origin, target.ac_id)),
        )
        if inserted.rowcount != 1:
            raise ValueError("ordinary optical batch origin was not committed")
        tasks._require_committed_admission(db, admission)
    return admission


def read_optical_batch_key(site, task_id: int, session_id: int) -> tuple[str, str]:
    """Resolve one original batch by exact persisted Task and Session."""
    tasks._require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        if _optical_batch_origin_schema_ready(db):
            row = db.execute(
                "SELECT launch_id,batch_id FROM fit_ap_optical_batch_origins WHERE task_id=? AND session_id=?",
                (task_id, session_id),
            ).fetchone()
            if row is not None:
                return row
    raise LookupError("ordinary optical batch not found for task")


def read_optical_batch_targets(site, *, launch_id, batch_id):
    """Read exact original AP, AC and endpoint membership in selection order."""
    tasks._require_collection_domains(site, "tasks")
    if not _hex(launch_id, 32) or not _hex(batch_id, 32):
        raise ValueError("invalid ordinary optical batch read scope")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        if not _optical_batch_origin_schema_ready(db):
            return ()
        _verify_collection_schema(db, "tasks")
        rows = db.execute(
            """SELECT o.task_id,o.session_id,o.position,o.selected_count,o.device_id,o.ac_id,o.address,o.proof_sha256,
                      a.operation,a.source_id,a.generation_id,a.address_id,a.role
               FROM fit_ap_optical_batch_origins AS o LEFT JOIN collection_admissions AS a USING(task_id,session_id)
               WHERE o.launch_id=? AND o.batch_id=? ORDER BY o.position LIMIT 1001""",
            (launch_id, batch_id),
        ).fetchall()
        result = []
        for task_id, session_id, position, count, device_id, ac_id, address, proof, operation, source, generation, endpoint, role in rows:
            if operation != _OPERATION:
                raise ValueError("ordinary optical batch admission is missing or changed")
            origin = FiniteBatchOrigin(batch_id, position, count)
            admission = tasks.CollectionAdmission(site.site_id, task_id, session_id, operation, source, generation,
                                                   device_id, endpoint, role)
            tasks._require_committed_admission(db, admission)
            if proof != batch_origin_proof(admission, address, launch_id, origin, ac_id) or count != rows[0][3]:
                raise ValueError("ordinary optical batch origin does not match its original admission")
            result.append((origin, admission, ac_id, address))
    return tuple(result)
