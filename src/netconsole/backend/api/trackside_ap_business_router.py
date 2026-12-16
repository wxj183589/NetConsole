from __future__ import annotations

import asyncio
import os
import threading
import time
import traceback
import uuid
from typing import NoReturn

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse

from netconsole.application.rail_transit.web_application_service import RailTransitWebApplicationService, RailTransitWebError
from netconsole.backend.api.feature_access import require_feature
from netconsole.backend.api.error_mapping import map_api_errors
from netconsole.backend.api.site_scope import same_site_reference
from netconsole.core import app_logger
from netconsole.core.database import Database
from netconsole.repositories.ap_design_repository import ApDesignRepository
from netconsole.services.site_manager import SiteManager
from netconsole.models.api.rail_transit_web import RailTransitTaskDTO
from netconsole.models.api.trackside_ap_business import (
    ApManagementVlanAutoGroupRequestDTO,
    ApManagementVlanPreviewDTO,
    ApManagementVlanPreviewRequestDTO,
    EffectiveManagementNetworkDTO,
    TracksideApBaseExportRequestDTO,
    TracksideApBusinessExportProposalDTO,
    TracksideApBusinessExportRequestDTO,
    TracksideApBusinessPageDTO,
    TracksideApIssueActionDTO,
    TracksideApIssueDTO,
    TracksideApIssueHistoryDTO,
    TracksideApMaintenanceScopeDTO,
    TracksideApMaintenanceScopeUpdateDTO,
    TracksideApPlanDTO,
    TracksideApPlanExportRequestDTO,
    TracksideApOnlineStatusDTO,
    TracksideApScopeExcludedPageDTO,
    TracksideApUnmatchedOnlinePageDTO,
    TracksideApPlanPreviewDTO,
    TracksideApPlanWriteRequestDTO,
    TracksideApPointTablePreviewDTO,
    TracksideApRenameCommandExportRequestDTO,
    TracksideApUpdateRequestDTO,
    TracksideSwitchAdapterCatalogDTO,
    TracksideSwitchSampleRequestDTO,
)
from netconsole.services.rail_transit.trackside_ap_business_query_service import TracksideApBusinessQueryService
from netconsole.services.rail_transit.trackside_ap_issues import (
    TracksideIssueConflict,
)
from netconsole.services.rail_transit.trackside_ap_business_snapshot import (
    TracksideApBusinessSnapshotError,
)
from netconsole.services.rail_transit.effective_trackside_ap_scope import (
    TRACKSIDE_AP_MAINTENANCE_SCOPE_METADATA_KEY,
)


router = APIRouter(prefix="/rail-transit/trackside-ap-business", tags=["trackside-ap-business"])
_ACTIONS = {
    "trackside_ap_optical_update",
    "trackside_ap_wps_sync",
    "trackside_ap_business_export",
    "trackside_ap_plan_save",
    "trackside_ap_plan_export",
    "trackside_ap_base_export",
    "trackside_ap_rename_command_export",
    "switch_vendor_sample_collect",
}


def _query_service(request: Request) -> TracksideApBusinessQueryService:
    return request.app.state.trackside_ap_business_query_service


def _application_service(request: Request) -> RailTransitWebApplicationService:
    service = getattr(request.app.state, "rail_transit_web_application_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="轨交应用服务未接线")
    return service


def _site_id(request: Request) -> str:
    try:
        return SiteManager(request.app.state.paths).validate_site_name(_query_service(request).current_site_id())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="局点标识无效") from exc


def _maintenance_scope_payload(request: Request, site_id: str) -> TracksideApMaintenanceScopeDTO:
    metadata = SiteManager(request.app.state.paths).load_site_metadata(site_id)
    raw = metadata.get(TRACKSIDE_AP_MAINTENANCE_SCOPE_METADATA_KEY)
    if not isinstance(raw, dict):
        return TracksideApMaintenanceScopeDTO()
    return TracksideApMaintenanceScopeDTO.model_validate(raw)


