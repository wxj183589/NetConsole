"""Linux cloud microbenchmark of the actual product ASGI app, with synthetic authorities."""

import hashlib
import json
import os
import platform
import subprocess
import tempfile
import time
from uuid import UUID
from pathlib import Path

# The parent process supplies only TEST locations; no database or field I/O elsewhere.
from netconsole.core.runtime_environment import repository_workspace_root
from netconsole.core.test_storage import safe_path


def uid(n):
    return str(UUID(int=n))


def main() -> None:
    if (
        platform.system() != "Linux"
        or os.environ.get("NETCONSOLE_RUNTIME_MODE") != "test"
        or os.environ.get("NETCONSOLE_ALLOW_PRODUCTION_WRITE") != "0"
    ):
        raise SystemExit(
            "Explicit isolated Linux TEST and production write denial required"
        )
    import resource

    wd = Path(__file__).resolve().parents[2]
    base = safe_path(
        repository_workspace_root(wd) / "test-data/NetConsole/_runs/v2c/c00-benchmark"
    )
    base.mkdir(parents=True, exist_ok=True)
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=wd, text=True
    ).strip()
    with tempfile.TemporaryDirectory(dir=base) as td:
        temp = Path(td)
        active = temp / "product-active"
        shadowpath = temp / "v2-shadow"
        site = str(UUID(int=1))
        os.environ.update(
            NETCONSOLE_RUNTIME_MODE="test",
            NETCONSOLE_DATA_ROOT=str(active),
            NETCONSOLE_V2_REPOSITORY_ROOT=str(shadowpath),
            NETCONSOLE_V2_SITE_UUID=site,
            NETCONSOLE_ALLOW_PRODUCTION_WRITE="0",
        )
        from netconsole.repositories.v2_shadow import Shadow, FactKind
        from netconsole.core.v2_identity_contract import (
            ObservationKey,
            ObservationEnvelope,
            CaptureFormat,
            RawObject,
            StreamKey,
            TargetRole,
            LocalDeviceBinding,
            DeviceKey,
            BatchKey,
        )
        import fastapi
        from fastapi.testclient import TestClient
        from netconsole.backend.api.v2_isolated_repository import create_isolated_v2_app

        sh = Shadow(shadowpath, site)
        sh.create()
        stream = StreamKey(*(uid(n) for n in (1, 2, 3, 4)))
        src = b'{"rtt":null}'
        obs = ObservationKey(stream, 17)
        sh.record(
            ObservationEnvelope(
                obs,
                RawObject.from_bytes(site, src),
                CaptureFormat.HISTORICAL_JSON,
                "legacy.quickping",
                TargetRole.BACKUP,
                "f" * 64,
            )
        )
        sh.register_binding(
            LocalDeviceBinding(uid(7), 50, DeviceKey(site, uid(9)), uid(8), "static")
        )
        sh.receipt(BatchKey(stream, 17, 19), "persisted", "b" * 64)
        sh.fact(obs, FactKind.STATE, uid(9), "p.v1", {"state": None, "value": 0})
        sh.rebuild_current()
        rooturl = "/api/v2/sites/" + site
        ids = "/".join(uid(n) for n in (2, 3, 4))
        routes = {
            "domains": "/repository",
            "catalog": "/observations/" + ids + "/17",
            "static": f"/bindings/{uid(7)}/{uid(8)}/static/50",
            "tasks": "/streams/" + ids + "/batches/17/19/receipts",
            "dynamic": "/streams/" + ids + f"/current/state/{uid(9)}/p.v1",
        }
        out = {
            "git": commit,
            "env": platform.platform(),
            "python": platform.python_version(),
            "fastapi": fastapi.__version__,
            "scope": "single warm synthetic ASGI TestClient; not TCP/Windows/field/disk cold. Startup excludes Python imports; RSS includes Python imports/fixture.",
        }
        start = time.perf_counter_ns()
        app = create_isolated_v2_app()
        with TestClient(app) as client:
            out["factory_lifespan_ms"] = round(
                (time.perf_counter_ns() - start) / 1e6, 3
            )
            for name, route in routes.items():
                expected = client.get(rooturl + route)
                expected.raise_for_status()
                times = []
                cp = time.process_time_ns()
                for i in range(120):
                    t = time.perf_counter_ns()
                    resp = client.get(rooturl + route)
                    times.append((time.perf_counter_ns() - t) / 1e6)
                    assert resp.content == expected.content and resp.status_code == 200
                cpu = (time.process_time_ns() - cp) / 1e6
                srt = sorted(times)
                out[name] = {
                    "samples": 120,
                    "P50_ms": round(srt[59], 3),
                    "P95_ms": round(srt[113], 3),
                    "P99_ms": round(srt[118], 3),
                    "req_per_s": round(120 * 1000 / sum(times), 1),
                    "process_cpu_ms": round(cpu, 2),
                    "response_bytes": len(resp.content),
                    "sha256": hashlib.sha256(resp.content).hexdigest(),
                }
        out["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        out["shadow_file_bytes"] = sum(
            p.stat().st_size for p in shadowpath.iterdir() if p.is_file()
        )
        print("V2_PRODUCT_READER_BENCHMARK " + json.dumps(out, sort_keys=True))


if __name__ == "__main__":
    main()
