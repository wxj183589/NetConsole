from __future__ import annotations

import json
import asyncio
import time
import traceback
import uuid
from threading import Event
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path as RoutePath, Query, Request, Response, status
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from netconsole.backend.api.feature_access import require_feature
from netconsole.backend.api.site_scope import same_site_reference
from netconsole.core import app_logger
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.models.api.ground_unattended import (
    GroundActionResponseDTO,
    GroundStopActionResponseDTO,
    GroundStopTargetDTO,
    GroundExecutionModesDTO,
    GroundReplayPreflightDTO,
    GroundReplaySource,
    GroundMeasuredModeResponseDTO,
    GroundManagedRunRequestDTO,
    GroundModeRunStatusDTO,
    GroundModeResourceDTO,
    GROUND_V2_RUN_ID_PATTERN,
    GroundStartModeDTO,
    GroundHistoryExportRequestDTO,
    GroundVehicleQualityExportRequestDTO,
    GroundArchiveDTO,
    GroundArchiveDetailDTO,
    GroundArchiveDeleteRequestDTO,
    GroundArchiveBatchDeleteRequestDTO,
    GroundArchiveBatchDeleteResponseDTO,
    GroundArchivePageDTO,
    GroundConfigCheckRequestDTO,
    GroundSyslogControlRequestDTO,
    GroundDeepCollectionPageDTO,
    GroundDeepCollectionRecordPageDTO,
    GroundHealthDTO,
    GroundAcBasicCollectionControlRequestDTO,
    GroundAcBasicCollectionDTO,
    GroundAcBasicCollectionPageDTO,
    GroundArpRefreshRequestDTO,
    GroundArpStatusDTO,
    GroundHeartbeatPageDTO,
    HeartbeatConfigDTO,
    HeartbeatRuntimeDTO,
    GroundHeartbeatInventoryRequestDTO,
    GroundHeartbeatInventoryApplyDTO,
    GroundHeartbeatInventoryPreviewDTO,
    GroundMrMonitoringDTO,
    GroundInventorySummaryDTO,
    GroundMrRuntimeStatusPageDTO,
    GroundPingSummaryPageDTO,
    GroundPingSamplePageDTO,
    GroundPingSeriesDTO,
    GroundPriorityUpdateDTO,
    GroundRawFilePageDTO,
    GroundRunPageDTO,
    GroundRunDeleteRequestDTO,
    GroundSyslogRecordPageDTO,
    GroundDeepTaskPageDTO,
    GroundSyslogDeleteAcceptedDTO,
    GroundSyslogDeletePreviewDTO,
    GroundSyslogDeletePreviewRequestDTO,
    GroundSyslogDeleteRequestDTO,
    GroundSyslogTransportStatusDTO,
    GroundTrainPolicyUpdateDTO,
    GroundTimelinePageDTO,
    GroundOperationDTO,
    GroundUnattendedProfileDTO,
    GroundUnattendedProfileUpdateDTO,
    GroundUnattendedStatusDTO,
    GroundUnattendedTrainDTO,
    GroundUnattendedTrainPageDTO,
    GroundQuickPingPageDTO,
    GroundQuickPingRunDTO,
    GroundQuickPingSamplePageDTO,
    GroundHistoryPageDTO,
    GroundQuickPingStartRequestDTO,
)
from netconsole.services.ground_unattended.application_service import (
    GroundUnattendedApplicationService,
    GroundUnattendedError,
)
from netconsole.services.ground_unattended.history_v2_archive import (
    GroundArchiveHistoryV2Error,
    GroundArchiveHistoryV2Service,
)
from netconsole.models.api.system_maintenance import DesktopActionDTO
from netconsole.models.api.rail_transit_web import RailTransitTaskDTO
from netconsole.application.rail_transit.web_application_service import RailTransitWebError


router = APIRouter(
    prefix="/rail-transit/ground-unattended",
    tags=["ground-unattended"],
    dependencies=[Depends(require_feature("module.ground_unattended"))],
)


def _service(request: Request) -> GroundUnattendedApplicationService:
    handoff = getattr(request.app.state, "ground_site_rebind_status", "")
    if handoff in {"switching", "blocked"}:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "GROUND_SITE_HANDOFF_BLOCKED" if handoff == "blocked" else "GROUND_SITE_SWITCHING",
                "message": "地面采集交接失败，请检查日志后重启后台" if handoff == "blocked" else "正在切换地面采集局点",
            },
        )
    service = getattr(request.app.state, "ground_unattended_application_service", None)
    if service is None:
        rebind_error = getattr(request.app.state, "unattended_error", "")
        if rebind_error in {"GROUND_SITE_RESTORE_BUILD_FAILED", "GROUND_SITE_RESTORE_START_FAILED"}:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"code": rebind_error, "message": "原局点地面采集未恢复，请查看运行日志"},
            )
        startup_error = str(
            getattr(request.app.state, "ground_unattended_startup_error", "") or ""
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": (
                    "GROUND_UNATTENDED_STARTUP_FAILED"
                    if startup_error
                    else "GROUND_UNATTENDED_UNAVAILABLE"
                ),
                "message": (
                    f"地面无人值守后台初始化失败（{startup_error}），请查看运行日志"
                    if startup_error
                    else "地面无人值守后台服务未接线"
                ),
                "details": {"startup_error": startup_error},
            },
        )
    return service


def _site_id(request: Request) -> str:
    return _service(request).current_site_id()


def _check_expected_site(request: Request, expected_site_id: str, site_id: str) -> None:
    if expected_site_id and not same_site_reference(request.app.state.paths, expected_site_id, site_id):
        raise HTTPException(
            status_code=409,
            detail={"code": "GROUND_SITE_CHANGED", "message": "当前局点已切换"},
        )


@router.get("/heartbeat/config", response_model=HeartbeatConfigDTO)
def get_heartbeat_config(request: Request) -> HeartbeatConfigDTO:
    return _call(lambda: _service(request).heartbeat_config(_site_id(request)))


@router.put(
    "/heartbeat/config", response_model=HeartbeatConfigDTO,
    dependencies=[Depends(require_feature("capability.ground_unattended.heartbeat_inventory_manage"))],
)
def update_heartbeat_config(request: Request, payload: HeartbeatConfigDTO) -> HeartbeatConfigDTO:
    return _call(lambda: _service(request).update_heartbeat_config(_site_id(request), payload))


@router.get("/heartbeat/runtime", response_model=HeartbeatRuntimeDTO)
def get_heartbeat_runtime(request: Request) -> HeartbeatRuntimeDTO:
    return _call(lambda: _service(request).heartbeat_runtime(_site_id(request)))


@router.get("/history/probe-facts")
def get_probe_fact_report(
    request: Request,
    start: str,
    end: str,
    grain: Literal["total", "minute", "hour", "day", "week", "month"] = "total",
    time_zone: str = "UTC",
    group_by: list[str] = Query(default=[]),
    source: str = "",
    line_id: str = "",
    direction: str = "",
    station_id: str = "",
    train_id: str = "",
    mr_id: str = "",
    mr_role: str = "",
    section_id: str = "",
    ap_id: str = "",
    ap_region_id: str = "",
) -> dict:
    filters = {
        key: value for key, value in {
            "source": source, "line_id": line_id, "direction": direction,
            "station_id": station_id, "train_id": train_id, "mr_id": mr_id,
            "mr_role": mr_role, "section_id": section_id, "ap_id": ap_id,
            "ap_region_id": ap_region_id,
        }.items() if value
    }
    return _call(lambda: _service(request).probe_fact_report(
        _site_id(request), start=start, end=end, grain=grain, time_zone=time_zone,
        group_by=tuple(group_by), filters=filters,
    ))


