"""Verified native Heartbeat probe facts and separate Raw-only Catalog observations."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from threading import BoundedSemaphore

from netconsole.core.v2_identity_contract import ObservationKey
from netconsole.models.api.ground_unattended import GroundHistoryPageDTO, GroundHistoryRecordDTO
from netconsole.services.ground_unattended.history_query import GroundHistoryQueryError

PARSER = "ground.heartbeat.fping_read.v1"
_SLOTS = BoundedSemaphore(2)


@dataclass(frozen=True, slots=True)
class PublishedHeartbeatEvidence:
    key: ObservationKey
    host_output_read_time: str
    raw_sha256: str
    fact: dict | None


HeartbeatHistoryReader = Callable[[str, str], tuple[PublishedHeartbeatEvidence, ...]]


def query_pinned_heartbeat(read: HeartbeatHistoryReader, site: str, *, data_type, run_id, train_id, mr_id, mr_role,
                           event_type, start_at, end_at, page, page_size, sort_order, cursor,
                           include_total) -> GroundHistoryPageDTO:
    if (data_type != "heartbeat" or not 1 <= page <= 32 or not 1 <= page_size <= 32 or not include_total
            or mr_role not in ("", "PRIMARY", "BACKUP") or sort_order not in ("asc", "desc")
            or any((cursor, train_id, event_type, start_at, end_at))):
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_FILTER_UNSUPPORTED",
                                      "仅支持已登记 Heartbeat 分片、MR、地址角色及有限分页", status_code=422)
    if not _SLOTS.acquire(blocking=False):
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_BUSY", "历史核验繁忙，请稍后重试", status_code=503)
    try:
        evidence = read(site, run_id)
        if type(evidence) is not tuple or not 1 <= len(evidence) <= 32:
            raise ValueError("expected one complete Heartbeat History set")
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_UNVERIFIED", "没有可验证的完整 Heartbeat 证据",
                                      status_code=409) from exc
    finally:
        _SLOTS.release()
    rows = []
    for item in evidence:
        fact = item.fact
        stream = item.key.stream
        if run_id and run_id != stream.session_id:
            raise GroundHistoryQueryError("GROUND_V2_HISTORY_SCOPE", "Heartbeat 采集会话不匹配", status_code=409)
        if (mr_id and (fact is None or mr_id != fact["mr_id"])
                or mr_role and (fact is None or mr_role != fact["address_role"])):
            continue
        rows.append(GroundHistoryRecordDTO(
            record_id=f"v2_heartbeat:{stream.site_id}:{stream.source_id}:{stream.session_id}:{stream.generation_id}:{item.key.sequence}",
            data_type="heartbeat", event_type="HEARTBEAT_PROBE" if fact is not None else "HEARTBEAT_RAW_ONLY",
            ts=item.host_output_read_time, run_id=stream.session_id,
            mr_id=fact["mr_id"] if fact is not None else "", mr_role=fact["address_role"] if fact is not None else "",
            status=fact["result"] if fact is not None else "RAW_ONLY",
            details={**(fact if fact is not None else {}), "site_alias": site, "site_uuid": stream.site_id,
                     "source_id": stream.source_id, "session_id": stream.session_id, "generation_id": stream.generation_id,
                     "sequence": item.key.sequence, "source_mode": "v2_pinned_heartbeat", "computed_status": False,
                     "capture_format": "process_output_bytes", "raw_sha256": item.raw_sha256, "device_time": None,
                     "device_state": "UNKNOWN", "gap_state": "UNASSESSED", "parser_version": PARSER},
        ))
    if sort_order == "desc":
        rows.reverse()  # Exact capture order, never represented as an inferred chronology.
    start = (page - 1) * page_size
    return GroundHistoryPageDTO(items=rows[start:start + page_size], total=len(rows), page=page,
                                page_size=page_size, has_more=start + page_size < len(rows),
                                sources={"heartbeat": "AVAILABLE"})
