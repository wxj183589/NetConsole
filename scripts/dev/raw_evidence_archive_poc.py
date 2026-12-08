"""Isolated raw evidence archive experiment. The CLI benchmarks fixtures in memory."""

import hashlib
import io
import json
import os
import sqlite3
import statistics
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

CODECS = {
    "store": zipfile.ZIP_STORED,
    "deflate": zipfile.ZIP_DEFLATED,
    "bzip2": zipfile.ZIP_BZIP2,
    "lzma": zipfile.ZIP_LZMA,
}
if hasattr(zipfile, "ZIP_ZSTANDARD"):
    CODECS["zstd"] = zipfile.ZIP_ZSTANDARD
SOURCES = ("netconsole", "rail", "ground", "mr", "mesh")
MANIFEST = "manifest.json"


def fixture_evidence() -> dict[str, bytes]:
    """Generate varied records with representative encodings and line endings."""
    formats = {
        "netconsole": ("采集完成 job={i} module=inventory\r\n", "utf-8"),
        "rail": ("station=A01 direction=up link-state=up record={i}\n", "utf-8"),
        "ground": ('{{"kind":"ping","sequence":{i},"state":"ok"}}\n', "utf-8"),
        "mr": ("时间=2026-01-01 train=001 rssi=-53 sample={i}\r\n", "gb18030"),
        "mesh": ("peer=00:00:5e:00:53:01 state=established seq={i}\r\n", "utf-8"),
    }
    return {
        source: "".join(template.format(i=i) for i in range(10_000)).encode(encoding)
        for source, (template, encoding) in formats.items()
    }


def _describe(evidence: dict[str, bytes], site: str, started: int, ended: int) -> dict:
    if (
        not site
        or type(started) is not int
        or type(ended) is not int
        or started >= ended
    ):
        raise ValueError("archive requires a site and a non-empty UTC time range")
    return {
        "version": 1,
        "site": site,
        "started": started,
        "ended": ended,
        "entries": {
            source: {
                "member": f"raw/{source}",
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            for source, raw in sorted(evidence.items())
        },
    }


def build_archive(
    evidence: dict[str, bytes],
    codec: str,
    *,
    site: str = "fixture",
    started: int = 0,
    ended: int = 1,
) -> bytes:
    if set(evidence) != set(SOURCES):
        raise ValueError("fixture requires exactly the five supported source types")
    manifest = _describe(evidence, site, started, ended)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=CODECS[codec]) as archive:
        archive.writestr(
            zipfile.ZipInfo(MANIFEST),
            json.dumps(manifest, sort_keys=True),
            compress_type=CODECS[codec],
        )
        for source, entry in manifest["entries"].items():
            # Fixed ZIP metadata keeps the same logical segment reproducible.
            archive.writestr(
                zipfile.ZipInfo(entry["member"]),
                evidence[source],
                compress_type=CODECS[codec],
            )
    return buffer.getvalue()


def restore_evidence(package: bytes) -> dict[str, bytes]:
    return _verify_package(package)[1]


def _verify_package(package: bytes) -> tuple[dict, dict[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        expected = [MANIFEST, *(f"raw/{source}" for source in SOURCES)]
        if sorted(archive.namelist()) != sorted(expected):
            raise ValueError("archive has missing, unexpected or duplicate members")
        # Use fixed member names and return bytes without extracting archive paths.
        original = {source: archive.read(f"raw/{source}") for source in SOURCES}
        manifest = json.loads(archive.read(MANIFEST))
        if manifest != _describe(
            original, manifest["site"], manifest["started"], manifest["ended"]
        ):
            raise ValueError("archive manifest or evidence checksum mismatch")
        return manifest, original


def publish_segment(directory: Path, package: bytes) -> str:
    """Verify staged bytes and publish an immutable, content-addressed segment."""
    digest = hashlib.sha256(package).hexdigest()
    destination = directory / f"{digest}.zip"
    with tempfile.NamedTemporaryFile(
        dir=directory, suffix=".part", delete=False
    ) as handle:
        staging = Path(handle.name)
    try:
        with staging.open("wb") as handle:
            handle.write(package)
            handle.flush()
            os.fsync(handle.fileno())
        staged_bytes = staging.read_bytes()
        if staged_bytes != package:
            raise ValueError("staged segment differs from source package")
        _verify_package(staged_bytes)
        try:
            os.link(staging, destination)
        except FileExistsError:
            if destination.read_bytes() != package:
                raise ValueError("existing segment does not match package") from None
    finally:
        staging.unlink()
    return digest


def rebuild_index(directory: Path) -> int:
    """Replay verified published segments into a transactional SQLite catalog."""
    rows = []
    for path in sorted(directory.glob("*.zip")):
        package = path.read_bytes()
        if path.stem != hashlib.sha256(package).hexdigest():
            raise ValueError("published segment checksum mismatch")
        manifest, _ = _verify_package(package)
        for source, entry in manifest["entries"].items():
            rows.append(
                (
                    manifest["site"],
                    source,
                    manifest["started"],
                    manifest["ended"],
                    path.stem,
                    entry["member"],
                    entry["sha256"],
                    entry["size"],
                )
            )
    with (
        closing(sqlite3.connect(directory / "archive_index.sqlite3")) as connection,
        connection,
    ):
        connection.execute(
            """CREATE TABLE IF NOT EXISTS evidence (
            site TEXT, source TEXT, started INTEGER, ended INTEGER, segment TEXT,
            member TEXT, sha256 TEXT, size INTEGER, PRIMARY KEY (segment, member))"""
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS evidence_range ON evidence (site, source, started, ended)"
        )
        connection.execute("DELETE FROM evidence")
        connection.executemany(
            "INSERT INTO evidence VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows
        )
    return len(rows)


def find_segments(
    directory: Path, site: str, source: str, started: int, ended: int
) -> list[str]:
    if started >= ended:
        raise ValueError("query requires a non-empty UTC time range")
    index_uri = (directory / "archive_index.sqlite3").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(index_uri, uri=True)) as connection:
        return [
            row[0]
            for row in connection.execute(
                """SELECT segment FROM evidence
                WHERE site = ? AND source = ? AND started < ? AND ended > ?
                ORDER BY started, segment""",
                (site, source, ended, started),
            )
        ]


def benchmark(rounds: int = 5) -> dict:
    evidence = fixture_evidence()
    raw_bytes = sum(map(len, evidence.values()))
    results = {}
    for codec in CODECS:
        write_times = []
        restore_times = []
        for _ in range(rounds):
            start = time.perf_counter()
            package = build_archive(evidence, codec)
            written = time.perf_counter()
            restored = restore_evidence(package)
            completed = time.perf_counter()
            if restored != evidence:
                raise ValueError("recovered raw evidence differs from source fixtures")
            write_times.append((written - start) * 1000)
            restore_times.append((completed - written) * 1000)
        results[codec] = {
            "archive_bytes": len(package),
            "ratio": round(len(package) / raw_bytes, 4),
            "write_ms_p50": round(statistics.median(write_times), 3),
            "restore_ms_p50": round(statistics.median(restore_times), 3),
        }
    return {"raw_bytes": raw_bytes, "rounds": rounds, "codecs": results}


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
