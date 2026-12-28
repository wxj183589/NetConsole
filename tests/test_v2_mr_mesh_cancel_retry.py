from contextlib import closing, contextmanager
from sqlite3 import OperationalError, connect
from threading import Event
from types import SimpleNamespace

import pytest

from netconsole.backend.v2_product_mr_mesh_dispatch import MrMeshDispatchBinding
from netconsole.backend.v2_product_runtime_mesh import RuntimeMrMeshOwner
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task, read_collection_task
from test_v2_persistent_mr_mesh_link import native_mr  # noqa: F401


@pytest.fixture
def stopped_mr_candidate(request, monkeypatch):
    site, slot, raw, receipt, _, _ = request.getfixturevalue("native_mr")
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='ADMITTED' WHERE task_id=?", (slot.task_id,))

    @contextmanager
    def hold_site():
        done = Event()
        try:
            yield _ReadOnlySite(site.directory, site.site_id, done), None, None
        finally:
            done.set()

    binding = MrMeshDispatchBinding(slot, "a" * 32)
    runtime = SimpleNamespace(_selection=object(), _receipt=object(), launch_id=binding.launch_id, hold_site=hold_site)

    @contextmanager
    def hold_grant(_owner, selection, receipt_arg, launch_id):
        assert (selection, receipt_arg, launch_id) == (runtime._selection, runtime._receipt, runtime.launch_id)
        yield binding

    monkeypatch.setattr(RuntimeMrMeshOwner, "_hold_grant", hold_grant)
    budget = ResourceBudget()
    owner = RuntimeMrMeshOwner(runtime, binding, budget=budget, sample=lambda: ResourceSample(budget.disk_soft_bytes + 1))
    return site, slot, raw, receipt, owner, hold_site


def test_mr_retries_original_unstarted_cancellation_after_tasks_lock(stopped_mr_candidate):
    site, slot, raw, receipt, owner, hold_site = stopped_mr_candidate
    with closing(connect(site.directory / "tasks.sqlite3", isolation_level=None, timeout=0)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        with pytest.raises(OperationalError, match="locked"):
            owner.request_shutdown()
        assert owner._parked_guard is None and owner.unattended_state == "DRAIN_UNCONFIRMED"
        assert not owner.recover_drain()
        writer.execute("ROLLBACK")

    assert owner.recover_drain() and owner.recover_drain()
    assert owner.unattended_state == "STOPPED" and owner.shutdown_drained
    with hold_site() as (view, _, __):
        task = read_collection_task(view, slot.task_id)
        history = read_collection_history_task(view, slot.task_id)
    assert (task.task_id, task.session_id, task.state) == (slot.task_id, slot.session_id, "CANCELLED")
    assert (history.task_id, history.session_id, history.outcome) == (slot.task_id, slot.session_id, "CANCELLED")
    assert history.raw_receipt_sha256 is None
    assert raw.read_bytes() == receipt.read_bytes() == b""


@pytest.mark.parametrize("task_state", ["DISPATCH_CLAIMED", "RUNNING"])
def test_mr_unstarted_cancel_retry_does_not_settle_a_claimed_task(stopped_mr_candidate, task_state):
    site, slot, raw, receipt, owner, hold_site = stopped_mr_candidate
    with closing(site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state=? WHERE task_id=?", (task_state, slot.task_id))

    with pytest.raises(PermissionError, match="terminal Tasks and History readback differs"):
        owner.request_shutdown()
    assert not owner.recover_drain() and not owner.shutdown_drained
    with hold_site() as (view, _, __):
        assert read_collection_task(view, slot.task_id).state == task_state
        assert read_collection_history_task(view, slot.task_id) is None
    assert raw.read_bytes() == receipt.read_bytes() == b""
