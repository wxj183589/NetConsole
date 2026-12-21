"""Create one complete V2 site copy inside an authorized TEST run.

The source owner is a small, maintained read lease.  Copying is allowed only
after that lease exits; the copier then acquires its own exclusive read handles
and binds the bytes moved to the owner's closed-source digest.  No caller
boolean or closure witness is accepted as proof.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import shutil
import stat
import uuid

from netconsole.core.v2_integer_identity import require_id

from . import v2_integer_foundation as foundation
from .v2_integer_site_copy_preflight import (
    SiteCopyConflict,
    _FOUNDATION_DOMAINS,
    _FOUNDATION_LAYERS,
    _approved_test_root,
    _canonical_path,
    _overlaps,
    _require_layout,
    _scan_tree,
)

_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True, slots=True)
class _SourceFile:
    relative: str
    size: int
    digest: str


@dataclass(frozen=True, slots=True)
class IntegerSiteCopyResult:
    source_directory: Path
    target_directory: Path
    site_id: int
    domains: tuple[str, ...]
    layers: tuple[str, ...]
    independently_reopened: bool
    files: tuple[str, ...]


def _conflict(code: str, detail: str) -> None:
    raise SiteCopyConflict(code, detail)


def _is_regular_directory(path: Path, label: str) -> None:
    try:
        info = path.lstat()
    except OSError:
        _conflict("missing_path", f"{label} is not readable")
    if stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400):
        _conflict("unsafe_link", f"{label} must not be a link or reparse point")
    if not stat.S_ISDIR(info.st_mode):
        _conflict("unsafe_path", f"{label} must be an ordinary directory")


def _require_test_directory(path: Path, label: str, approved: Path) -> Path:
    candidate = _canonical_path(path, label)
    try:
        relative = candidate.relative_to(approved)
    except ValueError:
        _conflict("outside_test_storage", f"{label} is outside the authorized TEST _runs root")
    if len(relative.parts) < 2:
        _conflict("outside_test_run", f"{label} is not inside one authorized TEST run")
    _is_regular_directory(candidate, label)
    return candidate


def _run_key(path: Path, approved: Path) -> tuple[str, str]:
    try:
        parts = path.relative_to(approved).parts
    except ValueError:
        _conflict("outside_test_storage", "source and target must be inside the authorized TEST root")
    if len(parts) < 2:
        _conflict("outside_test_run", "source and target must be inside one TEST run")
    return parts[0], parts[1]


def _site_id_from_directory(directory: Path) -> int:
    try:
        return require_id(int(directory.name))
    except (TypeError, ValueError):
        _conflict("site_identity", "source directory leaf must be a positive integer site_id")


def _validate_site(directory: Path, site_id: int) -> None:
    _require_layout(directory)
    site = foundation.IntegerSite(directory.parent, site_id)
    if site.directory != directory:
        _conflict("unsafe_path", "site directory is not the foundation-resolved site path")
    for domain in _FOUNDATION_DOMAINS:
        try:
            with closing(site._open(domain, writable=False)) as connection:
                connection.execute("PRAGMA query_only=ON")
                if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    _conflict("quick_check", f"{domain} failed SQLite quick_check")
                if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    _conflict("integrity_check", f"{domain} failed SQLite integrity_check")
                if connection.execute("PRAGMA foreign_key_check").fetchall():
                    _conflict("foreign_key_check", f"{domain} has a foreign-key violation")
        except SiteCopyConflict:
            raise
        except (OSError, ValueError, foundation.sqlite3.Error) as exc:
            _conflict("foundation_mismatch", f"{domain} failed the V2 site identity/schema check: {exc}")


def _files(directory: Path) -> tuple[Path, ...]:
    result = []
    for path in sorted(directory.rglob("*")):
        try:
            info = path.lstat()
        except OSError:
            _conflict("unreadable_source", f"cannot inspect source entry: {path.name}")
        if stat.S_ISREG(info.st_mode):
            result.append(path)
    return tuple(result)


@contextmanager
def _exclusive_read(path: Path) -> Iterator[object]:
    """Hold a non-sharing read handle for one source file while it is copied."""

    stream = None
    try:
        if os.name == "nt":
            import ctypes
            import msvcrt
            from ctypes import wintypes

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            create_file = kernel.CreateFileW
            create_file.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.LPVOID,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.HANDLE,
            ]
            create_file.restype = wintypes.HANDLE
            handle = create_file(
                str(path),
                0x80000000,
                0x00000001,
                None,
                3,
                0x00000080 | 0x00200000,
                None,
            )
            if handle == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            except BaseException:
                kernel.CloseHandle(handle)
                raise
            stream = os.fdopen(descriptor, "rb", buffering=0)
        else:
            import fcntl

            stream = path.open("rb", buffering=0)
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield stream
    except SiteCopyConflict:
        raise
    except OSError as exc:
        _conflict("source_not_exclusive", f"source file is not exclusively readable: {path.name}: {exc}")
    finally:
        if stream is not None:
            stream.close()


def _open_source_files(directory: Path, paths: tuple[Path, ...], stack: ExitStack) -> dict[Path, object]:
    streams = {path: stack.enter_context(_exclusive_read(path)) for path in paths}
    if _files(directory) != paths:
        _conflict("source_changed", "source inventory changed while acquiring exclusive handles")
    return streams


def _digest_stream(stream: object) -> tuple[int, str]:
    stream.seek(0)
    digest = sha256()
    size = 0
    for chunk in iter(lambda: stream.read(_CHUNK_SIZE), b""):
        size += len(chunk)
        digest.update(chunk)
    return size, digest.hexdigest()


def _manifest(directory: Path, streams: dict[Path, object]) -> tuple[_SourceFile, ...]:
    records = []
    for path in sorted(streams):
        size, digest = _digest_stream(streams[path])
        records.append(_SourceFile(path.relative_to(directory).as_posix(), size, digest))
    return tuple(records)


class MaintainedSourceOwner:
    """Maintain a complete TEST source read lease until an explicit exit."""

    def __init__(self, source_directory: Path) -> None:
        if not isinstance(source_directory, Path):
            raise ValueError("source_directory must be a Path")
        approved = _approved_test_root()
        directory = _require_test_directory(source_directory, "source_directory", approved)
        site_id = _site_id_from_directory(directory)
        _validate_site(directory, site_id)
        paths = _files(directory)
        stack = ExitStack()
        try:
            streams = _open_source_files(directory, paths, stack)
            manifest = _manifest(directory, streams)
        except BaseException:
            stack.close()
            raise
        self._source_directory = directory
        self._site_id = site_id
        self._manifest = manifest
        self._handles = stack.pop_all()
        self._exit_token: object | None = None
        self._consumed = False

    @property
    def source_directory(self) -> Path:
        return self._source_directory

    @property
    def site_id(self) -> int:
        return self._site_id

    @property
    def exited(self) -> bool:
        return self._exit_token is not None

    def exit(self) -> None:
        if self._exit_token is not None:
            return
        self._handles.close()
        self._exit_token = object()

    close = exit

    def __enter__(self) -> "MaintainedSourceOwner":
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback) -> None:
        self.exit()

    def _take_copy_authority(self) -> tuple[Path, int, tuple[_SourceFile, ...]]:
        if not self.exited:
            _conflict("source_owner_active", "maintained source owner must exit before copying")
        if self._consumed:
            _conflict("source_owner_consumed", "maintained source owner can authorize one copy only")
        self._consumed = True
        return self._source_directory, self._site_id, self._manifest


def _copy_stream(stream: object, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    stream.seek(0)
    with target.open("wb") as destination:
        while True:
            chunk = stream.read(_CHUNK_SIZE)
            if not chunk:
                break
            destination.write(chunk)
        destination.flush()
        os.fsync(destination.fileno())


def _reopen_site(root: Path, site_id: int) -> None:
    site = foundation.IntegerSite(root, site_id)
    _validate_site(site.directory, site_id)


def _hash_target(directory: Path) -> tuple[_SourceFile, ...]:
    paths = _files(directory)
    records = []
    for path in paths:
        with path.open("rb", buffering=0) as stream:
            size, digest = _digest_stream(stream)
        records.append(_SourceFile(path.relative_to(directory).as_posix(), size, digest))
    return tuple(records)


def _cleanup_stage(stage_root: Path) -> None:
    if not stage_root.exists():
        return
    _is_regular_directory(stage_root, "copy staging")
    _scan_tree(stage_root)
    shutil.rmtree(stage_root)


def copy_integer_site(
    source_owner: MaintainedSourceOwner,
    target_root: Path,
    *,
    site_id: int | None = None,
    protected_roots: tuple[Path, ...] = (),
) -> IntegerSiteCopyResult:
    """Copy one complete owned V2 site to a new sibling TEST site.

    The source owner is the only accepted closure authority.  A structurally
    valid destination is never published until every source file has been
    copied and the staged site independently reopens all four databases.
    """

    if type(source_owner) is not MaintainedSourceOwner:
        _conflict("source_owner_required", "copy requires a maintained source owner")
    approved = _approved_test_root()
    if not source_owner.exited:
        _conflict("source_owner_active", "maintained source owner must exit before copying")
    if source_owner._consumed:
        _conflict("source_owner_consumed", "maintained source owner can authorize one copy only")
    source, source_id = source_owner.source_directory, source_owner.site_id
    target_container = _require_test_directory(target_root, "target_root", approved)
    try:
        requested_id = source_id if site_id is None else require_id(site_id)
    except ValueError:
        _conflict("invalid_site_id", "site_id must be a positive integer")
    if requested_id != source_id:
        _conflict("site_identity", "target site_id must equal the maintained source site_id")
    if _run_key(source, approved) != _run_key(target_container, approved):
        _conflict("cross_run", "source and target must share one authorized TEST run")
    target = target_container / str(source_id)
    if _overlaps(source, target):
        _conflict("same_path", "source and target site directories must be independent")
    for root in protected_roots:
        protected = _canonical_path(Path(root), "protected_root")
        if _overlaps(source, protected) or _overlaps(target, protected):
            _conflict("protected_path", "source or target overlaps a protected root")
    try:
        target.lstat()
    except FileNotFoundError:
        pass
    except OSError as exc:
        _conflict("target_unreadable", f"target site cannot be inspected: {exc}")
    else:
        _conflict("target_exists", "copy never overwrites an existing target site")

    _, _, expected = source_owner._take_copy_authority()
    stage_root = target_container / f".v2-site-copy-{uuid.uuid4().hex}"
    stage = stage_root / str(source_id)
    published_identity: tuple[int, int] | None = None
    try:
        stage_root.mkdir()
        stage.mkdir()
        for layer in _FOUNDATION_LAYERS:
            (stage / layer).mkdir()
        paths = tuple(source / record.relative for record in expected)
        with ExitStack() as source_handles:
            streams = _open_source_files(source, paths, source_handles)
            actual = _manifest(source, streams)
            if actual != expected:
                _conflict("source_changed", "source content changed after the maintained owner exited")
            for record in expected:
                if record.relative == "ready":
                    continue
                _copy_stream(streams[source / record.relative], stage / record.relative)
            _copy_stream(streams[source / "ready"], stage / "ready")
            _require_layout(stage)
            if _hash_target(stage) != expected:
                _conflict("copy_mismatch", "staged site bytes do not match the exclusive source")
            _reopen_site(stage_root, source_id)

        stage.rename(target)
        target_info = target.lstat()
        published_identity = (target_info.st_dev, target_info.st_ino)
        stage_root.rmdir()
        _reopen_site(target_container, source_id)
        if _hash_target(target) != expected:
            _conflict("copy_mismatch", "published site bytes changed before independent reopen")
        return IntegerSiteCopyResult(
            source_directory=source,
            target_directory=target,
            site_id=source_id,
            domains=_FOUNDATION_DOMAINS,
            layers=_FOUNDATION_LAYERS,
            independently_reopened=True,
            files=tuple(record.relative for record in expected),
        )
    except BaseException:
        try:
            if published_identity is not None:
                try:
                    target_info = target.lstat()
                except OSError:
                    pass
                else:
                    if (target_info.st_dev, target_info.st_ino) == published_identity:
                        _cleanup_stage(target)
            _cleanup_stage(stage_root)
        except BaseException:
            pass
        raise


__all__ = [
    "IntegerSiteCopyResult",
    "MaintainedSourceOwner",
    "SiteCopyConflict",
    "copy_integer_site",
]
