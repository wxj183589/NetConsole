"""Submit rail engineering edits through the existing durable desktop job transport."""
from collections.abc import Callable
from dataclasses import dataclass
import os
from pathlib import Path
from uuid import uuid4

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.api.ac_management import AcWebTaskDTO
from netconsole.repositories.ac_repository import AcRepository
from netconsole.services.rail_transit.base_data_write_guard import BaseDataWriteGuard, BaseDataWriteGuardError
from netconsole.services.background_job import BackgroundJob
from netconsole.services.fit_ap_import_export import normalize_ap_direction
from netconsole.services.job_center.local_process_adapter import LocalProcessAdapter, LocalProcessCompletion
from netconsole.utils.mileage import mileage_storage_text


class RailApEngineeringError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code



@dataclass
class RailApEngineeringService:
    paths: PathResolver
    process_adapter: LocalProcessAdapter
    resolve_ac: Callable
    task_dto: Callable
    cleanup_task: Callable
    task_owner: str
    guard: BaseDataWriteGuard

    def authorize(self, site_id: str) -> None:
        try:
            self.guard.authorize_apply(site_id, explicit_confirmation=True)
        except BaseDataWriteGuardError as exc:
            raise RailApEngineeringError(exc.code, str(exc)) from exc

    def start_fit_ap_metadata_import(self, site_id: str, *, file_name: str, content: bytes) -> AcWebTaskDTO:
        self.authorize(site_id)
        suffix = Path(str(file_name or "")).suffix.casefold()
        if suffix not in {".csv", ".xlsx"}:
            raise RailApEngineeringError("IMPORT_TYPE_INVALID", "FIT-AP 元数据只支持 CSV 或 XLSX")
        if not content:
            raise RailApEngineeringError("IMPORT_EMPTY", "FIT-AP 元数据导入文件为空")
        if len(content) > 20 * 1024 * 1024:
            raise RailApEngineeringError("IMPORT_TOO_LARGE", "FIT-AP 元数据导入文件不能超过 20 MiB")
        task_id = f"ac-web-metadata-{uuid4().hex}"
        input_root = self.paths.trackside_ap_outputs_dir(site_id) / "web_imports"
        input_path = (input_root / f"{task_id}{suffix}").resolve()
        if input_root.resolve() not in input_path.parents:
            raise RailApEngineeringError("IMPORT_PATH_INVALID", "FIT-AP 元数据暂存路径无效")
        pending = input_path.with_suffix(f"{suffix}.tmp")
        try:
            input_root.mkdir(parents=True, exist_ok=True)
            pending.write_bytes(content)
            os.replace(pending, input_path)
        except OSError as exc:
            pending.unlink(missing_ok=True)
            raise RailApEngineeringError("IMPORT_STAGE_FAILED", "FIT-AP 元数据导入文件暂存失败") from exc

        def completed(_value: LocalProcessCompletion) -> None:
            self.cleanup_task(site_id, task_id)

        try:
            self.process_adapter.start_job(
                BackgroundJob(
                    job_id=task_id,
                    task_type="fit_ap_metadata_import",
                    params={
                        "site_name": site_id,
                        "db_path": str(self.paths.site_db_path(site_id)),
                        "app_root": str(self.paths.app_root),
                        "data_root": str(self.paths.data_root),
                        "task_name": "导入 FIT-AP 元数据",
                        "owner": self.task_owner,
                        "task_source": "local",
                        "path": str(input_path),
                    },
                ),
                on_complete=completed,
            )
        except Exception:
            input_path.unlink(missing_ok=True)
            pending.unlink(missing_ok=True)
            raise
        return self.task_dto(site_id, task_id)

    def start_fit_ap_metadata_save(
        self,
        site_id: str,
        *,
        ac_id: str,
        ap_id: str,
        metadata: dict[str, object],
    ) -> AcWebTaskDTO:
        self.authorize(site_id)
        device_uuid = str(self.resolve_ac(site_id, ac_id).device_uuid)
        ap_uuid = str(ap_id or "").strip()
        repository = AcRepository(Database(self.paths.site_db_path(site_id)))
        resource = repository.get_fit_ap_resource_by_uuid(device_uuid, ap_uuid)
        if resource is None:
            raise RailApEngineeringError("AP_TARGET_NOT_AUTHORIZED", "目标 FIT-AP 不属于当前 AC")
        has_station_contract = "station_id" in metadata or "station_override_enabled" in metadata
        station_id = str(metadata.get("station_id") or "").strip()
        station_enabled = bool(metadata.get("station_override_enabled"))
        station_name = ""
        if has_station_contract and station_enabled:
            with repository.database.connect() as conn:
                station = conn.execute(
                    """
                    SELECT station_name
                    FROM ap_extension_points
                    WHERE belong_type = '__base_station__' AND station_id = ?
                    ORDER BY id
                    LIMIT 2
                    """,
                    (station_id,),
                ).fetchall()
            if len(station) != 1 or not str(station[0]["station_name"] or "").strip():
                raise RailApEngineeringError("STATION_NOT_FOUND", "手工覆盖站点必须选择正式站点")
            station_name = str(station[0]["station_name"] or "").strip()
        payload = {
            "ap_uuid": ap_uuid,
            "ap_name": str(resource.get("ap_name") or ""),
        }
        if "mileage" in metadata:
            payload["mileage"] = mileage_storage_text(metadata["mileage"])
        if "location_note" in metadata:
            payload["location_note"] = str(metadata["location_note"] or "").strip()
        if "direction" in metadata:
            payload["direction"] = normalize_ap_direction(str(metadata["direction"] or ""))
        if has_station_contract:
            payload.update(
                {
                    "station_id": station_id if station_enabled else "",
                    "station_override_enabled": station_enabled,
                    "site_name": station_name if station_enabled else "",
                }
            )
        elif "site_name" in metadata:
            payload["site_name"] = str(metadata.get("site_name") or "").strip()
        task_id = f"ac-web-metadata-save-{uuid4().hex}"
        self.process_adapter.start_job(
            BackgroundJob(
                job_id=task_id,
                task_type="fit_ap_metadata_save",
                params={
                    "site_name": site_id,
                    "db_path": str(self.paths.site_db_path(site_id)),
                    "app_root": str(self.paths.app_root),
                    "data_root": str(self.paths.data_root),
                    "task_name": "保存 FIT-AP 元数据",
                    "owner": self.task_owner,
                    "task_source": "local",
                    "device_uuid": device_uuid,
                    "ac_uuid": device_uuid,
                    "metadata": payload,
                },
            )
        )
        return self.task_dto(site_id, task_id)