def _validate_maintenance_scope(request: Request, site_id: str, payload: TracksideApMaintenanceScopeUpdateDTO) -> dict[str, object]:
    if not same_site_reference(request.app.state.paths, site_id, payload.expected_site):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="当前局点已切换，请重新打开运维范围配置")
    project_ids = list(dict.fromkeys(value.strip() for value in payload.project_ids if value.strip()))
    published_ids = {
        str(project.id)
        for project in ApDesignRepository(Database(request.app.state.paths.site_db_path(site_id))).list_projects()
        if project.published_version_id
    }
    unknown_projects = sorted(set(project_ids) - published_ids)
    if unknown_projects:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="只能选择已发布的正式 AP 项目")
    overrides: list[dict[str, object]] = []
    for override in payload.overrides:
        values = override.model_dump()
        level = values["level"]
        required = {
            "station": "station_id",
            "device": "device_uuid",
            "port": "device_uuid",
            "ap": "ap_uuid or ap_mac",
        }[level]
        if level == "station" and not values["station_id"].strip():
            raise HTTPException(status_code=422, detail=f"{level}级范围规则缺少 {required}")
        if level == "device" and not values["device_uuid"].strip():
            raise HTTPException(status_code=422, detail=f"{level}级范围规则缺少 {required}")
        if level == "port" and (
            not values["device_uuid"].strip() or not values["interface_name"].strip()
        ):
            raise HTTPException(status_code=422, detail=f"{level}级范围规则需要 device_uuid 和 interface_name")
        if level == "ap" and not values["ap_uuid"].strip() and not values["ap_mac"].strip():
            raise HTTPException(status_code=422, detail=f"{level}级范围规则缺少 {required}")
        overrides.append({key: value.strip() if isinstance(value, str) else value for key, value in values.items() if value not in ("", None)})
    return {"version": 1, "project_ids": project_ids, "overrides": overrides}


@router.get("/maintenance-scope", response_model=TracksideApMaintenanceScopeDTO)
def get_maintenance_scope(request: Request) -> TracksideApMaintenanceScopeDTO:
    return _maintenance_scope_payload(request, _site_id(request))


@router.put(
    "/maintenance-scope",
    response_model=TracksideApMaintenanceScopeDTO,
    dependencies=[Depends(require_feature("capability.rail_base_data.write"))],
)
def put_maintenance_scope(
    request: Request,
    payload: TracksideApMaintenanceScopeUpdateDTO,
) -> TracksideApMaintenanceScopeDTO:
    site_id = _site_id(request)
    values = _validate_maintenance_scope(request, site_id, payload)
    SiteManager(request.app.state.paths).save_site_metadata(
        site_id,
        {TRACKSIDE_AP_MAINTENANCE_SCOPE_METADATA_KEY: values},
    )
    return TracksideApMaintenanceScopeDTO.model_validate(values)


@router.get("/issues", response_model=TracksideApIssueHistoryDTO)
def issue_history(
    request: Request,
    ap_uuid: str = Query(min_length=1, max_length=128),
    expected_site: str = Query(min_length=1, max_length=100),
) -> dict:
    site_id = _site_id(request)
    if not same_site_reference(request.app.state.paths, site_id, expected_site):
        raise HTTPException(status_code=409, detail="当前局点已切换，请重新打开问题记录")
    try:
        return request.app.state.trackside_issue_service.list(site_id, ap_uuid)
    except TracksideIssueConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/issues/{event_uuid}/actions", response_model=TracksideApIssueDTO)
def issue_action(request: Request, event_uuid: str, payload: TracksideApIssueActionDTO) -> dict:
    site_id = _site_id(request)
    if not same_site_reference(request.app.state.paths, site_id, payload.expected_site):
        raise HTTPException(status_code=409, detail="当前局点已切换，请重新打开问题记录")
    try:
        return request.app.state.trackside_issue_service.apply(site_id, event_uuid, payload.action, payload.note)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="当前局点没有此问题记录") from exc
    except TracksideIssueConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/rows", response_model=TracksideApBusinessPageDTO)
def rows(
    request: Request,
    project_id: str = Query(default="", max_length=100),
    station: str = Query(default="", max_length=100),
    stations: list[str] = Query(default=[], max_length=100),
    query: str = Query(default="", max_length=200),
    optical_anomaly_only: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    expected_revision: str = Query(default="", max_length=64),
) -> TracksideApBusinessPageDTO:
    try:
        return _query_service(request).list_rows(
            _site_id(request),
            project_id=project_id,
            station=station,
            stations=stations,
            query=query,
            optical_anomaly_only=optical_anomaly_only,
            page=page,
            page_size=page_size,
            expected_revision=expected_revision,
        )
    except TracksideApBusinessSnapshotError as exc:
        _raise_snapshot_error(exc)


