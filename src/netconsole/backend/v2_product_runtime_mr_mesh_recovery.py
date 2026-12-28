"""Cancel MR/MESH admissions that never reached native dispatch."""

from logging import getLogger
from sqlite3 import DatabaseError

from netconsole.repositories.v2_online_mr_sessions import (
    ONLINE_MR_PRE_DISPATCH_RECOVERY_ERROR,
    read_online_mr_pre_dispatch_recovery_candidates,
    recover_online_mr_pre_dispatch_round,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    finish_collection_task,
    read_collection_history_task,
    read_collection_task,
    read_unfinished_collection_admissions_page,
)

_logger = getLogger(__name__)
_OPERATIONS = ("MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY")
_PAGE_SIZE = 64


def recover_prior_mr_mesh_pre_dispatch_tasks(runtime) -> tuple[int, int]:
    """Cancel exact local MR/MESH admissions left before dispatch by an exited owner.

    Only ADMITTED tasks are safe to cancel. DISPATCH_CLAIMED and RUNNING tasks
    may have a live SSH child or Raw response, so they remain untouched for
    their exact owner or operator recovery path.
    """
    recovered = unconfirmed = 0
    try:
        with runtime.hold_site(exclusive=True) as (site, _root, _held), runtime.hold_local_source(site) as identity:
            after_task_id = 0
            while True:
                candidates = read_online_mr_pre_dispatch_recovery_candidates(
                    site, current_launch_id=runtime.launch_id, source_id=identity.source_id,
                    generation_id=identity.generation_id, after_task_id=after_task_id, limit=_PAGE_SIZE,
                )
                for task_id, session_id in candidates:
                    after_task_id = task_id
                    try:
                        if recover_online_mr_pre_dispatch_round(
                            site, task_id=task_id, session_id=session_id, current_launch_id=runtime.launch_id,
                            source_id=identity.source_id, generation_id=identity.generation_id,
                        ):
                            recovered += 1
                    except (OSError, RuntimeError, ValueError, TypeError, DatabaseError, PermissionError) as exc:
                        unconfirmed += 1
                        _logger.warning(
                            "Online MR pre-dispatch round recovery unconfirmed task_id=%s reason=%s",
                            task_id, type(exc).__name__,
                        )
                if len(candidates) < _PAGE_SIZE:
                    break
            for operation in _OPERATIONS:
                after_task_id = 0
                while True:
                    admissions = read_unfinished_collection_admissions_page(
                        site, operation=operation, after_task_id=after_task_id, limit=_PAGE_SIZE,
                    )
                    for admission in admissions:
                        after_task_id = admission.task_id
                        if (admission.source_id, admission.generation_id) != (
                            identity.source_id, identity.generation_id,
                        ):
                            continue
                        try:
                            task = read_collection_task(site, admission.task_id)
                            if task is None or (task.session_id, task.operation) != (
                                admission.session_id, operation,
                            ):
                                raise PermissionError("stale MR/MESH Task identity changed")
                            if task.state != "ADMITTED":
                                continue
                            if read_collection_history_task(site, admission.task_id) is not None:
                                raise PermissionError("pre-dispatch MR/MESH Task already has History")
                            online_recovered = operation == "MR_MESH_LINK" and recover_online_mr_pre_dispatch_round(
                                site, task_id=admission.task_id, session_id=admission.session_id,
                                current_launch_id=runtime.launch_id, source_id=identity.source_id,
                                generation_id=identity.generation_id,
                            )
                            if not online_recovered:
                                finish_collection_task(
                                    site, admission, outcome="CANCELLED", error_code=ONLINE_MR_PRE_DISPATCH_RECOVERY_ERROR,
                                )
                            task = read_collection_task(site, admission.task_id)
                            history = read_collection_history_task(site, admission.task_id)
                            if (task is None or history is None
                                    or (task.session_id, task.operation, task.state, task.outcome, task.completed_at_ns)
                                    != (admission.session_id, operation, "CANCELLED", "CANCELLED", history.observed_at_ns)
                                    or (history.task_id, history.session_id, history.site_id, history.operation,
                                        history.source_id, history.generation_id, history.device_id,
                                        history.address_id, history.role, history.outcome, history.fact_count,
                                        history.raw_receipt_sha256, history.raw_file_id, history.receipt_file_id,
                                        history.raw_locator)
                                    != (admission.task_id, admission.session_id, site.site_id, operation,
                                        admission.source_id, admission.generation_id, admission.device_id,
                                        admission.address_id, admission.role, "CANCELLED", None, None, None, None, None)):
                                raise PermissionError("stale MR/MESH cancellation readback differs")
                            recovered += 1
                        except (OSError, RuntimeError, ValueError, TypeError, DatabaseError, PermissionError) as exc:
                            unconfirmed += 1
                            _logger.warning(
                                "MR/MESH pre-dispatch recovery unconfirmed task_id=%s reason=%s",
                                admission.task_id, type(exc).__name__,
                            )
                    if len(admissions) < _PAGE_SIZE:
                        break
    except (OSError, RuntimeError, ValueError, TypeError, DatabaseError, PermissionError) as exc:
        _logger.warning("MR/MESH pre-dispatch recovery unavailable: %s", type(exc).__name__)
        return recovered, max(unconfirmed, 1)
    return recovered, unconfirmed
