"""Private post-close product caller; no renderer or CLI authorization surface."""

from contextlib import ExitStack
from pathlib import Path

from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import ApprovedV2CollectorReservation
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_stopped_site_copy import (
    StoppedSiteCopyResult, TrustedNewSiteCopyDestination, _copy_site_from_held_plan,
)
from netconsole.backend import v2_product_native_launch as native_launch
from netconsole.backend.v2_product_stopped_site_copy import build_stopped_site_copy_source
from netconsole.repositories.v2_integer_site_copy_source import HeldStoppedOwnerEvidence, _prepare_stopped_copy_plan
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.storage.v2_catalog_operator_receipt import ApprovedCatalogReceipt, ApprovedCatalogSelection, _hex
from netconsole.storage.v2_host_operator_approval import _hold_product_grant

_FILENAME = "product-stopped-site-copy-approval.json"
_KIND = "netconsole-v2-product-stopped-site-copy-approval"
_FIELDS = {
    "kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256",
    "static_snapshot_sha256", "launch_id", "source_file_id", "guard_file_id",
    "destination_parent", "destination_name", "destination_volume_id", "destination_parent_file_id",
}


def copy_closed_product_site(
    selection: ApprovedCatalogSelection, receipt: ApprovedCatalogReceipt, launch_id: str,
) -> StoppedSiteCopyResult:
    """Copy only from an independently approved consumed-and-cleanly-closed product launch.

    The trusted child calls this after actual drain and lease exit. Re-read
    and retain the current launch intent and both immutable proofs throughout
    the native guarded copy; a prior launch's receipt cannot substitute.
    The destination is selected exclusively by the separately protected
    whole-site-copy record, never by the renderer or Static export grant.
    """
    if (
        type(selection) is not ApprovedCatalogSelection or type(receipt) is not ApprovedCatalogReceipt
        or not _hex(launch_id, 32) or launch_id == "0"*32 or selection.additive
        or receipt.primary_site_id is not None or selection.site_id != receipt.site_id
    ):
        raise PermissionError("closed product copy requires the exact approved primary launch")

    with (
        _hold_product_grant(selection, receipt, filename=_FILENAME, kind=_KIND, fields=_FIELDS) as (
            approval, _,
        ),
        _hold_product_grant(
            selection, receipt, filename=native_launch._FILENAME, kind=native_launch._KIND, fields=native_launch._FIELDS,
        ) as (intent, control),
        ExitStack() as readers,
    ):
        if (
            approval["launch_id"] != launch_id or intent["launch_id"] != launch_id
            or approval["static_snapshot_sha256"] != receipt.static_snapshot_sha256
            or intent["static_snapshot_sha256"] != receipt.static_snapshot_sha256
            or not _hex(approval["source_file_id"], 32) or not _hex(approval["guard_file_id"], 32)
            or type(approval["destination_parent"]) is not str
        ):
            raise PermissionError("closed product copy approval does not match the current launch")
        consumed_path = selection.location.directory / f"product-native-launch-{launch_id}-consumed.proof"
        closed_path = selection.location.directory / f"product-native-launch-{launch_id}-closed.proof"
        consumed_handle, consumed_id = _pin_raw_object(control, consumed_path, readers)
        closed_handle, closed_id = _pin_raw_object(control, closed_path, readers)
        consumed = control.api.read_snapshot(consumed_handle, control.api.snapshot_length(consumed_handle, native_launch._LIMIT))
        closed = control.api.read_snapshot(closed_handle, control.api.snapshot_length(closed_handle, native_launch._LIMIT))
        if (
            consumed_id == closed_id
            or consumed != native_launch._consumed_bytes(receipt, launch_id, intent)
            or closed != native_launch._closed_bytes(receipt, launch_id, intent, consumed)
        ):
            raise PermissionError("current product launch clean-close proof is unconfirmed")

        # A copy destination must be independent of all source DATA and
        # protected operator control, not merely outside the selected site.
        parent = Path(approval["destination_parent"])
        if str(parent) != approval["destination_parent"] or any(
            parent.is_relative_to(path) or path.is_relative_to(parent)
            for path in (receipt.root, selection.location.directory.parent)
        ):
            raise PermissionError("closed product copy destination overlaps source or control")
        destination = TrustedNewSiteCopyDestination(
            parent, approval["destination_name"], approval["destination_volume_id"],
            approval["destination_parent_file_id"],
        )
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256,
            receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        reservation = ApprovedV2CollectorReservation(enrollment, approval["guard_file_id"])
        source = build_stopped_site_copy_source(receipt, reservation)
        if source.source_file_id != approval["source_file_id"]:
            raise PermissionError("closed product copy source differs from independently approved native site")

        # Evidence originates only from the positively closed exact launch
        # held above, not a mock RegisteredStoppedSiteWriter. The existing
        # source plan pins the guard against all real collector writers,
        # rejects live journals and verifies four databases and every file.
        evidence = HeldStoppedOwnerEvidence(source.site_id, source.source_volume_id, source.source_file_id)
        return _copy_site_from_held_plan(
            source, destination, lambda: _prepare_stopped_copy_plan(source, evidence),
        )


__all__ = ["copy_closed_product_site"]
