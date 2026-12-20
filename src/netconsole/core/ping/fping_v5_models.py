from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


BACKEND = "fping_v5_json"
TIMED_OUTPUT_SELECTOR = "fping_combined_output_timed_v1"


def validate_timed_parser_inputs(stamp: str, timeout: int) -> tuple[str, int]:
    if type(timeout) is not int or not 1 <= timeout <= 60_000 or type(stamp) is not str or len(stamp) > 40:
        raise ValueError("invalid capture-time parser inputs")
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError as exc:
        raise ValueError("invalid capture-time parser inputs") from exc
    if moment.utcoffset() is None or moment.isoformat(timespec="milliseconds") != stamp:
        raise ValueError("explicit canonical host receive time and offset required")
    return stamp, timeout


@dataclass(frozen=True)
class FpingV5CheckResult:
    available: bool
    fping_path: str = ""
    version_output: str = ""
    json_supported: bool = False
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FpingV5Sample:
    ts: str
    target: str
    seq: int | None
    ok: bool | None
    rtt_ms: float | None
    timeout_ms: int
    size: int | None
    error: str
    backend: str
    raw_type: str
    raw: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FpingV5Paths:
    fping_path: Path
    cygwin_dll_path: Path

