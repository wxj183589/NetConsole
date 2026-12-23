"""Build a copy manifest under a stopped lifecycle and native source pins.

This does not stop a site, infer shutdown from a missing journal, make a copy,
or publish a manifest to disk. The lifecycle boundary is supplied by the
trusted task/collector owner and is held for the whole copy operation.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import json
import os
from pathlib import Path
from threading import Event, Lock

from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.repositories.v2_integer_foundation import _DATA_LAYERS, _SCHEMA_VERSION
from netconsole.repositories.v2_integer_site_copy_read import (
    _MAX_ENTRIES,
    _MAX_MANIFEST_BYTES,
    _MAX_PAYLOAD_BYTES,
    _Entry,
    _REQUIRED_ROOT,
    _STORES,
    _canonical_wire,
    _check_children,
    _entry_parts,
    _file_fingerprint,
    _manifest_entries,
    _pin_entry,
    _unique_fields,
)
from netconsole.repositories.v2_persistent_catalog import (
    _DOMAINS,
    _MARKER_KEYS,
    _ReadOnlySite,
    _hex,
    _rollback_header,
)
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory, pin_persistent_windows_root

_GUARD = ".netconsole-v2-collector.guard"
_ADDITIVE_READY = ".netconsole-v2-site-ready"
_SOURCE_CONTROL = {_GUARD, _ADDITIVE_READY}


@dataclass(frozen=True, slots=True)
class TrustedStoppedSiteCopySource:
    """Independent operator approval for the original private native site and guard."""

    directory: Path
    site_id: int
    source_volume_id: str
    source_file_id: str
    approved_guard_file_id: str
    approved_additive_marker_sha256: str | None = None
    approved_data_root_file_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.directory, Path) or not self.directory.is_absolute() or ".." in self.directory.parts:
            raise ValueError("source copy approval requires an absolute enrolled directory")
        require_id(self.site_id)
        if not (
            _hex(self.source_volume_id, 16)
            and _hex(self.source_file_id, 32)
            and _hex(self.approved_guard_file_id, 32)
            and self.approved_guard_file_id != self.source_file_id
        ):
            raise ValueError("source copy requires independent native directory and guard identities")
        if self.approved_additive_marker_sha256 is not None and not _hex(self.approved_additive_marker_sha256, 64):
            raise ValueError("source copy additive marker requires an independent SHA-256 pin")
        if self.approved_data_root_file_id is not None and not (
            _hex(self.approved_data_root_file_id, 32)
            and self.approved_data_root_file_id not in (self.source_file_id, self.approved_guard_file_id)
            and self.directory.name == str(self.site_id)
        ):
            raise ValueError("source copy requires the approved DATA parent and canonical integer site leaf")


@dataclass(frozen=True, slots=True)
class HeldStoppedOwnerEvidence:
    """Issued only after the trusted lifecycle has closed all source writers.

    Native lock acquisition alone does not supply this assertion. The matching
    IDs bind it to the independently approved source.
    """

    site_id: int
    source_volume_id: str
    source_file_id: str


class StoppedSiteCopyLifecycle:
    """Unify task/collector admission and the exclusive stopped-copy boundary.

    Every task or collector writer must enter :meth:`writer`. A stopped copy
    first closes that admission gate, then requires the trusted owner to stop,
    drain and close. The gate remains closed until the explicit release hook
    succeeds after the copy context exits.
    """

    _WRITER_KINDS = frozenset({"task", "collector"})

    def __init__(
        self,
        source: TrustedStoppedSiteCopySource,
        *,
        stop: Callable[[], bool],
        drain: Callable[[], bool],
        close: Callable[[], bool],
        release: Callable[[], bool],
        writer: Callable[[str], AbstractContextManager[None]] | None = None,
    ) -> None:
        if type(source) is not TrustedStoppedSiteCopySource:
            raise ValueError("stopped site copy lifecycle requires an approved source")
        if any(not callable(callback) for callback in (stop, drain, close, release)):
            raise ValueError("stopped site copy lifecycle requires stop, drain, close and release hooks")
        if writer is not None and not callable(writer):
            raise ValueError("stopped site copy lifecycle requires a callable writer hook")
        self._source = source
        self._stop = stop
        self._drain = drain
        self._close = close
        self._release = release
        self._writer = writer
        self._lock = Lock()
        self._state = "OPEN"
        self._active_writers = 0

    @contextmanager
    def writer(self, kind: str) -> Iterator[None]:
        """Admit one task or collector writer while the site is open."""
        if kind not in self._WRITER_KINDS:
            raise ValueError("site writer lease kind must be task or collector")
        with self._lock:
            if self._state != "OPEN":
                raise RuntimeError("stopped site copy lifecycle is not accepting writers")
            self._active_writers += 1
        try:
            scope = nullcontext() if self._writer is None else self._writer(kind)
            with scope:
                yield
        finally:
            with self._lock:
                self._active_writers -= 1

    @contextmanager
    def hold_stopped_owner(self, *, release_on_error: bool = True) -> Iterator[HeldStoppedOwnerEvidence]:
        """Stop and close the owner before exposing positive copy evidence.

        Copy is read-only. Explicit in-place maintenance can retain the
        stopped/failed gate after an unconfirmed operation instead of
        releasing the registered writer owner.
        """
        if type(release_on_error) is not bool:
            raise ValueError("explicit stopped-owner release policy required")
        with self._lock:
            if self._state != "OPEN":
                raise RuntimeError("stopped site copy lifecycle is not open")
            # This is the admission gate; no new task/collector writer can
            # enter while the owner drains and the native guard is acquired.
            self._state = "STOPPING"
        yielded = False
        completed = False
        try:
            if self._stop() is not True:
                raise RuntimeError("stopped site copy owner stop is unconfirmed")
            if self._drain() is not True:
                raise RuntimeError("stopped site copy owner drain is unconfirmed")
            with self._lock:
                if self._active_writers:
                    raise RuntimeError("stopped site copy owner still has active writers")
            if self._close() is not True:
                raise RuntimeError("stopped site copy owner close is unconfirmed")
            with self._lock:
                self._state = "STOPPED"
            yielded = True
            yield HeldStoppedOwnerEvidence(
                self._source.site_id, self._source.source_volume_id, self._source.source_file_id,
            )
            completed = True
        except BaseException:
            if not yielded or not release_on_error:
                with self._lock:
                    self._state = "FAILED"
            raise
        finally:
            if yielded and (completed or release_on_error):
                try:
                    if self._release() is not True:
                        raise RuntimeError("stopped site copy owner release is unconfirmed")
                except BaseException:
                    with self._lock:
                        self._state = "FAILED"
                    raise
                else:
                    with self._lock:
                        self._state = "OPEN"


@dataclass(frozen=True, slots=True)
class HeldStoppedSiteCopyPlan:
    """Manifest bytes and digest of the source, with an in-scope read path."""

    directory: Path
    site_id: int
    manifest: bytes
    manifest_sha256: str
    total_payload_bytes: int
    entry_count: int
    excluded_source_controls: tuple[str, ...]
    entries: tuple[_Entry, ...]


@contextmanager
def _pin_stopped_copy_source(source: TrustedStoppedSiteCopySource) -> Iterator[HeldPrivateWindowsDirectory]:
    """Pin the independently approved DATA root and its exact private site child.

    A formal site inherits the private DATA root ACL rather than owning a
    protected root DACL itself. Only an explicit independent parent ID allows
    this child admission. A directly protected source keeps its existing
    native root admission; there is no fallback on ACL or identity failure.
    """
    parent_id = source.approved_data_root_file_id
    directory = source.directory if parent_id is None else source.directory.parent
    with pin_persistent_windows_root(directory) as protected:
        if parent_id is None:
            if (protected.volume_id, protected.file_id) != (source.source_volume_id, source.source_file_id):
                raise ValueError("stopped source differs from the independently approved native directory")
            yield protected
            return
        if (protected.volume_id, protected.file_id) != (source.source_volume_id, parent_id):
            raise ValueError("stopped source differs from the independently approved DATA parent")
        site_path = protected.canonical_root / str(source.site_id)
        if site_path != source.directory:
            raise ValueError("stopped source is not the independently approved canonical site child")
        handle, identity = protected.api.open_checked(
            site_path, protected.held, directory=True, read_control=True,
        )
        protected.acl.check(handle, protected=False)
        if (f"{int(identity.volume):016x}", bytes(identity.file_id).hex()) != (
            source.source_volume_id, source.source_file_id,
        ):
            raise ValueError("stopped source differs from the independently approved native directory")
        yield HeldPrivateWindowsDirectory(
            site_path, protected.api, protected.acl, protected.held, protected.volume_id, source.source_file_id,
        )


def _check_source_additive_marker(root: HeldPrivateWindowsDirectory, source: TrustedStoppedSiteCopySource) -> None:
    approved_digest = source.approved_additive_marker_sha256
    if approved_digest is None:
        raise ValueError("source additive READY marker is not independently approved")
    handle, _ = _pin_entry(root, (_ADDITIVE_READY,), directory=False)
    length = root.api.snapshot_length(handle, 4096)
    raw = b"".join(root.api.snapshot_chunks(handle, length))
    if not compare_digest(sha256(raw).hexdigest(), approved_digest):
        raise ValueError("source additive READY marker does not match its approved digest")
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
        valid = (
            type(body) is dict and body.keys() == _MARKER_KEYS | {"primary_ready_marker_sha256"}
            and _canonical_wire(body) == raw and body["kind"] == "netconsole-v2-site-ready"
            and type(body["schema"]) is int and body["schema"] == 1
            and type(body["site_schema"]) is int and body["site_schema"] == _SCHEMA_VERSION
            and body["profile"] == "integer-v2" and body["state"] == "READY"
            and decode_id(body["site_id"]) == source.site_id
            and body["root_volume_id"] == root.volume_id and _hex(body["root_file_id"], 32)
            and (source.approved_data_root_file_id is None or body["root_file_id"] == source.approved_data_root_file_id)
            and _hex(body["static_snapshot_sha256"], 64) and _hex(body["primary_ready_marker_sha256"], 64)
        )
    except (ValueError, RecursionError) as exc:
        raise ValueError("invalid source additive READY marker") from exc
    if not valid:
        raise ValueError("source additive READY marker does not match the original site")


def _scan(
    root: HeldPrivateWindowsDirectory, source: TrustedStoppedSiteCopySource,
) -> tuple[list[dict[str, object]], int, dict[tuple[str, ...], set[str]], tuple[str, ...]]:
    rows: list[dict[str, object]] = []
    children: dict[tuple[str, ...], set[str]] = {}
    aliases: set[tuple[str, ...]] = set()
    pending: list[tuple[str, ...]] = [()]
    total = 0
    excluded = set()
    # The wrapper adds under 1024 bytes; cap aggregate row encoding up front.
    manifest_remaining = _MAX_MANIFEST_BYTES - 1024
    while pending:
        parent = pending.pop()
        names: set[str] = set()
        with os.scandir(root.canonical_root.joinpath(*parent)) as scan:
            for entry in scan:
                if len(rows) >= _MAX_ENTRIES:
                    raise ValueError("stopped source copy exceeds its file count limit")
                path = "/".join((*parent, entry.name))
                parts = _entry_parts(path)
                alias = tuple(part.casefold() for part in parts)
                if alias in aliases or (not parent and entry.name not in _REQUIRED_ROOT | _SOURCE_CONTROL):
                    raise ValueError("stopped source copy contains an alias or unexpected child")
                names.add(entry.name)
                aliases.add(alias)
                directory = entry.is_dir(follow_symlinks=False)
                if not parent and directory != (entry.name in _DATA_LAYERS):
                    raise ValueError("stopped source copy foundation child has the wrong kind")
                if not parent and entry.name in _SOURCE_CONTROL:
                    # Never propagate source-bound collector authority or
                    # additive READY receipts into an independent copy.
                    excluded.add(entry.name)
                    if entry.name == _ADDITIVE_READY:
                        _check_source_additive_marker(root, source)
                    continue
                item: dict[str, object] = {"path": path}
                if directory:
                    _pin_entry(root, parts, directory=True)
                    pending.append(parts)
                else:
                    handle, _ = _pin_entry(root, parts, directory=False)
                    length, digest, header = _file_fingerprint(root, handle, _MAX_PAYLOAD_BYTES - total)
                    if not parent and entry.name in _STORES:
                        _rollback_header(header)
                    item.update({"bytes": length, "sha256": digest})
                    total += length
                manifest_remaining -= len(_canonical_wire(item)) + 1
                if manifest_remaining < 0:
                    raise ValueError("stopped source copy exceeds its manifest byte limit")
                rows.append(item)
        children[parent] = names

    if _GUARD not in excluded or (source.approved_additive_marker_sha256 is not None) != (_ADDITIVE_READY in excluded):
        raise ValueError("source copy control metadata differs from the independent approval")
    return sorted(rows, key=lambda item: str(item["path"])), total, children, tuple(sorted(excluded))


@contextmanager
def prepare_stopped_site_copy(
    source: TrustedStoppedSiteCopySource,
    lifecycle: StoppedSiteCopyLifecycle,
) -> Iterator[HeldStoppedSiteCopyPlan]:
    """Return a bounded plan only while the original site remains pinned and stopped."""
    if type(source) is not TrustedStoppedSiteCopySource or type(lifecycle) is not StoppedSiteCopyLifecycle:
        raise ValueError("stopped site copy requires an approved source and lifecycle lease")
    if (
        lifecycle._source.directory, lifecycle._source.site_id,
        lifecycle._source.source_volume_id, lifecycle._source.source_file_id,
        lifecycle._source.approved_data_root_file_id,
    ) != (
        source.directory, source.site_id, source.source_volume_id, source.source_file_id,
        source.approved_data_root_file_id,
    ):
        raise ValueError("stopped site copy lifecycle does not bind the approved source")
    with lifecycle.hold_stopped_owner() as evidence:
        with _prepare_stopped_copy_plan(source, evidence) as plan:
            yield plan


@contextmanager
def _prepare_stopped_copy_plan(
    source: TrustedStoppedSiteCopySource, evidence: HeldStoppedOwnerEvidence,
) -> Iterator[HeldStoppedSiteCopyPlan]:
    """Common native plan under the caller's independently held positive stop evidence."""
    if type(evidence) is not HeldStoppedOwnerEvidence or (
        type(evidence.site_id) is not int
        or (evidence.site_id, evidence.source_volume_id, evidence.source_file_id)
        != (source.site_id, source.source_volume_id, source.source_file_id)
    ):
        raise ValueError("positive stopped-owner evidence does not bind the approved source")
    with _pin_stopped_copy_source(source) as root:
        # Existing formal collectors reserve this object with writable
        # access. Its read-only snapshot handle rejects such overlap in
        # either order and retains no-write/no-delete while the plan lives.
        guard, guard_file_id = _pin_entry(root, (_GUARD,), directory=False)
        if guard_file_id.hex() != source.approved_guard_file_id or root.api.snapshot_length(guard, 0) != 0:
            raise ValueError("stopped source collector guard differs from the approval")

        yield from _plan_with_held_source(source, root)


