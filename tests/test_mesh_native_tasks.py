from __future__ import annotations

import inspect

import pytest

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
