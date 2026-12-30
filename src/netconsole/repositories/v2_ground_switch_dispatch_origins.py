"""Exact Tasks provenance for Ground switch rounds."""

import json
from contextlib import closing
from dataclasses import dataclass, replace
from ipaddress import ip_address
from time import time_ns

from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_unattended_plan_contract import validate_unattended_switch_targets
from netconsole.repositories.v2_integer_foundation import (
    _ground_switch_ac_round_schema_ready, _ground_switch_round_members_schema_ready,
    _ground_switch_cycle_origin_schema_ready, _ground_switch_dispatch_origin_schema_ready, _verify_collection_schema,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, _commit_collection_finish, _insert_collection_admission, _prepare_collection_finish,
    _require_collection_domains, _tasks_history_transaction, _tasks_transaction, _validate_scope,
)
from netconsole.repositories.v2_switch_runtime_origins import (
    SwitchRuntimeOrigin, _insert_switch_runtime_origin, switch_runtime_origin_schema_ready,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex


_OPERATIONS = ("SWITCH_LLDP", "SWITCH_PORT_INVENTORY")
_TARGET_FIELDS = ("operation", "device_id", "address_id", "role", "address")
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


@dataclass(frozen=True, slots=True)
class GroundSwitchCycleOrigin:
    site_id: int
    launch_id: str
    cycle_id: str
    source_id: int
    generation_id: int
    targets: tuple[tuple[str, int, int, str, str], ...]
    rounds_started: int
    rounds_completed: int
    created_at_ns: int
    closed_at_ns: int | None


def _require_endpoint(operation, address):
    if operation not in _OPERATIONS or type(address) is not str or "%" in address:
        raise ValueError("Ground switch dispatch requires an exact switch operation and endpoint")
    canonical = ip_address(address)
    if str(canonical) != address or canonical.is_unspecified or canonical.is_multicast or address == "255.255.255.255":
        raise ValueError("Ground switch dispatch requires an exact switch operation and endpoint")


def _cycle_targets(raw):
    targets = validate_unattended_switch_targets(raw)
    if not targets:
        raise ValueError("Ground switch cycle requires at least one exact target")
    return tuple(tuple(row[key] for key in _TARGET_FIELDS) for row in targets)


def _cycle_targets_json(targets):
    return json.dumps([dict(zip(_TARGET_FIELDS, target, strict=True)) for target in targets],
                      sort_keys=True, separators=(",", ":"))


def _read_cycle_origin(db, site_id, launch_id, cycle_id):
    if not _ground_switch_cycle_origin_schema_ready(db):
        return None
    row = db.execute(
        """SELECT source_id,generation_id,targets_json,rounds_started,rounds_completed,created_at_ns,closed_at_ns
           FROM ground_switch_cycle_origins WHERE launch_id=? AND cycle_id=?""",
        (launch_id, cycle_id),
    ).fetchone()
    if row is None:
        return None
    source_id, generation_id, targets_json, *progress = row
    targets = _cycle_targets(json.loads(targets_json))
    if _cycle_targets_json(targets) != targets_json:
        raise PermissionError("Ground switch cycle target order or encoding is unconfirmed")
    return GroundSwitchCycleOrigin(site_id, launch_id, cycle_id, source_id, generation_id, targets, *progress)


def read_ground_switch_cycle_origin(site, *, launch_id, cycle_id):
    """Read the original ordered endpoint scope and round boundaries from Tasks."""
    if not _hex(launch_id, 32) or not _hex(cycle_id, 32):
        raise ValueError("exact Ground switch launch and cycle required")
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        return _read_cycle_origin(db, site.site_id, launch_id, cycle_id)


def create_ground_switch_cycle_origin(site, *, launch_id, cycle_id, source_id, generation_id, targets):
    if not _hex(launch_id, 32) or not _hex(cycle_id, 32):
        raise ValueError("exact Ground switch launch and cycle required")
    origin = GroundSwitchCycleOrigin(site.site_id, launch_id, cycle_id, require_id(source_id),
                                    require_id(generation_id), _cycle_targets(targets), 0, 0, time_ns(), None)
    with _tasks_transaction(site) as db:
        _ground_switch_cycle_origin_schema_ready(db, create=True)
        db.execute("INSERT INTO ground_switch_cycle_origins VALUES(?,?,?,?,?,0,0,?,NULL)",
                   (launch_id, cycle_id, origin.source_id, origin.generation_id,
                    _cycle_targets_json(origin.targets), origin.created_at_ns))
        if _read_cycle_origin(db, site.site_id, launch_id, cycle_id) != origin:
            raise PermissionError("Ground switch cycle origin readback differs")
    return origin


def _round_members(dispatches):
    return [(item.dispatch.position, item.dispatch.dispatch_id, item.admission.task_id, item.admission.session_id)
            for item in dispatches]


def _require_round_membership(db, origin, members, *, allow_legacy=False):
    recorded = None
    if _ground_switch_round_members_schema_ready(db):
        recorded = db.execute(
            "SELECT round_number,members_json FROM ground_switch_round_members WHERE launch_id=? AND cycle_id=?",
            (origin.launch_id, origin.cycle_id),
        ).fetchone()
    if recorded == (origin.rounds_started, json.dumps(members, separators=(",", ":"))):
        return
    if recorded is None and allow_legacy and len(members) == len(origin.targets):
        # Earlier V2 releases proved a full ordered round through its saved endpoints.
        return
    raise PermissionError("Ground switch round differs from its original admitted membership")


def _write_cycle_progress(site, origin, updated, members=None, *, ac_round=None, require_membership=False):
    with _tasks_transaction(site, wait_for_readers=members is not None) as db:
        key = origin.launch_id, origin.cycle_id
        if _read_cycle_origin(db, site.site_id, *key) != origin or origin.closed_at_ns is not None:
            raise PermissionError("Ground switch cycle origin changed or closed")
        if members is not None:
            dispatches = _read_dispatch_origins(db, site.site_id, *key, updated.rounds_completed)
            persisted = tuple((item.admission.task_id, item.admission.session_id) for item in dispatches)
            if len(dispatches) != len(origin.targets) or members != persisted:
                raise PermissionError("Ground switch round members differ from the original cycle")
            _require_round_membership(db, origin, _round_members(dispatches), allow_legacy=True)
        if require_membership and origin.rounds_started:
            dispatches = _read_dispatch_origins(db, site.site_id, *key, origin.rounds_started)
            _require_round_membership(db, origin, _round_members(dispatches), allow_legacy=True)
        if updated.rounds_started != origin.rounds_started:
            if origin.rounds_started:
                dispatches = _read_dispatch_origins(db, site.site_id, *key, origin.rounds_started)
                _require_round_membership(db, origin, _round_members(dispatches), allow_legacy=True)
            _ground_switch_round_members_schema_ready(db, create=True)
            changed = db.execute(
                """INSERT INTO ground_switch_round_members VALUES (?,?,?,'[]')
                   ON CONFLICT (launch_id,cycle_id) DO UPDATE
                   SET round_number=excluded.round_number,members_json=excluded.members_json
                   WHERE ground_switch_round_members.round_number=?""",
                (*key, updated.rounds_started, origin.rounds_started),
            ).rowcount
            if changed != 1:
                raise PermissionError("Ground switch round membership could not advance")
        db.execute(
            """UPDATE ground_switch_cycle_origins SET rounds_started=?,rounds_completed=?,closed_at_ns=?
               WHERE launch_id=? AND cycle_id=?""",
            (updated.rounds_started, updated.rounds_completed, updated.closed_at_ns, *key),
        )
        if ac_round is not None:
            _ground_switch_ac_round_schema_ready(db, create=True)
            db.execute("INSERT INTO ground_switch_ac_round_batches VALUES(?,?,?,?,?)",
                       (*key, updated.rounds_started, *ac_round))
        if _read_cycle_origin(db, site.site_id, *key) != updated:
            raise PermissionError("Ground switch cycle progress readback differs")
    return updated


def start_ground_switch_round(site, origin, *, ac_batch_id=None, activation_sha256=None):
    if origin.rounds_started != origin.rounds_completed:
        raise PermissionError("prior Ground switch round is incomplete")
    ac_round = None
    if ac_batch_id is not None or activation_sha256 is not None:
        if not _hex(ac_batch_id, 32) or not _hex(activation_sha256, 64):
            raise ValueError("exact Ground switch AC batch and activation required")
        ac_round = activation_sha256, ac_batch_id
    return _write_cycle_progress(site, origin, replace(origin, rounds_started=origin.rounds_started + 1), ac_round=ac_round)


def require_ground_switch_ac_batch_admission(db, activation, batch_id):
    """Admit AC Tasks only against the currently open, bound Ground round."""
    if not _ground_switch_ac_round_schema_ready(db) or db.execute(
        """SELECT 1 FROM ground_switch_ac_round_batches AS b
           JOIN ground_switch_cycle_origins AS c USING(launch_id,cycle_id)
           WHERE b.batch_id=? AND b.activation_sha256=? AND b.launch_id=? AND b.cycle_id=?
             AND c.source_id=? AND c.generation_id=? AND c.closed_at_ns IS NULL
             AND c.rounds_started=b.round_number AND c.rounds_completed=b.round_number-1""",
        (batch_id, activation.record_sha256, activation.launch_id, activation.switch_cycle_id,
         activation.source_id, activation.generation_id),
    ).fetchone() is None:
        raise PermissionError("resident AC resource batch differs from the original open Ground round")


def read_ground_switch_ac_round_batch(site, origin, *, activation_sha256):
    """Read the predecessor's exact last AC batch and require a binding for each round."""
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        key = origin.launch_id, origin.cycle_id
        if (_read_cycle_origin(db, site.site_id, *key) != origin
                or not _ground_switch_ac_round_schema_ready(db)):
            raise PermissionError("resident switch AC recovery lacks the original Ground round bindings")
        rounds = db.execute(
            """SELECT COUNT(*),MAX(round_number),COUNT(CASE WHEN activation_sha256=? THEN 1 END)
               FROM ground_switch_ac_round_batches WHERE launch_id=? AND cycle_id=?""",
            (activation_sha256, *key),
        ).fetchone()
        if rounds != (origin.rounds_started,) * 3:
            raise PermissionError("resident switch AC round bindings differ from the original activation")
        row = db.execute(
            """SELECT batch_id FROM ground_switch_ac_round_batches
               WHERE launch_id=? AND cycle_id=? AND round_number=?""",
            (*key, origin.rounds_completed),
        ).fetchone()
        if row is None:
            raise PermissionError("resident switch AC recovery lacks the original completed round batch")
        return row[0]


def complete_ground_switch_round(site, origin, members):
    if origin.rounds_started != origin.rounds_completed + 1:
        raise PermissionError("Ground switch cycle has no open round")
    return _write_cycle_progress(site, origin, replace(origin, rounds_completed=origin.rounds_started), members)


def close_ground_switch_cycle(site, origin, *, require_membership=False):
    return _write_cycle_progress(site, origin, replace(origin, closed_at_ns=max(time_ns(), origin.created_at_ns)),
                                 require_membership=require_membership)


def admit_ground_switch_dispatch(site, *, launch_id, dispatch, operation, target, require_cycle_origin=False):
    if not _hex(launch_id, 32) or type(dispatch) is not GroundSwitchDispatch or target.kind != "switch":
        raise ValueError("exact Ground switch launch and dispatch required")
    _require_endpoint(operation, target.address)
    values = _validate_scope(site, operation, None, target.source_id, target.generation_id,
                             target.device_id, target.address_id, target.role)
    with _tasks_transaction(site) as db:
        cycle = _read_cycle_origin(db, site.site_id, launch_id, dispatch.cycle_id)
        if cycle is None and require_cycle_origin:
            raise PermissionError("Ground switch dispatch requires its original cycle")
        if cycle is not None:
            prior = _read_dispatch_origins(db, site.site_id, launch_id, cycle.cycle_id, dispatch.round_number)
            if (cycle.closed_at_ns is not None or cycle.rounds_started != dispatch.round_number
                    or cycle.rounds_completed >= dispatch.round_number or dispatch.position != len(prior) + 1
                    or dispatch.position > len(cycle.targets)
                    or cycle.targets[dispatch.position - 1] != (
                        operation, target.device_id, target.address_id, target.role, target.address,
                    ) or (cycle.source_id, cycle.generation_id) != (target.source_id, target.generation_id)):
                raise PermissionError("Ground switch dispatch differs from its exact open cycle round")
            prior_members = _round_members(prior)
            _require_round_membership(db, cycle, prior_members)
        _ground_switch_dispatch_origin_schema_ready(db, create=True)
        admission = _insert_collection_admission(db, values, operation, target.role, time_ns())
        db.execute(
            "INSERT INTO ground_switch_dispatch_origins VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (admission.task_id, admission.session_id, launch_id, dispatch.cycle_id, dispatch.round_number,
             dispatch.position, dispatch.dispatch_id, operation, target.source_id, target.generation_id,
             target.device_id, target.address_id, target.role, target.address),
        )
        if cycle is not None:
            prior_members.append((dispatch.position, dispatch.dispatch_id, admission.task_id, admission.session_id))
            changed = db.execute(
                """UPDATE ground_switch_round_members SET members_json=?
                   WHERE launch_id=? AND cycle_id=? AND round_number=?""",
                (json.dumps(prior_members, separators=(",", ":")), launch_id, cycle.cycle_id, dispatch.round_number),
            ).rowcount
            if changed != 1:
                raise PermissionError("Ground switch dispatch membership could not advance")
    return admission


