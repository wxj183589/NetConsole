"""Cold status for exact admitted members of ordinary finite batches."""

from netconsole.repositories.v2_persistent_collection_tasks import read_closed_collection_task


_RECOVERED_STATES = {
    "COMPLETED": "observed", "RAW_ONLY": "raw_only", "FAILED": "failed", "CANCELLED": "cancelled",
    "ADMITTED": "drain_unconfirmed", "RUNNING": "drain_unconfirmed", "DRAIN_UNCONFIRMED": "drain_unconfirmed",
    "DISPATCH_CLAIMED": "drain_unconfirmed", "UNCONFIRMED": "drain_unconfirmed",
}


def prior_batch_member(site, admission, address):
    task = read_closed_collection_task(site, admission.task_id)
    if (task is None or (task.session_id, task.operation) != (admission.session_id, admission.operation)
            or task.state not in _RECOVERED_STATES):
        raise ValueError("ordinary batch task evidence changed")
    state = _RECOVERED_STATES[task.state]
    unconfirmed = state == "drain_unconfirmed"
    return {
        "address_id": str(admission.address_id), "role": admission.role, "address": address, "name": None,
        "state": state, "reason": "prior_launch_drain_unconfirmed" if unconfirmed else None,
        "task_id": str(admission.task_id), "session_id": str(admission.session_id),
        "fact_count": None if unconfirmed else task.fact_count,
        "raw_receipt_sha256": None if unconfirmed else task.raw_receipt_sha256,
    }


def prior_batch_status(items, selected_count, *, complete_states):
    states = {item["state"] for item in items}
    if "drain_unconfirmed" in states:
        return "drain_unconfirmed"
    if len(items) == selected_count and states <= complete_states:
        return "completed"
    return "partial"
