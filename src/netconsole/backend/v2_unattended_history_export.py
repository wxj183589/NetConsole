"""Small V2 unattended export caller over the existing Tasks/History/Raw contract."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from ipaddress import ip_address
import re
from types import SimpleNamespace
from typing import Callable

from netconsole.application.rail_transit.v2_persistent_heartbeat import (
    _project as _project_heartbeat, _receipt as _heartbeat_receipt,
)
from netconsole.application.rail_transit.v2_persistent_syslog_history import _base_rows as _syslog_base_rows
from netconsole.application.rail_transit.v2_persistent_syslog_segment import PersistentSyslogSeal, _decode as _decode_syslog
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_heartbeat_facts import read_native_heartbeat_fact
from netconsole.repositories.v2_persistent_syslog_facts import _read_verified_syslog_facts
from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogRawAdmission


_MAX_ROWS = 100
_MAX_BYTES = 16 * 1024 * 1024
_OPERATIONS = {"HEARTBEAT", "SYSLOG"}
_HEARTBEAT_FIELDS = (
    "run_id", "sequence", "site_id", "source_id", "generation_id", "device_id", "address_id",
    "role", "target", "received_at", "probe_sequence", "outcome", "rtt_ms", "timeout_ms", "receipt_sha256",
)
_SYSLOG_FIELDS = (
    "session_id", "raw_stream_id", "sequence", "run_id", "segment_id", "transport", "source_ip",
    "source_port", "received_ns", "raw_size", "raw_sha256", "receipt_sha256", "parser", "parse_state",
    "format", "priority", "message", "reported_time_text", "device_time_with_offset",
    "device_id", "address_id", "mapping_state",
)


def _receipt_id(value):
    if type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,18}", value) is None:
        raise ValueError("invalid Syslog receipt integer scope")
    return require_id(int(value))


def _committed_facts(site, history, payload, receipt):
    """Independently compare actual persisted Facts to exact Raw projections.

    The caller already checked the committed receipt and Raw digest. Scope
    objects here are only inputs to the existing *pure parsers*, not native
    Host approvals; this read never allocates, publishes or remaps Facts.
    """
    if type(receipt) is not bytes or hashlib.sha256(receipt).hexdigest() != history.raw_receipt_sha256:
        raise ValueError("Raw receipt differs from committed History")
    metadata = json.loads(receipt)
    if type(metadata) is not dict:
        raise ValueError("invalid committed Raw receipt")
    scope = metadata.get("scope")
    if history.operation == "HEARTBEAT":
        if type(scope) is not list or len(scope) != 9 or metadata.get("kind") != "heartbeat-timed-output":
            raise ValueError("invalid Heartbeat receipt scope")
        for value in scope[:7]:
            require_id(value)
        run, sequence = scope[:2]
        if (tuple(scope[2:8]) != (site.site_id, history.source_id, history.generation_id,
                                  history.device_id, history.address_id, history.role)
                or history.raw_locator != f"heartbeat/run-{run}/{sequence}.raw"
                or scope[7] not in {"PRIMARY", "BACKUP"} or type(scope[8]) is not str):
            raise ValueError("Heartbeat receipt differs from its committed History identity")
        address = ip_address(scope[8])
        if str(address) != scope[8] or address.is_unspecified or address.is_multicast:
            raise ValueError("invalid Heartbeat receipt target")
        projection_scope = SimpleNamespace(scope=lambda: tuple(scope), target=scope[8])
        stamp, timeout = metadata.get("received_at"), metadata.get("timeout_ms")
        canonical, seal = _heartbeat_receipt(projection_scope, payload, stamp, timeout)
        if canonical != receipt:
            raise ValueError("Heartbeat receipt differs from the exact committed Raw projection")
        expected = _project_heartbeat(projection_scope, payload, stamp, timeout, seal)
        if expected is None:
            raise ValueError("Heartbeat Raw cannot produce a complete Fact")
        rows = read_native_heartbeat_fact(site, (run, sequence), expected)
        fields = _HEARTBEAT_FIELDS
    elif history.operation == "SYSLOG":
        if type(scope) is not list or len(scope) != 4 or metadata.get("kind") != "integer-syslog-raw-segment":
            raise ValueError("invalid Syslog receipt scope")
        identity = IntegerSyslogRawAdmission(*map(_receipt_id, scope))
        segment, first = map(_receipt_id, (metadata.get("segment"), metadata.get("first")))
        revision = metadata.get("revision")
        if (identity.site_id != site.site_id
                or history.raw_locator != f"syslog/run-{identity.run_id}-session-{identity.session_id}-stream-{identity.raw_stream_id}/{segment}.raw"
                or type(revision) is not str or re.fullmatch(r"[a-f0-9]{64}", revision) is None):
            raise ValueError("Syslog receipt differs from its committed History identity")
        records = metadata.get("records")
        if type(records) is not list:
            raise ValueError("invalid Syslog receipt records")
        seal = PersistentSyslogSeal(len(records), hashlib.sha256(payload).hexdigest(), history.raw_receipt_sha256)
        projection_scope = SimpleNamespace(scope=identity, settings_revision=revision, segment_id=segment, first_sequence=first)
        verified = _decode_syslog(projection_scope, seal, payload, receipt)
        rows = _read_verified_syslog_facts(site, _syslog_base_rows(projection_scope, seal, verified))
        fields = _SYSLOG_FIELDS
    else:
        raise ValueError("unsupported committed Facts scope")
    if len(rows) != history.fact_count:
        raise ValueError("committed Facts count differs from History")
    if not site.active():
        raise ValueError("persistent History lease ended during Facts verification")
    return tuple(dict(zip(fields, row, strict=True)) for row in rows)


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

    The supplied readers are the existing persistent V2 readers. Actual
    immutable Facts are read from History and compared with the projection
    of the validated Raw pair; metadata counts alone are not evidence.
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
    total_bytes = 0
    for history in rows:
        if history.outcome != "OBSERVED" or type(history.fact_count) is not int or history.fact_count < 1:
            raise ValueError(f"任务 {history.task_id} 的 Facts 不完整，拒绝导出")
        task = read_task(site, history.task_id)
        if (task is None or (task.task_id, task.session_id, task.operation, task.completed_at_ns)
                != (history.task_id, history.session_id, history.operation, history.observed_at_ns)
                or task.state != "COMPLETED" or task.outcome != "OBSERVED" or task.fact_count != history.fact_count):
            raise ValueError(f"任务 {history.task_id} 的 Tasks/Facts 状态不一致，拒绝导出")
        raw_history, payload, receipt = read_raw(site, history.task_id)
        if raw_history != history or not payload:
            raise ValueError(f"任务 {history.task_id} 的 Raw/History 对账失败，拒绝导出")
        try:
            facts = _committed_facts(site, history, payload, receipt)
        except (TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise ValueError(f"任务 {history.task_id} 的实际 Facts 与 Raw/History 不一致，拒绝导出") from exc
        total_bytes += len(payload) + len(receipt) + len(json.dumps(facts, ensure_ascii=False).encode("utf-8"))
        if total_bytes > _MAX_BYTES:
            raise ValueError("原始证据和 Facts 超过单文件上限，请缩小时间范围")
        items.append({
            "history": asdict(history),
            "task": asdict(task),
            "facts": facts,
            "raw": {
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size_bytes": len(payload),
                "payload_base64": base64.b64encode(payload).decode("ascii"),
                "receipt_base64": base64.b64encode(receipt).decode("ascii"),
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
