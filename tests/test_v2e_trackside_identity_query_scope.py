"""Compare real product reads on one isolated database; no field connections."""

from __future__ import annotations

import gc
import json
import weakref
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_repository import DeviceRepository
from netconsole.services import trackside_ap_export_service as snapshots
from netconsole.services.rail_transit import trackside_ap_runtime_snapshot as runtime
from netconsole.services.rail_transit.trackside_ap_business_query_service import (
    TracksideApBusinessQueryService,
)
from netconsole.services.site_manager import SiteManager
from tests.test_trackside_ap_plan_endpoint_stability import _NoopAsyncService
from tests.test_v2e_trackside_snapshot_retention import _seed_switches, rows_bytes


def _forms(i):
    plain = f"02af0000{i:04x}"
    return (
        plain,
        ":".join(plain[n : n + 2] for n in range(0, 12, 2)).upper(),
        "-".join(plain[n : n + 4] for n in range(0, 12, 4)),
    )


def _setup(tmp_path, count):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path / "data")
    devices = _seed_switches(paths, ports=count)
    for site, (facts, uuid) in devices.items():
        ac = AcRepository(Database(paths.site_db_path(site)))
        ac.replace_fit_ap_resources(
            "synthetic-controller",
            [
                {
                    "ap_uuid": f"ap-{site}-{i}",
                    "ap_name": "02af-0000-zzzz" if i == 1 else f"synthetic-{site}-{i}",
                    "ap_mac": _forms(i)[2],
                    "state": "R/M",
                }
                for i in range(1, count + 1)
            ],
        )
        facts.replace_lldp_neighbors(
            uuid,
            [
                {"local_interface": f"XGE1/0/{i}", "neighbor_mac": _forms(i)[1]}
                for i in range(1, count + 1)
            ],
            preserve_existing=False,
        )
        snapshots.ApIdentityQueryService(
            Database(paths.site_db_path(site))
        ).rebuild_index("synthetic_e09")
    return paths, devices


def _identity_query_keys(values):
    return list(
        dict.fromkeys(
            key for value in values if (key := snapshots.normalize_mac_key(value))
        )
    )


def _candidate_key(repo, site, context, values):
    # TEST-only alternate admission key; production lookup/publish code is unmodified.
    return snapshots.content_sha256(
        {
            "database": str(repo.database.path.resolve()),
            "site_id": str(site or ""),
            "scope": dict(context),
            "identity_query_macs": _identity_query_keys(values),
        }
    )