@router.get("/history/vehicle-quality")
def get_vehicle_quality_report(
    request: Request,
    start: str,
    end: str,
    grain: Literal["total", "minute", "hour", "day", "week", "month"] = "total",
    time_zone: str = "UTC",
    source: str = "",
    line_id: str = "",
    direction: str = "",
    station_id: str = "",
    train_id: str = "",
    mr_id: str = "",
    mr_role: str = "",
    section_id: str = "",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=200),
) -> dict:
    filters = {
        key: value for key, value in {
            "source": source, "line_id": line_id, "direction": direction,
            "station_id": station_id, "train_id": train_id, "mr_id": mr_id,
            "mr_role": mr_role, "section_id": section_id,
        }.items() if value
    }
    return _call(lambda: _service(request).vehicle_quality_report(
        _site_id(request), start=start, end=end, grain=grain, time_zone=time_zone,
        filters=filters, page=page, page_size=page_size,
    ))


@router.post(
    "/history/vehicle-quality/export", response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.ground_unattended.history_export"))],
)
def export_vehicle_quality_history(
    request: Request, payload: GroundVehicleQualityExportRequestDTO,
    expected_site: str | None = None,
) -> RailTransitTaskDTO:
    site = _site_id(request)
    if expected_site is not None and not same_site_reference(request.app.state.paths, expected_site, site):
        raise HTTPException(status_code=409, detail="局点已切换，请重新查询后再导出")
    values = payload.model_dump()
    filter_keys = ("source", "line_id", "direction", "station_id", "train_id", "mr_id", "mr_role", "section_id")
    filters = {key: values[key] for key in filter_keys if values[key]}
    query = {key: values[key] for key in ("start", "end", "grain", "time_zone")}
    query["filters"] = filters
    try:
        return request.app.state.rail_transit_web_application_service.start_vehicle_quality_history_export(
            site, query=query,
        )
    except RailTransitWebError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message}) from exc


@router.post(
    "/history/export", response_model=RailTransitTaskDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.ground_unattended.history_export"))],
)
def export_history(request: Request, payload: GroundHistoryExportRequestDTO, expected_site: str | None = None, output_format: Literal["csv", "json", "syslog_zip"] = "csv", raw_records: bool = False, target_ip: str = Query(default="", max_length=64)) -> RailTransitTaskDTO:
    site = _site_id(request)
    if expected_site is not None and not same_site_reference(request.app.state.paths, expected_site, site):
        raise HTTPException(status_code=409, detail="局点已切换，请重新查询后再导出")
    try:
        return request.app.state.rail_transit_web_application_service.start_ground_history_export(
            site, filters=payload.model_dump(), **({"output_format": output_format} if output_format != "csv" else {}),
            **({"raw_records": True, "target_ip": target_ip} if raw_records else {}),
        )
    except RailTransitWebError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)}) from exc


@router.get("/status", response_model=GroundUnattendedStatusDTO)
def get_status(request: Request) -> GroundUnattendedStatusDTO:
    return _call(lambda: _service(request).status(_site_id(request)))


@router.get("/profile", response_model=GroundUnattendedProfileDTO)
def get_profile(request: Request) -> GroundUnattendedProfileDTO:
    return _call(lambda: _service(request).get_profile(_site_id(request)))


@router.get("/ac/basic-collection", response_model=GroundAcBasicCollectionPageDTO)
def get_ac_basic_collection(request: Request) -> GroundAcBasicCollectionPageDTO:
    return _call(lambda: _service(request).ac_basic_collection(_site_id(request)))


@router.get("/arp/status", response_model=GroundArpStatusDTO)
def get_arp_status(request: Request) -> GroundArpStatusDTO:
    return _call(lambda: _service(request).arp_status(_site_id(request)))


@router.post("/arp/refresh", response_model=GroundArpStatusDTO, status_code=status.HTTP_202_ACCEPTED)
def refresh_arp(request: Request, payload: GroundArpRefreshRequestDTO | None = None) -> GroundArpStatusDTO:
    return _call(lambda: _service(request).request_arp_refresh(_site_id(request), payload))


@router.put("/ac/basic-collection/{device_uuid}", response_model=GroundAcBasicCollectionDTO)
def set_ac_basic_collection(
    request: Request,
    device_uuid: str,
    payload: GroundAcBasicCollectionControlRequestDTO,
) -> GroundAcBasicCollectionDTO:
    return _call(
        lambda: _service(request).set_ac_basic_collection(
            _site_id(request), device_uuid, payload
        )
    )


@router.get("/heartbeat", response_model=GroundHeartbeatPageDTO)
def get_heartbeat(request: Request, run_id: str = "", data_mode: Literal["LIVE_COLLECTION", "HISTORICAL_PLAYBACK"] | None = None, query: str = "", status: str = "", station: str = "", abnormal_only: bool = False, role: str = "",
                  page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)) -> GroundHeartbeatPageDTO:
    return _call(lambda: _service(request).heartbeat(_site_id(request), run_id=run_id, query=query, status=status,
                                                    station=station, abnormal_only=abnormal_only, page=page, page_size=page_size, role=role, data_mode=data_mode))


@router.post(
    "/heartbeat/inventory/preview", response_model=GroundHeartbeatInventoryPreviewDTO,
    dependencies=[Depends(require_feature("capability.ground_unattended.heartbeat_inventory_manage"))],
)
def heartbeat_inventory_preview(request: Request, payload: GroundHeartbeatInventoryRequestDTO) -> GroundHeartbeatInventoryPreviewDTO:
    return _call(lambda: _service(request).heartbeat_inventory_preview(_site_id(request), action=payload.action))


@router.post(
    "/heartbeat/inventory/apply", response_model=GroundHeartbeatInventoryPreviewDTO,
    dependencies=[Depends(require_feature("capability.ground_unattended.heartbeat_inventory_manage"))],
)
def heartbeat_inventory_apply(request: Request, payload: GroundHeartbeatInventoryApplyDTO) -> GroundHeartbeatInventoryPreviewDTO:
    return _call(lambda: _service(request).heartbeat_inventory_apply(_site_id(request), payload))


@router.get("/mr/{mr_uuid}/monitoring", response_model=GroundMrMonitoringDTO)
def get_mr_monitoring(
    request: Request,
    mr_uuid: str,
    run_id: str = "",
    data_mode: Literal["LIVE_COLLECTION", "HISTORICAL_PLAYBACK"] | None = None,
    start_time: str = "",
    end_time: str = "",
    loss_limit: int = Query(default=3, ge=1, le=100),
    loss_offset: int = Query(default=0, ge=0),
) -> GroundMrMonitoringDTO:
    return _call(lambda: _service(request).mr_monitoring(_site_id(request), mr_uuid=mr_uuid, run_id=run_id, data_mode=data_mode,
                                                        start_time=start_time, end_time=end_time,
                                                        loss_limit=loss_limit, loss_offset=loss_offset))


@router.put("/profile", response_model=GroundUnattendedProfileDTO)
def update_profile(
    request: Request,
    payload: GroundUnattendedProfileUpdateDTO,
) -> GroundUnattendedProfileDTO:
    return _call(lambda: _service(request).update_profile(_site_id(request), payload))


@router.get("/execution-modes", response_model=GroundExecutionModesDTO, response_model_exclude_none=True)
def get_execution_modes(request: Request, response: Response) -> GroundExecutionModesDTO:
    service = _service(request)
    alias = _call(service.current_site_id)
    modes = _call(lambda: service.execution_modes(alias))
    owner = getattr(request.app.state, "local_test_heartbeat_owner", None)
    if owner is not None and getattr(request.state, "desktop_session_authenticated", False):
        response.headers["Cache-Control"] = "no-store"
        if not request.query_params:
            return modes.model_copy(update={"windows_local_heartbeat_history": owner.binding(alias)})
    return modes


