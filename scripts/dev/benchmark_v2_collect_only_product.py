"""Isolated Linux cloud baseline for the actual finite COLLECT_ONLY product HTTP path."""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import shutil
import subprocess
import tempfile
import time
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.test_storage import safe_path

WARMUP_JOBS = 5
API = "/api/rail-transit/ground-unattended"
SELECTORS = ("fixture_first", "fixture_second")
FIXTURE = {
    "fixture_first": b'{"resp":{"host":"192.0.2.11","seq":1,"rtt":2.5}}\r\n',
    "fixture_second": b'{"resp":{"host":"192.0.2.11","seq":2,"rtt":0}}\r\n',
}


def uid(value: int) -> str:
    return str(UUID(int=value))


def percentile(samples: list[float], quantile: float) -> float:
    return round(sorted(samples)[math.ceil(len(samples) * quantile) - 1], 3)


def tree_size(root: Path) -> tuple[int, int]:
    files = [p.stat() for p in root.rglob("*") if p.is_file()]
    return sum(x.st_size for x in files), sum(x.st_blocks * 512 for x in files)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--jobs", type=int, default=120, choices=range(100, 201), metavar="100..200"
    )
    parser.add_argument(
        "--seal",
        action="store_true",
        help="include product-owned finite generation closure",
    )
    args = parser.parse_args()
    if (
        platform.system() != "Linux"
        or os.environ.get("NETCONSOLE_RUNTIME_MODE") != "test"
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
    ):
        raise SystemExit(
            "Explicit isolated Linux TEST and production write denial required"
        )
    work = Path(__file__).resolve().parents[2]
    parent = safe_path(
        repository_workspace_root(work) / "test-data/NetConsole/_runs/c16-collect-bench"
    )
    parent.mkdir(parents=True, exist_ok=True)
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=work, text=True
    ).strip()
    with tempfile.TemporaryDirectory(dir=parent, prefix=".run-") as temporary:
        root = Path(temporary)
        active = root / "active"
        raw_root = root / "v2-capture"
        shadow_root = root / "v2-shadow"
        active.mkdir(mode=0o700)
        raw_root.mkdir(mode=0o700)
        site = uid(1)
        for k in tuple(os.environ):
            if k.startswith("NETCONSOLE_V2_") or k in {
                "NETCONSOLE_ACTIVE_SITE_ID",
                "NETCONSOLE_SITE_DATA_MODE",
                "NETCONSOLE_RUNTIME_ROOT",
            }:
                del os.environ[k]
        os.environ.update(
            NETCONSOLE_COLLECTION_MODE="disabled",
            NETCONSOLE_DATA_ROOT=str(active),
            NETCONSOLE_V2_REPOSITORY_ROOT=str(shadow_root),
            NETCONSOLE_V2_SITE_UUID=site,
            MPLCONFIGDIR=str(root / "mpl"),
        )
        result = run(root, raw_root, shadow_root, active, site, args.jobs, args.seal)
        result["git"] = commit
    print("V2_COLLECT_ONLY_BENCHMARK " + json.dumps(result, sort_keys=True))


