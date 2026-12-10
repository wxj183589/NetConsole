"""Space limits and owned output paths for isolated test and rehearsal workflows."""

from __future__ import annotations

import os
import hashlib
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
    if ".." in path.parts:
        raise ValueError(f"Parent traversal in test output path: {path}")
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


def _allocated_bytes(fd: int, info: os.stat_result) -> int:
    if os.name != "nt":
        return info.st_blocks * 512
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class FileStandardInfo(ctypes.Structure):
        _fields_ = [
            ("allocation", ctypes.c_longlong),
            ("end_of_file", ctypes.c_longlong),
            ("links", wintypes.DWORD),
            ("delete_pending", ctypes.c_ubyte),
            ("directory", ctypes.c_ubyte),
        ]

    query = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    query.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    query.restype = wintypes.BOOL
    result = FileStandardInfo()
    if not query(msvcrt.get_osfhandle(fd), 1, ctypes.byref(result), ctypes.sizeof(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    return result.allocation


def inventory_owned_tree(
    root: Path, *, list_symlinks: bool = False, manifest: bool = False,
    preserve_unowned: bool = False,
) -> list[dict[str, int | str]]:
    """List regular, individually owned files without following aliases.

    A crash can leave a deliberately published hard link alongside its staging
    path.  Test cleanup must retain that file rather than treating the whole
    run as an inventory failure; callers that need that behavior opt in with
    ``preserve_unowned``.
    """
    if not root.exists():
        return []
    files = []
    for path in sorted(root.iterdir()):
        info = path.lstat()
        if list_symlinks and stat.S_ISLNK(info.st_mode):
            files.append({"path": str(path), "bytes": 0, "type": "symlink", "allocated_bytes": 0,
                          "device": info.st_dev, "inode": info.st_ino})
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Reparse point in test output: {path}")
        if stat.S_ISDIR(info.st_mode):
            files.extend(inventory_owned_tree(
                path,
                list_symlinks=list_symlinks,
                manifest=manifest,
                preserve_unowned=preserve_unowned,
            ))
            if manifest:
                files.append({"path": str(path), "bytes": 0, "type": "directory",
                              "device": info.st_dev, "inode": info.st_ino})
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            entry = {"path": str(path), "bytes": info.st_size}
            if manifest:
                with path.open("rb") as stream:
                    opened = os.fstat(stream.fileno())
                    if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                        raise ValueError(f"Test output changed while opening: {path}")
                    is_sqlite = stream.read(16) == b"SQLite format 3\x00"
                    stream.seek(0)
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                    after = os.fstat(stream.fileno())
                    allocated_bytes = _allocated_bytes(stream.fileno(), after)
                if (after.st_size, after.st_mtime_ns) != (info.st_size, info.st_mtime_ns):
                    raise ValueError(f"Test output changed while hashing: {path}")
                entry.update({"sha256": digest, "device": info.st_dev, "inode": info.st_ino,
                              "allocated_bytes": allocated_bytes,
                              "modified_ns": info.st_mtime_ns,
                              "type": "sqlite" if is_sqlite else "file"})
            files.append(entry)
        elif stat.S_ISREG(info.st_mode) and preserve_unowned:
            files.append({
                "path": str(path),
                "bytes": info.st_size,
                "type": "unowned",
                "device": info.st_dev,
                "inode": info.st_ino,
                "allocated_bytes": info.st_size,
                "modified_ns": info.st_mtime_ns,
                "link_count": info.st_nlink,
            })
        else:
            raise ValueError(f"Test output is not an individually owned file: {path}")
    return files


def remove_manifest_entry(root: Path, entry: dict[str, int | str]) -> None:
    path = Path(str(entry["path"]))
    root = safe_path(root)
    parent = safe_path(path.parent)
    if path == root or (parent != root and not parent.is_relative_to(root)):
        raise ValueError(f"Cleanup entry escaped run root: {path}")
    info = path.lstat()
    if (info.st_dev, info.st_ino) != (entry["device"], entry["inode"]):
        raise ValueError(f"Cleanup entry identity changed: {path}")
    kind = entry["type"]
    if kind == "symlink" and stat.S_ISLNK(info.st_mode):
        path.unlink()
        return
    safe_path(path)
    if kind == "directory" and stat.S_ISDIR(info.st_mode):
        path.rmdir()
        return
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or (
        info.st_size, info.st_mtime_ns
    ) != (entry["bytes"], entry["modified_ns"]):
        raise ValueError(f"Cleanup file changed after inventory: {path}")
    if not info.st_mode & stat.S_IWRITE:
        path.chmod(stat.S_IWRITE)
    path.unlink()


def probe_cleanup_entry(path: Path, *, directory: bool = False) -> None:
    """On Windows ask the kernel to reject any conflicting live handle."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel.CreateFileW
    create_file.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create_file.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    flags = 0x00200000 | (0x02000000 if directory else 0)
    handle = create_file(str(safe_path(path)), 0x80000000, 0, None, 3, flags, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    kernel.CloseHandle(handle)


def active_sqlite_paths(
    entries: list[dict[str, int | str]], *, successful_owned_root: Path | None = None,
) -> set[Path]:
    """Preserve entire SQLite groups when sidecars indicate an active writer."""
    paths = {Path(str(entry["path"])): entry for entry in entries}
    suffixes = ("-wal", "-shm", "-journal")
    active = set()
    for path, entry in paths.items():
        suffix = next((suffix for suffix in suffixes if path.name.endswith(suffix)), None)
        has_active_sidecar = suffix and entry["bytes"]
        unverified_sqlite = os.name != "nt" and entry["type"] == "sqlite"
        if has_active_sidecar or unverified_sqlite:
            database = path.with_name(path.name.removesuffix(suffix)) if suffix else path
            group = {database, *(database.with_name(database.name + part) for part in suffixes)}
            members = group & paths.keys()
            if (
                os.name == "nt"
                and successful_owned_root is not None
                and database in members
                and paths[database]["type"] == "sqlite"
                and all(member.is_relative_to(successful_owned_root) for member in members)
                and all(paths[member]["type"] in {"file", "sqlite"} for member in members)
            ):
                try:
                    for member in sorted(members):
                        probe_cleanup_entry(member)
                except OSError:
                    active.update(members)
                continue
            active.update(members)
    return active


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
