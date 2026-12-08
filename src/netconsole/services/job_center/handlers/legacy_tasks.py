from __future__ import annotations

import csv
import io
import json
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from netconsole.services.background_job import BackgroundJob
from netconsole.services.job_center.job_context import BackgroundTaskCancelled as JobCenterTaskCancelled

ProgressCallback = Callable[[str, int, int, str], None]
CancelCallback = Callable[[], bool]

_CONTENT_TEXT_BUDGET_BYTES = 48 * 1024
_PAIR_TEXT_BUDGET_BYTES = 18 * 1024
_PAIR_DIFF_BUDGET_BYTES = 8 * 1024
_WIRELESS_ROWS_BUDGET_BYTES = 28 * 1024
_WIRELESS_RAW_TEXT_BUDGET_BYTES = 16 * 1024


class BackgroundTaskCancelled(JobCenterTaskCancelled):
    pass


def run_background_task(job: BackgroundJob, progress_callback: ProgressCallback | None = None, should_cancel: CancelCallback | None = None) -> dict[str, Any]:
    job.validate()
    params = dict(job.params or {})
    if job.task_type == "device_csv_import":
        return _device_csv_import(params, progress_callback, should_cancel)
    if job.task_type == "device_list_page":
        return _device_list_page(params, progress_callback, should_cancel)
    if job.task_type == "device_object_history_page":
        return _device_object_history_page(params, progress_callback, should_cancel)
    if job.task_type == "trackside_interface_history_page":
        return _trackside_interface_history_page(params, progress_callback, should_cancel)
    if job.task_type == "car_network_point_table_import":
        return _car_network_point_table_import(params, progress_callback, should_cancel)
    if job.task_type == "car_network_point_table_load":
        return _car_network_point_table_load(params, progress_callback, should_cancel)
    if job.task_type == "car_network_refresh_all":
        return _car_network_refresh_all(params, progress_callback, should_cancel)
    if job.task_type == "car_network_generate_point_table":
        return _car_network_generate_point_table(params, progress_callback, should_cancel)
    if job.task_type == "car_network_save_point_table":
        return _car_network_save_point_table(params, progress_callback, should_cancel)
    if job.task_type == "trackside_ap_plan_import":
        return _trackside_ap_plan_import(params, progress_callback, should_cancel)
    if job.task_type == "trackside_ap_plan_refresh":
        return _trackside_ap_plan_refresh(params, progress_callback, should_cancel)
    if job.task_type == "trackside_ap_plan_save":
        return _trackside_ap_plan_save(params, progress_callback, should_cancel)
    if job.task_type == "vehicle_mr_mapping_import":
        return _vehicle_mr_mapping_import(params, progress_callback, should_cancel)
    if job.task_type == "vehicle_mr_mapping_load":
        return _vehicle_mr_mapping_load(params, progress_callback, should_cancel)
    if job.task_type == "vehicle_mr_mapping_save":
        return _vehicle_mr_mapping_save(params, progress_callback, should_cancel)
    if job.task_type == "vehicle_mr_online_refresh_all":
        return _vehicle_mr_online_refresh_all(params, progress_callback, should_cancel)
    if job.task_type == "vehicle_mr_ap_mapping_refresh":
        return _vehicle_mr_ap_mapping_refresh(params, progress_callback, should_cancel)
    if job.task_type == "vehicle_mr_event_page":
        return _vehicle_mr_event_page(params, progress_callback, should_cancel)
    if job.task_type == "vehicle_mr_history_query":
        return _vehicle_mr_history_query(params, progress_callback, should_cancel)
    if job.task_type == "fit_ap_metadata_import":
        return _fit_ap_metadata_import(params, progress_callback, should_cancel)
    if job.task_type == "fit_ap_extension_preview":
        return _fit_ap_extension_preview(params, progress_callback, should_cancel)
    if job.task_type == "fit_ap_extension_commit":
        return _fit_ap_extension_commit(params, progress_callback, should_cancel)
    if job.task_type == "ac_overview_refresh":
        return _ac_overview_refresh(params, progress_callback, should_cancel)
    if job.task_type == "ac_fit_ap_resources_refresh":
        return _ac_fit_ap_resources_refresh(params, progress_callback, should_cancel)
    if job.task_type == "ac_fit_ap_optical_refresh":
        return _ac_fit_ap_optical_refresh(params, progress_callback, should_cancel)
    if job.task_type == "ac_ap_extensions_refresh":
        return _ac_ap_extensions_refresh(params, progress_callback, should_cancel)
    if job.task_type == "omnipeek_name_table_preview":
        return _omnipeek_name_table_preview(params, progress_callback, should_cancel)
    if job.task_type == "ac_overview_history_snapshot":
        return _ac_overview_history_snapshot(params, progress_callback, should_cancel)
    if job.task_type == "ac_station_online_history_page":
        return _ac_station_online_history_page(params, progress_callback, should_cancel)
    if job.task_type == "ac_ap_history_page":
        return _ac_ap_history_page(params, progress_callback, should_cancel)
    if job.task_type == "ac_trackside_business_refresh":
        return _ac_trackside_business_refresh(params, progress_callback, should_cancel)
    if job.task_type == "config_compare_latest_running_between_devices":
        return _config_compare_latest_running_between_devices(params, progress_callback, should_cancel)
    if job.task_type == "config_compare_latest_snapshots":
        return _config_compare_latest_snapshots(params, progress_callback, should_cancel)
    if job.task_type == "config_compare_snapshot_pair":
        return _config_compare_snapshot_pair(params, progress_callback, should_cancel)
    if job.task_type == "config_snapshot_load_content":
        return _config_snapshot_load_content(params, progress_callback, should_cancel)
    if job.task_type == "config_snapshot_copy":
        return _config_snapshot_copy(params, progress_callback, should_cancel)
    if job.task_type == "config_snapshot_pair_load_content":
        return _config_snapshot_pair_load_content(params, progress_callback, should_cancel)
    if job.task_type == "config_snapshot_delete_many":
        return _config_snapshot_delete_many(params, progress_callback, should_cancel)
    if job.task_type == "online_mr_parse":
        return _online_mr_parse(params, progress_callback, should_cancel)
    if job.task_type == "mesh_log_import":
        return _mesh_log_import(params, progress_callback, should_cancel)
    if job.task_type == "mesh_derived_rebuild":
        return _mesh_derived_rebuild(params, progress_callback, should_cancel)
    if job.task_type == "online_mr_report_export":
        return _online_mr_report_export(params, progress_callback, should_cancel)
    if job.task_type == "wireless_scan_history_refresh":
        return _wireless_scan_history_refresh(params, progress_callback, should_cancel)
    if job.task_type == "wireless_scan_result_load":
        return _wireless_scan_result_load(params, progress_callback, should_cancel)
    if job.task_type == "ac_devices_refresh":
        return _ac_devices_refresh(params, progress_callback, should_cancel)
    if job.task_type == "ac_fit_ap_delete_many":
        return _ac_fit_ap_delete_many(params, progress_callback, should_cancel)
    if job.task_type == "ac_ap_extension_save":
        return _ac_ap_extension_save(params, progress_callback, should_cancel)
    if job.task_type == "ac_ap_extension_delete":
        return _ac_ap_extension_delete(params, progress_callback, should_cancel)
    if job.task_type == "ac_ap_extension_clear":
        return _ac_ap_extension_clear(params, progress_callback, should_cancel)
    if job.task_type == "ac_station_overview_value_save":
        return _ac_station_overview_value_save(params, progress_callback, should_cancel)
    if job.task_type == "device_detail_load_all":
        return _device_detail_load_all(params, progress_callback, should_cancel)
    if job.task_type == "fit_ap_detail_load":
        return _fit_ap_detail_load(params, progress_callback, should_cancel)
    if job.task_type == "fit_ap_metadata_save":
        return _fit_ap_metadata_save(params, progress_callback, should_cancel)
    if job.task_type == "online_mr_collection_devices_refresh":
        return _online_mr_collection_devices_refresh(params, progress_callback, should_cancel)
    if job.task_type == "online_mr_mark_stale_sessions":
        return _online_mr_mark_stale_sessions(params, progress_callback, should_cancel)
    if job.task_type == "mesh_mr_profiles_refresh":
        return _mesh_mr_profiles_refresh(params, progress_callback, should_cancel)
    if job.task_type == "file_management_navigation_refresh":
        return _file_management_navigation_refresh(params, progress_callback, should_cancel)
    if job.task_type == "device_mutation":
        return _device_mutation(params, progress_callback, should_cancel)
    if job.task_type == "device_lookup":
        return _device_lookup(params, progress_callback, should_cancel)
    if job.task_type == "device_group_refresh":
        return _device_group_refresh(params, progress_callback, should_cancel)
    if job.task_type == "device_group_create":
        return _device_group_create(params, progress_callback, should_cancel)
    if job.task_type == "device_group_rename":
        return _device_group_rename(params, progress_callback, should_cancel)
    if job.task_type == "device_group_count_devices":
        return _device_group_count_devices(params, progress_callback, should_cancel)
    if job.task_type == "device_group_delete":
        return _device_group_delete(params, progress_callback, should_cancel)
    if job.task_type == "trackside_device_detail_resolve":
        return _trackside_device_detail_resolve(params, progress_callback, should_cancel)
    if job.task_type == "trackside_fit_ap_detail_resolve":
        return _trackside_fit_ap_detail_resolve(params, progress_callback, should_cancel)
    if job.task_type == "network_profile_store":
        return _network_profile_store(params, progress_callback, should_cancel)
    raise ValueError(f"不支持的后台任务类型：{job.task_type}")


def _path_resolver_from_params(params: dict[str, Any]):
    from netconsole.core.paths import PathResolver

    app_root = str(params.get("app_root") or "").strip() or None
    data_root = str(params.get("data_root") or "").strip() or None
    return PathResolver(app_root=Path(app_root) if app_root else None, data_root=Path(data_root) if data_root else None)


def _site_database_from_params(params: dict[str, Any]):
    from netconsole.core.database import Database

    resolver = _path_resolver_from_params(params)
    site_name = str(params.get("site_name") or "demo").strip() or "demo"
    raw_db_path = str(params.get("db_path") or "").strip()
    candidates: list[Path] = []

    if raw_db_path:
        candidate = Path(raw_db_path)
        if not candidate.is_absolute():
            candidate = resolver.data_root / candidate
        candidates.append(candidate.resolve())
    candidates.append(resolver.site_db_path(site_name).resolve())

    unique_candidates: list[Path] = []
    for candidate in candidates:
        if candidate not in unique_candidates:
            unique_candidates.append(candidate)

    last_error: Exception | None = None
    for db_path in unique_candidates:
        try:
            if not db_path.exists():
                continue
            db_path.parent.mkdir(parents=True, exist_ok=True)
            database = Database(db_path)
            connection = database.connect()
            try:
                connection.execute("SELECT 1").fetchone()
            finally:
                connection.close()
            return database
        except Exception as exc:
            last_error = exc

    paths_text = "\n".join(str(path) for path in unique_candidates)
    raise RuntimeError(
        f"无法打开局点数据库，配置快照后台任务失败。\n"
        f"site={site_name}\n"
        f"候选数据库路径：\n{paths_text}\n"
        f"原始错误：{last_error or 'database file not found'}"
    )


