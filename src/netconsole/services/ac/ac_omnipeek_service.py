from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from netconsole.core.database import Database
from netconsole.models.omnipeek_name_table import OmniPeekExportConfig, SOURCE_DEVICE_MANAGEMENT
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.device_scope import filter_current_debug_devices
from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.services.omnipeek_name_table_service import (
    OmniPeekNameTableService,
    build_omnipeek_entries,
    build_omnipeek_preview_rows,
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


def build_omnipeek_name_table_preview(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    """Build the OmniPeek preview from V2 device and FIT-AP repositories."""

    _emit(progress, "omnipeek_name_table_preview", 0, 3, "正在后台收集 OmniPeek 名称数据")
    _check_cancel(should_cancel)
    database = Database(Path(str(params.get("db_path") or "")))
    site_name = str(params.get("site_name") or "")
    device_repository = DeviceRepository(database)
    ac_repository = AcRepository(database)
    filters = dict(params.get("device_filters") or {})
    allowed_filters = {
        key: filters.get(key)
        for key in ("search", "vendor", "device_type", "group_filter")
        if filters.get(key) is not None
    }
    devices = filter_current_debug_devices(device_repository.list(**allowed_filters))
    selected_device_uuids = {
        str(value) for value in params.get("selected_device_uuids") or [] if str(value)
    }
    if selected_device_uuids:
        devices = [
            device for device in devices if str(device.device_uuid or "") in selected_device_uuids
        ]
    groups = DeviceGroupRepository(database, site_name).list() if site_name else []
    group_names = {int(group.id): group.name for group in groups if group.id is not None}
    service = OmniPeekNameTableService(ac_repository, device_repository)
    selected_fit_ap_ids = [
        str(value) for value in params.get("selected_fit_ap_ids") or [] if str(value)
    ]
    include_ac_fit_ap = bool(params.get("include_ac_fit_ap", True))
    include_ap_extensions = bool(params.get("include_ap_extensions", True))
    include_device_mr = bool(params.get("include_device_mr", True))
    scope_extensions_to_fit_ap = bool(params.get("scope_extensions_to_fit_ap", False))
    items = service.collect_items(
        include_ac_fit_ap=include_ac_fit_ap,
        include_ap_extensions=include_ap_extensions,
        include_device_mr=include_device_mr,
        ac_device_uuid=str(params.get("ac_uuid") or "") or None,
        devices=devices,
        group_names=group_names,
        selected_fit_ap_ids=selected_fit_ap_ids,
        scope_extensions_to_fit_ap=scope_extensions_to_fit_ap,
    )
    _emit(progress, "omnipeek_name_table_preview", 2, 3, "正在整理预览和异常统计")
    _check_cancel(should_cancel)
    source_counts = service.source_counts(
        ac_device_uuid=str(params.get("ac_uuid") or "") or None,
        devices=devices,
        selected_fit_ap_ids=selected_fit_ap_ids,
        scope_extensions_to_fit_ap=scope_extensions_to_fit_ap,
    )
    source_counts[SOURCE_DEVICE_MANAGEMENT] = sum(
        1 for item in items if SOURCE_DEVICE_MANAGEMENT in (item.sources or [item.source])
    )
    export_config = OmniPeekExportConfig(
        line_name=str(params.get("line_name") or "线路"),
        output_path=Path("preview.nam"),
        include_ac_fit_ap=include_ac_fit_ap,
        include_ap_extensions=include_ap_extensions,
        include_device_mr=include_device_mr,
        export_trackside_physical=bool(params.get("export_trackside_physical", True)),
        export_trackside_r1=bool(params.get("export_trackside_r1", True)),
        export_trackside_r2=bool(params.get("export_trackside_r2", True)),
        export_onboard_physical=bool(params.get("export_onboard_physical", True)),
        export_onboard_r1=bool(params.get("export_onboard_r1", True)),
        export_onboard_r2=bool(params.get("export_onboard_r2", True)),
        onboard_radio_mode=str(params.get("onboard_radio_mode") or "auto"),
        enable_h3c_derivation=bool(params.get("enable_h3c_derivation", True)),
        colors={str(key): str(value) for key, value in dict(params.get("colors") or {}).items()},
    )
    preview_items = build_omnipeek_preview_rows(items, export_config)
    abnormal = [item for item in preview_items if item["status"] != "正常"]
    exportable_entries = build_omnipeek_entries(items, export_config)
    selectable_items = sum(1 for item in preview_items if item["selected"])
    stats = {
        "total": len(items),
        "selected": selectable_items,
        "abnormal": len(abnormal),
        "mac_conflict": sum(1 for item in preview_items if item["status"] == "MAC冲突"),
        "r2_failed": sum(1 for item in preview_items if item["status"] == "R2推导失败"),
        "missing_mac": sum(1 for item in preview_items if item["status"] == "缺少物理MAC"),
        "preview_count": len(preview_items),
        "exportable_entries": len(exportable_entries),
        "skipped": len(items) - selectable_items,
        "error_count": len(abnormal),
    }
    _emit(progress, "omnipeek_name_table_preview", 3, 3, "OmniPeek 名称表预览已就绪")
    return {
        "items": preview_items,
        "source_counts": source_counts,
        "stats": stats,
        "config": {
            "line_name": export_config.line_name,
            "include_ac_fit_ap": export_config.include_ac_fit_ap,
            "include_ap_extensions": export_config.include_ap_extensions,
            "include_device_mr": export_config.include_device_mr,
            "export_trackside_physical": export_config.export_trackside_physical,
            "export_trackside_r1": export_config.export_trackside_r1,
            "export_trackside_r2": export_config.export_trackside_r2,
            "export_onboard_physical": export_config.export_onboard_physical,
            "export_onboard_r1": export_config.export_onboard_r1,
            "export_onboard_r2": export_config.export_onboard_r2,
            "onboard_radio_mode": export_config.onboard_radio_mode,
            "enable_h3c_derivation": export_config.enable_h3c_derivation,
            "colors": export_config.colors,
        },
    }


__all__ = ["build_omnipeek_name_table_preview"]
