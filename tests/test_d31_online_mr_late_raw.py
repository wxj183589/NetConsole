from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.web_application_service import RailTransitWebApplicationService
from netconsole.backend.api.main import create_app
from netconsole.core.database import Database
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.job_center.job_registry import dispatch_job
from netconsole.services.online_mr.parsed_database_upgrade import (
    OnlineMrParsedDatabaseUpgradeError,
    OnlineMrParsedDatabaseUpgradeService,
)
from tests.support.job_process_test_support import FakeExportProcessAdapter, FakeLocalProcessAdapter
from tests.test_online_mr_parsed_database_upgrade import MESH_LINE
from tests.test_online_mr_web_contract import _enable_features, _NoopAsyncService, _online_mr_session
from tests.test_rail_relationship_application import _mutate, _service

SESSION = "d31-synthetic-late"
URL = "/api/online-mr/sessions/" + SESSION
EARLY = (
    "2026-11-01 10:00:04 >>> display clock ; display wlan mesh-link\r\n"
    "09:59:59 UTC Sun 11/01/2026\r\n" + MESH_LINE + "\r\n"
).encode("utf-8")
LATE = (
    "2026-11-01 10:00:07 >>> display wlan mesh-link\n"
    + MESH_LINE.replace("30f5-277a-5a2f", "0200-0000-0001") + "\n"
    "2026-11-01 10:00:40 >>> display wlan mesh-link\n"
    "合成坏记录（无业务样本）\n"
).encode("gb18030")
LATE_TERMINAL = (
    "%Nov  1 09:59:58:496 2026 FIXTURE-MR-CT WMESH/5/MESH_ACTIVELINK_SWITCH: "
    "Switch an active link from 0200-0000-0000_0200-0000-0001(33) to 0200-0000-0000_0200-0000-0002(41): "
    "peer quantity = 3, link quantity = 1, switch reason = 2.\n"
).encode("utf-8")
ARRIVAL_NS = 1_797_249_600_000_000_000


def _app(paths, root: Path):
    app = create_app(
        RuntimeMode.TEST, paths=paths, agent_service=_NoopAsyncService(),
        traffic_service=_NoopAsyncService(), frontend_dist=root / "missing",
    )
    tasks = app.state.task_service
    adapter = FakeLocalProcessAdapter(tasks)
    app.state.rail_transit_web_application_service = RailTransitWebApplicationService(
        paths, tasks, process_adapter=adapter, export_adapter=FakeExportProcessAdapter(tasks),
        query_service=app.state.online_mr_query_service,
        mesh_query_service=app.state.mesh_analysis_query_service,
    )
    _enable_features(app)
    return app, adapter


def _worker(adapter, task_id):
    job = adapter.jobs[task_id]
    assert job.task_type == "online_mr_parse"
    result = dispatch_job(job)
    adapter.complete(task_id, result)
    return result


def _native_worker(adapter, task_id, job_file: Path) -> tuple[int, dict]:
    job = adapter.jobs[task_id]
    assert job.task_type == "online_mr_parse"
    job_file.write_text(json.dumps(job.to_dict()), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "netconsole.background_worker", "--job", str(job_file)],
        capture_output=True, timeout=30, check=False,
    )
    terminal_event = json.loads(result.stdout.splitlines()[-1])
    assert terminal_event["job_id"] == task_id
    assert not adapter.tasks.feed_stdout(task_id, result.stdout)
    payload = adapter.tasks.complete(task_id, result.returncode)
    adapter._finish(task_id, result.returncode, payload, cancelled=False)
    return result.returncode, terminal_event


def _fixture(tmp_path, *, current_only=False, site="demo"):
    paths, db, relations = _service(tmp_path)
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.app_config_path.write_text('{"current_site":"demo"}', encoding="utf-8")
    original = _online_mr_session(paths, SESSION)
    if site != "demo":
        other = paths.online_mr_session_dir(site, "MR-01", SESSION)
        other.parent.mkdir(parents=True, exist_ok=True)
        original.rename(other)
        original = other
    uid = "mr-temp" if current_only else "mr-01-ct"
    meta_path = original / "session_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta.update(site=site, mr_id=uid, started_at="2026-11-01T10:00:00Z", ended_at="2026-11-01T10:05:00Z")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    first = _mutate(
        relations, "train_mr", "train-1", "mr-01-ct",
        values={"position": "CT"}, effective_from="2026-01-01",
    )
    _mutate(
        relations, "train_mr", "train-1", "mr-temp", action="replace",
        relation_id=first.relationship.relationship_id, values={"position": "CT"},
        effective_from="2026-11-20",
    )
    raw = original / "raw" / "mesh_link_raw.log"
    raw.write_bytes(EARLY)
    return paths, db, original, raw


