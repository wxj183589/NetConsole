"""Ordinary enrolled Syslog replay using automatically retained native stop proofs."""
from contextlib import ExitStack, closing
from hashlib import sha256
from heapq import nlargest
import json
import os
import re
import sqlite3
from time import sleep, time_ns
from secrets import token_hex

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _rename_no_replace
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_history import (
    TrustedPersistentSyslogHistory, _verify_closed_marker, read_held_closed_syslog_rows, read_held_closed_syslog_raw,
)
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import TrustedPersistentSyslogRawRun, _INITIAL_CHAIN
from netconsole.application.rail_transit.v2_persistent_syslog_segment import (
    _canonical, _pin_run_directory, _pin_segment_directory, _read_held_segment_evidence,
)
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.backend.v2_product_primary_anchor import verify_site_static_ancestor
from netconsole.backend.v2_product_runtime_heartbeat import _write_proof
from netconsole.backend.v2_product_syslog_evidence import ProtectedSyslogSegmentEvidence, _runtime_syslog_proof_prefix
from netconsole.core.v2_integer_identity import decode_id, encode_id, require_id
from netconsole.repositories.v2_integer_foundation import _verify_collection_schema
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, finish_collection_task, read_completed_syslog_raw_binding,
    has_unfinished_syslog_admission,
    read_native_syslog_raw_only_runs, read_syslog_finalization_binding, read_collection_history_task, read_collection_task,
    read_native_syslog_abandoned_prefix,
)
from netconsole.repositories.v2_persistent_syslog_facts import (
    read_stopped_copy_syslog_facts, require_unused_native_syslog_scope,
)
from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogRawAdmission
from netconsole.services.local_network_services.syslog_facts_parser import matches_verified_syslog_fact
from netconsole.storage.v2_catalog_operator_receipt import _hex, _protected_profile


def _read_runtime_allocation(runtime, control, held, site, run_id):
    location, pins = runtime._selection.location, runtime.pins
    path = location.directory / f"syslog-runtime-site-{site.site_id}-run-{run_id}-allocated.proof"
    handle, file_id = _pin_raw_object(control, path, held)
    body = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
    value = json.loads(body)
    if type(value) is not dict or type(value.get("schema")) is not int or value["schema"] not in {1, 2}:
        raise PermissionError("Syslog original runtime allocation schema differs")
    keys = {"kind","schema","site_id","launch_id","run_id","source_id","generation_id","revision"}
    if value["schema"] == 2:
        generation_keys = {"ready_marker_sha256", "static_snapshot_sha256"}
        if not all(_hex(value.get(key), 64) for key in generation_keys):
            raise PermissionError("Syslog original runtime allocation generation differs")
        keys |= generation_keys
    if (set(value) != keys
            or json.dumps(value, sort_keys=True, separators=(",", ":")).encode() != body
            or value["kind"] != "netconsole-v2-runtime-syslog-allocation"
            or (value["site_id"], value["run_id"]) != (str(site.site_id), str(run_id))
            or not isinstance(value["launch_id"], str) or not re.fullmatch("[a-f0-9]{32}", value["launch_id"])
            or not isinstance(value["revision"], str) or not re.fullmatch("[a-f0-9]{64}", value["revision"])
            or any(type(value[key]) is not str or not re.fullmatch("[1-9][0-9]{0,18}", value[key])
                   for key in ("source_id", "generation_id"))
            or file_id in {location.file_id, pins.static_file_id, pins.history_file_id, pins.tasks_file_id,
                           pins.dynamic_file_id, pins.raw_layer_id, pins.reservation.guard_file_id,
                           pins.reservation.enrollment.approved_root_file_id}):
        raise PermissionError("Syslog original runtime allocation evidence differs")
    for key in ("source_id", "generation_id"):
        require_id(int(value[key]))
    return value


def has_runtime_syslog_close_hint(runtime, control, site, run_id):
    """Probe one exact CONTROL path for paging only, with no retained run index."""
    try:
        with ExitStack() as held:
            value = _read_runtime_allocation(runtime, control, held, site, run_id)
    except (OSError, ValueError, RuntimeError, TypeError):
        # Leave uncertain allocations eligible for independent recovery checks.
        return False
    prefix = _runtime_syslog_proof_prefix(site.site_id, run_id, value["launch_id"])
    return os.path.lexists(control.canonical_root / f"{prefix}-closed.proof")


def _runtime_allocation_evidence(runtime, control, held, site, run_id, session_id, stream_id):
    # Ordinary runtime allocation uses equal separately scoped integers. Never
    # infer a legacy/independently staged run's grant from a matching filename.
    if (session_id, stream_id) != (run_id, run_id):
        raise PermissionError("Syslog row lacks an ordinary runtime allocation")
    location, pins = runtime._selection.location, runtime.pins
    value = _read_runtime_allocation(runtime, control, held, site, run_id)
    raw = TrustedPersistentSyslogRawRun(
        pins.reservation, IntegerSyslogRawAdmission(site.site_id, run_id, session_id, stream_id),
        value["revision"], pins.raw_layer_id,
    )
    evidence = ProtectedSyslogSegmentEvidence(raw, location, value["launch_id"], runtime_namespace=True)
    evidence.verify_binding(raw, value["launch_id"])
    return evidence, value


def _read_runtime_close(runtime, evidence, allocation):
    pins = runtime.pins
    receipt = runtime.static_receipt

    def verify_generation(ready):
        if allocation.get("ready_marker_sha256", ready) != ready:
            raise PermissionError("Syslog close generation differs from the original allocation")
        snapshot = allocation.get("static_snapshot_sha256")
        if ready == receipt.ready_marker_sha256:
            if snapshot is not None and snapshot != receipt.static_snapshot_sha256:
                raise PermissionError("Syslog allocation snapshot differs from the current receipt")
        else:
            # A missing successor is invalid close evidence. Recovery may
            # treat only a missing close proof itself as an unclosed run.
            try:
                verify_site_static_ancestor(runtime._selection, receipt, ready, snapshot)
            except FileNotFoundError as exc:
                raise PermissionError("Syslog historical Static successor proof is missing") from exc

    return evidence.read_close(static_file_id=pins.static_file_id, history_file_id=pins.history_file_id,
                               verify_generation=verify_generation)


def _runtime_run_evidence(runtime, control, held, site, run_id, session_id, stream_id, *, include_source=False):
    evidence, allocation = _runtime_allocation_evidence(runtime, control, held, site, run_id, session_id, stream_id)
    closed = _read_runtime_close(runtime, evidence, allocation)
    source = (allocation["source_id"], allocation["generation_id"])
    return (evidence, closed, source) if include_source else (evidence, closed)


def _require_resident_syslog_owner(allocation, owner):
    if (allocation["schema"] != 2 or (allocation["launch_id"], allocation["revision"],
            allocation["source_id"], allocation["generation_id"]) != (
                owner["launch_id"], owner["syslog_revision"], str(owner["source_id"]), str(owner["generation_id"]),
            )):
        raise PermissionError("Syslog allocation differs from the resident plan owner")


