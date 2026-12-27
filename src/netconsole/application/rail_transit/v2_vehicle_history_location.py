"""Resolve an observed MR address to its exact effective vehicle assignment."""

from collections.abc import Iterable, Mapping

from netconsole.core.v2_history_index_scope import history_utc_millis
from netconsole.core.v2_integer_identity import encode_id, require_id


def resolve_vehicle_history_location(
    assignments: Iterable[Mapping[str, object]], *, device_id: int, address_id: int, role: str, received_at: str,
) -> dict[str, int | str | None]:
    """Return a vehicle only for one exact address assignment active at receipt time."""
    device_id = require_id(device_id)
    address_id = require_id(address_id)
    if role not in {"PRIMARY", "BACKUP"}:
        raise ValueError("vehicle History address role is invalid")
    observed = history_utc_millis(received_at)
    matches: list[Mapping[str, object]] = []
    for assignment in assignments:
        if (
            require_id(assignment.get("device_id")) != device_id
            or require_id(assignment.get("address_id")) != address_id
            or assignment.get("role") != role
        ):
            continue
        start = history_utc_millis(assignment.get("effective_from"))
        finish_value = assignment.get("effective_until")
        finish = None if finish_value is None else history_utc_millis(finish_value)
        if start <= observed and (finish is None or observed < finish):
            matches.append(assignment)
    if len(matches) != 1:
        return {"status": "UNLOCATED", "vehicle_id": None, "fleet_code": None}
    match = matches[0]
    fleet_code = match.get("fleet_code")
    if type(fleet_code) is not str or not fleet_code.strip():
        return {"status": "UNLOCATED", "vehicle_id": None, "fleet_code": None}
    return {
        "status": "MATCHED",
        "vehicle_id": encode_id(require_id(match.get("vehicle_id"))),
        "fleet_code": fleet_code,
    }
