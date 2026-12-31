"""Approved writer for the native persistent V2 Static Catalog."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
from threading import RLock

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_static_catalog_upgrade import _static_snapshot
from netconsole.backend.v2_product_static_publication import (
    DEVICE_REPLACEMENT, FIT_AP_ADDRESS_CHANGE, FIT_AP_MAC_PERIOD, MANAGEMENT_ADDRESS_ROLE_SWAP,
    PendingStaticPublication, catalog_successor_bytes,
    require_no_pending_publication,
)
from netconsole.core.v2_integer_identity import decode_id, require_id
from netconsole.repositories.v2_integer_foundation import PersistentIntegerSite, _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import (
    TrustedV2CatalogEnrollment, _ADDITIVE_MARKER, _ready_marker, _no_live_journals, _rollback_header,
)
from netconsole.repositories.v2_persistent_device_replacement import replacement_schema_present
from netconsole.repositories.v2_persistent_device_organization_periods import (
    DeviceOrganizationPeriodSchemaRequired, device_organization_period_schema_present,
)
from netconsole.repositories.v2_persistent_fit_ap_controller_history import (
    FitApControllerHistorySchemaRequired, fit_ap_controller_history_schema_present,
)
from netconsole.repositories.v2_persistent_fit_ap_mac_periods import (
    FitApMacPeriodSchemaRequired, fit_ap_mac_period_schema_present,
)
from netconsole.core.v2_static_snapshot_validation import (
    FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA, FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA, FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA,
)
from netconsole.repositories.v2_integer_foundation import (
    fit_ap_point_metadata_schema, fit_ap_segment_period_schema_present, vehicle_operating_scope_schema_present,
)
from netconsole.repositories.v2_persistent_fit_ap_point_metadata import FitApPointSchemaRequired
from netconsole.repositories.v2_persistent_rail_base_data import VehicleOperatingScopeSchemaRequired
from netconsole.repositories.v2_persistent_management_address import (
    ManagementAddressPeriodSchemaRequired, ManagementAddressRoleSwapSchemaRequired,
    management_address_generation_schema_present, management_address_period_schema_present,
    management_address_role_swap_schema_present,
)
from netconsole.repositories.v2_persistent_rail_placement import FitApSegmentPeriodSchemaRequired
from netconsole.storage.v2_catalog_operator_receipt import (
    ApprovedCatalogReceipt, ApprovedCatalogSelection, _parse, _protected_profile,
)
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root
from netconsole.storage.v2_windows_capture_acl import _PrivateCaptureAcl
from netconsole.storage.v2_windows_capture_probe import _Win32

_MARKER = ".netconsole-v2-persistent"
_MAX_MARKER = 4096
_MAX_DEVICE_METADATA_BACKUP = 128 * 1024 * 1024
_HEX32 = re.compile(r"[0-9a-f]{32}")
_RECEIPT = "catalog-enrollment.json"
_GRANT = "product-catalog-write-approval.json"


def _require_no_additive_successor(root: Path, site_id: int) -> None:
    # The existing additive site format pins the entire primary READY digest.
    # Changing it without updating every dependent receipt would orphan a
    # valid site. Treat any other numeric site or unfinished additive stage
    # as a real architecture dependency, not something to silently rewrite.
    for child in root.iterdir():
        if (child.name.isdecimal() and child.name != str(site_id)) or re.fullmatch(
            r"\.[1-9][0-9]*\.netconsole-v2-persistent-.+", child.name,
        ):
            raise PermissionError("ordinary primary metadata edit cannot invalidate additive site anchors")


@contextmanager
def hold_additive_writer_anchor(selection, receipt, enrollment):
    """Pin exact independently selected primary and roster; never pin the selected
    secondary marker/receipt against its own exclusive writer.
    """
    from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
    from netconsole.backend.v2_product_primary_anchor import (
        primary_dependent_ids, verify_primary_anchor_successor,
    )
    from netconsole.storage.v2_catalog_operator_receipt import (
        read_fixed_catalog_selection, read_fixed_catalog_roster, read_approved_catalog_receipt,
    )
    if not selection.additive or receipt.primary_site_id is None or enrollment.primary_site_id != receipt.primary_site_id:
        raise PermissionError("additive writer requires exact registered secondary")
    operator = selection.location.directory.parent
    with _protected_profile(operator) as authority, ExitStack() as held:
        selection_path, roster_path = operator / "catalog-selection.json", operator / "catalog-site-roster.json"
        selection_handle, selection_id = _pin_raw_object(authority, selection_path, held)
        roster_handle, roster_id = _pin_raw_object(authority, roster_path, held)
        def read(control,handle):
            return control.api.read_snapshot(handle,control.api.snapshot_length(handle,_MAX_MARKER))
        selection_raw, roster_raw = read(authority,selection_handle),read(authority,roster_handle)
        primary = read_fixed_catalog_selection(operator)
        if primary.additive or primary.site_id != receipt.primary_site_id:
            raise PermissionError("additive writer requires independently selected original primary")
        roster = read_fixed_catalog_roster(operator,primary.site_id)
        if roster.get(selection.site_id) != selection.location or frozenset(roster) != primary_dependent_ids(receipt.root,primary.site_id):
            raise PermissionError("additive writer roster or namespace changed")
        primary_control = held.enter_context(_protected_profile(primary.location.directory))
        if (primary_control.volume_id,primary_control.file_id) != (primary.location.volume_id,primary.location.file_id):
            raise PermissionError("additive writer primary CONTROL identity changed")
        primary_path = primary.location.directory / _RECEIPT
        primary_handle, primary_receipt_id = _pin_raw_object(primary_control,primary_path,held)
        primary_raw=read(primary_control,primary_handle)
        primary_receipt=read_approved_catalog_receipt(primary.location,expected_site_id=primary.site_id,
                                                    expected_site_schema=receipt.site_schema)
        proof=verify_primary_anchor_successor(primary,primary_receipt,receipt)
        if proof.current_marker_sha256 != (enrollment.approved_primary_current_marker_sha256 or enrollment.approved_primary_marker_sha256):
            raise PermissionError("additive writer runtime primary anchor differs")
        root=held.enter_context(pin_persistent_windows_root(receipt.root))
        if (root.volume_id,root.file_id)!=(receipt.root_volume_id,receipt.root_file_id):
            raise PermissionError("additive writer DATA root changed")
        marker, marker_id = _pin_raw_object(root,receipt.root / _MARKER,held)
        marker_raw=read(root,marker)
        _ready_marker(enrollment,marker_raw,root.volume_id,root.file_id,primary=True)
        objects={(authority.volume_id,authority.file_id),(authority.volume_id,selection_id),
                 (authority.volume_id,roster_id),(primary_control.volume_id,primary_control.file_id),
                 (primary_control.volume_id,primary_receipt_id),(root.volume_id,root.file_id),
                 (root.volume_id,marker_id)}
        if len(objects)!=7 or (selection.location.volume_id,selection.location.file_id) in objects:
            raise PermissionError("additive writer native anchor aliases another object")
        def verify():
            if (read_fixed_catalog_selection(operator)!=primary
                    or read_fixed_catalog_roster(operator,primary.site_id)!=roster
                    or frozenset(roster)!=primary_dependent_ids(receipt.root,primary.site_id)
                    or read_approved_catalog_receipt(primary.location,expected_site_id=primary.site_id,
                                                    expected_site_schema=receipt.site_schema)!=primary_receipt
                    or verify_primary_anchor_successor(primary,primary_receipt,receipt)!=proof):
                raise PermissionError("additive writer primary anchor changed")
            with ExitStack() as checked:
                for control,path,expected_id,expected_bytes in (
                    (authority,selection_path,selection_id,selection_raw),
                    (authority,roster_path,roster_id,roster_raw),
                    (primary_control,primary_path,primary_receipt_id,primary_raw),
                    (root,receipt.root / _MARKER,marker_id,marker_raw),
                ):
                    reopened,file_id=_pin_raw_object(control,path,checked)
                    if file_id!=expected_id or read(control,reopened)!=expected_bytes:
                        raise PermissionError("additive writer primary anchor native identity changed")
        verify()
        yield verify
        verify()


class PersistentCatalogWriteBlocked(RuntimeError):
    """The native writer entered a stopped state after an uncertain commit."""


@dataclass(frozen=True, slots=True)
class PersistentCatalogWriteOwner:
    """A first-party write lease bound to one approved primary Catalog launch."""

    enrollment: TrustedV2CatalogEnrollment
    selection: ApprovedCatalogSelection
    receipt: ApprovedCatalogReceipt
    launch_id: str

    def __post_init__(self) -> None:
        if (
            type(self.enrollment) is not TrustedV2CatalogEnrollment
            or type(self.selection) is not ApprovedCatalogSelection
            or type(self.receipt) is not ApprovedCatalogReceipt
            or self.selection.additive != (self.receipt.primary_site_id is not None)
            or self.selection.site_id != self.receipt.site_id
            or self.enrollment.primary_site_id != self.receipt.primary_site_id
            or self.enrollment.approved_primary_marker_sha256 != self.receipt.primary_ready_marker_sha256
            or self.enrollment.site_id != self.receipt.site_id
            or self.enrollment.root != self.receipt.root
            or self.enrollment.approved_root_volume_id != self.receipt.root_volume_id
            or self.enrollment.approved_root_file_id != self.receipt.root_file_id
            or self.enrollment.approved_snapshot_sha256 != self.receipt.static_snapshot_sha256
            or self.enrollment.approved_snapshot_sha256 is None
            or self.enrollment.approved_ready_marker_sha256 != self.receipt.ready_marker_sha256
            or not isinstance(self.launch_id, str)
            or _HEX32.fullmatch(self.launch_id) is None
        ):
            raise ValueError("persistent Catalog writer requires the exact approved selected scope")

    def matches(self, enrollment: TrustedV2CatalogEnrollment, launch_id: str) -> bool:
        return enrollment == self.enrollment and launch_id == self.launch_id

    @contextmanager
    def open(self, *, runtime=None) -> Iterator["PersistentCatalogWriteSession"]:
        # A grant-less writer exists only behind the actual enrolled runtime
        # owner and holds the same exclusive site's native collector guard.
        if runtime is not None:
            from netconsole.backend.v2_product_runtime_admission import ProductRuntimeAdmission
            if (type(runtime) is not ProductRuntimeAdmission or not runtime.matches(self.enrollment, self.launch_id)
                    or runtime.static_receipt != self.receipt):
                raise PermissionError("ordinary metadata writer requires the exact enrolled runtime owner")
        if self.selection.additive and runtime is None:
            raise PermissionError("additive writer requires actual enrolled runtime")
        from netconsole.backend.v2_product_primary_anchor import hold_primary_dependents
        with (
            runtime.hold_static_mutation() if runtime is not None else nullcontext()
        ), pin_persistent_windows_root(self.enrollment.root) as root, ExitStack() as held, ExitStack() as dependencies:
            additive_verify = dependencies.enter_context(
                hold_additive_writer_anchor(self.selection,self.receipt,self.enrollment)
            ) if self.selection.additive else None
            dependent_ids = dependencies.enter_context(
                hold_primary_dependents(self.selection, self.receipt)
            ) if runtime is not None and not self.selection.additive else None
            if (root.volume_id, root.file_id) != (
                self.enrollment.approved_root_volume_id, self.enrollment.approved_root_file_id,
            ):
                raise PermissionError("persistent Catalog writer root identity changed")
            with _protected_profile(self.selection.location.directory) as control:
                if (control.volume_id, control.file_id) != (
                    self.selection.location.volume_id, self.selection.location.file_id,
                ):
                    raise PermissionError("persistent Catalog writer control identity changed")
                require_no_pending_publication(control.canonical_root)
                api = _Win32()
                acl = _PrivateCaptureAcl()
                receipt_path = control.canonical_root / _RECEIPT
                grant_path = control.canonical_root / _GRANT
                with ExitStack() as checked:
                    receipt_handle, receipt_identity = _open_control_file(
                        control, api, acl, receipt_path, checked, raw_writer=False,
                    )
                    receipt_raw = api.read_snapshot(receipt_handle, api.snapshot_length(receipt_handle, _MAX_MARKER))
                    current = _parse(
                        receipt_raw, self.selection.location, self.selection.site_id, _SCHEMA_VERSION, additive=self.selection.additive,
                    )
                    grant_identity = None
                    if runtime is None:
                        grant_handle, grant_identity = _open_control_file(
                            control, api, acl, grant_path, checked, raw_writer=False,
                        )
                        grant_raw = api.read_snapshot(grant_handle, api.snapshot_length(grant_handle, _MAX_MARKER))
                        _parse_grant(grant_raw, current)
                if current != self.receipt:
                    raise PermissionError("persistent Catalog writer approval is stale")
                directory = root.canonical_root / str(self.receipt.site_id)
                marker = directory / _ADDITIVE_MARKER if self.selection.additive else root.canonical_root / _MARKER
                with ExitStack() as checked:
                    marker_handle, marker_id = api.open_checked(
                        marker, checked, directory=False, read_control=True, snapshot_reader=True,
                    )
                    acl.check(marker_handle, protected=False)
                    raw_marker = api.read_snapshot(marker_handle, api.snapshot_length(marker_handle, _MAX_MARKER))
                if hashlib.sha256(raw_marker).hexdigest() != self.receipt.ready_marker_sha256:
                    raise PermissionError("persistent Catalog writer marker is stale")
                marker_value = _parse_marker(raw_marker, self.enrollment, root.volume_id, root.file_id)
                directory = root.canonical_root / str(self.receipt.site_id)
                directory_handle, directory_id = api.open_checked(
                    directory, held, directory=True, read_control=True,
                )
                acl.check(directory_handle, protected=False)
                static = directory / "static.sqlite3"
                with ExitStack() as checked:
                    static_handle, static_id = api.open_checked(
                        static, checked, directory=False, read_control=True, snapshot_reader=True,
                    )
                    acl.check(static_handle, protected=False)
                    # Like the read-only native Catalog, only inspect the SQLite
                    # header here. The logical Static snapshot digest below still
                    # verifies the entire approved generation; large real sites
                    # must not be rejected or loaded into memory for this prefix.
                    length = api.snapshot_length(static_handle, 1 << 50)
                    static_bytes = next(api.snapshot_chunks(static_handle, length), b"")
                _no_live_journals(static)
                _rollback_header(static_bytes)
                site = PersistentIntegerSite(root.canonical_root, self.receipt.site_id)
                site.verify_ready()
                if hashlib.sha256(_static_snapshot(site)).hexdigest() != marker_value["static_snapshot_sha256"]:
                    raise PermissionError("persistent Catalog database is not the approved generation")
                if runtime is not None and bytes(static_id.file_id).hex() != runtime.pins.static_file_id:
                    raise PermissionError("ordinary metadata Static identity changed")
                session = PersistentCatalogWriteSession(
                    enrollment=self.enrollment, selection=self.selection, site=site, root=root,
                    control=control, api=api, acl=acl,
                    held=held, marker=marker, marker_id=marker_id,
                    directory_id=directory_id, static_id=static_id,
                    marker_value=marker_value, receipt=self.receipt,
                    receipt_id=receipt_identity.file_id,
                    grant_id=None if grant_identity is None else grant_identity.file_id,
                    dependent_ids=dependent_ids, additive_verify=additive_verify,
                    runtime_pins=None if runtime is None else runtime.pins,
                    launch_id=self.launch_id,
                )
                try:
                    yield session
                finally:
                    import sys
                    original_error = sys.exc_info()[1]
                    if runtime is not None and session.receipt != self.receipt:
                        try:
                            if session.pending_publication is None:
                                runtime.accept_static_successor(self.receipt, session.receipt)
                            else:
                                runtime.accept_static_successor(self.receipt, session.receipt, recoverable_publication=True)
                        except BaseException as exc:
                            session.stop_unaccepted_successor()
                            raise PersistentCatalogWriteBlocked(
                                "ordinary metadata writer stopped after an unconfirmed successor"
                            ) from exc
                    # Independently verify and release the retained dependent
                    # roster/receipt/marker handles before releasing the native
                    # primary guard. On an uncertain postcheck, block only the
                    # exact published primary marker; never rewrite a dependent.
                    try:
                        dependencies.close()
                    except BaseException as exc:
                        if runtime is not None and session.receipt != self.receipt:
                            session.stop_unaccepted_successor()
                            raise PersistentCatalogWriteBlocked(
                                "ordinary metadata writer stopped after unconfirmed dependent postcheck"
                            ) from exc
                        if original_error is None:
                            raise
                    if original_error is None and session.pending_publication is not None:
                        from netconsole.backend.v2_product_static_publication import retire_pending_publication

                        retire_pending_publication(control, session.pending_publication)

@dataclass(slots=True)
class PersistentCatalogWriteSession:
    enrollment: TrustedV2CatalogEnrollment
    selection: ApprovedCatalogSelection
    site: PersistentIntegerSite
    root: object
    control: object
    api: _Win32
    acl: _PrivateCaptureAcl
    held: ExitStack
    marker: Path
    marker_id: object
    directory_id: object
    static_id: object
    marker_value: dict[str, object]
    receipt: ApprovedCatalogReceipt
    receipt_id: object
    grant_id: object | None
    dependent_ids: frozenset[int] | None = None
    additive_verify: Callable[[], None] | None = None
    runtime_pins: object | None = None
    launch_id: str | None = None
    pending_publication: PendingStaticPublication | None = field(default=None, init=False, repr=False)
    _lock: RLock = field(default_factory=RLock, repr=False)
    _failed: bool = field(default=False, init=False, repr=False)

    def is_available(self, lease_active: Callable[[], bool] | None = None) -> bool:
        """Report whether this trusted session can still accept a mutation."""
        with self._lock:
            if self._failed:
                return False
            try:
                if lease_active is not None and not lease_active():
                    self._failed = True
                    return False
                with ExitStack() as checked:
                    marker_handle, marker_identity = self.api.open_checked(
                        self.marker, checked, directory=False, read_control=True, snapshot_reader=True,
                    )
                    self.acl.check(marker_handle, protected=False)
                    if bytes(marker_identity.file_id) != bytes(self.marker_id.file_id):
                        raise PermissionError("persistent Catalog marker identity changed")
                    receipt_handle, _ = _open_control_file(
                        self.control, self.api, self.acl, self.control.canonical_root / _RECEIPT,
                        checked, expected_id=self.receipt_id, raw_writer=False,
                    )
                    grant_handle = self._open_grant(checked, raw_writer=False)
                    self._validate_live_state(
                        self._read_handle(marker_handle),
                        self._read_handle(receipt_handle),
                        self._read_grant(grant_handle),
                    )
                if hashlib.sha256(_static_snapshot(self.site)).hexdigest() != self.receipt.static_snapshot_sha256:
                    raise PermissionError("persistent Catalog database changed outside the approved writer")
                self._verify_dependent_namespace()
                return True
            except Exception:
                self._failed = True
                return False

    def mutate(
        self, operation, *, device_metadata=False, managed_transfer=False, organization_retirement=False,
        unattended_plan=False, unattended_ac_plan=False, unattended_switch_plan=False, unattended_dedicated_plan=False,
        unattended_plan_generation=False, unattended_radio_plan=False, device_engineering=False,
        device_replacement=False, recover_replacement=False, fit_ap_segment_periods=False, management_address_periods=False,
        fit_ap_point_metadata=False, vehicle_operating_scope=False, device_organization_periods=False,
        fit_ap_controller_history=False, fit_ap_mac_periods=False, management_address_role_swaps=False,
        fit_ap_discovery_replacement=False, fit_ap_address_change=False,
    ):
        """Run one DB transaction and publish its generation under one native gate."""
        if (not callable(operation) or any(type(flag) is not bool for flag in (
                device_metadata, managed_transfer, organization_retirement, unattended_plan, unattended_ac_plan,
                unattended_switch_plan, unattended_dedicated_plan, unattended_plan_generation, unattended_radio_plan,
                device_engineering, device_replacement, recover_replacement,
                fit_ap_segment_periods,
                management_address_periods, fit_ap_point_metadata, vehicle_operating_scope, device_organization_periods,
                fit_ap_controller_history, fit_ap_mac_periods, management_address_role_swaps,
                fit_ap_discovery_replacement, fit_ap_address_change,
        ))
                or (unattended_ac_plan or unattended_switch_plan or unattended_dedicated_plan
                    or unattended_plan_generation or unattended_radio_plan) and not unattended_plan
                or recover_replacement and not device_replacement or fit_ap_mac_periods and device_replacement
                or fit_ap_discovery_replacement and not (fit_ap_controller_history and fit_ap_mac_periods and device_metadata)
                or fit_ap_address_change and (not management_address_periods or device_replacement
                                              or fit_ap_mac_periods or management_address_role_swaps)
                or management_address_role_swaps and (device_replacement or fit_ap_mac_periods or management_address_periods)):
            raise TypeError("persistent Catalog mutation requires a callable and exact metadata intent")
        with self._lock:
            self._ensure_open()
            if self.pending_publication is not None:
                raise PersistentCatalogWriteBlocked("pending Static publication requires writer completion")
            with ExitStack() as writing:
                marker_handle, marker_identity = self.api.open_checked(
                    self.marker, writing, directory=False, read_control=True, raw_writer=True,
                )
                self.acl.check(marker_handle, protected=False)
                if bytes(marker_identity.file_id) != bytes(self.marker_id.file_id):
                    raise PermissionError("persistent Catalog marker identity changed")
                receipt_handle, receipt_identity = _open_control_file(
                    self.control, self.api, self.acl, self.control.canonical_root / _RECEIPT,
                    writing, expected_id=self.receipt_id, raw_writer=True,
                )
                grant_handle = self._open_grant(writing, raw_writer=True)
                self._verify_dependent_namespace()
                marker_raw = self._read_handle(marker_handle)
                receipt_raw = self._read_handle(receipt_handle)
                grant_raw = self._read_grant(grant_handle)
                self._validate_live_state(marker_raw, receipt_raw, grant_raw)
                if hashlib.sha256(_static_snapshot(self.site)).hexdigest() != self.receipt.static_snapshot_sha256:
                    raise PermissionError("persistent Catalog database changed outside the approved writer")
                # Refuse an exhausted generation before the business write.
                require_id(self.marker_value.get("catalog_generation", 0) + 1)
                metadata_before = self._metadata_extension_present()
                retire_before = self._organization_retirement_present()
                plan_before = self._unattended_plan_state()
                if unattended_plan_generation and plan_before[1] is None:
                    raise ValueError("saved unattended plan changed; refresh before deleting")
                engineering_before = self._engineering_extension_present()
                with closing(self.site._open("static")) as db:
                    replacement_before = replacement_schema_present(db)
                    segment_periods_before = fit_ap_segment_period_schema_present(db)
                    address_periods_before = management_address_period_schema_present(db)
                    address_generations_before = management_address_generation_schema_present(db)
                    address_role_swaps_before = management_address_role_swap_schema_present(db)
                    point_metadata_before = fit_ap_point_metadata_schema(db)
                    vehicle_scope_before = vehicle_operating_scope_schema_present(db)
                    device_org_periods_before = device_organization_period_schema_present(db)
                    controller_history_before = fit_ap_controller_history_schema_present(db)
                    mac_periods_before = fit_ap_mac_period_schema_present(db)
                new_extensions = [
                    name for requested, present, name in (
                        (unattended_plan, plan_before[0], "unattended-plan"),
                        (unattended_ac_plan and plan_before[0], plan_before[2], "unattended-ac-plan"),
                        (unattended_switch_plan and plan_before[0], plan_before[3], "unattended-switch-plan"),
                        (unattended_dedicated_plan and plan_before[0], plan_before[4], "unattended-dedicated-plan"),
                        (unattended_plan_generation, plan_before[5], "unattended-plan-generation"),
                        (unattended_radio_plan and plan_before[0], plan_before[7], "unattended-radio-plan"),
                        (device_engineering, engineering_before, "device-engineering"),
                        (organization_retirement, retire_before, "organization-retirement"),
                        (device_metadata, metadata_before, "device-metadata"),
                    ) if requested and not present
                ]
                if new_extensions:
                    self._backup_before_device_metadata(marker_raw, receipt_raw, extension="+".join(new_extensions))
                    self._backup_before_device_metadata(marker_raw,receipt_raw,extension="organization-retirement")
                elif device_metadata and not metadata_before:
                    self._backup_before_device_metadata(marker_raw,receipt_raw)
                if (device_replacement or fit_ap_discovery_replacement) and not replacement_before:
                    self._backup_before_device_metadata(marker_raw, receipt_raw, extension="device-replacement")
                committed = False
                segment_period_schema_approved = False
                address_period_schema_approved = False
                address_generation_schema_approved = False
                address_role_swap_schema_approved = False
                point_schema_approved = None
                vehicle_scope_approved = False
                device_org_periods_approved = False
                controller_history_approved = False
                mac_periods_approved = False
                publication_options = {}
                if recover_replacement or fit_ap_mac_periods or management_address_role_swaps or fit_ap_address_change:
                    from netconsole.backend.v2_product_static_publication import stage_pending_publication

                    operation_kind = (DEVICE_REPLACEMENT if recover_replacement else FIT_AP_MAC_PERIOD
                                      if fit_ap_mac_periods else FIT_AP_ADDRESS_CHANGE
                                      if fit_ap_address_change else MANAGEMENT_ADDRESS_ROLE_SWAP)

                    def before_commit(snapshot):
                        self._verify_dependent_namespace()
                        self.pending_publication = stage_pending_publication(
                            self, marker_raw, receipt_raw, hashlib.sha256(snapshot).hexdigest(), operation_kind,
                        )

                    publication_options["before_commit"] = before_commit
                try:
                    try:
                        if fit_ap_controller_history and fit_ap_mac_periods:
                            try:
                                result = operation(self.site, allow_history_schema=False,
                                                   allow_mac_period_schema=False, **publication_options)
                            except (FitApControllerHistorySchemaRequired, FitApMacPeriodSchemaRequired):
                                controller_history_approved = not controller_history_before
                                mac_periods_approved = not mac_periods_before
                                if not (controller_history_approved or mac_periods_approved):
                                    raise
                                self._backup_before_device_metadata(marker_raw, receipt_raw, extension="fit-ap-discovery")
                                result = operation(self.site, allow_history_schema=controller_history_approved,
                                                   allow_mac_period_schema=mac_periods_approved, **publication_options)
                        elif device_organization_periods:
                            result = operation(self.site, allow_organization_period_schema=False, **publication_options)
                        elif fit_ap_controller_history:
                            result = operation(self.site, allow_history_schema=False)
                        elif fit_ap_mac_periods:
                            result = operation(self.site, allow_mac_period_schema=False, **publication_options)
                        else:
                            result = operation(self.site, **publication_options)
                    except FitApControllerHistorySchemaRequired:
                        if not fit_ap_controller_history or controller_history_before:
                            raise
                        self._backup_before_device_metadata(marker_raw, receipt_raw, extension="fit-ap-controller-history")
                        controller_history_approved = True
                        result = operation(self.site, allow_history_schema=True)
                    except FitApMacPeriodSchemaRequired:
                        if not fit_ap_mac_periods or mac_periods_before:
                            raise
                        self._backup_before_device_metadata(marker_raw, receipt_raw, extension="fit-ap-mac-periods")
                        mac_periods_approved = True
                        result = operation(self.site, allow_mac_period_schema=True, **publication_options)
                    except DeviceOrganizationPeriodSchemaRequired:
                        if not device_organization_periods or device_org_periods_before:
                            raise
                        self._backup_before_device_metadata(marker_raw, receipt_raw, extension="device-organization-periods")
                        device_org_periods_approved = True
                        result = operation(self.site, allow_organization_period_schema=True, **publication_options)
                    except FitApSegmentPeriodSchemaRequired:
                        if not fit_ap_segment_periods or segment_periods_before:
                            raise
                        self._backup_before_device_metadata(marker_raw, receipt_raw, extension="fit-ap-segment-periods")
                        segment_period_schema_approved = True
                        result = operation(self.site, allow_period_schema=True)
                    except ManagementAddressPeriodSchemaRequired:
                        if (not management_address_periods
                                or (address_periods_before and address_generations_before)):
                            raise
                        extension = ("management-address-generations" if not address_generations_before
                                     else "management-address-periods")
                        self._backup_before_device_metadata(marker_raw, receipt_raw, extension=extension)
                        address_period_schema_approved = not address_periods_before
                        address_generation_schema_approved = not address_generations_before
                        result = operation(self.site, allow_period_schema=True, **publication_options)
                    except ManagementAddressRoleSwapSchemaRequired:
                        if not management_address_role_swaps or address_role_swaps_before:
                            raise
                        self._backup_before_device_metadata(marker_raw, receipt_raw, extension=MANAGEMENT_ADDRESS_ROLE_SWAP)
                        address_role_swap_schema_approved = True
                        result = operation(self.site, allow_role_swap_schema=True, **publication_options)
                    except FitApPointSchemaRequired as exc:
                        if not fit_ap_point_metadata or exc.schema <= point_metadata_before:
                            raise
                        extension = {
                            FIT_AP_POINT_METADATA_SNAPSHOT_SCHEMA: "fit-ap-point-metadata",
                            FIT_AP_STATION_OVERRIDE_SNAPSHOT_SCHEMA: "fit-ap-station-override",
                            FIT_AP_POINT_DIRECTION_SNAPSHOT_SCHEMA: "fit-ap-point-direction",
                        }[exc.schema]
                        self._backup_before_device_metadata(marker_raw, receipt_raw, extension=extension)
                        point_schema_approved = exc.schema
                        result = operation(self.site, allow_point_schema=True)
                    except VehicleOperatingScopeSchemaRequired:
                        if not vehicle_operating_scope or vehicle_scope_before:
                            raise
                        self._backup_before_device_metadata(marker_raw, receipt_raw, extension="vehicle-operating-scope")
                        vehicle_scope_approved = True
                        result = operation(self.site, allow_scope_schema=True)
                    committed = True
                    if publication_options and self.pending_publication is None:
                        raise PermissionError("mutation did not record its Static publication before commit")
                    if not metadata_before and self._metadata_extension_present() and not (device_metadata or organization_retirement):
                        raise PermissionError("unapproved Static device metadata extension publication")
                    if not retire_before and self._organization_retirement_present() and not organization_retirement:
                        raise PermissionError("unapproved Static organization retirement extension publication")
                    plan_after=self._unattended_plan_state()
                    if plan_before[0] and not plan_after[0] or not unattended_plan and plan_before!=plan_after:
                        raise PermissionError("unapproved saved unattended plan publication or removal")
                    if (plan_before[2] and not plan_after[2] or not plan_before[2] and plan_after[2] and not unattended_ac_plan):
                        raise PermissionError("unapproved saved unattended AC schema change")
                    if plan_before[3] != plan_after[3] and (not plan_after[3] or not unattended_switch_plan):
                        raise PermissionError("unapproved saved unattended switch schema change")
                    if plan_before[4] != plan_after[4] and (not plan_after[4] or not unattended_dedicated_plan):
                        raise PermissionError("unapproved saved unattended dedicated schema change")
                    if plan_before[7] != plan_after[7] and (not plan_after[7] or not unattended_radio_plan):
                        raise PermissionError("unapproved saved unattended MR radio schema change")
                    if unattended_plan_generation:
                        if (plan_after[1] is not None or not plan_after[5] or plan_after[6] != plan_before[6] + 1
                                or plan_after[2:5] != plan_before[2:5] or plan_after[7] != plan_before[7]
                                or type(result) is not int or result != plan_after[6]):
                            raise PermissionError("unapproved saved unattended plan deletion")
                    elif plan_before[5:7] != plan_after[5:7] or plan_before[1] is not None and plan_after[1] is None:
                        raise PermissionError("unapproved saved unattended plan generation change or deletion")
                    if not engineering_before and self._engineering_extension_present() and not device_engineering:
                        raise PermissionError("unapproved Static device engineering extension publication")
                    with closing(self.site._open("static")) as db:
                        replacement_after = replacement_schema_present(db)
                        segment_periods_after = fit_ap_segment_period_schema_present(db)
                        address_periods_after = management_address_period_schema_present(db)
                        address_generations_after = management_address_generation_schema_present(db)
                        address_role_swaps_after = management_address_role_swap_schema_present(db)
                        point_metadata_after = fit_ap_point_metadata_schema(db)
                        vehicle_scope_after = vehicle_operating_scope_schema_present(db)
                        device_org_periods_after = device_organization_period_schema_present(db)
                        controller_history_after = fit_ap_controller_history_schema_present(db)
                        mac_periods_after = fit_ap_mac_period_schema_present(db)
                    if (replacement_before and not replacement_after
                            or fit_ap_discovery_replacement and not replacement_after
                            or not replacement_before and replacement_after
                            and not (device_replacement or fit_ap_discovery_replacement)):
                        raise PermissionError("unapproved Static device replacement extension change")
                    if segment_periods_before != segment_periods_after and (not segment_periods_after or not segment_period_schema_approved):
                        raise PermissionError("unapproved Static FIT-AP segment period extension change")
                    if (address_periods_before != address_periods_after
                            and (not address_periods_after or not address_period_schema_approved)):
                        raise PermissionError("unapproved Static management address period extension change")
                    if (address_generations_before != address_generations_after
                            and (not address_generations_after or not address_generation_schema_approved)):
                        raise PermissionError("unapproved Static management address generation extension change")
                    if (address_role_swaps_before != address_role_swaps_after
                            and (not address_role_swaps_after or not address_role_swap_schema_approved)):
                        raise PermissionError("unapproved Static management address role swap extension change")
                    if point_metadata_before != point_metadata_after and point_metadata_after != point_schema_approved:
                        raise PermissionError("unapproved Static FIT-AP point metadata extension change")
                    if vehicle_scope_before != vehicle_scope_after and (not vehicle_scope_after or not vehicle_scope_approved):
                        raise PermissionError("unapproved Static vehicle operating scope extension change")
                    if device_org_periods_before != device_org_periods_after and (
                        not device_org_periods_after or not device_org_periods_approved
                    ):
                        raise PermissionError("unapproved Static device organization period extension change")
                    if controller_history_before != controller_history_after and (
                        not controller_history_after or not controller_history_approved
                    ):
                        raise PermissionError("unapproved Static FIT-AP controller history extension change")
                    if mac_periods_before != mac_periods_after and (not mac_periods_after or not mac_periods_approved):
                        raise PermissionError("unapproved Static FIT-AP MAC period extension change")
                    self._verify_dependent_namespace()
                    self._publish_generation(marker_handle, receipt_handle, grant_handle)
                    self._verify_dependent_namespace()
                    return result
                except BaseException as exc:
                    if not committed and (device_metadata or managed_transfer or organization_retirement
                                          or unattended_plan or device_engineering or device_replacement
                                          or fit_ap_segment_periods or management_address_periods or fit_ap_point_metadata
                                          or vehicle_operating_scope or device_organization_periods or fit_ap_controller_history
                                          or fit_ap_mac_periods or management_address_role_swaps):
                        # A SQLite commit may finish before an operation raises.
                        # Only independently unchanged Static may remain READY.
                        try:
                            committed = hashlib.sha256(_static_snapshot(self.site)).hexdigest() != self.receipt.static_snapshot_sha256
                        except BaseException:
                            committed = True
                    if committed:
                        self._stop_after_uncertain_commit(marker_handle)
                        raise PersistentCatalogWriteBlocked(
                            "persistent Catalog write stopped after an uncertain publication"
                        ) from exc
                    raise

    def _metadata_extension_present(self):
        from netconsole.repositories.v2_integer_foundation import _DEVICE_METADATA_DDL,_verify_exact_table
        with closing(self.site._open("static")) as db:
            present=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_metadata'").fetchone() is not None
            if present:
                _verify_exact_table(db,"device_metadata",_DEVICE_METADATA_DDL,"Static device metadata")
            return present

    def _organization_retirement_present(self):
        from netconsole.repositories.v2_integer_foundation import _verify_org_retirement_schema
        with closing(self.site._open("static")) as db:
            present=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='organization_retirements'").fetchone() is not None
            if present:
                _verify_org_retirement_schema(db)
            return present

    def _unattended_plan_state(self):
        from netconsole.repositories.v2_persistent_unattended_plan import (
            _ac_plan_schema_present, _dedicated_plan_schema_present, _plan_generation_schema_present,
            _radio_plan_schema_present, _read_plan, _read_plan_generation, _switch_plan_schema_present,
            _unattended_schema_present,
        )
        with closing(self.site._open("static")) as db:
            db.execute("BEGIN")
            present=_unattended_schema_present(db)
            return (present, _read_plan(db,self.site.site_id,present=present),
                    _ac_plan_schema_present(db), _switch_plan_schema_present(db), _dedicated_plan_schema_present(db),
                    _plan_generation_schema_present(db), _read_plan_generation(db, self.site.site_id),
                    _radio_plan_schema_present(db))

    def _engineering_extension_present(self):
        from netconsole.repositories.v2_integer_foundation import _DEVICE_ENGINEERING_DDL,_verify_exact_table
        with closing(self.site._open("static")) as db:
            present=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='device_engineering_attributes'").fetchone() is not None
            if present:
                _verify_exact_table(db,"device_engineering_attributes",_DEVICE_ENGINEERING_DDL,"Static device engineering attributes")
            return present

    def _backup_before_device_metadata(self, marker_raw, receipt_raw, *, extension="device-metadata"):
        """First extension upgrade only: preserve exact closed Static and authority bytes.

        The current marker/receipt and site guard are already held exclusively.
        No automatic restore or overwrite; any ambiguous existing evidence blocks
        the new upgrade while preserving the prior site.
        """
        from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
        from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
        static=self.site.directory/"static.sqlite3"
        with ExitStack() as held:
            handle, file_id=_pin_raw_object(self.root,static,held)
            if file_id!=bytes(self.static_id.file_id).hex():
                raise PermissionError("device metadata backup Static identity changed")
            _no_live_journals(static)
            with closing(self.site._open("static")) as db:
                if db.execute("PRAGMA quick_check").fetchall()!=[("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise PermissionError("device metadata backup original Static integrity failed")
            length=self.root.api.snapshot_length(handle,_MAX_DEVICE_METADATA_BACKUP)
            raw=self.root.api.read_snapshot(handle,length)
            if len(raw)!=length:
                raise PermissionError("device metadata backup source readback incomplete")
            _rollback_header(raw)
            _no_live_journals(static)
        stem=f"{extension}-before-{self.receipt.site_id}-{self.receipt.ready_marker_sha256}"
        backup=self.control.canonical_root/(stem+".sqlite3")
        proof=self.control.canonical_root/(stem+".json")
        forbidden={self.control.file_id,self.root.file_id,file_id,bytes(self.marker_id.file_id).hex(),
                   bytes(self.receipt_id).hex()}
        def exact_file(path,payload,limit,*,allow_create=True):
            with ExitStack() as reading:
                try:
                    reader,identity=_pin_raw_object(self.control,path,reading)
                except FileNotFoundError:
                    if not allow_create:
                        raise PermissionError("device metadata backup evidence exists but source image missing")
                    with ExitStack() as writing:
                        out,created=_create_file(self.control,path,writing,forbidden)
                        _write_marker_handle(out,payload)
                    reader,identity=_pin_raw_object(self.control,path,reading)
                    if created!=identity:
                        raise PermissionError("device metadata backup native identity changed")
                if identity in forbidden or self.control.api.read_snapshot(reader,self.control.api.snapshot_length(reader,limit))!=payload:
                    raise PermissionError("device metadata backup differs from exact approved image")
                forbidden.add(identity)
                return identity
        # Never recreate a missing image underneath an already-issued proof.
        proof_exists=proof.exists()
        backup_id=exact_file(backup,raw,_MAX_DEVICE_METADATA_BACKUP,allow_create=not proof_exists)
        evidence=json.dumps({"kind":f"netconsole-v2-{extension}-before","schema":1,
            "site_id":str(self.receipt.site_id),"static_file_id":file_id,"backup_file_id":backup_id,
            "backup_bytes":length,"backup_sha256":hashlib.sha256(raw).hexdigest(),
            "marker":marker_raw.decode("utf-8"),"receipt":receipt_raw.decode("utf-8")},
            sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
        exact_file(proof,evidence,2*_MAX_MARKER+2048)

    def refresh_generation(self) -> str:
        """Publish a pre-committed generation through the same stopped-on-failure gate."""
        with self._lock:
            self._ensure_open()
            with ExitStack() as writing:
                marker_handle, marker_identity = self.api.open_checked(
                    self.marker, writing, directory=False, read_control=True, raw_writer=True,
                )
                self.acl.check(marker_handle, protected=False)
                if bytes(marker_identity.file_id) != bytes(self.marker_id.file_id):
                    raise PermissionError("persistent Catalog marker identity changed")
                receipt_handle, _ = _open_control_file(
                    self.control, self.api, self.acl, self.control.canonical_root / _RECEIPT,
                    writing, expected_id=self.receipt_id, raw_writer=True,
                )
                grant_handle = self._open_grant(writing, raw_writer=True)
                self._validate_live_state(
                    self._read_handle(marker_handle), self._read_handle(receipt_handle), self._read_grant(grant_handle),
                )
                try:
                    self._verify_dependent_namespace()
                    digest = self._publish_generation(marker_handle, receipt_handle, grant_handle)
                    self._verify_dependent_namespace()
                    return digest
                except BaseException as exc:
                    self._stop_after_uncertain_commit(marker_handle)
                    raise PersistentCatalogWriteBlocked(
                        "persistent Catalog generation stopped after an uncertain publication"
                    ) from exc

    def _publish_generation(self, marker_handle, receipt_handle, grant_handle) -> str:
        """Write all durable approvals while their exact native handles are held."""
        directory = self.site.directory
        static = directory / "static.sqlite3"
        _no_live_journals(static)
        snapshot = _static_snapshot(self.site)
        digest = hashlib.sha256(snapshot).hexdigest()
        if digest == self.receipt.static_snapshot_sha256:
            # A semantic no-op is not a new primary revision and must not
            # consume an ordinal or create a duplicate forward proof.
            return digest
        receipt_raw = self._read_handle(receipt_handle)
        if _parse(receipt_raw, self.selection.location, self.site.site_id, _SCHEMA_VERSION,
                  additive=self.selection.additive) != self.receipt:
            raise PermissionError("persistent Catalog writer receipt changed during update")
        marker_raw, updated_receipt = catalog_successor_bytes(self.marker_value, receipt_raw, digest)
        if self.pending_publication is not None:
            pending = json.loads(self.pending_publication.payload)
            if (pending["next_marker"].encode(), pending["next_receipt"].encode()) != (marker_raw, updated_receipt):
                raise PermissionError("committed mutation differs from its approved Static publication")
        _write_marker_handle(marker_handle, marker_raw)
        ready_digest = hashlib.sha256(marker_raw).hexdigest()
        _write_marker_handle(receipt_handle, updated_receipt)
        if grant_handle is not None:
            grant = _parse_grant(self._read_grant(grant_handle), self.receipt)
            grant["ready_marker_sha256"] = ready_digest
            updated_grant = json.dumps(grant, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            _write_marker_handle(grant_handle, updated_grant)
        if self._read_handle(marker_handle) != marker_raw or self._read_handle(receipt_handle) != updated_receipt:
            raise OSError("persistent Catalog approval publication could not be verified")
        updated_receipt = ApprovedCatalogReceipt(
            self.receipt.root, self.receipt.root_volume_id, self.receipt.root_file_id,
            self.receipt.site_id, self.receipt.site_schema, digest, ready_digest,
            self.receipt.primary_site_id, self.receipt.primary_ready_marker_sha256,
        )
        if grant_handle is not None and _parse_grant(self._read_grant(grant_handle), updated_receipt)["ready_marker_sha256"] != ready_digest:
            raise OSError("persistent Catalog write grant publication could not be verified")
        self.marker_value = json.loads(marker_raw)
        self.receipt = updated_receipt
        return digest

    def _verify_dependent_namespace(self) -> None:
        # Called only while the primary READY marker is held as native
        # raw_writer; legitimate additive publication must pin it read-only.
        if self.additive_verify is not None:
            self.additive_verify()
            return
        if self.dependent_ids is None:
            _require_no_additive_successor(self.site.root, self.site.site_id)
            return
        from netconsole.backend.v2_product_primary_anchor import primary_dependent_ids
        if primary_dependent_ids(self.site.root, self.site.site_id) != self.dependent_ids:
            raise PermissionError("primary dependent namespace changed before publication")

    def _read_handle(self, handle) -> bytes:
        self.api.rewind(handle)
        return self.api.read_snapshot(handle, self.api.snapshot_length(handle, _MAX_MARKER))

    def _validate_live_state(self, marker_raw: bytes, receipt_raw: bytes, grant_raw: bytes) -> None:
        if hashlib.sha256(marker_raw).hexdigest() != self.receipt.ready_marker_sha256:
            raise PermissionError("persistent Catalog marker changed during writer lease")
        _parse_marker(
            marker_raw, self.enrollment, self.root.volume_id, self.root.file_id,
            expected_snapshot=self.receipt.static_snapshot_sha256,
        )
        current = _parse(receipt_raw, self.selection.location, self.selection.site_id, _SCHEMA_VERSION, additive=self.selection.additive)
        if current != self.receipt:
            raise PermissionError("persistent Catalog writer receipt changed during update")
        if self.grant_id is not None:
            _parse_grant(grant_raw, self.receipt)

    def _open_grant(self, held, *, raw_writer):
        if self.grant_id is None:
            return None
        return _open_control_file(
            self.control, self.api, self.acl, self.control.canonical_root / _GRANT,
            held, expected_id=self.grant_id, raw_writer=raw_writer,
        )[0]

    def _read_grant(self, handle):
        return b"" if handle is None else self._read_handle(handle)

    def _ensure_open(self) -> None:
        if self._failed:
            raise PersistentCatalogWriteBlocked("persistent Catalog writer is stopped")

    def stop_unaccepted_successor(self) -> None:
        """Block only the exact just-published marker; never clobber a changed one."""
        self._failed = True
        try:
            with ExitStack() as held:
                handle, identity = self.api.open_checked(
                    self.marker, held, directory=False, read_control=True, raw_writer=True,
                )
                self.acl.check(handle, protected=False)
                if (bytes(identity.file_id) == bytes(self.marker_id.file_id)
                        and hashlib.sha256(self._read_handle(handle)).hexdigest() == self.receipt.ready_marker_sha256):
                    self._stop_after_uncertain_commit(handle)
        except (OSError, ValueError, RuntimeError):
            # The old runtime receipt cannot admit a different marker.
            pass

    def _stop_after_uncertain_commit(self, marker_handle) -> None:
        self._failed = True
        try:
            blocked = {**self.marker_value, "state": "INCOMPLETE"}
            raw = json.dumps(blocked, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            _write_marker_handle(marker_handle, raw)
        except BaseException:
            pass


def _parse_marker(
    raw: bytes, enrollment: TrustedV2CatalogEnrollment, volume: str, root_id: str, *,
    expected_snapshot: str | None = None,
) -> dict[str, object]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PermissionError("persistent Catalog marker is invalid") from exc
    if enrollment.primary_site_id is not None:
        from dataclasses import replace
        _ready_marker(replace(enrollment, approved_ready_marker_sha256=hashlib.sha256(raw).hexdigest(),
                            approved_snapshot_sha256=enrollment.approved_snapshot_sha256 if expected_snapshot is None else expected_snapshot),
                      raw,volume,root_id)
        return value
    if (
        type(value) is not dict or value.get("kind") != "netconsole-v2-persistent"
        or value.get("schema") != 1 or value.get("profile") != "integer-v2"
        or ("catalog_generation" in value and (
            type(value["catalog_generation"]) is not int or not 1 <= value["catalog_generation"] <= (1 << 63) - 1
        ))
        or value.get("state") != "READY" or type(value.get("site_schema")) is not int
        or value.get("site_schema") != enrollment.site_schema
        or decode_id(value.get("site_id")) != enrollment.site_id
        or value.get("root_volume_id") != volume or value.get("root_file_id") != root_id
        or value.get("static_snapshot_sha256") != (
            enrollment.approved_snapshot_sha256 if expected_snapshot is None else expected_snapshot
        )
        or json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode() != raw
    ):
        raise PermissionError("persistent Catalog marker does not match the approved scope")
    return value


def _volume_id(value: object) -> str:
    return f"{int(value):016x}"


def _open_control_file(
    control, api: _Win32, acl: _PrivateCaptureAcl, path: Path, stack: ExitStack, *,
    expected_id: object | None = None, raw_writer: bool,
):
    if path.parent != control.canonical_root:
        raise PermissionError("persistent Catalog control path escaped its pinned profile")
    handle, identity = api.open_checked(
        path, stack, directory=False, read_control=True,
        raw_writer=raw_writer, snapshot_reader=not raw_writer,
    )
    acl.check(handle, protected=False)
    if _volume_id(identity.volume) != control.volume_id or (
        expected_id is not None and bytes(identity.file_id) != bytes(expected_id.file_id if hasattr(expected_id, "file_id") else expected_id)
    ):
        raise PermissionError("persistent Catalog control identity changed")
    return handle, identity


def _parse_grant(raw: bytes, receipt: ApprovedCatalogReceipt) -> dict[str, object]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PermissionError("persistent Catalog writer grant is invalid") from exc
    if (
        type(value) is not dict
        or value.keys() != {"kind", "schema", "site_id", "root_volume_id", "root_file_id", "ready_marker_sha256"}
        or value["kind"] != "netconsole-v2-product-catalog-write-approval"
        or value["schema"] != 1
        or value["site_id"] != str(receipt.site_id)
        or value["root_volume_id"] != receipt.root_volume_id
        or value["root_file_id"] != receipt.root_file_id
        or value["ready_marker_sha256"] != receipt.ready_marker_sha256
        or json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode() != raw
    ):
        raise PermissionError("persistent Catalog writer grant changed during update")
    return value


__all__ = ["PersistentCatalogWriteBlocked", "PersistentCatalogWriteOwner", "PersistentCatalogWriteSession"]
