from __future__ import annotations

import json
import os
import sqlite3
import uuid
import threading
import time
from collections.abc import Callable, Collection
from dataclasses import asdict, replace
from typing import Any

from netconsole.core import app_logger
from netconsole.core.build_metadata import current_build_metadata
from netconsole.core.paths import PathResolver
from netconsole.core.version import APP_VERSION
from netconsole.models.task_snapshot import (
    CURRENT_TEXT_SCHEMA_VERSION,
    TEXT_INTEGRITY_VALUES,
    TaskEvent,
    TaskSnapshot,
    normalize_task_trigger_source,
    utc_now_iso,
)
from netconsole.models.task_state import TERMINAL_TASK_STATES, TaskState
from netconsole.repositories.task_repository import TaskRepository
from netconsole.services.background_job import BackgroundJob
from netconsole.services.job_center.runtime.task_event_hub import TaskEventHub
from netconsole.services.job_center.runtime.task_runtime import TaskLaunch, TaskRuntime
from netconsole.services.job_center.task_authority_index import TaskAuthorityIndex
from netconsole.services.job_center.task_cleanup_service import TaskCleanupService
from netconsole.services.job_center.task_event_retention_service import TaskEventRetentionService
from netconsole.services.job_center.web_export_event_safety import (
    is_web_export_task,
    sanitize_web_export_event,
    sanitize_web_export_snapshot,
)


_ACTIVE_TASK_STATES = frozenset(
    {TaskState.PENDING, TaskState.STARTING, TaskState.RUNNING, TaskState.STOPPING}
)

# Rapid progress events are coalesced into one database write per window:
# the first event in a window persists immediately (read-your-writes for
# API readers), later ones only replace the pending payload broadcast live,
# and the latest is flushed when the window expires or any non-progress
# event for the task arrives. Terminal and integrity events never defer.
PROGRESS_PERSIST_COALESCE_WINDOW_SECONDS = 1.0


class TaskResourceConflictError(RuntimeError):
    def __init__(self, message: str, *, task: TaskSnapshot, resource_keys: list[str]) -> None:
        super().__init__(message)
        self.task = task
        self.resource_keys = list(resource_keys)


