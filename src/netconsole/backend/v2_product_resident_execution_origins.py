"""Read resident execution identities from the native persistence authorities."""

from dataclasses import dataclass, replace

from netconsole.backend.v2_product_runtime_heartbeat import _SLOT_COUNT
from netconsole.backend.v2_product_runtime_heartbeat_recovery import read_resident_heartbeat_window
from netconsole.backend.v2_product_runtime_mr_mesh_recovery import require_mr_radio_cycle_raw
from netconsole.backend.v2_product_runtime_resident_optical import _OPERATIONS
from netconsole.backend.v2_product_runtime_resident_switch import _require_switch_cycle
from netconsole.core.v2_unattended_plan_contract import AC_PLAN_FIELD, MR_RADIO_PLAN_FIELD, OPTICAL_PLAN_FIELD
from netconsole.repositories import v2_ac_mesh_runtime_origins as ac_mesh
from netconsole.repositories import v2_ac_resource_resident_origins as ac_resource
from netconsole.repositories.v2_ground_switch_dispatch_origins import read_ground_switch_dispatch_origins
from netconsole.repositories.v2_integer_foundation import _ground_switch_ac_round_schema_ready
from netconsole.repositories.v2_mr_runtime_dispatch_origins import (
    _radio_cycle_digest, _radio_cycle_schema, _read_resident_cycle, _resident_cycle_digest,
    require_mr_radio_round_terminal,
)
from netconsole.repositories.v2_online_mr_sessions import read_online_mr_resident_cycle
from netconsole.repositories.v2_parent_child_journal import (
    ResidentOpticalRound,
    read_parent_children,
    read_parent_journal,
    read_resident_optical_cycle,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission,
    _COLLECTION_TASK_STATUS_SELECT,
    _collection_task_status,
    _require_committed_admission,
    _validate_scope,
)
from netconsole.repositories.v2_resident_probe_execution import resident_probe_execution_schema
from netconsole.storage.v2_catalog_operator_receipt import _hex


@dataclass(frozen=True, slots=True)
class ExecutionMember:
    admission: CollectionAdmission
    run_id: int | None = None
    parent_task_id: int | None = None
    raw_file_ids: tuple[str, str] | None = None


@dataclass(frozen=True, slots=True)
class ExecutionUnit:
    key: int
    members: tuple[ExecutionMember, ...]
    round_number: int | None = None
    run_id: str | None = None
    parent_task_id: str | None = None
    state: str | None = None


def _endpoint(row):
    return tuple(row[key] for key in ("device_id", "address_id", "role", "address"))


def _member(owner, task_id, session_id, operation, endpoint, *, run_id=None, parent_task_id=None):
    return ExecutionMember(
        CollectionAdmission(owner["plan"]["site_id"], task_id, session_id, operation, owner["source_id"],
                            owner["generation_id"], *endpoint[:3]),
        run_id, parent_task_id,
    )


def _starting_round(high_water, before):
    return high_water if before is None else min(high_water, before - 1)


def _ac_batch_members(db, owner, activation_sha256, batch_id):
    endpoints = {_endpoint(row) for row in owner["plan"][AC_PLAN_FIELD]}
    if not ac_resource._origin_schema(db):
        return ()
    rows = db.execute(
        ac_resource._ORIGIN_SELECT + " WHERE (activation_sequence=? OR activation_sha256=?) AND batch_id=?"
        " ORDER BY task_id LIMIT ?",
        (owner["sequence"], activation_sha256, batch_id, len(endpoints) + 1),
    ).fetchall()
    if (len(rows) > len(endpoints) or len({row[7:] for row in rows}) != len(rows)
            or any(not ac_resource.matches_resident_ac_origin(row, owner, activation_sha256, endpoints)
                   for row in rows)):
        raise PermissionError("resident AC batch differs from its original selection")
    return tuple(_member(owner, row[0], row[1], "AC_FIT_AP_RESOURCES", row[7:]) for row in rows)


