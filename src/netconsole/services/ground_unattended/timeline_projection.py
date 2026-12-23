from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any


def source_for_event(event_type: object, details: Mapping[str, Any]) -> str:
    explicit = str(details.get("source") or details.get("event_source") or "").strip()
    if explicit:
        return explicit
    value = str(event_type or "").casefold()
    if value.startswith("quick_ping") or value.startswith("ping_"):
        return "QUICK_PING"
    if value.startswith("heartbeat"):
        return "HEARTBEAT"
    if value.startswith(("mr_", "train_")):
        return "MR"
    if value.startswith(("syslog", "mesh_", "wmesh_", "ifnet_")):
        return "SYSLOG_WMESH"
    return "EVENTS"


def project_event_times(row: Mapping[str, Any], details: Mapping[str, Any]) -> dict[str, str]:
    raw_file_id = str(details.get("raw_file_id") or details.get("file_id") or "")
    raw_line = details.get("raw_line_number", details.get("line_number"))
    return {
        "event_at": str(details.get("event_time") or details.get("event_at") or row.get("ts") or ""),
        "time_semantic": "receive_time" if details.get("received_at") or details.get("receive_time") else "event_time",
        "device_time": str(details.get("device_time") or ""),
        "received_at": str(details.get("received_at") or details.get("receive_time") or ""),
        "raw_ref": f"{raw_file_id}#line={raw_line}" if raw_file_id and raw_line is not None else raw_file_id,
    }


def quick_ping_timeline_rows(
    run: Mapping[str, Any] | None,
    events: Iterable[Mapping[str, Any]],
    *,
    train_id: str = "",
    mr_id: str = "",
    mr_role: str = "",
    event_type: str = "",
    query: str = "",
    start_at: str = "",
    end_at: str = "",
) -> list[dict[str, Any]]:
    """Project only persisted Quick Ping lifecycle and aggregate facts."""
    if not isinstance(run, Mapping):
        return []
    targets = [item for item in run.get("targets", ()) if isinstance(item, Mapping)]
    wanted_event = str(event_type or "").casefold()
    wanted_query = str(query or "").casefold()
    try:
        start_stamp = datetime.fromisoformat(start_at.replace("Z", "+00:00")) if start_at else None
        end_stamp = datetime.fromisoformat(end_at.replace("Z", "+00:00")) if end_at else None
    except ValueError:
        start_stamp = end_stamp = None
    selected = [
        target for target in targets
        if (not train_id or str(target.get("train_id") or "") == train_id)
        and (not mr_id or str(target.get("mr_id") or "") == mr_id)
        and (not mr_role or str(target.get("mr_role") or "").upper() == mr_role.upper())
    ]
    if any((train_id, mr_id, mr_role)) and not selected:
        return []
    target = selected[0] if len(selected) == 1 else targets[0] if len(targets) == 1 else None
    target_payload = [dict(item) for item in (selected or targets)]

    def accepted(row: Mapping[str, Any]) -> bool:
        try:
            stamp = datetime.fromisoformat(str(row.get("ts") or "").replace("Z", "+00:00"))
        except ValueError:
            return False
        if start_stamp and stamp < start_stamp or end_stamp and stamp > end_stamp:
            return False
        if wanted_event and str(row.get("event_type") or "").casefold() != wanted_event:
            return False
        if wanted_query:
            haystack = " ".join(str(row.get(key) or "") for key in ("event_type", "state", "message", "run_id"))
            haystack += " " + str(row.get("details") or "")
            if wanted_query not in haystack.casefold():
                return False
        return True

    rows: list[dict[str, Any]] = []
    for event in events:
        raw_type = str(event.get("event_type") or "STATE_CHANGED").strip().casefold()
        row = {
            "id": f"quick-ping:event:{event.get('id')}",
            "ts": str(event.get("ts") or ""),
            "event_type": f"quick_ping_{raw_type}",
            "severity": "warning" if any(token in raw_type for token in ("fail", "interrupt", "cancel")) else "info",
            "train_id": str((target or {}).get("train_id") or ""),
            "mr_id": str((target or {}).get("mr_id") or ""),
            "title": "Quick Ping 状态变化",
            "message": str(event.get("state") or raw_type),
            "details": {
                **dict(event.get("details") or {}),
                "source": "QUICK_PING",
                "run_id": str(run.get("run_id") or ""),
                "state": str(event.get("state") or ""),
                "targets": target_payload,
                "time_basis": "RECEIVED_AT",
                "device_time": "",
                "received_at": str(event.get("ts") or ""),
                "evidence_kind": "LIFECYCLE_EVENT",
            },
        }
        if accepted(row):
            rows.append(row)

    stats_by_ip = run.get("target_stats") or {}
    if isinstance(stats_by_ip, Mapping):
        for ip, stats in stats_by_ip.items():
            if not isinstance(stats, Mapping):
                continue
            sample_at = str(stats.get("last_sample_at") or "")
            if not sample_at:
                continue
            item = next((candidate for candidate in selected or targets if str(candidate.get("target_ip") or "") == str(ip)), None)
            if any((train_id, mr_id, mr_role)) and item is None:
                continue
            row = {
                "id": f"quick-ping:summary:{run.get('run_id')}:{ip}",
                "ts": sample_at,
                "event_type": "quick_ping_summary",
                "severity": "warning" if int(stats.get("lost") or 0) else "info",
                "train_id": str((item or {}).get("train_id") or ""),
                "mr_id": str((item or {}).get("mr_id") or ""),
                "title": "Quick Ping 统计事实",
                "message": f"{ip} 丢包 {stats.get('lost', 0)}/{stats.get('sent', 0)}，平均时延 {stats.get('avg_rtt_ms')}",
                "details": {
                    **dict(stats),
                    "source": "QUICK_PING",
                    "target_ip": str(ip),
                    "targets": [dict(item)] if item is not None else target_payload,
                    "time_basis": "LAST_SAMPLE_AT",
                    "device_time": "",
                    "received_at": sample_at,
                    "evidence_kind": "DURABLE_AGGREGATE",
                },
            }
            if accepted(row):
                rows.append(row)
    return rows


def merge_timeline_rows(
    base_rows: Iterable[Mapping[str, Any]],
    extra_rows: Iterable[Mapping[str, Any]],
    *,
    offset: int,
    limit: int,
) -> list[dict[str, Any]]:
    rows = [dict(row) for row in base_rows]
    rows.extend(dict(row) for row in extra_rows)

    def sort_key(row: Mapping[str, Any]) -> tuple[float, str]:
        try:
            stamp = datetime.fromisoformat(str(row.get("ts") or "").replace("Z", "+00:00")).timestamp()
        except (TypeError, ValueError, OverflowError):
            stamp = float("-inf")
        return stamp, str(row.get("id") or "")

    rows.sort(key=sort_key, reverse=True)
    return rows[offset:offset + limit]


__all__ = ["merge_timeline_rows", "project_event_times", "quick_ping_timeline_rows", "source_for_event"]