def require_resident_syslog_allocation(runtime, site, control, held, owner):
    allocation = _read_runtime_allocation(runtime, control, held, site, owner["switch_syslog_run_id"])
    _require_resident_syslog_owner(allocation, owner)
    receipt = runtime.static_receipt
    if (allocation["ready_marker_sha256"], allocation["static_snapshot_sha256"]) != (
            receipt.ready_marker_sha256, receipt.static_snapshot_sha256):
        raise PermissionError("resident Syslog allocation differs from the current Static receipt")


def _bind_unavailable_proof(runtime, control, allocation, raw_id, ended_at_ns):
    pins = runtime.pins
    return {
        "kind": "netconsole-v2-syslog-bind-unavailable", "schema": 1,
        "allocation_sha256": sha256(_canonical(allocation)).hexdigest(),
        "ended_at_ns": require_id(ended_at_ns), "run_directory_id": raw_id,
        "control_file_id": control.file_id, "tasks_file_id": pins.tasks_file_id,
        "history_file_id": pins.history_file_id, "raw_layer_id": pins.raw_layer_id,
    }


def _bind_unavailable_forbidden(runtime, control, root):
    pins = runtime.pins
    return {control.file_id, root.file_id, pins.static_file_id, pins.dynamic_file_id,
            pins.tasks_file_id, pins.history_file_id, pins.raw_layer_id, pins.reservation.guard_file_id,
            runtime._local_profile_id}


def _require_empty_syslog_bind_run(site, root, held, scope, raw_layer_id, raw_id, forbidden):
    if raw_id in forbidden:
        raise PermissionError("Syslog bind failure Raw aliases an approved object")
    path = _pin_run_directory(site, root, held, scope, raw_layer_id, raw_id, forbidden=forbidden)
    with os.scandir(path) as entries:
        if next(entries, None) is not None:
            raise PermissionError("Syslog bind failure has Raw artifacts")
    require_unused_native_syslog_scope(site, scope.run_id, scope.session_id, scope.raw_stream_id)


def retain_syslog_bind_unavailable(runtime, scope):
    """Persist the exact native pre-admission bind failure after all handles release."""
    ended_at_ns = time_ns()
    with (runtime.hold_site() as (site, root, data_held), site.transaction_guard(),
          hold_profile(runtime) as (control, _, source, _), ExitStack() as held):
        allocation = _read_runtime_allocation(runtime, control, held, site, scope.run_id)
        _require_resident_syslog_owner(allocation, {
            "launch_id": runtime.launch_id, "syslog_revision": allocation["revision"],
            "source_id": source.source_id, "generation_id": source.generation_id,
        })
        path = site.directory / "raw" / "syslog" / f"run-{scope.run_id}-session-{scope.session_id}-stream-{scope.raw_stream_id}"
        _, raw_id = _pin_raw_object(root, path, data_held, directory=True)
        forbidden = _bind_unavailable_forbidden(runtime, control, root)
        _require_empty_syslog_bind_run(site, root, data_held, scope, runtime.pins.raw_layer_id, raw_id, forbidden)
        prefix = _runtime_syslog_proof_prefix(site.site_id, scope.run_id, runtime.launch_id)
        final = control.canonical_root / f"{prefix}-bind-unavailable.proof"
        stage = final.with_suffix(f".stage-{token_hex(12)}")
        _write_proof(control, stage, _bind_unavailable_proof(runtime, control, allocation, raw_id, ended_at_ns),
                     forbidden | {raw_id})
        _rename_no_replace(stage, final)


def has_resident_syslog_bind_unavailable(runtime, site, root, data_held, control, held, owner, run_id):
    """Verify positive bind-failure evidence and its unchanged, unadmitted scope."""
    prefix = _runtime_syslog_proof_prefix(site.site_id, run_id, owner["launch_id"])
    try:
        handle, file_id = _pin_raw_object(control, control.canonical_root / f"{prefix}-bind-unavailable.proof", held)
    except FileNotFoundError:
        return False
    body = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
    proof = json.loads(body)
    allocation = _read_runtime_allocation(runtime, control, held, site, run_id)
    _require_resident_syslog_owner(allocation, owner)
    forbidden = _bind_unavailable_forbidden(runtime, control, root)
    if type(proof) is not dict or not _hex(raw_id := proof.get("run_directory_id"), 32):
        raise PermissionError("Syslog bind failure Raw identity differs")
    ended_at_ns = require_id(proof.get("ended_at_ns"))
    if (file_id in forbidden | {raw_id} or ended_at_ns < owner["created_at_ns"]
            or _canonical(_bind_unavailable_proof(runtime, control, allocation, raw_id, ended_at_ns)) != body):
        raise PermissionError("Syslog bind failure proof differs from its original owner")
    if not runtime.is_recovered_writer(owner["launch_id"]):
        from netconsole.backend.v2_product_launch_rotation import require_retired_launch_closed

        try:
            _interrupted_run_proof(runtime, control, allocation, held)
        except FileNotFoundError:
            require_retired_launch_closed(
                runtime._selection, runtime._receipt, control, held, launch_id=owner["launch_id"],
                static_file_id=runtime.pins.static_file_id,
            )
    if os.path.lexists(control.canonical_root / f"{prefix}-closed.proof"):
        raise PermissionError("Syslog bind failure conflicts with a closed witness")
    scope = IntegerSyslogRawAdmission(site.site_id, run_id, run_id, run_id)
    _require_empty_syslog_bind_run(site, root, data_held, scope, runtime.pins.raw_layer_id, raw_id, forbidden)
    locator = f"syslog/run-{run_id}-session-{run_id}-stream-{run_id}/"
    with closing(site._open("tasks")) as tasks, closing(site._open("history")) as history:
        _verify_collection_schema(tasks, "tasks")
        _verify_collection_schema(history, "history")
        upper = locator[:-1] + "0"
        if tasks.execute(
            """SELECT 1 FROM collection_admissions WHERE operation='SYSLOG'
               AND (admitted_at_ns BETWEEN ? AND ? OR raw_locator>=? AND raw_locator<?) LIMIT 1""",
            (owner["created_at_ns"], ended_at_ns, locator, upper),
        ).fetchone() or history.execute(
            "SELECT 1 FROM collection_history_index WHERE operation='SYSLOG' AND raw_locator>=? AND raw_locator<? LIMIT 1",
            (locator, upper),
        ).fetchone():
            raise PermissionError("Syslog bind failure has a Task or History admission")
    return True


