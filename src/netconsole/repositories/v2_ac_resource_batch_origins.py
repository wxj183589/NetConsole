"""Task admission and read-only provenance for an ordinary AC resource batch."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
from time import time_ns

from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_integer_foundation import _ac_resource_batch_origin_schema_ready, _verify_collection_schema
from netconsole.storage.v2_catalog_operator_receipt import _hex


_OPERATION = "AC_FIT_AP_RESOURCES"


@dataclass(frozen=True, slots=True)
class AcResourceBatchOrigin:
    batch_id: str
    position: int
    selected_count: int

    def __post_init__(self):
        if (not _hex(self.batch_id, 32) or type(self.position) is not int
                or type(self.selected_count) is not int or not 1 <= self.position <= self.selected_count <= 1000):
            raise ValueError("invalid ordinary AC resource batch identity")


def _proof(admission, address, launch_id, origin):
    values = (
        admission.site_id, admission.operation, launch_id, origin.batch_id, origin.position, origin.selected_count,
        admission.task_id, admission.session_id, admission.source_id, admission.generation_id,
        admission.device_id, admission.address_id, admission.role, address,
    )
    return sha256(json.dumps(values, separators=(",", ":")).encode("ascii")).hexdigest()


def admit_ac_resource_batch_target(site, *, capture, launch_id, origin):
    if type(origin) is not AcResourceBatchOrigin or not _hex(launch_id, 32) or capture.site_id != site.site_id:
        raise PermissionError("invalid ordinary AC resource batch admission scope")
    values = tasks._validate_scope(site, _OPERATION, None, capture.source_id, capture.generation_id,
                                  capture.ac_id, capture.address_id, capture.role)
    with tasks._tasks_transaction(site) as db:
        _ac_resource_batch_origin_schema_ready(db, create=True)
        admission = tasks._insert_collection_admission(db, values, _OPERATION, capture.role, time_ns())
        inserted = db.execute(
            "INSERT INTO ac_resource_batch_origins VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (admission.task_id, admission.session_id, launch_id, origin.batch_id, origin.position,
             origin.selected_count, admission.device_id, capture.approved_address,
             _proof(admission, capture.approved_address, launch_id, origin)),
        )
        if inserted.rowcount != 1:
            raise ValueError("ordinary AC resource batch origin was not committed")
        tasks._require_committed_admission(db, admission)
    return admission


def ordinary_ac_resource_batch_task_ids(site, task_ids):
    tasks._require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        if not _ac_resource_batch_origin_schema_ready(db):
            return set()
        placeholders = ",".join("?" for _ in task_ids)
        return {row[0] for row in db.execute(
            f"SELECT task_id FROM ac_resource_batch_origins WHERE task_id IN ({placeholders})", task_ids,
        )}


def read_ac_resource_batch_targets(site, *, launch_id, batch_id):
    """Read one exact batch of original admissions in selection order."""
    tasks._require_collection_domains(site, "tasks")
    if not _hex(launch_id, 32) or not _hex(batch_id, 32):
        raise ValueError("invalid ordinary AC resource batch read scope")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        if not _ac_resource_batch_origin_schema_ready(db):
            return ()
        _verify_collection_schema(db, "tasks")
        rows = db.execute(
            """SELECT o.task_id,o.session_id,o.position,o.selected_count,o.device_id,o.address,o.proof_sha256,
                      a.operation,a.source_id,a.generation_id,a.address_id,a.role
               FROM ac_resource_batch_origins AS o LEFT JOIN collection_admissions AS a USING(task_id,session_id)
               WHERE o.launch_id=? AND o.batch_id=? ORDER BY o.position LIMIT 1001""",
            (launch_id, batch_id),
        ).fetchall()
        result = []
        for task_id, session_id, position, count, device_id, address, proof, operation, source, generation, endpoint, role in rows:
            if operation != _OPERATION:
                raise ValueError("ordinary AC resource batch admission is missing or changed")
            origin = AcResourceBatchOrigin(batch_id, position, count)
            admission = tasks.CollectionAdmission(site.site_id, task_id, session_id, operation, source, generation,
                                                   device_id, endpoint, role)
            tasks._require_committed_admission(db, admission)
            if proof != _proof(admission, address, launch_id, origin) or count != rows[0][3]:
                raise ValueError("ordinary AC resource batch origin does not match its original admission")
            result.append((origin, admission, address))
    return tuple(result)
