"""Settle standalone and ordinary batch optical Tasks after their writer exits."""

from contextlib import ExitStack
from hashlib import sha256
from json import loads
from logging import getLogger
from sqlite3 import DatabaseError
from time import time_ns

from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _read_verified_native_optical_pair
from netconsole.backend.v2_product_trackside_optical_recovery import _pin_raw_pair
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_fit_ap_optical_batch_origins import read_retired_optical_batch_origins
from netconsole.repositories.v2_fit_ap_optical_runtime_origins import read_retired_optical_origins
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionHistoryItem, confirm_collection_drain, finish_collection_task, read_collection_history_task,
)


_LOG = getLogger(__name__)
_EXITED = "OPTICAL_OWNER_PROCESS_EXITED"


def recover_retired_optical_tasks(runtime):
    predecessor = runtime.recovered_writer_launch_id
    if predecessor is None or predecessor == runtime.launch_id:
        return
    with runtime.hold_site(exclusive=True) as (site, root, _), runtime.hold_local_source(site) as source:
        for reader in (read_retired_optical_origins, read_retired_optical_batch_origins):
            try:
                _recover_optical_origin_pages(runtime, site, root, source, predecessor, reader)
            except (OSError, ValueError, TypeError, RuntimeError, DatabaseError) as exc:
                _LOG.warning("FIT-AP optical recovery origins unavailable: %s %s", reader.__name__, type(exc).__name__)


def _recover_optical_origin_pages(runtime, site, root, source, predecessor, reader):
    after_task_id = 0
    while origins := reader(
        site, launch_id=predecessor, source_id=source.source_id, generation_id=source.generation_id,
        after_task_id=after_task_id,
    ):
        for origin in origins:
            after_task_id = origin.admission.task_id
            try:
                _recover_optical_task(runtime, site, root, origin)
            except (OSError, ValueError, TypeError, RuntimeError, LookupError, DatabaseError) as exc:
                _LOG.warning("FIT-AP optical recovery unconfirmed task_id=%s reason=%s", after_task_id, type(exc).__name__)


def _recover_optical_task(runtime, site, root, origin):
    admission = origin.admission
    with ExitStack() as held:
        files = _pin_raw_pair(runtime, site, root, held, admission)
        any_payload = any(size for _, _, size in files.values())
        captured = _read_sealed_optical_pair(site, root, origin, files)
        history = read_collection_history_task(site, admission.task_id)
        if origin.state == "DRAIN_UNCONFIRMED":
            if history is None or history.outcome != "DRAIN_UNCONFIRMED" or (
                history.raw_receipt_sha256, history.raw_file_id, history.receipt_file_id, history.raw_locator
            ) != _raw_binding(captured) or captured is None and any_payload:
                raise PermissionError("optical drain differs from its original evidence")
            confirm_collection_drain(site, admission, confirmed_at_ns=time_ns())
            return
        if history is not None or (origin.state != "RUNNING" and any_payload):
            raise PermissionError("optical Task has unexpected History or Raw")
        if captured is None:
            outcome = "FAILED" if origin.state == "RUNNING" else "CANCELLED"
            finish_collection_task(site, admission, outcome=outcome, error_code=_EXITED)
            return
        finish_collection_task(
            site, admission, outcome="RAW_ONLY", error_code=_EXITED, observed_at_ns=captured.observed_at_ns,
            raw_receipt_sha256=captured.raw_receipt_sha256, raw_file_id=captured.raw_file_id,
            receipt_file_id=captured.receipt_file_id, raw_locator=captured.raw_locator,
        )


def _raw_binding(item):
    if item is None:
        return (None,) * 4
    return item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id, item.raw_locator


def _read_sealed_optical_pair(site, root, origin, files):
    receipt_handle, receipt_id, receipt_length = files.get("1.receipt", (None, None, 0))
    if not receipt_length:
        # A crash can leave a partial payload before the receipt is written.
        # Keep those bytes in place without treating them as a sealed capture.
        return None
    _, raw_id, raw_length = files.get("1.raw", (None, None, 0))
    if not raw_length:
        raise PermissionError("optical receipt has no original Raw")
    receipt = root.api.read_snapshot(receipt_handle, receipt_length)
    record = loads(receipt)
    stamp = require_id(record.get("observed_at_ns") if type(record) is dict else None)
    if not origin.admitted_at_ns <= stamp <= time_ns():
        raise PermissionError("optical receipt lies outside its original Task lifetime")
    admission = origin.admission
    item = CollectionHistoryItem(
        admission.task_id, admission.session_id, admission.site_id, admission.operation, admission.source_id,
        admission.generation_id, admission.device_id, admission.address_id, admission.role, stamp,
        "RAW_ONLY", None, sha256(receipt).hexdigest(), raw_id, receipt_id,
        f"fit_ap_optical/session-{admission.session_id}/1.raw",
    )
    request, address, _, _, _ = _read_verified_native_optical_pair(site, root, item)
    if (request.ac_id, address) != (origin.ac_id, origin.address):
        raise PermissionError("optical receipt differs from the original AC or address")
    return item
