"""Read one fixed, independently protected, prior-run Syslog History grant."""

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import TrustedPersistentSyslogRawRun
from netconsole.backend.v2_persistent_syslog_history import (
    TrustedProductSyslogHistoryApproval, TrustedProductSyslogHistoryReader,
)
from netconsole.backend.v2_product_syslog_evidence import ProtectedSyslogSegmentEvidence
from netconsole.core.v2_integer_identity import decode_id
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.services.ground_unattended.integer_syslog_ingress import IntegerSyslogRawAdmission
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, TrustedCatalogReceiptLocation, _hex,
)
from netconsole.storage.v2_host_operator_approval import _read_product_grant

_FILENAME = "product-syslog-history-approval.json"
_KIND = "netconsole-v2-product-syslog-history-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "capture_launch_id", "settings_revision", "run_id", "session_id",
    "raw_stream_id", "segment_id", "first_sequence", "count", "guard_file_id", "raw_layer_id",
    "static_file_id", "history_file_id", "evidence_volume_id", "evidence_file_id",
}


def _decode_syslog_native_binding(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, grant: dict,
) -> tuple[TrustedPersistentSyslogRawRun, TrustedCatalogReceiptLocation]:
    if not _hex(grant["capture_launch_id"], 32) or grant["static_snapshot_sha256"] != receipt.static_snapshot_sha256:
        raise PermissionError("Syslog grant does not match the independently approved capture and Static snapshot")
    evidence_location = TrustedCatalogReceiptLocation(
        selection.location.directory / "syslog-evidence", grant["evidence_volume_id"], grant["evidence_file_id"],
    )
    identifiers = {
        selection.location.file_id, receipt.root_file_id, grant["guard_file_id"], grant["raw_layer_id"],
        grant["static_file_id"], grant["history_file_id"], evidence_location.file_id,
    }
    if len(identifiers) != 7:
        raise PermissionError("Syslog History grant aliases independently pinned resources")
    enrollment = TrustedV2CatalogEnrollment(
        receipt.root, receipt.site_id, receipt.ready_marker_sha256,
        receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
    )
    run, session, stream = (decode_id(grant[key]) for key in ("run_id", "session_id", "raw_stream_id"))
    raw = TrustedPersistentSyslogRawRun(
        ApprovedV2CollectorReservation(enrollment, grant["guard_file_id"]),
        IntegerSyslogRawAdmission(receipt.site_id, run, session, stream),
        grant["settings_revision"], grant["raw_layer_id"],
    )
    return raw, evidence_location


def _read_product_syslog_history(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, current_launch_id: str,
) -> tuple[TrustedProductSyslogHistoryApproval, TrustedPersistentSyslogRawRun, TrustedCatalogReceiptLocation]:
    grant = _read_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS)
    capture = grant["capture_launch_id"]
    if capture == current_launch_id:
        raise PermissionError("Syslog History grant is not for an independently approved prior run")
    raw, evidence_location = _decode_syslog_native_binding(selection, receipt, grant)
    approved = TrustedProductSyslogHistoryApproval(
        raw.reservation.enrollment, current_launch_id, capture,
        raw.scope.run_id, raw.scope.session_id, raw.scope.raw_stream_id,
        decode_id(grant["segment_id"]), decode_id(grant["first_sequence"]), grant["count"],
        grant["static_file_id"], grant["history_file_id"],
    )
    return approved, raw, evidence_location


def bind_product_syslog_history(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, current_launch_id: str,
) -> TrustedProductSyslogHistoryReader | None:
    """Consume only locally staged read authority; never read the current start grant.

    The fixed read record must be supplied by a separately authorized local
    operator from the original approved run's scope and closed Host witnesses.
    The scope reproduces only the immutable pins needed by C2 cold verification;
    the product GET cannot choose a filesystem path, provision a run or publish.
    Missing/invalid authority leaves Catalog usable with an unavailable reader.
    """
    if not _hex(current_launch_id, 32):
        return None
    try:
        initial = _read_product_syslog_history(selection, receipt, current_launch_id)
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
    approval, raw, location = initial

    def revalidate() -> TrustedProductSyslogHistoryApproval:
        try:
            current = _read_product_syslog_history(selection, receipt, current_launch_id)
        except (OSError, RuntimeError, TypeError, ValueError):
            raise PermissionError("operator Syslog History approval no longer valid") from None
        if current != initial:
            raise PermissionError("operator Syslog History approval changed")
        return approval

    return TrustedProductSyslogHistoryReader(
        approval, revalidate, raw, receipt,
        ProtectedSyslogSegmentEvidence(raw, location, approval.capture_launch_id),
    )
