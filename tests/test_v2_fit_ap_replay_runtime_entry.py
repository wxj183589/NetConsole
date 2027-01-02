"""Exercise Product entry through the FIT launcher, not the old Worker suite."""
from contextlib import closing
from pathlib import Path
import json
import os
import subprocess
import sys
from threading import Event

from openpyxl import load_workbook
import pytest

from netconsole.application.rail_transit.v2_fit_ap_replay_xlsx import FitReplayExportOwner
from netconsole.backend.v2_fit_ap_replay_launcher import launch_fit_replay, worker_command
from netconsole.services.export.export_job import ExportCancelled
from test_v2_fit_ap_replay_export import captured, snapshot  # noqa: F401
from test_v2_product_runtime_optical import ordinary  # noqa: F401
from test_v2_persistent_fit_ap import enrolled_fit_ap  # noqa: F401


def test_fit_launcher_runs_product_subprocess_and_checks_xlsx(captured, tmp_path):
    f, selection, _ = captured
    before = snapshot(f)
    task = FitReplayExportOwner(f.runtime).prepare(selection, task_id=9007199254740993)
    receipt = launch_fit_replay(task, tmp_path.resolve(), Event())
    artifact = tmp_path / f"fit-replay-{task.task_id}" / "report.xlsx"
    assert receipt.task_id == task.task_id and receipt.size_bytes == artifact.stat().st_size
    with closing(load_workbook(artifact)) as book:
        row = dict(zip((cell.value for cell in book.active[1]), (cell.value for cell in book.active[2])))
        assert row["ac_id"] == str(selection.ac_id)
        assert row["rx_dbm"] == -7.55
        assert row["receipt_sha256"] == selection.receipt_sha256
    with pytest.raises(FileExistsError):
        launch_fit_replay(task, tmp_path.resolve(), Event())
    cancel = Event()
    cancel.set()
    with pytest.raises(ExportCancelled):
        launch_fit_replay(task, tmp_path.resolve(), cancel)
    with pytest.raises(TypeError):
        launch_fit_replay(task.to_dict(), tmp_path.resolve(), Event())
    assert snapshot(f) == before


def test_product_entry_rejects_wrong_modes_and_unprepared_inputs(tmp_path):
    task = tmp_path / "task.json"
    task.write_text(json.dumps({"owner": "VEHICLE_QUALITY_REPORT", "destination_path": "bad.xlsx"}))
    command = [sys.executable, "-B", "-m", "netconsole.backend.v2_product_entrypoint"]
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    for args in (["--wrong-fit-mode", "--task", str(task)],
                 ["--fit-replay-xlsx-worker", "--task", str(task)],
                 ["--fit-replay-xlsx-worker", "--job", str(task)],
                 ["--export-worker", "--job", str(task)]):
        result = subprocess.run([*command, *args], capture_output=True, text=True,
                                encoding="utf-8", timeout=30, env=env)
        assert result.returncode != 0
        assert not (tmp_path / "report.xlsx").exists()
        assert not (tmp_path / "report.part").exists()


def test_frozen_command_and_build_graph_use_product_entry(monkeypatch, tmp_path):
    from scripts.build import clean_build_spec
    entry = Path(__file__).resolve().parents[1] / "src/netconsole/backend/v2_product_entrypoint.py"
    # The graph walker uses the same entry selected by the V2 build configuration.
    monkeypatch.setattr(clean_build_spec, "backend_entry_file", lambda: entry)
    graph = clean_build_spec.build_runtime_module_map()
    assert "netconsole.backend.v2_fit_ap_replay_launcher" in graph
    assert "netconsole.backend.v2_fit_ap_replay_export_worker" in graph
    assert "netconsole.application.rail_transit.v2_fit_ap_replay_xlsx" in graph
    assert "netconsole.backend.v2_product_export_worker" in graph
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert worker_command(tmp_path / "task.json") == [sys.executable,
        "--fit-replay-xlsx-worker", "--task", str(tmp_path / "task.json")]
