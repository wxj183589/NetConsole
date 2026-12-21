"""Strict, read-only preflight for one isolated TEST SQLite restore candidate.

Scope is deliberately narrow: one existing SQLite source, one existing candidate,
one table with a positive INTEGER primary key and INTEGER ``site_id`` column, and
caller-supplied high-water witnesses.  This module never copies, restores,
persists recovery state, reads an application watermark, or opens a business
data root.  The returned proof is valid only while the source and candidate stay
unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import stat
from typing import Iterable, NoReturn

from netconsole.core.runtime_environment import runtime_mode, test_data_root_base
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import run_path, safe_path
from netconsole.core.v2_integer_identity import SQLITE_MAX_ID, require_id


class RestoreConflict(ValueError):
    """A restore precondition is not independently proven."""

    def __init__(self, code: str, detail: str) -> None:
        if type(code) is not str or not code or type(detail) is not str or not detail:
            raise ValueError("restore conflict needs a code and detail")
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True, slots=True)
class RestorePreflight:
    """Read-only evidence for a candidate restore, not a restore operation."""

    source: Path
    target: Path
    site_id: int
    table: str
    key_column: str
    source_max_id: int
    target_max_id: int
    source_highwater: int
    target_highwater: int
    source_sha256: str
    target_sha256: str


@dataclass(frozen=True, slots=True)
class _TableProbe:
    max_id: int
    schema: tuple[tuple[str, str, int, int], ...]


_SQLITE_HEADER = b"SQLite format 3\x00"
_JOURNAL_SUFFIXES = ("-wal", "-shm", "-journal")


def _conflict(code: str, detail: str) -> NoReturn:
    raise RestoreConflict(code, detail)


def _require_highwater(value: object, label: str) -> int:
    if type(value) is not int or not 0 <= value <= SQLITE_MAX_ID:
        _conflict("invalid_highwater", f"{label} must be a nonnegative SQLite integer")
    return value


def _identifier(value: object, label: str) -> str:
    if type(value) is not str or not value or not value.isidentifier():
        _conflict("invalid_identifier", f"{label} must be a simple SQLite identifier")
    return value


def _quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _same_or_nested(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _path_for_compare(path: Path) -> Path:
    try:
        return safe_path(Path(path))
    except (OSError, ValueError):
        _conflict("unsafe_path", "active or protected path is not safely addressable")


def _test_path(path: Path, label: str, approved: Path) -> Path:
    try:
        if not path.is_absolute():
            _conflict("unsafe_path", f"{label} requires a canonical absolute path")
        candidate = safe_path(path)
        if candidate != path:
            _conflict("unsafe_path", f"{label} is not the canonical path")
    except RestoreConflict:
        raise
    except (OSError, ValueError):
        _conflict("unsafe_path", f"{label} is not a safe ordinary path")
    if (
        runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
        or os.environ.get("NETCONSOLE_DEV_REAL_DATA") == "1"
    ):
        _conflict("test_only", "restore preflight requires an isolated TEST runtime")
    try:
        relative = candidate.relative_to(approved)
    except ValueError:
        _conflict("outside_test_storage", f"{label} is outside the authorized TEST run root")
    if len(relative.parts) < 2:
        _conflict("outside_test_run", f"{label} is not inside one authorized TEST run")
    try:
        info = candidate.lstat()
    except OSError:
        _conflict("missing_path", f"{label} is not readable")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        _conflict("unsafe_file", f"{label} must be an individually owned regular file")
    return candidate


def _file_digest(path: Path, label: str) -> str:
    try:
        before = path.stat()
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(before, opened) or opened.st_nlink != 1:
                _conflict("source_changed", f"{label} changed while being opened")
            header = stream.read(len(_SQLITE_HEADER))
            stream.seek(0)
            digest = sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
            after = os.fstat(stream.fileno())
        if (
            not os.path.samestat(before, after)
            or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
        ):
            _conflict("source_changed", f"{label} changed while being read")
    except RestoreConflict:
        raise
    except OSError:
        _conflict("unreadable_source", f"{label} could not be read")
    if header != _SQLITE_HEADER:
        _conflict("not_sqlite", f"{label} is not an SQLite database")
    return digest.hexdigest()


def _reject_journal_sidecars(path: Path, label: str) -> None:
    for suffix in _JOURNAL_SUFFIXES:
        if path.with_name(path.name + suffix).exists():
            _conflict("sqlite_sidecar", f"{label} has an active SQLite sidecar")


def _open_read_only(path: Path, label: str) -> sqlite3.Connection:
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0.5)
    except sqlite3.Error:
        _conflict("sqlite_open", f"{label} cannot be opened read-only")

    try:
        connection.execute("PRAGMA query_only=ON")
        if connection.execute("PRAGMA query_only").fetchone() != (1,):
            _conflict("not_read_only", f"{label} did not enter SQLite query-only mode")
        if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            _conflict("quick_check", f"{label} failed SQLite quick_check")
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            _conflict("integrity_check", f"{label} failed SQLite integrity_check")
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            _conflict("foreign_key_check", f"{label} has a foreign-key violation")
        return connection
    except RestoreConflict:
        connection.close()
        raise
    except sqlite3.Error:
        connection.close()
        _conflict("sqlite_probe", f"{label} could not be independently checked")


def _probe_table(
    connection: sqlite3.Connection,
    *,
    label: str,
    table: str,
    key_column: str,
    site_id: int,
) -> _TableProbe:
    table_q = _quote_identifier(table)
    key_q = _quote_identifier(key_column)
    site_q = _quote_identifier("site_id")
    try:
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone() != (1,):
            _conflict("table_missing", f"{label} does not contain the requested table")
        columns = connection.execute(f"PRAGMA table_info({table_q})").fetchall()
    except RestoreConflict:
        raise
    except sqlite3.Error:
        _conflict("table_probe", f"{label} table metadata is unreadable")
    by_name = {row[1]: row for row in columns}
    key = by_name.get(key_column)
    site = by_name.get("site_id")
    if key is None or str(key[2]).upper() != "INTEGER" or key[5] != 1:
        _conflict("integer_key", f"{label} needs an INTEGER primary key")
    if site is None or str(site[2]).upper() != "INTEGER" or site[3] != 1:
        _conflict("site_identity", f"{label} needs a NOT NULL INTEGER site_id")
    schema = tuple((row[1], str(row[2]).upper(), int(row[3]), int(row[5])) for row in columns)
    try:
        invalid = connection.execute(
            f"SELECT 1 FROM {table_q} WHERE "
            f"typeof({key_q}) <> 'integer' OR {key_q} IS NULL OR {key_q} <= 0 OR "
            f"typeof({site_q}) <> 'integer' OR {site_q} IS NULL OR {site_q} <> ? LIMIT 1",
            (site_id,),
        ).fetchone()
        if invalid is not None:
            _conflict("identity_conflict", f"{label} contains a wrong site or non-integer key")
        count, maximum = connection.execute(
            f"SELECT COUNT(*), COALESCE(MAX({key_q}), 0) FROM {table_q}"
        ).fetchone()
    except RestoreConflict:
        raise
    except sqlite3.Error:
        _conflict("table_probe", f"{label} table rows are unreadable")
    if count <= 0:
        _conflict("empty_table", f"{label} has no rows to prove site identity")
    if type(maximum) is not int or not 0 < maximum <= SQLITE_MAX_ID:
        _conflict("integer_key", f"{label} has an invalid integer high-water value")
    return _TableProbe(maximum, schema)


def _probe_database(
    path: Path,
    *,
    label: str,
    table: str,
    key_column: str,
    site_id: int,
) -> tuple[_TableProbe, str]:
    _reject_journal_sidecars(path, label)
    before_digest = _file_digest(path, label)
    connection = _open_read_only(path, label)
    try:
        probe = _probe_table(
            connection, label=label, table=table, key_column=key_column, site_id=site_id,
        )
    finally:
        connection.close()
    _reject_journal_sidecars(path, label)
    after_digest = _file_digest(path, label)
    if before_digest != after_digest:
        _conflict("source_changed", f"{label} changed during the read-only probe")
    return probe, after_digest


def preflight_restore(
    source: Path,
    target: Path,
    *,
    site_id: int,
    table: str,
    source_highwater: int,
    target_highwater: int,
    active_path: Path,
    protected_roots: Iterable[Path] = (),
    key_column: str = "id",
) -> RestorePreflight:
    """Prove a TEST-only restore candidate without changing either database.

    ``source_highwater`` and ``target_highwater`` are external, non-persistent
    witnesses.  The target witness must cover the source witness and both
    databases must independently contain the requested site/table contract.
    """

    try:
        site_id = require_id(site_id)
    except ValueError:
        _conflict("invalid_site_id", "site_id must be a positive SQLite integer")
    source_highwater = _require_highwater(source_highwater, "source_highwater")
    target_highwater = _require_highwater(target_highwater, "target_highwater")
    if target_highwater < source_highwater:
        _conflict("highwater_conflict", "target high-water is below the source high-water")
    table = _identifier(table, "table")
    key_column = _identifier(key_column, "key_column")
    if key_column == "site_id":
        _conflict("invalid_identifier", "key_column cannot be site_id")
    try:
        approved = safe_path(test_data_root_base() / "_runs")
    except (OSError, ValueError):
        _conflict("test_storage", "authorized TEST storage is not safely addressable")
    source = _test_path(Path(source), "source", approved)
    target = _test_path(Path(target), "target", approved)
    if source == target:
        _conflict("same_path", "source and target must be different files")
    try:
        source_run = source.relative_to(approved).parts[:2]
        target_run = target.relative_to(approved).parts[:2]
    except ValueError:
        _conflict("outside_test_run", "source and target must share one TEST run")
    if source_run != target_run:
        _conflict("cross_run", "source and target must share one authorized TEST run")
    active = _path_for_compare(Path(active_path))
    if _same_or_nested(source, active) or _same_or_nested(target, active):
        _conflict("active_path", "source or target overlaps the currently active path")
    for root in protected_roots:
        protected = _path_for_compare(Path(root))
        if _same_or_nested(source, protected) or _same_or_nested(target, protected):
            _conflict("protected_path", "source or target overlaps a protected business root")
    try:
        container = run_path(approved.parent, "_runs", *source_run) / "v2-integer-restore"
    except (OSError, ValueError):
        _conflict("outside_test_run", "invalid isolated restore task or run identifier")
    if source != container / "source.sqlite" or target != container / "target.sqlite":
        _conflict("wrong_restore_leaf", "restore consumes the exact detached source.sqlite and target.sqlite pair")
    try:
        if source.samefile(target):
            _conflict("same_file", "source and target refer to the same filesystem object")
    except RestoreConflict:
        raise
    except OSError:
        _conflict("missing_path", "source and target must already exist as candidate files")
    source_probe, source_digest = _probe_database(
        source, label="source", table=table, key_column=key_column, site_id=site_id,
    )
    target_probe, target_digest = _probe_database(
        target, label="target", table=table, key_column=key_column, site_id=site_id,
    )
    if source_probe.schema != target_probe.schema:
        _conflict("schema_conflict", "source and target table schemas do not match")
    if source_probe.max_id > source_highwater:
        _conflict("highwater_conflict", "source rows exceed the source high-water witness")
    if target_probe.max_id > target_highwater:
        _conflict("highwater_conflict", "target rows exceed the target high-water witness")
    return RestorePreflight(
        source=source,
        target=target,
        site_id=site_id,
        table=table,
        key_column=key_column,
        source_max_id=source_probe.max_id,
        target_max_id=target_probe.max_id,
        source_highwater=source_highwater,
        target_highwater=target_highwater,
        source_sha256=source_digest,
        target_sha256=target_digest,
    )
