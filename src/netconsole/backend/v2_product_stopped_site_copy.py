"""Product-owned entry points for one approved stopped-site copy.

The caller must provide the existing registered site writer owner. This module
does not invent a shutdown owner, discover a site, or create approval records.
"""

from __future__ import annotations

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation,
)
from netconsole.application.rail_transit.v2_stopped_site_copy import (
    StoppedSiteCopyResult, TrustedNewSiteCopyDestination, copy_stopped_site,
)
from netconsole.application.rail_transit.v2_stopped_site_copy_adapter import (
    RegisteredStoppedSiteWriter, bind_stopped_site_copy_lifecycle,
)
from netconsole.repositories.v2_integer_site_copy_source import TrustedStoppedSiteCopySource
from netconsole.repositories.v2_persistent_catalog import (
    TrustedV2CatalogEnrollment, _SCHEMA_VERSION,
)
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root


def build_stopped_site_copy_source(
    receipt: ApprovedCatalogReceipt,
    reservation: ApprovedV2CollectorReservation,
) -> TrustedStoppedSiteCopySource:
    """Build the formal source from the same approved Catalog root as the reservation."""
    if (
        type(receipt) is not ApprovedCatalogReceipt
        or type(reservation) is not ApprovedV2CollectorReservation
        or receipt.site_schema != _SCHEMA_VERSION
    ):
        raise ValueError("stopped site copy requires the approved Catalog receipt and reservation")
    expected = TrustedV2CatalogEnrollment(
        receipt.root,
        receipt.site_id,
        receipt.ready_marker_sha256,
        receipt.root_volume_id,
        receipt.root_file_id,
        receipt.static_snapshot_sha256,
        receipt.primary_site_id,
        receipt.primary_ready_marker_sha256,
    )
    enrollment = reservation.enrollment
    if enrollment != expected:
        raise ValueError("stopped site copy receipt does not bind the collector reservation")

    with pin_persistent_windows_root(enrollment.root) as root:
        if (root.canonical_root, root.volume_id, root.file_id) != (
            enrollment.root,
            enrollment.approved_root_volume_id,
            enrollment.approved_root_file_id,
        ):
            raise ValueError("stopped site copy DATA root differs from the approved Catalog root")
        directory = root.canonical_root / str(enrollment.site_id)
        handle, identity = root.api.open_checked(
            directory, root.held, directory=True, read_control=True,
        )
        root.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != root.volume_id:
            raise ValueError("stopped site copy site crossed the approved DATA volume")
        return TrustedStoppedSiteCopySource(
            directory=directory,
            site_id=enrollment.site_id,
            source_volume_id=root.volume_id,
            source_file_id=bytes(identity.file_id).hex(),
            approved_guard_file_id=reservation.guard_file_id,
            approved_additive_marker_sha256=(
                receipt.ready_marker_sha256 if receipt.primary_site_id is not None else None
            ),
            approved_data_root_file_id=enrollment.approved_root_file_id,
        )


def copy_approved_stopped_site(
    receipt: ApprovedCatalogReceipt,
    reservation: ApprovedV2CollectorReservation,
    destination: TrustedNewSiteCopyDestination,
    owner: RegisteredStoppedSiteWriter,
) -> StoppedSiteCopyResult:
    """Copy once through the registered Host owner and the approved root."""
    if owner is None:
        raise RuntimeError("stopped site copy requires the registered Host writer owner")
    source = build_stopped_site_copy_source(receipt, reservation)
    lifecycle = bind_stopped_site_copy_lifecycle(source, reservation, owner)
    return copy_stopped_site(source, destination, lifecycle)


__all__ = ["build_stopped_site_copy_source", "copy_approved_stopped_site"]
