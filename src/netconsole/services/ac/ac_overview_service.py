from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from netconsole.core.database import Database
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.ac.ac_models import is_ac_device_type
from netconsole.services.ap_online_overview import ApOnlineOverviewService
from netconsole.services.device_scope import filter_current_debug_devices, require_current_debug_device
from netconsole.services.offline_ap_ledger import (
    build_current_ap_history_indexes,
    build_device_lookup_by_name,
    build_offline_ap_ledger,
)
from netconsole.services.job_center.job_context import BackgroundTaskCancelled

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


def build_ac_overview(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    """Build the AC overview from V2 repositories and current-scope rules.

    This is intentionally a business service rather than a Job Center adapter.  The
    Job Center handler can therefore use the same V2 implementation as other AC
    consumers without delegating a production task to a retired dispatcher.
    """

    _emit(progress, "ac_overview_refresh", 0, 4, "正在读取 FIT-AP 资源")
    _check_cancel(should_cancel)
    ac_uuid = str(params.get("ac_uuid") or "").strip()
    database = Database(Path(str(params.get("db_path") or "")))
    device_repository = DeviceRepository(database)
    active_ac_ids = {
        str(device.device_uuid or "")
        for device in filter_current_debug_devices(device_repository.list())
        if is_ac_device_type(device.device_type, vendor=device.device_vendor) and device.device_uuid
    }
    if ac_uuid:
        ac_device = device_repository.get_by_uuid(ac_uuid)
        if ac_device is None or not is_ac_device_type(
            ac_device.device_type,
            vendor=ac_device.device_vendor,
        ):
            raise ValueError("目标 AC 在当前局点不存在")
        require_current_debug_device(ac_device)

    repository = AcRepository(database)
    resources = repository.list_fit_ap_resources_with_metadata(ac_uuid)
    optical_rows = repository.list_fit_ap_optical(ac_uuid)
    if not ac_uuid:
        resources = [row for row in resources if str(row.get("ac_device_uuid") or "") in active_ac_ids]
        optical_rows = [row for row in optical_rows if str(row.get("ac_device_uuid") or "") in active_ac_ids]
    metadata_rows = repository.list_fit_ap_metadata()

    _emit(progress, "ac_overview_refresh", 1, 4, "正在读取容量规划")
    _check_cancel(should_cancel)
    capacity_details = repository.list_active_trackside_plan_capacity_details()
    uses_trackside_plan = bool(capacity_details)
    if not capacity_details:
        capacity_details = repository.list_station_ap_capacity_details()
    overview_rows = ApOnlineOverviewService.build_rows(
        metadata_rows=metadata_rows,
        fit_ap_resources=resources,
        optical_rows=optical_rows,
        capacity_details=capacity_details,
    )

    _emit(progress, "ac_overview_refresh", 2, 4, "正在计算离线 AP 台账")
    _check_cancel(should_cancel)
    latest_lldp, _latest_optical = build_current_ap_history_indexes(
        repository.list_current_ap_lldp_states(), resources
    )
    devices = filter_current_debug_devices(device_repository.list())
    stats, ledger = build_offline_ap_ledger(
        fit_ap_resources=resources,
        latest_lldp_by_ap=latest_lldp,
        device_lookup_by_name=build_device_lookup_by_name(devices),
    )
    _check_cancel(should_cancel)
    _emit(progress, "ac_overview_refresh", 4, 4, "AC 在线概览刷新完成")
    return {
        "overview_rows": overview_rows,
        "offline_ap_stats": stats,
        "offline_ap_ledger_rows": ledger,
        "uses_trackside_plan": uses_trackside_plan,
    }


def save_ac_overview_history_snapshot(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    payload = build_ac_overview(params, progress, should_cancel)
    _emit(progress, "ac_overview_history_snapshot", 0, 1, "正在保存 AP 在线概览历史")
    _check_cancel(should_cancel)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    count = repository.save_station_online_summary_history(
        [
            dict(row)
            for row in payload.get("overview_rows") or []
            if isinstance(row, dict)
        ]
    )
    _emit(progress, "ac_overview_history_snapshot", 1, 1, "AP 在线概览历史保存完成")
    return {"count": count}


__all__ = ["build_ac_overview", "save_ac_overview_history_snapshot"]