def require_resident_syslog_closed(runtime, site, root, data_held, control, held, owner, *, verify_archive=False):
    """Pin the exact run close and optionally verify its complete terminal archive.

    The full scan guards each segment's SQLite reads separately so the caller
    can keep the native pins without holding the site transaction gate.
    """
    run_id = owner["switch_syslog_run_id"]
    evidence, allocation = _runtime_allocation_evidence(runtime, control, held, site, run_id, run_id, run_id)
    _require_resident_syslog_owner(allocation, owner)
    if verify_archive:
        prefix = _runtime_syslog_proof_prefix(site.site_id, run_id, owner["launch_id"])
        _pin_raw_object(control, control.canonical_root / f"{prefix}-closed.proof", held)
    closed = _read_runtime_close(runtime, evidence, allocation)
    pins = runtime.pins
    scope = IntegerSyslogRawAdmission(site.site_id, run_id, run_id, run_id)
    run = _pin_run_directory(site, root, data_held, scope, pins.raw_layer_id, closed.run_directory_id,
                             forbidden={pins.reservation.guard_file_id, closed.marker_file_id})
    _verify_closed_marker(root, run, data_held, scope, owner["syslog_revision"], closed)
    if verify_archive:
        chain, count = _INITIAL_CHAIN, 0
        for segment_id in range(1, closed.segments + 1):
            retained, admission = evidence.read_with_admission(segment_id)
            chain, count = _extend_syslog_close_chain(chain, count, retained.slot, retained.seal)
            _read_bound_enrolled_syslog_segment(runtime, site, root, closed, retained, admission)
        if (chain, count) != (closed.chain_sha256, closed.records):
            raise PermissionError("resident Syslog original close chain differs")
    return closed


def has_resident_syslog_interruption_hint(control, site_id, launch_id, run_id):
    prefix = _runtime_syslog_proof_prefix(site_id, run_id, launch_id)
    return os.path.lexists(control.canonical_root / f"{prefix}-interrupted.proof")


def require_resident_syslog_archive(runtime, site, root, data_held, control, held, owner, *, admitted_from_ns):
    """Return whether the exact resident listener needed interrupted archive recovery."""
    try:
        require_resident_syslog_closed(runtime, site, root, data_held, control, held, owner)
        return False
    except FileNotFoundError:
        pass
    run_id = owner["switch_syslog_run_id"]
    evidence, allocation = _runtime_allocation_evidence(runtime, control, held, site, run_id, run_id, run_id)
    _require_resident_syslog_owner(allocation, owner)
    _interrupted_run_proof(runtime, control, allocation, held)
    if has_unfinished_syslog_admission(site, admitted_from_ns=admitted_from_ns):
        raise PermissionError("Syslog interrupted archive has an unfinished admission in its ownership interval")
    prefix = read_native_syslog_abandoned_prefix(site, run_id)
    raw_path = site.directory / "raw" / "syslog" / f"run-{run_id}-session-{run_id}-stream-{run_id}"
    try:
        _, directory_id = _pin_raw_object(root, raw_path, data_held, directory=True)
    except FileNotFoundError:
        if prefix:
            raise PermissionError("Syslog interrupted archive lost its terminal Raw") from None
        return True
    run = _pin_run_directory(site, root, data_held, IntegerSyslogRawAdmission(site.site_id, run_id, run_id, run_id),
                             runtime.pins.raw_layer_id, directory_id, forbidden={runtime.pins.reservation.guard_file_id})
    files = 0
    with os.scandir(run) as entries:
        for entry in entries:
            if entry.name == "run.closed":
                continue
            match = re.fullmatch(r"([1-9][0-9]{0,18})\.(raw|receipt)", entry.name)
            if match is None or int(match[1]) > prefix or not entry.is_file(follow_symlinks=False):
                raise PermissionError("Syslog interrupted archive has an unconfirmed Raw tail")
            files += 1
    if files != 2 * prefix:
        raise PermissionError("Syslog interrupted archive has a missing Raw pair")
    if prefix:
        witness, admission = evidence.read_bound_segment(prefix)
        tail = read_collection_history_task(site, admission.task_id)
        if tail is None or witness.slot.run_directory_id != directory_id:
            raise PermissionError("Syslog interrupted archive has no exact terminal tail")
        _read_interrupted_syslog_task_raw(runtime, site, root, control, held, tail, evidence, allocation, prefix)
    return True


_ABANDONED_SEGMENT_BUDGET=128
_INTERRUPTED_RUN_BUDGET = 4


def _interrupted_run_proof(runtime, control, allocation, held, *, retain=False):
    """Durably bind the old writer retirement to this allocated native run."""
    pins = runtime.pins
    prefix = _runtime_syslog_proof_prefix(int(allocation["site_id"]), int(allocation["run_id"]), allocation["launch_id"])
    path = control.canonical_root / f"{prefix}-interrupted.proof"
    record = {"kind": "netconsole-v2-runtime-syslog-interrupted", "schema": 1,
              "allocation_sha256": sha256(_canonical(allocation)).hexdigest(),
              "tasks_file_id": pins.tasks_file_id, "history_file_id": pins.history_file_id,
              "raw_layer_id": pins.raw_layer_id, "control_file_id": control.file_id}
    forbidden = {control.file_id, pins.static_file_id, pins.dynamic_file_id, pins.tasks_file_id,
                 pins.history_file_id, pins.raw_layer_id, pins.reservation.guard_file_id,
                 pins.reservation.enrollment.approved_root_file_id}
    if retain and not os.path.lexists(path):
        if (allocation["schema"] != 2 or allocation["launch_id"] == runtime.launch_id
                or allocation["launch_id"] != getattr(runtime, "recovered_writer_launch_id", None)):
            raise PermissionError("Syslog interrupted run lacks exact retired writer evidence")
        receipt = runtime.static_receipt
        ready, snapshot = allocation["ready_marker_sha256"], allocation["static_snapshot_sha256"]
        if ready == receipt.ready_marker_sha256:
            if snapshot != receipt.static_snapshot_sha256:
                raise PermissionError("Syslog interrupted run Static snapshot differs")
        else:
            verify_site_static_ancestor(runtime._selection, receipt, ready, snapshot)
        stage = path.with_name(f"{prefix}-interrupted-stage-{token_hex(12)}")
        _write_proof(control, stage, record, forbidden)
        _rename_no_replace(stage, path)
    handle, file_id = _pin_raw_object(control, path, held)
    body = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
    if file_id in forbidden or body != _canonical(record):
        raise PermissionError("Syslog interrupted run proof differs from the original allocation")


def recover_verified_writer_syslog(runtime):
    """Resume recent interrupted Syslog runs at startup, before new listeners start."""
    prior = getattr(runtime, "recovered_writer_launch_id", None)
    if prior is None:
        return None
    if not _hex(prior, 32) or prior == runtime.launch_id:
        raise PermissionError("Syslog recovery requires a distinct proven prior writer")
    location = runtime._selection.location
    pattern = re.compile(rf"syslog-runtime-site-{runtime.enrollment.site_id}-run-([1-9][0-9]{{0,18}})-allocated.proof")
    with _protected_profile(location.directory) as control, os.scandir(control.canonical_root) as entries:
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("Syslog startup CONTROL changed")
        recent = nlargest(_INTERRUPTED_RUN_BUDGET + 1, (
            int(match[1]) for entry in entries if (match := pattern.fullmatch(entry.name)) is not None
        ))
    return recover_latest_unclosed_syslog_tasks(
        runtime, recent[:_INTERRUPTED_RUN_BUDGET], len(recent) > _INTERRUPTED_RUN_BUDGET, required_launch=prior,
    )


