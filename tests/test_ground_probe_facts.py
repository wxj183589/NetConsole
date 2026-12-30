import gzip
import hashlib
import io
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from netconsole.backend.api.main import create_app
from netconsole.core.paths import PathResolver
from netconsole.repositories.ground_probe_facts import DIMENSIONS, GroundProbeFactsRepository
from netconsole.services.ground_unattended.timeline import GroundUnattendedTimelineCorrelator


START = datetime(2026, 12, 1, tzinfo=timezone.utc)
RANGE = {"start": START.isoformat(), "end": (START + timedelta(days=7)).isoformat()}


def _payload(rows):
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def _ingest(repo, raw, segment="segment", source="heartbeat"):
    return repo.ingest(
        io.BytesIO(raw), source=source, segment_id=segment,
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def _sample(train, at, **values):
    return {
        "report_schema": 2, "site_id": "test", "train_id": f"train-{train:03d}",
        "mr_id": f"mr-{train:03d}", "mr_role": "CT", "target_ip": "192.0.2.1",
        "ts": at.isoformat(), "ok": True, "rtt_ms": 10,
        "line_id": "L1", "direction": "UP", "section_id": "S1",
        "ap_id": "AP1", "ap_region_id": "R1",
        "ac_received_at": at.replace(second=0).isoformat(),
        "position_quality": "MATCHED", **values,
    }


def test_seven_days_and_one_hundred_trains_reconcile_after_raw_is_removed(tmp_path):
    store = GroundProbeFactsRepository(tmp_path / "facts.sqlite", site_id="test")
    expected_losses = 0
    expected_by_train = [0] * 100
    for day in range(7):
        samples = []
        at = START + timedelta(days=day)
        for train in range(100):
            loss = 0 <= train < 4
            expected_losses += loss
            expected_by_train[train] += loss
            samples.append(_sample(train, at, ok=not loss, error="timeout" if loss else ""))
            samples.append(_sample(
                train, at + timedelta(seconds=30),
                ap_id="AP2", section_id="S2", ap_region_id="R2", rtt_ms=30,
                ap_transition_context="after", mr_role="CW", mr_id=f"cw-{train:03d}",
            ))
        raw = _payload(samples)
        archive = tmp_path / "raw.ndjson.gz"
        archive.write_bytes(gzip.compress(raw))
        assert _ingest(store, gzip.decompress(archive.read_bytes()), f"day-{day}") == 200
        assert _ingest(store, raw, f"day-{day}") == 0
        archive.unlink()
    report = store.report(**RANGE, group_by=("section_id", "ap_region_id", "mr_role"))
    assert report["totals"]["probe_total"] == 1400
    assert report["totals"]["loss"] == expected_losses
    assert report["totals"]["loss_rate"] == expected_losses / 1400
    assert report["totals"]["rtt_p95_ms"] == 30
    assert report["trains_with_loss"] == 4
    assert report["mean_train_loss_rate"] == pytest.approx(0.02)
    assert report["max_train_loss_rate"] == 0.5
    assert [(row["section_id"], row["ap_region_id"], row["mr_role"], row["loss"])
            for row in report["rows"]] == [("S1", "R1", "CT", 28), ("S2", "R2", "CW", 0)]
    daily = store.report(**RANGE, grain="day")["rows"]
    assert len(daily) == 7
    assert sum(row["loss"] for row in daily) == expected_losses
    trains = store.report(**RANGE, group_by=("train_id",))["rows"]
    assert [row["loss"] for row in trains] == expected_by_train
    assert store.report(**RANGE, filters={"ap_region_id": "R1"})["totals"]["loss"] == 28


def test_outcomes_future_location_source_and_segment_guard(tmp_path):
    store = GroundProbeFactsRepository(tmp_path / "facts.sqlite", site_id="test")
    raw = _payload([
        _sample(0, START, rtt_ms=5, ac_received_at="2026-12-01T00:00:00"),
        _sample(0, START, ok=False, error="timeout",
                ac_received_at=(START + timedelta(minutes=1)).isoformat()),
        _sample(0, START, ok=False, error="collector disconnected"),
        _sample(0, START, ok=False, error="timeout", warmup_ignored=True),
        _sample(0, START, ok=None),
        _sample(0, START, status="unknown"),
    ])
    with pytest.raises(ValueError, match="checksum or record count"):
        store.ingest(io.BytesIO(raw), source="heartbeat", segment_id="segment", sha256="wrong")
    assert not store.path.exists()
    assert _ingest(store, raw) == 6
    with pytest.raises(ValueError, match="reused"):
        _ingest(store, _payload([_sample(0, START, rtt_ms=15)]))
    fast = _sample(0, START, received_at=START.isoformat(),
                   sample={"ok": False, "error": "timeout", "raw_type": "timeout"})
    assert _ingest(store, _payload([fast]), source="fast_ping") == 1
    report = store.report(**RANGE, group_by=("source",))
    assert report["unlocated_probes"] == 2
    assert report["unlocated_ratio"] == pytest.approx(2 / 3)
    assert [row["loss"] for row in report["rows"]] == [1, 1]
    assert report["totals"] == {
        "probe_total": 3, "success": 1, "loss": 2, "timeout": 2,
        "collector_error": 1, "warmup": 1, "not_run": 1, "unknown": 1,
        "rtt_count": 1, "rtt_avg_ms": 5, "rtt_p95_ms": 5,
        "rtt_min_ms": 5, "rtt_max_ms": 5, "loss_rate": 2 / 3,
    }
    other_site = GroundProbeFactsRepository(store.path, site_id="other")
    with pytest.raises(ValueError, match="different or uninitialized site"):
        other_site.report(**RANGE)


def test_unknown_state_is_added_to_an_existing_facts_projection_without_rewriting_rows(tmp_path):
    path = tmp_path / "facts.sqlite"
    metric_columns = ("success", "loss", "timeout", "collector_error", "warmup", "not_run")
    with sqlite3.connect(path) as conn:
        conn.executescript(
            "CREATE TABLE store_identity (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), site_id TEXT NOT NULL);"
            "CREATE TABLE minute_fact ("
            "minute INTEGER NOT NULL, "
            + ", ".join(f"{key} TEXT NOT NULL" for key in DIMENSIONS)
            + ", "
            + ", ".join(f"{key} INTEGER NOT NULL" for key in metric_columns)
            + ", rtt_histogram TEXT NOT NULL, PRIMARY KEY ("
            + ", ".join(("minute", *DIMENSIONS))
            + ")) WITHOUT ROWID;"
        )
        conn.execute("INSERT INTO store_identity VALUES (1, 'test')")
    store = GroundProbeFactsRepository(path, site_id="test")
    raw = _payload([_sample(0, START, status="unknown")])
    assert _ingest(store, raw) == 1
    assert store.report(**RANGE)["totals"]["unknown"] == 1


def test_report_api_reads_the_site_facts_and_checks_range(tmp_path):
    app = create_app(paths=PathResolver(tmp_path / "app", tmp_path / "data"))
    ground = app.state.ground_unattended_repository
    store = GroundProbeFactsRepository.alongside(ground.db_path, ground.site_id)
    _ingest(store, _payload([_sample(0, START, site_id=ground.site_id)]))
    url = "/api/rail-transit/ground-unattended/history/probe-facts"
    with TestClient(app) as client:
        response = client.get(url, params={**RANGE, "grain": "week", "group_by": "train_id"})
        assert response.status_code == 200
        assert response.json()["rows"][0]["train_id"] == "train-000"
        assert response.json()["totals"]["probe_total"] == 1
        assert client.get(url, params={**RANGE, "start": "2026-12-01T00:00:30Z"}).status_code == 422


def test_heartbeat_timeline_keeps_loss_and_transition_evidence(tmp_path):
    correlator = GroundUnattendedTimelineCorrelator(
        tmp_path, tolerance_seconds=15, switch_before_seconds=5,
        switch_after_seconds=5, persist_success=False,
    )
    correlator.correlate(_sample(0, START, sample_id="normal"), {})
    assert not list(tmp_path.iterdir())
    later = START + timedelta(seconds=2)
    correlator.ap_transition(
        target_ip="192.0.2.1", train_id="train-000", mr_id="mr-000",
        transition_at=later.isoformat(), before_ap="AP1", after_ap="AP2",
    )
    correlator.correlate(_sample(0, later, sample_id="loss", ok=False), {})
    correlator.close()
    rows = [json.loads(line) for path in tmp_path.glob("*.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines()]
    assert [(row["record_type"], row["ping_sample_id"]) for row in rows] == [
        ("correlation_update", "normal"), ("correlation", "loss"),
    ]
