from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import Field, field_validator, model_validator

from netconsole.backend.api.task_router import task_dto
from netconsole.models.api.common import ApiModel
from netconsole.models.api.task import TaskDTO
from netconsole.application.device_batch_import_receipt_export import DeviceBatchImportReceiptExportService
from netconsole.services.web_artifacts import WebArtifactError

router = APIRouter(prefix="/v2/integer/catalog/device-batch-import", tags=["devices"])


class DeviceBatchImportReceiptRow(ApiModel):
    line: int = Field(ge=2)
    device_id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(pattern=r"^(switch|ac|fit_ap|mr|other)$")
    primary_address: str | None = Field(min_length=1, max_length=128)
    backup_address: str | None = Field(default=None, max_length=128)

    @field_validator("device_id")
    @classmethod
    def valid_integer_id(cls, value: str) -> str:
        if int(value) > 9_223_372_036_854_775_807:
            raise ValueError("设备 ID 超出整数范围")
        return value


class DeviceBatchImportReceiptExportRequest(ApiModel):
    site_id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    requested_launch_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    destination_label: str = Field(min_length=1, max_length=200)
    rows: list[DeviceBatchImportReceiptRow] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_receipt_rows(self) -> DeviceBatchImportReceiptExportRequest:
        if len({row.device_id for row in self.rows}) != len(self.rows):
            raise ValueError("设备回执包含重复设备 ID")
        if len({row.line for row in self.rows}) != len(self.rows):
            raise ValueError("设备回执包含重复来源行")
        return self


@router.post("/receipt/exports", response_model=TaskDTO, status_code=status.HTTP_202_ACCEPTED)
def start_receipt_export(request: Request, payload: DeviceBatchImportReceiptExportRequest) -> TaskDTO:
    service = DeviceBatchImportReceiptExportService(
        request.app.state.paths,
        request.app.state.system_maintenance_service.export_adapter,
        request.app.state.web_artifact_store,
    )
    rows = [row.model_dump() for row in payload.rows]
    try:
        task_id = service.start(payload.site_id, payload.requested_launch_id, payload.destination_label, rows)
    except WebArtifactError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="回执导出暂时不可用") from exc
    snapshot = request.app.state.task_service.get_task(task_id)
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="回执导出任务未写入任务中心")
    return task_dto(snapshot)
