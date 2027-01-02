"""Durable admission history for explicitly started resident V2 plans."""
import json
import re
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from ipaddress import ip_address
from os import scandir
from os.path import lexists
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
    AC_MESH_PLAN_FIELD,
    AC_PLAN_FIELD,
    MR_RADIO_PLAN_FIELD,
    OPTICAL_PLAN_FIELD,
    SWITCH_OPERATIONS,
    SWITCH_PLAN_FIELD,
    is_combined_dedicated_plan,
    is_unattended_switch_ac_plan,
    is_unattended_switch_syslog_plan,
    plan_digest,
    validate_unattended_plan,
)
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION, _verify_collection_schema
from netconsole.storage.v2_catalog_operator_receipt import _protected_profile

_KIND = "netconsole-v2-resident-unattended-plan"
_PREFIX = "unattended-resident-plan"
_LIMIT = 32 * 1024
_ACTIONS = {"START_PENDING", "ACTIVE", "RECOVERY_CLAIM", "STOP_REQUESTED", "REVOKED"}
_PENDING_ACTIONS = {"START_PENDING", "RECOVERY_CLAIM"}
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_MR_CYCLE = "mr_cycle"
_SWITCH_CYCLE_ID = "switch_cycle_id"
_OPTICAL_CYCLE_ID = "optical_cycle_id"
_AC_MESH_CYCLE_ID = "ac_mesh_cycle_id"
MR_RADIO_CYCLE_FIELD = "mr_radio_cycle_id"
_DEDICATED_CYCLES = (
    (OPTICAL_PLAN_FIELD, _OPTICAL_CYCLE_ID), (AC_MESH_PLAN_FIELD, _AC_MESH_CYCLE_ID),
    (MR_RADIO_PLAN_FIELD, MR_RADIO_CYCLE_FIELD),
)
_SWITCH_SYSLOG_RUN_ID = "switch_syslog_run_id"
_PLAN_GENERATION = "plan_generation"
_STOP_REASON = "stop_reason"
_SWITCH_SYSLOG_RETIREMENT_PREFIX = "resident-switch-syslog-retired-"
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
    mr_cycle: dict | None = None
    switch_cycle_id: str | None = None
    switch_syslog_run_id: int | None = None
    previous_sha256: str | None = None
    optical_cycle_id: str | None = None
    ac_mesh_cycle_id: str | None = None
    plan_generation: int = 1
    stop_reason: str | None = None
    mr_radio_cycle_id: str | None = None

    def can_recover_in(self, launch_id: str) -> bool:
        """Check the recovery shape before the append verifies owner evidence."""
        requires_pending_listener = (self.action in _PENDING_ACTIONS and _uses_bound_syslog_listener(self.plan)
                                     and not (self.action == "RECOVERY_CLAIM" and _is_mixed_syslog_probe_plan(self.plan)
                                              and not self.plan.get(SWITCH_PLAN_FIELD)))
        return (self.launch_id != launch_id and (not self.plan.get("mr_mesh_link") or self.mr_cycle is not None)
                and (not self.plan.get(MR_RADIO_PLAN_FIELD) or self.mr_radio_cycle_id is not None)
                and (not requires_pending_listener or self.switch_syslog_run_id is not None)
                and _recoverable_prior(self.action, self.plan, self.mr_cycle,
                                       switch_syslog_run_id=self.switch_syslog_run_id))


def _recoverable_prior(action: str, plan: dict, mr_cycle=None, *, switch_syslog_run_id=None) -> bool:
    if any(plan.get(field) for field, _ in _DEDICATED_CYCLES):
        return action == "ACTIVE" or action in _PENDING_ACTIONS
    if plan.get(SWITCH_PLAN_FIELD):
        if _is_mixed_syslog_probe_plan(plan):
            return action in _PENDING_ACTIONS or action == "ACTIVE" and switch_syslog_run_id is not None
        if _is_switch_probe_plan_without_syslog(plan):
            return action in {"ACTIVE", "RECOVERY_CLAIM"}
        if action not in {"ACTIVE", "RECOVERY_CLAIM"}:
            return False
        if plan.get("syslog_enabled") and (
            not is_unattended_switch_syslog_plan(plan) or action == "ACTIVE" and switch_syslog_run_id is None
        ):
            return False
        if plan.get("mr_mesh_link"):
            operations = {row["operation"] for row in plan[SWITCH_PLAN_FIELD]}
            return (mr_cycle is not None
                    and operations.issubset(SWITCH_OPERATIONS)
                    and not any(plan.get(field) for field in ("quick_ping", "heartbeat", AC_PLAN_FIELD)))
        return is_unattended_switch_ac_plan(plan) or not any(
            plan.get(field) for field in ("quick_ping", "heartbeat", AC_PLAN_FIELD)
        )
    if is_resident_syslog_only_plan(plan):
        return action == "ACTIVE" or action in _PENDING_ACTIONS
    if action == "START_PENDING" and (_is_mixed_syslog_probe_plan(plan) or _is_probe_only_periodic_plan(plan)):
        return True
    # Bound MR members wait for ACTIVE before collecting. Syslog can start earlier.
    return action == "ACTIVE" or action == "RECOVERY_CLAIM" and (
        _is_periodic_probe_plan(plan) or _is_mixed_syslog_probe_plan(plan)
        or (mr_cycle is not None and not plan["syslog_enabled"])
    )


def _is_mixed_syslog_probe_plan(plan: dict) -> bool:
    return (plan["syslog_enabled"] and plan["period_seconds"] is not None and bool(plan["quick_ping"] or plan["heartbeat"])
            and not (plan.get(AC_PLAN_FIELD) or plan.get("mr_mesh_link")))


def _is_switch_probe_plan_without_syslog(plan: dict) -> bool:
    return (bool(plan.get(SWITCH_PLAN_FIELD) and (plan["quick_ping"] or plan["heartbeat"]))
            and not any(plan.get(field) for field in (
                "syslog_enabled", AC_PLAN_FIELD, "mr_mesh_link", OPTICAL_PLAN_FIELD, AC_MESH_PLAN_FIELD,
            )))


def _is_periodic_probe_plan(plan: dict) -> bool:
    return (plan["period_seconds"] is not None and bool(plan["quick_ping"] or plan["heartbeat"] or plan.get(AC_PLAN_FIELD))
            and not (plan.get("mr_mesh_link") or plan["syslog_enabled"]))


def _is_probe_only_periodic_plan(plan: dict) -> bool:
    return (_is_periodic_probe_plan(plan)
            and not any(plan.get(field) for field in (AC_PLAN_FIELD, SWITCH_PLAN_FIELD, OPTICAL_PLAN_FIELD, AC_MESH_PLAN_FIELD)))


def is_resident_syslog_only_plan(plan: dict) -> bool:
    return plan["syslog_enabled"] and plan["period_seconds"] is None


def _uses_bound_syslog_listener(plan: dict) -> bool:
    return (is_resident_syslog_only_plan(plan) or is_unattended_switch_syslog_plan(plan)
            or _is_mixed_syslog_probe_plan(plan)
            or plan["syslog_enabled"] and is_combined_dedicated_plan(plan))


def _is_resident_plan(plan: dict) -> bool:
    return (plan["period_seconds"] is not None or
            (plan["syslog_enabled"] and not (plan["quick_ping"] or plan["heartbeat"] or plan["mr_mesh_link"])))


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


def _validate_mr_cycle(binding, plan):
    if (type(binding) is not dict or binding.keys() != {"cycle_id", "targets"}
            or type(binding["cycle_id"]) is not str or _HEX32.fullmatch(binding["cycle_id"]) is None
            or type(binding["targets"]) is not list or not plan["mr_mesh_link"]
            or len(binding["targets"]) != len(plan["mr_mesh_link"])):
        raise ValueError("resident MR cycle requires the exact ordered plan selection")
    for target, selected in zip(binding["targets"], plan["mr_mesh_link"], strict=True):
        if (type(target) is not dict or target.keys() != {"device_id", "address_id", "role", "address"}
                or any(require_id(target[key]) != selected[key] for key in selected)
                or target["role"] not in ("PRIMARY", "BACKUP") or type(target["address"]) is not str
                or "%" in target["address"] or str(ip_address(target["address"])) != target["address"]):
            raise ValueError("resident MR cycle endpoint differs from its plan")


