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
_ZTE_COMMANDS = (
    "show version", "show interface brief", "show opticalinfo brief",
    "show lldp neighbor brief", "show lldp entry",
)
_CLI_ERROR_RE = re.compile(
    r"(?i)(?:invalid input|unrecognized command|unknown command|command not found|%\s*error|error:)",
)
_INCOMPLETE_PAGING_RE = re.compile(r"--\s*more\s*--", re.IGNORECASE)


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
    vendor: str = "H3C"

    def __post_init__(self) -> None:
        if self.vendor not in ("H3C", "ZTE"):
            raise ValueError("unsupported switch port capture vendor")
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


def confirmed_switch_port_vendor(site, device_id: int) -> str:
    from netconsole.repositories.v2_persistent_device_metadata import read_device_metadata
    metadata = read_device_metadata(site, device_id)
    vendor = metadata.vendor.casefold() if metadata and metadata.vendor else None
    if vendor in ("h3c", "华三"):
        return "H3C"
    if vendor in ("zte", "中兴"):
        # Actual show version identifies family/version before any port query.
        return "ZTE"
    raise PermissionError("switch vendor is unknown or unsupported; confirm device archive vendor")


def _capture_scope(target: IntegerSwitchPortCapture) -> dict:
    scope = asdict(target)
    if target.vendor == "H3C":
        scope.pop("vendor")
    return scope


def _capture_commands(target: IntegerSwitchPortCapture) -> tuple[str, ...]:
    return _ZTE_COMMANDS if target.vendor == "ZTE" else _COMMANDS


def _canonical_ports(rows: object) -> tuple[dict[str, object | None], ...]:
    return canonicalize_switch_ports(rows)


def _reject_conflicting_port_rows(rows: object, *, source: str) -> None:
    """Do not turn contradictory facts from one capture source into Last-write-wins Current."""
    if not isinstance(rows, (list, tuple)):
        return
    core_fields = ("link_status", "protocol_status", "rx_power", "tx_power")
    observed: dict[str, dict[str, str]] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        name = str(row.get("interface_name") or "").strip().casefold()
        if not name:
            continue
        previous = observed.setdefault(name, {})
        for field in core_fields:
            value = row.get(field)
            if value is None:
                continue
            text = str(value).strip()
            if field in previous and previous[field] != text:
                raise ValueError(f"{source} reports conflicting {field} for one switch port")
            previous[field] = text


def parse_switch_port_outputs(outputs: Mapping[str, str], *, vendor: str = "H3C") -> tuple[dict[str, object | None], ...]:
    """Merge H3C interface, LLDP and optical evidence by normalized interface name."""
    if not isinstance(outputs, Mapping):
        raise ValueError("switch port outputs must be a mapping")
    if vendor == "ZTE":
        return _parse_zte_switch_port_outputs(outputs)
    if vendor != "H3C":
        raise ValueError("unsupported switch port projection vendor")
    values = {command: outputs.get(command, "") for command in _COMMANDS}
    if any(type(value) is not str or len(value.encode("utf-8")) > _COMMAND_LIMIT for value in values.values()):
        raise ValueError("switch port command output exceeds its byte bound")
    if any(not value.strip() for value in values.values()):
        raise ValueError("H3C switch port inventory has missing command evidence")
    # A first page cannot establish either the complete port set or a unique
    # LLDP peer. Raw is retained by capture before this projection is attempted.
    if any(_INCOMPLETE_PAGING_RE.search(value) for value in values.values()):
        raise ValueError("H3C switch port inventory has incomplete paging")
    lldp_output=values[_COMMANDS[1]]
    neighbors=parse_lldp_neighbors(lldp_output)
    if (_COMMANDS[1] in lldp_output
            or re.search(r"(?m)^\s*(?:Local Interface|System Name\s+Local Interface)\b",lldp_output)):
        # A framed live reply must account for every neighbor and its terminal
        # prompt. Keep the existing bare-row parser for historical inputs.
        from netconsole.application.rail_transit.v2_integer_trackside_switch import _verified_lldp_list_reply
        neighbors=_verified_lldp_list_reply(lldp_output)
    interfaces = parse_interfaces(values[_COMMANDS[0]])
    if not interfaces:
        raise ValueError("H3C switch port inventory has no interface rows")
    optical = parse_transceiver_diagnosis(values[_COMMANDS[2]])
    _reject_conflicting_port_rows(interfaces, source="H3C interface output")
    _reject_conflicting_port_rows(optical, source="H3C optical output")
    merged: dict[str, dict[str, object | None]] = {}
    for source in (interfaces, optical):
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
    for raw in neighbors:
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


