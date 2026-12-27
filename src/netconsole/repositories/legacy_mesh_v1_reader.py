"""Read-only adapter for the numeric ``schema_version=1`` MESH database.

The old MESH database is not a compact-v3 database with a different label:
its link metrics are stored in JSON and its table projections are different.
Keeping this reader independent prevents the current parser/repair repository
from accidentally opening an old database through a write-capable path.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote
from typing import Any


class LegacyMeshReadError(RuntimeError):
    """The old MESH database cannot be safely read by this adapter."""


class LegacyMeshSchemaUnsupported(LegacyMeshReadError):
    pass


@dataclass(frozen=True)
class LegacyMeshPage:
    items: list[dict[str, Any]]
    total: int
    page: int
    page_size: int


_REQUIRED_TABLES = frozenset(
    {"schema_meta", "mesh_sessions", "mesh_links", "mesh_events", "samples"}
)
_OPTIONAL_TABLES = frozenset({"mesh_deltas", "mesh_link_aggregates"})
_MAX_PAGE_SIZE = 500
_MAX_PAGE = 10_000
_LINK_COLUMNS = (
    "id",
    "sample_id",
    "source_file_id",
    "source_file_order",
    "record_seq",
    "source_line_number",
    "radio",
    "sample_time",
    "link_state_raw",
    "link_state",
    "peer_mac_raw",
    "peer_mac_normalized",
    "peer_mac",
    "peer_ap_name",
    "peer_ap_mac",
    "peer_site",
    "peer_radio_id",
    "peer_radio",
    "peer_radio_label",
    "peer_radio_mac",
    "peer_match_rule",
    "peer_resolve_source",
    "establish_time",
    "duration_text",
    "duration_seconds",
    "expected_duration_seconds",
    "duration_deviation_seconds",
    "link_count",
    "session_id",
    "metrics_json",
    "deltas_json",
    "local_noise_dbm",
    "peer_noise_dbm",
    "local_signal_dbm",
    "peer_signal_dbm",
    "record_fingerprint",
)
_SESSION_COLUMNS = (
    "session_id",
    "radio",
    "peer_mac_normalized",
    "peer_mac_raw",
    "establish_time",
    "first_sample_time",
    "last_sample_time",
    "sample_count",
    "active_sample_count",
    "standby_sample_count",
)
_EVENT_COLUMNS = (
    "id",
    "event_type",
    "event_time",
    "radio",
    "previous_sample_time",
    "current_sample_time",
    "observed_window_ms",
    "from_peer_mac",
    "to_peer_mac",
    "details_json",
    "source_file_id",
    "source_line_number",
)


def _read_only_uri(path: Path) -> str:
    return f"file:{quote(str(path.resolve()), safe='/')}?mode=ro&immutable=1"


def _json_object(value: object) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError, json.JSONDecodeError):
        return {"_raw": str(value)}
    return parsed if isinstance(parsed, dict) else {"_value": parsed}


def _bounded_page(value: int, *, default: int = 1) -> int:
    try:
        return max(1, min(int(value), _MAX_PAGE))
    except (TypeError, ValueError):
        return default


def _bounded_page_size(value: int) -> int:
    try:
        return max(1, min(int(value), _MAX_PAGE_SIZE))
    except (TypeError, ValueError):
        return 100


class LegacyMeshV1Reader:
    """Bounded read-only access to one legacy MESH v1 derived database."""

    schema_version = "1"

    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise LegacyMeshReadError("旧 MESH 数据库不存在")
        self._validate_schema()

    def _connect(self) -> sqlite3.Connection:
        try:
            connection = sqlite3.connect(
                _read_only_uri(self.path), uri=True, timeout=5
            )
        except sqlite3.Error as exc:
            raise LegacyMeshReadError("旧 MESH 数据库无法以只读方式打开") from exc
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        return connection

    def _validate_schema(self) -> None:
        try:
            with closing(self._connect()) as connection:
                tables = {
                    str(row[0])
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                missing = sorted(_REQUIRED_TABLES - tables)
                if missing:
                    raise LegacyMeshSchemaUnsupported(
                        f"旧 MESH v1 缺少必要表: {', '.join(missing)}"
                    )
                row = connection.execute(
                    "SELECT value FROM schema_meta WHERE key = 'schema_version'"
                ).fetchone()
                if row is None or str(row[0] or "") != self.schema_version:
                    raise LegacyMeshSchemaUnsupported(
                        "数据库不是 numeric schema_version=1"
                    )
                for table, required in (
                    ("mesh_sessions", {"session_id", "first_sample_time", "last_sample_time"}),
                    ("mesh_links", {"id", "session_id", "sample_time", "metrics_json"}),
                    ("mesh_events", {"event_time", "event_type"}),
                ):
                    columns = self._table_columns(connection, table)
                    if not required <= columns:
                        raise LegacyMeshSchemaUnsupported(
                            f"旧 MESH v1 表 {table} 字段不完整"
                        )
        except LegacyMeshReadError:
            raise
        except sqlite3.Error as exc:
            raise LegacyMeshReadError("旧 MESH 数据库 Schema 无法读取") from exc

    @staticmethod
    def _table_columns(connection: sqlite3.Connection, table: str) -> set[str]:
        return {
            str(row[1])
            for row in connection.execute(f'PRAGMA table_info("{table}")')
        }

    def schema_report(self) -> dict[str, Any]:
        with closing(self._connect()) as connection:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
                )
            }
            return {
                "schema_version": self.schema_version,
                "derived_analysis_version": self._meta_value(
                    connection, "derived_analysis_version"
                ),
                "tables": {
                    table: sorted(self._table_columns(connection, table))
                    for table in sorted(tables)
                },
                "capabilities": {
                    "sessions": "mesh_sessions" in tables,
                    "links": "mesh_links" in tables,
                    "events": "mesh_events" in tables,
                    "metrics_json": "metrics_json"
                    in self._table_columns(connection, "mesh_links"),
                    "deltas_json": "deltas_json"
                    in self._table_columns(connection, "mesh_links"),
                    "aggregates": "mesh_link_aggregates" in tables,
                },
                "read_only": True,
            }

    @staticmethod
    def _meta_value(connection: sqlite3.Connection, key: str) -> str:
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key = ?", (key,)
        ).fetchone()
        return str(row[0] or "") if row is not None else ""

    def summary(self) -> dict[str, Any]:
        with closing(self._connect()) as connection:
            counts = {
                table: int(
                    connection.execute(
                        f'SELECT COUNT(*) FROM "{table}"'
                    ).fetchone()[0]
                )
                for table in (
                    "samples",
                    "mesh_sessions",
                    "mesh_links",
                    "mesh_events",
                    "mesh_deltas",
                    "mesh_link_aggregates",
                )
                if self._table_exists(connection, table)
            }
            time_range = connection.execute(
                "SELECT MIN(sample_time), MAX(sample_time) FROM mesh_links"
            ).fetchone()
            event_range = connection.execute(
                "SELECT MIN(event_time), MAX(event_time) FROM mesh_events"
            ).fetchone()
            return {
                "path": str(self.path),
                "schema_version": self.schema_version,
                "counts": counts,
                "link_time_range": {
                    "start": str(time_range[0] or "") if time_range else "",
                    "end": str(time_range[1] or "") if time_range else "",
                },
                "event_time_range": {
                    "start": str(event_range[0] or "") if event_range else "",
                    "end": str(event_range[1] or "") if event_range else "",
                },
                "read_only": True,
            }

    @staticmethod
    def _table_exists(connection: sqlite3.Connection, table: str) -> bool:
        return (
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table,),
            ).fetchone()
            is not None
        )

    def list_sessions(
        self,
        *,
        page: int = 1,
        page_size: int = 100,
        start_time: str = "",
        end_time: str = "",
        radio: int | None = None,
    ) -> LegacyMeshPage:
        page = _bounded_page(page)
        page_size = _bounded_page_size(page_size)
        where, params = self._session_predicate(start_time, end_time, radio)
        with closing(self._connect()) as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM mesh_sessions WHERE {where}", params
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"SELECT {', '.join(_SESSION_COLUMNS)} FROM mesh_sessions "
                f"WHERE {where} ORDER BY first_sample_time ASC, session_id ASC "
                "LIMIT ? OFFSET ?",
                (*params, page_size, (page - 1) * page_size),
            ).fetchall()
        return LegacyMeshPage(
            items=[self._session_row(row) for row in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    @staticmethod
    def _session_predicate(
        start_time: str, end_time: str, radio: int | None
    ) -> tuple[str, list[object]]:
        clauses = ["1 = 1"]
        params: list[object] = []
        if start_time:
            clauses.append("last_sample_time >= ?")
            params.append(start_time)
        if end_time:
            clauses.append("first_sample_time <= ?")
            params.append(end_time)
        if radio is not None:
            clauses.append("radio = ?")
            params.append(int(radio))
        return " AND ".join(clauses), params

    @staticmethod
    def _session_row(row: sqlite3.Row) -> dict[str, Any]:
        return {column: row[column] for column in _SESSION_COLUMNS if column in row.keys()}

    def query_session_links(
        self,
        session_id: str,
        *,
        page: int = 1,
        page_size: int = 100,
        start_time: str = "",
        end_time: str = "",
        should_cancel: Callable[[], bool] | None = None,
    ) -> LegacyMeshPage:
        page = _bounded_page(page)
        page_size = _bounded_page_size(page_size)
        with closing(self._connect()) as connection:
            self._install_cancel(connection, should_cancel)
            clauses = ["session_id = ?"]
            params: list[object] = [str(session_id)]
            if start_time:
                clauses.append("sample_time >= ?")
                params.append(start_time)
            if end_time:
                clauses.append("sample_time <= ?")
                params.append(end_time)
            where = " AND ".join(clauses)
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM mesh_links WHERE {where}", params
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"SELECT {', '.join(_LINK_COLUMNS)} FROM mesh_links WHERE {where} "
                "ORDER BY sample_time ASC, id ASC LIMIT ? OFFSET ?",
                (*params, page_size, (page - 1) * page_size),
            ).fetchall()
        return LegacyMeshPage(
            items=[self._link_row(row) for row in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    def query_session_events(
        self,
        session_id: str,
        *,
        page: int = 1,
        page_size: int = 100,
        start_time: str = "",
        end_time: str = "",
        should_cancel: Callable[[], bool] | None = None,
    ) -> LegacyMeshPage:
        page = _bounded_page(page)
        page_size = _bounded_page_size(page_size)
        with closing(self._connect()) as connection:
            self._install_cancel(connection, should_cancel)
            # v1 events do not carry session_id.  Their time/radio identity is
            # the stable boundary available in this schema, so constrain by
            # the selected session's first/last sample window.
            session = connection.execute(
                "SELECT radio, first_sample_time, last_sample_time "
                "FROM mesh_sessions WHERE session_id = ?",
                (str(session_id),),
            ).fetchone()
            if session is None:
                return LegacyMeshPage([], 0, page, page_size)
            clauses = [
                "event.radio = ?",
                "event.event_time >= ?",
                "event.event_time <= ?",
                "event.source_file_id IS NOT NULL",
                "EXISTS (SELECT 1 FROM mesh_links AS link "
                "WHERE link.session_id = ? "
                "AND link.source_file_id = event.source_file_id)",
            ]
            params: list[object] = [
                session[0],
                start_time or str(session[1] or ""),
                end_time or str(session[2] or "9999-12-31T23:59:59"),
                str(session_id),
            ]
            where = " AND ".join(clauses)
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM mesh_events AS event WHERE {where}", params
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"SELECT {', '.join(f'event.{column}' for column in _EVENT_COLUMNS)} "
                f"FROM mesh_events AS event WHERE {where} "
                "ORDER BY event.event_time ASC, event.id ASC LIMIT ? OFFSET ?",
                (*params, page_size, (page - 1) * page_size),
            ).fetchall()
        return LegacyMeshPage(
            items=[self._event_row(row) for row in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    def replay_session(
        self,
        session_id: str,
        *,
        chunk_size: int = 100,
        start_time: str = "",
        end_time: str = "",
        should_cancel: Callable[[], bool] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield bounded chunks; stopping and resuming the iterator is safe."""

        chunk_size = _bounded_page_size(chunk_size)
        page = 1
        while True:
            if should_cancel is not None and should_cancel():
                return
            links = self.query_session_links(
                session_id,
                page=page,
                page_size=chunk_size,
                start_time=start_time,
                end_time=end_time,
                should_cancel=should_cancel,
            )
            if not links.items:
                return
            events = self.query_session_events(
                session_id,
                page=page,
                page_size=chunk_size,
                start_time=start_time,
                end_time=end_time,
                should_cancel=should_cancel,
            )
            yield {
                "session_id": str(session_id),
                "page": page,
                "links": links.items,
                "events": events.items,
                "link_total": links.total,
                "event_total": events.total,
                "read_only": True,
            }
            if len(links.items) < chunk_size:
                return
            page += 1

    @staticmethod
    def _install_cancel(
        connection: sqlite3.Connection, should_cancel: Callable[[], bool] | None
    ) -> None:
        if should_cancel is None:
            return

        def progress() -> int:
            return 1 if should_cancel() else 0

        connection.set_progress_handler(progress, 1_000)

    @staticmethod
    def _link_row(row: sqlite3.Row) -> dict[str, Any]:
        value = {
            column: row[column]
            for column in _LINK_COLUMNS
            if column in row.keys()
        }
        value["metrics"] = _json_object(value.pop("metrics_json", ""))
        value["deltas"] = _json_object(value.pop("deltas_json", ""))
        return value

    @staticmethod
    def _event_row(row: sqlite3.Row) -> dict[str, Any]:
        value = {
            column: row[column]
            for column in _EVENT_COLUMNS
            if column in row.keys()
        }
        value["details"] = _json_object(value.pop("details_json", ""))
        return value


__all__ = [
    "LegacyMeshPage",
    "LegacyMeshReadError",
    "LegacyMeshSchemaUnsupported",
    "LegacyMeshV1Reader",
]
