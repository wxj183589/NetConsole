from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from netconsole.core.database import Database
from netconsole.repositories.ac_repository import AcRepository, TRACKSIDE_AP_PLAN_MODE
from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.services.rail_transit.ap_management_vlan_planning import project_legacy_station_rows
from netconsole.services.trackside_ap_plan_io import (
    bind_trackside_plan_station,
    normalize_trackside_plan_row,
    normalize_trackside_plan_rows,
    read_trackside_plan_file,
)

ProgressCallback = Callable[[str, int, int, str], None]
CancelCallback = Callable[[], bool]


def _check_cancel(should_cancel: CancelCallback | None) -> None:
    if should_cancel is not None and should_cancel():
        raise BackgroundTaskCancelled("后台任务已取消")


def _emit(
    progress: ProgressCallback | None,
    stage: str,
    current: int,
    total: int,
    message: str,
) -> None:
    if progress is not None:
        progress(stage, current, total, message)


def _station_rows(repository: AcRepository) -> list[dict[str, object]]:
    return [
        {
            "id": str(row.get("id") or ""),
            "name": str(row.get("station_name") or ""),
        }
        for row in repository.list_ap_extension_points()
        if str(row.get("belong_type") or "") == "__base_station__"
    ]


def run_trackside_ap_plan_import(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    _emit(progress, "trackside_ap_plan_import", 0, 1, "正在导入轨旁 AP 规划")
    _check_cancel(should_cancel)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    stations = _station_rows(repository)
    raw_rows = read_trackside_plan_file(Path(str(params.get("path") or "")))
    rows = normalize_trackside_plan_rows(
        [
            bind_trackside_plan_station(
                normalize_trackside_plan_row(
                    row,
                    row_number=int(row.get("__source_row_number__") or index),
                ),
                stations,
                row_number=int(row.get("__source_row_number__") or index),
            )
            for index, row in enumerate(raw_rows, start=2)
        ]
    )
    _check_cancel(should_cancel)
    repository.replace_trackside_ap_plan_rows(TRACKSIDE_AP_PLAN_MODE, rows)
    _emit(progress, "trackside_ap_plan_import", 1, 1, "轨旁 AP 规划导入完成")
    return {"count": len(rows)}


def run_trackside_ap_plan_refresh(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    _emit(progress, "trackside_ap_plan_refresh", 0, 1, "正在加载轨旁 AP 规划")
    _check_cancel(should_cancel)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    rows = repository.list_trackside_ap_plan(
        str(params.get("mode") or TRACKSIDE_AP_PLAN_MODE)
    )
    _emit(progress, "trackside_ap_plan_refresh", 1, 1, "轨旁 AP 规划加载完成")
    return {"rows": rows, "count": len(rows)}


def run_trackside_ap_plan_save(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    rows = [
        dict(row)
        for row in params.get("rows") or []
        if isinstance(row, dict)
    ]
    if not rows and isinstance(params.get("draft"), dict):
        rows = project_legacy_station_rows(dict(params["draft"]))
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    stations = _station_rows(repository)
    normalized_rows = normalize_trackside_plan_rows(
        [
            bind_trackside_plan_station(
                normalize_trackside_plan_row(row, row_number=index),
                stations,
                row_number=index,
            )
            for index, row in enumerate(rows, start=2)
        ]
    )
    row_count = len(normalized_rows)
    total = max(row_count, 1)
    _emit(progress, "trackside_ap_plan_save", 0, total, "正在保存逐站轨旁 AP 规划")
    _check_cancel(should_cancel)
    repository.replace_trackside_ap_plan_rows(TRACKSIDE_AP_PLAN_MODE, normalized_rows)
    _emit(progress, "trackside_ap_plan_save", total, total, "逐站轨旁 AP 规划保存完成")
    return {"count": row_count}


__all__ = [
    "run_trackside_ap_plan_import",
    "run_trackside_ap_plan_refresh",
    "run_trackside_ap_plan_save",
]
