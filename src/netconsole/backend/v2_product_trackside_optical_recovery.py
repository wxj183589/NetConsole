"""Settle retired Trackside optical owners under the new writer's exclusive fence."""

from contextlib import ExitStack, closing
from hashlib import sha256
import json
from itertools import islice
from logging import getLogger
from sqlite3 import DatabaseError
from time import time_ns

from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.core.v2_integer_identity import require_id
from netconsole.repositories.v2_parent_child_journal import (
    _journal_schema, finish_pending_child, read_parent_children, request_parent_cancel,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, CollectionHistoryItem, confirm_collection_drain, finish_collection_task, read_collection_history_task,
    read_collection_raw_evidence, read_collection_task, read_unfinished_collection_admissions_page,
)


_LOG = getLogger(__name__)
TRACKSIDE_PARENT_OPERATION = "FIT_AP_OPTICAL_PARENT"
_OPERATIONS = {
    "AC_RESOURCES": "AC_FIT_AP_RESOURCES",
    "FIT_AP_OPTICAL": "FIT_AP_OPTICAL",
    "SWITCH_LLDP": "SWITCH_LLDP",
    "SWITCH_PORT_INVENTORY": "SWITCH_PORT_INVENTORY",
}
_OPEN_STATES = {"ADMITTED", "DISPATCH_CLAIMED", "RUNNING"}
_BOUNDS = {"1.raw": 4 * 1024 * 1024, "1.receipt": 4096}


def trackside_ac_parent_members(site, admissions):
    """Hand only exact, current Trackside parent-owned AC admissions to its Owner."""
    if not admissions:
        return set()
    expected = {item.task_id: item for item in admissions}
    placeholders = ",".join("?" for _ in expected)
    with site.transaction_guard(), closing(site._open("tasks")) as db:
        db.execute("BEGIN")
        if not _journal_schema(db):
            return set()
        return {
            task_id for task_id, session_id, source_id, generation_id, device_id, address_id, role in db.execute(
                f"""SELECT a.owner_task_id,a.owner_session_id,a.source_id,a.generation_id,
                           c.target_id,c.address_id,c.address_role
                    FROM parent_child_attempts a JOIN parent_task_journals p USING(parent_task_id)
                    JOIN parent_child_journals c USING(parent_task_id,child_ref)
                    WHERE a.owner_task_id IN ({placeholders}) AND p.site_id=? AND p.operation=?
                      AND c.latest_attempt=a.attempt_number AND c.child_kind='AC_RESOURCES'""",
                (*expected, site.site_id, TRACKSIDE_PARENT_OPERATION),
            ) if expected[task_id] == CollectionAdmission(
                site.site_id, task_id, session_id, "AC_FIT_AP_RESOURCES", source_id, generation_id,
                device_id, address_id, role,
            )
        }


def recover_retired_trackside_owners(runtime, read_parents):
    """Reconcile pre-existing native Tasks before the parent service reads results."""
    predecessor = getattr(runtime, "recovered_writer_launch_id", None)
    if predecessor is None or predecessor == runtime.launch_id:
        return
    with runtime.hold_site() as (site, _, __):
        if not any(read_parents(site)):
            return
    with runtime.hold_site(exclusive=True) as (site, root, _):
        for parent in read_parents(site):
            children = read_parent_children(site, parent.parent_task_id)
            for child in children:
                if child.latest_attempt is None and child.state == "PENDING":
                    if not parent.cancel_intent:
                        # A retired launch cannot dispatch its pending children.
                        parent = request_parent_cancel(site, parent.parent_task_id, expected_revision=parent.revision)
                    parent = finish_pending_child(
                        site, parent.parent_task_id, child.child_ref,
                        expected_revision=parent.revision, outcome="CANCELLED",
                    )
            active = tuple(child for child in children if child.latest_attempt is not None
                           and child.state in {"RUNNING", "DRAIN_UNCONFIRMED"})
            if active:
                with runtime.hold_local_source(site) as local:
                    for child in active:
                        try:
                            _recover_child(runtime, site, root, local, parent, child)
                        except (OSError, RuntimeError, ValueError, TypeError, LookupError, DatabaseError):
                            _LOG.exception("Trackside child recovery unconfirmed task_id=%s", child.latest_attempt.owner_task_id)


