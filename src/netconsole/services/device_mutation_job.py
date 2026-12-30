"""Native Job Center entry point for integer-identity device mutations.

This service deliberately delegates persistence and deletion policy to
``DeviceRepository``.  The job layer only validates the task envelope,
propagates cancellation before a write, and preserves the established result
shape consumed by the desktop client.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from netconsole.core.database import Database
from netconsole.models.device import Device
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services.job_center.job_context import (
    BackgroundTaskCancelled,
    CancelCallback,
    ProgressCallback,
)


def _check_cancelled(should_cancel: CancelCallback | None) -> None:
    if should_cancel is not None and should_cancel():
        raise BackgroundTaskCancelled("后台任务已取消")


def _progress(
    progress: ProgressCallback | None,
    current: int,
    total: int,
    message: str,
) -> None:
    if progress is not None:
        progress("device_mutation", current, total, message)


def _database(params: dict[str, Any]) -> Database:
    database_path = str(params.get("db_path") or "").strip()
    if not database_path:
        raise ValueError("设备任务缺少 db_path")
    return Database(Path(database_path))


def _device_from_params(params: dict[str, Any], *, require_id: bool) -> Device:
    values = dict(params.get("device") or {})
    if require_id:
        try:
            values["id"] = int(values["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("设备更新缺少有效的整数设备 ID") from exc
    return Device.from_mapping(values)


def _delete_devices(
    repository: DeviceRepository,
    values: object,
    progress: ProgressCallback | None,
    should_cancel: CancelCallback | None,
) -> dict[str, Any]:
    device_values = list(values) if isinstance(values, (list, tuple)) else []
    deleted: list[dict[str, object | None]] = []
    failed_items: list[dict[str, object]] = []
    total = len(device_values)
    for index, value in enumerate(device_values):
        _check_cancelled(should_cancel)
        try:
            device_id = int(value)
        except (TypeError, ValueError):
            failed_items.append({"device_id": value, "error": "设备 ID 必须是整数"})
            _progress(progress, index + 1, total, "设备删除参数无效")
            continue
        try:
            device = repository.get(device_id)
            # DeviceRepository is the single authority for retention and
            # history safety; physical deletion remains fail-closed there.
            repository.delete(device_id)
            deleted.append(device.to_record())
        except Exception as exc:
            failed_items.append({"device_id": device_id, "error": str(exc)})
        _progress(progress, index + 1, total, "正在处理设备删除")
    return {
        "action": "delete",
        "devices": deleted,
        "total": len(deleted) + len(failed_items),
        "deleted": len(deleted),
        "failed": len(failed_items),
        "failed_items": failed_items,
        "count": len(deleted),
    }


def run_device_mutation(
    params: dict[str, Any],
    progress: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    """Create or update a V2 device, or execute the repository delete policy."""

    action = str(params.get("action") or "").strip().casefold()
    if action not in {"create", "update", "delete"}:
        raise ValueError("不支持的设备写入操作")
    _check_cancelled(should_cancel)
    repository = DeviceRepository(_database(params))

    if action == "delete":
        return _delete_devices(repository, params.get("device_ids"), progress, should_cancel)

    device = _device_from_params(params, require_id=action == "update")
    _progress(progress, 0, 1, "正在写入设备资料")
    _check_cancelled(should_cancel)
    persisted = repository.create(device) if action == "create" else repository.update(device)
    _progress(progress, 1, 1, "设备资料写入完成")
    return {"action": action, "device": persisted.to_record()}


__all__ = ["run_device_mutation"]
