"""Exact Raw-backed reader for native MR session metric facts."""

from netconsole.repositories.v2_persistent_collection_tasks import CollectionHistoryItem
from netconsole.services.online_mr.v2_native_session_metrics import (
    NativeMrSessionMetricFact,
    project_native_mr_session_metric_facts,
)


def read_native_mr_session_metric_facts(site, root, items) -> tuple[NativeMrSessionMetricFact, ...]:
    """Read bounded RSSI facts after verifying each task, Facts row, and Raw receipt."""
    if type(items) is not tuple or not 1 <= len(items) <= 8:
        raise ValueError("bounded native MR History page required")
    if any(type(item) is not CollectionHistoryItem for item in items):
        raise ValueError("native MR History items required")
    if len({item.task_id for item in items}) != len(items):
        raise ValueError("duplicate native MR History task")

    from netconsole.backend.v2_product_runtime_mr_history import _verified_command

    facts = []
    for item in items:
        command = _verified_command(site, root, item)
        facts.extend(project_native_mr_session_metric_facts(item, command))
    return tuple(facts)


__all__ = ["read_native_mr_session_metric_facts"]