class TaskApplicationService:
    """Qt、FastAPI 等宿主共享的任务应用层与持久化入口。"""

    def __init__(
        self,
        paths: PathResolver | None = None,
        event_hub: TaskEventHub | None = None,
        *,
        site_name: str = "demo",
        reconcile_on_start: bool = True,
    ) -> None:
        self.paths = paths or PathResolver()
        self.site_name = str(site_name or "demo")
        self.runtime = TaskRuntime(paths=self.paths, event_bus=event_hub or TaskEventHub())
        self._repositories: dict[str, TaskRepository] = {}
        self._task_authority_index = TaskAuthorityIndex(self.paths)
        self._recovered_sites: set[str] = set()
        self._job_sites: dict[str, str] = {}
        self._before_cleanup_guards: list[
            Callable[[str, list[tuple[str, TaskSnapshot | None]]], Collection[str] | None]
        ] = []
        self._reconcile_on_start = bool(reconcile_on_start)
        self._shutdown_lock = threading.RLock()
        self._resource_guard = threading.Lock()
        # task_id -> [pending progress envelope or None, window start monotonic]
        self._progress_coalesce: dict[str, list[object]] = {}
        self._progress_coalesce_lock = threading.RLock()
        build_metadata = current_build_metadata(self.paths.app_root)
        self._producer_commit = str(
            build_metadata.get("git_commit_full") or "unknown"
        )
        self.events.add_guard(self._persist_event)
        if self._reconcile_on_start:
            self.reconcile_orphaned_local_tasks()

    def rebind_site(self, site_name: str) -> None:
        """切换当前局点默认作用域；已完成任务仍按其记录的局点读取。"""

        self.site_name = str(site_name or "demo")
        if self.site_name not in self._recovered_sites:
            # Site switching is a runtime lifecycle boundary too.  Recover
            # only the target site's bounded active-task set after all Task
            # event subscribers have been attached; never scan other sites.
            self.reconcile_orphaned_local_tasks(site_name=self.site_name)

    def register_before_cleanup_guard(
        self,
        guard: Callable[[str, list[tuple[str, TaskSnapshot | None]]], Collection[str] | None],
    ) -> Callable[[], None]:
        with self._shutdown_lock:
            if guard not in self._before_cleanup_guards:
                self._before_cleanup_guards.append(guard)

        def unsubscribe() -> None:
            with self._shutdown_lock:
                if guard in self._before_cleanup_guards:
                    self._before_cleanup_guards.remove(guard)

        return unsubscribe

    @property
    def events(self) -> TaskEventHub:
        return self.runtime.events

    def repository(self, site_name: str | None = None) -> TaskRepository:
        site = str(site_name or self.site_name or "demo")
        repository = self._repositories.get(site)
        if repository is None:
            repository = TaskRepository(self.paths.site_tasks_db_path(site))
            self._repositories[site] = repository
        if self._reconcile_on_start and site not in self._recovered_sites:
            self._recovered_sites.add(site)
            changed = repository.reconcile_orphaned_local_tasks(self._is_process_alive)
            self._publish_recovered_terminal_tasks(changed)
        return repository

    def _task_site(self, task_id: str, site_name: str | None = None) -> str:
        """Resolve a task's repository without scanning other site databases.

        An explicit site is authoritative for history queries.  Active tasks
        retain their site in ``_job_sites`` so a current-site change cannot
        redirect a worker callback or a local control operation.
        """

        return str(
            site_name
            or self._job_sites.get(str(task_id))
            or self._task_authority_index.resolve(str(task_id))
            or self.site_name
            or "demo"
        )

    def prepare(self, job: BackgroundJob) -> TaskLaunch:
        self._ensure_accepting_work()
        job_id = job.job_id or uuid.uuid4().hex
        runtime_job = BackgroundJob.from_dict({**job.to_dict(), "job_id": job_id})
        params = dict(runtime_job.params or {})
        site_name = str(params.get("site_name") or self.site_name or "demo")
        resource_keys = self._resource_keys(params)
        owner_and_type = (params.get("owner"), runtime_job.task_type)
        if owner_and_type in (
            ("web_device_task_center", "device_maintenance_collection"),
            ("web_device_management", "device_diagnostic_download"),
            ("web_device_management", "device_connection_test"),
            ("web_config_collection", "config_web_snapshot_fetch"),
        ) or (owner_and_type == ("web_file_management", "file_management_download") and params.get("source_kind") == "remote"):
            device_ids = params.get("device_uuids") or [params.get("device_uuid") or params.get("device_id")]
            resource_keys.extend(
                f"device-collection:v1:{site_name.casefold()}:{device_id.strip().casefold()}"
                for device_id in device_ids if isinstance(device_id, str) and device_id.strip()
            )
            resource_keys = list(dict.fromkeys(resource_keys))
            params.setdefault("resource_conflict_message", "该局点已有任务正在使用目标设备，请稍后重试")
        now = utc_now_iso()
        initial_result: dict[str, object] = {}
        if owner_and_type[0] == "web_ac":
            if runtime_job.task_type == "ac_fit_ap_detail_refresh":
                targets = [params.get("ap_uuid")]
            elif runtime_job.task_type == "ac_fit_ap_verbose_selected_refresh":
                targets = params.get("target_ap_uuids")
            elif runtime_job.task_type == "ac_fit_ap_optical_refresh" and params.get("refresh_scope") == "single":
                targets = [params.get("ap_uuid")]
            else:
                targets = []
            if isinstance(targets, list):
                ap_ids = list(dict.fromkeys(target for target in targets if isinstance(target, str) and target))
                ac_id = params.get("ac_uuid")
                if isinstance(ac_id, str) and ac_id and ap_ids:
                    initial_result["fit_ap_targets"] = {"ac_id": ac_id, "ap_ids": ap_ids}
        if (
            runtime_job.task_type == "ac_command_action_execute"
            and str(params.get("owner") or "") == "web_ac"
            and self._task_source(params.get("task_source"), default="local") == "local"
        ):
            plan_id = str(params.get("plan_id") or "").strip()
            if plan_id:
                # Keep only the bounded correlation key in the snapshot so a
                # restart/recovery can still reconcile the plan before Task
                # retention removes the terminal evidence.
                initial_result["plan_id"] = plan_id
        snapshot = TaskSnapshot(
            task_id=job_id,
            task_type=runtime_job.task_type,
            task_name=str(params.get("task_name") or params.get("name") or runtime_job.task_type),
            status=TaskState.PENDING,
            created_time=now,
            updated_time=now,
            result=initial_result,
            owner=str(params.get("owner") or "local"),
            device=self._first_text(params, "device", "device_name", "device_uuid", "device_id"),
            agent=self._first_text(params, "agent", "agent_name", "agent_id"),
            result_path=str(params.get("result_path") or ""),
            source=self._task_source(params.get("task_source"), default="local"),
            trigger_source=normalize_task_trigger_source(runtime_job.trigger_source),
            parent_task_id=str(runtime_job.parent_task_id or "").strip(),
            retry_of_task_id=str(runtime_job.retry_of_task_id or "").strip(),
            recovery_source=str(runtime_job.recovery_source or "").strip(),
            site_name=site_name,
            owner_pid=os.getpid(),
            resource_keys=resource_keys,
            text_schema_version=CURRENT_TEXT_SCHEMA_VERSION,
            producer_kind="local_worker",
            producer_version=APP_VERSION,
            producer_commit=self._producer_commit,
        )
        repository = self.repository(site_name)
        if resource_keys:
            with self._resource_guard:
                conflict = repository.save_with_resource_guard(
                    snapshot,
                    active_statuses=_ACTIVE_TASK_STATES,
                )
                if conflict is not None:
                    message = str(params.get("resource_conflict_message") or "").strip() or (
                        f"当前 AC 已有光衰更新任务正在运行：{conflict.task_name} ({conflict.task_id})"
                    )
                    raise TaskResourceConflictError(message, task=conflict, resource_keys=resource_keys)
        else:
            repository.save(snapshot)
        self._job_sites[job_id] = site_name
        self._task_authority_index.bind(
            task_id=job_id,
            site_name=site_name,
            task_type=runtime_job.task_type,
        )
        try:
            return self.runtime.prepare(runtime_job)
        except Exception as exc:
            self._record_prepare_failure(snapshot, str(exc))
            self._job_sites.pop(job_id, None)
            raise

    def create_external_task(
        self,
        *,
        task_id: str,
        task_type: str,
        task_name: str,
        source: str,
        site_name: str | None = None,
        owner: str = "controller",
        agent: str = "",
        device: str = "",
        producer_version: str = "",
        producer_commit: str = "",
        text_schema_version: int | None = None,
        trigger_source: str = "unknown",
        parent_task_id: str = "",
        retry_of_task_id: str = "",
        recovery_source: str = "",
    ) -> TaskSnapshot:
        """创建不由本地 Worker 承载、但仍进入统一任务中心的任务。"""

        self._ensure_accepting_work()
        selected_site = str(site_name or self.site_name or "demo")
        repository = self.repository(selected_site)
        if repository.get(task_id) is not None:
            raise ValueError(f"任务已存在：{task_id}")
        now = utc_now_iso()
        producer_kind = self._producer_kind(source)
        trusted_local = producer_kind in {"local_backend", "local_worker"}
        snapshot = TaskSnapshot(
            task_id=task_id,
            task_type=task_type,
            task_name=task_name,
            status=TaskState.PENDING,
            created_time=now,
            updated_time=now,
            owner=owner,
            device=device,
            agent=agent,
            source=self._task_source(source, default="external"),
            trigger_source=normalize_task_trigger_source(trigger_source),
            parent_task_id=str(parent_task_id or "").strip(),
            retry_of_task_id=str(retry_of_task_id or "").strip(),
            recovery_source=str(recovery_source or "").strip(),
            site_name=selected_site,
            owner_pid=0,
            text_schema_version=(
                int(text_schema_version)
                if text_schema_version is not None
                else CURRENT_TEXT_SCHEMA_VERSION
                if trusted_local
                else 0
            ),
            producer_kind=producer_kind,
            producer_version=str(producer_version or (APP_VERSION if trusted_local else "unknown")),
            producer_commit=str(
                producer_commit
                or (self._producer_commit if trusted_local else "unknown")
            ),
        )
        event = TaskEvent(
            event_id=uuid.uuid4().hex,
            task_id=task_id,
            type="state",
            time=now,
            source="service",
            payload={"state": TaskState.PENDING.value, "task_type": task_type},
        )
        if not repository.record(snapshot, event, allowed_from=()):
            raise ValueError(f"任务已存在：{task_id}")
        self._job_sites[task_id] = selected_site
        self._task_authority_index.bind(
            task_id=task_id,
            site_name=selected_site,
            task_type=task_type,
        )
        self.events.publish_persisted(event.to_dict())
        return snapshot

    def claim_terminal_sftp_device(self, site_name: str, task_id: str, device_uuid: str) -> bool:
        repository = self.repository(site_name)
        with self._resource_guard:
            snapshot = repository.get(task_id)
            if snapshot is None or snapshot.owner != "terminal_sftp" or snapshot.device != device_uuid:
                raise ValueError("SFTP 传输任务身份无效")
            if snapshot.status not in _ACTIVE_TASK_STATES:
                return False
            snapshot = replace(
                snapshot, owner_pid=os.getpid(),
                resource_keys=[f"device-collection:v1:{site_name.casefold()}:{device_uuid.strip().casefold()}"],
            )
            return repository.save_with_resource_guard(snapshot, active_statuses=_ACTIVE_TASK_STATES) is None

    def release_terminal_sftp_device(self, site_name: str, task_id: str) -> None:
        self.repository(site_name).clear_task_resource_keys(task_id, owner="terminal_sftp")

    def record_external_event(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        source: str = "service",
        site_name: str | None = None,
        event_id: str = "",
        event_time: str = "",
    ) -> TaskSnapshot:
        """先持久化外部任务事件，再广播同一事件；持久化失败会直接上抛。"""

        with self._progress_coalesce_lock:
            self._flush_pending_progress(task_id)
        selected_site = self._task_site(task_id, site_name)
        repository = self.repository(selected_site)
        snapshot = repository.get(task_id)
        if snapshot is None:
            raise KeyError(task_id)
        safe_payload = (
            sanitize_web_export_event(payload)
            if is_web_export_task(snapshot.task_type)
            else dict(payload or {})
        )
        selected_time = event_time or utc_now_iso()
        event = TaskEvent(
            event_id=event_id or uuid.uuid4().hex,
            task_id=task_id,
            type=str(event_type or "log"),
            time=selected_time,
            source=source,
            payload=safe_payload,
        )
        allowed_from = self._allowed_from(snapshot, event.type, event.payload)
        updated = self._apply_event(snapshot, event.type, event.payload, selected_time)
        if not repository.record(updated, event, allowed_from=allowed_from):
            current = repository.get(task_id)
            if current is None:
                raise KeyError(task_id)
            return current
        persisted_snapshot = repository.get(task_id) or updated
        self._job_sites[task_id] = selected_site
        self.events.publish_persisted(event.to_dict())
        if persisted_snapshot.status in {
            TaskState.COMPLETED,
            TaskState.FAILED,
            TaskState.CANCELLED,
        }:
            self._job_sites.pop(task_id, None)
        return persisted_snapshot

    def mark_running(self, job_id: str) -> None:
        self.runtime.mark_running(job_id)

    def feed_stdout(self, job_id: str, chunk: bytes) -> bool:
        fatal = self.runtime.feed_stdout(job_id, chunk)
        return fatal

    def feed_stderr(self, job_id: str, chunk: bytes) -> bool:
        fatal = self.runtime.feed_stderr(job_id, chunk)
        return fatal

    def request_cancel(self, job_id: str) -> int:
        return self.runtime.request_cancel(job_id)

    def cancel_task(self, job_id: str, *, site_name: str | None = None) -> bool:
        snapshot = self.get_task(job_id, site_name=site_name)
        if snapshot is None or snapshot.status in {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED}:
            return False
        if snapshot.source != "local":
            return False
        if self.runtime.is_running(job_id):
            self.runtime.request_cancel(job_id)
        else:
            cancel_path = self.paths.runtime_cache_dir / "background_jobs" / f"{job_id}.cancel"
            cancel_path.parent.mkdir(parents=True, exist_ok=True)
            cancel_path.write_text("cancelled", encoding="utf-8")
            self.events.publish(
                {
                    "type": "state",
                    "job_id": job_id,
                    "task_type": snapshot.task_type,
                    "state": TaskState.STOPPING.value,
                    "message": "已请求停止任务",
                },
                source="api",
            )
        return True

    def begin_shutdown(self) -> dict[str, int]:
        """Close task admission, cancel owned work and return a live drain snapshot."""
        with self._shutdown_lock:
            self.runtime.begin_shutdown()
        return self.active_task_snapshot()

    def active_task_snapshot(self) -> dict[str, int]:
        snapshot = self.runtime.active_snapshot()
        try:
            sites = set(self._repositories) or {self.site_name}
            snapshot["active_tasks"] = sum(
                len(repository.list(statuses=_ACTIVE_TASK_STATES, limit=2_000))
                for repository in (self.repository(site) for site in sites)
            )
        except (OSError, RuntimeError, sqlite3.DatabaseError) as exc:
            # During final persistence teardown, runtime counts remain authoritative.
            app_logger.log_warning(
                "TASK_SHUTDOWN_SNAPSHOT_UNAVAILABLE",
                f"error_type={exc.__class__.__name__}; message={exc}",
            )
            snapshot["active_tasks"] = int(snapshot.get("active_tasks", 0))
        snapshot["active_workers"] = int(snapshot.get("active_workers", 0))
        return snapshot

    def accepting_work(self) -> bool:
        return self.runtime.accept_new_tasks()

    def _ensure_accepting_work(self) -> None:
        if not self.accepting_work():
            raise RuntimeError("backend is shutting down; new tasks are rejected")

    def complete(self, job_id: str, exit_code: int) -> dict[str, object] | None:
        try:
            return self.runtime.complete(job_id, exit_code)
        finally:
            self._job_sites.pop(job_id, None)

    def finalize_artifact_result(
        self,
        task_id: str,
        *,
        site_name: str,
        owner: str,
        source: str,
        task_type: str,
        result: dict[str, object],
        message: str = "报告完整性校验完成",
    ) -> TaskSnapshot:
        """以安全标量替换导出 Worker 暂存的路径结果。"""

        snapshot = self._artifact_task(site_name, task_id, owner, source, task_type)
        if snapshot.status is not TaskState.COMPLETED:
            raise ValueError("Artifact 所属任务尚未成功完成")
        return self.record_external_event(
            task_id,
            "artifact_finalized",
            {"result": dict(result), "message": str(message or "报告完整性校验完成")},
            source="artifact_store",
            site_name=site_name,
        )

    def reject_artifact_result(
        self,
        task_id: str,
        *,
        site_name: str,
        owner: str,
        source: str,
        task_type: str,
        error_message: str,
    ) -> TaskSnapshot | None:
        """清除路径结果；已完成任务在 Artifact 最终化失败时转为失败。"""

        try:
            snapshot = self._artifact_task(site_name, task_id, owner, source, task_type)
        except (KeyError, ValueError):
            return None
        structured_error: dict[str, object] = {}
        if snapshot.status is TaskState.FAILED:
            for key in ("error_code", "error_message"):
                value = snapshot.result.get(key)
                if isinstance(value, str) and value:
                    structured_error[key] = value
        return self.record_external_event(
            task_id,
            "artifact_rejected",
            {
                "state": TaskState.FAILED.value if snapshot.status is TaskState.COMPLETED else snapshot.status.value,
                "error": str(error_message or "报告完整性校验失败"),
                "message": "报告不可用",
                "result": structured_error,
            },
            source="artifact_store",
            site_name=site_name,
        )

    def fail_start(self, job_id: str, message: str) -> dict[str, object] | None:
        try:
            return self.runtime.fail_start(job_id, message)
        finally:
            self._job_sites.pop(job_id, None)

    def abandon(self, job_id: str) -> None:
        try:
            self.runtime.abandon(job_id)
        finally:
            self._job_sites.pop(job_id, None)

    def is_running(self, job_id: str) -> bool:
        return self.runtime.is_running(job_id)

    def list_tasks(
        self,
        *,
        statuses: set[TaskState] | None = None,
        limit: int = 200,
        site_name: str | None = None,
    ) -> list[TaskSnapshot]:
        repository = self.repository(site_name)
        return [sanitize_web_export_snapshot(item) for item in repository.list(statuses=statuses, limit=limit)]

    def list_fit_ap_collection_tasks(self, site_id: str, ac_id: str, ap_id: str) -> list[dict[str, str]]:
        repository = self.repository(site_id)
        tasks = repository.list_filtered(
            owner="web_ac", site_name=site_id, limit=200,
            task_types=("ac_fit_ap_detail_refresh", "ac_fit_ap_verbose_selected_refresh", "ac_fit_ap_optical_refresh"),
        )
        matches = []
        for task in tasks:
            target = task.result.get("fit_ap_targets")
            if not isinstance(target, dict) or target.get("ac_id") != ac_id:
                continue
            ids = target.get("ap_ids")
            if isinstance(ids, list) and ap_id in ids:
                matches.append({"id": task.task_id, "name": task.task_name, "status": task.status.value})
            if len(matches) == 10:
                break
        return matches

    def get_task(self, task_id: str, *, site_name: str | None = None) -> TaskSnapshot | None:
        snapshot = self.repository(self._task_site(task_id, site_name)).get(task_id)
        return sanitize_web_export_snapshot(snapshot) if snapshot is not None else None

    def list_events(
        self,
        task_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 500,
        site_name: str | None = None,
    ) -> list[dict[str, Any]]:
        repository = self.repository(self._task_site(task_id, site_name))
        events = repository.list_events(task_id, after_sequence=after_sequence, limit=limit)
        snapshot = repository.get(task_id)
        return self._public_events(events, snapshot)

    def list_all_events(
        self,
        *,
        after_sequence: int = 0,
        limit: int = 500,
        site_name: str | None = None,
    ) -> list[dict[str, Any]]:
        repository = self.repository(site_name)
        events = repository.list_all_events(after_sequence=after_sequence, limit=limit)
        task_types: dict[str, str] = {}
        sanitized: list[dict[str, Any]] = []
        for event in events:
            task_id = str(event.get("task_id") or "")
            if task_id not in task_types:
                snapshot = repository.get(task_id)
                task_types[task_id] = snapshot.task_type if snapshot is not None else ""
            sanitized.append(self._public_event(event, task_types[task_id]))
        return sanitized

    def last_event_sequence(self, *, site_name: str | None = None) -> int:
        return self.repository(site_name).last_event_sequence()

    def acknowledge_history_tasks(
        self,
        *,
        site_name: str,
        task_ids: list[str] | None = None,
        all_alerts: bool = False,
        all_sites: bool = False,
    ) -> dict[str, object]:
        selected_site = str(site_name or self.site_name or "demo")
        sites = {selected_site}
        if all_sites:
            sites.update(self._task_authority_index.sites())
        results: list[dict[str, object]] = []
        for selected in sorted(sites):
            database = self.paths.site_tasks_db_path(selected)
            if selected != selected_site and not database.is_file():
                continue
            repository = self.repository(selected)
            result = repository.acknowledge_attention_tasks(
                task_ids=task_ids,
                acknowledge_all=all_alerts,
            )
            results.append(result)
            ids = list(result.get("task_ids") or [])
            if ids:
                self._publish_history_event(
                    "tasks.acknowledged",
                    task_ids=ids,
                    site_name=selected,
                    payload={
                        "acknowledged_at": str(result.get("acknowledged_at") or ""),
                        "summary": repository.visible_attention_summary(),
                    },
                )
        return self._merge_acknowledge_results(results)

    @staticmethod
    def _merge_acknowledge_results(
        results: list[dict[str, object]],
    ) -> dict[str, object]:
        acknowledged_ids: list[str] = []
        timestamps: list[str] = []
        for result in results:
            acknowledged_ids.extend(
                str(task_id)
                for task_id in result.get("task_ids", [])
                if str(task_id).strip()
            )
            timestamp = str(result.get("acknowledged_at") or "")
            if timestamp:
                timestamps.append(timestamp)
        return {
            "acknowledged": len(acknowledged_ids),
            "task_ids": list(dict.fromkeys(acknowledged_ids)),
            "acknowledged_at": max(timestamps) if timestamps else "",
        }

    def dismiss_history_task(
        self,
        task_id: str,
        *,
        site_name: str,
        dismissed_by: str = "local-user",
    ) -> dict[str, object]:
        repository = self.repository(site_name)
        cleanup = TaskCleanupService(
            repository,
            paths=self.paths,
            site_name=site_name,
            before_delete=lambda task_ids: self._publish_before_task_cleanup(
                site_name, task_ids
            ),
        )
        result = cleanup.dismiss_task(
            task_id,
            dismissed_by=dismissed_by,
        )
        ids = list(result.get("task_ids") or [])
        if ids:
            self._task_authority_index.remove(ids, site_name=site_name)
            self._publish_history_event(
                "tasks.dismissed",
                task_ids=ids,
                site_name=site_name,
                payload={"summary": repository.visible_attention_summary()},
            )
        return result

    def cleanup_history_tasks(
        self,
        cleanup_type: str,
        *,
        site_name: str,
        include_states: list[str] | None = None,
        exclude_states: list[str] | None = None,
        dismissed_by: str = "local-user",
        dry_run: bool = False,
        delete_artifacts: bool = False,
        all_sites: bool = False,
    ) -> dict[str, object]:
        if delete_artifacts:
            raise ValueError("任务中心清理不允许删除日志、采集文件或导出结果")
        if all_sites:
            sites = {str(site_name or self.site_name or "demo")}
            sites.update(self._task_authority_index.sites())
            results: list[dict[str, object]] = []
            for selected_site in sorted(sites):
                database = self.paths.site_tasks_db_path(selected_site)
                if selected_site != str(site_name or self.site_name or "demo") and not database.is_file():
                    continue
                results.append(
                    self.cleanup_history_tasks(
                        cleanup_type,
                        site_name=selected_site,
                        include_states=include_states,
                        exclude_states=exclude_states,
                        dismissed_by=dismissed_by,
                        dry_run=dry_run,
                        delete_artifacts=False,
                        all_sites=False,
                    )
                )
            return self._merge_cleanup_results(results, dry_run=dry_run)
        repository = self.repository(site_name)
        cleanup = TaskCleanupService(
            repository,
            paths=self.paths,
            site_name=site_name,
            before_delete=lambda task_ids: self._publish_before_task_cleanup(
                site_name, task_ids
            ),
        )
        candidate_scan = repository.cleanup_history(
            cleanup_type,
            include_states=include_states,
            exclude_states=exclude_states,
            dismissed_by=dismissed_by,
            dry_run=True,
        )
        candidate_ids = list(candidate_scan.get("task_ids") or [])
        preview = cleanup.preview_cleanup(candidate_ids)
        if dry_run:
            decisions = [
                item for item in preview.get("decisions", []) if isinstance(item, dict)
            ]
            result: dict[str, object] = {
                **preview,
                "matched": len(candidate_ids),
                "dismissed": 0,
                "skipped_active": int(candidate_scan.get("skipped_active") or 0),
                "skipped_unacknowledged": int(
                    candidate_scan.get("skipped_unacknowledged") or 0
                ),
                "artifacts_deleted": 0,
                "dismissed_by": str(dismissed_by or "local-user"),
                "task_ids": [
                    str(item["task_id"])
                    for item in decisions
                    if item.get("can_cleanup")
                ],
                "counts": dict(candidate_scan.get("counts") or {}),
            }
        else:
            deletion = cleanup.cleanup_tasks(candidate_ids)
            deleted_ids = list(deletion.get("deleted_task_ids") or [])
            result = {
                **deletion,
                "matched": len(candidate_ids),
                "dismissed": len(deleted_ids),
                "skipped_active": int(candidate_scan.get("skipped_active") or 0)
                + int(deletion.get("skipped_active") or 0),
                "skipped_unacknowledged": int(
                    candidate_scan.get("skipped_unacknowledged") or 0
                )
                + int(deletion.get("skipped_unacknowledged") or 0),
                "artifacts_deleted": 0,
                "dismissed_by": str(dismissed_by or "local-user"),
                "task_ids": deleted_ids,
                "counts": dict(candidate_scan.get("counts") or {}),
            }
            self._task_authority_index.remove(deleted_ids, site_name=site_name)
        ids = list(result.get("task_ids") or [])
        if ids:
            self._publish_history_event(
                "tasks.dismissed",
                task_ids=ids,
                site_name=site_name,
                payload={"summary": repository.visible_attention_summary()},
            )
        return result

    def preview_task_cleanup(
        self,
        task_ids: list[str],
        *,
        site_name: str | None = None,
    ) -> dict[str, object]:
        selected_site = str(site_name or self.site_name or "demo")
        repository = self.repository(selected_site)
        return TaskCleanupService(
            repository,
            paths=self.paths,
            site_name=selected_site,
        ).preview_cleanup(task_ids)

    def cleanup_tasks(
        self,
        task_ids: list[str],
        *,
        site_name: str | None = None,
    ) -> dict[str, object]:
        selected_site = str(site_name or self.site_name or "demo")
        repository = self.repository(selected_site)
        result = TaskCleanupService(
            repository,
            paths=self.paths,
            site_name=selected_site,
            before_delete=lambda task_ids: self._publish_before_task_cleanup(
                selected_site, task_ids
            ),
        ).cleanup_tasks(task_ids)
        self._task_authority_index.remove(
            list(result.get("deleted_task_ids") or []),
            site_name=selected_site,
        )
        return result

    @staticmethod
    def _merge_cleanup_results(
        results: list[dict[str, object]],
        *,
        dry_run: bool,
    ) -> dict[str, object]:
        """Merge per-site Operational GC results without a cross-DB transaction."""

        list_fields = ("task_ids", "requested_task_ids", "deleted_task_ids", "decisions", "skipped")
        sum_fields = (
            "matched",
            "dismissed",
            "skipped_active",
            "skipped_unacknowledged",
            "artifacts_deleted",
            "orphan_blobs_removed",
            "orphan_blob_bytes_removed",
            "task_payload_bytes",
            "task_events_payload_bytes",
            "task_snapshots_payload_bytes",
            "task_results_payload_bytes",
            "external_bytes_created",
            "eligible_count",
            "protected_count",
            "estimated_reclaimable_bytes",
            "estimated_reclaimable_payload_bytes",
        )
        merged: dict[str, object] = {
            field: [] for field in list_fields
        }
        for field in sum_fields:
            merged[field] = 0
        merged["estimated_reclaimable_rows"] = {}
        merged["deleted"] = {}
        merged["row_counts"] = {}
        merged["counts"] = {
            "completed": 0,
            "cancelled": 0,
            "expired": 0,
            "alerts": 0,
        }
        merged["dismissed_by"] = ""
        checks: list[str] = []
        foreign_key_checks: list[str] = []
        for result in results:
            for field in list_fields:
                values = result.get(field)
                if isinstance(values, list):
                    merged[field].extend(values)  # type: ignore[union-attr]
            for field in sum_fields:
                merged[field] = int(merged[field] or 0) + int(result.get(field) or 0)
            for field in ("estimated_reclaimable_rows", "deleted", "row_counts", "counts"):
                values = result.get(field)
                if not isinstance(values, dict):
                    continue
                target = merged[field]
                for key, value in values.items():
                    target[key] = int(target.get(key, 0)) + int(value or 0)  # type: ignore[union-attr]
            check = str(result.get("quick_check") or "not_run")
            foreign_key_check = str(result.get("foreign_key_check") or "not_run")
            if check not in {"not_run", ""}:
                checks.append(check)
            if foreign_key_check not in {"not_run", ""}:
                foreign_key_checks.append(foreign_key_check)
        merged["quick_check"] = "ok" if checks and all(item == "ok" for item in checks) else (
            "; ".join(dict.fromkeys(checks)) if checks else "not_run"
        )
        merged["foreign_key_check"] = "ok" if foreign_key_checks and all(
            item == "ok" for item in foreign_key_checks
        ) else (
            "; ".join(dict.fromkeys(foreign_key_checks))
            if foreign_key_checks
            else "not_run"
        )
        actors = {
            str(result.get("dismissed_by") or "")
            for result in results
            if str(result.get("dismissed_by") or "")
        }
        if len(actors) == 1:
            merged["dismissed_by"] = actors.pop()
        elif len(actors) > 1:
            merged["dismissed_by"] = "mixed"
        if not dry_run:
            merged["task_ids"] = list(merged["deleted_task_ids"])
        return merged

    def reconcile_orphaned_local_tasks(
        self,
        *,
        site_name: str | None = None,
        is_locally_hosted: Callable[[str], bool] | None = None,
    ) -> list[TaskSnapshot]:
        selected_site = str(site_name or self.site_name or "demo")
        changed = self.repository(selected_site).reconcile_orphaned_local_tasks(
            self._is_process_alive,
            is_locally_hosted,
        )
        self._recovered_sites.add(selected_site)
        self._publish_recovered_terminal_tasks(changed)
        return changed

    def run_due_task_event_retention(
        self,
        *,
        site_name: str | None = None,
        force: bool = False,
    ) -> dict[str, object]:
        """Run automatic short-lived event retention for one active site.

        This is a normal product maintenance hook, not the explicit Task
        Center operational GC and not the Production maintenance chain.
        """

        selected_site = str(site_name or self.site_name or "demo")
        repository = self.repository(selected_site)
        return TaskEventRetentionService(
            self.paths,
            repository,
            site_name=selected_site,
        ).run_due(force=force)

    def _publish_history_event(
        self,
        event_type: str,
        *,
        task_ids: list[str],
        site_name: str,
        payload: dict[str, object],
    ) -> None:
        now = utc_now_iso()
        self.events.publish_persisted(
            {
                "id": uuid.uuid4().hex,
                "task_id": "",
                "type": event_type,
                "event_type": event_type,
                "time": now,
                "source": "job_center",
                "payload": {
                    "task_ids": list(task_ids),
                    "site_id": site_name,
                    **payload,
                },
            }
        )

    def _publish_before_task_cleanup(
        self,
        site_name: str,
        task_ids: list[str] | tuple[str, ...] | set[str],
    ) -> list[str]:
        ids = list(
            dict.fromkeys(
                str(task_id).strip()
                for task_id in task_ids
                if str(task_id).strip()
            )
        )
        if not ids:
            return []
        repository = self.repository(site_name)
        candidates = [(task_id, repository.get(task_id)) for task_id in ids]
        with self._shutdown_lock:
            guards = tuple(self._before_cleanup_guards)
        allowed_ids = set(ids)
        for guard in guards:
            try:
                result = guard(str(site_name or self.site_name or "demo"), candidates)
            except Exception as exc:
                app_logger.log_warning(
                    "TASK_PRE_DELETE_GUARD_FAILED",
                    f"site={site_name}; error={exc.__class__.__name__}",
                )
                result = ()
            if result is not None:
                allowed_ids.intersection_update(
                    str(task_id).strip()
                    for task_id in result
                    if str(task_id).strip()
                )
        self.events.publish_persisted(
            {
                "id": uuid.uuid4().hex,
                "task_id": "",
                "type": "tasks.before_cleanup",
                "time": utc_now_iso(),
                "source": "job_center",
                "payload": {
                    "site_id": str(site_name or self.site_name or "demo"),
                    "task_ids": ids,
                },
            }
        )
        return [task_id for task_id in ids if task_id in allowed_ids]

    def _publish_recovered_terminal_tasks(
        self,
        snapshots: list[TaskSnapshot],
    ) -> None:
        for snapshot in snapshots:
            if snapshot.status not in TERMINAL_TASK_STATES:
                continue
            result = dict(snapshot.result or {})
            payload: dict[str, object] = {
                "job_id": snapshot.task_id,
                "task_id": snapshot.task_id,
                "task_type": snapshot.task_type,
                "site_id": snapshot.site_name,
                "state": snapshot.status.value,
                "result": result,
            }
            plan_id = str(result.get("plan_id") or "").strip()
            if plan_id:
                payload["plan_id"] = plan_id
            self.events.publish_persisted(
                {
                    "id": uuid.uuid4().hex,
                    "task_id": snapshot.task_id,
                    "type": "state",
                    "time": snapshot.updated_time or utc_now_iso(),
                    "source": "recovery",
                    "payload": payload,
                }
            )

    def list_site_blocking_tasks(
        self,
        site_name: str,
    ) -> tuple[list[TaskSnapshot], list[TaskSnapshot]]:
        """先核对失去本地宿主的快照，再返回仍真实活动的任务。"""

        repository = self.repository(site_name)
        reconciled = repository.reconcile_orphaned_local_tasks(
            self._is_process_alive,
            lambda task_id: self.runtime.is_running(task_id)
            or task_id in self._job_sites,
        )
        self._recovered_sites.add(str(site_name or self.site_name or "demo"))
        self._publish_recovered_terminal_tasks(reconciled)
        blocking = repository.list(statuses=set(_ACTIVE_TASK_STATES), limit=1000)
        return blocking, reconciled

    @staticmethod
    def _resource_keys(params: dict[str, Any]) -> list[str]:
        values = params.get("resource_keys")
        if values is None:
            values = params.get("resource_key")
        if values is None:
            return []
        if isinstance(values, str):
            text = values.strip()
            if not text:
                return []
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                except (TypeError, ValueError, json.JSONDecodeError):
                    parsed = [text]
                else:
                    if isinstance(parsed, list):
                        return [str(item).strip() for item in parsed if str(item or "").strip()]
                    if isinstance(parsed, str) and parsed.strip():
                        return [parsed.strip()]
                    return []
            return [text]
        if isinstance(values, (list, tuple, set)):
            return [str(item).strip() for item in values if str(item or "").strip()]
        return [str(values).strip()] if str(values).strip() else []

    @staticmethod
    def _snapshot_resource_keys(snapshot: TaskSnapshot) -> set[str]:
        return {str(value).strip() for value in snapshot.resource_keys if str(value or "").strip()}

    def _active_resource_conflict(
        self,
        repository: TaskRepository,
        site_name: str,
        resource_keys: list[str],
    ) -> TaskSnapshot | None:
        requested = {str(value).strip() for value in resource_keys if str(value or "").strip()}
        if not requested:
            return None
        for snapshot in repository.list_filtered(
            statuses=_ACTIVE_TASK_STATES,
            site_name=site_name,
            limit=1000,
        ):
            if self._snapshot_resource_keys(snapshot) & requested:
                return snapshot
        return None

    def _persist_event(self, envelope: dict[str, object]) -> bool:
        with self._progress_coalesce_lock:
            task_id = str(envelope.get("task_id") or "")
            if not task_id:
                return False
            payload = dict(envelope.get("payload") or {})
            source = str(envelope.get("source") or "service")
            corrupted = source == "worker" and _contains_replacement_character(payload)
            if str(envelope.get("type") or "") == "progress" and not corrupted:
                now = time.monotonic()
                state = self._progress_coalesce.get(task_id)
                if state is not None and now - float(state[1]) < PROGRESS_PERSIST_COALESCE_WINDOW_SECONDS:
                    state[0] = dict(envelope)
                    return True
                if state is not None and state[0] is not None:
                    self._flush_pending_progress(task_id)
                persisted = self._persist_event_now(envelope)
                if persisted:
                    self._progress_coalesce[task_id] = [None, now]
                else:
                    self._progress_coalesce.pop(task_id, None)
                return persisted
            self._flush_pending_progress(task_id)
            return self._persist_event_now(envelope)

    def _flush_pending_progress(self, task_id: str) -> None:
        state = self._progress_coalesce.pop(task_id, None)
        if state is not None and state[0] is not None:
            # Already broadcast live at arrival; persist without re-broadcast.
            self._persist_event_now(dict(state[0]))  # type: ignore[arg-type]

    def _persist_event_now(self, envelope: dict[str, object]) -> bool:
        try:
            task_id = str(envelope.get("task_id") or "")
            if not task_id:
                return False
            payload = dict(envelope.get("payload") or {})
            site_name = self._task_site(task_id)
            repository = self.repository(site_name)
            snapshot = repository.get(task_id)
            if snapshot is None:
                return False
            if is_web_export_task(snapshot.task_type):
                payload = sanitize_web_export_event(payload)
            event_type = str(envelope.get("type") or "")
            source = str(envelope.get("source") or "service")
            if source == "worker" and _contains_replacement_character(payload):
                app_logger.log_error(
                    "TASK_CURRENT_TEXT_CORRUPTED",
                    f"task_id={task_id}; event_type={event_type}; producer=worker",
                )
                now = str(envelope.get("time") or utc_now_iso())
                safe_payload = {
                    "type": "error",
                    "job_id": task_id,
                    "stage": "worker_protocol",
                    "message": "Worker 内部通信协议损坏，任务已强制终止。",
                    "error": "Worker 内部通信协议损坏，任务已强制终止。",
                    "error_code": "WORKER_PROTOCOL_CORRUPTED",
                    "result": {
                        "error_code": "WORKER_PROTOCOL_CORRUPTED",
                        "text_integrity": "current_corrupted",
                        "text_integrity_reason": "replacement_character_detected_in_current_event",
                    },
                    "cancelled": False,
                }
                safe_event = TaskEvent(
                    event_id=uuid.uuid4().hex,
                    task_id=task_id,
                    type="error",
                    time=now,
                    source="integrity_guard",
                    payload=safe_payload,
                )
                updated = self._apply_event(snapshot, "error", safe_payload, now)
                persisted = repository.record(
                    updated,
                    safe_event,
                    allowed_from={snapshot.status},
                )
                if persisted:
                    self.events.publish_persisted(safe_event.to_dict())
                return False
            updated = self._apply_event(
                snapshot,
                event_type,
                payload,
                str(envelope.get("time") or utc_now_iso()),
            )
            persisted = repository.record(
                updated,
                TaskEvent(
                    event_id=str(envelope.get("id") or uuid.uuid4().hex),
                    task_id=task_id,
                    type=str(envelope.get("type") or "log"),
                    time=str(envelope.get("time") or utc_now_iso()),
                    source=str(envelope.get("source") or "service"),
                    payload=payload,
                ),
                allowed_from=self._allowed_from(snapshot, event_type, payload),
            )
            if persisted:
                envelope["payload"] = dict(payload)
            return persisted
        except Exception as exc:
            app_logger.log_error(
                "TASK_EVENT_PERSIST_FAILED",
                f"task_id={envelope.get('task_id', '')} error={exc}",
            )
            return False

    def _apply_event(self, snapshot: TaskSnapshot, event_type: str, payload: dict[str, Any], event_time: str) -> TaskSnapshot:
        values = asdict(snapshot)
        values["updated_time"] = event_time
        values["stage"] = str(payload.get("stage") or values["stage"])
        values["message"] = str(payload.get("message") or values["message"])
        current = int(payload.get("current") or values["current"] or 0)
        total = int(payload.get("total") or values["total"] or 0)
        values["current"] = current
        values["total"] = total
        if event_type == "state":
            state_text = str(payload.get("state") or snapshot.status.value)
            values["status"] = TaskState(state_text)
            if values["status"] is TaskState.RUNNING and not values["started_time"]:
                values["started_time"] = event_time
            if values["status"] in {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED}:
                values["finished_time"] = event_time
                values["result"] = self._merge_plan_correlation(
                    dict(values.get("result") or {}), payload
                )
        elif event_type == "progress":
            if total > 0:
                progress = max(0, min(round(current * 100 / total), 100))
                details = payload.get("details")
                if (
                    progress >= 100
                    and isinstance(details, dict)
                    and bool(details.get("prevent_running_100"))
                    and snapshot.status in _ACTIVE_TASK_STATES
                ):
                    progress = 99
                values["progress"] = progress
        elif event_type == "finished":
            result = self._merge_plan_correlation(
                dict(payload.get("result") or {}), payload
            )
            values.update(
                {
                    "status": self._finished_event_state(payload),
                    "finished_time": event_time,
                    "progress": 100,
                    "result": result,
                    "result_path": self._result_path(result) or values["result_path"],
                }
            )
        elif event_type == "error":
            result = payload.get("result")
            result_mapping = self._merge_plan_correlation(
                dict(result) if isinstance(result, dict) else {}, payload
            )
            values.update(
                {
                    "status": TaskState.FAILED,
                    "finished_time": event_time,
                    "error_message": str(payload.get("error") or payload.get("message") or "任务失败"),
                    **({"result": result_mapping} if result_mapping else {}),
                }
            )
        elif event_type == "cancelled":
            result = payload.get("result")
            result_mapping = self._merge_plan_correlation(
                dict(result) if isinstance(result, dict) else {}, payload
            )
            values.update(
                {
                    "status": TaskState.CANCELLED,
                    "finished_time": event_time,
                    "error_message": str(payload.get("error") or payload.get("message") or "任务已取消"),
                    **({"result": result_mapping} if result_mapping else {}),
                }
            )
        elif event_type == "artifact_finalized":
            values.update(
                {
                    "result": dict(payload.get("result") or {}),
                    "result_path": "",
                    "message": str(payload.get("message") or "报告完整性校验完成"),
                }
            )
        elif event_type == "file_management_mesh_import":
            mesh_result = payload.get("result")
            if isinstance(mesh_result, dict):
                values["result"] = {**dict(values.get("result") or {}), **dict(mesh_result)}
            values["message"] = str(payload.get("message") or values["message"])
        elif event_type == "artifact_rejected":
            state = TaskState(str(payload.get("state") or snapshot.status.value))
            result = payload.get("result")
            values.update(
                {
                    "status": state,
                    "result": dict(result) if isinstance(result, dict) else {},
                    "result_path": "",
                    "message": str(payload.get("message") or "报告不可用"),
                    "error_message": str(payload.get("error") or "报告完整性校验失败")
                    if state is TaskState.FAILED
                    else values["error_message"],
                    "finished_time": event_time if state in {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED} else values["finished_time"],
                }
            )
        if target := snapshot.result.get("fit_ap_targets"):
            values["result"] = {**dict(values.get("result") or {}), "fit_ap_targets": target}
        self._apply_text_integrity(values, payload, event_time)
        return TaskSnapshot(**values)

    @staticmethod
    def _merge_plan_correlation(
        result: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        plan_id = str(payload.get("plan_id") or "").strip()
        if plan_id and not str(result.get("plan_id") or "").strip():
            result["plan_id"] = plan_id
        return result

    @staticmethod
    def _apply_text_integrity(
        values: dict[str, Any], payload: dict[str, Any], event_time: str
    ) -> None:
        result = payload.get("result")
        result_payload = dict(result) if isinstance(result, dict) else {}
        explicit = str(
            result_payload.get("text_integrity")
            or payload.get("text_integrity")
            or ""
        )
        if explicit in TEXT_INTEGRITY_VALUES and explicit != "ok":
            values["text_integrity"] = explicit
            values["text_integrity_reason"] = str(
                result_payload.get("text_integrity_reason")
                or payload.get("text_integrity_reason")
                or "explicit_text_integrity"
            )
            values["text_integrity_updated_at"] = event_time
            return
        if not _contains_replacement_character(payload):
            return
        producer_kind = str(values.get("producer_kind") or "legacy")
        producer_version = str(values.get("producer_version") or "unknown")
        producer_commit = str(values.get("producer_commit") or "unknown")
        schema_version = int(values.get("text_schema_version") or 0)
        if producer_kind == "legacy" or schema_version == 1:
            integrity = "historical_corrupted"
            reason = "legacy_task_before_text_schema_v2"
        elif producer_kind in {"local_worker", "local_backend"}:
            integrity = "current_corrupted"
            reason = "replacement_character_detected_in_current_event"
        elif producer_kind == "agent" and (
            producer_version != "unknown" or producer_commit != "unknown"
        ):
            integrity = "current_corrupted"
            reason = "replacement_character_detected_in_current_agent_event"
        else:
            integrity = "unknown_corrupted"
            reason = "corrupted_text_producer_version_unknown"
        values["text_integrity"] = integrity
        values["text_integrity_reason"] = reason
        values["text_integrity_updated_at"] = event_time

    @staticmethod
    def _producer_kind(source: object) -> str:
        value = str(source or "external").strip().casefold()
        if value == "agent":
            return "agent"
        if value in {"import", "imported"}:
            return "imported"
        if value == "legacy":
            return "legacy"
        return "local_backend"

    @staticmethod
    def _allowed_from(
        snapshot: TaskSnapshot,
        event_type: str,
        payload: dict[str, Any],
    ) -> frozenset[TaskState] | set[TaskState]:
        if event_type == "artifact_finalized":
            return {TaskState.COMPLETED}
        if event_type == "file_management_mesh_import":
            return {TaskState.COMPLETED}
        if event_type == "artifact_rejected":
            return {snapshot.status}
        if event_type == "state":
            target = TaskState(str(payload.get("state") or snapshot.status.value))
            if snapshot.status in TERMINAL_TASK_STATES:
                return {snapshot.status} if target is snapshot.status else set()
            if target is TaskState.PENDING:
                return {TaskState.PENDING}
            if target is TaskState.STARTING:
                return {TaskState.PENDING, TaskState.STARTING}
            if target is TaskState.RUNNING:
                return {TaskState.PENDING, TaskState.STARTING, TaskState.RUNNING}
            return _ACTIVE_TASK_STATES
        if snapshot.status in TERMINAL_TASK_STATES:
            return set()
        if event_type in {"finished", "error", "cancelled"}:
            return _ACTIVE_TASK_STATES
        return {snapshot.status}

    def _artifact_task(
        self,
        site_name: str,
        task_id: str,
        owner: str,
        source: str,
        task_type: str,
    ) -> TaskSnapshot:
        snapshot = self.repository(site_name).get(task_id)
        if snapshot is None:
            raise KeyError(task_id)
        if (
            snapshot.site_name != site_name
            or snapshot.owner != owner
            or snapshot.source != source
            or snapshot.task_type != task_type
        ):
            raise ValueError("Artifact 所属任务校验失败")
        return snapshot

    @staticmethod
    def _public_events(events: list[dict[str, Any]], snapshot: TaskSnapshot | None) -> list[dict[str, Any]]:
        task_type = snapshot.task_type if snapshot is not None else ""
        return [TaskApplicationService._public_event(event, task_type) for event in events]

    @staticmethod
    def _public_event(event: dict[str, Any], task_type: str) -> dict[str, Any]:
        return sanitize_web_export_event(event) if is_web_export_task(task_type) else dict(event)

    def _record_prepare_failure(self, snapshot: TaskSnapshot, message: str) -> None:
        now = utc_now_iso()
        failed = TaskSnapshot(
            **{
                **asdict(snapshot),
                "status": TaskState.FAILED,
                "finished_time": now,
                "updated_time": now,
                "message": "任务启动失败",
                "error_message": message,
            }
        )
        self.repository(snapshot.site_name).record(
            failed,
            TaskEvent(
                event_id=uuid.uuid4().hex,
                task_id=snapshot.task_id,
                type="error",
                time=now,
                source="service",
                payload={"message": "任务启动失败", "error": message, "cancelled": False},
            ),
            allowed_from={snapshot.status},
        )

    @staticmethod
    def _first_text(values: dict[str, Any], *keys: str) -> str:
        for key in keys:
            value = values.get(key)
            if value is None or value == "":
                continue
            if isinstance(value, dict):
                for nested_key in ("name", "device_name", "agent_name", "device_uuid", "agent_id", "id"):
                    nested_value = value.get(nested_key)
                    if nested_value is not None and nested_value != "":
                        return str(nested_value)
                continue
            return str(value)
        return ""

    @staticmethod
    def _result_path(result: dict[str, Any]) -> str:
        return next(
            (
                str(result[key])
                for key in ("result_path", "output_path", "report_path", "package_path", "path")
                if result.get(key)
            ),
            "",
        )

    @staticmethod
    def _finished_event_state(payload: dict[str, Any]) -> TaskState:
        state_text = str(payload.get("terminal_state") or "").strip().upper()
        if not state_text:
            return TaskState.COMPLETED
        try:
            state = TaskState(state_text)
        except ValueError:
            return TaskState.COMPLETED
        if state in {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED}:
            return state
        return TaskState.COMPLETED

    @staticmethod
    def _task_source(value: object, *, default: str) -> str:
        source = str(value or default).strip().casefold()
        if source not in {"local", "agent", "external", "fake"}:
            raise ValueError("任务 source 无效")
        return source

    @staticmethod
    def _is_process_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        if pid == os.getpid():
            return True
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True


def _contains_replacement_character(value: object) -> bool:
    if isinstance(value, str):
        return "\ufffd" in value
    if isinstance(value, dict):
        return any(_contains_replacement_character(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_replacement_character(item) for item in value)
    return False
