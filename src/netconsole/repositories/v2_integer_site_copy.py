"""Create one complete V2 site copy inside an authorized TEST run.

Copying requires a real source owner with a maintained single-owner read lease.
That owner is stopped, drained and closed while the lease remains held; a
caller boolean or closure witness is never accepted as proof.
"""

from __future__ import annotations

from contextlib import ExitStack, closing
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
class SiteCopyManifestEntry:
    relative: str
    kind: str
    size: int | None
    digest: str | None


@dataclass(frozen=True, slots=True)
class IntegerSiteCopyResult:
    source_directory: Path
    target_directory: Path
    site_id: int
    domains: tuple[str, ...]
    layers: tuple[str, ...]
    independently_reopened: bool
    files: tuple[str, ...]
    manifest: tuple[SiteCopyManifestEntry, ...]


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


def _digest_stream(stream: object) -> tuple[int, str]:
    stream.seek(0)
    digest = sha256()
    size = 0
    for chunk in iter(lambda: stream.read(_CHUNK_SIZE), b""):
        size += len(chunk)
        digest.update(chunk)
    return size, digest.hexdigest()


def _manifest(directory: Path) -> tuple[SiteCopyManifestEntry, ...]:
    """Hash every source entry, retaining empty directories in the manifest."""

    _scan_tree(directory)
    records: list[SiteCopyManifestEntry] = []

    def visit(folder: Path) -> None:
        try:
            entries = sorted(folder.iterdir(), key=lambda path: path.name)
        except OSError as exc:
            _conflict("unreadable_source", f"cannot inspect source directory: {folder.name}: {exc}")
        for path in entries:
            try:
                info = path.lstat()
            except OSError as exc:
                _conflict("unreadable_source", f"cannot inspect source entry: {path.name}: {exc}")
            relative = path.relative_to(directory).as_posix()
            if stat.S_ISDIR(info.st_mode):
                records.append(SiteCopyManifestEntry(relative, "directory", None, None))
                visit(path)
                continue
            if not stat.S_ISREG(info.st_mode):
                _conflict("unsafe_file", f"source entry is not a regular file: {relative}")
            try:
                with path.open("rb", buffering=0) as stream:
                    size, digest = _digest_stream(stream)
            except OSError as exc:
                _conflict("unreadable_source", f"cannot read source entry: {relative}: {exc}")
            records.append(SiteCopyManifestEntry(relative, "file", size, digest))

    visit(directory)
    return tuple(records)


def _require_source_owner(owner: object | None) -> object:
    if owner is None or any(
        not callable(getattr(owner, name, None))
        for name in ("acquire_read_lease", "stop", "drain", "close")
    ):
        _conflict(
            "source_owner_authority_missing",
            "copy requires an owner with acquire_read_lease, stop, drain and close",
        )
    return owner


def _enter_source_lease(owner: object, source: Path, stack: ExitStack) -> None:
    try:
        lease = owner.acquire_read_lease(source)  # type: ignore[attr-defined]
        if isinstance(lease, bool) or lease is None:
            _conflict("source_lease_missing", "source owner did not provide a maintained read lease")
        stack.enter_context(lease)
    except SiteCopyConflict:
        raise
    except Exception as exc:
        _conflict("source_lease_unavailable", f"source owner read lease was not acquired: {exc}")


def _close_source_owner(owner: object) -> None:
    for name in ("stop", "drain", "close"):
        try:
            outcome = getattr(owner, name)()
        except SiteCopyConflict:
            raise
        except Exception as exc:
            _conflict("source_owner_lifecycle", f"source owner {name} failed: {exc}")
        if isinstance(outcome, bool):
            _conflict("source_owner_lifecycle", f"source owner {name} returned an untrusted boolean")