@router.get("/execution-replay-preflight", response_model=GroundReplayPreflightDTO, response_model_exclude_none=True)
def get_execution_replay_preflight(
    request: Request, response: Response, source: GroundReplaySource = Query(),
    expected_site_id: str = Query(min_length=1, max_length=255),
) -> GroundReplayPreflightDTO:
    no_store = {"Cache-Control": "no-store"}
    response.headers.update(no_store)
    if sorted(key for key, _ in request.query_params.multi_items()) != ["expected_site_id", "source"]:
        raise HTTPException(status_code=422, detail="预检仅接受单一局点和来源", headers=no_store)

    service = _service(request)

    def inspect() -> GroundReplayPreflightDTO:
        site = service.current_site_id()
        if expected_site_id != site:
            raise GroundUnattendedError("GROUND_SITE_CHANGED", "当前局点已切换，请重新加载", status_code=409)
        return service.replay_preflight(site, source)

    try:
        return _call(inspect)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **no_store}
        raise


@router.get("/execution-resources", response_model=GroundModeResourceDTO)
def get_execution_resources(
    request: Request, response: Response,
    expected_site_id: str = Query(min_length=1, max_length=255),
) -> GroundModeResourceDTO:
    service = _service(request)

    def snapshot() -> GroundModeResourceDTO:
        site_id = service.current_site_id()
        if expected_site_id != site_id:
            raise GroundUnattendedError("GROUND_SITE_CHANGED", "当前局点已切换，请重新加载", status_code=409)
        return service.execution_resources(site_id)

    response.headers["Cache-Control"] = "no-store"
    return _call(snapshot)


@router.get("/execution-runs/{run_id}", response_model=GroundModeRunStatusDTO)
def get_execution_run(
    request: Request,
    response: Response,
    run_id: str = RoutePath(pattern=GROUND_V2_RUN_ID_PATTERN),
    mode: Literal[CollectionMode.COLLECT_ONLY, CollectionMode.OFFLINE_REPLAY] = Query(),
    expected_site_id: str = Query(min_length=1, max_length=255),
) -> GroundModeRunStatusDTO:
    response.headers["Cache-Control"] = "no-store"
    return _managed_run_call(request, run_id, expected_site_id, mode, stop=False)


@router.post("/execution-runs/{run_id}/stop", response_model=GroundModeRunStatusDTO)
def stop_execution_run(
    request: Request, payload: GroundManagedRunRequestDTO,
    run_id: str = RoutePath(pattern=GROUND_V2_RUN_ID_PATTERN),
) -> GroundModeRunStatusDTO:
    return _managed_run_call(request, run_id, payload.expected_site_id, payload.mode, stop=True)


def _managed_run_call(
    request: Request, run_id: str, expected_site_id: str, mode: CollectionMode, *, stop: bool
) -> GroundModeRunStatusDTO:
    service = _service(request)

    def dispatch() -> GroundModeRunStatusDTO:
        site_id = service.current_site_id()
        if expected_site_id != site_id:
            raise GroundUnattendedError("GROUND_SITE_CHANGED", "当前局点已切换，请重新加载", status_code=409)
        command = service.stop_managed_run if stop else service.managed_run_status
        return command(site_id, mode, run_id)

    return _call(dispatch)


async def _reject_null_start_mode(request: Request) -> None:
    # Explicit JSON null is not an old bodyless request; it must not start live work.
    if (await request.body()).strip() == b"null":
        raise HTTPException(status_code=422, detail="显式请求正文必须包含运行模式")


@router.post(
    "/start",
    dependencies=[Depends(_reject_null_start_mode)],
    response_model=GroundMeasuredModeResponseDTO | GroundActionResponseDTO,
    status_code=status.HTTP_202_ACCEPTED,
)
def start(request: Request, payload: GroundStartModeDTO | None = None) -> GroundActionResponseDTO:
    # Never let an unrecognised mode transport silently become a legacy live start.
    if request.query_params:
        raise HTTPException(status_code=422, detail="执行模式与局点必须放在请求正文中")
    service = _service(request)

    def dispatch() -> GroundActionResponseDTO:
        site_id = service.current_site_id()
        if payload is None:
            return service.start_now(site_id)
        if (payload.mode is not CollectionMode.STANDARD or payload.isolated_v2) and not payload.expected_site_id:
            raise GroundUnattendedError("GROUND_EXPECTED_SITE_REQUIRED", "此模式必须明确目标局点", status_code=422)
        if payload.expected_site_id and payload.expected_site_id != site_id:
            raise GroundUnattendedError("GROUND_SITE_CHANGED", "当前局点已切换，请重新加载", status_code=409)
        if payload.isolated_v2:
            return service.start_isolated_standard(site_id)
        if payload.replay_source is not None:
            return service.start_now(site_id, mode=payload.mode, replay_source=payload.replay_source)
        return service.start_now(site_id, mode=payload.mode)

    return _call(dispatch)


@router.post(
    "/pause",
    response_model=GroundActionResponseDTO,
    status_code=status.HTTP_202_ACCEPTED,
)
def pause(request: Request) -> GroundActionResponseDTO:
    return _call(lambda: _service(request).pause(_site_id(request)))


@router.post(
    "/resume",
    response_model=GroundActionResponseDTO,
    status_code=status.HTTP_202_ACCEPTED,
)
def resume(request: Request) -> GroundActionResponseDTO:
    return _call(lambda: _service(request).resume(_site_id(request)))


@router.post(
    "/stop",
    response_model=GroundStopActionResponseDTO,
    response_model_exclude_none=True,
    status_code=status.HTTP_202_ACCEPTED,
)
def stop(request: Request, payload: GroundStopTargetDTO | None = None) -> GroundStopActionResponseDTO:
    return _call(lambda: _stop_current_run(request, payload, archive=False))


@router.post(
    "/stop-and-archive",
    response_model=GroundStopActionResponseDTO,
    response_model_exclude_none=True,
    status_code=status.HTTP_202_ACCEPTED,
)
def stop_and_archive(request: Request, payload: GroundStopTargetDTO | None = None) -> GroundStopActionResponseDTO:
    return _call(lambda: _stop_current_run(request, payload, archive=True))


def _stop_current_run(
    request: Request, payload: GroundStopTargetDTO | None, *, archive: bool
) -> GroundStopActionResponseDTO:
    service = _service(request)
    site_id = service.current_site_id()
    if payload is not None and payload.expected_site_id != site_id:
        raise GroundUnattendedError("GROUND_SITE_CHANGED", "当前局点已切换，未提交停止请求", status_code=409)
    if payload is None:
        return service.stop(site_id, archive=archive)
    return service.stop(site_id, archive=archive, expected_run_id=payload.expected_run_id)


@router.post(
    "/quick-ping",
    response_model=GroundQuickPingRunDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.ground_unattended.quick_ping"))],
)
def start_quick_ping(
    request: Request,
    payload: GroundQuickPingStartRequestDTO,
) -> GroundQuickPingRunDTO:
    return _call(lambda: _service(request).quick_ping_start(_site_id(request), payload))


@router.get("/quick-ping", response_model=GroundQuickPingPageDTO)
def list_quick_ping(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    start_time: str = Query(default="", max_length=64),
    end_time: str = Query(default="", max_length=64),
    query: str = Query(default="", max_length=255),
    state: str = Query(default="", max_length=32),
    train_id: str = Query(default="", max_length=255),
    mr_id: str = Query(default="", max_length=255),
    mr_role: str = Query(default="", max_length=10),
) -> GroundQuickPingPageDTO:
    return _call(lambda: _service(request).quick_ping_list(
        _site_id(request), limit=limit, offset=offset, start_time=start_time,
        end_time=end_time, query=query, state=state, train_id=train_id, mr_id=mr_id, mr_role=mr_role,
    ))


