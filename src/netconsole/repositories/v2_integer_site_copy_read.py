"""Independent, read-only admission of a whole stopped V2 site copy.

Only a trusted operator may bind a stopped-source manifest digest to a new
native directory identity. This reader never stops writers, promotes a copy,
rewrites READY, creates a site, or grants collector/identity allocation.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
from hmac import compare_digest
import json
import os
from pathlib import Path
from threading import Condition, Event

from netconsole.core.v2_integer_identity import decode_id, require_id
from netconsole.repositories.v2_integer_foundation import _DATA_LAYERS, _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import (
    _DOMAINS,
    _ReadOnlySite,
    _hex,
    _rollback_header,
)
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory, pin_persistent_windows_root

_MAX_MANIFEST_BYTES = 2 * 1024 * 1024
_MAX_ENTRIES = 8192
_MAX_PAYLOAD_BYTES = 1 << 40
_MANIFEST_KEYS = {
    "kind", "schema", "site_id", "site_schema", "source_volume_id", "source_file_id", "entries",
}
_STORES = {f"{domain}.sqlite3" for domain in _DOMAINS}
_REQUIRED_ROOT = _STORES | set(_DATA_LAYERS) | {"ready"}
_RESERVED = {
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in "123456789¹²³"),
}
_FORBIDDEN_CHARS = frozenset('<>:"\\|?*')


@dataclass(frozen=True, slots=True)
class TrustedStoppedSiteCopyEnrollment:
    """Out-of-band authorization; never construct from copy contents or renderer input.

    The manifest digest must originate from the stopped source, not a scan of
    the destination. Destination volume/file IDs independently select the new
    private directory and do not need to match the original computer.
    """

    directory: Path
    site_id: int
    destination_volume_id: str
    destination_file_id: str
    approved_manifest_sha256: str
    approved_destination_parent_file_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.directory, Path) or not self.directory.is_absolute() or ".." in self.directory.parts:
            raise ValueError("site copy admission requires an absolute enrolled directory")
        require_id(self.site_id)
        if not (
            _hex(self.destination_volume_id, 16)
            and _hex(self.destination_file_id, 32)
            and _hex(self.approved_manifest_sha256, 64)
        ):
            raise ValueError("site copy requires independent manifest and destination identity pins")
        if self.approved_destination_parent_file_id is not None and not (
            _hex(self.approved_destination_parent_file_id, 32)
            and self.approved_destination_parent_file_id != self.destination_file_id
            and self.directory != self.directory.parent
            and len(_entry_parts(self.directory.name)) == 1
        ):
            raise ValueError("site copy requires an independent destination parent identity and ordinary child")


@dataclass(frozen=True, slots=True)
class _Entry:
    parts: tuple[str, ...]
    length: int | None
    digest: str | None

    @property
    def is_directory(self) -> bool:
        return self.length is None


def _unique_fields(items: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key, value in items:
        if key in fields:
            raise ValueError("duplicate site copy manifest field")
        fields[key] = value
    return fields


def _entry_parts(value: object) -> tuple[str, ...]:
    if type(value) is not str or not 0 < len(value) <= 512:
        raise ValueError("invalid site copy relative path")
    parts = tuple(value.split("/"))
    if len(parts) > 32 or any(
        not part or part.endswith((".", " ")) or len(part.encode("utf-16-le")) > 510
        or part.partition(".")[0].rstrip().upper() in _RESERVED
        or any(ord(char) < 32 or char in _FORBIDDEN_CHARS for char in part)
        for part in parts
    ):
        raise ValueError("site copy contains an unsafe Windows path")
    return parts


def _canonical_wire(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _manifest(enrollment: TrustedStoppedSiteCopyEnrollment, raw: bytes) -> tuple[_Entry, ...]:
    if type(raw) is not bytes or not 0 < len(raw) <= _MAX_MANIFEST_BYTES or not compare_digest(
        sha256(raw).hexdigest(), enrollment.approved_manifest_sha256,
    ):
        raise ValueError("stopped-source site copy manifest pin mismatch")
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
        canonical = _canonical_wire(body)
    except (ValueError, RecursionError) as exc:
        raise ValueError("invalid stopped-source site copy manifest") from exc
    if (
        type(body) is not dict or body.keys() != _MANIFEST_KEYS or raw != canonical
        or body["kind"] != "netconsole-v2-stopped-site-copy"
        or type(body["schema"]) is not int or body["schema"] != 1
        or type(body["site_schema"]) is not int or body["site_schema"] != _SCHEMA_VERSION
        or decode_id(body["site_id"]) != enrollment.site_id
        or not _hex(body["source_volume_id"], 16) or not _hex(body["source_file_id"], 32)
    ):
        raise ValueError("invalid stopped-source site copy identity or layout contract")
    if (body["source_volume_id"], body["source_file_id"]) == (
        enrollment.destination_volume_id, enrollment.destination_file_id,
    ):
        raise ValueError("site copy cannot open the original stopped-source directory")

    return _manifest_entries(body["entries"])


def _manifest_entries(items: object) -> tuple[_Entry, ...]:
    if type(items) is not list or not 0 < len(items) <= _MAX_ENTRIES:
        raise ValueError("site copy manifest requires a bounded inventory")
    entries: dict[tuple[str, ...], _Entry] = {}
    aliases = set()
    total_length = 0
    for item in items:
        if type(item) is not dict or "path" not in item:
            raise ValueError("invalid site copy manifest entry")
        parts = _entry_parts(item["path"])
        alias = tuple(part.casefold() for part in parts)
        if alias in aliases or (len(parts) > 1 and parts[0] not in _DATA_LAYERS):
            raise ValueError("site copy contains a duplicate, alias, or unexpected path")
        aliases.add(alias)
        if item.keys() == {"path"}:
            entries[parts] = _Entry(parts, None, None)
        elif (
            item.keys() == {"path", "bytes", "sha256"} and type(item["bytes"]) is int
            and 0 <= item["bytes"] <= _MAX_PAYLOAD_BYTES - total_length and _hex(item["sha256"], 64)
        ):
            total_length += item["bytes"]
            entries[parts] = _Entry(parts, item["bytes"], item["sha256"])
        else:
            raise ValueError("invalid site copy manifest file size, digest, or kind")

    top = {parts[0] for parts in entries if len(parts) == 1}
    if top != _REQUIRED_ROOT:
        raise ValueError("site copy manifest does not contain exactly the expected foundation")
    for parts, entry in entries.items():
        if len(parts) == 1 and entry.is_directory != (parts[0] in _DATA_LAYERS):
            raise ValueError("unexpected site copy foundation entry kind")
        if len(parts) > 1 and (parts[:-1] not in entries or not entries[parts[:-1]].is_directory):
            raise ValueError("site copy manifest lacks a parent directory")
    if entries[("ready",)].length != 0:
        raise ValueError("site copy READY witness must be empty")
    return tuple(entries[parts] for parts in sorted(entries))


def _check_children(directory: Path, parts: tuple[str, ...], expected: set[str]) -> None:
    remaining = expected.copy()
    with os.scandir(directory.joinpath(*parts)) as scan:
        for child in scan:
            if child.name not in remaining:
                raise ValueError("site copy contains an unexpected child")
            remaining.remove(child.name)
    if remaining:
        raise ValueError("site copy lacks an expected child")


def _pin_entry(
    root: HeldPrivateWindowsDirectory, parts: tuple[str, ...], *, directory: bool,
) -> tuple[int, bytes]:
    handle, identity = root.api.open_checked(
        root.canonical_root.joinpath(*parts), root.held, directory=directory, read_control=True,
        snapshot_reader=not directory,
    )
    root.acl.check(handle, protected=False)
    if f"{int(identity.volume):016x}" != root.volume_id:
        raise ValueError("site copy child crossed its approved volume")
    return handle, bytes(identity.file_id)


def _file_fingerprint(root: HeldPrivateWindowsDirectory, handle: int, limit: int) -> tuple[int, str, bytes]:
    length = root.api.snapshot_length(handle, limit)
    digest = sha256()
    header = b""
    for chunk in root.api.snapshot_chunks(handle, length):
        if len(header) < 100:
            header += chunk[:100 - len(header)]
        digest.update(chunk)
    return length, digest.hexdigest(), header


def _verify_copied_payload(
    root: HeldPrivateWindowsDirectory, entries: tuple[_Entry, ...], site_id: int,
) -> _ReadOnlySite:
    children: dict[tuple[str, ...], set[str]] = {(): set()}
    for entry in entries:
        children.setdefault(entry.parts[:-1], set()).add(entry.parts[-1])
        if entry.is_directory:
            children.setdefault(entry.parts, set())

    directory = root.canonical_root
    _check_children(directory, (), children[()])
    for entry in entries:
        handle, _ = _pin_entry(root, entry.parts, directory=entry.is_directory)
        if entry.is_directory:
            _check_children(directory, entry.parts, children[entry.parts])
            continue

        assert entry.length is not None and entry.digest is not None
        length, digest, header = _file_fingerprint(root, handle, entry.length)
        if length != entry.length:
            raise ValueError("copied site file size differs from the stopped-source manifest")
        if not compare_digest(digest, entry.digest):
            raise ValueError("copied site file digest differs from the stopped-source manifest")
        if len(entry.parts) == 1 and entry.parts[0] in _STORES:
            _rollback_header(header)

    closed = Event()
    root.held.callback(closed.set)
    site = _ReadOnlySite(directory, site_id, closed)
    for domain in _DOMAINS:
        with closing(site._open(domain)):
            pass
    for parts in children:
        _check_children(directory, parts, children[parts])
    return site



class _TrackedCopyConnection:
    """Preserve the native read-only connection and track its actual close."""

    def __init__(self, connection, released):
        self._connection = connection
        self._released = released

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, *args):
        return self._connection.__exit__(*args)

    def close(self):
        self._connection.close()
        if self._released is not None:
            released, self._released = self._released, None
            released()


class _StoppedCopyReadLease:
    """No new queries after stop; cancel SQLite work and count real connections."""

    def __init__(self, site: _ReadOnlySite):
        self._site = site
        self.directory = site.directory
        self.site_id = site.site_id
        self._stopping = Event()
        self._condition = Condition()
        self._connections = 0
        self._read_scopes = 0

    @property
    def domains(self):
        return self._site.domains

    def active(self):
        return self._site.active() and not self._stopping.is_set()

    def begin_shutdown(self):
        with self._condition:
            self._stopping.set()

    def wait_drained(self, timeout=5):
        with self._condition:
            return self._condition.wait_for(lambda: self._connections == 0 and self._read_scopes == 0, timeout)

    @contextmanager
    def transaction_guard(self):
        """Immutable pinned copy can serve read-only multi-store requests.

        Count the whole read scope (including gaps between SQLite handles)
        so shutdown cannot release source pins while a reader resumes.
        """
        with self._condition:
            if not self.active():
                raise PermissionError("stopped-copy lease ended")
            self._read_scopes += 1
        try:
            yield
            if not self.active():
                raise PermissionError("stopped-copy lease ended")
        finally:
            with self._condition:
                self._read_scopes -= 1
                self._condition.notify_all()

    def _released(self):
        with self._condition:
            self._connections -= 1
            self._condition.notify_all()

    def _open(self, store):
        with self._condition:
            if not self.active():
                raise ValueError("stopped-copy lease is not active")
            self._connections += 1
        db = None
        try:
            db = self._site._open(store)
            # Runs in the SQLite worker thread; no cross-thread cursor access
            # and no source mutation. A long scan stops promptly on shutdown.
            db.set_progress_handler(lambda: int(self._stopping.is_set()), 1000)
            return _TrackedCopyConnection(db, self._released)
        except BaseException:
            if db is not None:
                db.close()
            self._released()
            raise


@contextmanager
def open_verified_stopped_site_copy(
    enrollment: TrustedStoppedSiteCopyEnrollment, manifest: bytes, *, pin_destination=None,
) -> Iterator[_StoppedCopyReadLease]:
    """Hold and verify exact copied bytes, then expose only closed read-only stores."""
    if type(enrollment) is not TrustedStoppedSiteCopyEnrollment:
        raise ValueError("trusted stopped-site copy enrollment is required")
    entries = _manifest(enrollment, manifest)
    parent_id = enrollment.approved_destination_parent_file_id
    directory = enrollment.directory if parent_id is None else enrollment.directory.parent
    with (pin_destination or pin_persistent_windows_root)(directory) as approved:
        if parent_id is None:
            root = approved
        else:
            # Newly copied site directories inherit their independently
            # protected destination parent ACL. Do not accept inheritance
            # from a caller-selected or merely existing directory.
            if (approved.canonical_root, approved.volume_id, approved.file_id) != (
                directory, enrollment.destination_volume_id, parent_id,
            ):
                raise ValueError("copied site parent differs from the independently approved native directory")
            _, identity = _pin_entry(approved, (enrollment.directory.name,), directory=True)
            root = replace(
                approved, canonical_root=enrollment.directory, file_id=identity.hex(),
            )
        if (root.canonical_root, root.volume_id, root.file_id) != (
            enrollment.directory, enrollment.destination_volume_id, enrollment.destination_file_id,
        ):
            raise ValueError("copied site differs from the approved native directory")
        lease = _StoppedCopyReadLease(_verify_copied_payload(root, entries, enrollment.site_id))
        try:
            yield lease
        finally:
            lease.begin_shutdown()
            if not lease.wait_drained():
                raise RuntimeError("stopped-copy SQLite connections did not drain")


__all__ = ["TrustedStoppedSiteCopyEnrollment", "open_verified_stopped_site_copy"]
