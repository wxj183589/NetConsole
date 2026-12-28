"""Durable admission history for explicitly started resident V2 plans."""
import json
import re
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from secrets import token_hex
from time import time_ns

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import (
    _rename_no_replace,
    _write_marker_handle,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import (
    _create_file,
)
from netconsole.core.v2_integer_identity import require_id
from netconsole.core.v2_unattended_plan_contract import (
    AC_PLAN_FIELD,
    plan_digest,
    validate_unattended_plan,
)
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile

_KIND = "netconsole-v2-resident-unattended-plan"
_PREFIX = "unattended-resident-plan"
_LIMIT = 32 * 1024
_ACTIONS = {"START_PENDING", "ACTIVE", "RECOVERY_CLAIM", "STOP_REQUESTED", "REVOKED"}
_HEX64 = re.compile(r"[0-9a-f]{64}")
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "static_file_id",
    "site_schema", "source_schema", "source_id", "generation_id", "plan", "plan_digest",
    "syslog_revision", "sequence", "previous_sha256", "action", "launch_id", "created_at_ns",
}


@dataclass(frozen=True, slots=True)
class ResidentPlanIntent:
    action: str
    sequence: int
    plan: dict
    plan_digest: str
    syslog_revision: str | None
    source_id: int
    generation_id: int
    launch_id: str
    record_sha256: str

    def can_recover_in(self, launch_id: str) -> bool:
        return self.launch_id != launch_id and _recoverable_prior(self.action, self.plan)


def _recoverable_prior(action: str, plan: dict) -> bool:
    # The activation gate runs before any Quick Ping, Heartbeat or AC Task, probe,
    # or Raw write. Syslog and MR/MESH can start native owners before ACTIVE.
    return action == "ACTIVE" or action == "RECOVERY_CLAIM" and _is_periodic_probe_plan(plan)


def _is_periodic_probe_plan(plan: dict) -> bool:
    return (plan["period_seconds"] is not None and bool(plan["quick_ping"] or plan["heartbeat"] or plan.get(AC_PLAN_FIELD))
            and not (plan["mr_mesh_link"] or plan["syslog_enabled"]))


def _is_resident_plan(plan: dict) -> bool:
    return plan["period_seconds"] is not None or (
        plan["syslog_enabled"] and not (plan["quick_ping"] or plan["heartbeat"] or plan["mr_mesh_link"])
    )


def _canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _filename(site_id: int, sequence: int) -> str:
    return f"{_PREFIX}-{site_id}-{sequence:020d}.json"


def _stage_prefix(site_id: int) -> str:
    return f"{_PREFIX}-{site_id}-.stage-"


def _site_metadata(runtime) -> dict:
    receipt = runtime._receipt
    return {
        "kind": _KIND, "schema": 1, "site_id": str(receipt.site_id),
        "root_volume_id": receipt.root_volume_id, "root_file_id": receipt.root_file_id,
    "static_file_id": runtime.pins.static_file_id, "site_schema": _SCHEMA_VERSION, "source_schema": 1,
    }


def _parse_event(raw: bytes, expected_metadata: dict, *, sequence: int, previous_sha256: str) -> dict:
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("resident plan event is not valid canonical JSON") from exc
    if type(record) is not dict or set(record) != _FIELDS or _canonical(record) != raw:
        raise ValueError("resident plan event scope or schema differs")
    if (any(type(record[key]) is not type(value) or record[key] != value
            for key, value in expected_metadata.items())
            or type(record["sequence"]) is not int or record["sequence"] != sequence
            or type(record["previous_sha256"]) is not str or record["previous_sha256"] != previous_sha256
            or type(record["created_at_ns"]) is not int or record["created_at_ns"] <= 0
            or type(record["action"]) is not str or record["action"] not in _ACTIONS
            or type(record["launch_id"]) is not str
            or re.fullmatch(r"[0-9a-f]{32}", record["launch_id"]) is None
            or type(record["plan_digest"]) is not str or _HEX64.fullmatch(record["plan_digest"]) is None
            or record["syslog_revision"] is not None and (type(record["syslog_revision"]) is not str
                or _HEX64.fullmatch(record["syslog_revision"]) is None)):
        raise ValueError("resident plan event scope or schema differs")
    plan = validate_unattended_plan(record["plan"])
    if (plan["site_id"] != int(expected_metadata["site_id"]) or not _is_resident_plan(plan)
            or plan_digest(plan) != record["plan_digest"]
            or plan["syslog_enabled"] != (record["syslog_revision"] is not None)
            or record["source_id"] != require_id(record["source_id"])
            or record["generation_id"] != require_id(record["generation_id"])):
        raise ValueError("resident plan event binding differs")
    return record


