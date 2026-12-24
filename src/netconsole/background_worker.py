from __future__ import annotations

import argparse
import io
import json
import sys
from collections.abc import Mapping
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, TextIO

from netconsole.services.background_job import BackgroundJob
from netconsole.services.job_center.job_events import log_event, progress_event
from netconsole.services.job_center.job_runner import run_job as run_center_job
from netconsole.services.job_center.job_models import JobResult
from netconsole.services.job_center.worker_protocol import (
    WorkerProtocolFrameTooLarge,
    bind_worker_protocol_stream,
    configure_standard_streams,
    shrink_event_to_fit,
    write_event,
)
from netconsole.services.job_center.sensitive_bootstrap import (
    SensitiveBootstrap,
    SensitiveBootstrapError,
    read_sensitive_bootstrap,
)


def _emit(event: dict[str, Any]) -> None:
    write_event(event)


def _should_cancel(job: BackgroundJob) -> bool:
    return bool(job.cancel_path and Path(job.cancel_path).exists())


def run_job(job: BackgroundJob, sensitive_bootstrap: SensitiveBootstrap | None = None) -> int:
    diagnostics = sys.stderr or getattr(sys, "__stderr__", None) or io.StringIO()

    def emit_progress(stage: str, current: int, total: int, message: object) -> None:
        details = dict(message) if isinstance(message, Mapping) else {}
        message_text = str(details.pop("message", "") if details else message or "")
        _emit(progress_event(job.job_id, stage, current, total, message_text, details=details))
        if bool(job.params.get("_emit_log_events")) and message_text:
            _emit(log_event(job.job_id, message_text, stage=stage))

    with bind_worker_protocol_stream(), redirect_stdout(diagnostics):
        result = run_center_job(
            job,
            progress_callback=emit_progress,
            should_cancel=lambda: _should_cancel(job),
            sensitive_bootstrap=sensitive_bootstrap,
        )
    return _emit_terminal_result(result, diagnostics)


def _emit_terminal_result(result: JobResult, diagnostics: TextIO) -> int:
    """写出终态帧并返回退出码；超限时先收缩重发，仍超限才发协议错误帧。"""

    try:
        _emit(result.to_event())
    except WorkerProtocolFrameTooLarge as exc:
        diagnostics.write(
            f"worker_protocol_frame_too_large frame_bytes={exc.frame_bytes} "
            f"max_frame_bytes={exc.max_frame_bytes}\n"
        )
        # 先收缩终态帧（保留类型、终态与计数）重发；只有收缩后仍超限才走协议错误兜底。
        shrunk_event = shrink_event_to_fit(result.to_event())
        if shrunk_event is not None:
            try:
                _emit(shrunk_event)
                diagnostics.write(
                    "worker_protocol_frame_shrunk "
                    f"lists={sorted(shrunk_event.get('frame_truncated') or {})}\n"
                )
                if result.ok:
                    return 0
                if result.cancelled:
                    return 2
                return 1
            except WorkerProtocolFrameTooLarge:
                pass
        try:
            _emit(
                {
                    "type": "error",
                    "job_id": result.job_id,
                    "stage": "worker_protocol",
                    "message": "Worker 终态结果超过协议帧限制。",
                    "error": "worker_protocol_frame_too_large",
                    "error_code": "WORKER_PROTOCOL_CORRUPTED",
                    "result": {
                        "error_code": "WORKER_PROTOCOL_CORRUPTED",
                        "text_integrity_reason": "worker_protocol_frame_too_large",
                        "frame_bytes": exc.frame_bytes,
                        "max_frame_bytes": exc.max_frame_bytes,
                        "worker_exit_code": 1,
                        "data_persisted": (
                            result.result.get("data_persisted")
                            if isinstance(result.result, dict)
                            else None
                        ),
                    },
                    "reason": "worker_protocol_frame_too_large",
                    "stream": "stdout",
                    "frame_bytes": exc.frame_bytes,
                    "max_frame_bytes": exc.max_frame_bytes,
                    "worker_exit_code": 1,
                    "data_persisted": (
                        result.result.get("data_persisted")
                        if isinstance(result.result, dict)
                        else None
                    ),
                    "cancelled": False,
                }
            )
        except WorkerProtocolFrameTooLarge:
            pass
        return 1
    if result.ok:
        return 0
    if result.cancelled:
        return 2
    return 1


def main(argv: list[str] | None = None) -> int:
    configure_standard_streams()
    parser = argparse.ArgumentParser(description="NetConsole background worker")
    parser.add_argument("--job", required=True, help="后台任务 JSON 文件")
    args = parser.parse_args(argv)
    with Path(args.job).open("r", encoding="utf-8") as handle:
        job = BackgroundJob.from_dict(json.load(handle))
    bootstrap = None
    if bool(job.params.get("_requires_sensitive_bootstrap")):
        try:
            bootstrap = read_sensitive_bootstrap(sys.stdin.buffer)
        except SensitiveBootstrapError as exc:
            _emit({"type": "error", "job_id": job.job_id, "error": str(exc), "message": str(exc)})
            return 1
    return run_job(job, bootstrap)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
