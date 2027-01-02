"""Persist ordinary MR dispatch and radio cycle origins alongside native Tasks."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from ipaddress import ip_address
import json
from time import time_ns

from netconsole.repositories.v2_integer_foundation import (
    _finite_batch_origin_schema_ready, _verify_collection_schema,
    _mr_channel_busy_dispatch_radio_schema_ready, _mr_radio_statistics_dispatch_radio_schema_ready,
    _mr_runtime_dispatch_origin_schema_ready,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, CollectionHistoryItem, _COLLECTION_TASK_STATUS_SELECT, _collection_task_status,
    _commit_collection_finish, _insert_collection_admission, _prepare_collection_finish,
    _require_collection_domains, _require_committed_admission, _tasks_history_transaction, _tasks_transaction,
    _validate_scope,
)
from netconsole.repositories.v2_persistent_mr_mesh_link import _observation_contract, _qualify
from netconsole.services.online_mr.v2_native_mr_radio_statistics import SUPPORTED_AR5DRV_RADIOS
from netconsole.storage.v2_catalog_operator_receipt import _hex


_CHANNEL_BUSY = "MR_CHANNEL_BUSY"
_RADIO_STATISTICS = "MR_RADIO_STATISTICS"
_RADIO_RESIDENT_CYCLES = "mr_radio_statistics_resident_cycles"
_RADIO_RESIDENT_CYCLES_DDL = """CREATE TABLE mr_radio_statistics_resident_cycles (
    launch_id TEXT NOT NULL CHECK(length(launch_id)=32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    cycle_id TEXT NOT NULL CHECK(length(cycle_id)=32 AND cycle_id NOT GLOB '*[^0-9a-f]*'),
    scope_sha256 TEXT NOT NULL CHECK(length(scope_sha256)=64 AND scope_sha256 NOT GLOB '*[^0-9a-f]*'),
    round_count INTEGER NOT NULL CHECK(round_count >= 0),
    PRIMARY KEY(launch_id,cycle_id)
) STRICT, WITHOUT ROWID"""
_RADIO_CYCLE_ROUNDS = "mr_radio_statistics_cycle_rounds"
_RADIO_CYCLE_ROUNDS_DDL = """CREATE TABLE mr_radio_statistics_cycle_rounds (
    task_id INTEGER PRIMARY KEY REFERENCES collection_admissions(task_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id)=32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    cycle_id TEXT NOT NULL CHECK(length(cycle_id)=32 AND cycle_id NOT GLOB '*[^0-9a-f]*'),
    round_number INTEGER NOT NULL CHECK(round_number > 0),
    address TEXT NOT NULL,
    radio INTEGER NOT NULL CHECK(radio BETWEEN 1 AND 3),
    period_seconds INTEGER NOT NULL CHECK(period_seconds BETWEEN 5 AND 3600),
    scope_sha256 TEXT NOT NULL CHECK(length(scope_sha256)=64 AND scope_sha256 NOT GLOB '*[^0-9a-f]*'),
    round_count INTEGER,
    CHECK((round_number=1 AND round_count IS NOT NULL AND round_count > 0)
          OR (round_number>1 AND round_count IS NULL)),
    UNIQUE(launch_id,cycle_id,round_number)
) STRICT"""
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


def _radio_cycle_schema(db, *, create=False):
    return _finite_batch_origin_schema_ready(
        db, _RADIO_CYCLE_ROUNDS, _RADIO_CYCLE_ROUNDS_DDL, "MR radio cycle rounds", create=create,
    )


def _validate_radio_cycle(launch_id, cycle_id, address, radio, period_seconds):
    if (not _hex(launch_id, 32) or not _hex(cycle_id, 32) or launch_id == "0" * 32
            or type(address) is not str or "%" in address or str(ip_address(address)) != address
            or type(radio) is not int or radio not in SUPPORTED_AR5DRV_RADIOS
            or type(period_seconds) is not int or not 5 <= period_seconds <= 3600):
        raise ValueError("invalid MR radio cycle scope")


def _radio_cycle_digest(admission, launch_id, cycle_id, round_number, address, radio, period_seconds):
    scope = (admission.site_id, admission.task_id, admission.session_id, admission.operation,
             admission.source_id, admission.generation_id, admission.device_id, admission.address_id, admission.role,
             launch_id, cycle_id, round_number, address, radio, period_seconds)
    return sha256(json.dumps(scope, separators=(",", ":")).encode("ascii")).hexdigest()


def _resident_cycle_digest(values, launch_id, cycle_id, address, radio, period_seconds, plan_sha256):
    if not _hex(plan_sha256, 64):
        raise ValueError("invalid resident MR radio plan revision")
    scope = (values[0], *values[2:], _RADIO_STATISTICS, launch_id, cycle_id, address, radio, period_seconds, plan_sha256)
    return sha256(json.dumps(scope, separators=(",", ":")).encode("ascii")).hexdigest()


def _resident_cycle_schema(db, *, create=False):
    return _finite_batch_origin_schema_ready(
        db, _RADIO_RESIDENT_CYCLES, _RADIO_RESIDENT_CYCLES_DDL, "resident MR radio cycles", create=create,
    )


def _read_resident_cycle(db, launch_id, cycle_id, expected_digest):
    row = db.execute(
        "SELECT scope_sha256,round_count FROM mr_radio_statistics_resident_cycles WHERE launch_id=? AND cycle_id=?",
        (launch_id, cycle_id),
    ).fetchone() if _resident_cycle_schema(db) else None
    if (row[0] if row is not None else None) != expected_digest:
        raise PermissionError("resident MR radio cycle differs from its original plan binding")
    return row[1] if row is not None else None


def bind_resident_mr_radio_cycle(site, *, launch_id, cycle_id, source_id, generation_id, device_id, address_id,
                                 role, address, radio, period_seconds, plan_sha256):
    """Record the exact plan and a zero-round boundary before opening its dispatch gate."""
    _validate_radio_cycle(launch_id, cycle_id, address, radio, period_seconds)
    values = _validate_scope(site, _RADIO_STATISTICS, None, source_id, generation_id, device_id, address_id, role)
    digest = _resident_cycle_digest(values, launch_id, cycle_id, address, radio, period_seconds, plan_sha256)
    with _tasks_transaction(site) as db:
        _resident_cycle_schema(db, create=True)
        _radio_cycle_schema(db, create=True)
        if db.execute(
            "SELECT 1 FROM mr_radio_statistics_cycle_rounds WHERE launch_id=? AND cycle_id=? LIMIT 1",
            (launch_id, cycle_id),
        ).fetchone() or db.execute(
            "SELECT 1 FROM mr_radio_statistics_resident_cycles WHERE launch_id=? AND cycle_id=?",
            (launch_id, cycle_id),
        ).fetchone():
            raise PermissionError("resident MR radio cycle identity was already used")
        db.execute("INSERT INTO mr_radio_statistics_resident_cycles VALUES (?,?,?,0)", (launch_id, cycle_id, digest))


def admit_mr_radio_cycle_round(site, *, target, launch_id, cycle_id, round_number, address, radio, period_seconds,
                                resident_plan_sha256=None):
    """Bind the original Task and Session before provisioning Raw or dispatching."""
    _validate_radio_cycle(launch_id, cycle_id, address, radio, period_seconds)
    if target.site_id != site.site_id or type(round_number) is not int or round_number < 1:
        raise ValueError("invalid MR radio cycle round")
    values = _validate_scope(site, _RADIO_STATISTICS, None, target.source.source_id, target.source.generation_id,
                             target.device_id, target.address_id, target.role)
    resident_digest = None if resident_plan_sha256 is None else _resident_cycle_digest(
        values, launch_id, cycle_id, address, radio, period_seconds, resident_plan_sha256,
    )
    with _tasks_transaction(site) as db:
        _radio_cycle_schema(db, create=True)
        resident_count = _read_resident_cycle(db, launch_id, cycle_id, resident_digest)
        if resident_count is not None and resident_count != round_number - 1:
            raise PermissionError("resident MR radio cycle round is out of sequence")
        if round_number == 1 and db.execute(
            """SELECT 1 FROM mr_radio_statistics_cycle_rounds r
               JOIN collection_admissions a USING(task_id) JOIN tasks t USING(task_id)
               WHERE a.source_id=? AND a.generation_id=? AND a.device_id=?
                 AND t.state NOT IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED') LIMIT 1""",
            (target.source.source_id, target.source.generation_id, target.device_id),
        ).fetchone():
            raise PermissionError("MR radio cycle has an unfinished original round")
        if round_number > 1:
            # Keep the admitted count on round one so a lost tail is detectable.
            prior = db.execute(
                """SELECT r.task_id,a.session_id,a.operation,a.source_id,a.generation_id,a.device_id,a.address_id,a.role,
                          r.address,r.radio,r.period_seconds,r.scope_sha256,r.round_count
                   FROM mr_radio_statistics_cycle_rounds r JOIN collection_admissions a USING(task_id)
                   WHERE r.launch_id=? AND r.cycle_id=? AND r.round_number=1""", (launch_id, cycle_id),
            ).fetchone()
            if prior is None or prior[2:11] != (
                _RADIO_STATISTICS, *values[2:6], target.role, address, radio, period_seconds,
            ) or prior[12] != round_number - 1 or prior[11] != _radio_cycle_digest(
                CollectionAdmission(site.site_id, *prior[:8]), launch_id, cycle_id, 1, address, radio, period_seconds,
            ) or not db.execute(
                """SELECT 1 FROM mr_radio_statistics_cycle_rounds r JOIN tasks t USING(task_id)
                   WHERE r.launch_id=? AND r.cycle_id=? AND r.round_number=?
                     AND t.state IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED')""",
                (launch_id, cycle_id, round_number - 1),
            ).fetchone():
                raise PermissionError("MR radio cycle round does not continue its original scope")
            db.execute("UPDATE mr_radio_statistics_cycle_rounds SET round_count=? WHERE task_id=?",
                       (round_number, prior[0]))
        admitted = _insert_collection_admission(db, values, _RADIO_STATISTICS, target.role, time_ns())
        db.execute("INSERT INTO mr_radio_statistics_cycle_rounds VALUES (?,?,?,?,?,?,?,?,?)", (
            admitted.task_id, launch_id, cycle_id, round_number, address, radio, period_seconds,
            _radio_cycle_digest(admitted, launch_id, cycle_id, round_number, address, radio, period_seconds),
            1 if round_number == 1 else None,
        ))
        if resident_count is not None:
            db.execute(
                "UPDATE mr_radio_statistics_resident_cycles SET round_count=? WHERE launch_id=? AND cycle_id=?",
                (round_number, launch_id, cycle_id),
            )
    return admitted