@router.get("/quick-ping/{run_id}/samples", response_model=GroundQuickPingSamplePageDTO)
def quick_ping_samples(
    request: Request, run_id: str,
    expected_site_id: str = Query(default="", max_length=100),
    target_ip: str = Query(default="", max_length=255),
    start_time: str = Query(default="", max_length=64),
    end_time: str = Query(default="", max_length=64),
    limit: int = Query(default=1000, ge=1, le=2000),
    cursor: str = Query(default="", max_length=512),
    include_total: bool = False,
) -> GroundQuickPingSamplePageDTO:
    service = _service(request)
    site_id = _call(service.current_site_id)
    _check_expected_site(request, expected_site_id, site_id)
    return _call(lambda: service.quick_ping_samples(
        site_id, run_id, target_ip=target_ip, start_time=start_time,
        end_time=end_time, limit=limit, cursor=cursor, include_total=include_total,
    ))


@router.get("/quick-ping/{run_id}", response_model=GroundQuickPingRunDTO)
def get_quick_ping(
    request: Request, run_id: str,
    expected_site_id: str = Query(default="", max_length=100),
) -> GroundQuickPingRunDTO:
    service = _service(request)
    site_id = _call(service.current_site_id)
    _check_expected_site(request, expected_site_id, site_id)
    return _call(lambda: service.quick_ping_status(site_id, run_id))


@router.get("/history", response_model=GroundHistoryPageDTO)
def history(
    request: Request,
    response: Response,
    data_type: str = Query(default="", max_length=32),
    run_id: str = Query(default="", max_length=255),
    train_id: str = Query(default="", max_length=255),
    mr_id: str = Query(default="", max_length=255),
    mr_role: str = Query(default="", max_length=10),
    event_type: str = Query(default="", max_length=100),
    start_at: str = Query(default="", max_length=64),
    end_at: str = Query(default="", max_length=64),
    sort_order: Literal["asc", "desc"] = "desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    cursor: str = Query(default="", max_length=4096),
    include_total: bool = True,
    projection: Literal["legacy", "v2_syslog", "v2_quick_ping", "v2_heartbeat", "windows_local_test_heartbeat"] = "legacy",
    expected_site_id: str = Query(default="", max_length=255),
    expected_generation_id: str = Query(default="", max_length=36),
) -> GroundHistoryPageDTO:
    query = dict(
        data_type=data_type, run_id=run_id, train_id=train_id, mr_id=mr_id,
        mr_role=mr_role, event_type=event_type, start_at=start_at, end_at=end_at,
        page=page, page_size=page_size, sort_order=sort_order, cursor=cursor,
        include_total=include_total,
    )
    if len(request.query_params.getlist("projection")) > 1:
        raise HTTPException(status_code=422, detail="只能选择一种历史来源")
    if projection == "windows_local_test_heartbeat":
        headers = {"Cache-Control": "no-store"}
        if not getattr(request.state, "desktop_session_authenticated", False):
            raise HTTPException(401, "desktop session required", headers=headers)
        owner = request.app.state.local_test_heartbeat_owner
        if owner is None:
            raise HTTPException(409, "local TEST Heartbeat unavailable", headers=headers)
        allowed = {"projection", "expected_site_id", "run_id", "expected_generation_id", "page", "page_size"}
        names = [key for key, _ in request.query_params.multi_items()]
        if (set(names) - allowed or len(names) != len(set(names))
                or not all((expected_site_id, run_id, expected_generation_id))
                or page > 4096 or page_size > 100):
            raise HTTPException(422, "explicit local Heartbeat scope and limited pagination required", headers=headers)
        try:
            result = owner.read(
                alias=_site_id(request), site=expected_site_id, run=run_id, generation=expected_generation_id,
                page=page, page_size=page_size,
            )
        except BlockingIOError as exc:
            raise HTTPException(503, "local TEST Heartbeat busy", headers=headers) from exc
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "local TEST Heartbeat unavailable", headers=headers) from exc
        except HTTPException as exc:
            exc.headers = {**(exc.headers or {}), **headers}
            raise
        response.headers.update(headers)
        return result
    if projection != "legacy":
        known = set(query) | {"projection", "expected_site_id"}
        names = [key for key, _ in request.query_params.multi_items()]
        if len(names) != len(set(names)) or set(names) - known:
            kind = {"v2_syslog": "Syslog", "v2_quick_ping": "快 Ping", "v2_heartbeat": "Heartbeat"}[projection]
            raise HTTPException(status_code=422, detail=f"V2 {kind} 历史不接受重复或未登记筛选")
        response.headers["Cache-Control"] = "no-store"
        try:
            return _call(lambda: _service(request).history_v2_pinned(
                _site_id(request), projection=projection, expected_site_id=expected_site_id, **query,
            ))
        except HTTPException as exc:
            exc.headers = {**(exc.headers or {}), "Cache-Control": "no-store"}
            raise
    return _call(lambda: _service(request).history(_site_id(request), **query))


@router.get("/history-v2/archive")
async def history_v2_archive(
    request: Request,
    response: Response,
    metric: list[str] = Query(default=[]),
    target_ip: str = Query(default="", max_length=64),
    expected_site_id: str = Query(default="", max_length=255),
    mr_id: str = Query(default="", max_length=255),
    start_time: str = Query(default="", max_length=64),
    end_time: str = Query(default="", max_length=64),
    resolution: Literal["raw", "1m", "5m", "1h"] = Query(default="1m"),
    limit: int = Query(default=6000, ge=100, le=10000),
    archive_clock_evidence: bool = False,
):
    """Read HZL10 History V2 from an explicitly configured immutable archive root."""
    if archive_clock_evidence:
        if not expected_site_id or target_ip:
            raise HTTPException(status_code=400, detail="时间证据仅支持已指定局点的归档总览")
        response.headers["Cache-Control"] = "no-store"
    site_id = _site_id(request)
    if expected_site_id and expected_site_id != site_id:
        raise HTTPException(status_code=409, detail={"code": "GROUND_SITE_CHANGED", "message": "当前局点已切换"})
    return await _read_history_archive(
        request, site_id,
        lambda service, cancelled: service.query(
            metrics=metric, target_ip=target_ip, mr_id=mr_id, start_time=start_time,
            end_time=end_time, resolution=resolution, limit=limit, should_cancel=cancelled,
            archive_clock_evidence=archive_clock_evidence,
        ),
    )


@router.get("/history-v2/archive/wmesh-switches")
async def history_v2_archive_wmesh_switches(
    request: Request,
    response: Response,
    expected_site_id: str = Query(min_length=1, max_length=255),
    mr_id: str = Query(min_length=1, max_length=255),
    start_time: str = Query(min_length=1, max_length=64),
    end_time: str = Query(min_length=1, max_length=64),
):
    site_id = _site_id(request)
    if expected_site_id != site_id:
        raise HTTPException(status_code=409, detail={"code": "GROUND_SITE_CHANGED", "message": "当前局点已切换"})
    response.headers["Cache-Control"] = "no-store"
    return await _read_history_archive(
        request, site_id,
        lambda service, cancelled: service.wmesh_switch_evidence(
            mr_id=mr_id, start_time=start_time, end_time=end_time, should_cancel=cancelled,
        ),
    )


async def _read_history_archive(request: Request, site_id: str, query):
    cancel = Event()

    async def watch_disconnect() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass
        cancel.set()

    watcher = asyncio.create_task(watch_disconnect())
    try:
        service = GroundArchiveHistoryV2Service.from_environment(site_id=site_id)
        return await run_in_threadpool(query, service, cancel.is_set)
    except GroundArchiveHistoryV2Error as exc:
        if exc.code == "GROUND_ARCHIVE_CANCELLED":
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    finally:
        cancel.set()
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


