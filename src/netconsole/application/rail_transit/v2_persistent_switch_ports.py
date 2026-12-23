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
from netconsole.core.v2_switch_port_snapshot import canonicalize_switch_ports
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
    return canonicalize_switch_ports(rows)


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
    for source in (interfaces, parse_transceiver_diagnosis(values[_COMMANDS[2]])):
        for raw in source:
            if not isinstance(raw, Mapping):
                continue
            name = str(raw.get("interface_name") or "").strip()
            if not name:
                continue
            item = merged.setdefault(name, {"interface_name": name})
            for key, value in raw.items():
                if key != "interface_name" and value is not None:
                    item[key] = str(value)

    # One physical port snapshot can express only one exact peer. LLDP may
    # report multiple neighbors on that port. Preserve every report in Raw and
    # let the independent LLDP owner retain its complete neighbor list; never
    # silently overwrite or combine incompatible peers into one derived port.
    peer_fields = {"neighbor_ip", "neighbor_mac", "neighbor_interface", "neighbor_sysname"}
    peers: dict[str, set[tuple[tuple[str, str], ...]]] = {}
    for raw in parse_lldp_neighbors(values[_COMMANDS[1]]):
        name = str(raw.get("local_interface") or "").strip()
        if not name:
            continue
        merged.setdefault(name, {"interface_name": name})
        peer = tuple(sorted((key, str(value)) for key, value in raw.items() if key in peer_fields and value is not None))
        if peer:
            peers.setdefault(name, set()).add(peer)
    for name, observations in peers.items():
        if len(observations) == 1:
            merged[name].update(dict(next(iter(observations))))
    return _canonical_ports(tuple(merged.values()))


def _reject_cli_error(command: str, output: str) -> None:
    if _CLI_ERROR_RE.search(output):
        raise ValueError(f"H3C switch command failed: {command}")


def _raw_envelope(target: IntegerSwitchPortCapture, stamp: int, outputs: Mapping[str, str]) -> bytes:
    commands = []
    for command in _COMMANDS:
        if command not in outputs:
            continue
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
    budget: ResourceBudget, sample: Callable[[], ResourceSample], stop: Event, persist_raw=None,
) -> SwitchPortCapture:
    """Capture bounded H3C port evidence without opening or closing a session."""
    if runtime_mode() is not RuntimeMode.DESKTOP or type(target) is not IntegerSwitchPortCapture:
        raise PermissionError("switch port capture requires trusted Desktop scope")
    if getattr(session, "host", None) != target.approved_address or not callable(getattr(session, "send_command_timing", None)):
        raise PermissionError("switch port session differs from the approved endpoint")
    if type(budget) is not ResourceBudget or type(stop) is not Event or not callable(sample):
        raise ValueError("switch port capture requires typed resource evidence and stop signal")
    if persist_raw is not None and not callable(persist_raw):
        raise ValueError("switch port Raw persistence callback invalid")
    outputs: dict[str, str] = {}
    payload = b""
    stamp = 0
    try:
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
            candidate = {**outputs, command: output}
            candidate_stamp = require_id(time_ns())
            bounded = _raw_envelope(target, candidate_stamp, candidate)
            outputs, payload, stamp = candidate, bounded, candidate_stamp
            _reject_cli_error(command, output)
    except BaseException:
        if payload and persist_raw is not None:
            persist_raw(payload, stamp)
        raise
    if persist_raw is not None:
        persist_raw(payload, stamp)
    if stop.is_set() or not decide_pressure(sample(), budget).may_start_analysis:
        raise InterruptedError("switch port capture cancelled or analysis deferred after read")
    ports = parse_switch_port_outputs(outputs)
    return SwitchPortCapture(target, stamp, payload, sha256(payload).hexdigest(), ports)


__all__ = [
    "H3cSwitchPortSession", "IntegerSwitchPortCapture", "SwitchPortCapture",
    "capture_h3c_switch_ports", "parse_switch_port_outputs",
]
