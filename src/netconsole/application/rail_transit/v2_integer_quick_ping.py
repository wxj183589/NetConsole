"""Narrow callable owner for one bounded integer TEST Quick Ping."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock, Timer

from netconsole.core.ping.fping_v5_models import FpingV5Sample
from netconsole.core.ping.fping_v5_runner import run_fping_v5_json
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_integer_quick_ping import (
    IntegerQuickPingRequest, IntegerQuickPingTarget, resolve_integer_quick_ping_target,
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


class IntegerQuickPingOwner:
    """No HTTP registration: the caller must inject an already admitted TEST site."""

    def __init__(self, site: IntegerSite, request: IntegerQuickPingRequest) -> None:
        if type(site) is not IntegerSite or type(request) is not IntegerQuickPingRequest:
            raise ValueError("an admitted integer TEST site and request are required")
        self._site = site
        self._request = request
        self._lock = Lock()
        self._stop = Event()
        self._running = False
        self._used = False

    def stop(self) -> None:
        self._stop.set()

    def capture(self) -> IntegerQuickPingRun:
        with self._lock:
            if self._used or self._running:
                raise RuntimeError("integer Quick Ping owner is one-use or already running")
            if self._stop.is_set():
                raise RuntimeError("integer Quick Ping owner has been stopped")
            target = resolve_integer_quick_ping_target(self._site, self._request)
            if resolve_integer_quick_ping_target(self._site, self._request) != target:
                raise PermissionError("integer Quick Ping authorization changed before launch")
            self._used = True
            self._running = True

        timer = Timer(_RUN_SECONDS, self._stop.set)
        timer.daemon = True
        timer.start()
        try:
            with IntegerQuickPingRawStore.open_for_capture(self._site, target) as writer:
                samples = tuple(
                    run_fping_v5_json(
                        target=target.address,
                        period_ms=100,
                        timeout_ms=100,
                        packet_size=64,
                        count_json=_SAMPLE_COUNT,
                        stop_event=self._stop,
                        fping_path=_BUNDLED_FPING,
                        persist_timed_output=writer.persist,
                    ),
                )
                if self._stop.is_set() or len(samples) != _SAMPLE_COUNT:
                    raise TimeoutError("integer Quick Ping did not complete its bounded loopback capture")
                if any(sample.target != target.address for sample in samples):
                    raise ValueError("fping returned a sample outside the authorized target")
                writer.seal()
            replay = IntegerQuickPingRawStore.read_sealed(self._site, target)
            return IntegerQuickPingRun(target, samples, replay)
        finally:
            timer.cancel()
            self._stop.set()
            with self._lock:
                self._running = False
