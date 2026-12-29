"""Exact Tasks provenance for Ground switch rounds."""

from contextlib import closing
from dataclasses import dataclass
from ipaddress import ip_address
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _ground_switch_dispatch_origin_schema_ready, _verify_collection_schema
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _commit_collection_finish, _insert_collection_admission, _prepare_collection_finish,
    _require_collection_domains, _tasks_history_transaction, _tasks_transaction, _validate_scope,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex


_OPERATIONS = ("SWITCH_LLDP", "SWITCH_PORT_INVENTORY")
GROUND_SWITCH_RECOVERY_PAGE_SIZE = 64


@dataclass(frozen=True, slots=True)
class GroundSwitchDispatch:
    cycle_id: str
    round_number: int
    position: int
    dispatch_id: str

    def __post_init__(self):
        if not _hex(self.cycle_id, 32) or not _hex(self.dispatch_id, 32) or not 1 <= require_id(self.position) <= 4:
            raise ValueError("exact Ground switch dispatch required")
        require_id(self.round_number)


@dataclass(frozen=True, slots=True)
class GroundSwitchDispatchOrigin:
    launch_id: str
    dispatch: GroundSwitchDispatch
    admission: CollectionAdmission
    address: str


def _require_endpoint(operation, address):
    if operation not in _OPERATIONS or type(address) is not str or "%" in address:
        raise ValueError("Ground switch dispatch requires an exact switch operation and endpoint")
    canonical = ip_address(address)
    if str(canonical) != address or canonical.is_unspecified or canonical.is_multicast or address == "255.255.255.255":
        raise ValueError("Ground switch dispatch requires an exact switch operation and endpoint")


def admit_ground_switch_dispatch(site, *, launch_id, dispatch, operation, target):
    if not _hex(launch_id, 32) or type(dispatch) is not GroundSwitchDispatch or target.kind != "switch":
        raise ValueError("exact Ground switch launch and dispatch required")
    _require_endpoint(operation, target.address)
    values = _validate_scope(site, operation, None, target.source_id, target.generation_id,
                             target.device_id, target.address_id, target.role)
    with _tasks_transaction(site) as db:
        _ground_switch_dispatch_origin_schema_ready(db, create=True)
        admission = _insert_collection_admission(db, values, operation, target.role, time_ns())
        db.execute(
            "INSERT INTO ground_switch_dispatch_origins VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (admission.task_id, admission.session_id, launch_id, dispatch.cycle_id, dispatch.round_number,
             dispatch.position, dispatch.dispatch_id, operation, target.source_id, target.generation_id,
             target.device_id, target.address_id, target.role, target.address),
        )
    return admission


def read_ground_switch_dispatch_origins(site, *, launch_id, cycle_id, round_number):
    """Cold-read only admissions for the exact launch and round in dispatch order."""
    if not _hex(launch_id, 32) or not _hex(cycle_id, 32):
        raise ValueError("exact Ground switch launch and cycle required")
    require_id(round_number)
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        return _read_dispatch_origins(db, site.site_id, launch_id, cycle_id, round_number)


def _read_dispatch_origins(db, site_id, launch_id, cycle_id, round_number):
    if not _ground_switch_dispatch_origin_schema_ready(db):
        return ()
    rows = db.execute(
        """SELECT o.position, o.dispatch_id, o.address, o.task_id, o.session_id, o.operation,
                  o.source_id, o.generation_id, o.device_id, o.address_id, o.role,
                  a.session_id, a.operation, a.source_id, a.generation_id, a.device_id, a.address_id, a.role,
                  s.task_id, s.source_id, s.generation_id, t.task_id, t.parent_task_id
           FROM ground_switch_dispatch_origins AS o
           LEFT JOIN collection_admissions AS a ON a.task_id=o.task_id
           LEFT JOIN sessions AS s ON s.session_id=o.session_id
           LEFT JOIN tasks AS t ON t.task_id=o.task_id
           WHERE o.launch_id=? AND o.cycle_id=? AND o.round_number=? ORDER BY o.position""",
        (launch_id, cycle_id, round_number),
    ).fetchall()
    origins = []
    for index, (position, dispatch_id, address, task_id, *scope) in enumerate(rows, 1):
        origin_scope, admission_scope, session_and_task = scope[:7], scope[7:14], scope[14:]
        session_id, operation, source_id, generation_id, device_id, address_id, role = origin_scope
        _require_endpoint(operation, address)
        if (position != index or origin_scope != admission_scope
                or session_and_task != [task_id, source_id, generation_id, task_id, None]):
            raise PermissionError("Ground switch dispatch origin differs from its original Task and Session")
        dispatch = GroundSwitchDispatch(cycle_id, round_number, position, dispatch_id)
        admission = CollectionAdmission(site_id, task_id, session_id, operation, source_id,
                                        generation_id, device_id, address_id, role)
        origins.append(GroundSwitchDispatchOrigin(launch_id, dispatch, admission, address))
    return tuple(origins)


def read_retired_ground_switch_candidates(site, *, current_launch_id, source_id, generation_id, after_task_id):
    """Page unfinished old dispatches for the exact local collector identity."""
    if not _hex(current_launch_id, 32) or type(after_task_id) is not int or after_task_id < 0:
        raise ValueError("invalid Ground switch recovery scope")
    source_id, generation_id = require_id(source_id), require_id(generation_id)
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        if not _ground_switch_dispatch_origin_schema_ready(db):
            return ()
        return tuple(db.execute(
            """SELECT o.task_id, o.launch_id, o.cycle_id, o.round_number
               FROM ground_switch_dispatch_origins AS o JOIN tasks AS t ON t.task_id=o.task_id
               WHERE o.task_id>? AND o.launch_id<>? AND o.source_id=? AND o.generation_id=?
                 AND t.state IN ('DISPATCH_CLAIMED','RUNNING')
               ORDER BY o.task_id LIMIT ?""",
            (after_task_id, current_launch_id, source_id, generation_id, GROUND_SWITCH_RECOVERY_PAGE_SIZE),
        ))


def finish_retired_ground_switch_dispatch(site, origin, *, current_launch_id):
    """Settle the original dispatch while the caller holds close and empty Raw proofs."""
    if not _hex(current_launch_id, 32) or origin.launch_id == current_launch_id:
        raise PermissionError("Ground switch recovery requires a retired launch")
    admission, dispatch = origin.admission, origin.dispatch
    with _tasks_history_transaction(site) as db:
        origins = _read_dispatch_origins(db, site.site_id, origin.launch_id, dispatch.cycle_id, dispatch.round_number)
        if origin not in origins:
            raise PermissionError("Ground switch origin changed before recovery")
        timing = db.execute(
            """SELECT a.admitted_at_ns, a.started_at_ns
               FROM collection_admissions AS a JOIN tasks AS t USING(task_id)
               WHERE a.task_id=? AND t.state IN ('DISPATCH_CLAIMED','RUNNING')
                 AND NOT EXISTS (SELECT 1 FROM history_db.collection_history_index WHERE task_id=a.task_id)""",
            (admission.task_id,),
        ).fetchone()
        if timing is None:
            raise PermissionError("Ground switch dispatch no longer has an unfinished Task without History")
        result = _prepare_collection_finish(
            site, admission, outcome="FAILED", error_code="RETIRED_LAUNCH_CLOSED_WITHOUT_RAW",
            observed_at_ns=max(time_ns(), timing[0], timing[1] or 0),
        )
        _commit_collection_finish(db, site, admission, **result)