def test_high_cardinality_mac_pages_and_export_filters(tmp_path, monkeypatch):
    count = 16
    paths, _ = _setup(tmp_path, count)
    # Hold the entire capture clock equal across arms: capture instant is also
    # repeated within diagnostics, and FIT-AP age is defined as of capture.
    instant = datetime.now(timezone.utc) + timedelta(minutes=3)

    class CapturedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (
                instant.astimezone(tz)
                if tz
                else instant.astimezone().replace(tzinfo=None)
            )

    monkeypatch.setattr(snapshots, "datetime", CapturedClock)
    monkeypatch.setattr(runtime, "datetime", CapturedClock)
    query = TracksideApBusinessQueryService(paths)
    repo = DeviceRepository(Database(paths.site_db_path("demo")))
    metadata = SiteManager(paths).load_site_metadata("demo")
    original_key = snapshots._snapshot_scope_key
    original_build = snapshots._load_trackside_ap_business_snapshot_once
    arm = phase = ""
    selects, builds = Counter(), Counter()
    references = {"old": [], "exact": []}

    def build(*args, **kwargs):
        builds[arm, phase] += 1
        return original_build(*args, **kwargs)

    publish = snapshots._cache_snapshot

    def published(key, value, prior):
        references[arm].append(weakref.ref(value))
        publish(key, value, prior)

    def traced(original):
        def connect(*args, **kwargs):
            connection = original(*args, **kwargs)
            key = (arm, phase)

            def trace(statement):
                if statement.lstrip().upper().startswith("SELECT"):
                    selects[key] += 1

            connection.set_trace_callback(trace)
            return connection

        return connect

    for method in ("connect", "connect_readonly"):
        monkeypatch.setattr(Database, method, traced(getattr(Database, method)))
    monkeypatch.setattr(snapshots, "_load_trackside_ap_business_snapshot_once", build)
    monkeypatch.setattr(snapshots, "_cache_snapshot", published)
    digests, metrics, overflow = {}, {}, {}
    for arm, key_func in (("old", original_key), ("exact", _candidate_key)):
        cache = {}
        monkeypatch.setattr(snapshots, "_SNAPSHOT_CACHE", cache)
        monkeypatch.setattr(snapshots, "_snapshot_scope_key", key_func)
        signatures = []
        for phase, nth in (
            ("distinct", 0),
            ("case_colon", 1),
            ("h3c", 2),
            ("repeat", 2),
        ):
            for i in range(1, count + 1):
                page = query.list_rows("demo", query=_forms(i)[nth], page_size=1)
                assert page.total == len(page.items) == 1
                assert page.items[0].ap_uuid == f"ap-demo-{i}"
                assert page.runtime_snapshot["snapshot_age_seconds"] >= 179
                signatures.append(
                    snapshots.content_sha256(
                        page.model_dump(exclude={"snapshot_id", "query_ms", "build_ms"})
                    )
                )
        phase = "pagination"
        for i in range(1, count + 1):
            page = query.list_rows("demo", query=_forms(i)[1], page=2, page_size=1)
            assert page.total == 1 and not page.items
            signatures.append(
                snapshots.content_sha256(
                    page.model_dump(exclude={"snapshot_id", "query_ms", "build_ms"})
                )
            )
        phase = "text_export"
        for search in ("", "SW-demo", "02af-0000-zzzy", "02af-0000-zzzz"):
            export = snapshots.build_trackside_ap_business_export_snapshot(
                repo, "demo", query=search, scope_context=metadata
            )
            assert export["filters"]["query"] == search
            if search == "02af-0000-zzzy":
                assert not export["business_rows"]
            if search == "02af-0000-zzzz":
                assert [row["ap_name"] for row in export["business_rows"]] == [search]
            if search == "":
                assert export["business_rows"]
            # All nested diagnostics, source times and workbook sections are compared.
            signatures.append(
                snapshots.content_sha256(
                    {
                        k: v
                        for k, v in export.items()
                        if k not in {"snapshot_id", "snapshot_build_ms"}
                    }
                )
            )
        assert not snapshots._SNAPSHOT_INFLIGHT
        gc.collect()
        live = sum(ref() is not None for ref in references[arm])
        assert live == len(cache)
        digests[arm] = signatures
        metrics[arm] = {
            "live": live,
            "row_graph_bytes_lower_bound": rows_bytes(cache.values()),
            "selects": {
                p: selects[arm, p]
                for p in (
                    "distinct",
                    "case_colon",
                    "h3c",
                    "repeat",
                    "pagination",
                    "text_export",
                )
            },
            "builds": {
                p: builds[arm, p]
                for p in (
                    "distinct",
                    "case_colon",
                    "h3c",
                    "repeat",
                    "pagination",
                    "text_export",
                )
            },
        }
        # Independent cold arm: 65 genuinely distinct keys exceed the 64-entry
        # process cap. Do not confuse alternative spellings with distinct MACs.
        cache.clear()
        phase = "overflow"
        extra_signatures = []
        for i in (*range(1, 66), 65, 1):
            pg = query.list_rows("demo", query=_forms(i)[0], page_size=1)
            assert pg.total == (1 if i <= count else 0)
            extra_signatures.append(
                snapshots.content_sha256(
                    pg.model_dump(exclude={"snapshot_id", "query_ms", "build_ms"})
                )
            )
        assert len(cache) == 64
        assert builds[arm, phase] == 66  # 65, then newest hits, oldest misses
        overflow[arm] = {
            "selects": selects[arm, phase],
            "builds": builds[arm, phase],
            "retained": len(cache),
            "row_graph_bytes_lower_bound": rows_bytes(cache.values()),
        }
        digests[arm] = (signatures, extra_signatures)
    assert overflow["old"] == overflow["exact"]
    assert digests["old"] == digests["exact"]
    assert metrics["old"]["live"] == 3 * count + 4
    assert metrics["exact"]["live"] == count + 1
    assert (
        metrics["old"]["row_graph_bytes_lower_bound"]
        > metrics["exact"]["row_graph_bytes_lower_bound"]
    )
    for p in ("distinct", "repeat", "pagination"):
        assert selects["old", p] == selects["exact", p]
    assert builds["old", "case_colon"] == builds["old", "h3c"] == count
    assert builds["exact", "case_colon"] == builds["exact", "h3c"] == 0
    assert builds["exact", "repeat"] == builds["exact", "pagination"] == 0
    assert builds["exact", "text_export"] == 1
    print(
        "E09",
        json.dumps(
            {
                "requests_per_arm": len(signatures),
                "overflow_requests_per_arm": 67,
                "overflow": overflow,
                "metrics": metrics,
            },
            sort_keys=True,
        ),
    )


