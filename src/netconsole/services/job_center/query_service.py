from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from collections.abc import Callable
from typing import Any, Literal
from uuid import UUID

from netconsole.services.job_center.system_maintenance_contract import (
    SYSTEM_MAINTENANCE_TASK_TYPES,
    SYSTEM_MAINTENANCE_WEB_OWNER,
)
from netconsole.core.paths import PathResolver
from netconsole.core.settings import SettingsStore
from netconsole.services.site_manager import SiteManager
from netconsole.models.api.job_center import (
    JobCenterArtifactDTO,
    JobCenterLogLineDTO,
    JobCenterLogTailDTO,
    JobCenterWorkbenchSummaryDTO,
    JobCenterTaskDTO,
)
from netconsole.services.command_reference_application_service import (
    COMMAND_REFERENCE_EXPORT_TASK,
    COMMAND_REFERENCE_WEB_OWNER,
)
from netconsole.services.config_collection_job_handlers import CONFIG_WEB_EXPORT_TASKS
from netconsole.services.config_collection_web_service import (
    CONFIG_WEB_OWNER,
    CONFIG_WEB_TASK_TYPES,
)
from netconsole.services.config_lifecycle_service import safe_artifact_display_name
from netconsole.services.device_management_web_service import (
    DEVICE_DIAGNOSTIC_TASK_TYPE,
    DEVICE_TASK_TYPES,
    EXPORT_TASK_TYPES,
    WEB_TASK_OWNER,
    device_export_display_name,
)
from netconsole.services.file_contract import artifact_media_type
from netconsole.services.network_tools.job_handlers import (
    NETWORK_EXPORT_TASK_TYPES,
    NETWORK_TOOLBOX_EXPORT_TASK,
    NETWORK_TOOL_OWNER,
)
from netconsole.services.job_center.web_export_event_safety import redact_web_task_text
from netconsole.services.device_task_service import DEVICE_TASK_LABELS, DEVICE_TASK_OWNER, DEVICE_TASK_TYPE
from netconsole.services.job_center.artifact_reconciliation import (
    ArtifactReconciliationService,
    ArtifactTaskBinding,
)
from netconsole.services.traffic.application_service import TRAFFIC_CONTROLLER_TASK_TYPES
from netconsole.services.job_center.handlers.site_jobs import (
    SITE_STORAGE_NONCANCELLABLE_TASK_TYPES,
    SITE_STORAGE_OWNER,
    SITE_STORAGE_TASK_TYPES,
)
from netconsole.services.job_center.handlers.database_jobs import (
    DATABASE_UPGRADE_NONCANCELLABLE_TASK_TYPES,
    DATABASE_UPGRADE_OWNER,
    DATABASE_UPGRADE_TASK_TYPES,
)
from netconsole.models.task_history_policy import (
    business_result_has_warning,
    project_business_result,
    TERMINAL_TASK_STATE_VALUES,
)
from netconsole.repositories.task_result_blob_repository import (
    TaskResultBlob,
    TaskResultBlobError,
    decode_blob,
)

AC_WEB_OWNER = "web_ac"
RAIL_WEB_OWNER = "web_rail_transit"
TRACKSIDE_AP_RESULT_DETAIL_KEYS = (
    "status",
    "success_count",
    "failed_count",
    "skipped_count",
    "actionable_skipped_count",
    "ignored_skipped_count",
    "target_count",
    "skipped_reason_counts",
    "failure_reason_counts",
    "failures",
    "warning_reason_counts",
    "snapshot_id",
    "business_revision",
    "snapshot_created_at",
    "row_count",
    "content_sha256",
    "export_content_sha256",
    "source_revisions",
    "export_kind",
    "identity_revision",
    "abnormal_count",
    "unresolved_count",
    "ambiguous_count",
    "identity_distinct_count",
    "snapshot_build_ms",
    "snapshot_retry_count",
    "export_render_ms",
    "concurrency",
    "requested_concurrency",
    "effective_concurrency",
    "platform_concurrency_limit",
    "fit_ap_effective_concurrency",
)
WPS_SYNC_RESULT_DETAIL_KEYS = (
    "status",
    "batch_id",
    "site_id",
    "business_key",
    "snapshot_revision",
    "snapshot_sha256",
    "snapshot_generated_at",
    "payload_bytes",
    "sheet_count",
    "target_count",
    "success_count",
    "failed_count",
    "unknown_count",
    "warning_count",
    "partial_success",
    "targets",
)
CAR_NETWORK_POINT_TABLE_GENERATE_RESULT_DETAIL_KEYS = (
    "nodes_count",
    "generated_nodes_count",
    "target_train",
    "target_train_display",
    "preview_status",
    "preview_message",
)
WORKER_PROTOCOL_RESULT_DETAIL_KEYS = (
    "reason",
    "stream",
    "frame_bytes",
    "max_frame_bytes",
    "worker_exit_code",
    "data_persisted",
)


def _was_task_event_retention_applied(paths: PathResolver, finished_time: str) -> bool:
    """Distinguish an intentionally cleaned old tail from a never-recorded one."""

    if not finished_time:
        return False
    try:
        finished = datetime.fromisoformat(finished_time.replace("Z", "+00:00"))
        cleaned = datetime.fromisoformat(
            str(SettingsStore(paths).get_value("last_task_event_cleanup_at", ""))
            .replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return False
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=UTC)
    if cleaned.tzinfo is None:
        cleaned = cleaned.replace(tzinfo=UTC)
    return cleaned.astimezone(UTC) >= finished.astimezone(UTC)


