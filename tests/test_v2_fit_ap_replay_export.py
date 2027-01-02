"""Real isolated four-store chain; native handles and transport are emulated."""
from contextlib import closing
from dataclasses import replace
import json
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netconsole.application.rail_transit.v2_fit_ap_replay_export import (
    FitApReplaySelection, fit_ap_replay_export_spec, read_fit_ap_replay,
)
from netconsole.backend.desktop_session import DESKTOP_SESSION_HEADER, DesktopSessionMiddleware
from netconsole.backend.v2_persistent_collection_admission import open_catalog_collection_scheduler
from netconsole.backend.v2_persistent_fit_ap_optical import install_persistent_fit_ap_optical_route
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task
from netconsole.services.export.export_job import ExportCancelled
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401


@pytest.fixture
def captured(ordinary):
    f = ordinary
    query = dict(site_id=str(f.site.site_id), requested_launch_id=f.launch,
                 fit_ap_id=str(f.ap), address_id=str(f.backup))
    headers = {DESKTOP_SESSION_HEADER: "b" * 32}
    tasks = []
    with open_catalog_collection_scheduler() as scheduler:
        app = FastAPI()
        app.add_middleware(DesktopSessionMiddleware, token="b" * 32)
        view = _ReadOnlySite(f.site.directory, f.site.site_id, Event(), domains=("static",))
        install_persistent_fit_ap_optical_route(app, view, f.launch, runtime_owner=f.coordinator, scheduler=scheduler)
        with TestClient(app) as client:
            for token, power in (("1" * 32, b"-7.55"), ("2" * 32, b"-11.11")):
                f.host.output = f.payload.replace(b"-7.55", power)
                prepared = f.private({"command": "prepare-runtime-collection", "operation": "fit-ap",
                    "request_id": token, "site_id": str(f.site.site_id), "launch_id": f.launch,
                    "device_id": str(f.ap), "address_id": str(f.backup)})
                assert prepared["status"] == "prepared"
                assert f.private({"command": "provide-fit-ap-credential", "request_id": token,
                    "scope": prepared["scope"], "port": 22, "username": "fixture",
                    "password": "test-only-secret"})["status"] == "accepted"
                response = client.post("/api/v2/integer/catalog/fit-ap-optical/collect", params=query,
                                       headers=headers | {"x-netconsole-optical-request": token})
                assert response.status_code == 200, response.text
                tasks.append(int(response.json()["task_id"]))
    with f.runtime.hold_site() as (site, root, _):
        item = read_collection_history_task(site, tasks[0])
        selection = FitApReplaySelection(site.site_id, f.ap, f.backup, f.ac, item.task_id,
            item.session_id, item.observed_at_ns, item.observed_at_ns + 1, item.raw_receipt_sha256)
    return f, selection, item


def snapshot(f):
    stores = {p.name: p.read_bytes() for p in f.site.directory.iterdir()
              if p.is_file() and p.suffix in {".sqlite3", ".sqlite", ".db"}}
    assert len(stores) == 4
    return stores


def test_replay_retains_original_ac_and_facts_not_new_current(captured, tmp_path):
    from netconsole import export_worker
    f, selection, _ = captured
    current, _ = f.coordinator.read_current(fit_ap_id=f.ap, address_id=f.backup, after="", limit=10)
    assert current[0][5] == -11.11
    with closing(f.site._open("static", writable=True)) as db, db:
        db.execute("UPDATE fit_ap_ac SET ac_id=? WHERE fit_ap_id=?", (f.other_ac, f.ap))
    before, calls = snapshot(f), list(f.calls)
    artifact = tmp_path / "synthetic-fit-ap-replay.md"
    with f.runtime.hold_site() as (site, root, _):
        report = read_fit_ap_replay(site, root, selection)
        assert report["ac_id"] == str(f.ac)
        assert report["observations"][0]["rx_dbm"] == -7.55
        spec = fit_ap_replay_export_spec(site, root, selection, artifact_path=artifact)
    job = spec.to_job("replay-report").with_runtime_paths(tmp_path=str(artifact) + ".tmp", cancel_path="")
    assert export_worker.run_job(job) == 0
    text = artifact.read_text(encoding="utf-8")
    assert json.loads(text[text.index("{"):]) == report
    for forbidden in ("test-only-secret", "payload_base64", "receipt_base64", "192.0.2.", str(f.site.directory)):
        assert forbidden not in text
    assert report["raw_reference"]["locator"].startswith("fit_ap_optical/session-")
    assert not artifact.with_suffix(".md.tmp").exists()
    assert snapshot(f) == before and f.calls == calls
    print("SYNTHETIC_REPORT_BEGIN\n" + text + "SYNTHETIC_REPORT_END")


