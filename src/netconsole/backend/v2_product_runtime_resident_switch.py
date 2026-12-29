"""Read the persisted Ground switch cycle at the resident plan boundaries."""

from contextlib import closing

from netconsole.backend.v2_catalog_switch_parent_child_adapter import ParentChildEvidence
from netconsole.backend.v2_product_runtime_ground_switch_recovery import _hold_empty_dispatch_raw
from netconsole.backend.v2_product_switch_cycle import _TERMINAL_OUTCOMES, read_ground_switch_round_evidence
from netconsole.core.v2_unattended_plan_contract import SWITCH_PLAN_FIELD
from netconsole.repositories.v2_ground_switch_dispatch_origins import read_ground_switch_cycle_origin
from netconsole.repositories.v2_integer_foundation import _ground_switch_dispatch_origin_schema_ready
from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan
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


def require_resident_switch_completed(runtime, site, owner):
    """Read the last complete observed round of the exact sealed predecessor."""
    origin = _require_switch_cycle(site, owner)
    if origin.closed_at_ns is None or not (origin.rounds_started == origin.rounds_completed > 0):
        raise PermissionError("resident switch recovery requires a sealed cycle with a complete last round")
    try:
        members = read_ground_switch_round_evidence(
            runtime, launch_id=origin.launch_id, cycle_id=origin.cycle_id, round_number=origin.rounds_completed,
        )
    except (LookupError, TypeError) as exc:
        raise PermissionError("resident switch recovery lacks original round evidence") from exc
    if len(members) != len(origin.targets) or any(
        not isinstance(evidence, ParentChildEvidence) or evidence.outcome != "OBSERVED"
        or evidence.raw_receipt_sha256 is None for _, evidence in members
    ):
        raise PermissionError("resident switch recovery lacks a complete round of original observations")


def require_resident_switch_terminal(runtime, site, root, held, owner):
    """Require an exact sealed cycle and terminal evidence for dispatched members of its last round."""
    origin = _require_switch_cycle(site, owner)
    if origin.closed_at_ns is None:
        raise PermissionError("resident switch cycle has not confirmed its drain")
    if not origin.rounds_started:
        return
    try:
        members = read_ground_switch_round_evidence(
            runtime, launch_id=origin.launch_id, cycle_id=origin.cycle_id, round_number=origin.rounds_started,
        )
    except (LookupError, TypeError) as exc:
        raise PermissionError("resident switch original round evidence is unconfirmed") from exc
    for dispatch, evidence in members:
        if not isinstance(evidence, ParentChildEvidence) or evidence.outcome not in _TERMINAL_OUTCOMES:
            raise PermissionError("resident switch dispatch lacks its original terminal evidence")
        if origin.rounds_started == origin.rounds_completed and evidence.outcome != "OBSERVED":
            raise PermissionError("resident switch completed round differs from its original observation")
        if evidence.raw_receipt_sha256 is None:
            _hold_empty_dispatch_raw(runtime, site, root, held, dispatch.admission)