def _path_snapshots(path):
    with closing(Database(path).connect_readonly()) as conn:
        return (
            [tuple(row) for row in conn.execute(
                """SELECT collector_time, device_time, device_clock, time_source, peer_mac,
                          identity_status, belong_station, belong_section
                   FROM main_link_samples ORDER BY id"""
            )],
            [tuple(row) for row in conn.execute(
                """SELECT collector_time, device_time, offset_ms, source
                   FROM time_sync_samples ORDER BY id"""
            )],
            [tuple(row) for row in conn.execute(
                "SELECT raw_file, issue_type, raw_text FROM online_parse_issues ORDER BY id"
            )],
        )


def test_actual_http_nonforce_late_source_refresh_keeps_history(tmp_path) -> None:
    paths, site_db, session, raw = _fixture(tmp_path)
    upgrade = OnlineMrParsedDatabaseUpgradeService(session)
    meta_sha = hashlib.sha256((session / "session_meta.json").read_bytes()).hexdigest()
    # All late content is synthetic, explicitly added by this test, not by the parser.
    original_sha = hashlib.sha256(raw.read_bytes()).hexdigest()
    late_sha = hashlib.sha256(LATE).hexdigest()
    with closing(Database(site_db).connect_readonly()) as conn:
        site_snapshot = tuple(conn.iterdump(filter="rail_%"))
    app, adapter = _app(paths, tmp_path)
    with TestClient(app) as client:
        initial = client.post(URL + "/parse", json={"force_reparse": True})
        assert initial.status_code == 202, initial.text
        a = _worker(adapter, initial.json()["task_id"])
        assert a["mesh_samples"] == 1
        old_database = upgrade.database_path.read_bytes()
        first_samples, first_clock, _first_issues = _path_snapshots(upgrade.database_path)
        assert first_samples[0][:4] == (
            "2026-11-01 10:00:04.000", "2026-11-01 09:59:59",
            "09:59:59 UTC Sun 11/01/2026", "device_clock",
        )
        assert first_clock == [("2026-11-01 10:00:04.000", "2026-11-01 09:59:59.000", -5000.0, "mesh_link_display_clock")]

        with raw.open("ab") as stream:
            stream.write(LATE)
        terminal = raw.parent / "terminal_monitor_raw.log"
        terminal.write_bytes(LATE_TERMINAL)
        os.utime(raw, ns=(ARRIVAL_NS, ARRIVAL_NS))
        os.utime(terminal, ns=(ARRIVAL_NS, ARRIVAL_NS))
        # Even a previous misleading CURRENT sidecar cannot attest for the old library.
        upgrade.write_state("CURRENT", raw_fingerprint=upgrade.current_raw_fingerprint())
        stale_detail = client.get(URL).json()["data"]
        assert stale_detail["database_summary"]["status"] == "stale"
        scheduled = client.post(URL + "/ensure-current")
        assert scheduled.status_code == 200, scheduled.text
        assert scheduled.json()["status"] == "UPGRADING"
        late_id = scheduled.json()["task"]["task_id"]
        assert adapter.jobs[late_id].params["force_reparse"] is False
        code, event = _native_worker(adapter, late_id, tmp_path / "d31-late-native-job.json")
        assert code == 0 and event["type"] == "finished"
        b = event["result"]
        assert b.get("cache_used") is False
        assert b["mesh_samples"] == 2 and b["upgrade_status"] == "CURRENT"
        assert b["active_link_switch_logs"] == 1
        assert client.get("/api/online-mr/tasks/" + late_id).json()["status"] == "COMPLETED"
        assert upgrade.rollback_path.read_bytes() == old_database
        published_detail = client.get(URL).json()["data"]
        history = published_detail["historical_engineering_context"]
        assert history["affiliation_status"] == "historical"
        assert history["node_uid"] == "train-1"
        assert history["service_scope"][0]["relationship_id"]
        assert published_detail["current_engineering_context"]["node_uid"] != "train-1"
        assert published_detail["database_summary"]["status"] == "ready"
        table = client.get(URL + "/business-table", params={"table": "main_link"})
        assert table.status_code == 200, table.text
        main_items = table.json()["data"]["rows"]
        assert len(main_items) == 2
        assert main_items[0]["device_time"] == "2026-11-01 09:59:59"
        # Existing DTO projects a fallback time as device_time without its source.
        # Keep the old contract here; separately record this display finding.
        assert main_items[1]["device_time"] == "2026-11-01 10:00:07.000"
        assert "time_source" not in main_items[1] and "collector_time" not in main_items[1]
        raw_tail = client.get(URL + "/raw-tail", params={"name": "terminal_monitor", "tail": 2})
        assert raw_tail.status_code == 200 and "FIXTURE-MR-CT" in raw_tail.text
        assert client.get(URL + "/timeline", params={"limit": 10, "offset": 50}).status_code == 200
        after_samples, after_clock, after_issues = _path_snapshots(upgrade.database_path)
        assert after_samples[0] == first_samples[0]
        assert after_clock == first_clock
        assert after_samples[1][:4] == (
            "2026-11-01 10:00:07.000", "2026-11-01 10:00:07.000", None, "collector_prefix",
        )
        assert after_samples[1][6:] == (None, None)
        with closing(Database(upgrade.database_path).connect_readonly()) as conn:
            explicit_device_events = [tuple(row) for row in conn.execute(
                "SELECT device_time, time_source FROM switch_realtime_events WHERE time_source = 'device_event_time'"
            )]
        assert explicit_device_events == [("2026-11-01 09:59:58.496", "device_event_time")]
        assert any("合成坏记录" in (row[2] or "") for row in after_issues)
    # Restart the application and worker boundary. Identical input never republishes.
    revision = upgrade.database_revision()
    app, adapter = _app(paths, tmp_path)
    with TestClient(app) as client:
        ready = client.post(URL + "/ensure-current").json()
        assert ready["status"] == "CURRENT" and ready["task"] is None
        manual = client.post(URL + "/parse", json={"force_reparse": False})
        assert manual.status_code == 202
        assert _worker(adapter, manual.json()["task_id"])["cache_used"] is True
    assert upgrade.database_revision() == revision
    raw_bytes = raw.read_bytes()
    assert hashlib.sha256(raw_bytes[:len(EARLY)]).hexdigest() == original_sha
    assert hashlib.sha256(raw_bytes[len(EARLY):]).hexdigest() == late_sha
    assert terminal.read_bytes() == LATE_TERMINAL
    print("D31 source sha256", original_sha, late_sha, hashlib.sha256(LATE_TERMINAL).hexdigest())
    assert hashlib.sha256((session / "session_meta.json").read_bytes()).hexdigest() == meta_sha
    with closing(Database(site_db).connect_readonly()) as conn:
        assert tuple(conn.iterdump(filter="rail_%")) == site_snapshot


