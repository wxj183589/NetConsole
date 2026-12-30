"""Formal Catalog admission for finite, separately Host-approved collectors."""

from collections.abc import Callable, Iterator
from concurrent.futures import CancelledError, TimeoutError
from contextlib import contextmanager
from threading import Event, Lock
from pathlib import Path
from shutil import disk_usage
from time import monotonic

from fastapi import HTTPException

from netconsole.core.v2_collection_scheduler import CollectionScheduler, ScheduleAdmission, CollectionPrelaunchResourceBlocked
from netconsole.core.v2_collection_resources import Pressure, ResourceAction, ResourceBudget, ResourceSample, decide_pressure
from netconsole.services.v2_collection_resource_probe import _cpu_ticks, _cpu_percent, _rss_bytes

_RAW_LIMIT = 4 * 1024 * 1024
_RAW_BUDGET = 4 * _RAW_LIMIT
_DISK_BUDGET = ResourceBudget()
_QUEUE_START_SECONDS = 5
_NO_STORE = {"Cache-Control": "no-store"}


def catalog_disk_resource_status(data_root: Path) -> dict:
    """Measure the selected native volume; reserve headroom for all finite Raw."""
    try:
        free = disk_usage(data_root).free
        pressure = decide_pressure(ResourceSample(max(0, free - _RAW_BUDGET)), _DISK_BUDGET)
    except (OSError, TypeError, ValueError, RuntimeError):
        free = None
        pressure = Pressure(ResourceAction.STOP_CAPTURE, ("DISK_PROBE_FAILED",))
    return {
        "free_bytes": free, "finite_raw_headroom_bytes": _RAW_BUDGET,
        "minimum_remaining_bytes": _DISK_BUDGET.disk_reserve_bytes,
        "action": pressure.action.value, "reasons": list(pressure.reasons),
    }


class CatalogRuntimeResourceProbe:
    """Sample the selected volume, host CPU, backend RSS and local Syslog TCP handlers."""
    def __init__(self, data_root: Path, *, syslog_tcp_connections: Callable[[], int | None] | None = None):
        self.data_root = data_root
        self._syslog_tcp_connections = syslog_tcp_connections
        self._prior_cpu = None
        self._lock = Lock()

    def disk_status(self) -> dict:
        return catalog_disk_resource_status(self.data_root)

    def status(self) -> dict:
        with self._lock:
            observed = self.disk_status()
            ticks = _cpu_ticks()
            cpu = _cpu_percent(ticks, self._prior_cpu)
            self._prior_cpu = ticks
            rss = _rss_bytes()
            connections = self._syslog_tcp_connections() if self._syslog_tcp_connections is not None else None
            observed.update(host_cpu_percent=cpu, backend_rss_bytes=rss, syslog_tcp_active_connections=connections)
            if observed["free_bytes"] is not None:
                pressure = decide_pressure(ResourceSample(
                    max(0, observed["free_bytes"] - _RAW_BUDGET), cpu_percent=cpu, rss_bytes=rss,
                    open_connections=connections,
                ), _DISK_BUDGET)
                observed.update(action=pressure.action.value, reasons=list(pressure.reasons))
            return observed

    def __call__(self) -> Pressure:
        observed = self.status()
        return Pressure(ResourceAction(observed["action"]), tuple(observed["reasons"]))


@contextmanager
def open_catalog_collection_scheduler(*, runtime_shared: bool = False, data_root: Path | None = None,
                                      resource_probe: CatalogRuntimeResourceProbe | None = None) -> Iterator[CollectionScheduler]:
    # Legacy grants keep one finite worker. The enrolled parent-native
    # broker supports two device owners, independent Raw slots, and a short
    # SQLite transaction gate. Unconverted finite owners retain an exclusive
    # scheduler barrier until their full native writer path is verified.
    if resource_probe is not None and (type(resource_probe) is not CatalogRuntimeResourceProbe or resource_probe.data_root != data_root):
        raise ValueError("formal resource probe differs from selected native volume")
    probe = resource_probe if resource_probe is not None else CatalogRuntimeResourceProbe(data_root) if data_root is not None else None
    scheduler = CollectionScheduler(max_active=2 if runtime_shared else 1, max_queue=4,
                                    raw_budget_bytes=_RAW_BUDGET,
                                    resource_probe=probe)
    try:
        yield scheduler
    finally:
        scheduler.shutdown()


