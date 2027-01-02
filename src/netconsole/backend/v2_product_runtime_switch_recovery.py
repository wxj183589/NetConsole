"""Confirm ordinary switch Tasks left by a verified exited managed writer."""

from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
from json import JSONDecodeError, loads
from logging import getLogger
from sqlite3 import DatabaseError
from time import time_ns

from netconsole.backend.v2_product_trackside_optical_recovery import _pin_raw_pair
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionHistoryItem, confirm_collection_drain, finish_collection_task, read_collection_history_task,
    verify_native_switch_raw_receipt,
)
from netconsole.repositories.v2_switch_runtime_origins import read_retired_switch_origins, verify_retired_switch_origin


_LOG = getLogger(__name__)
_ERRORS = (OSError, RuntimeError, ValueError, TypeError, LookupError, DatabaseError)
_EXITED = "SWITCH_OWNER_PROCESS_EXITED"


def recover_retired_switch_tasks(runtime):
    try:
        with runtime.hold_site(exclusive=True) as (site, root, _), runtime.hold_local_source(site) as source:
            _recover_pages(runtime, site, root, source)
    except _ERRORS as exc:
        _LOG.warning("Standalone switch recovery unavailable: %s", type(exc).__name__)


def _recover_pages(runtime, site, root, source):
    cursor = 0
    local = {"source_id": source.source_id, "generation_id": source.generation_id}
    while rows := read_retired_switch_origins(site, current_launch_id=runtime.launch_id, after_task_id=cursor, **local):
        for row in rows:
            cursor = row[0]
            try:
                origin, state, started = verify_retired_switch_origin(site, row, **local)
                if not runtime.is_recovered_writer(origin.launch_id):
                    raise PermissionError("standalone switch writer exit is unconfirmed")
                _recover_task(runtime, site, root, origin, state, started)
            except _ERRORS as exc:
                _LOG.warning("Standalone switch recovery unconfirmed task_id=%s reason=%s", cursor, type(exc).__name__)


def _recover_task(runtime, site, root, origin, state, started):
    admission = origin.admission
    if (state in {"RUNNING", "DRAIN_UNCONFIRMED"}) != (started is not None) or (
        started is not None and not origin.admitted_at_ns <= started <= time_ns()
    ):
        raise PermissionError("standalone switch dispatch time differs from its admission")
    with ExitStack() as held:
        files = _pin_raw_pair(runtime, site, root, held, admission)
        raw = files.get("1.raw", (None, None, 0))
        receipt = files.get("1.receipt", (None, None, 0))
        any_bytes = bool(raw[2] or receipt[2])
        if origin.raw_file_id is None:
            # The process can exit before provisioning or binding its empty slots.
            if state != "ADMITTED" or any_bytes:
                raise PermissionError("standalone switch task lacks its original Raw slot identities")
        elif (raw[1], receipt[1]) != (origin.raw_file_id, origin.receipt_file_id):
            raise PermissionError("standalone switch original Raw slots changed")
        history = read_collection_history_task(site, admission.task_id)
        captured = _capture_item(
            root, origin, started, raw, receipt, allow_partial_receipt=state == "RUNNING" and history is None,
        ) if receipt[2] else None
        if state == "DRAIN_UNCONFIRMED":
            if history is None or history.outcome != "DRAIN_UNCONFIRMED" or (
                captured is None and (any_bytes or history.raw_locator is not None)
                or captured is not None and replace(captured, outcome="DRAIN_UNCONFIRMED") != history
            ):
                raise PermissionError("standalone switch drain differs from its original evidence")
            confirm_collection_drain(site, admission, confirmed_at_ns=time_ns(), wait_for_readers=True)
            return
        if history is not None or (state != "RUNNING" and any_bytes):
            raise PermissionError("standalone switch Task has unexpected History or Raw")
        if captured is None:
            # A writer may have stopped while writing the payload. Keep the
            # original bytes in place without advertising an unsealed capture.
            outcome = "FAILED" if state == "RUNNING" else "CANCELLED"
            finish_collection_task(site, admission, outcome=outcome, error_code=_EXITED, wait_for_readers=True)
        else:
            finish_collection_task(
                site, admission, outcome="RAW_ONLY", error_code=_EXITED, observed_at_ns=captured.observed_at_ns,
                raw_receipt_sha256=captured.raw_receipt_sha256, raw_file_id=captured.raw_file_id,
                receipt_file_id=captured.receipt_file_id, raw_locator=captured.raw_locator, wait_for_readers=True,
            )


def _capture_item(root, origin, started, raw, receipt, *, allow_partial_receipt):
    if not raw[2] or started is None:
        raise PermissionError("standalone switch receipt has no started Raw capture")
    payload, encoded = (root.api.read_snapshot(handle, length) for handle, _, length in (raw, receipt))
    try:
        metadata = loads(encoded)
    except (JSONDecodeError, UnicodeError):
        if not allow_partial_receipt:
            raise
        # A writer may exit while serializing the unindexed receipt itself.
        return None
    stamp = require_id(metadata.get("observed_at_ns") if type(metadata) is dict else None)
    if not origin.admitted_at_ns <= started <= stamp <= time_ns():
        raise PermissionError("standalone switch receipt lies outside its Task lifetime")
    a = origin.admission
    item = CollectionHistoryItem(
        a.task_id, a.session_id, a.site_id, a.operation, a.source_id, a.generation_id, a.device_id, a.address_id,
        a.role, stamp, "RAW_ONLY", None, sha256(encoded).hexdigest(), raw[1], receipt[1],
        f"{a.operation.lower()}/session-{a.session_id}/1.raw",
    )
    address = verify_native_switch_raw_receipt(item, payload, encoded)
    if a.operation == "SWITCH_LLDP":
        if metadata["request"]["local_device_id"] != origin.local_device_id:
            raise PermissionError("standalone LLDP Raw uses a different source device binding")
        vendor = metadata.get("vendor", "H3C")
    else:
        vendor = metadata["capture"].get("vendor", "H3C")
    if (address, vendor) != (origin.address, origin.vendor):
        raise PermissionError("standalone switch Raw differs from its original endpoint or vendor")
    return item