def _read_history(runtime, control, *, held) -> list[dict]:
    site_id = runtime.enrollment.site_id
    directory = runtime._selection.location.directory
    prefix = f"{_PREFIX}-{site_id}-"
    paths = sorted(path for path in directory.iterdir() if path.name.startswith(prefix))
    if any(path.name.startswith(_stage_prefix(site_id)) for path in paths):
        raise PermissionError("resident plan publication has an incomplete staged event")
    expected_metadata = _site_metadata(runtime)
    records = []
    previous = "0" * 64
    for sequence, path in enumerate(paths, 1):
        if path.name != _filename(site_id, sequence):
            raise PermissionError("resident plan event sequence has a gap or unexpected file")
        handle, file_id = _pin_raw_object(control, path, held)
        if file_id in {control.file_id, runtime._selection.location.file_id, runtime._receipt.root_file_id, runtime.pins.static_file_id}:
            raise PermissionError("resident plan event aliases an enrolled object")
        raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _LIMIT))
        record = _parse_event(raw, expected_metadata, sequence=sequence, previous_sha256=previous)
        records.append(record)
        previous = sha256(raw).hexdigest()
    _verify_transitions(records)
    return records


def _same_intent(left: dict, right: dict) -> bool:
    return all(left[key] == right[key] for key in ("site_id", "source_id", "generation_id", "plan", "plan_digest", "syslog_revision"))


def _verify_transitions(records: list[dict]) -> None:
    previous = None
    for record in records:
        action = record["action"]
        if action == "START_PENDING":
            if previous is not None and previous["action"] != "REVOKED":
                raise PermissionError("resident plan start overlaps an unresolved lifecycle event")
        elif action == "ACTIVE":
            if (previous is None or previous["action"] not in {"START_PENDING", "RECOVERY_CLAIM"}
                    or previous["launch_id"] != record["launch_id"] or not _same_intent(previous, record)):
                raise PermissionError("resident plan activation lacks an exact pending admission")
        elif action == "RECOVERY_CLAIM":
            if (previous is None or not _recoverable_prior(previous["action"], previous["plan"])
                    or not _same_intent(previous, record) or previous["launch_id"] == record["launch_id"]):
                raise PermissionError("resident plan recovery claim lacks a recoverable prior owner")
        elif action == "STOP_REQUESTED":
            if previous is None or previous["action"] not in {"ACTIVE", "RECOVERY_CLAIM", "START_PENDING"} or not _same_intent(previous, record):
                raise PermissionError("resident plan stop request lacks an exact selected intent")
        elif action == "REVOKED" and (
            previous is None
            or previous["action"] != "STOP_REQUESTED"
            or not _same_intent(previous, record)
        ):
            raise PermissionError("resident plan revocation lacks a drain-gated stop request")
        previous = record


def read_resident_plan_intent(runtime) -> ResidentPlanIntent | None:
    # The current runtime may already own the physical collector guard while
    # STOP_REQUESTED is being recorded. Serialize journal transitions under it.
    with (runtime.hold_site() as (site, _root, _data_held), site.transaction_guard(),
          _protected_profile(runtime._selection.location.directory) as control, ExitStack() as held):
        if (control.volume_id, control.file_id) != (runtime._selection.location.volume_id, runtime._selection.location.file_id):
            raise PermissionError("resident plan CONTROL identity changed")
        records = _read_history(runtime, control, held=held)
    if not records or records[-1]["action"] == "REVOKED":
        return None
    record = records[-1]
    return ResidentPlanIntent(record["action"], record["sequence"], record["plan"], record["plan_digest"],
                              record["syslog_revision"], record["source_id"], record["generation_id"],
                              record["launch_id"], sha256(_canonical(record)).hexdigest())


def _require_retired_close(runtime, control, held, launch_id):
    from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed

    require_retired_launch_closed(
        runtime._selection, runtime._receipt, control, held, launch_id=launch_id,
        static_file_id=runtime.pins.static_file_id,
    )


def _require_ac_terminal(runtime, site, control, held, owner):
    from netconsole.repositories.v2_ac_resource_resident_origins import require_resident_ac_terminal

    if owner["launch_id"] != runtime.launch_id:
        _require_retired_close(runtime, control, held, owner["launch_id"])
    require_resident_ac_terminal(site, owner, activation_sha256=sha256(_canonical(owner)).hexdigest())


