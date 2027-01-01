"""Resource decisions for bounded V2 capture, independent of metrics probes."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import isfinite

_MIB = 1024 * 1024


def _is_finite(value: int | float) -> bool:
    # math.isfinite converts integers to float; out-of-range integers are
    # invalid measurements/thresholds, not unhandled conversion errors.
    try:
        return isfinite(value)
    except OverflowError:
        return False


class ResourceAction(str, Enum):
    NORMAL = "NORMAL"
    DEFER_ANALYSIS = "DEFER_ANALYSIS"
    HOLD_NEW_CAPTURE = "HOLD_NEW_CAPTURE"
    STOP_CAPTURE = "STOP_CAPTURE"


@dataclass(frozen=True, slots=True)
class ResourceSample:
    disk_free_bytes: int
    cpu_percent: float | None = None
    rss_bytes: int | None = None
    open_connections: int | None = None
    pending_locators: int | None = None
    persistence_latency_ms: float | None = None
    sqlite_wait_ms: float | None = None
    # Measurement of confirmed writes, not a disk capacity estimate.
    durable_bytes_per_second: float | None = None
    write_failed: bool = False

    def __post_init__(self):
        if type(self.disk_free_bytes) is not int or self.disk_free_bytes < 0 or type(self.write_failed) is not bool:
            raise ValueError("invalid disk evidence")
        for n in (self.rss_bytes, self.open_connections, self.pending_locators):
            if n is not None and (type(n) is not int or n < 0):
                raise ValueError("invalid resource count")
        for n in (self.cpu_percent, self.persistence_latency_ms, self.sqlite_wait_ms, self.durable_bytes_per_second):
            if n is not None and (type(n) not in (float, int) or n < 0 or not _is_finite(n)):
                raise ValueError("invalid measured resource")
        if self.cpu_percent is not None and self.cpu_percent > 100:
            raise ValueError("CPU sample must be normalized to 0–100%")


@dataclass(frozen=True, slots=True)
class ResourceBudget:
    disk_reserve_bytes: int = 128 * _MIB
    disk_soft_bytes: int = 512 * _MIB
    rss_soft_bytes: int = 512 * _MIB
    cpu_soft_percent: float = 85
    max_connections: int = 16
    max_pending_locators: int = 128
    max_raw_wait_ms: float = 200
    max_sqlite_wait_ms: float = 100

    def __post_init__(self):
        for n in (self.disk_reserve_bytes, self.disk_soft_bytes, self.rss_soft_bytes,
                  self.max_connections, self.max_pending_locators):
            if type(n) is not int or n < 1:
                raise ValueError("positive resource budget required")
        if self.disk_reserve_bytes >= self.disk_soft_bytes:
            raise ValueError("soft disk bound must exceed reserved hard bound")
        for n in (self.cpu_soft_percent, self.max_raw_wait_ms, self.max_sqlite_wait_ms):
            if type(n) not in (int, float) or n <= 0 or not _is_finite(n):
                raise ValueError("positive finite threshold required")
        if self.cpu_soft_percent > 100:
            raise ValueError("CPU threshold exceeds normalized metric")


@dataclass(frozen=True, slots=True)
class Pressure:
    action: ResourceAction
    reasons: tuple[str, ...]

    @property
    def may_start_capture(self) -> bool:
        return self.action in (ResourceAction.NORMAL, ResourceAction.DEFER_ANALYSIS)

    @property
    def connection_limited(self) -> bool:
        return self.action is ResourceAction.HOLD_NEW_CAPTURE and self.reasons == ("CONNECTION_LIMIT",)

    @property
    def may_start_analysis(self) -> bool:
        return self.action is ResourceAction.NORMAL


def decide_pressure(sample: ResourceSample, budget: ResourceBudget = ResourceBudget()) -> Pressure:
    """Do not create work when blocked; finish any response already received."""
    if type(sample) is not ResourceSample or type(budget) is not ResourceBudget:
        raise ValueError("typed resource evidence and budget required")
    hard = []
    if sample.write_failed:
        hard.append("WRITE_FAILED")
    if sample.disk_free_bytes <= budget.disk_reserve_bytes:
        hard.append("DISK_RESERVE")
    if hard:
        return Pressure(ResourceAction.STOP_CAPTURE, tuple(hard))
    queued = []
    if sample.open_connections is not None and sample.open_connections >= budget.max_connections:
        queued.append("CONNECTION_LIMIT")
    if sample.pending_locators is not None and sample.pending_locators >= budget.max_pending_locators:
        queued.append("DURABLE_BACKLOG_LIMIT")
    if sample.persistence_latency_ms is not None and sample.persistence_latency_ms >= budget.max_raw_wait_ms:
        queued.append("PERSISTENCE_SLOW")
    if queued:
        return Pressure(ResourceAction.HOLD_NEW_CAPTURE, tuple(queued))
    defer = []
    if sample.disk_free_bytes <= budget.disk_soft_bytes:
        defer.append("DISK_SOFT")
    if sample.rss_bytes is not None and sample.rss_bytes >= budget.rss_soft_bytes:
        defer.append("RSS_SOFT")
    if sample.cpu_percent is not None and sample.cpu_percent >= budget.cpu_soft_percent:
        defer.append("CPU_SOFT")
    if sample.sqlite_wait_ms is not None and sample.sqlite_wait_ms >= budget.max_sqlite_wait_ms:
        defer.append("SQLITE_SLOW")
    return Pressure(ResourceAction.DEFER_ANALYSIS if defer else ResourceAction.NORMAL, tuple(defer))