@pytest.mark.parametrize("case", ["invalid-header", "mutate-after-validation", "mutate-during-rollback-copy"])
def test_stale_rebuild_failure_preserves_published_database(tmp_path, monkeypatch, case) -> None:
    paths, _site_db, session, raw = _fixture(tmp_path)
    upgrade = OnlineMrParsedDatabaseUpgradeService(session)
    upgrade.rebuild(force=True)
    before = upgrade.database_path.read_bytes()
    if case == "invalid-header":
        addition = b"2026-99-01 10:00:07 >>> display wlan mesh-link\n"
        message = "month must be"
        error_type = ValueError
    else:
        addition = LATE
        message = "原始日志在解析期间发生变化"
        error_type = OnlineMrParsedDatabaseUpgradeError
        validate = upgrade._validate_candidate

        def changed(fingerprint, summary):
            validate(fingerprint, summary)
            with raw.open("ab") as stream:
                stream.write(b"TEST raw modified after validation\n")

        if case == "mutate-after-validation":
            monkeypatch.setattr(upgrade, "_validate_candidate", changed)
        else:
            copy2 = shutil.copy2

            def changed_during_copy(source, target, *args, **kwargs):
                result = copy2(source, target, *args, **kwargs)
                if source == upgrade.database_path:
                    with raw.open("ab") as late:
                        late.write(b"TEST raw modified while preserving prior database\n")
                return result

            monkeypatch.setattr(shutil, "copy2", changed_during_copy)
    with raw.open("ab") as stream:
        stream.write(addition)
    with pytest.raises(error_type, match=message):
        upgrade.rebuild(force=False)
    assert raw.read_bytes().startswith(EARLY + addition)
    assert upgrade.database_path.read_bytes() == before and not upgrade.candidate_path.exists()
    assert upgrade.read_state()["status"] == "FAILED"
    assert not upgrade.rollback_path.exists()
    assert not list(upgrade.parsed_dir.rglob("*.pending*"))


