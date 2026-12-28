from sqlite3 import OperationalError

import pytest

from netconsole.repositories import v2_persistent_collection_tasks as tasks
from netconsole.repositories import v2_persistent_mr_mesh_link as mr_tasks
from test_v2_persistent_mr_mesh_link import formal_mr_owner, native_mr  # noqa: F401


@pytest.mark.parametrize("retry", [False, True])
def test_mr_running_transition_failure_preserves_original_admission(formal_mr_owner, monkeypatch, retry):  # noqa: F811
    _, slot, raw, receipt, events, _, host, bind = formal_mr_owner
    transition = tasks._transition_collection_task_in_transaction

    def fail_before_running(db, admission, expected, state):
        if state == "RUNNING":
            assert db.execute("SELECT state FROM tasks WHERE task_id=?", (slot.task_id,)).fetchone() == (
                "DISPATCH_CLAIMED",
            )
            raise OperationalError("database is locked")
        return transition(db, admission, expected, state)

    owner = bind()
    with monkeypatch.context() as patch:
        patch.setattr(tasks, "_transition_collection_task_in_transaction", fail_before_running)
        patch.setattr(mr_tasks, "_transition_collection_task_in_transaction", fail_before_running, raising=False)
        with pytest.raises(OperationalError, match="database is locked"):
            owner.run()

    assert host.calls == 0 and events == []
    assert owner.unattended_state == "NOT_STARTED"
    snapshot = owner.task_snapshot()["tasks"][0]
    assert (snapshot["task_id"], snapshot["session_id"], snapshot["state"]) == (
        slot.task_id, slot.session_id, "ADMITTED",
    )
    with owner._reserve() as site:
        assert tasks.read_collection_history_task(site, slot.task_id) is None

    if retry:
        result = owner.run()
        assert result["status"] == "observed"
        assert (result["task_id"], result["session_id"]) == (slot.task_id, slot.session_id)
        with pytest.raises(PermissionError, match="already attempted"):
            owner.run()
        assert host.calls == 1
        return

    owner.request_shutdown()
    assert owner.shutdown_drained and owner.shutdown_drained
    with owner._reserve() as site:
        history = tasks.read_collection_history_task(site, slot.task_id)
    assert (history.task_id, history.session_id, history.outcome) == (slot.task_id, slot.session_id, "CANCELLED")
    assert history.raw_receipt_sha256 is None
    assert host.calls == 0
    assert raw.read_bytes() == receipt.read_bytes() == b""
