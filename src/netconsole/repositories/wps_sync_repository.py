from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import closing
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from netconsole.core.paths import PathResolver
from netconsole.core.sqlite_utils import connect_sqlite, initialize_sqlite_wal
from netconsole.core.windows_dpapi import protect_windows_data, unprotect_windows_data
from netconsole.models.wps_sync import WpsSyncTarget, WpsTargetType, build_wps_binding_id


logger = logging.getLogger(__name__)
_RETIRED_SMART_TARGET_CODE = "wps_smart_sheet"
_RETIRED_SMART_TARGET_TYPE = "WPS_SMART_SHEET"
_RETIRED_SHEET_ORDER_DIAGNOSTIC_COLUMN = "sheet_order_probe_diagnostic"


WPS_SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS wps_credentials (
    credential_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    encrypted_token BLOB,
    token_suffix TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_verified_at TEXT NOT NULL DEFAULT '',
    last_verify_status TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wps_sync_targets (
    target_id TEXT PRIMARY KEY,
    binding_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    business_key TEXT NOT NULL,
    target_code TEXT NOT NULL,
    target_type TEXT NOT NULL,
    credential_id TEXT NOT NULL,
    target_name TEXT NOT NULL,
    document_open_url TEXT NOT NULL,
    webhook_url TEXT NOT NULL,
    expected_document_id TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    protocol_version INTEGER NOT NULL DEFAULT 2,
    timeout_seconds INTEGER NOT NULL DEFAULT 30,
    last_test_at TEXT NOT NULL DEFAULT '',
    last_test_status TEXT NOT NULL DEFAULT '',
    last_test_message TEXT NOT NULL DEFAULT '',
    last_sync_at TEXT NOT NULL DEFAULT '',
    last_sync_status TEXT NOT NULL DEFAULT '',
    last_sync_revision TEXT NOT NULL DEFAULT '',
    runtime_capability TEXT NOT NULL DEFAULT 'DEPLOYMENT_PENDING',
    last_runtime_probe_at TEXT NOT NULL DEFAULT '',
    runtime_probe_document_id TEXT NOT NULL DEFAULT '',
    runtime_probe_script_id TEXT NOT NULL DEFAULT '',
    runtime_probe_script_version TEXT NOT NULL DEFAULT '',
    runtime_probe_deployment_id TEXT NOT NULL DEFAULT '',
    binding_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    remote_binding_id TEXT NOT NULL DEFAULT '',
    remote_site_id TEXT NOT NULL DEFAULT '',
    remote_site_name TEXT NOT NULL DEFAULT '',
    remote_business_key TEXT NOT NULL DEFAULT '',
    connection_diagnostic TEXT NOT NULL DEFAULT '',
    runtime_probe_diagnostic TEXT NOT NULL DEFAULT '',
    sync_test_diagnostic TEXT NOT NULL DEFAULT '',
    sheet_tab_color_probe_diagnostic TEXT NOT NULL DEFAULT '',
    column_width_probe_diagnostic TEXT NOT NULL DEFAULT '',
    remote_script_version TEXT NOT NULL DEFAULT '',
    remote_deployment_id TEXT NOT NULL DEFAULT '',
    remote_script_id TEXT NOT NULL DEFAULT '',
    remote_identity_verified_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(site_id, business_key, target_code),
    FOREIGN KEY (credential_id) REFERENCES wps_credentials(credential_id)
);
CREATE TABLE IF NOT EXISTS wps_sync_batches (
    batch_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    business_key TEXT NOT NULL,
    snapshot_revision TEXT NOT NULL,
    snapshot_sha256 TEXT NOT NULL,
    snapshot_generated_at TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    target_count INTEGER NOT NULL DEFAULT 0,
    success_target_count INTEGER NOT NULL DEFAULT 0,
    failed_target_count INTEGER NOT NULL DEFAULT 0,
    result_summary TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS wps_sync_target_runs (
    target_batch_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    target_code TEXT NOT NULL,
    target_type TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    remote_document_id TEXT NOT NULL DEFAULT '',
    remote_script_version TEXT NOT NULL DEFAULT '',
    written_object_count INTEGER NOT NULL DEFAULT 0,
    written_row_count INTEGER NOT NULL DEFAULT 0,
    error_code TEXT NOT NULL DEFAULT '',
    sanitized_error_message TEXT NOT NULL DEFAULT '',
    result_summary TEXT NOT NULL DEFAULT '',
    remote_task_id TEXT NOT NULL DEFAULT '',
    remote_task_type TEXT NOT NULL DEFAULT '',
    remote_task_status TEXT NOT NULL DEFAULT '',
    remote_task_submitted_at TEXT NOT NULL DEFAULT '',
    remote_task_last_polled_at TEXT NOT NULL DEFAULT '',
    remote_task_finished_at TEXT NOT NULL DEFAULT '',
    request_payload_json TEXT NOT NULL DEFAULT '',
    source_format_manifest_json TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (batch_id) REFERENCES wps_sync_batches(batch_id),
    FOREIGN KEY (target_id) REFERENCES wps_sync_targets(target_id)
);
CREATE INDEX IF NOT EXISTS idx_wps_sync_batches_site_business_requested
ON wps_sync_batches(site_id, business_key, requested_at DESC);
"""


class WpsSyncRepository:
    def __init__(
        self,
        paths: PathResolver,
        site_id: str,
        *,
        protect: Callable[[bytes, bytes], bytes] = protect_windows_data,
        unprotect: Callable[[bytes, bytes], bytes] = unprotect_windows_data,
    ) -> None:
        self.paths = paths
        self.site_id = str(site_id or "").strip()
        self.path = paths.site_sync_dir(self.site_id) / "wps_sync.sqlite"
        self._protect = protect
        self._unprotect = unprotect

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            initialize_sqlite_wal(connection)
            connection.executescript(WPS_SYNC_SCHEMA)
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("PRAGMA user_version").fetchone()[0] == 0:
                # Legacy enabled flags included implicit defaults. Require fresh consent.
                connection.execute("UPDATE wps_sync_targets SET enabled = 0 WHERE enabled != 0")
                connection.execute("PRAGMA user_version = 1")
            self._ensure_target_columns(connection)
            self._ensure_target_run_columns(connection)
            self._remove_retired_wps_features(connection)
            connection.commit()

    @staticmethod
    def _ensure_target_columns(connection: sqlite3.Connection) -> None:
        columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(wps_sync_targets)").fetchall()
        }
        for name, definition in {
            "binding_id": "TEXT NOT NULL DEFAULT ''",
            "runtime_capability": "TEXT NOT NULL DEFAULT 'DEPLOYMENT_PENDING'",
            "last_runtime_probe_at": "TEXT NOT NULL DEFAULT ''",
            "runtime_probe_document_id": "TEXT NOT NULL DEFAULT ''",
            "runtime_probe_script_id": "TEXT NOT NULL DEFAULT ''",
            "runtime_probe_script_version": "TEXT NOT NULL DEFAULT ''",
            "runtime_probe_deployment_id": "TEXT NOT NULL DEFAULT ''",
            "binding_status": "TEXT NOT NULL DEFAULT 'UNKNOWN'",
            "remote_binding_id": "TEXT NOT NULL DEFAULT ''",
            "remote_site_id": "TEXT NOT NULL DEFAULT ''",
            "remote_site_name": "TEXT NOT NULL DEFAULT ''",
            "remote_business_key": "TEXT NOT NULL DEFAULT ''",
            "connection_diagnostic": "TEXT NOT NULL DEFAULT ''",
            "runtime_probe_diagnostic": "TEXT NOT NULL DEFAULT ''",
            "sync_test_diagnostic": "TEXT NOT NULL DEFAULT ''",
            "sheet_tab_color_probe_diagnostic": "TEXT NOT NULL DEFAULT ''",
            "column_width_probe_diagnostic": "TEXT NOT NULL DEFAULT ''",
            "remote_script_version": "TEXT NOT NULL DEFAULT ''",
            "remote_deployment_id": "TEXT NOT NULL DEFAULT ''",
            "remote_script_id": "TEXT NOT NULL DEFAULT ''",
            "remote_identity_verified_at": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if name not in columns:
                connection.execute(f"ALTER TABLE wps_sync_targets ADD COLUMN {name} {definition}")
        rows = connection.execute(
            "SELECT target_id, site_id, business_key, target_code, binding_id "
            "FROM wps_sync_targets"
        ).fetchall()
        for row in rows:
            if str(row["binding_id"] or "").strip():
                continue
            connection.execute(
                "UPDATE wps_sync_targets SET binding_id = ? WHERE target_id = ?",
                (
                    build_wps_binding_id(
                        str(row["site_id"]),
                        str(row["business_key"]),
                        str(row["target_code"]),
                    ),
                    str(row["target_id"]),
                ),
            )

    @staticmethod
    def _ensure_target_run_columns(connection: sqlite3.Connection) -> None:
        columns = {
            str(row["name"])
            for row in connection.execute(
                "PRAGMA table_info(wps_sync_target_runs)"
            ).fetchall()
        }
        for name, definition in {
            "remote_task_id": "TEXT NOT NULL DEFAULT ''",
            "remote_task_type": "TEXT NOT NULL DEFAULT ''",
            "remote_task_status": "TEXT NOT NULL DEFAULT ''",
            "remote_task_submitted_at": "TEXT NOT NULL DEFAULT ''",
            "remote_task_last_polled_at": "TEXT NOT NULL DEFAULT ''",
            "remote_task_finished_at": "TEXT NOT NULL DEFAULT ''",
            "request_payload_json": "TEXT NOT NULL DEFAULT ''",
            "source_format_manifest_json": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if name not in columns:
                connection.execute(
                    f"ALTER TABLE wps_sync_target_runs ADD COLUMN {name} {definition}"
                )

    @staticmethod
    def _remove_retired_wps_features(connection: sqlite3.Connection) -> None:
        retired_targets = connection.execute(
            "SELECT target_id, credential_id FROM wps_sync_targets "
            "WHERE target_code = ? OR target_type = ?",
            (_RETIRED_SMART_TARGET_CODE, _RETIRED_SMART_TARGET_TYPE),
        ).fetchall()
        retired_target_ids = {str(row["target_id"]) for row in retired_targets}
        retired_credentials = {str(row["credential_id"]) for row in retired_targets}
        affected_batches = {
            str(row["batch_id"])
            for row in connection.execute(
                "SELECT DISTINCT batch_id FROM wps_sync_target_runs "
                "WHERE target_code = ? OR target_type = ?",
                (_RETIRED_SMART_TARGET_CODE, _RETIRED_SMART_TARGET_TYPE),
            ).fetchall()
        }
        if retired_target_ids:
            placeholders = ",".join("?" for _value in retired_target_ids)
            affected_batches.update(
                str(row["batch_id"])
                for row in connection.execute(
                    f"SELECT DISTINCT batch_id FROM wps_sync_target_runs "
                    f"WHERE target_id IN ({placeholders})",
                    tuple(retired_target_ids),
                ).fetchall()
            )
            connection.execute(
                f"DELETE FROM wps_sync_target_runs WHERE target_id IN ({placeholders})",
                tuple(retired_target_ids),
            )
        connection.execute(
            "DELETE FROM wps_sync_target_runs WHERE target_code = ? OR target_type = ?",
            (_RETIRED_SMART_TARGET_CODE, _RETIRED_SMART_TARGET_TYPE),
        )
        for batch_id in affected_batches:
            WpsSyncRepository._repair_batch_after_target_removal(connection, batch_id)
        removed_targets = connection.execute(
            "DELETE FROM wps_sync_targets WHERE target_code = ? OR target_type = ?",
            (_RETIRED_SMART_TARGET_CODE, _RETIRED_SMART_TARGET_TYPE),
        ).rowcount
        removed_credentials = 0
        for credential_id in retired_credentials:
            removed_credentials += connection.execute(
                "DELETE FROM wps_credentials WHERE credential_id = ? "
                "AND NOT EXISTS ("
                "SELECT 1 FROM wps_sync_targets WHERE credential_id = ?"
                ")",
                (credential_id, credential_id),
            ).rowcount

        columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(wps_sync_targets)").fetchall()
        }
        if _RETIRED_SHEET_ORDER_DIAGNOSTIC_COLUMN in columns:
            connection.execute(
                f"ALTER TABLE wps_sync_targets "
                f"DROP COLUMN {_RETIRED_SHEET_ORDER_DIAGNOSTIC_COLUMN}"
            )
        if removed_targets or removed_credentials:
            logger.info(
                "Removed retired WPS target configuration: targets=%s credentials=%s",
                removed_targets,
                removed_credentials,
            )

    @staticmethod
    def _repair_batch_after_target_removal(
        connection: sqlite3.Connection,
        batch_id: str,
    ) -> None:
        runs = connection.execute(
            "SELECT target_code, target_type, status, result_summary "
            "FROM wps_sync_target_runs WHERE batch_id = ? ORDER BY target_code",
            (batch_id,),
        ).fetchall()
        if not runs:
            connection.execute(
                "DELETE FROM wps_sync_batches WHERE batch_id = ?",
                (batch_id,),
            )
            return
        batch = connection.execute(
            "SELECT status, completed_at, result_summary FROM wps_sync_batches "
            "WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()
        if batch is None:
            return
        statuses = [str(run["status"] or "") for run in runs]
        success_count = sum(
            status in {"SUCCESS", "SUCCESS_WITH_WARNINGS"} for status in statuses
        )
        failed_count = sum(status == "FAILED" for status in statuses)
        warning_count = sum(status == "SUCCESS_WITH_WARNINGS" for status in statuses)
        unknown_count = sum(status == "REMOTE_RESULT_UNKNOWN" for status in statuses)
        unfinished = any(
            status
            not in {"SUCCESS", "SUCCESS_WITH_WARNINGS", "FAILED", "REMOTE_RESULT_UNKNOWN"}
            for status in statuses
        )
        status = (
            "REMOTE_RESULT_UNKNOWN"
            if unknown_count
            else "RUNNING"
            if unfinished
            else "SUCCESS_WITH_WARNINGS"
            if failed_count == 0 and warning_count
            else "SUCCESS"
            if failed_count == 0
            else "FAILED"
            if success_count == 0
            else "PARTIAL_SUCCESS"
        )
        summary = _json_object(batch["result_summary"])
        raw_targets = summary.get("targets")
        targets = [
            dict(item)
            for item in raw_targets
            if isinstance(item, dict)
            and str(item.get("target_code") or "") != _RETIRED_SMART_TARGET_CODE
            and str(item.get("target_type") or "") != _RETIRED_SMART_TARGET_TYPE
        ] if isinstance(raw_targets, list) else [
            _json_object(run["result_summary"]) for run in runs
        ]
        summary.update(
            {
                "status": status,
                "target_count": len(runs),
                "success_count": success_count,
                "failed_count": failed_count,
                "unknown_count": unknown_count,
                "warning_count": warning_count,
                "partial_success": status == "PARTIAL_SUCCESS",
                "targets": targets,
            }
        )
        completed_at = str(batch["completed_at"] or "")
        if not completed_at and not unfinished and not unknown_count:
            completed_at = _now()
        connection.execute(
            "UPDATE wps_sync_batches SET status = ?, target_count = ?, "
            "success_target_count = ?, failed_target_count = ?, completed_at = ?, "
            "result_summary = ? WHERE batch_id = ?",
            (
                status,
                len(runs),
                success_count,
                failed_count,
                completed_at,
                json.dumps(summary, ensure_ascii=False, sort_keys=True),
                batch_id,
            ),
        )

    def upsert_target(
        self,
        *,
        business_key: str,
        target_code: str,
        target_type: WpsTargetType,
        target_name: str,
        document_open_url: str,
        webhook_url: str,
        expected_document_id: str,
        enabled: bool = False,
        timeout_seconds: int = 30,
        token: str | None = None,
        credential_id: str | None = None,
    ) -> WpsSyncTarget:
        self.initialize()
        now = _now()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT target_id, binding_id, credential_id FROM wps_sync_targets "
                "WHERE site_id = ? AND business_key = ? AND target_code = ?",
                (self.site_id, business_key, target_code),
            ).fetchone()
            target_id = str(row["target_id"]) if row else f"wst_{uuid4().hex}"
            binding_id = (
                str(row["binding_id"])
                if row and str(row["binding_id"] or "").strip()
                else build_wps_binding_id(self.site_id, business_key, target_code)
            )
            credential_id = (
                str(credential_id)
                if credential_id is not None
                else str(row["credential_id"])
                if row
                else f"wsc_{uuid4().hex}"
            )
            connection.execute(
                """
                INSERT INTO wps_credentials (
                    credential_id, name, created_at, updated_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(credential_id) DO UPDATE SET
                    name = excluded.name,
                    updated_at = excluded.updated_at
                """,
                (credential_id, "WPS AirScript", now, now),
            )
            if token is not None:
                normalized = str(token).strip()
                if not normalized:
                    raise ValueError("WPS Token 不能为空")
                encrypted = self._protect(
                    normalized.encode("utf-8"),
                    self._entropy(credential_id),
                )
                connection.execute(
                    "UPDATE wps_credentials SET encrypted_token = ?, token_suffix = ?, "
                    "updated_at = ? WHERE credential_id = ?",
                    (encrypted, normalized[-4:], now, credential_id),
                )
            connection.execute(
                """
                INSERT INTO wps_sync_targets (
                    target_id, binding_id, site_id, business_key, target_code, target_type,
                    credential_id, target_name, document_open_url, webhook_url,
                    expected_document_id, enabled, protocol_version,
                    timeout_seconds, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2, ?, ?, ?)
                ON CONFLICT(site_id, business_key, target_code) DO UPDATE SET
                    target_type = excluded.target_type,
                    credential_id = excluded.credential_id,
                    target_name = excluded.target_name,
                    document_open_url = excluded.document_open_url,
                    webhook_url = excluded.webhook_url,
                    expected_document_id = excluded.expected_document_id,
                    enabled = excluded.enabled,
                    timeout_seconds = excluded.timeout_seconds,
                    updated_at = excluded.updated_at
                """,
                (
                    target_id,
                    binding_id,
                    self.site_id,
                    business_key,
                    target_code,
                    target_type.value,
                    credential_id,
                    target_name,
                    document_open_url,
                    webhook_url,
                    expected_document_id,
                    int(enabled),
                    max(5, min(int(timeout_seconds), 120)),
                    now,
                    now,
                ),
            )
            connection.commit()
        return self.get_target(business_key, target_code)

    def list_targets(self, business_key: str) -> list[WpsSyncTarget]:
        self.initialize()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT t.*, c.token_suffix,
                       CASE WHEN c.encrypted_token IS NULL THEN 0 ELSE 1 END AS token_configured
                FROM wps_sync_targets t
                JOIN wps_credentials c ON c.credential_id = t.credential_id
                WHERE t.site_id = ? AND t.business_key = ?
                ORDER BY t.target_code
                """,
                (self.site_id, business_key),
            ).fetchall()
        return [_target_from_row(row) for row in rows]

    def find_document_script_conflicts(
        self,
        *,
        business_key: str,
        target_code: str,
        document_id: str,
        script_id: str,
    ) -> list[dict[str, str]]:
        """只读检查其他局点是否已使用同一 WPS 文档共享脚本。"""

        if not document_id or not script_id or not self.paths.sites_dir.is_dir():
            return []
        conflicts: list[dict[str, str]] = []
        for site_dir in self.paths.sites_dir.iterdir():
            if not site_dir.is_dir() or site_dir.name == self.site_id:
                continue
            path = site_dir / "sync" / "wps_sync.sqlite"
            if not path.is_file():
                continue
            try:
                with closing(sqlite3.connect(
                    f"file:{Path(path).as_posix()}?mode=ro", uri=True
                )) as connection:
                    columns = {
                        str(row[1])
                        for row in connection.execute(
                            "PRAGMA table_info(wps_sync_targets)"
                        )
                    }
                    if not {
                        "site_id",
                        "business_key",
                        "target_code",
                        "target_name",
                        "expected_document_id",
                        "webhook_url",
                    }.issubset(columns):
                        continue
                    rows = connection.execute(
                        "SELECT site_id, target_code, target_name, webhook_url "
                        "FROM wps_sync_targets "
                        "WHERE business_key = ? AND expected_document_id = ?",
                        (business_key, document_id),
                    ).fetchall()
            except sqlite3.Error as exc:
                raise RuntimeError(f"无法读取局点 {site_dir.name} 的 WPS 配置") from exc
            for row_site_id, row_target_code, target_name, webhook_url in rows:
                if str(row_target_code) != target_code:
                    continue
                if _webhook_script_id(str(webhook_url or "")) != script_id:
                    continue
                conflicts.append(
                    {
                        "site_id": str(row_site_id),
                        "target_code": str(row_target_code),
                        "target_name": str(target_name),
                    }
                )
        return conflicts

    def get_target(self, business_key: str, target_code: str) -> WpsSyncTarget:
        targets = [
            target
            for target in self.list_targets(business_key)
            if target.target_code == target_code
        ]
        if not targets:
            raise KeyError(target_code)
        return targets[0]

    def resolve_token(self, target: WpsSyncTarget) -> str:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT encrypted_token FROM wps_credentials WHERE credential_id = ?",
                (target.credential_id,),
            ).fetchone()
        if row is None or row["encrypted_token"] is None:
            return ""
        clear = self._unprotect(
            bytes(row["encrypted_token"]),
            self._entropy(target.credential_id),
        )
        return clear.decode("utf-8")

    def update_target_test(self, target_id: str, *, status: str, message: str) -> None:
        self._update_target(
            target_id,
            "last_test_at = ?, last_test_status = ?, last_test_message = ?",
            (_now(), status, _sanitize(message)),
        )

    def update_target_sync(
        self,
        target_id: str,
        *,
        status: str,
        revision: str,
    ) -> None:
        self._update_target(
            target_id,
            "last_sync_at = ?, last_sync_status = ?, last_sync_revision = ?",
            (_now(), status, revision),
        )

    def update_target_remote_state(
        self,
        target_id: str,
        *,
        binding_status: str,
        result: dict[str, object],
        runtime_capability: str | None = None,
        persist_runtime_identity: bool = True,
    ) -> None:
        assignments = ["binding_status = ?"]
        values: list[object] = [str(binding_status or "UNKNOWN")]
        for keys, column in (
            (("remote_binding_id", "binding_id"), "remote_binding_id"),
            (("remote_site_id", "site_id"), "remote_site_id"),
            (("remote_site_name", "site_name"), "remote_site_name"),
            (("remote_business_key", "business_key"), "remote_business_key"),
        ):
            source = next((key for key in keys if key in result), "")
            if not source:
                continue
            assignments.append(f"{column} = ?")
            values.append(str(result.get(source) or ""))
        if persist_runtime_identity and any(key in result for key in (
            "document_id", "script_id", "script_version", "deployment_id"
        )):
            assignments.extend([
                "runtime_probe_document_id = ?",
                "runtime_probe_script_id = ?",
                "runtime_probe_script_version = ?",
                "runtime_probe_deployment_id = ?",
            ])
            values.extend([
                str(result.get("document_id") or ""),
                str(result.get("script_id") or ""),
                str(result.get("script_version") or ""),
                str(result.get("deployment_id") or ""),
            ])
        if runtime_capability is not None:
            assignments.extend(["runtime_capability = ?", "last_runtime_probe_at = ?"])
            values.extend([str(runtime_capability), _now()])
        self._update_target(target_id, ", ".join(assignments), values)

    def update_target_remote_identity(
        self,
        target_id: str,
        *,
        result: dict[str, object],
    ) -> None:
        self._update_target(
            target_id,
            "remote_script_version = ?, remote_deployment_id = ?, "
            "remote_script_id = ?, remote_identity_verified_at = ?",
            (
                str(result.get("script_version") or ""),
                str(result.get("deployment_id") or ""),
                str(result.get("script_id") or ""),
                _now(),
            ),
        )

    def record_connection_test(
        self,
        target_id: str,
        *,
        result: dict[str, object] | None,
        diagnostic: dict[str, object],
    ) -> None:
        """Persist connection status, diagnostic and remote identity in one commit."""
        result = result or {}
        assignments = [
            "last_test_at = ?",
            "last_test_status = ?",
            "last_test_message = ?",
            "connection_diagnostic = ?",
        ]
        values: list[object] = [
            _now(),
            str(diagnostic.get("status") or "FAILED"),
            _sanitize(str(diagnostic.get("message") or "")),
            json.dumps(diagnostic, ensure_ascii=False, sort_keys=True),
        ]
        if result:
            assignments.extend([
                "binding_status = ?",
                "remote_binding_id = ?",
                "remote_site_id = ?",
                "remote_site_name = ?",
                "remote_business_key = ?",
                "remote_script_version = ?",
                "remote_deployment_id = ?",
                "remote_script_id = ?",
                "remote_identity_verified_at = ?",
            ])
            values.extend([
                str(result.get("binding_status") or "UNKNOWN"),
                str(result.get("remote_binding_id") or result.get("binding_id") or ""),
                str(result.get("remote_site_id") or result.get("site_id") or ""),
                str(result.get("remote_site_name") or result.get("site_name") or ""),
                str(result.get("remote_business_key") or result.get("business_key") or ""),
                str(result.get("script_version") or ""),
                str(result.get("deployment_id") or ""),
                str(result.get("script_id") or ""),
                _now(),
            ])
        self._update_target(target_id, ", ".join(assignments), values)

    def update_target_diagnostic(
        self,
        target_id: str,
        *,
        operation: str,
        diagnostic: dict[str, object],
    ) -> None:
        column = {
            "connection_test": "connection_diagnostic",
            "runtime_write_probe": "runtime_probe_diagnostic",
            "sync_test_sheet": "sync_test_diagnostic",
            "sheet_tab_color_probe": "sheet_tab_color_probe_diagnostic",
            "column_width_probe": "column_width_probe_diagnostic",
        }.get(str(operation))
        if not column:
            raise ValueError(f"unsupported WPS diagnostic operation: {operation}")
        self._update_target(
            target_id,
            f"{column} = ?",
            (json.dumps(diagnostic, ensure_ascii=False, sort_keys=True),),
        )

    def set_runtime_capability(self, target_id: str, value: str) -> None:
        self._update_target(
            target_id,
            "runtime_capability = ?, last_runtime_probe_at = ?",
            (str(value), _now()),
        )

    def clear_runtime_probe_identity(self, target_id: str) -> None:
        self._update_target(
            target_id,
            "runtime_capability = ?, last_runtime_probe_at = ?, "
            "last_test_at = ?, last_test_status = ?, last_test_message = ?, "
            "runtime_probe_document_id = ?, runtime_probe_script_id = ?, "
            "runtime_probe_script_version = ?, runtime_probe_deployment_id = ?, "
            "connection_diagnostic = ?, runtime_probe_diagnostic = ?, "
            "sync_test_diagnostic = ?, sheet_tab_color_probe_diagnostic = ?, "
            "column_width_probe_diagnostic = ?, "
            "remote_script_version = ?, "
            "remote_deployment_id = ?, remote_script_id = ?, "
            "remote_identity_verified_at = ?",
            (
                "DEPLOYMENT_PENDING", "", "", "", "", "", "", "",
                "", "", "", "", "", "", "", "", "", "",
            ),
        )

    def create_batch(
        self,
        *,
        batch_id: str,
        business_key: str,
        revision: str,
        snapshot_sha256: str,
        snapshot_generated_at: str,
        target_count: int,
    ) -> None:
        self.initialize()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO wps_sync_batches (
                    batch_id, site_id, business_key, snapshot_revision,
                    snapshot_sha256, snapshot_generated_at, requested_at,
                    status, target_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?)
                """,
                (
                    batch_id,
                    self.site_id,
                    business_key,
                    revision,
                    snapshot_sha256,
                    snapshot_generated_at,
                    _now(),
                    target_count,
                ),
            )
            connection.commit()

    def create_target_run(
        self,
        *,
        target_batch_id: str,
        batch_id: str,
        target: WpsSyncTarget,
        request_payload: dict[str, object] | None = None,
        source_format_manifest: dict[str, object] | None = None,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO wps_sync_target_runs (
                    target_batch_id, batch_id, target_id, target_code,
                    target_type, started_at, status, request_payload_json,
                    source_format_manifest_json
                ) VALUES (?, ?, ?, ?, ?, ?, 'REMOTE_SUBMITTING', ?, ?)
                """,
                (
                    target_batch_id,
                    batch_id,
                    target.target_id,
                    target.target_code,
                    target.target_type.value,
                    _now(),
                    json.dumps(
                        request_payload or {}, ensure_ascii=False, separators=(",", ":")
                    ),
                    json.dumps(
                        source_format_manifest or {},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                ),
            )
            connection.commit()

    def update_remote_task_submitted(
        self,
        target_batch_id: str,
        *,
        task_id: str,
        task_type: str,
        remote_status: str,
    ) -> None:
        now = _now()
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE wps_sync_target_runs SET
                    status = 'REMOTE_SUBMITTED', remote_task_id = ?,
                    remote_task_type = ?, remote_task_status = ?,
                    remote_task_submitted_at = CASE
                        WHEN remote_task_submitted_at = '' THEN ?
                        ELSE remote_task_submitted_at
                    END,
                    error_code = '', sanitized_error_message = ''
                WHERE target_batch_id = ?
                """,
                (task_id, task_type, remote_status, now, target_batch_id),
            )
            connection.commit()

    def update_remote_task_poll(
        self,
        target_batch_id: str,
        *,
        status: str,
        remote_status: str,
        error_code: str = "",
        error_message: str = "",
        polled_at: str | None = None,
        remote_business_result: dict[str, object] | None = None,
    ) -> None:
        updates = [
            "status = ?",
            "remote_task_status = ?",
            "error_code = ?",
            "sanitized_error_message = ?",
        ]
        values: list[object] = [
            status,
            remote_status,
            error_code,
            _sanitize(error_message),
        ]
        if polled_at is not None:
            updates.insert(2, "remote_task_last_polled_at = ?")
            values.insert(2, str(polled_at or _now()))
        if remote_business_result is not None:
            updates.append("result_summary = ?")
            values.append(
                json.dumps(
                    {"remote_business_result": remote_business_result},
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
        values.append(target_batch_id)
        with self._connect() as connection:
            connection.execute(
                f"UPDATE wps_sync_target_runs SET {', '.join(updates)} "
                "WHERE target_batch_id = ?",
                tuple(values),
            )
            connection.commit()

    def find_resumable_batch(
        self,
        business_key: str,
        target_codes: Iterable[str],
    ) -> dict[str, object] | None:
        self.initialize()
        requested = {str(code) for code in target_codes}
        with self._connect() as connection:
            batches = connection.execute(
                """
                SELECT * FROM wps_sync_batches
                WHERE site_id = ? AND business_key = ?
                  AND status IN ('RUNNING', 'REMOTE_RESULT_UNKNOWN', 'FAILED')
                ORDER BY requested_at DESC
                """,
                (self.site_id, business_key),
            ).fetchall()
            for batch in batches:
                runs = connection.execute(
                    "SELECT * FROM wps_sync_target_runs WHERE batch_id = ? ORDER BY target_code",
                    (batch["batch_id"],),
                ).fetchall()
                timeout_recovery = (
                    str(batch["status"] or "") == "FAILED"
                    and bool(str(batch["completed_at"] or "").strip())
                    and any(
                        str(run["error_code"] or "") == "WPS_REMOTE_TASK_TIMEOUT"
                        and bool(str(run["remote_task_id"] or "").strip())
                        for run in runs
                    )
                )
                if str(batch["completed_at"] or "").strip() and not timeout_recovery:
                    continue
                if {str(run["target_code"]) for run in runs} != requested:
                    continue
                if len(runs) != int(batch["target_count"] or 0):
                    continue
                if any(not str(run["request_payload_json"] or "") for run in runs):
                    continue
                item = dict(batch)
                item["result_summary"] = _json_object(item.get("result_summary"))
                item["targets"] = [_target_run_from_row(run, include_private=True) for run in runs]
                return item
        return None

    def complete_target_run(
        self,
        target_batch_id: str,
        *,
        status: str,
        result: dict[str, object],
        error_code: str = "",
        error_message: str = "",
        remote_task_status: str = "finished",
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE wps_sync_target_runs SET
                    completed_at = ?, status = ?, remote_document_id = ?,
                    remote_script_version = ?, written_object_count = ?,
                    written_row_count = ?, error_code = ?,
                    sanitized_error_message = ?, result_summary = ?,
                    remote_task_status = ?, remote_task_finished_at = ?
                WHERE target_batch_id = ?
                """,
                (
                    _now(),
                    status,
                    str(result.get("document_id") or ""),
                    str(result.get("script_version") or ""),
                    int(result.get("written_object_count") or 0),
                    int(result.get("written_row_count") or 0),
                    error_code,
                    _sanitize(error_message),
                    json.dumps(result, ensure_ascii=False, sort_keys=True),
                    remote_task_status,
                    _now(),
                    target_batch_id,
                ),
            )
            connection.commit()

    def update_batch_state(
        self,
        batch_id: str,
        *,
        status: str,
        summary: dict[str, object],
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE wps_sync_batches SET status = ?, result_summary = ? WHERE batch_id = ?",
                (
                    status,
                    json.dumps(summary, ensure_ascii=False, sort_keys=True),
                    batch_id,
                ),
            )
            connection.commit()

    def complete_batch(
        self,
        batch_id: str,
        *,
        status: str,
        success_count: int,
        failed_count: int,
        summary: dict[str, object],
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE wps_sync_batches SET completed_at = ?, status = ?,
                    success_target_count = ?, failed_target_count = ?,
                    result_summary = ? WHERE batch_id = ?
                """,
                (
                    _now(),
                    status,
                    success_count,
                    failed_count,
                    json.dumps(summary, ensure_ascii=False, sort_keys=True),
                    batch_id,
                ),
            )
            connection.commit()

    def recent_batches(self, business_key: str, limit: int = 10) -> list[dict[str, object]]:
        import json

        self.initialize()
        with self._connect() as connection:
            batches = connection.execute(
                "SELECT * FROM wps_sync_batches WHERE site_id = ? AND business_key = ? "
                "ORDER BY requested_at DESC LIMIT ?",
                (self.site_id, business_key, max(1, min(int(limit), 100))),
            ).fetchall()
            result: list[dict[str, object]] = []
            for batch in batches:
                item = dict(batch)
                summary = str(item.pop("result_summary", "") or "")
                item["result_summary"] = json.loads(summary) if summary else {}
                runs = connection.execute(
                    "SELECT * FROM wps_sync_target_runs WHERE batch_id = ? ORDER BY target_code",
                    (item["batch_id"],),
                ).fetchall()
                item["targets"] = [
                    _target_run_from_row(row, include_private=False) for row in runs
                ]
                result.append(item)
        return result

    def _connect(self) -> sqlite3.Connection:
        connection = connect_sqlite(self.path, foreign_keys=True)
        connection.row_factory = sqlite3.Row
        return connection

    def _entropy(self, credential_id: str) -> bytes:
        return f"NetConsole:WPS:{self.site_id}:{credential_id}".encode("utf-8")

    def _update_target(
        self,
        target_id: str,
        assignment: str,
        values: Iterable[object],
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                f"UPDATE wps_sync_targets SET {assignment}, updated_at = ? WHERE target_id = ?",
                (*values, _now(), target_id),
            )
            connection.commit()


def _target_from_row(row: sqlite3.Row) -> WpsSyncTarget:
    return WpsSyncTarget(
        target_id=str(row["target_id"]),
        binding_id=str(row["binding_id"] or ""),
        site_id=str(row["site_id"]),
        business_key=str(row["business_key"]),
        target_code=str(row["target_code"]),
        target_type=WpsTargetType(str(row["target_type"])),
        credential_id=str(row["credential_id"]),
        target_name=str(row["target_name"]),
        document_open_url=str(row["document_open_url"]),
        webhook_url=str(row["webhook_url"]),
        expected_document_id=str(row["expected_document_id"]),
        enabled=bool(row["enabled"]),
        protocol_version=int(row["protocol_version"]),
        timeout_seconds=int(row["timeout_seconds"]),
        token_configured=bool(row["token_configured"]),
        token_suffix=str(row["token_suffix"] or ""),
        last_test_at=str(row["last_test_at"] or ""),
        last_test_status=str(row["last_test_status"] or ""),
        last_test_message=str(row["last_test_message"] or ""),
        last_sync_at=str(row["last_sync_at"] or ""),
        last_sync_status=str(row["last_sync_status"] or ""),
        last_sync_revision=str(row["last_sync_revision"] or ""),
        runtime_capability=str(row["runtime_capability"] or "DEPLOYMENT_PENDING"),
        last_runtime_probe_at=str(row["last_runtime_probe_at"] or ""),
        runtime_probe_document_id=str(row["runtime_probe_document_id"] or ""),
        runtime_probe_script_id=str(row["runtime_probe_script_id"] or ""),
        runtime_probe_script_version=str(row["runtime_probe_script_version"] or ""),
        runtime_probe_deployment_id=str(row["runtime_probe_deployment_id"] or ""),
        binding_status=str(row["binding_status"] or "UNKNOWN"),
        remote_binding_id=str(row["remote_binding_id"] or ""),
        remote_site_id=str(row["remote_site_id"] or ""),
        remote_site_name=str(row["remote_site_name"] or ""),
        remote_business_key=str(row["remote_business_key"] or ""),
        connection_diagnostic=_diagnostic_from_row(row, "connection_diagnostic"),
        runtime_probe_diagnostic=_diagnostic_from_row(row, "runtime_probe_diagnostic"),
        sync_test_diagnostic=_diagnostic_from_row(row, "sync_test_diagnostic"),
        sheet_tab_color_probe_diagnostic=_diagnostic_from_row(
            row, "sheet_tab_color_probe_diagnostic"
        ),
        column_width_probe_diagnostic=_diagnostic_from_row(
            row, "column_width_probe_diagnostic"
        ),
        remote_script_version=str(row["remote_script_version"] or ""),
        remote_deployment_id=str(row["remote_deployment_id"] or ""),
        remote_script_id=str(row["remote_script_id"] or ""),
        remote_identity_verified_at=str(row["remote_identity_verified_at"] or ""),
    )


def _diagnostic_from_row(row: sqlite3.Row, column: str) -> dict[str, object]:
    raw = str(row[column] or "")
    if not raw:
        return {}
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return dict(decoded) if isinstance(decoded, dict) else {}


def _target_run_from_row(
    row: sqlite3.Row,
    *,
    include_private: bool,
) -> dict[str, object]:
    item = dict(row)
    item["result_summary"] = _json_object(item.get("result_summary"))
    task_id = str(item.pop("remote_task_id", "") or "")
    item["remote_task_id_masked"] = _mask_remote_task_id(task_id)
    request_payload = _json_object(item.pop("request_payload_json", ""))
    source_format_manifest = _json_object(
        item.pop("source_format_manifest_json", "")
    )
    if include_private:
        item["remote_task_id"] = task_id
        item["request_payload"] = request_payload
        item["source_format_manifest"] = source_format_manifest
    return item


def _json_object(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        return dict(value)
    raw = str(value or "")
    if not raw:
        return {}
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return dict(decoded) if isinstance(decoded, dict) else {}


def _mask_remote_task_id(value: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        return ""
    if len(normalized) <= 12:
        return f"{normalized[:4]}...{normalized[-2:]}"
    return f"{normalized[:8]}...{normalized[-4:]}"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sanitize(value: str) -> str:
    text = str(value or "").replace("AirScript-Token", "credential")
    return text[:500]


def _webhook_script_id(value: str) -> str:
    parts = [part for part in urlsplit(value).path.split("/") if part]
    try:
        return parts[parts.index("script") + 1]
    except (ValueError, IndexError):
        return ""


__all__ = ["WPS_SYNC_SCHEMA", "WpsSyncRepository"]
