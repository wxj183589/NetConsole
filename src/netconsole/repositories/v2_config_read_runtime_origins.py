"""Durable origins for ordinary V2 configuration snapshots and device diagnostics."""

from hashlib import sha256
from time import time_ns

from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories.v2_integer_foundation import (
    _CONFIG_READ_RUNTIME_ORIGINS_DDL, _config_read_runtime_origin_schema_ready,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex


def _require_origin_schema(db):
    if not _config_read_runtime_origin_schema_ready(db):
        db.execute(_CONFIG_READ_RUNTIME_ORIGINS_DDL)
    if db.execute(
        "SELECT 1 FROM main.sqlite_schema WHERE type='trigger' AND tbl_name IN ('tasks','sessions','collection_admissions')",
    ).fetchone() is not None:
        raise PermissionError("configuration read origin requires exact native admission writers")


def admit_runtime_config_read(site, *, operation, target, launch_id, scope_sha256):
    """Commit the exact local launch origin with its original Task and Session."""
    if (operation not in {"CONFIG_SNAPSHOT", "DEVICE_DIAGNOSTIC"} or target.site_id != site.site_id
            or not _hex(launch_id, 32) or launch_id == "0" * 32 or not _hex(scope_sha256, 64)):
        raise PermissionError("configuration read origin scope is invalid")
    values = tasks._validate_scope(
        site, operation, None, target.source_id, target.generation_id, target.device_id, target.address_id, target.role,
    )
    with tasks._tasks_transaction(site) as db:
        _require_origin_schema(db)
        admission = tasks._insert_collection_admission(db, values, operation, target.role, time_ns())
        proof = sha256(
            f"{admission.task_id}:{admission.session_id}:{launch_id}:{scope_sha256}".encode("ascii"),
        ).hexdigest()
        db.execute(
            "INSERT INTO config_read_runtime_origins(task_id,session_id,launch_id,proof_sha256) VALUES (?,?,?,?)",
            (admission.task_id, admission.session_id, launch_id, proof),
        )
        tasks._require_committed_admission(db, admission)
    return admission
