"""Decode the fixed operator's pre-admitted one-shot Quick Ping grant."""

from contextlib import contextmanager

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, TrustedQuickPingApproval, TrustedQuickPingDispatchApproval,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    TrustedQuickPingCompletedReadApproval, TrustedQuickPingFactsApproval, read_approved_quick_ping_raw,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import TrustedQuickPingRawSlot
from netconsole.backend.v2_persistent_quick_ping_history import (
    TrustedQuickPingPriorRunApproval, read_prior_quick_ping_history,
)
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_quick_ping_admission import AdmittedQuickPing, QuickPingAdmission
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection
from netconsole.storage.v2_host_operator_approval import _hold_product_grant, _read_product_grant


_FILE_FIELDS = ("static_file_id", "guard_file_id", "tasks_file_id", "history_file_id", "raw_directory_id")
_REQUEST_FIELDS = ("admission_id", "source_id", "generation_id", "device_id", "address_id")
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    *_FILE_FIELDS, *_REQUEST_FIELDS, "task_id", "session_id", "role", "approved_address", "slots",
}


def read_product_quick_ping_approval(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str,
) -> tuple[TrustedQuickPingFactsApproval, TrustedLiveStaticCatalogEnrollment]:
    """Read, never create, a grant for pre-provisioned Tasks/History/Raw.

    Files, admission, and current device/address binding are independently
    rechecked by the existing runtime before native process ownership.
    """
    grant = _read_product_grant(
        selection, receipt, filename="product-quick-ping-approval.json",
        kind="netconsole-v2-product-quick-ping-approval", fields=_FIELDS,
    )
    enrollment = TrustedV2CatalogEnrollment(
        receipt.root, receipt.site_id, receipt.ready_marker_sha256,
        receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
    )
    live_catalog = TrustedLiveStaticCatalogEnrollment(enrollment, grant["static_file_id"])
    reservation = ApprovedV2CollectorReservation(enrollment, grant["guard_file_id"])
    request = QuickPingAdmission(
        receipt.site_id, *(decode_id(grant[key]) for key in _REQUEST_FIELDS), grant["role"],
    )
    admitted = AdmittedQuickPing(
        receipt.site_id, request.admission_id, decode_id(grant["task_id"]), decode_id(grant["session_id"]),
    )
    start = TrustedQuickPingDispatchApproval(
        TrustedQuickPingApproval(reservation, grant["tasks_file_id"], request), admitted, grant["approved_address"],
    )
    slots = grant["slots"]
    if type(slots) is not list or not 4 <= len(slots) <= 8 or any(
        type(pair) is not list or len(pair) != 2 for pair in slots
    ):
        raise ValueError("product Quick Ping requires fixed Raw/receipt slots")
    approved_slots = tuple(
        TrustedQuickPingRawSlot(start, sequence, grant["raw_directory_id"], *pair)
        for sequence, pair in enumerate(slots, 1)
    )
    approval = TrustedQuickPingFactsApproval(start, launch_id, grant["history_file_id"], approved_slots)
    file_ids = (
        *(grant[key] for key in _FILE_FIELDS),
        *(identity for slot in approved_slots for identity in (slot.raw_file_id, slot.receipt_file_id)),
    )
    if len(set(file_ids)) != len(file_ids):
        raise ValueError("product Quick Ping approval contains aliased native objects")
    return approval, live_catalog


_HISTORY_FILENAME = "product-quick-ping-history-approval.json"
_HISTORY_KIND = "netconsole-v2-product-quick-ping-history-approval"
_HISTORY_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "guard_file_id", "static_file_id", "tasks_file_id", "history_file_id",
    *_REQUEST_FIELDS, "task_id", "session_id", "role", "prior_launch_id", "expected_facts_sha256",
}


def _decode_completed_quick_ping_approval(
    receipt: ApprovedCatalogReceipt, grant: dict,
) -> TrustedQuickPingCompletedReadApproval:
    if grant["static_snapshot_sha256"] != receipt.static_snapshot_sha256:
        raise ValueError("history intent does not match enrolled Static snapshot")
    enrollment = TrustedV2CatalogEnrollment(
        receipt.root, receipt.site_id, receipt.ready_marker_sha256,
        receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
    )
    request = QuickPingAdmission(
        receipt.site_id, *(decode_id(grant[key]) for key in _REQUEST_FIELDS), grant["role"],
    )
    admitted = AdmittedQuickPing(
        receipt.site_id, request.admission_id, decode_id(grant["task_id"]), decode_id(grant["session_id"]),
    )
    return TrustedQuickPingCompletedReadApproval(
        reservation=ApprovedV2CollectorReservation(enrollment, grant["guard_file_id"]),
        static_file_id=grant["static_file_id"], tasks_file_id=grant["tasks_file_id"],
        history_file_id=grant["history_file_id"], request=request, admitted=admitted,
        prior_launch_id=grant["prior_launch_id"], expected_facts_sha256=grant["expected_facts_sha256"],
    )


@contextmanager
def _hold_product_quick_ping_history_approval(selection, receipt, current_launch_id):
    # A different fixed record and kind prevent a live dispatch grant from
    # being repurposed as authority to disclose a completed prior launch.
    try:
        with _hold_product_grant(
            selection, receipt, filename=_HISTORY_FILENAME,
            kind=_HISTORY_KIND, fields=_HISTORY_FIELDS,
        ) as (grant, _control):
            try:
                completed = _decode_completed_quick_ping_approval(receipt, grant)
                approval = TrustedQuickPingPriorRunApproval(current_launch_id, completed)
            except (TypeError, ValueError):
                raise PermissionError("protected Quick Ping History intent is invalid") from None
            yield approval
    except FileNotFoundError:
        raise PermissionError("protected Quick Ping History intent is absent") from None


def read_product_prior_quick_ping_history(
    selection: ApprovedCatalogSelection,
    receipt: ApprovedCatalogReceipt,
    enrollment: TrustedV2CatalogEnrollment,
    *,
    current_launch_id: str,
    prior_launch_id: str,
    task_id: int,
    session_id: int,
    include_target: bool = False,
):
    """Read one prior run using a fresh protected Host intent, never a dispatch grant.

    The native profile and fixed file handles remain pinned through History
    verification. No renderer-supplied path or prior-run approval can enter here.
    """
    with _hold_product_quick_ping_history_approval(selection, receipt, current_launch_id) as approval:
        return read_prior_quick_ping_history(
            enrollment, current_launch_id=current_launch_id, prior_launch_id=prior_launch_id,
            task_id=task_id, session_id=session_id, read_host_approval=lambda: approval, include_target=include_target,
        )


def read_product_prior_quick_ping_raw(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, enrollment: TrustedV2CatalogEnrollment,
    *, current_launch_id: str, prior_launch_id: str | None = None, task_id: int, session_id: int,
    probe_sequence: int, receipt_sha256: str,
) -> bytes:
    """Read one probe under the same independently approved prior-run intent."""
    with _hold_product_quick_ping_history_approval(selection, receipt, current_launch_id) as approval:
        selected_prior_launch = approval.completed.prior_launch_id
        if prior_launch_id is not None and prior_launch_id != selected_prior_launch:
            raise PermissionError("Quick Ping prior-run approval changed")
        read_prior_quick_ping_history(
            enrollment, current_launch_id=current_launch_id, prior_launch_id=selected_prior_launch,
            task_id=task_id, session_id=session_id, read_host_approval=lambda: approval,
        )
        return read_approved_quick_ping_raw(approval.completed, probe_sequence, receipt_sha256)
