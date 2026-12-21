"""Narrow callable owner for one bounded integer TEST Quick Ping."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from sqlite3 import Error as SQLiteError
from threading import Event, Lock, Timer

from netconsole.core.ping.fping_v5_models import FpingV5Sample
from netconsole.core.ping.fping_v5_runner import run_fping_v5_json
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_integer_quick_ping import (
    TEST_CANCELLED, TEST_COMPLETED, TEST_FAILED,
    IntegerQuickPingRequest, IntegerQuickPingTarget,
    finish_integer_quick_ping_target, require_running_integer_quick_ping_target, reserve_integer_quick_ping_target,
)
from netconsole.storage.v2_integer_quick_ping import (
    IntegerQuickPingRawStore, IntegerQuickPingReplay,
)


_SAMPLE_COUNT = 3
_RUN_SECONDS = 5.0
_BUNDLED_FPING = Path(__file__).resolve().parents[4] / "resources" / "tools" / "windows-x64" / "fping" / "fping.exe"


@dataclass(frozen=True, slots=True)
class IntegerQuickPingRun:
    target: IntegerQuickPingTarget
    samples: tuple[FpingV5Sample, ...]
    replay: IntegerQuickPingReplay


class _CaptureStopped(TimeoutError):
    """Cancellation won before sealing."""


class IntegerQuickPingOwner:
    """No HTTP registration: the caller must inject an already admitted TEST site."""

    def __init__(self, site: IntegerSite, request: IntegerQuickPingRequest) -> None:
        if type(site) is not IntegerSite or type(request) is not IntegerQuickPingRequest:
            raise ValueError("an admitted integer TEST site and request are required")
        self._site = site
        self._request = request
        self._lock = Lock()
        self._stop = Event()
        self._used = False
        self._finishing = False
        self._child = None

    def stop(self) -> None:
        with self._lock:
            if not self._finishing:
                self._stop.set()

    def _observe_child(self, child) -> None:
        with self._lock:
            self._child = child

    def child_exit_confirmed(self) -> bool:
        with self._lock:
            return self._child is None or self._child.poll() is not None

    def _raise_if_stopped(self) -> None:
        if self._stop.is_set():
            raise _CaptureStopped("integer Quick Ping stopped before confirming its bounded capture")

    def capture(self) -> IntegerQuickPingRun:
        with self._lock:
            if self._used:
                raise RuntimeError("integer Quick Ping owner is one-use")
            self._raise_if_stopped()
            self._used = True
        target = None
        timer = Timer(_RUN_SECONDS, self.stop)
        timer.daemon = True
        try:
            target = reserve_integer_quick_ping_target(self._site, self._request)
            self._raise_if_stopped()
            timer.start()
            with IntegerQuickPingRawStore.open_for_capture(self._site, target) as writer:
                # Tasks claims are atomic on their own DB. Re-check the separate
                # Static snapshot before the runner; no cross-DB atomicity claim.
                require_running_integer_quick_ping_target(self._site, self._request, target)
                self._raise_if_stopped()
                samples = tuple(run_fping_v5_json(
                    target=target.address, period_ms=100, timeout_ms=100, packet_size=64,
                    count_json=_SAMPLE_COUNT, stop_event=self._stop, fping_path=_BUNDLED_FPING,
                    persist_timed_output=writer.persist, process_observer=self._observe_child,
                ))
                with self._lock:
                    self._raise_if_stopped()
                    if len(samples) != _SAMPLE_COUNT:
                        raise RuntimeError("integer Quick Ping did not complete its bounded loopback capture")
                    if any(sample.target != target.address for sample in samples):
                        raise ValueError("fping returned a sample outside the authorized target")
                    self._finishing = True
                writer.seal()
            replay = IntegerQuickPingRawStore._verify_sealed_claim(self._site, target)
            finish_integer_quick_ping_target(self._site, self._request, TEST_COMPLETED)
            return IntegerQuickPingRun(target, samples, replay)
        except BaseException as error:
            if target is not None:
                try:
                    state = TEST_CANCELLED if isinstance(error, _CaptureStopped) else TEST_FAILED
                    finish_integer_quick_ping_target(self._site, self._request, state)
                except (OSError, RuntimeError, ValueError, SQLiteError) as failure:
                    error.add_note(f"Quick Ping TEST terminal write unconfirmed: {type(failure).__name__}")
            raise
        finally:
            timer.cancel()
            self._stop.set()
