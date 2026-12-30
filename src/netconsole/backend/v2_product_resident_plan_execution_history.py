"""Bounded resident execution history independent of the saved Static plan."""

from contextlib import ExitStack, closing
from hashlib import sha256
import re

from netconsole.backend import v2_product_resident_execution_origins as origins
from netconsole.backend import v2_product_runtime_resident_plan as resident
from netconsole.backend.v2_product_runtime_resident_plan import (
    _PENDING_ACTIONS,
    _canonical,
    _read_claim_syslog_run,
    _read_history,
    _same_intent,
    _uses_bound_syslog_listener,
)
from netconsole.backend.v2_product_runtime_syslog_history import (
    _read_runtime_close,
    _require_resident_syslog_owner,
    _runtime_allocation_evidence,
    _syslog_task_raw_scope,
)
from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_unattended_plan_contract import AC_MESH_PLAN_FIELD, AC_PLAN_FIELD, OPTICAL_PLAN_FIELD, SWITCH_PLAN_FIELD
from netconsole.repositories.v2_integer_foundation import _verify_collection_schema
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from netconsole.repositories.v2_resident_probe_execution import resident_probe_execution_schema


_SOURCES = ("SWITCH", "FIT_AP_OPTICAL", "MR_MESH_LINK", "SYSLOG", "AC_FIT_AP_RESOURCES", "AC_MESH_LINK", "QUICK_PING", "HEARTBEAT")
_TERMINAL = frozenset(("COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"))
_CURSOR = re.compile(r"v1[.]([1-9][0-9]{0,18})[.](0|[1-9][0-9]{0,18})[.]([1-9][0-9]{0,18})[.]([0-7])[.]([1-9][0-9]{0,18})")


class ResidentExecutionQueryError(ValueError):
    """Malformed page or a cursor used with a different filter."""


def _decode_cursor(cursor, site_id, generation):
    if cursor is None:
        return None
    match = _CURSOR.fullmatch(cursor) if type(cursor) is str else None
    if match is None:
        raise ResidentExecutionQueryError("invalid resident execution cursor")
    site, plan, sequence, source, key = map(int, match.groups())
    if (site, plan) != (site_id, generation or 0):
        raise ResidentExecutionQueryError("resident execution cursor scope changed")
    try:
        return require_id(sequence), source, require_id(key)
    except ValueError as exc:
        raise ResidentExecutionQueryError("invalid resident execution cursor") from exc


def _owners(runtime, control, held, records):
    for index, record in enumerate(records):
        if record["action"] == "ACTIVE":
            prior = records[index - 1]
            if ("switch_syslog_run_id" not in record and _uses_bound_syslog_listener(record["plan"])
                    and prior["action"] in _PENDING_ACTIONS and prior["launch_id"] == record["launch_id"]
                    and _same_intent(prior, record)):
                run_id = _read_claim_syslog_run(runtime, control, held, prior)
                if run_id is not None:
                    # Syslog-only activations may retain the listener in the claim only.
                    yield {**record, "switch_syslog_run_id": run_id}
                    continue
            yield record
        elif (record["action"] in _PENDING_ACTIONS and _uses_bound_syslog_listener(record["plan"])
              and (index + 1 == len(records) or records[index + 1]["action"] != "ACTIVE")):
            run_id = _read_claim_syslog_run(runtime, control, held, record)
            if run_id is not None:
                # A claim may have owned a listener before ACTIVE. Only its proven run can be listed.
                yield {**record, "switch_syslog_run_id": run_id}


