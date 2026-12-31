"""Formal Desktop owner contract for integer V2 Heartbeat."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from ipaddress import ip_address
from threading import Event, Lock, Thread

from netconsole.core.ping.fping_v5_runner import FpingLaunchScope, run_fping_v5_json
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import require_id
from netconsole.services.job_center.process_budget import ProcessBudget, default_process_budget


class HeartbeatDurableRawFacts:
    """Host-owned Raw/Facts boundary; no filesystem path crosses the adapter."""

    def admit(self, site_id: int, run_id: int, target: str) -> None:
        raise NotImplementedError

    def persist_raw_fact(self, payload: bytes, received_at: str, timeout_ms: int) -> None:
        raise NotImplementedError

    def read_facts(self) -> tuple[Mapping[str, object], ...]:
        raise NotImplementedError

    def collection_tasks(self) -> tuple[Mapping[str, object], ...]:
        return ()

    def close_after_confirmed_exit(self) -> None:
        """Release any held durable owner only after runner drain and child exit."""


HeartbeatRunner = Callable[..., None]


@dataclass(frozen=True, slots=True)
class LaunchScopedHeartbeatRunner:
    """Explicit host-only opt-in for runners consuming an exact launch scope."""

    run: HeartbeatRunner


@dataclass(frozen=True, slots=True)
class TrustedIntegerHeartbeatDesktopApproval:
    """Typed host approval; renderer data and TEST manifests are not accepted."""

    site_id: int
    run_id: int
    target: str
    period_ms: int
    timeout_ms: int
    durable: HeartbeatDurableRawFacts

    def __post_init__(self) -> None:
        site_id = require_id(self.site_id)
        require_id(self.run_id)
        try:
            address = ip_address(self.target)
        except ValueError as exc:
            raise ValueError("Heartbeat approval requires a canonical IP target") from exc
        if str(address) != self.target or address.is_unspecified or address.is_multicast:
            raise ValueError("Heartbeat approval requires a usable canonical IP target")
        if (
            type(self.period_ms) is not int or not 1 <= self.period_ms <= 60_000
            or type(self.timeout_ms) is not int or not 1 <= self.timeout_ms <= 60_000
            or not all(
                callable(getattr(self.durable, name, None))
                for name in ("admit", "persist_raw_fact", "read_facts")
            )
        ):
            raise TypeError("Heartbeat Desktop requires approved Raw/Facts durability")
        object.__setattr__(self, "site_id", site_id)


def _run_fping_v5(
    approval: TrustedIntegerHeartbeatDesktopApproval,
    stop_event: Event,
    process_observer: Callable[[object], None],
    persist: Callable[[bytes, str, int], None],
) -> None:
    """Run the existing bounded fping v5 stream until the owner stops it."""
    for _ in run_fping_v5_json(
        target=approval.target,
        period_ms=approval.period_ms,
        timeout_ms=approval.timeout_ms,
        count_json=None,
        stop_event=stop_event,
        process_observer=process_observer,
        parse_output=False,
        persist_timed_output=persist,
    ):
        pass


class IntegerHeartbeatDesktopRuntime:
    """Callable Desktop owner with durable Raw/Facts readback."""

    def __init__(
        self,
        approval: TrustedIntegerHeartbeatDesktopApproval,
        *,
        runner: HeartbeatRunner | LaunchScopedHeartbeatRunner | None = None,
        process_budget: ProcessBudget | None = None,
    ) -> None:
        if runtime_mode() is not RuntimeMode.DESKTOP:
            raise PermissionError("formal integer Heartbeat requires RuntimeMode.DESKTOP")
        if type(approval) is not TrustedIntegerHeartbeatDesktopApproval:
            raise TypeError("formal integer Heartbeat host approval is required")
        if type(runner) is LaunchScopedHeartbeatRunner:
            if not callable(runner.run):
                raise TypeError("scoped Heartbeat Desktop runner must be callable")
        elif runner is not None and not callable(runner):
            raise TypeError("Heartbeat Desktop runner must be callable")
        if process_budget is not None and type(process_budget) is not ProcessBudget:
            raise TypeError("Heartbeat Desktop process budget must be ProcessBudget")
        self._approval = approval
        self._runner = runner or _run_fping_v5
        self._budget = process_budget or default_process_budget()
        self._lock = Lock()
        self._launch_scope = FpingLaunchScope() if type(runner) is LaunchScopedHeartbeatRunner else None
        self._stop = self._launch_scope.stop_event if self._launch_scope is not None else Event()
        self._thread: Thread | None = None
        self._child: object | None = None
        self._runner_finished = False
        self._lease = None
        self._state = "READY"
        self._error: BaseException | None = None

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def drained(self) -> bool:
        with self._lock:
            return self._lease is None

    def start(self) -> None:
        with self._lock:
            if self._state != "READY":
                raise RuntimeError("integer Heartbeat Desktop owner is one-use")
            if self._stop.is_set():
                raise RuntimeError("integer Heartbeat Desktop owner is stopping")
            lease = self._budget.reserve()
            try:
                self._approval.durable.admit(
                    self._approval.site_id, self._approval.run_id, self._approval.target,
                )
            except BaseException:
                lease.release()
                raise
            self._lease = lease
            self._state = "RUNNING"
            try:
                self._thread = Thread(target=self._run, name="integer-desktop-heartbeat", daemon=True)
                self._thread.start()
            except BaseException as error:
                self._state = "FAILED"
                if self._thread is None or (isinstance(error, Exception) and self._thread.ident is None):
                    # No worker to join. If durable cleanup raises, leave the
                    # lease for stop() to retry after clearing the dead handle.
                    self._thread = None
                    self._runner_finished = True
                    self._close_durable_owner()
                    self._lease.release()
                    self._lease = None
                raise

    def request_shutdown(self) -> None:
        if self._launch_scope is not None:
            self._launch_scope.request_stop()
        else:
            self._stop.set()

    def stop(self, *, timeout: float = 2.0) -> bool:
        self.request_shutdown()
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
            if thread.is_alive():
                with self._lock:
                    self._state = "DRAIN_UNCONFIRMED"
                return False
        return self.release_after_confirmed_exit()

    def release_after_confirmed_exit(self) -> bool:
        with self._lock:
            lease = self._lease
            child = self._child
            if lease is None:
                return True
            # The child can exit before the runner has drained its final Raw/Facts.
            if not self._runner_finished:
                return False
            if child is not None:
                try:
                    status = child.poll()
                except Exception:
                    return False
                if type(status) is not int:
                    return False
            try:
                self._close_durable_owner()
            except Exception:
                # Keep the process budget reserved while native ownership is uncertain.
                return False
            lease.release()
            self._lease = None
            if self._state in {"RUNNING", "DRAIN_UNCONFIRMED"}:
                self._state = "STOPPED" if self._stop.is_set() else "COMPLETED"
            return True

    def _close_durable_owner(self) -> None:
        close = getattr(self._approval.durable, "close_after_confirmed_exit", None)
        if callable(close):
            close()

    def readback(self) -> tuple[dict[str, object], ...]:
        rows = self._approval.durable.read_facts()
        if type(rows) is not tuple or any(not isinstance(row, Mapping) for row in rows):
            raise TypeError("Heartbeat Raw/Facts readback must be a tuple of mappings")
        return tuple(dict(row) for row in rows)

    def collection_tasks(self) -> tuple[dict[str, object], ...]:
        rows = self._approval.durable.collection_tasks()
        if type(rows) is not tuple or any(not isinstance(row, Mapping) for row in rows):
            raise TypeError("Heartbeat Tasks readback must be a tuple of mappings")
        return tuple(dict(row) for row in rows)

    def _observe_child(self, child: object) -> None:
        with self._lock:
            self._child = child

    def _persist(self, payload: bytes, received_at: str, timeout_ms: int) -> None:
        if type(payload) is not bytes:
            raise TypeError("Heartbeat Raw must be bytes")
        self._approval.durable.persist_raw_fact(payload, received_at, timeout_ms)

    def _run(self) -> None:
        error: BaseException | None = None
        try:
            if type(self._runner) is LaunchScopedHeartbeatRunner:
                self._runner.run(self._approval, self._stop, self._observe_child, self._persist, self._launch_scope)
            else:
                self._runner(self._approval, self._stop, self._observe_child, self._persist)
        except BaseException as caught:
            error = caught
        with self._lock:
            self._runner_finished = True
            if error is not None:
                self._error = error
                self._state = "FAILED"
        self.release_after_confirmed_exit()
        with self._lock:
            if error is None and self._lease is not None:
                self._state = "DRAIN_UNCONFIRMED"


__all__ = [
    "HeartbeatDurableRawFacts",
    "IntegerHeartbeatDesktopRuntime",
    "TrustedIntegerHeartbeatDesktopApproval",
]
