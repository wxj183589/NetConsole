"""A-lane synthetic benchmark for bounded FIT-AP admission.

This exercises the production FIT-AP round scheduler with an equivalent AP
batch.  The transport is replaced only at the single-AP boundary; admission,
bounded in-flight work, cancellation checks and connection permits remain real.
"""

from __future__ import annotations

import json
import statistics
import sys
import threading
import time

from netconsole.core.v2_collection_engine import (
    Capture,
    CollectionEngine,
    CollectionMode,
    DurableReceipt,
    Limits,
)
from netconsole.core.v2_identity_contract import CaptureFormat, RawObject, StreamKey, TargetRole


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered) - 1, round((len(ordered) - 1) * fraction)))]


def main() -> int:
    targets = 128
    worker_limit = 8
    connection_limit = 8
    response_delay_s = 0.005
    active = 0
    peak_active = 0
    lock = threading.Lock()
    permits = threading.Semaphore(connection_limit)
    engine = CollectionEngine(Limits(concurrent=worker_limit))
    elapsed: list[float] = []
    persisted: dict[tuple[str, int], bytes] = {}

    def run_job(job: int) -> tuple[float, int]:
        nonlocal active, peak_active
        stream = StreamKey(
            "00000000-0000-0000-0000-000000000001",
            "00000000-0000-0000-0000-000000000002",
            "00000000-0000-0000-0000-000000000003",
            f"00000000-0000-0000-0000-{job + 1000:012d}",
        )
        payloads = [f"ap-{job:03d}-sample-{i}".encode() * 64 for i in range(4)]
        started_at = time.perf_counter()
        if not permits.acquire(timeout=2):
            raise AssertionError("connection admission timed out")
        with lock:
            active += 1
            peak_active = max(peak_active, active)
        try:
            def acquire(selector, _timeout, _stop):
                time.sleep(response_delay_s)
                return Capture(selector.encode() * 64, CaptureFormat.CLI_RESPONSE_TEXT, TargetRole.PRIMARY)

            def persist(item):
                raw = item.capture.payload
                persisted[(stream.generation_id, item.key.sequence)] = raw
                return DurableReceipt(item.key, RawObject.from_bytes(stream.site_id, raw))

            result = engine.execute(
                CollectionMode.COLLECT_ONLY,
                stream=stream,
                stop=threading.Event(),
                timeout_s=10,
                selectors=tuple(f"ap-{job:03d}-sample-{i}" for i in range(4)),
                acquire=acquire,
                persist=persist,
            )
            if result.received != 4 or result.persisted != 4 or result.failed:
                raise AssertionError(f"collection failed: {result}")
            return (time.perf_counter() - started_at) * 1000, len(payloads)
        finally:
            with lock:
                active -= 1
            permits.release()

    begin = time.perf_counter()
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=worker_limit) as executor:
        futures = [executor.submit(run_job, job) for job in range(targets)]
        results = [future.result() for future in futures]
    total_ms = (time.perf_counter() - begin) * 1000
    elapsed.extend(item[0] for item in results)

    # A permit leak or dropped Raw observation is a correctness failure.
    released = sum(permits.acquire(blocking=False) for _ in range(connection_limit))
    for _ in range(released):
        permits.release()
    if len(persisted) != targets * 4 or active != 0 or released != connection_limit:
        raise AssertionError(
            f"batch admission invariant failed: raw={len(persisted)} active={active} permits={released}"
        )

    result = {
        "scenario": "v2_fit_ap_optical_bounded_admission",
        "targets": targets,
        "worker_limit": worker_limit,
        "connection_limit": connection_limit,
        "response_delay_ms": response_delay_s * 1000,
        "P50_task_ms": round(percentile(elapsed, 0.50), 3),
        "P95_task_ms": round(percentile(elapsed, 0.95), 3),
        "mean_task_ms": round(statistics.fmean(elapsed), 3),
        "batch_ms": round(total_ms, 3),
        "throughput_tasks_per_s": round(targets * 1000 / total_ms, 3),
        "peak_connections": peak_active,
        "raw_records_preserved": len(persisted),
        "connection_permits_released": released,
        "status": "PASS",
    }
    print("V2_A_COLLECTION_BENCHMARK " + json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
