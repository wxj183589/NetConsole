"""Profile the real desktop GET route in-process, using only a fresh synthetic root."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import resource
import statistics
import sys
import tempfile
import time
from contextlib import closing
from collections import Counter
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def profile(site_count: int, samples: int) -> dict[str, object]:
    token = "e04-isolated-desktop-session"
    with tempfile.TemporaryDirectory(prefix="nc-e04-") as root:
        os.environ.pop("NETCONSOLE_RUNTIME_ROOT", None)
        os.environ.update(
            NETCONSOLE_RUNTIME_MODE="test",
            NETCONSOLE_STORAGE_MODE="persistent",
            NETCONSOLE_DATA_ROOT=str(Path(root) / "data"),
            NETCONSOLE_DEV_REAL_DATA="0",
        )
        from netconsole.backend.api.main import DesktopSessionMiddleware
        from netconsole.backend.api.site_storage_router import router
        from netconsole.services.site_storage import SiteApplicationService

        paths = PathResolver(app_root=Path(root) / "app", data_root=Path(root) / "data")
        app = FastAPI()
        app.state.site_application_service = SiteApplicationService(paths)
        app.state.runtime_mode = RuntimeMode.DESKTOP
        app.include_router(router, prefix="/api")
        app.add_middleware(DesktopSessionMiddleware, token=token)
        sites = []
        for i in range(site_count):
            site_id = f"e04-{i:03d}"
            site_dir = paths.sites_dir / site_id
            site_dir.mkdir(parents=True, exist_ok=True)
            (site_dir / "site_meta.json").write_text(
                json.dumps({"line_name": f"Line {i}", "system_type": "rail"}),
                encoding="utf-8",
            )
            sites.append(
                {
                    "site_id": site_id,
                    "relative_path": f"sites/{site_id}",
                    "display_name": f"Test {i:03d}",
                }
            )
        registry = paths.config_dir / "site_registry.json"
        paths.config_dir.mkdir(parents=True, exist_ok=True)
        registry.write_text(
            json.dumps({"schema_version": 2, "sites": sites}), encoding="utf-8"
        )
        active = sites[-1]["site_id"]
        paths.app_config_path.write_text(
            json.dumps({"active_site_id": active, "current_site": active}),
            encoding="utf-8",
        )
        counters: Counter[str] = Counter()
        enabled = False

        def audit(event, args):
            if not enabled:
                return
            if event == "sqlite3.connect":
                counters["sqlite_connections"] += 1
            if event == "open" and isinstance(args[0], str):
                if args[0] == str(registry):
                    counters["registry_opens"] += 1
                if args[0].endswith("/site_meta.json"):
                    counters["site_meta_opens"] += 1

        sys.addaudithook(audit)
        with closing(
            TestClient(
                app,
                base_url="http://127.0.0.1",
                headers={"X-NetConsole-Session": token},
            )
        ) as client:

            def request() -> bytes:
                r = client.get("/api/v1/sites/runtime-context")
                r.raise_for_status()
                return r.content

            enabled = True
            body = request()
            enabled = False
            expected = {
                "active_site_id": active,
                "registry_revision": sha(registry.read_bytes()),
                "sites": [
                    {
                        "site_id": s["site_id"],
                        "display_name": s["display_name"],
                        "active": s["site_id"] == active,
                    }
                    for s in sites
                ],
            }
            assert json.loads(body) == expected
            wall = []
            cpu = []
            for _ in range(samples):
                start, cstart = time.perf_counter_ns(), time.process_time_ns()
                observed = request()
                cpu.append((time.process_time_ns() - cstart) / 1e6)
                wall.append((time.perf_counter_ns() - start) / 1e6)
                assert observed == body

        def quantiles(values):
            ordered = sorted(values)
            return {
                f"p{p}": round(ordered[math.ceil(len(values) * p / 100) - 1], 3)
                for p in (50, 95, 99)
            }

        return {
            "sites": site_count,
            "samples": samples,
            "body_sha256": sha(body),
            "response_bytes": len(body),
            "registry_sha256": expected["registry_revision"],
            "opens_per_request": {
                k: counters[k]
                for k in ("registry_opens", "site_meta_opens", "sqlite_connections")
            },
            "wall_ms": quantiles(wall),
            "cpu_ms": quantiles(cpu),
            "mean_cpu_ms": round(statistics.mean(cpu), 3),
            "process_peak_rss_kib_linux": resource.getrusage(
                resource.RUSAGE_SELF
            ).ru_maxrss,
        }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument(
        "--sites", type=int, default=9, choices=range(1, 129), metavar="1..128"
    )
    p.add_argument(
        "--samples", type=int, default=100, choices=range(100, 501), metavar="100..500"
    )
    args = p.parse_args()
    print(json.dumps(profile(args.sites, args.samples), indent=2))
