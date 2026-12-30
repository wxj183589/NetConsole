from __future__ import annotations

from netconsole.services.job_center.job_context import JobContext
from netconsole.services.network_profile_job import run_network_profile_store
from netconsole.services.network_tools.job_handlers import HANDLERS as NETWORK_TOOL_HANDLERS


def network_profile_store(context: JobContext) -> dict[str, object]:
    return run_network_profile_store(
        context.params,
        context.progress_callback,
        context.should_cancel,
    )

HANDLERS = {"network_profile_store": network_profile_store, **NETWORK_TOOL_HANDLERS}
