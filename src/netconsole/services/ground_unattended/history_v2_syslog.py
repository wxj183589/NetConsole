"""Read one explicitly enrolled V2 Syslog fact through the existing history contract."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from threading import BoundedSemaphore

from netconsole.models.api.ground_unattended import GroundHistoryPageDTO, GroundHistoryRecordDTO
from netconsole.services.ground_unattended.history_query import GroundHistoryQueryError
from netconsole.services.v2_syslog_history_replay import PARSER, PublishedSyslogEvent

_SLOTS = BoundedSemaphore(2)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TIME = re.compile(
    r"(?P<dt>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.(?P<fraction>[0-9]{1,9}))?"
    r"(?P<zone>Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])\Z"
)


def _utc_ns(value: str) -> int | None:
    if not value:
        return None
    try:
        stamp = _TIME.fullmatch(value)
        if stamp is None or stamp["zone"] == "-00:00":
            raise ValueError("explicit UTC offset required")
        seconds = datetime.fromisoformat(stamp["dt"] + stamp["zone"]) - _EPOCH
        return (seconds.days * 86400 + seconds.seconds) * 10**9 + int((stamp["fraction"] or "").ljust(9, "0"))
    except (ValueError, OverflowError) as exc:
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_TIME_INVALID", "请提供带时区的 ISO 时间", status_code=422) from exc


def _utc_text(ns: int) -> str:
    seconds, fraction = divmod(ns, 10**9)
    return f"{(_EPOCH + timedelta(seconds=seconds)).isoformat(timespec='seconds')[:-6]}.{fraction:09d}Z"


def query_pinned_syslog(
    read: Callable[[], PublishedSyslogEvent], site: str, *,
    data_type: str, run_id: str, train_id: str, mr_id: str, mr_role: str,
    event_type: str, start_at: str, end_at: str, page: int, page_size: int,
    sort_order: str, cursor: str, include_total: bool,
) -> GroundHistoryPageDTO:
    if (data_type != "syslog_parsed" or any((train_id, mr_id, mr_role, cursor))
            or event_type not in ("", "SYSLOG_MESSAGE") or sort_order not in ("asc", "desc")):
        raise GroundHistoryQueryError(
            "GROUND_V2_HISTORY_FILTER_UNSUPPORTED",
            "V2 预览只读取已登记的 Syslog 消息，不支持混合来源、设备筛选或旧游标", status_code=422,
        )
    start, end = _utc_ns(start_at), _utc_ns(end_at)
    if start is not None and end is not None and start > end:
        raise GroundHistoryQueryError(
            "GROUND_V2_HISTORY_TIME_INVALID", "历史开始时间不能晚于结束时间", status_code=422,
        )
    if not _SLOTS.acquire(blocking=False):
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_BUSY", "历史读取繁忙，请稍后重试", status_code=503)
    try:
        evidence = read()
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        raise GroundHistoryQueryError(
            "GROUND_V2_HISTORY_UNVERIFIED", "没有可验证的 V2 Syslog 历史记录，不会退回旧索引", status_code=409,
        ) from exc
    finally:
        _SLOTS.release()
    if (type(evidence) is not PublishedSyslogEvent or evidence.scope.site_alias != site
            or (run_id and run_id != evidence.scope.run_id)):
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_SCOPE", "请求与已登记的 Syslog 范围不符", status_code=409)

    timestamp = evidence.host_received_ns
    in_range = (start is None or start <= timestamp) and (end is None or timestamp <= end)
    result = GroundHistoryPageDTO(
        total=int(in_range and include_total), total_exact=include_total,
        page=page, page_size=page_size, sources={"syslog_parsed": "AVAILABLE"},
    )
    if in_range and page == 1:
        observation, scope = evidence.observation, evidence.scope
        stream = observation.stream
        fact = evidence.fact
        result.items.append(GroundHistoryRecordDTO(
            record_id=f"v2_syslog:{stream.source_id}:{stream.session_id}:{stream.generation_id}:{observation.sequence}",
            data_type="syslog_parsed", ts=_utc_text(timestamp), run_id=scope.run_id,
            status="OBSERVED", event_type="SYSLOG_MESSAGE", summary=fact["message"],
            details={
                "source_mode": "v2_pinned_syslog",
                "site_uuid": stream.site_id, "source_id": stream.source_id, "session_id": stream.session_id,
                "generation_id": stream.generation_id, "sequence": observation.sequence,
                "parser_version": PARSER, "capture_format": "syslog_application_bytes",
                # Reported hostname/time are untrusted observations; no device association,
                # clock adjustment, reachability or acquisition completeness is inferred.
                "peer_ip": scope.peer_ip, "peer_port": scope.peer_port,
                "peer_receive_sequence": scope.peer_receive_sequence, "capture_receive_time": scope.receive_time,
                "device_id": None, "device_state": "UNKNOWN", "gap_state": "UNASSESSED",
                **fact,
            },
        ))
    return result
