"""Read one V1 MR Raw catalog and its exact archived files without writing."""

from __future__ import annotations

import gzip
import io
import os
import re
import sqlite3
import stat
import zlib
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import date, datetime
from hashlib import file_digest
from pathlib import Path
from typing import BinaryIO

from netconsole.parsers.mesh_log_parser import MeshLogSizeLimitError, inspect_mesh_log_stream
from netconsole.storage.quiescent_sqlite import read_quiescent_sqlite
from scripts.storage.convert_v1_device_static import DEV_SITES, metadata_site_id, output_base

_CATALOG = ("files", "rail_transit", "mr_raw_mesh", "catalog.sqlite")
_MAX_ROWS = 50_000
_MAX_BYTES = 100 * 1024 * 1024
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])(?:\.|$)", re.IGNORECASE)
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class MrRawAuditRow:
    session_id: str
    mr_id: str
    source_file_id: int
    source_type: str
    legacy_parsed_status: str
    relative_raw_path: str | None = None
    raw_status: str = "NOT_CHECKED"
    raw_sha256: str | None = None
    content_sha256: str | None = None
    first_log_timestamp: datetime | None = None
    last_log_timestamp: datetime | None = None
    findings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MrRawSiteAudit:
    source_site: str
    catalog_status: str
    rows: tuple[MrRawAuditRow, ...]

    def counts(self) -> dict[str, int]:
        return {
            "INDEX_ROWS": len(self.rows),
            **dict(sorted(Counter(row.raw_status for row in self.rows).items())),
            **dict(sorted(Counter(finding for row in self.rows for finding in row.findings).items())),
        }


def _component(value: object) -> bool:
    return (isinstance(value, str) and bool(value) and value == value.strip()
            and not value.endswith(".") and not _RESERVED.match(value)
            and not any(char in '<>:"/\\|?*' or ord(char) < 32 for char in value))


def _safe_stat(path: Path) -> os.stat_result:
    """Reject links before examining their descendants."""
    for parent in (*reversed(path.parents), path):
        info = parent.lstat()
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
                or parent != path and not stat.S_ISDIR(info.st_mode)):
            raise ValueError("unsafe source path or ancestor")
    return info


def _check_catalog_path(catalog: Path, source_site: str) -> Path:
    if (not _component(source_site) or not catalog.is_absolute() or catalog.anchor.startswith("\\")
            or any(not _component(part) for part in catalog.parts[1:])
            or catalog.parts[-5:] != (source_site, *_CATALOG)):
        raise ValueError("expected an absolute catalog path for the selected site")
    site = catalog.parents[3]
    if catalog.is_relative_to(DEV_SITES):
        if site.parent != DEV_SITES or site.parent.parts != DEV_SITES.parts:
            raise ValueError("source must be a direct development Authority site")
    else:
        runs = output_base()
        if not site.is_relative_to(runs) or len(site.relative_to(runs).parts) < 3:
            raise ValueError("source must belong to the development Authority or an isolated test run")
    if not stat.S_ISDIR(_safe_stat(site).st_mode) or site.resolve(strict=True).parts != site.parts:
        raise ValueError("expected the exact selected-site directory")
    metadata = site / "site_meta.json"
    try:
        info = _safe_stat(metadata)
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("unsafe selected-site metadata")
        metadata_site = metadata_site_id(metadata)
        if metadata_site != source_site and metadata_site is not None:
            raise ValueError("source metadata site differs from explicit selected site")
    return catalog


def _read_catalog(db):
    sessions = db.execute(
        """SELECT s.session_id, s.mr_id, s.source_file_id, s.source_type, s.parsed_status, p.safe_folder_name
           FROM mesh_session_index s LEFT JOIN mr_profiles p ON p.mr_id = s.mr_id
           ORDER BY s.mr_id, s.source_file_id, s.session_id LIMIT ?""", (_MAX_ROWS + 1,),
    ).fetchall()
    fingerprints = db.execute(
        """SELECT f.mr_id, f.source_file_id, f.stored_filename, f.raw_sha256, f.content_sha256
           FROM mesh_source_fingerprints f
           WHERE EXISTS (SELECT 1 FROM mesh_session_index s WHERE s.mr_id = f.mr_id
                           AND s.source_file_id = f.source_file_id)
           ORDER BY f.mr_id, f.source_file_id, f.content_sha256 LIMIT ?""", (_MAX_ROWS + 1,),
    ).fetchall()
    if len(sessions) > _MAX_ROWS or len(fingerprints) > _MAX_ROWS:
        raise ValueError("catalog index exceeds the audit row budget")
    by_source = {}
    for mr_id, source_file_id, *entry in fingerprints:
        by_source.setdefault((mr_id, source_file_id), []).append(entry)
    return sessions, by_source


