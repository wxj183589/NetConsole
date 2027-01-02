from __future__ import annotations

import ipaddress
import logging
import threading
import time
import uuid
from collections.abc import Mapping
from collections import deque
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime
from math import isfinite
from typing import Any

from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.models.api.ground_unattended import HeartbeatConfigDTO, HeartbeatRuntimeDTO
from netconsole.services.ground_unattended.fleet_ping import FleetPingSupervisor, FleetPingTarget
from netconsole.services.ground_unattended.heartbeat_v2 import (
    HEARTBEAT_RAW_INCOMPLETE,
    HeartbeatRawDrainIncomplete,
    HeartbeatV2Output,
)
from netconsole.services.ground_unattended.heartbeat_state import (
    HeartbeatIpObservation, HeartbeatStateEngine, HeartbeatTarget,
    HeartbeatTransition, TrainConnectivityAggregator,
)
from netconsole.services.ground_unattended.inventory import TrainInventorySyncService
from netconsole.services.ground_unattended.heartbeat_recovery import recover_heartbeat_projections
from netconsole.services.ground_unattended.ping_loss import PingLossTracker, acknowledge_loss_events
from netconsole.services.ground_unattended.syslog_runtime import recover_raw_files

LOGGER = logging.getLogger(__name__)
HEARTBEAT_STREAM_ID = "heartbeat-resident"
_HEARTBEAT_PERSIST_BATCH_SIZE = 256
_HEARTBEAT_EVENT_CAPACITY = 4096
_CAPTURE_DRAIN_PENDING = "HEARTBEAT_DRAIN_PENDING"

def _fair_persist_batch(items: list[str], *, after: str, limit: int) -> list[str]:
    """Select a bounded rotating slice so a busy prefix cannot starve later IDs."""
    if len(items) <= limit:
        return items
    start = 0
    if after:
        for index, item in enumerate(items):
            if item > after:
                start = index
                break
        else:
            start = 0
    return items[start : start + limit]


