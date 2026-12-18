"""Compare one-at-a-time commits to bounded V2 TEST History chunks."""

from __future__ import annotations

import argparse
import json
import os
import resource
import statistics
import tempfile
import time
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from netconsole.core.runtime_environment import repository_workspace_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.test_storage import safe_path
from netconsole.core.v2_identity_contract import (
    CaptureFormat,
    ObservationEnvelope,
    ObservationKey,
    RawObject,
    StreamKey,
    TargetRole,
)
from netconsole.repositories.v2_shadow import Shadow


def uid(n: int) -> str:
    return str(UUID(int=n))


def sample(rows: int):
    stream = StreamKey(uid(1), uid(2), uid(3), uid(4))
    return tuple(
        ObservationEnvelope(
            ObservationKey(stream, i + 1), RawObject.from_bytes(uid(1), f"fixture:{i % 7}".encode("ascii")),
            CaptureFormat.HISTORICAL_JSON, "benchmark.synthetic-ping", TargetRole.PRIMARY,
            sha256(str(i).encode("ascii")).hexdigest(),
        )
        for i in range(rows)
    )


def _p(samples, q):
    if len(samples) < (100 if q == 99 else 20 if q == 95 else 2):
        return None
    return round(sorted(samples)[(len(samples) * q + 99) // 100 - 1], 4)


def run(*, rounds: int, rows: int):
    active = os.environ.get("NETCONSOLE_DATA_ROOT")
    if (
        os.name != "posix" or runtime_mode() is not RuntimeMode.TEST
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0" or not active
    ):
        raise ValueError("benchmark requires isolated POSIX TEST with write denial")
    if not 2 <= rounds <= 100 or not 1 <= rows <= 256:
        raise ValueError("rows or rounds outside benchmark limits")
    base = safe_path(repository_workspace_root() / "test-data" / "NetConsole" / "_runs" / "v2-shadow-benchmark")
    active_path = Path(active).resolve()
    if active_path.is_relative_to(base) or base.is_relative_to(active_path):
        raise ValueError("isolated benchmark root overlaps active DataRoot")
    base.mkdir(parents=True, exist_ok=True)
    envelopes = sample(rows)
    data = {mode: {"wall": [], "cpu": [], "files": []} for mode in ("single", "chunk")}
    reference = None
    for attempt in range(rounds):
        for mode in (("single", "chunk") if attempt % 2 == 0 else ("chunk", "single")):
            with tempfile.TemporaryDirectory(dir=base) as temp:
                shadow = Shadow(Path(temp) / "v2-shadow", uid(1))
                shadow.create()
                start = time.perf_counter_ns()
                cpu = time.process_time_ns()
                if mode == "single":
                    for e in envelopes:
                        shadow.record(e)
                else:
                    assert shadow.record_many(envelopes) == (rows, 0)
                data[mode]["cpu"].append((time.process_time_ns() - cpu) / 1e6)
                data[mode]["wall"].append((time.perf_counter_ns() - start) / 1e6)
                data[mode]["files"].append(sum(p.stat().st_size for p in shadow.root.iterdir()))
                proof = _proof(shadow, envelopes)
                if reference is None:
                    reference = proof
                assert proof == reference
    out = {"rows_per_run": rows, "independent_temporary_databases_per_mode": rounds,
           "rss_process_high_water_kib_combined": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
           "semantic_sha256": reference, "tests": {}}
    for mode, results in data.items():
        wall = results["wall"]
        out["tests"][mode] = {
            "wall_ms": {f"p{q}": _p(wall, q) for q in (50, 95, 99)},
            "cpu_ms": {f"p{q}": _p(results["cpu"], q) for q in (50, 95, 99)},
            "mean_rows_per_second": round(rows * 1000 / statistics.mean(wall), 2),
            "largest_combined_closed_shadow_bytes": max(results["files"]),
        }
    return out


def _proof(shadow, envelopes):
    recorded = []
    for e in envelopes:
        expect = (e.raw.sha256, e.raw.byte_length, e.capture_format.value,
                  e.source_profile, e.role.value, e.metadata_sha256)
        got = shadow.locate(e.key)
        assert got == expect
        recorded.append(got)
    return sha256(json.dumps(recorded, separators=(",", ":")).encode("ascii")).hexdigest()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--rounds", type=int, default=100)
    cli.add_argument("--rows", type=int, default=64)
    args = cli.parse_args()
    print(json.dumps(run(rounds=args.rounds, rows=args.rows), indent=2))
