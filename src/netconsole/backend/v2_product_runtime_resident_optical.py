"""Verify the original Trackside optical round before renewal or revocation."""

from contextlib import ExitStack
from hashlib import sha256

from netconsole.application.rail_transit.v2_persistent_ac_resources import _native_capture_from_receipt
from netconsole.application.rail_transit.v2_persistent_fit_ap_optical import _read_verified_native_optical_pair
from netconsole.backend.v2_product_trackside_optical_recovery import _pin_raw_pair
from netconsole.core.v2_unattended_plan_contract import OPTICAL_PLAN_FIELD
from netconsole.repositories.v2_parent_child_journal import (
    ParentChildIdentity, read_parent_children, read_parent_journal, read_resident_optical_cycle,
)
from netconsole.repositories.v2_persistent_collection_tasks import (
    CollectionAdmission, read_collection_history_task, read_collection_task, read_exact_persisted_task_raw_evidence,
)

TERMINAL_PARENTS = frozenset({"SUCCEEDED", "PARTIAL", "FAILED", "CANCELLED"})
_TASK_STATES = {"OBSERVED": "COMPLETED", "RAW_ONLY": "RAW_ONLY", "FAILED": "FAILED", "CANCELLED": "CANCELLED"}
_OPERATIONS = {"AC_RESOURCES": "AC_FIT_AP_RESOURCES", "FIT_AP_OPTICAL": "FIT_AP_OPTICAL"}


def require_resident_optical_terminal(runtime, site, root, owner, *, activation_sha256):
    origin, latest = read_resident_optical_cycle(site, owner["optical_cycle_id"])
    if owner["action"] in {"START_PENDING", "RECOVERY_CLAIM"}:
        if latest is not None or origin is not None and (
            origin[0], origin[2], origin[3], origin[4]
        ) != (owner["launch_id"], owner["source_id"], owner["generation_id"], 0):
            raise PermissionError("pending optical cycle already owns a round")
        return
    expected = (owner["launch_id"], activation_sha256, owner["source_id"], owner["generation_id"])
    if owner["action"] != "ACTIVE" or origin is None or origin[:4] != expected:
        raise PermissionError("resident optical cycle lacks its original activation")
    if latest is None:
        return
    binding, parent_id = latest
    if (binding.launch_id, binding.activation_sha256, binding.source_id, binding.generation_id) != expected:
        raise PermissionError("resident optical round differs from its activation")
    parent = read_parent_journal(site, parent_id)
    if (parent.operation, parent.idempotency_key) != ("FIT_AP_OPTICAL_PARENT", binding.idempotency_key) or (
        parent.aggregate_state not in TERMINAL_PARENTS or parent.created_at_ns < owner["created_at_ns"]
    ):
        raise PermissionError("resident optical parent has not confirmed its original drain")
    targets = owner["plan"][OPTICAL_PLAN_FIELD]
    children = read_parent_children(site, parent_id)
    scope = parent.restore_scope()
    originals = {item.device_id: item for item in scope.targets}
    expected_optical = set()
    expected_ac = {}
    endpoint_by_identity = {}
    for row in targets:
        ap, ap_address, ac, ac_address, role = (row[key] for key in (
            "device_id", "address_id", "ac_id", "ac_address_id", "role",
        ))
        frozen = originals.get(str(ap))
        if (frozen is None or (frozen.kind, frozen.ac_id, frozen.ac_state) != ("fit_ap", str(ac), "ready")
                or tuple((item.address_id, item.role, item.address) for item in frozen.addresses)
                != ((str(ap_address), role, row["address"]),)):
            raise PermissionError("resident optical frozen AP differs from the admitted endpoint")
        optical = ParentChildIdentity("FIT_AP_OPTICAL", ap, ap, ac, ap_address, role)
        expected_optical.add(optical)
        expected_ac.setdefault((ac, ac_address, role), set()).add(ap)
        endpoint_by_identity[("FIT_AP_OPTICAL", ap, ap_address)] = row["address"]
        endpoint_by_identity[("AC_RESOURCES", ac, ac_address)] = row["ac_address"]
    for child in children:
        identity = child.identity
        if identity.child_kind == "FIT_AP_OPTICAL" and identity in expected_optical:
            expected_optical.remove(identity)
        elif (identity.child_kind != "AC_RESOURCES" or identity.resource_id is not None
              or identity.scope_target_id not in expected_ac.pop((identity.target_id, identity.address_id,
                                                                   identity.address_role), ())):
            raise PermissionError("resident optical parent contains an unexpected child")
        _require_terminal_child(runtime, site, root, binding, child, endpoint_by_identity[
            identity.child_kind, identity.target_id, identity.address_id,
        ])
    if expected_ac or expected_optical:
        raise PermissionError("resident optical parent is missing one or more admitted children")