def read_ground_switch_dispatch_origins(site, *, launch_id, cycle_id, round_number, require_membership=False):
    """Cold-read only admissions for the exact launch and round in dispatch order."""
    if not _hex(launch_id, 32) or not _hex(cycle_id, 32):
        raise ValueError("exact Ground switch launch and cycle required")
    require_id(round_number)
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        dispatches = _read_dispatch_origins(db, site.site_id, launch_id, cycle_id, round_number)
        if require_membership:
            origin = _read_cycle_origin(db, site.site_id, launch_id, cycle_id)
            if origin is None or round_number != origin.rounds_started:
                raise PermissionError("Ground switch membership requires the exact last started round")
            _require_round_membership(db, origin, _round_members(dispatches), allow_legacy=True)
        return dispatches


def _read_dispatch_origins(db, site_id, launch_id, cycle_id, round_number):
    cycle = _read_cycle_origin(db, site_id, launch_id, cycle_id)
    if not _ground_switch_dispatch_origin_schema_ready(db):
        if cycle is not None and round_number <= cycle.rounds_completed:
            raise PermissionError("completed Ground switch round lacks its original dispatches")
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
    if cycle is not None and (
        len(rows) > len(cycle.targets) or (rows and round_number > cycle.rounds_started)
        or (round_number <= cycle.rounds_completed and len(rows) != len(cycle.targets))
    ):
        raise PermissionError("Ground switch round membership differs from its cycle progress")
    origins = []
    for index, (position, dispatch_id, address, task_id, *scope) in enumerate(rows, 1):
        origin_scope, admission_scope, session_and_task = scope[:7], scope[7:14], scope[14:]
        session_id, operation, source_id, generation_id, device_id, address_id, role = origin_scope
        _require_endpoint(operation, address)
        if (position != index or origin_scope != admission_scope
                or session_and_task != [task_id, source_id, generation_id, task_id, None]):
            raise PermissionError("Ground switch dispatch origin differs from its original Task and Session")
        if cycle is not None and (
            cycle.targets[index - 1] != (operation, device_id, address_id, role, address)
            or (cycle.source_id, cycle.generation_id) != (source_id, generation_id)
        ):
            raise PermissionError("Ground switch dispatch differs from its original cycle selection")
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
        preclaim = ""
        if _ground_switch_cycle_origin_schema_ready(db):
            preclaim = """OR (t.state='ADMITTED' AND EXISTS (
                SELECT 1 FROM ground_switch_cycle_origins AS c
                WHERE c.launch_id=o.launch_id AND c.cycle_id=o.cycle_id
                  AND c.rounds_started=o.round_number AND c.rounds_completed<o.round_number
                  AND c.closed_at_ns IS NULL
            ))"""
        return tuple(db.execute(
            f"""SELECT o.task_id, o.launch_id, o.cycle_id, o.round_number
               FROM ground_switch_dispatch_origins AS o JOIN tasks AS t ON t.task_id=o.task_id
               WHERE o.task_id>? AND o.launch_id<>? AND o.source_id=? AND o.generation_id=?
                 AND (t.state IN ('DISPATCH_CLAIMED','RUNNING') {preclaim})
               ORDER BY o.task_id LIMIT ?""",
            (after_task_id, current_launch_id, source_id, generation_id, GROUND_SWITCH_RECOVERY_PAGE_SIZE),
        ))


