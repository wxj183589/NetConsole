from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
from threading import Event, Lock
from typing import Literal, TypeVar

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool

from netconsole.application.rail_transit.mesh_bundle_application_service import (
    MeshBundleApplicationError,
    MeshBundleApplicationService,
)
from netconsole.application.rail_transit.mesh_local_scan_application_service import (
    MeshLocalScanApplicationService,
)
from netconsole.application.rail_transit.web_application_service import RailTransitWebApplicationService, RailTransitWebError
from netconsole.backend.api.error_mapping import map_api_errors
from netconsole.backend.api.feature_access import require_feature
from netconsole.core import app_logger
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.mesh_write_authority import expected_mesh_authorization_token
from netconsole.backend.api.online_mr_control_router import require_local_desktop_session
from netconsole.services.site_manager import SiteManager
from netconsole.models.api.mesh_analysis import (
    MeshAnalysisSessionDetailDTO,
    MeshApCoverageAuditDTO,
    MeshApCoverageAuditRequestDTO,
    MeshAnalysisParamsDTO,
    MeshAnalysisParamsSaveRequestDTO,
    MeshAnalysisSessionPageDTO,
    MeshAnalysisOverviewDTO,
    MeshAnalysisSummaryDTO,
    MeshActiveBuildOrderPageDTO,
    MeshAnomalyPageDTO,
    MeshApStatisticsPageDTO,
    MeshBundleImportRequestDTO,
    MeshBundlePreviewDTO,
    MeshImportContextPrepareDTO,
    MeshImportContextDTO,
    MeshLocalScanImportRequestDTO,
    MeshLocalScanIgnoreRequestDTO,
    MeshLocalScanOpenResultDTO,
    MeshLocalScanResultDTO,
    MeshLocalScanStartDTO,
    MeshLinkDetailExportRequestDTO,
    MeshRawLinkExportRequestDTO,
    MeshChannelBusyPageDTO,
    MeshCounterDeltaPageDTO,
    MeshDataSourceDTO,
    MeshDesktopLocationDTO,
    MeshLinkPageDTO,
    MeshPathChartDTO,
    MeshParseIssuePageDTO,
    MeshProfileCreateRequestDTO,
    MeshProfileDTO,
    MeshRawTailDTO,
    MeshRebuildRequestDTO,
    MeshReportRequestDTO,
    MeshRatePageDTO,
    MeshReportArtifactDTO,
    MeshArtifactDeleteRequestDTO,
    MeshArtifactDeleteResultDTO,
    MeshMaintenanceRequestDTO,
    MeshSourceDeleteRequestDTO,
    MeshSourcesDeleteRequestDTO,
    MeshRssiDTO,
    MeshSwitchEventPageDTO,
    MeshTracksideSignalChartDTO,
    MeshTimelineDTO,
)
from netconsole.models.api.rail_transit_web import RailTransitTaskDTO
from netconsole.services.rail_transit.mesh_analysis_query_service import (
    MeshAnalysisPayloadLimitError,
    MeshAnalysisQueryError,
    MeshChartQueryCancelled,
    MeshAnalysisQueryService,
    MeshAnalysisTimeRangeError,
)
from netconsole.models.api.mesh_legacy import (
    LegacyMeshV1ReplayPageDTO,
    LegacyMeshV1SessionPageDTO,
    LegacyMeshV1SummaryDTO,
)
from netconsole.services.rail_transit.legacy_mesh_v1_application_service import (
    LegacyMeshV1ApplicationService,
    LegacyMeshV1QueryCancelled,
    LegacyMeshV1QueryError,
)
from netconsole.services.rail_transit.mesh_ap_coverage_audit_service import (
    MeshApCoverageAuditError,
)
from netconsole.services.mesh_chart_payload import MeshChartSelectionLimitError
from netconsole.services.mesh_local_scan_service import MeshLocalScanError


router = APIRouter(prefix="/rail-transit/mesh-analysis", tags=["rail-transit-mesh-analysis"])
logger = logging.getLogger(__name__)
_LEGACY_SERVICE_LOCK = Lock()
T = TypeVar("T")


def _service(request: Request) -> MeshAnalysisQueryService:
    return request.app.state.mesh_analysis_query_service


def _legacy_v1_service(request: Request) -> LegacyMeshV1ApplicationService:
    service = getattr(request.app.state, "legacy_mesh_v1_application_service", None)
    if service is not None:
        return service
    paths = getattr(request.app.state, "paths", None)
    if paths is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="旧 MESH v1 历史读取未接线")
    with _LEGACY_SERVICE_LOCK:
        service = getattr(request.app.state, "legacy_mesh_v1_application_service", None)
        if service is None:
            service = LegacyMeshV1ApplicationService(paths)
            request.app.state.legacy_mesh_v1_application_service = service
    return service


def _rail_service(request: Request) -> RailTransitWebApplicationService:
    service = getattr(request.app.state, "rail_transit_web_application_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="轨交 Web 服务未接线")
    return service


@router.post(
    "/ap-coverage/audit",
    response_model=MeshApCoverageAuditDTO,
    summary="核查两个已解析 MESH 来源中的轨旁 AP 覆盖",
    dependencies=[Depends(require_feature("capability.mesh.coverage_audit"))],
)
def audit_ap_coverage(
    request: Request,
    payload: MeshApCoverageAuditRequestDTO,
) -> MeshApCoverageAuditDTO:
    try:
        return _service(request).audit_ap_coverage(
            _current_site_id(request), payload.session_ids
        )
    except MeshApCoverageAuditError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "MESH_AP_COVERAGE_INVALID", "message": str(exc)},
        ) from exc


