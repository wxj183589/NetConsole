"""Explicit Windows operator preparation for one pre-approved product Quick Ping."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes
import json
from ipaddress import ip_address
import os
from pathlib import Path
from sqlite3 import DatabaseError
import sys
from time import time
from uuid import UUID

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_integer_persistent_collector_lease import (
    ApprovedV2CollectorReservation, TrustedQuickPingApproval, TrustedQuickPingDispatchApproval,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    TrustedQuickPingPreparationApproval, _held_quick_ping_history, _require_history_schema,
    abandon_persistent_quick_ping_preparation, prepare_persistent_quick_ping,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_native import verify_bundled_quick_ping_tools
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import TrustedQuickPingRawSlot
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw_provision import (
    provision_persistent_quick_ping_raw,
)
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.backend.v2_product_quick_ping_approval import _FIELDS, _FILE_FIELDS, _REQUEST_FIELDS
from netconsole.core.v2_integer_identity import decode_id, encode_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_catalog import TrustedV2CatalogEnrollment
from netconsole.repositories.v2_persistent_quick_ping_admission import (
    AdmittedQuickPing, QuickPingAdmission, _current_target_address,
)
from netconsole.storage.v2_catalog_operator_receipt import _hex, read_approved_catalog_receipt, read_fixed_catalog_selection
from netconsole.storage.v2_host_operator_approval import _MAX_PRODUCT_GRANT, _hold_product_grant

_INTENT_MODES = frozenset({"--preview-intent", "--stage-intent"})
_MODES = frozenset({"--inspect-intent", "--verify-intent", "--confirm-prepare"}) | _INTENT_MODES
_PACKAGED_COMMAND = "--v2-quick-ping-prepare"
_INTENT = "product-quick-ping-preparation.json"
_GRANT = "product-quick-ping-approval.json"
_KIND = "netconsole-v2-product-quick-ping-approval"
_INTENT_FIELDS = (_FIELDS - {"task_id", "session_id", "raw_directory_id", "slots"}) | {
    "raw_layer_id", "grant_file_id", "slot_count", "issued_at_unix", "expires_at_unix",
}


class _ExpiredPreparationIntent(PermissionError):
    pass


class _PreparationDataMismatch(PermissionError):
    pass


def _require_current_intent(intent: dict) -> None:
    issued, expiry = intent["issued_at_unix"], intent["expires_at_unix"]
    now = time()
    if type(issued) is not int or type(expiry) is not int or not 0 < expiry - issued <= 3600:
        raise PermissionError("product Quick Ping preparation intent has an invalid validity window")
    if now >= expiry:
        raise _ExpiredPreparationIntent("product Quick Ping preparation intent expired")
    if now < issued:
        raise PermissionError("product Quick Ping preparation intent is not current")


@contextmanager
def _hold_preparation(
    operator: Path, *, write_grant: bool, observe: Callable[[str], None] | None = None,
):
    stage = observe or (lambda _: None)
    selection = read_fixed_catalog_selection(operator)
    if selection.additive:
        raise PermissionError("product Quick Ping preparation requires the fixed primary site")
    receipt = read_approved_catalog_receipt(
        selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
    )
    stage("intent")
    with _hold_product_grant(
        selection, receipt, filename=_INTENT,
        kind="netconsole-v2-product-quick-ping-preparation", fields=_INTENT_FIELDS,
    ) as (intent, control), ExitStack() as writer:
        stage("intent-time")
        _require_current_intent(intent)
        stage("intent-fields")
        native_ids = (*_FILE_FIELDS[:-1], "raw_layer_id", "grant_file_id")
        if (
            not all(_hex(intent[key], 32) for key in native_ids)
            or len({intent[key] for key in native_ids}) != len(native_ids)
            or type(intent["slot_count"]) is not int or not 4 <= intent["slot_count"] <= 8
        ):
            raise ValueError("invalid independently approved Quick Ping file allocation")
        enrollment = TrustedV2CatalogEnrollment(
            receipt.root, receipt.site_id, receipt.ready_marker_sha256,
            receipt.root_volume_id, receipt.root_file_id, receipt.static_snapshot_sha256,
        )
        request = QuickPingAdmission(
            receipt.site_id, *(decode_id(intent[key]) for key in _REQUEST_FIELDS), intent["role"],
        )
        reservation = ApprovedV2CollectorReservation(enrollment, intent["guard_file_id"])
        approval = TrustedQuickPingPreparationApproval(
            TrustedQuickPingApproval(reservation, intent["tasks_file_id"], request),
            intent["static_file_id"], intent["history_file_id"], intent["approved_address"],
        )
        stage("grant")
        destination = selection.location.directory / _GRANT
        handle, identity = control.api.open_checked(
            destination, writer, directory=False, read_control=True,
            raw_writer=write_grant, snapshot_reader=not write_grant,
        )
        control.acl.check(handle, protected=False)
        if (
            f"{int(identity.volume):016x}" != control.volume_id
            or bytes(identity.file_id).hex() != intent["grant_file_id"]
            or control.api.snapshot_length(handle, 0) != 0
        ):
            raise PermissionError("product Quick Ping grant slot differs or is already occupied")
        yield intent, control, handle, native_ids, approval


def _describe_preparation(approval: TrustedQuickPingPreparationApproval, intent: dict) -> str:
    request = approval.scope.approved_request
    root = approval.scope.reservation.enrollment.root
    return (
        f"Site {request.site_id}, root {json.dumps(str(root))}, device {request.device_id}, "
        f"address {request.address_id} ({request.role} {approval.approved_address})\n"
        f"Admission {request.admission_id}, source {request.source_id}, generation {request.generation_id}, "
        f"Raw slots {intent['slot_count']}, approval expiry Unix UTC {intent['expires_at_unix']}"
    )


def inspect_fixed_product_quick_ping(operator: Path) -> str:
    """Inspect exact protected approval and unused destination, never opening a writer."""
    return _read_preparation(operator, verify_data=False)


def _verify_preparation_data(approval: TrustedQuickPingPreparationApproval, raw_layer_id: str) -> None:
    """Check only the enrolled quiescent DATA set and exact independent Static target."""
    scope = approval.scope
    with _held_quick_ping_history(
        scope.reservation, scope.tasks_file_id, approval.history_file_id, writer=False,
        static_file_id=approval.static_file_id,
    ) as (site, root, held, _history):
        _require_history_schema(site)
        current = _current_target_address(site, scope.approved_request)
        if current is None or str(ip_address(current)) != approval.approved_address:
            raise _PreparationDataMismatch("approved Quick Ping management target no longer matches Static")
        _, actual_raw = _pin_raw_object(root, site.directory / "raw", held, directory=True)
        if actual_raw != raw_layer_id:
            raise _PreparationDataMismatch("approved Quick Ping Raw layer identity changed")


def verify_fixed_product_quick_ping(operator: Path) -> str:
    """Verify exact native DATA and pinned bundled tools without changing either."""
    return _read_preparation(operator, verify_data=True)


def _read_preparation(
    operator: Path, *, verify_data: bool, observe: Callable[[str], None] | None = None,
) -> str:
    stage = observe or (lambda _: None)
    with _hold_preparation(operator, write_grant=False, observe=observe) as (intent, _, _, _, approval):
        if verify_data:
            stage("data")
            _verify_preparation_data(approval, intent["raw_layer_id"])
            stage("tools")
            verify_bundled_quick_ping_tools()
        stage("intent-time")
        _require_current_intent(intent)
        scope = _describe_preparation(approval, intent)
        stage("close")
        return scope


def _read_only_preparation_status(operator: Path, *, verify_data: bool) -> tuple[str, str | None]:
    """Report the proved phase, never an untrusted path, value or exception detail."""
    phase = "selection"

    def observe(value: str) -> None:
        nonlocal phase
        phase = value

    try:
        scope = _read_preparation(operator, verify_data=verify_data, observe=observe)
    except _ExpiredPreparationIntent:
        return "INTENT_EXPIRED", None
    except _PreparationDataMismatch:
        return "DATA_MISMATCHED", None
    except (OSError, ValueError, RuntimeError, TypeError, DatabaseError) as failure:
        # A missing protective profile can race the receipt read; absence is
        # reported as unavailable too, never as proof about any other path.
        if phase == "intent" and isinstance(failure, FileNotFoundError):
            return "INTENT_ABSENT_OR_UNAVAILABLE", None
        if phase in ("intent", "intent-fields") and isinstance(failure, (ValueError, TypeError)):
            return "INTENT_INVALID_OR_MISMATCHED", None
        return {
            "selection": "SELECTION_UNCONFIRMED",
            "intent": "INTENT_UNCONFIRMED",
            "intent-time": "INTENT_INVALID_OR_NOT_CURRENT",
            "intent-fields": "INTENT_UNCONFIRMED",
            "grant": "GRANT_UNCONFIRMED_OR_OCCUPIED",
            "data": "DATA_UNCONFIRMED",
            "tools": "TOOLS_UNCONFIRMED",
            "close": "READBACK_UNCONFIRMED",
        }[phase], None
    return ("READY_FOR_EXPLICIT_PREPARE" if verify_data else "INTENT_INSPECTED_DATA_NOT_VERIFIED"), scope


def prepare_fixed_product_quick_ping(
    operator: Path, *, confirm: Callable[[TrustedQuickPingPreparationApproval], bool],
    review: Callable[[str], None] | None = None,
) -> AdmittedQuickPing:
    """Consume only an independent operator intent. Never launch or take UI input.

    The protected intent and pre-created zero-byte grant destination remain
    pinned throughout. Older or partially published grants are never changed.
    A proven pre-publication failure abandons exactly the admitted task.
    Unconfirmed publication or abandonment retains evidence; never auto-retry.
    """
    with _hold_preparation(operator, write_grant=True) as (intent, control, handle, native_ids, approval):
        _verify_preparation_data(approval, intent["raw_layer_id"])
        _require_current_intent(intent)
        if review is not None:
            review(_describe_preparation(approval, intent))
        if confirm(approval) is not True:
            raise PermissionError("product Quick Ping preparation requires explicit operator confirmation")

        _require_current_intent(intent)
        admitted = prepare_persistent_quick_ping(approval)
        try:
            start = TrustedQuickPingDispatchApproval(approval.scope, admitted, approval.approved_address)
            slots = provision_persistent_quick_ping_raw(
                start, approved_raw_layer_id=intent["raw_layer_id"], slot_count=intent["slot_count"],
            )
            if (
                type(slots) is not tuple or len(slots) != intent["slot_count"]
                or any(type(slot) is not TrustedQuickPingRawSlot or slot.start != start for slot in slots)
                or tuple(slot.sequence for slot in slots) != tuple(range(1, len(slots) + 1))
                or len({slot.directory_id for slot in slots}) != 1
            ):
                raise ValueError("native Quick Ping preparation returned unexpected Raw scope")
            identities = (
                *(intent[key] for key in native_ids),
                slots[0].directory_id,
                *(identity for slot in slots for identity in (slot.raw_file_id, slot.receipt_file_id)),
            )
            if len(set(identities)) != len(identities):
                raise ValueError("native Quick Ping preparation returned aliased Raw scope")
            grant = {key: intent[key] for key in _FIELDS & _INTENT_FIELDS}
            grant.update(
                kind=_KIND, task_id=encode_id(admitted.task_id), session_id=encode_id(admitted.session_id),
                raw_directory_id=slots[0].directory_id, slots=[[slot.raw_file_id, slot.receipt_file_id] for slot in slots],
            )
            data = json.dumps(grant, sort_keys=True, separators=(",", ":")).encode("utf-8")
            if len(data) > _MAX_PRODUCT_GRANT or control.api.snapshot_length(handle, 0) != 0:
                raise ValueError("product Quick Ping grant destination cannot be published")
            # The native reader's FILE_SHARE_READ-only policy cannot open while
            # this write handle is active. Flush and verify the same checked file.
            _require_current_intent(intent)
        except Exception as failure:
            # The original checked writer still exclusively pins the exact
            # grant object; only a proven empty slot *before publication*
            # permits the corresponding pending preparation to be abandoned.
            try:
                control.acl.check(handle, protected=False)
                if control.api.snapshot_length(handle, 0) == 0:
                    abandon_persistent_quick_ping_preparation(approval, admitted)
            except Exception:
                failure.add_note("Quick Ping preparation abandonment unconfirmed")
            raise
        # Once publication is attempted, preserve ambiguous state even if a
        # later check could observe zero bytes. Never retry over the slot.
        _write_marker_handle(handle, data)
        control.api.rewind(handle)
        if control.api.read_snapshot(handle, control.api.snapshot_length(handle, len(data))) != data:
            raise RuntimeError("product Quick Ping grant readback is unconfirmed")
        return admitted


def _windows_operator_directory() -> Path:
    """Get current user's RoamingAppData from Windows, not ambient APPDATA."""
    # Windows known-folder GUID is OS metadata, not a NetConsole identity.
    folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(UUID("3eb685db-65f9-4cf6-a03a-e3ef65729f3d").bytes_le)
    ole = ctypes.WinDLL("ole32")
    initialize = ole.CoInitializeEx
    initialize.argtypes = (ctypes.c_void_p, wintypes.DWORD)
    initialize.restype = ctypes.c_long
    if initialize(None, 2) not in (0, 1):  # COINIT_APARTMENTTHREADED
        raise OSError("Windows operator profile initialization unavailable")
    resolved = ctypes.c_void_p()
    try:
        get_path = ctypes.WinDLL("shell32").SHGetKnownFolderPath
        get_path.argtypes = (ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p))
        get_path.restype = ctypes.c_long
        if get_path(ctypes.byref(folder_id), 0, None, ctypes.byref(resolved)) != 0 or not resolved.value:
            raise OSError("Windows operator profile path unavailable")
        return Path(ctypes.wstring_at(resolved.value)) / "NetConsole-V2-Operator"
    finally:
        if resolved.value:
            ole.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
            ole.CoTaskMemFree.restype = None
            ole.CoTaskMemFree(resolved)
        ole.CoUninitialize()


