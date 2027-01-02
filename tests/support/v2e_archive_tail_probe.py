"""Opt-in only: run the E02 HTTP benchmark with -p tests.support.v2e_archive_tail_probe -s."""

import gc
import json
import time
from collections import defaultdict
from functools import wraps
import httpx

rows = defaultdict(list)
active = False
gcstart = {}
collections = []


def mark(phase, info):
    gen = info["generation"]
    if phase == "start":
        gcstart[gen] = time.perf_counter_ns()
    elif gen in gcstart:
        ms = (time.perf_counter_ns() - gcstart.pop(gen)) / 1e6
        if active:
            collections.append((gen, round(ms, 3)))


old = httpx.AsyncClient.get


@wraps(old)
async def get(self, *a, **kw):
    global active
    if not a or not a[0].endswith("/history-v2/archive"):
        return await old(self, *a, **kw)
    collections.clear()
    active = True
    st = time.perf_counter_ns()
    c = time.process_time_ns()
    try:
        r = await old(self, *a, **kw)
    finally:
        wall = (time.perf_counter_ns() - st) / 1e6
        cpu = (time.process_time_ns() - c) / 1e6
        active = False
    body = r.json()
    h = 24 if dict(kw["params"])["end_time"].startswith("2026-01-02") else 72
    rows[str(h) + "h_" + body["cache"]].append(
        {"wall_ms": round(wall, 3), "cpu_ms": round(cpu, 3), "gc": list(collections)}
    )
    return r


def pytest_configure(config):
    gc.callbacks.append(mark)
    httpx.AsyncClient.get = get


def pytest_unconfigure(config):
    httpx.AsyncClient.get = old
    gc.callbacks.remove(mark)
    agg = {}
    for key, allrows in rows.items():
        # fixture warmup (first) and separate phase-instrumentation query (last) excluded.
        if len(allrows) != 102:
            continue
        seq = allrows[1:-1]
        top = sorted(seq, key=lambda r: r["wall_ms"], reverse=True)[:3]
        agg[key] = {
            "n": len(seq),
            "top_slowest_three": top,
            "wall_p99_ms": sorted(r["wall_ms"] for r in seq)[98],
            "cpu_p99_ms": sorted(r["cpu_ms"] for r in seq)[98],
            "requests_overlapping_generation_2": sum(
                any(g == 2 for g, _ms in r["gc"]) for r in seq
            ),
        }
    if agg:
        print("E02_TAIL " + json.dumps(agg, sort_keys=True))