def _parse_event(raw: bytes, expected_metadata: dict, *, sequence: int, previous_sha256: str) -> dict:
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("resident plan event is not valid canonical JSON") from exc
    optional = {_MR_CYCLE, _SWITCH_CYCLE_ID, _SWITCH_SYSLOG_RUN_ID, _PLAN_GENERATION, _STOP_REASON}
    optional.update(key for _, key in _DEDICATED_CYCLES)
    if (type(record) is not dict or set(record) - optional != _FIELDS
            or _canonical(record) != raw):
        raise ValueError("resident plan event scope or schema differs")
    if (any(type(record[key]) is not type(value) or record[key] != value
            for key, value in expected_metadata.items())
            or type(record["sequence"]) is not int or record["sequence"] != sequence
            or type(record["previous_sha256"]) is not str or record["previous_sha256"] != previous_sha256
            or type(record["created_at_ns"]) is not int or record["created_at_ns"] <= 0
            or type(record["action"]) is not str or record["action"] not in _ACTIONS
            or type(record["launch_id"]) is not str
            or _HEX32.fullmatch(record["launch_id"]) is None
            or type(record["plan_digest"]) is not str or _HEX64.fullmatch(record["plan_digest"]) is None
            or record["syslog_revision"] is not None and (type(record["syslog_revision"]) is not str
                or _HEX64.fullmatch(record["syslog_revision"]) is None)):
        raise ValueError("resident plan event scope or schema differs")
    plan = validate_unattended_plan(record["plan"])
    require_id(record.get(_PLAN_GENERATION, 1))
    if _STOP_REASON in record and (record[_STOP_REASON] != "PAUSE" or record["action"] not in {"STOP_REQUESTED", "REVOKED"}):
        raise ValueError("resident plan stop reason differs")
    if (plan["site_id"] != int(expected_metadata["site_id"]) or not _is_resident_plan(plan)
            or plan_digest(plan) != record["plan_digest"]
            or plan["syslog_enabled"] != (record["syslog_revision"] is not None)
            or record["source_id"] != require_id(record["source_id"])
            or record["generation_id"] != require_id(record["generation_id"])):
        raise ValueError("resident plan event binding differs")
    if _MR_CYCLE in record:
        _validate_mr_cycle(record[_MR_CYCLE], plan)
    if ((_SWITCH_CYCLE_ID in record) != bool(plan.get(SWITCH_PLAN_FIELD))
            or _SWITCH_CYCLE_ID in record and (type(record[_SWITCH_CYCLE_ID]) is not str
                or _HEX32.fullmatch(record[_SWITCH_CYCLE_ID]) is None)):
        raise ValueError("resident plan requires an exact native switch cycle binding")
    for source, cycle_key in _DEDICATED_CYCLES:
        if ((cycle_key in record) != bool(plan.get(source)) or cycle_key in record and (
            type(record[cycle_key]) is not str or _HEX32.fullmatch(record[cycle_key]) is None
        )):
            raise ValueError("resident plan requires an exact dedicated-source cycle binding")
    if _SWITCH_SYSLOG_RUN_ID in record:
        if record["action"] != "ACTIVE" or not _uses_bound_syslog_listener(plan):
            raise ValueError("resident Syslog run requires an active bound Syslog plan")
        require_id(record[_SWITCH_SYSLOG_RUN_ID])
    elif record["action"] == "ACTIVE" and plan["syslog_enabled"] and is_combined_dedicated_plan(plan):
        raise PermissionError("active mixed resident plan lacks its exact listener")
    return record


def _read_history(runtime, control, *, held, recovering_stage=None) -> list[dict]:
    site_id = runtime.enrollment.site_id
    directory = runtime._selection.location.directory
    prefix = f"{_PREFIX}-{site_id}-"
    paths = sorted(path for path in directory.iterdir() if path.name.startswith(prefix))
    stages = [path for path in paths if path.name.startswith(_stage_prefix(site_id))]
    if stages != ([] if recovering_stage is None else [recovering_stage]):
        raise PermissionError("resident plan publication has an incomplete staged event")
    if recovering_stage is not None:
        paths.remove(recovering_stage)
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
    return (left.get(_PLAN_GENERATION, 1) == right.get(_PLAN_GENERATION, 1)
            and all(left[key] == right[key] for key in ("site_id", "source_id", "generation_id", "plan", "plan_digest", "syslog_revision")))


def _claim_syslog_path(runtime, owner):
    digest = sha256(_canonical(owner)).hexdigest()
    return runtime._selection.location.directory / f"resident-claim-syslog-{owner['site_id']}-{digest}.proof"


def _claim_syslog_record(owner, run_id):
    return {
        "kind": "netconsole-v2-resident-claim-syslog", "schema": 1,
        "claim_sha256": sha256(_canonical(owner)).hexdigest(), "run_id": require_id(run_id),
    }


def _claim_syslog_forbidden(runtime, control):
    pins = runtime.pins
    return {control.file_id, runtime._receipt.root_file_id, pins.static_file_id,
            pins.dynamic_file_id, pins.tasks_file_id, pins.history_file_id, pins.raw_layer_id,
            pins.reservation.guard_file_id}


def _read_claim_syslog_run(runtime, control, held, owner):
    try:
        handle, file_id = _pin_raw_object(control, _claim_syslog_path(runtime, owner), held)
    except FileNotFoundError:
        return None
    raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
    value = json.loads(raw)
    if (file_id in _claim_syslog_forbidden(runtime, control) or type(value) is not dict
            or _canonical(_claim_syslog_record(owner, value.get("run_id"))) != raw):
        raise PermissionError("resident claim Syslog binding differs")
    return value["run_id"]


def bind_resident_pending_syslog(runtime, intent: ResidentPlanIntent, run_id: int) -> None:
    """Bind a pending plan to its allocated listener before the native owner can write Raw."""
    from netconsole.backend.v2_product_runtime_heartbeat import _write_proof
    from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_allocation

    location = runtime._selection.location
    with (runtime.hold_site() as (site, _, __), site.transaction_guard(),
          _protected_profile(location.directory) as control, ExitStack() as held):
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("resident plan CONTROL identity changed")
        records = _read_history(runtime, control, held=held)
        if not records:
            raise PermissionError("pending resident Syslog plan is missing")
        owner = records[-1]
        record = _claim_syslog_record(owner, run_id)
        if (record["claim_sha256"] != intent.record_sha256 or owner["launch_id"] != runtime.launch_id
                or owner["action"] not in _PENDING_ACTIONS or not _uses_bound_syslog_listener(owner["plan"])):
            raise PermissionError("pending resident Syslog plan changed before listener admission")
        require_resident_syslog_allocation(runtime, site, control, held, {**owner, _SWITCH_SYSLOG_RUN_ID: run_id})
        _write_proof(control, _claim_syslog_path(runtime, owner), record, _claim_syslog_forbidden(runtime, control))


def _verify_transitions(records: list[dict]) -> None:
    previous = None
    for record in records:
        action = record["action"]
        binding = record.get(_MR_CYCLE)
        previous_binding = previous.get(_MR_CYCLE) if previous else None
        if action == "START_PENDING":
            if previous is not None and (previous["action"] != "REVOKED"
                    or record.get(_PLAN_GENERATION, 1) < previous.get(_PLAN_GENERATION, 1)):
                raise PermissionError("resident plan start overlaps an unresolved lifecycle event")
        elif action == "ACTIVE":
            if (previous is None or previous["action"] not in _PENDING_ACTIONS
                    or previous["launch_id"] != record["launch_id"] or not _same_intent(previous, record)):
                raise PermissionError("resident plan activation lacks an exact pending admission")
        elif action == "RECOVERY_CLAIM":
            if (previous is None or not _recoverable_prior(previous["action"], previous["plan"], previous_binding,
                                                          switch_syslog_run_id=previous.get(_SWITCH_SYSLOG_RUN_ID))
                    or not _same_intent(previous, record) or previous["launch_id"] == record["launch_id"]):
                raise PermissionError("resident plan recovery claim lacks a recoverable prior owner")
            if _SWITCH_CYCLE_ID in record and record[_SWITCH_CYCLE_ID] == previous.get(_SWITCH_CYCLE_ID):
                raise PermissionError("resident switch recovery requires a new switch cycle")
            if any(key in record and record[key] == previous.get(key) for _, key in _DEDICATED_CYCLES):
                raise PermissionError("resident dedicated-source recovery requires a new cycle")
            if binding is not None or previous_binding is not None:
                if (binding is None or previous_binding is None or binding["targets"] != previous_binding["targets"]
                        or binding["cycle_id"] == previous_binding["cycle_id"]):
                    raise PermissionError("resident MR recovery must retain endpoints with a new cycle")
        elif action == "STOP_REQUESTED":
            if previous is None or previous["action"] not in {"ACTIVE", "RECOVERY_CLAIM", "START_PENDING"} or not _same_intent(previous, record):
                raise PermissionError("resident plan stop request lacks an exact selected intent")
        elif action == "REVOKED" and (
            previous is None
            or previous["action"] != "STOP_REQUESTED"
            or not _same_intent(previous, record)
            or previous.get(_STOP_REASON) != record.get(_STOP_REASON)
        ):
            raise PermissionError("resident plan revocation lacks a drain-gated stop request")
        if previous is not None and action in {"ACTIVE", "STOP_REQUESTED", "REVOKED"}:
            if binding != previous_binding:
                raise PermissionError("resident MR cycle changed during its lifecycle")
            if record.get(_SWITCH_CYCLE_ID) != previous.get(_SWITCH_CYCLE_ID):
                raise PermissionError("resident switch cycle changed during its lifecycle")
            if any(record.get(key) != previous.get(key) for _, key in _DEDICATED_CYCLES):
                raise PermissionError("resident dedicated-source cycle changed during its lifecycle")
        previous = record


def read_resident_plan_intent(runtime, *, include_revoked=False) -> ResidentPlanIntent | None:
    # The current runtime may already own the physical collector guard while
    # STOP_REQUESTED is being recorded. Serialize journal transitions under it.
    with runtime.hold_site() as (site, _root, _data_held), site.transaction_guard():
        return _read_pinned_resident_plan_intent(runtime, include_revoked=include_revoked)


