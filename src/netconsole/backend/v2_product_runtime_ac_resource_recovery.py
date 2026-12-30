"""Cold recovery for AC FIT-AP resource admissions left by an exited owner."""

from contextlib import ExitStack
from hashlib import sha256
from itertools import islice
from json import loads
from logging import getLogger
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_ac_resources import (
    IntegerAcResourceCapture, _RAW_LIMIT, _RECEIPT_LIMIT, _receipt,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend import v2_product_runtime_resident_plan as resident
from netconsole.backend.v2_product_trackside_optical_recovery import trackside_ac_parent_members
from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_unattended_plan_contract import AC_PLAN_FIELD
from netconsole.repositories.v2_ac_resource_batch_origins import (
    finish_retired_ac_resource_batch_target, ordinary_ac_resource_batch_task_ids, read_ac_resource_batch_recovery,
)
from netconsole.repositories.v2_ac_resource_resident_origins import (
    cancel_prior_resident_ac_origin, matches_resident_ac_origin, read_resident_ac_origins,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    finish_collection_task, read_collection_history_task, read_collection_task,
    read_unfinished_collection_admissions_page,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import fit_ap_resource_fact_exists
from netconsole.repositories.v2_product_runtime_targets import resolve_runtime_target

_logger = getLogger(__name__)
_OPERATION = "AC_FIT_AP_RESOURCES"
_RECOVERY_ERROR = "OWNER_EXITED_BEFORE_TERMINAL"
_PAGE_SIZE = 64


def _read_retired_ac_activation(runtime, identity, held):
    location = runtime._selection.location
    control = held.enter_context(resident._protected_profile(location.directory))
    if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
        raise PermissionError("resident AC resource CONTROL identity changed")
    records = resident._read_history(runtime, control, held=held)
    if not records:
        raise PermissionError("resident AC resource activation journal is missing")
    owner = records[-2] if records[-1]["action"] == "STOP_REQUESTED" else records[-1]
    targets = owner["plan"].get(AC_PLAN_FIELD)
    if (owner["action"] != "ACTIVE" or not targets or owner["launch_id"] == runtime.launch_id
            or (owner["source_id"], owner["generation_id"]) != (identity.source_id, identity.generation_id)):
        raise PermissionError("resident AC resource activation is outside the retired local scope")
    resident._require_retired_close(runtime, control, held, owner["launch_id"])
    endpoints = {(row["device_id"], row["address_id"], row["role"], row["address"]) for row in targets}
    return owner, sha256(resident._canonical(owner)).hexdigest(), endpoints


def _require_empty_resident_raw_slots(site, root, held, session_id, pins):
    base = site.directory / "raw" / "ac_fit_ap_resources"
    directory = base / f"session-{session_id}"
    identities = {root.file_id, pins.reservation.guard_file_id, pins.raw_layer_id, pins.static_file_id,
                  pins.tasks_file_id, pins.dynamic_file_id, pins.history_file_id}
    for path in (base, directory):
        try:
            _, file_id = _pin_raw_object(root, path, held, directory=True)
        except FileNotFoundError:
            # The resident origin commits before this directory is provisioned.
            return
        if file_id in identities:
            raise PermissionError("resident AC resource Raw directory aliases pinned evidence")
        identities.add(file_id)
    expected = ("1.raw", "1.receipt")
    if {path.name for path in islice(directory.iterdir(), len(expected) + 1)} != set(expected):
        raise PermissionError("resident AC resource Raw provisioning is incomplete or changed")
    for name in expected:
        handle, file_id = _pin_raw_object(root, directory / name, held)
        if file_id in identities or root.api.snapshot_length(handle, 0) != 0:
            raise PermissionError("resident AC resource task has conflicting Raw evidence")
        identities.add(file_id)


def _recover_resident_ac_origin(runtime, site, root, admission, origin, activation):
    if activation is None:
        raise PermissionError("resident AC resource activation is unconfirmed")
    owner, activation_sha256, endpoints = activation
    if not matches_resident_ac_origin(origin, owner, activation_sha256, endpoints):
        raise PermissionError("resident AC resource origin differs from the exact retired activation")
    if (admission.source_id, admission.generation_id) != (owner["source_id"], owner["generation_id"]):
        raise PermissionError("resident AC resource admission source differs from its activation")
    target = resolve_runtime_target(
        site, admission.device_id, admission.address_id, source_id=admission.source_id, generation_id=admission.generation_id,
    )
    if target.kind != "ac" or (target.device_id, target.address_id, target.role, target.address) != origin[7:]:
        raise PermissionError("resident AC resource target differs from its original endpoint")
    with ExitStack() as held:
        _require_empty_resident_raw_slots(site, root, held, admission.session_id, runtime.pins)
        cancel_prior_resident_ac_origin(site, admission, origin)


def _read_ordinary_batch_raw(site, root, held, admission, recovery, pins):
    base = site.directory / "raw" / "ac_fit_ap_resources"
    directory = base / f"session-{admission.session_id}"
    identities = {root.file_id, pins.reservation.guard_file_id, pins.raw_layer_id, pins.static_file_id,
                  pins.tasks_file_id, pins.dynamic_file_id, pins.history_file_id}
    for path in (base, directory):
        try:
            _, file_id = _pin_raw_object(root, path, held, directory=True)
        except FileNotFoundError:
            return None
        if file_id in identities:
            raise PermissionError("ordinary AC resource Raw directory aliases protected evidence")
        identities.add(file_id)

    expected = {"1.raw": _RAW_LIMIT, "1.receipt": _RECEIPT_LIMIT}
    names = {path.name for path in islice(directory.iterdir(), len(expected) + 1)}
    if names - expected.keys():
        raise PermissionError("ordinary AC resource Raw directory has unexpected contents")
    files = {}
    for name in names:
        handle, file_id = _pin_raw_object(root, directory / name, held)
        if file_id in identities:
            raise PermissionError("ordinary AC resource Raw file aliases protected evidence")
        identities.add(file_id)
        length = root.api.snapshot_length(handle, expected[name])
        if length:
            files[name] = (handle, file_id, length)
    if files and recovery.state != "RUNNING":
        raise PermissionError("ordinary AC resource batch has Raw before its recorded capture")
    if "1.receipt" in files and "1.raw" not in files:
        raise PermissionError("ordinary AC resource receipt exists without its original Raw")
    if files.keys() != expected.keys():
        # Provisioning and unsealed writes can stop at any byte. Retain the original slots.
        return None

    raw_handle, raw_id, raw_length = files["1.raw"]
    receipt_handle, receipt_id, receipt_length = files["1.receipt"]
    receipt = root.api.read_snapshot(receipt_handle, receipt_length)
    try:
        metadata = loads(receipt)
    except (UnicodeError, ValueError):
        return None
    stamp = require_id(metadata.get("observed_at_ns") if type(metadata) is dict else None)
    capture = IntegerAcResourceCapture(site.site_id, admission.source_id, admission.generation_id,
                                       admission.device_id, admission.address_id, admission.role, recovery.address)
    payload = root.api.read_snapshot(raw_handle, raw_length)
    if receipt != _receipt(capture, admission.session_id, payload, stamp):
        raise PermissionError("ordinary AC resource Raw receipt differs from the original batch admission")
    return stamp, sha256(receipt).hexdigest(), raw_id, receipt_id


def _recover_ordinary_batch_target(runtime, site, root, identity, admission):
    previous_launch = getattr(runtime, "recovered_writer_launch_id", None)
    if (not previous_launch or previous_launch == runtime.launch_id
            or (admission.source_id, admission.generation_id) != (identity.source_id, identity.generation_id)):
        raise PermissionError("ordinary AC resource batch writer exit is unconfirmed")
    recovery = read_ac_resource_batch_recovery(site, admission)
    if recovery.launch_id != previous_launch:
        raise PermissionError("ordinary AC resource batch belongs to a different writer launch")
    with ExitStack() as held:
        raw = _read_ordinary_batch_raw(site, root, held, admission, recovery, runtime.pins)
        finish_retired_ac_resource_batch_target(site, admission, recovery, sealed_raw=raw)


def recover_prior_ac_resource_tasks(runtime) -> tuple[int, int]:
    """Settle stale AC tasks under the exclusive owner fence.

    Resident tasks additionally need their retired launch and pre-dispatch
    evidence. The original Raw and receipt files remain available for review.
    """
    recovered = unconfirmed = 0
    try:
        with runtime.hold_site(exclusive=True) as (site, root, _held):
            with runtime.hold_local_source(site) as identity, ExitStack() as proof:
                after_task_id = 0
                checked_activation = False
                activation = None
                while True:
                    admissions = read_unfinished_collection_admissions_page(
                        site, operation=_OPERATION, after_task_id=after_task_id, limit=_PAGE_SIZE,
                    )
                    if not admissions:
                        break
                    task_ids = tuple(admission.task_id for admission in admissions)
                    origins = read_resident_ac_origins(site, task_ids)
                    ordinary_batch_tasks = ordinary_ac_resource_batch_task_ids(site, task_ids)
                    trackside_parent_tasks = trackside_ac_parent_members(site, admissions)
                    for admission in admissions:
                        after_task_id = admission.task_id
                        try:
                            if admission.task_id in trackside_parent_tasks:
                                continue
                            if admission.task_id in ordinary_batch_tasks:
                                if admission.task_id in origins:
                                    raise PermissionError("AC resource task has conflicting ordinary and resident origins")
                                _recover_ordinary_batch_target(runtime, site, root, identity, admission)
                                recovered += 1
                                continue
                            origin = origins.get(admission.task_id)
                            if origin is not None:
                                if not checked_activation:
                                    checked_activation = True
                                    activation = _read_retired_ac_activation(runtime, identity, proof)
                                _recover_resident_ac_origin(runtime, site, root, admission, origin, activation)
                                recovered += 1
                                continue
                            if admission.source_id != identity.source_id:
                                # The machine-transfer checkpoint owns peer admissions.
                                continue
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
