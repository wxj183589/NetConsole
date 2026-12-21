"""Synthetic actual ASGI requests for a restored, opt-in request-age candidate."""
from __future__ import annotations

import gc
import hashlib
import json
import os
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from math import ceil
from pathlib import Path
from time import perf_counter_ns, process_time_ns
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit import web_application_service as web
from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.models.api.rail_ap_design import DesignData
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.ap_design_repository import ApDesignRepository
from netconsole.services import trackside_ap_export_service as snapshots
from netconsole.services.rail_transit import trackside_ap_runtime_snapshot as runtime
from netconsole.services.site_manager import SiteManager
from tests.test_rail_ap_design_repository import _publish, point
from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService
from tests.test_trackside_ap_web import _seed_effective_trackside_scope, _stable_station_id

PATH = "/api/rail-transit/trackside-ap-business/plan/online-status"
FIRST = datetime(2026, 7, 30, 3, 31, 25, tzinfo=timezone.utc)
PROBE = "NETCONSOLE_E_RESTORED_PROBE"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("NETCONSOLE_RUNTIME_MODE", "test")
    monkeypatch.setenv("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "0")
    monkeypatch.setenv("NETCONSOLE_COLLECTION_MODE", "disabled")
    monkeypatch.delenv("NETCONSOLE_DEV_REAL_DATA", raising=False)
    # Windows must be able to remove both site DBs as soon as the app exits,
    # without depending on the timing of the cyclic collector.
    isolate_handles = os.name == "nt" and not os.environ.get(PROBE)
    restore_gc = isolate_handles and gc.isenabled()
    if isolate_handles:
        gc.disable()
    try:
        with tempfile.TemporaryDirectory(prefix="request-age-", dir=tmp_path) as temporary:
            root = Path(temporary)
            monkeypatch.setenv("NETCONSOLE_DATA_ROOT", str(root))
            yield PathResolver(app_root=root, data_root=root)
    finally:
        if restore_gc:
            gc.enable()


@pytest.mark.parametrize(("mode", "override"), [
    (RuntimeMode.SERVER, None),
    (RuntimeMode.TEST, ("NETCONSOLE_ALLOW_PRODUCTION_WRITE", "1")),
    (RuntimeMode.TEST, ("NETCONSOLE_COLLECTION_MODE", "standard")),
    (RuntimeMode.TEST, ("NETCONSOLE_RUNTIME_MODE", "desktop")),
])
def test_policy_does_not_allow_non_isolated_apps(isolated, monkeypatch, mode, override):
    if override is not None:
        monkeypatch.setenv(*override)
    with pytest.raises(ValueError, match="isolated TEST"):
        create_app(mode, paths=isolated, trackside_online_age_clock=lambda: FIRST)


def test_persistent_marker_is_not_allowed_under_the_test_tree(isolated):
    isolated.runtime_mode_path.write_text('{"mode":"production"}', encoding="utf-8")
    with pytest.raises(ValueError, match="isolated TEST DataRoot"):
        create_app(RuntimeMode.TEST, paths=isolated, trackside_online_age_clock=lambda: FIRST)


@pytest.mark.parametrize(("raw", "expected"), [
    ("", None), ("invalid source stamp", None), ("2026-07-30T03:31:26Z", 0),
    ("2026-07-30T11:30:25+08:00", 60), ("2026-07-30T03:30:25", 60),
])
def test_preserves_source_clock_compatibility(raw, expected):
    assert runtime.fit_ap_snapshot_age_seconds(FIRST, raw) == expected


def _seed(paths, site, projects, per_station):
    paths.ensure_site_dirs(site)
    database = Database(paths.site_db_path(site))
    database.initialize()
    names = [f"Fixture {site} station {index:02d}" for index in range(1, projects + 1)]
    entries = [(name, per_station, per_station, per_station - 1, "") for name in names]
    _seed_effective_trackside_scope(AcRepository(database), entries, site_id=site, numbered_display=False)
    design = ApDesignRepository(database)
    known = {}
    for index, name in enumerate(names, 1):
        station = f"design-{index}"
        data = DesignData(
            stations=[{"id": station, "station_uid": _stable_station_id(f"station-node-{index}"), "name": name}],
            points=[point(str(uuid4()), code=f"X-{index}-{i}", mileage=1000 + i,
                          station_id=station, owner_station_id=station) for i in range(index)],
        )
        draft = design.create_project(f"Fixture {site}-{index:02d}", data)
        published = _publish(design, design.save(draft.project.id, draft.version.id, 0, data))
        known[published.project.id] = index
    return known


def _canon(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()


def _source_digest(paths):
    rows = AcRepository(Database(paths.site_db_path("bench-a"))).list_all_fit_ap_resources_with_metadata()
    return hashlib.sha256(_canon(rows)).hexdigest()


def _body(payload):
    return _canon({k: v for k, v in payload.items() if k not in {
        "cache_hit", "generated_at", "snapshot_age_seconds",
    }})


def _instrument(monkeypatch, counts, paths):
    def tracked(target, name, counter):
        original = getattr(target, name)

        def invoke(*args, **kwargs):
            counts[counter] += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(target, name, invoke)

    tracked(web.RailTransitWebApplicationService, "_trackside_online_revision", "revision")
    tracked(web, "load_trackside_ap_business_snapshot", "snapshot")
    tracked(snapshots, "_load_trackside_ap_business_snapshot_once", "build")
    monitored = {paths.site_db_path(site).resolve() for site in ("bench-a", "bench-b")}

    def observe(connect):
        def opener(database, *args, **kwargs):
            connection = connect(database, *args, **kwargs)
            if database.path.resolve() in monitored:
                counts["db_open"] += 1
                connection.set_trace_callback(lambda _statement: counts.update(("sql",)))
            return connection
        return opener

    for name in ("connect", "connect_readonly"):
        monkeypatch.setattr(Database, name, observe(getattr(Database, name)))


def _space(paths):
    size = sum(file.stat().st_size for file in paths.data_root.rglob("*") if file.is_file())
    assert size <= 80 * 1024 * 1024
    return size


@pytest.mark.parametrize("enabled", [False, True])
def test_actual_api_age_and_work_count(isolated, monkeypatch, enabled):
    requested = os.environ.get(PROBE, "")
    if requested and requested != ("candidate" if enabled else "control"):
        pytest.skip(f"explicit {requested} arm")
    benchmark = requested in {"candidate", "control"}
    if not benchmark and not enabled:
        pytest.skip("legacy age is a measured baseline, not a normal-suite correctness contract")
    projects, ap_count = (10, 12) if benchmark else (1, 5)
    repetitions = 40 if benchmark else 2

    class BuildClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return FIRST.astimezone(tz) if tz is not None else FIRST.replace(tzinfo=None)

    monkeypatch.setattr(runtime, "datetime", BuildClock)
    full_cache = {}
    monkeypatch.setattr(snapshots, "_SNAPSHOT_CACHE", full_cache)
    with monkeypatch.context() as seed_clock:
        seed_clock.setattr(AcRepository, "_now", staticmethod(lambda: (FIRST - timedelta(seconds=60)).isoformat()))
        projects_a = _seed(isolated, "bench-a", projects, ap_count)
        seed_clock.setattr(AcRepository, "_now", staticmethod(lambda: (FIRST + timedelta(hours=2)).isoformat()))
        _seed(isolated, "bench-b", 1, 2)
    SiteManager(isolated).set_current_site_reference("bench-a")
    peak = _space(isolated)
    current = FIRST
    app = create_app(
        RuntimeMode.TEST, paths=isolated,
        agent_service=_NoopAsyncService(), traffic_service=_NoopAsyncService(),
        frontend_dist=isolated.data_root / "missing-frontend",
        **({"trackside_online_age_clock": lambda: current} if enabled else {}),
    )
    app.state.feature_gate.features["capability.trackside_ap.plan"] = {
        "visible": True, "enabled": True, "client_package": True, "internal_only": False,
    }
    service = app.state.rail_transit_web_application_service
    counts = Counter()
    _instrument(monkeypatch, counts, isolated)
    evidence = {}
    with TestClient(app) as client:
        def get(project=""):
            response = client.get(PATH, params={"project_id": project} if project else None)
            assert response.status_code == 200, response.text
            return response.json()

        def phase(label, scopes):
            counts.clear()
            times, results = [], []
            cpu = process_time_ns()
            for project in scopes:
                begin = perf_counter_ns()
                results.append(get(project))
                times.append((perf_counter_ns() - begin) / 1e6)
            elapsed_cpu = (process_time_ns() - cpu) / 1e6
            times.sort()
            evidence[label] = {
                "requests": len(times),
                "wall_ms": {f"p{p}": round(times[ceil(p * len(times) / 100) - 1], 3) for p in (50, 95, 99)},
                "process_cpu_ms": round(elapsed_cpu, 3),
                "counts": {key: counts[key] for key in ("revision", "snapshot", "build", "db_open", "sql")},
                "dto_hits": sum(item["cache_hit"] for item in results),
                "retained_dtos": len(service._trackside_online_cache),
                "retained_snapshots": len(full_cache),
            }
            return results

        source = _source_digest(isolated)
        first, = phase("cold", [""])
        assert first["planned_ap_count"] == projects * ap_count and first["snapshot_age_seconds"] == 60
        warm = phase("warm", [""] * repetitions)
        assert all(_body(item) == _body(first) and item["cache_hit"] for item in warm)
        assert evidence["warm"]["counts"]["snapshot"] == evidence["warm"]["counts"]["build"] == 0
        varied = phase("published_scopes", list(projects_a))
        assert [item["planned_ap_count"] for item in varied] == list(projects_a.values())
        assert [_body(item) for item in phase("revisit_scopes", list(reversed(projects_a)))] == [
            _body(item) for item in reversed(varied)
        ]
        current += timedelta(hours=1)
        outer, = phase("aged_outer", [""])
        assert outer["cache_hit"] is True and outer["generated_at"] == first["generated_at"]
        assert outer["snapshot_age_seconds"] == (3660 if enabled else 60)
        assert service._trackside_online_cache[("bench-a", "")][1].snapshot_age_seconds == 60
        service.invalidate_trackside_ap_runtime_views("bench-a")  # only this TEST DTO
        inner, = phase("aged_inner", [""])
        assert inner["cache_hit"] is False and inner["snapshot_age_seconds"] == (3660 if enabled else 60)
        assert evidence["aged_inner"]["counts"]["snapshot"] == 1
        assert evidence["aged_inner"]["counts"]["build"] == 0
        assert first["fit_ap_collected_at"] == inner["fit_ap_collected_at"] == outer["fit_ap_collected_at"]
        assert first["revision"] == inner["revision"] == outer["revision"]
        assert _body(first) == _body(inner) == _body(outer)
        assert all(snapshot.scope.runtime_snapshot.snapshot_age_seconds == 60
                   for snapshot in full_cache.values())

        SiteManager(isolated).set_current_site_reference("bench-b")
        other, = phase("switch_b_future", [""])
        assert other["snapshot_age_seconds"] == 0 and other["planned_ap_count"] == 2
        assert first["fit_ap_collected_at"] != other["fit_ap_collected_at"]
        SiteManager(isolated).set_current_site_reference("bench-a")
        again, = phase("switch_a", [""])
        assert again["cache_hit"] is True and _body(again) == _body(first)
        peak = max(peak, _space(isolated))
        assert source == _source_digest(isolated)

        if not benchmark:
            SiteManager(isolated).set_current_site_reference("bench-b")
            AcRepository(Database(isolated.site_db_path("bench-b"))).replace_fit_ap_resources("ac-fixture", [])
            no_data = get()
            assert no_data["revision"] != other["revision"]
            assert no_data["snapshot_age_seconds"] is None and no_data["fit_ap_collected_at"] == ""
            assert no_data["snapshot_status"] == "unavailable"

    if benchmark:
        print(json.dumps({
            "api": PATH, "transport": "actual FastAPI through in-process HTTP TestClient/ASGI",
            "fixture": {"sites": 2, "site_a_published_projects": projects,
                        "fit_ap_rows": [projects * ap_count, 2], "max_sampled_bytes": max(peak, _space(isolated))},
            "candidate": enabled,
            "clock": {"http_status": 200, "first_age": first["snapshot_age_seconds"],
                      "outer_age_plus_hour": outer["snapshot_age_seconds"],
                      "inner_age_plus_hour": inner["snapshot_age_seconds"],
                      "fit_ap_collected_at": first["fit_ap_collected_at"],
                      "revision_and_source_digest_unchanged": True},
            "measurements": evidence,
        }, sort_keys=True))

def test_publication_connection_closes_owned_transactions_but_never_borrowed(tmp_path):
    db = Database(tmp_path / "owned-publication.db")
    db.initialize()
    owned = AcRepository(db)
    with owned._publication_connection() as connection:
        connection.execute("CREATE TABLE closure_probe (value INTEGER)")
        connection.execute("INSERT INTO closure_probe VALUES (1)")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")

    with pytest.raises(RuntimeError, match="rollback probe"):
        with owned._publication_connection() as failed:
            failed.execute("INSERT INTO closure_probe VALUES (2)")
            raise RuntimeError("rollback probe")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        failed.execute("SELECT 1")

    with closing(db.connect()) as borrowed:
        borrowed.execute("BEGIN")
        repository = AcRepository(db, transaction=borrowed)
        with repository._publication_connection() as connection:
            assert connection is borrowed
            connection.execute("INSERT INTO closure_probe VALUES (3)")
        assert borrowed.in_transaction
        borrowed.rollback()
        assert [row[0] for row in borrowed.execute("SELECT value FROM closure_probe")] == [1]
