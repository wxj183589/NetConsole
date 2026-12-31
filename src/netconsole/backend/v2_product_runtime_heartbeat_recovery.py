"""Recover exact Heartbeat Tasks from a prior runtime's verified Raw and History."""

import json
import re
import sqlite3
from contextlib import ExitStack, closing
from hashlib import sha256
from os import scandir
from time import sleep

from netconsole.application.rail_transit.v2_persistent_heartbeat import (
    HeartbeatNativeSeal,
    TrustedHeartbeatNativeRead,
    TrustedHeartbeatNativeSlot,
    _RECEIPT_LIMIT,
    _cold_project,
    _resume_held_heartbeat_history,
    _unique,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.backend.v2_product_runtime_heartbeat import _SLOT_COUNT
from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import _verify_collection_schema
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission,
    finish_collection_task,
    read_collection_history_task,
    read_pending_heartbeat_recovery_page,
    validate_collection_history_tasks_binding,
)
from netconsole.repositories.v2_persistent_heartbeat_facts import (
    read_heartbeat_recovery_fact,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex

_ERRORS = (OSError, RuntimeError, ValueError, TypeError, sqlite3.DatabaseError)


def _is_sqlite_busy(error):
    return isinstance(error, sqlite3.OperationalError) and (getattr(error, "sqlite_errorcode", 0) & 0xFF) == sqlite3.SQLITE_BUSY


def _read_proof(control, path, held, forbidden):
    handle, file_id = _pin_raw_object(control, path, held)
    if file_id in forbidden:
        raise PermissionError("Heartbeat recovery proof aliases an enrolled object")
    forbidden.add(file_id)
    data = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
    value = json.loads(data)
    if type(value) is not dict or json.dumps(value, sort_keys=True, separators=(",", ":")).encode() != data:
        raise ValueError("Heartbeat recovery proof is not canonical")
    return value


def _proof_id(value):
    if type(value) is not str or not value.isascii() or not value.isdecimal() or len(value) > 19:
        raise ValueError("Heartbeat recovery proof ID is not canonical")
    result = require_id(int(value))
    if str(result) != value:
        raise ValueError("Heartbeat recovery proof ID is not canonical")
    return result


def _read_sealed_target(root, folder, held, sequence, seal):
    handle, file_id = _pin_raw_object(root, folder / f"{sequence}.receipt", held)
    if file_id != seal["receipt_file_id"]:
        raise PermissionError("Heartbeat recovery receipt identity differs from the original slot")
    body = root.api.read_snapshot(handle, root.api.snapshot_length(handle, _RECEIPT_LIMIT))
    if sha256(body).hexdigest() != seal["receipt_sha256"]:
        raise PermissionError("Heartbeat recovery receipt digest differs from the original slot")
    metadata = json.loads(body, object_pairs_hook=_unique)
    scope = metadata.get("scope") if type(metadata) is dict else None
    if type(scope) is not list or len(scope) != 9:
        raise ValueError("Heartbeat recovery receipt lacks the original target scope")
    return scope[-1]


def _proof_exclusions(runtime, root, control):
    p = runtime.pins
    return {root.file_id, control.file_id, runtime._local_profile_id, p.reservation.guard_file_id,
            p.static_file_id, p.dynamic_file_id, p.tasks_file_id, p.history_file_id, p.raw_layer_id}


def _read_consumed_window(control, held, forbidden, *, prefix, scope):
    consumed = _read_proof(control, control.canonical_root / f"{prefix}-consumed.proof", held, forbidden)
    slots = consumed.get("slots")
    if (type(consumed.get("schema")) is not int or type(slots) is not int or not 1 <= slots <= _SLOT_COUNT
            or consumed != {**scope, "kind": "netconsole-v2-runtime-heartbeat-consumed", "slots": slots}):
        raise PermissionError("Heartbeat recovery window differs from the original slot")
    return slots


def _read_captured_slot(runtime, site, root, control, held, forbidden, identity, candidate, task, *,
                        prior_writer=None, window=None):
    session_id, task_id, device, address, role = candidate
    site_id = site.site_id
    source, generation = identity.source_id, identity.generation_id
    p = runtime.pins
    launch = task.get("launch_id")
    if not _hex(launch, 32):
        raise ValueError("Heartbeat recovery proof has no original launch")
    if launch == runtime.launch_id or (prior_writer is not None and launch != prior_writer):
        return None
    run, sequence = (_proof_id(task.get(key)) for key in ("run_id", "sequence"))
    if sequence > _SLOT_COUNT:
        raise ValueError("Heartbeat recovery sequence exceeds the original runtime window")
    prefix = f"heartbeat-runtime-site-{site_id}-run-{run}"
    scope = {
        "schema": 1, "site_id": str(site_id), "launch_id": launch, "run_id": str(run),
        "sequence": str(sequence), "source_id": str(source), "generation_id": str(generation),
        "device_id": str(device), "address_id": str(address), "role": role,
    }
    if (type(task.get("schema")) is not int or not _hex(task.get("directory_id"), 32)
            or task != {**scope, "kind": "netconsole-v2-runtime-heartbeat-task",
                        "task_id": str(task_id), "session_id": str(session_id),
                        "tasks_file_id": p.tasks_file_id, "history_file_id": p.history_file_id,
                        "raw_layer_id": p.raw_layer_id, "directory_id": task.get("directory_id"),
                        "source_profile_file_id": runtime._local_profile_id, "receipt_sha256": task.get("receipt_sha256")}
            or not _hex(task.get("receipt_sha256"), 64)):
        raise PermissionError("Heartbeat recovery task binding differs from the original slot")
    slots = _read_consumed_window(control, held, forbidden, prefix=prefix,
                                  scope={key: value for key, value in scope.items() if key != "sequence"})
    if sequence > slots:
        raise PermissionError("Heartbeat capture sequence exceeds its consumed window")
    row = read_heartbeat_recovery_fact(site, run, sequence)
    if row is not None and (row[:8] != (run, sequence, site_id, source, generation, device, address, role)
                            or row[-1] != task["receipt_sha256"]):
        raise PermissionError("Heartbeat recovery Fact differs from the original task binding")

    seal = _read_proof(control, control.canonical_root / f"{prefix}-slot-{sequence}.proof", held, forbidden)
    fields = ("raw_file_id", "receipt_file_id", "raw_sha256", "receipt_sha256")
    if (type(seal.get("schema")) is not int or not all(key in seal for key in fields)
            or seal != {**scope, "kind": "netconsole-v2-runtime-heartbeat-seal",
                        **{key: seal[key] for key in fields}}):
        raise PermissionError("Heartbeat recovery seal differs from the original task binding")
    if seal["receipt_sha256"] != task["receipt_sha256"]:
        raise PermissionError("Heartbeat recovery seal differs from the original task binding")
    if window is not None and window != (
        run, sequence, task["directory_id"], seal["raw_file_id"], seal["receipt_file_id"],
    ):
        raise PermissionError("Heartbeat captured slot differs from its admitted window")
    capture = site.directory / "raw" / "heartbeat"
    _, container_id = _pin_raw_object(root, capture, held, directory=True)
    folder = capture / f"run-{run}"
    _, directory_id = _pin_raw_object(root, folder, held, directory=True)
    if directory_id != task["directory_id"] or container_id in forbidden:
        raise PermissionError("Heartbeat recovery Raw folder differs from original task binding")
    # The original receipt supplies the address for a Raw-only capture, even after retirement.
    # The cold projector below then verifies its complete scope and the paired Raw against the seal.
    target = row[8] if row is not None else _read_sealed_target(root, folder, held, sequence, seal)
    slot = TrustedHeartbeatNativeSlot(
        p.reservation, run, sequence, source, generation, device, address, role, target,
        p.static_file_id, p.history_file_id, p.raw_layer_id, task["directory_id"],
        seal["raw_file_id"], seal["receipt_file_id"],
    )
    if {slot.directory_id, slot.raw_file_id, slot.receipt_file_id} & (forbidden | {container_id}):
        raise PermissionError("Heartbeat recovery Raw evidence aliases an enrolled object")
    proof = TrustedHeartbeatNativeRead(slot, HeartbeatNativeSeal(seal["raw_sha256"], seal["receipt_sha256"]))
    projected = _cold_project(root, folder, held, proof.slot, proof.seal)
    if row is not None and projected != row:
        raise ValueError("Heartbeat recovery Fact differs from the verified Raw projection")
    return folder, slots, proof, row, projected


def _recover_slot(runtime, site, root, control, identity, candidate, *, prior_writer=None, window=None):
    session_id, task_id, device, address, role = candidate
    require_id(session_id)
    require_id(task_id)
    site_id = site.site_id
    source, generation = identity.source_id, identity.generation_id
    forbidden = _proof_exclusions(runtime, root, control)
    with ExitStack() as held:
        try:
            name = f"heartbeat-runtime-site-{site_id}-task-{task_id}-session-{session_id}.proof"
            task = _read_proof(control, control.canonical_root / name, held, forbidden)
        except FileNotFoundError:
            if prior_writer is not None and window is not None:
                return _cancel_empty_window_slot(site, root, control, held, forbidden, identity, candidate, window)
            raise PermissionError("Heartbeat recovery task proof is missing") from None
        captured = _read_captured_slot(runtime, site, root, control, held, forbidden, identity, candidate, task,
                                       prior_writer=prior_writer, window=window)
        if captured is None:
            return None
        folder, slots, proof, row, projected = captured
        slot = proof.slot
        run, sequence = slot.run_id, slot.sequence
        missing_fact = row is None and projected is not None
        if sequence == slots and not missing_fact and prior_writer is None:
            # Even a verified last Fact does not establish that the capture source exited.
            return None
        outcome = "OBSERVED" if row is not None else "RAW_ONLY"
        evidence = {
            "raw_receipt_sha256": proof.seal.receipt_sha256, "raw_file_id": slot.raw_file_id,
            "receipt_file_id": slot.receipt_file_id, "raw_locator": f"heartbeat/run-{run}/{sequence}.raw",
        }
        if missing_fact:
            if prior_writer is None:
                # Only exact writer retirement can authorize completing this capture.
                outcome = "DRAIN_UNCONFIRMED"
                evidence["error_code"] = "RESTART_RECOVERY_UNCONFIRMED"
            else:
                _resume_held_heartbeat_history(site, root, folder, site.directory / "history.sqlite3",
                                               slot, proof.seal, projected)
                row = projected
                outcome = "OBSERVED"
                evidence["fact_count"] = 1
        else:
            evidence["fact_count"] = int(row is not None)
        admission = CollectionAdmission(site_id, task_id, session_id, "HEARTBEAT", source, generation, device, address, role)
        try:
            finish_collection_task(site, admission, outcome=outcome, **evidence)
        except sqlite3.OperationalError as exc:
            if not _is_sqlite_busy(exc):
                raise
            # Keep the original proof and Raw handles pinned through the retry.
            # A busy commit rolled back, so recheck the Fact before trying once.
            sleep(0.05)
            if read_heartbeat_recovery_fact(site, run, sequence) != row or _cold_project(root, folder, held, proof.slot, proof.seal) != projected:
                raise ValueError("Heartbeat committed evidence changed before recovery retry") from exc
            finish_collection_task(site, admission, outcome=outcome, **evidence)
        return outcome


def _require_empty_window_slot(site, root, control, held, forbidden, window):
    run, sequence, directory_id, raw_id, receipt_id = window
    seal = control.canonical_root / f"heartbeat-runtime-site-{site.site_id}-run-{run}-slot-{sequence}.proof"
    try:
        _pin_raw_object(control, seal, held)
    except FileNotFoundError:
        pass
    else:
        raise PermissionError("Heartbeat unstarted slot has a retained capture seal")
    folder = site.directory / "raw" / "heartbeat" / f"run-{run}"
    _, actual_dir = _pin_raw_object(root, folder, held, directory=True)
    raw, actual_raw = _pin_raw_object(root, folder / f"{sequence}.raw", held)
    receipt, actual_receipt = _pin_raw_object(root, folder / f"{sequence}.receipt", held)
    if (actual_dir, actual_raw, actual_receipt) != (directory_id, raw_id, receipt_id) or (
        {actual_dir, actual_raw, actual_receipt} & forbidden or len({actual_dir, actual_raw, actual_receipt}) != 3
    ):
        raise PermissionError("Heartbeat unobserved slot differs from its admitted window")
    if (root.api.snapshot_length(raw, FPING_OUTPUT_LIMIT) or root.api.snapshot_length(receipt, _RECEIPT_LIMIT)
            or read_heartbeat_recovery_fact(site, run, sequence) is not None):
        raise PermissionError("Heartbeat slot contains unconfirmed capture evidence")


def _cancel_empty_window_slot(site, root, control, held, forbidden, identity, candidate, window):
    _require_empty_window_slot(site, root, control, held, forbidden, window)
    session, task, device, address, role = candidate
    admission = CollectionAdmission(site.site_id, task, session, "HEARTBEAT", identity.source_id,
                                    identity.generation_id, device, address, role)
    finish_collection_task(site, admission, outcome="CANCELLED", error_code="HEARTBEAT_WRITER_INTERRUPTED")
    return "CANCELLED"


def _read_writer_window(runtime, root, control, identity, launch_id, first, last):
    p = runtime.pins
    site = runtime.enrollment.site_id
    scope = {
        "kind": "netconsole-v2-runtime-heartbeat-window", "schema": 1, "site_id": str(site),
        "source_id": str(identity.source_id), "generation_id": str(identity.generation_id),
        "tasks_file_id": p.tasks_file_id, "history_file_id": p.history_file_id, "raw_layer_id": p.raw_layer_id,
        "source_profile_file_id": runtime._local_profile_id,
    }
    forbidden = _proof_exclusions(runtime, root, control)
    path = control.canonical_root / f"heartbeat-runtime-site-{site}-launch-{launch_id}-window-{first}-{last}.proof"
    with ExitStack() as held:
        record = _read_proof(control, path, held, forbidden.copy())
    if (type(record.get("schema")) is not int or
            record.keys() != scope.keys() | {"launch_id", "run_id", "device_id", "address_id", "role", "directory_id", "slots"}
            or record["launch_id"] != launch_id
            or any(record[key] != expected for key, expected in scope.items())
            or not _hex(record["directory_id"], 32) or record["directory_id"] in forbidden
            or type(record["slots"]) is not list or not 1 <= len(record["slots"]) <= _SLOT_COUNT):
        raise PermissionError("Heartbeat window proof differs from the recovered writer scope")
    run, device, address = (_proof_id(record[key]) for key in ("run_id", "device_id", "address_id"))
    if record["role"] not in ("PRIMARY", "BACKUP"):
        raise ValueError("Heartbeat window has no original target role")
    bindings, window_tasks, window_sessions = [], [], set()
    object_ids = forbidden | {record["directory_id"]}
    for sequence, slot in enumerate(record["slots"], 1):
        if type(slot) is not list or len(slot) != 4 or any(not _hex(value, 32) for value in slot[2:]):
            raise ValueError("Heartbeat window has an invalid slot binding")
        task, session = (_proof_id(value) for value in slot[:2])
        raw_id, receipt_id = slot[2:]
        if raw_id == receipt_id or {raw_id, receipt_id} & object_ids or session in window_sessions:
            raise PermissionError("Heartbeat window slots alias original objects")
        object_ids.update((raw_id, receipt_id))
        window_tasks.append(task)
        window_sessions.add(session)
        bindings.append((task, session, (run, sequence, record["directory_id"], raw_id, receipt_id)))
    if (window_tasks[0], window_tasks[-1]) != (first, last) or window_tasks != sorted(set(window_tasks)):
        raise PermissionError("Heartbeat window does not preserve its ordered Task identities")
    return (device, address, record["role"]), bindings


def _iter_writer_windows(runtime, root, control, identity, *, accepts_writer, wanted):
    site = runtime.enrollment.site_id
    pattern = re.compile(rf"heartbeat-runtime-site-{site}-launch-([0-9a-f]{{32}})-window-([1-9][0-9]{{0,18}})-([1-9][0-9]{{0,18}})\.proof")
    with scandir(control.canonical_root) as entries:
        for entry in entries:
            match = pattern.fullmatch(entry.name)
            if match is None or not accepts_writer(match[1]):
                continue
            launch_id = match[1]
            first, last = int(match[2]), int(match[3])
            if not wanted(first, last):
                continue
            target, bindings = _read_writer_window(
                runtime, root, control, identity, launch_id, first, last,
            )
            yield launch_id, target, bindings


def _require_window_consumption(runtime, root, control, identity, launch_id, target, bindings):
    run = bindings[0][2][0]
    site_id = runtime.enrollment.site_id
    prefix = f"heartbeat-runtime-site-{site_id}-run-{run}"
    device, address, role = target
    scope = dict(schema=1, site_id=str(site_id), launch_id=launch_id, run_id=str(run),
                 source_id=str(identity.source_id), generation_id=str(identity.generation_id),
                 device_id=str(device), address_id=str(address), role=role)
    with ExitStack() as pins:
        if _read_consumed_window(control, pins, _proof_exclusions(runtime, root, control),
                                 prefix=prefix, scope=scope) != len(bindings):
            raise PermissionError("retired Heartbeat evidence omits slots from the consumed window")


def read_resident_heartbeat_window(runtime, root, control, *, launch_id, run_id, admissions):
    """Read an admitted window without scanning unrelated writer files."""
    first = admissions[0]
    try:
        target, bindings = _read_writer_window(
            runtime, root, control, first, launch_id, first.task_id, admissions[-1].task_id,
        )
    except FileNotFoundError:
        return None
    expected = [(item.task_id, item.session_id, run_id, number) for number, item in enumerate(admissions, 1)]
    if (target != (first.device_id, first.address_id, first.role)
            or [(task, session, *slot[:2]) for task, session, slot in bindings] != expected):
        raise PermissionError("resident Heartbeat window differs from its original admissions")
    _require_window_consumption(runtime, root, control, first, launch_id, target, bindings)
    return tuple(slot[3:] for _, _, slot in bindings)


def _read_writer_windows(runtime, root, control, identity, candidates):
    """Match a bounded Tasks page to a unique, proven writer and consumed window per slot."""
    pending = {task: (session, device, address, role) for session, task, device, address, role in candidates}
    result = {}
    for launch_id, target, bindings in _iter_writer_windows(
        runtime, root, control, identity, accepts_writer=runtime.is_recovered_writer,
        wanted=lambda first, last: any(first <= task <= last for task in pending),
    ):
        _require_window_consumption(runtime, root, control, identity, launch_id, target, bindings)
        for task, session, window in bindings:
            if task not in pending:
                continue
            if pending[task] != (session, *target) or task in result:
                raise PermissionError("Heartbeat window differs from its original Task scope")
            result[task] = (launch_id, window)
    return result


def _require_retired_slot(runtime, site, root, control, identity, prior_writer, item, window, error_code):
    run, sequence, _, raw_file_id, receipt_file_id = window
    prefix = f"heartbeat-runtime-site-{site.site_id}"
    task_path = control.canonical_root / f"{prefix}-task-{item.task_id}-session-{item.session_id}.proof"
    forbidden = _proof_exclusions(runtime, root, control)
    with ExitStack() as pins:
        if item.outcome == "CANCELLED":
            if (item.fact_count is not None or item.raw_locator is not None or
                    error_code not in {"HEARTBEAT_WINDOW_STOPPED", "HEARTBEAT_WRITER_INTERRUPTED"}):
                raise PermissionError("retired Heartbeat cancelled slot has ambiguous terminal evidence")
            try:
                _pin_raw_object(control, task_path, pins)
            except FileNotFoundError:
                pass
            else:
                raise PermissionError("retired Heartbeat cancelled slot has capture proof")
            _require_empty_window_slot(site, root, control, pins, forbidden, window)
            return
        if item.outcome not in {"OBSERVED", "RAW_ONLY"} or error_code is not None:
            raise PermissionError("retired Heartbeat window has a failed or unsettled slot")
        if (item.raw_locator, item.raw_file_id, item.receipt_file_id) != (
            f"heartbeat/run-{run}/{sequence}.raw", raw_file_id, receipt_file_id,
        ):
            raise PermissionError("retired Heartbeat History differs from the original Raw objects")
        candidate = (item.session_id, item.task_id, item.device_id, item.address_id, item.role)
        task = _read_proof(control, task_path, pins, forbidden)
        captured = _read_captured_slot(runtime, site, root, control, pins, forbidden, identity, candidate, task,
                                       prior_writer=prior_writer, window=window)
        if captured is None:
            raise PermissionError("retired Heartbeat capture was sealed by another writer")
        _, _, proof, fact, projected = captured
        expected_count = int(item.outcome == "OBSERVED")
        if (item.fact_count != expected_count or int(fact is not None) != expected_count or fact != projected
                or item.raw_receipt_sha256 != proof.seal.receipt_sha256):
            raise PermissionError("retired Heartbeat History differs from the verified Raw and Facts")


def _read_retired_window_tasks(db, identity, target, bindings):
    task_ids = [task for task, _, _ in bindings]
    placeholders = ",".join("?" for _ in task_ids)
    rows = db.execute(
        "SELECT task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,"
        "admitted_at_ns,error_code FROM collection_admissions WHERE task_id IN (" + placeholders + ") ORDER BY task_id",
        task_ids,
    ).fetchall()
    expected_scope = ("HEARTBEAT", identity.source_id, identity.generation_id, *target)
    if ([(row[0], row[1]) for row in rows] != [(task, session) for task, session, _ in bindings]
            or any(row[2:8] != expected_scope for row in rows) or len({row[8] for row in rows}) != 1):
        raise PermissionError("retired Heartbeat window differs from its original atomic Tasks admission")
    return rows[0][8], [row[9] for row in rows]


def require_retired_resident_heartbeat_terminal(runtime, site, root, control, owner, *, admitted_from_ns,
                                                allow_unadmitted=False):
    """Prove the exact retired writer's admitted Heartbeat slots are terminal."""
    prior_writer = owner["launch_id"]
    if (not _hex(prior_writer, 32) or prior_writer == runtime.launch_id
            or not runtime.is_recovered_writer(prior_writer)):
        raise PermissionError("resident Heartbeat recovery requires the exact retired writer")
    _require_retired_resident_heartbeat_evidence(
        runtime, site, root, control, owner, admitted_from_ns=admitted_from_ns, allow_unadmitted=allow_unadmitted,
    )


def _require_retired_resident_heartbeat_evidence(runtime, site, root, control, owner, *, admitted_from_ns,
                                                allow_unadmitted=False):
    """Check terminal evidence after the caller has verified the exact writer's retirement."""
    prior_writer = owner["launch_id"]
    targets = {(item["device_id"], item["address_id"]) for item in owner["plan"]["heartbeat"]}
    admitted_from_ns = require_id(admitted_from_ns)
    checked, seen_targets = set(), set()
    with (site.transaction_guard(), runtime.hold_local_source(site) as identity,
          closing(site._open("tasks")) as db):
        if (identity.source_id, identity.generation_id) != (owner["source_id"], owner["generation_id"]):
            raise PermissionError("retired Heartbeat window source generation has changed")
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        selected = sum(db.execute(
            """SELECT count(*) FROM collection_admissions
               WHERE operation='HEARTBEAT' AND source_id=? AND generation_id=?
                 AND device_id=? AND address_id=? AND admitted_at_ns>=?""",
            (identity.source_id, identity.generation_id, device, address, admitted_from_ns),
        ).fetchone()[0] for device, address in targets)
        for launch_id, target, bindings in _iter_writer_windows(
            runtime, root, control, identity, accepts_writer=lambda writer: writer == prior_writer,
            wanted=lambda _first, _last: True,
        ):
            if target[:2] not in targets:
                continue
            admitted, error_codes = _read_retired_window_tasks(db, identity, target, bindings)
            if admitted < admitted_from_ns:
                continue
            _require_window_consumption(runtime, root, control, identity, launch_id, target, bindings)
            items = []
            for task, _, _ in bindings:
                if task in checked:
                    raise PermissionError("retired Heartbeat task appears in multiple windows")
                item = read_collection_history_task(site, task)
                if item is None:
                    raise PermissionError("retired Heartbeat slot lacks a terminal History record")
                items.append(item)
            validate_collection_history_tasks_binding(site, tuple(items))
            for item, (_, _, window), error_code in zip(items, bindings, error_codes, strict=True):
                _require_retired_slot(runtime, site, root, control, identity, prior_writer, item, window, error_code)
            checked.update(task for task, _, _ in bindings)
            seen_targets.add(target[:2])
        if len(checked) != selected or (not allow_unadmitted and (not checked or seen_targets != targets)):
            raise PermissionError("retired Heartbeat plan lacks complete exact window evidence")


def recover_prior_heartbeat_completions(runtime):
    """Close proven captures in the active site's local source and generation."""
    recovered = unconfirmed = 0
    prior_writer = getattr(runtime, "recovered_writer_launch_id", None)
    if prior_writer is not None and (not _hex(prior_writer, 32) or prior_writer == runtime.launch_id):
        raise PermissionError("Heartbeat recovery requires a distinct proven writer")
    with (runtime.hold_site(exclusive=True) as (site, root, _), runtime.hold_local_source(site) as identity,
          hold_profile(runtime) as (control, _, profile, file_id), site.transaction_guard()):
        if identity != profile or file_id != runtime._local_profile_id:
            raise PermissionError("Heartbeat recovery local source provenance changed")
        cursor = None
        while True:
            candidates, cursor = read_pending_heartbeat_recovery_page(
                site, source_id=identity.source_id, generation_id=identity.generation_id, before_session_id=cursor,
            )
            windows = _read_writer_windows(runtime, root, control, identity, candidates) if prior_writer and candidates else {}
            for candidate in candidates:
                try:
                    if prior_writer is None:
                        outcome = _recover_slot(runtime, site, root, control, identity, candidate)
                    else:
                        proven = windows.get(candidate[1])
                        if proven is None:
                            unconfirmed += 1
                            continue
                        launch_id, window = proven
                        outcome = _recover_slot(runtime, site, root, control, identity, candidate,
                                                prior_writer=launch_id, window=window)
                        if outcome is None:
                            unconfirmed += 1
                except _ERRORS as exc:
                    if _is_sqlite_busy(exc):
                        # Contention leaves this candidate pending for the next runtime.
                        unconfirmed += 1
                        continue
                    if prior_writer is not None:
                        # A damaged or unbound window can still own evidence.
                        # Keep its Tasks available for a later exact recovery.
                        unconfirmed += 1
                        continue
                    session_id, task_id, device, address, role = candidate
                    admission = CollectionAdmission(
                        site.site_id, task_id, session_id, "HEARTBEAT", identity.source_id,
                        identity.generation_id, device, address, role,
                    )
                    try:
                        finish_collection_task(
                            site, admission, outcome="DRAIN_UNCONFIRMED",
                            error_code="RESTART_RECOVERY_UNCONFIRMED",
                        )
                    except _ERRORS:
                        pass
                    unconfirmed += 1
                else:
                    if outcome == "DRAIN_UNCONFIRMED":
                        unconfirmed += 1
                    elif outcome is not None:
                        recovered += 1
            if cursor is None:
                break
    return recovered, unconfirmed
