"""Durable origins for ordinary V2 configuration snapshots and device diagnostics."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from time import time_ns

from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_integer_foundation import (
    _CONFIG_READ_RUNTIME_ORIGINS_DDL, _CONFIG_SNAPSHOT_FACTS_DDL, _DEVICE_SOFTWARE_VERSION_FACTS_DDL,
    _config_read_runtime_origin_schema_ready, _verify_collection_schema, _verify_exact_table,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex


_ORIGIN_FACTS = {
    "CONFIG_SNAPSHOT": ("config_snapshot_facts", _CONFIG_SNAPSHOT_FACTS_DDL),
    "DEVICE_DIAGNOSTIC": ("device_software_version_facts", _DEVICE_SOFTWARE_VERSION_FACTS_DDL),
}


@dataclass(frozen=True, slots=True)
class ConfigReadRuntimeOrigin:
    admission: tasks.CollectionAdmission
    launch_id: str
    proof_sha256: str

    def matches_scope(self, scope_sha256):
        return (
            _hex(self.launch_id, 32) and self.launch_id != "0" * 32
            and self.proof_sha256 == _proof_digest(self.admission, self.launch_id, scope_sha256)
        )


def _proof_digest(admission, launch_id, scope_sha256):
    return sha256(
        f"{admission.task_id}:{admission.session_id}:{launch_id}:{scope_sha256}".encode("ascii"),
    ).hexdigest()


def _require_origin_schema(db, *, create=False):
    if not _config_read_runtime_origin_schema_ready(db):
        if not create:
            return False
        db.execute(_CONFIG_READ_RUNTIME_ORIGINS_DDL)
    if db.execute(
        "SELECT 1 FROM main.sqlite_schema WHERE type='trigger' AND tbl_name IN ('tasks','sessions','collection_admissions')",
    ).fetchone() is not None:
        raise PermissionError("configuration read origin requires exact native admission writers")
    return True


def admit_runtime_config_read(site, *, operation, target, launch_id, scope_sha256):
    """Commit the exact local launch origin with its original Task and Session."""
    if (operation not in _ORIGIN_FACTS or target.site_id != site.site_id
            or not _hex(launch_id, 32) or launch_id == "0" * 32 or not _hex(scope_sha256, 64)):
        raise PermissionError("configuration read origin scope is invalid")
    values = tasks._validate_scope(
        site, operation, None, target.source_id, target.generation_id, target.device_id, target.address_id, target.role,
    )
    with tasks._tasks_transaction(site) as db:
        _require_origin_schema(db, create=True)
        if db.execute(
            """SELECT 1 FROM config_read_runtime_origins AS origin
               JOIN collection_admissions AS admission USING(task_id) JOIN tasks USING(task_id)
               WHERE origin.launch_id<>? AND admission.operation=? AND admission.device_id=?
                 AND tasks.state NOT IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED') LIMIT 1""",
            (launch_id, operation, target.device_id),
        ).fetchone():
            label = "configuration snapshot" if operation == "CONFIG_SNAPSHOT" else "device diagnostic"
            raise PermissionError(f"previous {label} for this device remains unresolved")
        admission = tasks._insert_collection_admission(db, values, operation, target.role, time_ns())
        proof = _proof_digest(admission, launch_id, scope_sha256)
        db.execute(
            "INSERT INTO config_read_runtime_origins(task_id,session_id,launch_id,proof_sha256) VALUES (?,?,?,?)",
            (admission.task_id, admission.session_id, launch_id, proof),
        )
        tasks._require_committed_admission(db, admission)
    return admission


def has_pending_config_read_tasks(site, operation):
    """Check for configuration work before treating a missing source as first-run setup."""
    if operation not in _ORIGIN_FACTS:
        raise ValueError("configuration read recovery requires a supported operation")
    tasks._require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        _verify_collection_schema(db, "tasks")
        if _require_origin_schema(db) and db.execute(
            """SELECT 1 FROM config_read_runtime_origins AS origin
               LEFT JOIN collection_admissions AS a USING(task_id)
               WHERE a.task_id IS NULL LIMIT 1""",
        ).fetchone() is not None:
            raise PermissionError("configuration read origin has no admission")
        return db.execute(
            """SELECT 1 FROM collection_admissions AS a LEFT JOIN tasks AS t USING(task_id)
               WHERE a.operation=? AND (t.state IS NULL OR t.state NOT IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED'))
               LIMIT 1""",
            (operation,),
        ).fetchone() is not None