@router.post(
    "/ap-coverage/export",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    summary="导出双来源 MESH AP 覆盖核查结果",
    dependencies=[
        Depends(require_feature("capability.mesh.coverage_audit")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def export_ap_coverage(
    request: Request,
    payload: MeshApCoverageAuditRequestDTO,
) -> RailTransitTaskDTO:
    try:
        return _rail_service(request).start_mesh_ap_coverage_export(
            _current_site_id(request), session_ids=payload.session_ids
        )
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.get(
    "/ap-coverage/artifacts/{artifact_id}/download",
    response_class=FileResponse,
    dependencies=[Depends(require_feature("capability.mesh.coverage_audit"))],
)
def download_ap_coverage_export(request: Request, artifact_id: str) -> FileResponse:
    try:
        path, name = _rail_service(request).open_mesh_ap_coverage_export(
            _current_site_id(request), artifact_id
        )
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    return FileResponse(path, filename=name)


def _bundle_service(request: Request) -> MeshBundleApplicationService:
    service = getattr(request.app.state, "mesh_bundle_application_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="MESH ZIP 导入服务未接线")
    return service


def _local_scan_service(request: Request) -> MeshLocalScanApplicationService:
    service = getattr(request.app.state, "mesh_local_scan_application_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="MESH 本地扫描服务未接线")
    return service


def _current_site_id(request: Request) -> str:
    return request.app.state.online_mr_api_facade.current_site_id()


_MESH_MUTATION_CONFLICT_CODES = frozenset(
    {
        "MESH_SOURCE_TASK_RUNNING",
        "TASK_RESOURCE_BUSY",
        "MESH_PRODUCTION_AUTHORITY_REQUIRED",
        "MESH_SOURCE_PLAN_STALE",
        "MESH_SOURCE_PLAN_DIGEST_INVALID",
    }
)


def _mesh_mutation_status_code(error: RailTransitWebError) -> int:
    if error.code.endswith("NOT_FOUND"):
        return status.HTTP_404_NOT_FOUND
    if error.code in _MESH_MUTATION_CONFLICT_CODES:
        return status.HTTP_409_CONFLICT
    return status.HTTP_422_UNPROCESSABLE_ENTITY


def _site_id(request: Request, supplied: str) -> str:
    value = supplied or _service(request).current_site_id()
    try:
        return SiteManager(request.app.state.paths).validate_site_name(value)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="局点标识无效") from exc


def _desktop(request: Request) -> None:
    if (
        request.app.state.runtime_mode is not RuntimeMode.DESKTOP
        or request.url.hostname != "127.0.0.1"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="该功能仅在 NetConsole Electron 桌面端可用。",
        )


def _gui_production_authorization(request: Request, operation: str) -> str:
    """Mint an internal MESH capability only for an authenticated Electron call."""

    environment = getattr(request.app.state, "data_environment", None)
    if not bool(getattr(environment, "is_production", False)):
        return ""
    _desktop(request)
    require_local_desktop_session(request)
    try:
        return expected_mesh_authorization_token(operation)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="MESH GUI 操作能力未正确注册",
        ) from exc


def _query(callback: Callable[[], T]) -> T:
    from netconsole.services.mesh_business_statistics import MeshBusinessParamsError

    with map_api_errors("Mesh 分析结果暂时不可读取"):
        try:
            return callback()
        except (MeshAnalysisTimeRangeError, MeshBusinessParamsError) as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        except (MeshAnalysisPayloadLimitError, MeshChartSelectionLimitError) as exc:
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)) from exc
        except MeshAnalysisQueryError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


async def _query_until_disconnect(
    request: Request, callback: Callable[[Callable[[], bool]], T]
) -> T | Response:
    cancel = Event()

    async def watch_disconnect() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass
        cancel.set()

    watcher = asyncio.create_task(watch_disconnect())
    try:
        return await run_in_threadpool(_query, lambda: callback(cancel.is_set))
    except MeshChartQueryCancelled:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    finally:
        cancel.set()
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


def _raise_bundle_error(exc: MeshBundleApplicationError) -> None:
    if exc.code in {"ARCHIVE_TOO_LARGE", "MEMBER_TOO_LARGE", "EXPANDED_SIZE_EXCEEDED"}:
        status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    elif exc.code == "PREVIEW_NOT_FOUND":
        status_code = status.HTTP_404_NOT_FOUND
    elif exc.code == "PREVIEW_EXPIRED":
        status_code = status.HTTP_410_GONE
    elif exc.code in {"IMPORT_BUSY", "ARCHIVE_CONFLICT", "PREVIEW_CACHE_FULL"}:
        status_code = status.HTTP_409_CONFLICT
    elif exc.code in {"JOB_START_FAILED", "MESH_IMPORT_CONTEXT_PREPARE_FAILED"}:
        status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    else:
        status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    raise HTTPException(
        status_code=status_code,
        detail={"code": exc.code, "message": str(exc), "details": exc.details},
    ) from exc


def _raise_local_scan_error(exc: MeshLocalScanError) -> None:
    if exc.code in {"SCAN_NOT_FOUND", "CANDIDATE_NOT_FOUND"}:
        status_code = status.HTTP_404_NOT_FOUND
    elif exc.code in {"JOB_START_FAILED", "DESKTOP_ACTION_UNAVAILABLE"}:
        status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    elif exc.code in {"SOURCE_CHANGED"}:
        status_code = status.HTTP_409_CONFLICT
    else:
        status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    raise HTTPException(
        status_code=status_code,
        detail={"code": exc.code, "message": str(exc)},
    ) from exc


@router.get("/summary", response_model=MeshAnalysisSummaryDTO)
def summary(request: Request, site_id: str = Query(default="", max_length=100)) -> MeshAnalysisSummaryDTO:
    return _query(lambda: _service(request).get_summary(_site_id(request, site_id)))


@router.get("/profiles", response_model=list[MeshProfileDTO])
def profiles(request: Request) -> list[MeshProfileDTO]:
    return _query(lambda: _service(request).list_profiles(_current_site_id(request)))


@router.post(
    "/import-context/prepare",
    response_model=MeshImportContextPrepareDTO,
    summary="根据当前局点正式车载 MR 准备 MESH 导入上下文",
)
def prepare_import_context(request: Request) -> MeshImportContextPrepareDTO:
    service = getattr(request.app.state, "mesh_bundle_application_service", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "MESH_IMPORT_CONTEXT_SERVICE_UNAVAILABLE",
                "message": "MESH 导入上下文服务未就绪",
                "details": {"stage": "application_state"},
            },
        )
    try:
        return MeshImportContextPrepareDTO.model_validate(
            service.prepare_import_context(_current_site_id(request))
        )
    except MeshBundleApplicationError as exc:
        _raise_bundle_error(exc)
    except Exception as exc:
        logger.exception("MESH 导入上下文请求处理失败")
        app_logger.log_error(
            "MESH_IMPORT_CONTEXT_PREPARE_FAILED",
            f"stage=request_context error_type={type(exc).__name__}",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "MESH_IMPORT_CONTEXT_PREPARE_FAILED",
                "message": "MESH 导入上下文准备失败",
                "details": {"stage": "request_context"},
            },
        ) from exc


