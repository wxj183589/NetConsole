"""Source-mode internal FIT worker. No Product admission or Artifact signing.

A trusted application owner stages task.json in its own per-task directory and
launches this module. Only report.xlsx, report.part and cancel there are used.
"""
from argparse import ArgumentParser
from dataclasses import asdict, dataclass
from hashlib import file_digest
import json
from pathlib import Path

from netconsole.application.rail_transit.v2_fit_ap_replay_xlsx import (
    ARTIFACT_TYPE, MEDIA_TYPE, MAX_SNAPSHOT_BYTES, FitReplayExportTask, fit_replay_xlsx_spec,
)
from netconsole.services.export.export_handlers import run_generic_export_handler
from netconsole.services.export.export_job import ExportCancelled, check_export_cancelled
from netconsole.services.job_center.job_events import cancelled_event, error_event, finished_event


@dataclass(frozen=True, slots=True)
class FitReplayArtifact:
    task_id: int
    artifact_type: str
    display_name: str
    media_type: str
    size_bytes: int
    sha256: str
    row_count: int


def execute_task(task_path):
    task_path = Path(task_path)
    if not task_path.is_absolute() or task_path.name != "task.json" or task_path.is_symlink():
        raise ValueError("invalid FIT worker task path")
    with task_path.open("rb") as stream:
        data = stream.read(2 * MAX_SNAPSHOT_BYTES + 1)
    if not data or len(data) > 2 * MAX_SNAPSHOT_BYTES:
        raise ValueError("invalid FIT worker task size")
    task = FitReplayExportTask.from_dict(json.loads(data))
    work = task_path.parent
    output, partial, cancel = (work / name for name in ("report.xlsx", "report.part", "cancel"))
    if any(path.is_symlink() for path in (output, partial, cancel)) or output.exists() or partial.exists():
        raise ValueError("FIT worker requires an unused internal artifact location")
    try:
        check_export_cancelled(cancel.exists)
        spec = fit_replay_xlsx_spec(task, output)
        job = spec.to_job(str(task.task_id)).with_runtime_paths(tmp_path=str(partial), cancel_path=str(cancel))
        result = run_generic_export_handler(job, should_cancel=cancel.exists)
        with output.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        return FitReplayArtifact(task.task_id, ARTIFACT_TYPE, "FIT-AP 历史回放.xlsx", MEDIA_TYPE,
                                 output.stat().st_size, digest, result["row_count"])
    finally:
        partial.unlink(missing_ok=True)


def main(argv=None):
    parser = ArgumentParser()
    parser.add_argument("--task", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        artifact = execute_task(args.task)
    except ExportCancelled:
        event, code = cancelled_event("", "FIT 回放报告已取消"), 2
    except Exception:
        event, code = error_event("", "FIT 回放报告生成失败"), 1
    else:
        event, code = finished_event(str(artifact.task_id),
                                     {**asdict(artifact), "task_id": str(artifact.task_id)}), 0
    print(json.dumps(event, ensure_ascii=True), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
