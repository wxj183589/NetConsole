"""隔离的 Storage V2 读取 PoC。

该脚本只在系统临时目录生成合成 SQLite/Raw/Parquet 文件，不读取 NetConsole
真实数据根，也不修改项目数据库。Parquet + DuckDB 是可选研究路径，绝不作为
运行时依赖导入。
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import sqlite3
import statistics
import tempfile
import time
import tracemalloc
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


UTC = timezone.utc
RANGES = {"1h": timedelta(hours=1), "24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}


@dataclass(frozen=True)
class Sample:
    timestamp: str
    mr_id: str
    metric: str
    value: float
    source_id: str


def make_samples(count: int) -> list[Sample]:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    metrics = ("rssi", "ping_rtt", "tx_busy", "rate")
    result: list[Sample] = []
    for index in range(count):
        ts = start + timedelta(seconds=index * 60)
        metric = metrics[index % len(metrics)]
        value = (-60 + (index % 17)) if metric == "rssi" else (20 + (index % 11))
        result.append(Sample(ts.isoformat(), f"MR-{index % 4 + 1:02d}", metric, float(value), "fixture-storage-v2"))
    return result


def build_sqlite(path: Path, samples: Iterable[Sample]) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE samples (timestamp TEXT NOT NULL, mr_id TEXT NOT NULL, metric TEXT NOT NULL, value REAL NOT NULL, source_id TEXT NOT NULL)")
        connection.executemany("INSERT INTO samples VALUES (?, ?, ?, ?, ?)", ((row.timestamp, row.mr_id, row.metric, row.value, row.source_id) for row in samples))
        connection.execute("CREATE INDEX idx_samples_range ON samples (mr_id, metric, timestamp)")
        connection.commit()
    finally:
        connection.close()


def build_raw(directory: Path, samples: list[Sample], segment_size: int = 500) -> list[dict[str, Any]]:
    manifest: list[dict[str, Any]] = []
    for offset in range(0, len(samples), segment_size):
        segment = samples[offset : offset + segment_size]
        path = directory / f"segment-{offset // segment_size:04d}.csv.gz"
        with gzip.open(path, "wt", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(("timestamp", "mr_id", "metric", "value", "source_id"))
            writer.writerows((row.timestamp, row.mr_id, row.metric, row.value, row.source_id) for row in segment)
        manifest.append({"path": path.name, "start": segment[0].timestamp, "end": segment[-1].timestamp, "bytes": path.stat().st_size})
    return manifest


def sqlite_query(path: Path, start: str, end: str, limit: int) -> tuple[int, int]:
    connection = sqlite3.connect(path)
    try:
        rows = connection.execute("SELECT timestamp, value FROM samples WHERE timestamp >= ? AND timestamp < ? ORDER BY timestamp LIMIT ?", (start, end, limit)).fetchall()
    finally:
        connection.close()
    return len(rows), len(rows) * 24


def raw_query(directory: Path, manifest: list[dict[str, Any]], start: str, end: str, limit: int) -> tuple[int, int]:
    count = 0
    bytes_read = 0
    for segment in manifest:
        if segment["end"] < start or segment["start"] >= end:
            continue
        path = directory / segment["path"]
        bytes_read += path.stat().st_size
        with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if start <= row["timestamp"] < end:
                    count += 1
                    if count >= limit:
                        return count, bytes_read
    return count, bytes_read


def parquet_duckdb_query(directory: Path, samples: list[Sample], start: str, end: str, limit: int) -> dict[str, Any]:
    try:
        import duckdb  # type: ignore[import-not-found]
        import pyarrow as pa  # type: ignore[import-not-found]
        import pyarrow.parquet as pq  # type: ignore[import-not-found]
    except ImportError as exc:
        return {"status": "NOT RUN", "reason": f"optional dependency unavailable: {exc.__class__.__name__}"}
    path = directory / "samples.parquet"
    table = pa.table({"timestamp": [row.timestamp for row in samples], "mr_id": [row.mr_id for row in samples], "metric": [row.metric for row in samples], "value": [row.value for row in samples], "source_id": [row.source_id for row in samples]})
    pq.write_table(table, path, compression="zstd")
    start_ns = start
    end_ns = end
    with duckdb.connect(database=":memory:") as connection:
        count = connection.execute("SELECT count(*) FROM read_parquet(?) WHERE timestamp >= ? AND timestamp < ? LIMIT ?", (str(path), start_ns, end_ns, limit)).fetchone()[0]
    return {"status": "PASS", "rows": int(count), "bytes": path.stat().st_size}


def run_scale(name: str, count: int, runs: int) -> dict[str, Any]:
    samples = make_samples(count)
    with tempfile.TemporaryDirectory(prefix="nc-storage-v2-") as temp:
        root = Path(temp)
        sqlite_path = root / "samples.sqlite"
        raw_dir = root / "raw"
        raw_dir.mkdir()
        build_sqlite(sqlite_path, samples)
        manifest = build_raw(raw_dir, samples)
        start = datetime.fromisoformat(samples[0].timestamp)
        sqlite_rows: dict[str, list[float]] = {key: [] for key in RANGES}
        raw_rows: dict[str, list[float]] = {key: [] for key in RANGES}
        reads: dict[str, int] = {key: 0 for key in RANGES}
        memory_peaks: list[int] = []
        for _ in range(runs):
            for range_name, span in RANGES.items():
                end = start + span
                query_start = time.perf_counter()
                tracemalloc.start()
                rows, _ = sqlite_query(sqlite_path, start.isoformat(), end.isoformat(), 5_000)
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                sqlite_rows[range_name].append((time.perf_counter() - query_start) * 1000)
                memory_peaks.append(peak)
                raw_start = time.perf_counter()
                raw_count, bytes_read = raw_query(raw_dir, manifest, start.isoformat(), end.isoformat(), 5_000)
                raw_rows[range_name].append((time.perf_counter() - raw_start) * 1000)
                reads[range_name] += bytes_read
                if rows != raw_count:
                    raise AssertionError(f"SQLite/Raw mismatch for {name}/{range_name}: {rows} != {raw_count}")
        first_page_start = time.perf_counter()
        first_rows, first_bytes = sqlite_query(sqlite_path, start.isoformat(), (start + timedelta(hours=1)).isoformat(), 100)
        first_page_ms = (time.perf_counter() - first_page_start) * 1000
        parquet = parquet_duckdb_query(root, samples, start.isoformat(), (start + timedelta(hours=1)).isoformat(), 100)
        return {"scale": name, "rows": count, "runs": runs, "first_page": {"ms": first_page_ms, "rows": first_rows, "logical_bytes": first_bytes}, "sqlite_ms": {key: {"p50": statistics.median(values), "max": max(values)} for key, values in sqlite_rows.items()}, "raw_ms": {key: {"p50": statistics.median(values), "max": max(values)} for key, values in raw_rows.items()}, "raw_bytes_read_total": reads, "peak_tracemalloc_bytes": max(memory_peaks), "parquet_duckdb": parquet, "fixture_root": "temporary-only"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    payload = {"status": "PASS", "safety": {"production_data_modified": 0, "databases_removed": 0, "real_data_accessed": False}, "method": {"runs": args.runs, "ranges": list(RANGES), "scales": {"small": 2_000, "medium": 10_000, "large": 30_000}, "query": "SQLite indexed range and segmented Raw; no full real-data root"}, "results": [run_scale(name, count, args.runs) for name, count in (("small", 2_000), ("medium", 10_000), ("large", 30_000))]}
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
