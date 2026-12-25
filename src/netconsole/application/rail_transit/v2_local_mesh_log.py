"""Bounded, disposable inspection of a single explicitly supplied MESH log."""

from hashlib import sha256
import zlib

from netconsole.parsers.mesh_log_parser import parse_log_timestamp_line, parse_mesh_link_table
from netconsole.utils.text_encoding import decode_bytes_with_fallback

MAX_MESH_LOG_BYTES = 100 * 1024 * 1024
MESH_PREVIEW_BYTES = 64 * 1024
_MAX_ROWS = 100


class MeshInspectionLimit(ValueError):
    pass


class LocalMeshLogInspection:
    """Hash the whole input while retaining only a bounded text preview."""

    def __init__(self, *, compressed: bool):
        self.raw_size = 0
        self.content_size = 0
        self._raw_digest = sha256()
        self._content_digest = sha256()
        self._content_head: bytearray | None = bytearray()
        self._preview = bytearray()
        self._gzip = zlib.decompressobj(wbits=31) if compressed else None

    def _accept(self, data: bytes) -> None:
        self.content_size += len(data)
        if self.content_size > MAX_MESH_LOG_BYTES:
            raise MeshInspectionLimit("expanded MESH log exceeds the supported byte limit")
        if b"\x00" in data:
            raise ValueError("MESH log is not supported text")
        self._preview.extend(data[:MESH_PREVIEW_BYTES - len(self._preview)])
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

        preview = bytes(self._preview)
        truncated = self.content_size > len(preview)
        if truncated:
            preview = preview[:max(preview.rfind(b"\n"), preview.rfind(b"\r")) + 1]
        lines = [decode_bytes_with_fallback(line, replace_on_failure=False).text
                 for line in preview.splitlines(keepends=True)]
        text = "".join(lines)
        if not truncated and not text.strip():
            raise ValueError("empty MESH log")
        clocks = [stamp for line in lines if (stamp := parse_log_timestamp_line(line)) is not None]
        records, issues = parse_mesh_link_table(text, source_label="local-mesh-log")
        return {
            "scope": "LOCAL_FILE_PREVIEW_ONLY",
            "verification": "MATCHED_EXPECTED_RAW_SHA256" if expected_sha256 else "COMPUTED_RAW_SHA256",
            "raw_size": self.raw_size, "expanded_size": self.content_size,
            "raw_sha256": raw_sha, "content_sha256": content.hexdigest(),
            "preview": text, "preview_bytes": len(preview), "preview_truncated": truncated,
            "preview_first_log_time": clocks[0].isoformat() if clocks else None,
            "preview_last_log_time": clocks[-1].isoformat() if clocks else None,
            "preview_observation_count": len(records), "preview_issue_count": len(issues),
            "observations": [
                {"line": row.source_line_number, "radio": row.radio, "sample_time": row.sample_time.isoformat(),
                 "reported_link_state": row.link_state_raw, "peer_mac": row.peer_mac_raw,
                 "local_rssi": row.metrics.get("local_rssi_db"), "peer_rssi": row.metrics.get("peer_rssi_db")}
                for row in records[:_MAX_ROWS]
            ],
        }