def test_wrong_site_rejected_without_task_or_raw_write(tmp_path) -> None:
    paths, _site_db, session, raw = _fixture(tmp_path, site="other")
    app, adapter = _app(paths, tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.post(URL + "/parse", json={"force_reparse": False}).status_code == 404
        assert client.post(URL + "/ensure-current").status_code == 404
    assert adapter.jobs == {}
    assert raw.read_bytes() == EARLY
    assert not OnlineMrParsedDatabaseUpgradeService(session).database_path.exists()


def test_current_inventory_does_not_backfill_unrecorded_history(tmp_path) -> None:
    paths, _site_db, _session, raw = _fixture(tmp_path, current_only=True)
    app, _adapter = _app(paths, tmp_path)
    with TestClient(app) as client:
        response = client.get(URL)
        assert response.status_code == 200, response.text
        detail = response.json()["data"]
    assert detail["current_engineering_context"]["node_uid"] == "train-1"
    assert detail["historical_engineering_context"]["node_uid"] == ""
    assert detail["historical_engineering_context"]["affiliation_status"] == "unconfirmed"
    assert detail["historical_engineering_context"]["reason_code"] == "HISTORICAL_RELATION_NOT_RECORDED"
    assert raw.read_bytes() == EARLY


def test_nonforce_does_not_implicitly_downgrade_future_schema(tmp_path) -> None:
    _paths, _site_db, session, raw = _fixture(tmp_path)
    upgrade = OnlineMrParsedDatabaseUpgradeService(session)
    upgrade.rebuild(force=True)
    with closing(Database(upgrade.database_path).connect()) as conn, conn:
        conn.execute("UPDATE online_schema_meta SET value = '999' WHERE key = 'schema_version'")
    before = upgrade.database_path.read_bytes()
    initial_state = upgrade.read_state()
    with raw.open("ab") as stream:
        stream.write(LATE)
    with pytest.raises(OnlineMrParsedDatabaseUpgradeError, match="更新的 Schema"):
        upgrade.rebuild(force=False)
    assert upgrade.database_path.read_bytes() == before
    assert upgrade.read_state() == initial_state
    assert not upgrade.candidate_path.exists()


def test_native_bad_late_header_reports_failed_and_preserves_previous(tmp_path) -> None:
    paths, _site_db, session, raw = _fixture(tmp_path)
    upgrade = OnlineMrParsedDatabaseUpgradeService(session)
    upgrade.rebuild(force=True)
    before = upgrade.database_path.read_bytes()
    bad = b"2026-99-01 10:00:07 >>> display wlan mesh-link\n"
    with raw.open("ab") as stream:
        stream.write(bad)
    app, adapter = _app(paths, tmp_path)
    with TestClient(app) as client:
        scheduled = client.post(URL + "/ensure-current").json()
        assert scheduled["status"] == "UPGRADING"
        task_id = scheduled["task"]["task_id"]
        code, event = _native_worker(adapter, task_id, tmp_path / "d31-invalid-native-job.json")
        assert code == 1 and event["type"] == "error"
        assert "month must be" in event["error"]
        assert client.get("/api/online-mr/tasks/" + task_id).json()["status"] == "FAILED"
        repeated = client.post(URL + "/ensure-current").json()
        assert repeated["status"] == "FAILED" and repeated["retry_suppressed"] is True
    assert upgrade.database_path.read_bytes() == before
    assert raw.read_bytes() == EARLY + bad
    assert not upgrade.candidate_path.exists()
