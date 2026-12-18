from __future__ import annotations

import hashlib
import json
import math
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Callable, Iterator

from netconsole.core.ping.fping_v5_models import FpingV5Sample
from netconsole.core.v2_collection_engine import CollectionMode
from netconsole.core.ping.fping_v5_runner import FpingOutputError, run_fping_v5_json
from netconsole.repositories.ground_unattended_repository import (
    GroundUnattendedRepository,
)
from netconsole.services.ground_unattended.timeline import (
    GroundUnattendedTimelineCorrelator,
)
from netconsole.services.ground_unattended.syslog_runtime import (
    RAW_SEGMENT_BYTES,
    RawCompressionWorker,
    RawStreamWriter,
)
from netconsole.services.ground_unattended.schedule import resolve_timezone
from netconsole.services.ground_unattended.heartbeat_v2 import (
    HeartbeatRawDrainIncomplete,
    HeartbeatRoster,
    HeartbeatV2Output,
    capture_generation,
)


class _ProbeResults:
    """Release completed results in probe order within one target generation."""

    def __init__(self, next_seq: int | None, timeout_ms: int, period_ms: int) -> None:
        self.next_seq = next_seq
        self.wait_ns = (timeout_ms + period_ms) * 1_000_000
        self.limit = timeout_ms // max(period_ms, 1) + 2
        self.pending: dict[int, tuple[int, FpingV5Sample]] = {}

    def push(self, sample: FpingV5Sample, now_ns: int) -> Iterator[tuple[FpingV5Sample, tuple[int, int] | None]]:
        seq = sample.seq
        if seq is None:
            yield sample, None
            return
        if self.next_seq is None:
            self.next_seq = seq
        if seq >= self.next_seq:
            self.pending.setdefault(seq, (now_ns, sample))
        yield from self.drain(now_ns)

    def drain(self, now_ns: int, *, closing: bool = False) -> Iterator[tuple[FpingV5Sample, tuple[int, int] | None]]:
        while self.pending and self.next_seq is not None:
            gap = None
            if self.next_seq not in self.pending:
                if not closing and len(self.pending) < self.limit and (
                    now_ns - min(stamp for stamp, _ in self.pending.values()) < self.wait_ns
                ):
                    return
                first = min(self.pending)
                gap = (self.next_seq, first - 1)
                self.next_seq = first
            _, sample = self.pending.pop(self.next_seq)
            self.next_seq += 1
            yield sample, gap


def _native_probe_timing(sample: FpingV5Sample) -> dict[str, int]:
    body = sample.raw.get(sample.raw_type)
    if not isinstance(body, dict):
        return {}
    trace = body.get("probe_timing")
    if isinstance(trace, dict):
        keys = ("planned_ns", "send_started_ns", "send_returned_ns", "deadline_ns", "event_ns", "skipped_slots")
        if all(type(trace.get(key)) is int for key in keys):
            timing = {key: trace[key] for key in keys}
            timing["schedule_delay_ns"] = timing["send_started_ns"] - timing["planned_ns"]
            if not sample.ok:
                timing["timeout_processing_delay_ns"] = timing["event_ns"] - timing["deadline_ns"]
            return timing
    try:
        seconds = float(body.get("timestamp"))
    except (TypeError, ValueError):
        return {}
    if not math.isfinite(seconds) or seconds < 0:
        return {}
    event_ns = round(seconds * 1_000_000_000)
    if not sample.ok:
        return {"fping_timeout_processed_ns": event_ns}
    timing = {"fping_response_received_ns": event_ns}
    if sample.rtt_ms is not None and math.isfinite(sample.rtt_ms) and sample.rtt_ms >= 0:
        timing["fping_send_baseline_estimate_ns"] = event_ns - round(sample.rtt_ms * 1_000_000)
    return timing


@dataclass(frozen=True)
class FleetPingTarget:
    target_ip: str
    train_id: str
    train_no: str
    mr_id: str
    mr_position_code: str
    mr_name: str = ""
    device_id: int | None = None
    ac_snapshot_id: int | None = None
    ac_received_at: str = ""
    current_ap_identity: str = ""
    current_ap_name: str = ""
    current_ap_mac: str = ""
    station: str = ""
    section: str = ""
    mileage: str = ""
    rssi: int | None = None
    same_ap_since: str = ""
    address_role: str = "UNKNOWN"


@dataclass
class _Stats:
    raw: int = 0
    ignored: int = 0
    sent: int = 0
    success: int = 0
    loss: int = 0
    rtt_sum: float = 0.0
    min_rtt: float | None = None
    max_rtt: float | None = None
    current_loss: int = 0
    max_loss: int = 0

    def add(self, sample: FpingV5Sample, *, ignored: bool = False) -> None:
        self.raw += 1
        if ignored:
            self.ignored += 1
            return
        self.sent += 1
        if sample.ok:
            self.success += 1
            self.current_loss = 0
            if sample.rtt_ms is not None:
                self.rtt_sum += sample.rtt_ms
                self.min_rtt = (
                    sample.rtt_ms
                    if self.min_rtt is None
                    else min(self.min_rtt, sample.rtt_ms)
                )
                self.max_rtt = (
                    sample.rtt_ms
                    if self.max_rtt is None
                    else max(self.max_rtt, sample.rtt_ms)
                )
        else:
            self.loss += 1
            self.current_loss += 1
            self.max_loss = max(self.max_loss, self.current_loss)


@dataclass
class _ShardWorker:
    shard_id: str
    generation: str
    targets: tuple[str, ...]
    stop_event: threading.Event
    started_event: threading.Event
    thread: threading.Thread
    capture_roster: HeartbeatRoster = ()


