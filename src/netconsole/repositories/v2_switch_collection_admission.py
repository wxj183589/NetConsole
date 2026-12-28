"""Read existing durable switch ownership before taking a device again."""

from contextlib import closing

from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _verify_collection_schema
from netconsole.repositories.v2_parent_child_journal import _journal_schema
from netconsole.repositories.v2_persistent_collection_tasks import _require_collection_domains


_UNCLAIMED_SIBLING = """AND NOT (t.state IS 'ADMITTED' AND ca.started_at_ns IS NULL
    AND ca.completed_at_ns IS NULL AND ca.outcome IS NULL AND ca.fact_count IS NULL AND ca.error_code IS NULL
    AND ca.raw_locator IS NULL AND ca.raw_receipt_sha256 IS NULL AND ca.raw_file_id IS NULL AND ca.receipt_file_id IS NULL
    AND s.task_id IS ca.task_id AND s.source_id IS ca.source_id AND s.generation_id IS ca.generation_id
    AND EXISTS (SELECT 1 FROM parent_child_attempts AS attempt
        JOIN parent_child_journals AS child USING (parent_task_id, child_ref)
        WHERE attempt.parent_task_id=? AND child.child_kind<>? AND ca.address_id=?
          AND attempt.owner_task_id=ca.task_id AND attempt.owner_session_id=ca.session_id
          AND attempt.source_id=ca.source_id AND attempt.generation_id=ca.generation_id
          AND attempt.attempt_number=child.latest_attempt AND attempt.state='RUNNING'
          AND child.state='RUNNING' AND child.child_kind=ca.operation
          AND child.scope_target_id=ca.device_id AND child.target_id=ca.device_id
          AND child.address_id=ca.address_id AND child.address_role=ca.role))"""


def require_switch_device_available(
    site, *, source_id, generation_id, device_id, parent_child_scope: tuple[int, str, int] | None = None,
):
    """Require settled ownership of both switch operations for this device."""
    _require_collection_domains(site, "tasks")
    scope = (require_id(source_id), require_id(generation_id), require_id(device_id))
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        sibling_filter = ""
        if parent_child_scope is not None:
            parent_task_id, operation, address_id = parent_child_scope
            if operation not in {"SWITCH_LLDP", "SWITCH_PORT_INVENTORY"} or not _journal_schema(db):
                raise ValueError("switch parent child journal scope is unavailable")
            # The same parent may proceed to a distinct sibling after a
            # pre-dispatch failure leaves the first attempt's terminal write pending.
            sibling_filter = _UNCLAIMED_SIBLING
            scope += (require_id(parent_task_id), operation, require_id(address_id))
        unresolved = db.execute(
            """SELECT 1
               FROM collection_admissions AS ca LEFT JOIN tasks AS t USING(task_id)
               LEFT JOIN sessions AS s ON s.session_id=ca.session_id
               WHERE ca.source_id=? AND ca.generation_id=? AND ca.device_id=?
                 AND ca.operation IN ('SWITCH_LLDP', 'SWITCH_PORT_INVENTORY')
                 AND NOT (s.task_id IS ca.task_id AND s.source_id IS ca.source_id
                          AND s.generation_id IS ca.generation_id AND ca.completed_at_ns IS NOT NULL
                          AND COALESCE(ca.outcome = CASE t.state
                              WHEN 'COMPLETED' THEN 'OBSERVED' WHEN 'RAW_ONLY' THEN 'RAW_ONLY'
                              WHEN 'FAILED' THEN 'FAILED' WHEN 'CANCELLED' THEN 'CANCELLED' END, 0))
               """ + sibling_filter + " LIMIT 1",
            scope,
        ).fetchone()
    if not site.active():
        raise ValueError("switch Tasks lease ended during admission check")
    if unresolved is not None:
        raise RuntimeError("an earlier switch collection still requires confirmed drain for this device")
