"""Read native Online MR round activity by its exact admitted target."""

import re
from contextlib import closing
from dataclasses import dataclass

from netconsole.repositories.v2_online_mr_sessions import _TERMINAL, _require_schema
from netconsole.repositories.v2_persistent_collection_tasks import _require_collection_domains


@dataclass(frozen=True, slots=True)
class VehicleOnlineMrRound:
    online_session_id: int
    session_state: str
    round_number: int
    task_id: int
    session_id: int
    admitted_ns: int
    task_state: str
    outcome: str | None
    raw_receipt_sha256: str | None


def read_vehicle_online_mr_rounds(
    site, *, launch_id, device_id, address_id, role, source_id, generation_id,
    start_ns, before_ns, after, limit,
):
    """Page the stored admissions, without interpreting missing terminal proof as an outcome."""
    _require_collection_domains(site, "tasks")
    after_ns, after_task = after or (start_ns, 0)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _require_schema(db)
        rows = db.execute(
            """SELECT m.online_session_id,m.launch_id,m.state,m.created_at_ns,m.closed_at_ns,
                      r.round_number,r.task_id,r.session_id,r.confirmed,t.state,
                      a.admitted_at_ns,a.completed_at_ns,a.outcome,a.raw_receipt_sha256,
                      a.session_id,a.operation,a.device_id,a.address_id,a.role,
                      s.task_id,s.source_id,s.generation_id
                 FROM mr_online_sessions AS m JOIN mr_online_session_rounds AS r USING(online_session_id)
                 JOIN collection_admissions AS a USING(task_id)
                 LEFT JOIN tasks AS t USING(task_id) LEFT JOIN sessions AS s ON s.session_id=r.session_id
                WHERE (m.device_id,m.address_id,m.role)=(?,?,?) AND m.created_at_ns<?
                  AND (a.source_id,a.generation_id)=(?,?)
                  AND a.admitted_at_ns>=? AND a.admitted_at_ns<?
                  AND (a.admitted_at_ns,r.task_id)>(?,?)
                ORDER BY a.admitted_at_ns,r.task_id LIMIT ?""",
            (device_id, address_id, role, before_ns, source_id, generation_id,
             start_ns, before_ns, after_ns, after_task, limit + 1),
        ).fetchall()
    if not site.active():
        raise PermissionError("Online MR round read exceeded its Tasks lease")
    items = []
    for row in rows[:limit]:
        (online_id, captured_launch, state, created, closed, number, task_id, session_id,
         confirmed, task_state, admitted, completed, outcome, receipt, *binding) = row
        if (binding != [session_id, "MR_MESH_LINK", device_id, address_id, role, task_id, source_id, generation_id]
                or task_state is None or admitted < created or (closed is not None and admitted > closed)):
            raise ValueError("Online MR round differs from its exact Task admission")
        if confirmed and (outcome not in _TERMINAL or task_state != _TERMINAL[outcome] or completed is None):
            raise ValueError("confirmed Online MR round lost its terminal Tasks evidence")
        session_state = "INTERRUPTED" if state == "RUNNING" and captured_launch != launch_id else state
        raw_ref = receipt if confirmed and outcome in {"OBSERVED", "RAW_ONLY"} else None
        if confirmed and outcome in {"OBSERVED", "RAW_ONLY"} and re.fullmatch(r"[0-9a-f]{64}", raw_ref or "") is None:
            raise ValueError("confirmed Online MR round lost its Raw receipt")
        items.append(VehicleOnlineMrRound(
            online_id, session_state, number, task_id, session_id, admitted,
            task_state, outcome if confirmed else None, raw_ref,
        ))
    return items, len(rows) > limit
