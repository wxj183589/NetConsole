"""Bounded resident execution history independent of the saved Static plan."""

from contextlib import ExitStack, closing, contextmanager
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
from netconsole.core.v2_integer_identity import SQLITE_MAX_ID, require_id
from netconsole.core.v2_unattended_plan_contract import AC_MESH_PLAN_FIELD, AC_PLAN_FIELD, MR_RADIO_PLAN_FIELD, OPTICAL_PLAN_FIELD, SWITCH_PLAN_FIELD
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION, _verify_collection_schema
from netconsole.repositories.v2_persistent_catalog import _no_live_journals
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from netconsole.repositories.v2_persistent_quick_ping_facts import read_quick_ping_completion_evidence
from netconsole.repositories.v2_resident_probe_execution import resident_probe_execution_schema


_SOURCES = ("SWITCH", "FIT_AP_OPTICAL", "MR_MESH_LINK", "SYSLOG", "AC_FIT_AP_RESOURCES", "AC_MESH_LINK",
            "QUICK_PING", "HEARTBEAT", "MR_RADIO_STATISTICS")
_TERMINAL = frozenset(("COMPLETED", "RAW_ONLY", "FAILED", "CANCELLED"))
_CURSOR = re.compile(r"v1[.]([1-9][0-9]{0,18})[.](0|[1-9][0-9]{0,18})[.]([1-9][0-9]{0,18})[.]([0-8])[.]([1-9][0-9]{0,18})")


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
        rows = history.execute(
            """SELECT task_id,session_id,raw_locator,raw_receipt_sha256,raw_file_id,receipt_file_id,fact_count
               FROM collection_history_index WHERE operation='SYSLOG' AND raw_locator>=? AND raw_locator<?
                 AND (? IS NULL OR task_id<?) ORDER BY task_id DESC""", (*_syslog_locator_range(run_id), before, before),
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


def _syslog_locator_range(run_id):
    prefix = f"syslog/run-{run_id}-session-{run_id}-stream-{run_id}/"
    return prefix, prefix[:-1] + "0"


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
        if plan.get(MR_RADIO_PLAN_FIELD) and owner.get("mr_radio_cycle_id") is None:
            missing.add("MR_RADIO_STATISTICS")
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
    if source == "MR_RADIO_STATISTICS":
        yield from origins.mr_radio_units(runtime, site, root, db, history, owner, before)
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


def _validate_plan_generation(plan_generation):
    if plan_generation is not None:
        try:
            require_id(plan_generation)
        except ValueError as exc:
            raise ResidentExecutionQueryError("invalid resident plan generation") from exc


@contextmanager
def _history_scope(runtime, plan_generation):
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
        yield site, root, control, tasks, history, owners, records[-1]["sequence"] if records else None
        if not site.active():
            raise PermissionError("resident execution history site lease ended")


def list_resident_plan_executions(runtime, *, plan_generation=None, cursor=None, limit=20):
    """Return a newest-activation-first page of original native execution units.

    Within an activation, each source is paged newest-first by its own durable
    sequence. Distinct source clocks and live waiting states never define a round.
    """
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ResidentExecutionQueryError("resident execution limit must be between 1 and 50")
    _validate_plan_generation(plan_generation)
    site_id = runtime.enrollment.site_id
    last = _decode_cursor(cursor, site_id, plan_generation)
    items = []
    next_cursor = page_last = None
    with _history_scope(runtime, plan_generation) as (site, root, control, tasks, history, owners, last_sequence):
        for owner in reversed(owners):
            sequence = owner["sequence"]
            current = sequence == last_sequence and owner["launch_id"] == runtime.launch_id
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
    return {"site_id": str(site_id), "launch_id": runtime.launch_id,
            "plan_generation": None if plan_generation is None else str(plan_generation),
            "items": items, "next_cursor": next_cursor, "unindexed_sources": unindexed_sources}


def _completion_origins(db, owner, source):
    """Select the original group key and member ids for one activation/source."""
    launch = owner["launch_id"]
    plan = owner["plan"]
    if source == "SYSLOG":
        if "switch_syslog_run_id" in owner:
            return """SELECT task_id,task_id,session_id FROM history_db.collection_history_index
                      WHERE operation='SYSLOG' AND raw_locator>=? AND raw_locator<?""", _syslog_locator_range(
                owner["switch_syslog_run_id"],
            )
        return None
    if owner["action"] != "ACTIVE":
        return None
    if source == "SWITCH" and plan.get(SWITCH_PLAN_FIELD):
        if not _has_tables(db, "ground_switch_dispatch_origins", "ground_switch_cycle_origins"):
            return None
        cycle = owner["switch_cycle_id"]
        sql = """SELECT d.round_number,d.task_id,d.session_id FROM ground_switch_dispatch_origins d
                 JOIN ground_switch_cycle_origins c USING(launch_id,cycle_id)
                 WHERE d.launch_id=? AND d.cycle_id=? AND d.round_number<=c.rounds_completed"""
        parameters = (launch, cycle)
        if plan.get(AC_PLAN_FIELD) and _has_tables(db, "ground_switch_ac_round_batches", "ac_resource_resident_origins"):
            sql += """ UNION ALL
                      SELECT b.round_number,a.task_id,a.session_id FROM ground_switch_ac_round_batches b
                      JOIN ground_switch_cycle_origins c USING(launch_id,cycle_id)
                      JOIN ac_resource_resident_origins a ON a.batch_id=b.batch_id AND a.activation_sha256=b.activation_sha256
                      WHERE b.launch_id=? AND b.cycle_id=? AND b.round_number<=c.rounds_completed"""
            parameters += (launch, cycle)
        return sql, parameters
    if (source == "AC_FIT_AP_RESOURCES" and plan.get(AC_PLAN_FIELD) and not plan.get(SWITCH_PLAN_FIELD)
            and _has_tables(db, "ac_resource_resident_origins")):
        return """SELECT MIN(task_id) OVER (PARTITION BY batch_id),task_id,session_id
                  FROM ac_resource_resident_origins WHERE activation_sequence=? AND activation_sha256=?""", (
            owner["sequence"], sha256(_canonical(owner)).hexdigest(),
        )
    if (source == "FIT_AP_OPTICAL" and plan.get(OPTICAL_PLAN_FIELD)
            and _has_tables(db, "resident_optical_rounds", "parent_task_journals", "parent_child_journals", "parent_child_attempts")):
        return """SELECT r.round_number,a.owner_task_id,a.owner_session_id FROM resident_optical_rounds r
                  JOIN parent_task_journals p USING(parent_task_id)
                  JOIN parent_child_journals c USING(parent_task_id)
                  JOIN parent_child_attempts a ON a.parent_task_id=c.parent_task_id AND a.child_ref=c.child_ref
                    AND a.attempt_number=c.latest_attempt
                  WHERE r.cycle_id=? AND p.aggregate_state IN ('SUCCEEDED','PARTIAL','FAILED','CANCELLED')""", (
            owner["optical_cycle_id"],
        )
    if (source == "MR_MESH_LINK" and "mr_cycle" in owner
            and _has_tables(db, "mr_online_cycle_members", "mr_online_session_rounds")):
        return """SELECT r.round_number,r.task_id,r.session_id FROM mr_online_session_rounds r
                  JOIN mr_online_cycle_members m USING(online_session_id)
                  WHERE m.launch_id=? AND m.cycle_id=? AND r.confirmed=1""", (launch, owner["mr_cycle"]["cycle_id"])
    if (source == "MR_RADIO_STATISTICS" and plan.get(MR_RADIO_PLAN_FIELD)
            and owner.get("mr_radio_cycle_id") is not None
            and _has_tables(db, "mr_radio_statistics_cycle_rounds")):
        return """SELECT r.round_number,r.task_id,a.session_id
                  FROM mr_radio_statistics_cycle_rounds r
                  JOIN collection_admissions a USING(task_id)
                  JOIN history_db.collection_history_index h USING(task_id)
                  WHERE r.launch_id=? AND r.cycle_id=? AND h.operation='MR_RADIO_STATISTICS'""", (
            launch, owner["mr_radio_cycle_id"],
        )
    if (source == "AC_MESH_LINK" and plan.get(AC_MESH_PLAN_FIELD)
            and _has_tables(db, "ac_mesh_resident_rounds", "ac_mesh_runtime_origins")):
        return """SELECT r.task_id,r.task_id,o.session_id FROM ac_mesh_resident_rounds r
                  JOIN ac_mesh_runtime_origins o USING(task_id) WHERE r.cycle_id=? AND o.launch_id=?""", (
            owner["ac_mesh_cycle_id"], launch,
        )
    if source in {"QUICK_PING", "HEARTBEAT"} and plan[source.lower()] and resident_probe_execution_schema(db):
        key = "round_number" if source == "QUICK_PING" else "run_id"
        return f"""SELECT {key},task_id,session_id FROM resident_probe_executions
                   WHERE activation_sequence=? AND operation=? AND activation_sha256=? AND launch_id=?""", (
            owner["sequence"], source, sha256(_canonical(owner)).hexdigest(), launch,
        )
    return None


def _has_tables(db, *names):
    params = ",".join("?" for _ in names)
    return db.execute(
        f"SELECT COUNT(*) FROM main.sqlite_schema WHERE type='table' AND name IN ({params})", names,
    ).fetchone() == (len(names),)


def _ranked_completions(db, members, site_id, earliest):
    sql, parameters = members
    return db.execute(f"""WITH members(unit_key,task_id,session_id) AS ({sql})
        SELECT m.unit_key,MAX(a.completed_at_ns) AS completed_at_ns FROM members m
        LEFT JOIN collection_admissions a USING(task_id,session_id)
        LEFT JOIN tasks t ON t.task_id=m.task_id AND t.state IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED')
        LEFT JOIN sessions s ON s.session_id=m.session_id AND s.task_id=m.task_id
            AND s.source_id IS a.source_id AND s.generation_id IS a.generation_id
        LEFT JOIN history_db.collection_history_index h ON h.task_id=m.task_id AND h.session_id=m.session_id
            AND h.site_id=? AND h.operation=a.operation AND h.observed_at_ns=a.completed_at_ns AND h.outcome=a.outcome
            AND h.source_id IS a.source_id AND h.generation_id IS a.generation_id AND h.device_id IS a.device_id
            AND h.address_id IS a.address_id AND h.role IS a.role AND h.fact_count IS a.fact_count
            AND h.raw_receipt_sha256 IS a.raw_receipt_sha256 AND h.raw_file_id IS a.raw_file_id
            AND h.receipt_file_id IS a.receipt_file_id AND h.raw_locator IS a.raw_locator
        GROUP BY m.unit_key
        HAVING COUNT(*)=COUNT(t.task_id) AND COUNT(*)=COUNT(s.session_id) AND COUNT(*)=COUNT(h.task_id)
            AND completed_at_ns>=?
        ORDER BY completed_at_ns DESC,m.unit_key DESC""", (*parameters, site_id, earliest))


def _verified_completion(runtime, site, root, control, db, history, owner, source, key, completed):
    # The SQL ranking is a candidate index. Reopen only the selected unit
    # through the same origin and Tasks/History checks as the historical page.
    before = None if key == SQLITE_MAX_ID else key + 1
    with closing(_execution_units(runtime, site, root, control, db, history, owner, source, before, current=False)) as units:
        unit = next(units, None)
    if unit is None or unit.key != key:
        return None
    members = [origins.read_execution_task(db, history, member) for member in unit.members]
    result = _wire_item(owner, source, unit, members, current=False)
    if result["completed_at_ns"] != str(completed):
        return None
    if source == "QUICK_PING":
        for member, task in zip(unit.members, members, strict=True):
            if task["state"] != "COMPLETED":
                continue
            admission = member.admission
            target, _, _, _ = read_quick_ping_completion_evidence(
                site, task_id=admission.task_id, session_id=admission.session_id, launch_id=owner["launch_id"],
            )
            if (target.device_id, target.address_id, target.role, target.source_id, target.generation_id) != (
                admission.device_id, admission.address_id, admission.role, admission.source_id, admission.generation_id,
            ):
                return None
    return result


def read_latest_resident_plan_execution(runtime, *, plan_generation=None):
    """Read the latest verified terminal execution by its members' durable completion clock."""
    _validate_plan_generation(plan_generation)
    result = None
    best = (0, 0, 0, 0)
    with _history_scope(runtime, plan_generation) as (site, root, control, tasks, history, owners, _):
        history_path = site.directory / "history.sqlite3"
        _no_live_journals(history_path)
        tasks.execute("PRAGMA trusted_schema=OFF")
        tasks.execute("ATTACH DATABASE ? AS history_db", (history_path.as_uri() + "?mode=ro",))
        if tasks.execute("SELECT site_id,domain,version FROM history_db.site_meta LIMIT 2").fetchall() != [
            (site.site_id, "history", _SCHEMA_VERSION),
        ]:
            raise ValueError("resident execution History site changed")
        _verify_collection_schema(tasks, "history", schema="history_db")
        for owner in reversed(owners):
            for order, source in enumerate(_SOURCES):
                selection = _completion_origins(tasks, owner, source)
                if selection is None:
                    continue
                with closing(_ranked_completions(tasks, selection, site.site_id, best[0])) as candidates:
                    for key, completed in candidates:
                        rank = (completed, owner["sequence"], -order, key)
                        if rank <= best:
                            break
                        try:
                            verified = _verified_completion(
                                runtime, site, root, control, tasks, history, owner, source, key, completed,
                            )
                        except (FileNotFoundError, PermissionError, ValueError):
                            # An orphan or conflicting member cannot suppress an
                            # older complete unit from the same activation.
                            continue
                        if verified is not None:
                            best, result = rank, verified
                            break
    return result