def switch_units(site, db, owner, activation_sha256, before):
    cycle = _require_switch_cycle(site, owner)
    ac_targets = owner["plan"].get(AC_PLAN_FIELD, ())
    if ac_targets and cycle.rounds_started and not _ground_switch_ac_round_schema_ready(db):
        raise PermissionError("resident switch cycle lacks its AC round bindings")
    for number in range(_starting_round(cycle.rounds_started, before), 0, -1):
        dispatches = read_ground_switch_dispatch_origins(
            site, launch_id=cycle.launch_id, cycle_id=cycle.cycle_id, round_number=number,
        )
        members = tuple(ExecutionMember(dispatch.admission) for dispatch in dispatches)
        batch_id = None
        if ac_targets:
            binding = db.execute(
                "SELECT activation_sha256,batch_id FROM ground_switch_ac_round_batches "
                "WHERE launch_id=? AND cycle_id=? AND round_number=?", (cycle.launch_id, cycle.cycle_id, number),
            ).fetchone()
            if binding is None or binding[0] != activation_sha256:
                raise PermissionError("resident switch AC round is outside the original activation")
            batch_id = binding[1]
            ac = _ac_batch_members(db, owner, activation_sha256, batch_id)
            if number <= cycle.rounds_completed and len(ac) != len(ac_targets):
                raise PermissionError("resident switch round lacks its original AC admissions")
            members += ac
        if number <= cycle.rounds_completed:
            state = "COMPLETED"
        elif cycle.closed_at_ns is not None:
            state = "UNCONFIRMED"
        else:
            state = "RUNNING"
        yield ExecutionUnit(number, members, round_number=number, run_id=batch_id, state=state)


def ac_batch_units(_site, db, owner, activation_sha256, before):
    if not ac_resource._origin_schema(db):
        return
    before = before or 0
    rows = db.execute(
        """SELECT batch_id,MIN(task_id) AS first_task
           FROM ac_resource_resident_origins WHERE activation_sequence=? OR activation_sha256=?
           GROUP BY batch_id HAVING (?=0 OR first_task<?) ORDER BY first_task DESC""",
        (owner["sequence"], activation_sha256, before, before),
    )
    for batch_id, first_task in rows:
        members = _ac_batch_members(db, owner, activation_sha256, batch_id)
        state = "UNCONFIRMED" if len(members) < len(owner["plan"][AC_PLAN_FIELD]) else None
        yield ExecutionUnit(first_task, members, run_id=batch_id, state=state)


def optical_units(site, db, owner, activation_sha256, before):
    cycle_id = owner["optical_cycle_id"]
    cycle, _ = read_resident_optical_cycle(site, cycle_id)
    expected = owner["launch_id"], activation_sha256, owner["source_id"], owner["generation_id"]
    if cycle is None or cycle[:4] != expected:
        raise PermissionError("resident optical cycle differs from its original activation")
    endpoints = {_endpoint(target): target for target in owner["plan"][OPTICAL_PLAN_FIELD]}
    for number in range(_starting_round(cycle[4], before), 0, -1):
        row = db.execute(
            "SELECT launch_id,activation_sha256,source_id,generation_id,parent_task_id "
            "FROM resident_optical_rounds WHERE cycle_id=? AND round_number=?", (cycle_id, number),
        ).fetchone()
        if row is None or row[:4] != expected:
            raise PermissionError("resident optical round differs from its original activation")
        binding = ResidentOpticalRound(cycle_id, number, *expected)
        parent_id = row[4]
        parent = read_parent_journal(site, parent_id)
        if (parent.operation, parent.idempotency_key) != ("FIT_AP_OPTICAL_PARENT", binding.idempotency_key):
            raise PermissionError("resident optical round belongs to a different parent Task")
        frozen = parent.restore_scope()
        points = {int(item.device_id): item for item in frozen.targets}
        members = []
        for child in read_parent_children(site, parent_id):
            identity, attempt = child.identity, child.latest_attempt
            target = points.get(identity.scope_target_id)
            if target is None or len(target.addresses) != 1:
                raise PermissionError("resident optical child is outside its original scope")
            address = target.addresses[0]
            selected = endpoints.get((identity.scope_target_id, int(address.address_id), address.role, address.address))
            if selected is None or target.ac_id != str(selected["ac_id"]):
                raise PermissionError("resident optical child is outside its original selection")
            if attempt is None:
                continue
            if (attempt.source_id, attempt.generation_id) != expected[2:]:
                raise PermissionError("resident optical child is outside its original collector generation")
            if identity.child_kind == "FIT_AP_OPTICAL":
                endpoint = selected["device_id"], selected["address_id"], selected["role"]
            elif identity.child_kind == "AC_RESOURCES":
                endpoint = selected["ac_id"], selected["ac_address_id"], selected["role"]
            else:
                raise PermissionError("resident optical child operation differs from its original selection")
            if endpoint != (identity.target_id, identity.address_id, identity.address_role):
                raise PermissionError("resident optical child endpoint differs from its original selection")
            members.append(_member(owner, attempt.owner_task_id, attempt.owner_session_id,
                                   _OPERATIONS[identity.child_kind], endpoint, parent_task_id=parent_id))
        state = {"SUCCEEDED": "COMPLETED", "PARTIAL": "PARTIAL", "FAILED": "FAILED",
                 "CANCELLED": "CANCELLED", "DRAIN_UNCONFIRMED": "UNCONFIRMED"}.get(parent.aggregate_state, "RUNNING")
        yield ExecutionUnit(number, tuple(members), round_number=number, parent_task_id=str(parent_id), state=state)


