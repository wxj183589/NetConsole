"""Exact provenance for resident Ground AC resource admissions."""

from contextlib import closing
from time import time_ns

from netconsole.core.v2_unattended_plan_contract import AC_PLAN_FIELD, is_unattended_switch_ac_plan, plan_digest
from netconsole.repositories.v2_ground_switch_dispatch_origins import require_ground_switch_ac_batch_admission
from netconsole.repositories.v2_integer_foundation import (
    _FIT_AP_RESOURCE_FACTS_DDL, _verify_collection_schema, _verify_exact_table,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    _COLLECTION_TASK_STATUS_SELECT, _collection_task_status, _commit_collection_finish,
    _insert_collection_admission, _prepare_collection_finish, _require_collection_domains,
    _tasks_history_transaction, _tasks_transaction, _validate_scope,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex

_OPERATION = "AC_FIT_AP_RESOURCES"
_TABLE = "ac_resource_resident_origins"
_ORIGIN_SELECT = """SELECT task_id,session_id,launch_id,activation_sequence,activation_sha256,plan_sha256,
                           batch_id,device_id,address_id,role,address FROM ac_resource_resident_origins"""
_HISTORY_COLUMNS = """task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                     observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator"""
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
        if is_unattended_switch_ac_plan(activation.plan):
            require_ground_switch_ac_batch_admission(db, activation, batch_id)
        _origin_schema(db, create=True)
        admission = _insert_collection_admission(db, values, _OPERATION, endpoint[2], time_ns())
        db.execute(
            "INSERT INTO ac_resource_resident_origins VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (admission.task_id, admission.session_id, launch_id, activation.sequence,
             activation.record_sha256, activation.plan_digest, batch_id, *endpoint),
        )
    return admission


def read_resident_ac_origins(site, task_ids):
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        if not _origin_schema(db):
            return {}
        placeholders = ",".join("?" for _ in task_ids)
        return {row[0]: row for row in db.execute(_ORIGIN_SELECT + f" WHERE task_id IN ({placeholders})", task_ids)}


def matches_resident_ac_origin(origin, owner, activation_sha256, endpoints):
    _, _, launch_id, sequence, event_sha, plan_sha, batch_id, *endpoint = origin
    return (owner["action"] == "ACTIVE" and (launch_id, sequence) == (owner["launch_id"], owner["sequence"])
            and event_sha == activation_sha256 and plan_sha == owner["plan_digest"]
            and _hex(batch_id, 32) and tuple(endpoint) in endpoints)


def read_resident_ac_batch_origins(site, owner, *, activation_sha256, batch_id):
    """Read exactly one origin per selected endpoint in the bound AC batch."""
    _require_collection_domains(site, "tasks")
    endpoints = {_endpoint(row) for row in owner["plan"][AC_PLAN_FIELD]}
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        if not _origin_schema(db):
            raise PermissionError("resident Ground AC batch lacks its original Task origins")
        origins = db.execute(
            _ORIGIN_SELECT + " WHERE (activation_sequence=? OR activation_sha256=?) AND batch_id=? LIMIT ?",
            (owner["sequence"], activation_sha256, batch_id, len(endpoints) + 1),
        ).fetchall()
        if (len(origins) != len(endpoints) or {row[7:] for row in origins} != endpoints
                or any(not matches_resident_ac_origin(row, owner, activation_sha256, endpoints) for row in origins)):
            raise PermissionError("resident Ground AC batch differs from the exact activation and selected endpoints")
        return tuple(origins)


def require_resident_ac_claim_empty(db, owner, *, claim_sha256):
    """An unactivated recovery claim cannot hold resident AC Task origins."""
    if _origin_schema(db) and db.execute(
        """SELECT 1 FROM ac_resource_resident_origins
           WHERE launch_id=? OR activation_sequence=? OR activation_sha256=? LIMIT 1""",
        (owner["launch_id"], owner["sequence"], claim_sha256),
    ).fetchone():
        raise PermissionError("resident recovery claim already owns AC Tasks")


