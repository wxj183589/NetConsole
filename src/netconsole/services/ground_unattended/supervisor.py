from __future__ import annotations

import json
import inspect
import logging
import os
import shutil
import sqlite3
import threading
import time
import uuid
import zipfile
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from netconsole.core.database import Database
from netconsole.core.startup_detailed_profile import startup_profile
from netconsole.core.log_policy import LOG_POLICY
from netconsole.core.paths import PathResolver
from netconsole.core.storage_io import (
    StorageDetection,
    StorageIOProfile,
    detect_storage_profile,
)
from netconsole.models.api.ground_unattended import GroundUnattendedProfileDTO
from netconsole.models.task_state import TaskState
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)
from netconsole.repositories.ground_arp_repository import GroundArpRepository
from netconsole.services.ac.mesh_link_query_service import AcMeshLinkQueryService
from netconsole.services.ac.mesh_link_refresh_service import (
    AcMeshLinkRefreshApplicationService,
)
from netconsole.services.ac.mesh_link_resident_polling_service import (
    AcMeshLinkResidentPollingApplicationService,
)
from netconsole.services.ac.ac_models import AcResourceRefreshRequest
from netconsole.services.ac.ac_service import AcService
from netconsole.services.ap_identity import ApIdentityMapService
from netconsole.services.ground_unattended.eligibility import (
    GroundUnattendedEligibilityClassifier,
    StationaryTracker,
)
from netconsole.services.ground_unattended.heartbeat_v2 import HeartbeatV2Output
from netconsole.services.ground_unattended.heartbeat_supervisor import HeartbeatSupervisor
from netconsole.services.ground_unattended.fleet_ping import (
    FleetPingTarget,
)
from netconsole.services.ground_unattended.task_scheduler import GroundTaskScheduler
from netconsole.services.ground_unattended.deep_scheduler import (
    DeepMrCollectionScheduler,
)
from netconsole.services.ground_unattended.archive_service import (
    GroundUnattendedArchiveService,
)
from netconsole.services.ground_unattended.ac_reconciliation import (
    AcSnapshotEnvelope,
    diff_full_snapshot,
    reconcile_syslog_ac,
)
from netconsole.services.online_mr.application_service import OnlineMrApplicationService
from netconsole.services.online_mr.query_service import OnlineMrQueryService
from netconsole.services.ground_unattended.schedule import (
    resolve_timezone,
    schedule_window,
)
from netconsole.services.ground_unattended.boot_config import MrSyslogConfigService
from netconsole.services.ground_unattended.arp_collection import GroundArpCollector
from netconsole.services.ground_unattended.arp_identity import GroundMrIdentityService
from netconsole.services.ground_unattended.syslog_ingress_policy import (
    INGRESS_SPOOL_ENV,
    pending_ingress_evidence,
)
from netconsole.services.ground_unattended.syslog_runtime import (
    SyslogUdpReceiver,
    recover_raw_files,
)
from netconsole.services.rail_transit.base_data_query_service import (
    RailTransitBaseDataQueryService,
)
from netconsole.services.rail_transit.train_identity import canonical_train_id_for
from netconsole.services.rail_transit.vehicle_mr_online_query_service import (
    VehicleMrOnlineQueryService,
)
from netconsole.services.system_network_application_service import (
    SystemNetworkApplicationService,
    SystemNetworkError,
)


LOGGER = logging.getLogger(__name__)
_DEEP_STOP_TIMEOUT_SECONDS = 120.0
_ONLINE_MR_STOP_BUDGET_SECONDS = 65.0
_DEEP_STOP_MARGIN_SECONDS = 30.0
_SYSLOG_STOP_TIMEOUT_SECONDS = 30.0
_TICK_FATAL_THRESHOLD = 3


@dataclass(frozen=True)
class SupervisorCommand:
    action: str
    archive: bool = False
    operation_id: str = ""