def mr_units(site, db, owner, _activation_sha256, before):
    binding = owner.get("mr_cycle")
    if binding is None:
        return
    endpoints = tuple(map(_endpoint, binding["targets"]))
    sessions = read_online_mr_resident_cycle(
        site, launch_id=owner["launch_id"], cycle_id=binding["cycle_id"],
        target_ids=tuple(endpoint[:2] for endpoint in endpoints), period_seconds=owner["plan"]["period_seconds"],
    )
    if sessions is None or tuple((s.device_id, s.address_id, s.role, s.address) for s in sessions) != endpoints:
        raise PermissionError("resident MR sessions differ from their original selection")
    session_ids = tuple(session.online_session_id for session in sessions)
    placeholders = ",".join("?" for _ in session_ids)
    high_water = dict(db.execute(
        f"SELECT online_session_id,MAX(round_number) FROM mr_online_session_rounds "
        f"WHERE online_session_id IN ({placeholders}) GROUP BY online_session_id", session_ids,
    ))
    for number in range(_starting_round(max(high_water.values(), default=0), before), 0, -1):
        members = []
        confirmed = 0
        for session, endpoint in zip(sessions, endpoints, strict=True):
            session_id = session.online_session_id
            if high_water.get(session_id, 0) < number:
                continue
            row = db.execute(
                "SELECT task_id,session_id,confirmed FROM mr_online_session_rounds "
                "WHERE online_session_id=? AND round_number=?",
                (session_id, number),
            ).fetchone()
            if row is None:
                raise PermissionError("resident MR session lacks an admitted round")
            members.append(_member(owner, row[0], row[1], "MR_MESH_LINK", endpoint, run_id=session_id))
            confirmed += row[2]
        yield ExecutionUnit(number, tuple(members), round_number=number,
                            state=None if confirmed == len(sessions) else "RUNNING")