class _BoundedLines(io.BufferedIOBase):
    def __init__(self, stream: BinaryIO):
        self.stream = stream
        self.remaining = _MAX_BYTES

    def readline(self, size: int = -1) -> bytes:
        limit = self.remaining + 1
        line = self.stream.readline(limit if size < 0 else min(size, limit))
        self.remaining -= len(line)
        if self.remaining < 0:
            raise MeshLogSizeLimitError("expanded MR Raw exceeds the audit byte budget")
        return line


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink, info.st_ctime_ns)


def _read_raw(path: Path, *, expected_size: int | None = None):
    try:
        before = _safe_stat(path)
    except FileNotFoundError:
        return "RAW_MISSING", None, None
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError("expected a regular Raw file without hard links")
    with ExitStack() as stack:
        if os.name == "nt":
            from netconsole.storage.v2_windows_capture_probe import _Win32

            pins = _Win32()
            for parent in reversed(path.parents):
                pins.open_checked(parent, stack, directory=True)
            pins.open_checked(path, stack, directory=False, snapshot_reader=True)
        if path.resolve(strict=True).parts != path.parts:
            raise ValueError("Raw path spelling differs from the indexed path")
        if expected_size is not None and before.st_size != expected_size:
            return "RAW_SIZE_MISMATCH", None, None
        if before.st_size > _MAX_BYTES:
            return "RAW_LIMIT_EXCEEDED", None, None
        with path.open("rb") as raw:
            opened = _stamp(os.fstat(raw.fileno()))
            # Windows may report a different ctime via lstat and fstat.
            if opened[:-1] != _stamp(before)[:-1]:
                raise ValueError("Raw changed before read")
            digest = file_digest(raw, "sha256").hexdigest()
            raw.seek(0)
            status, metadata = "RAW_READABLE", None
            try:
                stream = stack.enter_context(gzip.GzipFile(fileobj=raw)) if path.suffix.casefold() == ".gz" else raw
                with _BoundedLines(stream) as lines:
                    metadata = inspect_mesh_log_stream(lines, raw_sha256=digest, size_bytes=before.st_size)
            except MeshLogSizeLimitError:
                status = "RAW_LIMIT_EXCEEDED"
            except (gzip.BadGzipFile, EOFError, zlib.error):
                status = "RAW_UNREADABLE"
            if _stamp(os.fstat(raw.fileno())) != opened or _stamp(_safe_stat(path)) != _stamp(before):
                raise ValueError("Raw changed during read")
    return status, digest, metadata


def _compare_digest(kind: str, expected: object, actual: str | None) -> str | None:
    if expected in (None, ""):
        return kind + "_DIGEST_MISSING"
    if not isinstance(expected, str) or not _SHA256.fullmatch(expected.casefold()):
        return kind + "_DIGEST_INVALID"
    if actual is not None and actual != expected.casefold():
        return kind + "_DIGEST_MISMATCH"
    return None


def _dated_archive(profile: Path, row: MrRawAuditRow, filename: str, raw_sha: str, content_sha: str):
    """A date directory is eligible only through a matching V1 source_files row."""
    source = profile / "mesh.sqlite"
    try:
        _safe_stat(source)
        if source.resolve(strict=True).parts != source.parts:
            return None, None, "ARCHIVE_REFERENCE_INVALID"
        evidence = read_quiescent_sqlite(source, lambda db: db.execute(
            """SELECT stored_filename, raw_sha256, content_sha256, file_size, raw_relative_path, log_date
               FROM source_files WHERE id = ? AND mr_id = ? LIMIT 2""", (row.source_file_id, row.mr_id),
        ).fetchall())
    except FileNotFoundError:
        return None, None, "ARCHIVE_REFERENCE_MISSING"
    except (OSError, sqlite3.Error, ValueError):
        return None, None, "ARCHIVE_REFERENCE_UNAVAILABLE"
    if not evidence:
        return None, None, "ARCHIVE_REFERENCE_MISSING"
    if len(evidence) != 1:
        return None, None, "ARCHIVE_REFERENCE_INVALID"
    stored, indexed_raw, indexed_content, size, relative, log_date = evidence[0]
    if (stored != filename or not isinstance(raw_sha, str) or not isinstance(content_sha, str)
            or not _SHA256.fullmatch(raw_sha.casefold()) or not _SHA256.fullmatch(content_sha.casefold())
            or _compare_digest("RAW", indexed_raw, raw_sha.casefold()) is not None
            or _compare_digest("CONTENT", indexed_content, content_sha.casefold()) is not None
            or type(size) is not int or size < 0 or not isinstance(log_date, str)):
        return None, None, "ARCHIVE_REFERENCE_INVALID"
    try:
        day = date.fromisoformat(log_date)
    except ValueError:
        return None, None, "ARCHIVE_REFERENCE_INVALID"
    parts = ("raw", f"{day.year:04d}", f"{day.month:02d}", filename)
    if log_date != day.isoformat() or relative != "/".join(parts):
        return None, None, "ARCHIVE_REFERENCE_INVALID"
    return Path(*parts), size, "ARCHIVE_DATED_PATH"