def _local_operator_required() -> int:
    if sys.stderr is not None:
        print("NETCONSOLE_V2_QUICK_PING_PREPARATION_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if (
        sys.platform != "win32" or len(args) != 1 or args[0] not in _MODES
        or sys.stdin is None or not sys.stdin.isatty()
    ):
        return _local_operator_required()

    if args[0] in _INTENT_MODES and (
        sys.stdout is None or not sys.stdout.isatty()
        or os.environ.get("NETCONSOLE_RUNTIME_MODE") not in (None, "", "desktop", "desktop-packaged")
        or os.environ.get("NETCONSOLE_STORAGE_MODE") not in (None, "", "persistent")
        or any(os.environ.get(key) not in (None, "", "0") for key in (
            "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_ALLOW_PRODUCTION_WRITE",
        ))
        or any(os.environ.get(key) for key in (
            "NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT", "NETCONSOLE_PROJECT_ROOT", "NETCONSOLE_V2_TEST_HOME",
        ))
    ):
        return _local_operator_required()

    def confirm(_: TrustedQuickPingPreparationApproval) -> bool:
        return input("Prepare the independently approved one-shot Quick Ping (no collection now)? Type PREPARE: ") == (
            "PREPARE"
        )

    try:
        operator = _windows_operator_directory()
        if args[0] in _INTENT_MODES:
            from netconsole.backend.v2_product_quick_ping_intent import (
                _PreparationPrerequisiteUnavailable, run_local_intent_command,
            )
            try:
                run_local_intent_command(operator, args[0])
            except _PreparationPrerequisiteUnavailable as failure:
                print(f"NETCONSOLE_V2_QUICK_PING_{failure}", file=sys.stderr)
                return 1
            return 0
        if args[0] in {"--inspect-intent", "--verify-intent"}:
            verify_data = args[0] == "--verify-intent"
            status, scope = _read_only_preparation_status(operator, verify_data=verify_data)
            if scope is None:
                print(f"NETCONSOLE_V2_QUICK_PING_{status}", file=sys.stderr)
                return 1
            print(scope)
            print(f"NETCONSOLE_V2_QUICK_PING_{status}")
            if verify_data:
                print("Verified bundled fping files; they will be checked again at execution.")
                print("Recheck with --confirm-prepare and explicitly type PREPARE; verification is not authorization.")
            else:
                print("Use --verify-intent after closing the product; inspection alone does not preflight DATA or tools.")
            print("No data changed and no collection started.")
            return 0
        result = prepare_fixed_product_quick_ping(operator, confirm=confirm, review=print)
    except (OSError, ValueError, RuntimeError, TypeError, EOFError, DatabaseError):
        print("NETCONSOLE_V2_QUICK_PING_PREPARATION_UNCONFIRMED", file=sys.stderr)
        return 1
    print(f"NETCONSOLE_V2_QUICK_PING_PREPARED task={result.task_id} session={result.session_id}")
    return 0


