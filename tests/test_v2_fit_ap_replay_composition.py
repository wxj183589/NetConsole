"""Real Product composition consumes internal FIT replay, without HTTP exposure."""
# ruff: noqa: F811 -- imported pytest fixtures are injected by name.
from contextlib import closing, contextmanager
from dataclasses import replace
from threading import Event

from openpyxl import load_workbook
import pytest

from netconsole.backend import v2_persistent_catalog as product
from netconsole.backend import v2_fit_ap_replay_admission as admission
from netconsole.models.task_state import TaskState
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from test_v2_fit_ap_replay_export import captured, snapshot  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


@pytest.fixture(autouse=True)
def synthetic_outer_static_pin(captured, monkeypatch):
    # Match neighboring Product tests: only emulate the outer OS Static pin;
    # keep the real ProductRuntimeAdmission, repositories and worker process.
    f, _, _ = captured

    @contextmanager
    def live_scope(enrollment, **kwargs):
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        try:
            yield view
        finally:
            view.closed.set()

    monkeypatch.setattr(product, "open_pinned_live_static_catalog_scope", live_scope)


def _open(f, directory=None, **overrides):
    options = dict(session_token="b" * 32, launch_id=f.launch, runtime_admission=f.runtime,
                   live_static_enrollment=f.runtime.live_static_enrollment,
                   internal_fit_replay_tasks_directory=directory)
    return product.open_v2_persistent_catalog(f.runtime.enrollment, **(options | overrides))


def _raw_snapshot(f):
    return {str(p.relative_to(f.site.directory)): p.read_bytes() for p in f.site.directory.rglob("*")
            if p.is_file() and p.suffix not in {".sqlite3", ".sqlite", ".db"}}


def test_product_composes_real_xlsx_owner_and_leaves_stores_raw_unchanged(captured, tmp_path):
    f, selection, _ = captured
    before, raw = snapshot(f), _raw_snapshot(f)
    with _open(f) as app:
        baseline_routes = [(r.path, getattr(r, "methods", None)) for r in app.routes]
        assert not hasattr(app.state, "internal_fit_replay_admission")
    with _open(f, tmp_path.resolve()) as app:
        assert [(r.path, getattr(r, "methods", None)) for r in app.routes] == baseline_routes
        owner = app.state.internal_fit_replay_admission
        assert type(owner) is admission.ProductFitReplayAdmission
        owner.submit(selection, task_id=7101, requested_launch_id=f.launch)
        done = owner.wait(30)
        assert done.state == TaskState.COMPLETED and done.selection == selection
        assert done.artifact.task_id == 7101
        with closing(load_workbook(tmp_path / "fit-replay-7101/report.xlsx")) as book:
            row = dict(zip((c.value for c in book.active[1]), (c.value for c in book.active[2])))
            assert row["ac_id"] == str(selection.ac_id) and row["rx_dbm"] == -7.55
        app.state.request_quick_ping_shutdown()
        assert owner.shutdown_drained
        with pytest.raises(ValueError):
            owner.submit(selection, task_id=7102, requested_launch_id=f.launch)
    assert snapshot(f) == before and _raw_snapshot(f) == raw


def test_product_requires_exact_runtime_scope_and_rejects_historical_ac(captured, tmp_path):
    f, selection, _ = captured
    before, raw = snapshot(f), _raw_snapshot(f)
    entries = set(tmp_path.iterdir())
    with pytest.raises(PermissionError, match="exact product runtime"):
        with _open(f, tmp_path.resolve(), runtime_admission=None):
            pytest.fail("missing runtime admitted")
    with pytest.raises(ValueError, match="runtime admission differs"):
        with _open(f, tmp_path.resolve(), launch_id="c" * 32):
            pytest.fail("wrong launch composed")
    with _open(f, tmp_path.resolve()) as app:
        owner = app.state.internal_fit_replay_admission
        with pytest.raises(PermissionError):
            owner.submit(replace(selection, site_id=selection.site_id + 1),
                         task_id=7110, requested_launch_id=f.launch)
        with pytest.raises(PermissionError):
            owner.submit(selection, task_id=7110, requested_launch_id="c" * 32)
        owner.submit(replace(selection, ac_id=selection.ac_id + 1), task_id=7111, requested_launch_id=f.launch)
        failed = owner.wait(30)
        assert failed.state == TaskState.FAILED and failed.artifact is None
        assert set(tmp_path.iterdir()) == entries
    assert snapshot(f) == before and _raw_snapshot(f) == raw


def test_product_shutdown_cancels_real_worker_and_probes_drain(captured, tmp_path, monkeypatch):
    f, selection, _ = captured
    before, raw = snapshot(f), _raw_snapshot(f)
    entered, release = Event(), Event()
    real = admission.launch_fit_replay

    def held(*args):
        artifact = real(*args)
        entered.set()
        assert release.wait(30)
        return artifact

    monkeypatch.setattr(admission, "launch_fit_replay", held)
    with _open(f, tmp_path.resolve()) as app:
        owner = app.state.internal_fit_replay_admission
        owner.submit(selection, task_id=7120, requested_launch_id=f.launch)
        try:
            assert entered.wait(30)
            assert app.state.probe_owned_shutdown() == "pending"
            assert owner.read().state == TaskState.STOPPING and not owner.shutdown_drained
        finally:
            release.set()
        done = owner.wait(30)
        assert done.state == TaskState.CANCELLED and done.artifact is None
        assert app.state.probe_owned_shutdown() == "closed"
    assert snapshot(f) == before and _raw_snapshot(f) == raw
