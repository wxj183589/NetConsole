"""Exact Tasks provenance for Ground switch rounds."""

from contextlib import closing
from dataclasses import dataclass
from ipaddress import ip_address
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _verify_collection_schema, _verify_exact_table
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _insert_collection_admission, _require_collection_domains, _tasks_transaction, _validate_scope,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex


_OPERATIONS = ("SWITCH_LLDP", "SWITCH_PORT_INVENTORY")
_TABLE = "ground_switch_dispatch_origins"
_DDL = """CREATE TABLE ground_switch_dispatch_origins (
    task_id INTEGER PRIMARY KEY REFERENCES collection_admissions(task_id),
    session_id INTEGER NOT NULL UNIQUE REFERENCES sessions(session_id),
    launch_id TEXT NOT NULL CHECK(length(launch_id) = 32 AND launch_id NOT GLOB '*[^0-9a-f]*'),
    cycle_id TEXT NOT NULL CHECK(length(cycle_id) = 32 AND cycle_id NOT GLOB '*[^0-9a-f]*'),
    round_number INTEGER NOT NULL CHECK(round_number > 0),
    position INTEGER NOT NULL CHECK(position BETWEEN 1 AND 4),
    dispatch_id TEXT NOT NULL UNIQUE CHECK(length(dispatch_id) = 32 AND dispatch_id NOT GLOB '*[^0-9a-f]*'),
    operation TEXT NOT NULL CHECK(operation IN ('SWITCH_LLDP', 'SWITCH_PORT_INVENTORY')),
    source_id INTEGER NOT NULL CHECK(source_id > 0),
    generation_id INTEGER NOT NULL CHECK(generation_id > 0),
    device_id INTEGER NOT NULL CHECK(device_id > 0),
    address_id INTEGER NOT NULL CHECK(address_id > 0),
    role TEXT NOT NULL CHECK(role IN ('PRIMARY', 'BACKUP')),
    address TEXT NOT NULL CHECK(length(address) BETWEEN 1 AND 45),
    UNIQUE(launch_id, cycle_id, round_number, position)
) STRICT"""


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


def _origin_schema(db, *, create=False):
    objects = db.execute(
        "SELECT type,name FROM main.sqlite_schema WHERE name=? OR (tbl_name=? AND sql IS NOT NULL)",
        (_TABLE, _TABLE),
    ).fetchall()
    if not objects:
        if not create:
            return False
        db.execute(_DDL)
    elif objects != [("table", _TABLE)]:
        raise ValueError("Ground switch dispatch origin schema has unexpected objects")
    _verify_exact_table(db, _TABLE, _DDL, "Ground switch dispatch origin")
    if db.execute("SELECT 1 FROM main.sqlite_schema WHERE type='trigger' AND tbl_name IN "
                  "('tasks', 'sessions', 'collection_admissions')").fetchone():
        raise ValueError("Ground switch dispatch requires unmodified admission writers")
    return True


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
        _origin_schema(db, create=True)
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
        if not _origin_schema(db):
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
        admission = CollectionAdmission(site.site_id, task_id, session_id, operation, source_id,
                                        generation_id, device_id, address_id, role)
        origins.append(GroundSwitchDispatchOrigin(launch_id, dispatch, admission, address))
    return tuple(origins)