def mr_radio_units(runtime, site, root, db, history, owner, before):
    cycle_id = owner.get("mr_radio_cycle_id")
    targets = owner["plan"].get(MR_RADIO_PLAN_FIELD)
    if cycle_id is None or not targets:
        return
    target, = targets
    endpoint = _endpoint(target)
    launch = owner["launch_id"]
    address, radio, period = target["address"], target["radio"], owner["plan"]["period_seconds"]
    scope = _validate_scope(site, "MR_RADIO_STATISTICS", None, owner["source_id"], owner["generation_id"], *endpoint[:3])
    # ACTIVE's predecessor is the exact claim used to bind the original cycle.
    digest = _resident_cycle_digest(scope, launch, cycle_id, address, radio, period, owner["previous_sha256"])
    count = _read_resident_cycle(db, launch, cycle_id, digest)
    if not _radio_cycle_schema(db):
        raise PermissionError("resident MR radio cycle lacks its round schema")
    rows = db.execute(
        """SELECT r.round_number,r.task_id,a.session_id,r.address,r.radio,r.period_seconds,r.scope_sha256,t.state
           FROM mr_radio_statistics_cycle_rounds r
           JOIN collection_admissions a USING(task_id)
           JOIN tasks t USING(task_id)
           WHERE r.launch_id=? AND r.cycle_id=?
             AND (? IS NULL OR r.round_number<?)
           ORDER BY r.round_number DESC""",
        (launch, cycle_id, before, before),
    )
    expected = _starting_round(count, before)
    for number, task_id, session_id, saved_address, saved_radio, saved_period, saved_digest, state in rows:
        member = _member(owner, task_id, session_id, "MR_RADIO_STATISTICS", endpoint)
        if (number != expected or (saved_address, saved_radio, saved_period) != (address, radio, period)
                or saved_digest != _radio_cycle_digest(member.admission, launch, cycle_id, number, address, radio, period)):
            raise PermissionError("resident MR radio round differs from its original selection")
        if state in {"COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"}:
            item, origin = require_mr_radio_round_terminal(db, history, member.admission, launch, address, radio)
            require_mr_radio_cycle_raw(runtime, site, root, item, origin)
        else:
            _require_committed_admission(db, member.admission)
        yield ExecutionUnit(number, (member,), round_number=number)
        expected -= 1
    if expected > 0:
        raise PermissionError("resident MR radio cycle lacks an original round")


def ac_mesh_units(_site, db, owner, _activation_sha256, before):
    if not ac_mesh._exact_origin_table(db, ac_mesh._RESIDENT_TABLE, ac_mesh._RESIDENT_DDL):
        return
    if not ac_mesh._origin_schema(db):
        raise PermissionError("resident AC Mesh-Link lacks ordinary Task origins")
    endpoints = {_endpoint(row) for row in owner["plan"]["ac_mesh_link"]}
    rows = db.execute(
        """SELECT r.task_id,o.session_id,o.launch_id,a.device_id,a.address_id,a.role,r.address,
                  o.proof_sha256,r.proof_sha256
           FROM ac_mesh_resident_rounds r LEFT JOIN ac_mesh_runtime_origins o USING(task_id)
           LEFT JOIN collection_admissions a USING(task_id) WHERE r.cycle_id=? AND (? IS NULL OR r.task_id<?)
           ORDER BY r.task_id DESC""",
        (owner["ac_mesh_cycle_id"], before, before),
    )
    for task_id, session_id, launch_id, *scope in rows:
        endpoint, origin_sha256, round_sha256 = tuple(scope[:4]), scope[4], scope[5]
        if (launch_id != owner["launch_id"] or endpoint not in endpoints or not _hex(origin_sha256, 64)
                or round_sha256 != ac_mesh._resident_round_digest(owner["ac_mesh_cycle_id"], endpoint[3], origin_sha256)):
            raise PermissionError("resident AC Mesh-Link Task differs from its original binding")
        yield ExecutionUnit(task_id, (_member(owner, task_id, session_id, "AC_MESH_LINK", endpoint),))


