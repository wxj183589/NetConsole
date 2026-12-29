"""Project reported CAPWAP establishment times from verified AC resources."""

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime

from netconsole.application.rail_transit.v2_fit_ap_snapshot_events import _apid
from netconsole.application.rail_transit.v2_persistent_fit_ap_resources import (
    CONNECTION_RECORD_COMMAND, IntegerAcResourceCapture, fit_ap_serial_fingerprint, read_capture_fit_ap_identities,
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
    fit_ap_id: int | None
    raw_time: str
    clock: datetime


@dataclass(frozen=True, slots=True)
class AcConnectionTimeSnapshot:
    capture: IntegerAcResourceCapture
    observed_at_ns: int
    proof: dict
    reported_times: dict[int, _ReportedTime]


def _unique_rows_by_name(rows: list[dict]) -> dict[str, dict | None]:
    indexed = {}
    for row in rows:
        name = row.get("ap_name")
        if isinstance(name, str) and name:
            indexed[name] = row if name not in indexed else None
    return indexed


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
    capture_identities = read_capture_fit_ap_identities(outputs)
    serial_counts = Counter()
    if capture_identities:
        serial_counts.update(fit_ap_serial_identity_key(row.get("serial_number")) for row in inventory)
    addresses = [row for line in outputs["display wlan ap all address"].splitlines()
                 for row in parse_wlan_ap_addresses(line).values()]
    addresses_by_name = _unique_rows_by_name(addresses)
    macs = Counter(normalize_mac_key(row.get("ap_mac")) for row in addresses)
    facts_by_name = _unique_rows_by_name(snapshot["resources"])
    observed_at_ns = snapshot["observed_at_ns"]
    collected_at = datetime.fromtimestamp(observed_at_ns // 1_000_000_000, UTC).replace(tzinfo=None)
    records_by_name = _unique_rows_by_name(parse_wlan_ap_connection_record_rows(raw_records, collected_at=collected_at))
    reported_times = {}
    for name, record in records_by_name.items():
        if record is None or record["connection_state"].casefold() != "run":
            continue
        row, address, fact = inventory_by_name.get(name), addresses_by_name.get(name), facts_by_name.get(name)
        if row is None or address is None or fact is None:
            continue
        apid, mac = _apid(row.get("apid")), normalize_mac_key(address.get("ap_mac"))
        raw_time = record["connection_time"]
        if (apid is None or apids[apid] != 1 or mac is None or mac == "000000000000"
                or int(mac[:2], 16) & 1 or macs[mac] != 1
                or record["ap_mac"] not in (None, mac)
                or _apid(fact.get("apid")) != apid or normalize_mac_key(fact.get("ap_mac")) != mac
                or classify_fit_ap_state(row.get("state_raw")) != "online"
                or fact.get("connection_record_status") != "observed" or fact.get("connection_time") != raw_time):
            continue
        try:
            # The synthetic leap year only validates the fields. It is never
            # used to infer the device's calendar year or time zone.
            clock = datetime.strptime(f"2000-{raw_time}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        serial = row.get("serial_number")
        serial_key = fit_ap_serial_identity_key(serial)
        fit_ap_id = None
        if serial_key and serial_counts[serial_key] == 1:
            fit_ap_id = capture_identities.get(fit_ap_serial_fingerprint(serial))
        reported_times[apid] = _ReportedTime(
            name, mac, serial_key, fit_ap_id, raw_time, clock,
        )
    return AcConnectionTimeSnapshot(capture, observed_at_ns, {
        "observed_at_ns": str(observed_at_ns),
        "task_id": encode_id(snapshot["task_id"]), "session_id": encode_id(snapshot["session_id"]),
        "raw_sha256": snapshot["evidence"], "raw_receipt_sha256": snapshot["raw_receipt_sha256"],
    }, reported_times)


def project_capwap_establishment_updates(
    previous: AcConnectionTimeSnapshot | None, current: AcConnectionTimeSnapshot | None,
) -> list[dict]:
    if (previous is None or current is None or previous.capture != current.capture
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
                or prior.clock.date() != row.clock.date() or prior.clock >= row.clock):
            continue
        update = {**scope, **prior_proof, **current.proof,
                  "apid": encode_id(apid), "ap_name": row.ap_name, "ap_mac": row.mac,
                  "previous_device_time": prior.raw_time, "device_time": row.raw_time}
        if prior.fit_ap_id is not None and row.fit_ap_id is not None:
            if prior.fit_ap_id != row.fit_ap_id:
                continue
            update["fit_ap_id"] = encode_id(row.fit_ap_id)
        updates.append(update)
    return updates
