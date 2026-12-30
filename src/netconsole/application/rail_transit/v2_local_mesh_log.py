"""Bounded, disposable inspection of a single explicitly supplied MESH log."""

import json
import re
import zlib
from codecs import getincrementaldecoder
from collections.abc import Callable, Iterator
from datetime import datetime
from hashlib import sha256
from itertools import chain
from pathlib import Path
from shutil import copyfileobj
from tempfile import SpooledTemporaryFile
from typing import BinaryIO
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from netconsole.models.mesh_log_models import ImportedLogFile, dataclass_to_json_dict
from netconsole.parsers.mesh_log_parser import (
    TIMESTAMP_RE,
    MeshLinkTableLimit,
    parse_log_timestamp_line,
    parse_mesh_link_table,
)
from netconsole.services.rail_transit.mesh_log_analysis import (
    analyze_active_events,
    build_summary,
    merge_and_deduplicate,
)
from netconsole.utils.text_encoding import decode_bytes_with_fallback

MAX_MESH_LOG_BYTES = 100 * 1024 * 1024
MESH_REPORT_MAX_BYTES = 100 * 1024 * 1024
MESH_PREVIEW_BYTES = 64 * 1024
_MAX_ROWS = 100
_MAX_ANALYSIS_ENTRIES = 160_000
_MAX_ANALYSIS_LINE_CHARS = 64 * 1024
_ANALYSIS_READ_BYTES = 64 * 1024
_PLAIN_REPORT_BYTES = 16 * 1024 * 1024
_MAX_REPORT_JSON_BYTES = 512 * 1024 * 1024
_REPORT_SPOOL_MEMORY_BYTES = 1024 * 1024
_TEXT_LINE_END = re.compile(r"\r\n|[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]")
_LINE_END = re.compile(rb"\r\n|[\r\n]")
_ClockKey = tuple[str, datetime | None, str | None]


