"""Operator-only initial import of an approved Static Snapshot; no enrollment."""

from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import unicodedata

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import (
    IntegerPersistentAddSiteOperator,
    IntegerPersistentAddSitePin,
    IntegerPersistentBootstrapOperator,
    IntegerPersistentBootstrapPin,
    IntegerPersistentBootstrapResult,
)
from netconsole.core.v2_static_snapshot_validation import (
    FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA, FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA,
    DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA, FIT_AP_CONTROLLER_HISTORY_SNAPSHOT_SCHEMA,
    MAX_SNAPSHOT_BYTES, StaticSnapshotPreflight, preflight_static_snapshot,
    DEVICE_ORGANIZATION_PERIOD_SNAPSHOT_SCHEMA, VEHICLE_OPERATING_SCOPE_SNAPSHOT_SCHEMA,
)
from netconsole.core.v2_unattended_plan_contract import DEDICATED_PLAN_TABLE
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile

# Keep the native basename envelope narrow: ASCII alphanumeric, underscore,
# hyphen, ordinary spaces, and common CJK unified ideographs. No path
# separators, control or format characters, ADS, extra dots or Win32 aliases.
_FILENAME = re.compile(r"[A-Za-z0-9_\u3400-\u4dbf\u4e00-\u9fff-](?:[A-Za-z0-9_\u3400-\u4dbf\u4e00-\u9fff -]{0,94}[A-Za-z0-9_\u3400-\u4dbf\u4e00-\u9fff-])?\.json")
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])\.json", re.IGNORECASE)


def validate_static_snapshot_filename(filename: object) -> str:
    if type(filename) is not str or not _FILENAME.fullmatch(filename) or _RESERVED.fullmatch(filename):
        raise ValueError("invalid Static Snapshot filename")
    return filename


@dataclass(frozen=True, slots=True)
class StaticCatalogImportPreview:
    """Display-only summary of exact approved bytes; never an import grant."""

    site_id: int
    display_name: str
    filename: str
    snapshot_schema: int
    organizations: int
    devices: int
    management_addresses: int
    ports: int
    fit_ap_ac: int
    rail_segments: int
    fit_ap_segments: int
    vehicles: int
    has_syslog_settings: bool
    snapshot_sha256: str
    device_metadata: int | None = None
    organization_retirements: int | None = None
    unattended_plan_options: int | None = None
    unattended_plan_targets: int | None = None
    device_engineering_attributes: int | None = None
    vehicle_device_address_assignments: int | None = None
    device_replacements: int | None = None
    unattended_plan_ac_targets: int | None = None
    fit_ap_assignment_periods: int | None = None
    unattended_plan_switch_targets: int | None = None
    fit_ap_segment_assignment_periods: int | None = None
    management_address_periods: int | None = None
    fit_ap_point_metadata: int | None = None
    fit_ap_station_overrides: int | None = None
    fit_ap_point_directions: int | None = None
    base_snapshot_schema: int | None = None
    vehicle_operating_stations: int | None = None
    vehicle_operating_segments: int | None = None
    device_organization_periods: int | None = None
    fit_ap_controller_transitions: int | None = None
    fit_ap_mac_periods: int | None = None
    unattended_plan_dedicated_targets: int | None = None


def _read_approved_snapshot(
    data_root: Path,
    approval: IntegerPersistentAddSitePin | IntegerPersistentBootstrapPin,
    *,
    inbox: Path,
    inbox_volume_id: str,
    inbox_file_id: str,
    filename: str,
) -> tuple[bytes, StaticSnapshotPreflight]:
    """Verify the same native inbox, approval digest, and schema for preview and apply."""
    if type(approval) not in {IntegerPersistentAddSitePin, IntegerPersistentBootstrapPin} or not isinstance(data_root, Path):
        raise ValueError("independently approved DATA and candidate site are required")
    first_site = type(approval) is IntegerPersistentBootstrapPin
    candidate = approval if first_site else approval.candidate
    filename = validate_static_snapshot_filename(filename)
    if (
        type(inbox_volume_id) is not str or not re.fullmatch("[0-9a-f]{16}", inbox_volume_id)
        or type(inbox_file_id) is not str or not re.fullmatch("[0-9a-f]{32}", inbox_file_id)
    ):
        raise ValueError("independent Static import inbox identity is required")
    IntegerPersistentBootstrapOperator._reject_test_promotion()
    with pin_operator_private_windows_profile(inbox) as source, ExitStack() as files:
        source_root = source.canonical_root
        if source_root.is_relative_to(data_root) or data_root.is_relative_to(source_root):
            raise ValueError("Static import inbox overlaps the DATA root")
        if (source.volume_id, source.file_id) != (inbox_volume_id, inbox_file_id):
            raise ValueError("Static import inbox identity changed")
        handle, identity = source.api.open_checked(
            source_root / filename, files, directory=False, read_control=True, snapshot_reader=True,
        )
        source.acl.check(handle, protected=False)
        if f"{int(identity.volume):016x}" != source.volume_id:
            raise ValueError("Static import file crossed the approved volume")
        raw = source.api.read_snapshot(handle, source.api.snapshot_length(handle, MAX_SNAPSHOT_BYTES))
    snapshot = preflight_static_snapshot(raw, expected_site_id=candidate.site_id_int)
    if not snapshot.records.get("site_profile"):
        raise ValueError("initial import requires a complete site Static Snapshot")
    if sha256(raw).hexdigest() != candidate.static_snapshot_sha256:
        raise ValueError("Static snapshot differs from the independently approved digest")
    return raw, snapshot


