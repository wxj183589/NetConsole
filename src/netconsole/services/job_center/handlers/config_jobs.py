from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path

from netconsole.core.database import Database
from netconsole.models.device import Device
from netconsole.repositories.config_snapshot_repository import (
    ConfigSnapshot,
    ConfigSnapshotRepository,
)
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import config_collection_job_handlers
from netconsole.services.config_lifecycle_service import (
    ConfigLifecycleService,
    build_side_by_side_rows,
    clean_config_for_diff,
    compare_named_config_text,
    structure_diff,
)
from netconsole.services.device_scope import require_current_debug_device
from netconsole.services.job_center.job_context import JobContext


_CONTENT_TEXT_BUDGET_BYTES = 48 * 1024
_PAIR_TEXT_BUDGET_BYTES = 18 * 1024
_PAIR_DIFF_BUDGET_BYTES = 8 * 1024
_COMPARE_TEXT_BUDGET_BYTES = 8 * 1024
_COMPARE_ROWS_BUDGET_BYTES = 20 * 1024
_STRUCTURE_DIFF_BUDGET_BYTES = 4 * 1024


def config_compare_latest_running_between_devices(context: JobContext) -> dict[str, object]:
    context.progress("config_compare", 0, 1, "正在比较两台设备最新 running 配置")
    context.check_cancelled()
    repository, service, database = _snapshot_context(context)
    del repository
    left_device = _device_by_uuid(database, str(context.params.get("device_uuid_a") or ""))
    right_device = _device_by_uuid(database, str(context.params.get("device_uuid_b") or ""))
    left_snapshots = service.list_device_snapshots(left_device, "running")
    right_snapshots = service.list_device_snapshots(right_device, "running")
    if not left_snapshots or not right_snapshots:
        raise ValueError("两台设备都需要先采集 running 配置。")
    left_text = service.snapshot_text(left_snapshots[0])
    right_text = service.snapshot_text(right_snapshots[0])
    left_label = service.snapshot_label(left_snapshots[0])
    right_label = service.snapshot_label(right_snapshots[0])
    result, raw_diff = _diff_payload("two_devices", left_label, right_label, left_text, right_text)
    result["left_snapshot_id"] = int(left_snapshots[0].id or 0)
    result["right_snapshot_id"] = int(right_snapshots[0].id or 0)
    bounded_structure, omitted = _bounded_structure_diff(
        structure_diff(left_text, right_text),
        _STRUCTURE_DIFF_BUDGET_BYTES,
    )
    result["structure_diff"] = bounded_structure
    result["structure_diff_items_omitted"] = omitted
    result["diff_file"] = str(_write_diff_file(context, "two_devices_diff", raw_diff))
    context.progress("config_compare", 1, 1, "配置比较完成")
    return result


def config_compare_latest_snapshots(context: JobContext) -> dict[str, object]:
    context.progress("config_compare", 0, 1, "正在比较最新 running/saved 配置")
    context.check_cancelled()
    _repository, service, database = _snapshot_context(context)
    device = _device_by_uuid(database, str(context.params.get("device_uuid") or ""))
    running = service.list_device_snapshots(device, "running")
    saved = service.list_device_snapshots(device, "saved")
    if not running or not saved:
        raise ValueError("需要先采集 running 和 saved 配置。")
    result, raw_diff = _snapshot_diff_payload(service, running[0], saved[0], "latest_snapshots")
    result["diff_file"] = str(_write_diff_file(context, "latest_snapshots_diff", raw_diff))
    context.progress("config_compare", 1, 1, "配置比较完成")
    return result


