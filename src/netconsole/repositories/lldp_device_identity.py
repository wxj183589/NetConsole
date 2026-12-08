"""Resolve a discovery batch against the owning site's persisted device facts."""

from collections import defaultdict
from sqlite3 import Connection

from netconsole.core.ap_identity.normalizers import normalize_mac_key


def lldp_chassis_key(row):
    subtype = str(row["chassis_type"] or "").strip().casefold()
    value = str(row["chassis_id"] or "").strip()
    if subtype in {"", "mac", "4", "macaddress", "mac address"}:
        mac = normalize_mac_key(value)
        if mac:
            return ("mac", mac)
    return (subtype, value) if subtype and value else None


def load_lldp_chassis_bindings(conn: Connection) -> dict[tuple[str, str], set[str]]:
    bindings = defaultdict(set)
    for row in conn.execute(
        "SELECT chassis_type, chassis_value, device_uuid FROM device_lldp_chassis_bindings"
    ):
        bindings[(row["chassis_type"], row["chassis_value"])].add(row["device_uuid"])
    return bindings


class DeviceIdentityResolver:
    """One transaction-local bulk load. Ambiguous evidence never binds a UUID."""

    def __init__(self, conn: Connection):
        self.conn = conn
        self.devices = set()
        self.by_mac = defaultdict(set)
        self.by_serial = defaultdict(set)
        self.by_chassis = load_lldp_chassis_bindings(conn)
        for row in conn.execute(
            "SELECT d.device_uuid, d.mac_address, f.mac_address AS fact_mac, f.serial_number "
            "FROM devices d LEFT JOIN device_facts f ON f.device_uuid=d.device_uuid"
        ):
            self.devices.add(row["device_uuid"])
            for value in (row["mac_address"], row["fact_mac"]):
                mac = normalize_mac_key(value)
                if mac:
                    self.by_mac[mac].add(row["device_uuid"])
            serial = str(row["serial_number"] or "").strip().casefold()
            if serial and serial not in {"-", "--", "n/a", "unknown", "none"}:
                self.by_serial[serial].add(row["device_uuid"])
        legacy = defaultdict(set)
        for row in conn.execute(
            "SELECT l.chassis_type,l.chassis_id,l.neighbor_device_uuid "
            "FROM device_lldp_neighbors l JOIN devices d ON d.device_uuid=l.neighbor_device_uuid "
            "WHERE l.chassis_id IS NOT NULL"
        ):
            key = lldp_chassis_key(row)
            if key:
                legacy[key].add(row["neighbor_device_uuid"])
        additions = []
        for key, uuids in legacy.items():
            if key not in self.by_chassis:
                self.by_chassis[key] = uuids
                additions.extend((*key, uuid) for uuid in uuids)
        self._insert_bindings(additions)

    def resolve_batch(self, neighbors: list[dict[str, object | None]]) -> list[str | None]:
        observations = []
        chassis_candidates = defaultdict(set)
        for neighbor in neighbors:
            chassis = lldp_chassis_key({
                "chassis_type": neighbor.get("chassis_type"),
                "chassis_id": neighbor.get("chassis_id"),
            })
            candidates = self._candidates(neighbor, chassis)
            observations.append((chassis, candidates))
            if chassis:
                chassis_candidates[chassis].update(candidates)
        self._insert_bindings([
            (*key, next(iter(uuids))) for key, uuids in chassis_candidates.items() if len(uuids) == 1
        ])
        return [
            next(iter(candidates)) if len(candidates) == 1 else None
            for chassis, evidence in observations
            for candidates in (chassis_candidates[chassis] if chassis else evidence,)
        ]

    def _insert_bindings(self, rows: list[tuple[str, str, str]]) -> None:
        self.conn.executemany(
            "INSERT INTO device_lldp_chassis_bindings(chassis_type, chassis_value, device_uuid) "
            "VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
            rows,
        )

    def _candidates(self, neighbor, chassis) -> set[str]:
        candidates = set()
        if chassis:
            candidates.update(self.by_chassis.get(chassis, ()))
            if chassis[0] == "mac":
                candidates.update(self.by_mac.get(chassis[1], ()))
        mac = normalize_mac_key(neighbor.get("neighbor_mac"))
        candidates.update(self.by_mac.get(mac, ()))
        serial = str(neighbor.get("neighbor_serial_number") or "").strip().casefold()
        candidates.update(self.by_serial.get(serial, ()))
        recorded = str(neighbor.get("neighbor_device_uuid") or "")
        if recorded in self.devices:
            candidates.add(recorded)
        return candidates
