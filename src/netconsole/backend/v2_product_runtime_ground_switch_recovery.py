"""Settle Ground switch dispatches after exact retired writer confirmation."""

from contextlib import ExitStack
from itertools import islice
from logging import getLogger
from sqlite3 import DatabaseError
from time import time_ns

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed
from netconsole.backend.v2_product_runtime_switch_recovery import _capture_item
from netconsole.repositories.v2_ground_switch_dispatch_origins import (
    GROUND_SWITCH_RECOVERY_PAGE_SIZE, archive_retired_ground_switch_raw, finish_retired_ground_switch_dispatch,
    read_ground_switch_dispatch_origins, read_retired_ground_switch_candidates, read_running_ground_switch_raw_origin,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, confirm_collection_drain, read_collection_raw_evidence, verify_native_switch_raw_receipt,
)
from netconsole.storage import v2_catalog_operator_receipt


_logger = getLogger(__name__)
_RECOVERY_ERRORS = (OSError, RuntimeError, ValueError, TypeError, DatabaseError, LookupError)


def _pin_dispatch_raw_pair(runtime, site, root, held, admission):
    base = site.directory / "raw" / admission.operation.lower()
    folder = base / f"session-{admission.session_id}"
    pins = runtime.pins
    identities = {root.file_id, pins.reservation.guard_file_id, pins.static_file_id, pins.dynamic_file_id,
                  pins.tasks_file_id, pins.history_file_id, pins.raw_layer_id}
    for path in (base, folder):
        _, file_id = _pin_raw_object(root, path, held, directory=True)
        if file_id in identities:
            raise PermissionError("Ground switch Raw directory aliases protected evidence")
        identities.add(file_id)
    names = ("1.raw", "1.receipt")
    if {path.name for path in islice(folder.iterdir(), len(names) + 1)} != set(names):
        raise PermissionError("Ground switch dispatch lacks its original Raw pair")
    pair = []
    for name in names:
        handle, file_id = _pin_raw_object(root, folder / name, held)
        if file_id in identities:
            raise PermissionError("Ground switch Raw slot aliases protected evidence")
        identities.add(file_id)
        pair.append((handle, file_id))
    return tuple(pair)


def _hold_empty_dispatch_raw(runtime, site, root, held, admission):
    pair = _pin_dispatch_raw_pair(runtime, site, root, held, admission)
    if any(root.api.snapshot_length(handle, 0) != 0 for handle, _ in pair):
        raise PermissionError("Ground switch dispatch has retained Raw evidence")


def _recover_sealed_dispatch_raw(runtime, site, root, held, origin):
    raw, receipt = _pin_dispatch_raw_pair(runtime, site, root, held, origin.admission)
    raw_length = root.api.snapshot_length(raw[0], 4 * 1024 * 1024)
    receipt_length = root.api.snapshot_length(receipt[0], 4096)
    if not (raw_length or receipt_length):
        return False
    raw_origin, started_at = read_running_ground_switch_raw_origin(site, origin)
    if (raw[1], receipt[1]) != (raw_origin.raw_file_id, raw_origin.receipt_file_id) or not receipt_length:
        raise PermissionError("Ground switch Raw slots changed or the receipt was never sealed")
    captured = _capture_item(root, raw_origin, started_at, (*raw, raw_length), (*receipt, receipt_length),
                             allow_partial_receipt=False)
    archive_retired_ground_switch_raw(site, origin, current_launch_id=runtime.launch_id, raw_origin=raw_origin,
                                      started_at=started_at, captured=captured)
    return True


def confirm_retired_ground_switch_drain(runtime, site, root, held, origin, receipt_sha256):
    """Confirm a retired dispatch's committed close failure while pinning its original Raw pair."""
    if origin.launch_id == runtime.launch_id:
        raise PermissionError("Ground switch drain confirmation requires a retired launch")
    admission = origin.admission
    try:
        history, payload, receipt = read_collection_raw_evidence(site, admission.task_id)
    except LookupError as exc:
        raise PermissionError("Ground switch drain lacks its original indexed Raw") from exc
    if (history.outcome != "DRAIN_UNCONFIRMED" or history.fact_count is not None
            or history.raw_receipt_sha256 != receipt_sha256 or CollectionAdmission(
                history.site_id, history.task_id, history.session_id, history.operation, history.source_id,
                history.generation_id, history.device_id, history.address_id, history.role,
            ) != admission):
        raise PermissionError("Ground switch drain differs from its original dispatch")
    (raw, raw_file_id), (index, receipt_file_id) = _pin_dispatch_raw_pair(runtime, site, root, held, admission)
    locator = f"{admission.operation.lower()}/session-{admission.session_id}/1.raw"
    if (history.raw_locator, history.raw_file_id, history.receipt_file_id) != (locator, raw_file_id, receipt_file_id):
        raise PermissionError("Ground switch drain Raw differs from the original native slots")
    if (not payload or root.api.read_snapshot(raw, root.api.snapshot_length(raw, 4 * 1024 * 1024)) != payload
            or root.api.read_snapshot(index, root.api.snapshot_length(index, 4096)) != receipt
            or verify_native_switch_raw_receipt(history, payload, receipt) != origin.address):
        raise PermissionError("Ground switch drain Raw receipt differs from its captured endpoint")
    confirm_collection_drain(site, admission, confirmed_at_ns=time_ns())


def recover_prior_ground_switch_dispatches(runtime):
    """Return recovered and unconfirmed counts for dispatched members of old rounds."""
    recovered = unconfirmed = after_task_id = 0
    location = runtime._selection.location
    with runtime.hold_site(exclusive=True) as (site, root, _), runtime.hold_local_source(site) as source:
        while True:
            candidates = read_retired_ground_switch_candidates(
                site, current_launch_id=runtime.launch_id, source_id=source.source_id,
                generation_id=source.generation_id, after_task_id=after_task_id,
            )
            for task_id, launch_id, cycle_id, round_number in candidates:
                after_task_id = task_id
                try:
                    origins = read_ground_switch_dispatch_origins(
                        site, launch_id=launch_id, cycle_id=cycle_id, round_number=round_number,
                    )
                    origin = next((item for item in origins if item.admission.task_id == task_id), None)
                    if origin is None:
                        raise PermissionError("Ground switch dispatch no longer has its original round identity")
                    admission = origin.admission
                    if (admission.source_id, admission.generation_id) != (source.source_id, source.generation_id):
                        raise PermissionError("Ground switch dispatch source changed")
                    if runtime.is_recovered_writer(launch_id):
                        with ExitStack() as held:
                            if _recover_sealed_dispatch_raw(runtime, site, root, held, origin):
                                recovered += 1
                                continue
                    with v2_catalog_operator_receipt._protected_profile(location.directory) as control, ExitStack() as held:
                        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                            raise PermissionError("Ground switch recovery CONTROL identity changed")
                        require_retired_launch_closed(runtime._selection, runtime._receipt, control, held,
                                                      launch_id=launch_id, static_file_id=runtime.pins.static_file_id)
                        _hold_empty_dispatch_raw(runtime, site, root, held, admission)
                        finish_retired_ground_switch_dispatch(site, origin, current_launch_id=runtime.launch_id)
                    recovered += 1
                except _RECOVERY_ERRORS as exc:
                    unconfirmed += 1
                    _logger.warning("Ground switch dispatch recovery unconfirmed task_id=%s reason=%s",
                                    task_id, type(exc).__name__)
            if len(candidates) < GROUND_SWITCH_RECOVERY_PAGE_SIZE:
                return recovered, unconfirmed