def _recover_child(runtime, site, root, local, parent, child):
    attempt = child.latest_attempt
    identity = child.identity
    if (attempt.source_id, attempt.generation_id) != (local.source_id, local.generation_id):
        return
    admission = CollectionAdmission(
        site.site_id, attempt.owner_task_id, attempt.owner_session_id, _OPERATIONS[identity.child_kind],
        attempt.source_id, attempt.generation_id, identity.target_id, identity.address_id, identity.address_role,
    )
    task = read_collection_task(site, admission.task_id)
    if task is None or (task.session_id, task.operation) != (admission.session_id, admission.operation):
        raise PermissionError("Trackside admitted Task and Session differ from the child attempt")
    if task.state == "DRAIN_UNCONFIRMED":
        _confirm_retired_drain(runtime, site, root, admission, attempt)
    elif task.state in _OPEN_STATES:
        exact = read_unfinished_collection_admissions_page(
            site, operation=admission.operation, after_task_id=admission.task_id - 1, limit=1,
        )
        if exact != (admission,) or read_collection_history_task(site, admission.task_id) is not None:
            raise PermissionError("Trackside unfinished Task has conflicting identity or History")
        with ExitStack() as held:
            files = _pin_raw_pair(runtime, site, root, held, admission)
            if any(length for _, _, length in files.values()):
                if task.state != "RUNNING":
                    raise PermissionError("Undispatched Trackside Task has captured data")
                indexed = _verified_interrupted_raw(site, root, parent, identity, admission, files)
                finish_collection_task(
                    site, admission, outcome="RAW_ONLY", error_code="TRACKSIDE_OWNER_PROCESS_EXITED",
                    observed_at_ns=indexed.observed_at_ns, raw_receipt_sha256=indexed.raw_receipt_sha256,
                    raw_file_id=indexed.raw_file_id, receipt_file_id=indexed.receipt_file_id,
                    raw_locator=indexed.raw_locator,
                )
                return
            outcome = "FAILED" if task.state == "RUNNING" else "CANCELLED"
            finish_collection_task(site, admission, outcome=outcome, error_code="TRACKSIDE_OWNER_PROCESS_EXITED")


def _pin_raw_pair(runtime, site, root, held, admission):
    base = site.directory / "raw" / admission.operation.lower()
    folder = base / f"session-{admission.session_id}"
    pins = runtime.pins
    identities = {root.file_id, pins.reservation.guard_file_id, pins.static_file_id, pins.dynamic_file_id,
                  pins.tasks_file_id, pins.history_file_id, pins.raw_layer_id}
    for directory in (base, folder):
        try:
            _, file_id = _pin_raw_object(root, directory, held, directory=True)
        except FileNotFoundError:
            # Tasks admission commits before the Raw directory and slots are provisioned.
            return {}
        if file_id in identities:
            raise PermissionError("Trackside Raw directories alias protected evidence")
        identities.add(file_id)
    names = {path.name for path in islice(folder.iterdir(), len(_BOUNDS) + 1)}
    if not names <= _BOUNDS.keys():
        raise PermissionError("Trackside Raw directory has unexpected files")
    files = {}
    for name in sorted(names):
        handle, file_id = _pin_raw_object(root, folder / name, held)
        if file_id in identities:
            raise PermissionError("Trackside Raw slots alias protected evidence")
        identities.add(file_id)
        files[name] = (handle, file_id, root.api.snapshot_length(handle, _BOUNDS[name]))
    return files


def _verified_interrupted_raw(site, root, parent, identity, admission, files):
    if files.keys() != _BOUNDS.keys() or any(length == 0 for _, _, length in files.values()):
        raise PermissionError("Trackside interrupted Raw pair is incomplete")
    raw, receipt = files["1.raw"], files["1.receipt"]
    payload, encoded = tuple(root.api.read_snapshot(handle, length) for handle, _, length in (raw, receipt))
    metadata = json.loads(encoded)
    if type(metadata) is not dict:
        raise ValueError("Trackside interrupted Raw receipt is invalid")
    stamp = require_id(metadata.get("observed_at_ns"))
    if not parent.created_at_ns <= stamp <= time_ns():
        raise ValueError("Trackside interrupted Raw time lies outside the parent lifecycle")
    operation = admission.operation
    indexed = CollectionHistoryItem(
        admission.task_id, admission.session_id, site.site_id, operation, admission.source_id,
        admission.generation_id, admission.device_id, admission.address_id, admission.role, stamp,
        "RAW_ONLY", None, sha256(encoded).hexdigest(), raw[1], receipt[1],
        f"{operation.lower()}/session-{admission.session_id}/1.raw",
    )
    if operation == "FIT_AP_OPTICAL":
        from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _read_verified_native_optical_pair

        target, _, _, _, _ = _read_verified_native_optical_pair(site, root, indexed)
        if target.ac_id != identity.resource_id:
            raise PermissionError("Trackside interrupted FIT-AP Raw belongs to a different AC")
    elif operation == "AC_FIT_AP_RESOURCES":
        from netconsole.application.rail_transit.v2_persistent_ac_resources import _native_capture_from_receipt

        if _native_capture_from_receipt(indexed, payload, encoded) is None:
            raise PermissionError("Trackside interrupted AC Raw differs from its admission")
    else:
        address = next(
            (address.address for target in parent.restore_scope().targets if target.device_id == str(indexed.device_id)
             for address in target.addresses if (address.address_id, address.role) == (str(indexed.address_id), indexed.role)),
            None,
        )
        if address is None:
            raise PermissionError("Trackside switch address is absent from the original scope")
        _verify_interrupted_switch_pair(site, indexed, address, payload, encoded, metadata)
    return indexed