@router.get("/history-v2/archive/metadata")
def history_v2_archive_metadata(request: Request):
    try:
        return GroundArchiveHistoryV2Service.from_environment(site_id=_site_id(request)).metadata()
    except GroundArchiveHistoryV2Error as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


@router.post(
    "/quick-ping/{run_id}/stop",
    response_model=GroundQuickPingRunDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.ground_unattended.quick_ping"))],
)
def stop_quick_ping(request: Request, run_id: str) -> GroundQuickPingRunDTO:
    return _call(lambda: _service(request).quick_ping_stop(_site_id(request), run_id))


@router.post("/quick-ping/{run_id}/targets/{target_ip}/stop", response_model=GroundQuickPingRunDTO,
             dependencies=[Depends(require_feature("capability.ground_unattended.quick_ping"))])
def stop_quick_ping_target(request: Request, run_id: str, target_ip: str) -> GroundQuickPingRunDTO:
    return _call(lambda: _service(request).quick_ping_stop_target(_site_id(request), run_id, target_ip))


@router.get("/trains", response_model=GroundUnattendedTrainPageDTO)
def trains(request: Request) -> GroundUnattendedTrainPageDTO:
    return _call(lambda: _service(request).list_trains(_site_id(request)))


@router.get(
    "/mr-runtime-status", response_model=GroundMrRuntimeStatusPageDTO
)
def mr_runtime_status(
    request: Request,
    mr_role: str = Query(default="", max_length=10),
    radio_state: str = Query(default="", max_length=32),
    snmp_state: str = Query(default="", max_length=32),
) -> GroundMrRuntimeStatusPageDTO:
    return _call(
        lambda: _service(request).mr_runtime_status(
            _site_id(request),
            mr_role=mr_role,
            radio_state=radio_state,
            snmp_state=snmp_state,
        )
    )


@router.post(
    "/inventory/sync",
    response_model=GroundInventorySummaryDTO,
    dependencies=[Depends(require_feature("capability.ground_unattended.heartbeat_inventory_manage"))],
)
def sync_inventory(request: Request) -> GroundInventorySummaryDTO:
    return _call(lambda: _service(request).sync_inventory(_site_id(request)))


@router.get("/trains/{train_id}", response_model=GroundUnattendedTrainDTO)
def train(request: Request, train_id: str) -> GroundUnattendedTrainDTO:
    return _call(lambda: _service(request).get_train(_site_id(request), train_id))


@router.put("/trains/{train_id}/priority", response_model=GroundUnattendedTrainDTO)
def update_priority(
    request: Request,
    train_id: str,
    payload: GroundPriorityUpdateDTO,
) -> GroundUnattendedTrainDTO:
    return _call(
        lambda: _service(request).set_priority(
            _site_id(request), train_id, payload.priority
        )
    )


@router.put("/trains/{train_id}/policy", response_model=GroundUnattendedTrainDTO)
def update_policy(
    request: Request,
    train_id: str,
    payload: GroundTrainPolicyUpdateDTO,
) -> GroundUnattendedTrainDTO:
    return _call(
        lambda: _service(request).update_train_policy(
            _site_id(request), train_id, payload
        )
    )


@router.post(
    "/config-check",
    response_model=GroundActionResponseDTO,
    status_code=status.HTTP_202_ACCEPTED,
)
def config_check(
    request: Request, payload: GroundConfigCheckRequestDTO
) -> GroundActionResponseDTO:
    return _call(
        lambda: _service(request).request_config_check(
            _site_id(request),
            device_uuid=payload.device_uuid,
            mode=payload.mode,
            allow_target_port_change=payload.allow_target_port_change,
            explicit_confirmation=payload.explicit_confirmation,
        )
    )


@router.post(
    "/syslog-control",
    response_model=GroundActionResponseDTO,
    status_code=status.HTTP_202_ACCEPTED,
)
def syslog_control(
    request: Request, payload: GroundSyslogControlRequestDTO
) -> GroundActionResponseDTO:
    return _call(
        lambda: _service(request).request_syslog_control(_site_id(request), payload)
    )


@router.get("/health", response_model=GroundHealthDTO)
def health(request: Request) -> GroundHealthDTO:
    return _call(lambda: _service(request).health(_site_id(request)))


@router.get(
    "/syslog-transport-status",
    response_model=GroundSyslogTransportStatusDTO,
)
def syslog_transport_status(request: Request) -> GroundSyslogTransportStatusDTO:
    return _call(
        lambda: _service(request).syslog_transport_status(_site_id(request))
    )