def finish_mr_radio_cycle_pre_dispatch_failure(site, admission, *, launch_id, cycle_id, error_code):
    """Settle the same admitted cycle round before releasing its reservation."""
    if admission.operation != _RADIO_STATISTICS or not _hex(launch_id, 32) or not _hex(cycle_id, 32):
        raise ValueError("invalid MR radio cycle preparation failure scope")
    prepared = _prepare_collection_finish(site, admission, outcome="FAILED", error_code=error_code)
    with _tasks_history_transaction(site) as db:
        _require_committed_admission(db, admission)
        if not _radio_cycle_schema(db):
            raise PermissionError("MR radio cycle preparation failure lacks its original binding")
        row = db.execute(
            """SELECT t.state,r.round_number,r.address,r.radio,r.period_seconds,r.scope_sha256
               FROM mr_radio_statistics_cycle_rounds r JOIN collection_admissions a USING(task_id)
               JOIN tasks t USING(task_id)
               WHERE r.task_id=? AND r.launch_id=? AND r.cycle_id=? AND a.started_at_ns IS NULL""",
            (admission.task_id, launch_id, cycle_id),
        ).fetchone()
        if row is None or row[0] not in {"ADMITTED", "FAILED"} or row[-1] != _radio_cycle_digest(
            admission, launch_id, cycle_id, *row[1:-1],
        ):
            raise PermissionError("MR radio cycle preparation failure differs from its original round")
        # A cycle admission that never started cannot have dispatch proof.
        _read_radio_cycle_dispatch(
            db, admission, None, has_origins=_mr_runtime_dispatch_origin_schema_ready(db),
            has_radios=_mr_radio_statistics_dispatch_radio_schema_ready(db),
        )
        if db.execute("SELECT 1 FROM history_db.mr_radio_statistics_facts WHERE session_id=? LIMIT 1",
                      (admission.session_id,)).fetchone():
            raise PermissionError("MR radio cycle preparation failure already has Facts")
        _commit_collection_finish(db, site, admission, **prepared)