def _verify_interrupted_switch_pair(site, indexed, address, payload, encoded, metadata):
    if indexed.operation == "SWITCH_LLDP":
        from netconsole.application.rail_transit.v2_integer_trackside_switch import IntegerTracksideSwitchRequest
        from netconsole.application.rail_transit.v2_persistent_switch_lldp import _switch_lldp_receipt

        binding = metadata["request"]["local_device_id"]
        target = IntegerTracksideSwitchRequest(
            site.site_id, indexed.source_id, indexed.generation_id, binding, indexed.device_id,
            indexed.address_id, indexed.role,
        )
        with site.transaction_guard(), closing(site._open("static")) as db:
            if db.execute(
                "SELECT device_id FROM source_device_bindings WHERE source_id=? AND generation_id=? AND local_device_id=?",
                (indexed.source_id, indexed.generation_id, binding),
            ).fetchone() != (indexed.device_id,):
                raise PermissionError("Trackside interrupted LLDP Raw has a different device binding")
        expected = _switch_lldp_receipt(
            target, address, indexed.session_id, payload, indexed.observed_at_ns,
            vendor=metadata.get("vendor", "H3C"),
        )
    else:
        from netconsole.application.rail_transit.v2_persistent_switch_port_capture import _receipt
        from netconsole.application.rail_transit.v2_persistent_switch_ports import (
            IntegerSwitchPortCapture, _capture_commands, _raw_envelope,
        )

        capture = metadata["capture"]
        target = IntegerSwitchPortCapture(
            site.site_id, indexed.source_id, indexed.generation_id, indexed.device_id, indexed.address_id,
            address, vendor=capture.get("vendor", "H3C"),
        )
        commands = json.loads(payload)["commands"]
        outputs = {entry["command"]: entry["output"] for entry in commands}
        if not outputs or tuple(outputs) != _capture_commands(target)[:len(outputs)] or (
            _raw_envelope(target, indexed.observed_at_ns, outputs) != payload
        ):
            raise ValueError("Trackside interrupted switch port Raw envelope differs")
        expected = _receipt(target, indexed.session_id, payload, indexed.observed_at_ns)
    if expected != encoded:
        raise PermissionError("Trackside interrupted switch Raw differs from its exact admission")


def _confirm_retired_drain(runtime, site, root, admission, attempt):
    history = read_collection_history_task(site, admission.task_id)
    if history is None or CollectionAdmission(
        history.site_id, history.task_id, history.session_id, history.operation, history.source_id,
        history.generation_id, history.device_id, history.address_id, history.role,
    ) != admission or history.outcome != "DRAIN_UNCONFIRMED":
        raise PermissionError("Trackside drain lacks exact original History")
    with ExitStack() as held:
        files = _pin_raw_pair(runtime, site, root, held, admission)
        refs = ()
        if history.raw_receipt_sha256 is not None:
            raw, receipt = files["1.raw"], files["1.receipt"]
            if (raw[1], receipt[1], history.raw_locator) != (
                history.raw_file_id, history.receipt_file_id, f"{admission.operation.lower()}/session-{admission.session_id}/1.raw",
            ):
                raise PermissionError("Trackside drain Raw differs from the indexed native slots")
            indexed, payload, encoded = read_collection_raw_evidence(site, admission.task_id)
            if indexed != history or (payload, encoded) != tuple(
                root.api.read_snapshot(handle, length) for handle, _, length in (raw, receipt)
            ):
                raise PermissionError("Trackside drain Raw differs from its durable evidence")
            refs = (
                {"kind": "raw_payload", "id": raw[1], "sha256": sha256(payload).hexdigest()},
                {"kind": "raw_receipt", "id": receipt[1], "sha256": sha256(encoded).hexdigest()},
            )
        elif any(length for _, _, length in files.values()):
            raise PermissionError("Trackside drain contains unindexed Raw")
        if attempt.state == "DRAIN_UNCONFIRMED" and (attempt.raw_receipt_sha256, attempt.receipt_refs) != (
            history.raw_receipt_sha256, refs,
        ):
            raise PermissionError("Trackside drain evidence differs from the original parent attempt")
        # Process death proves the native transport is no longer running. The
        # existing transition retains the original close failure and Raw receipt.
        confirm_collection_drain(site, admission, confirmed_at_ns=time_ns())