@router.get("/raw-files", response_model=GroundRawFilePageDTO)
def raw_files(
    request: Request,
    data_type: str = Query(default="", max_length=30),
    file_status: str = Query(default="", max_length=30),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> GroundRawFilePageDTO:
    return _call(
        lambda: _service(request).raw_files(
            _site_id(request),
            data_type=data_type,
            status=file_status,
            limit=limit,
            offset=offset,
        )
    )


@router.get("/runs", response_model=GroundRunPageDTO)
def runs(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> GroundRunPageDTO:
    return _call(
        lambda: _service(request).runs(
            _site_id(request), limit=limit, offset=offset
        )
    )


@router.delete(
    "/runs/{run_id}",
    response_model=GroundActionResponseDTO,
)
def delete_run_history(
    request: Request,
    run_id: str,
    payload: GroundRunDeleteRequestDTO,
) -> GroundActionResponseDTO:
    return _call(
        lambda: _service(request).delete_run_history(
            _site_id(request),
            run_id,
            payload,
        )
    )


@router.post(
    "/archives/batch-delete",
    response_model=GroundArchiveBatchDeleteResponseDTO,
    status_code=status.HTTP_202_ACCEPTED,
)
def batch_delete_archives(
    request: Request, payload: GroundArchiveBatchDeleteRequestDTO
) -> GroundArchiveBatchDeleteResponseDTO:
    return _call(
        lambda: _service(request).request_delete_archives(
            _site_id(request), payload
        )
    )


@router.get("/ping-targets", response_model=GroundPingSummaryPageDTO)
def ping_targets(
    request: Request,
    run_id: str = Query(default="", max_length=100),
) -> GroundPingSummaryPageDTO:
    return _call(
        lambda: _service(request).ping_summary(_site_id(request), run_id=run_id)
    )


@router.get("/ping-summary", response_model=GroundPingSummaryPageDTO)
def ping_summary(
    request: Request,
    run_id: str = Query(default="", max_length=100),
) -> GroundPingSummaryPageDTO:
    return _call(
        lambda: _service(request).ping_summary(_site_id(request), run_id=run_id)
    )


@router.get("/ping-series", response_model=GroundPingSeriesDTO)
def ping_series(
    request: Request,
    response: Response,
    run_id: str = Query(default="", max_length=100),
    train_id: str = Query(default="", max_length=100),
    mr_id: str = Query(default="", max_length=100),
    target_ip: str = Query(default="", max_length=100),
    query_identity: str = Query(default="", max_length=1000),
    start_time: str = Query(default="", max_length=100),
    end_time: str = Query(default="", max_length=100),
    include_warmup: bool = False,
    max_points: int = Query(default=3000, ge=10, le=10_000),
) -> GroundPingSeriesDTO:
    return _ping_query_call(
        request,
        response,
        query_kind="INITIAL",
        run_id=run_id,
        train_id=train_id,
        mr_id=mr_id,
        target_ip=target_ip,
        callback=lambda service, site_id: service.ping_series(
            site_id,
            run_id=run_id,
            train_id=train_id,
            mr_id=mr_id,
            target_ip=target_ip,
            query_identity=query_identity,
            start_time=start_time,
            end_time=end_time,
            include_warmup=include_warmup,
            max_points=max_points,
        ),
    )


@router.get("/ping-series/incremental", response_model=GroundPingSeriesDTO)
def ping_series_incremental(
    request: Request,
    response: Response,
    run_id: str = Query(min_length=1, max_length=100),
    train_id: str = Query(default="", max_length=100),
    mr_id: str = Query(default="", max_length=100),
    target_ip: str = Query(default="", max_length=100),
    query_identity: str = Query(default="", max_length=1000),
    cursor: str = Query(default="", max_length=20_000),
    after_sequence: int | None = Query(default=None, ge=0),
    after_timestamp: str = Query(default="", max_length=100),
    include_warmup: bool = False,
    max_points: int = Query(default=200, ge=1, le=500),
) -> GroundPingSeriesDTO:
    return _ping_query_call(
        request,
        response,
        query_kind="INCREMENTAL",
        run_id=run_id,
        train_id=train_id,
        mr_id=mr_id,
        target_ip=target_ip,
        callback=lambda service, site_id: service.ping_series_incremental(
            site_id,
            run_id=run_id,
            train_id=train_id,
            mr_id=mr_id,
            target_ip=target_ip,
            query_identity=query_identity,
            cursor=cursor,
            after_sequence=after_sequence,
            after_timestamp=after_timestamp,
            include_warmup=include_warmup,
            max_points=max_points,
        ),
    )


@router.get("/ping-samples", response_model=GroundPingSamplePageDTO)
def ping_samples(
    request: Request,
    expected_site_id: str = Query(default="", max_length=100),
    run_id: str = Query(default="", max_length=100),
    train_id: str = Query(default="", max_length=100),
    mr_id: str = Query(default="", max_length=100),
    target_ip: str = Query(default="", max_length=100),
    query_identity: str = Query(default="", max_length=1000),
    start_time: str = Query(default="", max_length=100),
    end_time: str = Query(default="", max_length=100),
    include_warmup: bool = False,
    page: int = Query(default=1, ge=1, le=200),
    page_size: int = Query(default=100, ge=1, le=500),
) -> GroundPingSamplePageDTO:
    service = _service(request)
    site_id = _call(service.current_site_id)
    _check_expected_site(request, expected_site_id, site_id)
    return _call(
        lambda: service.ping_samples(
            site_id,
            run_id=run_id,
            train_id=train_id,
            mr_id=mr_id,
            target_ip=target_ip,
            query_identity=query_identity,
            start_time=start_time,
            end_time=end_time,
            include_warmup=include_warmup,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/syslog-records", response_model=GroundSyslogRecordPageDTO)
def syslog_records(
    request: Request,
    response: Response,
    expected_site_id: str = Query(default="", max_length=100),
    run_id: str = Query(default="", max_length=100),
    train_id: str = Query(default="", max_length=100),
    mr_id: str = Query(default="", max_length=100),
    mr_name: str = Query(default="", max_length=200),
    mr_role: list[str] | None = Query(default=None),
    source_ip: str = Query(default="", max_length=100),
    system_name: str = Query(default="", max_length=200),
    facility: str = Query(default="", max_length=50),
    severity: list[str] | None = Query(default=None),
    identity_status: list[str] | None = Query(default=None),
    event_type: list[str] | None = Query(default=None),
    event_category: Literal["", "active-link-switch", "link-down", "link-up", "other"] = Query(default=""),
    event_family: list[str] | None = Query(default=None),
    cfg_command_source: list[str] | None = Query(default=None),
    physical_state: list[str] | None = Query(default=None),
    correlation_status: list[str] | None = Query(default=None),
    correlation_confidence: list[str] | None = Query(default=None),
    peer_name: str = Query(default="", max_length=200),
    data_source: list[str] | None = Query(default=None),
    keyword: str = Query(default="", max_length=500),
    start_time: str = Query(default="", max_length=100),
    end_time: str = Query(default="", max_length=100),
    page: int = Query(default=1, ge=1, le=200),
    page_size: int = Query(default=100, ge=1, le=500),
    sort_order: Literal["asc", "desc"] = "desc",
) -> GroundSyslogRecordPageDTO:
    request_id = uuid.uuid4().hex
    started = time.monotonic()
    filter_values = (
        train_id,
        mr_id,
        mr_name,
        mr_role,
        source_ip,
        system_name,
        facility,
        severity,
        identity_status,
        event_type,
        event_category,
        event_family,
        cfg_command_source,
        physical_state,
        correlation_status,
        correlation_confidence,
        peer_name,
        data_source,
        keyword,
        start_time,
        end_time,
    )
    bound_service = getattr(
        request.app.state, "ground_unattended_application_service", None
    )
    site_id = str(getattr(bound_service, "site_id", "") or "")
    app_logger.log_info(
        "GROUND_SYSLOG_QUERY_STARTED",
        _syslog_log_detail(
            request_id=request_id,
            site_id=site_id,
            run_id=run_id,
            page=page,
            page_size=page_size,
            filter_count=sum(bool(value) for value in filter_values),
            start_time=start_time,
            end_time=end_time,
        ),
    )
    try:
        service = _service(request)
        site_id = service.current_site_id()
        _check_expected_site(request, expected_site_id, site_id)
        result = service.syslog_records(
            site_id,
            run_id=run_id,
            train_id=train_id,
            mr_id=mr_id,
            mr_name=mr_name,
            mr_role=mr_role or "",
            source_ip=source_ip,
            system_name=system_name,
            facility=facility,
            severity=severity or "",
            identity_status=identity_status or "",
            event_type=event_type or "",
            event_category=event_category,
            event_family=event_family or "",
            cfg_command_source=cfg_command_source or "",
            physical_state=physical_state or "",
            correlation_status=correlation_status or "",
            correlation_confidence=correlation_confidence or "",
            peer_name=peer_name,
            data_source=data_source or "",
            keyword=keyword,
            start_time=start_time,
            end_time=end_time,
            page=page,
            page_size=page_size,
            sort_order=sort_order,
        )
        diagnostics = result.diagnostics
        response.headers["X-Request-ID"] = request_id
        app_logger.log_info(
            "GROUND_SYSLOG_QUERY_COMPLETED",
            _syslog_log_detail(
                request_id=request_id,
                site_id=site_id,
                run_id=run_id,
                page=page,
                page_size=page_size,
                filter_count=sum(bool(value) for value in filter_values),
                start_time=start_time,
                end_time=end_time,
                files_considered=diagnostics.files_considered,
                files_scanned=diagnostics.files_scanned,
                records_scanned=diagnostics.records_scanned,
                bytes_scanned=diagnostics.bytes_scanned,
                matched_count=result.total,
                returned_count=len(result.items),
                source_kind=diagnostics.source_kind,
                truncated=diagnostics.truncated,
                elapsed_ms=round((time.monotonic() - started) * 1000, 3),
            ),
        )
        return result
    except GroundUnattendedError as exc:
        app_logger.log_error(
            "GROUND_SYSLOG_QUERY_FAILED",
            _syslog_log_detail(
                request_id=request_id,
                site_id=site_id,
                run_id=run_id,
                page=page,
                page_size=page_size,
                filter_count=sum(bool(value) for value in filter_values),
                start_time=start_time,
                end_time=end_time,
                elapsed_ms=round((time.monotonic() - started) * 1000, 3),
                exception_type=type(exc).__name__,
            ),
        )
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "code": exc.code,
                "message": exc.message,
                "details": {"request_id": request_id},
            },
            headers={"X-Request-ID": request_id},
        ) from exc
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        details = (
            dict(detail.get("details") or {})
            if isinstance(detail.get("details"), dict)
            else {}
        )
        details["request_id"] = request_id
        app_logger.log_error(
            "GROUND_SYSLOG_QUERY_FAILED",
            _syslog_log_detail(
                request_id=request_id,
                site_id=site_id,
                run_id=run_id,
                page=page,
                page_size=page_size,
                filter_count=sum(bool(value) for value in filter_values),
                start_time=start_time,
                end_time=end_time,
                elapsed_ms=round((time.monotonic() - started) * 1000, 3),
                exception_type=type(exc).__name__,
            ),
        )
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "code": str(detail.get("code") or "GROUND_SYSLOG_UNAVAILABLE"),
                "message": str(
                    detail.get("message") or "Syslog 查询服务暂时不可用"
                ),
                "details": details,
            },
            headers={"X-Request-ID": request_id},
        ) from exc
    except Exception as exc:
        app_logger.log_error(
            "GROUND_SYSLOG_QUERY_FAILED",
            _syslog_log_detail(
                request_id=request_id,
                site_id=site_id,
                run_id=run_id,
                page=page,
                page_size=page_size,
                filter_count=sum(bool(value) for value in filter_values),
                start_time=start_time,
                end_time=end_time,
                elapsed_ms=round((time.monotonic() - started) * 1000, 3),
                exception_type=type(exc).__name__,
                traceback=traceback.format_exc(),
            ),
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "code": "GROUND_SYSLOG_QUERY_FAILED",
                "message": "Syslog 查询失败，请使用请求编号查看 Backend 日志",
                "details": {"request_id": request_id},
            },
            headers={"X-Request-ID": request_id},
        ) from exc


