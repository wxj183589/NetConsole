"""Read the persisted Ground switch cycle at the resident plan boundaries."""

from contextlib import closing
from hashlib import sha256

from netconsole.application.rail_transit.v2_persistent_ac_resources import (
    _native_capture_from_receipt, verify_ac_resource_readback,
)
from netconsole.backend.v2_catalog_switch_parent_child_adapter import ParentChildEvidence
from netconsole.backend.v2_product_runtime_ground_switch_recovery import (
    _hold_empty_dispatch_raw, _pin_dispatch_raw_pair, confirm_retired_ground_switch_drain,
)
from netconsole.backend.v2_product_switch_cycle import _TERMINAL_OUTCOMES, read_ground_switch_round_evidence
from netconsole.backend.v2_product_switch_port_history import read_exact_switch_lldp_history, read_exact_switch_port_history
from netconsole.core.v2_unattended_plan_contract import SWITCH_PLAN_FIELD, is_unattended_switch_ac_plan
from netconsole.repositories.v2_ac_resource_resident_origins import (
    read_resident_ac_batch_origins, require_resident_ac_claim_empty,
)
from netconsole.repositories.v2_ground_switch_dispatch_origins import (
    close_ground_switch_cycle, finish_retired_ground_switch_dispatch, read_ground_switch_ac_round_batch,
    read_ground_switch_cycle_origin,
)
from netconsole.repositories.v2_integer_foundation import (
    _ground_switch_ac_round_schema_ready, _ground_switch_dispatch_origin_schema_ready,
)
from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan
from netconsole.repositories.v2_persistent_collection_tasks import (
    read_collection_history_task, read_exact_persisted_task_raw_evidence,
)
from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target


def _require_switch_cycle(site, owner):
    origin = read_ground_switch_cycle_origin(site, launch_id=owner["launch_id"], cycle_id=owner["switch_cycle_id"])
    targets = tuple(
        (row["operation"], row["device_id"], row["address_id"], row["role"], row["address"])
        for row in owner["plan"][SWITCH_PLAN_FIELD]
    )
    if (origin is None or origin.targets != targets
            or (origin.source_id, origin.generation_id) != (owner["source_id"], owner["generation_id"])):
        raise PermissionError("resident switch cycle differs from its original source or ordered endpoints")
    with closing(site._open("tasks")) as db:
        if _ground_switch_dispatch_origin_schema_ready(db) and db.execute(
            """SELECT 1 FROM ground_switch_dispatch_origins
               WHERE launch_id=? AND cycle_id=? AND round_number>? LIMIT 1""",
            (origin.launch_id, origin.cycle_id, origin.rounds_started),
        ).fetchone():
            raise PermissionError("resident switch cycle has a dispatch outside its started rounds")
    return origin


def require_resident_switch_unstarted(site, owner):
    """Bind only the exact saved plan to its open, as yet undispatched cycle."""
    origin = _require_switch_cycle(site, owner)
    if origin.rounds_started or origin.closed_at_ns is not None or read_unattended_plan(site) != owner["plan"]:
        raise PermissionError("resident switch admission lacks its original pending cycle and saved plan")
    for _, device_id, address_id, role, address in origin.targets:
        current = preview_runtime_target(site, device_id, address_id)
        if (current.kind, current.role, current.address) != ("switch", role, address):
            raise PermissionError("resident switch endpoint changed before activation")


def require_resident_switch_claim_empty(site, owner, *, claim_sha256):
    """Require a sealed claim with no round or member admissions in Tasks."""
    origin = _require_switch_cycle(site, owner)
    if origin.closed_at_ns is None or origin.rounds_started or origin.rounds_completed:
        raise PermissionError("resident switch recovery claim lacks a sealed zero-round cycle")
    with closing(site._open("tasks")) as db:
        if _ground_switch_ac_round_schema_ready(db) and db.execute(
            """SELECT 1 FROM ground_switch_ac_round_batches
               WHERE (launch_id=? AND cycle_id=?) OR activation_sha256=? LIMIT 1""",
            (origin.launch_id, origin.cycle_id, claim_sha256),
        ).fetchone():
            raise PermissionError("resident switch recovery claim already owns an AC round")
        if is_unattended_switch_ac_plan(owner["plan"]):
            require_resident_ac_claim_empty(db, owner, claim_sha256=claim_sha256)


def require_resident_switch_completed(runtime, site, owner, *, activation_sha256):
    """Read the last complete observed round of the exact sealed predecessor."""
    origin = _require_switch_cycle(site, owner)
    if origin.closed_at_ns is None or not (origin.rounds_started == origin.rounds_completed > 0):
        raise PermissionError("resident switch recovery requires a sealed cycle with a complete last round")
    try:
        members = read_ground_switch_round_evidence(
            runtime, launch_id=origin.launch_id, cycle_id=origin.cycle_id, round_number=origin.rounds_completed,
        )
        if len(members) != len(origin.targets) or any(
            not isinstance(evidence, ParentChildEvidence) or evidence.outcome != "OBSERVED"
            or evidence.raw_receipt_sha256 is None for _, evidence in members
        ):
            raise PermissionError("resident switch recovery lacks a complete round of original observations")
        if is_unattended_switch_ac_plan(owner["plan"]):
            _require_resident_switch_ac_completed(site, origin, owner, activation_sha256)
        for dispatch, evidence in members:
            _require_original_switch_observation(runtime, dispatch, evidence)
    except (LookupError, TypeError) as exc:
        raise PermissionError("resident switch recovery lacks original round evidence") from exc
    return origin.rounds_completed


