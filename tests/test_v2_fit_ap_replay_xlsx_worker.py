"""Actual source worker subprocess and XLSX; synthetic native capture fixture."""
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

from openpyxl import load_workbook
import pytest

from netconsole.application.rail_transit.v2_fit_ap_replay_xlsx import (
    ARTIFACT_TYPE, FitReplayExportOwner, FitReplayExportTask, prepare_fit_replay_export,
)
from netconsole.backend.v2_fit_ap_replay_export_worker import execute_task
from netconsole.services.export.export_job import ExportCancelled
from test_v2_fit_ap_replay_export import captured, snapshot  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


def stage(f, selection, work):
    task = FitReplayExportOwner(f.runtime).prepare(selection, task_id=9007199254740993)
    path = work / "task.json"
    path.write_text(json.dumps(task.to_dict(), ensure_ascii=False), encoding="utf-8")
    return task, path


def test_source_worker_generates_exact_historical_xlsx(captured, tmp_path):
    f, selection, _ = captured
    with closing(f.site._open("static", writable=True)) as db, db:
        db.execute("UPDATE fit_ap_ac SET ac_id=? WHERE fit_ap_id=?", (f.other_ac, f.ap))
    before, calls = snapshot(f), list(f.calls)
    task, path = stage(f, selection, tmp_path)
    result = subprocess.run([sys.executable, "-B", "-m", "netconsole.backend.v2_fit_ap_replay_export_worker",
                             "--task", str(path)], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, env={**os.environ,
                            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")})
    assert result.returncode == 0, result.stderr + result.stdout
    event = json.loads(result.stdout)
    assert event["type"] == "finished"
    artifact = tmp_path / "report.xlsx"
    assert artifact.read_bytes().startswith(b"PK")
    with closing(load_workbook(artifact)) as book:
        sheet = book.active
        row = dict(zip((cell.value for cell in sheet[1]), (cell.value for cell in sheet[2])))
        assert row["ac_id"] == str(f.ac)
        assert row["rx_dbm"] == -7.55
        assert row["task_id"] == str(selection.task_id)
        assert row["receipt_sha256"] == selection.receipt_sha256
        assert row["from_ns"] == str(selection.from_ns)
        assert row["before_ns"] == str(selection.before_ns)
        assert sheet.freeze_panes == "A2" and sheet.auto_filter.ref
        assert not any(cell.data_type == "f" for cells in sheet for cell in cells)
        text = str(list(sheet.values))
        assert "test-only-secret" not in text and str(f.site.directory) not in text
    receipt = event["result"]
    assert receipt["artifact_type"] == ARTIFACT_TYPE
    assert receipt["size_bytes"] == artifact.stat().st_size
    assert receipt["sha256"] == sha256(artifact.read_bytes()).hexdigest()
    assert snapshot(f) == before and f.calls == calls
    assert not (tmp_path / "report.part").exists()
    assert FitReplayExportTask.from_dict(task.to_dict()) == task


def test_rejects_inexact_selection_and_tampered_task(captured, tmp_path):
    f, selection, _ = captured
    before = snapshot(f)
    with f.runtime.hold_site() as (site, root, _):
        for field in ("ac_id", "task_id", "session_id", "from_ns"):
            changes = {field: getattr(selection, field) + 1}
            if field == "from_ns":
                changes["before_ns"] = selection.before_ns + 1
            with pytest.raises((LookupError, PermissionError)):
                prepare_fit_replay_export(site, root, replace(selection, **changes), task_id=71)
    task, path = stage(f, selection, tmp_path)
    for change in ({"owner": "VEHICLE_QUALITY_REPORT"}, {"destination_path": "forbidden.xlsx"},
                   {"snapshot_sha256": "f" * 64}, {"task_id": True},
                   {"selection": {**task.to_dict()["selection"], "ac_id": selection.ac_id + 1}}):
        path.write_text(json.dumps({**task.to_dict(), **change}), encoding="utf-8")
        with pytest.raises((TypeError, ValueError)):
            execute_task(path)
    assert not (tmp_path / "report.xlsx").exists()
    assert snapshot(f) == before


def test_cancel_and_existing_artifact_are_fail_closed(captured, tmp_path):
    f, selection, _ = captured
    _, path = stage(f, selection, tmp_path)
    (tmp_path / "cancel").touch()
    with pytest.raises(ExportCancelled):
        execute_task(path)
    artifact = tmp_path / "report.xlsx"
    assert not artifact.exists() and not (tmp_path / "report.part").exists()
    artifact.write_bytes(b"existing artifact")
    with pytest.raises(ValueError, match="unused"):
        execute_task(path)
    assert artifact.read_bytes() == b"existing artifact"
