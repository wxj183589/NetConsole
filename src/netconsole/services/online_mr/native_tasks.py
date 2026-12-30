"""Native Job Center adapters for the vehicle/online MR business.

These handlers keep the established task type names used by the desktop
consumer, but resolve the work through V2 services directly.  No legacy task
dispatcher is involved in the MR production path.
"""

from __future__ import annotations

import csv
import io
from dataclasses import asdict
from pathlib import Path
from typing import Any

from netconsole.core.database import Database
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.device_scope import filter_current_debug_devices
from netconsole.services.file_contract import (
    read_validated_csv_rows,
    validate_csv_import,
    validate_excel_import,
)
from netconsole.services.job_center.job_context import JobContext
from netconsole.services.mr_mesh_identity_shadow import MrMeshIdentityShadowService
from netconsole.services.online_mr.parsed_database_upgrade import (
    OnlineMrParsedDatabaseUpgradeService,
)
from netconsole.services.rail_transit.online_mr_diagnosis_parser import (
    OnlineMrDiagnosisParser,
)
from netconsole.services.vehicle_mr_offline_excel_report import (
    VehicleMrOfflineExcelReportExporter,
)
from netconsole.services.vehicle_mr_online import (
    VehicleMrOnlineStore,
    VehicleMrTrainMapping,
    build_mapping_lookup,
    build_mapping_trains,
    build_registered_trains,
    load_group_names,
    load_trackside_ap_lookup,
)