class _SegmentWriter:
    def __init__(
        self,
        *,
        root: Path,
        repository: GroundUnattendedRepository,
        site_id: str,
        run_id: str,
        shard_id: str,
        generation: str,
        target_count: int,
    ) -> None:
        self.root = root
        self.repository = repository
        self.site_id = site_id
        self.run_id = run_id
        self.shard_id = shard_id
        self.generation = generation
        self.target_count = target_count
        self._hour = ""
        self._path: Path | None = None
        self._file = None
        self._segment_id = ""
        self._started_at = ""
        self._sample_count = 0
        self._pending_flush_count = 0
        self._last_flush_monotonic = time.monotonic()

    def write(self, payload: dict[str, Any], ts: datetime) -> None:
        hour = ts.strftime("%Y%m%d_%H")
        if hour != self._hour:
            self._close_segment(ts.isoformat(timespec="milliseconds"))
            self._open_segment(hour, ts.isoformat(timespec="milliseconds"))
        self._file.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._sample_count += 1
        self._pending_flush_count += 1
        if (
            self._pending_flush_count >= 64
            or time.monotonic() - self._last_flush_monotonic >= 1.0
        ):
            self._file.flush()
            self._pending_flush_count = 0
            self._last_flush_monotonic = time.monotonic()

    def close(self) -> None:
        self._close_segment(
            datetime.now().astimezone().isoformat(timespec="milliseconds")
        )

    def _open_segment(self, hour: str, started_at: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self._hour = hour
        self._started_at = started_at
        self._segment_id = (
            f"pingseg_{self.run_id}_{self.shard_id}_{hour}_{self.generation}"
        )
        self._path = self.root / f"ping_{hour}_{self.shard_id}_{self.generation}.jsonl"
        self._file = self._path.open("a", encoding="utf-8", newline="\n")
        self._sample_count = 0
        self._pending_flush_count = 0
        self._last_flush_monotonic = time.monotonic()
        now = datetime.now().astimezone().isoformat(timespec="milliseconds")
        self.repository.upsert_ping_segment(
            {
                "segment_id": self._segment_id,
                "site_id": self.site_id,
                "run_id": self.run_id,
                "shard_id": self.shard_id,
                "relative_path": self._relative_path(),
                "started_at": started_at,
                "ended_at": "",
                "target_count": self.target_count,
                "sample_count": 0,
                "size_bytes": self._path.stat().st_size,
                "sha256": "",
                "status": "OPEN",
                "created_at": now,
                "updated_at": now,
            }
        )

    def _close_segment(self, ended_at: str) -> None:
        if self._file is None or self._path is None:
            return
        self._file.flush()
        self._file.close()
        self._file = None
        now = datetime.now().astimezone().isoformat(timespec="milliseconds")
        self.repository.upsert_ping_segment(
            {
                "segment_id": self._segment_id,
                "site_id": self.site_id,
                "run_id": self.run_id,
                "shard_id": self.shard_id,
                "relative_path": self._relative_path(),
                "started_at": self._started_at,
                "ended_at": ended_at,
                "target_count": self.target_count,
                "sample_count": self._sample_count,
                "size_bytes": self._path.stat().st_size,
                "sha256": _sha256(self._path),
                "status": "CLOSED",
                "created_at": self._started_at,
                "updated_at": now,
            }
        )
        self._path = None

    def _relative_path(self) -> str:
        return (
            self._path.relative_to(self.repository.db_path.parent).as_posix()
            if self._path
            else ""
        )


class FleetPingSupervisor:
    """为全车目标维护有界多目标 fping 分片，与深度采集生命周期完全分离。"""

    def __init__(
        self,
        *,
        repository: GroundUnattendedRepository,
        site_id: str,
        runner: Callable[..., Iterator[FpingV5Sample]] = run_fping_v5_json,
        sample_callback: Callable[[FleetPingTarget, FpingV5Sample], dict[str, Any] | None] | None = None,
        durable_projection: bool = False,
        v2_output: HeartbeatV2Output | None = None,
    ) -> None:
        self.repository = repository
        self.site_id = site_id
        if v2_output is not None and runner is not run_fping_v5_json:
            raise ValueError("V2 Heartbeat requires the native bytes-capable runner")
        self.runner = runner
        self.v2_output = v2_output
        self.collect_only = v2_output is not None and v2_output.mode is CollectionMode.COLLECT_ONLY
        self._unsealed_generations: set[str] = set()
        self._capture_session = ""
        self.sample_callback = sample_callback
        self._durable_projection = durable_projection
        self._projection_rows: list[dict[str, Any]] = []
        self._lock = threading.RLock()
        self._workers: dict[str, _ShardWorker] = {}
        self._targets: dict[str, FleetPingTarget] = {}
        self._stats: dict[str, _Stats] = {}
        self._buckets: dict[tuple[str, str, str, str], _Stats] = {}
        self._dirty_buckets: set[tuple[str, str, str, str]] = set()
        self._summary_flush_interval_seconds = 2.0
        self._last_summary_flush_monotonic = 0.0
        self._run_id = ""
        self._run_date = ""
        self._output_dir: Path | None = None
        self._period_ms = 1000
        self._timeout_ms = 4000
        self._packet_size = 64
        self._shard_size = 12
        self._warmup_seconds = 10
        self._switch_before_seconds = 5
        self._switch_after_seconds = 5
        self._correlator: GroundUnattendedTimelineCorrelator | None = None
        self._sample_count = 0
        self._persisted_target_stats: dict[str, _Stats] = {}
        self._started_at: dict[str, str] = {}
        self._transition_at: dict[str, str] = {}
        self._backend_warnings: list[str] = []
        self._raw_writer: RawStreamWriter | None = None
        self._raw_compressor: RawCompressionWorker | None = None
        self._sample_times: deque[float] = deque(maxlen=4096)
        self._last_sample_at = ""
        self._latest_samples: dict[str, tuple[str, float | None]] = {}
        self._last_sample_write_duration_ms = 0.0
        self._shard_errors: dict[str, str] = {}
        self._shard_retry_at: dict[str, float] = {}
        self._shard_failures: dict[str, int] = {}
        self._bucket_timezone: tzinfo | None = None if self.collect_only else self._configured_timezone()

    @property
    def last_error(self) -> str:
        with self._lock:
            return "; ".join(self._shard_errors.values())

    def start(
        self,
        *,
        run_id: str,
        run_date: str,
        active_dir: Path,
        period_ms: int,
        timeout_ms: int,
        packet_size: int,
        shard_size: int,
        correlation_tolerance_seconds: int,
        switch_before_seconds: int,
        switch_after_seconds: int,
        warmup_seconds: int = 0,
    ) -> None:
        if self.v2_output is not None:
            self.v2_output.guard(self.site_id, active_dir, self.repository.db_path)
        if self._run_id and self._run_id != run_id:
            stop_result = self.stop()
            if not stop_result["success"]:
                raise RuntimeError(
                    "previous fleet ping resources did not stop: "
                    + ", ".join(stop_result["alive_worker_ids"])
                    + (" raw compression" if not stop_result.get("compression_stopped", True) else "")
                    + (" raw metadata" if not stop_result.get("metadata_persisted", True) else "")
                )
        if self.collect_only:
            with self._lock:
                self._require_no_finished_unsealed_generation_locked()
                if self._run_id == run_id:
                    return
                self._run_id = run_id
                self._capture_session = capture_generation()
                self._output_dir = Path(active_dir)
                self._period_ms = int(period_ms)
                self._timeout_ms = int(timeout_ms)
                self._packet_size = int(packet_size)
                self._shard_size = int(shard_size)
                self._shard_errors.clear()
                self._shard_retry_at.clear()
                self._shard_failures.clear()
            return
        self._recover_open_segments(run_id)
        self._bucket_timezone = self._configured_timezone()
        persisted_run = self.repository.get_run(run_id) or {}
        persisted_daily = self.repository.ping_summary_totals(run_id)
        with self._lock:
            if self._run_id == run_id:
                return
            self._run_id = run_id
            if self.v2_output is not None:
                self._capture_session = capture_generation()
            self._run_date = run_date
            self._stats = {}
            self._buckets = {}
            self._dirty_buckets = set()
            self._last_summary_flush_monotonic = 0.0
            self._sample_count = int(persisted_run.get("ping_sample_count") or sum(
                int(row.get("raw_sample_count") or 0) for row in persisted_daily
            ))
            self._sample_times.clear()
            self._last_sample_at = ""
            self._latest_samples.clear()
            self._last_sample_write_duration_ms = 0.0
            self._persisted_target_stats = {
                str(row.get("target_ip") or ""): self._stats_from_summary(row)
                for row in persisted_daily
                if str(row.get("target_ip") or "")
            }
            self._started_at = {}
            self._transition_at = {}
            self._backend_warnings = []
            self._shard_errors.clear()
            self._shard_retry_at.clear()
            self._shard_failures.clear()
            self._output_dir = Path(active_dir) / "fleet_ping"
            self._output_dir.mkdir(parents=True, exist_ok=True)
            (self._output_dir / "layout.jsonl").write_text(
                json.dumps(
                    {
                        "schema": "ground_unattended_ping_per_mr_v2",
                        "run_id": run_id,
                        "generated_at": datetime.now()
                        .astimezone()
                        .isoformat(timespec="milliseconds"),
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            self._raw_compressor = RawCompressionWorker(
                repository=self.repository, run_id=run_id, data_type="ping",
            )
            self._raw_writer = RawStreamWriter(
                root=Path(active_dir),
                repository=self.repository,
                site_id=self.site_id,
                run_id=run_id,
                run_date=run_date,
                data_type="ping",
                directory_name="fleet_ping",
                flush_records=100,
                flush_interval_seconds=1.0,
                max_file_size_bytes=RAW_SEGMENT_BYTES,
                compression_worker=self._raw_compressor,
            )
            self._period_ms = int(period_ms)
            self._timeout_ms = int(timeout_ms)
            self._packet_size = int(packet_size)
            self._shard_size = int(shard_size)
            self._warmup_seconds = max(0, int(warmup_seconds))
            self._switch_before_seconds = max(0, int(switch_before_seconds))
            self._switch_after_seconds = max(0, int(switch_after_seconds))
            self._correlator = GroundUnattendedTimelineCorrelator(
                Path(active_dir) / "timeline",
                tolerance_seconds=correlation_tolerance_seconds,
                switch_before_seconds=switch_before_seconds,
                switch_after_seconds=switch_after_seconds,
                persist_success=not self._durable_projection,
                event_callback=lambda **values: self.repository.add_event(
                    run_id=run_id, **values
                ),
            )

    def update_targets(self, targets: list[FleetPingTarget]) -> None:
        if self.collect_only:
            with self._lock:
                self._targets = {target.target_ip: target for target in targets if target.target_ip}
                addresses = tuple(sorted(self._targets))
            self._reconcile_shards(addresses)
            return
        with self._lock:
            desired = {item.target_ip: item for item in targets if item.target_ip}
            if desired != self._targets:
                self._flush_summaries_locked(force=True)
            removed = set(self._targets) - set(desired)
            added = set(desired) - set(self._targets)
            now = datetime.now().astimezone().isoformat(timespec="milliseconds")
            if removed and self._run_id:
                self.repository.deactivate_ping_targets(
                    self._run_id, removed, removed_at=now
                )
                for address in removed:
                    self._started_at.pop(address, None)
            if self._run_id:
                for address in desired:
                    if address in self._started_at:
                        continue
                    self._started_at[address] = (
                        self.repository.ensure_ping_target_activation(
                            self._run_id, address, now
                        )
                    )
            for address, current in desired.items():
                previous = self._targets.get(address)
                if (
                    previous
                    and previous.current_ap_identity
                    and current.current_ap_identity
                    and previous.current_ap_identity != current.current_ap_identity
                ):
                    transition_at = (
                        datetime.now().astimezone().isoformat(timespec="milliseconds")
                    )
                    self._transition_at[address] = transition_at
                    if self._correlator:
                        self._correlator.ap_transition(
                            target_ip=address,
                            train_id=current.train_id,
                            mr_id=current.mr_id,
                            transition_at=transition_at,
                            before_ap=previous.current_ap_name,
                            after_ap=current.current_ap_name,
                        )
                    desired[address] = current
            self._targets = desired
            for address in removed:
                self._stats.pop(address, None)
                self._latest_samples.pop(address, None)
            if added and self._run_id:
                self._persisted_target_stats.update({
                    str(row["target_ip"]): self._stats_from_summary(row)
                    for row in self.repository.ping_summary_totals(self._run_id, target_ips=added)
                })
            for address in desired:
                if address not in self._stats and address in self._persisted_target_stats:
                    self._stats[address] = self._copy_stats(
                        self._persisted_target_stats[address]
                    )
            self._persisted_target_stats.clear()
            self._transition_at = {
                address: value
                for address, value in self._transition_at.items()
                if address in desired
            }
            addresses = tuple(sorted(desired))
        self._reconcile_shards(addresses)

    def flush_summaries(self, *, force: bool = True) -> None:
        if self.collect_only:
            return
        with self._lock:
            self._flush_summaries_locked(force=force)

    def _flush_summaries_locked(self, *, force: bool = False) -> None:
        if not self._run_id:
            return
        if (
            self._dirty_buckets
            and not force
            and time.monotonic() - self._last_summary_flush_monotonic
            < self._summary_flush_interval_seconds
        ):
            return
        now = datetime.now().astimezone().isoformat(timespec="milliseconds")
        pending = []
        persisted_keys = []
        for key in tuple(self._dirty_buckets):
            kind, bucket_start, target_ip, ap_identity = key
            target = self._targets.get(target_ip)
            stats = self._buckets.get(key)
            if target is None or stats is None:
                continue
            bucket_end = self._bucket_end(kind, bucket_start)
            pending.append(
                self._summary_payload(
                    kind, bucket_start, bucket_end, target, ap_identity, stats, now
                )
            )
            persisted_keys.append(key)
        # One transaction replaces hundreds of per-bucket connections while the
        # sampler lock is held. Keep every dirty bucket if the batch rolls back.
        if pending:
            self.repository.upsert_ping_summaries(pending)
            self._dirty_buckets.difference_update(persisted_keys)
            self._last_summary_flush_monotonic = time.monotonic()
        # Retain one current bucket per target/kind, rather than a day's worth of
        # minute/AP windows. Late samples reload their persisted totals on demand.
        latest: dict[tuple[str, str], tuple[str, str, str, str]] = {}
        for key in self._buckets:
            kind, start, target_ip, _ = key
            group = (kind, target_ip)
            previous = latest.get(group)
            if previous is None or start >= previous[1]:
                latest[group] = key
        keep = set(latest.values())
        for key in tuple(self._buckets):
            if key not in self._dirty_buckets and (
                key[2] not in self._targets or key not in keep
            ):
                del self._buckets[key]

    def stop(self, *, timeout_seconds: float = 30.0) -> dict[str, Any]:
        started_at = time.monotonic()
        deadline = started_at + max(0.0, float(timeout_seconds))
        worker_deadline = min(deadline, started_at + 8.0)
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            worker.stop_event.set()
        for worker in workers:
            worker.thread.join(timeout=max(0.0, worker_deadline - time.monotonic()))
        alive = [worker for worker in workers if worker.thread.is_alive()]
        if alive:
            with self._lock:
                self._workers = {worker.shard_id: worker for worker in alive}
            return {
                "success": False,
                "worker_count": len(workers),
                "stopped_worker_count": len(workers) - len(alive),
                "alive_worker_ids": [worker.shard_id for worker in alive],
                "fping_processes_exited": False,
                "blocked_component": "probe_workers",
                "sample_count": self.sample_count,
            }
        with self._lock:
            self._workers = {}
            if self.collect_only:
                self._targets.clear()
                self._run_id = ""
                unsealed_count = len(self._unsealed_generations)
                return {
                    "success": True,
                    "worker_count": len(workers),
                    "stopped_worker_count": len(workers),
                    "alive_worker_ids": [],
                    "fping_processes_exited": True,
                    "sample_count": 0,
                    "metadata_persisted": unsealed_count == 0,
                    "unsealed_generation_count": unsealed_count,
                    "blocked_component": "",
                }
            self._flush_sample_projections_locked()
            if self._run_id:
                self.flush_summaries(force=True)
            if self._correlator:
                self._correlator.close()
            self._correlator = None
            closed_file_count = (
                self._raw_writer.open_file_count
                if self._raw_writer is not None
                else 0
            )
            if self._raw_writer is not None:
                self._raw_writer.close()
            metadata_persisted = (
                self._raw_writer.flush_metadata(timeout=max(0.0, deadline - time.monotonic()))
                if self._raw_writer is not None else True
            )
            compressor = self._raw_compressor
            compression_stopped = compressor is None or (
                metadata_persisted and compressor.stop(timeout=max(0.0, deadline - time.monotonic()))
            )
            compression = compressor.snapshot() if compressor is not None else {}
            pending = compression.get("compression_pending_count", 0)
            blocked_component = ""
            if not metadata_persisted:
                blocked_component = "raw_metadata"
            elif not compression_stopped or pending != 0:
                blocked_component = "raw_compression"
            if not blocked_component:
                self._targets = {}
                self._transition_at = {}
                self._run_id = ""
                self._raw_writer = None
                self._raw_compressor = None
            return {
                "success": not blocked_component,
                "worker_count": len(workers),
                "stopped_worker_count": len(workers),
                "alive_worker_ids": [],
                "fping_processes_exited": True,
                "sample_count": self._sample_count,
                "closed_file_count": closed_file_count,
                "metadata_persisted": metadata_persisted,
                "compression_stopped": compression_stopped,
                "blocked_component": blocked_component,
                **compression,
            }

    def latest_mr_rtts(self, run_id: str) -> dict[str, float | None]:
        """Read actual latest observations, bounded to active targets and this run."""
        with self._lock:
            if run_id != self._run_id:
                return {}
            latest: dict[str, tuple[str, float | None]] = {}
            now = datetime.now().astimezone()
            for address, target in self._targets.items():
                observation = self._latest_samples.get(address)
                if observation is None:
                    continue
                observed = _parse_sample_ts(observation[0])
                if (now - observed).total_seconds() > max(10.0, self._timeout_ms / 500.0):
                    continue
                if target.mr_id not in latest or observation[0] > latest[target.mr_id][0]:
                    latest[target.mr_id] = observation
            return {key: value[1] for key, value in latest.items()}

    def target_summaries(self) -> list[dict[str, Any]]:
        with self._lock:
            result = []
            shard_by_target = {
                address: shard.shard_id
                for shard in self._workers.values()
                for address in shard.targets
            }
            for address, target in self._targets.items():
                stats = self._stats.get(address, _Stats())
                result.append(
                    {
                        "target_ip": address,
                        "train_id": target.train_id,
                        "train_no": target.train_no,
                        "mr_id": target.mr_id,
                        "mr_name": target.mr_name,
                        "mr_position_code": target.mr_position_code,
                        "started_at": self._started_at.get(address, ""),
                        "updated_at": datetime.now()
                        .astimezone()
                        .isoformat(timespec="milliseconds"),
                        "shard_id": shard_by_target.get(address, ""),
                        **self._stats_values(stats),
                        "current_ap_name": target.current_ap_name,
                        "station": target.station,
                        "section": target.section,
                    }
                )
            return result

    @property
    def sample_count(self) -> int:
        with self._lock:
            return self._sample_count

    @property
    def target_count(self) -> int:
        with self._lock:
            return len(self._targets)

    @property
    def process_count(self) -> int:
        with self._lock:
            return len(self._workers)

    @property
    def sample_rate_per_second(self) -> float:
        with self._lock:
            cutoff = time.monotonic() - 1.0
            return float(sum(value >= cutoff for value in self._sample_times))

    @property
    def last_sample_at(self) -> str:
        with self._lock:
            return self._last_sample_at

    @property
    def last_sample_write_duration_ms(self) -> float:
        with self._lock:
            return self._last_sample_write_duration_ms

    @property
    def worker_warnings(self) -> list[str]:
        with self._lock:
            return list(self._backend_warnings)

    def _capture_roster(self, targets: tuple[str, ...]) -> HeartbeatRoster:
        if self.v2_output is None:
            return ()
        return tuple((ip, self._targets[ip].mr_id, self._targets[ip].address_role) for ip in targets)

    def _require_no_finished_unsealed_generation_locked(self) -> None:
        if self.collect_only:
            still_writing = {
                worker.generation for worker in self._workers.values() if worker.thread.is_alive()
            }
            if self._unsealed_generations - still_writing:
                raise HeartbeatRawDrainIncomplete()

    def _reconcile_shards(self, addresses: tuple[str, ...]) -> None:
        with self._lock:
            self._require_no_finished_unsealed_generation_locked()
            planned = self._plan_shards(addresses)
            old = dict(self._workers)
            rosters = {shard: self._capture_roster(targets) for shard, targets in planned.items()}
        # Stop changed generations before starting replacements. Retain live
        # workers on timeout so retries/close can still account for resources.
        for shard_id, worker in old.items():
            if planned.get(shard_id) != worker.targets or rosters.get(shard_id) != worker.capture_roster:
                worker.stop_event.set()
                worker.thread.join(timeout=8)
                if worker.thread.is_alive():
                    raise RuntimeError(f"Heartbeat shard stop pending: {shard_id}")
        with self._lock:
            # A changed shard can exit with a failed seal while joining above.
            # Do not let roster changes or expired retry backoff hide it.
            self._require_no_finished_unsealed_generation_locked()
            replacements: dict[str, _ShardWorker] = {}
            for shard_id, shard_targets in planned.items():
                current = old.get(shard_id)
                if (
                    current
                    and current.targets == shard_targets
                    and current.capture_roster == rosters[shard_id]
                    and current.thread.is_alive()
                ):
                    replacements[shard_id] = current
                    continue
                if time.monotonic() < self._shard_retry_at.get(shard_id, 0):
                    if current is not None:
                        replacements[shard_id] = current
                    continue
                worker = self._start_worker(shard_id, shard_targets)
                replacements[shard_id] = worker
            self._workers = replacements
            for shard_id in set(self._shard_errors) - set(planned):
                self._shard_errors.pop(shard_id, None)
                self._shard_retry_at.pop(shard_id, None)
                self._shard_failures.pop(shard_id, None)
        for worker in replacements.values():
            if all(worker is not existing for existing in old.values()):
                worker.started_event.wait(timeout=2)
        for shard_id, worker in old.items():
            if replacements.get(shard_id) is not worker:
                worker.stop_event.set()
                worker.thread.join(timeout=8)
                if not self.collect_only:
                    self.repository.add_event(
                        run_id=self._run_id,
                        event_type="ping_shard_restarted",
                        title="心跳检测分片已按目标变化重建",
                        details={"shard_id": shard_id, "targets": list(worker.targets)},
                    )

    def _recover_open_segments(self, run_id: str) -> None:
        root = self.repository.db_path.parent.resolve()
        now = datetime.now().astimezone().isoformat(timespec="milliseconds")
        for row in self.repository.list_open_ping_segments(run_id):
            path = (root / str(row.get("relative_path") or "")).resolve()
            try:
                path.relative_to(root)
                valid = path.is_file() and not path.is_symlink()
            except ValueError:
                valid = False
            self.repository.upsert_ping_segment(
                {
                    "segment_id": row["segment_id"],
                    "site_id": self.site_id,
                    "run_id": run_id,
                    "shard_id": row["shard_id"],
                    "relative_path": row.get("relative_path", ""),
                    "started_at": row.get("started_at", ""),
                    "ended_at": now,
                    "target_count": int(row.get("target_count") or 0),
                    "sample_count": int(row.get("sample_count") or 0),
                    "size_bytes": path.stat().st_size if valid else 0,
                    "sha256": _sha256(path) if valid else "",
                    "status": "RECOVERED" if valid else "MISSING",
                    "created_at": row.get("created_at", now),
                    "updated_at": now,
                }
            )

    def _plan_shards(self, addresses: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
        remaining = set(addresses)
        planned: dict[str, tuple[str, ...]] = {}
        new_addresses = [
            value
            for value in addresses
            if all(value not in shard.targets for shard in self._workers.values())
        ]
        for shard_id, worker in sorted(self._workers.items()):
            kept = [value for value in worker.targets if value in remaining][:self._shard_size]
            while len(kept) < self._shard_size and new_addresses:
                value = new_addresses.pop(0)
                if value in remaining and value not in kept:
                    kept.append(value)
            if kept:
                planned[shard_id] = tuple(kept)
                remaining.difference_update(kept)
        index = 1
        while remaining:
            shard_id = f"shard-{index:03d}"
            while shard_id in planned:
                index += 1
                shard_id = f"shard-{index:03d}"
            group = tuple(sorted(remaining)[: self._shard_size])
            planned[shard_id] = group
            remaining.difference_update(group)
            index += 1
        return planned

    def _start_worker(self, shard_id: str, targets: tuple[str, ...]) -> _ShardWorker:
        generation = capture_generation() if self.v2_output is not None else uuid.uuid4().hex[:8]
        roster = self._capture_roster(targets)
        stop_event = threading.Event()
        started_event = threading.Event()
        thread = threading.Thread(
            target=self._worker_loop,
            args=(shard_id, generation, targets, stop_event, started_event),
            kwargs={"capture_roster": roster} if self.v2_output is not None else {},
            name=f"fleet-ping-{shard_id}-{generation}",
            daemon=True,
        )
        worker = _ShardWorker(
            shard_id, generation, targets, stop_event, started_event, thread, roster
        )
        for address in (() if self.collect_only else targets):
            if address not in self._started_at:
                now = datetime.now().astimezone().isoformat(timespec="milliseconds")
                self._started_at[address] = (
                    self.repository.ensure_ping_target_activation(
                        self._run_id, address, now
                    )
                )
        thread.start()
        return worker

    def _worker_loop(
        self,
        shard_id: str,
        generation: str,
        targets: tuple[str, ...],
        stop_event: threading.Event,
        started_event: threading.Event,
        *,
        capture_roster: HeartbeatRoster = (),
    ) -> None:
        started_event.set()
        native = self.runner is run_fping_v5_json
        buffers = {} if self.collect_only else {
            target: _ProbeResults(0 if native else None, self._timeout_ms, self._period_ms)
            for target in targets
        }

        expected_targets = {ip: (mr, role) for ip, mr, role in capture_roster}

        def record(result: FpingV5Sample, gap: tuple[int, int] | None) -> None:
            self._record_sample(
                result, shard_id, generation=generation, sequence_gap=gap,
                **({"expected_address_identity": expected_targets[result.target]} if capture_roster else {}),
            )

        try:
            capture_kwargs = {}
            if self.v2_output is not None:
                if not native:
                    raise ValueError("V2 Heartbeat requires the native bytes-capable runner")
                self.v2_output.guard(self.site_id, self._output_dir, self.repository.db_path)
                capture = self.v2_output.bind(
                    site=self.site_id, session=self._capture_session, generation=generation,
                    roster=capture_roster,
                )
                if capture.persist_timed is not None:
                    capture_kwargs["persist_timed_output"] = capture.persist_timed
                else:
                    capture_kwargs["persist_output"] = capture.persist
                if self.collect_only:
                    capture_kwargs["parse_output"] = False
                    with self._lock:
                        self._unsealed_generations.add(generation)
            try:
                for sample in self.runner(
                    target="",
                    targets=list(targets),
                    period_ms=self._period_ms,
                    timeout_ms=self._timeout_ms,
                    packet_size=self._packet_size,
                    count_json=None,
                    stop_event=stop_event,
                    **({"native_timestamps": True} if native else {}),
                    **capture_kwargs,
                ):
                    if self.collect_only:
                        raise FpingOutputError("raw-only Heartbeat runner unexpectedly produced a parsed sample")
                    if stop_event.is_set():
                        break
                    if sample.ok is None or sample.target not in buffers:
                        continue
                    for result, gap in buffers[sample.target].push(sample, time.monotonic_ns()):
                        record(result, gap)
            finally:
                for buffer in buffers.values():
                    for result, gap in buffer.drain(time.monotonic_ns(), closing=True):
                        record(result, gap)
            if not stop_event.is_set():
                raise RuntimeError("fping sample stream ended unexpectedly")
            if self.collect_only:
                try:
                    capture.seal()
                except Exception as exc:
                    raise FpingOutputError("Heartbeat raw generation seal unconfirmed") from exc
                with self._lock:
                    self._unsealed_generations.discard(generation)
        except Exception as exc:
            if stop_event.is_set() and not self.collect_only and not isinstance(exc, FpingOutputError):
                return
            with self._lock:
                failures = self._shard_failures.get(shard_id, 0) + 1
                self._shard_failures[shard_id] = failures
                self._shard_errors[shard_id] = f"{shard_id}: {type(exc).__name__}: {exc}"
                self._shard_retry_at[shard_id] = time.monotonic() + min(30, 2 ** min(failures, 5))
            if not self.collect_only:
                self.repository.add_event(
                    run_id=self._run_id,
                    event_type="ping_shard_failed",
                    severity="error",
                    title="心跳检测分片运行失败",
                    message=f"{exc.__class__.__name__}: {exc}",
                    details={"shard_id": shard_id, "target_count": len(targets)},
                )
            self.repository.add_health_event(
                run_id=self._run_id,
                component="heartbeat",
                severity="error",
                code="HEARTBEAT_SHARD_FAILED",
                message=f"{exc.__class__.__name__}: {exc}",
                details={"shard_id": shard_id, "target_count": len(targets)},
            )

    def _record_sample(
        self, sample: FpingV5Sample, shard_id: str, *,
        generation: str = "", sequence_gap: tuple[int, int] | None = None,
        expected_address_identity: tuple[str, str] | None = None,
    ) -> None:
        with self._lock:
            target = self._targets.get(sample.target)
            if target is None or not self._run_id or sample.ok is None:
                return
            if expected_address_identity is not None and (target.mr_id, target.address_role) != expected_address_identity:
                return
            if len(self._projection_rows) >= 256:
                self._flush_sample_projections_locked()
            ts = _parse_sample_ts(sample.ts)
            self._sample_times.append(time.monotonic())
            self._last_sample_at = ts.isoformat(timespec="milliseconds")
            self._shard_errors.pop(shard_id, None)
            self._shard_retry_at.pop(shard_id, None)
            self._shard_failures.pop(shard_id, None)
            activation_started_at = self._started_at.get(sample.target, "")
            warmup_ignored = self._is_warmup(ts, activation_started_at)
            transition_context = self._transition_context(
                ts, self._transition_at.get(sample.target, "")
            )
            seq = sample.seq if sample.seq is not None else self._sample_count + 1
            sample_id = f"{self._run_id}:{sample.target}:{generation}:{seq}:{sample.ts}"
            payload = {
                "report_schema": 2,
                "sample_id": sample_id,
                "ts": ts.isoformat(timespec="milliseconds"),
                "site_id": self.site_id,
                "automation_run_id": self._run_id,
                "target_ip": sample.target,
                "train_id": target.train_id,
                "train_no": target.train_no,
                "mr_id": target.mr_id,
                "mr_name": target.mr_name,
                "mr_position_code": target.mr_position_code,
                "mr_role": target.mr_position_code,
                "device_id": target.device_id,
                "device_uuid": target.mr_id,
                "seq": sample.seq,
                "ok": bool(sample.ok),
                "rtt_ms": sample.rtt_ms,
                "timeout_ms": sample.timeout_ms,
                "packet_size": sample.size or self._packet_size,
                "backend": sample.backend,
                "error": sample.error,
                "shard_id": shard_id,
                "current_ap_identity": target.current_ap_identity,
                "current_ap_name": target.current_ap_name,
                "current_ap_mac": target.current_ap_mac,
                "station": target.station,
                "section": target.section,
                "mileage": target.mileage,
                "rssi": target.rssi,
                "ac_snapshot_id": target.ac_snapshot_id,
                "ac_received_at": target.ac_received_at,
                "position_quality": (
                    "MATCHED"
                    if target.current_ap_identity
                    or target.current_ap_name
                    or target.station
                    or target.section
                    else "UNKNOWN"
                ),
                "ap_transition_context": transition_context,
                "warmup_ignored": warmup_ignored,
                "target_activation_started_at": activation_started_at,
            }
            if expected_address_identity is not None:
                payload["address_role"] = target.address_role
            if generation:
                payload["probe_generation"] = generation
            if target.ac_received_at and self._correlator is not None:
                location_time = _parse_sample_ts(target.ac_received_at)
                if (ts - location_time).total_seconds() > self._correlator.tolerance_seconds:
                    payload["report_position_stale"] = True
            if sequence_gap:
                payload["missing_probe_sequences"] = sequence_gap
            timing = _native_probe_timing(sample)
            if timing:
                payload["probe_timing"] = {**timing, "python_processed_monotonic_ns": time.monotonic_ns()}
            if generation or sequence_gap or self._durable_projection:
                sample = replace(sample, raw={
                    **sample.raw, "_ground_probe_generation": generation, "_ground_sequence_gap": sequence_gap,
                    "_ground_projection_sample_id": sample_id if self._durable_projection else "",
                })
            callback = self.sample_callback
            if callback is not None:
                try:
                    payload.update(callback(target, sample) or {})
                except Exception as exc:
                    self.repository.add_event(
                        run_id=self._run_id,
                        event_type="heartbeat_sample_callback_failed",
                        severity="error",
                        title="心跳样本状态更新失败",
                        message=f"{exc.__class__.__name__}: {exc}",
                        details={"target_ip": sample.target, "mr_id": target.mr_id},
                    )
            if self._durable_projection:
                payload.setdefault("_heartbeat_projection", {"issue": "Heartbeat state unavailable at collection"})
            if self._raw_writer is not None:
                write_started = time.monotonic()
                file_id, line_number = self._raw_writer.write(payload, ts)
                if self._durable_projection:
                    projection = payload.get("_heartbeat_projection")
                    self._projection_rows.append({
                        "file_id": file_id, "line_number": line_number, "sample_id": sample_id,
                        "projection": projection, "issue": projection.get("issue", ""),
                    })
                self._last_sample_write_duration_ms = (
                    time.monotonic() - write_started
                ) * 1000.0
            self._stats.setdefault(sample.target, _Stats()).add(
                sample, ignored=warmup_ignored
            )
            if not warmup_ignored:
                self._latest_samples[sample.target] = (ts.isoformat(), sample.rtt_ms if sample.ok else None)
                for removed_address in self._latest_samples.keys() - self._targets.keys():
                    self._latest_samples.pop(removed_address, None)
            for kind, bucket_start, ap_identity in self._bucket_keys(ts, target):
                key = (kind, bucket_start, sample.target, ap_identity)
                stats = self._buckets.get(key)
                if stats is None:
                    persisted = self.repository.get_ping_summary(
                        self._run_id,
                        bucket_kind=kind,
                        bucket_start=bucket_start,
                        target_ip=sample.target,
                        ap_identity=ap_identity,
                    )
                    stats = self._stats_from_summary(persisted or {})
                    self._buckets[key] = stats
                stats.add(sample, ignored=warmup_ignored)
                self._dirty_buckets.add(key)
            if self._correlator and not warmup_ignored:
                context = {
                    **target.__dict__,
                    "ap_transition_at": self._transition_at.get(sample.target, ""),
                }
                self._correlator.correlate(payload, context)
            # Publish the sample count only after the callback has consumed the
            # sample. Heartbeat consumers use this counter as a lightweight
            # completion signal before reading their persisted snapshot; doing
            # it earlier allowed that reader to observe a count whose callback
            # was still in flight.
            self._sample_count += 1

    def _flush_sample_projections_locked(self) -> None:
        if not self._projection_rows:
            return
        checkpoints = {row["file_id"]: row["line_number"] for row in self._projection_rows}
        if self._raw_writer is not None:
            self._raw_writer.flush_through(checkpoints, durable=True)
        self.repository.apply_heartbeat_projections(self._run_id, self._projection_rows)
        self._projection_rows.clear()

    @contextmanager
    def projection_barrier(self):
        """Exclude probe mutation while the scheduler captures lifecycle state."""
        with self._lock:
            if not self.collect_only:
                self._flush_sample_projections_locked()
            yield

    def _bucket_keys(self, ts: datetime, target: FleetPingTarget):
        if self._bucket_timezone is not None:
            ts = ts.astimezone(self._bucket_timezone) if ts.tzinfo else ts.replace(tzinfo=self._bucket_timezone)
        minute = ts.replace(second=0, microsecond=0)
        five = minute.replace(minute=(minute.minute // 5) * 5)
        daily = ts.replace(hour=0, minute=0, second=0, microsecond=0)
        ac_start = target.ac_received_at or minute.isoformat(timespec="seconds")
        ap_start = target.same_ap_since or minute.isoformat(timespec="seconds")
        return (
            ("1m", minute.isoformat(timespec="seconds"), ""),
            ("5m", five.isoformat(timespec="seconds"), ""),
            ("ac_poll", ac_start, str(target.ac_snapshot_id or "")),
            ("ap_segment", ap_start, target.current_ap_identity),
            ("daily", daily.isoformat(timespec="seconds"), ""),
        )

    def _summary_payload(self, kind, start, end, target, ap_identity, stats, now):
        values = self._stats_values(stats)
        return {
            "site_id": self.site_id,
            "run_id": self._run_id,
            "bucket_kind": kind,
            "bucket_start": start,
            "bucket_end": end,
            "target_ip": target.target_ip,
            "train_id": target.train_id,
            "train_no": target.train_no,
            "mr_id": target.mr_id,
            "mr_position_code": target.mr_position_code,
            "ac_snapshot_id": target.ac_snapshot_id,
            "ap_identity": ap_identity,
            "raw_sample_count": values["raw_sample_count"],
            "warmup_ignored_count": values["warmup_ignored_count"],
            "sent_count": values["sent_count"],
            "success_count": values["success_count"],
            "loss_count": values["loss_count"],
            "loss_rate_percent": values["loss_rate_percent"],
            "min_rtt_ms": values["min_rtt_ms"],
            "avg_rtt_ms": values["avg_rtt_ms"],
            "max_rtt_ms": values["max_rtt_ms"],
            "continuous_loss_max_count": values["continuous_loss_max_count"],
            "continuous_loss_max_seconds": values["continuous_loss_max_seconds"],
            "created_at": now,
        }

    def _stats_values(self, stats: _Stats) -> dict[str, Any]:
        return {
            "raw_sample_count": stats.raw,
            "effective_sample_count": stats.sent,
            "warmup_ignored_count": stats.ignored,
            "sent_count": stats.sent,
            "success_count": stats.success,
            "loss_count": stats.loss,
            "loss_rate_percent": round(stats.loss * 100 / stats.sent, 4)
            if stats.sent
            else 0.0,
            "min_rtt_ms": stats.min_rtt,
            "avg_rtt_ms": round(stats.rtt_sum / stats.success, 4)
            if stats.success
            else None,
            "max_rtt_ms": stats.max_rtt,
            "continuous_loss_max_count": stats.max_loss,
            "continuous_loss_max_seconds": round(
                stats.max_loss * self._period_ms / 1000, 3
            ),
        }

    @staticmethod
    def _stats_from_summary(row: dict[str, Any]) -> _Stats:
        success = int(row.get("success_count") or 0)
        average = row.get("avg_rtt_ms")
        return _Stats(
            raw=int(row.get("raw_sample_count") or 0),
            ignored=int(row.get("warmup_ignored_count") or 0),
            sent=int(row.get("sent_count") or 0),
            success=success,
            loss=int(row.get("loss_count") or 0),
            rtt_sum=float(average or 0.0) * success,
            min_rtt=(
                float(row["min_rtt_ms"])
                if row.get("min_rtt_ms") is not None
                else None
            ),
            max_rtt=(
                float(row["max_rtt_ms"])
                if row.get("max_rtt_ms") is not None
                else None
            ),
            max_loss=int(row.get("continuous_loss_max_count") or 0),
        )

    @staticmethod
    def _copy_stats(stats: _Stats) -> _Stats:
        return _Stats(**stats.__dict__)

    def _is_warmup(self, ts: datetime, activated_at: str) -> bool:
        if self._warmup_seconds <= 0 or not activated_at:
            return False
        try:
            activated = datetime.fromisoformat(activated_at)
            if activated.tzinfo is None:
                activated = activated.astimezone()
        except ValueError:
            return False
        return (ts - activated).total_seconds() < self._warmup_seconds

    def _transition_context(self, ts: datetime, transition_at: str) -> str:
        if not transition_at:
            return ""
        try:
            transition = datetime.fromisoformat(transition_at)
            if transition.tzinfo is None:
                transition = transition.astimezone()
        except ValueError:
            return ""
        delta = (ts - transition).total_seconds()
        if -self._switch_before_seconds <= delta < 0:
            return "BEFORE_AP_TRANSITION"
        if 0 <= delta <= self._switch_after_seconds:
            return "AFTER_AP_TRANSITION"
        return ""

    def _bucket_end(self, kind: str, start: str) -> str:
        try:
            value = datetime.fromisoformat(start)
        except ValueError:
            return start
        if self._bucket_timezone is not None and value.tzinfo is not None:
            value = value.astimezone(self._bucket_timezone)
        delta = {
            "1m": timedelta(minutes=1),
            "5m": timedelta(minutes=5),
            "daily": timedelta(days=1),
        }.get(kind, timedelta(seconds=0))
        return (value + delta).isoformat(timespec="seconds") if delta else start

    def _configured_timezone(self) -> tzinfo | None:
        try:
            configured = getattr(self.repository.get_profile(), "timezone", "")
            if isinstance(configured, str) and configured.strip():
                return resolve_timezone(configured)
        except (AttributeError, TypeError, ValueError):
            pass
        # Test doubles and legacy repositories without a profile retain the
        # timestamp's own offset until a configured business timezone exists.
        return None


def _parse_sample_ts(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
        return result if result.tzinfo else result.astimezone()
    except ValueError:
        return datetime.now().astimezone()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


__all__ = ["FleetPingSupervisor", "FleetPingTarget"]