class JobCenterQueryService:
    """Web 任务中心的 SQLite 只读查询边界。"""

    _ACTIVE_STATES = {"PENDING", "STARTING", "RUNNING", "STOPPING"}
    _DEVICE_TASK_TYPES_BY_OWNER = {
        "web_device_task_center": ("device_maintenance_collection",),
        "web_device_management": (
            "device_connection_test", "device_detail_collect",
            "device_optical_refresh", "device_diagnostic_download",
        ),
        "web_config_collection": (
            "config_web_snapshot_fetch", "config_compare_latest_snapshots",
            "config_compare_latest_running_between_devices", "config_compare_snapshot_pair",
        ),
        "web_file_management": ("file_management_download", "device_sftp_enable"),
        "terminal_sftp": ("terminal_sftp_transfer",),
    }

    def __init__(
        self,
        paths: PathResolver,
        *,
        config_cancel_capability: Callable[[str, str], tuple[bool, str]] | None = None,
    ) -> None:
        self.paths = paths
        self._config_cancel_capability = config_cancel_capability
        self._artifact_reconciliation = ArtifactReconciliationService(paths)

    def current_site_id(self, default: str = "demo") -> str:
        try:
            payload = json.loads(self.paths.app_config_path.read_text(encoding="utf-8"))
            site_id = str(payload.get("current_site") or default) if isinstance(payload, dict) else default
            return SiteManager(self.paths).validate_site_name(site_id)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return default

    @staticmethod
    def _device_task_kind(task_name: str, task_type: str, result: dict[str, Any]) -> str:
        if task_type != DEVICE_TASK_TYPE:
            return ""
        kind = str(result.get("kind") or "")
        if kind in DEVICE_TASK_LABELS:
            return kind
        return next((key for key, label in DEVICE_TASK_LABELS.items() if label == task_name), "")

    def list_tasks(
        self,
        site_id: str,
        *,
        statuses: set[str] | None = None,
        search: str = "",
        warning_only: bool = False,
        limit: int = 500,
        offset: int = 0,
        device_only: bool = False,
        kind: str = "",
        modules: set[str] | None = None,
        result_filters: set[str] | None = None,
        created_from: str = "",
        created_through: str = "",
        sort: Literal["updated_desc", "created_desc", "created_asc", "finished_desc"] = "updated_desc",
        device_id: str = "",
    ) -> list[JobCenterTaskDTO]:
        db_path = self._db_path(site_id)
        if not db_path.is_file():
            return []
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "task_snapshots"):
                return []
            statement, params = self._visible_tasks_query(conn, device_only=device_only)
            normalized_statuses = {str(value).upper() for value in statuses or set() if value}
            keyword = str(search or "").strip().casefold()
            device_filter = device_id.strip().casefold()
            if normalized_statuses:
                placeholders = ", ".join("?" for _ in normalized_statuses)
                statement += f" AND task.status IN ({placeholders})"
                params.extend(sorted(normalized_statuses))
            if created_from:
                statement += " AND task.created_time >= ?"
                params.append(f"{created_from}T00:00:00")
            if created_through:
                statement += " AND task.created_time < ?"
                next_day = date.fromisoformat(created_through) + timedelta(days=1)
                params.append(f"{next_day.isoformat()}T00:00:00")
            order_by = {
                "updated_desc": "task.updated_time DESC",
                "created_desc": "task.created_time DESC",
                "created_asc": "task.created_time ASC",
                "finished_desc": "task.finished_time DESC",
            }[sort]
            statement += f" ORDER BY {order_by}, task.task_id DESC"
            limit = max(1, min(int(limit), 1000))
            offset = max(0, int(offset))
            filtered = bool(device_filter or keyword or normalized_statuses or warning_only or kind or modules
                            or result_filters or created_from or created_through)
            if not filtered:
                statement += " LIMIT ? OFFSET ?"
                params.extend((limit, offset))
                offset = 0
            cursor = conn.execute(statement, params)
            tasks = []
            while rows := cursor.fetchmany(100 if filtered else limit):
                values = [dict(row) for row in rows]
                self._hydrate_result_references(db_path, values, include_result=False)
                if device_filter:
                    details = [row for row in values if row.get("task_type") == DEVICE_TASK_TYPE]
                    self._hydrate_result_references(db_path, details, include_result=True)
                for row in values:
                    task = self._task_from_row(row)
                    if normalized_statuses and task.status.upper() not in normalized_statuses:
                        continue
                    if warning_only and not task.has_warning:
                        continue
                    if keyword and keyword not in self._search_text(task):
                        continue
                    if kind and task.task_kind != kind and (kind, task.task_kind) != ("backup", "configuration"):
                        continue
                    if modules and task.module not in modules:
                        continue
                    if created_from and task.created_time[:10] < created_from:
                        continue
                    if created_through and task.created_time[:10] > created_through:
                        continue
                    if result_filters and not result_filters.intersection(self._workbench_filters(task)):
                        continue
                    if device_filter and not self._matches_device_history(task, row, device_filter):
                        continue
                    if offset:
                        offset -= 1
                        continue
                    tasks.append(task)
                    if len(tasks) == limit:
                        return tasks
            return tasks

    def _matches_device_history(self, task: JobCenterTaskDTO, row: dict[str, object], term: str) -> bool:
        if term in {task.device_id.casefold(), task.device_name.casefold()}:
            return True
        if task.type != DEVICE_TASK_TYPE:
            return False
        self._verify_result_reference(row)
        result = self._json_object(row.get("result_json"))
        items = result.get("items")
        if not isinstance(items, list):
            return False
        keys = ("device_uuid", "device_name", "serial_number", "mac_address")
        return any(
            term in {str(item.get(key) or "").strip().casefold() for key in keys}
            for item in items if isinstance(item, dict)
        )

    def _workbench_filters(self, task: JobCenterTaskDTO) -> set[str]:
        status = task.status
        failed = status == "FAILED" or task.business_status == "FAILED"
        matches = {
            "active": status in self._ACTIVE_STATES,
            "running": status in {"STARTING", "RUNNING", "STOPPING"},
            "queued": status in {"CREATED", "QUEUED", "PENDING"},
            "completed": status == "COMPLETED",
            "success": task.business_status == "SUCCESS",
            "partial": task.business_status == "PARTIAL_SUCCESS",
            "failed": failed,
            "stopped": status in {"CANCELLED", "STOPPED"},
            "aborted": status == "ABORTED" or task.mapping_state in {"TASK_ONLY_FAILED", "STALE"},
            "warning": task.has_warning,
            "attention": not task.acknowledged_at and (failed or status == "ABORTED" or task.has_warning),
        }
        return {key for key, value in matches.items() if value}

    def _visible_tasks_query(
        self, conn: sqlite3.Connection, *, device_only: bool,
    ) -> tuple[str, list[object]]:
        clauses = []
        params: list[object] = []
        if self._column_exists(conn, "task_snapshots", "dismissed_at"):
            clauses.append("task.dismissed_at = ''")
        if device_only:
            pairs = [
                (owner, task_type)
                for owner, task_types in self._DEVICE_TASK_TYPES_BY_OWNER.items()
                for task_type in task_types
            ]
            placeholders = ", ".join("(?, ?)" for _ in pairs)
            clauses.append(f"(task.owner, task.task_type) IN (VALUES {placeholders})")
            params.extend(value for pair in pairs for value in pair)
        else:
            clauses.append("NOT (COALESCE(task.owner, '') = ? AND task.task_type = ?)")
            params.extend(("terminal_sftp", "terminal_sftp_transfer"))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        return self._task_select(conn, detail=False) + where, params

    def get_task(self, site_id: str, task_id: str, *, device_only: bool = False) -> JobCenterTaskDTO | None:
        db_path = self._db_path(site_id)
        if not db_path.is_file():
            return None
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "task_snapshots"):
                return None
            row = conn.execute(
                self._task_select(conn, detail=True) + " WHERE task.task_id = ? LIMIT 1",
                (str(task_id),),
            ).fetchone()
            if row is None:
                return None
            values = dict(row)
            if device_only and values.get("task_type") not in self._DEVICE_TASK_TYPES_BY_OWNER.get(values.get("owner"), ()):
                return None
            progress_rows: list[dict[str, object]] = []
            if self._table_exists(conn, "task_events"):
                progress_rows = [
                    dict(item)
                    for item in conn.execute(
                    """
                    SELECT sequence, event_id, payload_json
                    FROM task_events
                    WHERE task_id = ? AND event_type = 'progress'
                    ORDER BY sequence DESC
                    LIMIT 30
                    """,
                    (str(task_id),),
                    ).fetchall()
                ]
        self._hydrate_result_references(db_path, [values], include_result=True)
        progress_by_id = {
            str(item.get("event_id") or item.get("sequence") or ""): item
            for item in progress_rows
        }
        for row_item in sorted(
            progress_by_id.values(),
            key=lambda item: int(item.get("sequence") or 0),
            reverse=True,
        )[:30]:
            payload = self._json_object(row_item["payload_json"])
            details = self._payload_details(payload)
            event = str(details.get("event") or "").casefold()
            if details and (
                str(values.get("task_type") or "")
                == "ac_mesh_link_resident_poll"
                or details.get("ap_name")
                or details.get("ap_ip")
                or event
                in {
                    "ap_started",
                    "ap_completed",
                    "ap_retry_started",
                    "plan_ready",
                }
            ):
                values["latest_progress_json"] = row_item["payload_json"]
                break
        return self._task_from_row(values, include_result=True)

    def list_task_results(
        self,
        site_id: str,
        *,
        task_type: str,
        status: str = "COMPLETED",
        limit: int = 50,
    ) -> list[tuple[dict[str, Any], str]]:
        """Return internal structured results without exposing them through Web DTOs."""
        db_path = self._db_path(site_id)
        if not db_path.is_file():
            return []
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "task_snapshots"):
                return []
            has_result_refs = self._table_exists(
                conn, "task_results"
            ) and self._column_exists(conn, "task_snapshots", "result_id")
            result_blob_columns = self._result_blob_metadata_columns(conn)
            authority_columns = (
                f"""
                , task.task_id AS authority_owner_task_id
                , task.result_id AS result_reference_id
                , task.result_hash AS result_reference_hash
                , result.result_id AS authority_result_id
                , result.task_id AS authority_result_task_id
                , result.terminal_event_type AS authority_terminal_event_type
                , result.sha256 AS authority_result_hash
                , result.byte_size AS authority_result_bytes
                {result_blob_columns}
                , CASE WHEN task.result_id <> '' THEN 1 ELSE 0 END
                  AS result_reference_present
                """
                if has_result_refs
                else ""
            )
            rows = conn.execute(
                f"""
                SELECT task.result_json AS legacy_result_json, task.updated_time
                       {authority_columns}
                FROM task_snapshots task
                LEFT JOIN task_results result ON result.result_id=task.result_id
                WHERE task.task_type = ? AND task.status = ? AND task.site_name = ?
                ORDER BY task.updated_time DESC
                LIMIT ?
                """,
                (
                    str(task_type),
                    str(status).upper(),
                    self._validated_site_id(site_id),
                    max(1, min(int(limit), 200)),
                ),
            ).fetchall()
        values = [dict(row) for row in rows]
        self._hydrate_result_references(db_path, values, include_result=True)
        for row in values:
            self._verify_result_reference(row)
        return [
            (self._json_object(row["result_json"]), str(row["updated_time"] or ""))
            for row in values
        ]

    def get_summary(self, site_id: str, *, device_only: bool = False) -> JobCenterWorkbenchSummaryDTO:
        summary = JobCenterWorkbenchSummaryDTO()
        db_path = self._db_path(site_id)
        if not db_path.is_file():
            return summary
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "task_snapshots"):
                return summary
            statement, params = self._visible_tasks_query(conn, device_only=device_only)
            cursor = conn.execute(statement, params)
            while rows := cursor.fetchmany(256):
                values = [dict(row) for row in rows]
                self._hydrate_result_references(db_path, values, include_result=False)
                batch = self._summarize_tasks(
                    [self._task_from_row(row) for row in values], device_only=device_only,
                )
                for field, count in batch.model_dump().items():
                    setattr(summary, field, getattr(summary, field) + count)
        return summary

    def _summarize_tasks(self, tasks: list[JobCenterTaskDTO], *, device_only: bool = False) -> JobCenterWorkbenchSummaryDTO:
        return JobCenterWorkbenchSummaryDTO(
            total=len(tasks),
            running=sum(task.status in {"STARTING", "RUNNING", "STOPPING"} for task in tasks),
            queued=sum(task.status in {"CREATED", "QUEUED", "PENDING"} for task in tasks),
            success=sum(task.business_status == "SUCCESS" for task in tasks),
            partial_success=sum(task.business_status == "PARTIAL_SUCCESS" for task in tasks),
            stopped=sum(task.status in {"STOPPED", "CANCELLED", "ABORTED"} for task in tasks),
            active=sum(task.status.upper() in self._ACTIVE_STATES for task in tasks),
            completed=sum(
                task.status.upper() == "COMPLETED"
                and (not device_only or task.business_status not in {"FAILED", "PARTIAL_SUCCESS", "WARNING", "NO_EFFECTIVE_TARGET"})
                for task in tasks
            ),
            failed=sum(task.status == "FAILED" or (device_only and task.business_status == "FAILED") for task in tasks),
            warning=sum(task.has_warning for task in tasks),
            unacknowledged_failed=sum(
                task.status.upper() == "FAILED" and not task.acknowledged_at
                for task in tasks
            ),
            unacknowledged_warning=sum(
                task.has_warning and not task.acknowledged_at for task in tasks
            ),
        )

    def get_logs(
        self, site_id: str, task_id: str, *, tail: int = 300,
        before_sequence: int | None = None,
    ) -> JobCenterLogTailDTO | None:
        db_path = self._db_path(site_id)
        if not db_path.is_file():
            return None
        with closing(self._connect(db_path)) as conn:
            if not self._table_exists(conn, "task_snapshots"):
                return None
            exists = conn.execute(
                "SELECT status, finished_time FROM task_snapshots WHERE task_id = ?",
                (str(task_id),),
            ).fetchone()
            if exists is None:
                return None
            task_status = str(exists["status"] or "").upper()
            task_finished_time = str(exists["finished_time"] or "")
            rows: list[dict[str, Any]] = []
            if self._table_exists(conn, "task_events"):
                sequence_filter = " AND sequence < ?" if before_sequence is not None else ""
                params: list[object] = [str(task_id)]
                if before_sequence is not None:
                    params.append(before_sequence)
                params.append(max(1, min(int(tail), 300)))
                rows = [
                    dict(item)
                    for item in conn.execute(
                        "SELECT sequence, event_id, task_id, event_time, event_type, source, payload_json "
                        f"FROM task_events WHERE task_id = ?{sequence_filter} ORDER BY sequence DESC LIMIT ?",
                        params,
                    ).fetchall()
                ]
        by_id = {
            str(item.get("event_id") or item.get("sequence") or ""): item
            for item in rows
        }
        safe_tail = max(1, min(int(tail), 300))
        merged = sorted(
            by_id.values(), key=lambda item: int(item.get("sequence") or 0)
        )[-safe_tail:]
        lines = [self._log_line(row) for row in merged]
        message = "" if lines else (
            "详细运行记录已按保留策略清理"
            if task_status in TERMINAL_TASK_STATE_VALUES
            and _was_task_event_retention_applied(self.paths, task_finished_time)
            else "暂无日志"
        )
        return JobCenterLogTailDTO(task_id=task_id, lines=lines, message=message)

    def _db_path(self, site_id: str) -> Path:
        return self.paths.site_tasks_db_path(self._validated_site_id(site_id))

    def _validated_site_id(self, site_id: str) -> str:
        return SiteManager(self.paths).validate_site_name(str(site_id or "demo"))

    @staticmethod
    def _connect(db_path: Path) -> sqlite3.Connection:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _task_select(self, conn: sqlite3.Connection, *, detail: bool) -> str:
        has_result_id = self._column_exists(conn, "task_snapshots", "result_id")
        has_result_refs = self._table_exists(
            conn, "task_results"
        ) and has_result_id
        result_blob_columns = self._result_blob_metadata_columns(conn)
        result_column = (
            ", task.result_json AS legacy_result_json, '{}' AS result_json"
            if detail
            else (
                ", CASE WHEN COALESCE(task.result_id, '') = '' "
                "THEN task.result_json ELSE '' END AS legacy_result_json"
                if has_result_id
                else ", task.result_json AS legacy_result_json"
            )
        )
        result_columns = (
            f"""
                , task.task_id AS authority_owner_task_id
                , task.result_id AS result_reference_id
                , task.result_hash AS result_reference_hash
                , result.result_id AS authority_result_id
                , result.task_id AS authority_result_task_id
                , result.terminal_event_type AS authority_terminal_event_type
                , result.sha256 AS authority_result_hash
                , result.byte_size AS authority_result_bytes
                {result_blob_columns}
                , task.result_summary_json AS result_summary_json
                , CASE WHEN task.result_id <> '' THEN 1 ELSE 0 END
                  AS result_reference_present
                , CASE WHEN task.result_json = '' AND task.result_id <> '' THEN 1 ELSE 0 END
                  AS result_reference_used
            """
            if has_result_refs
            else """
                , NULL AS authority_result_hash
                , NULL AS authority_result_bytes
                , NULL AS authority_content_sha256
                , NULL AS authority_blob_codec
                , 0 AS authority_blob_ready
                , task.result_summary_json AS result_summary_json
                , NULL AS authority_owner_task_id
                , NULL AS legacy_result_json
                , NULL AS result_reference_id
                , NULL AS result_reference_hash
                , NULL AS authority_result_id
                , NULL AS authority_result_task_id
                , NULL AS authority_terminal_event_type
                , 0 AS result_reference_present
                , 0 AS result_reference_used
            """
        )
        if self._column_exists(conn, "task_snapshots", "text_integrity"):
            integrity_columns = """
                task.text_integrity, task.text_integrity_reason,
                task.text_integrity_updated_at, task.text_schema_version,
                task.producer_kind, task.producer_version, task.producer_commit,
            """
        else:
            integrity_columns = """
                'ok' AS text_integrity, '' AS text_integrity_reason,
                '' AS text_integrity_updated_at, 1 AS text_schema_version,
                'legacy' AS producer_kind, 'unknown' AS producer_version,
                'unknown' AS producer_commit,
            """
        provenance_columns_parts: list[str] = []
        for column, fallback in (
            ("trigger_source", "unknown"),
            ("parent_task_id", ""),
            ("retry_of_task_id", ""),
            ("recovery_source", ""),
        ):
            expression = (
                f"task.{column}"
                if self._column_exists(conn, "task_snapshots", column)
                else "'" + fallback.replace("'", "''") + "'"
            )
            provenance_columns_parts.append(f"{expression} AS {column}, ")
        provenance_columns = "".join(provenance_columns_parts)
        if self._column_exists(conn, "task_snapshots", "expires_at"):
            history_columns = """
                task.expires_at, task.acknowledged_at, task.dismissed_at,
            """
        else:
            history_columns = """
                '' AS expires_at, '' AS acknowledged_at, '' AS dismissed_at,
            """
        if self._table_exists(conn, "online_mr_task_sessions"):
            mapping_columns = """
                mapping.session_id, mapping.device_id, mapping.device_name,
                mapping.mr_name, mapping.executor_kind, mapping.phase,
                mapping.mapping_state, mapping.error_code AS mapping_error_code,
                mapping.error_summary AS mapping_error_summary
            """
            mapping_join = "LEFT JOIN online_mr_task_sessions mapping ON mapping.controller_task_id = task.task_id"
        else:
            mapping_columns = """
                NULL AS session_id, NULL AS device_id, NULL AS device_name,
                NULL AS mr_name, NULL AS executor_kind, NULL AS phase,
                NULL AS mapping_state, NULL AS mapping_error_code,
                NULL AS mapping_error_summary
            """
            mapping_join = ""
        result_join = (
            "LEFT JOIN task_results result ON result.result_id=task.result_id"
            if has_result_refs
            else ""
        )
        return f"""
            SELECT task.task_id, task.task_type, task.task_name, task.status,
                   task.progress, task.current, task.total, task.stage,
                   task.message, task.site_name,
                   task.owner, task.source, task.device, task.agent,
                   task.created_time, task.started_time, task.finished_time,
                   task.updated_time, task.result_path, task.error_message,
                   {integrity_columns}{provenance_columns}{history_columns}{mapping_columns}{result_column}
                   {result_columns}
            FROM task_snapshots task
            {mapping_join}
            {result_join}
        """

    @staticmethod
    def _result_expression(has_result_refs: bool) -> str:
        if not has_result_refs:
            return "task.result_json"
        return """
            CASE
                WHEN result.canonical_json IS NOT NULL THEN result.canonical_json
                WHEN TRIM(COALESCE(task.result_json, '')) NOT IN ('', '{}', 'null')
                    THEN task.result_json
                ELSE '{}'
            END
        """

    @classmethod
    def _result_blob_metadata_columns(cls, conn: sqlite3.Connection) -> str:
        if not cls._table_exists(conn, "task_results"):
            return ", '' AS authority_content_sha256, '' AS authority_blob_codec, 0 AS authority_blob_ready"
        content = "result.content_sha256" if cls._column_exists(conn, "task_results", "content_sha256") else "''"
        codec = "result.blob_codec" if cls._column_exists(conn, "task_results", "blob_codec") else "''"
        ready = "result.blob_ready" if cls._column_exists(conn, "task_results", "blob_ready") else "0"
        return (
            f", {content} AS authority_content_sha256, "
            f"{codec} AS authority_blob_codec, {ready} AS authority_blob_ready"
        )

    @classmethod
    def _hydrate_result_references(
        cls,
        db_path: Path,
        rows: list[dict[str, object]],
        *,
        include_result: bool,
    ) -> None:
        references: dict[str, dict[str, object]] = {}
        for row in rows:
            if include_result and not str(row.get("result_reference_id") or ""):
                if "legacy_result_json" in row:
                    row["result_json"] = row.get("legacy_result_json") or "{}"
                continue
            if not bool(row.get("result_reference_present")):
                continue
            reference_id = str(row.get("result_reference_id") or "")
            if not include_result and not str(row.get("authority_result_id") or ""):
                raise sqlite3.DatabaseError("task result read-through reference is missing")
            if include_result:
                references[reference_id] = row

        if not include_result or not references:
            return

        # Result bodies are immutable and addressed by result_id.  Hydrate all
        # references in one read-only connection/query so list_task_results()
        # does not become one connection plus one SELECT per task.
        with closing(cls._connect(db_path)) as conn:
            if not cls._table_exists(conn, "task_results"):
                raise sqlite3.DatabaseError("task result authority table is missing")
            has_content_sha = cls._column_exists(conn, "task_results", "content_sha256")
            has_blob_ready = cls._column_exists(conn, "task_results", "blob_ready")
            has_blobs = cls._table_exists(conn, "task_result_blobs")
            content_column = "result.content_sha256" if has_content_sha else "''"
            ready_column = "result.blob_ready" if has_blob_ready else "0"
            blob_relation = has_blobs and has_content_sha
            blob_columns = (
                ", blob.content_sha256 AS blob_content_sha256, blob.codec AS blob_codec, "
                "blob.compressed_blob AS compressed_blob, blob.uncompressed_bytes AS blob_uncompressed_bytes, "
                "blob.compressed_bytes AS blob_compressed_bytes"
                if blob_relation
                else ", '' AS blob_content_sha256, '' AS blob_codec, NULL AS compressed_blob, "
                     "0 AS blob_uncompressed_bytes, 0 AS blob_compressed_bytes"
            )
            blob_join = (
                " LEFT JOIN task_result_blobs blob ON blob.content_sha256 = result.content_sha256"
                if blob_relation
                else ""
            )
            placeholders = ",".join("?" for _ in references)
            authority_rows = conn.execute(
                f"SELECT result.result_id, result.canonical_json, {content_column} AS content_sha256, "
                f"{ready_column} AS blob_ready, result.byte_size{blob_columns} "
                "FROM task_results result"
                f"{blob_join} WHERE result.result_id IN ({placeholders})",
                list(references),
            ).fetchall()
            authorities = {str(item["result_id"]): item for item in authority_rows}
            for reference_id, row in references.items():
                authority = authorities.get(reference_id)
                if authority is None:
                    raise sqlite3.DatabaseError("task result authority row is missing")
                if int(authority["blob_ready"] or 0):
                    try:
                        compressed = authority["compressed_blob"]
                        if compressed is None:
                            raise TaskResultBlobError("task result blob is missing")
                        blob = TaskResultBlob(
                            content_sha256=str(authority["blob_content_sha256"] or authority["content_sha256"] or ""),
                            codec=str(authority["blob_codec"] or ""),
                            compressed_blob=bytes(compressed),
                            uncompressed_bytes=int(authority["blob_uncompressed_bytes"] or 0),
                            compressed_bytes=int(authority["blob_compressed_bytes"] or 0),
                            created_time="",
                            verified_at="",
                        )
                        canonical = decode_blob(
                            blob,
                            expected_sha256=str(authority["content_sha256"] or ""),
                            expected_bytes=int(authority["byte_size"] or -1),
                        )
                    except (TaskResultBlobError, TypeError, ValueError) as exc:
                        raise sqlite3.DatabaseError(str(exc)) from exc
                else:
                    canonical = str(authority["canonical_json"] or "")
                row["authority_result_json"] = canonical
                row["result_json"] = canonical

    @staticmethod
    def _verify_result_reference(row: dict[str, object]) -> None:
        if not bool(row.get("result_reference_present")):
            return
        canonical = str(row.get("authority_result_json") or "")
        encoded = canonical.encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        if digest != str(row.get("authority_result_hash") or ""):
            raise sqlite3.DatabaseError("task result read-through hash mismatch")
        if len(encoded) != int(row.get("authority_result_bytes") or -1):
            raise sqlite3.DatabaseError("task result read-through size mismatch")
        if str(row.get("result_reference_hash") or "") not in {"", digest}:
            raise sqlite3.DatabaseError("task result reference hash mismatch")
        owner_task_id = str(row.get("authority_owner_task_id") or "")
        terminal_event_type = str(row.get("authority_terminal_event_type") or "")
        expected_id = (
            "tr-"
            + hashlib.sha256(
                f"{owner_task_id}\0{terminal_event_type}\0{digest}".encode("utf-8")
            ).hexdigest()
        )
        if (
            str(row.get("result_reference_id") or "") != expected_id
            or str(row.get("authority_result_id") or "") != expected_id
            or str(row.get("authority_result_task_id") or "") != owner_task_id
        ):
            raise sqlite3.DatabaseError("task result read-through identity mismatch")

    @staticmethod
    def _verify_result_reference_metadata(row: dict[str, object]) -> None:
        if not bool(row.get("result_reference_present")):
            return
        reference_id = str(row.get("result_reference_id") or "")
        authority_id = str(row.get("authority_result_id") or "")
        owner_task_id = str(row.get("authority_owner_task_id") or "")
        authority_task_id = str(row.get("authority_result_task_id") or "")
        terminal_event_type = str(row.get("authority_terminal_event_type") or "")
        authority_hash = str(row.get("authority_result_hash") or "")
        reference_hash = str(row.get("result_reference_hash") or "")
        if not reference_id or not authority_id or authority_id != reference_id:
            raise sqlite3.DatabaseError("task result read-through reference is missing")
        if not owner_task_id or authority_task_id != owner_task_id or not terminal_event_type:
            raise sqlite3.DatabaseError("task result read-through identity mismatch")
        if reference_hash and reference_hash != authority_hash:
            raise sqlite3.DatabaseError("task result reference hash mismatch")
        expected_id = "tr-" + hashlib.sha256(
            f"{owner_task_id}\0{terminal_event_type}\0{authority_hash}".encode("utf-8")
        ).hexdigest()
        if expected_id != reference_id or not authority_hash:
            raise sqlite3.DatabaseError("task result read-through identity mismatch")

    def _task_from_row(
        self, row: dict[str, object], *, include_result: bool = False
    ) -> JobCenterTaskDTO:
        if include_result:
            self._verify_result_reference(row)
        else:
            self._verify_result_reference_metadata(row)
        result = self._json_object(row.get("result_json")) if include_result else {}
        result_summary = self._json_object(row.get("result_summary_json"))
        if not include_result and not result_summary:
            result_summary = self._bounded_result_summary(
                self._json_object(row.get("legacy_result_json"))
            )
        business_result = (
            result
            if include_result
            else result_summary
        )
        artifact_result = (
            result
            if include_result
            else result_summary
        )
        status = str(row.get("status") or "UNKNOWN").upper()
        error_summary = redact_web_task_text(
            row.get("mapping_error_summary") or row.get("error_message") or ""
        )
        error_code = str(
            row.get("mapping_error_code") or result.get("error_code") or ""
        )
        if not error_code and error_summary.startswith("AC_MESH_LINK_"):
            error_code = error_summary.partition(":")[0]
        source = str(row.get("source") or "local")
        executor = str(row.get("executor_kind") or result.get("executor_kind") or "")
        if not executor:
            executor = (
                "AGENT" if source.casefold() == "agent" or row.get("agent") else "LOCAL"
            )
        started = str(row.get("started_time") or "")
        finished = str(row.get("finished_time") or "")
        task_type = str(row.get("task_type") or "")
        task_id = str(row["task_id"])
        site_name = str(row.get("site_name") or "")
        owner = str(row.get("owner") or "")
        cancellable, cancel_reason = self._cancel_capability(
            owner, task_type, status, source, site_name, task_id
        )
        artifact_download = self._artifact_download(
            owner,
            task_type,
            task_id,
            site_name,
            status,
            artifact_result,
        )
        artifact = self._artifact_reconciliation.reconcile_task(
            site_name,
            ArtifactTaskBinding(
                task_id=task_id,
                task_type=task_type,
                owner=owner,
                status=status,
                result=artifact_result,
                downloadable=artifact_download is not None,
            ),
            verify_digest=include_result,
        )
        if not artifact.downloadable:
            artifact_download = None
        text_integrity, text_integrity_reason = self._text_integrity(row)
        business = project_business_result(
            business_result,
            lifecycle_status=status,
            error_message=error_summary,
        )
        if (
            status == "COMPLETED"
            and error_summary
            and business.business_status in {"", "SUCCESS", "UNKNOWN"}
        ):
            business = project_business_result(
                {
                    **business_result,
                    "business_status": "WARNING",
                    "warning_count": max(1, business.warning_count),
                    "primary_failure_reason": (
                        business.primary_failure_reason or error_summary
                    ),
                },
                lifecycle_status=status,
                error_message=error_summary,
            )
        return JobCenterTaskDTO(
            id=task_id,
            type=task_type,
            task_kind=self._device_task_kind(str(row.get("task_name") or ""), task_type, result),
            name=redact_web_task_text(
                row.get("task_name") or row.get("task_type") or ""
            ),
            status=status,
            lifecycle_status=status,
            business_status=business.business_status,
            success_count=business.success_count,
            failed_count=business.failed_count,
            skipped_count=business.skipped_count,
            warning_count=business.warning_count,
            partial_success=business.partial_success,
            primary_failure_reason=redact_web_task_text(
                business.primary_failure_reason
            ),
            progress=max(0, min(int(row.get("progress") or 0), 100)),
            current=max(0, int(row.get("current") or 0)),
            total=max(0, int(row.get("total") or 0)),
            task_mode=(
                "resident" if task_type == "ac_mesh_link_resident_poll" else "once"
            ),
            progress_mode=(
                "indeterminate"
                if task_type == "ac_mesh_link_resident_poll"
                else "percentage"
            ),
            phase=redact_web_task_text(row.get("phase") or row.get("stage") or ""),
            stage=redact_web_task_text(row.get("stage") or ""),
            message=redact_web_task_text(row.get("message") or ""),
            site_name=site_name,
            owner=owner,
            executor=redact_web_task_text(executor).upper(),
            source=redact_web_task_text(source),
            trigger_source=redact_web_task_text(row.get("trigger_source") or "unknown"),
            parent_task_id=redact_web_task_text(row.get("parent_task_id") or ""),
            retry_of_task_id=redact_web_task_text(row.get("retry_of_task_id") or ""),
            recovery_source=redact_web_task_text(row.get("recovery_source") or ""),
            device_id=redact_web_task_text(row.get("device_id") or self._fit_ap_task_ac(result)),
            device_name=redact_web_task_text(
                row.get("device_name") or row.get("device") or ""
            ),
            agent=redact_web_task_text(row.get("agent") or ""),
            mr_name=redact_web_task_text(row.get("mr_name") or ""),
            session_id=redact_web_task_text(
                row.get("session_id") or result.get("session_id") or ""
            ),
            mapping_state=redact_web_task_text(row.get("mapping_state") or ""),
            created_time=str(row.get("created_time") or ""),
            started_time=started,
            finished_time=finished,
            expires_at=str(row.get("expires_at") or ""),
            acknowledged_at=str(row.get("acknowledged_at") or ""),
            dismissed_at=str(row.get("dismissed_at") or ""),
            updated_time=str(row.get("updated_time") or ""),
            duration_seconds=self._duration_seconds(started, finished),
            error_code=redact_web_task_text(error_code),
            error_summary=error_summary,
            has_warning=bool(
                (error_summary and status not in {"FAILED", "CANCELLED"})
                or business.business_status in {"PARTIAL_SUCCESS", "WARNING"}
                or business_result_has_warning(business_result)
            ),
            text_integrity=text_integrity,
            text_integrity_reason=text_integrity_reason,
            text_integrity_updated_at=str(row.get("text_integrity_updated_at") or ""),
            text_schema_version=int(
                row.get("text_schema_version")
                if row.get("text_schema_version") is not None
                else 1
            ),
            producer_kind=str(row.get("producer_kind") or "legacy"),
            producer_version=str(row.get("producer_version") or "unknown"),
            producer_commit=str(row.get("producer_commit") or "unknown"),
            snapshot_id=self._optional_int(result.get("snapshot_id")),
            records_count=self._optional_int(result.get("records_count")),
            parser_version=redact_web_task_text(
                self._first_text(result, "parser_version")
            ),
            module=self._module(owner, task_type),
            cancellable=cancellable,
            cancel_reason=cancel_reason,
            artifact_download=artifact_download,
            artifact_reason=(
                ""
                if artifact_download
                else artifact.missing_reason or "当前任务 owner 未提供可下载 Artifact"
            ),
            artifact_available=artifact.artifact_available,
            artifact_availability=artifact.artifact_availability.value,
            missing_reason=artifact.missing_reason,
            downloadable=artifact.downloadable,
            openable=artifact.openable,
            parent_directory_openable=artifact.parent_directory_openable,
            details=self._task_details(task_type, row, result)
            if include_result
            else {},
        )

    @classmethod
    def _business_result_has_warning(cls, result: dict[str, Any]) -> bool:
        return business_result_has_warning(result)

    @staticmethod
    def _bounded_result_summary(result: dict[str, Any]) -> dict[str, Any]:
        """Keep legacy list projections useful without exposing full payloads."""

        summary: dict[str, Any] = {}
        for key in (
            "kind",
            "business_status",
            "business_outcome",
            "success_count",
            "failed_count",
            "skipped_count",
            "warning_count",
            "partial_success",
            "requested",
            "deleted",
            "failed",
            "skipped",
            "released_bytes",
            "artifact_id",
            "artifact_ref",
            "artifact_path",
            "artifact_name",
            "artifact_source",
            "artifact_type",
            "available",
            "display_name",
            "download_ref",
            "filename",
            "name",
            "size",
            "size_bytes",
            "sha256",
            "result_ref",
            "records_count",
            "snapshot_id",
        ):
            value = result.get(key)
            if isinstance(value, (str, int, bool)):
                summary[key] = value
        for key in (
            "failure_reason_counts",
            "skipped_reason_counts",
            "warning_reason_counts",
        ):
            value = result.get(key)
            if isinstance(value, dict):
                summary[key] = {
                    str(reason): int(count)
                    for reason, count in sorted(
                        value.items(), key=lambda item: str(item[0])
                    )[:32]
                    if isinstance(count, int) and count >= 0
                }
        reason = result.get("primary_failure_reason") or result.get("error_code")
        if isinstance(reason, str) and reason:
            summary["primary_failure_reason"] = reason[:500]
        return summary

    @staticmethod
    def _module(owner: str, task_type: str) -> str:
        if owner == DEVICE_TASK_OWNER and task_type in {DEVICE_TASK_TYPE, "web_export_table_xlsx"}:
            return "devices"
        if owner == "terminal_sftp" and task_type == "terminal_sftp_transfer":
            return "files"
        if owner == WEB_TASK_OWNER and task_type in DEVICE_TASK_TYPES:
            return "devices"
        if owner == CONFIG_WEB_OWNER and task_type in CONFIG_WEB_TASK_TYPES:
            return "config"
        if owner == "web_file_management" and task_type in {"file_management_download", "file_management_mesh_import", "device_sftp_enable"}:
            return "files"
        if owner == AC_WEB_OWNER:
            return "ac"
        if owner == RAIL_WEB_OWNER:
            return "rail"
        if (
            owner == "ground_unattended_ac_mesh_link"
            and task_type == "ac_mesh_link_resident_poll"
        ):
            return "rail"
        if owner == NETWORK_TOOL_OWNER:
            return "network"
        if owner == "controller" and task_type in TRAFFIC_CONTROLLER_TASK_TYPES:
            return "network"
        if owner == COMMAND_REFERENCE_WEB_OWNER:
            return "command-reference"
        if owner == SYSTEM_MAINTENANCE_WEB_OWNER:
            return "logs"
        if owner == SITE_STORAGE_OWNER and task_type in SITE_STORAGE_TASK_TYPES:
            return "logs"
        if owner == DATABASE_UPGRADE_OWNER and task_type in DATABASE_UPGRADE_TASK_TYPES:
            return "logs"
        return "other"

    def _cancel_capability(
        self,
        owner: str,
        task_type: str,
        status: str,
        source: str,
        site_name: str,
        task_id: str,
    ) -> tuple[bool, str]:
        if status not in JobCenterQueryService._ACTIVE_STATES:
            return False, "任务已结束"
        if owner == "controller" and task_type in TRAFFIC_CONTROLLER_TASK_TYPES:
            return True, ""
        if source != "local":
            return False, "外部任务 owner 未提供统一停止能力"
        if owner == "terminal_sftp" and task_type == "terminal_sftp_transfer":
            return True, ""
        if owner == WEB_TASK_OWNER and task_type in DEVICE_TASK_TYPES:
            return True, ""
        if owner == DEVICE_TASK_OWNER and task_type in {DEVICE_TASK_TYPE, "web_export_table_xlsx"}:
            return status != "STOPPING", "已请求停止" if status == "STOPPING" else ""
        if owner == CONFIG_WEB_OWNER and task_type in CONFIG_WEB_TASK_TYPES:
            if status == "STOPPING":
                return False, "已请求停止，等待配置任务 owner 收口"
            if self._config_cancel_capability is None:
                return False, "配置任务取消接收端不可用"
            try:
                return self._config_cancel_capability(site_name, task_id)
            except Exception:
                return False, "配置任务取消能力检查失败"
        if owner == "web_file_management" and task_type in {"file_management_download", "file_management_mesh_import", "device_sftp_enable"}:
            return True, ""
        if owner == AC_WEB_OWNER:
            return True, ""
        if owner == RAIL_WEB_OWNER and task_type == "online_mr_session_delete":
            return False, "会话删除进入受控提交后不可停止，请等待任务完成"
        if owner == RAIL_WEB_OWNER:
            return True, ""
        if (
            owner == "ground_unattended_ac_mesh_link"
            and task_type == "ac_mesh_link_resident_poll"
        ):
            return True, ""
        if owner == "ground_unattended" and task_type == "ground_unattended_syslog_control":
            return True, ""
        if owner == NETWORK_TOOL_OWNER:
            return True, ""
        if owner == COMMAND_REFERENCE_WEB_OWNER and task_type == COMMAND_REFERENCE_EXPORT_TASK:
            return True, ""
        if owner == SYSTEM_MAINTENANCE_WEB_OWNER and task_type in SYSTEM_MAINTENANCE_TASK_TYPES:
            return True, ""
        if owner == SITE_STORAGE_OWNER and task_type in SITE_STORAGE_TASK_TYPES:
            if task_type in SITE_STORAGE_NONCANCELLABLE_TASK_TYPES:
                return False, "数据提交阶段不可停止，以避免局点目录和 Registry 不一致"
            return True, ""
        if owner == DATABASE_UPGRADE_OWNER and task_type in DATABASE_UPGRADE_TASK_TYPES:
            if task_type in DATABASE_UPGRADE_NONCANCELLABLE_TASK_TYPES:
                return False, "数据库备份删除提交后不可停止"
            return True, ""
        return False, "当前任务 owner 未接入统一停止能力"

    @staticmethod
    def _artifact_download(owner: str, task_type: str, task_id: str, site_name: str, status: str, result: dict[str, Any]) -> JobCenterArtifactDTO | None:
        if status != "COMPLETED":
            return None
        artifact_id = str(result.get("artifact_id") or "")
        if artifact_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", artifact_id):
            return None
        if (
            owner == WEB_TASK_OWNER
            and task_type in {*EXPORT_TASK_TYPES, DEVICE_DIAGNOSTIC_TASK_TYPE}
            and artifact_id
            and (result.get("available") or result.get("sha256"))
        ):
            display_value = result.get("display_name")
            if task_type.startswith("web_export_"):
                display_value = display_value or result.get("artifact_name")
            name = device_export_display_name(task_type, display_value)
            if not name:
                return None
            api_path = (
                f"/api/device-management/diagnostics/{task_id}/download"
                if task_type == DEVICE_DIAGNOSTIC_TASK_TYPE
                else f"/api/device-management/exports/{task_id}/download"
            )
            return JobCenterQueryService._artifact_dto(
                artifact_id,
                name,
                result.get("size_bytes"),
                api_path,
                {"artifact_id": artifact_id},
                sha256=result.get("sha256"),
            )
        if owner == CONFIG_WEB_OWNER and task_type in CONFIG_WEB_EXPORT_TASKS and artifact_id:
            name = JobCenterQueryService._artifact_display_name(result.get("display_name"))
            if not name:
                return None
            return JobCenterQueryService._artifact_dto(
                artifact_id,
                name,
                result.get("size") or result.get("size_bytes"),
                f"/api/config-collection/artifacts/{artifact_id}",
                sha256=result.get("sha256") or result.get("hash"),
            )
        if owner == "web_file_management" and task_type == "file_management_download" and result.get("name"):
            name = JobCenterQueryService._artifact_display_name(result["name"])
            safe_id = str(result.get("artifact_id") or result.get("download_ref") or task_id)
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", safe_id):
                return None
            return JobCenterQueryService._artifact_dto(
                safe_id,
                name,
                result.get("size_bytes"),
                f"/api/file-management/downloads/{task_id}/file",
                {"site_id": site_name},
                sha256=result.get("sha256"),
            )
        if owner == NETWORK_TOOL_OWNER and task_type in NETWORK_EXPORT_TASK_TYPES:
            network_artifact_id = str(result.get("result_id") or "")
            if not re.fullmatch(r"[0-9a-f]{32}", network_artifact_id):
                return None
            name = JobCenterQueryService._artifact_display_name(result.get("filename"))
            if not name:
                return None
            api_path = (
                f"/api/network-tools/artifacts/{network_artifact_id}"
                if task_type == NETWORK_TOOLBOX_EXPORT_TASK
                else f"/api/network-tools/wireless-scan/artifacts/{network_artifact_id}"
            )
            return JobCenterQueryService._artifact_dto(
                network_artifact_id,
                name,
                result.get("size"),
                api_path,
                sha256=result.get("sha256"),
            )
        if task_type.startswith("web_export_") and artifact_id:
            try:
                UUID(artifact_id)
            except ValueError:
                return None
            source = str(result.get("artifact_source") or "")
            artifact_type = str(result.get("artifact_type") or "").casefold()
            name = JobCenterQueryService._artifact_display_name(
                result.get("artifact_name")
            )
            if not source or not artifact_type or not name:
                return None
            if Path(name).suffix.casefold() != f".{artifact_type}":
                return None
            return JobCenterQueryService._artifact_dto(
                artifact_id,
                name,
                result.get("size_bytes"),
                f"/api/job-center/artifacts/{artifact_id}",
                sha256=result.get("sha256"),
            )
        return None

    @staticmethod
    def _artifact_display_name(value: object, fallback: object = "") -> str:
        candidate = str(value or fallback or "").strip()
        suffix = Path(candidate).suffix.casefold()
        if not candidate or not suffix:
            return ""
        return safe_artifact_display_name(candidate, suffix)

    @staticmethod
    def _artifact_dto(
        artifact_id: str,
        display_name: str,
        size: object,
        api_path: str,
        query: dict[str, str] | None = None,
        *,
        sha256: object = "",
    ) -> JobCenterArtifactDTO:
        safe_sha256 = str(sha256 or "").casefold()
        if not re.fullmatch(r"[0-9a-f]{64}", safe_sha256):
            safe_sha256 = ""
        return JobCenterArtifactDTO(
            artifact_id=artifact_id,
            display_name=display_name,
            size_bytes=max(0, JobCenterQueryService._optional_int(size) or 0),
            sha256=safe_sha256,
            media_type=artifact_media_type(display_name),
            api_path=api_path,
            query=query or {},
        )

    @staticmethod
    def _optional_int(value: object) -> int | None:
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    @classmethod
    def _log_line(cls, row: dict[str, object]) -> JobCenterLogLineDTO:
        event_type = str(row.get("event_type") or "log")
        payload = cls._json_object(row.get("payload_json"))
        message = redact_web_task_text(cls._first_text(payload, "message", "error", "traceback", "diagnostic", "state", "stage") or cls._event_label(event_type))
        details = cls._payload_details(payload)
        status = str(details.get("status") or "").casefold()
        item_event = str(details.get("event") or "").casefold()
        level = (
            "ERROR"
            if event_type == "error" or status == "failed"
            else "WARNING"
            if event_type == "cancelled" or item_event == "ap_retry_started" or status == "retrying"
            else "INFO"
        )
        return JobCenterLogLineDTO(
            sequence=int(row.get("sequence") or 0),
            time=str(row.get("event_time") or ""),
            level=level,
            type=event_type,
            source=redact_web_task_text(row.get("source") or "service"),
            message=message,
            details=details,
        )

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1",
            (table_name,),
        ).fetchone() is not None

    @staticmethod
    def _column_exists(conn: sqlite3.Connection, table_name: str, column: str) -> bool:
        return any(
            str(row["name"]) == column
            for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        )

    @staticmethod
    def _json_object(value: object) -> dict[str, Any]:
        try:
            parsed = json.loads(str(value or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}

    @classmethod
    def _progress_details(cls, row: dict[str, object]) -> dict[str, Any]:
        payload = cls._json_object(row.get("latest_progress_json"))
        return cls._payload_details(payload)

    @classmethod
    def _fit_ap_task_ac(cls, result: dict[str, Any]) -> str:
        target = result.get("fit_ap_targets")
        return str(target.get("ac_id") or "") if isinstance(target, dict) else ""

    @classmethod
    def _task_details(
        cls,
        task_type: str,
        row: dict[str, object],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        details = cls._progress_details(row)
        if task_type in {
            "trackside_ap_optical_update",
            "web_export_trackside_ap_business",
        }:
            details.update(
                {key: result[key] for key in TRACKSIDE_AP_RESULT_DETAIL_KEYS if key in result}
            )
        elif task_type == "trackside_ap_wps_sync":
            details.update(
                {key: result[key] for key in WPS_SYNC_RESULT_DETAIL_KEYS if key in result}
            )
        elif task_type == "car_network_generate_point_table":
            details.update(
                {
                    key: result[key]
                    for key in CAR_NETWORK_POINT_TABLE_GENERATE_RESULT_DETAIL_KEYS
                    if key in result
                    and isinstance(result[key], (str, int, float, bool))
                }
            )
            if "nodes_count" not in details and isinstance(result.get("nodes"), list):
                details["nodes_count"] = len(result["nodes"])
        elif task_type == "database_backup_batch_delete":
            details.update(
                {
                    key: result[key]
                    for key in (
                        "requested",
                        "deleted",
                        "failed",
                        "skipped",
                        "released_bytes",
                        "success_count",
                        "failed_count",
                        "skipped_count",
                        "partial_success",
                        "business_status",
                        "business_outcome",
                    )
                    if key in result and isinstance(result[key], (str, int, bool, float, type(None)))
                }
            )
            if isinstance(result.get("items"), list):
                details["items"] = [
                    {
                        key: item[key]
                        for key in ("backup_id", "status", "code", "message", "released_bytes")
                        if key in item and isinstance(item[key], (str, int, bool, float, type(None)))
                    }
                    for item in result["items"][:500]
                    if isinstance(item, dict)
                ]
        details.update(
            {
                key: result[key]
                for key in WORKER_PROTOCOL_RESULT_DETAIL_KEYS
                if key in result
                and isinstance(result[key], (str, int, float, bool, type(None)))
            }
        )
        return details

    @staticmethod
    def _payload_details(payload: dict[str, Any]) -> dict[str, Any]:
        details = payload.get("details")
        return dict(details) if isinstance(details, dict) else {}

    @staticmethod
    def _first_text(values: dict[str, Any], *keys: str) -> str:
        return next((str(values[key]) for key in keys if values.get(key) not in (None, "")), "")

    @staticmethod
    def _duration_seconds(started: str, finished: str) -> float:
        if not started:
            return 0.0
        try:
            start = datetime.fromisoformat(started.replace("Z", "+00:00"))
            end = datetime.fromisoformat(finished.replace("Z", "+00:00")) if finished else datetime.now(start.tzinfo)
            return max(0.0, (end - start).total_seconds())
        except ValueError:
            return 0.0

    @staticmethod
    def _text_integrity(row: dict[str, object]) -> tuple[str, str]:
        integrity = str(row.get("text_integrity") or "ok")
        if integrity not in {
            "ok",
            "current_corrupted",
            "historical_corrupted",
            "unknown_corrupted",
        }:
            return "unknown_corrupted", "invalid_persisted_text_integrity"
        return integrity, str(row.get("text_integrity_reason") or "")

    @staticmethod
    def _event_label(event_type: str) -> str:
        return {
            "state": "任务状态已更新",
            "progress": "任务进度已更新",
            "finished": "任务已完成",
            "cancelled": "任务已取消",
            "error": "任务失败",
        }.get(event_type, "任务事件")

    @staticmethod
    def _search_text(task: JobCenterTaskDTO) -> str:
        return " ".join(
            (task.id, task.type, task.name, task.session_id, task.device_name, task.device_id, task.site_name,
             task.error_summary, task.business_status, task.primary_failure_reason)
        ).casefold()


__all__ = ["JobCenterQueryService"]