def _read_pinned_resident_plan_intent(runtime, *, include_revoked=False) -> ResidentPlanIntent | None:
    """Read under the caller's exact collector transaction or exclusive Static writer guard."""
    location = runtime._selection.location
    with _protected_profile(location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("resident plan CONTROL identity changed")
        records = _read_history(runtime, control, held=held)
        if not records or not include_revoked and records[-1]["action"] == "REVOKED":
            return None
        record = records[-1]
        syslog_run_id = record.get(_SWITCH_SYSLOG_RUN_ID)
        if record["action"] in _PENDING_ACTIONS and _uses_bound_syslog_listener(record["plan"]):
            syslog_run_id = _read_claim_syslog_run(runtime, control, held, record)
    return ResidentPlanIntent(record["action"], record["sequence"], record["plan"], record["plan_digest"],
                              record["syslog_revision"], record["source_id"], record["generation_id"],
                              record["launch_id"], sha256(_canonical(record)).hexdigest(),
                              record.get(_MR_CYCLE), record.get(_SWITCH_CYCLE_ID), syslog_run_id,
                              previous_sha256=record["previous_sha256"], optical_cycle_id=record.get(_OPTICAL_CYCLE_ID),
                              ac_mesh_cycle_id=record.get(_AC_MESH_CYCLE_ID),
                              plan_generation=record.get(_PLAN_GENERATION, 1), stop_reason=record.get(_STOP_REASON),
                              mr_radio_cycle_id=record.get(MR_RADIO_CYCLE_FIELD))


def _require_retired_close(runtime, control, held, launch_id):
    from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed

    require_retired_launch_closed(
        runtime._selection, runtime._receipt, control, held, launch_id=launch_id,
        static_file_id=runtime.pins.static_file_id,
    )


def _require_retired_periodic_probes(runtime, site, root, control, records, index):
    from netconsole.backend.v2_product_runtime_heartbeat_recovery import require_retired_resident_heartbeat_terminal
    from netconsole.backend.v2_product_runtime_quick_ping_recovery import require_retired_resident_quick_ping_terminal

    owner = records[index]
    pending = records[index - 1] if owner["action"] == "ACTIVE" else owner
    if (owner["launch_id"] == runtime.launch_id or not runtime.is_recovered_writer(owner["launch_id"])
            or pending["launch_id"] != owner["launch_id"] or not _same_intent(pending, owner)):
        raise PermissionError("resident periodic probes require the exact retired writer and its original admission")
    admitted_from_ns = pending["created_at_ns"]
    if owner["plan"]["quick_ping"]:
        require_retired_resident_quick_ping_terminal(runtime, site, root, control, owner,
                                                     admitted_from_ns=admitted_from_ns, allow_unadmitted=True)
    if owner["plan"]["heartbeat"]:
        require_retired_resident_heartbeat_terminal(runtime, site, root, control, owner,
                                                     admitted_from_ns=admitted_from_ns, allow_unadmitted=True)


def _require_periodic_probe_recovery(runtime, site, root, control, held, records):
    owner = records[-1]
    launch_id = owner["launch_id"]
    if runtime.is_recovered_writer(launch_id):
        _require_retired_periodic_probes(runtime, site, root, control, records, len(records) - 1)
        return
    # A fixed Product launch has consumed its ticket before opening the Catalog.
    # Its predecessor may have opened with a different unresolved plan owner.
    consumed = control.canonical_root / f"product-native-launch-{runtime.launch_id}-consumed.proof"
    try:
        _pin_raw_object(control, consumed, held)
    except FileNotFoundError:
        if owner["action"] == "START_PENDING":
            raise PermissionError("pending periodic probes require the exact retired writer") from None
    else:
        _require_retired_close(runtime, control, held, launch_id)


def _require_pending_syslog_recovery(runtime, site, root, data_held, control, held, records):
    from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_archive

    launches = {runtime.launch_id}
    for owner in reversed(records):
        if owner["action"] not in _PENDING_ACTIONS:
            break
        launch_id = owner["launch_id"]
        if launch_id in launches:
            raise PermissionError("resident Syslog recovery requires distinct retired launches")
        launches.add(launch_id)
        run_id = _read_claim_syslog_run(runtime, control, held, owner)
        if run_id is None:
            if _is_mixed_syslog_probe_plan(owner["plan"]):
                _require_retired_close(runtime, control, held, launch_id)
                continue
            raise PermissionError("resident Syslog recovery claim lacks an exact listener binding")
        if not require_resident_syslog_archive(runtime, site, root, data_held, control, held,
                                               {**owner, _SWITCH_SYSLOG_RUN_ID: run_id},
                                               admitted_from_ns=owner["created_at_ns"]):
            _require_retired_close(runtime, control, held, launch_id)


def _require_retired_mixed_syslog_probes(runtime, site, root, data_held, control, held, records, index):
    from netconsole.backend.v2_product_runtime_heartbeat_recovery import _require_retired_resident_heartbeat_evidence
    from netconsole.backend.v2_product_runtime_quick_ping_recovery import _require_retired_resident_quick_ping_evidence
    from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_archive

    # Syslog may start on a claim, but probes start only after ACTIVE. An
    # unactivated successor cannot replace the original probe admissions.
    while records[index]["action"] == "RECOVERY_CLAIM":
        index -= 1
    owner = records[index]
    pending = records[index - 1] if owner["action"] == "ACTIVE" else owner
    launch_id = owner["launch_id"]
    if (owner["action"] not in {"START_PENDING", "ACTIVE"} or pending["action"] not in _PENDING_ACTIONS
            or pending["launch_id"] != launch_id or launch_id == runtime.launch_id or not _same_intent(pending, owner)):
        raise PermissionError("resident Syslog probes require an exact retired writer and its original admission")
    admitted_from_ns = pending["created_at_ns"]
    if not runtime.is_recovered_writer(launch_id):
        try:
            _require_retired_close(runtime, control, held, launch_id)
        except FileNotFoundError:
            # A later launch can reverify the published retirement proof for
            # the original interrupted listener after a successor claim.
            run_id = _owned_syslog_run(runtime, control, held, owner, pending)
            if run_id is None or _read_claim_syslog_run(runtime, control, held, pending) != run_id:
                raise
            if not require_resident_syslog_archive(runtime, site, root, data_held, control, held,
                                                   {**owner, _SWITCH_SYSLOG_RUN_ID: run_id},
                                                   admitted_from_ns=admitted_from_ns):
                raise
    if owner["plan"]["quick_ping"]:
        _require_retired_resident_quick_ping_evidence(runtime, site, root, control, owner,
                                                     admitted_from_ns=admitted_from_ns, allow_unadmitted=True)
    if owner["plan"]["heartbeat"]:
        _require_retired_resident_heartbeat_evidence(runtime, site, root, control, owner,
                                                     admitted_from_ns=admitted_from_ns, allow_unadmitted=True)


def _owned_syslog_run(runtime, control, held, owner, pending):
    if owner["action"] in _PENDING_ACTIONS and _uses_bound_syslog_listener(owner["plan"]):
        return _read_claim_syslog_run(runtime, control, held, owner)
    run_id = owner.get(_SWITCH_SYSLOG_RUN_ID)
    if (run_id is None and is_resident_syslog_only_plan(owner["plan"]) and pending is not None
            and pending["action"] in _PENDING_ACTIONS and pending["launch_id"] == owner["launch_id"]
            and _same_intent(pending, owner)):
        return _read_claim_syslog_run(runtime, control, held, pending)
    return run_id


def _require_mixed_switch_owner_drained(runtime, site, root, data_held, control, held, records, index):
    from netconsole.backend.v2_product_runtime_resident_switch import seal_retired_resident_switch_cycle
    from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_archive

    owner = records[index]
    pending = records[index - 1] if owner["action"] == "ACTIVE" else owner
    run_id = _owned_syslog_run(runtime, control, held, owner, pending)
    if run_id is None or _read_claim_syslog_run(runtime, control, held, pending) != run_id:
        raise PermissionError("retired mixed Switch plan lacks its exact original listener")
    if not require_resident_syslog_archive(runtime, site, root, data_held, control, held,
                                           {**owner, _SWITCH_SYSLOG_RUN_ID: run_id},
                                           admitted_from_ns=pending["created_at_ns"]):
        _require_retired_close(runtime, control, held, owner["launch_id"])
    _require_mixed_switch_probes_drained(site, owner, admitted_from_ns=pending["created_at_ns"])
    seal_retired_resident_switch_cycle(runtime, site, root, data_held, owner)


def _switch_syslog_retirement_path(control, stop):
    return control.canonical_root / f"{_SWITCH_SYSLOG_RETIREMENT_PREFIX}{sha256(_canonical(stop)).hexdigest()}.proof"


def _switch_syslog_retirement_stages(path):
    prefix = f"{path.stem}.stage-"
    return [entry for entry in path.parent.iterdir() if entry.name.startswith(prefix)]


def _require_retired_switch_syslog_listener(runtime, control, held, pending, owner):
    run_id = owner.get(_SWITCH_SYSLOG_RUN_ID)
    if run_id is None or _read_claim_syslog_run(runtime, control, held, pending) != run_id:
        raise PermissionError("retired Switch and Syslog plan lacks its exact original listener")


def _switch_syslog_retirement_proof(runtime, control, owner, stop):
    pins = runtime.pins
    return {
        "kind": "netconsole-v2-resident-switch-syslog-retired", "schema": 1,
        "stop_sha256": sha256(_canonical(stop)).hexdigest(), "owner_launch_id": owner["launch_id"],
        "site_id": owner["site_id"], "source_id": owner["source_id"], "generation_id": owner["generation_id"],
        "control_file_id": control.file_id, "tasks_file_id": pins.tasks_file_id,
        "history_file_id": pins.history_file_id, "raw_layer_id": pins.raw_layer_id,
    }


def _require_switch_syslog_retirement_proof(runtime, control, held, pending, owner, stop, *, create=False):
    from netconsole.backend.v2_product_runtime_heartbeat import _write_proof

    _require_retired_switch_syslog_listener(runtime, control, held, pending, owner)
    path = _switch_syslog_retirement_path(control, stop)
    if _switch_syslog_retirement_stages(path):
        raise PermissionError("resident Switch and Syslog retirement publication is incomplete")
    proof = _switch_syslog_retirement_proof(runtime, control, owner, stop)
    forbidden = _claim_syslog_forbidden(runtime, control)
    if create and runtime.is_recovered_writer(owner["launch_id"]) and not lexists(path):
        # Preserve the verified retirement across another exit before journal publication.
        stage = path.with_suffix(f".stage-{token_hex(12)}")
        _write_proof(control, stage, proof, forbidden)
        _rename_no_replace(stage, path)
    handle, file_id = _pin_raw_object(control, path, held)
    if file_id in forbidden or control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096)) != _canonical(proof):
        raise PermissionError("retired Switch and Syslog writer proof differs from the original stop")


