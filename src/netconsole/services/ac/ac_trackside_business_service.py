from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from netconsole.core.database import Database
from netconsole.core.sources.switch_source import build_switch_data_lookup
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.device_scope import filter_current_debug_devices
from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.services.offline_ap_ledger import (
    build_current_ap_history_indexes,
    build_device_lookup_by_name,
    build_offline_ap_ledger,
)
from netconsole.services.rail_transit.effective_trackside_ap_scope import (
    resolve_effective_trackside_ap_scope_from_database,
)
from netconsole.services.trackside_ap_business import (
    build_trackside_ap_business_rows,
    filter_station_switch_devices,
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


def build_ac_trackside_business(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    """Build the trackside AP view from V2 device facts and FIT-AP resources."""

    _emit(progress, "ac_trackside_business_refresh", 0, 5, "正在读取设备和接口数据")
    _check_cancel(should_cancel)
    database = Database(Path(str(params.get("db_path") or "")))
    site_name = str(params.get("site_name") or "")
    ac_uuid = str(params.get("ac_uuid") or "").strip()
    device_repository = DeviceRepository(database)
    fact_repository = DeviceFactRepository(database)
    ac_repository = AcRepository(database)
    devices = filter_station_switch_devices(
        filter_current_debug_devices(device_repository.list()),
        database,
        site_name,
    )
    interfaces_by_device: dict[str, list[dict[str, object | None]]] = {}
    optical_by_device: dict[str, list[dict[str, object | None]]] = {}
    lldp_by_device: dict[str, list[dict[str, object | None]]] = {}
    for offset in range(0, len(devices), 32):
        _check_cancel(should_cancel)
        batch = [
            str(device.device_uuid)
            for device in devices[offset : offset + 32]
            if device.device_uuid
        ]
        interfaces_by_device.update(fact_repository.list_device_interfaces_for_uuids(batch))
        optical_by_device.update(fact_repository.list_optical_modules_for_uuids(batch))
        lldp_by_device.update(fact_repository.list_lldp_neighbors_for_uuids(batch))
        completed = min(offset + 32, len(devices))
        _emit(
            progress,
            "ac_trackside_business_refresh",
            completed,
            len(devices),
            f"正在读取设备事实 {completed}/{len(devices)}",
        )

    latest_switch_collect_runs = {
        str(row.get("device_uuid") or ""): str(row.get("collect_run_uuid") or "")
        for row in fact_repository.list_device_facts()
        if row.get("device_uuid") and row.get("collect_run_uuid")
    }
    collect_runs = fact_repository.get_collect_runs(list(latest_switch_collect_runs.values()))
    latest_switch_collection_attempts = {
        device_uuid: collect_runs[collect_run_uuid]
        for device_uuid, collect_run_uuid in latest_switch_collect_runs.items()
        if collect_run_uuid in collect_runs
    }
    lookup = build_switch_data_lookup(devices, optical_by_device)
    _emit(progress, "ac_trackside_business_refresh", 3, 5, "正在读取 FIT-AP 和离线台账")
    resources = (
        ac_repository.list_fit_ap_resources_with_metadata(ac_uuid)
        if ac_uuid
        else ac_repository.list_all_fit_ap_resources_with_metadata()
    )
    latest_lldp, _latest_optical = build_current_ap_history_indexes(
        ac_repository.list_current_ap_lldp_states(), resources
    )
    _stats, ledger = build_offline_ap_ledger(
        fit_ap_resources=resources,
        latest_lldp_by_ap=latest_lldp,
        device_lookup_by_name=build_device_lookup_by_name(
            filter_current_debug_devices(device_repository.list())
        ),
    )
    _emit(progress, "ac_trackside_business_refresh", 4, 5, "正在构建轨旁 AP 业务行")
    _check_cancel(should_cancel)
    all_resources = ac_repository.list_all_fit_ap_resources_with_metadata()
    scope = resolve_effective_trackside_ap_scope_from_database(
        database,
        site_id=site_name,
        resource_rows=all_resources,
    )
    rows = build_trackside_ap_business_rows(
        devices,
        interfaces_by_device,
        optical_by_device,
        ac_repository.list_all_fit_ap_optical(),
        lldp_by_device,
        all_resources,
        lookup,
        ac_repository.get_active_trackside_pvid_plan(),
        ledger,
        station_names=scope.station_names,
        latest_switch_collect_runs=latest_switch_collect_runs,
        latest_switch_collection_attempts=latest_switch_collection_attempts,
    )
    try:
        from netconsole.services.rail_transit.trackside_ap_identity_shadow import (
            TracksideApIdentityShadowService,
        )

        identity_shadow = TracksideApIdentityShadowService().shadow_rows(rows, all_resources).to_payload()
    except Exception as exc:
        from netconsole.services.rail_transit.trackside_ap_identity_shadow import (
            unavailable_trackside_identity_shadow,
        )

        identity_shadow = unavailable_trackside_identity_shadow(len(rows), exc)
    _emit(progress, "ac_trackside_business_refresh", 5, 5, "轨旁 AP 业务刷新完成")
    return {"rows": rows, "identity_shadow": identity_shadow}


__all__ = ["build_ac_trackside_business"]
