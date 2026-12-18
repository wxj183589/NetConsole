"""Previously published pinned native Quick Ping evidence, not a device-state timeline."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from threading import BoundedSemaphore

from netconsole.core.v2_identity_contract import ObservationKey
from netconsole.models.api.ground_unattended import GroundHistoryPageDTO, GroundHistoryRecordDTO
from netconsole.services.ground_unattended.history_query import GroundHistoryQueryError
from netconsole.services.ground_unattended.quick_ping_v2 import QuickPingOutputScope

PARSER = "ground.quick_ping.fping_v5.v1"
_SLOTS = BoundedSemaphore(2)


@dataclass(frozen=True, slots=True)
class PublishedQuickPing:
    observation: ObservationKey
    scope: QuickPingOutputScope
    host_received_ns: int
    fact: dict


@dataclass(frozen=True, slots=True)
class QuickPingBatchReader:
    read_complete: Callable[[str, str, str, str], tuple[PublishedQuickPing, ...]]

    def __call__(self, site, run_id, mr_id, mr_role):
        return self.read_complete(site, run_id, mr_id, mr_role)


QuickPingHistoryReader = Callable[[str, str, str, str], PublishedQuickPing] | QuickPingBatchReader


def query_pinned_quick_ping(read: QuickPingHistoryReader, site: str, *, data_type, run_id,
                            train_id, mr_id, mr_role, event_type, start_at, end_at, page, page_size,
                            sort_order, cursor, include_total) -> GroundHistoryPageDTO:
    batch = type(read) is QuickPingBatchReader
    page_valid = 1 <= page <= 32 and 1 <= page_size <= 32 if batch else (page, page_size) == (1, 1)
    if (data_type != "quick_ping" or not page_valid or not include_total
            or sort_order not in ("asc", "desc") or any((cursor, train_id, event_type, start_at, end_at))):
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_FILTER_UNSUPPORTED",
                                    "快 Ping 证据仅支持本次登记的局点、运行、MR 和地址角色及有限分页", status_code=422)
    if not _SLOTS.acquire(blocking=False):
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_BUSY", "历史读取繁忙，请稍后重试", status_code=503)
    try:
        evidence = read(site, run_id, mr_id, mr_role) if batch else (read(site, run_id, mr_id, mr_role),)
        if batch and (type(evidence) is not tuple or not 2 <= len(evidence) <= 32):
            raise ValueError("incomplete registered Quick Ping batch")
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_UNVERIFIED", "没有可验证的快 Ping 历史事实", status_code=409) from exc
    finally:
        _SLOTS.release()
    records = [_record(item, site, run_id, mr_id, mr_role) for item in evidence]
    if batch and sort_order == "desc":
        records.reverse()  # finite capture order, not guessed device time
    start = (page - 1) * page_size
    return GroundHistoryPageDTO(items=records[start:start + page_size], total=len(records), page=page,
                                page_size=page_size, has_more=start + page_size < len(records),
                                sources={"quick_ping": "AVAILABLE"})


def _record(evidence, site, run_id, mr_id, mr_role):
    if type(evidence) is not PublishedQuickPing or evidence.scope.site_alias != site:
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_SCOPE", "快 Ping 局点不符", status_code=409)
    key, scope, fact = evidence.observation, evidence.scope, evidence.fact
    if any(asked and asked != actual for asked, actual in (
        (run_id, scope.run_id), (mr_id, scope.mr_id), (mr_role, scope.address_role),
    )):
        raise GroundHistoryQueryError("GROUND_V2_HISTORY_SCOPE", "快 Ping 请求与已登记范围不符", status_code=409)
    stream = key.stream
    return GroundHistoryRecordDTO(
        record_id=f"v2_quick_ping:{stream.site_id}:{stream.source_id}:{stream.session_id}:{stream.generation_id}:{key.sequence}",
        data_type="quick_ping", event_type="QUICK_PING_SAMPLE", status="REPLY" if fact["ok"] else "TIMEOUT",
        ts=fact["host_read_time"], run_id=scope.run_id, mr_id=scope.mr_id, mr_role=scope.address_role,
        details={**fact, "source_mode": "v2_pinned_quick_ping", "capture_format": "process_output_bytes",
                 "site_alias": site, "site_uuid": stream.site_id, "source_id": stream.source_id,
                 "session_id": stream.session_id, "generation_id": stream.generation_id,
                 "sequence": key.sequence, "receipt_host_ns": str(evidence.host_received_ns),
                 "parser_version": PARSER, "device_state": "UNKNOWN", "gap_state": "UNASSESSED"},
    )
