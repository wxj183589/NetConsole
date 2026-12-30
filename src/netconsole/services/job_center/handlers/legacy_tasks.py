"""Retired V1 task entry point.

NetConsole V2 production handlers are registered through ``Job Registry``.
This module intentionally contains no task implementation; the rejecting
function is retained only so stale external callers fail explicitly instead
of accidentally executing a V1 task.
"""

from __future__ import annotations

from typing import Any, Callable

from netconsole.services.background_job import BackgroundJob
from netconsole.services.job_center.job_context import BackgroundTaskCancelled as JobCenterTaskCancelled

ProgressCallback = Callable[[str, int, int, str], None]
CancelCallback = Callable[[], bool]


class BackgroundTaskCancelled(JobCenterTaskCancelled):
    pass


def run_background_task(
    job: BackgroundJob,
    progress_callback: ProgressCallback | None = None,
    should_cancel: CancelCallback | None = None,
) -> dict[str, Any]:
    """Reject the retired V1 dispatch path; use Job Runner for V2 tasks."""

    del progress_callback, should_cancel
    job.validate()
    raise ValueError(f"不支持的后台任务类型（V1 入口已退役）：{job.task_type}")


__all__ = ["BackgroundTaskCancelled", "run_background_task"]