def probe_units(runtime, root, control, db, owner, activation_sha256, operation, before):
    if not resident_probe_execution_schema(db):
        return
    # One Heartbeat unit per native window keeps multi-target page sizes bounded.
    group = "round_number" if operation == "QUICK_PING" else "run_id"
    scope = (owner["sequence"], activation_sha256, operation)
    groups = db.execute(
        f"""SELECT DISTINCT {group} FROM resident_probe_executions
            WHERE (activation_sequence=? OR activation_sha256=?) AND operation=?
              AND (? IS NULL OR {group}<?) ORDER BY {group} DESC""",
        (*scope, before, before),
    )
    targets = {(target["device_id"], target["address_id"]) for target in owner["plan"][operation.lower()]}
    for (key,) in groups:
        limit = len(targets) if operation == "QUICK_PING" else _SLOT_COUNT
        rows = db.execute(
            f"""SELECT task_id,session_id,launch_id,activation_sequence,activation_sha256,round_number,run_id,
                       slot_number,source_id,generation_id,device_id,address_id,role
                FROM resident_probe_executions WHERE (activation_sequence=? OR activation_sha256=?)
                  AND operation=? AND {group}=? ORDER BY slot_number,task_id LIMIT ?""",
            (*scope, key, limit + 1),
        ).fetchall()
        round_number, run_id = rows[0][5:7]
        if len(rows) > limit or any(
            row[2:7] != (owner["launch_id"], owner["sequence"], activation_sha256, round_number, run_id)
            or row[8:10] != (owner["source_id"], owner["generation_id"]) or row[10:12] not in targets
            for row in rows
        ):
            raise PermissionError("resident probe task differs from its original activation and selected endpoint")
        if operation == "HEARTBEAT" and any(
            row[7] != slot or row[10:] != rows[0][10:] for slot, row in enumerate(rows, 1)
        ):
            raise PermissionError("resident Heartbeat slots differ from their original run")
        members = tuple(_member(owner, row[0], row[1], operation, row[10:], run_id=run_id) for row in rows)
        state = None
        if operation == "HEARTBEAT":
            raw_pairs = read_resident_heartbeat_window(
                runtime, root, control, launch_id=owner["launch_id"], run_id=run_id,
                admissions=tuple(member.admission for member in members),
            )
            if raw_pairs is None:
                state = "UNCONFIRMED"
            else:
                members = tuple(replace(member, raw_file_ids=pair) for member, pair in zip(members, raw_pairs, strict=True))
        elif len(members) != len(targets):
            state = "UNCONFIRMED"
        yield ExecutionUnit(key, members, round_number=round_number,
                            run_id=None if run_id is None else str(run_id), state=state)


def read_execution_task(db, history, member):
    admission = member.admission
    row = db.execute(_COLLECTION_TASK_STATUS_SELECT + " WHERE ca.task_id=?", (admission.task_id,)).fetchone()
    scope = db.execute(
        """SELECT a.device_id,a.address_id,a.role,a.admitted_at_ns,a.started_at_ns,a.error_code,t.parent_task_id
           FROM collection_admissions a JOIN tasks t USING(task_id) WHERE a.task_id=?""", (admission.task_id,),
    ).fetchone()
    if (row is None or scope is None or row[:3] != (admission.task_id, admission.session_id, admission.operation)
            or row[11:13] != (admission.source_id, admission.generation_id)
            or scope[:3] != (admission.device_id, admission.address_id, admission.role)
            or scope[6] != member.parent_task_id):
        raise PermissionError("resident execution differs from its admitted Task or Session")
    status = _collection_task_status(row)
    if member.raw_file_ids is not None and status.raw_receipt_sha256 is not None and row[8:10] != member.raw_file_ids:
        raise PermissionError("resident execution Raw objects differ from the original window slots")
    evidence = history.execute(
        """SELECT session_id,site_id,operation,source_id,generation_id,device_id,address_id,role,
                  observed_at_ns,outcome,fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator
           FROM collection_history_index WHERE task_id=?""", (admission.task_id,),
    ).fetchone()
    if evidence is not None and evidence != (
        admission.session_id, admission.site_id, admission.operation, admission.source_id, admission.generation_id,
        admission.device_id, admission.address_id, admission.role, status.completed_at_ns, status.outcome,
        status.fact_count, *row[7:11],
    ):
        raise PermissionError("resident execution History differs from the original Task and Session")
    return {
        "task_id": str(status.task_id), "session_id": str(status.session_id),
        "run_id": None if member.run_id is None else str(member.run_id),
        "operation": admission.operation, "state": status.state, "outcome": status.outcome,
        "admitted_at_ns": str(scope[3]), "started_at_ns": None if scope[4] is None else str(scope[4]),
        "completed_at_ns": None if status.completed_at_ns is None else str(status.completed_at_ns),
        "failure_reason": scope[5],
        "history": None if evidence is None else {
            "fact_count": status.fact_count, "raw_receipt_sha256": status.raw_receipt_sha256,
        },
    }