def cancel_prior_resident_ac_origin(site, admission, origin):
    """Compare the pinned resident origin and settle its untouched admission atomically."""
    task_key = (admission.task_id,)
    identity = task_key + (admission.session_id,)
    endpoint = admission.device_id, admission.address_id, admission.role
    if admission.operation != _OPERATION or origin[:2] != identity or origin[7:10] != endpoint:
        raise PermissionError("resident AC resource origin differs from the original admission")
    finish = _prepare_collection_finish(site, admission, outcome="CANCELLED", error_code="OWNER_EXITED_BEFORE_DISPATCH")
    with _tasks_history_transaction(site) as db:
        if not _origin_schema(db) or db.execute(_ORIGIN_SELECT + " WHERE task_id=?", task_key).fetchone() != origin:
            raise PermissionError("resident AC resource origin changed before recovery")
        state = db.execute(
            """SELECT t.state,t.parent_task_id,ca.started_at_ns,ca.completed_at_ns
               FROM tasks AS t JOIN collection_admissions AS ca USING(task_id) WHERE ca.task_id=?""", task_key,
        ).fetchone()
        if state != ("ADMITTED", None, None, None):
            raise PermissionError("resident AC resource task has dispatch or terminal evidence")
        _verify_exact_table(db, "fit_ap_resource_facts", _FIT_AP_RESOURCE_FACTS_DDL,
                            "FIT-AP resource Facts", schema="history_db")
        history_query = f"SELECT {_HISTORY_COLUMNS} FROM history_db.collection_history_index WHERE task_id=? OR session_id=?"
        if db.execute(history_query, identity).fetchone() or db.execute(
            "SELECT 1 FROM history_db.fit_ap_resource_facts WHERE task_id=? OR session_id=?", identity,
        ).fetchone():
            raise PermissionError("resident AC resource task already has History or Facts")
        _commit_collection_finish(db, site, admission, **finish)
        task = db.execute(_COLLECTION_TASK_STATUS_SELECT + " WHERE ca.task_id=?", task_key).fetchone()
        terminal = (site.site_id, _OPERATION, admission.source_id, admission.generation_id, *endpoint,
                    finish["completed"], "CANCELLED", None, None, None, None, None)
        if (task is None or _collection_task_status(task).state != "CANCELLED" or task[6] != finish["completed"]
                or db.execute(history_query, identity).fetchone() != (*identity, *terminal)):
            raise PermissionError("resident AC resource cancellation readback differs")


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
        origins = tasks.execute(_ORIGIN_SELECT + " WHERE activation_sequence=? OR activation_sha256=?",
                                (owner["sequence"], activation_sha256))
        for origin in origins:
            if not matches_resident_ac_origin(origin, owner, activation_sha256, endpoints):
                raise PermissionError("resident AC resource origin differs from the active plan")
            task_id, session_id = origin[:2]
            endpoint = origin[7:10]
            task = tasks.execute(_COLLECTION_TASK_STATUS_SELECT + " WHERE ca.task_id=?", (task_id,)).fetchone()
            terminal = history.execute(
                f"SELECT {_HISTORY_COLUMNS} FROM collection_history_index WHERE task_id=?", (task_id,),
            ).fetchone()
            admitted = tasks.execute(
                "SELECT device_id,address_id,role FROM collection_admissions WHERE task_id=?", (task_id,),
            ).fetchone()
            if (task is None or _collection_task_status(task).state not in {"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"}
                    or task[:3] != (task_id, session_id, _OPERATION) or task[11:13] != source
                    or admitted != endpoint
                    or terminal != (task_id, session_id, site.site_id, _OPERATION, *source, *endpoint,
                                    task[6], task[4], task[5], *task[7:11])):
                raise PermissionError("resident AC resource Task, Session and History terminal is unconfirmed")
