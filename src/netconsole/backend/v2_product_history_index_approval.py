"""Separate fixed independent owner approval for a bounded committed History index."""

from contextlib import ExitStack, contextmanager

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_persistent_history_index import TrustedHistoryIndexApproval
from netconsole.backend.v2_persistent_history_index import TrustedProductHistoryIndexReader
from netconsole.core.v2_history_index_scope import HistoryIndexSelection
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import _hex
from netconsole.storage.v2_host_operator_approval import _hold_product_grant

_FILENAME = "product-history-index-approval.json"
_KIND = "netconsole-v2-product-history-index-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "audience_launch_id", "guard_file_id", "static_file_id", "history_file_id",
    "history_kind", "device_id", "address_id", "role", "received_from", "received_before",
}


def _decode(selection, receipt, grant, launch_id):
    if grant["audience_launch_id"] != launch_id or grant["static_snapshot_sha256"] != receipt.static_snapshot_sha256:
        raise PermissionError("History metadata grant differs from enrolled audience")
    identifiers = {selection.location.file_id, receipt.root_file_id, grant["guard_file_id"],
                   grant["static_file_id"], grant["history_file_id"]}
    if len(identifiers) != 5:
        raise PermissionError("History metadata grant identities alias")
    enrollment = TrustedV2CatalogEnrollment(
        receipt.root, receipt.site_id, receipt.ready_marker_sha256, receipt.root_volume_id,
        receipt.root_file_id, receipt.static_snapshot_sha256,
    )
    approved = HistoryIndexSelection(
        grant["history_kind"], decode_id(grant["device_id"]), decode_id(grant["address_id"]), grant["role"],
        grant["received_from"], grant["received_before"],
    )
    return TrustedHistoryIndexApproval(
        ApprovedV2CollectorReservation(enrollment, grant["guard_file_id"]), launch_id,
        grant["static_file_id"], grant["history_file_id"], approved,
    )


def bind_product_history_index(selection, receipt, launch_id):
    """Load exact owner-staged metadata grant, independent of collection or full detail."""
    if not _hex(launch_id, 32):
        return None

    @contextmanager
    def hold():
        with ExitStack() as stack:
            try:
                grant, _control = stack.enter_context(
                    _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS),
                )
                approval = _decode(selection, receipt, grant, launch_id)
            except (OSError, RuntimeError, TypeError, ValueError):
                raise PermissionError("operator History metadata approval unavailable") from None
            yield approval

    try:
        with hold() as approved:
            pass
    except PermissionError:
        return None
    return TrustedProductHistoryIndexReader(approved, hold)
