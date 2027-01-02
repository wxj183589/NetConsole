"""Opt-in disk overflow budget for the legacy STANDARD Syslog writer."""

from __future__ import annotations

import stat
from pathlib import Path

MAX_INGRESS_SPOOL_KIB = 256 * 1024
INGRESS_SPOOL_ENV = "NETCONSOLE_GROUND_SYSLOG_INGRESS_SPOOL_MAX_KIB"


def ingress_spool_budget(value: str | None) -> int:
    if value is None:
        return 0  # Unset retains the existing STANDARD behavior.
    if not value.isascii() or not value.isdecimal() or len(value) > 6:
        raise ValueError(f"{INGRESS_SPOOL_ENV} must be a positive KiB integer")
    kib = int(value)
    if not 1 <= kib <= MAX_INGRESS_SPOOL_KIB:
        raise ValueError(f"{INGRESS_SPOOL_ENV} must be between 1 and {MAX_INGRESS_SPOOL_KIB} KiB")
    return kib * 1024


def ingress_evidence_paths(active_dir: Path, run_id: str) -> tuple[Path, Path]:
    directory = active_dir / "realtime" / "syslog" / "_spool"
    return directory / f"{run_id}.ingress.ndjson", directory / f"{run_id}.ingress-gap"


def pending_ingress_evidence(active_dir: Path, run_id: str) -> bool:
    """Both uncertain copy and first-rejection witness must prevent a complete archive."""
    overflow, gap = ingress_evidence_paths(active_dir, run_id)
    try:
        gap.lstat()
    except FileNotFoundError:
        pass
    except OSError:
        return True
    else:
        return True
    try:
        info = overflow.lstat()
        return not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or bool(info.st_size)
    except FileNotFoundError:
        return False
    except OSError:
        return True
