"""Space limits and owned output paths for isolated test and rehearsal workflows."""

from __future__ import annotations

import os
import re
import shutil
import stat
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

GB = 10**9
_PATH_COMPONENT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}")
_RESERVED_NAMES = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])", re.I)
_HELD_LOCKS: ContextVar[frozenset[Path]] = ContextVar("test_storage_locks", default=frozenset())


@contextmanager
def exclusive_candidate(base: Path):
    """Hold one cross-process candidate slot until all staged writes finish."""
    root = safe_path(base)
    if root in _HELD_LOCKS.get():
        yield
        return
    root.mkdir(parents=True, exist_ok=True)
    lock_path = safe_path(root / ".candidate.lock")
    with lock_path.open("a+b") as lock:
        if os.fstat(lock.fileno()).st_nlink != 1:
            raise ValueError(f"Shared hard link for candidate lock: {lock_path}")
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another full test candidate is in use") from exc
        token = _HELD_LOCKS.set(_HELD_LOCKS.get() | {root})
        try:
            yield
        finally:
            _HELD_LOCKS.reset(token)


def candidate_slot(base: Path, planned_bytes: int, *, full_rehearsal: bool = False):
    return exclusive_candidate(base) if full_rehearsal or planned_bytes >= GB else nullcontext()


def guard_full_candidate(resolve_base):
    def decorate(function):
        @wraps(function)
        def guarded(*args, **kwargs):
            with exclusive_candidate(resolve_base()):
                return function(*args, **kwargs)
        return guarded
    return decorate


def _occupied_bytes(root: Path) -> int:
    """Count existing regular files without resolving historical link targets."""
    if not root.exists():
        return 0
    total = 0
    def raise_scan_error(error: OSError) -> None:
        if not isinstance(error, FileNotFoundError):
            raise error

    for directory, dirs, files in os.walk(root, onerror=raise_scan_error):
        parent = Path(directory)
        for name in dirs[:]:
            try:
                info = (parent / name).lstat()
            except FileNotFoundError:
                dirs.remove(name)
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                dirs.remove(name)
        for name in files:
            try:
                info = (parent / name).lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400:
                total += info.st_size
    return total


def check_space(
    destination: Path, *, candidate_bytes: int = 0, temporary_bytes: int = 0,
    retained_bytes: int = 0, full_rehearsal: bool = False,
    storage_base: Path | None = None,
) -> None:
    """Check projected peak use before creating any staged output."""
    if min(candidate_bytes, temporary_bytes, retained_bytes) < 0:
        raise ValueError("Storage estimates must be nonnegative")
    planned = candidate_bytes + temporary_bytes
    if storage_base is not None and (full_rehearsal or planned >= GB):
        root = safe_path(storage_base)
        if root not in _HELD_LOCKS.get():
            raise RuntimeError("A full test candidate requires an exclusive storage slot")
        active = safe_path(root / "_active")
        if active.exists() and any(active.iterdir()):
            raise RuntimeError("Test storage _active contains an existing candidate or unclassified staging")
        retained_bytes += _occupied_bytes(root)
    peak = planned + retained_bytes
    if candidate_bytes > 25 * GB or temporary_bytes > 10 * GB or peak > 35 * GB:
        raise RuntimeError("Test storage budget exceeded. Use bounded, sequential stages.")
    volume_path = next(path for path in (destination, *destination.parents) if path.exists())
    space = shutil.disk_usage(volume_path)
    if planned > space.free:
        raise RuntimeError("Insufficient test storage. Use bounded, sequential stages.")
    if full_rehearsal or planned >= GB:
        remaining = space.free - planned
        if remaining < 80 * GB or remaining * 100 < 15 * space.total:
            raise RuntimeError(
                f"Full rehearsal requires 80 GB and 15% free after projected writes "
                f"(free={space.free}, projected={planned}). Use a small staged test."
            )


def safe_path(path: Path) -> Path:
    """Reject links and junctions before resolving an output path."""
    path = path.absolute()
    for component in (path, *path.parents):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Reparse point in test output path: {component}")
    return path.resolve()


def run_path(base: Path, section: str, task_id: str, run_id: str) -> Path:
    if section not in {"_active", "_runs", "_evidence", "_archive"}:
        raise ValueError(f"Unknown test storage section: {section}")
    for value in (task_id, run_id):
        if not _PATH_COMPONENT.fullmatch(value) or _RESERVED_NAMES.fullmatch(value):
            raise ValueError(f"Invalid test storage ID: {value!r}")
    return safe_path(base / section / task_id / run_id)


def inventory_owned_tree(root: Path, *, list_symlinks: bool = False) -> list[dict[str, int | str]]:
    """List regular, individually owned files without following aliases."""
    if not root.exists():
        return []
    files = []
    for path in sorted(root.iterdir()):
        info = path.lstat()
        if list_symlinks and stat.S_ISLNK(info.st_mode):
            files.append({"path": str(path), "bytes": 0, "type": "symlink"})
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Reparse point in test output: {path}")
        if stat.S_ISDIR(info.st_mode):
            files.extend(inventory_owned_tree(path, list_symlinks=list_symlinks))
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            files.append({"path": str(path), "bytes": info.st_size})
        else:
            raise ValueError(f"Test output is not an individually owned file: {path}")
    return files


def retention_candidates(records: list[dict], *, now: datetime | None = None) -> list[str]:
    """Return review candidates from a single task's confirmed managed records."""
    current = now or datetime.now(timezone.utc)
    dated = []
    for record in records:
        try:
            finished = datetime.fromisoformat(record["finished_at"])
            if finished.tzinfo is not None and isinstance(record["run_id"], str):
                dated.append((finished, record))
        except (KeyError, TypeError, ValueError):
            continue
    recent = sorted(dated, key=lambda item: item[0], reverse=True)
    result = []
    counts = {"success": 0, "unsuccessful": 0}
    for finished, record in recent:
        status = record.get("status")
        if status not in ("PASS", "FAIL", "PARTIAL"):
            continue
        group = "success" if status == "PASS" else "unsuccessful"
        counts[group] += 1
        if counts[group] <= 2:
            continue
        if (
            current - finished >= timedelta(days=7)
            and record.get("reproducible") is True
            and record.get("owned") is True
            and record.get("has_unique_evidence") is False
            and record.get("release_candidate") is False
            and record.get("final_evidence") is False
        ):
            result.append(record["run_id"])
    return result