@router.get(
    "/import-context",
    response_model=MeshImportContextDTO,
    summary="读取 MESH 导入所需的轻量身份上下文",
)
def import_context(request: Request) -> MeshImportContextDTO:
    try:
        return MeshImportContextDTO.model_validate(
            _bundle_service(request).get_import_context(_current_site_id(request)),
            from_attributes=True,
        )
    except MeshBundleApplicationError as exc:
        _raise_bundle_error(exc)


@router.post(
    "/profiles",
    response_model=MeshProfileDTO,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_feature("capability.mesh.import"))],
)
def create_profile(request: Request, payload: MeshProfileCreateRequestDTO) -> MeshProfileDTO:
    try:
        profile = _rail_service(request).create_mesh_profile(
            _current_site_id(request),
            display_name=payload.display_name,
            linked_mr_id=payload.linked_mr_id,
            notes=payload.notes,
        )
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=(
                status.HTTP_409_CONFLICT
                if exc.code in {"PROFILE_CONFLICT", "PROFILE_ALREADY_LINKED"}
                else status.HTTP_422_UNPROCESSABLE_ENTITY
            ),
            detail={"code": exc.code, "message": str(exc), "details": exc.details},
        ) from exc
    return MeshProfileDTO.model_validate(profile, from_attributes=True)


@router.post(
    "/import-preview",
    response_model=MeshBundlePreviewDTO,
    summary="统一预览 ZIP、LOG、GZ 或文件夹中的 MESH 日志",
    dependencies=[Depends(require_feature("capability.mesh.import"))],
)
async def preview_import(
    request: Request,
    files: list[UploadFile] = File(...),
) -> MeshBundlePreviewDTO:
    try:
        payload = await asyncio.to_thread(
            _bundle_service(request).preview_files,
            _current_site_id(request),
            [(file.filename or "", file.file) for file in files],
        )
    except MeshBundleApplicationError as exc:
        _raise_bundle_error(exc)
    finally:
        for file in files:
            await file.close()
    return MeshBundlePreviewDTO.model_validate(payload)


@router.post(
    "/bundles/preview",
    response_model=MeshBundlePreviewDTO,
    summary="安全预览 MESH ZIP 并生成映射确认令牌",
    responses={
        413: {"description": "ZIP 本体、成员或解压总量超过安全上限"},
        422: {"description": "ZIP 结构、成员类型、压缩比或文件格式无效"},
    },
    dependencies=[Depends(require_feature("capability.mesh.import"))],
)
async def preview_bundle(
    request: Request,
    file: UploadFile = File(...),
) -> MeshBundlePreviewDTO:
    try:
        payload = await asyncio.to_thread(
            _bundle_service(request).preview_bundle,
            _current_site_id(request),
            file_name=file.filename or "",
            source=file.file,
        )
    except MeshBundleApplicationError as exc:
        _raise_bundle_error(exc)
    finally:
        await file.close()
    return MeshBundlePreviewDTO.model_validate(payload)


