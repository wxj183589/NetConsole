from fastapi import APIRouter, Depends, HTTPException, Query, Request

from netconsole.backend.api.feature_access import require_feature
from netconsole.backend.api.site_scope import same_site_reference
from netconsole.services.command_template_library import (
    CommandTemplateDefinition,
    CommandTemplateLibrary,
    CommandTemplateRevision,
    SavedTemplateParameters,
    SavedTemplatePreview,
    TemplateRevisionConflict,
)
from netconsole.services.device_config_deployment import deployment_enabled
from netconsole.services.device_task_export_service import TaskLogExportFilters
from netconsole.services.device_task_service import (
    DeviceTaskApplicationService,
    DeviceTaskReference,
    DeviceTaskRequest,
    DeviceTaskSchedule,
    DeviceTaskScheduleView,
    DeviceTaskTargetChanged,
    FIT_AP_TASK_COMMANDS,
    upgrade_lab_enabled,
)
from netconsole.services.h3c_command_template import (
    CommandTemplatePreview,
    CommandTemplatePreviewRequest,
    TemplatePreviewError,
    preview_command_template,
)
from netconsole.services.job_center.task_application_service import TaskResourceConflictError


router = APIRouter(prefix="/device-operations", tags=["device-operations"])


def _service(request: Request) -> DeviceTaskApplicationService:
    return request.app.state.device_task_application_service


def _site(request: Request, expected_site: str = "") -> str:
    site = request.app.state.device_management_service.current_site_id()
    if expected_site and not same_site_reference(request.app.state.paths, expected_site, site):
        raise HTTPException(status_code=409, detail="当前局点已切换，请重新打开任务")
    return site


def _library(request: Request) -> CommandTemplateLibrary:
    return _service(request).template_library(_site(request))


def _require_task_kind(request: Request, kind: object) -> None:
    if kind in {"configuration", "backup"}:
        require_feature("capability.config_collection.fetch")(request)
    if kind == "config_diff":
        require_feature("capability.config_collection.diff")(request)
    if kind in {"config_diff", "config_preview", "config_generate", "config_deploy_preview", "config_deploy"}:
        require_feature("capability.config_collection.export")(request)
    if kind == "health":
        require_feature("capability.devices.collect")(request)


@router.get("/organizations")
def target_organizations(request: Request) -> list[dict[str, str]]:
    require_feature("module.rail_infrastructure")(request)
    return _service(request).organizations(_site(request))


@router.get("/capabilities", dependencies=[Depends(require_feature("module.devices"))])
def device_task_capabilities() -> dict[str, bool | list[str]]:
    return {
        "upgrade_lab": upgrade_lab_enabled(),
        "config_deploy_lab": deployment_enabled(),
        "fit_ap_tasks": list(FIT_AP_TASK_COMMANDS),
    }


@router.post("/templates/preview", response_model=CommandTemplatePreview)
def preview_template(payload: CommandTemplatePreviewRequest) -> CommandTemplatePreview:
    try:
        return preview_command_template(payload)
    except TemplatePreviewError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/templates", response_model=list[CommandTemplateRevision])
def list_templates(request: Request) -> list[CommandTemplateRevision]:
    try:
        return _library(request).list()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/templates", response_model=CommandTemplateRevision, status_code=201)
def create_template(request: Request, payload: CommandTemplateDefinition, offline_configuration: bool = False) -> CommandTemplateRevision:
    if offline_configuration:
        _require_task_kind(request, "config_generate")
    try:
        return _library(request).save(payload, offline_configuration=offline_configuration)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/templates/saved-preview", response_model=SavedTemplatePreview)
def preview_saved_template(request: Request, payload: SavedTemplateParameters) -> SavedTemplatePreview:
    try:
        return _library(request).preview(payload)[1]
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="模板不存在") from exc
    except TemplateRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/templates/{template_id}/versions", response_model=list[CommandTemplateRevision])
