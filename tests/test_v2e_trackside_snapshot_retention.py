"""Current trackside business page, real SQLite reads; no network/device/production."""
from __future__ import annotations

import gc
import json
import weakref
from collections import Counter
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from sys import getsizeof
from threading import Barrier, Event
from time import perf_counter_ns, process_time_ns

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.models.api.trackside_ap_business import TracksideApBusinessPageDTO
from netconsole.services.site_manager import SiteManager
from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.models.device import Device
from netconsole.repositories.device_group_repository import DeviceGroupRepository
from netconsole.repositories.device_fact_repository import DeviceFactRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import trackside_ap_export_service as snapshots
from netconsole.services.rail_transit.trackside_ap_business_query_service import TracksideApBusinessQueryService
from netconsole.services.rail_transit.trackside_ap_business_snapshot import TracksideApBusinessSnapshotError


def rows_bytes(entries):
    """Lower bound: Python size of deduplicated row graphs; excludes mappingproxy backing dicts."""
    seen = set()

    def walk(obj):
        if id(obj) in seen:
            return 0
        seen.add(id(obj))
        size = getsizeof(obj)
        if isinstance(obj, Mapping):
            size += sum(walk(k) + walk(v) for k, v in obj.items())
        elif isinstance(obj, (tuple, list)):
            size += sum(walk(v) for v in obj)
        return size

    return sum(walk(snapshot.rows) for snapshot in entries)


def _body(page):
    return page.model_dump(exclude={"snapshot_id", "created_at", "query_ms", "build_ms"})


def _seed_switches(paths, *, ports):
    devices = {}
    for site in ("demo", "other"):
        db = Database(paths.site_db_path(site))
        db.initialize()
        repo = DeviceRepository(db)
        groups = DeviceGroupRepository(db, site)
        station_group = next((group for group in groups.list() if group.name == "车站"), None)
        if station_group is None:
            station_group = groups.create("车站")
        dev = repo.create(Device(name="SW-"+site, station="Station-"+site, group_id=station_group.id,
                                 device_type="SW", device_vendor="H3C", project_phase="phase_1",
                                 work_scope_status="included", primary_address="192.0.2.10"))
        facts = DeviceFactRepository(db)
        devices[site] = (facts, str(dev.device_uuid))
        facts.replace_device_interfaces(str(dev.device_uuid), [
            {"interface_name": f"XGE1/0/{n}", "description": "Trackside AP", "link_status": "UP",
             "port_status": "access", "pvid": "921"} for n in range(1, ports + 1)
        ])
    return devices


