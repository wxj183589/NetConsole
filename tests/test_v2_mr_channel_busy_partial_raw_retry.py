from contextlib import closing
from dataclasses import replace
from sqlite3 import OperationalError, connect

import pytest

from netconsole.application.rail_transit import v2_persistent_mr_mesh_link as mr
from netconsole.backend.v2_product_runtime_mr_history import _verified_command
from netconsole.repositories import v2_persistent_collection_tasks as tasks
from test_v2_persistent_mr_mesh_link import _CHANNEL_BUSY_RESPONSE, native_mr  # noqa: F401


@pytest.mark.parametrize("native_mr", ["MR_CHANNEL_BUSY"], indirect=True)
def test_partial_channel_busy_raw_retries_after_history_lock(native_mr):  # noqa: F811
    site, slot, raw, receipt, writes, capture = native_mr
    payload = _CHANNEL_BUSY_RESPONSE.rsplit(b"\n", 2)[0] + b"\n"
    received_ns = 1797897600123456789
    projection = replace(capture(payload), received_ns=received_ns)
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='RUNNING' WHERE task_id=?", (slot.task_id,))

    with closing(connect(site.directory / "history.sqlite3", isolation_level=None, timeout=0)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        with pytest.raises(OperationalError, match="locked"):
            mr.project_mr_mesh(projection, finalize_closed_task=True)
        writer.execute("ROLLBACK")

    error_code = "MrMeshDispatchUnconfirmed"
    with pytest.raises(ValueError, match="exact task/session/command receipt changed"):
        mr.retry_closed_mr_mesh_index(replace(projection, received_ns=received_ns + 1),
                                      operation=slot.operation, error_code=error_code)

    for _ in range(2):
        mr.retry_closed_mr_mesh_index(projection, operation=slot.operation, error_code=error_code)

    with (
        mr._reserve_persistent_v2_collector(slot.reservation, approved_static_file_id=slot.static_file_id,
                                          approved_tasks_file_id=slot.tasks_file_id) as owned,
        mr.pin_persistent_windows_root(slot.reservation.enrollment.root) as root,
    ):
        task = tasks.read_collection_task(owned, slot.task_id)
        item = tasks.read_collection_history_task(owned, slot.task_id)
        assert (task.task_id, task.session_id, task.state) == (slot.task_id, slot.session_id, "RAW_ONLY")
        assert (item.task_id, item.session_id, item.outcome, item.fact_count) == (
            slot.task_id, slot.session_id, "RAW_ONLY", None,
        )
        assert item.observed_at_ns == received_ns
        command, fetched_raw, fetched_receipt = _verified_command(owned, root, item, include_raw=True, allow_raw_only=True)
    assert (command["observations"], fetched_raw, fetched_receipt) == ([], payload, receipt.read_bytes())
    assert raw.read_bytes() == payload and writes == ["1.raw", "1.receipt"]
    with closing(site._open("history")) as db:
        assert db.execute("SELECT COUNT(*) FROM mr_channel_busy_facts").fetchone() == (0,)