def preview_approved_static_snapshot(
    data_root: Path,
    approval: IntegerPersistentAddSitePin | IntegerPersistentBootstrapPin,
    *,
    inbox: Path,
    inbox_volume_id: str,
    inbox_file_id: str,
    filename: str,
) -> StaticCatalogImportPreview:
    """Read only approved inbox; no DATA access, enrollment, or import side effects."""
    raw, snapshot = _read_approved_snapshot(
        data_root, approval, inbox=inbox, inbox_volume_id=inbox_volume_id,
        inbox_file_id=inbox_file_id, filename=filename,
    )
    return _snapshot_preview(raw, snapshot, filename)


def _snapshot_preview(raw: bytes, snapshot: StaticSnapshotPreflight, filename: str) -> StaticCatalogImportPreview:
    records = snapshot.records
    # Snapshot labels are operator data, not UI markup or instructions. Strip
    # control/format characters (including bidi controls) in display only.
    name = str(records["site_profile"][0]["display_name"])
    safe_name = "".join("�" if unicodedata.category(char).startswith("C") else char for char in name)
    return StaticCatalogImportPreview(
        snapshot.site_id, safe_name, filename, snapshot.schema,
        *(len(records[key]) for key in ("organizations", "devices", "management_addresses", "ports",
                                       "fit_ap_ac", "rail_segments", "fit_ap_segments", "vehicles")),
        bool(records.get("syslog_settings")), sha256(raw).hexdigest(),
        len(records["device_metadata"]) if "device_metadata" in records else None,
        len(records["organization_retirements"]) if "organization_retirements" in records else None,
        len(records["unattended_plan_options"]) if "unattended_plan_options" in records else None,
        len(records["unattended_plan_targets"]) if "unattended_plan_targets" in records else None,
        len(records["device_engineering_attributes"]) if "device_engineering_attributes" in records else None,
        len(records["vehicle_device_address_assignments"]) if "vehicle_device_address_assignments" in records else None,
        len(records["device_replacements"]) if "device_replacements" in records else None,
        len(records["unattended_plan_ac_targets"]) if "unattended_plan_ac_targets" in records else None,
        len(records["fit_ap_assignment_periods"]) if "fit_ap_assignment_periods" in records else None,
        len(records["unattended_plan_switch_targets"]) if "unattended_plan_switch_targets" in records else None,
        len(records["fit_ap_segment_assignment_periods"]) if "fit_ap_segment_assignment_periods" in records else None,
        len(records["management_address_periods"]) if "management_address_periods" in records else None,
        len(records["fit_ap_point_metadata"]) if "fit_ap_point_metadata" in records else None,
        (sum(row["station_org_id"] is not None for row in records["fit_ap_point_metadata"])
         if snapshot.base_schema >= FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA else None),
        (sum(row["direction"] is not None for row in records["fit_ap_point_metadata"])
         if snapshot.base_schema >= FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA else None),
        base_snapshot_schema=snapshot.base_schema if snapshot.schema in (
            VEHICLE_OPERATING_SCOPE_SNAPSHOT_SCHEMA, DEVICE_ORGANIZATION_PERIOD_SNAPSHOT_SCHEMA,
            FIT_AP_CONTROLLER_HISTORY_SNAPSHOT_SCHEMA, DEDICATED_UNATTENDED_SNAPSHOT_SCHEMA,
        ) else None,
        vehicle_operating_stations=len(records["vehicle_operating_stations"]) if "vehicle_operating_stations" in records else None,
        vehicle_operating_segments=len(records["vehicle_operating_segments"]) if "vehicle_operating_segments" in records else None,
        device_organization_periods=len(records["device_organization_periods"]) if "device_organization_periods" in records else None,
        fit_ap_controller_transitions=len(records["fit_ap_controller_transitions"]) if "fit_ap_controller_transitions" in records else None,
        fit_ap_mac_periods=len(records["fit_ap_mac_periods"]) if "fit_ap_mac_periods" in records else None,
        unattended_plan_dedicated_targets=len(records[DEDICATED_PLAN_TABLE]) if DEDICATED_PLAN_TABLE in records else None,
    )


def import_approved_static_snapshot(
    data_root: Path,
    approval: IntegerPersistentAddSitePin | IntegerPersistentBootstrapPin,
    *,
    inbox: Path,
    inbox_volume_id: str,
    inbox_file_id: str,
    filename: str,
) -> IntegerPersistentBootstrapResult:
    """Explicit operator boundary; never derive approval from the incoming file.

    First import requires a new empty approved DATA root; additive import
    requires the independently approved primary READY site. No enrollment is
    issued here. Apply always reopens and validates the precise approved bytes.
    """
    raw, _ = _read_approved_snapshot(
        data_root, approval, inbox=inbox, inbox_volume_id=inbox_volume_id,
        inbox_file_id=inbox_file_id, filename=filename,
    )
    # The selected existing operator independently checks the digest and actual
    # DATA identity. First import insists on a completely empty root; additive
    # import checks both site IDs and the primary READY receipt.
    if type(approval) is IntegerPersistentBootstrapPin:
        return IntegerPersistentBootstrapOperator(data_root, approval, raw).construct()
    return IntegerPersistentAddSiteOperator(data_root, approval, raw).construct()