def run_vehicle_mr_mapping_import(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    site_name = _required_text(context, "site_name")
    path = Path(_required_text(context, "path"))
    context.progress("vehicle_mr_mapping_import", 0, 1, "正在导入车载 MR 映射表")
    rows = _read_mapping_table(path)
    context.check_cancelled()
    store = VehicleMrOnlineStore(context.paths, site_name)
    count = store.import_mapping_rows(rows)
    mappings = store.list_mappings()
    context.progress("vehicle_mr_mapping_import", 1, 1, "车载 MR 映射表导入完成")
    return {"count": count, "mappings": [asdict(mapping) for mapping in mappings]}


def run_vehicle_mr_mapping_save(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    site_name = _required_text(context, "site_name")
    rows = [
        VehicleMrTrainMapping(**dict(row))
        for row in context.params.get("mappings") or []
        if isinstance(row, dict)
    ]
    total = max(len(rows), 1)
    context.progress("vehicle_mr_mapping_save", 0, total, "正在保存车载 MR 映射表")
    store = VehicleMrOnlineStore(context.paths, site_name)
    store.save_mappings(rows)
    context.check_cancelled()
    mappings = store.list_mappings()
    context.progress("vehicle_mr_mapping_save", total, total, "车载 MR 映射表保存完成")
    return {"mappings": [asdict(mapping) for mapping in mappings], "count": len(mappings)}


def run_vehicle_mr_online_refresh_all(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    site_name = _required_text(context, "site_name")
    database = Database(context.paths.site_db_path(site_name))
    repository = DeviceRepository(database)
    store = VehicleMrOnlineStore(context.paths, site_name)
    context.progress("vehicle_mr_online_refresh_all", 0, 5, "正在读取设备和映射")
    devices = filter_current_debug_devices(repository.list())
    group_names = load_group_names(repository, site_name)
    device_trains = build_registered_trains(devices, group_names)
    mappings = store.list_mappings()
    mapping_trains = build_mapping_trains(mappings)
    mapping_lookup = build_mapping_lookup(mappings)
    registered_trains = {**device_trains, **mapping_trains}
    context.check_cancelled()
    context.progress("vehicle_mr_online_refresh_all", 2, 5, "正在整理当前列车状态")
    store.cleanup_history(30)
    store.merge_duplicate_current_states_by_train_no(registered_trains)
    persisted = store.load_current_states()
    merged = {**registered_trains, **persisted}
    for train_id, train in registered_trains.items():
        if train_id in persisted:
            persisted[train_id].is_registered = True
            persisted[train_id].online_policy = train.online_policy
            persisted[train_id].expected_end = train.expected_end
            persisted[train_id].direction = train.direction
            merged[train_id] = persisted[train_id]
    context.check_cancelled()
    context.progress("vehicle_mr_online_refresh_all", 4, 5, "正在读取轨旁 AP 映射")
    ap_lookup = _jsonable_ap_lookup(load_trackside_ap_lookup(repository))
    context.progress("vehicle_mr_online_refresh_all", 5, 5, "车载 MR 在线状态刷新完成")
    return {
        "devices": [device.to_record() for device in devices],
        "group_names": {str(key): value for key, value in group_names.items()},
        "registered_trains": {key: asdict(value) for key, value in registered_trains.items()},
        "current_trains": {key: asdict(value) for key, value in merged.items()},
        "ap_lookup": ap_lookup,
        "mapping_lookup": {key: asdict(value) for key, value in mapping_lookup.items()},
    }


def run_vehicle_mr_ap_mapping_refresh(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    site_name = _required_text(context, "site_name")
    database = Database(context.paths.site_db_path(site_name))
    repository = DeviceRepository(database)
    store = VehicleMrOnlineStore(context.paths, site_name)
    context.progress("vehicle_mr_ap_mapping_refresh", 0, 2, "正在读取轨旁 AP 映射")
    ap_lookup = load_trackside_ap_lookup(repository)
    context.check_cancelled()
    context.progress("vehicle_mr_ap_mapping_refresh", 1, 2, "正在回填历史车站")
    backfilled = store.backfill_event_stations(ap_lookup)
    train_id = str(context.params.get("train_id") or "")
    events = store.list_events(train_id, int(context.params.get("limit") or 200)) if train_id else []
    context.progress("vehicle_mr_ap_mapping_refresh", 2, 2, "AP 映射刷新完成")
    return {
        "ap_lookup": _jsonable_ap_lookup(ap_lookup),
        "backfilled": backfilled,
        "train_id": train_id,
        "events": events,
    }


def run_online_mr_parse(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    session_dir = Path(_required_text(context, "session_dir"))
    result = OnlineMrParsedDatabaseUpgradeService(session_dir).rebuild(
        force=bool(context.params.get("force_reparse", True)),
        progress=context.progress,
        should_cancel=context.should_cancel,
    )
    context.check_cancelled()
    parser = OnlineMrDiagnosisParser(session_dir)
    try:
        shadow = MrMeshIdentityShadowService()
        site_name = str(getattr(parser.meta, "site", "") or "")
        candidates = _mr_mesh_shadow_candidates(context, site_name, shadow)
        rows = _online_mr_shadow_rows(parser.db_path)
        if int(result.get("mesh_samples") or 0) > 0 and not rows:
            raise RuntimeError("Online MR 已有主链路采样，但没有可用于 identity shadow 的 observation")
        result["identity_shadow"] = shadow.shadow_online_mr_parse_result(
            result, candidates, rows
        ).to_payload()
    except Exception as exc:
        from netconsole.services.mr_mesh_identity_shadow import unavailable_mr_mesh_identity_shadow

        result["identity_shadow"] = unavailable_mr_mesh_identity_shadow(
            int(result.get("mesh_samples") or 0), exc
        )
    return result


def run_online_mr_report_export(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    session_dir = Path(_required_text(context, "session_dir"))
    output_path = Path(_required_text(context, "output_path"))
    context.progress("online_mr_report_prepare", 1, 3, "正在读取 parsed 数据")
    result = VehicleMrOfflineExcelReportExporter().export(
        session_dir,
        output_path,
        check_cancelled=context.check_cancelled,
    )
    context.check_cancelled()
    context.progress("online_mr_report_done", 3, 3, "在线 MR 分析报告导出完成")
    return {"path": str(result), "row_count": 1 if result.exists() else 0}


def run_online_mr_collection_devices_refresh(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    site_name = _required_text(context, "site_name")
    database = Database(context.paths.site_db_path(site_name))
    devices = filter_current_debug_devices(DeviceRepository(database).list())
    groups = DeviceGroupRepository(database, site_name).list()
    return {
        "devices": [device.to_record() for device in devices],
        "groups": [{"id": group.id, "name": group.name} for group in groups],
    }


def _required_text(context: JobContext, key: str) -> str:
    value = str(context.params.get(key) or "").strip()
    if not value:
        raise ValueError(f"Online MR 任务缺少 {key}")
    return value


def _read_mapping_table(path: Path) -> list[dict[str, object]]:
    if path.suffix.casefold() == ".csv":
        validate_csv_import(
            path,
            expected_module="rail.vehicle_mr_mapping",
            required_headers=("车次", "TC1", "TC2"),
            allow_legacy=True,
        )
        rows, _metadata, _encoding = read_validated_csv_rows(path)
        output = io.StringIO(newline="")
        csv.writer(output).writerows(rows)
        return [dict(row) for row in csv.DictReader(io.StringIO(output.getvalue()))]
    validate_excel_import(
        path,
        expected_module="rail.vehicle_mr_mapping",
        required_headers={"data": ("车次", "TC1", "TC2")},
        allow_legacy=True,
    )
    from netconsole.utils.excel_workbook import load_workbook_without_unsupported_image_warning

    workbook = load_workbook_without_unsupported_image_warning(
        path, read_only=True, data_only=True
    )
    rows = list(workbook.active.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [str(value or "").strip() for value in rows[0]]
    return [
        {
            headers[index]: value
            for index, value in enumerate(values)
            if index < len(headers)
        }
        for values in rows[1:]
    ]


def _jsonable_ap_lookup(ap_lookup: object) -> dict[str, object]:
    list_entities = getattr(ap_lookup, "list_entities", None)
    if callable(list_entities):
        return {"identity_entities": [dict(row) for row in list_entities()]}
    if not isinstance(ap_lookup, dict):
        return {}
    result: dict[str, object] = {}
    for key, value in ap_lookup.items():
        if isinstance(value, list):
            result[key] = [
                asdict(item) if hasattr(item, "__dataclass_fields__") else item
                for item in value
            ]
        elif hasattr(value, "__dataclass_fields__"):
            result[key] = asdict(value)
        else:
            result[key] = value
    return result


def _mr_mesh_shadow_candidates(
    context: JobContext,
    site_name: str,
    service: MrMeshIdentityShadowService,
) -> tuple[object, ...]:
    if not site_name:
        raise ValueError("缺少局点，无法构建 MR/Mesh identity shadow 候选")
    database = Database(context.paths.site_db_path(site_name))
    repository = AcRepository(database)
    candidates = service.build_candidates(
        repository.list_all_fit_ap_resources_with_metadata(),
        repository.list_ap_entities(),
        repository.list_ap_extension_points(),
    )
    if not candidates:
        raise RuntimeError("没有可用于 MR/Mesh identity shadow 的只读 AP 候选")
    return candidates


def _online_mr_shadow_rows(db_path: Path) -> list[dict[str, object]]:
    from netconsole.repositories.online_mr_diagnosis_repository import OnlineMrDiagnosisRepository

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


__all__ = [
    "run_online_mr_collection_devices_refresh",
    "run_online_mr_parse",
    "run_online_mr_report_export",
    "run_vehicle_mr_ap_mapping_refresh",
    "run_vehicle_mr_mapping_import",
    "run_vehicle_mr_mapping_save",
    "run_vehicle_mr_online_refresh_all",
]
