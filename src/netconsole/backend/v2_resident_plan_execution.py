"""Project the existing cycle clocks for one confirmed resident activation."""

from netconsole.core.v2_unattended_plan_contract import (
    AC_MESH_PLAN_FIELD,
    AC_PLAN_FIELD,
    MR_RADIO_PLAN_FIELD,
    OPTICAL_PLAN_FIELD,
    SWITCH_PLAN_FIELD,
    is_combined_dedicated_plan,
)


_EXECUTION_FIELDS = (
    "active", "state", "rounds_started", "rounds_completed", "last_execution_round",
    "last_execution_time_ns", "next_eligible_time_ns",
)


def read_resident_plan_execution(intent, unattended_cycles, *, mr_cycle, ac_cycle, mr_radio_cycle=None):
    """Read cycle locks outside the site transaction used to verify the active intent."""
    if intent.action != "ACTIVE" or intent.previous_sha256 is None:
        return None
    cycle = unattended_cycles.resident_snapshot(intent.previous_sha256)
    if cycle is None:
        return None

    plan = intent.plan
    if getattr(intent, "mr_radio_cycle_id", None) is not None:
        return _read_native_execution(mr_radio_cycle, MR_RADIO_PLAN_FIELD, intent.mr_radio_cycle_id,
                                      plan[MR_RADIO_PLAN_FIELD], cycle)
    if intent.ac_mesh_cycle_id is not None and not is_combined_dedicated_plan(plan):
        return _read_native_execution(ac_cycle, "ac_mesh_link", intent.ac_mesh_cycle_id, plan[AC_MESH_PLAN_FIELD], cycle)
    if intent.mr_cycle is not None and not any(plan.get(field) for field in (
        "quick_ping", "heartbeat", AC_PLAN_FIELD, SWITCH_PLAN_FIELD, OPTICAL_PLAN_FIELD, AC_MESH_PLAN_FIELD,
    )):
        binding = intent.mr_cycle
        return _read_native_execution(mr_cycle, "mr_mesh_link", binding["cycle_id"], binding["targets"], cycle)

    return {**{field: cycle[field] for field in _EXECUTION_FIELDS},
            "last_execution_results": cycle["last_execution_results"], "members": []}


def _read_native_execution(owner, source, cycle_id, targets, observer):
    if owner is None:
        return None
    cycle = owner.snapshot()
    members = cycle.get("members", (cycle,))
    wire_targets = [
        {**target, "device_id": str(target["device_id"]), "address_id": str(target["address_id"])}
        for target in targets
    ]
    if cycle["cycle_id"] != cycle_id or len(members) != len(targets) or any(
        member["cycle_id"] != cycle_id or member["target"] != target
        for member, target in zip(members, wire_targets, strict=True)
    ):
        return None

    # During observer stop or failure the member can still be draining.
    # Its earlier terminal result remains evidence, but it has no next round.
    stopping = observer["state"] in {"STOPPING", "STOPPED", "FAILED"}
    rows = [
        {**{field: member[field] for field in _EXECUTION_FIELDS},
         "owner": source, "target": member["target"], "last": member["last"]}
        for member in members
    ]
    execution = {field: cycle[field] for field in _EXECUTION_FIELDS}
    if stopping:
        execution["state"] = observer["state"]
        execution["next_eligible_time_ns"] = None
        for row in rows:
            row["next_eligible_time_ns"] = None
    else:
        execution["state"] = cycle["state"].upper()
    return {**execution, "last_execution_results": [], "members": rows}