def bind_ground_switch_raw(site, admission, *, launch_id, target, vendor, raw_file_id, receipt_file_id):
    """Persist the provisioned pair and frozen endpoint before a Ground Owner can claim dispatch."""
    with _tasks_transaction(site) as db:
        row = db.execute(
            """SELECT o.cycle_id,o.round_number,a.admitted_at_ns FROM ground_switch_dispatch_origins AS o
               JOIN collection_admissions AS a USING(task_id) JOIN tasks AS t USING(task_id)
               WHERE o.task_id=? AND o.launch_id=? AND t.state='ADMITTED' AND a.started_at_ns IS NULL""",
            (admission.task_id, launch_id),
        ).fetchone()
        if row is None:
            raise PermissionError("Ground switch Raw binding requires its original unclaimed dispatch")
        cycle_id, round_number, admitted_at = row
        origins = _read_dispatch_origins(db, site.site_id, launch_id, cycle_id, round_number)
        origin = next((item for item in origins if item.admission == admission), None)
        if origin is None or (admission.source_id, admission.generation_id, admission.device_id,
                              admission.address_id, admission.role, origin.address) != (
            target.source_id, target.generation_id, target.device_id, target.address_id, target.role, target.address,
        ):
            raise PermissionError("Ground switch Raw binding differs from its original endpoint")
        raw_origin = SwitchRuntimeOrigin(admission, launch_id, target.local_device_id, target.address,
                                         vendor, admitted_at, raw_file_id, receipt_file_id)
        _insert_switch_runtime_origin(db, raw_origin, ground_dispatch=origin.dispatch)


