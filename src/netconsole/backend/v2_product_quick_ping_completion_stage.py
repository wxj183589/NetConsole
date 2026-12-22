"""Explicit local operator staging for one Quick Ping completion witness."""

from collections.abc import Callable
from contextlib import ExitStack
import json
from pathlib import Path
import sys

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import TrustedQuickPingFactsApproval
from netconsole.backend.v2_product_quick_ping_approval import _REQUEST_FIELDS, read_product_quick_ping_approval
from netconsole.backend.v2_product_quick_ping_completion import _INTENT_FILENAME, _INTENT_KIND, _WITNESS_FILENAME
from netconsole.backend.v2_product_quick_ping_prepare import _windows_operator_directory
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.storage.v2_catalog_operator_receipt import _hex, read_approved_catalog_receipt, read_fixed_catalog_selection
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile


def stage_product_quick_ping_completion(
    operator: Path, *, launch_id: str, intent_file_id: str, witness_file_id: str,
    confirm: Callable[[TrustedQuickPingFactsApproval], bool],
) -> None:
    """Stage the existing intent format, not a capture or read authorization."""
    if not all(_hex(value, 32) for value in (launch_id, intent_file_id, witness_file_id)):
        raise ValueError("Quick Ping completion setup needs exact launch and native slot IDs")
    if intent_file_id == witness_file_id:
        raise ValueError("Quick Ping completion setup needs two independent slots")
    selection = read_fixed_catalog_selection(operator)
    if selection.additive:
        raise PermissionError("Quick Ping completion setup requires the fixed primary site")
    receipt = read_approved_catalog_receipt(
        selection.location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
    )
    approval, live = read_product_quick_ping_approval(selection, receipt, launch_id)
    scope, admitted = approval.start.scope, approval.start.approved_admission
    location = selection.location
    known_ids = {
        location.file_id, receipt.root_file_id, live.approved_static_file_id,
        scope.reservation.guard_file_id, scope.tasks_file_id, approval.history_file_id,
        *(slot.directory_id for slot in approval.slots),
        *(identity for slot in approval.slots for identity in (slot.raw_file_id, slot.receipt_file_id)),
    }
    if known_ids & {intent_file_id, witness_file_id}:
        raise PermissionError("Quick Ping completion slots alias known protected objects")
    with pin_operator_private_windows_profile(location.directory) as control, ExitStack() as held:
        if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
            raise PermissionError("Quick Ping completion profile identity changed")

        def open_empty(filename: str, expected_id: str):
            handle, identity = control.api.open_checked(
                location.directory / filename, held, directory=False, read_control=True, raw_writer=True,
            )
            control.acl.check(handle, protected=False)
            if (
                f"{int(identity.volume):016x}" != control.volume_id
                or bytes(identity.file_id).hex() != expected_id
                or control.api.snapshot_length(handle, 0) != 0
            ):
                raise PermissionError("Quick Ping completion slot differs or is already occupied")
            return handle

        intent = open_empty(_INTENT_FILENAME, intent_file_id)
        witness = open_empty(_WITNESS_FILENAME, witness_file_id)
        if confirm(approval) is not True:
            raise PermissionError("Quick Ping completion setup requires explicit operator confirmation")
        if read_product_quick_ping_approval(selection, receipt, launch_id) != (approval, live):
            raise PermissionError("Quick Ping dispatch changed during completion setup")
        record = dict(
            kind=_INTENT_KIND, schema=1, site_id=str(admitted.site_id),
            root_volume_id=receipt.root_volume_id, root_file_id=receipt.root_file_id,
            ready_marker_sha256=receipt.ready_marker_sha256, static_snapshot_sha256=receipt.static_snapshot_sha256,
            static_file_id=live.approved_static_file_id, guard_file_id=scope.reservation.guard_file_id,
            tasks_file_id=scope.tasks_file_id, history_file_id=approval.history_file_id,
            task_id=encode_id(admitted.task_id), session_id=encode_id(admitted.session_id),
            role=scope.approved_request.role, prior_launch_id=launch_id, destination_file_id=witness_file_id,
            **{field: encode_id(getattr(scope.approved_request, field)) for field in _REQUEST_FIELDS},
        )
        for handle in (intent, witness):
            control.acl.check(handle, protected=False)
            if control.api.snapshot_length(handle, 0) != 0:
                raise PermissionError("Quick Ping completion slot changed")
        payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        _write_marker_handle(intent, payload)
        control.api.rewind(intent)
        if control.api.read_snapshot(intent, control.api.snapshot_length(intent, len(payload))) != payload:
            raise RuntimeError("Quick Ping completion intent readback is unconfirmed")


def main() -> int:
    if sys.platform != "win32" or len(sys.argv) != 5 or sys.argv[1] != "--confirm-completion" or not sys.stdin.isatty():
        print("Usage: --confirm-completion LAUNCH_ID INTENT_FILE_ID WITNESS_FILE_ID", file=sys.stderr)
        return 1

    def confirm(approval: TrustedQuickPingFactsApproval) -> bool:
        admitted, target = approval.start.approved_admission, approval.start.scope.approved_request
        print(f"Launch {approval.launch_id}; site {admitted.site_id}; task {admitted.task_id}; "
              f"session {admitted.session_id}; device {target.device_id}/{target.address_id} {target.role}")
        return input("Store completion evidence for this run? Type STAGE COMPLETION: ") == "STAGE COMPLETION"

    try:
        stage_product_quick_ping_completion(
            _windows_operator_directory(), launch_id=sys.argv[2], intent_file_id=sys.argv[3],
            witness_file_id=sys.argv[4], confirm=confirm,
        )
    except (OSError, ValueError, RuntimeError, TypeError, EOFError):
        print("NETCONSOLE_V2_QUICK_PING_COMPLETION_SETUP_UNCONFIRMED", file=sys.stderr)
        return 1
    print("NETCONSOLE_V2_QUICK_PING_COMPLETION_INTENT_STAGED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
