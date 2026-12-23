"""Drive one "trackside AP update" through the real backend + worker and record metrics.

The backend is a real uvicorn process (create_app, SERVER mode); the worker is the
real ``netconsole.background_worker`` subprocess launched by LocalProcessAdapter.
Only the netmiko transport is faked (see fake_device.py).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path

import httpx
from websockets.sync.client import connect as ws_connect

HARNESS = Path(__file__).resolve().parent
REPO_SRC = Path(os.environ.get("NCBENCH_SRC") or HARNESS.parents[3] / "src")
CLK = os.sysconf("SC_CLK_TCK")
TERMINAL = {"completed", "failed", "cancelled", "stopped", "success", "partial_success", "timeout"}


def proc_stat(pid: int) -> dict:
    out = {}
    try:
        status = Path(f"/proc/{pid}/status").read_text()
        for line in status.splitlines():
            if line.startswith(("VmRSS:", "VmHWM:", "Threads:")):
                key, value = line.split(":", 1)
                out[key] = int(value.split()[0])
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()
        out["cpu_s"] = (int(fields[11]) + int(fields[12])) / CLK
        for line in Path(f"/proc/{pid}/io").read_text().splitlines():
            key, value = line.split(":")
            if key in ("read_bytes", "write_bytes", "wchar", "rchar"):
                out[key] = int(value)
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        pass
    return out


def find_workers(parent_pid: int) -> list[int]:
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            cmd = Path(f"/proc/{entry}/cmdline").read_bytes()
            stat = Path(f"/proc/{entry}/stat").read_text().rsplit(") ", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        if b"background_worker" in cmd and int(stat[1]) == parent_pid:
            found.append(int(entry))
    return found


class Sampler(threading.Thread):
    def __init__(self, server_pid: int):
        super().__init__(daemon=True)
        self.server_pid = server_pid
        self.stop = threading.Event()
        self.server = {"peak_rss_kb": 0, "peak_threads": 0}
        self.workers: dict[int, dict] = {}

    def run(self):
        while not self.stop.is_set():
            s = proc_stat(self.server_pid)
            self.server["peak_rss_kb"] = max(self.server["peak_rss_kb"], s.get("VmHWM", 0))
            self.server["peak_threads"] = max(self.server["peak_threads"], s.get("Threads", 0))
            self.server.update({k: s[k] for k in ("cpu_s", "write_bytes", "wchar") if k in s})
            for pid in find_workers(self.server_pid):
                w = self.workers.setdefault(pid, {"peak_rss_kb": 0, "peak_threads": 0, "first_seen": time.time()})
                info = proc_stat(pid)
                w["peak_rss_kb"] = max(w["peak_rss_kb"], info.get("VmHWM", 0))
                w["peak_threads"] = max(w["peak_threads"], info.get("Threads", 0))
                w.update({k: info[k] for k in ("cpu_s", "write_bytes", "wchar", "rchar") if k in info})
                w["last_seen"] = time.time()
            self.stop.wait(0.1)


class WsReader(threading.Thread):
    def __init__(self, url: str):
        super().__init__(daemon=True)
        self.url = url
        self.ready = threading.Event()
        self.stop = threading.Event()
        self.types = Counter()
        self.bytes = 0
        self.ids = Counter()
        self.max_frame = 0

    def run(self):
        with ws_connect(self.url, max_size=None, open_timeout=30) as ws:
            while not self.stop.is_set():
                try:
                    frame = ws.recv(timeout=0.5)
                except TimeoutError:
                    continue
                except Exception:
                    return
                size = len(frame.encode("utf-8"))
                self.bytes += size
                self.max_frame = max(self.max_frame, size)
                data = json.loads(frame)
                kind = data.get("type")
                self.types[kind] += 1
                if data.get("id"):
                    self.ids[data["id"]] += 1
                self.ready.set()


def wait_port(port: int, deadline: float) -> None:
    while time.time() < deadline:
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise RuntimeError("server did not start")


def du(path: Path, pattern: str = "*") -> tuple[int, int]:
    count = size = 0
    if path.exists():
        for item in path.rglob(pattern):
            if item.is_file():
                count += 1
                size += item.stat().st_size
    return count, size


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--concurrency", type=int, default=20)
    ap.add_argument("--label", default="run")
    ap.add_argument("--env", action="append", default=[])
    ap.add_argument("--timeout", type=float, default=1800)
    ap.add_argument("--cancel-after", type=float, default=0)
    ap.add_argument("--cancel-on-progress", type=int, default=0,
                    help="cancel once this many AP results have been reported")
    ap.add_argument("--fresh-copy", action="store_true", help="run on a copy of the seeded data root")
    ap.add_argument("--src", default=str(REPO_SRC), help="product source tree (experiments use a patched copy)")
    ap.add_argument("--reuse", default="", help="run again on an existing run-<label> directory")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    seed_data = root / "data"
    if args.reuse:
        run_root = root / f"run-{args.reuse}"
    elif args.fresh_copy:
        run_root = root / f"run-{args.label}"
        shutil.rmtree(run_root, ignore_errors=True)
        shutil.copytree(seed_data, run_root / "data")
    else:
        run_root = root
    data_root = run_root / "data"
    stats_dir = run_root / f"stats-{args.label}"
    shutil.rmtree(stats_dir, ignore_errors=True)

    env = dict(os.environ)
    env.update({
        "NETCONSOLE_DATA_ROOT": str(data_root),
        "NC_FAKE_SITE": str(root / "site_model.json"),
        "NC_FAKE_STATS": str(stats_dir),
        "PYTHONPATH": f"{HARNESS}{os.pathsep}{args.src}",
    })
    env["NETCONSOLE_RUNTIME_MODE"] = "test"  # accept a synthetic data root
    for item in args.env:
        key, value = item.split("=", 1)
        env[key] = value

    log_path = run_root / f"server-{args.label}.log"
    server = subprocess.Popen([sys.executable, str(HARNESS / "serve.py"), str(args.port)],
                              env=env, cwd=args.src, stdout=log_path.open("wb"),
                              stderr=subprocess.STDOUT)
    result: dict = {"label": args.label, "concurrency": args.concurrency, "env": args.env}
    try:
        wait_port(args.port, time.time() + 120)
        base = f"http://127.0.0.1:{args.port}"
        reader = WsReader(f"ws://127.0.0.1:{args.port}/ws/tasks?snapshot=metadata-v1")
        reader.start()
        reader.ready.wait(30)
        sampler = Sampler(server.pid)
        sampler.start()
        client = httpx.Client(base_url=base, timeout=60)
        before = client.get("/api/rail-transit/trackside-ap-business/concurrency").status_code
        started = time.time()
        response = client.post("/api/rail-transit/trackside-ap-business/update",
                               json={"concurrency": args.concurrency})
        result["start_status"] = response.status_code
        if response.status_code != 202:
            result["start_body"] = response.text[:2000]
            result["concurrency_get"] = before
            print(json.dumps(result, ensure_ascii=False, indent=1))
            return 1
        task = response.json()
        task_id = task.get("task_id") or task.get("id")
        result["task_id"] = task_id
        rest_latency = []
        cancel_info: dict = {}
        status = task.get("status")
        while time.time() - started < args.timeout:
            if args.cancel_after and not cancel_info and time.time() - started >= args.cancel_after:
                t0 = time.time()
                r = client.post(f"/api/rail-transit/trackside-ap-business/tasks/{task_id}/cancel")
                cancel_info = {"at_s": round(t0 - started, 2), "status": r.status_code,
                               "latency_s": round(time.time() - t0, 3)}
            t0 = time.time()
            current = client.get(f"/api/rail-transit/trackside-ap-business/tasks/{task_id}").json()
            rest_latency.append(time.time() - t0)
            status = str(current.get("status") or "").lower()
            if args.cancel_on_progress and not cancel_info:
                done = client.get(f"/api/tasks/{task_id}").json().get("current") or 0
                if isinstance(done, (int, float)) and done >= args.cancel_on_progress:
                    t0 = time.time()
                    r = client.post(f"/api/rail-transit/trackside-ap-business/tasks/{task_id}/cancel")
                    cancel_info = {"at_s": round(t0 - started, 2), "at_progress": done,
                                   "status": r.status_code, "latency_s": round(time.time() - t0, 3)}
            if status in TERMINAL:
                break
            time.sleep(1.0 if not args.cancel_on_progress else 0.2)
        result["wall_s"] = round(time.time() - started, 2)
        result["status"] = status
        result["cancel"] = cancel_info
        result["rest_get_ms_max"] = round(max(rest_latency or [0]) * 1000, 1)
        result["final_message"] = str(current.get("message") or "")[:300]
        time.sleep(3)
        reader.stop.set()
        sampler.stop.set()
        sampler.join(5)
        reader.join(5)
        result["ws"] = {"frames": dict(reader.types), "bytes": reader.bytes, "max_frame": reader.max_frame,
                        "distinct_event_ids": len(reader.ids),
                        "duplicated_event_frames": sum(c - 1 for c in reader.ids.values() if c > 1)}
        result["server"] = sampler.server
        result["workers"] = list(sampler.workers.values())
    finally:
        server.terminate()
        try:
            server.wait(30)
        except subprocess.TimeoutExpired:
            server.kill()

    site_dir = data_root / "sites" / "demo"
    result["artifacts"] = {}
    result["raw"] = {}
    for name in ("files/rail_transit/trackside_ap/raw", "raw"):
        for candidate in data_root.rglob(name):
            if candidate.is_dir():
                count, size = du(candidate)
                result["raw"][str(candidate.relative_to(data_root))] = {"files": count, "bytes": size}
    for name, path in {"site_dir": site_dir, "data_root": data_root}.items():
        count, size = du(path)
        result["artifacts"][name] = {"files": count, "bytes": size}
    for db in data_root.rglob("*.db"):
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            entry = {"bytes": db.stat().st_size}
            if "task_events" in tables:
                entry["task_events_by_type"] = dict(conn.execute(
                    "SELECT event_type, COUNT(*) FROM task_events WHERE task_id=? GROUP BY event_type",
                    (result.get("task_id"),)).fetchall())
                phases = {}
                for etype, etime, payload in conn.execute(
                        "SELECT event_type, event_time, payload_json FROM task_events WHERE task_id=? ORDER BY sequence",
                        (result.get("task_id"),)):
                    data = json.loads(payload or "{}")
                    stage = str(data.get("stage") or etype)
                    sub = str(data.get("event") or "")
                    key = f"{stage}|{sub}" if sub else stage
                    slot = phases.setdefault(key, [etime, etime, 0])
                    slot[1] = etime
                    slot[2] += 1
                entry["phases"] = phases
                entry["task_event_payload_bytes"] = conn.execute(
                    "SELECT COALESCE(SUM(LENGTH(payload_json)),0) FROM task_events WHERE task_id=?",
                    (result.get("task_id"),)).fetchone()[0]
            if "ac_fit_ap_optical" in tables:
                entry["fit_ap_optical_rows"] = conn.execute("SELECT COUNT(*) FROM ac_fit_ap_optical").fetchone()[0]
                entry["fit_ap_optical_success"] = conn.execute(
                    "SELECT COUNT(*) FROM ac_fit_ap_optical WHERE status='success'").fetchone()[0]
            result["artifacts"].setdefault("dbs", {})[str(db.relative_to(data_root))] = entry
        finally:
            conn.close()
    fake = []
    for stats in stats_dir.glob("fake-*.json"):
        payload = json.loads(stats.read_text())
        fake.append({k: v for k, v in payload.items() if k != "events"})
    result["fake"] = fake
    (run_root / f"result-{args.label}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