def run(root, raw_root, shadow_root, active, site, jobs, sealed) -> dict:
    import resource

    import fastapi
    from fastapi.testclient import TestClient

    from netconsole.application.rail_transit.v2_ground_wiring import (
        CapturePorts,
        GroundV2Wiring,
    )
    from netconsole.backend.api.main import create_app
    from netconsole.core.paths import PathResolver
    from netconsole.core.runtime_mode import RuntimeMode
    from netconsole.core.site_identity import DEFAULT_SITE
    from netconsole.core.v2_collection_engine import Capture, CollectionEngine
    from netconsole.core.v2_identity_contract import (
        CaptureFormat,
        ObservationKey,
        StreamKey,
        TargetRole,
    )
    from netconsole.repositories.v2_shadow import Shadow
    from netconsole.services.v2_collection_resource_probe import IsolatedResourceProbe
    from netconsole.storage.v2_collection_file_raw import FileReceiptSink

    Shadow(shadow_root, site).create()
    probe = IsolatedResourceProbe(raw_root)
    submitted = 0

    def receive(selector, _timeout, _stop):
        return Capture(
            FIXTURE[selector], CaptureFormat.PROCESS_OUTPUT_BYTES, TargetRole.PRIMARY
        )

    def stream_for(number: int) -> StreamKey:
        return StreamKey(site, uid(2), uid(3), uid(1000 + number))

    def capture() -> CapturePorts:
        nonlocal submitted
        submitted += 1
        stream = stream_for(submitted)
        sink = FileReceiptSink(raw_root, stream)
        return CapturePorts(
            stream, SELECTORS, receive, sink.commit, segment=sink if sealed else None
        )

    wiring = GroundV2Wiring(
        DEFAULT_SITE, site, CollectionEngine(), capture=capture, resource_probe=probe
    )
    app_start = time.perf_counter_ns()
    app = create_app(
        RuntimeMode.TEST, paths=PathResolver(data_root=active), ground_v2_wiring=wiring
    )
    service = app.state.ground_unattended_application_service

    def no_legacy(*_args, **_kwargs):
        raise AssertionError("isolated COLLECT_ONLY called a legacy collector")

    service.supervisor.request = no_legacy
    service.supervisor.start = no_legacy
    service.supervisor.heartbeat.start = no_legacy
    expected = dict(
        received=2,
        persisted=2,
        failed=0,
        parsed=0,
        projected=0,
        duplicate_raw_receipts=0,
        last_issue=None,
    )

    if sealed:
        expected["raw_segment_state"] = "SEALED"

    with TestClient(app) as client:
        startup_ms = (time.perf_counter_ns() - app_start) / 1e6
        request = {"mode": "COLLECT_ONLY", "expected_site_id": DEFAULT_SITE}
        latencies: list[float] = []
        status_digest = sha256()
        for job in range(WARMUP_JOBS + jobs):
            if job == WARMUP_JOBS:
                usage_start = resource.getrusage(resource.RUSAGE_SELF)
                batch_started = time.perf_counter_ns()
            before = time.perf_counter_ns()
            result = client.post(API + "/start", json=request)
            elapsed = time.perf_counter_ns() - before
            expected_body = result.json()
            assert (
                result.status_code == 202 and expected_body["state"] == "COMPLETED"
            ), result.text
            assert (
                expected_body["mode"] == "COLLECT_ONLY"
                and expected_body["progress"] == expected
            )
            if job >= WARMUP_JOBS:
                latencies.append(elapsed / 1e6)
                status_digest.update(result.content + b"\n")
        elapsed_s = (time.perf_counter_ns() - batch_started) / 1e9
        usage_end = resource.getrusage(resource.RUSAGE_SELF)

    # Validate every persisted byte and typed observation, outside the timings.
    checked = 0
    signatures = sha256()
    bytes_read = 0
    for job in range(1, WARMUP_JOBS + jobs + 1):
        stream = stream_for(job)
        sink = FileReceiptSink(raw_root, stream)
        if sealed:
            seal = sink.verify_seal()
            assert (
                seal.stream == stream
                and seal.first_sequence == 1
                and seal.confirmed_count == len(SELECTORS)
            )
            assert seal.raw_byte_count == sum(len(value) for value in FIXTURE.values())
        for seq, name in enumerate(SELECTORS, 1):
            key = ObservationKey(stream, seq)
            record = sink.replay(key)
            payload = FIXTURE[name]
            digest = sha256(payload).hexdigest()
            assert record.received.key == record.receipt.key == key
            assert (
                record.received.selector == name
                and record.received.capture == receive(name, None, None)
            )
            assert (
                record.receipt.raw.site_id == site
                and record.receipt.raw.sha256 == digest
            )
            assert record.receipt.raw.byte_length == len(payload)
            if job > WARMUP_JOBS:
                checked += 1
                bytes_read += len(payload)
                row = [
                    job,
                    stream.generation_id,
                    seq,
                    name,
                    digest,
                    len(payload),
                    record.received.capture.format.value,
                    record.received.capture.role.value,
                ]
                signatures.update(
                    json.dumps(row, separators=(",", ":")).encode("ascii") + b"\n"
                )
    assert submitted == WARMUP_JOBS + jobs and checked == jobs * len(SELECTORS)
    process_user_s = usage_end.ru_utime - usage_start.ru_utime
    process_system_s = usage_end.ru_stime - usage_start.ru_stime
    raw_logical, raw_allocated = tree_size(raw_root)
    all_logical, all_allocated = tree_size(root)
    return {
        "scenario": "finite_collect_only_with_product_raw_seal"
        if sealed
        else "finite_collect_only_raw_receipts",
        "env": platform.platform(),
        "python": platform.python_version(),
        "fastapi": fastapi.__version__,
        "warmup_jobs": WARMUP_JOBS,
        "measured_jobs": jobs,
        "concurrency": 1,
        "asgi_factory_lifespan_ms": round(startup_ms, 3),
        "P50_ms": percentile(latencies, 0.5),
        "P95_ms": percentile(latencies, 0.95),
        "P99_ms": percentile(latencies, 0.99),
        "timed_batch_elapsed_s": round(elapsed_s, 3),
        "jobs_per_s": round(jobs / elapsed_s, 3),
        "observations_per_s": round(checked / elapsed_s, 3),
        "fixture_bytes_per_s": round(bytes_read / elapsed_s, 3),
        "measured_job_user_cpu_s": round(process_user_s, 3),
        "measured_job_system_cpu_s": round(process_system_s, 3),
        "peak_process_rss_kib_through_timing": usage_end.ru_maxrss,
        "readback_measured_observations": checked,
        "distinct_measured_generations": jobs,
        "measured_fixture_input_bytes": bytes_read,
        "verified_raw_bytes": bytes_read,
        "parsed": 0,
        "projected": 0,
        "verified_normalized_record_sha256": signatures.hexdigest(),
        "timed_http_response_sequence_sha256": status_digest.hexdigest(),
        "file_sizes_include_warmups": True,
        "raw_logical_file_bytes": raw_logical,
        "raw_allocated_file_bytes": raw_allocated,
        "test_workspace_logical_file_bytes": all_logical,
        "test_workspace_allocated_file_bytes": all_allocated,
        "disk_available_bytes_after": shutil.disk_usage(raw_root).free,
        "timed_seals_verified": jobs if sealed else 0,
    }


if __name__ == "__main__":
    main()