def _read_running_ground_switch_raw_origin(db, site_id, origin):
    admission, dispatch = origin.admission, origin.dispatch
    if (origin not in _read_dispatch_origins(db, site_id, origin.launch_id, dispatch.cycle_id, dispatch.round_number)
            or not switch_runtime_origin_schema_ready(db)):
        raise PermissionError("Ground switch dispatch lacks its original Raw binding")
    row = db.execute(
        """SELECT o.local_device_id,o.vendor,o.raw_file_id,o.receipt_file_id,o.proof_sha256,
                  a.admitted_at_ns,a.started_at_ns
           FROM switch_runtime_origins AS o JOIN collection_admissions AS a USING(task_id)
           JOIN tasks AS t USING(task_id)
           WHERE o.task_id=? AND o.session_id=? AND o.launch_id=? AND o.address=?
             AND t.state='RUNNING' AND a.started_at_ns IS NOT NULL AND a.completed_at_ns IS NULL
             AND o.raw_file_id IS NOT NULL AND o.receipt_file_id IS NOT NULL""",
        (admission.task_id, admission.session_id, origin.launch_id, origin.address),
    ).fetchone()
    if row is None:
        raise PermissionError("Ground switch dispatch lacks its original running Raw binding")
    local, vendor, raw, receipt, proof, admitted_at, started_at = row
    raw_origin = SwitchRuntimeOrigin(admission, origin.launch_id, local, origin.address, vendor, admitted_at, raw, receipt)
    if raw_origin.proof(ground_dispatch=dispatch) != proof:
        raise PermissionError("Ground switch Raw binding differs from its original dispatch")
    return raw_origin, started_at