def _require_original_switch_observation(runtime, dispatch, evidence):
    read_history = (read_exact_switch_lldp_history if evidence.operation == "SWITCH_LLDP"
                    else read_exact_switch_port_history)
    observation = read_history(runtime, evidence.task_id, evidence.session_id, evidence.raw_receipt_sha256)
    if observation["captured_address"] != dispatch.address:
        raise PermissionError("resident switch observation differs from its original endpoint")


def _require_resident_switch_ac_completed(site, origin, owner, activation_sha256):
    batch_id = read_ground_switch_ac_round_batch(site, origin, activation_sha256=activation_sha256)
    for ac_origin in read_resident_ac_batch_origins(site, owner, activation_sha256=activation_sha256, batch_id=batch_id):
        task_id, session_id = ac_origin[:2]
        device_id, address_id, role, address = ac_origin[7:]
        indexed = read_collection_history_task(site, task_id)
        if (indexed is None or indexed.raw_receipt_sha256 is None
                or (indexed.session_id, indexed.operation, indexed.outcome, indexed.source_id,
                    indexed.generation_id, indexed.device_id, indexed.address_id, indexed.role) != (
                        session_id, "AC_FIT_AP_RESOURCES", "OBSERVED", origin.source_id, origin.generation_id,
                        device_id, address_id, role,
                    )):
            raise PermissionError("resident Ground AC batch lacks an original terminal observation")
        item, payload, receipt = read_exact_persisted_task_raw_evidence(
            site, task_id, session_id, indexed.raw_receipt_sha256,
        )
        capture = _native_capture_from_receipt(item, payload, receipt)
        if item != indexed or capture is None or capture.approved_address != address:
            raise PermissionError("resident Ground AC batch Raw differs from the exact capture endpoint")
        verify_ac_resource_readback(site, item, payload)


def require_resident_switch_terminal(runtime, site, root, held, owner, *, require_original_evidence=False):
    """Require an exact sealed cycle and terminal evidence for dispatched members of its last round."""
    origin = _require_switch_cycle(site, owner)
    if origin.closed_at_ns is None:
        raise PermissionError("resident switch cycle has not confirmed its drain")
    _require_terminal_round(runtime, site, root, held, origin, require_original_evidence=require_original_evidence)


def seal_retired_resident_switch_cycle(runtime, site, root, held, owner, *, settle_interrupted=True, pin_original_raw=False):
    """Close the original cycle after the caller proves the exact launch retirement."""
    if owner["launch_id"] == runtime.launch_id:
        raise PermissionError("resident Switch retirement requires a distinct launch")
    origin = _require_switch_cycle(site, owner)
    if owner["action"] != "ACTIVE" and origin.rounds_started:
        raise PermissionError("pending resident Switch plan already owns a round")
    _require_terminal_round(
        runtime, site, root, held, origin, require_original_evidence=not settle_interrupted,
        settle_interrupted=settle_interrupted and origin.closed_at_ns is None, pin_original_raw=pin_original_raw,
    )
    if origin.closed_at_ns is None:
        close_ground_switch_cycle(site, origin, require_membership=not settle_interrupted)


def _require_terminal_round(runtime, site, root, held, origin, *, settle_interrupted=False, require_original_evidence=False,
                            pin_original_raw=False):
    if not origin.rounds_started:
        # The exact cycle read rejects dispatch rows beyond its started rounds.
        return
    try:
        members = read_ground_switch_round_evidence(
            runtime, launch_id=origin.launch_id, cycle_id=origin.cycle_id, round_number=origin.rounds_started,
            require_membership=require_original_evidence,
        )
    except (LookupError, TypeError) as exc:
        raise PermissionError("resident switch original round evidence is unconfirmed") from exc
    completed = origin.rounds_started == origin.rounds_completed
    if completed and len(members) != len(origin.targets):
        raise PermissionError("resident switch completed round lacks its original members")
    for dispatch, evidence in members:
        if not isinstance(evidence, ParentChildEvidence) or evidence.outcome not in _TERMINAL_OUTCOMES:
            if settle_interrupted and not completed:
                if (isinstance(evidence, ParentChildEvidence) and evidence.outcome == "DRAIN_UNCONFIRMED"
                        and evidence.raw_receipt_sha256 is not None):
                    confirm_retired_ground_switch_drain(runtime, site, root, held, dispatch, evidence.raw_receipt_sha256)
                else:
                    _hold_empty_dispatch_raw(runtime, site, root, held, dispatch.admission)
                    finish_retired_ground_switch_dispatch(site, dispatch, current_launch_id=runtime.launch_id)
                continue
            raise PermissionError("resident switch dispatch lacks its original terminal evidence")
        if completed and evidence.outcome != "OBSERVED":
            raise PermissionError("resident switch completed round differs from its original observation")
        if evidence.raw_receipt_sha256 is None:
            _hold_empty_dispatch_raw(runtime, site, root, held, dispatch.admission)
        elif require_original_evidence and evidence.outcome == "OBSERVED":
            _require_original_switch_observation(runtime, dispatch, evidence)
        elif pin_original_raw:
            pair = _pin_dispatch_raw_pair(runtime, site, root, held, dispatch.admission)
            for (handle, file_id), ref, limit in zip(pair, evidence.receipt_refs, (4 * 1024 * 1024, 4096), strict=True):
                contents = root.api.read_snapshot(handle, root.api.snapshot_length(handle, limit))
                if file_id != ref["id"] or sha256(contents).hexdigest() != ref["sha256"]:
                    raise PermissionError("archived resident Switch Raw differs from the original dispatch")
