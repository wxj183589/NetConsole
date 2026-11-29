from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse

from netconsole.backend.api.error_mapping import map_api_errors
from netconsole.backend.api.feature_access import require_feature
from netconsole.models.api.config_collection import (
    ConfigActionRequest,
    ConfigConfirmationDTO,
    ConfigConfirmationRequest,
    ConfigDirectoryDTO,
    ConfigDeviceDiffRequest,
    ConfigDeviceIdsRequest,
    ConfigDevicePageDTO,
    ConfigSnapshotDiffRequest,
    ConfigSnapshotExportRequest,
    ConfigSnapshotIdsRequest,
    ConfigSnapshotDTO,
    ConfigTaskReferenceDTO,
    ConfigTaskStatusDTO,
)
from netconsole.services.config_collection_web_service import ConfigCollectionApplicationService
from netconsole.services.file_contract import artifact_media_type


router = APIRouter(prefix="/config-collection", tags=["config-collection"])


def _service(request: Request) -> ConfigCollectionApplicationService:
    service = getattr(request.app.state, "config_collection_service", None)
    if service is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="配置采集 Web 服务未接线")
    return service


def _site_id(request: Request) -> str:
    return _service(request).current_site_id()


@router.get("/devices", response_model=ConfigDevicePageDTO)
def list_devices(
    request: Request,
    search: str = Query(default="", max_length=200),
    group_filter: str = Query(default="", max_length=40),
    group_values: list[str] = Query(default=[], max_length=20),
    work_scope_status: str = Query(
        default="included",
        pattern="^(all|included|excluded)$",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> ConfigDevicePageDTO:
    return _query(
        lambda: _service(request).list_devices(
            _site_id(request),
            search=search,
            group_filter=group_filter,
            group_values=group_values,
            work_scope_status=work_scope_status,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/devices/{device_id}/snapshots", response_model=list[ConfigSnapshotDTO])
def list_snapshots(
    request: Request,
    device_id: int,
    snapshot_type: str = Query(default="", alias="type", max_length=20),
) -> list[ConfigSnapshotDTO]:
    return _query(lambda: _service(request).list_snapshots(_site_id(request), device_id, snapshot_type))


@router.post(
    "/actions",
    response_model=list[ConfigTaskReferenceDTO],
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.config_collection.fetch"))],
)
def submit_collection(request: Request, payload: ConfigActionRequest) -> list[ConfigTaskReferenceDTO]:
    return _query(lambda: _service(request).submit_collection(_site_id(request), payload.action, payload.device_ids))


@router.post("/snapshots/{snapshot_id}/content", response_model=ConfigTaskReferenceDTO, status_code=status.HTTP_202_ACCEPTED)
def load_snapshot_content(request: Request, snapshot_id: int) -> ConfigTaskReferenceDTO:
    return _query(lambda: _service(request).submit_snapshot_content(_site_id(request), snapshot_id))


@router.post(
    "/devices/{device_id}/diff/latest",
    response_model=ConfigTaskReferenceDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.config_collection.diff"))],
)
def compare_latest_snapshots(request: Request, device_id: int) -> ConfigTaskReferenceDTO:
    return _query(lambda: _service(request).submit_latest_diff(_site_id(request), device_id))


@router.post(
    "/diff/snapshots",
    response_model=ConfigTaskReferenceDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.config_collection.diff"))],
)
def compare_snapshot_pair(request: Request, payload: ConfigSnapshotDiffRequest) -> ConfigTaskReferenceDTO:
    return _query(
        lambda: _service(request).submit_snapshot_diff(
            _site_id(request), payload.left_snapshot_id, payload.right_snapshot_id
        )
    )


@router.post(
    "/diff/devices",
    response_model=ConfigTaskReferenceDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.config_collection.diff"))],
)
def compare_device_pair(request: Request, payload: ConfigDeviceDiffRequest) -> ConfigTaskReferenceDTO:
    return _query(
        lambda: _service(request).submit_device_diff(
            _site_id(request), payload.left_device_id, payload.right_device_id
        )
    )


@router.get("/tasks", response_model=list[ConfigTaskStatusDTO])
def list_tasks(request: Request, limit: int = Query(default=100, ge=1, le=200)) -> list[ConfigTaskStatusDTO]:
    return _query(lambda: _service(request).list_tasks(_site_id(request), limit))


@router.get("/tasks/{task_id}", response_model=ConfigTaskStatusDTO)
def get_task(request: Request, task_id: str, diff_filter: str = Query(default="all", max_length=20)) -> ConfigTaskStatusDTO:
    result = _query(lambda: _service(request).get_task(_site_id(request), task_id, diff_filter))
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置任务不存在")
    return result


@router.post("/tasks/{task_id}/cancel", response_model=ConfigTaskStatusDTO)
def cancel_task(request: Request, task_id: str) -> ConfigTaskStatusDTO:
    result = _query(lambda: _service(request).cancel_task(_site_id(request), task_id))
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置任务不存在")
    return result


@router.post(
    "/snapshots/delete/issue",
    response_model=ConfigConfirmationDTO,
    dependencies=[Depends(require_feature("capability.config_collection.delete"))],
)
def issue_snapshot_delete(request: Request, payload: ConfigSnapshotIdsRequest) -> ConfigConfirmationDTO:
    return _query(lambda: _service(request).issue_snapshot_delete(_site_id(request), payload.snapshot_ids))


@router.post(
    "/snapshots/delete/confirm",
    response_model=ConfigTaskReferenceDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.config_collection.delete"))],
)
def confirm_snapshot_delete(request: Request, payload: ConfigConfirmationRequest) -> ConfigTaskReferenceDTO:
    return _query(
        lambda: _service(request).confirm_snapshot_delete(
            _site_id(request), payload.confirmation_token, payload.digest
        )
    )


@router.post(
    "/actions/save-force/preview",
    response_model=ConfigConfirmationDTO,
    dependencies=[Depends(require_feature("capability.config_collection.save_force"))],
)
def preview_save_force(request: Request, payload: ConfigDeviceIdsRequest) -> ConfigConfirmationDTO:
    return _query(lambda: _service(request).preview_save_force(_site_id(request), payload.device_ids))


@router.post(
    "/actions/save-force/confirm",
    response_model=ConfigTaskReferenceDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.config_collection.save_force"))],
)
def confirm_save_force(request: Request, payload: ConfigConfirmationRequest) -> ConfigTaskReferenceDTO:
    return _query(
        lambda: _service(request).confirm_save_force(_site_id(request), payload.confirmation_token, payload.digest)
    )


@router.post(
    "/exports/diff",
    response_model=ConfigTaskReferenceDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.config_collection.export"))],
)
def export_diff(
    request: Request,
    payload: ConfigSnapshotDiffRequest,
    export_format: Literal["diff", "txt", "json", "versions"] = "diff",
) -> ConfigTaskReferenceDTO:
    return _query(
        lambda: _service(request).submit_diff_export(
            _site_id(request), payload.left_snapshot_id, payload.right_snapshot_id, export_format
        )
    )


@router.post(
    "/exports/snapshots",
    response_model=ConfigTaskReferenceDTO,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_feature("capability.config_collection.export"))],
)
def export_snapshots(request: Request, payload: ConfigSnapshotExportRequest) -> ConfigTaskReferenceDTO:
    return _query(lambda: _service(request).submit_snapshots_export(_site_id(request), payload.snapshot_ids))


@router.post(
    "/desktop-actions/open-directory",
    response_model=ConfigDirectoryDTO,
    dependencies=[Depends(require_feature("capability.config_collection.open_directory"))],
)
def directory_info(request: Request, directory_kind: str = Query(default="config_exports", max_length=30)) -> ConfigDirectoryDTO:
    return _query(lambda: _service(request).directory_info(_site_id(request), directory_kind))


@router.get(
    "/artifacts/{artifact_id}",
    response_class=FileResponse,
    dependencies=[Depends(require_feature("capability.config_collection.download"))],
)
def download_artifact(request: Request, artifact_id: str) -> FileResponse:
    path, filename = _query(lambda: _service(request).open_artifact(_site_id(request), artifact_id))
    return FileResponse(path, filename=filename, media_type=artifact_media_type(filename))


def _query(callback):
    with map_api_errors(
        "配置中心数据库暂时不可读",
        io_detail="配置中心后台任务暂时不可用",
    ):
        try:
            return callback()
        except HTTPException:
            raise
        except (FileNotFoundError, KeyError, UnicodeError) as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc) or "配置资源不存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


__all__ = ["router"]