def read_running_ground_switch_raw_origin(site, origin):
    _require_collection_domains(site, "tasks")
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        return _read_running_ground_switch_raw_origin(db, site.site_id, origin)


def archive_retired_ground_switch_raw(site, origin, *, current_launch_id, raw_origin, started_at, captured):
    """Archive the original running Task and sealed pair while the caller holds the native pins."""
    if not _hex(current_launch_id, 32) or origin.launch_id == current_launch_id:
        raise PermissionError("Ground switch Raw recovery requires a retired launch")
    admission = origin.admission
    if (captured.task_id, captured.session_id, captured.raw_file_id, captured.receipt_file_id) != (
        admission.task_id, admission.session_id, raw_origin.raw_file_id, raw_origin.receipt_file_id,
    ):
        raise PermissionError("Ground switch captured Raw differs from its original binding")
    result = _prepare_collection_finish(
        site, admission, outcome="RAW_ONLY", error_code="GROUND_SWITCH_WRITER_EXITED_AFTER_RAW",
        observed_at_ns=captured.observed_at_ns, raw_receipt_sha256=captured.raw_receipt_sha256,
        raw_file_id=captured.raw_file_id, receipt_file_id=captured.receipt_file_id, raw_locator=captured.raw_locator,
    )
    with _tasks_history_transaction(site, wait_for_readers=True) as db:
        if (_read_running_ground_switch_raw_origin(db, site.site_id, origin) != (raw_origin, started_at)
                or db.execute("SELECT 1 FROM history_db.collection_history_index WHERE task_id=?",
                              (admission.task_id,)).fetchone() is not None):
            raise PermissionError("Ground switch Raw origin or History changed before recovery")
        _commit_collection_finish(db, site, admission, **result)