def _require_retired_switch_syslog_drained(runtime, site, root, data_held, control, held, pending, owner, stop,
                                          *, require_existing_close=False, verified_close=None):
    from netconsole.backend.v2_product_runtime_resident_switch import (
        require_resident_switch_terminal, seal_retired_resident_switch_cycle,
    )
    from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_closed

    _require_switch_syslog_retirement_proof(runtime, control, held, pending, owner, stop)
    close = require_resident_syslog_closed(runtime, site, root, data_held, control, held, owner,
                                          verify_archive=verified_close is None)
    if verified_close is not None and close != verified_close:
        raise PermissionError("resident Syslog close changed before revocation")
    if require_existing_close:
        require_resident_switch_terminal(runtime, site, root, data_held, owner, require_original_evidence=True)
    else:
        seal_retired_resident_switch_cycle(runtime, site, root, data_held, owner, settle_interrupted=False)


def _is_switch_syslog_retirement_plan(plan):
    return is_unattended_switch_syslog_plan(plan) and not any(
        plan.get(field) for field in (AC_PLAN_FIELD, "mr_mesh_link", OPTICAL_PLAN_FIELD, AC_MESH_PLAN_FIELD)
    )


def _settle_retired_switch_syslog_bind_failure(runtime, site, root, data_held, control, held, owner, *, sealed=False):
    """Retire an unactivated Switch/Syslog start with positive native bind-failure evidence."""
    from netconsole.backend.v2_product_runtime_resident_switch import (
        require_resident_switch_claim_empty, seal_retired_resident_switch_cycle,
    )
    from netconsole.backend.v2_product_runtime_syslog_history import has_resident_syslog_bind_unavailable

    plan = owner["plan"]
    if (owner["action"] != "START_PENDING" or owner["launch_id"] == runtime.launch_id
            or not _is_switch_syslog_retirement_plan(plan) or plan["quick_ping"] or plan["heartbeat"]):
        return False
    run_id = _read_claim_syslog_run(runtime, control, held, owner)
    if run_id is None or not has_resident_syslog_bind_unavailable(runtime, site, root, data_held, control, held, owner, run_id):
        return False
    if not sealed:
        seal_retired_resident_switch_cycle(runtime, site, root, data_held, owner, settle_interrupted=False)
    require_resident_switch_claim_empty(site, owner, claim_sha256=sha256(_canonical(owner)).hexdigest())
    return True


def _retired_switch_syslog_stop(runtime, control, records, plan):
    if len(records) < 3 or not _is_switch_syslog_retirement_plan(plan):
        return None
    pending, owner, stop = records[-3:]
    if (stop["action"] == "STOP_REQUESTED" and stop["plan"] == plan
            and owner["action"] == "ACTIVE" and owner["launch_id"] != runtime.launch_id
            and (runtime.is_recovered_writer(owner["launch_id"])
                 or lexists(_switch_syslog_retirement_path(control, stop)))):
        return pending, owner, stop
    return None


@contextmanager
def _hold_revoked_switch_syslog_archive(runtime, site, root, control, prior):
    if prior is None:
        yield None
        return

    from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_closed

    location = runtime._selection.location
    if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
        raise PermissionError("resident plan CONTROL identity changed")
    with ExitStack() as held, ExitStack() as data_held:
        with site.transaction_guard(), runtime.hold_local_source(site) as source:
            records = _read_history(runtime, control, held=held)
            if not records or sha256(_canonical(records[-1])).hexdigest() != prior.record_sha256:
                raise PermissionError("resident plan event changed before transition")
            if (source.source_id, source.generation_id) != (prior.source_id, prior.generation_id):
                raise PermissionError("resident plan local source generation changed")
            retired = _retired_switch_syslog_stop(runtime, control, records, prior.plan)
            if retired is not None:
                _require_switch_syslog_retirement_proof(runtime, control, held, *retired, create=True)
        if retired is None:
            yield None
            return
        _, owner, _ = retired
        # Closed Syslog evidence remains pinned until revocation is published.
        close = require_resident_syslog_closed(runtime, site, root, data_held, control, held, owner, verify_archive=True)
        yield retired, close


def _recover_staged_switch_syslog_retirement(runtime, site, root, data_held, control, held):
    from netconsole.backend.v2_product_launch_rotation import _move_ticket, _rename_ticket, require_retired_writer_exited
    from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_closed

    records = _read_history(runtime, control, held=held)
    if (len(records) < 3 or records[-1]["action"] != "STOP_REQUESTED" or records[-2]["action"] != "ACTIVE"
            or not _is_switch_syslog_retirement_plan(records[-2]["plan"])):
        return
    pending, owner, stop = records[-3:]
    final = _switch_syslog_retirement_path(control, stop)
    stages = _switch_syslog_retirement_stages(final)
    if not stages:
        return
    if (len(stages) != 1 or owner["launch_id"] == runtime.launch_id or lexists(final)
            or re.fullmatch(r".stage-[0-9a-f]{24}", stages[0].name[len(final.stem):]) is None):
        raise PermissionError("resident Switch and Syslog staged retirement identity is unconfirmed")
    expected = _canonical(_switch_syslog_retirement_proof(runtime, control, owner, stop))
    with _rename_ticket(control, stages[0]) as (handle, staged_id), runtime.hold_local_source(site) as source:
        staged_bytes = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
        if (staged_id in _claim_syslog_forbidden(runtime, control) or staged_bytes != expected
                or (source.source_id, source.generation_id) != (stop["source_id"], stop["generation_id"])):
            raise PermissionError("resident Switch and Syslog staged retirement differs from the original stop")
        require_retired_writer_exited(runtime._selection, runtime._receipt, site, control, held,
                                      launch_id=owner["launch_id"], static_file_id=runtime.pins.static_file_id)
        _require_retired_switch_syslog_listener(runtime, control, held, pending, owner)
        require_resident_syslog_closed(runtime, site, root, data_held, control, held, owner, verify_archive=True)
        _move_ticket(handle, final)
    reader, final_id = _pin_raw_object(control, final, held)
    if final_id != staged_id or control.api.read_snapshot(reader, control.api.snapshot_length(reader, 4096)) != expected:
        raise PermissionError("resident Switch and Syslog recovered retirement readback differs")


def _is_staged_mixed_probe_stop(owner):
    plan = owner["plan"]
    return (owner["action"] == "ACTIVE"
            and _is_mixed_syslog_probe_plan(plan) and bool(plan["quick_ping"] and plan["heartbeat"])
            and not plan.get(SWITCH_PLAN_FIELD) and not any(plan.get(field) for field, _ in _DEDICATED_CYCLES))


def _require_staged_mixed_probe_stop(runtime, site, root, data_held, control, held, records):
    """Recheck original evidence only; a staged event cannot settle or dispatch work."""
    from netconsole.backend.v2_product_runtime_syslog_history import (
        require_resident_syslog_archive, require_resident_syslog_closed,
    )

    pending, owner, _stop = records[-3:]
    run_id = _owned_syslog_run(runtime, control, held, owner, pending)
    if run_id is None or _read_claim_syslog_run(runtime, control, held, pending) != run_id:
        raise PermissionError("staged mixed stop lacks its original listener binding")
    bound = {**owner, _SWITCH_SYSLOG_RUN_ID: run_id}
    interrupted = require_resident_syslog_archive(
        runtime, site, root, data_held, control, held, bound, admitted_from_ns=pending["created_at_ns"],
    )
    if not interrupted:
        require_resident_syslog_closed(runtime, site, root, data_held, control, held, bound, verify_archive=True)
    _require_retired_mixed_syslog_probes(runtime, site, root, data_held, control, held, records, len(records) - 2)


def recover_staged_switch_syslog_revocation(runtime) -> None:
    """Recover exact retired stop evidence, including a fully drained three-source stop or pause."""
    from netconsole.backend.v2_product_launch_rotation import _move_ticket, _rename_ticket

    location = runtime._selection.location
    prefix = _stage_prefix(runtime.enrollment.site_id)
    # An archived writer needs exclusive DATA. This precheck only chooses the guard;
    # publication still requires the journal and stage under CONTROL and DATA pins.
    staged_retirement = any(path.name.startswith(_SWITCH_SYSLOG_RETIREMENT_PREFIX) and ".stage-" in path.name
                            for path in location.directory.iterdir())
    with (runtime.hold_site(exclusive=staged_retirement) as (site, root, data_held), site.transaction_guard(),
          _protected_profile(location.directory) as control, ExitStack() as held):
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("resident plan CONTROL identity changed")
        stages = [path for path in location.directory.iterdir() if path.name.startswith(prefix)]
        if not stages:
            if staged_retirement:
                _recover_staged_switch_syslog_retirement(runtime, site, root, data_held, control, held)
            return
        if len(stages) != 1 or re.fullmatch(r"[0-9a-f]{24}\.json", stages[0].name[len(prefix):]) is None:
            raise PermissionError("resident plan staged revocation identity is unconfirmed")
        stage, = stages
        records = _read_history(runtime, control, held=held, recovering_stage=stage)
        failed_bind = [record["action"] for record in records[-2:]] == ["START_PENDING", "STOP_REQUESTED"]
        if not failed_bind and [record["action"] for record in records[-3:]] not in (
            ["START_PENDING", "ACTIVE", "STOP_REQUESTED"], ["RECOVERY_CLAIM", "ACTIVE", "STOP_REQUESTED"],
        ):
            raise PermissionError("resident plan staged revocation lacks its exact stopped owner")
        owner, stop = records[-2:]
        mixed_stop = _is_staged_mixed_probe_stop(owner)
        if not mixed_stop and not _is_switch_syslog_retirement_plan(owner["plan"]):
            raise PermissionError("resident plan staged revocation is outside supported recovery")
        with _rename_ticket(control, stage) as (handle, staged_id):
            if staged_id in _claim_syslog_forbidden(runtime, control):
                raise PermissionError("resident plan staged event aliases an enrolled object")
            raw = control.api.read_snapshot(handle, control.api.snapshot_length(handle, _LIMIT))
            event = _parse_event(raw, _site_metadata(runtime), sequence=stop["sequence"] + 1,
                                 previous_sha256=sha256(_canonical(stop)).hexdigest())
            if (event["action"] != "REVOKED" or event["created_at_ns"] < stop["created_at_ns"]
                    or event["launch_id"] == runtime.launch_id
                    or not mixed_stop and event["launch_id"] == owner["launch_id"]
                    or not runtime.is_recovered_writer(event["launch_id"])):
                raise PermissionError("resident plan staged revocation lacks its exact retired writer")
            # The parser permits only PAUSE or an absent reason. The transition
            # requires the staged revocation to retain the exact stop reason.
            _verify_transitions([*records, event])
            with runtime.hold_local_source(site) as source:
                if (source.source_id, source.generation_id) != (stop["source_id"], stop["generation_id"]):
                    raise PermissionError("resident plan local source generation changed")
                if mixed_stop:
                    _require_staged_mixed_probe_stop(runtime, site, root, data_held, control, held, records)
                elif failed_bind:
                    if not _settle_retired_switch_syslog_bind_failure(
                        runtime, site, root, data_held, control, held, owner, sealed=True,
                    ):
                        raise PermissionError("resident plan staged revocation lacks bind failure evidence")
                else:
                    _require_retired_switch_syslog_drained(
                        runtime, site, root, data_held, control, held, records[-3], owner, stop, require_existing_close=True,
                    )
                final = location.directory / _filename(site.site_id, event["sequence"])
                _move_ticket(handle, final)
        reader, final_id = _pin_raw_object(control, final, held)
        if final_id != staged_id or control.api.read_snapshot(reader, control.api.snapshot_length(reader, _LIMIT)) != raw:
            raise PermissionError("resident plan recovered revocation readback differs")