def _parse_zte_switch_port_outputs(outputs: Mapping[str, str]):
    """Project the already-supported 5960X-ES profile; never infer another vendor."""
    from netconsole.parsers.zte import zxr10
    values = [outputs.get(command, "") for command in _ZTE_COMMANDS]
    if any(type(value) is not str or len(value.encode("utf-8")) > _COMMAND_LIMIT for value in values):
        raise ValueError("ZTE switch command output exceeds its byte bound")
    _verify_zte_port_command_framing(dict(zip(_ZTE_COMMANDS, values, strict=True)))
    identity = zxr10.parse_device_identity(values[0])
    if (identity.status != "OK" or identity.value.get("product_family") != "5960X-ES"
            or identity.value.get("base_version") != "V2.00.20.03"):
        raise ValueError("ZTE switch model/version is not supported by the native port profile")
    interfaces = zxr10.parse_interfaces(values[1])
    optical = zxr10.parse_optical_summary(values[2])
    brief = zxr10.parse_lldp_brief(values[3])
    entry = zxr10.parse_lldp_entries(values[4])
    if interfaces.status != "OK" or not interfaces.value or interfaces.warnings:
        raise ValueError("ZTE interface inventory is incomplete")
    if optical.status not in ("OK", "EMPTY") or optical.warnings:
        raise ValueError("ZTE optical inventory is incomplete")
    _reject_conflicting_port_rows(interfaces.value, source="ZTE interface output")
    _reject_conflicting_port_rows(optical.value, source="ZTE optical output")
    for evidence, value in ((brief, values[3]), (entry, values[4])):
        if evidence.warnings or evidence.status not in ("OK", "NO_NEIGHBOR"):
            raise ValueError("ZTE LLDP inventory is incomplete")
        if evidence.status == "NO_NEIGHBOR" and not re.search(
            r"(?i)no neighbor|no lldp entry|neighbor number:\s*0|Local\s+Interface\s+Scope", value
        ):
            raise ValueError("ZTE LLDP absence is not explicitly reported")
    merged = {}
    allowed = ("link_status", "protocol_status", "description", "speed", "duplex",
               "module_model", "wavelength", "rx_power", "tx_power", "rx_low_alarm",
               "rx_high_alarm", "tx_low_alarm", "tx_high_alarm", "status")
    for result in (interfaces, optical):
        for raw in result.value:
            name = str(raw["interface_name"])
            item = merged.setdefault(name.casefold(), {"interface_name": name})
            for field in allowed:
                if raw.get(field) is not None:
                    item[field] = str(raw[field])
    # Only exact chassis/port identity can combine observations from two commands.
    peers = {}
    for result in (brief, entry):
        for raw in result.value:
            name = str(raw["local_interface"]).casefold()
            peer_key = (str(raw.get("chassis_id") or "").casefold(),
                        str(raw.get("neighbor_interface") or "").casefold())
            if not all(peer_key):
                raise ValueError("ZTE LLDP identity is incomplete")
            observation = peers.setdefault(name, {}).setdefault(peer_key, {})
            for field in ("neighbor_ip", "neighbor_mac", "neighbor_interface", "neighbor_sysname"):
                value = raw.get(field)
                if value is not None:
                    value = str(value)
                    if field in observation and observation[field] != value:
                        raise ValueError("ZTE LLDP peer evidence conflicts")
                    observation[field] = value
            merged.setdefault(name, {"interface_name": str(raw["local_interface"])})
    for name, observations in peers.items():
        if len(observations) == 1:
            merged[name].update(next(iter(observations.values())))
    return _canonical_ports(tuple(merged.values()))


