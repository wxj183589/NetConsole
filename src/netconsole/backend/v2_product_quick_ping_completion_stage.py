"""Explicit local operator staging for one Quick Ping completion witness."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
from sqlite3 import DatabaseError
import sys

from netconsole.application.rail_transit.v2_integer_persistent_bootstrap import _write_marker_handle
from netconsole.application.rail_transit.v2_persistent_quick_ping_facts import (
    TrustedQuickPingFactsApproval, _held_quick_ping_history, _require_history_schema,
)
from netconsole.application.rail_transit.v2_persistent_quick_ping_raw import _pin_slot_directory
from netconsole.application.rail_transit.v2_persistent_raw_pair import _pin_raw_object
from netconsole.application.rail_transit.v2_persistent_syslog_raw_run import _create_file
from netconsole.backend import v2_product_native_launch as launch
from netconsole.backend.v2_product_native_launch_prepare import _local_console
from netconsole.backend.v2_product_quick_ping_approval import _REQUEST_FIELDS, read_product_quick_ping_approval
from netconsole.backend.v2_product_quick_ping_completion import (
    _INTENT_FILENAME, _INTENT_FIELDS, _INTENT_KIND, _WITNESS_FILENAME,
)
from netconsole.backend.v2_product_quick_ping_prepare import _GRANT, _windows_operator_directory
from netconsole.core.v2_integer_identity import encode_id
from netconsole.repositories.v2_integer_foundation import _SCHEMA_VERSION
from netconsole.repositories.v2_persistent_quick_ping_admission import _require_pending_raw_scope
from netconsole.storage.v2_catalog_operator_receipt import (
    _hex, _protected_profile, read_approved_catalog_receipt, read_fixed_catalog_selection,
)
from netconsole.storage.v2_host_operator_approval import _MAX_PRODUCT_GRANT, _hold_product_grant
from netconsole.storage.v2_persistent_bootstrap import pin_operator_private_windows_profile



def _completion_payload(receipt, approval, live, witness_id):
    scope, admitted = approval.start.scope, approval.start.approved_admission
    record = dict(
        kind=_INTENT_KIND, schema=1, site_id=str(admitted.site_id),
        root_volume_id=receipt.root_volume_id, root_file_id=receipt.root_file_id,
        ready_marker_sha256=receipt.ready_marker_sha256, static_snapshot_sha256=receipt.static_snapshot_sha256,
        static_file_id=live.approved_static_file_id, guard_file_id=scope.reservation.guard_file_id,
        tasks_file_id=scope.tasks_file_id, history_file_id=approval.history_file_id,
        task_id=encode_id(admitted.task_id), session_id=encode_id(admitted.session_id),
        role=scope.approved_request.role, prior_launch_id=approval.launch_id, destination_file_id=witness_id,
        **{field: encode_id(getattr(scope.approved_request, field)) for field in _REQUEST_FIELDS},
    )
    if record.keys() != _INTENT_FIELDS:
        raise PermissionError("Quick Ping completion intent scope changed")
    payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    if len(payload) > _MAX_PRODUCT_GRANT:
        raise ValueError("Quick Ping completion intent too large")
    return payload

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
    scope = approval.start.scope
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
        for handle in (intent, witness):
            control.acl.check(handle, protected=False)
            if control.api.snapshot_length(handle, 0) != 0:
                raise PermissionError("Quick Ping completion slot changed")
        payload = _completion_payload(receipt, approval, live, witness_file_id)
        _write_marker_handle(intent, payload)
        control.api.rewind(intent)
        if control.api.read_snapshot(intent, control.api.snapshot_length(intent, len(payload))) != payload:
            raise RuntimeError("Quick Ping completion intent readback is unconfirmed")



_COMMAND = "--v2-quick-ping-completion-stage"
_MODES = ("--preview-completion", "--stage-completion")


def _absent(control, path):
    with ExitStack() as held:
        try:
            _pin_raw_object(control, path, held)
        except FileNotFoundError:
            return
    raise FileExistsError("Quick Ping completion slot is already occupied")


@contextmanager
def _hold_new_completion(operator):
    if operator.name != "NetConsole-V2-Operator":
        raise PermissionError("fixed local Quick Ping completion operator required")
    with _protected_profile(operator) as authority, ExitStack() as selected:
        _, selection_id = _pin_raw_object(authority, operator / "catalog-selection.json", selected)
        selection = read_fixed_catalog_selection(operator)
        if selection.additive or selection.location.directory != operator / "catalog-control":
            raise PermissionError("Quick Ping completion requires the fixed primary site")
        location = selection.location
        with _protected_profile(location.directory) as control, ExitStack() as pins:
            if (control.volume_id, control.file_id) != (location.volume_id, location.file_id):
                raise PermissionError("Quick Ping completion CONTROL identity changed")
            _, receipt_id = _pin_raw_object(control, location.directory / "catalog-enrollment.json", pins)
            receipt = read_approved_catalog_receipt(
                location, expected_site_id=selection.site_id, expected_site_schema=_SCHEMA_VERSION,
            )
            if (
                receipt.primary_site_id is not None or receipt.site_id != selection.site_id
                or receipt.root.is_relative_to(location.directory) or location.directory.is_relative_to(receipt.root)
            ):
                raise PermissionError("Quick Ping completion requires independent primary enrollment")
            _, launch_file = _pin_raw_object(control, location.directory / launch._FILENAME, pins)
            _, dispatch_file = _pin_raw_object(control, location.directory / _GRANT, pins)
            with _hold_product_grant(
                selection, receipt, filename=launch._FILENAME, kind=launch._KIND, fields=launch._FIELDS,
            ) as (ticket, _):
                launch_id = ticket["launch_id"]
                if (
                    not _hex(launch_id, 32) or launch_id == "0"*32
                    or ticket["static_snapshot_sha256"] != receipt.static_snapshot_sha256
                ):
                    raise PermissionError("Quick Ping completion launch differs from exact enrollment")
                approval, live = read_product_quick_ping_approval(selection, receipt, launch_id)
                scope, admitted = approval.start.scope, approval.start.approved_admission
                data_ids = {
                    receipt.root_file_id, live.approved_static_file_id, scope.reservation.guard_file_id,
                    scope.tasks_file_id, approval.history_file_id, approval.slots[0].directory_id,
                    *(identity for slot in approval.slots for identity in (slot.raw_file_id, slot.receipt_file_id)),
                }
                control_ids = {authority.file_id, control.file_id, selection_id, receipt_id, launch_file, dispatch_file}
                if len(data_ids) != 6 + 2*len(approval.slots) or len(control_ids) != 6 or (
                    receipt.root_volume_id == control.volume_id and data_ids & control_ids
                ):
                    raise PermissionError("Quick Ping completion DATA/CONTROL objects alias")
                consumed = location.directory / f"product-native-launch-{launch_id}-consumed.proof"
                # Reuse the exact existing native reservation and closed
                # History read boundary. No admission, claim or DB write.
                with _held_quick_ping_history(
                    scope.reservation, scope.tasks_file_id, approval.history_file_id, writer=False,
                    static_file_id=live.approved_static_file_id,
                ) as (site, root, held, _history):
                    _require_history_schema(site)
                    directory = _pin_slot_directory(root, approval.slots[0], site.directory, held)
                    for slot in approval.slots:
                        for suffix, expected in (("raw", slot.raw_file_id), ("receipt", slot.receipt_file_id)):
                            handle, identity = _pin_raw_object(root, directory / f"{slot.sequence}.{suffix}", held)
                            if identity != expected or root.api.snapshot_length(handle, 0) != 0:
                                raise PermissionError("Quick Ping completion requires original empty Raw slots")

                    def recheck(*, witness_created=False, intent_created=False):
                        launch._require_current(ticket)
                        _absent(control, consumed)
                        if not intent_created:
                            _absent(control, location.directory / _INTENT_FILENAME)
                        if not witness_created:
                            _absent(control, location.directory / _WITNESS_FILENAME)
                        _require_pending_raw_scope(site, admitted, scope.approved_request, approval.start.approved_address)

                    recheck()
                    yield selection, receipt, control, approval, live, data_ids | control_ids, recheck


def _describe(approval):
    a, target = approval.start.approved_admission, approval.start.scope.approved_request
    return (
        f"Launch {approval.launch_id}; site {a.site_id}; admission {a.admission_id}; task {a.task_id}; "
        f"session {a.session_id}; source {target.source_id}/{target.generation_id}; "
        f"device {target.device_id}, address {target.address_id} {target.role} {approval.start.approved_address}. "
        f"{len(approval.slots)} empty Raw pairs verified. Stage empty completion witness only; "
        "does not launch, claim, or grant History."
    )


def preview_fixed_product_quick_ping_completion(operator):
    with _hold_new_completion(operator) as (_s, _r, _c, approval, *_rest):
        return _describe(approval)


def stage_fixed_product_quick_ping_completion(operator, *, review, confirm):
    """Create a fresh completion intent and empty output only for pending exact run."""
    with _hold_new_completion(operator) as (selection, receipt, control, approval, live, forbidden, recheck):
        review(_describe(approval))
        if confirm() is not True:
            raise PermissionError("explicit Quick Ping completion staging confirmation required")
        if (
            read_fixed_catalog_selection(operator) != selection
            or read_approved_catalog_receipt(selection.location, expected_site_id=receipt.site_id,
                                            expected_site_schema=_SCHEMA_VERSION) != receipt
            or read_product_quick_ping_approval(selection, receipt, approval.launch_id) != (approval, live)
        ):
            raise PermissionError("Quick Ping completion authority changed during review")
        recheck()
        profile = selection.location.directory
        intent, witness = profile / _INTENT_FILENAME, profile / _WITNESS_FILENAME
        with ExitStack() as writer:
            handle, witness_id = _create_file(control, witness, writer, forbidden)
            _write_marker_handle(handle, b"")
        with ExitStack() as read:
            handle, reopened = _pin_raw_object(control, witness, read)
            if reopened != witness_id or control.api.snapshot_length(handle, 0) != 0:
                raise PermissionError("Quick Ping completion empty witness readback unconfirmed")
            recheck(witness_created=True)
            payload = _completion_payload(receipt, approval, live, witness_id)
            with ExitStack() as writer:
                handle, intent_id = _create_file(control, intent, writer, forbidden | {witness_id})
                _write_marker_handle(handle, payload)
            handle, reopened = _pin_raw_object(control, intent, read)
            if reopened != intent_id or control.api.read_snapshot(
                handle, control.api.snapshot_length(handle, len(payload)),
            ) != payload:
                raise PermissionError("Quick Ping completion intent readback unconfirmed")
            recheck(witness_created=True, intent_created=True)
            return approval


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not _local_console(packaged=False) or not (
        len(args) == 1 and args[0] in _MODES or len(args) == 4 and args[0] == "--confirm-completion"
    ):
        print("NETCONSOLE_V2_QUICK_PING_COMPLETION_REQUIRES_LOCAL_OPERATOR", file=sys.stderr)
        return 1

    def confirm(approval: TrustedQuickPingFactsApproval) -> bool:
        print(_describe(approval))
        return input("Store completion evidence for this run? Type STAGE COMPLETION: ") == "STAGE COMPLETION"

    try:
        operator = _windows_operator_directory()
        if args[0] == "--preview-completion":
            print(preview_fixed_product_quick_ping_completion(operator))
            print("NETCONSOLE_V2_QUICK_PING_COMPLETION_PREVIEW; no witness or grant created.")
            return 0
        if args[0] == "--stage-completion":
            stage_fixed_product_quick_ping_completion(
                operator, review=print,
                confirm=lambda: input("Stage this exact empty completion witness? Type STAGE COMPLETION: ") == "STAGE COMPLETION",
            )
        else:
            stage_product_quick_ping_completion(
                operator, launch_id=args[1], intent_file_id=args[2], witness_file_id=args[3], confirm=confirm,
            )
    except (OSError, ValueError, RuntimeError, TypeError, EOFError, DatabaseError):
        print("NETCONSOLE_V2_QUICK_PING_COMPLETION_SETUP_UNCONFIRMED", file=sys.stderr)
        return 1
    print("NETCONSOLE_V2_QUICK_PING_COMPLETION_INTENT_STAGED")
    return 0


def packaged_main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != _COMMAND or sys.argv[2] not in _MODES or not _local_console(packaged=True):
        return 1
    from netconsole.backend.v2_persistent_product_child import _packaged_renderer_root
    try:
        _packaged_renderer_root()
    except (OSError, RuntimeError, ValueError):
        return 1
    os.environ["NETCONSOLE_RUNTIME_MODE"] = "desktop-packaged"
    return main([sys.argv[2]])


if __name__ == "__main__":
    raise SystemExit(main())
