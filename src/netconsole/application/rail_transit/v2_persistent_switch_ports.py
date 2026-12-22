"""Bounded H3C switch-port capture and deterministic port projection.

This module deliberately stops at a verified Raw envelope and parsed integer
snapshot.  Tasks admission and the four-domain schema are owned by the shared
V2 integration layer, not by this business adapter.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from hashlib import sha256
from ipaddress import ip_address
import json
import re
from threading import Event
from time import time_ns
from typing import Protocol

from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.v2_collection_resources import ResourceBudget, ResourceSample, decide_pressure
from netconsole.core.v2_integer_identity import require_id
from netconsole.parsers.h3c.interface_parser import parse_interfaces
from netconsole.parsers.h3c.lldp_parser import parse_lldp_neighbors
from netconsole.parsers.h3c.transceiver_parser import parse_transceiver_diagnosis

_RAW_LIMIT = 4 * 1024 * 1024
_COMMAND_LIMIT = 1 * 1024 * 1024
_COMMANDS = (
    "display interface brief",
    "display lldp neighbor-information list",
    "display transceiver diagnosis interface",
)
_CLI_ERROR_RE = re.compile(
    r"(?i)(?:invalid input|unrecognized command|unknown command|command not found|%\s*error|error:)",
)
_PORT_FIELDS = frozenset({
    "interface_name", "link_status", "protocol_status", "description", "speed", "duplex",
    "interface_type", "port_status", "pvid", "vlan", "ip_address", "mac_address", "status",
    "module_model", "module_serial_number", "module_vendor", "wavelength", "transmission_distance",
    "connector_type", "temperature", "voltage", "bias_current", "rx_power", "tx_power",
    "rx_low_alarm", "rx_high_alarm", "rx_low_warning", "rx_high_warning", "tx_low_alarm",
    "tx_high_alarm", "tx_low_warning", "tx_high_warning", "neighbor_sysname", "neighbor_interface",
    "neighbor_mac", "neighbor_ip",
})


class H3cSwitchPortSession(Protocol):
    host: str

    def send_command_timing(self, command: str, **options: object) -> str:
        ...


@dataclass(frozen=True, slots=True)
class IntegerSwitchPortCapture:
    """The exact integer target approved by the product caller."""

    site_id: int
    source_id: int
    generation_id: int
    device_id: int
    address_id: int
    approved_address: str

    def __post_init__(self) -> None:
        for value, label in (
            (self.site_id, "site_id"), (self.source_id, "source_id"),
            (self.generation_id, "generation_id"), (self.device_id, "device_id"),
            (self.address_id, "address_id"),
        ):
            require_id(value)
        if type(self.approved_address) is not str or "%" in self.approved_address:
            raise ValueError("switch port capture requires a canonical endpoint")
        address = ip_address(self.approved_address)
        if str(address) != self.approved_address or address.is_unspecified or address.is_multicast:
            raise ValueError("switch port capture requires a canonical endpoint")


@dataclass(frozen=True, slots=True)
class SwitchPortCapture:
    target: IntegerSwitchPortCapture
    observed_at_ns: int
    raw_payload: bytes
    raw_sha256: str
    ports: tuple[dict[str, object | None], ...]

    def __post_init__(self) -> None:
        require_id(self.observed_at_ns)
        if type(self.raw_payload) is not bytes or not 1 <= len(self.raw_payload) <= _RAW_LIMIT:
            raise ValueError("switch port Raw envelope is outside its byte bound")
        if type(self.raw_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", self.raw_sha256):
            raise ValueError("switch port Raw envelope requires a SHA-256 digest")
        if sha256(self.raw_payload).hexdigest() != self.raw_sha256:
            raise ValueError("switch port Raw envelope digest differs")
        _canonical_ports(self.ports)


def _canonical_ports(rows: object) -> tuple[dict[str, object | None], ...]:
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
        previous.update({key: value for key, value in row.items() if value is not None})
    ordered = tuple(normalized[name] for name in sorted(normalized, key=str.casefold))
    encoded = json.dumps(ordered, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    if len(encoded) > 1 * 1024 * 1024:
        raise ValueError("switch port snapshot exceeds its fact byte bound")
    return ordered


def parse_switch_port_outputs(outputs: Mapping[str, str]) -> tuple[dict[str, object | None], ...]:
    """Merge H3C interface, LLDP and optical evidence by normalized interface name."""
    if not isinstance(outputs, Mapping):
        raise ValueError("switch port outputs must be a mapping")
    values = {command: outputs.get(command, "") for command in _COMMANDS}
    if any(type(value) is not str or len(value.encode("utf-8")) > _COMMAND_LIMIT for value in values.values()):
        raise ValueError("switch port command output exceeds its byte bound")
    interfaces = parse_interfaces(values[_COMMANDS[0]])
    if not interfaces:
        raise ValueError("H3C switch port inventory has no interface rows")
    merged: dict[str, dict[str, object | None]] = {}
    for source in (
        interfaces,
        parse_lldp_neighbors(values[_COMMANDS[1]]),
        parse_transceiver_diagnosis(values[_COMMANDS[2]]),
    ):
        for raw in source:
            if not isinstance(raw, Mapping):
                continue
            name = str(raw.get("interface_name") or raw.get("local_interface") or "").strip()
            if not name:
                continue
            item = merged.setdefault(name, {"interface_name": name})
            for key, value in raw.items():
                if key not in {"interface_name", "local_interface"} and value is not None:
                    item[key] = str(value)
    return _canonical_ports(tuple(merged.values()))


def _reject_cli_error(command: str, output: str) -> None:
    if _CLI_ERROR_RE.search(output):
        raise ValueError(f"H3C switch command failed: {command}")


def _raw_envelope(target: IntegerSwitchPortCapture, stamp: int, outputs: Mapping[str, str]) -> bytes:
    commands = []
    for command in _COMMANDS:
        raw = outputs[command].encode("utf-8", errors="strict")
        commands.append({
            "command": command,
            "bytes": len(raw),
            "sha256": sha256(raw).hexdigest(),
            "output": outputs[command],
        })
    envelope = json.dumps({
        "kind": "switch-port-inventory", "schema": 1, "scope": asdict(target),
        "observed_at_ns": require_id(stamp), "commands": commands,
    }, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    if len(envelope) > _RAW_LIMIT:
        raise ValueError("switch port Raw envelope exceeds its byte bound")
    return envelope


def capture_h3c_switch_ports(
    target: IntegerSwitchPortCapture, *, session: H3cSwitchPortSession,
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event,
) -> SwitchPortCapture:
    """Capture bounded H3C port evidence without opening or closing a session."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(target) is not IntegerSwitchPortCapture:
        raise PermissionError("switch port capture requires trusted Desktop scope")
    if getattr(session, "host", None) != target.approved_address or not callable(getattr(session, "send_command_timing", None)):
        raise PermissionError("switch port session differs from the approved endpoint")
    if type(budget) is not ResourceBudget or type(stop) is not Event or not callable(sample):
        raise ValueError("switch port capture requires typed resource evidence and stop signal")
    outputs: dict[str, str] = {}
    for command in _COMMANDS:
        if stop.is_set():
            raise InterruptedError("switch port capture cancelled")
        if not decide_pressure(sample(), budget).may_start_capture:
            raise RuntimeError("switch port capture held by resource budget")
        output = session.send_command_timing(
            command, read_timeout=30, last_read=2, strip_prompt=False, strip_command=False,
        )
        if type(output) is not str or len(output.encode("utf-8")) > _COMMAND_LIMIT:
            raise ValueError(f"H3C switch command output exceeds its byte bound: {command}")
        _reject_cli_error(command, output)
        outputs[command] = output
    if stop.is_set():
        raise InterruptedError("switch port capture cancelled")
    ports = parse_switch_port_outputs(outputs)
    stamp = require_id(time_ns())
    payload = _raw_envelope(target, stamp, outputs)
    return SwitchPortCapture(target, stamp, payload, sha256(payload).hexdigest(), ports)


__all__ = [
    "H3cSwitchPortSession", "IntegerSwitchPortCapture", "SwitchPortCapture",
    "capture_h3c_switch_ports", "parse_switch_port_outputs",
]