def _require_terminal_child(runtime, site, root, binding, child, address):
    attempt = child.latest_attempt
    if attempt is None and child.state in {"FAILED", "CANCELLED"}:
        return
    if (attempt is None or child.state not in _TASK_STATES or child.state != attempt.outcome
            or (attempt.source_id, attempt.generation_id) != (binding.source_id, binding.generation_id)):
        raise PermissionError("resident optical child did not confirm terminal owner evidence")
    identity = child.identity
    admission = CollectionAdmission(
        site.site_id, attempt.owner_task_id, attempt.owner_session_id, _OPERATIONS[identity.child_kind],
        binding.source_id, binding.generation_id, identity.target_id, identity.address_id, identity.address_role,
    )
    task = read_collection_task(site, admission.task_id)
    item = read_collection_history_task(site, admission.task_id)
    if (task is None or item is None or
            (task.session_id, task.operation, task.state, task.outcome, task.fact_count, task.raw_receipt_sha256)
            != (admission.session_id, admission.operation, _TASK_STATES[child.state], child.state,
                attempt.fact_count, attempt.raw_receipt_sha256) or
            CollectionAdmission(item.site_id, item.task_id, item.session_id, item.operation, item.source_id,
                                item.generation_id, item.device_id, item.address_id, item.role) != admission or
            (item.outcome, item.fact_count, item.raw_receipt_sha256)
            != (child.state, attempt.fact_count, attempt.raw_receipt_sha256)):
        raise PermissionError("resident optical child Task, Session and History differ")
    with ExitStack() as held:
        files = _pin_raw_pair(runtime, site, root, held, admission)
        if item.raw_receipt_sha256 is None:
            if child.state not in {"FAILED", "CANCELLED"} or attempt.receipt_refs or any(
                size for _, _, size in files.values()
            ):
                raise PermissionError("resident optical child lacks its original Raw index")
            return
        if set(files) != {"1.raw", "1.receipt"}:
            raise PermissionError("resident optical child lacks its native Raw pair")
        raw, receipt = files["1.raw"], files["1.receipt"]
        if (raw[1], receipt[1], item.raw_locator) != (
            item.raw_file_id, item.receipt_file_id, f"{item.operation.lower()}/session-{item.session_id}/1.raw",
        ):
            raise PermissionError("resident optical child Raw file identity changed")
        indexed, payload, encoded = read_exact_persisted_task_raw_evidence(
            site, item.task_id, item.session_id, item.raw_receipt_sha256,
        )
        if indexed != item or (payload, encoded) != tuple(
            root.api.read_snapshot(handle, length) for handle, _, length in (raw, receipt)
        ) or attempt.receipt_refs != (
            {"kind": "raw_payload", "id": raw[1], "sha256": sha256(payload).hexdigest()},
            {"kind": "raw_receipt", "id": receipt[1], "sha256": sha256(encoded).hexdigest()},
        ):
            raise PermissionError("resident optical child Raw differs from its original receipt")
        if item.operation == "FIT_AP_OPTICAL":
            target, observed_address, _, _, _ = _read_verified_native_optical_pair(site, root, item)
            if (target.ac_id, observed_address) != (identity.resource_id, address):
                raise PermissionError("resident optical Raw differs from the original AP endpoint")
        else:
            capture = _native_capture_from_receipt(item, payload, encoded)
            if capture is None or capture.approved_address != address:
                raise PermissionError("resident optical Raw differs from the original AC endpoint")