def test_same_rows_across_three_retention_policies(tmp_path, monkeypatch):
    # Interleave policies on exactly the same site/revision; never regenerate
    # device UUIDs, acquisition times or fixture rows between arms.
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    query = TracksideApBusinessQueryService(paths)
    devices = _seed_switches(paths, ports=16)
    active_metric = None
    selects = Counter()
    cpu_ms = Counter()
    def traced(original):
        def connect(db, *args, **kwargs):
            connection = original(db, *args, **kwargs)
            if active_metric is not None:
                key = active_metric
                def trace(stmt):
                    if stmt.lstrip().upper().startswith("SELECT"):
                        selects[key] += 1
                connection.set_trace_callback(trace)
            return connection
        return connect
    for name in ("connect", "connect_readonly"):
        monkeypatch.setattr(Database, name, traced(getattr(Database, name)))
    before_put = snapshots._cache_snapshot
    old_build = snapshots._load_trackside_ap_business_snapshot_once
    builds = Counter()
    arm = ""
    stores = {a: {} for a in ("legacy", "narrow", "none")}
    references = {a: [] for a in stores}
    times = {a: {"first": [], "repeat": []} for a in stores}

    def count(*args, **kwargs):
        builds[arm] += 1
        return old_build(*args, **kwargs)

    def store(key, value, previous_key):
        references[arm].append(weakref.ref(value))
        if arm == "legacy":  # original FIFO-64 publication, full revision in the key
            stores[arm][key] = value
            if len(stores[arm]) > 64:
                del stores[arm][next(iter(stores[arm]))]
        elif arm == "narrow":
            before_put(key, value, previous_key)
        # 'none' runs every query against repositories, no retained result.

    monkeypatch.setattr(snapshots, "_load_trackside_ap_business_snapshot_once", count)
    monkeypatch.setattr(snapshots, "_cache_snapshot", store)
    revisions = set()
    calls = 0
    for epoch in range(8):
        facts, uuid = devices["demo"]
        power = f"-{10 + epoch}.00"
        facts.replace_optical_modules(uuid, [
            {"interface_name": "XGE1/0/1", "rx_power": power, "tx_power": "-3.00",
             "updated_at": f"2026-12-17T00:00:{epoch:02d}+00:00"}
        ])
        bodies = []
        for arm in (("legacy", "narrow", "none") if epoch % 2 else ("none", "narrow", "legacy")):
            monkeypatch.setattr(snapshots, "_SNAPSHOT_CACHE", stores[arm])
            for phase in ("first", "repeat"):
                active_metric = (arm, phase)
                start_cpu, start = process_time_ns(), perf_counter_ns()
                page = query.list_rows("demo")
                cpu_ms[active_metric] += (process_time_ns() - start_cpu) / 1e6
                active_metric = None
                times[arm][phase].append(round((perf_counter_ns() - start) / 1e6, 3))
                calls += 1
                assert page.total == 16 and not page.partial_data
                item = next(i for i in page.items if i.interface_name == "XGE1/0/1")
                assert item.switch_rx_power == power
                bodies.append(_body(page))
        assert all(body == bodies[0] for body in bodies)
        revisions.add(page.business_revision)
    assert len(revisions) == 8
    assert builds == {"legacy": 8, "narrow": 8, "none": 16}
    gc.collect()
    retained = {key: sum(ref() is not None for ref in refs) for key, refs in references.items()}
    assert retained == {"legacy": 8, "narrow": 1, "none": 0}
    footprint = {key: rows_bytes(store.values()) for key, store in stores.items()}
    assert footprint["legacy"] > footprint["narrow"] > footprint["none"] == 0
    assert 0 < selects["narrow", "repeat"] == selects["legacy", "repeat"] < selects["none", "repeat"]
    metrics = {a: {p: {"selects": selects[a, p], "process_cpu_ms": round(cpu_ms[a, p], 3)}
                   for p in ("first", "repeat")} for a in stores}
    print("E08", json.dumps({"queries": calls, "builds":dict(builds), "live_snapshots":retained,
                             "row_graph_lower_bound_bytes":footprint, "wall_ms": times, "read_metrics": metrics}, sort_keys=True))
    arm = "narrow"
    monkeypatch.setattr(snapshots, "_SNAPSHOT_CACHE", stores[arm])
    other = query.list_rows("other")
    assert other.business_revision != page.business_revision
    assert other.total == 16 and {i.device_name for i in other.items} == {"SW-other"}
    assert _body(query.list_rows("demo")) == bodies[0]
    with pytest.raises(TracksideApBusinessSnapshotError, match="已更新"):
        query.list_rows("demo", expected_revision=other.business_revision)
    assert len(stores[arm]) == 2
    stores[arm].clear()
    before = builds[arm]
    barrier = Barrier(4)

    def concurrent(_index):
        barrier.wait(10)
        return query.list_rows("demo")

    with ThreadPoolExecutor(max_workers=4) as pool:
        parallel = list(pool.map(concurrent, range(4)))
    assert len({p.snapshot_id for p in parallel}) == 4
    assert all(_body(p) == bodies[0] for p in parallel)
    assert builds[arm] == before + 1 and len(stores[arm]) == 1


