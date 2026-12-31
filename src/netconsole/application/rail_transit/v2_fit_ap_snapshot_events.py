"""Project explicitly reported AC FIT-AP states across committed snapshots.

Snapshots are observations, not event logs. A missing AP never means offline,
and only a unique AC-scoped integer APID can carry state across observations.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.parsers.h3c.ac.state_mapper import classify_fit_ap_state
from netconsole.parsers.h3c.ac.wlan_ap_address_parser import parse_wlan_ap_addresses

if TYPE_CHECKING:
    from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import IntegerAcResourceCapture

_APID = re.compile(r"[0-9]{1,18}")
_SHA256 = re.compile(r"[a-f0-9]{64}")


def _apid(value: object) -> int | None:
    if type(value) is int:
        return value if 1 <= value <= (1 << 63) - 1 else None
    if type(value) is str and _APID.fullmatch(value.strip()):
        parsed = int(value.strip())
        return parsed if 1 <= parsed <= (1 << 63) - 1 else None
    return None


def _snapshot(row: object) -> dict:
    if type(row) is not dict:
        raise ValueError("AC resource snapshot must be an object")
    required_ids = ("task_id", "session_id", "ac_id", "address_id", "source_id", "generation_id", "observed_at_ns")
    result = {key: require_id(row[key]) for key in required_ids}
    result["evidence"] = row.get("evidence")
    role_revision = row.get("address_role_revision")
    result["address_role_revision"] = require_id(role_revision) if role_revision is not None else None
    result["raw_receipt_sha256"] = row.get("raw_receipt_sha256")
    result["resources"] = row.get("resources")
    if (_SHA256.fullmatch(result["evidence"] or "") is None
            or _SHA256.fullmatch(result["raw_receipt_sha256"] or "") is None
            or type(result["resources"]) is not list
            or any(type(item) is not dict for item in result["resources"])):
        raise ValueError("AC resource snapshot lacks complete Raw-bound Facts")
    return result


def _index_snapshot(snapshot: dict) -> tuple[dict[int, dict], list[dict]]:
    by_apid: dict[int, dict] = {}
    counts: dict[int, int] = {}
    unresolved = []
    for row_number, item in enumerate(snapshot["resources"]):
        apid = _apid(item.get("apid", item.get("ap_id")))
        if apid is None:
            unresolved.append({"task_id": encode_id(snapshot["task_id"]),
                               "row_number": row_number, "reason": "APID_MISSING_OR_INVALID"})
            continue
        counts[apid] = counts.get(apid, 0) + 1
        by_apid[apid] = item
    duplicates = {apid for apid, count in counts.items() if count != 1}
    for apid in duplicates:
        by_apid.pop(apid, None)
        unresolved.append({"task_id": encode_id(snapshot["task_id"]),
                           "apid": encode_id(apid), "reason": "APID_DUPLICATE_IN_SNAPSHOT"})
    return by_apid, unresolved


def _state(item: dict) -> str:
    # The connection-record ledger can replace state with a prior connection state.
    inventory_state = item.get("state_raw")
    return classify_fit_ap_state(inventory_state) if type(inventory_state) is str else "unknown"


def _physical_ap_mac(value: object) -> str | None:
    mac = normalize_mac_key(value) if isinstance(value, str) else None
    if mac is None or mac == "000000000000" or int(mac[:2], 16) & 1:
        return None
    return mac


def index_fit_ap_snapshot_identity(
    inventory: list[dict], address_output: str,
) -> tuple[dict[int, tuple[str | None, str]], set[str]]:
    """Index exact AP evidence before the resource ledger merges Raw rows."""
    macs_by_name: dict[str, set[str]] = defaultdict(set)
    names_by_mac: dict[str, set[str]] = defaultdict(set)
    for line in address_output.splitlines():
        for name, row in parse_wlan_ap_addresses(line).items():
            value = row.get("ap_mac")
            mac = normalize_mac_key(value) if isinstance(value, str) else None
            if mac is not None:
                macs_by_name[name].add(mac)
                names_by_mac[mac].add(name)
    conflicts = {name for name, macs in macs_by_name.items() if len(macs) > 1}
    for names in names_by_mac.values():
        if len(names) > 1:
            conflicts.update(names)
    apids = Counter(_apid(row.get("apid")) for row in inventory)
    inventory_names = Counter(row.get("ap_name") for row in inventory)
    serials = Counter(fit_ap_serial_identity_key(row.get("serial_number")) for row in inventory)
    identities = {}
    for row in inventory:
        apid, name = _apid(row.get("apid")), row.get("ap_name")
        if apid is None or apids[apid] != 1:
            continue
        mac = None
        if inventory_names[name] == 1 and name in macs_by_name and name not in conflicts:
            mac = _physical_ap_mac(next(iter(macs_by_name[name])))
        serial = fit_ap_serial_identity_key(row.get("serial_number"))
        identities[apid] = (mac, serial if serials[serial] == 1 else "")
    return identities, conflicts


def project_fit_ap_snapshot_events(
    snapshots: Iterable[dict], *, captures: Mapping[int, IntegerAcResourceCapture],
    address_conflicts: Mapping[int, set[str]],
    identities: Mapping[int, dict[int, tuple[str | None, str]]],
    assignments: Mapping[int, dict[int, tuple[int, int]]] | None = None,
) -> dict:
    """Return state changes only across snapshots with the same verified capture scope.

    Each input row must already be selected from the exact AC FIT-AP Facts and
    its matching OBSERVED collection-history entry. Captures are keyed by task
    and verified against their original receipts. A missing capture breaks the
    comparison. Address conflicts are keyed by task and taken from the original
    address rows. Identities and assignments are keyed by task and APID, from
    the verified capture inventory and explicit address rows. Each transition
    retains both Raw and receipt digests.
    """
    ordered = [_snapshot(row) for row in snapshots]
    ordered.sort(key=lambda row: (row["observed_at_ns"], row["task_id"]))
    events: list[dict] = []
    unresolved: list[dict] = []
    prior_by_apid: dict[int, tuple[dict, dict]] = {}
    prior_mac_counts: Counter[str | None] = Counter()
    prior_lineage: tuple[int, int, int, int] | None = None
    prior_capture: IntegerAcResourceCapture | None = None
    prior_role_revision: int | None = None
    assignments = assignments or {}
    for current in ordered:
        lineage = (current["ac_id"], current["address_id"], current["source_id"], current["generation_id"])
        capture = captures.get(current["task_id"])
        current_by_apid, row_unresolved = _index_snapshot(current)
        # Count across all rows so a duplicate APID cannot hide a shared MAC.
        current_mac_counts = Counter(_physical_ap_mac(item.get("ap_mac")) for item in current["resources"])
        unresolved.extend(row_unresolved)
        reason = None
        if prior_lineage is not None:
            if lineage != prior_lineage:
                reason = "SOURCE_GENERATION_OR_TARGET_CHANGED"
            elif prior_capture is None or capture is None:
                reason = "AC_ENDPOINT_UNPROVEN"
            elif prior_capture != capture or prior_role_revision != current["address_role_revision"]:
                reason = "AC_ENDPOINT_CHANGED"
        if reason is not None:
            unresolved.append({"task_id": encode_id(current["task_id"]), "reason": reason})
        elif capture is not None:
            for apid, item in current_by_apid.items():
                previous = prior_by_apid.get(apid)
                if previous is None:
                    continue
                old_snapshot, old_item = previous
                old_assignment = assignments.get(old_snapshot["task_id"], {}).get(apid)
                new_assignment = assignments.get(current["task_id"], {}).get(apid)
                if old_assignment is not None and new_assignment is not None and old_assignment != new_assignment:
                    unresolved.append({"task_id": encode_id(current["task_id"]),
                                       "apid": encode_id(apid), "reason": "FIT_AP_ASSIGNMENT_CHANGED"})
                    continue
                old_mac_value = old_item.get("ap_mac")
                new_mac_value = item.get("ap_mac")
                old_mac = _physical_ap_mac(old_mac_value)
                new_mac = _physical_ap_mac(new_mac_value)
                if (old_item.get("ap_name") in address_conflicts.get(old_snapshot["task_id"], ())
                        or item.get("ap_name") in address_conflicts.get(current["task_id"], ())
                        or (old_mac_value and old_mac is None) or (new_mac_value and new_mac is None)
                        or (old_mac is not None and prior_mac_counts[old_mac] > 1)
                        or (new_mac is not None and current_mac_counts[new_mac] > 1)
                        or (old_mac is not None and new_mac is not None and old_mac != new_mac)):
                    unresolved.append({"task_id": encode_id(current["task_id"]),
                                       "apid": encode_id(apid), "reason": "AP_MAC_CONFLICT"})
                    continue
                old_serial = fit_ap_serial_identity_key(old_item.get("serial_number"))
                new_serial = fit_ap_serial_identity_key(item.get("serial_number"))
                if old_serial and new_serial and old_serial != new_serial:
                    unresolved.append({"task_id": encode_id(current["task_id"]),
                                       "apid": encode_id(apid), "reason": "AP_SERIAL_CONFLICT"})
                    continue
                before, after = _state(old_item), _state(item)
                if before == "unknown" or after == "unknown" or before == after:
                    continue
                original_old_mac, original_old_serial = identities.get(old_snapshot["task_id"], {}).get(apid, (None, ""))
                original_new_mac, original_new_serial = identities.get(current["task_id"], {}).get(apid, (None, ""))
                confirmed_old_mac = old_mac if old_mac == original_old_mac else None
                confirmed_new_mac = new_mac if new_mac == original_new_mac else None
                same_mac = confirmed_old_mac is not None and confirmed_old_mac == confirmed_new_mac
                same_serial = bool(old_serial) and old_serial == new_serial == original_old_serial == original_new_serial
                assignment = new_assignment if new_assignment == old_assignment else None
                if not (same_mac or same_serial or assignment is not None):
                    unresolved.append({"task_id": encode_id(current["task_id"]),
                                       "apid": encode_id(apid), "reason": "AP_IDENTITY_UNPROVEN"})
                    continue
                event = {
                    "event_kind": "AP_ONLINE" if after == "online" else "AP_OFFLINE",
                    "ac_id": encode_id(current["ac_id"]),
                    "address_id": encode_id(current["address_id"]),
                    "source_id": encode_id(current["source_id"]),
                    "generation_id": encode_id(current["generation_id"]),
                    "role": capture.role,
                    "address": capture.approved_address,
                    "apid": encode_id(apid),
                    "ap_mac": confirmed_new_mac or confirmed_old_mac,
                    "ap_name": item.get("ap_name"),
                    "previous_state": before,
                    "state": after,
                    "previous_observed_at_ns": str(old_snapshot["observed_at_ns"]),
                    "observed_at_ns": str(current["observed_at_ns"]),
                    "previous_task_id": encode_id(old_snapshot["task_id"]),
                    "task_id": encode_id(current["task_id"]),
                    "previous_session_id": encode_id(old_snapshot["session_id"]),
                    "session_id": encode_id(current["session_id"]),
                    "previous_raw_sha256": old_snapshot["evidence"],
                    "raw_sha256": current["evidence"],
                    "previous_raw_receipt_sha256": old_snapshot["raw_receipt_sha256"],
                    "raw_receipt_sha256": current["raw_receipt_sha256"],
                }
                if assignment is not None:
                    fit_ap_id, period = assignment
                    event["fit_ap_id"] = encode_id(fit_ap_id)
                    event["fit_ap_assignment_period"] = encode_id(period) if period else "0"
                events.append(event)
        prior_by_apid = {apid: (current, item) for apid, item in current_by_apid.items()}
        prior_mac_counts = current_mac_counts
        prior_lineage = lineage
        prior_capture = capture
        prior_role_revision = current["address_role_revision"]
    return {"events": events, "unresolved": unresolved}