def _next_tick_deadline(deadline: float, finished_at: float, period: float) -> float:
    """Advance the monotonic schedule past missed slots without catch-up ticks."""
    next_deadline = deadline + period
    if next_deadline <= finished_at:
        missed_periods = int((finished_at - next_deadline) // period) + 1
        next_deadline += missed_periods * period
    return next_deadline


def _valid_heartbeat_ip(value: object) -> bool:
    try:
        parsed = ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return False
    return (
        parsed.version == 4
        and not parsed.is_unspecified
        and not parsed.is_multicast
        and str(parsed) != "255.255.255.255"
    )



class HeartbeatSupervisor:
    """Site 心跳资源的唯一所有者，由 Backend lifespan 管理。"""

    def __init__(self, paths, *, site_id, repository, base_query, now_provider=None, monotonic_provider=None, tick_seconds=1.0, v2_output: HeartbeatV2Output | None = None):
        self.v2_output = v2_output
        self.collect_only = v2_output is not None and v2_output.mode is CollectionMode.COLLECT_ONLY
        self.paths = paths
        self.site_id = site_id
        self.repository = repository
        self.now_provider = now_provider or (lambda: datetime.now().astimezone())
        self.monotonic_provider = monotonic_provider or time.monotonic
        self.tick_seconds = max(0.05, float(tick_seconds))
        self._heartbeat_engine = HeartbeatStateEngine(
            event_sink=self._on_heartbeat_transition,
        )
        self._train_connectivity = TrainConnectivityAggregator(
            event_sink=self._on_heartbeat_transition,
        )
        self._heartbeat_run_id = ""
        # fping callbacks run on shard threads while the Supervisor tick and
        # stop/finalize paths run on the scheduler thread. Keep the state
        # engine and its bounded persistence queue behind one lock.
        self._heartbeat_lock = threading.RLock()
        self._heartbeat_dirty_mrs: set[str] = set()
        self._heartbeat_dirty_trains: set[str] = set()
        self._heartbeat_persist_after_mr = ""
        self._heartbeat_persist_after_train = ""
        self._heartbeat_target_signature: tuple[tuple[Any, ...], ...] = ()
        self._inventory_target_key = None
        self._inventory_targets: tuple[HeartbeatTarget, ...] = ()
        self._heartbeat_force_persist = False
        self._heartbeat_pending_events: deque[dict[str, Any]] = deque()
        self._heartbeat_pending_loss_events: deque[dict[str, Any]] = deque()
        self._heartbeat_loss_trackers: dict[str, PingLossTracker] = {}
        self._heartbeat_event_flush_lock = threading.Lock()
        self._heartbeat_event_error = ""
        self._heartbeat_prepared_events: list[dict[str, Any]] | None = None
        self._heartbeat_projection_order = 0
        self._heartbeat_projection_recovered = False
        if v2_output is not None:
            if repository.site_id != site_id:
                raise PermissionError("Heartbeat repository site mismatch")
            v2_output.guard(site_id, paths.ground_unattended_root(site_id), repository.db_path)
        self.fleet_ping = FleetPingSupervisor(
            repository=repository,
            site_id=site_id,
            sample_callback=None if self.collect_only else self._on_fleet_ping_sample,
            durable_projection=not self.collect_only,
            **({"v2_output": v2_output} if v2_output is not None else {}),
        )
        self.inventory_sync = TrainInventorySyncService(
            paths, site_id=site_id, repository=repository, base_query=base_query,
        )
        self._lifecycle_lock = threading.RLock()
        self._operation_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread = None
        self._config = HeartbeatConfigDTO()
        self._config_initialized = False
        self._applied_config = None
        self._inventory_refresh_at = 0.0
        self._restored = False
        self._fleet_started = False
        self._terminal_flush_pending = False
        self._runtime_state = "STOPPED"
        self._capture_shutdown_pending = False
        self._capture_raw_incomplete = False
        self._last_error = ""
        self._last_success_at = ""
        self._enrichment = {}
        self._failure_count = 0
        self._inventory_error = ""

    def _now(self):
        return self.now_provider()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        with self._lifecycle_lock:
            self._require_capture_admission()
            if self.running:
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run, name=f"heartbeat-{self.site_id}", daemon=True)
            self._thread.start()

    def close(self, timeout_seconds=30.0):
        if self.collect_only:
            return self._close_collect_only(timeout_seconds)
        with self._lifecycle_lock:
            self._stop_event.set()
            self._wake_event.set()
            if self._thread is not None:
                self._thread.join(timeout=max(0.1, timeout_seconds))
                if self._thread.is_alive():
                    raise RuntimeError("Heartbeat supervisor did not stop within budget")
                self._thread = None
            if not self._terminal_flush_pending:
                result = self.fleet_ping.stop()
                if not result.get("success"):
                    raise RuntimeError(f"Heartbeat workers did not stop: {result}")
                self._fleet_started = False
                self._applied_config = None
                self._terminal_flush_pending = True
            self._flush_terminal_heartbeat()
            self._runtime_state = "STOPPED"

    def _require_capture_admission(self):
        if self.collect_only:
            if self._capture_raw_incomplete:
                raise HeartbeatRawDrainIncomplete()
            if self._capture_shutdown_pending:
                raise RuntimeError(_CAPTURE_DRAIN_PENDING)

    def _close_collect_only(self, timeout_seconds):
        # Resident scheduling and all shard joins share one caller deadline.
        budget = float(timeout_seconds)
        if not isfinite(budget):
            raise ValueError("finite Heartbeat shutdown budget required")
        deadline = time.monotonic() + max(0.0, budget)
        if not self._lifecycle_lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            raise RuntimeError(_CAPTURE_DRAIN_PENDING)
        try:
            self._capture_shutdown_pending = True
            self._stop_event.set()
            self._wake_event.set()
            if self._thread is not None:
                self._thread.join(timeout=max(0.0, deadline - time.monotonic()))
                if self._thread.is_alive():
                    raise RuntimeError(_CAPTURE_DRAIN_PENDING)
                self._thread = None
            self._stop_collect_only(timeout_seconds=max(0.0, deadline - time.monotonic()))
            self._runtime_state = "STOPPED"
            self._last_error = ""
            self._capture_shutdown_pending = False
        finally:
            self._lifecycle_lock.release()

    def _stop_collect_only(self, *, timeout_seconds=30.0):
        result = self.fleet_ping.stop(timeout_seconds=timeout_seconds)
        if not result.get("success"):
            self._runtime_state = "HEARTBEAT_DEGRADED"
            self._last_error = _CAPTURE_DRAIN_PENDING
            raise RuntimeError(_CAPTURE_DRAIN_PENDING)
        self._fleet_started = False
        self._applied_config = None
        if (
            self._capture_raw_incomplete
            or result.get("metadata_persisted") is not True
            or result.get("unsealed_generation_count") != 0
        ):
            # Joined is not equivalent to a verified native output seal. Keep
            # this owner fail-closed instead of rotating away unsealed evidence.
            self._capture_raw_incomplete = True
            self._runtime_state = "HEARTBEAT_DEGRADED"
            self._last_error = HEARTBEAT_RAW_INCOMPLETE
            raise HeartbeatRawDrainIncomplete()

    def config_updated(self):
        self._inventory_refresh_at = 0.0
        self._wake_event.set()

    def apply_inventory_action(self, action, *, expected_revision):
        # Serialize with start/close and the tick. A saved enabled=false alone
        # is insufficient: old workers and dirty buffers must already be drained.
        with self._lifecycle_lock, self._operation_lock:
            if (self._terminal_flush_pending or self._runtime_state not in {"DISABLED", "STOPPED"}
                    or self.repository.get_heartbeat_config().enabled):
                raise ValueError("HEARTBEAT_MONITORING_ACTIVE")
            self.repository.apply_heartbeat_inventory_action(action, expected_revision=expected_revision)
            self._restored = False
            self._last_success_at = ""

    def enrich_targets(self, targets):
        if self.collect_only:
            return
        # Ground can supplement locations, never create/remove probe identities.
        with self._heartbeat_lock:
            self._enrichment = {target.target_ip: target for target in targets}

    def status(self):
        # Fleet invokes the callback while holding its own lock; always read
        # Fleet before taking the state lock to preserve that lock order.
        target_count = self.fleet_ping.target_count
        process_count = self.fleet_ping.process_count
        last_sample_at = self.fleet_ping.last_sample_at
        fleet_error = self.fleet_ping.last_error
        with self._heartbeat_lock:
            capture_issue = None
            if self.collect_only and self._capture_raw_incomplete:
                capture_issue = HEARTBEAT_RAW_INCOMPLETE
            elif self.collect_only and self._capture_shutdown_pending:
                capture_issue = _CAPTURE_DRAIN_PENDING
            return HeartbeatRuntimeDTO(
                state=("HEARTBEAT_DEGRADED" if capture_issue or (self._runtime_state == "RUNNING" and
                       (fleet_error or self._heartbeat_event_error or self._inventory_error)) else self._runtime_state), enabled=self._config.enabled,
                target_count=target_count,
                process_count=process_count,
                last_sample_at=last_sample_at,
                last_success_at=self._last_success_at,
                last_error=capture_issue or self._last_error or fleet_error or self._heartbeat_event_error or self._inventory_error,
                pending_events=len(self._heartbeat_pending_events),
                pending_loss_events=len(self._heartbeat_pending_loss_events),
            )

    def _run(self):
        next_deadline = self.monotonic_provider()
        while not self._stop_event.is_set():
            delay = max(0.0, next_deadline - self.monotonic_provider())
            if delay > 0:
                self._wake_event.wait(delay)
                self._wake_event.clear()
                if self._stop_event.is_set():
                    break
            try:
                with self._operation_lock:
                    if self._stop_event.is_set():
                        break
                    self._tick()
                self._failure_count = 0
                self._last_error = ""
            except HeartbeatRawDrainIncomplete:
                # This owner cannot retry a terminal Raw closure hold. A
                # subsequent explicit close can still drain any other shards.
                self._runtime_state = "HEARTBEAT_DEGRADED"
                self._last_error = HEARTBEAT_RAW_INCOMPLETE
                LOGGER.error("Heartbeat scheduling halted: site=%s raw closure not confirmed", self.site_id)
                break
            except Exception as exc:
                self._failure_count += 1
                self._runtime_state = "HEARTBEAT_DEGRADED"
                self._last_error = f"{type(exc).__name__}: {exc}"
                LOGGER.exception("Heartbeat tick failed: site=%s", self.site_id)
                retry_delay = min(30.0, 2 ** min(self._failure_count, 5))
            else:
                retry_delay = 0.0
            finished_at = self.monotonic_provider()
            next_deadline = _next_tick_deadline(
                next_deadline, finished_at, self.tick_seconds,
            )
            if retry_delay:
                next_deadline = max(next_deadline, finished_at + retry_delay)

    def _refresh_inventory(self):
        if time.monotonic() >= self._inventory_refresh_at:
            self._inventory_refresh_at = time.monotonic() + 5.0
            # Explicit CLEAR_DEVICES suppresses automatic regeneration.
            if self.repository.heartbeat_inventory_state()["enabled"]:
                collection = self.inventory_sync.collect()
                preview = self.inventory_sync.preview(collection=collection)
                if preview["conflicts"]:
                    raise ValueError(f"Heartbeat inventory conflict: {preview['conflicts']}")
                if any(preview[key] for key in ("added_count", "updated_count", "disabled_count")):
                    self.inventory_sync.synchronize(collection=collection)

    def _tick(self):
        self._require_capture_admission()
        if not self._config_initialized:
            self._config = self.repository.initialize_heartbeat_config()
            self._config_initialized = True
        else:
            self._config = self.repository.get_heartbeat_config()
        if not self.collect_only:
            self._heartbeat_engine.sample_stale_seconds = max(
                5.0, (3 * self._config.interval_ms + self._config.timeout_ms) / 1000,
            )
            now = self._now()
        try:
            self._refresh_inventory()
            self._inventory_error = ""
        except Exception as exc:
            # Keep monitoring the last verified inventory during source faults.
            self._inventory_error = f"INVENTORY_REFRESH_FAILED: {type(exc).__name__}: {exc}"
        if self.collect_only:
            self._tick_collect_only()
            return
        if not self._heartbeat_projection_recovered:
            recover_raw_files(
                active_dir=self.paths.ground_unattended_root(self.site_id) / "heartbeat",
                repository=self.repository,
                run_id=HEARTBEAT_STREAM_ID,
            )
            self._heartbeat_projection_order = recover_heartbeat_projections(
                self.repository, HEARTBEAT_STREAM_ID,
            )
            self._heartbeat_projection_recovered = True
        if self._terminal_flush_pending:
            self._flush_terminal_heartbeat()
        if not self._config.enabled:
            if self._fleet_started:
                result = self.fleet_ping.stop()
                if not result.get("success"):
                    raise RuntimeError(f"Heartbeat disable pending: {result}")
                self._fleet_started = False
                self._applied_config = None
                self._terminal_flush_pending = True
                self._flush_terminal_heartbeat()
            self._runtime_state = "DISABLED"
            return
        if not self._restored:
            self.repository.migrate_resident_heartbeat(HEARTBEAT_STREAM_ID)
        inventory_snapshot = self.repository.inventory_snapshot()
        self._configure_heartbeat_targets(HEARTBEAT_STREAM_ID, snapshot=inventory_snapshot)
        self._heartbeat_engine.offline_failures = self._config.offline_failures
        self._heartbeat_engine.recovery_successes = self._config.recovery_successes
        if not self._restored:
            rows = self.repository.list_heartbeat_snapshots(HEARTBEAT_STREAM_ID, entity_type="MR")
            self._heartbeat_engine.restore_snapshots(rows)
            self._last_success_at = max((str(ip.get("last_success_at") or "")
                for row in rows for ip in row["snapshot"].get("ip_states", [])), default="")
            self._restored = True
        self._ensure_fleet_config()
        desired = self._refresh_inventory_heartbeat(
            {"run_id": HEARTBEAT_STREAM_ID}, now, snapshot=inventory_snapshot,
        )
        with self._heartbeat_lock:
            enrichment = dict(self._enrichment)
        targets = []
        for ip, target in desired.items():
            candidate = enrichment.get(ip, target)
            if (candidate.mr_id, candidate.train_id, candidate.mr_position_code) != (
                target.mr_id, target.train_id, target.mr_position_code,
            ):
                candidate = target
            if self.v2_output is not None and candidate.address_role != target.address_role:
                candidate = replace(candidate, address_role=target.address_role)
            targets.append(candidate)
        self.fleet_ping.update_targets(targets)
        # shortcut: summaries may lag by at most 2 seconds; stop and target
        # transitions still force a flush in FleetPingSupervisor.
        self.fleet_ping.flush_summaries(force=False)
        self._runtime_state = "HEARTBEAT_DEGRADED" if self.fleet_ping.last_error else "RUNNING"

    def _tick_collect_only(self):
        if not self._config.enabled:
            if self._fleet_started:
                self._stop_collect_only()
            self._runtime_state = "DISABLED"
            return
        inventory_snapshot = self.repository.inventory_snapshot()
        desired = self._heartbeat_fleet_targets(snapshot=inventory_snapshot)
        self._ensure_fleet_config()
        try:
            self.fleet_ping.update_targets(list(desired.values()))
        except HeartbeatRawDrainIncomplete:
            self._capture_raw_incomplete = True
            # Another unaffected shard may still own a received response.
            # Signal it and drain it rather than stopping on the first failure.
            self._stop_collect_only()
            raise
        self._runtime_state = "HEARTBEAT_DEGRADED" if self.fleet_ping.last_error else "RUNNING"

    def _ensure_fleet_config(self):
        if self._applied_config != self._config:
            if self._fleet_started:
                if self.collect_only:
                    self._stop_collect_only()
                else:
                    result = self.fleet_ping.stop()
                    if not result.get("success"):
                        raise RuntimeError(f"Heartbeat reconfigure pending: {result}")
                    self._fleet_started = False
            self.fleet_ping.start(
                run_id=HEARTBEAT_STREAM_ID, run_date="resident",
                active_dir=self.paths.ground_unattended_root(self.site_id) / "heartbeat",
                period_ms=self._config.interval_ms, timeout_ms=self._config.timeout_ms,
                packet_size=self._config.packet_size, shard_size=self._config.shard_size,
                warmup_seconds=self._config.warmup_seconds,
                correlation_tolerance_seconds=15, switch_before_seconds=5, switch_after_seconds=5,
            )
            self._fleet_started = True
            self._applied_config = self._config.model_copy(deep=True)

    def _configure_heartbeat_targets(self, run_id: str, *, snapshot=None) -> list[HeartbeatTarget]:
        """Build heartbeat identities from the persisted rail inventory.

        This path intentionally does not inspect AC rows or credentials.  The
        inventory is the monitoring authority; AC and SSH are supplemental
        capabilities used by the other workers.
        """
        snapshot = snapshot or self.repository.inventory_snapshot()
        if snapshot.site_id != self.site_id:
            raise ValueError("HEARTBEAT_INVENTORY_SITE_MISMATCH")
        excluded_train_ids = frozenset(self._config.excluded_train_ids)
        target_key = (
            self.repository,
            snapshot.revision,
            self._config.backup_policy,
            excluded_train_ids,
            str(run_id),
        )
        with self._heartbeat_lock:
            if target_key == self._inventory_target_key:
                self._heartbeat_engine.set_engine_state("RUNNING", at=self._now())
                return list(self._inventory_targets)
        grouped: dict[str, dict[str, Any]] = {}
        inventory_state = snapshot.state
        inventory = (snapshot.inventory()
                     if inventory_state["enabled"] else [])
        for train in inventory:
            train_id = str(train.get("train_id") or "").strip()
            if not train_id or train_id in excluded_train_ids:
                continue
            for endpoint in train.get("endpoints") or []:
                if not isinstance(endpoint, Mapping):
                    continue
                mr_id = str(endpoint.get("device_uuid") or "").strip()
                role = str(endpoint.get("mr_role") or "").strip().upper()
                if not mr_id or role not in {"CT", "CW"}:
                    continue
                addresses: list[str] = []
                primary = str(endpoint.get("management_ip") or "").strip()
                if _valid_heartbeat_ip(primary):
                    addresses.append(primary)
                backup = str(endpoint.get("backup_management_ip") or "").strip()
                strategy = str(
                    endpoint.get("backup_monitoring_strategy") or "MONITOR"
                ).strip().upper()
                if _valid_heartbeat_ip(backup) and strategy == "MONITOR" and self._config.backup_policy == "MONITOR":
                    addresses.append(backup)
                if not addresses:
                    continue
                row = grouped.setdefault(
                    mr_id,
                    {"mr_uuid": mr_id, "train_id": train_id, "role": role, "ips": []},
                )
                row["ips"].extend(addresses)
        targets = [
            HeartbeatTarget(
                mr_uuid=str(row["mr_uuid"]),
                train_id=str(row["train_id"]),
                role=str(row["role"]),
                management_ips=tuple(dict.fromkeys(str(ip) for ip in row["ips"])),
            )
            for row in grouped.values()
        ]
        normalized_run_id = str(run_id)
        with self._heartbeat_lock:
            # An explicit clear must not reuse old in-memory counters.
            cleared_at = str(inventory_state.get("data_cleared_at") or "")
            if self._heartbeat_run_id and (
                self._heartbeat_run_id != normalized_run_id
                or getattr(self, "_heartbeat_cleared_at", "") != cleared_at
            ):
                self._heartbeat_engine = HeartbeatStateEngine(
                    event_sink=self._on_heartbeat_transition,
                )
                self._train_connectivity = TrainConnectivityAggregator(
                    event_sink=self._on_heartbeat_transition,
                )
                self._heartbeat_target_signature = ()
                self._heartbeat_dirty_mrs.clear()
                self._heartbeat_dirty_trains.clear()
                self._heartbeat_persist_after_mr = ""
                self._heartbeat_persist_after_train = ""
                self._heartbeat_pending_loss_events.clear()
                self._heartbeat_pending_events.clear()
                self._heartbeat_loss_trackers.clear()
            self._heartbeat_cleared_at = cleared_at
            self._heartbeat_run_id = normalized_run_id
            signature = tuple(
                sorted(
                    (
                        target.mr_uuid,
                        target.train_id,
                        target.role,
                        target.management_ips,
                    )
                    for target in targets
                )
            )
            if signature != self._heartbeat_target_signature:
                self._heartbeat_engine.configure_targets(targets)
                self._restore_heartbeat_loss_trackers(normalized_run_id, targets)
                self._train_connectivity.reconcile_targets(targets)
                if self._heartbeat_engine.ip_conflicts:
                    self.repository.add_health_event(
                        run_id=normalized_run_id, component="heartbeat",
                        severity="error", code="HEARTBEAT_IP_IDENTITY_CONFLICT",
                        message="管理 IP 被多个 MR 认领，冲突地址已停止监测",
                        details={"conflicts": self._heartbeat_engine.ip_conflicts},
                    )
                previous = {
                    item[0]: item for item in self._heartbeat_target_signature
                }
                for target in targets:
                    current = (
                        target.mr_uuid,
                        target.train_id,
                        target.role,
                        target.management_ips,
                    )
                    if previous.get(target.mr_uuid) != current:
                        self._heartbeat_dirty_mrs.add(target.mr_uuid)
                        self._heartbeat_dirty_trains.add(target.train_id)
                self._heartbeat_target_signature = signature
            elif self._inventory_target_key is not None and self._inventory_target_key[0] is not self.repository:
                # A reopened repository needs durable loss episodes restored,
                # even when its inventory still describes identical targets.
                self._restore_heartbeat_loss_trackers(normalized_run_id, targets)
            self._inventory_target_key = target_key
            self._inventory_targets = tuple(targets)
            self._heartbeat_engine.set_engine_state("RUNNING", at=self._now())
        return targets


    def _restore_heartbeat_loss_trackers(
        self, run_id: str, targets: list[HeartbeatTarget]
    ) -> None:
        by_mr = {target.mr_uuid: target for target in targets}
        valid_keys = {
            f"heartbeat:{target.mr_uuid}:{address}"
            for target in targets for address in target.management_ips
        }
        restored = {
            key: tracker for key, tracker in self._heartbeat_loss_trackers.items()
            if key in valid_keys
        }
        missing = valid_keys - restored.keys()
        if not missing:
            self._heartbeat_loss_trackers = restored
            return
        for row in self.repository.list_open_ping_loss_intervals(
            run_id, started_after=getattr(self, "_heartbeat_cleared_at", "")
        ):
            mr_id = str(row.get("mr_id") or "")
            target_ip = str(row.get("target_ip") or "")
            target = by_mr.get(mr_id)
            if not target_ip or target is None or target_ip not in target.management_ips:
                continue
            key = f"heartbeat:{mr_id}:{target_ip}"
            if key not in missing:
                continue
            tracker = PingLossTracker(key)
            tracker.restore(row)
            restored[key] = tracker
        for key in missing - restored.keys():
            restored[key] = PingLossTracker(key)
        self._heartbeat_loss_trackers = restored


    def _queue_heartbeat_loss_sample(
        self, target: FleetPingTarget, sample: Any, timestamp: datetime, *, preparing: bool = False,
    ) -> dict[str, Any] | None:
        key = f"heartbeat:{target.mr_id}:{target.target_ip}"
        trackers = getattr(self, "_heartbeat_loss_trackers", None)
        if trackers is None:
            trackers = self._heartbeat_loss_trackers = {}
        tracker = trackers.setdefault(key, PingLossTracker(key))
        pending = getattr(self, "_heartbeat_pending_loss_events", None)
        if pending is None:
            pending = self._heartbeat_pending_loss_events = deque()
        metadata = {"ap_name": "", "station": "", "section": ""}
        needs_position_context = (
            (not sample.ok and tracker.state is None)
            or (bool(sample.ok) and tracker.state is not None)
        )
        if needs_position_context:
            try:
                position = self.repository.get_syslog_position_state(target.mr_id)
                if isinstance(position, Mapping):
                    metadata = {
                        "ap_name": str(
                            position.get("current_ap_name")
                            or position.get("current_ap_mac")
                            or ""
                        ),
                        "station": str(position.get("station") or ""),
                        "section": str(position.get("section") or ""),
                    }
            except Exception:  # pragma: no cover - repository failures are non-fatal
                LOGGER.debug(
                    "failed to load Syslog position context for heartbeat loss",
                    exc_info=True,
                )
        try:
            fields = dict(run_id=self._heartbeat_run_id, target_ip=target.target_ip,
                          train_id=target.train_id, mr_id=target.mr_id, mr_role=target.mr_position_code)
            if preparing:
                event = tracker.observe(success=bool(sample.ok), at=timestamp, metadata=metadata)
                return {**event, **fields} if event is not None else None
            tracker.enqueue_observation(
                pending,
                success=bool(sample.ok),
                at=timestamp,
                metadata=metadata,
                fields=fields,
            )
        except RuntimeError as exc:
            self._heartbeat_event_error = f"HEARTBEAT_EVENT_BACKLOG_FULL: {exc}"
            raise
        return None


    def _heartbeat_fleet_targets(self, *, snapshot=None) -> dict[str, FleetPingTarget]:
        result: dict[str, FleetPingTarget] = {}
        conflicts: set[str] = set()
        link_roles = self.v2_output is not None
        snapshot = snapshot or self.repository.inventory_snapshot()
        if snapshot.site_id != self.site_id:
            raise ValueError("HEARTBEAT_INVENTORY_SITE_MISMATCH")
        if not snapshot.state["enabled"]:
            return result
        excluded_train_ids = frozenset(self._config.excluded_train_ids)
        for train in snapshot.inventory():
            train_id = str(train.get("train_id") or "").strip()
            if train_id in excluded_train_ids:
                continue
            train_no = str(train.get("train_no") or train_id).strip()
            for endpoint in train.get("endpoints") or []:
                if not isinstance(endpoint, Mapping):
                    continue
                mr_id = str(endpoint.get("device_uuid") or "").strip()
                role = str(endpoint.get("mr_role") or "").strip().upper()
                if not train_id or not mr_id or role not in {"CT", "CW"}:
                    continue
                primary = str(endpoint.get("management_ip") or "").strip()
                backup = str(endpoint.get("backup_management_ip") or "").strip()
                strategy = str(endpoint.get("backup_monitoring_strategy") or "MONITOR").strip().upper()
                addresses = [(primary, "PRIMARY")]
                if _valid_heartbeat_ip(backup) and strategy == "MONITOR" and self._config.backup_policy == "MONITOR":
                    addresses.append((backup, "BACKUP"))
                for address, address_role in addresses:
                    if not _valid_heartbeat_ip(address) or address in conflicts:
                        continue
                    if address in result:
                        if result[address].mr_id != mr_id or (link_roles and result[address].address_role != address_role):
                            conflicts.add(address)
                            result.pop(address)
                        continue
                    result[address] = FleetPingTarget(
                        target_ip=address,
                        train_id=train_id,
                        train_no=train_no,
                        mr_id=mr_id,
                        mr_position_code=role,
                        mr_name=str(endpoint.get("device_name") or ""),
                        device_id=endpoint.get("device_id"),
                        address_role=address_role if link_roles else "UNKNOWN",
                    )
        return result


    def _refresh_inventory_heartbeat(self, run: dict[str, Any], now: datetime, *, snapshot=None) -> dict[str, FleetPingTarget]:
        snapshot = snapshot or self.repository.inventory_snapshot()
        self._configure_heartbeat_targets(str(run["run_id"]), snapshot=snapshot)
        desired = self._heartbeat_fleet_targets(snapshot=snapshot)
        with self.fleet_ping.projection_barrier():
            with self._heartbeat_lock:
                transitions = self._heartbeat_engine.evaluate(at=now)
                self._mark_heartbeat_transitions_dirty(transitions)
                self._refresh_train_heartbeat_snapshots_locked(
                    self._heartbeat_engine.snapshots(), at=now
                )
            self._persist_heartbeat_state(at=now, raw_flushed=True)
        return desired


    def _on_fleet_ping_sample(self, target: FleetPingTarget, sample) -> dict[str, Any] | None:
        with self._heartbeat_lock:
            run_id = self._heartbeat_run_id
        if not run_id or not target.mr_id:
            return None
        try:
            timestamp = datetime.fromisoformat(str(sample.ts))
            if timestamp.tzinfo is None:
                timestamp = timestamp.astimezone()
            with self._heartbeat_lock:
                # A worker can finish a sample after stop() has been requested,
                # or a previous run's callback can arrive after a new run has
                # taken over.  Never let either callback mutate the new/final
                # heartbeat state.
                if self._heartbeat_run_id != run_id:
                    return None
                raw = getattr(sample, "raw", {})
                sample_id = str(raw.get("_ground_projection_sample_id") or "")
                if sample_id:
                    self._heartbeat_prepared_events = []
                try:
                    return self._prepare_heartbeat_sample(target, sample, timestamp, raw, sample_id)
                finally:
                    if sample_id:
                        self._heartbeat_prepared_events = None
        except (KeyError, ValueError, TypeError) as exc:
            self.repository.add_health_event(
                run_id=run_id,
                component="heartbeat",
                severity="warning",
                code="HEARTBEAT_SAMPLE_IGNORED",
                message=f"{exc.__class__.__name__}: {exc}",
                details={"target_ip": target.target_ip, "mr_id": target.mr_id},
            )
            return None


    def _prepare_heartbeat_sample(self, target, sample, timestamp, raw, sample_id):
        transitions = self._heartbeat_engine.record_observation(
            target.mr_id,
            HeartbeatIpObservation(
                ip=target.target_ip,
                success=bool(sample.ok),
                rtt_ms=sample.rtt_ms,
            ),
            at=timestamp,
            probe_generation=str(raw.get("_ground_probe_generation") or ""),
            sequence_gap=bool(raw.get("_ground_sequence_gap")),
        )
        snapshot = self._heartbeat_engine.snapshot(str(target.mr_id))
        if snapshot.engine_state != "RUNNING":
            return None
        ip_state = next(state for state in snapshot.ip_states if state.ip == target.target_ip)
        timestamp = ip_state.last_probe_at or timestamp
        if sample.ok:
            self._last_success_at = timestamp.isoformat(timespec="milliseconds")
        previous_dirty = snapshot.train_id in self._heartbeat_dirty_trains
        loss = self._queue_heartbeat_loss_sample(target, sample, timestamp, preparing=bool(sample_id))
        self._refresh_train_heartbeat_snapshots_locked(
            (snapshot,), at=timestamp, advance_timers=False
        )
        result = {
            "connection_state": ip_state.connection_state,
            "consecutive_failures": ip_state.consecutive_failures,
            "state_effective_at": timestamp.isoformat(timespec="milliseconds"),
        }
        if not sample_id:
            self._heartbeat_dirty_mrs.add(str(target.mr_id))
            self._mark_heartbeat_transitions_dirty(transitions)
            return result
        self._heartbeat_projection_order += 1
        order = self._heartbeat_projection_order
        snapshots = [{"entity_type": "MR", "entity_id": snapshot.mr_uuid,
                      "snapshot": {**snapshot.to_payload(), "projection_order": order}}]
        train_snapshot = self._train_connectivity.snapshot(snapshot.train_id)
        if train_snapshot is not None and snapshot.train_id in self._heartbeat_dirty_trains:
            snapshots.append({"entity_type": "TRAIN", "entity_id": snapshot.train_id,
                              "snapshot": {**train_snapshot.to_payload(), "projection_order": order}})
            if not previous_dirty:
                self._heartbeat_dirty_trains.discard(snapshot.train_id)
        events = self._heartbeat_prepared_events or []
        for event in events:
            event["dedup_key"] = f"heartbeat:sample:{sample_id}:{event['event_type']}:{event['mr_id'] or event['train_id']}"
            event["details"]["sample_id"] = sample_id
        result["_heartbeat_projection"] = {"snapshots": snapshots, "events": events, "loss": [loss] if loss else []}
        return result


    def _persist_heartbeat_state(self, *, at: datetime, raw_flushed: bool = False) -> None:
        fleet = getattr(self, "fleet_ping", None)
        barrier = fleet.projection_barrier() if fleet is not None and not raw_flushed else nullcontext()
        with barrier:
            self._persist_heartbeat_lifecycle(at=at)

    def _persist_heartbeat_lifecycle(self, *, at: datetime) -> None:
        # SQLite IO belongs to the scheduler, outside the probe/state lock.
        # Failed batches remain queued with stable dedup keys for the next tick.
        self._persist_heartbeat_events()
        updated_at = at.isoformat(timespec="milliseconds")
        with self._heartbeat_lock:
            run_id = self._heartbeat_run_id
            if not run_id:
                return
            force = self._heartbeat_force_persist
            mr_ids = sorted(self._heartbeat_dirty_mrs)
            train_ids = sorted(self._heartbeat_dirty_trains)
            if not force and not mr_ids and not train_ids:
                return
            if not force:
                mr_ids = _fair_persist_batch(
                    mr_ids,
                    after=self._heartbeat_persist_after_mr,
                    limit=_HEARTBEAT_PERSIST_BATCH_SIZE,
                )
                train_ids = _fair_persist_batch(
                    train_ids,
                    after=self._heartbeat_persist_after_train,
                    limit=_HEARTBEAT_PERSIST_BATCH_SIZE,
                )
                if mr_ids:
                    self._heartbeat_persist_after_mr = mr_ids[-1]
                if train_ids:
                    self._heartbeat_persist_after_train = train_ids[-1]
            records: list[dict[str, Any]] = []
            for mr_id in mr_ids:
                try:
                    snapshot = self._heartbeat_engine.snapshot(mr_id)
                except KeyError:
                    continue
                records.append(
                    {
                        "snapshot": {**snapshot.to_payload(), "projection_order": getattr(self, "_heartbeat_projection_order", 0)},
                        "entity_type": "MR",
                        "entity_id": snapshot.mr_uuid,
                    }
                )
            for train_id in train_ids:
                train_snapshot = self._train_connectivity.snapshot(train_id)
                if train_snapshot is None:
                    continue
                records.append(
                    {
                        "snapshot": {**train_snapshot.to_payload(), "projection_order": getattr(self, "_heartbeat_projection_order", 0)},
                        "entity_type": "TRAIN",
                        "entity_id": train_snapshot.train_id,
                    }
                )
            if not records:
                self._heartbeat_dirty_mrs.difference_update(mr_ids)
                self._heartbeat_dirty_trains.difference_update(train_ids)
                return
            self._heartbeat_dirty_mrs.difference_update(mr_ids)
            self._heartbeat_dirty_trains.difference_update(train_ids)
            self._heartbeat_force_persist = False
        try:
            batch = getattr(self.repository, "upsert_heartbeat_snapshots", None)
            if callable(batch):
                # The repository owns the transaction boundary and already
                # bounds the selected dirty IDs; slicing here multiplies
                # SQLite connections and commits without improving safety.
                batch(run_id, records, updated_at=updated_at)
            else:
                for record in records:
                    self.repository.upsert_heartbeat_snapshot(
                        run_id,
                        record["snapshot"],
                        entity_type=record["entity_type"],
                        entity_id=record["entity_id"],
                        updated_at=updated_at,
                    )
        except Exception:
            with self._heartbeat_lock:
                if self._heartbeat_run_id == run_id:
                    self._heartbeat_dirty_mrs.update(mr_ids)
                    self._heartbeat_dirty_trains.update(train_ids)
            raise


    def _refresh_train_heartbeat_snapshots_locked(
        self,
        snapshots,
        *,
        at: datetime,
        advance_timers: bool = True,
    ) -> None:
        for snapshot in snapshots:
            try:
                previous = self._train_connectivity.snapshot(snapshot.train_id)
                current, _ = self._train_connectivity.update(snapshot, at=at)
            except ValueError:
                continue
            if current != previous:
                self._heartbeat_dirty_trains.add(current.train_id)
        if not advance_timers:
            return
        train_ids = {
            snapshot.train_id
            for snapshot in self._heartbeat_engine.snapshots()
            if snapshot.train_id
        }
        previous_by_train = {
            train_id: self._train_connectivity.snapshot(train_id)
            for train_id in train_ids
        }
        for current in self._train_connectivity.evaluate(at=at):
            if current != previous_by_train.get(current.train_id):
                self._heartbeat_dirty_trains.add(current.train_id)


    def _mark_heartbeat_transitions_dirty(
        self, transitions: list[HeartbeatTransition] | tuple[HeartbeatTransition, ...]
    ) -> None:
        for transition in transitions:
            if transition.entity_type == "MR":
                self._heartbeat_dirty_mrs.add(transition.entity_id)
            elif transition.entity_type == "TRAIN":
                self._heartbeat_dirty_trains.add(transition.entity_id)


    def _on_heartbeat_transition(self, transition: HeartbeatTransition) -> None:
        with self._heartbeat_lock:
            run_id = self._heartbeat_run_id
            if not run_id:
                return
            prepared = getattr(self, "_heartbeat_prepared_events", None)
            queue = self._heartbeat_pending_events if prepared is None else prepared
            if len(queue) >= _HEARTBEAT_EVENT_CAPACITY:
                self._heartbeat_event_error = "HEARTBEAT_EVENT_BACKLOG_FULL: 心跳事件队列已满"
                LOGGER.error(self._heartbeat_event_error)
                raise RuntimeError(self._heartbeat_event_error)
            queue.append({
                "run_id": run_id, "event_type": transition.event_type,
                "severity": "warning" if "offline" in transition.event_type else "info",
                "train_id": transition.entity_id if transition.entity_type == "TRAIN" else "",
                "mr_id": transition.entity_id if transition.entity_type == "MR" else "",
                "title": "心跳状态变化",
                "message": f"{transition.previous_state} -> {transition.current_state}",
                "details": transition.to_payload(),
                "ts": transition.occurred_at.isoformat(timespec="milliseconds"),
                "dedup_key": "heartbeat:" + uuid.uuid4().hex,
            })


    def _persist_heartbeat_events(self) -> None:
        with self._heartbeat_event_flush_lock:
            with self._heartbeat_lock:
                batch = list(self._heartbeat_pending_events)
                loss_batch = list(getattr(self, "_heartbeat_pending_loss_events", ()))
            if loss_batch:
                try:
                    self.repository.apply_ping_loss_events(loss_batch)
                except Exception:
                    raise
                with self._heartbeat_lock:
                    acknowledge_loss_events(self._heartbeat_pending_loss_events, loss_batch)
            if not batch:
                return
            try:
                self.repository.add_events_batch(batch)
            except Exception as exc:
                if not self._heartbeat_event_error.startswith("HEARTBEAT_EVENT_BACKLOG_FULL"):
                    self._heartbeat_event_error = f"HEARTBEAT_EVENT_WRITE_FAILED: {exc}"
                raise
            with self._heartbeat_lock:
                for _ in batch:
                    self._heartbeat_pending_events.popleft()
            # A saturation incident needs an operator-visible health record even
            # after draining. Ordinary temporary write failures recover here.
            if not self._heartbeat_event_error.startswith("HEARTBEAT_EVENT_BACKLOG_FULL"):
                self._heartbeat_event_error = ""


    def _flush_terminal_heartbeat(self) -> None:
        self._quiesce_heartbeat()
        self._terminal_flush_pending = False

    def _quiesce_heartbeat(self) -> None:
        """Reject late samples and persist the terminal heartbeat state."""
        with self._heartbeat_lock:
            if not self._heartbeat_run_id:
                return
            now = self._now()
            transitions = self._heartbeat_engine.set_engine_state("STOPPED", at=now)
            self._mark_heartbeat_transitions_dirty(transitions)
            snapshots = self._heartbeat_engine.snapshots()
            self._heartbeat_dirty_mrs.update(snapshot.mr_uuid for snapshot in snapshots)
            self._refresh_train_heartbeat_snapshots_locked(
                snapshots, at=now, advance_timers=False
            )
            self._heartbeat_force_persist = True
        self._persist_heartbeat_state(at=now)
