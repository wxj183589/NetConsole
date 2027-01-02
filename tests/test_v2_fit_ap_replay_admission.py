"""Direct internal Product lifecycle consumers; no public save or issuer."""
from contextlib import closing
from dataclasses import asdict, replace
import json
from threading import Event

from openpyxl import load_workbook
import pytest

from netconsole.backend import v2_fit_ap_replay_admission as admission
from netconsole.models.task_state import TaskState
from test_v2_fit_ap_replay_export import captured, snapshot  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


def test_internal_lifecycle_runs_real_product_worker(captured, tmp_path):
    f, selection, _ = captured
    before = snapshot(f)
    owner = admission.ProductFitReplayAdmission(f.runtime, tmp_path.resolve())
    first = owner.submit(selection, task_id=7001, requested_launch_id=f.runtime.launch_id)
    assert first.state == TaskState.PENDING and first.artifact is None
    done = owner.wait(30)
    assert done.state == TaskState.COMPLETED and done.error is None
    assert done.selection == selection and done.artifact.task_id == 7001
    staged = json.loads((tmp_path / "fit-replay-7001/task.json").read_text(encoding="utf-8"))
    assert staged["selection"] == asdict(selection)
    with closing(load_workbook(tmp_path / "fit-replay-7001/report.xlsx")) as book:
        row = dict(zip((c.value for c in book.active[1]), (c.value for c in book.active[2])))
        assert row["ac_id"] == str(selection.ac_id) and row["rx_dbm"] == -7.55
        assert row["receipt_sha256"] == selection.receipt_sha256
    with pytest.raises(ValueError):
        owner.submit(selection, task_id=7002, requested_launch_id=f.runtime.launch_id)
    assert not owner.cancel(7001) and owner.read() == done
    owner.request_shutdown()
    assert owner.shutdown_drained and snapshot(f) == before


def test_scope_rejection_and_history_failure_never_dispatch(captured, tmp_path):
    f, selection, _ = captured
    before = snapshot(f)
    entries = set(tmp_path.iterdir())
    owner = admission.ProductFitReplayAdmission(f.runtime, tmp_path.resolve())
    with pytest.raises(PermissionError):
        owner.submit(selection, task_id=7010, requested_launch_id="wrong-launch")
    with pytest.raises(PermissionError):
        owner.submit(replace(selection, site_id=selection.site_id + 1), task_id=7010,
                     requested_launch_id=f.runtime.launch_id)
    assert owner.read() is None and set(tmp_path.iterdir()) == entries
    owner.submit(replace(selection, ac_id=selection.ac_id + 1), task_id=7011,
                 requested_launch_id=f.runtime.launch_id)
    failed = owner.wait(30)
    assert failed.state == TaskState.FAILED and failed.error == "EXECUTION_FAILED"
    assert failed.artifact is None and set(tmp_path.iterdir()) == entries
    assert not owner.cancel(7011) and owner.read() == failed
    assert owner.shutdown_drained and snapshot(f) == before


def test_shutdown_at_real_worker_completion_never_publishes_metadata(captured, tmp_path, monkeypatch):
    f, selection, _ = captured
    before = snapshot(f)
    entered, release = Event(), Event()
    real = admission.launch_fit_replay

    def held_completion(*args):
        receipt = real(*args)  # Actual Product subprocess and real XLSX.
        entered.set()
        assert release.wait(30)
        return receipt

    monkeypatch.setattr(admission, "launch_fit_replay", held_completion)
    owner = admission.ProductFitReplayAdmission(f.runtime, tmp_path.resolve())
    owner.submit(selection, task_id=7020, requested_launch_id=f.runtime.launch_id)
    try:
        assert entered.wait(30)
        assert owner.read().state == TaskState.RUNNING
        assert not owner.cancel(9999)
        owner.request_shutdown()
        assert owner.read().state == TaskState.STOPPING and not owner.shutdown_drained
    finally:
        release.set()
    done = owner.wait(30)
    assert done.state == TaskState.CANCELLED and done.artifact is None and done.error is None
    assert owner.shutdown_drained and not owner.cancel(7020) and owner.read() == done
    # Existing output remains quarantined in this task's private evidence;
    # no result/download API can consume it and a new owner cannot overwrite it.
    assert (tmp_path / "fit-replay-7020/report.xlsx").is_file()
    assert snapshot(f) == before
