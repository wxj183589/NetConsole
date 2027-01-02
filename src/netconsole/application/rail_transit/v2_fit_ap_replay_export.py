"""Exact-subject, read-only FIT-AP replay for the existing Export Process.

The spec targets an internal Artifact, never a user's final destination.
No collector, Current publisher, Router or storage schema is introduced.
"""
from dataclasses import dataclass
import json
import re

from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import (
    _power, _read_verified_native_optical_record,
)
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history_task, read_collection_task,
)
from netconsole.services.export.export_job import check_export_cancelled
from netconsole.services.export.export_task_builders import markdown_text_spec


@dataclass(frozen=True, slots=True)
class FitApReplaySelection:
    site_id: int
    fit_ap_id: int
    address_id: int
    ac_id: int
    task_id: int
    session_id: int
    from_ns: int
    before_ns: int
    receipt_sha256: str

    def __post_init__(self):
        for value in (self.site_id, self.fit_ap_id, self.address_id, self.ac_id,
                      self.task_id, self.session_id, self.from_ns, self.before_ns):
            require_id(value)
        if (not self.from_ns < self.before_ns
                or self.before_ns - self.from_ns > 31 * 86400 * 10**9
                or type(self.receipt_sha256) is not str
                or re.fullmatch("[0-9a-f]{64}", self.receipt_sha256) is None):
            raise ValueError("invalid exact FIT-AP replay selection")


def read_fit_ap_replay(site, root, selection, *, should_cancel=None):
    """Reconcile Tasks/History/Raw, never substitute today's Current or AC.

    Missing Raw is distinct from invalid evidence. The time window uses the
    existing local History completion-time basis, not the capture timestamp.
    """
    if type(selection) is not FitApReplaySelection or site.site_id != selection.site_id:
        raise PermissionError("FIT-AP replay site differs")
    check_export_cancelled(should_cancel)
    if not site.active():
        raise PermissionError("FIT-AP replay lease ended")
    item = read_collection_history_task(site, selection.task_id)
    if item is None or (item.site_id, item.device_id, item.address_id, item.task_id, item.session_id,
                        item.operation, item.outcome, item.raw_receipt_sha256) != (
        selection.site_id, selection.fit_ap_id, selection.address_id, selection.task_id,
        selection.session_id, "FIT_AP_OPTICAL", "OBSERVED", selection.receipt_sha256,
    ) or not selection.from_ns <= item.observed_at_ns < selection.before_ns:
        raise LookupError("FIT-AP replay selection is stale or outside the exact time window")
    task = read_collection_task(site, selection.task_id)
    if task is None or (task.task_id, task.session_id, task.operation, task.state, task.outcome,
                        task.completed_at_ns, task.fact_count, task.raw_receipt_sha256) != (
        item.task_id, item.session_id, item.operation, "COMPLETED", "OBSERVED",
        item.observed_at_ns, item.fact_count, item.raw_receipt_sha256,
    ):
        raise ValueError("FIT-AP replay Tasks and History differ")
    try:
        request, _address, stamp, rows, _payload = _read_verified_native_optical_record(site, root, item)
    except FileNotFoundError:
        check_export_cancelled(should_cancel)
        if not site.active():
            raise PermissionError("FIT-AP replay lease ended") from None
        return {"status": "RAW_MISSING", "task_id": str(item.task_id),
                "session_id": str(item.session_id), "raw_receipt_sha256": item.raw_receipt_sha256}
    if request.ac_id != selection.ac_id:
        raise LookupError("FIT-AP replay original controller differs")
    check_export_cancelled(should_cancel)
    if not site.active():
        raise PermissionError("FIT-AP replay lease ended")
    return {
        "status": "VERIFIED_HISTORY", "site_id": str(site.site_id),
        "fit_ap_id": str(selection.fit_ap_id), "address_id": str(selection.address_id),
        "ac_id": str(request.ac_id), "task_id": str(item.task_id),
        "session_id": str(item.session_id), "source_id": str(item.source_id),
        "generation_id": str(item.generation_id), "role": item.role,
        "captured_at_ns": str(stamp), "completed_at_ns": str(item.observed_at_ns),
        "raw_reference": {"locator": item.raw_locator, "receipt_sha256": item.raw_receipt_sha256},
        "observations": [{"interface": row["optical_interface_normalized"],
                          "rx_dbm": _power(row["rx_power"]), "tx_dbm": _power(row["tx_power"]),
                          "module_status": row.get("module_status") or "unknown",
                          "optical_status": row.get("optical_status") or "unknown"} for row in rows],
    }


def fit_ap_replay_export_spec(site, root, selection, *, artifact_path, should_cancel=None):
    """Prepare a bounded allowlisted report in the background application path.

    No Raw/receipt body, endpoint, credential or local absolute path is included.
    The caller submits this spec through the existing export application service.
    """
    replay = read_fit_ap_replay(site, root, selection, should_cancel=should_cancel)
    if replay["status"] != "VERIFIED_HISTORY":
        raise FileNotFoundError("FIT-AP replay Raw is missing; no successful report generated")
    text = ("# FIT-AP 历史观测回放\n\n"
            "已核验原始 Tasks → History → Raw → Facts；仅历史观测，不代表当前有效状态。\n"
            "时间窗按任务完成时间取左闭右开区间；保留采集时原 AC，不覆盖 Current。\n"
            "报告只包含事实及 Raw 相对引用，不包含原始正文或凭据。\n\n"
            + json.dumps(replay, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    check_export_cancelled(should_cancel)
    return markdown_text_spec(artifact_path, text=text, title="FIT-AP 历史观测回放",
                              open_dir_on_success=False, inline_reason="单个精确任务的已核验有界历史事实")
