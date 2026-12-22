"""Build a copy manifest under trusted, held stopped-owner and native source pins.

This does not stop a site, infer shutdown from a missing journal, make a copy,
publish a manifest to disk, or issue the closure required from the actual owner.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
from threading import Event

from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_foundation import _DATA_LAYERS, _SCHEMA_VERSION
from netconsole.repositories.v2_integer_site_copy_read import (
    _MAX_ENTRIES,
    _MAX_MANIFEST_BYTES,
    _MAX_PAYLOAD_BYTES,
    _OPTIONAL_ROOT,
    _REQUIRED_ROOT,
    _STORES,
    _canonical_wire,
    _check_children,
    _entry_parts,
    _file_fingerprint,
    _manifest_entries,
    _pin_entry,
)
from netconsole.repositories.v2_persistent_catalog import (
    _DOMAINS,
    _ReadOnlySite,
    _hex,
    _rollback_header,
)
from netconsole.storage.v2_persistent_bootstrap import HeldPrivateWindowsDirectory, pin_persistent_windows_root

_GUARD = ".netconsole-v2-collector.guard"


@dataclass(frozen=True, slots=True)
class TrustedStoppedSiteCopySource:
    """Independent operator approval for the original private native site and guard."""

    directory: Path
    site_id: int
    source_volume_id: str
    source_file_id: str
    approved_guard_file_id: str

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


@dataclass(frozen=True, slots=True)
class HeldStoppedOwnerEvidence:
    """Issued only by a trusted held owner after blocking admission and draining.

    The issuer must retain its stop boundary through context exit, and have
    confirmed the site writers, collectors, queues and handles drained. The
    matching IDs bind that positive assertion; native lock acquisition alone
    does not supply it. There is intentionally no product issuer yet.
    """

    site_id: int
    source_volume_id: str
    source_file_id: str


@dataclass(frozen=True, slots=True)
class HeldStoppedSiteCopyPlan:
    """Manifest bytes and digest of the source, with an in-scope read path."""

    directory: Path
    site_id: int
    manifest: bytes
    manifest_sha256: str
    total_payload_bytes: int
    entry_count: int


def _scan(
    root: HeldPrivateWindowsDirectory, guard: int,
) -> tuple[list[dict[str, object]], int, dict[tuple[str, ...], set[str]]]:
    rows: list[dict[str, object]] = []
    children: dict[tuple[str, ...], set[str]] = {}
    aliases: set[tuple[str, ...]] = set()
    pending: list[tuple[str, ...]] = [()]
    total = 0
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
                if alias in aliases or not parent and entry.name not in _REQUIRED_ROOT | _OPTIONAL_ROOT:
                    raise ValueError("stopped source copy contains an alias or unexpected child")
                names.add(entry.name)
                aliases.add(alias)
                directory = entry.is_dir(follow_symlinks=False)
                if not parent and directory != (entry.name in _DATA_LAYERS):
                    raise ValueError("stopped source copy foundation child has the wrong kind")
                item: dict[str, object] = {"path": path}
                if directory:
                    _pin_entry(root, parts, directory=True)
                    pending.append(parts)
                else:
                    handle = guard if parts == (_GUARD,) else _pin_entry(root, parts, directory=False)[0]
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

    _manifest_entries(rows)
    return sorted(rows, key=lambda item: str(item["path"])), total, children


@contextmanager
def prepare_stopped_site_copy(
    source: TrustedStoppedSiteCopySource,
    hold_stopped_owner: Callable[[], AbstractContextManager[HeldStoppedOwnerEvidence]],
) -> Iterator[HeldStoppedSiteCopyPlan]:
    """Return a bounded plan only while the original site remains pinned and stopped."""
    if type(source) is not TrustedStoppedSiteCopySource or not callable(hold_stopped_owner):
        raise ValueError("stopped site copy requires an approved source and a trusted held owner")
    with hold_stopped_owner() as evidence:
        if type(evidence) is not HeldStoppedOwnerEvidence or (
            type(evidence.site_id) is not int
            or (evidence.site_id, evidence.source_volume_id, evidence.source_file_id)
            != (source.site_id, source.source_volume_id, source.source_file_id)
        ):
            raise ValueError("positive stopped-owner evidence does not bind the approved source")
        with pin_persistent_windows_root(source.directory) as root:
            if (root.volume_id, root.file_id) != (source.source_volume_id, source.source_file_id):
                raise ValueError("stopped source differs from the independently approved native directory")

            # Existing formal collectors reserve this object with writable
            # access. Its read-only snapshot handle rejects such overlap in
            # either order and retains no-write/no-delete while the plan lives.
            guard, guard_file_id = _pin_entry(root, (_GUARD,), directory=False)
            if guard_file_id.hex() != source.approved_guard_file_id or root.api.snapshot_length(guard, 0) != 0:
                raise ValueError("stopped source collector guard differs from the approval")

            rows, total, children = _scan(root, guard)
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
                root.canonical_root, source.site_id, raw, sha256(raw).hexdigest(), total, len(rows),
            )


__all__ = [
    "HeldStoppedOwnerEvidence",
    "HeldStoppedSiteCopyPlan",
    "TrustedStoppedSiteCopySource",
    "prepare_stopped_site_copy",
]