def require_mr_radio_cycle_terminal(site, *, launch_id, cycle_id, source_id, generation_id,
                                    device_id, address_id, role, address, radio, period_seconds,
                                    resident_plan_sha256=None):
    """Prove only original cycle rounds, with exact terminal Tasks and History."""
    _validate_radio_cycle(launch_id, cycle_id, address, radio, period_seconds)
    values = _validate_scope(site, _RADIO_STATISTICS, None, source_id, generation_id, device_id, address_id, role)
    resident_digest = None if resident_plan_sha256 is None else _resident_cycle_digest(
        values, launch_id, cycle_id, address, radio, period_seconds, resident_plan_sha256,
    )
    _require_collection_domains(site, "tasks", "history")
    with site.transaction_guard(), closing(site._open("tasks")) as tasks, closing(site._open("history")) as history:
        tasks.execute("BEGIN")
        history.execute("BEGIN")
        _verify_collection_schema(tasks, "tasks")
        _verify_collection_schema(history, "history")
        _qualify(history, site.site_id, operation=_RADIO_STATISTICS)
        if not _radio_cycle_schema(tasks):
            raise PermissionError("MR radio cycle has no durable original rounds")
        resident_count = _read_resident_cycle(tasks, launch_id, cycle_id, resident_digest)
        rounds = tasks.execute(
            """SELECT task_id,round_number,address,radio,period_seconds,scope_sha256,round_count
               FROM mr_radio_statistics_cycle_rounds WHERE launch_id=? AND cycle_id=? ORDER BY round_number""",
            (launch_id, cycle_id),
        )
        count = None
        verified = []
        for expected, (task_id, position, saved_address, saved_radio, saved_period, digest, round_count) in enumerate(rounds, 1):
            if expected == 1:
                count = round_count
            row = tasks.execute(_COLLECTION_TASK_STATUS_SELECT + " WHERE ca.task_id=?", (task_id,)).fetchone()
            if row is None or row[2] != _RADIO_STATISTICS or row[11:13] != (source_id, generation_id):
                raise PermissionError("MR radio cycle round Task differs from its original scope")
            admitted = CollectionAdmission(site.site_id, task_id, row[1], _RADIO_STATISTICS,
                                           source_id, generation_id, device_id, address_id, role)
            _require_committed_admission(tasks, admitted)
            if (position, saved_address, saved_radio, saved_period, digest) != (
                expected, address, radio, period_seconds,
                _radio_cycle_digest(admitted, launch_id, cycle_id, expected, address, radio, period_seconds),
            ):
                raise PermissionError("MR radio cycle round differs from its original scope")
            verified.append(require_mr_radio_round_terminal(tasks, history, admitted, launch_id, address, radio))
        if resident_count == 0 and not verified:
            return ()
        if not verified or len(verified) != count or (resident_count is not None and resident_count != count):
            raise PermissionError("MR radio cycle lacks its complete original rounds")
        return tuple(verified)


