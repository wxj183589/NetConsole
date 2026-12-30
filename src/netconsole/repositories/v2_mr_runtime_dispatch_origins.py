"""Persist the origin of ordinary MR dispatches alongside their native Tasks."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import json
from time import time_ns

from netconsole.repositories.v2_integer_foundation import (
    _mr_channel_busy_dispatch_radio_schema_ready, _mr_radio_statistics_dispatch_radio_schema_ready,
    _mr_runtime_dispatch_origin_schema_ready,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _commit_collection_finish, _prepare_collection_finish,
    _require_collection_domains, _require_committed_admission, _tasks_history_transaction,
)
from netconsole.repositories.v2_persistent_mr_mesh_link import _observation_contract
from netconsole.storage.v2_catalog_operator_receipt import _hex


_CHANNEL_BUSY = "MR_CHANNEL_BUSY"
_RADIO_STATISTICS = "MR_RADIO_STATISTICS"
_OPERATIONS = ("MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", _CHANNEL_BUSY, _RADIO_STATISTICS)
_RUNNING_ORIGIN = """SELECT a.task_id,a.session_id,a.operation,a.source_id,a.generation_id,a.device_id,a.address_id,a.role,
                            o.launch_id,o.address,o.local_device_id,o.directory_id,o.raw_file_id,o.receipt_file_id,
                            o.scope_sha256,a.started_at_ns,r.radio
                     FROM mr_runtime_dispatch_origins o JOIN collection_admissions a USING(task_id,session_id)
                     JOIN tasks t USING(task_id)
                     LEFT JOIN ({radios}) r ON r.task_id=o.task_id AND a.operation=r.operation
                     WHERE t.state='RUNNING' AND (a.operation IN (?,?) OR (a.operation IN (?,?) AND r.radio IS NOT NULL))
                       AND a.started_at_ns IS NOT NULL AND a.completed_at_ns IS NULL"""


@dataclass(frozen=True, slots=True)
class MrRuntimeDispatchOrigin:
    admission: CollectionAdmission
    launch_id: str
    address: str
    local_device_id: int
    directory_id: str
    raw_file_id: str
    receipt_file_id: str
    scope_sha256: str
    started_at_ns: int
    radio: int | None


def _running_origin_sql(db):
    radios = ["SELECT NULL AS task_id,NULL AS radio,NULL AS operation WHERE 0"]
    if _mr_channel_busy_dispatch_radio_schema_ready(db):
        radios.append("SELECT task_id,radio,'MR_CHANNEL_BUSY' FROM mr_channel_busy_dispatch_radios")
    if _mr_radio_statistics_dispatch_radio_schema_ready(db):
        radios.append("SELECT task_id,radio,'MR_RADIO_STATISTICS' FROM mr_radio_statistics_dispatch_radios")
    return _RUNNING_ORIGIN.format(radios=" UNION ALL ".join(radios))


def _scope_digest(slot, launch_id):
    target = slot.target
    enrollment = slot.reservation.enrollment
    values = (
        launch_id, target.site_id, slot.operation, slot.task_id, slot.session_id, slot.sequence,
        target.source.source_id, target.source.generation_id, target.source.local_device_id,
        target.device_id, target.address_id, target.role, slot.address,
        enrollment.approved_root_volume_id, enrollment.approved_root_file_id, slot.reservation.guard_file_id,
        slot.static_file_id, slot.tasks_file_id, slot.history_file_id, slot.directory_id,
        slot.raw_file_id, slot.receipt_file_id,
    )
    if slot.operation in {_CHANNEL_BUSY, _RADIO_STATISTICS}:
        values += (slot.radio,)
    return sha256(json.dumps(values, separators=(",", ":")).encode("ascii")).hexdigest()


def record_mr_runtime_dispatch_origin(db, admission, slot, launch_id):
    """Record the exact prepared files in the transaction that starts dispatch."""
    target = slot.target
    if (slot.operation not in _OPERATIONS or not _hex(launch_id, 32) or launch_id == "0" * 32
            or CollectionAdmission(target.site_id, slot.task_id, slot.session_id, slot.operation,
                                   target.source.source_id, target.source.generation_id,
                                   target.device_id, target.address_id, target.role) != admission):
        raise PermissionError("ordinary MR dispatch origin differs from the exact admission")
    _mr_runtime_dispatch_origin_schema_ready(db, create=True)
    db.execute(
        "INSERT INTO mr_runtime_dispatch_origins VALUES (?,?,?,?,?,?,?,?,?)",
        (slot.task_id, slot.session_id, launch_id, slot.address, target.source.local_device_id,
         slot.directory_id, slot.raw_file_id, slot.receipt_file_id, _scope_digest(slot, launch_id)),
    )
    if slot.operation == _CHANNEL_BUSY:
        _mr_channel_busy_dispatch_radio_schema_ready(db, create=True)
        db.execute("INSERT INTO mr_channel_busy_dispatch_radios VALUES (?,?)", (slot.task_id, slot.radio))
    elif slot.operation == _RADIO_STATISTICS:
        _mr_radio_statistics_dispatch_radio_schema_ready(db, create=True)
        db.execute("INSERT INTO mr_radio_statistics_dispatch_radios VALUES (?,?)", (slot.task_id, slot.radio))


def read_retired_mr_runtime_dispatch_origins(site, *, current_launch, source, generation, after_task_id, limit):
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        if not _mr_runtime_dispatch_origin_schema_ready(db):
            return ()
        rows = db.execute(
            _running_origin_sql(db) + " AND o.launch_id<>? AND a.source_id=? AND a.generation_id=? AND a.task_id>?"
            " ORDER BY a.task_id LIMIT ?", (*_OPERATIONS, current_launch, source, generation, after_task_id, limit),
        ).fetchall()
    return tuple(MrRuntimeDispatchOrigin(CollectionAdmission(site.site_id, *row[:8]), *row[8:]) for row in rows)


def require_mr_radio_statistics_dispatch_radio(site, task_id, radio):
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        if (not _mr_radio_statistics_dispatch_radio_schema_ready(db) or db.execute(
            "SELECT radio FROM mr_radio_statistics_dispatch_radios WHERE task_id=?", (task_id,),
        ).fetchone() != (radio,)):
            raise PermissionError("MR radio statistics receipt differs from the task's approved radio")


def require_mr_runtime_dispatch_scope(origin, slot):
    if ((slot.address, slot.target.source.local_device_id, slot.directory_id, slot.raw_file_id, slot.receipt_file_id)
            != (origin.address, origin.local_device_id, origin.directory_id, origin.raw_file_id, origin.receipt_file_id)
            or slot.radio != origin.radio or _scope_digest(slot, origin.launch_id) != origin.scope_sha256):
        raise PermissionError("ordinary MR dispatch storage or target changed")


def finish_retired_mr_runtime_dispatch(site, origin, slot, projection):
    require_mr_runtime_dispatch_scope(origin, slot)
    admission = origin.admission
    if projection is None:
        prepared = _prepare_collection_finish(
            site, admission, outcome="FAILED", error_code="RETIRED_LAUNCH_CLOSED_WITHOUT_RAW",
            observed_at_ns=max(time_ns(), origin.started_at_ns),
        )
    else:
        if projection.slot != slot or projection.received_ns < origin.started_at_ns:
            raise PermissionError("ordinary MR completion differs from its original capture")
        prepared = _prepare_collection_finish(
            site, admission, outcome="RAW_ONLY", error_code="RETIRED_LAUNCH_CLOSED_WITH_RAW",
            observed_at_ns=projection.received_ns, raw_receipt_sha256=projection.receipt_sha256,
            raw_file_id=slot.raw_file_id, receipt_file_id=slot.receipt_file_id,
            raw_locator=f"{admission.operation.lower()}/session-{admission.session_id}/{slot.sequence}.raw",
        )
    with _tasks_history_transaction(site) as db:
        _require_committed_admission(db, admission)
        if not _mr_runtime_dispatch_origin_schema_ready(db):
            raise PermissionError("ordinary MR dispatch origin disappeared")
        row = db.execute(_running_origin_sql(db) + " AND a.task_id=?", (*_OPERATIONS, admission.task_id)).fetchone()
        if row is None or MrRuntimeDispatchOrigin(CollectionAdmission(site.site_id, *row[:8]), *row[8:]) != origin:
            raise PermissionError("ordinary MR dispatch origin changed before recovery")
        observation_table, _, _ = _observation_contract(admission.operation)
        if db.execute(
            f"""SELECT 1 FROM history_db.collection_history_index WHERE task_id=? OR session_id=?
                UNION ALL SELECT 1 FROM history_db.{observation_table} WHERE session_id=? LIMIT 1""",
            (admission.task_id, admission.session_id, admission.session_id),
        ).fetchone():
            raise PermissionError("ordinary MR dispatch already has committed History")
        _commit_collection_finish(db, site, admission, **prepared)