def _safe_source_name(value: str) -> str:
    name = str(value or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or len(name) > 180 or name in {".", ".."} or any(ord(char) < 32 for char in name):
        raise ValueError("invalid MESH source file name")
    return name


class MeshInspectionLimit(ValueError):
    pass


def _decoded_chunks(file: BinaryIO, encoding: str, check_active: Callable[[], None]) -> Iterator[str]:
    file.seek(0)
    decoder = getincrementaldecoder(encoding)()
    while chunk := file.read(_ANALYSIS_READ_BYTES):
        check_active()
        yield decoder.decode(chunk)
    check_active()
    yield decoder.decode(b"", final=True)


def _analysis_lines(chunks: Iterator[str], check_active: Callable[[], None]) -> Iterator[str]:
    line = ""
    first_non_space = ""
    oversized = False
    previous_cr = False
    for decoded in chunks:
        text = decoded.replace("\ufeff", "")
        if not text:
            continue
        start = int(previous_cr and text.startswith("\n"))
        previous_cr = text.endswith("\r")
        for boundary in chain(_TEXT_LINE_END.finditer(text, start), (None,)):
            end = len(text) if boundary is None else boundary.start()
            segment = text[start:end]
            if not first_non_space:
                first_non_space = segment.lstrip()[:1]
            if not oversized:
                if len(line) + len(segment) > _MAX_ANALYSIS_LINE_CHARS:
                    line = ""
                    oversized = True
                else:
                    line += segment
            if oversized and first_non_space == "[":
                raise MeshInspectionLimit("MESH analysis row exceeds the supported line limit")
            if boundary is None:
                break
            check_active()
            yield line
            line = ""
            first_non_space = ""
            oversized = False
            start = boundary.end()
    if line or oversized:
        check_active()
        yield line


def _analysis_encoding(file: BinaryIO, check_active: Callable[[], None]) -> str:
    # UTF-8 with a BOM is normalized by _analysis_lines. Validate the entire
    # input before parsing so a malformed tail can still trigger codec fallback.
    for encoding in ("utf-8", "gb18030", "cp936"):
        try:
            for _ in _decoded_chunks(file, encoding, check_active):
                pass
            return encoding
        except UnicodeDecodeError:
            continue
    raise ValueError("MESH log text encoding is unsupported")


def _analysis_report_chunks(header: dict, sections: dict, check_active: Callable[[], None]) -> Iterator[bytes]:
    def encode(value) -> bytes:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    yield encode(header)[:-1]
    for key, rows in sections.items():
        yield b"," + encode(key) + b":["
        for index, row in enumerate(rows):
            check_active()
            yield (b"," if index else b"") + encode(dataclass_to_json_dict(row))
        yield b"]"
    yield b"}"


def _zip_analysis_report(prefix: BinaryIO, chunks: Iterator[bytes], plain_size: int) -> BinaryIO:
    payload = SpooledTemporaryFile(max_size=_REPORT_SPOOL_MEMORY_BYTES)
    try:
        with ZipFile(payload, "w", ZIP_DEFLATED, compresslevel=3) as archive:
            with archive.open("mesh-analysis.json", "w") as member:
                prefix.seek(0)
                copyfileobj(prefix, member, length=MESH_PREVIEW_BYTES)
                for chunk in chunks:
                    plain_size += len(chunk)
                    if plain_size > _MAX_REPORT_JSON_BYTES or payload.tell() > MESH_REPORT_MAX_BYTES:
                        raise MeshInspectionLimit("MESH analysis report exceeds the supported byte limit")
                    member.write(chunk)
        if payload.tell() > MESH_REPORT_MAX_BYTES:
            raise MeshInspectionLimit("MESH analysis report exceeds the supported byte limit")
        return payload
    except BaseException:
        payload.close()
        raise


def _encode_analysis_report(header: dict, sections: dict, check_active: Callable[[], None]) -> tuple[BinaryIO, str]:
    payload = SpooledTemporaryFile(max_size=_REPORT_SPOOL_MEMORY_BYTES)
    try:
        chunks = _analysis_report_chunks(header, sections, check_active)
        for chunk in chunks:
            size = payload.tell()
            if size + len(chunk) > min(_PLAIN_REPORT_BYTES, MESH_REPORT_MAX_BYTES):
                zipped = _zip_analysis_report(payload, chain((chunk,), chunks), size)
                payload.close()
                return zipped, "zip"
            payload.write(chunk)
        return payload, "json"
    except BaseException:
        payload.close()
        raise


def _decode(raw: bytes) -> str:
    return decode_bytes_with_fallback(raw, replace_on_failure=False).text


def _clock_key(line: str) -> _ClockKey | None:
    match = TIMESTAMP_RE.match(line.strip())
    if match is None:
        return None
    return match.group("radio").lstrip("0"), parse_log_timestamp_line(line), match.group("tag")


def _empty_scan() -> dict[str, int]:
    return {"complete_clock_blocks": 0, "invalid_active_snapshots": 0,
            "zero_count_rows": 0, "oversize_clock_blocks": 0}


def _preview_fields(raw: bytes, lines: list[str], *, parsed_line_count: int | None = None,
                    line_offset: int = 0) -> dict:
    scan = _empty_scan()
    clocks = []
    previous = None
    for index, line in enumerate(lines):
        key = _clock_key(line)
        if key is None:
            continue
        if key[1] is not None:
            clocks.append(key[1])
            if key != previous and (parsed_line_count is None or index < parsed_line_count):
                scan["complete_clock_blocks"] += 1
        previous = key
    records, issues = parse_mesh_link_table("".join(lines[:parsed_line_count]), source_label="local-mesh-log")
    events = analyze_active_events(records)
    # The mature parser replaces zero-slot notes in a rejected Active snapshot with one group note.
    scan["invalid_active_snapshots"] = sum(issue.issue_type == "无效主链快照" for issue in issues)
    scan["zero_count_rows"] = sum(issue.issue_type == "无效 LinkCnt 槽位" for issue in issues)
    return {
        "preview": "".join(lines), "preview_bytes": len(raw),
        "preview_first_log_time": clocks[0].isoformat() if clocks else None,
        "preview_last_log_time": clocks[-1].isoformat() if clocks else None,
        "preview_observation_count": len(records), "preview_issue_count": len(issues),
        "preview_events": [
            {"event_type": event.event_type, "radio": event.radio,
             "previous_sample_time": event.previous_sample_time.isoformat() if event.previous_sample_time else None,
             "current_sample_time": event.current_sample_time.isoformat() if event.current_sample_time else None,
             "observed_window_ms": event.observed_window_ms, "from_peer_mac": event.from_peer_mac,
             "to_peer_mac": event.to_peer_mac, "source_line_number": line_offset + event.source_line_number}
            for event in events
        ],
        "scan": scan,
        "observations": [
            {"line": line_offset + row.source_line_number, "radio": row.radio,
             "sample_time": row.sample_time.isoformat(), "reported_link_state": row.link_state_raw,
             "peer_mac": row.peer_mac_raw, "local_rssi": row.metrics.get("local_rssi_db"),
             "peer_rssi": row.metrics.get("peer_rssi_db")}
            for row in records[:_MAX_ROWS]
        ],
    }


class _ObservationSearch:
    """Find one complete clock block, without buffering the preceding log."""

    def __init__(self, minimum_offset: int):
        self._minimum_offset = minimum_offset
        self._line = bytearray()
        self._line_size = 0
        self._line_number = 1
        self._line_offset = 0
        self._pending_cr = False
        self._block: bytearray | None = None
        self._block_key: _ClockKey | None = None
        self._block_line = 0
        self._scan = _empty_scan()
        self.match: dict | None = None

    def _close_block(self, next_offset: int | None) -> None:
        block, self._block = self._block, None
        key, self._block_key = self._block_key, None
        if block is None:
            if key is not None and key[1] is not None:
                self._scan["oversize_clock_blocks"] += 1
            return
        raw = bytes(block)
        fields = _preview_fields(raw, [_decode(line) for line in raw.splitlines(keepends=True)],
                                 line_offset=self._block_line - 1)
        for name, count in fields["scan"].items():
            self._scan[name] += count
        if fields["preview_observation_count"]:
            self.match = {**fields, "scan": self._scan, "preview_search": "FOUND", "next_preview_offset": next_offset}

    def _part(self, part: bytes, *, end_of_line: bool) -> None:
        self._line_size += len(part)
        in_range = self._line_offset >= self._minimum_offset
        if in_range and self._line_size <= MESH_PREVIEW_BYTES:
            self._line.extend(part)
        else:
            self._line.clear()
        if not end_of_line:
            return
        if in_range:
            raw = bytes(self._line)
            first = raw.removeprefix(b"\xef\xbb\xbf").lstrip()[:1]
            key = _clock_key(_decode(raw)) if first == b"[" or (first and first[0] >= 128) else None
            if key is not None and (key[1] is None or key != self._block_key):
                self._close_block(self._line_offset)
                if self.match is not None:
                    return
                self._block = bytearray()
                self._block_key = key
                self._block_line = self._line_number
            if self._block is not None:
                if len(raw) != self._line_size or len(self._block) + len(raw) > MESH_PREVIEW_BYTES:
                    self._block = None
                else:
                    self._block.extend(raw)
        self._line_offset += self._line_size
        self._line_number += 1
        self._line_size = 0
        self._line.clear()

    def feed(self, data: bytes) -> None:
        if not data or self.match is not None:
            return
        if self._pending_cr:
            data = b"\r" + data
        self._pending_cr = data.endswith(b"\r")
        if self._pending_cr:
            data = data[:-1]
        start = 0
        for ending in _LINE_END.finditer(data):
            self._part(data[start:ending.end()], end_of_line=True)
            if self.match is not None:
                return
            start = ending.end()
        self._part(data[start:], end_of_line=False)

    def finish(self) -> dict:
        if self.match is None:
            if self._pending_cr or self._line_size:
                self._part(b"\r" if self._pending_cr else b"", end_of_line=True)
            if self.match is None:
                self._close_block(None)
        if self.match is not None:
            return self.match
        return {**_preview_fields(b"", []), "scan": self._scan,
                "preview_search": "EOF_WITHOUT_OBSERVATIONS", "next_preview_offset": None}


class LocalMeshLogInspection:
    """Hash the whole input while retaining only a bounded text preview."""

    def __init__(self, *, compressed: bool, search_from: int | None = None, content: BinaryIO | None = None):
        self.raw_size = 0
        self.content_size = 0
        self._raw_digest = sha256()
        self._content_digest = sha256()
        self._content_head: bytearray | None = bytearray()
        self._preview = bytearray()
        self._search = _ObservationSearch(search_from) if search_from is not None else None
        self._search_from = search_from
        self._content = content
        self._gzip = zlib.decompressobj(wbits=31) if compressed else None

    def _accept(self, data: bytes) -> None:
        self.content_size += len(data)
        if self.content_size > MAX_MESH_LOG_BYTES:
            raise MeshInspectionLimit("expanded MESH log exceeds the supported byte limit")
        if b"\x00" in data:
            raise ValueError("MESH log is not supported text")
        if self._content is not None:
            self._content.write(data)
        if self._search is not None:
            self._search.feed(data)
        else:
            self._preview.extend(data[:MESH_PREVIEW_BYTES + 1 - len(self._preview)])
        if self._content_head is not None:
            need = 3 - len(self._content_head)
            self._content_head.extend(data[:need])
            if len(self._content_head) < 3:
                return
            if self._content_head != b"\xef\xbb\xbf":
                self._content_digest.update(self._content_head)
            self._content_head = None
            data = data[need:]
        self._content_digest.update(data)

    def feed(self, data: bytes) -> None:
        self.raw_size += len(data)
        if self.raw_size > MAX_MESH_LOG_BYTES:
            raise MeshInspectionLimit("MESH log exceeds the supported byte limit")
        self._raw_digest.update(data)
        if self._gzip is None:
            self._accept(data)
            return
        remaining = data
        while remaining:
            if self._gzip.eof:
                remaining = remaining.lstrip(b"\x00")
                if not remaining:
                    break
                self._gzip = zlib.decompressobj(wbits=31)
            self._accept(self._gzip.decompress(remaining, MESH_PREVIEW_BYTES))
            remaining = self._gzip.unused_data if self._gzip.eof else self._gzip.unconsumed_tail

    def result(self, *, expected_sha256: str | None) -> dict:
        if not self.content_size or (self._gzip is not None and not self._gzip.eof):
            raise ValueError("empty or truncated MESH log")
        content = self._content_digest.copy()
        if self._content_head:
            content.update(self._content_head)
        raw_sha = self._raw_digest.hexdigest()
        if expected_sha256 is not None and raw_sha != expected_sha256:
            raise ValueError("original MESH log SHA-256 differs from the supplied digest")

        if self._search is None:
            fields = self._initial_preview()
        else:
            if self._search_from is None or self._search_from >= self.content_size:
                raise ValueError("MESH preview continuation is outside the expanded log")
            fields = self._search.finish()
        return {
            "scope": "LOCAL_FILE_PREVIEW_ONLY",
            "verification": "MATCHED_EXPECTED_RAW_SHA256" if expected_sha256 else "COMPUTED_RAW_SHA256",
            "raw_size": self.raw_size, "expanded_size": self.content_size,
            "raw_sha256": raw_sha, "content_sha256": content.hexdigest(),
            "preview_truncated": fields["next_preview_offset"] is not None,
            **fields,
        }

    def analyze_report(
        self, *, expected_sha256: str | None, source_name: str, check_active: Callable[[], None],
        evidence: dict[str, str] | None = None,
    ) -> tuple[dict, BinaryIO]:
        inspection = self.result(expected_sha256=expected_sha256)
        if self._content is None:
            raise ValueError("complete MESH analysis content was not retained")
        source_label = _safe_source_name(source_name)
        encoding = _analysis_encoding(self._content, check_active)
        chunks = _decoded_chunks(self._content, encoding, check_active)
        try:
            records, issues = parse_mesh_link_table(
                _analysis_lines(chunks, check_active), source_label=source_label, source_file=source_label,
                max_entries=_MAX_ANALYSIS_ENTRIES,
            )
        except MeshLinkTableLimit as exc:
            raise MeshInspectionLimit(str(exc)) from exc
        check_active()
        records, duplicate_counts = merge_and_deduplicate(records)
        imported = ImportedLogFile(
            path=Path(source_label),
            source_label=source_label,
            size=self.raw_size,
            file_hash=inspection["raw_sha256"],
            status="completed",
            record_count=len(records),
            duplicate_count=duplicate_counts.get(source_label, 0),
            warning_count=sum(issue.severity != "ERROR" for issue in issues),
            error_count=sum(issue.severity == "ERROR" for issue in issues),
        )
        events = analyze_active_events(records)
        check_active()
        summary = build_summary([imported], records, events, issues, len(records) + imported.duplicate_count)
        report = {
            "schema": "netconsole.v2.local-mesh-analysis.v1",
            "scope": "LOCAL_FILE_PERSISTED" if evidence is not None else "LOCAL_FILE_READ_ONLY",
            "analysis_id": uuid4().hex,
            "source": {"name": source_label, "raw_size": self.raw_size,
                       "expanded_size": self.content_size, "raw_sha256": inspection["raw_sha256"],
                       "content_sha256": inspection["content_sha256"]},
            "summary": dataclass_to_json_dict(summary),
        }
        if evidence is not None:
            report["evidence"] = evidence
        payload, report_format = _encode_analysis_report(
            report, {"records": records, "events": events, "issues": issues}, check_active,
        )
        try:
            report_size = payload.tell()
            payload.seek(0)
            digest = sha256()
            while chunk := payload.read(MESH_PREVIEW_BYTES):
                check_active()
                digest.update(chunk)
            payload.seek(0)
            return {"source": report["source"], "summary": report["summary"],
                    "report_id": report["analysis_id"], "report_sha256": digest.hexdigest(),
                    "report_format": report_format, "report_size": report_size, "record_count": len(records),
                    "event_count": len(events), "issue_count": len(issues)}, payload
        except BaseException:
            payload.close()
            raise

    def _initial_preview(self) -> dict:
        raw = bytes(self._preview[:MESH_PREVIEW_BYTES])
        truncated = self.content_size > len(raw)
        if truncated:
            if raw.endswith(b"\r") and self._preview[-1:] == b"\n":
                raw = raw[:-1]
            raw = raw[:max(raw.rfind(b"\n"), raw.rfind(b"\r")) + 1]
        raw_lines = raw.splitlines(keepends=True)
        lines = [_decode(line) for line in raw_lines]
        if not truncated and not "".join(lines).strip():
            raise ValueError("empty MESH log")
        count = None
        next_offset = None
        if truncated:
            # The final clock block can still receive rows beyond the byte limit.
            # Revisit that block from its real header during the explicit search.
            headers = [(i, key) for i, line in enumerate(lines) if (key := _clock_key(line)) is not None]
            count = len(lines)
            if headers:
                count, last_key = headers.pop()
                while headers and last_key[1] is not None and headers[-1][1] == last_key:
                    count, _ = headers.pop()
            next_offset = sum(map(len, raw_lines[:count]))
        return {**_preview_fields(raw, lines, parsed_line_count=count), "preview_search": "INITIAL",
                "next_preview_offset": next_offset}