def test_product_http_mac_orthography_single_flight_site_and_revision(
    tmp_path, monkeypatch
):
    paths, devices = _setup(tmp_path, 2)
    for name, value in (
        ("RUNTIME_MODE", "test"),
        ("DATA_ROOT", str(paths.data_root)),
        ("COLLECTION_MODE", "disabled"),
        ("ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv("NETCONSOLE_" + name, value)
    manager = SiteManager(paths)
    manager.set_current_site_reference("demo")
    app = create_app(
        RuntimeMode.TEST,
        paths=paths,
        agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(),
        frontend_dist=tmp_path / "missing",
    )
    monkeypatch.setattr(snapshots, "_snapshot_scope_key", _candidate_key)
    cache, inflight = {}, {}
    monkeypatch.setattr(snapshots, "_SNAPSHOT_CACHE", cache)
    monkeypatch.setattr(snapshots, "_SNAPSHOT_INFLIGHT", inflight)
    original = snapshots._load_trackside_ap_business_snapshot_once
    builds = []

    def build(*args, **kwargs):
        builds.append(args[1])
        return original(*args, **kwargs)

    monkeypatch.setattr(snapshots, "_load_trackside_ap_business_snapshot_once", build)
    route = "/api/rail-transit/trackside-ap-business/rows"
    with TestClient(app) as client:
        barrier = Barrier(3)

        def get(form):
            barrier.wait(10)
            r = client.get(route, params={"query": form})
            assert r.status_code == 200
            return r.json()

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(get, _forms(1)))
        assert builds == ["demo"] and len(cache) == 1 and not inflight
        assert len({r["snapshot_id"] for r in results}) == 3
        assert {r["items"][0]["ap_uuid"] for r in results} == {"ap-demo-1"}
        revision = results[0]["business_revision"]
        manager.set_current_site_reference("other")
        other = client.get(route, params={"query": _forms(1)[1]}).json()
        assert other["items"][0]["ap_uuid"] == "ap-other-1"
        assert other["business_revision"] != revision
        manager.set_current_site_reference("demo")
        facts, uuid = devices["demo"]
        facts.replace_optical_modules(
            uuid,
            [
                {
                    "interface_name": "XGE1/0/1",
                    "rx_power": "-15.3",
                    "tx_power": "-3.0",
                    "updated_at": "2026-12-17T00:00:00Z",
                }
            ],
        )
        stale = client.get(
            route, params={"query": _forms(1)[2], "expected_revision": revision}
        )
        assert stale.status_code == 409
        fresh = client.get(route, params={"query": _forms(1)[0]}).json()
        assert fresh["business_revision"] != revision
        assert fresh["items"][0]["switch_rx_power"] == "-15.3"
        assert builds == ["demo", "other", "demo"] and len(cache) == 2 and not inflight


@pytest.mark.parametrize("extra", [("bogus",), ("",), ("0011:2233:445g",)])
def test_invalid_text_never_enters_identity_resolver_key(extra):
    assert _identity_query_keys([*_forms(1), *extra, *_forms(2)]) == [
        _forms(1)[0],
        _forms(2)[0],
    ]


def test_different_capture_instants_remain_observable_on_real_http(
    tmp_path, monkeypatch
):
    paths, _ = _setup(tmp_path, 3)
    for name, value in (
        ("RUNTIME_MODE", "test"),
        ("DATA_ROOT", str(paths.data_root)),
        ("COLLECTION_MODE", "disabled"),
        ("ALLOW_PRODUCTION_WRITE", "0"),
    ):
        monkeypatch.setenv("NETCONSOLE_" + name, value)
    manager = SiteManager(paths)
    manager.set_current_site_reference("demo")
    app = create_app(
        RuntimeMode.TEST,
        paths=paths,
        agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(),
        frontend_dist=tmp_path / "missing",
    )
    origin = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(minutes=3)
    instant = origin

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (
                instant.astimezone(tz)
                if tz
                else instant.astimezone().replace(tzinfo=None)
            )

    monkeypatch.setattr(snapshots, "datetime", Clock)
    monkeypatch.setattr(runtime, "datetime", Clock)
    original_key, original_publish = (
        snapshots._snapshot_scope_key,
        snapshots._cache_snapshot,
    )
    route = "/api/rail-transit/trackside-ap-business/rows"
    receipts = {}
    pages = {}
    with TestClient(app) as client:
        for arm in ("old", "exact", "no_cache"):
            memory = {}
            monkeypatch.setattr(snapshots, "_SNAPSHOT_CACHE", memory)
            monkeypatch.setattr(
                snapshots,
                "_snapshot_scope_key",
                _candidate_key if arm == "exact" else original_key,
            )
            monkeypatch.setattr(
                snapshots,
                "_cache_snapshot",
                (lambda *args: None) if arm == "no_cache" else original_publish,
            )
            receipts[arm], pages[arm] = [], []
            for delay, form in ((0, 0), (15, 0), (30, 1), (45, 1)):
                instant = origin + timedelta(seconds=delay)
                response = client.get(route, params={"query": _forms(1)[form]})
                assert response.status_code == 200
                body = response.json()
                assert body["items"][0]["ap_uuid"] == "ap-demo-1"
                assert all(
                    x["snapshot_created_at"] == body["created_at"]
                    for x in body["unmatched_online_items"]
                )
                receipts[arm].append(
                    (
                        body["created_at"],
                        body["runtime_snapshot"]["snapshot_age_seconds"],
                    )
                )
                # Validate exactly which fields can differ across capture instants.
                # Never exclude the identity, revision, GAP/status, warnings or source clocks.
                for key in ("snapshot_id", "created_at", "query_ms", "build_ms"):
                    body.pop(key)
                del body["runtime_snapshot"]["snapshot_age_seconds"]
                for item in body["unmatched_online_items"]:
                    del item["snapshot_created_at"]
                pages[arm].append(body)
            assert len(memory) == {"old": 2, "exact": 1, "no_cache": 0}[arm]
            # UI table can move to a nonempty second page under the same
            # revision, not just the empty second page of a one-result MAC filter.
            base_page = client.get(
                route, params={"query": "SW-demo", "page_size": 1}
            ).json()
            page_two = client.get(
                route,
                params={
                    "query": "SW-demo",
                    "page_size": 1,
                    "page": 2,
                    "expected_revision": base_page["business_revision"],
                },
            ).json()
            assert base_page["total"] == page_two["total"] == 3
            assert base_page["items"][0]["row_id"] != page_two["items"][0]["row_id"]
    assert pages["old"] == pages["exact"] == pages["no_cache"]
    first = receipts["old"][0]
    for arm, delays in (
        ("old", [0, 0, 30, 30]),
        ("exact", [0, 0, 0, 0]),
        ("no_cache", [0, 15, 30, 45]),
    ):
        for (created, age), seconds in zip(receipts[arm], delays, strict=True):
            assert datetime.fromisoformat(created) - datetime.fromisoformat(
                first[0]
            ) == timedelta(seconds=seconds)
            assert age - first[1] == seconds
    print(
        "E09_CLOCK",
        json.dumps(
            {
                k: [int(row[1] - first[1]) for row in vals]
                for k, vals in receipts.items()
            }
        ),
    )