def catalog_collection_job_id(operation: str, site_id: int, device_id: int) -> str:
    return f"{operation}:{site_id}:{device_id}"


def wait_for_catalog_connection_capacity(
    scheduler: CollectionScheduler, stop: Event, lease_active: Callable[[], bool],
) -> bool:
    """Keep an active cycle cancellable without consuming a finite ticket."""
    while not stop.is_set() and lease_active() and not scheduler.admission_closed:
        if not scheduler.resource_pressure().connection_limited:
            return True
        stop.wait(0.1)
    return False


class CatalogCollectionNotStarted(HTTPException):
    """Exact finite ticket never reached its native owner."""
    def __init__(self, detail: str, *, admission: str | None = None):
        self.admission = admission
        super().__init__(503, detail, headers=_NO_STORE)


def run_catalog_collection(
    scheduler: CollectionScheduler, *, operation: str, site_id: int, device_id: int,
    lease_active: Callable[[], bool], run: Callable[[], dict], runtime_shared_owner: bool = False,
    dependency_keys: tuple[str,...] = (),
    owner_token: object | None = None,
    connection_hold_stop: Event | None = None,
) -> dict:
    """Dispatch only after route and Host scope validation; join started work.

    The owner still independently checks its protected grant, credentials,
    durable Tasks/Raw and native reservations. The scheduler supplies no such
    authority. Expire a pending request without beginning a hidden collection;
    once running, always await the owner's actual outcome.
    """
    job_id = catalog_collection_job_id(operation, site_id, device_id)

    def stopped():
        return not lease_active() or connection_hold_stop is not None and connection_hold_stop.is_set()

    def dispatch(stop: Event) -> dict:
        nonlocal owner_started
        if stop.is_set() or monotonic() >= deadline or stopped():
            raise CatalogCollectionNotStarted("collection admission expired or stopped before start")
        owner_started = True
        return run()

    while True:
        if connection_hold_stop is not None and stopped():
            raise CatalogCollectionNotStarted("collection admission stopped before start")
        deadline = monotonic() + _QUEUE_START_SECONDS
        owner_started = False
        future = None
        try:
            admission, future = scheduler.submit(
                job_id, f"{site_id}:{device_id}", dispatch, estimated_raw_bytes=_RAW_LIMIT,
                exclusive=operation != "QUICK_PING" and not (runtime_shared_owner and operation in {"SWITCH_LLDP","SWITCH_PORT_INVENTORY","AC_FIT_AP_RESOURCES","MR_MESH_LINK","AC_MESH_LINK"}),
                dependency_keys=dependency_keys, owner_token=owner_token,
                raise_resource_blocked=connection_hold_stop is not None,
            )
            if admission != ScheduleAdmission.ACCEPTED or future is None:
                raise CatalogCollectionNotStarted(f"collection admission unavailable: {admission}", admission=admission)
            try:
                return future.result(timeout=max(0.0, deadline - monotonic()))
            except TimeoutError:
                if scheduler.cancel_pending(job_id, future):
                    raise CatalogCollectionNotStarted("collection queue start deadline exceeded") from None
                # Once started, only the owner's result can prove it drained.
                return future.result()
        except CollectionPrelaunchResourceBlocked as blocked:
            if owner_started:
                raise
            if connection_hold_stop is not None and blocked.pressure.connection_limited:
                if wait_for_catalog_connection_capacity(scheduler, connection_hold_stop, lease_active):
                    continue
                raise CatalogCollectionNotStarted("collection admission stopped before start") from None
            raise CatalogCollectionNotStarted(
                f"collection not started: {blocked.admission} ({','.join(blocked.reasons)})",
                admission=blocked.admission,
            ) from None
        except CancelledError:
            if future is None or not future.cancelled():
                raise
            raise CatalogCollectionNotStarted("collection admission stopped before start") from None
