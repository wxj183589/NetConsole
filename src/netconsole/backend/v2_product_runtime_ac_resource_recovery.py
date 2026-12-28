"""Cold recovery for AC FIT-AP resource admissions left by an exited owner."""

from logging import getLogger
from sqlite3 import DatabaseError

from netconsole.repositories.v2_ac_resource_resident_origins import read_resident_ac_task_ids
from netconsole.repositories.v2_persistent_collection_tasks import (
    finish_collection_task, read_collection_history_task, read_collection_task,
    read_unfinished_collection_admissions_page,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import fit_ap_resource_fact_exists

_logger = getLogger(__name__)
_OPERATION = "AC_FIT_AP_RESOURCES"
_RECOVERY_ERROR = "OWNER_EXITED_BEFORE_TERMINAL"
_PAGE_SIZE = 64


def recover_prior_ac_resource_tasks(runtime) -> tuple[int, int]:
    """Fail closed stale AC tasks after acquiring the exclusive owner fence.

    Existing Raw and receipt files are deliberately left untouched. They do not
    prove that a complete resource snapshot was captured or published.
    """
    recovered = unconfirmed = 0
    try:
        with runtime.hold_site(exclusive=True) as (site, _root, _held):
            with runtime.hold_local_source(site):
                after_task_id = 0
                while True:
                    admissions = read_unfinished_collection_admissions_page(
                        site, operation=_OPERATION, after_task_id=after_task_id, limit=_PAGE_SIZE,
                    )
                    if not admissions:
                        break
                    resident_ids = read_resident_ac_task_ids(site, tuple(admission.task_id for admission in admissions))
                    for admission in admissions:
                        after_task_id = admission.task_id
                        if admission.task_id in resident_ids:
                            continue
                        try:
                            # A History row or an already published Fact is a
                            # conflicting partial outcome. Preserve it for review.
                            if (read_collection_history_task(site, admission.task_id) is not None
                                    or fit_ap_resource_fact_exists(site, task_id=admission.task_id)):
                                raise PermissionError("stale AC resource task has partial History or Fact evidence")
                            finish_collection_task(
                                site, admission, outcome="FAILED", error_code=_RECOVERY_ERROR,
                            )
                            task = read_collection_task(site, admission.task_id)
                            history = read_collection_history_task(site, admission.task_id)
                            if (task is None or history is None
                                    or (task.session_id, task.operation, task.state, task.outcome, task.completed_at_ns)
                                    != (admission.session_id, _OPERATION, "FAILED", "FAILED", history.observed_at_ns)
                                    or (history.task_id, history.session_id, history.site_id, history.operation,
                                        history.source_id, history.generation_id, history.device_id,
                                        history.address_id, history.role, history.outcome, history.fact_count,
                                        history.raw_receipt_sha256, history.raw_file_id, history.receipt_file_id,
                                        history.raw_locator)
                                    != (admission.task_id, admission.session_id, site.site_id, _OPERATION,
                                        admission.source_id, admission.generation_id, admission.device_id,
                                        admission.address_id, admission.role, "FAILED", None, None, None, None, None)):
                                raise PermissionError("stale AC resource failure terminal readback differs")
                            recovered += 1
                        except (OSError, RuntimeError, ValueError, TypeError, DatabaseError, PermissionError) as exc:
                            unconfirmed += 1
                            _logger.warning(
                                "AC resource stale task recovery unconfirmed task_id=%s reason=%s",
                                admission.task_id, type(exc).__name__,
                            )
                    if len(admissions) < _PAGE_SIZE:
                        break
    except (OSError, RuntimeError, ValueError, TypeError, DatabaseError, PermissionError) as exc:
        _logger.warning("AC resource stale task recovery unavailable: %s", type(exc).__name__)
        return recovered, max(unconfirmed, 1)
    return recovered, unconfirmed
