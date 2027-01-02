"""Bounded H3C AC resource capture for the V2 integer resource snapshot."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from threading import Event
from time import time_ns
from typing import Callable, Protocol

from netconsole.application.rail_transit.v2_fit_ap_snapshot_events import _apid
from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.fit_ap_serial_identity import fit_ap_serial_identity_key
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, decide_pressure
from netconsole.core.v2_integer_identity import require_id
from netconsole.parsers.h3c.ac.wlan_ap_connection_record_parser import (
    is_wlan_ap_connection_record_output_parseable,
)
from netconsole.parsers.h3c.ac.wlan_ap_parser import parse_wlan_ap_list
from netconsole.parsers.h3c.ac.wlan_ap_radio_verbose_parser import iter_wlan_ap_radio_bbssid
from netconsole.parsers.h3c.ac.wlan_ap_resource_parser import (
    FIT_AP_RESOURCE_REQUIRED_COMMANDS as FIT_AP_RESOURCE_COMMANDS,
    parse_fit_ap_resource_rows,
)
from netconsole.parsers.h3c.ac.wlan_ap_unauthenticated_parser import (
    classify_wlan_ap_unauthenticated_snapshot,
    parse_wlan_ap_unauthenticated_rows,
)
from netconsole.repositories.v2_persistent_fit_ap_resources import _resources_json

_MAX_RAW_BYTES = 4 * 1024 * 1024
UNAUTHENTICATED_AP_COMMAND = "display wlan ap unauthenticated"
CONNECTION_RECORD_COMMAND = "display wlan ap all connection-record"
SWITCH_OVER_RECORD_COMMAND = "display wlan ap statistics switch-over-record"
BBSSID_COMMAND = "display wlan ap all radio verbose filter bbssid"
FIT_AP_CAPTURE_IDENTITY = "_fit_ap_capture_identity"
_AC_RESOURCE_CORE_COMMANDS = (
    *FIT_AP_RESOURCE_COMMANDS, CONNECTION_RECORD_COMMAND, UNAUTHENTICATED_AP_COMMAND,
)
AC_RESOURCE_CAPTURE_COMMANDS = (*_AC_RESOURCE_CORE_COMMANDS, BBSSID_COMMAND)
_AC_RESOURCE_ENVELOPES = (
    frozenset(FIT_AP_RESOURCE_COMMANDS),
    frozenset((*FIT_AP_RESOURCE_COMMANDS, CONNECTION_RECORD_COMMAND)),
    frozenset((*FIT_AP_RESOURCE_COMMANDS, UNAUTHENTICATED_AP_COMMAND)),
    frozenset(_AC_RESOURCE_CORE_COMMANDS),
    frozenset((*_AC_RESOURCE_CORE_COMMANDS, SWITCH_OVER_RECORD_COMMAND)),
    frozenset(AC_RESOURCE_CAPTURE_COMMANDS),
    frozenset((*AC_RESOURCE_CAPTURE_COMMANDS, SWITCH_OVER_RECORD_COMMAND)),
)
_REPORTED_TOTAL = re.compile(
    r"(?im)^[ \t]*total[ \t]+(?:number[ \t]+of[ \t]+)?(?:configured[ \t]+)?aps"
    r"(?:[ \t]+configured)?[ \t]*:[ \t]*(\d+)[ \t]*\r?$"
)
_COMMAND_REJECTION = re.compile(
    r"(?im)^[ \t]*(?:%[ \t]*(?:unrecognized command|incomplete command|ambiguous command|"
    r"wrong parameter|too many parameters|permission denied|invalid input)\b|error:[ \t]+)"
)


class H3cAcResourceSession(Protocol):
    host: str

    def send_command_timing(
        self, command_string: str, *, read_timeout: float, last_read: float,
        strip_prompt: bool, strip_command: bool,
    ) -> str: ...


@dataclass(frozen=True, slots=True)
class IntegerAcResourceCapture:
    site_id: int
    source_id: int
    generation_id: int
    ac_id: int
    address_id: int
    role: str
    approved_address: str

    def __post_init__(self) -> None:
        for value in (self.site_id, self.source_id, self.generation_id, self.ac_id, self.address_id):
            require_id(value)
        if type(self.role) is not str or self.role not in {"PRIMARY", "BACKUP"}:
            raise ValueError("AC resource capture requires an explicit address role")
        if type(self.approved_address) is not str or not self.approved_address or "%" in self.approved_address:
            raise ValueError("AC resource capture requires one approved endpoint")


@dataclass(frozen=True, slots=True)
class AcResourceCaptureProjection:
    capture: IntegerAcResourceCapture
    observed_at_ns: int
    raw_payload: bytes
    raw_sha256: str
    resources: tuple[dict[str, object], ...]


def _raw_payload(outputs: dict[str, str]) -> bytes:
    try:
        encoded = json.dumps(
            {command: outputs[command] for command in (
                *AC_RESOURCE_CAPTURE_COMMANDS, SWITCH_OVER_RECORD_COMMAND, FIT_AP_CAPTURE_IDENTITY,
            )
             if command in outputs},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
    except (KeyError, TypeError, ValueError):
        raise ValueError("AC resource Raw envelope is invalid") from None
    if not 1 <= len(encoded) <= _MAX_RAW_BYTES:
        raise ValueError("AC resource Raw envelope exceeds its bounded size")
    return encoded


def complete_ac_resource_envelope(outputs: object) -> bool:
    """Accept exact historical and current native AC resource envelopes."""
    if type(outputs) is not dict or any(type(value) is not str for value in outputs.values()):
        return False
    if frozenset(outputs) - {FIT_AP_CAPTURE_IDENTITY} not in _AC_RESOURCE_ENVELOPES:
        return False
    if FIT_AP_CAPTURE_IDENTITY in outputs:
        try:
            read_capture_fit_ap_identity_periods(outputs)
        except (TypeError, ValueError):
            return False
    return True


def fit_ap_serial_fingerprint(serial: object) -> str:
    key = fit_ap_serial_identity_key(serial)
    return sha256(key.encode("utf-8")).hexdigest() if key else ""


def read_capture_fit_ap_identities(outputs: dict[str, str]) -> dict[str, int]:
    return {fingerprint: identity for fingerprint, (identity, _) in read_capture_fit_ap_identity_periods(outputs).items()}


def read_capture_fit_ap_identity_periods(outputs: dict[str, str]) -> dict[str, tuple[int, int]]:
    """Read original ID-only evidence and the optional recorded assignment period."""
    encoded = outputs.get(FIT_AP_CAPTURE_IDENTITY)
    if encoded is None:
        return {}
    identities = json.loads(encoded)
    if (type(identities) is not dict or not identities
        or json.dumps(identities, sort_keys=True, separators=(",", ":")) != encoded):
        raise ValueError("FIT-AP capture identity evidence is not canonical")
    evidence = {}
    for fingerprint, value in identities.items():
        if re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None:
            raise ValueError("FIT-AP capture identity fingerprint is not valid")
        if type(value) is list and len(value) == 2:
            identity, period = map(require_id, value)
        else:
            identity, period = require_id(value), 0
        evidence[fingerprint] = (identity, period)
    if len({identity for identity, _ in evidence.values()}) != len(evidence):
        raise ValueError("FIT-AP capture identities are not unique")
    return evidence


def read_observed_fit_ap_assignments(
    outputs: dict[str, str], inventory: list[dict],
) -> dict[int, tuple[int, int]]:
    """Bind the original assignment evidence to unique APIDs and inventory serials."""
    assignments = read_capture_fit_ap_identity_periods(outputs)
    if not assignments:
        return {}
    apids = [_apid(row.get("apid")) for row in inventory]
    serials = [fit_ap_serial_fingerprint(row.get("serial_number")) for row in inventory]
    apid_counts, serial_counts = Counter(apids), Counter(serials)
    return {
        apid: assignments[serial]
        for apid, serial in zip(apids, serials)
        if apid is not None and apid_counts[apid] == 1 and serial_counts[serial] == 1 and serial in assignments
    }


def derive_unauthenticated_ap_report(payload: bytes) -> dict:
    """Read-only projection of the same exact native Raw. No Static admission."""
    outputs = json.loads(payload)
    if not complete_ac_resource_envelope(outputs) or _raw_payload(outputs) != payload:
        raise ValueError("AC unauthenticated Raw command envelope differs")
    raw = outputs.get(UNAUTHENTICATED_AP_COMMAND)
    unknown = {"status": "unknown", "items": []}
    if raw is None:
        return {**unknown, "reason": "not_captured"}
    if _COMMAND_REJECTION.search(raw):
        return {**unknown, "reason": "unsupported_or_rejected"}
    # Require one exact reported count; prompt-only, empty, a recognized
    # unrelated summary and a truncated table cannot prove zero.
    totals = {int(value) for value in re.findall(
        r"(?im)^[ \t]*total[ \t]+number[ \t]+of[ \t]+connected[ \t]+auto[ \t]+aps[ \t]*:[ \t]*(\d+)[ \t]*\r?$", raw,
    )}
    if len(totals) != 1:
        return {**unknown, "reason": "unparseable"}
    rows = parse_wlan_ap_unauthenticated_rows(raw)
    if (len(rows) != next(iter(totals))
        or classify_wlan_ap_unauthenticated_snapshot(raw, rows) not in {"SUCCESS_EMPTY", "SUCCESS_WITH_ROWS"}):
        return {**unknown, "reason": "count_mismatch"}
    fields = ("ap_name", "apid", "state_raw", "model", "serial_number", "dev_type", "work_mode", "ap_mac")
    return {"status": "observed", "reason": None,
        "items": [{field: row[field] for field in fields} for row in rows]}


def _bbssid_observations(raw: str, inventory: list[dict]) -> dict[str, tuple[int | None, list[dict]]]:
    if _COMMAND_REJECTION.search(raw):
        return {}
    by_radio: dict[tuple[str, int], set[str]] = defaultdict(set)
    for name, radio_id, reported_mac in iter_wlan_ap_radio_bbssid(raw):
        mac = normalize_mac_key(reported_mac)
        if mac is not None:
            by_radio[name, radio_id].add(mac)
    mac_claims = Counter(mac for macs in by_radio.values() for mac in macs)
    names = Counter(row["ap_name"] for row in inventory)
    apids = Counter(_apid(row.get("apid")) for row in inventory)
    unique_apids = {
        row["ap_name"]: apid for row in inventory
        if names[row["ap_name"]] == 1 and (apid := _apid(row.get("apid"))) is not None and apids[apid] == 1
    }
    by_name: dict[str, list[dict]] = defaultdict(list)
    for (name, radio_id), macs in sorted(by_radio.items()):
        reported_macs = sorted(macs)
        mac = reported_macs[0]
        if len(reported_macs) != 1 or mac_claims[mac] != 1:
            status = "ambiguous"
        elif mac == "000000000000" or int(mac[:2], 16) & 1:
            status = "invalid"
        elif name not in unique_apids:
            status = "identity_unproven"
        else:
            status = "observed"
        by_name[name].append({"radio_id": radio_id, "status": status, "reported_macs": reported_macs})
    return {name: (unique_apids.get(name), observations) for name, observations in by_name.items()}


def _resource_rows(outputs: dict[str, str], ac_id: int, observed_at_ns: int) -> tuple[dict[str, object], ...]:
    if any(type(outputs.get(command)) is not str or not outputs[command] for command in FIT_AP_RESOURCE_COMMANDS):
        raise ValueError("AC resource capture did not return every required command")
    if any(_COMMAND_REJECTION.search(outputs[command]) for command in FIT_AP_RESOURCE_COMMANDS):
        raise ValueError("AC resource capture contains a command rejection")
    inventory = outputs["display wlan ap all"]
    reported_totals = {int(value) for value in _REPORTED_TOTAL.findall(inventory)}
    primary_rows = parse_wlan_ap_list(inventory)
    has_primary_rows = bool(primary_rows)
    if len(reported_totals) > 1 or (not has_primary_rows and reported_totals != {0}):
        raise ValueError("AC primary FIT-AP inventory is not confirmed")
    observed_utc = datetime.fromtimestamp(
        observed_at_ns // 1_000_000_000, UTC,
    ).isoformat(timespec="seconds")
    connection_output = outputs.get(CONNECTION_RECORD_COMMAND, "")
    connection_record_status = (
        "not_captured" if CONNECTION_RECORD_COMMAND not in outputs
        else "unsupported_or_rejected" if _COMMAND_REJECTION.search(connection_output)
        else "observed" if is_wlan_ap_connection_record_output_parseable(connection_output)
        else "unparseable"
    )
    bbssid = outputs.get(BBSSID_COMMAND)
    rows = parse_fit_ap_resource_rows(
        {command: output for command, output in outputs.items() if command != BBSSID_COMMAND},
        ac_id=ac_id, collected_at=observed_utc,
        include_connection_records=connection_record_status == "observed",
    )
    if reported_totals == {0} and (has_primary_rows or rows):
        raise ValueError("AC reported empty inventory contradicts captured AP rows")
    if reported_totals and len(rows) < next(iter(reported_totals)):
        raise ValueError("AC FIT-AP resources are fewer than the reported inventory total")
    bbssid_by_name = _bbssid_observations(bbssid, primary_rows) if bbssid is not None else {}
    # The retained observation clock makes Facts identical on cold reparse.
    normalized: list[dict[str, object]] = []
    for row in rows:
        item = {key: value for key, value in row.items() if value is not None}
        item["collected_at"] = observed_utc
        item["updated_at"] = observed_utc
        if CONNECTION_RECORD_COMMAND in outputs:
            item["connection_record_status"] = connection_record_status
        if match := bbssid_by_name.get(item.get("ap_name")):
            apid, observations = match
            item["bbssid_observations"] = [
                {**entry, "status": "identity_unproven"}
                if entry["status"] == "observed" and apid != _apid(item.get("apid")) else entry
                for entry in observations
            ]
        try:
            json.dumps(item, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError("AC resource parser returned a non-JSON value") from None
        normalized.append(item)
    normalized.sort(key=lambda item: (
        str(item.get("ap_mac") or "").casefold(), str(item.get("serial_number") or "").casefold(),
        str(item.get("ap_name") or "").casefold(),
    ))
    if bbssid_by_name:
        try:
            _resources_json(normalized)
        except ValueError:
            # Keep the original BBSSID response in Raw when its projection does not fit.
            for item in normalized:
                item.pop("bbssid_observations", None)
            _resources_json(normalized)
    return tuple(normalized)


def capture_native_ac_fit_ap_resources(
    capture: IntegerAcResourceCapture, *, session: H3cAcResourceSession,
    budget: ResourceBudget, sample, stop: Event, persist_raw=None, switch_over_supported: bool = False,
    capture_fit_ap_identity: Callable[[], str | None] | None = None,
) -> AcResourceCaptureProjection:
    """Collect the full AC resource command set without opening or closing Host I/O."""
    if (
        runtime_mode() is not RuntimeMode.DESKTOP
        or type(capture) is not IntegerAcResourceCapture
        or getattr(session, "host", None) != capture.approved_address
        or not callable(getattr(session, "send_command_timing", None))
    ):
        raise PermissionError("AC resource capture requires an approved Desktop H3C session")
    if type(budget) is not ResourceBudget or type(stop) is not Event or not callable(sample):
        raise ValueError("AC resource capture requires typed resource evidence and stop signal")
    if stop.is_set() or not decide_pressure(sample(), budget).may_start_capture:
        raise InterruptedError("AC resource capture is cancelled or held by resource budget")
    if persist_raw is not None and not callable(persist_raw):
        raise ValueError("AC resource Raw persistence callback invalid")
    from netmiko.exceptions import ReadTimeout

    outputs: dict[str, str] = {}
    payload = b""
    observed_at_ns = 0
    bbssid_output: str | None = None
    try:
        for command in _AC_RESOURCE_CORE_COMMANDS:
            if stop.is_set():
                raise InterruptedError("AC resource capture cancelled")
            try:
                output = session.send_command_timing(
                    command, read_timeout=30, last_read=2, strip_prompt=False, strip_command=False,
                )
            except ReadTimeout:
                # Preserve the exact required responses without issuing any
                # more commands on the session after the optional read times out.
                if command == CONNECTION_RECORD_COMMAND and payload:
                    break
                raise
            if (type(output) is not str or len(output.encode("utf-8")) > _MAX_RAW_BYTES
                or (command not in {UNAUTHENTICATED_AP_COMMAND, CONNECTION_RECORD_COMMAND} and not output)):
                raise ValueError("AC resource response is not bounded decoded text")
            # Check the cumulative original envelope before accepting the next
            # response; retain any already accepted complete command bytes.
            candidate = {**outputs, command: output}
            bounded = _raw_payload(candidate)
            outputs = candidate
            payload = bounded
            observed_at_ns = require_id(time_ns())
        else:
            optional_commands = (
                (SWITCH_OVER_RECORD_COMMAND, BBSSID_COMMAND) if switch_over_supported else (BBSSID_COMMAND,)
            )
            for command in optional_commands:
                if stop.is_set() or not decide_pressure(sample(), budget).may_start_capture:
                    break
                try:
                    output = session.send_command_timing(
                        command, read_timeout=15, last_read=2, strip_prompt=False, strip_command=False,
                    )
                except InterruptedError:
                    raise
                except Exception:
                    # Keep the accepted command bytes and do not reuse a failed session.
                    break
                if type(output) is not str or len(output) > _MAX_RAW_BYTES:
                    continue
                if command == BBSSID_COMMAND:
                    bbssid_output = output
                    continue
                candidate = {**outputs, command: output}
                try:
                    bounded = _raw_payload(candidate)
                except ValueError:
                    continue
                outputs, payload = candidate, bounded
        # The required inventory is complete even if connection-record timed out.
        # Its enrolled AP identities are needed for Current and state History.
        if capture_fit_ap_identity is not None:
            identity = capture_fit_ap_identity()
            if identity is not None:
                candidate = {**outputs, FIT_AP_CAPTURE_IDENTITY: identity}
                try:
                    bounded = _raw_payload(candidate)
                except ValueError:
                    # Keep the original core responses when the attachment does not fit.
                    pass
                else:
                    outputs, payload = candidate, bounded
        if bbssid_output is not None:
            # Admit BBSSID after reserving Raw for the switch report and archived identities.
            candidate = {**outputs, BBSSID_COMMAND: bbssid_output}
            try:
                bounded = _raw_payload(candidate)
            except ValueError:
                pass
            else:
                outputs, payload = candidate, bounded
    except BaseException:
        if payload and persist_raw is not None:
            persist_raw(payload, observed_at_ns)
        raise
    # Original bytes and exact receipt are committed before any parser or
    # post-capture cancellation decision, even for a rejected device command.
    if persist_raw is not None:
        persist_raw(payload, observed_at_ns)
    if stop.is_set() or not decide_pressure(sample(), budget).may_start_analysis:
        raise InterruptedError("AC resource capture cancelled or analysis deferred after read")
    rows = _resource_rows(outputs, capture.ac_id, observed_at_ns)
    return AcResourceCaptureProjection(capture, observed_at_ns, payload, sha256(payload).hexdigest(), rows)
