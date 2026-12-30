"""Recover exact MR/MESH evidence left by an exited product owner."""

from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
from itertools import islice
import json
from logging import getLogger
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_mr_mesh_link import (
    ApprovedMrMeshProjection, ApprovedMrMeshRawSlot, canonical_mr_mesh_receipt, mr_command_contract,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed
from netconsole.core.v2_integer_identity import require_id, SourceDeviceKey
from netconsole.repositories.v2_mr_runtime_dispatch_origins import (
    finish_retired_mr_runtime_dispatch, read_retired_mr_runtime_dispatch_origins,
    require_mr_runtime_dispatch_scope,
)
from netconsole.repositories.v2_online_mr_sessions import (
    ONLINE_MR_PRE_DISPATCH_RECOVERY_ERROR,
    confirm_recovered_online_mr_terminal_round,
    finish_retired_online_mr_dispatched_round,
    read_online_mr_dispatched_recovery_candidates,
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
from netconsole.repositories.v2_persistent_mr_mesh_link import IntegerMrMeshTarget
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target
from netconsole.services.online_mr.v2_native_mesh_projection import MAX_MR_MESH_RAW
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile

_logger = getLogger(__name__)
_OPERATIONS = ("MR_MESH_LINK", "MR_MESH_SWITCH_HISTORY", "MR_CHANNEL_BUSY", "MR_RADIO_STATISTICS")
_PAGE_SIZE = 64
_DISPATCH_RECOVERY_ERRORS = (OSError, RuntimeError, ValueError, TypeError, DatabaseError, LookupError)


def _read_retired_mr_source(site, candidate):
    admitted = candidate.admission
    with site.transaction_guard(), closing(site._open("static")) as db:
        rows = db.execute(
            """SELECT b.local_device_id FROM devices d JOIN management_addresses a USING(device_id)
               JOIN source_device_bindings b USING(device_id)
               WHERE d.device_id=? AND d.kind='mr' AND d.retired=1
                 AND a.address_id=? AND a.role=? AND a.address=?
                 AND b.source_id=? AND b.generation_id=?
                 AND b.generation_id=(SELECT max(generation_id) FROM source_generations WHERE source_id=b.source_id)
               LIMIT 2""",
            (admitted.device_id, admitted.address_id, admitted.role, candidate.address,
             admitted.source_id, admitted.generation_id),
        ).fetchall()
    if len(rows) != 1:
        raise PermissionError("dispatched Online MR has no exact retired source binding")
    return SourceDeviceKey(admitted.source_id, admitted.generation_id, rows[0][0])


def _hold_mr_raw_pair(runtime, site, root, held, session_id, *, domain_name="mr_mesh_link"):
    base = site.directory / "raw" / domain_name
    directory = base / f"session-{session_id}"
    pins = runtime.pins
    ids = {root.file_id, pins.reservation.guard_file_id, pins.static_file_id, pins.dynamic_file_id,
           pins.tasks_file_id, pins.history_file_id, pins.raw_layer_id}
    _, base_id = _pin_raw_object(root, base, held, directory=True)
    _, directory_id = _pin_raw_object(root, directory, held, directory=True)
    if base_id == directory_id or ids & {base_id, directory_id}:
        raise PermissionError("dispatched MR Raw directory aliases protected evidence")
    ids.update((base_id, directory_id))
    expected = {"1.raw", "1.receipt"}
    if {path.name for path in islice(directory.iterdir(), len(expected) + 1)} != expected:
        raise PermissionError("dispatched MR Raw slots differ from the original pair")
    raw, raw_id = _pin_raw_object(root, directory / "1.raw", held)
    receipt, receipt_id = _pin_raw_object(root, directory / "1.receipt", held)
    if raw_id == receipt_id or ids & {raw_id, receipt_id}:
        raise PermissionError("dispatched MR Raw files alias protected evidence")
    return raw, raw_id, receipt, receipt_id, directory_id


def require_mr_radio_cycle_raw(runtime, site, root, item, origin):
    """Check original dispatch custody and the terminal Raw before reusing cycle evidence."""
    if origin is None:
        return  # A terminal pre-dispatch Task has no approved transport or committed Raw.
    admitted = origin.admission
    pins = runtime.pins
    domain = mr_command_contract(admitted.operation, origin.radio)[0]
    with ExitStack() as held:
        raw, raw_id, receipt, receipt_id, directory_id = _hold_mr_raw_pair(
            runtime, site, root, held, admitted.session_id, domain_name=domain,
        )
        source = SourceDeviceKey(admitted.source_id, admitted.generation_id, origin.local_device_id)
        slot = ApprovedMrMeshRawSlot(
            pins.reservation, IntegerMrMeshTarget(site.site_id, source, admitted.device_id, admitted.address_id, admitted.role),
            origin.address, admitted.task_id, admitted.session_id, 1, pins.static_file_id, pins.tasks_file_id,
            pins.history_file_id, directory_id, raw_id, receipt_id, operation=admitted.operation, radio=origin.radio,
        )
        require_mr_runtime_dispatch_scope(origin, slot)
        if item.raw_receipt_sha256 is None:
            if root.api.snapshot_length(raw, 0) or root.api.snapshot_length(receipt, 0):
                raise PermissionError("MR radio cycle dispatch has unindexed Raw")
            return
        payload = root.api.read_snapshot(raw, root.api.snapshot_length(raw, MAX_MR_MESH_RAW))
        body = root.api.read_snapshot(receipt, root.api.snapshot_length(receipt, 4096))
        fields = json.loads(body)
        received = require_id(fields.get("received_ns") if type(fields) is dict else None)
        if (not payload or received < origin.started_at_ns or sha256(body).hexdigest() != item.raw_receipt_sha256
                or body != canonical_mr_mesh_receipt(slot, payload, received)
                or item.raw_locator != f"{domain}/session-{admitted.session_id}/1.raw"):
            raise PermissionError("MR radio cycle Raw differs from the original dispatch")
        if item.outcome == "OBSERVED":
            from netconsole.backend.v2_product_runtime_mr_history import _verified_command

            _verified_command(site, root, item, allow_retired=True)


@contextmanager
def _hold_retired_mr_launch(runtime, launch_id):
    location = runtime._selection.location
    with _protected_profile(location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("Online MR recovery CONTROL identity changed")
        # Managed startup proves exit for the original and intermediate writers.
        # Other launches still require their exact clean-close proof.
        if not runtime.is_recovered_writer(launch_id):
            require_retired_launch_closed(
                runtime._selection, runtime._receipt, control, held,
                launch_id=launch_id, static_file_id=runtime.pins.static_file_id,
            )
        yield held


def _read_dispatched_mr_raw(runtime, site, root, held, candidate, source, current_address):
    admitted = candidate.admission
    pins = runtime.pins
    raw, raw_id, receipt, receipt_id, directory_id = _hold_mr_raw_pair(
        runtime, site, root, held, admitted.session_id,
    )
    raw_length = root.api.snapshot_length(raw, MAX_MR_MESH_RAW)
    receipt_length = root.api.snapshot_length(receipt, 4096)
    if raw_length == receipt_length == 0:
        if current_address != candidate.address:
            raise PermissionError("dispatched Online MR endpoint differs from the original session")
        return None
    if not (raw_length and receipt_length and candidate.task_state == "RUNNING"):
        raise PermissionError("dispatched Online MR lacks complete started command evidence")
    payload = root.api.read_snapshot(raw, raw_length)
    body = root.api.read_snapshot(receipt, receipt_length)
    fields = json.loads(body)
    received = require_id(fields.get("received_ns") if type(fields) is dict else None)
    slot = ApprovedMrMeshRawSlot(
        pins.reservation,
        IntegerMrMeshTarget(admitted.site_id, source, admitted.device_id, admitted.address_id, admitted.role),
        candidate.address, admitted.task_id, admitted.session_id, 1, pins.static_file_id,
        pins.tasks_file_id, pins.history_file_id, directory_id, raw_id, receipt_id,
    )
    if received < candidate.started_at_ns or body != canonical_mr_mesh_receipt(slot, payload, received):
        raise PermissionError("dispatched Online MR receipt differs from the original capture")
    return ApprovedMrMeshProjection(slot, sha256(body).hexdigest(), received)


def _recover_online_mr_dispatched_rounds(runtime, site, root, source):
    after_task_id = recovered = unconfirmed = 0
    while True:
        try:
            page = read_online_mr_dispatched_recovery_candidates(
                site, current_launch_id=runtime.launch_id, source_id=source.source_id, generation_id=source.generation_id,
                after_task_id=after_task_id, limit=_PAGE_SIZE,
            )
        except _DISPATCH_RECOVERY_ERRORS as exc:
            _logger.warning("Online MR dispatched recovery page unavailable: %s", type(exc).__name__)
            break
        for candidate in page:
            admitted = candidate.admission
            after_task_id = admitted.task_id
            try:
                try:
                    target = resolve_runtime_target(site, admitted.device_id, admitted.address_id,
                                                    source_id=admitted.source_id, generation_id=admitted.generation_id)
                except PermissionError:
                    if candidate.task_state != "RUNNING":
                        raise
                    target_source = _read_retired_mr_source(site, candidate)
                    current_address = None
                else:
                    if (target.kind, target.role) != ("mr", admitted.role):
                        raise PermissionError("dispatched Online MR target differs from the original session")
                    target_source = SourceDeviceKey(target.source_id, target.generation_id, target.local_device_id)
                    current_address = target.address
                with _hold_retired_mr_launch(runtime, candidate.launch_id) as held:
                    projection = _read_dispatched_mr_raw(
                        runtime, site, root, held, candidate, target_source, current_address,
                    )
                    finish_retired_online_mr_dispatched_round(
                        site, candidate, current_launch_id=runtime.launch_id, projection=projection,
                    )
                recovered += 1
            except _DISPATCH_RECOVERY_ERRORS as exc:
                unconfirmed += 1
                _logger.warning("Online MR dispatched round unconfirmed task_id=%s reason=%s",
                                admitted.task_id, type(exc).__name__)
        if len(page) < _PAGE_SIZE:
            break
    if unconfirmed or recovered:
        _logger.info("Online MR dispatched round recovery recovered=%d unconfirmed=%d", recovered, unconfirmed)


def _recover_ordinary_mr_dispatch(runtime, site, root, source):
    after_task_id = 0
    while True:
        try:
            origins = read_retired_mr_runtime_dispatch_origins(
                site, current_launch=runtime.launch_id, source=source.source_id, generation=source.generation_id,
                after_task_id=after_task_id, limit=_PAGE_SIZE,
            )
        except _DISPATCH_RECOVERY_ERRORS as exc:
            _logger.warning("ordinary MR dispatch recovery page unavailable: %s", type(exc).__name__)
            return
        for origin in origins:
            admitted = origin.admission
            after_task_id = admitted.task_id
            try:
                with _hold_retired_mr_launch(runtime, origin.launch_id) as held:
                    raw, raw_id, receipt, receipt_id, directory_id = _hold_mr_raw_pair(
                        runtime, site, root, held, admitted.session_id,
                        domain_name=mr_command_contract(admitted.operation, origin.radio)[0],
                    )
                    pins = runtime.pins
                    # The durable dispatch binds the original endpoint and local device ID.
                    original_source = SourceDeviceKey(admitted.source_id, admitted.generation_id, origin.local_device_id)
                    slot = ApprovedMrMeshRawSlot(
                        pins.reservation,
                        IntegerMrMeshTarget(admitted.site_id, original_source,
                                            admitted.device_id, admitted.address_id, admitted.role),
                        origin.address, admitted.task_id, admitted.session_id, 1, pins.static_file_id,
                        pins.tasks_file_id, pins.history_file_id, directory_id, raw_id, receipt_id,
                        operation=admitted.operation, radio=origin.radio,
                    )
                    require_mr_runtime_dispatch_scope(origin, slot)
                    raw_length = root.api.snapshot_length(raw, MAX_MR_MESH_RAW)
                    receipt_length = root.api.snapshot_length(receipt, 4096)
                    projection = None
                    if raw_length or receipt_length:
                        if not (raw_length and receipt_length):
                            raise PermissionError("ordinary MR dispatch lacks its complete Raw pair")
                        payload = root.api.read_snapshot(raw, raw_length)
                        body = root.api.read_snapshot(receipt, receipt_length)
                        fields = json.loads(body)
                        received = require_id(fields.get("received_ns") if type(fields) is dict else None)
                        if received < origin.started_at_ns or body != canonical_mr_mesh_receipt(slot, payload, received):
                            raise PermissionError("ordinary MR receipt differs from its original capture")
                        projection = ApprovedMrMeshProjection(slot, sha256(body).hexdigest(), received)
                    finish_retired_mr_runtime_dispatch(site, origin, slot, projection)
            except _DISPATCH_RECOVERY_ERRORS as exc:
                _logger.warning("ordinary MR dispatch unconfirmed task_id=%s reason=%s",
                                admitted.task_id, type(exc).__name__)
        if len(origins) < _PAGE_SIZE:
            return


def _recover_online_mr_terminal_rounds(runtime, site, root, *, source_id, generation_id):
    from netconsole.backend.v2_product_runtime_mr_history import _read_pinned_command_pair, _verified_command

    scope = dict(current_launch_id=runtime.launch_id, source_id=source_id, generation_id=generation_id)
    recovered = unconfirmed = after_task_id = 0
    try:
        while True:
            candidates = read_online_mr_terminal_recovery_candidates(
                site, after_task_id=after_task_id, limit=_PAGE_SIZE, **scope,
            )
            for task_id, session_id, online_session_id, launch_id, address in candidates:
                after_task_id = task_id
                try:
                    item = read_collection_history_task(site, task_id)
                    if (item is None or (item.session_id, item.operation, item.source_id, item.generation_id)
                            != (session_id, "MR_MESH_LINK", source_id, generation_id)
                            or item.outcome not in {"OBSERVED", "RAW_ONLY", "FAILED", "CANCELLED"}):
                        raise PermissionError("Online MR terminal History binding changed")
                    if item.outcome in {"FAILED", "CANCELLED"} and item.raw_locator is None:
                        with _hold_retired_mr_launch(runtime, launch_id) as held:
                            target = resolve_runtime_target(site, item.device_id, item.address_id,
                                                            source_id=source_id, generation_id=generation_id)
                            if (target.kind, target.role, target.address) != ("mr", item.role, address):
                                raise PermissionError("closed Online MR endpoint differs from the original session")
                            raw, _, receipt, _, _ = _hold_mr_raw_pair(runtime, site, root, held, session_id)
                            if root.api.snapshot_length(raw, 1) or root.api.snapshot_length(receipt, 1):
                                raise PermissionError("closed Online MR terminal task has conflicting Raw evidence")
                            confirm_recovered_online_mr_terminal_round(
                                site, online_session_id, item, closed_launch_id=launch_id,
                                observed_address=address, **scope,
                            )
                    elif item.outcome == "FAILED":
                        with ExitStack() as held:
                            _, raw, receipt = _read_pinned_command_pair(
                                site, root, item, held, domain_name="mr_mesh_link", max_raw=MAX_MR_MESH_RAW,
                            )
                            confirm_recovered_online_mr_terminal_round(
                                site, online_session_id, item, failed_raw=(raw, receipt), **scope,
                            )
                    else:
                        command = _verified_command(site, root, item, allow_raw_only=True, allow_retired=True)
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

    Confirm already committed Online MR evidence and settle old dispatched
    rounds with exact launch and Raw proof. Return pre-dispatch cancellation counts.
    """
    recovered = unconfirmed = 0
    try:
        with runtime.hold_site(exclusive=True) as (site, root, _held), runtime.hold_local_source(site) as identity:
            _recover_online_mr_terminal_rounds(
                runtime, site, root, source_id=identity.source_id,
                generation_id=identity.generation_id,
            )
            _recover_online_mr_dispatched_rounds(runtime, site, root, identity)
            _recover_ordinary_mr_dispatch(runtime, site, root, identity)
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
