"""Recover exact MR/MESH evidence left by an exited product owner."""

from contextlib import ExitStack
from logging import getLogger
from sqlite3 import DatabaseError

from netconsole.repositories.v2_online_mr_sessions import (
    ONLINE_MR_PRE_DISPATCH_RECOVERY_ERROR,
    confirm_recovered_online_mr_terminal_round,
    read_online_mr_pre_dispatch_recovery_candidates,
    read_online_mr_terminal_recovery_candidates,
    recover_online_mr_pre_dispatch_round,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    finish_collection_task,
    read_collection_history_task,
    read_collection_task,
    read_unfinished_collection_admissions_page,
)
from netconsole.services.online_mr.v2_native_mesh_projection import MAX_MR_MESH_RAW

_logger = getLogger(__name__)
_OPERATIONS = ("MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY")
_PAGE_SIZE = 64


def _recover_online_mr_terminal_rounds(site, root, *, current_launch_id, source_id, generation_id):
    from netconsole.backend.v2_product_runtime_mr_history import _read_pinned_command_pair, _verified_command

    scope = dict(current_launch_id=current_launch_id, source_id=source_id, generation_id=generation_id)
    recovered = unconfirmed = after_task_id = 0
    try:
        while True:
            candidates = read_online_mr_terminal_recovery_candidates(
                site, after_task_id=after_task_id, limit=_PAGE_SIZE, **scope,
            )
            for task_id, session_id, online_session_id in candidates:
                after_task_id = task_id
                try:
                    item = read_collection_history_task(site, task_id)
                    if (item is None or (item.session_id, item.operation, item.source_id, item.generation_id)
                            != (session_id, "MR_MESH_LINK", source_id, generation_id)
                            or item.outcome not in {"OBSERVED", "RAW_ONLY", "FAILED"}):
                        raise PermissionError("Online MR terminal History binding changed")
                    if item.outcome == "FAILED":
                        with ExitStack() as held:
                            _, raw, receipt = _read_pinned_command_pair(
                                site, root, item, held, domain_name="mr_mesh_link", max_raw=MAX_MR_MESH_RAW,
                            )
                            confirm_recovered_online_mr_terminal_round(
                                site, online_session_id, item, failed_raw=(raw, receipt), **scope,
                            )
                    else:
                        command = _verified_command(site, root, item, allow_raw_only=True)
                        confirm_recovered_online_mr_terminal_round(
                            site, online_session_id, item, observed_address=command["observed_address"], **scope,
                        )
                    recovered += 1
                except (OSError, RuntimeError, ValueError, TypeError, DatabaseError, LookupError) as exc:
                    unconfirmed += 1
                    _logger.warning("Online MR terminal round unconfirmed task_id=%s reason=%s", task_id, type(exc).__name__)
            if len(candidates) < _PAGE_SIZE:
                break
    except (OSError, RuntimeError, ValueError, TypeError, DatabaseError) as exc:
        _logger.warning("Online MR terminal round recovery page unavailable: %s", type(exc).__name__)
        return
    if unconfirmed or recovered:
        _logger.info("Online MR terminal round recovery recovered=%d unconfirmed=%d", recovered, unconfirmed)


def recover_prior_mr_mesh_pre_dispatch_tasks(runtime) -> tuple[int, int]:
    """Cancel exact local MR/MESH admissions left before dispatch by an exited owner.

    Confirm separately any already committed Online MR evidence. Return the
    pre-dispatch cancellation counts used by the existing startup caller.
    """
    recovered = unconfirmed = 0
    try:
        with runtime.hold_site(exclusive=True) as (site, root, _held), runtime.hold_local_source(site) as identity:
            _recover_online_mr_terminal_rounds(
                site, root, current_launch_id=runtime.launch_id, source_id=identity.source_id,
                generation_id=identity.generation_id,
            )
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
