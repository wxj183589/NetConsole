"""Settle Ground switch dispatches with exact retired launch and empty Raw evidence."""

from contextlib import ExitStack
from itertools import islice
from logging import getLogger
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed
from netconsole.repositories.v2_ground_switch_dispatch_origins import (
    GROUND_SWITCH_RECOVERY_PAGE_SIZE, finish_retired_ground_switch_dispatch,
    read_ground_switch_dispatch_origins, read_retired_ground_switch_candidates,
)
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target
from netconsole.storage import v2_catalog_operator_receipt


_logger = getLogger(__name__)
_RECOVERY_ERRORS = (OSError, RuntimeError, ValueError, TypeError, DatabaseError, LookupError)


def _hold_empty_dispatch_raw(runtime, site, root, held, admission):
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
    for name in names:
        handle, file_id = _pin_raw_object(root, folder / name, held)
        if file_id in identities or root.api.snapshot_length(handle, 0) != 0:
            raise PermissionError("Ground switch dispatch has retained Raw evidence")
        identities.add(file_id)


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
                    target = resolve_runtime_target(site, admission.device_id, admission.address_id,
                                                    source_id=source.source_id, generation_id=source.generation_id)
                    if (target.kind, target.role, target.address) != ("switch", admission.role, origin.address):
                        raise PermissionError("Ground switch endpoint differs from the original dispatch")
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
