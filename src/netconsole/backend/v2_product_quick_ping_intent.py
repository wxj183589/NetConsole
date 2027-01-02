"""Explicit local operator preview/staging of preparation intent; never admit or collect."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from ipaddress import ip_address
import json
from pathlib import Path
from time import time

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import _GUARD
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import _require_history_schema
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend.v2_product_quick_ping_prepare import _GRANT, _INTENT, _INTENT_FIELDS, _require_current_intent
from netconsole.backend.v2_product_quick_ping_approval import _REQUEST_FIELDS
from netconsole.core.v2_integer_identity import encode_id, require_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment, open_pinned_catalog_scope
from netconsole.repositories.v2_persistent_quick_ping_admission import (
    QuickPingAdmission, _current_target_address, _unused_quick_ping_admission,
)
from netconsole.storage.v2_catalog_operator_receipt import (
    _protected_profile, read_approved_catalog_receipt, read_fixed_catalog_selection,
)
from netconsole.storage.v2_host_operator_approval import _MAX_PRODUCT_GRANT
from netconsole.storage.v2_persistent_bootstrap import pin_persistent_windows_root

_TTL_SECONDS = 900


class _PreparationPrerequisiteUnavailable(PermissionError):
    """A missing prerequisite, not permission to construct it automatically."""


def _validate_scope(request, address, slot_count):
    if type(request) is not QuickPingAdmission or type(address) is not str:
        raise ValueError("explicit integer Quick Ping target and canonical IP required")
    parsed = ip_address(address)
    if str(parsed) != address or parsed.is_unspecified or parsed.is_multicast:
        raise ValueError("Quick Ping requires a usable canonical literal address")
    if type(slot_count) is not int or not 4 <= slot_count <= 8:
        raise ValueError("Quick Ping requires four to eight bounded Raw slots")


def _require_absent(control, path):
    with ExitStack() as held:
        try:
            _pin_raw_object(control, path, held)
        except FileNotFoundError:
            return
    raise FileExistsError("Quick Ping preparation intent or grant already exists; preserve evidence")


def _verify_target(site, request, address):
    current = _current_target_address(site, request)
    if current is None or str(ip_address(current)) != address:
        raise _PreparationPrerequisiteUnavailable("CURRENT_STATIC_TARGET_OR_SOURCE_BINDING_UNAVAILABLE")
    if not _unused_quick_ping_admission(site, request):
        raise _PreparationPrerequisiteUnavailable("ADMISSION_ALREADY_CONSUMED")


@contextmanager
def _hold_intent_scope(operator: Path, request: QuickPingAdmission, address: str, slot_count: int):
    _validate_scope(request, address, slot_count)
    if operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed Quick Ping operator directory required")
    with _protected_profile(operator) as authority, ExitStack() as held_selection:
        _, selection_id = _pin_raw_object(authority, operator / "catalog-selection.json", held_selection)
        selection = read_fixed_catalog_selection(operator)
        if (
            selection.additive or selection.site_id != request.site_id
            or selection.location.directory != operator / "catalog-control"
        ):
            raise PermissionError("Quick Ping staging requires the explicitly selected primary site")
        location = selection.location
        with _protected_profile(location.directory) as control, ExitStack() as held_receipt:
            if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Quick Ping operator authority identity changed")
            _, receipt_id = _pin_raw_object(control, location.directory / "catalog-enrollment.json", held_receipt)
            receipt = read_approved_catalog_receipt(
                location, expected_site_id=request.site_id, expected_site_schema=_SCHEMA_VERSION,
            )
            if (
                receipt.primary_site_id is not None or receipt.site_id != request.site_id
                or receipt.root.is_relative_to(location.directory) or location.directory.is_relative_to(receipt.root)
                or (receipt.root_volume_id, receipt.root_file_id) == (control.volume_id, control.file_id)
            ):
                raise PermissionError("Quick Ping receipt differs from primary independent enrollment")
            enrollment = TrustedV2CatalogEnrollment(
                receipt.root, receipt.site_id, receipt.ready_marker_sha256,
                receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
            )
            # The catalog boundary holds the exact closed four databases; a
            # separate root scope pins the actual independent identities for
            # the later collector. Not one DATA writer is opened here.
            with open_pinned_catalog_scope(enrollment) as site, pin_persistent_windows_root(enrollment.root) as root, ExitStack() as pins:
                if (root.volume_id, root.file_id) != (receipt.root_volume_id, receipt.root_file_id):
                    raise PermissionError("Quick Ping DATA root changed during preview")
                directory = enrollment.root / str(request.site_id)
                if site.directory != directory or site.site_id != request.site_id:
                    raise PermissionError("Quick Ping DATA catalog scope changed")
                _, directory_id = _pin_raw_object(root, directory, pins, directory=True)
                try:
                    guard, guard_id = _pin_raw_object(root, directory / _GUARD, pins)
                except FileNotFoundError as failure:
                    raise _PreparationPrerequisiteUnavailable("COLLECTOR_GUARD_ABSENT") from failure
                if root.api.snapshot_length(guard, 1) != 0:
                    raise _PreparationPrerequisiteUnavailable("COLLECTOR_GUARD_UNCONFIRMED")
                identities = {f"{domain}_file_id": _pin_raw_object(root, directory / f"{domain}.sqlite3", pins)[1]
                              for domain in ("static", "tasks", "history")}
                identities.update(guard_file_id=guard_id, raw_layer_id=_pin_raw_object(
                    root, directory / "raw", pins, directory=True,
                )[1])
                data_ids = {root.file_id, directory_id, *identities.values()}
                if len(data_ids) != 7:
                    raise PermissionError("Quick Ping DATA objects alias each other")
                _require_history_schema(site)
                _verify_target(site, request, address)
                control_ids = {authority.file_id, control.file_id, selection_id, receipt_id}
                if len(control_ids) != 4 or root.volume_id == control.volume_id and data_ids & control_ids:
                    raise PermissionError("Quick Ping DATA aliases protected CONTROL")
                forbidden = data_ids | control_ids
                record = dict(
                    kind="netconsole-v2-product-quick-ping-preparation", schema=1, site_id=str(receipt.site_id),
                    root_volume_id=receipt.root_volume_id, root_file_id=receipt.root_file_id,
                    ready_marker_sha256=receipt.ready_marker_sha256, role=request.role, approved_address=address,
                    slot_count=slot_count, **identities,
                    **{field: encode_id(getattr(request, field)) for field in _REQUEST_FIELDS},
                )
                _require_absent(control, location.directory / _INTENT)
                _require_absent(control, location.directory / _GRANT)
                yield selection, receipt, control, site, record, forbidden


def _describe(receipt, request, address, slot_count):
    return (
        f"Site {receipt.site_id}, root {json.dumps(str(receipt.root))}, device {request.device_id}, "
        f"address {request.address_id} ({request.role} {address})\n"
        f"Admission {request.admission_id}, source {request.source_id}, generation {request.generation_id}, "
        f"Raw slots {slot_count}, proposed validity {_TTL_SECONDS} seconds.\n"
        "Preview uses existing bindings and immutable DATA pins only. Staging never admits or starts collection."
    )


def preview_fixed_product_quick_ping_intent(operator, request, address, slot_count) -> str:
    with _hold_intent_scope(operator, request, address, slot_count) as (_s, receipt, _c, _site, _record, _ids):
        return _describe(receipt, request, address, slot_count)


def stage_fixed_product_quick_ping_intent(
    operator, request, address, slot_count, *, review: Callable[[str], None], confirm: Callable[[], bool],
) -> int:
    """Publish one new intent and empty grant slot only after explicit independent review."""
    with _hold_intent_scope(operator, request, address, slot_count) as (selection, receipt, control, site, record, forbidden):
        review(_describe(receipt, request, address, slot_count))
        if confirm() is not True:
            raise PermissionError("explicit Quick Ping preparation intent confirmation required")
        if (
            read_fixed_catalog_selection(operator) != selection
            or read_approved_catalog_receipt(
                selection.location, expected_site_id=request.site_id, expected_site_schema=_SCHEMA_VERSION,
            ) != receipt
        ):
            raise PermissionError("Quick Ping enrollment changed during review")
        _verify_target(site, request, address)
        profile = selection.location.directory
        intent, grant = profile / _INTENT, profile / _GRANT
        _require_absent(control, intent)
        _require_absent(control, grant)
        # Each CREATE_NEW is exclusive. On any unconfirmed publication retain
        # its files; never truncate, remove, or adopt an existing intent/slot.
        with ExitStack() as writer:
            handle, grant_id = _create_file(control, grant, writer, forbidden)
            _write_marker_handle(handle, b"")
        with ExitStack() as readers:
            handle, reopened = _pin_raw_object(control, grant, readers)
            if reopened != grant_id or control.api.snapshot_length(handle, 0) != 0:
                raise PermissionError("Quick Ping grant empty-slot readback unconfirmed")
            issued = int(time())
            record.update(grant_file_id=grant_id, issued_at_unix=issued, expires_at_unix=issued + _TTL_SECONDS)
            if record.keys() != _INTENT_FIELDS:
                raise ValueError("Quick Ping preparation intent fields changed")
            payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
            if len(payload) > _MAX_PRODUCT_GRANT:
                raise ValueError("Quick Ping preparation intent too large")
            _require_current_intent(record)
            with ExitStack() as writer:
                handle, intent_id = _create_file(control, intent, writer, forbidden | {grant_id})
                _write_marker_handle(handle, payload)
            handle, reopened = _pin_raw_object(control, intent, readers)
            if reopened != intent_id or control.api.read_snapshot(
                handle, control.api.snapshot_length(handle, len(payload)),
            ) != payload:
                raise PermissionError("Quick Ping preparation intent readback unconfirmed")
            _require_current_intent(record)
        return record["expires_at_unix"]


def _console_id(prompt):
    raw = input(prompt).strip()
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 19 or str(int(raw)) != raw:
        raise ValueError("explicit canonical integer ID required")
    return require_id(int(raw))


def run_local_intent_command(operator: Path, mode: str) -> None:
    """Called only from the fixed local interactive console dispatcher."""
    selected = read_fixed_catalog_selection(operator)
    if selected.additive:
        raise PermissionError("Quick Ping staging requires the primary site")
    print(f"Independently enrolled primary site: {selected.site_id}. Enter existing exact identities; no device discovery.")
    request = QuickPingAdmission(
        selected.site_id, _console_id("Unused admission ID: "), _console_id("Existing source ID: "),
        _console_id("Current source generation ID: "), _console_id("Device ID: "), _console_id("Management address ID: "),
        input("Address role (PRIMARY/BACKUP): ").strip(),
    )
    address = input("Exact management IP from approved Static: ").strip()
    slot_count = _console_id("Raw slot count (4-8): ")
    if mode == "--preview-intent":
        print(preview_fixed_product_quick_ping_intent(operator, request, address, slot_count))
        print("NETCONSOLE_V2_QUICK_PING_INTENT_PREVIEW; no intent or execution grant created.")
    elif mode == "--stage-intent":
        expiry = stage_fixed_product_quick_ping_intent(
            operator, request, address, slot_count, review=print,
            confirm=lambda: input("Stage this exact preparation intent (no collection)? Type CONFIRM INTENT: ") == "CONFIRM INTENT",
        )
        print(f"NETCONSOLE_V2_QUICK_PING_INTENT_STAGED expires_at_unix={expiry}; no execution grant or collection.")
        print("Verify with --verify-intent, then independently confirm with --confirm-prepare.")
    else:
        raise ValueError("unknown Quick Ping intent command")
