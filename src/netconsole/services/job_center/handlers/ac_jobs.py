from __future__ import annotations

from pathlib import Path

from netconsole.core.database import Database
from netconsole.models.device import Device
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.repositories.rail_ap_engineering_repository import RailApEngineeringRepository
from netconsole.services.ac.ac_command_service import AcCommandCancelled, AcCommandService
from netconsole.services.ac.ac_identity_adapter import AcApIdentityAdapter
from netconsole.services.ac.ac_identity_models import AcApIdentityShadowReport
from netconsole.services.ac.ac_models import (
    AcCommandRequest,
    AcFitApDetailRefreshRequest,
    AcOpticalRefreshRequest,
    AcResourceRefreshRequest,
)
from netconsole.services.ac.fit_ap_direct_handoff import TASK_TYPE as FIT_AP_NATIVE_TASK_TYPE, FitApNativeHandoff
from netconsole.services.ac.fit_ap_optical_concurrency import DEFAULT_FIT_AP_OPTICAL_CONCURRENCY
from netconsole.services.ac.ac_optical_identity_adapter import AcOpticalIdentityAdapter
from netconsole.services.ac.ac_identity_models import AcOpticalIdentityShadowReport
from netconsole.services.ac.ac_optical_service import AcOpticalRefreshCancelled, AcOpticalService
from netconsole.services.ac.ac_resource_service import AcResourceRefreshCancelled
from netconsole.services.ac.ac_resource_service import AcResourceService
from netconsole.services.ac.ac_service import AcService
from netconsole.services.ac.ac_overview_service import (
    build_ac_overview,
    save_ac_overview_history_snapshot,
)
from netconsole.services.ac.ac_trackside_business_service import build_ac_trackside_business
from netconsole.services.ac.ac_omnipeek_service import build_omnipeek_name_table_preview
from netconsole.services.job_center.job_context import BackgroundTaskCancelled, JobContext
from netconsole.services.fit_ap_import_export import FitApImportExportService
from netconsole.services.h3c_ac_collect_service import collect_h3c_fit_ap_optical
from netconsole.services.ac.mesh_link_refresh_service import run_ac_mesh_link_refresh
from netconsole.services.ac.mesh_link_resident_polling_service import (
    run_ac_mesh_link_resident_poll,
)
from netconsole.services.ap_identity import ApIdentityQueryService
from netconsole.services.ac.ac_models import is_ac_device_type
from netconsole.services.device_scope import require_current_debug_device


def _string_list(value: object, fallback: object = None) -> list[str]:
    if value in (None, "", []):
        value = [] if fallback in (None, "") else [fallback]
    elif isinstance(value, (str, int)):
        value = [value]
    return [str(item) for item in value if str(item or "").strip()]


def omnipeek_name_table_preview(context: JobContext) -> dict[str, object]:
    return build_omnipeek_name_table_preview(
        context.params,
        context.progress_callback,
        context.should_cancel,
    )


def _bounded_identity_shadow_payload(payload: object) -> dict[str, object]:
    result = dict(payload) if isinstance(payload, dict) else {}
    items = result.get("items")
    if isinstance(items, list):
        result["items"] = []
        result["items_omitted"] = len(items)
    return result