def _online_mr_mark_stale_sessions(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.online_mr_session_store import OnlineMrSessionStore

    _check_cancel(should_cancel)
    site_name = str(params.get("site_name") or "")
    changed = OnlineMrSessionStore(_path_resolver_from_params(params)).mark_stale_sessions_aborted(site_name)
    return {"changed_count": len(changed)}


def _write_background_text_artifact(params: dict[str, Any], subdir: str, prefix: str, text: str) -> Path:
    cache_dir = _path_resolver_from_params(params).runtime_cache_dir / subdir
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.txt"
    path.write_text(text, encoding="utf-8")
    return path


def _wireless_scan_history_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.repositories.wireless_scan_repository import WirelessScanRepository

    repository = WirelessScanRepository(Path(str(params.get("db_path") or "")))
    runs = repository.list_runs(limit=max(1, min(int(params.get("limit") or 200), 500)))
    rows: list[dict[str, Any]] = []
    total = max(len(runs), 1)
    for index, run in enumerate(runs, start=1):
        _check_cancel(should_cancel)
        results = repository.list_results(str(run.get("scan_id") or ""))
        matched = [row for row in results if row.get("matched_trackside_ap")]
        strongest = max(matched, key=lambda row: row.get("rssi_dbm") or -999, default={})
        rows.append(
            {
                "run": run,
                "band24_count": sum(1 for row in results if row.get("band") == "2.4G"),
                "band5_count": sum(1 for row in results if row.get("band") == "5G"),
                "strongest_ap": strongest.get("matched_ap_name") or "-",
                "strongest_rssi": strongest.get("rssi_dbm") or "-",
            }
        )
        if index == len(runs) or index % 20 == 0:
            _emit(progress, "wireless_scan_history_refresh", index, total, f"正在加载扫描历史 {index}/{len(runs)}")
    return {"rows": rows}


def _wireless_scan_result_load(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.repositories.wireless_scan_repository import WirelessScanRepository
    from netconsole.services.network_tools.wireless_scan_service import repository_row_to_display_row
    from netconsole.utils.text_encoding import read_text_with_fallback

    _emit(progress, "wireless_scan_result_load", 0, 2, "正在后台读取无线扫描结果")
    _check_cancel(should_cancel)
    repository = WirelessScanRepository(Path(str(params.get("db_path") or "")))
    all_rows = repository.list_results(str(params.get("scan_id") or ""))
    limit = max(1, min(int(params.get("limit") or 500), 2000))
    all_display_rows = [repository_row_to_display_row(row) for row in all_rows[:limit]]
    rows, rows_omitted = _bounded_json_items(
        all_display_rows,
        _WIRELESS_ROWS_BUDGET_BYTES,
    )
    raw_file = Path(str(params.get("raw_file") or ""))
    full_raw_text = read_text_with_fallback(raw_file) if raw_file.is_file() else ""
    raw_text, raw_text_truncated, raw_text_original_length = _limited_terminal_text(
        full_raw_text,
        int(params.get("raw_max_chars") or len(full_raw_text)),
        max_json_bytes=_WIRELESS_RAW_TEXT_BUDGET_BYTES,
    )
    _emit(progress, "wireless_scan_result_load", 2, 2, "无线扫描结果加载完成")
    return {
        "rows": rows,
        "total_items": len(all_rows),
        "returned_items": len(rows),
        "rows_omitted": rows_omitted,
        "raw_text": raw_text,
        "raw_text_truncated": raw_text_truncated,
        "raw_text_original_length": raw_text_original_length,
        "scan_id": str(params.get("scan_id") or ""),
    }


def _device_csv_import(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.device_group_repository import DeviceGroupRepository
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.device_import_export import DeviceImportExportService

    _emit(progress, "device_csv_import", 0, 1, "正在导入设备 CSV")
    _check_cancel(should_cancel)
    db_path = Path(str(params.get("db_path") or ""))
    site_name = str(params.get("site_name") or "")
    database = Database(db_path)
    service = DeviceImportExportService(DeviceRepository(database), DeviceGroupRepository(database, site_name) if site_name else None)
    result = service.import_csv(Path(str(params.get("path") or "")))
    _emit(progress, "device_csv_import", 1, 1, "设备 CSV 导入完成")
    return {
        "created": result.created,
        "skipped": result.skipped,
        "groups_created": result.groups_created,
        "errors": list(result.errors),
    }


def _device_list_page(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from math import ceil

    from netconsole.core.database import Database
    from netconsole.repositories.device_group_repository import DeviceGroupRepository
    from netconsole.repositories.device_repository import DeviceRepository

    _emit(progress, "device_list_page", 0, 2, "正在后台查询设备列表")
    _check_cancel(should_cancel)
    database = Database(Path(str(params.get("db_path") or "")))
    filters = dict(params.get("filters") or {})
    allowed_filters = {key: filters.get(key) for key in ("search", "vendor", "device_type", "group_filter") if filters.get(key) is not None}
    devices = DeviceRepository(database).list(**allowed_filters)
    total = len(devices)
    page_size = max(1, min(int(params.get("page_size") or 200), 1000))
    total_pages = max(ceil(total / page_size), 1)
    current_page = max(1, min(int(params.get("current_page") or 1), total_pages))
    start = (current_page - 1) * page_size
    page_devices = devices[start : start + page_size]
    site_name = str(params.get("site_name") or "")
    groups = DeviceGroupRepository(database, site_name).list() if site_name else []
    _emit(progress, "device_list_page", 2, 2, "设备列表加载完成")
    return {
        "devices": [device.to_record() for device in page_devices],
        "total_items": total,
        "total_pages": total_pages,
        "current_page": current_page,
        "page_size": page_size,
        "groups": [{"id": group.id, "name": group.name} for group in groups],
    }


def _device_object_history_page(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from math import ceil

    from netconsole.core.database import Database
    from netconsole.repositories.device_fact_repository import DeviceFactRepository

    _emit(progress, "device_object_history_page", 0, 1, "正在查询设备历史")
    _check_cancel(should_cancel)
    repository = DeviceFactRepository(Database(Path(str(params.get("db_path") or ""))))
    history_kind = str(params.get("history_kind") or "")
    device_uuid = str(params.get("device_uuid") or "")
    object_name = str(params.get("object_name") or "")
    page_size = max(1, min(int(params.get("page_size") or 200), 1000))
    total = repository.count_object_history(history_kind, device_uuid, object_name)
    total_pages = max(ceil(total / page_size), 1)
    current_page = min(max(int(params.get("page") or 1), 1), total_pages)
    rows = repository.list_object_history_page(
        history_kind,
        device_uuid,
        object_name,
        limit=page_size,
        offset=(current_page - 1) * page_size,
    )
    _emit(progress, "device_object_history_page", 1, 1, "设备历史查询完成")
    return {
        "rows": rows,
        "total_items": total,
        "total_pages": total_pages,
        "current_page": current_page,
        "page_size": page_size,
    }


def _trackside_interface_history_page(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    result = _device_object_history_page(
        {
            **params,
            "history_kind": "optical",
            "object_name": str(params.get("interface_name") or ""),
        },
        progress,
        should_cancel,
    )
    from netconsole.core.database import Database
    from netconsole.repositories.device_repository import DeviceRepository

    database = Database(Path(str(params.get("db_path") or "")))
    device_uuid = str(params.get("device_uuid") or "")
    device = next((item for item in DeviceRepository(database).list() if str(item.device_uuid or "") == device_uuid), None)
    result["rows"] = [_trackside_interface_history_row(dict(row), device, device_uuid) for row in result.get("rows") or []]
    return result


def _trackside_interface_history_row(row: dict[str, Any], device: Any, device_uuid: str) -> dict[str, Any]:
    return {
        **row,
        "source_device_name": device.name if device is not None else row.get("device_uuid"),
        "source_device_id": device_uuid,
        "host": device.ip_address if device is not None else "",
        "optical_status": row.get("status"),
        "session_id": row.get("collect_run_uuid"),
    }


def _car_network_point_table_import(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.rail_transit.car_network_diagnostic import CarNetworkPointTableStore

    _emit(progress, "car_network_point_table_import", 0, 1, "正在导入车内通信点表")
    _check_cancel(should_cancel)
    site_name = str(params.get("site_name") or "")
    store = CarNetworkPointTableStore(_path_resolver_from_params(params), site_name)
    count = store.import_file(Path(str(params.get("path") or "")))
    nodes = store.load()
    _emit(progress, "car_network_point_table_import", 1, 1, "车内通信点表导入完成")
    return {"count": count, "nodes": [asdict(node) for node in nodes]}


def _car_network_point_table_load(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.rail_transit.car_network_diagnostic import CarNetworkGlobalConfigStore, CarNetworkPointTableStore, merge_global_config

    _emit(progress, "car_network_point_table_load", 0, 1, "正在加载车内通信点表")
    _check_cancel(should_cancel)
    site_name = str(params.get("site_name") or "")
    paths = _path_resolver_from_params(params)
    global_config = merge_global_config(CarNetworkGlobalConfigStore(paths, site_name).load())
    nodes = CarNetworkPointTableStore(paths, site_name).load()
    _emit(progress, "car_network_point_table_load", 1, 1, "车内通信点表加载完成")
    return {"global_config": global_config, "nodes": [asdict(node) for node in nodes], "count": len(nodes)}


def _car_network_refresh_all(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.rail_transit.car_network_diagnostic import (
        CarNetworkPointTableStore,
        build_car_network_trains,
        sort_car_network_trains,
    )
    from netconsole.services.vehicle_mr_online import normalize_train_no

    _emit(progress, "car_network_refresh_all", 0, 2, "正在加载车内通信点表")
    _check_cancel(should_cancel)
    site_name = str(params.get("site_name") or "")
    paths = _path_resolver_from_params(params)
    nodes = CarNetworkPointTableStore(paths, site_name).load()
    trains = build_car_network_trains(DeviceRepository(Database(Path(str(params.get("db_path") or "")))), site_name)
    if not trains:
        trains = _fallback_car_network_trains(nodes, normalize_train_no)
    trains = sort_car_network_trains(trains)
    nodes = sorted(nodes, key=lambda node: (str(node.train_no or node.train_id), str(node.node_name)))
    _emit(progress, "car_network_refresh_all", 2, 2, "车内通信点表刷新完成")
    return {
        "nodes": [asdict(node) for node in nodes],
        "trains": [asdict(train) if hasattr(train, "__dataclass_fields__") else dict(train) for train in trains],
    }


def _fallback_car_network_trains(nodes: list[Any], normalize_train_no_func: Callable[[object], str]) -> list[Any]:
    from netconsole.services.rail_transit.car_network_diagnostic import CarNetworkTrain, sort_car_network_trains

    trains: list[CarNetworkTrain] = []
    seen: set[str] = set()
    for node in nodes:
        key = str(getattr(node, "train_id", "") or getattr(node, "train_no", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        train_no = str(getattr(node, "train_no", "") or normalize_train_no_func(getattr(node, "train_id", "")))
        trains.append(CarNetworkTrain(str(getattr(node, "train_id", "") or f"列车{train_no}"), train_no, f"{train_no}车" if train_no else str(getattr(node, "train_id", ""))))
    return sort_car_network_trains(trains)


def _car_network_generate_point_table(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.rail_transit.car_network_diagnostic import (
        CarNetworkNode,
        CarNetworkGlobalConfigStore,
        CarNetworkPointTableStore,
        NODE_ORDER,
        default_point_table,
        generate_point_table_from_devices,
        merge_global_config,
    )
    from netconsole.services.rail_transit.train_identity import canonical_train_id_for, normalize_train_identity, train_identity_matches

    _emit(progress, "car_network_generate_point_table", 0, 1, "正在从设备管理生成点表")
    _check_cancel(should_cancel)
    site_name = str(params.get("site_name") or "")
    paths = _path_resolver_from_params(params)
    existing_nodes = [CarNetworkNode(**dict(row)) for row in params.get("nodes") or [] if isinstance(row, dict)]
    global_config = dict(params.get("global_config") or {})
    if not global_config:
        global_config = CarNetworkGlobalConfigStore(paths, site_name).load()
    global_config = merge_global_config(global_config)
    nodes = generate_point_table_from_devices(DeviceRepository(Database(Path(str(params.get("db_path") or "")))), site_name, existing_nodes, global_config)
    target_train = dict(params.get("target_train") or {})
    target_identity = normalize_train_identity(
        target_train.get("canonical_train_id"),
        target_train.get("train_id"),
        target_train.get("train_no"),
        target_train.get("display_name"),
    )
    if target_identity.canonical_train_id:
        target_values = (target_identity.canonical_train_id, target_identity.train_no, target_identity.display_name)
        current = [
            node
            for node in nodes
            if train_identity_matches((node.train_id, node.train_no, node.display_name), target_values)
        ]
        by_name = {node.normalized_name: node for node in current}
        defaults = default_point_table(
            target_identity.canonical_train_id,
            target_identity.train_no,
            global_config=global_config,
        )
        for default_node in defaults:
            previous = by_name.get(default_node.normalized_name)
            if previous is not None:
                continue
            node = default_node
            if node.normalized_name == "TC1-MR":
                node = replace(
                    node,
                    device_id=str(target_train.get("ct_mr_id") or ""),
                    device_name=str(target_train.get("ct_mr_name") or ""),
                )
            elif node.normalized_name == "TC2-MR":
                node = replace(
                    node,
                    device_id=str(target_train.get("tc_mr_id") or ""),
                    device_name=str(target_train.get("tc_mr_name") or ""),
                )
            node = replace(
                node,
                display_name=str(target_train.get("display_name") or target_identity.display_name),
                remark="在线列车六节点骨架预览",
            )
            nodes.append(node)
        nodes = sorted(nodes, key=lambda node: (canonical_train_id_for(node.train_id, node.train_no, node.display_name), NODE_ORDER.index(node.normalized_name) if node.normalized_name in NODE_ORDER else 99, node.node_name))
    if bool(params.get("save_result")):
        CarNetworkGlobalConfigStore(paths, site_name).save(global_config)
        CarNetworkPointTableStore(paths, site_name).save(nodes)
    generated_nodes_count = (
        sum(
            train_identity_matches(
                (node.train_id, node.train_no, node.display_name),
                (target_identity.canonical_train_id, target_identity.train_no, target_identity.display_name),
            )
            for node in nodes
        )
        if target_identity.canonical_train_id
        else len(nodes)
    )
    _emit(progress, "car_network_generate_point_table", 1, 1, "车内通信点表生成完成")
    return {
        "nodes": [asdict(node) for node in nodes],
        "count": len(nodes),
        "nodes_count": len(nodes),
        "generated_nodes_count": generated_nodes_count,
        "target_train": target_identity.canonical_train_id,
        "target_train_display": str(
            target_train.get("display_name") or target_identity.display_name
        ),
        "preview_status": "PENDING_SAVE",
        "preview_message": "已生成点表预览，等待用户保存",
        "saved": bool(params.get("save_result")),
    }


def _car_network_save_point_table(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.rail_transit.car_network_diagnostic import (
        CarNetworkGlobalConfigStore,
        CarNetworkNode,
        CarNetworkPointTableStore,
        normalize_train_network_defaults,
    )
    from netconsole.services.rail_transit.train_communication_point_table_service import TrainCommunicationPointTableService

    _emit(progress, "car_network_save_point_table", 0, 1, "正在保存车内通信点表")
    _check_cancel(should_cancel)
    site_name = str(params.get("site_name") or "")
    paths = _path_resolver_from_params(params)
    global_config = dict(params.get("global_config") or {})
    nodes = [CarNetworkNode(**dict(row)) for row in params.get("nodes") or [] if isinstance(row, dict)]
    nodes = normalize_train_network_defaults(nodes, global_config, overwrite_custom=bool(params.get("overwrite_custom", False)))
    CarNetworkGlobalConfigStore(paths, site_name).save(global_config)
    CarNetworkPointTableStore(paths, site_name).save(nodes)
    persisted_nodes = CarNetworkPointTableStore(paths, site_name).load()
    revision = TrainCommunicationPointTableService(paths).revision(site_name)
    if not persisted_nodes and nodes:
        raise RuntimeError("车内通信点表保存后无法重新读取")
    _emit(progress, "car_network_save_point_table", 1, 1, "车内通信点表保存完成")
    return {"nodes": [asdict(node) for node in persisted_nodes], "count": len(persisted_nodes), "revision": revision}


def _trackside_ap_plan_import(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository, TRACKSIDE_AP_PLAN_MODE
    from netconsole.services.trackside_ap_plan_io import (
        bind_trackside_plan_station,
        normalize_trackside_plan_row,
        normalize_trackside_plan_rows,
        read_trackside_plan_file,
    )

    _emit(progress, "trackside_ap_plan_import", 0, 1, "正在导入轨旁 AP 规划")
    _check_cancel(should_cancel)
    repository = AcRepository(
        Database(Path(str(params.get("db_path") or "")))
    )
    stations = _trackside_plan_station_rows(repository)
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
    repository.replace_trackside_ap_plan_rows(
        TRACKSIDE_AP_PLAN_MODE,
        rows,
    )
    _emit(progress, "trackside_ap_plan_import", 1, 1, "轨旁 AP 规划导入完成")
    return {"count": len(rows)}


def _trackside_ap_plan_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository, TRACKSIDE_AP_PLAN_MODE

    _emit(progress, "trackside_ap_plan_refresh", 0, 1, "正在加载轨旁 AP 规划")
    _check_cancel(should_cancel)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    rows = repository.list_trackside_ap_plan(str(params.get("mode") or TRACKSIDE_AP_PLAN_MODE))
    _emit(progress, "trackside_ap_plan_refresh", 1, 1, "轨旁 AP 规划加载完成")
    return {"rows": rows, "count": len(rows)}


def _trackside_ap_plan_save(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository, TRACKSIDE_AP_PLAN_MODE
    from netconsole.services.rail_transit.ap_management_vlan_planning import (
        project_legacy_station_rows,
    )
    from netconsole.services.trackside_ap_plan_io import (
        bind_trackside_plan_station,
        normalize_trackside_plan_row,
        normalize_trackside_plan_rows,
    )

    rows = [
        dict(row)
        for row in params.get("rows") or []
        if isinstance(row, dict)
    ]
    if not rows and isinstance(params.get("draft"), dict):
        rows = project_legacy_station_rows(dict(params["draft"]))
    repository = AcRepository(
        Database(Path(str(params.get("db_path") or "")))
    )
    stations = _trackside_plan_station_rows(repository)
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
    _emit(
        progress,
        "trackside_ap_plan_save",
        0,
        max(row_count, 1),
        "正在保存逐站轨旁 AP 规划",
    )
    _check_cancel(should_cancel)
    repository.replace_trackside_ap_plan_rows(
        TRACKSIDE_AP_PLAN_MODE,
        normalized_rows,
    )
    _emit(
        progress,
        "trackside_ap_plan_save",
        max(row_count, 1),
        max(row_count, 1),
        "逐站轨旁 AP 规划保存完成",
    )
    return {"count": row_count}


def _trackside_plan_station_rows(
    repository: Any,
) -> list[dict[str, object]]:
    return [
        {
            "id": str(row.get("id") or ""),
            "name": str(row.get("station_name") or ""),
        }
        for row in repository.list_ap_extension_points()
        if str(row.get("belong_type") or "") == "__base_station__"
    ]


def _vehicle_mr_mapping_import(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.vehicle_mr_online import VehicleMrOnlineStore

    _emit(progress, "vehicle_mr_mapping_import", 0, 1, "正在导入车载 MR 映射表")
    _check_cancel(should_cancel)
    site_name = str(params.get("site_name") or "")
    rows = _read_named_table_file(
        Path(str(params.get("path") or "")),
        expected_module="rail.vehicle_mr_mapping",
        required_headers=("车次", "TC1", "TC2"),
    )
    store = VehicleMrOnlineStore(_path_resolver_from_params(params), site_name)
    count = store.import_mapping_rows(rows)
    mappings = store.list_mappings()
    _emit(progress, "vehicle_mr_mapping_import", 1, 1, "车载 MR 映射表导入完成")
    return {"count": count, "mappings": [asdict(mapping) for mapping in mappings]}


def _vehicle_mr_mapping_load(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.vehicle_mr_online import VehicleMrOnlineStore

    _emit(progress, "vehicle_mr_mapping_load", 0, 1, "正在读取车载 MR 映射表")
    _check_cancel(should_cancel)
    store = VehicleMrOnlineStore(_path_resolver_from_params(params), str(params.get("site_name") or ""))
    mappings = store.list_mappings()
    result = {"mappings": [asdict(mapping) for mapping in mappings], "count": len(mappings)}
    try:
        from netconsole.services.mr_mesh_identity_shadow import MrMeshIdentityShadowService

        service = MrMeshIdentityShadowService()
        candidates = _mr_mesh_shadow_candidates(params, str(params.get("site_name") or ""), service)
        result["identity_shadow"] = service.shadow_vehicle_mr_mapping_result(result, candidates).to_payload()
    except Exception as exc:
        from netconsole.services.mr_mesh_identity_shadow import unavailable_mr_mesh_identity_shadow

        shadow_total = sum(
            bool(str(mapping.tc1_peer_name or "").strip()) + bool(str(mapping.tc2_peer_name or "").strip())
            for mapping in mappings
        )
        result["identity_shadow"] = unavailable_mr_mesh_identity_shadow(shadow_total, exc)
    _emit(progress, "vehicle_mr_mapping_load", 1, 1, "车载 MR 映射表读取完成")
    return result


def _vehicle_mr_mapping_save(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.vehicle_mr_online import VehicleMrOnlineStore, VehicleMrTrainMapping

    rows = [VehicleMrTrainMapping(**dict(row)) for row in params.get("mappings") or [] if isinstance(row, dict)]
    _emit(progress, "vehicle_mr_mapping_save", 0, max(len(rows), 1), "正在保存车载 MR 映射表")
    _check_cancel(should_cancel)
    store = VehicleMrOnlineStore(_path_resolver_from_params(params), str(params.get("site_name") or ""))
    store.save_mappings(rows)
    mappings = store.list_mappings()
    _emit(progress, "vehicle_mr_mapping_save", max(len(rows), 1), max(len(rows), 1), "车载 MR 映射表保存完成")
    return {"mappings": [asdict(mapping) for mapping in mappings], "count": len(mappings)}


def _vehicle_mr_online_refresh_all(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.models.device import Device
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.device_scope import filter_current_debug_devices
    from netconsole.services.vehicle_mr_online import (
        build_mapping_lookup,
        build_mapping_trains,
        build_registered_trains,
        load_group_names,
        load_trackside_ap_lookup,
        VehicleMrOnlineStore,
    )

    _emit(progress, "vehicle_mr_online_refresh_all", 0, 5, "正在读取设备和映射")
    _check_cancel(should_cancel)
    site_name = str(params.get("site_name") or "")
    repository = DeviceRepository(Database(Path(str(params.get("db_path") or ""))))
    paths = _path_resolver_from_params(params)
    store = VehicleMrOnlineStore(paths, site_name)
    devices = filter_current_debug_devices(repository.list())
    group_names = load_group_names(repository, site_name)
    device_trains = build_registered_trains(devices, group_names)
    mappings = store.list_mappings()
    mapping_trains = build_mapping_trains(mappings)
    mapping_lookup = build_mapping_lookup(mappings)
    registered_trains = {**device_trains, **mapping_trains}
    _emit(progress, "vehicle_mr_online_refresh_all", 2, 5, "正在整理当前列车状态")
    _check_cancel(should_cancel)
    store.cleanup_history(30)
    store.merge_duplicate_current_states_by_train_no(registered_trains)
    store.cleanup_history(30)
    persisted = store.load_current_states()
    merged = {**registered_trains, **persisted}
    for train_id, train in registered_trains.items():
        if train_id in persisted:
            persisted[train_id].is_registered = True
            persisted[train_id].online_policy = train.online_policy
            persisted[train_id].expected_end = train.expected_end
            persisted[train_id].direction = train.direction
            merged[train_id] = persisted[train_id]
    _emit(progress, "vehicle_mr_online_refresh_all", 4, 5, "正在读取轨旁 AP 映射")
    _check_cancel(should_cancel)
    ap_lookup = _jsonable_vehicle_ap_lookup(load_trackside_ap_lookup(repository))
    _emit(progress, "vehicle_mr_online_refresh_all", 5, 5, "车载 MR 在线状态刷新完成")
    return {
        "devices": [device.to_record() if isinstance(device, Device) else dict(device) for device in devices],
        "group_names": {str(key): value for key, value in group_names.items()},
        "registered_trains": {key: asdict(value) for key, value in registered_trains.items()},
        "current_trains": {key: asdict(value) for key, value in merged.items()},
        "ap_lookup": ap_lookup,
        "mapping_lookup": {key: asdict(value) for key, value in mapping_lookup.items()},
    }


def _vehicle_mr_ap_mapping_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.vehicle_mr_online import VehicleMrOnlineStore, load_trackside_ap_lookup

    _emit(progress, "vehicle_mr_ap_mapping_refresh", 0, 2, "正在读取轨旁 AP 映射")
    _check_cancel(should_cancel)
    repository = DeviceRepository(Database(Path(str(params.get("db_path") or ""))))
    site_name = str(params.get("site_name") or "")
    store = VehicleMrOnlineStore(_path_resolver_from_params(params), site_name)
    ap_lookup = load_trackside_ap_lookup(repository)
    _emit(progress, "vehicle_mr_ap_mapping_refresh", 1, 2, "正在回填历史车站")
    _check_cancel(should_cancel)
    backfilled = store.backfill_event_stations(ap_lookup)
    train_id = str(params.get("train_id") or "")
    events = store.list_events(train_id, int(params.get("limit") or 200)) if train_id else []
    _emit(progress, "vehicle_mr_ap_mapping_refresh", 2, 2, "AP 映射刷新完成")
    return {
        "ap_lookup": _jsonable_vehicle_ap_lookup(ap_lookup),
        "backfilled": backfilled,
        "train_id": train_id,
        "events": events,
    }


def _vehicle_mr_event_page(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.vehicle_mr_online import VehicleMrOnlineStore

    _emit(progress, "vehicle_mr_event_page", 0, 1, "正在读取车载 MR 历史经过")
    _check_cancel(should_cancel)
    train_id = str(params.get("train_id") or "")
    limit = int(params.get("limit") or 200)
    store = VehicleMrOnlineStore(_path_resolver_from_params(params), str(params.get("site_name") or ""))
    rows = store.list_events(train_id, limit)
    _emit(progress, "vehicle_mr_event_page", 1, 1, "车载 MR 历史经过读取完成")
    return {"train_id": train_id, "rows": rows, "limit": limit}


def _vehicle_mr_history_query(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.vehicle_mr_online import VehicleMrOnlineStore

    _emit(progress, "vehicle_mr_history_query", 0, 1, "正在查询车载 MR 历史")
    _check_cancel(should_cancel)
    store = VehicleMrOnlineStore(_path_resolver_from_params(params), str(params.get("site_name") or ""))
    rows = store.query_events(
        str(params.get("train_id") or ""),
        str(params.get("start_time") or ""),
        str(params.get("end_time") or ""),
        car_end_label=str(params.get("car_end_label") or ""),
        status=str(params.get("status") or ""),
        station=str(params.get("station") or ""),
        ap_name=str(params.get("ap_name") or ""),
        limit=int(params.get("limit") or 1000),
    )
    _emit(progress, "vehicle_mr_history_query", 1, 1, "车载 MR 历史查询完成")
    return {"rows": rows, "limit": int(params.get("limit") or 1000)}


def _jsonable_vehicle_ap_lookup(ap_lookup: object) -> dict[str, object]:
    list_entities = getattr(ap_lookup, "list_entities", None)
    if callable(list_entities):
        return {"identity_entities": [dict(row) for row in list_entities()]}
    if not isinstance(ap_lookup, dict):
        return {}
    result: dict[str, object] = {}
    for key, value in ap_lookup.items():
        if isinstance(value, list):
            result[key] = [asdict(item) if hasattr(item, "__dataclass_fields__") else item for item in value]
        elif hasattr(value, "__dataclass_fields__"):
            result[key] = asdict(value)
        else:
            result[key] = value
    return result


def _fit_ap_metadata_import(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.services.fit_ap_import_export import FitApImportExportService

    _emit(progress, "fit_ap_metadata_import", 0, 1, "正在导入 FIT-AP 元数据")
    _check_cancel(should_cancel)
    service = FitApImportExportService(AcRepository(Database(Path(str(params.get("db_path") or "")))))
    result = service.import_metadata_file(Path(str(params.get("path") or "")))
    _emit(progress, "fit_ap_metadata_import", 1, 1, "FIT-AP 元数据导入完成")
    return {"updated": result.updated, "skipped": result.skipped, "errors": list(result.errors)}


def _fit_ap_extension_preview(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.services.fit_ap_import_export import FitApImportExportService

    _emit(progress, "fit_ap_extension_preview", 0, 1, "正在解析 AP 扩展信息预览")
    _check_cancel(should_cancel)
    service = FitApImportExportService(AcRepository(Database(Path(str(params.get("db_path") or "")))))
    preview = service.preview_ap_extension_import(Path(str(params.get("path") or "")), str(params.get("import_mode") or "standard_template"))
    _emit(progress, "fit_ap_extension_preview", 1, 1, "AP 扩展信息预览完成")
    return {
        "file_name": preview.file_name,
        "template_type": preview.template_type,
        "confidence_score": preview.confidence_score,
        "sheet_count": len(preview.sheets),
        "summary": dict(preview.summary),
        "low_confidence": bool(preview.low_confidence),
    }


def _fit_ap_extension_commit(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.services.fit_ap_import_export import FitApImportExportService

    _emit(progress, "fit_ap_extension_commit", 0, 2, "正在解析 AP 扩展信息")
    _check_cancel(should_cancel)
    service = FitApImportExportService(AcRepository(Database(Path(str(params.get("db_path") or "")))))
    preview = service.preview_ap_extension_import(Path(str(params.get("path") or "")), str(params.get("import_mode") or "standard_template"))
    _emit(progress, "fit_ap_extension_commit", 1, 2, "正在写入 AP 扩展信息")
    _check_cancel(should_cancel)
    stats = service.commit_ap_extension_import(preview, duplicate_strategy=str(params.get("duplicate_strategy") or "update_by_priority"))
    _emit(progress, "fit_ap_extension_commit", 2, 2, "AP 扩展信息导入完成")
    return dict(stats)


def _ac_overview_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.ac.ac_models import is_ac_device_type
    from netconsole.services.ap_online_overview import ApOnlineOverviewService
    from netconsole.services.offline_ap_ledger import build_current_ap_history_indexes, build_device_lookup_by_name, build_offline_ap_ledger
    from netconsole.services.device_scope import filter_current_debug_devices
    from netconsole.services.device_scope import require_current_debug_device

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
    devices = filter_current_debug_devices(DeviceRepository(database).list())
    stats, ledger = build_offline_ap_ledger(
        fit_ap_resources=resources,
        latest_lldp_by_ap=latest_lldp,
        device_lookup_by_name=build_device_lookup_by_name(devices),
    )
    _emit(progress, "ac_overview_refresh", 4, 4, "AC 在线概览刷新完成")
    return {
        "overview_rows": overview_rows,
        "offline_ap_stats": stats,
        "offline_ap_ledger_rows": ledger,
        "uses_trackside_plan": uses_trackside_plan,
    }


def _ac_fit_ap_resources_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.ac.ac_models import is_ac_device_type
    from netconsole.services.device_scope import filter_current_debug_devices, require_current_debug_device

    _emit(progress, "ac_fit_ap_resources_refresh", 0, 1, "正在读取 FIT-AP 资源")
    _check_cancel(should_cancel)
    ac_uuid = str(params.get("ac_uuid") or "").strip()
    database = Database(Path(str(params.get("db_path") or "")))
    device_repository = DeviceRepository(database)
    current_ac_ids = {
        str(device.device_uuid or "")
        for device in filter_current_debug_devices(device_repository.list())
        if is_ac_device_type(device.device_type, vendor=device.device_vendor) and device.device_uuid
    }
    if ac_uuid:
        target = device_repository.get_by_uuid(ac_uuid)
        if target is None or not is_ac_device_type(
            target.device_type,
            vendor=target.device_vendor,
        ):
            raise ValueError("目标 AC 在当前局点不存在")
        require_current_debug_device(target)
    repository = AcRepository(database)
    resources = repository.list_fit_ap_resources_with_metadata(ac_uuid)
    if not ac_uuid:
        resources = [
            row
            for row in resources
            if str(row.get("ac_device_uuid") or "") in current_ac_ids
        ]
    result = {
        "ac_uuid": ac_uuid,
        "summary": repository.get_ac_ap_summary(ac_uuid) if ac_uuid else None,
        "resources": resources,
    }
    _emit(progress, "ac_fit_ap_resources_refresh", 1, 1, "FIT-AP 资源刷新完成")
    return result


def _ac_fit_ap_optical_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.core.sources.switch_source import build_switch_data_lookup, compute_switch_status
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.repositories.device_fact_repository import DeviceFactRepository
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.ac.ac_models import is_ac_device_type
    from netconsole.services.offline_ap_ledger import OFFLINE_AP_STATUS_TEXT, is_fit_ap_offline
    from netconsole.services.device_scope import filter_current_debug_devices
    from netconsole.services.device_scope import require_current_debug_device
    from netconsole.services.ap_identity.normalizers import normalize_mac
    from netconsole.utils.interface_sort import interface_sort_key

    _emit(progress, "ac_fit_ap_optical_refresh", 0, 3, "正在读取 FIT-AP 资源和光衰")
    _check_cancel(should_cancel)
    ac_uuid = str(params.get("ac_uuid") or "").strip()
    database = Database(Path(str(params.get("db_path") or "")))
    ac_device = DeviceRepository(database).get_by_uuid(ac_uuid)
    if ac_device is None or not is_ac_device_type(
        ac_device.device_type,
        vendor=ac_device.device_vendor,
    ):
        raise ValueError("目标 AC 在当前局点不存在")
    require_current_debug_device(ac_device)
    ac_repository = AcRepository(database)
    resources = ac_repository.list_fit_ap_resources_with_metadata(ac_uuid)
    optical_rows = ac_repository.list_fit_ap_optical(ac_uuid)
    _emit(progress, "ac_fit_ap_optical_refresh", 1, 3, "正在读取交换机光模块状态")
    _check_cancel(should_cancel)
    devices = filter_current_debug_devices(DeviceRepository(database).list())
    fact_repository = DeviceFactRepository(database)
    optical_by_device = {
        str(device.device_uuid or ""): fact_repository.list_optical_modules(str(device.device_uuid or ""))
        for device in devices
    }
    lookup = build_switch_data_lookup(devices, optical_by_device)
    resources_by_uuid = {str(row.get("ap_uuid") or ""): row for row in resources if row.get("ap_uuid")}
    resources_by_mac = {normalize_mac(row.get("ap_mac")): row for row in resources if normalize_mac(row.get("ap_mac"))}
    enriched: list[dict[str, object | None]] = []
    for row in optical_rows:
        _check_cancel(should_cancel)
        resource = resources_by_uuid.get(str(row.get("ap_uuid") or "")) or resources_by_mac.get(normalize_mac(row.get("ap_mac")), {})
        neighbor_name = row.get("neighbor_device_name")
        lowered = str(neighbor_name or "").casefold()
        if any(token.casefold() in lowered for token in ("Nearest", "Chassis ID", "Default", "customer bridge", "nontpmr")):
            neighbor_name = None
        switch_status = compute_switch_status(device_name=neighbor_name, interface_name=row.get("neighbor_interface"), lookup=lookup)
        is_offline = is_fit_ap_offline(resource) or bool(row.get("is_ap_offline"))
        enriched.append(
            {
                **row,
                "ap_mac": row.get("ap_mac") or resource.get("ap_mac"),
                "site": row.get("site") or resource.get("site_name") or resource.get("site") or "未归属",
                "neighbor_device_name": neighbor_name,
                "switch_optical_status": switch_status,
                "is_ap_offline": is_offline,
                "optical_alarm_status": OFFLINE_AP_STATUS_TEXT if is_offline else row.get("optical_alarm_status"),
                "ap_optical_status": "offline" if is_offline else row.get("ap_optical_status"),
                "data_source": "historical" if is_offline else row.get("data_source"),
            }
        )
    enriched.sort(
        key=lambda row: (
            1 if str(row.get("neighbor_device_name") or "").strip() in {"", "-"} else 0,
            str(row.get("neighbor_device_name") or "").casefold(),
            interface_sort_key(row.get("neighbor_interface")),
            str(row.get("ap_name") or ""),
        )
    )
    _emit(progress, "ac_fit_ap_optical_refresh", 3, 3, "FIT-AP 光衰刷新完成")
    return {
        "ac_uuid": ac_uuid,
        "summary": ac_repository.get_ac_ap_summary(ac_uuid),
        "resources": resources,
        "optical_rows": enriched,
    }


def _ac_ap_extensions_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository

    _emit(progress, "ac_ap_extensions_refresh", 0, 1, "正在读取 AP 扩展信息")
    _check_cancel(should_cancel)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    rows = repository.list_ap_extension_points(search=str(params.get("search") or ""))
    _emit(progress, "ac_ap_extensions_refresh", 1, 1, "AP 扩展信息刷新完成")
    return {"rows": rows}


def _omnipeek_name_table_preview(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.models.omnipeek_name_table import SOURCE_DEVICE_MANAGEMENT
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.repositories.device_group_repository import DeviceGroupRepository
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.models.omnipeek_name_table import OmniPeekExportConfig
    from netconsole.services.omnipeek_name_table_service import (
        OmniPeekNameTableService,
        build_omnipeek_entries,
        build_omnipeek_preview_rows,
    )
    from netconsole.services.device_scope import filter_current_debug_devices

    _emit(progress, "omnipeek_name_table_preview", 0, 3, "正在后台收集 OmniPeek 名称数据")
    _check_cancel(should_cancel)
    database = Database(Path(str(params.get("db_path") or "")))
    site_name = str(params.get("site_name") or "")
    device_repository = DeviceRepository(database)
    ac_repository = AcRepository(database)
    filters = dict(params.get("device_filters") or {})
    allowed_filters = {key: filters.get(key) for key in ("search", "vendor", "device_type", "group_filter") if filters.get(key) is not None}
    devices = filter_current_debug_devices(device_repository.list(**allowed_filters))
    selected_device_uuids = {str(value) for value in params.get("selected_device_uuids") or [] if str(value)}
    if selected_device_uuids:
        devices = [device for device in devices if str(device.device_uuid or "") in selected_device_uuids]
    groups = DeviceGroupRepository(database, site_name).list() if site_name else []
    group_names = {int(group.id): group.name for group in groups if group.id is not None}
    service = OmniPeekNameTableService(ac_repository, device_repository)
    selected_fit_ap_ids = [str(value) for value in params.get("selected_fit_ap_ids") or [] if str(value)]
    items = service.collect_items(
        include_ac_fit_ap=bool(params.get("include_ac_fit_ap", True)),
        include_ap_extensions=bool(params.get("include_ap_extensions", True)),
        include_device_mr=bool(params.get("include_device_mr", True)),
        ac_device_uuid=str(params.get("ac_uuid") or "") or None,
        devices=devices,
        group_names=group_names,
        selected_fit_ap_ids=selected_fit_ap_ids,
        scope_extensions_to_fit_ap=bool(params.get("scope_extensions_to_fit_ap", False)),
    )
    _emit(progress, "omnipeek_name_table_preview", 2, 3, "正在整理预览和异常统计")
    _check_cancel(should_cancel)
    source_counts = service.source_counts(
        ac_device_uuid=str(params.get("ac_uuid") or "") or None,
        devices=devices,
        selected_fit_ap_ids=selected_fit_ap_ids,
        scope_extensions_to_fit_ap=bool(params.get("scope_extensions_to_fit_ap", False)),
    )
    source_counts[SOURCE_DEVICE_MANAGEMENT] = sum(1 for item in items if SOURCE_DEVICE_MANAGEMENT in (item.sources or [item.source]))
    export_config = OmniPeekExportConfig(
        line_name=str(params.get("line_name") or "线路"),
        output_path=Path("preview.nam"),
        include_ac_fit_ap=bool(params.get("include_ac_fit_ap", True)),
        include_ap_extensions=bool(params.get("include_ap_extensions", True)),
        include_device_mr=bool(params.get("include_device_mr", True)),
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


def _ac_overview_history_snapshot(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository

    payload = _ac_overview_refresh(params, progress, should_cancel)
    _emit(progress, "ac_overview_history_snapshot", 0, 1, "正在保存 AP 在线概览历史")
    _check_cancel(should_cancel)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    count = repository.save_station_online_summary_history([dict(row) for row in payload.get("overview_rows") or [] if isinstance(row, dict)])
    _emit(progress, "ac_overview_history_snapshot", 1, 1, "AP 在线概览历史保存完成")
    return {"count": count}


def _ac_station_online_history_page(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from math import ceil

    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository

    _emit(progress, "ac_station_online_history_page", 0, 1, "正在查询 AP 在线历史")
    _check_cancel(should_cancel)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    site_name = str(params.get("site_name") or "").strip() or None
    page_size = max(1, min(int(params.get("page_size") or 200), 1000))
    total = repository.count_station_online_summary_history(site_name)
    total_pages = max(ceil(total / page_size), 1)
    current_page = min(max(int(params.get("page") or 1), 1), total_pages)
    rows = repository.list_station_online_summary_history(site_name, page_size, (current_page - 1) * page_size)
    _emit(progress, "ac_station_online_history_page", 1, 1, "AP 在线历史查询完成")
    return {
        "rows": rows,
        "total_items": total,
        "total_pages": total_pages,
        "current_page": current_page,
        "page_size": page_size,
    }


def _ac_ap_history_page(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from math import ceil

    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository

    _emit(progress, "ac_ap_history_page", 0, 1, "正在查询 FIT-AP 历史")
    _check_cancel(should_cancel)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    history_kind = str(params.get("history_kind") or "")
    ap_uuid = str(params.get("ap_uuid") or "")
    page_size = max(1, min(int(params.get("page_size") or 200), 1000))
    total = repository.count_fit_ap_history(history_kind, ap_uuid)
    total_pages = max(ceil(total / page_size), 1)
    current_page = min(max(int(params.get("page") or 1), 1), total_pages)
    rows = repository.list_fit_ap_history_page(
        history_kind,
        ap_uuid,
        limit=page_size,
        offset=(current_page - 1) * page_size,
    )
    _emit(progress, "ac_ap_history_page", 1, 1, "FIT-AP 历史查询完成")
    return {
        "rows": rows,
        "total_items": total,
        "total_pages": total_pages,
        "current_page": current_page,
        "page_size": page_size,
    }


def _ac_trackside_business_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.core.sources.switch_source import build_switch_data_lookup
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.repositories.device_fact_repository import DeviceFactRepository
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.offline_ap_ledger import build_current_ap_history_indexes, build_device_lookup_by_name, build_offline_ap_ledger
    from netconsole.services.trackside_ap_business import build_trackside_ap_business_rows, filter_station_switch_devices
    from netconsole.services.device_scope import filter_current_debug_devices
    from netconsole.services.rail_transit.effective_trackside_ap_scope import resolve_effective_trackside_ap_scope_from_database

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
        batch = [str(device.device_uuid) for device in devices[offset:offset + 32] if device.device_uuid]
        interfaces_by_device.update(fact_repository.list_device_interfaces_for_uuids(batch))
        optical_by_device.update(fact_repository.list_optical_modules_for_uuids(batch))
        lldp_by_device.update(fact_repository.list_lldp_neighbors_for_uuids(batch))
        completed = min(offset + 32, len(devices))
        _emit(progress, "ac_trackside_business_refresh", completed, len(devices), f"正在读取设备事实 {completed}/{len(devices)}")
    latest_switch_collect_runs = {
        str(row.get("device_uuid") or ""): str(row.get("collect_run_uuid") or "")
        for row in fact_repository.list_device_facts()
        if row.get("device_uuid") and row.get("collect_run_uuid")
    }
    collect_runs = fact_repository.get_collect_runs(
        list(latest_switch_collect_runs.values())
    )
    latest_switch_collection_attempts = {
        device_uuid: collect_runs[collect_run_uuid]
        for device_uuid, collect_run_uuid in latest_switch_collect_runs.items()
        if collect_run_uuid in collect_runs
    }
    lookup = build_switch_data_lookup(devices, optical_by_device)
    _emit(progress, "ac_trackside_business_refresh", 3, 5, "正在读取 FIT-AP 和离线台账")
    resources = ac_repository.list_fit_ap_resources_with_metadata(ac_uuid) if ac_uuid else ac_repository.list_all_fit_ap_resources_with_metadata()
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
        from netconsole.services.rail_transit.trackside_ap_identity_shadow import TracksideApIdentityShadowService

        identity_shadow = TracksideApIdentityShadowService().shadow_rows(rows, all_resources).to_payload()
    except Exception as exc:
        from netconsole.services.rail_transit.trackside_ap_identity_shadow import unavailable_trackside_identity_shadow

        identity_shadow = unavailable_trackside_identity_shadow(len(rows), exc)
    _emit(progress, "ac_trackside_business_refresh", 5, 5, "轨旁 AP 业务刷新完成")
    return {"rows": rows, "identity_shadow": identity_shadow}


def _config_compare_latest_running_between_devices(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.repositories.config_snapshot_repository import ConfigSnapshotRepository
    from netconsole.services.config_lifecycle_service import ConfigLifecycleService, compare_named_config_text, structure_diff

    _emit(progress, "config_compare", 0, 1, "正在比较两台设备最新 running 配置")
    _check_cancel(should_cancel)
    database = _site_database_from_params(params)
    repository = ConfigSnapshotRepository(database)
    service = ConfigLifecycleService(str(params.get("site_name") or ""), database, _path_resolver_from_params(params), repository)
    device_a = _device_by_uuid(database, str(params.get("device_uuid_a") or ""))
    device_b = _device_by_uuid(database, str(params.get("device_uuid_b") or ""))
    running_a = service.list_device_snapshots(device_a, "running")
    running_b = service.list_device_snapshots(device_b, "running")
    if not running_a or not running_b:
        raise ValueError("两台设备都需要先采集 running 配置。")
    text_a = service.snapshot_text(running_a[0])
    text_b = service.snapshot_text(running_b[0])
    name_a = str(device_a.name or device_a.system_name or device_a.device_uuid or "device_a")
    name_b = str(device_b.name or device_b.system_name or device_b.device_uuid or "device_b")
    diff = compare_named_config_text(text_a, text_b, name_a, name_b)
    diff_file = _write_background_text_artifact(params, "config_diff", "two_devices_diff", diff.raw_diff)
    _emit(progress, "config_compare", 1, 1, "配置比较完成")
    return {
        "kind": "two_devices",
        "left_label": name_a,
        "right_label": name_b,
        "left_text": text_a,
        "right_text": text_b,
        "raw_diff": diff.raw_diff,
        "diff_file": str(diff_file),
        "structure_diff": structure_diff(text_a, text_b),
    }


def _config_compare_latest_snapshots(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.repositories.config_snapshot_repository import ConfigSnapshotRepository
    from netconsole.services.config_lifecycle_service import ConfigLifecycleService

    _emit(progress, "config_compare", 0, 1, "正在比较最新 running/saved 配置")
    _check_cancel(should_cancel)
    database = _site_database_from_params(params)
    repository = ConfigSnapshotRepository(database)
    service = ConfigLifecycleService(str(params.get("site_name") or ""), database, _path_resolver_from_params(params), repository)
    device = _device_by_uuid(database, str(params.get("device_uuid") or ""))
    running = service.list_device_snapshots(device, "running")
    saved = service.list_device_snapshots(device, "saved")
    if not running or not saved:
        raise ValueError("需要先采集 running 和 saved 配置。")
    result = _compare_snapshot_texts(service, running[0], saved[0])
    result["kind"] = "latest_snapshots"
    result["diff_file"] = str(_write_background_text_artifact(params, "config_diff", "latest_snapshots_diff", str(result.get("raw_diff") or "")))
    _emit(progress, "config_compare", 1, 1, "配置比较完成")
    return result


def _config_compare_snapshot_pair(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.repositories.config_snapshot_repository import ConfigSnapshotRepository
    from netconsole.services.config_lifecycle_service import ConfigLifecycleService

    _emit(progress, "config_compare", 0, 1, "正在比较配置快照")
    _check_cancel(should_cancel)
    database = _site_database_from_params(params)
    repository = ConfigSnapshotRepository(database)
    service = ConfigLifecycleService(str(params.get("site_name") or ""), database, _path_resolver_from_params(params), repository)
    left = repository.get(int(params.get("left_snapshot_id") or 0))
    right = repository.get(int(params.get("right_snapshot_id") or 0))
    result = _compare_snapshot_texts(service, left, right)
    result["kind"] = "snapshot_pair"
    result["diff_file"] = str(_write_background_text_artifact(params, "config_diff", "snapshot_pair_diff", str(result.get("raw_diff") or "")))
    _emit(progress, "config_compare", 1, 1, "配置比较完成")
    return result


def _config_snapshot_service(params: dict[str, Any]) -> tuple[Any, Any]:
    from netconsole.repositories.config_snapshot_repository import ConfigSnapshotRepository
    from netconsole.services.config_lifecycle_service import ConfigLifecycleService

    database = _site_database_from_params(params)
    repository = ConfigSnapshotRepository(database)
    service = ConfigLifecycleService(str(params.get("site_name") or ""), database, _path_resolver_from_params(params), repository)
    return repository, service


def _limited_snapshot_text(
    text: str,
    max_chars: int,
    *,
    max_json_bytes: int = _CONTENT_TEXT_BUDGET_BYTES,
) -> tuple[str, bool, int]:
    return _limited_terminal_text(
        text,
        max_chars,
        max_json_bytes=max_json_bytes,
    )


def _config_snapshot_load_content(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    _emit(progress, "config_snapshot_load_content", 0, 1, "正在后台读取配置快照")
    _check_cancel(should_cancel)
    repository, service = _config_snapshot_service(params)
    snapshot = repository.get(int(params.get("snapshot_id") or 0))
    full_text = service.snapshot_text(snapshot)
    text, truncated, original_length = _limited_snapshot_text(
        full_text,
        int(params.get("max_chars") or 2_000_000),
    )
    _emit(progress, "config_snapshot_load_content", 1, 1, "配置快照读取完成")
    result = {
        "snapshot_id": snapshot.id,
        "snapshot_type": snapshot.type,
        "text": text,
        "truncated": truncated,
        "original_length": original_length,
    }
    if snapshot.type == "diff":
        result["diff_file"] = str(
            _write_background_text_artifact(
                params,
                "config_diff",
                "snapshot_diff",
                full_text,
            )
        )
    return result


def _config_snapshot_copy(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    repository, service = _config_snapshot_service(params)
    entries = [entry for entry in params.get("entries") or [] if isinstance(entry, dict)]
    total = max(len(entries), 1)
    copied: list[str] = []
    for index, entry in enumerate(entries, start=1):
        _check_cancel(should_cancel)
        snapshot = repository.get(int(entry.get("snapshot_id") or 0))
        target = Path(str(entry.get("target_path") or ""))
        _emit(progress, "config_snapshot_copy", index - 1, total, f"正在复制配置快照 {index}/{len(entries)}")
        service.copy_snapshot(snapshot, target)
        copied.append(str(target))
    _emit(progress, "config_snapshot_copy", total, total, "配置快照复制完成")
    return {"copied_paths": copied}


def _config_snapshot_pair_load_content(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    _emit(progress, "config_snapshot_pair_load_content", 0, 2, "正在后台读取配置快照")
    _check_cancel(should_cancel)
    repository, service = _config_snapshot_service(params)
    snapshot_ids = [int(value) for value in params.get("snapshot_ids") or [] if int(value or 0) > 0]
    snapshots = [repository.get(snapshot_id) for snapshot_id in snapshot_ids]
    max_chars = int(params.get("max_chars") or 2_000_000)
    rows: list[dict[str, Any]] = []
    for snapshot in snapshots:
        text, truncated, original_length = _limited_snapshot_text(
            service.snapshot_text(snapshot),
            max_chars,
            max_json_bytes=_PAIR_TEXT_BUDGET_BYTES,
        )
        rows.append(
            {
                "snapshot_id": snapshot.id,
                "snapshot_type": snapshot.type,
                "text": text,
                "truncated": truncated,
                "original_length": original_length,
            }
        )
    full_raw_diff = str(params.get("raw_diff") or "")
    raw_diff, raw_diff_truncated, raw_diff_original_length = _limited_terminal_text(
        full_raw_diff,
        len(full_raw_diff),
        max_json_bytes=_PAIR_DIFF_BUDGET_BYTES,
    )
    result: dict[str, Any] = {
        "snapshots": rows,
        "raw_diff": raw_diff,
        "raw_diff_truncated": raw_diff_truncated,
        "raw_diff_original_length": raw_diff_original_length,
    }
    if full_raw_diff:
        result["diff_file"] = str(
            _write_background_text_artifact(
                params,
                "config_diff",
                "snapshot_pair_content_diff",
                full_raw_diff,
            )
        )
    _emit(progress, "config_snapshot_pair_load_content", 2, 2, "配置快照读取完成")
    return result


def _config_snapshot_delete_many(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    repository, service = _config_snapshot_service(params)
    snapshot_ids = [int(value) for value in params.get("snapshot_ids") or [] if int(value or 0) > 0]
    total = len(snapshot_ids)
    deleted = 0
    failed_items: list[dict[str, object]] = []
    for index, snapshot_id in enumerate(snapshot_ids, start=1):
        _check_cancel(should_cancel)
        _emit(progress, "config_snapshot_delete_many", index - 1, max(total, 1), f"正在删除配置快照 {index}/{total}")
        try:
            service.delete_snapshot(repository.get(snapshot_id))
            deleted += 1
        except Exception as exc:
            failed_items.append({"snapshot_id": snapshot_id, "error": str(exc)})
    _emit(progress, "config_snapshot_delete_many", max(total, 1), max(total, 1), "配置快照删除完成")
    return {
        "total": total,
        "deleted": deleted,
        "failed": len(failed_items),
        "failed_items": failed_items,
    }


def _compare_snapshot_texts(service: Any, left: Any, right: Any) -> dict[str, Any]:
    diff = service.compare_snapshots(left, right)
    return {
        "left_label": str(getattr(left, "type", "") or "left"),
        "right_label": str(getattr(right, "type", "") or "right"),
        "left_text": service.snapshot_text(left),
        "right_text": service.snapshot_text(right),
        "raw_diff": diff.raw_diff,
    }


def _device_by_uuid(database: Any, device_uuid: str):
    from netconsole.models.device import Device

    if not device_uuid:
        raise ValueError("缺少设备 UUID")
    with database.connect() as conn:
        row = conn.execute("SELECT * FROM devices WHERE device_uuid = ?", (device_uuid,)).fetchone()
    if row is None:
        raise KeyError(f"未找到设备：{device_uuid}")
    return Device.from_mapping(dict(row))


def _online_mr_parse(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.online_mr.parsed_database_upgrade import OnlineMrParsedDatabaseUpgradeService
    from netconsole.services.rail_transit.online_mr_diagnosis_parser import OnlineMrDiagnosisParser

    session_dir = Path(str(params.get("session_dir") or ""))
    upgrade = OnlineMrParsedDatabaseUpgradeService(session_dir)
    result = upgrade.rebuild(
        force=bool(params.get("force_reparse", True)),
        progress=progress,
        should_cancel=should_cancel,
    )
    parser = OnlineMrDiagnosisParser(session_dir)
    try:
        from netconsole.services.mr_mesh_identity_shadow import MrMeshIdentityShadowService

        service = MrMeshIdentityShadowService()
        site_name = str(getattr(parser.meta, "site", "") or "")
        candidates = _mr_mesh_shadow_candidates(params, site_name, service)
        rows = _online_mr_shadow_rows(parser.db_path)
        if int(result.get("mesh_samples") or 0) > 0 and not rows:
            raise RuntimeError("Online MR 已有主链路采样，但没有可用于 shadow 的只读 observation")
        result["identity_shadow"] = service.shadow_online_mr_parse_result(result, candidates, rows).to_payload()
    except Exception as exc:
        from netconsole.services.mr_mesh_identity_shadow import unavailable_mr_mesh_identity_shadow

        result["identity_shadow"] = unavailable_mr_mesh_identity_shadow(int(result.get("mesh_samples") or 0), exc)
    return result


def _mesh_log_import(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.models.mesh_log_models import MeshMrProfile
    from netconsole.services.mesh_import_service import MeshImportService

    site_name = str(params.get("site_name") or "")
    profile_data = dict(params.get("profile") or {})
    profile = MeshMrProfile(
        mr_id=str(profile_data.get("mr_id") or ""),
        display_name=str(profile_data.get("display_name") or ""),
        safe_folder_name=str(profile_data.get("safe_folder_name") or ""),
        relative_folder_path=str(profile_data.get("relative_folder_path") or ""),
        linked_device_id=int(profile_data["linked_device_id"]) if profile_data.get("linked_device_id") is not None else None,
        notes=str(profile_data.get("notes") or ""),
    )
    files = [Path(str(path)) for path in params.get("files") or []]

    def emit_mesh_progress(file_index: int, total_files: int, lines: int, parsed: int, skipped: int) -> None:
        _emit(progress, f"mesh_log_import:{int(lines)}:{int(parsed)}:{int(skipped)}", int(file_index), int(total_files), "正在导入 MESH 日志")

    paths = _path_resolver_from_params(params)
    result = MeshImportService(site_name, paths).import_files(
        profile,
        files,
        should_cancel=should_cancel,
        progress=emit_mesh_progress,
    )
    payload = {
        "imported_count": result.imported_count,
        "duplicate_count": result.duplicate_count,
        "parsed_record_count": result.parsed_record_count,
        "issue_count": len(result.issues),
        "file_count": len(result.files),
    }
    try:
        from netconsole.services.mr_mesh_identity_shadow import MrMeshIdentityShadowService

        service = MrMeshIdentityShadowService()
        candidates = _mr_mesh_shadow_candidates(params, site_name, service)
        rows = _offline_mesh_shadow_rows(site_name, paths, profile)
        if result.parsed_record_count > 0 and not rows:
            raise RuntimeError("离线 MESH 已有解析记录，但没有可用于 shadow 的旧 mapping observation")
        payload["identity_shadow"] = service.shadow_mesh_import_result(payload, candidates, rows).to_payload()
    except Exception as exc:
        from netconsole.services.mr_mesh_identity_shadow import unavailable_mr_mesh_identity_shadow

        payload["identity_shadow"] = unavailable_mr_mesh_identity_shadow(result.parsed_record_count, exc)
    return payload


def _mr_mesh_shadow_candidates(params: dict[str, Any], site_name: str, service) -> tuple:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository

    if not site_name:
        raise ValueError("缺少局点，无法构建 MR/Mesh identity shadow 候选")
    paths = _path_resolver_from_params(params)
    db_path = Path(paths.site_db_path(site_name))
    if not db_path.is_file():
        raise FileNotFoundError(f"局点数据库不存在：{db_path}")
    repository = AcRepository(Database(db_path))
    candidates = service.build_candidates(
        repository.list_all_fit_ap_resources_with_metadata(),
        repository.list_ap_entities(),
        repository.list_ap_extension_points(),
    )
    if not candidates:
        raise RuntimeError("没有可用于 MR/Mesh identity shadow 的只读 AP 候选")
    return candidates


def _offline_mesh_shadow_rows(site_name: str, paths, profile) -> list[dict[str, object]]:
    from netconsole.services.mesh_storage_service import MeshStorageService

    repository = MeshStorageService(site_name, paths).mr_repository(profile)
    mappings = repository.export_rows("mesh_peer_mapping")
    cache = {
        str(row.get("peer_mac") or "").strip(): dict(row)
        for row in repository.export_rows("mesh_peer_resolve_cache")
        if str(row.get("peer_mac") or "").strip()
    }
    rows: list[dict[str, object]] = []
    for mapping in mappings:
        row = dict(mapping)
        peer_mac = str(row.get("peer_mac_normalized") or "").strip()
        resolved = cache.get(peer_mac) or {}
        row["peer_mac"] = peer_mac
        row["peer_radio_mac"] = resolved.get("peer_radio_mac") or ""
        row["peer_resolve_source"] = resolved.get("source") or row.get("match_rule") or ""
        row["source_ref"] = f"mesh-peer:{peer_mac}"
        rows.append(row)
    return rows


def _online_mr_shadow_rows(db_path: Path) -> list[dict[str, object]]:
    from netconsole.repositories.online_mr_diagnosis_repository import (
        OnlineMrDiagnosisRepository,
    )

    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"Online MR parsed DB 不存在：{path}")
    rows = OnlineMrDiagnosisRepository(path).load_identity_shadow_rows()
    result: list[dict[str, object]] = []
    for index, row in enumerate(rows, start=1):
        payload = dict(row)
        payload["interface_name"] = payload.get("mesh_interface") or ""
        payload["station"] = payload.get("belong_station") or ""
        payload["section"] = payload.get("belong_section") or ""
        payload["source_ref"] = f"online-mr:{payload.get('session_id') or '-'}:{index}"
        result.append(payload)
    return result


def _mesh_derived_rebuild(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.repositories.mesh_mr_repository import MeshMrRepository

    processed = 0

    def emit_rebuild_progress(value: int) -> None:
        nonlocal processed
        processed = int(value or 0)
        _emit(progress, "mesh_derived_rebuild", processed, 0, f"已重建 {processed} 条派生分析")

    MeshMrRepository(Path(str(params.get("db_path") or ""))).rebuild_derived_analysis(
        should_cancel=should_cancel,
        progress=emit_rebuild_progress,
    )
    return {"processed": processed}


def _online_mr_report_export(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.services.vehicle_mr_offline_excel_report import VehicleMrOfflineExcelReportExporter

    session_dir = Path(str(params.get("session_dir") or ""))
    output_path = Path(str(params.get("output_path") or ""))
    _emit(progress, "online_mr_report_prepare", 1, 3, "正在读取 parsed 数据")
    _check_cancel(should_cancel)
    result = VehicleMrOfflineExcelReportExporter().export(session_dir, output_path)
    _emit(progress, "online_mr_report_done", 3, 3, "离线分析报告导出完成")
    return {"path": str(result), "row_count": 1 if result.exists() else 0}


def _ac_devices_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.ac.ac_models import is_ac_device_type
    from netconsole.services.device_scope import filter_current_debug_devices

    devices = [
        device
        for device in filter_current_debug_devices(
            DeviceRepository(Database(Path(str(params.get("db_path") or "")))).list(vendor="H3C")
        )
        if is_ac_device_type(device.device_type, vendor=device.device_vendor)
    ]
    return {"devices": [device.to_record() for device in devices]}


def _ac_repository(params: dict[str, Any]):
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository

    return AcRepository(Database(Path(str(params.get("db_path") or ""))))


def _rebuild_ap_identity_index(params: dict[str, Any], reason: str) -> None:
    from netconsole.core.database import Database
    from netconsole.services.ap_identity import ApIdentityQueryService

    database = Database(Path(str(params.get("db_path") or "")))
    ApIdentityQueryService(database).rebuild_index(reason)


def _ac_fit_ap_delete_many(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.ac.ac_models import is_ac_device_type
    from netconsole.services.device_scope import require_current_debug_device

    database = Database(Path(str(params.get("db_path") or "")))
    device = DeviceRepository(database).get_by_uuid(str(params.get("ac_uuid") or "").strip())
    if device is None or not is_ac_device_type(
        device.device_type,
        vendor=device.device_vendor,
    ):
        raise ValueError("目标 AC 在当前局点不存在")
    require_current_debug_device(device)
    count = _ac_repository(params).delete_fit_aps(str(params.get("ac_uuid") or ""), [str(value) for value in params.get("names") or []])
    _rebuild_ap_identity_index(params, "ac_fit_ap_deleted")
    return {"count": count}


def _ac_ap_extension_save(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    row = _ac_repository(params).upsert_ap_extension_point(dict(params.get("row") or {}))
    _rebuild_ap_identity_index(params, "base_data_saved")
    return {"row": row}


def _ac_ap_extension_delete(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    count = _ac_repository(params).delete_ap_extension_points([int(value) for value in params.get("ids") or []])
    _rebuild_ap_identity_index(params, "base_data_deleted")
    return {"count": count}


def _ac_ap_extension_clear(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    count = _ac_repository(params).clear_ap_extension_points()
    _rebuild_ap_identity_index(params, "base_data_cleared")
    return {"count": count}


def _ac_station_overview_value_save(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    repository = _ac_repository(params)
    station = str(params.get("station") or "")
    kind = str(params.get("kind") or "")
    if kind == "remark":
        repository.upsert_station_ap_remark(station, str(params.get("value") or ""))
    elif kind == "capacity":
        repository.upsert_station_ap_capacity(station, int(params.get("value") or 0))
    else:
        raise ValueError("不支持的在线概览保存类型")
    return {"station": station, "kind": kind}


def _device_detail_load_all(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.core.sources.switch_source import build_switch_data_lookup
    from netconsole.models.device import Device
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.repositories.device_fact_repository import DeviceFactRepository
    from netconsole.services.trackside_ap_business import build_trackside_ap_business_rows
    from netconsole.services.rail_transit.effective_trackside_ap_scope import resolve_effective_trackside_ap_scope_from_database

    database = Database(Path(str(params.get("db_path") or "")))
    repository = DeviceFactRepository(database)
    device = Device.from_mapping(dict(params.get("device") or {}))
    device_uuid = str(device.device_uuid or "")
    fact = repository.get_device_fact(device_uuid)
    interfaces = repository.list_device_interfaces(device_uuid)
    optical_modules = repository.list_optical_modules(device_uuid)
    lldp = repository.list_lldp_neighbors(device_uuid)
    latest_attempt = (
        repository.get_collect_run(str(fact.get("collect_run_uuid") or ""))
        if fact and fact.get("collect_run_uuid")
        else None
    )
    _check_cancel(should_cancel)
    ac_repository = AcRepository(database)
    lookup = build_switch_data_lookup([device], {device_uuid: optical_modules})
    resources = ac_repository.list_all_fit_ap_resources_with_metadata()
    scope = resolve_effective_trackside_ap_scope_from_database(
        database,
        site_id=str(params.get("site_name") or ""),
        resource_rows=resources,
    )
    trackside = build_trackside_ap_business_rows(
        [device],
        {device_uuid: interfaces},
        {device_uuid: optical_modules},
        ac_repository.list_all_fit_ap_optical(),
        {device_uuid: lldp},
        resources,
        lookup,
        station_names=scope.station_names,
        latest_switch_collect_runs={
            device_uuid: str((fact or {}).get("collect_run_uuid") or "")
        },
        latest_switch_collection_attempts=(
            {device_uuid: latest_attempt} if latest_attempt else {}
        ),
    )
    return {"fact": fact, "interfaces": interfaces, "optical_modules": optical_modules, "lldp": lldp, "trackside": trackside}


def _fit_ap_detail_load(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.ac.ac_models import is_ac_device_type
    from netconsole.services.device_scope import require_current_debug_device

    repository = _ac_repository(params)
    ac_uuid = str(params.get("ac_uuid") or "")
    ac_device = DeviceRepository(Database(Path(str(params.get("db_path") or "")))).get_by_uuid(ac_uuid)
    if ac_device is None or not is_ac_device_type(
        ac_device.device_type,
        vendor=ac_device.device_vendor,
    ):
        raise ValueError("目标 AC 在当前局点不存在")
    require_current_debug_device(ac_device)
    ap_key = str(params.get("ap_key") or "")
    resource = repository.get_fit_ap_resource_by_uuid(ac_uuid, ap_key) or repository.get_fit_ap_resource(ac_uuid, ap_key) or {}
    ap_uuid = str(resource.get("ap_uuid") or ap_key)
    optical = repository.get_fit_ap_optical_by_uuid(ac_uuid, ap_uuid) or {}
    metadata = repository.get_fit_ap_metadata_by_uuid(ap_uuid) or {}
    summary = dict(optical)
    return {"resource": resource, "optical": optical, "metadata": metadata, "optical_summary": summary, "ap_uuid": ap_uuid}


def _fit_ap_metadata_save(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.repositories.rail_ap_engineering_repository import RailApEngineeringRepository

    metadata = RailApEngineeringRepository(_ac_repository(params).database).save(
        dict(params.get("metadata") or {}), ac_uuid=str(params.get("ac_uuid") or params.get("device_uuid") or "")
    )
    _rebuild_ap_identity_index(params, "ac_metadata_saved")
    return {"metadata": metadata}


def _online_mr_collection_devices_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.device_group_repository import DeviceGroupRepository
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.device_scope import filter_current_debug_devices

    database = Database(Path(str(params.get("db_path") or "")))
    devices = filter_current_debug_devices(DeviceRepository(database).list())
    groups = DeviceGroupRepository(database, str(params.get("site_name") or "")).list()
    return {
        "devices": [device.to_record() for device in devices],
        "groups": [{"id": group.id, "name": group.name} for group in groups],
    }


def _mesh_mr_profiles_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.models.mesh_log_models import dataclass_to_json_dict
    from netconsole.repositories.device_group_repository import DeviceGroupRepository
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.repositories.mesh_catalog_repository import MeshCatalogRepository
    from netconsole.services.mesh_storage_service import MeshStorageService
    from netconsole.services.device_scope import filter_current_debug_devices
    from netconsole.services.rail_transit.constants import VEHICLE_MR_GROUP_NAME
    from netconsole.core.paths import PathResolver

    path_options = {
        key: Path(str(value))
        for key, value in (("app_root", params.get("app_root")), ("data_root", params.get("data_root")))
        if value
    }
    paths = PathResolver(**path_options)
    site_name = str(params.get("site_name") or "")
    db_path = str(params.get("db_path") or "")
    if db_path:
        database = Database(Path(db_path))
        group = DeviceGroupRepository(database, site_name).find_by_name(VEHICLE_MR_GROUP_NAME)
        devices = (
            filter_current_debug_devices(
                DeviceRepository(database).list(group_filter=int(group.id))
            )
            if group and group.id is not None
            else []
        )
        profiles = MeshStorageService(site_name, paths).sync_mr_profiles_from_devices(devices)
    else:
        profiles = MeshCatalogRepository(paths.mesh_catalog_path(site_name)).list_profiles()
    return {"profiles": [dataclass_to_json_dict(profile) for profile in profiles]}


def _file_management_navigation_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.device_group_repository import DeviceGroupRepository
    from netconsole.repositories.device_repository import DeviceRepository
    from netconsole.services.device_group_service import group_filter_to_repository_value
    from netconsole.services.device_scope import filter_current_debug_devices

    database = Database(Path(str(params.get("db_path") or "")))
    site_name = str(params.get("site_name") or "")
    groups = DeviceGroupRepository(database, site_name).list()
    repository = DeviceRepository(database)
    try:
        devices = repository.list(
            search=str(params.get("search") or "").strip() or None,
            group_filter=group_filter_to_repository_value(params.get("group_filter")),
        )
    except TypeError:
        devices = repository.list()
    devices = filter_current_debug_devices(devices)
    return {
        "groups": [{"id": group.id, "name": group.name} for group in groups],
        "devices": [device.to_record() for device in devices],
    }


def _device_mutation(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.models.device import Device
    from netconsole.repositories.device_repository import DeviceRepository

    repository = DeviceRepository(Database(Path(str(params.get("db_path") or ""))))
    action = str(params.get("action") or "")
    if action == "create":
        device = repository.create(Device.from_mapping(dict(params.get("device") or {})))
        return {"action": action, "device": device.to_record()}
    if action == "update":
        device = repository.update(Device.from_mapping(dict(params.get("device") or {})))
        return {"action": action, "device": device.to_record()}
    if action == "delete":
        deleted: list[dict[str, object | None]] = []
        failed_items: list[dict[str, object]] = []
        for value in params.get("device_ids") or []:
            try:
                device = repository.get(int(value))
                repository.delete(int(value))
                deleted.append(device.to_record())
            except Exception as exc:
                failed_items.append({"device_id": int(value), "error": str(exc)})
        return {
            "action": action,
            "devices": deleted,
            "total": len(deleted) + len(failed_items),
            "deleted": len(deleted),
            "failed": len(failed_items),
            "failed_items": failed_items,
            "count": len(deleted),
        }
    raise ValueError("不支持的设备写入操作")


def _device_lookup(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.device_repository import DeviceRepository

    device_uuid = str(params.get("device_uuid") or "")
    device = next(
        (item for item in DeviceRepository(Database(Path(str(params.get("db_path") or "")))).list() if str(item.device_uuid or "") == device_uuid),
        None,
    )
    return {"device": device.to_record() if device is not None else None}


def _device_group_repository(params: dict[str, Any]):
    from netconsole.core.database import Database
    from netconsole.repositories.device_group_repository import DeviceGroupRepository

    return DeviceGroupRepository(Database(Path(str(params.get("db_path") or ""))), str(params.get("site_name") or ""))


def _device_group_refresh(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    repository = _device_group_repository(params)
    groups = repository.list()
    counts = repository.counts()
    return {"groups": [asdict(group) for group in groups], "counts": {str(key): int(value) for key, value in counts.items()}}


def _device_group_create(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.repositories.device_group_repository import DuplicateGroupName

    try:
        group = _device_group_repository(params).create(str(params.get("name") or ""))
    except DuplicateGroupName as exc:
        raise ValueError("DuplicateGroupName") from exc
    return {"group": asdict(group)}


def _device_group_rename(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.repositories.device_group_repository import DuplicateGroupName

    try:
        group = _device_group_repository(params).rename(int(params.get("group_id") or 0), str(params.get("name") or ""))
    except DuplicateGroupName as exc:
        raise ValueError("DuplicateGroupName") from exc
    return {"group": asdict(group)}


def _device_group_count_devices(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    group_id = int(params.get("group_id") or 0)
    return {"group_id": group_id, "count": _device_group_repository(params).count_devices(group_id)}


def _device_group_delete(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    group_id = int(params.get("group_id") or 0)
    _device_group_repository(params).delete(group_id)
    return {"group_id": group_id}


def _trackside_device_detail_resolve(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.models.device import Device

    database = Database(Path(str(params.get("db_path") or "")))
    device_id = int(params.get("device_id") or 0)
    device_uuid = str(params.get("device_uuid") or "").strip()
    device_ip = str(params.get("device_ip") or "").strip()
    device_name = str(params.get("device_name") or "").strip()
    with database.connect() as conn:
        row = None
        if device_id > 0:
            row = conn.execute("SELECT * FROM devices WHERE id = ? LIMIT 1", (device_id,)).fetchone()
        if row is None and device_uuid:
            row = conn.execute("SELECT * FROM devices WHERE device_uuid = ? LIMIT 1", (device_uuid,)).fetchone()
        if row is None and device_ip:
            row = conn.execute("SELECT * FROM devices WHERE primary_address = ? OR backup_address = ? LIMIT 1", (device_ip, device_ip)).fetchone()
        if row is None and device_name:
            row = conn.execute("SELECT * FROM devices WHERE name = ? OR system_name = ? LIMIT 1", (device_name, device_name)).fetchone()
    device = Device.from_mapping(dict(row)) if row is not None else None
    return {"device": device.to_record() if device is not None else None}


def _trackside_fit_ap_detail_resolve(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from netconsole.core.database import Database
    from netconsole.repositories.ac_repository import AcRepository
    from netconsole.services.ap_identity.normalizers import normalize_mac

    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    ac_uuid = str(params.get("ac_device_uuid") or "").strip()
    ap_uuid = str(params.get("ap_uuid") or "").strip()
    ap_mac = normalize_mac(params.get("ap_mac"))
    ap_name = str(params.get("ap_name") or "").strip()
    resources: list[dict[str, object | None]] | None = None
    if ac_uuid and ap_uuid:
        matches: list[dict[str, object | None]] = [{"ac_device_uuid": ac_uuid, "ap_uuid": ap_uuid, "ap_name": ap_name}]
    else:
        resources = repository.list_all_fit_ap_resources_with_metadata()
        matches = []
        if ap_mac:
            matches = [item for item in resources if normalize_mac(item.get("ap_mac")) == ap_mac]
    try:
        from netconsole.services.rail_transit.trackside_ap_identity_shadow import TracksideApIdentityShadowService

        candidates = resources if resources is not None else repository.list_all_fit_ap_resources_with_metadata()
        detail_identity_shadow = TracksideApIdentityShadowService().shadow_detail_matches(matches, candidates, params).to_payload()
    except Exception as exc:
        from netconsole.services.rail_transit.trackside_ap_identity_shadow import unavailable_trackside_identity_shadow

        detail_identity_shadow = unavailable_trackside_identity_shadow(1, exc)
    return {"matches": matches, "detail_identity_shadow": detail_identity_shadow}


def _network_profile_store(params: dict[str, Any], progress: ProgressCallback | None, should_cancel: CancelCallback | None) -> dict[str, Any]:
    from dataclasses import asdict
    from netconsole.services.network_profile_store import AdapterMatch, AdapterProfile, NetworkProfileStore, SecondaryIp
    from netconsole.services.route_profile_store import RouteProfile, RouteProfileEntry, RouteProfileStore

    adapter_store = NetworkProfileStore(Path(str(params.get("adapter_path") or "")))
    route_store = RouteProfileStore(Path(str(params.get("route_path") or "")))
    action = str(params.get("action") or "load")
    if action == "save_adapter":
        row = dict(params.get("profile") or {})
        match = dict(row.get("adapter_match") or {})
        row["adapter_match"] = AdapterMatch(**match)
        row["secondary_ips"] = [SecondaryIp(**dict(item)) for item in row.get("secondary_ips") or [] if isinstance(item, dict)]
        adapter_store.upsert(AdapterProfile(**row))
    elif action == "save_route":
        row = dict(params.get("profile") or {})
        row["routes"] = [RouteProfileEntry(**dict(item)) for item in row.get("routes") or [] if isinstance(item, dict)]
        route_store.upsert(RouteProfile(**row))
    elif action != "load":
        raise ValueError("不支持的网络 Profile 操作")
    return {
        "action": action,
        "adapter_profiles": [asdict(profile) for profile in adapter_store.load()],
        "route_profiles": [asdict(profile) for profile in route_store.load()],
    }


def _read_named_table_file(
    path: Path,
    *,
    expected_module: str,
    required_headers: tuple[str, ...] | list[str],
) -> list[dict[str, object]]:
    from netconsole.services.file_contract import read_validated_csv_rows, validate_csv_import, validate_excel_import

    if path.suffix.casefold() == ".csv":
        validate_csv_import(path, expected_module=expected_module, required_headers=required_headers, allow_legacy=True)
        rows, _metadata, _encoding = read_validated_csv_rows(path)
        output = io.StringIO(newline="")
        csv.writer(output).writerows(rows)
        return [dict(row) for row in csv.DictReader(io.StringIO(output.getvalue()))]
    from netconsole.utils.excel_workbook import load_workbook_without_unsupported_image_warning

    validate_excel_import(
        path,
        expected_module=expected_module,
        required_headers={"data": required_headers},
        allow_legacy=True,
    )
    workbook = load_workbook_without_unsupported_image_warning(path, read_only=True, data_only=True)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [str(value or "").strip() for value in rows[0]]
    return [{headers[index]: value for index, value in enumerate(values) if index < len(headers)} for values in rows[1:]]


def _emit(progress: ProgressCallback | None, stage: str, current: int, total: int, message: str) -> None:
    if progress:
        progress(stage, current, total, message)


def _limited_terminal_text(
    text: str,
    max_chars: int,
    *,
    max_json_bytes: int,
) -> tuple[str, bool, int]:
    original_length = len(text)
    requested_length = min(original_length, max_chars) if max_chars > 0 else original_length
    candidate = text[:requested_length]
    if requested_length == original_length and _json_size(candidate) <= max_json_bytes:
        return candidate, False, original_length

    low = 0
    high = requested_length
    selected = ""
    while low <= high:
        current = (low + high) // 2
        value = (
            text[:current]
            + f"\n\n[内容过长，仅显示前 {current} 个字符；完整内容请从原始文件或受管 Artifact 查看。]"
        )
        if _json_size(value) <= max_json_bytes:
            selected = value
            low = current + 1
        else:
            high = current - 1
    return selected, True, original_length


def _bounded_json_items(
    items: list[dict[str, Any]],
    max_json_bytes: int,
) -> tuple[list[dict[str, Any]], int]:
    selected: list[dict[str, Any]] = []
    used = 2
    for item in items:
        encoded = json.dumps(item, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        next_size = used + len(encoded) + (1 if selected else 0)
        if next_size > max_json_bytes:
            break
        selected.append(item)
        used = next_size
    return selected, len(items) - len(selected)


def _json_size(value: object) -> int:
    return len(
        json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    )


def _check_cancel(should_cancel: CancelCallback | None) -> None:
    if should_cancel and should_cancel():
        raise BackgroundTaskCancelled("后台任务已取消")