def packaged_main() -> int:
    """Expose the same operator console in the exact frozen product backend."""
    args = sys.argv[1:]
    if (
        sys.platform != "win32" or len(args) != 2 or args[0] != _PACKAGED_COMMAND or args[1] not in _MODES
        or sys.stdin is None or not sys.stdin.isatty() or sys.stdout is None or not sys.stdout.isatty()
        or os.environ.get("NETCONSOLE_RUNTIME_MODE") not in (None, "", "desktop-packaged")
        or os.environ.get("NETCONSOLE_STORAGE_MODE") not in (None, "", "persistent")
        or any(os.environ.get(key) not in (None, "", "0") for key in (
            "NETCONSOLE_DEV_REAL_DATA", "NETCONSOLE_ALLOW_PRODUCTION_WRITE",
        ))
        or any(os.environ.get(key) for key in (
            "NETCONSOLE_DATA_ROOT", "NETCONSOLE_RUNTIME_ROOT", "NETCONSOLE_PROJECT_ROOT", "NETCONSOLE_V2_TEST_HOME",
        ))
    ):
        return _local_operator_required()
    # Reuse the exact installed/frozen layout check, not a caller's executable
    # or resource path. Import here because the product child uses our OS
    # Known Folder helper. This preflight never launches the product child.
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root

    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return _local_operator_required()
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main(args[1:])


if __name__ == "__main__":
    raise SystemExit(main())
