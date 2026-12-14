"""Opt-in, low-overhead startup phase telemetry.

The profiler only emits redacted phase metadata when
``NETCONSOLE_STARTUP_DETAILED_PROFILE=1``.  It never opens a data file, runs a
query, or changes the operation being measured; JSONL is written to the
existing Backend stdout stream so Electron keeps one startup correlation.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import uuid
from contextlib import contextmanager
from time import monotonic
from typing import Iterator, TextIO


_CORRELATION_ID = re.compile(r"^[A-Za-z0-9_-]{8,96}$")
_PROFILE: StartupDetailedProfiler | None = None


class StartupDetailedProfiler:
    def __init__(
        self,
        *,
        enabled: bool,
        correlation_id: str | None = None,
        output: TextIO | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        candidate = str(correlation_id or "").strip()
        self.correlation_id = (
            candidate if _CORRELATION_ID.fullmatch(candidate) else uuid.uuid4().hex
        )
        self.output = output or sys.stdout
        self.started_at = monotonic()
        self._last_mark = self.started_at
        self._lock = threading.Lock()

    @classmethod
    def from_environment(cls) -> StartupDetailedProfiler:
        return cls(
            enabled=os.environ.get("NETCONSOLE_STARTUP_DETAILED_PROFILE") == "1",
            correlation_id=os.environ.get("NETCONSOLE_STARTUP_CORRELATION_ID"),
        )

    def _write(self, phase: str, *, status: str, duration_ms: float | None = None, **fields: object) -> None:
        if not self.enabled:
            return
        payload: dict[str, object] = {
            "event": "netconsole.electron_backend.startup_detailed_profile",
            "correlation_id": self.correlation_id,
            "phase": phase,
            "status": status,
            "elapsed_ms": round((monotonic() - self.started_at) * 1000, 3),
        }
        if duration_ms is not None:
            payload["duration_ms"] = round(max(0.0, duration_ms), 3)
        payload.update(fields)
        try:
            with self._lock:
                print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), file=self.output, flush=True)
        except (OSError, ValueError):
            # Profiling must never turn an otherwise valid startup into a failure.
            return

    def mark(self, phase: str, **fields: object) -> None:
        now = monotonic()
        previous = self._last_mark
        self._last_mark = now
        duration_ms = fields.pop("duration_ms", (now - previous) * 1000)
        self._write(
            phase,
            status="mark",
            duration_ms=float(duration_ms),
            **fields,
        )

    def increment(self, counter: str, value: int = 1) -> None:
        self._write(f"counter.{counter}", status="counter", value=int(value))

    @contextmanager
    def stage(self, phase: str, **fields: object) -> Iterator[None]:
        if not self.enabled:
            yield
            return
        started = monotonic()
        self._write(phase, status="start", **fields)
        try:
            yield
        except BaseException as exc:
            self._write(
                phase,
                status="failed",
                duration_ms=(monotonic() - started) * 1000,
                error_type=exc.__class__.__name__,
                **fields,
            )
            raise
        else:
            self._write(
                phase,
                status="complete",
                duration_ms=(monotonic() - started) * 1000,
                **fields,
            )


def startup_profile() -> StartupDetailedProfiler:
    global _PROFILE
    if _PROFILE is None:
        _PROFILE = StartupDetailedProfiler.from_environment()
    return _PROFILE


def reset_startup_profile_for_tests() -> None:
    global _PROFILE
    _PROFILE = None


__all__ = ["StartupDetailedProfiler", "reset_startup_profile_for_tests", "startup_profile"]