def finish_retired_ground_switch_dispatch(site, origin, *, current_launch_id):
    """Settle the original dispatch while the caller holds close and empty Raw proofs."""
    if not _hex(current_launch_id, 32) or origin.launch_id == current_launch_id:
        raise PermissionError("Ground switch recovery requires a retired launch")
    admission, dispatch = origin.admission, origin.dispatch
    # Closing an old dispatch uses its historical endpoint, even after replacement.
    with site.transaction_guard(), closing(site._open("static")) as static:
        scope = static.execute(
            """SELECT d.kind,a.role,a.address FROM management_addresses a JOIN devices d USING(device_id)
               JOIN source_device_bindings b USING(device_id)
               WHERE d.device_id=? AND a.address_id=? AND b.source_id=? AND b.generation_id=? LIMIT 2""",
            (admission.device_id, admission.address_id, admission.source_id, admission.generation_id),
        ).fetchall()
        if scope != [("switch", admission.role, origin.address)]:
            raise PermissionError("Ground switch endpoint differs from the original dispatch")
    with _tasks_history_transaction(site) as db:
        origins = _read_dispatch_origins(db, site.site_id, origin.launch_id, dispatch.cycle_id, dispatch.round_number)
        if origin not in origins:
            raise PermissionError("Ground switch origin changed before recovery")
        timing = db.execute(
            """SELECT a.admitted_at_ns, a.started_at_ns, t.state
               FROM collection_admissions AS a JOIN tasks AS t USING(task_id)
               WHERE a.task_id=? AND t.state IN ('ADMITTED','DISPATCH_CLAIMED','RUNNING')
                 AND NOT EXISTS (SELECT 1 FROM history_db.collection_history_index WHERE task_id=a.task_id)""",
            (admission.task_id,),
        ).fetchone()
        if timing is None:
            raise PermissionError("Ground switch dispatch no longer has an unfinished Task without History")
        admitted_at, started_at, state = timing
        if state == "ADMITTED":
            cycle = _read_cycle_origin(db, site.site_id, origin.launch_id, dispatch.cycle_id)
            if (started_at is not None or cycle is None or cycle.closed_at_ns is not None
                    or cycle.rounds_started != dispatch.round_number
                    or cycle.rounds_completed >= dispatch.round_number):
                raise PermissionError("unclaimed Ground switch dispatch lacks its exact open cycle round")
        result = _prepare_collection_finish(
            site, admission, outcome="FAILED", error_code="RETIRED_LAUNCH_CLOSED_WITHOUT_RAW",
            observed_at_ns=max(time_ns(), admitted_at, started_at or 0),
        )
        _commit_collection_finish(db, site, admission, **result)