def read_unstarted_config_read_origins(
    site, *, operation, current_launch_id, source_id, generation_id, after_task_id, limit,
):
    if operation not in _ORIGIN_FACTS:
        raise ValueError("configuration read recovery requires a supported operation")
    tasks._require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        if not _require_origin_schema(db):
            return ()
        _verify_collection_schema(db, "tasks")
        return db.execute(
            """SELECT origin.task_id,origin.session_id,admission.device_id,admission.address_id,admission.role,
                      origin.launch_id,origin.proof_sha256
               FROM config_read_runtime_origins AS origin JOIN tasks USING(task_id)
               JOIN collection_admissions AS admission ON admission.task_id=origin.task_id
                 AND admission.session_id=origin.session_id
               WHERE origin.task_id>? AND origin.launch_id<>? AND tasks.state='ADMITTED'
                 AND admission.operation=? AND admission.source_id=? AND admission.generation_id=?
               ORDER BY origin.task_id LIMIT ?""",
            (after_task_id, current_launch_id, operation, source_id, generation_id, limit),
        ).fetchall()


def cancel_unstarted_config_read_origin(site, origin: ConfigReadRuntimeOrigin):
    admission = origin.admission
    if admission.operation not in _ORIGIN_FACTS:
        raise ValueError("configuration read origin requires a supported operation")
    facts_table, facts_ddl = _ORIGIN_FACTS[admission.operation]
    error = "OWNER_EXITED_BEFORE_DISPATCH"
    finish = tasks._prepare_collection_finish(site, admission, outcome="CANCELLED", error_code=error)
    # Diagnostic publication commits Current with its Task, History and Facts.
    with tasks._tasks_history_transaction(site) as db:
        tasks._require_committed_admission(db, admission)
        if not _require_origin_schema(db) or db.execute(
            "SELECT session_id,launch_id,proof_sha256 FROM config_read_runtime_origins WHERE task_id=?",
            (admission.task_id,),
        ).fetchone() != (admission.session_id, origin.launch_id, origin.proof_sha256):
            raise PermissionError("configuration read origin changed before recovery")
        if db.execute(
            """SELECT t.state,t.parent_task_id,a.started_at_ns,a.completed_at_ns
               FROM tasks AS t JOIN collection_admissions AS a USING(task_id) WHERE t.task_id=?""",
            (admission.task_id,),
        ).fetchone() != ("ADMITTED", None, None, None):
            raise PermissionError("configuration read has dispatch or terminal evidence")
        _verify_exact_table(db, facts_table, facts_ddl, "configuration read Facts", schema="history_db")
        key = (admission.task_id, admission.session_id)
        if db.execute(
            "SELECT 1 FROM history_db.collection_history_index WHERE task_id=? OR session_id=? LIMIT 1", key,
        ).fetchone() or db.execute(
            f"SELECT 1 FROM history_db.{facts_table} WHERE task_id=? OR session_id=? LIMIT 1", key,
        ).fetchone():
            raise PermissionError("configuration read already has History or Facts")
        tasks._commit_collection_finish(db, site, admission, **finish)
        if db.execute(
            """SELECT t.state,a.outcome,a.error_code,a.completed_at_ns,h.outcome,h.observed_at_ns
               FROM tasks AS t JOIN collection_admissions AS a USING(task_id)
               JOIN history_db.collection_history_index AS h USING(task_id,session_id) WHERE t.task_id=?""",
            (admission.task_id,),
        ).fetchone() != ("CANCELLED", "CANCELLED", error, finish["completed"], "CANCELLED", finish["completed"]):
            raise PermissionError("configuration read cancellation readback differs")
