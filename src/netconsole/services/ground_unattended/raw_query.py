from __future__ import annotations

import base64
import gzip
import hashlib
import heapq
import json
import os
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from netconsole.services.ground_unattended.archive_path_checks import (
    is_junction_or_unreadable as _is_junction,
)
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)
from netconsole.services.ground_unattended.archive_reader import (
    GroundArchiveInspection,
    GroundArchiveReadError,
    GroundArchiveReader,
)
from netconsole.services.ground_unattended.identity import (
    GroundDeviceIdentityResolver,
    GroundIdentityResolutionError,
    GroundResolvedPingIdentity,
)
from netconsole.services.ground_unattended.ping_business import classify_heartbeat_status
from netconsole.services.ground_unattended.syslog_runtime import (
    WmeshRealtimeParser,
)
from netconsole.services.ap_identity.normalizers import normalize_mac
from netconsole.services.rail_transit.train_identity import (
    canonical_train_id_for,
    train_identity_matches,
)


MAX_QUERY_FILES = 256
MAX_QUERY_RECORDS = 1_000_000
MAX_QUERY_BYTES = 256 * 1024**2
MAX_QUERY_SECONDS = 12.0
MAX_SYSLOG_QUERY_FILES = 128
MAX_SYSLOG_QUERY_RECORDS = 250_000
MAX_SYSLOG_QUERY_BYTES = 128 * 1024**2
MAX_SYSLOG_QUERY_SECONDS = 8.0
MAX_MIXED_DEDUP_KEYS = 250_000
MAX_INCREMENTAL_POINTS = 500
MAX_CURSOR_FILES = 32
SYSLOG_EVENT_CATEGORY_TYPES = {
    "active-link-switch": "MESH_ACTIVELINK_SWITCH",
    "link-down": "MESH_LINKDOWN",
    "link-up": "MESH_LINKUP",
}
SYSLOG_EVENT_CATEGORIES = frozenset((*SYSLOG_EVENT_CATEGORY_TYPES, "other"))


def _filter_values(value: str | Iterable[str]) -> tuple[str, ...]:
    values = (value,) if isinstance(value, str) else value
    return tuple(dict.fromkeys(str(item).strip().casefold() for item in values if str(item).strip()))
WMESH_COMPLETE_CLOCK_SKEW_SECONDS = 5


class GroundRawQueryError(ValueError):
    def __init__(self, message: str, *, code: str = "RAW_QUERY_REJECTED") -> None:
        super().__init__(message)
        self.code = code


