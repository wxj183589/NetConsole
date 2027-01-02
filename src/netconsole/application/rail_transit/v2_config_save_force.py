"""One already-approved native V2 configuration write, with durable dispatch evidence."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
from threading import Event
from time import time_ns

from netconsole.application.rail_transit.v2_config_snapshot_capture import (
    IntegerConfigSnapshotTarget, _ANSI_CONTROL, _has_incomplete_marker,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _publish_approved_empty_pair
from netconsole.core.runtime_environment import runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_collection_resources import ResourceBudget, decide_pressure
from netconsole.core.v2_integer_identity import require_id
from netconsole.models.device_detail import identify_device_platform
from netconsole.services.device_command_profile_service import (
    DEVICE_CONFIG_SAVE_FORCE_CAPABILITY_ID, resolve_platform_controlled_write_capability,
)

_COMMAND = "save force"
_DEVICE_KINDS = frozenset({"ac", "switch", "mr"})
_RESULT_LIMIT = 128 * 1024
_SAVE_FORCE_SUCCESS = re.compile(
    r"^(?:save the current configuration successfully|"
    r"saved the current configuration to mainboard device successfully)\.$",
    re.IGNORECASE,
)
_SAVE_FORCE_PROGRESS = (
    re.compile(r"^validating file\. please wait\.+$", re.IGNORECASE),
    re.compile(r"^saving docker files need some time\.$", re.IGNORECASE),
    re.compile(r"^saving docker files\.+$", re.IGNORECASE),
    re.compile(r"^done\.$", re.IGNORECASE),
)
_SAVE_FORCE_COMMAND_ECHO = re.compile(
    r"(?:(?P<prompt><[\w.-]{1,128}>|\[[\w.~*-]{1,128}\])\s*)?save force",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ConfigSaveExecution:
    outcome: str
    error_code: str | None = None
    sequence: int | None = None
    observed_at_ns: int | None = None
    receipt_sha256: str | None = None


def resolve_config_save_force_profile(kind: str, software_version: str):
    if kind not in _DEVICE_KINDS or type(software_version) is not str or "comware" not in software_version.casefold():
        raise PermissionError("configuration save requires exact H3C Comware software-version evidence")
    facts = identify_device_platform(
        vendor="H3C", device_type=kind, software_version=software_version,
    )
    profile = resolve_platform_controlled_write_capability(facts, DEVICE_CONFIG_SAVE_FORCE_CAPABILITY_ID)
    if profile.risk != "controlled_write" or profile.commands != (_COMMAND,):
        raise PermissionError("configuration save differs from the fixed approved device command")
    return profile


def _encode(document):
    return json.dumps(document, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def _publish(persist, scope, phase, *, response=None, attempt_receipt=None):
    observed_at_ns = require_id(time_ns())
    payload = _encode({
        **scope, "kind": "config-save-force-attempt", "phase": phase,
        "observed_at_ns": observed_at_ns, "attempt_receipt_sha256": attempt_receipt,
        "output": response,
    })
    if len(payload) > _RESULT_LIMIT:
        raise ValueError("configuration save response exceeds its Raw limit")
    sequence = 1 if phase == "DISPATCH_PREPARED" else 2
    receipt = _encode({
        "kind": "config-save-force-attempt", "task_id": scope["task_id"], "session_id": scope["session_id"],
        "observed_at_ns": observed_at_ns, "raw_sha256": sha256(payload).hexdigest(),
    })
    expected = sha256(receipt).hexdigest()
    if persist(sequence, payload, receipt) != expected:
        raise ValueError("configuration save Raw readback did not confirm the approved pair")
    return sequence, observed_at_ns, expected


def _confirmed_response(output):
    if type(output) is not str or not output or _has_incomplete_marker(output):
        return False

    normalized = _ANSI_CONTROL.sub("", output).replace("\ufeff", "")
    lines = [" ".join(line.split()) for line in normalized.splitlines() if line.strip()]
    if any("failed" in line.casefold() for line in lines):
        return False
    echo = _SAVE_FORCE_COMMAND_ECHO.fullmatch(lines[0]) if lines else None
    if echo:
        lines = lines[1:]
        # A bracketed diagnostic can look like a prompt. The command echo
        # must identify the same exact prompt before classification ignores it.
        if lines and lines[-1] == echo.group("prompt"):
            lines = lines[:-1]
    if not lines or not _SAVE_FORCE_SUCCESS.fullmatch(lines[-1]):
        return False

    return all(
        any(pattern.fullmatch(line) for pattern in _SAVE_FORCE_PROGRESS)
        for line in lines[:-1]
    )


def execute_approved_config_save_force(
    target, *, task_id, session_id, kind, software_version, approved_profile_id,
    session, budget, sample, stop, persist,
):
    """Persist and verify immutable intent before any device write. Never resend."""
    if (runtime_mode() is not RuntimeMode.DESKTOP or type(target) is not IntegerConfigSnapshotTarget
            or getattr(session, "host", None) != target.address
            or not callable(getattr(session, "send_command_timing", None))):
        raise PermissionError("configuration save requires its approved Desktop SSH target")
    if type(budget) is not ResourceBudget or type(stop) is not Event or not callable(sample) or not callable(persist):
        raise ValueError("configuration save requires resource checks and durable Raw publication")
    profile = resolve_config_save_force_profile(kind, software_version)
    if profile.profile_id != approved_profile_id:
        raise PermissionError("configuration save profile changed since confirmation")
    scope = {
        "schema": 1, "scope": asdict(target), "profile_id": profile.profile_id,
        "task_id": require_id(task_id), "session_id": require_id(session_id), "command": _COMMAND,
    }
    if stop.is_set():
        return ConfigSaveExecution("CANCELLED", "COMMAND_NOT_SENT")
    if not decide_pressure(sample(), budget).may_start_capture:
        return ConfigSaveExecution("FAILED", "RESOURCE_LIMIT_COMMAND_NOT_SENT")
    try:
        attempt = _publish(persist, scope, "DISPATCH_PREPARED")
    except (OSError, RuntimeError, ValueError):
        return ConfigSaveExecution("FAILED", "DISPATCH_INTENT_NOT_DURABLE")
    if stop.is_set():
        return ConfigSaveExecution("CANCELLED", "COMMAND_NOT_SENT", *attempt)
    try:
        output = session.send_command_timing(_COMMAND, read_timeout=180, last_read=2,
                                             strip_prompt=False, strip_command=False)
    except Exception:
        return ConfigSaveExecution("UNCONFIRMED", "COMMAND_RESPONSE_UNAVAILABLE", *attempt)
    if type(output) is not str or not output or len(output) > _RESULT_LIMIT:
        return ConfigSaveExecution("UNCONFIRMED", "COMMAND_RESPONSE_INVALID", *attempt)
    try:
        result = _publish(persist, scope, "RESPONSE_RECEIVED", response=output, attempt_receipt=attempt[2])
    except (OSError, ValueError, RuntimeError):
        return ConfigSaveExecution("UNCONFIRMED", "COMMAND_RESPONSE_RAW_UNAVAILABLE", *attempt)
    if _confirmed_response(output):
        return ConfigSaveExecution("OBSERVED", None, *result)
    return ConfigSaveExecution("UNCONFIRMED", "COMMAND_RESULT_NOT_CONFIRMED", *result)


def publish_config_save_force_raw(root, scoped, *, sequence, raw_file_id, receipt_file_id, payload, receipt):
    """Publish one pre-provisioned immutable attempt or response Raw pair."""
    if sequence not in {1, 2}:
        raise ValueError("configuration save Raw sequence is outside its bounded scope")
    _publish_approved_empty_pair(
        root, scoped, sequence=sequence, raw_file_id=raw_file_id, receipt_file_id=receipt_file_id,
        payload=payload, receipt=receipt, payload_limit=_RESULT_LIMIT, receipt_limit=4096,
    )
    return sha256(receipt).hexdigest()


def verify_save_force_payload(payload, admission, *, phase, observed_at_ns):
    if type(payload) is not bytes or not 1 <= len(payload) <= _RESULT_LIMIT:
        raise ValueError("configuration save Raw record exceeds its approved scope")
    document = json.loads(payload)
    if type(document) is not dict or type(document.get("scope")) is not dict:
        raise ValueError("invalid configuration save Raw record")
    try:
        target = IntegerConfigSnapshotTarget(**document["scope"])
    except TypeError as error:
        raise ValueError("invalid configuration save Raw target") from error
    identity = (target.site_id, target.source_id, target.generation_id, target.device_id, target.address_id, target.role)
    expected_identity = (admission.site_id, admission.source_id, admission.generation_id,
                         admission.device_id, admission.address_id, admission.role)
    if (identity != expected_identity or document.get("kind") != "config-save-force-attempt"
            or require_id(document.get("schema")) != 1 or document.get("phase") != phase
            or document.get("command") != _COMMAND or not isinstance(document.get("profile_id"), str)
            or (require_id(document.get("task_id")), require_id(document.get("session_id")),
                require_id(document.get("observed_at_ns"))) != (admission.task_id, admission.session_id, observed_at_ns)
            or _encode(document) != payload):
        raise ValueError("configuration save Raw record does not match its exact device or task scope")
    return document


def verify_save_force_raw_pair(raw, receipt, admission, *, phase):
    metadata = json.loads(receipt)
    stamp = require_id(metadata.get("observed_at_ns") if type(metadata) is dict else None)
    if (metadata != {
        "kind": "config-save-force-attempt", "raw_sha256": sha256(raw).hexdigest(),
        "task_id": admission.task_id, "session_id": admission.session_id, "observed_at_ns": stamp,
    } or any(type(metadata[name]) is not int for name in ("task_id", "session_id"))):
        raise ValueError("configuration write Raw receipt differs from its exact attempt scope")
    return verify_save_force_payload(raw, admission, phase=phase, observed_at_ns=stamp), stamp


def verify_save_force_intent(raw, receipt, admission):
    attempt, stamp = verify_save_force_raw_pair(raw, receipt, admission, phase="DISPATCH_PREPARED")
    if attempt.get("attempt_receipt_sha256") is not None or attempt.get("output") is not None:
        raise ValueError("configuration write dispatch evidence cannot include a response")
    return attempt, stamp


def classify_save_force_response(reply, attempt, attempt_receipt):
    output = reply.get("output")
    if (reply.get("attempt_receipt_sha256") != sha256(attempt_receipt).hexdigest()
            or attempt["scope"] != reply["scope"] or attempt["profile_id"] != reply["profile_id"]
            or type(output) is not str or not output):
        raise ValueError("configuration write response does not match the original dispatch evidence")
    return "OBSERVED" if _confirmed_response(output) else "UNCONFIRMED"