@router.get(
    "/switch-adapters",
    response_model=TracksideSwitchAdapterCatalogDTO,
    dependencies=[
        Depends(require_feature("rail.zte_trackside_switch_adapter")),
    ],
)
def switch_adapters(request: Request) -> TracksideSwitchAdapterCatalogDTO:
    return _query_service(request).list_switch_adapters(_site_id(request))


@router.post(
    "/switch-adapters/sample",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("rail.zte_trackside_switch_adapter")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def start_switch_adapter_sample(
    request: Request,
    payload: TracksideSwitchSampleRequestDTO,
) -> RailTransitTaskDTO:
    try:
        return _application_service(request).start_switch_vendor_sample(
            _site_id(request),
            device_uuid=payload.device_uuid,
            vendor=payload.vendor,
            command_profile=payload.command_profile,
            selected_interface=payload.selected_interface,
            requested_commands=payload.requested_commands,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.get(
    "/switch-adapters/artifacts/{artifact_id}/download",
    response_class=FileResponse,
    dependencies=[
        Depends(require_feature("rail.zte_trackside_switch_adapter")),
    ],
)
def download_switch_adapter_sample(
    request: Request,
    artifact_id: str,
) -> FileResponse:
    try:
        path, name = _application_service(request).open_switch_vendor_sample(
            _site_id(request),
            artifact_id,
        )
        return FileResponse(path, filename=name, media_type="application/zip")
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/export",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    summary="导出轨旁 AP 业务工作簿",
    responses={
        422: {"description": "局点或导出参数无效"},
        503: {"description": "导出任务暂不可用"},
    },
    dependencies=[
        Depends(require_feature("capability.trackside_ap.export")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def export_business(
    request: Request,
    payload: TracksideApBusinessExportRequestDTO | None = None,
) -> RailTransitTaskDTO:
    try:
        return _application_service(request).start_trackside_ap_business_export(
            _site_id(request),
            generated_at=payload.generated_at if payload else "",
            suggested_name=payload.suggested_name if payload else "",
            expected_revision=payload.expected_revision if payload else "",
            project_id=payload.project_id if payload else "",
            station=payload.station if payload else "",
            stations=payload.stations if payload else (),
            query=payload.query if payload else "",
            selected_row_ids=payload.selected_row_ids if payload else (),
        )
    except TracksideApBusinessSnapshotError as exc:
        _raise_snapshot_error(exc)
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.get(
    "/export/proposal",
    response_model=TracksideApBusinessExportProposalDTO,
    summary="获取轨旁 AP 业务导出建议文件名",
    dependencies=[Depends(require_feature("capability.trackside_ap.export"))],
)
def export_business_proposal(
    request: Request,
) -> TracksideApBusinessExportProposalDTO:
    try:
        return _application_service(request).get_trackside_ap_business_export_proposal(
            _site_id(request)
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.get(
    "/artifacts/{artifact_id}/download",
    response_class=FileResponse,
    summary="下载轨旁 AP 业务工作簿",
    responses={404: {"description": "Artifact 不存在或不属于当前局点"}},
    dependencies=[Depends(require_feature("capability.trackside_ap.export"))],
)
def download_business_artifact(request: Request, artifact_id: str) -> FileResponse:
    try:
        path, name = _application_service(request).open_trackside_ap_business_export(
            _site_id(request),
            artifact_id,
        )
        return FileResponse(path, filename=name)
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/base/export",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("capability.trackside_ap.base_io")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def export_base(
    request: Request,
    payload: TracksideApBaseExportRequestDTO,
) -> RailTransitTaskDTO:
    try:
        return _application_service(request).start_trackside_ap_base_export(
            _site_id(request),
            template=payload.template,
            rows=None if payload.rows is None else [row.model_dump() for row in payload.rows],
            issues=None if payload.issues is None else [row.model_dump() for row in payload.issues],
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.get(
    "/base/artifacts/{artifact_id}/download",
    response_class=FileResponse,
    dependencies=[Depends(require_feature("capability.trackside_ap.base_io"))],
)
def download_base_artifact(request: Request, artifact_id: str) -> FileResponse:
    try:
        path, name = _application_service(request).open_trackside_ap_base_export(
            _site_id(request), artifact_id
        )
        return FileResponse(path, filename=name)
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/base/rename-commands/export",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("capability.trackside_ap.base_io")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def export_rename_commands(
    request: Request,
    payload: TracksideApRenameCommandExportRequestDTO,
) -> RailTransitTaskDTO:
    try:
        return _application_service(request).start_trackside_ap_rename_command_export(
            _site_id(request),
            rows=None if payload.rows is None else [row.model_dump() for row in payload.rows],
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.get(
    "/base/rename-commands/artifacts/{artifact_id}/download",
    response_class=FileResponse,
    dependencies=[Depends(require_feature("capability.trackside_ap.base_io"))],
)
def download_rename_command_artifact(request: Request, artifact_id: str) -> FileResponse:
    try:
        path, name = _application_service(request).open_trackside_ap_rename_command_export(
            _site_id(request), artifact_id
        )
        return FileResponse(path, filename=name, media_type="text/plain; charset=utf-8")
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.get(
    "/plan",
    response_model=TracksideApPlanDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def plan(request: Request, response: Response) -> TracksideApPlanDTO:
    request_id = uuid.uuid4().hex
    started = time.perf_counter()
    path = str(request.url.path)
    site_id = ""
    app_logger.log_info(
        "trackside_ap_plan.request_started",
        (
            f"request_id={request_id} path={path} method={request.method} "
            f"backend_pid={os.getpid()} thread_id={threading.get_ident()}"
        ),
    )
    try:
        site_id = _site_id(request)
        service = _application_service(request)
        with map_api_errors(
            "轨旁 AP 规划数据库暂时不可读",
            structured_database_errors=True,
            database_context=lambda: {
                "request_id": request_id,
                "operation": "trackside_ap_plan_load",
                "route": path,
                "site": site_id,
                "database_path": str(request.app.state.paths.site_db_path(site_id)),
            },
        ):
            result = service.get_trackside_ap_plan(site_id, request_id=request_id)
        # Validate JSON serialization inside the controlled error boundary so a
        # malformed persisted row cannot terminate the response stream.
        payload = result.model_dump(mode="json")
        response.headers["X-Request-ID"] = request_id
        response.headers["X-NetConsole-Backend-PID"] = str(os.getpid())
        app_logger.log_info(
            "trackside_ap_plan.request_completed",
            (
                f"request_id={request_id} path={path} site_id={site_id} "
                f"backend_pid={os.getpid()} thread_id={threading.get_ident()} "
                f"status=200 rows={len(result.items)} json_bytes={len(str(payload).encode('utf-8'))} "
                f"duration_ms={(time.perf_counter() - started) * 1000:.2f}"
            ),
        )
        return result
    except RailTransitWebError as exc:
        _raise_plan_error(
            request_id,
            path,
            site_id,
            started,
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code=exc.code,
            message=str(exc),
            cause=exc,
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        _raise_plan_error(
            request_id,
            path,
            site_id,
            started,
            status_code=exc.status_code,
            code=str(detail.get("code") or "TRACKSIDE_AP_PLAN_REQUEST_INVALID"),
            message=str(detail.get("message") or detail or "轨旁 AP 规划请求失败"),
            cause=exc,
        )
    except Exception as exc:
        _raise_plan_error(
            request_id,
            path,
            site_id,
            started,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="TRACKSIDE_AP_PLAN_LOAD_FAILED",
            message="轨旁 AP 规划加载失败，请查看诊断信息。",
            cause=exc,
        )


@router.get(
    "/plan/online-status",
    response_model=TracksideApOnlineStatusDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def plan_online_status(
    request: Request,
    project_id: str = Query(default="", max_length=100),
) -> TracksideApOnlineStatusDTO:
    try:
        return _application_service(request).get_trackside_ap_online_status(
            _site_id(request),
            project_id=project_id,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.get(
    "/plan/online-status/excluded",
    response_model=TracksideApScopeExcludedPageDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def plan_online_status_excluded(
    request: Request,
    project_id: str = Query(default="", max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> TracksideApScopeExcludedPageDTO:
    try:
        return _application_service(request).list_trackside_ap_online_excluded(
            _site_id(request),
            project_id=project_id,
            page=page,
            page_size=page_size,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.get(
    "/plan/online-status/unmatched",
    response_model=TracksideApUnmatchedOnlinePageDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def plan_online_status_unmatched(
    request: Request,
    project_id: str = Query(default="", max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> TracksideApUnmatchedOnlinePageDTO:
    try:
        return _application_service(request).list_trackside_ap_online_unmatched(
            _site_id(request),
            project_id=project_id,
            page=page,
            page_size=page_size,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/plan/auto-group-preview",
    response_model=ApManagementVlanPreviewDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def preview_auto_group(
    request: Request,
    payload: ApManagementVlanAutoGroupRequestDTO,
) -> ApManagementVlanPreviewDTO:
    try:
        return _application_service(request).preview_trackside_ap_vlan_auto_group(
            _site_id(request),
            planning_mode=payload.planning_mode,
            auto_group_station_count=payload.auto_group_station_count,
            current=None if payload.current is None else payload.current.model_dump(),
            reallocation_policy=payload.reallocation_policy,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


def _preview_plan_change(
    request: Request,
    payload: ApManagementVlanPreviewRequestDTO,
) -> ApManagementVlanPreviewDTO:
    try:
        return _application_service(request).preview_trackside_ap_vlan_change(
            _site_id(request),
            proposed=payload.proposed.model_dump(),
            reallocation_policy=payload.reallocation_policy,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/plan/adjustment-preview",
    response_model=ApManagementVlanPreviewDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def preview_adjustment(
    request: Request,
    payload: ApManagementVlanPreviewRequestDTO,
) -> ApManagementVlanPreviewDTO:
    return _preview_plan_change(request, payload)


@router.post(
    "/plan/mode-impact-preview",
    response_model=ApManagementVlanPreviewDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def preview_mode_impact(
    request: Request,
    payload: ApManagementVlanPreviewRequestDTO,
) -> ApManagementVlanPreviewDTO:
    return _preview_plan_change(request, payload)


@router.post(
    "/plan/validate",
    response_model=ApManagementVlanPreviewDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def validate_plan(
    request: Request,
    payload: ApManagementVlanPreviewRequestDTO,
) -> ApManagementVlanPreviewDTO:
    return _preview_plan_change(request, payload)


@router.post(
    "/plan/address-preview",
    response_model=ApManagementVlanPreviewDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def preview_addresses(
    request: Request,
    payload: ApManagementVlanPreviewRequestDTO,
) -> ApManagementVlanPreviewDTO:
    return _preview_plan_change(request, payload)


@router.get(
    "/plan/effective-network",
    response_model=EffectiveManagementNetworkDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def effective_network(
    request: Request,
    station_id: str = Query(default="", max_length=100),
    ap_id: str = Query(default="", max_length=100),
) -> EffectiveManagementNetworkDTO:
    if not station_id and not ap_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="station_id 与 ap_id 至少填写一个",
        )
    try:
        return _application_service(
            request
        ).get_effective_trackside_ap_management_network(
            _site_id(request),
            station_id=station_id,
            ap_id=ap_id,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/plan/point-table-preview",
    response_model=TracksideApPointTablePreviewDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan"))],
)
def preview_point_table(
    request: Request,
    payload: ApManagementVlanPreviewRequestDTO,
) -> TracksideApPointTablePreviewDTO:
    try:
        return _application_service(request).preview_trackside_ap_point_table(
            _site_id(request),
            proposed=payload.proposed.model_dump(),
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/plan/import/preview",
    response_model=TracksideApPlanPreviewDTO,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan_write"))],
)
async def preview_plan_import(
    request: Request,
    file: UploadFile = File(...),
    duplicate_strategy: str = Form(default="replace", pattern="^(replace|skip|error)$"),
) -> TracksideApPlanPreviewDTO:
    content = await file.read(10 * 1024 * 1024 + 1)
    try:
        return await asyncio.to_thread(
            _application_service(request).preview_trackside_ap_plan,
            _site_id(request),
            file_name=file.filename or "trackside-plan.xlsx",
            content=content,
            duplicate_strategy=duplicate_strategy,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/plan/save",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("capability.trackside_ap.plan_write")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def save_plan(request: Request, payload: TracksideApPlanWriteRequestDTO) -> RailTransitTaskDTO:
    try:
        return _application_service(request).start_trackside_ap_plan_save(
            _site_id(request),
            rows=[row.model_dump() for row in payload.rows],
            draft=None if payload.draft is None else payload.draft.model_dump(),
            expected_revision=payload.expected_revision,
            reallocation_policy=payload.reallocation_policy,
            explicit_confirmation=payload.explicit_confirmation,
            audit=payload.audit,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/plan/export",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan_export"))],
)
def export_plan(request: Request, payload: TracksideApPlanExportRequestDTO) -> RailTransitTaskDTO:
    try:
        return _application_service(request).start_trackside_ap_plan_export(
            _site_id(request),
            template=payload.template,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.get(
    "/plan/artifacts/{artifact_id}/download",
    response_class=FileResponse,
    dependencies=[Depends(require_feature("capability.trackside_ap.plan_export"))],
)
def download_plan_artifact(request: Request, artifact_id: str) -> FileResponse:
    try:
        path, name = _application_service(request).open_trackside_ap_plan_export(
            _site_id(request),
            artifact_id,
        )
        return FileResponse(path, filename=name)
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/update",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("capability.trackside_ap.update")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def update(request: Request, payload: TracksideApUpdateRequestDTO) -> RailTransitTaskDTO:
    try:
        return _application_service(request).start_trackside_ap_update(
            _site_id(request),
            station=payload.station,
            ap_uuid=payload.ap_uuid,
            ap_mac=payload.ap_mac,
            ap_name=payload.ap_name,
            concurrency=payload.concurrency,
        )
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.get(
    "/tasks/{task_id}",
    response_model=RailTransitTaskDTO,
    dependencies=[Depends(require_feature("capability.rail_transit.task_control"))],
)
def task(request: Request, task_id: str) -> RailTransitTaskDTO:
    try:
        result = _application_service(request).get_task(_site_id(request), task_id)
        if result.action not in _ACTIONS:
            raise RailTransitWebError("TASK_NOT_FOUND", "轨旁 AP 任务不存在")
        return result
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/tasks/{task_id}/cancel",
    response_model=RailTransitTaskDTO,
    dependencies=[Depends(require_feature("capability.rail_transit.task_control"))],
)
def cancel_task(request: Request, task_id: str) -> RailTransitTaskDTO:
    try:
        task(request, task_id)
        return _application_service(request).cancel_task(_site_id(request), task_id)
    except RailTransitWebError as exc:
        _raise_error(exc)


@router.post(
    "/tasks/recover",
    response_model=list[RailTransitTaskDTO],
    dependencies=[Depends(require_feature("capability.rail_transit.task_control"))],
)
def recover_tasks(request: Request) -> list[RailTransitTaskDTO]:
    try:
        return [
            item
            for item in _application_service(request).recover_tasks(_site_id(request))
            if item.action in _ACTIONS
        ]
    except RailTransitWebError as exc:
        _raise_error(exc)


def _raise_error(exc: RailTransitWebError) -> None:
    status_code = {
        "TASK_NOT_FOUND": status.HTTP_404_NOT_FOUND,
        "ARTIFACT_INVALID": status.HTTP_404_NOT_FOUND,
        "SWITCH_DEVICE_NOT_FOUND": status.HTTP_404_NOT_FOUND,
        "BLOCKED_ON_TASK_WINDOW": status.HTTP_503_SERVICE_UNAVAILABLE,
    }.get(exc.code, status.HTTP_422_UNPROCESSABLE_ENTITY)
    raise HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)}) from exc


def _raise_snapshot_error(exc: TracksideApBusinessSnapshotError) -> NoReturn:
    status_code = (
        status.HTTP_503_SERVICE_UNAVAILABLE
        if exc.code == "TRACKSIDE_AP_SNAPSHOT_UNSTABLE"
        else status.HTTP_409_CONFLICT
    )
    raise HTTPException(
        status_code=status_code,
        detail={"code": exc.code, "message": str(exc)},
    ) from exc


def _raise_plan_error(
    request_id: str,
    path: str,
    site_id: str,
    started: float,
    *,
    status_code: int,
    code: str,
    message: str,
    cause: BaseException,
) -> NoReturn:
    original_message = app_logger.sanitize_detail(str(cause))
    safe_traceback = app_logger.sanitize_detail(traceback.format_exc())
    app_logger.log_error(
        "trackside_ap_plan.request_failed",
        (
            f"request_id={request_id} path={path} site_id={site_id} "
            f"backend_pid={os.getpid()} thread_id={threading.get_ident()} "
            f"status={status_code} code={code} exception_type={cause.__class__.__name__} "
            f"message={original_message} duration_ms={(time.perf_counter() - started) * 1000:.2f} "
            f"traceback={safe_traceback}"
        ),
    )
    raise HTTPException(
        status_code=status_code,
        detail={
            "code": code,
            "message": message,
            "request_id": request_id,
            "path": path,
            "status": status_code,
            "details": {
                "site_id": site_id,
                "exception_type": cause.__class__.__name__,
                "original_message": original_message,
            },
        },
        headers={
            "X-Request-ID": request_id,
            "X-NetConsole-Backend-PID": str(os.getpid()),
        },
    ) from cause


__all__ = ["router"]
