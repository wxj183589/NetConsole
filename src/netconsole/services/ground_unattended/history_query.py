"""Read-only workbench over Ground's existing durable indexes.

Raw Syslog entries here are registered files, not individual datagrams. Their
record count, revision, digest and archive location remain visible in details;
the existing raw-query service owns record-level access.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from typing import Any, Iterator


HISTORY_DATA_TYPES = (
    "run", "train", "heartbeat", "quick_ping", "syslog_raw", "syslog_parsed",
    "ac_snapshot", "deep", "timeline",
)
_INTERACTIVE_READ_SLOTS = BoundedSemaphore(2)
_INTERACTIVE_READ_TIMEOUT_SECONDS = 5


class GroundHistoryQueryError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status_code = code, message, status_code


@dataclass(frozen=True)
class _Source:
    data_type: str
    table: str
    identity: str
    timestamp: str
    train: str = "''"
    mr: str = "''"
    role: str = "''"
    status: str = "''"
    summary: str = "''"
    event: str = "''"
    predicate: str = "1=1"


_SOURCES = (
    _Source("run", "runs", "s.run_id", "COALESCE(NULLIF(s.actual_started_at,''),s.created_at)", status="s.state", summary="s.run_date || ' ' || s.state"),
    _Source("train", "train_runs", "s.run_id || ':' || s.train_id", "s.updated_at", train="s.train_id", status="s.coverage_status", summary="s.train_no || ' ' || s.coverage_status"),
    _Source("heartbeat", "ping_summaries", "CAST(s.id AS TEXT)", "s.bucket_start", train="s.train_id", mr="s.mr_id", role="s.mr_position_code", status="'AGGREGATE'", summary="s.target_ip || ' ' || s.bucket_kind || ' sent=' || s.sent_count || ' lost=' || s.loss_count"),
    _Source("heartbeat", "heartbeat_states", "s.run_id || ':' || s.entity_id", "s.updated_at", train="COALESCE(json_extract(s.snapshot_json,'$.train_id'),'')", mr="s.entity_id", role="COALESCE(json_extract(s.snapshot_json,'$.role'),'')", status="s.status", summary="'MR ' || s.entity_id || ' ' || s.status", predicate="s.entity_type='MR'"),
    _Source("quick_ping", "quick_ping_runs", "s.run_id", "s.started_at", status="s.state", summary="s.run_id || ' ' || s.state"),
    _Source("syslog_raw", "raw_files", "s.file_id", "s.start_time", train="s.train_id", mr="s.device_uuid", role="s.mr_role", status="s.status", summary="s.relative_path || ' (' || s.record_count || ' records)'", predicate="s.data_type='syslog'"),
    _Source("syslog_parsed", "wmesh_events", "CAST(s.id AS TEXT)", "s.receive_time", train="s.train_id", mr="s.device_uuid", role="s.mr_role", status="s.data_quality", summary="s.event_type || ' ' || s.hostname", event="s.event_type"),
    _Source("ac_snapshot", "ac_snapshots", "CAST(s.id AS TEXT)", "s.received_at", train="s.train_id", mr="s.mr_id", role="s.mr_position_code", status="s.freshness_status", summary="s.peer_ap_name || ' ' || s.mr_online_status"),
    _Source("deep", "deep_operations", "s.operation_id", "s.started_at", train="s.train_id", mr="s.mr_id", role="s.mr_position_code", status="s.state", summary="s.session_id || ' ' || s.state"),
    _Source("timeline", "events", "CAST(s.id AS TEXT)", "s.ts", train="s.train_id", mr="s.mr_id", role="COALESCE(NULLIF(json_extract(s.details_json,'$.mr_role'),''),json_extract(s.details_json,'$.mr_position_code'),'')", status="s.severity", summary="s.title || ' ' || s.message", event="s.event_type"),
)

_SOURCE_BY_TABLE = {"ground_unattended_" + source.table: source for source in _SOURCES}
_SOURCE_TABLES = frozenset(_SOURCE_BY_TABLE)
_DETAIL_FIELDS = ("run_id", "train_id", "mr_id", "mr_role", "status", "summary", "event_type")

_CURSOR_FILTER_KEYS = (
    "data_type", "run_id", "train_id", "mr_id", "mr_role", "event_type",
    "start_at", "end_at", "sort_order",
)


def _group_rows_by_source(rows: list[sqlite3.Row]) -> dict[str, list[sqlite3.Row]]:
    grouped: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        source_table = str(row["source_table"])
        if source_table not in _SOURCE_TABLES:
            raise GroundHistoryQueryError("GROUND_HISTORY_SOURCE_INVALID", "历史来源表无效", status_code=500)
        grouped.setdefault(source_table, []).append(row)
    return grouped


class GroundHistoryQueryService:
    def __init__(self, db_path: Path, *, site_id: str) -> None:
        # Construction must work inside Export Process without creating a DB,
        # a directory, a schema or another collection runtime.
        self.db_path = Path(db_path)
        self.site_id = str(site_id)

    @contextmanager
    def _read_snapshot(self) -> Iterator[sqlite3.Connection | None]:
        if not self.db_path.is_file():
            yield None
            return
        connection = sqlite3.connect(self.db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            yield connection
        except sqlite3.DatabaseError as exc:
            raise GroundHistoryQueryError("GROUND_HISTORY_INDEX_UNREADABLE", "历史索引无法读取", status_code=503) from exc
        finally:
            connection.rollback()
            connection.close()

    @contextmanager
    def _interactive_snapshot(self) -> Iterator[sqlite3.Connection | None]:
        if not _INTERACTIVE_READ_SLOTS.acquire(blocking=False):
            raise GroundHistoryQueryError(
                "GROUND_HISTORY_BUSY", "历史查询繁忙，请稍后重试", status_code=503,
            )
        try:
            deadline = monotonic() + _INTERACTIVE_READ_TIMEOUT_SECONDS
            with self._read_snapshot() as connection:
                if connection is not None:
                    connection.execute("PRAGMA busy_timeout=1000")
                    connection.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
                try:
                    yield connection
                except sqlite3.OperationalError as exc:
                    if exc.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:
                        raise GroundHistoryQueryError(
                            "GROUND_HISTORY_TIMEOUT", "历史查询超时，请缩小查询范围", status_code=503,
                        ) from exc
                    raise
                finally:
                    if connection is not None:
                        connection.set_progress_handler(None, 0)
        finally:
            _INTERACTIVE_READ_SLOTS.release()

    @staticmethod
    def _validate(filters: dict[str, Any]) -> dict[str, Any]:
        if filters["data_type"] and filters["data_type"] not in HISTORY_DATA_TYPES:
            raise GroundHistoryQueryError("GROUND_HISTORY_TYPE_INVALID", "历史数据类型无效")
        if filters["mr_role"] and filters["mr_role"] not in {"CT", "CW"}:
            raise GroundHistoryQueryError("GROUND_HISTORY_ROLE_INVALID", "MR 角色必须为 CT 或 CW")
        if filters["sort_order"] not in {"asc", "desc"}:
            raise GroundHistoryQueryError("GROUND_HISTORY_SORT_INVALID", "历史排序必须为 asc 或 desc")
        times = []
        sql_filters = filters.copy()
        for name in ("start_at", "end_at"):
            value = filters[name]
            if not value:
                times.append(None)
                continue
            try:
                stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    raise ValueError("timezone required")
                utc_stamp = stamp.astimezone(UTC)
                times.append(utc_stamp)
                # SQLite does not accept every ISO spelling accepted by Python.
                # Keep the original inputs for cursor binding, not SQL bounds.
                sql_filters[name] = utc_stamp.isoformat()
            except (ValueError, TypeError, OverflowError) as exc:
                raise GroundHistoryQueryError("GROUND_HISTORY_TIME_INVALID", "历史时间范围必须包含时区") from exc
        if all(times) and times[0] > times[1]:
            raise GroundHistoryQueryError("GROUND_HISTORY_TIME_RANGE_INVALID", "历史开始时间不能晚于结束时间")
        return sql_filters

    @staticmethod
    def validate_filters(
        *, data_type: str = "", run_id: str = "", train_id: str = "", mr_id: str = "",
        mr_role: str = "", event_type: str = "", start_at: str = "", end_at: str = "",
        sort_order: str = "desc",
    ) -> None:
        """Validate export submission without opening/counting the index."""
        GroundHistoryQueryService._validate(dict(locals()))

    @staticmethod
    def _detail_expressions(source: _Source) -> tuple[str, ...]:
        return ("s.run_id", source.train, source.mr, source.role, source.status, source.summary, source.event)

    def _plan(
        self, conn: sqlite3.Connection, filters: dict[str, Any], *, keys_only: bool = False,
    ) -> tuple[list[tuple[str, list[Any]]], list[tuple[str, list[Any]]], dict[str, str]]:
        tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        sources = {name: "UNAVAILABLE" for name in HISTORY_DATA_TYPES}
        queries: list[tuple[str, list[Any]]] = []
        counts: list[tuple[str, list[Any]]] = []
        for source in _SOURCES:
            table = "ground_unattended_" + source.table
            if table not in tables:
                continue
            sources[source.data_type] = "AVAILABLE"
            if filters["data_type"] and source.data_type != filters["data_type"]:
                continue
            where = ["s.site_id=?", source.predicate]
            values: list[Any] = [self.site_id]
            if filters["run_id"]:
                where.append("s.run_id=?")
                values.append(filters["run_id"])
            for name, operator in (("start_at", ">="), ("end_at", "<=")):
                if filters[name]:
                    where.append(f"julianday({source.timestamp}){operator}julianday(?)")
                    values.append(filters[name])
            if filters["event_type"]:
                where.append(f"{source.event}=?")
                values.append(filters["event_type"])
            self._identity_filter(source, filters, where, values)
            base = f"FROM {table} s WHERE " + " AND ".join(where)
            counts.append(("SELECT COUNT(*) " + base, values))
            projection = (
                f"SELECT s.rowid AS source_rowid, '{table}' AS source_table, "
                f"'{source.data_type}' AS data_type, {source.identity} AS source_identity, "
                f"{source.timestamp} AS ts"
            )
            if not keys_only:
                projection += ", " + ", ".join(
                    f"{expr} AS {name}"
                    for name, expr in zip(_DETAIL_FIELDS, self._detail_expressions(source), strict=True)
                )
            queries.append((f"{projection} {base}", values))
        return queries, counts, sources

    @staticmethod
    def _page_sort_key(row: sqlite3.Row, sort_order: str) -> tuple[Any, ...]:
        null_rank = 1 if sort_order == "desc" else 0
        non_null_rank = 0 if sort_order == "desc" else 1
        is_null = bool(row["cursor_ts_is_null"])
        timestamp = float(row["cursor_julian_day"] or 0.0)
        return (
            null_rank if is_null else non_null_rank,
            -timestamp if sort_order == "desc" else timestamp,
            str(row["data_type"]),
            str(row["source_table"]),
            str(row["source_identity"]),
            int(row["source_rowid"]),
        )

    @staticmethod
    def _identity_filter(source: _Source, filters: dict[str, Any], where: list[str], params: list[Any]) -> None:
        if source.data_type == "quick_ping":
            fields = [("train_id", "train_id"), ("mr_id", "mr_id"), ("mr_role", "mr_role")]
            clauses = []
            for name, key in fields:
                if filters[name]:
                    clauses.append(f"json_extract(target.value,'$.{key}')=?")
                    params.append(filters[name])
            if clauses:
                where.append("EXISTS (SELECT 1 FROM json_each(s.targets_json) target WHERE " + " AND ".join(clauses) + ")")
            return
        if source.data_type in {"run", "train"}:
            clauses = []
            if filters["train_id"]:
                clauses.append("t.train_id=?")
                params.append(filters["train_id"])
            endpoints = []
            for name, expression in (
                ("mr_id", "COALESCE(json_extract(e.value,'$.mr_id'),json_extract(e.value,'$.device_uuid'),'')"),
                ("mr_role", "COALESCE(json_extract(e.value,'$.endpoint'),json_extract(e.value,'$.mr_role'),json_extract(e.value,'$.mr_position_code'),'')"),
            ):
                if filters[name]:
                    endpoints.append(expression + "=?")
                    params.append(filters[name])
            if endpoints:
                clauses.append("EXISTS (SELECT 1 FROM json_each(t.endpoints_json) e WHERE " + " AND ".join(endpoints) + ")")
            if clauses:
                identity = "t.site_id=s.site_id AND t.run_id=s.run_id"
                if source.data_type == "train":
                    identity += " AND t.train_id=s.train_id"
                where.append("EXISTS (SELECT 1 FROM ground_unattended_train_runs t WHERE " + identity + " AND " + " AND ".join(clauses) + ")")
            return
        for name, expression in (("train_id", source.train), ("mr_id", source.mr), ("mr_role", source.role)):
            if filters[name]:
                where.append(expression + "=?")
                params.append(filters[name])

    def _item(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        # Table names originate exclusively from the source whitelist above.
        raw = conn.execute(
            f"SELECT * FROM {row['source_table']} WHERE rowid=? AND site_id=?",
            (row["source_rowid"], self.site_id),
        ).fetchone()
        return self._project_item(row, raw)

    def _items(
        self, conn: sqlite3.Connection, rows: list[sqlite3.Row], *, keys_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Load page details per source table instead of once per result row."""
        raw_by_source: dict[str, dict[int, dict[str, Any]]] = {}
        projected_by_source: dict[str, dict[int, dict[str, Any]]] = {}
        for source_table, source_rows in _group_rows_by_source(rows).items():
            row_ids = sorted({int(row["source_rowid"]) for row in source_rows})
            if not row_ids:
                continue
            placeholders = ", ".join("?" for _ in row_ids)
            fields = ", ".join(
                f"{expr} AS _history_{name}"
                for name, expr in zip(_DETAIL_FIELDS, self._detail_expressions(_SOURCE_BY_TABLE[source_table]), strict=True)
            ) + ", " if keys_only else ""
            raw_rows = conn.execute(
                f"SELECT {fields}s.rowid AS _source_rowid, s.* FROM {source_table} s NOT INDEXED "
                f"WHERE s.site_id=? AND s.rowid IN ({placeholders})",
                (self.site_id, *row_ids),
            )
            raw_by_source[source_table] = raw_map = {}
            projected_by_source[source_table] = projected_map = {}
            for raw in raw_rows:
                values = dict(raw)
                row_id = int(values["_source_rowid"])
                if keys_only:
                    projected_map[row_id] = {name: values.pop(f"_history_{name}") for name in _DETAIL_FIELDS}
                raw_map[row_id] = values
        items = []
        for row in rows:
            table = str(row["source_table"])
            row_id = int(row["source_rowid"])
            values = dict(row)
            if keys_only:
                values.update(projected_by_source[table][row_id])
            items.append(self._project_item(values, raw_by_source[table].get(row_id)))
        return items

    def _project_item(
        self, row: sqlite3.Row | dict[str, Any], raw: sqlite3.Row | dict[str, Any] | None,
    ) -> dict[str, Any]:
        details: dict[str, Any] = {}
        for key, value in dict(raw or {}).items():
            if key.endswith("_json"):
                try:
                    details[key[:-5]] = json.loads(value)
                except (ValueError, TypeError):
                    details[key[:-5]] = value
            else:
                details[key] = value
        event_at = str(row["ts"] or "")
        event_details = details.get("details") if isinstance(details.get("details"), dict) else {}

        def detail_value(*keys: str) -> Any:
            for key in keys:
                if details.get(key) not in (None, ""):
                    return details[key]
                if event_details.get(key) not in (None, ""):
                    return event_details[key]
            return ""

        received_at = str(
            detail_value("received_at", "receive_time", "received_utc")
        )
        device_time = str(detail_value("device_time", "device_time_with_offset"))
        raw_file_id = str(detail_value("raw_file_id", "file_id"))
        raw_line_number = detail_value("raw_line_number", "line_number")
        raw_ref = (
            f"{raw_file_id}#line={raw_line_number}"
            if raw_file_id and raw_line_number is not None
            else raw_file_id
        )
        return {
            "record_id": f"{row['source_table']}:{row['source_identity']}",
            **{key: str(row[key] or "") for key in ("data_type", "ts", "run_id", "train_id", "mr_id", "mr_role", "status", "summary", "event_type")},
            "event_at": event_at,
            "time_semantic": "receive_time" if received_at and received_at != event_at else "event_time",
            "device_time": device_time,
            "received_at": received_at,
            "raw_ref": raw_ref,
            "details": details,
        }

    @staticmethod
    def _order_clause(sort_order: str) -> str:
        """Keep the legacy global order and add a deterministic final tie-breaker."""
        direction = sort_order.upper()
        # SQLite sorts NULL first in ASC and last in DESC, matching legacy
        # playback for unknown timestamps without a redundant sort expression.
        return (
            f"julianday(ts) {direction}, data_type ASC, source_table ASC, "
            "source_identity ASC, source_rowid ASC"
        )

    @staticmethod
    def _cursor_error() -> GroundHistoryQueryError:
        return GroundHistoryQueryError(
            "GROUND_HISTORY_CURSOR_INVALID",
            "历史游标无效或与当前筛选条件不匹配",
        )

    def _encode_cursor(
        self, *, filters: dict[str, Any], page_size: int, row: sqlite3.Row,
    ) -> str:
        payload = {
            "v": 2,
            "site_id": self.site_id,
            "filters": {key: filters[key] for key in _CURSOR_FILTER_KEYS},
            "page_size": page_size,
            "anchor": {
                "ts": row["ts"],
                "ts_is_null": bool(row["cursor_ts_is_null"]),
                "data_type": row["data_type"],
                "source_table": row["source_table"],
                "source_identity": row["source_identity"],
                "source_rowid": int(row["source_rowid"]),
            },
        }
        raw = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True,
        ).encode("utf-8")
        encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        digest = hashlib.sha256(raw).hexdigest()[:16]
        return f"v2.{encoded}.{digest}"

    def _decode_cursor(
        self, cursor: str, *, filters: dict[str, Any], page_size: int,
    ) -> dict[str, Any]:
        try:
            version, encoded, digest = cursor.split(".", 2)
            if version != "v2" or not encoded or len(cursor) > 4096:
                raise ValueError
            raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
            if hashlib.sha256(raw).hexdigest()[:16] != digest:
                raise ValueError
            payload = json.loads(raw)
            expected_filters = {key: filters[key] for key in _CURSOR_FILTER_KEYS}
            if (
                not isinstance(payload, dict)
                or payload.get("v") != 2
                or payload.get("site_id") != self.site_id
                or payload.get("page_size") != page_size
                or payload.get("filters") != expected_filters
            ):
                raise ValueError
            anchor = payload.get("anchor")
            if (
                not isinstance(anchor, dict)
                or not {"ts", "ts_is_null", "data_type", "source_table", "source_identity", "source_rowid"}.issubset(anchor)
                or not isinstance(anchor["ts_is_null"], bool)
                or int(anchor["source_rowid"]) <= 0
            ):
                raise ValueError
            return anchor
        except (ValueError, TypeError, KeyError, json.JSONDecodeError, UnicodeDecodeError):
            raise self._cursor_error()

    @staticmethod
    def _cursor_predicate(
        *, sort_order: str, anchor: dict[str, Any],
    ) -> tuple[str, list[Any]]:
        """Build the lexicographic continuation predicate for the mixed order."""
        anchor_is_null = anchor["ts_is_null"]
        null_rank = 1 if sort_order == "desc" else 0
        non_null_rank = 0 if sort_order == "desc" else 1
        anchor_rank = null_rank if anchor_is_null else non_null_rank
        rank_expr = "CASE WHEN julianday(ts) IS NULL THEN ? ELSE ? END"
        rank_params = [null_rank, non_null_rank]
        timestamp_after = "<" if sort_order == "desc" else ">"
        tie = [
            ("data_type", anchor["data_type"]),
            ("source_table", anchor["source_table"]),
            ("source_identity", anchor["source_identity"]),
            ("source_rowid", anchor["source_rowid"]),
        ]
        tie_parts: list[str] = []
        tie_params: list[Any] = []
        for index, (column, value) in enumerate(tie):
            prefix = " AND ".join(f"{name}=?" for name, _ in tie[:index])
            tie_parts.append(f"({prefix + ' AND ' if prefix else ''}{column} > ?)")
            tie_params.extend(item for _name, item in tie[:index])
            tie_params.append(value)
        tie_sql = " OR ".join(tie_parts)
        if anchor_is_null:
            predicate = f"({rank_expr} > ? AND 1=1) OR ({rank_expr} = ? AND ({tie_sql}))"
            params = [*rank_params, anchor_rank, *rank_params, anchor_rank, *tie_params]
            return predicate, params
        predicate = (
            f"({rank_expr} > ? AND julianday(ts) IS NULL) OR "
            f"({rank_expr} = ? AND (julianday(ts) {timestamp_after} julianday(?) OR "
            f"(julianday(ts)=julianday(?) AND ({tie_sql}))))"
        )
        params = [
            *rank_params, anchor_rank, *rank_params, anchor_rank,
            anchor["ts"], anchor["ts"], *tie_params,
        ]
        return predicate, params

    @staticmethod
    def _sql_literal(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    def _indexed_source_page(
        self,
        conn: sqlite3.Connection,
        queries: list[tuple[str, list[Any]]],
        *,
        sort_order: str,
        page_size: int,
        cursor: str,
        anchor: dict[str, Any] | None,
    ) -> list[sqlite3.Row]:
        candidate_rows: list[sqlite3.Row] = []
        predicate, cursor_params = (
            self._cursor_predicate(sort_order=sort_order, anchor=anchor)
            if cursor and anchor is not None else ("", [])
        )
        for source_sql, source_params in queries:
            source_table = next(
                table for table in _SOURCE_BY_TABLE
                if f"'{table}' AS source_table" in source_sql
            )
            source = _SOURCE_BY_TABLE[source_table]
            index_name = f"idx_ground_history_{source.table}_time_desc"
            indexed_sql = source_sql.replace(
                f"FROM {source_table} s",
                f"FROM {source_table} s INDEXED BY {index_name}",
                1,
            )
            if indexed_sql == source_sql:
                raise GroundHistoryQueryError(
                    "GROUND_HISTORY_SOURCE_INVALID", "历史来源查询无效", status_code=500,
                )
            query_params = list(source_params)
            if cursor:
                source_predicate = predicate.replace(
                    "julianday(ts)", f"julianday({source.timestamp})",
                )
                source_predicate = source_predicate.replace(
                    "data_type", self._sql_literal(source.data_type),
                ).replace(
                    "source_table", self._sql_literal(source_table),
                ).replace(
                    "source_identity", source.identity,
                ).replace(
                    "source_rowid", "s.rowid",
                )
                indexed_sql += " AND (" + source_predicate + ")"
                query_params.extend(cursor_params)
            indexed_sql += (
                f" ORDER BY julianday({source.timestamp}) {sort_order.upper()}, "
                f"{source.identity} ASC, s.rowid ASC LIMIT ?"
            )
            query_params.append(page_size + 1)
            candidate_rows.extend(conn.execute(
                "SELECT *, julianday(ts) IS NULL AS cursor_ts_is_null, "
                "julianday(ts) AS cursor_julian_day FROM (" + indexed_sql + ")",
                query_params,
            ).fetchall())
        candidate_rows.sort(key=lambda row: self._page_sort_key(row, sort_order))
        return candidate_rows[:page_size + 1]

    def query(
        self, *, data_type: str = "", run_id: str = "", train_id: str = "", mr_id: str = "",
        mr_role: str = "", event_type: str = "", start_at: str = "", end_at: str = "",
        sort_order: str = "desc",
        page: int = 1, page_size: int = 100, cursor: str = "", include_total: bool = True,
    ) -> dict[str, Any]:
        filters = {name: value for name, value in locals().items() if name not in {"self", "page", "page_size", "cursor", "include_total"}}
        sql_filters = self._validate(filters)
        page, page_size = max(1, int(page)), max(1, min(500, int(page_size)))
        anchor = self._decode_cursor(cursor, filters=filters, page_size=page_size) if cursor else None
        result: dict[str, Any] = {"items": [], "total": 0, "page": page, "page_size": page_size, "sources": {name: "UNAVAILABLE" for name in HISTORY_DATA_TYPES}, "has_more": False, "next_cursor": ""}
        result["total_exact"] = include_total
        with self._interactive_snapshot() as conn:
            if conn is None:
                return result
            queries, counts, result["sources"] = self._plan(conn, sql_filters, keys_only=True)
            if include_total and counts:
                count_parts = [
                    query.replace("SELECT COUNT(*)", "SELECT COUNT(*) AS item_count", 1)
                    for query, _values in counts
                ]
                count_params = tuple(
                    value for _query, values in counts for value in values
                )
                result["total"] = int(conn.execute(
                    "SELECT COALESCE(SUM(item_count), 0) FROM ("
                    + " UNION ALL ".join(count_parts)
                    + ")",
                    count_params,
                ).fetchone()[0])
            indexed_sources_ready = False
            if queries and not run_id and (cursor or page == 1):
                indexed_sources_ready = True
                history_indexes = {
                    str(row[0])
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='index'"
                    )
                }
                for source_sql, _source_params in queries:
                    source_table = next(
                        table for table in _SOURCE_BY_TABLE
                        if f"'{table}' AS source_table" in source_sql
                    )
                    source = _SOURCE_BY_TABLE[source_table]
                    if f"idx_ground_history_{source.table}_time_desc" not in history_indexes:
                        indexed_sources_ready = False
                        break
            if indexed_sources_ready:
                candidate_rows = self._indexed_source_page(
                    conn,
                    queries,
                    sort_order=sort_order,
                    page_size=page_size,
                    cursor=cursor,
                    anchor=anchor,
                )
                has_more = len(candidate_rows) > page_size
                rows = candidate_rows[:page_size]
                result["has_more"] = has_more
                result["items"] = self._items(conn, rows, keys_only=True)
                if rows and has_more:
                    result["next_cursor"] = self._encode_cursor(
                        filters=filters, page_size=page_size, row=rows[-1],
                    )
            elif queries and run_id and len(queries) > 1 and (cursor or page == 1):
                candidate_rows = []
                predicate, cursor_params = (
                    self._cursor_predicate(sort_order=sort_order, anchor=anchor)
                    if cursor and anchor is not None else ("", [])
                )
                for source_sql, source_params in queries:
                    query_sql = (
                        "SELECT *, julianday(ts) IS NULL AS cursor_ts_is_null, "
                        "julianday(ts) AS cursor_julian_day FROM (" + source_sql + ")"
                    )
                    query_params = list(source_params)
                    if cursor:
                        query_sql += " WHERE " + predicate
                        query_params.extend(cursor_params)
                    query_sql += " ORDER BY " + self._order_clause(sort_order) + " LIMIT ?"
                    candidate_rows.extend(conn.execute(
                        query_sql,
                        (*query_params, page_size + 1),
                    ).fetchall())
                candidate_rows.sort(key=lambda row: self._page_sort_key(row, sort_order))
                has_more = len(candidate_rows) > page_size
                rows = candidate_rows[:page_size]
                result["has_more"] = has_more
                result["items"] = self._items(conn, rows, keys_only=True)
                if rows and has_more:
                    result["next_cursor"] = self._encode_cursor(
                        filters=filters, page_size=page_size, row=rows[-1],
                    )
            elif queries:
                sql = " UNION ALL ".join(query for query, _values in queries)
                query_params = [value for _query, values in queries for value in values]
                query_sql = "SELECT *, julianday(ts) IS NULL AS cursor_ts_is_null FROM (" + sql + ")"
                if cursor:
                    assert anchor is not None
                    predicate, cursor_params = self._cursor_predicate(
                        sort_order=sort_order, anchor=anchor,
                    )
                    query_sql += " WHERE " + predicate
                    query_params.extend(cursor_params)
                query_sql += " ORDER BY " + self._order_clause(sort_order) + " LIMIT ?"
                query_params.append(page_size + 1)
                if not cursor and page > 1:
                    query_sql += " OFFSET ?"
                    query_params.append((page - 1) * page_size)
                rows = conn.execute(query_sql, query_params).fetchall()
                has_more = len(rows) > page_size
                rows = rows[:page_size]
                result["has_more"] = has_more
                result["items"] = self._items(conn, rows, keys_only=True)
                if rows and has_more:
                    result["next_cursor"] = self._encode_cursor(
                        filters=filters, page_size=page_size, row=rows[-1],
                    )
        return result

    def iter_export_rows(
        self, *, data_type: str = "", run_id: str = "", train_id: str = "", mr_id: str = "",
        mr_role: str = "", event_type: str = "", start_at: str = "", end_at: str = "",
        sort_order: str = "desc",
    ) -> Iterator[dict[str, Any]]:
        """Export every matching indexed row in one read snapshot, without page caps."""
        filters = {name: value for name, value in locals().items() if name != "self"}
        sql_filters = self._validate(filters)
        with self._read_snapshot() as conn:
            if conn is None:
                return
            queries, _counts, _sources = self._plan(conn, sql_filters)
            if not queries:
                return
            sql = " UNION ALL ".join(query for query, _values in queries)
            params = [value for _query, values in queries for value in values]
            cursor = conn.execute(
                "SELECT * FROM (" + sql + ") ORDER BY " + self._order_clause(sort_order),
                params,
            )
            while rows := cursor.fetchmany(500):
                yield from self._items(conn, rows)