def test_final_mixed_revision_must_not_seed_a_later_stable_hit(tmp_path, monkeypatch):
    db = Database(tmp_path / "fixture.sqlite")
    db.initialize()
    repo = DeviceRepository(db)
    store = {}
    monkeypatch.setattr(snapshots, "_SNAPSHOT_CACHE", store)
    states = iter(("1", "2", "2", "2", "2"))
    monkeypatch.setattr(snapshots, "read_trackside_ap_source_revisions", lambda *_a, **_kw: {"r": next(states)})
    observed = []

    def build(*_a, **_kw):
        n = len(observed)
        observed.append(n)
        return snapshots.TracksideApBusinessLoadResult(0, "demo", [{"sample": n}], 0, 0, 0)

    monkeypatch.setattr(snapshots, "_load_trackside_ap_business_snapshot_once", build)
    transient = snapshots.load_trackside_ap_business_snapshot(repo, "demo", 1, max_attempts=1)
    assert transient.rows[0]["sample"] == 0 and not store
    stable = snapshots.load_trackside_ap_business_snapshot(repo, "demo", 2, max_attempts=1)
    repeated = snapshots.load_trackside_ap_business_snapshot(repo, "demo", 3, max_attempts=1)
    assert len(store) == 1 and observed == [0, 1]
    assert stable.rows[0]["sample"] == repeated.rows[0]["sample"] == 1
    assert stable.snapshot_id != repeated.snapshot_id and repeated.generation == 3


def test_late_publisher_cannot_replace_other_revision_or_cross_site(tmp_path, monkeypatch):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    devices = _seed_switches(paths, ports=1)
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(paths.data_root))
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    manager = SiteManager(paths)
    manager.set_current_site_reference("demo")
    app = create_app(RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
                     traffic_service=_NoopAsyncService(), frontend_dist=tmp_path / "missing-frontend")

    def write_power(value):
        f, uuid = devices["demo"]
        f.replace_optical_modules(uuid, [{"interface_name": "XGE1/0/1", "rx_power": value,
                                          "tx_power": "-3.0", "updated_at": "2026-12-17T00:00:00Z"}])

    write_power("-11.0")
    cache, inflight = {}, {}
    monkeypatch.setattr(snapshots, "_SNAPSHOT_CACHE", cache)
    monkeypatch.setattr(snapshots, "_SNAPSHOT_INFLIGHT", inflight)
    original = snapshots._cache_snapshot
    old_waiting, release = Event(), Event()
    receipts = []

    def hold_after_confirmation(key, snapshot, prior):
        receipts.append(weakref.ref(snapshot))
        if snapshot.site_name == "demo" and not old_waiting.is_set():
            old_waiting.set()
            assert release.wait(15)
        original(key, snapshot, prior)

    monkeypatch.setattr(snapshots, "_cache_snapshot", hold_after_confirmation)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        def http_page():
            response = client.get("/api/rail-transit/trackside-ap-business/rows")
            assert response.status_code == 200, response.text
            return TracksideApBusinessPageDTO.model_validate(response.json())

        old = pool.submit(http_page)
        try:
            assert old_waiting.wait(15)
            write_power("-19.0")
            manager.set_current_site_reference("other")
            other = http_page()
            assert other.site_id == "other" and other.total == 1 and other.items[0].device_name == "SW-other"
            manager.set_current_site_reference("demo")
            newer = http_page()
            assert newer.site_id == "demo" and newer.items[0].switch_rx_power == "-19.0"
        finally:
            release.set()
        earlier = old.result(timeout=10)
        assert earlier.items[0].switch_rx_power == "-11.0" and earlier.business_revision != newer.business_revision
        fresh = http_page()
        assert fresh.business_revision == newer.business_revision and _body(fresh) == _body(newer)
    assert len(receipts) == 3 and not inflight and len(cache) == 2
    gc.collect()
    assert receipts[0]() is None and all(ref() is not None for ref in receipts[1:])