def append_resident_plan_event(runtime, action: str, *, plan: dict, syslog_revision: str | None, source_id: int,
                               generation_id: int, prior: ResidentPlanIntent | None = None) -> ResidentPlanIntent:
    if action not in _ACTIONS:
        raise ValueError("unsupported resident plan event")
    if action == "RECOVERY_CLAIM" and prior is None:
        raise ValueError("resident plan recovery claim requires the exact prior event")
    plan = validate_unattended_plan(plan)
    if (plan["site_id"] != runtime.enrollment.site_id or not _is_resident_plan(plan)
            or (plan["syslog_enabled"] and (type(syslog_revision) is not str or _HEX64.fullmatch(syslog_revision) is None))
            or (not plan["syslog_enabled"] and syslog_revision is not None)):
        raise ValueError("resident plan must be an exact continued local-site selection")
    source_id, generation_id = require_id(source_id), require_id(generation_id)
    digest = plan_digest(plan)
    with (runtime.hold_site() as (site, _root, _data_held), site.transaction_guard(),
          runtime.hold_local_source(site) as source,
          _protected_profile(runtime._selection.location.directory) as control, ExitStack() as held):
        if (control.volume_id, control.file_id) != (runtime._selection.location.volume_id, runtime._selection.location.file_id):
            raise PermissionError("resident plan CONTROL identity changed")
        if (source.source_id, source.generation_id) != (source_id, generation_id):
            raise PermissionError("resident plan local source generation changed")
        records = _read_history(runtime, control, held=held)
        latest = records[-1] if records else None
        if prior is not None and (latest is None or sha256(_canonical(latest)).hexdigest() != prior.record_sha256):
            raise PermissionError("resident plan event changed before transition")
        if action == "RECOVERY_CLAIM" and latest is not None and latest["plan"].get(AC_PLAN_FIELD):
            _require_ac_terminal(runtime, site, control, held, latest)
        if action == "REVOKED" and latest is not None and latest["action"] == "STOP_REQUESTED":
            # The predecessor owns collection even if another launch requested stop.
            owner = records[-2]
            if owner["plan"].get(AC_PLAN_FIELD):
                _require_ac_terminal(runtime, site, control, held, owner)
            else:
                owner_launch = owner["launch_id"]
                probe_plan = _is_periodic_probe_plan(latest["plan"])
                if probe_plan and owner_launch != latest["launch_id"]:
                    raise PermissionError("resident stop owner differs from its active plan")
                if latest["launch_id"] != runtime.launch_id:
                    if prior is None or not probe_plan:
                        raise PermissionError("prior resident stop requires an exact periodic probe plan")
                    _require_retired_close(runtime, control, held, owner_launch)
        metadata = _site_metadata(runtime)
        event = {**metadata, "source_id": source_id, "generation_id": generation_id, "plan": plan,
                 "plan_digest": digest, "syslog_revision": syslog_revision,
                 "sequence": len(records) + 1, "previous_sha256": sha256(_canonical(latest)).hexdigest() if latest else "0" * 64,
                 "action": action, "launch_id": runtime.launch_id, "created_at_ns": time_ns()}
        if event.keys() != _FIELDS:
            raise ValueError("resident plan event fields changed")
        _verify_transitions([*records, event])
        raw = _canonical(event)
        if len(raw) > _LIMIT:
            raise ValueError("resident plan event exceeds storage bound")
        location = runtime._selection.location
        stage = location.directory / f"{_PREFIX}-{runtime.enrollment.site_id}-.stage-{token_hex(12)}.json"
        final = location.directory / _filename(runtime.enrollment.site_id, event["sequence"])
        forbidden = {location.file_id, runtime._receipt.root_file_id, runtime.pins.static_file_id, control.file_id}
        with ExitStack() as writer:
            handle, staged_file_id = _create_file(control, stage, writer, forbidden)
            _write_marker_handle(handle, raw)
        with ExitStack() as verify:
            handle, actual_id = _pin_raw_object(control, stage, verify)
            actual = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _LIMIT))
            if actual_id != staged_file_id or actual != raw:
                raise PermissionError("resident plan staged event readback differs")
        _rename_no_replace(stage, final)
        with ExitStack() as verify:
            handle, final_id = _pin_raw_object(control, final, verify)
            actual = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _LIMIT))
            if final_id != staged_file_id or actual != raw:
                raise PermissionError("resident plan event publication readback differs")
    return ResidentPlanIntent(action, event["sequence"], plan, digest, syslog_revision, source_id, generation_id,
                              runtime.launch_id, sha256(raw).hexdigest())
