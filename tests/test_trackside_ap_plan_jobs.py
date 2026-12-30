from __future__ import annotations

from pathlib import Path

import pytest

from netconsole.core.database import Database
from netconsole.repositories.ac_repository import AcRepository, TRACKSIDE_AP_PLAN_MODE
from netconsole.services.background_job import BackgroundJob
from netconsole.services.job_center.handlers import rail_transit_jobs
from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.services.job_center.job_runner import run_job
from netconsole.services.rail_transit.trackside_ap_plan_jobs import (
    run_trackside_ap_plan_refresh,
)


def _database(tmp_path: Path) -> Database:
    database = Database(tmp_path / "devices.db")
    database.initialize()
    return database


def test_native_trackside_plan_refresh_reads_v2_repository(tmp_path: Path) -> None:
    database = _database(tmp_path)
    AcRepository(database).replace_trackside_ap_plan_rows(
        TRACKSIDE_AP_PLAN_MODE,
        [{"station_name": "站点A", "ap_count": 3, "ap_management_vlans": "921"}],
    )

    result = run_trackside_ap_plan_refresh({"db_path": str(database.path)})

    assert result["count"] == 1
    assert result["rows"][0]["station_name"] == "站点A"


def test_native_trackside_plan_refresh_preserves_cancellation() -> None:
    with pytest.raises(BackgroundTaskCancelled, match="后台任务已取消"):
        run_trackside_ap_plan_refresh({}, should_cancel=lambda: True)


def test_plan_refresh_handler_does_not_delegate_to_legacy_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_legacy(*_args, **_kwargs):
        raise AssertionError("轨旁 AP 规划刷新不应再调用 legacy_tasks")

    monkeypatch.setattr(rail_transit_jobs.legacy_tasks, "_trackside_ap_plan_refresh", fail_legacy)
    monkeypatch.setattr(
        rail_transit_jobs,
        "run_trackside_ap_plan_refresh",
        lambda *_args: {"rows": [], "count": 0},
    )

    result = run_job(
        BackgroundJob(job_id="trackside-plan-native", task_type="trackside_ap_plan_refresh")
    )

    assert result.ok is True
    assert result.result["count"] == 0