class MaintainedSourceOwner:
    """Maintain one real source-owner lease through stop, drain and copy."""

    def __init__(self, source_directory: Path, *, owner: object | None = None) -> None:
        if not isinstance(source_directory, Path):
            raise ValueError("source_directory must be a Path")
        owner = _require_source_owner(owner)
        approved = _approved_test_root()
        directory = _require_test_directory(source_directory, "source_directory", approved)
        site_id = _site_id_from_directory(directory)
        stack = ExitStack()
        try:
            _enter_source_lease(owner, directory, stack)
            _validate_site(directory, site_id)
        except BaseException:
            stack.close()
            raise
        self._owner = owner
        self._source_directory = directory
        self._site_id = site_id
        self._lease = stack.pop_all()
        self._manifest: tuple[SiteCopyManifestEntry, ...] | None = None
        self._exit_token: object | None = None
        self._consumed = False
        self._released = False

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
        try:
            _close_source_owner(self._owner)
            self._manifest = _manifest(self._source_directory)
            self._exit_token = object()
        except BaseException:
            self._release_lease()
            raise

    close = exit

    def __enter__(self) -> "MaintainedSourceOwner":
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback) -> None:
        try:
            self.exit()
        finally:
            if not self._consumed:
                self._release_lease()

    def release(self) -> None:
        self._release_lease()

    def _release_lease(self) -> None:
        if not self._released:
            self._lease.close()
            self._released = True

    def _take_copy_authority(self) -> tuple[Path, int, tuple[SiteCopyManifestEntry, ...]]:
        if not self.exited:
            _conflict("source_owner_active", "maintained source owner must exit before copying")
        if self._consumed:
            _conflict("source_owner_consumed", "maintained source owner can authorize one copy only")
        if self._released or self._manifest is None:
            _conflict("source_lease_lost", "maintained source owner read lease is no longer held")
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


def _copy_file(source: Path, target: Path) -> None:
    try:
        with source.open("rb", buffering=0) as stream:
            _copy_stream(stream, target)
    except OSError as exc:
        _conflict("unreadable_source", f"cannot copy source entry: {source.name}: {exc}")


def _reopen_site(root: Path, site_id: int) -> None:
    site = foundation.IntegerSite(root, site_id)
    _validate_site(site.directory, site_id)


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

    The source owner is the only accepted lifecycle authority.  A structurally
    valid destination is never published until the complete source manifest,
    including empty directories, matches the staged site and all four
    databases independently reopen.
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
        actual = _manifest(source)
        if actual != expected:
            _conflict("source_changed", "source manifest changed after the maintained owner exited")
        for record in expected:
            if record.kind == "directory":
                (stage / record.relative).mkdir(parents=True, exist_ok=True)
        files = [record for record in expected if record.kind == "file" and record.relative != "ready"]
        ready = [record for record in expected if record.kind == "file" and record.relative == "ready"]
        for record in (*files, *ready):
            _copy_file(source / record.relative, stage / record.relative)
        if _manifest(source) != expected:
            _conflict("source_changed", "source manifest changed before publishing the staged copy")
        _require_layout(stage)
        if _manifest(stage) != expected:
            _conflict("copy_mismatch", "staged site manifest does not match the source")
        _reopen_site(stage_root, source_id)
        if _manifest(stage) != expected:
            _conflict("copy_mismatch", "staged site changed during independent reopen")

        stage.rename(target)
        target_info = target.lstat()
        published_identity = (target_info.st_dev, target_info.st_ino)
        stage_root.rmdir()
        _reopen_site(target_container, source_id)
        if _manifest(target) != expected:
            _conflict("copy_mismatch", "published site manifest does not match the source")
        return IntegerSiteCopyResult(
            source_directory=source,
            target_directory=target,
            site_id=source_id,
            domains=_FOUNDATION_DOMAINS,
            layers=_FOUNDATION_LAYERS,
            independently_reopened=True,
            files=tuple(record.relative for record in expected if record.kind == "file"),
            manifest=expected,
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
    finally:
        source_owner._release_lease()


__all__ = [
    "IntegerSiteCopyResult",
    "MaintainedSourceOwner",
    "SiteCopyManifestEntry",
    "SiteCopyConflict",
    "copy_integer_site",
]
