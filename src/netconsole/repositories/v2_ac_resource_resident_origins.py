"""Exact provenance for resident Ground AC resource admissions."""

from contextlib import closing
from time import time_ns

from netconsole.core.v2_unattended_plan_contract import AC_PLAN_FIELD, plan_digest
from netconsole.repositories.v2_integer_foundation import _verify_collection_schema, _verify_exact_table
from netconsole.repositories.v2_persistent_collection_tasks import (
    _COLLECTION_TASK_STATUS_SELECT, _collection_task_status, _insert_collection_admission,
    _require_collection_domains, _tasks_transaction, _validate_scope,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex

_OPERATION = "AC_FIT_AP_RESOURCES"
_TABLE = "ac_resource_resident_origins"
_DDL = """CREATE TABLE ac_resource_resident_origins (
    task_id INTEGER PRIMARY KEY REFERENCES collection_admissions(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32),
    activation_sequence INTEGER NOT NULL CHECK(activation_sequence > 0),
    activation_sha256 TEXT NOT NULL CHECK(length(activation_sha256) = 64),
    plan_sha256 TEXT NOT NULL CHECK(length(plan_sha256) = 64),
    batch_id TEXT NOT NULL CHECK(length(batch_id) = 32),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY', 'BACKUP')),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 1 AND 45),
    UNIQUE(activation_sequence, batch_id, device_id),
    UNIQUE(activation_sha256, batch_id, device_id)
) STRICT"""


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
        raise ValueError("resident AC resource origin schema has unexpected objects")
    _verify_exact_table(db, _TABLE, _DDL, "resident AC resource origin")
    if db.execute("SELECT 1 FROM main.sqlite_schema WHERE type='trigger' AND tbl_name IN ('tasks', 'sessions', 'collection_admissions')").fetchone():
        raise ValueError("resident AC resource origin requires unmodified admission writers")
    return True


def _endpoint(row):
    return row["device_id"], row["address_id"], row["role"], row["address"]


def admit_resident_ac_resource(site, *, capture, launch_id, activation, batch_id):
    endpoint = (capture.ac_id, capture.address_id, capture.role, capture.approved_address)
    if (activation.action != "ACTIVE" or activation.launch_id != launch_id
            or not _hex(launch_id, 32) or not _hex(batch_id, 32)
            or not _hex(activation.record_sha256, 64)
            or plan_digest(activation.plan) != activation.plan_digest
            or (site.site_id, capture.source_id, capture.generation_id)
            != (activation.plan["site_id"], activation.source_id, activation.generation_id)
            or endpoint not in {_endpoint(row) for row in activation.plan[AC_PLAN_FIELD]}):
        raise PermissionError("AC resource target is outside the exact resident activation")
    values = _validate_scope(site, _OPERATION, None, capture.source_id, capture.generation_id, *endpoint[:3])
    with _tasks_transaction(site) as db:
        _origin_schema(db, create=True)
        admission = _insert_collection_admission(db, values, _OPERATION, endpoint[2], time_ns())
        db.execute(
            "INSERT INTO ac_resource_resident_origins VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (admission.task_id, admission.session_id, launch_id, activation.sequence,
             activation.record_sha256, activation.plan_digest, batch_id, *endpoint),
        )
    return admission


def read_resident_ac_task_ids(site, task_ids):
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        if not _origin_schema(db):
            return frozenset()
        placeholders = ",".join("?" for _ in task_ids)
        return frozenset(row[0] for row in db.execute(
            f"SELECT task_id FROM ac_resource_resident_origins WHERE task_id IN ({placeholders})", task_ids,
        ))


def require_resident_ac_terminal(site, owner, *, activation_sha256):
    """Require terminal readback for every Task admitted under the protected activation."""
    _require_collection_domains(site, "tasks", "history")
    endpoints = {_endpoint(row) for row in owner["plan"][AC_PLAN_FIELD]}
    source = owner["source_id"], owner["generation_id"]
    with site.transaction_guard(), closing(site._open("tasks")) as tasks, closing(site._open("history")) as history:
        if not _origin_schema(tasks):
            return
        _verify_collection_schema(tasks, "tasks")
        _verify_collection_schema(history, "history")
        origins = tasks.execute(
            """SELECT task_id,session_id,launch_id,activation_sequence,activation_sha256,plan_sha256,
                      batch_id,device_id,address_id,role,address
               FROM ac_resource_resident_origins WHERE activation_sequence=? OR activation_sha256=?""",
            (owner["sequence"], activation_sha256),
        )
        for task_id, session_id, launch_id, sequence, event_sha, plan_sha, batch_id, *endpoint in origins:
            if (owner["action"] != "ACTIVE" or (launch_id, sequence) != (owner["launch_id"], owner["sequence"])
                    or event_sha != activation_sha256 or plan_sha != owner["plan_digest"]
                    or not _hex(batch_id, 32) or tuple(endpoint) not in endpoints):
                raise PermissionError("resident AC resource origin differs from the active plan")
            task = tasks.execute(_COLLECTION_TASK_STATUS_SELECT + " WHERE ca.task_id=?", (task_id,)).fetchone()
            terminal = history.execute(
                """SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                          observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
                   FROM collection_history_index WHERE task_id=?""", (task_id,),
            ).fetchone()
            admitted = tasks.execute(
                "SELECT device_id,address_id,role FROM collection_admissions WHERE task_id=?", (task_id,),
            ).fetchone()
            if (task is None or _collection_task_status(task).state not in {"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"}
                    or task[:3] != (task_id, session_id, _OPERATION) or task[11:13] != source
                    or admitted != tuple(endpoint[:3])
                    or terminal != (task_id, session_id, site.site_id, _OPERATION, *source, *endpoint[:3],
                                    task[6], task[4], task[5], *task[7:11])):
                raise PermissionError("resident AC resource Task, Session and History terminal is unconfirmed")
