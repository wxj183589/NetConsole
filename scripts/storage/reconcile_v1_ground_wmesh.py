"""Check one V1 Ground WMESH site against approved V2 Static evidence.

This offline audit has no V2 History writer. A current exact address match
does not establish the sender's historical management address role.
"""

from collections import Counter
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path

from netconsole.application.rail_transit.v2_legacy_wmesh_conversion import (
    prepare_legacy_wmesh_conversion,
)
from netconsole.core.v2_static_snapshot_validation import preflight_static_snapshot
from scripts.storage.convert_v1_device_static import reconcile_device_identities


@dataclass(frozen=True, slots=True)
class WmeshIdentityAuditRow:
    legacy_event_id: int
    inventory_id_matches_observation: bool
    target_device_id: int | None
    exact_static_address_id: int | None
    findings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WmeshSiteAudit:
    source_site: str
    target_site: int
    source_device_sha256: str
    target_static_sha256: str
    rows: tuple[WmeshIdentityAuditRow, ...]

    def counts(self) -> dict[str, int]:
        findings = Counter(finding for row in self.rows for finding in row.findings)
        return {
            "INDEX_ROWS": len(self.rows),
            "INVENTORY_ID_MATCHES_OBSERVATION": sum(row.inventory_id_matches_observation for row in self.rows),
            "DEVICE_IDENTITY_RECONCILED": sum(row.target_device_id is not None for row in self.rows),
            "EXACT_STATIC_ADDRESS": sum(row.exact_static_address_id is not None for row in self.rows),
            **dict(sorted(findings.items())),
        }


def reconcile_v1_ground_wmesh(
    index: Path, *, source_site: str, target_site: int, display_name: str,
    approved_device_sha256: str, target_snapshot: bytes, include_fit_aps: bool = False,
    received_window: tuple[str, str] | None = None,
) -> WmeshSiteAudit:
    """Check the selected-site index, including per-row missing evidence.

    The inventory must be the sibling database of the selected Ground index.
    Set include_fit_aps only if the approved Static conversion used it.
    Historical role proof and import receipts are separate contracts.
    """
    snapshot = preflight_static_snapshot(target_snapshot, expected_site_id=target_site)
    evidence = prepare_legacy_wmesh_conversion(index, site_id=source_site, received_window=received_window)
    site_root = index.parents[3]
    options = {} if include_fit_aps is False else {"include_fit_aps": include_fit_aps}
    identity = reconcile_device_identities(
        site_root / "db/devices.db", source_site=source_site, target_site=target_site,
        display_name=display_name, expected_source_sha256=approved_device_sha256, target_snapshot=target_snapshot,
        **options,
    )
    mrs = {row["device_id"] for row in snapshot.records["devices"] if row["kind"] == "mr"}
    addresses = {}
    for row in snapshot.records["management_addresses"]:
        addresses.setdefault((row["device_id"], row["address"]), []).append(row["address_id"])
    result = [WmeshIdentityAuditRow(row.legacy_event_id, False, None, None, (row.reason,)) for row in evidence.excluded]
    for row in evidence.candidates:
        findings = ["HISTORICAL_ADDRESS_ROLE_UNAVAILABLE"]
        if row.radio_event.state != "PARSED":
            findings.append("PARTIAL_RADIO_REPORT")
        if row.legacy_mr_position is None:
            findings.append("HISTORICAL_MR_POSITION_UNAVAILABLE")
        if row.legacy_identity_status != "VERIFIED":
            findings.append("HISTORICAL_IDENTITY_" + (row.legacy_identity_status or "STATUS_UNAVAILABLE"))
        device_id = None
        inventory_id_matches = False
        if row.legacy_device_id is None:
            findings.append("HISTORICAL_DEVICE_ID_UNAVAILABLE")
        try:
            mapped_device = identity.device_id_for_uuid(source_site=row.legacy_site_id, device_uuid=row.legacy_device_uuid)
        except ValueError:
            findings.append("HISTORICAL_UUID_UNMAPPED")
        else:
            inventory_id_matches = row.legacy_device_id == mapped_device
            if row.legacy_device_id is not None and mapped_device != row.legacy_device_id:
                findings.append("HISTORICAL_DEVICE_ID_CONFLICT")
            if mapped_device not in mrs:
                findings.append("TARGET_DEVICE_NOT_MR")
            elif inventory_id_matches and row.legacy_identity_status == "VERIFIED":
                device_id = mapped_device
        address_id = None
        if device_id is not None:
            matches = addresses.get((device_id, str(ip_address(row.source_ip))), ())
            if len(matches) == 1:
                address_id = matches[0]
            else:
                findings.append("CURRENT_STATIC_ADDRESS_AMBIGUOUS" if matches else "CURRENT_STATIC_ADDRESS_NOT_FOUND")
        result.append(WmeshIdentityAuditRow(row.legacy_event_id, inventory_id_matches, device_id, address_id, tuple(findings)))
    return WmeshSiteAudit(source_site, target_site, identity.source_sha256, identity.target_static_sha256,
                          tuple(sorted(result, key=lambda row: row.legacy_event_id)))


def preview_v1_ground_wmesh(
    index: Path, *, source_site: str, target_site: int, display_name: str,
    approved_device_sha256: str, target_snapshot: bytes, received_window: tuple[str, str],
    include_fit_aps: bool = False,
) -> dict:
    """Return anonymous counts for one original receive-time window."""
    if received_window is None:
        raise ValueError("a half-open original receive-time window is required")
    audit = reconcile_v1_ground_wmesh(
        index, source_site=source_site, target_site=target_site, display_name=display_name,
        approved_device_sha256=approved_device_sha256, target_snapshot=target_snapshot,
        include_fit_aps=include_fit_aps, received_window=received_window,
    )
    return {
        "time_basis": "ORIGINAL_RECEIVE_TIME",
        "before_exclusive": True,
        "counts": audit.counts(),
        "not_established": ["HISTORICAL_ADDRESS_ROLE", "V2_SOURCE_GENERATION", "PRODUCT_HISTORY_IMPORT_RECEIPT"],
    }
