"""Read-only HZL10 archive source for History V2.

This module deliberately does not use the live GroundUnattendedApplicationService.
The configured archive root is opened with SQLite immutable/read-only semantics and
raw files are only referenced, never changed or registered.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from collections import Counter, OrderedDict
from collections.abc import Callable
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from itertools import chain
from operator import attrgetter
from pathlib import Path
from urllib.parse import urlencode
from typing import Any, Iterator, NamedTuple


from netconsole.core.ap_identity.normalizers import normalize_mac_key


ARCHIVE_SOURCE_MODE = "archive-read-only"
ARCHIVE_ROOT_ENV = "NETCONSOLE_GROUND_ARCHIVE_ROOT"
ARCHIVE_SITE_ID = "hzl10"
VALID_METRICS = {"ping_rtt", "ping_loss", "mr_online", "mesh_state"}
_MR_STATES = {"online": "ONLINE", "offline": "OFFLINE", "gap": "GAP"}
_MESH_STATES = {
    "MESH_LINKUP": "ONLINE", "MESH_ACTIVELINK_SWITCH": "ONLINE",
    "MESH_LINKDOWN": "OFFLINE", "GAP": "GAP",
}
ALIASES = {
    "heartbeat_rtt": "ping_rtt",
    "rtt_display_ms": "ping_rtt",
    "heartbeat_loss": "ping_loss",
    "loss_percent": "ping_loss",
}
LOCAL_TZ = timezone(timedelta(hours=8))
_RANGE_CACHE: dict[tuple[str, str, int, int], tuple[datetime | None, datetime | None]] = {}
_RANGE_CACHE_LOCK = threading.Lock()
_TABLE_RANGE_CACHE: dict[tuple[str, str, str, str, int, int], tuple[datetime | None, datetime | None]] = {}
_QUERY_CACHE: OrderedDict[tuple[object, ...], tuple[dict[str, Any], int]] = OrderedDict()
_QUERY_CACHE_POINTS = 0
_QUERY_CACHE_LIMIT = 8
_QUERY_CACHE_MAX_ITEMS = 50_000
_QUERY_CACHE_LOCK = threading.Lock()


_SWITCH_LIMIT = 100
_SWITCH_TEXT_LIMITS = {
    "event_type": 64, "device_uuid": 255, "run_id": 255, "train_id": 255, "mr_role": 64,
    "receive_time": 64, "device_time": 64, "event_time": 64, "event_time_source": 64,
    "previous_peer_mac": 64, "peer_mac": 64, "section": 255, "data_quality": 64, "raw_file_id": 255,
}
_SWITCH_FIELDS = ("id", "raw_line_number", *_SWITCH_TEXT_LIMITS)
_SWITCH_COLUMNS = ", ".join((
    "id", "raw_line_number",
    *(f"CASE WHEN length({field}) <= {length} THEN {field} END AS {field}" for field, length in _SWITCH_TEXT_LIMITS.items()),
))


class _PingPointSeed(NamedTuple):
    stamp: datetime
    value: float | None
    aggregation: str
    bucket_start: str


def _point_number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


class GroundArchiveHistoryV2Error(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _parse_time(value: str) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=LOCAL_TZ)
    return stamp.astimezone(timezone.utc)


def _explicit_clock(value: str) -> datetime | None:
    if value.endswith("-00:00") or not re.search(r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])\Z", value):
        return None
    try:
        stamp = datetime.fromisoformat(value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value)
        return stamp.astimezone(timezone.utc) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _iso(value: str | None) -> str:
    stamp = _parse_time(str(value or ""))
    if stamp is None:
        return ""
    return stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _json_details(value: object) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        return {"raw": str(value)}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def _db_naive_time(value: datetime) -> str:
    return value.astimezone(LOCAL_TZ).replace(tzinfo=None).isoformat(timespec="milliseconds")


def _optional_range_schema_missing(error: sqlite3.DatabaseError) -> bool:
    # Older immutable exports may legitimately omit an optional source table
    # or its time column. An interrupted, busy or corrupt database is not empty.
    return (
        getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_ERROR
        and str(error).startswith(("no such table:", "no such column:"))
    )


def _normalise_metric(value: str) -> str:
    token = value.strip()
    return ALIASES.get(token, token)


class GroundArchiveHistoryV2Service:
    def __init__(self, root: Path, *, site_id: str = ARCHIVE_SITE_ID) -> None:
        self.root = root.resolve()
        self.site_id = site_id
        self.db_path = self.root / "index.sqlite"
        if not self.root.is_dir() or not self.db_path.is_file():
            raise GroundArchiveHistoryV2Error(
                "GROUND_ARCHIVE_UNAVAILABLE",
                "HZL10 只读归档根或 index.sqlite 不存在",
                status_code=503,
            )

    @classmethod
    def from_environment(cls, *, site_id: str = ARCHIVE_SITE_ID) -> "GroundArchiveHistoryV2Service":
        configured = os.environ.get(ARCHIVE_ROOT_ENV, "").strip()
        if not configured:
            raise GroundArchiveHistoryV2Error(
                "GROUND_ARCHIVE_NOT_CONFIGURED",
                f"未配置 {ARCHIVE_ROOT_ENV}，归档模式保持关闭",
                status_code=503,
            )
        configured_root = Path(configured)
        ground_relative = Path("files") / "rail_transit" / "ground_unattended"
        candidates = (
            configured_root / "sites" / site_id / ground_relative,
            configured_root / site_id / ground_relative,
            configured_root,
        )
        root = next(
            (candidate for candidate in candidates if (candidate / "index.sqlite").is_file()),
            None,
        )
        if root is None:
            raise GroundArchiveHistoryV2Error(
                "GROUND_ARCHIVE_UNAVAILABLE",
                f"归档根不存在局点 {site_id} 的只读 index.sqlite",
                status_code=503,
            )
        return cls(root, site_id=site_id)

    @contextmanager
    def _connection(self, should_cancel: Any = None) -> Iterator[sqlite3.Connection]:
        uri = self.db_path.as_uri() + "?mode=ro&immutable=1"
        try:
            connection = sqlite3.connect(uri, uri=True, timeout=0)
        except sqlite3.DatabaseError as exc:
            raise GroundArchiveHistoryV2Error(
                "GROUND_ARCHIVE_INDEX_UNREADABLE", "只读归档索引无法打开", status_code=503,
            ) from exc
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            if should_cancel is not None:
                connection.set_progress_handler(lambda: 1 if should_cancel() else 0, 1000)
            yield connection
        except sqlite3.DatabaseError as exc:
            code = (getattr(exc, "sqlite_errorcode", None) or 0) & 0xff
            if code == sqlite3.SQLITE_INTERRUPT and should_cancel is not None and should_cancel():
                raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_CANCELLED", "归档查询已取消", status_code=499) from exc
            if code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_INDEX_BUSY", "归档索引暂时繁忙，请稍后重试", status_code=503) from exc
            if code in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
                raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_INDEX_UNREADABLE", "只读归档索引无法读取", status_code=503) from exc
            raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_QUERY_FAILED", "无法完成只读归档查询", status_code=503) from exc
        finally:
            connection.close()

    def metadata(self) -> dict[str, Any]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT device_uuid AS mr_id, train_id, mr_role, device_name, management_ip
                FROM ground_unattended_train_endpoints
                WHERE site_id=? ORDER BY train_id, mr_role, device_uuid
                """,
                (self.site_id,),
            ).fetchall()
            start, end = self._available_range(connection)
            return {
                "site_id": self.site_id,
                "source_mode": ARCHIVE_SOURCE_MODE,
                "archive_root": str(self.root),
                "mrs": [dict(row) for row in rows],
                "full_start_time": _iso(start),
                "full_end_time": _iso(end),
                "quick_ping": {"available": False, "reason": "备份未包含 quick_ping 数据"},
            }

    def query(
        self,
        *,
        metrics: list[str],
        start_time: str,
        end_time: str,
        resolution: str,
        mr_id: str = "",
        limit: int = 6000,
        should_cancel: Any = None,
        target_ip: str = "",
        archive_clock_evidence: bool = False,
    ) -> dict[str, Any]:
        self._raise_if_cancelled(should_cancel)
        if resolution not in {"raw", "1m", "5m", "1h"}:
            raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_RESOLUTION_INVALID", "归档分辨率无效")
        start = _parse_time(start_time)
        end = _parse_time(end_time)
        if start is None or end is None or end <= start:
            raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_TIME_INVALID", "归档时间范围无效")
        selected = list(dict.fromkeys(_normalise_metric(item) for item in metrics if _normalise_metric(item) in VALID_METRICS))
        if target_ip:
            try:
                ip_address(target_ip)
            except ValueError as exc:
                raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_TARGET_INVALID", "请输入归档中记录的完整目标 IP") from exc
            if any(_normalise_metric(item) not in {"ping_rtt", "ping_loss"} for item in metrics):
                raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_TARGET_METRIC", "按目标 IP 只支持 Ping 汇总指标")
            selected = selected or ["ping_rtt", "ping_loss"]
        if not selected:
            selected = ["ping_rtt", "ping_loss", "mr_online", "mesh_state"]
        limit = max(100, min(int(limit or 6000), 10000))
        with_clocks = archive_clock_evidence and not target_ip
        cache_key = None
        # Explicit evidence reads must neither populate nor hit the legacy cache.
        if not target_ip and not with_clocks:
            cache_key = self._query_cache_key(selected, start_time, end_time, resolution, mr_id, limit)
            cached = self._query_cache_get(cache_key)
            if cached is not None:
                self._raise_if_cancelled(should_cancel)
                cached["cache"] = "hit"
                return cached
        with self._connection(should_cancel) as connection:
            actual_start, actual_end = self._available_range(connection, should_cancel)
            if actual_start is None or actual_end is None:
                raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_EMPTY", "归档没有可查询的 Ground 历史数据", status_code=404)
            if not target_ip:
                start, end = self._clamp_range(start, end, actual_start, actual_end)
            points: list[dict[str, Any]] = []
            metric_budget = max(1, limit // max(1, len(selected)))
            ping_metrics = {metric for metric in selected if metric in {"ping_rtt", "ping_loss"}}
            ping_points = (
                self._ping_points_for_metrics(connection, ping_metrics, start, end, resolution, mr_id, metric_budget, target_ip, with_clocks)
                if ping_metrics else {}
            )
            for metric in selected:
                self._raise_if_cancelled(should_cancel)
                if metric in {"ping_rtt", "ping_loss"}:
                    points.extend(ping_points.get(metric, []))
                elif metric == "mr_online":
                    points.extend(self._state_points(connection, "mr_online", start, end, mr_id, metric_budget))
                elif metric == "mesh_state":
                    points.extend(self._mesh_points(connection, start, end, mr_id, metric_budget, should_cancel))
            points.sort(key=lambda item: (str(item["timestamp"]), str(item["metric"]), str(item.get("aggregation_type", ""))))
            events, events_truncated = (
                ([], False) if target_ip else self._events(connection, start, end, mr_id, min(1000, limit), with_clocks)
            )
            self._raise_if_cancelled(should_cancel)
            result = {
                "domain": "ground",
                "query": {
                    "source_id": f"ground.{self.site_id}.archive",
                    "site_id": self.site_id,
                    "mr_id": mr_id,
                    **({"archive_clock_evidence": True} if with_clocks else {}),
                    **({"target_ip": target_ip} if target_ip else {}),
                    "metric": selected,
                    "start_time": start.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                    "end_time": end.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                    "resolution": resolution,
                    "limit": limit,
                },
                "points": points,
                "events": events,
                **({"events_truncated": events_truncated} if with_clocks else {}),
                "full_start_time": _iso(actual_start),
                "full_end_time": _iso(actual_end),
                "next_cursor": None,
                "truncated": len(points) >= limit,
                "cache": "miss",
                "source_mode": ARCHIVE_SOURCE_MODE,
            }
        self._raise_if_cancelled(should_cancel)
        if cache_key is not None:
            self._query_cache_set(cache_key, result)
        return result

    def wmesh_switch_evidence(self, *, mr_id: str, start_time: str, end_time: str, should_cancel: Any = None) -> dict[str, Any]:
        """WMESH reports in an explicit receive-clock window, never inferred from snapshots."""
        self._raise_if_cancelled(should_cancel)
        start, end = _explicit_clock(start_time), _explicit_clock(end_time)
        if not mr_id or mr_id.casefold() in {"all", "*"} or mr_id != mr_id.strip():
            raise GroundArchiveHistoryV2Error("GROUND_WMESH_MR_REQUIRED", "请选择已归档的单个 MR 设备标识")
        if start is None or end is None or not timedelta(0) < end - start <= timedelta(hours=24):
            raise GroundArchiveHistoryV2Error("GROUND_WMESH_WINDOW_INVALID", "接收时间窗须带时区，且不超过 24 小时")
        with self._connection(should_cancel) as connection:
            columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(ground_unattended_wmesh_events)")}
            if not {"site_id", *_SWITCH_FIELDS}.issubset(columns):
                raise GroundArchiveHistoryV2Error("GROUND_WMESH_EVIDENCE_UNAVAILABLE", "此归档缺少用于核实切换的字段", status_code=422)
            # Explicit receive offsets only. Do not align naive device/receive clocks to the graph.
            rows = connection.execute(
                f"""SELECT {_SWITCH_COLUMNS}
                    FROM ground_unattended_wmesh_events
                    WHERE site_id=? AND device_uuid=? AND event_type='MESH_ACTIVELINK_SWITCH'
                      AND (substr(receive_time, -1)='Z'
                        OR substr(receive_time, -6) GLOB '[+-][0-9][0-9]:[0-9][0-9]')
                      AND length(receive_time) <= 64 AND receive_time NOT LIKE '%-00:00'
                      AND julianday(receive_time)>=julianday(?) AND julianday(receive_time)<=julianday(?)
                    ORDER BY julianday(receive_time), id LIMIT ?""",
                (self.site_id, mr_id, start.isoformat(), end.isoformat(), _SWITCH_LIMIT + 1),
            ).fetchall()
        candidates = [(dict(row), _explicit_clock(str(row["receive_time"] or ""))) for row in rows]
        collisions = Counter(stamp for _, stamp in candidates if stamp is not None)
        items = []
        for row, stamp in candidates[:_SWITCH_LIMIT]:
            if stamp is None or not start <= stamp <= end:
                continue
            old = normalize_mac_key(row["previous_peer_mac"])
            new = normalize_mac_key(row["peer_mac"])
            has_locator = (bool(str(row["raw_file_id"] or "").strip())
                           and type(row["raw_line_number"]) is int and row["raw_line_number"] >= 1)
            flags = []
            if not has_locator:
                flags.append("RAW_LOCATOR_MISSING")
            if row["data_quality"] != "COMPLETE":
                flags.append("SOURCE_QUALITY_NOT_COMPLETE")
            if old and new and old == new:
                flags.append("PEER_CONFLICT")
            elif not old or not new:
                flags.append("PEER_MISSING_OR_INVALID")
            if collisions[stamp] > 1:
                flags.append("RECEIVE_CLOCK_OVERLAP")
            items.append({
                **{key: row[key] for key in _SWITCH_FIELDS if key not in {"raw_file_id", "raw_line_number"}},
                "raw_file_id": row["raw_file_id"] if has_locator else None,
                "raw_line_number": row["raw_line_number"] if has_locator else None,
                "direction_status": "reported" if not flags else "undetermined",
                "evidence_flags": flags,
            })
        self._raise_if_cancelled(should_cancel)
        return {
            "source_mode": ARCHIVE_SOURCE_MODE, "source_type": "WMESH_SYSLOG",
            "site_id": self.site_id, "mr_id": mr_id, "start_time": start_time, "end_time": end_time,
            "clock_basis": "RECEIVE_TIME", "items": items, "truncated": len(rows) > _SWITCH_LIMIT,
        }

    @staticmethod
    def _raise_if_cancelled(should_cancel: Any) -> None:
        if should_cancel is not None and should_cancel():
            raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_CANCELLED", "归档查询已取消", status_code=499)

    def _file_revision(self) -> tuple[int, int]:
        try:
            stat = self.db_path.stat()
            return stat.st_mtime_ns, stat.st_size
        except OSError:
            return 0, 0

    def _query_cache_key(
        self,
        metrics: list[str],
        start_time: str,
        end_time: str,
        resolution: str,
        mr_id: str,
        limit: int,
    ) -> tuple[object, ...]:
        mtime_ns, size = self._file_revision()
        return (
            str(self.root), self.site_id, mtime_ns, size,
            tuple(metrics), start_time, end_time, resolution, mr_id, limit,
        )

    @staticmethod
    def _query_cache_get(key: tuple[object, ...]) -> dict[str, Any] | None:
        with _QUERY_CACHE_LOCK:
            entry = _QUERY_CACHE.get(key)
            if entry is None:
                return None
            _QUERY_CACHE.move_to_end(key)
            return deepcopy(entry[0])

    @staticmethod
    def _query_cache_set(key: tuple[object, ...], result: dict[str, Any]) -> None:
        global _QUERY_CACHE_POINTS
        item_count = len(result.get("points", [])) + len(result.get("events", []))
        if item_count > _QUERY_CACHE_MAX_ITEMS:
            return
        with _QUERY_CACHE_LOCK:
            previous = _QUERY_CACHE.pop(key, None)
            if previous is not None:
                _QUERY_CACHE_POINTS -= previous[1]
            _QUERY_CACHE[key] = (deepcopy(result), item_count)
            _QUERY_CACHE_POINTS += item_count
            while _QUERY_CACHE and (
                len(_QUERY_CACHE) > _QUERY_CACHE_LIMIT
                or _QUERY_CACHE_POINTS > _QUERY_CACHE_MAX_ITEMS
            ):
                _, (_, evicted_count) = _QUERY_CACHE.popitem(last=False)
                _QUERY_CACHE_POINTS -= evicted_count

    @staticmethod
    def _clamp_range(start: datetime, end: datetime, actual_start: datetime, actual_end: datetime) -> tuple[datetime, datetime]:
        duration = end - start
        if end < actual_start or start > actual_end:
            end = actual_end
            start = max(actual_start, end - duration)
        else:
            start = max(start, actual_start)
            end = min(end, actual_end)
        return start, end

    def _available_range(
        self, connection: sqlite3.Connection, should_cancel: Any = None,
    ) -> tuple[datetime | None, datetime | None]:
        try:
            stat = self.db_path.stat()
            cache_key = (str(self.root), self.site_id, stat.st_mtime_ns, stat.st_size)
        except OSError:
            cache_key = (str(self.root), self.site_id, 0, 0)
        with _RANGE_CACHE_LOCK:
            cached = _RANGE_CACHE.get(cache_key)
        self._raise_if_cancelled(should_cancel)
        if cached is not None:
            return cached

        values: list[str] = []
        for table, minimum_column, maximum_column in (
            ("ground_unattended_ping_summaries", "bucket_start", "bucket_start"),
            ("ground_unattended_ac_snapshots", "received_at", "received_at"),
            ("ground_unattended_wmesh_events", "event_time", "event_time"),
            ("ground_unattended_events", "ts", "ts"),
        ):
            try:
                minimum = connection.execute(
                    f"SELECT {minimum_column} FROM {table} "
                    "WHERE site_id=? AND COALESCE(TRIM(" + minimum_column + "), '') <> '' "
                    f"ORDER BY julianday({minimum_column}) ASC LIMIT 1",
                    (self.site_id,),
                ).fetchone()
                maximum = connection.execute(
                    f"SELECT {maximum_column} FROM {table} "
                    "WHERE site_id=? AND COALESCE(TRIM(" + maximum_column + "), '') <> '' "
                    f"ORDER BY julianday({maximum_column}) DESC LIMIT 1",
                    (self.site_id,),
                ).fetchone()
            except sqlite3.DatabaseError as exc:
                if _optional_range_schema_missing(exc):
                    continue
                raise
            for item in (minimum[0] if minimum else None, maximum[0] if maximum else None):
                if item:
                    values.append(str(item))
        parsed = [_parse_time(item) for item in values]
        parsed = [item for item in parsed if item is not None]
        result = (min(parsed), max(parsed)) if parsed else (None, None)
        self._raise_if_cancelled(should_cancel)
        with _RANGE_CACHE_LOCK:
            _RANGE_CACHE[cache_key] = result
            if len(_RANGE_CACHE) > 8:
                _RANGE_CACHE.pop(next(iter(_RANGE_CACHE)))
        return result

    def _table_time_range(
        self,
        connection: sqlite3.Connection,
        table: str,
        column: str,
        should_cancel: Any = None,
    ) -> tuple[datetime | None, datetime | None]:
        mtime_ns, size = self._file_revision()
        cache_key = (str(self.root), self.site_id, table, column, mtime_ns, size)
        with _RANGE_CACHE_LOCK:
            cached = _TABLE_RANGE_CACHE.get(cache_key)
        self._raise_if_cancelled(should_cancel)
        if cached is not None:
            return cached
        try:
            row = connection.execute(
                f"SELECT MIN({column}), MAX({column}) FROM {table} WHERE site_id=?",
                (self.site_id,),
            ).fetchone()
        except sqlite3.DatabaseError as exc:
            if not _optional_range_schema_missing(exc):
                raise
            result = (None, None)
        else:
            result = (_parse_time(str(row[0] or "")), _parse_time(str(row[1] or "")))
        self._raise_if_cancelled(should_cancel)
        with _RANGE_CACHE_LOCK:
            _TABLE_RANGE_CACHE[cache_key] = result
            if len(_TABLE_RANGE_CACHE) > 16:
                _TABLE_RANGE_CACHE.pop(next(iter(_TABLE_RANGE_CACHE)))
        return result

    @staticmethod
    def _where_mr(mr_id: str, column: str = "mr_id") -> tuple[str, list[str]]:
        if not mr_id or mr_id.lower() in {"all", "*"}:
            return "", []
        return f" AND {column}=?", [mr_id]

    def _ping_points(
        self,
        connection: sqlite3.Connection,
        metric: str,
        start: datetime,
        end: datetime,
        resolution: str,
        mr_id: str,
        budget: int,
    ) -> list[dict[str, Any]]:
        return self._ping_points_for_metrics(
            connection, {metric}, start, end, resolution, mr_id, budget
        ).get(metric, [])

    def _ping_points_for_metrics(
        self,
        connection: sqlite3.Connection,
        metrics: set[str],
        start: datetime,
        end: datetime,
        resolution: str,
        mr_id: str,
        budget: int,
        target_ip: str = "",
        with_clocks: bool = False,
    ) -> dict[str, list[dict[str, Any]]]:
        bucket = "ap_segment" if resolution == "raw" else ("5m" if resolution in {"5m", "1h"} else "1m")
        mr_where, mr_params = self._where_mr(mr_id)
        if target_ip:
            columns = connection.execute("PRAGMA table_info(ground_unattended_ping_summaries)")
            if not any(row["name"] == "target_ip" for row in columns):
                raise GroundArchiveHistoryV2Error("GROUND_ARCHIVE_TARGET_UNAVAILABLE", "此归档未保存 Ping 目标地址，不能按 IP 区分")
            mr_where += " AND target_ip=?"
            mr_params.append(target_ip)
        # In an address-specific summary a success without a measured RTT is
        # not zero. Keep the existing overview query and its outputs unchanged.
        measured = "AND SUM(CASE WHEN success_count>0 AND avg_rtt_ms IS NULL THEN 1 ELSE 0 END)=0" if target_ip else ""
        cursor = connection.execute(
            f"""
            SELECT MIN(id) AS id,bucket_start,MAX(bucket_end) AS bucket_end,
                   SUM(raw_sample_count) AS raw_sample_count,
                   SUM(success_count) AS success_count,
                   SUM(loss_count) AS loss_count,
                   CASE WHEN SUM(raw_sample_count) > 0
                        THEN SUM(loss_count) * 100.0 / SUM(raw_sample_count)
                        ELSE NULL END AS loss_rate_percent,
                   MIN(min_rtt_ms) AS min_rtt_ms,
                   CASE WHEN SUM(success_count) > 0 {measured}
                        THEN SUM(CASE WHEN avg_rtt_ms IS NOT NULL THEN avg_rtt_ms * success_count ELSE 0 END)
                             / SUM(success_count)
                        ELSE NULL END AS avg_rtt_ms,
                   MAX(max_rtt_ms) AS max_rtt_ms
            FROM ground_unattended_ping_summaries
            WHERE site_id=? AND bucket_kind=?
              AND julianday(bucket_end)>=julianday(?) AND julianday(bucket_start)<=julianday(?)
              {mr_where}
            GROUP BY bucket_start
            ORDER BY bucket_start
            """,
            (self.site_id, bucket, start.isoformat(), end.isoformat(), *mr_params),
        )
        # Read only a small prefix to choose the projection strategy. On long
        # charts keep compact candidates and format only the retained samples.
        # A short chart uses the direct projection without staging every point.
        probe_limit = max(256, budget // (3 if "ping_rtt" in metrics else 1))
        prefix = cursor.fetchmany(probe_limit + 1)
        defer = len(prefix) > probe_limit
        rows = chain(prefix, cursor) if defer else iter(prefix)
        del prefix
        output: dict[str, list[dict[str, Any]]] = {metric: [] for metric in metrics}
        staged: dict[str, list[_PingPointSeed]] = {metric: [] for metric in metrics} if defer else {}
        locator_prefix = "archive://index.sqlite#ground_unattended_ping_summaries/bucket_start="
        locator_suffix = (
            "&" + urlencode({"site_id": self.site_id, "bucket_kind": bucket, "target_ip": target_ip, "mr_id": mr_id})
            if target_ip else ""
        )
        for row in rows:
            bucket_start = row["bucket_start"]
            base = _parse_time(bucket_start)
            if base is None or base < start or base > end:
                continue
            raw_ref = locator_prefix + bucket_start + locator_suffix if not defer else ""
            if "ping_loss" in output:
                value = row["loss_rate_percent"]
                if defer:
                    staged["ping_loss"].append(_PingPointSeed(base, _point_number(value), "min_max", bucket_start))
                else:
                    point = self._point(base, "ping_loss", value, "%", "min_max", raw_ref)
                    if with_clocks and len(bucket_start) <= 64:
                        point["archive_timestamp"] = bucket_start
                    output["ping_loss"].append(point)
            if "ping_rtt" in output:
                values = [(row["min_rtt_ms"], "min_max"), (row["avg_rtt_ms"], "first"), (row["max_rtt_ms"], "min_max")]
                bucket_end = _parse_time(row["bucket_end"]) or base
                if bucket_end <= base:
                    fallback_seconds = {"raw": 15, "1m": 60, "5m": 300, "1h": 3600}[resolution]
                    bucket_end = base + timedelta(seconds=fallback_seconds)
                for index, (value, aggregation) in enumerate(values):
                    moment = base + (bucket_end - base) * (index / 2)
                    if target_ip and moment > end:
                        continue
                    if defer:
                        staged["ping_rtt"].append(_PingPointSeed(moment, _point_number(value), aggregation, bucket_start))
                    else:
                        output["ping_rtt"].append(self._point(moment, "ping_rtt", value, "ms", aggregation, raw_ref))
        if not defer:
            return {metric: self._thin(points, budget) for metric, points in output.items()}
        for metric, seeds in staged.items():
            unit = "%" if metric == "ping_loss" else "ms"
            for seed in self._thin(seeds, budget, value_of=attrgetter("value")):
                raw_ref = locator_prefix + seed.bucket_start + locator_suffix
                point = self._point(seed.stamp, metric, seed.value, unit, seed.aggregation, raw_ref)
                if metric == "ping_loss" and with_clocks and len(seed.bucket_start) <= 64:
                    point["archive_timestamp"] = seed.bucket_start
                output[metric].append(point)
        return output

    def _state_points(
        self, connection: sqlite3.Connection, metric: str, start: datetime, end: datetime, mr_id: str, budget: int,
    ) -> list[dict[str, Any]]:
        mr_where, mr_params = self._where_mr(mr_id)
        rows = connection.execute(
            f"""
            SELECT id,received_at,mr_id,mr_online_status,raw_source_reference
            FROM ground_unattended_ac_snapshots
            WHERE site_id=? AND julianday(received_at)>=julianday(?) AND julianday(received_at)<=julianday(?)
              {mr_where}
            ORDER BY received_at,id LIMIT ?
            """,
            (self.site_id, _db_naive_time(start), _db_naive_time(end), *mr_params, budget * 4),
        ).fetchall()
        points = []
        for row in rows:
            stamp = _parse_time(str(row["received_at"] or ""))
            if stamp is None:
                continue
            state = _MR_STATES.get(str(row["mr_online_status"] or "").strip().lower(), "UNKNOWN")
            raw_ref = f"archive://index.sqlite#ground_unattended_ac_snapshots/id={row['id']}"
            points.append(self._state_point(stamp, metric, state, raw_ref))
        return self._thin(points, budget, state_aware=True)

    def _mesh_points(
        self, connection: sqlite3.Connection, start: datetime, end: datetime, mr_id: str, budget: int,
        should_cancel: Any = None,
    ) -> list[dict[str, Any]]:
        first, last = self._table_time_range(
            connection, "ground_unattended_wmesh_events", "event_time", should_cancel,
        )
        if first is None or last is None or end < first or start > last:
            return []
        mr_where, mr_params = self._where_mr(mr_id, "device_uuid")
        rows = connection.execute(
            f"""
            SELECT id,event_time,event_type,raw_file_id,raw_line_number
            FROM ground_unattended_wmesh_events
            WHERE site_id=? AND julianday(event_time)>=julianday(?) AND julianday(event_time)<=julianday(?)
              {mr_where}
            ORDER BY event_time,id LIMIT ?
            """,
            (self.site_id, start.isoformat(), end.isoformat(), *mr_params, budget * 4),
        ).fetchall()
        points = []
        for row in rows:
            stamp = _parse_time(str(row["event_time"] or ""))
            if stamp is None:
                continue
            state = _MESH_STATES.get(str(row["event_type"] or "").strip().upper(), "UNKNOWN")
            file_id, line = row["raw_file_id"], row["raw_line_number"]
            raw_ref = (
                f"archive://raw_file/{file_id}#line={line}"
                if file_id and type(line) is int and line >= 0
                else f"archive://index.sqlite#ground_unattended_wmesh_events/id={row['id']}"
            )
            points.append(self._state_point(stamp, "mesh_state", state, raw_ref))
        return self._thin(points, budget, state_aware=True)

    def _events(
        self, connection: sqlite3.Connection, start: datetime, end: datetime, mr_id: str, limit: int,
        with_clocks: bool = False,
    ) -> tuple[list[dict[str, Any]], bool]:
        events: list[dict[str, Any]] = []
        mr_where, mr_params = self._where_mr(mr_id)
        rows = connection.execute(
            f"""
            SELECT id,ts,event_type,severity,mr_id,title,message,details_json
            FROM ground_unattended_events
            WHERE site_id=? AND julianday(ts)>=julianday(?) AND julianday(ts)<=julianday(?) {mr_where}
            ORDER BY julianday(ts),id LIMIT ?
            """,
            (self.site_id, start.isoformat(), end.isoformat(), *mr_params, limit + int(with_clocks)),
        ).fetchall()
        truncated = len(rows) > limit
        if truncated:
            rows.pop()  # Evidence mode reads one sentinel, never exposes it.
        for row in rows:
            stamp = _iso(row["ts"])
            if not stamp:
                continue
            events.append({
                "event_id": f"archive-event-{row['id']}",
                "timestamp": stamp,
                **({"archive_timestamp": row["ts"]} if with_clocks and len(row["ts"]) <= 64 else {}),
                "event_type": str(row["event_type"] or "archive_event"),
                "metric_id": "mr_online" if "online" in str(row["event_type"] or "") else "mesh_state",
                "label": str(row["title"] or row["event_type"] or "历史事件"),
                "severity": str(row["severity"] or "info").lower() if str(row["severity"] or "info").lower() in {"info", "warning", "error"} else "info",
                "source_id": "ground.archive.events",
                "time_semantic": "event_time",
                "raw_ref": f"archive://index.sqlite#ground_unattended_events/id={row['id']}",
                "details": {"message": str(row["message"] or ""), **_json_details(row["details_json"])},
            })
        return events, truncated

    @staticmethod
    def _point(stamp: datetime, metric: str, value: object, unit: str, aggregation: str, raw_ref: str) -> dict[str, Any]:
        numeric = float(value) if isinstance(value, (int, float)) else None
        return {
            "timestamp": stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "metric": metric,
            "value": numeric,
            "unit": unit,
            "source_id": "ground.fleet_ping" if metric in {"ping_rtt", "ping_loss"} else "ground.archive",
            "data_quality": "gap" if numeric is None else "aggregated",
            "aggregation_type": aggregation,
            "raw_ref": raw_ref,
        }

    @classmethod
    def _state_point(cls, stamp: datetime, metric: str, state: str, raw_ref: str) -> dict[str, Any]:
        value = 1 if state == "ONLINE" else 0 if state == "OFFLINE" else None
        point = cls._point(stamp, metric, value, "状态", "latest", raw_ref)
        point["state"] = state
        # An observed value of unknown is not evidence of an acquisition gap.
        point["data_quality"] = "gap" if state == "GAP" else "aggregated"
        return point

    @staticmethod
    def _thin(
        points: list[Any], budget: int, *, state_aware: bool = False,
        value_of: Callable[[Any], Any] | None = None,
    ) -> list[Any]:
        if len(points) <= budget:
            return points
        bucket_count = max(1, budget // (6 if state_aware else 4))
        stride = max(1, (len(points) + bucket_count - 1) // bucket_count)
        result: list[Any] = []
        for offset in range(0, len(points), stride):
            bucket = points[offset:offset + stride]
            candidate_indexes = {0, len(bucket) - 1}
            if value_of is None:
                valid_indexes = [index for index, item in enumerate(bucket) if item["value"] is not None]
                if valid_indexes:
                    candidate_indexes.add(min(valid_indexes, key=lambda index: float(bucket[index]["value"])))
                    candidate_indexes.add(max(valid_indexes, key=lambda index: float(bucket[index]["value"])))
            else:
                valid_indexes = [index for index, item in enumerate(bucket) if value_of(item) is not None]
                if valid_indexes:
                    candidate_indexes.add(min(valid_indexes, key=lambda index: float(value_of(bucket[index]))))
                    candidate_indexes.add(max(valid_indexes, key=lambda index: float(value_of(bucket[index]))))
            if state_aware:
                # Keep evidence of uncertainty even when it is not at a bucket edge.
                unknown = next((i for i, point in enumerate(bucket) if point.get("state") == "UNKNOWN"), None)
                gap = next((i for i, point in enumerate(bucket) if point.get("state") == "GAP"), None)
                uncertainty = {i for i in (unknown, gap) if i is not None}
                remaining = budget - len(result)
                candidate_indexes = set(sorted(uncertainty)[:remaining]) | set(
                    sorted(candidate_indexes - uncertainty)[:max(0, remaining - len(uncertainty))]
                )
            result.extend(bucket[index] for index in sorted(candidate_indexes))
        return result[:budget]


__all__ = ["ARCHIVE_ROOT_ENV", "ARCHIVE_SOURCE_MODE", "GroundArchiveHistoryV2Error", "GroundArchiveHistoryV2Service"]