def _verify_zte_port_command_framing(outputs: Mapping[str, str]) -> None:
    """Require terminal framing for the commands that form the port snapshot.

    ZTE parsers can return usable rows from a prefix of a paged response. The
    terminal prompt is the only bounded signal that the live command finished,
    so a truncated response must remain Raw-only instead of publishing a
    partial Current snapshot. LLDP commands retain their existing parser
    contract because their dedicated owner validates their own framing.
    """
    version = outputs.get("show version", "")
    lines = [line.strip() for line in version.splitlines() if line.strip()]
    prompt = lines[-1] if lines else ""
    if not re.fullmatch(r"[A-Za-z0-9_.:/()-]{1,128}[>#]", prompt):
        raise ValueError("ZTE switch version reply lacks terminal prompt")
    for command in ("show interface brief", "show opticalinfo brief"):
        value = outputs.get(command, "")
        rows = [line.strip() for line in value.splitlines() if line.strip()]
        if (len(rows) < 3 or rows[0] not in (command, prompt + command)
                or rows[-1] != prompt or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", value)):
            raise ValueError(f"ZTE {command} reply has incomplete command framing")


def _reject_cli_error(command: str, output: str, vendor: str = "H3C") -> None:
    if _CLI_ERROR_RE.search(output):
        raise ValueError(f"{vendor} switch command failed: {command}")


def _raw_envelope(target: IntegerSwitchPortCapture, stamp: int, outputs: Mapping[str, str]) -> bytes:
    commands = []
    for command in _capture_commands(target):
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
        "kind": "switch-port-inventory", "schema": 1 if target.vendor == "H3C" else 2, "scope": _capture_scope(target),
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
        for command in _capture_commands(target):
            if stop.is_set():
                raise InterruptedError("switch port capture cancelled")
            if not decide_pressure(sample(), budget).may_start_capture:
                raise RuntimeError("switch port capture held by resource budget")
            output = session.send_command_timing(
                command, read_timeout=30, last_read=2, strip_prompt=False, strip_command=False,
            )
            if type(output) is not str or len(output.encode("utf-8")) > _COMMAND_LIMIT:
                raise ValueError(f"{target.vendor} switch command output exceeds its byte bound: {command}")
            candidate = {**outputs, command: output}
            candidate_stamp = require_id(time_ns())
            bounded = _raw_envelope(target, candidate_stamp, candidate)
            outputs, payload, stamp = candidate, bounded, candidate_stamp
            _reject_cli_error(command, output, target.vendor)
            if target.vendor == "ZTE" and command == "show version":
                from netconsole.parsers.zte import zxr10
                identity = zxr10.parse_device_identity(output)
                if (identity.status != "OK" or identity.value.get("product_family") != "5960X-ES"
                        or identity.value.get("base_version") != "V2.00.20.03"):
                    raise ValueError("ZTE switch model/version is not supported by the native port profile")
    except BaseException:
        if payload and persist_raw is not None:
            persist_raw(payload, stamp)
        raise
    if persist_raw is not None:
        persist_raw(payload, stamp)
    if stop.is_set() or not decide_pressure(sample(), budget).may_start_analysis:
        raise InterruptedError("switch port capture cancelled or analysis deferred after read")
    ports = parse_switch_port_outputs(outputs, vendor=target.vendor)
    return SwitchPortCapture(target, stamp, payload, sha256(payload).hexdigest(), ports)


__all__ = [
    "H3cSwitchPortSession", "IntegerSwitchPortCapture", "SwitchPortCapture",
    "capture_h3c_switch_ports", "parse_switch_port_outputs",
]