def _audit_row(root: Path, row: MrRawAuditRow, folder: object, fingerprints: list) -> MrRawAuditRow:
    if folder is None:
        return replace(row, findings=("MR_PROFILE_MISSING",))
    if not _component(folder):
        return replace(row, findings=("MR_FOLDER_INVALID",))
    if len(fingerprints) != 1:
        return replace(row, findings=("FINGERPRINT_AMBIGUOUS" if fingerprints else "FINGERPRINT_MISSING",))
    filename, expected_raw, expected_content = fingerprints[0]
    if not _component(filename):
        return replace(row, findings=("STORED_FILENAME_INVALID",))
    relative = Path(folder, "raw", filename)
    findings = []
    try:
        status, raw_sha, metadata = _read_raw(root / relative)
        if status == "RAW_MISSING":
            dated, size, evidence = _dated_archive(root / folder, row, filename, expected_raw, expected_content)
            findings.append(evidence)
            if dated is not None:
                relative = Path(folder) / dated
                status, raw_sha, metadata = _read_raw(root / relative, expected_size=size)
    except FileNotFoundError:
        status, raw_sha, metadata = "RAW_UNSAFE_OR_CHANGED", None, None
    except ValueError:
        status, raw_sha, metadata = "RAW_UNSAFE_OR_CHANGED", None, None
    except OSError:
        status, raw_sha, metadata = "RAW_UNREADABLE", None, None
    content_sha = metadata.content_sha256 if metadata else None
    first = metadata.first_log_timestamp if metadata else None
    last = metadata.last_log_timestamp if metadata else None
    findings.extend(finding for finding in (
        _compare_digest("RAW", expected_raw, raw_sha),
        _compare_digest("CONTENT", expected_content, content_sha),
    ) if finding is not None)
    if first is None:
        findings.append("RAW_CLOCK_UNKNOWN")
    return replace(row, relative_raw_path=relative.as_posix(), raw_status=status, raw_sha256=raw_sha,
                   content_sha256=content_sha, first_log_timestamp=first, last_log_timestamp=last,
                   findings=tuple(findings))


def reconcile_v1_mr_raw(catalog: Path, *, source_site: str) -> MrRawSiteAudit:
    """Read only the selected V1 site. Stop source writers before inspection.

    Log timestamps are naive wall-clock evidence. No timezone, fallback clock,
    V2 import eligibility, or cross-file snapshot is inferred.
    """
    catalog = _check_catalog_path(Path(catalog), source_site)
    try:
        _safe_stat(catalog)
    except FileNotFoundError:
        return MrRawSiteAudit(source_site, "CATALOG_MISSING", ())
    if catalog.resolve(strict=True).parts != catalog.parts:
        raise ValueError("catalog path spelling differs from the selected path")
    sessions, fingerprints = read_quiescent_sqlite(catalog, _read_catalog)
    rows = tuple(_audit_row(catalog.parent, MrRawAuditRow(*session[:5]), session[5],
                            fingerprints.get((session[1], session[2]), [])) for session in sessions)
    content_counts = Counter(row.content_sha256 for row in rows if row.content_sha256 is not None)
    return MrRawSiteAudit(source_site, "CATALOG_READABLE", tuple(
        replace(row, findings=(*row.findings, "DUPLICATE_CONTENT"))
        if row.content_sha256 and content_counts[row.content_sha256] > 1 else row for row in rows
    ))