def _syslog_units(runtime, site, control, history, owner, before, *, current):
    run_id = owner["switch_syslog_run_id"]
    with ExitStack() as held:
        evidence, allocation = _runtime_allocation_evidence(runtime, control, held, site, run_id, run_id, run_id)
        _require_resident_syslog_owner(allocation, owner)
        try:
            closed = _read_runtime_close(runtime, evidence, allocation)
        except FileNotFoundError:
            closed = None
        state = "COMPLETED" if closed is not None else "RUNNING" if current else "UNCONFIRMED"
        prefix = f"syslog/run-{run_id}-session-{run_id}-stream-{run_id}/"
        scope = (prefix, prefix[:-1] + "0")
        rows = history.execute(
            """SELECT task_id,session_id,raw_locator,raw_receipt_sha256,raw_file_id,receipt_file_id,fact_count
               FROM collection_history_index WHERE operation='SYSLOG' AND raw_locator>=? AND raw_locator<?
                 AND (? IS NULL OR task_id<?) ORDER BY task_id DESC""", (*scope, before, before),
        )
        found = False
        for task_id, session_id, locator, digest, raw_id, receipt_id, count in rows:
            *run, segment_id = _syslog_task_raw_scope(locator)
            if tuple(run) != (run_id, run_id, run_id) or (closed is not None and segment_id > closed.segments):
                raise PermissionError("resident Syslog task lies outside the exact run")
            retained, proof = evidence.read_with_admission(segment_id)
            if ((proof.task_id, proof.session_id) != (task_id, session_id)
                    or (retained.slot.raw_file_id, retained.slot.receipt_file_id,
                        retained.seal.receipt_sha256, retained.seal.count) != (raw_id, receipt_id, digest, count)):
                raise PermissionError("resident Syslog Task and Session differ from the original segment proof")
            found = True
            admission = CollectionAdmission(site.site_id, task_id, session_id, "SYSLOG", None, None, None, None, None)
            yield origins.ExecutionUnit(task_id, (origins.ExecutionMember(admission, run_id),), run_id=str(run_id))
        if not found and before is None:
            # The allocation alone proves a run, including a closed empty listener.
            if closed is not None and closed.segments:
                state = "UNCONFIRMED"
            yield origins.ExecutionUnit(1, (), run_id=str(run_id), state=state)


def _wire_item(owner, source, unit, tasks, *, current):
    task_states = {task["state"] for task in tasks}
    if unit.state is not None:
        state = unit.state
    elif not task_states <= _TERMINAL:
        state = "RUNNING" if current and "DRAIN_UNCONFIRMED" not in task_states else "UNCONFIRMED"
    elif task_states == {"COMPLETED"}:
        state = "COMPLETED"
    elif task_states == {"CANCELLED"}:
        state = "CANCELLED"
    elif task_states == {"FAILED"}:
        state = "FAILED"
    else:
        state = "PARTIAL"
    if (state == "RUNNING" and not current or any(
        task["state"] in _TERMINAL and task["history"] is None for task in tasks
    )):
        state = "UNCONFIRMED"
    if state == "COMPLETED" and task_states - {"COMPLETED"}:
        raise PermissionError("completed resident execution differs from its original Tasks")
    started = min((int(task["started_at_ns"]) for task in tasks if task["started_at_ns"] is not None), default=None)
    completed = None
    if tasks and state in {"COMPLETED", "PARTIAL", "FAILED", "CANCELLED"} and all(
        task["completed_at_ns"] is not None for task in tasks
    ):
        completed = max(int(task["completed_at_ns"]) for task in tasks)
    reasons = {task["failure_reason"] for task in tasks if task["state"] != "COMPLETED"}
    failure_reason = next(iter(reasons)) if len(reasons) == 1 else None
    return {
        "execution_key": f"{owner['sequence']}.{source}.{unit.key}",
        "plan_generation": str(owner.get("plan_generation", 1)),
        "activation_sequence": str(owner["sequence"]), "origin_launch_id": owner["launch_id"],
        "source": source, "round_number": unit.round_number, "run_id": unit.run_id,
        "parent_task_id": unit.parent_task_id, "state": state,
        "started_at_ns": None if started is None else str(started),
        "completed_at_ns": None if completed is None else str(completed), "failure_reason": failure_reason,
        "tasks": tasks,
    }


def _unindexed_sources(db, owners):
    missing = set()
    probes_indexed = resident_probe_execution_schema(db)
    for owner in owners:
        if owner["action"] != "ACTIVE":
            continue
        plan = owner["plan"]
        for operation in ("QUICK_PING", "HEARTBEAT"):
            if plan[operation.lower()] and not (probes_indexed and db.execute(
                "SELECT 1 FROM resident_probe_executions WHERE activation_sequence=? AND operation=? LIMIT 1",
                (owner["sequence"], operation),
            ).fetchone()):
                missing.add(operation)
        if plan["mr_mesh_link"] and "mr_cycle" not in owner:
            missing.add("MR_MESH_LINK")
        if plan["syslog_enabled"] and "switch_syslog_run_id" not in owner:
            missing.add("SYSLOG")
    return sorted(missing)


