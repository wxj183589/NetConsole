"""Decode the fixed operator's pre-admitted one-shot Quick Ping grant."""

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, TrustedQuickPingApproval, TrustedQuickPingDispatchApproval,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import TrustedQuickPingFactsApproval
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import TrustedQuickPingRawSlot
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_persistent_catalog import TrustedLiveStaticCatalogEnrollment, TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_quick_ping_admission import AdmittedQuickPing, QuickPingAdmission
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection
from netconsole.storage.v2_host_operator_approval import _read_product_grant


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