@pytest.mark.parametrize("field", ["session_id", "fit_ap_id", "address_id", "ac_id", "task_id", "site_id", "receipt_sha256", "from_ns", "before_ns"])
def test_exact_selection_rejects_stale_or_other_subject(captured, field):
    f, selection, item = captured
    changes = {field: getattr(selection, field) + 1} if field != "receipt_sha256" else {field: "f" * 64}
    if field == "from_ns":
        changes["before_ns"] = selection.before_ns + 1
    if field == "before_ns":
        changes = {"from_ns": selection.from_ns - 1, "before_ns": item.observed_at_ns}
    before = snapshot(f)
    with f.runtime.hold_site() as (site, root, _), pytest.raises((LookupError, PermissionError)):
        read_fit_ap_replay(site, root, replace(selection, **changes))
    assert snapshot(f) == before


def test_missing_raw_is_explicit_and_never_exports_current(captured, tmp_path):
    f, selection, item = captured
    raw = f.site.directory / "raw" / item.raw_locator
    data = raw.read_bytes()
    raw.unlink()  # Owned synthetic fixture only.
    artifact = tmp_path / "missing.md"
    try:
        with f.runtime.hold_site() as (site, root, _):
            assert read_fit_ap_replay(site, root, selection)["status"] == "RAW_MISSING"
            with pytest.raises(FileNotFoundError, match="Raw is missing"):
                fit_ap_replay_export_spec(site, root, selection, artifact_path=artifact)
    finally:
        raw.write_bytes(data)
    assert not artifact.exists()


def test_corrupt_raw_and_task_are_not_reported_as_missing(captured):
    f, selection, item = captured
    raw = f.site.directory / "raw" / item.raw_locator
    data = raw.read_bytes()
    try:
        raw.write_bytes(data + b"tamper")
        with f.runtime.hold_site() as (site, root, _), pytest.raises(ValueError):
            read_fit_ap_replay(site, root, selection)
    finally:
        raw.write_bytes(data)
    with closing(f.site._open("tasks", writable=True)) as db, db:
        db.execute("UPDATE tasks SET state='FAILED' WHERE task_id=?", (selection.task_id,))
    with f.runtime.hold_site() as (site, root, _), pytest.raises(ValueError, match="Tasks"):
        read_fit_ap_replay(site, root, selection)


def test_cancel_before_read_and_during_worker_preserves_existing_artifact(captured, tmp_path, monkeypatch):
    from netconsole import export_worker
    f, selection, _ = captured
    artifact = tmp_path / "cancel.md"
    with f.runtime.hold_site() as (site, root, _):
        with pytest.raises(ExportCancelled):
            fit_ap_replay_export_spec(site, root, selection, artifact_path=artifact, should_cancel=lambda: True)
        spec = fit_ap_replay_export_spec(site, root, selection, artifact_path=artifact)
    assert not artifact.exists()
    artifact.write_text("existing good artifact", encoding="utf-8")
    cancel = tmp_path / "cancel.flag"
    partial = tmp_path / "cancel.tmp"
    job = spec.to_job("cancel-report").with_runtime_paths(tmp_path=str(partial), cancel_path=str(cancel))
    events = []
    def emit(event):
        events.append(event)
        if event["type"] == "progress" and partial.exists():
            cancel.touch()
    monkeypatch.setattr(export_worker, "_emit", emit)
    assert export_worker.run_job(job) == 2
    assert artifact.read_text(encoding="utf-8") == "existing good artifact"
    assert not partial.exists()
    assert not any(e["type"] == "finished" for e in events)


def test_expired_lease_never_returns_or_exports_success(captured, tmp_path):
    f, selection, _ = captured
    with f.runtime.hold_site() as (site, root, _):
        expired_site = site
        expired_root = root
    artifact = tmp_path / "expired.md"
    with pytest.raises(PermissionError, match="lease ended"):
        fit_ap_replay_export_spec(expired_site, expired_root, selection, artifact_path=artifact)
    assert not artifact.exists()
