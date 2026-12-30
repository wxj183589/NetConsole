"""Cold settlement of exact configuration read and device diagnostic admissions."""

from contextlib import ExitStack
from itertools import islice
from logging import getLogger
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_config_snapshot_capture import IntegerConfigSnapshotTarget
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.backend.v2_product_runtime_config_snapshot import (
    _CONFIG_READ_TARGETS, config_read_runtime_scope_digest,
)
from netconsole.repositories.v2_config_read_runtime_origins import (
    ConfigReadRuntimeOrigin, cancel_unstarted_config_read_origin, has_pending_config_read_tasks,
    read_unstarted_config_read_origins,
)
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile

_PAGE_SIZE = 64
_RECOVERY_ERRORS = (OSError, ValueError, TypeError, LookupError, RuntimeError, DatabaseError)
_logger = getLogger(__name__)


def _require_empty_raw_slots(runtime, site, root, held, directory_name, session_id):
    base = site.directory / "raw" / directory_name
    directory = base / f"session-{session_id}"
    pins = runtime.pins
    ids = {root.file_id, pins.reservation.guard_file_id, pins.static_file_id, pins.dynamic_file_id,
           pins.tasks_file_id, pins.history_file_id, pins.raw_layer_id}
    try:
        _, base_id = _pin_raw_object(root, base, held, directory=True)
    except FileNotFoundError:
        # The origin can commit before Raw provisioning has started.
        return
    if base_id in ids:
        raise PermissionError("configuration read Raw directory aliases protected evidence")
    ids.add(base_id)
    try:
        _, directory_id = _pin_raw_object(root, directory, held, directory=True)
    except FileNotFoundError:
        return
    if directory_id in ids or {p.name for p in islice(directory.iterdir(), 3)} != {"1.raw", "1.receipt"}:
        raise PermissionError("configuration read Raw provisioning is incomplete or changed")
    ids.add(directory_id)
    for path in (directory / "1.raw", directory / "1.receipt"):
        handle, file_id = _pin_raw_object(root, path, held)
        if file_id in ids or root.api.snapshot_length(handle, 0) != 0:
            raise PermissionError("configuration read task has conflicting Raw evidence")
        ids.add(file_id)


def _recover_origin(runtime, site, root, control, origin):
    admission = origin.admission
    current = resolve_runtime_target(
        site, admission.device_id, admission.address_id, source_id=admission.source_id,
        generation_id=admission.generation_id,
    )
    supported_kinds, directory_name = _CONFIG_READ_TARGETS[admission.operation]
    if current.kind not in supported_kinds or current.role != admission.role:
        raise PermissionError("configuration read target changed since admission")
    target = IntegerConfigSnapshotTarget(
        site.site_id, current.source_id, current.generation_id, current.local_device_id,
        current.device_id, current.address_id, current.role, current.address,
    )
    if not origin.matches_scope(config_read_runtime_scope_digest(runtime, admission.operation, target, current.kind)):
        raise PermissionError("configuration read origin differs from exact scope")
    with ExitStack() as held:
        require_retired_launch_closed(runtime._selection, runtime._receipt, control, held,
                                      launch_id=origin.launch_id, static_file_id=runtime.pins.static_file_id)
        _require_empty_raw_slots(runtime, site, root, held, directory_name, admission.session_id)
        cancel_unstarted_config_read_origin(site, origin)


def recover_prior_config_read_tasks(runtime, operation):
    location = runtime._selection.location
    try:
        with runtime.hold_site(exclusive=True) as (site, root, _), ExitStack() as stack:
            if runtime._local_profile_id is None:
                with hold_profile(runtime) as (_, _, identity, _):
                    if identity is None and not has_pending_config_read_tasks(site, operation):
                        return
            source = stack.enter_context(runtime.hold_local_source(site))
            control = stack.enter_context(_protected_profile(location.directory))
            if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("configuration read CONTROL identity changed")
            after_task_id = 0
            while True:
                rows = read_unstarted_config_read_origins(
                    site, operation=operation, current_launch_id=runtime.launch_id, source_id=source.source_id,
                    generation_id=source.generation_id, after_task_id=after_task_id, limit=_PAGE_SIZE,
                )
                for task_id, session_id, device_id, address_id, role, launch_id, proof in rows:
                    after_task_id = task_id
                    admission = CollectionAdmission(site.site_id, task_id, session_id, operation,
                                                    source.source_id, source.generation_id, device_id, address_id, role)
                    try:
                        _recover_origin(runtime, site, root, control, ConfigReadRuntimeOrigin(admission, launch_id, proof))
                    except _RECOVERY_ERRORS as exc:
                        _logger.warning("%s recovery unconfirmed task_id=%s reason=%s",
                                        operation, task_id, type(exc).__name__)
                if len(rows) < _PAGE_SIZE:
                    return
    except _RECOVERY_ERRORS as exc:
        _logger.warning("%s recovery unavailable: %s", operation, type(exc).__name__)