def config_compare_snapshot_pair(context: JobContext) -> dict[str, object]:
    context.progress("config_compare", 0, 1, "正在比较配置快照")
    context.check_cancelled()
    repository, service, _database = _snapshot_context(context)
    left = repository.get(int(context.params.get("left_snapshot_id") or 0))
    right = repository.get(int(context.params.get("right_snapshot_id") or 0))
    result, raw_diff = _snapshot_diff_payload(service, left, right, "snapshot_pair")
    result["diff_file"] = str(_write_diff_file(context, "snapshot_pair_diff", raw_diff))
    context.progress("config_compare", 1, 1, "配置比较完成")
    return result


def config_snapshot_load_content(context: JobContext) -> dict[str, object]:
    context.progress("config_snapshot_load_content", 0, 1, "正在后台读取配置快照")
    context.check_cancelled()
    repository, service, _database = _snapshot_context(context)
    snapshot = repository.get(int(context.params.get("snapshot_id") or 0))
    full_text = service.snapshot_text(snapshot)
    text, truncated, original_length = _limited_snapshot_text(
        full_text,
        int(context.params.get("max_chars") or 2_000_000),
        max_json_bytes=_CONTENT_TEXT_BUDGET_BYTES,
    )
    result: dict[str, object] = {
        "snapshot_id": snapshot.id,
        "snapshot_type": snapshot.type,
        "text": text,
        "truncated": truncated,
        "original_length": original_length,
    }
    if snapshot.type == "diff":
        result["diff_file"] = str(
            _write_diff_file(context, "snapshot_diff", full_text)
        )
    context.progress("config_snapshot_load_content", 1, 1, "配置快照读取完成")
    return result


def config_snapshot_copy(context: JobContext) -> dict[str, object]:
    repository, service, _database = _snapshot_context(context)
    entries = [entry for entry in context.params.get("entries") or [] if isinstance(entry, dict)]
    total = max(len(entries), 1)
    copied: list[str] = []
    for index, entry in enumerate(entries, start=1):
        context.check_cancelled()
        snapshot = repository.get(int(entry.get("snapshot_id") or 0))
        target = Path(str(entry.get("target_path") or ""))
        context.progress("config_snapshot_copy", index - 1, total, f"正在复制配置快照 {index}/{len(entries)}")
        service.copy_snapshot(snapshot, target)
        copied.append(str(target))
    context.progress("config_snapshot_copy", total, total, "配置快照复制完成")
    return {"copied_paths": copied}


def config_snapshot_pair_load_content(context: JobContext) -> dict[str, object]:
    context.progress("config_snapshot_pair_load_content", 0, 2, "正在后台读取配置快照")
    context.check_cancelled()
    repository, service, _database = _snapshot_context(context)
    snapshot_ids = [
        int(value)
        for value in context.params.get("snapshot_ids") or []
        if int(value or 0) > 0
    ]
    max_chars = int(context.params.get("max_chars") or 2_000_000)
    rows: list[dict[str, object]] = []
    for snapshot_id in snapshot_ids:
        context.check_cancelled()
        snapshot = repository.get(snapshot_id)
        text, truncated, original_length = _limited_snapshot_text(
            service.snapshot_text(snapshot),
            max_chars,
            max_json_bytes=_PAIR_TEXT_BUDGET_BYTES,
        )
        rows.append(
            {
                "snapshot_id": snapshot.id,
                "snapshot_type": snapshot.type,
                "text": text,
                "truncated": truncated,
                "original_length": original_length,
            }
        )
    full_raw_diff = str(context.params.get("raw_diff") or "")
    raw_diff, raw_diff_truncated, raw_diff_original_length = _limited_snapshot_text(
        full_raw_diff,
        len(full_raw_diff),
        max_json_bytes=_PAIR_DIFF_BUDGET_BYTES,
    )
    result: dict[str, object] = {
        "snapshots": rows,
        "raw_diff": raw_diff,
        "raw_diff_truncated": raw_diff_truncated,
        "raw_diff_original_length": raw_diff_original_length,
    }
    if full_raw_diff:
        result["diff_file"] = str(
            _write_diff_file(context, "snapshot_pair_content_diff", full_raw_diff)
        )
    context.progress("config_snapshot_pair_load_content", 2, 2, "配置快照读取完成")
    return result


