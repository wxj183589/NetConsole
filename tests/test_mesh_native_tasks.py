from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from netconsole.core.paths import PathResolver
from netconsole.services.job_center.job_context import BackgroundTaskCancelled, JobContext
from netconsole.services.job_center.handlers import mesh_jobs
from netconsole.services.mesh_native_tasks import (
    run_mesh_derived_rebuild,
    run_mesh_log_import,
    run_mesh_mr_profiles_refresh,
)


@pytest.mark.parametrize(
    ("task_type", "handler"),
    (
        ("mesh_log_import", run_mesh_log_import),
        ("mesh_derived_rebuild", run_mesh_derived_rebuild),
        ("mesh_mr_profiles_refresh", run_mesh_mr_profiles_refresh),
    ),
)
def test_mesh_job_registry_uses_native_v2_handlers(
    task_type: str,
    handler: object,
) -> None:
    registered = mesh_jobs.HANDLERS[task_type]

    assert registered is handler
    assert inspect.getmodule(registered).__name__ == "netconsole.services.mesh_native_tasks"


def test_mesh_import_propagates_cancellation_after_partial_import(monkeypatch, tmp_path) -> None:
    checks = 0

    def should_cancel() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 2

    monkeypatch.setattr(
        "netconsole.services.mesh_native_tasks.MeshImportService.import_files",
        lambda *_args, **_kwargs: SimpleNamespace(
            imported_count=1,
            duplicate_count=0,
            parsed_record_count=1,
            issues=[],
            files=[],
            source_results=[{"result": "imported"}],
        ),
    )

    context = JobContext(
        job_id="mesh-cancel-after-import",
        task_type="mesh_log_import",
        params={
            "site_name": "demo",
            "profile": {"mr_id": "MR-01", "display_name": "MR-01"},
            "files": [],
        },
        progress_callback=None,
        should_cancel=should_cancel,
        paths=PathResolver(app_root=tmp_path, data_root=tmp_path),
    )

    with pytest.raises(BackgroundTaskCancelled):
        run_mesh_log_import(context)
