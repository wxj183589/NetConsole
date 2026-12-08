"""Run a synthetic MR burst through the streaming archive, then verify replay."""

import argparse
import hashlib
import json
import queue
import random
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
from pathlib import Path

from scripts.dev import raw_evidence_archive_stream_poc as stream


def benchmark(root: Path, codec: str, count: int) -> dict:
    entries = queue.Queue(maxsize=256)
    archived = []
    latencies = []
    input_digest = hashlib.sha256()
    output_digest = hashlib.sha256()
    input_bytes = 0
    queue_full = 0
    input_seconds = 0.0
    cancelled = threading.Event()

    def produce():
        nonlocal input_bytes, queue_full, input_seconds
        generator = random.Random(20261208)
        begun = time.perf_counter()
        for sequence in range(count):
            payload = (
                f"MR train={sequence % 400:03d} seq={sequence} "
                f"RSSI={-55 - sequence % 27} sample={generator.randbytes(64).hex()}\n"
            ).encode()
            input_digest.update(payload)
            input_bytes += len(payload)
            item = (sequence, payload, time.perf_counter())
            while not cancelled.is_set():
                try:
                    entries.put(item, block=False)
                    break
                except queue.Full:
                    queue_full += 1
                    try:
                        entries.put(item, timeout=0.1)
                        break
                    except queue.Full:
                        continue
            if cancelled.is_set():
                return
        input_seconds = time.perf_counter() - begun

    def records():
        for _ in range(count):
            sequence, raw, submitted_at = entries.get()
            archived.append(submitted_at)
            yield sequence, 1_800_000_000 + sequence // 1000, raw

    class DigestSink:
        def write(self, data):
            output_digest.update(data)

    with tempfile.TemporaryDirectory(prefix=f"phase-c-{codec}-", dir=root) as temporary:
        directory = Path(temporary)
        worker = threading.Thread(target=produce)
        tracemalloc.start()
        cpu_start = time.process_time()
        wall_start = time.perf_counter()
        worker.start()
        try:
            for _ in stream.write_segments(
                directory,
                records(),
                site="fixture",
                origin="MR-fleet",
                source="mr",
                parser="fixture/1",
                codec=codec,
                limit=2048,
            ):
                acknowledged = time.perf_counter()
                latencies.extend(
                    (acknowledged - submission) * 1000 for submission in archived
                )
                archived.clear()
        finally:
            cancelled.set()
            worker.join()
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
        write_seconds = time.perf_counter() - wall_start
        write_cpu = time.process_time() - cpu_start
        segment_paths = list(directory.glob("*.segment"))
        archive_bytes = sum(path.stat().st_size for path in segment_paths)
        index_bytes = (directory / "stream_index.sqlite").stat().st_size
        restart_start = time.perf_counter()
        recovered = subprocess.check_output(
            [
                sys.executable,
                "-c",
                "from pathlib import Path; import sys; "
                "from scripts.dev.raw_evidence_archive_stream_poc import recover; "
                "print(recover(Path(sys.argv[1])))",
                str(directory),
            ],
            cwd=Path(__file__).resolve().parents[2],
            text=True,
        )
        restart_ms = 1000 * (time.perf_counter() - restart_start)
        if int(recovered) != len(segment_paths):
            raise ValueError("archive restart count mismatch")
        replay_start = time.perf_counter()
        stream.replay(
            directory,
            site="fixture",
            source="mr",
            started=0,
            ended=2_000_000_000,
            sink=DigestSink(),
        )
        replay_seconds = time.perf_counter() - replay_start
    if output_digest.digest() != input_digest.digest() or len(latencies) != count:
        raise ValueError("archive stream replay mismatch")
    if queue_full == 0:
        raise ValueError("test workload did not trigger bounded queue backpressure")
    percentiles = statistics.quantiles(latencies, n=100, method="inclusive")
    return {
        "codec": codec,
        "records": count,
        "segments": len(segment_paths),
        "input_records_per_s": round(count / input_seconds),
        "archive_records_per_s": round(count / write_seconds),
        "replay_records_per_s": round(count / replay_seconds),
        "raw_bytes": input_bytes,
        "archive_bytes": archive_bytes,
        "index_bytes": index_bytes,
        "restart_and_verify_ms": round(restart_ms, 2),
        "ack_p50_ms": round(percentiles[49], 2),
        "ack_p95_ms": round(percentiles[94], 2),
        "ack_p99_ms": round(percentiles[98], 2),
        "write_cpu_seconds": round(write_cpu, 3),
        "write_cpu_percent_of_one_core": round(100 * write_cpu / write_seconds, 1),
        "python_peak_bytes": peak,
        "queue_full": queue_full,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--records", type=int, default=80_000)
    parser.add_argument("--codec", choices=stream.CODECS, required=True)
    args = parser.parse_args()
    workspace_test_root = (
        Path(__file__).resolve().parents[3] / "test-data" / "NetConsole"
    )
    if args.root.resolve() != workspace_test_root.resolve() or args.records < 2:
        parser.error(
            "provide the Workspace test-data/NetConsole root and at least two records"
        )
    print(json.dumps(benchmark(args.root, args.codec, args.records)))
