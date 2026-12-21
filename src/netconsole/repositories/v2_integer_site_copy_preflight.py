"""Read-only admission checks for an already-copied V2 TEST site.

This module only decides whether a detached copy may be opened.  It never opens
the source, copies files, replaces paths, writes a receipt, or opens a business
data root.  The four SQLite domains are checked through the foundation's
read-only ``IntegerSite`` verifier; this module does not duplicate its schema
or identity SQL.
"""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from netconsole.core.runtime_environment import runtime_mode, test_data_root_base
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_integer_identity import require_id

from . import v2_integer_foundation as foundation

CLOSED_DELETE = "closed_delete"
CONSISTENT_EXPORT = "consistent_export"
_DISPOSITIONS = frozenset({CLOSED_DELETE, CONSISTENT_EXPORT})
_SQLITE_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
_FOUNDATION_DOMAINS = tuple(foundation._STORES)
_FOUNDATION_LAYERS = tuple(foundation._DATA_LAYERS)


class SiteCopyConflict(ValueError):
    """A detached-site structure or boundary is not independently proven."""

    def __init__(self, code: str, detail: str) -> None:
        if type(code) is not str or not code or type(detail) is not str or not detail:
            raise ValueError("site copy conflict needs a code and detail")
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True, slots=True)
class SourceClosureWitness:
    """External evidence supplied by the stop/drain owner.

    These flags are assertions from an independent coordinator, not facts this
    read-only probe can create.  ``consistent_export`` additionally requires an
    opaque receipt identifying the independent export check.
    """

    stop_complete: bool
    drain_complete: bool
    process_exited: bool
    exclusive_source_permission: bool
    disposition: str
    source_path: Path | None = None
    independent_export_receipt: str | None = None


@dataclass(frozen=True, slots=True)
class IntegerSiteCopyPreflight:
    """Separate structural target eligibility from formal open eligibility."""

    site_directory: Path
    site_id: int
    domains: tuple[str, ...]
    layers: tuple[str, ...]
    structure_eligible: bool
    formal_eligible: bool
    formal_rejection_codes: tuple[str, ...]
    source_closure: SourceClosureWitness | None

    @property
    def target_eligible(self) -> bool:
        """Whether the detached target itself passed read-only checks."""

        return self.structure_eligible

    @property
    def open_eligible(self) -> bool:
        """Whether formal independent opening is allowed by all supplied evidence."""

        return self.formal_eligible


def _conflict(code: str, detail: str) -> NoReturn:
    raise SiteCopyConflict(code, detail)