def _require_mixed_switch_probes_drained(site, owner, *, admitted_from_ns):
    from netconsole.repositories.v2_integer_foundation import _verify_formal_quick_ping_schema

    targets = {field: {(row["device_id"], row["address_id"]) for row in owner["plan"][field]}
               for field in ("heartbeat", "quick_ping")}
    with closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        if targets["heartbeat"] and any(pair in targets["heartbeat"] for pair in db.execute(
            """SELECT c.device_id,c.address_id FROM collection_admissions c JOIN tasks t USING(task_id)
               WHERE c.operation='HEARTBEAT' AND c.source_id=? AND c.generation_id=? AND c.admitted_at_ns>=?
                 AND (c.outcome IS NULL OR c.outcome='DRAIN_UNCONFIRMED'
                      OR t.state NOT IN ('COMPLETED','RAW_ONLY','FAILED','CANCELLED'))""",
            (owner["source_id"], owner["generation_id"], admitted_from_ns),
        )):
            raise PermissionError("retired mixed Switch plan has an unfinished Heartbeat admission")
        if targets["quick_ping"]:
            _verify_formal_quick_ping_schema(db, "tasks")
            if any(pair in targets["quick_ping"] for pair in db.execute(
                """SELECT q.device_id,q.address_id FROM quick_ping_admissions q
                   JOIN sessions s USING(session_id) JOIN tasks t USING(task_id)
                   WHERE s.source_id=? AND s.generation_id=?
                     AND t.state NOT IN ('COMPLETED','CANCELLED','PREPARATION_ABANDONED')""",
                (owner["source_id"], owner["generation_id"]),
            )):
                raise PermissionError("retired mixed Switch plan has an unfinished Quick Ping admission")


@contextmanager
def _hold_archived_switch_quick_ping_writers(runtime, prior):
    """Pin earlier writer evidence for the active plan and any interrupted recovery claims."""
    if (prior is None or prior.action not in {"ACTIVE", "RECOVERY_CLAIM"} or prior.launch_id == runtime.launch_id
            or not _is_switch_probe_plan_without_syslog(prior.plan) or not prior.plan["quick_ping"]
            or prior.plan["heartbeat"] or (prior.action == "ACTIVE" and runtime.is_recovered_writer(prior.launch_id))):
        yield frozenset()
        return

    from netconsole.backend.v2_product_launch_rotation import require_retired_writer_exited

    # Verify archived writers under exclusive DATA. Keep the same CONTROL
    # objects pinned while the subsequent verification reads shared DATA.
    with ExitStack() as held:
        with runtime.hold_site(exclusive=True) as (site, _, _), runtime.hold_local_source(site) as source:
            if (source.source_id, source.generation_id) != (prior.source_id, prior.generation_id):
                raise PermissionError("archived resident Switch and Quick Ping source generation changed")
            control = held.enter_context(_protected_profile(runtime._selection.location.directory))
            launches = [prior.launch_id]
            if prior.action == "RECOVERY_CLAIM":
                records = _read_history(runtime, control, held=held)
                if not records or sha256(_canonical(records[-1])).hexdigest() != prior.record_sha256:
                    raise PermissionError("resident plan event changed before archived writer verification")
                index = len(records) - 1
                while records[index]["action"] == "RECOVERY_CLAIM":
                    index -= 1
                if records[index]["action"] != "ACTIVE":
                    raise PermissionError("resident switch probes lack the original active writer")
                launches = [record["launch_id"] for record in records[index:]]
            archived_writers = []
            for launch_id in launches:
                if launch_id == runtime.launch_id:
                    raise PermissionError("resident switch probes require distinct retired launches")
                if not runtime.is_recovered_writer(launch_id):
                    require_retired_writer_exited(runtime._selection, runtime._receipt, site, control, held,
                                                  launch_id=launch_id, static_file_id=runtime.pins.static_file_id)
                    archived_writers.append(launch_id)
        yield frozenset(archived_writers)


def _require_retired_switch_probe_plan(runtime, site, root, data_held, control, records, index, *, archived_writers=frozenset()):
    from netconsole.backend.v2_product_runtime_heartbeat_recovery import require_retired_resident_heartbeat_terminal
    from netconsole.backend.v2_product_runtime_quick_ping_recovery import (
        _require_retired_resident_quick_ping_evidence, require_retired_resident_quick_ping_terminal,
    )
    from netconsole.backend.v2_product_runtime_resident_switch import seal_retired_resident_switch_cycle

    claims = []
    launches = {runtime.launch_id}
    while records[index]["action"] == "RECOVERY_CLAIM":
        claim = records[index]
        launch_id = claim["launch_id"]
        if launch_id in launches or not (launch_id in archived_writers or runtime.is_recovered_writer(launch_id)):
            raise PermissionError("resident switch probes require exact retired recovery claims")
        launches.add(launch_id)
        claims.append(claim)
        index -= 1

    owner, pending = records[index], records[index - 1]
    launch_id = owner["launch_id"]
    archived_owner = launch_id in archived_writers
    if (owner["action"] != "ACTIVE" or launch_id in launches
            or not (archived_owner or runtime.is_recovered_writer(launch_id))
            or pending["launch_id"] != owner["launch_id"] or not _same_intent(pending, owner)):
        raise PermissionError("resident switch probes require an exact retired active writer")
    if claims:
        selected = {(operation, row["device_id"], row["address_id"])
                    for operation in ("QUICK_PING", "HEARTBEAT") for row in owner["plan"][operation.lower()]}
        with closing(site._open("tasks")) as db:
            db.execute("BEGIN")
            _verify_collection_schema(db, "tasks")
            if any(row in selected for row in db.execute(
                """SELECT operation,device_id,address_id FROM collection_admissions
                   WHERE operation IN ('QUICK_PING','HEARTBEAT') AND source_id=? AND generation_id=? AND admitted_at_ns>=?""",
                (owner["source_id"], owner["generation_id"], min(claim["created_at_ns"] for claim in claims)),
            )):
                raise PermissionError("unactivated resident switch probe claim overlaps a probe admission")
    admitted_from_ns = pending["created_at_ns"]
    if owner["plan"]["quick_ping"]:
        require_quick_ping = (_require_retired_resident_quick_ping_evidence if archived_owner
                              else require_retired_resident_quick_ping_terminal)
        require_quick_ping(runtime, site, root, control, owner, admitted_from_ns=admitted_from_ns)
    if owner["plan"]["heartbeat"]:
        require_retired_resident_heartbeat_terminal(runtime, site, root, control, owner, admitted_from_ns=admitted_from_ns)
    for claim in claims:
        seal_retired_resident_switch_cycle(runtime, site, root, data_held, claim)
    seal_retired_resident_switch_cycle(runtime, site, root, data_held, owner, pin_original_raw=archived_owner)