class GroundRawStreamQueryService:
    """对 active/READY ZIP 中已登记 NDJSON 执行有界、只读查询。"""

    def __init__(self, repository: GroundUnattendedRepository) -> None:
        self.repository = repository
        self.root = repository.db_path.parent.resolve()
        self.archive_reader = GroundArchiveReader(repository)
        self.identity_resolver = GroundDeviceIdentityResolver(repository)
        self.heartbeat_runtime = None

    def ping_series(
        self,
        *,
        run_id: str = "",
        train_id: str = "",
        mr_id: str = "",
        target_ip: str = "",
        query_identity: str = "",
        start_time: str = "",
        end_time: str = "",
        include_warmup: bool = False,
        max_points: int = 3000,
        heartbeat_loss_targets: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        identity = self._resolve_ping_identity(
            run_id=run_id,
            train_id=train_id,
            mr_id=mr_id,
            target_ip=target_ip,
            query_identity=query_identity,
        )
        run_id = identity.run_id
        target_ip = identity.target_ip
        cursor_state = self._initial_ping_cursor(
            identity=identity,
            include_warmup=include_warmup,
        )
        start, end = self._time_range(
            run_id,
            start_time,
            end_time,
            data_type="ping",
            train_id=identity.registry_train_id,
            mr_id=identity.registry_device_uuid,
            mr_role=identity.registry_mr_role,
        )
        diagnostics = _new_diagnostics(run_id, start, end)
        _attach_identity_diagnostics(diagnostics, identity)
        max_points = max(10, min(int(max_points), 10_000))
        duration = max(1.0, (end - start).total_seconds())
        bucket_seconds = max(0.001, duration / max_points)
        success_buckets: dict[tuple[str, int], dict[str, Any]] = {}
        loss_points: list[dict[str, Any]] = []
        # Historical MR playback can protect one original confirmed failure
        # per enrolled management address within the shared display budget.
        protected_targets = frozenset(heartbeat_loss_targets[:2])
        first_heartbeat_losses: dict[str, dict[str, Any]] = {}
        counts = {
            "raw": 0,
            "effective": 0,
            "ignored": 0,
            "success": 0,
            "loss": 0,
            "rtt_samples": 0,
        }
        rtt_sum_ms = 0.0
        window_statistics = {
            str(minutes): {"sent_count": 0, "lost_count": 0, "loss_rate_percent": None}
            for minutes in (1, 10, 30, 60)
        }
        max_rtt_ms: float | None = None
        current_rtt_ms: float | None = None
        current_rtt_key = (float("-inf"), -1, "")
        loss_state: dict[str, dict[str, Any]] = {}
        loss_windows: list[dict[str, Any]] = []
        ap_transitions: list[dict[str, Any]] = []
        position_segments: list[dict[str, Any]] = []
        last_position: dict[str, tuple[str, str, str, str]] = {}
        observed_signatures: set[tuple[str, str]] = set()
        latest_sample_key = (float("-inf"), -1, "")
        latest_sample_timestamp = ""
        latest_sample_segment = ""

        for item in self._records(
            data_type="ping",
            run_id=run_id,
            train_id=identity.registry_train_id,
            mr_id=identity.registry_device_uuid,
            start=start,
            end=end,
            time_key="ts",
            diagnostics=diagnostics,
            mr_role=identity.registry_mr_role,
            active_offsets=cursor_state["offsets"],
        ):
            if not identity.matches_record(item):
                continue
            self._assert_target_identity(
                identity,
                item,
                observed_signatures,
            )
            counts["raw"] += 1
            sample_key = _ping_sort_key(item)
            if sample_key >= latest_sample_key:
                latest_sample_key = sample_key
                latest_sample_timestamp = str(item.get("ts") or "")
                latest_sample_segment = str(item.get("raw_file_id") or "")
            ignored = bool(item.get("warmup_ignored"))
            if ignored:
                counts["ignored"] += 1
            else:
                counts["effective"] += 1
                probe_time = _parse_time(str(item.get("ts") or ""))
                if probe_time is not None:
                    age = (end - probe_time).total_seconds()
                    for minutes, window in window_statistics.items():
                        if 0 <= age <= int(minutes) * 60:
                            window["sent_count"] += 1
                            window["lost_count"] += int(not bool(item.get("ok")))
                if bool(item.get("ok")):
                    counts["success"] += 1
                    rtt_ms = _optional_float(item.get("rtt_ms"))
                    if rtt_ms is not None:
                        counts["rtt_samples"] += 1
                        rtt_sum_ms += rtt_ms
                        max_rtt_ms = (
                            rtt_ms
                            if max_rtt_ms is None
                            else max(max_rtt_ms, rtt_ms)
                        )
                        if sample_key >= current_rtt_key:
                            current_rtt_key = sample_key
                            current_rtt_ms = rtt_ms
                else:
                    counts["loss"] += 1
            if ignored and not include_warmup:
                continue
            address = str(item.get("target_ip") or "")
            ts = _parse_time(str(item["ts"]))
            if ts is None:
                continue
            if not bool(item.get("ok")) and not ignored:
                current = loss_state.get(address)
                if current is None:
                    current = {
                        "target_ip": address,
                        "train_id": str(item.get("train_id") or ""),
                        "mr_id": str(item.get("mr_id") or ""),
                        "mr_name": str(item.get("mr_name") or ""),
                        "mr_position_code": str(
                            item.get("mr_position_code") or ""
                        ),
                        "started_at": str(item["ts"]),
                        "ended_at": str(item["ts"]),
                        "loss_count": 0,
                        "current_ap_name": str(
                            item.get("current_ap_name") or ""
                        ),
                        "station": str(item.get("station") or ""),
                        "section": str(item.get("section") or ""),
                        "ap_transition_context": str(
                            item.get("ap_transition_context") or ""
                        ),
                        "position_quality": str(
                            item.get("position_quality") or "UNKNOWN"
                        ),
                    }
                    loss_state[address] = current
                current["ended_at"] = str(item["ts"])
                current["loss_count"] = int(current["loss_count"]) + 1
                if (
                    address in protected_targets and address not in first_heartbeat_losses
                    and classify_heartbeat_status(item) in {"TIMEOUT", "PACKET_LOSS"}
                ):
                    first_heartbeat_losses[address] = item
                elif len(loss_points) < max_points:
                    loss_points.append(item)
            else:
                current = loss_state.pop(address, None)
                if current is not None:
                    _finish_loss_window(current)
                    if len(loss_windows) < max_points:
                        loss_windows.append(current)
                bucket = int((ts - start).total_seconds() / bucket_seconds)
                success_buckets.setdefault((address, bucket), item)

            position = (
                str(item.get("current_ap_identity") or ""),
                str(item.get("current_ap_name") or ""),
                str(item.get("station") or ""),
                str(item.get("section") or ""),
            )
            previous = last_position.get(address)
            if previous != position:
                if len(position_segments) < max_points:
                    position_segments.append(
                        {
                            "started_at": str(item["ts"]),
                            "target_ip": address,
                            "current_ap_identity": position[0],
                            "current_ap_name": position[1],
                            "station": position[2],
                            "section": position[3],
                            "position_quality": str(
                                item.get("position_quality") or "UNKNOWN"
                            ),
                        }
                    )
                last_position[address] = position

        for current in loss_state.values():
            _finish_loss_window(current)
            if len(loss_windows) < max_points:
                loss_windows.append(current)

        if first_heartbeat_losses:
            loss_points = loss_points[:max_points - len(first_heartbeat_losses)]
            loss_points.extend(first_heartbeat_losses.values())
        remaining = max(0, max_points - len(loss_points))
        successes = sorted(success_buckets.values(), key=_ping_sort_key)
        if len(successes) > remaining and remaining:
            step = len(successes) / remaining
            successes = [successes[int(index * step)] for index in range(remaining)]
        elif remaining == 0:
            successes = []
        points = sorted([*loss_points, *successes], key=_ping_sort_key)[:max_points]
        self._finish_diagnostics(
            diagnostics,
            matched_count=counts["raw"],
            run_id=run_id,
            data_type="ping",
        )
        diagnostics["matched_count"] = counts["raw"]
        diagnostics["segment_count"] = diagnostics["files_scanned"]
        diagnostics["active_segment"] = latest_sample_segment
        diagnostics["last_persisted_sample_at"] = latest_sample_timestamp
        diagnostics["last_query_sample_at"] = datetime.now().astimezone().isoformat(
            timespec="milliseconds"
        )
        if counts["raw"] == 0 and diagnostics["files_scanned"]:
            diagnostics["no_data_reason"] = (
                "PING_TARGET_NOT_FOUND" if target_ip else "NO_SAMPLES"
            )
        result = {
            "raw_sample_count": counts["raw"],
            "effective_sample_count": counts["effective"],
            "ignored_sample_count": counts["ignored"],
            "success_count": counts["success"],
            "loss_count": counts["loss"],
            "rtt_sample_count": counts["rtt_samples"],
            "rtt_sum_ms": rtt_sum_ms,
            "current_rtt_ms": current_rtt_ms,
            "average_rtt_ms": (
                rtt_sum_ms / counts["rtt_samples"]
                if counts["rtt_samples"]
                else None
            ),
            "max_rtt_ms": max_rtt_ms,
            "points": points,
            "window_statistics": {
                minutes: {**window, "loss_rate_percent": (
                    window["lost_count"] / window["sent_count"] * 100
                    if window["sent_count"] else None
                )}
                for minutes, window in window_statistics.items()
            },
            "loss_windows": loss_windows,
            "ap_transitions": ap_transitions[:max_points],
            "position_segments": position_segments[:max_points],
            "diagnostics": diagnostics,
            "query_identity": identity.query_identity,
        }
        self._merge_ap_transition_evidence(
            result,
            run_id=run_id,
            train_id=identity.registry_train_id,
            mr_id=_resolved_wmesh_mr_id(identity),
            mr_role=identity.registry_mr_role,
            management_ip=identity.target_ip,
            start=start,
            end=end,
            max_points=max_points,
        )
        self._attach_ping_runtime(
            result,
            run_id=run_id,
            cursor_state=cursor_state,
        )
        return result

    def ping_series_incremental(
        self,
        *,
        run_id: str,
        train_id: str = "",
        mr_id: str = "",
        target_ip: str = "",
        query_identity: str = "",
        cursor: str = "",
        after_sequence: int | None = None,
        after_timestamp: str = "",
        include_warmup: bool = False,
        max_points: int = 200,
    ) -> dict[str, Any]:
        if not run_id:
            raise GroundRawQueryError("增量 Ping 查询必须指定运行")
        identity = self._resolve_ping_identity(
            run_id=run_id,
            train_id=train_id,
            mr_id=mr_id,
            target_ip=target_ip,
            query_identity=query_identity,
        )
        run_id = identity.run_id
        target_ip = identity.target_ip
        context = {
            "run_id": run_id,
            "target_ip": target_ip,
            "query_identity": identity.query_identity,
            "include_warmup": bool(include_warmup),
        }
        cursor_state = _decode_ping_cursor(cursor) if cursor else {}
        if cursor_state and any(
            cursor_state.get(key) != value for key, value in context.items()
        ):
            raise GroundRawQueryError(
                "Ping 增量游标与当前目标不匹配",
                code="RAW_CURSOR_INVALID",
            )
        offsets = {
            str(key): max(0, int(value))
            for key, value in dict(cursor_state.get("offsets") or {}).items()
        }
        cursor_timestamp = str(
            after_timestamp or cursor_state.get("after_timestamp") or ""
        )
        cursor_sequence = (
            after_sequence
            if after_sequence is not None
            else _optional_int(cursor_state.get("after_sequence"))
        )
        start = _parse_time(cursor_timestamp)
        now = datetime.now().astimezone()
        if start is None:
            run = self.repository.get_run(run_id) or {}
            start = _first_time(
                run.get("actual_started_at"),
                run.get("scheduled_start_at"),
                run.get("created_at"),
            ) or now - timedelta(minutes=30)
        if start > now:
            start = now
        diagnostics = _new_diagnostics(run_id, start, now)
        _attach_identity_diagnostics(diagnostics, identity)
        limit = max(1, min(int(max_points), MAX_INCREMENTAL_POINTS))
        files = self.repository.list_raw_files_for_query(
            data_type="ping",
            start_time=start.isoformat(),
            end_time=now.isoformat(),
            run_id=run_id,
            train_id=identity.registry_train_id,
            device_uuid=identity.registry_device_uuid,
            mr_role=identity.registry_mr_role,
            limit=MAX_QUERY_FILES,
        )
        diagnostics["files_considered"] = len(files)
        diagnostics["registered_record_count"] = sum(
            max(0, int(row.get("record_count") or 0)) for row in files
        )
        records: list[dict[str, Any]] = []
        has_more = False
        started = time.monotonic()
        original_offset_ids = set(offsets)
        processed_files: list[dict[str, Any]] = []
        observed_signatures: set[tuple[str, str]] = set()
        for file_index, registered in enumerate(files):
            path = self._registered_path(str(registered.get("relative_path") or ""))
            gzip_path = (
                self._registered_path(str(registered.get("gzip_path") or ""))
                if registered.get("gzip_path")
                else None
            )
            if not path.is_file() and not (gzip_path and gzip_path.is_file()):
                continue
            file_id = str(registered.get("file_id") or "")
            registered_end = _parse_time(str(registered.get("end_time") or ""))
            if (
                file_id not in original_offset_ids
                and registered_end is not None
                and registered_end < start
            ):
                continue
            diagnostics["files_scanned"] += 1
            diagnostics["_sources"] = ["ACTIVE"]
            processed_files.append(registered)
            compressed = not path.is_file()
            file_size = (
                int(registered.get("size_bytes") or 0)
                if compressed
                else path.stat().st_size
            )
            offset = min(max(0, offsets.get(file_id, 0)), file_size)
            has_file_offset = file_id in original_offset_ids
            handle_context = (
                gzip.open(gzip_path, "rb") if compressed else path.open("rb")
            )
            with handle_context as handle:
                handle.seek(offset)
                while len(records) < limit:
                    line_offset = handle.tell()
                    remaining = file_size - line_offset
                    if remaining <= 0:
                        break
                    line = handle.readline(remaining)
                    if not line:
                        break
                    if not line.endswith(b"\n"):
                        handle.seek(line_offset)
                        break
                    diagnostics["bytes_scanned"] += len(line)
                    diagnostics["records_scanned"] += 1
                    if _budget_exhausted(
                        diagnostics,
                        started,
                        data_type="ping",
                    ):
                        diagnostics["truncated"] = True
                        has_more = True
                        break
                    offsets[file_id] = handle.tell()
                    try:
                        item = json.loads(line.decode("utf-8"))
                    except (
                        TypeError,
                        UnicodeDecodeError,
                        json.JSONDecodeError,
                    ):
                        diagnostics["malformed_record_count"] += 1
                        continue
                    if not isinstance(item, dict):
                        diagnostics["malformed_record_count"] += 1
                        continue
                    if not identity.matches_record(item):
                        continue
                    self._assert_target_identity(
                        identity,
                        item,
                        observed_signatures,
                    )
                    sample_time = _parse_time(str(item.get("ts") or ""))
                    if sample_time is None:
                        continue
                    if not has_file_offset and not _after_ping_cursor(
                        item, sample_time, cursor_timestamp, cursor_sequence
                    ):
                        continue
                    item["raw_file_id"] = file_id
                    item["raw_line_number"] = diagnostics["records_scanned"]
                    item["raw_file_status"] = str(registered.get("status") or "")
                    item["data_source"] = "ACTIVE"
                    item["archive_entry"] = ""
                    records.append(item)
                if len(records) >= limit and (
                    handle.tell() < file_size or file_index + 1 < len(files)
                ):
                    has_more = True
            if diagnostics["truncated"] or len(records) >= limit:
                break

        result = _incremental_ping_result(
            records,
            include_warmup=include_warmup,
            max_points=limit,
            diagnostics=diagnostics,
        )
        self._finish_diagnostics(
            diagnostics,
            matched_count=int(result["raw_sample_count"]),
            run_id=run_id,
            data_type="ping",
        )
        diagnostics["matched_count"] = int(result["raw_sample_count"])
        if not records and diagnostics["files_scanned"]:
            diagnostics["no_data_reason"] = "NEW_SAMPLES_PENDING"
        cursor_state = {
            **context,
            "offsets": _prune_cursor_offsets(processed_files, offsets),
            "after_timestamp": (
                str(records[-1].get("ts") or "")
                if records
                else cursor_timestamp
            ),
            "after_sequence": (
                _optional_int(records[-1].get("seq"))
                if records
                else cursor_sequence
            ),
        }
        result["has_more"] = has_more
        result["query_identity"] = identity.query_identity
        self._merge_ap_transition_evidence(
            result,
            run_id=run_id,
            train_id=identity.registry_train_id,
            mr_id=_resolved_wmesh_mr_id(identity),
            mr_role=identity.registry_mr_role,
            management_ip=identity.target_ip,
            start=start,
            end=now,
            max_points=limit,
        )
        self._attach_ping_runtime(
            result,
            run_id=run_id,
            cursor_state=cursor_state,
        )
        return result

    def _merge_ap_transition_evidence(
        self,
        result: dict[str, Any],
        *,
        run_id: str,
        train_id: str,
        mr_id: str,
        mr_role: str,
        management_ip: str,
        start: datetime,
        end: datetime,
        max_points: int,
    ) -> None:
        """Project persisted WMESH switches as standalone Ping-chart events.

        Ping sampling and WMESH logging are asynchronous.  A marker must
        therefore come from the persisted switch event rather than a Ping
        sample which happened to land in the same millisecond.
        """

        lower = start - timedelta(seconds=5)
        upper = end + timedelta(seconds=5)
        receive_lower = lower - timedelta(
            seconds=WMESH_COMPLETE_CLOCK_SKEW_SECONDS
        )
        receive_upper = upper + timedelta(
            seconds=WMESH_COMPLETE_CLOCK_SKEW_SECONDS
        )
        events = [
            event
            for event in self.repository.list_wmesh_events_for_identity(
                run_id=run_id,
                train_id=train_id,
                mr_id=mr_id,
                mr_role=mr_role,
                source_ip=management_ip,
                start_time=receive_lower.isoformat(timespec="milliseconds"),
                end_time=receive_upper.isoformat(timespec="milliseconds"),
            )
            if _wmesh_event_matches_identity(
                event,
                train_id=train_id,
                mr_id=mr_id,
                mr_role=mr_role,
                management_ip=management_ip,
            )
        ]
        if not events:
            return
        scoped: list[dict[str, Any]] = []
        for event in events:
            moment = _wmesh_event_time(event)
            if moment is not None and lower <= moment <= upper:
                scoped.append(event)
        switches = [
            event
            for event in scoped
            if str(event.get("event_type") or "").upper()
            == "MESH_ACTIVELINK_SWITCH"
        ]
        if not switches:
            return

        projected = [
            _wmesh_transition_marker(
                event,
                scoped,
                train_id=train_id,
                mr_id=mr_id,
                mr_role=mr_role,
                management_ip=management_ip,
            )
            for event in switches
            if _wmesh_event_time(event) is not None
        ]
        markers: list[dict[str, Any]] = []
        seen: set[tuple[object, ...]] = set()
        for marker in projected:
            identity = _wmesh_marker_identity(marker)
            if identity in seen:
                continue
            seen.add(identity)
            markers.append(marker)
        markers.sort(key=lambda item: str(item.get("ts") or ""))
        result["ap_transitions"] = markers[:max_points]

    def ping_samples(
        self,
        *,
        run_id: str = "",
        train_id: str = "",
        mr_id: str = "",
        target_ip: str = "",
        query_identity: str = "",
        start_time: str = "",
        end_time: str = "",
        include_warmup: bool = False,
        page: int = 1,
        page_size: int = 100,
    ) -> dict[str, Any]:
        identity = self._resolve_ping_identity(
            run_id=run_id,
            train_id=train_id,
            mr_id=mr_id,
            target_ip=target_ip,
            query_identity=query_identity,
        )
        run_id = identity.run_id
        target_ip = identity.target_ip
        start, end = self._time_range(
            run_id,
            start_time,
            end_time,
            data_type="ping",
            train_id=identity.registry_train_id,
            mr_id=identity.registry_device_uuid,
            mr_role=identity.registry_mr_role,
        )
        diagnostics = _new_diagnostics(run_id, start, end)
        _attach_identity_diagnostics(diagnostics, identity)
        page = max(1, min(int(page), 200))
        page_size = max(1, min(int(page_size), 500))
        keep_count = page * page_size
        matched: list[tuple[float, int, dict[str, Any]]] = []
        counts = {"raw": 0, "effective": 0, "ignored": 0}
        serial = 0
        observed_signatures: set[tuple[str, str]] = set()
        for item in self._records(
            data_type="ping",
            run_id=run_id,
            train_id=identity.registry_train_id,
            mr_id=identity.registry_device_uuid,
            start=start,
            end=end,
            time_key="ts",
            diagnostics=diagnostics,
            mr_role=identity.registry_mr_role,
        ):
            if not identity.matches_record(item):
                continue
            self._assert_target_identity(
                identity,
                item,
                observed_signatures,
            )
            counts["raw"] += 1
            ignored = bool(item.get("warmup_ignored"))
            counts["ignored" if ignored else "effective"] += 1
            if include_warmup or not ignored:
                serial += 1
                parsed = _parse_time(str(item.get("ts") or ""))
                if parsed is None:
                    continue
                entry = (parsed.timestamp(), serial, item)
                if len(matched) < keep_count:
                    heapq.heappush(matched, entry)
                elif entry[:2] > matched[0][:2]:
                    heapq.heapreplace(matched, entry)
        matched_items = [
            item
            for _timestamp, _serial, item in sorted(
                matched, key=lambda entry: (entry[0], entry[1]), reverse=True
            )
        ]
        offset = (page - 1) * page_size
        total = (
            counts["effective"] + counts["ignored"]
            if include_warmup
            else counts["effective"]
        )
        self._finish_diagnostics(
            diagnostics,
            matched_count=counts["raw"],
            run_id=run_id,
            data_type="ping",
        )
        diagnostics["matched_count"] = counts["raw"]
        return {
            "items": matched_items[offset : offset + page_size],
            "total": total,
            "page": page,
            "page_size": page_size,
            "raw_sample_count": counts["raw"],
            "effective_sample_count": counts["effective"],
            "ignored_sample_count": counts["ignored"],
            "diagnostics": diagnostics,
            "query_identity": identity.query_identity,
        }

    def syslog_records(
        self,
        *,
        run_id: str = "",
        train_id: str = "",
        mr_id: str = "",
        mr_name: str = "",
        source_ip: str = "",
        system_name: str = "",
        mr_role: str | Iterable[str] = "",
        facility: str = "",
        severity: str | Iterable[str] = "",
        identity_status: str | Iterable[str] = "",
        event_type: str | Iterable[str] = "",
        event_category: str = "",
        event_family: str | Iterable[str] = "",
        cfg_command_source: str | Iterable[str] = "",
        physical_state: str | Iterable[str] = "",
        correlation_status: str | Iterable[str] = "",
        correlation_confidence: str | Iterable[str] = "",
        peer_name: str = "",
        data_source: str | Iterable[str] = "",
        keyword: str = "",
        start_time: str = "",
        end_time: str = "",
        page: int = 1,
        page_size: int = 100,
        sort_order: str = "desc",
    ) -> dict[str, Any]:
        registered_train_id = self._registered_train_id(
            run_id,
            train_id,
            data_type="syslog",
        )
        start, end = self._time_range(
            run_id,
            start_time,
            end_time,
            data_type="syslog",
            train_id=registered_train_id,
            mr_id=mr_id,
            mr_role=mr_role,
        )
        diagnostics = _new_diagnostics(run_id, start, end)
        page = max(1, min(int(page), 200))
        page_size = max(1, min(int(page_size), 500))
        event_category = str(event_category or "").strip().casefold()
        if event_category and event_category not in SYSLOG_EVENT_CATEGORIES:
            raise GroundRawQueryError("Syslog 事件分类无效", code="INVALID_SYSLOG_CATEGORY")
        keep_count = page * page_size
        rows: list[tuple[float, int, dict[str, Any]]] = []
        matched_count = 0
        serial = 0
        filters = {
            "train_id": _filter_values(canonical_train_id_for(train_id)),
            "device_uuid": _filter_values(mr_id),
            "mr_name": _filter_values(mr_name),
            "source_ip": _filter_values(source_ip),
            "system_name": _filter_values(system_name),
            "mr_role": _filter_values(mr_role),
            "facility": _filter_values(facility),
            "severity": _filter_values(severity),
            "identity_status": _filter_values(identity_status),
            "event_type": _filter_values(event_type),
            "event_family": _filter_values(event_family),
            "cfg_command_source": _filter_values(cfg_command_source),
            "physical_state": _filter_values(physical_state),
            "peer_name": _filter_values(peer_name),
            "data_source": _filter_values(data_source),
        }
        keyword_value = keyword.casefold()
        parser = WmeshRealtimeParser()
        requires_parsed_fields = any(
            filters[field]
            for field in (
                "event_type",
                "event_family",
                "cfg_command_source",
                "physical_state",
                "peer_name",
            )
        ) or bool(event_category)
        correlation_filter_active = bool(correlation_status or correlation_confidence)
        correlated_positions = (
            self.repository.control_event_raw_positions(
                correlation_status=correlation_status,
                correlation_confidence=correlation_confidence,
            )
            if correlation_filter_active
            else set()
        )
        record_level_filters = (
            mr_name,
            source_ip,
            system_name,
            facility,
            severity,
            identity_status,
            event_type,
            event_category,
            event_family,
            cfg_command_source,
            physical_state,
            correlation_status,
            correlation_confidence,
            peer_name,
            data_source,
            keyword,
        )
        # A raw-file record_count is a file-level count, not the count inside
        # an explicit time window.  Using the newest-file shortcut for a
        # bounded time query therefore produced page-size-dependent totals
        # (the shortcut returned the registered count while a larger page
        # forced an exact scan).  Keep the shortcut for the unbounded "latest
        # page" view only; explicit time windows must have stable exact totals.
        latest_page_fast_path = (
            sort_order != "asc"
            and not start_time.strip()
            and not end_time.strip()
            and not any(record_level_filters)
            and not (train_id and not registered_train_id)
        )

        def stop_before_older_file(registered: dict[str, Any]) -> bool:
            if not latest_page_fast_path or len(rows) < keep_count:
                return False
            registered_end = _parse_time(
                str(
                    registered.get("end_time")
                    or registered.get("start_time")
                    or ""
                )
            )
            return (
                registered_end is not None
                and registered_end.timestamp() < rows[0][0]
            )

        for item in self._records(
            data_type="syslog",
            run_id=run_id,
            train_id=registered_train_id,
            mr_id=mr_id,
            mr_role=mr_role,
            start=start,
            end=end,
            time_key="receive_time",
            diagnostics=diagnostics,
            newest_first=latest_page_fast_path,
            stop_before_file=stop_before_older_file,
        ):
            if requires_parsed_fields:
                _enrich_legacy_syslog(item, parser)
            if not _syslog_event_category_matches(item, event_category):
                continue
            if correlation_filter_active and (
                str(item.get("raw_file_id") or ""),
                int(item.get("raw_line_number") or 0),
            ) not in correlated_positions:
                continue
            if any(
                expected
                and not any(value in _syslog_filter_value(item, field) for value in expected)
                for field, expected in filters.items()
            ):
                continue
            if keyword_value and keyword_value not in str(
                item.get("raw_text") or ""
            ).casefold():
                continue
            matched_count += 1
            parsed = _parse_time(str(item.get("receive_time") or ""))
            if parsed is None:
                continue
            serial += 1
            entry = (parsed.timestamp() * (-1 if sort_order == "asc" else 1), serial, item)
            if len(rows) < keep_count:
                heapq.heappush(rows, entry)
            elif entry[:2] > rows[0][:2]:
                heapq.heapreplace(rows, entry)
        row_items = [
            item
            for _timestamp, _serial, item in sorted(
                rows, key=lambda entry: (entry[0], entry[1]), reverse=True
            )
        ]
        offset = (page - 1) * page_size
        self._finish_diagnostics(
            diagnostics,
            matched_count=matched_count,
            run_id=run_id,
            data_type="syslog",
        )
        total_exact = not (
            diagnostics["truncated"] or diagnostics["optimized_latest_page"]
        )
        total = (
            max(
                matched_count,
                int(diagnostics.get("registered_record_count") or 0),
            )
            if diagnostics["optimized_latest_page"]
            else matched_count
        )
        return {
            "items": row_items[offset : offset + page_size],
            "total": total,
            "total_exact": total_exact,
            "page": page,
            "page_size": page_size,
            "diagnostics": diagnostics,
        }

    def _registered_train_id(
        self,
        run_id: str,
        train_id: str,
        *,
        data_type: str,
    ) -> str:
        if not run_id or not train_id:
            return train_id
        registered_ids = {
            str(row.get("train_id") or "")
            for row in self.repository.list_raw_files_for_run(run_id)
            if str(row.get("data_type") or "") == data_type
            and str(row.get("train_id") or "")
        }
        matches = [
            registered_id
            for registered_id in registered_ids
            if train_identity_matches((train_id,), (registered_id,))
        ]
        if len(matches) == 1:
            return matches[0]
        return "" if matches else train_id

    def _initial_ping_cursor(
        self,
        *,
        identity: GroundResolvedPingIdentity,
        include_warmup: bool,
    ) -> dict[str, Any]:
        return {
            "run_id": identity.run_id,
            "target_ip": identity.target_ip,
            "query_identity": identity.query_identity,
            "include_warmup": bool(include_warmup),
            "offsets": {},
            "after_timestamp": "",
            "after_sequence": None,
        }

    def _resolve_ping_identity(
        self,
        *,
        run_id: str,
        train_id: str,
        mr_id: str,
        target_ip: str,
        query_identity: str,
    ) -> GroundResolvedPingIdentity:
        try:
            return self.identity_resolver.resolve_ping(
                run_id=run_id,
                train_id=train_id,
                mr_id=mr_id,
                target_ip=target_ip,
                query_identity=query_identity,
            )
        except GroundIdentityResolutionError as exc:
            raise GroundRawQueryError(str(exc), code=exc.code) from exc

    @staticmethod
    def _assert_target_identity(
        identity: GroundResolvedPingIdentity,
        item: Mapping[str, Any],
        observed: set[tuple[str, str]],
    ) -> None:
        try:
            identity.assert_target_signature(
                identity.target_signature(item),
                observed,
            )
        except GroundIdentityResolutionError as exc:
            raise GroundRawQueryError(str(exc), code=exc.code) from exc

    def _attach_ping_runtime(
        self,
        result: dict[str, Any],
        *,
        run_id: str,
        cursor_state: dict[str, Any],
    ) -> None:
        points = list(result.get("points") or [])
        if points:
            latest = max(points, key=_ping_sort_key)
            cursor_state["after_timestamp"] = str(latest.get("ts") or "")
            cursor_state["after_sequence"] = _optional_int(latest.get("seq"))
        run = self.repository.get_run(run_id) if run_id else None
        target_state = str((run or {}).get("state") or "")
        if run_id == "heartbeat-resident" and self.heartbeat_runtime is not None:
            target_state = self.heartbeat_runtime().state
        result.update(
            {
                "next_cursor": _encode_ping_cursor(cursor_state),
                "latest_sequence": _optional_int(
                    cursor_state.get("after_sequence")
                ),
                "latest_timestamp": str(
                    cursor_state.get("after_timestamp") or ""
                ),
                "server_time": datetime.now()
                .astimezone()
                .isoformat(timespec="milliseconds"),
                "active": target_state
                in {"STARTING", "RUNNING", "PAUSED", "STOPPING", "HEARTBEAT_DEGRADED"},
                "target_state": target_state,
            }
        )

    def _finish_diagnostics(
        self,
        diagnostics: dict[str, Any],
        *,
        matched_count: int,
        run_id: str,
        data_type: str,
    ) -> None:
        _finish_diagnostics(diagnostics, matched_count=matched_count)
        if (
            diagnostics["data_availability"] == "MISSING"
            and run_id
            and self._has_summary(run_id, data_type)
            and diagnostics["no_data_reason"] == "NO_REGISTERED_FILES"
        ):
            diagnostics["data_availability"] = "SUMMARY_ONLY"
            diagnostics["no_data_reason"] = "SUMMARY_ONLY"

    def _has_summary(self, run_id: str, data_type: str) -> bool:
        if data_type == "ping" and self.repository.list_ping_summaries(run_id):
            return True
        run = self.repository.get_run(run_id) or {}
        raw_summary = run.get("summary")
        summary = raw_summary if isinstance(raw_summary, Mapping) else {}
        key = "ping_sample_count" if data_type == "ping" else "syslog_record_count"
        return bool(int(summary.get(key) or 0))

    def _records(
        self,
        *,
        data_type: str,
        run_id: str,
        train_id: str,
        mr_id: str,
        start: datetime,
        end: datetime,
        time_key: str,
        diagnostics: dict[str, Any],
        mr_role: str | Iterable[str] = "",
        newest_first: bool = False,
        stop_before_file: Callable[[dict[str, Any]], bool] | None = None,
        active_offsets: dict[str, int] | None = None,
    ) -> Iterator[dict[str, Any]]:
        max_query_files = (
            MAX_SYSLOG_QUERY_FILES
            if data_type == "syslog"
            else MAX_QUERY_FILES
        )
        files = self.repository.list_raw_files_for_query(
            data_type=data_type,
            start_time=start.isoformat(),
            end_time=end.isoformat(),
            run_id=run_id,
            train_id=train_id,
            device_uuid=mr_id,
            mr_role=mr_role,
            limit=max_query_files + 1,
            newest_first=newest_first,
        )
        diagnostics["files_considered"] = len(files)
        if len(files) > max_query_files:
            diagnostics["truncated"] = True
            files = files[:max_query_files]
        diagnostics["registered_record_count"] = sum(
            max(0, int(row.get("record_count") or 0)) for row in files
        )

        inspection: GroundArchiveInspection | None = None
        archive_checked = False
        registered_paths = [
            self._registered_path(str(row.get("relative_path") or ""))
            for row in files
        ]
        gzip_paths = [
            self._registered_path(str(row.get("gzip_path") or ""))
            if row.get("gzip_path")
            else None
            for row in files
        ]
        mixed_sources_possible = any(path.is_file() for path in registered_paths) and any(
            not path.is_file() for path in registered_paths
        )
        seen: set[str] | None = set() if mixed_sources_possible else None
        started = time.monotonic()
        unavailable_files = 0

        for registered, path, gzip_path in zip(
            files, registered_paths, gzip_paths, strict=True
        ):
            if _budget_exhausted(
                diagnostics,
                started,
                data_type=data_type,
            ):
                diagnostics["truncated"] = True
                break
            if stop_before_file is not None and stop_before_file(registered):
                diagnostics["optimized_latest_page"] = True
                break
            source = "ACTIVE"
            archive_entry = ""
            lines: Iterator[tuple[bytes, str]]
            if path.is_file():
                lines = _active_lines(path, allow_incomplete_tail=registered.get("status") == "OPEN")
            elif gzip_path is not None and gzip_path.is_file():
                source = "GZIP"
                lines = _gzip_lines(gzip_path)
            else:
                if not archive_checked:
                    archive_checked = True
                    try:
                        inspection = (
                            self.archive_reader.inspect_run(
                                run_id, full_integrity=False
                            )
                            if run_id
                            else None
                        )
                    except GroundArchiveReadError as exc:
                        diagnostics["data_availability"] = "CORRUPT"
                        diagnostics["no_data_reason"] = "ARCHIVE_INTEGRITY_FAILED"
                        raise GroundRawQueryError(
                            f"历史归档损坏或完整性校验失败：{exc}",
                            code="RAW_ARCHIVE_CORRUPT",
                        ) from exc
                if inspection is None:
                    unavailable_files += 1
                    diagnostics["_archive_unavailable"] = True
                    continue
                source = "ARCHIVE"
                diagnostics["legacy_archive"] = (
                    diagnostics["legacy_archive"] or inspection.legacy_manifest
                )
                try:
                    lines = self.archive_reader.iter_registered_lines(
                        inspection, registered
                    )
                except GroundArchiveReadError as exc:
                    diagnostics["data_availability"] = "CORRUPT"
                    diagnostics["no_data_reason"] = "ARCHIVE_MEMBER_MISSING"
                    raise GroundRawQueryError(
                        f"历史归档缺少已登记的原始文件：{exc}",
                        code="RAW_ARCHIVE_CORRUPT",
                    ) from exc
            diagnostics["files_scanned"] += 1
            sources = set(diagnostics.pop("_sources", []))
            sources.add(source)
            diagnostics["_sources"] = sorted(sources)

            try:
                bytes_consumed = 0
                file_id = str(registered.get("file_id") or "")
                for line_number, (line, entry) in enumerate(lines, start=1):
                    diagnostics["bytes_scanned"] += len(line)
                    diagnostics["records_scanned"] += 1
                    archive_entry = entry
                    if _budget_exhausted(
                        diagnostics,
                        started,
                        data_type=data_type,
                    ):
                        diagnostics["truncated"] = True
                        break
                    bytes_consumed += len(line)
                    if active_offsets is not None and source == "ACTIVE":
                        active_offsets[file_id] = bytes_consumed
                        if len(active_offsets) > MAX_CURSOR_FILES:
                            del active_offsets[next(iter(active_offsets))]
                    try:
                        item = json.loads(line.decode("utf-8"))
                    except (
                        TypeError,
                        UnicodeDecodeError,
                        json.JSONDecodeError,
                    ):
                        diagnostics["malformed_record_count"] += 1
                        continue
                    if not isinstance(item, dict):
                        diagnostics["malformed_record_count"] += 1
                        continue
                    ts = _parse_time(str(item.get(time_key) or ""))
                    if ts is None or ts < start or ts > end:
                        continue
                    if seen is not None:
                        dedup_key = _record_key(data_type, item, line)
                        if dedup_key in seen:
                            diagnostics["duplicate_record_count"] += 1
                            continue
                        if len(seen) >= MAX_MIXED_DEDUP_KEYS:
                            diagnostics["truncated"] = True
                            break
                        seen.add(dedup_key)
                    item["raw_file_id"] = str(registered.get("file_id") or "")
                    item["raw_line_number"] = line_number
                    item["raw_file_status"] = str(
                        registered.get("status") or ""
                    )
                    # GZIP is the durable active-file representation; keep the
                    # existing API's ACTIVE/ARCHIVE contract for consumers.
                    item["data_source"] = "ACTIVE" if source == "GZIP" else source
                    item["archive_entry"] = archive_entry if source == "ARCHIVE" else ""
                    yield item
                if diagnostics["truncated"]:
                    break
            except OSError as exc:
                raise GroundRawQueryError(
                    f"无法读取已登记的 {data_type} 原始文件"
                ) from exc
            except GroundArchiveReadError as exc:
                diagnostics["data_availability"] = "CORRUPT"
                diagnostics["no_data_reason"] = "ARCHIVE_READ_FAILED"
                raise GroundRawQueryError(
                    f"无法读取历史归档：{exc}",
                    code="RAW_ARCHIVE_CORRUPT",
                ) from exc

        if unavailable_files:
            diagnostics["_unavailable_files"] = unavailable_files

    def _registered_path(self, relative_path: str) -> Path:
        if not relative_path:
            raise GroundRawQueryError("原始文件登记路径为空")
        relative = Path(relative_path)
        if relative.is_absolute() or any(part == ".." for part in relative.parts):
            raise GroundRawQueryError("拒绝读取数据根之外的原始文件")
        candidate = self.root.joinpath(relative)
        current = self.root
        for part in relative.parts:
            current = current / part
            if current.is_symlink() or _is_junction(current):
                raise GroundRawQueryError("拒绝读取符号链接原始文件")
        path = candidate.resolve()
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise GroundRawQueryError("拒绝读取数据根之外的原始文件") from exc
        return path

    def _time_range(
        self,
        run_id: str,
        start_time: str,
        end_time: str,
        *,
        data_type: str = "",
        train_id: str = "",
        mr_id: str = "",
        mr_role: str | Iterable[str] = "",
    ) -> tuple[datetime, datetime]:
        now = datetime.now().astimezone()
        start = _parse_time(start_time)
        end = _parse_time(end_time)
        run: dict[str, Any] | None = None
        raw_start: datetime | None = None
        raw_end: datetime | None = None
        if run_id:
            run = self.repository.get_run(run_id)
            raw_files = self.repository.list_raw_files_for_run(run_id)
            if run is None and not raw_files and run_id != "heartbeat-resident":
                raise GroundRawQueryError("指定的无人值守运行不存在")
            role_values = _filter_values(mr_role)
            raw_times = [
                row
                for row in raw_files
                if (not data_type or str(row.get("data_type") or "") == data_type)
                and (not train_id or str(row.get("train_id") or "") == train_id)
                and (
                    not mr_id
                    or str(row.get("device_uuid") or "") == mr_id
                )
                and (
                    not role_values
                    or str(row.get("mr_role") or "").casefold() in role_values
                )
            ]
            starts = [
                parsed
                for row in raw_times
                if (
                    parsed := _parse_time(str(row.get("start_time") or ""))
                )
                is not None
            ]
            ends = [
                parsed
                for row in raw_times
                if (
                    parsed := _parse_time(
                        str(row.get("end_time") or row.get("start_time") or "")
                    )
                )
                is not None
            ]
            raw_start = min(starts, default=None)
            raw_end = max(ends, default=None)
        if run is not None:
            if start is None:
                start = _first_time(
                    run.get("actual_started_at"),
                    raw_start,
                    run.get("scheduled_start_at"),
                    run.get("created_at"),
                )
            if end is None:
                terminal = str(run.get("state") or "") in {
                    "COMPLETED",
                    "ERROR",
                }
                end = _first_time(
                    run.get("actual_ended_at"),
                    raw_end if terminal else None,
                    run.get("scheduled_end_at") if terminal else None,
                    run.get("updated_at") if terminal else None,
                )
                if end is None:
                    end = now
        end = end or now
        start = start or end - timedelta(minutes=30)
        if start > end:
            raise GroundRawQueryError("开始时间不能晚于结束时间")
        if (end - start) > timedelta(days=7):
            raise GroundRawQueryError("单次原始数据查询最长支持 7 天")
        return start, end


def _new_diagnostics(
    run_id: str, start: datetime, end: datetime
) -> dict[str, Any]:
    return {
        "requested_run_id": run_id,
        "resolved_start_time": start.isoformat(timespec="milliseconds"),
        "resolved_end_time": end.isoformat(timespec="milliseconds"),
        "source_kind": "NONE",
        "data_availability": "MISSING",
        "files_considered": 0,
        "files_scanned": 0,
        "registered_record_count": 0,
        "records_scanned": 0,
        "bytes_scanned": 0,
        "malformed_record_count": 0,
        "duplicate_record_count": 0,
        "truncated": False,
        "optimized_latest_page": False,
        "legacy_archive": False,
        "no_data_reason": "",
        "resolved_train_ids": [],
        "resolved_mr_ids": [],
        "raw_file_registry_hit_count": 0,
        "matched_count": 0,
    }


def _attach_identity_diagnostics(
    diagnostics: dict[str, Any],
    identity: GroundResolvedPingIdentity,
) -> None:
    diagnostics["resolved_train_ids"] = list(
        identity.registered_train_ids
    )
    diagnostics["resolved_mr_ids"] = list(identity.registered_mr_ids)


def _finish_diagnostics(
    diagnostics: dict[str, Any], *, matched_count: int
) -> None:
    sources = set(diagnostics.pop("_sources", []))
    semantic_sources = {"ACTIVE" if source == "GZIP" else source for source in sources}
    unavailable = int(diagnostics.pop("_unavailable_files", 0))
    archive_unavailable = bool(diagnostics.pop("_archive_unavailable", False))
    if len(semantic_sources) > 1:
        diagnostics["source_kind"] = "MIXED"
    elif sources:
        diagnostics["source_kind"] = next(iter(semantic_sources))
    if diagnostics.get("data_availability") == "CORRUPT":
        return
    if not diagnostics["files_considered"]:
        diagnostics["data_availability"] = "MISSING"
        diagnostics["no_data_reason"] = "NO_REGISTERED_FILES"
    elif not diagnostics["files_scanned"]:
        diagnostics["data_availability"] = "MISSING"
        diagnostics["no_data_reason"] = (
            "ARCHIVE_NOT_READY" if archive_unavailable else "RAW_FILE_MISSING"
        )
    else:
        diagnostics["data_availability"] = (
            "MIXED"
            if len(semantic_sources) > 1
            else "ACTIVE_RAW"
            if semantic_sources == {"ACTIVE"}
            else "ARCHIVED_RAW"
            if semantic_sources == {"ARCHIVE"}
            else "MISSING"
        )
    if (
        diagnostics["truncated"]
        or unavailable
        or diagnostics["malformed_record_count"]
    ):
        diagnostics["no_data_reason"] = (
            "QUERY_BUDGET_REACHED"
            if diagnostics["truncated"]
            else "SOME_RAW_FILES_MISSING"
            if unavailable
            else "MALFORMED_RECORDS_SKIPPED"
        )
    elif matched_count == 0 and diagnostics["files_scanned"]:
        diagnostics["no_data_reason"] = "FILTER_NO_MATCH"
    diagnostics["raw_file_registry_hit_count"] = int(
        diagnostics["files_considered"]
    )
    diagnostics["matched_count"] = int(matched_count)


def _budget_exhausted(
    diagnostics: dict[str, Any],
    started: float,
    *,
    data_type: str,
) -> bool:
    max_records = (
        MAX_SYSLOG_QUERY_RECORDS
        if data_type == "syslog"
        else MAX_QUERY_RECORDS
    )
    max_bytes = (
        MAX_SYSLOG_QUERY_BYTES
        if data_type == "syslog"
        else MAX_QUERY_BYTES
    )
    max_seconds = (
        MAX_SYSLOG_QUERY_SECONDS
        if data_type == "syslog"
        else MAX_QUERY_SECONDS
    )
    return (
        int(diagnostics["records_scanned"]) >= max_records
        or int(diagnostics["bytes_scanned"]) >= max_bytes
        or time.monotonic() - started >= max_seconds
    )


def _active_lines(path: Path, *, allow_incomplete_tail: bool = False) -> Iterator[tuple[bytes, str]]:
    with path.open("rb") as handle:
        remaining = os.fstat(handle.fileno()).st_size
        while remaining:
            line = handle.readline(remaining)
            if not line or (allow_incomplete_tail and not line.endswith(b"\n")):
                break
            remaining -= len(line)
            yield line, ""


def _gzip_lines(path: Path) -> Iterator[tuple[bytes, str]]:
    with gzip.open(path, "rb") as handle:
        for line in handle:
            yield line, ""


def _record_key(data_type: str, item: dict[str, Any], raw: bytes) -> str:
    if data_type == "ping":
        stable = item.get("sample_id") or (
            str(item.get("target_ip") or ""),
            str(item.get("ts") or ""),
            item.get("seq"),
        )
    else:
        stable = item.get("global_receive_sequence") or (
            str(item.get("source_ip") or ""),
            item.get("source_receive_sequence"),
            str(item.get("receive_time") or ""),
        )
    if stable in {"", None, ("", None, "")}:
        return hashlib.sha256(raw).hexdigest()
    return f"{data_type}:{stable!r}"


def _parse_time(value: str) -> datetime | None:
    if not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.tzinfo else result.astimezone()


def _ping_sort_key(item: dict[str, Any]) -> tuple[float, int, str]:
    timestamp = _parse_time(str(item.get("ts") or ""))
    sequence = _optional_int(item.get("seq"))
    return (
        timestamp.timestamp() if timestamp is not None else float("-inf"),
        sequence if sequence is not None else -1,
        str(item.get("sample_id") or ""),
    )


def _first_time(*values: object) -> datetime | None:
    for value in values:
        parsed = _parse_time(str(value or ""))
        if parsed is not None:
            return parsed
    return None


def _matches(
    item: dict[str, Any],
    *,
    train_id: str,
    mr_id: str,
    target_ip: str,
) -> bool:
    return (
        (
            not train_id
            or train_identity_matches(
                (train_id,),
                (str(item.get("train_id") or ""),),
            )
        )
        and (not mr_id or str(item.get("mr_id") or "") == mr_id)
        and (not target_ip or str(item.get("target_ip") or "") == target_ip)
    )


def _incremental_ping_result(
    records: list[dict[str, Any]],
    *,
    include_warmup: bool,
    max_points: int,
    diagnostics: dict[str, Any],
) -> dict[str, Any]:
    ordered = sorted(records, key=_ping_sort_key)
    effective = sum(not bool(item.get("warmup_ignored")) for item in ordered)
    ignored = len(ordered) - effective
    effective_rows = [
        item for item in ordered if not bool(item.get("warmup_ignored"))
    ]
    successful_rows = [item for item in effective_rows if bool(item.get("ok"))]
    loss_count = len(effective_rows) - len(successful_rows)
    rtts = [
        value
        for item in successful_rows
        if (value := _optional_float(item.get("rtt_ms"))) is not None
    ]
    points = [
        item
        for item in ordered
        if include_warmup or not bool(item.get("warmup_ignored"))
    ][:max_points]
    loss_windows: list[dict[str, Any]] = []
    current_loss: dict[str, Any] | None = None
    ap_transitions: list[dict[str, Any]] = []
    position_segments: list[dict[str, Any]] = []
    previous_position: tuple[str, str, str, str] | None = None
    for item in points:
        ignored_sample = bool(item.get("warmup_ignored"))
        if not ignored_sample and not bool(item.get("ok")):
            if current_loss is None:
                current_loss = {
                    "target_ip": str(item.get("target_ip") or ""),
                    "train_id": str(item.get("train_id") or ""),
                    "mr_id": str(item.get("mr_id") or ""),
                    "mr_name": str(item.get("mr_name") or ""),
                    "mr_position_code": str(item.get("mr_position_code") or ""),
                    "started_at": str(item.get("ts") or ""),
                    "ended_at": str(item.get("ts") or ""),
                    "loss_count": 0,
                    "current_ap_name": str(item.get("current_ap_name") or ""),
                    "station": str(item.get("station") or ""),
                    "section": str(item.get("section") or ""),
                    "ap_transition_context": str(
                        item.get("ap_transition_context") or ""
                    ),
                    "position_quality": str(
                        item.get("position_quality") or "UNKNOWN"
                    ),
                }
            current_loss["ended_at"] = str(item.get("ts") or "")
            current_loss["loss_count"] = int(current_loss["loss_count"]) + 1
        elif current_loss is not None:
            _finish_loss_window(current_loss)
            loss_windows.append(current_loss)
            current_loss = None
        position = (
            str(item.get("current_ap_identity") or ""),
            str(item.get("current_ap_name") or ""),
            str(item.get("station") or ""),
            str(item.get("section") or ""),
        )
        if position != previous_position:
            position_segments.append(
                {
                    "started_at": str(item.get("ts") or ""),
                    "target_ip": str(item.get("target_ip") or ""),
                    "current_ap_identity": position[0],
                    "current_ap_name": position[1],
                    "station": position[2],
                    "section": position[3],
                    "position_quality": str(
                        item.get("position_quality") or "UNKNOWN"
                    ),
                }
            )
            previous_position = position
    if current_loss is not None:
        _finish_loss_window(current_loss)
        loss_windows.append(current_loss)
    return {
        "raw_sample_count": len(ordered),
        "effective_sample_count": effective,
        "ignored_sample_count": ignored,
        "success_count": len(successful_rows),
        "loss_count": loss_count,
        "rtt_sample_count": len(rtts),
        "rtt_sum_ms": sum(rtts),
        "current_rtt_ms": rtts[-1] if rtts else None,
        "average_rtt_ms": sum(rtts) / len(rtts) if rtts else None,
        "max_rtt_ms": max(rtts) if rtts else None,
        "points": points,
        "loss_windows": loss_windows,
        "ap_transitions": ap_transitions,
        "position_segments": position_segments,
        "diagnostics": diagnostics,
    }


def _after_ping_cursor(
    item: dict[str, Any],
    sample_time: datetime,
    after_timestamp: str,
    after_sequence: int | None,
) -> bool:
    cursor_time = _parse_time(after_timestamp)
    if cursor_time is None:
        return True
    if sample_time > cursor_time:
        return True
    if sample_time < cursor_time:
        return False
    sequence = _optional_int(item.get("seq"))
    return (
        after_sequence is None
        or sequence is None
        or sequence > after_sequence
    )


def _encode_ping_cursor(state: dict[str, Any]) -> str:
    payload = {"v": 1, **state}
    encoded = json.dumps(
        payload,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return base64.urlsafe_b64encode(encoded).decode("ascii").rstrip("=")


def _decode_ping_cursor(value: str) -> dict[str, Any]:
    if not value or len(value) > 20_000:
        raise GroundRawQueryError(
            "Ping 增量游标无效",
            code="RAW_CURSOR_INVALID",
        )
    try:
        padding = "=" * (-len(value) % 4)
        payload = json.loads(
            base64.urlsafe_b64decode((value + padding).encode("ascii")).decode(
                "utf-8"
            )
        )
    except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
        raise GroundRawQueryError(
            "Ping 增量游标无效",
            code="RAW_CURSOR_INVALID",
        ) from exc
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise GroundRawQueryError(
            "Ping 增量游标版本无效",
            code="RAW_CURSOR_INVALID",
        )
    payload.pop("v", None)
    return payload


def _prune_cursor_offsets(
    files: list[dict[str, Any]],
    offsets: dict[str, int],
) -> dict[str, int]:
    ordered_ids = [
        str(row.get("file_id") or "")
        for row in sorted(
            files,
            key=lambda row: (
                str(row.get("status") or "") == "OPEN",
                str(row.get("start_time") or ""),
            ),
            reverse=True,
        )
    ]
    return {
        file_id: offsets[file_id]
        for file_id in ordered_ids[:MAX_CURSOR_FILES]
        if file_id in offsets
    }


def _resolved_wmesh_mr_id(identity: GroundResolvedPingIdentity) -> str:
    if identity.registry_device_uuid:
        return identity.registry_device_uuid
    if len(identity.registered_mr_ids) == 1:
        return identity.registered_mr_ids[0]
    return ""


def _wmesh_event_time(event: Mapping[str, Any]) -> datetime | None:
    if str(event.get("data_quality") or "").upper() in {
        "CLOCK_OFFSET",
        "CLOCK_JUMP",
    }:
        return _parse_time(str(event.get("receive_time") or ""))
    return _parse_time(
        str(event.get("event_time") or event.get("device_time") or event.get("receive_time") or "")
    )


def _wmesh_event_matches_identity(
    event: Mapping[str, Any],
    *,
    train_id: str,
    mr_id: str,
    mr_role: str,
    management_ip: str,
) -> bool:
    if not any((train_id, mr_id, mr_role, management_ip)):
        return True
    event_train = str(event.get("train_id") or "")
    event_mr = str(event.get("device_uuid") or "")
    event_role = str(event.get("mr_role") or "")
    event_ip = str(event.get("source_ip") or "")
    if event_train and train_id and not train_identity_matches(event_train, train_id):
        return False
    if event_mr and mr_id and event_mr != mr_id:
        return False
    if event_role and mr_role and event_role.upper() != mr_role.upper():
        return False
    return bool(
        (event_mr and mr_id)
        or (event_ip and management_ip and event_ip == management_ip)
        or (event_train and train_id and event_role and mr_role)
    )


def _wmesh_marker_identity(marker: Mapping[str, Any]) -> tuple[object, ...]:
    event_id = marker.get("syslog_event_id")
    if event_id not in {None, ""}:
        return ("event", str(event_id))
    raw_file_id = str(marker.get("raw_file_id") or "")
    raw_line_number = marker.get("raw_line_number")
    source_sequence = marker.get("source_sequence")
    if raw_file_id and raw_line_number not in {None, ""}:
        return ("raw", raw_file_id, int(raw_line_number))
    if raw_file_id and source_sequence not in {None, ""}:
        return ("sequence", raw_file_id, int(source_sequence))
    return (
        "semantic",
        str(marker.get("train_id") or ""),
        str(marker.get("mr_id") or ""),
        str(marker.get("mr_role") or ""),
        str(marker.get("event_time") or marker.get("ts") or ""),
        str(marker.get("old_ap_raw") or ""),
        str(marker.get("new_ap_raw") or ""),
    )


def _wmesh_transition_marker(
    event: Mapping[str, Any],
    candidates: list[dict[str, Any]],
    *,
    train_id: str = "",
    mr_id: str = "",
    mr_role: str = "",
    management_ip: str = "",
) -> dict[str, Any]:
    details = event.get("details") or {}
    if not isinstance(details, Mapping):
        details = {}
    moment = _wmesh_event_time(event)
    assert moment is not None
    old_raw = str(
        details.get("old_peer_mac") or event.get("previous_peer_mac") or ""
    )
    new_raw = str(details.get("new_peer_mac") or event.get("peer_mac") or "")
    old_radio = str(details.get("old_peer_radio_mac") or "")
    new_radio = str(details.get("new_peer_radio_mac") or "")
    old_physical = str(details.get("previous_peer_ap_mac") or "")
    new_physical = str(details.get("peer_ap_mac") or "")
    before = _nearest_wmesh_rssi(
        candidates,
        moment=moment,
        raw_mac=old_raw,
        radio_mac=old_radio,
        physical_mac=old_physical,
        side="old",
        before=True,
    )
    after = _nearest_wmesh_rssi(
        candidates,
        moment=moment,
        raw_mac=new_raw,
        radio_mac=new_radio,
        physical_mac=new_physical,
        side="new",
        before=False,
    )
    return {
        "event_id": f"wmesh:{event.get('id') or ''}",
        "run_id": str(event.get("run_id") or ""),
        "ts": moment.isoformat(timespec="milliseconds"),
        "event_time": moment.isoformat(timespec="milliseconds"),
        "event_type": "MESH_ACTIVELINK_SWITCH",
        "context": "wmesh_active_link_switch",
        "train_id": str(event.get("train_id") or train_id),
        "mr_id": str(event.get("device_uuid") or mr_id),
        "mr_role": str(event.get("mr_role") or mr_role),
        "management_ip": str(event.get("source_ip") or management_ip),
        "old_ap_raw": old_raw,
        "new_ap_raw": new_raw,
        "old_ap_radio_mac": normalize_mac(old_radio) or "",
        "new_ap_radio_mac": normalize_mac(new_radio) or "",
        "old_ap_id": str(details.get("previous_peer_ap_id") or ""),
        "new_ap_id": str(details.get("peer_ap_id") or ""),
        "old_ap_name": str(
            details.get("previous_peer_ap_name")
            or event.get("previous_peer_name")
            or ""
        ),
        "new_ap_name": str(details.get("peer_ap_name") or event.get("peer_name") or ""),
        "old_ap_mac": normalize_mac(old_physical) or "",
        "new_ap_mac": normalize_mac(new_physical) or "",
        "old_station": str(details.get("previous_station") or ""),
        "new_station": str(event.get("station") or ""),
        "old_section": str(details.get("previous_section") or ""),
        "new_section": str(event.get("section") or ""),
        "identity_status": str(details.get("identity_status") or ""),
        "identity_source": str(details.get("identity_source") or ""),
        "identity_revision": _optional_int(details.get("identity_revision")) or 0,
        "rssi_before": before["rssi"],
        "rssi_before_time": before["timestamp"],
        "rssi_before_delta_ms": before["delta_ms"],
        "rssi_before_reason": before["reason"],
        "rssi_after": after["rssi"],
        "rssi_after_time": after["timestamp"],
        "rssi_after_delta_ms": after["delta_ms"],
        "rssi_after_reason": after["reason"],
        "source": "MR Syslog / WMESH",
        "source_type": "SYSLOG",
        "source_event_id": event.get("id"),
        "syslog_event_id": event.get("id"),
        "raw_file_id": str(event.get("raw_file_id") or ""),
        "raw_line_number": _optional_int(event.get("raw_line_number")),
        "source_sequence": _optional_int(details.get("source_receive_sequence")),
    }


def _nearest_wmesh_rssi(
    candidates: list[dict[str, Any]],
    *,
    moment: datetime,
    raw_mac: str,
    radio_mac: str,
    physical_mac: str,
    side: str,
    before: bool,
) -> dict[str, Any]:
    wanted = {
        key
        for value in (raw_mac, radio_mac, physical_mac)
        if (key := _mac_key(value))
    }
    if not wanted:
        return {
            "rssi": None,
            "timestamp": "",
            "delta_ms": None,
            "reason": "AP_IDENTITY_UNAVAILABLE",
        }
    nearest: tuple[float, datetime, float] | None = None
    for event in candidates:
        event_time = _wmesh_event_time(event)
        if event_time is None:
            continue
        delta_seconds = (event_time - moment).total_seconds()
        if (before and not -5 <= delta_seconds <= 0) or (
            not before and not 0 <= delta_seconds <= 5
        ):
            continue
        details = event.get("details") or {}
        if not isinstance(details, Mapping):
            details = {}
        event_type = str(event.get("event_type") or "").upper()
        samples: list[tuple[object, object]] = []
        if event_type in {"MESH_LINKUP", "MESH_LINKDOWN"}:
            samples.append((event.get("peer_mac") or details.get("peer_mac"), details.get("rssi")))
        elif event_type == "MESH_ACTIVELINK_SWITCH":
            samples.append((details.get(f"{side}_peer_mac"), details.get(f"{side}_rssi")))
        for peer_mac, rssi in samples:
            value = _optional_float(rssi)
            if value is None or _mac_key(peer_mac) not in wanted:
                continue
            distance = abs(delta_seconds)
            candidate = (distance, event_time, value)
            if nearest is None or candidate[0] < nearest[0] or (
                candidate[0] == nearest[0]
                and ((before and candidate[1] > nearest[1]) or (not before and candidate[1] < nearest[1]))
            ):
                nearest = candidate
    if nearest is None:
        return {
            "rssi": None,
            "timestamp": "",
            "delta_ms": None,
            "reason": "NO_MATCHING_RSSI_SAMPLE",
        }
    _, timestamp, rssi = nearest
    return {
        "rssi": rssi,
        "timestamp": timestamp.isoformat(timespec="milliseconds"),
        "delta_ms": int((timestamp - moment).total_seconds() * 1000),
        "reason": "",
    }


def _mac_key(value: object) -> str:
    return (normalize_mac(value) or "").replace(":", "")


def _optional_int(value: object) -> int | None:
    if value in {None, ""}:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: object) -> float | None:
    if value in {None, ""}:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _syslog_filter_value(item: dict[str, Any], field: str) -> str:
    value = item.get(field)
    if field == "train_id":
        return canonical_train_id_for(value).casefold()
    if field == "system_name" and not value:
        value = item.get("hostname")
    if field == "peer_name" and not value:
        value = item.get("peer_mac")
    return str(value or "").casefold()


def _syslog_event_category_matches(item: dict[str, Any], category: str) -> bool:
    if not category:
        return True
    event_type = str(item.get("event_type") or "").strip().upper()
    expected = SYSLOG_EVENT_CATEGORY_TYPES.get(category)
    return event_type == expected if expected else event_type not in set(SYSLOG_EVENT_CATEGORY_TYPES.values())


def _enrich_legacy_syslog(
    item: dict[str, Any], parser: WmeshRealtimeParser
) -> None:
    if item.get("event_type") or not item.get("raw_text"):
        return
    receive_time = _parse_time(str(item.get("receive_time") or ""))
    if receive_time is None:
        return
    parsed = parser.parse(str(item["raw_text"]), receive_time=receive_time)
    if not parsed:
        return
    details = parsed.get("details") or {}
    item.update(
        {
            "display_enriched": True,
            "device_time": parsed.get("device_time", item.get("device_time", "")),
            "event_type": parsed.get("event_type", ""),
            "event_family": parsed.get("event_family", ""),
            "interface_name": parsed.get("interface_name", ""),
            "interface_type": parsed.get("interface_type", ""),
            "physical_state": parsed.get("physical_state", ""),
            "cfg_event_index": parsed.get("cfg_event_index", ""),
            "cfg_command_source": parsed.get("cfg_command_source", ""),
            "cfg_source": parsed.get("cfg_source", ""),
            "cfg_destination": parsed.get("cfg_destination", ""),
            "peer_name": parsed.get("peer_name", ""),
            "peer_mac": parsed.get("peer_mac", ""),
            "previous_peer_name": parsed.get("previous_peer_name", ""),
            "previous_peer_mac": parsed.get("previous_peer_mac", ""),
            "peer_radio_mac": details.get("new_peer_radio_mac", ""),
            "previous_peer_radio_mac": details.get("old_peer_radio_mac", ""),
            "rssi": details.get("rssi", details.get("new_rssi")),
            "previous_rssi": details.get("old_rssi"),
            "reason_code": details.get("reason_code", ""),
            "reason_text": details.get("reason_raw", ""),
            "parsed_details": details,
        }
    )


def _finish_loss_window(current: dict[str, Any]) -> None:
    started = _parse_time(str(current.get("started_at") or ""))
    ended = _parse_time(str(current.get("ended_at") or ""))
    current["duration_seconds"] = (
        max(0.0, (ended - started).total_seconds())
        if started is not None and ended is not None
        else 0.0
    )


__all__ = ["GroundRawQueryError", "GroundRawStreamQueryService"]