def _plan_with_held_source(source: TrustedStoppedSiteCopySource, root: HeldPrivateWindowsDirectory):
    """Internal exact inventory; caller retains independently verified native guard.

    Ordinary copy owns a snapshot-only guard. Explicit stopped maintenance
    owns the existing same guard as a writer across the backup and subsequent
    write, so the inventory cannot acquire an incompatible second guard.
    The caller retains the native guard and directory pins for the entire
    yielded plan; this function never creates or authorizes a reservation.
    """
    rows, total, children, excluded = _scan(root, source)
    entries = _manifest_entries(rows)
    closed = Event()
    root.held.callback(closed.set)
    site = _ReadOnlySite(root.canonical_root, source.site_id, closed)
    for domain in _DOMAINS:
        with closing(site._open(domain)) as db:
            with closing(db.execute("PRAGMA quick_check(1)")) as check:
                if check.fetchmany(2) != [("ok",)]:
                    raise ValueError("stopped source database failed SQLite quick_check")
            with closing(db.execute("PRAGMA foreign_key_check")) as violations:
                if violations.fetchone() is not None:
                    raise ValueError("stopped source database has a foreign-key violation")
    for parent, expected in children.items():
        _check_children(root.canonical_root, parent, expected)
    raw = _canonical_wire({
        "kind": "netconsole-v2-stopped-site-copy",
        "schema": 1,
        "site_id": encode_id(source.site_id),
        "site_schema": _SCHEMA_VERSION,
        "source_volume_id": root.volume_id,
        "source_file_id": root.file_id,
        "entries": rows,
    })
    if len(raw) > _MAX_MANIFEST_BYTES:
        raise ValueError("stopped source copy exceeds its manifest byte limit")
    yield HeldStoppedSiteCopyPlan(
        root.canonical_root, source.site_id, raw, sha256(raw).hexdigest(), total, len(rows), excluded, entries,
    )

__all__ = [
    "HeldStoppedOwnerEvidence",
    "HeldStoppedSiteCopyPlan",
    "StoppedSiteCopyLifecycle",
    "TrustedStoppedSiteCopySource",
    "prepare_stopped_site_copy",
]
