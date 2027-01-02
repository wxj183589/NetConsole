"""Exact admission, recovery and provenance for ordinary AC resource batches."""

from contextlib import closing
from dataclasses import dataclass
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_finite_batch_origins import FiniteBatchOrigin as AcResourceBatchOrigin, batch_origin_proof
from netconsole.repositories.v2_integer_foundation import (
    _FIT_AP_RESOURCE_FACTS_DDL, _ac_resource_batch_origin_schema_ready,
    _verify_collection_schema, _verify_exact_table,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex


_OPERATION = "AC_FIT_AP_RESOURCES"


@dataclass(frozen=True, slots=True)
class AcResourceBatchRecovery:
    launch_id: str
    origin: AcResourceBatchOrigin
    address: str
    state: str
    admitted_at_ns: int
    started_at_ns: int | None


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
             batch_origin_proof(admission, capture.approved_address, launch_id, origin)),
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


def _read_recovery_origin(db, admission):
    tasks._require_committed_admission(db, admission)
    row = db.execute(
        """SELECT o.launch_id,o.batch_id,o.position,o.selected_count,o.device_id,o.address,o.proof_sha256,
                  t.state,t.parent_task_id,a.admitted_at_ns,a.started_at_ns
           FROM ac_resource_batch_origins AS o JOIN collection_admissions AS a USING(task_id,session_id)
           JOIN tasks AS t USING(task_id) WHERE o.task_id=? AND o.session_id=?""",
        (admission.task_id, admission.session_id),
    ).fetchone()
    if row is None:
        raise PermissionError("ordinary AC resource batch origin is missing")
    launch, batch, position, count, device, address, proof, state, parent, admitted, started = row
    origin = AcResourceBatchOrigin(batch, position, count)
    if (admission.operation != _OPERATION or device != admission.device_id or parent is not None
            or not _hex(launch, 32) or proof != batch_origin_proof(admission, address, launch, origin)
            or state not in {"ADMITTED", "DISPATCH_CLAIMED", "RUNNING"}
            or (state == "RUNNING") != (started is not None)):
        raise PermissionError("ordinary AC resource batch origin differs from its unfinished admission")
    return AcResourceBatchRecovery(launch, origin, address, state, require_id(admitted),
                                   None if started is None else require_id(started))


def read_ac_resource_batch_recovery(site, admission):
    tasks._require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        if not _ac_resource_batch_origin_schema_ready(db):
            raise PermissionError("ordinary AC resource batch origins are unavailable")
        return _read_recovery_origin(db, admission)


def finish_retired_ac_resource_batch_target(site, admission, recovery, *, sealed_raw=None):
    """Settle one original batch admission without writing Facts or Current."""
    if sealed_raw is not None:
        observed_at_ns, receipt_digest, raw_id, receipt_id = sealed_raw
        if recovery.started_at_ns is None or observed_at_ns < recovery.started_at_ns:
            raise PermissionError("ordinary AC resource Raw predates the recorded dispatch")
        finish = tasks._prepare_collection_finish(
            site, admission, outcome="RAW_ONLY", error_code="OWNER_EXITED_BEFORE_TERMINAL",
            observed_at_ns=observed_at_ns, raw_receipt_sha256=receipt_digest, raw_file_id=raw_id,
            receipt_file_id=receipt_id, raw_locator=f"ac_fit_ap_resources/session-{admission.session_id}/1.raw",
        )
    else:
        undispatched = recovery.state == "ADMITTED"
        finish = tasks._prepare_collection_finish(
            site, admission, outcome="CANCELLED" if undispatched else "FAILED",
            error_code="OWNER_EXITED_BEFORE_DISPATCH" if undispatched else "OWNER_EXITED_BEFORE_TERMINAL",
            observed_at_ns=max(time_ns(), recovery.started_at_ns or recovery.admitted_at_ns),
        )
    identity = (admission.task_id, admission.session_id)
    with tasks._tasks_history_transaction(site) as db:
        if not _ac_resource_batch_origin_schema_ready(db) or _read_recovery_origin(db, admission) != recovery:
            raise PermissionError("ordinary AC resource batch origin changed before recovery")
        _verify_exact_table(db, "fit_ap_resource_facts", _FIT_AP_RESOURCE_FACTS_DDL,
                            "FIT-AP resource Facts", schema="history_db")
        if db.execute(
            """SELECT 1 FROM history_db.collection_history_index WHERE task_id=? OR session_id=?
               UNION ALL SELECT 1 FROM history_db.fit_ap_resource_facts WHERE task_id=? OR session_id=? LIMIT 1""",
            (*identity, *identity),
        ).fetchone():
            raise PermissionError("ordinary AC resource batch task has existing History or Facts")
        tasks._commit_collection_finish(db, site, admission, **finish)


def read_ac_resource_batch_key(site, task_id: int, session_id: int) -> tuple[str, str]:
    """Resolve a batch key for one exact Task/Session before checking its admissions."""
    tasks._require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        if _ac_resource_batch_origin_schema_ready(db):
            row = db.execute(
                "SELECT launch_id,batch_id FROM ac_resource_batch_origins WHERE task_id=? AND session_id=?",
                (task_id, session_id),
            ).fetchone()
            if row is not None:
                return row
    raise LookupError("ordinary AC resource batch not found for task")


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
            if proof != batch_origin_proof(admission, address, launch_id, origin) or count != rows[0][3]:
                raise ValueError("ordinary AC resource batch origin does not match its original admission")
            result.append((origin, admission, address))
    return tuple(result)