def config_snapshot_delete_many(context: JobContext) -> dict[str, object]:
    context.check_cancelled()
    repository, service, _database = _snapshot_context(context)
    snapshot_ids = [
        int(value)
        for value in context.params.get("snapshot_ids") or []
        if int(value or 0) > 0
    ]
    total = len(snapshot_ids)
    completed_items: list[dict[str, object]] = []
    failed_items: list[dict[str, object]] = []
    _write_delete_checkpoint(context, total, completed_items, failed_items, None, snapshot_ids)
    for index, snapshot_id in enumerate(snapshot_ids, start=1):
        context.check_cancelled()
        context.progress(
            "config_snapshot_delete_irreversible",
            index - 1,
            max(total, 1),
            f"正在删除配置快照 {index}/{total}",
        )
        _write_delete_checkpoint(
            context,
            total,
            completed_items,
            failed_items,
            {"snapshot_id": snapshot_id},
            snapshot_ids[index:],
        )
        try:
            service.delete_snapshot(repository.get(snapshot_id))
            completed_items.append({"snapshot_id": snapshot_id})
        except Exception as exc:
            failed_items.append({"snapshot_id": snapshot_id, "error": str(exc)})
        _write_delete_checkpoint(
            context,
            total,
            completed_items,
            failed_items,
            None,
            snapshot_ids[index:],
        )
    context.progress("config_snapshot_delete_many", max(total, 1), max(total, 1), "配置快照删除完成")
    result = {
        "total": total,
        "deleted": len(completed_items),
        "failed": len(failed_items),
        "failed_items": failed_items,
        "deleted_snapshot_ids": [int(item["snapshot_id"]) for item in completed_items],
        "partial_success": bool(failed_items),
        "cancel_policy": "checkpointed_between_items",
    }
    if _checkpoint_enabled(context):
        config_collection_job_handlers.write_irreversible_checkpoint(
            context,
            {
                "operation": "delete_snapshots",
                "status": "completed",
                "total": total,
                "completed_items": completed_items,
                "failed_items": failed_items,
                "current_item": None,
                "pending_items": [],
                "result": result,
            },
        )
    if failed_items and not completed_items:
        details = "；".join(f"{item['snapshot_id']}: {item['error']}" for item in failed_items)
        raise RuntimeError(f"配置快照删除全部失败：{details}")
    return result


def config_web_snapshot_fetch(context: JobContext) -> dict[str, object]:
    context.progress("config_collection", 0, 1, "正在连接设备")
    context.check_cancelled()
    _repository, service, database = _snapshot_context(context)
    device = require_current_debug_device(
        _device_by_uuid(database, str(context.params.get("device_uuid") or ""))
    )
    raw_timeout = context.params.get("command_timeout")
    command_timeout = max(5, min(120, int(raw_timeout))) if raw_timeout is not None else None
    result = service.fetch_configs(
        device, check_cancelled=context.check_cancelled, command_timeout=command_timeout,
    )
    if not result.success:
        raise RuntimeError(result.error_message or "配置采集失败")
    context.progress("config_collection", 1, 1, "配置采集完成")
    return {
        "action": "fetch",
        "command_audit_id": result.command_audit_id,
        "device_uuid": result.device_uuid,
        "timestamp": result.timestamp,
        "snapshot_ids": [snapshot.id for snapshot in result.snapshots if snapshot.id is not None],
        "snapshot_types": [snapshot.type for snapshot in result.snapshots],
        "snapshot_versions": [
            service.snapshot_version_metadata(snapshot)
            for snapshot in result.snapshots if snapshot.id is not None
        ],
        "warning_message": result.warning_message or "",
    }


