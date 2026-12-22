"""Small V2 unattended export caller over the existing Tasks/History/Raw contract."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Callable


_MAX_ROWS = 100
_MAX_BYTES = 16 * 1024 * 1024
_OPERATIONS = {"HEARTBEAT", "SYSLOG"}


def _utc_ns(value: str) -> int:
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("导出时间范围必须是带时区的 RFC3339 时间") from exc
    if stamp.tzinfo is None:
        raise ValueError("导出时间范围必须包含时区")
    stamp = stamp.astimezone(UTC)
    return (int(stamp.timestamp()) * 1_000_000_000) + stamp.microsecond * 1_000


def build_v2_unattended_history_export(
    site,
    *,
    operation: str,
    from_at: str,
    before_at: str,
    device_id: int | None,
    address_id: int | None,
    read_history: Callable,
    read_task: Callable,
    read_raw: Callable,
) -> bytes:
    """Return one complete JSON file, or fail before returning any bytes.

    The supplied readers are the existing persistent V2 readers.  This caller
    deliberately does not create a schema, task, or alternate Raw store.
    """
    if operation not in _OPERATIONS:
        raise ValueError("当前 V2 无人值守导出仅支持 Heartbeat 和 Syslog")
    start = _utc_ns(from_at)
    end = _utc_ns(before_at)
    if end <= start or end - start > 31 * 86_400 * 1_000_000_000:
        raise ValueError("导出时间范围必须为非空且不超过 31 天的半开区间")
    if operation == "SYSLOG" and (device_id is not None or address_id is not None):
        raise ValueError("Syslog V2 导出不接受设备或地址筛选")
    if operation == "HEARTBEAT" and (device_id is None or address_id is None):
        raise ValueError("Heartbeat V2 导出必须指定整数设备和管理地址")

    rows = read_history(
        site,
        operation=operation,
        device_id=device_id,
        address_id=address_id,
        after_observed_at_ns=start,
        before_observed_at_ns=end,
        limit=_MAX_ROWS,
    )
    if not rows:
        raise LookupError("所选范围没有已提交的 V2 History")
    if len(rows) == _MAX_ROWS:
        raise ValueError("导出范围超过单文件上限，请缩小时间范围")

    items = []
    total_raw = 0
    for history in rows:
        if history.outcome != "OBSERVED" or type(history.fact_count) is not int or history.fact_count < 1:
            raise ValueError(f"任务 {history.task_id} 的 Facts 不完整，拒绝导出")
        task = read_task(site, history.task_id)
        if task is None or task.state != "COMPLETED" or task.outcome != "OBSERVED" or task.fact_count != history.fact_count:
            raise ValueError(f"任务 {history.task_id} 的 Tasks/Facts 状态不一致，拒绝导出")
        raw_history, payload = read_raw(site, history.task_id)
        if raw_history != history or not payload:
            raise ValueError(f"任务 {history.task_id} 的 Raw/History 对账失败，拒绝导出")
        total_raw += len(payload)
        if total_raw > _MAX_BYTES:
            raise ValueError("原始证据超过单文件上限，请缩小时间范围")
        items.append({
            "history": asdict(history),
            "task": asdict(task),
            "raw": {
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size_bytes": len(payload),
                "payload_base64": base64.b64encode(payload).decode("ascii"),
            },
        })

    document = {
        "model": "netconsole-v2-unattended-history-export",
        "schema_version": 1,
        "evidence": "V2_TASKS_HISTORY_RAW_FACTS_RECONCILED",
        "site_id": str(site.site_id),
        "operation": operation,
        "interval": {"from": from_at, "before": before_at, "end_inclusive": False},
        "items": items,
    }
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
