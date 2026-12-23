"""Latency of the two requests the Renderer fires after a trackside update finishes.

Usage: ui_reload_bench.py RUN_DIR [--drop-bench-indexes] [--port N]
Copies RUN_DIR/data, starts the real backend on it, then measures
GET .../rows and GET .../plan/online-status (sequential, then concurrent as the page does).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

HARNESS = Path(__file__).resolve().parent
SRC = str(Path(os.environ.get("NCBENCH_SRC") or HARNESS.parents[3] / "src"))


def vm(pid: int) -> dict[str, int]:
    out = {}
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith(("VmHWM", "VmRSS")):
            out[line.split(":")[0]] = int(line.split()[1])
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir")
    parser.add_argument("--drop-bench-indexes", action="store_true")
    parser.add_argument("--port", type=int, default=8791)
    args = parser.parse_args()
    run_dir = Path(args.run_dir).resolve()
    work = run_dir.parent / "ui-reload-work"
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(run_dir / "data", work / "data")
    db = work / "data" / "sites" / "demo" / "db" / "devices.db"
    if args.drop_bench_indexes:
        conn = sqlite3.connect(db)
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'ncbench_%'").fetchall():
            conn.execute(f"DROP INDEX {name}")
        conn.commit()
        conn.close()
    env = dict(os.environ, NETCONSOLE_DATA_ROOT=str(work / "data"), NETCONSOLE_RUNTIME_MODE="test",
               PYTHONPATH=f"{HARNESS}{os.pathsep}{SRC}")
    server = subprocess.Popen([sys.executable, str(HARNESS / "serve.py"), str(args.port)], env=env, cwd=SRC,
                              stdout=(work / "server.log").open("wb"), stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{args.port}/api/rail-transit/trackside-ap-business"
    result: dict[str, object] = {"run": str(run_dir), "dropped_indexes": args.drop_bench_indexes}
    try:
        client = httpx.Client(timeout=600)
        for _ in range(600):
            try:
                client.get(f"http://127.0.0.1:{args.port}/api/tasks?limit=1")
                break
            except httpx.HTTPError:
                time.sleep(0.2)

        def timed(url: str) -> tuple[float, int, int]:
            started = time.monotonic()
            response = client.get(url)
            return round(time.monotonic() - started, 3), response.status_code, len(response.content)

        result["rows_first"] = timed(f"{base}/rows?page=1&page_size=50")
        body = client.get(f"{base}/rows?page=1&page_size=50").json()
        result["field_bytes"] = dict(sorted(((k, len(json.dumps(v, ensure_ascii=False))) for k, v in body.items()), key=lambda i: -i[1])[:6])
        result["items"] = len(body.get("items") or [])
        result["rows_again"] = timed(f"{base}/rows?page=1&page_size=50")
        result["online_first"] = timed(f"{base}/plan/online-status")
        result["online_again"] = timed(f"{base}/plan/online-status")
        result["rss_after_sequential_kb"] = vm(server.pid)
        # A source change (as after a task) invalidates cached snapshots: bump one LLDP row.
        conn = sqlite3.connect(db)
        conn.create_function("netconsole_fit_ap_serial_identity", 1, lambda value: value)
        conn.execute("UPDATE device_lldp_neighbors SET last_poll_at = last_poll_at WHERE id = (SELECT MIN(id) FROM device_lldp_neighbors)")
        conn.commit()
        conn.close()
        out: dict[str, object] = {}
        threads = [
            threading.Thread(target=lambda: out.__setitem__("rows", timed(f"{base}/rows?page=1&page_size=50"))),
            threading.Thread(target=lambda: out.__setitem__("online", timed(f"{base}/plan/online-status"))),
        ]
        started = time.monotonic()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        out["wall_s"] = round(time.monotonic() - started, 3)
        result["concurrent_after_change"] = out
        result["rss_end_kb"] = vm(server.pid)
    finally:
        server.terminate()
        server.wait(30)
        shutil.rmtree(work, ignore_errors=True)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
