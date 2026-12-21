"""Narrow callable owner for one bounded integer TEST Quick Ping."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from sqlite3 import Error as SQLiteError
from threading import Event, Lock, Timer

from netconsole.core.ping.fping_v5_models import FpingV5Sample
from netconsole.core.ping.fping_v5_parser import parse_fping_v5_json_line
from netconsole.core.ping.fping_v5_runner import run_fping_v5_json
from netconsole.repositories.v2_integer_foundation import IntegerSite
from netconsole.repositories.v2_integer_quick_ping import (
    TEST_CANCELLED, TEST_COMPLETED, TEST_FAILED,
    IntegerQuickPingRequest, IntegerQuickPingTarget,
    finish_integer_quick_ping_target, publish_integer_quick_ping_facts, read_integer_quick_ping_facts,
    require_integer_quick_ping_facts_schema, require_running_integer_quick_ping_target, reserve_integer_quick_ping_target,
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


def _verified_facts(replay: IntegerQuickPingReplay) -> tuple[tuple, ...]:
    facts = []
    for receipt in replay.receipts:
        payload = replay.raw[receipt.offset:receipt.offset + receipt.size]
        sample = parse_fping_v5_json_line(payload.decode("utf-8", errors="replace"), receipt.received_at, receipt.timeout_ms)
        if sample is None or sample.ok is None:
            continue
        if (
            sample.target != replay.target.address or type(sample.seq) is not int
            or not 0 <= sample.seq < 2**63
            or (sample.ok and (sample.rtt_ms is None or not isfinite(sample.rtt_ms) or sample.rtt_ms < 0))
            or (not sample.ok and sample.rtt_ms is not None)
        ):
            raise ValueError("Quick Ping sample cannot be verified against its Raw receipt")
        facts.append((receipt.sequence, receipt.sha256, receipt.received_at, sample.seq, int(sample.ok), sample.rtt_ms))
    if len(facts) != _SAMPLE_COUNT or len({row[3] for row in facts}) != len(facts):
        raise ValueError("Quick Ping Raw does not prove the required distinct sample count")
    return tuple(facts)


def read_verified_integer_quick_ping_facts(site: IntegerSite, target: IntegerQuickPingTarget) -> tuple[tuple, ...]:
    replay = IntegerQuickPingRawStore.read_sealed(site, target)
    facts = read_integer_quick_ping_facts(site, target)
    if facts != _verified_facts(replay):
        raise ValueError("Quick Ping History Facts do not match the verified Raw receipts")
    return facts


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
            require_integer_quick_ping_facts_schema(self._site)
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
            publish_integer_quick_ping_facts(self._site, target, _verified_facts(replay))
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
