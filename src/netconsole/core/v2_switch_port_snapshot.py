"""Shared validation for integer V2 switch-port snapshots."""

from __future__ import annotations

from collections.abc import Mapping
import json


_PORT_FIELDS = frozenset({
    "interface_name", "link_status", "protocol_status", "description", "speed", "duplex",
    "interface_type", "port_status", "pvid", "vlan", "ip_address", "mac_address", "status",
    "module_model", "module_serial_number", "module_vendor", "wavelength", "transmission_distance",
    "connector_type", "temperature", "voltage", "bias_current", "rx_power", "tx_power",
    "rx_low_alarm", "rx_high_alarm", "rx_low_warning", "rx_high_warning", "tx_low_alarm",
    "tx_high_alarm", "tx_low_warning", "tx_high_warning", "neighbor_sysname", "neighbor_interface",
    "neighbor_mac", "neighbor_ip",
})


def canonicalize_switch_ports(rows: object) -> tuple[dict[str, object | None], ...]:
    if not isinstance(rows, (list, tuple)) or len(rows) > 1000:
        raise ValueError("switch port snapshot must contain at most 1000 rows")
    normalized: dict[str, dict[str, object | None]] = {}
    for raw in rows:
        if not isinstance(raw, Mapping):
            raise ValueError("switch port snapshot rows must be objects")
        name = str(raw.get("interface_name") or "").strip()
        if not name or len(name) > 80:
            raise ValueError("switch port snapshot row lacks a bounded interface name")
        row: dict[str, object | None] = {"interface_name": name}
        for key, value in raw.items():
            if key == "interface_name":
                continue
            if key not in _PORT_FIELDS or (value is not None and type(value) is not str):
                raise ValueError("switch port snapshot contains an unsupported attribute")
            if isinstance(value, str) and len(value) > 1024:
                raise ValueError("switch port snapshot attribute is too long")
            if value is not None:
                row[key] = value
        previous = normalized.setdefault(name, {"interface_name": name})
        conflicts = {
            key for key, value in row.items()
            if key != "interface_name" and value is not None
            and previous.get(key) is not None and previous[key] != value
        }
        if conflicts:
            fields = ", ".join(sorted(conflicts))
            raise ValueError(f"switch port snapshot has conflicting duplicate {name} facts: {fields}")
        previous.update({key: value for key, value in row.items() if value is not None})
    ordered = tuple(normalized[name] for name in sorted(normalized, key=str.casefold))
    encoded = json.dumps(ordered, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    if len(encoded) > 1 * 1024 * 1024:
        raise ValueError("switch port snapshot exceeds its fact byte bound")
    return ordered