def fit_ap_metadata_import(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    context.progress("fit_ap_metadata_import", 0, 1, "正在导入 FIT-AP 元数据")
    service = FitApImportExportService(
        AcRepository(Database(Path(str(context.params.get("db_path") or ""))))
    )
    result = service.import_metadata_file(Path(str(context.params.get("path") or "")))
    context.check_cancelled()
    context.progress("fit_ap_metadata_import", 1, 1, "FIT-AP 元数据导入完成")
    return {"updated": result.updated, "skipped": result.skipped, "errors": list(result.errors)}


def fit_ap_metadata_save(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    database = Database(Path(str(params.get("db_path") or "")))
    metadata = RailApEngineeringRepository(database).save(
        dict(params.get("metadata") or {}),
        ac_uuid=str(params.get("ac_uuid") or params.get("device_uuid") or ""),
    )
    ApIdentityQueryService(database).rebuild_index("ac_metadata_saved")
    context.check_cancelled()
    return {"metadata": metadata}


def _integer(value: object) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _require_current_ac(database: Database, ac_uuid: str):
    device = DeviceRepository(database).get_by_uuid(str(ac_uuid or "").strip())
    if device is None or not is_ac_device_type(
        device.device_type,
        vendor=device.device_vendor,
    ):
        raise ValueError("目标 AC 在当前局点不存在")
    return require_current_debug_device(device)


def _ac_resource_terminal_result(result, failure_message: str) -> dict[str, object]:
    """保留已写入的组件，避免将可识别的部分成功吞成裸 FAILED。"""

    payload = result.to_terminal_payload()
    if not result.success and not result.persisted_components:
        raise RuntimeError(result.error_message or failure_message)
    return payload


def _overview_terminal_payload(result: dict[str, object]) -> dict[str, object]:
    overview_rows = [
        dict(row)
        for row in result.get("overview_rows") or []
        if isinstance(row, dict)
    ]
    total_row = next(
        (row for row in overview_rows if str(row.get("site") or "") == "合计"),
        {},
    )
    if not total_row:
        total_row = {
            "total": sum(_integer(row.get("total")) for row in overview_rows),
            "online": sum(_integer(row.get("online")) for row in overview_rows),
            "offline": sum(_integer(row.get("offline")) for row in overview_rows),
        }
    ledger_rows = result.get("offline_ap_ledger_rows") or []
    return {
        "overview_row_count": len(overview_rows),
        "offline_ap_ledger_row_count": len(ledger_rows) if isinstance(ledger_rows, list) else 0,
        "overview_summary": {
            "total": _integer(total_row.get("total")),
            "online": _integer(total_row.get("online")),
            "offline": _integer(total_row.get("offline")),
        },
        "uses_trackside_plan": bool(result.get("uses_trackside_plan")),
        "loaded": True,
    }


def ac_overview_refresh(context: JobContext) -> dict[str, object]:
    result = build_ac_overview(
        context.params,
        context.progress_callback,
        context.should_cancel,
    )
    return _overview_terminal_payload(result)


def ac_overview_history_snapshot(context: JobContext) -> dict[str, object]:
    return save_ac_overview_history_snapshot(
        context.params,
        context.progress_callback,
        context.should_cancel,
    )


def ac_trackside_business_refresh(context: JobContext) -> dict[str, object]:
    result = build_ac_trackside_business(
        context.params,
        context.progress_callback,
        context.should_cancel,
    )
    rows = result.get("rows") or []
    return {
        "row_count": len(rows) if isinstance(rows, list) else 0,
        "identity_shadow": _bounded_identity_shadow_payload(result.get("identity_shadow")),
        "loaded": True,
    }


def ac_fit_ap_delete_many(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    ac_uuid = str(params.get("ac_uuid") or "").strip()
    ap_uuids = _string_list(params.get("ap_uuids"), params.get("names"))
    if not ac_uuid or not ap_uuids:
        raise ValueError("批量删除 FIT-AP 缺少 AC 或 AP 标识")
    context.progress("ac_fit_ap_delete_many", 0, 1, "正在批量删除 FIT-AP")
    database = Database(Path(str(params.get("db_path") or "")))
    _require_current_ac(database, ac_uuid)
    count = AcRepository(database).delete_fit_aps(ac_uuid, ap_uuids)
    ApIdentityQueryService(database).rebuild_index("ac_fit_ap_deleted")
    context.progress("ac_fit_ap_delete_many", 1, 1, f"FIT-AP 批量删除完成，共删除 {count} 条")
    return {"count": count}


def fit_ap_extension_preview(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    service = FitApImportExportService(repository)
    context.progress("fit_ap_extension_preview", 0, 1, "正在解析 AP 扩展信息预览")
    preview = service.preview_ap_extension_import(
        Path(str(params.get("path") or "")),
        str(params.get("import_mode") or "standard_template"),
    )
    context.check_cancelled()
    result: dict[str, object] = {
        "file_name": preview.file_name,
        "template_type": preview.template_type,
        "confidence_score": preview.confidence_score,
        "sheet_count": len(preview.sheets),
        "summary": dict(preview.summary),
        "low_confidence": bool(preview.low_confidence),
        "identity_shadow": _identity_shadow_payload(repository, preview.standard_rows, params),
    }
    context.progress("fit_ap_extension_preview", 1, 1, "AP 扩展信息预览完成")
    return result


def fit_ap_extension_commit(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    service = FitApImportExportService(repository)
    context.progress("fit_ap_extension_commit", 0, 2, "正在解析 AP 扩展信息")
    preview = service.preview_ap_extension_import(
        Path(str(params.get("path") or "")),
        str(params.get("import_mode") or "standard_template"),
    )
    identity_shadow = _identity_shadow_payload(repository, preview.standard_rows, params)
    context.progress("fit_ap_extension_commit", 1, 2, "正在写入 AP 扩展信息")
    context.check_cancelled()
    result = dict(
        service.commit_ap_extension_import(
            preview,
            duplicate_strategy=str(params.get("duplicate_strategy") or "update_by_priority"),
        )
    )
    result["identity_shadow"] = identity_shadow
    context.progress("fit_ap_extension_commit", 2, 2, "AP 扩展信息导入完成")
    return result


def ac_ap_extensions_refresh(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    repository = AcRepository(Database(Path(str(context.params.get("db_path") or ""))))
    context.progress("ac_ap_extensions_refresh", 0, 1, "正在读取 AP 扩展信息")
    rows = [
        dict(row)
        for row in repository.list_ap_extension_points(search=str(params.get("search") or ""))
        if isinstance(row, dict)
    ]
    context.check_cancelled()
    context.progress("ac_ap_extensions_refresh", 1, 1, "AP 扩展信息刷新完成")
    return {
        "row_count": len(rows),
        "identity_shadow": _bounded_identity_shadow_payload(_identity_shadow_payload(repository, rows, params)),
        "loaded": True,
    }


def ac_ap_extension_save(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    row = dict(context.params.get("row") or {})
    repository = AcRepository(Database(Path(str(context.params.get("db_path") or ""))))
    identity_shadow = _identity_shadow_payload(repository, [row], context.params)
    saved_row = repository.upsert_ap_extension_point(row)
    ApIdentityQueryService(repository.database).rebuild_index("base_data_saved")
    context.check_cancelled()
    return {"row": saved_row, "identity_shadow": identity_shadow}


def ac_ap_extension_delete(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    ids = [int(value) for value in context.params.get("ids") or []]
    repository = AcRepository(Database(Path(str(context.params.get("db_path") or ""))))
    count = repository.delete_ap_extension_points(ids)
    ApIdentityQueryService(repository.database).rebuild_index("base_data_deleted")
    context.check_cancelled()
    return {"count": count}


def ac_ap_extension_clear(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    repository = AcRepository(Database(Path(str(context.params.get("db_path") or ""))))
    count = repository.clear_ap_extension_points()
    ApIdentityQueryService(repository.database).rebuild_index("base_data_cleared")
    context.check_cancelled()
    return {"count": count}


def ac_station_overview_value_save(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    repository = AcRepository(Database(Path(str(params.get("db_path") or ""))))
    station = str(params.get("station") or "")
    kind = str(params.get("kind") or "")
    if kind == "remark":
        repository.upsert_station_ap_remark(station, str(params.get("value") or ""))
    elif kind == "capacity":
        repository.upsert_station_ap_capacity(station, int(params.get("value") or 0))
    else:
        raise ValueError("不支持的在线概览保存类型")
    context.check_cancelled()
    return {"station": station, "kind": kind}


def _identity_shadow_payload(
    repository: AcRepository,
    extension_rows: list[dict[str, object | None]],
    params: dict[str, object],
) -> dict[str, object]:
    try:
        ac_uuid = str(params.get("ac_uuid") or params.get("device_uuid") or "").strip()
        fit_ap_rows = (
            repository.list_fit_ap_resources_with_metadata(ac_uuid)
            if ac_uuid
            else repository.list_all_fit_ap_resources_with_metadata()
        )
        return AcApIdentityAdapter().shadow_compare_extension_match(extension_rows, fit_ap_rows).to_payload()
    except Exception as exc:
        return AcApIdentityShadowReport(
            total=len(extension_rows),
            available=False,
            warnings=(f"identity shadow 不可用：{type(exc).__name__}: {exc}",),
        ).to_payload()


def ac_fit_ap_resources_refresh(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    site_name = str(params.get("site_name") or "demo")
    database_path = Path(str(params.get("db_path") or context.paths.site_db_path(site_name)))
    database = Database(database_path)
    ac_repository = AcRepository(database)
    device_repository = DeviceRepository(database)
    resource_service = AcResourceService(
        device_repository,
        ac_repository,
        context.paths,
    )
    ac_service = AcService(resource_service)
    ac_uuid = str(params.get("device_uuid") or params.get("ac_uuid") or params.get("device_id") or params.get("ac_id") or "")
    if str(params.get("mode") or "load").lower() != "collect":
        context.progress("ac_fit_ap_resources_refresh", 0, 1, "正在读取 FIT-AP 资源")
        snapshot = resource_service.load_snapshot(ac_uuid)
        context.progress("ac_fit_ap_resources_refresh", 1, 1, "FIT-AP 资源刷新完成")
        return {
            "ac_uuid": snapshot.ac_device_uuid,
            "summary": dict(snapshot.summary),
            "resource_count": len(snapshot.resources),
            "loaded": True,
        }

    request = AcResourceRefreshRequest(
        device_uuid=ac_uuid,
        site_name=site_name,
        source=str(params.get("source") or "auto"),
    )
    try:
        result = ac_service.refresh_ap_resources(
            request,
            progress_callback=context.progress,
            should_cancel=context.should_cancel,
        )
    except AcResourceRefreshCancelled as exc:
        raise BackgroundTaskCancelled(str(exc)) from exc
    return _ac_resource_terminal_result(result, "FIT-AP 资源更新失败")


def ac_info_refresh(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    site_name = str(params.get("site_name") or "demo")
    database = Database(Path(str(params.get("db_path") or context.paths.site_db_path(site_name))))
    service = AcService(AcResourceService(DeviceRepository(database), AcRepository(database), context.paths))
    request = AcResourceRefreshRequest(
        device_uuid=str(params.get("device_uuid") or params.get("ac_uuid") or ""),
        site_name=site_name,
        source="cli",
    )
    try:
        result = service.refresh_ac_info(
            request,
            progress_callback=context.progress,
            should_cancel=context.should_cancel,
        )
    except AcResourceRefreshCancelled as exc:
        raise BackgroundTaskCancelled(str(exc)) from exc
    return _ac_resource_terminal_result(result, "AC 信息更新失败")


def ac_fit_ap_detail_refresh(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    site_name = str(params.get("site_name") or "demo")
    database = Database(Path(str(params.get("db_path") or context.paths.site_db_path(site_name))))
    service = AcService(AcResourceService(DeviceRepository(database), AcRepository(database), context.paths))
    request = AcFitApDetailRefreshRequest(
        device_uuid=str(params.get("device_uuid") or params.get("ac_uuid") or ""),
        ap_uuid=str(params.get("ap_uuid") or ""),
        site_name=site_name,
    )
    try:
        result = service.refresh_ap_detail(
            request,
            progress_callback=context.progress,
            should_cancel=context.should_cancel,
        )
    except AcResourceRefreshCancelled as exc:
        raise BackgroundTaskCancelled(str(exc)) from exc
    return _ac_resource_terminal_result(result, "FIT-AP 深度更新失败")


def _ac_fit_ap_verbose_refresh(context: JobContext, *, selected: bool) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    site_name = str(params.get("site_name") or "demo")
    database = Database(Path(str(params.get("db_path") or context.paths.site_db_path(site_name))))
    service = AcResourceService(DeviceRepository(database), AcRepository(database), context.paths)
    request = AcResourceRefreshRequest(
        device_uuid=str(params.get("device_uuid") or params.get("ac_uuid") or ""),
        site_name=site_name,
        source="cli",
    )
    try:
        result = service.refresh_fit_ap_verbose(
            request,
            target_ap_uuids=_string_list(params.get("target_ap_uuids")) if selected else None,
            progress_callback=context.progress,
            should_cancel=context.should_cancel,
        )
    except AcResourceRefreshCancelled as exc:
        raise BackgroundTaskCancelled(str(exc)) from exc
    return _ac_resource_terminal_result(result, "FIT-AP 详细信息更新失败")


def ac_fit_ap_verbose_all_refresh(context: JobContext) -> dict[str, object]:
    return _ac_fit_ap_verbose_refresh(context, selected=False)


def ac_fit_ap_verbose_selected_refresh(context: JobContext) -> dict[str, object]:
    return _ac_fit_ap_verbose_refresh(context, selected=True)


def ac_fit_ap_optical_refresh(
    context: JobContext, *, v2_handoff: FitApNativeHandoff | None = None,
) -> dict[str, object]:
    context.check_cancelled()
    if v2_handoff is not None:
        return _run_fit_ap_direct_handoff(context, v2_handoff)
    params = dict(context.params)
    site_name = str(params.get("site_name") or "demo")
    database_path = Path(str(params.get("db_path") or context.paths.site_db_path(site_name)))
    database = Database(database_path)
    service = AcOpticalService(
        DeviceRepository(database),
        AcRepository(database),
        DeviceFactRepository(database),
        context.paths,
    )
    ac_uuid = str(params.get("device_uuid") or params.get("ac_uuid") or params.get("device_id") or params.get("ac_id") or "")
    if str(params.get("mode") or "load").lower() != "collect":
        snapshot = service.load_optical_snapshot(
            ac_uuid,
            progress_callback=context.progress,
            should_cancel=context.should_cancel,
        )
        payload = _append_optical_identity_shadow(
            snapshot.to_payload(),
            ac_uuid,
            optical_rows=snapshot.optical_rows,
            fit_ap_rows=snapshot.resources,
            include_items=False,
        )
        return {
            "ac_uuid": snapshot.ac_device_uuid,
            "summary": dict(snapshot.summary),
            "resource_count": len(snapshot.resources),
            "optical_row_count": len(snapshot.optical_rows),
            "identity_shadow": payload["identity_shadow"],
            "loaded": True,
        }

    refresh_scope = str(params.get("refresh_scope") or "all").lower()
    request = AcOpticalRefreshRequest(
        device_uuid=ac_uuid,
        site_name=site_name,
        refresh_scope=refresh_scope,
        source=str(params.get("source") or "auto"),
        max_workers=int(
            params.get("concurrency")
            or params.get("max_workers")
            or DEFAULT_FIT_AP_OPTICAL_CONCURRENCY
        ),
        timeout=int(params.get("timeout") or 15),
        retry=int(params.get("retry") or 2),
        target_ap_uuids=_string_list(params.get("target_ap_uuids"), params.get("ap_uuid") or params.get("ap_id")),
        target_ap_macs=_string_list(params.get("target_ap_macs"), params.get("ap_mac")),
        target_ap_names=_string_list(params.get("target_ap_names"), params.get("ap_name")),
    )
    try:
        if refresh_scope == "single":
            result = service.refresh_single_ap_optical(
                request,
                progress_callback=context.progress,
                should_cancel=context.should_cancel,
            )
        else:
            result = service.refresh_fit_ap_optical(
                request,
                progress_callback=context.progress,
                should_cancel=context.should_cancel,
            )
    except AcOpticalRefreshCancelled as exc:
        ApIdentityQueryService(database).ensure_index(
            "ac_fit_ap_optical_cancelled_partial"
        )
        raise BackgroundTaskCancelled(str(exc)) from exc
    if not result.success:
        raise RuntimeError(result.error_message or "FIT-AP 光衰更新失败")
    if result.optical_rows_updated > 0:
        ApIdentityQueryService(database).rebuild_index(
            "ac_fit_ap_optical_refresh_succeeded"
        )
    return _append_optical_identity_shadow(
        result.to_terminal_payload(),
        ac_uuid,
        optical_rows=result.snapshot.optical_rows,
        fit_ap_rows=result.snapshot.resources,
        include_items=False,
    )


def _run_fit_ap_direct_handoff(context: JobContext, handoff: FitApNativeHandoff) -> dict[str, object]:
    """Internal TEST attachment of this registered worker; never from job JSON."""
    params = context.params
    if (type(handoff) is not FitApNativeHandoff or context.task_type != FIT_AP_NATIVE_TASK_TYPE
            or params.get("mode") != "collect" or params.get("refresh_scope", "all") != "all"
            or params.get("source", "auto") not in ("auto", "cli")
            or any(key in params for key in ("db_path", "target_ap_uuids", "target_ap_macs", "target_ap_names",
                                              "ap_uuid", "ap_id", "ap_mac", "ap_name"))):
        raise ValueError("private FIT-AP TEST handoff requires the pinned collect task and no database/target overrides")
    cancelled = context.should_cancel or (lambda: False)
    site_name = str(params.get("site_name") or "")
    controller_id = str(params.get("device_uuid") or params.get("ac_uuid") or "")
    capture = handoff.start(
        task_id=context.job_id, site_alias=site_name, controller_id=controller_id,
        active_root=context.paths.data_root, cancelled=cancelled,
    )
    try:
        requested = int(params.get("concurrency") or params.get("max_workers") or DEFAULT_FIT_AP_OPTICAL_CONCURRENCY)
        result = collect_h3c_fit_ap_optical(
            Device(name="FIT-AP TEST controller", device_uuid=controller_id), site_name, persist=False,
            v2_direct_capture=capture, requested_concurrency=requested, should_cancel=cancelled,
            progress=lambda message: context.progress("ac_fit_ap_optical_collect", 0, 0, message),
            item_progress=lambda event: context.structured_progress(
                "ac_fit_ap_optical_collect", _integer(event.get("completed")), _integer(event.get("total")),
                "FIT-AP TEST command worker", **{
                    key: event[key] for key in ("ap_uuid", "status", "collect_run_uuid") if key in event
                },
            ),
        )
        if result.status == "cancelled" or cancelled():
            raise BackgroundTaskCancelled("FIT-AP TEST task cancelled; confirmed Raw retained")
        if not result.success:
            raise RuntimeError(result.error_message or "FIT-AP TEST product task failed")
        try:
            ready = handoff._confirm_product_result(
                run_id=result.collect_run_uuid, status=result.status, rows=result.optical_rows, cancelled=cancelled,
            )
        except InterruptedError as exc:
            raise BackgroundTaskCancelled(str(exc)) from exc
        return {
            "task_id": context.job_id,
            "ac_uuid": result.ac_device_uuid,
            "collect_run_uuid": result.collect_run_uuid,
            "status": result.status,
            "failed_aps": result.failed_aps,
            "optical_rows_updated": result.optical_rows_updated,
            "v2_handoff_ready_ap_uuids": ready,
            "v2_responses_by_ap": {
                str(row["ap_uuid"]): int(row.get("v2_responses_persisted") or 0) for row in result.optical_rows
            },
        }
    finally:
        handoff._close_product_task()


def _append_optical_identity_shadow(
    payload: dict[str, object],
    ac_uuid: str,
    *,
    optical_rows: list[dict[str, object | None]] | None = None,
    fit_ap_rows: list[dict[str, object | None]] | None = None,
    include_items: bool = True,
) -> dict[str, object]:
    result = dict(payload)
    optical_rows = [
        dict(row)
        for row in (optical_rows if optical_rows is not None else payload.get("optical_rows") or [])
        if isinstance(row, dict)
    ]
    fit_ap_rows = [
        dict(row)
        for row in (fit_ap_rows if fit_ap_rows is not None else payload.get("resources") or [])
        if isinstance(row, dict)
    ]
    try:
        shadow = AcOpticalIdentityAdapter().shadow_compare_optical_binding(
            optical_rows,
            fit_ap_rows,
            ac_uuid=ac_uuid or None,
        )
    except Exception as exc:
        shadow = AcOpticalIdentityShadowReport(
            total=len(optical_rows),
            available=False,
            warnings=(f"optical identity shadow 不可用：{type(exc).__name__}: {exc}",),
        )
    shadow_payload = shadow.to_payload()
    if not include_items:
        shadow_payload["items"] = []
        shadow_payload["items_omitted"] = len(shadow.items)
    result["identity_shadow"] = shadow_payload
    return result


def ac_command_action_execute(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    params = dict(context.params)
    site_name = str(params.get("site_name") or "demo")
    database_path = Path(str(params.get("db_path") or context.paths.site_db_path(site_name)))
    database = Database(database_path)
    service = AcCommandService(
        DeviceRepository(database),
        AcRepository(database),
        context.paths,
    )
    device_uuid = str(params.get("device_uuid") or params.get("ac_uuid") or params.get("device_id") or params.get("ac_id") or "")
    request = AcCommandRequest(
        device_uuid=device_uuid,
        site_name=site_name,
        action=str(params.get("action") or ""),
        command_sequence=_string_list(params.get("command_sequence")),
        confirm_required=bool(params.get("confirm_required", True)),
        timeout=int(params.get("timeout") or 10),
        retry=int(params.get("retry") or 0),
        source=str(params.get("source") or "auto"),
    )
    try:
        result = service.execute_action(
            request,
            progress_callback=context.progress,
            should_cancel=context.should_cancel,
        )
    except AcCommandCancelled as exc:
        raise BackgroundTaskCancelled(str(exc)) from exc
    if not result.success:
        raise RuntimeError(result.error_message or "AC 命令动作执行失败")
    return {
        **result.to_payload(),
        "plan_id": str(params.get("plan_id") or ""),
        "plan_digest": str(params.get("plan_digest") or ""),
    }


def ac_mesh_link_refresh(context: JobContext) -> dict[str, object]:
    return run_ac_mesh_link_refresh(context)


def ac_mesh_link_resident_poll(context: JobContext) -> dict[str, object]:
    return run_ac_mesh_link_resident_poll(context)


HANDLERS = {
    name: globals()[name]
    for name in (
        "fit_ap_metadata_import",
        "fit_ap_metadata_save",
        "fit_ap_extension_preview",
        "fit_ap_extension_commit",
        "ac_overview_refresh",
        "ac_fit_ap_resources_refresh",
        "ac_info_refresh",
        "ac_fit_ap_detail_refresh",
        "ac_fit_ap_verbose_all_refresh",
        "ac_fit_ap_verbose_selected_refresh",
        "ac_fit_ap_optical_refresh",
        "ac_command_action_execute",
        "ac_mesh_link_refresh",
        "ac_mesh_link_resident_poll",
        "ac_ap_extensions_refresh",
        "omnipeek_name_table_preview",
        "ac_overview_history_snapshot",
        "ac_trackside_business_refresh",
        "ac_fit_ap_delete_many",
        "ac_ap_extension_save",
        "ac_ap_extension_delete",
        "ac_ap_extension_clear",
        "ac_station_overview_value_save",
    )
}