@router.post(
    "/syslog-delete-preview",
    response_model=GroundSyslogDeletePreviewDTO,
)
def preview_syslog_delete(
    request: Request,
    payload: GroundSyslogDeletePreviewRequestDTO,
) -> GroundSyslogDeletePreviewDTO:
    return _call(
        lambda: _service(request).preview_syslog_delete(
            _site_id(request),
            payload,
        )
    )


@router.post(
    "/syslog-delete",
    response_model=GroundSyslogDeleteAcceptedDTO,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_syslog_delete(
    request: Request,
    payload: GroundSyslogDeleteRequestDTO,
) -> GroundSyslogDeleteAcceptedDTO:
    return _call(
        lambda: _service(request).submit_syslog_delete(
            _site_id(request),
            payload,
        )
    )


@router.get("/timeline", response_model=GroundTimelinePageDTO)
def timeline(
    request: Request,
    run_id: str = Query(default="", max_length=100),
    train_id: str = Query(default="", max_length=100),
    event_type: str = Query(default="", max_length=100),
    query: str = Query(default="", max_length=500),
    mr_id: str = Query(default="", max_length=100),
    mr_role: str = Query(default="", pattern="^(CT|CW)?$"),
    start_at: str = Query(default="", max_length=64),
    end_at: str = Query(default="", max_length=64),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
) -> GroundTimelinePageDTO:
    return _call(
        lambda: _service(request).timeline(
            _site_id(request),
            run_id=run_id,
            train_id=train_id,
            event_type=event_type,
            query=query,
            mr_id=mr_id,
            mr_role=mr_role,
            start_at=start_at,
            end_at=end_at,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/deep-collections/tasks", response_model=GroundDeepTaskPageDTO)
def deep_tasks(
    request: Request,
    run_id: str = Query(default="", max_length=100),
    train_id: str = Query(default="", max_length=100),
    mr_role: str = Query(default="", max_length=20),
    state: str = Query(default="", max_length=30),
    query: str = Query(default="", max_length=200),
    start_at: str = Query(default="", max_length=100),
    end_at: str = Query(default="", max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    ascending: bool = False,
) -> GroundDeepTaskPageDTO:
    return _call(lambda: _service(request).deep_tasks(
        _site_id(request), run_id=run_id, train_id=train_id, mr_role=mr_role,
        state=state, query=query, start_at=start_at, end_at=end_at,
        page=page, page_size=page_size, ascending=ascending,
    ))


@router.get("/deep-collections", response_model=GroundDeepCollectionPageDTO)
def deep_collections(
    request: Request,
    run_id: str = Query(default="", max_length=100),
) -> GroundDeepCollectionPageDTO:
    return _call(
        lambda: _service(request).deep_collections(
            _site_id(request), run_id=run_id
        )
    )


@router.get("/deep-collections/records", response_model=GroundDeepCollectionRecordPageDTO)
def deep_collection_records(
    request: Request,
    run_id: str = Query(default="", max_length=100),
    train_id: str = Query(default="", max_length=100),
    mr_id: str = Query(default="", max_length=100),
    mr_role: str = Query(default="", max_length=20),
    operation_id: str = Query(default="", max_length=100),
    category: str = Query(default="ALL", max_length=30),
    keyword: str = Query(default="", max_length=500),
    cursor: str = Query(default="", max_length=20_000),
    limit: int = Query(default=200, ge=1, le=500),
) -> GroundDeepCollectionRecordPageDTO:
    return _call(
        lambda: _service(request).deep_collection_records(
            _site_id(request),
            run_id=run_id,
            train_id=train_id,
            mr_id=mr_id,
            mr_role=mr_role,
            operation_id=operation_id,
            category=category,
            keyword=keyword,
            cursor=cursor,
            limit=limit,
        )
    )


@router.get("/coverage", response_model=GroundDeepCollectionPageDTO)
def coverage(
    request: Request,
    run_id: str = Query(default="", max_length=100),
) -> GroundDeepCollectionPageDTO:
    return _call(
        lambda: _service(request).deep_collections(
            _site_id(request), run_id=run_id
        )
    )


@router.get("/operations/latest", response_model=GroundOperationDTO | None)
def latest_operation(request: Request) -> GroundOperationDTO | None:
    return _call(lambda: _service(request).latest_operation(_site_id(request)))


@router.get("/operations/active", response_model=GroundOperationDTO | None)
def active_operation(request: Request) -> GroundOperationDTO | None:
    return _call(lambda: _service(request).active_operation(_site_id(request)))


@router.get("/operations/{operation_id}", response_model=GroundOperationDTO)
def operation(request: Request, operation_id: str) -> GroundOperationDTO:
    return _call(
        lambda: _service(request).operation(_site_id(request), operation_id)
    )


@router.get("/archives", response_model=GroundArchivePageDTO)
def archives(request: Request, response: Response) -> GroundArchivePageDTO:
    request_id = uuid.uuid4().hex
    started = time.monotonic()
    service = getattr(
        request.app.state, "ground_unattended_application_service", None
    )
    site_id = str(getattr(service, "site_id", "") or "")
    paths = getattr(service, "paths", None)
    site_root = str(paths.site_dir(site_id)) if paths is not None and site_id else ""
    archive_root = (
        str(paths.ground_unattended_archives_dir(site_id))
        if paths is not None and site_id
        else ""
    )
    index_path = (
        str(paths.ground_unattended_db_path(site_id))
        if paths is not None and site_id
        else ""
    )
    detail = _syslog_log_detail(
        request_id=request_id,
        site_id=site_id,
        site_root=site_root,
        archive_root=archive_root,
        index_path=index_path,
    )
    try:
        result = _service(request).archives(_site_id(request))
        response.headers["X-Request-ID"] = request_id
        app_logger.log_info(
            "GROUND_ARCHIVES_QUERY_COMPLETED",
            f"{detail} returned_count={len(result.items)} "
            f"elapsed_ms={round((time.monotonic() - started) * 1000, 3)}",
        )
        return result
    except HTTPException:
        response.headers["X-Request-ID"] = request_id
        raise
    except GroundUnattendedError as exc:
        app_logger.log_error(
            "GROUND_ARCHIVES_QUERY_FAILED",
            f"{detail} exception_type={type(exc).__name__} "
            f"failure_code={exc.code} elapsed_ms={round((time.monotonic() - started) * 1000, 3)}",
        )
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "code": exc.code,
                "message": exc.message,
                "details": {"request_id": request_id},
            },
            headers={"X-Request-ID": request_id},
        ) from exc
    except Exception as exc:
        app_logger.log_error(
            "GROUND_ARCHIVES_QUERY_FAILED",
            f"{detail} exception_type={type(exc).__name__} "
            f"elapsed_ms={round((time.monotonic() - started) * 1000, 3)} "
            f"traceback={traceback.format_exc()}",
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "code": "GROUND_ARCHIVES_QUERY_FAILED",
                "message": "历史归档查询失败，请使用请求编号查看 Backend 日志",
                "details": {"request_id": request_id},
            },
            headers={"X-Request-ID": request_id},
        ) from exc


@router.get("/archives/{archive_id}", response_model=GroundArchiveDTO)
def archive(request: Request, archive_id: str) -> GroundArchiveDTO:
    return _call(lambda: _service(request).archive(_site_id(request), archive_id))


@router.get(
    "/archives/{archive_id}/detail",
    response_model=GroundArchiveDetailDTO,
)
def archive_detail(
    request: Request, archive_id: str
) -> GroundArchiveDetailDTO:
    return _call(
        lambda: _service(request).archive_detail(
            _site_id(request), archive_id
        )
    )


@router.post(
    "/archives/{archive_id}/verify",
    response_model=GroundArchiveDetailDTO,
)
def verify_archive(
    request: Request, archive_id: str
) -> GroundArchiveDetailDTO:
    return _call(
        lambda: _service(request).archive_detail(
            _site_id(request), archive_id, verify=True
        )
    )


@router.get("/archives/{archive_id}/summary-download")
def download_archive_summary(request: Request, archive_id: str) -> Response:
    item = _call(lambda: _service(request).archive(_site_id(request), archive_id))
    content = (
        json.dumps(item.summary, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    )
    return Response(
        content=content,
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{item.run_date}_ground_unattended_summary.json"'
            )
        },
    )