def _execution_units(runtime, site, root, control, db, history, owner, source, before, *, current):
    if source == "SYSLOG":
        if "switch_syslog_run_id" in owner:
            yield from _syslog_units(runtime, site, control, history, owner, before, current=current)
        return
    if owner["action"] != "ACTIVE":
        return
    plan = owner["plan"]
    activation_sha256 = sha256(_canonical(owner)).hexdigest()
    if source in {"QUICK_PING", "HEARTBEAT"}:
        if plan[source.lower()]:
            yield from origins.probe_units(runtime, root, control, db, owner, activation_sha256, source, before)
        return
    fields = {
        "SWITCH": (SWITCH_PLAN_FIELD, origins.switch_units),
        "FIT_AP_OPTICAL": (OPTICAL_PLAN_FIELD, origins.optical_units),
        "MR_MESH_LINK": ("mr_mesh_link", origins.mr_units),
        "AC_FIT_AP_RESOURCES": (AC_PLAN_FIELD, origins.ac_batch_units),
        "AC_MESH_LINK": (AC_MESH_PLAN_FIELD, origins.ac_mesh_units),
    }
    field, reader = fields[source]
    if plan.get(field) and not (field == AC_PLAN_FIELD and plan.get(SWITCH_PLAN_FIELD)):
        yield from reader(site, db, owner, activation_sha256, before)


def list_resident_plan_executions(runtime, *, plan_generation=None, cursor=None, limit=20):
    """Return a newest-activation-first page of original native execution units.

    Within an activation, each source is paged newest-first by its own durable
    sequence. Distinct source clocks and live waiting states never define a round.
    """
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ResidentExecutionQueryError("resident execution limit must be between 1 and 50")
    if plan_generation is not None:
        try:
            require_id(plan_generation)
        except ValueError as exc:
            raise ResidentExecutionQueryError("invalid resident plan generation") from exc
    site_id = runtime.enrollment.site_id
    last = _decode_cursor(cursor, site_id, plan_generation)
    items = []
    next_cursor = page_last = None
    location = runtime._selection.location
    with (runtime.hold_site() as (site, root, _), site.transaction_guard(),
          resident._protected_profile(location.directory) as control, ExitStack() as held,
          closing(site._open("tasks")) as tasks, closing(site._open("history")) as history):
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("resident execution CONTROL identity changed")
        tasks.execute("BEGIN")
        history.execute("BEGIN")
        _verify_collection_schema(tasks, "tasks")
        _verify_collection_schema(history, "history")
        records = _read_history(runtime, control, held=held)
        owners = [record for record in _owners(runtime, control, held, records)
                  if plan_generation is None or record.get("plan_generation", 1) == plan_generation]
        for owner in reversed(owners):
            sequence = owner["sequence"]
            current = sequence == records[-1]["sequence"] and owner["launch_id"] == runtime.launch_id
            for number, source in enumerate(_SOURCES):
                if last is not None and (sequence, -number) > (last[0], -last[1]):
                    continue
                before = last[2] if last is not None and (sequence, number) == last[:2] else None
                units = _execution_units(runtime, site, root, control, tasks, history, owner, source, before, current=current)
                with closing(units):
                    for unit in units:
                        if len(items) == limit:
                            next_cursor = page_last
                            break
                        members = [origins.read_execution_task(tasks, history, member) for member in unit.members]
                        items.append(_wire_item(owner, source, unit, members, current=current))
                        page_last = f"v1.{site_id}.{plan_generation or 0}.{sequence}.{number}.{unit.key}"
                if next_cursor is not None:
                    break
            if next_cursor is not None:
                break
        unindexed_sources = _unindexed_sources(tasks, owners)
        if not site.active():
            raise PermissionError("resident execution history site lease ended")
    return {"site_id": str(site_id), "launch_id": runtime.launch_id,
            "plan_generation": None if plan_generation is None else str(plan_generation),
            "items": items, "next_cursor": next_cursor, "unindexed_sources": unindexed_sources}
