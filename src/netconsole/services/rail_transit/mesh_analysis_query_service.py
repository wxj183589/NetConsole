from __future__ import annotations

import hashlib
import gzip
import json
import logging
import math
import re
import sqlite3
import heapq
from itertools import islice
from time import perf_counter
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from threading import RLock
from pathlib import Path
from typing import Any, Callable, Mapping
from uuid import UUID, uuid4

from netconsole.core.paths import PathResolver
from netconsole.services.site_manager import SiteManager
from netconsole.models.api.mesh_analysis import (
    MeshAnalysisSessionDTO,
    MeshAnalysisSessionDetailDTO,
    MeshAnalysisSessionPageDTO,
    MeshApCoverageAuditDTO,
    MeshAnalysisParamsDTO,
    MeshAnalysisSummaryDTO,
    MeshAnalysisWarningDTO,
    MeshParseIssueDTO,
    MeshParseIssuePageDTO,
    MeshParseIssueSummaryDTO,
    MeshParseIssueSummaryGroupDTO,
    MeshActiveBuildOrderDTO,
    MeshActiveBuildOrderPageDTO,
    MeshAnomalyDTO,
    MeshAnomalyPageDTO,
    MeshApStatisticsDTO,
    MeshApStatisticsPageDTO,
    MeshChannelBusyDTO,
    MeshChannelBusyPageDTO,
    MeshChartBackupLinkDTO,
    MeshChartEventDTO,
    MeshChartLocationSegmentDTO,
    MeshChartPointDTO,
    MeshChartResponseBudgetDTO,
    MeshCounterDeltaPageDTO,
    MeshCounterDeltaPointDTO,
    MeshDataSourceDTO,
    MeshLinkDetailDTO,
    MeshLinkPageDTO,
    MeshMaintenanceStateDTO,
    MeshProfileDTO,
    MeshLinkTimelineDTO,
    MeshPathChartDTO,
    MeshPathChartSummaryDTO,
    MeshRawTailDTO,
    MeshRatePageDTO,
    MeshRatePointDTO,
    MeshReportArtifactDTO,
    MeshRssiDTO,
    MeshRssiLineDTO,
    MeshRssiPointDTO,
    MeshRssiStatisticsDTO,
    MeshRssiZeroRunDTO,
    MeshSwitchEventDTO,
    MeshSwitchEventPageDTO,
    MeshTracksideSignalChartDTO,
    MeshTracksideSignalPointDTO,
    MeshTracksideSignalRangeDTO,
    MeshTracksideSignalSeriesDTO,
    MeshTimelineDTO,
    MeshSqlQueryRangeDTO,
)
from netconsole.models.mesh_analysis_params import mesh_analysis_params_from_json, mesh_analysis_params_to_json
from netconsole.models.mesh_log_models import LINK_STATE_ACTIVE, LINK_STATE_STANDBY
from netconsole.repositories.mesh_mr_repository import (
    DERIVED_ANALYSIS_KEY,
    DERIVED_ANALYSIS_VERSION,
    PARSER_VERSION,
    SCHEMA_VERSION,
    MeshMrRepository,
    MeshChartQueryCancelled,
    MeshSchemaRebuildRequired,
    cancel_mesh_sql_read,
)
from netconsole.services.mesh_analysis_params_service import load_site_mesh_analysis_params
from netconsole.services.mesh_chart_payload import (
    MeshChartSelectionLimitError,
    build_chart_payload,
    prioritized_render_indices,
)
from netconsole.services.mesh_rssi_zero_runs import analyze_rssi_zero_runs
from netconsole.services.rail_transit.base_data_query_service import RailTransitBaseDataQueryService
from netconsole.services.rail_transit.mesh_ap_location_service import (
    MeshApLocation,
    MeshApLocationService,
    MeshApLocationSnapshot,
)
from netconsole.services.mesh_source_locator import MeshSourceLocator
from netconsole.services.mesh_monitor_sampling import METRIC_FIELDS, monitor_identity, select_monitor_rows
from netconsole.parsers.mesh_log_parser import MeshLogParser


_SESSION_ID_RE = re.compile(r"^(?P<mr_id>[0-9a-fA-F-]{8,64}):(?P<source_id>[1-9][0-9]*)$")
_MR_IDENTITY_RE = re.compile(r"^(?P<train>.+?)[-_ ]*MR[-_ ]*(?P<role>CT|TC|CW)$", re.IGNORECASE)
_ALLOWED_OUTPUT_SUFFIXES = {".xlsx", ".zip", ".csv", ".json", ".md"}
_MAX_PAGE_SIZE = 1_000
_MAX_CHART_RENDER_POINTS = 20_000
_MAX_TRACKSIDE_LINK_POINTS = 50_000
_MAX_CHART_SOURCE_ROWS = 50_000
_MAX_CHART_EVENTS = 256
_MAX_CHART_LOCATION_SEGMENTS = 256
_MAX_TRACKSIDE_SERIES = 512
_TARGET_CHART_PAYLOAD_BYTES = 4 * 1024 * 1024
_MAX_CHART_PAYLOAD_BYTES = 16 * 1024 * 1024
_RAW_SAMPLE_VERSION = "mesh-raw-v1"
_DERIVED_METRIC_VERSION = "mesh-derived-v1"
LOGGER = logging.getLogger(__name__)
_ZERO_READ_LOCK = RLock()
# A request can abort a cache miss without adding its callback to the file cache key.
_ZERO_SCAN_CANCEL: ContextVar[Callable[[], bool] | None] = ContextVar(
    "mesh_zero_scan_cancel", default=None
)


@lru_cache(maxsize=4)
def _zero_window(path: str, modified: int, size: int, start: str, end: str, radio: int | None):
    # The file identity invalidates cached observations without touching archived logs.
    should_cancel = _ZERO_SCAN_CANCEL.get()

    def check_cancel() -> None:
        if should_cancel is not None and should_cancel():
            raise MeshChartQueryCancelled

    rows = []
    for record in MeshLogParser().iter_zero_observations(
        Path(path), check_cancel=check_cancel if should_cancel is not None else None
    ):
        stamp = record.sample_time.isoformat(sep=" ", timespec="milliseconds")
        if (start and stamp < start) or (end and stamp > end) or (radio is not None and record.radio != radio):
            continue
        rows.append(record)
        if len(rows) > 20000:
            raise MeshAnalysisQueryError("零链路观测过多，请缩小时间范围")
    return tuple(rows)
_DETAIL_CAPABILITY_TABLES = {
    "links": frozenset({"mesh_links"}),
    "timeline": frozenset({"active_segments"}),
    "switches": frozenset({"switch_events"}),
    "diagnosis": frozenset({"diagnosis_events"}),
    "parse_issues": frozenset({"parse_issues"}),
    "active_points": frozenset({"active_points"}),
}


class MeshAnalysisQueryError(RuntimeError):
    pass


class MeshAnalysisTimeRangeError(ValueError):
    pass


class MeshAnalysisPayloadLimitError(ValueError):
    pass


@dataclass(frozen=True)
class _SessionContext:
    site_id: str
    session_id: str
    mr_id: str
    mr_name: str
    safe_folder_name: str
    linked_device_id: int | None
    source_id: int
    detail_source_id: int
    source: dict[str, Any]
    mr_root: Path
    index_db: Path
    detail_db: Path | None
    raw_path: Path | None
    relocated_detail: bool = False
    linked_device_uuid: str = ""


@dataclass(frozen=True)
class _ArtifactCandidate:
    dto: MeshReportArtifactDTO
    path: Path
    manifest_path: Path | None = None


@dataclass(frozen=True)
class _BoundReportArtifact:
    artifact_id: str
    artifact_type: str
    display_name: str
    path: Path
    manifest_path: Path
    completed: bool


