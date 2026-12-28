"""Cold cancellation of proven ordinary AC Mesh-Link tasks before dispatch."""

from contextlib import ExitStack
from hashlib import sha256
from itertools import islice
from json import dumps
from logging import getLogger
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed
from netconsole.core.v2_integer_identity import SourceDeviceKey
from netconsole.repositories.v2_ac_mesh_runtime_origins import (
    AcMeshRuntimeOrigin, cancel_prior_ac_mesh_origin, read_prior_ac_mesh_origins,
)
from netconsole.repositories.v2_persistent_ac_mesh_link import IntegerAcMeshTarget
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile

_PAGE_SIZE = 64
_logger = getLogger(__name__)


def ac_mesh_runtime_scope_digest(runtime, target: IntegerAcMeshTarget, address: str) -> str:
    pins = runtime.pins
    enrollment = pins.reservation.enrollment
    control = runtime._selection.location
    scope = (
        target.site_id, target.source.source_id, target.source.generation_id, target.source.local_device_id,
        target.ac_id, target.address_id, target.role, address,
        control.volume_id, control.file_id, enrollment.approved_root_volume_id, enrollment.approved_root_file_id,
        pins.reservation.guard_file_id, pins.static_file_id, pins.tasks_file_id, pins.history_file_id, pins.raw_layer_id,
    )
    return sha256(dumps(scope, separators=(",", ":")).encode("ascii")).hexdigest()


def _require_empty_raw_slots(site, root, held, session_id, pins):
    base = site.directory / "raw" / "ac_mesh_link"
    directory = base / f"session-{session_id}"
    try:
        _, base_id = _pin_raw_object(root, base, held, directory=True)
        _, directory_id = _pin_raw_object(root, directory, held, directory=True)
    except FileNotFoundError:
        # The positive origin commits before any Raw provisioning takes place.
        return
    ids = {root.file_id, pins.reservation.guard_file_id, pins.static_file_id, pins.tasks_file_id,
           pins.history_file_id, pins.raw_layer_id, pins.dynamic_file_id}
    if base_id in ids or directory_id in ids or base_id == directory_id:
        raise PermissionError("ordinary AC Mesh-Link Raw directory aliases protected evidence")
    ids.update((base_id, directory_id))
    expected = {"1.raw", "1.receipt"}
    if {path.name for path in islice(directory.iterdir(), len(expected) + 1)} != expected:
        raise PermissionError("ordinary AC Mesh-Link Raw provisioning is incomplete or changed")
    for path in (directory / "1.raw", directory / "1.receipt"):
        handle, file_id = _pin_raw_object(root, path, held)
        if file_id in ids or root.api.snapshot_length(handle, 0) != 0:
            raise PermissionError("ordinary AC Mesh-Link task has conflicting Raw evidence")
        ids.add(file_id)


def _recover_origin(runtime, site, root, origin):
    admitted = origin.admission
    target = resolve_runtime_target(
        site, admitted.device_id, admitted.address_id, source_id=admitted.source_id, generation_id=admitted.generation_id,
    )
    if target.kind != "ac" or target.role != admitted.role:
        raise PermissionError("ordinary AC Mesh-Link target changed since admission")
    exact = IntegerAcMeshTarget(
        site.site_id, SourceDeviceKey(target.source_id, target.generation_id, target.local_device_id),
        target.device_id, target.address_id, target.role,
    )
    if not origin.matches_scope(ac_mesh_runtime_scope_digest(runtime, exact, target.address)):
        raise PermissionError("ordinary AC Mesh-Link origin differs from exact scope")
    location = runtime._selection.location
    with _protected_profile(location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("ordinary AC Mesh-Link CONTROL identity changed")
        require_retired_launch_closed(
            runtime._selection, runtime._receipt, control, held, launch_id=origin.launch_id,
            static_file_id=runtime.pins.static_file_id,
        )
        _require_empty_raw_slots(site, root, held, admitted.session_id, runtime.pins)
        cancel_prior_ac_mesh_origin(site, origin)


def recover_prior_ac_mesh_pre_dispatch_tasks(runtime) -> tuple[int, int]:
    recovered = unconfirmed = 0
    with runtime.hold_site(exclusive=True) as (site, root, _), runtime.hold_local_source(site) as identity:
        after_task_id = 0
        while True:
            rows = read_prior_ac_mesh_origins(
                site, current_launch_id=runtime.launch_id, source_id=identity.source_id,
                generation_id=identity.generation_id, after_task_id=after_task_id, limit=_PAGE_SIZE,
            )
            for task_id, session_id, device_id, address_id, role, launch_id, request_digest, proof_digest in rows:
                after_task_id = task_id
                try:
                    admitted = CollectionAdmission(
                        site.site_id, task_id, session_id, "AC_MESH_LINK", identity.source_id, identity.generation_id,
                        device_id, address_id, role,
                    )
                    _recover_origin(runtime, site, root, AcMeshRuntimeOrigin(admitted, launch_id, request_digest, proof_digest))
                    recovered += 1
                except (OSError, RuntimeError, ValueError, TypeError, DatabaseError) as exc:
                    unconfirmed += 1
                    _logger.warning("AC Mesh-Link pre-dispatch recovery unconfirmed task_id=%s reason=%s",
                                    task_id, type(exc).__name__)
            if len(rows) < _PAGE_SIZE:
                return recovered, unconfirmed
