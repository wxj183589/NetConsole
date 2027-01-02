"""Project reported CAPWAP establishment times from verified AC resources."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

from netconsole.application.rail_transit.v2_fit_ap_snapshot_events import _apid
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import (
    CONNECTION_RECORD_COMMAND, IntegerAcResourceCapture, read_observed_fit_ap_assignments,
)
from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.core.v2_integer_identity import encode_id
from netconsole.parsers.h3c.ac.state_mapper import classify_fit_ap_state
from netconsole.parsers.h3c.ac.wlan_ap_address_parser import parse_wlan_ap_addresses
from netconsole.parsers.h3c.ac.wlan_ap_connection_record_parser import parse_wlan_ap_connection_record_rows
from netconsole.parsers.h3c.ac.wlan_ap_parser import parse_wlan_ap_list


@dataclass(frozen=True, slots=True)
class _ReportedTime:
    ap_name: str
    mac: str
    serial_key: str
    assignment: tuple[int, int] | None
    raw_time: str
    clock: datetime
    uses_mac_selector: bool


@dataclass(frozen=True, slots=True)
class AcConnectionTimeSnapshot:
    capture: IntegerAcResourceCapture
    observed_at_ns: int
    address_role_revision: int | None
    proof: dict
    reported_times: dict[int, _ReportedTime]


def _unique_rows_by_name(rows: list[dict]) -> dict[str, dict | None]:
    indexed = {}
    for row in rows:
        name = row.get("ap_name")
        if isinstance(name, str) and name:
            indexed[name] = row if name not in indexed else None
    return indexed


class AcConnectionRecords:
    """Index the verified Raw report once and preserve its ambiguous selectors."""

    def __init__(self, records: list[dict], inventory: list[dict], addresses: list[dict]):
        self.by_name = defaultdict(list)
        self.by_mac = defaultdict(list)
        for record in records:
            self.by_name[record["ap_name"]].append(record)
            if record["ap_mac"] is not None:
                self.by_mac[record["ap_mac"]].append(record)
        self.mac_names = defaultdict(set)
        for entry in (*inventory, *addresses):
            name = entry["ap_name"]
            if mac := normalize_mac_key(name):
                self.mac_names[mac].add(name)

    def select(
        self, name: str, mac: str, fact: dict, assignment: tuple[int, int] | None,
    ) -> tuple[dict | None, str | None]:
        candidates = [*self.by_name.get(name, ()),
                      *(row for row in self.by_mac.get(mac, ()) if row["ap_name"] != name)]
        if not candidates:
            return None, "CONNECTION_RECORD_ABSENT"
        record = candidates[0]
        if len(candidates) != 1 or record["ap_mac"] not in (None, mac):
            return None, "CONNECTION_RECORD_IDENTITY_UNPROVEN"
        fact_name = fact.get("ap_name")
        selector = record["ap_name"]
        if selector != name:
            # Older Facts can carry the command's MAC selector as their AP name.
            if (assignment is None or fact_name not in (name, selector)
                    or fact.get("raw_line") != record["raw_line"]
                    or self.mac_names.get(mac, set()) - {name}):
                return None, "AP_IDENTITY_UNPROVEN"
        elif fact_name != name:
            return None, "AP_IDENTITY_UNPROVEN"
        return record, None


def read_verified_connection_times(
    snapshot: dict, outputs: dict, capture: IntegerAcResourceCapture | None,
) -> AcConnectionTimeSnapshot | None:
    """Use only snapshots already reconciled against original Raw and Facts."""
    if capture is None:
        return None
    raw_records = outputs.get(CONNECTION_RECORD_COMMAND)
    if not raw_records:
        return None

    inventory = parse_wlan_ap_list(outputs["display wlan ap all"])
    apids = Counter(_apid(row.get("apid")) for row in inventory)
    inventory_by_name = _unique_rows_by_name(inventory)
    assignments = read_observed_fit_ap_assignments(outputs, inventory)
    addresses = [row for line in outputs["display wlan ap all address"].splitlines()
                 for row in parse_wlan_ap_addresses(line).values()]
    addresses_by_name = _unique_rows_by_name(addresses)
    macs = Counter(normalize_mac_key(row.get("ap_mac")) for row in addresses)
    facts_by_name = _unique_rows_by_name(snapshot["resources"])
    facts_by_identity = defaultdict(list)
    for fact in snapshot["resources"]:
        facts_by_identity[_apid(fact.get("apid")), normalize_mac_key(fact.get("ap_mac"))].append(fact)
    observed_at_ns = snapshot["observed_at_ns"]
    collected_at = datetime.fromtimestamp(observed_at_ns // 1_000_000_000, UTC).replace(tzinfo=None)
    records = AcConnectionRecords(parse_wlan_ap_connection_record_rows(raw_records, collected_at=collected_at),
                                  inventory, addresses)
    reported_times = {}
    for name, row in inventory_by_name.items():
        address = addresses_by_name.get(name)
        if row is None or address is None:
            continue
        apid, mac = _apid(row.get("apid")), normalize_mac_key(address.get("ap_mac"))
        if (apid is None or apids[apid] != 1 or mac is None or mac == "000000000000"
                or int(mac[:2], 16) & 1 or macs[mac] != 1
                or classify_fit_ap_state(row.get("state_raw")) != "online"):
            continue
        facts = facts_by_identity.get((apid, mac), ())
        if len(facts) != 1:
            continue
        fact = facts[0]
        if facts_by_name.get(fact.get("ap_name")) is not fact or fact.get("connection_record_status") != "observed":
            continue
        assignment = assignments.get(apid)
        record, _ = records.select(name, mac, fact, assignment)
        if record is None or record["connection_state"].casefold() != "run":
            continue
        raw_time = record["connection_time"]
        if fact.get("connection_time") != raw_time:
            continue
        try:
            # The synthetic leap year only validates the fields. It is never
            # used to infer the device's calendar year or time zone.
            clock = datetime.strptime(f"2000-{raw_time}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        serial = row.get("serial_number")
        serial_key = fit_ap_serial_identity_key(serial)
        reported_times[apid] = _ReportedTime(
            name, mac, serial_key, assignment, raw_time, clock, record["ap_name"] != name,
        )
    return AcConnectionTimeSnapshot(capture, observed_at_ns, snapshot.get("address_role_revision"), {
        "observed_at_ns": str(observed_at_ns),
        "task_id": encode_id(snapshot["task_id"]), "session_id": encode_id(snapshot["session_id"]),
        "raw_sha256": snapshot["evidence"], "raw_receipt_sha256": snapshot["raw_receipt_sha256"],
    }, reported_times)


def project_capwap_establishment_updates(
    previous: AcConnectionTimeSnapshot | None, current: AcConnectionTimeSnapshot | None,
) -> list[dict]:
    if (previous is None or current is None or previous.capture != current.capture
            or previous.address_role_revision != current.address_role_revision
            or previous.observed_at_ns >= current.observed_at_ns):
        return []
    capture = current.capture
    scope = {
        "ac_id": encode_id(capture.ac_id), "address_id": encode_id(capture.address_id),
        "source_id": encode_id(capture.source_id), "generation_id": encode_id(capture.generation_id),
        "role": capture.role, "address": capture.approved_address,
        "device_time_source": "AC_CONNECTION_RECORD", "observed_at_source": "AC_RESOURCE_CAPTURE",
    }
    prior_proof = {f"previous_{key}": value for key, value in previous.proof.items()}
    updates = []
    for apid, row in current.reported_times.items():
        prior = previous.reported_times.get(apid)
        if (prior is None or prior.mac != row.mac
                or (prior.serial_key and row.serial_key and prior.serial_key != row.serial_key)
                or ((prior.uses_mac_selector or row.uses_mac_selector) and prior.assignment != row.assignment)
                or prior.clock.date() != row.clock.date() or prior.clock >= row.clock):
            continue
        update = {**scope, **prior_proof, **current.proof,
                  "apid": encode_id(apid), "ap_name": row.ap_name, "ap_mac": row.mac,
                  "previous_device_time": prior.raw_time, "device_time": row.raw_time}
        if prior.assignment is not None and row.assignment is not None:
            if prior.assignment != row.assignment:
                continue
            fit_ap_id, period = row.assignment
            update["fit_ap_id"] = encode_id(fit_ap_id)
            update["fit_ap_assignment_period"] = encode_id(period) if period else "0"
        updates.append(update)
    return updates
