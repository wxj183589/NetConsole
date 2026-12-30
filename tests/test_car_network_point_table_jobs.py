from __future__ import annotations

from pathlib import Path

import pytest

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.services.rail_transit.car_network_point_table_jobs import (
    run_car_network_generate_point_table,
    run_car_network_save_point_table,
)


def _params(tmp_path: Path) -> dict[str, object]:
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path)
    paths.ensure_site_dirs("demo")
    Database(paths.site_db_path("demo")).initialize()
    return {
        "site_name": "demo",
        "app_root": str(tmp_path),
        "data_root": str(tmp_path),
        "db_path": str(paths.site_db_path("demo")),
        "nodes": [],
        "global_config": {},
        "target_train": {
            "canonical_train_id": "train:01",
            "train_no": "01",
            "display_name": "列车01",
            "ct_mr_id": "mr-ct",
            "ct_mr_name": "列车01-MR-CT",
            "tc_mr_id": "mr-tc",
            "tc_mr_name": "列车01-MR-CW",
        },
    }


def test_native_point_table_jobs_generate_and_save_with_stable_revision(tmp_path: Path):
    params = _params(tmp_path)
    generated = run_car_network_generate_point_table(params)
    assert generated["saved"] is False
    assert generated["count"] == 6
    assert generated["target_train"] == "train:01"

    saved = run_car_network_save_point_table(
        {**params, "nodes": generated["nodes"], "global_config": {}}
    )
    assert saved["count"] == 6
    assert saved["revision"]


def test_native_point_table_job_honors_cancellation_before_generation(tmp_path: Path):
    with pytest.raises(BackgroundTaskCancelled):
        run_car_network_generate_point_table(_params(tmp_path), should_cancel=lambda: True)
