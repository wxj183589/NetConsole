"""Settle ordinary Quick Ping claims from an exactly retired writer."""

from contextlib import ExitStack, closing
from dataclasses import asdict
from hashlib import sha256
from ipaddress import ip_address
import json
from os import scandir
import re
from sqlite3 import DatabaseError

from netconsole.application.rail_transit.v2_persistent_history_index import _require_enrolled_history_target
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import (
    TrustedQuickPingRawSlot, _MAX_RECEIPT, _MAX_SEQUENCE, canonical_quick_ping_receipt,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_local_source import hold_profile
from netconsole.backend.v2_product_runtime_heartbeat import _write_proof
from netconsole.core.ping.fping_v5_runner import FPING_OUTPUT_LIMIT
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_integer_foundation import (
    _quick_ping_runtime_origin_schema_ready, _verify_collection_schema, _verify_formal_quick_ping_schema,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, finish_collection_task, read_collection_history_task, validate_collection_history_tasks_binding,
)
from netconsole.repositories.v2_persistent_quick_ping_admission import (
    AdmittedQuickPing, QuickPingAdmission, _abandon_preparation_under_held_pins, _exact_task_state,
    _require_runtime_preparation_scope,
    read_exact_quick_ping_task_state, read_runtime_quick_ping_preparation_page,
)
from netconsole.repositories.v2_persistent_quick_ping_facts import _has_completion_evidence
from netconsole.storage.v2_catalog_operator_receipt import _hex


def _proof_scope(runtime, identity, launch):
    p = runtime.pins
    return dict(schema=1, launch_id=launch, tasks_file_id=p.tasks_file_id, history_file_id=p.history_file_id,
                raw_layer_id=p.raw_layer_id, source_profile_file_id=runtime._local_profile_id,
                site_id=runtime.enrollment.site_id, source_id=identity.source_id, generation_id=identity.generation_id)


def _protected_ids(runtime, control):
    p = runtime.pins
    return {control.file_id, runtime._local_profile_id, p.reservation.guard_file_id, p.static_file_id,
            p.dynamic_file_id, p.tasks_file_id, p.history_file_id, p.raw_layer_id,
            runtime.enrollment.approved_root_file_id}


def _origin_name(site_id, launch, task_id, session_id):
    return f"quick-ping-runtime-site-{site_id}-launch-{launch}-task-{task_id}-session-{session_id}-origin.proof"


def retain_runtime_quick_ping_origin(runtime, start, slots):
    """Bind the original admitted Task and Raw allocation before dispatch is exposed."""
    admitted, request = start.approved_admission, start.scope.approved_request
    if (not 4 <= len(slots) <= _MAX_SEQUENCE or any(type(slot) is not TrustedQuickPingRawSlot or slot.start != start
            for slot in slots) or [slot.sequence for slot in slots] != list(range(1, len(slots) + 1))
            or len({slot.directory_id for slot in slots}) != 1):
        raise ValueError("Quick Ping origin requires the complete original Raw allocation")
    with hold_profile(runtime) as (control, _, identity, file_id):
        if identity is None or file_id != runtime._local_profile_id or (request.source_id, request.generation_id) != (
            identity.source_id, identity.generation_id,
        ):
            raise PermissionError("Quick Ping origin source differs from the admitted task")
        values = {
            **_proof_scope(runtime, identity, runtime.launch_id), "kind": "netconsole-v2-quick-ping-runtime-origin",
            "admitted": asdict(admitted), "target": asdict(request), "address": start.approved_address,
            "directory_id": slots[0].directory_id,
            "slots": [[slot.raw_file_id, slot.receipt_file_id] for slot in slots],
        }
        forbidden = _protected_ids(runtime, control) | {slots[0].directory_id} | {
            value for slot in slots for value in (slot.raw_file_id, slot.receipt_file_id)
        }
        path = control.canonical_root / _origin_name(admitted.site_id, runtime.launch_id, admitted.task_id, admitted.session_id)
        _write_proof(control, path, values, forbidden)


def _read_origin(runtime, control, path, held, identity, launch, task, session):
    handle, proof_id = _pin_raw_object(control, path, held)
    data = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
    record = json.loads(data)
    scope = _proof_scope(runtime, identity, launch)
    extra = {"kind", "admitted", "target", "address", "directory_id", "slots"}
    if (type(record) is not dict or record.keys() != scope.keys() | extra
            or record["kind"] != "netconsole-v2-quick-ping-runtime-origin"
            or json.dumps(record, sort_keys=True, separators=(",", ":")).encode() != data
            or any(type(record[key]) is not type(expected) or record[key] != expected for key, expected in scope.items())
            or type(record["admitted"]) is not dict or type(record["target"]) is not dict):
        raise PermissionError("Quick Ping origin differs from the recovered writer scope")
    admitted = AdmittedQuickPing(**record["admitted"])
    target = QuickPingAdmission(**record["target"])
    address = record["address"]
    slots = record["slots"]
    if ((admitted.site_id, admitted.task_id, admitted.session_id) != (scope["site_id"], task, session)
            or (target.site_id, target.admission_id, target.source_id, target.generation_id) != (
                admitted.site_id, admitted.admission_id, identity.source_id, identity.generation_id,
            ) or type(address) is not str or str(ip_address(address)) != address
            or type(slots) is not list or not 4 <= len(slots) <= _MAX_SEQUENCE
            or any(type(pair) is not list or len(pair) != 2 for pair in slots)):
        raise PermissionError("Quick Ping origin differs from the original Task and Session")
    objects = (proof_id, record["directory_id"], *(value for pair in slots for value in pair))
    if (any(not _hex(value, 32) for value in objects) or len(set(objects)) != len(objects)
            or set(objects) & _protected_ids(runtime, control)):
        raise PermissionError("Quick Ping origin objects alias protected data")
    return record, admitted, target, sha256(data).hexdigest(), objects


def _verified_probe_receipts(site, root, held, record, admitted, target, *, selected_sequence=None):
    capture = site.directory / "raw" / "quick_ping"
    _pin_raw_object(root, capture, held, directory=True)
    directory = capture / f"task-{admitted.task_id}-session-{admitted.session_id}"
    if _pin_raw_object(root, directory, held, directory=True)[1] != record["directory_id"]:
        raise PermissionError("Quick Ping interrupted Raw directory changed")
    receipts, received_times, empty, selected = [], [], False, None
    for sequence, pair in enumerate(record["slots"], 1):
        raw, raw_id = _pin_raw_object(root, directory / f"{sequence}.raw", held)
        receipt, receipt_id = _pin_raw_object(root, directory / f"{sequence}.receipt", held)
        if [raw_id, receipt_id] != pair:
            raise PermissionError("Quick Ping interrupted Raw pair changed")
        raw_size = root.api.snapshot_length(raw, FPING_OUTPUT_LIMIT)
        receipt_size = root.api.snapshot_length(receipt, _MAX_RECEIPT)
        if not raw_size and not receipt_size:
            empty = True
            continue
        if empty or not raw_size or not receipt_size:
            raise PermissionError("Quick Ping has an unconfirmed Raw tail")
        body = root.api.read_snapshot(receipt, receipt_size)
        fields = json.loads(body)
        if type(fields) is not dict:
            raise ValueError("Quick Ping original receipt metadata is invalid")
        payload = root.api.read_snapshot(raw, raw_size)
        canonical, seal = canonical_quick_ping_receipt(sequence, admitted, target, record["address"], payload,
                                                     fields.get("received_at"), fields.get("timeout_ms"))
        if canonical != body:
            raise PermissionError("Quick Ping receipt differs from its original probe")
        receipts.append(asdict(seal))
        received_times.append(fields["received_at"])
        if sequence == selected_sequence:
            selected = payload
    return receipts, selected, received_times


def _interrupted_proof(runtime, identity, launch, task, session, origin_digest, receipts):
    return {**_proof_scope(runtime, identity, launch), "kind": "netconsole-v2-quick-ping-interrupted",
            "task_id": task, "session_id": session, "origin_sha256": origin_digest, "receipts": receipts}


def _interrupted_path(origin_path):
    return origin_path.with_name(origin_path.name.removesuffix("origin.proof") + "interrupted.proof")


def _settle_origin(runtime, site, root, control, path, identity, launch, task, session):
    with ExitStack() as held:
        record, admitted, target, digest, objects = _read_origin(runtime, control, path, held, identity, launch, task, session)
        state = read_exact_quick_ping_task_state(site, target, admitted)
        if state not in ("ADMITTED", "DISPATCH_CLAIMED"):
            return False
        if launch != runtime.recovered_writer_launch_id:
            # These handoffs postdate the durable Tasks origin. Older primary
            # recovery can still have a valid CONTROL origin without that row.
            with closing(site._open("tasks")) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN")
                _require_runtime_preparation_scope(db, target, admitted, launch)
        with closing(site._open("history")) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            # Once Facts exist, only the positive normal-completion recovery may
            # advance this Task. An invalid completion is still real evidence.
            if (not _has_completion_evidence(db) or
                    db.execute("SELECT 1 FROM quick_ping_completion_evidence WHERE session_id=?", (session,)).fetchone() or
                    db.execute("SELECT 1 FROM quick_ping_facts WHERE session_id=?", (session,)).fetchone()):
                raise PermissionError("Quick Ping has existing or unconfirmed completion evidence")
        receipts, _, _ = _verified_probe_receipts(site, root, held, record, admitted, target)
        if state == "ADMITTED" and receipts:
            raise PermissionError("An unclaimed Quick Ping already contains probe evidence")
        interrupted_path = _interrupted_path(path)
        proof = _interrupted_proof(runtime, identity, launch, task, session, digest, receipts)
        forbidden = _protected_ids(runtime, control) | set(objects)
        try:
            _write_proof(control, interrupted_path, proof, forbidden)
        except FileExistsError:
            handle, proof_id = _pin_raw_object(control, interrupted_path, held)
            saved = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
            if proof_id in forbidden or saved != json.dumps(proof, sort_keys=True, separators=(",", ":")).encode():
                raise PermissionError("Quick Ping interrupted proof differs from original Raw") from None
        admission = CollectionAdmission(admitted.site_id, task, session, "QUICK_PING", target.source_id,
                                        target.generation_id, target.device_id, target.address_id, target.role)
        finish_collection_task(site, admission, outcome="CANCELLED", error_code="QUICK_PING_WRITER_INTERRUPTED")
        return True


def _evidence_path_exists(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _require_preparation_without_history(site, task, session, held):
    db = held.enter_context(closing(site._open("history")))
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("BEGIN")
    _verify_formal_quick_ping_schema(db, "history")
    _verify_collection_schema(db, "history")
    if not _has_completion_evidence(db) or any(
        db.execute(f"SELECT 1 FROM {table} WHERE task_id=? OR session_id=? LIMIT 1", (task, session)).fetchone()
        for table in ("quick_ping_completion_evidence", "quick_ping_facts", "collection_history_index")
    ):
        raise PermissionError("Quick Ping preparation has existing or unconfirmed History evidence")


def _require_preparation_without_raw(site, root, origin_path, task, session, held):
    _require_preparation_without_history(site, task, session, held)
    capture = site.directory / "raw" / "quick_ping"
    try:
        _pin_raw_object(root, capture, held, directory=True)
    except FileNotFoundError:
        pass
    if _evidence_path_exists(capture / f"task-{task}-session-{session}"):
        raise PermissionError("Quick Ping preparation already has a Raw allocation")
    if _evidence_path_exists(origin_path) or _evidence_path_exists(_interrupted_path(origin_path)):
        raise PermissionError("Quick Ping preparation already has CONTROL evidence")


def _settle_preparation_without_raw(site, root, origin_path, identity, launch, row):
    task, session, admission_id, source_id, generation_id, device_id, address_id, role = row
    admitted = AdmittedQuickPing(site.site_id, admission_id, task, session)
    target = QuickPingAdmission(site.site_id, admission_id, source_id, generation_id, device_id, address_id, role)
    if (source_id, generation_id) != (identity.source_id, identity.generation_id):
        raise PermissionError("Quick Ping preparation differs from the recovered collector source")
    with ExitStack() as held:
        _require_preparation_without_raw(site, root, origin_path, task, session, held)
        return _abandon_preparation_under_held_pins(site, target, admitted, recovered_launch_id=launch)


def recover_verified_writer_quick_ping(runtime):
    """Settle the original Tasks of exited writers verified by this startup."""
    prior = getattr(runtime, "recovered_writer_launch_id", None)
    if prior is None:
        return 0, 0
    if not _hex(prior, 32) or prior in {runtime.launch_id, "0" * 32}:
        raise PermissionError("Quick Ping requires a distinct proven prior writer")
    writers = (prior, *sorted(runtime._intermediate_writer_launch_ids))
    site_id = runtime.enrollment.site_id
    pattern = re.compile(rf"quick-ping-runtime-site-{site_id}-launch-([0-9a-f]{{32}})-task-([1-9][0-9]{{0,18}})-"
                         r"session-([1-9][0-9]{0,18})-origin[.]proof")
    confirmed = unconfirmed = 0
    with (runtime.hold_site(exclusive=True) as (site, root, _), runtime.hold_local_source(site) as identity,
          hold_profile(runtime) as (control, _, local, file_id), site.transaction_guard(), scandir(control.canonical_root) as entries):
        if identity != local or file_id != runtime._local_profile_id:
            raise PermissionError("Quick Ping recovery source provenance changed")
        for entry in entries:
            match = pattern.fullmatch(entry.name)
            if match is None or match[1] not in writers:
                continue
            try:
                writer, task_id, session_id = match.groups()
                task, session = require_id(int(task_id)), require_id(int(session_id))
                confirmed += _settle_origin(runtime, site, root, control, control.canonical_root / entry.name,
                                            identity, writer, task, session)
            except (DatabaseError, OSError, RuntimeError, TypeError, ValueError):
                unconfirmed += 1

        for writer in writers:
            after_task = 0
            while page := read_runtime_quick_ping_preparation_page(site, writer, after_task):
                after_task = page[-1][0]
                for row in page:
                    task, session = row[:2]
                    path = control.canonical_root / _origin_name(site_id, writer, task, session)
                    try:
                        if not _evidence_path_exists(path):
                            confirmed += _settle_preparation_without_raw(site, root, path, identity, writer, row)
                    except (DatabaseError, OSError, RuntimeError, TypeError, ValueError):
                        unconfirmed += 1
    return confirmed, unconfirmed


def _read_interrupted_quick_ping(runtime, site, control, held, identity, launch, task, session):
    if launch == runtime.launch_id or not _hex(launch, 32):
        raise PermissionError("Quick Ping interruption requires the original retired launch")
    path = control.canonical_root / _origin_name(site.site_id, launch, task, session)
    try:
        handle, file_id = _pin_raw_object(control, _interrupted_path(path), held)
    except FileNotFoundError:
        return None
    record, admitted, target, digest, objects = _read_origin(runtime, control, path, held, identity, launch, task, session)
    body = control.api.read_snapshot(handle, control.api.snapshot_length(handle, 4096))
    proof = json.loads(body)
    receipts = proof.get("receipts") if type(proof) is dict else None
    expected = _interrupted_proof(runtime, identity, launch, task, session, digest, receipts)
    if (file_id in _protected_ids(runtime, control) | set(objects)
            or body != json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()
            or type(receipts) is not list or len(receipts) > len(record["slots"])):
        raise PermissionError("Quick Ping retirement evidence differs from the original origin")
    for sequence, receipt in enumerate(receipts, 1):
        if (type(receipt) is not dict or receipt.keys() != {"sequence", "size", "raw_sha256", "receipt_sha256"}
                or type(receipt["sequence"]) is not int or receipt["sequence"] != sequence
                or type(receipt["size"]) is not int or not 1 <= receipt["size"] <= FPING_OUTPUT_LIMIT
                or not _hex(receipt["raw_sha256"], 64) or not _hex(receipt["receipt_sha256"], 64)):
            raise PermissionError("Quick Ping interruption contains invalid probe receipts")
    index = read_collection_history_task(site, task)
    if (read_exact_quick_ping_task_state(site, target, admitted) != "CANCELLED"
            or index is None or (index.session_id, index.operation, index.outcome, index.fact_count) != (
                session, "QUICK_PING", "CANCELLED", None,
            ) or (index.source_id, index.generation_id, index.device_id, index.address_id, index.role) != (
                target.source_id, target.generation_id, target.device_id, target.address_id, target.role,
            )):
        raise PermissionError("Quick Ping interruption differs from original Tasks and History")
    return record, admitted, target, receipts


def _require_no_orphaned_quick_ping_origins(runtime, site, control, identity, db, launch, targets, origins_ready):
    if origins_ready:
        orphans = db.execute(
            """SELECT a.device_id,a.address_id,s.source_id,s.generation_id
               FROM quick_ping_runtime_origins o
               LEFT JOIN sessions s ON s.session_id=o.session_id AND s.task_id=o.task_id
               LEFT JOIN quick_ping_admissions a ON a.session_id=o.session_id
               LEFT JOIN collection_admissions c
                 ON c.task_id=o.task_id AND c.session_id=o.session_id AND c.operation='QUICK_PING'
                 AND c.source_id=s.source_id AND c.generation_id=s.generation_id
                 AND c.device_id=a.device_id AND c.address_id=a.address_id AND c.role=a.role
               WHERE o.launch_id=? AND c.task_id IS NULL""",
            (launch,),
        )
        for device, address, source, generation in orphans:
            # Only the common admission records the time. Without it a matching
            # origin cannot be excluded from the plan's admission interval.
            if None in (device, address, source, generation) or (
                (device, address) in targets and (source, generation) == (identity.source_id, identity.generation_id)
            ):
                raise PermissionError("retired Quick Ping origin lacks its original collection admission")

    pattern = re.compile(rf"quick-ping-runtime-site-{site.site_id}-launch-{launch}-task-([1-9][0-9]{{0,18}})-"
                         r"session-([1-9][0-9]{0,18})-(?:origin|interrupted)[.]proof")
    with scandir(control.canonical_root) as entries:
        for entry in entries:
            match = pattern.fullmatch(entry.name)
            if match is None:
                continue
            task, session = (require_id(int(value)) for value in match.groups())
            # The admission alone cannot disprove an unmatched protected origin.
            if origins_ready and db.execute(
                """SELECT 1 FROM collection_admissions c JOIN quick_ping_runtime_origins o USING (task_id,session_id)
                   WHERE c.task_id=? AND c.session_id=? AND c.operation='QUICK_PING' AND o.launch_id=?""",
                (task, session, launch),
            ).fetchone():
                continue
            path = control.canonical_root / _origin_name(site.site_id, launch, task, session)
            with ExitStack() as held:
                _, _, target, _, _ = _read_origin(runtime, control, path, held, identity, launch, task, session)
            if (target.device_id, target.address_id) in targets:
                raise PermissionError("retired Quick Ping CONTROL origin lacks its original collection admission")


def require_retired_resident_quick_ping_terminal(runtime, site, root, control, owner, *, admitted_from_ns,
                                                 allow_unadmitted=False):
    """Verify the retired writer's original Quick Ping admissions and terminal evidence."""
    launch = owner["launch_id"]
    if not _hex(launch, 32) or launch == runtime.launch_id or not runtime.is_recovered_writer(launch):
        raise PermissionError("resident Quick Ping requires the exact retired writer")
    _require_retired_resident_quick_ping_evidence(
        runtime, site, root, control, owner, admitted_from_ns=admitted_from_ns, allow_unadmitted=allow_unadmitted,
    )


def _require_retired_resident_quick_ping_evidence(runtime, site, root, control, owner, *, admitted_from_ns,
                                                  allow_unadmitted=False):
    """Check terminal evidence after the caller has verified the exact writer's retirement."""
    from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import read_enrolled_quick_ping_completion

    launch = owner["launch_id"]
    targets = {(row["device_id"], row["address_id"]) for row in owner["plan"]["quick_ping"]}
    seen = set()
    with site.transaction_guard(), runtime.hold_local_source(site) as identity, closing(site._open("tasks")) as db:
        if (identity.source_id, identity.generation_id) != (owner["source_id"], owner["generation_id"]):
            raise PermissionError("retired Quick Ping source generation changed")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        _verify_formal_quick_ping_schema(db, "tasks")
        origins_ready = _quick_ping_runtime_origin_schema_ready(db)
        if not origins_ready and not allow_unadmitted:
            raise PermissionError("retired Quick Ping lacks its original Tasks bindings")
        rows = db.execute(
            """SELECT c.task_id,c.session_id,c.device_id,c.address_id,c.role,t.state,
                      c.completed_at_ns,c.outcome,c.error_code,a.admission_id
               FROM collection_admissions c LEFT JOIN tasks t USING(task_id)
               LEFT JOIN quick_ping_admissions a ON a.session_id=c.session_id
               WHERE c.operation='QUICK_PING' AND c.source_id=? AND c.generation_id=? AND c.admitted_at_ns>=?""",
            (identity.source_id, identity.generation_id, require_id(admitted_from_ns)),
        )
        for task, session, device, address, role, state, completed_at, outcome, error_code, admission_id in rows:
            if (device, address) not in targets:
                continue
            if not origins_ready or db.execute(
                "SELECT session_id,launch_id FROM quick_ping_runtime_origins WHERE task_id=?", (task,),
            ).fetchone() != (session, launch):
                raise PermissionError("retired Quick Ping task differs from the original writer")
            if state == "PREPARATION_ABANDONED":
                if admission_id is None:
                    raise PermissionError("retired Quick Ping preparation lacks its original admission")
                admitted = AdmittedQuickPing(site.site_id, admission_id, task, session)
                target = QuickPingAdmission(site.site_id, admission_id, identity.source_id, identity.generation_id,
                                            device, address, role)
                if _exact_task_state(db, target, admitted) != state:
                    raise PermissionError("retired Quick Ping preparation differs from its original Task binding")
                _require_runtime_preparation_scope(db, target, admitted, launch)
                origin_path = control.canonical_root / _origin_name(site.site_id, launch, task, session)
                with ExitStack() as held:
                    if allow_unadmitted and _evidence_path_exists(origin_path):
                        # A native preflight stop can abandon after reserving the complete empty allocation.
                        _require_preparation_without_history(site, task, session, held)
                        record, prepared, selected, _, _ = _read_origin(
                            runtime, control, origin_path, held, identity, launch, task, session,
                        )
                        if (prepared, selected) != (admitted, target) or _evidence_path_exists(_interrupted_path(origin_path)):
                            raise PermissionError("retired Quick Ping preparation differs from its original allocation")
                        receipts, _, _ = _verified_probe_receipts(site, root, held, record, admitted, target)
                        if receipts:
                            raise PermissionError("retired Quick Ping preparation contains probe evidence")
                    else:
                        _require_preparation_without_raw(site, root, origin_path, task, session, held)
                seen.add((device, address))
                continue
            item = read_collection_history_task(site, task)
            if item is None or (item.session_id, item.operation) != (session, "QUICK_PING"):
                raise PermissionError("retired Quick Ping lacks its terminal History record")
            with ExitStack() as held:
                if state == "COMPLETED":
                    validate_collection_history_tasks_binding(site, (item,))
                    observation, origin = read_enrolled_quick_ping_completion(
                        site, root, held, task_id=task, session_id=session, capture_launch_id=launch, include_origin=True,
                    )
                    target, probes, _ = observation
                    if origin != "NATIVE_CAPTURE" or (item.outcome, item.fact_count) != ("OBSERVED", len(probes)):
                        raise PermissionError("retired Quick Ping completion requires its native capture")
                elif state == "CANCELLED" and allow_unadmitted and error_code is None:
                    _, target, _, _, _ = _read_verified_quick_ping_native_terminal(
                        runtime, site, root, control, held, identity, launch, item, outcome="CANCELLED", error_code=None,
                    )
                elif state == "CANCELLED":
                    if (completed_at, outcome, error_code) != (
                        item.observed_at_ns, "CANCELLED", "QUICK_PING_WRITER_INTERRUPTED",
                    ):
                        raise PermissionError("retired Quick Ping interruption differs from its terminal admission")
                    evidence = _read_interrupted_quick_ping(runtime, site, control, held, identity, launch, task, session)
                    if evidence is None:
                        raise PermissionError("retired Quick Ping lacks its original interruption proof")
                    record, admitted, target, receipts = evidence
                    verified, _, _ = _verified_probe_receipts(site, root, held, record, admitted, target)
                    if verified != receipts:
                        raise PermissionError("retired Quick Ping interruption differs from its verified Raw")
                elif state == "FAILED" and error_code == "QUICK_PING_NATIVE_DEADLINE":
                    _, target, _, _, _ = _read_verified_quick_ping_native_terminal(
                        runtime, site, root, control, held, identity, launch, item, outcome="FAILED", error_code=error_code,
                    )
                else:
                    raise PermissionError("retired Quick Ping lacks a verified terminal Task")
                if (target.source_id, target.generation_id, target.device_id, target.address_id, target.role) != (
                    identity.source_id, identity.generation_id, device, address, role,
                ):
                    raise PermissionError("retired Quick Ping terminal evidence differs from the selected target")
            seen.add((device, address))
        if allow_unadmitted:
            _require_no_orphaned_quick_ping_origins(runtime, site, control, identity, db, launch, targets, origins_ready)
        elif seen != targets:
            raise PermissionError("retired Quick Ping lacks terminal evidence for the complete target selection")


def add_interrupted_quick_ping_receipts(runtime, site, rows):
    """Expose CONTROL receipt metadata for the cancelled Quick Ping rows in this page."""
    candidates = {(str(row["task_id"]), str(row["session_id"])): row for row in rows
                  if row["operation"] == "QUICK_PING" and row["state"] == "CANCELLED"}
    if not candidates:
        return
    pattern = re.compile(rf"quick-ping-runtime-site-{site.site_id}-launch-([a-f0-9]{{32}})-task-"
                         r"([1-9][0-9]{0,18})-session-([1-9][0-9]{0,18})-interrupted.proof")
    try:
        with hold_profile(runtime) as (control, _, identity, file_id):
            if identity is None or file_id != runtime._local_profile_id:
                return
            launches = {}
            with scandir(control.canonical_root) as entries:
                for entry in entries:
                    match = pattern.fullmatch(entry.name)
                    if match is not None and match.groups()[1:] in candidates:
                        launch, task, session = match.groups()
                        key = (task, session)
                        launches[key] = None if key in launches else launch
            for (task, session), launch in launches.items():
                if launch is None:
                    continue
                try:
                    with ExitStack() as held:
                        evidence = _read_interrupted_quick_ping(runtime, site, control, held, identity,
                                                                launch, int(task), int(session))
                    row = candidates[(task, session)]
                    if evidence is not None and evidence[3]:
                        _, _, target, receipts = evidence
                        if (row["source_id"], row["generation_id"], row["device_id"], row["address_id"], row["role"]) != (
                            target.source_id, target.generation_id, target.device_id, target.address_id, target.role,
                        ):
                            continue
                        row["quick_ping_interrupted_raw"] = {
                            "capture_launch_id": launch,
                            "probes": [{"sequence": receipt["sequence"] - 1, "receipt_sha256": receipt["receipt_sha256"]}
                                       for receipt in receipts[:3]],
                        }
                except (DatabaseError, OSError, RuntimeError, TypeError, ValueError):
                    continue
    except (DatabaseError, OSError, RuntimeError, TypeError, ValueError):
        return


def read_interrupted_quick_ping_raw(runtime, site, root, *, launch, task, session, probe_sequence, receipt_sha256):
    """Read one original probe only after verifying the archived pair and its retired prefix."""
    with hold_profile(runtime) as (control, _, identity, file_id), ExitStack() as held:
        if identity is None or file_id != runtime._local_profile_id:
            return None
        evidence = _read_interrupted_quick_ping(runtime, site, control, held, identity, launch, task, session)
        if evidence is None:
            return None
        record, admitted, target, saved = evidence
        if not 0 <= probe_sequence < min(3, len(saved)) or saved[probe_sequence]["receipt_sha256"] != receipt_sha256:
            raise PermissionError("Quick Ping interruption has no matching verified probe receipt")
        receipts, payload, _ = _verified_probe_receipts(site, root, held, record, admitted, target,
                                                        selected_sequence=probe_sequence + 1)
        if receipts != saved or payload is None:
            raise PermissionError("Quick Ping interrupted Raw no longer matches its retired receipts")
        return payload


def add_failed_quick_ping_capture_launches(site, rows):
    """Provide the exact original launch for an on-demand deadline History read."""
    candidates = {row["task_id"]: row for row in rows
                  if (row["operation"], row["state"], row["outcome"]) == ("QUICK_PING", "FAILED", "FAILED")}
    if not candidates:
        return
    placeholders = ",".join("?" for _ in candidates)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        if not _quick_ping_runtime_origin_schema_ready(db):
            return
        origins = db.execute(
            "SELECT o.task_id,o.session_id,o.launch_id FROM quick_ping_runtime_origins o "
            "JOIN collection_admissions c USING(task_id, session_id) "
            "WHERE c.operation='QUICK_PING' AND c.outcome='FAILED' AND c.error_code='QUICK_PING_NATIVE_DEADLINE' "
            f"AND o.task_id IN ({placeholders})", tuple(candidates),
        ).fetchall()
    for task, session, launch in origins:
        row = candidates[task]
        if row["session_id"] == session and _hex(launch, 32):
            row["quick_ping_deadline_capture_launch_id"] = launch


def read_failed_quick_ping_history(runtime, site, root, held, *, launch, task, session,
                                   probe_sequence=None, receipt_sha256=None):
    """Verify a settled deadline against its original runtime origin and Raw slots."""
    item = read_collection_history_task(site, task)
    if item is None or (item.operation, item.outcome) != ("QUICK_PING", "FAILED"):
        return None
    if item.session_id != session or not _hex(launch, 32):
        raise PermissionError("Quick Ping deadline History identity differs")
    with hold_profile(runtime) as (control, _, identity, file_id):
        if (identity is None or identity.state != "COMMITTED" or file_id != runtime._local_profile_id
                or (item.source_id, item.generation_id) != (identity.source_id, identity.generation_id)):
            raise PermissionError("Quick Ping deadline source generation differs")
        address, target, receipts, payload, received_times = _read_verified_quick_ping_native_terminal(
            runtime, site, root, control, held, identity, launch, item, outcome="FAILED", error_code="QUICK_PING_NATIVE_DEADLINE",
            selected_sequence=None if probe_sequence is None else probe_sequence + 1,
        )
    if probe_sequence is not None and (
            not 0 <= probe_sequence < min(3, len(receipts))
            or receipts[probe_sequence]["receipt_sha256"] != receipt_sha256 or payload is None
    ):
        raise PermissionError("Quick Ping deadline has no matching verified Raw receipt")
    raw_receipts = [
        {"sequence": sequence, "received_at": received_times[sequence], "receipt_sha256": receipt["receipt_sha256"]}
        for sequence, receipt in enumerate(receipts[:3])
    ]
    return target, address, raw_receipts, payload


def _read_verified_quick_ping_native_terminal(runtime, site, root, control, held, identity, launch, item, *,
                                              outcome, error_code, selected_sequence=None):
    kind = "deadline" if outcome == "FAILED" else "cancellation"
    if (item.operation, item.outcome) != ("QUICK_PING", outcome) or any(value is not None for value in (
            item.fact_count, item.raw_receipt_sha256, item.raw_file_id, item.receipt_file_id, item.raw_locator,
    )):
        raise PermissionError(f"Quick Ping {kind} History identity differs")
    task, session = item.task_id, item.session_id
    path = control.canonical_root / _origin_name(site.site_id, launch, task, session)
    if outcome == "CANCELLED" and _evidence_path_exists(_interrupted_path(path)):
        raise PermissionError("Quick Ping cancellation conflicts with writer interruption evidence")
    try:
        record, admitted, target, _, _ = _read_origin(runtime, control, path, held, identity, launch, task, session)
    except FileNotFoundError:
        raise PermissionError(f"Quick Ping {kind} capture origin unavailable") from None
    _require_quick_ping_native_terminal_binding(site, item, admitted, target, launch, error_code=error_code, kind=kind)
    _require_enrolled_history_target(site, target.device_id, target.address_id, target.role)
    receipts, payload, received_times = _verified_probe_receipts(
        site, root, held, record, admitted, target, selected_sequence=selected_sequence,
    )
    if outcome == "FAILED" and not receipts:
        raise PermissionError("Quick Ping deadline has no matching verified Raw receipt")
    return record["address"], target, receipts, payload, received_times


def _require_quick_ping_native_terminal_binding(site, item, admitted, target, launch, *, error_code, kind):
    identity = (target.source_id, target.generation_id, target.device_id, target.address_id, target.role)
    if (item.source_id, item.generation_id, item.device_id, item.address_id, item.role) != identity:
        raise PermissionError(f"Quick Ping {kind} History target differs from its origin")
    with site.transaction_guard(), closing(site._open("tasks")) as db, closing(site._open("history")) as history:
        for connection in (db, history):
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("BEGIN")
        _verify_collection_schema(db, "tasks")
        _verify_formal_quick_ping_schema(db, "tasks")
        _verify_formal_quick_ping_schema(history, "history")
        if (not _quick_ping_runtime_origin_schema_ready(db) or db.execute(
            "SELECT session_id,launch_id FROM quick_ping_runtime_origins WHERE task_id=?", (admitted.task_id,),
        ).fetchone() != (admitted.session_id, launch) or db.execute(
            "SELECT session_id FROM sessions WHERE task_id=? LIMIT 2", (admitted.task_id,),
        ).fetchall() != [(admitted.session_id,)] or _exact_task_state(db, target, admitted) != item.outcome):
            raise PermissionError(f"Quick Ping {kind} original Task, Session or launch differs")
        rows = db.execute(
            """SELECT task_id,session_id,operation,source_id,generation_id,device_id,address_id,role,
                      completed_at_ns,outcome,error_code,
                      COALESCE(fact_count,raw_receipt_sha256,raw_file_id,receipt_file_id,raw_locator) IS NULL
               FROM collection_admissions WHERE task_id=? OR session_id=?""", (admitted.task_id, admitted.session_id),
        ).fetchall()
        if rows != [(admitted.task_id, admitted.session_id, "QUICK_PING", *identity,
                     item.observed_at_ns, item.outcome, error_code, 1)]:
            raise PermissionError(f"Quick Ping {kind} Tasks and History terminal records differ")
        if (not _has_completion_evidence(history) or history.execute(
            "SELECT 1 FROM quick_ping_completion_evidence WHERE session_id=? OR task_id=?",
            (admitted.session_id, admitted.task_id),
        ).fetchone() or history.execute(
            "SELECT 1 FROM quick_ping_facts WHERE session_id=? OR task_id=?", (admitted.session_id, admitted.task_id),
        ).fetchone()):
            raise PermissionError(f"Quick Ping {kind} conflicts with completion evidence")
