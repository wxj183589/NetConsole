"""Consume one fixed operator-provided prior Heartbeat read approval."""

from contextlib import ExitStack, contextmanager

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_persistent_heartbeat import TrustedHeartbeatNativeSlot
from netconsole.backend.v2_persistent_heartbeat_history import (
    TrustedProductHeartbeatHistoryApproval, TrustedProductHeartbeatHistoryReader, _MAX_SLOTS,
)
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation, _hex,
)
from netconsole.storage.v2_host_operator_approval import _hold_product_grant

_FILENAME = "product-heartbeat-history-approval.json"
_KIND = "netconsole-v2-product-heartbeat-history-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "audience_launch_id", "capture_launch_id", "capture_grant_sha256", "capture_slot_count",
    "run_id", "source_id", "generation_id", "device_id", "address_id", "role", "target",
    "guard_file_id", "static_file_id", "history_file_id", "raw_layer_id", "directory_id", "slots",
    "evidence_volume_id", "evidence_file_id",
}


@contextmanager
def _hold_history_grant(selection, receipt, launch):
    with _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (value, _):
        if (
            value["audience_launch_id"] != launch or value["capture_launch_id"] == launch
            or value["static_snapshot_sha256"] != receipt.static_snapshot_sha256
        ):
            raise PermissionError("Heartbeat History requires separate prior-run authority for the current launch")
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
            receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        reservation = ApprovedV2CollectorReservation(enrollment, value["guard_file_id"])
        pairs = value["slots"]
        if type(pairs) is not list or not 1 <= len(pairs) <= _MAX_SLOTS or any(
            type(pair) is not list or len(pair) != 3 for pair in pairs
        ):
            raise ValueError("Heartbeat History requires exact independently approved slot identities")
        slots = tuple(TrustedHeartbeatNativeSlot(
            reservation, decode_id(value["run_id"]), decode_id(sequence),
            *(decode_id(value[key]) for key in ("source_id", "generation_id", "device_id", "address_id")),
            value["role"], value["target"],
            *(value[key] for key in ("static_file_id", "history_file_id", "raw_layer_id", "directory_id")),
            raw_id, receipt_id,
        ) for sequence, raw_id, receipt_id in pairs)
        evidence = TrustedCatalogReceiptLocation(
            selection.location.directory / "heartbeat-evidence", value["evidence_volume_id"], value["evidence_file_id"],
        )
        yield TrustedProductHeartbeatHistoryApproval(
            launch, value["capture_launch_id"], value["capture_grant_sha256"], value["capture_slot_count"],
            slots, evidence, selection.location,
        )


def bind_product_heartbeat_history(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, current_launch_id: str,
) -> TrustedProductHeartbeatHistoryReader | None:
    """Read a staged grant only; never issue one, open DATA, or instantiate a collector."""
    if not _hex(current_launch_id, 32):
        return None
    try:
        with _hold_history_grant(selection, receipt, current_launch_id) as approved:
            initial = approved
    except (OSError, RuntimeError, TypeError, ValueError):
        return None

    @contextmanager
    def hold_approval():
        # Keep the same protected grant pinned for the complete cold read.
        # Only grant-opening errors are authorization errors; data failures
        # in the reader must remain distinguishable as unavailable.
        with ExitStack() as held:
            try:
                current = held.enter_context(_hold_history_grant(selection, receipt, current_launch_id))
            except (OSError, RuntimeError, TypeError, ValueError):
                raise PermissionError("operator Heartbeat History approval no longer valid") from None
            if current != initial:
                raise PermissionError("operator Heartbeat History approval changed")
            yield current

    return TrustedProductHeartbeatHistoryReader(initial, hold_approval)