def _require_resident_switch_recovery(runtime, site, root, data_held, control, held, records, *, archived_writers=frozenset()):
    from netconsole.backend.v2_product_runtime_resident_switch import (
        require_resident_switch_claim_empty, require_resident_switch_completed,
    )
    from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_closed

    latest = records[-1]
    if (not latest["plan"].get(SWITCH_PLAN_FIELD)
            or not _recoverable_prior(latest["action"], latest["plan"], latest.get(_MR_CYCLE),
                                      switch_syslog_run_id=latest.get(_SWITCH_SYSLOG_RUN_ID))):
        raise PermissionError("resident switch recovery requires a recoverable retired owner")
    if _is_switch_probe_plan_without_syslog(latest["plan"]):
        _require_retired_switch_probe_plan(runtime, site, root, data_held, control, records, len(records) - 1,
                                          archived_writers=archived_writers)
        return
    # Every interrupted launch needs its own close and a zero-dispatch switch
    # cycle. An already listening Syslog run must also prove its archive.
    launches = {runtime.launch_id}
    for index in range(len(records) - 1, -1, -1):
        owner = records[index]
        launch_id = owner["launch_id"]
        if launch_id in launches:
            raise PermissionError("resident switch recovery requires distinct retired launches")
        launches.add(launch_id)
        if _is_mixed_syslog_probe_plan(latest["plan"]):
            _require_mixed_switch_owner_drained(runtime, site, root, data_held, control, held, records, index)
            if owner["action"] != "RECOVERY_CLAIM":
                return
            continue
        _require_retired_close(runtime, control, held, launch_id)
        if owner["action"] == "ACTIVE":
            break
        require_resident_switch_claim_empty(site, owner, claim_sha256=sha256(_canonical(owner)).hexdigest())
        if owner["plan"]["mr_mesh_link"]:
            _require_resident_mr_terminal(site, owner, retired=True, require_no_rounds=True)
        if owner["plan"]["syslog_enabled"]:
            run_id = _read_claim_syslog_run(runtime, control, held, owner)
            if run_id is None:
                raise PermissionError("resident Syslog recovery claim lacks an exact listener binding")
            require_resident_syslog_closed(runtime, site, root, data_held, control, held,
                                           {**owner, _SWITCH_SYSLOG_RUN_ID: run_id})
    completed_round = require_resident_switch_completed(
        runtime, site, owner, activation_sha256=sha256(_canonical(owner)).hexdigest(),
    )
    if owner["plan"]["mr_mesh_link"]:
        members = _require_resident_mr_terminal(site, owner, retired=True)
        _require_resident_mr_observations(site, root, members, completed_round)
    if owner["plan"]["syslog_enabled"]:
        require_resident_syslog_closed(runtime, site, root, data_held, control, held, owner)


def verify_resident_switch_recovery(runtime, prior: ResidentPlanIntent):
    """Check the prior cycle before reserving a successor. The claim checks it again."""
    with (_hold_archived_switch_quick_ping_writers(runtime, prior) as archived_writers,
          runtime.hold_site() as (site, root, data_held), site.transaction_guard(),
          _protected_profile(runtime._selection.location.directory) as control, ExitStack() as held):
        if (control.volume_id, control.file_id) != (runtime._selection.location.volume_id, runtime._selection.location.file_id):
            raise PermissionError("resident plan CONTROL identity changed")
        records = _read_history(runtime, control, held=held)
        if not records or sha256(_canonical(records[-1])).hexdigest() != prior.record_sha256:
            raise PermissionError("resident plan event changed before recovery")
        if is_combined_dedicated_plan(prior.plan):
            _require_combined_dedicated_owner_drained(runtime, site, root, data_held, control, held, records, len(records) - 1)
        else:
            _require_resident_switch_recovery(runtime, site, root, data_held, control, held, records,
                                              archived_writers=archived_writers)


def _require_combined_dedicated_owner_drained(runtime, site, root, data_held, control, held, records, index):
    """Prove the exact native owners of one mixed claim before replacing or revoking it."""
    from netconsole.backend.v2_product_runtime_resident_switch import (
        require_resident_switch_terminal, seal_retired_resident_switch_cycle,
    )
    from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_archive

    owner = records[index]
    active = owner["action"] == "ACTIVE"
    pending = records[index - 1] if active else owner
    plan = owner["plan"]
    retired = owner["launch_id"] != runtime.launch_id
    _require_resident_terminal(runtime, site, root, control, held, owner)
    if active and (plan["quick_ping"] or plan["heartbeat"]):
        _require_mixed_switch_probes_drained(site, owner, admitted_from_ns=pending["created_at_ns"])
    if plan["syslog_enabled"]:
        run_id = _owned_syslog_run(runtime, control, held, owner, pending)
        if run_id is not None:
            if _read_claim_syslog_run(runtime, control, held, pending) != run_id:
                raise PermissionError("resident mixed plan listener differs from its original binding")
            require_resident_syslog_archive(runtime, site, root, data_held, control, held,
                                           {**owner, _SWITCH_SYSLOG_RUN_ID: run_id}, admitted_from_ns=pending["created_at_ns"])
        elif active:
            raise PermissionError("active mixed resident plan lacks its exact listener")
    if plan.get(SWITCH_PLAN_FIELD):
        if retired:
            seal_retired_resident_switch_cycle(runtime, site, root, data_held, owner)
        require_resident_switch_terminal(runtime, site, root, data_held, owner)


def _require_resident_terminal(runtime, site, root, control, held, owner, *, pending=None):
    retired = owner["launch_id"] != runtime.launch_id
    plan = owner["plan"]
    mr_with_optional_heartbeat = bool(plan["mr_mesh_link"]) and not any(plan.get(field) for field in (
        "quick_ping", "syslog_enabled", AC_PLAN_FIELD, SWITCH_PLAN_FIELD,
        OPTICAL_PLAN_FIELD, AC_MESH_PLAN_FIELD,
    ))
    abrupt_mr_heartbeat = (retired and mr_with_optional_heartbeat and bool(plan["heartbeat"])
                           and runtime.is_recovered_writer(owner["launch_id"]))
    # Managed rotation verifies the exact interrupted writer and holds its
    # successor guard. The exact cycle and terminal Tasks still gate recovery.
    if abrupt_mr_heartbeat and owner["action"] == "RECOVERY_CLAIM":
        _settle_retired_mr_heartbeat_claim(site, control, owner)
        return
    abrupt_active = abrupt_mr_heartbeat and owner["action"] == "ACTIVE"
    if abrupt_active:
        if pending is None:
            raise PermissionError("retired MR and Heartbeat plan lacks its original pending event")
        recovered_writer = True
    elif plan.get(AC_MESH_PLAN_FIELD) or plan.get(MR_RADIO_PLAN_FIELD) or (mr_with_optional_heartbeat and not plan["heartbeat"]):
        recovered_writer = runtime.is_recovered_writer(owner["launch_id"])
    else:
        recovered_writer = (owner["launch_id"] == getattr(runtime, "recovered_writer_launch_id", None)
                            and any(plan.get(source) for source, _ in _DEDICATED_CYCLES))
    if retired and not recovered_writer:
        _require_retired_close(runtime, control, held, owner["launch_id"])
    if plan.get(OPTICAL_PLAN_FIELD):
        from netconsole.backend.v2_product_runtime_resident_optical import require_resident_optical_terminal

        require_resident_optical_terminal(runtime, site, root, owner, activation_sha256=sha256(_canonical(owner)).hexdigest())
    if plan.get(AC_MESH_PLAN_FIELD):
        from netconsole.repositories.v2_ac_mesh_runtime_origins import require_resident_ac_mesh_terminal

        evidence = require_resident_ac_mesh_terminal(
            site, origin_launch_id=owner["launch_id"], cycle_id=owner[_AC_MESH_CYCLE_ID],
            source_id=owner["source_id"], generation_id=owner["generation_id"],
            endpoints=tuple(tuple(row[key] for key in ("device_id", "address_id", "role", "address"))
                            for row in owner["plan"][AC_MESH_PLAN_FIELD]),
        )
        if retired and is_combined_dedicated_plan(plan):
            from netconsole.backend.v2_product_runtime_ac_mesh_recovery import require_resident_ac_mesh_round_raw

            for row in evidence:
                require_resident_ac_mesh_round_raw(runtime, site, root, row)
    if plan.get(AC_PLAN_FIELD):
        from netconsole.repositories.v2_ac_resource_resident_origins import require_resident_ac_terminal

        require_resident_ac_terminal(site, owner, activation_sha256=sha256(_canonical(owner)).hexdigest())
    if plan.get("mr_mesh_link"):
        _require_resident_mr_terminal(site, owner, retired=retired)
    if plan.get(MR_RADIO_PLAN_FIELD):
        from netconsole.backend.v2_product_runtime_resident_mr_radio import require_resident_mr_radio_terminal

        claim = owner if owner["action"] in _PENDING_ACTIONS else pending
        if claim is None:
            raise PermissionError("resident MR radio owner lacks its original plan claim")
        require_resident_mr_radio_terminal(runtime, site, root, owner, claim)
    if abrupt_active:
        from netconsole.backend.v2_product_runtime_heartbeat_recovery import require_retired_resident_heartbeat_terminal

        require_retired_resident_heartbeat_terminal(
            runtime, site, root, control, owner, admitted_from_ns=pending["created_at_ns"],
        )


def _settle_retired_mr_heartbeat_claim(site, control, owner):
    from netconsole.repositories.v2_online_mr_sessions import settle_retired_unstarted_resident_mr_cycle

    binding = owner.get(_MR_CYCLE)
    if binding is None:
        raise PermissionError("retired resident claim lacks its exact MR cycle")
    source = owner["source_id"], owner["generation_id"]
    claimed_at_ns = require_id(owner["created_at_ns"])
    prefix = f"heartbeat-runtime-site-{site.site_id}-launch-{owner['launch_id']}-window-"
    with scandir(control.canonical_root) as entries:
        if any(entry.name.startswith(prefix) for entry in entries):
            raise PermissionError("unactivated resident claim has a Heartbeat window proof")
    with closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        for target in owner["plan"]["heartbeat"]:
            if db.execute(
                """SELECT 1 FROM collection_admissions
                    WHERE operation='HEARTBEAT' AND source_id=? AND generation_id=?
                      AND device_id=? AND address_id=? AND admitted_at_ns>=? LIMIT 1""",
                (*source, target["device_id"], target["address_id"], claimed_at_ns),
            ).fetchone():
                raise PermissionError("unactivated resident claim has an admitted Heartbeat slot")
    settle_retired_unstarted_resident_mr_cycle(
        site, launch_id=owner["launch_id"], cycle_id=binding["cycle_id"], claimed_at_ns=claimed_at_ns,
        targets=tuple((row["device_id"], row["address_id"], row["role"], row["address"]) for row in binding["targets"]),
        period_seconds=owner["plan"]["period_seconds"],
    )


