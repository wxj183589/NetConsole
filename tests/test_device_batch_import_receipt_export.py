from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.device_batch_import_receipt_export import DeviceBatchImportReceiptExportService
from netconsole.backend.api.device_batch_import_export_router import DeviceBatchImportReceiptExportRequest
from netconsole.backend.api.device_batch_import_export_router import router
from netconsole.models.task_snapshot import TaskSnapshot
from netconsole.models.task_state import TaskState


class _Paths:
    def site_files_dir(self, site_id: str) -> Path:
        return Path("/site") / site_id / "files"


class _Artifacts:
    def __init__(self) -> None:
        self.completed = []
        self.failed = []

    def reserve(self, **values):
        self.values = values
        return SimpleNamespace(
            output_path=Path("/site/8/files/web_artifacts/device_batch_import_receipts/receipt.csv"),
            task_type=values["task_type"],
            artifact_id="artifact-id",
            display_name=values["preferred_name"],
            source=values["source"],
            artifact_type=values["artifact_type"],
        )

    def complete(self, reservation) -> None:
        self.completed.append(reservation)

    def fail(self, reservation) -> None:
        self.failed.append(reservation)


class _Export:
    def start_export(self, job, **values) -> None:
        self.job = job
        self.values = values


class _TaskService:
    def get_task(self, task_id: str) -> TaskSnapshot:
        return TaskSnapshot(
            task_id=task_id,
            task_type="web_export_device_csv",
            task_name="设备批量导入回执导出",
            status=TaskState.RUNNING,
            created_time="now",
            updated_time="now",
        )


def _row(device_id: str = "42") -> dict[str, object]:
    return {
        "line": 2,
        "device_id": device_id,
        "name": "Switch A",
        "kind": "switch",
        "primary_address": "192.0.2.1",
        "backup_address": None,
    }


def test_receipt_export_uses_managed_csv_artifact_and_shared_export_worker() -> None:
    artifacts = _Artifacts()
    export = _Export()
    service = DeviceBatchImportReceiptExportService(_Paths(), export, artifacts)

    task_id = service.start("8", "a" * 32, "Line A", [_row()])

    assert task_id == export.job.job_id
    assert artifacts.values["source"] == "device_csv_export"
    assert artifacts.values["context"] == {"launch_id": "a" * 32}
    assert export.job.job_type == "table_csv"
    assert export.job.params["payload"]["source"]["rows"] == [{"destination": "Line A", **_row()}]
    assert export.values["public_result"]["artifact_id"] == "artifact-id"
    assert not artifacts.failed

    export.values["on_complete"](SimpleNamespace(exit_code=0, cancelled=False))
    assert artifacts.completed


def test_receipt_request_rejects_duplicate_ids_and_oversized_integer_ids() -> None:
    base = {
        "site_id": "8",
        "requested_launch_id": "a" * 32,
        "destination_label": "Line A",
        "rows": [_row()],
    }
    assert DeviceBatchImportReceiptExportRequest.model_validate(base).rows[0].device_id == "42"

    with pytest.raises(ValueError):
        DeviceBatchImportReceiptExportRequest.model_validate(base | {"rows": [_row(), _row()]})
    with pytest.raises(ValueError):
        DeviceBatchImportReceiptExportRequest.model_validate(base | {"rows": [_row("9223372036854775808")]})


@pytest.mark.parametrize("addresses", [{}, {"primary_address": None, "backup_address": "192.0.2.12"}])
def test_receipt_export_route_returns_a_task_center_task(addresses: dict[str, str | None]) -> None:
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.state.paths = _Paths()
    app.state.system_maintenance_service = SimpleNamespace(export_adapter=_Export())
    app.state.web_artifact_store = _Artifacts()
    app.state.task_service = _TaskService()
    payload = {
        "site_id": "8",
        "requested_launch_id": "a" * 32,
        "destination_label": "Line A",
        "rows": [_row() | addresses],
    }

    with TestClient(app) as client:
        response = client.post("/api/v2/integer/catalog/device-batch-import/receipt/exports", json=payload)

    assert response.status_code == 202
    assert response.json()["type"] == "web_export_device_csv"
    assert response.json()["id"].startswith("device-export-")
    assert app.state.system_maintenance_service.export_adapter.job.params["payload"]["source"]["rows"] == [
        {"destination": "Line A", **(_row() | addresses)},
    ]