@router.post(
    "/bundles/import",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    summary="确认 MESH ZIP 映射并提交独立后台导入任务",
    responses={
        404: {"description": "预览令牌不存在"},
        409: {"description": "导入任务冲突或预览缓存已满"},
        410: {"description": "预览令牌已过期"},
        422: {"description": "人工映射不完整或无效"},
        503: {"description": "Job Center 暂时不可用"},
    },
    dependencies=[
        Depends(require_feature("capability.mesh.import")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def import_bundle(
    request: Request,
    payload: MeshBundleImportRequestDTO,
) -> RailTransitTaskDTO:
    try:
        return _bundle_service(request).start_import(
            _current_site_id(request),
            preview_id=payload.preview_id,
            mappings=[mapping.model_dump() for mapping in payload.mappings],
            explicit_confirmation=payload.explicit_confirmation,
        )
    except MeshBundleApplicationError as exc:
        _raise_bundle_error(exc)


@router.post(
    "/local-scans",
    response_model=MeshLocalScanStartDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("capability.mesh.import")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def start_local_scan(request: Request) -> MeshLocalScanStartDTO:
    try:
        return MeshLocalScanStartDTO.model_validate(
            _local_scan_service(request).start_scan(_current_site_id(request))
        )
    except MeshLocalScanError as exc:
        _raise_local_scan_error(exc)


@router.get(
    "/local-scans/{scan_id}",
    response_model=MeshLocalScanResultDTO,
    dependencies=[Depends(require_feature("capability.mesh.import"))],
)
def local_scan_result(request: Request, scan_id: str) -> MeshLocalScanResultDTO:
    try:
        return MeshLocalScanResultDTO.model_validate(
            _local_scan_service(request).get_scan(_current_site_id(request), scan_id)
        )
    except MeshLocalScanError as exc:
        _raise_local_scan_error(exc)


@router.post(
    "/local-scans/{scan_id}/import",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("capability.mesh.import")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def import_local_scan(
    request: Request,
    scan_id: str,
    payload: MeshLocalScanImportRequestDTO,
) -> RailTransitTaskDTO:
    try:
        return _local_scan_service(request).start_import(
            _current_site_id(request),
            scan_id,
            [item.model_dump() for item in payload.mappings],
            explicit_confirmation=payload.explicit_confirmation,
        )
    except MeshLocalScanError as exc:
        _raise_local_scan_error(exc)


@router.post(
    "/local-scans/{scan_id}/ignore",
    response_model=MeshLocalScanResultDTO,
    dependencies=[Depends(require_feature("capability.mesh.import"))],
)
def ignore_local_scan(
    request: Request,
    scan_id: str,
    payload: MeshLocalScanIgnoreRequestDTO,
) -> MeshLocalScanResultDTO:
    try:
        return MeshLocalScanResultDTO.model_validate(
            _local_scan_service(request).ignore_candidates(
                _current_site_id(request), scan_id, payload.candidate_ids
            )
        )
    except MeshLocalScanError as exc:
        _raise_local_scan_error(exc)


@router.post(
    "/local-scans/{scan_id}/candidates/{candidate_id}/open-directory",
    response_model=MeshLocalScanOpenResultDTO,
    dependencies=[Depends(require_feature("capability.mesh.import"))],
)
def open_local_scan_candidate_directory(
    request: Request,
    scan_id: str,
    candidate_id: str,
) -> MeshLocalScanOpenResultDTO:
    try:
        return MeshLocalScanOpenResultDTO.model_validate(
            _local_scan_service(request).open_candidate_directory(
                _current_site_id(request), scan_id, candidate_id
            )
        )
    except MeshLocalScanError as exc:
        _raise_local_scan_error(exc)


@router.get("/sessions", response_model=MeshAnalysisSessionPageDTO)
def sessions(
    request: Request,
    site_id: str = Query(default="", max_length=100),
    train: str = Query(default="", max_length=100),
    mr_name: str = Query(default="", max_length=100),
    mr_role: str = Query(default="", max_length=20),
    mr_roles: list[str] = Query(default=[], max_length=10),
    source_type: str = Query(default="", max_length=50),
    analysis_status: str = Query(default="", max_length=50),
    has_warning: bool | None = None,
    has_warning_values: list[bool] = Query(default=[], max_length=2),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    query: str = Query(default="", max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    sort_by: str = Query(default="analysis_time", pattern="^(analysis_time|mr_name|link_record_count)$"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
) -> MeshAnalysisSessionPageDTO:
    return _query(
        lambda: _service(request).list_analysis_sessions(
            _site_id(request, site_id),
            train=train,
            mr_name=mr_name,
            mr_role=mr_role,
            mr_roles=mr_roles,
            source_type=source_type,
            analysis_status=analysis_status,
            has_warning=has_warning,
            has_warning_values=has_warning_values,
            time_from=time_from,
            time_to=time_to,
            query=query,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    )


@router.get("/overview", response_model=MeshAnalysisOverviewDTO)
def overview(
    request: Request,
    site_id: str = Query(default="", max_length=100),
    train: str = Query(default="", max_length=100),
    mr_name: str = Query(default="", max_length=100),
    mr_role: str = Query(default="", max_length=20),
    mr_roles: list[str] = Query(default=[], max_length=10),
    source_type: str = Query(default="", max_length=50),
    analysis_status: str = Query(default="", max_length=50),
    has_warning: bool | None = None,
    has_warning_values: list[bool] = Query(default=[], max_length=2),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    query: str = Query(default="", max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    sort_by: str = Query(default="analysis_time", pattern="^(analysis_time|mr_name|link_record_count)$"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
) -> MeshAnalysisOverviewDTO:
    selected_site = _site_id(request, site_id)
    service = _service(request)
    return _query(
        lambda: MeshAnalysisOverviewDTO(
            summary=service.get_summary(selected_site),
            sessions=service.list_analysis_sessions(
                selected_site,
                train=train,
                mr_name=mr_name,
                mr_role=mr_role,
                mr_roles=mr_roles,
                source_type=source_type,
                analysis_status=analysis_status,
                has_warning=has_warning,
                has_warning_values=has_warning_values,
                time_from=time_from,
                time_to=time_to,
                query=query,
                page=page,
                page_size=page_size,
                sort_by=sort_by,
                sort_order=sort_order,
            ),
        )
    )


@router.get("/legacy-v1/summary", response_model=LegacyMeshV1SummaryDTO)
def legacy_v1_summary(request: Request) -> LegacyMeshV1SummaryDTO:
    try:
        return _legacy_v1_service(request).summary(_current_site_id(request))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.get("/legacy-v1/sessions", response_model=LegacyMeshV1SessionPageDTO)
async def legacy_v1_sessions(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    start_time: str = Query(default="", max_length=64),
    end_time: str = Query(default="", max_length=64),
    query: str = Query(default="", max_length=200),
) -> LegacyMeshV1SessionPageDTO | Response:
    cancel = Event()

    async def watch_disconnect() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass
        cancel.set()

    watcher = asyncio.create_task(watch_disconnect())
    try:
        service = _legacy_v1_service(request)
        site_id = _current_site_id(request)
        return await run_in_threadpool(
            lambda: service.list_sessions(
                site_id,
                page=page,
                page_size=page_size,
                start_time=start_time,
                end_time=end_time,
                query=query,
                should_cancel=cancel.is_set,
            )
        )
    except LegacyMeshV1QueryCancelled:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except LegacyMeshV1QueryError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    finally:
        cancel.set()
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


@router.get("/legacy-v1/sessions/{session_ref}/replay", response_model=LegacyMeshV1ReplayPageDTO)
async def legacy_v1_replay(
    request: Request,
    session_ref: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    start_time: str = Query(default="", max_length=64),
    end_time: str = Query(default="", max_length=64),
) -> LegacyMeshV1ReplayPageDTO | Response:
    cancel = Event()

    async def watch_disconnect() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass
        cancel.set()

    watcher = asyncio.create_task(watch_disconnect())
    try:
        service = _legacy_v1_service(request)
        site_id = _current_site_id(request)
        return await run_in_threadpool(
            lambda: service.replay(
                site_id,
                session_ref,
                page=page,
                page_size=page_size,
                start_time=start_time,
                end_time=end_time,
                should_cancel=cancel.is_set,
            )
        )
    except LegacyMeshV1QueryCancelled:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except LegacyMeshV1QueryError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    finally:
        cancel.set()
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


@router.get("/sessions/{session_id}", response_model=MeshAnalysisSessionDetailDTO)
def session_detail(request: Request, session_id: str, site_id: str = Query(default="", max_length=100)) -> MeshAnalysisSessionDetailDTO:
    return _query(lambda: _service(request).get_analysis_session(_site_id(request, site_id), session_id))


@router.get("/sessions/{session_id}/parse-issues", response_model=MeshParseIssuePageDTO)
def parse_issues(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    severity: str = Query(default="", max_length=20),
    issue_type: str = Query(default="", max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=1_000),
) -> MeshParseIssuePageDTO:
    return _query(lambda: _service(request).list_parse_issues(_site_id(request, site_id), session_id, page=page, page_size=page_size, severity=severity, issue_type=issue_type))


@router.get("/sessions/{session_id}/links", response_model=MeshLinkPageDTO)
async def links(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    peer_ap_name: str = Query(default="", max_length=100),
    peer_ap_mac: str = Query(default="", max_length=50),
    station: str = Query(default="", max_length=100),
    section: str = Query(default="", max_length=100),
    line_side: str = Query(default="", max_length=50),
    link_role: str = Query(default="", pattern="^(|ACTIVE|STANDBY)$"),
    link_roles: list[str] = Query(default=[], max_length=2),
    event_type: str = Query(default="", max_length=50),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    has_warning: bool | None = None,
    has_warning_values: list[bool] = Query(default=[], max_length=2),
    query: str = Query(default="", max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=1_000),
    sort_by: str = Query(default="timestamp", pattern="^(timestamp|rssi|peer_ap_name)$"),
    sort_order: str = Query(default="asc", pattern="^(asc|desc)$"),
    radio: int | None = Query(default=None, ge=1, le=64),
    exact_ap: bool = False,
    metric_group: str = Query(default="", pattern="^(|rssi|cpu|memory|busy|rate|noise|tx_des_free_cnt|counters)$"),
    nearest_time: str = Query(default="", max_length=40),
    max_points: int = Query(default=1000, ge=100, le=2000),
    include_zero: bool = False,
    raw_samples: bool = False,
    include_context: bool = False,
    raw_max_rows: int = Query(default=50_000, ge=100, le=100_000),
    exclude_depot: bool = False,
    exclude_parking: bool = False,
    mesh_trace: bool = False,
    mesh_operation_id: str = Query(default="", max_length=100),
) -> MeshLinkPageDTO | Response:
    def read_links(should_cancel: Callable[[], bool] | None = None) -> MeshLinkPageDTO:
        return _service(request).list_link_details(
            _site_id(request, site_id),
            session_id,
            peer_ap_name=peer_ap_name,
            peer_ap_mac=peer_ap_mac,
            station=station,
            section=section,
            line_side=line_side,
            link_role=link_role,
            link_roles=link_roles,
            event_type=event_type,
            time_from=time_from,
            time_to=time_to,
            has_warning=has_warning,
            has_warning_values=has_warning_values,
            query=query,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            radio=radio,
            exact_ap=exact_ap,
            metric_group=metric_group,
            nearest_time=nearest_time,
            max_points=max_points,
            include_zero=include_zero,
            raw_samples=raw_samples,
            include_context=include_context,
            raw_max_rows=raw_max_rows,
            exclude_depot=exclude_depot,
            exclude_parking=exclude_parking,
            trace=mesh_trace,
            operation_id=mesh_operation_id,
            should_cancel=should_cancel,
        )

    if raw_samples:
        return await _query_until_disconnect(request, read_links)
    return await run_in_threadpool(_query, read_links)


@router.get("/sessions/{session_id}/timeline", response_model=MeshTimelineDTO)
def timeline(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    limit: int = Query(default=2_000, ge=1, le=5_000),
) -> MeshTimelineDTO:
    return _query(lambda: _service(request).get_link_timeline(_site_id(request, site_id), session_id, time_from=time_from, time_to=time_to, limit=limit))


@router.get("/sessions/{session_id}/switch-events", response_model=MeshSwitchEventPageDTO)
def switch_events(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    event_type: str = Query(default="", max_length=50),
    radio: int | None = Query(default=None, ge=1, le=64),
    radios: list[int] = Query(default=[], max_length=8),
    result_filter: str = Query(
        default="",
        pattern="^(|normal|short|pingpong)$",
    ),
    result_filters: list[str] = Query(default=[], max_length=3),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
) -> MeshSwitchEventPageDTO:
    return _query(
        lambda: _service(request).list_switch_events(
            _site_id(request, site_id),
            session_id,
            event_type=event_type,
            radio=radio,
            radios=radios,
            switch_result=result_filter,
            switch_results=result_filters,
            time_from=time_from,
            time_to=time_to,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/sessions/{session_id}/rssi", response_model=MeshRssiDTO)
def rssi(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    max_points: int = Query(default=1_000, ge=10, le=2_000),
) -> MeshRssiDTO:
    return _query(lambda: _service(request).get_rssi_statistics(_site_id(request, site_id), session_id, time_from=time_from, time_to=time_to, max_points=max_points))


@router.get("/sessions/{session_id}/channel-busy", response_model=MeshChannelBusyPageDTO)
def channel_busy(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    max_points: int = Query(default=1_000, ge=10, le=2_000),
) -> MeshChannelBusyPageDTO:
    return _query(lambda: _service(request).get_channel_busy(_site_id(request, site_id), session_id, time_from=time_from, time_to=time_to, max_points=max_points))


@router.get(
    "/sessions/{session_id}/rate-series",
    response_model=MeshRatePageDTO,
    summary="读取 MESH 本端与对端 Rate 原始序列",
)
def rate_series(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    max_points: int = Query(default=1_000, ge=10, le=2_000),
) -> MeshRatePageDTO:
    return _query(
        lambda: _service(request).get_rate_series(
            _site_id(request, site_id),
            session_id,
            time_from=time_from,
            time_to=time_to,
            max_points=max_points,
        )
    )


@router.get(
    "/sessions/{session_id}/active-build-order",
    response_model=MeshActiveBuildOrderPageDTO,
    summary="读取正式主链路建链顺序",
    responses={404: {"description": "分析会话或 compact v3 结果不存在"}},
)
def active_build_order(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    radio: int | None = Query(default=None, ge=1, le=64),
    radios: list[int] = Query(default=[], max_length=8),
    peer: str = Query(default="", max_length=100),
    station: str = Query(default="", max_length=100),
    build_result: str = Query(default="", max_length=50),
    build_results: list[str] = Query(default=[], max_length=10),
    pingpong_only: bool = False,
    include_zero: bool = False,
    exclude_depot: bool = False,
    exclude_parking: bool = False,
    link_role: str = Query(default="", pattern="^(|ACTIVE|STANDBY)$"),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=1_000),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    mesh_trace: bool = False,
    mesh_operation_id: str = Query(default="", max_length=100),
) -> MeshActiveBuildOrderPageDTO:
    return _query(
        lambda: _service(request).list_active_build_order(
            _site_id(request, site_id),
            session_id,
            radio=radio,
            radios=radios,
            peer=peer,
            station=station,
            build_result=build_result,
            build_results=build_results,
            pingpong_only=pingpong_only,
            include_zero=include_zero,
            exclude_depot=exclude_depot,
            exclude_parking=exclude_parking,
            link_role=link_role,
            time_from=time_from,
            time_to=time_to,
            page=page,
            page_size=page_size,
            sort_order=sort_order,
            trace=mesh_trace,
            operation_id=mesh_operation_id,
        )
    )


@router.get(
    "/sessions/{session_id}/charts/active-path",
    response_model=MeshPathChartDTO,
    summary="读取全 ACTIVE 主链路动态图数据",
    responses={
        404: {"description": "分析会话或 compact v3 结果不存在"},
        413: {"description": "关键点、链路点或响应体超过图表安全上限"},
        422: {"description": "时间范围无效"},
    },
)
def active_path_chart(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    radio: int | None = Query(default=None, ge=1, le=64),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    view_mode: Literal["overview", "window"] | None = Query(default=None),
    resolution_mode: Literal["full", "high", "overview"] = Query(default="overview"),
    max_points: int = Query(default=1_000, ge=10, le=20_000),
    include_peer: bool = Query(default=True),
    include_standby_context: bool = Query(default=True),
    include_events: bool = Query(default=True),
    include_station_band: bool = Query(default=True),
) -> MeshPathChartDTO:
    return _query(
        lambda: _service(request).get_active_path_chart(
            _site_id(request, site_id),
            session_id,
            radio=radio,
            time_from=time_from,
            time_to=time_to,
            view_mode=view_mode,
            resolution_mode=resolution_mode,
            max_points=max_points,
            include_peer=include_peer,
            include_standby_context=include_standby_context,
            include_events=include_events,
            include_station_band=include_station_band,
        )
    )


@router.get(
    "/sessions/{session_id}/charts/trackside-signal",
    response_model=MeshTracksideSignalChartDTO,
    summary="读取轨旁 AP 信号组合图数据",
    responses={
        404: {"description": "分析会话或 compact v3 结果不存在"},
        413: {"description": "关键帧、链路点或响应体超过图表安全上限"},
        422: {"description": "时间范围无效"},
    },
)
def trackside_signal_chart(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    radio: int | None = Query(default=None, ge=1, le=64),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    view_mode: Literal["overview", "window"] | None = Query(default=None),
    max_points: int = Query(default=1_000, ge=10, le=20_000),
    include_standby: bool = Query(default=True),
    top_n: int = Query(default=0, ge=0, le=50),
) -> MeshTracksideSignalChartDTO:
    return _query(
        lambda: _service(request).get_trackside_signal_chart(
            _site_id(request, site_id),
            session_id,
            radio=radio,
            time_from=time_from,
            time_to=time_to,
            view_mode=view_mode,
            max_points=max_points,
            include_standby=include_standby,
            top_n=top_n,
        )
    )


@router.get(
    "/sessions/{session_id}/charts/peer-segment",
    response_model=MeshPathChartDTO,
    summary="读取单 Peer 连续经过时段动态图数据",
    responses={
        404: {"description": "分析会话、锚点或 compact v3 结果不存在"},
        413: {"description": "关键点或响应体超过图表安全上限"},
        422: {"description": "时间范围无效"},
    },
)
async def peer_segment_chart(
    request: Request,
    session_id: str,
    anchor_link_id: int = Query(ge=1),
    site_id: str = Query(default="", max_length=100),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    max_points: int = Query(default=1_000, ge=10, le=20_000),
    all_visits: bool = Query(default=False),
) -> MeshPathChartDTO | Response:
    return await _query_until_disconnect(
        request,
        lambda should_cancel: _service(request).get_peer_segment_chart(
            _site_id(request, site_id),
            session_id,
            anchor_link_id=anchor_link_id,
            time_from=time_from,
            time_to=time_to,
            max_points=max_points,
            all_visits=all_visits,
            should_cancel=should_cancel,
        ),
    )


@router.get(
    "/sessions/{session_id}/counter-deltas",
    response_model=MeshCounterDeltaPageDTO,
    summary="读取 MESH Tx/Rx、Retry、Error、GARP 与 MulJoin 计数器增量",
)
def counter_deltas(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    time_from: str = Query(default="", max_length=40),
    time_to: str = Query(default="", max_length=40),
    max_points: int = Query(default=1_000, ge=10, le=2_000),
) -> MeshCounterDeltaPageDTO:
    return _query(
        lambda: _service(request).get_counter_deltas(
            _site_id(request, site_id),
            session_id,
            time_from=time_from,
            time_to=time_to,
            max_points=max_points,
        )
    )


@router.get("/sessions/{session_id}/anomalies", response_model=MeshAnomalyPageDTO)
def anomalies(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    anomaly_type: str = Query(default="", max_length=50),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
) -> MeshAnomalyPageDTO:
    return _query(lambda: _service(request).list_anomalies(_site_id(request, site_id), session_id, anomaly_type=anomaly_type, page=page, page_size=page_size))


@router.get("/sessions/{session_id}/ap-statistics", response_model=MeshApStatisticsPageDTO)
def ap_statistics(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    query: str = Query(default="", max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
) -> MeshApStatisticsPageDTO:
    return _query(lambda: _service(request).list_ap_statistics(_site_id(request, site_id), session_id, query=query, page=page, page_size=page_size))


@router.get(
    "/sessions/{session_id}/ap-signal-statistics",
    response_model=MeshApStatisticsPageDTO,
    dependencies=[Depends(require_feature("capability.mesh.business_statistics"))],
)
def ap_signal_statistics(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    physical_ap_mac: str = Query(default="", max_length=32),
    query: str = Query(default="", max_length=200),
    station: str = Query(default="", max_length=200),
    signal_grade: str = Query(default="", max_length=30),
    sort_by: str = Query(default="peer_ap_name", max_length=30),
    descending: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    exclude_depot: bool = True,
    exclude_parking: bool = True,
    weak_signal_threshold: int | None = Query(default=None, ge=1, le=200),
    link_role: str = Query(default="ACTIVE", pattern="^(ACTIVE|STANDBY|ALL)$"),
    radio: int | None = Query(default=None, ge=1, le=2),
    mesh_trace: bool = False,
    mesh_operation_id: str = Query(default="", max_length=100),
) -> MeshApStatisticsPageDTO:
    return _query(
        lambda: _service(request).list_ap_signal_statistics(
            _site_id(request, site_id),
            session_id,
            physical_ap_mac=physical_ap_mac,
            query=query,
            station=station,
            signal_grade=signal_grade,
            sort_by=sort_by,
            descending=descending,
            page=page,
            page_size=page_size,
            exclude_depot=exclude_depot,
            exclude_parking=exclude_parking,
            weak_signal_threshold=weak_signal_threshold,
            link_role=link_role,
            radio=radio,
            trace=mesh_trace,
            operation_id=mesh_operation_id,
        )
    )


@router.get(
    "/sessions/{session_id}/business-summary",
    dependencies=[Depends(require_feature("capability.mesh.business_statistics"))],
)
def business_summary(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    exclude_depot: bool = True,
    exclude_parking: bool = True,
    mesh_trace: bool = False,
    mesh_operation_id: str = Query(default="", max_length=100),
) -> dict:
    def execute() -> dict:
        result = _service(request).business_statistics(
            _site_id(request, site_id),
            session_id,
            exclude_depot=exclude_depot,
            exclude_parking=exclude_parking,
            trace=mesh_trace,
            operation_id=mesh_operation_id,
        )
        summary = dict(result["summary"])
        summary.update({key: result.get("_query_trace", {}).get(key) for key in ("query_duration_ms", "sql_query_count", "query_kind", "query_id", "operation_id") if key in result.get("_query_trace", {})})
        return summary

    return _query(execute)


@router.get(
    "/sessions/{session_id}/single-links",
    dependencies=[Depends(require_feature("capability.mesh.business_statistics"))],
)
def single_links(
    request: Request,
    session_id: str,
    site_id: str = Query(default="", max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    exclude_depot: bool = True,
    exclude_parking: bool = True,
) -> dict:
    return _query(
        lambda: _service(request).list_single_links(
            _site_id(request, site_id),
            session_id,
            page=page,
            page_size=page_size,
            exclude_depot=exclude_depot,
            exclude_parking=exclude_parking,
        ))


@router.get("/sessions/{session_id}/artifacts", response_model=list[MeshReportArtifactDTO])
def artifacts(request: Request, session_id: str, site_id: str = Query(default="", max_length=100)) -> list[MeshReportArtifactDTO]:
    return _query(lambda: _service(request).list_report_artifacts(_site_id(request, site_id), session_id))


@router.delete(
    "/sessions/{session_id}/artifacts/{artifact_id}",
    response_model=MeshArtifactDeleteResultDTO,
    summary="删除派生 MESH 报告或导出文件",
    responses={404: {"description": "派生文件不存在"}, 422: {"description": "未确认或原始日志不可删除"}},
    dependencies=[Depends(require_feature("capability.mesh.report_export"))],
)
def delete_artifact(
    request: Request,
    session_id: str,
    artifact_id: str,
    payload: MeshArtifactDeleteRequestDTO,
    site_id: str = Query(default="", max_length=100),
) -> MeshArtifactDeleteResultDTO:
    if not payload.explicit_confirmation:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "CONFIRMATION_REQUIRED", "message": "删除分析报告前必须明确确认"})
    try:
        return _rail_service(request).delete_mesh_artifact(_site_id(request, site_id), session_id, artifact_id)
    except RailTransitWebError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND if exc.code.endswith("NOT_FOUND") else status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": exc.code, "message": str(exc)}) from exc


@router.get("/sessions/{session_id}/artifacts/{artifact_id}/download", response_class=FileResponse)
def download_artifact(request: Request, session_id: str, artifact_id: str, site_id: str = Query(default="", max_length=100)) -> FileResponse:
    path, name = _query(lambda: _service(request).open_artifact(_site_id(request, site_id), session_id, artifact_id))
    return FileResponse(path, filename=name)


@router.get("/sessions/{session_id}/raw-sources", response_model=list[MeshDataSourceDTO])
def raw_sources(request: Request, session_id: str, site_id: str = Query(default="", max_length=100)) -> list[MeshDataSourceDTO]:
    return _query(lambda: _service(request).get_raw_source_summary(_site_id(request, site_id), session_id))


@router.post(
    "/sessions/{session_id}/desktop-location",
    response_model=MeshDesktopLocationDTO,
    dependencies=[
        Depends(_desktop),
        Depends(require_feature("capability.desktop_native_integration")),
        Depends(require_feature("capability.mesh.source_open_location")),
    ],
)
def desktop_location(request: Request, session_id: str) -> MeshDesktopLocationDTO:
    return _query(
        lambda: MeshDesktopLocationDTO.model_validate(
            _service(request).get_source_desktop_location(
                _current_site_id(request),
                session_id,
            )
        )
    )


@router.get("/sessions/{session_id}/raw-sources/{source_action_id}/tail", response_model=MeshRawTailDTO)
def raw_tail(
    request: Request,
    session_id: str,
    source_action_id: str,
    site_id: str = Query(default="", max_length=100),
    lines: int = Query(default=100, ge=1, le=200),
) -> MeshRawTailDTO:
    return _query(lambda: _service(request).read_raw_tail(_site_id(request, site_id), session_id, source_action_id, lines=lines))


@router.delete(
    "/sources/{source_id}",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    summary="删除 MESH 来源归档副本和解析结果",
    dependencies=[
        Depends(require_feature("capability.mesh.import")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def delete_source(
    request: Request,
    source_id: str,
    payload: MeshSourceDeleteRequestDTO,
) -> RailTransitTaskDTO:
    try:
        authorization = _gui_production_authorization(
            request,
            "mesh_source_delete",
        )
        return _rail_service(request).start_mesh_source_delete(
            _current_site_id(request),
            source_id,
            delete_raw_archive=payload.delete_raw_archive,
            delete_parsed_data=payload.delete_parsed_data,
            delete_generated_reports=payload.delete_generated_reports,
            explicit_confirmation=payload.explicit_confirmation,
            production_authorization=authorization,
        )
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=_mesh_mutation_status_code(exc),
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.post(
    "/sources/batch-delete",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    summary="批量删除 MESH 来源归档副本和解析结果",
    dependencies=[
        Depends(require_feature("capability.mesh.import")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def delete_sources(
    request: Request,
    payload: MeshSourcesDeleteRequestDTO,
) -> RailTransitTaskDTO:
    try:
        authorization = _gui_production_authorization(
            request,
            "mesh_source_delete",
        )
        return _rail_service(request).start_mesh_sources_delete(
            _current_site_id(request),
            payload.session_ids,
            delete_raw_archive=payload.delete_raw_archive,
            delete_parsed_data=payload.delete_parsed_data,
            delete_generated_reports=payload.delete_generated_reports,
            explicit_confirmation=payload.explicit_confirmation,
            production_authorization=authorization,
        )
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=_mesh_mutation_status_code(exc),
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.post(
    "/sessions/{session_id}/maintenance",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    summary="显式提交 MESH 来源维护任务",
    dependencies=[
        Depends(require_feature("capability.mesh.import")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def maintain_session(
    request: Request,
    session_id: str,
    payload: MeshMaintenanceRequestDTO,
) -> RailTransitTaskDTO:
    try:
        authorization = _gui_production_authorization(
            request,
            "mesh_identity_remap" if payload.kind == "identity_projection_refresh" else "mesh_derived_rebuild",
        )
        return _rail_service(request).start_mesh_maintenance(
            _current_site_id(request),
            session_id,
            kind=payload.kind,
            explicit_confirmation=payload.explicit_confirmation,
            production_authorization=authorization,
        )
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=_mesh_mutation_status_code(exc),
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.post(
    "/sessions/{session_id}/rebuild",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("capability.mesh.import")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def rebuild_session(request: Request, session_id: str, payload: MeshRebuildRequestDTO) -> RailTransitTaskDTO:
    try:
        authorization = _gui_production_authorization(
            request,
            "mesh_derived_rebuild",
        )
        return _rail_service(request).start_mesh_rebuild(
            _current_site_id(request),
            session_id,
            explicit_confirmation=payload.explicit_confirmation,
            production_authorization=authorization,
        )
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=_mesh_mutation_status_code(exc),
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.post(
    "/sessions/{session_id}/report",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(require_feature("capability.mesh.report_export")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def start_report(
    request: Request,
    session_id: str,
    payload: MeshReportRequestDTO | None = None,
) -> RailTransitTaskDTO:
    try:
        override = (
            payload.analysis_params_override.model_dump(
                exclude_none=True, exclude_unset=True
            )
            if payload and payload.analysis_params_override
            else None
        )
        return _rail_service(request).start_mesh_report(
            _current_site_id(request),
            session_id,
            analysis_params_override=override,
            export_mode=payload.export_mode if payload else "business",
        )
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND if exc.code.endswith("NOT_FOUND") else status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.post(
    "/sessions/{session_id}/link-details/export",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    summary="导出当前 MESH 来源的链路与主链路明细",
    responses={
        404: {"description": "分析会话、来源或 compact v3 结果不存在"},
        422: {"description": "来源与当前会话不一致或导出请求无效"},
    },
    dependencies=[
        Depends(require_feature("capability.mesh.report_export")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def start_link_detail_export(
    request: Request,
    session_id: str,
    payload: MeshLinkDetailExportRequestDTO,
) -> RailTransitTaskDTO:
    try:
        return _rail_service(request).start_mesh_link_detail_export(
            _current_site_id(request),
            session_id,
            source_file_id=payload.source_file_id,
            analysis_params_override=payload.analysis_params_override.model_dump(
                exclude_none=True, exclude_unset=True
            ) if payload.analysis_params_override else None,
            export_mode=payload.export_mode,
            exclude_depot=payload.exclude_depot,
            exclude_parking=payload.exclude_parking,
        )
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND if exc.code.endswith("NOT_FOUND") else status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.post(
    "/sessions/{session_id}/raw-links/export",
    response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    summary="导出当前 MESH 来源的原始链路记录",
    responses={
        404: {"description": "分析会话、来源或 compact v3 结果不存在"},
        422: {"description": "来源与当前会话不一致或导出请求无效"},
    },
    dependencies=[
        Depends(require_feature("capability.mesh.report_export")),
        Depends(require_feature("capability.rail_transit.task_control")),
    ],
)
def start_raw_link_export(
    request: Request,
    session_id: str,
    payload: MeshRawLinkExportRequestDTO,
) -> RailTransitTaskDTO:
    try:
        return _rail_service(request).start_mesh_raw_link_export(
            _current_site_id(request),
            session_id,
            source_file_id=payload.source_file_id,
        )
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND if exc.code.endswith("NOT_FOUND") else status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


@router.get(
    "/report-artifacts/{artifact_id}/download",
    response_class=FileResponse,
    dependencies=[Depends(require_feature("capability.mesh.report_export"))],
)
def download_generated_report(request: Request, artifact_id: str) -> FileResponse:
    try:
        path, name = _rail_service(request).open_mesh_report(_current_site_id(request), artifact_id)
    except RailTransitWebError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    return FileResponse(path, filename=name)


@router.get("/analysis-params", response_model=MeshAnalysisParamsDTO, summary="读取当前局点 MESH 分析默认参数")
def get_analysis_params(request: Request, site_id: str = Query(default="", max_length=100)) -> MeshAnalysisParamsDTO:
    try:
        return _rail_service(request).get_mesh_analysis_params(_site_id(request, site_id))
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.get("/analysis-params/templates/{service_type}", response_model=MeshAnalysisParamsDTO, summary="读取 MESH 业务参数模板")
def get_analysis_params_template(request: Request, service_type: str) -> MeshAnalysisParamsDTO:
    try:
        return _rail_service(request).get_mesh_analysis_params_template(_current_site_id(request), service_type)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.put("/analysis-params", response_model=MeshAnalysisParamsDTO, summary="保存当前局点 MESH 分析默认参数")
def save_analysis_params(request: Request, payload: MeshAnalysisParamsSaveRequestDTO, site_id: str = Query(default="", max_length=100)) -> MeshAnalysisParamsDTO:
    try:
        return _rail_service(request).save_mesh_analysis_params(_site_id(request, site_id), payload.params.model_dump())
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


__all__ = ["router"]