def _require_resident_mr_terminal(site, owner, *, retired, require_no_rounds=False):
    from netconsole.repositories.v2_online_mr_sessions import require_resident_mr_terminal

    binding = owner.get(_MR_CYCLE)
    if binding is None:
        raise PermissionError("prior resident MR collection lacks an exact native cycle binding")
    members = require_resident_mr_terminal(
        site, launch_id=owner["launch_id"], cycle_id=binding["cycle_id"],
        targets=tuple((row["device_id"], row["address_id"], row["role"], row["address"]) for row in binding["targets"]),
        period_seconds=owner["plan"]["period_seconds"], source_id=owner["source_id"],
        generation_id=owner["generation_id"], retired_owner_closed=retired,
        require_no_rounds=require_no_rounds,
    )
    if members is None and owner["action"] == "ACTIVE":
        raise PermissionError("active resident MR collection lacks its original Sessions")
    return members


def _require_resident_mr_observations(site, root, members, round_number):
    from netconsole.backend.v2_product_runtime_mr_history import _verified_command
    from netconsole.repositories.v2_online_mr_sessions import read_online_mr_session
    from netconsole.repositories.v2_persistent_collection_tasks import read_collection_history_task

    for member in members:
        # A Switch round can finish before the aggregate observes the MR round.
        # Require the matching ordinal of every original MR cycle member.
        current, rounds, _ = read_online_mr_session(
            site, member.online_session_id, after_round=round_number - 1, limit=1,
        )
        if current != member or not rounds or not rounds[0].confirmed or rounds[0].outcome != "OBSERVED":
            raise PermissionError("resident Switch and MR recovery requires observations from both owners")
        observed = rounds[0]
        item = read_collection_history_task(site, observed.task_id)
        if (item is None or item.raw_receipt_sha256 is None
                or (item.session_id, item.operation, item.outcome, item.raw_receipt_sha256)
                != (observed.session_id, "MR_MESH_LINK", "OBSERVED", observed.raw_receipt_sha256)):
            raise PermissionError("resident MR observation lacks its original Raw binding")
        try:
            verified = _verified_command(site, root, item)
        except LookupError as exc:
            raise PermissionError("resident MR observation lost its original Raw binding") from exc
        if verified["observed_address"] != member.address:
            raise PermissionError("resident MR Raw differs from its original endpoint")