def recover_latest_unclosed_syslog_tasks(runtime, candidates, more_runs, *, required_launch=None):
    """Conservatively reconcile confirmed prefixes of bounded old unsealed runs.

    Discovery is a bounded, read-only filesystem hint; no name supplies
    authority. Exclusive native site lease + different allocation launch +
    the independently flushed Task-bound Raw proof are required before even
    marking a still-RUNNING task as DRAIN_UNCONFIRMED. No close is fabricated,
    no Facts are parsed, and no old schema-1 proof supplies missing Task IDs.
    """
    result={"abandoned_recovery_state":"NONE","abandoned_confirmed_segments":0,"abandoned_more_segments":False}
    if not candidates:
        return result
    location = runtime._selection.location
    with (
        runtime.hold_site(exclusive=True) as (site, root, _),
        runtime.hold_local_source(site) as identity,
        _protected_profile(location.directory) as control,
    ):
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("Syslog abandoned-run CONTROL changed")
        result["abandoned_recovery_state"] = "UNCONFIRMED"
        result["abandoned_more_segments"] = more_runs
        budget = iter(range(_ABANDONED_SEGMENT_BUDGET))
        for run_id in candidates:
            try:
                with ExitStack() as held:
                    _recover_unclosed_syslog_tasks(runtime, control, held, site, root, identity, run_id, budget, result,
                                                   required_launch=required_launch)
            except (OSError,ValueError,RuntimeError,TypeError,sqlite3.DatabaseError):
                # This candidate cannot prove its next segment. Keep any
                # earlier terminal readback and try the next independent run.
                result["abandoned_more_segments"] = True
    return result


def _recover_unclosed_syslog_tasks(runtime, control, held, site, root, identity, run_id, budget, result, *,
                                  required_launch=None):
    # Filesystem names are only discovery hints, not permission to write.
    evidence, allocation = _runtime_allocation_evidence(runtime, control, held, site, run_id, run_id, run_id)
    if (allocation["launch_id"] == runtime.launch_id
            or required_launch is not None and allocation["launch_id"] != required_launch
            or (allocation["source_id"], allocation["generation_id"])
            != (str(identity.source_id), str(identity.generation_id))):
        return
    try:
        _read_runtime_close(runtime, evidence, allocation)
    except FileNotFoundError:
        pass
    else:
        return
    interrupted = False
    try:
        _interrupted_run_proof(runtime, control, allocation, held,
                               retain=allocation["launch_id"] == getattr(runtime, "recovered_writer_launch_id", None))
        interrupted = True
    except FileNotFoundError:
        pass
    prefix = read_native_syslog_abandoned_prefix(site, run_id)
    for segment_id in range(prefix + 1, 1 << 63):
        if next(budget, None) is None:
            result["abandoned_more_segments"] = True
            return
        try:
            witness, admission = evidence.read_bound_segment(segment_id)
        except FileNotFoundError:
            # Do not jump a hole or infer absence of unverified Raw.
            return
        with ExitStack() as pins:
            slot,seal=witness.slot,witness.seal
            run=_pin_segment_directory(site,root,pins,slot)
            # A Raw close marker can be left behind before Task finalization.
            # The independent close proof is still missing under the exclusive
            # site lease, so use only the individually proved segment here.
            _verified,_payload,_receipt=_read_held_segment_evidence(root,run,pins,slot,seal)
            status=read_collection_task(site,admission.task_id)
            if status is None or (status.task_id,status.session_id,status.operation)!=(admission.task_id,admission.session_id,"SYSLOG"):
                raise PermissionError("Syslog abandoned segment Task identity differs")
            if status.state=="RUNNING" and status.outcome is None:
                locator=f"syslog/run-{run_id}-session-{run_id}-stream-{run_id}/{segment_id}.raw"
                terminal = {
                    "outcome": "DRAIN_UNCONFIRMED",
                    "fact_count": seal.count,
                    "raw_receipt_sha256": seal.receipt_sha256,
                    "raw_file_id": slot.raw_file_id,
                    "receipt_file_id": slot.receipt_file_id,
                    "raw_locator": locator,
                    "error_code": "SYSLOG_WRITER_INTERRUPTED" if interrupted else "SYSLOG_RAW_STOP_UNCONFIRMED",
                }
                try:
                    finish_collection_task(site, admission, **terminal)
                except sqlite3.OperationalError as exc:
                    if (getattr(exc, "sqlite_errorcode", 0) & 0xFF) != sqlite3.SQLITE_BUSY:
                        raise
                    # The transaction rolled back. Recheck the same Task and
                    # independent segment evidence while the Raw pins stay held.
                    sleep(0.05)
                    if (read_collection_task(site, admission.task_id) != status
                            or evidence.read_bound_segment(segment_id) != (witness, admission)):
                        raise PermissionError("Syslog abandoned Task evidence changed before recovery retry") from exc
                    _read_held_segment_evidence(root, run, pins, slot, seal)
                    finish_collection_task(site, admission, **terminal)
                task=read_collection_task(site,admission.task_id)
                item=read_collection_history_task(site,admission.task_id)
                if (task is None or item is None or task.state!="DRAIN_UNCONFIRMED" or
                    (item.task_id,item.session_id,item.outcome,item.fact_count,item.raw_locator,item.raw_receipt_sha256,item.raw_file_id,item.receipt_file_id)
                    !=(admission.task_id,admission.session_id,"DRAIN_UNCONFIRMED",seal.count,locator,seal.receipt_sha256,slot.raw_file_id,slot.receipt_file_id)):
                    raise ValueError("Syslog abandoned Task terminal readback unconfirmed")
                result["abandoned_confirmed_segments"]+=1


class _RecoveryPageExhausted(Exception):
    pass


def _checkpoint_scope(runtime, identity, *, abandoned=False):
    pins = runtime.pins
    location = runtime._selection.location
    kind = "netconsole-v2-syslog-abandoned-checkpoint" if abandoned else "netconsole-v2-syslog-recovery-checkpoint"
    return dict(kind=kind, schema=1,
                site_id=encode_id(runtime.enrollment.site_id), source_id=encode_id(identity.source_id),
                generation_id=encode_id(identity.generation_id), control_volume_id=location.volume_id,
                control_file_id=location.file_id, root_volume_id=runtime.enrollment.approved_root_volume_id,
                root_file_id=runtime.enrollment.approved_root_file_id, guard_file_id=pins.reservation.guard_file_id,
                static_file_id=pins.static_file_id, dynamic_file_id=pins.dynamic_file_id,
                tasks_file_id=pins.tasks_file_id, history_file_id=pins.history_file_id, raw_layer_id=pins.raw_layer_id)


