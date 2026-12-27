from __future__ import annotations

from uuid import uuid4

from netconsole.core.paths import PathResolver
from netconsole.services.device_management_web_service import MANAGED_DEVICE_CSV_ARTIFACT_SOURCE, MANAGED_DEVICE_CSV_TASK_TYPE, WEB_TASK_OWNER
from netconsole.services.export.export_task_builders import table_csv_spec
from netconsole.services.web_artifacts import WebArtifactError, WebArtifactStore
from netconsole.services.web_export_process_adapter import WebExportProcessAdapter


class DeviceBatchImportReceiptExportService:
    def __init__(
        self,
        paths: PathResolver,
        export_adapter: WebExportProcessAdapter,
        artifact_store: WebArtifactStore,
    ) -> None:
        self.paths = paths
        self.export_adapter = export_adapter
        self.artifact_store = artifact_store

    def start(self, site_id: str, launch_id: str, destination_label: str, rows: list[dict[str, object]]) -> str:
        task_id = f"device-export-{uuid4().hex}"
        reservation = self.artifact_store.reserve(
            site_id=site_id,
            owner=WEB_TASK_OWNER,
            source=MANAGED_DEVICE_CSV_ARTIFACT_SOURCE,
            artifact_type="csv",
            task_id=task_id,
            task_type=MANAGED_DEVICE_CSV_TASK_TYPE,
            output_root=self.paths.site_files_dir(site_id) / "web_artifacts" / "device_batch_import_receipts",
            preferred_name="设备批量导入回执.csv",
            use_display_name_as_file_name=True,
            context={"launch_id": launch_id},
        )
        rows = [{"destination": destination_label, **row} for row in rows]
        job = table_csv_spec(
            reservation.output_path,
            columns=[
                ("目标组织", "destination"),
                ("来源行", "line"),
                ("设备 ID", "device_id"),
                ("设备名称", "name"),
                ("类型", "kind"),
                ("主地址", "primary_address"),
                ("备用地址", "backup_address"),
            ],
            rows=rows,
            title="设备批量导入回执",
            open_dir_on_success=False,
            allow_inline_rows=True,
            inline_reason="最多 100 行的已核验批量导入回执",
        ).to_job(task_id)

        def completed(value) -> None:
            if value.exit_code == 0 and not value.cancelled:
                try:
                    self.artifact_store.complete(reservation)
                    return
                except WebArtifactError:
                    pass
            self.artifact_store.fail(reservation)

        try:
            self.export_adapter.start_export(
                job,
                task_name="设备批量导入回执导出",
                owner=WEB_TASK_OWNER,
                task_type=reservation.task_type,
                public_result={
                    "artifact_id": reservation.artifact_id,
                    "artifact_name": reservation.display_name,
                    "artifact_source": reservation.source,
                    "artifact_type": reservation.artifact_type,
                },
                on_complete=completed,
            )
        except Exception:
            self.artifact_store.fail(reservation)
            raise
        return task_id
