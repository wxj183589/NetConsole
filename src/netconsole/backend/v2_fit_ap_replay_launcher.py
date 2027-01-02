"""Supervise an already prepared internal FIT replay task; no public admission.

Only the trusted composition layer may supply the internal tasks directory.
Neither this directory nor a prepared snapshot is business authorization.
"""
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryFile
from time import monotonic

from netconsole.application.rail_transit.v2_fit_ap_replay_xlsx import (
    ARTIFACT_TYPE, MEDIA_TYPE, FitReplayExportTask,
)
from netconsole.backend.v2_fit_ap_replay_export_worker import FitReplayArtifact, main as worker_main
from netconsole.services.export.export_job import ExportCancelled, check_export_cancelled
from netconsole.services.job_center.process_budget import default_process_budget
from netconsole.services.job_center.windows_process_tree import windows_process_tree_factory

_MAX_RECEIPT = 16 * 1024
_WORKER_TIMEOUT = 120


def worker_command(task_path):
    arguments = [] if getattr(sys, "frozen", False) else ["-m", "netconsole.backend.v2_product_entrypoint"]
    return [sys.executable, *arguments, "--fit-replay-xlsx-worker", "--task", str(task_path)]


def launch_fit_replay(task, internal_tasks_directory, cancel):
    """Run once in a fresh per-task directory, returning unsigned metadata only.

    Failure evidence remains owned by this task. No retries, DB writes, download
    URL or UI success state are created here. Task IDs come from the caller.
    """
    if type(task) is not FitReplayExportTask:
        raise TypeError("a prepared FIT replay task is required")
    task = FitReplayExportTask.from_dict(task.to_dict())
    root = Path(internal_tasks_directory)
    if not root.is_absolute() or not root.is_dir() or root.is_symlink() or root.resolve() != root:
        raise ValueError("an existing canonical internal tasks directory is required")
    check_export_cancelled(cancel.is_set)
    work = root / f"fit-replay-{task.task_id}"
    work.mkdir()  # Exclusive: never reuse or overwrite another task's evidence.
    task_path = work / "task.json"
    with task_path.open("x", encoding="utf-8") as stream:
        json.dump(task.to_dict(), stream, ensure_ascii=True)
    budget = default_process_budget().reserve()
    try:
        with TemporaryFile(dir=work) as stdout, subprocess.Popen(
            worker_command(task_path), stdin=subprocess.DEVNULL, stdout=stdout,
            stderr=subprocess.DEVNULL, shell=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        ) as process:
            guard = None
            try:
                try:
                    guard = windows_process_tree_factory(process)
                except OSError:
                    if process.poll() is None:
                        raise
                deadline = monotonic() + _WORKER_TIMEOUT
                while process.poll() is None:
                    if cancel.wait(0.1):
                        (work / "cancel").touch(exist_ok=True)
                        try:
                            process.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            process.kill()
                        raise ExportCancelled("FIT replay export cancelled")
                    if monotonic() >= deadline:
                        raise TimeoutError("FIT replay export timed out")
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                if guard is not None:
                    guard.close()
            check_export_cancelled(cancel.is_set)
            if process.returncode != 0:
                raise ValueError("FIT replay worker did not finish successfully")
            stdout.seek(0)
            data = stdout.read(_MAX_RECEIPT + 1)
    finally:
        budget.release()
    if len(data) > _MAX_RECEIPT:
        raise ValueError("oversized FIT replay receipt")
    events = [json.loads(line) for line in data.splitlines() if line.strip()]
    if (len(events) != 1 or events[0].get("type") != "finished"
            or events[0].get("job_id") != str(task.task_id)):
        raise ValueError("unrelated FIT replay receipt")
    receipt = events[0].get("result")
    expected_keys = set(FitReplayArtifact.__dataclass_fields__)
    if type(receipt) is not dict or set(receipt) != expected_keys:
        raise ValueError("invalid FIT replay receipt")
    expected = {"task_id": str(task.task_id), "artifact_type": ARTIFACT_TYPE,
                "display_name": "FIT-AP 历史回放.xlsx", "media_type": MEDIA_TYPE}
    output = work / "report.xlsx"
    if (any(receipt[key] != value for key, value in expected.items()) or output.is_symlink()
            or not output.is_file() or type(receipt["size_bytes"]) is not int
            or receipt["size_bytes"] <= 0 or receipt["size_bytes"] != output.stat().st_size
            or type(receipt["row_count"]) is not int
            or receipt["row_count"] != len(json.loads(task.snapshot_json)["observations"])):
        raise ValueError("FIT replay artifact differs from receipt")
    with output.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    if digest != receipt["sha256"]:
        raise ValueError("FIT replay artifact digest differs")
    return FitReplayArtifact(**{**receipt, "task_id": task.task_id})
