"""Single-writer streaming archive experiment for isolated synthetic evidence."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from scripts.dev.raw_evidence_archive_poc import CODECS, SOURCES

CHUNK_SIZE = 64 * 1024
FIELDS = (
    "segment",
    "site",
    "origin",
    "source",
    "started",
    "ended",
    "first_seq",
    "last_seq",
    "codec",
    "raw_bytes",
    "compressed_bytes",
    "sha256",
    "path",
    "version",
    "parser",
    "status",
)
MANIFEST_FIELDS = (
    "site",
    "origin",
    "source",
    "started",
    "ended",
    "first_seq",
    "last_seq",
    "codec",
    "raw_bytes",
    "sha256",
    "version",
    "parser",
)


def _identity(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _inspect(path: Path, sink=None) -> dict:
    with zipfile.ZipFile(path) as archive:
        if sorted(archive.namelist()) != ["manifest.json", "raw"]:
            raise ValueError("unexpected archive members")
        metadata = json.loads(archive.read("manifest.json"))
        if set(metadata) != set(MANIFEST_FIELDS) or metadata["version"] != 2:
            raise ValueError("invalid manifest format")
        entry = archive.getinfo("raw")
        if entry.compress_type != CODECS[metadata["codec"]]:
            raise ValueError("unexpected compression")
        with archive.open(entry) as stream:
            digest = hashlib.sha256()
            count = 0
            while chunk := stream.read(CHUNK_SIZE):
                count += len(chunk)
                digest.update(chunk)
                if sink is not None:
                    sink.write(chunk)
        if count != metadata["raw_bytes"] or digest.hexdigest() != metadata["sha256"]:
            raise ValueError("raw checksum mismatch")
    return metadata


def _index(directory: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(directory / "stream_index.sqlite")
    connection.execute("""CREATE TABLE IF NOT EXISTS segments (
        segment TEXT PRIMARY KEY, site TEXT NOT NULL, origin TEXT NOT NULL,
        source TEXT NOT NULL, started INTEGER NOT NULL, ended INTEGER NOT NULL,
        first_seq INTEGER NOT NULL, last_seq INTEGER NOT NULL, codec TEXT NOT NULL,
        raw_bytes INTEGER NOT NULL, compressed_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL,
        path TEXT NOT NULL, version INTEGER NOT NULL, parser TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status = 'READY'),
        UNIQUE(site, origin, source, first_seq, last_seq)
    )""")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS segment_range ON segments(site, source, started, ended)"
    )
    return connection


def _record(path: Path, metadata: dict) -> tuple:
    values = {
        **metadata,
        "segment": path.stem,
        "compressed_bytes": path.stat().st_size,
        "path": path.name,
        "status": "READY",
    }
    return tuple(values[field] for field in FIELDS)


def _register(connection, row: tuple) -> None:
    placeholders = ", ".join("?" for _ in FIELDS)
    connection.execute(
        f"INSERT INTO segments VALUES ({placeholders}) ON CONFLICT(segment) DO NOTHING",
        row,
    )


def publish(directory, chunks, *, metadata, codec, checkpoint=None) -> str:
    """Return acknowledgment only after a verified segment is visible and indexed."""
    with tempfile.NamedTemporaryFile(
        dir=directory, suffix=".part", delete=False
    ) as handle:
        staging = Path(handle.name)
    try:
        digest = hashlib.sha256()
        size = 0
        with staging.open("w+b") as output:
            with zipfile.ZipFile(output, "w") as archive:
                entry = zipfile.ZipInfo("raw")
                entry.compress_type = CODECS[codec]
                with archive.open(entry, "w", force_zip64=True) as member:
                    for chunk in chunks:
                        member.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                manifest = {
                    **metadata,
                    "codec": codec,
                    "raw_bytes": size,
                    "sha256": digest.hexdigest(),
                    "version": 2,
                }
                archive.writestr(
                    zipfile.ZipInfo("manifest.json"),
                    json.dumps(manifest, sort_keys=True),
                )
            output.flush()
            os.fsync(output.fileno())
        _inspect(staging)
        segment = _identity(staging)
        destination = directory / f"{segment}.segment"
        try:
            os.link(staging, destination)
        except FileExistsError:
            if _identity(destination) != segment:
                raise ValueError("published segment digest mismatch") from None
        if checkpoint is not None:
            checkpoint()
        with closing(_index(directory)) as connection, connection:
            _register(connection, _record(destination, manifest))
        return segment
    finally:
        staging.unlink()


def write_segments(
    directory,
    records,
    *,
    site,
    origin,
    source,
    parser,
    codec,
    limit,
    max_bytes=8 * 1024 * 1024,
    max_seconds=300,
):
    """Roll at the first record, raw-byte or elapsed-time limit.

    Each record remains whole, including a single record larger than max_bytes.
    """
    if source not in SOURCES or min(limit, max_bytes, max_seconds) < 1:
        raise ValueError("invalid source or segment limit")
    records = iter(records)
    pending = next(records, None)
    if pending is None:
        return
    expected_seq, last_time, _ = pending
    while pending is not None:
        first_seq, started, _ = pending
        metadata = {
            "site": site,
            "origin": origin,
            "source": source,
            "parser": parser,
            "first_seq": first_seq,
            "started": started,
        }

        def chunks():
            nonlocal pending, expected_seq, last_time
            size = 0
            while pending is not None:
                sequence, timestamp, payload = pending
                if sequence != expected_seq or timestamp < last_time:
                    raise ValueError(
                        "records must have contiguous sequence and ordered timestamps"
                    )
                if sequence > first_seq and (
                    size + len(payload) > max_bytes
                    or timestamp - started >= max_seconds
                ):
                    break
                yield payload
                size += len(payload)
                last_time = timestamp
                expected_seq += 1
                if expected_seq - first_seq == limit:
                    # Publish a full batch without waiting for the next arrival.
                    pending = None
                    break
                pending = next(records, None)
            metadata["last_seq"] = expected_seq - 1
            metadata["ended"] = last_time + 1

        yield publish(directory, chunks(), metadata=metadata, codec=codec)
        if pending is None:
            pending = next(records, None)


def recover(directory: Path) -> int:
    with closing(_index(directory)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        paths = {path.name: path for path in directory.glob("*.segment")}
        for (indexed_name,) in connection.execute("SELECT path FROM segments"):
            if indexed_name not in paths:
                raise FileNotFoundError(f"indexed archive missing: {indexed_name}")
        for path in paths.values():
            if _identity(path) != path.stem:
                raise ValueError("published archive SHA-256 mismatch")
            _register(connection, _record(path, _inspect(path)))
        return len(paths)


def replay(directory, *, site, source, started, ended, sink) -> int:
    """Replay overlapping segments in timestamp order. Output contains full segments."""
    if started >= ended:
        raise ValueError("invalid replay time range")
    uri = (directory / "stream_index.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute(
            """SELECT path, segment FROM segments
            WHERE site=? AND source=? AND started<? AND ended>?
            ORDER BY started, origin, first_seq""",
            (site, source, ended, started),
        ).fetchall()
    for name, segment in rows:
        path = directory / name
        if _identity(path) != segment:
            raise ValueError("published archive SHA-256 mismatch")
        _inspect(path, sink)
    return len(rows)


def preserve_gzip(directory, source_path, *, metadata):
    """Retain an existing gzip stream verbatim as a ZIP Store member."""
    with source_path.open("rb") as source:
        if source.read(2) != b"\x1f\x8b":
            raise ValueError("expected gzip signature")
        source.seek(0)
        return publish(
            directory,
            iter(lambda: source.read(CHUNK_SIZE), b""),
            metadata=metadata,
            codec="store",
        )