def template_versions(request: Request, template_id: str) -> list[CommandTemplateRevision]:
    try:
        return _library(request).versions(template_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="模板不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/templates/{template_id}", response_model=CommandTemplateRevision)
def update_template(
    request: Request, template_id: str, payload: CommandTemplateDefinition,
    expected_version: int = Query(ge=1),
    offline_configuration: bool = False,
) -> CommandTemplateRevision:
    if offline_configuration:
        _require_task_kind(request, "config_generate")
    try:
        return _library(request).save(payload, template_id=template_id, expected_version=expected_version, offline_configuration=offline_configuration)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="模板不存在") from exc
    except TemplateRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tasks/preflight", dependencies=[Depends(require_feature("module.devices"))])
def preflight_device_task(request: Request, payload: DeviceTaskRequest, expected_site: str = "") -> dict[str, object]:
    _require_task_kind(request, payload.kind)
    if payload.organization_uid is not None:
        require_feature("module.rail_infrastructure")(request)
    try:
        return _service(request).preflight(_site(request, expected_site), payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="模板不存在") from exc
    except TemplateRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tasks", response_model=DeviceTaskReference, status_code=202,
             dependencies=[Depends(require_feature("module.devices"))])
def start_device_task(request: Request, payload: DeviceTaskRequest, expected_site: str = "") -> DeviceTaskReference:
    _require_task_kind(request, payload.kind)
    if payload.organization_uid is not None:
        require_feature("module.rail_infrastructure")(request)
    try:
        return _service(request).start(_site(request, expected_site), payload)
    except DeviceTaskTargetChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TaskResourceConflictError as exc:
        raise HTTPException(status_code=409, detail="已有设备任务正在处理一个或多个目标") from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="模板不存在") from exc
    except TemplateRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/schedules", response_model=list[DeviceTaskScheduleView],
            dependencies=[Depends(require_feature("module.devices"))])
def list_device_schedules(request: Request) -> list[DeviceTaskScheduleView]:
    return _service(request).list_schedules(_site(request))


@router.delete("/schedules/{task_id}", status_code=204,
               dependencies=[Depends(require_feature("module.devices"))])
def cancel_device_schedule(request: Request, task_id: str) -> None:
    try:
        _service(request).cancel_schedule(_site(request), task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务计划不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/tasks/{task_id}/result")
def device_task_result(request: Request, task_id: str, expected_site: str = "") -> dict[str, object]:
    try:
        return _service(request).result(_site(request, expected_site), task_id, include_inventory=True)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="设备任务不存在") from exc


@router.post("/tasks/{task_id}/log-exports", status_code=202)
def export_device_task_logs(
    request: Request, task_id: str, filters: TaskLogExportFilters, expected_site: str = "",
) -> dict[str, str]:
    require_feature("module.task_center")(request)
    require_feature("capability.logs.export")(request)
    try:
        service = request.app.state.device_task_export_service
        return service.start_logs(_site(request, expected_site), task_id, filters)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/exports", status_code=202)
def export_device_task(
    request: Request, task_id: str, format: str | None = None, expected_site: str = "",
) -> dict[str, str]:
    site = _site(request, expected_site)
    try:
        return request.app.state.device_task_export_service.start(site, task_id, format)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="设备任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/retry", response_model=DeviceTaskReference, status_code=202,
             dependencies=[Depends(require_feature("module.devices"))])
def retry_device_task(
    request: Request, task_id: str, expected_site: str = "", device_uuid: str | None = None,
) -> DeviceTaskReference:
    service = _service(request)
    site = _site(request, expected_site)
    try:
        _require_task_kind(request, service.result(site, task_id).get("kind"))
        return service.retry(site, task_id, device_uuid=device_uuid)
    except TaskResourceConflictError as exc:
        raise HTTPException(status_code=409, detail="已有设备任务正在处理一个或多个目标") from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="设备任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
