"""E05: exact time-windowed switch optical history through the product ASGI route."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import socket
import sys
import time
import subprocess
from types import ModuleType

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from fastapi.testclient import TestClient
import pytest

from netconsole.backend.api.main import create_app
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.models.device import Device
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.repositories.device_fact_repository import DeviceFactRepository


def test_optical_window_http(tmp_path, monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("isolated optical profile must not use a network")

    for name in ("bind", "connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(tmp_path / "runtime"))
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    paths = PathResolver(
        app_root=Path(__file__).parents[1], data_root=tmp_path / "runtime"
    )
    db = Database(paths.site_db_path("demo"))
    db.initialize()
    device = DeviceRepository(db).create(
        Device(
            name="TEST optical switch",
            primary_address="192.0.2.42",
            device_type="SW",
            device_vendor="H3C",
        )
    )
    client = TestClient(create_app(RuntimeMode.TEST, paths=paths))
    endpoint = f"/api/device-management/devices/{device.device_uuid}/history"
    stamp = "2026-07-19T10:00:00+00:00"
    # Exact same instant with explicit offset; blank collected_at falls back to changed_at.
    times = [
        stamp,
        "2026-07-19T18:00:00+08:00",
        "",
        "not-a-clock",
        "2026-07-20T00:00:00Z",
    ]
    profile = os.environ.get("NETCONSOLE_E05_BENCHMARK") == "1"
    # The paired Linux study loads only the COUNT method from one of two
    # fixed local commits. No external code, dynamic revision or fetch.
    if profile:
        arm = os.getenv("NETCONSOLE_E05_ARM", "baseline")
        commit = {
            "baseline": "982fa3aa472595644d81ef2de716168a06541796",
            "candidate": "89c64af30cb81e42d2331d14f5c0c01847e2e550",
        }[arm]
        pinned = ModuleType("_e05_pinned_device_facts")
        source = subprocess.check_output(
            [
                "git",
                "show",
                commit + ":src/netconsole/repositories/device_fact_repository.py",
            ],
            cwd=Path(__file__).resolve().parents[1],
        )
        exec(compile(source, "<pinned E05 method>", "exec"), pinned.__dict__)
        monkeypatch.setattr(
            DeviceFactRepository,
            "count_object_history",
            pinned.DeviceFactRepository.count_object_history,
        )
    groups = 1200 if profile else 24
    expected_ids = []
    with db.connect() as conn:
        for i in range(groups):
            for j, (site, dev, iface) in enumerate(
                (
                    (
                        "demo",
                        device.device_uuid,
                        "GE1/0/1" if i % 2 else "  GigabitEthernet1/0/1 ",
                    ),
                    ("demo", device.device_uuid, "GE1/0/2"),
                    ("sibling", device.device_uuid, "GE1/0/1"),
                    ("demo", "synthetic-other-device", "GE1/0/1"),
                )
            ):
                cursor = conn.execute(
                    "INSERT INTO device_optical_modules_history "
                    "(site_id,device_uuid,interface_name,created_at,changed_at,collected_at,"
                    "rx_power,tx_power,temperature,collect_run_uuid,raw_log_path) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        site,
                        dev,
                        iface,
                        stamp,
                        stamp,
                        times[i % 5],
                        None if i % 3 else "-21.5",
                        "0" if i % 2 else None,
                        str(20 + i % 12),
                        f"sample-{i}",
                        f"raw/synthetic-{j}-{i}",
                    ),
                )
                if not j and i % 5 < 3:
                    expected_ids.append(cursor.lastrowid)
    expected_ids.reverse()
    params = {
        "kind": "optical",
        "object_name": "GE1/0/1",
        "page_size": 25,
        "start_time": stamp,
        "end_time": stamp,
    }
    digests = []
    for page, begin in [(1, 0), (99999, (len(expected_ids) - 1) // 25 * 25)]:
        r = client.get(endpoint, params={**params, "page": page})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["total"] == len(expected_ids)
        assert [row["id"] for row in body["items"]] == expected_ids[begin : begin + 25]
        digests.append(hashlib.sha256(r.content).hexdigest())
    empty = client.get(endpoint, params={**params, "object_name": "GE9/9/9"})
    assert empty.status_code == 200 and empty.json()["total"] == 0
    # An ordinary interval includes the next-day records (but not invalid clocks);
    # null values, provenance, tie order and the whole serialized page are hashed.
    interval = {**params, "end_time": "2026-07-20T00:00:00Z"}
    full = hashlib.sha256()
    all_ids = []
    page = 1
    while True:
        result = client.get(endpoint, params={**interval, "page": page})
        assert result.status_code == 200
        window = result.json()
        full.update(len(result.content).to_bytes(8, "big") + result.content)
        all_ids.extend(row["id"] for row in window["items"])
        if page == window["total_pages"]:
            break
        page += 1
    expected_next_day = [4 * i + 1 for i in reversed(range(groups)) if i % 5 == 4]
    assert window["total"] == len(all_ids)
    assert all_ids == expected_next_day + expected_ids
    facts = DeviceFactRepository(db)
    # Historical repository alias and other kinds retain their separate Recent10 semantics.
    expected_recent = sum(i % 5 < 3 for i in range(max(0, groups - 10), groups))
    assert (
        facts.count_object_history(
            "optical_module",
            device.device_uuid,
            "GE1/0/1",
            start_time=stamp,
            end_time=stamp,
        )
        == expected_recent
    )
    assert (
        facts.count_object_history("optical", device.device_uuid, "GE1/0/1") == groups
    )
    wrong_site = client.get(endpoint, params={**params, "expected_site_id": "sibling"})
    assert wrong_site.status_code == 409
    if not profile:
        return
    assert (
        full.hexdigest()
        == "2d0a785a35edd791e1afc7a6b8d10e5f3339991c9fcfe16f39bff47f5647fd8d"
    )
    assert digests == [
        "b072ae599d794d495f159df04f554dda8e21056174c19f496e0bf194e535b091",
        "144290796eeb5bcd53acb5b8cf60396cf753699e9ba5a1ef26e44e7e0d7d848a",
    ]
    # Record plans once outside the timed loop, after identical warmup.
    trace = []
    opened = []
    with monkeypatch.context() as m:
        for method in ("connect_readonly", "connect"):

            def traced(database, _original=getattr(Database, method), _kind=method):
                conn = _original(database)
                opened.append(_kind)
                conn.set_trace_callback(trace.append)
                return conn

            m.setattr(Database, method, traced)
        assert client.get(endpoint, params=params).status_code == 200
    selects = [q for q in trace if q.lstrip().upper().startswith(("WITH ", "SELECT "))]
    targeted = [q for q in selects if "device_optical_modules_history" in q]
    assert len(targeted) == 2
    with db.connect_readonly() as conn:
        plans = [
            [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + q)] for q in targeted
        ]
        vm100 = []
        for sql in targeted:
            ticks = []
            conn.set_progress_handler(lambda: (ticks.append(None), 0)[1], 100)
            try:
                conn.execute(sql).fetchall()
            finally:
                conn.set_progress_handler(None, 0)
            vm100.append(len(ticks))

    def quant(samples):
        ordered = sorted(samples)
        return [
            round(ordered[math.ceil(len(samples) * p) - 1], 3)
            for p in (0.5, 0.95, 0.99)
        ]

    def io():
        if sys.platform != "linux":
            return {}
        return {
            k: int(v)
            for k, v in (
                line.split(": ")
                for line in Path("/proc/self/io").read_text().splitlines()
            )
            if k in {"read_bytes", "write_bytes", "rchar", "wchar"}
        }

    before = io()
    wall, cpu = [], []
    for _ in range(100):
        t, c = time.perf_counter(), time.process_time()
        r = client.get(endpoint, params=params)
        wall.append((time.perf_counter() - t) * 1000)
        cpu.append((time.process_time() - c) * 1000)
        assert hashlib.sha256(r.content).hexdigest() == digests[0]
    after = io()
    import resource

    print(
        "E05="
        + json.dumps(
            {
                "rows": 4 * groups,
                "total": len(expected_ids),
                "digests": digests,
                "http_bytes": len(r.content),
                "wall_ms": quant(wall),
                "cpu_ms": quant(cpu),
                "requests_s": round(100000 / sum(wall), 3),
                "process_peak_rss_kib": resource.getrusage(
                    resource.RUSAGE_SELF
                ).ru_maxrss,
                "all_interval_pages_sha256": full.hexdigest(),
                "all_interval_rows": len(all_ids),
                "db_bytes": db.path.stat().st_size,
                "io_counter_deltas": {k: after[k] - v for k, v in before.items()},
                "vm_steps_x100": vm100,
                "db_opens": opened,
                "business_selects_on_traced_connections": len(selects),
                "history_selects": len(targeted),
                "plans": plans,
            }
        )
    )