def append_resident_plan_event(runtime, action: str, *, plan: dict, syslog_revision: str | None, source_id: int,
                               generation_id: int, prior: ResidentPlanIntent | None = None,
                               mr_targets: list[dict] | None = None, switch_cycle_id: str | None = None,
                               switch_syslog_run_id: int | None = None, plan_generation: int | None = None,
                               stop_reason: str | None = None) -> ResidentPlanIntent:
    if action not in _ACTIONS:
        raise ValueError("unsupported resident plan event")
    if stop_reason is not None and (stop_reason != "PAUSE" or action != "STOP_REQUESTED"):
        raise ValueError("pause reason requires a stop request")
    if plan_generation is not None:
        require_id(plan_generation)
    if action == "RECOVERY_CLAIM" and prior is None:
        raise ValueError("resident plan recovery claim requires the exact prior event")
    plan = validate_unattended_plan(plan)
    if (plan["site_id"] != runtime.enrollment.site_id or not _is_resident_plan(plan)
            or (plan["syslog_enabled"] and (type(syslog_revision) is not str or _HEX64.fullmatch(syslog_revision) is None))
            or (not plan["syslog_enabled"] and syslog_revision is not None)):
        raise ValueError("resident plan must be an exact continued local-site selection")
    source_id, generation_id = require_id(source_id), require_id(generation_id)
    digest = plan_digest(plan)
    starting = action in _PENDING_ACTIONS
    if (mr_targets is not None) != (starting and bool(plan["mr_mesh_link"])):
        raise ValueError("resident MR admission requires frozen native endpoints")
    has_switches = bool(plan.get(SWITCH_PLAN_FIELD))
    has_optical = bool(plan.get(OPTICAL_PLAN_FIELD))
    has_mr_radio = bool(plan.get(MR_RADIO_PLAN_FIELD))
    dedicated = any(plan.get(field) for field, _ in _DEDICATED_CYCLES)
    mixed_dedicated = is_combined_dedicated_plan(plan)
    mixed_syslog_probes = _is_mixed_syslog_probe_plan(plan) and not (has_switches or dedicated)
    if switch_syslog_run_id is not None:
        if action != "ACTIVE" or not _uses_bound_syslog_listener(plan):
            raise ValueError("resident Syslog run requires an active bound Syslog plan")
        require_id(switch_syslog_run_id)
    if ((switch_cycle_id is not None) != (has_switches and starting)
            or switch_cycle_id is not None and (type(switch_cycle_id) is not str or _HEX32.fullmatch(switch_cycle_id) is None)):
        raise ValueError("resident plan requires an exact native switch cycle binding")
    if (has_switches or dedicated) and action != "START_PENDING" and prior is None:
        raise PermissionError("resident transition requires the exact prior event")
    archive_prior = prior if (
        action == "REVOKED" and prior is not None and _is_switch_syslog_retirement_plan(plan)
        and (plan, syslog_revision, source_id, generation_id)
        == (prior.plan, prior.syslog_revision, prior.source_id, prior.generation_id)
    ) else None
    with (_hold_archived_switch_quick_ping_writers(runtime, prior if action == "RECOVERY_CLAIM" else None) as archived_writers,
          runtime.hold_site() as (site, root, data_held),
          _protected_profile(runtime._selection.location.directory) as control,
          _hold_revoked_switch_syslog_archive(runtime, site, root, control, archive_prior) as archive,
          site.transaction_guard(), runtime.hold_local_source(site) as source, ExitStack() as held):
        if (control.volume_id, control.file_id) != (runtime._selection.location.volume_id, runtime._selection.location.file_id):
            raise PermissionError("resident plan CONTROL identity changed")
        if (source.source_id, source.generation_id) != (source_id, generation_id):
            raise PermissionError("resident plan local source generation changed")
        records = _read_history(runtime, control, held=held)
        latest = records[-1] if records else None
        if prior is not None and (latest is None or sha256(_canonical(latest)).hexdigest() != prior.record_sha256):
            raise PermissionError("resident plan event changed before transition")
        if action != "START_PENDING" and latest is not None:
            previous_generation = latest.get(_PLAN_GENERATION, 1)
            if plan_generation is not None and plan_generation != previous_generation:
                raise PermissionError("resident plan configuration generation changed")
            plan_generation = previous_generation
            if action == "REVOKED":
                stop_reason = latest.get(_STOP_REASON)
        binding = latest.get(_MR_CYCLE) if latest is not None and not starting else None
        if has_switches and not starting:
            switch_cycle_id = latest.get(_SWITCH_CYCLE_ID) if latest is not None else None
        if mr_targets is not None:
            binding = {"cycle_id": token_hex(16), "targets": mr_targets}
            _validate_mr_cycle(binding, plan)
        if action == "RECOVERY_CLAIM" and latest is not None:
            if mixed_dedicated:
                _require_combined_dedicated_owner_drained(runtime, site, root, data_held, control, held, records, len(records) - 1)
            elif has_switches:
                _require_resident_switch_recovery(runtime, site, root, data_held, control, held, records,
                                                  archived_writers=archived_writers)
            elif latest["action"] in _PENDING_ACTIONS and _uses_bound_syslog_listener(plan):
                _require_pending_syslog_recovery(runtime, site, root, data_held, control, held, records)
            elif _uses_bound_syslog_listener(plan):
                from netconsole.backend.v2_product_runtime_syslog_history import (
                    has_resident_syslog_interruption_hint, require_resident_syslog_archive,
                )

                pending = records[-2] if len(records) > 1 else None
                run_id = _owned_syslog_run(runtime, control, held, latest, pending)
                retired_writer = latest["launch_id"] == getattr(runtime, "recovered_writer_launch_id", None)
                if retired_writer and run_id is None:
                    raise PermissionError("retired resident plan lacks its original Syslog listener")
                if run_id is not None and (retired_writer or has_resident_syslog_interruption_hint(
                    control, site.site_id, latest["launch_id"], run_id,
                )):
                    require_resident_syslog_archive(runtime, site, root, data_held, control, held,
                                                    {**latest, _SWITCH_SYSLOG_RUN_ID: run_id},
                                                    admitted_from_ns=(pending or latest)["created_at_ns"])
            elif latest["plan"].get(AC_PLAN_FIELD) or latest["plan"].get("mr_mesh_link") or dedicated:
                pending = records[-2] if latest["action"] == "ACTIVE" else None
                _require_resident_terminal(runtime, site, root, control, held, latest, pending=pending)
            elif _is_probe_only_periodic_plan(latest["plan"]):
                _require_periodic_probe_recovery(runtime, site, root, control, held, records)
            if mixed_syslog_probes:
                _require_retired_mixed_syslog_probes(runtime, site, root, data_held, control, held, records, len(records) - 1)
        if action == "ACTIVE" and plan["mr_mesh_link"]:
            from netconsole.repositories.v2_online_mr_sessions import read_online_mr_resident_cycle

            if binding is None:
                raise PermissionError("resident MR activation lacks an exact native cycle binding")
            members = read_online_mr_resident_cycle(
                site, launch_id=runtime.launch_id, cycle_id=binding["cycle_id"],
                target_ids=tuple((row["device_id"], row["address_id"]) for row in binding["targets"]),
                period_seconds=plan["period_seconds"],
            )
            if members is None or any(
                (member.role, member.address, member.state) != (target["role"], target["address"], "RUNNING")
                for member, target in zip(members, binding["targets"], strict=True)
            ):
                raise PermissionError("resident MR activation lacks matching native Sessions")
        if (action == "ACTIVE" and latest is not None and latest["action"] in _PENDING_ACTIONS
                and (mixed_dedicated and plan["syslog_enabled"] or is_unattended_switch_syslog_plan(plan))):
            run_id = _read_claim_syslog_run(runtime, control, held, latest)
            if run_id != switch_syslog_run_id or (run_id is None and (mixed_dedicated or latest["action"] == "RECOVERY_CLAIM")):
                raise PermissionError("resident activation differs from the pending plan listener")
        if (action == "ACTIVE" and latest is not None and latest["action"] in _PENDING_ACTIONS
                and _is_mixed_syslog_probe_plan(plan)
                and _read_claim_syslog_run(runtime, control, held, latest) != switch_syslog_run_id):
            raise PermissionError("resident probe plan activation differs from the pending listener")
        if (action == "ACTIVE" and latest is not None and is_resident_syslog_only_plan(plan)
                and _read_claim_syslog_run(runtime, control, held, latest) is None):
            raise PermissionError("resident Syslog activation lacks an exact listener binding")
        retired_switch_syslog = None
        if action == "REVOKED" and latest is not None and latest["action"] == "STOP_REQUESTED":
            # The predecessor owns collection even if another launch requested stop.
            owner = records[-2]
            if mixed_dedicated:
                _require_combined_dedicated_owner_drained(runtime, site, root, data_held, control, held, records, len(records) - 2)
            elif has_switches and _is_mixed_syslog_probe_plan(plan) and owner["launch_id"] != runtime.launch_id:
                _require_mixed_switch_owner_drained(runtime, site, root, data_held, control, held, records, len(records) - 2)
            elif (has_switches and _is_switch_probe_plan_without_syslog(plan) and owner["action"] in {"ACTIVE", "RECOVERY_CLAIM"}
                  and runtime.is_recovered_writer(owner["launch_id"])):
                _require_retired_switch_probe_plan(runtime, site, root, data_held, control, records, len(records) - 2)
            elif retired := _retired_switch_syslog_stop(runtime, control, records, plan):
                retired_switch_syslog = retired
            elif has_switches and _settle_retired_switch_syslog_bind_failure(runtime, site, root, data_held, control, held, owner):
                pass
            elif owner["plan"].get(AC_PLAN_FIELD) or owner["plan"].get("mr_mesh_link") or has_switches or dedicated:
                pending = records[-3] if owner["action"] == "ACTIVE" else None
                _require_resident_terminal(runtime, site, root, control, held, owner, pending=pending)
                if has_switches:
                    from netconsole.backend.v2_product_runtime_resident_switch import require_resident_switch_terminal

                    if owner["launch_id"] == runtime.launch_id and latest["launch_id"] != runtime.launch_id:
                        raise PermissionError("resident switch stop differs from its active launch")
                    require_resident_switch_terminal(runtime, site, root, data_held, owner)
                    run_id = owner.get(_SWITCH_SYSLOG_RUN_ID)
                    if owner["action"] in _PENDING_ACTIONS and _uses_bound_syslog_listener(owner["plan"]):
                        run_id = _read_claim_syslog_run(runtime, control, held, owner)
                    if run_id is not None:
                        from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_closed

                        require_resident_syslog_closed(runtime, site, root, data_held, control, held,
                                                       {**owner, _SWITCH_SYSLOG_RUN_ID: run_id})
            elif owner["plan"]["syslog_enabled"]:
                from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_archive

                pending = records[-3] if len(records) > 2 else None
                run_id = _owned_syslog_run(runtime, control, held, owner, pending)
                admitted_from_ns = (pending if owner["action"] == "ACTIVE" and pending is not None else owner)["created_at_ns"]
                if owner["launch_id"] != runtime.launch_id:
                    if prior is None:
                        raise PermissionError("prior resident Syslog stop requires the exact stop request")
                    interrupted = run_id is not None and require_resident_syslog_archive(
                        runtime, site, root, data_held, control, held, {**owner, _SWITCH_SYSLOG_RUN_ID: run_id},
                        admitted_from_ns=admitted_from_ns,
                    )
                    if not interrupted:
                        _require_retired_close(runtime, control, held, owner["launch_id"])
                elif latest["launch_id"] != runtime.launch_id:
                    raise PermissionError("resident Syslog stop differs from its active launch")
                elif run_id is not None:
                    require_resident_syslog_archive(runtime, site, root, data_held, control, held,
                                                    {**owner, _SWITCH_SYSLOG_RUN_ID: run_id},
                                                    admitted_from_ns=admitted_from_ns)
                if mixed_syslog_probes and (owner["launch_id"] != runtime.launch_id or owner["action"] == "RECOVERY_CLAIM"):
                    _require_retired_mixed_syslog_probes(runtime, site, root, data_held, control, held, records, len(records) - 2)
            else:
                owner_launch = owner["launch_id"]
                if _is_periodic_probe_plan(latest["plan"]) and owner_launch != runtime.launch_id:
                    if prior is None:
                        raise PermissionError("prior resident probe stop requires the exact stop request")
                    if _is_probe_only_periodic_plan(owner["plan"]) and runtime.is_recovered_writer(owner_launch):
                        _require_retired_periodic_probes(runtime, site, root, control, records, len(records) - 2)
                    else:
                        _require_retired_close(runtime, control, held, owner_launch)
                elif latest["launch_id"] != runtime.launch_id:
                    raise PermissionError("resident stop differs from its active launch")
        metadata = _site_metadata(runtime)
        event = {**metadata, "source_id": source_id, "generation_id": generation_id, "plan": plan,
                 "plan_digest": digest, "syslog_revision": syslog_revision,
                 "sequence": len(records) + 1, "previous_sha256": sha256(_canonical(latest)).hexdigest() if latest else "0" * 64,
                 "action": action, "launch_id": runtime.launch_id, "created_at_ns": time_ns()}
        if plan_generation is not None and plan_generation != 1:
            event[_PLAN_GENERATION] = plan_generation
        if stop_reason is not None:
            event[_STOP_REASON] = stop_reason
        if binding is not None:
            event[_MR_CYCLE] = binding
        if switch_cycle_id is not None:
            event[_SWITCH_CYCLE_ID] = switch_cycle_id
        for source_key, cycle_key in _DEDICATED_CYCLES:
            if plan.get(source_key):
                event[cycle_key] = token_hex(16) if starting else latest[cycle_key]
        if switch_syslog_run_id is not None:
            from netconsole.backend.v2_product_runtime_syslog_history import require_resident_syslog_allocation

            event[_SWITCH_SYSLOG_RUN_ID] = switch_syslog_run_id
            require_resident_syslog_allocation(runtime, site, control, held, event)
        _verify_transitions([*records, event])
        if retired_switch_syslog is not None:
            if archive is None or archive[0] != retired_switch_syslog:
                raise PermissionError("retired Switch and Syslog owner changed before revocation")
            _require_retired_switch_syslog_drained(runtime, site, root, data_held, control, held,
                                                  *retired_switch_syslog, verified_close=archive[1])
        if has_switches and (starting or action == "ACTIVE"):
            from netconsole.backend.v2_product_runtime_resident_switch import require_resident_switch_unstarted

            require_resident_switch_unstarted(site, event)
        raw = _canonical(event)
        if len(raw) > _LIMIT:
            raise ValueError("resident plan event exceeds storage bound")
        if dedicated and (action == "ACTIVE" or has_mr_radio and starting):
            from netconsole.repositories.v2_persistent_unattended_plan import read_unattended_plan

            if read_unattended_plan(site) != plan:
                raise PermissionError("resident plan changed before activation")
        if has_mr_radio and starting:
            from netconsole.repositories.v2_mr_runtime_dispatch_origins import bind_resident_mr_radio_cycle
            from netconsole.repositories.v2_product_runtime_targets import preview_runtime_target

            target, = plan[MR_RADIO_PLAN_FIELD]
            endpoint = preview_runtime_target(site, target["device_id"], target["address_id"])
            if (endpoint.kind, endpoint.role, endpoint.address) != ("mr", target["role"], target["address"]):
                raise PermissionError("resident MR radio endpoint changed before its claim")
            # Every published claim must have a positive zero-round receipt.
            # A failed publication cannot expose a cycle to the scheduler.
            bind_resident_mr_radio_cycle(
                site, launch_id=runtime.launch_id, cycle_id=event[MR_RADIO_CYCLE_FIELD],
                source_id=source_id, generation_id=generation_id, period_seconds=plan["period_seconds"],
                plan_sha256=sha256(raw).hexdigest(), **target,
            )
        if has_mr_radio and action == "ACTIVE":
            from netconsole.backend.v2_product_runtime_resident_mr_radio import require_resident_mr_radio_terminal

            require_resident_mr_radio_terminal(runtime, site, root, latest, latest)
        if has_optical and action == "ACTIVE":
            from netconsole.repositories.v2_parent_child_journal import ResidentOpticalRound, open_resident_optical_cycle

            open_resident_optical_cycle(site, ResidentOpticalRound(
                event[_OPTICAL_CYCLE_ID], 1, runtime.launch_id, sha256(raw).hexdigest(), source_id, generation_id,
            ))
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
                              runtime.launch_id, sha256(raw).hexdigest(), binding, switch_cycle_id, switch_syslog_run_id,
                              previous_sha256=event["previous_sha256"], optical_cycle_id=event.get(_OPTICAL_CYCLE_ID),
                              ac_mesh_cycle_id=event.get(_AC_MESH_CYCLE_ID),
                              plan_generation=event.get(_PLAN_GENERATION, 1), stop_reason=event.get(_STOP_REASON),
                              mr_radio_cycle_id=event.get(MR_RADIO_CYCLE_FIELD))