def _database(context: JobContext) -> Database:
    site_name = str(context.params.get("site_name") or "demo").strip() or "demo"
    raw_db_path = str(context.params.get("db_path") or "").strip()
    candidates: list[Path] = []
    if raw_db_path:
        candidate = Path(raw_db_path)
        if not candidate.is_absolute():
            candidate = context.paths.data_root / candidate
        candidates.append(candidate.resolve())
    candidates.append(context.paths.site_db_path(site_name).resolve())
    candidates = list(dict.fromkeys(candidates))
    last_error: Exception | None = None
    for path in candidates:
        try:
            if not path.exists():
                continue
            database = Database(path)
            with database.connect() as connection:
                connection.execute("SELECT 1").fetchone()
            return database
        except Exception as exc:
            last_error = exc
    paths_text = "\n".join(str(path) for path in candidates)
    raise RuntimeError(
        "无法打开局点数据库，配置快照后台任务失败。\n"
        f"site={site_name}\n"
        f"候选数据库路径：\n{paths_text}\n"
        f"原始错误：{last_error or 'database file not found'}"
    )


def _snapshot_context(
    context: JobContext,
) -> tuple[ConfigSnapshotRepository, ConfigLifecycleService, Database]:
    database = _database(context)
    repository = ConfigSnapshotRepository(database)
    service = ConfigLifecycleService(
        str(context.params.get("site_name") or ""),
        database,
        context.paths,
        repository,
    )
    return repository, service, database


def _device_by_uuid(database: Database, device_uuid: str) -> Device:
    if not device_uuid:
        raise ValueError("缺少设备 UUID")
    device = DeviceRepository(database).get_by_uuid(device_uuid)
    if device is None:
        raise KeyError(f"未找到设备：{device_uuid}")
    return device


def _device_label(device: Device, fallback: str) -> str:
    return str(device.name or device.system_name or device.device_uuid or fallback)


def _snapshot_diff_payload(
    service: ConfigLifecycleService,
    left: ConfigSnapshot,
    right: ConfigSnapshot,
    kind: str,
) -> tuple[dict[str, object], str]:
    result, raw_diff = _diff_payload(
        kind,
        service.snapshot_label(left),
        service.snapshot_label(right),
        service.snapshot_text(left),
        service.snapshot_text(right),
    )
    result["left_snapshot_id"] = int(left.id or 0)
    result["right_snapshot_id"] = int(right.id or 0)
    return result, raw_diff


def _diff_payload(
    kind: str,
    left_label: str,
    right_label: str,
    left_text: str,
    right_text: str,
) -> tuple[dict[str, object], str]:
    diff = compare_named_config_text(left_text, right_text, left_label, right_label)
    rows, added, removed, modified = build_side_by_side_rows(
        clean_config_for_diff(left_text).splitlines(),
        clean_config_for_diff(right_text).splitlines(),
    )
    bounded_left, left_truncated, left_original_length = _limited_snapshot_text(
        left_text,
        len(left_text),
        max_json_bytes=_COMPARE_TEXT_BUDGET_BYTES,
    )
    bounded_right, right_truncated, right_original_length = _limited_snapshot_text(
        right_text,
        len(right_text),
        max_json_bytes=_COMPARE_TEXT_BUDGET_BYTES,
    )
    bounded_diff, raw_diff_truncated, raw_diff_original_length = _limited_snapshot_text(
        diff.raw_diff,
        len(diff.raw_diff),
        max_json_bytes=_COMPARE_TEXT_BUDGET_BYTES,
    )
    serialized_rows = [asdict(row) for row in rows]
    bounded_rows, rows_omitted = _bounded_json_items(
        serialized_rows,
        _COMPARE_ROWS_BUDGET_BYTES,
    )
    result = {
        "kind": kind,
        "left_label": left_label,
        "right_label": right_label,
        "left_text": bounded_left,
        "right_text": bounded_right,
        "raw_diff": bounded_diff,
        "diff_rows": bounded_rows,
        "diff_summary": {
            "added": added,
            "removed": removed,
            "modified": modified,
        },
        "left_text_truncated": left_truncated,
        "left_text_original_length": left_original_length,
        "right_text_truncated": right_truncated,
        "right_text_original_length": right_original_length,
        "raw_diff_truncated": raw_diff_truncated,
        "raw_diff_original_length": raw_diff_original_length,
        "diff_row_count": len(serialized_rows),
        "diff_rows_omitted": rows_omitted,
    }
    return result, diff.raw_diff


