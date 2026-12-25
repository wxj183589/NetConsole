"""Prepare offline V1 WMESH evidence for a separately approved V2 ingest.

A candidate carries the original datagram, receive metadata and its V1
provenance. It does not carry a V2 task, receipt or inferred AP identity.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import ipaddress
import json
import os
import re
import sqlite3
import stat
import zlib
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Literal

from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.services.local_network_services.syslog_facts_parser import _payload_fields
from netconsole.services.local_network_services.v2_syslog_radio_event import (
    SyslogRadioEvent,
    classify_verified_syslog_radio_event,
)
from netconsole.storage.quiescent_sqlite import read_quiescent_sqlite

_EVENT_TYPES = frozenset({"MESH_LINKUP", "MESH_LINKDOWN", "MESH_ACTIVELINK_SWITCH"})
_TIME = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)", re.ASCII)
_DIGEST = re.compile(r"[a-f0-9]{64}")
_WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])", re.IGNORECASE)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_EVENTS = 10_000
_MAX_FILE = 40 * 1024 * 1024  # Existing V1 recovered segment ceiling.
_MAX_LINE = 1024 * 1024
_MAX_BATCH_PAYLOAD = 32 * 1024 * 1024
_MAX_BATCH_RAW = 256 * 1024 * 1024
_MAX_GZIP_OVERHEAD = 64 * 1024
_MAX_ROW_METADATA = 2048
_DEVELOPMENT_ROOT = Path("D:/NetConsoleData-dev")
_INDEX_TAIL = ("files", "rail_transit", "ground_unattended", "index.sqlite")


def require_legacy_wmesh_site_id(value: object) -> str:
    """Preserve the exact V1 ID, including Chinese letters, as one safe directory component."""
    if (type(value) is not str or not 1 <= len(value) <= 100
            or any(not (character.isalnum() or character in "-_") for character in value)
            or _WINDOWS_DEVICE.fullmatch(value)):
        raise ValueError("one explicit V1 site ID required")
    return value


@dataclass(frozen=True, slots=True)
class LegacyWmeshCandidate:
    legacy_site_id: str
    legacy_event_id: int
    legacy_run_id: str
    legacy_device_uuid: str
    legacy_device_id: int | None
    legacy_mr_position: str | None
    legacy_identity_status: str | None
    raw_file_id: str
    raw_relative_path: str
    raw_line_number: int
    raw_file_sha256: str
    raw_line_sha256: str
    payload: bytes
    payload_sha256: str
    received_ns: int
    original_receive_time: str
    source_ip: str
    source_port: int
    transport: Literal["UDP", "TCP"]
    radio_event: SyslogRadioEvent


@dataclass(frozen=True, slots=True)
class LegacyWmeshExcluded:
    legacy_event_id: int
    reported_event_type: str
    reason: str


@dataclass(frozen=True, slots=True)
class LegacyWmeshConversion:
    candidates: tuple[LegacyWmeshCandidate, ...]
    excluded: tuple[LegacyWmeshExcluded, ...]


class _EvidenceUnavailable(ValueError):
    """A supported scan can continue with other rows or files."""


def _receive_ns(value: object) -> int:
    match = _TIME.fullmatch(value) if isinstance(value, str) else None
    if match is None or match[3] == "-00:00":
        raise ValueError("an explicit receive-time offset is required")
    offset = match[3]
    if offset != "Z" and (int(offset[1:3]) > 23 or int(offset[4:]) > 59):
        raise ValueError("invalid receive-time offset")
    delta = datetime.fromisoformat(match[1] + offset) - _EPOCH
    ns = (delta.days * 86400 + delta.seconds) * 10**9 + int((match[2] or "").ljust(9, "0"))
    if not 0 <= ns <= (1 << 63) - 1:
        raise ValueError("receive time outside V2 integer range")
    return ns


def _archive_path(root: Path, row: sqlite3.Row) -> tuple[Path, bool]:
    if row["raw_status"] not in {"CLOSED", "RECOVERED", "RAW_PURGED"}:
        raise _EvidenceUnavailable("RAW_NOT_SEALED")
    if row["archive_status"] != "PENDING":
        raise _EvidenceUnavailable("UNSUPPORTED_ARCHIVE_CONTAINER")
    name = row["relative_path"]
    relative = PurePosixPath(name) if isinstance(name, str) else None
    if (relative is None or relative.is_absolute() or len(relative.parts) < 2 or relative.parts[0] != "active"
            or relative.as_posix() != name or relative.suffix != ".ndjson" or "\\" in name or ":" in name
            or any(part == ".." or part.endswith((".", " ")) or _WINDOWS_DEVICE.fullmatch(part.split(".", 1)[0].rstrip())
                   or any(ord(c) < 32 or c in '<>"|?*' for c in part) for part in relative.parts)
            or row["raw_file_id"] != "raw_" + sha256(name.encode("utf-8")).hexdigest()[:32]):
        raise _EvidenceUnavailable("UNSAFE_RAW_LOCATOR")
    compressed = row["raw_status"] == "RAW_PURGED"
    if compressed and row["gzip_path"] != name + ".gz":
        raise _EvidenceUnavailable("UNSUPPORTED_ARCHIVE_CONTAINER")
    return root / (name + ".gz" if compressed else name), compressed


def _read_regular_file(path: Path, maximum: int) -> bytes:
    if os.name == "nt":
        from netconsole.storage.v2_windows_capture_probe import _Win32

        api = _Win32()
        with ExitStack() as held:
            for parent in reversed(path.parents):
                api.open_checked(parent, held, directory=True)
            handle, _identity = api.open_checked(path, held, directory=False, snapshot_reader=True)
            return api.read_snapshot(handle, api.snapshot_length(handle, maximum))

    for parent in reversed(path.parents):
        if not stat.S_ISDIR(parent.lstat().st_mode):
            raise ValueError("unsafe Raw ancestor")
    named = path.lstat()
    if not stat.S_ISREG(named.st_mode) or named.st_nlink != 1 or named.st_size > maximum:
        raise ValueError("unsafe or excessive Raw file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if os.fstat(stream.fileno()) != named:
            raise ValueError("Raw identity changed before reading")
        data = stream.read(named.st_size + 1)
        after = os.fstat(stream.fileno())
        if ((after.st_dev, after.st_ino, after.st_nlink, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                != (named.st_dev, named.st_ino, named.st_nlink, named.st_size, named.st_mtime_ns, named.st_ctime_ns)
                or not os.path.samestat(after, path.lstat()) or len(data) != named.st_size):
            raise ValueError("Raw identity changed while reading")
    return data


def _verified_lines(root: Path, row: sqlite3.Row, numbers: set[int]) -> dict[int, bytes]:
    path, compressed = _archive_path(root, row)
    target_size, target_count, target_hash = row["size_bytes"], row["record_count"], row["sha256"]
    if (type(target_size) is not int or not 0 < target_size <= _MAX_FILE
            or type(target_count) is not int or not 0 < target_count <= target_size
            or not isinstance(target_hash, str) or _DIGEST.fullmatch(target_hash) is None):
        raise _EvidenceUnavailable("RAW_SEAL_UNAVAILABLE")
    try:
        original = _read_regular_file(path, target_size + (_MAX_GZIP_OVERHEAD if compressed else 0))
    except FileNotFoundError as exc:
        raise _EvidenceUnavailable("RAW_FILE_MISSING") from exc
    except (OSError, ValueError) as exc:
        raise _EvidenceUnavailable("RAW_FILE_UNREADABLE_OR_UNSAFE") from exc

    found = {}
    size = number = 0
    digest = sha256()
    try:
        source = BytesIO(original)
        with (gzip.GzipFile(fileobj=source) if compressed else source) as stream:
            while line := stream.readline(min(_MAX_LINE, target_size - size) + 1):
                size += len(line)
                number += 1
                if size > target_size or len(line) > _MAX_LINE or number > target_count:
                    raise ValueError("Raw exceeds registered size or record count")
                digest.update(line)
                if number in numbers:
                    found[number] = line
    except (OSError, EOFError, ValueError, zlib.error) as exc:
        raise _EvidenceUnavailable("RAW_SEAL_MISMATCH") from exc
    if (size, number, digest.hexdigest()) != (target_size, target_count, target_hash):
        raise _EvidenceUnavailable("RAW_SEAL_MISMATCH")
    return found


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("ambiguous original record")
    return result


def _candidate(row: sqlite3.Row, line: bytes) -> LegacyWmeshCandidate:
    try:
        raw = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_object)
        if not isinstance(raw, dict):
            raise ValueError("invalid record")
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise _EvidenceUnavailable("RAW_RECORD_INVALID") from exc
    if (not row["device_uuid"] or not row["run_id"] or not row["source_ip"]
            or any(raw.get(key) != row[key] for key in ("site_id", "device_uuid", "source_ip"))
            or (raw.get("run_id") is not None and raw["run_id"] != row["run_id"])
            or any(raw.get(key) != row[key] for key in ("device_id", "mr_role", "train_id") if row[key] not in (None, ""))):
        raise _EvidenceUnavailable("RAW_EVENT_SCOPE_MISMATCH")
    try:
        timestamp = _receive_ns(row["receive_time"])
        if timestamp != _receive_ns(raw.get("receive_time")):
            raise ValueError("receive timestamps differ")
    except (ValueError, OverflowError) as exc:
        raise _EvidenceUnavailable("RECEIVE_TIME_UNVERIFIED") from exc
    try:
        ipaddress.ip_address(row["source_ip"])
        port = raw["source_port"]
        if type(port) is not int or not 1 <= port <= 65_535:
            raise ValueError("invalid source port")
        transport = raw["transport"]
        if transport not in ("UDP", "TCP"):
            raise ValueError("invalid transport")
    except (KeyError, ValueError, TypeError) as exc:
        raise _EvidenceUnavailable("TRANSPORT_METADATA_UNVERIFIED") from exc
    encoded = raw.get("raw_bytes_base64")
    if not isinstance(encoded, str) or not encoded:
        raise _EvidenceUnavailable("ORIGINAL_PAYLOAD_UNAVAILABLE")
    try:
        payload = base64.b64decode(encoded, validate=True)
        if base64.b64encode(payload).decode("ascii") != encoded:
            raise ValueError("noncanonical original payload")
        _payload_fields(payload)  # Same strict parser gate as V2 Syslog Facts.
    except (UnicodeError, binascii.Error, ValueError) as exc:
        raise _EvidenceUnavailable("PAYLOAD_NOT_SUPPORTED_BY_V2") from exc
    event = classify_verified_syslog_radio_event(payload, parsed=True)
    if event.family != "WMESH" or event.event_type != row["event_type"]:
        raise _EvidenceUnavailable("PAYLOAD_EVENT_TYPE_MISMATCH")
    device_id, position, identity_status = row["device_id"], row["mr_role"], raw.get("identity_status")
    return LegacyWmeshCandidate(
        legacy_site_id=row["site_id"], legacy_event_id=row["id"], legacy_run_id=row["run_id"],
        legacy_device_uuid=row["device_uuid"],
        legacy_device_id=device_id if type(device_id) is int and device_id > 0 and type(raw.get("device_id")) is int else None,
        legacy_mr_position=position if position in ("CT", "CW") else None,
        legacy_identity_status=identity_status if identity_status in (
            "VERIFIED", "UNCONFIRMED_SOURCE_IP", "UNCONFIRMED_HOSTNAME", "UNIDENTIFIED", "IDENTITY_CONFLICT",
        ) else None,
        raw_file_id=row["raw_file_id"], raw_relative_path=row["relative_path"],
        raw_line_number=row["raw_line_number"], raw_file_sha256=row["sha256"], raw_line_sha256=sha256(line).hexdigest(),
        payload=payload, payload_sha256=sha256(payload).hexdigest(), received_ns=timestamp,
        original_receive_time=raw["receive_time"], source_ip=row["source_ip"], source_port=port,
        transport=transport, radio_event=event,
    )


_TIME_INDEX = "idx_ground_history_wmesh_events_time_desc"
_LOCATOR_INDEX = "idx_ground_wmesh_raw_line"


def _require_index_search(conn, sql, args, index, range_terms):
    details = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, args)]
    if (any("AUTOMATIC" in detail or "TEMP B-TREE" in detail for detail in details)
            or not any("SEARCH " in detail and index in detail and range_terms in detail for detail in details)):
        raise ValueError("indexed WMESH preview range unavailable")


def _window_clauses(conn, site_id, window):
    # SQLite's Julian-day expression rounds the fractional timestamp. Enlarge
    # the seek by one second per endpoint, then use exact integer nanoseconds
    # on the bounded candidates before opening any Raw object.
    start, end = window
    missing = f"""SELECT 1 FROM ground_unattended_wmesh_events INDEXED BY {_TIME_INDEX}
                  WHERE site_id=? AND julianday(receive_time) IS NULL LIMIT 1"""
    duplicate = f"""SELECT id FROM ground_unattended_wmesh_events INDEXED BY {_LOCATOR_INDEX}
                    WHERE site_id=? AND raw_file_id=? AND raw_line_number=? LIMIT 2"""
    try:
        _require_index_search(conn, missing, (site_id,), _TIME_INDEX, "<expr>=?")
        _require_index_search(conn, duplicate, (site_id, "", 1), _LOCATOR_INDEX, "raw_line_number=?")
    except sqlite3.OperationalError as exc:
        raise ValueError("required WMESH preview indexes unavailable") from exc
    if conn.execute(missing, (site_id,)).fetchone():
        raise ValueError("unindexed WMESH receive time prevents a complete window preview")
    index = f"INDEXED BY {_TIME_INDEX}"
    where = "WHERE e.site_id=? AND julianday(e.receive_time)>=? AND julianday(e.receive_time)<=?"
    julian = 2440587.5
    day_ns = 86_400_000_000_000
    return index, where, (site_id, julian + (start - 10**9) / day_ns,
                          julian + (end + 10**9) / day_ns), duplicate


def _read_candidates(conn: sqlite3.Connection, root: Path, site_id: str,
                     window: tuple[int, int] | None = None) -> LegacyWmeshConversion:
    conn.row_factory = sqlite3.Row
    raw_columns = {row[1] for row in conn.execute("PRAGMA table_info('ground_unattended_raw_files')")}
    if "gzip_path" in raw_columns:
        gzip_projection = "r.gzip_path"
    elif "compressed_path" in raw_columns:
        # V1 compressed_path names the run archive, never the per-file gzip evidence.
        gzip_projection = "NULL AS gzip_path"
    else:
        raise ValueError("unrecognized legacy WMESH Raw index schema")
    index, where, bounds, duplicate = _window_clauses(conn, site_id, window) if window is not None else ("", "", (), "")
    order = "julianday(e.receive_time) DESC, CAST(e.id AS TEXT) ASC" if window is not None else "e.id"
    sql = f"""
        SELECT e.id, e.site_id, e.run_id, e.device_uuid, e.device_id, e.train_id, e.mr_role,
               e.event_type, e.receive_time, e.source_ip, e.raw_file_id, e.raw_line_number,
               r.file_id AS registered_id, r.site_id AS raw_site, r.run_id AS raw_run,
               r.device_uuid AS raw_device, r.data_type, r.status AS raw_status, r.archive_status,
               r.relative_path, {gzip_projection}, r.record_count, r.size_bytes, r.sha256
          FROM ground_unattended_wmesh_events AS e {index}
          LEFT JOIN ground_unattended_raw_files AS r ON r.file_id = e.raw_file_id
          {where}
         ORDER BY {order} LIMIT ?
        """
    args = (*bounds, _MAX_EVENTS + 1)
    if window is not None:
        _require_index_search(conn, sql, args, _TIME_INDEX, "<expr>>? AND <expr><?")
        _require_index_search(conn, sql, args, "SEARCH r ", "file_id=?")
    rows = []
    for count, row in enumerate(conn.execute(sql, args), 1):
        if count > _MAX_EVENTS:
            raise ValueError("legacy WMESH source exceeds the bounded conversion size")
        if sum(len(value) for value in row if isinstance(value, (str, bytes))) > _MAX_ROW_METADATA:
            raise ValueError("legacy WMESH index row exceeds the metadata budget")
        if window is not None:
            timestamp = _receive_ns(row["receive_time"])
            if not window[0] <= timestamp < window[1]:
                continue
        rows.append(row)
    excluded = []
    candidates = []
    groups = defaultdict(list)
    locators = Counter((r["raw_file_id"], r["raw_line_number"]) for r in rows)

    def exclude(row: sqlite3.Row, reason: str) -> None:
        excluded.append(LegacyWmeshExcluded(row["id"], row["event_type"], reason))

    for row in rows:
        locator = row["raw_file_id"], row["raw_line_number"]
        if row["site_id"] != site_id:
            exclude(row, "SOURCE_SITE_MISMATCH")
        elif row["event_type"] not in _EVENT_TYPES:
            exclude(row, "NOT_A_WMESH_CONNECTION_REPORT")
        elif not row["registered_id"] or type(locator[1]) is not int or locator[1] <= 0:
            exclude(row, "RAW_REFERENCE_UNAVAILABLE")
        elif (locators[locator] != 1 or (window is not None and
                len(conn.execute(duplicate, (site_id, *locator)).fetchall()) != 1)):
            exclude(row, "DUPLICATE_RAW_REFERENCE")
        elif (row["data_type"] != "syslog" or row["raw_site"] != site_id or row["raw_run"] != row["run_id"]
              or row["raw_device"] not in (None, "", row["device_uuid"])):
            exclude(row, "RAW_EVENT_SCOPE_MISMATCH")
        else:
            groups[locator[0]].append(row)
    raw_bytes = payload_bytes = 0
    for group in groups.values():
        declared = group[0]["size_bytes"]
        if type(declared) is int and 0 < declared <= _MAX_FILE:
            raw_bytes += declared + (_MAX_GZIP_OVERHEAD if group[0]["raw_status"] == "RAW_PURGED" else 0)
            if raw_bytes > _MAX_BATCH_RAW:
                raise ValueError("legacy WMESH source exceeds the total Raw scan budget")
        try:
            lines = _verified_lines(root, group[0], {row["raw_line_number"] for row in group})
        except _EvidenceUnavailable as exc:
            for row in group:
                exclude(row, str(exc))
            continue
        for row in group:
            if (line := lines.get(row["raw_line_number"])) is None:
                exclude(row, "RAW_LINE_NOT_FOUND")
                continue
            try:
                item = _candidate(row, line)
            except _EvidenceUnavailable as exc:
                exclude(row, str(exc))
            else:
                payload_bytes += len(item.payload)
                if payload_bytes > _MAX_BATCH_PAYLOAD:
                    raise ValueError("legacy WMESH source exceeds the retained payload budget")
                candidates.append(item)
        del lines
    return LegacyWmeshConversion(
        tuple(sorted(candidates, key=lambda item: (item.received_ns, item.legacy_event_id))),
        tuple(sorted(excluded, key=lambda item: item.legacy_event_id)),
    )


def preflight_legacy_wmesh_source(index: Path, *, site_id: str,
                                 received_window: tuple[str, str] | None = None) -> tuple[Path, tuple[int, int] | None]:
    """Validate the requested scope and return its site root without opening evidence."""
    window = None
    if received_window is not None:
        if not isinstance(received_window, tuple) or len(received_window) != 2:
            raise ValueError("a half-open original receive-time window is required")
        start, end = map(_receive_ns, received_window)
        if not 0 <= start < end or end - start > 31 * 86_400_000_000_000:
            raise ValueError("original receive-time window must be nonempty and at most 31 days")
        window = start, end
    site_id = require_legacy_wmesh_site_id(site_id)
    if not isinstance(index, Path) or not index.is_absolute() or ".." in index.parts:
        raise ValueError("an explicit absolute V1 Ground index path is required")
    expected = ("sites", site_id, *_INDEX_TAIL)
    if not _DEVELOPMENT_ROOT.is_absolute() or index.parts != (*_DEVELOPMENT_ROOT.parts, *expected):
        test_runs = repository_workspace_root(Path(__file__).parents[4]) / "test-data" / "NetConsole" / "_runs"
        if (not index.is_relative_to(test_runs) or len(index.relative_to(test_runs).parts) < 2 + len(expected)
                or index.parts[-len(expected):] != expected):
            raise ValueError("source must be the selected V1 development site or an isolated Workspace fixture")
    return index.parents[len(_INDEX_TAIL) - 1], window


def prepare_legacy_wmesh_conversion(index: Path, *, site_id: str,
                                    received_window: tuple[str, str] | None = None) -> LegacyWmeshConversion:
    """Read one selected stopped V1 development site or an isolated fixture.

    Candidates must be mapped to an approved V2 site/device/address and committed
    through a migration-aware receipt path before any formal V2 event readback.
    Partial or malformed report details remain original Raw evidence only.
    """
    _, window = preflight_legacy_wmesh_source(index, site_id=site_id, received_window=received_window)
    return read_quiescent_sqlite(index, lambda conn: _read_candidates(conn, index.parent, site_id, window))
