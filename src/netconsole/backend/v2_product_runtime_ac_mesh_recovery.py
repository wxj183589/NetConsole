"""Cold recovery of ordinary AC Mesh-Link tasks after a proven writer exit."""

from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
from itertools import islice
from json import dumps, loads
from logging import getLogger
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_ac_mesh_link import (
    AcMeshProjection, AcMeshSlot, _MAX_RAW, _MAX_RECEIPT, _receipt, read_ac_mesh,
)
from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed
from netconsole.core.v2_integer_identity import SourceDeviceKey, require_id
from netconsole.repositories.v2_ac_mesh_runtime_origins import (
    AcMeshRuntimeOrigin, cancel_prior_ac_mesh_origin, finish_retired_ac_mesh_dispatch,
    read_prior_ac_mesh_origins, read_retired_ac_mesh_dispatches, require_ac_mesh_dispatch_scope,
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


def _pin_raw_slots(site, root, held, session_id, pins, *, allow_unprovisioned=False):
    base = site.directory / "raw" / "ac_mesh_link"
    directory = base / f"session-{session_id}"
    try:
        _, base_id = _pin_raw_object(root, base, held, directory=True)
        _, directory_id = _pin_raw_object(root, directory, held, directory=True)
    except FileNotFoundError:
        # The positive origin commits before any Raw provisioning takes place.
        if allow_unprovisioned:
            return None
        raise
    ids = {root.file_id, pins.reservation.guard_file_id, pins.static_file_id, pins.tasks_file_id,
           pins.history_file_id, pins.raw_layer_id, pins.dynamic_file_id}
    if base_id in ids or directory_id in ids or base_id == directory_id:
        raise PermissionError("ordinary AC Mesh-Link Raw directory aliases protected evidence")
    ids.update((base_id, directory_id))
    expected = {"1.raw", "1.receipt"}
    if {path.name for path in islice(directory.iterdir(), len(expected) + 1)} != expected:
        raise PermissionError("ordinary AC Mesh-Link Raw provisioning is incomplete or changed")
    raw, raw_id = _pin_raw_object(root, directory / "1.raw", held)
    receipt, receipt_id = _pin_raw_object(root, directory / "1.receipt", held)
    if raw_id == receipt_id or ids & {raw_id, receipt_id}:
        raise PermissionError("ordinary AC Mesh-Link Raw files alias protected evidence")
    return raw, raw_id, receipt, receipt_id, directory_id


def _resolve_origin_target(runtime, site, origin, *, allow_retired=False):
    admitted = origin.admission
    try:
        target = resolve_runtime_target(
            site, admitted.device_id, admitted.address_id,
            source_id=admitted.source_id, generation_id=admitted.generation_id,
        )
    except PermissionError:
        if not allow_retired:
            raise
        with site.transaction_guard(), closing(site._open("static")) as db:
            rows = db.execute(
                """SELECT b.local_device_id,a.address
                   FROM devices d JOIN management_addresses a USING(device_id)
                   JOIN source_device_bindings b USING(device_id)
                   WHERE d.device_id=? AND d.kind='ac' AND d.retired=1 AND a.address_id=? AND a.role=?
                     AND b.source_id=? AND b.generation_id=?
                     AND b.generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=b.source_id)
                   LIMIT 2""",
                (admitted.device_id, admitted.address_id, admitted.role, admitted.source_id, admitted.generation_id),
            ).fetchall()
        if len(rows) != 1:
            raise PermissionError("ordinary AC Mesh-Link dispatch has no exact retired target")
        local_device_id, address = rows[0]
    else:
        if target.kind != "ac" or target.role != admitted.role:
            raise PermissionError("ordinary AC Mesh-Link target changed since admission")
        local_device_id, address = target.local_device_id, target.address
    exact = IntegerAcMeshTarget(
        site.site_id, SourceDeviceKey(admitted.source_id, admitted.generation_id, local_device_id),
        admitted.device_id, admitted.address_id, admitted.role,
    )
    if not origin.matches_scope(ac_mesh_runtime_scope_digest(runtime, exact, address)):
        raise PermissionError("ordinary AC Mesh-Link origin differs from exact scope")
    return exact, address


@contextmanager
def _hold_retired_launch(runtime, launch_id):
    location = runtime._selection.location
    with _protected_profile(location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("ordinary AC Mesh-Link CONTROL identity changed")
        # The managed startup admits at most one verified abruptly exited writer.
        abrupt_writer_exit = getattr(runtime, "recovered_writer_launch_id", None) == launch_id
        if not abrupt_writer_exit:
            require_retired_launch_closed(
                runtime._selection, runtime._receipt, control, held, launch_id=launch_id,
                static_file_id=runtime.pins.static_file_id,
            )
        yield held, abrupt_writer_exit


def _recover_origin(runtime, site, root, origin):
    _resolve_origin_target(runtime, site, origin)
    with _hold_retired_launch(runtime, origin.launch_id) as (held, _):
        pair = _pin_raw_slots(site, root, held, origin.admission.session_id, runtime.pins, allow_unprovisioned=True)
        if pair is not None and (root.api.snapshot_length(pair[0], 0) or root.api.snapshot_length(pair[2], 0)):
            raise PermissionError("ordinary AC Mesh-Link task has conflicting Raw evidence")
        cancel_prior_ac_mesh_origin(site, origin)


def _read_dispatch_raw(runtime, site, root, held, origin, started_at_ns, dispatch_sha256):
    admitted = origin.admission
    pins = runtime.pins
    raw, raw_id, receipt, receipt_id, directory_id = _pin_raw_slots(site, root, held, admitted.session_id, pins)
    raw_length = root.api.snapshot_length(raw, _MAX_RAW)
    receipt_length = root.api.snapshot_length(receipt, _MAX_RECEIPT)
    # An old endpoint is only eligible for recovery with its sealed capture.
    target, address = _resolve_origin_target(runtime, site, origin, allow_retired=bool(raw_length and receipt_length))
    slot = AcMeshSlot(pins.reservation, target, address, admitted.task_id, admitted.session_id, 1,
                      pins.static_file_id, pins.tasks_file_id, pins.history_file_id, directory_id, raw_id, receipt_id)
    require_ac_mesh_dispatch_scope(origin, slot, started_at_ns, dispatch_sha256)
    if not raw_length and not receipt_length:
        return slot, None
    if not raw_length or not receipt_length:
        raise PermissionError("ordinary AC Mesh-Link dispatch Raw is unsealed")
    payload = root.api.read_snapshot(raw, raw_length)
    body = root.api.read_snapshot(receipt, receipt_length)
    fields = loads(body)
    received_ns = require_id(fields.get("received_ns") if type(fields) is dict else None)
    if received_ns < started_at_ns or body != _receipt(slot, payload, received_ns):
        raise PermissionError("ordinary AC Mesh-Link receipt differs from the original capture")
    return slot, AcMeshProjection(slot, sha256(body).hexdigest(), received_ns)


def _recover_dispatch(runtime, site, root, origin, started_at_ns, dispatch_sha256):
    with _hold_retired_launch(runtime, origin.launch_id) as (held, abrupt_writer_exit):
        slot, projection = _read_dispatch_raw(runtime, site, root, held, origin, started_at_ns, dispatch_sha256)
        finish_retired_ac_mesh_dispatch(
            site, origin, slot, started_at_ns, dispatch_sha256, projection, abrupt_writer_exit=abrupt_writer_exit,
        )


def require_resident_ac_mesh_round_raw(runtime, site, root, round_evidence):
    """Check the last round's original Raw and exit proof while holding the recovery scope."""
    origin, item, started, dispatch = round_evidence
    with _hold_retired_launch(runtime, origin.launch_id) as (held, _):
        if started is None:
            _resolve_origin_target(runtime, site, origin)
            return
        slot, projection = _read_dispatch_raw(runtime, site, root, held, origin, started, dispatch)
        if projection is None and item.raw_receipt_sha256 is None and item.outcome in {"FAILED", "CANCELLED"}:
            return
        if projection is None or (
            projection.receipt_sha256, projection.received_ns, slot.raw_file_id, slot.receipt_file_id,
            f"ac_mesh_link/session-{slot.session_id}/1.raw",
        ) != (item.raw_receipt_sha256, item.observed_at_ns, item.raw_file_id, item.receipt_file_id, item.raw_locator):
            raise PermissionError("resident AC Mesh-Link terminal Raw differs from the original dispatch")
        if item.outcome == "OBSERVED" and len(read_ac_mesh(projection)) != item.fact_count:
            raise PermissionError("resident AC Mesh-Link Facts differ from the original dispatch")


def _recover_dispatched(runtime, site, root, identity):
    after_task_id = recovered = unconfirmed = 0
    while True:
        rows = read_retired_ac_mesh_dispatches(
            site, current_launch_id=runtime.launch_id, source_id=identity.source_id,
            generation_id=identity.generation_id, after_task_id=after_task_id, limit=_PAGE_SIZE,
        )
        for task_id, session_id, device_id, address_id, role, launch_id, request_digest, proof_digest, started, proof in rows:
            after_task_id = task_id
            try:
                admission = CollectionAdmission(site.site_id, task_id, session_id, "AC_MESH_LINK", identity.source_id,
                                                identity.generation_id, device_id, address_id, role)
                origin = AcMeshRuntimeOrigin(admission, launch_id, request_digest, proof_digest)
                _recover_dispatch(runtime, site, root, origin, started, proof)
                recovered += 1
            except (OSError, RuntimeError, ValueError, TypeError, DatabaseError) as exc:
                unconfirmed += 1
                _logger.warning("ordinary AC Mesh-Link dispatch recovery unconfirmed task_id=%s reason=%s",
                                task_id, type(exc).__name__)
        if len(rows) < _PAGE_SIZE:
            if recovered or unconfirmed:
                _logger.info("ordinary AC Mesh-Link dispatch recovery recovered=%d unconfirmed=%d", recovered, unconfirmed)
            return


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
                _recover_dispatched(runtime, site, root, identity)
                return recovered, unconfirmed