def require_mr_radio_round_terminal(tasks, history, admission, launch_id, address, radio):
    """Reconcile one bounded history row with its terminal Task and dispatch."""
    _require_committed_admission(tasks, admission)
    row = tasks.execute(_COLLECTION_TASK_STATUS_SELECT + " WHERE ca.task_id=?", (admission.task_id,)).fetchone()
    status = _collection_task_status(row)
    item = history.execute(
        """SELECT task_id,session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                  observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
           FROM collection_history_index WHERE task_id=?""", (admission.task_id,),
    ).fetchone()
    if status.state not in {"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"} or item != (
        admission.task_id, admission.session_id, admission.site_id, _RADIO_STATISTICS, admission.source_id,
        admission.generation_id, admission.device_id, admission.address_id, admission.role,
        status.completed_at_ns, status.outcome, status.fact_count, *row[7:11],
    ):
        raise PermissionError("MR radio cycle terminal Task, Session or History is unconfirmed")
    if status.outcome in {"OBSERVED", "RAW_ONLY"} and item[12] is None:
        raise PermissionError("MR radio cycle terminal lacks its original Raw")
    if status.outcome != "OBSERVED" and (status.fact_count is not None or history.execute(
        "SELECT 1 FROM mr_radio_statistics_facts WHERE session_id=? LIMIT 1", (admission.session_id,),
    ).fetchone()):
        raise PermissionError("MR radio cycle non-observation cannot retain Facts")
    (started,) = tasks.execute("SELECT started_at_ns FROM collection_admissions WHERE task_id=?", (admission.task_id,)).fetchone()
    origin = _read_radio_cycle_dispatch(
        tasks, admission, started, has_origins=_mr_runtime_dispatch_origin_schema_ready(tasks),
        has_radios=_mr_radio_statistics_dispatch_radio_schema_ready(tasks),
    )
    if origin is not None and (origin.launch_id, origin.address, origin.radio) != (launch_id, address, radio):
        raise PermissionError("MR radio cycle dispatch differs from its original scope")
    if item[12] is not None and (origin is None or (origin.raw_file_id, origin.receipt_file_id) != item[13:15]):
        raise PermissionError("MR radio cycle terminal Raw differs from its dispatch")
    return CollectionHistoryItem(*item), origin


def _read_radio_cycle_dispatch(db, admission, started, *, has_origins, has_radios):
    origin = db.execute(
        """SELECT session_id,launch_id,address,local_device_id,directory_id,raw_file_id,receipt_file_id,scope_sha256
           FROM mr_runtime_dispatch_origins WHERE task_id=?""", (admission.task_id,),
    ).fetchone() if has_origins else None
    radio = db.execute("SELECT radio FROM mr_radio_statistics_dispatch_radios WHERE task_id=?", (admission.task_id,)
                       ).fetchone() if has_radios else None
    if origin is None and radio is None and started is None:
        return None
    if origin is None or origin[0] != admission.session_id or radio is None or type(started) is not int or started < 1:
        raise PermissionError("MR radio cycle lacks the original dispatch proof")
    return MrRuntimeDispatchOrigin(admission, *origin[1:], started, radio[0])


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