def _checkpoint_image(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _checkpoint_observation(runtime, control, path, held):
    """A protected cursor is only a paging hint, never Raw or Facts authority."""
    try:
        handle, file_id = _pin_raw_object(control, path, held)
    except FileNotFoundError:
        return None
    p = runtime.pins
    forbidden = {control.file_id, runtime._local_profile_id, p.static_file_id, p.dynamic_file_id,
                 p.history_file_id, p.tasks_file_id, p.raw_layer_id, p.reservation.guard_file_id,
                 runtime.enrollment.approved_root_file_id}
    if file_id in forbidden:
        raise PermissionError("Syslog recovery checkpoint aliases a protected object")
    return file_id, control.api.read_snapshot(handle, control.api.snapshot_length(handle,4096))


def _checkpoint_path(control, site, abandoned):
    purpose = "abandoned" if abandoned else "recovery"
    return control.canonical_root / f"syslog-{purpose}-site-{site.site_id}.json"


def _read_recovery_checkpoint(runtime, *, abandoned=False):
    with runtime.hold_site(exclusive=True) as (site, _, __), runtime.hold_local_source(site) as identity, \
            _protected_profile(runtime._selection.location.directory) as control, ExitStack() as held:
        scope = _checkpoint_scope(runtime, identity, abandoned=abandoned)
        if (control.volume_id,control.file_id)!=(scope["control_volume_id"],scope["control_file_id"]):
            raise PermissionError("Syslog recovery checkpoint CONTROL changed")
        path = _checkpoint_path(control, site, abandoned)
        prior = _checkpoint_observation(runtime,control,path,held)
        if prior is None:
            return None, scope, prior, False
        try:
            value = json.loads(prior[1])
            if (type(value) is not dict or set(value)!=set(scope)|{"before_run_id"}
                    or _checkpoint_image(value)!=prior[1] or type(value["schema"]) is not int
                    or any(type(value[k]) is not type(v) or value[k]!=v for k,v in scope.items())):
                raise ValueError("Syslog recovery checkpoint scope differs")
            before = value["before_run_id"]
            return None if before is None else decode_id(before), scope, prior, False
        except (ValueError, TypeError):
            # Interrupted or stale checkpoint is not used to skip any run.
            # The exact protected file can be reset to a new verified cursor
            # after a fresh bounded scan. Original evidence remains untouched.
            return None, scope, prior, True


def _save_recovery_checkpoint(runtime, scope, prior, before, *, abandoned=False):
    from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
    from netconsole.backend import v2_product_runtime_heartbeat as native_io
    if prior is None and before is None:
        return
    value = _checkpoint_image({**scope,"before_run_id":None if before is None else encode_id(before)})
    with runtime.hold_site(exclusive=True) as (site, _, __), runtime.hold_local_source(site) as identity, \
            _protected_profile(runtime._selection.location.directory) as control:
        if _checkpoint_scope(runtime,identity,abandoned=abandoned)!=scope or (control.volume_id,control.file_id)!=(scope["control_volume_id"],scope["control_file_id"]):
            raise PermissionError("Syslog recovery checkpoint scope changed")
        path = _checkpoint_path(control, site, abandoned)
        with ExitStack() as held:
            if _checkpoint_observation(runtime,control,path,held)!=prior:
                raise PermissionError("Syslog recovery checkpoint changed before publish")
            if prior is not None and prior[1]==value:
                return
        with ExitStack() as held:
            if prior is None:
                p=runtime.pins
                handle,file_id=_create_file(control,path,held,{control.file_id,runtime._local_profile_id,
                    p.static_file_id,p.dynamic_file_id,p.tasks_file_id,p.history_file_id,p.raw_layer_id,
                    p.reservation.guard_file_id,runtime.enrollment.approved_root_file_id})
            else:
                handle,file_id=_pin_raw_object(control,path,held,write=True)
                if file_id!=prior[0] or control.api.read_snapshot(handle,control.api.snapshot_length(handle,4096))!=prior[1]:
                    raise PermissionError("Syslog recovery checkpoint write target differs")
            native_io._write_marker_handle(handle,value)
        with ExitStack() as held:
            if _checkpoint_observation(runtime,control,path,held)!=(file_id,value):
                raise PermissionError("Syslog recovery checkpoint durable readback differs")


def recover_latest_closed_syslog_finalization(runtime):
    """Resume bounded recovery across independent product launches."""
    try:
        before,scope,prior,reset = _read_recovery_checkpoint(runtime)
    except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
        # Unsafe alias or unavailable native pin: never trust a cursor, nor
        # overwrite the unknown object. Scan conservatively from newest.
        result=_recover_finalization_page(runtime)
        result.pop("next_before_run_id",None)
        result["checkpoint_state"]="UNCONFIRMED"
        return result
    result=_recover_finalization_page(runtime,before_run_id=before)
    cursor=result.pop("next_before_run_id",None)
    try:
        _save_recovery_checkpoint(runtime,scope,prior,cursor)
    except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
        result["checkpoint_state"]="UNCONFIRMED"
    else:
        result["checkpoint_state"]="RESET" if reset else "VERIFIED"
    return result


def _recover_finalization_page(runtime, *, before_run_id=None):
    """Reconcile a bounded distinct-run page, never remap or reconstruct Facts."""
    with runtime.hold_site() as (site, _, __):
        candidates, next_before = read_native_syslog_raw_only_runs(site,before_run_id=before_run_id)
        if not candidates and before_run_id is not None:
            # The earlier page was exhausted by successful recovery. Cycle
            # back once to look for remaining candidates in a newer run.
            candidates, next_before = read_native_syslog_raw_only_runs(site)
            before_run_id=None
    if not candidates:
        return {"state":"NONE","promoted_segments":0}
    budget=[4096]
    promoted=missing=unconfirmed=examined=0
    previous=before_run_id
    for number,run_id in candidates:
        if run_id is None:
            unconfirmed+=1
        else:
            try:
                result=_recover_closed_syslog_run(runtime,run_id,budget)
            except _RecoveryPageExhausted:
                # Resume before this candidate on the next user start; the
                # budget is a shared bound, not a reason to discard its work.
                next_before=previous
                break
            except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
                unconfirmed+=1
            else:
                promoted+=result["promoted_segments"]
                missing+=result.get("missing_facts_segments",0)
                if result["state"]!="RECOVERED":
                    unconfirmed+=1
        examined+=1
        previous=number
    incomplete=unconfirmed>0 or next_before is not None
    return {"state":"PARTIAL" if promoted and incomplete else "RECOVERED" if promoted else "UNCONFIRMED",
            "promoted_segments":promoted,"missing_facts_segments":missing,
            "examined_runs":examined,"unconfirmed_runs":unconfirmed,
            "more_candidates":next_before is not None,"next_before_run_id":next_before}


def _extend_syslog_close_chain(chain, count, slot, seal):
    if slot.first_sequence != count + 1:
        raise ValueError("Syslog closed segment sequence differs")
    chain = sha256(_canonical([chain, str(slot.segment_id), str(slot.first_sequence), seal.count,
        slot.raw_file_id, slot.receipt_file_id, seal.raw_sha256, seal.receipt_sha256])).hexdigest()
    return chain, count + seal.count


def _recover_closed_syslog_run(runtime, run_id, budget):
    """Verify one full independent close chain, then promote only existing Facts."""
    with runtime.hold_site(exclusive=True) as (site, root, _), _protected_profile(runtime._selection.location.directory) as control, ExitStack() as proof_pins:
        location = runtime._selection.location
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("Syslog recovery CONTROL profile identity changed")
        evidence, closed = _runtime_run_evidence(runtime, control, proof_pins, site, run_id, run_id, run_id)
        # Finite recovery per user start; an oversized historical run remains
        # unconfirmed rather than blocking a new capture indefinitely.
        if not 1 <= closed.segments <= 4096:
            raise ValueError("Syslog recovery exceeds bounded run verification")
        if closed.segments > budget[0]:
            raise _RecoveryPageExhausted
        budget[0] -= closed.segments
        plans = []
        chain = _INITIAL_CHAIN
        count = 0
        missing = 0
        for segment_id in range(1, closed.segments + 1):
            retained,proof_admission = evidence.read_with_admission(segment_id)
            slot, seal = retained.slot, retained.seal
            chain, count = _extend_syslog_close_chain(chain, count, slot, seal)
            locator = f"syslog/run-{run_id}-session-{run_id}-stream-{run_id}/{segment_id}.raw"
            binding = read_syslog_finalization_binding(site,locator=locator,fact_count=seal.count,receipt_sha256=seal.receipt_sha256)
            if (binding.raw_file_id,binding.receipt_file_id)!=(slot.raw_file_id,slot.receipt_file_id) or (
                proof_admission is not None and (proof_admission.task_id,proof_admission.session_id)!=(binding.task_id,binding.session_id)):
                raise PermissionError("Syslog recovery Raw or Task identity differs from Tasks/History")
            approval = TrustedPersistentSyslogHistory(slot, seal, closed, runtime.pins.static_file_id,runtime.pins.history_file_id)
            with ExitStack() as pins:
                # Cold read only. Absence or different Raw-derived fields must
                # fail; do not recompute the original association from Static.
                rows = read_held_closed_syslog_rows(site,root,pins,approval,allow_missing_facts=binding.outcome=="RAW_ONLY")
                if not rows and binding.outcome=="RAW_ONLY":
                    missing += 1
                elif len(rows)!=seal.count:
                    raise ValueError("Syslog recovery lacks committed Facts")
            if binding.outcome=="RAW_ONLY" and rows:
                plans.append((binding,approval))
        if chain!=closed.chain_sha256 or count!=closed.records:
            raise ValueError("Syslog original close chain differs")
        promoted = 0
        try:
            for binding, approval in plans:
                with ExitStack() as pins:
                    # Keep exact Raw pair pins while advancing its terminal state.
                    rows = read_held_closed_syslog_rows(site,root,pins,approval)
                    if len(rows)!=binding.fact_count:
                        raise ValueError("Syslog committed Facts changed before finalization")
                    admission = CollectionAdmission(site.site_id,binding.task_id,binding.session_id,"SYSLOG",None,None,None,None,None)
                    finish_collection_task(site,admission,outcome="OBSERVED",fact_count=binding.fact_count,
                        raw_receipt_sha256=binding.raw_receipt_sha256,raw_file_id=binding.raw_file_id,
                        receipt_file_id=binding.receipt_file_id,raw_locator=binding.raw_locator,
                        observed_at_ns=binding.observed_at_ns)
                    promoted += 1
        except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
            if not promoted:
                raise
            return {"state":"PARTIAL","promoted_segments":promoted,"missing_facts_segments":missing}
        return {"state":"PARTIAL" if missing and promoted else "UNCONFIRMED" if missing else "RECOVERED",
                "promoted_segments":promoted,"missing_facts_segments":missing}


def read_enrolled_syslog_page(runtime, *, device_id=None, address_id=None, source_ip=None, mapping_state=None, received_from_ns, received_before_ns,
                              after=None, limit=32, include_origins=False, include_radio_events=False, include_original_payloads=False,
                              run_id=None, session_id=None, transport="", keyword=""):
    """Bounded page with evidence for each selected segment's original source."""
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    if type(runtime) is not ProductRuntimeAdmission:
        raise PermissionError("trusted enrolled runtime required")
    with runtime.hold_site() as (site,root,_held):
        return read_held_enrolled_syslog_page(runtime,site,root,device_id=device_id,address_id=address_id,
            source_ip=source_ip,mapping_state=mapping_state,received_from_ns=received_from_ns,received_before_ns=received_before_ns,
            after=after,limit=limit,include_origins=include_origins,include_radio_events=include_radio_events,
            include_original_payloads=include_original_payloads,
            run_id=run_id,session_id=session_id,transport=transport,keyword=keyword)


def read_held_enrolled_syslog_page(runtime,site,root,*,device_id=None,address_id=None,source_ip=None,mapping_state=None,
                                  received_from_ns,received_before_ns,after=None,limit=32,include_origins=False,
                                  include_radio_events=False,include_original_payloads=False,include_collection_evidence=False,
                                  run_id=None,session_id=None,transport="",keyword=""):
    """Same bounded exact reader under caller-held native lease; export keeps one stopped lease across every page."""
    from netconsole.repositories.v2_integer_catalog import IntegerCatalog
    if (not site.active() or include_original_payloads and not include_radio_events
            or include_collection_evidence and not include_original_payloads):
        raise PermissionError("exact active Syslog history scope required")
    unassociated = source_ip is not None or mapping_state is not None
    with _protected_profile(runtime._selection.location.directory) as control, ExitStack() as proofs:
        location = runtime._selection.location
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("Syslog CONTROL profile identity changed")
        if unassociated:
            from netconsole.repositories.v2_persistent_syslog_facts import read_stopped_copy_unassociated_syslog_facts
            if device_id is not None or address_id is not None or run_id is not None or session_id is not None or transport or keyword:
                raise ValueError("cannot mix associated and unassociated Syslog selection or filter")
            rows, more = read_stopped_copy_unassociated_syslog_facts(site,source_ip=source_ip,mapping_state=mapping_state,
                received_from_ns=received_from_ns,received_before_ns=received_before_ns,after=after,limit=limit,max_work=2000,
                require_collection_index=True)
        else:
            if device_id is None or address_id is None: raise ValueError("exact mapped Syslog selection required")
            detail = IntegerCatalog(site).get_device(device_id, after_address_id=address_id-1 or None, limit=1)
            if detail is None or len(detail.addresses.items) != 1 or detail.addresses.items[0].address_id != address_id:
                raise PermissionError("Syslog selected address is not registered for this device")
            rows, more = read_stopped_copy_syslog_facts(
                site, device_id=device_id, address_id=address_id, received_from_ns=received_from_ns,
                received_before_ns=received_before_ns, after=after, limit=limit, max_work=2000,
                run_id=run_id, session_id=session_id, transport=transport,keyword=keyword,
            )
        runs = {}
        groups = {}
        origins = {}
        radio = {}
        originals={}
        collections={}
        corrected_times = {}
        from netconsole.application.rail_transit.v2_machine_transfer import _PinnedSyslogPageLedger, read_imported_syslog_segment
        page_ledger = _PinnedSyslogPageLedger(site, root, proofs)
        for row in rows:
            session_id, stream_id, _sequence, run_id, segment_id = row[:5]
            groups.setdefault((run_id, session_id, stream_id, segment_id), []).append(row)
        for key, selected in groups.items():
            run_id, session_id, stream_id, segment_id = key
            run = key[:3]
            if selected:
                with ExitStack() as imported_pins:
                    imported=read_imported_syslog_segment(site,root,imported_pins,run_id=run_id,session_id=session_id,stream_id=stream_id,segment_id=segment_id,include_radio_events=True,include_original_payloads=True,_page_ledger=page_ledger)
                if imported is not None:
                    _bound,full,_payload,_receipt=imported[:4]
                    payloads = imported[5]
                    events=imported[4] if include_radio_events else None
                    origins[key]="MACHINE_RETURN"
                    if include_original_payloads:
                        payloads=imported[5]
                        allocation=json.loads(_payload)["allocation"]
                        source=(allocation["source_id"],allocation["generation_id"])
                else:
                    if run not in runs:
                        runs[run] = _runtime_run_evidence(runtime, control, proofs, site, *run,include_source=include_original_payloads)
                    evidence, closed = runs[run][:2]
                    native = read_enrolled_syslog_segment(
                        runtime, site, root, evidence, closed, run_id, session_id, stream_id, segment_id,
                        include_radio_events=True,include_original_payloads=True,
                    )
                    _bound, full, _payload, _receipt = native[:4]
                    payloads = native[5]
                    events=native[4] if include_radio_events else None
                    origins[key]="NATIVE_CAPTURE"
                    if include_original_payloads:
                        payloads=native[5]
                        source=runs[run][2]
                # Compare only selected rows and release the full segment
                # before opening the next one. No accumulated Raw or Facts.
                by_sequence = {item[2]: (*item[:12], *item[13:]) for item in full}
                payload_by_sequence = {item[2]: payload for item, payload in zip(full, payloads, strict=True)}
                for row in selected:
                    projected = by_sequence.get(row[2])
                    if projected is None or not matches_verified_syslog_fact(
                        row, projected, verified_payload=payload_by_sequence[row[2]],
                    ):
                        raise ValueError("selected Syslog row differs from original Raw projection")
                    if row != projected:
                        corrected_times[row[:5]] = projected
                if include_radio_events:
                    by_event={item[2]:event for item,event in zip(full,events,strict=True)}
                    for row in selected: radio[row[:5]]=by_event[row[2]]
                if include_original_payloads:
                    raw_by_sequence={item[2]:payload for item,payload in zip(full,payloads,strict=True)}
                    for row in selected: originals[row[:5]]=(raw_by_sequence[row[2]],source)
                if include_collection_evidence:
                    for row in selected: collections[row[:5]]=_bound
                del full, by_sequence
        page_ledger.verify_unchanged()
        if corrected_times:
            rows = tuple(corrected_times.get(row[:5], row) for row in rows)
        result=(rows,more)
        if include_origins:
            result+= (tuple(origins[(row[3],row[0],row[1],row[4])] for row in rows),)
        if include_radio_events:
            result+= (tuple(radio[row[:5]] for row in rows),)
        if include_original_payloads:
            result+=(tuple(originals[row[:5]] for row in rows),)
        if include_collection_evidence:
            result+=(tuple(collections[row[:5]] for row in rows),)
        return result



def read_enrolled_syslog_segment(runtime, site, root, evidence, closed, run_id, session_id, stream_id, segment_id, *, include_radio_events=False,include_original_payloads=False):
    """One exact closed segment under the caller's trusted runtime guard."""
    retained, admission = evidence.read_with_admission(segment_id)
    scope = retained.slot.scope
    if (scope.run_id, scope.session_id, scope.raw_stream_id) != (run_id, session_id, stream_id):
        raise PermissionError("Syslog segment differs from the selected run")
    return _read_bound_enrolled_syslog_segment(runtime, site, root, closed, retained, admission,
        include_radio_events=include_radio_events, include_original_payloads=include_original_payloads)


def _read_bound_enrolled_syslog_segment(runtime, site, root, closed, retained, proof_admission, *,
                                      include_radio_events=False, include_original_payloads=False):
    slot = retained.slot
    approval = TrustedPersistentSyslogHistory(
        slot, retained.seal, closed, runtime.pins.static_file_id, runtime.pins.history_file_id,
    )
    with site.transaction_guard():
        bound = read_completed_syslog_raw_binding(
            site, run_id=slot.scope.run_id, session_id=slot.scope.session_id, raw_stream_id=slot.scope.raw_stream_id,
            segment_id=slot.segment_id, fact_count=retained.seal.count, receipt_sha256=retained.seal.receipt_sha256,
        )
    if (bound.raw_file_id,bound.receipt_file_id) != (retained.slot.raw_file_id,retained.slot.receipt_file_id) or (
        proof_admission is not None and (proof_admission.task_id,proof_admission.session_id)!=(bound.task_id,bound.session_id)):
        raise PermissionError("Syslog terminal Tasks Raw identity differs from native proof")
    with ExitStack() as segment_pins:
        result = read_held_closed_syslog_rows(site, root, segment_pins, approval, include_raw=True, include_radio_events=include_radio_events,include_original_payloads=include_original_payloads)
    return (bound,*result)


def _syslog_task_raw_scope(locator):
    if type(locator) is not str:
        raise PermissionError("Syslog task lacks exact native Raw locator")
    match = re.fullmatch(r"syslog/run-([1-9][0-9]{0,18})-session-([1-9][0-9]{0,18})-stream-([1-9][0-9]{0,18})/([1-9][0-9]{0,18})\.raw", locator)
    if match is None:
        raise PermissionError("Syslog task lacks ordinary native Raw scope")
    return tuple(require_id(int(value)) for value in match.groups())


def _read_interrupted_syslog_segment(runtime, control, held, item, evidence, allocation, segment_id):
    try:
        _interrupted_run_proof(runtime, control, allocation, held)
    except FileNotFoundError:
        raise PermissionError("Syslog task is not independently sealed and terminal") from None
    retained, admission = evidence.read_bound_segment(segment_id)
    slot, seal = retained.slot, retained.seal
    if (item.outcome not in {"RAW_ONLY", "DRAIN_UNCONFIRMED"}
            or (item.task_id, item.session_id, item.source_id, item.generation_id, item.device_id,
                item.address_id, item.role) != (admission.task_id, admission.session_id, None, None, None, None, None)
            or (item.fact_count, item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id)
            != (seal.count, seal.receipt_sha256, slot.raw_file_id, slot.receipt_file_id)):
        raise PermissionError("Syslog interrupted Task and History differ from the native segment")
    return slot, seal


def has_interrupted_syslog_task_index(runtime, site, item):
    """Verify the independent metadata behind one matched Tasks/History summary."""
    location = runtime._selection.location
    try:
        run, session, stream, segment = _syslog_task_raw_scope(item.raw_locator)
        with _protected_profile(location.directory) as control, ExitStack() as held:
            if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                return False
            evidence, allocation = _runtime_allocation_evidence(runtime, control, held, site, run, session, stream)
            _read_interrupted_syslog_segment(runtime, control, held, item, evidence, allocation, segment)
            return site.active()
    except (OSError, RuntimeError, TypeError, ValueError):
        return False


def _read_interrupted_syslog_task_raw(runtime, site, root, control, held, item, evidence, allocation, segment_id):
    slot, seal = _read_interrupted_syslog_segment(runtime, control, held, item, evidence, allocation, segment_id)
    status = read_collection_task(site, item.task_id)
    if (status is None or (status.task_id, status.session_id, status.operation, status.state, status.outcome,
                           status.fact_count, status.raw_receipt_sha256, status.completed_at_ns)
            != (item.task_id, item.session_id, "SYSLOG", item.outcome, item.outcome, seal.count, seal.receipt_sha256,
                item.observed_at_ns)):
        raise PermissionError("Syslog interrupted Task and History differ from the native segment")
    run = _pin_segment_directory(site, root, held, slot)
    _, payload, _ = _read_held_segment_evidence(root, run, held, slot, seal)
    return payload


def read_enrolled_syslog_task_raw(runtime, task_id):
    """Exact native Syslog task bytes from a sealed or verified interrupted scope.

    No historical mapping is inferred, no Facts are recomputed or promoted.
    Verify the original allocation, segment proof, and either the independent
    close or the exact interrupted run from a retired native writer.
    """
    from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
    if type(runtime) is not ProductRuntimeAdmission:
        raise PermissionError("trusted enrolled Syslog task scope required")
    require_id(task_id)
    with runtime.hold_site() as (site,root,_), _protected_profile(runtime._selection.location.directory) as control, ExitStack() as held:
        item=read_collection_history_task(site,task_id)
        if item is None or item.operation!="SYSLOG":
            return None  # Other operations use their existing reader.
        if item.outcome not in {"RAW_ONLY", "OBSERVED", "DRAIN_UNCONFIRMED"}:
            raise PermissionError("Syslog task is not independently sealed and terminal")
        run_id, session_id, stream_id, segment_id = _syslog_task_raw_scope(item.raw_locator)
        location=runtime._selection.location
        if (control.volume_id,control.file_id)!=(location.volume_id,location.file_id):
            raise PermissionError("Syslog CONTROL profile identity changed")
        evidence, allocation = _runtime_allocation_evidence(runtime, control, held, site, run_id, session_id, stream_id)
        try:
            closed = _read_runtime_close(runtime, evidence, allocation)
        except FileNotFoundError:
            payload = _read_interrupted_syslog_task_raw(
                runtime, site, root, control, held, item, evidence, allocation, segment_id,
            )
            if not site.active():
                raise PermissionError("Syslog interrupted Task Raw lease ended")
            return item, payload
        retained,proof_admission=evidence.read_with_admission(segment_id)
        slot,seal=retained.slot,retained.seal
        binding=read_syslog_finalization_binding(site,locator=item.raw_locator,fact_count=seal.count,
                                                 receipt_sha256=seal.receipt_sha256)
        if binding!=item or (slot.raw_file_id,slot.receipt_file_id)!=(binding.raw_file_id,binding.receipt_file_id) or (
            proof_admission is not None and (proof_admission.task_id,proof_admission.session_id)!=(binding.task_id,binding.session_id)):
            raise PermissionError("Syslog task terminal binding differs from native proof")
        approval=TrustedPersistentSyslogHistory(slot,seal,closed,runtime.pins.static_file_id,runtime.pins.history_file_id)
        if item.outcome=="RAW_ONLY":
            payload,receipt=read_held_closed_syslog_raw(site,root,held,approval)
        else:
            rows,payload,receipt=read_held_closed_syslog_rows(site,root,held,approval,include_raw=True)
            if len(rows)!=seal.count:
                raise ValueError("Syslog task committed Facts differ")
        if not site.active():
            raise PermissionError("Syslog task Raw lease ended")
        return item,payload


def read_fixed_syslog_collection_evidence(factory, *, tasks_file_id, admission, retained):
    """Exact current fixed owner closed segment, never a site-wide History grant."""
    from netconsole.backend import v2_product_syslog_approval as product
    from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import RetainedSyslogSegment
    from netconsole.backend.v2_product_finite_collection_readback import (
        VerifiedFiniteCollectionReadback, pin_collection_indexes,
    )
    if (type(factory) is not product.ProductSyslogFactory or type(retained) is not RetainedSyslogSegment
            or admission.operation != "SYSLOG" or type(tasks_file_id) is not str
            or not re.fullmatch("[a-f0-9]{32}", tasks_file_id)):
        raise PermissionError("exact current fixed Syslog owner proof required")
    grant = factory.grant
    current = product._read_native_grant(factory.selection, factory.receipt, grant.launch, grant.raw.settings_revision)
    if current != grant or (retained.slot.scope, retained.slot.reservation) != (grant.raw.scope, grant.raw.reservation):
        raise PermissionError("fixed Syslog owner scope changed")
    evidence = ProtectedSyslogSegmentEvidence(grant.raw, grant.proof, grant.launch)
    close = evidence.read_close(static_file_id=grant.static, history_file_id=grant.history)
    if evidence.read(retained.slot.segment_id) != retained:
        raise PermissionError("fixed Syslog segment independent proof changed")
    slot, seal = retained.slot, retained.seal
    approval = TrustedPersistentSyslogHistory(slot, seal, close, grant.static, grant.history)
    enrollment = grant.raw.reservation.enrollment
    forbidden = {enrollment.approved_root_file_id, grant.raw.raw_layer_id,
                 grant.raw.reservation.guard_file_id, grant.static, slot.run_directory_id,
                 slot.raw_file_id, slot.receipt_file_id, close.marker_file_id}
    with (product._reserve_persistent_v2_collector(grant.raw.reservation, approved_static_file_id=grant.static) as site,
          product.pin_persistent_windows_root(enrollment.root) as root, ExitStack() as held):
        if (root.volume_id, root.file_id) != (enrollment.approved_root_volume_id,enrollment.approved_root_file_id):
            raise PermissionError("fixed Syslog native root changed")
        # Keep the native DB identities pinned in the same guard reservation.
        pin_collection_indexes(root, site, held, forbidden_ids=forbidden, expected=(tasks_file_id, grant.history))
        bound = read_completed_syslog_raw_binding(
            site, run_id=slot.scope.run_id, session_id=slot.scope.session_id, raw_stream_id=slot.scope.raw_stream_id,
            segment_id=slot.segment_id, fact_count=seal.count, receipt_sha256=seal.receipt_sha256,
        )
        if (bound.task_id,bound.session_id,bound.site_id,bound.operation,bound.raw_file_id,bound.receipt_file_id) != (
                admission.task_id,admission.session_id,admission.site_id,admission.operation,slot.raw_file_id,slot.receipt_file_id):
            raise PermissionError("fixed Syslog terminal binding changed")
        from netconsole.repositories.v2_persistent_collection_tasks import read_collection_task
        task = read_collection_task(site, admission.task_id)
        if task is None or task.state != "COMPLETED" or task.completed_at_ns != bound.observed_at_ns:
            raise PermissionError("fixed Syslog terminal task changed")
        # Native proof includes the independently retained close marker and
        # full committed Facts, not just the requested Task's Raw bytes.
        rows, payload, _receipt = read_held_closed_syslog_rows(site, root, held, approval, include_raw=True)
        if len(rows) != seal.count:
            raise ValueError("fixed Syslog persisted Facts count changed")
        return VerifiedFiniteCollectionReadback(task, bound, payload)