class MeshAnalysisQueryService:
    """只读展示既有 Mesh 分析结果；不初始化 schema，也不触发解析或报告。"""

    def __init__(
        self,
        paths: PathResolver,
        *,
        base_query: RailTransitBaseDataQueryService | None = None,
        schedule_catalog_index: bool = True,
    ) -> None:
        self.paths = paths
        self.base_query = base_query or RailTransitBaseDataQueryService(paths)
        self.location_service = MeshApLocationService(self.base_query)
        self.schedule_catalog_index = schedule_catalog_index

    def current_site_id(self) -> str:
        try:
            return str(SiteManager(self.paths).get_current_site() or "demo")
        except (OSError, ValueError, KeyError):
            return "demo"

    def audit_ap_coverage(self, site_id: str, session_ids: list[str]) -> MeshApCoverageAuditDTO:
        from netconsole.services.rail_transit.mesh_ap_coverage_audit_service import (
            MeshApCoverageAuditService,
        )

        return MeshApCoverageAuditService(self, self.base_query).audit(site_id, session_ids)

    def list_profiles(self, site_id: str) -> list[MeshProfileDTO]:
        catalog = self.paths.mesh_catalog_path(site_id)
        if not catalog.is_file():
            return []
        with closing(self._connect_readonly(catalog)) as conn:
            columns = self._table_columns(conn, "mr_profiles")
            rows = conn.execute("SELECT * FROM mr_profiles ORDER BY display_name COLLATE NOCASE").fetchall()
        return [
            MeshProfileDTO(
                mr_id=str(row["mr_id"]),
                display_name=str(row["display_name"]),
                safe_folder_name=str(row["safe_folder_name"]),
                linked_device_id=row["linked_device_id"],
                linked_device_uuid=str(row["linked_device_uuid"] or "") if "linked_device_uuid" in columns else None,
                source_file_count=int(row["source_file_count"] or 0),
                sample_count=int(row["sample_count"] or 0),
                link_record_count=int(row["link_record_count"] or 0),
                session_count=int(row["session_count"] or 0),
                event_count=int(row["event_count"] or 0),
                notes=str(row["notes"] or ""),
            )
            for row in rows
        ]

    def get_summary(self, site_id: str) -> MeshAnalysisSummaryDTO:
        catalog = self.paths.mesh_catalog_path(site_id)
        if not catalog.is_file():
            return MeshAnalysisSummaryDTO(site_id=site_id)
        self._schedule_catalog_backfill(site_id)
        try:
            with closing(self._connect_readonly(catalog)) as conn:
                if not self._table_exists(conn, "mesh_session_index"):
                    return MeshAnalysisSummaryDTO(site_id=site_id)
                state = self._catalog_index_state(conn)
                valid_session_ids = self._valid_catalog_session_ids(conn, site_id)
                storage_clause = ""
                if valid_session_ids is not None:
                    conn.create_function(
                        "mesh_storage_available",
                        1,
                        lambda value: int(str(value or "") in valid_session_ids),
                        deterministic=True,
                    )
                    storage_clause = "WHERE mesh_storage_available(session_id) = 1"
                row = conn.execute(
                    f"""
                    SELECT COUNT(*) AS session_count,
                           COUNT(DISTINCT NULLIF(train_name, '')) AS train_count,
                           COUNT(DISTINCT mr_id) AS mr_count,
                           CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(link_record_count) END
                               AS link_record_count,
                           CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(active_link_count) END
                               AS active_link_count,
                           CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(standby_link_count) END
                               AS standby_link_count,
                           CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(link_up_event_count) END
                               AS link_up_event_count,
                           CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(link_down_event_count) END
                               AS link_down_event_count,
                           CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(switch_event_count) END
                               AS switch_event_count,
                           CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(short_link_count) END
                               AS short_link_count,
                           CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(pingpong_count) END
                               AS pingpong_count,
                           CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(rssi_anomaly_count) END
                               AS rssi_anomaly_count,
                           CASE WHEN COUNT(*) = 0 THEN 0
                                ELSE SUM(channel_busy_anomaly_count) END
                               AS channel_busy_anomaly_count,
                           CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(unmatched_ap_count) END
                               AS unmatched_ap_count,
                           COALESCE(SUM(CASE WHEN actionable_warning_count > 0 THEN 1 ELSE 0 END), 0)
                               AS warning_session_count,
                           MAX(analysis_time) AS latest_analysis_time
                    FROM mesh_session_index
                    {storage_clause}
                    """,
                ).fetchone()
        except sqlite3.Error:
            LOGGER.warning("MESH 目录摘要读取失败", exc_info=True)
            return MeshAnalysisSummaryDTO(site_id=site_id, index_status="failed")
        values = dict(row) if row else {}
        return MeshAnalysisSummaryDTO(
            site_id=site_id,
            index_status=str(state.get("status") or "pending"),
            indexed_session_count=int(state.get("indexed_session_count") or 0),
            pending_session_count=max(
                0,
                int(state.get("discovered_session_count") or 0)
                - int(state.get("detail_indexed_session_count") or 0),
            ),
            index_updated_at=str(state.get("updated_at") or "") or None,
            **values,
        )

    def list_analysis_sessions(
        self,
        site_id: str,
        *,
        train: str = "",
        mr_name: str = "",
        mr_role: str = "",
        mr_roles: list[str] | None = None,
        source_type: str = "",
        analysis_status: str = "",
        has_warning: bool | None = None,
        has_warning_values: list[bool] | None = None,
        time_from: str = "",
        time_to: str = "",
        query: str = "",
        page: int = 1,
        page_size: int = 50,
        sort_by: str = "analysis_time",
        sort_order: str = "desc",
    ) -> MeshAnalysisSessionPageDTO:
        current, size = self._page(page, page_size)
        catalog = self.paths.mesh_catalog_path(site_id)
        if not catalog.is_file():
            return MeshAnalysisSessionPageDTO(page=current, page_size=size)
        self._schedule_catalog_backfill(site_id)
        where: list[str] = []
        values: list[Any] = []
        for field, value in (
            ("train_name", train),
            ("mr_name", mr_name),
            ("source_type", source_type),
            ("analysis_status", analysis_status),
        ):
            if value:
                where.append(f"{field} LIKE ? ESCAPE '\\' COLLATE NOCASE")
                values.append(f"%{self._like_value(value)}%")
        selected_roles = [str(value).strip() for value in (mr_roles or []) if str(value).strip()]
        if selected_roles:
            placeholders = ", ".join("?" for _ in selected_roles)
            where.append(f"UPPER(COALESCE(mr_role, '')) IN ({placeholders})")
            values.extend(value.upper() for value in selected_roles)
        elif mr_role:
            where.append("mr_role LIKE ? ESCAPE '\\' COLLATE NOCASE")
            values.append(f"%{self._like_value(mr_role)}%")
        selected_warning_values = {bool(value) for value in (has_warning_values or [])}
        if selected_warning_values and selected_warning_values != {True, False}:
            has_warning = next(iter(selected_warning_values))
        if has_warning is not None:
            where.append("actionable_warning_count > 0" if has_warning else "actionable_warning_count = 0")
        if time_from:
            where.append("COALESCE(last_sample_time, analysis_time, '') >= ?")
            values.append(time_from)
        if time_to:
            where.append("COALESCE(first_sample_time, analysis_time, '') <= ?")
            values.append(time_to)
        if query:
            where.append(
                "(train_name LIKE ? ESCAPE '\\' COLLATE NOCASE "
                "OR mr_name LIKE ? ESCAPE '\\' COLLATE NOCASE "
                "OR original_filename LIKE ? ESCAPE '\\' COLLATE NOCASE)"
            )
            needle = f"%{self._like_value(query)}%"
            values.extend((needle, needle, needle))
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        sort_columns = {
            "analysis_time": "analysis_time",
            "mr_name": "mr_name COLLATE NOCASE",
            "link_record_count": "link_record_count",
        }
        sort_column = sort_columns.get(sort_by, sort_columns["analysis_time"])
        direction = "ASC" if sort_order == "asc" else "DESC"
        offset = (current - 1) * size
        try:
            with closing(self._connect_readonly(catalog)) as conn:
                if not self._table_exists(conn, "mesh_session_index"):
                    return MeshAnalysisSessionPageDTO(page=current, page_size=size)
                state = self._catalog_index_state(conn)
                valid_session_ids = self._valid_catalog_session_ids(conn, site_id)
                if valid_session_ids is not None:
                    conn.create_function(
                        "mesh_storage_available",
                        1,
                        lambda value: int(str(value or "") in valid_session_ids),
                        deterministic=True,
                    )
                    where.append("mesh_storage_available(session_id) = 1")
                clause = f"WHERE {' AND '.join(where)}" if where else ""
                total = int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM mesh_session_index {clause}",
                        values,
                    ).fetchone()[0]
                )
                rows = conn.execute(
                    f"""
                    SELECT * FROM mesh_session_index {clause}
                    ORDER BY {sort_column} {direction}, session_id {direction}
                    LIMIT ? OFFSET ?
                    """,
                    [*values, size, offset],
                ).fetchall()
        except sqlite3.Error:
            LOGGER.warning("MESH 会话目录读取失败", exc_info=True)
            return MeshAnalysisSessionPageDTO(
                page=current, page_size=size, index_status="failed"
            )
        return MeshAnalysisSessionPageDTO(
            items=[self._indexed_session_dto(dict(row), site_id) for row in rows],
            total=total,
            page=current,
            page_size=size,
            index_status=str(state.get("status") or "pending"),
            indexed_session_count=int(state.get("indexed_session_count") or 0),
            pending_session_count=max(
                0,
                int(state.get("discovered_session_count") or 0)
                - int(state.get("detail_indexed_session_count") or 0),
            ),
        )

    def _schedule_catalog_backfill(self, site_id: str) -> None:
        if not self.schedule_catalog_index:
            return
        # Production roots and explicitly read-only roots are archive/query
        # authorities.  The catalog indexer owns a write-capable repository
        # and may create/migrate catalog state, so a read-only query must not
        # schedule it merely because the catalog is pending or incomplete.
        try:
            environment = self.paths.data_environment
        except RuntimeError:
            LOGGER.warning(
                "跳过 MESH catalog 回填：数据根环境无法确认 site=%s",
                site_id,
            )
            return
        if environment.is_production or environment.readonly_warning:
            LOGGER.info(
                "跳过 MESH catalog 回填：数据根为只读查询权威 site=%s mode=%s",
                site_id,
                environment.label,
            )
            return
        from netconsole.core.runtime_environment import runtime_mode
        from netconsole.core.runtime_mode import RuntimeMode
        from netconsole.services.mesh_catalog_index_service import MeshCatalogIndexService

        index_service = MeshCatalogIndexService(self.paths)
        if runtime_mode() is RuntimeMode.TEST:
            index_service.rebuild_now(site_id)
        else:
            index_service.schedule(site_id)

    @classmethod
    def _indexed_session_dto(
        cls, row: dict[str, Any], site_id: str
    ) -> MeshAnalysisSessionDTO:
        return MeshAnalysisSessionDTO(
            **{
                field: row.get(field)
                for field in MeshAnalysisSessionDTO.model_fields
                if field in row
                and field not in {"site_id", "available_capabilities", "missing_capabilities"}
            },
            site_id=site_id,
            available_capabilities=cls._json_array(
                row.get("available_capabilities_json")
            ),
            missing_capabilities=cls._json_array(
                row.get("missing_capabilities_json")
            ),
        )

    @staticmethod
    def _catalog_index_state(conn: sqlite3.Connection) -> dict[str, Any]:
        if not MeshAnalysisQueryService._table_exists(
            conn, "mesh_catalog_index_state"
        ):
            return {}
        row = conn.execute(
            "SELECT * FROM mesh_catalog_index_state WHERE singleton = 1"
        ).fetchone()
        return dict(row) if row else {}

    def _valid_catalog_session_ids(
        self,
        conn: sqlite3.Connection,
        site_id: str,
    ) -> set[str] | None:
        """Return sessions whose registered storage is still usable."""

        if not self._table_exists(conn, "mr_profiles"):
            return None
        result: set[str] = set()
        for row in conn.execute("SELECT mr_id, safe_folder_name FROM mr_profiles"):
            mr_id = str(row["mr_id"] or "")
            try:
                safe_name = str(row["safe_folder_name"] or "")
                root = self._validated_mr_root(site_id, safe_name)
                index_db = root / "mesh.sqlite"
                if not index_db.is_file():
                    continue
                with closing(self._connect_readonly(index_db)) as index_conn:
                    if not self._table_exists(index_conn, "source_files"):
                        continue
                    columns = self._table_columns(index_conn, "source_files")
                    selected = ["id"]
                    selected.extend(
                        field
                        for field in (
                            "parsed_db_path",
                            "parsed_relative_path",
                            "parsed_deleted_at",
                        )
                        if field in columns
                    )
                    sources = [
                        dict(source)
                        for source in index_conn.execute(
                            f"SELECT {', '.join(selected)} FROM source_files"
                        )
                    ]
                for source in sources:
                    if self._registered_source_storage_available(
                        site_id,
                        safe_name,
                        source,
                    ):
                        result.add(f"{mr_id}:{int(source['id'])}")
            except (
                MeshAnalysisQueryError,
                OSError,
                sqlite3.Error,
                TypeError,
                ValueError,
            ):
                LOGGER.warning(
                    "跳过存储失效的 MESH MR 来源索引：site=%s mr_id=%s",
                    site_id,
                    mr_id,
                    exc_info=True,
                )
        return result

    def _registered_source_storage_available(
        self,
        site_id: str,
        safe_name: str,
        source: dict[str, Any],
    ) -> bool:
        if str(source.get("parsed_deleted_at") or "").strip():
            return True
        parsed_root = self.paths.mesh_mr_parsed_dir(site_id, safe_name).resolve()
        recorded_value = str(source.get("parsed_db_path") or "").strip().strip("'\"")
        relative_value = str(source.get("parsed_relative_path") or "").strip().strip("'\"")
        if not recorded_value and not relative_value:
            return True
        detail, _relocated = self._resolve_detail_path(parsed_root, source)
        return detail is not None

    def _current_identity_revision(self, site_id: str) -> int:
        """Read the AP Identity index revision without mutating the site database."""
        path = Path(self.paths.site_db_path(site_id))
        if not path.is_file():
            return 0
        try:
            with closing(self._connect_readonly(path)) as conn:
                if not self._table_exists(conn, "ap_identity_index_state"):
                    return 0
                columns = self._table_columns(conn, "ap_identity_index_state")
                if "revision" not in columns:
                    return 0
                if "site_id" in columns:
                    row = conn.execute(
                        """
                        SELECT revision
                        FROM ap_identity_index_state
                        WHERE site_id IN (?, 'current')
                        ORDER BY CASE WHEN site_id = 'current' THEN 0 ELSE 1 END
                        LIMIT 1
                        """,
                        (str(site_id),),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT revision FROM ap_identity_index_state LIMIT 1"
                    ).fetchone()
            return max(0, self._int(row[0]) or 0) if row is not None else 0
        except (OSError, sqlite3.Error, TypeError, ValueError):
            LOGGER.debug("读取 AP Identity revision 失败：%s", site_id, exc_info=True)
            return 0

    def _identity_mapping_state(self, context: _SessionContext) -> dict[str, Any]:
        saved_revision = self._int(context.source.get("identity_index_revision")) or 0
        current_revision = self._current_identity_revision(context.site_id)
        status = str(context.source.get("identity_mapping_status") or "unknown").strip() or "unknown"
        if current_revision > 0 and saved_revision != current_revision:
            status = "identity_stale"
        return {
            "identity_index_revision": saved_revision,
            "identity_current_revision": current_revision,
            "identity_mapped_at": str(context.source.get("identity_mapped_at") or ""),
            "identity_mapping_status": status,
        }

    @staticmethod
    def _json_array(value: Any) -> list[str]:
        try:
            parsed = json.loads(str(value or "[]"))
        except (TypeError, ValueError, json.JSONDecodeError):
            return []
        return [str(item) for item in parsed] if isinstance(parsed, list) else []

    @staticmethod
    def _like_value(value: str) -> str:
        return str(value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def get_analysis_session(self, site_id: str, session_id: str) -> MeshAnalysisSessionDetailDTO:
        context = self._context(site_id, session_id)
        stats = self._stats(context)
        parse_issue_summary = self._parse_issue_summary(context, stats)
        identity_state = self._identity_mapping_state(context)
        warnings: list[MeshAnalysisWarningDTO] = []
        if stats["parsed_status"] == "missing":
            warnings.append(MeshAnalysisWarningDTO(code="parsed_result_missing", message="结构化分析结果不存在，Web 不会自动重解析。", severity="error"))
        elif stats["parsed_status"] == "unreadable":
            warnings.append(MeshAnalysisWarningDTO(code="parsed_result_unreadable", message=stats["parsed_message"], severity="error"))
        elif stats["parsed_status"] == "legacy":
            warnings.append(MeshAnalysisWarningDTO(code="parsed_result_legacy", message=stats["parsed_message"], severity="warning"))
        if context.raw_path is None:
            warnings.append(MeshAnalysisWarningDTO(code="raw_source_missing", message="原始 Mesh 日志当前不可用；既有结构化结果仍按只读方式展示。"))
        if context.relocated_detail:
            warnings.append(MeshAnalysisWarningDTO(code="parsed_path_relocated", message="索引中的旧数据根路径不可用，已只读使用当前 MR parsed 目录的同名结果。"))
        if int(stats["actionable_warning_count"] or 0):
            warnings.append(
                MeshAnalysisWarningDTO(
                    code="parse_issues",
                    message=parse_issue_summary.message or f"该来源存在 {parse_issue_summary.total_count} 条解析异常。",
                    severity="error" if parse_issue_summary.error_count else "warning",
                )
            )
        if identity_state["identity_mapping_status"] == "identity_stale":
            warnings.append(
                MeshAnalysisWarningDTO(
                    code="identity_mapping_stale",
                    message="AP 身份索引已更新；可在详情中显式提交身份映射刷新任务，也可稍后处理。",
                    severity="warning",
                )
            )
        from netconsole.services.rail_transit.engineering_context_query_service import EngineeringContextQueryService
        from netconsole.models.api.device_detail import DeviceEngineeringContextDTO
        engineering = EngineeringContextQueryService(self.paths, self.base_query)
        event_time = str(context.source.get("first_sample_time") or context.source.get("first_log_timestamp") or "")
        historical = engineering.one(site_id, context.linked_device_uuid, at_time=event_time) if event_time and context.linked_device_uuid else DeviceEngineeringContextDTO(temporal_scope="historical", affiliation_status="unconfirmed", reason_code="HISTORICAL_STABLE_ID_OR_TIME_MISSING")
        return MeshAnalysisSessionDetailDTO(
            current_engineering_context=engineering.one(site_id, context.linked_device_uuid),
            historical_engineering_context=historical,
            session=self._session_dto(context, stats),
            analysis_params=self._effective_analysis_params(context),
            available_radios=self._available_radios(context),
            warnings=warnings,
            parse_issue_summary=parse_issue_summary,
            sources=self.get_raw_source_summary(site_id, session_id),
            maintenance_state=self._maintenance_state(context, stats, identity_state),
        )

    def _parse_issue_summary(self, context: _SessionContext, stats: dict[str, Any]) -> MeshParseIssueSummaryDTO:
        if context.detail_db is None:
            if int(stats.get("actionable_warning_count") or 0):
                return MeshParseIssueSummaryDTO(
                    available=False,
                    total_count=int(stats.get("actionable_warning_count") or 0),
                    warning_count=int(stats.get("warning_count") or 0),
                    error_count=int(stats.get("error_count") or 0),
                    message="历史记录了解析异常，但结构化结果文件当前不可读，暂无可展示的异常明细。",
                )
            return MeshParseIssueSummaryDTO()
        try:
            with closing(self._connect_readonly(context.detail_db)) as conn:
                if not self._table_exists(conn, "parse_issues"):
                    if int(stats.get("actionable_warning_count") or 0):
                        return MeshParseIssueSummaryDTO(
                            available=False,
                            total_count=int(stats.get("actionable_warning_count") or 0),
                            warning_count=int(stats.get("warning_count") or 0),
                            error_count=int(stats.get("error_count") or 0),
                            message="历史记录了解析异常，但当前结构化结果未保存可展示的异常明细。",
                        )
                    return MeshParseIssueSummaryDTO()
                columns = self._table_columns(conn, "parse_issues")
                severity_expr = "UPPER(COALESCE(severity, 'WARNING'))" if "severity" in columns else "'WARNING'"
                code_column = next((name for name in ("issue_type", "code", "field_name") if name in columns), None)
                code_expr = f"COALESCE(NULLIF({code_column}, ''), 'parse_issue')" if code_column else "'parse_issue'"
                message_expr = "COALESCE(message, '')" if "message" in columns else "''"
                rows = conn.execute(
                    f"SELECT {code_expr} AS code, {severity_expr} AS severity, COUNT(*) AS count, "
                    f"MIN({message_expr}) AS message FROM parse_issues WHERE {severity_expr} <> 'INFO' "
                    "GROUP BY code, severity ORDER BY count DESC LIMIT 20"
                ).fetchall()
                counts = conn.execute(
                    f"SELECT COUNT(*) AS total, SUM(CASE WHEN {severity_expr} = 'INFO' THEN 1 ELSE 0 END) AS info_count, "
                    f"SUM(CASE WHEN {severity_expr} = 'ERROR' THEN 1 ELSE 0 END) AS error_count, "
                    f"SUM(CASE WHEN {severity_expr} NOT IN ('INFO', 'ERROR') THEN 1 ELSE 0 END) AS warning_count FROM parse_issues"
                ).fetchone()
                groups = []
                for row in rows:
                    group = dict(row)
                    example_rows = conn.execute(
                        f"SELECT {message_expr} AS message FROM parse_issues WHERE {code_expr} = ? AND {severity_expr} = ? "
                        "ORDER BY id LIMIT 3",
                        (str(group["code"]), str(group["severity"])),
                    ).fetchall()
                    groups.append(MeshParseIssueSummaryGroupDTO(
                        code=str(group["code"] or "parse_issue"),
                        severity=str(group["severity"] or "WARNING").lower(),
                        count=int(group["count"] or 0),
                        message=str(group["message"] or ""),
                        examples=[str(item["message"] or "") for item in example_rows if str(item["message"] or "")],
                    ))
                return MeshParseIssueSummaryDTO(
                    total_count=int(counts["warning_count"] or 0) + int(counts["error_count"] or 0),
                    info_count=0,
                    warning_count=int(counts["warning_count"] or 0),
                    error_count=int(counts["error_count"] or 0),
                    groups=groups,
                )
        except sqlite3.Error:
            LOGGER.debug("MESH 解析异常摘要读取失败：%s", context.session_id, exc_info=True)
            return MeshParseIssueSummaryDTO(
                available=False,
                total_count=int(stats.get("actionable_warning_count") or 0),
                warning_count=int(stats.get("warning_count") or 0),
                error_count=int(stats.get("error_count") or 0),
                message="解析异常摘要暂时不可读，请检查结构化分析结果。",
            )

    def list_parse_issues(
        self,
        site_id: str,
        session_id: str,
        *,
        page: int = 1,
        page_size: int = 100,
        severity: str = "",
        issue_type: str = "",
    ) -> MeshParseIssuePageDTO:
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshParseIssuePageDTO(page=page, page_size=page_size)
        page = max(1, int(page))
        page_size = min(max(1, int(page_size)), _MAX_PAGE_SIZE)
        with closing(self._connect_readonly(context.detail_db)) as conn:
            if not self._table_exists(conn, "parse_issues"):
                return MeshParseIssuePageDTO(page=page, page_size=page_size)
            columns = self._table_columns(conn, "parse_issues")
            severity_expr = "UPPER(COALESCE(severity, 'WARNING'))" if "severity" in columns else "'WARNING'"
            code_column = next((name for name in ("issue_type", "code", "field_name") if name in columns), None)
            code_expr = f"COALESCE(NULLIF({code_column}, ''), 'parse_issue')" if code_column else "'parse_issue'"
            filters: list[str] = [f"{severity_expr} <> 'INFO'"]
            args: list[Any] = []
            if severity:
                filters.append(f"{severity_expr} = ?")
                args.append(str(severity).upper())
            if issue_type and code_column:
                filters.append(f"{code_expr} = ?")
                args.append(issue_type)
            where = f" WHERE {' AND '.join(filters)}" if filters else ""
            total = int(conn.execute(f"SELECT COUNT(*) FROM parse_issues{where}", args).fetchone()[0] or 0)
            select = ["id", severity_expr + " AS severity", code_expr + " AS code"]
            for name in ("message", "line_number", "source_file", "field_name", "raw_line_start", "raw_line_end"):
                select.append(name if name in columns else f"NULL AS {name}")
            rows = conn.execute(
                f"SELECT {', '.join(select)} FROM parse_issues{where} ORDER BY id LIMIT ? OFFSET ?",
                [*args, page_size, (page - 1) * page_size],
            ).fetchall()
            return MeshParseIssuePageDTO(
                items=[MeshParseIssueDTO(issue_id=int(row["id"]), severity=str(row["severity"] or "WARNING").lower(), code=str(row["code"] or "parse_issue"), message=str(row["message"] or ""), line_number=row["line_number"], source_file=row["source_file"], field_name=row["field_name"], raw_line_start=row["raw_line_start"], raw_line_end=row["raw_line_end"]) for row in rows],
                total=total,
                page=page,
                page_size=page_size,
            )

    def _maintenance_state(
        self,
        context: _SessionContext,
        stats: dict[str, Any],
        identity_state: dict[str, Any],
    ) -> MeshMaintenanceStateDTO:
        parsed_status = str(stats.get("parsed_status") or "missing")
        schema_status = {
            "ready": "current",
            "legacy": "outdated",
            "missing": "missing",
            "unreadable": "unreadable",
        }.get(parsed_status, "outdated")
        parser_current = str(context.source.get("parser_version") or "unknown")
        if parser_current == PARSER_VERSION:
            parser_status = "current"
        elif parser_current == SCHEMA_VERSION:
            # Historical releases wrote the compact storage schema into the
            # parser field.  It is a compatible alias, not an upgrade signal.
            parser_status = "compatible_legacy"
        elif parser_current == "unknown":
            parser_status = "unknown"
        else:
            parser_status = "outdated"

        derived_current = "unknown"
        derived_status = "missing" if context.detail_db is None else "unreadable"
        if context.detail_db is not None:
            try:
                with closing(self._connect_readonly(context.detail_db)) as conn:
                    if self._table_exists(conn, "schema_meta"):
                        row = conn.execute(
                            "SELECT value FROM schema_meta WHERE key = ? LIMIT 1",
                            (DERIVED_ANALYSIS_KEY,),
                        ).fetchone()
                    else:
                        row = None
                derived_current = (
                    str(row[0])
                    if row and row[0] not in (None, "")
                    else "unknown"
                )
                derived_status = (
                    "current"
                    if derived_current == DERIVED_ANALYSIS_VERSION
                    else "outdated"
                )
            except (OSError, sqlite3.Error):
                derived_status = "unreadable"

        allowed_actions: list[str] = []
        if (
            parsed_status == "ready"
            and identity_state.get("identity_mapping_status") == "identity_stale"
        ):
            allowed_actions.append("identity_projection_refresh")
        location = MeshSourceLocator(self.paths).locate(
            context.site_id,
            context.source
            | {
                "safe_folder_name": context.safe_folder_name,
                "mr_id": context.mr_id,
            },
            context.source,
        )
        if context.raw_path is not None or location.recoverable:
            allowed_actions.append("parser_rebuild")
        return MeshMaintenanceStateDTO(
            schema_current=str(stats.get("schema_version") or "unknown"),
            schema_latest=SCHEMA_VERSION,
            schema_status=schema_status,
            parser_current=parser_current,
            parser_latest=PARSER_VERSION,
            parser_status=parser_status,
            derived_analysis_current=derived_current,
            derived_analysis_latest=DERIVED_ANALYSIS_VERSION,
            derived_analysis_status=derived_status,
            identity_saved_revision=int(identity_state.get("identity_index_revision") or 0),
            identity_current_revision=int(identity_state.get("identity_current_revision") or 0),
            identity_status=str(identity_state.get("identity_mapping_status") or "unknown"),
            allowed_actions=allowed_actions,
        )

    def _available_radios(self, context: _SessionContext) -> list[int]:
        """Return the real Radio dimensions without depending on the visible build-order page."""
        if context.detail_db is None:
            return []
        try:
            with closing(self._connect_readonly(context.detail_db)) as conn:
                table = "active_points" if self._table_exists(conn, "active_points") else "mesh_links"
                if not self._table_exists(conn, table):
                    return []
                rows = conn.execute(
                    f"SELECT DISTINCT radio FROM {table} WHERE radio IS NOT NULL ORDER BY radio"
                ).fetchall()
            return [int(row[0]) for row in rows if row[0] is not None]
        except (OSError, sqlite3.Error, TypeError, ValueError):
            LOGGER.debug("读取 MESH Radio 维度失败：%s", context.session_id, exc_info=True)
            return []

    def _effective_analysis_params(self, context: _SessionContext) -> MeshAnalysisParamsDTO:
        try:
            params = load_site_mesh_analysis_params(self.paths, context.site_id)
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            params = mesh_analysis_params_from_json(None)
        return MeshAnalysisParamsDTO(**params.to_dict())

    def list_link_details(
        self,
        site_id: str,
        session_id: str,
        *,
        peer_ap_name: str = "",
        peer_ap_mac: str = "",
        station: str = "",
        section: str = "",
        line_side: str = "",
        link_role: str = "",
        link_roles: list[str] | None = None,
        event_type: str = "",
        time_from: str = "",
        time_to: str = "",
        has_warning: bool | None = None,
        has_warning_values: list[bool] | None = None,
        query: str = "",
        page: int = 1,
        page_size: int = 100,
        sort_by: str = "timestamp",
        sort_order: str = "asc",
        radio: int | None = None,
        exact_ap: bool = False,
        metric_group: str = "",
        nearest_time: str = "",
        max_points: int = 1000,
        include_zero: bool = False,
        raw_samples: bool = False,
        include_context: bool = False,
        raw_max_rows: int = 50_000,
        exclude_depot: bool = False,
        exclude_parking: bool = False,
        trace: bool = False,
        operation_id: str = "",
        should_cancel: Callable[[], bool] | None = None,
    ) -> MeshLinkPageDTO:
        if should_cancel is not None and should_cancel():
            raise MeshChartQueryCancelled
        started = perf_counter()
        query_id = str(uuid4()) if trace else None
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshLinkPageDTO(
                page=page,
                page_size=page_size,
                query_duration_ms=round((perf_counter() - started) * 1000, 2) if trace else 0,
                query_kind="raw_samples" if raw_samples else "nearest" if nearest_time else "metric" if metric_group else "page" if trace else "",
                query_id=query_id,
                operation_id=operation_id or None,
            )
        if raw_samples and (metric_group or nearest_time):
            raise MeshAnalysisQueryError("原始采样查询不能与指标或最近采样模式同时使用")
        if raw_samples and (not time_from or not time_to):
            raise MeshAnalysisQueryError("原始采样查询需要明确的起止时间")
        raw_max_rows = min(max(int(raw_max_rows), 100), 100_000)
        if raw_samples or metric_group or include_zero or exact_ap or nearest_time:
            try:
                time_from = datetime.fromisoformat(time_from).isoformat(sep=" ", timespec="milliseconds") if time_from else ""
                time_to = datetime.fromisoformat(time_to).isoformat(sep=" ", timespec="milliseconds") if time_to else ""
                nearest_time = datetime.fromisoformat(nearest_time).isoformat(sep=" ", timespec="milliseconds") if nearest_time else ""
                if time_from and time_to and time_from > time_to:
                    raise ValueError("reversed")
            except ValueError as exc:
                raise MeshAnalysisQueryError("监控时间范围无效") from exc
        clauses: list[str] = []
        values: list[Any] = []
        ap_map = self._ap_map(site_id)
        if metric_group and metric_group not in METRIC_FIELDS:
            raise MeshAnalysisQueryError("未知的监控指标")
        if (metric_group or nearest_time) and (not time_from or not time_to):
            raise MeshAnalysisQueryError("监控查询需要明确的起止时间")
        if raw_samples or metric_group or include_zero or radio is not None or exact_ap or nearest_time:
            clauses.append("ml.source_file_id = ?")
            values.append(context.detail_source_id)
        if nearest_time:
            clauses.append("ml.link_state = 'ACTIVE'")
            # Time selection always resolves an actual connected ACTIVE record.
            include_zero = False
        if radio is not None:
            clauses.append("ml.radio = ?")
            values.append(radio)
        if exact_ap and peer_ap_mac:
            clauses.append("LOWER(REPLACE(REPLACE(COALESCE(ml.peer_ap_mac, ''), ':', ''), '-', '')) = ?")
            values.append(self._mac_key(peer_ap_mac))
        clauses.append("COALESCE(ml.link_count, 1) <> 0")
        excluded_macs = sorted({self._mac_key(location.mac) for location in ap_map.values()
                                if (exclude_depot and location.station_type == "DEPOT")
                                or (exclude_parking and location.station_type == "PARKING")})
        if excluded_macs:
            clauses.append("LOWER(REPLACE(REPLACE(COALESCE(ml.peer_ap_mac, ''), ':', ''), '-', '')) NOT IN (" + ",".join("?" for _ in excluded_macs) + ")")
            values.extend(excluded_macs)
        for column, value in (
            ("ml.peer_ap_name", peer_ap_name),
            ("ml.peer_ap_mac", self._mac_key(peer_ap_mac)),
        ):
            if value and not (exact_ap and column == "ml.peer_ap_mac"):
                clauses.append(f"LOWER(COALESCE({column}, '')) LIKE ?")
                values.append(f"%{str(value).casefold()}%")
        selected_roles = [str(value).strip().upper() for value in (link_roles or []) if str(value).strip()]
        if selected_roles:
            placeholders = ", ".join("?" for _ in selected_roles)
            clauses.append(f"UPPER(COALESCE(ml.link_state, '')) IN ({placeholders})")
            values.extend(selected_roles)
        elif link_role:
            clauses.append("LOWER(COALESCE(ml.link_state, '')) LIKE ?")
            values.append(f"%{link_role.casefold()}%")
        for field, value in (("station", station), ("section", section), ("line_side", line_side)):
            if not value:
                continue
            matching_macs = sorted(
                {
                    self._mac_key(location.mac)
                    for location in ap_map.values()
                    if self._mac_key(location.mac) and value.casefold() in str(getattr(location, field)).casefold()
                }
            )
            location_clause = "LOWER(COALESCE(ml.peer_site, '')) LIKE ?" if field in {"station", "section"} else "0"
            location_values: list[Any] = [f"%{value.casefold()}%"] if field in {"station", "section"} else []
            if matching_macs:
                placeholders = ",".join("?" for _ in matching_macs)
                location_clause = f"({location_clause} OR LOWER(COALESCE(ml.peer_ap_mac, '')) IN ({placeholders}))"
                location_values.extend(matching_macs)
            clauses.append(location_clause)
            values.extend(location_values)
        if event_type:
            clauses.append("EXISTS (SELECT 1 FROM switch_events se WHERE se.event_time = ml.sample_time AND se.event_type = ?)")
            values.append(event_type)
        if time_from:
            clauses.append("ml.sample_time >= ?")
            values.append(time_from)
        if time_to:
            clauses.append("ml.sample_time <= ?")
            values.append(time_to)
        selected_warning_values = {bool(value) for value in (has_warning_values or [])}
        if selected_warning_values and selected_warning_values != {True, False}:
            has_warning = next(iter(selected_warning_values))
        if has_warning is not None:
            clauses.append("(COALESCE(ml.peer_ap_name, '') = '') = ?")
            values.append(1 if has_warning else 0)
        if query:
            clauses.append("LOWER(COALESCE(ml.peer_ap_name, '') || ' ' || COALESCE(ml.peer_mac_raw, '') || ' ' || COALESCE(ml.peer_site, '')) LIKE ?")
            values.append(f"%{query.casefold()}%")
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        current, size = self._page(page, page_size)
        offset = (current - 1) * size
        direction = "DESC" if sort_order == "desc" else "ASC"
        sort_column = {"timestamp": "ml.sample_time", "rssi": "ml.local_rssi_db", "peer_ap_name": "ml.peer_ap_name"}.get(sort_by, "ml.sample_time")
        sql_query_count = 0
        sql_query_ranges: list[MeshSqlQueryRangeDTO] = []
        with closing(self._connect_readonly(context.detail_db)) as conn, cancel_mesh_sql_read(conn, should_cancel):
            def _trace(statement: str) -> None:
                nonlocal sql_query_count
                normalized = statement.lstrip().upper()
                if normalized.startswith("SELECT") or normalized.startswith("WITH"):
                    sql_query_count += 1

            # Preserve caller-installed callbacks used by the nearest-query
            # regression tests.  Raw/metric queries are the new trace-bearing
            # path; the legacy paged/nearest path keeps its existing callback.
            if raw_samples or metric_group:
                try:
                    conn.set_trace_callback(_trace)
                except AttributeError:
                    pass
            link_columns = self._table_columns(conn, "mesh_links")
            if nearest_time:
                candidates = []
                for comparator, order in (("<=", "DESC"), (">=", "ASC")):
                    sql_query_count += 1
                    candidate = conn.execute(
                        f"SELECT ml.id, ml.sample_time FROM mesh_links ml {where} "
                        f"AND ml.sample_time {comparator} ? "
                        f"ORDER BY ml.sample_time {order}, ml.id {order} LIMIT 1",
                        (*values, nearest_time),
                    ).fetchone()
                    if candidate is not None:
                        candidates.append(candidate)
                if not candidates:
                    return MeshLinkPageDTO(
                        page=1,
                        page_size=1,
                        query_kind="nearest",
                        sql_query_count=sql_query_count,
                        coverage_time_from=time_from or None,
                        coverage_time_to=time_to or None,
                        query_id=query_id,
                        operation_id=operation_id or None,
                    )
                target_time = datetime.fromisoformat(nearest_time)
                nearest = min(candidates, key=lambda item: (
                    abs((datetime.fromisoformat(item["sample_time"]) - target_time).total_seconds()),
                    item["sample_time"], item["id"],
                ))
                # The following projection reads one row and avoids a window-wide COUNT/rank.
                where = "WHERE ml.id = ?"
                values = [nearest["id"]]
                current, size, offset = 1, 1, 0
            identity_select = ", ".join(
                (
                    f"ml.{column}"
                    if column in link_columns
                    else f"NULL AS {column}"
                )
                for column in (
                    "peer_match_confidence",
                    "peer_identity_status",
                    "peer_identity_source",
                    "peer_identity_reason",
                )
            )
            location_select = ", ".join(
                (
                    f"ml.{column}"
                    if column in link_columns
                    else f"NULL AS {column}"
                )
                for column in ("peer_section", "peer_location", "peer_direction")
            )
            counter_context_select = ""
            if metric_group == "counters" and not nearest_time:
                identity_fields = ("peer_mac_normalized", "establish_time", "peer_radio_mac", "peer_radio_label", "peer_ap_mac")
                same_identity = " AND ".join(f"p.{field} IS ml.{field}" for field in identity_fields)
                preceding = ("p.source_file_id = ml.source_file_id AND p.radio IS ml.radio AND p.sample_time <= ml.sample_time "
                             "AND (p.sample_time < ml.sample_time OR (p.sample_time = ml.sample_time AND p.id < ml.id))")
                counter_context_select = f"""
                    , (SELECT NOT ({same_identity}) FROM mesh_links p
                       WHERE {preceding} AND p.link_state IS ml.link_state
                       ORDER BY p.sample_time DESC, p.id DESC LIMIT 1) AS monitor_raw_lane_changed
                    , (SELECT p.link_state FROM mesh_links p
                       WHERE {preceding} AND {same_identity}
                       ORDER BY p.sample_time DESC, p.id DESC LIMIT 1) AS monitor_raw_physical_role
                """
            total = 1 if nearest_time else int(conn.execute(f"SELECT COUNT(*) FROM mesh_links ml {where}", values).fetchone()[0] or 0)
            order = (
                f"{sort_column} {direction}, s.timestamp_tag {direction}, "
                f"ml.record_seq {direction}, ml.id {direction}"
            )
            sample_join = "LEFT JOIN samples s ON s.id = ml.sample_id"
            rank = "DENSE_RANK() OVER (ORDER BY ml.source_file_id, ml.sample_time, s.timestamp_tag) - 1"
            page_cte = ""
            source = "mesh_links ml"
            projection_where = where
            if raw_samples:
                rank = "CASE WHEN s.id IS NULL THEN NULL ELSE s.id - 1 END"
                query_limit = "LIMIT ?"
                query_values: tuple[Any, ...] = (*values, raw_max_rows + 1)
            elif metric_group or include_zero:
                query_limit = ""
                query_values = tuple(values)
            elif (
                nearest_time
                # A small scope or a page close to the full range cannot
                # amortize the shape checks and extra indexed lookups.
                or total <= max(1_000, 4 * size)
                or not self._link_page_joins_are_unique(conn)
            ):
                query_limit = "LIMIT ? OFFSET ?"
                query_values = (*values, size, offset)
            else:
                # Retain the rank across all filtered rows and the full
                # original tie order, but carry only ID/rank into the page.
                # Look up wide evidence and display columns only on that page.
                page_cte = f"""
                    WITH selected_page AS (
                        SELECT ml.id, {rank} AS sample_group_index
                        FROM mesh_links ml {sample_join}
                        {where}
                        ORDER BY {order} LIMIT ? OFFSET ?
                    )
                """
                source = "selected_page page JOIN mesh_links ml ON ml.id = page.id"
                rank = "page.sample_group_index"
                projection_where = ""
                query_limit = ""
                query_values = (*values, size, offset)
            cursor = conn.execute(
                f"""
                {page_cte}
                SELECT ml.id, ml.sample_id, ml.source_file_id, ml.sample_time, s.timestamp_tag,
                       {rank} AS sample_group_index,
                       ml.radio, ml.link_state, ml.peer_mac_raw, ml.peer_mac_normalized,
                       ml.peer_ap_name, ml.peer_ap_mac, ml.peer_site, ml.peer_radio_mac,
                       {location_select},
                       ml.peer_radio_label, ml.establish_time, ml.duration_text, ml.duration_seconds,
                       ml.link_count, ml.local_rssi_db, ml.peer_rssi_db,
                       ml.local_noise_dbm, ml.peer_noise_dbm, ml.local_signal_dbm, ml.peer_signal_dbm,
                       ml.local_rate_raw, ml.peer_rate_raw,
                       ml.local_tx_busy, ml.peer_tx_busy, ml.local_rx_busy, ml.peer_rx_busy,
                       ml.local_cpu_percent, ml.peer_cpu_percent, ml.local_mem_percent, ml.peer_mem_percent,
                       ml.local_tx_des_free_cnt, ml.peer_tx_des_free_cnt,
                       ml.local_tx, ml.peer_tx, ml.local_rx, ml.peer_rx,
                       ml.local_retry, ml.peer_retry, ml.local_err, ml.peer_err,
                       ml.local_tx_garp, ml.peer_rx_garp, ml.local_tx_mul_join, ml.peer_rx_mul_join,
                       ml.source_line_number, ml.record_seq, ml.raw_line_start, ml.raw_line_end,
                       ml.raw_offset_start, ml.raw_offset_end,
                       ml.peer_match_rule, ml.peer_resolve_source, {identity_select},
                       sf.archived_filename AS source_file,
                       (SELECT event_type FROM switch_events se
                        WHERE se.source_file_id = ml.source_file_id
                          AND se.radio = ml.radio
                          AND se.event_time = ml.sample_time
                        ORDER BY se.id LIMIT 1) AS event_type
                       {counter_context_select}
                FROM {source}
                {sample_join}
                LEFT JOIN source_files sf ON sf.id = ml.source_file_id
                {projection_where}
                ORDER BY {order}
                {query_limit}
                """,
                query_values,
            )
            if nearest_time:
                # The nearest path intentionally keeps caller-installed trace
                # callbacks used by legacy regression tests. Count its fixed
                # projection explicitly instead of replacing that callback.
                sql_query_count += 1
            zero_rows = []
            if include_zero:
                if context.raw_path is None or not context.raw_path.is_file():
                    raise MeshAnalysisQueryError("原始日志不可用，无法查询 LinkCnt=0")
                stat = context.raw_path.stat()
                with _ZERO_READ_LOCK:
                    if should_cancel is not None and should_cancel():
                        raise MeshChartQueryCancelled
                    cancel_scope = _ZERO_SCAN_CANCEL.set(should_cancel)
                    try:
                        observations = _zero_window(str(context.raw_path), stat.st_mtime_ns, stat.st_size, time_from, time_to, radio)
                    finally:
                        _ZERO_SCAN_CANCEL.reset(cancel_scope)
                for record in observations:
                    if should_cancel is not None and should_cancel():
                        raise MeshChartQueryCancelled
                    stamp = record.sample_time.isoformat(sep=" ", timespec="milliseconds")
                    data = {**record.metrics, "id": -record.source_line_number,
                            "sample_time": stamp, "radio": record.radio, "link_count": 0,
                            "link_state": "UNCONNECTED", "source_file_id": context.detail_source_id,
                            "peer_mac_raw": record.peer_mac_raw, "peer_mac_normalized": record.peer_mac_normalized,
                            "establish_time": record.establish_time.isoformat(sep=" ") if record.establish_time else None,
                            "duration_seconds": record.duration_seconds, "duration_text": record.duration_text,
                            "source_line_number": record.source_line_number, "source_file": context.raw_path.name,
                            "local_noise_dbm": record.local_noise_dbm, "peer_noise_dbm": record.peer_noise_dbm}
                    location = self._locate_ap(ap_map, data)
                    ap_mac = self._resolved_ap_mac(data, location)
                    if radio is not None and record.radio != radio:
                        continue
                    if (time_from and stamp < time_from) or (time_to and stamp > time_to):
                        continue
                    if peer_ap_mac and self._mac_key(peer_ap_mac) != self._mac_key(ap_mac or record.peer_mac_normalized or ""):
                        continue
                    if peer_ap_name and peer_ap_name.casefold() not in str(location.name).casefold():
                        continue
                    if self._mac_key(ap_mac or "") in excluded_macs:
                        continue
                    if any(value and value.casefold() not in str(getattr(location, field)).casefold() for field, value in (("station", station), ("section", section), ("line_side", line_side))):
                        continue
                    if query and query.casefold() not in (str(location.name) + " " + str(ap_mac) + " " + record.peer_mac_raw).casefold():
                        continue
                    zero_rows.append(data)
                    if len(zero_rows) > 20000:
                        raise MeshAnalysisQueryError("零链路观测过多，请缩小时间范围或选择单 AP")
            zero_count = len(zero_rows)
            raw_sample_complete = False
            raw_context_count = 0
            if raw_samples:
                database_total = total
                target_rows = [dict(item) for item in cursor]
                target_sql_count = len(target_rows)
                if len(target_rows) > raw_max_rows:
                    target_rows = target_rows[:raw_max_rows]
                visible_rows = [*target_rows, *zero_rows] if include_zero else target_rows
                visible_rows.sort(key=lambda item: (str(item.get("sample_time") or ""), int(item.get("id") or 0)))
                total = database_total + zero_count if include_zero else database_total
                raw_sample_complete = (
                    total <= raw_max_rows
                    and len(target_rows) == database_total
                    and len(visible_rows) == total
                )
                if len(visible_rows) > raw_max_rows:
                    visible_rows = visible_rows[:raw_max_rows]
                context_rows = self._raw_context_rows(conn, target_rows, time_from) if include_context else []
                for item in context_rows:
                    item["is_boundary_context"] = True
                raw_context_count = len(context_rows)
                sql_query_ranges = [
                    MeshSqlQueryRangeDTO(
                        purpose="target_count",
                        time_from=time_from or None,
                        time_to=time_to or None,
                        visible=False,
                        record_count=database_total,
                    ),
                    MeshSqlQueryRangeDTO(
                        purpose="target_rows",
                        time_from=time_from or None,
                        time_to=time_to or None,
                        visible=True,
                        record_count=target_sql_count,
                    ),
                ]
                if include_context and target_rows:
                    sql_query_ranges.append(
                        MeshSqlQueryRangeDTO(
                            purpose="boundary_context",
                            time_from=None,
                            time_to=time_from or None,
                            visible=False,
                            record_count=raw_context_count,
                        )
                    )
                rows = sorted(
                    [*context_rows, *visible_rows],
                    key=lambda item: (str(item.get("sample_time") or ""), int(item.get("id") or 0)),
                )
            else:
                combined = heapq.merge((dict(row) for row in cursor), sorted(zero_rows, key=lambda row: (row["sample_time"], row["id"])), key=lambda row: (row["sample_time"], row["id"])) if metric_group or include_zero else cursor
            if not raw_samples and nearest_time:
                rows = [self._nearest_counter_context(conn, dict(item), time_from, time_to, context.raw_path) for item in cursor]
                sql_query_count += 2 * len(rows)
            elif not raw_samples and metric_group:
                try:
                    rows, total, zero_count = select_monitor_rows(
                        combined, metric_group, time_from, time_to,
                        min(2000, max(100, max_points)),
                    )
                except ValueError as exc:
                    raise MeshAnalysisQueryError(str(exc)) from exc
            elif include_zero and not raw_samples:
                if sort_by != "timestamp" or sort_order != "asc":
                    raise MeshAnalysisQueryError("零链路历史按采样时间正序查询")
                total += zero_count
                rows = list(islice(combined, offset, offset + size))
            elif not raw_samples:
                rows = cursor.fetchall()
        train_name, role = self._mr_identity(context.mr_name)
        items: list[MeshLinkDetailDTO] = []
        for row in rows:
            if should_cancel is not None and should_cancel():
                raise MeshChartQueryCancelled
            data = dict(row)
            location = self._locate_ap(ap_map, data)
            peer_name = self._resolved_ap_name(data, location)
            items.append(
                MeshLinkDetailDTO(
                    monitor_gap_before=bool(data.get("monitor_gap_before")),
                    is_boundary_context=bool(data.get("is_boundary_context")),
                    source_file_id=int(data["source_file_id"]) if data.get("source_file_id") is not None else None,
                    raw_sample_version=_RAW_SAMPLE_VERSION if raw_samples else None,
                    derived_metric_version=_DERIVED_METRIC_VERSION if metric_group else None,
                    record_id=int(data["id"]),
                    timestamp=str(data["sample_time"]),
                    train_name=train_name,
                    mr_name=context.mr_name,
                    mr_role=role,
                    timestamp_tag=str(data.get("timestamp_tag") or ""),
                    sample_group_index=data.get("sample_group_index"),
                    local_radio=data.get("radio"),
                    peer_mac_raw=str(data.get("peer_mac_raw") or "") or None,
                    peer_mac=str(data.get("peer_mac_normalized") or data.get("peer_mac_raw") or "") or None,
                    peer_ap_name=peer_name,
                    peer_ap_mac=self._resolved_ap_mac(data, location),
                    peer_radio_mac=str(data.get("peer_radio_mac") or "") or None,
                    peer_radio=str(data.get("peer_radio_label") or "") or None,
                    link_role=str(data.get("link_state") or ""),
                    link_status=str(data.get("link_state") or ""),
                    rssi=self._number(data.get("local_rssi_db")),
                    peer_rssi=self._number(data.get("peer_rssi_db")),
                    local_noise=self._number(data.get("local_noise_dbm")),
                    peer_noise=self._number(data.get("peer_noise_dbm")),
                    local_signal=self._number(data.get("local_signal_dbm")),
                    peer_signal=self._number(data.get("peer_signal_dbm")),
                    local_rssi_db=self._number(data.get("local_rssi_db")),
                    peer_rssi_db=self._number(data.get("peer_rssi_db")),
                    local_noise_dbm=self._number(data.get("local_noise_dbm")),
                    peer_noise_dbm=self._number(data.get("peer_noise_dbm")),
                    local_signal_dbm=self._number(data.get("local_signal_dbm")),
                    peer_signal_dbm=self._number(data.get("peer_signal_dbm")),
                    local_rate_raw=self._number(data.get("local_rate_raw")),
                    peer_rate_raw=self._number(data.get("peer_rate_raw")),
                    local_tx_busy=self._number(data.get("local_tx_busy")),
                    peer_tx_busy=self._number(data.get("peer_tx_busy")),
                    local_rx_busy=self._number(data.get("local_rx_busy")),
                    peer_rx_busy=self._number(data.get("peer_rx_busy")),
                    establish_time=str(data.get("establish_time") or "") or None,
                    duration_text=str(data.get("duration_text") or "") or None,
                    duration_seconds=self._number(data.get("duration_seconds")),
                    link_count=data.get("link_count"),
                    station=self._resolved_location_value(data, location, "station"),
                    section=self._resolved_location_value(data, location, "section"),
                    mileage=self._resolved_location_value(data, location, "mileage"),
                    line_side=self._resolved_location_value(data, location, "line_side"),
                    event_type=str(data.get("event_type") or "") or None,
                    duration_ms=self._milliseconds(data.get("duration_seconds")),
                    source_file=str(data.get("source_file") or context.source.get("original_filename") or context.source.get("archived_filename") or ""),
                    source_record_index=data.get("record_seq"),
                    source_line_number=data.get("source_line_number"),
                    raw_line_start=data.get("raw_line_start"),
                    raw_line_end=data.get("raw_line_end"),
                    raw_offset_start=data.get("raw_offset_start"),
                    raw_offset_end=data.get("raw_offset_end"),
                    local_cpu_percent=self._number(data.get("local_cpu_percent")),
                    peer_cpu_percent=self._number(data.get("peer_cpu_percent")),
                    local_mem_percent=self._number(data.get("local_mem_percent")),
                    peer_mem_percent=self._number(data.get("peer_mem_percent")),
                    local_tx_des_free_cnt=data.get("local_tx_des_free_cnt"),
                    peer_tx_des_free_cnt=data.get("peer_tx_des_free_cnt"),
                    local_tx=data.get("local_tx"),
                    peer_tx=data.get("peer_tx"),
                    local_rx=data.get("local_rx"),
                    peer_rx=data.get("peer_rx"),
                    local_retry=data.get("local_retry"),
                    peer_retry=data.get("peer_retry"),
                    local_err=data.get("local_err"),
                    peer_err=data.get("peer_err"),
                    local_tx_garp=data.get("local_tx_garp"),
                    peer_rx_garp=data.get("peer_rx_garp"),
                    local_tx_mul_join=data.get("local_tx_mul_join"),
                    peer_rx_mul_join=data.get("peer_rx_mul_join"),
                    match_method=str(data.get("peer_match_rule") or data.get("peer_resolve_source") or "") or None,
                    **self._identity_payload(data, location),
                    warning=None if peer_name else "Peer AP 未匹配",
                    counter_samples=data.get("counter_samples", {}),
                    **{field + "_delta": data.get(field + "_delta") for field in METRIC_FIELDS["counters"]},
                )
            )
        return MeshLinkPageDTO(
            items=items, total=total, page=current, page_size=size, zero_link_count=zero_count,
            downsampled=bool(
                (metric_group and not nearest_time and total > len(items))
                or (raw_samples and not raw_sample_complete)
            ),
            query_duration_ms=round((perf_counter() - started) * 1000, 2),
            query_kind=("raw_samples" if raw_samples else "nearest" if nearest_time else "metric" if metric_group else "page"),
            sql_query_count=sql_query_count,
            raw_sample_complete=raw_sample_complete,
            raw_sample_version=_RAW_SAMPLE_VERSION if raw_samples else None,
            raw_context_count=raw_context_count,
            coverage_time_from=time_from or None,
            coverage_time_to=time_to or None,
            sql_query_ranges=sql_query_ranges,
            query_id=query_id,
            operation_id=operation_id or None,
        )

    @staticmethod
    def _link_page_joins_are_unique(conn: sqlite3.Connection) -> bool:
        # A missing/weak legacy key could multiply rows before ranking, so
        # in that schema retain the original wide JOIN and its paging behavior.
        # INTEGER PRIMARY KEY with no separate PK index identifies rowid.
        for table in ("mesh_links", "samples", "source_files"):
            primary, integer_id = conn.execute(
                """
                SELECT COUNT(*) FILTER (WHERE pk > 0),
                       COUNT(*) FILTER (WHERE name='id' AND UPPER(type)='INTEGER' AND pk=1)
                FROM pragma_table_info(?)
                WHERE NOT EXISTS (SELECT 1 FROM pragma_index_list(?) WHERE origin='pk')
                """,
                (table, table),
            ).fetchone()
            if (primary, integer_id) != (1, 1):
                return False
        return True

    @staticmethod
    def _raw_context_rows(conn: sqlite3.Connection, target_rows: list[dict[str, Any]], start: str) -> list[dict[str, Any]]:
        """Read one predecessor per raw link identity with one bounded SQL scan.

        The predecessor deliberately ignores the visible AP/role filters.  It is
        computation-only context: a role/AP transition immediately before a
        requested interval must remain visible to the continuity calculator, but
        must never be displayed or counted as part of the requested coverage.
        """
        if not target_rows or not start:
            return []
        identities = {monitor_identity(row) for row in target_rows}
        source_ids = sorted({row.get("source_file_id") for row in target_rows if row.get("source_file_id") is not None})
        radios = sorted({row.get("radio") for row in target_rows if row.get("radio") is not None})
        if len(source_ids) != 1 or not radios:
            return []
        placeholders = ",".join("?" for _ in radios)
        rows = conn.execute(
            f"""
            SELECT * FROM mesh_links
            WHERE source_file_id = ?
              AND radio IN ({placeholders})
              AND sample_time < ?
            ORDER BY sample_time DESC, id DESC
            """,
            (source_ids[0], *radios, start),
        )
        selected: dict[tuple, dict[str, Any]] = {}
        for item in rows:
            data = dict(item)
            identity = monitor_identity(data)
            if identity in identities and identity not in selected:
                selected[identity] = data
                if len(selected) == len(identities):
                    break
        return sorted(selected.values(), key=lambda item: (str(item.get("sample_time") or ""), int(item.get("id") or 0)))

    @staticmethod
    def _nearest_counter_context(conn, target, time_from, time_to, raw_path):
        """Read bounded physical history and the actual preceding role lane.

        AP filters select the target only; they must not hide an intervening
        ACTIVE switch or role transition when calculating its counter interval.
        """
        identity_fields = (
            "source_file_id", "radio", "peer_mac_normalized", "establish_time",
            "peer_radio_mac", "peer_radio_label", "peer_ap_mac",
        )
        identity_where = " AND ".join(f"{field} IS ?" for field in identity_fields)
        before_where = "sample_time <= ? AND (sample_time < ? OR (sample_time = ? AND id < ?))"
        before_values = (target["sample_time"], target["sample_time"], target["sample_time"], target["id"])
        history = [dict(item) for item in conn.execute(
            f"SELECT * FROM mesh_links WHERE {identity_where} AND {before_where} "
            "AND sample_time >= ? ORDER BY sample_time DESC, id DESC LIMIT 102",
            (*(target.get(field) for field in identity_fields), *before_values, time_from),
        )]
        previous_lane = conn.execute(
            "SELECT * FROM mesh_links WHERE source_file_id = ? AND radio IS ? "
            f"AND link_state = ? AND {before_where} AND sample_time >= ? "
            "ORDER BY sample_time DESC, id DESC LIMIT 1",
            (target["source_file_id"], target["radio"], target["link_state"], *before_values, time_from),
        ).fetchone()
        if previous_lane is not None and monitor_identity(dict(previous_lane)) != monitor_identity(target):
            history.append(dict(previous_lane))
        if history and raw_path is not None and raw_path.is_file():
            stat = raw_path.stat()
            start = min(item["sample_time"] for item in history)
            with _ZERO_READ_LOCK:
                # Reuse the stable viewport cache across pointer selections.
                zeros = _zero_window(str(raw_path), stat.st_mtime_ns, stat.st_size, time_from, time_to, target["radio"])
            latest_zero = None
            for record in zeros:
                stamp = record.sample_time.isoformat(sep=" ", timespec="milliseconds")
                if not start <= stamp <= target["sample_time"]:
                    continue
                if latest_zero is None or stamp > latest_zero["sample_time"]:
                    latest_zero = {"id": -record.source_line_number, "sample_time": stamp,
                                   "source_file_id": target["source_file_id"], "radio": record.radio,
                                   "link_state": "UNCONNECTED", "link_count": 0}
            if latest_zero is not None:
                history.append(latest_zero)
        history.append(target)
        history.sort(key=lambda item: (item["sample_time"], item["id"]))
        enriched, *_ = select_monitor_rows(history, "counters", time_from, target["sample_time"], 2000)
        return next(item for item in enriched if item["id"] == target["id"])

    def list_active_build_order(
        self,
        site_id: str,
        session_id: str,
        *,
        radio: int | None = None,
        radios: list[int] | None = None,
        peer: str = "",
        station: str = "",
        build_result: str = "",
        build_results: list[str] | None = None,
        pingpong_only: bool = False,
        time_from: str = "",
        time_to: str = "",
        page: int = 1,
        page_size: int = 100,
        sort_order: str = "desc",
        include_zero: bool = False,
        exclude_depot: bool = False,
        exclude_parking: bool = False,
        link_role: str = "",
        trace: bool = False,
        operation_id: str = "",
    ) -> MeshActiveBuildOrderPageDTO:
        started = perf_counter()
        query_id = str(uuid4()) if trace else None
        sql_query_count = 0

        def trace_sql(statement: str) -> None:
            nonlocal sql_query_count
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                sql_query_count += 1

        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshActiveBuildOrderPageDTO(
                page=page,
                page_size=page_size,
                query_duration_ms=round((perf_counter() - started) * 1000, 2) if trace else 0,
                query_kind="active_build_order" if trace else "",
                sql_query_count=sql_query_count,
                query_id=query_id,
                operation_id=operation_id or None,
            )
        try:
            time_from = datetime.fromisoformat(time_from).isoformat(sep=" ", timespec="milliseconds") if time_from else ""
            time_to = datetime.fromisoformat(time_to).isoformat(sep=" ", timespec="milliseconds") if time_to else ""
            if time_from and time_to and time_from > time_to:
                raise ValueError("reversed")
        except ValueError as exc:
            raise MeshAnalysisQueryError("监控时间范围无效") from exc
        rows = self._build_rows_with_trace(context, trace_sql if trace else None)
        ap_map = self._ap_map(site_id)
        items: list[MeshActiveBuildOrderDTO] = []
        peer_needle = peer.casefold().strip()
        peer_mac_key = self._mac_key(peer)
        peer_is_mac = len(peer_mac_key) == 12 and all(character in "0123456789abcdefABCDEF:-. " for character in peer)
        station_needle = station.casefold().strip()
        result_needle = build_result.casefold().strip()
        selected_radios = {int(value) for value in (radios or [])}
        selected_results = {str(value).casefold().strip() for value in (build_results or []) if str(value).strip()}
        excluded_macs = {self._mac_key(location.mac) for location in ap_map.values()
                         if (exclude_depot and location.station_type == "DEPOT")
                         or (exclude_parking and location.station_type == "PARKING")}
        for row in rows:
            if link_role and link_role.upper() != "ACTIVE":
                continue
            location = self._locate_ap(ap_map, row)
            if self._mac_key(self._resolved_ap_mac(row, location) or "") in excluded_macs:
                continue
            peer_text = " ".join(
                str(row.get(key) or "")
                for key in ("active_peer_mac", "peer_ap_name", "peer_ap_mac", "peer_radio", "peer_radio_mac")
            ).casefold()
            resolved_station = self._resolved_location_value(row, location, "station") or ""
            start_time = str(row.get("build_start_time") or "")
            end_time = str(row.get("build_end_time") or "")
            if selected_radios and self._int(row.get("radio")) not in selected_radios:
                continue
            if not selected_radios and radio is not None and self._int(row.get("radio")) != int(radio):
                continue
            if peer_needle and (peer_mac_key not in {self._mac_key(row.get(key)) for key in ("active_peer_mac", "peer_ap_mac", "peer_radio_mac")} if peer_is_mac else peer_needle not in peer_text):
                continue
            if station_needle and station_needle not in f"{resolved_station} {location.section}".casefold():
                continue
            if selected_results and str(row.get("build_result") or "").casefold() not in selected_results:
                continue
            if not selected_results and result_needle and result_needle != str(row.get("build_result") or "").casefold():
                continue
            if pingpong_only and not bool(row.get("is_ap_return_event") or row.get("is_pingpong_abnormal")):
                continue
            if time_from and end_time < time_from:
                continue
            if time_to and start_time > time_to:
                continue
            items.append(
                MeshActiveBuildOrderDTO(
                    sequence=int(row.get("sequence") or 0),
                    source_file_id=context.source_id,
                    anchor_link_id=self._int(row.get("anchor_link_id")),
                    local_radio=self._int(row.get("radio")),
                    peer_mac_raw=str(row.get("peer_mac_raw") or ""),
                    active_peer_mac=str(row.get("active_peer_mac") or ""),
                    peer_ap_name=self._resolved_ap_name(row, location),
                    peer_ap_mac=self._resolved_ap_mac(row, location),
                    peer_radio=str(row.get("peer_radio") or "") or None,
                    peer_radio_mac=str(row.get("peer_radio_mac") or "") or None,
                    **self._identity_payload(row, location),
                    station=resolved_station or None,
                    section=self._resolved_location_value(row, location, "section"),
                    mileage=self._resolved_location_value(row, location, "mileage"),
                    line_side=self._resolved_location_value(row, location, "line_side"),
                    first_sample_time=str(row.get("first_sample_time") or start_time) or None,
                    build_start_time=start_time,
                    build_end_time=end_time,
                    main_link_duration_seconds=self._number(row.get("main_link_duration_seconds")),
                    reported_duration_seconds=self._number(row.get("reported_duration_seconds")),
                    sample_count=int(row.get("sample_count") or 0),
                    avg_mr_rssi=self._number(row.get("avg_mr_rssi")),
                    min_mr_rssi=self._number(row.get("min_mr_rssi")),
                    max_mr_rssi=self._number(row.get("max_mr_rssi")),
                    p10_mr_rssi=self._number(row.get("p10_mr_rssi")),
                    avg_tx_busy=self._number(row.get("avg_tx_busy")),
                    avg_rx_busy=self._number(row.get("avg_rx_busy")),
                    avg_peer_tx_busy=self._number(row.get("avg_peer_tx_busy")),
                    avg_peer_rx_busy=self._number(row.get("avg_peer_rx_busy")),
                    link_time_window=self._int(row.get("link_time_window")),
                    link_switch_threshold=self._int(row.get("link_switch_threshold")),
                    link_hold_rssi=self._int(row.get("link_hold_rssi")),
                    link_establish_threshold=self._int(row.get("link_establish_threshold")),
                    link_establish_rssi=self._int(row.get("link_establish_rssi")),
                    link_establishment_accepted=bool(row.get("link_establishment_accepted")),
                    link_establishment_signal=self._number(row.get("link_establishment_signal")),
                    link_establishment_reason=str(row.get("link_establishment_reason") or ""),
                    main_link_switch_time_ms=self._int(row.get("main_link_switch_time_ms")),
                    short_link_tolerance_ms=self._int(row.get("short_link_tolerance_ms")),
                    pingpong_tolerance_ms=self._int(row.get("pingpong_tolerance_ms")),
                    pingpong_return_window_ms=self._int(row.get("pingpong_return_window_ms")),
                    short_threshold_seconds=self._number(row.get("short_threshold_seconds")),
                    min_normal_sample_count=self._int(row.get("min_normal_sample_count")),
                    build_result=str(row.get("build_result") or ""),
                    judge_reason=str(row.get("judge_reason") or ""),
                    is_same_physical_ap_radio_switch=bool(row.get("is_same_physical_ap_radio_switch")),
                    physical_ap_key=str(row.get("physical_ap_key") or ""),
                    is_ap_return_event=bool(row.get("is_ap_return_event")),
                    is_pingpong_abnormal=bool(row.get("is_pingpong_abnormal")),
                    pingpong_type=str(row.get("pingpong_type") or ""),
                    pingpong_group_id=str(row.get("pingpong_group_id") or ""),
                    pingpong_return_duration_ms=self._int(row.get("pingpong_return_duration_ms")),
                    middle_ap_dwell_ms=self._int(row.get("middle_ap_dwell_ms")),
                    previous_ap=str(row.get("previous_ap") or ""),
                    middle_ap=str(row.get("middle_ap") or ""),
                    return_ap=str(row.get("return_ap") or ""),
                    pingpong_judgment_reason=str(row.get("pingpong_judgment_reason") or ""),
                    source_file=str(row.get("source_file") or context.source.get("archived_filename") or ""),
                )
            )
        if include_zero and not pingpong_only and (not selected_results or "unconnected" in selected_results) and (not result_needle or result_needle == "unconnected"):
            if context.raw_path is None or not context.raw_path.is_file():
                raise MeshAnalysisQueryError("原始日志不可用，无法查询 LinkCnt=0")
            try:
                zero_start = datetime.fromisoformat(time_from).isoformat(sep=" ", timespec="milliseconds") if time_from else ""
                zero_end = datetime.fromisoformat(time_to).isoformat(sep=" ", timespec="milliseconds") if time_to else ""
                if zero_start and zero_end and zero_start > zero_end:
                    raise ValueError("reversed")
            except ValueError as exc:
                raise MeshAnalysisQueryError("监控时间范围无效") from exc
            stat = context.raw_path.stat()
            with _ZERO_READ_LOCK:
                observations = _zero_window(str(context.raw_path), stat.st_mtime_ns, stat.st_size, zero_start, zero_end, radio if not selected_radios else None)
            for record in observations:
                if selected_radios and record.radio not in selected_radios:
                    continue
                data = {"peer_mac_raw": record.peer_mac_raw, "peer_mac_normalized": record.peer_mac_normalized}
                location = self._locate_ap(ap_map, data)
                ap_mac = self._resolved_ap_mac(data, location)
                name = self._resolved_ap_name(data, location)
                resolved_station = self._resolved_location_value(data, location, "station") or ""
                if self._mac_key(ap_mac or "") in excluded_macs:
                    continue
                if peer_needle and (peer_mac_key not in {self._mac_key(value) for value in (record.peer_mac_raw, record.peer_mac_normalized, ap_mac)} if peer_is_mac else peer_needle not in f"{record.peer_mac_raw} {record.peer_mac_normalized} {ap_mac or ''} {name or ''}".casefold()):
                    continue
                if station_needle and station_needle not in f"{resolved_station} {location.section}".casefold():
                    continue
                stamp = record.sample_time.isoformat(sep=" ", timespec="milliseconds")
                items.append(MeshActiveBuildOrderDTO(
                    sequence=-record.source_line_number, source_file_id=context.source_id,
                    link_count=0, observation_time=stamp, local_radio=record.radio,
                    peer_mac_raw=record.peer_mac_raw, active_peer_mac=record.peer_mac_normalized or "",
                    peer_ap_name=name, peer_ap_mac=ap_mac, station=resolved_station or None,
                    section=self._resolved_location_value(data, location, "section"),
                    build_start_time="", build_end_time="", first_sample_time=stamp,
                    sample_count=1, build_result="UNCONNECTED", judge_reason="采样时 LinkCnt=0，未形成有效链路",
                ))
        items.sort(
            key=lambda item: (item.observation_time or item.build_start_time, item.sequence),
            reverse=sort_order.lower() != "asc",
        )
        current, size = self._page(page, page_size)
        start = (current - 1) * size
        return MeshActiveBuildOrderPageDTO(
            items=items[start : start + size],
            total=len(items),
            page=current,
            page_size=size,
            query_duration_ms=round((perf_counter() - started) * 1000, 2) if trace else 0,
            query_kind="active_build_order" if trace else "",
            sql_query_count=sql_query_count,
            query_id=query_id,
            operation_id=operation_id or None,
        )

    def get_link_timeline(self, site_id: str, session_id: str, *, time_from: str = "", time_to: str = "", limit: int = 2_000) -> MeshTimelineDTO:
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshTimelineDTO()
        clauses, values = self._time_clauses("start_time", "end_time", time_from, time_to)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        with closing(self._connect_readonly(context.detail_db)) as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM active_segments {where}", values).fetchone()[0] or 0)
            rows = conn.execute(f"SELECT * FROM active_segments {where} ORDER BY start_time, id LIMIT ?", (*values, min(max(limit, 1), 5_000))).fetchall()
            link_columns = self._table_columns(conn, "mesh_links")
            optional_aggregates = ", ".join(
                (
                    f"MAX({column}) AS {column}"
                    if column in link_columns
                    else f"NULL AS {column}"
                )
                for column in (
                    "peer_match_confidence",
                    "peer_identity_status",
                    "peer_identity_source",
                    "peer_identity_reason",
                )
            )
            peer_rows = conn.execute(
                f"""
                SELECT peer_mac_normalized,
                       MAX(peer_ap_name) AS peer_ap_name,
                       MAX(peer_ap_mac) AS peer_ap_mac,
                       MAX(peer_site) AS peer_site,
                       MAX(peer_match_rule) AS peer_match_rule,
                       MAX(peer_resolve_source) AS peer_resolve_source,
                       {optional_aggregates}
                FROM mesh_links
                WHERE COALESCE(peer_mac_normalized, '') != ''
                GROUP BY peer_mac_normalized
                """
            ).fetchall()
        ap_map = self._ap_map(site_id)
        peer_map = {
            self._mac_key(row["peer_mac_normalized"]): dict(row)
            for row in peer_rows
        }
        items = []
        for row in rows:
            data = dict(row)
            mapped = peer_map.get(
                self._mac_key(
                    data.get("peer_mac_normalized") or data.get("peer_mac")
                ),
                {},
            )
            identity_data = {**data, **mapped}
            location = self._locate_ap(ap_map, identity_data)
            items.append(
                MeshLinkTimelineDTO(
                    segment_id=int(data["id"]),
                    start_time=str(data.get("start_time") or ""),
                    end_time=str(data.get("end_time") or ""),
                    duration_seconds=self._number(data.get("duration_sec")),
                    peer_ap_name=self._resolved_ap_name(identity_data, location),
                    peer_ap_mac=self._resolved_ap_mac(identity_data, location),
                    **self._identity_payload(identity_data, location),
                    local_radio=data.get("radio"),
                    rssi_min=self._number(data.get("min_rssi")),
                    rssi_avg=self._number(data.get("avg_rssi")),
                    rssi_max=self._number(data.get("max_rssi")),
                    station=self._resolved_location_value(identity_data, location, "station"),
                    section=self._resolved_location_value(identity_data, location, "section"),
                    mileage=self._resolved_location_value(identity_data, location, "mileage"),
                    line_side=self._resolved_location_value(identity_data, location, "line_side"),
                    event_type=str(data.get("event_type") or "") or None,
                )
            )
        return MeshTimelineDTO(items=items, total=total)

    def list_switch_events(
        self,
        site_id: str,
        session_id: str,
        *,
        event_type: str = "",
        radio: int | None = None,
        radios: list[int] | None = None,
        switch_result: str = "",
        switch_results: list[str] | None = None,
        pingpong_only: bool = False,
        time_from: str = "",
        time_to: str = "",
        page: int = 1,
        page_size: int = 100,
    ) -> MeshSwitchEventPageDTO:
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshSwitchEventPageDTO(page=page, page_size=page_size)
        try:
            analysis_params = load_site_mesh_analysis_params(self.paths, context.site_id)
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            analysis_params = mesh_analysis_params_from_json("{}")
        short_threshold_ms = int(analysis_params.short_link_threshold_ms)
        pingpong_window_ms = int(analysis_params.effective_pingpong_return_window_ms)
        clauses: list[str] = ["se.source_file_id = ?"]
        values: list[Any] = [context.detail_source_id]
        segment_duration_expr = """
            (SELECT seg.duration_sec
             FROM active_segments seg
             WHERE seg.source_file_id = se.source_file_id
               AND seg.radio = se.radio
               AND seg.start_time = COALESCE(NULLIF(se.current_sample_time, ''), se.event_time)
             ORDER BY seg.id ASC
             LIMIT 1)
        """
        pingpong_expr = """
            EXISTS (
                SELECT 1
                FROM switch_events next_event
                WHERE next_event.source_file_id = se.source_file_id
                  AND next_event.radio = se.radio
                  AND next_event.event_time > se.event_time
                  AND (julianday(next_event.event_time) - julianday(se.event_time)) * 86400000.0 <= ?
                  AND COALESCE(next_event.from_peer_mac, '') = COALESCE(se.to_peer_mac, '')
                  AND COALESCE(next_event.to_peer_mac, '') = COALESCE(se.from_peer_mac, '')
            )
        """
        if event_type:
            clauses.append("se.event_type = ?")
            values.append(event_type)
        selected_radios = {int(value) for value in (radios or [])}
        if selected_radios:
            placeholders = ", ".join("?" for _ in selected_radios)
            clauses.append(f"se.radio IN ({placeholders})")
            values.extend(sorted(selected_radios))
        elif radio is not None:
            clauses.append("se.radio = ?")
            values.append(int(radio))
        if time_from:
            clauses.append("se.event_time >= ?")
            values.append(time_from)
        if time_to:
            clauses.append("se.event_time <= ?")
            values.append(time_to)
        selected_results = {str(value).casefold().strip() for value in (switch_results or []) if str(value).strip()}
        if not selected_results and switch_result:
            selected_results = {switch_result.casefold().strip()}
        if pingpong_only:
            selected_results.add("pingpong")
        invalid_results = selected_results - {"normal", "short", "pingpong"}
        if invalid_results:
            # Do not silently broaden a malformed multi-select into an unfiltered query.
            clauses.append("1 = 0")
            selected_results.clear()
        if selected_results and selected_results != {"normal", "short", "pingpong"}:
            result_clauses: list[str] = []
            result_values: list[Any] = []
            if "normal" in selected_results:
                result_clauses.append(f"({segment_duration_expr} IS NOT NULL AND ({segment_duration_expr} * 1000.0) >= ?)")
                result_values.append(short_threshold_ms)
            if "short" in selected_results:
                result_clauses.append(f"({segment_duration_expr} IS NOT NULL AND ({segment_duration_expr} * 1000.0) < ?)")
                result_values.append(short_threshold_ms)
            if "pingpong" in selected_results:
                result_clauses.append(pingpong_expr)
                result_values.append(pingpong_window_ms)
            if result_clauses:
                clauses.append("(" + " OR ".join(result_clauses) + ")")
                values.extend(result_values)
        where = "WHERE " + " AND ".join(clauses)
        current, size = self._page(page, page_size)
        offset = (current - 1) * size
        with closing(self._connect_readonly(context.detail_db)) as conn:
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM switch_events se {where}",
                    values,
                ).fetchone()[0]
                or 0
            )
            select_values: list[Any] = [pingpong_window_ms, *values, size, offset]
            rows = conn.execute(
                f"""
                SELECT se.*,
                       {segment_duration_expr} AS derived_duration_seconds,
                       {pingpong_expr} AS derived_is_pingpong
                FROM switch_events se
                {where}
                ORDER BY se.event_time, se.id
                LIMIT ? OFFSET ?
                """,
                select_values,
            ).fetchall()
            link_columns = self._table_columns(conn, "mesh_links")
            peer_identity_select = ", ".join(
                (
                    f"MAX({column}) AS {alias}"
                    if column in link_columns
                    else f"NULL AS {alias}"
                )
                for column, alias in (
                    ("peer_mac_raw", "peer_mac_raw"),
                    ("peer_radio_mac", "peer_radio_mac"),
                    ("peer_match_rule", "peer_match_rule"),
                    ("peer_match_confidence", "peer_match_confidence"),
                    ("peer_resolve_source", "peer_resolve_source"),
                    ("peer_identity_status", "peer_identity_status"),
                    ("peer_identity_source", "peer_identity_source"),
                    ("peer_identity_reason", "peer_identity_reason"),
                )
            )
            page_peer_keys = sorted(
                {
                    self._mac_key(value)
                    for row in rows
                    for value in (row["from_peer_mac"], row["to_peer_mac"])
                    if self._mac_key(value)
                }
            )
            if page_peer_keys:
                placeholders = ", ".join("?" for _ in page_peer_keys)
                peer_rows = conn.execute(
                    f"""
                    SELECT peer_mac_normalized, MAX(peer_ap_name) AS peer_ap_name, MAX(peer_ap_mac) AS peer_ap_mac,
                           MAX(peer_site) AS peer_site, {peer_identity_select}
                    FROM mesh_links
                    WHERE source_file_id = ? AND peer_mac_normalized IN ({placeholders})
                    GROUP BY peer_mac_normalized
                    """,
                    (context.detail_source_id, *page_peer_keys),
                ).fetchall()
            else:
                peer_rows = []
        ap_map = self._ap_map(site_id)
        peer_map = {self._mac_key(row["peer_mac_normalized"]): dict(row) for row in peer_rows}
        items: list[MeshSwitchEventDTO] = []
        for row in rows:
            data = dict(row)
            details = self._json_object(data.get("details_json"))
            duration_seconds = self._number(data.get("derived_duration_seconds"))
            derived_result = (
                "short"
                if duration_seconds is not None and duration_seconds * 1000 < short_threshold_ms
                else "normal"
                if duration_seconds is not None
                else ""
            )
            derived_pingpong = bool(data.get("derived_is_pingpong"))
            from_peer = peer_map.get(self._mac_key(data.get("from_peer_mac")), {})
            to_peer = peer_map.get(self._mac_key(data.get("to_peer_mac")), {})
            from_peer["peer_mac_normalized"] = data.get("from_peer_mac")
            to_peer["peer_mac_normalized"] = data.get("to_peer_mac")
            from_location = self._locate_ap(ap_map, from_peer)
            to_location = self._locate_ap(ap_map, to_peer)
            from_identity = self._identity_payload(from_peer, from_location)
            to_identity = self._identity_payload(to_peer, to_location)
            items.append(
                MeshSwitchEventDTO(
                    event_id=int(data["id"]),
                    timestamp=str(data.get("event_time") or "") or None,
                    event_type=str(data.get("event_type") or ""),
                    mr_name=context.mr_name,
                    local_radio=data.get("radio"),
                    from_peer_mac=str(data.get("from_peer_mac") or "") or None,
                    to_peer_mac=str(data.get("to_peer_mac") or "") or None,
                    from_ap_name=self._resolved_ap_name(from_peer, from_location),
                    to_ap_name=self._resolved_ap_name(to_peer, to_location),
                    before_rssi=self._number(details.get("from_local_rssi")),
                    after_rssi=self._number(details.get("to_local_rssi")),
                    duration_ms=data.get("observed_window_ms"),
                    new_active_duration_ms=(
                        int(round(duration_seconds * 1000))
                        if duration_seconds is not None
                        else None
                    ),
                    stability_threshold_ms=short_threshold_ms,
                    switch_result=derived_result,
                    is_short_link=derived_result == "short",
                    is_pingpong=derived_pingpong,
                    station=self._resolved_location_value(to_peer, to_location, "station"),
                    section=self._resolved_location_value(to_peer, to_location, "section"),
                    from_identity_status=str(from_identity["identity_status"]),
                    from_identity_source=from_identity["identity_source"],
                    from_identity_reason=from_identity["identity_reason"],
                    to_identity_status=str(to_identity["identity_status"]),
                    to_identity_source=to_identity["identity_source"],
                    to_identity_reason=to_identity["identity_reason"],
                )
            )
        return MeshSwitchEventPageDTO(items=items, total=total, page=current, page_size=size)

    def get_rssi_statistics(
        self,
        site_id: str,
        session_id: str,
        *,
        time_from: str = "",
        time_to: str = "",
        max_points: int = 1_000,
    ) -> MeshRssiDTO:
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshRssiDTO(statistics=MeshRssiStatisticsDTO())
        max_points = min(max(int(max_points), 10), 2_000)
        clauses: list[str] = []
        values: list[Any] = []
        if time_from:
            clauses.append("sample_time >= ?")
            values.append(time_from)
        if time_to:
            clauses.append("sample_time <= ?")
            values.append(time_to)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        ap_map = self._ap_map(site_id)
        with closing(self._connect_readonly(context.detail_db)) as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM active_points {where}", values).fetchone()[0] or 0)
            missing = int(conn.execute(f"SELECT COUNT(*) FROM active_points {where} {'AND' if where else 'WHERE'} local_rssi_db IS NULL", values).fetchone()[0] or 0)
            zero_count = int(conn.execute(f"SELECT COUNT(*) FROM active_points {where} {'AND' if where else 'WHERE'} local_rssi_db = 0", values).fetchone()[0] or 0)
            valid_where = f"{where} {'AND' if where else 'WHERE'} local_rssi_db IS NOT NULL AND local_rssi_db != 0"
            latest = conn.execute(f"SELECT local_rssi_db FROM active_points {valid_where} ORDER BY sample_time DESC, id DESC LIMIT 1", values).fetchone()
            stat_row = conn.execute(
                f"""
                SELECT COUNT(*) AS sample_count,
                       AVG(local_rssi_db) AS avg_rssi,
                       MIN(local_rssi_db) AS min_rssi,
                       MAX(local_rssi_db) AS max_rssi,
                       SUM(CASE WHEN local_rssi_db < 25 THEN 1 ELSE 0 END) AS low_rssi_count,
                       SUM(CASE WHEN local_rssi_db < 20 THEN 1 ELSE 0 END) AS severe_low_rssi_count
                FROM active_points {valid_where}
                """,
                values,
            ).fetchone()
            step = max(1, (total + max_points - 1) // max_points)
            link_columns = self._table_columns(conn, "mesh_links")
            identity_select = ", ".join(
                (
                    f"(SELECT {column} FROM mesh_links ml WHERE ml.id = ap.link_id) AS {column}"
                    if column in link_columns
                    else f"NULL AS {column}"
                )
                for column in (
                    "peer_match_rule",
                    "peer_match_confidence",
                    "peer_resolve_source",
                    "peer_identity_status",
                    "peer_identity_source",
                    "peer_identity_reason",
                )
            )
            point_rows = conn.execute(
                f"""
                WITH ordered AS (
                    SELECT ap.sample_time,
                           COALESCE(NULLIF(ap.peer_ap_name, ''),
                                    (SELECT peer_ap_name FROM mesh_links ml WHERE ml.id = ap.link_id)) AS peer_ap_name,
                           (SELECT peer_ap_mac FROM mesh_links ml WHERE ml.id = ap.link_id) AS peer_ap_mac,
                           (SELECT peer_mac_normalized FROM mesh_links ml WHERE ml.id = ap.link_id) AS peer_mac_normalized,
                           (SELECT peer_radio_mac FROM mesh_links ml WHERE ml.id = ap.link_id) AS peer_radio_mac,
                           ap.local_rssi_db,
                           ap.radio, {identity_select},
                           ROW_NUMBER() OVER (ORDER BY sample_time, id) AS rn
                    FROM active_points ap {where}
                )
                SELECT * FROM ordered WHERE ((rn - 1) % ?) = 0 ORDER BY sample_time LIMIT ?
                """,
                (*values, step, max_points),
            ).fetchall()
        data = dict(stat_row) if stat_row else {}
        statistics = MeshRssiStatisticsDTO(
            min_rssi=self._number(data.get("min_rssi")),
            max_rssi=self._number(data.get("max_rssi")),
            avg_rssi=self._number(data.get("avg_rssi")),
            latest_rssi=self._number(latest[0]) if latest else None,
            sample_count=int(data.get("sample_count") or 0),
            missing_sample_count=missing,
            zero_sample_count=zero_count,
            low_rssi_count=int(data.get("low_rssi_count") or 0),
            severe_low_rssi_count=int(data.get("severe_low_rssi_count") or 0),
        )
        points = []
        for row in point_rows:
            data = dict(row)
            location = self._locate_ap(ap_map, data)
            points.append(
                MeshRssiPointDTO(
                    timestamp=str(data["sample_time"]),
                    value=self._number(data["local_rssi_db"]),
                    peer_ap_name=self._resolved_ap_name(data, location),
                    peer_ap_mac=self._resolved_ap_mac(data, location),
                    local_radio=data["radio"],
                    **self._identity_payload(data, location),
                )
            )
        return MeshRssiDTO(statistics=statistics, points=points, downsampled=step > 1, total_points=total)

    def get_channel_busy(
        self,
        site_id: str,
        session_id: str,
        *,
        time_from: str = "",
        time_to: str = "",
        max_points: int = 1_000,
    ) -> MeshChannelBusyPageDTO:
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshChannelBusyPageDTO()
        max_points = min(max(int(max_points), 10), 2_000)
        clauses = ["(local_tx_busy IS NOT NULL OR local_rx_busy IS NOT NULL)"]
        values: list[Any] = []
        if time_from:
            clauses.append("sample_time >= ?")
            values.append(time_from)
        if time_to:
            clauses.append("sample_time <= ?")
            values.append(time_to)
        where = "WHERE " + " AND ".join(clauses)
        ap_map = self._ap_map(site_id)
        with closing(self._connect_readonly(context.detail_db)) as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM active_points {where}", values).fetchone()[0] or 0)
            step = max(1, (total + max_points - 1) // max_points)
            rows = conn.execute(
                f"""
                WITH ordered AS (
                    SELECT sample_time, radio, local_tx_busy, local_rx_busy,
                           COALESCE(NULLIF(ap.peer_ap_name, ''),
                                    (SELECT peer_ap_name FROM mesh_links ml WHERE ml.id = ap.link_id)) AS peer_ap_name,
                           COALESCE(NULLIF(ap.peer_site, ''),
                                    (SELECT peer_site FROM mesh_links ml WHERE ml.id = ap.link_id)) AS peer_site,
                           (SELECT peer_ap_mac FROM mesh_links ml WHERE ml.id = ap.link_id) AS peer_ap_mac,
                           (SELECT peer_mac_normalized FROM mesh_links ml WHERE ml.id = ap.link_id) AS peer_mac_normalized,
                           (SELECT peer_radio_mac FROM mesh_links ml WHERE ml.id = ap.link_id) AS peer_radio_mac,
                           ROW_NUMBER() OVER (ORDER BY sample_time, id) AS rn
                    FROM active_points ap {where}
                )
                SELECT * FROM ordered WHERE ((rn - 1) % ?) = 0 ORDER BY sample_time LIMIT ?
                """,
                (*values, step, max_points),
            ).fetchall()
        items = []
        for row in rows:
            data = dict(row)
            location = self._locate_ap(ap_map, data)
            items.append(
                MeshChannelBusyDTO(
                    timestamp=str(data["sample_time"]),
                    local_radio=data["radio"],
                    tx_busy=self._number(data["local_tx_busy"]),
                    rx_busy=self._number(data["local_rx_busy"]),
                    peer_ap_name=self._resolved_ap_name(data, location),
                    peer_ap_mac=self._resolved_ap_mac(data, location),
                    station=self._resolved_location_value(data, location, "station"),
                    section=self._resolved_location_value(data, location, "section"),
                    **self._identity_payload(data, location),
                )
            )
        return MeshChannelBusyPageDTO(items=items, total=total, downsampled=step > 1)

    def get_active_path_chart(
        self,
        site_id: str,
        session_id: str,
        *,
        radio: int | None = None,
        time_from: str = "",
        time_to: str = "",
        view_mode: str | None = None,
        resolution_mode: str = "overview",
        max_points: int = 1_000,
        include_peer: bool = True,
        include_standby_context: bool = True,
        include_events: bool = True,
        include_station_band: bool = True,
    ) -> MeshPathChartDTO:
        started = perf_counter()
        self._validate_chart_time_range(time_from, time_to)
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            resolved_view_mode = (
                view_mode
                or self._resolve_chart_view_mode(None, time_from, time_to, None, None)
            )
            return MeshPathChartDTO(
                mode="active_path",
                view_mode=resolved_view_mode,
                resolution_mode=resolution_mode,
                requested_time_from=time_from or None,
                requested_time_to=time_to or None,
            )
        repository = self._chart_repository(context)
        source_row_budget = min(
            _MAX_CHART_SOURCE_ROWS,
            max(2_000, min(max(int(max_points), 10), _MAX_CHART_RENDER_POINTS) * 8),
        )
        payload = repository.query_active_link_chart_segments(
            source_file_id=context.detail_source_id,
            radio=radio,
            time_from=time_from,
            time_to=time_to,
            max_rows=source_row_budget,
            max_events=_MAX_CHART_EVENTS if include_events else 0,
        )
        result = self._chart_dto(
            site_id,
            context,
            payload,
            mode="active_path",
            max_points=max_points,
            time_from=time_from,
            time_to=time_to,
            view_mode=view_mode,
            include_peer=include_peer,
            include_standby_context=include_standby_context,
            include_events=include_events,
            include_station_band=include_station_band,
        )
        if resolution_mode == "full":
            line_payload = repository.query_active_rssi_line(
                source_file_id=context.detail_source_id,
                radio=radio,
                time_from=time_from,
                time_to=time_to,
            )
            result = result.model_copy(
                update={
                    "resolution_mode": "full",
                    "rssi_line": self._full_rssi_line_dto(line_payload),
                }
            )
        else:
            result = result.model_copy(update={"resolution_mode": resolution_mode})
        return self._with_chart_metrics(result, started)

    @classmethod
    def _full_rssi_line_dto(cls, payload: dict[str, object]) -> MeshRssiLineDTO:
        rows = [dict(row) for row in payload.get("rows") or [] if isinstance(row, dict)]
        continuity_gap = cls._number(payload.get("continuity_gap_seconds"))
        estimated_interval = cls._number(payload.get("estimated_interval_seconds"))
        display_gap = cls._display_gap_seconds(continuity_gap, estimated_interval)
        points: list[tuple[str, float, bool, float | None, float | None, float | None, float | None, float | None, int | None]] = []
        previous_valid_time: datetime | None = None
        pending_gap = False
        for sample_rows in cls._group_full_rssi_rows(rows):
            valid_rows = [
                row
                for row in sample_rows
                if row.get("active_link_id") is not None
                and cls._number(row.get("local_rssi")) not in (None, 0)
            ]
            if not valid_rows:
                pending_gap = True
                continue
            for row_index, row in enumerate(valid_rows):
                timestamp = str(row.get("sample_time") or "")
                current_time = cls._parse_time(timestamp)
                value = cls._number(row.get("local_rssi"))
                if current_time is None or value is None:
                    continue
                gap_before = bool(points and pending_gap and row_index == 0)
                if previous_valid_time is not None and row_index == 0:
                    gap_before = gap_before or (current_time - previous_valid_time).total_seconds() > display_gap
                points.append((
                    timestamp,
                    value,
                    gap_before,
                    cls._number(row.get("peer_rssi")),
                    cls._number(row.get("local_tx_busy")),
                    cls._number(row.get("local_rx_busy")),
                    cls._number(row.get("peer_tx_busy")),
                    cls._number(row.get("peer_rx_busy")),
                    cls._int(row.get("radio")),
                ))
                previous_valid_time = current_time
            pending_gap = False
        return MeshRssiLineDTO(
            resolution_mode="full",
            total_points=len(points),
            returned_points=len(points),
            gap_count=sum(point[2] for point in points),
            points=points,
        )

    @staticmethod
    def _group_full_rssi_rows(rows: list[dict[str, object]]) -> list[list[dict[str, object]]]:
        groups: list[list[dict[str, object]]] = []
        previous_sample_id: object = object()
        for row in rows:
            sample_id = row.get("sample_id")
            if not groups or sample_id != previous_sample_id:
                groups.append([])
                previous_sample_id = sample_id
            groups[-1].append(row)
        return groups

    def get_trackside_signal_chart(
        self,
        site_id: str,
        session_id: str,
        *,
        radio: int | None = None,
        time_from: str = "",
        time_to: str = "",
        view_mode: str | None = None,
        max_points: int = 1_000,
        include_standby: bool = True,
        top_n: int = 0,
    ) -> MeshTracksideSignalChartDTO:
        # 兼容保留旧查询参数；新轨旁链路语义始终包含主备链路，也不按 top N 截断。
        _ = include_standby, top_n
        started = perf_counter()
        self._validate_chart_time_range(time_from, time_to)
        context = self._context(site_id, session_id)
        max_points = max(int(max_points), 10)
        if context.detail_db is None:
            resolved_view_mode = (
                view_mode
                or self._resolve_chart_view_mode(None, time_from, time_to, None, None)
            )
            return MeshTracksideSignalChartDTO(
                source_id=context.session_id,
                view_mode=resolved_view_mode,
                radio=radio,
                time_range=MeshTracksideSignalRangeDTO(
                    start=time_from or None,
                    end=time_to or None,
                ),
                requested_max_points=max_points,
                effective_max_points=max_points,
                top_n=0,
                include_standby=True,
            )
        repository = self._chart_repository(context)
        repository_series_budget = self._trackside_repository_series_budget(max_points)
        payload = repository.query_trackside_link_chart_segment(
            source_file_id=context.detail_source_id,
            radio=radio,
            time_from=time_from,
            time_to=time_to,
            max_rows=_MAX_TRACKSIDE_LINK_POINTS,
            max_frames=min(max_points, _MAX_CHART_RENDER_POINTS),
            max_series=repository_series_budget,
            max_events=_MAX_CHART_EVENTS,
        )
        result = self._trackside_signal_chart_dto(
            context,
            payload,
            radio=radio,
            time_from=time_from,
            time_to=time_to,
            view_mode=view_mode,
            max_points=max_points,
        )
        return self._with_chart_metrics(result, started)

    @staticmethod
    def _trackside_repository_series_budget(max_points: int) -> int:
        """Bound source materialization to the requested chart resolution.

        The response fitter already reduces the default 1,000-point chart to
        128 AP/Radio series when the payload approaches its target size.  Keep
        that same lower bound in the repository query so wide real-world
        default charts do not materialize hundreds of series that will be
        discarded immediately afterwards.  Higher point requests retain the
        existing public limit so detailed callers keep their full series set.
        """
        requested = min(max(int(max_points), 10), _MAX_CHART_RENDER_POINTS)
        return 128 if requested <= 1_000 else _MAX_TRACKSIDE_SERIES

    def get_peer_segment_chart(
        self,
        site_id: str,
        session_id: str,
        *,
        anchor_link_id: int,
        time_from: str = "",
        time_to: str = "",
        max_points: int = 1_000,
        all_visits: bool = False,
        should_cancel: Callable[[], bool] | None = None,
    ) -> MeshPathChartDTO:
        if should_cancel is not None and should_cancel():
            raise MeshChartQueryCancelled
        started = perf_counter()
        self._validate_chart_time_range(time_from, time_to)
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshPathChartDTO(
                mode="peer_segment",
                requested_time_from=time_from or None,
                requested_time_to=time_to or None,
            )
        repository = self._chart_repository(context)
        if all_visits:
            payload = self._all_peer_visit_payload(
                context,
                repository,
                anchor_link_id,
                time_from=time_from,
                time_to=time_to,
            )
        elif time_from and time_to:
            payload = repository.query_peer_chart_segments_in_range(
                anchor_link_id,
                time_from,
                time_to,
                source_file_id=context.detail_source_id,
                should_cancel=should_cancel,
            )
        elif time_from or time_to:
            payload = repository.query_peer_chart_segments(
                anchor_link_id,
                source_file_id=context.detail_source_id,
            )
        else:
            payload = repository.query_peer_chart_initial_segments(
                anchor_link_id,
                visible_samples=min(max(int(max_points), 10), _MAX_CHART_RENDER_POINTS),
                margin_samples=60,
                source_file_id=context.detail_source_id,
            )
        if should_cancel is not None and should_cancel():
            raise MeshChartQueryCancelled
        result = self._chart_dto(
            site_id,
            context,
            payload,
            mode="peer_segment",
            max_points=max_points,
            time_from=time_from,
            time_to=time_to,
        )
        return self._with_chart_metrics(result, started)

    def _all_peer_visit_payload(
        self,
        context: _SessionContext,
        repository: MeshMrRepository,
        anchor_link_id: int,
        *,
        time_from: str = "",
        time_to: str = "",
    ) -> dict[str, object]:
        builds = self._build_rows(context)
        anchor_build = next(
            (row for row in builds if self._int(row.get("anchor_link_id")) == int(anchor_link_id)),
            None,
        )
        if anchor_build is None:
            if time_from and time_to:
                return repository.query_peer_chart_segments_in_range(
                    anchor_link_id,
                    time_from,
                    time_to,
                    source_file_id=context.detail_source_id,
                )
            return repository.query_peer_chart_segments(
                anchor_link_id,
                source_file_id=context.detail_source_id,
            )
        identity = self._build_ap_identity(anchor_build)
        radio = self._int(anchor_build.get("radio"))
        visits = [
            row
            for row in builds
            if self._build_ap_identity(row) == identity and self._int(row.get("radio")) == radio
        ]
        payloads: list[dict[str, object]] = []
        for row in visits:
            visit_anchor = self._int(row.get("anchor_link_id"))
            visit_start = str(row.get("build_start_time") or "")
            visit_end = str(row.get("build_end_time") or "")
            if visit_anchor is None or not visit_start or not visit_end:
                continue
            query_start = max(visit_start, time_from) if time_from else visit_start
            query_end = min(visit_end, time_to) if time_to else visit_end
            if query_start > query_end:
                continue
            payloads.append(
                repository.query_peer_chart_segments_in_range(
                    visit_anchor,
                    query_start,
                    query_end,
                    source_file_id=context.detail_source_id,
                )
            )
        return self._merge_peer_visit_payloads(payloads)

    @classmethod
    def _merge_peer_visit_payloads(cls, payloads: list[dict[str, object]]) -> dict[str, object]:
        peer_rows: list[dict[str, object]] = []
        run_rows: list[dict[str, object]] = []
        events: list[dict[str, object]] = []
        anchors: list[dict[str, object]] = []
        intervals: list[float] = []
        gaps: list[float] = []
        for payload in payloads:
            peer_segment = dict(payload.get("peer_segment") or {})
            run_segment = dict(payload.get("run_segment") or {})
            peer_rows.extend(dict(row) for row in peer_segment.get("rows") or [])
            run_rows.extend(dict(row) for row in run_segment.get("rows") or [])
            events.extend(dict(row) for row in run_segment.get("events") or [])
            anchor = dict(payload.get("anchor") or peer_segment.get("anchor") or {})
            if anchor:
                anchors.append(anchor)
            for segment in (peer_segment, run_segment):
                interval = cls._number(segment.get("estimated_interval_seconds"))
                gap = cls._number(segment.get("continuity_gap_seconds"))
                if interval is not None:
                    intervals.append(interval)
                if gap is not None:
                    gaps.append(gap)
        peer_rows.sort(key=lambda row: (str(row.get("sample_time") or ""), str(row.get("timestamp_tag") or ""), int(row.get("id") or 0)))
        run_rows.sort(key=lambda row: (str(row.get("sample_time") or ""), str(row.get("timestamp_tag") or ""), int(row.get("id") or 0)))
        anchor = anchors[0] if anchors else None
        interval = min(intervals) if intervals else None
        gap = max(gaps) if gaps else None
        peer_segment = {
            "anchor": anchor,
            "rows": peer_rows,
            "estimated_interval_seconds": interval,
            "continuity_gap_seconds": gap,
        }
        run_segment = {
            "anchor": anchor,
            "rows": run_rows,
            "events": events,
            "estimated_interval_seconds": interval,
            "continuity_gap_seconds": gap,
        }
        return {"anchor": anchor, "peer_segment": peer_segment, "run_segment": run_segment}

    @classmethod
    def _build_ap_identity(cls, row: dict[str, Any]) -> str:
        physical = str(row.get("physical_ap_key") or "").strip().casefold()
        if physical and not physical.startswith("ap_name:"):
            return f"physical:{physical}"
        mac = cls._mac_key(row.get("peer_ap_mac"))
        if mac:
            return f"physical:ap_mac:{mac}"
        peer = cls._mac_key(
            row.get("active_peer_mac") or row.get("peer_radio_mac")
        )
        return f"observed_peer:{peer}" if peer else ""

    def get_rate_series(
        self,
        site_id: str,
        session_id: str,
        *,
        time_from: str = "",
        time_to: str = "",
        max_points: int = 1_000,
    ) -> MeshRatePageDTO:
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshRatePageDTO()
        max_points = min(max(int(max_points), 10), 2_000)
        clauses = ["(local_rate_raw IS NOT NULL OR peer_rate_raw IS NOT NULL)"]
        values: list[Any] = []
        time_clauses, time_values = self._time_clauses("sample_time", "sample_time", time_from, time_to)
        clauses.extend(time_clauses)
        values.extend(time_values)
        where = "WHERE " + " AND ".join(clauses)
        ap_map = self._ap_map(site_id)
        with closing(self._connect_readonly(context.detail_db)) as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM mesh_links {where}", values).fetchone()[0] or 0)
            step = max(1, (total + max_points - 1) // max_points)
            link_columns = self._table_columns(conn, "mesh_links")
            timestamp_expr = "timestamp_tag" if "timestamp_tag" in link_columns else "''"
            identity_select = ", ".join(
                (
                    column
                    if column in link_columns
                    else f"NULL AS {column}"
                )
                for column in (
                    "peer_match_rule",
                    "peer_match_confidence",
                    "peer_resolve_source",
                    "peer_identity_status",
                    "peer_identity_source",
                    "peer_identity_reason",
                )
            )
            rows = conn.execute(
                f"""
                WITH ordered AS (
                    SELECT sample_time, radio, peer_ap_name,
                           peer_ap_mac, peer_mac_normalized, peer_radio_mac, {identity_select},
                           local_rate_raw, peer_rate_raw,
                           ROW_NUMBER() OVER (ORDER BY sample_time, {timestamp_expr}, id) AS rn
                    FROM mesh_links {where}
                )
                SELECT * FROM ordered
                WHERE ((rn - 1) % ?) = 0
                ORDER BY sample_time, rn
                LIMIT ?
                """,
                (*values, step, max_points),
            ).fetchall()
        items = []
        for row in rows:
            data = dict(row)
            location = self._locate_ap(ap_map, data)
            items.append(
                MeshRatePointDTO(
                    timestamp=str(data["sample_time"]),
                    local_radio=data["radio"],
                    peer_ap_name=self._resolved_ap_name(data, location),
                    peer_ap_mac=self._resolved_ap_mac(data, location),
                    **self._identity_payload(data, location),
                    local_rate_raw=self._number(data["local_rate_raw"]),
                    peer_rate_raw=self._number(data["peer_rate_raw"]),
                )
            )
        return MeshRatePageDTO(items=items, total=total, downsampled=step > 1)

    def get_counter_deltas(
        self,
        site_id: str,
        session_id: str,
        *,
        time_from: str = "",
        time_to: str = "",
        max_points: int = 1_000,
    ) -> MeshCounterDeltaPageDTO:
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshCounterDeltaPageDTO()
        max_points = min(max(int(max_points), 10), 2_000)
        time_clauses, time_values = self._time_clauses("sample_time", "sample_time", time_from, time_to)
        time_where = " AND ".join(time_clauses) if time_clauses else "1"
        ap_map = self._ap_map(site_id)
        with closing(self._connect_readonly(context.detail_db)) as conn:
            link_columns = self._table_columns(conn, "mesh_links")
        timestamp_expr = "timestamp_tag" if "timestamp_tag" in link_columns else "''"
        counter_fields = (
            "local_tx", "peer_tx", "local_rx", "peer_rx",
            "local_retry", "peer_retry", "local_err", "peer_err",
            "local_tx_garp", "peer_rx_garp", "local_tx_mul_join", "peer_rx_mul_join",
        )
        counter_output_names = {"local_err": "local_error", "peer_err": "peer_error"}
        def column_or_null(column: str) -> str:
            return column if column in link_columns else f"NULL AS {column}"
        identity_select = ", ".join(
            (
                column
                if column in link_columns
                else f"NULL AS {column}"
            )
            for column in (
                "peer_match_rule",
                "peer_match_confidence",
                "peer_resolve_source",
                "peer_identity_status",
                "peer_identity_source",
                "peer_identity_reason",
            )
        )
        counter_select = ", ".join(column_or_null(column) for column in counter_fields)
        identity_key_select = ", ".join(
            column_or_null(column)
            for column in ("source_file_id", "radio", "peer_ap_mac", "peer_mac_normalized", "peer_mac_raw", "establish_time", "session_id")
        )
        session_key = "NULLIF(session_id, '')" if "session_id" in link_columns else "NULL"
        ap_key = "NULLIF(peer_ap_mac, '')" if "peer_ap_mac" in link_columns else "NULL"
        normalized_peer_key = "NULLIF(peer_mac_normalized, '')" if "peer_mac_normalized" in link_columns else "NULL"
        raw_peer_key = "NULLIF(peer_mac_raw, '')" if "peer_mac_raw" in link_columns else "NULL"
        establish_key = "establish_time" if "establish_time" in link_columns else "NULL"
        partition_key = (
            f"source_file_id, radio, COALESCE({session_key}, ''), COALESCE({ap_key}, ''), "
            f"COALESCE({normalized_peer_key}, {raw_peer_key}, ''), COALESCE({establish_key}, '')"
        )
        lag_select = ", ".join(
            f"LAG({field}) OVER sample_partition AS previous_{field}"
            for field in counter_fields
        )
        delta_select = ",\n                       ".join(
            f"CASE WHEN {field} IS NULL OR previous_{field} IS NULL OR {field} < previous_{field} THEN NULL ELSE {field} - previous_{field} END AS {field}_delta"
            for field in counter_fields
        )
        rate_select = ",\n                       ".join(
            f"CASE WHEN {field}_delta IS NULL OR sample_interval_seconds IS NULL OR sample_interval_seconds <= 0 THEN NULL ELSE CAST({field}_delta AS REAL) / sample_interval_seconds END AS {field}_per_second"
            for field in counter_fields
        )
        delta_filter = " OR ".join(f"{field}_delta IS NOT NULL" for field in counter_fields)
        counter_cte = f"""
            WITH ordered AS (
                SELECT id, sample_time, {timestamp_expr} AS timestamp_tag, peer_ap_name,
                       peer_radio_mac, {identity_select}, {identity_key_select}, {counter_select},
                       LAG(sample_time) OVER sample_partition AS previous_sample_time,
                       {lag_select}
                FROM mesh_links
                WINDOW sample_partition AS (
                    PARTITION BY {partition_key}
                    ORDER BY sample_time, {timestamp_expr}, id
                )
            ), deltas AS (
                SELECT *,
                       CASE WHEN previous_sample_time IS NULL OR sample_time IS NULL
                                  THEN NULL
                            ELSE ROUND((julianday(sample_time) - julianday(previous_sample_time)) * 86400.0, 6)
                       END AS sample_interval_seconds,
                       {delta_select}
                FROM ordered
            ), rates AS (
                SELECT *, {rate_select}
                FROM deltas
            ), filtered AS (
                SELECT * FROM rates
                WHERE {time_where}
                  AND ({delta_filter})
            )
        """
        with closing(self._connect_readonly(context.detail_db)) as conn:
            total = int(conn.execute(counter_cte + " SELECT COUNT(*) FROM filtered", time_values).fetchone()[0] or 0)
            step = max(1, (total + max_points - 1) // max_points)
            rows = conn.execute(
                counter_cte
                + """
                , numbered AS (
                    SELECT *, ROW_NUMBER() OVER (ORDER BY sample_time, timestamp_tag, id) AS rn
                    FROM filtered
                )
                SELECT * FROM numbered
                WHERE ((rn - 1) % ?) = 0
                ORDER BY sample_time, rn
                LIMIT ?
                """,
                (*time_values, step, max_points),
            ).fetchall()
        items = []
        for row in rows:
            data = dict(row)
            location = self._locate_ap(ap_map, data)
            items.append(
                MeshCounterDeltaPointDTO(
                    timestamp=str(data["sample_time"]),
                    local_radio=data["radio"],
                    peer_ap_name=self._resolved_ap_name(data, location),
                    peer_ap_mac=self._resolved_ap_mac(data, location),
                    **self._identity_payload(data, location),
                    sample_interval_seconds=self._number(data.get("sample_interval_seconds")),
                    **{
                        f"{counter_output_names.get(field, field)}_delta": self._int(data.get(f"{field}_delta"))
                        for field in counter_fields
                    },
                    **{
                        f"{counter_output_names.get(field, field)}_per_second": self._number(data.get(f"{field}_per_second"))
                        for field in counter_fields
                    },
                )
            )
        return MeshCounterDeltaPageDTO(items=items, total=total, downsampled=step > 1)

    def list_anomalies(
        self,
        site_id: str,
        session_id: str,
        *,
        anomaly_type: str = "",
        page: int = 1,
        page_size: int = 100,
    ) -> MeshAnomalyPageDTO:
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshAnomalyPageDTO(page=page, page_size=page_size)
        train_name, _role = self._mr_identity(context.mr_name)
        ap_map = self._ap_map(site_id)
        rows: list[MeshAnomalyDTO] = []
        with closing(self._connect_readonly(context.detail_db)) as conn:
            if self._table_exists(conn, "diagnosis_events"):
                for row in conn.execute("SELECT * FROM diagnosis_events ORDER BY event_time, id"):
                    data = dict(row)
                    location = self._locate_ap(ap_map, {"peer_mac_normalized": data.get("related_peer_mac")})
                    rows.append(
                        MeshAnomalyDTO(
                            anomaly_id=f"diagnosis:{data['id']}",
                            severity=str(data.get("severity") or "warning"),
                            anomaly_type=str(data.get("category") or data.get("title") or "diagnosis"),
                            start_time=str(data.get("event_time") or "") or None,
                            train_name=train_name,
                            mr_name=context.mr_name,
                            peer_ap_name=self._resolved_ap_name(data, location),
                            peer_ap_mac=self._resolved_ap_mac(data, location),
                            station=self._resolved_location_value(data, location, "station"),
                            section=self._resolved_location_value(data, location, "section"),
                            description=str(data.get("detail") or data.get("title") or ""),
                            evidence_reference=str(data.get("evidence") or "") or None,
                        )
                    )
            if self._table_exists(conn, "parse_issues"):
                issue_columns = self._table_columns(conn, "parse_issues")
                issue_sql = "SELECT * FROM parse_issues"
                # Pre-severity parsed databases are retained read-only.  Their
                # historical issues have no INFO contract, so preserve the old
                # behavior and treat every row as actionable until a rebuild.
                if "severity" in issue_columns:
                    issue_sql += " WHERE UPPER(COALESCE(severity, 'WARNING')) <> 'INFO'"
                issue_sql += " ORDER BY id"
                for row in conn.execute(issue_sql):
                    data = dict(row)
                    rows.append(
                        MeshAnomalyDTO(
                            anomaly_id=f"parse:{data['id']}",
                            severity=str(data.get("severity") or "warning").lower(),
                            anomaly_type=str(data.get("issue_type") or "parse_issue"),
                            train_name=train_name,
                            mr_name=context.mr_name,
                            description=str(data.get("message") or ""),
                            evidence_reference=f"line:{data.get('line_number')}",
                        )
                    )
        for build in self._build_rows(context):
            location = self._locate_ap(
                ap_map,
                {
                    "peer_ap_mac": build.get("peer_ap_mac"),
                    "peer_ap_name": build.get("peer_ap_name"),
                    "peer_mac_normalized": build.get("active_peer_mac") or build.get("peer_radio_mac"),
                    "peer_site": build.get("peer_site"),
                },
            )
            common = {
                "train_name": train_name,
                "mr_name": context.mr_name,
                "peer_ap_name": self._resolved_ap_name(build, location),
                "peer_ap_mac": self._resolved_ap_mac(build, location),
                "station": self._resolved_location_value(build, location, "station"),
                "section": self._resolved_location_value(build, location, "section"),
                "start_time": str(build.get("build_start_time") or "") or None,
                "end_time": str(build.get("build_end_time") or "") or None,
                "rule_version": "existing_mesh_analysis_params",
            }
            if build.get("build_result") == "short":
                rows.append(
                    MeshAnomalyDTO(
                        anomaly_id=f"short:{build.get('sequence')}",
                        severity="warning",
                        anomaly_type="short_link",
                        description=str(build.get("judge_reason") or "短时建链"),
                        evidence_reference=f"segment:{build.get('sequence')}",
                        **common,
                    )
                )
            if build.get("is_pingpong_abnormal"):
                rows.append(
                    MeshAnomalyDTO(
                        anomaly_id=f"pingpong:{build.get('sequence')}",
                        severity="warning",
                        anomaly_type="pingpong",
                        description=str(build.get("pingpong_judgment_reason") or "乒乓切换"),
                        evidence_reference=f"group:{build.get('pingpong_group_id')}",
                        **common,
                    )
                )
        if anomaly_type:
            rows = [row for row in rows if row.anomaly_type == anomaly_type]
        current, size = self._page(page, page_size)
        start = (current - 1) * size
        return MeshAnomalyPageDTO(items=rows[start : start + size], total=len(rows), page=current, page_size=size)

    def list_ap_statistics(
        self,
        site_id: str,
        session_id: str,
        *,
        query: str = "",
        page: int = 1,
        page_size: int = 100,
    ) -> MeshApStatisticsPageDTO:
        context = self._context(site_id, session_id)
        if context.detail_db is None:
            return MeshApStatisticsPageDTO(page=page, page_size=page_size)
        ap_map = self._ap_map(site_id)
        with closing(self._connect_readonly(context.detail_db)) as conn:
            link_columns = self._table_columns(conn, "mesh_links")
            identity_aggregates = ", ".join(
                (
                    f"MAX({column}) AS {alias}"
                    if column in link_columns
                    else f"NULL AS {alias}"
                )
                for column, alias in (
                    ("peer_match_rule", "identity_rule"),
                    ("peer_match_confidence", "identity_confidence"),
                    ("peer_identity_status", "identity_status"),
                    ("peer_identity_source", "identity_source"),
                    ("peer_identity_reason", "identity_reason"),
                )
            )
            grouped = conn.execute(
                f"""
                SELECT COALESCE(NULLIF(peer_ap_mac, ''), NULLIF(peer_radio_mac, ''), peer_mac_normalized) AS ap_key,
                       MAX(peer_ap_mac) AS ap_mac, MAX(peer_radio_mac) AS peer_radio_mac,
                       MAX(peer_mac_normalized) AS peer_mac_normalized,
                       MAX(peer_ap_name) AS ap_name, MAX(peer_site) AS peer_site,
                       {identity_aggregates},
                       AVG(local_rssi_db) AS avg_rssi, MIN(local_rssi_db) AS min_rssi
                FROM mesh_links
                WHERE COALESCE(peer_ap_mac, '') != ''
                   OR COALESCE(peer_radio_mac, '') != ''
                   OR COALESCE(peer_mac_normalized, '') != ''
                GROUP BY ap_key
                ORDER BY ap_name, ap_key
                """
            ).fetchall()
            switches = [dict(row) for row in conn.execute("SELECT from_peer_mac, to_peer_mac FROM switch_events WHERE event_type = 'ACTIVE_SWITCH'")]
            anomalies = [str(row[0] or "") for row in conn.execute("SELECT related_peer_mac FROM diagnosis_events WHERE COALESCE(related_peer_mac, '') != ''")]
            segment_peers = [str(row[0] or "") for row in conn.execute("SELECT peer_mac_normalized FROM active_segments")]
            peer_to_ap_rows = [dict(row) for row in conn.execute(
                    """
                    SELECT peer_mac_normalized, MAX(peer_ap_mac) AS peer_ap_mac,
                           MAX(peer_radio_mac) AS peer_radio_mac
                    FROM mesh_links
                    WHERE COALESCE(peer_mac_normalized, '') != ''
                    GROUP BY peer_mac_normalized
                    """
                )]
        peer_to_ap = {
            self._mac_key(row.get("peer_mac_normalized")): self._mac_key(
                self._resolved_ap_mac(row, self._locate_ap(ap_map, row))
            )
            for row in peer_to_ap_rows
            if self._mac_key(row.get("peer_mac_normalized"))
        }
        switch_in: dict[str, int] = {}
        switch_out: dict[str, int] = {}
        for row in switches:
            source_key = self._mac_key(row.get("from_peer_mac"))
            target_key = self._mac_key(row.get("to_peer_mac"))
            source = peer_to_ap.get(source_key)
            target = peer_to_ap.get(target_key)
            if not source or not target:
                continue
            switch_out[source] = switch_out.get(source, 0) + 1
            switch_in[target] = switch_in.get(target, 0) + 1
        anomaly_counts: dict[str, int] = {}
        for value in anomalies:
            peer_key = self._mac_key(value)
            key = peer_to_ap.get(peer_key)
            if not key:
                continue
            anomaly_counts[key] = anomaly_counts.get(key, 0) + 1
        build_counts: dict[str, int] = {}
        for value in segment_peers:
            peer_key = self._mac_key(value)
            key = peer_to_ap.get(peer_key)
            if not key:
                continue
            build_counts[key] = build_counts.get(key, 0) + 1
        items: list[MeshApStatisticsDTO] = []
        for row in grouped:
            data = dict(row)
            location = self._locate_ap(
                ap_map,
                {
                    "peer_ap_mac": data.get("ap_mac"),
                    "peer_ap_name": data.get("ap_name"),
                    "peer_radio_mac": data.get("peer_radio_mac"),
                    "peer_mac_normalized": data.get("peer_mac_normalized"),
                    "peer_site": data.get("peer_site"),
                },
            )
            identity = self._identity_payload(data, location)
            resolved_mac = self._resolved_ap_mac(data, location)
            key = self._mac_key(resolved_mac or data.get("ap_key"))
            item = MeshApStatisticsDTO(
                peer_ap_name=self._resolved_ap_name(data, location),
                peer_ap_mac=resolved_mac,
                station=self._resolved_location_value(data, location, "station"),
                section=self._resolved_location_value(data, location, "section"),
                mileage=self._resolved_location_value(data, location, "mileage"),
                line_side=self._resolved_location_value(data, location, "line_side"),
                link_up_count=build_counts.get(key, 0),
                link_down_count=switch_out.get(key, 0),
                switch_in_count=switch_in.get(key, 0),
                switch_out_count=switch_out.get(key, 0),
                avg_rssi=self._number(data.get("avg_rssi")),
                min_rssi=self._number(data.get("min_rssi")),
                anomaly_count=anomaly_counts.get(key, 0),
                match_status=str(identity["identity_status"]),
                identity_source=identity["identity_source"],
                identity_rule=identity["identity_rule"],
                identity_confidence=int(identity["identity_confidence"] or 0),
                identity_reason=identity["identity_reason"],
            )
            if not query or query.casefold() in f"{item.peer_ap_name} {item.peer_ap_mac} {item.station} {item.section}".casefold():
                items.append(item)
        current, size = self._page(page, page_size)
        start = (current - 1) * size
        return MeshApStatisticsPageDTO(items=items[start : start + size], total=len(items), page=current, page_size=size)

    def business_statistics(
        self,
        site_id: str,
        session_id: str,
        *,
        exclude_depot: bool = True,
        exclude_parking: bool = True,
        weak_signal_threshold: int | None = None,
        link_role: str = "ACTIVE",
        radio: int | None = None,
        trace: bool = False,
        operation_id: str = "",
    ) -> dict[str, Any]:
        from netconsole.services.mesh_business_statistics import (
            build_mesh_business_statistics,
            effective_business_rules,
            iter_business_links,
        )
        from netconsole.services.mesh_quality_analysis import load_default_rules

        started = perf_counter()
        query_id = str(uuid4()) if trace else None
        sql_query_count = 0

        def trace_sql(statement: str) -> None:
            nonlocal sql_query_count
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                sql_query_count += 1

        def traced(result: dict[str, Any], cache_status: str) -> dict[str, Any]:
            if not trace:
                return result
            payload = dict(result)
            payload["_query_trace"] = {
                "query_id": query_id,
                "operation_id": operation_id or None,
                "query_kind": "business_statistics",
                "cache_status": cache_status,
                "query_duration_ms": round((perf_counter() - started) * 1000, 2),
                "sql_query_count": sql_query_count,
            }
            return payload

        context = self._context(site_id, session_id)
        params = load_site_mesh_analysis_params(self.paths, site_id)
        rules = effective_business_rules(params, load_default_rules())
        snapshot = self._ap_map(site_id)
        if context.detail_db is None:
            return traced(build_mesh_business_statistics(
                [],
                rules,
                snapshot,
                minimum_samples=params.ap_minimum_samples,
                weak_signal_threshold=weak_signal_threshold,
                link_role=link_role,
                radio=radio,
                exclude_depot=exclude_depot,
                exclude_parking=exclude_parking,
            ), "empty")
        path = context.detail_db
        wal = path.with_name(path.name + "-wal")
        signature = (
            str(path),
            context.detail_source_id,
            path.stat().st_mtime_ns,
            path.stat().st_size,
            (wal.stat().st_mtime_ns, wal.stat().st_size) if wal.exists() else None,
            repr(rules),
            repr(params),
            json.dumps(snapshot.to_serializable(), sort_keys=True),
            exclude_depot,
            exclude_parking,
            weak_signal_threshold,
            link_role,
            radio,
        )
        cached = getattr(self, "_business_statistics_cache", None)
        if cached and cached[0] == signature:
            return traced(cached[1], "hit")
        with closing(self._connect_readonly(path)) as conn:
            if trace:
                conn.set_trace_callback(trace_sql)
            result = build_mesh_business_statistics(
                iter_business_links(conn, context.detail_source_id),
                rules,
                snapshot,
                minimum_samples=params.ap_minimum_samples,
                weak_signal_threshold=weak_signal_threshold,
                link_role=link_role,
                radio=radio,
                exclude_depot=exclude_depot,
                exclude_parking=exclude_parking,
            )
        # One session only; large interval collections are not retained by the cache.
        self._business_statistics_cache = (
            (signature, result) if len(result["single_links"]) < 10000 else None
        )
        return traced(result, "miss")

    def list_ap_signal_statistics(
        self,
        site_id: str,
        session_id: str,
        *,
        physical_ap_mac: str = "",
        query: str = "",
        station: str = "",
        signal_grade: str = "",
        sort_by: str = "peer_ap_name",
        descending: bool = False,
        page: int = 1,
        page_size: int = 100,
        exclude_depot: bool = True,
        exclude_parking: bool = True,
        weak_signal_threshold: int | None = None,
        link_role: str = "ACTIVE",
        radio: int | None = None,
        trace: bool = False,
        operation_id: str = "",
    ) -> MeshApStatisticsPageDTO:
        from netconsole.services.mesh_business_statistics import canonical_ap_scope, statistics_page

        ap_scope = canonical_ap_scope(physical_ap_mac)

        result = self.business_statistics(
            site_id,
            session_id,
            exclude_depot=exclude_depot,
            exclude_parking=exclude_parking,
            weak_signal_threshold=weak_signal_threshold,
            link_role=link_role,
            radio=radio,
            trace=trace,
            operation_id=operation_id,
        )
        current, size = self._page(page, page_size)
        rows, total = statistics_page(
            result["aps"],
            page=current,
            page_size=size,
            physical_ap_mac=ap_scope,
            query=query,
            station=station,
            grade=signal_grade,
            sort_by=sort_by,
            descending=descending,
        )
        query_trace = result.get("_query_trace", {})
        summary = dict(result["summary"])
        if ap_scope:
            # Page scope only; legacy summary totals still describe the whole session.
            summary["page_physical_ap_mac"] = ap_scope
        if query_trace:
            summary.update({key: query_trace.get(key) for key in ("query_duration_ms", "sql_query_count", "query_kind", "query_id", "operation_id")})
        return MeshApStatisticsPageDTO(
            items=[MeshApStatisticsDTO(**row) for row in rows],
            total=total,
            page=current,
            page_size=size,
            summary=summary,
            query_duration_ms=float(query_trace.get("query_duration_ms", 0) or 0),
            query_kind=str(query_trace.get("query_kind", "") or ""),
            sql_query_count=int(query_trace.get("sql_query_count", 0) or 0),
            query_id=query_trace.get("query_id"),
            operation_id=query_trace.get("operation_id"),
        )

    def list_single_links(
        self,
        site_id: str,
        session_id: str,
        *,
        page: int = 1,
        page_size: int = 100,
        exclude_depot: bool = True,
        exclude_parking: bool = True,
    ) -> dict:
        from netconsole.services.mesh_business_statistics import statistics_page

        result = self.business_statistics(
            site_id,
            session_id,
            exclude_depot=exclude_depot,
            exclude_parking=exclude_parking,
        )
        current, size = self._page(page, page_size)
        rows, total = statistics_page(
            result["single_links"],
            page=current,
            page_size=size,
            sort_by="duration_seconds",
            descending=True,
        )
        return {
            "items": rows,
            "total": total,
            "page": current,
            "page_size": size,
            "summary": result["summary"],
        }

    def list_report_artifacts(self, site_id: str, session_id: str) -> list[MeshReportArtifactDTO]:
        return [item.dto for item in self._artifact_candidates(self._context(site_id, session_id))]

    def open_artifact(self, site_id: str, session_id: str, artifact_id: str) -> tuple[Path, str]:
        for candidate in self._artifact_candidates(self._context(site_id, session_id)):
            if candidate.dto.artifact_id == artifact_id:
                return candidate.path, candidate.dto.name
        raise MeshAnalysisQueryError("文件不存在或不属于当前分析会话")

    def artifact_delete_targets(self, site_id: str, session_id: str, artifact_id: str) -> tuple[str, list[Path]]:
        context = self._context(site_id, session_id)
        output_root = self.paths.mesh_mr_export_dir(context.site_id, context.safe_folder_name).resolve()
        for candidate in self._artifact_candidates(context):
            if candidate.dto.artifact_id != artifact_id:
                continue
            if not candidate.dto.deletable or not self._within(candidate.path, output_root):
                raise MeshAnalysisQueryError("原始导入日志不允许从报告列表删除")
            targets = [candidate.path.resolve()]
            if (
                candidate.manifest_path is not None
                and candidate.manifest_path.is_file()
                and not candidate.manifest_path.is_symlink()
            ):
                targets.append(candidate.manifest_path.resolve())
            return candidate.dto.name, targets
        raise MeshAnalysisQueryError("文件不存在或不属于当前分析会话")

    def get_raw_source_summary(self, site_id: str, session_id: str) -> list[MeshDataSourceDTO]:
        context = self._context(site_id, session_id)
        identity_state = self._identity_mapping_state(context)
        location = MeshSourceLocator(self.paths).locate(site_id, context.source | {"safe_folder_name": context.safe_folder_name, "mr_id": context.mr_id}, context.source)
        if context.raw_path is None:
            source_action_id = self._artifact_id(session_id, "raw", str(context.source.get("archived_filename") or "missing"))
            return [
                MeshDataSourceDTO(
                    source_file_id=context.source_id,
                    source_action_id=source_action_id,
                    source_id=source_action_id,
                    source_type=str(context.source.get("source_type") or "manual_upload"),
                    name=str(context.source.get("original_filename") or context.source.get("archived_filename") or "原始日志"),
                    original_filename=str(context.source.get("original_filename") or ""),
                    stored_filename=str(context.source.get("stored_filename") or context.source.get("archived_filename") or ""),
                    raw_sha256=str(context.source.get("raw_sha256") or context.source.get("sha256") or ""),
                    content_sha256=str(context.source.get("content_sha256") or ""),
                    first_log_timestamp=str(context.source.get("first_log_timestamp") or "") or None,
                    last_log_timestamp=str(context.source.get("last_log_timestamp") or "") or None,
                    log_date=str(context.source.get("log_date") or "") or None,
                    daily_sequence=(int(context.source["daily_sequence"]) if context.source.get("daily_sequence") not in (None, "") else None),
                    rename_status=str(context.source.get("rename_status") or ""),
                    rename_warning=str(context.source.get("rename_warning") or ""),
                    recoverable=location.recoverable,
                    recovery_source=location.recovery_source,
                    missing_reason=location.missing_reason,
                    rebuild_capability=location.rebuild_capability,
                    package_name="source.zip" if location.recoverable else "",
                    package_sha256=location.archive_sha256,
                    bundle_member_id=location.bundle_member_id,
                    **identity_state,
                )
            ]
        path = context.raw_path
        stat = path.stat()
        source_action_id = self._artifact_id(session_id, "raw", path.name)
        return [
            MeshDataSourceDTO(
                source_file_id=context.source_id,
                source_action_id=source_action_id,
                source_id=source_action_id,
                source_type=str(context.source.get("source_type") or "manual_upload"),
                name=str(context.source.get("original_filename") or path.name),
                original_filename=str(context.source.get("original_filename") or ""),
                stored_filename=str(context.source.get("stored_filename") or path.name),
                raw_sha256=str(context.source.get("raw_sha256") or context.source.get("sha256") or ""),
                content_sha256=str(context.source.get("content_sha256") or ""),
                first_log_timestamp=str(context.source.get("first_log_timestamp") or "") or None,
                last_log_timestamp=str(context.source.get("last_log_timestamp") or "") or None,
                log_date=str(context.source.get("log_date") or "") or None,
                daily_sequence=(int(context.source["daily_sequence"]) if context.source.get("daily_sequence") not in (None, "") else None),
                rename_status=str(context.source.get("rename_status") or ""),
                rename_warning=str(context.source.get("rename_warning") or ""),
                exists=True,
                size_bytes=stat.st_size,
                modified_at=self._mtime(stat.st_mtime),
                compressed=path.suffix.lower() == ".gz",
                tail_available=True,
                rebuild_capability="ready",
                recovery_source=location.recovery_source,
                package_name="source.zip" if location.archive_sha256 else "",
                package_sha256=location.archive_sha256,
                bundle_member_id=location.bundle_member_id,
                **identity_state,
            )
        ]

    def get_source_desktop_location(self, site_id: str, session_id: str) -> dict[str, str]:
        """Resolve only a managed MESH source for the Electron Main process.

        The Renderer never receives this path: the desktop-only router response is
        fetched by Electron Main through its authenticated loopback channel.
        """
        context = self._context(site_id, session_id)
        raw_root = self.paths.mesh_mr_raw_dir(site_id, context.safe_folder_name).resolve()
        location = MeshSourceLocator(self.paths).locate(
            site_id,
            context.source | {
                "safe_folder_name": context.safe_folder_name,
                "mr_id": context.mr_id,
            },
            context.source,
        )
        for target_type, candidate in (
            ("file", location.raw_path),
            ("directory", location.raw_directory),
        ):
            if candidate is None:
                continue
            resolved = candidate.resolve(strict=False)
            if not self._within(resolved, raw_root) or candidate.is_symlink():
                continue
            if target_type == "file" and candidate.is_file():
                return {"target_type": target_type, "path": str(resolved)}
            if target_type == "directory" and candidate.is_dir():
                return {"target_type": target_type, "path": str(resolved)}
        raise MeshAnalysisQueryError("原始日志目录不存在或已不受当前局点管理。")

    def read_raw_tail(self, site_id: str, session_id: str, source_action_id: str, *, lines: int = 100) -> MeshRawTailDTO:
        context = self._context(site_id, session_id)
        if context.raw_path is None or source_action_id != self._artifact_id(session_id, "raw", context.raw_path.name):
            raise MeshAnalysisQueryError("原始来源不存在")
        limit = min(max(int(lines), 1), 200)
        if context.raw_path.suffix.lower() == ".gz":
            raw = self._gzip_tail(context.raw_path, 256 * 1024)
        else:
            with context.raw_path.open("rb") as handle:
                size = handle.seek(0, 2)
                handle.seek(max(0, size - 256 * 1024))
                raw = handle.read()
        text = self._decode_text(raw)
        return MeshRawTailDTO(source_action_id=source_action_id, source_id=source_action_id, available=True, lines=text.splitlines()[-limit:])

    @staticmethod
    def _gzip_tail(path: Path, maximum: int) -> bytes:
        buffer = bytearray()
        expanded = 0
        with gzip.open(path, "rb") as handle:
            while chunk := handle.read(64 * 1024):
                expanded += len(chunk)
                if expanded > 64 * 1024 * 1024:
                    raise MeshAnalysisQueryError("压缩原始日志解压后超过 64 MiB，拒绝在线读取 tail")
                buffer.extend(chunk)
                if len(buffer) > maximum:
                    del buffer[:-maximum]
        return bytes(buffer)

    def _session_rows(self, site_id: str) -> list[_SessionContext]:
        catalog = self.paths.mesh_catalog_path(site_id)
        if not catalog.is_file():
            return []
        with closing(self._connect_readonly(catalog)) as conn:
            profiles = [dict(row) for row in conn.execute("SELECT * FROM mr_profiles ORDER BY display_name")]
        contexts: list[_SessionContext] = []
        for profile in profiles:
            mr_root = self._validated_mr_root(site_id, str(profile["safe_folder_name"]))
            index_db = mr_root / "mesh.sqlite"
            if not index_db.is_file():
                continue
            try:
                with closing(self._connect_readonly(index_db)) as conn:
                    if not self._table_exists(conn, "source_files"):
                        continue
                    sources = [
                        dict(row)
                        for row in conn.execute("SELECT * FROM source_files ORDER BY id")
                    ]
            except sqlite3.Error:
                LOGGER.warning("跳过不可读取的 MESH MR 索引：%s", profile.get("display_name"), exc_info=True)
                continue
            contexts.extend(self._context_from_rows(site_id, profile, source, index_db) for source in sources)
        return contexts

    def _context(self, site_id: str, session_id: str) -> _SessionContext:
        match = _SESSION_ID_RE.fullmatch(session_id)
        if not match:
            raise MeshAnalysisQueryError("分析会话标识无效")
        catalog = self.paths.mesh_catalog_path(site_id)
        if not catalog.is_file():
            raise MeshAnalysisQueryError("分析会话不存在")
        with closing(self._connect_readonly(catalog)) as conn:
            profile_row = conn.execute("SELECT * FROM mr_profiles WHERE mr_id = ?", (match.group("mr_id"),)).fetchone()
        if profile_row is None:
            raise MeshAnalysisQueryError("分析会话不存在")
        profile = dict(profile_row)
        index_db = self._validated_mr_root(site_id, str(profile["safe_folder_name"])) / "mesh.sqlite"
        if not index_db.is_file():
            raise MeshAnalysisQueryError("分析会话不存在")
        with closing(self._connect_readonly(index_db)) as conn:
            source_row = conn.execute("SELECT * FROM source_files WHERE id = ?", (int(match.group("source_id")),)).fetchone()
        if source_row is None:
            raise MeshAnalysisQueryError("分析会话不存在")
        return self._context_from_rows(site_id, profile, dict(source_row), index_db)

    def _context_from_rows(self, site_id: str, profile: dict[str, Any], source: dict[str, Any], index_db: Path) -> _SessionContext:
        mr_name = str(profile["display_name"])
        safe_name = str(profile["safe_folder_name"])
        mr_root = self._validated_mr_root(site_id, safe_name)
        parsed_root = self.paths.mesh_mr_parsed_dir(site_id, safe_name).resolve()
        detail, relocated = self._resolve_detail_path(parsed_root, source)
        raw_path = MeshSourceLocator(self.paths).locate(site_id, profile, source).raw_path
        return _SessionContext(
            site_id=site_id,
            session_id=f"{profile['mr_id']}:{source['id']}",
            mr_id=str(profile["mr_id"]),
            mr_name=mr_name,
            safe_folder_name=safe_name,
            linked_device_id=profile.get("linked_device_id"),
            linked_device_uuid=str(profile.get("linked_device_uuid") or ""),
            source_id=int(source["id"]),
            detail_source_id=self._resolve_detail_source_id(detail, source),
            source=source,
            mr_root=mr_root.resolve(),
            index_db=index_db.resolve(),
            detail_db=detail,
            raw_path=raw_path,
            relocated_detail=relocated,
        )

    @classmethod
    def _resolve_detail_path(
        cls,
        parsed_root: Path,
        source: Mapping[str, Any],
    ) -> tuple[Path | None, bool]:
        """Resolve the same safe path/fallback contract used by query listing.

        ``parsed_relative_path`` is stored relative to the MR profile root by
        the rebuild service, while older rows may contain an absolute path from
        another data root. In both cases the only fallback allowed here is the
        basename inside the current parsed directory.
        """
        values = (
            ("parsed_db_path", source.get("parsed_db_path")),
            ("parsed_relative_path", source.get("parsed_relative_path")),
        )
        for field, value in values:
            text = str(value or "").strip().strip("'\"")
            if not text:
                continue
            candidate = Path(text)
            try:
                if candidate.is_absolute():
                    resolved = candidate.resolve()
                    if cls._within(resolved, parsed_root) and resolved.is_file():
                        return resolved, False
                    fallback = (parsed_root / candidate.name).resolve()
                else:
                    profile_relative = (parsed_root.parent / candidate).resolve()
                    if cls._within(profile_relative, parsed_root) and profile_relative.is_file():
                        return profile_relative, False
                    fallback = (parsed_root / candidate.name).resolve()
                if cls._within(fallback, parsed_root) and fallback.is_file():
                    return fallback, True
            except OSError:
                continue
        return None, False

    def _session_dto(self, context: _SessionContext, stats: dict[str, Any] | None = None) -> MeshAnalysisSessionDTO:
        stats = stats or self._stats(context)
        train_name, role = self._mr_identity(context.mr_name)
        return MeshAnalysisSessionDTO(
            session_id=context.session_id,
            site_id=context.site_id,
            analysis_time=str(context.source.get("imported_at") or "") or None,
            train_name=train_name,
            mr_name=context.mr_name,
            mr_role=role,
            source_type=str(context.source.get("source_type") or "manual_upload"),
            original_filename=str(context.source.get("original_filename") or context.source.get("archived_filename") or ""),
            link_record_count=stats["links"],
            active_link_count=stats["active"],
            standby_link_count=stats["standby"],
            event_count=stats["events"],
            data_integrity="complete" if stats["parsed_status"] == "ready" and stats["actionable_warning_count"] == 0 else "partial",
            analysis_status=str(context.source.get("parse_status") or "unknown"),
            parsed_status=stats["parsed_status"],
            parsed_message=stats["parsed_message"],
            schema_version=stats["schema_version"],
            available_capabilities=stats["available_capabilities"],
            missing_capabilities=stats["missing_capabilities"],
            info_count=stats["info_count"],
            warning_count=stats["warning_count"],
            error_count=stats["error_count"],
            actionable_warning_count=stats["actionable_warning_count"],
            report_count=len([item for item in self._artifact_candidates(context) if item.dto.artifact_type != "raw_mesh_log"]),
            first_sample_time=str(context.source.get("first_sample_time") or "") or None,
            last_sample_time=str(context.source.get("last_sample_time") or "") or None,
        )

    def _stats(self, context: _SessionContext) -> dict[str, Any]:
        count_keys = ("links", "active", "standby", "events", "link_up", "link_down", "switches", "short", "pingpong", "rssi_anomalies", "busy_anomalies", "unmatched")
        empty: dict[str, Any] = {key: None for key in count_keys}
        empty.update(
            info_count=0,
            warning_count=0,
            error_count=0,
            actionable_warning_count=1,
            parsed_status="missing",
            parsed_message="结构化分析结果不存在，可继续查看原始日志并重新解析。",
            schema_version=None,
            available_capabilities=[],
            missing_capabilities=sorted(_DETAIL_CAPABILITY_TABLES),
        )
        if context.detail_db is None:
            return empty
        result = dict(empty)
        try:
            with closing(self._connect_readonly(context.detail_db)) as conn:
                tables = {
                    str(row[0])
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
                }
                available = sorted(name for name, required in _DETAIL_CAPABILITY_TABLES.items() if required.issubset(tables))
                missing = sorted(set(_DETAIL_CAPABILITY_TABLES) - set(available))
                schema_version = self._mesh_schema_version(conn) or str(context.source.get("db_schema_version") or "") or None
                result.update(
                    parsed_status="ready" if schema_version == SCHEMA_VERSION and not missing else "legacy",
                    parsed_message="结构化分析结果可用。" if schema_version == SCHEMA_VERSION and not missing else "旧版结构化结果缺少部分能力；可用区域继续只读展示。",
                    schema_version=schema_version,
                    available_capabilities=available,
                    missing_capabilities=missing,
                )
                if "mesh_links" in tables:
                    columns = self._table_columns(conn, "mesh_links")
                    if "link_state" in columns:
                        unmatched_expr = "0"
                        if "peer_ap_name" in columns and {"peer_mac_normalized", "peer_mac_raw"}.intersection(columns):
                            peer_parts = [name for name in ("peer_mac_normalized", "peer_mac_raw") if name in columns]
                            peer_expr = peer_parts[0] if len(peer_parts) == 1 else f"COALESCE({', '.join(peer_parts)})"
                            unmatched_expr = f"COUNT(DISTINCT CASE WHEN COALESCE(peer_ap_name, '') = '' THEN {peer_expr} END)"
                        link = conn.execute(
                            f"SELECT COUNT(*) AS links, SUM(CASE WHEN link_state = 'ACTIVE' THEN 1 ELSE 0 END) AS active, "
                            f"SUM(CASE WHEN link_state = 'STANDBY' THEN 1 ELSE 0 END) AS standby, {unmatched_expr} AS unmatched FROM mesh_links"
                        ).fetchone()
                        result.update({key: int(link[key] or 0) for key in ("links", "active", "standby", "unmatched")})
                if "switch_events" in tables and "event_type" in self._table_columns(conn, "switch_events"):
                    events = conn.execute(
                        "SELECT COUNT(*) AS events, "
                        "SUM(CASE WHEN event_type IN ('LINK_UP', 'ACTIVE_UP') THEN 1 ELSE 0 END) AS link_up, "
                        "SUM(CASE WHEN event_type IN ('LINK_DOWN', 'NO_ACTIVE') THEN 1 ELSE 0 END) AS link_down, "
                        "SUM(CASE WHEN event_type = 'ACTIVE_SWITCH' THEN 1 ELSE 0 END) AS switches FROM switch_events"
                    ).fetchone()
                    result.update({key: int(events[key] or 0) for key in ("events", "link_up", "link_down", "switches")})
                if "active_segments" in tables:
                    result["link_up"] = int(conn.execute("SELECT COUNT(*) FROM active_segments").fetchone()[0] or 0)
                if result["switches"] is not None:
                    result["link_down"] = result["switches"]
                if "parse_issues" in tables:
                    issue_columns = self._table_columns(conn, "parse_issues")
                    if "severity" in issue_columns:
                        issue_counts = conn.execute(
                            "SELECT "
                            "SUM(CASE WHEN UPPER(COALESCE(severity, 'WARNING')) = 'INFO' THEN 1 ELSE 0 END) AS info_count, "
                            "SUM(CASE WHEN UPPER(COALESCE(severity, 'WARNING')) = 'ERROR' THEN 1 ELSE 0 END) AS error_count, "
                            "SUM(CASE WHEN UPPER(COALESCE(severity, 'WARNING')) NOT IN ('INFO', 'ERROR') THEN 1 ELSE 0 END) AS warning_count "
                            "FROM parse_issues"
                        ).fetchone()
                        result.update({key: int(issue_counts[key] or 0) for key in ("info_count", "warning_count", "error_count")})
                    else:
                        result["warning_count"] = int(conn.execute("SELECT COUNT(*) FROM parse_issues").fetchone()[0] or 0)
                if "diagnosis_events" in tables and "category" in self._table_columns(conn, "diagnosis_events"):
                    diagnoses = conn.execute(
                        "SELECT SUM(CASE WHEN LOWER(category) LIKE '%rssi%' THEN 1 ELSE 0 END) AS rssi_anomalies, "
                        "SUM(CASE WHEN LOWER(category) LIKE '%busy%' THEN 1 ELSE 0 END) AS busy_anomalies FROM diagnosis_events"
                    ).fetchone()
                    result["rssi_anomalies"] = int(diagnoses["rssi_anomalies"] or 0)
                    result["busy_anomalies"] = int(diagnoses["busy_anomalies"] or 0)
                builds: list[dict[str, Any]] = []
                if "active_points" in tables:
                    try:
                        builds = self._build_rows(context)
                    except (sqlite3.Error, MeshAnalysisQueryError):
                        LOGGER.debug("旧 MESH active_points 不支持派生建链统计", exc_info=True)
                result["short"] = sum(row.get("build_result") == "short" for row in builds) if builds else None
                result["pingpong"] = sum(bool(row.get("is_pingpong_abnormal")) for row in builds) if builds else None
                result["actionable_warning_count"] = int(result["warning_count"] or 0) + int(result["error_count"] or 0)
        except sqlite3.Error:
            LOGGER.warning("MESH 结构化结果不可读取：%s", context.session_id, exc_info=True)
            result.update(
                parsed_status="unreadable",
                parsed_message="该会话的结构化数据库无法打开；其他会话与原始日志不受影响。",
                available_capabilities=[],
                missing_capabilities=sorted(_DETAIL_CAPABILITY_TABLES),
                actionable_warning_count=1,
            )
        return result

    def _build_rows(self, context: _SessionContext) -> list[dict[str, Any]]:
        return self._build_rows_with_trace(context)

    def _build_rows_with_trace(
        self,
        context: _SessionContext,
        trace_callback: Callable[[str], None] | None = None,
    ) -> list[dict[str, Any]]:
        if context.detail_db is None:
            return []
        stat = context.detail_db.stat()
        try:
            site_params = mesh_analysis_params_to_json(
                load_site_mesh_analysis_params(self.paths, context.site_id)
            )
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            site_params = "{}"
        if trace_callback is None:
            rows = self._build_rows_cached(
                str(context.detail_db),
                stat.st_mtime_ns,
                stat.st_size,
                context.detail_source_id,
                site_params,
                "{}",
            )
        else:
            repository = MeshMrRepository(context.detail_db, read_only=True, trace_callback=trace_callback)
            rows = repository.query_active_link_build_order(
                source_file_id=context.detail_source_id,
                analysis_params=site_params or None,
                fallback_analysis_params="{}",
            )
        return [dict(row) for row in rows]

    def _resolve_detail_source_id(self, detail_db: Path | None, source: dict[str, Any]) -> int:
        index_source_id = int(source["id"])
        if detail_db is None:
            return index_source_id
        try:
            with closing(self._connect_readonly(detail_db)) as conn:
                if not self._table_exists(conn, "source_files"):
                    return index_source_id
                columns = self._table_columns(conn, "source_files")
                selected = [
                    column
                    for column in ("id", "sha256", "original_filename", "archived_filename")
                    if column in columns
                ]
                if "id" not in selected:
                    return index_source_id
                rows = [dict(row) for row in conn.execute(f"SELECT {', '.join(selected)} FROM source_files ORDER BY id")]
        except sqlite3.Error:
            return index_source_id
        if not rows:
            return index_source_id
        source_sha = str(source.get("sha256") or "").strip().casefold()
        if source_sha:
            matched = [row for row in rows if str(row.get("sha256") or "").strip().casefold() == source_sha]
            if len(matched) == 1:
                return int(matched[0]["id"])
        source_names = {
            str(source.get(field) or "").strip().casefold()
            for field in ("original_filename", "archived_filename")
            if str(source.get(field) or "").strip()
        }
        if source_names:
            matched = [
                row
                for row in rows
                if source_names
                & {
                    str(row.get(field) or "").strip().casefold()
                    for field in ("original_filename", "archived_filename")
                }
            ]
            if len(matched) == 1:
                return int(matched[0]["id"])
        if len(rows) == 1:
            return int(rows[0]["id"])
        same_id = next((row for row in rows if int(row["id"]) == index_source_id), None)
        return int(same_id["id"]) if same_id is not None else index_source_id

    @lru_cache(maxsize=16)
    def _build_rows_cached(
        self,
        path: str,
        _mtime_ns: int,
        _size: int,
        source_file_id: int,
        analysis_params_json: str,
        fallback_params_json: str,
    ) -> tuple[dict[str, Any], ...]:
        try:
            repository = MeshMrRepository(Path(path), read_only=True)
            return tuple(
                repository.query_active_link_build_order(
                    source_file_id=source_file_id,
                    analysis_params=analysis_params_json or None,
                    fallback_analysis_params=fallback_params_json,
                )
            )
        except MeshSchemaRebuildRequired as exc:
            raise MeshAnalysisQueryError("MESH 分析数据库正在自动修复，请稍后刷新结果。") from exc

    @staticmethod
    def _chart_repository(context: _SessionContext) -> MeshMrRepository:
        if context.detail_db is None:
            raise MeshAnalysisQueryError("结构化分析结果不存在")
        try:
            return MeshMrRepository(context.detail_db, read_only=True)
        except MeshSchemaRebuildRequired as exc:
            raise MeshAnalysisQueryError("MESH 分析数据库正在自动修复，请稍后刷新结果。") from exc

    def _chart_dto(
        self,
        site_id: str,
        context: _SessionContext,
        payload: dict[str, object],
        *,
        mode: str,
        max_points: int,
        time_from: str,
        time_to: str,
        view_mode: str | None = None,
        include_peer: bool = True,
        include_standby_context: bool = True,
        include_events: bool = True,
        include_station_band: bool = True,
    ) -> MeshPathChartDTO:
        return self._chart_payload_dto(
            site_id,
            context,
            payload,
            mode=mode,
            max_points=max_points,
            time_from=time_from,
            time_to=time_to,
            view_mode=view_mode,
            include_peer=include_peer,
            include_standby_context=include_standby_context,
            include_events=include_events,
            include_station_band=include_station_band,
        )

    @classmethod
    def _with_chart_metrics(
        cls,
        result: MeshPathChartDTO | MeshTracksideSignalChartDTO,
        started: float,
    ) -> MeshPathChartDTO | MeshTracksideSignalChartDTO:
        result = result.model_copy(update={"query_duration_ms": round((perf_counter() - started) * 1000, 3)})
        result = cls._fit_chart_response_budget(result)
        payload_bytes = 0
        for _ in range(2):
            result = result.model_copy(update={"payload_bytes": payload_bytes})
            payload_bytes = len(result.model_dump_json(exclude_none=True).encode("utf-8"))
        if payload_bytes > _MAX_CHART_PAYLOAD_BYTES:
            raise MeshAnalysisPayloadLimitError(
                "MESH 图表已自动降级但仍超过 16 MiB 硬上限，请缩小时间窗口。"
            )
        result = result.model_copy(update={"payload_bytes": payload_bytes})
        LOGGER.debug(
            "MESH_CHART_QUERY_METRICS type=%s duration_ms=%.3f payload_bytes=%d returned_points=%d",
            type(result).__name__,
            result.query_duration_ms,
            payload_bytes,
            result.returned_points,
        )
        return result

    @classmethod
    def _fit_chart_response_budget(
        cls,
        result: MeshPathChartDTO | MeshTracksideSignalChartDTO,
    ) -> MeshPathChartDTO | MeshTracksideSignalChartDTO:
        current = result
        for _ in range(8):
            payload_bytes = len(current.model_dump_json(exclude_none=True).encode("utf-8"))
            if payload_bytes <= _TARGET_CHART_PAYLOAD_BYTES:
                return current
            if isinstance(current, MeshPathChartDTO):
                degraded = cls._degrade_path_chart_once(current)
            else:
                degraded = cls._degrade_trackside_chart_once(current)
            if degraded == current:
                return cls._mark_chart_budget_floor(current, payload_bytes)
            current = degraded
        payload_bytes = len(current.model_dump_json(exclude_none=True).encode("utf-8"))
        return (
            current
            if payload_bytes <= _TARGET_CHART_PAYLOAD_BYTES
            else cls._mark_chart_budget_floor(current, payload_bytes)
        )

    @staticmethod
    def _mark_chart_budget_floor(
        result: MeshPathChartDTO | MeshTracksideSignalChartDTO,
        payload_bytes: int,
    ) -> MeshPathChartDTO | MeshTracksideSignalChartDTO:
        budget = result.response_budget
        reason = (
            f"已达到关键点和序列的最小保留粒度，响应体仍为 "
            f"{payload_bytes / 1024 / 1024:.2f} MiB，未静默扩大返回范围。"
        )
        if reason in budget.degrade_reasons:
            return result
        return result.model_copy(
            update={
                "response_budget": budget.model_copy(
                    update={
                        "lod_level": max(1, budget.lod_level),
                        "degraded": True,
                        "degrade_reasons": [*budget.degrade_reasons, reason],
                    }
                )
            }
        )

    @classmethod
    def _degrade_path_chart_once(cls, result: MeshPathChartDTO) -> MeshPathChartDTO:
        budget = result.response_budget
        level = budget.lod_level + 1
        reasons = list(budget.degrade_reasons)
        updates: dict[str, Any] = {}

        if len(result.events) > 32:
            event_limit = max(32, len(result.events) // 2)
            updates["events"] = cls._spread_sequence(result.events, event_limit)
            reasons.append(f"响应体接近上限，事件从 {len(result.events)} 条降级为 {event_limit} 条")
        elif len(result.location_segments) > 32:
            segment_limit = max(32, len(result.location_segments) // 2)
            updates["location_segments"] = cls._spread_sequence(
                result.location_segments,
                segment_limit,
            )
            reasons.append(
                f"响应体接近上限，位置区段从 {len(result.location_segments)} 段降级为 {segment_limit} 段"
            )
        elif len(result.points) > 100:
            point_limit = max(100, len(result.points) // 2)
            critical = {
                index
                for index, point in enumerate(result.points)
                if point.is_switch or point.is_anomaly or point.gap_before
            }
            selected = set(
                cls._evenly_spread_indices(
                    critical,
                    min(len(critical), point_limit),
                )
            )
            selected.update({0, len(result.points) - 1})
            if len(selected) < point_limit:
                ordinary = set(range(len(result.points))) - selected
                selected.update(
                    cls._evenly_spread_indices(ordinary, point_limit - len(selected))
                )
            selected_points = [result.points[index] for index in sorted(selected)]
            updates.update(
                {
                    "points": selected_points,
                    "returned_points": len(selected_points),
                    "downsampled": True,
                    "effective_max_points": len(selected_points),
                }
            )
            reasons.append(
                f"响应体接近上限，图点从 {len(result.points)} 点自动降级为 {len(selected_points)} 点"
            )
        else:
            stripped_points = [
                point.model_copy(update={"backups": []}) if point.backups else point
                for point in result.points
            ]
            stripped_events = [
                event.model_copy(update={"point_context": None, "busy_point_context": None})
                for event in result.events
            ]
            if stripped_points == result.points and stripped_events == result.events:
                return result
            updates.update({"points": stripped_points, "events": stripped_events})
            reasons.append("响应体接近硬上限，已移除重复的事件点上下文与备用链详情")

        next_events = updates.get("events", result.events)
        next_segments = updates.get("location_segments", result.location_segments)
        next_points = updates.get("points", result.points)
        next_budget = budget.model_copy(
            update={
                "returned_points": len(next_points),
                "returned_events": len(next_events),
                "returned_location_segments": len(next_segments),
                "lod_level": level,
                "degraded": True,
                "degrade_reasons": reasons,
            }
        )
        updates["response_budget"] = next_budget
        return result.model_copy(update=updates)

    @classmethod
    def _degrade_trackside_chart_once(
        cls,
        result: MeshTracksideSignalChartDTO,
    ) -> MeshTracksideSignalChartDTO:
        budget = result.response_budget
        level = budget.lod_level + 1
        reasons = list(budget.degrade_reasons)
        series = list(result.series)
        if len(series) > 16:
            series_limit = max(16, len(series) // 2)
            active = [item for item in series if LINK_STATE_ACTIVE in item.roles_present]
            selected = active[:series_limit]
            if len(selected) < series_limit:
                remaining = [item for item in series if item not in selected]
                selected.extend(cls._spread_sequence(remaining, series_limit - len(selected)))
            series = selected
            reasons.append(
                f"响应体接近上限，AP/Radio 序列从 {len(result.series)} 条降级为 {len(series)} 条"
            )
        else:
            frame_timestamps = sorted(
                {
                    point.timestamp
                    for item in series
                    for point in item.points
                }
            )
            if len(frame_timestamps) <= 20:
                return result
            frame_limit = max(20, len(frame_timestamps) // 2)
            selected_timestamps = set(cls._spread_sequence(frame_timestamps, frame_limit))
            selected_series: list[MeshTracksideSignalSeriesDTO] = []
            for item in series:
                points = cls._select_trackside_points_with_breaks(
                    item.points,
                    lambda point: point.timestamp in selected_timestamps,
                )
                if not points:
                    continue
                selected_series.append(
                    item.model_copy(
                        update={
                            "points": points,
                            "returned_points": len(points),
                        }
                    )
                )
            series = selected_series
            reasons.append(
                f"响应体接近上限，轨旁采样时刻从 {len(frame_timestamps)} 个降级为 {frame_limit} 个"
            )

        returned_points = sum(item.returned_points for item in series)
        returned_frames = len(
            {
                point.timestamp
                for item in series
                for point in item.points
            }
        )
        returned_active = sum(
            point.role == LINK_STATE_ACTIVE for item in series for point in item.points
        )
        returned_standby = sum(
            point.role == LINK_STATE_STANDBY for item in series for point in item.points
        )
        returned_triangle = sum(
            point.link_count == 2 for item in series for point in item.points
        )
        next_budget = budget.model_copy(
            update={
                "returned_points": returned_points,
                "returned_series": len(series),
                "lod_level": level,
                "degraded": True,
                "degrade_reasons": reasons,
            }
        )
        return result.model_copy(
            update={
                "series": series,
                "returned_series": len(series),
                "returned_frames": returned_frames,
                "returned_link_points": returned_points,
                "returned_points": returned_points,
                "returned_active_link_points": returned_active,
                "returned_standby_link_points": returned_standby,
                "returned_triangle_link_points": returned_triangle,
                "downsampled": True,
                "response_budget": next_budget,
            }
        )

    @staticmethod
    def _select_trackside_points_with_breaks(
        points: list[MeshTracksideSignalPointDTO],
        predicate: Callable[[MeshTracksideSignalPointDTO], bool],
    ) -> list[MeshTracksideSignalPointDTO]:
        """Filter a trackside series without losing a break hidden by LOD."""
        selected: list[MeshTracksideSignalPointDTO] = []
        pending_break = False
        previous_run_id: str | None = None
        for point in points:
            if point.break_before:
                pending_break = True
            if not predicate(point):
                continue
            break_before = bool(selected) and bool(
                point.break_before or pending_break or previous_run_id != point.run_id
            )
            selected.append(point.model_copy(update={"break_before": break_before}))
            pending_break = False
            previous_run_id = point.run_id
        return selected

    @classmethod
    def _spread_sequence(cls, values: list[Any], limit: int) -> list[Any]:
        if limit <= 0 or not values:
            return []
        if len(values) <= limit:
            return list(values)
        indices = cls._evenly_spread_indices(set(range(len(values))), limit)
        return [values[index] for index in sorted(indices)]

    def _chart_payload_dto(
        self,
        site_id: str,
        context: _SessionContext,
        payload: dict[str, object],
        *,
        mode: str,
        max_points: int,
        time_from: str,
        time_to: str,
        view_mode: str | None = None,
        include_peer: bool = True,
        include_standby_context: bool = True,
        include_events: bool = True,
        include_station_band: bool = True,
    ) -> MeshPathChartDTO:
        run_segment = dict(payload.get("run_segment") or {})
        peer_segment = dict(payload.get("peer_segment") or {})
        source_first = str(run_segment.get("segment_start") or peer_segment.get("segment_start") or "")
        source_last = str(run_segment.get("segment_end") or peer_segment.get("segment_end") or "")
        resolved_view_mode = self._resolve_chart_view_mode(
            view_mode,
            time_from,
            time_to,
            source_first,
            source_last,
        )
        overview = resolved_view_mode == "overview"
        run_segment["rows"] = self._chart_rows_in_window(run_segment.get("rows"), time_from, time_to)
        peer_segment["rows"] = self._chart_rows_in_window(peer_segment.get("rows"), time_from, time_to)
        run_segment["events"] = self._chart_events_in_window(run_segment.get("events"), time_from, time_to)
        chart = build_chart_payload(peer_segment, run_segment)
        timestamps = list(chart.get("timestamp_labels") or [])
        tags = list(chart.get("timestamp_tags") or [])
        sources = list(chart.get("sample_source_file_ids") or [])
        radios = list(chart.get("sample_radios") or [])
        backups = list(chart.get("standby_links_by_index") or [])
        contexts = list(
            chart.get("main_links_by_index") if mode == "active_path" else chart.get("peer_links_by_index") or []
        )
        active_series = dict(chart.get("active_series") or {})
        peer_series = dict(chart.get("peer_series") or {})
        active_peer_rssi = chart.get("active_peer_rssi")
        no_active_values = chart.get("no_active_indices")
        multi_active_values = chart.get("multi_active_indices")
        switch_values = chart.get("switch_indices")
        no_active = {int(value) for value in (no_active_values if no_active_values is not None else [])}
        multi_active = {int(value) for value in (multi_active_values if multi_active_values is not None else [])}
        switch_indices = {int(value) for value in (switch_values if switch_values is not None else [])}
        events_by_index = dict(chart.get("events_by_index") or {})
        repository_downsampled = bool(run_segment.get("repository_downsampled"))
        # Repository row selection may be downsampled for the visible overlay,
        # but the cached build order is still the authoritative, bounded source
        # for segment identity.  Keep it available to the full RSSI line so a
        # hover on a non-overlay sample can resolve its same-segment context.
        segment_index = self._chart_segment_index(self._build_rows(context))
        ap_map = self._ap_map(site_id)
        metadata = dict(chart.get("metadata") or {})
        continuity_gap = self._number(metadata.get("continuity_gap_seconds"))
        estimated_interval = self._number(metadata.get("estimated_interval_seconds"))
        display_gap_seconds = self._display_gap_seconds(continuity_gap, estimated_interval)
        point_rows: list[dict[str, Any]] = []
        previous_time: datetime | None = None
        previous_source = ""
        previous_segment_sequence: int | None = None
        for index, timestamp in enumerate(timestamps):
            item = dict(contexts[index] or {}) if index < len(contexts) else {}
            source = str(sources[index] if index < len(sources) else item.get("source_file_id") or "")
            radio = self._int(radios[index] if index < len(radios) else item.get("radio"))
            current_time = self._parse_time(timestamp)
            gap_before = bool(previous_source and source != previous_source)
            analysis_gap_before = gap_before
            if previous_time is not None and current_time is not None and continuity_gap is not None:
                analysis_gap_before = analysis_gap_before or (current_time - previous_time).total_seconds() > continuity_gap
            if (
                previous_time is not None
                and current_time is not None
                and display_gap_seconds is not None
                and (current_time - previous_time).total_seconds() > display_gap_seconds
            ):
                gap_before = True
            row_for_segment = {
                "source_file_id": source,
                "sample_time": timestamp,
                "radio": radio,
                "peer_mac_normalized": item.get("peer_mac"),
            }
            segment = self._chart_segment(segment_index, row_for_segment)
            segment_sequence = self._int((segment or {}).get("sequence"))
            if mode == "peer_segment" and previous_segment_sequence is not None and segment_sequence != previous_segment_sequence:
                gap_before = True
                analysis_gap_before = True
            if mode == "active_path":
                local_rssi = self._chart_array_number(active_series.get("active_local_rssi"), index)
                peer_rssi = self._chart_array_number(active_peer_rssi, index)
                local_tx_busy = self._chart_array_number(active_series.get("active_local_tx_busy"), index)
                local_rx_busy = self._chart_array_number(active_series.get("active_local_rx_busy"), index)
                peer_tx_busy = self._chart_array_number(chart.get("active_peer_tx_busy"), index)
                peer_rx_busy = self._chart_array_number(chart.get("active_peer_rx_busy"), index)
                local_signal = self._chart_array_number(chart.get("active_local_signal"), index)
                peer_signal = self._chart_array_number(chart.get("active_peer_signal"), index)
            else:
                local_rssi = self._chart_array_number(peer_series.get("local_rssi"), index)
                peer_rssi = self._chart_array_number(peer_series.get("peer_rssi"), index)
                local_tx_busy = self._chart_array_number(peer_series.get("local_tx_busy"), index)
                local_rx_busy = self._chart_array_number(peer_series.get("local_rx_busy"), index)
                peer_tx_busy = self._chart_array_number(peer_series.get("peer_tx_busy"), index)
                peer_rx_busy = self._chart_array_number(peer_series.get("peer_rx_busy"), index)
                local_signal = self._chart_array_number(peer_series.get("local_signal"), index)
                peer_signal = self._chart_array_number(peer_series.get("peer_signal"), index)
            point_rows.append(
                {
                    "index": index,
                    "item": item,
                    "source": source,
                    "timestamp": str(timestamp),
                    "timestamp_tag": str(tags[index] if index < len(tags) else item.get("timestamp_tag") or ""),
                    "radio": radio,
                    "segment": segment,
                    "segment_sequence": segment_sequence,
                    "local_rssi": local_rssi,
                    "peer_rssi": peer_rssi,
                    "local_signal": local_signal,
                    "peer_signal": peer_signal,
                    "local_tx_busy": local_tx_busy,
                    "peer_tx_busy": peer_tx_busy,
                    "local_rx_busy": local_rx_busy,
                    "peer_rx_busy": peer_rx_busy,
                    "is_switch": index in switch_indices,
                    "is_anomaly": index in no_active or index in multi_active,
                    "gap_before": gap_before,
                    "analysis_gap_before": analysis_gap_before,
                    "backups": backups[index] if index < len(backups) else [],
                }
            )
            previous_source = source
            previous_time = current_time or previous_time
            previous_segment_sequence = segment_sequence
        ambiguous_active_bridge_indices = (
            self._ambiguous_active_bridge_indices(point_rows, multi_active)
            if mode == "active_path"
            else set()
        )
        for index in ambiguous_active_bridge_indices:
            point_rows[index]["bridge_ambiguous_active"] = True
        estimated_interval = self._number(metadata.get("estimated_interval_seconds"))
        fallback_interval_ms = estimated_interval * 1_000 if estimated_interval is not None else None
        maximum_gap_ms = continuity_gap * 1_000 if continuity_gap is not None else None
        local_zero_analysis = analyze_rssi_zero_runs(
            point_rows,
            timestamp_selector=lambda row: row.get("timestamp"),
            value_selector=lambda row: row.get("local_rssi"),
            boundary_before_selector=lambda row: bool(row.get("analysis_gap_before")),
            fallback_sample_interval_ms=fallback_interval_ms,
            maximum_continuous_gap_ms=maximum_gap_ms,
        )
        peer_zero_analysis = analyze_rssi_zero_runs(
            point_rows,
            timestamp_selector=lambda row: row.get("timestamp"),
            value_selector=lambda row: row.get("peer_rssi"),
            boundary_before_selector=lambda row: bool(row.get("analysis_gap_before")),
            fallback_sample_interval_ms=fallback_interval_ms,
            maximum_continuous_gap_ms=maximum_gap_ms,
        )
        for index, zero_run in local_zero_analysis.metadata_by_index.items():
            point_rows[index]["local_rssi_zero_run"] = zero_run.to_payload()
        for index, zero_run in peer_zero_analysis.metadata_by_index.items():
            point_rows[index]["peer_rssi_zero_run"] = zero_run.to_payload()
        sustained_zero_boundaries = {
            *local_zero_analysis.sustained_boundary_indices,
            *peer_zero_analysis.sustained_boundary_indices,
        }
        suppressed_zero_recoveries = {
            *local_zero_analysis.suppressed_recovery_indices,
            *peer_zero_analysis.suppressed_recovery_indices,
        }
        total_points = len(point_rows)
        prepared_events = self._prepare_chart_events(point_rows, events_by_index)
        valid_switch_indices = {
            int(index)
            for row in prepared_events
            for index in (row.get("point_index"), row.get("busy_point_index"))
            if str(row["event"].get("event_type") or "") == "ACTIVE_SWITCH"
            and index is not None
        } if include_events else set()
        requested_max_points = min(max(int(max_points), 10), _MAX_CHART_RENDER_POINTS)
        no_active_values = chart.get("no_active_indices")
        multi_active_values = chart.get("multi_active_indices")
        state_indices = {
            int(value)
            for values in (no_active_values, multi_active_values)
            if values is not None
            for value in values
            if 0 <= int(value) < total_points
        }
        no_active_boundaries = self._state_run_boundary_indices(
            point_rows,
            no_active_values if no_active_values is not None else (),
        )
        multi_active_boundaries = self._state_run_boundary_indices(
            point_rows,
            multi_active_values if multi_active_values is not None else (),
        )
        state_boundaries = no_active_boundaries | multi_active_boundaries
        triangle_link_boundaries = self._link_count_run_boundary_indices(point_rows, 2)
        gap_boundaries = {
            neighbor
            for index, point in enumerate(point_rows)
            if point.get("gap_before")
            for neighbor in (index - 1, index)
            if neighbor >= 0
        }
        critical_indices: set[int] = {
            *no_active_boundaries,
            *multi_active_boundaries,
            *gap_boundaries,
            *sustained_zero_boundaries,
            *suppressed_zero_recoveries,
            *triangle_link_boundaries,
        }
        if not overview and include_events:
            critical_indices.update(valid_switch_indices)
            for key in ("switch_indices", "rapid_flap_indices"):
                values = chart.get(key)
                if values is not None:
                    critical_indices.update(int(value) for value in values)
        critical_indices.difference_update(ambiguous_active_bridge_indices)
        if total_points:
            critical_indices.update((0, total_points - 1))
        effective_max_points = requested_max_points
        natural_second_indices = self._natural_second_indices(
            point_rows,
            value_key="local_rssi",
        )
        if overview:
            indices, downsample_warning = self._overview_trend_render_indices(
                point_rows,
                max_points=effective_max_points,
                critical_indices=critical_indices,
                ordinary_indices=natural_second_indices,
                excluded_indices=state_indices - state_boundaries,
            )
            critical_overflow_reason = None
        else:
            critical_count_before_budget = len(critical_indices)
            guaranteed_critical = {
                *no_active_boundaries,
                *multi_active_boundaries,
                *gap_boundaries,
                *sustained_zero_boundaries,
                *suppressed_zero_recoveries,
                *triangle_link_boundaries,
            }
            if critical_count_before_budget > effective_max_points:
                critical_indices = self._bounded_critical_indices(
                    critical_indices,
                    guaranteed_indices=guaranteed_critical,
                    limit=effective_max_points,
                    total_count=total_points,
                )
            critical_overflow_reason = (
                f"当前窗口关键业务点 {critical_count_before_budget} 个，"
                f"已按预算显示 {len(critical_indices)} 个代表性节点；继续放大可查看完整细节。"
                if critical_count_before_budget > len(critical_indices)
                else None
            )
            trend_indices = self._chart_trend_row_indices(
                point_rows,
                max_points=max(effective_max_points - len(critical_indices), 0),
            )
            indices = [
                int(index)
                for index in prioritized_render_indices(
                    total_points,
                    effective_max_points,
                    critical_indices=critical_indices,
                    trend_indices=trend_indices,
                    ordinary_indices=natural_second_indices,
                    excluded_indices=state_indices - state_boundaries,
                )
            ]
            downsample_warning = None
        returned_indices = set(indices)
        def materialize_response_point(point: dict[str, Any]) -> MeshChartPointDTO:
            return self._materialize_chart_point(
                ap_map,
                context,
                point,
                include_peer=include_peer,
                include_standby_context=include_standby_context,
            )

        returned = []
        for position, index in enumerate(indices):
            point = materialize_response_point(point_rows[index])
            if position and self._chart_gap_between(point_rows, indices[position - 1], index):
                point = point.model_copy(update={"gap_before": True})
            returned.append(point)
        all_location_segments = (
            self._chart_location_segments(ap_map, point_rows)
            if include_station_band
            else []
        )
        location_segments = (
            self._spread_sequence(all_location_segments, _MAX_CHART_LOCATION_SEGMENTS)
            if len(all_location_segments) > _MAX_CHART_LOCATION_SEGMENTS
            else all_location_segments
        )
        anchor_index = self._int(dict(chart.get("metadata") or {}).get("anchor_index"))
        anchor = (
            materialize_response_point(point_rows[anchor_index])
            if anchor_index is not None and 0 <= anchor_index < total_points
            else None
        )
        events: list[MeshChartEventDTO] = []
        for prepared in (prepared_events if include_events else ()):
            event = prepared["event"]
            event_id = int(event.get("id") or 0)
            timestamp = str(event.get("event_time") or event.get("current_sample_time") or "")
            event_segment = self._chart_segment(
                segment_index,
                {
                    "source_file_id": event.get("source_file_id") or context.detail_source_id,
                    "sample_time": timestamp,
                    "radio": event.get("radio"),
                    "peer_mac_normalized": event.get("to_peer_mac"),
                },
            )
            from_location = self._locate_ap(
                ap_map,
                {
                    "peer_ap_name": event.get("from_peer_ap_name"),
                    "peer_mac_normalized": event.get("from_peer_mac"),
                },
            )
            to_location = self._locate_ap(
                ap_map,
                {
                    "peer_ap_name": event.get("to_peer_ap_name"),
                    "peer_mac_normalized": event.get("to_peer_mac"),
                },
            )
            before_point = prepared.get("before_point")
            after_point = prepared.get("after_point")
            event_point = prepared.get("event_point")
            point_index = self._int(prepared.get("point_index"))
            render_aligned = point_index is not None and point_index in returned_indices
            render_point = event_point if render_aligned else None
            busy_point = prepared.get("busy_event_point")
            busy_point_index = self._int(prepared.get("busy_point_index"))
            busy_render_aligned = busy_point_index is not None and busy_point_index in returned_indices
            busy_render_point = busy_point if busy_render_aligned else None
            event_location = self._locate_ap(ap_map, dict((event_point or busy_point or {}).get("item") or {}))
            events.append(
                MeshChartEventDTO(
                    event_id=event_id,
                    timestamp=timestamp,
                    event_type=str(event.get("event_type") or ""),
                    local_radio=self._int(event.get("radio")),
                    from_peer_mac=str(event.get("from_peer_mac") or "") or None,
                    to_peer_mac=str(event.get("to_peer_mac") or "") or None,
                    from_ap_name=self._resolved_ap_name(event, from_location),
                    to_ap_name=self._resolved_ap_name(event, to_location),
                    segment_sequence=self._int((event_segment or {}).get("sequence")),
                    duration_ms=self._int(event.get("observed_window_ms")),
                    point_timestamp=str((render_point or {}).get("timestamp") or "") or None,
                    point_rssi=self._number((render_point or {}).get("local_rssi")),
                    point_context=(
                        materialize_response_point(render_point)
                        if render_point is not None
                        else None
                    ),
                    render_point_timestamp=str((render_point or {}).get("timestamp") or "") or None,
                    render_point_rssi=self._number((render_point or {}).get("local_rssi")),
                    render_aligned=render_aligned,
                    render_busy_point_timestamp=str((busy_render_point or {}).get("timestamp") or "") or None,
                    render_busy_point_index=busy_point_index if busy_render_aligned else None,
                    render_busy_tx_busy=self._number((busy_render_point or {}).get("local_tx_busy")),
                    render_busy_rx_busy=self._number((busy_render_point or {}).get("local_rx_busy")),
                    render_busy_aligned=busy_render_aligned,
                    busy_point_context=(
                        materialize_response_point(busy_render_point)
                        if busy_render_point is not None
                        else None
                    ),
                    before_rssi=self._number((before_point or {}).get("local_rssi")),
                    after_rssi=self._number((after_point or {}).get("local_rssi")),
                    station=event_location.station or None,
                    section=event_location.section or None,
                )
            )
        current_row = next(
            (row for row in reversed(point_rows) if str(dict(row.get("item") or {}).get("status") or "") == "ACTIVE"),
            None,
        )
        current = materialize_response_point(current_row) if current_row else None
        first_time = str(point_rows[0]["timestamp"]) if point_rows else None
        last_time = str(point_rows[-1]["timestamp"]) if point_rows else None
        zero_summary = local_zero_analysis.summary
        source_total_points = int(run_segment.get("total_frames") or total_points)
        source_rows = int(run_segment.get("total_rows") or len(run_segment.get("rows") or []))
        selected_rows = int(run_segment.get("returned_rows") or len(run_segment.get("rows") or []))
        total_events = (
            int(run_segment.get("total_events") or len(prepared_events))
            if include_events
            else 0
        )
        degrade_reasons: list[str] = []
        if critical_overflow_reason:
            degrade_reasons.append(critical_overflow_reason)
        if repository_downsampled:
            degrade_reasons.append(
                f"仓储层已从 {source_rows} 行中按窗口和关键切换时刻选择 {selected_rows} 行"
            )
        if len(prepared_events) < total_events:
            degrade_reasons.append(
                f"切换事件已从 {total_events} 条按时间密度返回 {len(prepared_events)} 条"
            )
        if len(location_segments) < len(all_location_segments):
            degrade_reasons.append(
                f"位置区段已从 {len(all_location_segments)} 段返回 {len(location_segments)} 段"
            )
        if degrade_reasons:
            downsample_warning = " ".join(
                value for value in (downsample_warning, *degrade_reasons) if value
            )
        analysis_gap_count = sum(1 for row in point_rows if row.get("analysis_gap_before"))
        display_gap_count = sum(1 for row in point_rows if row.get("gap_before"))
        display_segment_count = 0
        previous_line_visible = False
        for point in returned:
            line_visible = point.local_rssi is not None
            if line_visible and (not previous_line_visible or point.gap_before):
                display_segment_count += 1
            previous_line_visible = line_visible
        response_budget = MeshChartResponseBudgetDTO(
            target_payload_bytes=_TARGET_CHART_PAYLOAD_BYTES,
            hard_payload_bytes=_MAX_CHART_PAYLOAD_BYTES,
            point_limit=effective_max_points,
            event_limit=_MAX_CHART_EVENTS if include_events else 0,
            location_segment_limit=_MAX_CHART_LOCATION_SEGMENTS if include_station_band else 0,
            series_limit=0,
            source_rows=source_rows,
            selected_rows=selected_rows,
            total_points=source_total_points,
            returned_points=len(returned),
            total_events=total_events,
            returned_events=len(events),
            total_location_segments=len(all_location_segments),
            returned_location_segments=len(location_segments),
            total_series=0,
            returned_series=0,
            lod_level=1 if degrade_reasons else 0,
            degraded=bool(degrade_reasons),
            degrade_reasons=degrade_reasons,
        )
        result = MeshPathChartDTO(
            mode="active_path" if mode == "active_path" else "peer_segment",
            view_mode=resolved_view_mode,
            anchor=anchor,
            points=returned,
            events=events,
            location_segments=location_segments,
            summary=MeshPathChartSummaryDTO(
                current_peer_mac=current.peer_mac if current else None,
                current_peer_ap_name=current.peer_ap_name if current else None,
                current_radio=current.local_radio if current else None,
                sample_count=source_total_points,
                active_count=int(
                    run_segment.get("active_rows")
                    or sum(
                        str(dict(row.get("item") or {}).get("status") or "") == "ACTIVE"
                        for row in point_rows
                    )
                ),
                standby_context_count=sum(len(row.get("backups") or []) for row in point_rows),
                triangle_link_point_count=len(
                    {
                        self._int(value.get("link_id"))
                        for row in point_rows
                        for value in [dict(row.get("item") or {}), *(dict(item) for item in row.get("backups") or [])]
                        if self._int(value.get("link_count")) == 2
                        and self._int(value.get("link_id")) is not None
                    }
                ),
                switch_count=sum(event.event_type == "ACTIVE_SWITCH" for event in events),
                earliest_sample_time=first_time,
                latest_sample_time=last_time,
                first_sample_time=first_time,
                last_sample_time=last_time,
                estimated_interval_seconds=self._number(metadata.get("estimated_interval_seconds")),
                continuity_gap_seconds=continuity_gap,
                display_gap_seconds=display_gap_seconds,
                analysis_gap_count=analysis_gap_count,
                display_gap_count=display_gap_count,
                display_segment_count=display_segment_count,
                suppressed_zero_sample_count=zero_summary.suppressed_sample_count,
                suppressed_zero_run_count=zero_summary.suppressed_run_count,
                sustained_zero_run_count=zero_summary.sustained_run_count,
                sustained_zero_total_duration_ms=zero_summary.sustained_total_duration_ms,
                sustained_zero_longest_duration_ms=zero_summary.sustained_longest_duration_ms,
            ),
            total_points=source_total_points,
            returned_points=len(returned),
            downsampled=len(returned) < source_total_points or repository_downsampled,
            requested_max_points=requested_max_points,
            effective_max_points=effective_max_points,
            downsample_warning=downsample_warning,
            time_from=time_from or first_time,
            time_to=time_to or last_time,
            requested_time_from=time_from or None,
            requested_time_to=time_to or None,
            effective_time_from=first_time,
            effective_time_to=last_time,
            first_sample_time=first_time,
            last_sample_time=last_time,
            total_points_in_range=source_total_points,
            response_budget=response_budget,
        )
        return result

    def _trackside_signal_chart_dto(
        self,
        context: _SessionContext,
        payload: dict[str, object],
        *,
        radio: int | None,
        time_from: str,
        time_to: str,
        view_mode: str | None = None,
        max_points: int,
    ) -> MeshTracksideSignalChartDTO:
        run_segment = dict(payload.get("run_segment") or {})
        resolved_view_mode = self._resolve_chart_view_mode(
            view_mode,
            time_from,
            time_to,
            str(run_segment.get("segment_start") or ""),
            str(run_segment.get("segment_end") or ""),
        )
        rows = self._chart_rows_in_window(run_segment.get("rows"), time_from, time_to)
        rows, fallback_standby_points = self._trackside_rows_with_standby_fallback(
            payload,
            rows,
            public_source_id=context.source_id,
        )
        rows.sort(
            key=lambda row: (
                str(row.get("sample_time") or ""),
                str(row.get("timestamp_tag") or ""),
                self._int(row.get("source_file_id")) or context.source_id,
                self._int(row.get("radio")) or 0,
                int(row.get("id") or 0),
            )
        )
        estimated_interval = self._number(run_segment.get("estimated_interval_seconds"))
        continuity_gap = self._number(run_segment.get("continuity_gap_seconds"))
        ap_map = self._ap_map(context.site_id)
        repository_downsampled = bool(run_segment.get("repository_downsampled"))
        segment_index = (
            {}
            if repository_downsampled
            else self._chart_segment_index(self._build_rows(context))
        )
        groups: dict[tuple[str, int | None], dict[str, Any]] = {}
        frame_items: dict[tuple[int, str, str, int | None], list[dict[str, Any]]] = defaultdict(list)
        observed_frame_keys: set[tuple[int, str, str, int | None]] = set()
        snapshot_items: dict[
            tuple[tuple[int, str, str, int | None], tuple[str, int | None], str],
            dict[str, Any],
        ] = {}
        skipped_missing_identity = 0

        for row in rows:
            role = str(row.get("link_state") or "").upper()
            timestamp = str(row.get("sample_time") or "")
            if not timestamp:
                continue
            timestamp_tag = str(row.get("timestamp_tag") or "")
            source_file_id = self._int(row.get("source_file_id")) or context.source_id
            local_radio = self._int(row.get("radio"))
            frame_key = (source_file_id, timestamp, timestamp_tag, local_radio)
            observed_frame_keys.add(frame_key)
            if role not in {LINK_STATE_ACTIVE, LINK_STATE_STANDBY}:
                continue
            peer_mac = (
                str(
                    row.get("peer_mac_normalized")
                    or row.get("peer_mac")
                    or row.get("peer_mac_raw")
                    or ""
                ).strip()
                or None
            )
            peer_radio_mac = str(row.get("peer_radio_mac") or "").strip() or None
            location = self._locate_ap(
                ap_map,
                {
                    **row,
                    "peer_ap_mac": row.get("peer_ap_mac"),
                    "peer_ap_name": row.get("peer_ap_name"),
                    "peer_mac_normalized": peer_mac,
                    "peer_site": row.get("peer_site"),
                },
            )
            identity_payload = self._identity_payload(row, location)
            ap_mac = self._resolved_ap_mac(row, location)
            peer_name = self._resolved_ap_name(row, location)
            identity = self._trackside_link_identity(
                peer_radio_mac=peer_radio_mac,
                ap_mac=ap_mac,
                peer_mac=peer_mac,
                peer_name=peer_name,
            )
            if not identity:
                skipped_missing_identity += 1
                continue
            station = self._resolved_location_value(row, location, "station")
            section = self._resolved_location_value(row, location, "section")
            series_key = (identity, local_radio)
            peer_rssi = self._number(row.get("peer_rssi_db"))
            peer_signal = self._number(row.get("peer_signal_dbm"))
            data_source = self._trackside_signal_data_source(peer_rssi, peer_signal)
            link_id = self._int(row.get("id") or row.get("link_id"))
            if not data_source:
                # 链路角色是原始事实，不能因为 RSSI 缺失而从当前快照消失。
                # 该点仍以 null 进入序列，使曲线断开，同时让 Tooltip 保留
                # ACTIVE/STANDBY、AP 和 Radio 上下文。
                data_source = "missing"

            segment = self._chart_segment(segment_index, row) if role == LINK_STATE_ACTIVE else None
            item = {
                "series_key": series_key,
                "frame_key": frame_key,
                "row": row,
                "role": role,
                "value": peer_rssi if peer_rssi is not None else peer_signal,
                "repository_break_before": bool(row.get("_trackside_break_before")),
                "point_values": {
                    "timestamp": timestamp,
                    "timestamp_tag": timestamp_tag,
                    "source_file_id": source_file_id,
                    "link_id": link_id,
                    "link_count": self._int(row.get("link_count")),
                    "sample_id": self._int(row.get("sample_id")),
                    "local_radio": local_radio,
                    "role": role,
                    "peer_mac": peer_mac,
                    "peer_ap_name": peer_name,
                    "peer_ap_mac": ap_mac,
                    "peer_radio": str(
                        row.get("peer_radio") or row.get("peer_radio_label") or ""
                    )
                    or None,
                    "peer_radio_mac": peer_radio_mac,
                    **identity_payload,
                    "station": station,
                    "section": section,
                    "peer_rssi": peer_rssi,
                    "local_rssi": self._number(row.get("local_rssi_db")),
                    "peer_signal": peer_signal,
                    "local_signal": self._number(row.get("local_signal_dbm")),
                    "segment_sequence": self._int((segment or {}).get("sequence")),
                    "segment_start": str((segment or {}).get("build_start_time") or "") or None,
                    "segment_end": str((segment or {}).get("build_end_time") or "") or None,
                    "segment_duration_seconds": self._number(
                        (segment or {}).get("main_link_duration_seconds")
                    ),
                    "data_source": data_source,
                },
            }
            sample_key = (frame_key, series_key, role)
            previous_item = snapshot_items.get(sample_key)
            if previous_item is not None:
                previous_has_valid_rssi = previous_item.get("value") not in {None, 0}
                current_has_valid_rssi = item.get("value") not in {None, 0}
                if previous_has_valid_rssi or not current_has_valid_rssi:
                    continue
            snapshot_items[sample_key] = item

        missing_signal_context_points = sum(
            item.get("value") is None for item in snapshot_items.values()
        )
        for item in snapshot_items.values():
            series_key = item["series_key"]
            frame_key = item["frame_key"]
            point_values = item["point_values"]
            peer_name = point_values.get("peer_ap_name")
            peer_mac = point_values.get("peer_mac")
            ap_mac = point_values.get("peer_ap_mac")
            peer_radio_mac = point_values.get("peer_radio_mac")
            station = point_values.get("station")
            section = point_values.get("section")
            identity = series_key[0]
            local_radio = series_key[1]
            group = groups.setdefault(
                series_key,
                {
                    "series_key": series_key,
                    "series_id": f"{identity}:radio:{local_radio if local_radio is not None else 'all'}",
                    "peer_name": peer_name or peer_radio_mac or ap_mac or peer_mac,
                    "peer_mac": peer_mac,
                    "ap_mac": ap_mac,
                    "peer_radio_mac": peer_radio_mac,
                    "radio": local_radio,
                    "station": station,
                    "section": section,
                    "items": [],
                },
            )
            for field, value_text in {
                "peer_name": peer_name,
                "peer_mac": peer_mac,
                "ap_mac": ap_mac,
                "peer_radio_mac": peer_radio_mac,
                "station": station,
                "section": section,
            }.items():
                if value_text and not group.get(field):
                    group[field] = value_text
            group["items"].append(item)
            frame_items[frame_key].append(item)

        warnings: list[str] = []
        if fallback_standby_points:
            warnings.append(
                f"旧结构化数据缺少部分 STANDBY 行，已从真实备链上下文补充 "
                f"{fallback_standby_points} 个备用链路点。"
            )
        if missing_signal_context_points:
            warnings.append(
                f"已保留 {missing_signal_context_points} 个缺少 peer_rssi / peer_signal 的轨旁链路上下文；曲线在这些时刻断开。"
            )
        if skipped_missing_identity:
            warnings.append(
                f"已跳过 {skipped_missing_identity} 个无法确定 Peer/AP/Radio 物理身份的轨旁链路采样点。"
            )

        observed_frames = [
            {
                "key": key,
                "source_file_id": key[0],
                "timestamp": key[1],
                "timestamp_tag": key[2],
                "radio": key[3],
                "items": frame_items.get(key, []),
            }
            for key in sorted(
                observed_frame_keys,
                key=lambda frame_key: (
                    frame_key[1],
                    frame_key[2],
                    frame_key[0],
                    frame_key[3] or 0,
                ),
            )
        ]
        ordered_frames = [frame for frame in observed_frames if frame["items"]]
        materialized: list[dict[str, Any]] = []
        for frame_index, frame in enumerate(ordered_frames):
            frame["index"] = frame_index
            frame["time"] = self._parse_time(str(frame["timestamp"]))
            frame["items"].sort(
                key=lambda item: (
                    0 if item["role"] == LINK_STATE_ACTIVE else 1,
                    str(item["point_values"].get("peer_ap_name") or "").casefold(),
                    str(item["point_values"].get("peer_mac") or ""),
                )
            )
            for item in frame["items"]:
                item["frame_index"] = frame_index
                item["index"] = len(materialized)
                materialized.append(item)

        runs: dict[str, dict[str, Any]] = {}
        last_frame_by_axis: dict[tuple[int, int | None], dict[str, Any]] = {}
        last_by_series: dict[tuple[str, int | None], dict[str, Any]] = {}
        transition_frames: set[int] = set()
        active_switch_frames: set[int] = set()
        anomaly_frames: set[int] = set()
        last_active_by_axis: dict[tuple[int, int | None], dict[str, Any]] = {}
        run_sequence = 0
        role_switch_count = 0

        for frame in observed_frames:
            axis_key = (int(frame["source_file_id"]), frame["radio"])
            previous_frame = last_frame_by_axis.get(axis_key)
            previous_series = set(previous_frame.get("series_keys") or []) if previous_frame else set()
            frame_time = frame.get("time")
            previous_time = previous_frame.get("time") if previous_frame else None
            gap_break = bool(
                continuity_gap is not None
                and previous_time is not None
                and frame_time is not None
                and (frame_time - previous_time).total_seconds() > continuity_gap
            )
            by_series: dict[tuple[str, int | None], list[dict[str, Any]]] = defaultdict(list)
            for item in frame["items"]:
                by_series[item["series_key"]].append(item)
            current_series = set(by_series)
            render_frame_index = frame.get("index")

            for series_key, items in by_series.items():
                previous = last_by_series.get(series_key)
                starts_new_run = bool(
                    previous is None
                    or previous.get("source_file_id") != frame["source_file_id"]
                    or series_key not in previous_series
                    or gap_break
                    or any(item.get("repository_break_before") for item in items)
                )
                if starts_new_run:
                    run_sequence += 1
                current_run_sequence = (
                    run_sequence if starts_new_run else int(previous["run_sequence"])
                )
                run_id = (
                    f"{frame['source_file_id']}:"
                    f"{frame['radio'] if frame['radio'] is not None else 'all'}:"
                    f"{series_key[0]}:{current_run_sequence}"
                )
                current_role = (
                    LINK_STATE_ACTIVE
                    if any(item["role"] == LINK_STATE_ACTIVE for item in items)
                    else LINK_STATE_STANDBY
                )
                if (
                    previous is not None
                    and not starts_new_run
                    and previous.get("role") != current_role
                ):
                    role_switch_count += 1
                    transition_frames.update(
                        {int(previous["frame_index"]), int(render_frame_index)}
                    )

                run = runs.setdefault(
                    run_id,
                    {
                        "run_id": run_id,
                        "run_sequence": current_run_sequence,
                        "series_key": series_key,
                        "items": [],
                    },
                )
                for item_index, item in enumerate(items):
                    point = MeshTracksideSignalPointDTO(
                        **item["point_values"],
                        run_id=run_id,
                        run_sequence=current_run_sequence,
                        break_before=starts_new_run and item_index == 0,
                    )
                    item["run_id"] = run_id
                    item["run_sequence"] = current_run_sequence
                    item["point"] = point
                    run["items"].append(item)
                last_by_series[series_key] = {
                    "source_file_id": frame["source_file_id"],
                    "frame_index": render_frame_index,
                    "run_sequence": current_run_sequence,
                    "run_id": run_id,
                    "role": current_role,
                }

            active_series = {
                item["series_key"]
                for item in frame["items"]
                if item["role"] == LINK_STATE_ACTIVE
            }
            if render_frame_index is not None and len(active_series) != 1:
                anomaly_frames.add(int(render_frame_index))
            if len(active_series) == 1:
                active_series_key = next(iter(active_series))
                previous_active = last_active_by_axis.get(axis_key)
                if previous_active and previous_active.get("series_key") != active_series_key:
                    active_switch_frames.update(
                        {int(previous_active["frame_index"]), int(render_frame_index)}
                    )
                last_active_by_axis[axis_key] = {
                    "series_key": active_series_key,
                    "frame_index": render_frame_index,
                }
            else:
                last_active_by_axis.pop(axis_key, None)
            last_frame_by_axis[axis_key] = {
                "series_keys": current_series,
                "time": frame_time,
            }

        fallback_interval_ms = estimated_interval * 1_000 if estimated_interval is not None else None
        maximum_gap_ms = continuity_gap * 1_000 if continuity_gap is not None else None
        sustained_zero_boundary_frames: set[int] = set()
        suppressed_zero_recovery_frames: set[int] = set()
        suppressed_zero_sample_count = 0
        suppressed_zero_run_count = 0
        sustained_zero_run_count = 0
        sustained_zero_total_duration_ms = 0
        sustained_zero_longest_duration_ms = 0
        for run in runs.values():
            run_items = list(run["items"])
            zero_analysis = analyze_rssi_zero_runs(
                run_items,
                timestamp_selector=lambda item: item["point_values"].get("timestamp"),
                value_selector=lambda item: item.get("value"),
                fallback_sample_interval_ms=fallback_interval_ms,
                maximum_continuous_gap_ms=maximum_gap_ms,
            )
            for item_index, zero_run in zero_analysis.metadata_by_index.items():
                item = run_items[item_index]
                point_updates: dict[str, Any] = {
                    "rssi_zero_run": MeshRssiZeroRunDTO(**zero_run.to_payload()),
                }
                if item["point"].peer_rssi is not None:
                    point_updates["peer_rssi"] = None
                else:
                    point_updates["peer_signal"] = None
                item["point"] = item["point"].model_copy(
                    update=point_updates
                )
            for item_index in zero_analysis.sustained_boundary_indices:
                sustained_zero_boundary_frames.add(int(run_items[item_index]["frame_index"]))
            for item_index in zero_analysis.suppressed_recovery_indices:
                suppressed_zero_recovery_frames.add(int(run_items[item_index]["frame_index"]))
            summary = zero_analysis.summary
            suppressed_zero_sample_count += summary.suppressed_sample_count
            suppressed_zero_run_count += summary.suppressed_run_count
            sustained_zero_run_count += summary.sustained_run_count
            sustained_zero_total_duration_ms += summary.sustained_total_duration_ms
            sustained_zero_longest_duration_ms = max(
                sustained_zero_longest_duration_ms,
                summary.sustained_longest_duration_ms,
            )

        total_frames = len(ordered_frames)
        total_link_points = len(materialized)
        requested_max_frames = min(max(int(max_points), 10), _MAX_CHART_RENDER_POINTS)
        critical_frames: set[int] = set(
            transition_frames
            | active_switch_frames
            | anomaly_frames
            | sustained_zero_boundary_frames
            | suppressed_zero_recovery_frames
        )
        triangle_link_frames = {
            int(frame["index"])
            for frame in ordered_frames
            if any(self._int(item["point_values"].get("link_count")) == 2 for item in frame["items"])
            and (
                int(frame["index"]) == 0
                or not any(
                    self._int(item["point_values"].get("link_count")) == 2
                    for item in ordered_frames[int(frame["index"]) - 1]["items"]
                )
                or int(frame["index"]) == total_frames - 1
                or not any(
                    self._int(item["point_values"].get("link_count")) == 2
                    for item in ordered_frames[int(frame["index"]) + 1]["items"]
                )
            )
        }
        critical_frames.update(triangle_link_frames)
        trend_frames: set[int] = set()
        ordinary_frames = self._natural_second_indices(ordered_frames)
        if total_frames:
            critical_frames.update({0, total_frames - 1})
        for group in groups.values():
            items = list(group["items"])
            if items:
                trend_frames.update(
                    {int(items[0]["frame_index"]), int(items[-1]["frame_index"])}
                )
        for run in runs.values():
            items = list(run["items"])
            if not items:
                continue
            trend_frames.update(
                {int(items[0]["frame_index"]), int(items[-1]["frame_index"])}
            )
            valued = [
                item
                for item in items
                if item.get("value") is not None and item.get("value") != 0
            ]
            if valued:
                trend_frames.add(
                    int(min(valued, key=lambda item: item["value"])["frame_index"])
                )
                trend_frames.add(
                    int(max(valued, key=lambda item: item["value"])["frame_index"])
                )
        if total_frames == 0:
            warnings.append("当前日志没有任何有效 peer_rssi / peer_signal。")
            selected_frame_indices: set[int] = set()
            effective_max_frames = requested_max_frames
        else:
            frame_weights = {
                int(frame["index"]): len(frame.get("items") or [])
                for frame in ordered_frames
            }
            selected_frame_indices, effective_max_frames, budget_warning = self._select_trackside_frames(
                total_frames,
                requested_max_frames,
                critical_frames=critical_frames,
                trend_frames=trend_frames,
                ordinary_frames=ordinary_frames,
                frame_weights=frame_weights,
            )
            if budget_warning:
                warnings.append(budget_warning)
        selected_items = [
            item
            for item in materialized
            if int(item["frame_index"]) in selected_frame_indices
        ]
        selected_point_keys_by_series: dict[
            tuple[str, int | None],
            set[tuple[int | None, str, str, str]],
        ] = defaultdict(set)
        for item in selected_items:
            point = item["point"]
            selected_point_keys_by_series[item["series_key"]].add(
                (point.link_id, point.timestamp, point.timestamp_tag, point.role)
            )
        returned_frames = len(
            {int(item["frame_index"]) for item in selected_items}
        )
        if returned_frames < total_frames:
            warnings.append(
                f"轨旁链路 RSSI 共 {total_link_points} 个有效链路采样点，"
                f"覆盖 {total_frames} 个采样时刻和 {len(groups)} 条 AP/Radio 序列；"
                f"最终返回 {returned_frames} 个采样时刻、{len(selected_items)} 个链路点。"
            )

        selected_by_series: dict[tuple[str, int | None], list[MeshTracksideSignalPointDTO]] = defaultdict(list)
        for group in groups.values():
            selected_point_keys = selected_point_keys_by_series[group["series_key"]]
            selected_by_series[group["series_key"]] = self._select_trackside_points_with_breaks(
                [item["point"] for item in group["items"]],
                lambda point: (
                    point.link_id,
                    point.timestamp,
                    point.timestamp_tag,
                    point.role,
                )
                in selected_point_keys,
            )

        series: list[MeshTracksideSignalSeriesDTO] = []
        for group in sorted(
            groups.values(),
            key=lambda group: int((group.get("items") or [{"index": 0}])[0]["index"]),
        ):
            points = selected_by_series.get(group["series_key"], [])
            if not points:
                continue
            data_sources = {
                item["point"].data_source
                for item in group["items"]
                if item.get("point") and item["point"].data_source
            }
            roles_present = [
                role
                for role in (LINK_STATE_ACTIVE, LINK_STATE_STANDBY)
                if any(
                    item.get("point") and item["point"].role == role
                    for item in group["items"]
                )
            ]
            series.append(
                MeshTracksideSignalSeriesDTO(
                    series_id=group["series_id"],
                    peer_name=group.get("peer_name"),
                    peer_mac=group.get("peer_mac"),
                    ap_mac=group.get("ap_mac"),
                    peer_radio_mac=group.get("peer_radio_mac"),
                    radio=group.get("radio"),
                    station=group.get("station"),
                    section=group.get("section"),
                    roles_present=roles_present,
                    data_source=next(iter(data_sources)) if len(data_sources) == 1 else "mixed" if data_sources else "",
                    total_points=len(group["items"]),
                    returned_points=len(points),
                    points=points,
                )
            )
        returned_link_points = sum(item.returned_points for item in series)
        active_link_points = sum(
            item["role"] == LINK_STATE_ACTIVE for item in materialized
        )
        standby_link_points = sum(
            item["role"] == LINK_STATE_STANDBY for item in materialized
        )
        triangle_link_points = sum(
            self._int(item["point_values"].get("link_count")) == 2
            for item in materialized
        )
        returned_active_link_points = sum(
            item["role"] == LINK_STATE_ACTIVE for item in selected_items
        )
        returned_standby_link_points = sum(
            item["role"] == LINK_STATE_STANDBY for item in selected_items
        )
        returned_triangle_link_points = sum(
            self._int(item["point_values"].get("link_count")) == 2
            for item in selected_items
        )
        source_total_series = (
            int(run_segment.get("source_total_series") or len(groups))
            if repository_downsampled
            else len(groups)
        )
        source_total_frames = (
            int(run_segment.get("source_total_frames") or total_frames)
            if repository_downsampled
            else total_frames
        )
        source_total_link_points = (
            int(run_segment.get("source_total_rows") or total_link_points)
            if repository_downsampled
            else total_link_points
        )
        source_active_link_points = (
            int(run_segment.get("source_active_rows") or active_link_points)
            if repository_downsampled
            else active_link_points
        )
        source_standby_link_points = (
            int(run_segment.get("source_standby_rows") or standby_link_points)
            if repository_downsampled
            else standby_link_points
        )
        source_triangle_link_points = (
            int(run_segment.get("source_triangle_rows") or triangle_link_points)
            if repository_downsampled
            else triangle_link_points
        )
        source_rows = int(run_segment.get("source_total_rows") or total_link_points)
        selected_rows = int(run_segment.get("returned_rows") or len(rows))
        degrade_reasons: list[str] = []
        if repository_downsampled:
            degrade_reasons.append(
                f"仓储层已从 {source_rows} 行中按时间窗口、关键切换帧和序列预算选择 {selected_rows} 行"
            )
            warnings.append(degrade_reasons[-1])
        if source_total_series > len(groups):
            degrade_reasons.append(
                f"AP/Radio 序列已从 {source_total_series} 条返回 {len(groups)} 条"
            )
            warnings.append(degrade_reasons[-1])
        downsampled = returned_frames < source_total_frames or repository_downsampled
        response_budget = MeshChartResponseBudgetDTO(
            target_payload_bytes=_TARGET_CHART_PAYLOAD_BYTES,
            hard_payload_bytes=_MAX_CHART_PAYLOAD_BYTES,
            point_limit=_MAX_TRACKSIDE_LINK_POINTS,
            event_limit=_MAX_CHART_EVENTS,
            location_segment_limit=0,
            series_limit=_MAX_TRACKSIDE_SERIES,
            source_rows=source_rows,
            selected_rows=selected_rows,
            total_points=source_total_link_points,
            returned_points=returned_link_points,
            total_events=int(run_segment.get("total_events") or 0),
            returned_events=int(run_segment.get("returned_events") or 0),
            total_location_segments=0,
            returned_location_segments=0,
            total_series=source_total_series,
            returned_series=len(series),
            lod_level=1 if degrade_reasons else 0,
            degraded=bool(degrade_reasons),
            degrade_reasons=degrade_reasons,
        )

        result = MeshTracksideSignalChartDTO(
            source_id=context.session_id,
            view_mode=resolved_view_mode,
            radio=radio,
            time_range=MeshTracksideSignalRangeDTO(
                start=time_from or str(run_segment.get("segment_start") or "") or None,
                end=time_to or str(run_segment.get("segment_end") or "") or None,
            ),
            series=series,
            events=[],
            warnings=warnings,
            estimated_interval_seconds=estimated_interval,
            continuity_gap_seconds=continuity_gap,
            total_series=source_total_series,
            returned_series=len(series),
            total_frames=source_total_frames,
            returned_frames=returned_frames,
            total_link_points=source_total_link_points,
            returned_link_points=returned_link_points,
            total_link_runs=len(runs),
            active_link_points=source_active_link_points,
            standby_link_points=source_standby_link_points,
            triangle_link_points=source_triangle_link_points,
            returned_active_link_points=returned_active_link_points,
            returned_standby_link_points=returned_standby_link_points,
            returned_triangle_link_points=returned_triangle_link_points,
            role_switch_count=role_switch_count,
            skipped_missing_signal_points=0,
            skipped_missing_identity_points=skipped_missing_identity,
            suppressed_zero_sample_count=suppressed_zero_sample_count,
            suppressed_zero_run_count=suppressed_zero_run_count,
            sustained_zero_run_count=sustained_zero_run_count,
            sustained_zero_total_duration_ms=sustained_zero_total_duration_ms,
            sustained_zero_longest_duration_ms=sustained_zero_longest_duration_ms,
            total_points=source_total_link_points,
            returned_points=returned_link_points,
            downsampled=downsampled,
            requested_max_frames=requested_max_frames,
            effective_max_frames=effective_max_frames,
            requested_max_points=requested_max_frames,
            effective_max_points=effective_max_frames,
            top_n=0,
            included_roles=[LINK_STATE_ACTIVE, LINK_STATE_STANDBY],
            include_standby=True,
            response_budget=response_budget,
        )
        return result

    def _trackside_rows_with_standby_fallback(
        self,
        payload: dict[str, object],
        rows: list[dict[str, Any]],
        *,
        public_source_id: int,
    ) -> tuple[list[dict[str, Any]], int]:
        result = list(rows)
        existing = {
            self._trackside_fallback_identity(row, public_source_id)
            for row in result
            if str(row.get("link_state") or "").upper() == LINK_STATE_STANDBY
        }
        existing_link_ids = {
            (
                self._int(row.get("source_file_id")) or public_source_id,
                str(row.get("sample_time") or ""),
                str(row.get("timestamp_tag") or ""),
                self._int(row.get("radio") or row.get("local_radio")),
                link_id,
            )
            for row in result
            if str(row.get("link_state") or "").upper() == LINK_STATE_STANDBY
            and (link_id := self._int(row.get("id") or row.get("link_id"))) is not None
        }
        fallback_rows: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
        for row in rows:
            for backup in row.get("backups") or []:
                if isinstance(backup, dict):
                    fallback_rows.append((dict(backup), row))

        standby_by_index = payload.get("standby_links_by_index")
        if not isinstance(standby_by_index, list):
            standby_by_index = payload.get("backup_links_by_index")
        if isinstance(standby_by_index, list):
            timestamp_labels = payload.get("timestamp_labels")
            timestamp_tags = payload.get("timestamp_tags")
            source_ids = payload.get("sample_source_file_ids")
            radios = payload.get("sample_radios")
            for index, backups in enumerate(standby_by_index):
                defaults = {
                    "sample_time": self._trackside_sequence_value(timestamp_labels, index),
                    "timestamp_tag": self._trackside_sequence_value(timestamp_tags, index),
                    "source_file_id": self._trackside_sequence_value(source_ids, index)
                    or public_source_id,
                    "radio": self._trackside_sequence_value(radios, index),
                }
                for backup in backups if isinstance(backups, list) else []:
                    if isinstance(backup, dict):
                        fallback_rows.append((dict(backup), defaults))

        added = 0
        for backup, defaults in fallback_rows:
            default_values = defaults or {}
            row = {
                "id": backup.get("link_id"),
                "link_id": backup.get("link_id"),
                "source_file_id": backup.get("source_file_id")
                or default_values.get("source_file_id")
                or public_source_id,
                "sample_time": backup.get("sample_time")
                or backup.get("timestamp")
                or default_values.get("sample_time"),
                "timestamp_tag": backup.get("timestamp_tag")
                or default_values.get("timestamp_tag")
                or "",
                "radio": backup.get("radio")
                or backup.get("local_radio")
                or default_values.get("radio"),
                "link_state": LINK_STATE_STANDBY,
                "peer_mac_normalized": backup.get("peer_mac"),
                "peer_mac_raw": backup.get("peer_mac"),
                "peer_ap_name": backup.get("ap_name") or backup.get("peer_ap_name"),
                "peer_ap_mac": backup.get("ap_mac") or backup.get("peer_ap_mac"),
                "peer_site": backup.get("site") or backup.get("station"),
                "peer_radio": backup.get("peer_radio"),
                "peer_radio_label": backup.get("peer_radio"),
                "peer_radio_mac": backup.get("peer_radio_mac"),
                "local_rssi_db": backup.get("mr_rssi")
                if backup.get("mr_rssi") is not None
                else backup.get("local_rssi"),
                "peer_rssi_db": backup.get("ap_rssi")
                if backup.get("ap_rssi") is not None
                else backup.get("peer_rssi"),
                "local_signal_dbm": backup.get("local_signal"),
                "peer_signal_dbm": backup.get("peer_signal"),
            }
            if not row["sample_time"]:
                continue
            identity = self._trackside_fallback_identity(row, public_source_id)
            link_id = self._int(row.get("id") or row.get("link_id"))
            link_identity = (*identity[:4], link_id) if link_id is not None else None
            if identity in existing or (
                link_identity is not None and link_identity in existing_link_ids
            ):
                continue
            existing.add(identity)
            if link_identity is not None:
                existing_link_ids.add(link_identity)
            result.append(row)
            added += 1
        return result, added

    def _trackside_fallback_identity(
        self,
        row: dict[str, Any],
        public_source_id: int,
    ) -> tuple[int, str, str, int | None, str]:
        return (
            self._int(row.get("source_file_id")) or public_source_id,
            str(row.get("sample_time") or ""),
            str(row.get("timestamp_tag") or ""),
            self._int(row.get("radio") or row.get("local_radio")),
            self._trackside_link_identity(
                peer_radio_mac=str(row.get("peer_radio_mac") or "") or None,
                ap_mac=str(row.get("peer_ap_mac") or row.get("ap_mac") or "") or None,
                peer_mac=str(
                    row.get("peer_mac_normalized")
                    or row.get("peer_mac")
                    or row.get("peer_mac_raw")
                    or ""
                )
                or None,
                peer_name=str(
                    row.get("peer_ap_name") or row.get("ap_name") or ""
                )
                or None,
            )
            or "",
        )

    def _trackside_link_identity(
        self,
        *,
        peer_radio_mac: str | None,
        ap_mac: str | None,
        peer_mac: str | None,
        peer_name: str | None,
    ) -> str | None:
        for prefix, value in (
            ("peer-radio", peer_radio_mac),
            ("ap", ap_mac),
            ("peer", peer_mac),
        ):
            normalized = self._mac_key(value)
            if normalized:
                return f"{prefix}:{normalized}"
        normalized_name = re.sub(r"\s+", " ", str(peer_name or "").strip()).casefold()
        return f"name:{normalized_name}" if normalized_name else None

    @staticmethod
    def _trackside_sequence_value(value: object, index: int) -> object | None:
        if not isinstance(value, (list, tuple)) or index >= len(value):
            return None
        return value[index]

    @staticmethod
    def _trackside_signal_data_source(peer_rssi: float | None, peer_signal: float | None) -> str:
        if peer_rssi is not None:
            return "peer_rssi_db"
        if peer_signal is not None:
            return "peer_signal_dbm"
        return ""

    def _prepare_chart_events(
        self,
        point_rows: list[dict[str, Any]],
        events_by_index: dict[object, object],
    ) -> list[dict[str, Any]]:
        prepared: list[dict[str, Any]] = []
        seen_events: set[int] = set()
        for event_index_value, values in events_by_index.items():
            event_index = self._int(event_index_value)
            for value in values if isinstance(values, list) else []:
                event = dict(value) if isinstance(value, dict) else {}
                event_id = int(event.get("id") or 0)
                if event_id in seen_events:
                    continue
                seen_events.add(event_id)
                before_point = self._chart_event_point(
                    point_rows,
                    event_index,
                    step=-1,
                    expected_peer_mac=str(event.get("from_peer_mac") or ""),
                )
                after_point = self._chart_event_point(
                    point_rows,
                    event_index,
                    step=1,
                    expected_peer_mac=str(event.get("to_peer_mac") or ""),
                )
                event_point = after_point or before_point
                busy_before_point = self._chart_busy_event_point(
                    point_rows,
                    event_index,
                    step=-1,
                    expected_peer_mac=str(event.get("from_peer_mac") or ""),
                )
                busy_after_point = self._chart_busy_event_point(
                    point_rows,
                    event_index,
                    step=1,
                    expected_peer_mac=str(event.get("to_peer_mac") or ""),
                )
                busy_event_point = busy_after_point or busy_before_point
                prepared.append(
                    {
                        "event": event,
                        "before_point": before_point,
                        "after_point": after_point,
                        "event_point": event_point,
                        "point_index": self._int((event_point or {}).get("index")),
                        "busy_event_point": busy_event_point,
                        "busy_point_index": self._int((busy_event_point or {}).get("index")),
                    }
                )
        return prepared

    @classmethod
    def _chart_render_budget(
        cls,
        total_points: int,
        requested_max_points: int,
        switch_indices: set[int],
    ) -> tuple[int, int, set[int], str | None]:
        requested = min(max(int(requested_max_points), 10), _MAX_CHART_RENDER_POINTS)
        valid_switches = {index for index in switch_indices if 0 <= index < total_points}
        if total_points <= requested:
            return requested, requested, valid_switches, None
        endpoints = {index for index in (0, total_points - 1) if 0 <= index < total_points}
        required_count = len(valid_switches | endpoints)
        if required_count <= _MAX_CHART_RENDER_POINTS:
            effective = max(requested, required_count)
            warning = None
            if effective > requested:
                warning = (
                    f"为保留全部 {len(valid_switches)} 个有效切换节点，"
                    f"图表目标点数已从 {requested} 提升到 {effective}。"
                )
            return requested, effective, valid_switches, warning
        raise MeshChartSelectionLimitError(
            critical_count=required_count,
            max_points=_MAX_CHART_RENDER_POINTS,
        )

    @classmethod
    def _select_trackside_frames(
        cls,
        total_frames: int,
        requested_max_frames: int,
        *,
        critical_frames: set[int],
        trend_frames: set[int],
        ordinary_frames: set[int],
        frame_weights: dict[int, int],
    ) -> tuple[set[int], int, str | None]:
        critical = {index for index in critical_frames if 0 <= index < total_frames}
        critical.update({0, total_frames - 1})
        trend = {
            index
            for index in trend_frames
            if 0 <= index < total_frames and index not in critical
        }
        ordinary = {
            index
            for index in ordinary_frames
            if 0 <= index < total_frames and index not in critical and index not in trend
        }
        if len(critical) > _MAX_CHART_RENDER_POINTS:
            raise MeshChartSelectionLimitError(
                critical_count=len(critical),
                max_points=_MAX_CHART_RENDER_POINTS,
            )
        critical_link_points = sum(frame_weights.get(index, 0) for index in critical)
        if critical_link_points > _MAX_TRACKSIDE_LINK_POINTS:
            raise MeshAnalysisPayloadLimitError(
                "轨旁图一级关键帧包含的链路点超过 50,000 个，请缩小时间窗口。"
            )
        effective = min(
            _MAX_CHART_RENDER_POINTS,
            max(int(requested_max_frames), len(critical)),
        )
        candidates = set(
            int(index)
            for index in prioritized_render_indices(
                total_frames,
                effective,
                critical_indices=critical,
                trend_indices=trend,
                ordinary_indices=ordinary,
            )
        )
        if sum(frame_weights.get(index, 0) for index in candidates) <= _MAX_TRACKSIDE_LINK_POINTS:
            warning = (
                "轨旁图关键帧优先，"
                f"目标采样时刻从 {requested_max_frames} 调整为 {effective}。"
                if effective > requested_max_frames
                else None
            )
            return candidates, effective, warning

        selected = set(critical)
        remaining_frames = max(effective - len(selected), 0)
        remaining_link_points = _MAX_TRACKSIDE_LINK_POINTS - critical_link_points
        for tier in (
            trend,
            ordinary,
            set(range(total_frames)) - selected - trend - ordinary,
        ):
            if remaining_frames <= 0 or remaining_link_points <= 0:
                break
            pool_limit = min(len(tier), max(remaining_frames * 2, remaining_frames))
            pool = cls._evenly_spread_indices(tier, pool_limit)
            for value in sorted(pool):
                index = int(value)
                weight = frame_weights.get(index, 0)
                if weight > remaining_link_points:
                    continue
                selected.add(index)
                remaining_frames -= 1
                remaining_link_points -= weight
                if remaining_frames <= 0 or remaining_link_points <= 0:
                    break
        warning = (
            "轨旁图链路点超过 50,000 个安全上限，已优先保留一级关键帧并减少普通趋势帧；"
            f"最终返回 {len(selected)} 个采样时刻、{sum(frame_weights.get(i, 0) for i in selected)} 个链路点。"
        )
        return selected, len(selected), warning

    @staticmethod
    def _evenly_spread_indices(values: set[int], limit: int) -> set[int]:
        ordered = sorted(values)
        if limit <= 0 or not ordered:
            return set()
        if len(ordered) <= limit:
            return set(ordered)
        if limit == 1:
            return {ordered[len(ordered) // 2]}
        return {
            ordered[round(position * (len(ordered) - 1) / (limit - 1))]
            for position in range(limit)
        }

    @classmethod
    def _validate_chart_time_range(cls, time_from: str, time_to: str) -> None:
        start = cls._parse_time(time_from) if time_from else None
        end = cls._parse_time(time_to) if time_to else None
        if time_from and start is None:
            raise MeshAnalysisTimeRangeError("time_from 必须是包含毫秒的有效日志时间")
        if time_to and end is None:
            raise MeshAnalysisTimeRangeError("time_to 必须是包含毫秒的有效日志时间")
        if start is not None and end is not None and start >= end:
            raise MeshAnalysisTimeRangeError("time_from 必须早于 time_to")

    def _chart_location_segments(
        self,
        ap_map: MeshApLocationSnapshot,
        point_rows: list[dict[str, Any]],
    ) -> list[MeshChartLocationSegmentDTO]:
        segments: list[MeshChartLocationSegmentDTO] = []
        current: dict[str, Any] | None = None
        for row in point_rows:
            item = dict(row.get("item") or {})
            if str(item.get("status") or "") != "ACTIVE":
                current = None
                continue
            location = self._locate_ap(
                ap_map,
                {
                    "peer_ap_mac": item.get("ap_mac"),
                    "peer_ap_name": item.get("ap_name"),
                    "peer_mac_normalized": item.get("peer_mac"),
                    "peer_site": item.get("site"),
                },
            )
            station = location.station.strip()
            section = location.section.strip()
            if not station and not section:
                current = None
                continue
            key = (str(row.get("source") or ""), self._int(row.get("radio")), station, section)
            timestamp = str(row.get("timestamp") or "")
            if current is not None and not bool(row.get("gap_before")) and current["key"] == key:
                current["dto"].end_time = timestamp
                current["dto"].mileage_end = location.mileage or current["dto"].mileage_end
                continue
            label = " / ".join(value for value in (station, section) if value)
            dto = MeshChartLocationSegmentDTO(
                start_time=timestamp,
                end_time=timestamp,
                station=station or None,
                section=section or None,
                label=label,
                direction=location.line_side or None,
                mileage_start=location.mileage or None,
                mileage_end=location.mileage or None,
            )
            segments.append(dto)
            current = {"key": key, "dto": dto}
        return segments

    def _chart_event_point(
        self,
        point_rows: list[dict[str, Any]],
        event_index: int | None,
        *,
        step: int,
        expected_peer_mac: str,
    ) -> dict[str, Any] | None:
        if event_index is None or not point_rows:
            return None
        start = event_index if step > 0 else event_index - 1
        reference = point_rows[event_index] if 0 <= event_index < len(point_rows) else None
        reference_source = str((reference or {}).get("source") or "")
        reference_radio = (reference or {}).get("radio")
        index = start
        while 0 <= index < len(point_rows):
            row = point_rows[index]
            if str(row.get("source") or "") != reference_source or row.get("radio") != reference_radio:
                break
            item = dict(row.get("item") or {})
            peer_matches = not expected_peer_mac or self._mac_key(item.get("peer_mac")) == self._mac_key(expected_peer_mac)
            rssi = self._number(row.get("local_rssi"))
            if peer_matches and str(item.get("status") or "") == "ACTIVE" and rssi not in {None, 0}:
                return row
            index += step
        return None

    def _chart_busy_event_point(
        self,
        point_rows: list[dict[str, Any]],
        event_index: int | None,
        *,
        step: int,
        expected_peer_mac: str,
    ) -> dict[str, Any] | None:
        if event_index is None or not point_rows:
            return None
        start = event_index if step > 0 else event_index - 1
        reference = point_rows[event_index] if 0 <= event_index < len(point_rows) else None
        reference_source = str((reference or {}).get("source") or "")
        reference_radio = (reference or {}).get("radio")
        index = start
        while 0 <= index < len(point_rows):
            row = point_rows[index]
            if str(row.get("source") or "") != reference_source or row.get("radio") != reference_radio:
                break
            item = dict(row.get("item") or {})
            peer_matches = not expected_peer_mac or self._mac_key(item.get("peer_mac")) == self._mac_key(expected_peer_mac)
            has_busy = row.get("local_tx_busy") is not None or row.get("local_rx_busy") is not None
            if peer_matches and str(item.get("status") or "") == "ACTIVE" and has_busy:
                return row
            index += step
        return None

    @staticmethod
    def _chart_rows_in_window(value: object, time_from: str, time_to: str) -> list[dict[str, Any]]:
        # Chart builders read rows and can reorder the filtered list independently.
        rows = [row for row in (value or []) if isinstance(row, dict)]
        if time_from:
            rows = [row for row in rows if str(row.get("sample_time") or "") >= time_from]
        if time_to:
            rows = [row for row in rows if str(row.get("sample_time") or "") <= time_to]
        return rows

    @staticmethod
    def _chart_events_in_window(value: object, time_from: str, time_to: str) -> list[dict[str, Any]]:
        events = [dict(row) for row in (value or []) if isinstance(row, dict)]
        if time_from:
            events = [row for row in events if str(row.get("event_time") or "") >= time_from]
        if time_to:
            events = [row for row in events if str(row.get("event_time") or "") <= time_to]
        return events

    def _chart_backup_from_summary(
        self,
        ap_map: MeshApLocationSnapshot,
        row: dict[str, Any],
        public_source_id: int,
    ) -> MeshChartBackupLinkDTO:
        location = self._locate_ap(
            ap_map,
            {
                "peer_ap_mac": row.get("ap_mac"),
                "peer_ap_name": row.get("ap_name"),
                "peer_mac_normalized": row.get("peer_mac"),
                "peer_site": row.get("site"),
            },
        )
        return MeshChartBackupLinkDTO(
            link_id=self._int(row.get("link_id")),
            source_file_id=public_source_id,
            link_count=self._int(row.get("link_count")),
            timestamp=str(row.get("sample_time") or ""),
            timestamp_tag=str(row.get("timestamp_tag") or ""),
            local_radio=self._int(row.get("radio")),
            peer_mac=str(row.get("peer_mac") or ""),
            peer_ap_name=self._resolved_ap_name(row, location),
            peer_ap_mac=self._resolved_ap_mac(row, location),
            peer_radio=str(row.get("peer_radio") or "") or None,
            peer_radio_mac=str(row.get("peer_radio_mac") or "") or None,
            **self._identity_payload(row, location),
            station=self._resolved_location_value(row, location, "station"),
            section=self._resolved_location_value(row, location, "section"),
            local_rssi=self._number(row.get("mr_rssi")),
            peer_rssi=self._number(row.get("ap_rssi")),
            local_signal=self._number(row.get("local_signal")),
            peer_signal=self._number(row.get("peer_signal")),
            local_tx_busy=self._number(row.get("local_tx_busy")),
            peer_tx_busy=self._number(row.get("peer_tx_busy")),
            local_rx_busy=self._number(row.get("local_rx_busy")),
            peer_rx_busy=self._number(row.get("peer_rx_busy")),
        )

    def _materialize_chart_point(
        self,
        ap_map: MeshApLocationSnapshot,
        context: _SessionContext,
        row: dict[str, Any],
        *,
        include_peer: bool = True,
        include_standby_context: bool = True,
    ) -> MeshChartPointDTO:
        item = dict(row.get("item") or {})
        segment = dict(row.get("segment") or {})
        location = self._locate_ap(
            ap_map,
            {
                "peer_ap_mac": item.get("ap_mac"),
                "peer_ap_name": item.get("ap_name"),
                "peer_mac_normalized": item.get("peer_mac"),
                "peer_site": item.get("site"),
            },
        )
        local_zero_run = row.get("local_rssi_zero_run")
        peer_zero_run = row.get("peer_rssi_zero_run")
        return MeshChartPointDTO(
            link_id=self._int(item.get("link_id")),
            source_file_id=context.source_id,
            link_count=self._int(item.get("link_count")),
            timestamp=str(row.get("timestamp") or ""),
            timestamp_tag=str(row.get("timestamp_tag") or ""),
            local_radio=self._int(row.get("radio")),
            link_state=str(item.get("status") or ""),
            peer_mac=str(item.get("peer_mac") or ""),
            peer_ap_name=self._resolved_ap_name(item, location),
            peer_ap_mac=self._resolved_ap_mac(item, location),
            peer_radio=str(item.get("peer_radio") or "") or None,
            peer_radio_mac=str(item.get("peer_radio_mac") or "") or None,
            **self._identity_payload(item, location),
            station=self._resolved_location_value(item, location, "station"),
            section=self._resolved_location_value(item, location, "section"),
            local_rssi=None if local_zero_run else self._number(row.get("local_rssi")),
            peer_rssi=(
                None if peer_zero_run else self._number(row.get("peer_rssi"))
            ) if include_peer else None,
            local_rssi_zero_run=local_zero_run,
            peer_rssi_zero_run=peer_zero_run if include_peer else None,
            local_signal=self._number(row.get("local_signal")),
            peer_signal=self._number(row.get("peer_signal")) if include_peer else None,
            local_tx_busy=self._number(row.get("local_tx_busy")),
            peer_tx_busy=self._number(row.get("peer_tx_busy")) if include_peer else None,
            local_rx_busy=self._number(row.get("local_rx_busy")),
            peer_rx_busy=self._number(row.get("peer_rx_busy")) if include_peer else None,
            establish_time=str(item.get("establish_time") or "") or None,
            segment_sequence=self._int(row.get("segment_sequence")),
            segment_start=str(segment.get("build_start_time") or "") or None,
            segment_end=str(segment.get("build_end_time") or "") or None,
            segment_duration_seconds=self._number(segment.get("main_link_duration_seconds")),
            is_switch=bool(row.get("is_switch")),
            is_anomaly=bool(row.get("is_anomaly")),
            bridge_ambiguous_active=bool(row.get("bridge_ambiguous_active")),
            gap_before=bool(row.get("gap_before")),
            backups=[
                self._chart_backup_from_summary(ap_map, dict(backup), context.source_id)
                for backup in row.get("backups") or []
            ] if include_standby_context else [],
        )

    def _chart_segment(
        self,
        segment_index: dict[
            tuple[int | None, int | None, str],
            tuple[list[str], list[dict[str, Any]]],
        ],
        row: dict[str, Any],
    ) -> dict[str, Any] | None:
        timestamp = str(row.get("sample_time") or "")
        source = self._int(row.get("source_file_id"))
        radio = self._int(row.get("radio"))
        peer = self._mac_key(row.get("peer_mac_normalized") or row.get("peer_mac_raw"))
        starts, segments = segment_index.get((source, radio, peer), ([], []))
        position = bisect_right(starts, timestamp) - 1
        if position < 0:
            return None
        segment = segments[position]
        return segment if timestamp <= str(segment.get("build_end_time") or "") else None

    def _chart_segment_index(
        self,
        segments: list[dict[str, Any]],
    ) -> dict[
        tuple[int | None, int | None, str],
        tuple[list[str], list[dict[str, Any]]],
    ]:
        grouped: dict[tuple[int | None, int | None, str], list[dict[str, Any]]] = defaultdict(list)
        for segment in segments:
            key = (
                self._int(segment.get("source_file_id")),
                self._int(segment.get("radio")),
                self._mac_key(segment.get("active_peer_mac")),
            )
            grouped[key].append(segment)
        result: dict[
            tuple[int | None, int | None, str],
            tuple[list[str], list[dict[str, Any]]],
        ] = {}
        for key, rows in grouped.items():
            ordered = sorted(rows, key=lambda item: str(item.get("build_start_time") or ""))
            result[key] = (
                [str(item.get("build_start_time") or "") for item in ordered],
                ordered,
            )
        return result

    @staticmethod
    def _natural_second_indices(
        points: list[dict[str, Any]],
        *,
        value_key: str | None = None,
    ) -> set[int]:
        selected: dict[datetime, tuple[int, int]] = {}
        for index, point in enumerate(points):
            timestamp = MeshAnalysisQueryService._parse_time(point.get("timestamp"))
            if timestamp is None:
                continue
            priority = 0
            if value_key is not None:
                value = MeshAnalysisQueryService._number(point.get(value_key))
                priority = 1 if value is not None and value != 0 else 0
            second = timestamp.replace(microsecond=0)
            previous = selected.get(second)
            if previous is None or (priority, index) >= previous:
                selected[second] = (priority, index)
        return {index for _priority, index in selected.values()}

    @staticmethod
    def _ambiguous_active_bridge_indices(
        points: list[dict[str, Any]],
        multi_active_indices: set[int],
    ) -> set[int]:
        bridged: set[int] = set()
        for index in multi_active_indices:
            if index <= 0 or index >= len(points) - 1:
                continue
            if index - 1 in multi_active_indices or index + 1 in multi_active_indices:
                continue
            current = points[index]
            following = points[index + 1]
            if current.get("gap_before") or following.get("gap_before"):
                continue
            if not points[index - 1].get("item") or not following.get("item"):
                continue
            bridged.add(index)
        return bridged

    @staticmethod
    def _important_chart_row_indices(points: list[dict[str, Any]]) -> set[int]:
        important = {
            index
            for index, point in enumerate(points)
            if point.get("is_switch") or point.get("is_anomaly") or point.get("gap_before")
        }
        for index in range(1, len(points)):
            if points[index].get("segment_sequence") != points[index - 1].get("segment_sequence"):
                important.update((index - 1, index))
        for field in ("local_rssi", "peer_rssi", "local_tx_busy", "local_rx_busy", "peer_tx_busy", "peer_rx_busy"):
            values = [
                (index, point.get(field))
                for index, point in enumerate(points)
                if point.get(field) is not None
                and (field not in {"local_rssi", "peer_rssi"} or point.get(field) != 0)
            ]
            if values:
                important.add(min(values, key=lambda item: item[1])[0])
                important.add(max(values, key=lambda item: item[1])[0])
        return important

    @staticmethod
    def _evenly_spaced_indices(
        values: set[int],
        limit: int,
        *,
        total_count: int,
    ) -> set[int]:
        """Return stable representatives without expanding a caller's render budget."""
        ordered = sorted(index for index in values if 0 <= index < total_count)
        if limit <= 0 or not ordered:
            return set()
        if len(ordered) <= limit:
            return set(ordered)
        if limit == 1:
            return {ordered[0]}
        positions = {
            round(position * (len(ordered) - 1) / (limit - 1))
            for position in range(limit)
        }
        return {ordered[position] for position in positions}

    @staticmethod
    def _state_run_boundary_indices(
        points: list[dict[str, Any]],
        state_indices: object,
    ) -> set[int]:
        """Keep only start/end points of continuous NO_ACTIVE or MULTI_ACTIVE runs.

        A status that persists for thousands of samples is visually a single state
        interval.  Treating every raw frame as a first-tier point defeats the
        requested sampling budget and can overflow the response body.
        """
        total_count = len(points)
        candidates = sorted(
            {
                int(value)
                for value in state_indices  # type: ignore[union-attr]
                if 0 <= int(value) < total_count
            }
        )
        if not candidates:
            return set()

        boundaries: set[int] = set()
        run_start = candidates[0]
        previous = candidates[0]
        for index in candidates[1:]:
            continuous = index == previous + 1 and not points[index].get("gap_before")
            if not continuous:
                boundaries.update((run_start, previous))
                run_start = index
            previous = index
        boundaries.update((run_start, previous))
        return boundaries

    @staticmethod
    def _link_count_run_boundary_indices(
        points: list[dict[str, Any]],
        link_count: int,
    ) -> set[int]:
        """Keep the boundaries of a positive LinkCnt topology state after sampling."""
        matching = {
            index
            for index, point in enumerate(points)
            if MeshAnalysisQueryService._int(dict(point.get("item") or {}).get("link_count")) == link_count
        }
        return MeshAnalysisQueryService._state_run_boundary_indices(points, matching)

    @classmethod
    def _chart_trend_row_indices(
        cls,
        points: list[dict[str, Any]],
        *,
        max_points: int,
        preserve_segments: bool = False,
    ) -> set[int]:
        """Return bounded tier-two transitions and bucket min/max representatives."""
        if max_points <= 0 or not points:
            return set()

        if preserve_segments:
            return cls._chart_segment_trend_indices(points, max_points=max_points)
        transitions: set[int] = set()
        for index in range(1, len(points)):
            previous = points[index - 1]
            current = points[index]
            if current.get("segment_sequence") != previous.get("segment_sequence"):
                transitions.update((index - 1, index))
            if current.get("peer_mac") != previous.get("peer_mac"):
                transitions.update((index - 1, index))
        if len(transitions) >= max_points:
            return cls._evenly_spaced_indices(
                transitions,
                max_points,
                total_count=len(points),
            )

        trend = set(transitions)
        remaining = max_points - len(trend)
        fields = (
            "local_rssi",
            "peer_rssi",
            "local_tx_busy",
            "local_rx_busy",
            "peer_tx_busy",
            "peer_rx_busy",
        )
        bucket_count = max(1, remaining // (2 * len(fields)))
        bucket_size = max(math.ceil(len(points) / bucket_count), 1)
        extrema: set[int] = set()
        for field in fields:
            for start in range(0, len(points), bucket_size):
                bucket = [
                    (index, cls._number(point.get(field)))
                    for index, point in enumerate(points[start : start + bucket_size], start)
                    if point.get(field) is not None
                    and (field not in {"local_rssi", "peer_rssi"} or point.get(field) != 0)
                ]
                if not bucket:
                    continue
                extrema.add(min(bucket, key=lambda item: item[1])[0])
                extrema.add(max(bucket, key=lambda item: item[1])[0])
        if len(extrema) > remaining:
            extrema = cls._evenly_spaced_indices(
                extrema,
                remaining,
                total_count=len(points),
            )
        trend.update(extrema)
        return trend

    @classmethod
    def _chart_segment_trend_indices(cls, points: list[dict[str, Any]], *, max_points: int) -> set[int]:
        segments: list[list[int]] = []
        current: list[int] = []
        for index, point in enumerate(points):
            valid = point.get("local_rssi") is not None
            if not valid:
                if current:
                    segments.append(current)
                    current = []
                continue
            if current and (point.get("gap_before") or cls._chart_gap_between(points, current[-1], index)):
                segments.append(current)
                current = []
            current.append(index)
        if current:
            segments.append(current)
        if not segments or max_points <= 0:
            return set()
        required = {segment[0] for segment in segments} | {segment[-1] for segment in segments}
        if len(required) >= max_points:
            return cls._evenly_spaced_indices(required, max_points, total_count=len(points))
        selected = set(required)
        remaining = max_points - len(selected)
        candidates = {index for segment in segments for index in segment} - selected
        selected.update(cls._evenly_spaced_indices(candidates, remaining, total_count=len(points)))
        return selected

    @classmethod
    def _resolve_chart_view_mode(
        cls,
        view_mode: str | None,
        time_from: str,
        time_to: str,
        source_first: str | None,
        source_last: str | None,
    ) -> str:
        """Decide Overview vs Window from the request, not only from empty bounds."""
        if view_mode in ("overview", "window"):
            return view_mode
        if not time_from and not time_to:
            return "overview"
        if source_first and source_last:
            first = cls._parse_time(source_first)
            last = cls._parse_time(source_last)
            requested_first = cls._parse_time(time_from) if time_from else first
            requested_last = cls._parse_time(time_to) if time_to else last
            if (
                first is not None
                and last is not None
                and requested_first is not None
                and requested_last is not None
                and abs((requested_first - first).total_seconds()) <= 2.0
                and abs((last - requested_last).total_seconds()) <= 2.0
            ):
                return "overview"
        return "window"

    @classmethod
    def _bounded_critical_indices(
        cls,
        critical_indices: set[int],
        *,
        guaranteed_indices: set[int],
        limit: int,
        total_count: int,
    ) -> set[int]:
        """Cap critical candidates before strict selection so long windows degrade."""
        if limit <= 0 or total_count <= 0:
            return set()
        guaranteed = {
            index
            for index in guaranteed_indices
            if 0 <= index < total_count
        }
        guaranteed.update({0, total_count - 1})
        if len(guaranteed) >= limit:
            return cls._evenly_spaced_indices(
                guaranteed,
                limit,
                total_count=total_count,
            )
        candidates = {
            index
            for index in critical_indices
            if 0 <= index < total_count
        } - guaranteed
        sampled = cls._evenly_spaced_indices(
            candidates,
            limit - len(guaranteed),
            total_count=total_count,
        )
        return guaranteed | sampled

    @classmethod
    def _overview_trend_render_indices(
        cls,
        points: list[dict[str, Any]],
        *,
        max_points: int,
        critical_indices: set[int],
        ordinary_indices: set[int],
        excluded_indices: set[int],
    ) -> tuple[list[int], str | None]:
        """Build the Overview main line from a time-bucket RSSI skeleton.

        The main RSSI line is produced only from timestamp + valid ACTIVE
        local_rssi values: every time bucket keeps its first/last sample and an
        evenly spread subset also keeps local min/max, so the full-day trend
        reads as one continuous polyline.  Business annotations (switches,
        triangles, anomalies) use the independent event/overlay budget and never
        enter the line selection; real display gaps are propagated as null
        breaks by _chart_gap_between, not by line-point selection.
        """
        total_points = len(points)
        if not total_points:
            return [], None
        limit = min(max(int(max_points), 2), total_points)
        selected = cls._overview_line_bucket_indices(
            points,
            max_points=limit,
            excluded_indices=excluded_indices,
        )
        if len(selected) < limit:
            remaining = limit - len(selected)
            ordinary_candidates = set(ordinary_indices) - selected - set(excluded_indices)
            if len(ordinary_candidates) > remaining:
                ordinary_candidates = cls._evenly_spaced_indices(
                    ordinary_candidates,
                    remaining,
                    total_count=total_points,
                )
            selected.update(ordinary_candidates)
        if len(selected) < limit:
            remaining = limit - len(selected)
            candidates = set(range(total_points)) - selected - set(excluded_indices)
            if len(candidates) > remaining:
                candidates = cls._evenly_spaced_indices(
                    candidates,
                    remaining,
                    total_count=total_points,
                )
            selected.update(candidates)
        if len(selected) > limit:
            selected = cls._evenly_spaced_indices(selected, limit, total_count=total_points)
        warning = (
            f"Overview 按全天时间桶保留 {len(selected)} 个 RSSI 趋势折线点（首尾、峰谷）；"
            "切换、三角链路、异常使用独立事件预算，不参与主线选点。"
        ) if total_points > limit else None
        return sorted(selected), warning

    @classmethod
    def _overview_line_bucket_indices(
        cls,
        points: list[dict[str, Any]],
        *,
        max_points: int,
        excluded_indices: set[int] | None = None,
    ) -> set[int]:
        """Time-bucket min/max-preserving skeleton for the Overview RSSI line.

        Only samples with a valid local_rssi participate.  Buckets are spread
        over the first-to-last valid time span; every non-empty bucket keeps
        first and last, then an evenly spread subset of buckets contributes
        local min/max representatives up to the point budget.  The result is
        time-ordered and never interpolates synthetic RSSI values.
        """
        excluded = excluded_indices or set()
        valid: list[tuple[datetime, int]] = []
        for index, point in enumerate(points):
            if index in excluded:
                continue
            value = cls._number(point.get("local_rssi"))
            timestamp = cls._parse_time(point.get("timestamp"))
            if timestamp is None or value is None:
                continue
            valid.append((timestamp, index))
        if not valid:
            return set()
        valid.sort(key=lambda item: item[0])
        limit = min(max(int(max_points), 2), len(points))
        if len(valid) <= limit:
            return {index for _timestamp, index in valid}
        bucket_count = max(2, min(limit // 3, 900))
        start = valid[0][0]
        end = valid[-1][0]
        span_seconds = max((end - start).total_seconds(), 1.0)
        buckets: list[list[int]] = [[] for _ in range(bucket_count)]
        for timestamp, index in valid:
            position = int((timestamp - start).total_seconds() / span_seconds * bucket_count)
            buckets[min(position, bucket_count - 1)].append(index)
        selected: set[int] = set()
        for bucket in buckets:
            if bucket:
                selected.update((bucket[0], bucket[-1]))
        remaining = limit - len(selected)
        if remaining > 0:
            minmax_candidates: list[int] = []
            for bucket in buckets:
                if len(bucket) < 3:
                    continue
                values = [(cls._number(points[index].get("local_rssi")), index) for index in bucket]
                candidates = {min(values)[1], max(values)[1]} - selected
                minmax_candidates.extend(sorted(candidates))
            if len(minmax_candidates) > remaining:
                minmax_candidates = cls._spread_sequence(minmax_candidates, remaining)
            selected.update(minmax_candidates)
        return selected

    @staticmethod
    def _display_gap_seconds(
        continuity_gap: float | None,
        estimated_interval: float | None,
    ) -> float:
        """Display continuity threshold derived from the source log cadence.

        Analysis continuity (continuity_gap) stays untouched and keeps serving
        link/switch diagnostics; the chart line only breaks on real holes, so
        ordinary 2s/5s sampling jitter stays connected.  A hole longer than
        10x the analysis gap (with a 60s floor) is a real display break;
        NO_ACTIVE / missing RSSI samples break independently via nulls.
        """
        gap = continuity_gap or 0.0
        interval = estimated_interval or 0.0
        return max(gap * 10.0, interval * 20.0, 60.0)

    @staticmethod
    def _chart_gap_between(points: list[dict[str, Any]], previous_index: int, current_index: int) -> bool:
        if current_index <= previous_index:
            return False
        return any(
            bool(points[index].get("gap_before")) or points[index].get("local_rssi") is None
            for index in range(previous_index + 1, current_index + 1)
        )

    @classmethod
    def _chart_array_number(cls, values: object, index: int) -> float | None:
        if values is None:
            return None
        try:
            number = cls._number(values[index])
        except (IndexError, KeyError, TypeError):
            return None
        return number if number is not None and math.isfinite(number) else None

    def _artifact_candidates(self, context: _SessionContext) -> list[_ArtifactCandidate]:
        result: list[_ArtifactCandidate] = []
        if context.raw_path is not None:
            path = context.raw_path
            stat = path.stat()
            relative = path.relative_to(context.mr_root).as_posix()
            dto = MeshReportArtifactDTO(
                artifact_id=self._artifact_id(
                    context.session_id,
                    "raw_mesh_log",
                    relative,
                ),
                artifact_type="raw_mesh_log",
                name=path.name,
                size_bytes=stat.st_size,
                modified_at=self._mtime(stat.st_mtime),
                deletable=False,
            )
            result.append(_ArtifactCandidate(dto=dto, path=path))
        for artifact in self._bound_report_artifacts(context):
            if (
                not artifact.completed
                or not artifact.path.is_file()
                or artifact.path.is_symlink()
            ):
                continue
            stat = artifact.path.stat()
            kind = (
                "analysis_report"
                if artifact.path.suffix.casefold() == ".xlsx"
                else "package"
            )
            result.append(
                _ArtifactCandidate(
                    dto=MeshReportArtifactDTO(
                        artifact_id=artifact.artifact_id,
                        artifact_type=kind,
                        name=artifact.display_name,
                        size_bytes=stat.st_size,
                        modified_at=self._mtime(stat.st_mtime),
                        deletable=True,
                    ),
                    path=artifact.path,
                    manifest_path=artifact.manifest_path,
                )
            )
        return sorted(result, key=lambda item: (item.dto.artifact_type, item.dto.name))

    def session_report_delete_targets(
        self,
        site_id: str,
        session_id: str,
    ) -> tuple[list[Path], int]:
        context = self._context(site_id, session_id)
        targets: list[Path] = []
        report_count = 0
        for artifact in self._bound_report_artifacts(context):
            report_count += int(artifact.path.is_file())
            targets.append(artifact.path)
            targets.append(artifact.manifest_path)
        return list(dict.fromkeys(targets)), report_count

    def _bound_report_artifacts(
        self,
        context: _SessionContext,
    ) -> list[_BoundReportArtifact]:
        manifest_root = (
            self.paths.rail_transit_root(context.site_id)
            / "web_artifacts"
            / "manifests"
        ).resolve()
        if not manifest_root.is_dir():
            return []
        site_root = self.paths.site_dir(context.site_id).resolve()
        output_root = self.paths.mesh_mr_export_dir(
            context.site_id,
            context.safe_folder_name,
        ).resolve()
        expected_types = {
            "mesh_analysis_report": "web_export_mesh_analysis_report",
            "mesh_link_detail_export": "web_export_mesh_link_detail_export",
            "mesh_raw_link_export": "web_export_mesh_raw_link_export",
        }
        artifacts: list[_BoundReportArtifact] = []
        for manifest_path in manifest_root.glob("*.json"):
            if manifest_path.is_symlink():
                continue
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                artifact_id = str(UUID(str(data.get("artifact_id") or "")))
                if manifest_path.resolve() != (manifest_root / f"{artifact_id}.json").resolve():
                    continue
                source = str(data.get("source") or "")
                context_data = data.get("context")
                if (
                    data.get("site_id") != context.site_id
                    or data.get("owner") != "web_rail_transit"
                    or data.get("task_source") != "local"
                    or expected_types.get(source) != data.get("task_type")
                    or not isinstance(context_data, dict)
                    or context_data.get("kind") != "mesh_analysis_session"
                    or context_data.get("session_id") != context.session_id
                ):
                    continue
                relative = Path(str(data.get("relative_path") or ""))
                if relative.is_absolute():
                    continue
                output = (site_root / relative).resolve()
                if (
                    not self._within(output, output_root)
                    or output.suffix.casefold() not in _ALLOWED_OUTPUT_SUFFIXES
                    or output.name != str(data.get("file_name") or "")
                ):
                    continue
                artifacts.append(
                    _BoundReportArtifact(
                        artifact_id=artifact_id,
                        artifact_type=str(data.get("artifact_type") or ""),
                        display_name=str(
                            data.get("display_name")
                            or data.get("file_name")
                            or output.name
                        ),
                        path=output,
                        manifest_path=manifest_path.resolve(),
                        completed=data.get("completed") is True,
                    )
                )
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                continue
        return artifacts

    def ap_location_snapshot(self, site_id: str) -> MeshApLocationSnapshot:
        try:
            return self.location_service.snapshot(site_id)
        except (OSError, ValueError, sqlite3.Error):
            return MeshApLocationSnapshot()

    def _ap_map(self, site_id: str) -> MeshApLocationSnapshot:
        return self.ap_location_snapshot(site_id)

    @staticmethod
    def _locate_ap(ap_map: MeshApLocationSnapshot, row: dict[str, Any]) -> MeshApLocation:
        return ap_map.resolve(row)

    @classmethod
    def _identity_payload(
        cls,
        row: dict[str, Any],
        location: MeshApLocation | None = None,
    ) -> dict[str, Any]:
        physical_mac = str(
            row.get("canonical_ap_mac")
            or row.get("peer_ap_mac")
            or row.get("ap_mac")
            or (location.mac if location is not None else "")
            or ""
        ).strip()
        explicit_status = str(
            row.get("peer_identity_status")
            or row.get("identity_status")
            or ""
        ).strip().casefold()
        if (
            explicit_status == "unresolved"
            and location is not None
            and location.identity_status == "matched"
            and location.mac
        ):
            status = "matched"
        elif explicit_status in {"matched", "unresolved", "ambiguous"}:
            status = explicit_status
        elif (
            location is not None
            and location.identity_status == "ambiguous"
        ):
            status = "ambiguous"
        elif (
            location is not None
            and location.identity_status == "matched"
            and location.mac
        ):
            status = "matched"
        else:
            status = "unresolved"
        if status == "matched" and not physical_mac:
            status = "unresolved"
        source = str(
            row.get("peer_identity_source")
            or row.get("identity_source")
            or row.get("peer_resolve_source")
            or (location.identity_source if location is not None else "")
            or ""
        ).strip()
        rule = str(
            row.get("peer_match_rule")
            or row.get("identity_rule")
            or row.get("match_rule")
            or ""
        ).strip()
        reason = str(
            row.get("peer_identity_reason")
            or row.get("identity_reason")
            or (location.identity_reason if location is not None else "")
            or ""
        ).strip()
        if status == "matched" and location is not None and location.identity_status == "matched":
            reason = str(location.identity_reason or "").strip()
        confidence = cls._int(
            row.get("peer_match_confidence")
            if row.get("peer_match_confidence") is not None
            else row.get("identity_confidence")
        ) or 0
        return {
            "identity_status": status,
            "identity_source": source or None,
            "identity_rule": rule or None,
            "identity_confidence": confidence,
            "identity_reason": reason or None,
        }

    @classmethod
    def _resolved_ap_mac(
        cls,
        row: dict[str, Any],
        location: MeshApLocation | None = None,
    ) -> str | None:
        if cls._identity_payload(row, location)["identity_status"] != "matched":
            return None
        return (
            str(
                row.get("canonical_ap_mac")
                or row.get("peer_ap_mac")
                or row.get("ap_mac")
                or (location.mac if location is not None else "")
                or ""
            ).strip()
            or None
        )

    @classmethod
    def _resolved_ap_name(
        cls,
        row: dict[str, Any],
        location: MeshApLocation | None = None,
    ) -> str | None:
        if cls._resolved_ap_mac(row, location) is None:
            return None
        return (
            str(
                row.get("resolved_ap_name")
                or row.get("peer_ap_name")
                or row.get("ap_name")
                or (location.name if location is not None else "")
                or ""
            ).strip()
            or None
        )

    @classmethod
    def _resolved_location_value(
        cls,
        row: dict[str, Any],
        location: MeshApLocation | None,
        field: str,
    ) -> str | None:
        if cls._resolved_ap_mac(row, location) is None:
            return None
        fallback_fields = {
            "station": ("peer_site", "station", "belong_station"),
            "section": ("peer_section", "section", "belong_section"),
            "mileage": ("mileage", "peer_location"),
            "line_side": ("line_side", "peer_direction", "direction"),
        }
        location_value = str(getattr(location, field, "") if location is not None else "").strip()
        if location_value:
            return location_value
        return next(
            (
                str(row.get(key) or "").strip()
                for key in fallback_fields.get(field, ())
                if str(row.get(key) or "").strip()
            ),
            None,
        )

    @staticmethod
    def _connect_readonly(path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None

    @staticmethod
    def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
        escaped = table.replace('"', '""')
        return {str(row[1]) for row in conn.execute(f'PRAGMA table_info("{escaped}")')}

    @classmethod
    def _mesh_schema_version(cls, conn: sqlite3.Connection) -> str | None:
        for table in ("schema_meta", "meta"):
            if not cls._table_exists(conn, table) or not {"key", "value"}.issubset(cls._table_columns(conn, table)):
                continue
            for key in ("schema_version", "schema_" + "version"):
                row = conn.execute(f"SELECT value FROM {table} WHERE key = ? LIMIT 1", (key,)).fetchone()
                if row and row[0] not in (None, ""):
                    return str(row[0])
        return None

    @staticmethod
    def _page(page: int, page_size: int) -> tuple[int, int]:
        return max(int(page), 1), min(max(int(page_size), 1), _MAX_PAGE_SIZE)

    @staticmethod
    def _mr_identity(value: str) -> tuple[str, str]:
        match = _MR_IDENTITY_RE.match(value.strip())
        return (match.group("train"), match.group("role").upper()) if match else ("", "")

    @staticmethod
    def _number(value: Any) -> float | None:
        if value is None or value == "":
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _int(value: Any) -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _milliseconds(cls, value: Any) -> int | None:
        number = cls._number(value)
        return int(round(number * 1_000)) if number is not None else None

    @staticmethod
    def _mac_key(value: Any) -> str:
        return "".join(character for character in str(value or "").lower() if character in "0123456789abcdef")

    @staticmethod
    def _artifact_id(session_id: str, kind: str, relative: str) -> str:
        return hashlib.sha256(f"{session_id}|{kind}|{relative}".encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _temporary_artifact_name(name: str) -> bool:
        lowered = str(name or "").casefold()
        return lowered.startswith(".") or lowered.endswith((".part", ".partial")) or ".tmp." in lowered

    @staticmethod
    def _within(path: Path, root: Path) -> bool:
        try:
            path.resolve().relative_to(root.resolve())
            return True
        except (OSError, ValueError):
            return False

    def _validated_mr_root(self, site_id: str, safe_name: str) -> Path:
        mesh_root = self.paths.mesh_catalog_path(site_id).parent.resolve()
        candidate = self.paths.mesh_mr_root(site_id, safe_name).resolve()
        if candidate == mesh_root or not self._within(candidate, mesh_root):
            raise MeshAnalysisQueryError("MR 数据目录标识无效")
        return candidate

    @staticmethod
    def _mtime(value: float) -> str:
        return datetime.fromtimestamp(value).isoformat(sep=" ", timespec="seconds")

    @staticmethod
    def _parse_time(value: Any) -> datetime | None:
        try:
            return datetime.fromisoformat(str(value)) if value else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _json_object(value: Any) -> dict[str, Any]:
        try:
            parsed = json.loads(str(value or "{}"))
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _time_clauses(start_column: str, end_column: str, time_from: str, time_to: str) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        values: list[Any] = []
        if time_from:
            clauses.append(f"{end_column} >= ?")
            values.append(time_from)
        if time_to:
            clauses.append(f"{start_column} <= ?")
            values.append(time_to)
        return clauses, values

    @staticmethod
    def _decode_text(raw: bytes) -> str:
        for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")


__all__ = ["MeshAnalysisQueryError", "MeshAnalysisQueryService"]