def _same_or_nested(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _overlaps(left: Path, right: Path) -> bool:
    return _same_or_nested(left, right) or _same_or_nested(right, left)


def _is_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _canonical_path(path: Path, label: str) -> Path:
    try:
        candidate = Path(path)
        if not candidate.is_absolute():
            _conflict("unsafe_path", f"{label} requires a canonical absolute path")
        canonical = safe_path(candidate)
        if canonical != candidate:
            _conflict("unsafe_path", f"{label} is not the canonical path")
        return canonical
    except SiteCopyConflict:
        raise
    except ValueError as exc:
        if "Reparse point" in str(exc):
            _conflict("unsafe_link", f"{label} contains a link or reparse point")
        _conflict("unsafe_path", f"{label} is not a safe ordinary path")
    except (OSError, TypeError):
        _conflict("unsafe_path", f"{label} is not a safe ordinary path")


def _approved_test_root() -> Path:
    if (
        runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
    ):
        _conflict("test_only", "detached V2 site copies require an isolated TEST runtime")
    try:
        return safe_path(test_data_root_base() / "_runs")
    except (OSError, ValueError):
        _conflict("test_storage", "authorized TEST storage is not safely addressable")


def _require_site_directory(site_directory: Path, site_id: int, approved: Path) -> Path:
    directory = _canonical_path(Path(site_directory), "site_directory")
    try:
        relative = directory.relative_to(approved)
    except ValueError:
        _conflict("outside_test_storage", "site_directory is outside the authorized TEST _runs root")
    if len(relative.parts) < 3:
        _conflict("outside_test_run", "site_directory is not inside one authorized TEST run")
    if directory.name != str(site_id):
        _conflict("site_identity", "site_directory leaf does not equal the requested integer site_id")
    try:
        info = directory.lstat()
    except OSError:
        _conflict("missing_site_directory", "site_directory is not readable")
    if _is_reparse(info) or not stat.S_ISDIR(info.st_mode):
        _conflict("unsafe_link", "site_directory must be an ordinary directory")
    return directory


def _scan_tree(directory: Path) -> None:
    try:
        entries = list(directory.iterdir())
    except OSError:
        _conflict("unreadable_site_directory", "site_directory contents are not readable")
    for entry in entries:
        try:
            info = entry.lstat()
        except OSError:
            _conflict("unreadable_site_directory", f"cannot inspect {entry.name}")
        if _is_reparse(info):
            _conflict("unsafe_link", f"site copy contains a link or reparse point: {entry.name}")
        if any(entry.name.endswith(suffix) for suffix in _SQLITE_SIDECAR_SUFFIXES):
            _conflict("sqlite_sidecar", f"site copy contains an SQLite sidecar: {entry.name}")
        if stat.S_ISDIR(info.st_mode):
            _scan_tree(entry)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            _conflict("shared_file", f"site copy contains a hard-linked file: {entry.name}")
        elif not stat.S_ISREG(info.st_mode):
            _conflict("unsafe_file", f"site copy contains a non-regular entry: {entry.name}")


def _require_layout(directory: Path) -> None:
    required = {
        *(f"{domain}.sqlite3" for domain in _FOUNDATION_DOMAINS),
        *_FOUNDATION_LAYERS,
        "ready",
    }
    try:
        actual = {entry.name for entry in directory.iterdir()}
    except OSError:
        _conflict("unreadable_site_directory", "site_directory contents are not readable")
    _scan_tree(directory)
    missing = sorted(required - actual)
    if missing:
        _conflict("incomplete_layout", f"site copy is missing required entries: {', '.join(missing)}")
    unexpected = sorted(actual - required)
    if unexpected:
        _conflict("unexpected_entry", f"site copy has unregistered entries: {', '.join(unexpected)}")
    for domain in _FOUNDATION_DOMAINS:
        path = directory / f"{domain}.sqlite3"
        info = path.lstat()
        if _is_reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            _conflict("unsafe_file", f"{domain}.sqlite3 must be an individually owned regular file")
    for layer in _FOUNDATION_LAYERS:
        path = directory / layer
        info = path.lstat()
        if _is_reparse(info) or not stat.S_ISDIR(info.st_mode):
            _conflict("unsafe_link", f"{layer} must be an ordinary directory")
    ready = (directory / "ready").lstat()
    if _is_reparse(ready) or not stat.S_ISREG(ready.st_mode) or ready.st_nlink != 1:
        _conflict("invalid_ready", "ready must be an individually owned regular file")


def _check_witness(
    witness: SourceClosureWitness | None,
    *,
    site_directory: Path,
    active_path: Path,
) -> tuple[str, ...]:
    if witness is None:
        return ("source_closure_witness_missing",)
    if type(witness) is not SourceClosureWitness:
        return ("source_closure_witness_invalid",)
    missing = tuple(
        code
        for attribute, code in (
            ("stop_complete", "stop_receipt_missing"),
            ("drain_complete", "drain_receipt_missing"),
            ("process_exited", "process_exit_receipt_missing"),
            ("exclusive_source_permission", "exclusive_source_permission_missing"),
        )
        if getattr(witness, attribute) is not True
    )
    reasons = list(missing)
    if witness.disposition not in _DISPOSITIONS:
        reasons.append("source_disposition_invalid")
    if witness.disposition == CLOSED_DELETE:
        if witness.source_path is None:
            reasons.append("source_delete_witness_missing")
        else:
            try:
                source = _canonical_path(Path(witness.source_path), "source_path")
            except SiteCopyConflict:
                reasons.append("source_delete_witness_invalid")
            else:
                if _overlaps(source, site_directory) or _overlaps(source, active_path):
                    reasons.append("source_active_or_target_overlap")
                else:
                    try:
                        source.lstat()
                    except FileNotFoundError:
                        pass
                    except OSError:
                        reasons.append("source_deletion_unverified")
                    else:
                        reasons.append("source_not_deleted")
    elif witness.disposition == CONSISTENT_EXPORT:
        receipt = witness.independent_export_receipt
        if type(receipt) is not str or not receipt.strip():
            reasons.append("consistent_export_witness_missing")
        if witness.source_path is not None:
            try:
                source = _canonical_path(Path(witness.source_path), "source_path")
            except SiteCopyConflict:
                reasons.append("source_export_witness_invalid")
            else:
                if _overlaps(source, site_directory) or _overlaps(source, active_path):
                    reasons.append("source_active_or_target_overlap")
    return tuple(dict.fromkeys(reasons))


def preflight_integer_site_copy(
    site_directory: Path,
    *,
    site_id: int,
    active_path: Path,
    source_closure: SourceClosureWitness | None = None,
    protected_roots: Iterable[Path] = (),
) -> IntegerSiteCopyPreflight:
    """Evaluate one detached V2 site without mutating or opening its source.

    A structurally valid copy is reported with ``formal_eligible=False`` when
    stop/drain/process-exit and exclusive-source evidence is absent or
    incomplete.  That result is an explicit rejection of formal opening, not a
    recovery or product-acceptance claim.
    """

    try:
        site_id = require_id(site_id)
    except ValueError:
        _conflict("invalid_site_id", "site_id must be a positive integer")
    approved = _approved_test_root()
    directory = _require_site_directory(Path(site_directory), site_id, approved)
    active = _canonical_path(Path(active_path), "active_path")
    if _overlaps(directory, active):
        _conflict("active_path", "detached site copy overlaps the active site path")
    for root in protected_roots:
        protected = _canonical_path(Path(root), "protected_root")
        if _overlaps(directory, protected):
            _conflict("protected_path", "detached site copy overlaps a protected root")
    _require_layout(directory)

    # IntegerSite._open is the foundation's existing mode=ro site identity and
    # schema verifier.  Keep all SQLite contract knowledge in that foundation.
    site = foundation.IntegerSite(directory.parent, site_id)
    if site.directory != directory:
        _conflict("unsafe_path", "site_directory is not the foundation-resolved site path")
    for domain in _FOUNDATION_DOMAINS:
        try:
            with closing(site._open(domain, writable=False)):
                pass
        except (OSError, ValueError, sqlite3.Error) as exc:
            _conflict("foundation_mismatch", f"{domain} failed the V2 site identity/schema check: {exc}")

    rejection_codes = _check_witness(source_closure, site_directory=directory, active_path=active)
    return IntegerSiteCopyPreflight(
        site_directory=directory,
        site_id=site_id,
        domains=_FOUNDATION_DOMAINS,
        layers=_FOUNDATION_LAYERS,
        structure_eligible=True,
        formal_eligible=not rejection_codes,
        formal_rejection_codes=rejection_codes,
        source_closure=source_closure,
    )


__all__ = [
    "CLOSED_DELETE",
    "CONSISTENT_EXPORT",
    "IntegerSiteCopyPreflight",
    "SiteCopyConflict",
    "SourceClosureWitness",
    "preflight_integer_site_copy",
]