def _write_diff_file(context: JobContext, prefix: str, text: str) -> Path:
    directory = context.paths.runtime_cache_dir / "config_diff"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.txt"
    path.write_text(text, encoding="utf-8")
    return path


def _limited_snapshot_text(
    text: str,
    max_chars: int,
    *,
    max_json_bytes: int = _CONTENT_TEXT_BUDGET_BYTES,
) -> tuple[str, bool, int]:
    original_length = len(text)
    requested_length = min(original_length, max_chars) if max_chars > 0 else original_length
    candidate = text[:requested_length]
    if requested_length == original_length and _json_size(candidate) <= max_json_bytes:
        return candidate, False, original_length

    low = 0
    high = requested_length
    selected = ""
    while low <= high:
        current = (low + high) // 2
        value = _truncated_text(text, current)
        if _json_size(value) <= max_json_bytes:
            selected = value
            low = current + 1
        else:
            high = current - 1
    return selected, True, original_length


def _bounded_json_items(
    items: list[dict[str, object]],
    max_json_bytes: int,
) -> tuple[list[dict[str, object]], int]:
    selected: list[dict[str, object]] = []
    used = 2
    for item in items:
        encoded = json.dumps(item, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        next_size = used + len(encoded) + (1 if selected else 0)
        if next_size > max_json_bytes:
            break
        selected.append(item)
        used = next_size
    return selected, len(items) - len(selected)


def _bounded_structure_diff(
    value: dict[str, list[str]],
    max_json_bytes: int,
) -> tuple[dict[str, list[str]], int]:
    flattened = [
        {"group": str(group), "value": str(item)}
        for group, items in value.items()
        for item in items
    ]
    selected, omitted = _bounded_json_items(flattened, max_json_bytes)
    result = {str(group): [] for group in value}
    for item in selected:
        result.setdefault(str(item["group"]), []).append(str(item["value"]))
    return result, omitted


def _truncated_text(text: str, length: int) -> str:
    return (
        text[:length]
        + f"\n\n[内容过长，仅显示前 {length} 个字符；完整内容请下载快照或差异 Artifact 查看。]"
    )


def _json_size(value: object) -> int:
    return len(
        json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    )


def _write_delete_checkpoint(
    context: JobContext,
    total: int,
    completed_items: list[dict[str, object]],
    failed_items: list[dict[str, object]],
    current_item: dict[str, object] | None,
    pending_items: list[int],
) -> None:
    if not _checkpoint_enabled(context):
        return
    config_collection_job_handlers.write_irreversible_checkpoint(
        context,
        {
            "operation": "delete_snapshots",
            "status": "running",
            "total": total,
            "completed_items": completed_items,
            "failed_items": failed_items,
            "current_item": current_item,
            "pending_items": pending_items,
        },
    )


def _checkpoint_enabled(context: JobContext) -> bool:
    return context.job_id.startswith("config-web-")


HANDLERS = {
    name: globals()[name]
    for name in (
        "config_compare_latest_running_between_devices",
        "config_compare_latest_snapshots",
        "config_compare_snapshot_pair",
        "config_snapshot_load_content",
        "config_snapshot_copy",
        "config_snapshot_pair_load_content",
        "config_snapshot_delete_many",
        "config_web_snapshot_fetch",
    )
}
HANDLERS.update(config_collection_job_handlers.HANDLERS)


__all__ = ["HANDLERS"]