class GroundUnattendedSupervisor:
    """由 FastAPI lifespan 持有的无人值守后台状态机。"""

    def __init__(
        self,
        paths: PathResolver,
        *,
        site_id: str,
        repository: GroundUnattendedRepository,
        base_query: RailTransitBaseDataQueryService,
        mesh_query: AcMeshLinkQueryService,
        vehicle_query: VehicleMrOnlineQueryService,
        ac_refresh_service: AcMeshLinkRefreshApplicationService | None = None,
        ac_resident_service: AcMeshLinkResidentPollingApplicationService
        | None = None,
        ac_basic_service: AcService | None = None,
        online_mr_application_service: OnlineMrApplicationService | None = None,
        online_mr_query_service: OnlineMrQueryService | None = None,
        network_service: SystemNetworkApplicationService | None = None,
        now_provider: Callable[[], datetime] | None = None,
        tick_seconds: float = 1.0,
        ap_identity_query_service: ApIdentityMapService | None = None,
        task_service: Any | None = None,
        heartbeat_v2_output: HeartbeatV2Output | None = None,
    ) -> None:
        self.paths = paths
        self.site_id = site_id
        self.repository = repository
        self.base_query = base_query
        self.mesh_query = mesh_query
        self.vehicle_query = vehicle_query
        self.network_service = network_service or SystemNetworkApplicationService()
        self.ac_refresh_service = ac_refresh_service
        self.ac_resident_service = ac_resident_service
        self.ac_basic_service = ac_basic_service
        self.now_provider = now_provider or (lambda: datetime.now().astimezone())
        self.tick_seconds = max(0.05, float(tick_seconds))
        self.task_service = task_service
        self._run_session_id = ""
        self._deep_scheduler_error = ""
        self.heartbeat = HeartbeatSupervisor(
            paths, site_id=site_id, repository=repository, base_query=base_query,
            now_provider=self.now_provider, tick_seconds=self.tick_seconds,
            **({"v2_output": heartbeat_v2_output} if heartbeat_v2_output is not None else {}),
        )
        self.fleet_ping = self.heartbeat.fleet_ping
        self.task_scheduler = GroundTaskScheduler()
        self.deep_scheduler = (
            DeepMrCollectionScheduler(
                paths,
                site_id=site_id,
                repository=repository,
                application_service=online_mr_application_service,
                query_service=online_mr_query_service,
                base_query=base_query,
                fleet_ping=self.fleet_ping,
            )
            if online_mr_application_service is not None
            and online_mr_query_service is not None
            else None
        )
        self.archive_service = GroundUnattendedArchiveService(
            paths,
            site_id=site_id,
            repository=repository,
        )
        self.inventory_sync = self.heartbeat.inventory_sync
        if self.deep_scheduler is not None:
            self.deep_scheduler.inventory_sync = self.inventory_sync
        self.ap_identity_query_service = (
            ap_identity_query_service
            or ApIdentityMapService(Database(paths.site_db_path(site_id)))
        )
        try:
            with startup_profile().stage("ground.ap_identity_index"):
                self.ap_identity_query_service.ensure_index("ground_unattended_startup")
        except (sqlite3.Error, OSError, RuntimeError) as exc:
            LOGGER.warning("Ground AP Identity 索引暂不可用，按未解析状态继续启动: %s", exc)
        self.classifier = GroundUnattendedEligibilityClassifier(
            self.ap_identity_query_service
        )
        self.syslog_receiver = SyslogUdpReceiver(
            repository=repository,
            site_id=site_id,
            ap_identity_query_service=self.ap_identity_query_service,
        )
        self.config_service = MrSyslogConfigService(
            paths,
            site_id=site_id,
            repository=repository,
        )
        self.arp_repository = GroundArpRepository(
            paths.ground_unattended_db_path(site_id), site_id=site_id
        )
        self.arp_identity_service = GroundMrIdentityService(self.arp_repository)
        self.arp_collector = GroundArpCollector(
            paths,
            site_id=site_id,
            repository=self.arp_repository,
            identity_service=self.arp_identity_service,
            mr_provider=self._current_mrs,
        )
        self._config_executor = ThreadPoolExecutor(
            max_workers=2,
            thread_name_prefix="ground-syslog-config",
        )
        self._config_futures: dict[str, Future] = {}
        self._config_future_meta: dict[str, dict[str, str]] = {}
        self._ac_basic_executor = ThreadPoolExecutor(
            max_workers=4,
            thread_name_prefix="ground-ac-basic",
        )
        self._ac_basic_futures: dict[str, Future] = {}
        self._ac_basic_next_poll_monotonic: dict[str, float] = {}
        self._arp_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ground-arp")
        self._arp_future: Future | None = None
        self._arp_next_poll_monotonic = 0.0
        # Startup ARP is scoped to a persisted run session, not to the
        # Supervisor process.  Backend initialization must not consume it.
        self._arp_startup_session_id = ""
        self._arp_last_error = ""
        self._manual_config_checks: dict[str, tuple[bool, bool, str]] = {}
        self._manual_config_task_ids: dict[str, str] = {}
        self._manual_syslog_exits: set[str] = set()
        self._manual_syslog_exit_task_ids: dict[str, str] = {}
        # Manual Syslog operations are retained per submission.  The legacy
        # maps above remain as a compatibility bridge for older callers/tests.
        self._manual_syslog_queue: list[dict[str, Any]] = []
        self._syslog_task_progress: dict[str, dict[str, Any]] = {}
        self._syslog_task_devices: dict[str, set[str]] = {}
        self._syslog_batch_recovery_pending = False
        self._next_syslog_batch_recovery_monotonic = 0.0
        self._cancelled_syslog_tasks: set[str] = set()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._commands: list[SupervisorCommand] = []
        self._active_profile: GroundUnattendedProfileDTO | None = None
        self._last_ac_poll_monotonic = 0.0
        self._last_disk_check_monotonic = 0.0
        self._next_archive_retry_monotonic = 0.0
        self._operation_recovery_pending = False
        self._next_operation_recovery_monotonic = 0.0
        self._manual_start = False
        self._last_valid_ping_targets: dict[str, tuple[FleetPingTarget, datetime]] = {}
        self._archive_delete_requests: list[str] = []
        self._last_profile_network_error = ""
        self._last_processed_snapshot_id_by_controller: dict[str, int] = {}
        self._tick_error_fingerprint = ""
        self._tick_error_started_at = 0.0
        self._tick_error_last_at = 0.0
        self._tick_error_summary_at = 0.0
        self._tick_error_count = 0
        self._tick_consecutive_failure_count = 0
        self._startup_recovery_pending = False
        self._syslog_recovery_pending = False
        self._syslog_auto_start_state: bool | None = None
        self._mesh_link_auto_collection_state: bool | None = None
        self._storage_detection = StorageDetection(
            data_root=str(self.paths.data_root), volume=""
        )
        self._storage_io_profile = StorageIOProfile.conservative()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name=f"ground-unattended-{self.site_id}",
                daemon=True,
            )
            self._thread.start()

    def close(
        self, timeout_seconds: float = 30.0, *, shutdown_reason: str = "application_exit",
        record_run_checkpoint: bool = True,
    ) -> None:
        started_at = self._now().isoformat(timespec="milliseconds")
        started = time.monotonic()
        self._stop_event.set()
        self._wake_event.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=max(0.1, float(timeout_seconds)))
            if thread.is_alive():
                raise RuntimeError("Ground supervisor did not stop before its shutdown deadline")
        self._thread = None
        before = self.syslog_receiver.health_snapshot()
        cleanup_errors: list[Exception] = []
        cleanup = [
            ("config executor", lambda: self._config_executor.shutdown(wait=True, cancel_futures=True)),
            ("AC executor", lambda: self._ac_basic_executor.shutdown(wait=True, cancel_futures=True)),
            ("ARP executor", lambda: self._arp_executor.shutdown(wait=True, cancel_futures=True)),
        ]
        if self.deep_scheduler is not None:
            cleanup.insert(0, ("deep scheduler", self.deep_scheduler.close))
        try:
            drain = self.syslog_receiver.stop(
                timeout_seconds=max(0.1, float(timeout_seconds) - (time.monotonic() - started))
            )
        finally:
            # A failing Syslog owner must not strand the independent scheduler
            # and executor resources after the supervisor thread has stopped.
            for resource_name, close_resource in cleanup:
                try:
                    close_resource()
                except Exception as exc:
                    cleanup_errors.append(exc)
                    LOGGER.exception(
                        "关闭 Ground %s 时出错：site=%s", resource_name, self.site_id
                    )
        if cleanup_errors:
            raise RuntimeError("Ground scheduler resources did not close cleanly") from cleanup_errors[0]

        dropped_before = int(before.get("dropped", 0))
        dropped_during_drain = max(0, int(drain.get("dropped_count", 0)) - dropped_before)
        success = bool(drain["success"]) and dropped_during_drain == 0
        # An assembled but unstarted owner has no process checkpoint to claim.
        if record_run_checkpoint:
            self._shutdown_active_run(
                shutdown_reason=shutdown_reason,
                success=success,
                started_at=started_at,
                raw_drain={**drain, "dropped_during_drain": dropped_during_drain},
                raw_queue_before=int(before.get("raw_writer_queue_length", 0)),
                parser_queue_before=int(before.get("parser_queue_size", 0)),
                elapsed_ms=round((time.monotonic() - started) * 1000, 3),
            )
        if not success:
            raise RuntimeError("Ground Syslog did not finish draining")

    def request(
        self,
        action: str,
        *,
        archive: bool = False,
        operation_id: str = "",
    ) -> None:
        if action not in {"start", "pause", "resume", "stop"}:
            raise ValueError("unsupported ground unattended action")
        command = SupervisorCommand(action, archive, operation_id)

        def enqueue() -> None:
            with self._lock:
                self._commands.append(command)

        self.task_scheduler.submit(
            "GROUND_ORCHESTRATION",
            enqueue,
            dedupe_key=(f"{action}:{operation_id}" if operation_id else ""),
            owner=f"ground:{self.site_id}",
        )
        self._wake_event.set()

    def profile_updated(self) -> None:
        self._wake_event.set()

    def request_arp_refresh(self, *, reason: str = "manual") -> bool:
        """Queue one ARP collection; a running collection is never overlapped."""

        profile = self.repository.get_profile()
        source_uuid = str(profile.arp_collection_device_uuid or "").strip()
        if not source_uuid:
            return False
        with self._lock:
            if self._arp_future is not None and not self._arp_future.done():
                return False

            def dispatch() -> None:
                self._arp_future = self._arp_executor.submit(
                    self._refresh_arp, source_uuid, list(profile.arp_management_vlans), reason
                )

            try:
                self.task_scheduler.submit(
                    "ARP_REFRESH",
                    dispatch,
                    dedupe_key=f"{self.site_id}:{source_uuid}",
                    owner=f"ground:{self.site_id}",
                )
                self.task_scheduler.run_once("ARP_REFRESH")
            except RuntimeError as exc:
                if str(exc) == "ARP_REFRESH_QUEUE_FULL":
                    return False
                raise
            if self._arp_future is None:
                return False
        self._wake_event.set()
        return True

    def arp_status(self) -> dict[str, Any]:
        latest = self.arp_repository.list_collections(limit=1)
        observations = self.arp_repository.list_observations()
        identities = self.arp_repository.find_identity_relations(confirmed_only=True)
        conflicts = self.arp_repository.list_conflicts()
        future = self._arp_future
        state = "RUNNING" if future is not None and not future.done() else "IDLE"
        if self._arp_last_error:
            state = "FAILED"
        return {
            "state": state,
            "last_collection": latest[0] if latest else None,
            "latest_observations": observations,
            "identities": identities,
            "conflicts": conflicts,
            "message": self._arp_last_error,
        }

    def _current_mrs(self) -> list[object]:
        try:
            return self.inventory_sync.current_mrs()
        except Exception as exc:
            LOGGER.warning("Ground ARP MR 清单读取失败: site=%s error=%s", self.site_id, exc)
            return []

    def _refresh_arp(self, source_uuid: str, vlans: list[int], reason: str) -> dict[str, object]:
        try:
            result = self.arp_collector.collect(source_device_uuid=source_uuid, vlans=vlans)
            self._arp_last_error = str(result.get("error_message") or "")
            return result
        except Exception as exc:
            self._arp_last_error = f"{exc.__class__.__name__}: {exc}"
            LOGGER.warning("Ground ARP 采集失败: site=%s reason=%s error=%s", self.site_id, reason, exc)
            return {"status": "FAILED", "error_message": self._arp_last_error}

    def request_archive_delete(self, archive_id: str) -> None:
        with self._lock:
            self._archive_delete_requests.append(str(archive_id))
        self._wake_event.set()

    def request_config_check(
        self,
        device_uuid: str = "",
        *,
        repair_enabled: bool = False,
        allow_target_port_change: bool = False,
        syslog_transport: str = "UDP",
        task_id: str = "",
    ) -> None:
        with self._lock:
            key = str(device_uuid or "*")
            options = (
                bool(allow_target_port_change),
                bool(repair_enabled),
                "TCP" if str(syslog_transport).upper() == "TCP" else "UDP",
            )
            self._manual_config_checks[key] = options
            if task_id:
                self._manual_config_task_ids[key] = str(task_id)
            self._manual_syslog_queue.append({
                "op": "JOIN",
                "device_uuid": key,
                "task_id": str(task_id or ""),
                "allow_target_port_change": options[0],
                "repair_enabled": options[1],
                "syslog_transport": options[2],
            })
        self._wake_event.set()

    def request_syslog_exit(self, device_uuid: str = "", *, task_id: str = "") -> None:
        with self._lock:
            if device_uuid:
                self._manual_syslog_exits.add(str(device_uuid))
            else:
                self._manual_syslog_exits.add("*")
            if task_id:
                self._manual_syslog_exit_task_ids[str(device_uuid or "*")] = str(task_id)
            self._manual_syslog_queue.append({
                "op": "EXIT",
                "device_uuid": str(device_uuid or "*"),
                "task_id": str(task_id or ""),
            })
        self._wake_event.set()

    def request_ac_basic_control(self, device_uuid: str, *, enabled: bool) -> None:
        """Idempotently start/stop one AC basic collector.

        The control is persisted before the scheduler is woken.  A failed AC
        therefore cannot stop or hide another AC's collector.
        """

        key = str(device_uuid or "").strip()
        if not key:
            raise ValueError("AC device_uuid is required")
        future = None
        with self._lock:
            if not enabled:
                future = self._ac_basic_futures.pop(key, None)
                self._ac_basic_next_poll_monotonic.pop(key, None)
        if future is not None:
            future.cancel()
        self.repository.save_ac_basic_control(
            key,
            enabled=enabled,
            state="QUEUED" if enabled else "STOPPED",
            last_error="" if enabled else None,
        )
        self._wake_event.set()

    def list_ac_basic_controls(self) -> list[dict[str, Any]]:
        from netconsole.repositories.device_repository import DeviceRepository

        devices = DeviceRepository(Database(self.paths.site_db_path(self.site_id))).list(
            device_type="AC"
        )
        controls = {
            str(row.get("device_uuid") or ""): row
            for row in self.repository.list_ac_basic_controls()
        }
        result: list[dict[str, Any]] = []
        for device in devices:
            key = str(device.device_uuid or "")
            if not key:
                continue
            row = controls.get(key) or {
                "device_uuid": key,
                "enabled": True,
                "state": "STOPPED",
                "last_success_at": "",
                "last_failure_at": "",
                "last_error": "",
                "poll_count": 0,
                "success_count": 0,
                "failure_count": 0,
                "updated_at": "",
            }
            result.append({
                **row,
                "device_uuid": key,
                "device_name": str(device.name or ""),
            })
        return result

    def cancel_syslog_task(self, task_id: str) -> bool:
        task_id = str(task_id or "").strip()
        finish_now = False
        with self._lock:
            progress = self._syslog_task_progress.get(task_id)
            if progress is None:
                return False
            self._cancelled_syslog_tasks.add(task_id)
            removed = [
                item for item in getattr(self, "_manual_syslog_queue", [])
                if str(item.get("task_id") or "") == task_id
            ]
            self._manual_syslog_queue = [
                item for item in getattr(self, "_manual_syslog_queue", [])
                if str(item.get("task_id") or "") != task_id
            ]
            for key, queued_task_id in tuple(self._manual_config_task_ids.items()):
                if queued_task_id == task_id:
                    self._manual_config_task_ids.pop(key, None)
                    self._manual_config_checks.pop(key, None)
            for key, queued_task_id in tuple(self._manual_syslog_exit_task_ids.items()):
                if queued_task_id == task_id:
                    self._manual_syslog_exit_task_ids.pop(key, None)
                    if key == "*":
                        self._manual_syslog_exits.discard("*")
                    else:
                        self._manual_syslog_exits.discard(key)
            in_flight = 0
            for device_uuid, meta in tuple(self._config_future_meta.items()):
                if meta.get("task_id") != task_id:
                    continue
                future = self._config_futures.get(device_uuid)
                if future is not None:
                    in_flight += 1
                    future.cancel()
            progress["total"] = progress["current"] + in_flight + len(removed)
            for item in removed:
                self._append_syslog_task_result(
                    task_id, progress, str(item.get("device_uuid") or ""), "CANCELLED", ""
                )
            finish_now = progress["current"] >= progress["total"]
        if finish_now:
            self._finish_syslog_task(task_id, cancelled=True)
            with self._lock:
                self._syslog_task_progress.pop(task_id, None)
                getattr(self, "_syslog_task_devices", {}).pop(task_id, None)
                self._cancelled_syslog_tasks.discard(task_id)
        self._wake_event.set()
        return True

    def register_syslog_task(self, task_id: str, total: int) -> None:
        self.register_syslog_task_for_devices(task_id, total, ())

    def register_syslog_task_for_devices(
        self, task_id: str, total: int, device_uuids: tuple[str, ...] | list[str]
    ) -> None:
        with self._lock:
            self._syslog_task_progress[str(task_id)] = {
                "current": 0,
                "total": max(0, int(total)),
                "success": 0,
                "failed": 0,
                "results": [],
            }
            self._syslog_task_devices[str(task_id)] = {
                str(value) for value in device_uuids if str(value).strip()
            }

    def _append_syslog_task_result(
        self,
        task_id: str,
        progress: dict[str, Any],
        device_uuid: str,
        status: str,
        audit_id: str,
    ) -> None:
        progress["current"] += 1
        if status in {"CONFIGURED", "ALREADY_CONFIGURED"}:
            progress["success"] += 1
        elif status not in {"CANCELLED"}:
            progress["failed"] += 1
        progress["results"].append({
            "device_uuid": device_uuid,
            "status": status,
            "audit_id": audit_id,
        })

    def _finish_syslog_task(self, task_id: str, *, cancelled: bool = False) -> None:
        progress = self._syslog_task_progress.get(task_id)
        if progress is None:
            return
        result_payload: dict[str, Any] = {
            "success_count": progress["success"],
            "failed_count": progress["failed"],
            "business_status": "CANCELLED" if cancelled else (
                "FAILED" if progress["failed"] and not progress["success"]
                else "PARTIAL_SUCCESS" if progress["failed"] else "SUCCESS"
            ),
        }
        if progress["results"]:
            result_payload["devices"] = list(progress["results"])
        self._record_syslog_task_event(task_id, "finished", {
            "terminal_state": "CANCELLED" if cancelled else (
                "FAILED" if progress["failed"] and not progress["success"] else "COMPLETED"
            ),
            "message": "Syslog 批次任务已取消" if cancelled else (
                "Syslog 批次任务失败" if progress["failed"] and not progress["success"]
                else "Syslog 批次任务完成"
            ),
            "result": result_payload,
        })

    def busy_syslog_devices(self, device_uuids: list[str] | tuple[str, ...]) -> set[str]:
        requested = {str(value) for value in device_uuids if str(value).strip()}
        with self._lock:
            busy = (
                set().union(*self._syslog_task_devices.values())
                if self._syslog_task_devices
                else set()
            )
        return requested & busy

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _run(self) -> None:
        try:
            self._recover_on_start()
        except Exception as exc:
            self._startup_recovery_pending = True
            run = self.repository.get_active_run()
            try:
                self.repository.add_event(
                    run_id=str((run or {}).get("run_id") or ""),
                    event_type="supervisor_recovery_failed",
                    severity="error",
                    title="无人值守启动恢复失败",
                    message=f"{exc.__class__.__name__}: {exc}",
                )
            except Exception:
                LOGGER.exception("记录地面无人值守启动恢复失败事件时出错：site=%s", self.site_id)
            LOGGER.exception("地面无人值守启动恢复失败：site=%s", self.site_id)
        fatal_tick_error: Exception | None = None
        while not self._stop_event.is_set():
            if fatal_tick_error is not None:
                try:
                    self._persist_fatal_tick_failure(fatal_tick_error)
                except Exception:
                    LOGGER.exception(
                        "持久化无人值守调度失败收口状态时出错：site=%s",
                        self.site_id,
                    )
                    self._wake_event.wait(self.tick_seconds)
                    self._wake_event.clear()
                    continue
                fatal_tick_error = None
            try:
                self._tick()
                self._record_tick_recovery()
            except Exception as exc:
                if self._record_tick_failure(exc):
                    fatal_tick_error = exc
            self._wake_event.wait(self.tick_seconds)
            self._wake_event.clear()

    def _persist_fatal_tick_failure(self, exc: Exception) -> None:
        run = self.repository.get_active_run()
        if run:
            operation = self._ensure_stop_operation(
                run,
                archive=False,
                stop_trigger="FATAL_ERROR",
                stop_reason=(
                    "Supervisor 调度周期失败："
                    f"{exc.__class__.__name__}"
                ),
                requested_by="supervisor",
                previous_state=str(run.get("state") or ""),
                next_state="ERROR",
                run_state="ERROR",
                requested_action="fatal_error",
            )
            if self._operation_is_user_stop(operation):
                self.repository.update_run(
                    str(run["run_id"]),
                    state="STOPPING",
                    error_code="GROUND_UNATTENDED_TICK_FAILED",
                    error_message=str(exc),
                )
            else:
                self.repository.update_run(
                    str(run["run_id"]),
                    error_code="GROUND_UNATTENDED_TICK_FAILED",
                    error_message=str(exc),
                )
        self.repository.add_event(
            run_id=str((run or {}).get("run_id") or ""),
            event_type="supervisor_error",
            severity="error",
            title="无人值守调度周期失败",
            message=f"{exc.__class__.__name__}: {exc}",
        )

    def _record_tick_failure(self, exc: Exception) -> bool:
        now = time.monotonic()
        self._tick_consecutive_failure_count += 1
        became_fatal = (
            self._tick_consecutive_failure_count == _TICK_FATAL_THRESHOLD
        )
        fingerprint = f"{exc.__class__.__name__}:{_normalize_error(str(exc))}"
        same_incident = (
            fingerprint == self._tick_error_fingerprint
            and now - self._tick_error_last_at
            <= LOG_POLICY.duplicate_suppression.window_seconds
        )
        self._tick_error_last_at = now
        if not same_incident:
            self._tick_error_fingerprint = fingerprint
            self._tick_error_started_at = now
            self._tick_error_summary_at = now
            self._tick_error_count = 0
            LOGGER.exception("地面无人值守调度周期失败：site=%s", self.site_id)
            return became_fatal
        self._tick_error_count += 1
        if became_fatal:
            LOGGER.error(
                "地面无人值守调度周期连续失败，进入安全收口：site=%s count=%s",
                self.site_id,
                _TICK_FATAL_THRESHOLD,
            )
        if now - self._tick_error_summary_at < LOG_POLICY.duplicate_suppression.summary_interval_seconds:
            return became_fatal
        window_seconds = int(max(0.0, now - self._tick_error_summary_at))
        self._tick_error_summary_at = now
        repeated = self._tick_error_count
        self._tick_error_count = 0
        LOGGER.warning(
            "地面无人值守调度周期失败重复：site=%s repeated=%s window_seconds=%s error=%s",
            self.site_id,
            repeated,
            window_seconds,
            exc.__class__.__name__,
        )
        return became_fatal

    def _record_tick_recovery(self) -> None:
        if not self._tick_error_fingerprint:
            return
        downtime = max(0.0, time.monotonic() - self._tick_error_started_at)
        LOGGER.info(
            "地面无人值守调度周期已恢复：site=%s downtime_seconds=%.1f",
            self.site_id,
            downtime,
        )
        self._tick_error_fingerprint = ""
        self._tick_error_started_at = 0.0
        self._tick_error_last_at = 0.0
        self._tick_error_summary_at = 0.0
        self._tick_error_count = 0
        self._tick_consecutive_failure_count = 0

    def _retry_pending_archives(self, *, exclude_run_id: str = "") -> None:
        for archive in self.repository.list_archives():
            if archive.get("archive_status") not in {"BUILDING", "FAILED"}:
                continue
            run_id = str(archive.get("run_id") or "")
            if run_id == exclude_run_id:
                continue
            candidate = self.repository.get_run(run_id)
            if not candidate:
                continue
            # A daily active directory can contain more than one stopped run
            # after a same-day restart.  Retrying an older failed catalog while
            # a newer run exists can publish a partial archive or reassign raw
            # ownership across the day's runs.  Wait until the newer run has
            # reached its own terminal boundary.
            list_runs = getattr(self.repository, "list_runs", None)
            if callable(list_runs):
                newer_same_day = any(
                    str(row.get("run_id") or "") != run_id
                    and str(row.get("run_date") or "")
                    == str(candidate.get("run_date") or "")
                    and str(row.get("updated_at") or "")
                    > str(candidate.get("updated_at") or "")
                    and str(row.get("state") or "").upper()
                    not in {"COMPLETED", "PARTIAL", "FAILED"}
                    for row in list_runs(limit=500)
                )
                if newer_same_day:
                    continue
            active_dir = self.paths.ground_unattended_active_dir(
                self.site_id, str(candidate["run_date"])
            )
            if not active_dir.is_dir():
                continue
            try:
                result = self.archive_service.archive_run(
                    run_id, self.repository.get_profile()
                )
            except Exception:
                LOGGER.exception(
                    "地面无人值守归档重试失败：site=%s run=%s", self.site_id, run_id
                )
                continue
            if result.success:
                operation = self.repository.latest_operation(run_id=run_id)
                archive_row = self.repository.get_archive(result.archive_id) or {}
                result_summary = dict(
                    (operation or {}).get("result_summary") or {}
                )
                result_summary.update(
                    {
                        "archive_id": result.archive_id,
                        "archive_status": str(
                            archive_row.get("archive_status") or "READY"
                        ),
                        "archive_relative_path": str(
                            archive_row.get("relative_path") or ""
                        ),
                        "archive_size_bytes": int(
                            archive_row.get("archive_size_bytes") or 0
                        ),
                        "archive_sha256": str(archive_row.get("sha256") or ""),
                        "active_cleanup_pending": bool(
                            result.active_cleanup_pending
                        ),
                    }
                )
                now = self._now().isoformat(timespec="milliseconds")
                self.repository.update_run(
                    run_id,
                    state="COMPLETED",
                    error_code="",
                    error_message="",
                    summary_json=result_summary,
                )
                if (
                    operation
                    and str(operation.get("operation_type") or "").upper()
                    == "STOP_AND_ARCHIVE"
                    and str(operation.get("operation_state") or "").upper()
                    == "FAILED"
                ):
                    self.repository.update_operation(
                        str(operation["operation_id"]),
                        operation_state="COMPLETED",
                        operation_stage="COMPLETED",
                        progress_percent=100,
                        message="归档重试完成",
                        completed_at=now,
                        failure_code="",
                        failure_reason="",
                        result_summary=result_summary,
                    )
                self.repository.add_event(
                    run_id=run_id,
                    event_type="archive_retry_succeeded",
                    severity="info",
                    title="无人值守归档重试成功",
                    message=result.message,
                )

    def _retry_pending_archives_if_due(self) -> None:
        now = time.monotonic()
        if now < self._next_archive_retry_monotonic:
            return
        self._next_archive_retry_monotonic = now + max(30.0, self.tick_seconds)
        self._retry_pending_archives()

    def _recover_on_start(self) -> None:
        self._recover_syslog_batch_tasks()
        run = self.repository.get_active_run()
        if run is None:
            self._retry_pending_archives()
            self._reconcile_incomplete_operations_without_active_run()
            return
        profile = self.repository.get_profile()
        now = self._now()
        state = str(run.get("state") or "")
        active_operation = self.repository.latest_operation(
            run_id=str(run["run_id"]), active_only=True
        )
        latest_operation = self.repository.latest_operation(run_id=str(run["run_id"]))
        if (
            state == "ERROR"
            and active_operation is None
            and latest_operation is not None
            and str(latest_operation.get("operation_state") or "").upper() == "FAILED"
        ):
            archive_retry = (
                str(latest_operation.get("operation_type") or "").upper()
                == "STOP_AND_ARCHIVE"
            )
            active_operation = self._ensure_stop_operation(
                run,
                archive=archive_retry,
                stop_trigger="RECOVERY",
                stop_reason="升级恢复旧版本失败的停止流程并继续安全收口",
                requested_by="supervisor_recovery",
                previous_state="ERROR",
                next_state="FINALIZING",
                run_state="STOPPING",
                requested_action=(
                    "stop_and_archive" if archive_retry else "recovery_finalize"
                ),
            )
            run = self.repository.get_run(str(run["run_id"])) or run
            state = "STOPPING"
            self.repository.add_event(
                run_id=str(run["run_id"]),
                event_type="failed_stop_recovery_started",
                severity="warning",
                title="已重新接管旧版本失败的停止流程",
                details={
                    "previous_operation_id": str(
                        latest_operation.get("operation_id") or ""
                    ),
                    "recovery_operation_id": str(
                        active_operation.get("operation_id") or ""
                    ),
                },
            )
        if active_operation is not None and self._operation_is_user_stop(
            active_operation
        ):
            requested_action = (
                "stop_and_archive"
                if str(active_operation.get("operation_type") or "").upper()
                == "STOP_AND_ARCHIVE"
                else "stop"
            )
            self.repository.update_run(
                str(run["run_id"]),
                state="STOPPING",
                requested_action=requested_action,
            )
            run = self.repository.get_run(str(run["run_id"])) or run
            state = "STOPPING"
        elif active_operation is not None and state not in {
            "STOPPING",
            "FINALIZING",
            "ARCHIVING",
            "ERROR",
        }:
            requested_action = (
                "stop_and_archive"
                if str(active_operation.get("operation_type") or "").upper()
                == "STOP_AND_ARCHIVE"
                else "recovery_finalize"
            )
            self.repository.update_run(
                str(run["run_id"]),
                state="STOPPING",
                requested_action=requested_action,
            )
            run = self.repository.get_run(str(run["run_id"])) or run
            state = "STOPPING"
        if (
            state in {"STOPPING", "FINALIZING", "ARCHIVING", "ERROR"}
            and str(run.get("requested_action") or "") == "application_shutdown"
            and active_operation is None
            and profile.enabled
            and self._run_schedule_is_active(run, now)
        ):
            self.repository.update_run(
                str(run["run_id"]),
                state="RUNNING",
                requested_action="recovered_after_shutdown",
                error_code="",
                error_message="",
            )
            run = self.repository.get_run(str(run["run_id"])) or run
            state = "RUNNING"
        elif (
            active_operation is not None
            and state in {"STOPPING", "FINALIZING", "ARCHIVING", "ERROR"}
            and str(run.get("requested_action") or "") == "application_shutdown"
        ):
            self.repository.update_operation(
                str(active_operation["operation_id"]),
                stop_trigger="BACKEND_SHUTDOWN",
                stop_reason="旧版本 Backend 退出已触发收口，继续完成而不伪装为正常停止",
                requested_by="backend",
                previous_state=str(run.get("state") or ""),
                next_state="FINALIZING",
                triggered_at=str(
                    active_operation.get("triggered_at")
                    or active_operation.get("started_at")
                    or now.isoformat(timespec="milliseconds")
                ),
            )
        if state in {
            "STOPPING",
            "FINALIZING",
            "ARCHIVING",
            "ERROR",
        }:
            self._active_profile = profile
            if self.deep_scheduler is not None:
                self.deep_scheduler.recover(str(run["run_id"]))
            operation = self.repository.latest_operation(
                run_id=str(run["run_id"]), active_only=True
            )
            if operation is not None:
                self.repository.add_event(
                    run_id=str(run["run_id"]),
                    event_type="operation_recovered",
                    title="已恢复停止或归档操作",
                    details={
                        "operation_id": str(operation["operation_id"]),
                        "operation_stage": str(
                            operation.get("operation_stage") or ""
                        ),
                    },
                )
            return

        window = schedule_window(
            now,
            profile.schedule_start_time,
            profile.schedule_end_time,
            profile.timezone,
        )
        missing_frozen_window = not str(
            run.get("scheduled_end_at") or ""
        ).strip()
        legacy_window_active = bool(
            missing_frozen_window
            and window.active
            and run["run_date"] == window.run_date
        )
        run_window_active = self._run_schedule_is_active(run, now) or legacy_window_active
        if profile.enabled and run_window_active:
            if legacy_window_active:
                scheduled_start = window.current_start or now
                scheduled_end = window.current_end or window.next_end
                self.repository.update_run(
                    str(run["run_id"]),
                    scheduled_start_at=scheduled_start.isoformat(timespec="seconds"),
                    scheduled_end_at=scheduled_end.isoformat(timespec="seconds"),
                )
                run = self.repository.get_run(str(run["run_id"])) or run
            error = self._network_profile_error(profile)
            if error is not None:
                self.repository.update_run(
                    str(run["run_id"]),
                    state="ERROR",
                    requested_action="profile_invalid",
                    error_code=error.code,
                    error_message=error.message,
                )
                self.repository.add_event(
                    run_id=str(run["run_id"]),
                    event_type="run_recovery_rejected",
                    severity="error",
                    title="重启恢复被网络配置阻止",
                    message=error.message,
                )
                return
            self._active_profile = profile
            session = self.repository.latest_open_run_session(str(run["run_id"]))
            if session is None:
                self._run_session_id = f"session_recovered_{uuid.uuid4().hex}"
                self.repository.create_run_session(
                    session_id=self._run_session_id,
                    run_id=str(run["run_id"]),
                    run_date=str(run["run_date"]),
                    started_at=now.isoformat(timespec="milliseconds"),
                )
            else:
                self._run_session_id = str(session.get("session_id") or "")
            self._restore_processed_snapshot_ids(run)
            self.inventory_sync.synchronize()
            recovered_ping_targets = self._restore_fleet_ping_targets(
                run, profile, now
            )
            self._start_syslog(run, profile)
            self._ensure_ac_resident_pollers(run, profile)
            latest_wmesh_events = self.repository.list_wmesh_events(
                run_id=str(run["run_id"]), limit=1
            )
            latest_wmesh = (
                latest_wmesh_events[0] if latest_wmesh_events else {}
            )
            latest_wmesh_at = self._parse_datetime(
                str(latest_wmesh.get("receive_time") or "")
            )
            main_link_fresh = bool(
                latest_wmesh_at is not None
                and max(
                    0.0,
                    (now - latest_wmesh_at.astimezone(now.tzinfo)).total_seconds(),
                )
                <= profile.ac_stale_grace_seconds
            )
            main_link_state = (
                self._main_link_recovery_state(latest_wmesh)
                if main_link_fresh
                else "STALE"
                if latest_wmesh
                else "NO_PERSISTED_EVENT"
            )
            ap_identity_revision = max(
                (
                    int(
                        dict(row.get("ap_identity_diagnostics") or {}).get(
                            "identity_revision"
                        )
                        or 0
                    )
                    for row in self.repository.list_train_runs(
                        str(run["run_id"])
                    )
                ),
                default=0,
            )
            run_summary = dict(run.get("summary") or {})
            run_summary.update(
                {
                    "recovered_from_restart": True,
                    "recovery_at": now.isoformat(timespec="milliseconds"),
                    "ping_recovered_target_count": recovered_ping_targets,
                    "ping_segment_count": sum(
                        1
                        for row in self.repository.list_raw_files_for_run(
                            str(run["run_id"])
                        )
                        if str(row.get("data_type") or "") == "ping"
                    ),
                    "main_link_recovered": bool(
                        main_link_fresh
                        and main_link_state not in {"DISCONNECTED", "STALE"}
                    ),
                    "main_link_state": main_link_state,
                    "main_link_last_event_at": str(
                        latest_wmesh.get("receive_time") or ""
                    ),
                    "ap_identity_revision": ap_identity_revision,
                }
            )
            scheduling_paused = (
                str(run.get("state") or "").upper() == "PAUSED"
                or bool(run.get("paused"))
            )
            self.repository.update_run(
                str(run["run_id"]),
                state="PAUSED" if scheduling_paused else "RUNNING",
                paused=scheduling_paused,
                error_code="",
                error_message="",
                summary_json=run_summary,
            )
            self.repository.add_event(
                run_id=str(run["run_id"]),
                event_type="run_recovered",
                title="软件重启后恢复无人值守运行",
                message="当前仍在配置运行窗口内，心跳检测与深度调度将从持久化状态恢复。",
                details={
                    "recovered_from_restart": True,
                    "recovery_at": now.isoformat(timespec="milliseconds"),
                    "ping_recovered_target_count": recovered_ping_targets,
                    "ping_segment_count": run_summary["ping_segment_count"],
                    "main_link_recovered": run_summary[
                        "main_link_recovered"
                    ],
                    "main_link_state": run_summary["main_link_state"],
                    "main_link_last_event_at": run_summary[
                        "main_link_last_event_at"
                    ],
                    "ap_identity_revision": ap_identity_revision,
                },
            )
            self._last_ac_poll_monotonic = 0.0
            if self.deep_scheduler is not None:
                self.deep_scheduler.recover(str(run["run_id"]))
        elif not profile.enabled and run_window_active:
            self._ensure_stop_operation(
                run,
                archive=False,
                stop_trigger="PROFILE_DISABLED",
                stop_reason="Backend 恢复时发现无人值守配置已停用",
                requested_by="profile",
                previous_state=str(run.get("state") or ""),
                next_state="STOPPING",
            )
            self.repository.update_run(
                str(run["run_id"]),
                state="STOPPING",
                requested_action="disabled",
            )
        else:
            self._ensure_stop_operation(
                run,
                archive=True,
                stop_trigger="SCHEDULE_END",
                stop_reason="Backend 恢复时已超过运行冻结的计划结束时间",
                requested_by="supervisor_recovery",
                previous_state=str(run.get("state") or ""),
                next_state="FINALIZING",
            )
            self.repository.update_run(
                str(run["run_id"]),
                state="FINALIZING",
                requested_action="restart_after_window",
            )

    def _recover_syslog_batch_tasks(self) -> None:
        if self.task_service is None:
            self._syslog_batch_recovery_pending = False
            return
        recovery_pending = False
        try:
            tasks = self.task_service.list_tasks(
                statuses={
                    TaskState.PENDING,
                    TaskState.STARTING,
                    TaskState.RUNNING,
                },
                limit=1000,
                site_name=self.site_id,
            )
        except Exception:
            LOGGER.warning("无法读取 Syslog 批次任务以恢复待处理设备", exc_info=True)
            self._syslog_batch_recovery_pending = True
            return
        active_run = self.repository.get_active_run()
        run_schedulable = str((active_run or {}).get("state") or "").upper() in {
            "RUNNING", "PAUSED"
        }
        for task in sorted(tasks, key=lambda item: str(getattr(item, "created_time", ""))):
            if str(getattr(task, "task_type", "")) != "ground_unattended_syslog_control":
                continue
            task_id = str(getattr(task, "task_id", "") or "")
            if not task_id:
                continue
            if task_id in self._syslog_task_progress:
                continue
            try:
                events = self.task_service.list_events(
                    task_id, limit=2000, site_name=self.site_id
                )
            except Exception:
                LOGGER.warning("无法读取 Syslog 批次事件 task_id=%s", task_id, exc_info=True)
                recovery_pending = True
                continue
            queued: dict[str, dict[str, str]] = {}
            completed: dict[str, dict[str, str]] = {}
            for event in events:
                payload = event.get("payload") or {}
                if str(payload.get("event") or "") == "BATCH_DEVICES":
                    operation = str(payload.get("operation") or "JOIN")
                    for raw_device_uuid in payload.get("device_uuids") or []:
                        device_uuid = str(raw_device_uuid or "")
                        if device_uuid:
                            queued[device_uuid] = {
                                "op": operation,
                                "device_uuid": device_uuid,
                                "task_id": task_id,
                            }
                if str(payload.get("event") or "") == "DEVICE_QUEUED":
                    device_uuid = str(payload.get("device_uuid") or "")
                    if device_uuid:
                        queued[device_uuid] = {
                            "op": str(payload.get("operation") or "JOIN"),
                            "device_uuid": device_uuid,
                            "task_id": task_id,
                        }
                result = payload.get("device_result") or {}
                device_uuid = str(result.get("device_uuid") or "")
                if device_uuid:
                    completed[device_uuid] = {
                        "device_uuid": device_uuid,
                        "status": str(result.get("status") or "FAILED"),
                        "audit_id": str(result.get("audit_id") or ""),
                    }
            pending = [value for key, value in queued.items() if key not in completed]
            if not queued:
                continue
            if not run_schedulable:
                self._record_syslog_task_event(task_id, "finished", {
                    "terminal_state": "FAILED",
                    "message": "无人值守运行已结束，Syslog 任务未执行",
                    "result": {
                        "success_count": 0,
                        "failed_count": len(pending),
                        "business_status": "FAILED",
                        "error_code": "GROUND_RUN_NOT_SCHEDULABLE",
                        "devices": [
                            {
                                "device_uuid": value["device_uuid"],
                                "status": "FAILED",
                                "audit_id": "",
                                "error_code": "GROUND_RUN_NOT_SCHEDULABLE",
                            }
                            for value in pending
                        ],
                    },
                })
                continue
            self._syslog_task_progress[task_id] = {
                "current": len(completed),
                "total": max(int(getattr(task, "total", 0) or 0), len(queued)),
                "success": sum(
                    item["status"] in {"CONFIGURED", "ALREADY_CONFIGURED"}
                    for item in completed.values()
                ),
                "failed": sum(
                    item["status"] not in {"CONFIGURED", "ALREADY_CONFIGURED", "CANCELLED"}
                    for item in completed.values()
                ),
                "results": list(completed.values()),
                "in_flight": 0,
            }
            self._syslog_task_devices[task_id] = set(queued)
            self._manual_syslog_queue.extend(pending)
            if not pending:
                self._finish_syslog_task(task_id)
                self._syslog_task_progress.pop(task_id, None)
                self._syslog_task_devices.pop(task_id, None)
        self._syslog_batch_recovery_pending = recovery_pending

    def _retry_syslog_batch_recovery_if_due(self) -> None:
        if not self._syslog_batch_recovery_pending:
            return
        now = time.monotonic()
        if now < self._next_syslog_batch_recovery_monotonic:
            return
        self._next_syslog_batch_recovery_monotonic = now + max(
            30.0, self.tick_seconds
        )
        self._recover_syslog_batch_tasks()

    @staticmethod
    def _main_link_recovery_state(event: dict[str, Any]) -> str:
        if not event:
            return "NO_PERSISTED_EVENT"
        event_type = str(event.get("event_type") or "").upper()
        if event_type == "MESH_LINKDOWN":
            return "DISCONNECTED"
        endpoint = str(
            event.get("peer_ap_name")
            or event.get("peer_name")
            or event.get("peer_mac")
            or ""
        )
        return f"{event_type}:{endpoint}" if endpoint else event_type

    def _reconcile_incomplete_operations_without_active_run(self) -> None:
        self._operation_recovery_pending = False
        try:
            self._reconcile_incomplete_operations_without_active_run_once()
        except Exception:
            self._operation_recovery_pending = True
            raise

    def _retry_incomplete_operation_recovery_if_due(self) -> None:
        if not getattr(self, "_operation_recovery_pending", False):
            return
        now = time.monotonic()
        if now < getattr(self, "_next_operation_recovery_monotonic", 0.0):
            return
        self._next_operation_recovery_monotonic = now + max(
            30.0, self.tick_seconds
        )
        self._reconcile_incomplete_operations_without_active_run()

    def _reconcile_incomplete_operations_without_active_run_once(self) -> None:
        completed_at = self._now().isoformat(timespec="milliseconds")
        for operation in self.repository.list_operations(active_only=True):
            operation_id = str(operation["operation_id"])
            run_id = str(operation.get("run_id") or "")
            run = self.repository.get_run(run_id) if run_id else None
            operation_type = str(operation.get("operation_type") or "").upper()
            archive = (
                next(
                    (
                        item
                        for item in self.repository.list_archives()
                        if str(item.get("run_id") or "") == run_id
                    ),
                    None,
                )
                if run_id
                else None
            )
            archive_status = str((archive or {}).get("archive_status") or "").upper()
            run_state = str((run or {}).get("state") or "").upper()

            result_summary = dict(operation.get("result_summary") or {})
            stop_failures = result_summary.get("stop_failures")
            recorded_stop_failure = next(
                (item for item in stop_failures if isinstance(item, dict)), {}
            ) if isinstance(stop_failures, list) else {}
            stop_failure_code = ""
            stop_failure_reason = ""
            stop_proven = False
            if operation_type == "STOP" and run and run_state == "COMPLETED":
                # Run COMPLETED closes its lifecycle, including degraded
                # drains. Only the persisted finalization receipt can prove
                # a successful stop after the operation's last write is lost.
                stop_failure_code = str(
                    run.get("error_code") or operation.get("failure_code")
                    or recorded_stop_failure.get("code") or ""
                )
                stop_failure_reason = str(
                    run.get("error_message") or operation.get("failure_reason")
                    or recorded_stop_failure.get("message") or ""
                )
                stop_proven = (
                    bool(run.get("actual_ended_at"))
                    and isinstance(stop_failures, list) and not stop_failures
                    and not stop_failure_code and not stop_failure_reason
                )
            if (
                operation_type == "STOP_AND_ARCHIVE" and run and run_state == "COMPLETED"
                and archive_status != "READY" and operation.get("operation_stage") == "FINALIZING"
                and result_summary.get("run_id") == run_id and bool(run.get("actual_ended_at"))
                and isinstance(stop_failures, list)
            ):
                # An interrupted terminal operation update must not erase an
                # exact, already recorded Syslog failure. Require agreement
                # between the same run's end record and finalization receipt.
                code, reason = run.get("error_code"), run.get("error_message")
                if (
                    type(code) is str and code in {
                        "SYSLOG_RAW_INCOMPLETE",
                        "SYSLOG_PROJECTION_DEFERRED",
                        "SYSLOG_INGRESS_RECOVERY_REQUIRED",
                        "SYSLOG_STOP_TIMEOUT",
                    }
                    and type(reason) is str and bool(reason.strip())
                    and any(
                        isinstance(item, dict) and item.get("component") == "syslog"
                        and item.get("state") in {"FAILED", "TIMED_OUT"}
                        and item.get("code") == code and item.get("message") == reason
                        for item in stop_failures
                    )
                ):
                    stop_failure_code, stop_failure_reason = code, reason
            completed = bool(
                run and run_state == "COMPLETED"
                and (stop_proven or (operation_type == "STOP_AND_ARCHIVE" and archive_status == "READY"))
            )
            if completed:
                if archive:
                    result_summary.update(
                        {
                            "archive_id": str(archive.get("archive_id") or ""),
                            "archive_status": archive_status,
                            "archive_relative_path": str(
                                archive.get("relative_path") or ""
                            ),
                            "archive_size_bytes": int(
                                archive.get("archive_size_bytes") or 0
                            ),
                            "archive_sha256": str(archive.get("sha256") or ""),
                        }
                    )
                    if operation_type == "STOP_AND_ARCHIVE" and archive_status == "READY":
                        # Recover the recorded cleanup outcome; do not retry
                        # deletion or infer it from the archive's READY status.
                        result_summary["active_cleanup_pending"] = bool(archive.get("active_cleanup_pending"))
                self.repository.update_operation(
                    operation_id,
                    operation_state="COMPLETED",
                    operation_stage="COMPLETED",
                    progress_percent=100,
                    message="Backend 重启后根据运行和归档最终状态恢复为已完成",
                    completed_at=completed_at,
                    failure_code="",
                    failure_reason="",
                    result_summary=result_summary,
                )
                continue

            if run is None or run_state != "COMPLETED":
                reason = "Backend 重启时未找到可恢复的活动运行"
            elif operation_type == "STOP":
                reason = stop_failure_reason or "运行已结束，但没有可核验的正常停止回执"
            else:
                reason = stop_failure_reason or "运行已结束，但停止并归档未形成 READY 归档"
            self.repository.update_operation(
                operation_id,
                operation_state="FAILED",
                operation_stage="FAILED",
                progress_percent=100,
                message=reason,
                completed_at=completed_at,
                failure_code=stop_failure_code or "GROUND_OPERATION_RECOVERY_INCOMPLETE",
                failure_reason=reason,
            )
            if run_id:
                self.repository.add_event(
                    run_id=run_id,
                    event_type="operation_recovery_failed",
                    severity="error",
                    title="停止或归档操作恢复失败",
                    message=reason,
                    details={"operation_id": operation_id},
                )

    def _tick(self) -> None:
        if getattr(self, "_startup_recovery_pending", False):
            self._recover_on_start()
            self._startup_recovery_pending = False
        self._collect_config_checks()
        self._handle_archive_deletes()
        while self.task_scheduler.run_once("GROUND_ORCHESTRATION") is not None:
            pass
        self._handle_commands()
        profile = self.repository.get_profile()
        now = self._now()
        run = self.repository.get_active_run()
        self._schedule_arp_poll(profile, run)
        self._retry_syslog_batch_recovery_if_due()
        if str((run or {}).get("state") or "").upper() == "STARTING":
            self._recover_on_start()
            return
        if run is None:
            self._retry_pending_archives_if_due()
            self._retry_incomplete_operation_recovery_if_due()

        # An explicit per-AC start is allowed to run without a ground run;
        # ordinary default AC collectors are materialized only when a run is
        # active, preserving the existing unattended-run boundary.
        if run is None and any(
            bool(row.get("enabled", False))
            for row in self.repository.list_ac_basic_controls()
        ):
            self._schedule_ac_basic_poll(profile)

        if run is not None and run["state"] in {
            "FINALIZING",
            "ARCHIVING",
            "STOPPING",
            "ERROR",
        }:
            self._cancel_syslog_tasks_for_unavailable_run()
            self._finalize_run(
                run,
                archive=run.get("requested_action")
                in {"stop_and_archive", "window_end", "restart_after_window"},
            )
            return

        if not profile.enabled and not self._manual_start:
            if run is not None:
                self._ensure_stop_operation(
                    run,
                    archive=False,
                    stop_trigger="PROFILE_DISABLED",
                    stop_reason="无人值守配置已停用",
                    requested_by="profile",
                    previous_state=str(run.get("state") or ""),
                    next_state="STOPPING",
                )
                self.repository.update_run(
                    str(run["run_id"]), state="STOPPING", requested_action="disabled"
                )
            return

        window = (
            schedule_window(
                now,
                profile.schedule_start_time,
                profile.schedule_end_time,
                profile.timezone,
            )
            if run is None
            else None
        )

        if run is None and window is not None and window.active and not self._manual_start:
            latest = self.repository.latest_run()
            if (
                latest
                and latest.get("run_date") == window.run_date
                and latest.get("state") == "COMPLETED"
            ):
                return

        if run is None and window is not None and (window.active or self._manual_start):
            error = self._network_profile_error(profile)
            if error is not None:
                self._manual_start = False
                if self._last_profile_network_error != error.code:
                    self.repository.add_event(
                        event_type="start_rejected",
                        severity="warning",
                        title="无人值守启动被网络配置阻止",
                        message=error.message,
                        details={"code": error.code},
                    )
                    self._last_profile_network_error = error.code
                return
            self._last_profile_network_error = ""
            run = self._start_run(profile, now, window)
        elif (
            run is not None
            and not self._run_schedule_is_active(run, now)
        ):
            self._ensure_stop_operation(
                run,
                archive=True,
                stop_trigger="SCHEDULE_END",
                stop_reason="已到达本次运行冻结的计划结束时间",
                requested_by="schedule",
                previous_state=str(run.get("state") or ""),
                next_state="STOPPING",
            )
            self.repository.update_run(
                str(run["run_id"]), state="STOPPING", requested_action="window_end"
            )
            return

        if run is None:
            return
        if run["state"] == "PAUSED" or run.get("paused"):
            self._poll_if_due(
                run,
                self._runtime_profile(profile),
                now,
                scheduling_paused=True,
            )
            return
        self._poll_if_due(
            run,
            self._runtime_profile(profile),
            now,
            scheduling_paused=False,
        )

    def _cancel_syslog_tasks_for_unavailable_run(self) -> None:
        with self._lock:
            task_ids = tuple(self._syslog_task_progress)
        for task_id in task_ids:
            self.cancel_syslog_task(task_id)

    def _runtime_profile(
        self, latest: GroundUnattendedProfileDTO
    ) -> GroundUnattendedProfileDTO:
        latest = GroundUnattendedProfileDTO.model_validate(
            latest.model_dump(mode="python")
        )
        active = GroundUnattendedProfileDTO.model_validate(
            (self._active_profile or latest).model_dump(mode="python")
        )
        hot_fields = (
            "ping_depot_trains_enabled",
            "ac_mesh_link_poll_interval_seconds",
            "boot_check_auto_start_enabled",
            "ac_mesh_link_auto_collection_enabled",
        )
        updates = {
            field: getattr(latest, field)
            for field in hot_fields
            if getattr(active, field) != getattr(latest, field)
        }
        if not updates:
            return active
        return GroundUnattendedProfileDTO.model_validate(
            active.model_copy(update=updates).model_dump(mode="python")
        )

    def _network_profile_error(
        self, profile: GroundUnattendedProfileDTO
    ) -> SystemNetworkError | None:
        try:
            self.network_service.validate_profile_addresses(
                udp_listen_host=profile.udp_listen_host,
                syslog_server_ip=profile.syslog_server_ip,
                require_syslog=True,
                allow_external=profile.allow_external_syslog_address,
            )
        except SystemNetworkError as exc:
            return exc
        return None

    def _handle_commands(self) -> None:
        with self._lock:
            commands, self._commands = self._commands, []
        for command in commands:
            run = self.repository.get_active_run()
            if command.action == "start":
                profile = self.repository.get_profile()
                if not profile.enabled:
                    self.repository.add_event(
                        event_type="start_rejected",
                        severity="warning",
                        title="立即开始被拒绝",
                        message="请先启用当前局点的地面无人值守配置。",
                    )
                    continue
                self._manual_start = True
            elif (
                command.action == "pause"
                and run is not None
                and str(run.get("state") or "").upper() == "RUNNING"
            ):
                self.repository.set_run_scheduling_paused(
                    str(run["run_id"]), expected_state="RUNNING", paused=True
                )
            elif (
                command.action == "resume"
                and run is not None
                and str(run.get("state") or "").upper() == "PAUSED"
            ):
                self.repository.set_run_scheduling_paused(
                    str(run["run_id"]), expected_state="PAUSED", paused=False
                )
            elif command.action == "stop" and run is not None:
                if command.operation_id:
                    operation = self.repository.get_operation(command.operation_id) or {}
                    # Recovery may finish this operation before its queued
                    # notification runs. Never apply it to a later active run.
                    if (
                        str(operation.get("run_id") or "") != str(run["run_id"])
                        or str(operation.get("operation_state") or "").upper()
                        not in {"PENDING", "RUNNING"}
                    ):
                        continue
                    self.repository.update_operation(
                        command.operation_id,
                        operation_state="RUNNING",
                        operation_stage="STOP_REQUESTED",
                        progress_percent=5,
                        message="已提交停止请求",
                        previous_state=str(operation.get("previous_state") or "")
                        or str(run.get("state") or ""),
                        next_state="STOPPING",
                    )
                self._manual_start = False
                self.repository.update_run(
                    str(run["run_id"]),
                    state="STOPPING",
                    requested_action="stop_and_archive" if command.archive else "stop",
                )

    def _start_run(self, profile, now, window):
        manual_start = self._manual_start
        scheduled_start = now if manual_start else window.current_start or now
        scheduled_end = window.current_end or window.next_end
        run_id = f"ground_{window.run_date.replace('-', '')}_{uuid.uuid4().hex[:12]}"
        run = self.repository.create_or_get_run(
            run_id=run_id,
            run_date=window.run_date,
            scheduled_start_at=scheduled_start.isoformat(timespec="seconds"),
            scheduled_end_at=scheduled_end.isoformat(timespec="seconds"),
        )
        # A run is the daily aggregation identity. Each actual start gets its
        # own persisted session so same-day stop/start cycles remain distinct.
        if str(run.get("actual_started_at") or ""):
            first_started_at = min(str(run["actual_started_at"]), now.isoformat(timespec="milliseconds"))
        else:
            first_started_at = now.isoformat(timespec="milliseconds")
        self.repository.update_run(
            str(run["run_id"]),
            state="STARTING",
            paused=False,
            requested_action="manual_start" if manual_start else "",
            scheduled_start_at=scheduled_start.isoformat(timespec="seconds"),
            scheduled_end_at=scheduled_end.isoformat(timespec="seconds"),
            actual_started_at=first_started_at,
            actual_ended_at="",
            error_code="",
            error_message="",
        )
        run = self.repository.get_run(str(run["run_id"])) or run
        self._run_session_id = f"session_{uuid.uuid4().hex}"
        self.repository.create_run_session(
            session_id=self._run_session_id,
            run_id=str(run["run_id"]),
            run_date=str(run["run_date"]),
            started_at=now.isoformat(timespec="milliseconds"),
        )
        try:
            self.archive_service.restore_daily_archive(
                str(run["run_id"]), str(run["run_date"])
            )
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            self.repository.add_event(
                run_id=str(run["run_id"]),
                event_type="archive_restore_failed",
                severity="error",
                title="同日历史归档恢复失败",
                message=f"{exc.__class__.__name__}: {exc}",
            )
        self._manual_start = False
        self._active_profile = profile
        self._last_processed_snapshot_id_by_controller = {}
        inventory_summary = self.inventory_sync.synchronize()
        self._start_syslog(run, profile)
        self._ensure_ac_resident_pollers(run, profile)
        self._last_ac_poll_monotonic = 0.0
        self.repository.update_run(str(run["run_id"]), state="RUNNING")
        self.repository.add_event(
            run_id=str(run["run_id"]),
            event_type="run_started",
            title="地面无人值守运行已开始",
            message=f"运行窗口 {profile.schedule_start_time} - {profile.schedule_end_time}",
            details={**inventory_summary.model_dump(mode="json"), "session_id": self._run_session_id, "event_source": "ground_supervisor"},
            ts=now.isoformat(timespec="milliseconds"),
        )
        return self.repository.get_run(str(run["run_id"])) or run












    @staticmethod
    def _manual_run_is_active(run, now: datetime) -> bool:
        if str(run.get("requested_action") or "") != "manual_start":
            return False
        try:
            scheduled_end = datetime.fromisoformat(str(run["scheduled_end_at"]))
        except (KeyError, TypeError, ValueError):
            return False
        if scheduled_end.tzinfo is None:
            scheduled_end = scheduled_end.replace(tzinfo=now.tzinfo)
        return now < scheduled_end

    @staticmethod
    def _run_schedule_is_active(run: dict[str, Any], now: datetime) -> bool:
        try:
            scheduled_start = datetime.fromisoformat(
                str(run.get("scheduled_start_at") or "")
            )
            scheduled_end = datetime.fromisoformat(
                str(run.get("scheduled_end_at") or "")
            )
        except (TypeError, ValueError):
            return False
        if scheduled_start.tzinfo is None:
            scheduled_start = scheduled_start.replace(tzinfo=now.tzinfo)
        if scheduled_end.tzinfo is None:
            scheduled_end = scheduled_end.replace(tzinfo=now.tzinfo)
        current = now.astimezone(scheduled_end.tzinfo)
        return scheduled_start.astimezone(scheduled_end.tzinfo) <= current < scheduled_end

    def _poll_if_due(self, run, profile, now, *, scheduling_paused: bool) -> None:
        import time

        receiver_enabled = bool(profile.enabled)
        if receiver_enabled != self._syslog_auto_start_state:
            self._start_syslog(run, profile)
        if self._syslog_recovery_pending:
            replay = getattr(self.syslog_receiver, "replay_pending_events", None)
            if callable(replay):
                try:
                    replay_result = dict(replay(max_records=500) or {})
                except Exception as replay_exc:
                    self.repository.add_health_event(
                        run_id=str(run["run_id"]),
                        component="syslog_recovery",
                        severity="warning",
                        code="SYSLOG_RAW_REPLAY_FAILED",
                        message=(
                            f"{replay_exc.__class__.__name__}: {replay_exc}"
                        ),
                    )
                else:
                    self._syslog_recovery_pending = bool(
                        int(replay_result.get("files_pending") or 0)
                    )
        self._ensure_ac_resident_pollers(run, profile)
        self._schedule_ac_basic_poll(profile)
        # Operator requested Syslog actions must not wait for a new AC snapshot.
        self._schedule_config_checks(run, profile, {})
        current = time.monotonic()
        if current - self._last_ac_poll_monotonic < min(
            1.0, max(0.1, self.tick_seconds)
        ):
            return
        self._last_ac_poll_monotonic = current
        self._poll_ac_and_classify(
            run, profile, now, scheduling_paused=scheduling_paused
        )

    def _schedule_arp_poll(
        self,
        profile: GroundUnattendedProfileDTO,
        run: dict[str, Any] | None,
    ) -> None:
        # Automatic and startup collection belong to a running unattended
        # session.  Manual refresh remains independent through
        # request_arp_refresh().
        if run is None or str(run.get("state") or "").upper() != "RUNNING":
            return
        source_uuid = str(profile.arp_collection_device_uuid or "").strip()
        if not source_uuid:
            return
        session_id = str(self._run_session_id or "").strip()
        if not session_id:
            session = self.repository.latest_open_run_session(str(run.get("run_id") or ""))
            session_id = str((session or {}).get("session_id") or "").strip()
            if session_id:
                self._run_session_id = session_id
        if not session_id:
            return
        current = time.monotonic()
        future = self._arp_future
        if future is not None:
            if not future.done():
                return
            self._arp_future = None
            try:
                result = future.result()
            except Exception as exc:
                self._arp_last_error = f"{exc.__class__.__name__}: {exc}"
                self._arp_next_poll_monotonic = current + min(
                    max(30, int(profile.arp_auto_refresh_interval_seconds)) * 2, 1800
                )
            else:
                if str(result.get("status") or "") in {"SUCCESS", "PARTIAL", "TRUNCATED"}:
                    self._arp_last_error = str(result.get("error_message") or "")
                    self._arp_next_poll_monotonic = current + max(
                        30, int(profile.arp_auto_refresh_interval_seconds)
                    )
                else:
                    self._arp_next_poll_monotonic = current + min(
                        max(30, int(profile.arp_auto_refresh_interval_seconds)) * 2, 1800
                    )
        new_session = self._arp_startup_session_id != session_id
        if new_session:
            self._arp_startup_session_id = session_id
        startup_due = new_session and bool(profile.arp_startup_collection_enabled)
        auto_due = bool(profile.arp_auto_refresh_enabled) and current >= self._arp_next_poll_monotonic
        if not startup_due and not auto_due:
            return
        self.request_arp_refresh(reason="startup" if startup_due else "auto")

    def _schedule_ac_basic_poll(self, profile: GroundUnattendedProfileDTO) -> None:
        if self.ac_basic_service is None:
            return
        from netconsole.repositories.device_repository import DeviceRepository

        current = time.monotonic()
        devices = DeviceRepository(Database(self.paths.site_db_path(self.site_id))).list(
            device_type="AC"
        )
        interval = max(3, int(profile.ac_mesh_link_poll_interval_seconds))
        active_ids = {str(device.device_uuid or "") for device in devices}
        for device_uuid in tuple(self._ac_basic_futures):
            if device_uuid not in active_ids:
                self._ac_basic_futures.pop(device_uuid, None)
                self._ac_basic_next_poll_monotonic.pop(device_uuid, None)
        for device in devices:
            device_uuid = str(device.device_uuid or "")
            if not device_uuid:
                continue
            control = self.repository.get_ac_basic_control(device_uuid)
            if control is None:
                control = self.repository.save_ac_basic_control(device_uuid)
            if not bool(control.get("enabled", False)):
                if device_uuid in self._ac_basic_futures:
                    future = self._ac_basic_futures.pop(device_uuid)
                    future.cancel()
                self.repository.save_ac_basic_control(device_uuid, state="STOPPED")
                continue
            future = self._ac_basic_futures.get(device_uuid)
            if future is not None:
                if not future.done():
                    continue
                self._ac_basic_futures.pop(device_uuid, None)
                try:
                    future.result()
                except Exception as exc:
                    backoff = min(interval * 2, 1800.0)
                    self._ac_basic_next_poll_monotonic[device_uuid] = current + backoff
                    self.repository.save_ac_basic_control(
                        device_uuid,
                        state="FAILED",
                        last_failure_at=self._now().isoformat(timespec="milliseconds"),
                        last_error=f"{exc.__class__.__name__}: {exc}",
                        failure_count=int(control.get("failure_count") or 0) + 1,
                    )
                    LOGGER.warning("Ground AC 基础轮询失败: device=%s error=%s", device_uuid, exc)
                else:
                    self._ac_basic_next_poll_monotonic[device_uuid] = current + interval
                    self.repository.save_ac_basic_control(
                        device_uuid,
                        state="HEALTHY",
                        last_success_at=self._now().isoformat(timespec="milliseconds"),
                        last_error="",
                        success_count=int(control.get("success_count") or 0) + 1,
                    )
            if device_uuid in self._ac_basic_futures:
                continue
            if current < self._ac_basic_next_poll_monotonic.get(device_uuid, 0.0):
                continue
            self.repository.save_ac_basic_control(
                device_uuid,
                state="RUNNING",
                poll_count=int(control.get("poll_count") or 0) + 1,
            )
            self._ac_basic_futures[device_uuid] = self._ac_basic_executor.submit(
                self._refresh_ac_basic_information, device_uuid
            )

    def _refresh_ac_basic_information(self, device_uuid: str) -> None:
        from netconsole.core.database import Database
        from netconsole.repositories.device_repository import DeviceRepository

        database = Database(self.paths.site_db_path(self.site_id))
        if self._stop_event.is_set():
            return
        device = next(
            (
                item
                for item in DeviceRepository(database).list(device_type="AC")
                if str(item.device_uuid or "") == device_uuid
            ),
            None,
        )
        if device is None:
            raise RuntimeError(f"AC 不存在或已移除: {device_uuid}")
        result = self.ac_basic_service.refresh_ac_info(
            AcResourceRefreshRequest(
                device_uuid=device_uuid,
                site_name=self.site_id,
                source="auto",
            )
        )
        if not result.success or result.error_message:
            raise RuntimeError(str(result.error_message or "AC 基础信息采集失败"))

    def _poll_ac_and_classify(
        self, run, profile, now, *, scheduling_paused: bool
    ) -> None:
        snapshots = self._latest_controller_snapshots()
        if not snapshots:
            self.repository.update_run(
                str(run["run_id"]),
                state="PAUSED" if scheduling_paused else "RUNNING",
                ac_freshness_status="NO_DATA",
            )
            self._expire_recovered_ping_targets(run, profile, now)
            return
        new_snapshots = [
            snapshot
            for snapshot in snapshots
            if int(snapshot.id)
            > int(
                self._last_processed_snapshot_id_by_controller.get(
                    str(snapshot.controller_id), 0
                )
            )
        ]
        received_at = max(
            (
                str(snapshot.collected_at)
                for snapshot in snapshots
                if snapshot.collected_at
            ),
            default=now.isoformat(timespec="milliseconds"),
        )
        if not new_snapshots:
            fresh = any(
                str(snapshot.data_status) == "fresh"
                for snapshot in snapshots
            )
            self.repository.update_run(
                str(run["run_id"]),
                state="PAUSED" if scheduling_paused else "RUNNING",
                ac_last_updated_at=received_at,
                ac_freshness_status="FRESH" if fresh else "STALE",
            )
            self._expire_recovered_ping_targets(run, profile, now)
            return

        mesh_rows = self._mesh_rows_for_snapshots(snapshots)
        ac_rows = [item for item, _snapshot in mesh_rows]
        snapshot_batch_id = f"ac_{uuid.uuid4().hex}"
        new_snapshot_keys = {
            (str(snapshot.controller_id), int(snapshot.id))
            for snapshot in new_snapshots
        }
        base_mrs = self._all_base_mrs()
        base_by_train = {
            canonical_train_id_for(item.train_no or item.train_id): item.train_id
            for item in base_mrs
            if canonical_train_id_for(item.train_no or item.train_id)
        }
        persisted_rows = []
        for item, source_snapshot in mesh_rows:
            key = canonical_train_id_for(item.train_no)
            train_id = base_by_train.get(key, f"mesh:{key}" if key else "")
            persisted_rows.append(
                {
                    "snapshot_id": snapshot_batch_id,
                    "site_id": self.site_id,
                    "run_id": str(run["run_id"]),
                    "ac_device_id": source_snapshot.controller_id,
                    "source_snapshot_id": source_snapshot.id,
                    "device_time": source_snapshot.ac_time,
                    "received_at": str(
                        source_snapshot.collected_at or received_at
                    ),
                    "train_id": train_id,
                    "train_no": item.train_no,
                    "mr_id": item.mr_device_id or item.mr_id,
                    "mr_position_code": "CT"
                    if item.car_end.upper() == "CT"
                    else "CW"
                    if item.car_end.upper() in {"CW", "TC"}
                    else "",
                    "mr_online_status": item.online_status,
                    "peer_ap_name": item.peer_ap_name,
                    "peer_ap_mac": item.peer_ap_mac,
                    "station": item.station,
                    "section": item.section,
                    "mileage": item.mileage,
                    "rssi": item.rssi,
                    "freshness_status": item.data_status,
                    "raw_source_reference": source_snapshot.source_reference,
                }
            )
        new_persisted_rows = [
            row
            for row in persisted_rows
            if (
                str(row["ac_device_id"]),
                int(row["source_snapshot_id"]),
            )
            in new_snapshot_keys
        ]
        self._record_ac_deltas_and_reconciliation(
            run=run,
            snapshots=new_snapshots,
            profile=profile,
            now=now,
        )
        ac_ids = (
            self.repository.insert_ac_rows(new_persisted_rows)
            if new_persisted_rows
            else {}
        )
        if new_persisted_rows:
            self._append_ac_snapshot_file(
                str(run["run_date"]), new_persisted_rows, now
            )
        inventory_snapshot = self.repository.inventory_snapshot()
        policies = {
            str(row["train_id"]): row
            for row in inventory_snapshot.inventory()
        }
        priorities = {
            train_id for train_id, policy in policies.items() if policy.get("priority")
        }
        previous_rows = {
            row["train_id"]: row
            for row in self.repository.list_train_runs(str(run["run_id"]))
        }
        trackers = {
            train_id: StationaryTracker(
                str(row.get("current_ap_identity") or ""),
                str(row.get("same_ap_since") or ""),
            )
            for train_id, row in previous_rows.items()
        }
        results = self.classifier.classify_all(
            summary=self.base_query.get_summary(self.site_id),
            stations=self._all_stations(),
            sections=self._all_sections(),
            aps=self.base_query.list_ap_location_items(self.site_id),
            mrs=base_mrs,
            ac_rows=ac_rows,
            trackers=trackers,
            stationary_exclusion_minutes=profile.stationary_exclusion_minutes,
            now=now,
            ping_depot_trains_enabled=profile.ping_depot_trains_enabled,
        )
        fresh = False
        valid_ping_targets: dict[str, FleetPingTarget] = {}
        config_check_targets: dict[str, FleetPingTarget] = {}
        for result in results:
            train = result.train
            policy = policies.get(train.train_id) or {}
            self._apply_train_policy(
                train,
                policy,
                priority=train.train_id in priorities,
            )
            train.coverage_status = self._coverage_status_for_classification(
                previous_rows.get(train.train_id), train
            )
            endpoint_ids = [item.mr_id for item in train.endpoints if item.mr_id]
            train.ac_snapshot_id = next(
                (
                    ac_ids[(train.train_id, mr_id)]
                    for mr_id in endpoint_ids
                    if (train.train_id, mr_id) in ac_ids
                ),
                (previous_rows.get(train.train_id) or {}).get(
                    "ac_snapshot_id"
                )
                or None,
            )
            previous = previous_rows.get(train.train_id)
            if (
                previous
                and previous.get("current_ap_identity")
                and previous.get("current_ap_identity") != result.tracker.ap_identity
            ):
                self.repository.add_event(
                    run_id=str(run["run_id"]),
                    event_type="ap_transition",
                    train_id=train.train_id,
                    title="列车当前 AP 已变化",
                    message=f"{previous.get('current_ap_name') or '未知'} -> {train.current_ap_name or '未知'}",
                    details={
                        "before_ap": previous.get("current_ap_name") or "",
                        "after_ap": train.current_ap_name,
                        "received_at": received_at,
                    },
                )
            self.repository.upsert_train_state(
                str(run["run_id"]),
                str(run["run_date"]),
                train.model_dump(mode="json"),
                ap_identity=result.tracker.ap_identity,
                same_ap_since=result.tracker.since,
            )
            if train.ping_eligible:
                for endpoint in train.endpoints:
                    if not endpoint.ping_target_eligible:
                        continue
                    target = FleetPingTarget(
                        target_ip=endpoint.management_ip,
                        train_id=train.train_id,
                        train_no=train.train_no,
                        mr_id=endpoint.mr_id,
                        mr_name=endpoint.mr_name,
                        mr_position_code=endpoint.endpoint,
                        device_id=endpoint.device_id,
                        ac_snapshot_id=train.ac_snapshot_id,
                        ac_received_at=received_at,
                        current_ap_identity=result.tracker.ap_identity,
                        current_ap_name=train.current_ap_name,
                        current_ap_mac=train.current_ap_mac,
                        station=train.station,
                        section=train.section,
                        mileage=train.mileage,
                        rssi=train.rssi,
                        same_ap_since=result.tracker.since,
                    )
                    if target.target_ip in valid_ping_targets:
                        self.repository.add_event(
                            run_id=str(run["run_id"]),
                            event_type="ping_target_duplicate_skipped",
                            severity="warning",
                            train_id=train.train_id,
                            mr_id=endpoint.mr_id,
                            title="重复心跳检测目标已跳过",
                            details={"target_ip": target.target_ip},
                        )
                        continue
                    valid_ping_targets[target.target_ip] = target
                    self._last_valid_ping_targets[target.target_ip] = (target, now)
                    if train.mainline_eligible:
                        config_check_targets[target.target_ip] = target
            fresh = fresh or train.eligibility_status not in {
                "AC_STALE",
                "AC_UNKNOWN",
            }
        grace_statuses = {"AC_STALE", "AC_UNKNOWN", "AP_UNMATCHED"}
        abnormal_trains = {
            result.train.train_id
            for result in results
            if result.train.eligibility_status in grace_statuses
        }
        for address, (target, last_valid_at) in tuple(
            self._last_valid_ping_targets.items()
        ):
            elapsed = (now - last_valid_at).total_seconds()
            train_missing = not any(
                result.train.train_id == target.train_id for result in results
            )
            if address not in valid_ping_targets and (
                target.train_id in abnormal_trains or train_missing
            ):
                if elapsed <= profile.ac_stale_grace_seconds:
                    valid_ping_targets[address] = target
                else:
                    self._last_valid_ping_targets.pop(address, None)
                    self.repository.add_event(
                        run_id=str(run["run_id"]),
                        event_type="ping_target_grace_expired",
                        severity="warning",
                        train_id=target.train_id,
                        mr_id=target.mr_id,
                        title="AC 辅助定位宽限期已结束，基础资料心跳检测继续",
                        details={
                            "target_ip": address,
                            "grace_seconds": profile.ac_stale_grace_seconds,
                        },
                    )
            elif address not in valid_ping_targets:
                self._last_valid_ping_targets.pop(address, None)
        inventory_targets = self.heartbeat._heartbeat_fleet_targets(snapshot=inventory_snapshot)
        valid_ping_targets = _merge_heartbeat_targets(inventory_targets, valid_ping_targets)
        self.heartbeat.enrich_targets(list(valid_ping_targets.values()))
        self.syslog_receiver.refresh_inventory(snapshot=inventory_snapshot)
        self.syslog_receiver.refresh_ap_identity()
        self._schedule_config_checks(run, profile, config_check_targets, inventory_snapshot=inventory_snapshot)
        current_trains = self.repository.list_train_runs(str(run["run_id"]))
        disk_free = shutil.disk_usage(
            self.paths.ground_unattended_root(self.site_id).parent
        ).free
        disk_warning = disk_free < profile.storage_warning_free_gb * 1024**3
        disk_critical = disk_free < profile.storage_critical_free_gb * 1024**3
        import time

        if (
            time.monotonic() - self._last_disk_check_monotonic >= 60
            or self._last_disk_check_monotonic == 0
        ):
            current_run = self.repository.get_run(str(run["run_id"])) or run
            summary = dict(current_run.get("summary") or {})
            summary["disk_used_bytes"] = self._managed_directory_size(
                self.paths.ground_unattended_active_dir(
                    self.site_id, str(run["run_date"])
                )
            )
            self.repository.update_run(str(run["run_id"]), summary_json=summary)
            self._last_disk_check_monotonic = time.monotonic()
        if self.deep_scheduler is not None:
            try:
                if disk_critical:
                    self.deep_scheduler.stop_all(
                        str(run["run_id"]),
                        reason="critical_disk_space",
                        max_finalizing_mrs=profile.max_finalizing_mrs,
                    )
                self.deep_scheduler.tick(
                    str(run["run_id"]),
                    profile,
                    current_trains,
                    paused=(
                        scheduling_paused
                        or disk_warning
                        or not profile.deep_collection_master_enabled
                    ),
                )
            except Exception as exc:
                # SSH/session failures belong to deep collection. Repeated
                # failures must not trigger the Supervisor fatal-stop path
                # and take independent fleet heartbeat workers down.
                error = f"{exc.__class__.__name__}: {exc}"
                if not self._deep_scheduler_error:
                    self.repository.add_health_event(
                        run_id=str(run["run_id"]), component="deep_collection",
                        severity="error", code="DEEP_SCHEDULER_FAILED",
                        message=error,
                    )
                    self.repository.add_event(
                        run_id=str(run["run_id"]), event_type="deep_scheduler_failed",
                        severity="error", title="深度采集异常，心跳继续运行",
                        message=error,
                    )
                self._deep_scheduler_error = error
            else:
                if self._deep_scheduler_error:
                    self.repository.add_health_event(
                        run_id=str(run["run_id"]), component="deep_collection",
                        severity="info", code="DEEP_SCHEDULER_RECOVERED",
                        message="深度采集调度已恢复，心跳持续运行",
                    )
                self._deep_scheduler_error = ""
        self.repository.update_run(
            str(run["run_id"]),
            state="PAUSED" if scheduling_paused else "RUNNING",
            ac_last_updated_at=received_at,
            ac_freshness_status="FRESH" if fresh else "STALE" if ac_rows else "NO_DATA",
            ping_sample_count=self.fleet_ping.sample_count,
        )
        for snapshot in new_snapshots:
            self._last_processed_snapshot_id_by_controller[
                str(snapshot.controller_id)
            ] = int(snapshot.id)
        current_run = self.repository.get_run(str(run["run_id"])) or run
        summary = dict(current_run.get("summary") or {})
        summary["ac_last_processed_snapshot_ids"] = dict(
            self._last_processed_snapshot_id_by_controller
        )
        self.repository.update_run(
            str(run["run_id"]), summary_json=summary
        )

    @staticmethod
    def _apply_train_policy(train, policy, *, priority: bool) -> None:
        train.priority = priority
        train.enabled = bool(policy.get("enabled", True))
        train.scheduling_priority = int(
            policy.get("scheduling_priority") or 0
        )
        train.deep_collection_enabled = bool(
            policy.get("deep_collection_enabled", True)
        )
        train.monitor_only = bool(policy.get("monitor_only", False))
        train.remark = str(policy.get("remark") or "")
        train.inventory_status = str(
            policy.get("inventory_status") or "ACTIVE"
        )
        if not train.enabled:
            train.mainline_eligible = False
            train.ping_eligible = False
            train.deep_collection_eligible = False
            train.exclusion_reason = "列车已在无人值守策略中停用"
            train.ping_inclusion_reason = ""
            train.ping_exclusion_reason = "列车已在无人值守策略中停用"
            train.deep_exclusion_reason = "列车已在无人值守策略中停用"
        elif train.monitor_only or not train.deep_collection_enabled:
            train.deep_collection_eligible = False
            train.deep_exclusion_reason = (
                "当前策略仅执行基础监测，不进入深度采集"
            )

    @staticmethod
    def _coverage_status_for_classification(previous, train) -> str:
        previous_status = str((previous or {}).get("coverage_status") or "")
        if previous_status in {"COLLECTING", "PARTIAL", "COVERED", "FAILED"}:
            return previous_status
        if train.deep_collection_eligible:
            return "WAITING"
        if train.eligibility_status == "OFFLINE":
            return "OFFLINE"
        if train.eligibility_status in {
            "DEPOT",
            "PARKING_LOT",
            "STORAGE_TRACK",
            "NON_MAIN_PATH",
            "DEPOT_CONNECTION",
            "LOCATION_UNDETERMINED",
            "MAINLINE_STATIONARY",
        }:
            return "EXCLUDED"
        return "NOT_SEEN"

    def _ensure_ac_resident_pollers(self, run, profile) -> None:
        if self.ac_resident_service is None:
            return
        enabled = bool(profile.ac_mesh_link_auto_collection_enabled)
        if not enabled:
            if self._mesh_link_auto_collection_state is not False:
                try:
                    self.ac_resident_service.request_stop_run(
                        site_name=self.site_id,
                        run_id=str(run["run_id"]),
                        timeout_seconds=0,
                    )
                except Exception as exc:
                    self.repository.add_event(
                        run_id=str(run["run_id"]),
                        event_type="ac_poller_stop_failed",
                        severity="warning",
                        title="AC Mesh-Link 常驻轮询停止请求失败",
                        message=f"{exc.__class__.__name__}: {exc}",
                    )
            self._mesh_link_auto_collection_state = False
            return
        self._mesh_link_auto_collection_state = True
        for controller in self.vehicle_query.list_controllers(self.site_id):
            if not controller.connection_ready:
                continue
            try:
                result = self.ac_resident_service.ensure_poller(
                    site_name=self.site_id,
                    run_id=str(run["run_id"]),
                    controller_id=controller.controller_id,
                    controller_name=controller.name,
                    poll_interval_seconds=profile.ac_mesh_link_poll_interval_seconds,
                    include_switch_history=False,
                )
                if result.already_running:
                    continue
                self.repository.add_event(
                    run_id=str(run["run_id"]),
                    event_type=(
                        "ac_poller_recovered"
                        if result.recovered
                        else "ac_poller_started"
                    ),
                    title=(
                        "已恢复 AC Mesh-Link 常驻轮询"
                        if result.recovered
                        else "AC Mesh-Link 常驻轮询已启动"
                    ),
                    details={
                        "task_id": result.task.task_id,
                        "controller_id": controller.controller_id,
                        "poll_session_id": result.poll_session_id,
                    },
                )
            except Exception as exc:
                self.repository.add_event(
                    run_id=str(run["run_id"]),
                    event_type="ac_poller_start_failed",
                    severity="warning",
                    title="AC 常驻轮询启动失败",
                    message=f"{exc.__class__.__name__}: {exc}",
                    details={"controller_id": controller.controller_id},
                )

    def _latest_controller_snapshots(self) -> list[object]:
        provider = getattr(
            self.mesh_query, "list_latest_snapshots_by_controller", None
        )
        if callable(provider):
            return list(provider(self.site_id))
        page = self.mesh_query.list_recent_snapshots(
            self.site_id, page=1, page_size=100
        )
        latest: dict[str, object] = {}
        for snapshot in page.items:
            controller_id = str(snapshot.controller_id or "")
            latest.setdefault(controller_id, snapshot)
        return list(latest.values())

    def _mesh_rows_for_snapshots(
        self, snapshots: list[object]
    ) -> list[tuple[object, object]]:
        provider = getattr(self.mesh_query, "list_mrs_for_snapshot", None)
        selected: dict[str, tuple[object, object]] = {}
        self._last_mesh_rows_by_snapshot = {}
        for index, snapshot in enumerate(snapshots):
            rows = (
                list(provider(self.site_id, int(snapshot.id)))
                if callable(provider)
                else self._all_mesh_mrs()
                if index == 0
                else []
            )
            self._last_mesh_rows_by_snapshot[int(snapshot.id)] = list(rows)
            for item in rows:
                key = (
                    str(item.mr_device_id or item.mr_id or "")
                    or f"{item.train_no}:{item.car_end}"
                )
                previous = selected.get(key)
                if previous is None or (
                    not str(previous[0].peer_ap_name or "")
                    and str(item.peer_ap_name or "")
                ):
                    selected[key] = (item, snapshot)
        return list(selected.values())

    def _mesh_rows_for_snapshot(self, snapshot: object) -> list[object]:
        cached = getattr(self, "_last_mesh_rows_by_snapshot", {}).get(
            int(getattr(snapshot, "id", 0) or 0)
        )
        if cached is not None:
            return list(cached)
        provider = getattr(self.mesh_query, "list_mrs_for_snapshot", None)
        if not callable(provider):
            return []
        return list(provider(self.site_id, int(snapshot.id)))

    @staticmethod
    def _mesh_row_payload(item: object) -> dict[str, Any]:
        dumper = getattr(item, "model_dump", None)
        if callable(dumper):
            value = dumper(mode="json")
            return dict(value) if isinstance(value, dict) else {}
        if isinstance(item, dict):
            return dict(item)
        return {
            key: getattr(item, key)
            for key in (
                "mr_id", "mr_device_id", "train_no", "car_end", "peer_ap_id",
                "peer_ap_name", "peer_ap_mac", "station", "section", "mileage",
                "rssi", "mr_online_status", "device_time", "received_at",
            )
            if hasattr(item, key)
        }

    def _record_ac_deltas_and_reconciliation(
        self,
        *,
        run: dict[str, Any],
        snapshots: list[object],
        profile: GroundUnattendedProfileDTO,
        now: datetime,
    ) -> None:
        """Persist AC diff/reconciliation evidence without touching Syslog state."""

        delta_rows: list[dict[str, Any]] = []
        reconciliation_rows: list[dict[str, Any]] = []
        run_id = str(run["run_id"])
        observed_at = now.isoformat(timespec="milliseconds")
        for snapshot in snapshots:
            controller_id = str(getattr(snapshot, "controller_id", "") or "")
            if not controller_id:
                continue
            current_rows = tuple(
                self._mesh_row_payload(item)
                for item in self._mesh_rows_for_snapshot(snapshot)
            )
            previous_row = self.repository.latest_ac_snapshot_for_controller(
                run_id, controller_id
            )
            previous_rows = (
                tuple(
                    self.repository.list_ac_snapshot_rows(
                        str(previous_row.get("snapshot_id") or ""),
                        run_id=run_id,
                    )
                )
                if previous_row
                else ()
            )
            current = AcSnapshotEnvelope(
                controller_id=controller_id,
                snapshot_id=f"{controller_id}:{getattr(snapshot, 'id', '')}",
                rows=current_rows,
                device_time=str(
                    getattr(snapshot, "device_time", "")
                    or getattr(snapshot, "ac_time", "")
                    or ""
                ),
                received_at=str(getattr(snapshot, "received_at", "") or ""),
                data_status=str(getattr(snapshot, "data_status", "unknown") or "unknown"),
                complete=str(getattr(snapshot, "data_status", "") or "").casefold()
                in {"fresh", "success", "complete"},
            )
            previous = (
                AcSnapshotEnvelope(
                    controller_id=controller_id,
                    snapshot_id=str(previous_row.get("snapshot_id") or ""),
                    rows=previous_rows,
                    device_time=str(previous_row.get("device_time") or ""),
                    received_at=str(previous_row.get("received_at") or ""),
                    data_status=str(
                        previous_row.get("freshness_status") or "unknown"
                    ),
                    complete=str(
                        previous_row.get("freshness_status") or ""
                    ).casefold()
                    in {"fresh", "success", "complete"},
                )
                if previous_row
                else None
            )
            result = diff_full_snapshot(previous, current)
            delta_rows.extend(
                item.to_record(
                    site_id=self.site_id,
                    run_id=run_id,
                    created_at=observed_at,
                )
                for item in result.records
            )
            for row in current_rows:
                mr_id = str(
                    row.get("mr_id")
                    or row.get("mr_device_id")
                    or row.get("device_uuid")
                    or ""
                )
                if not mr_id:
                    continue
                reconciliation = reconcile_syslog_ac(
                    self.repository.get_syslog_position_state(mr_id),
                    {
                        **row,
                        "received_at": current.received_at,
                        "device_time": current.device_time,
                    },
                    now=observed_at,
                    stale_after_seconds=max(
                        60.0, float(profile.ac_stale_grace_seconds)
                    ),
                )
                reconciliation_rows.append(
                    reconciliation.to_record(
                        site_id=self.site_id,
                        run_id=run_id,
                        observed_at=observed_at,
                    )
                )
        if delta_rows:
            self.repository.insert_ac_delta_rows(delta_rows)
        if reconciliation_rows:
            self.repository.upsert_position_reconciliations(reconciliation_rows)

    def _restore_processed_snapshot_ids(self, run) -> None:
        values = dict(run.get("summary") or {}).get(
            "ac_last_processed_snapshot_ids"
        )
        self._last_processed_snapshot_id_by_controller = {}
        if not isinstance(values, dict):
            return
        for controller_id, snapshot_id in values.items():
            try:
                self._last_processed_snapshot_id_by_controller[
                    str(controller_id)
                ] = int(snapshot_id)
            except (TypeError, ValueError):
                continue

    def _restore_fleet_ping_targets(
        self,
        run: dict[str, Any],
        profile: GroundUnattendedProfileDTO,
        now: datetime,
    ) -> int:
        recovered: dict[str, tuple[FleetPingTarget, datetime]] = {}
        run_id = str(run["run_id"])
        for train in self.repository.list_train_runs(run_id):
            if not bool(train.get("ping_eligible")):
                continue
            try:
                last_valid_at = datetime.fromisoformat(
                    str(train.get("ac_received_at") or train.get("updated_at") or "")
                )
            except (TypeError, ValueError):
                continue
            if last_valid_at.tzinfo is None:
                last_valid_at = last_valid_at.replace(tzinfo=now.tzinfo)
            elapsed = max(
                0.0,
                (now - last_valid_at.astimezone(now.tzinfo)).total_seconds(),
            )
            if elapsed > profile.ac_stale_grace_seconds:
                continue
            for endpoint in list(train.get("endpoints") or []):
                if not isinstance(endpoint, dict) or not bool(
                    endpoint.get("ping_target_eligible")
                ):
                    continue
                target_ip = str(endpoint.get("management_ip") or "").strip()
                endpoint_code = str(endpoint.get("endpoint") or "").upper()
                if not target_ip or endpoint_code not in {"CT", "CW"}:
                    continue
                target = FleetPingTarget(
                    target_ip=target_ip,
                    train_id=str(train.get("train_id") or ""),
                    train_no=str(train.get("train_no") or ""),
                    mr_id=str(endpoint.get("mr_id") or ""),
                    mr_name=str(endpoint.get("mr_name") or ""),
                    mr_position_code=endpoint_code,
                    device_id=endpoint.get("device_id"),
                    ac_snapshot_id=train.get("ac_snapshot_id"),
                    ac_received_at=str(train.get("ac_received_at") or ""),
                    current_ap_identity=str(
                        train.get("current_ap_identity") or ""
                    ),
                    current_ap_name=str(train.get("current_ap_name") or ""),
                    current_ap_mac=str(train.get("current_ap_mac") or ""),
                    station=str(train.get("station") or ""),
                    section=str(train.get("section") or ""),
                    mileage=str(train.get("mileage") or ""),
                    rssi=train.get("rssi"),
                    same_ap_since=str(train.get("same_ap_since") or ""),
                )
                if target_ip in recovered:
                    self.repository.add_event(
                        run_id=run_id,
                        event_type="ping_target_recovery_duplicate_skipped",
                        severity="warning",
                        train_id=target.train_id,
                        mr_id=target.mr_id,
                        title="重启恢复时跳过重复心跳检测目标",
                        details={"target_ip": target_ip},
                    )
                    continue
                recovered[target_ip] = (target, last_valid_at)
        inventory_targets = self.heartbeat._heartbeat_fleet_targets()
        targets = _merge_heartbeat_targets(
            inventory_targets,
            {address: target for address, (target, _) in recovered.items()},
        )
        # Only AC enrichment has a grace period. Inventory heartbeat targets
        # must never enter this cache or expire with an AC snapshot.
        self._last_valid_ping_targets = {
            address: (target, last_valid_at)
            for address, (target, last_valid_at) in recovered.items()
            if targets.get(address) is target
        }
        self.heartbeat.enrich_targets(list(targets.values()))
        return len(targets)

    def _expire_recovered_ping_targets(
        self,
        run: dict[str, Any],
        profile: GroundUnattendedProfileDTO,
        now: datetime,
    ) -> None:
        for address, (target, last_valid_at) in tuple(
            self._last_valid_ping_targets.items()
        ):
            elapsed = max(
                0.0,
                (now - last_valid_at.astimezone(now.tzinfo)).total_seconds(),
            )
            if elapsed <= profile.ac_stale_grace_seconds:
                continue
            self._last_valid_ping_targets.pop(address, None)
            self.repository.add_event(
                run_id=str(run["run_id"]),
                event_type="ping_target_grace_expired",
                severity="warning",
                train_id=target.train_id,
                mr_id=target.mr_id,
                title="重启恢复的 AC 辅助定位已过期，基础资料心跳检测继续",
                details={
                    "target_ip": address,
                    "grace_seconds": profile.ac_stale_grace_seconds,
                    "recovered_from_restart": True,
                },
            )
        self.heartbeat.enrich_targets(list(_merge_heartbeat_targets(
            self.heartbeat._heartbeat_fleet_targets(),
            {address: target for address, (target, _) in self._last_valid_ping_targets.items()},
        ).values()))

    def _ensure_stop_operation(
        self,
        run: dict[str, Any],
        *,
        archive: bool,
        stop_trigger: str,
        stop_reason: str,
        requested_by: str,
        previous_state: str,
        next_state: str,
        run_state: str | None = None,
        requested_action: str | None = None,
    ) -> dict[str, Any]:
        run_id = str(run["run_id"])
        now = self._now().isoformat(timespec="milliseconds")
        operation_id = f"groundop_{uuid.uuid4().hex}"
        operation, _created = self.repository.create_active_operation_if_absent(
            {
                "operation_id": operation_id,
                "site_id": self.site_id,
                "run_id": run_id,
                "operation_type": "STOP_AND_ARCHIVE" if archive else "STOP",
                "operation_state": "RUNNING",
                "operation_stage": "STOP_REQUESTED",
                "progress_percent": 5,
                "message": stop_reason,
                "stop_trigger": stop_trigger,
                "stop_reason": stop_reason,
                "requested_by": requested_by,
                "request_id": f"groundreq_{uuid.uuid4().hex}",
                "previous_state": previous_state,
                "next_state": next_state,
                "triggered_at": now,
                "started_at": now,
                "updated_at": now,
            },
            run_state=run_state,
            requested_action=requested_action,
        )
        return operation

    @staticmethod
    def _stop_metadata(run: dict[str, Any], archive: bool) -> tuple[str, str, str]:
        action = str(run.get("requested_action") or "")
        if action == "stop_and_archive":
            return "USER_STOP_AND_ARCHIVE", "用户请求停止并归档", "local_user"
        if action == "stop":
            return "USER_NORMAL_STOP", "用户请求正常停止", "local_user"
        if action in {"window_end", "restart_after_window"}:
            return "SCHEDULE_END", "已到达本次运行冻结的计划结束时间", "schedule"
        if action == "disabled":
            return "PROFILE_DISABLED", "无人值守配置已停用", "profile"
        if action == "application_shutdown":
            return "BACKEND_SHUTDOWN", "Backend 退出触发资源静默收口", "backend"
        if action in {"fatal_error", "profile_invalid"}:
            return "FATAL_ERROR", "运行发生致命错误，进入安全收口", "supervisor"
        return (
            "RECOVERY",
            "恢复流程发现未完成运行并继续安全收口",
            "supervisor_recovery",
        )

    @staticmethod
    def _operation_is_user_stop(operation: dict[str, Any]) -> bool:
        trigger = str(operation.get("stop_trigger") or "").upper()
        if trigger in {"USER_NORMAL_STOP", "USER_STOP_AND_ARCHIVE"}:
            return True
        if str(operation.get("requested_by") or "") == "local_user":
            return True
        if trigger not in {"", "UNKNOWN"}:
            return False
        if str(operation.get("operation_type") or "").upper() == "STOP_AND_ARCHIVE":
            return True
        if (
            str(operation.get("operation_state") or "").upper() == "PENDING"
            or str(operation.get("operation_stage") or "").upper()
            == "STOP_REQUESTED"
        ):
            return True
        message = str(operation.get("message") or "")
        return "正常停止请求" in message or "停止并归档请求" in message

    def _finalize_run(self, run, *, archive: bool) -> None:
        run_id = str(run["run_id"])
        operation = self.repository.latest_operation(
            run_id=run_id, active_only=True
        )
        latest_operation = self.repository.latest_operation(run_id=run_id)
        if (
            operation is None
            and latest_operation is not None
            and latest_operation.get("operation_state") == "FAILED"
        ):
            return
        if operation is None:
            stop_trigger, stop_reason, requested_by = self._stop_metadata(run, archive)
            operation = self._ensure_stop_operation(
                run,
                archive=archive,
                stop_trigger=stop_trigger,
                stop_reason=stop_reason,
                requested_by=requested_by,
                previous_state=str(run.get("state") or ""),
                next_state="FINALIZING",
            )
        operation_id = str(operation["operation_id"])
        component_failures: list[dict[str, Any]] = [
            dict(item)
            for item in list(
                dict(operation.get("result_summary") or {}).get("stop_failures")
                or []
            )
            if isinstance(item, dict)
        ]
        deep_cleanup_pending = False
        self._operation_progress(
            operation_id,
            stage="STOPPING_DEEP_COLLECTION",
            percent=15,
            message="正在安全结束深度采集任务",
        )
        self.repository.update_run(run_id, state="FINALIZING")
        if self.deep_scheduler is not None:
            active_profile = self._active_profile or self.repository.get_profile()
            self.deep_scheduler.stop_all(
                run_id,
                reason=str(operation.get("stop_trigger") or "recovery").lower(),
                max_finalizing_mrs=active_profile.max_finalizing_mrs,
            )
            self.deep_scheduler.tick(
                run_id,
                active_profile,
                self.repository.list_train_runs(run_id),
                paused=True,
            )
            if self.deep_scheduler.has_active_automated():
                active_ids_provider = getattr(
                    self.deep_scheduler,
                    "active_automated_operation_ids",
                    None,
                )
                active_ids = (
                    list(active_ids_provider())
                    if callable(active_ids_provider)
                    else []
                )
                operation_summary = dict(operation.get("result_summary") or {})
                timeout_seconds = float(
                    operation_summary.get("deep_collection_stop_timeout_seconds")
                    or 0.0
                )
                if timeout_seconds <= 0:
                    finalizing_limit = max(1, int(active_profile.max_finalizing_mrs))
                    operation_count = max(1, len(active_ids))
                    waves = (operation_count + finalizing_limit - 1) // finalizing_limit
                    timeout_seconds = max(
                        _DEEP_STOP_TIMEOUT_SECONDS,
                        waves * _ONLINE_MR_STOP_BUDGET_SECONDS
                        + _DEEP_STOP_MARGIN_SECONDS,
                    )
                    self._operation_progress(
                        operation_id,
                        stage="STOPPING_DEEP_COLLECTION",
                        percent=15,
                        message="正在安全结束深度采集任务",
                        result={
                            "deep_collection_stop_state": "STARTED",
                            "deep_collection_stop_timeout_seconds": timeout_seconds,
                            "active_operation_ids": active_ids,
                        },
                    )
                try:
                    started_at = datetime.fromisoformat(
                        str(
                            operation.get("triggered_at")
                            or operation.get("started_at")
                            or ""
                        )
                    )
                    if started_at.tzinfo is None:
                        started_at = started_at.replace(tzinfo=self._now().tzinfo)
                    elapsed = max(
                        0.0,
                        (self._now() - started_at.astimezone(self._now().tzinfo)).total_seconds(),
                    )
                except (TypeError, ValueError):
                    elapsed = 0.0
                if elapsed < timeout_seconds:
                    return
                component_failures.append(
                    {
                        "component": "deep_collection",
                        "code": "DEEP_COLLECTION_STOP_TIMEOUT",
                        "message": "深度采集任务未在停止预算内终结",
                        "state": "TIMED_OUT",
                        "timeout_seconds": timeout_seconds,
                        "active_operation_ids": active_ids,
                    }
                )
                self._operation_progress(
                    operation_id,
                    stage="STOPPING_DEEP_COLLECTION",
                    percent=20,
                    message="深度采集停止超时，继续收口 AC、心跳检测与 Syslog",
                    result={
                        "deep_collection_stop_state": "TIMED_OUT",
                        "active_operation_ids": active_ids,
                    },
                )
                force_stop_all = getattr(
                    self.deep_scheduler, "force_stop_all", None
                )
                force_requested_ids = (
                    list(
                        force_stop_all(
                            run_id,
                            reason="normal_stop_deadline_exceeded",
                        )
                    )
                    if callable(force_stop_all)
                    else []
                )
                deep_cleanup_pending = self.deep_scheduler.has_active_automated()
                if deep_cleanup_pending:
                    self._operation_progress(
                        operation_id,
                        stage="FORCE_STOPPING_DEEP_COLLECTION",
                        percent=21,
                        message="深度采集正常停止超时，正在受控强制停止；其余组件继续收口",
                        result={
                            "deep_collection_stop_state": "FORCE_STOPPING",
                            "force_stop_requested_ids": force_requested_ids,
                        },
                    )
            else:
                self._operation_progress(
                    operation_id,
                    stage="STOPPING_DEEP_COLLECTION",
                    percent=20,
                    message="深度采集任务已停止",
                    result={"deep_collection_stop_state": "COMPLETED"},
                )
        else:
            self._operation_progress(
                operation_id,
                stage="STOPPING_DEEP_COLLECTION",
                percent=20,
                message="当前运行没有深度采集调度器",
                result={"deep_collection_stop_state": "SKIPPED"},
            )
        self._operation_progress(
            operation_id,
            stage="STOPPING_AC_POLLER",
            percent=22,
            message="正在停止 AC 常驻轮询",
        )
        ac_resident_service = getattr(self, "ac_resident_service", None)
        if ac_resident_service is not None:
            ac_stop = ac_resident_service.request_stop_run(
                site_name=self.site_id,
                run_id=run_id,
                timeout_seconds=25.0,
            )
            if not ac_stop.success:
                component_failures.append(
                    {
                        "component": "ac_resident_poller",
                        "code": "AC_POLLER_STOP_TIMEOUT",
                        "message": "AC 常驻轮询未在停止预算内退出",
                        "state": "TIMED_OUT",
                        "ac_pollers": list(ac_stop.pollers),
                    }
                )
                self._operation_progress(
                    operation_id,
                    stage="STOPPING_AC_POLLER",
                    percent=24,
                    message="AC 常驻轮询停止超时，继续收口心跳检测与 Syslog",
                    result={
                        "ac_resident_stop_state": "TIMED_OUT",
                        "ac_pollers": list(ac_stop.pollers),
                    },
                )
            else:
                self._operation_progress(
                    operation_id,
                    stage="STOPPING_AC_POLLER",
                    percent=24,
                    message=(
                        "AC 常驻轮询已处于停止状态"
                        if not ac_stop.pollers
                        else "AC 常驻轮询已停止"
                    ),
                    result={
                        "ac_resident_stop_state": (
                            "ALREADY_STOPPED" if not ac_stop.pollers else "COMPLETED"
                        ),
                        "ac_pollers": list(ac_stop.pollers),
                    },
                )
        else:
            self._operation_progress(
                operation_id,
                stage="STOPPING_AC_POLLER",
                percent=24,
                message="当前运行没有 AC 常驻轮询服务",
                result={"ac_resident_stop_state": "SKIPPED"},
            )
        if self.deep_scheduler is not None and not deep_cleanup_pending:
            for train in self.repository.list_train_runs(run_id):
                if train.get("coverage_status") not in {"COLLECTING", "WAITING"}:
                    continue
                self.repository.update_train_run(
                    run_id,
                    str(train["train_id"]),
                    coverage_status="PARTIAL",
                    failure_reason=str(train.get("failure_reason") or "")
                    or "运行停止时本轮深度采集未覆盖全部可用 MR",
                    operations_json={},
                )
        self._operation_progress(
            operation_id,
            stage="STOPPING_PING",
            percent=25,
            message="常驻心跳继续运行",
        )
        ping_result = {"success": True, "state": "RESIDENT"}
        self._operation_progress(
            operation_id,
            stage="STOPPING_SYSLOG",
            percent=40,
            message="正在停止 Syslog UDP 接收",
            result={
                "ping_stop_state": (
                    "COMPLETED"
                    if bool(ping_result.get("success"))
                    else "TIMED_OUT"
                ),
                "ping": ping_result,
            },
        )
        # Raw metadata and compression are drained after the writer thread;
        # the old five-second default turned a healthy slow-disk drain into a
        # permanent failed stop/archive result.
        syslog_result = self.syslog_receiver.stop(
            timeout_seconds=_SYSLOG_STOP_TIMEOUT_SECONDS
        )
        if not bool(syslog_result.get("success")):
            deferred = bool(syslog_result.get("projection_deferred_count") and syslog_result.get("data_complete")
                            and not syslog_result.get("alive_thread_names"))
            ingress_pending = bool(
                not syslog_result.get("alive_thread_names")
                and (syslog_result.get("ingress_spool_bytes")
                     or syslog_result.get("ingress_spool_state") == "RECOVERY_REQUIRED")
            )
            if ingress_pending:
                code = "SYSLOG_INGRESS_RECOVERY_REQUIRED"
                message = "Syslog 入口暂存尚未确认，已保留供恢复，未完成归档"
            elif deferred:
                code = "SYSLOG_PROJECTION_DEFERRED"
                message = "Syslog 原始记录已保存，部分结构化解析待恢复，未完成归档"
            else:
                code = "SYSLOG_STOP_TIMEOUT"
                message = "Syslog 接收线程或队列未能安全停止"
            stop_state = "FAILED" if deferred or ingress_pending else "TIMED_OUT"
            component_failures.append(
                {"component": "syslog", "code": code, "message": message, "state": stop_state}
            )
            self._operation_progress(
                operation_id,
                stage="STOPPING_SYSLOG",
                percent=45,
                message=message,
                result={
                    "syslog_stop_state": "INGRESS_RECOVERY_REQUIRED" if ingress_pending else "PROJECTION_DEFERRED" if deferred else stop_state,
                    "ping": ping_result,
                    "syslog": syslog_result,
                },
            )
        else:
            self._operation_progress(
                operation_id,
                stage="FLUSHING_QUEUE",
                percent=50,
                message="Syslog 接收队列已清空",
                result={
                    "syslog_stop_state": "COMPLETED",
                    "ping": ping_result,
                    "syslog": syslog_result,
                },
            )
        active_dir = self.paths.ground_unattended_active_dir(self.site_id, str(run["run_date"]))
        if syslog_result.get("data_complete") is False or pending_ingress_evidence(active_dir, run_id):
            component_failures.append({
                "component": "syslog",
                "code": "SYSLOG_RAW_INCOMPLETE",
                "message": "Syslog 原始接收记录存在缺口，不能报告完整归档",
                "state": "FAILED",
            })
        self._operation_progress(
            operation_id,
            stage="CLOSING_FILES",
            percent=55,
            message="正在核对原始文件关闭状态",
        )
        recovered_file_count = 0
        if bool(ping_result.get("success")) and bool(syslog_result.get("success")):
            recovered_file_count = recover_raw_files(
                active_dir=self.paths.ground_unattended_active_dir(
                    self.site_id, str(run["run_date"])
                ),
                repository=self.repository,
                run_id=run_id,
            )
        open_files = self.repository.list_open_raw_files(run_id)
        if open_files:
            component_failures.append(
                {
                    "component": "raw_files",
                    "code": "RAW_FILES_STILL_OPEN",
                    "message": "仍有原始文件处于 OPEN 状态",
                    "state": "FAILED",
                    "open_file_ids": [
                        str(row.get("file_id") or "") for row in open_files
                    ],
                }
            )
        ended_at = self._now().isoformat(timespec="milliseconds")
        session = (
            self.repository.latest_open_run_session(run_id)
            if not self._run_session_id
            else None
        )
        session_id = self._run_session_id or str((session or {}).get("session_id") or "")
        if session_id:
            self.repository.close_run_session(
                session_id,
                ended_at=ended_at,
                stop_reason=str(operation.get("stop_reason") or ""),
            )
        result_summary: dict[str, Any] = dict(
            (self.repository.get_operation(operation_id) or {}).get(
                "result_summary"
            )
            or {}
        )
        unique_failures: list[dict[str, Any]] = []
        seen_failures: set[tuple[str, str]] = set()
        for failure in component_failures:
            key = (str(failure.get("component") or ""), str(failure.get("code") or ""))
            if key in seen_failures:
                continue
            seen_failures.add(key)
            unique_failures.append(failure)
        component_failures = unique_failures
        result_summary.update({
            "run_id": run_id,
            "ping_sample_count": max(
                int(result_summary.get("ping_sample_count") or 0),
                int(ping_result.get("sample_count") or 0),
            ),
            "syslog_record_count": max(
                int(result_summary.get("syslog_record_count") or 0),
                int(syslog_result.get("received_count") or 0),
            ),
            "closed_file_count": max(
                int(result_summary.get("closed_file_count") or 0),
                int(syslog_result.get("closed_file_count") or 0)
                + int(ping_result.get("closed_file_count") or 0)
                + recovered_file_count,
            ),
            "queue_dropped_count": max(
                int(result_summary.get("queue_dropped_count") or 0),
                int(syslog_result.get("dropped_count") or 0),
            ),
            "unarchived_file_count": self.repository.count_unarchived_raw_files(
                run_id
            ),
            "udp_port_released": bool(
                syslog_result.get("udp_port_released")
            ),
            "fping_processes_exited": bool(
                ping_result.get("fping_processes_exited")
            ),
            "stop_failures": component_failures,
        })
        self._operation_progress(
            operation_id,
            stage="FINALIZING",
            percent=60,
            message="正在保存运行汇总",
            result=result_summary,
        )
        if deep_cleanup_pending:
            self._operation_progress(
                operation_id,
                stage="WAITING_DEEP_COLLECTION_TERMINAL",
                percent=90,
                message="心跳检测、Syslog 与 AC 已收口，等待深度采集映射进入终态",
                result={
                    "deep_collection_stop_state": "FORCE_STOPPING",
                    "stop_failures": component_failures,
                },
            )
            return
        should_archive = archive and not component_failures
        self.repository.update_run(
            run_id,
            state="ARCHIVING" if should_archive else "COMPLETED",
            actual_ended_at=ended_at,
            ping_sample_count=max(
                int(run.get("ping_sample_count") or 0),
                int(result_summary.get("ping_sample_count") or 0),
                int(ping_result.get("sample_count") or 0),
            ),
            error_code=(
                str(component_failures[0]["code"]) if component_failures else ""
            ),
            error_message=(
                str(component_failures[0]["message"])
                if component_failures
                else ""
            ),
        )
        archive_result = None
        if should_archive:
            archive_result = self.archive_service.archive_run(
                run_id,
                self._active_profile or self.repository.get_profile(),
                progress_callback=lambda stage, percent, message, details: (
                    self._operation_progress(
                        operation_id,
                        stage=stage,
                        percent=percent,
                        message=message,
                        result=details,
                    )
                ),
            )
            self.repository.update_run(
                run_id,
                state="COMPLETED",
                error_code=""
                if archive_result.success
                else "GROUND_UNATTENDED_ARCHIVE_FAILED",
                error_message="" if archive_result.success else archive_result.message,
            )
            archive_row = self.repository.get_archive(archive_result.archive_id) or {}
            result_summary.update(
                {
                    "archive_id": archive_result.archive_id,
                    "archive_status": str(
                        archive_row.get("archive_status") or ""
                    ),
                    "archive_relative_path": str(
                        archive_row.get("relative_path") or ""
                    ),
                    "archive_size_bytes": int(
                        archive_row.get("archive_size_bytes") or 0
                    ),
                    "archive_sha256": str(archive_row.get("sha256") or ""),
                    "active_cleanup_pending": bool(
                        archive_result.active_cleanup_pending
                    ),
                }
            )
            if archive_result.ownership_conflict:
                result_summary["archive_ownership_conflict"] = {
                    "run_ids": list(archive_result.conflicting_run_ids),
                    "more_runs": archive_result.more_conflicting_runs,
                }
            operation_completed_at = self._now().isoformat(
                timespec="milliseconds"
            )
            if not archive_result.success:
                self.repository.update_operation(
                    operation_id,
                    operation_state="FAILED",
                    operation_stage="FAILED",
                    progress_percent=100,
                    message=archive_result.message,
                    completed_at=operation_completed_at,
                    failure_code="GROUND_UNATTENDED_ARCHIVE_FAILED",
                    failure_reason=archive_result.message,
                    result_summary=result_summary,
                )
            else:
                self.repository.update_operation(
                    operation_id,
                    operation_state="COMPLETED",
                    operation_stage="COMPLETED",
                    progress_percent=100,
                    message="停止并归档完成",
                    completed_at=operation_completed_at,
                    failure_code="",
                    failure_reason="",
                    result_summary=result_summary,
                )
        elif component_failures:
            failure_reason = "；".join(
                str(item["message"]) for item in component_failures
            )
            self.repository.update_operation(
                operation_id,
                operation_state="FAILED",
                operation_stage="FAILED",
                progress_percent=100,
                message="停止流程以降级状态结束，所有可继续组件均已收口",
                completed_at=ended_at,
                failure_code=str(component_failures[0]["code"]),
                failure_reason=failure_reason,
                result_summary=result_summary,
            )
        else:
            self.repository.update_operation(
                operation_id,
                operation_state="COMPLETED",
                operation_stage="COMPLETED",
                progress_percent=100,
                message="正常停止完成。本次运行未执行归档。",
                completed_at=ended_at,
                failure_code="",
                failure_reason="",
                result_summary=result_summary,
            )
        self.repository.add_event(
            run_id=run_id,
            event_type="run_completed",
            severity=(
                "warning"
                if component_failures
                or (archive_result is not None and not archive_result.success)
                else "info"
            ),
            title="地面无人值守运行已停止",
            message=(
                "；".join(str(item["message"]) for item in component_failures)
                if component_failures
                else archive_result.message if archive_result else ""
            ),
            details={
                "operation_id": operation_id,
                "session_id": session_id,
                "event_source": "ground_supervisor",
                "stop_trigger": str(operation.get("stop_trigger") or "UNKNOWN"),
                "stop_failures": component_failures,
            },
            ts=ended_at,
        )
        self._active_profile = None
        self._manual_start = False
        self._run_session_id = ""
        self._arp_startup_session_id = ""
        self._last_valid_ping_targets = {}
        self._last_processed_snapshot_id_by_controller = {}
        self._syslog_recovery_pending = False
        self._retry_pending_archives(exclude_run_id=run_id)


    def _operation_progress(
        self,
        operation_id: str,
        *,
        stage: str,
        percent: int,
        message: str,
        result: dict[str, Any] | None = None,
    ) -> None:
        current = self.repository.get_operation(operation_id) or {}
        summary = dict(current.get("result_summary") or {})
        summary.update(result or {})
        self.repository.update_operation(
            operation_id,
            operation_state="RUNNING",
            operation_stage=stage,
            progress_percent=percent,
            message=message,
            result_summary=summary,
        )

    def _fail_operation(
        self,
        operation_id: str,
        run_id: str,
        *,
        code: str,
        message: str,
        result: dict[str, Any],
    ) -> None:
        completed_at = self._now().isoformat(timespec="milliseconds")
        self.repository.update_operation(
            operation_id,
            operation_state="FAILED",
            operation_stage="FAILED",
            progress_percent=100,
            message=message,
            completed_at=completed_at,
            failure_code=code,
            failure_reason=message,
            result_summary=result,
        )
        self.repository.update_run(
            run_id,
            state="ERROR",
            error_code=code,
            error_message=message,
        )
        self.repository.add_event(
            run_id=run_id,
            event_type="stop_failed",
            severity="error",
            title="无人值守停止流程失败",
            message=message,
            details={"operation_id": operation_id, "code": code, **result},
        )

    def _shutdown_active_run(
        self,
        *,
        shutdown_reason: str,
        success: bool,
        started_at: str,
        raw_drain: dict[str, Any],
        raw_queue_before: int,
        parser_queue_before: int,
        elapsed_ms: float,
    ) -> None:
        run = self.repository.get_active_run()
        if run is None:
            return
        restart = shutdown_reason in {"scheduled_restart", "manual_restart"}
        self.repository.add_event(
            run_id=str(run["run_id"]),
            event_type="backend_shutdown_quiesced" if success else "backend_shutdown_drain_failed",
            severity="info" if success else "error",
            title=(
                "应用重启造成无人值守采集间隔"
                if restart else "Backend 退出，保留无人值守运行供恢复"
            ),
            message=(
                "已停止本进程采集并保存检查点。" if success else "Syslog 未完成安全排空。"
            ),
            ts=started_at,
            details={
                "stop_trigger": {
                    "scheduled_restart": "SCHEDULED_RESTART",
                    "manual_restart": "MANUAL_RESTART",
                }.get(shutdown_reason, "BACKEND_SHUTDOWN"),
                "previous_state": str(run.get("state") or ""),
                "next_state": str(run.get("state") or ""),
                "scheduled_end_at": str(run.get("scheduled_end_at") or ""),
                "triggered_at": started_at,
                "raw_queue_before": raw_queue_before,
                "parser_queue_before": parser_queue_before,
                "raw_drain": raw_drain,
                "duration_ms": elapsed_ms,
            },
        )

    def _start_syslog(
        self, run: dict[str, Any], profile: GroundUnattendedProfileDTO
    ) -> None:
        if not profile.enabled:
            if self.syslog_receiver.running:
                self.syslog_receiver.stop()
            self._syslog_auto_start_state = False
            return
        try:
            self._storage_detection, self._storage_io_profile = detect_storage_profile(
                self.paths.data_root,
                mode=profile.storage_io_profile,
            )
            self.syslog_receiver.start(
                run_id=str(run["run_id"]),
                run_date=str(run["run_date"]),
                active_dir=self.paths.ground_unattended_active_dir(
                    self.site_id, str(run["run_date"])
                ),
                listen_host=profile.syslog_server_ip,
                listen_port=profile.syslog_server_port,
                tcp_enabled=(
                    profile.syslog_transport == "TCP"
                    or os.environ.get("NETCONSOLE_GROUND_SYSLOG_TCP") == "1"
                ),
                queue_capacity=profile.udp_queue_capacity,
                ingress_spool_budget_kib=os.environ.get(INGRESS_SPOOL_ENV),
                ingress_spool_reserve_bytes=int(profile.storage_critical_free_gb * 1024**3),
                flush_records=profile.raw_flush_record_count,
                flush_interval_seconds=profile.raw_flush_interval_seconds,
                event_batch_size=profile.event_batch_size,
                event_batch_interval_seconds=profile.event_batch_interval_seconds,
                storage_profile=self._storage_io_profile,
            )
            self._syslog_auto_start_state = True
            self.syslog_receiver.refresh_ap_identity()
            replay = getattr(self.syslog_receiver, "replay_pending_events", None)
            if callable(replay):
                try:
                    replay_result = dict(replay(max_records=5_000) or {})
                except Exception as replay_exc:
                    self.repository.add_health_event(
                        run_id=str(run["run_id"]),
                        component="syslog_recovery",
                        severity="warning",
                        code="SYSLOG_RAW_REPLAY_FAILED",
                        message=f"{replay_exc.__class__.__name__}: {replay_exc}",
                    )
                else:
                    self._syslog_recovery_pending = bool(
                        int(replay_result.get("files_pending") or 0)
                    )
                    if int(replay_result.get("records_processed") or 0):
                        self.repository.add_event(
                            run_id=str(run["run_id"]),
                            event_type="syslog_raw_recovery_replayed",
                            title="已从原始 Syslog 恢复结构化 WMESH 事件",
                            details=replay_result,
                        )
        except Exception as exc:
            self.repository.add_health_event(
                run_id=str(run["run_id"]),
                component="udp_receiver",
                severity="error",
                code="UDP_LISTEN_START_FAILED",
                message=f"{exc.__class__.__name__}: {exc}",
                details={
                    "listen_host": profile.syslog_server_ip,
                    "listen_port": profile.syslog_server_port,
                },
            )
            raise

    def _schedule_config_checks(
        self,
        run: dict[str, Any],
        profile: GroundUnattendedProfileDTO,
        targets: dict[str, FleetPingTarget],
        *, inventory_snapshot=None,
    ) -> None:
        target_ip = str(profile.syslog_server_ip or "").strip()
        if not target_ip:
            return
        live = {
            str(row.get("mr_id") or ""): row
            for row in self.fleet_ping.target_summaries()
        }
        with getattr(self, "_lock", threading.RLock()):
            manual = dict(self._manual_config_checks)
            self._manual_config_checks.clear()
            manual_task_ids = dict(getattr(self, "_manual_config_task_ids", {}))
            getattr(self, "_manual_config_task_ids", {}).clear()
            queued = list(getattr(self, "_manual_syslog_queue", []))
            queued_keys = {
                (str(item.get("op") or ""), str(item.get("device_uuid") or "*"))
                for item in queued
            }
            for key, task_id in manual_task_ids.items():
                if ("JOIN", key) in queued_keys:
                    manual.pop(key, None)
            for item in queued:
                key = str(item.get("device_uuid") or "*")
                if str(item.get("op") or "") == "EXIT":
                    getattr(self, "_manual_syslog_exits", set()).discard(key)
                    getattr(self, "_manual_syslog_exit_task_ids", {}).pop(key, None)
        inventory_snapshot = inventory_snapshot or self.repository.inventory_snapshot()
        policies = {
            str(row["train_id"]): row
            for row in inventory_snapshot.inventory()
        }
        endpoints = {
            target.mr_id: target for target in targets.values() if target.mr_id
        }
        queued_devices = {
            str(item.get("device_uuid") or "").strip()
            for item in queued
            if str(item.get("device_uuid") or "").strip()
            and str(item.get("device_uuid") or "").strip() != "*"
        }
        queued_wildcard = any(
            str(item.get("device_uuid") or "").strip() == "*"
            for item in queued
        )
        if "*" in manual:
            for device_uuid in endpoints:
                manual.setdefault(device_uuid, manual["*"])
        if manual or queued_devices or queued_wildcard:
            # Explicit operator checks may run before an AC snapshot exists.
            # Use the persisted heartbeat inventory as the identity source while
            # keeping automatic checks bounded by AC eligibility below.
            inventory_targets = self.heartbeat._heartbeat_fleet_targets(snapshot=inventory_snapshot)
            for target in inventory_targets.values():
                if "*" in manual:
                    manual.setdefault(target.mr_id, manual["*"])
                if (
                    target.mr_id in manual
                    or target.mr_id in queued_devices
                    or "*" in manual
                    or queued_wildcard
                ):
                    endpoints.setdefault(target.mr_id, target)
        # Expand wildcard manual operations against the same persisted device
        # inventory, preserving submission order across JOIN and EXIT requests.
        for item in queued:
            if (
                str(item.get("device_uuid") or "") == "*"
                and not item.get("expanded_devices")
            ):
                item["expanded_devices"] = sorted(endpoints)
        with getattr(self, "_lock", threading.RLock()):
            queue = getattr(self, "_manual_syslog_queue", [])
            blocked_devices: set[str] = set()
            for item in tuple(queue):
                op = str(item.get("op") or "JOIN")
                task_id = str(item.get("task_id") or "")
                devices = item.get("expanded_devices") or [str(item.get("device_uuid") or "")]
                remaining: list[str] = []
                task_in_flight = bool(
                    task_id
                    and (
                        any(
                            str(meta.get("task_id") or "") == task_id
                            for meta in self._config_future_meta.values()
                        )
                        or int(
                            (self._syslog_task_progress.get(task_id) or {}).get(
                                "in_flight", 0
                            )
                        ) > 0
                    )
                )
                for device_uuid in devices:
                    if task_in_flight:
                        remaining.append(device_uuid)
                        continue
                    if device_uuid in blocked_devices or device_uuid in self._config_futures:
                        remaining.append(device_uuid)
                        continue
                    if device_uuid not in endpoints:
                        remaining.append(device_uuid)
                        continue
                    target = endpoints[device_uuid]
                    common = {
                        "run_id": str(run["run_id"]),
                        "run_date": str(run["run_date"]),
                        "device_uuid": device_uuid,
                        "target_ip": target_ip,
                        "target_port": profile.syslog_server_port,
                    }
                    if op == "EXIT":
                        function = self.config_service.exit
                        kwargs = common
                    else:
                        function = self.config_service.check
                        kwargs = {
                            **common,
                            "syslog_transport": str(item.get("syslog_transport") or profile.syslog_transport),
                            "boot_tolerance_seconds": profile.boot_time_tolerance_seconds,
                            "repair_enabled": bool(item.get("repair_enabled", True)),
                            "allow_target_port_change": bool(item.get("allow_target_port_change", False)),
                        }
                    self._config_futures[device_uuid] = self._config_executor.submit(
                        function,
                        **self._config_kwargs_with_progress(
                            function, kwargs, str(item.get("task_id") or ""), device_uuid, op
                        ),
                    )
                    self._config_future_meta[device_uuid] = {
                        "task_id": str(item.get("task_id") or ""),
                        "operation": op,
                    }
                    progress = self._syslog_task_progress.get(task_id)
                    if progress is not None:
                        progress.setdefault("in_flight", 0)
                        progress["in_flight"] += 1
                        task_in_flight = True
                    blocked_devices.add(device_uuid)
                if remaining:
                    item["expanded_devices"] = remaining
                else:
                    queue.remove(item)
                blocked_devices.update(devices)
        now = self._now()
        ordered = sorted(
            endpoints.items(),
            key=lambda item: (
                0 if policies.get(item[1].train_id, {}).get("priority") else 1,
                -int(
                    policies.get(item[1].train_id, {}).get("scheduling_priority")
                    or 0
                ),
                item[1].train_no,
                item[0],
            ),
        )
        for device_uuid, target in ordered:
            if device_uuid in self._config_futures:
                continue
            if device_uuid not in manual and not profile.boot_check_auto_start_enabled:
                continue
            if (
                device_uuid not in manual
                and int((live.get(device_uuid) or {}).get("success_count") or 0) <= 0
            ):
                continue
            latest = self.repository.latest_syslog_config_audit(device_uuid)
            if device_uuid not in manual and latest:
                checked_at = self._parse_datetime(str(latest.get("checked_at") or ""))
                if (
                    checked_at
                    and (now - checked_at).total_seconds()
                    < profile.config_check_cooldown_seconds
                ):
                    continue
            check_function = self.config_service.check
            manual_options = manual.get(device_uuid)
            syslog_transport = profile.syslog_transport
            if manual_options is not None:
                syslog_transport = (
                    manual_options[2] if len(manual_options) > 2 else "UDP"
                )
            check_kwargs = {
                "run_id": str(run["run_id"]),
                "run_date": str(run["run_date"]),
                "device_uuid": device_uuid,
                "target_ip": target_ip,
                "target_port": profile.syslog_server_port,
                "syslog_transport": syslog_transport,
                "boot_tolerance_seconds": profile.boot_time_tolerance_seconds,
                "repair_enabled": (
                    bool(manual[device_uuid][1])
                    if device_uuid in manual
                    else bool(
                        profile.boot_check_auto_start_enabled
                        and profile.syslog_auto_repair_enabled
                    )
                ),
                "allow_target_port_change": (
                    bool(manual[device_uuid][0])
                    if device_uuid in manual
                    else False
                ),
            }
            self._config_futures[device_uuid] = self._config_executor.submit(
                check_function,
                **self._config_kwargs_with_progress(
                    check_function,
                    check_kwargs,
                    manual_task_ids.get(device_uuid) or manual_task_ids.get("*") or "",
                    device_uuid,
                    "JOIN",
                ),
            )
            task_id = manual_task_ids.get(device_uuid) or manual_task_ids.get("*")
            if task_id:
                self._config_future_meta[device_uuid] = {"task_id": task_id}

        with getattr(self, "_lock", threading.RLock()):
            exits = set(getattr(self, "_manual_syslog_exits", set()))
            exit_task_ids = dict(getattr(self, "_manual_syslog_exit_task_ids", {}))
            getattr(self, "_manual_syslog_exit_task_ids", {}).clear()
        if exits:
            inventory_targets = self.heartbeat._heartbeat_fleet_targets()
            for target in inventory_targets.values():
                if target.mr_id in exits or "*" in exits:
                    endpoints.setdefault(target.mr_id, target)
        if exits:
            if "*" in exits:
                exits.update(endpoints)
                with getattr(self, "_lock", threading.RLock()):
                    getattr(self, "_manual_syslog_exits", set()).discard("*")
            for device_uuid in sorted(exits):
                if device_uuid in self._config_futures or device_uuid not in endpoints:
                    continue
                target = endpoints[device_uuid]
                exit_function = self.config_service.exit
                exit_kwargs = {
                    "run_id": str(run["run_id"]),
                    "run_date": str(run["run_date"]),
                    "device_uuid": device_uuid,
                    "target_ip": target_ip,
                    "target_port": profile.syslog_server_port,
                }
                self._config_futures[device_uuid] = self._config_executor.submit(
                    exit_function,
                    **self._config_kwargs_with_progress(
                        exit_function,
                        exit_kwargs,
                        exit_task_ids.get(device_uuid) or exit_task_ids.get("*") or "",
                        device_uuid,
                        "EXIT",
                    ),
                )
                task_id = exit_task_ids.get(device_uuid) or exit_task_ids.get("*")
                if task_id:
                    self._config_future_meta[device_uuid] = {"task_id": task_id}
                with getattr(self, "_lock", threading.RLock()):
                    getattr(self, "_manual_syslog_exits", set()).discard(device_uuid)

    def _config_kwargs_with_progress(
        self,
        function: Callable[..., Any],
        kwargs: dict[str, Any],
        task_id: str,
        device_uuid: str,
        operation: str,
    ) -> dict[str, Any]:
        if not task_id:
            return kwargs
        try:
            supports_progress = "progress_callback" in inspect.signature(function).parameters
        except (TypeError, ValueError):
            supports_progress = False
        if not supports_progress:
            return kwargs
        result = dict(kwargs)
        result["progress_callback"] = lambda stage, message: self._record_syslog_stage(
            task_id, device_uuid, operation, str(stage), str(message)
        )
        return result

    def _record_syslog_stage(
        self,
        task_id: str,
        device_uuid: str,
        operation: str,
        stage: str,
        message: str,
    ) -> None:
        progress = self._syslog_task_progress.get(task_id)
        if progress is not None:
            progress.setdefault("stages", {})[device_uuid] = stage
            if not progress.get("started"):
                progress["started"] = True
                self._record_syslog_task_event(
                    task_id,
                    "state",
                    {
                        "state": TaskState.RUNNING.value,
                        "current": progress.get("current", 0),
                        "total": progress.get("total", 0),
                        "stage": stage,
                        "message": message,
                    },
                )
        self._record_syslog_task_event(
            task_id,
            "progress",
            {
                "event": "DEVICE_STAGE",
                "device_uuid": device_uuid,
                "operation": operation,
                "stage": stage,
                "status": stage,
                "message": message,
            },
        )

    def _collect_config_checks(self) -> None:
        for device_uuid, future in tuple(self._config_futures.items()):
            if not future.done():
                continue
            self._config_futures.pop(device_uuid, None)
            meta = self._config_future_meta.pop(device_uuid, {})
            try:
                result = future.result()
                succeeded = True
            except Exception as exc:
                # Service 已持久化结构化失败审计，Supervisor 继续调度其他 MR。
                result = {}
                succeeded = False
                error_message = str(exc)
            else:
                error_message = ""
            task_id = str(meta.get("task_id") or "")
            progress = self._syslog_task_progress.get(task_id)
            if not task_id or progress is None:
                continue
            progress["in_flight"] = max(0, int(progress.get("in_flight", 1)) - 1)
            raw_status = str(
                getattr(result, "config_status", "")
                or (result.get("status", "") if isinstance(result, dict) else "")
            ).upper()
            status = "CANCELLED" if future.cancelled() else {
                "CONFIG_SENT": "CONFIGURED",
                "CONFIG_REPAIRED": "CONFIGURED",
                "CONFIG_PRESENT": "ALREADY_CONFIGURED",
                "TARGET_PORT_CONFLICT": "CONFIG_CONFLICT",
                "CONFIG_VERIFY_FAILED": "FAILED",
                "CONFIG_FAILED": "FAILED",
                "EXITED": "CONFIGURED",
                "EXIT_VERIFY_FAILED": "FAILED",
                "EXIT_FAILED": "FAILED",
                }.get(raw_status, "FAILED" if not succeeded else "CONFIGURED")
            audit_id = str(getattr(result, "audit_id", "") or (result.get("audit_id", "") if isinstance(result, dict) else ""))
            self._append_syslog_task_result(task_id, progress, device_uuid, status, audit_id)
            if progress["results"]:
                progress["results"][-1].update({
                    "error_code": raw_status if status == "FAILED" else "",
                    "error_message": error_message if not future.cancelled() else "",
                })
            self._record_syslog_task_event(task_id, "progress", {
                "current": progress["current"],
                "total": progress["total"],
                "stage": "FAILED" if status == "FAILED" else "COMPLETED",
                "message": status,
                "device_result": {
                    "device_uuid": device_uuid,
                    "operation": str(meta.get("operation") or "JOIN"),
                    "status": status,
                    "audit_id": audit_id,
                    "error": error_message if not future.cancelled() else "",
                },
            })
            if (
                progress["current"] >= progress["total"]
                and int(progress.get("in_flight", 0)) <= 0
            ):
                cancelled = task_id in self._cancelled_syslog_tasks
                self._finish_syslog_task(task_id, cancelled=cancelled)
                self._syslog_task_progress.pop(task_id, None)
                getattr(self, "_syslog_task_devices", {}).pop(task_id, None)
                self._cancelled_syslog_tasks.discard(task_id)

    def _record_syslog_task_event(
        self, task_id: str, event_type: str, payload: dict[str, Any]
    ) -> None:
        if self.task_service is None:
            return
        try:
            self.task_service.record_external_event(
                task_id, event_type, payload, site_name=self.site_id,
                source="ground_unattended",
            )
        except (KeyError, RuntimeError, ValueError):
            LOGGER.warning("无法写入 Syslog 任务事件 task_id=%s", task_id, exc_info=True)

    @staticmethod
    def _parse_datetime(value: str) -> datetime | None:
        try:
            result = datetime.fromisoformat(value)
            return result if result.tzinfo else result.astimezone()
        except (TypeError, ValueError):
            return None

    def _handle_archive_deletes(self) -> None:
        with self._lock:
            requests, self._archive_delete_requests = self._archive_delete_requests, []
        for archive_id in requests:
            try:
                self.archive_service.delete_archive(archive_id)
                self.repository.add_event(
                    event_type="archive_deleted",
                    title="历史无人值守归档已删除",
                    details={"archive_id": archive_id},
                )
            except Exception as exc:
                self.repository.add_event(
                    event_type="archive_delete_failed",
                    severity="error",
                    title="历史无人值守归档删除失败",
                    message=f"{exc.__class__.__name__}: {exc}",
                    details={"archive_id": archive_id},
                )

    def _append_ac_snapshot_file(
        self,
        run_date: str,
        rows: list[dict[str, Any]],
        now: datetime,
    ) -> None:
        root = (
            self.paths.ground_unattended_active_dir(self.site_id, run_date)
            / "ac_snapshots"
        )
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"ac_{now.strftime('%Y%m%d_%H')}.jsonl"
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()

    @staticmethod
    def _managed_directory_size(root) -> int:
        total = 0
        if not root.is_dir() or root.is_symlink():
            return 0
        for path in root.rglob("*"):
            if path.is_file() and not path.is_symlink():
                try:
                    total += path.stat().st_size
                except OSError:
                    continue
        return total

    def _all_mesh_mrs(self):
        first = self.mesh_query.list_mrs(self.site_id, page=1, page_size=200)
        rows = list(first.items)
        page = 2
        while len(rows) < first.total:
            current = self.mesh_query.list_mrs(self.site_id, page=page, page_size=200)
            if not current.items:
                break
            rows.extend(current.items)
            page += 1
        return rows

    def _all_base_mrs(self):
        return self.inventory_sync.current_mrs()

    def _all_stations(self):
        first = self.base_query.list_stations(self.site_id, page=1, page_size=200)
        rows = list(first.items)
        page = 2
        while len(rows) < first.total:
            current = self.base_query.list_stations(
                self.site_id, page=page, page_size=200
            )
            if not current.items:
                break
            rows.extend(current.items)
            page += 1
        return rows

    def _all_sections(self):
        first = self.base_query.list_sections(self.site_id, page=1, page_size=200)
        rows = list(first.items)
        page = 2
        while len(rows) < first.total:
            current = self.base_query.list_sections(
                self.site_id, page=page, page_size=200
            )
            if not current.items:
                break
            rows.extend(current.items)
            page += 1
        return rows

    def _now(self) -> datetime:
        value = self.now_provider()
        if value.tzinfo is None:
            value = value.replace(
                tzinfo=resolve_timezone(self.repository.get_profile().timezone)
            )
        return value


def _normalize_error(value: str) -> str:
    return " ".join(value.split())[:256]


def _merge_heartbeat_targets(
    inventory: dict[str, FleetPingTarget], supplemental: dict[str, FleetPingTarget]
) -> dict[str, FleetPingTarget]:
    """Allow AC enrichment only when its complete identity matches inventory."""
    result = {}
    for address, target in inventory.items():
        candidate = supplemental.get(address)
        if candidate and (
            candidate.mr_id, candidate.train_id, candidate.mr_position_code
        ) == (target.mr_id, target.train_id, target.mr_position_code):
            result[address] = candidate
        else:
            result[address] = target
    return result


__all__ = ["GroundUnattendedSupervisor"]
