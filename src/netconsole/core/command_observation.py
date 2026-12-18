"""Decoded product CLI evidence. This interface never claims to capture transport bytes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from netconsole.core.v2_identity_contract import CaptureFormat


@dataclass(frozen=True, slots=True)
class CommandObservation:
    sequence: int
    selector: str
    command: str
    observed_at_utc: str
    text: str | None
    page_count: int | None
    failure_type: str | None
    attempt: int = 1  # This product command loop does not retry.
    transport: str | None = None
    device_time: str | None = None
    capture_format: str = CaptureFormat.CLI_RESPONSE_TEXT.value


# A normal return acknowledges durable publication; any failure MUST raise.
CommandSink = Callable[[CommandObservation], None]
# Arguments are the existing product site key, session key and device UUID.
CommandSinkFactory = Callable[[str, str, str], CommandSink]