@router.get("/artifacts/{archive_id}/download")
def download_archive_artifact(
    request: Request, archive_id: str
) -> FileResponse:
    path, file_name, size_bytes, sha256 = _call(
        lambda: _service(request).archive_artifact(
            _site_id(request), archive_id
        )
    )
    return FileResponse(
        path,
        filename=file_name,
        media_type="application/zip",
        headers={
            "Content-Length": str(size_bytes),
            "X-Content-SHA256": sha256,
        },
    )


@router.get("/artifacts/{archive_id}/summary-download")
def download_archive_summary_artifact(
    request: Request, archive_id: str
) -> Response:
    return download_archive_summary(request, archive_id)


@router.post("/archives/open-directory", response_model=DesktopActionDTO)
def open_archive_directory(request: Request) -> DesktopActionDTO:
    return _call(lambda: _service(request).open_archive_directory(_site_id(request)))


@router.delete(
    "/archives/{archive_id}",
    response_model=GroundActionResponseDTO,
    status_code=status.HTTP_202_ACCEPTED,
)
def delete_archive(
    request: Request,
    archive_id: str,
    payload: GroundArchiveDeleteRequestDTO,
) -> GroundActionResponseDTO:
    return _call(
        lambda: _service(request).request_delete_archive(
            _site_id(request),
            archive_id,
            confirmed=payload.explicit_confirmation,
        )
    )


def _ping_query_call(
    request: Request,
    response: Response,
    *,
    query_kind: str,
    run_id: str,
    train_id: str,
    mr_id: str,
    target_ip: str,
    callback,
) -> GroundPingSeriesDTO:
    request_id = uuid.uuid4().hex
    started = time.monotonic()
    bound_service = getattr(
        request.app.state,
        "ground_unattended_application_service",
        None,
    )
    site_id = str(getattr(bound_service, "site_id", "") or "")
    base_detail = {
        "request_id": request_id,
        "query_kind": query_kind,
        "site_id": site_id,
        "run_id": run_id,
        "train_id": train_id,
        "mr_id": mr_id,
        "target_ip": target_ip,
    }
    app_logger.log_info(
        "GROUND_PING_QUERY_STARTED",
        _syslog_log_detail(**base_detail),
    )
    try:
        service = _service(request)
        site_id = service.current_site_id()
        result = callback(service, site_id)
        diagnostics = result.diagnostics
        diagnostics.request_id = request_id
        response.headers["X-Request-ID"] = request_id
        app_logger.log_info(
            "GROUND_PING_QUERY_COMPLETED",
            _syslog_log_detail(
                **{
                    **base_detail,
                    "site_id": site_id,
                    "resolved_train_ids": ",".join(
                        diagnostics.resolved_train_ids
                    ),
                    "resolved_mr_ids": ",".join(
                        diagnostics.resolved_mr_ids
                    ),
                    "files_considered": diagnostics.files_considered,
                    "files_scanned": diagnostics.files_scanned,
                    "records_scanned": diagnostics.records_scanned,
                    "matched_count": result.raw_sample_count,
                    "bytes_scanned": diagnostics.bytes_scanned,
                    "source_kind": diagnostics.source_kind,
                    "data_availability": diagnostics.data_availability,
                    "no_data_reason": diagnostics.no_data_reason,
                    "elapsed_ms": round(
                        (time.monotonic() - started) * 1000,
                        3,
                    ),
                }
            ),
        )
        return result
    except GroundUnattendedError as exc:
        app_logger.log_error(
            "GROUND_PING_QUERY_FAILED",
            _syslog_log_detail(
                **{
                    **base_detail,
                    "site_id": site_id,
                    "elapsed_ms": round(
                        (time.monotonic() - started) * 1000,
                        3,
                    ),
                    "exception_type": type(exc).__name__,
                    "failure_code": exc.code,
                    "traceback": traceback.format_exc(),
                }
            ),
        )
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "code": exc.code,
                "message": exc.message,
                "details": {"request_id": request_id},
            },
            headers={"X-Request-ID": request_id},
        ) from exc
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        app_logger.log_error(
            "GROUND_PING_QUERY_FAILED",
            _syslog_log_detail(
                **{
                    **base_detail,
                    "site_id": site_id,
                    "elapsed_ms": round(
                        (time.monotonic() - started) * 1000,
                        3,
                    ),
                    "exception_type": type(exc).__name__,
                    "failure_code": str(
                        detail.get("code") or "GROUND_PING_UNAVAILABLE"
                    ),
                    "traceback": traceback.format_exc(),
                }
            ),
        )
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "code": str(
                    detail.get("code") or "GROUND_PING_UNAVAILABLE"
                ),
                "message": str(
                    detail.get("message")
                    or "长 Ping 查询服务暂时不可用"
                ),
                "details": {"request_id": request_id},
            },
            headers={"X-Request-ID": request_id},
        ) from exc
    except Exception as exc:
        app_logger.log_error(
            "GROUND_PING_QUERY_FAILED",
            _syslog_log_detail(
                **{
                    **base_detail,
                    "site_id": site_id,
                    "elapsed_ms": round(
                        (time.monotonic() - started) * 1000,
                        3,
                    ),
                    "exception_type": type(exc).__name__,
                    "failure_code": "GROUND_PING_QUERY_FAILED",
                    "traceback": traceback.format_exc(),
                }
            ),
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "code": "GROUND_PING_QUERY_FAILED",
                "message": "长 Ping 查询失败，请使用请求编号查看 Backend 日志",
                "details": {"request_id": request_id},
            },
            headers={"X-Request-ID": request_id},
        ) from exc


def _call(callback):
    try:
        return callback()
    except GroundUnattendedError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


def _syslog_log_detail(**values: object) -> str:
    return " ".join(
        f"{key}={str(value).replace(chr(13), chr(92) + 'r').replace(chr(10), chr(92) + 'n')}"
        for key, value in values.items()
    )


__all__ = ["router"]
